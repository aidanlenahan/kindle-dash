# Plan

## 0. Identify the device ✅
- [x] Get the Kindle to enumerate on the PC (new data cable works: `1949:0004`)
- [x] Identify model: Kindle 4 NoTouch, D01100 (serial prefix `9023`)
- [x] Clear the passcode (factory reset with `resetmykindle`)
- [x] Confirm the storage mounts over USB (E:, FAT32, 1.46 GB)
- [x] Record the firmware version: 4.1.3 (2692310002)

## 1. Jailbreak ⬅ current (see [docs/jailbreak.md](docs/jailbreak.md))
- [x] Download `kindle-k4-jailbreak-1.8.N` and check its MD5
- [x] Copy `data.tar.gz`, `ENABLE_DIAGS`, `diagnostic_logs/` to E:\, then restart into diags → R) Reboot
- [x] Confirm the "You are Jailbroken" book (2026-12-07; the payload cleaned itself up)
- [x] Install USBNetwork (K4 build) via native Update Your Kindle (2026-12-07; log: `Done!`)
- [x] Set up key-based SSH and get a first shell (`root@KINDLE_IP`, 2026-12-07)
- [x] Start sshd automatically at boot (`usbnet/auto`)
- [ ] Reserve the Kindle's IP on the router
- [ ] *(optional)* MKK + KUAL, screensaver hack

## 2. Display pipeline
- [x] Test drawing a static 600×800 PNG with `eips -g` (tools/testcard.py, verified with fbgrab)
- [x] Stop the framework/screensaver from overwriting the screen (`kindle/show.sh`: preventScreenSaver + framework stop)
- [x] Push model instead of fetch/suspend: the renderer pushes every minute and the Kindle stays awake on a charger

## 3. Renderer ⬅ current (see [docs/renderer.md](docs/renderer.md))
- [x] Stack: Python + Pillow on the `kindle-renderer` LXC (RENDERER_IP), `kdash.py serve` systemd service
- [x] Widgets: clock, date, timers (`kdash timer add NAME 45m`)
- [x] Weather: ZIP 12345 → Your Town, ST via zippopotam.us + Open-Meteo, °F / mph
- [x] Tailscale on the renderer (TAILSCALE_IP)
- [x] Buttons: page keys switch screens, Menu opens options, Back goes up, 5-way navigates
- [x] Screens: home, big clock, weather detail, timers (preset grid), calendar
- [x] Menu: go to screen, start timer, settings (ZIP, units, 12/24 h, full refresh), use as a Kindle, restart
- [x] Dark mode: Settings → Theme (Light / Dark / Auto = dark from sunset to sunrise)
- [x] Timer alerts on the phone via ntfy (Settings → Timer alerts)
- [x] Paged menus (page buttons flip), choosable timer presets, screen timeout on battery / plugged in
- [x] 22 screens, portrait + landscape: clocks (big, analog, word, flip, poster), weather (detail, art, rain 2 h,
      air & sun), calendar, agenda (ICS), year progress, timers, focus, habits, tally, message board, world
      clocks, on this day, headlines, homelab
- [x] Screens menu with Browse (9 thumbnails a page) and a Home-button shortcut; orientation setting
- [x] Timers: max 4, repeats allowed, Back stops / Keyboard restarts, 5-min DONE, 6–8 presets
- [x] Timer done: ~5 s inverted flash on the Kindle, then an alert box (Back dismisses, clears after 30 s)
- [x] Confirm before switching to the Kindle UI (menu or double Home); double Home in the Kindle UI comes back
- [x] Offline clock on the Kindle when the renderer is silent for 150 s; 5-way press → Kindle UI
- [ ] Calendar: add the ICS link to config.toml (agenda screen and calendar dots are ready)
- [ ] Eventually: show tasks from my own open-source Todoist remake (probably `../todontist`), next to the events
- [ ] Other widgets?

## 4. Polish
- [ ] Always plugged in (decided); check that the battery holds at 100% on a charger
- [ ] Reserve the Kindle's IP (`.235`) on the router
- [ ] Mount or stand
