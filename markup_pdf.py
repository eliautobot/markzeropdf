"""Write markups into a PDF as standard annotations whose appearance is the app's own display list.

Each markup becomes one annotation of the matching PDF type (Square, Line, FreeText, Stamp and so on) so other
PDF editors list, move and reply to it. Its appearance stream is generated from markup_draw, which keeps the
exported sheet, the page images agents read and the on-screen overlay identical. The source file is never changed:
callers work on a copy opened in memory.
"""
import decimal
import math
import re

import markup_draw as draw
import markup_measure as measure
from store import Problem

# "note" is a review comment pin written as a sticky note. It is produced on export, never stored as a markup.
# A measurement is written as the standard annotation other PDF editors use for it: a dimension is a line, a path
# or an angle is a polyline, an area is a polygon. A count and a picture have no annotation of their own and
# travel as stamps.
SUBTYPES = {"highlight": "Highlight", "rectangle": "Square", "ellipse": "Circle", "cloud": "Square", "line": "Line",
            "arrow": "Line", "polyline": "PolyLine", "polygon": "Polygon", "pen": "Ink", "text": "FreeText",
            "callout": "FreeText", "stamp": "Stamp", "image": "Stamp", "note": "Text", "dimension": "Line",
            "polylength": "PolyLine", "area": "Polygon", "angle": "PolyLine", "radius": "PolyLine", "count": "Stamp"}
SUBJECTS = {"highlight": "Highlight", "rectangle": "Rectangle", "ellipse": "Ellipse", "cloud": "Cloud", "line": "Line",
            "arrow": "Arrow", "polyline": "Polyline", "polygon": "Polygon", "pen": "Pen", "text": "Text Box",
            "callout": "Callout", "stamp": "Stamp", "image": "Image", "note": "Comment", "dimension": "Length Measurement",
            "polylength": "Polylength Measurement", "area": "Area Measurement", "angle": "Angle Measurement",
            "radius": "Radius Measurement", "count": "Count Measurement"}
INTENTS = {"dimension": "LineDimension", "polylength": "PolyLineDimension", "area": "PolygonDimension"}
FONT_NAMES = {draw.SANS: "PRSans", draw.BOLD: "PRSansBold"}


def subtype(markup):
    """The PDF annotation type a markup is written as."""
    if markup.get("variant") in ("Underline", "StrikeOut", "Squiggly", "Text"):
        return markup["variant"]
    if markup["type"] == "highlight" and markup.get("paths"):
        return "Ink"                    # drawn by hand: a wide see-through pen stroke
    return SUBTYPES[markup["type"]]


