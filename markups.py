"""Sheet markups, measurements, sheet scales and placed pictures. Reviewers and agents use the same validated operations.

A markup is a drawing on one page of a PDF source: a highlight, pen stroke, text box (a callout once it has
arrows), arrow, line, shape, cloud, stamp, picture or measurement. Positions are fractions of the displayed page
measured from its top left, the same frame as comment pins. The original PDF is never changed. Markups are stored
beside the review and written into a copy of the sheet on export.
"""
import base64
import hashlib
import json
import math
import os
import re
import tempfile
import time

import markup_draw as draw
import markup_measure as measure
import store
from store import Problem

# Viewers reload a sheet when one of these is logged for its review. The index and the query must list the same actions.
_SHEET_ACTIONS = "('markup.create','markup.update','markup.delete','scale.set')"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS markups(review TEXT NOT NULL REFERENCES reviews(id),id TEXT NOT NULL,version INTEGER NOT NULL,
    doc TEXT NOT NULL,page INTEGER NOT NULL,body TEXT NOT NULL,PRIMARY KEY(review,id));
CREATE INDEX IF NOT EXISTS markup_page ON markups(review,doc,page);
DROP INDEX IF EXISTS markup_events;
CREATE INDEX IF NOT EXISTS sheet_events ON events(review,seq) WHERE action IN {_SHEET_ACTIONS};
CREATE TABLE IF NOT EXISTS stamps(id TEXT PRIMARY KEY,body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scales(review TEXT NOT NULL REFERENCES reviews(id),doc TEXT NOT NULL,page INTEGER NOT NULL,
    body TEXT NOT NULL,PRIMARY KEY(review,doc,page));
"""

TEXT_BOXES = ("text", "callout")                # one kind of box: it is a callout while it has arrows
RECT_TYPES = ("rectangle", "ellipse", "cloud", "text", "callout", "stamp", "image")
PLACED = ("text", "callout", "stamp", "image")  # may be given a point instead of a box
POINT_RANGE = {"line": (2, 2), "arrow": (2, 2), "polyline": (2, 500), "polygon": (3, 500), "dimension": (2, 2),
               "polylength": (2, 500), "area": (3, 500), "angle": (3, 3), "radius": (3, 3), "count": (1, 500)}
TYPES = ("highlight", "pen", "text", "callout", "arrow", "line", "rectangle", "ellipse", "cloud", "polyline", "polygon",
         "stamp", "image") + measure.TYPES
WORDED = ("text", "callout", "stamp", "highlight") + measure.TYPES
COLORS = {"red": "#e02424", "orange": "#f97316", "yellow": "#ffe600", "green": "#15803d", "blue": "#1d4ed8",
          "purple": "#7e22ce", "magenta": "#db2777", "cyan": "#0891b2", "black": "#000000", "white": "#ffffff",
          "gray": "#64748b", "grey": "#64748b"}
STYLE = dict(color=COLORS["red"], fill="", width=2.0, opacity=1.0, size=12.0, dashed=False)
TYPE_STYLE = {"highlight": dict(color=COLORS["yellow"], opacity=.4, width=0.0),
              "text": dict(fill="#ffffff", width=1.0), "callout": dict(fill="#ffffff", width=1.0),
              **{kind: dict(color=COLORS["blue"], width=1.5, size=10.0) for kind in measure.TYPES},
              "area": dict(color=COLORS["blue"], width=1.5, size=10.0, fill="#cfe2ff")}
HIGHLIGHT_WIDTH = 12.0                          # a highlight drawn by hand, when no width is given
TEXT_STAMPS = [("approved", "APPROVED", COLORS["green"]), ("approved-as-noted", "APPROVED AS NOTED", COLORS["green"]),
               ("reviewed", "REVIEWED", COLORS["blue"]), ("revise-resubmit", "REVISE AND RESUBMIT", COLORS["red"]),
               ("rejected", "REJECTED", COLORS["red"]), ("not-approved", "NOT APPROVED", COLORS["red"]),
               ("for-review", "FOR REVIEW", COLORS["blue"]), ("addressed", "ADDRESSED", COLORS["green"]),
               ("not-addressed", "NOT ADDRESSED", COLORS["red"]), ("preliminary", "PRELIMINARY", "#b45309"),
               ("not-for-construction", "NOT FOR CONSTRUCTION", COLORS["red"]), ("draft", "DRAFT", COLORS["gray"]),
               ("final", "FINAL", COLORS["green"]), ("void", "VOID", COLORS["red"])]
MAX_STAMP_BYTES = 10 * 1024 * 1024
MAX_POINTS = 6000
MAX_PAGE = 1_000_000                            # no PDF has more sheets; a larger number is a mistake, not a page
MAX_TIPS = 20
MAX_TEXT = 4000
MAX_BATCH = 500
MAX_WIDTH = 60
EVENTS = ("markup.create", "markup.update", "markup.delete")
EDITABLE = {"rect", "points", "tip", "tips", "quads", "paths", "text", "subtext", "stamp", "image", "color", "fill", "width",
            "opacity", "size", "dashed", "comment", "pdf_note", "fit", "unit", "calibration", "precision", "z"}
MAX_Z, Z_PLACES = 1e9, 6                        # stacking positions stay well inside what a JSON number holds exactly
ORDERS = ("front", "forward", "backward", "back")
# Markups are listed and drawn from the bottom of each sheet's stack to the top. Ties keep the order they were made in.
STACKED = " ORDER BY doc,page,json_extract(body,'$.z'),rowid"

OPS = {
 "markups_list": ("List the markups drawn on a review's PDF sheets: highlights, pen strokes, text boxes, callouts, arrows, lines, shapes, clouds, stamps, pictures and measurements. Filter by doc and page. Each row has its id, version, type, text, colors and box [left,top,right,bottom] as page fractions, and a measurement also has measure with what it reads. Rows come sheet by sheet from the bottom of each sheet's stack to the top: a later row is drawn over an earlier one, and z is its place. Long outlines are summarized; read one with markup_get.", ["review"], ["doc", "page", "render"]),
 "markup_get": ("Read one markup with its full geometry and current version.", ["review", "id"], ["render"]),
 "markup_create": ("Draw a markup on a PDF sheet, exactly as the reviewer's Markup tools do. Set markup.doc, markup.page and markup.type. Coordinates are fractions from 0 to 1 of the displayed page from its top left, the same frame as pins and source_read images. Use rect [left,top,right,bottom] for rectangle, ellipse, cloud, text, callout, stamp, image and an area highlight. Use points [[x,y],...] for arrow (tail then head), line, polyline, polygon and pen, and paths for a highlight drawn by hand. A text box becomes a callout when it has tips, one [x,y] for each arrow. For text, callout, stamp and image you may give at [x,y] instead of rect and the size is chosen for you. To mark words printed on the sheet, set find to the exact text: highlight covers every match unless occurrence picks one, and rectangle, ellipse or cloud surround the chosen occurrence. For a stamp set stamp to an id from stamps_list, or set text for custom wording. For an image set image to an id from image_add. To measure, use points with dimension (two ends), polylength (a path), area (corners), angle (end, corner, end), radius (three points along the curve) or count (one point for each item); the sheet's scale from scale_set turns them into real distances and the result's measure says what was read. Read the sheet with source_read first and check the result with source_read afterwards.", ["review", "markup"], ["render"]),
 "markup_update": ("Move, resize, restyle or reword a markup using its current version. Send only the fields to change, for example rect, points, tips, text, color, fill, width, opacity, size, dashed, unit, precision or comment. Setting tips adds or removes a text box's arrows. Changing only the rect of a callout moves its text box: the arrows keep pointing where they did and leave the box from whichever side now faces them. Send tips as well to move where they point.", ["review", "id", "version", "changes"], ["render"]),
 "markup_order": ("Change which markups lie on top of others on their sheet, as Bring to front and Send to back do in the reviewer's right-click menu. ids names the markups to move and to is front (above everything on the sheet), back (below everything), forward (above the next markup that overlaps it) or backward (below the next markup that overlaps it). Markups are listed from the bottom of each sheet's stack to the top, and each row's z is its place in it. Returns the markups whose place changed.", ["review", "ids", "to"], ["render"]),
 "markup_delete": ("Erase one markup from its sheet using its current version. The source PDF and the activity history are kept.", ["review", "id", "version"], []),
 "markup_batch": ("Apply several markup changes together, for example to paste, move, restyle or erase a group. Use action=create with markup, action=update with id, version and changes, or action=delete with id and version. The single-key create/update/delete objects are also accepted. Either every change is saved or none is. Returns one result for each action, in order.", ["review", "actions"], ["render"]),
 "stamps_list": ("List the stamp library: built-in text stamps such as APPROVED or REVISE AND RESUBMIT, and image stamps the team uploaded. Use an id as markup.stamp in markup_create.", [], []),
 "stamp_add": ("Add a PNG or JPEG image to the workspace stamp library, for example a seal, signature or company stamp. Supply the file as base64 content. Returns the stamp id to use in markup_create.", ["name", "content"], []),
 "stamp_delete": ("Remove an image stamp from the library. Stamps already placed on sheets stay as they are.", ["id"], []),
 "image_add": ("Store a PNG or JPEG picture, such as a screenshot or photo, so it can be placed on a sheet. Supply the file as base64 content. Returns the picture id to use as markup.image in markup_create with type image. The picture is not added to the stamp library.", ["name", "content"], []),
 "scale_get": ("Read the scale of a PDF sheet: how distance on the paper relates to real distance. Omit page to list every sheet of the source that has a scale. A sheet without a scale measures its own paper in inches. With page it also lists the units a scale or a measurement can use.", ["review", "doc"], ["page"]),
 "scale_set": ("Set the scale of a PDF sheet so its measurements read real distances. Give scale as {paper, paper_unit, real, unit} for a stated scale such as 1 in = 20 ft, as {ratio, unit} for 1:100, or as {points, distance, unit} to calibrate from two points on this page that are a known distance apart. Add exaggeration for a profile or cross section whose vertical scale is that many times larger. Set all_pages, or list pages, to give other sheets of the same PDF the same scale. A null scale removes it. Measurements already on those sheets are worked out again.", ["review", "doc", "page", "scale"], ["pages", "all_pages"]),
 "measurements_list": ("List what the measuring markups read: every length, area, angle, radius and count with its label, sheet and value, and totals of the lengths, areas and counts that share a label and unit. Filter by doc and page.", ["review"], ["doc", "page"]),
}
WORKSPACE_OPS = store.PICTURE_OPS                                # pictures belong to the workspace, not to one review
assert set(OPS) == store.MARKUP_READS | store.MARKUP_WRITES, "store.py and markups.py must list the same operations"


def _fields_schema(edit):
    """The fields of a markup, for agents and API clients."""
    number = lambda low, high: {"type": "number", "minimum": low, "maximum": high}
    point = {"type": "array", "items": number(0, 1), "minItems": 2, "maxItems": 2}
    fields = {
        "rect": {"type": "array", "items": number(0, 1), "minItems": 4, "maxItems": 4, "description": "[left, top, right, bottom] as page fractions."},
        "points": {"type": "array", "items": point, "minItems": 1, "description": "[[x,y],...]. Arrow, line and dimension take two points; an arrow points at the second. Angle takes end, corner, end. Radius takes three points along the curve. Count takes one point for each item."},
        "tips": {"type": "array", "items": point, "maxItems": MAX_TIPS, "description": "Text box or callout: where each arrow points. An empty list removes the arrows."},
        "tip": {**point, "description": "Shorthand for tips with a single arrow."},
        "quads": {"type": "array", "items": {"type": "array", "items": number(0, 1), "minItems": 8, "maxItems": 8}, "description": "Area highlight only: four corners per region, clockwise from the top left."},
        "paths": {"type": "array", "items": {"type": "array", "items": point, "minItems": 2}, "description": "Pen, or a highlight drawn by hand: one list of points per stroke."},
        "text": {"type": "string", "maxLength": MAX_TEXT, "description": "Words for a text box, callout or text stamp, or a short label for a measurement such as Sidewalk."},
        "subtext": {"type": "string", "description": "Text stamp only: a small second line such as a name and date."},
        "stamp": {"type": "string", "description": "Stamp id from stamps_list."},
        "image": {"type": "string", "description": "Image only: picture id from image_add."},
        "color": {"type": "string", "description": "Line and text color as #rrggbb or a name: red, orange, yellow, green, blue, purple, black, white, gray."},
        "fill": {"type": "string", "description": "Fill color, or an empty string for none."},
        "width": number(0, MAX_WIDTH) | {"description": "Line width in points. 0 removes the border of a text box. A highlight drawn by hand is usually 8 to 24."},
        "opacity": number(.05, 1),
        "size": number(4, 144) | {"description": "Font size in points."},
        "dashed": {"type": "boolean"},
        "fit": {"type": "boolean", "description": "Text box or callout: true keeps the box exactly as tall as its words (the default). false keeps the height of rect, growing only when the words need more room."},
        "unit": {"type": "string", "description": "Measurement only: the unit to report in. Lengths: " + ", ".join(measure.UNITS["dimension"]) + ". Areas: " + ", ".join(measure.UNITS["area"]) + ". An empty string follows the sheet's scale."},
        "calibration": {"type": ["object","null"], "description": "Override the sheet for this one measurement. x and y are real units per inch of displayed paper. Set null to follow the sheet scale.",
                        "required":["unit","x","y"], "additionalProperties":False,
                        "properties":{"unit":{"type":"string","enum":list(measure.LENGTH)}, "x":number(1e-9,1e12), "y":number(1e-9,1e12)}},
        "precision": {"type": "integer", "minimum": 0, "maximum": 4, "description": "Measurement only: decimal places in the caption."},
        "comment": {"type": "string", "description": "ID of a review comment this markup illustrates, or an empty string."},
        "pdf_note": {"type": "string", "maxLength": 8000, "description": "Public note stored in this drawing’s PDF Contents. Use text for a text box, sticky note, callout or measurement. Empty string clears a drawing note."},
        "z": {"type": "number", "minimum": -MAX_Z, "maximum": MAX_Z, "description": "Place in the sheet's stack: a markup with a higher z is drawn on top of one with a lower z. A new markup goes on top unless z is given. markup_order moves a markup forward or back without working out numbers."},
    }
    if not edit:
        fields["variant"] = {"type": "string", "enum": ["Text", "Underline", "StrikeOut", "Squiggly", "PolygonCloud"],
                             "description": "PDF sticky note (text), revision cloud (polygon) or decoration (area highlight)."}
        fields = {"id": {"type": "string"}, "doc": {"type": "string", "description": "PDF source ID."},
                  "page": {"type": "integer", "minimum": 1}, "type": {"type": "string", "enum": list(TYPES), "description": "Use dimension for a two-point distance. The service normalizes an incoming distance alias to dimension."},
                  "at": {**point, "description": "Instead of rect: top-left of a text box or callout, or the centre of a stamp or image."},
                  "find": {"type": "string", "description": "Exact words printed on the sheet to mark."},
                  "occurrence": {"type": "integer", "minimum": 1, "description": "Which match of find to surround. Defaults to the first."}} | fields
    return {"type": "object", "properties": fields, "required": [] if edit else ["doc", "page", "type"], "additionalProperties": False}


def adjust_schema(name, props):
    """Describe markup, scale and measurement fields for agents and API clients."""
    if "render" in props:
        props["render"]["description"] = "Include drawing primitives for a viewer. Agents normally omit this."
    if "page" in props:
        props["page"]["minimum"] = 1
    if "markup" in props:
        props["markup"] = _fields_schema(False)
    if "changes" in props:
        props["changes"] = _fields_schema(True)
    if "actions" in props:
        key = {"id": {"type": "string"}, "version": {"type": "integer", "minimum": 1}}
        props["actions"].update(minItems=1, maxItems=MAX_BATCH, items={"type": "object", "minProperties": 1, "maxProperties": 1, "additionalProperties": False, "properties": {
            "create": _fields_schema(False),
            "update": {"type": "object", "properties": key | {"changes": _fields_schema(True)}, "required": ["id", "version", "changes"], "additionalProperties": False},
            "delete": {"type": "object", "properties": key, "required": ["id", "version"], "additionalProperties": False}}})
        # Discriminated actions work with agents whose tool schema requires
        # named fields. The compact single-key form remains valid for clients.
        legacy = props["actions"]["items"]
        # Declare the compact named properties on the item itself for
        # schema readers that enumerate object fields before resolving oneOf.
        variants = [{"maxProperties": 1, "anyOf": [{"required": [k]} for k in legacy["properties"]]}]
        for verb, schema in legacy["properties"].items():
            fields = {"markup": schema} if verb == "create" else schema["properties"]
            variants.append({"type": "object", "additionalProperties": False,
                             "properties": {"action": {"type": "string", "enum": [verb]}, **fields},
                             "required": ["action", *fields]})
        props["actions"]["items"] = {"type": "object", "properties": legacy["properties"], "oneOf": variants}
    if "scale" in props:
        point = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "minItems": 2, "maxItems": 2}
        props["scale"] = {"type": ["object", "null"], "additionalProperties": False, "required": ["unit"], "properties": {
            "unit": {"type": "string", "enum": list(measure.LENGTH), "description": "The unit real distances are reported in."},
            "paper": {"type": "number", "exclusiveMinimum": 0, "description": "A length on the paper. Defaults to 1."},
            "paper_unit": {"type": "string", "enum": list(measure.PAPER), "description": "Unit of the paper length. Defaults to in."},
            "real": {"type": "number", "exclusiveMinimum": 0, "description": "The real distance that paper length stands for, in unit."},
            "ratio": {"type": "number", "exclusiveMinimum": 0, "description": "100 for a 1:100 drawing."},
            "points": {"type": "array", "items": point, "minItems": 2, "maxItems": 2, "description": "The two ends of a known distance on this page, as page fractions."},
            "distance": {"type": "number", "exclusiveMinimum": 0, "description": "The real distance between those two points, in unit."},
            "exaggeration": {"type": "number", "minimum": .001, "maximum": 1000, "description": "Vertical exaggeration of a profile or cross section. 10 when 1 in = 40 ft across and 1 in = 4 ft up. Defaults to 1."}}}
    if "pages" in props:
        props["pages"].update(items={"type": "integer", "minimum": 1}, description="Other pages of this source to give the same scale.")
    if name == "markup_order":
        props["ids"].update(items={"type": "string"}, minItems=1, maxItems=MAX_BATCH, description="Markup IDs to move. Those on the same sheet keep their order among themselves.")
        props["to"].update(enum=list(ORDERS), description="front, forward, backward or back.")
    if "all_pages" in props:
        props["all_pages"]["description"] = "Give every page of this source the same scale."


# --- validation ----------------------------------------------------------------------------------------------

def _fraction(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or not -1e-9 <= value <= 1 + 1e-9:
        raise Problem(f"{name} must use page fractions from 0 to 1")
    return round(min(1.0, max(0.0, float(value))), 5)


def _point(value, name="A point"):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise Problem(f"{name} must be [x, y]")
    return [_fraction(value[0], name), _fraction(value[1], name)]


def _rect(value, name="rect"):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise Problem(f"{name} must be [left, top, right, bottom]")
    x0, y0, x1, y1 = (_fraction(v, name) for v in value)
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    return [x0, y0, x1, y1]


def _points(value, least, most, name="points"):
    if not isinstance(value, list) or not least <= len(value) <= most:
        raise Problem(f"{name} needs {least} to {most} points" if least != most else f"{name} needs exactly {least} points")
    return [_point(p, name) for p in value]


def _strokes(paths, name):
    """Freehand strokes for a pen markup or a highlight drawn by hand."""
    if not isinstance(paths, list) or not 1 <= len(paths) <= 60:
        raise Problem("paths needs 1 to 60 strokes")
    strokes = [_points(path, 2, MAX_POINTS, name) for path in paths]
    if sum(len(s) for s in strokes) > MAX_POINTS:
        raise Problem(f"A pen markup holds at most {MAX_POINTS} points. Split it into several strokes.")
    return strokes


def _number(value, name, low, high, places=3):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise Problem(f"{name} must be a number from {low:g} to {high:g}")
    return round(float(value), places)


def _color(value, name, optional=False):
    if not isinstance(value, str):
        raise Problem(f"{name} must be a color such as #e02424")
    value = value.strip().lower()
    if optional and value in ("", "none", "transparent"):
        return ""
    value = COLORS.get(value, value)
    if not re.fullmatch(r"#[0-9a-f]{6}", value):
        raise Problem(f"{name} must be #rrggbb or one of: " + ", ".join(sorted(set(COLORS) - {'grey'})))
    return value


def box_of(markup):
    """Bounding box of the geometry as page fractions."""
    xs, ys = [], []
    for key in ("rect", "tip"):
        values = markup.get(key) or []
        xs.extend(values[0::2]); ys.extend(values[1::2])
    for key in ("points", "tips"):
        for p in markup.get(key) or []:
            xs.append(p[0]); ys.append(p[1])
    for q in markup.get("quads") or []:
        xs.extend(q[0::2]); ys.extend(q[1::2])
    for path in markup.get("paths") or []:
        for p in path:
            xs.append(p[0]); ys.append(p[1])
    return [min(xs), min(ys), max(xs), max(ys)]


def anchor(markup):
    """The point a viewer should look at: where an arrow or a callout's first arrow points, otherwise the middle of the markup."""
    tips = markup.get("tips") or ([markup["tip"]] if markup.get("tip") else [])
    if markup["type"] in TEXT_BOXES and tips:
        return list(tips[0])
    if markup["type"] == "arrow":
        return markup["points"][1]
    x0, y0, x1, y1 = box_of(markup)
    return [round((x0 + x1) / 2, 5), round((y0 + y1) / 2, 5)]


def page_size(source, page):
    if not source.get("pages"):
        raise Problem("Markups go on PDF sheets. Choose a PDF source.")
    if type(page) is not int or not 1 <= page <= len(source["pages"]):
        raise Problem("Page outside this source")
    size = source["pages"][page - 1]
    return float(size["w"]), float(size["h"])


def stamp_record(db, id, *, active=False, what="Stamp not found in the library. Call stamps_list for the available stamps."):
    """A stored picture. With active, only one that is in the stamp library now."""
    row = db.execute("SELECT body FROM stamps WHERE id=?", (store.key(id),)).fetchone()
    stamp = json.loads(row[0]) if row else None
    if not stamp or active and (stamp.get("deleted") or stamp.get("library") is False):
        raise Problem(what, 404)
    return stamp


def _picture_of(db, body, cache=None):
    """The stored picture a stamp or image markup shows, or None for one that draws no picture."""
    id = body.get("stamp") or body.get("image")
    if not id:
        return None
    found = cache.setdefault("pictures", {}) if cache is not None else {}
    if id not in found:
        found[id] = stamp_record(db, id)
    return found[id]


def _centred(picture, cx, cy, width, height, share):
    """A box for a picture centred on a point at its natural size, no larger than a share of the page."""
    fit = min(picture["width"] * .75, width * share) / picture["width"]      # 96 pixels to the inch, in points
    fit = min(fit, height * share / picture["height"])
    w, h = picture["width"] * fit, picture["height"] * fit
    x0 = min(max(0.0, cx - w / 2 / width), max(0.0, 1 - w / width))
    y0 = min(max(0.0, cy - h / 2 / height), max(0.0, 1 - h / height))
    return [round(v, 5) for v in (x0, y0, min(1.0, x0 + w / width), min(1.0, y0 + h / height))]


def clean(db, review, raw, previous=None, *, actor="", source=None):
    """Validate a new markup, or changes applied to a saved one, and return the complete stored body."""
    raw = dict(store.obj(raw))
    create = previous is None
    allowed = EDITABLE | {"variant", "id", "doc", "page", "type", "at", "find", "occurrence"} if create else EDITABLE
    if set(raw) - allowed:
        raise Problem("Unknown or read-only markup fields: " + ", ".join(sorted(set(raw) - allowed)))
    if not create and not raw:
        raise Problem("Supply at least one change")
    kind = raw.get("type") if create else previous["type"]
    # Accept the measurement name as well as the PDF drawing term. Canonicalize
    # at intake so batch creates, undo, takeoffs and export share a single type.
    if kind == "distance": kind = "dimension"
    if kind not in TYPES:
        raise Problem("Unknown markup type. Use one of: " + ", ".join(TYPES))
    boxed, measured = kind in TEXT_BOXES, kind in measure.TYPES
    body = dict(STYLE, **TYPE_STYLE.get(kind, {}), text="", comment="", author=actor) if create else dict(previous)
    if create:
        source = source or store.source(db, review, raw.get("doc"))
        body.update(doc=source["id"], page=raw.get("page"), type=kind)
    else:
        source = store.source(db, review, body["doc"])
    width, height = page_size(source, body["page"])

    # Style shared by every type.
    if "color" in raw: body["color"] = _color(raw["color"], "color")
    if "fill" in raw: body["fill"] = _color(raw["fill"], "fill", optional=True)
    if "width" in raw: body["width"] = _number(raw["width"], "width", 0, MAX_WIDTH)
    if "opacity" in raw: body["opacity"] = _number(raw["opacity"], "opacity", .05, 1)
    if "size" in raw: body["size"] = _number(raw["size"], "size", 4, 144)
    if "dashed" in raw:
        if type(raw["dashed"]) is not bool: raise Problem("dashed must be true or false")
        body["dashed"] = raw["dashed"]
    if "z" in raw:
        body["z"] = _number(raw["z"], "z", -MAX_Z, MAX_Z, Z_PLACES)
    elif create:
        body["z"] = top_of(db, review, body["doc"], body["page"]) + 1.0
    if "pdf_note" in raw:
        if boxed or measured:
            raise Problem("Edit the markup text instead of a separate PDF note.")
        # Preserve an explicit empty string so a removed note does not come
        # back from the source annotation at the next export.
        body["pdf_note"] = store.string(raw["pdf_note"], "PDF note", False, 8000)
    if "comment" in raw:
        link = raw["comment"]
        if not isinstance(link, str): raise Problem("comment must be a comment ID or an empty string")
        if link:
            number = store.number_info(db, review, link)
            if not number or number["deleted"]: raise Problem("Linked comment " + link + " was not found in this review.", 404)
            link = number["current_id"]
        body["comment"] = link
    if "text" in raw:
        if kind not in WORDED: raise Problem("Only a text box, callout, stamp or measurement carries text")
        if not isinstance(raw["text"], str): raise Problem("text must be the words to show")
        if len(raw["text"]) > MAX_TEXT: raise Problem(f"Text can be up to {MAX_TEXT:,} characters. Split a longer note into several text boxes.")
        body["text"] = raw["text"].strip()
        if kind == "stamp" and len(body["text"]) > 120: raise Problem("Stamp wording can be up to 120 characters. Use a text box for longer notes.")
        if measured and len(body["text"]) > 120: raise Problem("A measurement's label can be up to 120 characters.")
    if "subtext" in raw:
        if kind != "stamp": raise Problem("Only a stamp has a second line")
        body["subtext"] = store.string(raw["subtext"], "subtext", False, 120)
    if "fit" in raw:
        if not boxed: raise Problem("Only a text box or callout has fit")
        if type(raw["fit"]) is not bool: raise Problem("fit must be true or false")
        if raw["fit"]: body.pop("fit", None)
        else: body["fit"] = False
    if "unit" in raw:
        if not measured: raise Problem("Only a measurement has a unit")
        unit = measure.check_unit(kind, raw["unit"])
        if unit: body["unit"] = unit
        else: body.pop("unit", None)
    if "calibration" in raw:
        if not measured or kind=="count":raise Problem("Only a measured drawing has a calibration.")
        if raw["calibration"] is None:
            body.pop("calibration",None)
        else:
            measure.drawing_scale(raw["calibration"])
            body["calibration"]=dict(raw["calibration"])
    if "precision" in raw:
        if not measured: raise Problem("Only a measurement has precision")
        if type(raw["precision"]) is not int or not 0 <= raw["precision"] <= 4: raise Problem("precision must be a whole number of decimal places from 0 to 4")
        body["precision"] = raw["precision"]
    if "image" in raw and kind != "image": raise Problem("Only an image markup shows a stored picture. Use type image.")
    if {"tip", "tips"} & set(raw) and not boxed: raise Problem("Only a text box or callout has arrows. Draw an arrow markup instead.")

    # Geometry. Each type stores exactly one representation.
    given = {k for k in ("rect", "points", "quads", "paths", "at", "find") if k in raw}
    if "find" in given and kind not in ("highlight", "rectangle", "ellipse", "cloud"):
        raise Problem("find places a highlight, rectangle, ellipse or cloud. Use source_find to locate the words, then give coordinates for this type.")
    if "occurrence" in raw and "find" not in given:
        raise Problem("occurrence chooses a match of find. Supply find with it.")
    if kind == "highlight":
        if "find" in given:
            found = text_quads(source, body["page"], raw["find"])
            if "occurrence" in raw:
                which = raw["occurrence"]
                if type(which) is not int or not 1 <= which <= len(found):
                    raise Problem(f"occurrence must be from 1 to {len(found)}, the number of matches on this page")
                found = [found[which - 1]]
            body["quads"] = found
            body["text"] = store.string(raw["find"], "find", True, 400)
        elif "quads" in given:
            quads = raw["quads"]
            if not isinstance(quads, list) or not 1 <= len(quads) <= 500: raise Problem("quads needs 1 to 500 regions")
            if any(not isinstance(q, list) or len(q) != 8 for q in quads): raise Problem("Each highlight region needs 8 numbers: four corners as x, y pairs")
            body["quads"] = [[_fraction(v, "quads") for v in q] for q in quads]
        elif "rect" in given:
            x0, y0, x1, y1 = _rect(raw["rect"])
            body["quads"] = [[x0, y0, x1, y0, x1, y1, x0, y1]]
        elif "paths" in given or "points" in given:
            body["paths"] = _strokes(raw["paths"] if "paths" in given else [raw["points"]], "A highlight stroke")
        # A highlight is either an area or drawn by hand, never both.
        if given & {"find", "quads", "rect"}: body.pop("paths", None)
        elif given & {"paths", "points"}:
            body.pop("quads", None)
            if "width" not in raw and body["width"] < 1: body["width"] = HIGHLIGHT_WIDTH
        given -= {"find", "quads", "rect", "paths", "points"}
        _require(create, "quads" in body or "paths" in body, "A highlight needs rect, quads or find for an area, or paths to draw it by hand")
        if "paths" in body and body["width"] < 1: raise Problem("A highlight drawn by hand needs a width of at least 1 point.")
    elif kind in RECT_TYPES:
        if "find" in given:
            body["rect"] = text_box(source, body["page"], raw["find"], raw.get("occurrence", 1), width, height)
        elif "rect" in given:
            body["rect"] = _rect(raw["rect"])
        elif "at" in given:
            if kind not in PLACED: raise Problem("at places a text box, callout, stamp or image. Give rect for this type.")
            body["rect"] = None        # sized below once the content is known
        given -= {"find", "rect"}
        if boxed:
            if "tips" in raw and "tip" in raw: raise Problem("Give tips, or tip for a single arrow, not both.")
            if "tips" in raw:
                if not isinstance(raw["tips"], list) or len(raw["tips"]) > MAX_TIPS: raise Problem(f"tips holds up to {MAX_TIPS} points, one for each arrow")
                body["tips"] = [_point(tip, "tips") for tip in raw["tips"]]
            elif "tip" in raw:
                body["tips"] = [_point(raw["tip"], "tip")]
            if create and kind == "callout" and not body.get("tips"):
                raise Problem("A callout needs tip [x, y], the point its arrow touches")
            if not body.get("tips"): body.pop("tips", None)
            body["type"] = kind = "callout" if body.get("tips") else "text"
        _require(create, "rect" in body, "This markup needs rect [left, top, right, bottom]" + (" or at [x, y]" if kind in PLACED else ""))
    elif kind in POINT_RANGE:
        if "points" in given:
            body["points"] = _points(raw["points"], *POINT_RANGE[kind])
        given.discard("points")
        _require(create, "points" in body, "This markup needs points [[x, y], ...]")
    else:   # pen
        if "paths" in given or "points" in given:
            body["paths"] = _strokes(raw["paths"] if "paths" in given else [raw["points"]], "A pen stroke")
        given -= {"paths", "points"}
        _require(create, "paths" in body, "A pen markup needs paths or points")
    if kind in PLACED:
        given.discard("at")
    if given:
        raise Problem(kind.capitalize() + " markups do not use: " + ", ".join(sorted(given)))

    if "variant" in raw:
        variant = raw["variant"]
        if not (kind == "polygon" and variant == "PolygonCloud" or
                kind == "text" and variant == "Text" and body.get("rect") or
                kind == "highlight" and body.get("quads") and variant in ("Underline", "StrikeOut", "Squiggly")):
            raise Problem("This PDF annotation style does not fit its markup geometry.")
        body["variant"] = variant
    if kind == "callout" or body.get("paths"):
        body.pop("variant", None)

    # Content and sizing rules that depend on the page.
    if body.get("variant") == "Text":
        if not body["text"].strip(): raise Problem("Enter the text for this sticky note")
    elif boxed:
        if not body["text"].strip(): raise Problem("Enter the text for this " + ("callout" if kind == "callout" else "text box"))
        if body["rect"] is None:
            x, y = _point(raw["at"], "at")
            limit = max(60.0, min(width * .34, (1 - x) * width))
            body["rect"] = [x, y, min(1.0, x + draw.natural_text_width(body["text"], body["size"], limit) / width), y]
        # Resize in the box's own writing direction on a turned page.
        turn=body.get("page_turn",0)
        if turn:
            from page_geometry import moved
            body["rect"]=moved({"rect":body["rect"]},-turn)["rect"]
            if turn in (90,270):width,height=height,width
        x0, y0, x1, y1 = body["rect"]
        if (x1 - x0) * width < body["size"] * 2:
            x1 = min(1.0, x0 + body["size"] * 2 / width)
            x0 = max(0.0, x1 - body["size"] * 2 / width)
        _, need = draw.fit_text_box(body["text"], body["size"], (x1 - x0) * width)
        if need > height: raise Problem("This text is too long for the page at this size. Shorten it or use a smaller font.")
        # The box always holds its words. A box that fits is exactly that tall; a box sized by hand only grows.
        if create and "rect" in raw and "fit" not in raw and (y1-y0)*height>need:
            body["fit"]=False     # an explicit frame reserves the extra space
        tall = need if body.get("fit", True) else max(need, (y1 - y0) * height)
        y0 = max(0.0, min(y0, 1 - tall / height))           # slide up when it would run off the bottom of the sheet
        body["rect"] = [round(v, 5) for v in (x0, y0, x1, min(1.0, y0 + tall / height))]
        if turn:
            body["rect"]=moved({"rect":body["rect"]},turn)["rect"]
            if turn in (90,270):width,height=height,width
    elif kind == "stamp":
        chosen = raw.get("stamp") if "stamp" in raw else None
        if chosen is not None:
            preset = next((s for s in TEXT_STAMPS if s[0] == chosen), None) if isinstance(chosen, str) else None
            if preset:
                body["text"] = body["text"] if "text" in raw else preset[1]
                if "color" not in raw: body["color"] = preset[2]
                body.pop("stamp", None)
            else:
                if not isinstance(chosen, str) or not chosen: raise Problem("stamp must be an id from stamps_list")
                body["stamp"] = stamp_record(db, chosen, active=create or previous.get("stamp") != chosen)["id"]
                body["text"] = ""
                body.pop("subtext", None)
        elif body.get("stamp") and raw.get("text", "").strip():
            body.pop("stamp")           # new wording turns an image stamp into a text stamp
        image = stamp_record(db, body["stamp"]) if body.get("stamp") else None
        if not image and not body["text"].strip(): raise Problem("A stamp needs a stamp id from stamps_list or text")
        if body["rect"] is None:
            cx, cy = _point(raw["at"], "at")
            if image:
                body["rect"] = _centred(image, cx, cy, width, height, .3)
            else:
                w = min(width * .32, max(110.0, 26 + draw.face(draw.BOLD).width(body["text"], 20)))
                h = w * (.30 if not body.get("subtext") else .36)
                h = min(max(h, 34.0), 76.0)
                x0 = min(max(0.0, cx - w / 2 / width), max(0.0, 1 - w / width))
                y0 = min(max(0.0, cy - h / 2 / height), max(0.0, 1 - h / height))
                body["rect"] = [round(v, 5) for v in (x0, y0, min(1.0, x0 + w / width), min(1.0, y0 + h / height))]
    elif kind == "image":
        missing = "Picture not found. Store it with image_add first, then use the id it returns."
        if "image" in raw:
            if not isinstance(raw["image"], str) or not raw["image"]: raise Problem("image must be an id from image_add")
            body["image"] = stamp_record(db, raw["image"], what=missing)["id"]
        if not body.get("image"): raise Problem("An image needs image, the id that image_add returns")
        picture = stamp_record(db, body["image"], what=missing)
        if body["rect"] is None:
            body["rect"] = _centred(picture, *_point(raw["at"], "at"), width, height, .5)
        else:
            # The box hugs the picture: it keeps the picture's proportions inside the box that was asked for.
            x0, y0, x1, y1 = body["rect"]
            fit = min((x1 - x0) * width / picture["width"], (y1 - y0) * height / picture["height"])
            w, h = picture["width"] * fit / width, picture["height"] * fit / height
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            body["rect"] = [round(v, 5) for v in (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)]
    elif measured:
        spots = [(p[0] * width, p[1] * height) for p in body["points"]]
        apart = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])
        if kind == "dimension" and apart(*spots) < .5:
            raise Problem("The two ends of a dimension cannot be the same point")
        if kind == "polylength" and measure.path_length(spots) < .5:
            raise Problem("This path has no length. Give points that are apart.")
        if kind == "area" and measure.polygon_area(spots) < 1:
            raise Problem("These corners enclose no area. Give at least three points that are not in a line.")
        if kind == "angle" and min(apart(spots[0], spots[1]), apart(spots[2], spots[1])) < .5:
            raise Problem("An angle needs its corner as the middle point, apart from both ends.")
        if kind == "radius" and (min(apart(spots[0], spots[1]), apart(spots[1], spots[2])) < .5 or measure.sagitta(*spots) < .25):
            raise Problem("These three points are almost in a straight line. Give three points along the curve, spread apart.")
    if body.get("rect"):
        x0, y0, x1, y1 = body["rect"]
        if (x1 - x0) * width < 2 or (y1 - y0) * height < 2: raise Problem("This markup is too small to see. Make it at least 2 points wide and tall.")
    if kind in ("line", "arrow") and body["points"][0] == body["points"][1]:
        raise Problem("The two ends of a line cannot be the same point")
    return body


