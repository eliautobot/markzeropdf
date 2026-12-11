"""A PDF opened on its own, without a project: what it is, what it refuses, how it is removed, and how every caller reaches it."""
import base64
import contextlib
import json
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

import pymupdf as fitz

import live_activity as live
import markups
import qc
import review_evidence
import store
import workspace_agent as wa
from test_markups import Workspace, sheet_pdf


def encoded(raw): return base64.b64encode(raw).decode()


class OpenCase(Workspace):
    """The throwaway workspace of the markup tests (project P, review R on a two-sheet PDF), and a three-sheet PDF to open."""

    def setUp(self):
        super().setUp()
        self.pdf = sheet_pdf(3)
        self.digest = store.hashlib.sha256(self.pdf).hexdigest()

    def open(self, name="plans.pdf", raw=None): return self.write("pdf_open", name=name, content=encoded(self.pdf if raw is None else raw))
    def read(self, op, **args): return store.execute(op, args, "dashboard", "")
    def stored(self, digest): return (store.DATA / "files" / digest).exists()
    def rows(self, sql, *args):
        with store.connection() as db: return [tuple(r) for r in db.execute(sql, args)]
    def alone(self): return [r for r in self.read("workspace_overview")["reviews"] if r["project"] is None]


class Opening(OpenCase):
    def test_a_pdf_opens_as_a_review_that_belongs_to_no_project(self):
        made = self.open()
        self.assertEqual({k: made[k] for k in ("name", "pages", "new")}, {"name": "plans.pdf", "pages": 3, "new": True})
        self.assertIn({"id": made["review"], "project": None, "name": "plans.pdf"}, self.read("catalog")["reviews"])
        self.assertEqual(self.read("catalog")["projects"], [{"id": "P", "name": "Bridge"}], "no project was made for it")
        [source] = self.read("sources_list", review=made["review"])
        self.assertEqual((source["id"], source["name"], source["label"], source["sha256"], len(source["pages"])),
                         (made["source"], "plans.pdf", "plans.pdf", self.digest, 3))
        self.assertTrue(self.stored(self.digest))
        [listed] = self.alone()
        self.assertEqual((listed["id"], listed["documents"], listed["pages"], listed["markups"], listed["states"]), (made["review"], 1, 3, 0, {}))
        self.assertTrue(listed["opened"].startswith("20"), listed["opened"])
        in_project = next(r for r in self.read("workspace_overview")["reviews"] if r["id"] == "R")
        self.assertNotIn("opened", in_project); self.assertNotIn("pages", in_project)
        log = [(e["action"], e["actor"]) for e in self.read("events_list", review=made["review"])]
        self.assertEqual(log, [("source.add", "Reviewer"), ("pdf.open", "Reviewer")])

    def test_the_tools_work_on_it_like_on_any_review(self):
        made = self.open()
        review, sheet = made["review"], dict(doc=made["source"], page=2)
        drawn = self.write("markup_create", review=review, markup=dict(sheet, type="rectangle", rect=[.1, .1, .3, .3]))
        self.write("scale_set", review=review, scale={"paper": 1, "real": 20, "unit": "ft"}, **sheet)
        length = self.write("markup_create", review=review, markup=dict(sheet, type="dimension", points=[[.1, .5], [.6, .5]]))
        pinned = self.write("comment_create", review=review, comment=dict(sheet, id="C-1", text="Check the ramp", x=.5, y=.5))
        self.assertEqual(len(self.read("markups_list", review=review, **sheet)), 2)
        self.assertEqual([m["id"] for m in self.read("measurements_list", review=review)["rows"]], [length["id"]])
        self.assertEqual(self.read("comment_get", review=review, id="C-1")["text"], "Check the ramp")
        self.assertEqual(review_evidence.find_text(review=review, id=made["source"], query="CURB")["matches"][0]["page"], 1)
        packet = review_evidence.context(review=review, id=pinned["id"])
        self.assertEqual((packet["project"], packet["project_info"], packet["review_name"], packet["sources"][0]["pages"]), (None, {}, "plans.pdf", 3))
        self.assertEqual(self.read("review_sync", review=review)["docs"][0]["id"], made["source"])
        renamed = self.write("review_update", review=review, version=1, name="Plans, marked", details={"lead": "E. Reviewer"})
        self.assertEqual((renamed["name"], renamed["details"]), ("Plans, marked", {"lead": "E. Reviewer"}))
        self.assertEqual(self.alone()[0]["markups"], 2)
        self.assertEqual(drawn["doc"], made["source"])
        # The copy with the markups in it, which is how they leave MarkZeroPDF: the opened file itself is never written.
        name, marked, _ = markups.export_pdf(review, made["source"])
        self.assertTrue(name.lower().endswith(".pdf") and "plans" in name, name)
        with fitz.open(stream=marked, filetype="pdf") as pdf:
            self.assertEqual((len(pdf), len(list(pdf[1].annots()))), (3, 2))
        self.assertEqual((store.DATA / "files" / self.digest).read_bytes(), self.pdf)
        self.assertTrue(qc.output(self.read("comments_list", review=review), "xlsx").startswith(b"PK"))

    def test_the_same_pdf_opened_again_is_the_same_record_with_what_was_drawn(self):
        first = self.open()
        self.write("markup_create", review=first["review"], markup=dict(doc=first["source"], page=1, type="rectangle", rect=[.1, .1, .3, .3]))
        before, kept = self.alone()[0]["opened"], len(list((store.DATA / "files").iterdir()))
        time.sleep(.01)
        again = self.open()
        self.assertEqual(again, dict(first, new=False))
        self.assertEqual(len(self.alone()), 1)
        self.assertEqual(len(self.read("markups_list", review=first["review"], doc=first["source"], page=1)), 1)
        self.assertGreater(self.alone()[0]["opened"], before, "the list shows the one opened last at the top")
        self.assertEqual([e["changes"]["new"] for e in self.read("events_list", review=first["review"]) if e["action"] == "pdf.open"], [True, False])
        self.assertEqual(len(list((store.DATA / "files").iterdir())), kept, "its bytes are kept once")

    def test_a_renamed_file_keeps_its_record_and_shows_its_new_name(self):
        first = self.open("plans rev A.pdf")
        again = self.open("C:\\Users\\someone\\Desktop\\plans FINAL.pdf" if sys.platform == "win32" else "plans FINAL.pdf")
        self.assertEqual((again["review"], again["source"], again["name"], again["new"]), (first["review"], first["source"], "plans FINAL.pdf", False))
        self.assertEqual(self.alone()[0]["name"], "plans FINAL.pdf")
        [source] = self.read("sources_list", review=first["review"])
        self.assertEqual((source["name"], source["label"], source["sha256"]), ("plans FINAL.pdf", "plans FINAL.pdf", self.digest))
        self.assertEqual(self.read("events_list", review=first["review"])[-1]["changes"]["renamed_from"], "plans rev A.pdf")

    def test_a_name_given_here_is_kept_when_the_file_is_renamed(self):
        first = self.open("plans rev A.pdf")
        self.write("review_update", review=first["review"], version=1, name="Bridge plans, my copy", details={})
        self.assertEqual(self.open("plans rev A.pdf")["name"], "Bridge plans, my copy", "opened again under the same file name")
        again = self.open("plans rev B.pdf")
        self.assertEqual((again["review"], again["name"], again["new"]), (first["review"], "Bridge plans, my copy", False))
        self.assertEqual(self.alone()[0]["name"], "Bridge plans, my copy")
        [source] = self.read("sources_list", review=first["review"])
        self.assertEqual((source["name"], source["label"]), ("plans rev B.pdf", "plans rev B.pdf"), "the PDF itself is listed under its file name")
        self.assertEqual([e["changes"].get("renamed_from") for e in self.read("events_list", review=first["review"]) if e["action"] == "pdf.open"],
                         [None, None, "plans rev A.pdf"])

    def test_the_caller_may_choose_the_id_of_a_new_one(self):
        made = self.write("pdf_open", name="plans.pdf", content=encoded(self.pdf), id="DETAIL-1")
        self.assertEqual((made["review"], made["new"]), ("DETAIL-1", True))
        self.assertEqual(self.write("pdf_open", name="plans.pdf", content=encoded(self.pdf), id="OTHER")["review"], "DETAIL-1", "it is open already, under the ID it has")
        self.assertIn("already belongs to another review", self.refused(409, "pdf_open", name="other.pdf", content=encoded(sheet_pdf(4)), id="R"))
        self.refused(400, "pdf_open", name="other.pdf", content=encoded(sheet_pdf(4)), id="not an id")
        self.assertEqual([r["id"] for r in self.alone()], ["DETAIL-1"])

    def test_another_pdf_with_the_same_name_is_another_record(self):
        first, second = self.open(), self.open(raw=sheet_pdf(4))
        self.assertNotEqual(first["review"], second["review"])
        self.assertEqual(sorted((r["name"], r["pages"]) for r in self.alone()), [("plans.pdf", 3), ("plans.pdf", 4)])
        opened = {r["id"]: r["opened"] for r in self.alone()}
        self.assertGreaterEqual(opened[second["review"]], opened[first["review"]], "the screen lists the one opened last first")

    def test_the_same_pdf_inside_a_project_is_a_different_thing(self):
        in_review = (store.DATA / "files" / self.read("source_get", review="R", id="PLANS")["sha256"]).read_bytes()
        made = self.open("plans.pdf", in_review)
        self.assertTrue(made["new"]); self.assertNotEqual(made["review"], "R")
        self.assertEqual(len(self.read("sources_list", review="R")), 2, "the review in the project is as it was")
        self.write("review_delete", review=made["review"])
        self.assertTrue(self.stored(self.read("source_get", review="R", id="PLANS")["sha256"]), "the review in the project still uses the file")

    def test_what_cannot_be_opened_is_refused_in_plain_words(self):
        self.assertEqual(self.refused(400, "pdf_open", name="notes.txt", content=encoded(b"Just a note")), "notes.txt is not a PDF.")
        self.assertEqual(self.refused(400, "pdf_open", name="fake.pdf", content=encoded(b"PK\x03\x04 not really")), "fake.pdf is not a PDF.")
        self.assertIn("could not be read", self.refused(400, "pdf_open", name="broken.pdf", content=encoded(b"%PDF-1.7\nthis is not one")))
        self.assertEqual(self.refused(400, "pdf_open", name="plans.pdf", content="not base64!"), "Invalid base64 file content")
        self.assertEqual(self.refused(400, "pdf_open", name="  ", content=encoded(self.pdf)), "Invalid name")
        with fitz.open(stream=self.pdf, filetype="pdf") as pdf:
            locked = pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
        self.assertEqual(self.refused(400, "pdf_open", name="locked.pdf", content=encoded(locked)), "This PDF is protected with a password. Remove the password, then try again.")
        with self.assertRaises(store.Problem): store.execute("pdf_open", dict(name="plans.pdf", content=encoded(self.pdf)), "api", "")       # nobody to name in the log
        self.assertEqual(self.alone(), []); self.assertFalse(self.stored(self.digest), "nothing was kept of what was refused")


