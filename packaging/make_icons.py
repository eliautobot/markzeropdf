"""Make MarkZeroPDF's icon files from its logo.

    python packaging\\make_icons.py

The logo is one picture, packaging\\logo.png: a black tile with a white zero and a red bar across it, on a clear
ground. Run this after changing that picture or the shapes below. It writes four files:

    packaging\\app.ico     the icon for Windows, in every size Windows asks for. The build (build_windows.py)
                           puts it into the launcher, Setup and the uninstaller.
    web\\favicon.ico       the icon for browsers: the same pictures, but only the smaller sizes (see BROWSER
                           below for why). It is also what the app window shows in its title bar.
    web\\logo.png          the logo at 256 pixels, for the read-me page.
    web\\logo-small.svg    the logo as the top bar of the app shows it.

From 60 pixels up, the icon is the picture made smaller. Below that the picture alone will not do: its white lines
are a sixtieth of its width, so at 16 pixels they would be a quarter of a pixel thick and fade away. For the small
sizes the zero and the bar are therefore taken out of the picture and drawn afresh on its tile, every line one
pixel thick and placed on whole pixels.

Needs PyMuPDF, which MarkZeroPDF needs anyway, and nothing else.
"""
import math
import struct
import sys
from itertools import accumulate
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
PICTURE = HOME / "packaging" / "logo.png"

# Each icon size in pixels, with the width of the clear rim left around the tile. Windows shows an app's icon at
# 16 pixels (title bars, menus), 24 (the taskbar), 32 (Start) and 48 (File Explorer), each times the screen's
# scaling, and for a size the file lacks it stretches another one, which blurs. So every size for the scalings
# from 100 to 400 percent is here, as Microsoft lists them in "Construct your Windows app's icon".
FROM_PICTURE = {60: 2, 64: 2, 72: 2, 80: 2, 96: 3, 128: 4, 256: 8}
REDRAWN = {16: 0, 20: 0, 24: 1, 30: 1, 32: 1, 36: 1, 40: 1, 48: 1}
# The sizes in the browsers' file. Browsers built on Chromium, Microsoft Edge and Chrome among them, read only
# the eight largest pictures of an icon file, and shrink one of those when they want a size that is not among
# them. Given all the sizes above they would never see the small ones, and a tab, or the title bar of the app
# window, would show a large picture shrunk to a grey smudge. So their file stops at 64 pixels: a tab takes 16,
# or 32 on a sharp screen, and other browsers take the sizes between.
BROWSER = (16, 20, 24, 32, 40, 48, 64)
BROWSER_READS = 8
TOP_BAR = 24                        # the top bar's logo is drawn for this many pixels, without a rim
READ_ME = 256

# The logo's marks, measured on the picture. Lengths are fractions of the tile's side.
MIDDLE = (0.5, 0.4875)              # the middle of the zero: a touch above the middle of the tile
LINE = 0.0165                       # how thick the zero's two white lines are
# Each line of the zero: half its width and half its height, between the middles of the line, and how much of
# each is rounded at the ends.
RINGS = ((0.2105, 0.3299, 0.94, 0.74), (0.1067, 0.2283, 0.90, 0.63))
# The red bar's two ends: how far across and down from the middle of the zero, and how thick the bar is there.
BAR = ((-0.2873, 0.2864, 0.034), (0.2770, -0.2958, 0.057))
SPARE = 0.011                       # this much around each mark leaves the picture with it, so no trace of it stays
WHITE, RED = "#ffffff", "#fb0f0a"
TILE, CORNER = "#060608", 0.25      # the tile as the top bar draws it: its colour, and how far its corners are rounded


class Problem(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------------------------------------------
# A picture is (width, height, rows). A row holds one list per channel: red, green and blue as amounts of light,
# each already multiplied by how solid its pixel is, and then how solid each pixel is, from 0 to 1.
#
# Screens store brightness on a curve. Averaging the stored numbers makes a thin white line on black come out too
# dark, so all the arithmetic is done on amounts of light and the result is put back on the curve at the end.

def to_light(stored):
    part = stored / 255
    return part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4


def to_stored(light):
    light = min(1.0, max(0.0, light))
    return round(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055))


