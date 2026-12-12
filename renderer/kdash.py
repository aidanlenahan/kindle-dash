#!/usr/bin/env python3
"""kindle-dash: dashboard screens for a jailbroken Kindle 4, with button navigation.

Commands:
  kdash.py serve                 run the key server, minute scheduler and watchers (the systemd service)
  kdash.py render OUT.png [SCREEN] [menu|zip|browse] [land]   render one frame to a file (no Kindle needed)
  kdash.py timer add NAME DUR    start a timer, e.g. `timer add Laundry 45m`, `timer add Tea 4m30s`
  kdash.py timer list
  kdash.py timer clear [NAME]    remove timers with that name, or all of them
  kdash.py spotify-auth          connect Spotify once for the Now playing screen (needs [spotify] in config.toml)

The Kindle runs kindle/keys.sh, which turns button presses into GET /key?k=NAME requests.
Each request returns the new frame as a PNG (headers say partial/full refresh, or an action).
Every minute the scheduler pushes the current frame over SSH (clock, weather and timers move on).

Modules: kdcore.py (config, state, data sources), kdscreens.py (all screens, portrait + landscape),
this file (menu, screen browser, keys, rendering, Kindle push, HTTP server).
Config: $KDASH_HOME/config.toml (defaults). Settings changed on the Kindle: state/settings.json.
"""
from __future__ import annotations

import io
import shlex
import subprocess
import tarfile
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from PIL import Image, ImageDraw, ImageOps

from kdcore import (HOME, LOCK, MAX_TIMERS, ORIENT_LABELS, ORIENTATIONS, PRESET_CHOICES, PRESET_MAX, PRESET_MIN,
                    PUSH_LOCK, STOCK_CHOICES, STOCK_MAX, get_stock, SLEEP_CHOICES, SPOTIFY_REDIRECT, SPOTIFY_SCOPES, THEME_LABELS, THEMES, active_timers,
                    add_timer, alert, board_poll, clear_timers, fit, fmt_left, font, get_homelab, get_spotify,
                    get_weather, is_dark, load_config, new_topic, ntfy_send, parse_duration, pomo_tick, read_json,
                    safe, save_setting, settings, short_time, spotify_ready, wrap, spotify_token_request, ui_state,
                    write_json, zip_lookup)
import kdcore
from kdcore import (ARTICLE_SIZES, LOW_BATTERY, QUIET_CHOICES, QUIET_IDLE, age_text, battery_check, in_quiet,
                    quiet_label, stale_sources)
from kdscreens import M, SCREEN_BY_ID, SCREEN_IDS, SCREENS, Ctx, battery_icon, screen_sleep, tx, wifi_icon

def posix_tz() -> str:
    """The renderer's time zone as a POSIX TZ string (last line of the zoneinfo file), for the Kindle."""
    try:
        return Path("/etc/localtime").read_bytes().rstrip(b"\n").rsplit(b"\n", 1)[-1].decode()
    except OSError:
        return "UTC0"


POSIX_TZ = posix_tz()
ALERT_SECONDS = 30     # the timer-done modal stays this long (the flashing takes the first ~5 s)
DOUBLE_HOME = 1.5      # seconds between two Home presses that count as a double-press
PAGE_ROWS = 8          # menu rows per page; longer menus get pages (page buttons flip)
BROWSE_PER_PAGE = 9    # screen browser: 3x3 thumbnails per page
HOME_HINT = "Press Home on your favorite screen to make it the Home button"

# 5-way directions as seen on the rotated screen. "land_left": Kindle turned clockwise, so the
# 5-way sits on the left and pushing it toward the Kindle's top points right on screen.
REMAP = {"land_left": {"up": "right", "right": "down", "down": "left", "left": "up"},
         "land_right": {"up": "left", "left": "down", "down": "right", "right": "up"}}

# Page buttons, as keys.sh names them by where they sit with the Kindle upright (u/l = upper/lower,
# l/r = left/right side). Portrait and landscape with the 5-way on the right: upper = back, lower = forward.
# Landscape with the 5-way on the left: the reverse (upper = forward, lower = back), to match where the
# buttons end up once the Kindle is turned that way.
PAGE_KEYS = {"pg_ul": ("pgback", "pgfwd"), "pg_ur": ("pgback", "pgfwd"),
             "pg_ll": ("pgfwd", "pgback"), "pg_lr": ("pgfwd", "pgback")}


def dims(s: dict) -> tuple[int, int]:
    return (800, 600) if s["orientation"] != "portrait" else (600, 800)


def screen_title(sid: str) -> str:
    return SCREEN_BY_ID.get(sid, SCREENS[0])[1]


# ======================================================================= menu

def sleep_label(minutes: int) -> str:
    return f"after {minutes} min" if minutes else "never"


def menu_tree(s: dict) -> dict:
    zip_label = f"ZIP code: {s['zip'] or 'not set'}" + (f" ({s['place']})" if s.get("place") else "")
    fav = s["home_screen"]
    npre = len(s["presets"])
    return {
        "title": "Menu",
        "items": [
            {"label": "Screens", "sub": {"title": "Screens", "kind": "screens",
                                         "rows": 6 if s["orientation"] == "portrait" else PAGE_ROWS, "items": [
                {"label": "Browse screens", "act": ("browse", None), "hint": "9 at a time  ·  page buttons flip"}] + [
                {"label": title + ("   ★ Home" if sid == fav else ""), "act": ("goto", sid), "hint": HOME_HINT}
                for sid, title, *_ in SCREENS]}},
            {"label": "Start a timer", "sub": {"title": "Start a timer", "items": [
                {"label": f"{m} minute{'s' if m != 1 else ''}", "act": ("timer", m),
                 "hint": f"Up to {MAX_TIMERS} timers at once"} for m in s["presets"]] + [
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
                {"label": f"Orientation: {ORIENT_LABELS[s['orientation']]}", "act": ("orient", None),
                 "hint": "Turn the Kindle to match; the 5-way follows the screen"},
                {"label": f"Full refresh: every {s['full_refresh']} min" if s["full_refresh"] else "Full refresh: off",
                 "act": ("fullrefresh", None)},
                {"label": f"Sleep on battery: {sleep_label(s['sleep_battery'])}", "act": ("sleep", "sleep_battery"),
                 "hint": "Idle time before the sleep screen · any button wakes"},
                {"label": f"Sleep when plugged in: {sleep_label(s['sleep_plugged'])}", "act": ("sleep", "sleep_plugged"),
                 "hint": "Idle time before the sleep screen · any button wakes"},
                {"label": f"Quiet hours: {quiet_label(s['quiet'], s['clock24'])}", "act": ("quiet", None),
                 "hint": f"Sleeps overnight · a button wakes it for {QUIET_IDLE} min"},
                {"label": f"Article text: {s['article_size'].capitalize()}", "act": ("articlesize", None),
                 "hint": "Headlines reading view"},
            ]}] + [{"title": f"Timer presets ({npre} of {PRESET_MAX})", "items": [
                {"label": f"{'☑' if m in s['presets'] else '☐'}  {m} minute{'s' if m != 1 else ''}", "act": ("preset", m),
                 "hint": f"Pick {PRESET_MIN} to {PRESET_MAX}  ·  press to show or hide on the Timers screen"}
                for m in PRESET_CHOICES[i:i + 7]]} for i in range(0, len(PRESET_CHOICES), 7)] + stock_pages(s)}},
            {"label": "Refresh screen", "act": ("refresh", None)},
            {"label": "Sleep now", "act": ("sleepnow", None), "hint": "Sleep screen until a button is pressed"},
            {"label": "Use as a Kindle", "id": "tokindle", "sub": {"title": "Switch to the Kindle UI?", "items": [
                {"label": "No, stay on the dashboard", "act": ("close", None)},
                {"label": "Yes, use as a Kindle", "act": ("kindle", None),
                 "hint": "Double-press Home there to come back to the dashboard"}]},
             "hint": "Shortcut: double-press Home"},
            {"label": "Restart Kindle", "sub": {"title": "Restart the Kindle?", "items": [
                {"label": "No, go back", "act": ("back", None)},
                {"label": "Yes, restart now", "act": ("reboot", None)}]}},
            {"label": "Close menu", "act": ("close", None)},
        ],
    }


