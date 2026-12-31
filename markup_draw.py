"""Markup geometry. One display list drives the sheet overlay, the page images agents read and exported PDFs.

Every shape is computed here in displayed page points: the origin is the top left of the page as the reviewer
sees it, x runs right and y runs down. The browser turns the list into SVG and markup_pdf turns the same list
into PDF appearance streams, so a markup looks identical in all three places.
"""
import math
import re

import markup_measure as measure
import store
from store import Problem

SANS, BOLD = "helv", "hebo"
PAD = 3.0            # text inset inside a box, in points
LEADING = 1.2        # line height as a multiple of the font size
ASCENT = 0.93        # first baseline below the top inset, as a multiple of the font size
_faces = {}


class Face:
    """Advance widths and glyph numbers of a built-in font. The same font program is embedded on export."""

    def __init__(self, code):
        try:
            import pymupdf as fitz
        except ImportError:
            raise Problem("Markups require PyMuPDF. Run python -m pip install -r requirements.txt", 422)
        font = fitz.Font(code)
        self.code = code
        self.buffer = font.buffer
        self.glyph = {}
        self.advance = {}
        for point in font.valid_codepoints():
            number = font.has_glyph(point)
            if number:
                self.glyph[point] = number
                self.advance[point] = font.glyph_advance(point)

    def supported(self, text):
        """Replace characters this font cannot draw, so the screen never promises a glyph the PDF lacks."""
        return "".join(ch if ord(ch) in self.glyph else "?" for ch in text)

    def width(self, text, size):
        advance = self.advance
        return size * sum(advance.get(ord(ch), 0.5) for ch in text)


def face(code):
    found = _faces.get(code)
    if found is None:
        # Reading the font uses the PDF engine, so it shares that lock. Later calls skip it.
        with store.PDF_LOCK:
            found = _faces.get(code)
            if found is None:
                found = _faces[code] = Face(code)
    return found


