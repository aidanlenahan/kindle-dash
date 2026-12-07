# Jailbreak: Kindle 4 NT, firmware 4.1.3

Firmware **Kindle 4.1.3 (2692310002)** is in range: the wiki's universal method covers 4.0.0–4.1.4.
The jailbreak itself only adds a "developer" signing key, so the Kindle will accept homebrew update packages.

## What we need (minimum for a dashboard)

| Step | Package | Why |
|---|---|---|
| 1 | `kindle-k4-jailbreak-1.8.N` | Developer key |
| 2 | USBNetwork, K4 build (`kindle-usbnetwork-0.57.N`, K4 `Update_*_k4_install.bin`) | SSH as root, over USB or Wi-Fi |
| 3 | *(optional)* MKK, then KUAL (`KUAL-KDK-1.0.azw2` for K4) | A launcher menu on the device. Not required if we drive everything over SSH. |
| 4 | *(optional)* Screensaver hack, `Update_ss_0.47.N_k4_install.bin` | Custom sleep screens |

Skip the **"JailBreak 5.x hotfix"**: it's for Touch/Paperwhite (firmware 5.x), not the K4.

All packages are linked from NiLuJe's **Snapshots** thread on MobileRead
(https://www.mobileread.com/forums/showthread.php?t=225030), and the files are on MobileRead's mirror
on `storage.gra.cloud.ovh.net`.

- Jailbreak: `kindle-k4-jailbreak-1.8.N-r18977.tar.xz`, 131.3 KB, MD5 `8b8dc46c1568655c93244abdce93556a`.
  Original thread: https://www.mobileread.com/forums/showthread.php?t=191158
- USBNetwork: `kindle-usbnetwork-0.57.N-r18979.tar.xz`, 42.6 MB, MD5 `de69e4fc9e826cc13609879dc661f9a7`.
  Thread: https://www.mobileread.com/forums/showthread.php?t=88004

Check the MD5 after downloading.

### Download check (2026-12-06)
- MD5 matched (`8b8dc46c…556a`). The archive unpacks to `K4_JailBreak/`, version `1.8.N @ r18977, 2023-Jan-04`.
- `data.tar.gz` extracts into `/var/local/`: `system/mntus.params` and `wan/info` (both are copies of
  the 9534-byte `src/install.sh`, which boot sources as root), plus `payload/` (keys and a splash image).
- What `install.sh` does: shows a splash screen, checks that it's at least a K4 (serial `9023…` has
  model code `23`, which it maps to K4), copies `jailbreak.pem` → `/etc/uks/pubdevkey01.pem` and
  `jailbreak.keystore` → `/var/local/java/keystore/developer.keystore`, deletes its own payload and
  regenerates the two hijacked files, writes `You are Jailbroken.txt`, then **switches boot mode back to
  `main` itself and reboots**. Nothing else on the system is modified.

## Procedure (universal method)

1. Unpack the jailbreak archive on the PC.
2. Copy **`data.tar.gz`**, **`ENABLE_DIAGS`**, and the **`diagnostic_logs/`** folder to the root of `E:\`.
3. Eject safely, unplug, then restart: **Menu → Settings → Menu → Restart**.
4. It boots into **diagnostics mode**. Use the 5-way to choose **`D) Exit, Reboot or Disable Diags`**.
5. Choose **`R) Reboot System`**, then **`Q) To continue`** (press *left* on the 5-way for "FW Left").
6. Wait about 20 seconds. A "Jailbreak" screen shows, then it boots normally.
7. Success: a new book titled **"You are Jailbroken"** appears on the home screen.

### ⚠️ Rules
- In diags, **only pick `R) Reboot System`. Never pick "Disable Diagnostics".** It wiped another
  K4's serial number and board ID and bricked it.
- If it seems to hang on the diags screen during reboot, that's normal; wait it out.
- Don't leave custom `.bin` files on the drive when rebooting out of diags.

## After the jailbreak
- Install USBNetwork: copy the K4 `Update_*_install.bin` to the root, then
  **Menu → Settings → Menu → Update Your Kindle**. Then follow its `README_FIRST.txt`.
- To block OTA updates, rename `/etc/uks` to `/etc/uks.disabled` (needs `mntroot rw`). Rename it
  back if you ever want to update. 4.1.4 is the last K4 firmware anyway.
- A silent OTA update breaks MKK; reinstall MKK if that happens.

## Sources
- https://wiki.mobileread.com/wiki/Kindle4NTHacking
- https://www.mobileread.com/forums/showthread.php?t=191158 (K4 jailbreak)
- https://www.mobileread.com/forums/showthread.php?t=225030 (Snapshots: current downloads)
- https://www.mobileread.com/forums/showthread.php?t=88004 (legacy USBNet / screensaver hack)
- https://www.mobileread.com/forums/showthread.php?t=203326 (KUAL; K4 needs MKK)
- https://www.mobileread.com/forums/showthread.php?p=1934349 (Disable Diags brick report)
