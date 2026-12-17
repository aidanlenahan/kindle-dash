# kindle-dash: web simulator

A working simulator of the Kindle 4 dashboard, served at **https://kindledash.alenahan.net**.
This branch (`web`) holds only the site; the dashboard itself lives on `main`.

The screen isn't a recording: it's the real renderer (`renderer/kdash.py`, `kdcore.py`, `kdscreens.py` from
`main`, unchanged) running in the browser with [Pyodide](https://pyodide.org) and Pillow. Each button on the
photo sends the same key name `keys.sh` sends on the Kindle, and the frame that comes back is drawn the way
the K4 panel draws it: 16 grays, a partial refresh that leaves a faint ghost, the black/white flash of a full
refresh, and the inverted flash when a timer finishes.

## How it fits together

| File | Does |
|---|---|
| `site/index.html`, `style.css` | The page: the device photo with the e-ink canvas over its screen, and hit areas on its buttons |
| `site/app.js` | Buttons and keyboard, e-ink refresh effects, orientation (portrait on phones held upright; desktop can switch, landscape by default with the 5-way on the left) |
| `site/worker.js` | Loads Pyodide, Pillow and the renderer in a web worker; hands the state to the page to keep in localStorage |
| `site/py/sim.py` | What `keys.sh`, `show.sh` and the renderer's minute/watch loops do, without SSH |
| `site/py/requests.py` | Stands in for `requests`: live for Open-Meteo, Wikipedia and zippopotam.us (they allow browsers), demo answers for accounts, a failure (so the file cache answers) for the rest |
| `site/py/demo.py` | Made-up Spotify player, Todontist tasks, calendar, message board notes and homelab hosts |
| `site/py/config.toml` | The simulator's config (demo values only) |
| `snapshot/` | News, articles, photos and stocks from Dec 17, 2026 (a browser can't fetch those) |
| `tools/snapshot.py` | Makes `snapshot/`: runs the renderer's data code and keeps its cache files |
| `tools/build.py` | Puts the page together in `_site/`: `kdash.tar` (Python files, fonts, config) and `data.tar` (the snapshot) |
| `.github/workflows/pages.yml` | Build and deploy to GitHub Pages on every push to `web` |

## Buttons

Every button sends the key name `keys.sh` sends on the real Kindle, so the renderer decides what it does, exactly as
on the device. The page buttons are named by where they sit (`pg_ul`, `pg_ll`, `pg_ur`, `pg_lr`): in portrait the
upper ones go back and the lower ones forward; in landscape (turned clockwise, 5-way on the left) it's the reverse.

Keyboard: `[` / `]` page left / right, arrows for the 5-way (they follow the screen, so in landscape they map back
to the physical direction), `Enter` select, `Esc` or `Backspace` back, `M` menu, `H` or `Home` home, `K` keyboard,
`/` or `?` settings. All of them can be changed in Settings. Settings, timers, habits and the current screen are kept in
localStorage.

## Run it locally

```sh
python tools/build.py ../kindle-dash/renderer _site snapshot
python -m http.server 8765 -d _site
```

## Credits

The device is a photo of a black Kindle 4, perspective-corrected so the screen is an exact 600×800 rectangle
(the canvas sits on it at 76,97). Fonts: DejaVu (see `site/fonts/LICENSE-DejaVu.txt`).