def plain(text):
    """Normalize line ends and drop control characters. Tabs become spaces because PDF text has no tab stops."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return "".join(ch for ch in text if ch == "\n" or ord(ch) >= 32 and ord(ch) != 127)


def paragraphs(text, font):
    """The lines a text was typed in, with characters the font cannot draw replaced. A line break is not one of them."""
    return [font.supported(line) for line in plain(text).split("\n")]


def wrap(text, size, width, code=SANS):
    """Break text into lines no wider than width. Explicit line breaks are kept; long words are split."""
    font = face(code)
    lines = []
    for paragraph in paragraphs(text, font):
        line = ""
        for token in re.findall(r"\S+|\s+", paragraph):
            if font.width(line + token, size) <= width:
                line += token
                continue
            if token.isspace():
                # A break replaces the space that triggered it.
                lines.append(line.rstrip())
                line = ""
                continue
            if line.strip():
                lines.append(line.rstrip())
                line = ""
            while font.width(token, size) > width and len(token) > 1:
                cut = 1
                while cut < len(token) and font.width(token[:cut + 1], size) <= width:
                    cut += 1
                lines.append(token[:cut])
                token = token[cut:]
            line = token
        lines.append(line.rstrip())
    return lines


def text_height(lines, size):
    return len(lines) * size * LEADING + 2 * PAD


def fit_text_box(text, size, width):
    """Lines and the height a text box needs at this width."""
    lines = wrap(text, size, max(size, width - 2 * PAD))
    return lines, text_height(lines, size)


def natural_text_width(text, size, limit):
    """Width of the longest explicit line, bounded by limit, for boxes placed without a size."""
    font = face(SANS)
    longest = max((font.width(line, size) for line in paragraphs(text, font)), default=0)
    return min(limit, max(4 * size, longest + 2 * PAD + 1))


# --- path construction ---------------------------------------------------------------------------------------

def _arc(cx, cy, radius, start, sweep):
    """Cubic segments following a circular arc. Angles are in radians in the y-down display frame."""
    pieces = max(1, math.ceil(abs(sweep) / (math.pi / 2) - 1e-9))
    step = sweep / pieces
    k = 4 / 3 * math.tan(step / 4) * radius
    out = []
    a = start
    for _ in range(pieces):
        b = a + step
        ax, ay = cx + radius * math.cos(a), cy + radius * math.sin(a)
        bx, by = cx + radius * math.cos(b), cy + radius * math.sin(b)
        out.append(("C", ax - k * math.sin(a), ay + k * math.cos(a), bx + k * math.sin(b), by - k * math.cos(b), bx, by))
        a = b
    return out


def rect_path(x0, y0, x1, y1):
    return [("M", x0, y0), ("L", x1, y0), ("L", x1, y1), ("L", x0, y1), ("Z",)]


def round_rect_path(x0, y0, x1, y1, radius):
    r = max(0, min(radius, (x1 - x0) / 2, (y1 - y0) / 2))
    if r < .05:
        return rect_path(x0, y0, x1, y1)
    half = math.pi / 2
    return ([("M", x0 + r, y0), ("L", x1 - r, y0)] + _arc(x1 - r, y0 + r, r, -half, half) +
            [("L", x1, y1 - r)] + _arc(x1 - r, y1 - r, r, 0, half) +
            [("L", x0 + r, y1)] + _arc(x0 + r, y1 - r, r, half, half) +
            [("L", x0, y0 + r)] + _arc(x0 + r, y0 + r, r, math.pi, half) + [("Z",)])


def ellipse_path(x0, y0, x1, y1):
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    unit = _arc(0, 0, 1, 0, 2 * math.pi)
    scale = lambda x, y: (cx + rx * x, cy + ry * y)
    path = [("M", cx + rx, cy)]
    for _, ax, ay, bx, by, x, y in unit:
        path.append(("C", *scale(ax, ay), *scale(bx, by), *scale(x, y)))
    return path + [("Z",)]


def poly_path(points, closed=False):
    path = [("M", *points[0])] + [("L", *p) for p in points[1:]]
    return path + [("Z",)] if closed else path


def cloud_path(points, chord):
    """A revision cloud: outward scallops along a closed outline."""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    if area < 0:
        points = points[::-1]           # make the outline clockwise on screen so every scallop bulges outward
    sweep = math.radians(200)
    path = []
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-6:
            continue
        count = max(1, round(length / chord))
        ux, uy = (bx - ax) / length, (by - ay) / length
        nx, ny = uy, -ux                 # outward normal of a clockwise outline in a y-down frame
        span = length / count
        radius = span / (2 * math.sin(sweep / 2))
        inset = radius * math.cos(sweep / 2)   # negative past a half circle: the centre sits outside the edge
        for i in range(count):
            px, py = ax + ux * span * i, ay + uy * span * i
            if not path:
                path.append(("M", px, py))
            mx, my = px + ux * span / 2, py + uy * span / 2
            cx, cy = mx - nx * inset, my - ny * inset
            path.extend(_arc(cx, cy, radius, math.atan2(py - cy, px - cx), sweep))
    return path + [("Z",)] if path else []


def arrow_head(tail, tip, width, share=.9):
    """Triangle for a line ending at tip, and the point where the shaft should stop.

    share is the most of the line one head may take: a line with a head at each end gives each less than half.
    """
    length = math.hypot(tip[0] - tail[0], tip[1] - tail[1])
    if length < 1e-6:
        return None, tip
    ux, uy = (tip[0] - tail[0]) / length, (tip[1] - tail[1]) / length
    size = min(max(7.0, 4 * width + 4), length * share)
    half = size * .36
    bx, by = tip[0] - ux * size, tip[1] - uy * size
    head = [("M", *tip), ("L", bx - uy * half, by + ux * half), ("L", bx + uy * half, by - ux * half), ("Z",)]
    return head, (tip[0] - ux * size * .8, tip[1] - uy * size * .8)


STUB = 18.0                                     # the short straight piece of a callout arrow where it leaves its text box


def leader(rect, tip):
    """Route of a callout's arrow in page points: where it points, an elbow, and where it meets the text box.

    The arrow leaves the box from the side that faces its tip, so it never runs across the words: from the middle
    of the left or right side when the tip is mainly beside the box, and from the top or bottom edge when the tip
    is mainly above or below it. Moving the box or the tip picks the side again. A tip that lies on the box has
    nothing to draw, and the route is empty. web/markup-geometry.js draws the same route while a box is dragged.
    """
    x0, y0, x1, y1 = rect
    tx, ty = tip
    dx = x0 - tx if tx < x0 else tx - x1 if tx > x1 else 0.0        # how far the tip lies outside the box, each way
    dy = y0 - ty if ty < y0 else ty - y1 if ty > y1 else 0.0
    if not dx and not dy:
        return []
    if dx >= dy:
        side, out = (x0, -1) if tx < x0 else (x1, 1)
        cy = (y0 + y1) / 2
        return [tip, (side + out * min(STUB, dx / 2), cy), (side, cy)]
    edge, out = (y0, -1) if ty < y0 else (y1, 1)
    inset = min(4.0, (x1 - x0) / 2)
    foot = min(max(tx, x0 + inset), x1 - inset)
    if foot == tx:
        return [tip, (foot, edge)]                 # directly above or below: straight to the edge
    return [tip, (foot, edge + out * min(STUB, dy / 2)), (foot, edge)]


# --- display list --------------------------------------------------------------------------------------------

def _path(segments, stroke=None, fill=None, width=1.0, dash=None, opacity=1.0, blend=None, round_join=True, part=None):
    """A filled or stroked outline. part names the piece of the markup it belongs to, such as one arrow of a callout."""
    return dict(kind="path", segments=segments, stroke=stroke, fill=fill, width=width, dash=dash, opacity=opacity,
                blend=blend, round=round_join, part=part)


def _text(x, y, text, size, color, opacity, code=SANS, angle=0.0):
    """One line of text starting at (x, y) on its baseline, turned clockwise by angle degrees about that point."""
    return dict(kind="text", x=x, y=y, text=text, size=size, color=color, opacity=opacity, font=code, angle=angle)


def _dash(markup):
    w = max(markup["width"], .5)
    return [round(4 * w, 2), round(3 * w, 2)] if markup.get("dashed") else None


def _box_text(rect, markup, lines):
    x0, y0 = rect[0], rect[1]
    size = markup["size"]
    return [_text(x0 + PAD, y0 + PAD + size * ASCENT + i * size * LEADING, line, size, markup["color"], markup["opacity"])
            for i, line in enumerate(lines) if line]


def stamp_text_items(rect, markup):
    """A rubber-stamp frame with bold text scaled to the box. An optional second line carries a name or date."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    color, opacity = markup["color"], markup["opacity"]
    bold, sans = face(BOLD), face(SANS)
    title = bold.supported(" ".join(plain(markup["text"]).split()))
    note = sans.supported(" ".join(plain(markup.get("subtext", "")).split()))
    frame = max(1.0, min(4.0, h * .06))
    margin = frame * 2.6 + 2
    room_w, room_h = max(1.0, w - 2 * margin), max(1.0, h - 2 * margin)
    title_share = .62 if note else 1.0
    size = max(3.0, min(room_h * title_share * .95, room_w / max(bold.width(title, 1), .01)))
    note_size = max(2.5, min(room_h * (1 - title_share) * .8, size * .5, room_w / max(sans.width(note, 1), .01))) if note else 0
    block = size + (note_size * 1.35 if note else 0)
    top = y0 + (h - block) / 2
    items = []
    if markup.get("fill"):
        items.append(_path(round_rect_path(x0, y0, x1, y1, frame * 2.5), fill=markup["fill"], opacity=opacity))
    items.append(_path(round_rect_path(x0 + frame / 2, y0 + frame / 2, x1 - frame / 2, y1 - frame / 2, frame * 2.5),
                       stroke=color, width=frame, opacity=opacity))
    inner = frame * 1.9
    items.append(_path(round_rect_path(x0 + inner, y0 + inner, x1 - inner, y1 - inner, frame * 1.4),
                       stroke=color, width=max(.5, frame * .35), opacity=opacity))
    items.append(_text(x0 + (w - bold.width(title, size)) / 2, top + size * .82, title, size, color, opacity, BOLD))
    if note:
        items.append(_text(x0 + (w - sans.width(note, note_size)) / 2, top + size + note_size * 1.1, note, note_size,
                           color, opacity, SANS))
    return items


