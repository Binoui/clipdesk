"""Counter-Strike 2 Game State Integration collector and one-time setup.

The collector listens on 127.0.0.1 at CLIPDESK_CS2_PORT while a CS2 session records, validates
each POST at the HTTP boundary, translates GSI snapshots and deltas into events.jsonl lines per
the contract in games/cs2/__init__.py, and appends them through the session's writer.
"""

from __future__ import annotations

import fcntl
import hmac
import json
import os
import re
import secrets
import socket
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from ...config import Config
from .. import Emit
from .timeline import BOMB_TEXT

APP_ID = 730
COMPONENTS = ("provider", "map", "round", "player_id", "player_state", "player_weapons", "player_match_stats")
BOMB_STATES = frozenset(BOMB_TEXT)
MAX_BODY = 1 << 20
MAX_MOMENTS_PER_POST = 1024
REQUEST_TIMEOUT = 2.0
POLL_INTERVAL = 0.05

_CFG_NAME = "gamestate_integration_clipdesk.cfg"
_CS2_FOLDER = "Counter-Strike Global Offensive"
_CFG_REL = Path("game/csgo/cfg")
_TOKEN_REL = Path(".config/clipdesk/cs2.token")
_STEAM_ROOTS = (".local/share/Steam", ".steam/steam", ".var/app/com.valvesoftware.Steam/.local/share/Steam")
_TOKEN_RE = re.compile(r"[0-9A-Za-z_-]{16,128}")
_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|//[^\n]*|([{}])|([^\s"{}]+)')


def _log(text: str) -> None:
    safe = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)
    print(f"{datetime.now():%H:%M:%S} {safe}", flush=True)


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status


@dataclass(frozen=True)
class Map:
    name: str
    phase: str | None
    round: int | None


@dataclass(frozen=True)
class Counts:
    kills: int
    deaths: int
    hs: int | None


@dataclass(frozen=True)
class Me:
    team: str | None
    counts: Counts | None
    weapon: str | None


@dataclass(frozen=True)
class Payload:
    map: Map | None
    round: str | None
    win_team: str | None
    bomb: str | None
    bomb_changed: bool | None
    me: Me | None
    full: bool
    prev_map_phase: str | None


@dataclass(frozen=True)
class Round:
    number: int
    phase: str
    team: str | None


@dataclass(frozen=True)
class OnMap:
    name: str
    phase: str | None
    completed: int | None
    had_live: bool
    round: Round | None
    bomb: str | None
    counts: Counts | None


State = OnMap | None


def _obj(d: object, key: str) -> dict:
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


def _text(x: object) -> str | None:
    if not isinstance(x, str) or not 1 <= len(x) <= 256 or not x.isprintable():
        return None
    try:
        x.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return x


def _count(x: object) -> int | None:
    return x if type(x) is int and x >= 0 else None


def _active_weapon(weapons: dict) -> str | None:
    reloading = None
    for weapon in weapons.values():
        if not isinstance(weapon, dict):
            continue
        state = weapon.get("state")
        name = _text(weapon.get("name"))
        if not name:
            continue
        if state == "active":
            return name
        if state == "reloading" and reloading is None:
            reloading = name
    return reloading


def _invalid_json_constant(name: str) -> None:
    raise ValueError(f"{name} is outside JSON")


def check(body: bytes, token: str) -> Payload:
    """Validate an incoming GSI HTTP POST body and parse only the fields the contract reads."""
    try:
        doc = json.loads(body, parse_constant=_invalid_json_constant)
    except (ValueError, RecursionError):
        raise Refused(400, "not JSON")
    if not isinstance(doc, dict):
        raise Refused(400, "not a JSON object")

    sent = _obj(doc, "auth").get("token")
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode("utf-8", "replace"), token.encode("utf-8")):
        raise Refused(401, "wrong auth token")

    provider = _obj(doc, "provider")
    appid = provider.get("appid")
    if type(appid) is not int or appid != APP_ID:
        raise Refused(403, "not Counter-Strike 2")

    m, r, pl = _obj(doc, "map"), _obj(doc, "round"), _obj(doc, "player")
    map_name = _text(m.get("name"))
    map_snap = Map(map_name, _text(m.get("phase")), _count(m.get("round"))) if map_name else None

    me = None
    sid = provider.get("steamid")
    if isinstance(sid, str) and sid and pl.get("steamid") == sid:
        st, ms = _obj(pl, "state"), _obj(pl, "match_stats")
        kills, deaths = _count(ms.get("kills")), _count(ms.get("deaths"))
        counts = Counts(kills, deaths, _count(st.get("round_killhs"))) if kills is not None and deaths is not None else None
        team = pl.get("team") if pl.get("team") in ("CT", "T") else None
        me = Me(team, counts, _active_weapon(_obj(pl, "weapons")))

    prev, added = _obj(doc, "previously"), _obj(doc, "added")
    bomb = _text(r.get("bomb"))
    prev_round = _obj(prev, "round")
    bomb_changed = None
    if isinstance(doc.get("previously"), dict) or isinstance(doc.get("added"), dict):
        bomb_changed = (("bomb" in prev_round and prev_round["bomb"] != bomb)
                        or added.get("round") is True
                        or _obj(added, "round").get("bomb") is True)

    return Payload(
        map=map_snap,
        round=r.get("phase") if r.get("phase") in ("freezetime", "live", "over") else None,
        win_team=r.get("win_team") if r.get("win_team") in ("CT", "T") else None,
        bomb=bomb,
        bomb_changed=bomb_changed,
        me=me,
        full=not (prev or added),
        prev_map_phase=_text(_obj(prev, "map").get("phase")),
    )