class Limits(OpenCase):
    def test_it_holds_that_one_pdf(self):
        made = self.open()
        self.assertIn("opened on its own", self.refused(409, "source_add", review=made["review"], name="more.pdf", content=encoded(sheet_pdf(1))))
        self.assertIn("review_delete", self.refused(409, "source_remove", review=made["review"], id=made["source"]))
        self.assertEqual(len(self.read("sources_list", review=made["review"])), 1)

    def test_comments_are_not_carried_into_or_out_of_it(self):
        one, other = self.open(), self.open(raw=sheet_pdf(4))
        self.write("comment_create", review=one["review"], comment={"id": "C-1", "text": "Open item"})
        for target, source in ((other["review"], one["review"]), ("R", one["review"]), (one["review"], "R")):
            self.assertEqual(self.refused(400, "carry_forward", review=target, from_review=source), "Choose two reviews in the same project.")

    def test_a_review_in_a_project_is_still_made_with_review_create(self):
        self.refused(400, "review_create", name="No project")
        with self.assertRaises(sqlite3.IntegrityError): self.write("review_create", name="Unknown project", project="NOPE")
        self.assertEqual(self.alone(), [])


class Removing(OpenCase):
    def test_an_untouched_pdf_goes_without_a_second_question(self):
        made = self.open()
        gone = self.write("review_delete", review=made["review"])
        self.assertEqual(gone, {"id": made["review"], "name": "plans.pdf", "project": None, "deleted": True, "sources": 1, "comments": 0, "markups": 0})
        self.assertEqual(self.alone(), []); self.assertFalse(self.stored(self.digest), "the copy MarkZeroPDF kept is gone")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM events WHERE review=?", made["review"]), [(0,)])
        self.assertEqual(self.rows("SELECT entity,action,json_extract(changes,'$.project') FROM events WHERE action='review.delete'"), [(made["review"], "review.delete", None)])

    def test_one_that_was_marked_up_asks_first(self):
        made = self.open()
        self.write("markup_create", review=made["review"], markup=dict(doc=made["source"], page=1, type="rectangle", rect=[.1, .1, .3, .3]))
        self.write("comment_create", review=made["review"], comment={"id": "C-1", "text": "One"})
        self.write("comment_create", review=made["review"], comment={"id": "C-2", "text": "Two"})
        self.assertEqual(self.refused(409, "review_delete", review=made["review"]),
                         "This PDF holds 2 comments and 1 markup. Pass contents=true to delete them with the PDF. This cannot be undone.")
        self.assertEqual(len(self.alone()), 1)
        self.assertEqual(self.write("review_delete", review=made["review"], contents=True)["markups"], 1)
        self.assertEqual(self.alone(), [])
        again = self.open()
        self.assertTrue(again["new"]); self.assertEqual(self.read("markups_list", review=again["review"], doc=again["source"], page=1), [], "opened afresh, it starts clean")

    def test_a_project_is_deleted_without_touching_the_pdfs_outside_it(self):
        made = self.open()
        self.write("project_delete", id="P", contents=True)
        self.assertEqual(self.read("catalog"), {"projects": [], "reviews": [{"id": made["review"], "project": None, "name": "plans.pdf"}]})
        self.assertTrue(self.stored(self.digest))