CAPTION_BACKING = .85     # a caption sits on a pale patch so it reads over the linework of a plan
AREA_FILL = .35           # an area's fill stays see-through so the sheet under it can still be read


def _caption(words, cx, cy, size, color, opacity, angle=0.0):
    """A caption centred on (cx, cy) and turned by angle degrees, on its backing patch."""
    font = face(SANS)
    words = font.supported(" ".join(plain(words).split()))
    half_w, half_h = font.width(words, size) / 2, size * .62
    turn = math.radians(angle)
    cos, sin = math.cos(turn), math.sin(turn)
    at = lambda x, y: (cx + x * cos - y * sin, cy + x * sin + y * cos)
    patch = [at(-half_w - 2, -half_h), at(half_w + 2, -half_h), at(half_w + 2, half_h), at(-half_w - 2, half_h)]
    start = at(-half_w, size * .36)
    return [_path(poly_path(patch, True), fill="#ffffff", opacity=opacity * CAPTION_BACKING, round_join=False, part="caption"),
            _text(start[0], start[1], words, size, color, opacity, angle=angle)]


def _along(a, b, words, size, color, opacity, clear):
    """A caption above the middle of the line from a to b, turned to read along it."""
    angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    # Drafting practice: a caption reads from the bottom of the sheet, or from its right side on an upright line.
    if angle >= 90: angle -= 180
    elif angle < -90: angle += 180
    turn = math.radians(angle)
    lift = size * .62 + 2 + clear                       # the patch clears the line by a couple of points
    cx, cy = (a[0] + b[0]) / 2 + math.sin(turn) * lift, (a[1] + b[1]) / 2 - math.cos(turn) * lift
    return _caption(words, cx, cy, size, color, opacity, angle)