def stock_pages(s: dict) -> list[dict]:
    """Settings pages for the Stocks screen: your list (press removes), then picks from a list, plus any ticker."""
    mine, names = s["stocks"], dict(STOCK_CHOICES)
    n = len(mine)
    yours = [{"label": f"☑  {sym}" + (f"   {names[sym]}" if sym in names else ""), "act": ("stock", sym),
              "hint": "Press to remove from the Stocks screen"} for sym in mine]
    picks = [{"label": "Add any ticker…", "act": ("addticker", None),
              "hint": "Spell it with the 5-way, e.g. BRK-B, ^DJI, EURUSD=X"}] + [
        {"label": f"{'☑' if sym in mine else '☐'}  {sym}   {name}", "act": ("stock", sym),
         "hint": f"Up to {STOCK_MAX} stocks  ·  press to add or remove"} for sym, name in STOCK_CHOICES]
    return ([{"title": f"Your stocks ({n} of {STOCK_MAX})", "items": yours or [
                {"label": "No stocks yet: add some on the next pages", "act": ("noop", None)}]}]
            + [{"title": f"Add stocks ({n} of {STOCK_MAX})", "items": picks[i:i + 7]} for i in range(0, len(picks), 7)])


def menu_pages(node: dict) -> list[dict]:
    """A menu node's pages: explicit ("pages") or its "items" cut into PAGE_ROWS chunks."""
    if "pages" in node:
        return node["pages"]
    items = node["items"]
    n = node.get("rows", PAGE_ROWS)
    return [{"title": node["title"], "items": items[i:i + n]} for i in range(0, max(1, len(items)), n)]


def menu_items(node: dict) -> list[dict]:
    return [it for pg in menu_pages(node) for it in pg["items"]]


def menu_page_of(node: dict, sel: int) -> tuple[int, int]:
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


def draw_panel(c: Ctx, title: str, top: float, bottom: float, x0: float = 20, x1: float | None = None) -> None:
    x1 = c.W - 20 if x1 is None else x1
    c.d.rectangle([x0, top, x1, bottom], fill=255, outline=0, width=4)
    c.d.rectangle([x0, top, x1, top + 56], fill=0)
    tx(c, (x0 + 20, top + 40), title, "bold", 28, 255, maxw=x1 - x0 - 60)


def page_indicator(c: Ctx, pi: int, n: int, y: float, x0: float = 20, x1: float | None = None) -> None:
    x1 = c.W - 20 if x1 is None else x1
    mid = (x0 + x1) / 2
    label = f"◀  Page {pi + 1} of {n}  ▶" if x1 - x0 > 450 else f"◀ {pi + 1} of {n} ▶"
    tx(c, (mid - 10 * n, y), label, "bold", 20, anchor="rs")
    for k in range(n):
        cx = mid + 10 + k * 20
        c.d.ellipse([cx - 6, y - 13, cx + 6, y - 1], fill=0 if k == pi else 255, outline=0, width=2)
    if x1 - x0 > 450:
        tx(c, (x1 - 16, y), "page keys", "regular", 15, 110, "rs")


def draw_menu(c: Ctx) -> None:
    node = current_menu(c.ui, c.s)
    pages, sel = menu_pages(node), c.ui["menu"]["sel"]
    pi, first = menu_page_of(node, sel)
    items = pages[pi]["items"]
    paged = len(pages) > 1
    screens = node.get("kind") == "screens"
    row, fsize, top = (46, 24, 24) if c.land else ((44, 24, 16) if screens else (58, 28, 100))
    L, R = 20, (c.W * 0.5 if c.land and screens else c.W - 20)   # landscape Screens: preview on the right
    rows = max(len(pg["items"]) for pg in pages)
    bottom = top + 56 + 14 + row * rows + 62 + (30 if paged else 0)
    draw_panel(c, pages[pi]["title"], top, bottom, L, R)
    y = top + 70
    for i, it in enumerate(items, start=first):
        label = it["label"] + ("  ›" if "sub" in it else "")
        if i == sel:
            c.d.rectangle([L + 10, y, R - 10, y + row - 6], fill=0)
        tx(c, (L + 28, y + (row - 6) / 2), label, "regular", fsize, 255 if i == sel else 0, "lm", maxw=R - L - 90)
        y += row
    hint = items[sel - first].get("hint") or "5-way: move · press: select · Back: up a level"
    if screens and not c.land:
        hint = "Keyboard: bigger preview  ·  " + hint
    tx(c, ((L + R) / 2, bottom - (54 if paged else 24)), hint, "regular", 18 if R - L > 450 else 15, 80, "ms",
       maxw=R - L - 40)
    if paged:
        c.d.line([L + 10, bottom - 42, R - 10, bottom - 42], fill=180, width=1)
        page_indicator(c, pi, len(pages), bottom - 12, L, R)
    if screens:
        act = items[sel - first].get("act") or ("", None)
        if c.land:
            draw_preview(c, act, R + 16, top, c.W - 20, bottom)
        elif c.ui["menu"].get("preview"):
            c.d.rectangle([0, 0, c.W, c.H - 52], fill=255)
            draw_preview(c, act, 20, 20, c.W - 20, c.H - 66, big=True)
        else:                                        # portrait: preview in the lower half
            draw_preview_strip(c, act, 20, bottom + 12, c.W - 20, c.H - 58)


