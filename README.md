# kindle-dash

Turn a Kindle 4 (D01100, non-touch, 600×800) into an always-on e-ink display for weather, clock, timers, etc.

## Architecture

- **Renderer (PC / Raspberry Pi):** builds the dashboard as a grayscale PNG at the panel's
  native resolution, then serves it over HTTP or pushes it with `scp`.
- **Kindle:** jailbroken. A small shell script wakes the device, fetches the PNG, draws it with
  `eips -g` (or `fbink`), and sleeps until the next refresh.
- Refresh every ~15–30 min for weather. A clock needs 1-min partial refreshes, which costs more
  battery, so it probably needs the Kindle on a charger.

See [PLAN.example.md](PLAN.example.md) (copy it to PLAN.md for your own notes) for status and next steps, and [docs/device.md](docs/device.md) for hardware notes.
