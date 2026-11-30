"""Clip desk: browse recorded WoW sessions and export trimmed clips. Stdlib only.

Serves http://127.0.0.1:8765. Sessions come from recorder.sh: a folder of 6 s pieces and a playlist per
session (older sessions are single .mp4 files). A session can be split into parts (Alt+F11 or the page's
button); a split is a piece number in <session>/splits, and each part is served as its own playlist.
Clips go to $CLIPDESK_INBOX (default ~/Videos/clipdesk).

Game timeline: wowlog.py reads WoW's combat log (local wall-clock times) and the server lines it up with the
recording's clock, for the lanes under the strip (where you are, bosses, group, action, moments). Each
exported clip's .json gets the moments inside it as clip-relative times. `python3 server.py tag` adds them to older clips.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script's folder off the path
import wowlog  # noqa: E402

DIR = Path(os.environ.get("CLIPDESK_DIR", "/mnt/storage/wow-sessions"))
_WOW_VIDEOS = Path.home() / "Documents/projects/wow-videos/inbox"  # the author's setup
INBOX = Path(os.environ.get("CLIPDESK_INBOX", _WOW_VIDEOS if _WOW_VIDEOS.is_dir() else Path.home() / "Videos/clipdesk"))
PORT = int(os.environ.get("CLIPDESK_PORT", "8765"))
HERE = Path(__file__).resolve().parent
SESSION = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(\.mp4|\.mkv)?$")
PIECE = re.compile(r"^(init\.mp4|seg\d+\.m4s)$")
CLIP = re.compile(r"^[\w.-]+\.mp4$")
TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".m4s": "video/iso.segment", ".mp4": "video/mp4",
         ".js": "text/javascript", ".html": "text/html; charset=utf-8", ".jpg": "image/jpeg"}
MP4_STEP = 6.0  # thumbnail spacing for old single-file sessions
CAP = int(float(os.environ.get("CLIPDESK_CAP_GB", "120")) * 1024 ** 3)  # recorder.sh deletes the oldest past this
SUMMARY_TTL = 60.0  # a part's summary is rebuilt at most this often (15 s while it records)
_summaries: dict[tuple[str, int], tuple[float, int, dict]] = {}
_durations: dict[tuple[str, int], float | None] = {}
_pieces: dict[str, tuple[tuple[float, int], list]] = {}
_thumb_slots = threading.Semaphore(3)
_split_lock = threading.Lock()


def mp4_duration(p: Path) -> float | None:
    key = (str(p), p.stat().st_size)
    if key not in _durations:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                           capture_output=True, text=True)
        try:
            _durations[key] = float(r.stdout.strip())
        except ValueError:
            _durations[key] = None
    return _durations[key]


def pieces(d: Path) -> tuple[list[tuple[float, float, str]], bool]:
    """(start, length, file) of every finished piece in a session's playlist, and whether it is closed."""
    pl = d / "index.m3u8"
    st = pl.stat()
    key = (st.st_mtime, st.st_size)
    hit = _pieces.get(str(d))
    if hit and hit[0] == key:
        return hit[1]
    out, t = [], 0.0
    text = pl.read_text()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#EXTINF:") and i + 1 < len(lines):
            length = float(line[8:].split(",")[0])
            out.append((t, length, lines[i + 1].strip()))
            t += length
    res = (out, "#EXT-X-ENDLIST" in text)
    _pieces[str(d)] = (key, res)
    return res


def splits(d: Path) -> list[int]:
    try:
        return sorted({int(x) for x in (d / "splits").read_text().split() if x.isdigit() and int(x) > 0})
    except OSError:
        return []


def live_name() -> str:
    try:
        return (DIR / ".live").read_text().strip()
    except OSError:
        return ""


def parts(d: Path, live: bool) -> list[dict]:
    """Parts of a piece-based session: piece ranges [first, end) between splits."""
    ps, closed = pieces(d)
    bounds = [0] + [s for s in splits(d) if s < len(ps) or live] + [len(ps)]
    out = []
    for k in range(len(bounds) - 1):
        first, end = bounds[k], max(bounds[k], bounds[k + 1])
        is_live = live and not closed and k == len(bounds) - 2
        if end <= first and not is_live:
            continue
        offset = ps[first][0] if first < len(ps) else (ps[-1][0] + ps[-1][1] if ps else 0.0)
        dur = sum(p[1] for p in ps[first:end])
        out.append({"part": len(out), "first": first, "end": end, "offset": offset, "duration": dur, "live": is_live})
    return out