def draw_preview_strip(c: Ctx, act, x0: float, y0: float, x1: float, y1: float) -> None:
    """Portrait Screens menu: the selected screen's thumbnail on the left, its name and keys on the right."""
    d = c.d
    d.rectangle([x0, y0, x1, y1], fill=255, outline=0, width=4)
    sid = act[1] if act[0] == "goto" else None
    th_h = y1 - y0 - 24
    tx0 = x0 + 12
    if sid:
        th = thumb(c.cfg, c.s, c.wx, c.err, sid, c.land, c.battery, c.now)
        tw = int(th.width * th_h / th.height)
        d._image.paste(th.resize((tw, int(th_h)), Image.LANCZOS), (int(tx0), int(y0 + 12)))
        d.rectangle([tx0 - 1, y0 + 11, tx0 + tw, y0 + 12 + th_h], outline=0, width=2)
    else:
        tw = int(th_h * 0.75)
        for k in range(9):                          # a 3x3 grid standing for the screen browser
            r, col = divmod(k, 3)
            gx, gy = tx0 + col * tw / 3, y0 + 12 + r * th_h / 3
            d.rectangle([gx + 4, gy + 4, gx + tw / 3 - 4, gy + th_h / 3 - 4], outline=0, width=2)
    xr, w = tx0 + tw + 22, x1 - (tx0 + tw + 22) - 14
    name = screen_title(sid) if sid else "Browse screens"
    f = font("bold", 30)
    y = y0 + 52
    for line in wrap(d, name, f, w, 2):
        d.text((xr, y), line, font=f, fill=0, anchor="ls")
        y += 36
    if sid and sid == c.s["home_screen"]:
        tx(c, (xr, y), "★ Home button", "regular", 18, 60)
        y += 28
    y += 10
    keys = (["press: open", "Home: make it the Home button", "Keyboard: bigger preview"] if sid
            else ["press: live thumbnails,", "9 at a time"])
    for k in keys:
        tx(c, (xr, y), k, "regular", 17, 90, maxw=w)
        y += 26


def draw_preview(c: Ctx, act, x0: float, y0: float, x1: float, y1: float, big: bool = False) -> None:
    """The selected screen, shrunk into the box (or a note for Browse screens)."""
    d = c.d
    sid = act[1] if act[0] == "goto" else None
    name = screen_title(sid) if sid else "Browse screens"
    draw_panel(c, f"Preview: {name}" if big else name, y0, y1, x0, x1)
    foot = 64 if big else 34
    bx0, by0, bx1, by1 = x0 + 14, y0 + 70, x1 - 14, y1 - foot
    if not sid:
        f = font("regular", 20)
        for i, line in enumerate(wrap(d, "Live thumbnails of every screen, 9 at a time. Press to open.", f,
                                      bx1 - bx0 - 20, 4)):
            d.text(((bx0 + bx1) / 2, by0 + 40 + i * 28), line, font=f, fill=60, anchor="ms")
    else:
        th = thumb(c.cfg, c.s, c.wx, c.err, sid, c.land, c.battery, c.now)
        scale = min((bx1 - bx0) / th.width, (by1 - by0) / th.height)
        tw, thh = int(th.width * scale), int(th.height * scale)
        px, py = int((bx0 + bx1 - tw) / 2), int((by0 + by1 - thh) / 2)
        d._image.paste(th.resize((tw, thh), Image.LANCZOS), (px, py))
        d.rectangle([px - 2, py - 2, px + tw + 1, py + thh + 1], outline=0, width=2)
    note = ("press: open  ·  up/down: next screen  ·  Keyboard or Back: close" if big
            else "press: open  ·  Home: make it the Home button")
    tx(c, ((x0 + x1) / 2, y1 - (24 if big else 12)), note, "regular", 16 if big else 14, 90, "ms", maxw=x1 - x0 - 30)