def real(value):
    """A number in the plain decimal form PDF requires, with no exponent, however small or large it is."""
    text = format(decimal.Decimal(repr(float(value))), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def measure_dictionary(markup, scale, user_unit, text, turned=False):
    """The measurement scale an annotation carries, so another PDF editor reads the same distances from it.

    user_unit is how many displayed points one unit of the page's own coordinates covers. text writes a PDF string.
    turned says the page is stored a quarter turn round, so its own x axis runs up and down the sheet a reader sees.
    """
    sheet = scale or measure.UNSCALED
    base = sheet["unit"]
    per_unit = sheet["per_point"] * user_unit
    stretch = sheet.get("exaggeration") or 1.0
    places = 10 ** markup.get("precision", 2)
    one = lambda label, factor: f"<</Type /NumberFormat /U {text(label)} /C {real(factor)} /F /D /D {places}>>"
    shown = markup.get("unit") or ""
    length = shown if shown in measure.LENGTH or shown == measure.FEET_INCHES else base
    area = shown if shown in measure.AREA else measure.SQUARE[base]
    if length == measure.FEET_INCHES:
        # Whole feet, then the rest in inches to the nearest sixteenth.
        to_feet = real(measure.LENGTH[base] / measure.LENGTH["ft"])
        distance = f"<</Type /NumberFormat /U {text(chr(39))} /C {to_feet} /D 1>> <</Type /NumberFormat /U {text(chr(34))} /C 12 /F /F /D 16>>"
    else:
        distance = one(measure.LABELS[length], measure.LENGTH[base] / measure.LENGTH[length])
    label = sheet.get("label") or "1 in = 1 in"
    # A profile is stretched along the height of the sheet as it is read, whichever of the page's axes that is.
    if sheet.get("swap_axes"):turned=not turned
    across, upright = (per_unit / stretch, per_unit) if turned else (per_unit, per_unit / stretch)
    parts = [f"/Type /Measure /Subtype /RL /R {text(label)} /X [{one(measure.LABELS[base], across)}]"]
    if stretch != 1:
        parts.append(f"/Y [{one(measure.LABELS[base], upright)}] /CYX 1")
    parts.append(f"/D [{distance}] /A [{one(measure.LABELS[area], measure.LENGTH[base] ** 2 / measure.AREA[area])}]")
    return "<<" + " ".join(parts) + ">>"


def fitz_module():
    try:
        import pymupdf as fitz
    except ImportError:
        raise Problem("PDF markups require PyMuPDF. Run python -m pip install -r requirements.txt", 422)
    return fitz


def num(value):
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def rgb(color):
    return " ".join(num(int(color[i:i + 2], 16) / 255) for i in (1, 3, 5))


def display_matrix(page):
    """Matrix from displayed page points (top-left origin, y down, rotation applied) to PDF user space.

    Built from the page boxes because the library's own shortcuts drop the crop offset and the user unit on
    rotated pages.
    """
    fitz = fitz_module()
    media, crop = page.mediabox, page.cropbox
    # The library reports the crop box with y measured down from the top of the media box.
    box = fitz.Rect(crop.x0, media.y1 - crop.y1, crop.x1, media.y1 - crop.y0) & fitz.Rect(media)
    if box.is_empty or box.is_infinite:
        box = fitz.Rect(media)
    kind, value = page.parent.xref_get_key(page.xref, "UserUnit")
    try:
        unit = float(value) if kind in ("int", "real", "float") and float(value) > 0 else 1.0
    except ValueError:
        unit = 1.0
    u = 1 / unit
    # A page rotated clockwise for display starts at a different corner of its box.
    return {0: fitz.Matrix(u, 0, 0, -u, box.x0, box.y1),
            90: fitz.Matrix(0, u, u, 0, box.x0, box.y0),
            180: fitz.Matrix(-u, 0, 0, u, box.x1, box.y0),
            270: fitz.Matrix(0, -u, -u, 0, box.x1, box.y1)}[page.rotation % 360]


class Writer:
    """Adds markup annotations to one open document, sharing embedded fonts and stamp images between them."""

    def __init__(self, doc, image_bytes):
        self.fitz = fitz_module()
        self.doc = doc
        self.image_bytes = image_bytes      # callable: sha256 -> original image bytes
        self.fonts = {}
        self.images = {}

    def prepare(self, display_lists):
        """Embed the fonts and stamp images these display lists use. Call before loading the pages to mark."""
        fonts = {item["font"] for items in display_lists for item in items if item["kind"] == "text"} - self.fonts.keys()
        images = {item["sha256"] for items in display_lists for item in items if item["kind"] == "image"} - self.images.keys()
        if not fonts and not images:
            return
        # A scratch page owns the resources while they are created, so real pages keep their own dictionaries.
        scratch = self.doc.new_page(-1, width=72, height=72)
        try:
            for code in sorted(fonts):
                self.fonts[code] = scratch.insert_font(fontname=FONT_NAMES[code], fontbuffer=draw.face(code).buffer)
            for digest in sorted(images):
                self.images[digest] = scratch.insert_image(self.fitz.Rect(0, 0, 36, 36), stream=self.image_bytes(digest))
        finally:
            self.doc.delete_page(scratch.number)

    def stream(self, items, matrix):
        """PDF drawing operators for a display list, with the resources it needs."""
        states, fonts, images = {}, {}, {}
        m = matrix
        out = ["q", " ".join(f"{v:.5f}".rstrip("0").rstrip(".") or "0" for v in (m.a, m.b, m.c, m.d, m.e, m.f)) + " cm"]
        for item in items:
            out.append("q")
            key = (round(item["opacity"], 3), item.get("blend"))
            if key != (1.0, None):
                out.append("/" + states.setdefault(key, "G" + str(len(states))) + " gs")
            if item["kind"] == "path":
                stroke, fill = item["stroke"], item["fill"]
                if stroke:
                    cap = "1 J 1 j" if item["round"] and not item["dash"] else "0 J 1 j" if item["round"] else "0 J 0 j"
                    out.append(f"{rgb(stroke)} RG {num(item['width'])} w {cap}")
                    if item["dash"]:
                        out.append("[" + " ".join(num(v) for v in item["dash"]) + "] 0 d")
                if fill:
                    out.append(rgb(fill) + " rg")
                for seg in item["segments"]:
                    op = {"M": "m", "L": "l", "C": "c", "Z": "h"}[seg[0]]
                    out.append(" ".join([*(num(v) for v in seg[1:]), op]))
                out.append("B" if stroke and fill else "S" if stroke else "f" if fill else "n")
            elif item["kind"] == "text":
                font = draw.face(item["font"])
                name = fonts.setdefault(item["font"], "F" + item["font"])
                code = "".join(f"{font.glyph[ord(ch)]:04X}" for ch in item["text"] if ord(ch) in font.glyph)
                # The frame has y running down the page, so the text matrix flips it back upright, then turns it.
                turn = math.radians(item.get("angle") or 0.0)
                cos, sin = math.cos(turn), math.sin(turn)
                matrix_text = " ".join(f"{v:.5f}".rstrip("0").rstrip(".") or "0" for v in (cos, sin, sin, -cos))
                out.append(f"BT /{name} {num(item['size'])} Tf {rgb(item['color'])} rg "
                           f"{matrix_text} {num(item['x'])} {num(item['y'])} Tm <{code}> Tj ET")
            else:
                x0, y0, x1, y1 = item["rect"]
                name = images.setdefault(item["sha256"], "Im" + str(len(images)))
                # Image space is a unit square with y up. Flip it into the y-down display frame.
                w,h=x1-x0,y1-y0
                transform={0:(w,0,0,-h,x0,y1),90:(0,h,w,0,x0,y0),180:(-w,0,0,h,x1,y0),270:(0,-h,-w,0,x1,y1)}[item.get("turn",0)]
                out.append(" ".join(num(v) for v in transform)+f" cm /{name} Do")
            out.append("Q")
        out.append("Q")
        parts = []
        if states:
            parts.append("/ExtGState <<" + " ".join(
                f"/{name} <</Type /ExtGState /CA {num(o)} /ca {num(o)}" + (" /BM /Multiply" if blend else "") + ">>"
                for (o, blend), name in states.items()) + ">>")
        if fonts:
            parts.append("/Font <<" + " ".join(f"/{name} {self.fonts[code]} 0 R" for code, name in fonts.items()) + ">>")
        if images:
            parts.append("/XObject <<" + " ".join(f"/{name} {self.images[digest]} 0 R" for digest, name in images.items()) + ">>")
        return "\n".join(out).encode("ascii"), "<<" + " ".join(parts) + ">>"

    def annotate(self, page, entries):
        """Add one annotation per entry to a loaded page. Each entry has markup, items and info."""
        fitz, doc = self.fitz, self.doc
        to_pdf = display_matrix(page)
        # One unit of the page's own coordinates covers this many displayed points (more than 1 on a very large sheet).
        user_unit = 1 / math.hypot(to_pdf.a, to_pdf.b)
        turned = abs(to_pdf.b) > abs(to_pdf.a)        # the sheet's width runs along the page's own y axis
        width, height = page.rect.width, page.rect.height
        point = lambda p: fitz.Point(p[0] * width, p[1] * height) * to_pdf
        flat = lambda points: " ".join(num(v) for p in points for v in point(p))
        refs = []
        for entry in entries:
            markup, items, info = entry["markup"], entry["items"], entry["info"]
            if entry.get("unchanged"):
                refs.append(entry["original"])
                continue
            box = draw.bounds(items)
            if not box:
                continue
            area = fitz.Rect(fitz.Point(box[0], box[1]) * to_pdf, fitz.Point(box[2], box[3]) * to_pdf)
            area.normalize()
            bbox = "[" + " ".join(num(v) for v in area) + "]"
            data, resources = self.stream(items, to_pdf)
            form = doc.get_new_xref()
            group = " /Group <</S /Transparency>>" if any(i.get("blend") or i["opacity"] < 1 for i in items) else ""
            doc.update_object(form, f"<</Type /XObject /Subtype /Form /FormType 1 /BBox {bbox} /Matrix [1 0 0 1 0 0] /Resources {resources}{group}>>")
            doc.update_stream(form, data, compress=True)

            kind = markup["type"]
            text = fitz.get_pdf_str
            fields = [f"/Type /Annot /Subtype /{subtype(markup)} /Rect {bbox} /F 4 /P {page.xref} 0 R /AP <</N {form} 0 R>>",
                      f"/NM {text(markup['id'])} /T {text(info['author'])} /Subj {text(info.get('subject') or SUBJECTS[kind])}",
                      f"/Contents {text(info.get('contents', ''))} /M {text(info['modified'])} /CreationDate {text(info['created'])}",
                      f"/CA {num(markup['opacity'])}"]
            stroke_width = markup["width"] / user_unit
            border = f"/BS <</W {num(stroke_width)} /S /{'D /D [' + ' '.join(num(v / user_unit) for v in draw._dash(markup)) + ']' if markup.get('dashed') else 'S'}>>"
            if markup.get("rect"):
                r = markup["rect"]
                inner = fitz.Rect(point(r[:2]), point(r[2:]))
                inner.normalize()
                margins = f"/RD [{num(inner.x0 - area.x0)} {num(inner.y0 - area.y0)} {num(area.x1 - inner.x1)} {num(area.y1 - inner.y1)}]"
            if markup.get("variant") == "Text":
                fields.append(f"/Name /Note /Open false /C [{rgb(markup.get('fill') or markup['color'])}]")
            elif kind in ("text", "callout"):
                # FreeText keeps the text colour in its default appearance and uses C for the box fill.
                fields.append(f"/DA ({rgb(markup['color'])} rg /Helv {num(markup['size'] / user_unit)} Tf) /Q 0 {border} {margins}")
                if markup.get("fill"):
                    fields.append(f"/C [{rgb(markup['fill'])}]")
                if markup.get("tips"):
                    # A callout annotation has room for one leader. Every arrow is in the drawing itself.
                    box = tuple(v * (width if i % 2 == 0 else height) for i, v in enumerate(markup["rect"]))
                    routes = (draw.leader(box, (tip[0] * width, tip[1] * height)) for tip in markup["tips"])
                    route = next((r for r in routes if r), None)
                    if route:
                        line = " ".join(num(v) for p in route for v in fitz.Point(p) * to_pdf)
                        fields.append(f"/IT /FreeTextCallout /CL [{line}] /LE /ClosedArrow")
            else:
                fields.append(f"/C [{rgb(markup['color'])}]")
            if kind in measure.TYPES and kind != "count":
                scale = measure_dictionary(markup, entry.get("scale"), user_unit, text, turned)
                # Keep non-standard distinctions separate from the portable
                # /Measure and /IT fields. Other editors need only those fields.
                if not entry.get("scale") or kind in ("angle","radius"):
                    calibrated="true" if entry.get("scale") else "false"
                    fields.append(f"/MarkZeroPDF <</V 1 /Kind /{kind.title()} /Calibrated {calibrated}>>")
                intent = f"/IT /{INTENTS[kind]} " if kind in INTENTS else ""
                if kind == "dimension":
                    fields.append(f"/L [{flat(markup['points'])}] {border} /LE [/ClosedArrow /ClosedArrow] /IC [{rgb(markup['color'])}] "
                                  f"{intent}/Cap true /CP /Top /Measure {scale}")
                else:
                    fields.append(f"/Vertices [{flat(markup['points'])}] {border} {intent}/Measure {scale}")
                    if kind == "area" and markup.get("fill"):
                        fields.append(f"/IC [{rgb(markup['fill'])}]")
            elif kind == "count":
                # Counts travel as a standard Stamp, with optional relative
                # point geometry. A moved stamp keeps all of its count markers.
                coords=[]
                for x,y in markup["points"]:
                    location=point((x,y))
                    coords.extend([(location.x-area.x0)/area.width,(location.y-area.y0)/area.height])
                packed=" ".join(real(round(max(0.,min(1.,v)),8)) for v in coords)
                fields.append("/Name /Count /MarkZeroPDF <</V 1 /Kind /Count /Points ["+packed+"]>>")
            elif kind == "image":
                fields.append("/Name /Image")
            elif kind == "highlight" and markup.get("paths"):
                fields.append("/BM /Multiply")
                fields.append("/InkList [" + " ".join("[" + flat(path) + "]" for path in markup["paths"]) + "] " + border)
            elif kind == "highlight":
                if not markup.get("variant"):
                    fields.append("/BM /Multiply")
                # QuadPoints order is top-left, top-right, bottom-left, bottom-right for each quad.
                quads = [[q[0:2], q[2:4], q[6:8], q[4:6]] for q in markup["quads"]]
                fields.append("/QuadPoints [" + " ".join(flat(q) for q in quads) + "]")
            elif kind in ("rectangle", "ellipse", "cloud"):
                fields.append(border + " " + margins)
                if markup.get("fill"):
                    fields.append(f"/IC [{rgb(markup['fill'])}]")
                if kind == "cloud":
                    fields.append("/BE <</S /C /I 1>>")
            elif kind in ("line", "arrow"):
                fields.append(f"/L [{flat(markup['points'])}] {border}")
                if kind == "arrow":
                    fields.append(f"/LE [/None /ClosedArrow] /IC [{rgb(markup['color'])}]")
            elif kind in ("polyline", "polygon"):
                fields.append(f"/Vertices [{flat(markup['points'])}] {border}")
                if markup.get("variant") == "PolygonCloud":
                    fields.append("/IT /PolygonCloud /BE <</S /C /I 1>>")
                if kind == "polygon" and markup.get("fill"):
                    fields.append(f"/IC [{rgb(markup['fill'])}]")
            elif kind == "pen":
                fields.append("/InkList [" + " ".join("[" + flat(path) + "]" for path in markup["paths"]) + "] " + border)
            elif kind == "stamp":
                name = re.sub(r"[^A-Za-z0-9]", "", markup.get("text", "").title()) or "Image"
                fields.append(f"/Name /{name[:60]}")
            elif kind == "note":
                fields.append("/Name /Comment /Open false")
            annot = doc.get_new_xref()
            doc.update_object(annot, "<<" + " ".join(fields) + ">>")
            if entry.get("original"):
                import native_pdf
                native_pdf.revise(doc, entry["original"], annot, markup)
                annot = entry["original"]
            refs.append(annot)
        if refs:
            self.attach(page, refs)
        return len(refs)

    def attach(self, page, refs):
        doc = self.doc
        added = " ".join(f"{xref} 0 R" for xref in refs)
        kind, value = doc.xref_get_key(page.xref, "Annots")
        if kind == "xref":
            # The page points at a shared array object. Extend that object in place.
            holder = int(value.split()[0])
            current = doc.xref_object(holder, compressed=True).strip()
            if not (current.startswith("[") and current.endswith("]")):
                raise Problem("This PDF has an unreadable annotation list.", 422)
            doc.update_object(holder, current[:-1] + " " + added + "]")
        elif kind == "array":
            doc.xref_set_key(page.xref, "Annots", value.strip()[:-1] + " " + added + "]")
        else:
            doc.xref_set_key(page.xref, "Annots", "[" + added + "]")


def mark(doc, pages, image_bytes, between=None):
    """Write markups into an open document. pages maps a 1-based page number to its entries.

    between, when given, is called after each page so a long job can let other work take a turn.

    The annotations are added to the document in memory and the count is returned. Load the pages you want to
    render or inspect after this call: a page object opened earlier keeps the annotation list it started with.
    """
    writer = Writer(doc, image_bytes)
    writer.prepare([entry["items"] for entries in pages.values() for entry in entries if not entry.get("unchanged")])
    count = 0
    for number in sorted(pages):
        if not 1 <= number <= doc.page_count:
            continue
        page = doc[number - 1]
        added = writer.annotate(page, pages[number])
        count += added
        if added:
            # The objects were written below the page cache. Reload so later readers see them.
            doc.reload_page(page)
        del page
        if between:
            between()
    return count
