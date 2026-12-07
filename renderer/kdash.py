#!/usr/bin/env python3
"""kindle-dash: render a 600x800 dashboard and push it to a jailbroken Kindle 4.

Commands:
  kdash.py render OUT.png        render once to a file (no Kindle needed)
  kdash.py update                render, push to the Kindle, draw it
  kdash.py timer add NAME DUR    start a timer, e.g. `timer add Laundry 45m`, `timer add Tea 4m30s`
  kdash.py timer list
  kdash.py timer clear [NAME]    remove one timer, or all of them

Config: $KDASH_HOME/config.toml (default: the directory this file lives in).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

W, H = 600, 800
HOME = Path(__import__("os").environ.get("KDASH_HOME", Path(__file__).resolve().parent))
STATE = HOME / "state"
UA = {"User-Agent": "kindle-dash/0.1"}

FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), HOME / "fonts", Path(__file__).resolve().parent / "fonts"]
FONTS = {"regular": "DejaVuSans.ttf", "bold": "DejaVuSans-Bold.ttf", "light": "DejaVuSans-ExtraLight.ttf"}

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail",
}


# ---------------------------------------------------------------- config / state

def load_config() -> dict:
    path = HOME / "config.toml"
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    cfg.setdefault("kindle", {})
    cfg.setdefault("weather", {})
    cfg.setdefault("display", {})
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


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for d in FONT_DIRS:
        p = d / FONTS[kind]
        if p.exists():
            return ImageFont.truetype(str(p), size)
    if kind == "light":
        return font("regular", size)
    raise FileNotFoundError(f"font {FONTS[kind]} not found in {FONT_DIRS}")


# ---------------------------------------------------------------- weather

def locate(wcfg: dict) -> tuple[float, float, str] | None:
    if "latitude" in wcfg and "longitude" in wcfg:
        return float(wcfg["latitude"]), float(wcfg["longitude"]), wcfg.get("place", "")
    place = wcfg.get("place")
    if not place:
        return None
    cached = read_json("geocode.json", {})
    if cached.get("query") == place:
        return cached["lat"], cached["lon"], cached["label"]
    r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                     params={"name": place.split(",")[0].strip(), "count": 10, "language": "en"},
                     headers=UA, timeout=10)
    r.raise_for_status()
    results = r.json().get("results") or []
    # prefer a result whose admin/country matches anything after the comma ("Boston, MA")
    hint = place.split(",", 1)[1].strip().lower() if "," in place else ""
    pick = next((x for x in results if hint and hint in " ".join(
        str(x.get(k, "")).lower() for k in ("admin1", "country", "country_code"))), results[0] if results else None)
    if not pick:
        return None
    label = pick["name"]
    write_json("geocode.json", {"query": place, "lat": pick["latitude"], "lon": pick["longitude"], "label": label})
    return pick["latitude"], pick["longitude"], label


def get_weather(wcfg: dict) -> dict | None:
    loc = locate(wcfg)
    if not loc:
        return None
    lat, lon, label = loc
    cache = read_json("weather.json", {})
    max_age = int(wcfg.get("refresh_minutes", 10)) * 60
    now = datetime.now().timestamp()
    if cache.get("lat") == lat and cache.get("lon") == lon and now - cache.get("fetched", 0) < max_age:
        return cache
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", headers=UA, timeout=10, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
            "temperature_unit": wcfg.get("temperature_unit", "fahrenheit"),
            "wind_speed_unit": wcfg.get("wind_speed_unit", "mph"),
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        })
        r.raise_for_status()
        data = r.json()
        data.update(lat=lat, lon=lon, label=label, fetched=now)
        write_json("weather.json", data)
        return data
    except requests.RequestException:
        if cache:
            cache["stale"] = True
            return cache
        raise


# ---------------------------------------------------------------- timers

DUR_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_duration(text: str) -> timedelta:
    if text.isdigit():
        return timedelta(minutes=int(text))
    m = DUR_RE.match(text.lower())
    if not m or not any(m.groups()):
        raise SystemExit(f"bad duration {text!r}: use e.g. 25m, 1h30m, 90s, or plain minutes")
    h, mi, s = (int(g or 0) for g in m.groups())
    return timedelta(hours=h, minutes=mi, seconds=s)


def timers_cmd(args: list[str]) -> None:
    timers = read_json("timers.json", [])
    if not args or args[0] == "list":
        now = datetime.now()
        for t in timers:
            left = datetime.fromisoformat(t["end"]) - now
            print(f"{t['name']:<20} {'done' if left.total_seconds() <= 0 else fmt_left(left)}")
        if not timers:
            print("no timers")
        return
    if args[0] == "add" and len(args) >= 3:
        name, dur = " ".join(args[1:-1]), parse_duration(args[-1])
        timers = [t for t in timers if t["name"] != name]
        timers.append({"name": name, "end": (datetime.now() + dur).isoformat(timespec="seconds")})
        write_json("timers.json", timers)
        print(f"{name}: {fmt_left(dur)}")
        return
    if args[0] == "clear":
        name = " ".join(args[1:])
        write_json("timers.json", [t for t in timers if name and t["name"] != name])
        return
    raise SystemExit(__doc__)


def fmt_left(left: timedelta) -> str:
    secs = max(0, int(left.total_seconds()))
    h, rem = divmod(secs, 3600)
    m = rem // 60
    if h:
        return f"{h} h {m:02d} m"
    return f"{m} min" if m else "<1 min"


def active_timers(keep_done_minutes: int = 10) -> list[tuple[str, timedelta]]:
    now = datetime.now()
    timers, out = read_json("timers.json", []), []
    keep = []
    for t in timers:
        left = datetime.fromisoformat(t["end"]) - now
        if left.total_seconds() > -keep_done_minutes * 60:
            keep.append(t)
            out.append((t["name"], left))
    if len(keep) != len(timers):
        write_json("timers.json", keep)
    return sorted(out, key=lambda x: x[1])


# ---------------------------------------------------------------- drawing

def center(d: ImageDraw.ImageDraw, y: int, text: str, f, fill=0) -> None:
    d.text((W // 2, y), text, font=f, fill=fill, anchor="ms")


def hour_label(dt: datetime, clock24: bool) -> str:
    return dt.strftime("%H:%M") if clock24 else dt.strftime("%-I%p").lower() if sys.platform != "win32" \
        else dt.strftime("%#I%p").lower()


def render(cfg: dict, battery: str | None = None) -> Image.Image:
    dcfg = cfg["display"]
    clock24 = bool(dcfg.get("clock_24h", False))
    now = datetime.now()
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    M = 36  # side margin

    # --- date + clock
    center(d, 62, now.strftime("%A, %B ") + str(now.day), font("regular", 34))
    if clock24:
        center(d, 235, now.strftime("%H:%M"), font("bold", 168))
    else:
        hhmm = f"{now.hour % 12 or 12}:{now.minute:02d}"
        big, small = font("bold", 168), font("regular", 40)
        wb, ws = d.textlength(hhmm, font=big), d.textlength(now.strftime("%p"), font=small)
        x = (W - wb - ws - 10) / 2
        d.text((x, 235), hhmm, font=big, fill=0, anchor="ls")
        d.text((x + wb + 10, 235), now.strftime("%p"), font=small, fill=0, anchor="ls")
    d.line([M, 280, W - M, 280], fill=0, width=2)

    # --- weather
    y = 300
    try:
        wx = get_weather(cfg["weather"])
        err = None
    except Exception as e:  # network/API trouble shouldn't blank the clock
        wx, err = None, str(e)[:60]
    if wx:
        cur, daily = wx["current"], wx["daily"]
        unit = "°"
        d.text((M, y + 118), f"{round(cur['temperature_2m'])}{unit}", font=font("bold", 120), fill=0, anchor="ls")
        x2 = 300
        d.text((x2, y + 38), WMO.get(cur["weather_code"], f"Code {cur['weather_code']}"), font=font("bold", 32), fill=0, anchor="ls")
        d.text((x2, y + 76), f"Feels {round(cur['apparent_temperature'])}°  ·  {round(cur['wind_speed_10m'])} mph",
               font=font("regular", 22), fill=0, anchor="ls")
        hi, lo, pop = daily["temperature_2m_max"][0], daily["temperature_2m_min"][0], daily["precipitation_probability_max"][0]
        d.text((x2, y + 110), f"H {round(hi)}°  L {round(lo)}°  ·  {pop or 0}% rain",
               font=font("regular", 22), fill=0, anchor="ls")
        place = wx.get("label", "") + ("  (stale)" if wx.get("stale") else "")
        d.text((x2, y + 140), place, font=font("regular", 18), fill=90, anchor="ls")

        # hourly strip: next 6 slots, every 2 hours
        times = [datetime.fromisoformat(t) for t in wx["hourly"]["time"]]
        start = next(i for i, t in enumerate(times) if t >= now.replace(minute=0, second=0, microsecond=0)) + 1
        slots = [i for i in range(start, len(times), 2)][:6]
        col = (W - 2 * M) / max(1, len(slots))
        top = y + 175
        for n, i in enumerate(slots):
            cx = M + col * n + col / 2
            d.text((cx, top), hour_label(times[i], clock24), font=font("regular", 20), fill=0, anchor="mt")
            d.text((cx, top + 30), f"{round(wx['hourly']['temperature_2m'][i])}°", font=font("bold", 30), fill=0, anchor="mt")
            p = wx["hourly"]["precipitation_probability"][i]
            d.text((cx, top + 70), f"{p}%" if p else "–", font=font("regular", 18), fill=70, anchor="mt")
        y = top + 105
    else:
        msg = f"Weather unavailable: {err}" if err else "Weather: set [weather] place in config.toml"
        d.text((M, y + 30), msg, font=font("regular", 20), fill=60, anchor="ls")
        y += 60
    d.line([M, y, W - M, y], fill=0, width=2)

    # --- timers
    y += 44
    timers = active_timers()
    if timers:
        for name, left in timers[:4]:
            done = left.total_seconds() <= 0
            d.text((M, y), name, font=font("bold" if done else "regular", 30), fill=0, anchor="ls")
            d.text((W - M, y), "DONE" if done else fmt_left(left), font=font("bold", 30), fill=0, anchor="rs")
            y += 48
    else:
        d.text((M, y), "No timers", font=font("regular", 24), fill=130, anchor="ls")

    # --- footer
    foot = f"Updated {now.strftime('%H:%M') if clock24 else now.strftime('%I:%M %p').lstrip('0')}"
    if battery:
        foot += f"  ·  Kindle {battery}%"
    d.text((W - M, H - 18), foot, font=font("regular", 16), fill=110, anchor="rs")
    return img


# ---------------------------------------------------------------- push

def update(cfg: dict) -> None:
    kcfg = cfg["kindle"]
    host = kcfg.get("host", "root@KINDLE_IP")
    key = kcfg.get("key", str(HOME / ".ssh" / "kindle"))
    battery = read_json("kindle.json", {}).get("battery")
    img = render(cfg, battery)
    STATE.mkdir(parents=True, exist_ok=True)
    out = STATE / "dash.png"
    img.save(out, optimize=True)

    full_every = int(cfg["display"].get("full_refresh_minutes", 30))
    now = datetime.now()
    mode = "full" if full_every and (now.hour * 60 + now.minute) % full_every == 0 else "partial"
    cmd = ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
           "-o", "ServerAliveInterval=5", host,
           f"cat > /var/tmp/kdash.png && sh /mnt/us/kdash/show.sh {mode}"]
    with out.open("rb") as f:
        res = subprocess.run(cmd, stdin=f, capture_output=True, text=True, timeout=40)
    if res.returncode != 0:
        raise SystemExit(f"push failed ({res.returncode}): {res.stderr.strip()[-300:]}")
    lines = [l for l in res.stdout.splitlines() if l.strip().isdigit()]
    if lines:
        write_json("kindle.json", {"battery": lines[-1], "seen": now.isoformat(timespec="seconds")})


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "render":
        out = Path(rest[0] if rest else "dash.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        render(load_config(), "99").save(out, optimize=True)
        print(out)
    elif cmd == "update":
        update(load_config())
    elif cmd == "timer":
        timers_cmd(rest)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
