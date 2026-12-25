"""Draws every screen in both orientations, with and without a network. Never calls a real service.

Run: python -m unittest discover -s tests   (needs Pillow, requests and the DejaVu fonts)
"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

HOME = tempfile.mkdtemp(prefix="kdash-test-")
os.environ["KDASH_HOME"] = HOME                       # before importing: kdcore reads it once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "renderer"))

import requests  # noqa: E402

import kdash  # noqa: E402
import kdcore  # noqa: E402
from kdscreens import SCREEN_IDS  # noqa: E402

WEATHER = {"weather": {"latitude": 40.0, "longitude": -74.0, "place": "Testville"}}


def offline(*_a, **_kw):
    raise requests.ConnectionError("no network in tests")


class FakeForecast:
    """An Open-Meteo style reply with a value for every variable the request asked for."""
    status_code, ok = 200, True

    def __init__(self, params):
        self.params = params

    def raise_for_status(self):
        pass

    def json(self):
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        days = self.params.get("forecast_days", 7)
        quarter = datetime.now().replace(minute=datetime.now().minute // 15 * 15, second=0, microsecond=0)
        out = {"utc_offset_seconds": 0, "timezone": "UTC"}
        for block, start, step, n, fmt in (
                ("hourly", midnight, timedelta(hours=1), 24 * days, "%Y-%m-%dT%H:%M"),
                ("daily", midnight, timedelta(days=1), days, "%Y-%m-%d"),
                ("minutely_15", quarter, timedelta(minutes=15), self.params.get("forecast_minutely_15", 96), "%Y-%m-%dT%H:%M")):
            names = self.names(block)
            if names:
                out[block] = {"time": [(start + step * i).strftime(fmt) for i in range(n)]}
                for v in names:
                    out[block][v] = [self.value(v, midnight + timedelta(days=i)) for i in range(n)]
        out["current"] = {"time": quarter.strftime("%Y-%m-%dT%H:%M"),
                          **{v: self.value(v, midnight) for v in self.names("current")}}
        return out

    def names(self, block):
        v = self.params.get(block) or []
        return v.split(",") if isinstance(v, str) else list(v)

    @staticmethod
    def value(name, day):
        if name in ("sunrise", "sunset"):
            return day.replace(hour=7 if name == "sunrise" else 18).strftime("%Y-%m-%dT%H:%M")
        return {"weather_code": 61, "is_day": 1}.get(name, 12)


def fake_get(url, params=None, **_kw):
    if "open-meteo.com" in url:
        return FakeForecast(params)
    return offline()


class Case(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(kdcore.STATE, ignore_errors=True)
        for target, attr in ((requests, "get"), (requests, "post"), (requests, "request"),
                             (kdcore.socket, "create_connection")):
            p = mock.patch.object(target, attr, offline)
            p.start()
            self.addCleanup(p.stop)
        # draw_screen() draws the error instead of raising; make a broken screen fail the test.
        p = mock.patch.object(kdash.traceback, "print_exc", side_effect=self.reraise)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def reraise():
        raise  # noqa: PLE0704 (called from an except block)

    def draw_all(self, cfg):
        for orientation, size in (("portrait", (600, 800)), ("land_left", (800, 600))):
            kdcore.save_setting(orientation=orientation)
            for sid in SCREEN_IDS:
                with self.subTest(screen=sid, orientation=orientation):
                    img = kdash.render_logical(cfg, {**kdash.ui_state(), "screen": sid}, "80")
                    self.assertEqual(img.size, size)
                    self.assertLess(img.getextrema()[0], 255, "the frame is blank")


class Screens(Case):
    def test_first_run_without_settings_or_network(self):
        self.draw_all(kdcore.load_config())

    def test_with_a_location_but_no_network(self):
        self.draw_all({**kdcore.load_config(), **WEATHER})

    def test_with_weather(self):
        with mock.patch.object(requests, "get", fake_get):
            cfg = {**kdcore.load_config(), **WEATHER}
            self.assertIsNotNone(kdcore.get_weather(kdcore.settings(cfg)))
            self.draw_all(cfg)

    def test_kindle_frame_is_always_600_by_800(self):
        for orientation in kdcore.ORIENTATIONS:
            kdcore.save_setting(orientation=orientation)
            self.assertEqual(kdash.render(kdcore.load_config()).size, (600, 800))


class Buttons(Case):
    def press(self, *keys):
        for key in keys:
            ui, _action, _refresh = kdash.handle_key(key, self.cfg)
            kdash.render_logical(self.cfg, dict(ui), "80")
        return ui

    def setUp(self):
        super().setUp()
        self.cfg = kdcore.load_config()

    def test_paging_goes_through_every_screen_and_back_to_the_start(self):
        first = kdash.ui_state()["screen"]
        seen = [self.press("pgfwd")["screen"] for _ in SCREEN_IDS]
        self.assertEqual(sorted(seen), sorted(SCREEN_IDS))
        self.assertEqual(seen[-1], first)

    def test_menu_opens_moves_and_closes(self):
        self.assertTrue(self.press("menu")["menu"])
        self.assertEqual(self.press("down")["menu"]["sel"], 1)
        self.assertFalse(self.press("back")["menu"])


def tearDownModule():
    shutil.rmtree(HOME, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
