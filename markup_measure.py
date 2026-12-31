"""Sheet scales and what the measuring markups read from them.

A scale says how much real distance one point of the displayed page covers. Lengths, areas, angles, radii and
counts are worked out here from a markup's points, so the caption drawn on the sheet, the value an agent reads
and the note in an exported PDF are always the same number.
"""
import math

import store
from store import Problem

TYPES = ("dimension", "polylength", "area", "angle", "radius", "count")
LENGTH = {"in": .0254, "ft": .3048, "yd": .9144, "mi": 1609.344, "mm": .001, "cm": .01, "m": 1.0, "km": 1000.0}        # metres
AREA = {"sqin": .0254 ** 2, "sf": .3048 ** 2, "sy": .9144 ** 2, "ac": 4046.8564224, "sqmi": 1609.344 ** 2,
        "sqmm": 1e-6, "sqcm": 1e-4, "sqm": 1.0, "ha": 1e4, "sqkm": 1e6}                                               # square metres
SQUARE = {"in": "sqin", "ft": "sf", "yd": "sy", "mi": "sqmi", "mm": "sqmm", "cm": "sqcm", "m": "sqm", "km": "sqkm"}
FEET_INCHES = "ft-in"                                  # a way of writing feet: 12'-6 1/2"
LABELS = {"in": "in", "ft": "ft", "yd": "yd", "mi": "mi", "mm": "mm", "cm": "cm", "m": "m", "km": "km",
          "sqin": "sq in", "sf": "sf", "sy": "sy", "ac": "ac", "sqmi": "sq mi", "sqmm": "mm²", "sqcm": "cm²", "sqm": "m²",
          "ha": "ha", "sqkm": "km²", "deg": "°"}
PAPER = {"in": 72.0, "ft": 864.0, "mm": 72 / 25.4, "cm": 72 / 2.54}     # points in one unit measured on the paper
UNSCALED = dict(unit="in", per_point=1 / 72, exaggeration=1.0)          # a sheet with no scale measures its own paper
UNITS = {"dimension": tuple(LENGTH) + (FEET_INCHES,), "polylength": tuple(LENGTH) + (FEET_INCHES,),
         "radius": tuple(LENGTH) + (FEET_INCHES,), "area": tuple(AREA), "angle": (), "count": ()}
GROUPS = {"dimension": "length", "polylength": "length", "area": "area", "count": "count"}     # what is added up in totals
NAMES = {"in": "inches", "ft": "feet", "yd": "yards", "mi": "miles", "mm": "millimeters", "cm": "centimeters", "m": "meters",
         "km": "kilometers", FEET_INCHES: "feet and inches", "sqin": "square inches", "sf": "square feet", "sy": "square yards",
         "ac": "acres", "sqmi": "square miles", "sqmm": "square millimeters", "sqcm": "square centimeters", "sqm": "square meters",
         "ha": "hectares", "sqkm": "square kilometers"}


def choices():
    """The units on offer, for a screen or an agent that lets someone pick one.

    scale and paper are the units a sheet scale is stated in, length and area the units a measurement can report,
    square the area unit that goes with each length unit, labels how a unit is written beside a value and names
    how it is written out in full.
    """
    return dict(scale=list(LENGTH), paper=list(PAPER), length=list(UNITS["dimension"]), area=list(UNITS["area"]),
                square=dict(SQUARE), labels={**LABELS, FEET_INCHES: FEET_INCHES}, names=dict(NAMES))


def number(value):
    """A number as a person would write it: thousands separators and no trailing zeros."""
    text = f"{value:,.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _positive(value, name, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise Problem(f"scale.{name} must be a number from {low:g} to {high:g}")
    return float(value)


# --- scales ---------------------------------------------------------------------------------------------------

