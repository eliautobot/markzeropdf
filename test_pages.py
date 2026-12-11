"""Page thumbnails' operations: new order, delete, insert, extract, undo and redo; saving a PDF to a file."""
import base64
import hashlib
import json
from pathlib import Path
import unittest

import pymupdf as fitz

import pages
import qc
import store
import workspace_agent as wa
from test_markups import Workspace


def numbered_pdf(count, label="Sheet"):
    """A PDF whose pages say which they are."""
    with fitz.open() as pdf:
        for n in range(1, count + 1):
            page = pdf.new_page(width=1224, height=792)
            page.insert_text((80, 100), f"{label} {n}", fontsize=22)
        return pdf.tobytes()


def encoded(raw): return base64.b64encode(raw).decode()


def sheets(raw):
    """What each page of a PDF says it is, in order."""
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        return [page.get_text().strip().splitlines()[0] for page in pdf]


class PagesCase(Workspace):
    def setUp(self):
        super().setUp()
        self.write("source_add", review="R", id="SET", name="set.pdf", content=encoded(numbered_pdf(3)))

    def stored(self, doc="SET"):
        s = store.execute("source_get", {"review": "R", "id": doc}, "dashboard", "")
        return s, store.blob_path(s["sha256"]).read_bytes()

    def draw(self, page, **fields):
        return self.write("markup_create", review="R", markup=dict(doc="SET", page=page, type="rectangle", rect=[.1, .1, .2, .2], **fields))

    def where(self):
        """Every record on the pages: markup IDs, scales and comment pins by page."""
        with store.connection() as db:
            marks = {r[0]: r[1] for r in db.execute("SELECT id,page FROM markups WHERE review='R' AND doc='SET'")}
            bodies = {r[0]: json.loads(r[1])["page"] for r in db.execute("SELECT id,body FROM markups WHERE review='R' AND doc='SET'")}
            scales = sorted(r[0] for r in db.execute("SELECT page FROM scales WHERE review='R' AND doc='SET'"))
            pins = {r[0]: (json.loads(r[1])["page"], json.loads(r[1])["x"]) for r in db.execute("SELECT id,body FROM comments WHERE review='R'")}
        self.assertEqual(marks, bodies, "the markup's page column and its record agree")
        return marks, scales, pins

    def test_a_new_order_moves_the_pages_and_everything_on_them(self):
        one, three = self.draw(1), self.draw(3)
        self.write("scale_set", review="R", doc="SET", page=3, scale={"paper": 1, "real": 20, "unit": "ft"})
        pin = self.write("comment_create", review="R", comment={"text": "Check the ramp", "doc": "SET", "page": 2, "x": .5, "y": .5})
        done = self.write("pages_order", review="R", id="SET", order=[3, 1, 2])
        self.assertEqual((done["changed"], done["count"], done["text"]), (True, 3, "Moved page 3 to page 1"))
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 3", "Sheet 1", "Sheet 2"])
        marks, scales, pins = self.where()
        self.assertEqual((marks[one["id"]], marks[three["id"]], scales, pins[pin["id"]]), (2, 1, [1], (3, .5)))
        self.assertEqual(done["undo"], {"edit": done["edit"], "action": "order", "text": "Moved page 3 to page 1"})
        listed = self.write("pages_list", review="R", id="SET")
        self.assertEqual([(p["page"], p["markups"], p["pins"], p["scale"]) for p in listed["pages"]], [(1, 1, 0, True), (2, 1, 0, False), (3, 0, 1, False)])
        log = self.events("source.pages")[-1]
        self.assertEqual((log["entity"], log["changes"]["action"], log["changes"]["moved"]), ("SET", "order", 3))
        # Undo puts it all back, and redo makes the change again.
        back = self.write("pages_undo", review="R", id="SET", edit=done["edit"])
        self.assertEqual((back["text"], back["undo"], back["redo"]["edit"]), ("Undid: Moved page 3 to page 1", None, done["edit"]))
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Sheet 2", "Sheet 3"])
        marks, scales, pins = self.where()
        self.assertEqual((marks[one["id"]], marks[three["id"]], scales, pins[pin["id"]]), (1, 3, [3], (2, .5)))
        self.write("pages_redo", review="R", id="SET")
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 3", "Sheet 1", "Sheet 2"])
        self.assertEqual(self.where()[0][three["id"]], 1)
        # The same order again changes nothing.
        self.assertFalse(self.write("pages_order", review="R", id="SET", order=[1, 2, 3])["changed"])

    def test_orders_that_are_not_a_new_order_are_refused(self):
        for order, word in (([1, 2], "every page"), ([1, 1, 2], "more than once"), ([1, 2, 4], "not a page"), ("1,2,3", "must list"), ([], "must list"), ([1, 2, True], "not a page")):
            self.assertIn(word, self.refused(400, "pages_order", review="R", id="SET", order=order), order)
        self.assertIn("not a PDF", self.refused(400, "pages_order", review="R", id="NOTE", order=[1]))
        self.refused(404, "pages_order", review="R", id="NOPE", order=[1])
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Sheet 2", "Sheet 3"])

    def test_deleting_pages_asks_before_markups_and_pins_go_and_undo_brings_them_back(self):
        kept, gone = self.draw(3), self.draw(2, color="#1d4ed8")
        self.write("scale_set", review="R", doc="SET", page=2, scale={"paper": 1, "real": 40, "unit": "ft"})
        pin = self.write("comment_create", review="R", comment={"text": "Check the ramp", "doc": "SET", "page": 2, "x": .25, "y": .75})
        self.assertIn("1 markup or measurement is drawn on page 2", self.refused(409, "pages_delete", review="R", id="SET", pages=[2]))
        self.assertIn("1 comment is pinned on page 2", self.refused(409, "pages_delete", review="R", id="SET", pages=[2], markups=True))
        self.assertIn("at least one page", self.refused(409, "pages_delete", review="R", id="SET", pages=[1, 2, 3], markups=True, unpin=True))
        self.assertIn("true or false", self.refused(400, "pages_delete", review="R", id="SET", pages=[1], markups="yes"))
        done = self.write("pages_delete", review="R", id="SET", pages=[2], markups=True, unpin=True)
        self.assertEqual((done["count"], done["text"], done["removed"]), (2, "Deleted page 2", {"markups": 1, "scales": 1, "pins": 1}))
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Sheet 3"])
        marks, scales, pins = self.where()
        self.assertEqual((marks, scales, pins[pin["id"]]), ({kept["id"]: 2}, [], (None, None)))
        comment = self.write("comment_get", review="R", id=pin["id"])
        self.assertEqual((comment["doc"], comment["page"], comment["text"], comment["version"]), ("SET", None, "Check the ramp", pin["version"]), "the comment stays, off the sheet")
        self.write("pages_undo", review="R", id="SET")
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Sheet 2", "Sheet 3"])
        marks, scales, pins = self.where()
        self.assertEqual((marks, scales, pins[pin["id"]]), ({kept["id"]: 3, gone["id"]: 2}, [2], (2, .25)))
        back = self.write("markup_get", review="R", id=gone["id"])
        self.assertEqual((back["color"], back["version"]), ("#1d4ed8", 2), "the same markup is back, one version on")
        again = self.write("pages_redo", review="R", id="SET")
        self.assertEqual((again["count"], self.where()[0]), (2, {kept["id"]: 2}))

    def test_inserted_pages_come_from_a_file_or_from_the_workspace_with_their_markups(self):
        first = self.draw(1, color="#15803d")
        self.write("scale_set", review="R", doc="SET", page=1, scale={"paper": 1, "real": 20, "unit": "ft"})
        later = self.draw(2)
        made = self.write("pages_insert", review="R", id="SET", at=2, content=encoded(numbered_pdf(2, "Detail")), name="details.pdf")
        self.assertEqual((made["count"], made["text"]), (5, "Inserted 2 pages from details.pdf before page 2"))
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Detail 1", "Detail 2", "Sheet 2", "Sheet 3"])
        self.assertEqual(self.where()[0][later["id"]], 4, "the pages after the insertion move down")
        # A copy of a page of this PDF, with what is drawn on it, goes at the end.
        copied = self.write("pages_insert", review="R", id="SET", at=6, from_id="SET", pages=[1])
        self.assertEqual((copied["count"], copied["copied"], copied["text"]), (6, 1, "Inserted 1 page from set.pdf at the end"))
        self.assertEqual(sheets(self.stored()[1])[-1], "Sheet 1")
        marks, scales, _ = self.where()
        twin = [i for i, page in marks.items() if page == 6]
        self.assertEqual((len(twin), scales), (1, [1, 6]))
        self.assertNotEqual(twin[0], first["id"])
        self.assertEqual(self.write("markup_get", review="R", id=twin[0])["color"], "#15803d")
        # Pages of a PDF in another review are copied the same way.
        self.write("review_create", id="R2", project="P", name="90 percent")
        self.write("source_add", review="R2", id="OTHER", name="other.pdf", content=encoded(numbered_pdf(4, "Other")))
        self.write("pages_insert", review="R", id="SET", at=1, from_review="R2", from_id="OTHER", pages=[4, 2])
        self.assertEqual(sheets(self.stored()[1])[:3], ["Other 4", "Other 2", "Sheet 1"])
        # Undo takes the copied pages out again, with the markups drawn on them.
        self.write("pages_undo", review="R", id="SET"); self.write("pages_undo", review="R", id="SET")
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Detail 1", "Detail 2", "Sheet 2", "Sheet 3"])
        self.assertNotIn(twin[0], self.where()[0])
        for args, word in ((dict(at=0, content=encoded(numbered_pdf(1))), "at must be"), (dict(at=1), "content, or name"),
                           (dict(at=1, content=encoded(b"not a pdf")), "not a PDF"), (dict(at=1, from_id="SET", pages=[9]), "not a page"),
                           (dict(at=1, from_review="R2"), "Pass from_id")):
            self.assertIn(word, self.refused(400, "pages_insert", review="R", id="SET", **args), args)

    def test_a_new_change_ends_the_redo_and_old_versions_leave_the_store(self):
        original = self.stored()[0]["sha256"]
        moved = self.write("pages_order", review="R", id="SET", order=[2, 1, 3])
        middle = self.stored()[0]["sha256"]
        self.write("pages_undo", review="R", id="SET")
        self.assertIn("is not the page change", self.refused(409, "pages_redo", review="R", id="SET", edit=moved["edit"] + 1))
        self.write("pages_delete", review="R", id="SET", pages=[3])
        self.assertIsNone(self.write("pages_list", review="R", id="SET")["redo"], "the undone order can no longer be made again")
        self.assertIn("no page change of this PDF to redo", self.refused(409, "pages_redo", review="R", id="SET"))
        self.assertFalse(store.blob_path(middle).exists(), "nothing uses the version that only the undone change had")
        self.assertTrue(store.blob_path(original).exists(), "the delete can still be undone back to it")
        # Only the latest page changes can be undone.
        for _ in range(pages.HISTORY + 3):
            self.write("pages_order", review="R", id="SET", order=[2, 1])
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM page_edits WHERE review='R' AND doc='SET'").fetchone()[0], pages.HISTORY)
        self.assertFalse(store.blob_path(original).exists())

    def test_extracted_pages_are_a_new_pdf_with_the_markups(self):
        self.draw(3); self.draw(3); self.draw(1)
        made = self.write("pages_extract", review="R", id="SET", pages=[3, 1])
        raw = base64.b64decode(made["content"])
        self.assertEqual((made["name"], made["pages"], made["markups"], sheets(raw)), ("set - pages 3 and 1.pdf", [3, 1], 3, ["Sheet 3", "Sheet 1"]))
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            self.assertEqual([len(list(page.annots())) for page in pdf], [2, 1])
        bare = self.write("pages_extract", review="R", id="SET", pages=[2], markups=False)
        self.assertEqual((bare["name"], bare["markups"]), ("set - page 2.pdf", 0))
        self.assertEqual(sheets(self.stored()[1]), ["Sheet 1", "Sheet 2", "Sheet 3"], "the source is not changed")
        self.assertEqual(pages.parse_pages("1, 3-4", 5), [1, 3, 4])
        for text in ("2-1", "0", "6", "x", ""):
            with self.assertRaises(store.Problem): pages.parse_pages(text, 5)
        self.assertEqual(pages.page_words([1, 2, 3, 5, 7, 8]), "1-3, 5 and 7-8")

    def test_every_page_change_is_an_operation_for_agents(self):
        for name in pages.OPS:
            self.assertIn(name, qc.OPS); self.assertIn("/api/" + name, qc.openapi()["paths"])
            qc.schema(name)
        self.assertEqual(store.PAGE_EDITS, pages.EDITS); self.assertEqual(store.PAGE_WRITES, pages.WRITES); self.assertEqual(store.PAGE_READS, pages.READS)
        self.assertTrue(pages.WRITES <= store.WRITES); self.assertFalse(pages.READS & store.WRITES)
        self.assertEqual(qc.schema("pages_order")["properties"]["order"]["items"]["minimum"], 1)
        self.assertIn("path", qc.schema("pdf_open")["properties"])
        tools = {t["name"] for t in qc.WORKSPACE_ASSISTANT.tools}
        self.assertTrue({"pages_order", "pages_delete", "pages_insert", "pages_undo", "pages_list"} <= tools)
        self.assertFalse({"pdf_save", "pdf_saved", "pages_extract"} & tools, "the assistant cannot write files on the computer")

    def test_deleting_the_review_or_the_source_forgets_the_page_history(self):
        self.write("pages_order", review="R", id="SET", order=[3, 2, 1])
        self.write("source_remove", review="R", id="SET")
        with store.connection() as db: self.assertEqual(db.execute("SELECT COUNT(*) FROM page_edits").fetchone()[0], 0)
        self.write("source_add", review="R", id="SET", name="set.pdf", content=encoded(numbered_pdf(3)))
        self.write("pages_order", review="R", id="SET", order=[3, 2, 1])
        self.write("review_delete", review="R", contents=True)
        with store.connection() as db: self.assertEqual(db.execute("SELECT COUNT(*) FROM page_edits").fetchone()[0], 0)
        self.assertEqual(list((store.DATA / "files").iterdir()), [], "no file of the review is left")


