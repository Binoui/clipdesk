"""Records sessions for registered games, like Steam's background recording.

While the game runs, gpu-screen-recorder writes a session folder: pieces of about 6 s and a playlist that
grows (store.py has the layout). The clip desk plays that directly, live or finished, and a crash loses only
the last piece. The oldest sessions are deleted when the folder passes the cap.
"""

import json
import signal
import subprocess
import sys
import time
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from .config import Config
from .games import GAMES, Collector, Game
from .store import HlsSession, Store

TICK = 3.0        # seconds between looks at whether the game is running
PRUNE_EVERY = 20  # ticks
STOP_WAIT = 15.0  # seconds the recorder gets to finish its last piece


def log(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def game_running(proc: str) -> bool:
    """Is a process with exactly this name running? (The name, so a notification quoting the path doesn't count.)"""
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                if (p / "comm").read_text().strip() == proc:
                    return True
            except OSError:
                pass
    return False


def monitor(cfg: Config) -> str:
    """GSR_MONITOR wins; else DP-3 (where games go on the author's setup); else the focused monitor."""
    if cfg.monitor:
        return cfg.monitor
    try:
        monitors = json.loads(subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True).stdout)
    except (OSError, ValueError):
        monitors = []
    if any(m.get("name") == "DP-3" for m in monitors):
        return "DP-3"
    return next((m["name"] for m in monitors if m.get("focused")), "DP-3")


def command(cfg: Config, session: HlsSession, audio: str) -> list[str]:
    hls = {"hls_time": 6, "hls_list_size": 0, "hls_playlist_type": "event", "hls_segment_type": "fmp4",
           "hls_fmp4_init_filename": "init.mp4", "hls_segment_filename": session.path / "seg%05d.m4s"}
    return ["gpu-screen-recorder", "-w", monitor(cfg), "-f", "60", "-k", "h264", "-q", "very_high", "-bm", "qp",
            "-keyint", "1",  # a keyframe every second: clips are cut there without re-encoding
            "-c", "hls", "-a", f"app:{audio}", "-ac", "aac",
            "-ffmpeg-opts", ";".join(f"{k}={v}" for k, v in hls.items()), "-o", str(session.path / "index.m3u8")]


class Recorder:
    def __init__(self, cfg: Config, store: Store, running=game_running, *, games: Iterable[Game] | None = None):
        self.cfg, self.store, self.running = cfg, store, running
        self.games = tuple(GAMES.values() if games is None else games)
        self.game: Game | None = None
        self.gsr: subprocess.Popen | None = None
        self.collector: Collector | None = None
        self.ticks = 0

    def start(self) -> None:
        """Tidy up after whatever ended the last run."""
        self.store.root.mkdir(parents=True, exist_ok=True)
        self.store.end()
        self.tidy()

    def tidy(self) -> None:
        for name in self.store.finalize():
            log(f"closed {name}")
        for name in self.store.prune(self.cfg.cap):
            log(f"rotate out {name}")

    def tick(self) -> None:
        if self.game and self.gsr and self.gsr.poll() is not None:
            log(f"{self.game.title} recorder exited on its own")
            self.stop()
            self.tidy()
        if self.game:
            if not any(self.running(proc) for proc in self.game.procs(self.cfg)):
                log(f"{self.game.title} closed, stopping")
                self.stop()
                self.tidy()
        else:
            for game in self.games:
                if any(self.running(proc) for proc in game.procs(self.cfg)):
                    session = self.store.begin(game.id)
                    log(f"{game.title} running, recording {session.name}")
                    self.gsr = subprocess.Popen(command(self.cfg, session, game.audio(self.cfg)))
                    self.game = game
                    if game.collector is not None:
                        try:
                            self.collector = game.collector(self.cfg, session.add_events)
                        except Exception as e:
                            log(f"{game.title} events off: {e}")
                    break
        self.ticks += 1
        if self.ticks % PRUNE_EVERY == 0:
            self.tidy()

    def stop(self) -> None:
        try:
            if self.gsr:
                self.gsr.send_signal(signal.SIGINT)  # it closes the playlist and exits
                try:
                    self.gsr.wait(STOP_WAIT)
                except subprocess.TimeoutExpired:  # stuck: the next tidy closes the playlist instead
                    log("recorder did not stop, killing it")
                    self.gsr.kill()
                    self.gsr.wait()
        finally:
            self.gsr = None
            try:
                if self.collector is not None:
                    self.collector.close()
            except Exception as e:
                log(f"could not close event collector: {e}")
            finally:
                self.collector = None
                self.game = None
                self.store.end()


def watch(cfg: Config) -> None:
    rec = Recorder(cfg, Store(cfg.sessions))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    rec.start()
    try:
        while True:
            rec.tick()
            time.sleep(TICK)
    except KeyboardInterrupt:
        pass
    finally:
        rec.stop()
