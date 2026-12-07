#!/bin/sh
# kindle-dash display helper. Runs ON the Kindle 4 (busybox 1.7 ash: keep it plain POSIX).
#   sh /mnt/us/kdash/show.sh partial|full   draw /var/tmp/kdash.png, print battery %
#   sh /mnt/us/kdash/show.sh stop           give the screen back to the normal Kindle UI
IMG=/var/tmp/kdash.png
FLAG=/var/tmp/kdash.active
MODE=${1:-partial}

if [ "$MODE" = "stop" ]; then
    rm -f "$FLAG"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 >/dev/null 2>&1
    /etc/init.d/framework start >/dev/null 2>&1
    exit 0
fi

# First draw since boot: take over the screen.
# Keep powerd running (battery/charging housekeeping) but stop it from sleeping the device,
# then stop the framework (home screen, screensaver) so nothing draws over the dashboard.
if [ ! -f "$FLAG" ]; then
    lipc-set-prop com.lab126.powerd preventScreenSaver 1 >/dev/null 2>&1
    /etc/init.d/framework stop >/dev/null 2>&1
    touch "$FLAG"
    MODE=full
fi

if [ "$MODE" = "full" ]; then
    /usr/sbin/eips -c >/dev/null 2>&1
    /usr/sbin/eips -f -g "$IMG" >/dev/null 2>&1
else
    /usr/sbin/eips -g "$IMG" >/dev/null 2>&1
fi

cat /sys/devices/system/yoshi_battery/yoshi_battery0/battery_capacity 2>/dev/null | tr -d '%'
