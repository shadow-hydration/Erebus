"""Build assets/logo.png (256 RGBA) + assets/icon.ico from a dark-background source image.

Usage: python scripts/make_logo.py <source.jpeg>
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

TOL = 10      # per-channel flood tolerance: bg ~(15,18,25), drop fill ~(31,37,51)
PAD = 0.08
SIZES = [16, 32, 48, 64, 128, 256]
ROOT = Path(__file__).resolve().parents[1]


def main(src: str) -> None:
    rgb = Image.open(src).convert("RGB")
    w, h = rgb.size
    work = rgb.copy()
    sentinel = (255, 0, 255)
    for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(work, seed, sentinel, thresh=TOL)
    bg = Image.new("L", (w, h), 0)
    px, bp = work.load(), bg.load()
    for y in range(h):
        for x in range(w):
            if px[x, y] == sentinel:
                bp[x, y] = 255
    alpha = bg.point(lambda v: 255 - v)
    # drop specks (JPEG noise / watermark remnants), then soften the edge
    alpha = alpha.filter(ImageFilter.MedianFilter(5)).filter(ImageFilter.GaussianBlur(0.8))
    # clear watermark zone (bottom-right corner) if anything small survived there
    wm = (int(w * 0.86), int(h * 0.90), w, h)
    sub = alpha.crop(wm)
    if sub.getbbox() and (sub.getbbox()[2] - sub.getbbox()[0]) < 0.08 * w:
        alpha.paste(0, wm)
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alpha)
    bbox = alpha.point(lambda v: 255 if v > 64 else 0).getbbox()
    rgba = rgba.crop(bbox)
    cw, ch = rgba.size
    side = int(round(max(cw, ch) * (1 + 2 * PAD)))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(rgba, ((side - cw) // 2, (side - ch) // 2))
    logo = canvas.resize((256, 256), Image.LANCZOS)
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    logo.save(out / "logo.png")
    logo.save(out / "icon.ico", sizes=[(s, s) for s in SIZES])
    print("bbox", bbox, "->", out / "logo.png", out / "icon.ico")


if __name__ == "__main__":
    main(sys.argv[1])
