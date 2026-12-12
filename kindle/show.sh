#!/bin/sh
# kindle-dash display helper. Runs ON the Kindle 4 (busybox 1.7 ash: keep it plain POSIX).
#   sh /mnt/us/kdash/show.sh partial|full   draw /var/tmp/kdash.png, print power state
#   sh /mnt/us/kdash/show.sh flash          timer alert: alternate kdash-flash-a/b.png with full
#                                           refreshes for ~5 s, then draw kdash.png (in the background)
#   sh /mnt/us/kdash/show.sh ensure         only make sure the button daemon is running, print power state
#   sh /mnt/us/kdash/show.sh stop           give the screen back to the normal Kindle UI
# The renderer may pass KDASH_TZ (POSIX TZ string) and KDASH_24 (1 = 24-hour clock) for the
# offline clock that keys.sh draws if the renderer goes quiet.
DIR=/mnt/us/kdash
IMG=/var/tmp/kdash.png
FLAG=/var/tmp/kdash.active
PIDFILE=/var/tmp/kdash-keys.pid
FLASHPID=/var/tmp/kdash-flash.pid
OFFLINE=/var/tmp/kdash.offline
MODE=${1:-partial}

ensure_keys() {
    if [ -f "$PIDFILE" ] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
        return
    fi
    start-stop-daemon -S -b -m -p "$PIDFILE" -x /bin/sh -- -c "exec sh $DIR/keys.sh >>/var/tmp/kdash-keys.log 2>&1"
}

# One line for the renderer: "kdash-power <battery %> <1 if on a charger/USB, else 0> <Wi-Fi link quality>"
power() {
    cap=$(cat /sys/devices/system/yoshi_battery/yoshi_battery0/battery_capacity 2>/dev/null | tr -d '%')
    U=/sys/devices/platform/fsl-usb2-udc
    state=$(cat $U/charger_state 2>/dev/null)
    volts=$(cat $U/chrgraw_voltage 2>/dev/null)
    plug=0
    [ -n "$state" ] && [ "$state" != "0" ] && plug=1
    [ "${volts:-0}" -gt 3000 ] 2>/dev/null && plug=1
    wifi=$(awk '/wlan0/{print int($3)}' /proc/net/wireless 2>/dev/null)
    echo "kdash-power ${cap:-0} $plug ${wifi:-0}"
}

# The renderer is alive: stamp it (keys.sh's offline watchdog reads this) and keep its clock settings.
# If the offline clock was showing, say so: the renderer then redraws in full.
seen() {
    cut -d' ' -f1 /proc/uptime > /var/tmp/kdash.lastpush
    [ -n "$KDASH_TZ" ] && echo "$KDASH_TZ" > /var/tmp/kdash.tz
    [ -n "$KDASH_24" ] && echo "$KDASH_24" > /var/tmp/kdash.clock24
    if [ -f "$OFFLINE" ]; then
        rm -f "$OFFLINE"
        echo "kdash-redraw"
        [ "$MODE" = "partial" ] && MODE=full
    fi
}

flash_running() {
    [ -f "$FLASHPID" ] && kill -0 "$(cat $FLASHPID)" 2>/dev/null
}

if [ "$MODE" = "stop" ]; then
    rm -f "$FLAG" "$OFFLINE"
    flash_running && kill "$(cat $FLASHPID)"
    rm -f "$FLASHPID"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 >/dev/null 2>&1
    ( /etc/init.d/webreaderd start; /etc/init.d/browserd start; /etc/init.d/framework start ) >/dev/null 2>&1 &
    exit 0
fi

ensure_keys
seen
if [ "$MODE" = "ensure" ]; then
    power
    exit 0
fi

# First draw since boot (or since "Use as a Kindle"): take over the screen.
# Keep powerd running (battery housekeeping) but stop it from sleeping the device,
# then stop the framework (home screen, screensaver) so nothing draws over the dashboard.
if [ ! -f "$FLAG" ]; then
    lipc-set-prop com.lab126.powerd preventScreenSaver 1 >/dev/null 2>&1
    /etc/init.d/framework stop >/dev/null 2>&1
    # webreader/browserd survive a framework stop; the dashboard needs neither.
    /etc/init.d/browserd stop >/dev/null 2>&1
    /etc/init.d/webreaderd stop >/dev/null 2>&1
    touch "$FLAG"
    [ "$MODE" = "flash" ] || MODE=full
fi

if [ "$MODE" = "flash" ]; then
    flash_running && kill "$(cat $FLASHPID)"
    # eips returns before the panel finishes; ~0.8 s per frame lets each full refresh land.
    ( n=0
      while [ $n -lt 3 ]; do
          /usr/sbin/eips -f -g /var/tmp/kdash-flash-a.png; usleep 800000
          /usr/sbin/eips -f -g /var/tmp/kdash-flash-b.png; usleep 800000
          n=$((n + 1))
      done
      /usr/sbin/eips -f -g "$IMG"
      rm -f "$FLASHPID" ) </dev/null >/dev/null 2>&1 &
    echo $! > "$FLASHPID"
    power
    exit 0
fi

# While the alert flashes, keep the newest frame for its last draw instead of drawing over it.
if ! flash_running; then
    if [ "$MODE" = "full" ]; then
        /usr/sbin/eips -f -g "$IMG" >/dev/null 2>&1
    else
        /usr/sbin/eips -g "$IMG" >/dev/null 2>&1
    fi
fi

power
