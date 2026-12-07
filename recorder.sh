#!/usr/bin/env bash
# Pépite (once clip desk) became the `pepite` command. Hotkey and autostart lines that still point here are passed
# on to it, or told what to do when it isn't installed yet. Delete this file once nobody's lines point here.
[ -x ~/.local/bin/pepite ] && exec ~/.local/bin/pepite "$@"
[ -x ~/.local/bin/clipdesk ] && exec ~/.local/bin/clipdesk "$@"
notify-send -a "Pépite" -u critical "Pépite has moved, nothing is recording" \
    "Follow Update in its README: install it with uv, then point the Hyprland lines at ~/.local/bin/pepite."
exit 1
