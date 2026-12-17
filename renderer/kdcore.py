"""kindle-dash core: config, state files, fonts, timers, and every data source the screens use.

Everything here is plain functions over JSON files in $KDASH_HOME/state, guarded by LOCK where
a read-modify-write could race (key presses run in HTTP threads, watchers in their own threads).
"""
from __future__ import annotations

import io
import hashlib
import json
import math
import os
import re
import secrets
import socket
import threading
import time
import tomllib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

HOME = Path(os.environ.get("KDASH_HOME", Path(__file__).resolve().parent))
STATE = HOME / "state"
UA = {"User-Agent": "kindle-dash/0.3 (personal e-ink dashboard)"}
LOCK = threading.RLock()
PUSH_LOCK = threading.Lock()   # one SSH push at a time (minute tick vs. watchers)

FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), HOME / "fonts", Path(__file__).resolve().parent / "fonts"]
FONTS = {"regular": "DejaVuSans.ttf", "bold": "DejaVuSans-Bold.ttf", "mono": "DejaVuSansMono.ttf",
         "monob": "DejaVuSansMono-Bold.ttf", "serif": "DejaVuSerif.ttf", "serifb": "DejaVuSerif-Bold.ttf",
         "cond": "DejaVuSansCondensed-Bold.ttf", "light": "DejaVuSans-ExtraLight.ttf"}
FONT_FALLBACK = {"monob": "mono", "serif": "regular", "serifb": "bold", "cond": "bold", "light": "regular"}

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail",
}

PRESETS = [5, 10, 15, 25, 45, 60]            # default timer presets (minutes)
PRESET_CHOICES = [1, 2, 3, 5, 10, 15, 20, 25, 30, 40, 45, 60, 90, 120]
PRESET_MIN, PRESET_MAX = 6, 8                # the Timers grid has 9 slots: presets + Clear all
MAX_TIMERS = 4
STOCKS = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "BTC-USD"]   # default watchlist
STOCK_MAX = 8
STOCK_CHOICES = [("SPY", "S&P 500 ETF"), ("QQQ", "Nasdaq 100 ETF"), ("DIA", "Dow Jones ETF"), ("IWM", "Russell 2000 ETF"),
                 ("VTI", "Total US market ETF"), ("^GSPC", "S&P 500 index"), ("^IXIC", "Nasdaq Composite"),
                 ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("NVDA", "Nvidia"), ("GOOGL", "Alphabet"),
                 ("AMZN", "Amazon"), ("META", "Meta"), ("TSLA", "Tesla"), ("AVGO", "Broadcom"), ("AMD", "AMD"),
                 ("NFLX", "Netflix"), ("COST", "Costco"), ("JPM", "JPMorgan Chase"), ("V", "Visa"),
                 ("BRK-B", "Berkshire Hathaway"), ("DIS", "Disney"), ("BTC-USD", "Bitcoin"), ("ETH-USD", "Ether"),
                 ("GC=F", "Gold futures"), ("EURUSD=X", "Euro / dollar")]
DONE_KEEP_MIN = 5                            # a finished timer stays on screen this long
SLEEP_CHOICES = [0, 1, 2, 5, 10, 15, 30, 60]  # screen timeout in minutes; 0 = never
QUIET_CHOICES = ["", "21-6", "22-6", "22-7", "23-6", "23-7", "0-7"]   # quiet hours (start-end hour); "" = off
QUIET_IDLE = 2                                 # minutes awake after a button press during quiet hours
ARTICLE_SIZES = {"small": (19, 26), "medium": (22, 31), "large": (26, 36)}   # reading view: font px, line px
LOW_BATTERY = 15                               # percent: ntfy alert + footer warning (on battery)
THEMES = ["light", "dark", "auto"]
THEME_LABELS = {"light": "Light", "dark": "Dark", "auto": "Auto (dark after sunset)"}
ORIENTATIONS = ["portrait", "land_left", "land_right"]
ORIENT_LABELS = {"portrait": "Portrait", "land_left": "Landscape, 5-way on left",
                 "land_right": "Landscape, 5-way on right"}


# ======================================================================= config / state

def load_config() -> dict:
    path = HOME / "config.toml"
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    for k in ("kindle", "weather", "display", "server", "ntfy", "calendar", "homelab", "news",
              "habits", "tally", "worldclock", "pomodoro", "board", "spotify", "stocks", "todontist"):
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
    """Effective settings: config.toml defaults overridden by on-device changes (state/settings.json)."""
    w, d, n = cfg["weather"], cfg["display"], cfg["ntfy"]
    s = {
        "zip": w.get("zip", ""),
        "place": w.get("place", ""),
        "lat": w.get("latitude"),
        "lon": w.get("longitude"),
        "units": "C" if w.get("temperature_unit", "fahrenheit").startswith("c") else "F",
        "clock24": bool(d.get("clock_24h", False)),
        "full_refresh": int(d.get("full_refresh_minutes", 30)),
        "theme": d.get("theme", "light"),
        "orientation": d.get("orientation", "portrait"),
        "home_screen": d.get("home_screen", "home"),
        "ntfy": bool(n.get("enabled", bool(n.get("topic")))),
        "ntfy_topic": n.get("topic", ""),
        "board_topic": cfg["board"].get("topic", ""),
        "presets": list(d.get("timer_presets", PRESETS)),
        "stocks": [str(x).upper() for x in cfg["stocks"].get("symbols", STOCKS)],
        "sleep_battery": int(d.get("sleep_on_battery_minutes", 10)),
        "sleep_plugged": int(d.get("sleep_plugged_in_minutes", 0)),
        "quiet": str(d.get("quiet_hours", "")),          # "23-7" = asleep 11 PM to 7 AM; "" = off
        "article_size": d.get("article_text", "medium"),
    }
    s.update(read_json("settings.json", {}))
    s["ntfy_server"] = n.get("server", "https://ntfy.sh").rstrip("/")   # config.toml only
    # 6 to 8 presets, sorted: trim extras, top up from the defaults
    p = sorted({int(m) for m in s["presets"]})[:PRESET_MAX]
    for m in PRESETS:
        if len(p) >= PRESET_MIN:
            break
        if m not in p:
            p.append(m)
    s["presets"] = sorted(p)
    s["stocks"] = list(dict.fromkeys(str(x).upper() for x in s["stocks"]))[:STOCK_MAX]
    if s["quiet"] not in QUIET_CHOICES:
        s["quiet"] = ""
    if s["article_size"] not in ARTICLE_SIZES:
        s["article_size"] = "medium"
    if s["orientation"] not in ORIENTATIONS:
        s["orientation"] = "portrait"
    return s


