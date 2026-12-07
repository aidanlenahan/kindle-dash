# Renderer

The renderer runs on **kindle-renderer**: a Proxmox LXC (unprivileged, Debian 12, 1 core / 512 MB,
`RENDERER_IP`, Tailscale `TAILSCALE_IP`, timezone `America/New_York`).

## Architecture
```
Kindle 4 (KINDLE_IP)                        kindle-renderer (RENDERER_IP)
┌──────────────────────────────┐   GET /key?k=pgfwd   ┌─────────────────────────────────┐
│ keys.sh: reads /dev/input/   │ ───────────────────▶ │ kdash.py serve (systemd)        │
│ event0 (keypad), event1      │ ◀─────────────────── │  · HTTP :8080, key → UI state   │
│ (5-way) with dd + hexdump    │  PNG + X-Kdash-*      │  · renders the frame (Pillow)   │
│ show.sh: eips draw, takeover │                      │  · every minute: push frame over │
│ /var/tmp = tmpfs (no wear)   │ ◀── ssh every minute ─│    SSH (cat > png; show.sh)     │
└──────────────────────────────┘                      └─────────────────────────────────┘
```
- **The renderer owns all state** (`state/ui.json`: mode, screen, menu, ZIP editor; `state/settings.json`;
  `state/timers.json`). The Kindle only forwards key presses and draws PNGs.
- Response headers: `X-Kdash-Refresh: partial|full`, `X-Kdash-Action: draw|kindle|reboot|takeover`.
- Only the Kindle's IP and localhost may call `/key` (`[server] allow` in config.toml).
- `keys.sh` keeps each input device open for the whole loop (`exec 3<dev`, then `dd bs=16 count=1 <&3`).
  The keypad sends a scan event (EV_MSC) right before every key event; opening the device per read
  dropped the queued key event, so page and Menu presses never arrived (the 5-way sends no scan events).
- On takeover, `show.sh` also stops `webreaderd` and `browserd` (they survive a framework stop and
  aren't needed). "Use as a Kindle" starts them again.
- On each push, `show.sh` restarts `keys.sh` (via `start-stop-daemon -b`) if it isn't running, so after a
  Kindle reboot, buttons work again within a minute, with no changes to the Kindle's root filesystem.

## Buttons
| Button | Screens | Menu | ZIP editor |
|---|---|---|---|
| Page fwd / back (either side) | next / previous screen | next / previous menu page | – |
| 5-way left / right | previous / next screen (moves the preset on Timers) | back / enter | move cursor |
| 5-way up / down | (move the preset on Timers) | move selection | change digit |
| 5-way press | (start the preset on Timers) | select | save, looks up the ZIP |
| Menu (☰) | open menu | close | cancel |
| Back | go to Home screen | up a level / close | cancel |
| Home | go to Home screen | close, go Home | – |
| Keyboard | full refresh (clear ghosting) | – | – |

On the sleep screen, any button only wakes the dashboard.

Key codes (KOReader's K4 map): pgfwd 191/109, pgback 193/104, home 102, back 158, menu 139, kbd 29,
up 103, down 108, left 105, right 106, press 194.

## Screens
1. **Home**: date, big clock, current weather, 12 h strip, timers.
2. **Big clock**: day, date, a time sized to fit, weather line, next timer.
3. **Weather**: current conditions, humidity, wind, sunrise/sunset, a 24 h temperature line over rain-chance bars, 7-day list.
4. **Timers**: running timers with progress bars, and a 5-way grid of your presets (default 5/10/15/25/45/60 min; 4 columns past 8) plus Clear all.
5. **Calendar**: month grid with today circled, day of year, ISO week, moon phase, sunrise/sunset.

Dark mode inverts the finished frame (`ImageOps.invert`). Auto switches at today's sunset/sunrise
(9pm–7am without weather data), and the switch triggers a full refresh.

A full refresh happens on every screen change, when a timer finishes, and every N minutes (a setting).

## Menu
Menus longer than 8 rows (or with set pages) show **◀ Page 2 of 4 ▶** and dots at the bottom of the
panel; the page buttons flip pages and the 5-way also scrolls across them.

Go to screen ▸ · Start a timer ▸ · Settings ▸ · Refresh screen · **Use as a Kindle** (restores the normal UI; **double-press Home** to bring
the dashboard back) · Restart Kindle ▸ (confirm) · Close menu.

Settings pages:
1. **Settings**: ZIP code, units °F/°C, 12/24-hour clock, timer alerts (ntfy), send a test alert.
2. **Display**: theme Light/Dark/Auto, full refresh interval, **sleep on battery**, **sleep when plugged in**
   (never / 1–60 min; defaults 10 min and never).
3–4. **Timer presets**: tick which of 1, 2, 3, 5, 10, 15, 20, 25, 30, 40, 45, 60, 90, 120 min appear.

**Screen timeout:** after that long with no button press, the renderer draws a sleep screen and stops the
minute updates (it still checks the button daemon and power every minute). Any button, or a timer
finishing, wakes it. `show.sh` reports `kdash-power <battery> <plugged>`; plugged comes from the USB
controller (`charger_state`, `chrgraw_voltage`). Plugging in when that timeout is "never" wakes it.

**Timer alerts (ntfy)**: turning it on creates a random topic (`kdash-xxxxxxxxxx`, shown
in the menu hint) to subscribe to in the ntfy app, and **Send a test alert**. A watcher checks timers every
5 s; when one finishes it sends the alert and pushes a full frame at once. Server, a fixed topic, a token and
priority can go in `[ntfy]` in config.toml.

ZIP codes are looked up with zippopotam.us (no key), then weather comes from Open-Meteo for those coordinates.

## Operating it (on kindle-renderer, as root)
```
systemctl status kindle-dash                  # key server + minute pusher
journalctl -u kindle-dash -f                  # live key presses / push errors
systemctl stop kindle-dash                    # pause (the Kindle keeps the last frame)
kdash timer add Laundry 45m                   # timers: add NAME DURATION | list | clear [NAME]
kdash render /tmp/x.png weather [menu|zip]    # preview a screen without the Kindle
```
On the Kindle: `/var/tmp/kdash-keys.log` (button daemon), `sh /mnt/us/kdash/show.sh stop` (normal UI).

## Deploying changes from this repo
```
tar -cf - -C renderer kdash.py config.example.toml systemd | ssh root@RENDERER_IP \
  'cd /opt/kindle-dash && tar -xf - --no-same-owner && chown -R kdash:kdash . && \
   cp systemd/kindle-dash.service /etc/systemd/system/ && systemctl daemon-reload && systemctl restart kindle-dash'
ssh root@KINDLE_IP 'cat > /mnt/us/kdash/show.sh' < kindle/show.sh
ssh root@KINDLE_IP 'cat > /mnt/us/kdash/keys.sh; kill $(cat /var/tmp/kdash-keys.pid)' < kindle/keys.sh
```
(After the kill, the next minute push restarts keys.sh.)
