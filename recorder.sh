#!/usr/bin/env bash
# The clip desk became the `clipdesk` command. Hotkey and autostart lines that still point here are passed on
# to it, or told what to do when it isn't installed yet. Delete this file once nobody's lines point here.
[ -x ~/.local/bin/clipdesk ] && exec ~/.local/bin/clipdesk "$@"
notify-send -a "Clip desk" -u critical "Clip desk has moved, nothing is recording" \
    "Follow Update in its README: install it with uv, then point the Hyprland lines at ~/.local/bin/clipdesk."
exit 1