def drawing_scale(raw):
    """One annotation's scale, expressed per displayed inch on each axis."""
    if not isinstance(raw,dict) or set(raw)!={"unit","x","y"}:
        raise Problem("A drawing calibration requires unit, x and y.")
    unit=raw["unit"]
    if not isinstance(unit,str) or unit not in LENGTH:
        raise Problem("Use a supported length unit for drawing calibration.")
    x=_positive(raw["x"],"x",1e-9,1e12)
    y=_positive(raw["y"],"y",1e-9,1e12)
    if not 1e-6 <= x/y <= 1e6:
        raise Problem("Unsupported difference between the two measurement axes.")
    label=f"1 in = {x:.6g} {unit}"
    if not math.isclose(x,y,rel_tol=1e-7):label+=f" · vertical {y:.6g} {unit}"
    return dict(unit=unit, per_point=x/72, exaggeration=x/y, label=label, method="drawing")


def scale_record(raw, width, height):
    """Check a requested scale for a page of width by height points and return the record to store."""
    raw = dict(store.obj(raw))
    extra = set(raw) - {"paper", "paper_unit", "real", "unit", "ratio", "points", "distance", "exaggeration"}
    if extra:
        raise Problem("Unknown scale fields: " + ", ".join(sorted(extra)))
    unit = raw.get("unit")
    if not isinstance(unit, str) or unit not in LENGTH:
        raise Problem("scale.unit must be one of: " + ", ".join(LENGTH))
    forms = [k for k in ("points", "ratio", "real") if k in raw]
    if len(forms) != 1:
        raise Problem("Give the scale one way: paper and real (1 in = 20 ft), ratio (1:100), or points and distance to calibrate from the sheet.")
    stretch = _positive(raw.get("exaggeration", 1), "exaggeration", .001, 1000)
    record = dict(unit=unit, exaggeration=stretch)
    if forms[0] == "points":
        if set(raw) & {"paper", "paper_unit"}:
            raise Problem("Calibrating from points uses points, distance and unit only.")
        points = raw["points"]
        if not isinstance(points, list) or len(points) != 2:
            raise Problem("scale.points needs the two ends of a known distance: [[x, y], [x, y]]")
        ends = []
        for p in points:
            if (not isinstance(p, (list, tuple)) or len(p) != 2 or
                    any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in p)):
                raise Problem("scale.points must use page fractions from 0 to 1")
            ends.append([round(float(p[0]), 5), round(float(p[1]), 5)])
        if "distance" not in raw:
            raise Problem("scale.distance is the real distance between the two points.")
        distance = _positive(raw["distance"], "distance", 1e-9, 1e12)
        span = math.hypot((ends[1][0] - ends[0][0]) * width, (ends[1][1] - ends[0][1]) * height / stretch)
        if span < 2:
            raise Problem("Pick two points farther apart to calibrate the scale.")
        record.update(method="calibrated", per_point=distance / span, points=ends, distance=distance)
    elif "distance" in raw:
        raise Problem("scale.distance belongs with scale.points, the two ends of that distance.")
    elif forms[0] == "ratio":
        if set(raw) & {"paper", "paper_unit"}:
            raise Problem("A ratio scale uses ratio and unit only.")
        ratio = _positive(raw["ratio"], "ratio", 1e-6, 1e9)
        record.update(method="ratio", per_point=ratio * .0254 / 72 / LENGTH[unit], ratio=ratio)
    else:
        paper_unit = raw.get("paper_unit", "in")
        if not isinstance(paper_unit, str) or paper_unit not in PAPER:
            raise Problem("scale.paper_unit must be one of: " + ", ".join(PAPER))
        paper = _positive(raw.get("paper", 1), "paper", 1e-6, 1e6)
        real = _positive(raw["real"], "real", 1e-9, 1e12)
        record.update(method="paper", per_point=real / (paper * PAPER[paper_unit]), paper=paper, paper_unit=paper_unit, real=real)
    if not 1e-12 <= record["per_point"] <= 1e12:
        raise Problem("That scale is outside what a sheet can show.")
    record["label"] = scale_label(record)
    return record


def scale_label(scale):
    """The scale in words, for the toolbar and for an exported PDF."""
    if scale["method"] == "ratio":
        text = "1:" + number(scale["ratio"])
    elif scale["method"] == "paper":
        text = f"{number(scale['paper'])} {scale['paper_unit']} = {number(scale['real'])} {scale['unit']}"
    else:
        per_inch = float("%.5g" % (scale["per_point"] * 72))             # five figures are plenty for a picked distance
        text = "1 in = " + number(per_inch) + " " + scale["unit"] + " (calibrated)"
    if scale["exaggeration"] != 1:
        text += (", horizontal ×" if scale.get("swap_axes") else ", vertical ×") + number(scale["exaggeration"])
    return text


