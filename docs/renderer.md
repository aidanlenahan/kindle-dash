# Renderer

The renderer runs on **kindle-renderer**: a Proxmox LXC (unprivileged, Debian 12, 1 core / 512 MB,
`RENDERER_IP`, optionally on Tailscale, in your local timezone).

## Architecture
```
Kindle 4 (KINDLE_IP)                            kindle-renderer (RENDERER_IP)  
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
- `show.sh` modes: `partial`, `full`, `flash` (timer alert), `ensure` (daemon + power only), `stop`.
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
| Button | Screens | Menu | Screen browser | ZIP editor |
|---|---|---|---|---|
| Page buttons (upper = back, lower = forward; reversed in landscape with the 5-way on the left) | previous / next screen | previous / next menu page | previous / next page of 9 | – |
| 5-way left / right | previous / next screen (unless the screen uses them) | back / enter | move | move cursor |
| 5-way up / down | used by interactive screens | move selection | move | change digit |
| 5-way press | used by interactive screens | select | open the screen | save, looks up the ZIP |
| Menu (☰) | open menu | close | close all | cancel |
| Back | go to your Home screen (Timers: stops the selected timer) | up a level / close | back to the menu | cancel |
| Home | go to your Home screen; **double-press: "Switch to the Kindle UI?"** | close, go Home; **on a screen in Screens ▸: make it the Home button** | make it the Home button | – |
| Keyboard | full refresh (Timers: restart the selected timer) | – | – | – |

On the sleep screen, any button only wakes the dashboard. While a timer alert flashes, any button stops
the flash; Back dismisses the alert box. In landscape the 5-way follows the screen
(pushing toward what's now "up" on screen moves up).

Key codes (Kindle upright): page buttons 193 upper left, 109 upper right, 104 lower left, 191 lower right
(keys.sh sends them as `pg_ul`/`pg_ur`/`pg_ll`/`pg_lr` and the renderer picks the direction by orientation), home 102, back 158, menu 139,
kbd 29, up 103, down 108, left 105, right 106, press 194.

## Screens (24, each in portrait and landscape)
| # | Screen | What it shows | Data |
|---|---|---|---|
| 1 | Home | date, big clock, weather, hourly strip, timers | Open-Meteo |
| 2 | Big clock | day, date, a time sized to fit, weather, next timer | |
| 3 | Analog clock | watch face, date window, weather sub-dial | |
| 4 | Word clock | the time spelled out in a letter grid (5-min steps, corner dots for the minutes between) | |
| 5 | Flip clock | split-flap style hour and minute cards | |
| 6 | Poster | huge weekday and date, time, the weather as a sentence | |
| 7 | Weather | current conditions, 24 h temperature line over rain bars, 7-day list | Open-Meteo |
| 8 | Weather art | a big drawn weather icon, temperature, 6 upcoming slots | Open-Meteo |
| 9 | Rain, next 2 h | 15-minute precipitation bars and a "rain starting at…" line, hourly table | Open-Meteo `minutely_15` |
| 10 | Air & sun | US AQI gauge, PM2.5/PM10/ozone/NO₂/UV, pollen (Europe only), sun-elevation curve with golden hours, moon phase | Open-Meteo air quality (no key), computed sun |
| 11 | Calendar | month grid (dots on days with events), day of year, week, moon, sun | |
| 12 | Agenda | upcoming events grouped by day | your ICS link(s) |
| 13 | Year progress | day / week / month / year bars, one dot per day of the year | |
| 14 | Timers | up to 4 timers, a 3×3 grid of 6–8 presets + Clear all | |
| 15 | Focus | pomodoro ring: press start/pause, Back reset, up/down focus length; sessions today, 7-day bars, ntfy alerts at each switch | |
| 16 | Habits | daily checklist (press ticks), 7-day dots, streaks; resets at midnight | `[habits]` |
| 17 | Tally | 4 counters: right/press +1, left −1, 7-day bars; resets at midnight | `[tally]` |
| 18 | Message board | notes posted from your phone to an ntfy topic (shown on the screen); up/down browse, press deletes | ntfy |
| 19 | World clocks | 6 analog faces (dark at night), offset, today/tomorrow | `[worldclock]` |
| 20 | On this day | Wikipedia's featured article and today's historical events | Wikipedia (no key) |
| 21 | Headlines | up to 60 headlines, 8 a page in portrait; up/down scrolls (a bar shows where you are), landscape shows the selected story's photo and summary on the right. Press opens the story: title, photo and the article text (fetched reader-style, page furniture filtered out, cached 6 h), up/down pages, left/right other stories, Back returns | `[news]` feeds (BBC World, NPR default) |
| 22 | Homelab | TCP check per host every minute: up/down, latency, 60-minute uptime strip | `[homelab]` hosts |
| 23 | Now playing | Spotify: cover art (dithered to 16 grays), title, artist, album, progress, device; press play/pause, up/down previous/next (Premium); **Keyboard opens your playlists** (up/down, left/right a
page, press plays it on the active device or the first one Spotify knows; needs `playlist-read-private`, so
tokens from before need `kdash spotify-auth` once more). Polled every 10 s while shown; redrawn when the track, play state, shuffle, repeat or volume changes, and every 30 s while playing so the progress bar moves. Shows shuffle / repeat / volume | `[spotify]` + `kdash spotify-auth` |
| 24 | Stocks | up to 8 tickers: price, day change, intraday sparkline (dotted = previous close). Up/down picks one (in two columns, left/right move across; past the edge they switch screens), press opens its chart: 1D/5D/1M/6M/1Y/5Y (left/right), day and 52-week range, volume; up/down moves to the next stock, Back returns | Yahoo Finance chart endpoint, no key; may be delayed |

**Timers:** at most 4 at once (the grid greys out when full); the same preset can run more than once.
5-way up from the grid selects a timer: **Back** stops it (or dismisses a finished one), **Keyboard**
restarts it. A finished timer stays (DONE, with a countdown) for 5 minutes, then clears itself.
The grid always has 3 columns: with 6 presets Clear all fills the third row, with 7 it spans two slots,
with 8 it takes one slot and becomes **CE** if "Clear all" doesn't fit (landscape).

Screens whose data needs setup show instructions instead (e.g. Agenda without an ICS link).
A screen that throws an error draws the error instead of breaking the dashboard.

Dark mode inverts the finished frame (`ImageOps.invert`). Auto switches at today's sunset/sunrise
(9pm–7am without weather data), and the switch triggers a full refresh. Landscape frames are drawn at
800×600 and rotated to the 600×800 framebuffer.

A full refresh happens on every screen change, when a timer finishes, and every N minutes (a setting).

## Menu
Menus longer than 8 rows (or with set pages) show **◀ Page 2 of 4 ▶** and dots at the bottom of the
panel; the page buttons flip pages and the 5-way also scrolls across them.

**Screens ▸** (Browse screens, then every screen; ★ marks the Home button's screen; the hint at the bottom
says *Press Home on your favorite screen to make it the Home button*) · Start a timer ▸ · Settings ▸ ·
Refresh screen · Sleep now (the sleep screen until any button, even with the idle timeouts off) · **Use as a Kindle ▸** (asks "Switch to the Kindle UI?", No / Yes; Yes restores the normal
UI) · Restart Kindle ▸ (confirm) · Close menu.

**Preview:** the Screens menu shows the selected screen on the right in landscape, and in the lower half in
portrait (6 screens per menu page there). In portrait, Keyboard opens a larger preview (up/down still move through
the list, press opens it, Keyboard or Back closes the preview).

**Browse screens** shows live thumbnails, 9 per page (page buttons flip); press opens one, Home makes it
the Home button, Back returns to the menu.

Settings pages:
1. **Settings**: ZIP code, units °F/°C, 12/24-hour clock, timer alerts (ntfy), send a test alert.
2. **Display**: theme Light/Dark/Auto, **orientation** (portrait / landscape with the 5-way on the left or
   right), full refresh interval, **sleep on battery**, **sleep when plugged in** (never / 1–60 min;
   defaults 10 min and never), **quiet hours** (off, 9 PM–6 AM … midnight–7 AM), **article text**
   (small / medium / large, for the Headlines reading view).
3–4. **Timer presets**: tick 6 to 8 of 1, 2, 3, 5, 10, 15, 20, 25, 30, 40, 45, 60, 90, 120 min.
5. **Your stocks**: the Stocks screen's list (up to 8, in the order added); press one to remove it.
6–9. **Add stocks**: **Add any ticker…** (spell a Yahoo symbol with the 5-way: up/down letter, left/right move,
   Keyboard blank, press looks it up and adds it), then ticks for common ones (index ETFs, big tech, BTC, ETH, gold,
   EUR/USD). Default list: `[stocks] symbols` in config.toml.

**Screen timeout:** after that long with no button press, the renderer draws a sleep screen and stops the
minute updates (it still checks the button daemon and power every minute). Any button, a timer or focus
phase finishing, or a new board note wakes it. `show.sh` reports `kdash-power <battery> <plugged> <wifi>`;
plugged comes from the USB controller (`charger_state`, `chrgraw_voltage`), wifi is the link quality from
`/proc/net/wireless`. Plugging in when that timeout is "never" wakes it. **Menu > Sleep now** sleeps at once
and stays asleep until a button, whatever the timeouts.

**Quiet hours:** inside them the dashboard sleeps after 2 minutes without a press (so it falls asleep as they
start); a button wakes it for 2 minutes. When they end it wakes by itself with a full refresh.

**Footer:** time, Wi-Fi bars (4 = strong, a cross = no link), battery with a bolt while charging. At 15% or
less on battery the battery turns bold, the footer says "Battery low", and ntfy (if timer alerts are on) sends
one "Kindle battery low" alert, re-armed once it charges. When a source the screen shows can't update (data
older than 3× its refresh time and at least an hour: weather, air, headlines, calendar, stocks, Spotify, On this
day), the footer says e.g. "⚠ Weather: can't update (2 h old)".

**Timer alerts (ntfy)**: turning it on creates a random topic (`kdash-xxxxxxxxxx`, shown
in the menu hint) to subscribe to in the ntfy app, and **Send a test alert**. A watcher checks timers and
the focus timer every 5 s and the message board every 30 s; on an event it alerts, wakes the screen and
pushes a full frame at once. Server, a fixed topic, a token and priority can go in `[ntfy]` in config.toml.

## Switching between the dashboard and the Kindle UI
- **To the Kindle UI:** Menu ▸ Use as a Kindle, or double-press Home (within 1.5 s) on the dashboard. Both
  open the same confirmation; the cursor starts on "No, stay on the dashboard".
- **Back to the dashboard:** double-press Home (within 2 s) in the normal Kindle UI. `keys.sh` still sees
  the keypad while the framework runs (it doesn't grab the device). If the renderer can't be reached, a
  note says so at the bottom of the screen.

## Timer done alert
When a timer finishes, the renderer pushes two inverted frames (timer name, its length, the time) and
`show.sh flash` alternates them with full refreshes for about 5 s, then draws the screen with an alert box
over it ("Timer done", or "3 timers done" with each listed). Back dismisses the box; it clears itself after
30 s. Any button stops the flash early. It wakes a sleeping dashboard, and ntfy alerts still go out.

## Offline clock
Each push stamps `/var/tmp/kdash.lastpush` (uptime) and passes the renderer's POSIX time zone and 12/24 h
setting (`KDASH_TZ`, `KDASH_24`). If nothing arrives for 150 s, `keys.sh` draws a clock (date, time,
"Offline since …") and updates it each minute. Pressing the 5-way there switches to the Kindle UI. When the
renderer comes back, its next push sees the marker, and it redraws in full.

ZIP codes are looked up with zippopotam.us (no key), then weather comes from Open-Meteo for those coordinates.

## Operating it (on kindle-renderer, as root)
`kdash` is `/usr/local/bin/kdash` (installed by `deploy.sh`): it runs `kdash.py` as the kdash user.
```
systemctl status kindle-dash                  # key server + minute pusher
journalctl -u kindle-dash -f                  # live key presses / push errors
systemctl stop kindle-dash                    # pause (the Kindle keeps the last frame)
kdash spotify-auth                            # connect Spotify once (Now playing screen)
kdash timer add Laundry 45m                   # timers: add NAME DURATION | list | clear [NAME]
kdash render /tmp/x.png weather [menu|zip|browse] [land]   # preview a screen without the Kindle
```
On the Kindle: `/var/tmp/kdash-keys.log` (button daemon), `sh /mnt/us/kdash/show.sh stop` (normal UI).

## Deploying changes from this repo
Personal values live in git-ignored files, each with a `.example` copy to start from:

| File | Holds |
|---|---|
| `deploy.env` | SSH targets for `deploy.sh` (`KINDLE=root@...`, `RENDERER=root@...`) |
| `kindle/kdash.conf` | the renderer's URL for `keys.sh` (copied to `/mnt/us/kdash/kdash.conf`) |
| `renderer/config.toml` | the renderer's config (lives at `/opt/kindle-dash/config.toml`) |
| `PLAN.md` | your own progress notes (not in git) |

```
sh deploy.sh            # renderer + Kindle
sh deploy.sh renderer   # kdash*.py and the systemd unit, then restart kindle-dash
sh deploy.sh kindle     # show.sh, keys.sh, kdash.conf, then restart the button daemon
```
