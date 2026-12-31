"""Read standard PDF annotations as inputs to markups.clean, not as trusted markup records.

All geometry comes from the annotation dictionary, not an appearance's bounding box or
the viewer's unrotated coordinates. An annotation we cannot represent stays in the PDF.
"""
from html.parser import HTMLParser
import math
import re

import markup_pdf
import markups


_REGIONS = {"/Highlight", "/Underline", "/Squiggly", "/StrikeOut"}
_SUPPORTED = _REGIONS | {"/Square", "/Circle", "/Line", "/PolyLine", "/Polygon", "/Ink",
                         "/Text", "/FreeText", "/Stamp"}
_ARROWS = {"/OpenArrow", "/ClosedArrow", "/ROpenArrow", "/RClosedArrow"}


class AnnotationPolicy:
    """Read the default PDF view, not a user's transient viewer settings.

    Only a simple, visible, unlocked OCG can safely be shown as an editable
    drawing. Keep membership expressions and ambiguous states in the source.
    """
    def __init__(self, pdf):
        self.pdf = pdf
        self.groups = None

    def layer(self, ref):
        kind, raw = self.pdf.xref_get_key(ref, "OC")
        if kind == "null":
            return "", "", True
        unknown = ("", "Conditional PDF layer", False)
        if kind != "xref":
            return unknown
        try:
            group = int(raw.split()[0])
            if self.groups is None:
                self.groups = {}
                self.locked = set(self.pdf.get_layer().get("locked", ()))
                self.groups = self.pdf.get_ocgs()
            info = self.groups.get(group)
            if not info or not info.get("on"):
                return unknown
            kind, value = self.pdf.xref_get_key(group, "Usage/View/ViewState")
            if kind != "null" and value != "/ON":
                return unknown
            label = str(info.get("name") or "PDF layer")[:250]
            return label, "Locked PDF layer" if group in self.locked else "", True
        except (ValueError, TypeError, RuntimeError, IndexError, AttributeError):
            return unknown

    def state(self, ref):
        """Layer name, reason if uneditable, safe to display in the register."""
        fitz = markup_pdf.fitz_module()
        try:
            kind, value = self.pdf.xref_get_key(ref, "F")
            flags = 0 if kind == "null" else int(value)
            if flags & (fitz.PDF_ANNOT_IS_INVISIBLE | fitz.PDF_ANNOT_IS_HIDDEN |
                        fitz.PDF_ANNOT_IS_NO_VIEW | fitz.PDF_ANNOT_IS_TOGGLE_NO_VIEW):
                return "", "Hidden PDF annotation", False
            label, reason, visible = self.layer(ref)
            if not visible or reason:
                return label, reason, visible
            if not self.pdf.permissions & fitz.PDF_PERM_ANNOTATE:
                reason = "PDF editing is restricted"
            elif flags & (fitz.PDF_ANNOT_IS_LOCKED | fitz.PDF_ANNOT_IS_LOCKED_CONTENTS):
                reason = "Locked by the PDF author"
            elif flags & fitz.PDF_ANNOT_IS_READ_ONLY:
                reason = "Read-only PDF annotation"
            return label, reason, True
        except (ValueError, TypeError, RuntimeError, IndexError, ArithmeticError):
            return "", "Unreadable annotation flags", False


def _numbers(array):
    if not (array.startswith("[") and array.endswith("]")) or len(array) > 512_000:
        raise ValueError("Expected a PDF number array")
    values = [float(v) for v in array[1:-1].split()]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Invalid PDF number")
    return values


def _rgb(values, default=""):
    if len(values) == 1:
        values = values * 3
    elif len(values) == 4:  # DeviceCMYK
        c, m, y, k = values
        values = [1 - v - k for v in (c, m, y)]
    if len(values) != 3:
        return default
    return "#" + "".join(f"{round(max(0, min(1, v)) * 255):02x}" for v in values)


class _PlainText(HTMLParser):
    """Some FreeText authors set only /RC. Keep the words, never pass markup to the UI."""
    def __init__(self):
        super().__init__()
        self.words = []

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.words.append("\n")

    def handle_endtag(self, tag):
        if tag in ("p", "div"):
            self.words.append("\n")

    def handle_data(self, data):
        self.words.append(data)