def _tick(point, ux, uy, half, color, width, opacity):
    """A short cross stroke marking the end of a measured length."""
    return _path([("M", point[0] - uy * half, point[1] + ux * half), ("L", point[0] + uy * half, point[1] - ux * half)],
                 stroke=color, width=width, opacity=opacity)


def measure_items(markup, page_w, page_h, scale):
    """Display list for a measuring markup: its linework and the caption with what it reads."""
    kind = markup["type"]
    color, width, opacity, size = markup["color"], max(markup["width"], .25), markup["opacity"], markup["size"]
    dash = _dash(markup)
    points = [(p[0] * page_w, p[1] * page_h) for p in markup["points"]]
    reading = measure.read(markup, page_w, page_h, scale)
    words = measure.caption(markup, reading)
    half = max(4.0, 2 * width + 3)
    if kind == "dimension":
        a, b = points
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        head_a, stop_a = arrow_head(b, a, width, .42)
        head_b, stop_b = arrow_head(a, b, width, .42)
        items = [_path([("M", *stop_a), ("L", *stop_b)], stroke=color, width=width, dash=dash, opacity=opacity)]
        items += [_path(head, fill=color, opacity=opacity, round_join=False) for head in (head_a, head_b) if head]
        items += [_tick(a, ux, uy, half, color, width, opacity), _tick(b, ux, uy, half, color, width, opacity)]
        return items + _along(a, b, words, size, color, opacity, half)
    if kind == "polylength":
        items = [_path(poly_path(points), stroke=color, width=width, dash=dash, opacity=opacity)]
        for end, toward in ((points[0], points[1]), (points[-1], points[-2])):
            span = math.hypot(toward[0] - end[0], toward[1] - end[1])
            if span > 1e-6:
                items.append(_tick(end, (toward[0] - end[0]) / span, (toward[1] - end[1]) / span, half, color, width, opacity))
        # The caption rides the segment that holds the halfway point of the whole path.
        target, walked = measure.path_length(points) / 2, 0.0
        chosen = (points[0], points[1])
        for a, b in zip(points, points[1:]):
            span = math.hypot(b[0] - a[0], b[1] - a[1])
            if span > 1e-6:
                chosen = (a, b)
            if walked + span >= target and span > 1e-6:
                break
            walked += span
        return items + _along(chosen[0], chosen[1], words, size, color, opacity, width / 2)
    if kind == "area":
        items = []
        if markup.get("fill"):
            items.append(_path(poly_path(points, True), fill=markup["fill"], opacity=opacity * AREA_FILL))
        items.append(_path(poly_path(points, True), stroke=color, width=width, dash=dash, opacity=opacity))
        cx, cy = measure.label_point(points)
        return items + _caption(words, cx, cy, size, color, opacity)
    if kind == "angle":
        a, vertex, b = points
        items = [_path(poly_path([a, vertex, b]), stroke=color, width=width, dash=dash, opacity=opacity)]
        reach_a, reach_b = math.hypot(a[0] - vertex[0], a[1] - vertex[1]), math.hypot(b[0] - vertex[0], b[1] - vertex[1])
        radius = min(26.0 + 2 * width, reach_a * .6, reach_b * .6)
        start = math.atan2(a[1] - vertex[1], a[0] - vertex[0])
        sweep = (math.atan2(b[1] - vertex[1], b[0] - vertex[0]) - start + math.pi) % (2 * math.pi) - math.pi
        if abs(sweep) > 1e-4 and radius > 1:
            items.append(_path([("M", vertex[0] + radius * math.cos(start), vertex[1] + radius * math.sin(start))] +
                               _arc(vertex[0], vertex[1], radius, start, sweep), stroke=color, width=max(.5, width * .75), opacity=opacity))
        middle = start + sweep / 2
        font = face(SANS)
        half_w, half_h = font.width(font.supported(words), size) / 2 + 2, size * .62
        # Far enough along the bisector that the patch just clears the arc.
        out = radius + 4 + abs(math.cos(middle)) * half_w + abs(math.sin(middle)) * half_h
        return items + _caption(words, vertex[0] + out * math.cos(middle), vertex[1] + out * math.sin(middle), size, color, opacity)
    if kind == "radius":
        arc = measure.arc_through(*points)
        if not arc:
            return [_path(poly_path(points), stroke=color, width=width, dash=dash, opacity=opacity)] + _along(points[0], points[2], words, size, color, opacity, width / 2)
        cx, cy, radius, start, sweep = arc
        items = [_path([("M", *points[0])] + _arc(cx, cy, radius, start, sweep), stroke=color, width=width, dash=dash, opacity=opacity)]
        touch = points[1]
        if 0 <= cx <= page_w and 0 <= cy <= page_h:
            origin = (cx, cy)
            arm = max(3.0, 1.5 * width + 2)
            items.append(_path([("M", cx - arm, cy), ("L", cx + arm, cy), ("M", cx, cy - arm), ("L", cx, cy + arm)], stroke=color, width=max(.5, width * .75), opacity=opacity))
        else:
            # The centre is off the sheet. Show the direction to it with a short spoke.
            reach = min(radius, 60.0)
            origin = (touch[0] + (cx - touch[0]) / radius * reach, touch[1] + (cy - touch[1]) / radius * reach)
        head, stop = arrow_head(origin, touch, width)
        items.append(_path([("M", *origin), ("L", *stop)], stroke=color, width=max(.5, width * .75), opacity=opacity))
        if head:
            items.append(_path(head, fill=color, opacity=opacity, round_join=False))
        return items + _along(origin, touch, words, size, color, opacity, width / 2)
    # count: a numbered dot on every item counted
    bold = face(BOLD)
    radius = max(5.0, size * .62)
    items = []
    for number, (x, y) in enumerate(points, 1):
        digits = str(number)
        digit_size = min(size * .8, radius * 1.7 / max(bold.width(digits, 1), .01))
        items.append(_path(ellipse_path(x - radius, y - radius, x + radius, y + radius), stroke="#ffffff", fill=color, width=.75, opacity=opacity))
        items.append(_text(x - bold.width(digits, digit_size) / 2, y + digit_size * .36, digits, digit_size, "#ffffff", opacity, BOLD))
    if markup.get("text", "").strip():
        x, y = points[0]
        below = y - radius - size * 1.4 < 0                  # keep the label on the sheet when the first dot is at the top
        items += _caption(words, x, y + (radius + size * .9) * (1 if below else -1), size, color, opacity)
    return items