class EveryCaller(OpenCase):
    """The same operation for the screen, REST, the command line, MCP and the built-in assistant."""

    def test_it_is_listed_for_agents_and_explained_to_the_assistant(self):
        self.assertIn("pdf_open", qc.OPS); self.assertIn("pdf_open", store.WRITES)
        spec = qc.schema("pdf_open")
        self.assertEqual((spec["required"], set(spec["properties"]), spec["additionalProperties"]), (["name", "content"], {"name", "content", "id", "path"}, False))
        for words in ("without a project", "review_delete", "The same PDF opened again"): self.assertIn(words, qc.OPS["pdf_open"][0])
        self.assertIn("project is null", qc.OPS["catalog"][0]); self.assertIn("project is null", qc.OPS["workspace_overview"][0])
        path = qc.openapi()["paths"]["/api/pdf_open"]["post"]
        self.assertTrue(next(h for h in path["parameters"] if h["name"] == "X-Actor")["required"])
        tool = next(t for t in qc.WORKSPACE_ASSISTANT.tools if t["name"] == "pdf_open")
        self.assertEqual((set(tool["parameters"]["properties"]), tool["parameters"]["required"]), ({"name", "attachment"}, ["attachment"]))
        self.assertIn("pdf_open with its attachment ID", wa.GUIDE); self.assertIn("project is null", wa.GUIDE)

    def serve(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        feed = patch.object(live, "feed", live.Feed()); feed.start(); self.addCleanup(feed.stop)
        return f"http://127.0.0.1:{server.server_port}"

    def test_over_http_with_the_viewers_told(self):
        address = self.serve()
        def call(op, body, expect, actor="Roadway QA"):
            headers = {"Content-Type": "application/json", "X-Client": "api"} | ({"X-Actor": actor} if actor else {})
            request = urllib.request.Request(f"{address}/api/{op}", data=json.dumps(body).encode(), headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=30) as reply: status, result = reply.status, json.load(reply)
            except urllib.error.HTTPError as error:
                with error: status, result = error.code, json.load(error)
            self.assertEqual(status, expect, result)
            return result
        call("pdf_open", {"name": "plans.pdf", "content": encoded(self.pdf)}, 400, actor="")
        call("pdf_open", {"name": "plans.pdf", "content": encoded(self.pdf), "project": "P"}, 400)
        self.assertEqual(call("pdf_open", {"name": "notes.txt", "content": encoded(b"A note")}, 400)["error"], "notes.txt is not a PDF.")
        made = call("pdf_open", {"name": "plans.pdf", "content": encoded(self.pdf)}, 200)
        self.assertEqual(self.alone()[0]["id"], made["review"])
        saved = [(e["op"], e["target"]) for e in live.feed.items if e["phase"] == "saved"]
        self.assertEqual(saved, [("pdf_open", {"review": made["review"], "doc": made["source"], "page": 1})])
        with urllib.request.urlopen(address + "/identity", timeout=30) as reply: self.assertEqual(json.load(reply)["file_limit"], qc.FILE_LIMIT)
        with urllib.request.urlopen(f"{address}/?pdf={made['review']}", timeout=30) as reply:
            self.assertIn(b"<title>MarkZeroPDF</title>", reply.read(), "the address that names a PDF serves the app")
        self.assertLess(qc.FILE_LIMIT * 4 // 3 + 4096, qc.UPLOAD_LIMIT, "a file of the largest size still fits in its request")

    def test_from_the_command_line_as_the_windows_app_uses_it(self):
        address = self.serve()
        folder = self.root / "desk"; folder.mkdir()
        (folder / "Roadway plans (60%).pdf").write_bytes(self.pdf); (folder / "notes.txt").write_bytes(b"A note")
        def run(*words):
            return subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(qc.__file__).resolve()), "open", *words, "--url", address, "--actor", "Reviewer"],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=str(self.root))
        shown = run(str(folder / "Roadway plans (60%).pdf"), "--address")
        [listed] = self.alone()
        self.assertEqual((shown.returncode, shown.stdout, shown.stderr), (0, f"{address}/?pdf={listed['id']}\n", ""))
        self.assertEqual(listed["name"], "Roadway plans (60%).pdf")
        # A file opened from Windows is the person's own doing: the log names it, and it is not announced as an agent's step.
        self.assertEqual(self.rows("SELECT action,actor,client FROM events WHERE review=? ORDER BY seq", listed["id"]),
                         [("source.add", "Reviewer", "open"), ("pdf.open", "Reviewer", "open")])
        self.assertEqual(list(live.feed.items), [], "the windows that are open stay on what they show")
        told = run(str(folder / "Roadway plans (60%).pdf"))
        self.assertEqual(told.returncode, 0, told.stderr)
        self.assertEqual(json.loads(told.stdout), {"review": listed["id"], "source": self.digest[:16], "name": "Roadway plans (60%).pdf", "pages": 3,
                                                   "new": False, "address": f"{address}/?pdf={listed['id']}"})
        for words, message in (((str(folder / "notes.txt"),), "notes.txt is not a PDF."), ((str(folder / "missing.pdf"),), "missing.pdf was not found.")):
            failed = run(*words, "--address")
            self.assertEqual((failed.returncode, failed.stdout), (1, ""), failed.stderr)
            self.assertIn(message, failed.stderr)
        self.assertEqual(len(self.alone()), 1)
        with patch.object(qc, "FILE_LIMIT", 1000), self.assertRaises(store.Problem) as too_large:
            qc.open_file(address, folder / "Roadway plans (60%).pdf", "Reviewer")
        self.assertIn("opens PDFs of up to", str(too_large.exception))


