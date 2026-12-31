"""Printing a PDF of a review, with its markups, on a printer of this computer.

The print dialog of the screen and agents use the same operations: printers_list, print_preview, print_start,
print_status and print_cancel.

A print job is made in three steps. First the pages are copied into a PDF with the review's markups in them, and
changed as the settings ask: the markups alone, the page content lightened, one part of a page, a quarter turn. The
markups then become part of each page, so that every printer prints them. Next each page is laid out on a sheet of
the printer's paper: fitted to the area the printer can print, at its own size or at a scale, centred or placed.
Last the sheets go to the printer: on Windows as pictures at the printer's resolution through the Windows print
system, elsewhere as a PDF to the CUPS print system (lp). Copies, collating and the reverse order are made here, so
every printer prints them the same way. In the Android app the sheets go as one PDF to Android's print dialog, where
the person picks the printer (host_printer).
"""
import base64
import ctypes
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import store
from store import Problem

OPS = {
    "printers_list": ("List the printers of this computer: name, whether it is the default, its state and whether it is ready, and "
                      "to_file, true for a printer that saves a file instead of printing on paper, such as Microsoft Print to PDF. With printer, also that printer's paper sizes (id, name, and width and height in inches) and its default paper and orientation.",
                      [], ["printer"]),
    "print_preview": ("See how one page of a review's PDF comes out of the printer: a PNG picture of the sheet of paper with the page laid out on it "
                      "as settings say, the paper and the area the printer can print, in inches, and how many pages and sheets the job prints. "
                      "page counts the pages of the job from 1. Takes the printer and settings of print_start; without a printer the default printer is used.",
                      ["review", "id"], ["printer", "settings", "page"]),
    "print_start": ("Print a PDF of a review on a printer of this computer, with its markups unless settings say otherwise. Every setting is optional. "
                    "settings.pages is all, current (with settings.page), view (only the part of settings.page that settings.view gives as "
                    "[left, top, right, bottom] fractions of the page) or page numbers and ranges such as 1,3-5. paper is default (the printer's), "
                    "auto (for each page the smallest paper it fits on at its own size) or a paper id from printers_list; orientation is auto, portrait or landscape. "
                    "content is document_markups, document (no review annotations), markups or source (includes deleted source annotations). copies, collate and reverse. rotation turns the pages by 0, 90, 180 or 270 degrees. "
                    "scaling is fit (to the printable area), actual, shrink (only pages that do not fit) or custom with scale in percent. center, or offset_x "
                    "and offset_y in inches from the top left of the printable area. dim lightens the PDF's own content so the markups stand out; pins "
                    "prints the comment pins. Returns the job: follow it with print_status. A printer that saves a file (to_file in printers_list) "
                    "is refused, because Windows would ask where to save the file in a window of its own: make a PDF with pdf_save or pages_extract.",
                    ["review", "id", "printer"], ["settings"]),
    "print_status": ("Read how a print job is going: preparing, printing, done, failed or cancelled, the sheets sent and the sheets in all, and what went wrong.",
                     ["job"], []),
    "print_cancel": ("Stop a print job. Sheets the printer already has still print.", ["job"], []),
}
READS = {"printers_list", "print_preview", "print_status"}
WRITES = {"print_start", "print_cancel"}
ALL = READS | WRITES

CONTENT = ("document_markups", "document", "markups", "source")
SCALING = ("fit", "actual", "shrink", "custom")
ORIENTATION = ("auto", "portrait", "landscape")
DEFAULTS = dict(pages="all", page=1, view=None, paper="default", orientation="auto", content="document_markups",
                copies=1, collate=True, reverse=False, rotation=0, scaling="fit", scale=100, center=True,
                offset_x=0.0, offset_y=0.0, dim=False, pins=False)
DIM = .6                       # how much white covers the PDF's own content when it is dimmed
MAX_DPI = 600                  # sheets are drawn at the printer's resolution, up to this
MAX_PIXELS = 300_000_000       # and a very large sheet at less, so that it does not take all the memory
BAND_BYTES = 48 * 1024 * 1024  # a sheet goes to the printer in bands of about this size
PREVIEW = 520                  # the longer side of a preview, in pixels
KEEP_JOBS = 50
FILE_PORTS = ("PORTPROMPT:", "FILE:")   # Windows ports of printers that save a file: Windows asks where, in a window of its own
# Paper sizes in inches, for the CUPS print system and for a preview when this computer has no printer.
PAPERS = {"Letter": (8.5, 11), "Legal": (8.5, 14), "Tabloid": (11, 17), "Ledger": (17, 11), "A5": (5.83, 8.27), "A4": (8.27, 11.69),
          "A3": (11.69, 16.54), "A2": (16.54, 23.39), "A1": (23.39, 33.11), "A0": (33.11, 46.81), "ANSI C": (17, 22), "ANSI D": (22, 34),
          "ANSI E": (34, 44), "ARCH C": (18, 24), "ARCH D": (24, 36), "ARCH E": (36, 48)}
CUPS_NAMES = {"ANSI C": "ARCHC", "ANSI D": "ANSID", "ANSI E": "ANSIE", "ARCH C": "ARCHC", "ARCH D": "ARCHD", "ARCH E": "ARCHE"}


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        raise Problem("Printing needs PyMuPDF. Run python -m pip install -r requirements.txt", 422)
    return fitz


