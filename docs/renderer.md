# Renderer

The renderer runs on **kindle-renderer**: a Proxmox LXC (unprivileged, Debian 12, 1 core / 512 MB,
`RENDERER_IP`, timezone `America/New_York`).

## How a frame gets to the screen
Every minute, `kindle-dash.timer` → `kindle-dash.service` runs `kdash.py update` as the `kdash` user:
1. It renders a 600×800 8-bit gray PNG (Pillow, DejaVu fonts) to `/opt/kindle-dash/state/dash.png`.
2. Over one SSH connection (key `/opt/kindle-dash/.ssh/kindle`), it pipes the PNG to the Kindle's
   `/var/tmp/kdash.png` (tmpfs, so no flash wear) and runs `sh /mnt/us/kdash/show.sh partial|full`.
3. `show.sh` (source: [kindle/show.sh](../kindle/show.sh)) draws it with `eips` and prints the battery %,
   which is saved to `state/kindle.json` for the next frame's footer.

A full (flashing) refresh happens every 30 minutes to clear ghosting; the other frames use partial
refreshes. A run takes about 0.5 s.

## Dedicated-display mode on the Kindle
On the first draw after each Kindle boot, `show.sh`:
- sets `lipc-set-prop com.lab126.powerd preventScreenSaver 1`, so it never sleeps and Wi-Fi stays up
  (powerd itself keeps running for battery housekeeping), and
- runs `/etc/init.d/framework stop`, so the home screen and screensaver can't draw over the dashboard.

The flag lives in `/var/tmp/kdash.active` (tmpfs), so a reboot resets it and the next push takes over again.
While the framework is stopped, **the Kindle's buttons and menus do nothing**. To get the normal UI back:
```
ssh root@KINDLE_IP 'sh /mnt/us/kdash/show.sh stop'      # and stop the timer first, see below
```
Or hold the power switch about 15 s to reboot. The renderer takes over again on its next push.

## Operating it (on kindle-renderer)
```
systemctl status kindle-dash.timer            # is it scheduled
journalctl -u kindle-dash.service -n 20       # recent runs / push errors
systemctl disable --now kindle-dash.timer     # pause the dashboard
kdash timer add Laundry 45m                   # timers: add NAME DURATION | list | clear [NAME]
```
`kdash` is an alias for `runuser -u kdash -- env KDASH_HOME=/opt/kindle-dash python3 /opt/kindle-dash/kdash.py`.

Config: `/opt/kindle-dash/config.toml` (template: [renderer/config.example.toml](../renderer/config.example.toml)).
Weather uses Open-Meteo (no key). Set `[weather] place = "City, State"` or `latitude`/`longitude`.

## Deploying changes from this repo
```
tar -cf - -C renderer kdash.py config.example.toml systemd | ssh root@RENDERER_IP \
  'cd /opt/kindle-dash && tar -xf - --no-same-owner && chown -R kdash:kdash . && \
   cp systemd/* /etc/systemd/system/ && systemctl daemon-reload'
ssh root@KINDLE_IP 'cat > /mnt/us/kdash/show.sh' < kindle/show.sh
```

## Tailscale
Installed on the container (1.106.4, `/dev/net/tun` is passed through). Hostname `kindle-renderer`.
