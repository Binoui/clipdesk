"""Stand-in Counter-Strike 2 Game State Integration sender for tests and live checks."""

from __future__ import annotations

import argparse
import copy
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

LOCAL_ID = "76561198000000001"
MATE_ID = "76561198000000002"


def _diff(prev: dict, curr: dict) -> tuple[dict, dict]:
    """Compute Valve GSI previously and added blocks from the last 2XX state to curr."""
    previously: dict = {}
    added: dict = {}
    for key, val in curr.items():
        if key not in prev:
            added[key] = True
        elif prev[key] != val:
            if isinstance(prev[key], dict) and isinstance(val, dict):
                sub_prev, sub_add = _diff(prev[key], val)
                if sub_prev:
                    previously[key] = sub_prev
                if sub_add:
                    added[key] = sub_add
            else:
                previously[key] = copy.deepcopy(prev[key])
    for key, val in prev.items():
        if key not in curr:
            previously[key] = copy.deepcopy(val)
    return previously, added


def snapshot(
    *,
    map_name: str | None = "de_mirage",
    map_phase: str | None = "live",
    map_round: int | None = 0,
    round_phase: str | None = None,
    win_team: str | None = None,
    bomb: str | None = None,
    player_steamid: str | None = LOCAL_ID,
    provider_steamid: str = LOCAL_ID,
    appid: int = 730,
    team: str | None = "CT",
    kills: int | None = 0,
    deaths: int | None = 0,
    round_killhs: int | None = 0,
    weapon: str | None = "weapon_ak47",
    weapon_state: str = "active",
    include_player: bool = True,
    include_match_stats: bool = True,
) -> dict:
    """Build one Valve GSI payload body (without auth/previously/added)."""
    doc: dict = {
        "provider": {
            "name": "Counter-Strike Global Offensive",
            "appid": appid,
            "version": 14065,
            "steamid": provider_steamid,
            "timestamp": int(time.time()),
        }
    }
    if map_name is not None:
        m: dict = {"name": map_name}
        if map_phase is not None:
            m["phase"] = map_phase
        if map_round is not None:
            m["round"] = map_round
        doc["map"] = m
    if round_phase is not None or win_team is not None or bomb is not None:
        r: dict = {}
        if round_phase is not None:
            r["phase"] = round_phase
        if win_team is not None:
            r["win_team"] = win_team
        if bomb is not None:
            r["bomb"] = bomb
        doc["round"] = r
    if include_player:
        pl: dict = {"steamid": player_steamid, "name": "Player", "activity": "playing"}
        if team is not None:
            pl["team"] = team
        state: dict = {"health": 100}
        if round_killhs is not None:
            state["round_killhs"] = round_killhs
        pl["state"] = state
        if include_match_stats and kills is not None and deaths is not None:
            pl["match_stats"] = {"kills": kills, "assists": 0, "deaths": deaths, "mvps": 0, "score": kills * 2}
        weapons: dict = {"weapon_0": {"name": "weapon_knife", "state": "holstered"}}
        if weapon is not None:
            weapons["weapon_1"] = {"name": weapon, "state": weapon_state}
        pl["weapons"] = weapons
        doc["player"] = pl
    return doc