def build(markup, page_w, page_h, picture=None, scale=None):
    angle=markup.get("page_turn",0)
    if angle:
        import page_geometry
        unturned=page_geometry.moved(markup,-angle);unturned.pop("page_turn",None)
        w,h=(page_h,page_w) if angle in (90,270) else (page_w,page_h)
        return page_geometry.rotated_display(build(unturned,w,h,picture,scale),w,h,angle)
    return _build(markup,page_w,page_h,picture,scale)


def _build(markup,page_w,page_h,picture,scale):
    """Display list for one validated markup on a page of page_w by page_h points.

    picture is the stored image record of an image or image stamp. scale is the sheet's scale for a measurement.
    """
    kind = markup["type"]
    color, fill, width, opacity = markup["color"], markup.get("fill") or None, markup["width"], markup["opacity"]
    px = lambda p: (p[0] * page_w, p[1] * page_h)
    rect = None
    if markup.get("rect"):
        r = markup["rect"]
        rect = (r[0] * page_w, r[1] * page_h, r[2] * page_w, r[3] * page_h)
    stroke = color if width > 0 else None
    dash = _dash(markup)
    if kind in measure.TYPES:
        return measure_items(markup, page_w, page_h, scale)
    if kind == "highlight":
        if markup.get("paths"):
            # Drawn by hand with a wide tip. One stroke never darkens where it crosses itself.
            return [_path(poly_path([px(p) for p in stroke_points]), stroke=color, width=max(width, 1.0), opacity=opacity,
                          blend="multiply") for stroke_points in markup["paths"]]
        if markup.get("variant"):
            lines = []
            for q in markup["quads"]:
                a, b, c, d = [px(q[i:i + 2]) for i in range(0, 8, 2)]
                fraction = .5 if markup["variant"] == "StrikeOut" else .93
                x, y = (a[i] + fraction * (d[i] - a[i]) for i in (0, 1))
                dx, dy = (b[0] + fraction * (c[0] - b[0]) - x, b[1] + fraction * (c[1] - b[1]) - y)
                length = math.hypot(dx, dy)
                points = [(x, y)]
                if markup["variant"] == "Squiggly" and length:
                    count = min(2000, max(2, 2 * round(length / 4)))
                    for i in range(1, count):
                        wave = (i % 2) * min(1.5, length / count) / length
                        points.append((x + dx * i / count + dy * wave, y + dy * i / count - dx * wave))
                points.append((x + dx, y + dy))
                lines.append(_path(poly_path(points), stroke=color, width=1, opacity=opacity))
            return lines
        return [_path(poly_path([px(q[i:i + 2]) for i in range(0, 8, 2)], True), fill=color, opacity=opacity,
                      blend="multiply", round_join=False) for q in markup["quads"]]
    if kind == "rectangle":
        return [_path(rect_path(*rect), stroke=stroke, fill=fill, width=width, dash=dash, opacity=opacity, round_join=False)]
    if kind == "ellipse":
        return [_path(ellipse_path(*rect), stroke=stroke, fill=fill, width=width, dash=dash, opacity=opacity)]
    if kind == "cloud":
        x0, y0, x1, y1 = rect
        chord = max(6.0, min(16.0, 9 + 2 * width, (x1 - x0) / 2, (y1 - y0) / 2))
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [_path(cloud_path(corners, chord), stroke=color, fill=fill, width=max(width, .5), opacity=opacity)]
    if kind in ("line", "arrow"):
        a, b = px(markup["points"][0]), px(markup["points"][1])
        items = []
        end = b
        if kind == "arrow":
            head, end = arrow_head(a, b, width)
            if head:
                items.append(_path(head, fill=color, opacity=opacity, round_join=False))
        return [_path([("M", *a), ("L", *end)], stroke=color, width=max(width, .25), dash=dash, opacity=opacity)] + items
    if kind in ("polyline", "polygon"):
        if markup.get("variant") == "PolygonCloud":
            points = [px(p) for p in markup["points"]]
            # Bound the number of arcs even on unusually large engineering sheets.
            chord = max(min(16, 9 + 2 * width), measure.path_length(points, closed=True) / 4000)
            path = cloud_path(points, chord)
            if not path:
                raise Problem("A cloud needs distinct corners.")
            return [_path(path, stroke=color, fill=fill, width=max(width, .5), opacity=opacity)]
        closed = kind == "polygon"
        return [_path(poly_path([px(p) for p in markup["points"]], closed), stroke=stroke if closed else color,
                      fill=fill if closed else None, width=max(width, .25) if not closed else width, dash=dash, opacity=opacity)]
    if kind == "pen":
        return [_path(poly_path([px(p) for p in stroke_points]), stroke=color, width=max(width, .25), opacity=opacity)
                for stroke_points in markup["paths"]]
    if markup.get("variant") == "Text":
        x, y, right, bottom = rect
        w, h = right - x, bottom - y
        return [_path(rect_path(*rect), stroke=color, fill=fill, width=.8, opacity=opacity)] + [
            _path(poly_path([(x + w * .2, y + h * f), (x + w * .8, y + h * f)]),
                  stroke=color, width=.8, opacity=opacity) for f in (.3, .5, .7)]
    if kind in ("text", "callout"):
        lines, _ = fit_text_box(markup["text"], markup["size"], rect[2] - rect[0])
        items = []
        # Every arrow of a callout is its own part, so one can be picked and removed.
        for index, tip in enumerate(markup.get("tips") or []):
            route = leader(rect, px(tip))
            if not route:
                continue                # the box lies over the place this arrow points to
            head, end = arrow_head(route[1], route[0], max(width, 1))
            items.append(_path(poly_path([end] + route[1:]), stroke=color, width=max(width, .75), opacity=opacity, part=f"tip:{index}"))
            if head:
                items.append(_path(head, fill=color, opacity=opacity, round_join=False, part=f"tip:{index}"))
        if fill or stroke:
            items.append(_path(rect_path(*rect), stroke=stroke, fill=fill, width=width, dash=dash, opacity=opacity, round_join=False))
        return items + _box_text(rect, markup, lines)
    if kind == "image" or kind == "stamp" and markup.get("stamp"):
        if not picture:
            raise Problem("This picture is no longer stored in the workspace.", 409)
        fit = min((rect[2] - rect[0]) / picture["width"], (rect[3] - rect[1]) / picture["height"])
        w, h = picture["width"] * fit, picture["height"] * fit
        x, y = (rect[0] + rect[2] - w) / 2, (rect[1] + rect[3] - h) / 2
        return [dict(kind="image", rect=(x, y, x + w, y + h), stamp=picture["id"], sha256=picture["sha256"], opacity=opacity, part=None)]
    if kind == "stamp":
        return stamp_text_items(rect, markup)
    raise Problem("Unknown markup type")