def _event(at: float, kind: str, **fields: object) -> dict:
    return {"at": at, "kind": kind,
            **{k: v for k, v in fields.items() if v is not None or k in ("weapon", "headshot")}}


def _new_match(s: OnMap, m: Map, prev_phase: str | None) -> bool:
    return (
        m.name != s.name
        or (s.phase == "gameover" and m.phase != "gameover")
        or (s.had_live and (m.phase == "warmup" or prev_phase == "warmup"))
        or (s.completed is not None and m.round is not None and m.round < s.completed)
    )


def _headshot(kills: int, before: int | None, after: int | None) -> bool | None:
    if kills != 1 or before is None or after is None:
        return None
    if after == before + 1:
        return True
    if after == before:
        return False
    return None


def _result(win_team: str | None, team: str | None) -> str | None:
    if win_team is None or team is None:
        return None
    return "won" if win_team == team else "lost"


def step(s: State, p: Payload, at: float) -> tuple[State, list[dict]]:
    """Advance GSI state with one validated payload and return the events to append in contract order."""
    m = p.map
    was_open = s is not None and s.phase != "gameover"
    if m is None:
        return None, [_event(at, "map")] if was_open else []

    new = s is None or _new_match(s, m, p.prev_map_phase)
    old = None if new else s
    opens = [_event(at, "map", name=m.name)] if new else []
    moments: list[dict] = []
    overs: list[dict] = []
    ends: list[dict] = []

    was_live = p.prev_map_phase == "live" or (old is not None and old.phase == "live")
    counting = m.phase == "live" or was_live
    became_live = m.phase == "live" and (
        old is None
        or old.phase != "live"
        or (p.prev_map_phase is not None and p.prev_map_phase != "live")
    )
    fresh = old is None or p.full or became_live

    cur = old.round if old else None
    round_opened = False
    if counting and m.phase == "live" and p.round in ("freezetime", "live") and m.round is not None:
        n = m.round + 1
        if cur is None or cur.number != n or cur.phase == "over":
            opens.append(_event(at, "round", number=n, phase=p.round))
            cur = Round(n, p.round, None)
            round_opened = True
        elif cur.phase != p.round:
            opens.append(_event(at, "round", number=n, phase=p.round))
            cur = replace(cur, phase=p.round)

    if cur and p.me and p.me.team and (m.phase == "live" or cur.team is None):
        cur = replace(cur, team=p.me.team)

    before = None if fresh else old.counts
    now = p.me.counts if p.me else None
    if counting and before and now and now.kills >= before.kills and now.deaths >= before.deaths:
        kills = now.kills - before.kills
        deaths = now.deaths - before.deaths
        if kills + deaths > MAX_MOMENTS_PER_POST:
            raise Refused(400, "kill and death count jumped too far")
        before_hs = None if round_opened else before.hs
        hs = _headshot(kills, before_hs, now.hs)
        moments += [_event(at, "kill", weapon=p.me.weapon, headshot=hs) for _ in range(kills)]
        moments += [_event(at, "death") for _ in range(deaths)]

    bomb_changed = p.bomb_changed
    if bomb_changed is None:
        bomb_changed = s is not None and p.bomb != s.bomb
    if counting and bomb_changed and p.bomb in BOMB_STATES:
        moments.append(_event(at, "bomb", state=p.bomb))

    if counting and p.round == "over" and cur and cur.phase != "over" and (m.round is None or m.round <= cur.number):
        overs.append(_event(at, "round", number=cur.number, phase="over", result=_result(p.win_team, cur.team)))
        cur = replace(cur, phase="over")

    if m.phase == "gameover" and (old is None or old.phase != "gameover"):
        ends.append(_event(at, "map"))

    completed = m.round if m.round is not None else (old.completed if old else None)
    had_live = (old.had_live if old else False) or m.phase == "live"
    next_counts = now if m.phase == "live" else None
    return OnMap(m.name, m.phase, completed, had_live, cur, p.bomb, next_counts), opens + moments + overs + ends