def find_part(name: str, part: int) -> dict:
    d = DIR / name
    if d.is_dir():
        ps = parts(d, name == live_name())
        if 0 <= part < len(ps):
            return ps[part]
        raise RuntimeError("no such part")
    return {"part": 0, "first": 0, "end": 0, "offset": 0.0, "duration": mp4_duration(d) or 0.0, "live": False}


def summary(name: str, part: dict) -> dict:
    """What a part holds, for the session list: the places you went, kills, deaths, bosses."""
    dur = part["duration"] or 0.0
    key, now = (name, part["part"]), time.time()
    hit = _summaries.get(key)
    if hit and hit[1] == int(dur) and now - hit[0] < (15.0 if part["live"] else SUMMARY_TTL):
        return hit[2]
    try:
        tl = wowlog.build(rec_start(name) + part["offset"], dur)
    except Exception:  # a combat log problem never costs the list
        return {}
    places: dict[str, dict] = {}
    for s in tl["location"]:
        if s["kind"] != "world":
            places.setdefault(s["name"], {"name": s["name"], "kind": s["kind"], "n": 0})["n"] += 1
    if not places:  # open world only: the two zones you spent the longest in
        spent: dict[str, float] = {}
        for s in tl["location"]:
            spent[s["name"]] = spent.get(s["name"], 0.0) + s["b"] - s["a"]
        places = {n: {"name": n, "kind": "world", "n": 1} for n in sorted(spent, key=lambda n: -spent[n])[:2]}
    kills = [m for m in tl["moments"] if m["kind"] == "kill"]
    count = lambda kind: sum(m["kind"] == kind for m in tl["moments"])
    out = {"places": list(places.values()), "kills": len(kills), "multi": sum(m.get("multi") == 2 for m in kills),
           "deaths": count("death"), "bosses": count("boss")}
    _summaries[key] = (now, int(dur), out)
    return out


def sessions() -> list[dict]:
    live = live_name()
    out = []
    for p in sorted(DIR.iterdir(), key=lambda p: p.name, reverse=True) if DIR.exists() else []:
        if not SESSION.match(p.name):
            continue
        if p.is_dir():
            if not (p / "index.m3u8").exists():
                continue
            size = sum(f.stat().st_size for f in p.iterdir() if f.is_file())
            ps = parts(p, p.name == live)
            tg = tags(p.name)
            for i, x in enumerate(ps):
                end = ps[i + 1]["offset"] if i + 1 < len(ps) else float("inf")
                x["tags"] = sum(x["offset"] <= t < end for t in tg)
                x["summary"] = summary(p.name, x)
            out.append({"name": p.name, "kind": "hls", "live": p.name == live, "size": size,
                        "duration": sum(x["duration"] for x in ps), "parts": ps, "tags": len(tg)})
        elif p.suffix == ".mp4":
            dur = mp4_duration(p)
            part = {"part": 0, "offset": 0.0, "duration": dur, "live": False}
            part["summary"] = summary(p.name, part)
            out.append({"name": p.name, "kind": "mp4", "live": False, "size": p.stat().st_size, "duration": dur,
                        "parts": [part]})
        elif p.suffix == ".mkv":  # old single-file session waiting for the recorder to remux it
            out.append({"name": p.name, "kind": "pending", "live": False, "size": p.stat().st_size,
                        "duration": None, "parts": []})
    return out


def disk(sess: list[dict]) -> dict:
    """How full the folder is, and for each session how much more can be recorded before the recorder's
    prune (oldest first, never the live one) deletes it. rate is bytes per hour of play, from what is there."""
    used = sum(s["size"] for s in sess)
    rec = [(s["size"], s["duration"]) for s in sess if s["duration"] and s["duration"] > 600]
    rate = sum(a for a, _ in rec) / sum(b for _, b in rec) * 3600 if rec else None
    older = 0
    for s in sorted(sess, key=lambda s: s["name"]):
        if not s["live"]:
            s["room"] = max(0, CAP - used + older)
            older += s["size"]
    return {"used": used, "cap": CAP, "rate": rate}