# --- geometry -------------------------------------------------------------------------------------------------

def path_length(points, closed=False):
    pairs = zip(points, points[1:] + points[:1]) if closed else zip(points, points[1:])
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairs)


def signed_area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


def polygon_area(points):
    return abs(signed_area(points))


def angle_between(a, vertex, b):
    """The angle at vertex between the rays to a and b, in degrees from 0 to 180."""
    ax, ay, bx, by = a[0] - vertex[0], a[1] - vertex[1], b[0] - vertex[0], b[1] - vertex[1]
    return math.degrees(abs(math.atan2(ax * by - ay * bx, ax * bx + ay * by)))


def arc_through(p1, p2, p3):
    """The circle through three points as (cx, cy, radius, start angle, sweep), or None when they lie in a line.

    The arc starts at p1, passes p2 and ends at p3. Angles are in radians in the frame the points are given in.
    """
    (x1, y1), (x2, y2), (x3, y3) = p1, p2, p3
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    chord = max(math.hypot(x3 - x1, y3 - y1), math.hypot(x2 - x1, y2 - y1), math.hypot(x3 - x2, y3 - y2))
    if chord <= 0 or abs(d) < 1e-12 * chord * chord:
        return None
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    radius = math.hypot(x1 - cx, y1 - cy)
    start, mid, end = (math.atan2(y - cy, x - cx) for x, y in (p1, p2, p3))
    turn = (end - start) % (2 * math.pi)
    sweep = turn if (mid - start) % (2 * math.pi) <= turn else turn - 2 * math.pi
    return cx, cy, radius, start, sweep


def sagitta(p1, p2, p3):
    """How far the middle point sits from the straight line between the other two."""
    chord = math.hypot(p3[0] - p1[0], p3[1] - p1[1])
    if chord <= 0:
        return 0.0
    return abs((p3[0] - p1[0]) * (p1[1] - p2[1]) - (p1[0] - p2[0]) * (p3[1] - p1[1])) / chord


def inside(point, ring):
    """Whether a point lies inside a closed outline."""
    x, y = point
    found = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            found = not found
    return found


def _edge_distance(point, ring):
    x, y = point
    best = math.inf
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        dx, dy = bx - ax, by - ay
        span = dx * dx + dy * dy
        t = 0.0 if span == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / span))
        best = min(best, math.hypot(x - ax - t * dx, y - ay - t * dy))
    return best


def label_point(ring):
    """A point well inside an outline for its caption: the centroid when that is inside, otherwise the roomiest spot."""
    area = signed_area(ring)
    if abs(area) > 1e-9:
        cx = sum((a[0] + b[0]) * (a[0] * b[1] - b[0] * a[1]) for a, b in zip(ring, ring[1:] + ring[:1])) / (6 * area)
        cy = sum((a[1] + b[1]) * (a[0] * b[1] - b[0] * a[1]) for a, b in zip(ring, ring[1:] + ring[:1])) / (6 * area)
    else:
        cx, cy = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
    if inside((cx, cy), ring):
        return cx, cy
    x0, y0 = min(p[0] for p in ring), min(p[1] for p in ring)
    x1, y1 = max(p[0] for p in ring), max(p[1] for p in ring)
    best, room = (cx, cy), -1.0
    for i in range(1, 16):
        for j in range(1, 16):
            spot = (x0 + (x1 - x0) * i / 16, y0 + (y1 - y0) * j / 16)
            if inside(spot, ring):
                clear = _edge_distance(spot, ring)
                if clear > room:
                    best, room = spot, clear
    return best


# --- reading a measurement ------------------------------------------------------------------------------------

def feet_inches(feet, places):
    """Feet written as feet and inches. More decimal places mean a finer fraction of an inch, down to 1/16."""
    step = (1, 2, 4, 8, 16)[max(0, min(places, 4))]
    total = round(abs(feet) * 12 * step)
    whole, part = divmod(total, step)
    whole_feet, inches = divmod(whole, 12)
    fraction = ""
    if part:
        common = math.gcd(part, step)
        fraction = f" {part // common}/{step // common}"
    return f"{'-' if feet < 0 and total else ''}{whole_feet:,}'-{inches}{fraction}\""


