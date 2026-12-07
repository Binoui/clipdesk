"""Every setting, read once from the environment. The README's table lists them."""

import os
from dataclasses import dataclass
from pathlib import Path

_AUTHOR_INBOX = Path.home() / "Documents/projects/wow-videos/inbox"
_AUTHOR_WOW = (Path.home() / ".local/share/Steam/steamapps/compatdata/3603117959/pfx/drive_c"
               / "Program Files (x86)/World of Warcraft")


@dataclass(frozen=True)
class Config:
    sessions: Path  # CLIPDESK_DIR: where sessions are recorded
    inbox: Path     # CLIPDESK_INBOX: where exported clips go
    wow: Path       # CLIPDESK_WOW: the WoW install folder, for its combat logs
    port: int       # CLIPDESK_PORT
    cap: int        # CLIPDESK_CAP_GB, in bytes: the oldest sessions are deleted past this
    proc: str | None  # CLIPDESK_PROC: override the WoW process whose presence starts a recording
    host: str       # CLIPDESK_HOST: autostart only on the machine with this hostname
    monitor: str    # GSR_MONITOR: the monitor to record
    audio: str | None  # CLIPDESK_AUDIO: override the WoW PipeWire application whose sound is recorded
    cs2: Path | None  # CLIPDESK_CS2: the CS2 install folder, when Steam's library list misses it
    cs2_port: int | None  # CLIPDESK_CS2_PORT: loopback port for CS2 Game State Integration POSTs
    cs2_proc: str | None  # CLIPDESK_CS2_PROC: override the CS2 process whose presence starts a recording
    home: Path      # HOME: user home for Steam discovery and the CS2 auth token

    @classmethod
    def from_env(cls, env=os.environ) -> "Config":
        home = Path(env["HOME"]) if env.get("HOME") else Path.home()
        try:
            cs2_port = int(env.get("CLIPDESK_CS2_PORT") or "8766")
        except ValueError:
            cs2_port = None
        return cls(
            sessions=Path(env.get("CLIPDESK_DIR", "/mnt/storage/wow-sessions")),
            inbox=Path(env.get("CLIPDESK_INBOX",
                               _AUTHOR_INBOX if _AUTHOR_INBOX.is_dir() else Path.home() / "Videos/clipdesk")),
            wow=Path(env.get("CLIPDESK_WOW", _AUTHOR_WOW)),
            port=int(env.get("CLIPDESK_PORT", "8765")),
            cap=int(float(env.get("CLIPDESK_CAP_GB", "120")) * 1024 ** 3),
            proc=env.get("CLIPDESK_PROC"),
            host=env.get("CLIPDESK_HOST", ""),
            monitor=env.get("GSR_MONITOR", ""),
            audio=env.get("CLIPDESK_AUDIO"),
            cs2=Path(env["CLIPDESK_CS2"]) if env.get("CLIPDESK_CS2") else None,
            cs2_port=cs2_port,
            cs2_proc=env.get("CLIPDESK_CS2_PROC"),
            home=home,
        )