def adjust_schema(name, props):
    """Say more in the published schema than the field types do."""
    if "printer" in props:
        props["printer"]["description"] = "The printer's name, as printers_list gives it."
    if "settings" in props:
        props["settings"]["description"] = "How to print; see the operation's description. Anything left out takes its default."
        props["settings"]["properties"] = {
            "pages": {"description": "all, current, view, or page numbers and ranges such as 1,3-5."},
            "page": {"type": "integer", "minimum": 1, "description": "The current page, for pages current and view."},
            "view": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "[left, top, right, bottom] fractions of the page, for pages view."},
            "paper": {"description": "default, auto, or a paper id from printers_list."},
            "orientation": {"enum": list(ORIENTATION)}, "content": {"enum": list(CONTENT)},
            "copies": {"type": "integer", "minimum": 1, "maximum": 999}, "collate": {"type": "boolean"}, "reverse": {"type": "boolean"},
            "rotation": {"enum": [0, 90, 180, 270]}, "scaling": {"enum": list(SCALING)},
            "scale": {"type": "number", "minimum": 1, "maximum": 1000, "description": "Percent, for scaling custom."},
            "center": {"type": "boolean"}, "offset_x": {"type": "number"}, "offset_y": {"type": "number"},
            "dim": {"type": "boolean"}, "pins": {"type": "boolean"}}
    if "job" in props:
        props["job"]["description"] = "The job that print_start returned."
    if name == "print_preview" and "page" in props:
        props["page"]["minimum"] = 1
        props["page"]["description"] = "Which page of the job to show, counted from 1."


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# --- settings ----------------------------------------------------------------------------------------------------

def read_settings(raw, count):
    """The settings of a print job, checked, with the pages they choose."""
    import pages as pagework
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise Problem("settings must be an object.")
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise Problem("settings has no " + ", ".join(unknown) + ". It takes " + ", ".join(DEFAULTS) + ".")
    s = dict(DEFAULTS, **raw)

    def choice(key, options):
        if isinstance(s[key], bool) or s[key] not in options:
            raise Problem(f"settings.{key} must be " + ", ".join(map(str, options[:-1])) + " or " + str(options[-1]) + ".")

    def number(key, low, high, whole=False):
        v = s[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or whole and v != int(v) or not low <= v <= high:
            raise Problem(f"settings.{key} must be a {'whole ' if whole else ''}number from {low} to {high}.")
        s[key] = int(v) if whole else float(v)

    for key in ("collate", "reverse", "center", "dim", "pins"):
        if not isinstance(s[key], bool):
            raise Problem(f"settings.{key} must be true or false.")
    choice("content", CONTENT)
    choice("scaling", SCALING)
    choice("orientation", ORIENTATION)
    choice("rotation", (0, 90, 180, 270))
    number("copies", 1, 999, True)
    number("scale", 1, 1000)
    number("offset_x", -100, 100)
    number("offset_y", -100, 100)
    number("page", 1, count, True)
    paper = s["paper"]
    if isinstance(paper, bool) or not isinstance(paper, (str, int)) or isinstance(paper, str) and not paper.strip():
        raise Problem("settings.paper must be default, auto or a paper id from printers_list.")
    chosen = s["pages"]
    if chosen == "all":
        numbers = list(range(1, count + 1))
    elif chosen in ("current", "view"):
        numbers = [s["page"]]
    elif isinstance(chosen, list) and chosen and all(isinstance(n, int) and not isinstance(n, bool) for n in chosen):
        if any(not 1 <= n <= count for n in chosen):
            raise Problem(f"settings.pages names a page that is not in this PDF, which has {_plural(count, 'page')}.")
        numbers = list(chosen)
    elif isinstance(chosen, str):
        numbers = pagework.parse_pages(chosen, count)
    else:
        raise Problem("settings.pages must be all, current, view, or page numbers and ranges such as 1,3-5.")
    if chosen == "view":
        view = s["view"]
        if not (isinstance(view, list) and len(view) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in view)):
            raise Problem("settings.view must be [left, top, right, bottom], fractions of the page, to print the current view.")
        left, top, right, bottom = (min(1.0, max(0.0, float(v))) for v in view)
        if right - left < .002 or bottom - top < .002:
            raise Problem("settings.view must be a part of the page: its right beyond its left and its bottom below its top.")
        s["view"] = [left, top, right, bottom]
    else:
        s["view"] = None
    return s, numbers


# --- the pages to print --------------------------------------------------------------------------------------------

def _source(review, doc):
    import pages as pagework
    with store.connection() as db:
        store.require_review(db, review)
        source = pagework.pdf_source(db, review, doc)
    return source


def print_document(review, doc, s, numbers):
    """The pages to print as a PDF, in their order, with the markups made part of each page as the settings ask."""
    import markups
    fitz = _fitz()
    marks = s["content"] != "document"
    _, data, _ = markups.export_pdf(review, doc, pages=numbers, mode="source" if s["content"]=="source" else "current" if marks else "clean", pins=marks and s["content"]!="source" and s["pins"])
    with store.PDF_LOCK:
        pdf = fitz.open(stream=data, filetype="pdf")
        try:
            for page in pdf:
                if s["content"] == "markups":
                    for xref in page.get_contents():           # the markups alone: the page's own content goes
                        pdf.update_stream(xref, b"")
                elif s["dim"]:
                    # White over the content, under the markups: they are added to the page after it.
                    page.draw_rect(fitz.Rect(-1e4, -1e4, 1e4, 1e4), color=None, fill=(1, 1, 1), fill_opacity=DIM, overlay=True, width=0)
            pdf.bake(annots=True, widgets=True)
            if s["view"]:
                page = pdf[0]
                r, (left, top, right, bottom) = page.rect, s["view"]
                shown = fitz.Rect(r.x0 + left * r.width, r.y0 + top * r.height, r.x0 + right * r.width, r.y0 + bottom * r.height)
                plain = shown * page.derotation_matrix
                plain.normalize()
                box = page.cropbox
                page.set_cropbox(fitz.Rect(plain.x0 + box.x0, plain.y0 + box.y0, plain.x1 + box.x0, plain.y1 + box.y0) & page.mediabox)
            if s["rotation"]:
                for page in pdf:
                    page.set_rotation((page.rotation + s["rotation"]) % 360)
        except BaseException:
            pdf.close()
            raise
    return pdf


