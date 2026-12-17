"""The web simulator's side of kindle-dash: what keys.sh, show.sh and the renderer's loops do, minus SSH.

The page calls press(key) for each button and tick() every few seconds. Both return a frame for the
600x800 panel (raw 8-bit grays, already rotated like the Kindle's framebuffer) and how to refresh it.
kdash.py, kdcore.py and kdscreens.py are the unmodified renderer files from the main branch.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("KDASH_HOME", "/kdash")

import kdcore  # noqa: E402
import kdash  # noqa: E402
import kdscreens  # noqa: E402
import demo  # noqa: E402
from PIL import Image, ImageDraw, ImageOps  # noqa: E402
from kdcore import load_config, read_json, settings, ui_state, write_json  # noqa: E402


# ---- no threads in the browser: run "background" work in place
class _Done:
    def __init__(self, v):
        self._v = v

    def result(self, timeout=None):
        return self._v


class _SyncExecutor:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, fn, *its):
        return list(map(fn, *its))

    def submit(self, fn, *a, **k):
        return _Done(fn(*a, **k))

    def shutdown(self, *a, **k):
        pass


kdcore.ThreadPoolExecutor = _SyncExecutor
threading.Thread.start = lambda self: self.run()
kdcore._probe = demo.probe
kdcore.time.sleep = lambda s: None          # spotify_control waits for Spotify; the demo player is instant

# News and stocks are a fixed snapshot (a browser can't fetch them): say so, and don't warn that they're old.
SNAPSHOT_DATE = "Dec 17, 2026"
FROZEN = {"Headlines", "Stocks"}
kdash.stale_sources = lambda seen, now=None: [x for x in kdcore.stale_sources(seen, now) if x[0] not in FROZEN]
kdscreens._stocks_status = lambda qs, now, s: f"Snapshot · {SNAPSHOT_DATE}"

# What localStorage keeps between visits: the dashboard's own state, not caches.
KEEP = ["ui.json", "settings.json", "timers.json", "habits.json", "tally.json", "pomodoro.json", "board.json",
        "battery_alert.json", "kindle.json", "demo_spotify.json", "demo_tasks.json"]

BATTERY = "86"
_last = {"minute": None, "board": 0.0, "sp_sig": None, "sp_push": 0.0, "sp_poll": 0.0, "dark": None,
         "home": 0.0}


def _cfg() -> dict:
    return load_config()


def _out(img: Image.Image | None, refresh: str = "partial", action: str = "draw", **extra) -> dict:
    s = settings(_cfg())
    d = {"refresh": refresh, "action": action, "orientation": s["orientation"], **extra}
    if img is not None:
        img = img.convert("L")
        d.update(w=img.width, h=img.height, px=img.tobytes())
    return d


def _render(ui: dict | None = None) -> Image.Image:
    cfg = _cfg()
    ui = ui or ui_state()
    img = kdash.render(cfg, ui, BATTERY)
    write_json("ui.json", ui)                       # the toast is shown once
    return img


# ---- the normal Kindle UI (after "Use as a Kindle"): a still home screen
def kindle_home() -> Image.Image:
    f = kdcore.font
    img = Image.new("L", (600, 800), 255)
    d = ImageDraw.Draw(img)
    d.text((24, 22), datetime.now().strftime("%I:%M %p").lstrip("0"), font=f("bold", 18), fill=0)
    d.rectangle([520, 24, 572, 40], outline=0, width=2)
    d.rectangle([524, 28, 524 + int(44 * int(BATTERY) / 100), 36], fill=0)
    d.rectangle([572, 29, 576, 35], fill=0)
    d.line([24, 52, 576, 52], fill=0, width=2)
    d.text((24, 66), "Home", font=f("serifb", 30), fill=0)
    d.text((576, 78), "Showing All 2 Items", font=f("regular", 15), fill=60, anchor="rm")
    d.line([24, 112, 576, 112], fill=0, width=1)
    books = [("You are Jailbroken", "personal document"), ("Kindle User's Guide", "")]
    y = 130
    for i, (t, by) in enumerate(books):
        if i == 0:
            d.rectangle([20, y - 8, 580, y + 46], outline=0, width=3)
        d.text((36, y), t, font=f("serif", 24), fill=0)
        if by:
            d.text((560, y + 6), by, font=f("regular", 15), fill=90, anchor="ra")
        dots = "·" * 60
        d.text((36, y + 30), dots, font=f("regular", 10), fill=170)
        y += 70
    d.line([24, 700, 576, 700], fill=0, width=1)
    d.text((300, 730), "This is the normal Kindle UI.", font=f("regular", 18), fill=40, anchor="mm")
    d.text((300, 760), "Double-press Home to go back to the dashboard", font=f("bold", 18), fill=0, anchor="mm")
    return img


def restarting() -> dict:
    img = Image.new("L", (600, 800), 255)
    ImageDraw.Draw(img).text((40, 380), "Restarting...", font=kdcore.font("mono", 22), fill=0)
    return _out(img, "full")


def boot_screen(pct: int) -> dict:
    img = Image.new("L", (600, 800), 255)
    d = ImageDraw.Draw(img)
    d.text((300, 340), "kindle-dash", font=kdcore.font("serifb", 44), fill=0, anchor="mm")
    d.text((300, 392), "starting up", font=kdcore.font("regular", 20), fill=90, anchor="mm")
    d.rectangle([150, 440, 450, 458], outline=0, width=2)
    d.rectangle([154, 444, 154 + int(292 * pct / 100), 454], fill=0)
    return _out(img, "full")


# ---- setup
def setup(snapdir: str | None = None) -> None:
    """Seed the state folder: Kindle power, the demo Spotify login, an hour of homelab history, and the
    news/stocks snapshot the site build made (a browser can't fetch those itself)."""
    st = kdcore.STATE
    st.mkdir(parents=True, exist_ok=True)
    global BATTERY
    k = read_json("kindle.json", None) or {"battery": BATTERY, "plugged": True, "wifi": 62}
    BATTERY = str(k.get("battery", BATTERY))
    k["seen"] = datetime.now().isoformat(timespec="seconds")
    write_json("kindle.json", k)
    write_json("spotify.json", {"access_token": "demo", "refresh_token": "demo", "expires": 4e9,
                                "scope": kdcore.SPOTIFY_SCOPES})
    cfg = _cfg()
    if time.time() - read_json("homelab.json", {}).get("t", 0) > 3600:
        write_json("homelab.json", demo.homelab_history(cfg["homelab"]["hosts"]))
    snap = Path(snapdir) if snapdir else None
    for f in (sorted(snap.rglob("*")) if snap and snap.is_dir() else []):
        if not f.is_file() or f.name == "manifest.json":
            continue
        path = st / f.relative_to(snap)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f.read_bytes())        # real timestamps: refetching fails, so the cache answers
    kdcore.safe(kdcore.board_poll, cfg, settings(cfg))   # the demo notes are on the board from the start
    _last["board"] = time.time()
    ui = ui_state()
    ui.update(last_key=datetime.now().isoformat(timespec="seconds"), asleep=False, alert=None)
    write_json("ui.json", ui)
    _last["minute"] = datetime.now().strftime("%H%M")


