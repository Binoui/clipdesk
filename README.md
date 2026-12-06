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
- Python with no dependencies, and a page with no build step. Listens on 127.0.0.1 only.

## Needs

Hyprland, `gpu-screen-recorder`, `ffmpeg`, `uv`, `libnotify`, systemd user session.
On Omarchy / Arch:

```bash
sudo pacman -S --needed ffmpeg uv libnotify
yay -S gpu-screen-recorder      # AUR
```

## Install

```bash
uv tool install git+https://github.com/Binoui/clipdesk
mkdir -p ~/Videos/wow-sessions
```

That puts a `clipdesk` command in `~/.local/bin`. Add to `~/.config/hypr/hyprland.conf`
(on Omarchy, `bindings.conf` and `autostart.conf` work too):

```ini
env = CLIPDESK_DIR,/home/YOU/Videos/wow-sessions
env = CLIPDESK_WOW,/path/to/World of Warcraft

exec-once = ~/.local/bin/clipdesk autostart

bind = ALT, F10, exec, ~/.local/bin/clipdesk open
bind = ALT, F11, exec, ~/.local/bin/clipdesk split
bind = ALT, F12, exec, ~/.local/bin/clipdesk tag
```

Reload Hyprland (or log out and back in), start WoW, and turn on combat logging in game (`/combatlog`)
if you want the timeline lanes.

## Update

```bash
uv tool install --reinstall git+https://github.com/Binoui/clipdesk
systemctl --user stop clipdesk wow-recorder   # they come back on the next Alt+F10 or login
```

Coming from the version that was a git clone with `recorder.sh`: install as above, change the four
Hyprland lines from `.../recorder.sh <command>` to `~/.local/bin/clipdesk <command>`, stop the two
services once, and delete the clone. Until the lines are changed, the clone's `recorder.sh` passes them on
to the new command. Your sessions and clips stay as they are.

## Settings

All optional, set as environment variables (the `env =` lines above). Every `CLIPDESK_*` and `GSR_*`
variable is passed on to both background services.

| Variable | Default | What |
| --- | --- | --- |
| `CLIPDESK_DIR` | `/mnt/storage/wow-sessions` | where sessions are recorded, **set this** |
| `CLIPDESK_INBOX` | `~/Videos/clipdesk` | where exported clips go |
| `CLIPDESK_WOW` | a Steam/Proton prefix path | your WoW install folder, for the combat logs (**set this**) |
| `CLIPDESK_CAP_GB` | `120` | delete the oldest sessions past this size |
| `CLIPDESK_PROC` | `Wow.exe` | WoW process name that starts a recording |
| `CLIPDESK_AUDIO` | `World of Warcraft` | PipeWire application whose sound is recorded for WoW |
| `CLIPDESK_PORT` | `8765` | clip desk port |
| `CLIPDESK_HOST` | (any) | only autostart on the machine with this hostname |
| `GSR_MONITOR` | DP-3 if present, else the focused one | monitor to record (`hyprctl monitors`) |

If your clips are silent, check the application's name with `gpu-screen-recorder --list-application-audio`
and set `CLIPDESK_AUDIO` to it.

Logs: `journalctl --user -u wow-recorder -u clipdesk -f`.

## Working on it

```bash
git clone https://github.com/Binoui/clipdesk && cd clipdesk
uv run pytest                   # needs ffmpeg for the export tests
uv tool install --editable .    # the clipdesk command then runs this checkout
```

The tests build throwaway sessions and a combat log, start a real server on them and check what the
page gets, so they hold whatever the code behind the API looks like. The recorder is tested with a
stand-in for `gpu-screen-recorder`.

```
src/clipdesk/
  cli.py            the clipdesk command: hotkeys, autostart, the two services
  config.py         every setting, read once from the environment
  store.py          the sessions folder: pieces, parts, splits, tags, pruning (its layout is at the top)
  clock.py          the time bases: wall clock, session, part, clip
  recorder.py       starts and stops gpu-screen-recorder with the game
  timeline.py       the game's log lined up with a recording
  export.py         cutting a clip (ffmpeg stream copy, no re-encode) and its .json
  desk.py           what the page can ask for, as plain data
  server.py         HTTP around desk.py: one line per route
  ffmpeg.py         duration, one frame, a cut
  games/            the game registry
  games/wow/        WoW's combat log: parse.py reads a file as it grows, timeline.py builds the lanes
  web/              the page: index.html, style.css and one module per part of it (main.js lists them)
tests/

<sessions folder>/<start time>/game   the recorded game's id
```

Rules that keep it small:

- No runtime dependencies and no build step: the server is the standard library, the page is plain modules.
- The API and the page only speak part seconds. Every conversion goes through `clock.py`.
- A page module never calls another one to redraw. It changes `state.js` and says what changed.
- Only `store.py` knows the session layout, and only `games/` knows about a game's logs. A game registers a
  timeline builder with `build(t0, dur)`. The session's `game` file selects the builder. Older sessions
  without that file use WoW.

`web/hls.min.js` is [hls.js](https://github.com/video-dev/hls.js) (Apache-2.0).