def top_of(db, review, doc, page):
    """The highest place taken in a sheet's stack, as a whole number. A new markup goes one above it."""
    top = db.execute("SELECT MAX(json_extract(body,'$.z')) FROM markups WHERE review=? AND doc=? AND page=?", (review, doc, page)).fetchone()[0]
    return math.floor(top) if top is not None else 0


def _require(create, present, message):
    if create and not present:
        raise Problem(message)


# --- text on the sheet ---------------------------------------------------------------------------------------

def find(source, query, first, last, limit):
    """Occurrences of query on pages first..last as (page, quad) in reading order, and whether more exist.

    A quad is eight page fractions in the displayed frame: four corners clockwise from the top left of the words.
    """
    query = store.string(query, "search text", True, 400)
    page_size(source, first)
    page_size(source, last)
    fitz = _fitz()
    out = []
    with store.PDF_LOCK, fitz.open(store.blob_path(source["sha256"]), filetype="pdf") as pdf:
        for number in range(first, last + 1):
            sheet = pdf[number - 1]
            shown_w, shown_h = sheet.rect.width, sheet.rect.height
            turn = sheet.rotation % 360
            # Text positions come back in the unrotated page frame. Turn them into what the reviewer sees.
            base_w, base_h = (shown_h, shown_w) if turn in (90, 270) else (shown_w, shown_h)
            for quad in sheet.search_for(query, quads=True):
                flat = []
                for p in (quad.ul, quad.ur, quad.lr, quad.ll):
                    x, y = {0: (p.x, p.y), 90: (base_h - p.y, p.x), 180: (base_w - p.x, base_h - p.y), 270: (p.y, base_w - p.x)}[turn]
                    flat.extend((round(min(1.0, max(0.0, x / shown_w)), 5), round(min(1.0, max(0.0, y / shown_h)), 5)))
                if len(out) == limit:
                    return out, True
                out.append((number, flat))
    return out, False