class Assistant(OpenCase):
    """The built-in assistant opens a PDF that was attached to the chat."""

    def setUp(self):
        super().setUp()
        self.account = Mock(path=self.root / "browser", generation=1, lock=threading.RLock())
        self.account.status.return_value = {"sharing": True}
        self.session = self.op("assistant_new")["id"]

    def op(self, op, **args):
        return qc.WORKSPACE_ASSISTANT.endpoint(op, dict(session=getattr(self, "session", ""), **args), self.account, "Reviewer")

    def run_turn(self, model, message):
        id = store.newkey()
        with patch.object(wa, "model_output", side_effect=model):
            self.op("assistant_send", id=id, model="fixture", effort="high", message=message, context={"project": "P", "review": "R"})
            worker = next((t for t in threading.enumerate() if t.name == "markzeropdf-turn-" + id), None)
            if worker: self.addCleanup(worker.join, 6)
            for _ in range(400):
                turns = self.op("assistant_get")["turns"]
                if turns and turns[-1]["status"] != "running": return turns[-1]
                time.sleep(.02)
        self.fail("The assistant's turn did not finish")

    @staticmethod
    def call(name, args): return {"type": "function_call", "name": name, "call_id": store.newkey(), "arguments": json.dumps(args)}
    @staticmethod
    def results(payload): return [json.loads(item["output"][0]["text"]) for item in payload["input"] if item.get("type") == "function_call_output"]

    def test_an_attached_pdf_is_opened_on_its_own_and_drawn_on(self):
        attached = self.op("assistant_attach", name="detail sheet.pdf", content=encoded(self.pdf))
        seen = []
        def model(account, generation, name, effort, payload, on_text=None):
            results = self.results(payload)
            if not results: return [self.call("pdf_open", {"attachment": attached["id"]})]
            if len(results) == 1:
                seen.append(results[0])
                return [self.call("markup_create", {"review": results[0]["review"], "markup": {"doc": results[0]["source"], "page": 1, "type": "cloud", "rect": [.1, .1, .4, .3]}})]
            return [{"type": "message", "content": [{"type": "output_text", "text": "Opened and clouded."}]}]
        turn = self.run_turn(model, "Open the attached PDF by itself and cloud the title")
        self.assertEqual({k: seen[0][k] for k in ("name", "pages", "new")}, {"name": "detail sheet.pdf", "pages": 3, "new": True})
        self.assertEqual(turn["status"], "pending", "two changes in a chat that asks first")
        self.assertEqual([(e["action"], e["fields"].get("name") or e["fields"].get("type")) for e in turn["summary"]],
                         [("pdf.open", "detail sheet.pdf"), ("markup.create", "cloud")], "the reviewer is shown one line for the PDF, not two")
        self.assertEqual(self.alone(), [], "nothing is saved before the yes")
        self.assertFalse(self.stored(self.digest))
        self.assertIn(("pdf_open", "preview", "Open PDF"), [(s["op"], s["phase"], s["label"].split(" · ")[0]) for s in turn["steps"]])
        applied = self.op("assistant_confirm", id=turn["id"], via="button")
        self.assertEqual(applied["status"], "applied")
        [listed] = self.alone()
        self.assertEqual((listed["name"], listed["markups"], listed["pages"]), ("detail sheet.pdf", 1, 3))
        self.assertTrue(self.stored(self.digest))


