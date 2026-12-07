# Device notes

## Target device
**Kindle 4 "NoTouch" (model D01100)**, identified from its serial number. It was first thought to
be a Paperwhite.

| Field | Value |
|---|---|
| Generation | Kindle 4 (2011/2012), non-touch, 6" e-ink |
| Serial prefix | `9023` (maps to Kindle 4 on MobileRead's serial table) |
| USB ID | `1949:0004` (Amazon, mass storage) |
| Firmware | **4.1.3 (2692310002)** |
| Resolution | 600×800, 16 grays |
| Jailbroken | **yes**: K4 jailbreak 1.8.N, 2026-12-07 |
| SSH | `ssh root@KINDLE_IP` (Wi-Fi, ed25519 key, dropbear 2020.81) |
| Build | `002-H302_yoshi-269231`, kernel `2.6.31-rt11-lab126`, armv7l |
| Framebuffer | 600×800, 8 bpp. `/usr/sbin/eips`, plus `fbink`, `curl`, `jq`, `rsync` in `/mnt/us/usbnet/bin` |

## Shell access
- **sshd starts automatically at boot** (`/mnt/us/usbnet/auto`, enabled 2026-12-07). With
  `K3_WIFI_SSHD_ONLY="true"` it only starts dropbear on Wi-Fi and never touches USB, so the Kindle still
  mounts as a drive.
- Manual toggle if ever needed: home search → `;debugOn` ↵ → `~usbNetwork` ↵ → `;debugOff` ↵. Use the
  **Enter** key (↵, reached with down then left on the keyboard), not "Done", which doesn't run the command.
- "E failed to stop sshd" at boot is harmless. The boot log shows `toggling sshd status` → `stopping sshd`
  → `failed to stop sshd` → `removing stale sshd pidfile` → `starting sshd`. A stale pidfile on the
  userstore made the toggle think sshd was already running. The cause was a remote `/sbin/reboot`, which
  on the K4 does a "soft reboot" that skips the shutdown scripts. **To reboot remotely, use
  `shutdown -r now`**, not `reboot`.
- To disable auto-start: rename `usbnet/auto` back to `usbnet/DISABLED_auto`, from the USB drive or over SSH.
- The device's busybox is v1.7.2 (2015): `grep` has no `-E`, so keep on-device scripts plain POSIX sh.
- SSH over USB isn't used: the K4's `g_ether` gadget failed to load, and Windows would need a driver
  for it. Wi-Fi is the transport.

## Display test (2026-12-07)
`python tools/testcard.py` renders a 600×800 L-mode PNG (~20 KB). Push it and draw it:
```
scp -O out/testcard.png root@KINDLE_IP:/mnt/us/
ssh root@KINDLE_IP '/usr/sbin/eips -c; /usr/sbin/eips -f -g /mnt/us/testcard.png'
```
`fbgrab` of the framebuffer matched the source image exactly, including all 16 gray steps.
`scp` needs `-O` (legacy protocol), because dropbear has no sftp-server.
- An ssh session's PATH is only `/usr/bin:/bin`, so call `/usr/sbin/eips` and `/mnt/us/usbnet/bin/*`
  with full paths.
- The IP comes from DHCP (`KINDLE_IP` on 2026-12-07). Reserve it on the router.
- Wi-Fi turns off when the Kindle sleeps, so SSH only works while it's awake.

The K4 jailbreak doesn't depend on the firmware version, so the original research notes apply.

## Scan log

### 2026-12-06: first scan
- Nothing detected, and no Amazon device had ever connected to this PC, so the cable was charge-only.

### 2026-12-06: second scan (new cable)
- It enumerates as `USB\VID_1949&PID_0004`, "Kindle Internal Storage USB Device", and Windows
  assigned it drive E:.
- **But the disk reports `No Media` / 0 bytes**, so Windows can't read the filesystem yet.
  The USB link works, but the Kindle isn't exporting its storage. Likely causes:
  - The Kindle isn't in USB drive mode yet. Wake it; it should switch to a "USB Drive Mode" screen.
  - The battery is flat. It has to charge for a while before it will mount.
  - Storage was ejected on the device side. Unplug and replug.
- **Cause found:** the device has a passcode lock. A locked Kindle doesn't export its storage over USB.
  Unlock it on the device to mount. If the passcode is unknown, enter `111222777` at the prompt
  to factory reset. That wipes the content and deregisters the device, which is fine for a
  dashboard.
- Model D01100 is confirmed from the label on the back.
- It was bought on eBay listed as locked, so the seller doesn't know the passcode. The hint is
  "housenumber".
- Reset codes:
  - `111222777`: rejected
  - `111333777`: not tried
  - **`resetmykindle`: worked** (factory reset, passcode cleared, 2026-12-06)

### 2026-12-06: third scan (after reset)
- It mounts as **E:, label `Kindle`, FAT32, 1.46 GB, nearly all free**.
- Contents are factory clean: `documents/Kindle_Users_Guide.azw`, `system/` (reader prefs and search
  index), `DONT_HALT_ON_REPAIR`. Timestamps are 2015-03-01, so the clock was reset when the battery died.
- No firmware version file shows on the USB drive. Read it on the device instead:
  Menu → Settings, where the version appears at the bottom of the page.
- Not registered to an Amazon account (deliberately). Wi-Fi is connected.

- Serial recovery is no longer needed. [serial-recovery.md](serial-recovery.md) is kept in case
  it gets bricked later.
- Once it mounts: read `E:\system\version.txt` (if present) and the firmware version on the
  Device Info screen.