def part_info(name: str, part: int) -> dict:
    """What the player needs for one part: its playlist, where each piece starts (for thumbnails), where the
    part sits in the session (offset) and the wall-clock time of its first frame (t0, for clock labels)."""
    d = DIR / name
    if d.is_dir():
        pt = find_part(name, part)
        ps, _ = pieces(d)
        starts = [p[0] - pt["offset"] for p in ps[pt["first"]:pt["end"]]]
        return {"url": f"/s/{name}/part{part}.m3u8", "first": pt["first"], "starts": starts,
                "duration": pt["duration"], "live": pt["live"], "offset": pt["offset"],
                "t0": rec_start(name) + pt["offset"]}
    dur = mp4_duration(d) or 0.0
    return {"url": f"/s/{name}", "first": 0, "starts": [i * MP4_STEP for i in range(int(dur // MP4_STEP) + 1)],
            "duration": dur, "live": False, "offset": 0.0, "t0": rec_start(name)}


def part_playlist(name: str, part: int) -> str:
    d = DIR / name
    pt = find_part(name, part)
    ps, _ = pieces(d)
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{max([7] + [int(p[1]) + 1 for p in ps])}",
             f"#EXT-X-MEDIA-SEQUENCE:{pt['first']}", "#EXT-X-PLAYLIST-TYPE:EVENT", "#EXT-X-INDEPENDENT-SEGMENTS",
             '#EXT-X-MAP:URI="init.mp4"']
    for p in ps[pt["first"]:pt["end"]]:
        lines += [f"#EXTINF:{p[1]:.6f},", p[2]]
    if not pt["live"]:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def split_now() -> dict:
    """Start a new part of the live session at the piece being recorded right now."""
    name = live_name()
    d = DIR / name
    if not name or not d.is_dir():
        raise RuntimeError("nothing is recording")
    with _split_lock:
        ps, _ = pieces(d)
        at = len(ps)  # the piece in progress opens the new part, so it starts a few seconds before the press
        old = splits(d)
        if at == 0 or (old and old[-1] >= at):
            raise RuntimeError("a new part just started")
        with (d / "splits").open("a") as f:
            f.write(f"{at}\n")
    return {"name": name, "part": len(parts(d, True)) - 1}


def thumb(name: str, seg: int) -> Path:
    d = DIR / name
    if d.is_dir():
        out = d / "thumbs" / f"{seg:05d}.jpg"
        src = ["-i", f"concat:{d / 'init.mp4'}|{d / f'seg{seg:05d}.m4s'}"]
        if not (d / f"seg{seg:05d}.m4s").exists():
            raise FileNotFoundError
    else:
        out = DIR / ".thumbs" / name / f"{seg:05d}.jpg"
        src = ["-ss", f"{seg * MP4_STEP:.3f}", "-i", str(d)]
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    with _thumb_slots:
        if not out.exists():
            tmp = out.with_suffix(".part.jpg")
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *src, "-frames:v", "1",
                            "-vf", "scale=320:-2", "-q:v", "5", str(tmp)], capture_output=True)
            if not tmp.exists():
                raise FileNotFoundError
            tmp.replace(out)
    return out


def rec_start(name: str) -> float:
    """Wall-clock time of the session's first frame. The folder is named a moment before the recorder starts;
    the first piece's write time minus its length is the real start (checked to ~0.15 s against a kill)."""
    base = datetime.strptime(name[:19], "%Y-%m-%d_%H-%M-%S").timestamp()
    d = DIR / name
    if d.is_dir():
        try:
            ps, _ = pieces(d)
            t = (d / ps[0][2]).stat().st_mtime - ps[0][1] if ps else base
            if abs(t - base) < 30:  # pieces copied or touched later: keep the name's time
                return t
        except OSError:
            pass
    return base


def session_events(name: str, a: float, b: float) -> list[dict]:
    """Combat log moments and your tags from a to b seconds into the session; t is in seconds from a."""
    evs = wowlog.build(rec_start(name) + a, b - a)["moments"]
    evs += [{"t": round(t - a, 3), "kind": "tag"} for t in tags(name) if a <= t <= b]
    return sorted(evs, key=lambda e: e["t"])