def tab_items(rect, label, color, page_w, page_h):
    """A numbered tab on a text box that is linked to a comment, matching that comment's pin."""
    bold = face(BOLD)
    size, tall = 7.0, 11.0
    label = bold.supported(plain(label))[:14]
    wide = max(16.0, bold.width(label, size) + 7)
    x0, y0, x1, y1 = rect
    if y0 - tall >= 0: left, top = x0, y0 - tall              # on top of the box
    elif x0 - wide >= 0: left, top = x0 - wide, y0            # on its left side
    elif y1 + tall <= page_h: left, top = x0, y1              # underneath
    else: left, top = x1, y0                                  # on its right side
    left, top = max(0.0, min(left, page_w - wide)), max(0.0, min(top, page_h - tall))
    return [_path(round_rect_path(left, top, left + wide, top + tall, 2.5), stroke="#ffffff", fill=color, width=.75, part="tab"),
            _text(left + (wide - bold.width(label, size)) / 2, top + tall * .72, label, size, "#ffffff", 1.0, BOLD)]


def pin_items(x, y, label, color, page_w, page_h):
    """A numbered flag whose corner touches a comment pin, matching the pin shown on the sheet."""
    bold = face(BOLD)
    size, tall, gap = 7.0, 11.0, 3.0
    label = bold.supported(plain(label))[:14]
    wide = max(16.0, bold.width(label, size) + 7)
    right = x + wide <= page_w                  # flip the flag when it would leave the sheet
    up = y - tall - gap >= 0
    x0, x1 = (x, x + wide) if right else (x - wide, x)
    y0, y1 = (y - gap - tall, y - gap) if up else (y + gap, y + gap + tall)
    near_y = y1 if up else y0
    tail = [("M", x, y), ("L", x, near_y), ("L", x + (4 if right else -4), near_y), ("Z",)]
    return [_path(tail, fill=color, round_join=False),
            _path(round_rect_path(x0, y0, x1, y1, 2.5), stroke="#ffffff", fill=color, width=.75),
            _text(x0 + (wide - bold.width(label, size)) / 2, y0 + tall * .72, label, size, "#ffffff", 1.0, BOLD)]


