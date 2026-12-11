"""The arrangement of the screen's tool modules, and taking a source out of a review."""
import base64
import copy
import json
import re
import unittest

import layout
import qc
import store
from test_markups import Workspace, png


def script_value(text, name):
    """A constant of a browser script, read as data. It must be a plain literal: lists, objects, text and numbers."""
    found = re.search(r"\bconst " + name + r" = (\{.*?\}|\[.*?\]);\n", text, re.S)
    literal = re.sub(r"([{,]\s*)(\w+):", r'\1"\2":', found.group(1)).replace("'", '"')
    return json.loads(re.sub(r",\s*([\]}])", r"\1", literal))


class ScreenCase(unittest.TestCase):
    def test_the_screen_and_the_service_name_the_same_modules(self):
        text = (store.ASSETS / "modules.js").read_text(encoding="utf-8")
        seen = [(m["id"], m["title"], bool(m.get("sheet"))) for m in script_value(text, "MODULES")]
        self.assertEqual(seen, [(i, title, sheet) for i, title, holds, sheet in layout.MODULES])
        self.assertEqual(script_value(text, "DEFAULT"), layout.DEFAULT, "one default arrangement")
        self.assertIn(f"const MIN_SIDE = {layout.MIN_SIDE}, MAX_SIDE = {layout.MAX_SIDE},", text)
        # On a phone the same modules stack in one fixed order.
        phone = script_value(text, "PHONE")
        placed = [i for area in layout.ROWS for row in phone[area] for i in row] + [i for area in layout.SIDES for i in phone[area]]
        self.assertEqual(sorted(placed), sorted(layout.IDS))


