"""Demo services for the web simulator: a fake Spotify player, Todontist tasks, a calendar, ntfy and homelab hosts.

Everything here is made up. requests.py hands each request to handle(); None means "not a demo address".
State that should survive a reload (the player, open tasks) lives in the simulator's state folder.
"""
from __future__ import annotations

import io
import json
import random
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote

from kdcore import read_json, write_json

# ======================================================================= Spotify

TRACKS = [
    ("Paper Lanterns", "The Quiet Hours", "Low Tide Radio", 214),
    ("Night Ferry", "Marlow & the Tides", "Harbour Lights", 247),
    ("Sixteen Grays", "E-Ink Orchestra", "Partial Refresh", 189),
    ("Glass Kites", "Juniper Vale", "Weather Patterns", 233),
    ("Northbound", "Cassiopeia Row", "Long Way Round", 268),
    ("Snowfield", "Halden", "Winter Sessions", 201),
    ("Small Hours", "The Quiet Hours", "Low Tide Radio", 225),
    ("Copper Sun", "Juniper Vale", "Weather Patterns", 242),
    ("Static Bloom", "Pixel Garden", "Dither", 196),
    ("Last Train Home", "Marlow & the Tides", "Harbour Lights", 259),
]
PLAYLISTS = [
    ("Focus flow", 0, 48), ("Sunday morning", 3, 31), ("Night drive", 1, 57), ("Deep work", 2, 64),
    ("Rainy day", 5, 22), ("Cooking", 7, 40), ("Winter warmers", 4, 35), ("Discover Weekly", 8, 30),
    ("Throwbacks", 9, 88), ("Chill electronic", 6, 52), ("Morning coffee", 0, 27), ("Running", 2, 45),
]
DEVICE = {"id": "demo-speaker", "name": "Living room", "type": "Speaker", "volume_percent": 45}


def _player() -> dict:
    p = read_json("demo_spotify.json", None)
    if not p:
        p = {"idx": 0, "playing": True, "pos": 37.0, "t": time.time(), "shuffle": False, "repeat": "context"}
    # move on through the queue while it plays
    if p["playing"]:
        p["pos"] += time.time() - p["t"]
        while p["pos"] >= TRACKS[p["idx"]][3]:
            p["pos"] -= TRACKS[p["idx"]][3]
            p["idx"] = (p["idx"] + 1) % len(TRACKS)
    p["t"] = time.time()
    write_json("demo_spotify.json", p)
    return p


def _track_json(i: int) -> dict:
    name, artist, album, secs = TRACKS[i]
    return {"id": f"demo-{i}", "type": "track", "name": name, "duration_ms": secs * 1000,
            "artists": [{"name": artist}],
            "album": {"name": album, "images": [{"url": f"demo://cover/{album}"}]}}


def _spotify(method: str, path: str, body):
    if path == "/me/player" and method == "GET":
        p = _player()
        return 200, {"is_playing": p["playing"], "progress_ms": int(p["pos"] * 1000), "item": _track_json(p["idx"]),
                     "currently_playing_type": "track", "device": DEVICE, "shuffle_state": p["shuffle"],
                     "repeat_state": p["repeat"]}
    if path == "/me/player/devices":
        return 200, {"devices": [DEVICE]}
    if path == "/me/playlists":
        return 200, {"items": [{"name": n, "uri": f"demo:playlist:{i}", "owner": {"display_name": "You"},
                                "tracks": {"total": k}} for i, (n, _, k) in enumerate(PLAYLISTS)], "next": None}
    if method in ("PUT", "POST"):
        p = _player()
        if path == "/me/player/pause":
            p["playing"] = False
        elif path == "/me/player/play":
            uri = (body or {}).get("context_uri") if isinstance(body, dict) else None
            if uri and uri.startswith("demo:playlist:"):
                p.update(idx=PLAYLISTS[int(uri.rsplit(":", 1)[1])][1], pos=0.0)
            p["playing"] = True
        elif path == "/me/player/next":
            p.update(idx=(p["idx"] + 1) % len(TRACKS), pos=0.0)
        elif path == "/me/player/previous":
            if p["pos"] > 3:
                p["pos"] = 0.0
            else:
                p.update(idx=(p["idx"] - 1) % len(TRACKS), pos=0.0)
        else:
            return 404, {}
        write_json("demo_spotify.json", p)
        return 204, b""
    return 404, {}


