"""CS2 GSI collector and setup tests, verified through HTTP, CLI, Recorder, Desk, and files."""

import http.client
import json
import os
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from clipdesk.config import Config
from clipdesk.games import GAMES
from clipdesk.games.cs2.collect import Listener, setup
from clipdesk.recorder import Recorder
from clipdesk.store import HlsSession, Store
from conftest import STANDIN_GSR, Desk, free_port, make_session, make_steam_cs2, needs_ffmpeg
from standin_cs2 import LOCAL_ID, MATE_ID, GsiClient, scripted_match, snapshot, two_maps_match
from test_recorder import FAKE_GSR, wait_for

CLI = [sys.executable, "-m", "clipdesk"]
TOKEN = "a" * 32


def _read_events(session: Path) -> list[dict]:
    path = session / "events.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _strip_at(events: list[dict]) -> list[dict]:
    return [{k: v for k, v in e.items() if k != "at"} for e in events]


def _setup_env(home: Path, port: int, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLIPDESK_")}
    env["HOME"] = str(home)
    env["CLIPDESK_CS2_PORT"] = str(port)
    env.update(extra)
    return env


def test_scripted_match_writes_expected_events_and_timeline(desk, tmp_path):
    start = float(int(time.time() - 5))
    session_dir = make_session(desk.root, (6.0,) * 6, start=start, game="cs2")
    session = HlsSession(Store(desk.root), session_dir.name)
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        summary = scripted_match(client)
    finally:
        listener.close()

    events = _read_events(session_dir)
    assert _strip_at(events) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "round", "number": 1, "phase": "freezetime"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": True},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": False},
        {"kind": "round", "number": 1, "phase": "over", "result": "won"},
        {"kind": "round", "number": 2, "phase": "freezetime"},
        {"kind": "round", "number": 2, "phase": "live"},
        {"kind": "death"},
        {"kind": "bomb", "state": "planted"},
        {"kind": "bomb", "state": "defused"},
        {"kind": "round", "number": 2, "phase": "over", "result": "won"},
        {"kind": "round", "number": 3, "phase": "freezetime"},
        {"kind": "round", "number": 3, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_awp", "headshot": True},
        {"kind": "kill", "weapon": "weapon_awp", "headshot": False},
        {"kind": "round", "number": 3, "phase": "over", "result": "lost"},
        {"kind": "map"},
    ]
    assert all(isinstance(e["at"], (int, float)) for e in events)

    tl = desk.get(f"/api/timeline?name={session_dir.name}&part=0").json()
    assert tl["game"] == "cs2"
    map_lane = next(lane["spans"] for lane in tl["lanes"] if lane["id"] == "map")
    rounds_lane = next(lane["spans"] for lane in tl["lanes"] if lane["id"] == "rounds")
    assert [s["label"] for s in map_lane] == [summary["map"]]
    assert [(s["label"], s["kind"]) for s in rounds_lane] == [("1", "won"), ("2", "won"), ("3", "lost")]
    assert [m["kind"] for m in tl["moments"]].count("kill") == summary["kills"]
    assert [m["kind"] for m in tl["moments"]].count("death") == summary["deaths"]
    assert [m["kind"] for m in tl["moments"]].count("bomb") == summary["bombs"]