def bounds(items):
    """Bounding box of a display list in displayed points, including stroke thickness."""
    xs, ys = [], []
    for item in items:
        if item["kind"] == "path":
            grow = item["width"] * (1.0 if item["round"] else 1.5) + .5 if item["stroke"] else .5
            for seg in item["segments"]:
                for i in range(1, len(seg), 2):
                    xs.extend((seg[i] - grow, seg[i] + grow))
                    ys.extend((seg[i + 1] - grow, seg[i + 1] + grow))
        elif item["kind"] == "text":
            font = face(item["font"])
            long, size = font.width(item["text"], item["size"]) + 1, item["size"]
            turn = math.radians(item.get("angle") or 0.0)
            cos, sin = math.cos(turn), math.sin(turn)
            for dx, dy in ((-1, -size * 1.1), (long, -size * 1.1), (long, size * .35), (-1, size * .35)):
                xs.append(item["x"] + dx * cos - dy * sin)
                ys.append(item["y"] + dx * sin + dy * cos)
        else:
            x0, y0, x1, y1 = item["rect"]
            xs.extend((x0, x1))
            ys.extend((y0, y1))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _number(value):
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def svg_path(segments):
    return " ".join(seg[0] + " ".join(_number(v) for v in seg[1:]) if len(seg) > 1 else seg[0] for seg in segments)