class LayoutCase(Workspace):
    def get(self): return store.execute("layout_get", {}, "mcp", "Agent")
    def set(self, **changes): return self.write("layout_set", **changes)
    def where(self, module, saved=None):
        """The dock a module is in, or float."""
        saved = saved or self.get()
        for area in layout.ROWS:
            for number, row in enumerate(saved["areas"][area], 1):
                if module in row: return (area, number, row.index(module) + 1)
        for area in layout.SIDES:
            if module in saved["areas"][area]: return (area, saved["areas"][area].index(module) + 1)
        return ("float", saved["floating"][module]["x"], saved["floating"][module]["y"])

    def test_a_new_workspace_starts_with_the_default_arrangement(self):
        saved = self.get()
        self.assertEqual(saved["revision"], 0)
        self.assertEqual({k: saved[k] for k in layout.DEFAULT}, layout.DEFAULT)
        self.assertEqual([m["id"] for m in saved["modules"]], list(layout.IDS))
        self.assertEqual({m["id"] for m in saved["modules"] if not m["sheet_only"]}, {"project", "filters"}, "these two serve every view")
        placed = [i for row in saved["areas"]["top"] + saved["areas"]["bottom"] for i in row] + saved["areas"]["left"] + saved["areas"]["right"] + list(saved["floating"])
        self.assertEqual(sorted(placed), sorted(layout.IDS), "every module has exactly one place")
        self.assertEqual(layout.clean(copy.deepcopy(layout.DEFAULT)), layout.DEFAULT, "the default is already in standard form")
        with store.connection() as db: self.assertEqual(layout.revision(db), 0)

    def test_one_module_moves_to_a_dock_a_row_or_floats(self):
        saved = self.set(module="measure", to="left")
        self.assertEqual((saved["revision"], saved["areas"]["left"]), (1, ["project", "filters", "pages", "measure"]))
        self.assertEqual(saved["areas"]["top"], [["markup", "pdf"]], "it left the row it was in")
        self.assertEqual(self.set(module="measure", to="left", position=1)["areas"]["left"], ["measure", "project", "filters", "pages"])
        self.assertEqual(self.where("measure", self.set(module="measure", to="top", row=1, position=2)), ("top", 1, 2))
        self.assertEqual(self.get()["areas"]["top"][0], ["markup", "measure", "pdf"])
        self.assertEqual(self.where("measure", self.set(module="measure", to="bottom", row=1)), ("bottom", 1, 3), "without a position it goes last in the row")
        self.assertEqual(self.where("measure", self.set(module="measure", to="top")), ("top", 2, 1), "without a row it starts a new one")
        self.assertEqual(self.where("comments", self.set(module="comments", to="bottom", row=9)), ("bottom", 2, 1), "a row past the last is a new row")
        self.assertEqual(self.where("markup", self.set(module="markup", to="top", row=2, position=1)), ("top", 2, 1), "the row it names is the row the caller saw, its own included")
        floated = self.set(module="sheet", to="float", x=.4, y=.25)
        self.assertEqual(self.where("sheet", floated), ("float", .4, .25))
        self.assertNotIn("sheet", [i for area in layout.ROWS for row in floated["areas"][area] for i in row])
        self.assertEqual(self.where("sheet", self.set(module="sheet", to="float", x=.5)), ("float", .5, .25), "a floating module keeps the coordinate that was not given")
        self.assertEqual(self.where("sheet", self.set(module="sheet", to="right")), ("right", 1))
        self.assertNotIn("sheet", self.get()["floating"])
        self.assertEqual(self.get()["revision"], 10, "every saved change counts once")
        with store.connection() as db: self.assertEqual(layout.revision(db), 10)

    def test_modules_are_hidden_collapsed_and_locked_by_list(self):
        saved = self.set(hidden=["measure"], collapsed=["filters", "pdf"])
        self.assertEqual((saved["hidden"], saved["collapsed"], saved["locked"]), (["measure"], ["pdf", "filters"], []))
        self.assertEqual(saved["areas"], layout.DEFAULT["areas"], "a hidden module keeps its place")
        saved = self.set(hidden=[])
        self.assertEqual((saved["hidden"], saved["collapsed"]), ([], ["pdf", "filters"]), "what is not passed stays as it is")
        self.assertEqual(self.set(locked=["markup", "markup"])["locked"], ["markup"])
        self.assertIn("locked in place", self.refused(409, "layout_set", module="markup", to="left"))
        self.assertEqual(self.where("markup"), ("top", 1, 1))
        self.assertEqual(self.where("sheet", self.set(module="sheet", to="top", row=1)), ("top", 1, 4), "others may still join a locked module")
        self.set(locked=[])
        self.assertEqual(self.where("markup", self.set(module="markup", to="left")), ("left", 4))
        self.assertEqual(self.set(sizes={"left": 320})["sizes"], {"left": 320, "right": 300})
        self.assertEqual(self.set(sizes={"right": 9999, "left": 10})["sizes"], {"left": layout.MIN_SIDE, "right": layout.MAX_SIDE}, "a width is kept within what a screen can show")

    def test_the_whole_arrangement_can_be_replaced(self):
        saved = self.set(areas={"top": [["markup", "measure"], []], "bottom": [["sheet", "pdf"]], "left": [], "right": ["filters", "project"]}, floating={"comments": {"x": .1, "y": .9}})
        self.assertEqual(saved["areas"], {"top": [["markup", "measure"]], "bottom": [["sheet", "pdf"]], "left": ["pages"], "right": ["filters", "project"]},
                         "an empty row is dropped, and the module it left out has its default dock")
        self.assertEqual(saved["floating"], {"comments": {"x": .1, "y": .9}})
        # A module left out returns to its default dock, and one named twice stays where it was named first.
        saved = self.set(areas={"top": [["markup", "pdf"], ["pdf", "sheet"]], "bottom": [], "left": ["project", "markup"], "right": []})
        self.assertEqual(saved["areas"]["top"], [["markup", "pdf"], ["sheet"], ["measure"]])
        self.assertEqual(saved["areas"]["left"], ["project", "filters", "pages"])
        self.assertEqual(saved["floating"], {"comments": {"x": .1, "y": .9}}, "modules that were floating and were not given a dock stay afloat")
        saved = self.set(areas={"top": [["comments"]], "bottom": [], "left": [], "right": []})
        self.assertEqual(saved["floating"], {}, "a module given a dock stops floating")
        self.assertEqual(self.where("comments", saved), ("top", 1, 1))
        saved = self.set(floating={"filters": {"x": 0, "y": 1}})
        self.assertEqual((self.where("filters", saved), saved["areas"]["left"]), (("float", 0.0, 1.0), ["project", "pages"]), "a module told to float leaves its dock")
        reset = self.write("layout_reset")
        self.assertEqual({k: reset[k] for k in layout.DEFAULT}, layout.DEFAULT)
        self.assertEqual(reset["revision"], saved["revision"] + 1)

    def test_mistakes_are_refused_and_nothing_is_saved(self):
        for changes, word in (
                (dict(module="ruler", to="left"), "Unknown module"), (dict(module="measure"), "where the module goes"), (dict(to="left"), "Name the module"),
                (dict(module="measure", to="middle"), "to must be one of"), (dict(module="measure", to="top", row=0), "counts from 1"),
                (dict(module="measure", to="left", position=True), "counts from 1"), (dict(module="measure", to="float", x=1.5), "from 0 to 1"),
                (dict(module="measure", to="left", areas=layout.DEFAULT["areas"]), "not both"), (dict(hidden="measure"), "list of module IDs"),
                (dict(hidden=["nothing"]), "Unknown module"), (dict(areas={"middle": []}), "top, bottom, left and right"), (dict(areas={"top": ["pdf"]}), "list of module IDs"),
                (dict(areas={"top": "pdf"}), "list of rows"), (dict(floating={"pdf": [0, 0]}), "x and y"), (dict(floating={"pdf": {"x": "a", "y": 0}}), "from 0 to 1"),
                (dict(sizes={"top": 100}), "left and right"), (dict(sizes={"left": "wide"}), "number of pixels"), (dict(sizes=[300]), "left and right")):
            self.assertIn(word, self.refused(400, "layout_set", **changes), changes)
        self.assertEqual(self.get()["revision"], 0)
        with self.assertRaises(store.Problem): store.execute("layout_set", {"hidden": ["measure"]}, "api", "")      # a change needs a name for the record, like every other
        # A layout saved by a version with other modules does not stop this one from opening.
        with store.connection(True) as db: db.execute("INSERT INTO settings VALUES('layout',4,?)", (json.dumps({"areas": {"top": [["timeline"]]}}),))
        saved = self.get()
        self.assertEqual((saved["revision"], saved["areas"]), (4, layout.DEFAULT["areas"]))

    def test_every_caller_can_arrange_the_screen_and_windows_hear_of_it(self):
        for name in ("layout_get", "layout_set", "layout_reset", "source_remove"):
            self.assertIn(name, qc.OPS); self.assertIn("/api/" + name, qc.openapi()["paths"])
        self.assertEqual({n for n in layout.OPS if n in store.WRITES}, {"layout_set", "layout_reset"})
        spec = qc.schema("layout_set")
        self.assertEqual(spec["required"], [])
        self.assertEqual(spec["properties"]["module"]["enum"], list(layout.IDS)); self.assertEqual(spec["properties"]["to"]["enum"], list(layout.PLACES))
        self.assertEqual(set(spec["properties"]["areas"]["properties"]), set(layout.AREAS))
        self.assertEqual(spec["properties"]["hidden"]["items"]["enum"], list(layout.IDS))
        self.assertEqual(qc.schema("markup_order")["properties"]["to"]["enum"], ["front", "forward", "backward", "back"], "the other use of to keeps its own choices")
        # The layout belongs to the workspace, so it needs no review, and an open review hears of a change either way it asks.
        seq = self.write("review_sync", review="R")["seq"]
        self.assertEqual(store.execute("review_sync", {"review": "R"}, "dashboard", "")["layout"], 0)
        self.set(hidden=["measure"])
        self.assertEqual(store.execute("review_sync", {"review": "R", "after": seq}, "dashboard", "")["layout"], 1)
        self.assertEqual(store.execute("review_sync", {"review": "R"}, "dashboard", "")["layout"], 1)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE action LIKE 'layout%'").fetchone()[0], 0, "arranging the screen is not a review record")


