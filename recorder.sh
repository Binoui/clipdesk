#!/usr/bin/env bash
# Records every WoW session to disk, like Steam's background recording.
#   recorder.sh autostart   start the watcher and the clip desk server (only on $CLIPDESK_HOST, if set)
#   recorder.sh open        start both if they aren't running, then open the clip desk (Alt+F10)
#   recorder.sh split       start a new part of the live session (Alt+F11); no gap, it is only a mark
#   recorder.sh tag         tag this moment of the live session (Alt+F12), right after a play worth clipping
#   recorder.sh watch       the watcher loop itself (run by autostart)
# While Wow.exe runs, gpu-screen-recorder writes $DIR/<start time>/: 6 s pieces (seg*.m4s) and a
# growing playlist (index.m3u8). The clip desk plays that directly, live or finished; a crash loses
# only the last piece. The oldest sessions are deleted when the folder passes $CAP_GB.

DIR=${CLIPDESK_DIR:-/mnt/storage/wow-sessions}
CAP_GB=${CLIPDESK_CAP_GB:-120}
PROC=${CLIPDESK_PROC:-Wow.exe}   # process name, so notifications quoting the path don't count
HERE=$(dirname "$(realpath "$0")")

monitor() {
    # GSR_MONITOR wins; else DP-3 (where games go on the author's setup); else the focused monitor
    local mons focused
    mons=$(hyprctl monitors -j 2>/dev/null)
    focused=$(jq -r '.[] | select(.focused) | .name' <<<"$mons" 2>/dev/null)
    if [ -n "$GSR_MONITOR" ]; then echo "$GSR_MONITOR"
    elif jq -e '.[] | select(.name == "DP-3")' <<<"$mons" >/dev/null 2>&1; then echo DP-3
    elif [ -n "$focused" ]; then echo "$focused"
    else echo DP-3
    fi
}

log() { echo "$(date +%T) $*"; }