def test_spectated_player_kills_ignored_and_local_team_remembered(tmp_path):
    store = Store(tmp_path / "sessions")
    store.root.mkdir()
    session = store.begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        frames = [
            snapshot(map_round=0, round_phase="live", team="CT", kills=0, deaths=0, round_killhs=0),
            snapshot(map_round=0, round_phase="live", team="CT", kills=0, deaths=1, round_killhs=0),
            snapshot(map_round=0, round_phase="live", player_steamid=MATE_ID, team="CT", kills=4, deaths=0, round_killhs=2),
            snapshot(map_round=0, round_phase="live", player_steamid=MATE_ID, team="CT", kills=7, deaths=1, round_killhs=4, bomb="planted"),
            snapshot(map_round=1, round_phase="over", win_team="CT", player_steamid=MATE_ID, team="CT", kills=7, deaths=1, round_killhs=4, bomb="planted"),
            snapshot(map_round=1, round_phase="freezetime", player_steamid=LOCAL_ID, team="CT", kills=1, deaths=1, round_killhs=0),
            snapshot(map_round=1, round_phase="live", player_steamid=LOCAL_ID, team="CT", kills=2, deaths=1, round_killhs=1, weapon="weapon_deagle", weapon_state="reloading"),
        ]
        for frame in frames:
            assert client.send(frame)[0] == 200
    finally:
        listener.close()

    assert _strip_at(_read_events(session.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "death"},
        {"kind": "bomb", "state": "planted"},
        {"kind": "round", "number": 1, "phase": "over", "result": "won"},
        {"kind": "round", "number": 2, "phase": "freezetime"},
        {"kind": "round", "number": 2, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_deagle", "headshot": True},
    ]


def test_map_first_seen_at_gameover(tmp_path):
    session = Store(tmp_path).begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        frame = snapshot(map_phase="gameover", map_round=13, round_phase="over")
        for _ in range(2):
            assert client.send(frame)[0] == 200
    finally:
        listener.close()

    assert _strip_at(_read_events(session.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "map"},
    ]


def test_new_recording_uses_bomb_delta_without_reusing_kill_counts(tmp_path):
    first = Store(tmp_path / "first").begin("cs2")
    listener = Listener(0, TOKEN, first.add_events)
    client = GsiClient(listener.port, TOKEN)
    try:
        assert client.send(snapshot(round_phase="live", bomb="planted"))[0] == 200
    finally:
        listener.close()

    second = Store(tmp_path / "second").begin("cs2")
    listener = Listener(client.port, TOKEN, second.add_events)
    try:
        frame = snapshot(round_phase="live", bomb="defused", kills=2)
        assert client.send(frame)[0] == 200
        assert client.send(frame)[0] == 200
    finally:
        listener.close()

    assert _strip_at(_read_events(second.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "bomb", "state": "defused"},
    ]


@pytest.mark.parametrize("full", [False, True], ids=["delta", "full"])
def test_unchanged_bomb_state_does_not_repeat_at_round_open(tmp_path, full):
    session = Store(tmp_path).begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        frames = [
            snapshot(round_phase="live"),
            snapshot(round_phase="live", bomb="planted"),
            snapshot(map_round=1, round_phase="over", bomb="defused"),
            snapshot(map_round=1, round_phase="freezetime", bomb="defused"),
            snapshot(map_round=1, round_phase="live", bomb="planted"),
            snapshot(map_round=2, round_phase="over", bomb="exploded"),
            snapshot(map_round=2, round_phase="freezetime", bomb="exploded"),
        ]
        for frame in frames:
            assert client.send(frame, full=full)[0] == 200
    finally:
        listener.close()

    bombs = [event["state"] for event in _read_events(session.path) if event["kind"] == "bomb"]
    assert bombs == ["planted", "defused", "planted", "exploded"]


def test_short_append_leaves_no_events_and_can_retry(tmp_path, monkeypatch):
    session = Store(tmp_path).begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    write = os.write

    def short_write(fd, data):
        nonlocal short
        if short:
            short = False
            data = bytes(data)
            return write(fd, data[:data.index(b"\n") + 2])
        raise OSError("no space left")

    short = True
    try:
        client = GsiClient(listener.port, TOKEN)
        assert client.send(snapshot(map_phase="warmup"))[0] == 200
        path = session.path / "events.jsonl"
        before = path.read_bytes()
        frame = snapshot(round_phase="live", map_name="de_nuke")
        with monkeypatch.context() as patch:
            patch.setattr(os, "write", short_write)
            assert client.send(frame)[0] == 500
        assert path.read_bytes() == before
        assert client.send(frame)[0] == 200
    finally:
        listener.close()

    assert _strip_at(_read_events(session.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "map", "name": "de_nuke"},
        {"kind": "round", "number": 1, "phase": "live"},
    ]


def test_wrong_token_non_cs2_and_bad_requests_refused_and_write_nothing(tmp_path, capsys):
    store = Store(tmp_path / "sessions")
    store.root.mkdir()
    session = store.begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        assert client.send(snapshot(round_phase="live"), token="wrong" * 8)[0] == 401
        assert client.send(snapshot(round_phase="live"), token="")[0] == 401
        assert client.send(snapshot(appid=570, round_phase="live"))[0] == 403
        assert client.post_raw(b"not json")[0] == 400
        assert client.post_raw(b'{"value": NaN}')[0] == 400
        assert client.post_raw(b"[]")[0] == 400
        assert client.post_raw(b"", method="GET")[0] == 405
        assert not (session.path / "events.jsonl").exists()

        big = snapshot(round_phase="live")
        big["auth"] = {"token": TOKEN}
        big["pad"] = "x" * 2048
        raw = json.dumps(big).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", listener.port, timeout=1.0)
        try:
            conn.putrequest("POST", "/")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(raw)))
            conn.putheader("Expect", "100-continue")
            conn.endheaders()
            with conn.sock.makefile("rb") as response:
                assert response.readline() == b"HTTP/1.1 100 Continue\r\n"
                assert response.readline() == b"\r\n"
            conn.send(raw)
            with conn.getresponse() as response:
                assert response.status == 200
        finally:
            conn.close()
    finally:
        listener.close()

    out = capsys.readouterr().out
    assert "wrong auth token" in out and "not Counter-Strike 2" in out
    assert _strip_at(_read_events(session.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "round", "number": 1, "phase": "live"},
    ]