def tags(name: str) -> list[float]:
    """Moments tagged with Alt+F12 while playing, in session seconds. Stored as wall-clock times in <session>/tags."""
    try:
        stamps = [float(x) for x in (DIR / name / "tags").read_text().split()]
    except (OSError, ValueError):
        return []
    t0 = rec_start(name)
    return sorted(round(s - t0, 3) for s in stamps)


def tag_now() -> dict:
    """Tag the moment that is being recorded right now."""
    name = live_name()
    d = DIR / name
    if not name or not d.is_dir():
        raise RuntimeError("nothing is recording")
    now = time.time()
    with (d / "tags").open("a") as f:
        f.write(f"{now:.3f}\n")
    t = now - rec_start(name)
    ps = parts(d, True)
    part = max([p for p in ps if p["offset"] <= t] or ps[:1], key=lambda p: p["offset"]) if ps else {"part": 0, "offset": 0}
    return {"name": name, "part": part["part"], "t": round(t - part["offset"], 3), "count": len(tags(name))}


def part_timeline(name: str, part: int) -> dict:
    """The timeline lanes of one part, in seconds into the part, plus its tags."""
    pt = find_part(name, part)
    tl = wowlog.build(rec_start(name) + pt["offset"], pt["duration"])
    end = float("inf") if pt["live"] else pt["offset"] + pt["duration"]
    tl["tags"] = [round(t - pt["offset"], 3) for t in tags(name) if pt["offset"] <= t <= end]
    return tl


def clip_events(name: str, a: float, b: float, clip: Path) -> list[dict]:
    """Moments inside a clip, in seconds into the clip file. The stream-copy cut starts on the keyframe before
    the start mark, so the file runs a little longer than b - a, and that extra is at the front."""
    lead = max(0.0, (mp4_duration(clip) or (b - a)) - (b - a))
    evs = session_events(name, a, b)
    for e in evs:
        e["t"] = round(e["t"] + lead, 2)
    return evs


def tag_old() -> None:
    """Add combat log events to exported clips that don't have them yet."""
    for j in sorted(INBOX.glob("*.json")):
        try:
            meta = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        name, clip = str(meta.get("session", "")), INBOX / str(meta.get("file", ""))
        if "events" in meta or not SESSION.match(name) or not clip.is_file():
            continue
        a = meta.get("session_time")
        try:
            if a is None:
                part = int(meta.get("part", 0))
                a = (find_part(name, part)["offset"] if part else 0.0) + meta["start"]
            meta["events"] = clip_events(name, a, a + meta["end"] - meta["start"], clip)
        except (RuntimeError, OSError, KeyError, ValueError) as e:
            print(f"{clip.name}: skipped ({e})")
            continue
        j.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        print(f"{clip.name}: {len(meta['events'])} events")