def export_state() -> str:
    """The files worth keeping, as JSON text for localStorage."""
    out = {}
    for name in KEEP:
        f = kdcore.STATE / name
        if f.exists():
            out[name] = json.loads(f.read_text())
    return json.dumps(out, separators=(",", ":"))


def import_state(text: str | None) -> None:
    """Put a saved state back (before setup)."""
    if not text:
        return
    try:
        saved = json.loads(text)
    except ValueError:
        return
    kdcore.STATE.mkdir(parents=True, exist_ok=True)
    for name, data in saved.items():
        if name in KEEP:
            write_json(name, data)


def reset() -> None:
    for p in sorted(kdcore.STATE.rglob("*"), reverse=True):
        if p.is_file():
            p.unlink()
        else:
            p.rmdir()


# ---- frames
def frame(refresh: str = "full") -> dict:
    ui = ui_state()
    if ui["mode"] == "kindle":
        return _out(kindle_home(), refresh, "kindle")
    return _out(_render(ui), refresh)


def press(key: str) -> dict | None:
    """One button press, like keys.sh: returns the frame to draw, or None when nothing changes."""
    cfg = _cfg()
    ui = ui_state()
    if ui["mode"] == "kindle":                      # normal Kindle UI: only a double Home comes back
        if key != "home":
            return None
        t = time.time()
        if t - _last["home"] <= 2:
            _last["home"] = 0
            ui, action, refresh = kdash.handle_key("resume", cfg)
            return _out(_render(ui), "full", "takeover")
        _last["home"] = t
        return None
    ui, action, refresh = kdash.handle_key(key, cfg)
    if action == "kindle":
        return _out(kindle_home(), "full", "kindle")
    if action == "reboot":
        ui = ui_state()
        ui.update(menu=None, edit=None, browse=None, alert=None)
        write_json("ui.json", ui)
        return {"action": "reboot", "refresh": "full", "orientation": settings(cfg)["orientation"]}
    return _out(_render(ui), refresh)