def in_quiet(s: dict, now: datetime) -> bool:
    if not s.get("quiet"):
        return False
    a, b = (int(x) for x in s["quiet"].split("-"))
    return a <= now.hour < b if a < b else (now.hour >= a or now.hour < b)


def _hour12(h: int) -> str:
    return "midnight" if h == 0 else "noon" if h == 12 else f"{h % 12} {'AM' if h < 12 else 'PM'}"


def quiet_label(q: str, clock24: bool) -> str:
    if not q:
        return "off"
    a, b = (int(x) for x in q.split("-"))
    return f"{a:02d}:00 – {b:02d}:00" if clock24 else f"{_hour12(a)} – {_hour12(b)}"


def quiet_end(s: dict, clock24: bool) -> str:
    b = int(s["quiet"].split("-")[1])
    return f"{b:02d}:00" if clock24 else _hour12(b)


def battery_check(cfg: dict, pct, plugged: bool) -> None:
    """One ntfy alert when the battery falls to LOW_BATTERY on battery; re-armed by charging."""
    try:
        pct = int(pct)
    except (TypeError, ValueError):
        return
    st = read_json("battery_alert.json", {"warned": False})
    if plugged or pct > LOW_BATTERY + 5:
        if st["warned"]:
            write_json("battery_alert.json", {"warned": False})
    elif pct <= LOW_BATTERY and not st["warned"]:
        write_json("battery_alert.json", {"warned": True})
        threading.Thread(target=alert, args=(cfg, settings(cfg), "Kindle battery low",
                                             f"{pct}% left: plug in the Kindle dashboard", "battery"),
                         daemon=True).start()


def save_setting(**kv) -> None:
    cur = read_json("settings.json", {})
    cur.update(kv)
    write_json("settings.json", cur)


def ui_state() -> dict:
    ui = read_json("ui.json", {})
    ui.setdefault("mode", "dash")      # dash | kindle
    ui.setdefault("screen", "home")    # screen id
    ui.setdefault("menu", None)        # {"path": [...], "sel": int} or None
    ui.setdefault("browse", None)      # {"sel": int} while the screen browser is open
    ui.setdefault("edit", None)        # {"digits": "12345", "pos": 0} while editing the ZIP
    ui.setdefault("tsel", 0)           # timers screen: grid slot (int) or "t:<timer id>"
    ui.setdefault("asleep", False)     # screen timeout reached: sleep screen, no minute updates
    ui.setdefault("last_key", datetime.now().isoformat(timespec="seconds"))
    ui.setdefault("alert", None)       # timer-done modal: {"head", "lines", "at", "until"}
    return ui


def new_topic(prefix: str = "kdash-") -> str:
    return prefix + "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(10))


# ======================================================================= fonts / text

@lru_cache(maxsize=512)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for k in (kind, FONT_FALLBACK.get(kind, "regular")):
        for d in FONT_DIRS:
            p = d / FONTS[k]
            if p.exists():
                return ImageFont.truetype(str(p), size)
    raise FileNotFoundError(f"font {FONTS[kind]} not found in {FONT_DIRS}")


def fit(d: ImageDraw.ImageDraw, text: str, kind: str, max_w: float, size: int) -> ImageFont.FreeTypeFont:
    while size > 10 and d.textlength(text, font=font(kind, size)) > max_w:
        size -= 2 if size < 40 else 4
    return font(kind, size)


def wrap(d: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_w: float, max_lines: int = 99) -> list[str]:
    """Greedy word wrap; the last line gets an ellipsis if text is cut."""
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if d.textlength(t, font=f) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and d.textlength(last + "…", font=f) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


# ======================================================================= time helpers

def clock_text(dt: datetime, clock24: bool) -> tuple[str, str]:
    if clock24:
        return dt.strftime("%H:%M"), ""
    return f"{dt.hour % 12 or 12}:{dt.minute:02d}", "AM" if dt.hour < 12 else "PM"


def short_time(dt: datetime, clock24: bool) -> str:
    a, b = clock_text(dt, clock24)
    return f"{a} {b}".strip()


def hour_label(dt: datetime, clock24: bool) -> str:
    return dt.strftime("%H:%M") if clock24 else f"{dt.hour % 12 or 12}{'am' if dt.hour < 12 else 'pm'}"


def fmt_left(left: timedelta) -> str:
    secs = max(0, int(left.total_seconds()))
    h, rem = divmod(secs, 3600)
    m = rem // 60
    if h:
        return f"{h} h {m:02d} m"
    return f"{m} min" if m else "<1 min"


def moon_phase(d: date) -> tuple[str, float, float]:
    """Approximate moon phase: name, illuminated fraction, and age as a 0..1 fraction of the cycle."""
    synodic = 29.530588853
    age = ((datetime(d.year, d.month, d.day, 12) - datetime(2000, 1, 6, 18, 14)).total_seconds() / 86400) % synodic
    illum = (1 - math.cos(2 * math.pi * age / synodic)) / 2
    names = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
             "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]
    return names[int((age / synodic) * 8 + 0.5) % 8], illum, age / synodic


def sun_elevation(lat: float, lon: float, when: datetime) -> float:
    """Solar elevation in degrees (low-precision almanac formula, good to a fraction of a degree)."""
    utc = when.astimezone(timezone.utc)
    d = (utc - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    lam = math.radians((q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360)
    eps = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(eps) * math.sin(lam))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    ha = math.radians((gmst * 15 + lon) % 360) - ra
    la = math.radians(lat)
    return math.degrees(math.asin(math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)))


def is_dark(s: dict, wx: dict | None, now: datetime) -> bool:
    theme = s.get("theme", "light")
    if theme != "auto":
        return theme == "dark"
    try:
        daily = dict.__getitem__(wx, "daily")        # not wx[...]: theme checks don't count as showing weather
        rise = datetime.fromisoformat(daily["sunrise"][0])
        sset = datetime.fromisoformat(daily["sunset"][0])
        return now < rise or now >= sset
    except (TypeError, KeyError, IndexError, ValueError):
        return now.hour >= 21 or now.hour < 7


def sun_times(wx: dict | None, clock24: bool) -> tuple[datetime | None, datetime | None]:
    try:
        return datetime.fromisoformat(wx["daily"]["sunrise"][0]), datetime.fromisoformat(wx["daily"]["sunset"][0])
    except (TypeError, KeyError, IndexError, ValueError):
        return None, None


# ======================================================================= cached fetches

SEEN: dict | None = None   # while a frame is drawn: cache name -> (fetched at, ttl) of the data it used
STALE_LABELS = {"weather": "Weather", "air": "Air quality", "news": "Headlines", "agenda": "Calendar",
                "wiki": "On this day", "spotify": "Spotify", "stocks": "Stocks", "tasks": "Tasks"}