def clips() -> list[dict]:
    out = []
    for j in sorted(INBOX.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        if (INBOX / meta.get("file", "")).exists():
            out.append(meta)
    return out


def export(name: str, part: int, start: float, end: float, label: str, note: str) -> dict:
    """start/end are seconds into the part."""
    src = DIR / name
    tmp = None
    base = find_part(name, part)["offset"]
    a, b = base + start, base + end
    offset = a
    if src.is_dir():
        # join only the pieces the clip needs into one file, so the cut lands on the 1 s keyframe
        # before the start mark instead of the 6 s piece boundary
        ps, _ = pieces(src)
        use = [p for p in ps if p[0] + p[1] > a and p[0] < b]
        if not use or not all(PIECE.match(p[2]) for p in use):
            raise RuntimeError("that part of the session isn't recorded yet")
        offset = a - use[0][0]
        tmp = src / f".export-{datetime.now().timestamp():.6f}.mp4"
        with tmp.open("wb") as out:
            for f in ["init.mp4"] + [p[2] for p in use]:
                out.write((src / f).read_bytes())
        src = tmp
    INBOX.mkdir(parents=True, exist_ok=True)
    day = name[:10]
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "clip"
    n = 1
    while (INBOX / f"{day}_{slug}-{n}.mp4").exists():
        n += 1
    dst = INBOX / f"{day}_{slug}-{n}.mp4"
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{offset:.3f}", "-i", str(src),
                            "-t", f"{b - a:.3f}", "-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero",
                            "-movflags", "+faststart", str(dst)], capture_output=True, text=True)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    if r.returncode != 0 or not dst.exists():
        dst.unlink(missing_ok=True)
        raise RuntimeError(r.stderr.strip() or "ffmpeg failed")
    meta = {"file": dst.name, "session": name, "part": part, "start": round(start, 3), "end": round(end, 3),
            "session_time": round(a, 3), "note": note, "exported": datetime.now().isoformat(timespec="seconds")}
    try:
        meta["events"] = clip_events(name, a, b, dst)
    except Exception:  # a combat log problem never costs the clip
        pass
    dst.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    return meta


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        self.send_body(json.dumps(obj).encode(), "application/json", code)

    def send_body(self, body: bytes, ctype: str, code=200, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, p: Path, cache: str | None = None):
        ctype = TYPES.get(p.suffix, "application/octet-stream")
        try:
            f = p.open("rb")
        except OSError:
            return self.send_error(404)
        with f:
            size = os.fstat(f.fileno()).st_size
            start, end = 0, size - 1
            m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and (m[1] or m[2]) and size:
                if m[1]:
                    start = min(int(m[1]), size - 1)
                    end = min(int(m[2]), size - 1) if m[2] else size - 1
                else:
                    start = max(0, size - int(m[2]))
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(max(0, end - start + 1)))
            if cache or p.suffix == ".html":
                self.send_header("Cache-Control", cache or "no-store")
            self.end_headers()
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        path, _, query = self.path.partition("?")
        q = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
        parts_ = path.strip("/").split("/")
        try:
            if parts_ == [""]:
                return self.send_file(HERE / "index.html")
            if parts_ == ["hls.min.js"]:
                return self.send_file(HERE / "hls.min.js", "max-age=86400")
            if parts_ == ["api", "state"]:
                sess = sessions()
                return self.send_json({"sessions": sess, "clips": clips(), "inbox": str(INBOX),
                                       "live": live_name(), "disk": disk(sess)})
            if parts_ == ["api", "part"] and SESSION.match(q.get("name", "")):
                return self.send_json(part_info(q["name"], int(q.get("part", 0))))
            if parts_ == ["api", "timeline"] and SESSION.match(q.get("name", "")):
                return self.send_json(part_timeline(q["name"], int(q.get("part", 0))))
            if parts_[0] == "s" and len(parts_) == 2 and SESSION.match(parts_[1]) and parts_[1].endswith(".mp4"):
                return self.send_file(DIR / parts_[1])
            if parts_[0] == "s" and len(parts_) == 3 and SESSION.match(parts_[1]):
                m = re.match(r"^part(\d+)\.m3u8$", parts_[2])
                if m:
                    return self.send_body(part_playlist(parts_[1], int(m[1])).encode(), TYPES[".m3u8"])
                if PIECE.match(parts_[2]):
                    return self.send_file(DIR / parts_[1] / parts_[2], "max-age=86400")
            m = re.match(r"^(\d+)\.jpg$", parts_[2]) if parts_[0] == "t" and len(parts_) == 3 else None
            if m and SESSION.match(parts_[1]):
                return self.send_file(thumb(parts_[1], int(m[1])), "max-age=86400")
            if parts_[0] == "clip" and len(parts_) == 2 and CLIP.match(parts_[1]):
                return self.send_file(INBOX / parts_[1])
        except (FileNotFoundError, RuntimeError, ValueError):
            return self.send_error(404)
        self.send_error(404)

    def do_POST(self):
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/split":
                return self.send_json(split_now())
            if self.path == "/api/tag":
                return self.send_json(tag_now())
            name = str(req.get("name", ""))
            if not SESSION.match(name) or name.endswith(".mkv") or not (DIR / name).exists():
                return self.send_json({"error": "no such session"}, 404)
            if self.path == "/api/export":
                start, end = float(req["start"]), float(req["end"])
                if end - start < 0.5:
                    return self.send_json({"error": "the clip is shorter than half a second"}, 400)
                return self.send_json(export(name, int(req.get("part", 0)), start, end,
                                             str(req.get("label", "")), str(req.get("note", ""))))
            self.send_json({"error": "unknown endpoint"}, 404)
        except Exception as e:  # report every failure to the page
            self.send_json({"error": str(e)}, 500)


if __name__ == "__main__":
    if sys.argv[1:] == ["tag"]:
        sys.exit(tag_old())
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
