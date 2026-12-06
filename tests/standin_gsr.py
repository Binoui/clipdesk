#!/usr/bin/env python3
"""Stand-in gpu-screen-recorder that writes real 1 s fMP4 HLS pieces via ffmpeg."""

import os
import signal
import subprocess
import sys
from pathlib import Path


def _output_path(argv: list[str]) -> Path:
    for i, arg in enumerate(argv):
        if arg == "-o" and i + 1 < len(argv):
            return Path(argv[i + 1])
    raise SystemExit("standin_gsr: missing -o <playlist>")


def _ensure_endlist(playlist: Path) -> None:
    try:
        text = playlist.read_text(encoding="utf-8")
    except OSError:
        return
    if "#EXT-X-ENDLIST" not in text:
        sep = "" if not text or text.endswith("\n") else "\n"
        playlist.write_text(text + sep + "#EXT-X-ENDLIST\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    calls = os.environ.get("CALLS")
    if calls:
        (Path(calls) / "gsr").write_text(" ".join(args) + "\n", encoding="utf-8")

    out = _output_path(args)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-re",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-g", "30", "-keyint_min", "30", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-f", "hls",
        "-hls_time", "1",
        "-hls_list_size", "0",
        "-hls_playlist_type", "event",
        "-hls_segment_type", "fmp4",
        "-hls_flags", "temp_file",
        "-hls_fmp4_init_filename", "init.mp4",
        "-hls_segment_filename", str(out.parent / "seg%05d.m4s"),
        str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
    stopping = False

    def stop(signum, frame) -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    try:
        while proc.poll() is None:
            try:
                proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                if stopping:
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    break
    finally:
        if stopping:
            _ensure_endlist(out)
    return 0 if stopping else (proc.returncode or 0)


if __name__ == "__main__":
    raise SystemExit(main())
