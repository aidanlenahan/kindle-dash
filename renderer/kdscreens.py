"""kindle-dash screens. Every screen draws for portrait (600x800) and landscape (800x600).

A screen is a function taking a Ctx; it reads c.W / c.H (and c.land) instead of fixed sizes.
Interactive screens also have a key handler: keys_x(key, ui, s, cfg) -> consumed (bool).
Content stays above c.H - 50; the footer (page dots, toast, time, battery) lives below that.
"""
from __future__ import annotations

import math
import time
from calendar import Calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from PIL import Image, ImageDraw, ImageOps

from kdcore import (DONE_KEEP_MIN, FOCUS_CHOICES, MAX_TIMERS, STOCK_RANGES, WMO, LOCK, active_timers, add_timer,
                    board_topic, clear_timers, get_stock, get_stocks, market_open, clock_text, fit, fmt_left, font, get_agenda, get_air, get_article, get_homelab, get_news,
                    get_spotify, get_wiki, habit_items, hour_label, is_dark, moon_phase, pomo_state, read_json,
                    remove_timer, restart_timer, safe, short_time, spotify_art, spotify_control, spotify_ready,
                    sun_elevation, sun_times, tally_items, web_image, wrap, write_json, zones,
                    ARTICLE_SIZES, QUIET_IDLE, quiet_end, spotify_has_scope, spotify_play, spotify_playlists,
                    complete_task, get_tasks, task_due, todontist_ready)

M = 36  # side margin


@dataclass
class Ctx:
    d: ImageDraw.ImageDraw
    W: int
    H: int
    now: datetime
    s: dict
    wx: dict | None
    err: str | None
    ui: dict
    cfg: dict
    battery: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def land(self) -> bool:
        return self.W > self.H


def tx(c: Ctx, xy, text: str, kind: str = "regular", size: int = 20, fill: int = 0, anchor: str = "ls", maxw=None):
    f = fit(c.d, text, kind, maxw, size) if maxw else font(kind, size)
    c.d.text(xy, text, font=f, fill=fill, anchor=anchor)
    return f


def battery_icon(c: Ctx, x1: int, y1: int, pct, charging: bool, fill: int = 0) -> int:
    """Battery glyph whose bottom-right is (x1, y1), with a bolt when charging. Returns its left x."""
    w, h, nub = 24, 12, 3
    x0, y0 = x1 - nub - w, y1 - h
    d = c.d
    d.rectangle([x0, y0, x0 + w, y1], outline=fill, width=2)
    d.rectangle([x0 + w + 1, y0 + 3, x1, y1 - 3], fill=fill)
    try:
        lvl = max(0, min(100, int(pct)))
    except (TypeError, ValueError):
        lvl = 0
    inner = int((w - 5) * lvl / 100)
    if inner > 0:
        d.rectangle([x0 + 3, y0 + 3, x0 + 3 + inner, y1 - 3], fill=150 if charging else fill)
    if charging:                                   # lightning bolt over the level bar
        cx, cy = x0 + w // 2 + 1, y0 + h // 2
        bolt = [(cx + 2, cy - 8), (cx - 5, cy + 1), (cx - 1, cy + 1), (cx - 3, cy + 8), (cx + 5, cy - 1), (cx + 1, cy - 1)]
        d.polygon(bolt, fill=255 if fill == 0 else 0, outline=fill)
    return x0


def wifi_icon(c: Ctx, x1: int, y1: int, quality, fill: int = 0) -> int:
    """Four signal bars whose bottom-right is (x1, y1); quality is the Kindle's link quality (0-100)."""
    try:
        q = int(quality)
    except (TypeError, ValueError):
        q = 0
    n = 4 if q >= 65 else 3 if q >= 45 else 2 if q >= 25 else 1 if q > 0 else 0
    bw, gap = 3, 2
    x0 = x1 - 4 * bw - 3 * gap
    for i in range(4):
        bx, h = x0 + i * (bw + gap), 3 + i * 3
        if i < n:
            c.d.rectangle([bx, y1 - h, bx + bw - 1, y1], fill=fill)
        else:
            c.d.rectangle([bx, y1 - h, bx + bw - 1, y1], outline=fill if n else 0)
    if not n:                                      # no link: a cross over the bars
        c.d.line([x0, y1 - 11, x1, y1], fill=0, width=2)
    return x0


def title(c: Ctx, text: str, right: str = "") -> None:
    if right:
        tx(c, (c.W - M, 50), right, "regular", 18, 90, "rs")
    rw = c.d.textlength(right, font=font("regular", 18)) + 20 if right else 0
    tx(c, (M, 52), text, "bold", 34, maxw=c.W - 2 * M - rw)


def deg(v) -> str:
    return f"{round(v)}°" if v is not None else "–"


def wind_unit(s: dict) -> str:
    return "km/h" if s["units"] == "C" else "mph"


# ======================================================================= weather icons

def wx_kind(code: int) -> str:
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if 51 <= code <= 57:
        return "drizzle"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "thunder"
    return "rain"


def _sun(d, cx, cy, r, fill=0):
    d.ellipse([cx - r * 0.5, cy - r * 0.5, cx + r * 0.5, cy + r * 0.5], fill=fill)
    wdt = max(2, int(r / 7))
    for k in range(8):
        a = k * math.pi / 4
        d.line([cx + math.cos(a) * r * 0.68, cy + math.sin(a) * r * 0.68,
                cx + math.cos(a) * r * 0.98, cy + math.sin(a) * r * 0.98], fill=fill, width=wdt)


def _moon(d, cx, cy, r, fill=0, bg=255):
    d.ellipse([cx - r * 0.7, cy - r * 0.7, cx + r * 0.7, cy + r * 0.7], fill=fill)
    d.ellipse([cx - r * 0.25, cy - r * 0.95, cx + r * 0.95, cy + r * 0.25], fill=bg)


def _cloud(d, cx, cy, w, fill=0, bg=255, stroke=0):
    def shape(o, col):
        d.rounded_rectangle([cx - w / 2 + o, cy - w * 0.02 + o, cx + w / 2 - o, cy + w * 0.28 - o],
                            radius=max(1, w * 0.15 - o), fill=col)
        d.ellipse([cx - w * 0.38 + o, cy - w * 0.2 + o, cx + w * 0.02 - o, cy + w * 0.2 - o], fill=col)
        d.ellipse([cx - w * 0.17 + o, cy - w * 0.35 + o, cx + w * 0.37 - o, cy + w * 0.19 - o], fill=col)
    shape(0, fill)
    if stroke:
        shape(stroke, bg)


def wx_icon(d, code: int, cx: float, cy: float, size: float, day: bool = True, fill: int = 0, bg: int = 255) -> None:
    """Weather icon drawn from primitives, centred on (cx, cy), about `size` px across."""
    k, r = wx_kind(code), size / 2
    st = max(2, size * 0.06)
    if k == "clear":
        (_sun if day else _moon)(d, cx, cy, r * 0.95, fill) if day else _moon(d, cx, cy, r * 0.95, fill, bg)
        return
    if k == "partly":
        if day:
            _sun(d, cx - r * 0.28, cy - r * 0.28, r * 0.62, fill)
        else:
            _moon(d, cx - r * 0.28, cy - r * 0.3, r * 0.62, fill, bg)
        _cloud(d, cx + r * 0.12, cy + r * 0.12, size * 0.78, fill, bg, st)
        return
    if k == "cloud":
        _cloud(d, cx, cy, size * 0.95, fill, bg, st)
        return
    if k == "fog":
        _cloud(d, cx, cy - r * 0.3, size * 0.8, fill, bg, st)
        for i in range(3):
            y = cy + r * (0.25 + i * 0.22)
            d.line([cx - r * (0.8 - i * 0.1), y, cx + r * (0.8 - i * 0.2), y], fill=fill, width=int(st))
        return
    _cloud(d, cx, cy - r * 0.28, size * 0.9, fill, bg, st)
    base = cy + r * 0.25
    for i in range(4):
        x = cx - r * 0.5 + i * r * 0.34
        if k == "rain":
            d.line([x, base + r * 0.1, x - r * 0.14, base + r * 0.55], fill=fill, width=int(st))
        elif k == "drizzle":
            for j in range(2):
                yy = base + r * (0.18 + j * 0.3)
                d.ellipse([x - st, yy - st, x + st, yy + st], fill=fill)
        elif k == "snow":
            yy, a = base + r * 0.35, r * 0.12
            for ang in (0, 60, 120):
                t = math.radians(ang)
                d.line([x - a * math.cos(t), yy - a * math.sin(t), x + a * math.cos(t), yy + a * math.sin(t)],
                       fill=fill, width=max(2, int(st * 0.6)))
    if k == "thunder":
        d.polygon([(cx + r * 0.05, base), (cx - r * 0.25, base + r * 0.4), (cx - r * 0.02, base + r * 0.4),
                   (cx - r * 0.18, base + r * 0.75), (cx + r * 0.28, base + r * 0.28), (cx + r * 0.04, base + r * 0.28)],
                  fill=fill)


def is_day_now(c: Ctx) -> bool:
    try:
        return bool(c.wx["current"]["is_day"])
    except (TypeError, KeyError):
        return 7 <= c.now.hour < 19


def no_weather(c: Ctx, x, y, maxw) -> None:
    msg = f"Weather unavailable: {c.err}" if c.err else "Weather: set a ZIP code in Menu → Settings"
    tx(c, (x, y), msg, "regular", 22, 60, maxw=maxw)


def hour_index(c: Ctx) -> int:
    times = c.wx["hourly"]["time"]
    key = c.now.strftime("%Y-%m-%dT%H:00")
    return times.index(key) if key in times else 0


# ======================================================================= shared pieces

def timers_list(c: Ctx, x0, x1, y, n, size=30, gap=48) -> None:
    timers = active_timers()
    if not timers:
        tx(c, (x0, y), "No timers", "regular", size - 6, 130)
        return
    for t in timers[:n]:
        tx(c, (x0, y), t["name"], "bold" if t["done"] else "regular", size, maxw=(x1 - x0) * 0.55)
        tx(c, (x1, y), "DONE" if t["done"] else fmt_left(t["left"]), "bold", size, anchor="rs")
        y += gap


def hourly_strip(c: Ctx, x0, x1, top, n=6, step=2, icons=False) -> None:
    hr = c.wx["hourly"]
    i0 = hour_index(c) + 1
    slots = list(range(i0, len(hr["time"]), step))[:n]
    col = (x1 - x0) / max(1, len(slots))
    for k, i in enumerate(slots):
        cx = x0 + col * k + col / 2
        t = datetime.fromisoformat(hr["time"][i])
        tx(c, (cx, top), hour_label(t, c.s["clock24"]), "regular", 18, anchor="mt")
        y = top + 26
        if icons:
            wx_icon(c.d, hr["weather_code"][i], cx, y + 20, 38, bool(hr.get("is_day", [1] * len(hr["time"]))[i]))
            y += 46
        tx(c, (cx, y), deg(hr["temperature_2m"][i]), "bold", 28, anchor="mt")
        p = hr["precipitation_probability"][i]
        tx(c, (cx, y + 38), f"{p}%" if p else "–", "regular", 16, 70, anchor="mt")


def temp_graph(c: Ctx, x0, y0, x1, y1, hours=24) -> None:
    hr = c.wx["hourly"]
    i0 = hour_index(c)
    idx = list(range(i0, min(i0 + hours + 1, len(hr["time"]))))
    temps = [hr["temperature_2m"][i] for i in idx]
    pops = [hr["precipitation_probability"][i] or 0 for i in idx]
    gx0 = x0 + 34
    lo, hi = math.floor(min(temps)) - 1, math.ceil(max(temps)) + 1
    step = (x1 - gx0) / max(1, len(idx) - 1)
    for k, p in enumerate(pops):
        if p:
            x = gx0 + k * step
            c.d.rectangle([x - step * 0.35, y1 - (y1 - y0) * p / 100, x + step * 0.35, y1], fill=200)
    pts = [(gx0 + k * step, y1 - (t - lo) / (hi - lo) * (y1 - y0)) for k, t in enumerate(temps)]
    c.d.line(pts, fill=0, width=4, joint="curve")
    c.d.line([gx0, y1, x1, y1], fill=0, width=1)
    tx(c, (gx0 - 6, y0 + 8), f"{hi}°", "regular", 16, 60, "rm")
    tx(c, (gx0 - 6, y1 - 8), f"{lo}°", "regular", 16, 60, "rm")
    for k in range(0, len(idx), 6):
        tx(c, (gx0 + k * step, y1 + 8), hour_label(datetime.fromisoformat(hr["time"][idx[k]]), c.s["clock24"]),
           "regular", 16, anchor="mt")
    tx(c, (x1, y0 - 10), f"next {hours} h  ·  bars = rain chance", "regular", 14, 110, "rs")