def for_browser(items):
    """Compact JSON primitives the sheet overlay turns into SVG elements."""
    out = []
    for item in items:
        if item["kind"] == "path":
            row = dict(k="path", d=svg_path(item["segments"]), o=round(item["opacity"], 4))
            if item["stroke"]:
                row.update(s=item["stroke"], w=round(item["width"], 3))
            if item["fill"]:
                row["f"] = item["fill"]
            if item["dash"]:
                row["dash"] = item["dash"]
            if item["blend"]:
                row["blend"] = item["blend"]
            if item["round"]:
                row["r"] = 1
            if item.get("part"):
                row["p"] = item["part"]
        elif item["kind"] == "text":
            row = dict(k="text", x=round(item["x"], 2), y=round(item["y"], 2), t=item["text"], z=round(item["size"], 3),
                       c=item["color"], o=round(item["opacity"], 4), b=int(item["font"] == BOLD))
            if item.get("angle"):
                row["a"] = round(item["angle"], 3)
        else:
            x0, y0, x1, y1 = item["rect"]
            row = dict(k="image", x=round(x0, 2), y=round(y0, 2), w=round(x1 - x0, 2), h=round(y1 - y0, 2),
                       stamp=item["stamp"], o=item["opacity"])
            if item.get("turn"):row["a"]=item["turn"]
        out.append(row)
    return out