def _seen(name: str, t: float, ttl: float) -> None:
    if SEEN is not None:
        prev = SEEN.get(name)
        SEEN[name] = (min(t, prev[0]), max(ttl, prev[1])) if prev else (t, ttl)


def stale_sources(seen: dict | None, now: float | None = None) -> list[tuple[str, float]]:
    """(label, age in seconds) for each source whose data is well past its refresh time (fetches failing)."""
    now = now or time.time()
    out: dict[str, float] = {}
    for name, (t, ttl) in (seen or {}).items():
        kind = "stocks" if name.startswith("stock_") else name
        age = now - t
        if kind in STALE_LABELS and age > max(3 * ttl, 3600):
            out[STALE_LABELS[kind]] = max(age, out.get(STALE_LABELS[kind], 0))
    return sorted(out.items(), key=lambda kv: -kv[1])


def age_text(sec: float) -> str:
    if sec < 5400:
        return f"{round(sec / 60)} min"
    if sec < 2 * 86400:
        return f"{round(sec / 3600)} h"
    return f"{round(sec / 86400)} days"


def cached(name: str, key, ttl: float, fetch):
    """Return state/cache_<name>.json if fresh and for the same key, else fetch(); stale data beats none."""
    c = read_json(f"cache_{name}.json", {})
    if c.get("key") == key and time.time() - c.get("t", 0) < ttl:
        _seen(name, c.get("t", 0), ttl)
        return c["data"]
    try:
        data = fetch()
        write_json(f"cache_{name}.json", {"key": key, "t": time.time(), "data": data})
        _seen(name, time.time(), ttl)
        return data
    except Exception:
        if c.get("key") == key and "data" in c:
            _seen(name, c.get("t", 0), ttl)
            return c["data"]
        raise


def get_weather(s: dict) -> dict | None:
    if s.get("lat") is None or s.get("lon") is None:
        return None
    lat, lon = float(s["lat"]), float(s["lon"])
    unit = "celsius" if s["units"] == "C" else "fahrenheit"

    def fetch():
        r = requests.get("https://api.open-meteo.com/v1/forecast", headers=UA, timeout=10, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
            "temperature_unit": unit, "wind_speed_unit": "kmh" if unit == "celsius" else "mph",
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
            "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,uv_index_max",
            "minutely_15": "precipitation", "forecast_minutely_15": 12,
        })
        r.raise_for_status()
        return r.json()
    return cached("weather", [lat, lon, unit, 3], 600, fetch)


def safe(fn, *args):
    """(data, error) – a broken data source must never blank a screen."""
    try:
        return fn(*args), None
    except Exception as e:
        return None, str(e)[:70]


def get_air(s: dict) -> dict | None:
    if s.get("lat") is None:
        return None
    lat, lon = float(s["lat"]), float(s["lon"])

    def fetch():
        r = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality", headers=UA, timeout=10, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
            "current": "us_aqi,pm2_5,pm10,ozone,nitrogen_dioxide,uv_index,alder_pollen,birch_pollen,grass_pollen,ragweed_pollen",
            "hourly": "us_aqi,uv_index",
        })
        r.raise_for_status()
        return r.json()
    return cached("air", [lat, lon], 1800, fetch)


def get_wiki(now: datetime) -> dict:
    """Wikipedia's daily feed: today's featured article and 'on this day' events (free, no key)."""
    def fetch():
        r = requests.get(f"https://en.wikipedia.org/api/rest_v1/feed/featured/{now:%Y/%m/%d}", headers=UA, timeout=12)
        r.raise_for_status()
        j = r.json()
        tfa = j.get("tfa") or {}
        events = [{"year": e.get("year"), "text": e.get("text", "")} for e in j.get("onthisday", [])]
        return {"tfa": {"title": (tfa.get("titles") or {}).get("normalized", ""), "extract": tfa.get("extract", "")},
                "events": sorted(events, key=lambda e: -(e["year"] or 0))}
    return cached("wiki", now.strftime("%Y-%m-%d"), 6 * 3600, fetch)


DEFAULT_FEEDS = ["https://feeds.bbci.co.uk/news/world/rss.xml", "https://feeds.npr.org/1001/rss.xml"]


def get_news(cfg: dict) -> list[dict]:
    feeds = cfg["news"].get("feeds", DEFAULT_FEEDS)

    def fetch():
        out = []
        for url in feeds:
            try:
                r = requests.get(url, headers=UA, timeout=10)
                r.raise_for_status()
                root = ET.fromstring(r.content)
                src = (root.findtext("channel/title") or url.split("/")[2]).replace(" - News", "")
                src = cfg["news"].get("names", {}).get(url, src)
                for it in root.iter("item"):
                    when = None
                    pd = it.findtext("pubDate")
                    if pd:
                        try:
                            from email.utils import parsedate_to_datetime
                            when = parsedate_to_datetime(pd).astimezone().replace(tzinfo=None).isoformat()
                        except (TypeError, ValueError):
                            pass
                    img = None
                    for ch in it:
                        if ch.tag.endswith("}thumbnail") or (ch.tag.endswith("}content") and ch.attrib.get("url")):
                            img = ch.attrib.get("url")
                            break
                    enc = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
                    if not img and enc:
                        m = re.search(r'<img[^>]+src="([^"]+)"', enc)
                        img = m.group(1) if m else None
                    if img and "ichef.bbci.co.uk" in img:
                        img = img.replace("/240/", "/480/")          # BBC serves bigger copies at the same path
                    out.append({"title": (it.findtext("title") or "").strip(), "source": src, "when": when,
                                "summary": html_text(it.findtext("description") or ""),
                                "link": (it.findtext("link") or "").strip(), "image": img})
            except Exception:
                continue
        if not out:
            raise RuntimeError("no feeds reachable")
        out.sort(key=lambda x: x["when"] or "", reverse=True)
        return out[:60]
    return cached("news", [feeds, 2], 1200, fetch)


def html_text(s: str) -> str:
    """Plain text from an HTML snippet."""
    import html
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


class _Paras(HTMLParser):
    """Collects the text of <p> elements, skipping captions, asides, scripts and page furniture."""
    SKIP = {"script", "style", "noscript", "figure", "figcaption", "aside", "nav", "footer", "header", "form"}

    def __init__(self):
        super().__init__()
        self.skip = self.inp = 0
        self.cur: list[str] = []
        self.paras: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "p":
            self.inp, self.cur = 1, []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "p" and self.inp:
            self.inp = 0
            text = " ".join("".join(self.cur).split())
            if len(text) > 50 and text not in self.paras:
                self.paras.append(text)

    def handle_data(self, data):
        if self.inp and not self.skip:
            self.cur.append(data)