def text_quads(source, page, query):
    found, _ = find(source, query, page, page, 500)
    if not found:
        raise Problem("That text was not found on this page. Sheets plotted from CAD often store lettering as linework; give coordinates instead.", 404)
    return [quad for _, quad in found]


def text_box(source, page, query, occurrence, width, height):
    found = text_quads(source, page, query)
    if type(occurrence) is not int or not 1 <= occurrence <= len(found):
        raise Problem(f"occurrence must be from 1 to {len(found)}, the number of matches on this page")
    quad = found[occurrence - 1]
    pad_x, pad_y = 6 / width, 5 / height
    return [round(max(0.0, min(quad[0::2]) - pad_x), 5), round(max(0.0, min(quad[1::2]) - pad_y), 5),
            round(min(1.0, max(quad[0::2]) + pad_x), 5), round(min(1.0, max(quad[1::2]) + pad_y), 5)]


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        raise Problem("Markups require PyMuPDF. Run python -m pip install -r requirements.txt", 422)
    return fitz


# --- records -------------------------------------------------------------------------------------------------

def upgrade(db):
    """Bring records written by an earlier version up to date. Called once each time the workspace is opened."""
    if db.execute("PRAGMA user_version").fetchone()[0] >= store.DATA_VERSION:
        return
    # Recovery also upgrades inside an existing workspace transaction. Do
    # not start a nested transaction or commit the caller's other work.
    from contextlib import nullcontext
    with nullcontext() if db.in_transaction else db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        # A callout used to hold one arrow as tip. A text box now holds a list of them, so it can carry several.
        old = db.execute("SELECT review,id,body FROM markups WHERE json_extract(body,'$.tip') IS NOT NULL").fetchall()
        for review, id, body in old:
            record = json.loads(body)
            record["tips"] = [record.pop("tip")]
            db.execute("UPDATE markups SET body=? WHERE review=? AND id=?", (store.pack(record), review, id))
        # Markups used to lie in the order they were made. Each now holds its place in its sheet's stack, starting
        # from that same order, so a sheet looks as its exported PDF always did.
        counts = {}
        unplaced = db.execute("SELECT review,id,doc,page,body FROM markups WHERE json_extract(body,'$.z') IS NULL ORDER BY rowid").fetchall()
        for review, id, doc, page, body in unplaced:
            sheet = (review, doc, page)
            if sheet not in counts:
                counts[sheet] = top_of(db, review, doc, page)
            counts[sheet] += 1
            record = json.loads(body)
            record["z"] = float(counts[sheet])
            db.execute("UPDATE markups SET body=? WHERE review=? AND id=?", (store.pack(record), review, id))
        # Recover the oldest available revision even when the current
        # PDF has no annotations to import. Persist both changes together.
        import native_pdf, pages
        for review, data in db.execute("SELECT review,body FROM sources").fetchall():
            source = json.loads(data)
            pages.retain_legacy_original(db, review, source)
            if source["pages"] and store.blob_path(source["sha256"]).is_file():
                native_pdf.intake(db, review, source, "MarkZeroPDF", "upgrade", upgrade=True)
        db.execute(f"PRAGMA user_version={int(store.DATA_VERSION)}")