def _font(da, unit):
    # /DA is a short list of PDF drawing instructions. Tf and the non-stroking
    # colour can appear in either order. A font size of zero requests automatic sizing.
    tokens = da[:8192].split()
    size, color = 11, "#000000"
    for index, token in enumerate(tokens):
        if token == "Tf" and index:
            size = float(tokens[index - 1]) * unit or 11
        n = {"g": 1, "rg": 3, "k": 4}.get(token)
        if n and index >= n:
            color = _rgb(list(map(float, tokens[index - n:index])), color)
    return dict(size=max(4, min(size, 144)), color=color)


def _quad(points):
    """Accept both Acrobat's Z order and perimeter order. Do not axis-align tilted text."""
    a, b, c, d = points
    if (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) > 0:
        c, d = d, c
    cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if not cross:
        raise ValueError("Empty highlight region")
    return a + b + c + d if cross > 0 else d + c + b + a


class _Reader:
    def __init__(self, page, xref):
        self.doc, self.xref = page.parent, xref
        self.page_rotation = page.rotation
        self.width, self.height = page.rect.width, page.rect.height
        self.matrix = ~markup_pdf.display_matrix(page)
        self.unit = math.hypot(self.matrix.a, self.matrix.b)

    def get(self, key, default=""):
        kind, value = self.doc.xref_get_key(self.xref, key)
        if kind == "null":
            return default
        if kind == "xref":
            # Large point arrays can be stored in their own object.
            return self.doc.xref_object(int(value.split()[0]), compressed=True).strip()
        return value

    def text(self):
        words = self.get("Contents").strip()
        if not words:
            kind, rich = self.doc.xref_get_key(self.xref, "RC")
            if kind == "string" and len(rich) <= 65_536:
                parser = _PlainText()
                parser.feed(rich)
                parser.close()
                words = "".join(parser.words).strip()
        if not words or len(words) > markups.MAX_TEXT:
            raise ValueError("Cannot represent annotation text")
        return words

    def point(self, x, y):
        a, b, c, d, e, f = self.matrix
        fx = (a * x + c * y + e) / self.width
        fy = (b * x + d * y + f) / self.height
        # Tolerate PDF rounding at a sheet edge, not genuinely off-page geometry.
        if not (-.00001 <= fx <= 1.00001 and -.00001 <= fy <= 1.00001):
            raise ValueError("Point outside the visible sheet")
        return [min(1., max(0., fx)), min(1., max(0., fy))]

    def points(self, array, least, most):
        values = _numbers(array)
        if len(values) % 2 or not least * 2 <= len(values) <= most * 2:
            raise ValueError("Bad point count")
        return [self.point(x, y) for x, y in zip(values[::2], values[1::2])]

    def rect(self, leader=None):
        x0, y0, x1, y1 = _numbers(self.get("Rect"))
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        left, bottom, right, top = _numbers(self.get("RD", "[0 0 0 0]"))
        x0, x1 = x0 + left, x1 - right
        if leader and top != bottom:
            # Writers disagree about the vertical order of /RD. The correct
            # callout inset places the last point of /CL at the edge of the box.
            def error(lo, hi):
                u, v, x, y = leader[-4:]
                if x == u and y != v:
                    return abs(y - (y1 - hi if v > y else y0 + lo))
                return math.hypot(max(x0 - x, 0, x - x1), max(y0 + lo - y, 0, y - y1 + hi))
            if error(top, bottom) + .01 < error(bottom, top):
                top, bottom = bottom, top
        elif top < 0 and bottom < 0:
            # Older borderless text boxes used the bounds of the written
            # words and negative margins. The smaller inset is the padding
            # at the start of the displayed text, not its trailing whitespace.
            starts_low = self.matrix.c + self.matrix.d > 0
            if (abs(bottom) < abs(top)) != starts_low:
                top, bottom = bottom, top
        y0, y1 = y0 + bottom, y1 - top
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Empty annotation rectangle")
        a, b = self.point(x0, y0), self.point(x1, y1)
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]

    def border(self, default=1):
        old = self.get("Border")
        dashed = self.get("BS/S") == "/D"
        width = self.get("BS/W")
        if not width and old:
            # Legacy /Border: corner radii, line width and optionally a dash array.
            prefix, sep, _ = old[1:-1].partition("[")
            width, dashed = prefix.split()[2], bool(sep)
        return dict(width=float(width or default) * self.unit, dashed=dashed)

    def read(self, policy=None):
        get = self.get
        subtype = get("Subtype")
        if subtype not in _SUPPORTED:
            return None
        if self.doc.xref_get_key(self.xref, "IRT")[0] != "null":
            return None
        _, reason, visible = (policy or AnnotationPolicy(self.doc)).state(self.xref)
        if not visible or reason:
            return None
        intent = get("IT")
        opacity = float(get("CA", "1"))
        if not .05 <= opacity <= 1:
            return None
        color = _rgb(_numbers(get("C", "[]")))
        style = dict(color=color or "#000000", opacity=opacity)
        if self.doc.xref_get_key(self.xref,"Measure")[0]!="null" or intent.endswith("Dimension") or get("Name")=="/Count":
            import native_measure
            return native_measure.read(self,subtype,style)
        if subtype == "/Text":
            return dict(type="text", text=self.text(), rect=self.rect(), size=8, fit=False,
                        width=0, fill=color or "#ffff00", color="#000000", opacity=opacity)
        if subtype == "/FreeText":
            leader = _numbers(get("CL", "[]"))
            if leader and len(leader) not in (4, 6):
                return None
            # MuPDF sometimes supplies a placeholder two-point /CL for a plain
            # box. Its first point is not reliable on rotated/cropped pages.
            if (len(leader) == 4 and intent != "/FreeTextCallout" and not get("LE")
                    and not any(_numbers(get("RD", "[]")))):
                leader = []
            box = dict(type="text", rect=self.rect(leader), text=self.text(), fit=False, fill=color,
                       opacity=opacity, **self.border(0), **_font(get("DA"), self.unit))
            if leader:
                box.update(type="callout", tips=[self.point(*leader[:2])])
            return box
        if subtype == "/Stamp":
            title = get("Contents").strip() or get("Subj").strip() or get("Name", "/Stamp").lstrip("/")
            return dict(type="stamp", rect=self.rect(), text=title[:120], **style)
        if subtype in _REGIONS:
            points = self.points(get("QuadPoints"), 4, 2000)
            if len(points) % 4:
                return None
            if not color and subtype == "/Highlight":
                style["color"] = "#ffff00"
            return dict(type="highlight", quads=[_quad(points[i:i+4]) for i in range(0, len(points), 4)], **style)

        style.update(self.border())
        if subtype in ("/Square", "/Circle", "/Polygon"):
            style["fill"] = _rgb(_numbers(get("IC", "[]")))
            if not style["width"] and not style["fill"]:
                return None
        if subtype in ("/Square", "/Circle"):
            cloud = get("BE/S") == "/C" or intent == "/PolygonCloud"
            kind = "ellipse" if subtype == "/Circle" else "cloud" if cloud else "rectangle"
            return dict(type=kind, rect=self.rect(), **style)
        if subtype == "/Line":
            points = self.points(get("L"), 2, 2)
            ends = re.findall(r"/[A-Za-z]+", get("LE"))
            if ends and ends[0] in _ARROWS and ends[-1] not in _ARROWS:
                points.reverse()
            return dict(type="arrow" if _ARROWS.intersection(ends) else "line", points=points, **style)
        if subtype in ("/Polygon", "/PolyLine"):
            kind = subtype[1:].lower()
            points = self.points(get("Vertices"), *markups.POINT_RANGE[kind])
            if kind == "polygon" and len(points) > 3 and points[0] == points[-1]:
                points.pop()
            if kind == "polygon" and (get("BE/S") == "/C" or intent == "/PolygonCloud"):
                style["variant"] = "PolygonCloud"
            return dict(type=kind, points=points, **style)
        if subtype == "/Ink":
            ink = get("InkList")
            if len(ink) > 512_000 or not re.fullmatch(r"\[\s*(?:\[[^\[\]]*\]\s*){1,60}\]", ink):
                return None
            paths = [self.points(path, 2, markups.MAX_POINTS) for path in re.findall(r"\[[^\[\]]*\]", ink)]
            if sum(map(len, paths)) > markups.MAX_POINTS:
                return None
            highlighter = get("BM") == "/Multiply" or get("Subj").lower() in ("highlight", "highlighter")
            return dict(type="highlight" if highlighter and style["width"] >= 1 else "pen", paths=paths, **style)
        return None


def decode(page, xref, policy=None):
    """Return one editable geometry/style dictionary, or None to keep the original."""
    try:
        return _Reader(page, xref).read(policy)
    except (ValueError, IndexError, TypeError, ArithmeticError, RuntimeError, AssertionError,
            markup_pdf.fitz_module().mupdf.FzErrorBase):
        # One malformed dictionary must not prevent opening the rest of a PDF.
        return None
