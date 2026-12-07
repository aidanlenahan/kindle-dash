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
- [ ] Stop the framework/screensaver from overwriting the screen
- [ ] Write a fetch → draw → suspend loop with an RTC wake-up timer

## 3. Renderer
- [ ] Pick a stack (Python + Pillow, or a headless browser screenshotting an HTML page)
- [ ] Widgets: clock, weather (Open-Meteo needs no API key), timers, calendar
- [ ] Serve on the LAN

## 4. Polish
- [ ] Battery vs. always plugged in
- [ ] Mount or stand