def draw_zip_editor(c: Ctx) -> None:
    ed, d = c.ui["edit"], c.d
    top = (c.H - 360) / 2
    draw_panel(c, "ZIP code", top, top + 360)
    cw, x0, y0 = 80, (c.W - 5 * 80 - 4 * 12) / 2, top + 100
    for i, ch in enumerate(ed["digits"]):
        x = x0 + i * (cw + 12)
        sel = i == ed["pos"]
        d.rectangle([x, y0, x + cw, y0 + 110], fill=0 if sel else 255, outline=0, width=3)
        d.text((x + cw / 2, y0 + 55), ch, font=font("bold", 70), fill=255 if sel else 0, anchor="mm")
        if sel:
            d.text((x + cw / 2, y0 - 12), "▲", font=font("regular", 22), fill=0, anchor="ms")
            d.text((x + cw / 2, y0 + 140), "▼", font=font("regular", 22), fill=0, anchor="ms")
    msg = ed.get("error") or "Up/down: change digit · left/right: move"
    tx(c, (c.W // 2, top + 295), msg, "bold" if ed.get("error") else "regular", 20, anchor="ms", maxw=c.W - 80)
    tx(c, (c.W // 2, top + 330), "Press: save · Back: cancel", "regular", 20, 80, "ms")


TICKER_LEN = 8
TICKER_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-^="


def draw_ticker_editor(c: Ctx) -> None:
    ed, d = c.ui["edit"], c.d
    top = (c.H - 360) / 2
    draw_panel(c, "Add a ticker", top, top + 360)
    cw, gap = 58, 8
    x0, y0 = (c.W - TICKER_LEN * cw - (TICKER_LEN - 1) * gap) / 2, top + 100
    for i, ch in enumerate(ed["chars"]):
        x = x0 + i * (cw + gap)
        sel = i == ed["pos"]
        d.rectangle([x, y0, x + cw, y0 + 90], fill=0 if sel else 255, outline=0 if (sel or ch != " ") else 170, width=3)
        d.text((x + cw / 2, y0 + 45), ch, font=font("bold", 50), fill=255 if sel else 0, anchor="mm")
        if sel:
            d.text((x + cw / 2, y0 - 12), "▲", font=font("regular", 22), fill=0, anchor="ms")
            d.text((x + cw / 2, y0 + 120), "▼", font=font("regular", 22), fill=0, anchor="ms")
    msg = ed.get("error") or "Up/down: letter · left/right: move · Keyboard: blank"
    tx(c, (c.W // 2, top + 270), msg, "bold" if ed.get("error") else "regular", 20, anchor="ms", maxw=c.W - 80)
    tx(c, (c.W // 2, top + 300), "Yahoo symbols: BRK-B, ^DJI (index), BTC-USD, EURUSD=X", "regular", 16, 100, "ms",
       maxw=c.W - 80)
    tx(c, (c.W // 2, top + 332), "Press: look it up and add · Back: cancel", "regular", 20, 80, "ms")


# ======================================================================= screen browser

THUMBS: dict = {}


def thumb(cfg, s, wx, err, sid, land, battery, now) -> Image.Image:
    key = (sid, now.strftime("%Y%m%d%H%M"), land, s["units"], s["clock24"])
    if key not in THUMBS:
        if len(THUMBS) > 80:
            THUMBS.clear()
        ui = {**ui_state(), "screen": sid, "menu": None, "browse": None, "edit": None}
        THUMBS[key] = draw_screen(cfg, s, wx, err, ui, battery, sid, now)
    return THUMBS[key]


def draw_browse(c: Ctx) -> None:
    d = c.d
    d.rectangle([0, 0, c.W, c.H], fill=255)
    sel = c.ui["browse"]["sel"]
    npages = -(-len(SCREENS) // BROWSE_PER_PAGE)
    pi = sel // BROWSE_PER_PAGE
    tx(c, (M, 46), "Screens", "bold", 32)
    tx(c, (c.W - M, 44), f"★ Home button: {screen_title(c.s['home_screen'])}", "regular", 17, 80, "rs", maxw=c.W / 2)
    top, bottom = 66, c.H - 96
    cw, chh = (c.W - 2 * 20) / 3, (bottom - top) / 3
    for k, (sid, title, *_) in enumerate(SCREENS[pi * BROWSE_PER_PAGE:(pi + 1) * BROWSE_PER_PAGE]):
        i = pi * BROWSE_PER_PAGE + k
        r, col = divmod(k, 3)
        x0, y0 = 20 + col * cw, top + r * chh
        th = thumb(c.cfg, c.s, c.wx, c.err, sid, c.land, c.battery, c.now)
        tw = cw - 24
        th_h = tw * th.height / th.width
        if th_h > chh - 40:
            th_h = chh - 40
            tw = th_h * th.width / th.height
        im = th.resize((int(tw), int(th_h)), Image.LANCZOS)
        tx0 = x0 + (cw - tw) / 2
        d._image.paste(im, (int(tx0), int(y0 + 6)))
        on = i == sel
        d.rectangle([tx0 - 3, y0 + 3, tx0 + tw + 3, y0 + 9 + th_h], outline=0, width=6 if on else 1)
        if on:
            d.rectangle([tx0 - 3, y0 + 9 + th_h, tx0 + tw + 3, y0 + 34 + th_h], fill=0)
        label = title + ("  ★" if sid == c.s["home_screen"] else "")
        tx(c, (x0 + cw / 2, y0 + 28 + th_h), label, "bold" if on else "regular", 17, 255 if on else 0, "ms", maxw=tw)
    tx(c, (c.W // 2, c.H - 60), "5-way: move  ·  press: open  ·  Home: make it the Home button  ·  Back: return",
       "regular", 16, 80, "ms", maxw=c.W - 40)
    page_indicator(c, pi, npages, c.H - 22)


def keys_browse(key, ui, s) -> str:
    """Screen browser keys. Returns the refresh mode."""
    b = ui["browse"]
    n = len(SCREENS)
    sel = b["sel"]
    page0 = sel // BROWSE_PER_PAGE * BROWSE_PER_PAGE
    if key == "left":
        sel = (sel - 1) % n
    elif key == "right":
        sel = (sel + 1) % n
    elif key == "up":
        sel = sel - 3 if sel - 3 >= page0 else sel
    elif key == "down":
        sel = min(n - 1, sel + 3, page0 + BROWSE_PER_PAGE - 1)
    elif key in ("pgfwd", "pgback"):
        npages = -(-n // BROWSE_PER_PAGE)
        p = (sel // BROWSE_PER_PAGE + (1 if key == "pgfwd" else -1)) % npages
        sel = p * BROWSE_PER_PAGE
    elif key == "select":
        ui.update(screen=SCREEN_IDS[sel], browse=None, menu=None)
        return "full"
    elif key == "home":
        save_setting(home_screen=SCREEN_IDS[sel])
        ui["toast"] = f"Home button → {screen_title(SCREEN_IDS[sel])}"
    elif key == "back":
        ui["browse"] = None
        return "full"
    elif key == "menu":
        ui.update(browse=None, menu=None)
        return "full"
    b["sel"] = sel
    return "full" if sel // BROWSE_PER_PAGE != page0 // BROWSE_PER_PAGE else "partial"


# ======================================================================= timer-done alert

def fmt_dur(secs: int) -> str:
    if secs < 60:
        return f"{secs} s"
    h, m = divmod(round(secs / 60), 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def alert_text(fired: list[dict]) -> dict:
    if len(fired) == 1:
        return {"head": "Timer done", "lines": [fired[0]["name"], f"{fmt_dur(fired[0]['secs'])} timer"]}
    return {"head": f"{len(fired)} timers done",
            "lines": [f"{t['name']}  ·  {fmt_dur(t['secs'])}" for t in fired[:4]]}


def draw_alert(c: Ctx) -> None:
    """The modal left over the current screen after the flashing: name, duration, time, Back hint."""
    al = c.ui["alert"]
    n = len(al["lines"])
    h = 190 + 56 * n
    top = (c.H - 60 - h) / 2
    draw_panel(c, al["head"], top, top + h)
    y = top + 110
    for i, line in enumerate(al["lines"]):
        tx(c, (c.W / 2, y), line, "bold" if i == 0 else "regular", 40 if i == 0 else 30, anchor="ms", maxw=c.W - 80)
        y += 56
    tx(c, (c.W / 2, top + h - 50), f"Finished at {al['at']}", "regular", 22, 60, "ms")
    tx(c, (c.W / 2, top + h - 18), "Back: dismiss", "bold", 20, anchor="ms")


def alert_frame(s: dict, al: dict, now: datetime) -> Image.Image:
    """Full-screen flash frame, white on black (its inverse is the other frame)."""
    W, H = dims(s)
    img = Image.new("L", (W, H), 0)
    c = Ctx(ImageDraw.Draw(img), W, H, now, s, None, None, {}, {})
    tx(c, (W / 2, H * 0.2), al["head"].upper(), "bold", 46, 255, "ms", maxw=W - 2 * M)
    y = H * 0.2 + 40
    if len(al["lines"]) == 2 and "·" not in al["lines"][0]:
        tx(c, (W / 2, H * 0.47), al["lines"][0], "bold", 120, 255, "ms", maxw=W - 2 * M)
        tx(c, (W / 2, H * 0.47 + 70), al["lines"][1], "regular", 40, 255, "ms", maxw=W - 2 * M)
    else:
        for line in al["lines"]:
            y += 70
            tx(c, (W / 2, y), line, "bold", 44, 255, "ms", maxw=W - 2 * M)
    c.d.line([M * 2, H - 170, W - M * 2, H - 170], fill=255, width=3)
    tx(c, (W / 2, H - 70), short_time(now, s["clock24"]), "bold", 80, 255, "ms")
    return img


def to_device(img: Image.Image, s: dict) -> Image.Image:
    if s["orientation"] == "land_left":
        return img.rotate(90, expand=True)
    if s["orientation"] == "land_right":
        return img.rotate(-90, expand=True)
    return img


# ======================================================================= render

def page_dots(c: Ctx, idx: int) -> None:
    n = len(SCREENS)
    gap, r = (14, 4) if not c.land else (18, 5)
    x0 = c.W // 2 - (n - 1) * gap // 2
    y = c.H - 36
    for i in range(n):
        x = x0 + i * gap
        rr = r + (1 if i == idx else 0)
        c.d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=0 if i == idx else 255, outline=0, width=1 if i != idx else 2)


def footer(c: Ctx, toast: str | None, stale: list | None = None) -> None:
    """Bottom line: toast or warning on the left; "8:51 AM  [wifi] [battery] 87%" on the right."""
    k = read_json("kindle.json", {})
    plugged = k.get("plugged", False)
    low = bool(c.battery and str(c.battery).isdigit() and int(c.battery) <= LOW_BATTERY and not plugged)
    x, y = c.W - M, c.H - 10
    if c.battery:                            # battery: a bolt while charging, black when low
        shade = 0 if low else 110
        f = tx(c, (x, y), f"{c.battery}%", "bold" if low else "regular", 15, shade, "rs")
        x -= int(c.d.textlength(f"{c.battery}%", font=f)) + 5
        x = battery_icon(c, x, y, c.battery, plugged, shade) - 8
    if k.get("wifi") is not None:
        x = wifi_icon(c, x, y, k["wifi"], 110) - 10
    f = tx(c, (x, y), short_time(c.now, c.s["clock24"]), "regular", 15, 110, "rs")
    x -= int(c.d.textlength(short_time(c.now, c.s["clock24"]), font=f))
    room = x - M - 16
    if toast:
        tx(c, (M, y), toast, "bold", 16, maxw=room)
    elif low:
        tx(c, (M, y), "Battery low: plug in the Kindle", "bold", 15, maxw=room)
    elif stale:
        names = ", ".join(n for n, _ in stale)
        tx(c, (M, y), f"⚠ {names}: can't update ({age_text(stale[0][1])} old)", "bold", 14, 60, maxw=room)


def draw_screen(cfg, s, wx, err, ui, battery, sid, now) -> Image.Image:
    """One screen, logical orientation, no footer/overlays/inversion (also used for thumbnails)."""
    W, H = dims(s)
    img = Image.new("L", (W, H), 255)
    c = Ctx(ImageDraw.Draw(img), W, H, now, s, wx, err, ui, cfg, battery)
    try:
        SCREEN_BY_ID.get(sid, SCREENS[0])[2](c)
    except Exception as e:
        traceback.print_exc()
        tx(c, (M, 140), f"This screen failed: {e}"[:90], "regular", 20, 0, maxw=W - 2 * M)
    return img


class Tracked(dict):
    """The weather dict, noting whether the screen being drawn read it (for the out-of-date warning)."""
    used = False

    def __getitem__(self, k):
        self.used = True
        return super().__getitem__(k)

    def get(self, k, default=None):
        self.used = True
        return super().get(k, default)


def render_logical(cfg: dict, ui: dict, battery: str | None = None) -> Image.Image:
    s = settings(cfg)
    now = datetime.now()
    kdcore.SEEN = {}
    wx, err = safe(get_weather, s)
    wx_seen = kdcore.SEEN.pop("weather", None)
    if wx is not None:
        wx = Tracked(wx)
    W, H = dims(s)
    if ui.get("asleep"):
        img = Image.new("L", (W, H), 255)
        screen_sleep(Ctx(ImageDraw.Draw(img), W, H, now, s, wx, err, ui, cfg, battery))
    else:
        sid = ui["screen"] if ui["screen"] in SCREEN_BY_ID else "home"
        img = draw_screen(cfg, s, wx, err, ui, battery, sid, now)
        seen = dict(kdcore.SEEN or {})
        if wx_seen and getattr(wx, "used", False):
            seen["weather"] = wx_seen
        kdcore.SEEN = None
        c = Ctx(ImageDraw.Draw(img), W, H, now, s, wx, err, ui, cfg, battery)
        page_dots(c, SCREEN_IDS.index(sid))
        footer(c, ui.pop("toast", None), stale_sources(seen))
        if ui.get("edit") and ui["edit"].get("kind") == "ticker":
            draw_ticker_editor(c)
        elif ui.get("edit"):
            draw_zip_editor(c)
        elif ui.get("browse"):
            draw_browse(c)
        elif ui.get("menu"):
            draw_menu(c)
        if ui.get("alert"):
            draw_alert(c)
    kdcore.SEEN = None
    if is_dark(s, wx, now):
        img = ImageOps.invert(img)
    return img


def render(cfg: dict, ui: dict | None = None, battery: str | None = None) -> Image.Image:
    """The frame for the Kindle's 600x800 framebuffer (landscape frames are rotated to match)."""
    ui = ui or ui_state()
    return to_device(render_logical(cfg, ui, battery), settings(cfg))


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ======================================================================= key handling

def go_screen(ui: dict, delta: int) -> None:
    i = SCREEN_IDS.index(ui["screen"]) if ui["screen"] in SCREEN_IDS else 0
    ui["screen"] = SCREEN_IDS[(i + delta) % len(SCREEN_IDS)]


def handle_key(key: str, cfg: dict) -> tuple[dict, str | None, str]:
    """Apply one button press. Returns (ui, action, refresh) where action is None|'kindle'|'reboot'|'takeover'."""
    ui = ui_state()
    s = settings(cfg)
    action, refresh = None, "partial"
    if key in PAGE_KEYS:
        key = PAGE_KEYS[key][s["orientation"] == "land_left"]
    key = REMAP.get(s["orientation"], {}).get(key, key)

    ui["last_key"] = datetime.now().isoformat(timespec="seconds")
    if ui["mode"] == "kindle":
        if key == "resume":
            ui.update(mode="dash", menu=None, edit=None, browse=None, asleep=False)
            action, refresh = "takeover", "full"
        write_json("ui.json", ui)
        return ui, action, refresh

    if ui["asleep"]:                         # ---- sleep screen: the press only wakes it
        ui["asleep"] = False
        write_json("ui.json", ui)
        return ui, None, "full"

    if ui.get("alert") and key == "back":    # ---- timer-done modal
        ui["alert"] = None
        write_json("ui.json", ui)
        return ui, None, "full"

    if key == "home":                        # ---- double-press Home: confirm switching to the Kindle UI
        t = time.time()
        if t - ui.get("last_home", 0) <= DOUBLE_HOME:
            top = menu_tree(s)["items"]
            idx = next(i for i, it in enumerate(top) if it.get("id") == "tokindle")
            ui.update(last_home=0, menu={"path": [idx], "sel": 0}, browse=None, edit=None)
            write_json("ui.json", ui)
            return ui, None, "partial"
        ui["last_home"] = t

    if ui.get("edit") and ui["edit"].get("kind") == "ticker":    # ---- ticker editor
        ed = ui["edit"]
        chars = list(ed["chars"])
        p = ed["pos"]
        if key in ("up", "down"):
            i = TICKER_CHARS.find(chars[p])
            chars[p] = TICKER_CHARS[(i + (1 if key == "up" else -1)) % len(TICKER_CHARS)]
            ed["error"] = None
        elif key in ("left", "right"):
            ed["pos"] = (p + (1 if key == "right" else -1)) % TICKER_LEN
            if key == "right" and chars[ed["pos"]] == " " and chars[p] != " ":
                chars[ed["pos"]] = chars[p]          # start the next letter where the last one was
        elif key == "kbd":
            chars[p] = " "
        elif key == "select":
            sym = "".join(chars).replace(" ", "")
            try:
                if not sym:
                    raise LookupError("spell a ticker first")
                q = get_stock(sym, "1d")
                cur = list(s["stocks"])
                if q["symbol"] not in cur:
                    cur.append(q["symbol"])
                save_setting(stocks=cur[:STOCK_MAX])
                ui["edit"] = None
                ui["toast"] = f"Added {q['symbol']}: {q['name']}"[:60]
                refresh = "full"
            except Exception as e:
                ed["error"] = str(e)[:50]
        elif key in ("back", "menu"):
            ui["edit"] = None
        if ui.get("edit"):
            ed["chars"] = "".join(chars)

    elif ui.get("edit"):                     # ---- ZIP editor
        ed = ui["edit"]
        digits = list(ed["digits"])
        if key in ("up", "down"):
            digits[ed["pos"]] = str((int(digits[ed["pos"]]) + (1 if key == "up" else -1)) % 10)
            ed["error"] = None
        elif key in ("left", "right"):
            ed["pos"] = (ed["pos"] + (1 if key == "right" else -1)) % 5
        elif key == "select":
            try:
                found = zip_lookup("".join(digits))
                save_setting(**found)
                ui["edit"] = None
                ui["toast"] = f"Weather: {found['place']}"
                refresh = "full"
            except Exception as e:
                ed["error"] = str(e)[:50]
        elif key in ("back", "menu"):
            ui["edit"] = None
        ed["digits"] = "".join(digits)

    elif ui.get("browse"):                   # ---- screen browser
        refresh = keys_browse(key, ui, s)

    elif ui.get("menu"):                     # ---- menu
        m = ui["menu"]
        node = current_menu(ui, s)
        items = menu_items(node)
        m["sel"] = min(m["sel"], len(items) - 1)
        if key in ("pgfwd", "pgback"):
            pages = menu_pages(node)
            pi, _ = menu_page_of(node, m["sel"])
            pi = (pi + (1 if key == "pgfwd" else -1)) % len(pages)
            m["sel"] = sum(len(pg["items"]) for pg in pages[:pi])
        elif key == "up":
            m["sel"] = (m["sel"] - 1) % len(items)
        elif key == "down":
            m["sel"] = (m["sel"] + 1) % len(items)
        elif key == "kbd" and node.get("kind") == "screens" and s["orientation"] == "portrait":
            m["preview"] = not m.get("preview")
            refresh = "full"
        elif key == "back" and m.get("preview"):
            m["preview"], refresh = False, "full"
        elif key in ("back", "left"):
            m.pop("preview", None)
            if m["path"]:
                m["sel"] = m["path"].pop()
            else:
                ui["menu"], refresh = None, "full"
        elif key == "home" and node.get("kind") == "screens" and items[m["sel"]]["act"][0] == "goto":
            sid = items[m["sel"]]["act"][1]
            save_setting(home_screen=sid)
            ui["toast"] = f"Home button → {screen_title(sid)}"
        elif key in ("menu", "home"):
            ui["menu"], refresh = None, "full"
            if key == "home":
                ui["screen"] = s["home_screen"]
        elif key in ("select", "right"):
            it = items[m["sel"]]
            if "sub" in it:
                m["path"].append(m["sel"])
                m["sel"] = 0
            elif key == "select":
                refresh, action = menu_action(it["act"], ui, s, cfg, m)

    else:                                    # ---- screens
        sid = ui["screen"] if ui["screen"] in SCREEN_BY_ID else "home"
        handler = SCREEN_BY_ID[sid][3]
        if handler and handler(key, ui, s, cfg):
            pass
        elif key in ("pgfwd", "right"):
            go_screen(ui, 1)
            refresh = "full"
        elif key in ("pgback", "left"):
            go_screen(ui, -1)
            refresh = "full"
        elif key == "menu":
            ui["menu"] = {"path": [], "sel": 0}
        elif key in ("back", "home"):
            if ui["screen"] != s["home_screen"]:
                ui["screen"], refresh = s["home_screen"], "full"
        elif key == "kbd":
            refresh = "full"

    write_json("ui.json", ui)
    return ui, action, refresh


def menu_action(act, ui, s, cfg, m) -> tuple[str, str | None]:
    kind, arg = act
    close, refresh, action = True, "partial", None
    if kind == "goto":
        ui["screen"] = arg
    elif kind == "browse":
        sid = ui["screen"] if ui["screen"] in SCREEN_IDS else "home"
        ui["browse"] = {"sel": SCREEN_IDS.index(sid)}
        close, refresh = False, "full"
    elif kind == "timer":
        ui["toast"] = (f"Timer started: {arg} min" if add_timer(f"{arg} min", timedelta(minutes=arg))
                       else f"{MAX_TIMERS} timers max: stop one first")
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
    elif kind == "orient":
        save_setting(orientation=ORIENTATIONS[(ORIENTATIONS.index(s["orientation"]) + 1) % len(ORIENTATIONS)])
        close, refresh = False, "full"
    elif kind == "fullrefresh":
        opts = [15, 30, 60, 0]
        save_setting(full_refresh=opts[(opts.index(s["full_refresh"]) + 1) % len(opts)] if s["full_refresh"] in opts else 30)
        close = False
    elif kind == "sleep":
        cur = s[arg] if s[arg] in SLEEP_CHOICES else 0
        save_setting(**{arg: SLEEP_CHOICES[(SLEEP_CHOICES.index(cur) + 1) % len(SLEEP_CHOICES)]})
        close = False
    elif kind == "stock":
        cur = list(s["stocks"])
        if arg in cur:
            cur.remove(arg)
            ui["toast"] = f"Removed {arg}"
        elif len(cur) >= STOCK_MAX:
            ui["toast"] = f"{STOCK_MAX} stocks max: remove one first"
        else:
            cur.append(arg)
            ui["toast"] = f"Added {arg}"
        save_setting(stocks=cur)
        close = False
    elif kind == "addticker":
        if len(s["stocks"]) >= STOCK_MAX:
            ui["toast"] = f"{STOCK_MAX} stocks max: remove one first"
            close = False
        else:
            ui["edit"] = {"kind": "ticker", "chars": "A" + " " * (TICKER_LEN - 1), "pos": 0}
    elif kind == "noop":
        close = False
    elif kind == "preset":
        cur = set(s["presets"])
        if arg in cur and len(cur) <= PRESET_MIN:
            ui["toast"] = f"Keep at least {PRESET_MIN} presets"
        elif arg not in cur and len(cur) >= PRESET_MAX:
            ui["toast"] = f"{PRESET_MAX} presets max: untick one first"
        else:
            cur ^= {arg}
            save_setting(presets=sorted(cur))
        close = False
    elif kind == "ntfy":
        if s["ntfy"]:
            save_setting(ntfy=False)
            ui["toast"] = "Timer alerts off"
        else:
            topic = s["ntfy_topic"] or new_topic()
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
    elif kind == "back":
        m["sel"] = m["path"].pop() if m["path"] else 0
        close = False
    elif kind == "kindle":
        ui["mode"], action = "kindle", "kindle"
    elif kind == "reboot":
        action = "reboot"
    elif kind == "sleepnow":                 # stays asleep even with the idle timeout set to never
        ui.update(asleep=True, sleep_now=True, quiet_sleep=False, edit=None, browse=None)
    elif kind == "quiet":
        save_setting(quiet=QUIET_CHOICES[(QUIET_CHOICES.index(s["quiet"]) + 1) % len(QUIET_CHOICES)])
        close = False
    elif kind == "articlesize":
        sizes = list(ARTICLE_SIZES)
        save_setting(article_size=sizes[(sizes.index(s["article_size"]) + 1) % len(sizes)])
        close = False
    if close:
        ui["menu"] = None
        refresh = "full"
    return refresh, action


# ======================================================================= Kindle push

def ssh_cmd(cfg: dict, remote: str) -> list[str]:
    k = cfg["kindle"]
    return ["ssh", "-i", k.get("key", str(HOME / ".ssh" / "kindle")), "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6", "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=5",
            k["host"], remote]


def push(cfg: dict, refresh: str = "partial") -> None:
    """Push the current frame (dash mode), or just make sure the key daemon runs (kindle mode / asleep)."""
    with PUSH_LOCK:
        _push(cfg, refresh)


def _push(cfg: dict, refresh: str) -> None:
    with LOCK:
        ui = ui_state()
        if refresh == "ensure" or ui["mode"] == "kindle":
            res = subprocess.run(ssh_cmd(cfg, show_cmd(cfg, "ensure")), capture_output=True, timeout=30)
            save_power(res.stdout, cfg)
            if b"kdash-redraw" in res.stdout and ui["mode"] == "dash":   # offline clock was up: redraw
                _push(cfg, "full")
            return
        battery = read_json("kindle.json", {}).get("battery")
        data = png_bytes(render(cfg, ui, battery))
        write_json("ui.json", ui)   # toast consumed
    res = subprocess.run(ssh_cmd(cfg, f"cat > /var/tmp/kdash.png && {show_cmd(cfg, refresh)}"),
                         input=data, capture_output=True, timeout=40)
    if res.returncode != 0:
        raise RuntimeError(f"push failed ({res.returncode}): {res.stderr.decode(errors='replace').strip()[-200:]}")
    save_power(res.stdout, cfg)


def show_cmd(cfg: dict, mode: str) -> str:
    """show.sh with the clock settings the Kindle's offline clock needs if the renderer goes away."""
    s = settings(cfg)
    return f"KDASH_TZ={shlex.quote(POSIX_TZ)} KDASH_24={int(s['clock24'])} sh /mnt/us/kdash/show.sh {mode}"


def push_alert(cfg: dict, fired: list[dict], now: datetime) -> None:
    """Timer done: send the flash frames and the frame with the modal in one SSH call; the Kindle flashes."""
    s = settings(cfg)
    with PUSH_LOCK:
        with LOCK:
            ui = ui_state()
            al = ui["alert"]
            a = alert_frame(s, al, now)
            frames = {"kdash-flash-a.png": to_device(a, s), "kdash-flash-b.png": to_device(ImageOps.invert(a), s),
                      "kdash.png": render(cfg, ui, read_json("kindle.json", {}).get("battery"))}
            write_json("ui.json", ui)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name, img in frames.items():
                data = png_bytes(img)
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        res = subprocess.run(ssh_cmd(cfg, f"tar -xf - -C /var/tmp && {show_cmd(cfg, 'flash')}"),
                             input=buf.getvalue(), capture_output=True, timeout=40)
        if res.returncode != 0:
            raise RuntimeError(f"alert push failed: {res.stderr.decode(errors='replace').strip()[-200:]}")
        save_power(res.stdout, cfg)


def save_power(out: bytes, cfg: dict | None = None) -> None:
    """show.sh prints `kdash-power CAPACITY PLUGGED [WIFI-QUALITY]`; keep it for the footer and the screen
    timeout, and send the low-battery alert."""
    for line in out.decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) in (3, 4) and parts[0] == "kdash-power" and parts[1].isdigit():
            plugged = parts[2] == "1"
            write_json("kindle.json", {"battery": parts[1], "plugged": plugged,
                                       "wifi": int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else None,
                                       "seen": datetime.now().isoformat(timespec="seconds")})
            if cfg:
                battery_check(cfg, parts[1], plugged)


def wake(now: datetime, toast: str | None = None) -> None:
    with LOCK:
        ui = ui_state()
        ui.update(asleep=False, last_key=now.isoformat(timespec="seconds"))
        if toast:
            ui["toast"] = toast
        write_json("ui.json", ui)


def watch_loop(cfg: dict) -> None:
    """Every 5 s: finished timers and pomodoro phases (alert + wake + full push); every 30 s: board notes;
    while Now playing is on screen, Spotify every poll_seconds (push when the track or play state changes)."""
    last_board = last_sp = sp_push = 0.0
    sp_sig = None
    while True:
        time.sleep(5)
        try:
            now = datetime.now()
            cfg = load_config()
            s = settings(cfg)
            with LOCK:
                timers, fired = read_json("timers.json", []), []
                for t in timers:
                    end = datetime.fromisoformat(t["end"])
                    if end <= now and not t.get("notified"):
                        t["notified"] = True
                        if (now - end).total_seconds() < 300:   # skip alerts missed long ago (renderer was down)
                            fired.append(t)
                if fired:
                    write_json("timers.json", timers)
            events = []
            for t in fired:
                print(f"{now:%H:%M:%S} timer done: {t['name']}", flush=True)
                start = datetime.fromisoformat(t.get("start", t["end"]))
                alert(cfg, s, "Timer finished", f"{t['name']} timer is done (started {short_time(start, s['clock24'])})")
            if fired:
                for t in fired:
                    t.setdefault("secs", int((datetime.fromisoformat(t["end"]) - datetime.fromisoformat(
                        t.get("start", t["end"]))).total_seconds()))
                with LOCK:
                    ui = ui_state()
                    if ui["mode"] == "dash":
                        ui.update(asleep=False, last_key=now.isoformat(timespec="seconds"),
                                  alert={**alert_text(fired), "at": short_time(now, s["clock24"]),
                                         "until": (now + timedelta(seconds=ALERT_SECONDS)).isoformat(timespec="seconds")})
                        write_json("ui.json", ui)
                if ui["mode"] == "dash":
                    push_alert(cfg, fired, now)
            with LOCK:                                   # the modal clears itself
                ui = ui_state()
                expired = ui.get("alert") and datetime.fromisoformat(ui["alert"]["until"]) <= now
                if expired:
                    ui["alert"] = None
                    write_json("ui.json", ui)
            if expired:
                push(cfg, "full")
            msg = pomo_tick(cfg, now)
            if msg:
                print(f"{now:%H:%M:%S} pomodoro: {msg}", flush=True)
                alert(cfg, s, "Focus timer", msg, "tomato")
                events.append(msg.split(".")[0])
            if time.time() - last_board >= 30:
                last_board = time.time()
                n, _ = safe(board_poll, cfg, s)
                if n:
                    events.append(f"{n} new note{'s' if n > 1 else ''} on the message board")
            if events:
                wake(now, events[-1])
                push(cfg, "full")
            if spotify_ready(cfg) and time.time() - last_sp >= max(5, int(cfg["spotify"].get("poll_seconds", 10))):
                ui = ui_state()
                if (ui["mode"] == "dash" and not ui.get("asleep") and ui["screen"] == "spotify"
                        and not any(ui.get(k) for k in ("menu", "browse", "edit", "alert"))):
                    last_sp = time.time()
                    p, _ = safe(get_spotify, cfg)
                    if p:
                        sig = (p["active"], p["playing"], (p.get("track") or {}).get("id"), p.get("device"),
                               p.get("shuffle"), p.get("repeat"), p.get("volume"))
                        if sp_sig and sig != sp_sig:
                            push(cfg, "full" if sig[2] != sp_sig[2] else "partial")
                            sp_push = time.time()
                        elif p["playing"] and time.time() - sp_push >= 30:   # move the progress bar along
                            push(cfg, "partial")
                            sp_push = time.time()
                        sp_sig = sig
                else:
                    sp_sig = None
        except Exception as e:
            print(f"{datetime.now():%H:%M:%S} watcher: {e}", file=sys.stderr, flush=True)


def minute_loop(cfg: dict) -> None:
    dark_before: bool | None = None
    while True:
        time.sleep(60 - (time.time() % 60) + 0.2)
        cfg = load_config()
        s = settings(cfg)
        now = datetime.now()
        safe(get_homelab, cfg)                  # keep uptime history even when the screen isn't shown
        dark_now = is_dark(s, safe(get_weather, s)[0], now)
        full = (dark_now != dark_before
                or (s["full_refresh"] and (now.hour * 60 + now.minute) % s["full_refresh"] == 0))
        dark_before = dark_now
        with LOCK:
            ui = ui_state()
            plugged = read_json("kindle.json", {}).get("plugged", False)
            timeout = s["sleep_plugged"] if plugged else s["sleep_battery"]
            idle = (now - datetime.fromisoformat(ui["last_key"])).total_seconds()
            mode = "full" if full else "partial"
            quiet = in_quiet(s, now)
            if ui["mode"] == "dash" and ui["asleep"]:
                if ui.get("quiet_sleep") and not quiet:          # quiet hours over: good morning
                    ui.update(asleep=False, quiet_sleep=False, last_key=now.isoformat(timespec="seconds"))
                    mode = "full"
                elif timeout or ui.get("sleep_now") or ui.get("quiet_sleep"):
                    mode = "ensure"
                else:
                    ui["asleep"], mode = False, "full"
            elif ui["mode"] == "dash" and quiet and idle >= QUIET_IDLE * 60:
                ui.update(asleep=True, sleep_now=False, quiet_sleep=True, menu=None, edit=None, browse=None)
                mode = "full"
            elif ui["mode"] == "dash" and timeout and idle >= timeout * 60:
                ui.update(asleep=True, sleep_now=False, quiet_sleep=False, menu=None, edit=None, browse=None)
                mode = "full"
            write_json("ui.json", ui)
        try:
            push(cfg, mode)
        except Exception as e:
            print(f"{now:%H:%M:%S} {e}", file=sys.stderr, flush=True)


# ======================================================================= HTTP server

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
    kindle_ip = cfg["kindle"]["host"].split("@")[-1]
    srv.allowed = set(srv_cfg.get("allow", [kindle_ip, "127.0.0.1"]))  # type: ignore[attr-defined]
    with LOCK:                                   # migrate an old numeric screen index
        ui = ui_state()
        if not isinstance(ui["screen"], str) or ui["screen"] not in SCREEN_IDS:
            old = ["home", "clock", "weather", "timers", "calendar"]
            ui["screen"] = old[ui["screen"]] if isinstance(ui["screen"], int) and ui["screen"] < len(old) else "home"
            write_json("ui.json", ui)
    threading.Thread(target=minute_loop, args=(cfg,), daemon=True).start()
    threading.Thread(target=watch_loop, args=(cfg,), daemon=True).start()
    try:
        push(cfg, "full")
    except Exception as e:
        print(f"initial push: {e}", file=sys.stderr, flush=True)
    print(f"kindle-dash serving on {host}:{port}, allowed {sorted(srv.allowed)}", flush=True)  # type: ignore[attr-defined]
    srv.serve_forever()


# ======================================================================= main

def timers_cmd(args: list[str]) -> None:
    if not args or args[0] == "list":
        for t in active_timers(keep_done_minutes=10**6):
            print(f"{t['name']:<20} {'done' if t['done'] else fmt_left(t['left'])}")
        return
    if args[0] == "add" and len(args) >= 3:
        name, dur = " ".join(args[1:-1]), parse_duration(args[-1])
        if not add_timer(name, dur):
            raise SystemExit(f"{MAX_TIMERS} timers already running")
        print(f"{name}: {fmt_left(dur)}")
        return
    if args[0] == "clear":
        clear_timers(" ".join(args[1:]))
        return
    raise SystemExit(__doc__)


def spotify_auth() -> None:
    """One-time login: print the authorize link, take the redirected address back, store the refresh token."""
    cfg = load_config()
    sp = cfg["spotify"]
    if not (sp.get("client_id") and sp.get("client_secret")):
        raise SystemExit("Add [spotify] client_id and client_secret to config.toml first "
                         "(create an app at https://developer.spotify.com/dashboard).")
    redirect = sp.get("redirect_uri", SPOTIFY_REDIRECT)
    print(f"In the Spotify app's settings, add this Redirect URI: {redirect}\n\nThen open this link and log in:\n")
    print("https://accounts.spotify.com/authorize?" + urlencode({
        "client_id": sp["client_id"], "response_type": "code", "redirect_uri": redirect, "scope": SPOTIFY_SCOPES}))
    print("\nThe browser then lands on a page that won't load. Copy that whole address from the address bar.")
    got = input("Paste it here: ").strip()
    q = parse_qs(urlparse(got).query)
    if "error" in q:
        raise SystemExit(f"Spotify said: {q['error'][0]}")
    code = (q.get("code") or [got if "://" not in got else ""])[0]
    if not code:
        raise SystemExit("No ?code= in that address.")
    spotify_token_request(cfg, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect})
    p, err = safe(get_spotify, cfg)
    track = (p or {}).get("track")
    print("Connected." + (f" Now playing: {track['title']} – {track['artists']}" if track else
                          f" ({err})" if err else " Nothing playing right now."))


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        serve(load_config())
    elif cmd == "render":
        out = Path(rest[0] if rest else "dash.png")
        cfg = load_config()
        ui = {**ui_state(), "menu": None, "browse": None, "edit": None, "asleep": False}
        if len(rest) > 1:
            ui["screen"] = rest[1]
        if "menu" in rest:
            ui["menu"] = {"path": [], "sel": 0}
        if "zip" in rest:
            ui["edit"] = {"digits": "12345", "pos": 2}
        if "browse" in rest:
            ui["browse"] = {"sel": SCREEN_IDS.index(ui["screen"]) if ui["screen"] in SCREEN_IDS else 0}
        if "land" in rest:
            import kdcore
            orig = kdcore.settings
            kdcore.settings = lambda c: {**orig(c), "orientation": "land_left"}
            globals()["settings"] = kdcore.settings
        out.parent.mkdir(parents=True, exist_ok=True)
        render_logical(cfg, ui, "99").save(out, optimize=True)
        print(out)
    elif cmd == "push":
        push(load_config(), rest[0] if rest else "full")
    elif cmd == "timer":
        timers_cmd(rest)
    elif cmd == "spotify-auth":
        spotify_auth()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