class SourceRemovalCase(Workspace):
    def sources(self, review="R"): return [s["id"] for s in store.execute("sources_list", {"review": review}, "dashboard", "")]
    def stored(self, digest): return (store.DATA / "files" / digest).exists()

    def test_a_source_nothing_depends_on_is_removed_with_its_file(self):
        note = store.execute("source_get", {"review": "R", "id": "NOTE"}, "dashboard", "")
        self.assertTrue(self.stored(note["sha256"]))
        gone = self.write("source_remove", review="R", id="NOTE")
        self.assertEqual(gone, {"id": "NOTE", "name": "note.md", "label": "note.md", "removed": True, "markups": 0})
        self.assertEqual(self.sources(), ["PLANS"])
        self.assertFalse(self.stored(note["sha256"]), "its bytes left the workspace")
        self.refused(404, "source_get", review="R", id="NOTE"); self.refused(404, "source_remove", review="R", id="NOTE")
        log = store.execute("events_list", {"review": "R", "latest": True, "limit": 1}, "dashboard", "")[0]
        self.assertEqual((log["action"], log["entity"], log["actor"], log["changes"]["name"]), ("source.remove", "NOTE", "Reviewer", "note.md"))
        # The same file can be added again afterwards.
        self.write("source_add", review="R", id="NOTE", name="note.md", content=base64.b64encode(b"A note").decode())
        self.assertTrue(self.stored(note["sha256"]))

    def test_comments_keep_their_source_and_markups_go_only_when_asked(self):
        plans = store.execute("source_get", {"review": "R", "id": "PLANS"}, "dashboard", "")
        pin = self.write("comment_create", review="R", comment={"text": "Check the ramp", "doc": "PLANS", "page": 1, "x": .5, "y": .5})
        self.mark(type="rectangle", rect=[.1, .1, .3, .3]); self.mark(type="dimension", points=[[.1, .5], [.4, .5]])
        self.scale({"paper": 1, "real": 20, "unit": "ft"})
        self.assertIn("1 comment is on this source", self.refused(409, "source_remove", review="R", id="PLANS", markups=True))
        self.write("comment_update", review="R", id=pin["id"], version=pin["version"], changes={"doc": "", "page": None, "x": None, "y": None})
        self.assertIn("2 markups are drawn on this source", self.refused(409, "source_remove", review="R", id="PLANS"))
        self.assertIn("markups=true", self.refused(409, "source_remove", review="R", id="PLANS", markups=False))
        self.assertEqual(self.sources(), ["PLANS", "NOTE"]); self.assertTrue(self.stored(plans["sha256"]))
        gone = self.write("source_remove", review="R", id="PLANS", markups=True)
        self.assertEqual((gone["removed"], gone["markups"]), (True, 2))
        self.assertEqual(self.sources(), ["NOTE"]); self.assertFalse(self.stored(plans["sha256"]))
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM markups WHERE review='R'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scales WHERE review='R'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM removed_files").fetchone()[0], 0)
        self.assertEqual(store.execute("comment_get", {"review": "R", "id": pin["id"]}, "dashboard", "")["text"], "Check the ramp", "the comment is still in the review")

    def test_a_file_another_record_still_uses_stays_in_the_store(self):
        self.write("review_create", id="R2", project="P", name="90 percent")
        shared = base64.b64encode(b"The same letter").decode()
        first = self.write("source_add", review="R", id="LETTER", name="letter.txt", content=shared)
        self.write("source_add", review="R2", id="LETTER", name="letter.txt", content=shared)
        self.write("source_remove", review="R", id="LETTER")
        self.assertTrue(self.stored(first["sha256"]), "the other review still opens it")
        self.assertEqual(self.sources("R2"), ["LETTER"])
        self.write("source_remove", review="R2", id="LETTER")
        self.assertFalse(self.stored(first["sha256"]))
        # A picture in the stamp library shares the store. A source with the same bytes leaves it in place.
        seal = base64.b64encode(png()).decode()
        stamp = self.write("stamp_add", name="seal.png", content=seal)
        picture = self.write("source_add", review="R", id="SEAL", name="seal.png", content=seal)
        self.write("source_remove", review="R", id="SEAL")
        self.assertTrue(self.stored(picture["sha256"]))
        self.assertTrue(any(s["id"] == stamp["id"] for s in self.write("stamps_list")["images"]))

    def test_a_removal_that_is_taken_back_keeps_the_file(self):
        note = store.execute("source_get", {"review": "R", "id": "NOTE"}, "dashboard", "")
        with self.assertRaises(RuntimeError), store.connection(True) as db, store.share_transaction(db):
            # An assistant stages its changes in one transaction and saves them only once they are approved.
            self.write("source_remove", review="R", id="NOTE")
            self.assertEqual(self.sources(), ["PLANS"])
            self.assertTrue(self.stored(note["sha256"]), "nothing is deleted while the change can still be cancelled")
            raise RuntimeError("cancelled")
        self.assertEqual(self.sources(), ["PLANS", "NOTE"]); self.assertTrue(self.stored(note["sha256"]))
        with store.connection(True) as db, store.share_transaction(db): self.write("source_remove", review="R", id="NOTE")
        self.assertEqual(self.sources(), ["PLANS"])
        store.initialize()                                   # the next start clears what an approved change left behind
        self.assertFalse(self.stored(note["sha256"]))


if __name__ == "__main__":
    unittest.main()
