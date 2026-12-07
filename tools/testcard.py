"""Render a 600x800 grayscale test card for the Kindle 4 screen.

Usage: python tools/testcard.py [out.png]
"""
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 600, 800
FONT_DIR = Path("C:/Windows/Fonts")


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / name), size)


def main(out: Path) -> None:
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)

    d.rectangle([4, 4, W - 5, H - 5], outline=0, width=4)
    d.text((W // 2, 60), "kindle-dash", font=font("segoeui.ttf", 56), fill=0, anchor="mm")
    d.text((W // 2, 115), "display test", font=font("segoeui.ttf", 28), fill=80, anchor="mm")

    now = datetime.now()
    d.text((W // 2, 230), now.strftime("%H:%M"), font=font("segoeui.ttf", 150), fill=0, anchor="mm")
    d.text((W // 2, 330), now.strftime("%A %d %B %Y"), font=font("segoeui.ttf", 30), fill=0, anchor="mm")

    # 16-step gray ramp (the panel shows 16 levels)
    top, bottom, margin = 400, 480, 30
    step = (W - 2 * margin) / 16
    for i in range(16):
        x0 = margin + i * step
        d.rectangle([x0, top, x0 + step, bottom], fill=i * 17)
    d.rectangle([margin, top, W - margin, bottom], outline=0, width=2)
    d.text((W // 2, 500), "16-level gray ramp", font=font("segoeui.ttf", 20), fill=0, anchor="mm")

    # type sizes
    y = 545
    for size in (14, 18, 24, 32):
        d.text((margin, y), f"{size}px  quick brown fox 0123", font=font("consola.ttf", size), fill=0)
        y += size + 14

    # fine lines for sharpness
    for i in range(0, 120, 6):
        d.line([margin + i, 720, margin + i, 770], fill=0, width=1)
    d.text((W - margin, 770), "600 x 800, 8-bit gray", font=font("segoeui.ttf", 18), fill=0, anchor="rb")

    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, optimize=True)
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "out/testcard.png"))
