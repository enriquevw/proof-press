"""Draws the Proof-Press icon (loupe + proofreader's caret) at several sizes."""
from PIL import Image, ImageDraw, ImageFilter
import math, sys
from pathlib import Path

S = 1024
PAPER, INK, RED = (243, 236, 220), (28, 28, 32), (214, 40, 40)

def draw():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((24, 24, S - 24, S - 24), radius=190, fill=PAPER)
    # faint newsprint columns behind
    for x in (250, 512, 774):
        d.line([(x, 120), (x, S - 120)], fill=(222, 213, 192), width=4)
    for i in range(9):
        y = 150 + i * 90
        for x0 in (110, 380, 650):
            d.rounded_rectangle((x0, y, x0 + 190, y + 16), radius=8, fill=(214, 205, 184))
    # loupe
    cx, cy, r = 430, 430, 270
    ang = math.radians(45)
    hx0, hy0 = cx + (r + 8) * math.cos(ang), cy + (r + 8) * math.sin(ang)
    hx1, hy1 = cx + (r + 330) * math.cos(ang), cy + (r + 330) * math.sin(ang)
    d.line([(hx0, hy0), (hx1, hy1)], fill=INK, width=110)
    d.ellipse((hx1 - 55, hy1 - 55, hx1 + 55, hy1 + 55), fill=INK)
    d.ellipse((cx - r - 36, cy - r - 36, cx + r + 36, cy + r + 36), fill=INK)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(252, 249, 240))
    # text lines inside the lens (clipped by a mask)
    lens = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lens)
    for i, y in enumerate((290, 360, 430, 500, 610)):
        w = (440, 380, 440, 330, 420)[i]
        ld.rounded_rectangle((cx - 230, y, cx - 230 + w, y + 34), radius=17, fill=(70, 70, 76))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse((cx - r + 8, cy - r + 8, cx + r - 8, cy + r - 8), fill=255)
    im.paste(lens, (0, 0), Image.composite(lens.split()[3], Image.new("L", (S, S), 0), mask))
    d = ImageDraw.Draw(im)
    # proofreader's insertion caret + tick above the line
    px, py = cx + 10, 540
    d.line([(px - 52, py + 62), (px, py), (px + 52, py + 62)], fill=RED, width=28, joint="curve")
    for p in ((px - 52, py + 62), (px, py), (px + 52, py + 62)):
        d.ellipse((p[0] - 14, p[1] - 14, p[0] + 14, p[1] + 14), fill=RED)
    # strike-through with a "dele" loop on the second line
    sy = 377
    d.line([(cx - 235, sy), (cx + 120, sy)], fill=RED, width=16)
    d.arc((cx + 100, sy - 38, cx + 190, sy + 38), start=90, end=360, fill=RED, width=16)
    # glass glint
    d.arc((cx - r + 40, cy - r + 40, cx + r - 40, cy + r - 40), start=200, end=250, fill=(255, 255, 255), width=18)
    return im

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "assets")
    out.mkdir(exist_ok=True)
    big = draw()
    for n in (512, 256, 128, 64, 48, 32):
        big.resize((n, n), Image.LANCZOS).save(out / f"proof-press-{n}.png")
    big.save(out / "proof-press.png")
    big.save(out / "proof-press.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(out / "proof-press.icns")                  # Mac app icon
    print("ok")