LIGHT = [to_light(stored) for stored in range(256)]


def as_picture(pixels):
    """A PyMuPDF pixmap as a picture."""
    if pixels.n != 4 or not pixels.alpha:
        raise Problem("The logo must be a colour picture with a clear ground (a PNG with transparency).")
    width, height, stored = pixels.width, pixels.height, pixels.samples
    rows = []
    for y in range(height):
        row = stored[y * width * 4:(y + 1) * width * 4]
        solid = row[3::4]
        colours = [[LIGHT[value] for value in row[colour::4]] for colour in range(3)]
        # PyMuPDF hands out colours already multiplied by how solid the pixel is, on the screen's curve. For a
        # pixel that is fully solid or fully clear that is the amount of light wanted; the others are put right.
        for x in [x for x, part in enumerate(solid) if 0 < part < 255]:
            for colour in range(3):
                colours[colour][x] = LIGHT[min(255, round(row[x * 4 + colour] * 255 / solid[x]))] * solid[x] / 255
        rows.append(colours + [[part / 255 for part in solid]])
    return width, height, rows


def stored_rows(picture):
    """A picture as screen values: rows of (red, green, blue, how solid), each from 0 to 255."""
    return [[(*(to_stored(colour / solid) if part else 0 for colour in colours), part)
             for *colours, solid in zip(*row) for part in [min(255, round(solid * 255))]] for row in picture[2]]


def as_png(picture):
    import pymupdf as fitz
    # PyMuPDF wants colours multiplied by how solid the pixel is, and divides again as it writes the PNG.
    stored = bytes(round(value * part / 255) for row in stored_rows(picture) for *colours, part in row for value in (*colours, 255))
    return fitz.Pixmap(fitz.csRGB, picture[0], picture[1], stored, True).tobytes("png")


