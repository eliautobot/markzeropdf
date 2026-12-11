"""Markup, stamp and marked-up PDF regression tests in disposable workspaces."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request
import zlib

import pymupdf as fitz
import live_activity as live
import markup_draw
import markup_measure
import markup_pdf
import markups
import qc
import recovery
import review_evidence
import store
import workspace_agent as wa


def png(width=240, height=120, opaque=False):
    """An RGBA PNG: a red frame and diagonal on a transparent (or white) background."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            mark = x < 8 or x >= width - 8 or y < 8 or y >= height - 8 or abs(x * height // width - y) < 5
            raw.extend((200, 20, 20, 255) if mark else (255, 255, 255, 255) if opaque else (0, 0, 0, 0))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def sheet_pdf(pages=2):
    with fitz.open() as pdf:
        for number in range(1, pages + 1):
            page = pdf.new_page(width=1224, height=792)
            page.insert_text((80, 100), "TYPE F CURB AND GUTTER", fontsize=22)
            page.insert_text((80, 140), f"Sidewalk curb ramp per Index 522-002 sheet {number}", fontsize=14)
        return pdf.tobytes()


class Workspace(unittest.TestCase):
    """A throwaway workspace with one review, a two-sheet PDF and a note."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(store, "DATA", self.root / "data"); data.start(); self.addCleanup(data.stop)
        store.initialize()
        self.write("project_create", id="P", name="Bridge")
        self.write("review_create", id="R", project="P", name="60 percent")
        self.write("source_add", review="R", id="PLANS", name="plans.pdf", content=base64.b64encode(sheet_pdf()).decode())
        self.write("source_add", review="R", id="NOTE", name="note.md", content=base64.b64encode(b"A note").decode())

    def write(self, op, **args): return store.execute(op, args, "dashboard", "Reviewer")
    def mark(self, render=False, **fields): return self.write("markup_create", review="R", markup=dict(doc="PLANS", page=1, **fields), render=render)
    def refused(self, status, op, **args):
        with self.assertRaises(store.Problem) as caught: self.write(op, **args)
        self.assertEqual(caught.exception.status, status, str(caught.exception))
        return str(caught.exception)
    def bad(self, status=400, **fields): return self.refused(status, "markup_create", review="R", markup=dict(doc="PLANS", page=1, **fields))
    def stamp(self, name="seal.png", **kw): return self.write("stamp_add", name=name, content=base64.b64encode(png(**kw)).decode())
    def picture(self, name="shot.png", **kw): return self.write("image_add", name=name, content=base64.b64encode(png(**kw)).decode())
    def scale(self, scale, page=1, **more): return self.write("scale_set", review="R", doc="PLANS", page=page, scale=scale, **more)
    def change(self, markup, **changes):
        """Edit a markup with the version this test last saw, and remember the new one."""
        saved = self.write("markup_update", review="R", id=markup["id"], version=markup["version"], changes=changes, render=True)
        markup["version"] = saved["version"]
        return saved
    def events(self, action=None):
        rows = self.write("events_list", review="R", limit=1000)
        return [e for e in rows if action is None or e["action"] == action]


class MarkupCase(Workspace):
    EVERY = [
        dict(type="highlight", rect=[.05, .09, .40, .125]),
        dict(type="text", rect=[.05, .62, .30, .72], text="Verify curb ramp slope"),
        dict(type="callout", rect=[.55, .62, .80, .70], tip=[.40, .56], text="Match existing sidewalk"),
        dict(type="arrow", points=[[.05, .38], [.25, .46]]),
        dict(type="line", points=[[.05, .50], [.25, .50]], dashed=True),
        dict(type="rectangle", rect=[.05, .18, .20, .30]),
        dict(type="ellipse", rect=[.24, .18, .40, .30], fill="#cfe2ff", opacity=.6),
        dict(type="cloud", rect=[.45, .18, .66, .32]),
        dict(type="polyline", points=[[.30, .38], [.36, .48], [.42, .38]]),
        dict(type="polygon", points=[[.52, .48], [.58, .36], [.64, .48]], fill="green"),
        dict(type="pen", points=[[.30 + i * .01, .56 + (.03 if i % 2 else -.03)] for i in range(14)]),
        dict(type="stamp", rect=[.05, .78, .30, .93], text="APPROVED AS NOTED", subtext="E. Garcia"),
        dict(type="dimension", points=[[.70, .38], [.92, .38]]),
        dict(type="polylength", points=[[.70, .44], [.80, .48], [.92, .44]]),
        dict(type="area", points=[[.84, .52], [.96, .52], [.96, .60], [.84, .60]], text="Sidewalk"),
        dict(type="angle", points=[[.96, .66], [.84, .66], [.93, .74]]),
        dict(type="radius", points=[[.70, .90], [.80, .85], [.90, .90]]),
        dict(type="count", points=[[.40, .85], [.45, .85], [.50, .90]], text="Inlets"),
    ]
    MEASURES = slice(12, 18)        # where the measurements sit in EVERY

    def test_every_type_saves_lists_edits_and_deletes(self):
        self.assertEqual({m["type"] for m in self.EVERY} | {"image"}, set(markups.TYPES))
        made = [self.mark(**fields) for fields in self.EVERY] + [self.mark(type="image", image=self.picture()["id"], at=[.9, .12])]
        self.assertEqual([m["version"] for m in made], [1] * len(made))
        self.assertTrue(all(m["author"] == "Reviewer" and len(m["box"]) == 4 for m in made))
        listed = self.write("markups_list", review="R", doc="PLANS", page=1)
        self.assertEqual([m["id"] for m in listed], [m["id"] for m in made])
        self.assertNotIn("shapes", listed[0])
        pen = next(m for m in listed if m["type"] == "pen")
        self.assertNotIn("paths", pen); self.assertEqual(pen["paths_count"], 14)
        self.assertEqual(len(self.write("markup_get", review="R", id=pen["id"])["paths"][0]), 14)
        drawn = self.write("markups_list", review="R", doc="PLANS", page=1, render=True)
        for row in drawn:
            self.assertTrue(row["shapes"], row["type"])
            self.assertTrue(all(shape["k"] in ("path", "text", "image") for shape in row["shapes"]))
        self.assertEqual(self.write("markups_list", review="R", doc="PLANS", page=2), [])
        self.assertEqual(self.write("markups_list", review="R", doc="NOTE"), [])
        self.assertEqual(len(self.write("markups_list", review="R", page=1)), len(made), "a page number alone looks in every source")
        for page in (0, -1, 2 ** 70, 1.0, "1", True, None):
            self.assertIn("page number", self.refused(400, "markups_list", review="R", doc="PLANS", page=page))
        for row in made:
            changed = self.write("markup_update", review="R", id=row["id"], version=1, changes=dict(color="blue", opacity=.5))
            self.assertEqual((changed["version"], changed["color"], changed["opacity"]), (2, "#1d4ed8", .5))
            same = self.write("markup_update", review="R", id=row["id"], version=2, changes=dict(color="#1d4ed8"))
            self.assertEqual(same["version"], 2, "an unchanged update writes nothing")
            gone = self.write("markup_delete", review="R", id=row["id"], version=2)
            self.assertTrue(gone["deleted"])
            self.refused(404, "markup_get", review="R", id=row["id"])
        actions = [e["action"] for e in self.write("events_list", review="R", limit=1000)]
        self.assertEqual([actions.count(a) for a in markups.EVENTS], [len(made)] * 3)

    def test_invalid_markups_are_refused_with_a_reason(self):
        self.assertIn("Unknown markup type", self.bad(type="scribble", rect=[.1, .1, .2, .2]))
        self.assertIn("0 to 1", self.bad(type="rectangle", rect=[.1, .1, 1.2, .2]))
        self.bad(type="rectangle", rect=[.1, .1, float("nan"), .2])
        self.bad(type="rectangle", rect=[.1, .1, .2])
        self.assertIn("too small", self.bad(type="rectangle", rect=[.1, .1, .1004, .1004]))
        self.assertIn("needs rect", self.bad(type="rectangle"))
        self.assertIn("do not use: points", self.bad(type="rectangle", rect=[.1, .1, .2, .2], points=[[.1, .1], [.2, .2]]))
        self.assertIn("do not use: at", self.bad(type="rectangle", rect=[.1, .1, .2, .2], at=[.1, .1]))
        self.assertIn("same point", self.bad(type="line", points=[[.1, .1], [.1, .1]]))
        self.bad(type="arrow", points=[[.1, .1], [.2, .2], [.3, .3]])
        self.bad(type="polygon", points=[[.1, .1], [.2, .2]])
        self.assertIn("tip", self.bad(type="callout", rect=[.1, .1, .3, .2], text="Note"))
        self.assertIn("Enter the text", self.bad(type="text", rect=[.1, .1, .3, .2], text="   "))
        self.assertIn("needs rect, quads or find", self.bad(type="highlight"))
        self.bad(type="highlight", quads=[[.1, .1, .2, .1]])
        self.assertIn("6000 points", self.bad(type="pen", points=[[i / 7000, .5] for i in range(6500)]))
        self.assertIn("at most", self.bad(type="pen", paths=[[[i / 4000, .5] for i in range(3500)], [[i / 4000, .6] for i in range(3500)]]))
        self.assertIn("Unknown or read-only", self.bad(type="rectangle", rect=[.1, .1, .2, .2], author="Someone else"))
        self.assertIn("#rrggbb", self.bad(type="rectangle", rect=[.1, .1, .2, .2], color="reddish"))
        self.bad(type="rectangle", rect=[.1, .1, .2, .2], opacity=0)
        self.bad(type="rectangle", rect=[.1, .1, .2, .2], width=99)
        self.bad(type="rectangle", rect=[.1, .1, .2, .2], dashed="yes")
        self.bad(type="stamp", rect=[.1, .1, .3, .2])
        self.assertIn("120 characters", self.bad(type="stamp", rect=[.1, .1, .3, .2], text="X" * 121))
        self.refused(400, "markup_create", review="R", markup=dict(doc="PLANS", page=3, type="rectangle", rect=[.1, .1, .2, .2]))
        self.assertIn("PDF", self.refused(400, "markup_create", review="R", markup=dict(doc="NOTE", page=1, type="rectangle", rect=[.1, .1, .2, .2])))
        self.refused(404, "markup_create", review="R", markup=dict(doc="MISSING", page=1, type="rectangle", rect=[.1, .1, .2, .2]))
        self.refused(404, "markup_create", review="NOPE", markup=dict(doc="PLANS", page=1, type="rectangle", rect=[.1, .1, .2, .2]))
        saved = self.mark(id="MK-ONE", type="rectangle", rect=[.1, .1, .2, .2])
        self.assertEqual(saved["id"], "MK-ONE")
        self.bad(409, id="MK-ONE", type="rectangle", rect=[.1, .1, .2, .2])
        self.refused(409, "markup_update", review="R", id="MK-ONE", version=7, changes=dict(color="blue"))
        self.refused(409, "markup_delete", review="R", id="MK-ONE", version=0)
        self.refused(400, "markup_update", review="R", id="MK-ONE", version=1, changes={})
        self.refused(400, "markup_update", review="R", id="MK-ONE", version=1, changes=dict(type="ellipse"))
        self.refused(400, "markup_update", review="R", id="MK-ONE", version=1, changes=dict(page=2))
        self.refused(400, "markup_update", review="R", id="MK-ONE", version=1, changes=dict(text="Words"))
        self.refused(404, "markup_update", review="R", id="MK-NONE", version=1, changes=dict(color="blue"))
        self.assertEqual(self.write("markup_get", review="R", id="MK-ONE")["version"], 1, "refused edits change nothing")
        self.assertEqual(len(self.write("markups_list", review="R")), 1)

    def test_text_boxes_always_fit_their_words(self):
        words = "Verify the curb ramp running slope does not exceed 8.33% and the cross slope does not exceed 2%. " * 3
        box = self.mark(type="text", rect=[.1, .2, .3, .21], text=words, render=True)
        left, top, right, bottom = box["rect"]
        self.assertEqual((left, top, right), (.1, .2, .3))
        lines = [s for s in box["shapes"] if s["k"] == "text"]
        self.assertGreater(len(lines), 4)
        self.assertAlmostEqual((bottom - top) * 792, len(lines) * 12 * markup_draw.LEADING + 2 * markup_draw.PAD, delta=.6)
        face = markup_draw.face(markup_draw.SANS)
        for line in lines:
            self.assertLessEqual(line["x"] + face.width(line["t"], 12), right * 1224 - markup_draw.PAD + .01)
            self.assertLess(line["y"], bottom * 792)
        taller = self.write("markup_update", review="R", id=box["id"], version=1, changes=dict(size=18))
        self.assertGreater(taller["rect"][3], bottom)
        shorter = self.write("markup_update", review="R", id=box["id"], version=2, changes=dict(text="Short"))
        self.assertAlmostEqual((shorter["rect"][3] - shorter["rect"][1]) * 792, 18 * markup_draw.LEADING + 2 * markup_draw.PAD, delta=.6)
        # Placed by a point, the box takes the width of its words and stays on the sheet.
        placed = self.mark(type="text", at=[.5, .5], text="Short note")
        self.assertAlmostEqual((placed["rect"][2] - placed["rect"][0]) * 1224, face.width("Short note", 12) + 2 * markup_draw.PAD + 1, delta=.5)
        low = self.mark(type="text", at=[.9, .995], text=words)
        self.assertLessEqual(low["rect"][3], 1.0); self.assertLessEqual(low["rect"][2], 1.0); self.assertLess(low["rect"][1], .9)
        # A line break the reviewer typed starts a new line, and a blank line keeps its height. Tabs become spaces.
        broken = self.mark(type="text", at=[.2, .2], text="Line one\r\n\nLine three\ttabbed", render=True)
        self.assertEqual(broken["text"], "Line one\r\n\nLine three\ttabbed", "the stored wording is never altered")
        self.assertEqual([s["t"] for s in broken["shapes"] if s["k"] == "text" and s["t"]], ["Line one", "Line three    tabbed"])
        self.assertAlmostEqual((broken["rect"][3] - broken["rect"][1]) * 792, 3 * 12 * markup_draw.LEADING + 2 * markup_draw.PAD, delta=.6)
        self.assertAlmostEqual((broken["rect"][2] - broken["rect"][0]) * 1224, face.width("Line three    tabbed", 12) + 2 * markup_draw.PAD + 1, delta=.5)
        self.assertEqual(markup_draw.wrap("one\ntwo ☃", 12, 300), ["one", "two ?"], "only a character the font lacks is replaced")
        self.assertIn("too long", self.bad(type="text", rect=[.1, .1, .12, .2], text=words * 13, size=48))
        self.assertIn("4,000 characters", self.bad(type="text", rect=[.1, .1, .5, .2], text="x" * 4001))
        self.assertIn("words", self.bad(type="text", rect=[.1, .1, .5, .2], text=["Check", "this"]))
        self.assertEqual(len(self.mark(type="text", rect=[.02, .02, .98, .2], size=6, text="x" * 4000)["text"]), 4000)
        # A long unbroken word is split instead of spilling out of the box.
        narrow = self.mark(type="text", rect=[.1, .5, .16, .5], text="STA1234567890+0000000000000000000", render=True)
        self.assertGreater(len([s for s in narrow["shapes"] if s["k"] == "text"]), 1)

    def test_unsupported_characters_show_the_same_on_screen_and_in_the_pdf(self):
        box = self.mark(type="text", at=[.1, .1], text="Δ = 12°30' ≤ Río ✓ \U0001F600", render=True)
        shown = "".join(s["t"] for s in box["shapes"] if s["k"] == "text")
        self.assertEqual(shown, "Δ = 12°30' ≤ Río ? ?")
        self.assertEqual(box["text"], "Δ = 12°30' ≤ Río ✓ \U0001F600", "the stored wording is never altered")
        _, data, _ = markups.export_pdf("R", "PLANS", flatten=True)
        with fitz.open(stream=data, filetype="pdf") as pdf:
            self.assertIn("Δ = 12°30' ≤ Río ? ?", pdf[0].get_text())

    def test_find_marks_words_printed_on_the_sheet(self):
        with fitz.open(stream=store.blob_path(self.write("source_get", review="R", id="PLANS")["sha256"]).read_bytes(), filetype="pdf") as pdf:
            printed = pdf[0].search_for("CURB AND GUTTER")[0]
        hit = self.mark(type="highlight", find="curb and gutter")
        self.assertEqual(hit["text"], "curb and gutter"); self.assertEqual(len(hit["quads"]), 1)
        for value, expected in zip(hit["box"], (printed.x0 / 1224, printed.y0 / 792, printed.x1 / 1224, printed.y1 / 792)):
            self.assertAlmostEqual(value, expected, places=3)
        both = self.mark(type="highlight", find="curb")
        self.assertEqual(len(both["quads"]), 2, "every match on the page is covered")
        one = self.mark(type="highlight", find="curb", occurrence=2)
        self.assertEqual(one["quads"], [both["quads"][1]], "occurrence narrows a highlight to one match")
        self.assertIn("occurrence", self.bad(type="highlight", find="curb", occurrence=5))
        self.assertIn("Supply find", self.bad(type="highlight", rect=[.1, .1, .2, .2], occurrence=1))
        second = self.mark(type="cloud", find="curb", occurrence=2)
        self.assertLess(second["rect"][1], both["quads"][1][1]); self.assertGreater(second["rect"][3], both["quads"][1][5])
        self.assertIn("occurrence", self.bad(type="rectangle", find="curb", occurrence=3))
        self.assertIn("not found", self.bad(404, type="highlight", find="no such words"))
        self.assertIn("find places", self.bad(type="arrow", find="curb", points=[[.1, .1], [.2, .2]]))
        found = review_evidence.find_text("R", "PLANS", "Index 522-002")
        self.assertEqual([m["page"] for m in found["matches"]], [1, 2])
        self.assertEqual(review_evidence.find_text("R", "PLANS", "Index 522-002", page=2)["matches"][0]["page"], 2)
        self.assertIn("note", review_evidence.find_text("R", "PLANS", "absent phrase"))
        with self.assertRaises(store.Problem): review_evidence.find_text("R", "NOTE", "A")
        with self.assertRaises(store.Problem): review_evidence.find_text("R", "PLANS", "curb", page=9)

    def test_found_words_line_up_on_rotated_and_cropped_sheets(self):
        for turn in (0, 90, 180, 270):
            with fitz.open() as pdf:
                page = pdf.new_page(width=800, height=600)
                page.insert_text((300, 200), "MARKER", fontsize=30)
                page.set_cropbox(fitz.Rect(40, 60, 780, 560))
                page.set_rotation(turn)
                name = f"TURN{turn}"
                self.write("source_add", review="R", id=name, name=name + ".pdf", content=base64.b64encode(pdf.tobytes()).decode())
            hit = self.write("markup_create", review="R", markup=dict(doc=name, page=1, type="highlight", find="MARKER", color="#00ff00", opacity=1))
            page = review_evidence.page_read("R", name, 1)
            plain = review_evidence.page_read("R", name, 1, markups=False)
            def ink(result):
                picture = fitz.Pixmap(base64.b64decode(result["image"].split(",", 1)[1]))
                x0, y0, x1, y1 = hit["box"]
                return picture, [picture.pixel(int((x0 + (x1 - x0) * fx) * picture.width), int((y0 + (y1 - y0) * fy) * picture.height))
                                 for fx in (.1, .3, .5, .7, .9) for fy in (.2, .5, .8)]
            _, before = ink(plain)
            _, after = ink(page)
            self.assertTrue(any(sum(p[:3]) < 300 for p in before), f"the box sits on the printed word at rotation {turn}")
            self.assertTrue(all(p[1] > 150 and p[0] < 120 and p[2] < 120 or sum(p[:3]) < 200 for p in after), f"the highlight covers that box at rotation {turn}: {after}")

    def test_stamp_library_and_placing_stamps(self):
        library = self.write("stamps_list")
        self.assertEqual(library["images"], [])
        self.assertIn("approved", [s["id"] for s in library["text"]])
        added = self.stamp("Company Seal.PNG")
        self.assertEqual((added["name"], added["width"], added["height"]), ("Company Seal", 240, 120))
        self.assertTrue(added["id"].startswith("IMG-")); self.assertEqual(added["url"], "/stamp/" + added["id"])
        self.assertTrue(self.stamp("again.png")["existing"], "the same picture is stored once")
        self.assertEqual(len(self.write("stamps_list")["images"]), 1)
        data, mime = markups.stamp_file(added["id"])
        self.assertEqual((data, mime), (png(), "image/png"))
        for content, reason in ((b"GIF89a....", "PNG or JPEG"), (b"\x89PNG\r\n\x1a\nbroken", "could not be read"), (b"", "up to 10 MB")):
            self.assertIn(reason, self.refused(400, "stamp_add", name="x.png", content=base64.b64encode(content).decode()))
        self.refused(400, "stamp_add", name="x.png", content="not base64!")
        placed = self.mark(type="stamp", at=[.5, .5], stamp=added["id"], render=True)
        wide, tall = (placed["rect"][2] - placed["rect"][0]) * 1224, (placed["rect"][3] - placed["rect"][1]) * 792
        self.assertAlmostEqual(wide / tall, 2.0, places=2)
        self.assertEqual(placed["shapes"][0]["stamp"], added["id"])
        self.assertAlmostEqual((placed["rect"][0] + placed["rect"][2]) / 2, .5, places=3)
        preset = self.mark(type="stamp", at=[.2, .2], stamp="revise-resubmit")
        self.assertEqual((preset["text"], preset["color"]), ("REVISE AND RESUBMIT", "#e02424")); self.assertNotIn("stamp", preset)
        recolored = self.mark(type="stamp", at=[.2, .4], stamp="approved", color="purple", subtext="EG 12/09/2026")
        self.assertEqual((recolored["color"], recolored["subtext"]), ("#7e22ce", "EG 12/09/2026"))
        corner = self.mark(type="stamp", at=[.999, .999], text="VOID")
        self.assertLessEqual(corner["rect"][2], 1.0); self.assertLessEqual(corner["rect"][3], 1.0)
        self.assertIn("not found", self.bad(404, type="stamp", at=[.5, .5], stamp="IMG-000000000000"))
        # New wording turns a picture stamp into a text stamp, and a library id turns it back.
        worded = self.write("markup_update", review="R", id=placed["id"], version=1, changes=dict(text="SUPERSEDED"))
        self.assertNotIn("stamp", worded); self.assertEqual(worded["text"], "SUPERSEDED")
        again = self.write("markup_update", review="R", id=placed["id"], version=2, changes=dict(stamp=added["id"]))
        self.assertEqual((again["stamp"], again["text"]), (added["id"], ""))
        # Removing a picture from the library leaves the sheets that carry it alone.
        self.assertTrue(self.write("stamp_delete", id=added["id"])["deleted"])
        self.assertEqual(self.write("stamps_list")["images"], [])
        self.refused(404, "stamp_delete", id=added["id"])
        self.assertTrue(self.write("markup_get", review="R", id=placed["id"], render=True)["shapes"])
        self.assertEqual(markups.stamp_file(added["id"])[0], png())
        self.bad(404, type="stamp", at=[.5, .5], stamp=added["id"])
        moved = self.write("markup_update", review="R", id=placed["id"], version=3, changes=dict(rect=[.1, .1, .3, .2]))
        self.assertEqual(moved["stamp"], added["id"], "a placed stamp can still be moved")
        self.assertFalse(self.stamp().get("existing"), "adding the picture again restores it")
        self.assertEqual(len(self.write("stamps_list")["images"]), 1)

    def test_markups_land_where_drawn_on_every_page_layout(self):
        red = dict(id="t", type="rectangle", rect=[.20, .10, .35, .30], color="#ff0000", fill="#ff0000", width=0, opacity=1, size=12, dashed=False)
        blue = dict(id="a", type="arrow", points=[[.5, .5], [.9, .8]], color="#0000ff", fill="", width=3, opacity=1, size=12, dashed=False)
        info = dict(author="T", created="D:20260101000000Z", modified="D:20260101000000Z")
        for turn in (0, 90, 180, 270):
            for media in ((0, 0, 1224, 792), (-50, 30, 1174, 822), (0, 0, 612, 792)):
                for crop in (None, (media[0] + 90, media[1] + 40, media[2] - 20, media[3] - 110)):
                    for unit in (1, 2):
                        with self.subTest(turn=turn, media=media, crop=crop, unit=unit):
                            with fitz.open() as blank:
                                made = blank.new_page(width=media[2] - media[0], height=media[3] - media[1])
                                blank.xref_set_key(made.xref, "MediaBox", "[%g %g %g %g]" % media)
                                if crop: blank.xref_set_key(made.xref, "CropBox", "[%g %g %g %g]" % crop)
                                if unit != 1: blank.xref_set_key(made.xref, "UserUnit", str(unit))
                                if turn: blank.xref_set_key(made.xref, "Rotate", str(turn))
                                raw = blank.tobytes()
                            with fitz.open(stream=raw, filetype="pdf") as pdf:
                                width, height = pdf[0].rect.width, pdf[0].rect.height
                                entries = [dict(markup=m, items=markup_draw.build(m, width, height), info=info) for m in (red, blue)]
                                self.assertEqual(markup_pdf.mark(pdf, {1: entries}, lambda digest: b""), 2)
                                page = pdf[0]
                                if not turn:
                                    for own, library in zip(markup_pdf.display_matrix(page), ~page.transformation_matrix):
                                        self.assertAlmostEqual(own, library, places=6)
                                picture = page.get_pixmap(matrix=fitz.Matrix(2, 2), annots=True)
                                at = lambda x, y: picture.pixel(int(x * picture.width), int(y * picture.height))[:3]
                                self.assertEqual(at(.275, .20), (255, 0, 0))
                                self.assertEqual({at(.204, .106), at(.346, .294)}, {(255, 0, 0)})
                                self.assertEqual({at(.194, .20), at(.356, .20), at(.275, .092), at(.275, .308)}, {(255, 255, 255)})
                                self.assertEqual(at(.9 - .012, .8 - .009), (0, 0, 255))
                                saved = pdf.tobytes(garbage=3, deflate=True)
                            with fitz.open(stream=saved, filetype="pdf") as again:
                                self.assertEqual(again[0].get_pixmap(matrix=fitz.Matrix(2, 2), annots=True).samples, picture.samples)

    def test_export_writes_standard_annotations_and_leaves_the_source_alone(self):
        source = self.write("source_get", review="R", id="PLANS")
        original = store.blob_path(source["sha256"]).read_bytes()
        image = self.stamp()
        self.write("comment_create", review="R", comment=dict(id="PL-001", text="Check the ramp slope", doc="PLANS", page=1, x=.5, y=.5, reviewer="City reviewer"))
        self.write("comment_create", review="R", comment=dict(id="PL-002", text="No pin here", doc="PLANS", page=1))
        made = [self.mark(**fields) for fields in self.EVERY] + [self.mark(type="stamp", at=[.8, .2], stamp=image["id"])]
        for linked in (made[2], made[5]):
            self.write("markup_update", review="R", id=linked["id"], version=1, changes=dict(comment="PL-001"))
        self.write("markup_create", review="R", markup=dict(doc="PLANS", page=2, type="ellipse", rect=[.1, .1, .3, .3]))
        self.write("markup_create", review="R", markup=dict(doc="PLANS", page=2, type="highlight", find="CURB AND GUTTER"))
        name, data, counts = markups.export_pdf("R", "PLANS")
        self.assertEqual((name, counts), ("plans - markup.pdf", dict(markups=21, pins=0)))
        kinds = ["Highlight", "FreeText", "FreeText", "Line", "Line", "Square", "Circle", "Square", "PolyLine", "Polygon", "Ink", "Stamp",
                 "Line", "PolyLine", "Polygon", "PolyLine", "PolyLine", "Stamp", "Stamp"]
        with fitz.open(stream=data, filetype="pdf") as pdf:
            self.assertEqual(pdf.page_count, 2)
            first = pdf[0]                      # annotations stay readable only while their page is held
            notes = list(first.annots())
            self.assertEqual([a.type[1] for a in notes], kinds)
            self.assertEqual({a.info["title"] for a in notes}, {"Reviewer"})
            self.assertEqual([a.info["id"] for a in notes], [m["id"] for m in made])
            self.assertEqual(notes[1].info["content"], "Verify curb ramp slope")
            self.assertEqual(notes[2].info["content"], "Match existing sidewalk", "a linked callout keeps its own words: a PDF editor redraws the box from them")
            self.assertEqual(notes[5].info["content"], "PL-001: Check the ramp slope", "a linked shape carries its comment as its note")
            self.assertEqual((notes[11].info["content"], notes[11].info["subject"]), ("", "APPROVED AS NOTED"), "a stamp is listed by its wording and repeats no note")
            self.assertEqual((notes[18].info["content"], notes[18].info["subject"]), ("", "seal"), "an image stamp is listed by its library name")
            measured = made[self.MEASURES]
            self.assertEqual([a.info["content"] for a in notes[self.MEASURES]],
                             [(m["text"] + ": " if m["text"] else "") + m["measure"]["text"] for m in measured], "a measurement's note is what it reads")
            self.assertEqual([a.info["subject"] for a in notes[self.MEASURES]], ["Length Measurement", "Polylength Measurement", "Area Measurement",
                                                                               "Angle Measurement", "Radius Measurement", "Count Measurement"])
            self.assertEqual({a.info["content"] for i, a in enumerate(notes) if i not in (1, 2, 5, *range(12, 18))}, {""}, "nothing else has a note")
            self.assertTrue(all(a.info["modDate"].startswith("D:20") for a in notes))
            second = pdf[1]
            self.assertEqual([(a.type[1], a.info["subject"], a.info["content"]) for a in second.annots()],
                             [("Circle", "Ellipse", ""), ("Highlight", "Highlight", "")], "highlighted words are not repeated as a note")
            for note, markup in zip(notes, made):
                left, top, right, bottom = markup["box"]
                self.assertLess(note.rect.x0, left * 1224 + 1); self.assertGreater(note.rect.x1, right * 1224 - 1)
                self.assertLess(note.rect.y0, top * 792 + 1); self.assertGreater(note.rect.y1, bottom * 792 - 1)
            exported = first.get_pixmap(annots=True)
        # The file agents read shows exactly what the export holds.
        seen = fitz.Pixmap(base64.b64decode(review_evidence.page_read("R", "PLANS", 1)["image"].split(",", 1)[1]))
        for fx, fy in ((.125, .18), (.05, .24), (.32, .24), (.15, .42)):      # rectangle edges, ellipse fill, arrow shaft
            a, b = exported.pixel(int(fx * exported.width), int(fy * exported.height)), seen.pixel(int(fx * seen.width), int(fy * seen.height))
            self.assertTrue(all(abs(x - y) < 60 for x, y in zip(a, b)), (fx, fy, a, b))
            self.assertLess(sum(b[:3]), 750, "a markup is drawn there, so the spot is not blank paper")
        _, pinned, counts = markups.export_pdf("R", "PLANS", pins=True)
        self.assertEqual(counts, dict(markups=21, pins=1))
        with fitz.open(stream=pinned, filetype="pdf") as pdf:
            sheet = pdf[0]
            pin = list(sheet.annots())[-1]
            self.assertEqual((pin.type[1], pin.info["title"], pin.info["subject"]), ("Text", "City reviewer", "Comment PL-001"))
            self.assertEqual(pin.info["content"], "PL-001 · Not addressed\nCheck the ramp slope")
            self.assertLess(abs(pin.rect.x0 - 612), 3); self.assertLess(abs(pin.rect.y1 - 396), 3)
        name, flat, _ = markups.export_pdf("R", "PLANS", flatten=True, pins=True)
        self.assertEqual(name, "plans - flattened markup.pdf")
        with fitz.open(stream=flat, filetype="pdf") as pdf:
            self.assertEqual(list(pdf[0].annots()), [])
            text = pdf[0].get_text()
            for words in ("APPROVED AS NOTED", "Match existing sidewalk", "TYPE F CURB AND GUTTER", "001"): self.assertIn(words, text)
        self.assertEqual(store.blob_path(source["sha256"]).read_bytes(), original, "the stored sheet is never modified")
        self.assertEqual(hashlib.sha256(original).hexdigest(), source["sha256"])
        with self.assertRaises(store.Problem): markups.export_pdf("R", "NOTE")
        with self.assertRaises(store.Problem): markups.export_pdf("R", "MISSING")
        self.assertEqual(markups.export_pdf("R", "PLANS")[1][:5], b"%PDF-")

    def test_export_keeps_annotations_already_in_the_sheet(self):
        for shared in (False, True):
            with fitz.open() as pdf:
                page = pdf.new_page(width=600, height=400)
                page.add_text_annot((50, 50), "Original reviewer note")
                if shared:
                    # Some writers keep the annotation list in its own object.
                    holder = pdf.get_new_xref()
                    pdf.update_object(holder, pdf.xref_get_key(page.xref, "Annots")[1])
                    pdf.xref_set_key(page.xref, "Annots", f"{holder} 0 R")
                name = "OLD" + str(int(shared))
                self.write("source_add", review="R", id=name, name=name + ".pdf", content=base64.b64encode(pdf.tobytes()).decode())
            self.write("markup_create", review="R", markup=dict(doc=name, page=1, type="cloud", rect=[.3, .3, .6, .6]))
            self.write("markup_create", review="R", markup=dict(doc=name, page=1, type="arrow", points=[[.1, .8], [.3, .9]]))
            with fitz.open(stream=markups.export_pdf("R", name)[1], filetype="pdf") as pdf:
                self.assertEqual([(a.type[1], a.info["content"]) for a in pdf[0].annots()],
                                 [("Text", "Original reviewer note"), ("Square", ""), ("Line", "")])

    def test_the_assistant_is_told_which_markups_are_selected(self):
        box = self.mark(type="rectangle", rect=[.1, .1, .2, .2])
        length = self.mark(type="dimension", points=[[.2, .5], [.6, .5]], text="Sidewalk")
        stroke = self.mark(type="pen", points=[[.1 + i * .01, .7 + (i % 2) * .01] for i in range(40)])
        lines = [self.mark(type="line", points=[[.1, .8], [.2, .9]])["id"] for _ in range(3)]
        with store.connection() as db:
            self.assertIsNone(wa.selected_markup(db, dict(review="R")))
            self.assertIsNone(wa.selected_markup(db, dict(review="R", markup="MK-NONE")))
            self.assertIsNone(wa.selected_markup(db, dict(review="OTHER", markup=box["id"])), "a markup is only offered in its own review")
            alone = wa.selected_markup(db, dict(review="R", markup=box["id"]))
            self.assertEqual((alone["id"], alone["version"], alone["type"], alone["rect"]), (box["id"], box["version"], "rectangle", [.1, .1, .2, .2]))
            self.assertNotIn("shapes", alone, "the model reads what the markup is, not how it is drawn")
            several = wa.selected_markups(db, dict(review="R", markups=[length["id"], "MK-NONE", 7, "", stroke["id"], box["id"]]))
            self.assertEqual([m["id"] for m in several], [length["id"], stroke["id"], box["id"]], "in the order chosen, without what is not there")
            self.assertEqual(several[0]["measure"]["text"], length["measure"]["text"], "a chosen measurement says what it reads")
            self.assertEqual((several[0]["text"], several[0]["version"]), ("Sidewalk", length["version"]))
            self.assertEqual(several[1]["paths_count"], 40); self.assertNotIn("paths", several[1], "a long outline is counted, not listed")
            self.assertEqual(wa.selected_markups(db, dict(review="R", markups=box["id"])), [], "the selection is a list of IDs")
            self.assertEqual(wa.selected_markups(db, dict(review="R")), [])
            self.assertEqual(wa.selected_markups(db, dict(review="OTHER", markups=[box["id"]])), [])
            self.assertEqual(len(wa.selected_markups(db, dict(review="R", markups=lines * 40))), 100, "a very long selection is cut off")

    def test_agents_see_markups_on_the_sheets_they_read(self):
        box = self.mark(type="rectangle", rect=[.4, .4, .6, .6], color="#ff0000", fill="#ff0000")
        note = self.mark(type="callout", rect=[.65, .2, .9, .25], tip=[.6, .4], text="Verify this dimension")
        page = review_evidence.page_read("R", "PLANS", 1)
        self.assertEqual([(m["id"], m["type"]) for m in page["markups"]], [(box["id"], "rectangle"), (note["id"], "callout")])
        self.assertEqual(page["markups"][1]["points_at"], [.6, .4]); self.assertEqual(page["markups"][1]["author"], "Reviewer")
        self.assertIn("Verify this dimension", page["text"])
        picture = fitz.Pixmap(base64.b64decode(page["image"].split(",", 1)[1]))
        centre = picture.pixel(picture.width // 2, picture.height // 2)
        self.assertTrue(centre[0] > 200 and centre[1] < 60 and centre[2] < 60, centre)
        plain = review_evidence.page_read("R", "PLANS", 1, markups=False)
        self.assertNotIn("markups", plain); self.assertNotIn("Verify this dimension", plain["text"])
        blank = fitz.Pixmap(base64.b64decode(plain["image"].split(",", 1)[1]))
        self.assertEqual(blank.pixel(blank.width // 2, blank.height // 2)[:3], (255, 255, 255))
        cropped = review_evidence.page_read("R", "PLANS", 1, crop=[.35, .35, .65, .65])
        zoomed = fitz.Pixmap(base64.b64decode(cropped["image"].split(",", 1)[1]))
        self.assertTrue(zoomed.pixel(zoomed.width // 2, zoomed.height // 2)[0] > 200)
        self.assertNotIn("markups", review_evidence.page_read("R", "PLANS", 2))
        with self.assertRaises(store.Problem): review_evidence.page_read("R", "PLANS", 1, markups="yes")
        # A scan for marks on the uploaded sheet does not read back the team's own drawings.
        asked = []
        def read(op, args):
            asked.append((op, dict(args)))
            if op == "source_get": return self.write("source_get", review="R", id="PLANS")
            if op == "source_read": return dict(text="", image="data:image/jpeg;base64,AA==")
            return []
        answer = lambda payload: [dict(type="function_call", name="page_findings", arguments=json.dumps({"items": []}))]
        wa.scan(dict(review="R", id="PLANS", mode="findings", first=1, last=1), read, lambda op, args: {}, answer, lambda message: None)
        self.assertEqual([args["markups"] for op, args in asked if op == "source_read"], [False])

    def test_viewers_learn_when_a_sheet_changes(self):
        first = self.write("review_sync", review="R")
        self.assertEqual(first["markups"], 0)
        made = self.mark(type="line", points=[[.1, .1], [.2, .2]])
        created = self.write("review_sync", review="R")["markups"]
        self.assertGreater(created, 0)
        self.write("comment_create", review="R", comment=dict(text="A comment"))
        self.assertEqual(self.write("review_sync", review="R")["markups"], created, "only markup edits move the marker")
        self.write("markup_update", review="R", id=made["id"], version=1, changes=dict(width=4))
        updated = self.write("review_sync", review="R")["markups"]
        self.write("markup_delete", review="R", id=made["id"], version=2)
        self.assertGreater(self.write("review_sync", review="R")["markups"], updated); self.assertGreater(updated, created)
        erased = self.write("review_sync", review="R")["markups"]
        self.scale(dict(real=20, unit="ft"))
        scaled = self.write("review_sync", review="R")["markups"]
        self.assertGreater(scaled, erased, "a new scale redraws what the sheet's measurements read")
        self.picture()
        self.assertEqual(self.write("review_sync", review="R")["markups"], scaled, "storing a picture draws nothing")
        current = self.write("review_sync", review="R")["seq"]
        self.assertNotIn("markups", self.write("review_sync", review="R", after=current), "an idle poll stays small")
        with store.connection() as db:
            plan = " ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + markups.REVISION_SQL, ("R",)))
        self.assertIn("sheet_events", plan, "the marker is read from its index")

    def test_comment_links_follow_renumbering_and_deletion(self):
        self.write("comment_create", review="R", comment=dict(id="PL-001", text="Check the ramp", doc="PLANS", page=1, x=.5, y=.5))
        cloud = self.mark(type="cloud", rect=[.4, .4, .6, .6], comment="PL-001")
        self.assertEqual(cloud["comment"], "PL-001")
        self.assertIn("was not found", self.bad(404, type="cloud", rect=[.4, .4, .6, .6], comment="PL-999"))
        self.write("comment_renumber", review="R", id="PL-001", version=1, new_id="PL-050")
        self.assertEqual(self.write("markup_get", review="R", id=cloud["id"])["comment"], "PL-050")
        self.assertEqual(self.write("markups_list", review="R")[0]["comment"], "PL-050")
        self.assertEqual(review_evidence.page_read("R", "PLANS", 1)["markups"][0]["comment"], "PL-050")
        by_old_number = self.mark(type="arrow", points=[[.1, .1], [.2, .2]], comment="PL-001")
        self.assertEqual(by_old_number["comment"], "PL-050", "a former number resolves to the comment's current one")
        self.write("comment_delete", review="R", id="PL-050", version=2)
        self.assertEqual(self.write("markup_get", review="R", id=cloud["id"])["comment"], "")
        self.assertEqual(self.write("markup_get", review="R", id=cloud["id"])["version"], 1, "the drawing itself is untouched")
        self.assertIn("was not found", self.refused(404, "markup_update", review="R", id=cloud["id"], version=1, changes=dict(comment="PL-050")))
        unlinked = self.write("markup_update", review="R", id=by_old_number["id"], version=1, changes=dict(comment=""))
        self.assertEqual(unlinked["comment"], "")

    def test_many_people_can_draw_at_once(self):
        with ThreadPoolExecutor(12) as pool:
            made = list(pool.map(lambda i: store.execute("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1 + i % 2, type="rectangle",
                                 rect=[.1, .1, .2 + i / 400, .2])), "api", f"Reviewer {i % 5}"), range(60)))
        self.assertEqual(len({m["id"] for m in made}), 60)
        self.assertEqual(len(self.write("markups_list", review="R")), 60)
        target = made[0]
        def recolor(i):
            try: return store.execute("markup_update", dict(review="R", id=target["id"], version=1, changes=dict(width=3 + i)), "api", f"Reviewer {i}")["version"]     # every width differs from the saved one
            except store.Problem as exc: return exc.status
        with ThreadPoolExecutor(8) as pool:
            outcomes = list(pool.map(recolor, range(8)))
        self.assertEqual(sorted(map(str, outcomes)), ["2"] + ["409"] * 7, "one edit wins and the rest are told to refresh")
        # Reading sheets, exporting and drawing at the same time never corrupts the PDF engine or the store.
        failures = []
        def work(i):
            try:
                if i % 4 == 0: review_evidence.page_read("R", "PLANS", 1 + i % 2)
                elif i % 4 == 1: markups.export_pdf("R", "PLANS", pins=bool(i % 8 == 1))
                elif i % 4 == 2: store.execute("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="text", at=[.3, .3], text=f"Note {i}")), "api", "Reviewer")
                else: review_evidence.find_text("R", "PLANS", "curb")
            except Exception as exc: failures.append(repr(exc))
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(work, range(32)))
        self.assertEqual(failures, [])
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            self.assertEqual(sum(len(list(page.annots())) for page in pdf), 68)

    def test_backups_carry_markups_and_stamp_pictures(self):
        image = self.stamp()
        placed = self.mark(type="stamp", at=[.5, .5], stamp=image["id"])
        self.mark(type="cloud", rect=[.1, .1, .3, .3])
        archive = self.root / "backup.zip"
        self.assertEqual(recovery.backup(archive)["sources"], 3)
        restored = self.root / "restored"
        recovery.restore(archive, restored)
        with patch.object(store, "DATA", restored):
            rows = self.write("markups_list", review="R")
            self.assertEqual([r["id"] for r in rows][0], placed["id"]); self.assertEqual(len(rows), 2)
            self.assertEqual(markups.stamp_file(image["id"])[0], png())
            self.assertEqual(markups.export_pdf("R", "PLANS")[2], dict(markups=2, pins=0))

    def test_live_view_follows_an_agent_drawing(self):
        made = self.mark(type="callout", rect=[.5, .3, .8, .34], tip=[.2, .1], text="Agent note")
        spot = live.target("markup_create", dict(review="R", markup=dict(doc="PLANS", page=2, type="cloud", rect=[.2, .2, .4, .4])))
        self.assertEqual(spot, dict(review="R", doc="PLANS", page=2, field="markup", text="Cloud", x=.3, y=.3))
        placing = live.target("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="stamp", at=[.7, .1], stamp="approved")))
        self.assertEqual((placing["x"], placing["y"]), (.7, .1))
        self.assertEqual(live.target("markup_update", dict(review="R", id=made["id"], changes=dict(color="blue")), dict(made, color="#1d4ed8"))["text"], "Callout: Agent note")
        saved = live.target("markup_get", dict(review="R", id=made["id"]))
        self.assertEqual((saved["doc"], saved["page"], saved["x"], saved["y"]), ("PLANS", 1, .2, .1))
        erased = live.target("markup_delete", dict(review="R", id=made["id"]), dict(doc="PLANS", page=1, type="callout", x=.2, y=.1, id=made["id"], deleted=True))
        self.assertNotIn("x", erased); self.assertEqual(erased["field"], "markup")
        self.assertEqual(live.target("markups_list", dict(review="R", doc="PLANS", page=2)), dict(review="R", doc="PLANS", page=2, mode="sheet"))
        self.assertEqual(live.target("markup_create", dict(review="R", markup="not a markup")), dict(review="R", field="markup", text="Markup"))
        effect = dict(review="R", id=made["id"], action="markup.delete", fields=dict(type="callout", doc="PLANS", page=1, x=.2, y=.1, text="Agent note"))
        self.assertNotIn("x", live.effect_target(effect)); self.assertEqual(live.effect_target(effect, preview=True)["x"], .2)
        self.assertIn("markup", live.FIELDS)
        live.focus(live.identity("api", "Agent", "s"), dict(action="draft", review="R", doc="PLANS", page=1, x=.2, y=.2, field="markup", text="Cloud"))
        # A group of changes is followed at its first one, and a scale at its sheet.
        group = live.target("markup_batch", dict(review="R", actions=[{"create": dict(doc="PLANS", page=2, type="cloud", rect=[.2, .2, .4, .4])},
                                                                      {"delete": dict(id="MK-ANY", version=1)}]))
        self.assertEqual(group, dict(review="R", doc="PLANS", page=2, field="markup", text="2 markups", x=.3, y=.3))
        self.assertEqual(live.target("markup_batch", dict(review="R", actions="everything")), dict(review="R", field="markup", text="Markups"))
        self.assertEqual(live.target("scale_set", dict(review="R", doc="PLANS", page=1, scale=dict(real=20, unit="ft")), dict(scale=dict(label="1 in = 20 ft"))),
                         dict(review="R", doc="PLANS", page=1, field="markup", text="Scale: 1 in = 20 ft"))
        self.assertEqual(live.target("scale_set", dict(review="R", doc="PLANS", page=1, scale=None))["text"], "Sheet scale")
        self.assertEqual(live.target("measurements_list", dict(review="R", doc="PLANS")), dict(review="R", doc="PLANS", mode="sheet"))
        effect = dict(review="R", id="PLANS", action="scale.set", fields=dict(doc="PLANS", page=1, pages=[1], scale="1 in = 20 ft"))
        self.assertEqual(live.effect_target(effect), dict(review="R", doc="PLANS", page=1, field="markup", text="Scale: 1 in = 20 ft"))

    # --- arrows on text boxes, sizing by hand ------------------------------------------------------------------
    def test_a_text_box_gains_and_loses_arrows(self):
        box = self.mark(type="text", rect=[.4, .4, .6, .45], text="Check the inlet")
        self.assertEqual(box["type"], "text"); self.assertNotIn("tips", box)
        pointed = self.change(box, tips=[[.2, .2], [.8, .7]])
        self.assertEqual((pointed["type"], pointed["tips"], pointed["version"]), ("callout", [[.2, .2], [.8, .7]], 2))
        self.assertEqual(pointed["rect"], box["rect"], "adding an arrow leaves the box where it is")
        self.assertEqual(pointed["box"], [.2, .2, .8, .7], "the outline of the whole markup reaches every arrow")
        parts = [s.get("p") for s in pointed["shapes"]]
        self.assertEqual((parts.count("tip:0"), parts.count("tip:1")), (2, 2), "each arrow is a shaft and a head that can be picked on its own")
        self.assertEqual(sorted(self.events("markup.update")[-1]["changes"]["after"]), ["tips", "type"])
        listed = review_evidence.page_read("R", "PLANS", 1)["markups"][0]
        self.assertEqual((listed["type"], listed["points_at"], listed["arrows"]), ("callout", [.2, .2], [[.2, .2], [.8, .7]]))
        one = self.change(box, tips=[[.8, .7]])
        self.assertEqual((one["type"], one["tips"]), ("callout", [[.8, .7]]))
        self.assertEqual([s.get("p") for s in one["shapes"]].count("tip:0"), 2)
        plain = self.change(box, tips=[])
        self.assertEqual((plain["type"], plain["version"]), ("text", 4)); self.assertNotIn("tips", plain)
        self.assertEqual(self.change(box, tips=[])["version"], 4, "removing arrows that are not there writes nothing")
        again = self.change(box, tip=[.1, .9])
        self.assertEqual((again["type"], again["tips"]), ("callout", [[.1, .9]]), "tip is shorthand for one arrow")
        self.assertNotIn("tip", again)
        # A callout is the same record made in one step, under either spelling.
        made = self.mark(type="callout", at=[.5, .8], tip=[.3, .9], text="Note")
        self.assertEqual((made["type"], made["tips"]), ("callout", [[.3, .9]])); self.assertNotIn("tip", made)
        self.assertEqual(self.mark(type="text", at=[.5, .1], tips=[[.6, .2]], text="Note")["type"], "callout")
        many = self.mark(type="callout", at=[.7, .5], tips=[[.6 + i / 100, .6] for i in range(20)], text="Twenty arrows")
        self.assertEqual(len(many["tips"]), 20)
        self.assertIn("not both", self.bad(type="callout", rect=[.1, .1, .3, .2], text="N", tip=[.5, .5], tips=[[.5, .5]]))
        self.assertIn("up to 20", self.bad(type="text", rect=[.1, .1, .3, .2], text="N", tips=[[.5, .5]] * 21))
        self.assertIn("Only a text box", self.bad(type="rectangle", rect=[.1, .1, .2, .2], tips=[[.5, .5]]))
        self.assertIn("Only a text box", self.bad(type="arrow", points=[[.1, .1], [.2, .2]], tip=[.5, .5]))
        self.bad(type="text", rect=[.1, .1, .3, .2], text="N", tips=[[.5, 1.5]])
        self.bad(type="text", rect=[.1, .1, .3, .2], text="N", tips="there")
        # The exported callout names its first arrow for other PDF editors and draws them all.
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            page = pdf[0]
            by_id = {a.info["id"]: a for a in page.annots()}
            self.assertEqual(pdf.xref_get_key(by_id[many["id"]].xref, "IT"), ("name", "/FreeTextCallout"))
            self.assertEqual(len(pdf.xref_get_key(by_id[many["id"]].xref, "CL")[1].strip("[]").split()), 6, "one leader of three points")
            self.assertEqual(pdf.xref_get_key(by_id[made["id"]].xref, "Subtype"), ("name", "/FreeText"))
            self.assertEqual(pdf.xref_get_key(by_id[box["id"]].xref, "IT"), ("name", "/FreeTextCallout"))

    def test_callout_arrows_leave_the_side_that_faces_what_they_point_at(self):
        route, box = markup_draw.leader, (100, 100, 300, 140)
        # Beside the box: from the middle of the nearer side, with a short level piece before the arrow turns.
        self.assertEqual(route(box, (40, 120)), [(40, 120), (82, 120), (100, 120)])
        self.assertEqual(route(box, (400, 30)), [(400, 30), (318, 120), (300, 120)])
        self.assertEqual(route(box, (90, 110)), [(90, 110), (95, 120), (100, 120)], "a close tip gets a shorter level piece")
        # Above or below: from the top or bottom edge, straight when the tip is in line with the box.
        self.assertEqual(route(box, (110, 20)), [(110, 20), (110, 100)])
        self.assertEqual(route(box, (60, 20)), [(60, 20), (104, 82), (104, 100)])
        self.assertEqual(route(box, (310, 400)), [(310, 400), (296, 158), (296, 140)])
        self.assertEqual(route((100, 100, 104, 140), (102, 20)), [(102, 20), (102, 100)], "a narrow box still has an edge to leave from")
        # No arrow is drawn across the words of its own box.
        self.assertEqual((route(box, (200, 120)), route(box, (100, 120)), route(box, (300, 140))), ([], [], []))
        for tip in [(40, 120), (400, 30), (60, 20), (310, 400), (90, 110), (110, 20)]:
            for a, b in zip(route(box, tip), route(box, tip)[1:]):
                inside = lambda p: box[0] < p[0] < box[2] and box[1] < p[1] < box[3]
                self.assertFalse(inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)), f"the arrow to {tip} stays outside the box")

        def foot(markup, index=0):
            shaft = next(s for s in markup["shapes"] if s.get("p") == f"tip:{index}")
            return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", shaft["d"])][-2:]
        def sides(markup):
            x0, y0, x1, y1 = markup["rect"]
            return x0 * 1224, y0 * 792, x1 * 1224, y1 * 792
        def close(found, wanted):
            self.assertTrue(all(abs(a - b) < .02 for a, b in zip(found, wanted)), (found, wanted))
        note = self.mark(render=True, type="callout", rect=[.4, .4, .6, .45], tips=[[.2, .42]], text="Check the inlet")
        x0, y0, x1, y1 = sides(note)
        close(foot(note), (x0, (y0 + y1) / 2))
        # Moving only the box leaves the arrow pointing where it did, and it now leaves from the side that faces it.
        moved = self.change(note, rect=[.02, .4, .12, .45])
        self.assertEqual((moved["tips"], moved["type"]), ([[.2, .42]], "callout"))
        x0, y0, x1, y1 = sides(moved)
        close(foot(moved), (x1, (y0 + y1) / 2))
        self.assertEqual(sorted(self.events("markup.update")[-1]["changes"]["after"]), ["rect"])
        below = self.change(note, rect=[.15, .6, .25, .65])
        close(foot(below), (.2 * 1224, sides(below)[1]))
        # A box dragged over the place it points to keeps the arrow, and shows it again once it is moved away.
        over = self.change(note, rect=[.15, .4, .25, .45])
        self.assertEqual((over["tips"], over["type"]), ([[.2, .42]], "callout"))
        self.assertNotIn("tip:0", [s.get("p") for s in over["shapes"]])
        two = self.change(note, tips=[[.2, .42], [.5, .8]])
        self.assertEqual([s.get("p") for s in two["shapes"]].count("tip:1"), 2)
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            xref = next(a.xref for a in pdf[0].annots() if a.info["id"] == note["id"])
            self.assertEqual(pdf.xref_get_key(xref, "IT"), ("name", "/FreeTextCallout"))
            line = [float(v) for v in pdf.xref_get_key(xref, "CL")[1].strip("[]").split()]
            self.assertEqual(len(line), 6); close(line[:2], (.5 * 1224, 792 - .8 * 792))
        self.change(note, tips=[[.2, .42]])
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            hidden = next(a for a in pdf[0].annots() if a.info["id"] == note["id"])
            self.assertEqual(pdf.xref_get_key(hidden.xref, "IT")[0], "null", "a callout with no arrow to draw is exported as a plain text box")
            self.assertEqual(pdf.xref_get_key(hidden.xref, "Subtype"), ("name", "/FreeText"))
        self.assertEqual([s.get("p") for s in self.change(note, rect=[.4, .4, .6, .45])["shapes"]].count("tip:0"), 2)

    # --- which markup lies on top ------------------------------------------------------------------------------
    def test_markups_stack_in_an_order_the_reviewer_controls(self):
        note = self.mark(type="text", rect=[.1, .1, .3, .2], text="Check the inlet")
        glow = self.mark(type="highlight", rect=[.05, .09, .40, .125])
        ring = self.mark(type="ellipse", rect=[.2, .1, .5, .3])
        far = self.mark(type="rectangle", rect=[.7, .7, .9, .9])
        self.assertEqual([m["z"] for m in (note, glow, ring, far)], [1, 2, 3, 4], "each new markup goes on top of its sheet")
        other = self.write("markup_create", review="R", markup=dict(doc="PLANS", page=2, type="line", points=[[.1, .1], [.2, .2]]))
        self.assertEqual(other["z"], 1, "every sheet has its own stack")
        ids = lambda *rows: [m["id"] for m in rows]
        order = lambda page=1: ids(*self.write("markups_list", review="R", doc="PLANS", page=page))
        reorder = lambda to, *rows: self.write("markup_order", review="R", ids=ids(*rows), to=to)["results"]
        self.assertEqual(order(), ids(note, glow, ring, far))
        # To the back, and to the front.
        moved = reorder("back", ring)
        self.assertEqual([(m["id"], m["z"], m["version"]) for m in moved], [(ring["id"], 0, 2)])
        self.assertEqual(order(), ids(ring, note, glow, far))
        event = self.events("markup.update")[-1]
        self.assertEqual((event["entity"], event["changes"]["before"], event["changes"]["after"]), (ring["id"], {"z": 3}, {"z": 0}))
        self.assertEqual(reorder("back", ring), [], "already at the back: nothing is written")
        self.assertEqual(self.write("markup_get", review="R", id=ring["id"])["version"], 2)
        # A step forward or backward passes the next markup that overlaps, so every step changes what is seen.
        self.assertEqual([(m["id"], m["z"]) for m in reorder("forward", note)], [(note["id"], 3)])
        self.assertEqual(order(), ids(ring, glow, note, far))
        self.assertEqual(reorder("forward", note), [], "the only markup above it is elsewhere on the sheet")
        self.assertEqual([m["z"] for m in reorder("front", note)], [5])
        self.assertEqual(order(), ids(ring, glow, far, note))
        self.assertEqual([m["z"] for m in reorder("backward", note)], [1])
        self.assertEqual(order(), ids(ring, note, glow, far))
        # Several keep their order among themselves, on each sheet they are on.
        self.assertEqual([(m["id"], m["z"]) for m in reorder("back", far, glow)], [(glow["id"], -2), (far["id"], -1)])
        self.assertEqual(order(), ids(glow, far, ring, note))
        self.assertEqual(ids(*reorder("front", other, ring)), ids(ring))
        self.assertEqual((order(), order(2)), (ids(glow, far, note, ring), ids(other)))
        # The same order everywhere the sheet is drawn or listed.
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            self.assertEqual([a.info["id"] for a in pdf[0].annots()], order())
        self.assertEqual([m["id"] for m in review_evidence.page_read("R", "PLANS", 1)["markups"]], order())
        self.assertEqual([m["id"] for m in self.write("markups_list", review="R")], order() + order(2))
        # A caller may also name the place outright.
        under = self.mark(type="line", points=[[.1, .1], [.2, .2]], z=-3.5)
        self.assertEqual((under["z"], order()[0]), (-3.5, under["id"]))
        self.assertEqual(self.change(under, z=99)["z"], 99)
        top = self.mark(type="line", points=[[.1, .1], [.2, .25]])
        self.assertEqual((top["z"], order()[-2:]), (100, ids(under, top)))
        level = self.mark(type="line", points=[[.1, .1], [.2, .3]], z=99)
        self.assertEqual(order()[-3:], ids(under, level, top), "markups at the same place keep the order they were made in")
        reorder("backward", level)
        places = [m["z"] for m in self.write("markups_list", review="R", doc="PLANS", page=1)]
        self.assertEqual((order()[-3:], len(set(places))), (ids(level, under, top), len(places)), "equal places are told apart before one moves")
        # Refusals change nothing.
        before = order()
        self.assertIn("front, forward, backward, back", self.refused(400, "markup_order", review="R", ids=ids(ring), to="top"))
        self.refused(404, "markup_order", review="R", ids=ids(glow) + ["MK-MISSING1"], to="front")
        self.refused(400, "markup_order", review="R", ids=[], to="front")
        self.refused(400, "markup_order", review="R", ids=ids(ring, ring), to="front")
        self.refused(400, "markup_order", review="R", ids=ring["id"], to="front")
        self.bad(type="line", points=[[.1, .1], [.2, .2]], z="top"); self.bad(type="line", points=[[.1, .1], [.2, .2]], z=1e12)
        self.assertEqual(order(), before)
        # Viewers follow the change at the first markup it names.
        seen = live.target("markup_order", dict(review="R", ids=ids(glow, ring), to="front"), {})
        self.assertEqual((seen["doc"], seen["page"], seen["field"], seen["text"]), ("PLANS", 1, "markup", "2 markups"))

    def test_text_boxes_can_be_sized_by_hand(self):
        box = self.mark(type="text", rect=[.1, .2, .4, .21], text="Short note")
        fitted = box["rect"][3] - box["rect"][1]
        self.assertNotIn("fit", box)
        tall = self.change(box, rect=[.1, .2, .4, .5], fit=False)
        self.assertEqual((tall["rect"], tall["fit"]), ([.1, .2, .4, .5], False), "a box sized by hand keeps its height")
        self.assertEqual(self.change(box, text="Short note, reworded")["rect"], [.1, .2, .4, .5], "editing the words leaves the box alone")
        words = "Verify the curb ramp running slope does not exceed 8.33% and the cross slope does not exceed 2%. "
        narrow = self.change(box, rect=[.1, .2, .16, .22], text=words)
        lines = [s for s in narrow["shapes"] if s["k"] == "text"]
        self.assertGreater(len(lines), 6, "the words wrap inside the narrower box")
        self.assertGreater(narrow["rect"][3], .22, "and the box grows only because they need the room")
        self.assertLess(max(s["y"] for s in lines), narrow["rect"][3] * 792)
        self.assertEqual(narrow["rect"][:3], [.1, .2, .16])
        roomy = self.change(box, rect=[.1, .2, .6, .7])
        self.assertEqual(roomy["rect"], [.1, .2, .6, .7])
        snug = self.change(box, fit=True, text="Short note")
        self.assertNotIn("fit", snug)
        self.assertAlmostEqual(snug["rect"][3] - snug["rect"][1], fitted, places=4)
        self.assertEqual(self.mark(type="text", rect=[.5, .5, .7, .8], text="A", fit=False)["rect"], [.5, .5, .7, .8])
        low = self.mark(type="callout", rect=[.1, .97, .3, 1.0], tip=[.5, .5], text=words * 2, fit=False)
        self.assertLessEqual(low["rect"][3], 1.0); self.assertLess(low["rect"][1], .95, "a box that would run off the sheet slides up")
        self.assertIn("Only a text box", self.bad(type="rectangle", rect=[.1, .1, .2, .2], fit=False))
        self.assertIn("true or false", self.bad(type="text", rect=[.1, .1, .3, .2], text="N", fit="no"))

    # --- highlighter drawn by hand, pictures ---------------------------------------------------------------------
    def test_highlights_can_be_drawn_by_hand(self):
        stroke = [[round(.1 + i * .02, 5), .5] for i in range(10)]
        drawn = self.mark(type="highlight", paths=[stroke], render=True)
        self.assertEqual((drawn["width"], drawn["opacity"], drawn["color"]), (12.0, .4, "#ffe600"))
        self.assertNotIn("quads", drawn)
        shape = drawn["shapes"][0]
        self.assertEqual((shape["blend"], shape["w"], shape["s"]), ("multiply", 12.0, "#ffe600")); self.assertNotIn("f", shape)
        self.assertEqual(self.change(drawn, width=40)["width"], 40.0)
        self.assertIn("at least 1 point", self.refused(400, "markup_update", review="R", id=drawn["id"], version=2, changes=dict(width=0)))
        self.assertIn("0 to 60", self.bad(type="highlight", paths=[stroke], width=61))
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            page = pdf[0]
            self.assertEqual([(a.type[1], a.info["subject"]) for a in page.annots()], [("Ink", "Highlight")])
            picture = page.get_pixmap(annots=True)
            inked = picture.pixel(int(.19 * picture.width), int(.5 * picture.height))
            self.assertTrue(inked[0] > 200 and inked[1] > 200 and inked[2] < 200, f"see-through yellow over white paper: {inked}")
            self.assertEqual(picture.pixel(int(.19 * picture.width), int(.6 * picture.height))[:3], (255, 255, 255))
        area = self.change(drawn, rect=[.1, .1, .3, .2])
        self.assertEqual(len(area["quads"]), 1); self.assertNotIn("paths", area)
        back = self.change(drawn, points=stroke)
        self.assertEqual(back["paths"], [stroke]); self.assertNotIn("quads", back)
        two = self.mark(type="highlight", paths=[stroke, [[.1, .7], [.3, .7]]], width=18, color="green")
        self.assertEqual((len(two["paths"]), two["width"], two["color"]), (2, 18.0, "#15803d"))

    def test_pictures_are_placed_without_joining_the_stamp_library(self):
        raw = png(400, 200, opaque=True)
        shot = self.picture("Screenshot 2026.PNG", width=400, height=200, opaque=True)
        self.assertEqual((shot["name"], shot["width"], shot["height"], shot["url"]), ("Screenshot 2026", 400, 200, "/stamp/" + shot["id"]))
        self.assertEqual(self.write("stamps_list")["images"], [], "a pasted picture is not offered as a stamp")
        self.assertTrue(self.picture("again.png", width=400, height=200, opaque=True)["existing"], "the same picture is stored once")
        self.assertEqual(markups.stamp_file(shot["id"]), (raw, "image/png"))
        placed = self.mark(type="image", image=shot["id"], at=[.5, .5], render=True)
        left, top, right, bottom = placed["rect"]
        self.assertAlmostEqual((right - left) * 1224, 300, delta=.1, msg="400 pixels at 96 to the inch")
        self.assertAlmostEqual((bottom - top) * 792, 150, delta=.1)
        self.assertAlmostEqual((left + right) / 2, .5, places=3); self.assertAlmostEqual((top + bottom) / 2, .5, places=3)
        self.assertEqual((placed["shapes"][0]["k"], placed["shapes"][0]["stamp"]), ("image", shot["id"]))
        sized = self.change(placed, rect=[.1, .1, .5, .9])
        left, top, right, bottom = sized["rect"]
        self.assertAlmostEqual((right - left) * 1224 / ((bottom - top) * 792), 2.0, places=2, msg="the box hugs the picture")
        self.assertEqual((left, right), (.1, .5)); self.assertAlmostEqual((top + bottom) / 2, .5, places=3)
        wide = self.mark(type="image", image=self.picture("wide.png", width=2000, height=400)["id"], at=[.5, .5])
        self.assertAlmostEqual(wide["rect"][2] - wide["rect"][0], .5, places=3, msg="a large picture starts at half the sheet")
        corner = self.mark(type="image", image=shot["id"], at=[1, 1])
        self.assertLessEqual(corner["rect"][2], 1.0); self.assertLessEqual(corner["rect"][3], 1.0)
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            page = pdf[0]
            first = next(page.annots())
            self.assertEqual((first.type[1], first.info["subject"], first.info["content"]), ("Stamp", "Screenshot 2026", ""))
        self.assertIn("image_add", self.bad(404, type="image", image="IMG-000000000000", at=[.5, .5]))
        self.assertIn("needs image", self.bad(type="image", at=[.5, .5]))
        self.assertIn("Only an image", self.bad(type="rectangle", rect=[.1, .1, .2, .2], image=shot["id"]))
        self.assertIn("do not use: points", self.bad(type="image", image=shot["id"], at=[.5, .5], points=[[.1, .1], [.2, .2]]))
        self.assertIn("PNG or JPEG", self.refused(400, "image_add", name="x.gif", content=base64.b64encode(b"GIF89a....").decode()))
        self.refused(404, "stamp_delete", id=shot["id"])
        self.assertIn("not found", self.bad(404, type="stamp", at=[.5, .5], stamp=shot["id"]))
        # The same picture can also join the stamp library, and leave it, without disturbing the sheets that show it.
        stamp = self.write("stamp_add", name="Site photo.png", content=base64.b64encode(raw).decode())
        self.assertEqual(stamp["id"], shot["id"]); self.assertNotIn("existing", stamp)
        self.assertEqual([s["id"] for s in self.write("stamps_list")["images"]], [shot["id"]])
        self.write("stamp_delete", id=shot["id"])
        self.assertTrue(self.write("markup_get", review="R", id=placed["id"], render=True)["shapes"])
        self.assertTrue(self.picture("once more.png", width=400, height=200, opaque=True)["existing"])
        self.assertTrue(self.mark(type="image", image=shot["id"], at=[.2, .2])["id"])

    # --- sheet scale and measurements --------------------------------------------------------------------------
    def test_a_sheet_scale_turns_paper_into_real_distances(self):
        across = self.mark(type="dimension", points=[[0, .5], [1, .5]])
        self.assertEqual(across["measure"], dict(kind="length", value=17.0, unit="in", text="17.00 in", scaled=False))
        found = self.write("scale_get", review="R", doc="PLANS", page=1)
        self.assertEqual(found, dict(doc="PLANS", page=1, scale=None, paper=[17.0, 11.0], units=markup_measure.choices()))
        units = found["units"]
        self.assertEqual(units["scale"], list(markup_measure.LENGTH)); self.assertEqual(units["paper"], list(markup_measure.PAPER))
        self.assertEqual(units["length"], list(markup_measure.UNITS["dimension"])); self.assertEqual(units["area"], list(markup_measure.UNITS["area"]))
        for unit in units["length"] + units["area"]:
            self.assertTrue(units["labels"][unit] and units["names"][unit], unit)
        self.assertEqual({units["square"][unit] for unit in units["scale"]} - set(units["area"]), set())
        reading = lambda id=across["id"]: self.write("markup_get", review="R", id=id)["measure"]
        stated = self.scale(dict(real=20, unit="ft"))
        self.assertEqual((stated["scale"]["label"], stated["scale"]["method"], stated["pages"], stated["changed"]), ("1 in = 20 ft", "paper", [1], [1]))
        self.assertAlmostEqual(stated["scale"]["per_point"], 20 / 72)
        self.assertEqual((reading()["text"], reading()["scaled"]), ("340.00 ft", True))
        self.assertEqual(self.write("markup_get", review="R", id=across["id"])["version"], 1, "a new scale rereads a measurement without editing it")
        self.assertEqual(self.scale(dict(real=20, unit="ft"))["changed"], [], "the same scale again changes nothing")
        self.assertEqual(self.write("scale_get", review="R", doc="PLANS", page=1)["scale"], stated["scale"])
        # Other ways to state a scale.
        self.assertEqual(self.scale(dict(paper=1, paper_unit="in", real=1, unit="mi"))["scale"]["label"], "1 in = 1 mi")
        self.assertEqual(reading()["text"], "17.00 mi")
        self.assertEqual(self.scale(dict(ratio=100, unit="m"))["scale"]["label"], "1:100")
        self.assertAlmostEqual(reading()["value"], 17 * 100 * .0254, places=4)
        self.assertEqual(self.scale(dict(paper=1, paper_unit="cm", real=5, unit="m"))["scale"]["label"], "1 cm = 5 m")
        self.assertAlmostEqual(reading()["value"], 215.9, places=3)
        # Calibrating from two points a known distance apart.
        known = self.mark(type="dimension", points=[[.2, .3], [.7, .3]])
        calibrated = self.scale(dict(points=[[.2, .3], [.7, .3]], distance=250, unit="ft"))["scale"]
        self.assertEqual((calibrated["method"], calibrated["points"], calibrated["distance"]), ("calibrated", [[.2, .3], [.7, .3]], 250.0))
        self.assertEqual(calibrated["label"], "1 in = 29.412 ft (calibrated)")
        self.assertEqual(reading(known["id"])["text"], "250.00 ft")
        # A profile drawn ten times taller than it is long.
        tall = self.scale(dict(real=40, unit="ft", exaggeration=10))["scale"]
        self.assertEqual(tall["label"], "1 in = 40 ft, vertical ×10")
        up = self.mark(type="dimension", points=[[.5, 0], [.5, 1]])
        slope = self.mark(type="dimension", points=[[0, 0], [1, 1]])
        self.assertEqual((reading()["text"], up["measure"]["text"], slope["measure"]["text"]), ("680.00 ft", "44.00 ft", "681.42 ft"))
        self.scale(dict(points=[[.5, 0], [.5, 1]], distance=88, unit="ft", exaggeration=10))
        self.assertEqual((reading(up["id"])["text"], reading()["text"]), ("88.00 ft", "1,360.00 ft"), "a calibration along the stretched direction allows for it")
        # Sheets of the same PDF.
        both = self.scale(dict(real=30, unit="ft"), all_pages=True)
        self.assertEqual((both["pages"], both["changed"]), ([1, 2], [1, 2]))
        listed = self.write("scale_get", review="R", doc="PLANS")
        self.assertEqual((listed["pages"], [(s["page"], s["label"]) for s in listed["scales"]]), (2, [(1, "1 in = 30 ft"), (2, "1 in = 30 ft")]))
        self.assertEqual(self.scale(dict(real=50, unit="ft"), page=2, pages=[1])["changed"], [1, 2])
        self.assertEqual(self.scale(dict(real=50, unit="ft"), page=2, pages=[1, 2])["changed"], [])
        self.scale(dict(points=[[.2, .3], [.7, .3]], distance=100, unit="m"), page=1, pages=[2])
        copied = self.write("scale_get", review="R", doc="PLANS", page=2)["scale"]
        self.assertEqual((copied["from_page"], copied["distance"], copied["unit"]), (1, 100.0, "m")); self.assertNotIn("points", copied)
        self.assertEqual(copied["per_point"], self.write("scale_get", review="R", doc="PLANS", page=1)["scale"]["per_point"])
        removed = self.scale(None)
        self.assertEqual((removed["scale"], removed["changed"]), (None, [1]))
        self.assertEqual((reading()["text"], reading()["scaled"]), ("17.00 in", False))
        self.assertEqual(self.scale(None)["changed"], [])
        self.assertEqual([s["page"] for s in self.write("scale_get", review="R", doc="PLANS")["scales"]], [2])
        logged = self.events("scale.set")
        self.assertEqual(len(logged), 11, "one entry for every call that changed a sheet")
        self.assertEqual((logged[0]["entity"], logged[0]["changes"]["after"]["label"], logged[0]["changes"]["before"]), ("PLANS", "1 in = 20 ft", None))
        self.assertEqual((logged[-1]["changes"]["after"], logged[-1]["changes"]["pages"]), (None, [1]))
        for bad, reason in ((dict(real=20), "scale.unit"), (dict(real=20, unit="furlong"), "scale.unit"), (dict(unit="ft"), "one way"),
                            (dict(real=20, ratio=100, unit="ft"), "one way"), (dict(real=0, unit="ft"), "scale.real"), (dict(ratio=-5, unit="m"), "scale.ratio"),
                            (dict(real=20, unit="ft", paper_unit="yd"), "paper_unit"), (dict(points=[[.1, .1], [.1, .1]], distance=5, unit="ft"), "farther apart"),
                            (dict(real=20, unit=["ft"]), "scale.unit"), (dict(real=20, unit="ft", paper_unit={"in": 1}), "paper_unit"),
                            (dict(points=[[.1, .1], [.5, .1]], unit="ft"), "scale.distance"), (dict(points=[[.1, .1]], distance=5, unit="ft"), "two ends"),
                            (dict(points=[[.1, .1], [1.5, .1]], distance=5, unit="ft"), "0 to 1"), (dict(real=20, unit="ft", exaggeration=0), "exaggeration"),
                            (dict(real=20, unit="ft", colour="red"), "Unknown scale fields"), (dict(real=20, distance=4, unit="ft"), "belongs with"),
                            (dict(ratio=100, paper=2, unit="m"), "ratio and unit only"), (dict(real=float("inf"), unit="ft"), "scale.real"),
                            (dict(real=True, unit="ft"), "scale.real")):
            self.assertIn(reason, self.refused(400, "scale_set", review="R", doc="PLANS", page=1, scale=bad), bad)
        self.refused(400, "scale_set", review="R", doc="PLANS", page=1, scale="1:20")
        self.refused(400, "scale_set", review="R", doc="PLANS", page=3, scale=dict(real=20, unit="ft"))
        self.assertIn("pages lists", self.refused(400, "scale_set", review="R", doc="PLANS", page=1, scale=dict(real=20, unit="ft"), pages=[1, 9]))
        self.refused(400, "scale_set", review="R", doc="PLANS", page=1, scale=dict(real=20, unit="ft"), all_pages="yes")
        self.assertIn("PDF", self.refused(400, "scale_set", review="R", doc="NOTE", page=1, scale=dict(real=20, unit="ft")))
        self.refused(404, "scale_get", review="R", doc="MISSING")
        self.refused(404, "scale_get", review="NOPE", doc="PLANS")
        self.refused(400, "scale_get", review="R", doc="PLANS", page=7)
        self.assertEqual(self.write("scale_get", review="R", doc="PLANS", page=1)["scale"], None, "refused scales change nothing")

    def test_measurements_read_lengths_areas_angles_radii_and_counts(self):
        self.scale(dict(real=20, unit="ft"))            # the 17 by 11 inch sheet is 340 ft by 220 ft
        square = self.mark(type="area", points=[[.1, .1], [.6, .1], [.6, .6], [.1, .6]], text="Sidewalk")
        self.assertEqual(square["measure"], dict(kind="area", value=18700.0, unit="sf", text="18,700.00 sf", scaled=True,
                                                 perimeter=560.0, perimeter_unit="ft", perimeter_text="560.00 ft"))
        self.assertEqual((square["color"], square["fill"], square["width"], square["size"]), ("#1d4ed8", "#cfe2ff", 1.5, 10.0))
        acres = self.change(square, unit="ac", precision=4)
        self.assertEqual((acres["unit"], acres["measure"]["text"]), ("ac", "0.4293 ac")); self.assertAlmostEqual(acres["measure"]["value"], 18700 / 43560, places=5)
        self.assertEqual(self.change(square, unit="sy", precision=0)["measure"]["text"], "2,078 sy")
        own = self.change(square, unit="")
        self.assertEqual(own["measure"]["text"], "18,700 sf"); self.assertNotIn("unit", own)
        self.assertEqual([s["t"] for s in own["shapes"] if s["k"] == "text"], ["Sidewalk: 18,700 sf"], "the sheet shows the label and the reading")
        path = self.mark(type="polylength", points=[[.1, .1], [.2, .1], [.2, .2]], unit="ft-in")
        self.assertEqual((path["measure"]["value"], path["measure"]["text"]), (56.0, "56'-0\""))
        self.assertEqual([markup_measure.feet_inches(v, p) for v, p in ((12.5417, 4), (.999, 0), (3, 2), (0, 2), (5280.5, 1))],
                         ["12'-6 1/2\"", "1'-0\"", "3'-0\"", "0'-0\"", "5,280'-6\""])
        corner = self.mark(type="angle", points=[[.5, .2], [.2, .2], [.2, .6]], render=True)
        self.assertEqual(corner["measure"], dict(kind="angle", value=90.0, unit="deg", text="90.00°", scaled=True))
        self.assertIn("90.00°", [s["t"] for s in corner["shapes"] if s["k"] == "text"])
        on = lambda degrees: [round((612 + 144 * math.cos(math.radians(degrees))) / 1224, 5), round((396 + 144 * math.sin(math.radians(degrees))) / 792, 5)]
        curve = self.mark(type="radius", points=[on(180), on(270), on(0)])            # a half circle of radius 2 inches on the paper
        self.assertAlmostEqual(curve["measure"]["value"], 40, places=2); self.assertEqual(curve["measure"]["text"], "R = 40.00 ft")
        self.assertAlmostEqual(curve["measure"]["arc"], math.pi * 40, places=1)
        tally = self.mark(type="count", points=[[.7, .7], [.75, .7], [.8, .75]], text="Inlets", render=True)
        self.assertEqual(tally["measure"], dict(kind="count", value=3, unit="", text="3", scaled=True))
        self.assertEqual([s["t"] for s in tally["shapes"] if s["k"] == "text"], ["1", "2", "3", "Inlets: 3"])
        self.assertEqual(self.change(tally, points=[[.7, .7], [.75, .7], [.8, .75], [.85, .8]])["measure"]["value"], 4)
        # A caption on an upright line reads from the right side of the sheet, as on a drawing.
        level = self.mark(type="dimension", points=[[.1, .9], [.4, .9]], render=True)
        upright = self.mark(type="dimension", points=[[.9, .2], [.9, .6]], render=True)
        words = lambda made: next(s for s in made["shapes"] if s["k"] == "text")
        self.assertEqual((words(level)["t"], words(level).get("a")), ("102.00 ft", None))
        self.assertEqual((words(upright)["t"], words(upright)["a"]), ("88.00 ft", -90.0))
        _, data, _ = markups.export_pdf("R", "PLANS", flatten=True)
        with fitz.open(stream=data, filetype="pdf") as pdf:
            lines = {"".join(span["text"] for span in line["spans"]): line["dir"] for block in pdf[0].get_text("dict")["blocks"] for line in block.get("lines", [])}
        self.assertAlmostEqual(lines["88.00 ft"][0], 0, places=3); self.assertAlmostEqual(lines["88.00 ft"][1], -1, places=3)
        self.assertAlmostEqual(lines["102.00 ft"][0], 1, places=3)
        # What agents read.
        listed = {m["id"]: m for m in self.write("markups_list", review="R")}
        self.assertEqual(listed[square["id"]]["measure"]["text"], "18,700 sf")
        seen = {m["id"]: m for m in review_evidence.page_read("R", "PLANS", 1)["markups"]}
        self.assertEqual((seen[tally["id"]]["reads"], seen[square["id"]]["reads"], seen[curve["id"]]["reads"]), ("4", "18,700 sf", "R = 40.00 ft"))
        self.assertIn("same point", self.bad(type="dimension", points=[[.1, .1], [.1, .1]]))
        self.assertIn("no area", self.bad(type="area", points=[[.1, .1], [.2, .2], [.3, .3]]))
        self.assertIn("straight line", self.bad(type="radius", points=[[.1, .1], [.2, .2], [.3, .3]]))
        self.assertIn("corner", self.bad(type="angle", points=[[.1, .1], [.1, .1], [.3, .3]]))
        self.assertIn("no length", self.bad(type="polylength", points=[[.1, .1], [.1, .1]]))
        self.bad(type="count", points=[])
        self.bad(type="angle", points=[[.1, .1], [.2, .2]])
        self.bad(type="dimension", rect=[.1, .1, .2, .2])
        self.assertIn("one of", self.bad(type="area", points=[[.1, .1], [.6, .1], [.6, .6]], unit="ft"))
        self.assertIn("one of", self.bad(type="dimension", points=[[.1, .1], [.6, .1]], unit="sf"))
        self.assertIn("no unit", self.bad(type="angle", points=[[.5, .2], [.2, .2], [.2, .6]], unit="ft"))
        self.assertIn("Only a measurement", self.bad(type="line", points=[[.1, .1], [.6, .1]], unit="ft"))
        self.assertIn("Only a measurement", self.bad(type="line", points=[[.1, .1], [.6, .1]], precision=1))
        self.assertIn("0 to 4", self.bad(type="dimension", points=[[.1, .1], [.6, .1]], precision=7))
        self.assertIn("120 characters", self.bad(type="count", points=[[.1, .1]], text="x" * 121))

    def test_measurements_are_listed_with_totals(self):
        self.scale(dict(real=20, unit="ft"))
        first = self.mark(type="area", points=[[.1, .1], [.6, .1], [.6, .6], [.1, .6]], text="Sidewalk")            # 18,700 sf
        self.mark(type="area", points=[[.7, .1], [.8, .1], [.8, .2], [.7, .2]], text=" Sidewalk  ")                  # 748 sf
        self.mark(type="area", points=[[.1, .7], [.3, .7], [.3, .8], [.1, .8]], text="Sod", unit="sy")               # 1,496 sf
        self.mark(type="dimension", points=[[.1, .9], [.2, .9]], text="Curb")                                        # 34 ft
        self.mark(type="polylength", points=[[.3, .9], [.4, .9], [.4, .95]], text="Curb", precision=1)               # 45 ft
        self.mark(type="dimension", points=[[.5, .9], [.6, .9]])
        self.mark(type="count", points=[[.7, .7], [.75, .7]], text="Inlets")
        self.mark(type="count", points=[[.8, .8]], text="Inlets")
        self.mark(type="angle", points=[[.5, .2], [.2, .2], [.2, .6]])
        self.mark(type="radius", points=[[.7, .5], [.8, .45], [.9, .5]])
        self.mark(type="rectangle", rect=[.4, .4, .5, .5])
        self.write("markup_create", review="R", markup=dict(doc="PLANS", page=2, type="dimension", points=[[0, .5], [1, .5]]))
        result = self.write("measurements_list", review="R")
        self.assertEqual([r["type"] for r in result["rows"]], ["area", "area", "area", "dimension", "polylength", "dimension", "count", "count", "angle", "radius", "dimension"])
        row = result["rows"][0]
        self.assertEqual({k: row[k] for k in ("id", "doc", "page", "type", "label", "value", "unit", "text", "scaled", "precision")},
                         dict(id=first["id"], doc="PLANS", page=1, type="area", label="Sidewalk", value=18700.0, unit="sf", text="18,700.00 sf", scaled=True, precision=2))
        totals = {(t["kind"], t["label"], t["unit"]): (t["count"], t["value"], t["text"]) for t in result["totals"]}
        self.assertEqual(totals, {("area", "Sidewalk", "sf"): (2, 19448.0, "19,448.00 sf"), ("area", "Sod", "sy"): (1, 166.222222, "166.22 sy"),
                                  ("length", "Curb", "ft"): (2, 79.0, "79.00 ft"), ("length", "", "ft"): (1, 34.0, "34.00 ft"),
                                  ("count", "Inlets", ""): (2, 3, "3"), ("length", "", "in"): (1, 17.0, "17.00 in")},
                         "lengths, areas and counts add up by label and unit; angles and radii do not")
        sheet = self.write("measurements_list", review="R", doc="PLANS", page=2)
        self.assertEqual([(r["text"], r["scaled"]) for r in sheet["rows"]], [("17.00 in", False)]); self.assertEqual(len(sheet["totals"]), 1)
        self.assertEqual(len(self.write("measurements_list", review="R", doc="PLANS")["rows"]), 11)
        self.assertEqual(self.write("measurements_list", review="R", doc="NOTE"), dict(rows=[], totals=[]))
        self.refused(400, "measurements_list", review="R", page="1")
        for page in (0, 2 ** 70, 2.0):
            self.assertIn("page number", self.refused(400, "measurements_list", review="R", doc="PLANS", page=page))
        self.assertIn("too large", self.refused(400, "events_list", review="R", after=2 ** 70), "a number the database cannot hold is a mistake in the request")
        self.refused(404, "measurements_list", review="NOPE")

    def test_measurements_export_as_measuring_annotations(self):
        self.scale(dict(real=20, unit="ft", exaggeration=2))
        length = self.mark(type="dimension", points=[[.2, .3], [.7, .3]], text="Curb")
        area = self.mark(type="area", points=[[.1, .5], [.4, .5], [.4, .8]], unit="ac")
        path = self.mark(type="polylength", points=[[.5, .5], [.6, .6], [.7, .5]], unit="ft-in")
        angle = self.mark(type="angle", points=[[.9, .7], [.8, .7], [.8, .9]])
        tally = self.mark(type="count", points=[[.9, .1], [.95, .1]])
        _, data, _ = markups.export_pdf("R", "PLANS")
        with fitz.open(stream=data, filetype="pdf") as pdf:
            page = pdf[0]
            xref = {a.info["id"]: a.xref for a in page.annots()}
            key = lambda markup, name: pdf.xref_get_key(xref[markup["id"]], name)[1]
            self.assertEqual([key(length, k) for k in ("Subtype", "IT", "Cap", "LE", "Contents")], ["/Line", "/LineDimension", "true", "[/ClosedArrow/ClosedArrow]", "Curb: 170.00 ft"])
            self.assertEqual((key(length, "Measure/Subtype"), key(length, "Measure/R"), key(length, "Measure/CYX")), ("/RL", "1 in = 20 ft, vertical ×2", "1"))
            factor = lambda markup, name: float(re.search(r"/C ?([\d.]+)", key(markup, "Measure/" + name)).group(1))
            self.assertAlmostEqual(factor(length, "X"), 20 / 72, places=5); self.assertAlmostEqual(factor(length, "Y"), 10 / 72, places=5)
            self.assertEqual((key(area, "Subtype"), key(area, "IT")), ("/Polygon", "/PolygonDimension"))
            acres = key(area, "Measure/A")
            self.assertAlmostEqual(factor(area, "A"), .3048 ** 2 / 4046.8564224, places=9); self.assertNotIn("e-", acres.lower(), "PDF numbers have no exponent")
            self.assertEqual((key(path, "Subtype"), key(path, "IT")), ("/PolyLine", "/PolyLineDimension"))
            self.assertEqual(key(path, "Measure/D").count("/NumberFormat"), 2, "feet, then the remaining inches")
            self.assertEqual((key(angle, "Subtype"), key(angle, "IT")), ("/PolyLine", "null"))
            self.assertEqual((key(tally, "Subtype"), key(tally, "Name"), key(tally, "Measure")), ("/Stamp", "/Count", "null"))
            self.assertEqual(len(key(area, "Vertices").strip("[]").split()), 6)
        # On a sheet whose own units are larger than a point, the scale still converts from those units.
        twice = markup_pdf.measure_dictionary(dict(type="dimension"), dict(unit="ft", per_point=.25, exaggeration=1.0, label="1 in = 18 ft"), 2.0, lambda s: "(" + s + ")")
        self.assertIn("/X [<</Type /NumberFormat /U (ft) /C 0.5 ", twice)
        bare = markup_pdf.measure_dictionary(dict(type="dimension"), None, 1.0, lambda s: "(" + s + ")")
        self.assertIn("/R (1 in = 1 in)", bare); self.assertNotIn("/Y", bare)
        self.assertEqual([markup_pdf.real(v) for v in (1e-7, 2.5, 3, 1e12, 0)], ["0.0000001", "2.5", "3", "1000000000000", "0"])

    def test_a_profile_scale_reads_the_same_on_a_sheet_stored_turned(self):
        with fitz.open() as pdf:
            for turn in (0, 90, 180, 270):
                pdf.new_page(width=792 if turn % 180 else 1224, height=1224 if turn % 180 else 792).set_rotation(turn)
            raw = pdf.tobytes()
        self.write("source_add", review="R", id="TURNED", name="turned.pdf", content=base64.b64encode(raw).decode())
        self.write("scale_set", review="R", doc="TURNED", page=1, scale=dict(real=20, unit="ft", exaggeration=10), all_pages=True)
        drawn = (dict(type="dimension", points=[[.5, .2], [.5, .7]]), dict(type="dimension", points=[[.2, .4], [.7, .4]]),
                 dict(type="dimension", points=[[.1, .2], [.5, .35]], unit="yd"), dict(type="polylength", points=[[.1, .5], [.2, .6], [.35, .55]]))
        made = {page: [self.write("markup_create", review="R", markup=dict(doc="TURNED", page=page, **fields)) for fields in drawn] for page in range(1, 5)}
        readings = [[m["measure"]["value"] for m in made[page]] for page in range(1, 5)]
        self.assertEqual(readings[1:], readings[:1] * 3, "a sheet reads the same however its page is stored")
        self.assertAlmostEqual(readings[0][0], .5 * 792 * 20 / 72 / 10, places=4)        # up the sheet: a tenth of what the paper shows
        self.assertAlmostEqual(readings[0][1], .5 * 1224 * 20 / 72, places=4)
        _, data, _ = markups.export_pdf("R", "TURNED")
        with fitz.open(stream=data, filetype="pdf") as pdf:
            for page in pdf:
                xref = {a.info["id"]: a.xref for a in page.annots()}
                for markup in made[page.number + 1]:
                    key = lambda name: pdf.xref_get_key(xref[markup["id"]], name)[1]
                    factor = lambda name: float(re.search(r"/C ?([\d.]+)", key("Measure/" + name)).group(1))
                    numbers = [float(v) for v in key("L" if markup["type"] == "dimension" else "Vertices").strip("[]").split()]
                    # What another PDF editor works out from the annotation's own points and the scale written beside them.
                    real = [(x * factor("X"), y * factor("Y")) for x, y in zip(numbers[0::2], numbers[1::2])]
                    again = sum(math.dist(a, b) for a, b in zip(real, real[1:])) * factor("D")
                    self.assertAlmostEqual(again, markup["measure"]["value"], places=3, msg=f"{markup['type']} on a page turned {page.rotation}")
        level = dict(unit="ft", per_point=.25, exaggeration=5.0, label="1 in = 18 ft, vertical ×5")
        upright, sideways = (markup_pdf.measure_dictionary(dict(type="dimension"), level, 1.0, lambda s: "(" + s + ")", turned) for turned in (False, True))
        self.assertIn("/X [<</Type /NumberFormat /U (ft) /C 0.25 ", upright); self.assertIn("/Y [<</Type /NumberFormat /U (ft) /C 0.05 ", upright)
        self.assertIn("/X [<</Type /NumberFormat /U (ft) /C 0.05 ", sideways); self.assertIn("/Y [<</Type /NumberFormat /U (ft) /C 0.25 ", sideways)

    def test_linked_text_boxes_carry_their_comment_tab_when_pins_are_exported(self):
        self.write("comment_create", review="R", comment=dict(id="PL-007", text="Check the ramp", doc="PLANS", page=1, x=.5, y=.5))
        note = self.mark(type="text", rect=[.3, .3, .5, .35], text="See detail", comment="PL-007")
        shape = self.mark(type="rectangle", rect=[.6, .6, .7, .7], comment="PL-007")
        rects = {}
        for pins in (False, True):
            with fitz.open(stream=markups.export_pdf("R", "PLANS", pins=pins)[1], filetype="pdf") as pdf:
                page = pdf[0]
                rects[pins] = {a.info["id"]: tuple(round(v, 2) for v in a.rect) for a in page.annots()}
        self.assertLess(rects[True][note["id"]][1], rects[False][note["id"]][1] - 8, "the tab sits on top of the linked text box")
        self.assertEqual(rects[True][shape["id"]], rects[False][shape["id"]], "only text boxes and callouts carry a tab")
        with fitz.open(stream=markups.export_pdf("R", "PLANS", pins=True, flatten=True)[1], filetype="pdf") as pdf:
            self.assertEqual(pdf[0].get_text().count("007"), 2, "the pin and the tab both show the comment number")
        # The tab keeps to the sheet: above the box, else beside it, else below.
        edge = lambda rect: markup_draw.bounds(markup_draw.tab_items(rect, "007", "#cf463d", 1224, 792))
        self.assertAlmostEqual(edge((50, 30, 150, 60))[3], 30, delta=1.5)
        self.assertAlmostEqual(edge((50, 4, 150, 60))[2], 50, delta=1.5)
        self.assertAlmostEqual(edge((2, 4, 150, 60))[1], 60, delta=1.5)
        left, top, right, bottom = edge((0, 0, 1224, 792))
        self.assertTrue(left >= -1.5 and top >= -1.5 and right <= 1225.5 and bottom <= 793.5)

    # --- grouped changes ---------------------------------------------------------------------------------------
    def test_grouped_changes_are_saved_together_or_not_at_all(self):
        line = self.mark(type="line", points=[[.1, .1], [.2, .2]])
        box = self.mark(type="rectangle", rect=[.3, .3, .5, .5])
        before = len(self.events())
        done = self.write("markup_batch", review="R", render=True, actions=[
            {"create": dict(doc="PLANS", page=1, type="text", at=[.6, .6], text="Pasted note")},
            {"create": dict(doc="PLANS", page=2, type="rectangle", rect=[.3, .3, .5, .5], color="green")},
            {"update": dict(id=line["id"], version=1, changes=dict(points=[[.15, .15], [.25, .25]]))},
            {"update": dict(id=line["id"], version=2, changes=dict(width=5))},
            {"delete": dict(id=box["id"], version=1)}])["results"]
        self.assertEqual([(r["type"], r["version"], r.get("deleted", False)) for r in done],
                         [("text", 1, False), ("rectangle", 1, False), ("line", 2, False), ("line", 3, False), ("rectangle", 1, True)])
        self.assertTrue(all(r["shapes"] for r in done[:4])); self.assertNotEqual(done[0]["id"], done[1]["id"])
        self.assertEqual([e["action"] for e in self.events()[before:]], ["markup.create", "markup.create", "markup.update", "markup.update", "markup.delete"])
        self.assertEqual([m["id"] for m in self.write("markups_list", review="R")], [line["id"], done[0]["id"], done[1]["id"]])
        self.assertNotIn("shapes", self.write("markup_batch", review="R", actions=[{"update": dict(id=line["id"], version=3, changes=dict(width=6))}])["results"][0])
        # One refusal undoes the whole group, and says which change it was.
        logged = len(self.events())
        reason = self.refused(409, "markup_batch", review="R", actions=[
            {"create": dict(doc="PLANS", page=1, type="line", points=[[.1, .1], [.3, .3]])},
            {"delete": dict(id=line["id"], version=4)},
            {"update": dict(id=done[0]["id"], version=7, changes=dict(color="blue"))}])
        self.assertTrue(reason.startswith("Change 3 of 3: "), reason)
        self.assertEqual(len(self.write("markups_list", review="R")), 3)
        self.assertEqual(self.write("markup_get", review="R", id=line["id"])["version"], 4)
        self.assertEqual(len(self.events()), logged, "a refused group logs nothing")
        self.assertIn("Change 2 of 2: This markup needs points", self.refused(400, "markup_batch", review="R", actions=[
            {"delete": dict(id=line["id"], version=4)}, {"create": dict(doc="PLANS", page=1, type="line")}]))
        alone = self.refused(404, "markup_batch", review="R", actions=[{"delete": dict(id="MK-NONE", version=1)}])
        self.assertFalse(alone.startswith("Change"), alone)
        for bad in ([], "all", [{}], [{"create": {}, "delete": {}}], [{"move": {}}], [{"update": dict(id=line["id"], version=4)}],
                    [{"delete": dict(id=line["id"], version=4, extra=1)}], [{"create": "a line"}], [None]):
            self.refused(400, "markup_batch", review="R", actions=bad)
        self.assertIn("1 to 500", self.refused(400, "markup_batch", review="R", actions=[{"delete": dict(id="X", version=1)}] * 501))
        self.refused(400, "markup_batch", review="R", actions=[{"delete": dict(id=line["id"], version=4)}], render="yes")
        self.assertEqual(len(self.write("markups_list", review="R")), 3)
        many = self.write("markup_batch", review="R", actions=[
            {"create": dict(doc="PLANS", page=1, type="line", points=[[.1, .1 + i / 1000], [.2, .1 + i / 1000]])} for i in range(500)])["results"]
        self.assertEqual(len({r["id"] for r in many}), 500)
        self.write("markup_batch", review="R", actions=[{"delete": dict(id=r["id"], version=1)} for r in many])
        self.assertEqual(len(self.write("markups_list", review="R")), 3)

    # --- workspaces from earlier versions ----------------------------------------------------------------------
    def test_older_workspaces_are_brought_forward_when_opened(self):
        made = self.mark(type="callout", rect=[.5, .3, .8, .34], tip=[.2, .1], text="Old callout")
        plain = self.mark(type="text", rect=[.1, .1, .3, .2], text="Old text box")
        glow = self.mark(type="highlight", rect=[.1, .1, .3, .2])
        next_sheet = self.write("markup_create", review="R", markup=dict(doc="PLANS", page=2, type="line", points=[[.1, .1], [.2, .2]]))
        def unplace(*rows):
            # Markups as earlier versions stored them, lying in the order they were made with no place of their own.
            for row in rows:
                body = json.loads(db.execute("SELECT body FROM markups WHERE id=?", (row["id"],)).fetchone()[0])
                del body["z"]
                db.execute("UPDATE markups SET body=? WHERE id=?", (store.pack(body), row["id"]))
        with store.connection(True) as db:
            # The callout as version 2.0 stored it, with a single arrow under "tip", and that version's index.
            unplace(made, plain, glow, next_sheet)
            old = json.loads(db.execute("SELECT body FROM markups WHERE id=?", (made["id"],)).fetchone()[0])
            old["tip"] = old.pop("tips")[0]
            db.execute("UPDATE markups SET body=? WHERE id=?", (store.pack(old), made["id"]))
            db.execute("DROP INDEX sheet_events")
            db.execute("CREATE INDEX markup_events ON events(review,seq) WHERE action IN ('markup.create','markup.update','markup.delete')")
            db.execute("PRAGMA user_version=1")
        store.initialize()
        with store.connection() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], store.DATA_VERSION)
            names = {row[1] for row in db.execute("PRAGMA index_list(events)")}
        self.assertIn("sheet_events", names); self.assertNotIn("markup_events", names)
        after = self.write("markup_get", review="R", id=made["id"], render=True)
        self.assertEqual((after["type"], after["tips"], after["version"]), ("callout", [[.2, .1]], 1)); self.assertNotIn("tip", after)
        self.assertTrue(after["shapes"])
        self.assertEqual(self.write("markup_get", review="R", id=plain["id"])["type"], "text")
        # Every markup keeps the place it had on screen: the order it was made in, sheet by sheet.
        placed = lambda *rows: [(m["z"], m["version"]) for m in (self.write("markup_get", review="R", id=row["id"]) for row in rows)]
        self.assertEqual(placed(made, plain, glow, next_sheet), [(1, 1), (2, 1), (3, 1), (1, 1)])
        self.assertEqual([m["id"] for m in self.write("markups_list", review="R", doc="PLANS", page=1)], [made["id"], plain["id"], glow["id"]])
        self.assertEqual(self.change(after, tips=[[.2, .1], [.4, .6]])["type"], "callout")
        store.initialize()
        self.assertEqual(self.write("markup_get", review="R", id=made["id"])["version"], 2, "opening the workspace again changes nothing")
        # A workspace from version 2.1 has its arrows as a list already, and gains only the stacking order.
        self.write("markup_order", review="R", ids=[made["id"]], to="front")
        with store.connection(True) as db:
            unplace(plain, glow)
            db.execute("PRAGMA user_version=2")
        store.initialize()
        self.assertEqual(placed(made, plain, glow), [(4, 3), (5, 1), (6, 1)], "markups without a place go above those that have one")
        # A workspace saved by a later release is left alone rather than opened and damaged.
        with store.connection(True) as db: db.execute(f"PRAGMA user_version={store.DATA_VERSION + 1}")
        with self.assertRaises(store.Problem) as caught: store.initialize()
        self.assertIn("newer version", str(caught.exception))
        with store.connection(True) as db: db.execute(f"PRAGMA user_version={store.DATA_VERSION}")
        store.initialize()


class MarkupServiceCase(Workspace):
    """The same records through the HTTP service, the tool schemas and the workspace assistant."""

    def call(self, op, body, actor="Roadway QA", expect=200):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/{op}", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "X-Actor": actor, "X-Client": "api"})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply: status, result = reply.status, json.load(reply)
        except urllib.error.HTTPError as error:
            with error: status, result = error.code, json.load(error)
        self.assertEqual(status, expect, result)
        return result

    def serve(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)

    def test_every_caller_gets_the_same_tools(self):
        names = ["markups_list", "markup_get", "markup_create", "markup_update", "markup_delete", "markup_batch", "markup_order", "stamps_list", "stamp_add",
                 "stamp_delete", "image_add", "scale_get", "scale_set", "measurements_list", "source_find"]
        self.assertEqual(set(names) - {"source_find"}, set(markups.OPS), "every markup operation is offered to every caller")
        for name in names:
            self.assertIn(name, qc.OPS); self.assertIn("/api/" + name, qc.openapi()["paths"])
        spec = qc.schema("markup_create")
        self.assertEqual(spec["required"], ["review", "markup"])
        self.assertEqual(spec["properties"]["markup"]["properties"]["type"]["enum"], list(markups.TYPES))
        self.assertEqual(spec["properties"]["markup"]["required"], ["doc", "page", "type"])
        self.assertNotIn("type", qc.schema("markup_update")["properties"]["changes"]["properties"])
        self.assertIn("markups", qc.schema("source_read")["properties"])
        self.assertEqual({n for n in names if n in store.WRITES},
                         {"markup_create", "markup_update", "markup_delete", "markup_batch", "markup_order", "stamp_add", "stamp_delete", "image_add", "scale_set"})
        stack = qc.schema("markup_order")
        self.assertEqual((stack["required"], stack["properties"]["to"]["enum"]), (["review", "ids", "to"], ["front", "forward", "backward", "back"]))
        self.assertEqual((stack["properties"]["ids"]["items"], stack["properties"]["ids"]["minItems"]), ({"type": "string"}, 1))
        self.assertIn("z", spec["properties"]["markup"]["properties"]); self.assertIn("z", qc.schema("markup_update")["properties"]["changes"]["properties"])
        group = qc.schema("markup_batch")["properties"]["actions"]
        self.assertEqual((set(group["items"]["properties"]), group["maxItems"]), ({"create", "update", "delete"}, 500))
        self.assertEqual(group["items"]["properties"]["create"]["properties"]["type"]["enum"], list(markups.TYPES))
        self.assertEqual(qc.schema("scale_set")["properties"]["scale"]["type"], ["object", "null"])
        self.assertEqual(qc.schema("scale_set")["required"], ["review", "doc", "page", "scale"])
        fields = spec["properties"]["markup"]["properties"]
        for field in ("tips", "fit", "image", "unit", "precision", "paths"): self.assertIn(field, fields)
        self.assertEqual(fields["width"]["maximum"], markups.MAX_WIDTH)
        tools = {t["name"]: t for t in qc.WORKSPACE_ASSISTANT.tools}
        for name in names + ["export_markup_pdf"]:
            self.assertIn(name, tools)
            self.assertNotIn("render", tools[name]["parameters"]["properties"])
        self.assertEqual(tools["stamp_add"]["parameters"]["required"], ["attachment"])
        self.assertEqual(tools["image_add"]["parameters"]["required"], ["attachment"])
        json.dumps([t for t in qc.WORKSPACE_ASSISTANT.tools])
        for word in ("markup_create", "markup_batch", "markup_order", "scale_set", "scale_get", "image_add", "measurements_list", "tips"): self.assertIn(word, wa.GUIDE)
        self.assertTrue(all(wa.step_record(dict(op=name, phase="saved", target={}))["label"][0].isupper() and "_" not in wa.step_record(dict(op=name, phase="saved", target={}))["label"]
                            for name in markups.OPS), "every operation has a plain name in the assistant's step list")

    def test_http_service_draws_serves_stamps_and_exports(self):
        self.serve()
        made = self.call("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="cloud", find="curb ramp")))
        self.assertEqual((made["author"], made["type"]), ("Roadway QA", "cloud"))
        self.assertIn("actor", self.call("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="line", points=[[.1, .1], [.2, .2]])), actor="", expect=400)["error"])
        self.assertIn("Invalid parameters", self.call("markup_create", dict(review="R", markup={}, extra=1), expect=400)["error"])
        self.call("markup_update", dict(review="R", id=made["id"], version=5, changes=dict(color="blue")), expect=409)
        self.assertEqual(len(self.call("markups_list", dict(review="R", doc="PLANS", page=1))), 1)
        found = self.call("source_find", dict(review="R", id="PLANS", query="GUTTER", page=1))
        self.assertEqual(len(found["matches"]), 1)
        image = self.call("stamp_add", dict(name="seal.png", content=base64.b64encode(png()).decode()))
        self.assertEqual(self.call("stamps_list", {})["images"][0]["id"], image["id"])
        self.call("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="stamp", at=[.8, .8], stamp=image["id"])))
        page = self.call("source_read", dict(review="R", id="PLANS", page=1))
        self.assertEqual([m["type"] for m in page["markups"]], ["cloud", "stamp"])
        base = f"http://127.0.0.1:{self.port}"
        with urllib.request.urlopen(base + "/stamp/" + image["id"], timeout=30) as reply:
            self.assertEqual((reply.headers["Content-Type"], reply.read()), ("image/png", png()))
            self.assertIn("immutable", reply.headers["Cache-Control"])
        with urllib.request.urlopen(base + "/markup-pdf/R/PLANS?pins=1", timeout=30) as reply:
            data = reply.read()
            self.assertEqual(reply.headers["Content-Type"], "application/pdf")
            self.assertIn("plans%20-%20markup.pdf", reply.headers["Content-Disposition"])
        with fitz.open(stream=data, filetype="pdf") as pdf:
            self.assertEqual([a.type[1] for a in pdf[0].annots()], ["Square", "Stamp"])
        for path in ("/markup-pdf/R/NOTE", "/markup-pdf/R/MISSING", "/stamp/IMG-000000000000", "/markup-pdf/NOPE/PLANS"):
            with self.assertRaises(urllib.error.HTTPError) as refused: urllib.request.urlopen(base + path, timeout=30)
            self.assertIn(refused.exception.code, (400, 404)); refused.exception.close()
        # Scale, pictures, measurements and grouped changes travel the same way.
        scale = self.call("scale_set", dict(review="R", doc="PLANS", page=2, scale=dict(real=20, unit="ft")))["scale"]
        self.assertEqual(scale["label"], "1 in = 20 ft")
        self.assertEqual(self.call("scale_get", dict(review="R", doc="PLANS", page=2))["scale"], scale)
        shot = self.call("image_add", dict(name="shot.png", content=base64.b64encode(png(60, 40, opaque=True)).decode()))
        group = self.call("markup_batch", dict(review="R", actions=[
            {"create": dict(doc="PLANS", page=2, type="image", image=shot["id"], at=[.5, .5])},
            {"create": dict(doc="PLANS", page=2, type="dimension", points=[[.1, .9], [.6, .9]])}]))["results"]
        self.assertEqual([(r["type"], r["author"]) for r in group], [("image", "Roadway QA"), ("dimension", "Roadway QA")])
        self.assertEqual(group[1]["measure"]["text"], "170.00 ft")
        self.assertIsNone(self.call("scale_set", dict(review="R", doc="PLANS", page=2, scale=None))["scale"])
        measured = self.call("measurements_list", dict(review="R", doc="PLANS", page=2))
        self.assertEqual((measured["rows"][0]["text"], measured["totals"][0]["text"]), ("8.50 in", "8.50 in"))
        self.assertIn("Change 1 of 2", self.call("markup_batch", dict(review="R", actions=[{"delete": dict(id="MK-NONE", version=1)}] * 2), expect=404)["error"])
        self.assertIn("actor", self.call("scale_set", dict(review="R", doc="PLANS", page=2, scale=None), actor="", expect=400)["error"])
        # A number no database could hold, or a scale unit that is not text, is turned down with a reason, never a server fault.
        self.assertIn("page number", self.call("measurements_list", dict(review="R", doc="PLANS", page=2 ** 70), expect=400)["error"])
        self.assertIn("page number", self.call("markups_list", dict(review="R", doc="PLANS", page=2 ** 70), expect=400)["error"])
        self.assertIn("too large", self.call("events_list", dict(review="R", after=2 ** 70), expect=400)["error"])
        self.assertIn("scale.unit", self.call("scale_set", dict(review="R", doc="PLANS", page=2, scale=dict(real=20, unit=["ft"])), expect=400)["error"])
        with urllib.request.urlopen(base + "/stamp/" + shot["id"], timeout=30) as reply:
            self.assertEqual((reply.headers["Content-Type"], reply.read()), ("image/png", png(60, 40, opaque=True)))
        self.assertEqual(self.call("stamps_list", {})["images"][0]["id"], image["id"]); self.assertEqual(len(self.call("stamps_list", {})["images"]), 1)
        with urllib.request.urlopen(base + "/ready", timeout=30) as reply: self.assertTrue(json.load(reply)["ready"])
        tools = self.mcp_tools()
        self.assertIn("markup_create", tools); self.assertEqual(tools["markup_create"]["inputSchema"]["required"], ["review", "markup"])
        self.assertEqual(set(markups.OPS) - set(tools), set(), "an agent connected over MCP has every markup operation")

    def mcp_tools(self):
        import io
        request = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/list")) + "\n"
        with patch("sys.stdin", io.StringIO(request)), patch("sys.stdout", io.StringIO()) as out:
            qc.mcp(f"http://127.0.0.1:{self.port}", "Agent")
        return {t["name"]: t for t in json.loads(out.getvalue())["result"]["tools"]}

    # --- workspace assistant ---------------------------------------------------------------------------------
    def assistant(self):
        self.account = Mock(path=self.root / "browser", generation=1, lock=threading.RLock())
        self.account.status.return_value = {"sharing": True}
        self.session = self.op("assistant_new")["id"]

    def op(self, op, **args): return qc.WORKSPACE_ASSISTANT.endpoint(op, dict(session=getattr(self, "session", ""), **args), self.account, "Reviewer")
    @staticmethod
    def tool(name, args): return {"type": "function_call", "name": name, "call_id": store.newkey(), "arguments": json.dumps(args)}
    @staticmethod
    def answer(): return [{"type": "message", "content": [{"type": "output_text", "text": "Marked the sheet."}]}]

    def turn(self, model, context=None):
        id = store.newkey()
        with patch.object(wa, "model_output", side_effect=model):
            self.op("assistant_send", id=id, model="fixture", effort="high", message="Mark up the sheet", context=context or {"project": "P", "review": "R"})
            worker = next((t for t in threading.enumerate() if t.name == "markzeropdf-turn-" + id), None)
            if worker: self.addCleanup(worker.join, 6)
            for _ in range(400):
                turns = self.op("assistant_get")["turns"]
                if turns and turns[-1]["status"] != "running": return turns[-1]
                time.sleep(.02)
        self.fail("The assistant turn did not finish")

    def test_assistant_draws_one_markup_directly(self):
        self.assistant()
        seen = {}
        def model(account, g, m, e, payload, on_text=None):
            results = [item for item in payload["input"] if item.get("type") == "function_call_output"]
            if not results: return [self.tool("source_read", dict(review="R", id="PLANS", page=1))]
            if len(results) == 1:
                seen["page"] = json.loads(results[0]["output"][0]["text"]); seen["image"] = len(results[0]["output"]) == 2
                return [self.tool("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="cloud", find="curb ramp", comment="")))]
            seen["made"] = json.loads(results[1]["output"][0]["text"])
            return self.answer()
        self.mark(type="rectangle", rect=[.6, .6, .8, .8])
        result = self.turn(model)
        self.assertEqual(result["status"], "applied", result.get("answer"))
        self.assertTrue(seen["image"]); self.assertEqual([m["type"] for m in seen["page"]["markups"]], ["rectangle"])
        saved = self.write("markups_list", review="R")
        self.assertEqual([m["type"] for m in saved], ["rectangle", "cloud"])
        self.assertEqual(saved[1]["id"], seen["made"]["id"], "the drawing keeps the ID the model was shown")
        self.assertTrue(saved[1]["author"].startswith("Assistant · Reviewer"))
        self.assertEqual(result["summary"], [dict(review="R", id=saved[1]["id"], action="markup.create",
                         fields=dict(type="cloud", doc="PLANS", page=1, x=seen["made"]["box"][0] / 2 + seen["made"]["box"][2] / 2, y=result["summary"][0]["fields"]["y"]))])
        self.assertTrue(any(s["op"] == "markup.create" and s["phase"] == "saved" and s["target"]["field"] == "markup" for s in result["steps"]))
        self.assertEqual(result.get("approved_via"), None)

    def test_assistant_batches_wait_for_approval_and_preview_the_sheet(self):
        self.assistant()
        target = self.mark(type="rectangle", rect=[.6, .6, .8, .8])
        def model(account, g, m, e, payload, on_text=None):
            if len(payload["input"]) == 1:
                chosen = json.loads(payload["input"][0]["content"])["selected_records"]["markup"]
                self.assertEqual((chosen["id"], chosen["version"], chosen["type"]), (target["id"], 1, "rectangle"))
                return [self.tool("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="stamp", at=[.2, .8], stamp="reviewed"))),
                        self.tool("markup_update", dict(review="R", id=chosen["id"], version=chosen["version"], changes=dict(color="#00ff00", fill="#00ff00"))),
                        self.tool("export_markup_pdf", dict(review="R", id="PLANS", pins=True))]
            results = [json.loads(item["output"][0]["text"]) for item in payload["input"] if item.get("type") == "function_call_output"]
            self.assertEqual(results[2]["url"], "/markup-pdf/R/PLANS?pins=1")
            return self.answer()
        pending = self.turn(model, dict(project="P", review="R", doc="PLANS", page=1, mode="sheet", markup=target["id"]))
        self.assertEqual(pending["status"], "pending", pending.get("answer"))
        self.assertEqual([(s["action"], s["fields"]["type"]) for s in pending["summary"]], [("markup.create", "stamp"), ("markup.update", "rectangle")])
        self.assertEqual(pending["summary"][1]["fields"]["changed"], ["color", "fill"])
        self.assertEqual(len(self.write("markups_list", review="R")), 1, "nothing is saved while the proposal waits")
        self.assertEqual(self.write("markup_get", review="R", id=target["id"])["color"], "#e02424")
        proof = self.op("assistant_preview", id=pending["id"], index=1)
        self.assertEqual((proof["source"], proof["page"], proof["text"]), ("PLANS", 1, "Rectangle"))
        picture = fitz.Pixmap(base64.b64decode(proof["image"].split(",", 1)[1]))
        shown = picture.pixel(int(.7 * picture.width), int(.7 * picture.height))
        self.assertTrue(shown[0] < 30 and shown[1] > 225 and shown[2] < 30, f"the preview shows the proposed change: {shown}")
        self.assertEqual(len(self.write("markups_list", review="R")), 1)
        applied = self.op("assistant_confirm", id=pending["id"])
        self.assertEqual(applied["status"], "applied")
        saved = self.write("markups_list", review="R")
        self.assertEqual([(m["type"], m["color"]) for m in saved], [("rectangle", "#00ff00"), ("stamp", "#1d4ed8")])
        self.assertEqual(saved[1]["id"], pending["summary"][0]["id"])
        # A proposal that no longer matches the sheet is held rather than half applied.
        def second(account, g, m, e, payload, on_text=None):
            if len(payload["input"]) == 1:
                return [self.tool("markup_delete", dict(review="R", id=saved[0]["id"], version=saved[0]["version"])),
                        self.tool("markup_delete", dict(review="R", id=saved[1]["id"], version=saved[1]["version"]))]
            return self.answer()
        waiting = self.turn(second)
        self.assertEqual(waiting["status"], "pending")
        self.write("markup_update", review="R", id=saved[0]["id"], version=saved[0]["version"], changes=dict(width=5))
        self.assertEqual(self.op("assistant_confirm", id=waiting["id"])["status"], "needs_input")
        self.assertEqual(len(self.write("markups_list", review="R")), 2)

    def test_assistant_adds_an_attached_picture_to_the_stamp_library(self):
        self.assistant()
        attached = self.op("assistant_attach", name="pe-seal.png", content=base64.b64encode(png()).decode())
        def model(account, g, m, e, payload, on_text=None):
            results = [json.loads(item["output"][0]["text"]) for item in payload["input"] if item.get("type") == "function_call_output"]
            if not results: return [self.tool("stamp_add", dict(attachment=attached["id"]))]
            if len(results) == 1: return [self.tool("stamps_list", {})]
            if len(results) == 2:
                self.assertEqual(results[1]["images"][0]["id"], results[0]["id"], "the staged stamp is visible to later steps")
                return [self.tool("markup_create", dict(review="R", markup=dict(doc="PLANS", page=1, type="stamp", at=[.5, .5], stamp=results[0]["id"])))]
            return self.answer()
        result = self.turn(model)
        self.assertEqual(result["status"], "pending", result.get("answer"))
        self.assertEqual(self.write("stamps_list")["images"], [], "the library is unchanged until the batch is approved")
        self.assertEqual(self.op("assistant_confirm", id=result["id"])["status"], "applied")
        library = self.write("stamps_list")["images"]
        self.assertEqual([s["name"] for s in library], ["pe-seal"])
        self.assertEqual(self.write("markups_list", review="R")[0]["stamp"], library[0]["id"])
        self.assertEqual(markups.stamp_file(library[0]["id"])[0], png())

    def test_assistant_sets_a_scale_measures_and_changes_a_group(self):
        self.assistant()
        attached = self.op("assistant_attach", name="site photo.png", content=base64.b64encode(png(120, 60, opaque=True)).decode())
        seen = {}
        def model(account, g, m, e, payload, on_text=None):
            results = [json.loads(item["output"][0]["text"]) for item in payload["input"] if item.get("type") == "function_call_output"]
            if not results: return [self.tool("scale_get", dict(review="R", doc="PLANS", page=1))]
            if len(results) == 1:
                seen["before"] = results[0]["scale"]
                return [self.tool("scale_set", dict(review="R", doc="PLANS", page=1, scale=dict(real=20, unit="ft"))), self.tool("image_add", dict(attachment=attached["id"]))]
            if len(results) == 3:
                return [self.tool("markup_batch", dict(review="R", actions=[
                    {"create": dict(doc="PLANS", page=1, type="dimension", points=[[0, .5], [1, .5]], text="Frontage")},
                    {"create": dict(doc="PLANS", page=1, type="image", image=results[2]["id"], at=[.5, .2])}]))]
            if len(results) == 4:
                seen["group"] = results[3]["results"]
                return [self.tool("measurements_list", dict(review="R"))]
            seen["measured"] = results[4]
            return self.answer()
        result = self.turn(model)
        self.assertEqual(result["status"], "pending", result.get("answer"))
        self.assertIsNone(seen["before"])
        self.assertEqual(seen["group"][0]["measure"]["text"], "340.00 ft", "later steps of a proposal see the scale it proposes")
        self.assertEqual(seen["measured"]["totals"][0]["text"], "340.00 ft")
        self.assertEqual([s["action"] for s in result["summary"]], ["scale.set", "image.add", "markup.create", "markup.create"])
        self.assertEqual((result["summary"][0]["fields"]["scale"], result["summary"][1]["fields"]["name"]), ("1 in = 20 ft", "site photo"))
        self.assertEqual(self.write("markups_list", review="R"), [], "nothing is saved while the proposal waits")
        self.assertIsNone(self.write("scale_get", review="R", doc="PLANS", page=1)["scale"])
        self.assertEqual(self.op("assistant_confirm", id=result["id"])["status"], "applied")
        saved = self.write("markups_list", review="R")
        self.assertEqual([m["id"] for m in saved], [m["id"] for m in seen["group"]], "the saved drawings keep the IDs the model was shown")
        self.assertEqual((saved[0]["measure"]["text"], saved[1]["type"]), ("340.00 ft", "image"))
        self.assertEqual(self.write("stamps_list")["images"], [], "a placed picture does not join the stamp library")
        self.assertEqual(markups.stamp_file(saved[1]["image"])[0], png(120, 60, opaque=True))


if __name__ == "__main__":
    unittest.main()
