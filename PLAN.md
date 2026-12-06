# Plan

## 0. Identify the device ⬅ current
- [x] Get the Kindle to enumerate on the PC (new data cable works: `1949:0004`)
- [x] Identify model: Kindle 4 NoTouch, D01100 (serial prefix `9023`)
- [ ] Get the storage to mount. It's blocked by a forgotten passcode, and the reset code `111222777`
      was rejected. Recovery via the serial console: see [docs/serial-recovery.md](docs/serial-recovery.md)
  - [ ] Buy a 1.8V USB-serial adapter and soldering supplies
  - [ ] Open the case, find P2, solder GND/RxD/TxD
  - [ ] Capture the boot log, then get a shell
  - [ ] Clear the passcode or factory reset
- [ ] Record the firmware version (Settings → Device Info). The K4 jailbreak works on any firmware,
      so this is just for the record.

## 1. Jailbreak
- [ ] Kindle 4 NT jailbreak from MobileRead's Kindle Developer's Corner (firmware-independent)
- [ ] Install KUAL and MRPI
- [ ] Install USBNetwork or an SSH server, and set up key-based SSH

## 2. Display pipeline
- [ ] Test drawing a static 600×800 PNG with `eips -g`
- [ ] Stop the framework/screensaver from overwriting the screen
- [ ] Write a fetch → draw → suspend loop with an RTC wake-up timer

## 3. Renderer
- [ ] Pick a stack (Python + Pillow, or a headless browser screenshotting an HTML page)
- [ ] Widgets: clock, weather (Open-Meteo needs no API key), timers, calendar
- [ ] Serve on the LAN

## 4. Polish
- [ ] Battery vs. always plugged in
- [ ] Mount or stand
