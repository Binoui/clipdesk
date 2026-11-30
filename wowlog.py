"""WoW combat log -> what the clip desk's timeline shows. Stdlib only.

Each WoWCombatLog-*.txt is read once and then only for what WoW appends; everything kept is in wall-clock
epoch seconds (the log writes local time). build() cuts one window out and returns it in seconds from the
window's start, which the server lines up with the video.

Lanes: where you are (zone spans, BG/arena/instance), loading screens (Client.log, latest launch only),
boss pulls, group (party names / raid size, from the unit flags on every line), action (your damage +
healing out, damage taken in, per second) and moments (killing blows, deaths, honor kills, interrupts,
big crits, mob kills, BG/dungeon entries, boss kills).
"""

import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

# The WoW install folder; its Logs folder is either right inside it or in a flavour folder (_retail_, _classic_, ...).
WOW = Path(os.environ.get("CLIPDESK_WOW", Path.home() / ".local/share/Steam/steamapps/compatdata/3603117959/pfx/"
                          "drive_c/Program Files (x86)/World of Warcraft"))
LOGS = max([d for d in [WOW / "Logs", *WOW.glob("_*_/Logs")] if d.is_dir()],
           key=lambda d: d.stat().st_mtime, default=WOW / "Logs")
LOGFILE = re.compile(r"^WoWCombatLog-(\d{6}_\d{6})\.txt$")
LOADING = re.compile(r"^(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d\.\d+)\s+Loading Screen (Enable|Disable)")
CONTINENTS = {"0", "1"}
BGS = {"Alterac Valley", "Warsong Gulch", "Arathi Basin", "Eye of the Storm", "Strand of the Ancients",
       "Isle of Conquest"}
ARENAS = {"Ruins of Lordaeron", "The Ring of Valor", "Dalaran Sewers", "Tol'viron Arena"}
MINE, PARTY, RAID, HOSTILE, PLAYER = 0x1, 0x2, 0x4, 0x40, 0x400
DAMAGE = {b"SPELL_DAMAGE", b"SPELL_PERIODIC_DAMAGE", b"SWING_DAMAGE", b"RANGE_DAMAGE", b"ENVIRONMENTAL_DAMAGE"}
HEAL = {b"SPELL_HEAL", b"SPELL_PERIODIC_HEAL"}
GROUP_GAP = 300.0  # a group member unseen this long has left (or wandered off)
MULTI_GAP = 10.0   # killing blows this close together make a double, triple...
BIG_SHARE = 0.03   # big hits: your top 3% crits in the window...
BIG_GAP = 20.0     # ...at most one per 20 s

_lock = threading.Lock()
_logs: dict[str, "Log"] = {}
_names: dict[bytes, str] = {}


def _flags(b: bytes) -> int:
    try:
        return int(b, 16)
    except ValueError:
        return 0


def _name(b: bytes) -> str:
    """'"Elara-Nightshade-PvP-EU"' -> 'Elara' for players; NPC names stay whole."""
    return b.strip(b'"').decode("utf-8", "replace")


def _short(b: bytes) -> str:
    return _name(b).split("-")[0]


def kind_of(inst: str, name: str) -> str:
    if name in BGS:
        return "bg"
    if name in ARENAS or "Arena" in name:
        return "arena"
    return "world" if inst in CONTINENTS else "instance"


