# kindle-dash

Turn a jailbroken Kindle 4 (non-touch, 600×800) into an always-on e-ink dashboard: clock, weather, timers, calendar,
headlines and more, controlled with the Kindle's own buttons.

**[Try it in your browser](https://kindledash.alenahan.net)**: a simulator running the real renderer, no Kindle needed.

![The simulator showing the home screen: date, clock and weather](docs/simulator.png)

## Features

- Over 20 screens, each in portrait and landscape: clocks, weather, rain, agenda, timers, a focus timer, habits,
  headlines, Spotify, stocks, homelab status and others ([full list](docs/renderer.md))
- Menus on the device for settings, themes, orientation and quiet hours
- Timers that flash the screen and can alert your phone through [ntfy](https://ntfy.sh)
- Weather needs no account or API key

## How it works

A small always-on Linux machine (the renderer) draws each screen as a grayscale PNG with Python and Pillow. It pushes a
new frame to the Kindle over SSH every minute. The Kindle only draws images and sends button presses back over HTTP, so
all the logic and settings stay on the renderer. A clock that updates every minute uses more battery, so plan to keep
the Kindle plugged in.

## Preview a screen on your computer

You need Python 3.11+ and the DejaVu fonts (`fonts-dejavu` on Debian and Ubuntu).

```sh
git clone https://github.com/aidanlenahan/kindle-dash.git && cd kindle-dash
python3 -m venv .venv && .venv/bin/pip install pillow requests
.venv/bin/python renderer/kdash.py render out/home.png home
```

Add `land` for landscape: `render out/timers.png timers land`. To set your location or feeds, copy
`renderer/config.example.toml` to `renderer/config.toml` and edit it.

## Tests

The tests draw every screen in both orientations, without calling any real service:

```sh
.venv/bin/python -m unittest discover -s tests
```

## Run it on a Kindle

**Jailbreaking can break your Kindle.** Read [docs/jailbreak.md](docs/jailbreak.md) first. These scripts are written for
the Kindle 4 only.

1. Jailbreak the Kindle and install USBNetwork so you can reach it over SSH.
2. Prepare the renderer: a Debian machine with Python 3.11+, Pillow, requests and the DejaVu fonts, a `kdash` user, the
   folder `/opt/kindle-dash`, and an SSH key the Kindle accepts.
3. Create `/mnt/us/kdash` on the Kindle.
4. Copy the example settings and fill in your addresses:
   - `deploy.env.example` to `deploy.env`
   - `kindle/kdash.conf.example` to `kindle/kdash.conf`
   - `renderer/config.example.toml` to `/opt/kindle-dash/config.toml` on the renderer
5. Run `sh deploy.sh`, then `systemctl enable kindle-dash` on the renderer so it starts at boot.

Only the Kindle and the renderer itself can send button presses to the server.

## Docs

- [Renderer](docs/renderer.md): screens, buttons, menus, settings and day-to-day commands
- [Device](docs/device.md): hardware, shell access and display tests
- [Jailbreak](docs/jailbreak.md) and [serial recovery](docs/serial-recovery.md)

The simulator's code is on the [`web`](https://github.com/aidanlenahan/kindle-dash/tree/web) branch.

## License

[MIT](LICENSE)