REVISION_SQL = f"SELECT COALESCE(MAX(seq),0) FROM events WHERE review=? AND action IN {_SHEET_ACTIONS}"


def revision(db, review):
    """Sequence of the latest markup or scale change in a review. Viewers reload a sheet's markups when it moves."""
    return db.execute(REVISION_SQL, (review,)).fetchone()[0]


def _linked(db, review, body):
    """Follow a renumbered comment and drop a link to a deleted one, without rewriting the record."""
    if body.get("comment"):
        number = store.number_info(db, review, body["comment"])
        body["comment"] = "" if not number or number["deleted"] else number["current_id"]
    return body


def _load(db, review, id):
    row = db.execute("SELECT version,body FROM markups WHERE review=? AND id=?", (review, store.key(id))).fetchone()
    if not row:
        raise Problem("Markup not found. It may have been deleted; call markups_list for the current sheet.", 404)
    return json.loads(row["body"]), row["version"]


def _source(db, review, doc, cache):
    found = cache.setdefault("sources", {}) if cache is not None else {}
    if doc not in found:
        found[doc] = store.source(db, review, doc)
    return found[doc]


def scale_of(db, review, doc, page, cache=None):
    """The scale of one sheet, or None when it has not been set."""
    found = cache.setdefault("scales", {}) if cache is not None else {}
    if (doc, page) not in found:
        row = db.execute("SELECT body FROM scales WHERE review=? AND doc=? AND page=?", (review, doc, page)).fetchone()
        found[(doc, page)] = json.loads(row[0]) if row else None
    return found[(doc, page)]


