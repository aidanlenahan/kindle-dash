#!/usr/bin/env python3
"""kindle-dash: dashboard screens for a jailbroken Kindle 4, with button navigation.

Commands:
  kdash.py serve                 run the key server + minute scheduler (the systemd service)
  kdash.py render OUT.png [SCREEN] [menu]   render one frame to a file (no Kindle needed)
  kdash.py timer add NAME DUR    start a timer, e.g. `timer add Laundry 45m`, `timer add Tea 4m30s`
  kdash.py timer list
  kdash.py timer clear [NAME]    remove one timer, or all of them

The Kindle runs kindle/keys.sh, which turns button presses into GET /key?k=NAME requests.
Each request returns the new frame as a PNG (headers say partial/full refresh, or an action).
Every minute the scheduler pushes the current frame over SSH (clock, weather and timers move on).

Config: $KDASH_HOME/config.toml (defaults). Settings changed on the Kindle: state/settings.json.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import tomllib
from calendar import Calendar
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 600, 800
M = 36  # side margin
HOME = Path(os.environ.get("KDASH_HOME", Path(__file__).resolve().parent))
STATE = HOME / "state"
UA = {"User-Agent": "kindle-dash/0.2"}
LOCK = threading.RLock()
PUSH_LOCK = threading.Lock()   # one SSH push at a time (minute tick vs. timer alerts)

FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), HOME / "fonts", Path(__file__).resolve().parent / "fonts"]
FONTS = {"regular": "DejaVuSans.ttf", "bold": "DejaVuSans-Bold.ttf", "mono": "DejaVuSansMono.ttf"}

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail",
}

SCREENS = ["home", "clock", "weather", "timers", "calendar"]
SCREEN_TITLES = {"home": "Home", "clock": "Big clock", "weather": "Weather", "timers": "Timers", "calendar": "Calendar"}
PRESETS = [5, 10, 15, 25, 45, 60]  # default timer presets (minutes); changeable in Settings
PRESET_CHOICES = [1, 2, 3, 5, 10, 15, 20, 25, 30, 40, 45, 60, 90, 120]
SLEEP_CHOICES = [0, 1, 2, 5, 10, 15, 30, 60]   # screen timeout in minutes; 0 = never
PAGE_ROWS = 8                       # menu rows per page; longer menus get pages (page buttons flip)


# ======================================================================= config / state

def load_config() -> dict:
    path = HOME / "config.toml"
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    for k in ("kindle", "weather", "display", "server", "ntfy"):
        cfg.setdefault(k, {})
    return cfg


def read_json(name: str, default):
    try:
        return json.loads((STATE / name).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(name: str, data) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = STATE / (name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(STATE / name)


def settings(cfg: dict) -> dict:
    """Effective settings: config.toml defaults overridden by on-device changes."""
    w, d, n = cfg["weather"], cfg["display"], cfg["ntfy"]
    s = {
        "zip": w.get("zip", ""),
        "place": w.get("place", ""),
        "lat": w.get("latitude"),
        "lon": w.get("longitude"),
        "units": "C" if w.get("temperature_unit", "fahrenheit").startswith("c") else "F",
        "clock24": bool(d.get("clock_24h", False)),
        "full_refresh": int(d.get("full_refresh_minutes", 30)),
        "theme": d.get("theme", "light"),   # light | dark | auto (dark from sunset to sunrise)
        "ntfy": bool(n.get("enabled", bool(n.get("topic")))),   # timer-done alerts
        "ntfy_topic": n.get("topic", ""),
        "presets": list(d.get("timer_presets", PRESETS)),
        "sleep_battery": int(d.get("sleep_on_battery_minutes", 10)),   # 0 = never
        "sleep_plugged": int(d.get("sleep_plugged_in_minutes", 0)),
    }
    s["presets"] = sorted({int(m) for m in s["presets"]}) or list(PRESETS)
    s["ntfy_server"] = n.get("server", "https://ntfy.sh").rstrip("/")   # config.toml only
    s.update(read_json("settings.json", {}))
    return s


def save_setting(**kv) -> None:
    cur = read_json("settings.json", {})
    cur.update(kv)
    write_json("settings.json", cur)


def ui_state() -> dict:
    ui = read_json("ui.json", {})
    ui.setdefault("mode", "dash")      # dash | kindle
    ui.setdefault("screen", 0)
    ui.setdefault("menu", None)        # {"path": [...], "sel": int} or None
    ui.setdefault("edit", None)        # {"digits": "12345", "pos": 0} while editing the ZIP
    ui.setdefault("tsel", 0)           # selected preset on the timers screen
    ui.setdefault("asleep", False)     # screen timeout reached: sleep screen, no minute updates
    ui.setdefault("last_key", datetime.now().isoformat(timespec="seconds"))
    return ui


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for d in FONT_DIRS:
        p = d / FONTS[kind]
        if p.exists():
            return ImageFont.truetype(str(p), size)
    raise FileNotFoundError(f"font {FONTS[kind]} not found in {FONT_DIRS}")


def fit(d: ImageDraw.ImageDraw, text: str, kind: str, max_w: int, size: int) -> ImageFont.FreeTypeFont:
    while size > 10 and d.textlength(text, font=font(kind, size)) > max_w:
        size -= 4
    return font(kind, size)


# ======================================================================= weather

def zip_lookup(zipcode: str) -> dict:
    r = requests.get(f"https://api.zippopotam.us/us/{zipcode}", headers=UA, timeout=10)
    if r.status_code == 404:
        raise ValueError(f"ZIP {zipcode} not found")
    r.raise_for_status()
    p = r.json()["places"][0]
    return {"zip": zipcode, "lat": float(p["latitude"]), "lon": float(p["longitude"]),
            "place": f"{p['place name']}, {p['state abbreviation']}"}


def get_weather(s: dict) -> dict | None:
    if s.get("lat") is None or s.get("lon") is None:
        return None
    lat, lon = float(s["lat"]), float(s["lon"])
    unit = "celsius" if s["units"] == "C" else "fahrenheit"
    cache = read_json("weather.json", {})
    now = time.time()
    if (cache.get("lat"), cache.get("lon"), cache.get("unit")) == (lat, lon, unit) and now - cache.get("fetched", 0) < 600:
        return cache
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", headers=UA, timeout=10, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
            "temperature_unit": unit, "wind_speed_unit": "kmh" if unit == "celsius" else "mph",
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        })
        r.raise_for_status()
        data = r.json()
        data.update(lat=lat, lon=lon, unit=unit, fetched=now)
        write_json("weather.json", data)
        return data
    except requests.RequestException:
        if cache.get("lat") == lat:
            cache["stale"] = True
            return cache
        raise


def safe_weather(s: dict) -> tuple[dict | None, str | None]:
    try:
        return get_weather(s), None
    except Exception as e:  # network trouble must never blank the clock
        return None, str(e)[:60]


def wind_unit(s: dict) -> str:
    return "km/h" if s["units"] == "C" else "mph"


# ======================================================================= timers

DUR_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_duration(text: str) -> timedelta:
    if text.isdigit():
        return timedelta(minutes=int(text))
    m = DUR_RE.match(text.lower())
    if not m or not any(m.groups()):
        raise SystemExit(f"bad duration {text!r}: use e.g. 25m, 1h30m, 90s, or plain minutes")
    h, mi, s = (int(g or 0) for g in m.groups())
    return timedelta(hours=h, minutes=mi, seconds=s)


def add_timer(name: str, dur: timedelta) -> None:
    now = datetime.now()
    timers = [t for t in read_json("timers.json", []) if t["name"] != name]
    timers.append({"name": name, "start": now.isoformat(timespec="seconds"),
                   "end": (now + dur).isoformat(timespec="seconds")})
    write_json("timers.json", timers)


def clear_timers(name: str = "") -> None:
    write_json("timers.json", [t for t in read_json("timers.json", []) if name and t["name"] != name])


# ---- ntfy (phone notifications when a timer finishes)

TOPIC_CHARS = "abcdefghijkmnpqrstuvwxyz23456789"   # no 0/o/1/l: easy to type into the ntfy app


def ntfy_send(cfg: dict, s: dict, title: str, message: str, tags: str = "alarm_clock") -> None:
    if not s.get("ntfy_topic"):
        raise RuntimeError("no ntfy topic set")
    headers = {**UA, "Title": title, "Tags": tags, "Priority": str(cfg["ntfy"].get("priority", 4))}
    if cfg["ntfy"].get("token"):
        headers["Authorization"] = f"Bearer {cfg['ntfy']['token']}"
    r = requests.post(f"{s['ntfy_server']}/{s['ntfy_topic']}", data=message.encode(), headers=headers, timeout=8)
    r.raise_for_status()


def timer_watch(cfg: dict) -> None:
    """Every few seconds: when a timer finishes, send the ntfy alert and push a full frame right away."""
    while True:
        time.sleep(5)
        try:
            now = datetime.now()
            with LOCK:
                timers, fired = read_json("timers.json", []), []
                for t in timers:
                    end = datetime.fromisoformat(t["end"])
                    if end <= now and not t.get("notified"):
                        t["notified"] = True
                        if (now - end).total_seconds() < 600:   # skip alerts missed long ago (e.g. renderer was down)
                            fired.append(t)
                if fired:
                    write_json("timers.json", timers)
                    ui = ui_state()
                    ui.update(asleep=False, last_key=now.isoformat(timespec="seconds"))
                    write_json("ui.json", ui)
            if not fired:
                continue
            cfg = load_config()
            s = settings(cfg)
            for t in fired:
                print(f"{now:%H:%M:%S} timer done: {t['name']}", flush=True)
                if s["ntfy"] and s["ntfy_topic"]:
                    try:
                        start = datetime.fromisoformat(t.get("start", t["end"]))
                        ntfy_send(cfg, s, "Timer finished", f"{t['name']} timer is done (started {short_time(start, s['clock24'])})")
                    except Exception as e:
                        print(f"{now:%H:%M:%S} ntfy: {e}", file=sys.stderr, flush=True)
            push(cfg, "full")
        except Exception as e:
            print(f"{datetime.now():%H:%M:%S} timer watch: {e}", file=sys.stderr, flush=True)


def fmt_left(left: timedelta) -> str:
    secs = max(0, int(left.total_seconds()))
    h, rem = divmod(secs, 3600)
    m = rem // 60
    if h:
        return f"{h} h {m:02d} m"
    return f"{m} min" if m else "<1 min"


def active_timers(keep_done_minutes: int = 10) -> list[dict]:
    """Timers still running or finished in the last few minutes, soonest first."""
    now = datetime.now()
    timers, keep, out = read_json("timers.json", []), [], []
    for t in timers:
        end = datetime.fromisoformat(t["end"])
        start = datetime.fromisoformat(t.get("start", t["end"]))
        left = end - now
        if left.total_seconds() > -keep_done_minutes * 60:
            keep.append(t)
            total = max(1.0, (end - start).total_seconds())
            out.append({"name": t["name"], "left": left, "done": left.total_seconds() <= 0,
                        "frac": min(1.0, max(0.0, 1 - left.total_seconds() / total))})
    if len(keep) != len(timers):
        write_json("timers.json", keep)
    return sorted(out, key=lambda x: x["left"])


def timers_cmd(args: list[str]) -> None:
    if not args or args[0] == "list":
        for t in active_timers(keep_done_minutes=10**6):
            print(f"{t['name']:<20} {'done' if t['done'] else fmt_left(t['left'])}")
        return
    if args[0] == "add" and len(args) >= 3:
        name, dur = " ".join(args[1:-1]), parse_duration(args[-1])
        add_timer(name, dur)
        print(f"{name}: {fmt_left(dur)}")
        return
    if args[0] == "clear":
        clear_timers(" ".join(args[1:]))
        return
    raise SystemExit(__doc__)


# ======================================================================= small helpers

def clock_text(dt: datetime, clock24: bool) -> tuple[str, str]:
    if clock24:
        return dt.strftime("%H:%M"), ""
    return f"{dt.hour % 12 or 12}:{dt.minute:02d}", "AM" if dt.hour < 12 else "PM"


def short_time(dt: datetime, clock24: bool) -> str:
    a, b = clock_text(dt, clock24)
    return f"{a} {b}".strip()


def hour_label(dt: datetime, clock24: bool) -> str:
    return dt.strftime("%H:%M") if clock24 else f"{dt.hour % 12 or 12}{'am' if dt.hour < 12 else 'pm'}"


def moon_phase(d: date) -> tuple[str, float]:
    """Approximate moon phase: name and illuminated fraction."""
    synodic = 29.530588853
    age = ((datetime(d.year, d.month, d.day, 12) - datetime(2000, 1, 6, 18, 14)).total_seconds() / 86400) % synodic
    illum = (1 - math.cos(2 * math.pi * age / synodic)) / 2
    names = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
             "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]
    return names[int((age / synodic) * 8 + 0.5) % 8], illum


def sun_times(wx: dict, clock24: bool) -> str:
    try:
        rise = datetime.fromisoformat(wx["daily"]["sunrise"][0])
        sset = datetime.fromisoformat(wx["daily"]["sunset"][0])
        return f"Sunrise {short_time(rise, clock24)}  ·  Sunset {short_time(sset, clock24)}"
    except (KeyError, IndexError, ValueError):
        return ""


THEMES = ["light", "dark", "auto"]
THEME_LABELS = {"light": "Light", "dark": "Dark", "auto": "Auto (dark after sunset)"}


def is_dark(s: dict, wx: dict | None, now: datetime) -> bool:
    theme = s.get("theme", "light")
    if theme != "auto":
        return theme == "dark"
    try:
        rise = datetime.fromisoformat(wx["daily"]["sunrise"][0])
        sset = datetime.fromisoformat(wx["daily"]["sunset"][0])
        return now < rise or now >= sset
    except (TypeError, KeyError, IndexError, ValueError):
        return now.hour >= 21 or now.hour < 7


def page_dots(d: ImageDraw.ImageDraw, idx: int) -> None:
    n, gap, r = len(SCREENS), 22, 5
    x0 = W // 2 - (n - 1) * gap // 2
    for i in range(n):
        x = x0 + i * gap
        box = [x - r, H - 24 - r, x + r, H - 24 + r]
        d.ellipse(box, fill=0 if i == idx else 255, outline=0, width=2)


def footer(d: ImageDraw.ImageDraw, now: datetime, s: dict, battery: str | None, toast: str | None) -> None:
    left = toast or ""
    right = f"{short_time(now, s['clock24'])}" + (f"  ·  {battery}%" if battery else "")
    if left:
        d.text((M, H - 16), left, font=font("bold", 16), fill=0, anchor="ls")
    d.text((W - M, H - 16), right, font=font("regular", 15), fill=110, anchor="rs")


# ======================================================================= screens

def screen_home(d, now, s, wx, err):
    center = W // 2
    d.text((center, 62), now.strftime("%A, %B ") + str(now.day), font=font("regular", 34), fill=0, anchor="ms")
    hhmm, ampm = clock_text(now, s["clock24"])
    big, small = font("bold", 168), font("regular", 40)
    wb = d.textlength(hhmm, font=big)
    ws = d.textlength(ampm, font=small) + 10 if ampm else 0
    x = (W - wb - ws) / 2
    d.text((x, 235), hhmm, font=big, fill=0, anchor="ls")
    if ampm:
        d.text((x + wb + 10, 235), ampm, font=small, fill=0, anchor="ls")
    d.line([M, 280, W - M, 280], fill=0, width=2)

    y = 300
    if wx:
        cur, daily = wx["current"], wx["daily"]
        d.text((M, y + 118), f"{round(cur['temperature_2m'])}°", font=font("bold", 120), fill=0, anchor="ls")
        x2 = 300
        d.text((x2, y + 38), WMO.get(cur["weather_code"], "?"), font=fit(d, WMO.get(cur["weather_code"], "?"), "bold", W - M - x2, 32), fill=0, anchor="ls")
        d.text((x2, y + 76), f"Feels {round(cur['apparent_temperature'])}°  ·  {round(cur['wind_speed_10m'])} {wind_unit(s)}",
               font=font("regular", 22), fill=0, anchor="ls")
        d.text((x2, y + 110), f"H {round(daily['temperature_2m_max'][0])}°  L {round(daily['temperature_2m_min'][0])}°",
               font=font("regular", 22), fill=0, anchor="ls")
        place = f"{daily['precipitation_probability_max'][0] or 0}% rain today  ·  {s.get('place') or ''}"
        if wx.get("stale"):
            place += "  (stale)"
        d.text((x2, y + 140), place, font=fit(d, place, "regular", W - M - x2, 18), fill=90, anchor="ls")

        times = [datetime.fromisoformat(t) for t in wx["hourly"]["time"]]
        start = next((i for i, t in enumerate(times) if t >= now.replace(minute=0, second=0, microsecond=0)), 0) + 1
        slots = list(range(start, len(times), 2))[:6]
        col = (W - 2 * M) / max(1, len(slots))
        top = y + 175
        for n, i in enumerate(slots):
            cx = M + col * n + col / 2
            d.text((cx, top), hour_label(times[i], s["clock24"]), font=font("regular", 20), fill=0, anchor="mt")
            d.text((cx, top + 30), f"{round(wx['hourly']['temperature_2m'][i])}°", font=font("bold", 30), fill=0, anchor="mt")
            p = wx["hourly"]["precipitation_probability"][i]
            d.text((cx, top + 70), f"{p}%" if p else "–", font=font("regular", 18), fill=70, anchor="mt")
        y = top + 105
    else:
        msg = f"Weather unavailable: {err}" if err else "Weather: set a ZIP code in Menu → Settings"
        d.text((M, y + 30), msg, font=fit(d, msg, "regular", W - 2 * M, 20), fill=60, anchor="ls")
        y += 60
    d.line([M, y, W - M, y], fill=0, width=2)

    y += 44
    timers = active_timers()
    if timers:
        for t in timers[:3]:
            d.text((M, y), t["name"], font=font("bold" if t["done"] else "regular", 30), fill=0, anchor="ls")
            d.text((W - M, y), "DONE" if t["done"] else fmt_left(t["left"]), font=font("bold", 30), fill=0, anchor="rs")
            y += 48
    else:
        d.text((M, y), "No timers", font=font("regular", 24), fill=130, anchor="ls")


def screen_clock(d, now, s, wx, err):
    hhmm, ampm = clock_text(now, s["clock24"])
    big = fit(d, hhmm, "bold", W - 50, 260)
    d.text((W // 2, 120), now.strftime("%A"), font=font("regular", 44), fill=0, anchor="ms")
    d.text((W // 2, 168), now.strftime("%B ") + str(now.day) + now.strftime(", %Y"), font=font("regular", 30), fill=60, anchor="ms")
    d.text((W // 2, 450), hhmm, font=big, fill=0, anchor="ms")
    if ampm:
        d.text((W // 2, 520), ampm, font=font("regular", 44), fill=0, anchor="ms")
    d.line([M + 80, 575, W - M - 80, 575], fill=0, width=2)
    y = 625
    if wx:
        cur = wx["current"]
        line = f"{round(cur['temperature_2m'])}°  {WMO.get(cur['weather_code'], '')}"
        d.text((W // 2, y), line, font=fit(d, line, "bold", W - 2 * M, 34), fill=0, anchor="ms")
        y += 42
    timers = [t for t in active_timers() if not t["done"]]
    if timers:
        line = f"{timers[0]['name']}: {fmt_left(timers[0]['left'])}"
        d.text((W // 2, y), line, font=fit(d, line, "regular", W - 2 * M, 26), fill=0, anchor="ms")


def screen_weather(d, now, s, wx, err):
    title = f"Weather  ·  {s.get('place') or 'no location'}"
    d.text((M, 52), title, font=fit(d, title, "bold", W - 2 * M, 30), fill=0, anchor="ls")
    if not wx:
        msg = f"Unavailable: {err}" if err else "Set a ZIP code in Menu → Settings"
        d.text((M, 120), msg, font=fit(d, msg, "regular", W - 2 * M, 24), fill=60, anchor="ls")
        return
    cur, daily, hourly = wx["current"], wx["daily"], wx["hourly"]
    d.text((M, 175), f"{round(cur['temperature_2m'])}°", font=font("bold", 100), fill=0, anchor="ls")
    x2 = 270
    cond = WMO.get(cur["weather_code"], "?")
    d.text((x2, 100), cond, font=fit(d, cond, "bold", W - M - x2, 30), fill=0, anchor="ls")
    for i, line in enumerate([
        f"Feels {round(cur['apparent_temperature'])}°  ·  Humidity {cur['relative_humidity_2m']}%",
        f"Wind {round(cur['wind_speed_10m'])} {wind_unit(s)}",
        sun_times(wx, s["clock24"]),
    ]):
        d.text((x2, 134 + i * 28), line, font=fit(d, line, "regular", W - M - x2, 20), fill=0, anchor="ls")

    # next 24 h: temperature line over precipitation bars
    times = [datetime.fromisoformat(t) for t in hourly["time"]]
    i0 = next((i for i, t in enumerate(times) if t >= now.replace(minute=0, second=0, microsecond=0)), 0)
    idx = list(range(i0, min(i0 + 25, len(times))))
    temps = [hourly["temperature_2m"][i] for i in idx]
    pops = [hourly["precipitation_probability"][i] or 0 for i in idx]
    gx0, gx1, gy0, gy1 = M + 34, W - M, 230, 380
    lo, hi = math.floor(min(temps)) - 1, math.ceil(max(temps)) + 1
    step = (gx1 - gx0) / max(1, len(idx) - 1)
    for k, p in enumerate(pops):
        if p:
            x = gx0 + k * step
            d.rectangle([x - step * 0.35, gy1 - (gy1 - gy0) * p / 100, x + step * 0.35, gy1], fill=200)
    pts = [(gx0 + k * step, gy1 - (t - lo) / (hi - lo) * (gy1 - gy0)) for k, t in enumerate(temps)]
    d.line(pts, fill=0, width=4, joint="curve")
    d.line([gx0, gy1, gx1, gy1], fill=0, width=1)
    d.text((gx0 - 6, gy0 + 8), f"{hi}°", font=font("regular", 16), fill=60, anchor="rm")
    d.text((gx0 - 6, gy1 - 8), f"{lo}°", font=font("regular", 16), fill=60, anchor="rm")
    for k in range(0, len(idx), 6):
        d.text((gx0 + k * step, gy1 + 8), hour_label(times[idx[k]], s["clock24"]), font=font("regular", 16), fill=0, anchor="mt")
    d.text((W - M, gy0 - 10), "next 24 h  ·  bars = rain chance", font=font("regular", 14), fill=110, anchor="rs")

    # 7-day list
    y = 450
    d.line([M, y - 30, W - M, y - 30], fill=0, width=2)
    for i in range(min(7, len(daily["time"]))):
        day = date.fromisoformat(daily["time"][i])
        name = "Today" if i == 0 else day.strftime("%a")
        cond = WMO.get(daily["weather_code"][i], "?")
        d.text((M, y), name, font=font("bold", 24), fill=0, anchor="ls")
        d.text((M + 95, y), cond, font=fit(d, cond, "regular", 210, 22), fill=0, anchor="ls")
        pop = daily["precipitation_probability_max"][i] or 0
        d.text((W - M - 150, y), f"{pop}%" if pop else "", font=font("regular", 20), fill=80, anchor="rs")
        d.text((W - M, y), f"{round(daily['temperature_2m_max'][i])}° / {round(daily['temperature_2m_min'][i])}°",
               font=font("bold", 24), fill=0, anchor="rs")
        y += 42


def screen_timers(d, now, s, wx, err, ui):
    d.text((M, 52), "Timers", font=font("bold", 34), fill=0, anchor="ls")
    timers = active_timers()
    y = 100
    if not timers:
        d.text((M, y + 30), "No timers running", font=font("regular", 24), fill=120, anchor="ls")
        y += 70
    for t in timers[:4]:
        d.text((M, y + 30), t["name"], font=font("bold" if t["done"] else "regular", 28), fill=0, anchor="ls")
        d.text((W - M, y + 30), "DONE" if t["done"] else fmt_left(t["left"]), font=font("bold", 28), fill=0, anchor="rs")
        d.rectangle([M, y + 44, W - M, y + 58], outline=0, width=2)
        d.rectangle([M, y + 44, M + (W - 2 * M) * t["frac"], y + 58], fill=0)
        y += 80
    # preset grid, navigated with the 5-way
    top = 470
    d.text((M, top - 20), "Start a timer  ·  5-way to pick, press to start", font=font("regular", 18), fill=80, anchor="ls")
    presets = s["presets"]
    items = [f"{m} min" for m in presets] + ["Clear all"]
    cols = grid_cols(len(presets))
    rows = -(-len(items) // cols)
    bw = (W - 2 * M - 10 * (cols - 1)) // cols
    bh = min(78, (H - 40 - top) // rows - 12)      # shrink the buttons when there are many presets
    for i, label in enumerate(items):
        r, c = divmod(i, cols)
        x0, y0 = M + c * (bw + 10), top + r * (bh + 12)
        x1 = x0 + bw if i < len(presets) else W - M
        sel = i == ui.get("tsel", 0)
        d.rounded_rectangle([x0, y0, x1, y0 + bh], radius=10, fill=0 if sel else 255, outline=0, width=3)
        d.text(((x0 + x1) / 2, y0 + bh / 2), label, font=fit(d, label, "bold", x1 - x0 - 12, 26 if cols == 3 else 22),
               fill=255 if sel else 0, anchor="mm")


def grid_cols(n_presets: int) -> int:
    return 3 if n_presets + 1 <= 9 else 4


def screen_sleep(d, now, s, ui, battery):
    """Shown after the screen timeout. Static: it isn't updated until a button press (or a timer) wakes it."""
    cx = W // 2
    d.ellipse([cx - 60, 230, cx + 60, 350], fill=0)                 # crescent moon
    d.ellipse([cx - 25, 210, cx + 85, 320], fill=255)
    d.text((cx, 430), "Sleeping", font=font("bold", 52), fill=0, anchor="ms")
    d.text((cx, 475), f"since {short_time(now, s['clock24'])}, {now:%a %b} {now.day}",
           font=font("regular", 24), fill=90, anchor="ms")
    d.text((cx, 560), "Press any button to wake", font=font("regular", 26), fill=0, anchor="ms")
    power = read_json("kindle.json", {})
    if battery:
        d.text((cx, H - 40), f"Battery {battery}%" + ("  ·  plugged in" if power.get("plugged") else ""),
               font=font("regular", 18), fill=110, anchor="ms")