def big_time(c: Ctx, cx, baseline, max_w, size, ampm_size=None) -> None:
    hhmm, ampm = clock_text(c.now, c.s["clock24"])
    big = fit(c.d, hhmm, "bold", max_w - (ampm_size or 40) * 1.6 if ampm else max_w, size)
    small = font("regular", ampm_size or max(24, big.size // 4))
    wb = c.d.textlength(hhmm, font=big)
    ws = c.d.textlength(ampm, font=small) + 10 if ampm else 0
    x = cx - (wb + ws) / 2
    c.d.text((x, baseline), hhmm, font=big, fill=0, anchor="ls")
    if ampm:
        c.d.text((x + wb + 10, baseline), ampm, font=small, fill=0, anchor="ls")


def moon_disk(d, cx, cy, r, age: float, lit=255, dark=60, outline=0) -> None:
    """Moon at a given age (0..1 of the cycle): dark disk with the lit part drawn row by row."""
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=dark, outline=outline, width=2)
    k = math.cos(2 * math.pi * age)
    for yy in range(-int(r) + 1, int(r)):
        w = math.sqrt(max(0, r * r - yy * yy))
        a, b = (w * k, w) if age < 0.5 else (-w, -w * k)
        if b > a:
            d.line([cx + a, cy + yy, cx + b, cy + yy], fill=lit)


# ======================================================================= 1. home

def screen_home(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    if c.land:
        tx(c, (M, 56), c.now.strftime("%A, %B ") + str(c.now.day), "regular", 30, maxw=380)
        big_time(c, 215, 230, 380, 150)
        d.line([M, 270, 400, 270], fill=0, width=2)
        timers_list(c, M, 400, 320, 4, 26, 44)
        d.line([430, 40, 430, H - 60], fill=0, width=2)
        x0 = 460
        if not c.wx:
            no_weather(c, x0, 100, W - M - x0)
            return
        cur, daily = c.wx["current"], c.wx["daily"]
        wx_icon(d, cur["weather_code"], x0 + 60, 100, 110, is_day_now(c))
        tx(c, (W - M, 140), deg(cur["temperature_2m"]), "bold", 96, anchor="rs")
        cond = WMO.get(cur["weather_code"], "?")
        tx(c, (x0, 200), cond, "bold", 30, maxw=W - M - x0)
        tx(c, (x0, 232), f"Feels {deg(cur['apparent_temperature'])}  ·  {round(cur['wind_speed_10m'])} {wind_unit(c.s)}",
           "regular", 20, maxw=W - M - x0)
        tx(c, (x0, 260), f"H {deg(daily['temperature_2m_max'][0])}  L {deg(daily['temperature_2m_min'][0])}  ·  "
                         f"{daily['precipitation_probability_max'][0] or 0}% rain", "regular", 20, maxw=W - M - x0)
        d.line([x0, 285, W - M, 285], fill=0, width=1)
        hourly_strip(c, x0 - 10, W - M + 10, 305, 4, 2, icons=True)
        return
    tx(c, (W // 2, 62), c.now.strftime("%A, %B ") + str(c.now.day), "regular", 34, anchor="ms")
    big_time(c, W // 2, 235, W - 40, 168, 40)
    d.line([M, 280, W - M, 280], fill=0, width=2)
    y = 300
    if c.wx:
        cur, daily = c.wx["current"], c.wx["daily"]
        tx(c, (M, y + 118), deg(cur["temperature_2m"]), "bold", 120)
        x2 = 300
        cond = WMO.get(cur["weather_code"], "?")
        tx(c, (x2, y + 38), cond, "bold", 32, maxw=W - M - x2)
        tx(c, (x2, y + 76), f"Feels {deg(cur['apparent_temperature'])}  ·  {round(cur['wind_speed_10m'])} {wind_unit(c.s)}",
           "regular", 22, maxw=W - M - x2)
        tx(c, (x2, y + 110), f"H {deg(daily['temperature_2m_max'][0])}  L {deg(daily['temperature_2m_min'][0])}", "regular", 22)
        place = f"{daily['precipitation_probability_max'][0] or 0}% rain today  ·  {c.s.get('place') or ''}"
        tx(c, (x2, y + 140), place, "regular", 18, 90, maxw=W - M - x2)
        hourly_strip(c, M, W - M, y + 175)
        y += 280
    else:
        no_weather(c, M, y + 30, W - 2 * M)
        y += 60
    d.line([M, y, W - M, y], fill=0, width=2)
    timers_list(c, M, W - M, y + 44, 3)


# ======================================================================= 2. big clock

def screen_clock(c: Ctx) -> None:
    W, H = c.W, c.H
    tx(c, (W // 2, H * 0.14), c.now.strftime("%A"), "regular", 44, anchor="ms")
    tx(c, (W // 2, H * 0.2), c.now.strftime("%B ") + str(c.now.day) + c.now.strftime(", %Y"), "regular", 30, 60, "ms")
    hhmm, ampm = clock_text(c.now, c.s["clock24"])
    big = fit(c.d, hhmm, "bold", W - 50, int(min(300, H * 0.36)))
    c.d.text((W // 2, H * 0.57), hhmm, font=big, fill=0, anchor="ms")
    if ampm:
        tx(c, (W // 2, H * 0.57 + 70), ampm, "regular", 40, anchor="ms")
    c.d.line([M + 80, H * 0.74, W - M - 80, H * 0.74], fill=0, width=2)
    y = H * 0.74 + 46
    if c.wx:
        cur = c.wx["current"]
        line = f"{deg(cur['temperature_2m'])}  {WMO.get(cur['weather_code'], '')}"
        tx(c, (W // 2, y), line, "bold", 34, anchor="ms", maxw=W - 2 * M)
        y += 40
    timers = [t for t in active_timers() if not t["done"]]
    if timers:
        line = f"{timers[0]['name']}: {fmt_left(timers[0]['left'])}"
        tx(c, (W // 2, y), line, "regular", 26, anchor="ms", maxw=W - 2 * M)


# ======================================================================= 3. analog clock

def screen_analog(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    if c.land:
        cx, cy, r = 290, 285, 245
    else:
        cx, cy, r = W // 2, 330, 260
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=0, width=7)
    for k in range(60):
        a = math.radians(k * 6 - 90)
        r0 = r - (34 if k % 5 == 0 else 16)
        d.line([cx + math.cos(a) * r0, cy + math.sin(a) * r0, cx + math.cos(a) * (r - 10), cy + math.sin(a) * (r - 10)],
               fill=0, width=6 if k % 5 == 0 else 2)
    for num, ang in ((12, -90), (9, 180)):
        a = math.radians(ang)
        tx(c, (cx + math.cos(a) * (r - 66), cy + math.sin(a) * (r - 66)), str(num), "bold", 42, anchor="mm")
    # date window at 3 o'clock, weather sub-dial at 6
    bx = cx + r - 92
    d.rectangle([bx - 30, cy - 22, bx + 30, cy + 22], outline=0, width=3)
    tx(c, (bx, cy), str(c.now.day), "bold", 28, anchor="mm")
    sy, sr = cy + r * 0.45, r * 0.22
    d.ellipse([cx - sr, sy - sr, cx + sr, sy + sr], outline=0, width=2)
    if c.wx:
        cur = c.wx["current"]
        wx_icon(d, cur["weather_code"], cx, sy - sr * 0.3, sr * 0.9, is_day_now(c))
        tx(c, (cx, sy + sr * 0.62), deg(cur["temperature_2m"]), "bold", 26, anchor="mm")
    # hands
    h = (c.now.hour % 12 + c.now.minute / 60) * 30 - 90
    m = (c.now.minute + c.now.second / 60) * 6 - 90

    def hand(angle, length, width):
        a = math.radians(angle)
        p = math.radians(angle + 90)
        tipx, tipy = cx + math.cos(a) * length, cy + math.sin(a) * length
        tail = -length * 0.15
        pts = [(cx + math.cos(a) * tail + math.cos(p) * width, cy + math.sin(a) * tail + math.sin(p) * width),
               (tipx, tipy),
               (cx + math.cos(a) * tail - math.cos(p) * width, cy + math.sin(a) * tail - math.sin(p) * width)]
        d.polygon(pts, fill=0)
    hand(h, r * 0.55, 13)
    hand(m, r * 0.84, 9)
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=0)
    d.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=255)
    if c.land:
        x0 = 570
        tx(c, (x0, 140), c.now.strftime("%A"), "bold", 34, maxw=W - M - x0)
        tx(c, (x0, 180), c.now.strftime("%B ") + str(c.now.day), "regular", 26, maxw=W - M - x0)
        tx(c, (x0, 270), short_time(c.now, c.s["clock24"]), "regular", 34, maxw=W - M - x0)
        if c.wx:
            tx(c, (x0, 340), WMO.get(c.wx["current"]["weather_code"], ""), "regular", 22, maxw=W - M - x0)
            tx(c, (x0, 370), f"H {deg(c.wx['daily']['temperature_2m_max'][0])}  L {deg(c.wx['daily']['temperature_2m_min'][0])}",
               "regular", 22, maxw=W - M - x0)
    else:
        tx(c, (W // 2, 655), c.now.strftime("%A, %B ") + str(c.now.day), "bold", 32, anchor="ms")
        if c.wx:
            line = f"{WMO.get(c.wx['current']['weather_code'], '')}  ·  H {deg(c.wx['daily']['temperature_2m_max'][0])}  L {deg(c.wx['daily']['temperature_2m_min'][0])}"
            tx(c, (W // 2, 700), line, "regular", 24, 60, "ms", maxw=W - 2 * M)


# ======================================================================= 4. word clock

WC_ROWS = ["ITKISBHALFZ", "TENQUARTERS", "TWENTYXFIVE", "MINUTESYTOW", "PASTDTWELVE",
           "ONETWOTHREE", "FOURFIVESIX", "SEVENEIGHTR", "NINEXELEVEN", "TENZOCLOCKA"]
WC_POS = {"IT": (0, 0, 2), "IS": (0, 3, 2), "HALF": (0, 6, 4), "TEN_M": (1, 0, 3), "QUARTER": (1, 3, 7),
          "TWENTY": (2, 0, 6), "FIVE_M": (2, 7, 4), "MINUTES": (3, 0, 7), "TO": (3, 8, 2), "PAST": (4, 0, 4),
          "TWELVE": (4, 5, 6), "ONE": (5, 0, 3), "TWO": (5, 3, 3), "THREE": (5, 6, 5), "FOUR": (6, 0, 4),
          "FIVE": (6, 4, 4), "SIX": (6, 8, 3), "SEVEN": (7, 0, 5), "EIGHT": (7, 5, 5), "NINE": (8, 0, 4),
          "ELEVEN": (8, 5, 6), "TEN": (9, 0, 3), "OCLOCK": (9, 4, 6)}
WC_HOURS = ["TWELVE", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN", "ELEVEN"]
WC_MIN = {1: ["FIVE_M", "MINUTES", "PAST"], 2: ["TEN_M", "MINUTES", "PAST"], 3: ["QUARTER", "PAST"],
          4: ["TWENTY", "MINUTES", "PAST"], 5: ["TWENTY", "FIVE_M", "MINUTES", "PAST"], 6: ["HALF", "PAST"],
          7: ["TWENTY", "FIVE_M", "MINUTES", "TO"], 8: ["TWENTY", "MINUTES", "TO"], 9: ["QUARTER", "TO"],
          10: ["TEN_M", "MINUTES", "TO"], 11: ["FIVE_M", "MINUTES", "TO"]}


def screen_wordclock(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    m5 = c.now.minute // 5
    hour = c.now.hour % 12 + (1 if m5 >= 7 else 0)
    words = ["IT", "IS"] + WC_MIN.get(m5, []) + [WC_HOURS[hour % 12]] + (["OCLOCK"] if m5 == 0 else [])
    lit = {(r, col) for w in words for r, c0, n in [WC_POS[w]] for col in range(c0, c0 + n)}
    cell = min((W - 2 * M) / 11, (H - 150) / 10)
    x0, y0 = (W - cell * 11) / 2, (H - 60 - cell * 10) / 2
    on, off = font("monob", int(cell * 0.66)), font("mono", int(cell * 0.6))
    for r, row in enumerate(WC_ROWS):
        for col, ch in enumerate(row):
            isl = (r, col) in lit
            d.text((x0 + cell * col + cell / 2, y0 + cell * r + cell / 2), ch, font=on if isl else off,
                   fill=0 if isl else 205, anchor="mm")
    # minutes past the five: one dot each in the corners
    for k, (cx, cy) in enumerate([(x0 - 14, y0 - 14), (x0 + cell * 11 + 14, y0 - 14),
                                  (x0 + cell * 11 + 14, y0 + cell * 10 + 14), (x0 - 14, y0 + cell * 10 + 14)]):
        d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=0 if k < c.now.minute % 5 else 225)
    tx(c, (W // 2, H - 60), c.now.strftime("%A, %B ") + str(c.now.day), "regular", 20, 110, "ms")


# ======================================================================= 5. flip clock (new design)

def screen_flipclock(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    hhmm, ampm = clock_text(c.now, c.s["clock24"])
    hh, mm = hhmm.split(":")
    gap = 24
    cw = (W - 2 * M - gap) / 2
    ch = min(cw * 1.15, H * 0.5)
    top = (H - 60 - ch) / 2 + (10 if c.land else 0)
    tx(c, (W // 2, top - 40), c.now.strftime("%A").upper(), "bold", 30, anchor="ms")
    for i, txt in enumerate((hh.rjust(2, "0") if c.s["clock24"] else hh, mm)):
        x = M + i * (cw + gap)
        d.rounded_rectangle([x, top, x + cw, top + ch], radius=22, fill=0)
        f = fit(d, "88", "bold", cw - 30, int(ch * 0.8))
        d.text((x + cw / 2, top + ch / 2), txt, font=f, fill=255, anchor="mm")
        d.line([x, top + ch / 2, x + cw, top + ch / 2], fill=255, width=4)        # the flap split
        for hx in (x - 1, x + cw - 9):                                            # hinges
            d.rectangle([hx, top + ch / 2 - 16, hx + 10, top + ch / 2 + 16], fill=255)
            d.rectangle([hx + 3, top + ch / 2 - 12, hx + 7, top + ch / 2 + 12], fill=0)
    y = top + ch + 50
    line = c.now.strftime("%B ") + str(c.now.day) + (f"  ·  {ampm}" if ampm else "")
    if c.wx:
        line += f"  ·  {deg(c.wx['current']['temperature_2m'])} {WMO.get(c.wx['current']['weather_code'], '')}"
    tx(c, (W // 2, y), line, "regular", 26, 50, "ms", maxw=W - 2 * M)


# ======================================================================= 6. poster

def screen_poster(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    day = c.now.strftime("%A").upper()
    if c.land:
        d.rectangle([0, 0, 360, H - 56], fill=0)
        f = fit(d, day, "cond", 300, 70)
        d.text((30, 90), day, font=f, fill=255, anchor="ls")
        d.text((30, 330), str(c.now.day), font=font("bold", 230), fill=255, anchor="ls")
        d.text((34, 400), c.now.strftime("%B %Y").upper(), font=font("bold", 28), fill=255, anchor="ls")
        x0, x1 = 400, W - M
        big_time(c, (x0 + x1) / 2, 200, x1 - x0, 140, 34)
        y = 270
    else:
        d.rectangle([0, 0, W, 330], fill=0)
        f = fit(d, day, "cond", W - 2 * M, 120)
        d.text((M - 4, 130), day, font=f, fill=255, anchor="ls")
        d.text((M, 300), str(c.now.day), font=font("bold", 150), fill=255, anchor="ls")
        d.text((W - M, 300), c.now.strftime("%B").upper(), font=font("bold", 34), fill=255, anchor="rs")
        d.text((W - M, 252), str(c.now.year), font=font("regular", 30), fill=255, anchor="rs")
        x0, x1 = M, W - M
        big_time(c, W / 2, 500, W - 2 * M, 150, 36)
        y = 560
    d.line([x0, y, x1, y], fill=0, width=3)
    if c.wx:
        cur, daily = c.wx["current"], c.wx["daily"]
        cond = WMO.get(cur["weather_code"], "").lower()
        rain = daily["precipitation_probability_max"][0] or 0
        sent = (f"{cond.capitalize()} and {deg(cur['temperature_2m'])} right now, "
                f"with a high of {deg(daily['temperature_2m_max'][0])} and a low of {deg(daily['temperature_2m_min'][0])}. "
                + (f"{rain}% chance of rain." if rain else "No rain in sight."))
    else:
        sent = "No weather right now."
    f = font("serif", 28)
    for i, line in enumerate(wrap(d, sent, f, x1 - x0, 5)):
        d.text((x0, y + 46 + i * 38), line, font=f, fill=0, anchor="ls")


# ======================================================================= 7. weather detail

def screen_weather(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    title(c, f"Weather  ·  {c.s.get('place') or 'no location'}")
    if not c.wx:
        no_weather(c, M, 120, W - 2 * M)
        return
    cur, daily = c.wx["current"], c.wx["daily"]
    rise, sset = sun_times(c.wx, c.s["clock24"])
    sun = f"Sunrise {short_time(rise, c.s['clock24'])}  ·  Sunset {short_time(sset, c.s['clock24'])}" if rise else ""
    info = [f"Feels {deg(cur['apparent_temperature'])}  ·  Humidity {cur['relative_humidity_2m']}%",
            f"Wind {round(cur['wind_speed_10m'])} {wind_unit(c.s)}  ·  UV max {round(daily.get('uv_index_max', [0])[0] or 0)}",
            sun]

    def week(x0, x1, y, rowh, n=7):
        for i in range(min(n, len(daily["time"]))):
            day = date.fromisoformat(daily["time"][i])
            tx(c, (x0, y), "Today" if i == 0 else day.strftime("%a"), "bold", 22)
            wx_icon(d, daily["weather_code"][i], x0 + 95, y - 8, 30)
            if x1 - x0 > 450:                       # no room for words in the landscape column
                tx(c, (x0 + 125, y), WMO.get(daily["weather_code"][i], "?"), "regular", 20, maxw=(x1 - x0) - 125 - 190)
            pop = daily["precipitation_probability_max"][i] or 0
            tx(c, (x1 - 120, y), f"{pop}%" if pop else "", "regular", 18, 80, "rs")
            tx(c, (x1, y), f"{deg(daily['temperature_2m_max'][i])} / {deg(daily['temperature_2m_min'][i])}", "bold", 22, anchor="rs")
            y += rowh

    if c.land:
        wx_icon(d, cur["weather_code"], M + 50, 120, 90, is_day_now(c))
        tx(c, (M + 110, 160), deg(cur["temperature_2m"]), "bold", 84)
        tx(c, (M, 205), WMO.get(cur["weather_code"], "?"), "bold", 26, maxw=330)
        for i, line in enumerate(info):
            tx(c, (M, 238 + i * 26), line, "regular", 17, maxw=340)
        d.line([400, 80, 400, H - 60], fill=0, width=2)
        temp_graph(c, 420, 110, W - M, 260)
        d.line([420, 300, W - M, 300], fill=0, width=1)
        week(420, W - M, 330, 32)
        return
    wx_icon(d, cur["weather_code"], M + 45, 125, 80, is_day_now(c))
    tx(c, (M + 100, 175), deg(cur["temperature_2m"]), "bold", 90)
    x2 = 300
    tx(c, (x2, 100), WMO.get(cur["weather_code"], "?"), "bold", 30, maxw=W - M - x2)
    for i, line in enumerate(info):
        tx(c, (x2, 134 + i * 28), line, "regular", 18, maxw=W - M - x2)
    temp_graph(c, M, 240, W - M, 380)
    d.line([M, 425, W - M, 425], fill=0, width=2)
    week(M, W - M, 460, 42)


# ======================================================================= 8. weather art (new design)

def screen_wxart(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    if not c.wx:
        title(c, "Weather")
        no_weather(c, M, 120, W - 2 * M)
        return
    cur, daily = c.wx["current"], c.wx["daily"]
    cond = WMO.get(cur["weather_code"], "?")
    if c.land:
        wx_icon(d, cur["weather_code"], 200, 220, 300, is_day_now(c))
        x0 = 400
        tx(c, (x0, 230), deg(cur["temperature_2m"]), "bold", 170)
        tx(c, (x0, 290), cond, "bold", 34, maxw=W - M - x0)
        tx(c, (x0, 330), f"High {deg(daily['temperature_2m_max'][0])}  ·  Low {deg(daily['temperature_2m_min'][0])}", "regular", 24)
        top = 410
    else:
        wx_icon(d, cur["weather_code"], W / 2, 210, 320, is_day_now(c))
        tx(c, (W / 2, 520), deg(cur["temperature_2m"]), "bold", 150, anchor="ms")
        tx(c, (W / 2, 570), cond, "bold", 34, anchor="ms", maxw=W - 2 * M)
        tx(c, (W / 2, 608), f"High {deg(daily['temperature_2m_max'][0])}  ·  Low {deg(daily['temperature_2m_min'][0])}",
           "regular", 24, 60, "ms")
        top = 640
    hr = c.wx["hourly"]
    i0 = hour_index(c) + 1
    slots = list(range(i0, len(hr["time"]), 3))[:6]
    col = (W - 2 * M) / len(slots)
    for k, i in enumerate(slots):
        cx = M + col * k + col / 2
        tx(c, (cx, top), hour_label(datetime.fromisoformat(hr["time"][i]), c.s["clock24"]), "regular", 16, 60, "mt")
        wx_icon(d, hr["weather_code"][i], cx, top + 40, 36, bool(hr.get("is_day", [1] * 999)[i]))
        tx(c, (cx, top + 66), deg(hr["temperature_2m"][i]), "bold", 20, anchor="mt")


# ======================================================================= 9. rain next 2 hours

def screen_rain(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    title(c, "Rain, next 2 hours")
    if not c.wx:
        no_weather(c, M, 120, W - 2 * M)
        return
    inch = c.s["units"] == "F"
    mq = c.wx.get("minutely_15") or {}
    times = [datetime.fromisoformat(t) for t in mq.get("time", [])]
    vals = mq.get("precipitation", [])
    i0 = next((i for i, t in enumerate(times) if t + timedelta(minutes=15) > c.now), 0)
    slots = list(zip(times, vals))[i0:i0 + 8]
    if c.land:
        cx0, cx1, cy0, cy1 = M, 420, 150, 380
    else:
        cx0, cx1, cy0, cy1 = M, W - M, 160, 360
    # summary sentence
    wet = [(t, v) for t, v in slots if (v or 0) > 0.05]
    if not slots:
        msg = "No 15-minute data here; see the hourly list."
    elif not wet:
        msg = "No rain expected in the next 2 hours."
    elif (slots[0][1] or 0) > 0.05:
        dry = next((t for t, v in slots if (v or 0) <= 0.05), None)
        msg = f"Rain now, easing around {short_time(dry, c.s['clock24'])}." if dry else "Rain now, for the next 2 hours."
    else:
        msg = f"Rain starting around {short_time(wet[0][0], c.s['clock24'])}."
    tx(c, (M, 105), msg, "bold", 24, maxw=(cx1 - cx0) if c.land else W - 2 * M)
    # bars (mm per 15 min, scaled to at least 1 mm)
    if slots:
        top = max(1.0, max((v or 0) for _, v in slots))
        bw = (cx1 - cx0) / len(slots)
        for k, (t, v) in enumerate(slots):
            x = cx0 + k * bw
            h = (cy1 - cy0) * (v or 0) / top
            d.rectangle([x + 4, cy1 - h, x + bw - 4, cy1], fill=0 if (v or 0) * 4 >= 2.5 else 140)
            if k % 2 == 0:
                tx(c, (x + 4, cy1 + 8), short_time(t, c.s["clock24"]), "regular", 15, anchor="lt")
        d.line([cx0, cy1, cx1, cy1], fill=0, width=2)
        amt = sum(v or 0 for _, v in slots)
        tot = f"{amt / 25.4:.2f} in" if inch else f"{amt:.1f} mm"
        tx(c, (cx1, cy0 - 12), f"total {tot}  ·  dark = heavier", "regular", 15, 100, "rs")
    # hourly table
    hr = c.wx["hourly"]
    i = hour_index(c)
    if c.land:
        x0, x1, y, n = 450, W - M, 110, 11
        d.line([430, 80, 430, H - 60], fill=0, width=2)
    else:
        x0, x1, y, n = M, W - M, 430, 8
        d.line([M, 400, W - M, 400], fill=0, width=2)
    for k in range(n):
        j = i + k
        if j >= len(hr["time"]):
            break
        t = datetime.fromisoformat(hr["time"][j])
        tx(c, (x0, y), "Now" if k == 0 else hour_label(t, c.s["clock24"]), "bold" if k == 0 else "regular", 20)
        wx_icon(d, hr["weather_code"][j], x0 + 90, y - 8, 28, bool(hr.get("is_day", [1] * 999)[j]))
        tx(c, (x0 + 125, y), deg(hr["temperature_2m"][j]), "bold", 20)
        p = hr["precipitation_probability"][j] or 0
        bx = x0 + 185
        room = x1 - bx - 135                  # none in landscape: the percentage is enough there
        if room > 0:
            d.rectangle([bx, y - 14, bx + room * p / 100, y - 2], fill=0 if p >= 50 else 150)
        tx(c, (x1 - 70, y), f"{p}%", "regular", 18, anchor="rs")
        tx(c, (x1, y), f"{round(hr['wind_speed_10m'][j])}", "regular", 18, 90, "rs")
        y += 38 if not c.land else 40
    tx(c, (x1, y - 8), f"rain chance  ·  wind {wind_unit(c.s)}", "regular", 14, 120, "rs")


# ======================================================================= 10. air & sun

AQI_BANDS = [(50, "Good"), (100, "Moderate"), (150, "Unhealthy for some"), (200, "Unhealthy"),
             (300, "Very unhealthy"), (500, "Hazardous")]


def screen_airsun(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    title(c, "Air & sun")
    air, aerr = safe(get_air, c.s)
    if c.land:
        gx, gy, gr = 200, 210, 140
        sx0, sx1, sy0, sy1 = 420, W - M, 120, 330
    else:
        gx, gy, gr = W / 2 - 100, 220, 140
        sx0, sx1, sy0, sy1 = M, W - M, 450, 590
    # AQI gauge: half circle in six bands, needle at the value
    if air:
        cur = air["current"]
        aqi = cur.get("us_aqi") or 0
        prev = 0
        for k, (hi, _) in enumerate(AQI_BANDS):
            a0, a1 = 180 + 180 * prev / 300, 180 + 180 * min(hi, 300) / 300
            if a0 < 360:
                d.arc([gx - gr, gy - gr, gx + gr, gy + gr], a0, min(a1, 360) - 1, fill=[220, 170, 120, 80, 40, 0][k], width=28)
            prev = hi
        a = math.radians(180 + 180 * min(aqi, 300) / 300)
        d.line([gx, gy, gx + math.cos(a) * (gr - 36), gy + math.sin(a) * (gr - 36)], fill=0, width=6)
        d.ellipse([gx - 10, gy - 10, gx + 10, gy + 10], fill=0)
        band = next(n for hi, n in AQI_BANDS if aqi <= hi or hi == 500)
        tx(c, (gx, gy + 50), f"AQI {round(aqi)}", "bold", 34, anchor="ms")
        tx(c, (gx, gy + 80), band, "regular", 22, anchor="ms")
        stats = [("PM2.5", cur.get("pm2_5"), "µg"), ("PM10", cur.get("pm10"), "µg"), ("Ozone", cur.get("ozone"), "µg"),
                 ("NO₂", cur.get("nitrogen_dioxide"), "µg"), ("UV now", cur.get("uv_index"), "")]
        pol = [cur.get(k) for k in ("alder_pollen", "birch_pollen", "grass_pollen", "ragweed_pollen")]
        if c.land:
            x, y = M, 345
            for k, (n, v, u) in enumerate(stats):
                tx(c, (x + (k % 3) * 125, y + (k // 3) * 54), n, "regular", 16, 90)
                tx(c, (x + (k % 3) * 125, y + (k // 3) * 54 + 26), "–" if v is None else f"{v:.0f} {u}".strip(), "bold", 22)
            ytxt = y + 120
        else:
            x = gx + gr + 30
            for k, (n, v, u) in enumerate(stats):
                tx(c, (x, 110 + k * 50), n, "regular", 16, 90)
                tx(c, (x, 134 + k * 50), "–" if v is None else f"{v:.0f} {u}".strip(), "bold", 22)
            ytxt = 400
        ptxt = ("Pollen (grains/m³): " + ", ".join(f"{n} {v:.0f}" for n, v in zip(["alder", "birch", "grass", "ragweed"], pol)
                                                   if v is not None)) if any(v is not None for v in pol) else \
            "Pollen: not covered by Open-Meteo outside Europe"
        tx(c, (M, ytxt), ptxt, "regular", 16, 100, maxw=(380 if c.land else W - 2 * M))
    else:
        tx(c, (M, 140), f"Air quality unavailable: {aerr or 'set a ZIP code'}", "regular", 20, 60, maxw=W - 2 * M)
    # sun elevation through the day, horizon line, now marker
    if c.s.get("lat") is None:
        return
    lat, lon = float(c.s["lat"]), float(c.s["lon"])
    day0 = c.now.replace(hour=0, minute=0, second=0, microsecond=0)
    pts, elev = [], []
    for k in range(0, 24 * 60 + 1, 10):
        t = day0 + timedelta(minutes=k)
        elev.append((t, sun_elevation(lat, lon, t.astimezone())))
    emax = max(e for _, e in elev)
    emin = min(e for _, e in elev)

    def yof(e):
        return sy0 + (sy1 - sy0) * (emax - e) / max(1, emax - emin)
    hz = yof(0)
    for t, e in elev:
        pts.append((sx0 + (sx1 - sx0) * (t - day0).total_seconds() / 86400, yof(e)))
    for (x, y), (_, e) in zip(pts, elev):
        if -6 < e < 6:
            d.line([x, hz, x, y], fill=215, width=3)                            # golden/blue hour band
    d.line(pts, fill=0, width=3)
    d.line([sx0, hz, sx1, hz], fill=0, width=2)
    nx = sx0 + (sx1 - sx0) * (c.now - day0).total_seconds() / 86400
    ny = yof(sun_elevation(lat, lon, c.now.astimezone()))
    d.ellipse([nx - 11, ny - 11, nx + 11, ny + 11], fill=0, outline=255, width=3)
    for hh in (0, 6, 12, 18):
        tx(c, (sx0 + (sx1 - sx0) * hh / 24, sy1 + 6), hour_label(day0 + timedelta(hours=hh), c.s["clock24"]),
           "regular", 14, 90, "lt")
    rise, sset = sun_times(c.wx, c.s["clock24"])
    if rise:
        dl = sset - rise
        line = f"Sunrise {short_time(rise, c.s['clock24'])}  ·  Sunset {short_time(sset, c.s['clock24'])}  ·  " \
               f"{dl.seconds // 3600} h {dl.seconds % 3600 // 60} m of daylight"
        tx(c, (sx0, sy0 - 14), line, "regular", 16, maxw=sx1 - sx0)
    golden = [t for t, e in elev if -1 < e < 6]
    if golden:
        am = [t for t in golden if t.hour < 12]
        pm = [t for t in golden if t.hour >= 12]
        parts = []
        if am:
            parts.append(f"morning golden hour ends {short_time(am[-1], c.s['clock24'])}")
        if pm:
            parts.append(f"evening starts {short_time(pm[0], c.s['clock24'])}")
        tx(c, (sx0, sy1 + 40), "Shaded: " + ", ".join(parts), "regular", 15, 90, maxw=sx1 - sx0)
    # moon
    name, illum, age = moon_phase(c.now.date())
    mx, my = (sx0 + 50, sy1 + 110) if c.land else (M + 44, H - 100)
    moon_disk(d, mx, my, 36, age)
    tx(c, (mx + 65, my - 6), name, "bold", 24)
    tx(c, (mx + 65, my + 22), f"{round(illum * 100)}% lit", "regular", 18, 90)


# ======================================================================= 11. calendar (month)

def screen_calendar(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    today = c.now.date()
    weeks = Calendar(firstweekday=6).monthdatescalendar(today.year, today.month)
    if c.land:
        gx0, gx1, top, ch = M, 500, 100, min(68, (H - 160) / len(weeks))
        tx(c, (M, 60), today.strftime("%B %Y"), "bold", 36)
    else:
        gx0, gx1, top, ch = M, W - M, 120, 64
        tx(c, (W // 2, 64), today.strftime("%B %Y"), "bold", 40, anchor="ms")
    cw = (gx1 - gx0) / 7
    for i, nm in enumerate(["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]):
        tx(c, (gx0 + cw * i + cw / 2, top), nm, "bold", 22, anchor="mm")
    d.line([gx0, top + 22, gx1, top + 22], fill=0, width=2)
    evdays = set()
    ag, _ = safe(get_agenda, c.cfg, c.now)
    for e in ag or []:
        evdays.add(e["start"][:10])
    for r, week in enumerate(weeks):
        for col, day in enumerate(week):
            cx, cy = gx0 + cw * col + cw / 2, top + 58 + r * ch
            if day == today:
                d.ellipse([cx - 27, cy - 27, cx + 27, cy + 27], fill=0)
            fill = 255 if day == today else (0 if day.month == today.month else 170)
            tx(c, (cx, cy), str(day.day), "bold" if day == today else "regular", 28, fill, "mm")
            if day.isoformat() in evdays and day != today:
                d.ellipse([cx - 3, cy + 18, cx + 3, cy + 24], fill=0)
    doy = today.timetuple().tm_yday
    days_in_year = 366 if (today.year % 4 == 0 and (today.year % 100 or today.year % 400 == 0)) else 365
    phase, illum, age = moon_phase(today)
    rise, sset = sun_times(c.wx, c.s["clock24"])
    lines = [f"Day {doy} of {days_in_year}", f"Week {today.isocalendar()[1]}", f"{phase}, {round(illum * 100)}% lit"]
    if rise:
        lines.append(f"Sunrise {short_time(rise, c.s['clock24'])}")
        lines.append(f"Sunset {short_time(sset, c.s['clock24'])}")
    if c.land:
        d.line([530, 80, 530, H - 60], fill=0, width=2)
        moon_disk(d, 660, 140, 50, age)
        for i, line in enumerate(lines):
            tx(c, (560, 240 + i * 40), line, "regular", 22, maxw=W - M - 560)
        return
    y = top + 58 + len(weeks) * ch + 10
    d.line([M, y, W - M, y], fill=0, width=2)
    pairs = [lines[0] + "  ·  " + lines[1], lines[2]] + (["  ·  ".join(lines[3:])] if rise else [])
    for i, line in enumerate(pairs):
        tx(c, (W // 2, y + 44 + i * 40), line, "regular", 24, anchor="ms", maxw=W - 2 * M)


# ======================================================================= 12. agenda (ICS)

def screen_agenda(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    title(c, "Agenda", c.now.strftime("%a %b ") + str(c.now.day))
    evs, err = safe(get_agenda, c.cfg, c.now)
    if evs is None:
        y0 = agenda_tasks(c, M, W - M, 100, 8)
        y0 = 110 if y0 == 100 else y0 + 30
        msg = (f"Calendar unavailable: {err}" if err else
               "Add your calendar's ICS link to config.toml on the renderer:  [calendar]  ics = [\"https://…\"]   "
               "Google Calendar: Settings → your calendar → Integrate → Secret address in iCal format. "
               "Several links are fine (a list).")
        f = font("regular", 22 if y0 == 110 else 17)
        lh = 32 if y0 == 110 else 24
        for i, line in enumerate(wrap(d, msg, f, W - 2 * M, max(1, int((H - 70 - y0) // lh)))):
            d.text((M, y0 + i * lh), line, font=f, fill=40, anchor="ls")
        return
    today = c.now.date()
    cols = [(M, W / 2 - 16), (W / 2 + 16, W - M)] if c.land else [(M, W - M)]
    ci, (x0, x1) = 0, cols[0]
    y, last = 100, None
    y = agenda_tasks(c, x0, x1, y)
    bottom = H - 60
    upcoming = [e for e in evs if datetime.fromisoformat(e["end"]) > c.now]
    if not upcoming:
        tx(c, (M, 120), "Nothing on the calendar for the next two weeks.", "regular", 24, 90)
        return
    for e in upcoming:
        st = datetime.fromisoformat(e["start"])
        day = max(st.date(), today)
        need = 30 + (50 if day != last else 0)
        if y + need > bottom:
            ci += 1
            if ci >= len(cols):
                break
            x0, x1 = cols[ci]
            y, last = 100, None
        if day != last:
            lab = "Today" if day == today else "Tomorrow" if day == today + timedelta(days=1) else day.strftime("%A, %b ") + str(day.day)
            y += 14
            tx(c, (x0, y), lab.upper(), "bold", 18, 90)
            d.line([x0, y + 8, x1, y + 8], fill=180, width=1)
            y += 38
            last = day
        when = "all day" if e["allday"] else short_time(st, c.s["clock24"])
        tx(c, (x0, y), when, "regular", 18, 70)
        tx(c, (x0 + 100, y), e["title"], "bold", 22, maxw=x1 - x0 - 100)
        if e.get("where") and y + 58 < bottom:
            y += 24
            tx(c, (x0 + 100, y), e["where"], "regular", 16, 100, maxw=x1 - x0 - 100)
        y += 36


def agenda_tasks(c: Ctx, x0: float, x1: float, y: float, n: int = 4) -> float:
    """'Tasks due' block on the agenda (up to n); returns the y below it. Nothing when Todontist isn't set up."""
    tasks, _ = safe(get_tasks, c.cfg)
    if not tasks:
        return y
    y += 14
    tx(c, (x0, y), f"TASKS DUE  ·  {len(tasks)}", "bold", 18, 90)
    c.d.line([x0, y + 8, x1, y + 8], fill=180, width=1)
    y += 38
    for t in tasks[:n]:
        lab, late = task_due(t, c.now, c.s["clock24"])
        c.d.rectangle([x0 + 2, y - 17, x0 + 20, y + 1], outline=0, width=2)
        tx(c, (x0 + 100, y), t["content"], "bold" if t["priority"] == 1 else "regular", 22, maxw=x1 - x0 - 100)
        when = short_time(datetime.fromisoformat(t["due"]), c.s["clock24"]) if t["due"] and "T" in t["due"] else ""
        side = "late" if late else when or ("p" + str(t["priority"]) if t["priority"] < 4 else "")
        tx(c, (x0 + 30, y), side, "bold" if late else "regular", 16, 0 if late else 90, maxw=66)
        y += 34
    if len(tasks) > n:
        tx(c, (x0 + 100, y - 6), f"+{len(tasks) - n} more on the Tasks screen", "regular", 16, 100)
        y += 22
    return y


# ======================================================================= 13. year progress

def screen_year(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    now = c.now
    title(c, f"{now.year} in progress")
    y0 = datetime(now.year, 1, 1)
    y1 = datetime(now.year + 1, 1, 1)
    m0 = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    m1 = (m0 + timedelta(days=32)).replace(day=1)
    w0 = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    d0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    bars = [("Today", (now - d0) / timedelta(days=1)), ("This week", (now - w0) / timedelta(days=7)),
            (now.strftime("%B"), (now - m0) / (m1 - m0)), (str(now.year), (now - y0) / (y1 - y0))]
    bx0, bx1 = M, (380 if c.land else W - M)
    y = 110
    for name, frac in bars:
        tx(c, (bx0, y), name, "bold", 24)
        tx(c, (bx1, y), f"{frac * 100:.1f}%", "regular", 24, anchor="rs")
        d.rounded_rectangle([bx0, y + 12, bx1, y + 36], radius=12, outline=0, width=3)
        if frac > 0.02:
            d.rounded_rectangle([bx0, y + 12, bx0 + (bx1 - bx0) * frac, y + 36], radius=12, fill=0)
        y += 74
    left = (y1.date() - now.date()).days - 1
    tx(c, (bx0, y + 10), f"{left} days left in {now.year}", "regular", 22, 60)
    # one dot per day
    ndays = (y1 - y0).days
    today_i = (now.date() - y0.date()).days
    if c.land:
        gx0, gx1, gy0, gy1, cols = 420, W - M, 100, H - 70, 19
    else:
        gx0, gx1, gy0, gy1, cols = M, W - M, y + 50, H - 60, 26
    rows = -(-ndays // cols)
    cell = min((gx1 - gx0) / cols, (gy1 - gy0) / rows)
    ox = gx0 + ((gx1 - gx0) - cell * cols) / 2
    for i in range(ndays):
        r, k = divmod(i, cols)
        cx, cy = ox + cell * k + cell / 2, gy0 + cell * r + cell / 2
        rr = cell * 0.36
        if i < today_i:
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=0)
        elif i == today_i:
            d.ellipse([cx - rr - 2, cy - rr - 2, cx + rr + 2, cy + rr + 2], fill=255, outline=0, width=3)
            d.ellipse([cx - rr / 2, cy - rr / 2, cx + rr / 2, cy + rr / 2], fill=0)
        else:
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=150, width=1)


# ======================================================================= 14. timers

def grid_layout(n_presets: int, x0, y0, x1, y1, gap=10):
    """9 slots in a 3x3 grid: the presets, then Clear all spanning the rest of its row."""
    bw = (x1 - x0 - 2 * gap) / 3
    bh = min(80, (y1 - y0 - 2 * gap) / 3)
    boxes = []
    for i in range(n_presets + 1):
        r, col = divmod(i, 3)
        bx0, by0 = x0 + col * (bw + gap), y0 + r * (bh + gap)
        bx1 = bx0 + bw if i < n_presets else x1
        boxes.append((bx0, by0, bx1, by0 + bh))
    return boxes


def screen_timers(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    timers = active_timers()
    full = len(timers) >= MAX_TIMERS
    sel = c.ui.get("tsel", 0)
    sel_id = sel[2:] if isinstance(sel, str) else None
    title(c, "Timers", f"{len(timers)} of {MAX_TIMERS}")
    lx0, lx1 = (M, 420) if c.land else (M, W - M)
    y = 80
    if not timers:
        tx(c, (lx0, y + 40), "No timers running", "regular", 24, 120)
    for t in timers[:MAX_TIMERS]:
        on = t["id"] == sel_id
        fg = 255 if on else 0
        if on:
            d.rounded_rectangle([lx0 - 10, y + 2, lx1 + 10, y + 72], radius=10, fill=0)
        tx(c, (lx0, y + 32), t["name"], "bold" if t["done"] else "regular", 28, fg, maxw=(lx1 - lx0) * 0.5)
        if t["done"]:
            mins_left = max(0, DONE_KEEP_MIN - int(-t["left"].total_seconds() // 60))
            tx(c, (lx1, y + 32), "DONE", "bold", 28, fg, "rs")
            tx(c, (lx1, y + 60), f"clears in {mins_left} min", "regular", 15, fg if on else 90, "rs")
            d.rectangle([lx0, y + 46, lx0 + (lx1 - lx0) * 0.6, y + 58], fill=fg)
        else:
            tx(c, (lx1, y + 32), fmt_left(t["left"]), "bold", 28, fg, "rs")
            d.rectangle([lx0, y + 46, lx1, y + 58], outline=fg, width=2)
            d.rectangle([lx0, y + 46, lx0 + (lx1 - lx0) * t["frac"], y + 58], fill=fg)
        y += 80
    if sel_id:
        hint = "Back: stop it  ·  Keyboard: restart it"
    elif full:
        hint = f"{MAX_TIMERS} timers max  ·  move up to one, Back stops it"
    else:
        hint = "5-way: pick  ·  press: start  ·  up: select a timer"
    presets = c.s["presets"]
    if c.land:
        gx0, gy0, gx1, gy1 = 450, 90, W - M, H - 70
        d.line([435, 80, 435, H - 60], fill=0, width=2)
        tx(c, (lx0, H - 64), hint, "regular", 16, 80, maxw=lx1 - lx0)
    else:
        gx0, gy0, gx1, gy1 = M, 470, W - M, H - 50
        tx(c, (M, gy0 - 20), hint, "regular", 18, 80, maxw=W - 2 * M)
    boxes = grid_layout(len(presets), gx0, gy0, gx1, gy1)
    size = 26 if not c.land else 22
    for i, (bx0, by0, bx1, by1) in enumerate(boxes):
        is_clear = i == len(presets)
        label = "Clear all" if is_clear else f"{presets[i]} min"
        if is_clear and d.textlength("Clear all", font=font("bold", size)) > bx1 - bx0 - 16:
            label = "CE"
        on = sel_id is None and i == (sel if isinstance(sel, int) else -1)
        dim = full and not is_clear and not on
        d.rounded_rectangle([bx0, by0, bx1, by1], radius=10, fill=0 if on else 255, outline=170 if dim else 0, width=3)
        tx(c, ((bx0 + bx1) / 2, (by0 + by1) / 2), label, "bold", size, 255 if on else (170 if dim else 0), "mm",
           maxw=bx1 - bx0 - 12)


def keys_timers(key, ui, s, cfg) -> bool:
    timers = active_timers()[:MAX_TIMERS]
    ids = [t["id"] for t in timers]
    presets = s["presets"]
    total = len(presets) + 1
    sel = ui.get("tsel", 0)
    if isinstance(sel, str) and sel[2:] not in ids:
        sel = 0
    if isinstance(sel, int):
        sel = min(sel, total - 1)
    if isinstance(sel, str):                                   # a running/finished timer is selected
        tid = sel[2:]
        i = ids.index(tid)
        t = timers[i]
        if key == "up":
            sel = f"t:{ids[i - 1]}" if i > 0 else sel
        elif key == "down":
            sel = f"t:{ids[i + 1]}" if i + 1 < len(ids) else 0
        elif key == "back":
            remove_timer(tid)
            ui["toast"] = f"{'Dismissed' if t['done'] else 'Stopped'}: {t['name']}"
            rest = [x for x in ids if x != tid]
            sel = f"t:{rest[min(i, len(rest) - 1)]}" if rest else 0
        elif key == "kbd":
            restart_timer(tid)
            ui["toast"] = f"Restarted: {t['name']}"
        elif key in ("left", "right", "select"):
            pass
        else:
            ui["tsel"] = sel
            return False
        ui["tsel"] = sel
        return True
    if key == "left":
        sel = (sel - 1) % total
    elif key == "right":
        sel = (sel + 1) % total
    elif key == "up":
        if sel >= 3:
            sel = min(sel - 3, len(presets) - 1) if sel == len(presets) and sel % 3 == 0 else sel - 3
        elif ids:
            sel = f"t:{ids[-1]}"
    elif key == "down":
        sel = min(total - 1, sel + 3)
    elif key == "select":
        if sel < len(presets):
            if add_timer(f"{presets[sel]} min", timedelta(minutes=presets[sel])):
                ui["toast"] = f"Timer started: {presets[sel]} min"
            else:
                ui["toast"] = f"{MAX_TIMERS} timers max: stop one first"
        else:
            clear_timers()
            ui["toast"] = "Timers cleared"
    else:
        return False
    ui["tsel"] = sel
    return True


# ======================================================================= 15. pomodoro

def screen_pomodoro(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    st = pomo_state(c.cfg)
    today = c.now.strftime("%Y-%m-%d")
    n = st["done"].get(today, 0)
    goal = int(c.cfg["pomodoro"].get("daily_goal", 8))
    title(c, "Focus", f"{n} session{'s' if n != 1 else ''} today")
    if st["phase"] == "idle":
        label, total, left = "READY", st["focus_min"] * 60, st["focus_min"] * 60
    elif st["end"]:
        left = max(0, (datetime.fromisoformat(st["end"]) - c.now).total_seconds())
        total = (st["focus_min"] if st["phase"] == "focus" else st["break_min"] or 5) * 60
        label = st["phase"].upper()
    else:
        left = st["paused_left"] or 0
        total = (st["focus_min"] if st["phase"] == "focus" else st["break_min"] or 5) * 60
        label = "PAUSED"
    cx, cy, r = (230, 300, 200) if c.land else (W / 2, 330, 220)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=200, width=26)
    frac = 1 - left / max(1, total)
    if frac > 0:
        d.arc([cx - r, cy - r, cx + r, cy + r], -90, -90 + 360 * frac, fill=0, width=26)
    tx(c, (cx, cy - 70), label, "bold", 28, anchor="ms")
    mins = math.ceil(left / 60)
    tx(c, (cx, cy + 45), str(mins), "bold", 130, anchor="ms")
    tx(c, (cx, cy + 90), "min left" if st["phase"] != "idle" else "min focus", "regular", 24, 80, "ms")
    if c.land:
        x0, y = 470, 160
        rows = [("Press", "start · pause · resume"), ("Back", "reset"), ("Up / down", f"focus length ({st['focus_min']} min)")]
        for k, (a, b) in enumerate(rows):
            tx(c, (x0, y + k * 52), a, "bold", 20)
            tx(c, (x0, y + k * 52 + 24), b, "regular", 18, 70)
        ty = 380
        tx(c, (x0, ty - 20), f"Today: {n} of {goal}", "bold", 20)
        tw = W - M - x0
    else:
        hint = f"Press: start / pause  ·  Back: reset  ·  Up/down: length ({st['focus_min']} min)"
        tx(c, (W / 2, 598), hint, "regular", 17, 70, "ms", maxw=W - 2 * M)
        x0, ty, tw = M, 636, W - 2 * M
    step = min(48, tw / goal)
    for k in range(goal):
        x = x0 + k * step + step / 2
        rr = step * 0.36
        d.ellipse([x - rr, ty - rr, x + rr, ty + rr], fill=0 if k < n else 255, outline=0, width=3)
    hist = [st["done"].get((c.now - timedelta(days=k)).strftime("%Y-%m-%d"), 0) for k in range(6, -1, -1)]
    hy = ty + (70 if c.land else 52)
    tx(c, (x0, hy - 18), "Last 7 days", "regular", 15, 100)
    mx = max(1, max(hist))
    bw = min(40, tw / 7)
    for k, v in enumerate(hist):
        bh = 40 * v / mx
        d.rectangle([x0 + k * bw + 4, hy + 40 - bh, x0 + (k + 1) * bw - 4, hy + 40], fill=0 if k == 6 else 120)


def keys_pomodoro(key, ui, s, cfg) -> bool:
    with LOCK:
        st = pomo_state(cfg)
        now = datetime.now()
        if key == "select":
            if st["phase"] == "idle":
                st.update(phase="focus", end=(now + timedelta(minutes=st["focus_min"])).isoformat(timespec="seconds"))
                ui["toast"] = f"Focus: {st['focus_min']} min"
            elif st["end"]:
                st["paused_left"] = max(0, (datetime.fromisoformat(st["end"]) - now).total_seconds())
                st["end"] = None
                ui["toast"] = "Paused"
            else:
                st["end"] = (now + timedelta(seconds=st["paused_left"] or 0)).isoformat(timespec="seconds")
                st["paused_left"] = None
                ui["toast"] = "Resumed"
        elif key == "back" and st["phase"] != "idle":
            st.update(phase="idle", end=None, paused_left=None)
            ui["toast"] = "Reset"
        elif key in ("up", "down"):
            if st["phase"] == "idle":
                i = FOCUS_CHOICES.index(st["focus_min"]) if st["focus_min"] in FOCUS_CHOICES else 2
                st["focus_min"] = FOCUS_CHOICES[max(0, min(len(FOCUS_CHOICES) - 1, i + (1 if key == "up" else -1)))]
        else:
            return False
        write_json("pomodoro.json", st)
    return True


# ======================================================================= 16. habits

def screen_habits(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    items = habit_items(c.cfg)
    log = read_json("habits.json", {})
    today = c.now.strftime("%Y-%m-%d")
    done = set(log.get(today, []))
    title(c, "Habits", f"{len(done & set(items))} of {len(items)} today")
    days = [(c.now - timedelta(days=k)) for k in range(6, -1, -1)]
    rowh = min(80, (H - 170) / max(1, len(items)))
    gx = W - M - 7 * 30
    for k, dd in enumerate(days):
        tx(c, (gx + k * 30 + 15, 92), dd.strftime("%a")[0], "bold" if k == 6 else "regular", 16, 0 if k == 6 else 110, "mm")
    sel = c.ui.get("hsel", 0) % max(1, len(items))
    y = 110
    for i, name in enumerate(items):
        on = i == sel
        if on:
            d.rounded_rectangle([M - 10, y, W - M + 10, y + rowh - 8], radius=10, outline=0, width=4)
        cy = y + (rowh - 8) / 2
        box = [M + 4, cy - 17, M + 38, cy + 17]
        d.rectangle(box, outline=0, width=3)
        if name in done:
            d.line([M + 10, cy, M + 19, cy + 10, M + 33, cy - 11], fill=0, width=5)
        streak = 0
        for k in range(0, 365):
            if name in log.get((c.now - timedelta(days=k)).strftime("%Y-%m-%d"), []):
                streak += 1
            elif k > 0:
                break
        tx(c, (M + 56, cy + 9), name, "bold" if on else "regular", 26, maxw=gx - M - 56 - 70)
        if streak > 1:
            tx(c, (gx - 16, cy + 7), f"{streak}d", "bold", 18, 60, "rs")
        for k, dd in enumerate(days):
            hit = name in log.get(dd.strftime("%Y-%m-%d"), [])
            x = gx + k * 30 + 15
            d.ellipse([x - 9, cy - 9, x + 9, cy + 9], fill=0 if hit else 255, outline=0 if hit else 170, width=2)
        y += rowh
    tx(c, (M, H - 60), "Up/down: pick  ·  press: tick today  ·  habits list: [habits] in config.toml", "regular", 15, 100,
       maxw=W - 2 * M)


def keys_habits(key, ui, s, cfg) -> bool:
    items = habit_items(cfg)
    if not items:
        return False
    sel = ui.get("hsel", 0) % len(items)
    if key == "up":
        sel = (sel - 1) % len(items)
    elif key == "down":
        sel = (sel + 1) % len(items)
    elif key == "select":
        with LOCK:
            log = read_json("habits.json", {})
            today = datetime.now().strftime("%Y-%m-%d")
            cur = set(log.get(today, []))
            cur ^= {items[sel]}
            log[today] = sorted(cur)
            write_json("habits.json", dict(sorted(log.items())[-400:]))
    else:
        return False
    ui["hsel"] = sel
    return True


# ======================================================================= 17. tally counters

def screen_tally(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    items = tally_items(c.cfg)
    log = read_json("tally.json", {})
    today = c.now.strftime("%Y-%m-%d")
    title(c, "Tally", "resets at midnight")
    sel = c.ui.get("ysel", 0) % max(1, len(items))
    cols = 4 if c.land else 2
    rows = -(-len(items) // cols)
    gap = 16
    cw = (W - 2 * M - gap * (cols - 1)) / cols
    chh = (H - 160 - gap * (rows - 1)) / rows
    for i, name in enumerate(items):
        r, k = divmod(i, cols)
        x0, y0 = M + k * (cw + gap), 85 + r * (chh + gap)
        on = i == sel
        d.rounded_rectangle([x0, y0, x0 + cw, y0 + chh], radius=14, outline=0, width=6 if on else 2,
                            fill=None)
        if on:
            d.rounded_rectangle([x0, y0, x0 + cw, y0 + 46], radius=14, fill=0)
            d.rectangle([x0, y0 + 30, x0 + cw, y0 + 46], fill=0)
        tx(c, (x0 + cw / 2, y0 + 32), name, "bold", 22, 255 if on else 0, "ms", maxw=cw - 20)
        n = log.get(today, {}).get(name, 0)
        tx(c, (x0 + cw / 2, y0 + chh * 0.55), str(n), "bold", int(min(120, chh * 0.42)), anchor="ms", maxw=cw - 20)
        hist = [log.get((c.now - timedelta(days=j)).strftime("%Y-%m-%d"), {}).get(name, 0) for j in range(6, -1, -1)]
        mx = max(1, max(hist))
        bh, by = chh * 0.2, y0 + chh - 18
        bw = (cw - 40) / 7
        for j, v in enumerate(hist):
            hh = bh * v / mx
            d.rectangle([x0 + 20 + j * bw + 3, by - hh, x0 + 20 + (j + 1) * bw - 3, by], fill=0 if j == 6 else 150)
        d.line([x0 + 20, by, x0 + cw - 20, by], fill=0, width=1)
    tx(c, (M, H - 60), "Up/down: pick  ·  right or press: +1  ·  left: −1  ·  names: [tally] in config.toml",
       "regular", 15, 100, maxw=W - 2 * M)


def keys_tally(key, ui, s, cfg) -> bool:
    items = tally_items(cfg)
    if not items:
        return False
    sel = ui.get("ysel", 0) % len(items)
    if key == "up":
        sel = (sel - 1) % len(items)
    elif key == "down":
        sel = (sel + 1) % len(items)
    elif key in ("right", "select", "left"):
        with LOCK:
            log = read_json("tally.json", {})
            today = datetime.now().strftime("%Y-%m-%d")
            day = log.setdefault(today, {})
            day[items[sel]] = max(0, day.get(items[sel], 0) + (-1 if key == "left" else 1))
            write_json("tally.json", dict(sorted(log.items())[-400:]))
    else:
        return False
    ui["ysel"] = sel
    return True


# ======================================================================= 18. message board

def screen_board(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    topic = board_topic(c.s)
    msgs = list(reversed(read_json("board.json", {"msgs": []})["msgs"]))
    title(c, "Message board", f"{len(msgs)} note{'s' if len(msgs) != 1 else ''}")
    host = c.s["ntfy_server"].split("//")[-1]
    how = f"Post a note: ntfy app → publish to “{topic}” on {host}"
    if not msgs:
        f = font("regular", 26)
        text = (f"No notes yet. In the ntfy app on your phone, tap + and publish a message to the topic "
                f"“{topic}” (server {host}). It shows up here within half a minute.")
        for i, line in enumerate(wrap(d, text, f, W - 2 * M, 10)):
            d.text((M, 140 + i * 38), line, font=f, fill=0, anchor="ls")
        return
    sel = min(c.ui.get("bsel", 0), len(msgs) - 1)
    m = msgs[sel]
    when = datetime.fromtimestamp(m["time"])
    bx0, bx1 = M, W - M
    by0, by1 = 85, (H * 0.62 if not c.land else H - 150)
    d.rounded_rectangle([bx0 - 8, by0, bx1 + 8, by1], radius=14, outline=0, width=4)
    ttl = m.get("title") or ""
    yy = by0 + 50
    if ttl:
        tx(c, (bx0 + 14, yy), ttl, "bold", 30, maxw=bx1 - bx0 - 28)
        yy += 18
    for size in (54, 46, 40, 34, 28, 24, 20):
        f = font("serif", size)
        lines = wrap(d, m["text"], f, bx1 - bx0 - 28)
        if len(lines) * size * 1.25 <= by1 - yy - 40:
            break
    lines = wrap(d, m["text"], f, bx1 - bx0 - 28, int((by1 - yy - 40) // (f.size * 1.25)))
    for i, line in enumerate(lines):
        d.text((bx0 + 14, yy + 20 + f.size + i * f.size * 1.25), line, font=f, fill=0, anchor="ls")
    tx(c, (bx1, by1 - 14), f"{when:%a} {short_time(when, c.s['clock24'])}", "regular", 16, 90, "rs")
    y = by1 + 34
    for k, o in enumerate(msgs[:6]):
        if k == sel:
            continue
        if y > H - 90:
            break
        ow = datetime.fromtimestamp(o["time"])
        tx(c, (M, y), f"{ow:%a} {short_time(ow, c.s['clock24'])}", "regular", 16, 100)
        tx(c, (M + 130, y), (o.get("title") + ": " if o.get("title") else "") + o["text"].replace("\n", " "), "regular", 20,
           maxw=W - 2 * M - 130)
        y += 34
    tx(c, (M, H - 60), how + "  ·  up/down: browse  ·  press: delete", "regular", 14, 100, maxw=W - 2 * M)


def keys_board(key, ui, s, cfg) -> bool:
    msgs = read_json("board.json", {"msgs": []})["msgs"]
    n = len(msgs)
    sel = min(ui.get("bsel", 0), max(0, n - 1))
    if key == "up":
        sel = max(0, sel - 1)
    elif key == "down":
        sel = min(max(0, n - 1), sel + 1)
    elif key == "select" and n:
        with LOCK:
            b = read_json("board.json", {"msgs": [], "since": None})
            drop = list(reversed(b["msgs"]))[sel]["id"]
            b["msgs"] = [x for x in b["msgs"] if x["id"] != drop]
            write_json("board.json", b)
        ui["toast"] = "Note deleted"
        sel = max(0, min(sel, n - 2))
    else:
        return False
    ui["bsel"] = sel
    return True


# ======================================================================= 19. world clocks

def screen_world(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    zs = zones(c.cfg)
    title(c, "World clocks")
    here = c.now.astimezone()
    cols = 3 if c.land else 2
    rows = -(-len(zs) // cols)
    cw, chh = (W - 2 * M) / cols, (H - 140) / max(1, rows)
    for i, (name, tz) in enumerate(zs):
        r, k = divmod(i, cols)
        cx = M + cw * k + cw / 2
        top = 80 + chh * r
        t = here.astimezone(tz)
        rr = min(cw, chh - 90) * 0.42
        cy = top + 10 + rr
        night = t.hour < 6 or t.hour >= 19
        bg, fg = (0, 255) if night else (255, 0)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=bg, outline=0, width=4)
        for q in range(12):
            a = math.radians(q * 30)
            d.line([cx + math.cos(a) * rr * 0.82, cy + math.sin(a) * rr * 0.82, cx + math.cos(a) * rr * 0.94,
                    cy + math.sin(a) * rr * 0.94], fill=fg, width=3 if q % 3 == 0 else 1)
        ha = math.radians((t.hour % 12 + t.minute / 60) * 30 - 90)
        ma = math.radians(t.minute * 6 - 90)
        d.line([cx, cy, cx + math.cos(ha) * rr * 0.5, cy + math.sin(ha) * rr * 0.5], fill=fg, width=7)
        d.line([cx, cy, cx + math.cos(ma) * rr * 0.78, cy + math.sin(ma) * rr * 0.78], fill=fg, width=4)
        d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=fg)
        dd = (t.date() - here.date()).days
        off = (t.utcoffset() - here.utcoffset()).total_seconds() / 3600
        tag = ("tomorrow" if dd > 0 else "yesterday" if dd < 0 else "today")
        offs = "same time" if off == 0 else f"{off:+g} h"
        tx(c, (cx, cy + rr + 34), name, "bold", 24, anchor="ms", maxw=cw - 10)
        tx(c, (cx, cy + rr + 62), f"{short_time(t, c.s['clock24'])}  ·  {tag}", "regular", 18, anchor="ms", maxw=cw - 10)
        tx(c, (cx, cy + rr + 84), offs, "regular", 15, 100, "ms")


# ======================================================================= 20. on this day

def screen_onthisday(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    title(c, "On this day", c.now.strftime("%B ") + str(c.now.day))
    data, err = safe(get_wiki, c.now)
    if not data:
        tx(c, (M, 120), f"Wikipedia unavailable: {err}", "regular", 22, 60, maxw=W - 2 * M)
        return
    tfa = data["tfa"]
    if c.land:
        fx0, fx1, ex0, ex1 = M, 370, 400, W - M
        d.line([385, 80, 385, H - 60], fill=0, width=2)
    else:
        fx0, fx1, ex0, ex1 = M, W - M, M, W - M
    y = 100
    if tfa.get("title"):
        tx(c, (fx0, y), "TODAY'S FEATURED ARTICLE", "bold", 15, 90)
        y += 34
        ft = font("serifb", 28)
        for line in wrap(d, tfa["title"], ft, fx1 - fx0, 2):
            d.text((fx0, y), line, font=ft, fill=0, anchor="ls")
            y += 34
        f = font("serif", 19)
        for line in wrap(d, tfa["extract"], f, fx1 - fx0, 14 if c.land else 5):
            d.text((fx0, y), line, font=f, fill=40, anchor="ls")
            y += 26
        y += 20
    if c.land:
        y = 100
    else:
        d.line([M, y - 10, W - M, y - 10], fill=0, width=2)
        y += 20
    tx(c, (ex0, y), "EVENTS", "bold", 15, 90)
    y += 34
    f, fb = font("regular", 20), font("bold", 22)
    for e in data["events"]:
        lines = wrap(d, e["text"], f, ex1 - ex0 - 80, 3)
        if y + 26 * len(lines) > H - 60:
            break
        d.text((ex0, y), str(e["year"]), font=fb, fill=0, anchor="ls")
        for i, line in enumerate(lines):
            d.text((ex0 + 80, y + i * 26), line, font=f, fill=0, anchor="ls")
        y += 26 * len(lines) + 14


# ======================================================================= 21. news

def _ago(c: Ctx, when: str | None) -> str:
    if not when:
        return ""
    m = (c.now - datetime.fromisoformat(when)).total_seconds() / 60
    if m < 1:
        return "just now"
    if m < 60:
        return f"{int(m)} min ago"
    if m < 1440:
        return f"{int(m // 60)} h ago"
    return f"{int(m // 1440)} d ago"


def _src(it: dict) -> str:
    return it["source"].replace("NPR Topics: News", "NPR").replace("BBC News", "BBC")


NEWS_TOP = 76
NEWS_META, NEWS_LH, NEWS_PAD = 19, 25, 9     # list item: source line, title line height, gap


def _news_pages(c: Ctx, items: list[dict], x0: float, x1: float, f) -> list[tuple[int, int]]:
    """Greedy pages of the list: [(first, last+1), ...] that fit between NEWS_TOP and the hint line."""
    pages, i, bottom = [], 0, c.H - 92
    while i < len(items):
        y, j = NEWS_TOP, i
        while j < len(items):
            h = NEWS_META + NEWS_LH * len(wrap(c.d, items[j]["title"], f, x1 - x0 - 24, 2)) + NEWS_PAD
            if y + h > bottom and j > i:
                break
            y += h
            j += 1
        pages.append((i, j))
        i = j
    return pages


def screen_news(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    items, err = safe(get_news, c.cfg)
    st = c.ui.get("news") or {}
    if not items:
        title(c, "Headlines")
        tx(c, (M, 120), f"News unavailable: {err}", "regular", 22, 60, maxw=W - 2 * M)
        return
    sel = min(st.get("sel", 0), len(items) - 1)
    if st.get("open"):
        _news_article(c, items, sel, st)
        return
    x0, x1 = M, (W * 0.58 if c.land else W - M)
    f = font("serifb", 20)
    pages = _news_pages(c, items, x0, x1, f)
    pi = next(k for k, (a, b) in enumerate(pages) if a <= sel < b)
    a, b = pages[pi]
    title(c, "Headlines", f"{sel + 1} of {len(items)}")
    y = NEWS_TOP
    for i in range(a, b):
        it = items[i]
        lines = wrap(d, it["title"], f, x1 - x0 - 24, 2)
        h = NEWS_META + NEWS_LH * len(lines) + NEWS_PAD
        if i == sel:
            d.rounded_rectangle([x0 - 10, y + 2, x1 + 4, y + h - 4], radius=8, outline=0, width=3)
            d.rectangle([x0 - 10, y + 2, x0 - 4, y + h - 4], fill=0)
        meta = _src(it).upper() + (f"  ·  {_ago(c, it.get('when'))}" if it.get("when") else "")
        tx(c, (x0 + 4, y + NEWS_META), meta, "bold", 12, 100, maxw=x1 - x0 - 24)
        for k, line in enumerate(lines):
            d.text((x0 + 4, y + NEWS_META + NEWS_LH * (k + 1) - 2), line, font=f, fill=0, anchor="ls")
        if i < b - 1 and i != sel and i + 1 != sel:
            d.line([x0 + 4, y + h - 1, x1 - 8, y + h - 1], fill=220, width=1)
        y += h
    # scroll bar: where this page sits in the whole list
    sx, sy0, sy1 = x1 + 14, NEWS_TOP + 4, H - 100
    d.line([sx, sy0, sx, sy1], fill=200, width=2)
    n = len(items)
    d.rounded_rectangle([sx - 4, sy0 + (sy1 - sy0) * a / n, sx + 4, sy0 + (sy1 - sy0) * b / n], radius=4, fill=0)
    if c.land:                                   # the selected story's summary on the right
        it = items[sel]
        rx0, rx1 = x1 + 40, W - M
        y = NEWS_TOP + 22
        tx(c, (rx0, y), _src(it).upper(), "bold", 14, 100, maxw=rx1 - rx0)
        y += 14
        img, _ = safe(web_image, it["image"]) if it.get("image") else (None, None)
        if img is not None:
            ih = int((rx1 - rx0) * 9 / 16)
            pic = ImageOps.fit(img, (int(rx1 - rx0), ih), Image.LANCZOS)
            pic = ImageOps.autocontrast(pic, cutoff=1).convert("RGB").quantize(
                palette=GRAYS16, dither=Image.Dither.FLOYDSTEINBERG).convert("L")
            if is_dark(c.s, c.wx, c.now):
                pic = ImageOps.invert(pic)
            d._image.paste(pic, (int(rx0), int(y)))
            y += ih + 30
        else:
            y += 22
        fs = font("serif", 19)
        room = int((H - 110 - y) // 26)
        for line in wrap(d, it.get("summary") or "No summary in the feed.", fs, rx1 - rx0, max(1, room)):
            d.text((rx0, y), line, font=fs, fill=40, anchor="ls")
            y += 26
    tx(c, (W // 2, H - 60), "up/down: scroll  ·  press: read the story  ·  page " + f"{pi + 1} of {len(pages)}",
       "regular", 15, 110, "ms", maxw=W - 2 * M)


def _article_blocks(c: Ctx, it: dict, width: float) -> list[tuple]:
    """The story as a flow of blocks: ("meta", text), ("title", line), ("img", image), ("text", line), ("gap",)."""
    d = c.d
    blocks: list[tuple] = [("meta", _src(it).upper() + (f"  ·  {_ago(c, it.get('when'))}" if it.get("when") else ""))]
    for line in wrap(d, it["title"], font("serifb", 32), width, 5):
        blocks.append(("title", line))
    blocks.append(("gap",))
    if it.get("image"):
        img, _ = safe(web_image, it["image"])
        if img is not None:
            blocks.append(("img", img))
    paras, _ = safe(get_article, it.get("link"))
    if not paras:
        paras = [it.get("summary") or "No text available for this story."]
        if it.get("link"):
            paras.append("(Couldn't load the full story.)")
    f = font("serif", ARTICLE_SIZES[c.s.get("article_size", "medium")][0])
    for p in paras:
        for line in wrap(d, p, f, width):
            blocks.append(("text", line))
        blocks.append(("gap",))
    return blocks


BLOCK_H = {"meta": 30, "title": 40, "text": 31, "gap": 14}


def _news_article(c: Ctx, items: list[dict], sel: int, st: dict) -> None:
    W, H, d = c.W, c.H, c.d
    it = items[sel]
    width = W - 2 * M
    img_h = int(width * 9 / 16 * (0.62 if c.land else 1))
    blocks = _article_blocks(c, it, width)
    fsize, lh = ARTICLE_SIZES[c.s.get("article_size", "medium")]
    bh = {**BLOCK_H, "text": lh}
    top, bottom = 40, H - 92
    pages, cur, y = [], [], top
    for b in blocks:
        h = img_h + 18 if b[0] == "img" else bh[b[0]]
        if y + h > bottom and cur:
            pages.append(cur)
            cur, y = [], top
            if b[0] == "gap":
                continue
        cur.append(b)
        y += h
    if cur:
        pages.append(cur)
    pg = max(0, min(st.get("apage", 0), len(pages) - 1))
    st["apages"] = len(pages)                     # lets the key handler stop at the last page
    y = top
    for b in pages[pg]:
        kind = b[0]
        if kind == "meta":
            tx(c, (M, y + 20), b[1], "bold", 15, 100, maxw=width)
            y += BLOCK_H["meta"]
        elif kind == "title":
            d.text((M, y + 32), b[1], font=font("serifb", 32), fill=0, anchor="ls")
            y += BLOCK_H["title"]
        elif kind == "img":
            iw = int(img_h * 16 / 9)
            pic = ImageOps.fit(b[1], (iw, img_h), Image.LANCZOS)
            pic = ImageOps.autocontrast(pic, cutoff=1).convert("RGB").quantize(
                palette=GRAYS16, dither=Image.Dither.FLOYDSTEINBERG).convert("L")
            if is_dark(c.s, c.wx, c.now):
                pic = ImageOps.invert(pic)
            d._image.paste(pic, (int(M), int(y)))
            y += img_h + 18
        elif kind == "text":
            d.text((M, y + fsize + 1), b[1], font=font("serif", fsize), fill=0, anchor="ls")
            y += lh
        else:
            y += BLOCK_H["gap"]
    if len(pages) > 1:                             # page progress along the right edge
        sx, sy0, sy1 = W - 14, top + 6, bottom
        d.line([sx, sy0, sx, sy1], fill=200, width=2)
        d.rounded_rectangle([sx - 4, sy0 + (sy1 - sy0) * pg / len(pages),
                             sx + 4, sy0 + (sy1 - sy0) * (pg + 1) / len(pages)], radius=4, fill=0)
    tx(c, (W // 2, H - 60), f"page {pg + 1} of {len(pages)}  ·  up/down: page  ·  left/right: other stories  ·  Back: list",
       "regular", 15, 110, "ms", maxw=W - 2 * M)


def keys_news(key, ui, s, cfg) -> bool:
    items, _ = safe(get_news, cfg)
    n = len(items or [])
    st = ui.setdefault("news", {"sel": 0, "open": False, "apage": 0})
    if not n:
        return False
    st["sel"] = min(st.get("sel", 0), n - 1)
    if st.get("open"):
        if key in ("up", "down"):
            st["apage"] = max(0, min(st.get("apage", 0) + (1 if key == "down" else -1), st.get("apages", 99) - 1))
        elif key in ("left", "right"):
            st["sel"] = (st["sel"] + (1 if key == "right" else -1)) % n
            st["apage"] = 0
        elif key in ("back", "select"):
            st["open"] = False
        else:
            st["open"] = False
            return False
        return True
    if key in ("up", "down"):
        st["sel"] = max(0, min(n - 1, st["sel"] + (1 if key == "down" else -1)))
    elif key == "select":
        st.update(open=True, apage=0)
    else:
        return False
    return True



# ======================================================================= 22. homelab

def screen_homelab(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    hosts, err = safe(get_homelab, c.cfg)
    if not hosts:
        title(c, "Homelab")
        tx(c, (M, 120), f"Unavailable: {err}", "regular", 22, 60)
        return
    up = sum(1 for h in hosts if h["up"])
    title(c, "Homelab", f"{up} of {len(hosts)} up")
    cols = 2 if c.land else 1
    per = -(-len(hosts) // cols)
    cw = (W - 2 * M - 20 * (cols - 1)) / cols
    rowh = min(120, (H - 160) / max(1, per))
    for i, h in enumerate(hosts):
        k, r = divmod(i, per)
        x0, y0 = M + k * (cw + 20), 85 + r * rowh
        x1 = x0 + cw
        cy = y0 + 30
        if h["up"]:
            d.ellipse([x0, cy - 13, x0 + 26, cy + 13], fill=0)
        else:
            d.ellipse([x0, cy - 13, x0 + 26, cy + 13], outline=0, width=3)
            d.line([x0 + 6, cy - 7, x0 + 20, cy + 7], fill=0, width=3)
            d.line([x0 + 6, cy + 7, x0 + 20, cy - 7], fill=0, width=3)
        tx(c, (x0 + 40, cy + 10), h["name"], "bold", 28, maxw=cw * 0.5)
        tx(c, (x1, cy + 8), f"{h['ms']:.0f} ms" if h["up"] else "DOWN", "bold", 24, anchor="rs")
        tx(c, (x0 + 40, cy + 36), f"{h['host']}:{h.get('port', 22)}  ·  {h['uptime']:.0f}% up (last {len(h['hist'])} min)",
           "regular", 16, 90, maxw=cw - 40)
        hist = h["hist"]
        if hist and rowh > 90:
            sx0, sx1, sy = x0 + 40, x1, cy + 70
            mx = max([v for v in hist if v >= 0] or [1])
            bw = (sx1 - sx0) / 60
            for j, v in enumerate(hist):
                x = sx0 + (60 - len(hist) + j) * bw
                if v < 0:
                    d.rectangle([x, sy - 16, x + bw - 1, sy], fill=0)
                    d.rectangle([x + 1, sy - 15, x + bw - 2, sy - 1], fill=255)
                else:
                    hh = 4 + 12 * v / mx
                    d.rectangle([x, sy - hh, x + bw - 1, sy], fill=110)
        d.line([x0, y0 + rowh - 6, x1, y0 + rowh - 6], fill=220, width=1)
    tx(c, (M, H - 60), "Checks a TCP port every minute  ·  hosts: [homelab] in config.toml", "regular", 15, 100,
       maxw=W - 2 * M)


# ======================================================================= 23. now playing (Spotify)

GRAYS16 = Image.new("P", (1, 1))
GRAYS16.putpalette([v for i in range(16) for v in (i * 17,) * 3] + [0] * (768 - 48))


def music_note(d, cx, cy, s, fill=0) -> None:
    """Two beamed eighth notes, about s wide."""
    for hx in (cx - s * 0.32, cx + s * 0.22):
        d.ellipse([hx - s * 0.2, cy + s * 0.18, hx + s * 0.12, cy + s * 0.42], fill=fill)
        d.rectangle([hx + s * 0.06, cy - s * 0.42, hx + s * 0.12, cy + s * 0.3], fill=fill)
    d.polygon([(cx - s * 0.26, cy - s * 0.42), (cx + s * 0.34, cy - s * 0.5), (cx + s * 0.34, cy - s * 0.36),
               (cx - s * 0.26, cy - s * 0.28)], fill=fill)


def cover(c: Ctx, url: str | None, x0: float, y0: float, size: int) -> None:
    """Album art, dithered to the panel's 16 grays (pre-inverted in dark mode so it stays a positive)."""
    x0, y0 = int(x0), int(y0)
    img, _ = safe(spotify_art, url) if url else (None, None)
    if img is None:
        c.d.rectangle([x0, y0, x0 + size, y0 + size], fill=225)
        music_note(c.d, x0 + size / 2, y0 + size / 2, size * 0.5, 120)
        return
    img = ImageOps.autocontrast(img.resize((size, size), Image.LANCZOS), cutoff=1)
    img = img.convert("RGB").quantize(palette=GRAYS16, dither=Image.Dither.FLOYDSTEINBERG).convert("L")
    if is_dark(c.s, c.wx, c.now):
        img = ImageOps.invert(img)
    c.d._image.paste(img, (x0, y0))
    c.d.rectangle([x0, y0, x0 + size, y0 + size], outline=0, width=2)


def mmss(ms: int) -> str:
    sec = max(0, int(ms // 1000))
    h, rem = divmod(sec, 3600)
    return f"{h}:{rem // 60:02}:{rem % 60:02}" if h else f"{rem // 60}:{rem % 60:02}"


def text_block(c: Ctx, text: str, kind: str, sizes, x0, x1, y, max_lines: int, fill=0, lh=1.22) -> float:
    """Wrap text into at most max_lines, shrinking through sizes until it fits; returns the next baseline."""
    for size in sizes:
        f = font(kind, size)
        if len(wrap(c.d, text, f, x1 - x0)) <= max_lines:
            break
    lines = wrap(c.d, text, f, x1 - x0, max_lines)
    for i, line in enumerate(lines):
        c.d.text((x0, y + i * f.size * lh), line, font=f, fill=fill, anchor="ls")
    return y + len(lines) * f.size * lh


def play_glyph(d, cx, cy, r, playing: bool, fill=0) -> None:
    if playing:
        d.polygon([(cx - r * 0.6, cy - r), (cx - r * 0.6, cy + r), (cx + r, cy)], fill=fill)
    else:
        d.rectangle([cx - r * 0.8, cy - r, cx - r * 0.25, cy + r], fill=fill)
        d.rectangle([cx + r * 0.25, cy - r, cx + r * 0.8, cy + r], fill=fill)


def screen_spotify(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    if not spotify_ready(c.cfg):
        title(c, "Now playing", "Spotify")
        steps = ["Connect Spotify (once):",
                 "1. developer.spotify.com/dashboard: create an app (Web API), redirect URI "
                 "http://127.0.0.1:8888/callback",
                 "2. Put its client_id and client_secret under [spotify] in config.toml",
                 "3. On the renderer, as root: kdash spotify-auth, open the link, "
                 "log in, paste back the address you land on"]
        y = 120
        for i, st in enumerate(steps):
            y = text_block(c, st, "bold" if i == 0 else "regular", (24, 22, 20), M, W - M, y, 4) + 18
        return
    if c.ui.get("splist") is not None:
        _spotify_playlists(c, c.ui["splist"])
        return
    p, err = safe(get_spotify, c.cfg)
    tr = (p or {}).get("track")
    if not tr:
        title(c, "Now playing", "Spotify")
        music_note(d, W / 2, H * 0.38, 160)
        tx(c, (W / 2, H * 0.38 + 150), "Nothing playing", "bold", 40, anchor="ms")
        tx(c, (W / 2, H * 0.38 + 195), f"Spotify: {err}" if err else "Start something on any device",
           "regular", 22, 90, "ms", maxw=W - 2 * M)
        return
    active, playing = p["active"], p["playing"]
    where = f"on {p['device']}" if active and p.get("device") else ("Not playing" if not active else "")
    title(c, "Now playing" if active else "Last played", where)

    pos = p.get("progress", 0) + (int((time.time() - p["t"]) * 1000) if playing else 0)
    dur = tr.get("duration") or 0
    pos = min(pos, dur) if dur else pos

    if c.land:
        size = H - 170
        cover(c, tr.get("art"), M, 78, size)
        x0, x1 = M + size + 28, W - M
        y = text_block(c, tr["title"], "bold", (34, 30, 26, 22), x0, x1, 78 + 34, 4)
        y = text_block(c, tr.get("artists", ""), "regular", (24, 21, 19), x0, x1, y + 10, 2, 40)
        text_block(c, tr.get("album", ""), "serif", (20, 18), x0, x1, y + 6, 2, 100)
        bar_y = 78 + size - 46
    else:
        size = min(W - 2 * M, H - 400)
        x0, x1 = M, W - M
        cover(c, tr.get("art"), (W - size) / 2, 78, size)
        y = text_block(c, tr["title"], "bold", (36, 32, 28, 24), x0, x1, 78 + size + 50, 2)
        tx(c, (x0, y + 4), tr.get("artists", ""), "regular", 24, 40, maxw=x1 - x0)
        tx(c, (x0, y + 34), tr.get("album", ""), "serif", 20, 100, maxw=x1 - x0)
        bar_y = H - 140

    if active and dur:
        d.rounded_rectangle([x0, bar_y, x1, bar_y + 10], radius=5, outline=0, width=2)
        fx = x0 + (x1 - x0) * pos / dur
        if fx > x0 + 4:
            d.rounded_rectangle([x0, bar_y, fx, bar_y + 10], radius=5, fill=0)
        tx(c, (x0, bar_y + 38), mmss(pos), "regular", 18, 60)
        tx(c, (x1, bar_y + 38), mmss(dur), "regular", 18, 60, "rs")
        play_glyph(d, (x0 + x1) / 2, bar_y + 31, 10, playing)
    elif not active:
        tx(c, (x0, bar_y + 20), "Nothing is playing right now", "regular", 20, 90, maxw=x1 - x0)
    bits = []
    if active:
        if p.get("shuffle"):
            bits.append("Shuffle")
        if p.get("repeat") in ("context", "track"):
            bits.append("Repeat one" if p["repeat"] == "track" else "Repeat")
        if p.get("volume") is not None:
            bits.append(f"Volume {p['volume']}%")
    status = "  ·  ".join(bits)
    sw = 0
    if status and c.land:
        sw = d.textlength(status, font=font("regular", 15)) + 24
        tx(c, (W - M, H - 58), status, "regular", 15, 60, "rs")
    elif status:                                     # portrait: its own row under the times
        tx(c, (W / 2, bar_y + 64), status, "regular", 15, 60, "ms")
    tx(c, (M, H - 58), "press: play/pause  ·  up/down: prev/next  ·  Keyboard: playlists", "regular", 14, 110,
       maxw=W - 2 * M - sw)


PL_ROW = 58


def _spotify_playlists(c: Ctx, st: dict) -> None:
    W, H, d = c.W, c.H, c.d
    pls, err = safe(spotify_playlists, c.cfg)
    title(c, "Playlists", "Spotify")
    if not pls:
        if (err and "allowed" in err) or not spotify_has_scope("playlist-read-private"):
            y = text_block(c, "Playlists need one more Spotify permission", "bold", (26, 22), M, W - M, 130, 3)
            text_block(c, "On the renderer, as root, run kdash spotify-auth again: open the link, approve, "
                          "and paste back the address you land on.", "regular", (21, 19), M, W - M, y + 20, 6, 60)
        else:
            text_block(c, f"Couldn't load playlists: {err}" if err else "No playlists on this account",
                       "regular", (22, 20), M, W - M, 130, 4)
        tx(c, (W // 2, H - 60), "Back: close", "regular", 15, 110, "ms")
        return
    top = 82
    per = max(1, (H - top - 100) // PL_ROW)
    n = len(pls)
    sel = max(0, min(st.get("sel", 0), n - 1))
    pg = sel // per
    pages = (n + per - 1) // per
    for i, pl in enumerate(pls[pg * per:(pg + 1) * per]):
        y = top + i * PL_ROW
        idx = pg * per + i
        if idx == sel:
            d.rounded_rectangle([M - 10, y, W - M + 6, y + PL_ROW - 6], radius=8, outline=0, width=3)
            d.rectangle([M - 10, y + 6, M - 4, y + PL_ROW - 12], fill=0)
        tx(c, (M + 6, y + 26), pl["name"], "bold", 22, maxw=W - 2 * M - 20)
        sub = "  ·  ".join(x for x in [pl.get("owner") or "", f"{pl['tracks']} songs" if pl.get("tracks") else ""] if x)
        if sub:
            tx(c, (M + 6, y + 46), sub, "regular", 15, 100, maxw=W - 2 * M - 20)
    if pages > 1:
        sx, sy0, sy1 = W - 12, top, top + per * PL_ROW - 6
        d.line([sx, sy0, sx, sy1], fill=200, width=2)
        d.rounded_rectangle([sx - 4, sy0 + (sy1 - sy0) * pg / pages, sx + 4, sy0 + (sy1 - sy0) * (pg + 1) / pages],
                            radius=4, fill=0)
    note = "" if spotify_has_scope("playlist-read-private") else "  ·  public only"
    tx(c, (W // 2, H - 60), f"{sel + 1} of {n}{note}  ·  press: play  ·  left/right: page  ·  Back: close",
       "regular", 15, 110, "ms", maxw=W - 2 * M)
    st["per"] = per


def keys_spotify(key, ui, s, cfg) -> bool:
    st = ui.get("splist")
    if st is not None:                              # ---- playlist picker
        pls, _ = safe(spotify_playlists, cfg)
        n = len(pls or [])
        per = st.get("per", 8)
        if key in ("up", "down") and n:
            st["sel"] = max(0, min(n - 1, st.get("sel", 0) + (1 if key == "down" else -1)))
        elif key in ("left", "right") and n:
            st["sel"] = max(0, min(n - 1, (st.get("sel", 0) // per + (1 if key == "right" else -1)) * per))
        elif key == "select" and n:
            ui["toast"] = spotify_play(cfg, pls[min(st.get("sel", 0), n - 1)]["uri"])
            ui["splist"] = None
        elif key in ("back", "kbd", "select"):
            ui["splist"] = None
        else:
            ui["splist"] = None
            return False
        return True
    if key == "kbd" and spotify_ready(cfg):
        ui["splist"] = {"sel": 0}
        return True
    if key not in ("select", "up", "down") or not spotify_ready(cfg):
        return False
    if key == "select":
        p, _ = safe(get_spotify, cfg)
        act = "pause" if p and p.get("playing") else "play"
    else:
        act = "previous" if key == "up" else "next"
    ui["toast"] = spotify_control(cfg, act)
    return True


# ======================================================================= 24. stocks

CUR = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CAD": "C$", "AUD": "A$"}


def money(v: float | None, cur: str = "USD", sign: bool = False) -> str:
    if v is None:
        return "–"
    a = abs(v)
    s = f"{a:,.0f}" if a >= 100000 else f"{a:,.2f}" if a >= 1 else f"{a:.4f}"
    pre = ("+" if v >= 0 else "−") if sign else ("−" if v < 0 else "")
    sym = CUR.get(cur, "")
    return f"{pre}{sym}{s}" + ("" if sym or not cur else f" {cur}")


def stock_change(q: dict) -> tuple[float | None, float | None]:
    if q.get("prev") in (None, 0) or q.get("price") is None:
        return None, None
    ch = q["price"] - q["prev"]
    return ch, ch / q["prev"] * 100


def updown(d, x, y, r, up: bool, fill=0) -> None:
    """A small up (filled) or down (outlined) triangle centred on (x, y)."""
    if up:
        d.polygon([(x - r, y + r * 0.8), (x + r, y + r * 0.8), (x, y - r * 0.9)], fill=fill)
    else:
        d.polygon([(x - r, y - r * 0.8), (x + r, y - r * 0.8), (x, y + r * 0.9)], outline=fill, width=2)


def stock_chart(d, pts, x0, y0, x1, y1, prev=None, width=2, area=False) -> tuple[float, float] | None:
    """Close prices over time in the box; a dotted line marks prev (the close before the range).
    Returns (lo, hi) of the drawn scale."""
    vals = [v for _, v in pts]
    if len(vals) < 2:
        return None
    lo, hi = min(vals + ([prev] if prev else [])), max(vals + ([prev] if prev else []))
    if hi - lo < 1e-9:
        hi, lo = hi + 1, lo - 1
    pad = (hi - lo) * 0.06
    lo, hi = lo - pad, hi + pad
    t0, t1 = pts[0][0], pts[-1][0]
    span = (t1 - t0) or 1
    # evenly spaced by index: gaps (nights, weekends) don't leave flat stretches
    xy = [(x0 + (x1 - x0) * i / (len(vals) - 1), y1 - (y1 - y0) * (v - lo) / (hi - lo)) for i, v in enumerate(vals)]
    if area:
        d.polygon(xy + [(x1, y1), (x0, y1)], fill=215)
    if prev:
        py = y1 - (y1 - y0) * (prev - lo) / (hi - lo)
        for x in range(int(x0), int(x1), 8):
            d.line([x, py, min(x + 3, x1), py], fill=110, width=1)
    d.line(xy, fill=0, width=width, joint="curve")
    return lo, hi


def _stock_row(c: Ctx, q: dict, x0, y0, x1, h, selected: bool) -> None:
    d = c.d
    if selected:
        d.rounded_rectangle([x0 - 12, y0 + 2, x1 + 12, y0 + h - 4], radius=10, outline=0, width=3)
    w = x1 - x0
    lw, rw = w * (0.30 if c.land else 0.31), w * 0.33
    cy = y0 + h / 2
    tx(c, (x0, cy - 2), q["symbol"], "bold", 28 if h > 70 else 24, maxw=lw - 8)
    if q.get("error"):
        tx(c, (x0, cy + 22), q["error"], "regular", 15, 90, maxw=w)
        return
    nf = font("regular", 15)
    d.text((x0, cy + 22), (wrap(d, q.get("name", ""), nf, lw - 8, 1) or [""])[0], font=nf, fill=90, anchor="ls")
    ch, pct = stock_change(q)
    stock_chart(d, q.get("points") or [], x0 + lw, y0 + 14, x1 - rw - 10, y0 + h - 18, q.get("prev"), 2)
    tx(c, (x1, cy - 2), money(q["price"], q.get("currency", "USD")), "bold", 26 if h > 70 else 22, anchor="rs",
       maxw=rw)
    if pct is not None:
        label = f"{money(ch, q.get('currency', 'USD'), True)}  {pct:+.2f}%"
        if d.textlength(label, font=font("regular", 17)) > rw - 24:
            label = f"{pct:+.2f}%"
        f = fit(d, label, "regular", rw - 24, 17)
        d.text((x1, cy + 22), label, font=f, fill=0, anchor="rs")
        updown(d, x1 - d.textlength(label, font=f) - 12, cy + 16, 7, ch >= 0)


def _stocks_status(qs: list[dict], now: datetime, s: dict) -> str:
    eq = [q for q in qs if not q.get("error") and q.get("type") != "CRYPTOCURRENCY"]
    if not eq:
        return f"Updated {short_time(now, s['clock24'])}"
    return ("Market open" if any(market_open(q) for q in eq) else "Market closed") + \
        f"  ·  {short_time(now, s['clock24'])}"


def stock_cols(land: bool, n: int) -> tuple[int, int]:
    """(columns, rows per column) of the Stocks list: two columns only in landscape with more than 6."""
    cols = 2 if land and n > 6 else 1
    return cols, -(-n // cols)


def screen_stocks(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    syms = c.s["stocks"]
    st = c.ui.get("stk") or {}
    if not syms:
        title(c, "Stocks")
        tx(c, (M, 130), "No stocks picked: Menu ▸ Settings ▸ Stocks", "regular", 24, 60, maxw=W - 2 * M)
        return
    sel = min(st.get("sel", 0), len(syms) - 1)
    if st.get("open"):
        _stock_detail(c, syms[sel], st.get("rng", 0), sel, len(syms))
        return
    qs = get_stocks(syms)
    title(c, "Stocks", _stocks_status(qs, c.now, c.s))
    top, bottom = 76, H - 84
    cols, per = stock_cols(c.land, len(qs))
    h = min(112, (bottom - top) / per)
    cw = (W - 2 * M - 40 * (cols - 1)) / cols
    for i, q in enumerate(qs):
        k, r = divmod(i, per)
        x0 = M + k * (cw + 40)
        y0 = top + r * h
        _stock_row(c, q, x0, y0, x0 + cw, h, i == sel)
        if r < per - 1:
            d.line([x0, y0 + h - 1, x0 + cw, y0 + h - 1], fill=215, width=1)
    tx(c, (W // 2, H - 60), ("5-way: pick" if cols > 1 else "up/down: pick")
       + "  ·  press: chart  ·  Menu ▸ Settings ▸ Stocks to edit the list",
       "regular", 15, 110, "ms", maxw=W - 2 * M)


def _time_label(t: float, rng: str) -> str:
    dt = datetime.fromtimestamp(t)
    if rng == "1d":
        return dt.strftime("%I:%M %p").lstrip("0")
    if rng == "5d":
        return dt.strftime("%a")
    if rng in ("1mo", "6mo"):
        return f"{dt:%b} {dt.day}"
    return dt.strftime("%b %Y")


def _stock_detail(c: Ctx, sym: str, ri: int, sel: int, n: int) -> None:
    W, H, d = c.W, c.H, c.d
    rng, _, rlabel = STOCK_RANGES[ri % len(STOCK_RANGES)]
    q, err = safe(get_stock, sym, rng)
    day, _ = safe(get_stock, sym, "1d") if rng != "1d" else (q, None)
    title(c, sym, f"{sel + 1} of {n}")
    if not q:
        tx(c, (M, 130), f"Couldn't load {sym}: {err}", "regular", 22, 60, maxw=W - 2 * M)
        return
    cur = q.get("currency", "USD")
    base = day or q
    ch, pct = stock_change(base)
    rch = q["price"] - q["prev"] if q.get("prev") else None
    rpct = rch / q["prev"] * 100 if rch is not None else None
    tx(c, (M, 84), q.get("name", ""), "regular", 20, 70, maxw=W - 2 * M)
    tx(c, (M, 150), money(q["price"], cur), "bold", 60, maxw=W * 0.55)
    if pct is not None:
        label = f"{money(ch, cur, True)}  ({pct:+.2f}%) today"
        updown(d, M + 9, 182, 9, ch >= 0)
        tx(c, (M + 26, 190), label, "bold", 22, maxw=W - 2 * M - 26)
    if rng != "1d" and rpct is not None:
        tx(c, (M + 26, 216), f"{money(rch, cur, True)}  ({rpct:+.2f}%) over {rlabel}", "regular", 18, 70,
           maxw=W - 2 * M - 26)
    # range tabs
    tabs = [r[0].upper().replace("MO", "M") for r in STOCK_RANGES]
    tw = 64 if not c.land else 58
    tx0 = W - M - tw * len(tabs) if c.land else M
    ty = 108 if c.land else 240
    for i, t in enumerate(tabs):
        x = tx0 + i * tw
        on = i == ri % len(STOCK_RANGES)
        d.rounded_rectangle([x + 3, ty, x + tw - 3, ty + 34], radius=8, fill=0 if on else 255, outline=0, width=2)
        tx(c, (x + tw / 2, ty + 17), t, "bold", 18, 255 if on else 0, "mm")
    # chart with price labels on the right and times underneath
    cx0, cy0 = M, (236 if c.land else 300)
    cx1, cy1 = W - M - 78, H - (190 if c.land else 250)
    scale = stock_chart(d, q.get("points") or [], cx0, cy0, cx1, cy1, q.get("prev"), 3, area=True)
    d.line([cx0, cy1, cx1, cy1], fill=0, width=1)
    if scale:
        lo, hi = scale
        for f in (0, 0.5, 1):
            v = lo + (hi - lo) * f
            y = cy1 - (cy1 - cy0) * f
            d.line([cx1, y, cx1 + 6, y], fill=0, width=1)
            tx(c, (cx1 + 10, y + 6), money(v, cur), "regular", 15, 60, maxw=72)
        pts = q["points"]
        tx(c, (cx0, cy1 + 22), _time_label(pts[0][0], rng), "regular", 15, 70)
        tx(c, (cx1, cy1 + 22), _time_label(pts[-1][0], rng), "regular", 15, 70, "rs")
        if q.get("prev"):
            tx(c, ((cx0 + cx1) / 2, cy1 + 22), "···· " + ("previous close" if rng == "1d" else f"start of {rlabel}"),
               "regular", 14, 110, "ms")
    else:
        tx(c, (cx0, (cy0 + cy1) / 2), "No chart data for this range", "regular", 20, 90)
    # stats
    b = day or q
    stats = [("Day range", f"{money(b.get('day_low'), cur)} – {money(b.get('day_high'), cur)}"),
             ("52 weeks", f"{money(b.get('low52'), cur)} – {money(b.get('high52'), cur)}"),
             ("Prev. close", money(b.get("prev"), cur)),
             ("Volume", f"{b['volume']:,}" if b.get("volume") else "–")]
    sy = cy1 + (52 if c.land else 58)
    sw = (W - 2 * M) / (4 if c.land else 2)
    for i, (k, v) in enumerate(stats):
        col, row = (i, 0) if c.land else (i % 2, i // 2)
        x, y = M + col * sw, sy + row * 50
        tx(c, (x, y), k, "regular", 15, 100)
        tx(c, (x, y + 24), v, "bold", 19, maxw=sw - 12)
    when = datetime.fromtimestamp(b["time"]) if b.get("time") else None
    info = (f"{b.get('exchange', '')}  ·  market {'open' if market_open(b) else 'closed'}"
            + (f"  ·  as of {short_time(when, c.s['clock24'])}" if when else "") + "  ·  quotes may be delayed")
    tx(c, (W // 2, H - 84), info, "regular", 14, 100, "ms", maxw=W - 2 * M)
    tx(c, (W // 2, H - 60), "left/right: range  ·  up/down: next stock  ·  Back: list", "regular", 15, 110, "ms",
       maxw=W - 2 * M)


def keys_stocks(key, ui, s, cfg) -> bool:
    n = len(s["stocks"])
    st = ui.setdefault("stk", {"sel": 0, "open": False, "rng": 0})
    if not n:
        return False
    st["sel"] = min(st.get("sel", 0), n - 1)
    if st.get("open"):
        if key in ("left", "right"):
            st["rng"] = (st.get("rng", 0) + (1 if key == "right" else -1)) % len(STOCK_RANGES)
        elif key in ("up", "down"):
            st["sel"] = (st["sel"] + (1 if key == "down" else -1)) % n
        elif key in ("back", "select"):
            st["open"] = False
        else:
            st["open"] = False                  # leaving the screen: come back to the list
            return False
        return True
    cols, per = stock_cols(s["orientation"] != "portrait", n)
    col = st["sel"] // per
    if key in ("up", "down"):
        st["sel"] = (st["sel"] + (1 if key == "down" else -1)) % n
    elif key == "select":
        st.update(open=True, rng=0)
    elif key == "right" and col < cols - 1:      # into the right column, same row (or its last stock)
        st["sel"] = min(st["sel"] + per, n - 1)
    elif key == "left" and col > 0:              # back to the left column, same row
        st["sel"] -= per
    else:
        return False                             # left column + left / right column + right: switch screens
    return True


# ======================================================================= sleep screen

def screen_sleep(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    cx, cy = W // 2, H * 0.36
    d.ellipse([cx - 60, cy - 60, cx + 60, cy + 60], fill=0)                   # crescent moon
    d.ellipse([cx - 25, cy - 80, cx + 85, cy + 30], fill=255)
    tx(c, (cx, cy + 130), "Sleeping", "bold", 52, anchor="ms")
    if c.ui.get("quiet_sleep") and c.s.get("quiet"):
        tx(c, (cx, cy + 175), f"Quiet hours until {quiet_end(c.s, c.s['clock24'])}", "regular", 24, 90, "ms")
        tx(c, (cx, cy + 250), "Press any button to wake", "regular", 26, anchor="ms")
        tx(c, (cx, cy + 285), f"(it sleeps again after {QUIET_IDLE} min)", "regular", 18, 110, "ms")
    else:
        tx(c, (cx, cy + 175), f"since {short_time(c.now, c.s['clock24'])}, {c.now:%a %b} {c.now.day}", "regular", 24, 90, "ms")
        tx(c, (cx, cy + 250), "Press any button to wake", "regular", 26, anchor="ms")
    power = read_json("kindle.json", {})
    if c.battery:
        tx(c, (cx, H - 40), f"Battery {c.battery}%" + ("  ·  charging" if power.get("plugged") else ""), "regular", 18,
           110, "ms")


# ======================================================================= 25. tasks (Todontist)

TASK_ROW = 70


def screen_tasks(c: Ctx) -> None:
    W, H, d = c.W, c.H, c.d
    flt = c.cfg["todontist"].get("filter", "today | overdue")
    if not todontist_ready(c.cfg):
        title(c, "Tasks")
        msg = ("Connect Todontist in config.toml on the renderer:  [todontist]  url = \"http://todontist:8787\"  "
               "token = \"tdt_…\" (Todontist: Settings → Integrations → API tokens). Optional: "
               "filter = \"today | overdue\".")
        f = font("regular", 22)
        for i, line in enumerate(wrap(d, msg, f, W - 2 * M, 14)):
            d.text((M, 110 + i * 32), line, font=f, fill=40, anchor="ls")
        return
    tasks, err = safe(get_tasks, c.cfg)
    late = sum(1 for t in tasks or [] if task_due(t, c.now)[1])
    title(c, "Tasks", (f"{len(tasks)} open" + (f" · {late} late" if late else "")) if tasks is not None else "")
    if tasks is None:
        f = font("regular", 22)
        for i, line in enumerate(wrap(d, f"Todontist unavailable: {err}", f, W - 2 * M, 4)):
            d.text((M, 110 + i * 32), line, font=f, fill=40, anchor="ls")
        return
    if not tasks:
        tx(c, (W // 2, H // 2 - 40), "All clear", "bold", 44, anchor="ms")
        tx(c, (W // 2, H // 2), f"Nothing matches \u201c{flt}\u201d.", "regular", 22, 90, "ms", maxw=W - 2 * M)
        return
    top, bottom = 80, H - 70
    per = max(1, int((bottom - top) // TASK_ROW))
    sel = min(c.ui.get("tsel", 0), len(tasks) - 1)
    first = (sel // per) * per
    for i, t in enumerate(tasks[first:first + per]):
        y = top + i * TASK_ROW
        on = first + i == sel
        if on:
            d.rounded_rectangle([M - 10, y + 4, W - M + 10, y + TASK_ROW - 4], radius=10, outline=0, width=4)
        cy = y + TASK_ROW / 2
        box = [M + 4, cy - 15, M + 34, cy + 15]
        if t["priority"] == 1:
            d.rectangle(box, outline=0, width=5)
        else:
            d.rectangle(box, outline=0 if t["priority"] < 4 else 90, width=3 if t["priority"] < 4 else 2)
        x = M + 52
        lab, late = task_due(t, c.now, c.s["clock24"])
        meta = [m for m in [lab + (" ↻" if t["recurring"] else "") if lab else "",
                            ("#" + t["project"]) if t["project"] and t["project"] != "Inbox" else "",
                            " ".join("@" + l for l in t["labels"][:2])] if m]
        tx(c, (x, cy - 2), t["content"], "bold" if on or t["priority"] == 1 else "regular", 26,
           maxw=W - M - x - (90 if late else 0))
        if late:
            tx(c, (W - M, cy - 2), "OVERDUE", "bold", 15, 0, "rs")
        if meta:
            tx(c, (x, cy + 24), "  ·  ".join(meta), "regular", 16, 0 if late else 100, maxw=W - M - x)
    pages = (len(tasks) + per - 1) // per
    hint = "Up/down: pick  ·  press: complete"
    if pages > 1:
        hint += f"  ·  page {sel // per + 1} of {pages}"
    tx(c, (M, H - 60), hint + f"  ·  filter: {flt}", "regular", 15, 100, maxw=W - 2 * M)


def keys_tasks(key, ui, s, cfg) -> bool:
    if key not in ("up", "down", "select") or not todontist_ready(cfg):
        return False
    tasks, _ = safe(get_tasks, cfg)
    if not tasks:
        return key == "select"
    sel = min(ui.get("tsel", 0), len(tasks) - 1)
    if key == "up":
        sel = (sel - 1) % len(tasks)
    elif key == "down":
        sel = (sel + 1) % len(tasks)
    else:
        ui["toast"] = complete_task(cfg, tasks[sel])
        sel = max(0, min(sel, len(tasks) - 2))
    ui["tsel"] = sel
    return True


# ======================================================================= registry

# id, title, draw, key handler (None = 5-way left/right switch screens, up/down do nothing)
SCREENS = [
    ("home", "Home", screen_home, None),
    ("clock", "Big clock", screen_clock, None),
    ("analog", "Analog clock", screen_analog, None),
    ("wordclock", "Word clock", screen_wordclock, None),
    ("flipclock", "Flip clock", screen_flipclock, None),
    ("poster", "Poster", screen_poster, None),
    ("weather", "Weather", screen_weather, None),
    ("wxart", "Weather art", screen_wxart, None),
    ("rain", "Rain, next 2 h", screen_rain, None),
    ("airsun", "Air & sun", screen_airsun, None),
    ("calendar", "Calendar", screen_calendar, None),
    ("agenda", "Agenda", screen_agenda, None),
    ("year", "Year progress", screen_year, None),
    ("timers", "Timers", screen_timers, keys_timers),
    ("pomodoro", "Focus (pomodoro)", screen_pomodoro, keys_pomodoro),
    ("habits", "Habits", screen_habits, keys_habits),
    ("tally", "Tally", screen_tally, keys_tally),
    ("board", "Message board", screen_board, keys_board),
    ("world", "World clocks", screen_world, None),
    ("onthisday", "On this day", screen_onthisday, None),
    ("news", "Headlines", screen_news, keys_news),
    ("homelab", "Homelab", screen_homelab, None),
    ("spotify", "Now playing", screen_spotify, keys_spotify),
    ("stocks", "Stocks", screen_stocks, keys_stocks),
    ("tasks", "Tasks", screen_tasks, keys_tasks),
]
SCREEN_IDS = [s[0] for s in SCREENS]
SCREEN_BY_ID = {s[0]: s for s in SCREENS}