class _Handler(BaseHTTPRequestHandler):
    # BaseHTTPRequestHandler answers Expect: 100-continue only in HTTP/1.1 mode.
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT
    server: Listener

    def log_request(self, *args: object) -> None:
        pass

    def log_message(self, fmt: str, *args: object) -> None:
        _log(f"cs2 collector: {fmt % args}")

    def _reply(self, status: int, reason: str | None = None, *, allow: str | None = None) -> None:
        self.close_connection = True
        if reason:
            _log(f"cs2 collector: refused ({status}): {reason}")
        try:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            if allow:
                self.send_header("Allow", allow)
            self.end_headers()
        except OSError:
            pass

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        if self.request_version == "HTTP/0.9":
            super().send_error(code, message, explain)
            return
        self._reply(code, message or self.responses.get(code, ("error",))[0])

    def _content_length(self) -> int:
        raw = self.headers.get("Content-Length")
        if raw is None:
            raise Refused(400, "missing Content-Length")
        try:
            n = int(raw)
        except ValueError:
            raise Refused(400, "invalid Content-Length")
        if n < 0:
            raise Refused(400, "invalid Content-Length")
        if n > MAX_BODY:
            raise Refused(413, "body too large")
        return n

    def handle_expect_100(self) -> bool:
        if self.command != "POST":
            self._reply(405, f"{self.command} not allowed", allow="POST")
            return False
        try:
            self._content_length()
        except Refused as e:
            self._reply(e.status, str(e))
            return False
        return super().handle_expect_100()

    def _not_post(self) -> None:
        self._reply(405, f"{self.command} not allowed", allow="POST")

    do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_post

    def do_POST(self) -> None:
        at = round(time.time(), 3)
        try:
            n = self._content_length()
            body = self.rfile.read(n)
            if len(body) < n:
                raise Refused(400, "incomplete body")
            payload = check(body, self.server.token)
        except Refused as e:
            self._reply(e.status, str(e))
            return
        except OSError:
            self.close_connection = True
            return

        try:
            self.server.take(payload, at)
        except Refused as e:
            self._reply(e.status, str(e))
            return
        except (OSError, ValueError) as e:
            self._reply(500, f"could not write events: {e}")
            return
        self._reply(200)


class Listener(HTTPServer):
    """Single-threaded loopback HTTPServer that owns GSI state and serializes appends without locks."""

    allow_reuse_address = True

    def __init__(self, port: int, token: str, emit: Emit):
        self.token = token
        self.emit = emit
        self.state: State = None
        self._lock = threading.Lock()
        self._closing = False
        self._active: socket.socket | None = None
        super().__init__(("127.0.0.1", port), _Handler)
        self._thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": POLL_INTERVAL}, name="cs2-gsi", daemon=True
        )
        try:
            self._thread.start()
        except BaseException:
            self.server_close()
            raise

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def process_request(self, request: socket.socket, client_address: tuple[str, int]) -> None:
        with self._lock:
            if self._closing:
                request.close()
                return
            self._active = request
        try:
            super().process_request(request, client_address)
        finally:
            with self._lock:
                self._active = None

    def take(self, payload: Payload, at: float) -> None:
        next_state, events = step(self.state, payload, at)
        if events:
            self.emit(events)
        self.state = next_state

    def close(self) -> None:
        with self._lock:
            if self._closing:
                return
            self._closing = True
            active = self._active
        if active is not None:
            try:
                active.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        try:
            self.shutdown()
        finally:
            self.server_close()
            self._thread.join()


def _token_path(cfg: Config) -> Path:
    return cfg.home / _TOKEN_REL


def read_token(cfg: Config) -> str | None:
    try:
        token = _token_path(cfg).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    return token if _TOKEN_RE.fullmatch(token) else None


def _port(cfg: Config) -> int:
    port = cfg.cs2_port
    if port is None or not 1 <= port <= 65535:
        raise ValueError("CLIPDESK_CS2_PORT must be a port number from 1 to 65535")
    return port


def collect(cfg: Config, emit: Emit) -> Listener:
    """Start the CS2 GSI collector for one recording session."""
    token = read_token(cfg)
    if not token:
        raise FileNotFoundError(f"no CS2 auth token at {_token_path(cfg)}; run 'clipdesk setup cs2'")
    return Listener(_port(cfg), token, emit)


def _unescape(text: str) -> str:
    return re.sub(r'\\(["\\])', r"\1", text)