# Close the playlists of sessions that ended without the recorder doing it (crash, power cut),
# and drop sessions that never got a piece.
finalize() {
    local live d
    live=$(cat "$DIR/.live" 2>/dev/null)
    for d in "$DIR"/*/; do
        d=${d%/}
        [ -d "$d" ] && [ "$(basename "$d")" != "$live" ] || continue
        if [ -f "$d/index.m3u8" ]; then
            grep -q '^#EXT-X-ENDLIST' "$d/index.m3u8" || { echo '#EXT-X-ENDLIST' >> "$d/index.m3u8"; log "closed $(basename "$d")"; }
        elif [ -z "$(find "$d" -name 'seg*.m4s' -print -quit)" ]; then
            rm -rf "$d"
        fi
    done
}

# Old single-file sessions (.mkv) from the first version: remux to .mp4. Slow, so run in the background.
remux_old() {
    local f out
    for f in "$DIR"/*.mkv; do
        [ -e "$f" ] || continue
        out=${f%.mkv}.mp4
        log "remux $(basename "$f")"
        if ffmpeg -hide_banner -loglevel error -y -i "$f" -map 0 -c copy "$out.part.mp4" && [ -s "$out.part.mp4" ]; then
            mv "$out.part.mp4" "$out" && rm -f "$f"
        else
            rm -f "$out.part.mp4"; log "remux failed, keeping $(basename "$f")"
        fi
    done
}

# Delete the oldest sessions (names are start times) until the folder fits the cap. Never the live one.
prune() {
    local live cap total size e
    live=$(cat "$DIR/.live" 2>/dev/null)
    cap=$((CAP_GB * 1024 * 1024 * 1024))
    total=$(du -sb --exclude='.*' "$DIR" 2>/dev/null | cut -f1)
    [ -n "$total" ] || return
    for e in $(find "$DIR" -mindepth 1 -maxdepth 1 ! -name '.*' -printf '%f\n' | sort); do
        [ "$total" -le "$cap" ] && break
        [ "$e" = "$live" ] && continue
        size=$(du -sb "$DIR/$e" | cut -f1)
        log "rotate out $e"
        rm -rf "${DIR:?}/$e"
        total=$((total - size))
    done
}

watch() {
    mkdir -p "$DIR"
    rm -f "$DIR/.live"
    rm -rf "$DIR/.cache"   # previews from the old single-file version
    local gsr= ticks=0 name
    stop_gsr() { [ -n "$gsr" ] && kill -INT "$gsr" 2>/dev/null && wait "$gsr"; gsr=; rm -f "$DIR/.live"; }
    trap 'stop_gsr; exit 0' TERM INT
    finalize; prune
    remux_old &
    while :; do
        if [ -n "$gsr" ] && ! kill -0 "$gsr" 2>/dev/null; then
            log "recorder exited on its own"; gsr=; rm -f "$DIR/.live"; finalize
        fi
        if pgrep -x "$PROC" >/dev/null; then
            if [ -z "$gsr" ]; then
                name=$(date +%F_%H-%M-%S)
                mkdir -p "$DIR/$name"
                echo "$name" > "$DIR/.live"
                log "WoW running, recording $name"
                gpu-screen-recorder -w "$(monitor)" -f 60 -k h264 -q very_high -bm qp -keyint 1 \
                    -c hls -a "app:World of Warcraft" -ac aac \
                    -ffmpeg-opts "hls_time=6;hls_list_size=0;hls_playlist_type=event;hls_segment_type=fmp4;hls_fmp4_init_filename=init.mp4;hls_segment_filename=$DIR/$name/seg%05d.m4s" \
                    -o "$DIR/$name/index.m3u8" &
                gsr=$!
            fi
        elif [ -n "$gsr" ]; then
            log "WoW closed, stopping"
            stop_gsr; finalize; prune
        fi
        ticks=$((ticks + 1))
        [ $((ticks % 20)) -eq 0 ] && prune
        sleep 3 & wait $!
    done
}

ensure() {
    local v envs=()   # pass the CLIPDESK_* and GSR_* settings on to both services
    for v in $(compgen -e | grep -E '^(CLIPDESK_|GSR_)'); do envs+=(-E "$v"); done
    systemctl --user is-active --quiet wow-recorder || systemd-run --user --unit=wow-recorder --collect -q \
        -E WAYLAND_DISPLAY -E XDG_RUNTIME_DIR -E HYPRLAND_INSTANCE_SIGNATURE -E PATH "${envs[@]}" "$HERE/recorder.sh" watch
    systemctl --user is-active --quiet clipdesk || systemd-run --user --unit=clipdesk --collect -q \
        -E PATH "${envs[@]}" -E "PYTHONPATH=$HERE/src" python3 -m clipdesk serve
    for _ in 1 2 3 4 5 6 7 8 9 10; do curl -s -o /dev/null 127.0.0.1:${CLIPDESK_PORT:-8765}/api/state && return; sleep 0.3; done
}

case "$1" in
    autostart) [ -z "$CLIPDESK_HOST" ] || [ "$(cat /etc/hostname)" = "$CLIPDESK_HOST" ] && ensure ;;
    open) ensure; xdg-open http://127.0.0.1:${CLIPDESK_PORT:-8765} ;;
    split)
        ensure
        r=$(curl -s -XPOST 127.0.0.1:${CLIPDESK_PORT:-8765}/api/split -d '{}')
        if part=$(jq -er '.part' <<<"$r" 2>/dev/null); then msg="Part $((part + 1)) started"
        else msg=$(jq -r '.error // "clip desk not answering"' <<<"$r" 2>/dev/null || echo "clip desk not answering")
        fi
        notify-send -a "Clip desk" -t 2500 -i media-record "$msg" &
        ;;
    tag)
        ensure
        r=$(curl -s -XPOST 127.0.0.1:${CLIPDESK_PORT:-8765}/api/tag -d '{}')
        if n=$(jq -er '.count' <<<"$r" 2>/dev/null); then msg="Tagged ($n this session)"
        else msg=$(jq -r '.error // "clip desk not answering"' <<<"$r" 2>/dev/null || echo "clip desk not answering")
        fi
        notify-send -a "Clip desk" -t 1500 -i bookmark-new "$msg" &
        ;;
    watch) watch ;;
    *) echo "usage: $0 autostart|open|split|tag|watch" >&2; exit 2 ;;
esac
