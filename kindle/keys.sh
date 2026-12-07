#!/bin/sh
# kindle-dash button daemon. Runs ON the Kindle 4 (busybox 1.7 ash: plain POSIX only).
# Reads raw input events, sends each button press to the renderer, draws the PNG it returns.
# Started (and kept alive) by show.sh; logs to /var/tmp/kdash-keys.log.
RENDERER=${KDASH_RENDERER:-http://RENDERER_IP:8080}
CURL=/mnt/us/usbnet/bin/curl
DIR=/mnt/us/kdash
FLAG=/var/tmp/kdash.active
LASTHOME=/var/tmp/kdash.lasthome

log() { echo "$(date '+%H:%M:%S') $*"; }

# Kindle 4 key codes (keypad on event0, 5-way on event1), as in KOReader's K4 map.
keyname() {
    case "$1" in
        191|109) echo pgfwd ;;   # left / right "next page"
        193|104) echo pgback ;;  # left / right "previous page"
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

send() {
    key=$1
    hdr=/var/tmp/kdash.hdr.$$
    img=/var/tmp/kdash.key.$$.png
    if ! $CURL -s -m 10 -D "$hdr" -o "$img" "$RENDERER/key?k=$key"; then
        log "renderer unreachable for $key"
        rm -f "$hdr" "$img"
        return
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
            return ;;
        reboot)
            rm -f "$img"
            /usr/sbin/eips -c >/dev/null 2>&1
            /usr/sbin/eips 10 18 "Restarting..." >/dev/null 2>&1
            sync
            shutdown -r now
            return ;;
    esac
    if [ -s "$img" ]; then
        mv -f "$img" /var/tmp/kdash.png
        sh $DIR/show.sh "${refresh:-partial}" >/dev/null
    else
        rm -f "$img"
    fi
}

handle() {
    key=$(keyname "$1")
    if [ -z "$key" ]; then
        log "unmapped key code $1"
        return
    fi
    if [ ! -f "$FLAG" ]; then
        # Normal Kindle mode: only a double-press of Home (within ~2 s) brings the dashboard back.
        [ "$key" = "home" ] || return
        now=$(date +%s)
        last=$(cat "$LASTHOME" 2>/dev/null || echo 0)
        echo "$now" > "$LASTHOME"
        if [ $((now - last)) -le 2 ]; then
            rm -f "$LASTHOME"
            send resume
        fi
        return
    fi
    send "$key"
}

watch() {
    dev=$1
    # Keep the device open on fd 3 for the whole loop. The keypad sends a scan event (EV_MSC)
    # just before each key event; opening the device per read (dd if=...) dropped the key
    # event that was still queued when dd closed it, so page and Menu never arrived.
    exec 3<"$dev"
    while :; do
        # struct input_event on 32-bit ARM: 8 bytes time, u16 type, u16 code, s32 value
        set -- $(dd bs=16 count=1 <&3 2>/dev/null | hexdump -v -e '8/2 "%u " "\n"')
        [ "$5" = "1" ] && [ "$7" = "1" ] && handle "$6"   # EV_KEY, pressed (ignore release/repeat)
        [ -z "$5" ] && sleep 1                            # device gone? don't spin
    done
}

log "starting, renderer $RENDERER"
watch /dev/input/event0 &
watch /dev/input/event1 &
wait