def as_bitmap(picture):
    """A picture the way an icon file keeps its smaller sizes: a plain Windows bitmap, bottom row first, each pixel
    as blue, green, red and how solid, followed by one bit per pixel for programs that know only clear and solid:
    it is set where the pixel is more clear than solid."""
    width, height, _ = picture
    rows = stored_rows(picture)[::-1]
    colours = bytes(value for row in rows for red, green, blue, part in row for value in (blue, green, red, part))
    clear = bytearray()
    for row in rows:
        bits = bytearray((width + 31) // 32 * 4)             # each row of bits fills whole groups of four bytes
        for x, pixel in enumerate(row):
            if pixel[3] < 128:
                bits[x // 8] |= 0x80 >> x % 8
        clear += bits
    return struct.pack("<IiiHHIIiiII", 40, width, 2 * height, 1, 32, 0, len(colours) + len(clear), 0, 0, 0, 0) + colours + bytes(clear)


def shape_box(picture):
    """Where the picture's shape begins and ends on each side: the place where it is half solid, to a fraction of
    a pixel. Returns left, top, right, bottom."""
    width, height, rows = picture
    across = [max(column) for column in zip(*(row[3] for row in rows))]
    down = [max(row[3]) for row in rows]

    def first_half(solid):
        for place, part in enumerate(solid):
            if part >= 0.5:
                before = solid[place - 1] if place else 0.0
                return place - 0.5 + (0.5 - before) / (part - before) if place else 0.0
        raise Problem("The logo shows nothing solid.")

    return first_half(across), first_half(down), width - first_half(across[::-1]), height - first_half(down[::-1])


def shrink(picture, box, size):
    """The part `box` (left, top, right, bottom, in pixels) of a picture as size x size pixels. Each new pixel is
    the average of the area it covers; what lies beyond the picture counts as clear."""
    width, height, rows = picture

    def cuts(start, end, limit):
        step = (end - start) / size
        return [min(max(start + place * step, 0.0), float(limit)) for place in range(size + 1)], step

    (xs, wide), (ys, tall) = cuts(box[0], box[2], width), cuts(box[1], box[3], height)

    def narrowed(values):
        # With the sum of everything left of each place, the sum over any stretch is one subtraction.
        before = [0.0, *accumulate(values)]
        sums = [before[int(x)] + (x - int(x)) * values[int(x)] if x < width else before[-1] for x in xs]
        return [(right - left) / wide for left, right in zip(sums, sums[1:])]

    narrow, out = {}, []
    for place in range(size):
        top, bottom = ys[place], ys[place + 1]
        sums = [[0.0] * size for _ in rows[0]]
        for y in range(int(top), min(height, math.ceil(bottom))):
            share = (min(bottom, y + 1) - max(top, y)) / tall
            if share > 0:
                if y not in narrow:
                    narrow[y] = [narrowed(values) for values in rows[y]]
                sums = [[total + share * value for total, value in zip(totals, values)]
                        for totals, values in zip(sums, narrow[y])]
        for y in [y for y in narrow if y < int(bottom)]:
            del narrow[y]
        out.append(sums)
    return size, size, out


def over(top, under):
    """One picture laid over another of the same size."""
    return top[0], top[1], [[[above + below * (1 - solid) for above, below, solid in zip(upper, lower, top_row[3])]
                             for upper, lower in zip(top_row, under_row)] for top_row, under_row in zip(top[2], under[2])]


# ---------------------------------------------------------------------------------------------------------------
# The marks: where they are in the picture, and how they are drawn afresh
# ---------------------------------------------------------------------------------------------------------------

def bar_corners(ends, grown=0.0):
    """The four corners of the bar, from its two ends as (x, y, thickness)."""
    (x0, y0, thick0), (x1, y1, thick1) = ends
    length = math.hypot(x1 - x0, y1 - y0)
    along_x, along_y = (x1 - x0) / length, (y1 - y0) / length
    x0, y0, x1, y1 = x0 - along_x * grown, y0 - along_y * grown, x1 + along_x * grown, y1 + along_y * grown
    half0, half1 = thick0 / 2 + grown, thick1 / 2 + grown
    return [(x0 + along_y * half0, y0 - along_x * half0), (x0 - along_y * half0, y0 + along_x * half0),
            (x1 - along_y * half1, y1 + along_x * half1), (x1 + along_y * half1, y1 - along_x * half1)]


def half_width(down, half_wide, half_tall, round_wide, round_tall):
    """Half the width of a rectangle with rounded corners, `down` from its middle; None above and below it."""
    if down >= half_tall:
        return None
    into_corner = down - (half_tall - round_tall)
    return half_wide if into_corner <= 0 else half_wide - round_wide * (1 - math.sqrt(1 - (into_corner / round_tall) ** 2))


def marks_in_row(y, tile):
    """The stretches of the picture's row y that show the zero or the bar, each with SPARE around it."""
    left, top, right, bottom = tile
    wide, tall = right - left, bottom - top
    middle_x, middle_y = left + MIDDLE[0] * wide, top + MIDDLE[1] * tall
    down = abs(y + 0.5 - middle_y)
    more = (LINE / 2 + SPARE) * wide
    found = []
    for half_wide, half_tall, round_wide, round_tall in RINGS:
        half_wide, half_tall = half_wide * wide, half_tall * tall
        round_wide, round_tall = round_wide * half_wide, round_tall * half_tall
        outside = half_width(down, half_wide + more, half_tall + more, round_wide + more, round_tall + more)
        inside = half_width(down, half_wide - more, half_tall - more, round_wide - more, round_tall - more)
        if outside is not None and inside is None:
            found.append((middle_x - outside, middle_x + outside))
        elif outside is not None:
            found += [(middle_x - outside, middle_x - inside), (middle_x + inside, middle_x + outside)]
    corners = bar_corners([(middle_x + x * wide, middle_y + down_by * tall, thick * wide) for x, down_by, thick in BAR], SPARE * wide)
    crossings = [x0 + (y + 0.5 - y0) * (x1 - x0) / (y1 - y0) for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1])
                 if y0 <= y + 0.5 < y1 or y1 <= y + 0.5 < y0]
    if crossings:
        found.append((min(crossings), max(crossings)))
    return found