def _parse_vdf(text: str) -> dict:
    tokens: list[tuple[str, str]] = []
    for m in _VDF_TOKEN.finditer(text.lstrip("\ufeff")):
        if m[1] is not None:
            tokens.append(("str", _unescape(m[1])))
        elif m[2] is not None:
            tokens.append(("brace", m[2]))
        elif m[3] is not None:
            tokens.append(("str", m[3]))

    def block(i: int, nested: bool) -> tuple[dict, int]:
        out: dict = {}
        while i < len(tokens):
            kind, val = tokens[i]
            if kind == "brace":
                if val == "}" and nested:
                    return out, i + 1
                raise ValueError(f"unexpected {val!r}")
            i += 1
            if i >= len(tokens):
                raise ValueError(f"missing value for {val!r}")
            nkind, nval = tokens[i]
            if nkind == "brace":
                if nval != "{":
                    raise ValueError(f"unexpected {nval!r}")
                out[val], i = block(i + 1, True)
            else:
                out[val] = nval
                i += 1
        if nested:
            raise ValueError("unclosed block")
        return out, i

    doc, _ = block(0, False)
    return doc


def _library_roots(home: Path) -> list[Path]:
    seen: set[Path] = set()
    roots: list[Path] = []

    def add(p: Path) -> None:
        if p not in seen:
            seen.add(p)
            roots.append(p)

    for rel in _STEAM_ROOTS:
        root = home / rel
        vdf = root / "steamapps/libraryfolders.vdf"
        try:
            doc = _parse_vdf(vdf.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError):
            doc = {}
        libs = next((v for k, v in doc.items() if k.lower() == "libraryfolders" and isinstance(v, dict)), {})
        modern = [v for v in libs.values() if isinstance(v, dict) and isinstance(v.get("path"), str)]
        modern.sort(key=lambda e: str(APP_ID) not in (e.get("apps") if isinstance(e.get("apps"), dict) else {}))
        for entry in modern:
            add(Path(entry["path"]))
        for k, v in libs.items():
            if k.isdigit() and isinstance(v, str):
                add(Path(v))
        add(root)
    return roots


def _cfg_path(cfg: Config) -> Path:
    if cfg.cs2 is not None:
        cfg_dir = cfg.cs2 / _CFG_REL
        if cfg_dir.is_dir():
            return cfg_dir / _CFG_NAME
        raise FileNotFoundError(f"no game/csgo/cfg in CLIPDESK_CS2={cfg.cs2}")
    for lib in _library_roots(cfg.home):
        cfg_dir = lib / "steamapps/common" / _CS2_FOLDER / _CFG_REL
        if cfg_dir.is_dir():
            return cfg_dir / _CFG_NAME
    raise FileNotFoundError("Counter-Strike 2 not found in Steam libraries; set CLIPDESK_CS2 to its folder")


def _cfg_token(path: Path) -> str | None:
    try:
        doc = _parse_vdf(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None
    root = doc.get("clipdesk")
    if not isinstance(root, dict):
        return None
    auth = root.get("auth")
    token = auth.get("token") if isinstance(auth, dict) else None
    return token if isinstance(token, str) and _TOKEN_RE.fullmatch(token) else None


def _render_cfg(port: int, token: str) -> bytes:
    data = "".join(f'\t\t"{name}"\t"1"\n' for name in COMPONENTS)
    text = (
        '"clipdesk"\n'
        '{\n'
        f'\t"uri"\t"http://127.0.0.1:{port}"\n'
        '\t"timeout"\t"5.0"\n'
        '\t"buffer"\t"0.1"\n'
        '\t"throttle"\t"0.1"\n'
        '\t"heartbeat"\t"30.0"\n'
        '\t"auth"\n'
        '\t{\n'
        f'\t\t"token"\t"{token}"\n'
        '\t}\n'
        '\t"data"\n'
        '\t{\n'
        f'{data}'
        '\t}\n'
        '}\n'
    )
    return text.encode("utf-8")


def _write_private(path: Path, data: bytes) -> None:
    if path.is_file() and path.stat().st_mode & 0o777 == 0o600 and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def setup(cfg: Config) -> Path:
    """Write CS2's GSI config file and persist its auth token. Idempotent on re-run."""
    port = _port(cfg)
    cfg_path = _cfg_path(cfg)
    token_path = _token_path(cfg)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(token_path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        token = read_token(cfg) or _cfg_token(cfg_path) or secrets.token_hex(16)
        _write_private(token_path, (token + "\n").encode("utf-8"))
        _write_private(cfg_path, _render_cfg(port, token))
    finally:
        os.close(lock)
    return cfg_path
