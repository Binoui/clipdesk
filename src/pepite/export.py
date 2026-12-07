"""Clips: cut from a session into the inbox, each with a .json beside it saying where it came from and
what happens in it.

Clip seconds are seconds into the exported file. The cut is a stream copy, which starts on the keyframe
before the start mark, so the file runs a little longer than asked and the extra is all at the front.
"""

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from . import ffmpeg
from .store import NotFound, Part, Session, Store
from .timeline import Timelines

CLIP = re.compile(r"^[\w.-]+\.mp4$")


class Inbox:
    def __init__(self, path: Path):
        self.path = path

    def clip(self, file: str) -> Path:
        if not CLIP.match(file):
            raise NotFound("no such clip")
        return self.path / file

    def clips(self) -> list[dict]:
        """Every clip's .json, newest first."""
        out = []
        for j in sorted(self.path.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                meta = json.loads(j.read_text())
            except (OSError, ValueError):
                continue
            file = meta.get("file") if isinstance(meta, dict) else None
            if isinstance(file, str) and (self.path / file).is_file():
                out.append(meta)
        return out

    def new_clip(self, day: str, label: str) -> Path:
        self.path.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "clip"
        n = 1
        while (self.path / f"{day}_{slug}-{n}.mp4").exists():
            n += 1
        return self.path / f"{day}_{slug}-{n}.mp4"


def clip_events(timelines: Timelines, session: Session, a: float, b: float, clip: Path) -> list[dict]:
    """The moments from session seconds a to b, in clip seconds."""
    lead = max(0.0, (ffmpeg.duration(clip) or (b - a)) - (b - a))
    events = timelines.events(session, a, b)
    for e in events:
        e["t"] = round(e["t"] + lead, 2)
    return events


def write(meta: dict, clip: Path) -> None:
    data = (json.dumps(meta, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    clip.with_suffix(".json").write_bytes(data)


def export(inbox: Inbox, timelines: Timelines, session: Session, part: Part, start: float, end: float,
           label: str, note: str) -> dict:
    """Cut part seconds start..end into a new clip."""
    clock = session.clock(part)
    a, b = clock.session(start), clock.session(end)
    with session.footage(a, b) as (src, at):
        dst = inbox.new_clip(session.day, label)
        ffmpeg.cut(src, at, b - a, dst)
    meta = {"file": dst.name, "session": session.name, "game": session.game, "part": part.index,
            "start": round(start, 3), "end": round(end, 3), "session_time": round(a, 3), "note": note,
            "exported": datetime.now().isoformat(timespec="seconds")}
    try:
        meta["events"] = clip_events(timelines, session, a, b, dst)
    except Exception:  # a combat log problem never costs the clip
        pass
    write(meta, dst)
    return meta


def retag(inbox: Inbox, store: Store, timeline_for: Callable[[str], Timelines | None]) -> None:
    """Add the game's moments to exported clips that don't have them yet."""
    for j in sorted(inbox.path.glob("*.json")):
        try:
            meta = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        clip = inbox.path / str(meta.get("file", ""))
        if "events" in meta or not clip.is_file():
            continue
        try:
            session = store.get(str(meta.get("session", "")))
            game_id = session.game
            timelines = timeline_for(game_id)
            if timelines is None:
                raise RuntimeError(f"unknown game {game_id!r}")
            a = meta.get("session_time")
            if a is None:  # the first clips only say which part and where in it
                a = session.clock(session.part(int(meta.get("part", 0)))).session(meta["start"])
            meta["events"] = clip_events(timelines, session, a, a + meta["end"] - meta["start"], clip)
        except (NotFound, RuntimeError, OSError, KeyError, ValueError) as e:
            print(f"{clip.name}: skipped ({e})")
            continue
        write(meta, clip)
        print(f"{clip.name}: {len(meta['events'])} events")
