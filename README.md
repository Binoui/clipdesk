# Clip desk

Steam-style background recording for World of Warcraft on Linux (Hyprland), plus a small web page to
scrub through your sessions and export trimmed clips.

- While `Wow.exe` runs, `gpu-screen-recorder` records the screen and WoW's own sound into 6 s HLS pieces.
  Nothing to start or stop; a crash loses at most the last few seconds.
- The oldest sessions are deleted once the folder passes a size cap (120 GB by default).
- **Alt+F10** opens the clip desk on the last 30 s. **Alt+F12** tags the moment right after a play.
  **Alt+F11** starts a new part of a long session.
- The clip desk reads WoW's combat log and draws lanes under the timeline: zone, bosses, group, your
  actions, kills and deaths. Exported clips get a `.json` beside them with the moments inside the clip.
- Stdlib Python, one HTML page, one bash script. Listens on 127.0.0.1 only.

## Needs

Hyprland, `gpu-screen-recorder`, `ffmpeg`, `jq`, `python3` (3.10+), `curl`, `libnotify`, systemd user session.
On Omarchy / Arch:

```bash
sudo pacman -S --needed ffmpeg jq python curl libnotify
yay -S gpu-screen-recorder      # AUR
```

## Install

```bash
git clone https://github.com/Binoui/clipdesk ~/.local/share/clipdesk
mkdir -p ~/Videos/wow-sessions
```

Add to `~/.config/hypr/hyprland.conf` (on Omarchy, `bindings.conf` and `autostart.conf` work too):

```ini
env = CLIPDESK_DIR,/home/YOU/Videos/wow-sessions
env = CLIPDESK_WOW,/path/to/World of Warcraft

exec-once = ~/.local/share/clipdesk/recorder.sh autostart

bind = ALT, F10, exec, ~/.local/share/clipdesk/recorder.sh open
bind = ALT, F11, exec, ~/.local/share/clipdesk/recorder.sh split
bind = ALT, F12, exec, ~/.local/share/clipdesk/recorder.sh tag
```

Reload Hyprland (or log out and back in), start WoW, and turn on combat logging in game (`/combatlog`)
if you want the timeline lanes.

## Update

```bash
git -C ~/.local/share/clipdesk pull
systemctl --user stop clipdesk wow-recorder   # they come back on the next Alt+F10 or login
```

## Settings

All optional, set as environment variables (the `env =` lines above). `recorder.sh` passes every
`CLIPDESK_*` and `GSR_*` variable on to both background services.

| Variable | Default | What |
| --- | --- | --- |
| `CLIPDESK_DIR` | `/mnt/storage/wow-sessions` | where sessions are recorded, **set this** |
| `CLIPDESK_INBOX` | `~/Videos/clipdesk` | where exported clips go |
| `CLIPDESK_WOW` | a Steam/Proton prefix path | your WoW install folder, for the combat logs (**set this**) |
| `CLIPDESK_CAP_GB` | `120` | delete the oldest sessions past this size |
| `CLIPDESK_PROC` | `Wow.exe` | process name that starts a recording |
| `CLIPDESK_PORT` | `8765` | clip desk port |
| `CLIPDESK_HOST` | (any) | only autostart on the machine with this hostname |
| `GSR_MONITOR` | DP-3 if present, else the focused one | monitor to record (`hyprctl monitors`) |

Game audio is captured from the PipeWire app named `World of Warcraft`. If your clips are silent,
check the name with `gpu-screen-recorder --list-application-audio` and change `-a` in `recorder.sh`.

## Files

- `recorder.sh`: the watcher (starts and stops `gpu-screen-recorder` with WoW, rotates old sessions) and the hotkeys.
- `server.py`: serves the clip desk, thumbnails and exports (ffmpeg stream copy, no re-encode).
- `wowlog.py`: reads `WoWCombatLog-*.txt` incrementally for the timeline.
- `index.html`: the page. `hls.min.js` is [hls.js](https://github.com/video-dev/hls.js) (Apache-2.0).

Logs: `journalctl --user -u wow-recorder -u clipdesk -f`.