def screen_calendar(d, now, s, wx, err):
    today = now.date()
    d.text((W // 2, 64), today.strftime("%B %Y"), font=font("bold", 40), fill=0, anchor="ms")
    cal = Calendar(firstweekday=6)  # Sunday first
    weeks = cal.monthdatescalendar(today.year, today.month)
    cw, ch, top = (W - 2 * M) / 7, 64, 120
    for i, name in enumerate(["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]):
        d.text((M + cw * i + cw / 2, top), name, font=font("bold", 22), fill=0, anchor="mm")
    d.line([M, top + 22, W - M, top + 22], fill=0, width=2)
    for r, week in enumerate(weeks):
        for c, day in enumerate(week):
            cx, cy = M + cw * c + cw / 2, top + 58 + r * ch
            if day == today:
                d.ellipse([cx - 27, cy - 27, cx + 27, cy + 27], fill=0)
            fill = 255 if day == today else (0 if day.month == today.month else 170)
            d.text((cx, cy), str(day.day), font=font("bold" if day == today else "regular", 28), fill=fill, anchor="mm")
    y = top + 58 + len(weeks) * ch + 10
    d.line([M, y, W - M, y], fill=0, width=2)
    doy = today.timetuple().tm_yday
    days_in_year = 366 if (today.year % 4 == 0 and (today.year % 100 or today.year % 400 == 0)) else 365
    lines = [f"Day {doy} of {days_in_year}  ·  Week {today.isocalendar()[1]}"]
    phase, illum = moon_phase(today)
    lines.append(f"{phase}  ·  {round(illum * 100)}% lit")
    if wx:
        lines.append(sun_times(wx, s["clock24"]))
    for i, line in enumerate(lines):
        d.text((W // 2, y + 44 + i * 40), line, font=fit(d, line, "regular", W - 2 * M, 24), fill=0, anchor="ms")


# ======================================================================= menu

def sleep_label(minutes: int) -> str:
    return f"after {minutes} min" if minutes else "never"


def menu_tree(s: dict) -> dict:
    zip_label = f"ZIP code: {s['zip'] or 'not set'}" + (f" ({s['place']})" if s.get("place") else "")
    return {
        "title": "Menu",
        "items": [
            {"label": "Go to screen", "sub": {"title": "Screens", "items": [
                {"label": SCREEN_TITLES[n], "act": ("goto", i)} for i, n in enumerate(SCREENS)]}},
            {"label": "Start a timer", "sub": {"title": "Start a timer", "items": [
                {"label": f"{m} minute{'s' if m != 1 else ''}", "act": ("timer", m)} for m in s["presets"]] + [
                {"label": "Clear all timers", "act": ("cleartimers", None)}]}},
            {"label": "Settings", "sub": {"title": "Settings", "pages": [{"title": "Settings", "items": [
                {"label": zip_label, "act": ("editzip", None)},
                {"label": f"Units: °{s['units']}", "act": ("units", None)},
                {"label": f"Clock: {'24-hour' if s['clock24'] else '12-hour'}", "act": ("clock", None)},
                {"label": f"Timer alerts (ntfy): {'on' if s['ntfy'] else 'off'}", "act": ("ntfy", None),
                 "hint": f"Phone: subscribe to \"{s['ntfy_topic']}\" in the ntfy app" if s["ntfy_topic"]
                 else "Turning this on creates a topic to subscribe to"},
                {"label": "Send a test alert", "act": ("ntfytest", None),
                 "hint": f"{s['ntfy_server']}/{s['ntfy_topic']}" if s["ntfy_topic"] else "Turn timer alerts on first"},
            ]}, {"title": "Display", "items": [
                {"label": f"Theme: {THEME_LABELS.get(s['theme'], s['theme'])}", "act": ("theme", None)},
                {"label": f"Full refresh: every {s['full_refresh']} min" if s["full_refresh"] else "Full refresh: off",
                 "act": ("fullrefresh", None)},
                {"label": f"Sleep on battery: {sleep_label(s['sleep_battery'])}", "act": ("sleep", "sleep_battery"),
                 "hint": "Idle time before the sleep screen · any button wakes"},
                {"label": f"Sleep when plugged in: {sleep_label(s['sleep_plugged'])}", "act": ("sleep", "sleep_plugged"),
                 "hint": "Idle time before the sleep screen · any button wakes"},
            ]}] + [{"title": "Timer presets", "items": [
                {"label": f"{'☑' if m in s['presets'] else '☐'}  {m} minute{'s' if m != 1 else ''}", "act": ("preset", m),
                 "hint": "Press to show or hide it on the Timers screen"}
                for m in PRESET_CHOICES[i:i + 7]]} for i in range(0, len(PRESET_CHOICES), 7)]}},
            {"label": "Refresh screen", "act": ("refresh", None)},
            {"label": "Use as a Kindle", "act": ("kindle", None),
             "hint": "Double-press Home to come back"},
            {"label": "Restart Kindle", "sub": {"title": "Restart the Kindle?", "items": [
                {"label": "No, go back", "act": ("back", None)},
                {"label": "Yes, restart now", "act": ("reboot", None)}]}},
            {"label": "Close menu", "act": ("close", None)},
        ],
    }


def menu_pages(node: dict) -> list[dict]:
    """A menu node's pages: explicit ("pages") or its "items" cut into PAGE_ROWS chunks."""
    if "pages" in node:
        return node["pages"]
    items = node["items"]
    return [{"title": node["title"], "items": items[i:i + PAGE_ROWS]} for i in range(0, max(1, len(items)), PAGE_ROWS)]


def menu_items(node: dict) -> list[dict]:
    """All items of a node across its pages; the selection index counts through these."""
    return [it for pg in menu_pages(node) for it in pg["items"]]


def menu_page_of(node: dict, sel: int) -> tuple[int, int]:
    """(page index, index of that page's first item) for a selection."""
    first = 0
    for pi, pg in enumerate(menu_pages(node)):
        if sel < first + len(pg["items"]):
            return pi, first
        first += len(pg["items"])
    return 0, 0


def current_menu(ui: dict, s: dict) -> dict:
    node = menu_tree(s)
    for i in ui["menu"]["path"]:
        node = menu_items(node)[i]["sub"]
    return node


def draw_panel(d, title: str, top: int, bottom: int) -> None:
    d.rectangle([20, top, W - 20, bottom], fill=255, outline=0, width=4)
    d.rectangle([20, top, W - 20, top + 60], fill=0)
    d.text((40, top + 42), title, font=font("bold", 30), fill=255, anchor="ls")


def draw_menu(d, ui: dict, s: dict) -> None:
    node = current_menu(ui, s)
    pages, sel = menu_pages(node), ui["menu"]["sel"]
    pi, first = menu_page_of(node, sel)
    items = pages[pi]["items"]
    paged = len(pages) > 1
    row = 58
    top = 110
    rows = max(len(pg["items"]) for pg in pages)    # same panel size on every page
    bottom = top + 60 + 16 + row * rows + 70 + (30 if paged else 0)
    draw_panel(d, pages[pi]["title"], top, bottom)
    y = top + 76
    for i, it in enumerate(items, start=first):
        label = it["label"] + ("  ›" if "sub" in it else "")
        if i == sel:
            d.rectangle([30, y, W - 30, y + row - 6], fill=0)
        d.text((48, y + (row - 6) / 2), label, font=fit(d, label, "regular", W - 110, 28),
               fill=255 if i == sel else 0, anchor="lm")
        y += row
    hint = items[sel - first].get("hint") or "5-way: move · press: select · Back: up a level"
    d.text((W // 2, bottom - (56 if paged else 26)), hint, font=fit(d, hint, "regular", W - 80, 18), fill=80, anchor="ms")
    if paged:
        # page indicator: ◀ Page 2 of 3 ▶ with dots, flipped with the page buttons
        label = f"◀  Page {pi + 1} of {len(pages)}  ▶"
        d.line([30, bottom - 44, W - 30, bottom - 44], fill=180, width=1)
        d.text((W // 2 - 10 * len(pages), bottom - 14), label, font=font("bold", 20), fill=0, anchor="rs")
        for k in range(len(pages)):
            cx, cy = W // 2 + 10 + k * 20, bottom - 21
            d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=0 if k == pi else 255, outline=0, width=2)
        d.text((W - 36, bottom - 14), "page keys", font=font("regular", 15), fill=110, anchor="rs")


def draw_zip_editor(d, ui: dict) -> None:
    ed = ui["edit"]
    draw_panel(d, "ZIP code", 200, 560)
    cw, x0, y0 = 80, (W - 5 * 80 - 4 * 12) // 2, 300
    for i, ch in enumerate(ed["digits"]):
        x = x0 + i * (cw + 12)
        sel = i == ed["pos"]
        d.rectangle([x, y0, x + cw, y0 + 110], fill=0 if sel else 255, outline=0, width=3)
        d.text((x + cw / 2, y0 + 55), ch, font=font("bold", 70), fill=255 if sel else 0, anchor="mm")
        if sel:
            d.text((x + cw / 2, y0 - 12), "▲", font=font("regular", 22), fill=0, anchor="ms")
            d.text((x + cw / 2, y0 + 140), "▼", font=font("regular", 22), fill=0, anchor="ms")
    msg = ed.get("error") or "Up/down: change digit · left/right: move"
    d.text((W // 2, 495), msg, font=fit(d, msg, "bold" if ed.get("error") else "regular", W - 80, 20), fill=0, anchor="ms")
    d.text((W // 2, 530), "Press: save · Back: cancel", font=font("regular", 20), fill=80, anchor="ms")


# ======================================================================= render

def render(cfg: dict, ui: dict | None = None, battery: str | None = None) -> Image.Image:
    s = settings(cfg)
    ui = ui or ui_state()
    now = datetime.now()
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    wx, err = safe_weather(s)
    if ui.get("asleep"):
        screen_sleep(d, now, s, ui, battery)
        return ImageOps.invert(img) if is_dark(s, wx, now) else img
    name = SCREENS[ui["screen"] % len(SCREENS)]
    if name == "timers":
        screen_timers(d, now, s, wx, err, ui)
    else:
        {"home": screen_home, "clock": screen_clock, "weather": screen_weather,
         "calendar": screen_calendar}[name](d, now, s, wx, err)
    page_dots(d, ui["screen"] % len(SCREENS))
    footer(d, now, s, battery, ui.pop("toast", None))
    if ui.get("edit"):
        draw_zip_editor(d, ui)
    elif ui.get("menu"):
        draw_menu(d, ui, s)
    if is_dark(s, wx, now):
        img = ImageOps.invert(img)
    return img


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ======================================================================= key handling

def handle_key(key: str, cfg: dict) -> tuple[dict, str | None, str]:
    """Apply one button press. Returns (ui, action, refresh) where action is None|'kindle'|'reboot'|'takeover'."""
    ui = ui_state()
    s = settings(cfg)
    action, refresh = None, "partial"
    n = len(SCREENS)

    ui["last_key"] = datetime.now().isoformat(timespec="seconds")
    if ui["mode"] == "kindle":
        if key == "resume":
            ui.update(mode="dash", menu=None, edit=None, asleep=False)
            action, refresh = "takeover", "full"
        write_json("ui.json", ui)
        return ui, action, refresh

    if ui["asleep"]:                         # ---- sleep screen: the press only wakes it
        ui["asleep"] = False
        write_json("ui.json", ui)
        return ui, None, "full"

    if ui.get("edit"):                       # ---- ZIP editor
        ed = ui["edit"]
        digits = list(ed["digits"])
        if key in ("up", "down"):
            digits[ed["pos"]] = str((int(digits[ed["pos"]]) + (1 if key == "up" else -1)) % 10)
            ed["error"] = None
        elif key in ("left", "right"):
            ed["pos"] = (ed["pos"] + (1 if key == "right" else -1)) % 5
        elif key == "select":
            z = "".join(digits)
            try:
                found = zip_lookup(z)
                save_setting(**found)
                ui["edit"] = None
                ui["toast"] = f"Weather: {found['place']}"
                refresh = "full"
            except Exception as e:
                ed["error"] = str(e)[:50]
        elif key in ("back", "menu"):
            ui["edit"] = None
        ed["digits"] = "".join(digits)

    elif ui.get("menu"):                     # ---- menu
        m = ui["menu"]
        node = current_menu(ui, s)
        items = menu_items(node)
        m["sel"] = min(m["sel"], len(items) - 1)
        if key in ("pgfwd", "pgback"):           # flip pages; lands on the page's first row
            pages = menu_pages(node)
            pi, _ = menu_page_of(node, m["sel"])
            pi = (pi + (1 if key == "pgfwd" else -1)) % len(pages)
            m["sel"] = sum(len(pg["items"]) for pg in pages[:pi])
        elif key == "up":
            m["sel"] = (m["sel"] - 1) % len(items)
        elif key == "down":
            m["sel"] = (m["sel"] + 1) % len(items)
        elif key in ("back", "left"):
            if m["path"]:
                m["sel"] = m["path"].pop()
            else:
                ui["menu"], refresh = None, "full"
        elif key in ("menu", "home"):
            ui["menu"], refresh = None, "full"
            if key == "home":
                ui["screen"] = 0
        elif key in ("select", "right"):
            it = items[m["sel"]]
            if "sub" in it:
                m["path"].append(m["sel"])
                m["sel"] = 0
            elif key == "select":
                kind, arg = it["act"]
                close = True
                if kind == "goto":
                    ui["screen"] = arg
                elif kind == "timer":
                    add_timer(f"{arg} min", timedelta(minutes=arg))
                    ui["toast"] = f"Timer started: {arg} min"
                elif kind == "cleartimers":
                    clear_timers()
                    ui["toast"] = "Timers cleared"
                elif kind == "editzip":
                    ui["edit"] = {"digits": (s["zip"] or "00000").zfill(5)[:5], "pos": 0}
                elif kind == "units":
                    save_setting(units="C" if s["units"] == "F" else "F")
                    close = False
                elif kind == "clock":
                    save_setting(clock24=not s["clock24"])
                    close = False
                elif kind == "theme":
                    cur = s["theme"] if s["theme"] in THEMES else "light"
                    save_setting(theme=THEMES[(THEMES.index(cur) + 1) % len(THEMES)])
                    close, refresh = False, "full"
                elif kind == "fullrefresh":
                    opts = [15, 30, 60, 0]
                    save_setting(full_refresh=opts[(opts.index(s["full_refresh"]) + 1) % len(opts)]
                                 if s["full_refresh"] in opts else 30)
                    close = False
                elif kind == "sleep":
                    cur = s[arg] if s[arg] in SLEEP_CHOICES else 0
                    save_setting(**{arg: SLEEP_CHOICES[(SLEEP_CHOICES.index(cur) + 1) % len(SLEEP_CHOICES)]})
                    close = False
                elif kind == "preset":
                    cur = set(s["presets"])
                    if arg in cur and len(cur) == 1:
                        ui["toast"] = "Keep at least one preset"
                    else:
                        cur ^= {arg}
                        save_setting(presets=sorted(cur))
                    close = False
                elif kind == "ntfy":
                    if s["ntfy"]:
                        save_setting(ntfy=False)
                        ui["toast"] = "Timer alerts off"
                    else:
                        topic = s["ntfy_topic"] or "kdash-" + "".join(secrets.choice(TOPIC_CHARS) for _ in range(10))
                        save_setting(ntfy=True, ntfy_topic=topic)
                        ui["toast"] = f"Alerts on: subscribe to {topic}"
                    close = False
                elif kind == "ntfytest":
                    close = False
                    try:
                        ntfy_send(cfg, s, "kindle-dash test", "Timer alerts from your Kindle dashboard work.", "white_check_mark")
                        ui["toast"] = "Test alert sent"
                    except Exception as e:
                        ui["toast"] = f"ntfy failed: {str(e)[:40]}"
                elif kind == "refresh":
                    pass
                elif kind == "back":
                    m["sel"] = m["path"].pop() if m["path"] else 0
                    close = False
                elif kind == "kindle":
                    ui["mode"], action = "kindle", "kindle"
                elif kind == "reboot":
                    action = "reboot"
                elif kind == "close":
                    pass
                if close:
                    ui["menu"] = None
                    refresh = "full"

    else:                                    # ---- screens
        name = SCREENS[ui["screen"] % n]
        if key == "pgfwd" or (key == "right" and name != "timers"):
            ui["screen"] = (ui["screen"] + 1) % n
            refresh = "full"
        elif key == "pgback" or (key == "left" and name != "timers"):
            ui["screen"] = (ui["screen"] - 1) % n
            refresh = "full"
        elif key == "menu":
            ui["menu"] = {"path": [], "sel": 0}
        elif key in ("back", "home"):
            if ui["screen"] != 0:
                ui["screen"], refresh = 0, "full"
        elif key == "kbd":
            refresh = "full"
        elif name == "timers" and key in ("up", "down", "left", "right", "select"):
            presets, cols = s["presets"], grid_cols(len(s["presets"]))
            total = len(presets) + 1
            t = min(ui.get("tsel", 0), total - 1)
            if key == "left":
                t = (t - 1) % total
            elif key == "right":
                t = (t + 1) % total
            elif key == "up":
                t = t - cols if t >= cols else t
            elif key == "down":
                t = min(total - 1, t + cols)
            elif key == "select":
                if t < len(presets):
                    add_timer(f"{presets[t]} min", timedelta(minutes=presets[t]))
                    ui["toast"] = f"Timer started: {presets[t]} min"
                else:
                    clear_timers()
                    ui["toast"] = "Timers cleared"
            ui["tsel"] = t

    write_json("ui.json", ui)
    return ui, action, refresh


# ======================================================================= Kindle push / server

def ssh_cmd(cfg: dict, remote: str) -> list[str]:
    k = cfg["kindle"]
    return ["ssh", "-i", k.get("key", str(HOME / ".ssh" / "kindle")), "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6", "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=5",
            k.get("host", "root@KINDLE_IP"), remote]


def push(cfg: dict, refresh: str = "partial") -> None:
    """Minute tick: push the current frame (dash mode), or just make sure the key daemon runs (kindle mode)."""
    with PUSH_LOCK:
        _push(cfg, refresh)


def _push(cfg: dict, refresh: str) -> None:
    with LOCK:
        ui = ui_state()
        if refresh == "ensure" or ui["mode"] == "kindle":
            res = subprocess.run(ssh_cmd(cfg, "sh /mnt/us/kdash/show.sh ensure"), capture_output=True, timeout=30)
            save_power(res.stdout)
            return
        battery = read_json("kindle.json", {}).get("battery")
        data = png_bytes(render(cfg, ui, battery))
        write_json("ui.json", ui)   # toast consumed
    res = subprocess.run(ssh_cmd(cfg, f"cat > /var/tmp/kdash.png && sh /mnt/us/kdash/show.sh {refresh}"),
                         input=data, capture_output=True, timeout=40)
    if res.returncode != 0:
        raise RuntimeError(f"push failed ({res.returncode}): {res.stderr.decode(errors='replace').strip()[-200:]}")
    save_power(res.stdout)


def save_power(out: bytes) -> None:
    """show.sh prints `kdash-power CAPACITY PLUGGED`; keep it for the footer and the screen timeout."""
    for line in out.decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "kdash-power" and parts[1].isdigit():
            write_json("kindle.json", {"battery": parts[1], "plugged": parts[2] == "1",
                                       "seen": datetime.now().isoformat(timespec="seconds")})


def minute_loop(cfg: dict) -> None:
    dark_before: bool | None = None
    while True:
        time.sleep(60 - (time.time() % 60) + 0.2)
        cfg = load_config()
        s = settings(cfg)
        now = datetime.now()
        dark_now = is_dark(s, safe_weather(s)[0], now)
        full = (dark_now != dark_before
                or (s["full_refresh"] and (now.hour * 60 + now.minute) % s["full_refresh"] == 0))
        dark_before = dark_now
        with LOCK:
            ui = ui_state()
            plugged = read_json("kindle.json", {}).get("plugged", False)
            timeout = s["sleep_plugged"] if plugged else s["sleep_battery"]
            idle = (now - datetime.fromisoformat(ui["last_key"])).total_seconds()
            mode = "full" if full else "partial"
            if ui["mode"] == "dash" and ui["asleep"]:
                if timeout:
                    mode = "ensure"            # stay asleep: only keep the button daemon alive, read power
                else:
                    ui["asleep"], mode = False, "full"   # e.g. plugged in with "never": wake up
            elif ui["mode"] == "dash" and timeout and idle >= timeout * 60:
                ui.update(asleep=True, menu=None, edit=None)
                mode = "full"
            write_json("ui.json", ui)
        try:
            push(cfg, mode)
        except Exception as e:
            print(f"{now:%H:%M:%S} {e}", file=sys.stderr, flush=True)


class KeyHandler(BaseHTTPRequestHandler):
    server_version = "kindle-dash"

    def log_message(self, fmt, *args):
        print(f"{datetime.now():%H:%M:%S} {self.client_address[0]} {fmt % args}", flush=True)

    def do_GET(self):
        allowed = self.server.allowed  # type: ignore[attr-defined]
        if allowed and self.client_address[0] not in allowed:
            self.send_error(403)
            return
        url = urlparse(self.path)
        q = parse_qs(url.query)
        cfg = load_config()
        if url.path == "/key":
            key = (q.get("k") or [""])[0]
            with LOCK:
                ui, action, refresh = handle_key(key, cfg)
                body = b""
                if action not in ("kindle", "reboot") and ui["mode"] == "dash":
                    body = png_bytes(render(cfg, ui, read_json("kindle.json", {}).get("battery")))
                    write_json("ui.json", ui)
            self.send_response(200 if body else 204)
            self.send_header("X-Kdash-Action", action or "draw")
            self.send_header("X-Kdash-Refresh", refresh)
            if body:
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/frame.png":
            with LOCK:
                body = png_bytes(render(cfg))
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)


def serve(cfg: dict) -> None:
    srv_cfg = cfg["server"]
    host, port = srv_cfg.get("bind", "0.0.0.0"), int(srv_cfg.get("port", 8080))
    srv = ThreadingHTTPServer((host, port), KeyHandler)
    kindle_ip = cfg["kindle"].get("host", "root@KINDLE_IP").split("@")[-1]
    srv.allowed = set(srv_cfg.get("allow", [kindle_ip, "127.0.0.1"]))  # type: ignore[attr-defined]
    threading.Thread(target=minute_loop, args=(cfg,), daemon=True).start()
    threading.Thread(target=timer_watch, args=(cfg,), daemon=True).start()
    try:
        push(cfg, "full")
    except Exception as e:
        print(f"initial push: {e}", file=sys.stderr, flush=True)
    print(f"kindle-dash serving on {host}:{port}, allowed {sorted(srv.allowed)}", flush=True)  # type: ignore[attr-defined]
    srv.serve_forever()


# ======================================================================= main

def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        serve(load_config())
    elif cmd == "render":
        out = Path(rest[0] if rest else "dash.png")
        ui = ui_state()
        if len(rest) > 1:
            ui["screen"] = SCREENS.index(rest[1])
        if len(rest) > 2 and rest[2] == "menu":
            ui["menu"] = {"path": [], "sel": 2}
        if len(rest) > 2 and rest[2] == "zip":
            ui["edit"] = {"digits": "12345", "pos": 2}
        out.parent.mkdir(parents=True, exist_ok=True)
        render(load_config(), ui, "99").save(out, optimize=True)
        print(out)
    elif cmd == "push":
        push(load_config(), rest[0] if rest else "full")
    elif cmd == "timer":
        timers_cmd(rest)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