class SaveCase(Workspace):
    """A PDF opened on its own from a file, then saved."""

    def setUp(self):
        super().setUp()
        self.folder = self.root / "Plans"; self.folder.mkdir()
        self.file = self.folder / "Bridge plans.pdf"; self.original = numbered_pdf(2); self.file.write_bytes(self.original)
        self.opened = self.write("pdf_open", name=self.file.name, content=encoded(self.original), path=str(self.file))
        self.review, self.doc = self.opened["review"], self.opened["source"]

    def save(self, **args): return self.write("pdf_save", review=self.review, id=self.doc, **args)
    def source(self): return store.execute("source_get", {"review": self.review, "id": self.doc}, "dashboard", "")

    def test_save_writes_the_markups_into_the_file_it_came_from(self):
        self.assertEqual(self.source()["path"], str(self.file))
        self.write("markup_create", review=self.review, markup=dict(doc=self.doc, page=2, type="cloud", rect=[.1, .1, .4, .3]))
        self.write("pages_order", review=self.review, id=self.doc, order=[2, 1])
        saved = self.save()
        self.assertEqual((saved["path"], saved["name"], saved["markups"]), (str(self.file), "Bridge plans.pdf", 1))
        raw = self.file.read_bytes()
        self.assertEqual((sheets(raw), hashlib.sha256(raw).hexdigest()), (["Sheet 2", "Sheet 1"], saved["sha256"]))
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            self.assertEqual([len(list(p.annots())) for p in pdf], [1, 0])
        self.assertEqual([p.name for p in self.folder.iterdir()], ["Bridge plans.pdf"], "no temporary file is left beside it")
        self.assertEqual(store.execute("events_list", {"review": self.review, "latest": True, "limit": 1}, "dashboard", "")[0]["action"], "pdf.save")
        # The saved file, and the file as it was first opened, both open this record again.
        again = self.write("pdf_open", name=self.file.name, content=encoded(raw))
        self.assertEqual((again["review"], again["new"]), (self.review, False))
        first = self.write("pdf_open", name="copy.pdf", content=encoded(self.original))
        self.assertEqual(first["review"], self.review)
        # Another program changes the file: saving over it asks first.
        self.file.write_bytes(numbered_pdf(3))
        self.assertIn("changed by another program", self.refused(409, "pdf_save", review=self.review, id=self.doc))
        self.assertEqual(len(sheets(self.file.read_bytes())), 3, "the other program's change is still there")
        self.save(replace=True)
        self.assertEqual(sheets(self.file.read_bytes()), ["Sheet 2", "Sheet 1"])

    def test_save_as_writes_a_new_file_and_later_saves_go_there(self):
        target = self.folder / "Bridge plans - reviewed.pdf"
        saved = self.save(path=str(target))
        self.assertEqual((saved["name"], target.exists(), sheets(self.file.read_bytes())), ("Bridge plans - reviewed.pdf", True, ["Sheet 1", "Sheet 2"]))
        source = self.source()
        self.assertEqual((source["path"], source["name"]), (str(target), "Bridge plans - reviewed.pdf"))
        self.assertEqual(store.execute("catalog", {}, "dashboard", "")["reviews"][-1]["name"], "Bridge plans - reviewed.pdf", "the PDF is called by its new name")
        self.assertIn("already in", self.refused(409, "pdf_save", review=self.review, id=self.doc, path=str(self.file)))
        for path, word in (("relative.pdf", "full path"), (str(self.folder / "notes.txt"), "end in .pdf"), (str(self.root / "missing" / "a.pdf"), "not found")):
            self.assertIn(word, self.refused(404 if word == "not found" else 400, "pdf_save", review=self.review, id=self.doc, path=path))
        self.save()
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), self.source()["known"][-1], "a plain save goes to the new file")

    def test_a_copy_saved_by_the_caller_is_remembered(self):
        _, raw, _ = __import__("markups").export_pdf(self.review, self.doc)
        digest = hashlib.sha256(raw).hexdigest()
        # A copy: the PDF keeps its name and the file it is saved over.
        told = self.write("pdf_saved", review=self.review, id=self.doc, sha256=digest, name="Bridge plans copy.pdf")
        self.assertEqual((told["sha256"], told["name"], told["path"]), (digest, "Bridge plans.pdf", str(self.file)))
        self.assertEqual(self.write("pdf_open", name="Bridge plans copy.pdf", content=encoded(raw))["review"], self.review)
        # A Save As: the PDF lives in the new file now, which only the caller can reach.
        moved = self.write("pdf_saved", review=self.review, id=self.doc, sha256=digest, name="Bridge plans (2).pdf", save_as=True)
        self.assertEqual((moved["name"], moved["path"]), ("Bridge plans (2).pdf", None))
        self.assertIn("does not know which file", self.refused(409, "pdf_save", review=self.review, id=self.doc))
        for args, word in ((dict(sha256="abc"), "64 lowercase"), (dict(sha256=digest, name="x.txt"), "ending in .pdf"), (dict(sha256=digest, save_as=True), "needs name")):
            self.assertIn(word, self.refused(400, "pdf_saved", review=self.review, id=self.doc, **args))

    def test_a_pdf_not_opened_from_a_file_needs_a_place_to_save(self):
        self.assertIn("does not know which file", self.refused(409, "pdf_save", review="R", id="PLANS"))
        self.assertIn("must be the full path", self.refused(400, "pdf_open", name="a.pdf", content=encoded(numbered_pdf(1)), path="a.pdf"))


if __name__ == "__main__":
    unittest.main()
