# Serial console recovery: Kindle 4 NT (D01100)

Goal: get past the forgotten device passcode by getting a shell over the board's debug UART, then
reset or unlock the device so its storage mounts over USB again.

Status: **planning. No hardware bought yet.**
Legend: ✅ confirmed by a source, ⚠️ from a different Kindle model or unverified, ❓ unknown until we see it.

## 1. Shopping list

| Item | Notes |
|---|---|
| USB-serial adapter with **1.8V logic** | ✅ The board is 1.8V. FTDI `TTL-232RG-VREG1V8-WE` (~$25) is reported working "out of the box". **Don't use a plain 3.3V/5V adapter** without a level shifter. |
| Fine-tip temperature-controlled soldering iron | ✅ The original poster used 650°F with a quick touch. |
| Thin wire (30 AWG kynar) or a 5-wire ribbon | ✅ Tie the outer wires to the larger P2 pads to relieve strain. |
| Kapton tape | ✅ Tape the wires down. The pads lift off with almost no force. |
| Multimeter | To confirm GND before connecting anything. |
| Plastic pry tools / guitar picks | To open the case. |

## 2. Opening and locating the port

- ❓ The opening procedure isn't documented in the threads we found. Typical K4: pry the rear shell
  off at the seam, starting at the bottom edge. Look up a teardown video before starting.
- ✅ The port is an unpopulated connector outline labeled **P2**, at the board edge about **1 inch up
  from the lower-left corner** of the circuit board.
- ✅ Pads, top to bottom: **GND, RxD, TxD**. The GND pad looks different from the others and reads
  0 Ω to the metal battery cover.
- ✅ During boot, the RxD-position pad shows a stream of pulses. If you have a scope, that's a way to
  confirm the pad order.
- Check with the multimeter before soldering. The sources are old and one other guide lists a
  different pad order.

## 3. Wiring

```
Adapter GND  ── P2 GND
Adapter RX   ── P2 TxD   (crossed)
Adapter TX   ── P2 RxD   (crossed)
(do NOT connect the adapter's VCC)
```

Terminal: **115200 8N1**, no flow control (⚠️ standard for Lab126 Kindles; not stated in the K4
thread itself). On Windows use PuTTY → Serial → the adapter's COM port.

## 4. Getting in (in order of preference)

1. **Just watch the boot log.** ✅ The boot banner should look like `U-Boot 2009.08-lab126 ...`,
   `Freescale i.MX50`. Save the whole log to [`logs/`](../logs/). It shows the firmware version and
   whether there's a login prompt.
2. **Log in at the console** if a `login:` prompt shows up. ⚠️ The root password is derived from the
   serial number (there are online calculators and KindleTool's `info` command). It's reported **not
   to work on firmware 4.1.0+**. `mario` only applies to debricked images.
3. **Interrupt U-Boot.** ⚠️ On the Kindle Touch: press any key right after reset to stop autoboot. From
   the U-Boot prompt, options to try:
   - `printenv` (record everything first)
   - append `init=/bin/sh` to `bootargs` and `boot` to get a root shell with no password ❓
   - boot diags: on the Touch it's `bootargs_diags ; bootm 0xE41000` ⚠️ (Touch-only, unverified on K4)

## 5. From a root shell

❓ **Where the passcode is stored isn't documented anywhere we found.** Plan:
- `mntroot rw` if anything on the root filesystem needs changing (✅ per the wiki).
- **Back up first:** `dd` the partitions to the userstore or out over serial.
- Look for the lock setting: `grep -ril passcode /var/local /etc 2>/dev/null` and check the
  framework preferences under `/var/local/java/prefs`.
- Fallback: do a factory reset from the shell, or create `/mnt/us/ENABLE_DIAGS` and use diags to
  get USB storage or networking back.

## ⚠️ Do not
- **Never pick "Disable Diagnostics" in diags.** It wiped one user's serial number and board ID
  (set them to `1`) and the device never booted again. Leave diags with **Restart** only.
- Don't leave the device on USBnet with the battery near empty (⚠️ reported to damage the battery
  on the Touch).

## Sources
- https://www.mobileread.com/forums/showthread.php?t=166687 (K4NT pinout, P2, wiring, pad fragility)
- https://wiki.mobileread.com/wiki/Kindle4NTHacking (diags, USBnet, root passwords)
- https://www.mobileread.com/forums/showthread.php?p=1934349 (board-ID brick warning)
- https://www.mobileread.com/forums/showthread.php?p=1933993 (Kindle Touch U-Boot/diags commands)
- https://gist.github.com/TobiasWooldridge/22f0cdca75190b9a473f (Paperwhite unbrick: baud, crossover)