def test_counters_reset_on_new_map_match_boundaries_and_gaps(tmp_path):
    store = Store(tmp_path / "sessions")
    store.root.mkdir()
    session = store.begin("cs2")
    listener = Listener(0, TOKEN, session.add_events)
    try:
        client = GsiClient(listener.port, TOKEN)
        two_maps_match(client)

        extra = [
            (snapshot(map_name="de_nuke", map_phase="warmup", map_round=0, round_phase="live", kills=3), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=0, round_phase="freezetime", kills=0, deaths=0, round_killhs=0), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=0, round_phase="live", kills=2, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=2, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=3, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=2, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", include_match_stats=False), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=5, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=1, round_phase="over", win_team="CT", kills=7, deaths=0, round_killhs=1), True),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=11, round_phase="live", team="CT", kills=7, deaths=0, round_killhs=0), False),
            (snapshot(map_name="de_nuke", map_phase="intermission", map_round=12, round_phase="over", win_team="CT", team="T", kills=8, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="intermission", map_round=12, round_phase="over", win_team="CT", team="T", kills=8, deaths=0, round_killhs=1), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=12, round_phase="freezetime", team="T", kills=8, deaths=0, round_killhs=0), False),
            (snapshot(map_name=None, map_phase=None, map_round=None, include_player=False), False),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=14, round_phase="live", team="T", kills=10, deaths=2, round_killhs=1), True),
            (snapshot(map_name="de_nuke", map_phase="live", map_round=14, round_phase="live", team="T", kills=11, deaths=2, round_killhs=1), False),
        ]
        for frame, full in extra:
            assert client.send(frame, full=full)[0] == 200
    finally:
        listener.close()

    assert _strip_at(_read_events(session.path)) == [
        {"kind": "map", "name": "de_mirage"},
        {"kind": "round", "number": 1, "phase": "freezetime"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": True},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": False},
        {"kind": "round", "number": 1, "phase": "over", "result": "won"},
        {"kind": "map"},
        {"kind": "map", "name": "de_nuke"},
        {"kind": "round", "number": 1, "phase": "freezetime"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_m4a1", "headshot": False},
        {"kind": "round", "number": 1, "phase": "over", "result": "won"},
        {"kind": "map"},
        {"kind": "map", "name": "de_nuke"},
        {"kind": "round", "number": 1, "phase": "freezetime"},
        {"kind": "round", "number": 1, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": None},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": None},
        {"kind": "round", "number": 1, "phase": "over", "result": "won"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": False},
        {"kind": "round", "number": 12, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": True},
        {"kind": "round", "number": 12, "phase": "over", "result": "won"},
        {"kind": "round", "number": 13, "phase": "freezetime"},
        {"kind": "map"},
        {"kind": "map", "name": "de_nuke"},
        {"kind": "round", "number": 15, "phase": "live"},
        {"kind": "kill", "weapon": "weapon_ak47", "headshot": False},
    ]


def test_collector_frees_port_on_session_end_and_rebinds(tmp_path, fakes):
    fakes("gpu-screen-recorder", FAKE_GSR)
    home = tmp_path / "home"
    make_steam_cs2(home)
    port = free_port()
    root = tmp_path / "sessions"
    cfg = Config.from_env({
        "HOME": str(home), "CLIPDESK_DIR": str(root), "GSR_MONITOR": "HDMI-1",
        "CLIPDESK_CS2_PORT": str(port), "CLIPDESK_CS2_PROC": "standin-cs2-proc",
    })
    setup(cfg)
    token = (home / ".config/clipdesk/cs2.token").read_text(encoding="utf-8").strip()

    playing = [True]
    rec = Recorder(cfg, Store(root), running=lambda p: playing[0] and p == "standin-cs2-proc")
    rec.start()
    try:
        rec.tick()
        first = (root / ".live").read_text().strip()
        assert (root / first / "game").read_text() == "cs2\n"
        c1 = GsiClient(port, token)
        assert c1.send(snapshot(map_name="de_mirage", round_phase="live"))[0] == 200
        assert _strip_at(_read_events(root / first)) == [
            {"kind": "map", "name": "de_mirage"},
            {"kind": "round", "number": 1, "phase": "live"},
        ]

        playing[0] = False
        rec.tick()
        assert not (root / ".live").exists()
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))

        time.sleep(1.1)
        playing[0] = True
        rec.tick()
        second = (root / ".live").read_text().strip()
        assert second != first
        c2 = GsiClient(port, token)
        assert c2.send(snapshot(map_name="de_inferno", round_phase="live"))[0] == 200
        assert _strip_at(_read_events(root / second)) == [
            {"kind": "map", "name": "de_inferno"},
            {"kind": "round", "number": 1, "phase": "live"},
        ]
    finally:
        rec.stop()


def test_setup_writes_cfg_into_fake_steam_library_idempotently_and_fails_cleanly(tmp_path):
    home = tmp_path / "home"
    ext_lib = tmp_path / "extra-steam-library"
    _, cfg_path = make_steam_cs2(home, library=ext_lib)
    port = free_port()
    env = _setup_env(home, port)

    r1 = subprocess.run([*CLI, "setup", "cs2"], env=env, capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr
    assert r1.stdout.strip() == str(cfg_path)
    first_bytes = cfg_path.read_bytes()
    assert not first_bytes.startswith(b"\xef\xbb\xbf")
    text = first_bytes.decode("utf-8")
    assert f'"http://127.0.0.1:{port}"' in text
    token_path = home / ".config/clipdesk/cs2.token"
    token = token_path.read_text(encoding="utf-8").strip()
    assert token and f'"{token}"' in text
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    mtime_before = cfg_path.stat().st_mtime_ns

    r2 = subprocess.run([*CLI, "setup", "cs2"], env=env, capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr
    assert r2.stdout.strip() == str(cfg_path)
    assert cfg_path.read_bytes() == first_bytes
    assert cfg_path.stat().st_mtime_ns == mtime_before

    legacy_home = tmp_path / "legacy-home"
    _, legacy_cfg = make_steam_cs2(legacy_home, library=tmp_path / "legacy-lib", legacy=True)
    r_leg = subprocess.run([*CLI, "setup", "cs2"], env=_setup_env(legacy_home, port), capture_output=True, text=True)
    assert r_leg.returncode == 0 and r_leg.stdout.strip() == str(legacy_cfg)

    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    r_miss = subprocess.run([*CLI, "setup", "cs2"], env=_setup_env(empty_home, port), capture_output=True, text=True)
    assert r_miss.returncode != 0 and "CLIPDESK_CS2" in r_miss.stderr
    assert list(empty_home.iterdir()) == []

    r_bad = subprocess.run(
        [*CLI, "setup", "cs2"],
        env=_setup_env(home, port, CLIPDESK_CS2=str(tmp_path / "nope")),
        capture_output=True, text=True,
    )
    assert r_bad.returncode != 0 and "CLIPDESK_CS2" in r_bad.stderr


def test_unset_cs2_port_does_not_prevent_serving_existing_sessions(desk, monkeypatch):
    session = make_session(desk.root)
    monkeypatch.setenv("CLIPDESK_CS2_PORT", "")
    assert desk.get(f"/api/timeline?name={session.name}&part=0").status == 200


@needs_ffmpeg
def test_live_window_with_standin_gsr_shows_kill_in_timeline(tmp_path, monkeypatch):
    home = tmp_path / "home"
    make_steam_cs2(home)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    os.symlink(STANDIN_GSR, bin_dir / "gpu-screen-recorder")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    desk = Desk(tmp_path)
    port = free_port()
    cfg = Config.from_env({
        "HOME": str(home), "CLIPDESK_DIR": str(desk.root), "GSR_MONITOR": "HDMI-1",
        "CLIPDESK_CS2_PORT": str(port), "CLIPDESK_CS2_PROC": "standin-live-cs2",
    })
    setup(cfg)
    token = (home / ".config/clipdesk/cs2.token").read_text(encoding="utf-8").strip()

    store = Store(desk.root)
    rec = Recorder(cfg, store, running=lambda p: p == "standin-live-cs2")
    rec.start()
    try:
        rec.tick()
        name = store.live_name()
        assert name and (desk.root / name / "game").read_text() == "cs2\n"
        assert wait_for(lambda: len(HlsSession(store, name).pieces()[0]) >= 1, seconds=5.0)

        client = GsiClient(port, token)
        assert client.send(snapshot(map_name="de_mirage", map_phase="live", map_round=0, round_phase="live", kills=0, round_killhs=0))[0] == 200
        assert client.send(snapshot(map_name="de_mirage", map_phase="live", map_round=0, round_phase="live", kills=1, round_killhs=1, weapon="weapon_ak47"))[0] == 200

        desk.start()
        assert wait_for(
            lambda: any(m["kind"] == "kill" for m in desk.get(f"/api/timeline?name={name}&part=0").json()["moments"]),
            seconds=4.0,
        )
        tl = desk.get(f"/api/timeline?name={name}&part=0").json()
        assert tl["moments"] == [{"t": tl["moments"][0]["t"], "kind": "kill", "text": "Kill · AK47 · Headshot"}]
        assert next(lane["spans"] for lane in tl["lanes"] if lane["id"] == "map")[0]["label"] == "de_mirage"
    finally:
        desk.stop()
        rec.stop()


def test_wow_session_starts_no_collector(tmp_path, fakes):
    fakes("gpu-screen-recorder", FAKE_GSR)
    home = tmp_path / "home"
    make_steam_cs2(home)
    port = free_port()
    root = tmp_path / "sessions"
    cfg = Config.from_env({
        "HOME": str(home), "CLIPDESK_DIR": str(root), "GSR_MONITOR": "HDMI-1",
        "CLIPDESK_PROC": "standin-wow-proc", "CLIPDESK_CS2_PORT": str(port),
    })
    setup(cfg)
    rec = Recorder(cfg, Store(root), running=lambda p: p == "standin-wow-proc")
    rec.start()
    try:
        rec.tick()
        name = (root / ".live").read_text().strip()
        assert (root / name / "game").read_text() == "wow\n"
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                raise AssertionError("CS2 collector port should not be open during a WoW session")
        except ConnectionRefusedError:
            pass
        assert not (root / name / "events.jsonl").exists()
    finally:
        rec.stop()