def without_marks(picture, tile):
    """The picture with its zero and bar blanked, and a fifth channel that is 1 where they were."""
    width, height, rows = picture
    nowhere = [0.0] * width
    out = []
    for y, row in enumerate(rows):
        stretches = [(max(0, math.floor(start)), min(width, math.ceil(end))) for start, end in marks_in_row(y, tile)]
        row = [list(values) if stretches else values for values in (*row, nowhere)]
        for start, end in stretches:
            for values, blank in zip(row, (0.0, 0.0, 0.0, 0.0, 1.0)):
                values[start:end] = [blank] * (end - start)
        out.append(row)
    return width, height, out


def mended(small):
    """A small picture made from without_marks(): what the marks hid is made up from what shows around it."""
    size, _, rows = small
    seen = [[hidden <= 0.8 for hidden in row[4]] for row in rows]
    values = [[[value / (1 - hidden) if shows else 0.0 for value, hidden, shows in zip(channel, row[4], shown)]
               for channel in row[:4]] for row, shown in zip(rows, seen)]
    while not all(map(all, seen)):
        found = {}
        for y in range(size):
            for x in range(size):
                beside = [(y + dy, x + dx) for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1))
                          if not seen[y][x] and 0 <= y + dy < size and 0 <= x + dx < size and seen[y + dy][x + dx]]
                if beside:
                    found[y, x] = [sum(values[by][channel][bx] for by, bx in beside) / len(beside) for channel in range(4)]
        if not found:
            raise Problem("The marks cover the whole logo, so there is no tile to draw them on.")
        for (y, x), pixel in found.items():
            seen[y][x] = True
            for channel in range(4):
                values[y][channel][x] = pixel[channel]
    return size, size, values


def number(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def marks(size, rim):
    """The zero and the bar as SVG shapes for a logo of size x size pixels whose tile sits inside a clear rim. The
    two lines of the zero are one pixel thick and each lies on its own row or column of pixels."""
    tile = size - 2 * rim
    middle_x, middle_y = size / 2, round(rim + MIDDLE[1] * tile)
    lines, outer = [], None
    for half_wide, half_tall, round_wide, round_tall in RINGS:
        # A line one pixel thick is sharp when its middle is half a pixel from a whole number.
        reach_x, reach_y = math.floor(half_wide * tile) + 0.5, math.floor(half_tall * tile) + 0.5
        if outer:                                               # keep a dark pixel between the two lines
            reach_x, reach_y = min(reach_x, outer[0] - 2), min(reach_y, outer[1] - 2)
        outer = outer or (reach_x, reach_y)
        lines.append(f'<rect x="{number(middle_x - reach_x)}" y="{number(middle_y - reach_y)}" width="{number(2 * reach_x)}" '
                     f'height="{number(2 * reach_y)}" rx="{number(round_wide * reach_x)}" ry="{number(round_tall * reach_y)}"/>')
    # The bar is never thinner than a pixel and a half, or it would not read as red.
    corners = bar_corners([(middle_x + x * tile, middle_y + down * tile, max(1.5, thick * tile)) for x, down, thick in BAR])
    return [f'<g fill="none" stroke="{WHITE}" stroke-width="1">', *lines, "</g>",
            f'<polygon points="{" ".join(number(x) + "," + number(y) for x, y in corners)}" fill="{RED}"/>']


def drawing(size, shapes):
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}">', *shapes, "</svg>", ""])


def drawn(size, shapes):
    """SVG shapes as a picture of size x size pixels."""
    import pymupdf as fitz
    pixels = fitz.open(stream=drawing(size, shapes).encode("utf-8"), filetype="svg")[0].get_pixmap(alpha=True)
    if (pixels.width, pixels.height) != (size, size):
        raise Problem(f"The drawing for {size} pixels came out as {pixels.width} x {pixels.height}.")
    return as_picture(pixels)


# ---------------------------------------------------------------------------------------------------------------
# The files
# ---------------------------------------------------------------------------------------------------------------