class Log:
    """One combat log file, parsed incrementally."""

    def __init__(self, path: Path):
        self.path, self.pos = path, 0
        self.moments: list[dict] = []                    # {"at", "kind", "who"?, "spell"?}
        self.crits: list[tuple[float, int, str]] = []    # your crits: (at, amount, spell)
        self.out: dict[int, int] = {}                    # epoch second -> your damage + effective healing
        self.inc: dict[int, int] = {}                    # epoch second -> damage you took
        self.zones: list[tuple[float, str, str]] = []    # (at, instance id, name)
        self.breaks: list[tuple[float, float]] = []      # logouts/reloads: (last line before, next login)
        self.fights: list[list] = []                     # [start, end|None, boss, ok|None, encounter id]
        self.seen: dict[tuple[str, str], list[list[float]]] = {}  # (name, "party"|"raid") -> [[first, last]]
        self.last_at = 0.0
        self._head, self._base = b"", 0.0
        self._kb: dict[bytes, float] = {}                # GUIDs you landed the killing blow on

    def update(self) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size < self.pos:  # rewritten: start over
            self.__init__(self.path)
        if size == self.pos:
            return
        with self.path.open("rb") as f:
            f.seek(self.pos)
            for line in f:
                if not line.endswith(b"\n"):
                    break  # WoW is still writing this line
                self.pos += len(line)
                try:
                    self._feed(line)
                except (ValueError, IndexError):
                    pass

    def _at(self, stamp: bytes) -> float:
        i = stamp.rfind(b".")
        head = stamp[:i]
        if head != self._head:
            self._head = head
            self._base = datetime.strptime(head.decode(), "%m/%d/%Y %H:%M:%S").timestamp()
        frac = stamp[i + 1:]
        return self._base + int(frac) / 10 ** len(frac)

    def _see(self, name: bytes, flags: int, at: float) -> None:
        short = _names.get(name) or _names.setdefault(name, _short(name))
        key = (short, "party" if flags & PARTY else "raid")
        iv = self.seen.get(key)
        if iv is None:
            self.seen[key] = [[at, at]]
        elif at - iv[-1][1] <= GROUP_GAP:
            iv[-1][1] = at
        else:
            iv.append([at, at])

    def _feed(self, line: bytes) -> None:
        stamp, _, body = line.rstrip(b"\r\n").partition(b"  ")
        if not body:
            return
        at = self._at(stamp)
        f = body.split(b",", 9)
        ev = f[0]
        if ev == b"COMBAT_LOG_VERSION":
            if self.last_at:
                self.breaks.append((self.last_at, at))
            self.last_at = at
            return
        self.last_at = at
        if ev == b"ZONE_CHANGE":
            name = _name(f[2])
            if name != "UNKNOWN AREA":
                self.zones.append((at, f[1].decode(), name))
            return
        if ev == b"ENCOUNTER_START":
            self.fights.append([at, None, _name(f[2]), None, f[1]])
            return
        if ev == b"ENCOUNTER_END":
            for fi in reversed(self.fights):
                if fi[4] == f[1] and fi[1] is None:
                    fi[1], fi[3] = at, f[5].strip() == b"1"
                    break
            return
        if len(f) < 9:
            return
        sf, df = _flags(f[3]), _flags(f[7])
        for name, fl in ((f[2], sf), (f[6], df)):
            if fl & PLAYER and fl & (PARTY | RAID) and not fl & MINE and name != b"nil":
                self._see(name, fl, at)
        if ev in DAMAGE or ev in HEAL:
            mine_out, mine_in = sf & MINE, df & MINE and df & PLAYER and ev in DAMAGE
            if not (mine_out or mine_in):
                return
            full = body.split(b",")
            if full[-1] in (b"ST", b"AOE"):
                full.pop()
            sec = int(at)
            if ev in HEAL:  # amount, base amount, overhealing, absorbed, critical
                if mine_out:
                    self.out[sec] = self.out.get(sec, 0) + max(0, int(full[-5]) - int(full[-3]))
                return
            # amount, base amount, overkill, school, resisted, blocked, absorbed, critical, glancing, crushing
            amount = int(full[-10])
            if mine_out:
                self.out[sec] = self.out.get(sec, 0) + amount
                if sf & PLAYER and full[-3] == b"1" and amount > 0:
                    spell = _name(full[10]) if ev != b"SWING_DAMAGE" else "Melee"
                    self.crits.append((at, amount, spell))
            if mine_in:
                self.inc[sec] = self.inc.get(sec, 0) + amount
            return
        if ev == b"PARTY_KILL" and sf & MINE and sf & PLAYER:
            if f[5].startswith(b"Player-"):
                self._kb[f[5]] = at
                self.moments.append({"at": at, "kind": "kill", "who": _short(f[6])})
            else:
                self.moments.append({"at": at, "kind": "mob", "who": _name(f[6])})
            return
        if ev == b"UNIT_DIED" and f[9].strip() != b"1":  # 1 = unconscious, not dead
            if df & MINE and df & PLAYER:
                self.moments.append({"at": at, "kind": "death"})
            elif df & HOSTILE and df & PLAYER and at - self._kb.get(f[5], -99) > 2:
                self.moments.append({"at": at, "kind": "hk", "who": _short(f[6])})
            return
        if ev == b"SPELL_INTERRUPT" and sf & MINE:
            full = body.split(b",")
            self.moments.append({"at": at, "kind": "interrupt", "who": _short(f[6]), "spell": _name(full[-2])})


def _files(a: float, b: float) -> list[Log]:
    """Up-to-date logs that may cover wall-clock a..b: started before b and still written after a."""
    out = []
    for p in LOGS.glob("WoWCombatLog-*.txt") if LOGS.is_dir() else []:
        m = LOGFILE.match(p.name)
        try:
            if not m or datetime.strptime(m[1], "%m%d%y_%H%M%S").timestamp() > b or p.stat().st_mtime < a:
                continue
        except (ValueError, OSError):
            continue
        log = _logs.get(str(p)) or _logs.setdefault(str(p), Log(p))
        log.update()
        out.append(log)
    return out


def _loading(year: int) -> list[tuple[float, float]]:
    """Loading screens from Client.log. WoW rewrites it every launch, so only the latest launch has them."""
    out, start = [], None
    try:
        lines = (LOGS / "Client.log").read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        m = LOADING.match(line)
        if not m:
            continue
        try:
            at = datetime(year, int(m[1]), int(m[2]), int(m[3]), int(m[4])).timestamp() + float(m[5])
        except ValueError:
            continue
        if m[6] == "Enable":
            start = start or at
        elif start is not None:
            out.append((start, at))
            start = None
    return out