def amount(value, unit, places):
    """A value with its unit, as the caption shows it."""
    if unit == FEET_INCHES:
        return feet_inches(value, places)
    if unit == "deg":
        return f"{value:,.{places}f}°"
    return f"{value:,.{places}f} {LABELS[unit]}" if unit else f"{value:,.0f}"


def check_unit(kind, unit):
    """A measurement's own unit, or an empty string to follow the sheet's scale."""
    if not isinstance(unit, str):
        raise Problem("unit must be text such as ft or sf")
    unit = unit.strip().lower()
    if unit and unit not in UNITS[kind]:
        allowed = ", ".join(UNITS[kind])
        raise Problem(f"Report this {kind} in one of: {allowed}" if allowed else "An angle or a count has no unit to choose.")
    return unit


def read(markup, width, height, scale=None):
    """What a measuring markup reads on a page of width by height points. scale is the sheet's record or None.

    Returns its kind, the value in the reported unit, that unit, the text shown on the sheet, and whether the sheet
    has a scale. An area also reports its perimeter and a radius the length of its arc.
    """
    kind = markup["type"]
    places = markup.get("precision", 2)
    points = [(p[0] * width, p[1] * height) for p in markup["points"]]
    if kind == "count":
        return dict(kind="count", value=len(points), unit="", text=f"{len(points):,}", scaled=True)
    sheet = scale or UNSCALED
    per = sheet["per_point"]
    stretch = sheet.get("exaggeration") or 1.0
    real = [(x * per / stretch,y * per) if sheet.get("swap_axes") else (x * per, y * per / stretch) for x, y in points]            # the same points in the sheet's own unit
    if kind == "angle":
        value = angle_between(*real)
        return dict(kind="angle", value=round(value, 6), unit="deg", text=amount(value, "deg", places), scaled=True)
    base = sheet["unit"]
    result = dict(scaled=scale is not None)
    if kind == "area":
        unit = markup.get("unit") or SQUARE[base]
        value = polygon_area(real) * LENGTH[base] ** 2 / AREA[unit]
        around = path_length(real, True)
        result.update(kind="area", value=round(value, 6), unit=unit, text=amount(value, unit, places),
                      perimeter=round(around, 6), perimeter_unit=base, perimeter_text=amount(around, base, places))
        return result
    unit = markup.get("unit") or base
    shown = lambda length: length * LENGTH[base] / LENGTH["ft" if unit == FEET_INCHES else unit]
    if kind == "radius":
        arc = arc_through(*real)
        if not arc:                                                      # a stored curve the scale has since flattened
            result.update(kind="radius", value=None, unit=unit, text="R = ?")
            return result
        value, along = shown(arc[2]), shown(arc[2] * abs(arc[4]))
        result.update(kind="radius", value=round(value, 6), unit=unit, text="R = " + amount(value, unit, places),
                      arc=round(along, 6), arc_text=amount(along, unit, places))
        return result
    value = shown(path_length(real))
    result.update(kind="length", value=round(value, 6), unit=unit, text=amount(value, unit, places))
    return result


def caption(markup, reading):
    """The words drawn beside a measurement: its label, when it has one, and what it reads."""
    label = " ".join((markup.get("text") or "").split())
    return f"{label}: {reading['text']}" if label else reading["text"]


def totals(rows):
    """Add up lengths, areas and counts that share a label and a unit. Angles and radii are not totals."""
    groups = {}
    for row in rows:
        group = GROUPS.get(row["type"])
        if not group or row["value"] is None:
            continue
        key = (group, row["label"], row["unit"])
        entry = groups.setdefault(key, dict(kind=group, label=row["label"], unit=row["unit"], count=0, value=0.0, precision=0))
        entry["count"] += 1
        entry["value"] += row["value"]
        entry["precision"] = max(entry["precision"], row["precision"])
    out = []
    for entry in groups.values():
        entry["value"] = round(entry["value"], 6)
        entry["text"] = amount(entry["value"], entry["unit"], entry.pop("precision"))
        out.append(entry)
    return out
