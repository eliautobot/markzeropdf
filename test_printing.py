"""Printing: the printers of this computer, the preview, print jobs and their settings.

A stand-in print system takes the place of the real one, so these tests never print.
"""
import base64
import io
import json
import sys
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

import pymupdf as fitz

import printing
import qc
import store
import workspace_agent as wa
from test_markups import Workspace


def encoded(raw): return base64.b64encode(raw).decode()


def plan_pdf():
    """Three 17 x 11 inch sheets that say which they are, each with a black title bar. The first has a green box in its
    top left quarter and a blue one in its bottom right quarter."""
    with fitz.open() as pdf:
        for n in range(1, 4):
            page = pdf.new_page(width=1224, height=792)
            page.insert_text((80, 120), f"Sheet {n}", fontsize=60)
            page.draw_rect(fitz.Rect(80, 680, 500, 740), color=None, fill=(0, 0, 0), width=0)
            if n == 1:
                page.draw_rect(fitz.Rect(100, 200, 400, 350), color=None, fill=(0, .8, 0), width=0)
                page.draw_rect(fitz.Rect(800, 450, 1100, 600), color=None, fill=(0, 0, 1), width=0)
        return pdf.tobytes()


def tally(pix):
    """Pixels of a sheet by colour: red, green, blue, and the darkest of the rest."""
    found = dict(red=0, green=0, blue=0, darkest=255)
    for colour, count in pix.color_count(colors=True).items():
        r, g, b = colour[0], colour[1], colour[2]
        if r > 200 and g < 80 and b < 80: found["red"] += count
        elif g > 150 and r < 80 and b < 80: found["green"] += count
        elif b > 200 and r < 80 and g < 80: found["blue"] += count
        elif max(r, g, b) - min(r, g, b) < 12: found["darkest"] = min(found["darkest"], (r + g + b) // 3)
    return found


class FakePrinters:
    """A stand-in print system: two printers, and what each job sent to them."""
    PAPERS = {"Office laser": [dict(id=1, name="Letter", w=8.5, h=11), dict(id=5, name="Legal", w=8.5, h=14), dict(id=3, name="Tabloid", w=11, h=17)],
              "Plotter": [dict(id=1, name="Letter", w=8.5, h=11), dict(id=24, name="ARCH D", w=24, h=36)]}

    def __init__(self):
        self.jobs, self.hold, self.fail = [], None, ""

    def printers(self):
        return [dict(name="Office laser", default=True, status="Ready", ready=True, location="", comment="", to_file=False),
                dict(name="Plotter", default=False, status="Offline", ready=False, location="", comment="", to_file=False)]

    def default(self): return "Office laser"

    def papers(self, name):
        return dict(printer=name, papers=[dict(p) for p in self.PAPERS[name]], paper=1, orientation="portrait")

    def sheet(self, name, paper, landscape):
        size = next(p for p in self.PAPERS[name] if p["id"] == paper)
        w, h = (size["h"], size["w"]) if landscape else (size["w"], size["h"])
        return dict(w=w, h=h, area=(.25, .25, w - .5, h - .5), dpi=(300, 300))

    def send(self, name, title, sheets, job, output=None):
        sent = []
        self.jobs.append(dict(printer=name, title=title, sheets=sent, output=output))
        for page, paper, landscape in sheets:
            if self.hold: self.hold.wait(10)
            if job.cancelled(): return
            if self.fail: raise store.Problem(self.fail, 409)
            with store.PDF_LOCK:
                words = page.get_text().split()
                found = page.search_for("Sheet")
                sent.append(dict(number=words[words.index("Sheet") + 1] if "Sheet" in words else None, paper=paper, landscape=landscape,
                                 size=(page.rect.width / 72, page.rect.height / 72), annots=len(list(page.annots())),
                                 at=tuple(found[0])[:2] if found else None, colours=tally(page.get_pixmap(dpi=40, alpha=False))))
            job.sheet_sent()


class PrintCase(Workspace):
    def setUp(self):
        super().setUp()
        self.printers = FakePrinters()
        swap = patch.object(printing, "_SYSTEM", self.printers); swap.start(); self.addCleanup(swap.stop)
        self.write("source_add", review="R", id="SET", name="Bridge plans.pdf", content=encoded(plan_pdf()))
        self.write("markup_create", review="R", markup=dict(doc="SET", page=2, type="rectangle", rect=[.55, .55, .75, .75], color="#ff0000", fill="#ff0000", opacity=1))

    def finish(self, job):
        for _ in range(1000):
            state = self.write("print_status", job=job["job"])
            if state["state"] not in ("preparing", "printing"): return state
            time.sleep(.01)
        self.fail("the print job did not end")

    def print(self, printer="Office laser", **settings):
        """Print with these settings: how the job ended, and the sheets the printer got."""
        before = len(self.printers.jobs)
        state = self.finish(self.write("print_start", review="R", id="SET", printer=printer, settings=settings))
        return state, self.printers.jobs[-1]["sheets"] if len(self.printers.jobs) > before else []

    def look(self, page=None, **settings):
        args = dict(review="R", id="SET", printer="Office laser", settings=settings)
        if page: args["page"] = page
        return self.write("print_preview", **args)

    def test_printing_is_an_operation_for_agents(self):
        for name in printing.OPS:
            self.assertIn(name, qc.OPS); self.assertIn("/api/" + name, qc.openapi()["paths"])
            qc.schema(name)
        self.assertEqual(store.PRINT_READS, printing.READS); self.assertEqual(store.PRINT_WRITES, printing.WRITES)
        self.assertTrue(printing.WRITES <= store.WRITES); self.assertFalse(printing.READS & store.WRITES)
        spec = qc.schema("print_start")
        self.assertEqual(spec["required"], ["review", "id", "printer"])
        self.assertEqual(spec["properties"]["settings"]["properties"]["scaling"]["enum"], ["fit", "actual", "shrink", "custom"])
        self.assertEqual(set(spec["properties"]["settings"]["properties"]), set(printing.DEFAULTS), "every setting is described")
        self.assertTrue(set(printing.OPS) <= wa.NOT_TOOLS, "the built-in assistant does not use the printers")
        self.assertFalse(set(printing.OPS) & {t["name"] for t in qc.WORKSPACE_ASSISTANT.tools})

    def test_lists_the_printers_and_the_papers_of_one(self):
        listed = self.write("printers_list")
        self.assertEqual([p["name"] for p in listed["printers"]], ["Office laser", "Plotter"]); self.assertEqual(listed["default"], "Office laser")
        self.assertEqual((listed["printers"][1]["status"], listed["printers"][1]["ready"]), ("Offline", False))
        plotter = self.write("printers_list", printer="Plotter")
        self.assertEqual([p["name"] for p in plotter["papers"]], ["Letter", "ARCH D"]); self.assertEqual(plotter["paper"], 1)
        self.assertIn("no printer Nowhere", self.refused(404, "printers_list", printer="Nowhere"))

    def test_prints_the_chosen_pages_with_their_markups_in_copies_and_order(self):
        state, sheets = self.print(pages="2-3", copies=2)
        self.assertEqual((state["state"], state["sheets"], state["sent"], state["pages"], state["copies"]), ("done", 4, 4, 2, 2))
        self.assertEqual(state["name"], "Bridge plans.pdf")
        self.assertEqual([s["number"] for s in sheets], ["2", "3", "2", "3"], "copies are collated")
        self.assertGreater(sheets[0]["colours"]["red"], 50, "the markup prints"); self.assertEqual(sheets[1]["colours"]["red"], 0)
        self.assertEqual({s["annots"] for s in sheets}, {0}, "markups are part of the page, so that every printer prints them")
        self.assertEqual([s["number"] for s in self.print(pages=[3, 1], copies=2, collate=False)[1]], ["3", "3", "1", "1"])
        self.assertEqual([s["number"] for s in self.print(reverse=True)[1]], ["3", "2", "1"])
        self.assertEqual(self.printers.jobs[-1]["printer"], "Office laser")

    def test_prints_the_document_the_markups_or_both_and_can_lighten_the_document(self):
        both, plain, marks, dimmed = (self.print(pages="2", **s)[1][0] for s in ({}, dict(content="document"), dict(content="markups"), dict(dim=True)))
        self.assertGreater(both["colours"]["red"], 50); self.assertEqual(plain["colours"]["red"], 0)
        self.assertGreater(marks["colours"]["red"], 50); self.assertGreater(dimmed["colours"]["red"], 50)
        self.assertEqual((both["number"], plain["number"], marks["number"]), ("2", "2", None), "markups only leaves out the page itself")
        self.assertLess(both["colours"]["darkest"], 30); self.assertGreater(marks["colours"]["darkest"], 200)
        self.assertGreater(dimmed["colours"]["darkest"], 120, "the PDF's own black is printed light")
        self.assertEqual(dimmed["colours"]["red"], both["colours"]["red"], "the markups keep their colour")

    def test_lays_each_page_out_on_the_paper(self):
        shown = self.look()
        self.assertEqual((shown["pages"], shown["sheets"], shown["page"], shown["source_page"], shown["printer"]), (3, 3, 1, 1, "Office laser"))
        self.assertEqual(shown["paper"], dict(id=1, name="Letter", w=11, h=8.5, landscape=True), "a wide sheet turns the paper")
        self.assertEqual(shown["area"], [.25, .25, 10.5, 8])
        self.assertAlmostEqual(shown["scale"], 10.5 / 17, 3)
        self.assertTrue(base64.b64decode(shown["image"]).startswith(b"\x89PNG"))
        self.assertAlmostEqual(self.look(scaling="actual")["scale"], 1)
        self.assertAlmostEqual(self.look(scaling="shrink")["scale"], 10.5 / 17, 3)
        self.assertAlmostEqual(self.look(scaling="custom", scale=50)["scale"], .5)
        upright = self.look(orientation="portrait")
        self.assertEqual((upright["paper"]["w"], upright["paper"]["landscape"]), (8.5, False)); self.assertAlmostEqual(upright["scale"], 8 / 17, 3)
        self.assertEqual(self.look(paper="auto")["paper"]["name"], "Tabloid", "the smallest paper the sheet fits on at its own size")
        self.assertEqual(self.look(paper=5)["paper"]["name"], "Legal")
        self.assertFalse(self.look(rotation=90)["paper"]["landscape"], "a turned sheet stands up")
        self.assertEqual(self.look(copies=3)["sheets"], 9)
        self.assertEqual(self.look(page=2, pages="2-3")["source_page"], 3)
        self.assertIn("page of the job, from 1 to 2", self.refused(400, "print_preview", review="R", id="SET", settings={"pages": "2-3"}, page=3))
        self.assertEqual(self.write("print_preview", review="R", id="SET")["printer"], "Office laser", "without a printer, the default one")

    def test_places_the_page_in_the_middle_or_where_asked(self):
        sheet = dict(w=11, h=8.5, area=(.25, .25, 10.5, 8))
        half = dict(printing.DEFAULTS, scaling="custom", scale=50)
        rect, scale = printing.place(1224, 792, sheet, half)
        self.assertEqual(scale, .5); self.assertEqual(rect, (18 + (756 - 612) / 2, 18 + (576 - 396) / 2, 18 + (756 - 612) / 2 + 612, 18 + (576 - 396) / 2 + 396))
        rect, _ = printing.place(1224, 792, sheet, dict(half, center=False, offset_x=2, offset_y=.5))
        self.assertEqual(rect[:2], (18 + 144, 18 + 36))
        middle = self.print(pages="1", scaling="custom", scale=50)[1][0]["at"]
        placed = self.print(pages="1", scaling="custom", scale=50, center=False, offset_x=2, offset_y=.5)[1][0]["at"]
        self.assertAlmostEqual(placed[0] - middle[0], 144 - 72, 0); self.assertAlmostEqual(placed[1] - middle[1], 36 - 90, 0)

    def test_prints_only_the_part_of_the_page_on_screen(self):
        whole = self.print(pages="1")[1][0]["colours"]
        part = self.print(pages="view", page=1, view=[0, 0, .5, .5])[1][0]["colours"]
        self.assertGreater(whole["green"], 0); self.assertGreater(whole["blue"], 0)
        self.assertGreater(part["green"], whole["green"], "the part is printed larger"); self.assertEqual(part["blue"], 0)
        shown = self.look(pages="view", page=1, view=[0, 0, .5, .5])
        self.assertEqual((shown["pages"], shown["source_page"]), (1, 1)); self.assertAlmostEqual(shown["scale"], 756 / 612, 3)
        turned = self.print(pages="view", page=1, view=[0, 0, .5, .5], rotation=90)[1][0]
        self.assertFalse(turned["landscape"]); self.assertGreater(turned["colours"]["green"], 0); self.assertEqual(turned["colours"]["blue"], 0)

    def test_a_turned_and_cropped_sheet_prints_as_it_is_shown(self):
        with fitz.open(stream=plan_pdf(), filetype="pdf") as pdf:
            for page in pdf:
                page.set_cropbox(fitz.Rect(0, 0, 612, 396)); page.set_rotation(90)
            self.write("source_add", review="R", id="TURNED", name="turned.pdf", content=encoded(pdf.tobytes()))
            shown = tally(pdf[0].get_pixmap(dpi=40, alpha=False))
        sheet = self.finish(self.write("print_start", review="R", id="TURNED", printer="Office laser", settings={"pages": "1", "scaling": "actual"}))
        printed = self.printers.jobs[-1]["sheets"][0]
        self.assertEqual(sheet["state"], "done"); self.assertFalse(printed["landscape"], "the turned sheet stands up")
        self.assertGreater(shown["green"], 100); self.assertLess(abs(printed["colours"]["green"] - shown["green"]), shown["green"] * .1)

    def test_a_job_can_be_stopped(self):
        self.printers.hold = threading.Event()
        job = self.write("print_start", review="R", id="SET", printer="Office laser", settings={"copies": 5})
        self.assertEqual(job["sheets"], 15)
        self.assertIn(self.write("print_cancel", job=job["job"])["state"], ("cancelled", "printing"))
        self.printers.hold.set()
        state = self.finish(job)
        self.assertEqual(state["state"], "cancelled"); self.assertLess(state["sent"], 15)
        self.assertEqual(self.write("print_cancel", job=job["job"])["state"], "cancelled", "stopping it again changes nothing")
        done = self.print(pages="1")[0]
        self.assertEqual(self.write("print_cancel", job=done["job"])["state"], "done", "a job that has ended stays as it ended")

    def test_refuses_what_it_cannot_print(self):
        def refused(status, **p): return self.refused(status, "print_start", **dict(dict(review="R", id="SET", printer="Office laser"), **p))
        self.assertIn("no printer Nowhere", refused(404, printer="Nowhere"))
        self.assertIn("settings.copies", refused(400, settings={"copies": 0}))
        self.assertIn("settings.copies", refused(400, settings={"copies": 2.5}))
        self.assertIn("settings.scaling", refused(400, settings={"scaling": "huge"}))
        self.assertIn("settings.rotation", refused(400, settings={"rotation": 45}))
        self.assertIn("settings.dim", refused(400, settings={"dim": "yes"}))
        self.assertIn("not all in this PDF", refused(400, settings={"pages": "2-9"}))
        self.assertIn("settings has no colour", refused(400, settings={"colour": True}))
        self.assertIn("settings.view", refused(400, settings={"pages": "view", "page": 1}))
        self.assertIn("settings.view", refused(400, settings={"pages": "view", "page": 1, "view": [.5, .5, .5, .9]}))
        self.assertIn("settings.page", refused(400, settings={"pages": "current", "page": 4}))
        self.assertIn("Office laser has no paper 99", refused(400, settings={"paper": 99}))
        self.assertIn("settings must be an object", refused(400, settings=[1]))
        self.assertIn("not a PDF", refused(400, id="NOTE"))
        self.assertIn("no print job", self.refused(404, "print_status", job="PJ-nothing"))
        with self.assertRaises(store.Problem): store.execute("print_start", dict(review="R", id="SET", printer="Office laser"), "api", "")
        self.assertEqual(self.printers.jobs, [], "nothing went to a printer")
        self.printers.fail = "The printer is out of paper."
        state, _ = self.print()
        self.assertEqual((state["state"], state["error"]), ("failed", "The printer is out of paper."))

    def test_a_printer_that_saves_a_file_is_listed_but_not_printed_to(self):
        writer = dict(name="PDF writer", default=False, status="Ready", ready=True, location="", comment="", to_file=True)
        self.printers.PAPERS = dict(FakePrinters.PAPERS, **{"PDF writer": [dict(id=1, name="Letter", w=8.5, h=11)]})
        with patch.object(self.printers, "printers", lambda: FakePrinters.printers(self.printers) + [writer]):
            self.assertEqual([p["to_file"] for p in self.write("printers_list")["printers"]], [False, False, True])
            shown = self.write("print_preview", review="R", id="SET", printer="PDF writer")
            self.assertEqual(shown["paper"]["name"], "Letter", "its sheets can still be previewed")
            message = self.refused(409, "print_start", review="R", id="SET", printer="PDF writer")
            self.assertIn("PDF writer saves a file instead of printing on paper", message); self.assertIn("Save as", message)
            self.assertEqual((self.printers.jobs, self.events("pdf.print")), ([], []), "nothing was started or logged")
            # A script that names the file the printer writes, as the Windows check does, is not asked anything.
            state = self.finish(printing.start(dict(review="R", id="SET", printer="PDF writer"), "Reviewer", "api", output="sheets.pdf"))
            self.assertEqual((state["state"], self.printers.jobs[-1]["output"]), ("done", "sheets.pdf"))

    def test_the_log_says_who_printed_what(self):
        state, _ = self.print(pages="1-2", copies=2)
        log = self.events("pdf.print")[-1]
        self.assertEqual(log["actor"], "Reviewer")
        self.assertEqual({k: log["changes"][k] for k in ("doc", "printer", "pages", "copies", "sheets", "job")},
                         dict(doc="SET", printer="Office laser", pages=[1, 2], copies=2, sheets=4, job=state["job"]))

    def test_without_a_print_system_it_still_shows_the_preview(self):
        with patch.object(printing, "_SYSTEM", printing.NoPrinters()):
            self.assertEqual(self.write("printers_list"), dict(printers=[], default=None))
            shown = self.write("print_preview", review="R", id="SET")
            self.assertEqual((shown["printer"], shown["paper"]["name"], shown["paper"]["landscape"]), ("", "Letter", True))
            self.assertIn("no printer", self.refused(404, "print_start", review="R", id="SET", printer="Office laser"))

    def test_in_the_android_app_the_sheets_go_to_androids_print_dialog(self):
        class Dialog:
            name, paper, handed = "Android printing", "A4", []
            def print(self, path, title, paper, landscape):
                with fitz.open(path) as pdf:
                    self.handed.append(dict(path=path, title=title, paper=paper, landscape=landscape, pages=pdf.page_count,
                                            size=(round(pdf[0].rect.width / 72, 2), round(pdf[0].rect.height / 72, 2)),
                                            texts=[p.get_text().split()[1] for p in pdf]))
        dialog = Dialog()
        with patch.object(printing, "host_printer", dialog):
            listed = self.write("printers_list")
            self.assertEqual((listed["default"], [p["name"] for p in listed["printers"]]), ("Android printing", ["Android printing"]))
            self.assertIn("print dialog", listed["printers"][0]["comment"])
            papers = self.write("printers_list", printer="Android printing")
            self.assertEqual(papers["paper"], "A4"); self.assertIn("Tabloid", [p["id"] for p in papers["papers"]])
            shown = self.write("print_preview", review="R", id="SET")
            self.assertEqual((shown["printer"], shown["paper"]["name"]), ("Android printing", "A4"), "the preview keeps working")
            state = self.finish(self.write("print_start", review="R", id="SET", printer="Android printing",
                                           settings=dict(pages="1-2", copies=2, paper="Tabloid")))
            self.assertEqual((state["state"], state["sent"], state["sheets"]), ("done", 4, 4))
            self.assertIn("no printer Office laser", self.refused(404, "print_start", review="R", id="SET", printer="Office laser"))
        [handed] = dialog.handed
        self.assertEqual((handed["title"], handed["paper"], handed["landscape"], handed["pages"]), ("Bridge plans.pdf", "Tabloid", True, 4))
        self.assertEqual(handed["size"], (17.0, 11.0)); self.assertEqual(handed["texts"], ["1", "2", "1", "2"], "copies collated in one PDF")
        self.assertTrue(handed["path"].startswith(str(store.DATA / "print")))
        self.assertEqual(self.printers.jobs, [], "the computer's print system is not used")

    def test_agents_print_over_http_and_mcp(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def http(op, body, actor="Plan checker"):
            request = urllib.request.Request(base + "/api/" + op, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Actor": actor, "X-Client": "REST"})
            with urllib.request.urlopen(request, timeout=30) as reply: return json.load(reply)
        self.assertEqual(http("printers_list", {})["default"], "Office laser")
        job = http("print_start", dict(review="R", id="SET", printer="Office laser", settings={"pages": [1], "copies": 2}))
        self.assertEqual(self.finish(job)["state"], "done"); self.assertEqual(len(self.printers.jobs[-1]["sheets"]), 2)
        self.assertEqual(self.events("pdf.print")[-1]["actor"], "Plan checker")
        call = dict(jsonrpc="2.0", id=2, method="tools/call", params=dict(name="print_preview", arguments=dict(review="R", id="SET", settings={"pages": "2"})))
        with patch("sys.stdin", io.StringIO(json.dumps(call) + "\n")), patch("sys.stdout", io.StringIO()) as out:
            qc.mcp(base, "MCP agent")
        content = json.loads(out.getvalue())["result"]["content"]
        self.assertEqual([c["type"] for c in content], ["text", "image"], "an MCP agent sees the printed sheet as a picture")
        self.assertEqual(content[1]["mimeType"], "image/png"); self.assertTrue(base64.b64decode(content[1]["data"]).startswith(b"\x89PNG"))
        self.assertEqual(json.loads(content[0]["text"])["source_page"], 2)

    def test_says_how_a_windows_printer_is(self):
        self.assertEqual(printing.describe(0), ("Ready", True))
        self.assertEqual(printing.describe(0x80), ("Offline", False))
        self.assertEqual(printing.describe(0, 0x400), ("Offline", False))
        self.assertEqual(printing.describe(0x20000), ("Toner low", True))
        self.assertEqual(printing.describe(0x1 | 0x10), ("Paused, Out of paper", False))

    @unittest.skipUnless(sys.platform == "win32", "the print system of Windows")
    def test_reads_the_printers_of_windows_without_printing(self):
        system = printing.WindowsPrinters()
        found = system.printers()
        for p in found:
            self.assertEqual(set(p), {"name", "default", "status", "ready", "location", "comment", "to_file"})
        self.assertLessEqual(sum(p["default"] for p in found), 1)
        local = "Microsoft Print to PDF"
        if local in {p["name"] for p in found}:
            self.assertTrue(next(p for p in found if p["name"] == local)["to_file"], "it saves a file, and Windows would ask where")
            info = system.papers(local)
            letter = next(p for p in info["papers"] if p["name"] == "Letter")
            self.assertEqual((letter["w"], letter["h"]), (8.5, 11))
            sheet = system.sheet(local, letter["id"], True)
            self.assertEqual((round(sheet["w"], 2), round(sheet["h"], 2)), (11, 8.5))
            self.assertTrue(0 <= sheet["area"][0] < 1 and sheet["area"][2] <= 11)


if __name__ == "__main__":
    unittest.main()