def build(t0: float, dur: float) -> dict:
    """Everything from wall-clock t0 to t0 + dur, with times in seconds from t0."""
    t1 = t0 + dur
    with _lock:
        logs = _files(t0, t1)
        rel = lambda x: round(x - t0, 3)
        clip = lambda a, b: (rel(max(a, t0)), rel(min(b, t1))) if b > t0 and a < t1 else None

        # where you are: zone spans, cut at logouts and at the end of each log
        marks = sorted([(at, 0, inst, name) for lg in logs for at, inst, name in lg.zones] +
                       [(a, 1, "", "") for lg in logs for a, _ in lg.breaks] +
                       [(lg.last_at, 1, "", "") for lg in logs if lg.last_at])
        location, cur = [], None
        for at, is_break, inst, name in marks:
            if cur and (is_break or name != cur[2]):
                location.append((cur[0], at, cur[2], cur[1]))
                cur = None
            if not is_break and cur is None:
                cur = (at, inst, name)
        loc_out = []
        for a, b, name, inst in location:
            if (c := clip(a, b)) and c[1] - c[0] >= 3:  # shorter ones are hops through a loading screen
                loc_out.append({"a": c[0], "b": c[1], "name": name, "kind": kind_of(inst, name)})

        loading = [{"a": c[0], "b": c[1]} for a, b in _loading(datetime.fromtimestamp(t0).year)
                   if (c := clip(a, b))]

        fights = []
        for lg in logs:
            for a, b, boss, ok, _ in lg.fights:
                if c := clip(a, b if b is not None else lg.last_at):
                    fights.append({"a": c[0], "b": c[1], "name": boss, "ok": ok})
        fights.sort(key=lambda x: x["a"])

        # group: who was with you, in 60 s steps, merged into spans with the same people
        intervals = {}
        for lg in logs:
            for key, ivs in lg.seen.items():
                intervals.setdefault(key, []).extend(ivs)
        group, step, prev = [], 60.0, ""
        for i in range(int(dur // step) + 1):
            a = t0 + i * step
            b = min(t1, a + step)
            here = {k for k, ivs in intervals.items() if any(x <= b and y >= a for x, y in ivs)}
            names = sorted({n for n, _ in here})
            party = sorted(n for n, kind in here if kind == "party") if len(names) > 5 else names
            raid = len(names)
            # who's in a raid's log range changes every minute, so a raid is one span with its largest count
            key = "raid" if raid > 5 else ", ".join(names)
            if key and key == prev:
                g = group[-1]
                g["b"], g["raid"] = rel(b), max(g["raid"], raid)
            elif key:
                group.append({"a": rel(a), "b": rel(b), "party": party, "raid": raid})
            prev = key
        for g in group:
            g["label"] = f"Raid · up to {g['raid']} players" if g["raid"] > 5 else "Party: " + ", ".join(g["party"])

        # action: per second from t0
        n = max(0, int(dur) + 1)
        out, inc = [0] * n, [0] * n
        for lg in logs:
            for src, dst in ((lg.out, out), (lg.inc, inc)):
                for sec, amount in src.items():
                    i = int(sec - t0)
                    if 0 <= i < n:
                        dst[i] += amount

        # moments
        evs = sorted((e for lg in logs for e in lg.moments), key=lambda e: e["at"])
        moments, streak, last_kill = [], 0, None
        for e in evs:
            if e["kind"] == "kill":
                streak = streak + 1 if last_kill is not None and e["at"] - last_kill <= MULTI_GAP else 1
                last_kill = e["at"]
            if t0 <= e["at"] <= t1:
                x = {k: v for k, v in e.items() if k != "at"}
                x["t"] = rel(e["at"])
                if e["kind"] == "kill" and streak > 1:
                    x["multi"] = streak
                moments.append(x)
        crits = sorted((c for lg in logs for c in lg.crits if t0 <= c[0] <= t1), key=lambda c: -c[1])
        if len(crits) >= 20:
            big = []
            for at, amount, spell in crits[:max(1, int(len(crits) * BIG_SHARE))]:
                if all(abs(at - b[0]) > BIG_GAP for b in big):
                    big.append((at, amount, spell))
            moments += [{"t": rel(at), "kind": "big", "who": spell, "amount": amount} for at, amount, spell in big]
        for s in loc_out:
            if s["kind"] != "world" and s["a"] > 0:
                moments.append({"t": s["a"], "kind": "zone", "who": s["name"]})
        moments += [{"t": f["b"], "kind": "boss", "who": f["name"]} for f in fights if f["ok"] and f["b"] < dur]
        moments.sort(key=lambda m: m["t"])

    return {"location": loc_out, "loading": loading, "fights": fights, "group": group,
            "heat": {"out": out, "in": inc}, "moments": moments}


if __name__ == "__main__":  # quick look: python3 wowlog.py <epoch start> <seconds>
    import sys
    t = time.time()
    r = build(float(sys.argv[1]), float(sys.argv[2]))
    print(f"{time.time() - t:.2f} s")
    for k in ("location", "loading", "fights", "group"):
        print(k, len(r[k]), r[k][:4])
    print("moments", len(r["moments"]), {m["kind"] for m in r["moments"]})
    print("heat max", max(r["heat"]["out"], default=0), max(r["heat"]["in"], default=0))
