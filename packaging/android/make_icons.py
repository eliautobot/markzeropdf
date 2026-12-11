"""Make the Android launcher icons from the one logo picture, packaging/logo.png.

    python packaging/android/make_icons.py

Writes into android/app/src/main/res/ (kept in the repository like the Windows icons):
  mipmap-<density>/ic_launcher.png         the whole logo, for Android 7 (no adaptive icons), 48 dp
  mipmap-<density>/ic_launcher_round.png   the same, for launchers that ask for a round one
  mipmap-<density>/ic_launcher_fg.png      Android 8 and later: the zero and the bar on the logo's black, 108 dp, with
                                           the whole drawing inside the 66 dp circle every launcher shape keeps
The background of the adaptive icon is the logo's black (values/ic_launcher_colors.xml).
Uses PyMuPDF only, like packaging/make_icons.py.
"""
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
LOGO = ROOT / "packaging" / "logo.png"
RES = ROOT / "android" / "app" / "src" / "main" / "res"
DENSITIES = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}
# The drawing in logo.png (1160 px): the black inside of the tile, and the circle around the zero and the bar.
INSIDE = pymupdf.IRect(130, 130, 1030, 1030)
CENTRE, REACH = (577, 555), 470          # pixels of logo.png; REACH is the farthest point of the bar from CENTRE


def render(width, draw):
    """A square PNG of width pixels, drawn on a page of that many points."""
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=width)
    draw(page)
    pix = page.get_pixmap(alpha=True)
    doc.close()
    return pix.tobytes("png")


def glyph(logo):
    """The zero and the bar alone, on a clear ground: the tile's black (with its faint sheen) becomes transparent."""
    inside = pymupdf.Pixmap(logo.colorspace, INSIDE, logo.alpha)
    inside.copy(logo, INSIDE)
    n, raw = inside.n, inside.samples
    out = bytearray(inside.width * inside.height * 4)
    for i in range(inside.width * inside.height):
        r, g, b = raw[i * n], raw[i * n + 1], raw[i * n + 2]
        a = max(r, g, b)
        a = 0 if a < 40 else min(255, (a - 40) * 255 // 175)      # the darkest grey of the tile is not part of the drawing
        if a:
            top = max(r, g, b)
            r, g, b = (r * 255 // top, g * 255 // top, b * 255 // top)
        out[i * 4:i * 4 + 4] = bytes((r, g, b, a))
    clear = pymupdf.Pixmap(pymupdf.csRGB, inside.width, inside.height, bytes(out), True)
    return clear.tobytes("png")


def main():
    logo = pymupdf.Pixmap(str(LOGO))
    inside_png = glyph(logo)
    black = tuple(c / 255 for c in logo.pixel(200, 600)[:3])     # the tile beside the zero
    for name, scale in DENSITIES.items():
        folder = RES / f"mipmap-{name}"
        folder.mkdir(parents=True, exist_ok=True)
        size = round(48 * scale)
        whole = render(size, lambda page: page.insert_image(page.rect, filename=str(LOGO)))
        (folder / "ic_launcher.png").write_bytes(whole)
        (folder / "ic_launcher_round.png").write_bytes(whole)
        fg = round(108 * scale)
        # 33 dp of the 108 dp layer hold REACH pixels of the logo.
        per_pixel = (33 * scale) / REACH
        left = fg / 2 - (CENTRE[0] - INSIDE.x0) * per_pixel
        top = fg / 2 - (CENTRE[1] - INSIDE.y0) * per_pixel

        def foreground(page):
            page.insert_image(pymupdf.Rect(left, top, left + INSIDE.width * per_pixel, top + INSIDE.height * per_pixel), stream=inside_png)
        (folder / "ic_launcher_fg.png").write_bytes(render(fg, foreground))
    (RES / "values").mkdir(parents=True, exist_ok=True)
    (RES / "values" / "ic_launcher_colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!-- Made by packaging/android/make_icons.py: the black of the logo. -->\n'
        '<resources>\n    <color name="ic_launcher_background">#%02X%02X%02X</color>\n</resources>\n' % tuple(round(c * 255) for c in black),
        encoding="utf-8")
    print("icons written to", RES)


if __name__ == "__main__":
    main()