def _sheet(db, review, body, cache):
    """Page size and scale for the sheet a markup is on. The scale is only looked up for a measurement."""
    width, height = page_size(_source(db, review, body["doc"], cache), body["page"])
    if "calibration" in body:
        scale=measure.drawing_scale(body["calibration"])
    else:
        scale = scale_of(db, review, body["doc"], body["page"], cache) if body["type"] in measure.TYPES else None
    return width, height, scale


def shapes(db, review, body, cache=None):
    """Display list for a saved markup."""
    width, height, scale = _sheet(db, review, body, cache)
    return draw.build(body, width, height, _picture_of(db, body, cache), scale)


def present(db, review, id, version, body, *, render=False, compact=False, cache=None):
    row = dict(_linked(db, review, dict(body)), id=id, version=version)
    row["box"] = [round(v, 5) for v in box_of(body)]
    if body["type"] in measure.TYPES:
        width, height, scale = _sheet(db, review, body, cache)
        row["measure"] = measure.read(body, width, height, scale)
        if "calibration" in body:row["measure"]["drawing_scale"]=scale["label"]
    if compact:
        # Keep agent listings short. The full outline stays available through markup_get.
        for key, limit in (("paths", 0), ("quads", 4), ("points", 24)):
            if key in row and (limit == 0 or len(row[key]) > limit):
                row[key + "_count"] = sum(len(p) for p in row[key]) if key == "paths" else len(row[key])
                del row[key]
    if render:
        row["shapes"] = draw.for_browser(shapes(db, review, body, cache))
    return row


def _summary(body):
    x, y = anchor(body)
    return dict(doc=body["doc"], page=body["page"], type=body["type"], x=x, y=y)


