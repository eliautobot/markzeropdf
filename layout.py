"""Where the tool modules of the review screen sit.

The screen is made of modules: the project and review pickers, the PDF controls, the filters, the sheet controls,
the comment and pin controls, the markup tools, the measuring tools and the page thumbnails. Each one is docked along an edge of the
workspace or floats over the sheet, and can be collapsed, hidden or locked in place. The arrangement is saved with
the workspace, so it is the same in every window, and an agent can read and change it with the same operations the
screen uses.
"""
import copy
import json

import store

Problem = store.Problem

# id, title, what it holds, and whether it only applies while a PDF sheet is on screen.
MODULES = (
    ("project", "Project / Review", "Choose the project and the review to work in.", False),
    ("pdf", "PDF", "Choose which PDF of the review is open, show or hide the marks saved inside it, add a PDF or remove one.", True),
    ("filters", "Filters", "Review scope, comment search, disposition filters and the list of comments on this page.", False),
    ("sheet", "Sheet", "Page number and zoom.", True),
    ("comments", "Comments & pins", "Pin visibility, next comment, add a pin, and how the open comment panels are arranged.", True),
    ("markup", "Markup", "Drawing tools and the settings of the selected markup or tool. Undo, redo, delete, showing or hiding the markups, saving and printing are in the bar along the top of the screen.", True),
    ("measure", "Measure", "Measuring tools, the sheet scale and the table of measurements.", True),
    ("pages", "Pages", "A thumbnail of every page of the open PDF: go to a page, drag pages into a new order, copy, paste, insert, delete and extract them.", True),
)
IDS = tuple(m[0] for m in MODULES)
ROWS = ("top", "bottom")            # docks made of rows: modules sit side by side in a row
SIDES = ("left", "right")           # docks made of one column
AREAS = ROWS + SIDES
PLACES = AREAS + ("float",)
MIN_SIDE, MAX_SIDE = 180, 560       # width of a side dock, in pixels
DEFAULT = {
    "areas": {"top": [["markup", "measure", "pdf"]], "bottom": [["sheet", "comments"]], "left": ["project", "filters", "pages"], "right": []},
    "floating": {},
    "hidden": [], "collapsed": ["project", "filters", "comments", "measure"], "locked": [],
    "sizes": {"left": 180, "right": 300},
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,revision INTEGER NOT NULL,body TEXT NOT NULL);
"""
SHAPE = ("areas has top and bottom, each a list of rows, and left and right, each one list; a row or list holds module IDs in order. "
         "floating maps a module ID to {x, y}, its top left corner as fractions of the workspace. hidden, collapsed and locked are lists of module IDs; "
         "a locked module cannot be dragged, and moving it with module and to is refused until it is unlocked. sizes gives the left and right dock widths in pixels.")
OPS = {
    "layout_get": ("Read how the tool modules of the review screen are arranged: which are docked along the top, bottom, left or right, which float, "
                   "and which are collapsed, hidden or locked. modules lists every module with its ID, title and what it holds. " + SHAPE, [], []),
    "layout_set": ("Arrange the tool modules of the review screen for everyone using this workspace. To move one module pass module and to "
                   "(top, bottom, left, right or float); row and position, counted from 1, choose the row of a top or bottom dock and the place in it, "
                   "and without row the module starts a new row; x and y place a floating module. To show, hide, collapse, expand, lock or unlock, pass the "
                   "complete hidden, collapsed or locked list. areas and floating replace the whole arrangement. Anything not passed stays as it is. "
                   "Returns the saved layout. " + SHAPE, [], ["module", "to", "row", "position", "x", "y", "areas", "floating", "hidden", "collapsed", "locked", "sizes"]),
    "layout_reset": ("Put every tool module of the review screen back in its default place, shown and unlocked, and collapsed or expanded as the default has it.", [], []),
}
READS, WRITES = {"layout_get"}, {"layout_set", "layout_reset"}


def adjust_schema(name, props):
    """Say what each part of a layout may hold, so a caller can build one without reading the guide."""
    ids = {"type": "string", "enum": list(IDS)}
    some = {"type": "array", "items": ids, "uniqueItems": True, "maxItems": len(IDS)}
    share = {"type": "number", "minimum": 0, "maximum": 1}
    width = {"type": "integer", "minimum": MIN_SIDE, "maximum": MAX_SIDE}
    if "module" in props: props["module"].update(enum=list(IDS), description="The module to move.")
    if "to" in props: props["to"].update(enum=list(PLACES), description="Where the module goes.")
    if "row" in props: props["row"].update(minimum=1, maximum=len(IDS), description="Row of a top or bottom dock, counted from 1. Leave out to start a new row.")
    if "position" in props: props["position"].update(minimum=1, maximum=len(IDS), description="Place within the row or side dock, counted from 1. Leave out to go last.")
    for key in ("x", "y"):
        if key in props: props[key] = dict(share, description="For a floating module: its top left corner as a fraction of the workspace.")
    for key in ("hidden", "collapsed", "locked"):
        if key in props: props[key] = some
    if "areas" in props:
        props["areas"] = {"type": "object", "additionalProperties": False, "required": list(AREAS),
                          "properties": {**{a: {"type": "array", "items": some, "maxItems": len(IDS)} for a in ROWS}, **{a: some for a in SIDES}}}
    if "floating" in props:
        props["floating"] = {"type": "object", "additionalProperties": False,
                             "properties": {i: {"type": "object", "additionalProperties": False, "required": ["x", "y"], "properties": {"x": share, "y": share}} for i in IDS}}
    if "sizes" in props:
        props["sizes"] = {"type": "object", "additionalProperties": False, "properties": {"left": width, "right": width}}


def _ids(value, name):
    if not isinstance(value, list) or any(not isinstance(i, str) for i in value):
        raise Problem(name + " must be a list of module IDs")
    unknown = [i for i in value if i not in IDS]
    if unknown: raise Problem("Unknown module: " + ", ".join(sorted(set(unknown))) + ". The modules are " + ", ".join(IDS) + ".")
    return value


def _share(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise Problem(name + " must be a number from 0 to 1")
    return round(float(value), 4)


def _count(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1: raise Problem(name + " counts from 1")
    return value


def clean(raw):
    """Check a layout and give it its one standard form: every module placed exactly once, nothing unknown."""
    if not isinstance(raw, dict): raise Problem("layout must be an object")
    areas, floating = raw.get("areas", {}), raw.get("floating", {})
    if not isinstance(areas, dict) or set(areas) - set(AREAS): raise Problem("areas holds top, bottom, left and right")
    if not isinstance(floating, dict): raise Problem("floating must map module IDs to {x, y}")
    placed, out = set(), {"areas": {}, "floating": {}}

    def fresh(ids):
        kept = [i for i in ids if i not in placed]      # a module named twice stays where it was named first
        placed.update(kept)
        return kept
    for area in ROWS:
        rows = areas.get(area, [])
        if not isinstance(rows, list): raise Problem(f"areas.{area} must be a list of rows")
        out["areas"][area] = [row for row in (fresh(_ids(row, f"A row of areas.{area}")) for row in rows) if row]
    for area in SIDES:
        out["areas"][area] = fresh(_ids(areas.get(area, []), "areas." + area))
    for module, spot in floating.items():
        _ids([module], "floating")
        if not isinstance(spot, dict) or set(spot) - {"x", "y"}: raise Problem("A floating module needs x and y")
        if module in placed: continue
        placed.add(module)
        out["floating"][module] = {"x": _share(spot.get("x", 0), "x"), "y": _share(spot.get("y", 0), "y")}
    for module in IDS:
        # A module the layout does not mention goes where the default has it: a new row, or the end of a side dock.
        if module in placed: continue
        for area in ROWS:
            if any(module in row for row in DEFAULT["areas"][area]): out["areas"][area].append([module])
        for area in SIDES:
            if module in DEFAULT["areas"][area]: out["areas"][area].append(module)
    for key in ("hidden", "collapsed", "locked"):
        chosen = set(_ids(raw.get(key, []), key))
        out[key] = [i for i in IDS if i in chosen]
    sizes = raw.get("sizes", {})
    if not isinstance(sizes, dict) or set(sizes) - set(SIDES): raise Problem("sizes holds left and right")
    out["sizes"] = {}
    for side in SIDES:
        value = sizes.get(side, DEFAULT["sizes"][side])
        if isinstance(value, bool) or not isinstance(value, (int, float)): raise Problem(f"sizes.{side} must be a number of pixels")
        out["sizes"][side] = int(max(MIN_SIDE, min(MAX_SIDE, round(value))))
    return out


def place(layout, module, to, row=None, position=None, x=None, y=None):
    """Move one module to a dock or let it float. Returns the new layout."""
    _ids([module], "module")
    if to not in PLACES: raise Problem("to must be one of: " + ", ".join(PLACES))
    spot = None if position is None else _count(position, "position") - 1
    next_ = copy.deepcopy(layout)
    areas = next_["areas"]
    for area in ROWS: areas[area] = [[i for i in line if i != module] for line in areas[area]]      # empty rows are kept until the module has its new place, so row still counts the rows the caller saw
    for area in SIDES: areas[area] = [i for i in areas[area] if i != module]
    was = next_["floating"].pop(module, None)
    if to == "float":
        next_["floating"][module] = {"x": _share(x if x is not None else (was or {}).get("x", .3), "x"), "y": _share(y if y is not None else (was or {}).get("y", .2), "y")}
    elif to in SIDES:
        column = areas[to]
        column.insert(len(column) if spot is None else min(spot, len(column)), module)
    else:
        rows = areas[to]
        if row is None or _count(row, "row") > len(rows): rows.append([module])
        else:
            line = rows[row - 1]
            line.insert(len(line) if spot is None else min(spot, len(line)), module)
    return clean(next_)


def read(db):
    row = db.execute("SELECT revision,body FROM settings WHERE key='layout'").fetchone()
    if not row: return dict(copy.deepcopy(DEFAULT), revision=0)
    try: saved = clean(json.loads(row[1]))
    except (ValueError, Problem): saved = copy.deepcopy(DEFAULT)      # a layout saved by a newer version with modules this one lacks
    return dict(saved, revision=row[0])


def revision(db):
    """Counts the saved changes of the layout. Open windows fetch it again when this moves."""
    row = db.execute("SELECT revision FROM settings WHERE key='layout'").fetchone()
    return row[0] if row else 0


def _save(db, layout, was):
    db.execute("INSERT INTO settings(key,revision,body) VALUES('layout',?,?) ON CONFLICT(key) DO UPDATE SET revision=excluded.revision,body=excluded.body",
               (was + 1, json.dumps(layout, separators=(",", ":"))))
    return dict(layout, revision=was + 1)


def _answer(layout):
    return dict(layout, modules=[dict(id=i, title=title, holds=holds, sheet_only=sheet) for i, title, holds, sheet in MODULES])


def _named(areas):
    """Every module ID a caller's areas mention, whatever else is wrong with them. clean reports the mistakes."""
    if not isinstance(areas, dict): return set()
    found = set()
    for area in ROWS:
        for row in areas.get(area, []) if isinstance(areas.get(area, []), list) else []:
            found.update(i for i in (row if isinstance(row, list) else []) if isinstance(i, str))
    for area in SIDES:
        found.update(i for i in (areas.get(area, []) if isinstance(areas.get(area, []), list) else []) if isinstance(i, str))
    return found