def cover_png(seed: str) -> bytes:
    """Made-up album art: a few overlapping shapes, different for each album."""
    from PIL import Image, ImageDraw
    rnd = random.Random(seed)
    n = 640
    img = Image.new("L", (n, n), rnd.randint(150, 235))
    d = ImageDraw.Draw(img)
    style = rnd.randint(0, 2)
    if style == 0:                                   # rings
        cx, cy = rnd.randint(200, 440), rnd.randint(200, 440)
        for r in range(620, 0, -48):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=rnd.randint(30, 230))
    elif style == 1:                                 # stripes and a sun
        for y in range(0, n, 40):
            d.rectangle([0, y, n, y + 20], fill=rnd.randint(60, 200))
        r = rnd.randint(110, 190)
        d.ellipse([n / 2 - r, n / 2 - r, n / 2 + r, n / 2 + r], fill=rnd.randint(0, 50))
    else:                                            # mountains
        base = rnd.randint(200, 250)
        img.paste(base, (0, 0, n, n))
        for k in range(4):
            g = 200 - k * 50
            pts = [(0, n)]
            for x in range(0, n + 80, 80):
                pts.append((x, 260 + k * 80 + rnd.randint(-70, 70)))
            pts.append((n, n))
            d.polygon(pts, fill=g)
        d.ellipse([450, 70, 540, 160], fill=40)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ======================================================================= Todontist

def _tasks() -> list[dict]:
    today = date.today()
    st = read_json("demo_tasks.json", None)
    if st and st.get("day") == today.isoformat():
        return st["tasks"]
    t = lambda d, h=None, m=0: (today + timedelta(days=d)).isoformat() + (f"T{h:02d}:{m:02d}:00" if h is not None else "")
    tasks = [
        ("Renew library books", t(-1), 2, "Errands", False),
        ("Water the plants", t(0), 3, "Home", True),
        ("Call the dentist about Friday", t(0, 10), 1, "Personal", False),
        ("Review the pull request", t(0, 14, 30), 2, "Work", False),
        ("Pick up dry cleaning", t(0, 17), 4, "Errands", False),
        ("Plan the weekend trip", t(0), 3, "Personal", False),
        ("Take out recycling", t(0, 20), 4, "Home", True),
        ("Back up the laptop", t(-2), 3, "Home", False),
    ]
    out = [{"id": f"demo{i}", "content": c, "priority": p, "projectName": proj, "labels": [],
            "due": {"date": due, "isRecurring": rec}} for i, (c, due, p, proj, rec) in enumerate(tasks)]
    write_json("demo_tasks.json", {"day": today.isoformat(), "tasks": out})
    return out


def _todontist(method: str, path: str):
    if path.startswith("/api/v1/tasks") and method == "GET" and path.rstrip("/") == "/api/v1/tasks":
        return 200, {"tasks": _tasks()}
    if method == "POST" and path.endswith("/close"):
        tid = unquote(path.split("/")[-2])
        tasks = _tasks()
        st = read_json("demo_tasks.json", {})
        st["tasks"] = [x for x in tasks if x["id"] != tid]
        write_json("demo_tasks.json", st)
        return 204, b""
    return 404, {}


# ======================================================================= calendar