def _create(db, review, raw, actor, client, cache):
    raw = dict(store.obj(raw))
    id = raw.pop("id", None)
    if id is None:
        while True:
            id = "MK-" + store.newkey()[:8].upper()
            if not db.execute("SELECT 1 FROM markups WHERE review=? AND id=?", (review, id)).fetchone(): break
    elif db.execute("SELECT 1 FROM markups WHERE review=? AND id=?", (review, store.key(id))).fetchone():
        raise Problem("This markup ID is already in use in this review.", 409)
    body = clean(db, review, raw, actor=actor[:200])
    shapes(db, review, body, cache)                    # prove it can be drawn before it is saved
    db.execute("INSERT INTO markups VALUES(?,?,?,?,?,?)", (review, id, 1, body["doc"], body["page"], store.pack(body)))
    store.event(db, actor, client, review, id, "markup.create", dict(_summary(body), after=body))
    return id, 1, body


def _current(db, review, id, version):
    """A saved markup, provided the caller holds its current version."""
    id = store.key(id)
    body, saved = _load(db, review, id)
    if type(version) is not int or version != saved:
        raise Problem("Another edit changed this markup. Read it again and reapply your change.", 409)
    return id, body, saved


def _update(db, review, id, version, changes, actor, client, cache):
    id, body, version = _current(db, review, id, version)
    updated = clean(db, review, changes, body)
    changed = sorted(k for k in set(body) | set(updated) if body.get(k) != updated.get(k))
    if changed:
        shapes(db, review, updated, cache)
        version += 1
        db.execute("UPDATE markups SET version=?,body=? WHERE review=? AND id=?", (version, store.pack(updated), review, id))
        store.event(db, actor, client, review, id, "markup.update",
                    dict(_summary(updated), before={k: body.get(k) for k in changed}, after={k: updated.get(k) for k in changed}))
    return id, version, updated


def _delete(db, review, id, version, actor, client):
    id, body, version = _current(db, review, id, version)
    db.execute("DELETE FROM markups WHERE review=? AND id=?", (review, id))
    store.event(db, actor, client, review, id, "markup.delete", dict(_summary(body), before=body, version=version))
    return dict(_summary(body), id=id, version=version, deleted=True)


def batch_actions(actions):
    """Validate and canonicalize before authorizing, previewing or writing."""
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_BATCH:
        raise Problem(f"actions needs 1 to {MAX_BATCH} changes")
    required = {"create": {"markup"}, "update": {"id", "version", "changes"}, "delete": {"id", "version"}}
    out = []
    for number, item in enumerate(actions, 1):
        where = f"Change {number} of {len(actions)}: " if len(actions) > 1 else ""
        if not isinstance(item, dict):
            raise Problem(where + "Each markup action must be an object.")
        if "action" in item:
            verb = item["action"]
            if not isinstance(verb, str) or verb not in required:
                raise Problem(where + "Choose create, update or delete.")
            if set(item) - {"action"} != required[verb]:
                raise Problem(where + verb + " needs exactly: " + ", ".join(sorted(required[verb])))
            detail = item["markup"] if verb == "create" else {k: v for k, v in item.items() if k != "action"}
        else:
            verb, detail = next(iter(item.items())) if len(item) == 1 else (None, None)
        if verb not in required or not isinstance(detail, dict):
            raise Problem(where + "Use action=create with markup, action=update with id, version and changes, or action=delete with id and version.")
        if verb != "create" and set(detail) != required[verb]:
            raise Problem(where + verb + " needs exactly: " + ", ".join(sorted(required[verb])))
        out.append({verb: detail})
    return out


def _batch(db, review, actions, actor, client, render, cache):
    """Several creates, updates and deletes in the caller's one transaction: a refusal undoes them all."""
    results = []
    for number, action in enumerate(batch_actions(actions), 1):
        where = f"Change {number} of {len(actions)}: " if len(actions) > 1 else ""
        verb, detail = next(iter(action.items()))
        try:
            if verb == "create":
                results.append(present(db, review, *_create(db, review, detail, actor, client, cache), render=render, cache=cache))
            elif verb == "update":
                results.append(present(db, review, *_update(db, review, detail["id"], detail["version"], detail["changes"], actor, client, cache), render=render, cache=cache))
            else:
                results.append(_delete(db, review, detail["id"], detail["version"], actor, client))
        except Problem as exc:
            raise Problem(where + str(exc), exc.status) from None
    return dict(results=results)