def tick() -> dict | None:
    """What the renderer's watcher (every 5 s) and minute loop would push. None = nothing to draw."""
    cfg = _cfg()
    s = settings(cfg)
    now = datetime.now()
    ui = ui_state()
    if ui["mode"] == "kindle":
        return None

    # timers that just finished: the inverted flash, then the frame with the alert box
    timers, fired = read_json("timers.json", []), []
    for t in timers:
        end = datetime.fromisoformat(t["end"])
        if end <= now and not t.get("notified"):
            t["notified"] = True
            if (now - end).total_seconds() < 300:
                fired.append(t)
    if fired:
        write_json("timers.json", timers)
        for t in fired:
            t.setdefault("secs", int((datetime.fromisoformat(t["end"]) - datetime.fromisoformat(
                t.get("start", t["end"]))).total_seconds()))
        ui.update(asleep=False, last_key=now.isoformat(timespec="seconds"),
                  alert={**kdash.alert_text(fired), "at": kdcore.short_time(now, s["clock24"]),
                         "until": (now + timedelta(seconds=kdash.ALERT_SECONDS)).isoformat(timespec="seconds")})
        write_json("ui.json", ui)
        a = kdash.alert_frame(s, ui["alert"], now)
        fa, fb = kdash.to_device(a, s), kdash.to_device(ImageOps.invert(a), s)
        out = _out(_render(ui), "full", "flash")
        out["flash"] = [fa.convert("L").tobytes(), fb.convert("L").tobytes()]
        return out

    if ui.get("alert") and datetime.fromisoformat(ui["alert"]["until"]) <= now:   # the alert box clears itself
        ui["alert"] = None
        write_json("ui.json", ui)
        return _out(_render(ui), "full")

    events = []
    msg = kdcore.pomo_tick(cfg, now)
    if msg:
        events.append(msg.split(".")[0])
    if time.time() - _last["board"] >= 30:
        _last["board"] = time.time()
        n, _ = kdcore.safe(kdcore.board_poll, cfg, s)
        if n:
            events.append(f"{n} new note{'s' if n > 1 else ''} on the message board")
    if events:
        kdash.wake(now, events[-1])
        return _out(_render(), "full")

    # Now playing: redraw when the track or play state changes, and every 30 s while playing
    if (ui["screen"] == "spotify" and not ui.get("asleep")
            and not any(ui.get(k) for k in ("menu", "browse", "edit", "alert"))
            and time.time() - _last["sp_poll"] >= 10):
        _last["sp_poll"] = time.time()
        p, _ = kdcore.safe(kdcore.get_spotify, cfg)
        if p:
            sig = (p["active"], p["playing"], (p.get("track") or {}).get("id"), p.get("shuffle"), p.get("repeat"))
            old = _last["sp_sig"]
            _last["sp_sig"] = sig
            if old and sig != old:
                _last["sp_push"] = time.time()
                return _out(_render(), "full" if sig[2] != old[2] else "partial")
            if p["playing"] and time.time() - _last["sp_push"] >= 30:
                _last["sp_push"] = time.time()
                return _out(_render(), "partial")
    elif ui["screen"] != "spotify":
        _last["sp_sig"] = None

    # once a minute: the clock moves on; sleep timeouts, quiet hours and the periodic full refresh
    minute = now.strftime("%H%M")
    if minute == _last["minute"]:
        return None
    _last["minute"] = minute
    kdcore.safe(kdcore.get_homelab, cfg)
    dark_now = kdcore.is_dark(s, kdcore.safe(kdcore.get_weather, s)[0], now)
    full = ((_last["dark"] is not None and dark_now != _last["dark"])
            or (s["full_refresh"] and (now.hour * 60 + now.minute) % s["full_refresh"] == 0))
    _last["dark"] = dark_now
    plugged = read_json("kindle.json", {}).get("plugged", False)
    timeout = s["sleep_plugged"] if plugged else s["sleep_battery"]
    idle = (now - datetime.fromisoformat(ui["last_key"])).total_seconds()
    mode = "full" if full else "partial"
    quiet = kdcore.in_quiet(s, now)
    if ui["asleep"]:
        if ui.get("quiet_sleep") and not quiet:
            ui.update(asleep=False, quiet_sleep=False, last_key=now.isoformat(timespec="seconds"))
            mode = "full"
        elif timeout or ui.get("sleep_now") or ui.get("quiet_sleep"):
            write_json("ui.json", ui)
            return None                              # asleep: the sleep screen stays as it is
        else:
            ui["asleep"], mode = False, "full"
    elif quiet and idle >= kdcore.QUIET_IDLE * 60:
        ui.update(asleep=True, sleep_now=False, quiet_sleep=True, menu=None, edit=None, browse=None)
        mode = "full"
    elif timeout and idle >= timeout * 60:
        ui.update(asleep=True, sleep_now=False, quiet_sleep=False, menu=None, edit=None, browse=None)
        mode = "full"
    write_json("ui.json", ui)
    return _out(_render(ui), mode)


def set_power(battery: int, plugged: bool) -> None:
    """The page's battery switch (the simulator can be 'unplugged' to see the sleep timeout and the footer)."""
    global BATTERY
    BATTERY = str(int(battery))
    k = read_json("kindle.json", {})
    k.update(battery=BATTERY, plugged=bool(plugged))
    write_json("kindle.json", k)


def set_orientation(orientation: str) -> dict:
    """The page's Portrait / Landscape switch (phones held upright always get portrait)."""
    if orientation not in kdcore.ORIENTATIONS:
        orientation = "portrait"
    if settings(_cfg())["orientation"] != orientation:
        kdcore.save_setting(orientation=orientation)
    return frame("full")