def get_article(url: str) -> list[str]:
    """The story's paragraphs (reader-mode style), cached for 6 h; [] if the page can't be read."""
    if not url:
        return []
    key = hashlib.sha1(url.encode()).hexdigest()[:12]

    def fetch():
        r = requests.get(url, headers=UA, timeout=12)
        r.raise_for_status()
        p = _Paras()
        p.feed(r.text)
        old = sorted(STATE.glob("cache_article_*.json"), key=lambda f: f.stat().st_mtime)
        for f in old[:-30]:
            f.unlink(missing_ok=True)
        # drop furniture, and short unpunctuated lines (links to related stories, headings)
        keep = [x for x in p.paras if not BOILERPLATE.search(x)
                and not (len(x) < 140 and not re.search(r"[.!?:][\"'”’)]*$", x))]
        return keep[:60]
    return cached(f"article_{key}", [url, 4], 6 * 3600, fetch)


# lines that are page furniture, not the story
BOILERPLATE = re.compile(r"does not offer or accept money|sponsor message|newsletter|sign up|subscribe|"
                         r"follow (us|bbc|npr)|all rights reserved|©|copyright|cookies|javascript|"
                         r"read more about our approach|this video can not be played|availability of transcripts|for more news from", re.I)


def web_image(url: str):
    """A picture from the web as grayscale, cached on disk (newest 30 kept)."""
    d = STATE / "img"
    d.mkdir(parents=True, exist_ok=True)
    f = d / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".img")
    if not f.exists():
        r = requests.get(url, headers=UA, timeout=10)
        r.raise_for_status()
        f.write_bytes(r.content)
        for o in sorted(d.glob("*.img"), key=lambda p: p.stat().st_mtime)[:-30]:
            o.unlink(missing_ok=True)
    return Image.open(io.BytesIO(f.read_bytes())).convert("L")


# ---- calendar (ICS)

def _ics_dt(v: str, p: dict) -> tuple[datetime, bool]:
    v = v.strip()
    if p.get("VALUE") == "DATE" or len(v) == 8:
        return datetime.strptime(v[:8], "%Y%m%d"), True
    dt = datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
    if v.endswith("Z"):
        return dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None), False
    if "TZID" in p:
        try:
            return dt.replace(tzinfo=ZoneInfo(p["TZID"].strip('"'))).astimezone().replace(tzinfo=None), False
        except Exception:
            pass
    return dt, False


DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def _occurrences(ev: dict, lo: datetime, hi: datetime) -> list[datetime]:
    start = ev["start"]
    rr = ev.get("rrule")
    if not rr:
        return [start]
    freq, interval = rr.get("FREQ", "DAILY"), int(rr.get("INTERVAL", 1))
    count = int(rr["COUNT"]) if "COUNT" in rr else None
    until = _ics_dt(rr["UNTIL"], {})[0] if "UNTIL" in rr else None
    byday = rr.get("BYDAY", "").split(",") if rr.get("BYDAY") else []
    out, n, k = [], 0, 0
    while k < 3000:
        if freq == "DAILY":
            cands = [start + timedelta(days=k * interval)]
        elif freq == "WEEKLY":
            wk = start - timedelta(days=start.weekday()) + timedelta(weeks=k * interval)
            days = [DAYS.index(b[-2:]) for b in byday if b[-2:] in DAYS] or [start.weekday()]
            cands = sorted(wk + timedelta(days=dd) for dd in days)
        elif freq == "MONTHLY":
            y, m = divmod(start.month - 1 + k * interval, 12)
            y, m = start.year + y, m + 1
            cands = []
            if byday and byday[0][:-2].lstrip("+-").isdigit():         # e.g. 2TU, -1FR
                nth, wd = int(byday[0][:-2]), DAYS.index(byday[0][-2:])
                first = datetime(y, m, 1, start.hour, start.minute)
                days_in = ((first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
                hits = [first.replace(day=dd) for dd in range(1, days_in + 1) if first.replace(day=dd).weekday() == wd]
                if hits and -len(hits) <= nth <= len(hits) and nth != 0:
                    cands = [hits[nth - 1 if nth > 0 else nth]]
            else:
                try:
                    cands = [start.replace(year=y, month=m)]
                except ValueError:
                    cands = []
        elif freq == "YEARLY":
            try:
                cands = [start.replace(year=start.year + k * interval)]
            except ValueError:
                cands = []
        else:
            return [start]
        stop = False
        for c in cands:
            if c < start:
                continue
            if (until and c > until) or (count is not None and n >= count) or c > hi:
                stop = True
                break
            n += 1
            if c not in ev["exdate"] and c >= lo - timedelta(days=2):
                out.append(c)
        if stop:
            break
        k += 1
    return out


def parse_ics(text: str, lo: datetime, hi: datetime) -> list[dict]:
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()
    events, cur = [], None
    for ln in lines:
        if ln.startswith("BEGIN:VEVENT"):
            cur = {"exdate": [], "summary": "(no title)", "location": ""}
        elif ln.startswith("END:VEVENT"):
            if cur and "start" in cur:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in ln:
            k, v = ln.split(":", 1)
            name, *params = k.split(";")
            p = dict(x.split("=", 1) for x in params if "=" in x)
            unesc = v.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\N", " ")
            if name == "DTSTART":
                cur["start"], cur["allday"] = _ics_dt(v, p)
            elif name == "DTEND":
                cur["end"] = _ics_dt(v, p)[0]
            elif name == "SUMMARY":
                cur["summary"] = unesc
            elif name == "LOCATION":
                cur["location"] = unesc
            elif name == "UID":
                cur["uid"] = v
            elif name == "STATUS":
                cur["status"] = v
            elif name == "RRULE":
                cur["rrule"] = dict(x.split("=", 1) for x in v.split(";") if "=" in x)
            elif name == "EXDATE":
                cur["exdate"] += [_ics_dt(x, p)[0] for x in v.split(",")]
            elif name == "RECURRENCE-ID":
                cur["recid"] = _ics_dt(v, p)[0]
    moved = {(e.get("uid"), e["recid"]) for e in events if "recid" in e}
    out = []
    for e in events:
        if e.get("status") == "CANCELLED":
            continue
        dur = (e.get("end") or e["start"] + timedelta(days=1 if e["allday"] else 0)) - e["start"]
        occ = [e["start"]] if "recid" in e else _occurrences(e, lo, hi)
        for o in occ:
            if "recid" not in e and (e.get("uid"), o) in moved:
                continue
            if o + dur >= lo and o < hi:
                out.append({"start": o.isoformat(), "end": (o + dur).isoformat(), "allday": e["allday"],
                            "title": e["summary"], "where": e["location"]})
    return sorted(out, key=lambda x: (x["start"], not x["allday"]))


def get_agenda(cfg: dict, now: datetime) -> list[dict] | None:
    urls = cfg["calendar"].get("ics", [])
    if isinstance(urls, str):
        urls = [urls]
    if not urls:
        return None
    lo = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hi = lo + timedelta(days=int(cfg["calendar"].get("days", 14)))

    def fetch():
        evs = []
        for u in urls:
            r = requests.get(u.replace("webcal://", "https://"), headers=UA, timeout=15)
            r.raise_for_status()
            evs += parse_ics(r.text, lo, hi)
        return sorted(evs, key=lambda x: x["start"])
    return cached("agenda", [urls, lo.isoformat()], 900, fetch)


# ---- tasks (Todontist, through its MCP gateway on the tailnet: http://todontist:8787/api/v1/...)

TASKS_TTL = 120   # seconds; completing a task on the Kindle refreshes at once


def todontist_ready(cfg: dict) -> bool:
    t = cfg["todontist"]
    return bool(t.get("url") and t.get("token"))


def _todontist(cfg: dict, method: str, path: str, **kw) -> requests.Response:
    t = cfg["todontist"]
    r = requests.request(method, t["url"].rstrip("/") + "/api/v1" + path, timeout=10, allow_redirects=False,
                         headers={**UA, "Authorization": f"Bearer {t['token']}", "Accept": "application/json"}, **kw)
    if r.status_code in (401, 403):
        raise RuntimeError("Todontist refused the API token")
    r.raise_for_status()
    return r


def _task_view(t: dict) -> dict:
    due = t.get("due") or {}
    return {"id": t["id"], "content": t.get("content") or "", "priority": t.get("priority", 4),
            "due": due.get("date"), "recurring": bool(due.get("isRecurring")),
            "project": t.get("projectName"), "labels": t.get("labels") or []}


def get_tasks(cfg: dict) -> list[dict] | None:
    """Open tasks matching [todontist] filter (default "today | overdue"), soonest first. None = not set up."""
    if not todontist_ready(cfg):
        return None
    flt = cfg["todontist"].get("filter", "today | overdue")
    limit = int(cfg["todontist"].get("limit", 50))

    def fetch():
        j = _todontist(cfg, "GET", "/tasks", params={"filter": flt, "limit": limit}).json()
        return [_task_view(t) for t in j.get("tasks", []) if not t.get("parentId")]
    return cached("tasks", [cfg["todontist"]["url"], flt, limit], TASKS_TTL, fetch)


def complete_task(cfg: dict, task: dict) -> str:
    """Close a task (a recurring one moves to its next date). Returns a toast."""
    try:
        _todontist(cfg, "POST", f"/tasks/{requests.utils.quote(task['id'], safe='')}/close")
    except Exception as e:
        return f"Couldn't complete: {str(e)[:40]}"
    with LOCK:                                    # drop it from the cache now; the next fetch confirms
        c = read_json("cache_tasks.json", {})
        if "data" in c:
            c["data"] = [t for t in c["data"] if t["id"] != task["id"]]
            c["t"] = 0                            # and fetch again on the next frame
            write_json("cache_tasks.json", c)
    return ("Next one scheduled: " if task.get("recurring") else "Done: ") + task["content"][:40]


def task_due(task: dict, now: datetime, clock24: bool = False) -> tuple[str, bool]:
    """("today 5:00 PM" / "yesterday" / "Dec 20", overdue?) for a task's due date."""
    d = task.get("due")
    if not d:
        return "", False
    try:
        dt = datetime.fromisoformat(d)
    except ValueError:
        return d, False
    timed = "T" in d
    day = dt.date()
    today = now.date()
    overdue = (dt < now.replace(tzinfo=None) if timed else day < today)
    if day == today:
        lab = "today"
    elif day == today - timedelta(days=1):
        lab = "yesterday"
    elif day == today + timedelta(days=1):
        lab = "tomorrow"
    else:
        lab = dt.strftime("%b ") + str(dt.day)
    if timed:
        lab += " " + short_time(dt, clock24)
    return lab, overdue


# ---- stocks (Yahoo Finance chart endpoint: no key; quotes may be delayed)

STOCK_RANGES = [("1d", "5m", "1 day"), ("5d", "30m", "5 days"), ("1mo", "1d", "1 month"),
                ("6mo", "1d", "6 months"), ("1y", "1d", "1 year"), ("5y", "1wk", "5 years")]
STOCK_TTL = {"1d": 300, "5d": 900}          # seconds a chart stays fresh (longer ranges: an hour)


def _stock_fetch(sym: str, rng: str, interval: str) -> dict:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", headers=UA, timeout=10,
                     params={"range": rng, "interval": interval, "includePrePost": "false"})
    if r.status_code == 404:
        raise LookupError(f"{sym}: no such ticker")
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result") or []
    if not res:
        raise LookupError(f"{sym}: no data")
    j = res[0]
    m = j["meta"]
    closes = ((j.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    pts = [(t, v) for t, v in zip(j.get("timestamp") or [], closes) if v is not None]
    price = m.get("regularMarketPrice") or (pts[-1][1] if pts else None)
    if price is None:
        raise LookupError(f"{sym}: no price")
    prev = m.get("chartPreviousClose") if rng != "1d" else (m.get("previousClose") or m.get("chartPreviousClose"))
    period = (m.get("currentTradingPeriod") or {}).get("regular") or {}
    return {"symbol": m.get("symbol", sym).upper(), "name": m.get("shortName") or m.get("longName") or sym,
            "price": price, "prev": prev, "currency": m.get("currency", "USD"),
            "type": m.get("instrumentType", ""), "exchange": m.get("fullExchangeName") or m.get("exchangeName", ""),
            "time": m.get("regularMarketTime"), "open_start": period.get("start"), "open_end": period.get("end"),
            "day_high": m.get("regularMarketDayHigh"), "day_low": m.get("regularMarketDayLow"),
            "high52": m.get("fiftyTwoWeekHigh"), "low52": m.get("fiftyTwoWeekLow"),
            "volume": m.get("regularMarketVolume"), "points": pts, "range": rng}


def get_stock(sym: str, rng: str = "1d") -> dict:
    interval = dict((r, i) for r, i, _ in STOCK_RANGES).get(rng, "5m")
    return cached(f"stock_{sym.replace('^', '_').replace('=', '_')}_{rng}", [sym, rng], STOCK_TTL.get(rng, 3600),
                  lambda: _stock_fetch(sym, rng, interval))


def get_stocks(syms: list[str]) -> list[dict]:
    """Day quotes for the watchlist, in order; a failed ticker comes back as {"symbol", "error"}."""
    def one(sym):
        try:
            return get_stock(sym, "1d")
        except Exception as e:
            return {"symbol": sym, "error": str(e)[:60]}
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(one, syms))


def market_open(q: dict) -> bool:
    if q.get("type") == "CRYPTOCURRENCY":
        return True
    t = time.time()
    return bool(q.get("open_start") and q.get("open_end") and q["open_start"] <= t < q["open_end"])


# ---- spotify (now playing)

SPOTIFY_API = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = ("user-read-currently-playing user-read-playback-state user-modify-playback-state "
                  "playlist-read-private")
SPOTIFY_REDIRECT = "http://127.0.0.1:8888/callback"   # register exactly this in the Spotify app's settings
SPOTIFY_LOCK = threading.Lock()                       # one token refresh at a time (kept off LOCK: it's network)


def spotify_ready(cfg: dict) -> bool:
    sp = cfg["spotify"]
    return bool(sp.get("client_id") and sp.get("client_secret") and read_json("spotify.json", {}).get("refresh_token"))


def spotify_token_request(cfg: dict, data: dict) -> dict:
    sp = cfg["spotify"]
    r = requests.post("https://accounts.spotify.com/api/token", headers=UA, timeout=10, data=data,
                      auth=(sp["client_id"], sp["client_secret"]))
    if r.status_code >= 400:
        raise RuntimeError(f"Spotify login failed: {r.text[:80]}")
    j = r.json()
    tok = read_json("spotify.json", {})
    tok.update(access_token=j["access_token"], expires=time.time() + int(j.get("expires_in", 3600)))
    if j.get("refresh_token"):
        tok["refresh_token"] = j["refresh_token"]
    if j.get("scope") is not None:
        tok["scope"] = j["scope"]
    write_json("spotify.json", tok)
    return tok


def _spotify_token(cfg: dict) -> str:
    with SPOTIFY_LOCK:
        tok = read_json("spotify.json", {})
        if tok.get("access_token") and tok.get("expires", 0) > time.time() + 60:
            return tok["access_token"]
        if not tok.get("refresh_token"):
            raise RuntimeError("not connected: run kdash spotify-auth")
        return spotify_token_request(cfg, {"grant_type": "refresh_token",
                                           "refresh_token": tok["refresh_token"]})["access_token"]


def _spotify_call(cfg: dict, method: str, path: str, **kw) -> requests.Response:
    r = requests.request(method, SPOTIFY_API + path, timeout=8, **kw,
                         headers={**UA, "Authorization": f"Bearer {_spotify_token(cfg)}"})
    if r.status_code == 401:                     # token revoked early: refresh once and retry
        tok = read_json("spotify.json", {})
        tok["expires"] = 0
        write_json("spotify.json", tok)
        r = requests.request(method, SPOTIFY_API + path, timeout=8, **kw,
                             headers={**UA, "Authorization": f"Bearer {_spotify_token(cfg)}"})
    return r


def _spotify_item(j: dict) -> dict | None:
    it = j.get("item")
    if not it:
        return {"id": "ad", "title": "Advertisement", "artists": "", "album": "", "art": None, "duration": 0,
                "kind": "ad"} if j.get("currently_playing_type") == "ad" else None
    if it.get("type") == "episode":
        show = it.get("show") or {}
        images, artists, album = it.get("images") or show.get("images") or [], show.get("publisher", ""), show.get("name", "")
    else:
        images = (it.get("album") or {}).get("images") or []
        artists = ", ".join(a["name"] for a in it.get("artists", []))
        album = (it.get("album") or {}).get("name", "")
    return {"id": it.get("id") or it.get("uri") or it.get("name"), "title": it.get("name", ""), "artists": artists,
            "album": album, "art": images[0]["url"] if images else None, "duration": int(it.get("duration_ms") or 0),
            "kind": it.get("type", "track")}


def get_spotify(cfg: dict) -> dict:
    """The player state: {"t", "playing", "track", "progress", "device", ...}; "track" is the last one played
    when nothing is active (Spotify answers 204 then). "t" is when it was fetched, to move the progress bar on."""
    if not spotify_ready(cfg):
        raise RuntimeError("not connected")

    def fetch():
        r = _spotify_call(cfg, "GET", "/me/player", params={"additional_types": "episode"})
        if r.status_code == 204 or not r.content:
            return {"t": time.time(), "active": False, "playing": False, "track": read_json("spotify_last.json", None)}
        r.raise_for_status()
        j = r.json()
        track = _spotify_item(j)
        if track and track["kind"] != "ad":
            write_json("spotify_last.json", track)
        dev = j.get("device") or {}
        return {"t": time.time(), "active": True, "playing": bool(j.get("is_playing")),
                "track": track or read_json("spotify_last.json", None), "progress": int(j.get("progress_ms") or 0),
                "device": dev.get("name", ""), "device_type": dev.get("type", ""), "volume": dev.get("volume_percent"),
                "shuffle": bool(j.get("shuffle_state")), "repeat": j.get("repeat_state", "off")}
    return cached("spotify", "player", max(5, int(cfg["spotify"].get("poll_seconds", 10))) - 1, fetch)


def spotify_control(cfg: dict, action: str) -> str:
    """play / pause / next / previous. Returns a toast. Needs Spotify Premium (403 otherwise)."""
    method, path = {"play": ("PUT", "/me/player/play"), "pause": ("PUT", "/me/player/pause"),
                    "next": ("POST", "/me/player/next"), "previous": ("POST", "/me/player/previous")}[action]
    try:
        r = _spotify_call(cfg, method, path)
    except Exception as e:
        return f"Spotify: {str(e)[:40]}"
    if r.status_code == 403:
        return "Playback control needs Spotify Premium"
    if r.status_code == 404:
        return "No active Spotify device"
    if r.status_code >= 400:
        return f"Spotify error {r.status_code}"
    c = read_json("cache_spotify.json", {})
    if action in ("play", "pause") and c.get("data"):   # show it at once; Spotify lags a moment
        d = c["data"]
        if d.get("playing") and action == "pause":
            d["progress"] = d.get("progress", 0) + int((time.time() - d["t"]) * 1000)
        d.update(playing=action == "play", t=time.time())
        c["t"] = time.time()
    else:                                              # next/previous: refetch after Spotify catches up
        time.sleep(0.6)
        c["t"] = 0
    write_json("cache_spotify.json", c)
    return {"play": "Playing", "pause": "Paused", "next": "Next track", "previous": "Previous track"}[action]


def spotify_playlists(cfg: dict) -> list[dict]:
    """Your playlists (followed and own), newest first as Spotify lists them; cached 10 minutes."""
    def fetch():
        out, url = [], "/me/playlists"
        params = {"limit": 50}
        while url and len(out) < 150:
            r = _spotify_call(cfg, "GET", url, params=params)
            if r.status_code == 403:
                raise PermissionError("Spotify hasn't allowed reading playlists yet")
            r.raise_for_status()
            j = r.json()
            for p in j.get("items") or []:
                if p and p.get("uri"):
                    out.append({"name": p.get("name") or "Untitled", "uri": p["uri"],
                                "owner": (p.get("owner") or {}).get("display_name") or "",
                                "tracks": ((p.get("tracks") or p.get("items") or {}).get("total"))})
            nxt = j.get("next")
            url, params = (nxt.replace(SPOTIFY_API, ""), None) if nxt else (None, None)
        return out
    return cached("spotify_playlists", "v1", 600, fetch)


def spotify_has_scope(scope: str) -> bool:
    granted = read_json("spotify.json", {}).get("scope")
    return granted is None or scope in granted.split()    # unknown (older token): assume yes


def spotify_play(cfg: dict, uri: str) -> str:
    """Start a playlist/album on the active device, or on the first device Spotify knows about."""
    try:
        r = _spotify_call(cfg, "PUT", "/me/player/play", json={"context_uri": uri})
        if r.status_code == 404:                       # nothing active: wake the first available device
            devs = _spotify_call(cfg, "GET", "/me/player/devices").json().get("devices") or []
            if not devs:
                return "No Spotify device: open Spotify somewhere first"
            r = _spotify_call(cfg, "PUT", "/me/player/play", params={"device_id": devs[0]["id"]},
                              json={"context_uri": uri})
    except Exception as e:
        return f"Spotify: {str(e)[:40]}"
    if r.status_code == 403:
        return "Playback control needs Spotify Premium"
    if r.status_code >= 400:
        return f"Spotify error {r.status_code}"
    time.sleep(0.6)
    c = read_json("cache_spotify.json", {})
    c["t"] = 0
    write_json("cache_spotify.json", c)
    return "Playing"


ART_SIZE = 640


def spotify_art(url: str):
    """Cover art as a grayscale image (cached on disk, one cover at a time)."""
    meta, path = read_json("spotify_art.json", {}), STATE / "spotify_art.png"
    if meta.get("url") != url or not path.exists():
        r = requests.get(url, headers=UA, timeout=10)
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content)).convert("L")
        img.thumbnail((ART_SIZE, ART_SIZE))
        STATE.mkdir(parents=True, exist_ok=True)
        img.save(path)
        write_json("spotify_art.json", {"url": url})
    return Image.open(path).convert("L")


