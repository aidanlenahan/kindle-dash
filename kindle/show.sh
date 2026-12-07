#!/bin/sh
# kindle-dash display helper. Runs ON the Kindle 4 (busybox 1.7 ash: keep it plain POSIX).
#   sh /mnt/us/kdash/show.sh partial|full   draw /var/tmp/kdash.png, print power state
#   sh /mnt/us/kdash/show.sh ensure         only make sure the button daemon is running, print power state
#   sh /mnt/us/kdash/show.sh stop           give the screen back to the normal Kindle UI
DIR=/mnt/us/kdash
IMG=/var/tmp/kdash.png
FLAG=/var/tmp/kdash.active
PIDFILE=/var/tmp/kdash-keys.pid
MODE=${1:-partial}

ensure_keys() {
    if [ -f "$PIDFILE" ] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
        return
    fi
    start-stop-daemon -S -b -m -p "$PIDFILE" -x /bin/sh -- -c "exec sh $DIR/keys.sh >>/var/tmp/kdash-keys.log 2>&1"
}

# One line for the renderer: "kdash-power <battery %> <1 if on a charger/USB, else 0>"
power() {
    cap=$(cat /sys/devices/system/yoshi_battery/yoshi_battery0/battery_capacity 2>/dev/null | tr -d '%')
    U=/sys/devices/platform/fsl-usb2-udc
    state=$(cat $U/charger_state 2>/dev/null)
    volts=$(cat $U/chrgraw_voltage 2>/dev/null)
    plug=0
    [ -n "$state" ] && [ "$state" != "0" ] && plug=1
    [ "${volts:-0}" -gt 3000 ] 2>/dev/null && plug=1
    echo "kdash-power ${cap:-0} $plug"
}

if [ "$MODE" = "stop" ]; then
    rm -f "$FLAG"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 >/dev/null 2>&1
    ( /etc/init.d/webreaderd start; /etc/init.d/browserd start; /etc/init.d/framework start ) >/dev/null 2>&1 &
    exit 0
fi

ensure_keys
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
    # webreader/browserd survive a framework stop and keep the keypad (event0) open,
    # which swallows the page and Menu buttons. The dashboard needs neither.
    /etc/init.d/browserd stop >/dev/null 2>&1
    /etc/init.d/webreaderd stop >/dev/null 2>&1
    touch "$FLAG"
    MODE=full
fi

if [ "$MODE" = "full" ]; then
    /usr/sbin/eips -f -g "$IMG" >/dev/null 2>&1
else
    /usr/sbin/eips -g "$IMG" >/dev/null 2>&1
fi

power
