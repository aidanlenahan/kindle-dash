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

## USBNetwork download check (2026-12-06)
- `kindle-usbnetwork-0.57.N-r18979.tar.xz`: MD5 matched (`de69e4fc…f9a7`).
- K4 installer: `USBNetwork/Update_usbnetwork_0.57.N_k4_install.bin` (15.0 MB, `SP01` signed envelope).
- **README_FIRST says snapshot packages "*need* to be installed via MRPI"**, not through
  "Update Your Kindle". On a K4, MRPI needs KUAL, and KUAL needs MKK (the Kindlet developer kit).
- K4 defaults: host `192.168.15.201`, Kindle `192.168.15.244`. Enable it with `;debugOn`, then
  `~usbNetwork` in the home-screen search bar. Over USB with Wi-Fi mode off, SSH accepts any
  password. Over Wi-Fi it checks, so use key auth (`usbnet/etc/authorized_keys`).
  Keep `USE_VOLUMD=true` on K4. Avoid booting while plugged into a PC.

## MKK + KUAL + MRPI download check (2026-12-06)
| Package | Archive | MD5 | K4 file |
|---|---|---|---|
| MKK | `kindle-mkk-20141129-r18833.tar.xz` (295 KB) | `8af8c2a4…c4dd02`, matches the thread | `DevCerts/Update_mkk-20141129-k4-ALL_install.bin`, installed with Update Your Kindle |
| KUAL | `KUAL-v2.7.37-gfcb45b5-20250419.tar.xz` (220 KB) | `2cedb9b8…9042d5` (none published) | `KUAL-KDK-1.0.azw2`, goes in `documents/` |
| MRPI | `kual-mrinstaller-1.7.N-r19303.tar.xz` (1.7 MB) | `03bb0458…e05239` (none published) | `extensions/MRInstaller/`, goes at the drive root; it handles legacy K4 using its `mrpi-K3` binaries |

- The MKK legacy installer only copies a merged `developer.keystore` → `/var/local/java/keystore/`
  and `json_simple-1.1.jar` → `/opt/amazon/ebook/lib/`.
- MKK FAQ: if a Kindlet throws popups, either a silent OTA update happened or the device was deregistered.
  Fix: reinstall MKK.

### Install order
1. `Update_mkk-20141129-k4-ALL_install.bin` → `E:\`. Eject, then Menu → Settings → Menu → Update Your Kindle.
2. `KUAL-KDK-1.0.azw2` → `E:\documents\`, `extensions\MRInstaller\` → `E:\extensions\`.
3. Create `E:\mrpackages\` and put `Update_usbnetwork_0.57.N_k4_install.bin` in it.
4. Open the KUAL book → Helper → **Install MR Packages**.

## KUAL problem: "not signed by an authorized developer" (2026-12-07)
MKK installed fine (Update Your Kindle ran), but KUAL-KDK-1.0 still refuses to launch after a restart.
What MobileRead threads from 2023–2026 identify:
- The `developer.keystore` shipped in MKK 20141129 **expired on 2025-04-17** (NiLuJe's Snapshots post
  p=4506164). NiLuJe posted an untested replacement, `DevCerts-20250419-KeyStore.zip`, plus
  `mr-public/KUAL/developer.keystore`.
- Amazon **strips the Kindlet DevCerts from unregistered Kindles that go online**. Reinstalling in
  airplane mode only helps temporarily.
- The most durable K4 fix reported: airplane mode → reinstall MKK/DevCerts → run LunarEclipse's
  "block Amazon via hosts file" script (t=370520, v1.0.1; Darthagnon's fork on GitHub) → Wi-Fi back on.
  It needs KUAL or SSH to run.
- `;log mrpi` (launching MRPI without KUAL) is a K5-jailbreak hook and isn't available on the K4.

**Decision: KUAL isn't needed for the dashboard.** Install USBNetwork with the native updater instead,
then (optionally) fix KUAL later over SSH, where the block script can run directly.
- USBNetwork's `install.sh` is an ordinary OTA script: it unpacks `usbnet.tar.xz` to `/mnt/us/usbnet`,
  sets the K4 IPs and `USE_VOLUMD=true`, and links binaries. Its `SP01` signature is the same kind as
  the MKK package that installed natively without trouble.

### Result (2026-12-07)
The native **Update Your Kindle worked** for `Update_usbnetwork_0.57.N_k4_install.bin`. No MRPI was needed.
`/mnt/us/usbnet/usbnetwork_install.log`:
```
usbnetwork v0.57.N, Mon Dec  7 05:10:02 UTC 2026
Binary /sbin/blkid already exists, skipping...
S/N 90231702315603SP => NIC 230330
mac is valid
kdb keyfile looks ok
Done!
```
Config: `HOST_IP=192.168.15.201`, `KINDLE_IP=192.168.15.244`, `USE_VOLUMD="true"`, `K3_WIFI="false"`,
`USE_OPENSSH="false"` (dropbear). A `usbnet` KUAL extension was also dropped into `extensions/`.

### SSH over Wi-Fi setup (2026-12-07)
- `usbnet/etc/authorized_keys` ← the PC's `~/.ssh/id_ed25519.pub` (LF endings). dropbear on the device
  is `2020.81`, which supports ed25519.
- `usbnet/etc/config`: `K3_WIFI="true"`. That's the only difference from `config.default`, and the file
  still has LF endings.
- To enable it on the device: home search bar → `;debugOn` → `~usbNetwork` (it toggles), then `;debugOff`.
- The first try said it "failed to start usb". That's the K4's g_ether gadget failing to load (a known
  K4 issue, worse when it's plugged into a PC). Fix: `K3_WIFI_SSHD_ONLY="true"`, which starts only sshd
  on Wi-Fi and leaves USB in mass-storage mode.
- The PC's LAN is `192.168.1.0/24` (Ethernet; the router is `.1`). Scanning port 22 found no
  `dropbear_2020.81` host yet; the Kindle wasn't on this subnet or sshd wasn't running.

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
