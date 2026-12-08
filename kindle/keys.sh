#!/bin/sh
# kindle-dash button daemon. Runs ON the Kindle 4 (busybox 1.7 ash: plain POSIX only).
# Reads raw input events, sends each button press to the renderer, draws the PNG it returns.
# In the normal Kindle UI, a double-press of Home brings the dashboard back (on the dashboard the
# renderer turns that double-press into a "switch to the Kindle UI?" confirmation).
# A watchdog draws an offline clock when the renderer stops pushing frames.
# Started (and kept alive) by show.sh; logs to /var/tmp/kdash-keys.log.
DIR=/mnt/us/kdash
# Per-device settings, not in git: copy kdash.conf.example to /mnt/us/kdash/kdash.conf.
[ -f $DIR/kdash.conf ] && . $DIR/kdash.conf
RENDERER=${KDASH_RENDERER:-$RENDERER}
CURL=/mnt/us/usbnet/bin/curl
FBINK=/mnt/us/usbnet/bin/fbink
FLAG=/var/tmp/kdash.active          # dashboard owns the screen
LASTHOME=/var/tmp/kdash.lasthome
OFFLINE=/var/tmp/kdash.offline      # offline clock is on screen (holds the minute last drawn)
LASTPUSH=/var/tmp/kdash.lastpush    # uptime of the renderer's last push (written by show.sh)
FLASHPID=/var/tmp/kdash-flash.pid   # timer-done flash loop (show.sh flash)
FONT=/usr/java/lib/fonts/Caecilia_LT_65_Medium.ttf
FONTB=/usr/java/lib/fonts/Caecilia_LT_75_Bold.ttf
OFFLINE_AFTER=150                   # seconds without a push before the offline clock

log() { echo "$(date '+%H:%M:%S') $*"; }

# Kindle 4 key codes (keypad on event0, 5-way on event1).
keyname() {
    case "$1" in
        # Page buttons by position with the Kindle upright; the renderer picks the direction
        # (portrait: upper = back, lower = forward; landscape: left side = forward, right = back).
        193) echo pg_ul ;;   # upper left
        109) echo pg_ur ;;   # upper right
        104) echo pg_ll ;;   # lower left
        191) echo pg_lr ;;   # lower right
        102) echo home ;;
        158) echo back ;;
        139) echo menu ;;
        29)  echo kbd ;;
        103) echo up ;;
        108) echo down ;;
        105) echo left ;;
        106) echo right ;;
        194|28) echo select ;;
        *) echo "" ;;
    esac
}

# A line of text over whatever is on screen (also over the normal Kindle UI).
note() {
    $FBINK -q -m -h -t regular=$FONTB,px=24,top=700,bottom=30 -- "  $*  " >/dev/null 2>&1 \
        || /usr/sbin/eips 1 36 "$*" >/dev/null 2>&1
}

kill_flash() {
    if [ -f "$FLASHPID" ]; then
        kill "$(cat $FLASHPID)" 2>/dev/null
        rm -f "$FLASHPID"
    fi
}

# Ask the renderer for the frame after this key and draw it. Returns 1 if the renderer is unreachable.
send() {
    key=$1
    hdr=/var/tmp/kdash.hdr.$$
    img=/var/tmp/kdash.key.$$.png
    if ! $CURL -s -m 10 -D "$hdr" -o "$img" "$RENDERER/key?k=$key"; then
        log "renderer unreachable for $key"
        rm -f "$hdr" "$img"
        return 1
    fi
    action=$(sed -n 's/^X-Kdash-Action: *//p' "$hdr" | tr -d '\r')
    refresh=$(sed -n 's/^X-Kdash-Refresh: *//p' "$hdr" | tr -d '\r')
    rm -f "$hdr"
    log "$key -> ${action:-?} ${refresh:-?}"
    case "$action" in
        kindle)
            rm -f "$img"
            /usr/sbin/eips -c >/dev/null 2>&1
            sh $DIR/show.sh stop
            return 0 ;;
        reboot)
            rm -f "$img"
            /usr/sbin/eips -c >/dev/null 2>&1
            /usr/sbin/eips 10 18 "Restarting..." >/dev/null 2>&1
            sync
            shutdown -r now
            return 0 ;;
    esac
    if [ -s "$img" ]; then
        mv -f "$img" /var/tmp/kdash.png
        sh $DIR/show.sh "${refresh:-partial}" >/dev/null
    else
        rm -f "$img"
    fi
    return 0
}