class GsiClient:
    """Sends GSI POSTs and computes previously/added deltas against the last 2XX response."""

    def __init__(self, port: int, token: str, *, host: str = "127.0.0.1", timeout: float = 5.0):
        self.url = f"http://{host}:{port}/"
        self.host = host
        self.port = port
        self.token = token
        self.timeout = timeout
        self.last_ok: dict | None = None

    def wait_ready(self, seconds: float = 10.0) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((self.host, self.port), timeout=0.2):
                    return True
            except OSError:
                time.sleep(0.05)
        return False

    def post_raw(self, body: bytes, *, method: str = "POST") -> tuple[int, bytes]:
        req = urllib.request.Request(
            self.url, data=body if method == "POST" else None, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def send(self, state: dict, *, full: bool = False, token: str | None = None) -> tuple[int, bytes]:
        payload = copy.deepcopy(state)
        if not full and self.last_ok is not None:
            prev, added = _diff(self.last_ok, state)
            if prev:
                payload["previously"] = prev
            if added:
                payload["added"] = added
        tok = self.token if token is None else token
        if tok != "":
            payload["auth"] = {"token": tok}
        status, resp = self.post_raw(json.dumps(payload).encode("utf-8"))
        if 200 <= status < 300:
            self.last_ok = copy.deepcopy(state)
        return status, resp


def scripted_match(client: GsiClient, *, step_delay: float = 0.0, map_name: str = "de_mirage") -> dict:
    """Send a short match: warmup, 3 rounds, 4 kills, 1 death + spectated kill ignored, bomb plant/defuse, gameover."""
    frames = [
        snapshot(map_name=map_name, map_phase="warmup", map_round=0, round_phase="live", kills=2, deaths=1),
        snapshot(map_name=map_name, map_phase="live", map_round=0, round_phase="freezetime", kills=0, deaths=0, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=0, round_phase="live", kills=0, deaths=0, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=0, round_phase="live", kills=1, deaths=0, round_killhs=1, weapon="weapon_ak47"),
        snapshot(map_name=map_name, map_phase="live", map_round=0, round_phase="live", kills=2, deaths=0, round_killhs=1, weapon="weapon_ak47"),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=2, deaths=0, round_killhs=1),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="freezetime", kills=2, deaths=0, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="live", kills=2, deaths=0, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="live", kills=2, deaths=1, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="live", player_steamid=MATE_ID, kills=5, deaths=0, round_killhs=2, bomb="planted"),
        snapshot(map_name=map_name, map_phase="live", map_round=1, round_phase="live", player_steamid=MATE_ID, kills=7, deaths=0, round_killhs=3, bomb="defused"),
        snapshot(map_name=map_name, map_phase="live", map_round=2, round_phase="over", win_team="CT", player_steamid=MATE_ID, kills=7, deaths=0, round_killhs=3, bomb="defused"),
        snapshot(map_name=map_name, map_phase="live", map_round=2, round_phase="freezetime", kills=2, deaths=1, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=2, round_phase="live", kills=2, deaths=1, round_killhs=0),
        snapshot(map_name=map_name, map_phase="live", map_round=2, round_phase="live", kills=3, deaths=1, round_killhs=1, weapon="weapon_awp"),
        snapshot(map_name=map_name, map_phase="gameover", map_round=3, round_phase="over", win_team="T", kills=4, deaths=1, round_killhs=1, weapon="weapon_awp"),
    ]
    for i, frame in enumerate(frames):
        status, _ = client.send(frame)
        if status != 200:
            raise RuntimeError(f"payload {i} failed with HTTP {status}")
        if step_delay and i + 1 < len(frames):
            time.sleep(step_delay)
    return {"map": map_name, "rounds": 3, "kills": 4, "deaths": 1, "bombs": 2}


def two_maps_match(client: GsiClient, *, step_delay: float = 0.0) -> dict:
    """Play two maps back to back in one session so map 2 resets kill counters."""
    frames = [
        snapshot(map_name="de_mirage", map_phase="live", map_round=0, round_phase="freezetime", kills=0, deaths=0, round_killhs=0),
        snapshot(map_name="de_mirage", map_phase="live", map_round=0, round_phase="live", kills=1, deaths=0, round_killhs=1, weapon="weapon_ak47"),
        snapshot(map_name="de_mirage", map_phase="live", map_round=0, round_phase="live", kills=2, deaths=0, round_killhs=1, weapon="weapon_ak47"),
        snapshot(map_name="de_mirage", map_phase="gameover", map_round=1, round_phase="over", win_team="CT", kills=2, deaths=0, round_killhs=1),
        snapshot(map_name="de_nuke", map_phase="live", map_round=0, round_phase="freezetime", kills=0, deaths=0, round_killhs=0),
        snapshot(map_name="de_nuke", map_phase="live", map_round=0, round_phase="live", kills=1, deaths=0, round_killhs=0, weapon="weapon_m4a1"),
        snapshot(map_name="de_nuke", map_phase="gameover", map_round=1, round_phase="over", win_team="CT", kills=1, deaths=0, round_killhs=0),
    ]
    for i, frame in enumerate(frames):
        status, _ = client.send(frame)
        if status != 200:
            raise RuntimeError(f"payload {i} failed with HTTP {status}")
        if step_delay and i + 1 < len(frames):
            time.sleep(step_delay)
    return {"maps": ["de_mirage", "de_nuke"], "rounds": 2, "kills": 3}


def _read_default_token() -> str:
    path = Path.home() / ".config/clipdesk/cs2.token"
    return path.read_text(encoding="utf-8").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.environ.get("CLIPDESK_CS2_PORT", "8766")))
    parser.add_argument("--token", default=None)
    parser.add_argument("--step", type=float, default=0.2)
    parser.add_argument("--wait", type=float, default=10.0)
    parser.add_argument("--mode", choices=("match", "two-maps"), default="match")
    args = parser.parse_args()

    token = args.token if args.token is not None else _read_default_token()
    client = GsiClient(args.port, token)
    if args.wait and not client.wait_ready(args.wait):
        raise SystemExit(f"collector did not listen on 127.0.0.1:{args.port}")
    result = scripted_match(client, step_delay=args.step) if args.mode == "match" else two_maps_match(client, step_delay=args.step)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