# ---- homelab

def default_hosts(cfg: dict) -> list[dict]:
    """Without [homelab] hosts: the Kindle (from [kindle] host) and this renderer."""
    hosts = [{"name": "Renderer", "host": "127.0.0.1", "port": int(cfg["server"].get("port", 8080))}]
    kindle = cfg["kindle"].get("host", "").split("@")[-1]
    if kindle:
        hosts.insert(0, {"name": "Kindle", "host": kindle, "port": 22})
    return hosts


def _probe(h: dict) -> dict:
    t0 = time.perf_counter()
    try:
        socket.create_connection((h["host"], int(h.get("port", 22))), timeout=1.5).close()
        return {"up": True, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    except OSError:
        return {"up": False, "ms": None}


def get_homelab(cfg: dict) -> list[dict]:
    """TCP-connect each host (no root needed for ICMP); keep the last 60 results per host for uptime."""
    hosts = cfg["homelab"].get("hosts") or default_hosts(cfg)
    c = read_json("homelab.json", {})
    if time.time() - c.get("t", 0) >= 55:
        with ThreadPoolExecutor(max_workers=8) as ex:
            res = list(ex.map(_probe, hosts))
        hist = c.get("hist", {})
        for h, r in zip(hosts, res):
            hist[h["name"]] = (hist.get(h["name"], []) + [r["ms"] if r["up"] else -1])[-60:]
        c = {"t": time.time(), "hist": hist, "now": {h["name"]: r for h, r in zip(hosts, res)}}
        write_json("homelab.json", c)
    out = []
    for h in hosts:
        hist = c["hist"].get(h["name"], [])
        now = c["now"].get(h["name"], {"up": False, "ms": None})
        up_pct = 100 * sum(1 for x in hist if x >= 0) / len(hist) if hist else 0
        out.append({**h, **now, "hist": hist, "uptime": up_pct})
    return out


# ======================================================================= timers

def _norm_timer(t: dict) -> dict:
    t.setdefault("id", secrets.token_hex(3))
    if "secs" not in t:
        t["secs"] = int((datetime.fromisoformat(t["end"]) - datetime.fromisoformat(t.get("start", t["end"]))).total_seconds())
    return t


def active_timers(keep_done_minutes: int = DONE_KEEP_MIN) -> list[dict]:
    """Running timers, plus finished ones for a few minutes; soonest end first. Prunes the rest."""
    now = datetime.now()
    with LOCK:
        timers = [_norm_timer(t) for t in read_json("timers.json", [])]
        keep, out = [], []
        for t in timers:
            end = datetime.fromisoformat(t["end"])
            left = end - now
            if left.total_seconds() > -keep_done_minutes * 60:
                keep.append(t)
                total = max(1.0, t["secs"])
                out.append({"id": t["id"], "name": t["name"], "left": left, "done": left.total_seconds() <= 0,
                            "frac": min(1.0, max(0.0, 1 - left.total_seconds() / total)),
                            "end": end, "secs": t["secs"]})
        if keep != read_json("timers.json", []):
            write_json("timers.json", keep)
    return sorted(out, key=lambda x: x["end"])


def add_timer(name: str, dur: timedelta) -> bool:
    """Start a timer (names may repeat). False if MAX_TIMERS are already on the screen."""
    with LOCK:
        if len(active_timers()) >= MAX_TIMERS:
            return False
        now = datetime.now()
        timers = read_json("timers.json", [])
        timers.append({"id": secrets.token_hex(3), "name": name, "secs": int(dur.total_seconds()),
                       "start": now.isoformat(timespec="seconds"), "end": (now + dur).isoformat(timespec="seconds")})
        write_json("timers.json", timers)
        return True


def remove_timer(tid: str) -> None:
    with LOCK:
        write_json("timers.json", [t for t in read_json("timers.json", []) if t.get("id") != tid])


def restart_timer(tid: str) -> None:
    with LOCK:
        timers = [_norm_timer(t) for t in read_json("timers.json", [])]
        now = datetime.now()
        for t in timers:
            if t["id"] == tid:
                t.update(start=now.isoformat(timespec="seconds"),
                         end=(now + timedelta(seconds=t["secs"])).isoformat(timespec="seconds"), notified=False)
        write_json("timers.json", timers)


def clear_timers(name: str = "") -> None:
    with LOCK:
        write_json("timers.json", [t for t in read_json("timers.json", []) if name and t["name"] != name])


DUR_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_duration(text: str) -> timedelta:
    if text.isdigit():
        return timedelta(minutes=int(text))
    m = DUR_RE.match(text.lower())
    if not m or not any(m.groups()):
        raise SystemExit(f"bad duration {text!r}: use e.g. 25m, 1h30m, 90s, or plain minutes")
    h, mi, s = (int(g or 0) for g in m.groups())
    return timedelta(hours=h, minutes=mi, seconds=s)


# ======================================================================= ntfy

def ntfy_send(cfg: dict, s: dict, title: str, message: str, tags: str = "alarm_clock") -> None:
    if not s.get("ntfy_topic"):
        raise RuntimeError("no ntfy topic set")
    headers = {**UA, "Title": title, "Tags": tags, "Priority": str(cfg["ntfy"].get("priority", 4))}
    if cfg["ntfy"].get("token"):
        headers["Authorization"] = f"Bearer {cfg['ntfy']['token']}"
    r = requests.post(f"{s['ntfy_server']}/{s['ntfy_topic']}", data=message.encode(), headers=headers, timeout=8)
    r.raise_for_status()


def alert(cfg: dict, s: dict, title: str, message: str, tags: str = "alarm_clock") -> None:
    if s["ntfy"] and s["ntfy_topic"]:
        try:
            ntfy_send(cfg, s, title, message, tags)
        except Exception as e:
            print(f"{datetime.now():%H:%M:%S} ntfy: {e}", flush=True)


# ======================================================================= pomodoro

FOCUS_CHOICES = [15, 20, 25, 30, 45, 50, 60]


def pomo_state(cfg: dict) -> dict:
    st = read_json("pomodoro.json", {})
    st.setdefault("phase", "idle")          # idle | focus | break
    st.setdefault("end", None)              # running phase end
    st.setdefault("paused_left", None)      # seconds left while paused
    st.setdefault("done", {})               # {date: focus sessions finished}
    st.setdefault("focus_min", int(cfg["pomodoro"].get("focus_minutes", 25)))
    st.setdefault("break_min", 0)
    return st


def pomo_tick(cfg: dict, now: datetime) -> str | None:
    """Advance the phase when it ends. Returns an alert message, or None."""
    with LOCK:
        st = pomo_state(cfg)
        if st["phase"] == "idle" or not st["end"] or datetime.fromisoformat(st["end"]) > now:
            return None
        p = cfg["pomodoro"]
        if st["phase"] == "focus":
            today = now.strftime("%Y-%m-%d")
            st["done"][today] = st["done"].get(today, 0) + 1
            n = st["done"][today]
            long_every = int(p.get("long_break_every", 4))
            mins = int(p.get("long_break_minutes", 15)) if n % long_every == 0 else int(p.get("break_minutes", 5))
            st.update(phase="break", end=(now + timedelta(minutes=mins)).isoformat(timespec="seconds"), break_min=mins)
            msg = f"Focus session {n} done. Take a {mins} min break."
        else:
            st.update(phase="idle", end=None)
            msg = "Break over. Press the 5-way to start the next focus session."
        st["done"] = dict(sorted(st["done"].items())[-30:])
        write_json("pomodoro.json", st)
        return msg


# ======================================================================= habits / tally / world clocks

DEFAULT_HABITS = ["Drink water", "Move 30 min", "Read 20 min", "Stretch", "Meditate", "Lights out by 11"]
DEFAULT_TALLY = ["Water", "Coffee", "Push-ups", "Snacks"]
DEFAULT_ZONES = [
    ["New York", "America/New_York"], ["Los Angeles", "America/Los_Angeles"],
    ["London", "Europe/London"], ["Berlin", "Europe/Berlin"],
    ["Tokyo", "Asia/Tokyo"], ["Sydney", "Australia/Sydney"],
]


def habit_items(cfg: dict) -> list[str]:
    return list(cfg["habits"].get("items", DEFAULT_HABITS))[:8]


def tally_items(cfg: dict) -> list[str]:
    return list(cfg["tally"].get("items", DEFAULT_TALLY))[:4]


def zones(cfg: dict) -> list[tuple[str, ZoneInfo]]:
    out = []
    for name, tz in cfg["worldclock"].get("zones", DEFAULT_ZONES)[:6]:
        try:
            out.append((name, ZoneInfo(tz)))
        except Exception:
            continue
    return out


# ======================================================================= message board (ntfy)

def board_topic(s: dict) -> str:
    if not s.get("board_topic"):
        s["board_topic"] = new_topic("kdash-board-")
        save_setting(board_topic=s["board_topic"])
    return s["board_topic"]


def board_poll(cfg: dict, s: dict) -> int:
    """Fetch new messages posted to the board topic. Returns how many arrived."""
    topic = board_topic(s)
    with LOCK:
        b = read_json("board.json", {"msgs": [], "since": None})
    r = requests.get(f"{s['ntfy_server']}/{topic}/json", params={"poll": "1", "since": b["since"] or "24h"},
                     headers=UA, timeout=10)
    r.raise_for_status()
    new = []
    for line in r.text.splitlines():
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if m.get("event") == "message":
            new.append({"id": m["id"], "time": m.get("time", 0), "title": m.get("title", ""),
                        "text": m.get("message", "")})
    if not new:
        return 0
    with LOCK:
        b = read_json("board.json", {"msgs": [], "since": None})
        seen = {x["id"] for x in b["msgs"]}
        fresh = [m for m in new if m["id"] not in seen]
        b["msgs"] = (b["msgs"] + fresh)[-20:]
        b["since"] = new[-1]["id"]
        write_json("board.json", b)
    return len(fresh)


def zip_lookup(zipcode: str) -> dict:
    r = requests.get(f"https://api.zippopotam.us/us/{zipcode}", headers=UA, timeout=10)
    if r.status_code == 404:
        raise ValueError(f"ZIP {zipcode} not found")
    r.raise_for_status()
    p = r.json()["places"][0]
    return {"zip": zipcode, "lat": float(p["latitude"]), "lon": float(p["longitude"]),
            "place": f"{p['place name']}, {p['state abbreviation']}"}