def operation(db, op, p):
    now = read(db)
    was = now.pop("revision")
    if op == "layout_get": return _answer(dict(now, revision=was))
    if op == "layout_reset": return _answer(_save(db, copy.deepcopy(DEFAULT), was))
    if "module" in p:
        if "to" not in p: raise Problem("Say where the module goes with to: " + ", ".join(PLACES))
        if "areas" in p or "floating" in p: raise Problem("Move one module with module and to, or replace the arrangement with areas and floating, not both at once.")
    elif any(k in p for k in ("to", "row", "position", "x", "y")): raise Problem("Name the module to move with module.")
    if "floating" in p and "areas" not in p and isinstance(p["floating"], dict):
        # A module told to float leaves its dock.
        for area in ROWS: now["areas"][area] = [[i for i in row if i not in p["floating"]] for row in now["areas"][area]]
        for area in SIDES: now["areas"][area] = [i for i in now["areas"][area] if i not in p["floating"]]
    if "areas" in p and "floating" not in p:
        # A module given a dock stops floating.
        docked = _named(p["areas"])
        now["floating"] = {k: v for k, v in now["floating"].items() if k not in docked}
    for key in ("areas", "floating", "hidden", "collapsed", "locked"):
        if key in p: now[key] = p[key]
    if "sizes" in p:
        if not isinstance(p["sizes"], dict): raise Problem("sizes holds left and right")
        now["sizes"] = dict(now["sizes"], **p["sizes"])
    next_ = clean(now)
    if "module" in p:
        if p["module"] in next_["locked"]:
            raise Problem(dict((m[0], m[1]) for m in MODULES).get(p["module"], "That module") + " is locked in place. Unlock it first: pass locked without it.", 409)
        next_ = place(next_, p["module"], p["to"], p.get("row"), p.get("position"), p.get("x"), p.get("y"))
    return _answer(_save(db, next_, was))