class EarlierWorkspace(OpenCase):
    """A workspace made before PDFs could be opened on their own required a project for every review."""

    def as_it_was(self):
        """Put the workspace back in the shape it had: the rule on the reviews table, and the version that went with it."""
        with contextlib.closing(sqlite3.connect(store.DATA / "reviews.sqlite3")) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE reviews_old(id TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES projects(id),name TEXT NOT NULL)")
                db.execute("INSERT INTO reviews_old(rowid,id,project,name) SELECT rowid,id,project,name FROM reviews")
                db.execute("DROP TABLE reviews")
                db.execute("ALTER TABLE reviews_old RENAME TO reviews")
            db.execute("PRAGMA user_version=3")
            db.commit()

    def required(self):
        return self.rows("SELECT \"notnull\" FROM pragma_table_info('reviews') WHERE name='project'")[0][0]

    def test_it_is_brought_forward_with_everything_in_place(self):
        self.write("review_create", id="A-first", project="P", name="30 percent")
        self.write("project_create", id="Q", name="Culvert")
        self.write("review_create", id="Q1", project="Q", name="Final")
        self.write("comment_create", review="R", comment={"id": "C-1", "text": "Check the ramp", "doc": "PLANS", "page": 1, "x": .5, "y": .5})
        self.mark(type="rectangle", rect=[.1, .1, .3, .3])
        self.scale({"paper": 1, "real": 20, "unit": "ft"})
        before = (self.read("workspace_overview"), self.read("review_sync", review="R"), self.read("events_list", review="R", limit=1000))
        self.as_it_was()
        self.assertEqual(self.required(), 1)
        with self.assertRaises(sqlite3.IntegrityError): self.open()            # what the earlier version would have said

        store.initialize()
        self.assertEqual(self.required(), 0)
        self.assertEqual(self.rows("PRAGMA user_version"), [(store.DATA_VERSION,)])
        self.assertEqual((self.read("workspace_overview"), self.read("review_sync", review="R"), self.read("events_list", review="R", limit=1000)), before)
        self.assertEqual([r["id"] for r in self.read("catalog")["reviews"]], ["R", "A-first", "Q1"], "in the order they were made")
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])
        with store.connection(True) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("DELETE FROM reviews WHERE id='R'")                    # the tables that name a review still hold on to it
        made = self.open()
        self.assertEqual(self.alone()[0]["id"], made["review"])
        self.write("markup_create", review=made["review"], markup=dict(doc=made["source"], page=1, type="rectangle", rect=[.1, .1, .3, .3]))
        self.write("review_delete", review="Q1"); self.write("project_delete", id="Q")
        store.initialize()                                                     # opening it again changes nothing
        self.assertEqual([r["id"] for r in self.read("catalog")["reviews"]], ["R", "A-first", made["review"]])

    def test_a_new_workspace_starts_at_the_current_version(self):
        self.assertEqual((store.DATA_VERSION, self.required()), (4, 0))
        self.assertEqual(self.rows("PRAGMA user_version"), [(4,)])


if __name__ == "__main__":
    unittest.main()
