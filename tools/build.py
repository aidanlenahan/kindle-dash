"""Assemble the static site.

    python tools/build.py RENDERER_DIR OUT_DIR [SNAPSHOT_DIR]

RENDERER_DIR is the main branch's renderer/ (kdash.py, kdcore.py, kdscreens.py are copied unchanged).
OUT_DIR gets the page from site/, kdash.tar (the Python files, fonts and config the worker unpacks)
and, when given, data.tar: the news/stocks snapshot from tools/snapshot.py.
"""
from __future__ import annotations

import shutil
import tarfile
import sys
from pathlib import Path

RENDERER_FILES = ["kdash.py", "kdcore.py", "kdscreens.py"]


def main(renderer: Path, out: Path, snapshot: Path | None) -> None:
    site = Path(__file__).resolve().parent.parent / "site"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(site, out)
    for name in RENDERER_FILES:
        shutil.copy(renderer / name, out / "py" / name)
    # Everything Python needs goes in one archive (one request instead of a dozen); the worker unpacks it
    # into /kdash, the renderer's KDASH_HOME. The snapshot gets its own archive, data.tar.
    with tarfile.open(out / "kdash.tar", "w") as tar:
        for f in sorted((out / "py").glob("*.py")):
            tar.add(f, f"py/{f.name}")
        tar.add(out / "py" / "config.toml", "config.toml")
        for f in sorted((out / "fonts").glob("*.ttf")):
            tar.add(f, f"fonts/{f.name}")
        tar.add(out / "fonts" / "LICENSE-DejaVu.txt", "fonts/LICENSE-DejaVu.txt")
    shutil.copy(out / "fonts" / "LICENSE-DejaVu.txt", out / "LICENSE-DejaVu.txt")
    shutil.rmtree(out / "py")
    shutil.rmtree(out / "fonts")
    if snapshot and snapshot.is_dir():
        with tarfile.open(out / "data.tar", "w") as tar:
            for f in sorted(snapshot.rglob("*")):
                if f.is_file() and f.name != "manifest.json":
                    tar.add(f, f.relative_to(snapshot).as_posix())
    (out / ".nojekyll").write_text("")
    print(f"site -> {out}{' (with snapshot)' if snapshot else ''}")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(),
         Path(sys.argv[3]).resolve() if len(sys.argv) == 4 else None)