def _overlap(a, b):
    """Whether two boxes [left, top, right, bottom] share any part of the sheet."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def restack(stack, chosen, to):
    """Where markups move in one sheet's stack.

    stack lists the sheet's markups from the bottom to the top as (id, z, box). chosen is the set of ids to move.
    Returns {id: new z} for every markup whose place has to change. The chosen markups keep their order among
    themselves. forward and backward step over the nearest markup that overlaps the one being moved, so each step
    changes what the reviewer sees; a markup that nothing overlaps on that side stays where it is.
    """
    order = [row[0] for row in stack]
    old = {row[0]: row[1] for row in stack}
    boxes = {row[0]: row[2] for row in stack}
    held = [id for id in order if id in chosen]
    rest = [id for id in order if id not in chosen]
    if to == "front":
        new = rest + held
    elif to == "back":
        new = held + rest
    else:
        new = list(order)
        up = to == "forward"
        for id in (reversed(held) if up else held):        # the one furthest along moves first, so none jumps another
            here = new.index(id)
            beyond = range(here + 1, len(new)) if up else range(here - 1, -1, -1)
            hop = next((i for i in beyond if new[i] not in chosen and _overlap(boxes[new[i]], boxes[id])), None)
            if hop is not None:
                new.insert(hop, new.pop(here))
    if new == order:
        return {}
    # Only the chosen markups take new places. Each run of them is spread evenly between the neighbours it now has.
    changes, index = {}, 0
    while index < len(new):
        if new[index] not in chosen:
            index += 1
            continue
        end = index
        while end < len(new) and new[end] in chosen:
            end += 1
        run = new[index:end]
        below = old[new[index - 1]] if index else None
        above = old[new[end]] if end < len(new) else None
        if below is None:
            places = [math.ceil(above) - len(run) + n for n in range(len(run))]
        elif above is None:
            places = [math.floor(below) + 1 + n for n in range(len(run))]
        else:
            places = [round(below + (above - below) * (n + 1) / (len(run) + 1), Z_PLACES) for n in range(len(run))]
        edges = ([] if below is None else [below]) + places + ([] if above is None else [above])
        if any(a >= b for a, b in zip(edges, edges[1:])) or max(map(abs, places)) > MAX_Z:
            # No room is left between two neighbours: give the whole sheet fresh whole-number places.
            return {id: float(n) for n, id in enumerate(new, 1) if old[id] != float(n)}
        changes.update(zip(run, map(float, places)))
        index = end
    return changes


def _reorder(db, review, ids, to, actor, client, render, cache):
    """Bring markups forward or send them back on their sheets. Every change is saved, or none is."""
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_BATCH or any(not isinstance(id, str) for id in ids) or len(set(ids)) != len(ids):
        raise Problem(f"ids needs 1 to {MAX_BATCH} different markup IDs")
    if to not in ORDERS:
        raise Problem("to must be one of: " + ", ".join(ORDERS))
    sheets = {}
    for id in ids:
        body, _ = _load(db, review, id)
        sheets.setdefault((body["doc"], body["page"]), set()).add(store.key(id))
    results = []
    for (doc, page), chosen in sheets.items():
        rows = db.execute("SELECT id,version,body FROM markups WHERE review=? AND doc=? AND page=?" + STACKED, (review, doc, page)).fetchall()
        saved = {r["id"]: (r["version"], json.loads(r["body"])) for r in rows}
        stack = [(id, float(body["z"]), box_of(body)) for id, (_, body) in saved.items()]
        # Equal places are told apart first, so "between two neighbours" always has a meaning.
        if len({z for _, z, _ in stack}) != len(stack):
            stack = [(id, float(n), box) for n, (id, _, box) in enumerate(stack, 1)]
        places = {id: z for id, z, _ in stack} | restack(stack, chosen, to)
        for id, (version, body) in saved.items():
            if places[id] != body["z"]:
                results.append(present(db, review, *_update(db, review, id, version, {"z": places[id]}, actor, client, cache), render=render, cache=cache))
    return dict(results=results)


def _narrowed(p, sql, args):
    """Limit a listing to one source, one page, or one page of a source."""
    if "doc" in p:
        sql += " AND doc=?"; args.append(store.key(p["doc"]))
    if "page" in p:
        if type(p["page"]) is not int or not 1 <= p["page"] <= MAX_PAGE:
            raise Problem("page must be a page number, counted from 1")
        sql += " AND page=?"; args.append(p["page"])
    return sql, args


def operation(db, op, p, actor, client):
    render = p.get("render", False)
    if type(render) is not bool:
        raise Problem("render must be true or false")
    if op in WORKSPACE_OPS:
        return picture_operation(db, op, p, actor, client)
    review = p["review"]
    if op in ("scale_get", "scale_set"):
        return scale_operation(db, op, p, actor, client)
    if op == "measurements_list":
        return measurements(db, review, p)
    cache = {}
    if op == "markups_list":
        sql, args = _narrowed(p, "SELECT id,version,body FROM markups WHERE review=?", [review])
        return [present(db, review, r["id"], r["version"], json.loads(r["body"]), render=render, compact=not render, cache=cache)
                for r in db.execute(sql + STACKED, args).fetchall()]
    if op == "markup_batch":
        return _batch(db, review, p["actions"], actor, client, render, cache)
    if op == "markup_order":
        return _reorder(db, review, p.get("ids"), p.get("to"), actor, client, render, cache)
    if op == "markup_create":
        return present(db, review, *_create(db, review, p["markup"], actor, client, cache), render=render, cache=cache)
    if op == "markup_get":
        body, version = _load(db, review, p.get("id"))
        return present(db, review, store.key(p["id"]), version, body, render=render, cache=cache)
    if op == "markup_delete":
        return _delete(db, review, p.get("id"), p.get("version"), actor, client)
    return present(db, review, *_update(db, review, p.get("id"), p.get("version"), p["changes"], actor, client, cache), render=render, cache=cache)


# --- sheet scales and measurements ---------------------------------------------------------------------------

def scale_operation(db, op, p, actor, client):
    review = p["review"]
    source = store.source(db, review, p.get("doc"))
    doc = source["id"]
    if not source.get("pages"):
        raise Problem("A scale belongs to a PDF sheet. Choose a PDF source.")
    if op == "scale_get":
        if "page" not in p:
            rows = db.execute("SELECT page,body FROM scales WHERE review=? AND doc=? ORDER BY page", (review, doc)).fetchall()
            return dict(doc=doc, pages=len(source["pages"]), scales=[dict(json.loads(r["body"]), page=r["page"]) for r in rows])
        width, height = page_size(source, p["page"])
        return dict(doc=doc, page=p["page"], scale=scale_of(db, review, doc, p["page"]), paper=[round(width / 72, 3), round(height / 72, 3)],
                    units=measure.choices())
    page = p["page"]
    width, height = page_size(source, page)
    total = len(source["pages"])
    if "all_pages" in p and type(p["all_pages"]) is not bool:
        raise Problem("all_pages must be true or false")
    targets = {page}
    if p.get("all_pages"):
        targets = set(range(1, total + 1))
    elif "pages" in p:
        extra = p["pages"]
        if not isinstance(extra, list) or any(type(n) is not int or not 1 <= n <= total for n in extra):
            raise Problem(f"pages lists page numbers of this source, from 1 to {total}")
        targets |= set(extra)
    record = None if p["scale"] is None else measure.scale_record(p["scale"], width, height)
    before = scale_of(db, review, doc, page)
    changed = []
    for number in sorted(targets):
        # The two picked points belong to the sheet that was calibrated. Other sheets note where their scale came from.
        new = record if record is None or number == page or "points" not in record else {**{k: v for k, v in record.items() if k != "points"}, "from_page": page}
        if scale_of(db, review, doc, number) == new:
            continue
        if new is None:
            db.execute("DELETE FROM scales WHERE review=? AND doc=? AND page=?", (review, doc, number))
        else:
            db.execute("INSERT OR REPLACE INTO scales VALUES(?,?,?,?)", (review, doc, number, store.pack(new)))
        changed.append(number)
    if changed:
        store.event(db, actor, client, review, doc, "scale.set", dict(doc=doc, page=page, pages=changed, before=before, after=record))
    return dict(doc=doc, page=page, pages=sorted(targets), changed=changed, scale=record)


def measurements(db, review, p):
    """Every measurement in a review, a source or one sheet, with totals by label and unit."""
    marks = ",".join("?" * len(measure.TYPES))
    sql, args = _narrowed(p, f"SELECT id,doc,page,body FROM markups WHERE review=? AND json_extract(body,'$.type') IN ({marks})", [review, *measure.TYPES])
    cache, rows = {}, []
    for r in db.execute(sql + " ORDER BY doc,page,rowid", args).fetchall():
        body = json.loads(r["body"])
        width, height, scale = _sheet(db, review, body, cache)
        reading = measure.read(body, width, height, scale)
        if "calibration" in body:reading["drawing_scale"]=scale["label"]
        rows.append(dict(id=r["id"], doc=r["doc"], page=r["page"], type=body["type"], label=" ".join(body.get("text", "").split()),
                         precision=body.get("precision", 2), **{k: v for k, v in reading.items() if k != "kind"}))
    return dict(rows=rows, totals=measure.totals(rows))


# --- pictures: the stamp library and images placed on sheets ---------------------------------------------------

def image_facts(raw):
    """Check that the bytes are a PNG or JPEG the PDF engine can read, and measure it."""
    if raw[:8] == b"\x89PNG\r\n\x1a\n": mime = "image/png"
    elif raw[:3] == b"\xff\xd8\xff": mime = "image/jpeg"
    else: raise Problem("Stamps and pictures must be PNG or JPEG images.")
    fitz = _fitz()
    try:
        with store.PDF_LOCK:
            picture = fitz.Pixmap(raw)
            width, height = picture.width, picture.height
    except Exception:
        raise Problem("This image could not be read. Save it again as PNG or JPEG.") from None
    if not (1 <= width <= 10000 and 1 <= height <= 10000):
        raise Problem("Images can be up to 10,000 pixels on a side.")
    return mime, width, height


def _public(picture):
    return dict({k: picture[k] for k in ("id", "name", "width", "height", "size")}, url="/stamp/" + picture["id"])


def _store_picture(db, p, actor, client, *, library):
    """Keep a picture's bytes in the file store. With library it is offered as a stamp; otherwise it is only placed."""
    name = store.string(p["name"], "name", True, 120)
    try: raw = base64.b64decode(p["content"], validate=True)
    except (ValueError, TypeError): raise Problem("Invalid base64 image content")
    if not 0 < len(raw) <= MAX_STAMP_BYTES: raise Problem("Images can be up to 10 MB.")
    mime, width, height = image_facts(raw)
    digest = hashlib.sha256(raw).hexdigest()
    # The id comes from the picture itself, so the same picture is stored once. A longer id settles a rare clash.
    for length in range(12, 65, 4):
        id = "IMG-" + digest[:length].upper()
        row = db.execute("SELECT body FROM stamps WHERE id=?", (id,)).fetchone()
        old = json.loads(row[0]) if row else None
        if not old or old["sha256"] == digest: break
    if old and (not library or not old.get("deleted") and old.get("library", True)):
        return dict(_public(old), existing=True)
    record = dict(id=id, name=re.sub(r"\.(png|jpe?g)$", "", name, flags=re.I)[:80] or ("Stamp" if library else "Picture"),
                  sha256=digest, size=len(raw), width=width, height=height, mime=mime)
    if not library:
        record["library"] = False
    dest = store.blob_path(digest)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            f.write(raw); tmp = f.name
        os.replace(tmp, dest)
    db.execute("INSERT OR REPLACE INTO stamps VALUES(?,?)", (id, store.pack(record)))
    store.event(db, actor, client, "", id, "stamp.add" if library else "image.add", {k: record[k] for k in ("name", "sha256", "width", "height", "size")})
    return _public(record)


def picture_operation(db, op, p, actor, client):
    if op == "stamps_list":
        images = [json.loads(r[0]) for r in db.execute("SELECT body FROM stamps ORDER BY rowid")]
        return {"text": [dict(id=id, text=text, color=color) for id, text, color in TEXT_STAMPS],
                "images": [_public(s) for s in images if not s.get("deleted") and s.get("library", True)]}
    if op in ("stamp_add", "image_add"):
        return _store_picture(db, p, actor, client, library=op == "stamp_add")
    stamp = stamp_record(db, p["id"], active=True)
    stamp["deleted"] = True
    # Sheets that already carry this stamp keep drawing it, so the image file stays in the store.
    db.execute("UPDATE stamps SET body=? WHERE id=?", (store.pack(stamp), stamp["id"]))
    store.event(db, actor, client, "", stamp["id"], "stamp.delete", {"name": stamp["name"]})
    return {"id": stamp["id"], "deleted": True}


def stamp_file(id):
    """Bytes and media type of a stored picture for the dashboard."""
    with store.connection() as db:
        stamp = stamp_record(db, id)
    return store.blob_path(stamp["sha256"]).read_bytes(), stamp["mime"]


def image_bytes(digest):
    return store.blob_path(digest).read_bytes()


# --- pages for agents and export -----------------------------------------------------------------------------

SUBJECTS = {"dimension": "Length Measurement", "polylength": "Polylength Measurement", "area": "Area Measurement",
            "angle": "Angle Measurement", "radius": "Radius Measurement", "count": "Count Measurement"}