def choose_paper(width, height, s, info):
    """The paper for a page of width x height inches, as the settings say: the printer's own, one by its id, or the best fit."""
    papers = info["papers"]
    if s["paper"] == "default":
        return info["paper"]
    if s["paper"] != "auto":
        for paper in papers:
            if str(paper["id"]) == str(s["paper"]):
                return paper["id"]
        raise Problem(f"{info['printer'] or 'This printer'} has no paper {s['paper']}. Its papers are listed by printers_list with printer.")
    if not papers:
        return info["paper"]
    long, short = max(width, height), min(width, height)
    fits = [p for p in papers if max(p["w"], p["h"]) >= long * .98 and min(p["w"], p["h"]) >= short * .98]
    pick = min(fits, key=lambda p: p["w"] * p["h"]) if fits else max(papers, key=lambda p: p["w"] * p["h"])
    return pick["id"]


def place(width, height, sheet, s):
    """Where a page of width x height points goes on a sheet: its rectangle in points from the paper's top left, and the scale."""
    ax, ay, aw, ah = (v * 72 for v in sheet["area"])
    fit = min(aw / width, ah / height)
    scale = {"fit": fit, "actual": 1.0, "shrink": min(1.0, fit), "custom": s["scale"] / 100}[s["scaling"]]
    w, h = width * scale, height * scale
    if s["center"]:
        x, y = ax + (aw - w) / 2, ay + (ah - h) / 2
    else:
        x, y = ax + s["offset_x"] * 72, ay + s["offset_y"] * 72
    return (x, y, x + w, y + h), scale


def compose(src, s, printer, info, system):
    """Each page laid out on its sheet of paper: a PDF with a page for each sheet, and what each sheet is."""
    fitz = _fitz()
    out, plan, sheets = fitz.open(), [], {}
    with store.PDF_LOCK:
        for index, page in enumerate(src):
            w, h, turn = page.rect.width, page.rect.height, page.rotation       # the page as it is shown: turned by its rotation
            landscape = w > h if s["orientation"] == "auto" else s["orientation"] == "landscape"
            paper = choose_paper(w / 72, h / 72, s, info)
            key = (paper, landscape)
            if key not in sheets:
                sheets[key] = system.sheet(printer, paper, landscape) if printer else _plain_sheet(paper, landscape)
            sheet = sheets[key]
            target = out.new_page(width=sheet["w"] * 72, height=sheet["h"] * 72)
            rect, scale = place(w, h, sheet, s)
            if turn:
                page.set_rotation(0)      # show_pdf_page leaves out a page that is both turned and cropped: it turns the page itself
            target.show_pdf_page(fitz.Rect(rect), src, index, rotate=-turn)
            plan.append(dict(paper=paper, landscape=landscape, sheet=sheet, scale=scale))
    return out, plan


def order(count, s):
    """The sheets in the order they go to the printer, copies included."""
    pages = list(range(count))[::-1] if s["reverse"] else list(range(count))
    if s["collate"]:
        return pages * s["copies"]
    return [p for p in pages for _ in range(s["copies"])]


# --- the printers of this computer ---------------------------------------------------------------------------------

def _plain_sheet(paper, landscape):
    """A sheet of a known paper size with a quarter inch the printer cannot reach, for a preview without a printer."""
    w, h = PAPERS.get(str(paper), PAPERS["Letter"])
    w, h = (max(w, h), min(w, h)) if landscape else (min(w, h), max(w, h))
    return dict(w=w, h=h, area=(.25, .25, w - .5, h - .5), dpi=(300, 300))


PLAIN = dict(printer="", papers=[dict(id=name, name=name, w=min(size), h=max(size)) for name, size in PAPERS.items() if name != "Ledger"],
             paper="Letter", orientation="portrait")


class NoPrinters:
    """This computer has no print system MarkZeroPDF can use."""
    def printers(self):
        return []

    def default(self):
        return ""

    def papers(self, name):
        raise Problem("This computer has no print system MarkZeroPDF can use.", 409)

    def sheet(self, name, paper, landscape):
        raise Problem("This computer has no print system MarkZeroPDF can use.", 409)

    def send(self, name, title, sheets, job):
        raise Problem("This computer has no print system MarkZeroPDF can use.", 409)


STATUS = ((0x1, "Paused", True), (0x2, "Error", True), (0x8, "Paper jam", True), (0x10, "Out of paper", True),
          (0x20, "Manual feed", False), (0x40, "Paper problem", True), (0x80, "Offline", True), (0x200, "Busy", False),
          (0x400, "Printing", False), (0x800, "Output bin full", True), (0x1000, "Not available", True), (0x2000, "Waiting", False),
          (0x4000, "Processing", False), (0x8000, "Initializing", False), (0x10000, "Warming up", False), (0x20000, "Toner low", False),
          (0x40000, "No toner", True), (0x100000, "Needs attention", True), (0x200000, "Out of memory", True), (0x400000, "Door open", True),
          (0x1000000, "Power save", False))


def describe(status, attributes=0):
    """The state of a Windows printer in words, and whether it can print now."""
    words = [word for flag, word, _ in STATUS if status & flag]
    blocked = any(status & flag for flag, _, stops in STATUS if stops)
    if attributes & 0x400:              # PRINTER_ATTRIBUTE_WORK_OFFLINE
        words.insert(0, "Offline")
        blocked = True
    return (", ".join(words) or "Ready"), not blocked