def calendar_ics() -> str:
    """A calendar that always looks current: events placed relative to today."""
    today = date.today()
    monday = today - timedelta(days=today.weekday())

    def dt(d: date, h: int, m: int = 0) -> str:
        return f"{d:%Y%m%d}T{h:02d}{m:02d}00"

    def day(d: date) -> str:
        return f"{d:%Y%m%d}"

    ev = [
        ("Team stand-up", f"DTSTART:{dt(monday, 9, 30)}", f"DTEND:{dt(monday, 9, 45)}",
         "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "Video call"),
        ("Gym", f"DTSTART:{dt(monday, 18)}", f"DTEND:{dt(monday, 19)}", "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR", ""),
        ("Trash & recycling", f"DTSTART;VALUE=DATE:{day(monday + timedelta(days=1))}",
         f"DTEND;VALUE=DATE:{day(monday + timedelta(days=2))}", "RRULE:FREQ=WEEKLY", ""),
        ("1:1 with Sam", f"DTSTART:{dt(monday + timedelta(days=3), 11)}", f"DTEND:{dt(monday + timedelta(days=3), 11, 30)}",
         "RRULE:FREQ=WEEKLY;INTERVAL=2", "Room 4B"),
        ("Dentist", f"DTSTART:{dt(today + timedelta(days=2), 14)}", f"DTEND:{dt(today + timedelta(days=2), 15)}", "",
         "Main St Dental"),
        ("Dinner with Alex & Jo", f"DTSTART:{dt(today + timedelta(days=(5 - today.weekday()) % 7 or 7), 19, 30)}",
         f"DTEND:{dt(today + timedelta(days=(5 - today.weekday()) % 7 or 7), 21, 30)}", "", "Luca's"),
        ("Mom's birthday", f"DTSTART;VALUE=DATE:{day(today + timedelta(days=5))}",
         f"DTEND;VALUE=DATE:{day(today + timedelta(days=6))}", "", ""),
        ("Coffee with Priya", f"DTSTART:{dt(today, 16)}", f"DTEND:{dt(today, 16, 45)}", "", "Corner café"),
        ("Book club", f"DTSTART:{dt(today + timedelta(days=8), 19)}", f"DTEND:{dt(today + timedelta(days=8), 20, 30)}",
         "", "Library"),
        ("Flight to Denver", f"DTSTART:{dt(today + timedelta(days=11), 7, 15)}",
         f"DTEND:{dt(today + timedelta(days=11), 9, 50)}", "", "Terminal C"),
    ]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kindle-dash//demo//EN"]
    for i, (title, start, end, rrule, where) in enumerate(ev):
        lines += ["BEGIN:VEVENT", f"UID:demo-{i}@kindle-dash", start, end, f"SUMMARY:{title}"]
        if rrule:
            lines.append(rrule)
        if where:
            lines.append(f"LOCATION:{where}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ======================================================================= ntfy (alerts + message board)

def _board_notes() -> str:
    now = time.time()
    notes = [(5 * 3600, "Groceries", "Oat milk, eggs, basil, lemons"),
             (3 * 3600, "", "Package is with the neighbor at 4B"),
             (40 * 60, "Reminder", "Plumber comes Thursday between 9 and 11")]
    return "\n".join(json.dumps({"id": f"demo-note-{i}", "time": int(now - ago), "event": "message",
                                 "title": t, "message": m}) for i, (ago, t, m) in enumerate(notes))


def _ntfy(method: str, path: str, query: dict):
    if method == "POST":
        return 200, {"id": "demo", "event": "message"}       # alerts go nowhere in the demo
    if path.endswith("/json"):
        # only the first poll (no "since" id yet) finds the demo notes
        since = (query.get("since") or [""])[0]
        return 200, _board_notes() if since in ("", "24h") else ""
    return 404, {}


# ======================================================================= homelab

def probe(h: dict) -> dict:
    """A made-up TCP check: steady latency per host, and one host that drops out now and then."""
    minute = int(time.time() // 60)
    rnd = random.Random(f"{h['name']}-{minute}")
    if h["name"] == "Backup box" and minute % 23 in (5, 6, 7):
        return {"up": False, "ms": None}
    base = {"Proxmox": 0.6, "NAS": 1.1, "Pi-hole": 0.4, "Home Assistant": 2.3, "Media server": 1.6}.get(h["name"], 3.0)
    return {"up": True, "ms": round(base * (0.8 + 0.6 * rnd.random()), 1)}


def homelab_history(hosts: list[dict]) -> dict:
    """An hour of history so the uptime strips aren't empty on the first visit."""
    now_min = int(time.time() // 60)
    hist, cur = {}, {}
    for h in hosts:
        vals = []
        for k in range(59, -1, -1):
            minute = now_min - k
            rnd = random.Random(f"{h['name']}-{minute}")
            down = h["name"] == "Backup box" and minute % 23 in (5, 6, 7)
            base = {"Proxmox": 0.6, "NAS": 1.1, "Pi-hole": 0.4, "Home Assistant": 2.3, "Media server": 1.6}.get(h["name"], 3.0)
            vals.append(-1 if down else round(base * (0.8 + 0.6 * rnd.random()), 1))
        hist[h["name"]] = vals
        cur[h["name"]] = {"up": vals[-1] >= 0, "ms": vals[-1] if vals[-1] >= 0 else None}
    return {"t": time.time(), "hist": hist, "now": cur}


# ======================================================================= router

def handle(method: str, u, data=None, json=None):
    """(status, body) for a demo address, or None."""
    host = u.hostname or ""
    if u.scheme == "demo":
        if host == "calendar.ics":
            return 200, calendar_ics()
        if host == "cover":
            return 200, cover_png(unquote(u.path.lstrip("/")))
        return 404, b""
    if host == "api.spotify.com":
        return _spotify(method, u.path.replace("/v1", "", 1), json)
    if host == "accounts.spotify.com":
        return 200, {"access_token": "demo", "expires_in": 3600}
    if host == "todontist.demo":
        return _todontist(method, u.path)
    if host == "ntfy.demo":
        return _ntfy(method, u.path, parse_qs(u.query))
    return None
