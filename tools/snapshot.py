"""Fetch what a browser can't (news feeds, articles, photos, Yahoo Finance) into kdcore cache files.

    python tools/snapshot.py RENDERER_DIR OUT_DIR

Runs the renderer's own data code (kdcore.py from RENDERER_DIR, with the real `requests`) against the
simulator's demo config, then copies the resulting state/cache_*.json files and state/img/*.img into
OUT_DIR, plus OUT_DIR/manifest.json listing them. The simulator loads them into its state folder.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ARTICLES = 24        # read-view text for the newest stories
PHOTOS = 40          # photos for the newest stories


def main(renderer: Path, out: Path) -> None:
    site_py = Path(__file__).resolve().parent.parent / "site" / "py"
    home = Path(tempfile.mkdtemp(prefix="kdash-snap-"))
    shutil.copy(site_py / "config.toml", home / "config.toml")
    os.environ["KDASH_HOME"] = str(home)
    sys.path.insert(0, str(renderer))
    import kdcore                                       # noqa: E402  (after KDASH_HOME is set)

    cfg = kdcore.load_config()
    s = kdcore.settings(cfg)
    news, err = kdcore.safe(kdcore.get_news, cfg)
    print(f"news: {len(news or [])} stories {err or ''}")
    for it in (news or [])[:ARTICLES]:
        paras, err = kdcore.safe(kdcore.get_article, it.get("link", ""))
        print(f"  article {len(paras or [])} paragraphs {err or ''} {it['title'][:50]}")
    for it in (news or [])[:PHOTOS]:
        if it.get("image"):
            _, err = kdcore.safe(kdcore.web_image, it["image"])
            if err:
                print(f"  photo failed: {err}")
    for sym in s["stocks"]:
        for rng, _, _ in kdcore.STOCK_RANGES:
            _, err = kdcore.safe(kdcore.get_stock, sym, rng)
            print(f"stock {sym} {rng}: {err or 'ok'}")

    out.mkdir(parents=True, exist_ok=True)
    state = home / "state"
    files = []
    for f in sorted(state.glob("cache_*.json")):
        if f.name.startswith(("cache_weather", "cache_air", "cache_wiki")):
            continue                                    # the browser fetches these live
        shutil.copy(f, out / f.name)
        files.append(f.name)
    if (state / "img").is_dir():
        (out / "img").mkdir(exist_ok=True)
        for f in sorted((state / "img").glob("*.img")):
            shutil.copy(f, out / "img" / f.name)
            files.append(f"img/{f.name}")
    (out / "manifest.json").write_text(json.dumps({"files": files}, indent=1))
    print(f"{len(files)} files -> {out}")
    shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