class WindowsPrinters:
    """The printers of Windows, through the print spooler and GDI."""
    LOGPIXELSX, LOGPIXELSY, HORZRES, VERTRES = 88, 90, 8, 10
    PHYSICALWIDTH, PHYSICALHEIGHT, PHYSICALOFFSETX, PHYSICALOFFSETY = 110, 111, 112, 113
    DC_PAPERS, DC_PAPERSIZE, DC_PAPERNAMES = 2, 3, 16
    DM_OUT_BUFFER, DM_IN_BUFFER = 2, 8
    DM_ORIENTATION, DM_PAPERSIZE, DM_COPIES, DM_COLLATE = 0x1, 0x2, 0x100, 0x8000
    AT_FIELDS, AT_ORIENTATION, AT_PAPER, AT_COPIES, AT_COLLATE = 72, 76, 78, 86, 100       # places in a DEVMODEW
    HALFTONE, DIB_RGB_COLORS, SRCCOPY = 4, 0, 0x00CC0020

    def __init__(self):
        from ctypes import wintypes as w
        self.w = w

        class PRINTER_INFO_2(ctypes.Structure):
            _fields_ = ([(n, w.LPWSTR) for n in ("pServerName", "pPrinterName", "pShareName", "pPortName", "pDriverName", "pComment", "pLocation")] +
                        [("pDevMode", ctypes.c_void_p)] + [(n, w.LPWSTR) for n in ("pSepFile", "pPrintProcessor", "pDatatype", "pParameters")] +
                        [("pSecurityDescriptor", ctypes.c_void_p)] +
                        [(n, w.DWORD) for n in ("Attributes", "Priority", "DefaultPriority", "StartTime", "UntilTime", "Status", "cJobs", "AveragePPM")])

        class DOCINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_int), ("lpszDocName", w.LPCWSTR), ("lpszOutput", w.LPCWSTR), ("lpszDatatype", w.LPCWSTR), ("fwType", w.DWORD)]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD), ("biBitCount", w.WORD),
                        ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG),
                        ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD)]

        self.PRINTER_INFO_2, self.DOCINFO, self.BITMAPINFOHEADER = PRINTER_INFO_2, DOCINFO, BITMAPINFOHEADER
        spool, gdi = ctypes.WinDLL("winspool.drv", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
        dword = ctypes.POINTER(w.DWORD)
        spool.EnumPrintersW.argtypes = [w.DWORD, w.LPWSTR, w.DWORD, ctypes.c_void_p, w.DWORD, dword, dword]
        spool.EnumPrintersW.restype = w.BOOL
        spool.GetDefaultPrinterW.argtypes = [w.LPWSTR, dword]
        spool.GetDefaultPrinterW.restype = w.BOOL
        spool.OpenPrinterW.argtypes = [w.LPWSTR, ctypes.POINTER(w.HANDLE), ctypes.c_void_p]
        spool.OpenPrinterW.restype = w.BOOL
        spool.ClosePrinter.argtypes = [w.HANDLE]
        spool.ClosePrinter.restype = w.BOOL
        spool.DocumentPropertiesW.argtypes = [w.HWND, w.HANDLE, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.DWORD]
        spool.DocumentPropertiesW.restype = w.LONG
        spool.DeviceCapabilitiesW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.WORD, ctypes.c_void_p, ctypes.c_void_p]
        spool.DeviceCapabilitiesW.restype = ctypes.c_int
        for name in ("CreateDCW", "CreateICW"):
            getattr(gdi, name).argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p]
            getattr(gdi, name).restype = w.HDC
        gdi.DeleteDC.argtypes = [w.HDC]
        gdi.DeleteDC.restype = w.BOOL
        gdi.GetDeviceCaps.argtypes = [w.HDC, ctypes.c_int]
        gdi.GetDeviceCaps.restype = ctypes.c_int
        gdi.StartDocW.argtypes = [w.HDC, ctypes.POINTER(DOCINFO)]
        gdi.StartDocW.restype = ctypes.c_int
        for name in ("StartPage", "EndPage", "EndDoc", "AbortDoc"):
            getattr(gdi, name).argtypes = [w.HDC]
            getattr(gdi, name).restype = ctypes.c_int
        gdi.ResetDCW.argtypes = [w.HDC, ctypes.c_void_p]
        gdi.ResetDCW.restype = w.HDC
        gdi.SetStretchBltMode.argtypes = [w.HDC, ctypes.c_int]
        gdi.SetStretchBltMode.restype = ctypes.c_int
        gdi.SetBrushOrgEx.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        gdi.SetBrushOrgEx.restype = w.BOOL
        gdi.StretchDIBits.argtypes = [w.HDC] + [ctypes.c_int] * 8 + [ctypes.c_void_p, ctypes.c_void_p, w.UINT, w.DWORD]
        gdi.StretchDIBits.restype = ctypes.c_int
        self.spool, self.gdi = spool, gdi
        self.ports = {}

    def default(self):
        size = self.w.DWORD(0)
        self.spool.GetDefaultPrinterW(None, ctypes.byref(size))
        if not size.value:
            return ""
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if self.spool.GetDefaultPrinterW(buffer, ctypes.byref(size)) else ""

    def printers(self):
        flags = 0x2 | 0x4                    # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed, count = self.w.DWORD(0), self.w.DWORD(0)
        self.spool.EnumPrintersW(flags, None, 2, None, 0, ctypes.byref(needed), ctypes.byref(count))
        if not needed.value:
            return []
        buffer = ctypes.create_string_buffer(needed.value)
        if not self.spool.EnumPrintersW(flags, None, 2, buffer, needed, ctypes.byref(needed), ctypes.byref(count)):
            raise Problem("The printers of this computer could not be listed.", 500)
        items, default, out = ctypes.cast(buffer, ctypes.POINTER(self.PRINTER_INFO_2)), self.default(), []
        for i in range(count.value):
            item = items[i]
            if not item.pPrinterName:
                continue
            self.ports[item.pPrinterName] = item.pPortName or ""
            status, ready = describe(item.Status, item.Attributes)
            out.append(dict(name=item.pPrinterName, default=item.pPrinterName == default, status=status, ready=ready,
                            location=item.pLocation or "", comment=item.pComment or "",
                            to_file=(item.pPortName or "").strip().upper() in FILE_PORTS))
        return out

    def _port(self, name):
        if name not in self.ports:
            self.printers()
        if name not in self.ports:
            raise Problem(f"There is no printer {name} on this computer.", 404)
        return self.ports[name]

    def devmode(self, name, paper=None, landscape=None):
        """The printer's settings for a job: its own, with the paper and orientation given and one copy (copies are made here)."""
        handle = self.w.HANDLE()
        if not self.spool.OpenPrinterW(name, ctypes.byref(handle), None):
            raise Problem(f"The printer {name} could not be reached.", 409)
        try:
            size = self.spool.DocumentPropertiesW(None, handle, name, None, None, 0)
            if size <= 0:
                raise Problem(f"The printer {name} did not give its settings.", 409)
            mine = ctypes.create_string_buffer(size)
            if self.spool.DocumentPropertiesW(None, handle, name, mine, None, self.DM_OUT_BUFFER) < 0:
                raise Problem(f"The printer {name} did not give its settings.", 409)
            if paper is None and landscape is None:
                return mine
            fields = self.DM_COPIES
            struct.pack_into("<h", mine, self.AT_COPIES, 1)
            if paper is not None:
                struct.pack_into("<h", mine, self.AT_PAPER, int(paper))
                fields |= self.DM_PAPERSIZE
            if landscape is not None:
                struct.pack_into("<h", mine, self.AT_ORIENTATION, 2 if landscape else 1)
                fields |= self.DM_ORIENTATION
            struct.pack_into("<I", mine, self.AT_FIELDS, struct.unpack_from("<I", mine, self.AT_FIELDS)[0] | fields)
            merged = ctypes.create_string_buffer(size)
            if self.spool.DocumentPropertiesW(None, handle, name, merged, mine, self.DM_IN_BUFFER | self.DM_OUT_BUFFER) < 0:
                raise Problem(f"The printer {name} did not take these settings.", 409)
            return merged
        finally:
            self.spool.ClosePrinter(handle)

    def papers(self, name):
        port, caps = self._port(name), self.spool.DeviceCapabilitiesW
        count = caps(name, port, self.DC_PAPERS, None, None)
        papers = []
        if count > 0:
            ids, sizes = (self.w.WORD * count)(), (self.w.POINT * count)()
            names = ctypes.create_unicode_buffer(64 * count)
            caps(name, port, self.DC_PAPERS, ids, None)
            caps(name, port, self.DC_PAPERSIZE, sizes, None)
            caps(name, port, self.DC_PAPERNAMES, names, None)
            for i in range(count):
                label = ctypes.wstring_at(ctypes.addressof(names) + i * 128, 64).split("\0")[0].strip()
                w, h = sizes[i].x / 254, sizes[i].y / 254         # tenths of a millimetre
                if ids[i] and w > 0 and h > 0:
                    papers.append(dict(id=int(ids[i]), name=label or f"Paper {ids[i]}", w=round(min(w, h), 3), h=round(max(w, h), 3)))
        mine = self.devmode(name)
        paper, orientation = struct.unpack_from("<h", mine, self.AT_PAPER)[0], struct.unpack_from("<h", mine, self.AT_ORIENTATION)[0]
        if papers and paper not in {p["id"] for p in papers}:
            paper = papers[0]["id"]
        return dict(printer=name, papers=papers, paper=paper, orientation="landscape" if orientation == 2 else "portrait")

    def _caps(self, dc):
        get = lambda index: self.gdi.GetDeviceCaps(dc, index)
        dx, dy = get(self.LOGPIXELSX) or 300, get(self.LOGPIXELSY) or 300
        return dict(w=get(self.PHYSICALWIDTH) / dx, h=get(self.PHYSICALHEIGHT) / dy,
                    area=(get(self.PHYSICALOFFSETX) / dx, get(self.PHYSICALOFFSETY) / dy, get(self.HORZRES) / dx, get(self.VERTRES) / dy),
                    dpi=(dx, dy), pixels=(get(self.HORZRES), get(self.VERTRES)))

    def sheet(self, name, paper, landscape):
        self._port(name)
        dc = self.gdi.CreateICW("WINSPOOL", name, None, self.devmode(name, paper, landscape))
        if not dc:
            raise Problem(f"The printer {name} could not be reached.", 409)
        try:
            sheet = self._caps(dc)
        finally:
            self.gdi.DeleteDC(dc)
        if sheet["w"] <= 0 or sheet["h"] <= 0 or sheet["area"][2] <= 0 or sheet["area"][3] <= 0:
            raise Problem(f"The printer {name} gave no size for this paper.", 409)
        return sheet

    def send(self, name, title, sheets, job, output=None):
        """Print the sheets: each is a page of the composed PDF with its paper and orientation. output, when given, is a
        file the printer's driver writes instead of printing, as Microsoft Print to PDF does."""
        gdi, dc, current, started = self.gdi, None, None, False
        try:
            for page, paper, landscape in sheets:
                if job.cancelled():
                    break
                key = (paper, landscape)
                if key != current:
                    mode = self.devmode(name, paper, landscape)
                    if dc is None:
                        dc = gdi.CreateDCW("WINSPOOL", name, None, mode)
                        if not dc:
                            raise Problem(f"The printer {name} could not be reached.", 409)
                    elif not gdi.ResetDCW(dc, mode):
                        raise Problem(f"The printer {name} did not take the next paper.", 409)
                    current = key
                if not started:
                    info = self.DOCINFO(ctypes.sizeof(self.DOCINFO), title, output, None, 0)
                    if gdi.StartDocW(dc, ctypes.byref(info)) <= 0:
                        raise Problem(f"The printer {name} did not take the print job.", 409)
                    started = True
                if gdi.StartPage(dc) <= 0:
                    raise Problem(f"The printer {name} did not start a sheet.", 409)
                gdi.SetStretchBltMode(dc, self.HALFTONE)
                gdi.SetBrushOrgEx(dc, 0, 0, None)
                self._draw(dc, page, job)
                if gdi.EndPage(dc) <= 0:
                    raise Problem(f"The printer {name} did not take a sheet.", 409)
                job.sheet_sent()
            if started:
                if job.cancelled():
                    gdi.AbortDoc(dc)
                elif gdi.EndDoc(dc) <= 0:
                    raise Problem(f"The printer {name} did not finish the print job.", 409)
                started = False
        finally:
            if dc:
                if started:
                    gdi.AbortDoc(dc)
                gdi.DeleteDC(dc)

    def _draw(self, dc, page, job):
        """Draw one sheet: the area the printer can print, from the composed page, in bands at up to MAX_DPI."""
        fitz, caps = _fitz(), self._caps(dc)
        (dx, dy), (pw, ph) = caps["dpi"], caps["pixels"]
        ox, oy = caps["area"][0] * 72, caps["area"][1] * 72
        rx, ry = min(dx, MAX_DPI), min(dy, MAX_DPI)
        shrink = min(1.0, math.sqrt(MAX_PIXELS / max(1, pw * rx / dx * ph * ry / dy)))
        rx, ry = rx * shrink, ry * shrink
        width, height = math.ceil(pw * rx / dx), math.ceil(ph * ry / dy)
        zx, zy = rx / 72, ry / 72
        matrix = fitz.Matrix(zx, 0, 0, zy, -ox * zx, -oy * zy)       # the printable area's corner is pixel 0, 0
        rows = max(16, BAND_BYTES // (width * 3 + 3))
        with store.PDF_LOCK:
            drawing = page.get_displaylist()          # the page is read once, and each band is drawn from what was read
        for top in range(0, height, rows):
            if job.cancelled():
                return
            bottom = min(height, top + rows)
            clip = fitz.Rect(ox, oy + top / zy, ox + width / zx, oy + bottom / zy)
            with store.PDF_LOCK:
                pix = drawing.get_pixmap(matrix=matrix, clip=clip, alpha=False, colorspace=fitz.csRGB)
                w, h, data = pix.width, pix.height, bytearray(pix.samples)
                pix = None
            data[0::3], data[2::3] = data[2::3], data[0::3]          # Windows takes blue, green, red
            stride = (w * 3 + 3) & ~3
            if stride != w * 3:
                pad, line = bytes(stride - w * 3), w * 3
                data = bytearray(b"".join(bytes(data[i * line:(i + 1) * line]) + pad for i in range(h)))
            header = self.BITMAPINFOHEADER(ctypes.sizeof(self.BITMAPINFOHEADER), w, -h, 1, 24, 0, 0, 0, 0, 0, 0)
            y0, y1 = round(top * dy / ry), round((top + h) * dy / ry)
            bits = (ctypes.c_char * len(data)).from_buffer(data)
            if self.gdi.StretchDIBits(dc, 0, y0, round(w * dx / rx), y1 - y0, 0, 0, w, h, bits, ctypes.byref(header), self.DIB_RGB_COLORS, self.SRCCOPY) <= 0:
                raise Problem("The printer did not take a part of the sheet.", 409)


class CupsPrinters:
    """The printers of the CUPS print system, on macOS and Linux."""
    def _run(self, *args):
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def default(self):
        text = self._run("lpstat", "-d")
        return text.split(":", 1)[1].strip() if ":" in text and "no system default" not in text else ""

    def printers(self):
        default, out = self.default(), []
        for line in self._run("lpstat", "-p").splitlines():
            if not line.startswith("printer "):
                continue
            name = line.split()[1]
            ready = "disabled" not in line
            out.append(dict(name=name, default=name == default, status="Ready" if ready else "Not available", ready=ready, location="", comment="",
                            to_file=False))
        return out

    def papers(self, name):
        if name not in {p["name"] for p in self.printers()}:
            raise Problem(f"There is no printer {name} on this computer.", 404)
        papers, default = [], ""
        for line in self._run("lpoptions", "-p", name, "-l").splitlines():
            if line.split("/", 1)[0] not in ("PageSize", "media"):
                continue
            for word in line.split(":", 1)[1].split():
                key = word.lstrip("*")
                size = next((v for k, v in PAPERS.items() if k.replace(" ", "").lower() == key.lower() or CUPS_NAMES.get(k, "").lower() == key.lower()), None)
                if size:
                    papers.append(dict(id=key, name=key, w=min(size), h=max(size)))
                    if word.startswith("*"):
                        default = key
        if not papers:
            papers = [dict(p) for p in PLAIN["papers"]]
        return dict(printer=name, papers=papers, paper=default or papers[0]["id"], orientation="portrait")

    def sheet(self, name, paper, landscape):
        size = next((v for k, v in PAPERS.items() if k.replace(" ", "").lower() == str(paper).lower() or CUPS_NAMES.get(k, "").lower() == str(paper).lower()), PAPERS["Letter"])
        w, h = (max(size), min(size)) if landscape else (min(size), max(size))
        return dict(w=w, h=h, area=(.25, .25, w - .5, h - .5), dpi=(300, 300))

    def send(self, name, title, sheets, job):
        fitz = _fitz()
        runs = []                                     # sheets on the same paper go together
        for page, paper, landscape in sheets:
            if runs and runs[-1][0] == (paper, landscape):
                runs[-1][1].append(page)
            else:
                runs.append(((paper, landscape), [page]))
        for (paper, landscape), pages in runs:
            if job.cancelled():
                return
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "print.pdf"
                with store.PDF_LOCK:
                    out = fitz.open()
                    for page in pages:
                        out.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
                    out.save(path)
                    out.close()
                done = subprocess.run(["lp", "-d", name, "-t", title, "-o", "media=" + str(paper), "-o", "print-scaling=none",
                                       "-o", "orientation-requested=" + ("4" if landscape else "3"), str(path)], capture_output=True, text=True, timeout=120)
                if done.returncode:
                    raise Problem(f"The printer {name} did not take the print job. " + (done.stderr or done.stdout).strip(), 409)
            for _ in pages:
                job.sheet_sent()


# Set by an app that prints through its platform's own print dialog (the Android app): an object with name (how the
# printer is listed), paper (the paper to start with, a key of PAPERS) and print(path, title, paper, landscape), which
# hands over a finished PDF of the sheets. The dialog it opens chooses the printer; printing goes on there.
host_printer = None
KEEP_HANDED = 24 * 3600     # PDFs handed to the platform's print dialog stay this long: it reads them while it prints


class HostPrinters:
    """The print dialog of the app around MarkZeroPDF, as one printer. Every paper of PAPERS can be chosen."""
    def __init__(self, host):
        self.host = host

    def printers(self):
        return [dict(name=self.host.name, default=True, status="Ready", ready=True, location="", to_file=False,
                     comment="The printer is chosen in the next step, in the system's print dialog.")]

    def default(self):
        return self.host.name

    def papers(self, name):
        if name != self.host.name:
            raise Problem(f"There is no printer {name} on this device.", 404)
        paper = getattr(self.host, "paper", "Letter")
        return dict(printer=name, papers=[dict(p) for p in PLAIN["papers"]], paper=paper if paper in PAPERS else "Letter", orientation="portrait")

    def sheet(self, name, paper, landscape):
        return _plain_sheet(paper, landscape)

    def send(self, name, title, sheets, job):
        fitz = _fitz()
        folder = store.DATA / "print"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("PJ-*.pdf"):
            try:
                if time.time() - old.stat().st_mtime > KEEP_HANDED:
                    old.unlink()
            except OSError:
                pass
        path = folder / (job.id + ".pdf")
        with store.PDF_LOCK:
            out = fitz.open()
            try:
                for page, _, _ in sheets:
                    if job.cancelled():
                        return
                    out.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
                out.save(path, garbage=1, deflate=True)
            finally:
                out.close()
        _, paper, landscape = sheets[0]
        self.host.print(str(path), title, str(paper), bool(landscape))
        for _ in sheets:
            job.sheet_sent()


_SYSTEM = None
_SYSTEM_LOCK = threading.Lock()


def system():
    """The print system of this computer."""
    global _SYSTEM
    if host_printer is not None:
        return HostPrinters(host_printer)
    with _SYSTEM_LOCK:
        if _SYSTEM is None:
            if sys.platform == "win32":
                _SYSTEM = WindowsPrinters()
            elif shutil.which("lp") and shutil.which("lpstat"):
                _SYSTEM = CupsPrinters()
            else:
                _SYSTEM = NoPrinters()
        return _SYSTEM


# --- print jobs ----------------------------------------------------------------------------------------------------

class Job:
    def __init__(self, printer, title, pages, copies):
        self.id = "PJ-" + uuid.uuid4().hex[:12]
        self.printer, self.title, self.pages, self.copies = printer, title, pages, copies
        self.state, self.sent, self.total, self.error = "preparing", 0, pages * copies, ""
        self.started, self.ended = time.time(), None
        self._cancel, self._lock = threading.Event(), threading.Lock()

    def cancelled(self):
        return self._cancel.is_set()

    def cancel(self):
        """Stop the job. Before its first sheet goes, nothing prints."""
        with self._lock:
            if self.state in ("preparing", "printing"):
                self._cancel.set()
                if self.state == "preparing":
                    self.state = "cancelled"

    def printing(self):
        """The sheets are ready: say so, unless the job was stopped meanwhile."""
        with self._lock:
            if self._cancel.is_set():
                return False
            self.state = "printing"
            return True

    def end(self, error=""):
        with self._lock:
            self.state = "failed" if error else "cancelled" if self._cancel.is_set() else "done"
            self.error, self.ended = error, time.time()

    def sheet_sent(self):
        self.sent += 1

    def answer(self):
        out = dict(job=self.id, state=self.state, printer=self.printer, name=self.title, pages=self.pages, copies=self.copies,
                   sheets=self.total, sent=self.sent)
        if self.error:
            out["error"] = self.error
        return out


JOBS = {}
JOBS_LOCK = threading.Lock()


def _keep(job):
    with JOBS_LOCK:
        JOBS[job.id] = job
        ended = sorted((j for j in JOBS.values() if j.ended), key=lambda j: j.ended)
        for old in ended[:max(0, len(JOBS) - KEEP_JOBS)]:
            del JOBS[old.id]


def _job(p):
    with JOBS_LOCK:
        job = JOBS.get(store.string(p.get("job"), "job", True, 40))
    if not job:
        raise Problem("There is no print job " + str(p.get("job")) + ". Jobs are kept while MarkZeroPDF runs.", 404)
    return job


def _printer(printers, name):
    """The printer of that name, as printers_list gives it."""
    found = next((x for x in printers.printers() if x["name"] == name), None)
    if found is None:
        raise Problem(f"There is no printer {name} on this computer. printers_list names the printers.", 404)
    return found


def _printer_info(printers, name):
    if not name:
        return None
    _printer(printers, name)
    return printers.papers(name)


def _work(job, printers, review, doc, s, numbers, info, output):
    src = out = None
    error = ""
    try:
        src = print_document(review, doc, s, numbers)
        if not job.cancelled():
            out, plan = compose(src, s, job.printer, info, printers)
            sheets = [(out[i], plan[i]["paper"], plan[i]["landscape"]) for i in order(len(plan), s)]
            if job.printing():
                if output is None:
                    printers.send(job.printer, job.title, sheets, job)
                else:
                    printers.send(job.printer, job.title, sheets, job, output=output)
    except Problem as e:
        error = str(e)
    except Exception as e:                                   # anything else the printer or its driver did
        error = "The print job stopped: " + (str(e) or type(e).__name__)
    finally:
        job.end(error)
        with store.PDF_LOCK:
            for pdf in (out, src):
                if pdf is not None:
                    pdf.close()


def start(p, actor, client, *, output=None, wait=False):
    """Begin a print job. It runs on its own thread; print_status follows it. output and wait serve tests and scripts."""
    review, doc = store.key(p.get("review")), store.key(p.get("id"))
    printer = store.string(p.get("printer"), "printer", True, 300)
    source = _source(review, doc)
    s, numbers = read_settings(p.get("settings"), len(source["pages"]))
    printers = system()
    if _printer(printers, printer).get("to_file") and output is None:
        # Windows would show its Save dialog from this service, where it can open behind the app window and hold the job.
        raise Problem(f"{printer} saves a file instead of printing on paper, and Windows would ask where to save it in a window of its own. "
                      "To make a PDF, use Save as or Download a copy instead (pdf_save or pages_extract).", 409)
    info = printers.papers(printer)
    if s["paper"] not in ("default", "auto"):
        choose_paper(1, 1, s, info)                         # an unknown paper is refused now, not later
    title = (source.get("label") or source["name"])[:200]
    job = Job(printer, title, len(numbers), s["copies"])
    _keep(job)
    with store.connection(True) as db:
        store.event(db, actor, client, review, doc, "pdf.print", dict(doc=doc, printer=printer, pages=numbers, copies=s["copies"],
                                                                       content=s["content"], sheets=job.total, job=job.id))
    worker = threading.Thread(target=_work, args=(job, printers, review, doc, s, numbers, info, output), name="print " + job.id, daemon=True)
    worker.start()
    if wait:
        worker.join()
    return job.answer()


def preview(p):
    """One page of a print job, as it comes out of the printer."""
    fitz = _fitz()
    review, doc = store.key(p.get("review")), store.key(p.get("id"))
    source = _source(review, doc)
    s, numbers = read_settings(p.get("settings"), len(source["pages"]))
    printers = system()
    printer = p.get("printer")
    printer = store.string(printer, "printer", False, 300) if printer else printers.default()
    info = _printer_info(printers, printer) if printer else dict(PLAIN)
    index = p.get("page", 1)
    if isinstance(index, bool) or not isinstance(index, int) or not 1 <= index <= len(numbers):
        raise Problem(f"page must be a page of the job, from 1 to {len(numbers)}.")
    src = print_document(review, doc, s, [numbers[index - 1]])
    try:
        out, plan = compose(src, s, printer, info, printers)
        try:
            with store.PDF_LOCK:
                sheet = out[0]
                zoom = PREVIEW / max(sheet.rect.width, sheet.rect.height)
                png = sheet.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png")
        finally:
            out.close()
    finally:
        src.close()
    step = plan[0]
    names = {str(paper["id"]): paper["name"] for paper in info["papers"]}
    return dict(image=base64.b64encode(png).decode(), page=index, pages=len(numbers), sheets=len(numbers) * s["copies"],
                source_page=numbers[index - 1], printer=printer or "",
                paper=dict(id=step["paper"], name=names.get(str(step["paper"]), str(step["paper"])), w=round(step["sheet"]["w"], 3),
                           h=round(step["sheet"]["h"], 3), landscape=step["landscape"]),
                area=[round(v, 3) for v in step["sheet"]["area"]], scale=round(step["scale"], 4))


def operation(op, p, actor, client):
    store.obj(p)
    if op in WRITES:
        actor = store.string(actor, "actor", True, 200)
    if op == "printers_list":
        printers = system()
        found = printers.printers()
        out = dict(printers=found, default=next((x["name"] for x in found if x["default"]), None))
        if p.get("printer"):
            out.update({k: v for k, v in _printer_info(printers, store.string(p["printer"], "printer", True, 300)).items() if k != "printer"})
        return out
    if op == "print_preview":
        return preview(p)
    if op == "print_start":
        return start(p, actor, client)
    if op == "print_status":
        return _job(p).answer()
    if op == "print_cancel":
        job = _job(p)
        job.cancel()
        return job.answer()
    raise Problem("Unknown operation", 404)