def icon_file(pictures):
    """One .ico file from {size: bitmap or PNG}: a short table of contents followed by the pictures."""
    sizes = sorted(pictures)
    contents = struct.pack("<HHH", 0, 1, len(sizes))
    start = len(contents) + 16 * len(sizes)
    for size in sizes:
        contents += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(pictures[size]), start)   # 256 is written as 0
        start += len(pictures[size])
    return contents + b"".join(pictures[size] for size in sizes)


def icon_pictures(content):
    """The pictures inside an .ico file, as {size: the picture's own bytes}. Raises ValueError when the content is
    not a whole icon file of square pictures."""
    try:
        zero, kind, count = struct.unpack_from("<HHH", content, 0)
        if (zero, kind) != (0, 1) or not count:
            raise ValueError("it does not begin as an icon file does")
        pictures = {}
        for place in range(count):
            wide, tall, _, _, _, _, length, start = struct.unpack_from("<BBBBHHII", content, 6 + 16 * place)
            if wide != tall or not length or start + length > len(content):
                raise ValueError(f"picture {place + 1} of {count} in it is not square or not all there")
            pictures[wide or 256] = content[start:start + length]
        return pictures
    except struct.error:
        raise ValueError("it ends before its table of contents does") from None


def make(picture_file=PICTURE):
    """Every file to write, as {its place in the program folder: content}, and the icon's pictures as
    {size: bitmap or PNG}."""
    try:
        import pymupdf as fitz
    except ImportError as problem:
        raise Problem(f"Making the icons needs PyMuPDF, one of MarkZeroPDF's own requirements: {problem}") from None
    picture = as_picture(fitz.Pixmap(str(picture_file)))
    tile = shape_box(picture)
    wide, tall = tile[2] - tile[0], tile[3] - tile[1]
    if abs(wide / tall - 1) > 0.05:
        raise Problem(f"The shape in {picture_file} is {wide:.0f} x {tall:.0f} pixels. An icon needs a square one.")

    def fitted(size, rim):
        # The part of the picture that puts its tile exactly on the square inside the rim.
        across, down = wide / (size - 2 * rim), tall / (size - 2 * rim)
        return tile[0] - rim * across, tile[1] - rim * down, tile[2] + rim * across, tile[3] + rim * down

    bare = without_marks(picture, tile)
    made = {size: shrink(picture, fitted(size, rim), size) for size, rim in FROM_PICTURE.items()}
    made.update({size: over(drawn(size, marks(size, rim)), mended(shrink(bare, fitted(size, rim), size))) for size, rim in REDRAWN.items()})
    # The largest size is kept as a PNG, as Windows itself does. The others are plain bitmaps, because older parts
    # of Windows, the .NET Framework among them, misread a small size that is stored as a PNG.
    pictures = {size: as_png(picture) if size >= 256 else as_bitmap(picture) for size, picture in made.items()}
    if len(BROWSER) > BROWSER_READS or not set(BROWSER) <= set(pictures):
        raise Problem(f"The browsers' icon can hold at most {BROWSER_READS} of the sizes that are made, not {BROWSER}.")
    top_bar = drawing(TOP_BAR, [f'<rect width="{TOP_BAR}" height="{TOP_BAR}" rx="{number(CORNER * TOP_BAR)}" fill="{TILE}"/>', *marks(TOP_BAR, 0)])
    return {"packaging/app.ico": icon_file(pictures), "web/favicon.ico": icon_file({size: pictures[size] for size in BROWSER}),
            "web/logo.png": pictures[READ_ME], "web/logo-small.svg": top_bar.encode("utf-8")}, pictures


def main():
    files, pictures = make()
    for name, content in files.items():
        (HOME / name).write_bytes(content)
        print(f"{HOME / name}: {len(content):,} bytes")
    print("Sizes: " + ", ".join(f"{size} ({'redrawn' if size in REDRAWN else 'the picture'})" for size in sorted(pictures)))
    print("Of these, for browsers: " + ", ".join(str(size) for size in BROWSER))


if __name__ == "__main__":
    try:
        main()
    except Problem as problem:
        sys.exit(str(problem))