def page_entries(db, review, doc, page=None, *, times=False, tabs=False, pin_refs=None):
    """Markups of a source grouped by page, each with its display list and annotation details.

    With tabs, a text box linked to a comment also carries that comment's numbered tab, as it does on the sheet.
    """
    sql, args = "SELECT id,version,page,body FROM markups WHERE review=? AND doc=?", [review, doc]
    if page is not None:
        sql += " AND page=?"; args.append(page)
    rows = db.execute(sql + STACKED, args).fetchall()
    moments = {}
    if times and rows:
        for r in db.execute("""SELECT entity,MIN(at),MAX(at) FROM events WHERE review=?
                               AND action IN ('markup.create','markup.update') GROUP BY entity""", (review,)):
            moments[r[0]] = (r[1], r[2])
    if tabs and pin_refs is None: pin_refs = store.review_pin_references(db,review)
    comments, cache, pages = {}, {}, {}
    for r in rows:
        body = _linked(db, review, json.loads(r["body"]))
        try:
            width, height, scale = _sheet(db, review, body, cache)
            picture = _picture_of(db, body, cache)
            items = draw.build(body, width, height, picture, scale)
        except Problem:
            continue                    # a markup that can no longer be drawn never blocks the rest of the sheet
        linked = None
        if body["comment"]:
            if body["comment"] not in comments:
                found = db.execute("SELECT body FROM comments WHERE review=? AND id=?", (review, body["comment"])).fetchone()
                comments[body["comment"]] = json.loads(found[0]) if found else None
            linked = comments[body["comment"]]
        # The note saved with an exported mark says what the mark does not already show. A text box or callout
        # keeps its own words, because a PDF editor redraws the box from them. A measurement says what it reads.
        # Any other mark carries the comment it is linked to. A stamp or picture is listed by its wording or name,
        # the way PDF editors list stamps: repeating words that are already on the sheet as a note only puts a note
        # icon beside the mark in most viewers.
        contents, subject, reading = "", "", None
        note = (body["comment"] + ": " + linked["text"]).strip() if linked else ""
        if body["type"] in TEXT_BOXES:
            contents = body.get("text", "")
        elif body["type"] in measure.TYPES:
            reading = measure.read(body, width, height, scale)
            contents = measure.caption(body, reading) + ("\n" + note if note else "")
            subject = SUBJECTS[body["type"]]
        else:
            contents = "\n".join(dict.fromkeys(t for t in (body.get("pdf_note"), note) if t))
        if body["type"] in ("stamp", "image"):
            subject = body.get("text") or (picture or {}).get("name", "")
        if tabs and linked and body["type"] in TEXT_BOXES:
            box = tuple(v * (width if i % 2 == 0 else height) for i, v in enumerate(body["rect"]))
            items = items + draw.tab_items(box, pin_refs[body["comment"]], PIN_COLORS.get(linked["status"], PIN_COLORS["unaddressed"]), width, height)
        created, modified = moments.get(r["id"], ("", ""))
        info = dict(author=body.get("author") or "MarkZeroPDF", contents=contents[:8000], subject=subject[:120],
                    created=pdf_date(created), modified=pdf_date(modified))
        pages.setdefault(r["page"], []).append(dict(markup=dict(body, id=r["id"]), items=items, info=info, reading=reading, scale=scale))
    return pages


PIN_COLORS = {"unaddressed": "#cf463d", "pending": "#c2700f", "handoff": "#8253ba", "needs_input": "#8253ba",
              "disagreed": "#3079bb", "closed": "#8a6d00"}


def _give_others_a_turn():
    """Between sheets of a long export, let a waiting reader use the PDF engine."""
    store.PDF_LOCK.release()
    try:
        time.sleep(.001)
    finally:
        store.PDF_LOCK.acquire()


def export_pdf(review, doc, *, flatten=False, pins=False, pages=None, markups=True, pin_ids=None, mode=None):
    """A copy of a PDF source with the review's markups written in as annotations.

    Returns the download name, the file bytes and how many markups and pins were written. The stored source is
    read only. With pins, comment pins become sticky notes and linked text boxes show their comment's tab; pin_ids,
    when given, keeps only those comments' pins. With flatten, every annotation becomes part of the page so it can no
    longer be moved or removed. pages, when given, lists the page numbers the copy holds, in their order; without
    markups the copy has page content, links and form widgets but no annotations.
    The embedded source annotations are only exposed unchanged by explicit mode=source.
    """
    mode=mode if mode is not None else "current" if markups else "clean"
    if mode not in ("current","clean","source","original"):raise Problem("Choose current, clean, source or original output.")
    if mode=="original" and (flatten or pages is not None):
        raise Problem("Original returns the intact, complete file. Choose source for page selection or flattening.")
    markups=mode=="current"
    if pins and not markups:raise Problem("Comment pins require the current review.")
    with store.connection() as db:
        store.require_review(db, review)
        source = store.source(db, review, doc)
        if not source["pages"]:
            raise Problem("Choose a PDF source to export.")
        count = len(source["pages"])
        chosen = list(pages) if pages else list(range(1, count + 1))
        if any(type(n) is not int or not 1 <= n <= count for n in chosen):
            raise Problem(f"pages lists page numbers of this PDF, from 1 to {count}")
        wanted = set(chosen)
        pin_refs = store.review_pin_references(db,review) if pins else None
        if not markups:
            entries = {}
        elif len(wanted) <= 20 < count:
            # A few sheets of a long set: read only theirs.
            entries = {}
            for number in sorted(wanted):
                entries.update(page_entries(db, review, source["id"], number, times=True, tabs=pins, pin_refs=pin_refs))
        else:
            entries = {n: e for n, e in page_entries(db, review, source["id"], times=True, tabs=pins, pin_refs=pin_refs).items() if n in wanted}
        marked = sum(len(e) for e in entries.values())
        pinned = 0
        if pins:
            for r in db.execute("SELECT id,body FROM comments WHERE review=? ORDER BY rowid", (review,)).fetchall():
                c = json.loads(r["body"])
                if c["doc"] != source["id"] or not c["page"] or c["x"] is None or not 1 <= c["page"] <= count or c["page"] not in wanted:
                    continue
                if pin_ids is not None and r["id"] not in pin_ids:
                    continue
                width, height = page_size(source, c["page"])
                color = PIN_COLORS.get(c["status"], PIN_COLORS["unaddressed"])
                words = [r["id"] + " · " + store.STATES.get(c["status"], c["status"]), c["text"]]
                if c["response"]: words.append("Response: " + c["response"])
                note = dict(id="PIN-" + r["id"], type="note", color=color, width=0.0, opacity=1.0, dashed=False)
                items = draw.pin_items(c["x"] * width, c["y"] * height, pin_refs[r["id"]], color, width, height)
                info = dict(author=c["reviewer"] or c["owner"] or "MarkZeroPDF", contents="\n".join(words)[:8000],
                            subject="Comment " + r["id"], created=pdf_date(""), modified=pdf_date(""))
                entries.setdefault(c["page"], []).append(dict(markup=note, items=items, info=info))
                pinned += 1
    fitz = _fitz()
    import markup_pdf
    try:
        file=source.get("original",source) if mode=="original" else source
        path=store.blob_path(file["sha256"])
        passthrough=mode in ("source","original") and not flatten and chosen==list(range(1,count+1))
        with store.PDF_LOCK, fitz.open(path, filetype="pdf") as pdf:
            if chosen != list(range(1, count + 1)):
                # The copy holds the chosen pages in their order. Each keeps the markups of the page it was.
                pdf.select([n - 1 for n in chosen])
                entries = {place: entries[n] for place, n in enumerate(chosen, 1) if n in entries}
            if markups:
                import native_pdf
                native_pdf.separate(pdf, source, entries, chosen)
            elif mode=="clean":
                import native_pdf
                native_pdf.without_markup(pdf)
            if entries:markup_pdf.mark(pdf, entries, image_bytes, between=_give_others_a_turn)
            # Counts describe the actual delivered annotation set, including
            # locked or unsupported source items, not just the editable layer.
            marked=max(0,sum(1 for page in pdf for _, kind, _ in page.annot_xrefs()
                             if kind not in (fitz.PDF_ANNOT_WIDGET,fitz.PDF_ANNOT_LINK,fitz.PDF_ANNOT_POPUP))-pinned)
            if flatten:
                pdf.bake(annots=True, widgets=False)
            # Drop the few objects left unreferenced by this run. Merging duplicate objects is slow on a
            # large set and saves almost nothing.
            if passthrough:
                # Do not even re-serialize an unchanged revision: this would
                # rewrite the trailer and could invalidate a digital signature.
                data=path.read_bytes()
                if len(data)!=file["size"] or hashlib.sha256(data).hexdigest()!=file["sha256"]:
                    raise Problem("The retained PDF could not be verified. Restore a verified backup.",409)
            else:
                data=pdf.tobytes(garbage=1,deflate=True)
    except Problem:
        raise
    except Exception as exc:
        raise Problem("The marked-up PDF could not be written: " + str(exc), 422) from None
    stem = re.sub(r"\.pdf$", "", source["name"], flags=re.I)
    suffix={"current":"markup","source":"source annotations","original":"retained original","clean":"page content"}[mode]
    return stem + (" - " + ("flattened " if flatten else "") + suffix + ".pdf"), data, dict(markups=marked, pins=pinned)


def pdf_date(stamp):
    """ISO time from the activity log as a PDF date string."""
    digits = re.sub(r"\D", "", stamp or "")[:14]
    return "D:" + digits.ljust(14, "0") + "Z" if len(digits) >= 8 else "D:19700101000000Z"


def describe(db, review, doc, page):
    """Short listing of a page's markups for an agent reading that sheet."""
    out, cache = [], {}
    for r in db.execute("SELECT id,version,body FROM markups WHERE review=? AND doc=? AND page=?" + STACKED, (review, doc, page)).fetchall():
        body = _linked(db, review, json.loads(r["body"]))
        row = dict(id=r["id"], version=r["version"], type=body["type"], box=[round(v, 4) for v in box_of(body)], color=body["color"])
        for key in ("text", "subtext", "comment", "stamp", "image", "author"):
            if body.get(key): row[key] = body[key][:600] if isinstance(body[key], str) else body[key]
        if body["type"] in ("arrow", "callout"):
            row["points_at"] = anchor(body)
        if len(body.get("tips") or []) > 1:
            row["arrows"] = body["tips"]
        if body["type"] in measure.TYPES:
            width, height, scale = _sheet(db, review, body, cache)
            row["reads"] = measure.read(body, width, height, scale)["text"]
        out.append(row)
    return out