to_dash() {
    log "back to the dashboard"
    send resume || note "Can't reach the dashboard - check Wi-Fi (Settings > Wi-Fi)"
}

handle() {
    key=$(keyname "$1")
    if [ -z "$key" ]; then
        log "unmapped key code $1"
        return
    fi
    kill_flash
    if [ ! -f "$FLAG" ]; then
        # Normal Kindle mode: a double-press of Home (within ~2 s) brings the dashboard back.
        [ "$key" = "home" ] || return
        now=$(date +%s)
        last=$(cat "$LASTHOME" 2>/dev/null || echo 0)
        echo "$now" > "$LASTHOME"
        if [ $((now - last)) -le 2 ]; then
            rm -f "$LASTHOME"
            to_dash
        fi
        return
    fi
    if [ -f "$OFFLINE" ] && [ "$key" = "select" ]; then
        log "offline: use as a Kindle"
        rm -f "$OFFLINE"
        /usr/sbin/eips -c >/dev/null 2>&1
        sh $DIR/show.sh stop
        return
    fi
    send "$key"
}

watch() {
    dev=$1
    # Keep the device open on fd 3 for the whole loop. The keypad sends a scan event (EV_MSC)
    # just before each key event; opening the device per read dropped the queued key event.
    exec 3<"$dev"
    while :; do
        # struct input_event on 32-bit ARM: 8 bytes time, u16 type, u16 code, s32 value
        set -- $(dd bs=16 count=1 <&3 2>/dev/null | hexdump -v -e '8/2 "%u " "\n"')
        [ "$5" = "1" ] && [ "$7" = "1" ] && handle "$6"   # EV_KEY, pressed (ignore release)
        [ -z "$5" ] && sleep 1                           # device gone? don't spin
    done
}

# ---- offline clock: drawn when the renderer hasn't pushed for OFFLINE_AFTER seconds

draw_offline() {
    tz=$(cat /var/tmp/kdash.tz 2>/dev/null)
    if [ "$(cat /var/tmp/kdash.clock24 2>/dev/null)" = "1" ]; then
        t=$(TZ="$tz" date +%H:%M); ampm=""
    else
        t=$(TZ="$tz" date +%I:%M); t=${t#0}; ampm=$(TZ="$tz" date +%p)
    fi
    day=$(TZ="$tz" date "+%A, %B %d" | sed 's/ 0/ /')
    since=$(cat /var/tmp/kdash.offline-since 2>/dev/null)
    $FBINK -q -c -b
    $FBINK -q -b -m -t regular=$FONT,px=40,top=130 -- "$day"
    $FBINK -q -b -m -t regular=$FONTB,px=200,top=220 -- "$t"
    [ -n "$ampm" ] && $FBINK -q -b -m -t regular=$FONT,px=46,top=470 -- "$ampm"
    $FBINK -q -b -m -t regular=$FONT,px=24,top=580 -- "Offline since $since: can't reach the dashboard"
    $FBINK -q -b -m -h -t regular=$FONTB,px=30,top=650 -- "  Press the 5-way to use as a Kindle  "
    $FBINK -q -b -m -t regular=$FONT,px=20,top=730 -- "Comes back on its own when the renderer is reachable"
    if [ "$1" = "full" ]; then $FBINK -q -s -f; else $FBINK -q -s; fi
}

offline_watch() {
    while :; do
        sleep 20
        if [ ! -f "$FLAG" ] || [ -f "$FLASHPID" ]; then continue; fi
        last=$(cut -d. -f1 "$LASTPUSH" 2>/dev/null)
        [ -z "$last" ] && continue
        up=$(cut -d. -f1 /proc/uptime)
        [ $((up - last)) -lt $OFFLINE_AFTER ] && continue
        minute=$(date +%M)
        if [ ! -f "$OFFLINE" ]; then
            tz=$(cat /var/tmp/kdash.tz 2>/dev/null)
            TZ="$tz" date "+%I:%M %p" | sed 's/^0//' > /var/tmp/kdash.offline-since
            log "renderer silent for $((up - last)) s: offline clock"
            echo "$minute" > "$OFFLINE"
            draw_offline full
        elif [ "$(cat $OFFLINE)" != "$minute" ]; then
            echo "$minute" > "$OFFLINE"
            draw_offline partial
        fi
    done
}

if [ -z "$RENDERER" ]; then
    log "no RENDERER set: copy kdash.conf.example to $DIR/kdash.conf"
    exit 1
fi
log "starting, renderer $RENDERER"
watch /dev/input/event0 &
watch /dev/input/event1 &
offline_watch &
wait
