"""Deleting a project or a review: what is refused, what goes with it, and what is left alone."""
import base64
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

import live_activity as live
import qc
import store
import workspace_agent as wa
from test_markups import Workspace, png


class DeletionCase(Workspace):
    """The throwaway workspace of the markup tests, project P with review R, with a pinned comment and a drawing."""

    def setUp(self):
        super().setUp()
        self.write("comment_create", review="R", comment={"id": "C-1", "text": "Check the ramp", "doc": "PLANS", "page": 1, "x": .5, "y": .5})
        self.mark(type="rectangle", rect=[.1, .1, .3, .3])
        self.plans = self.read("source_get", review="R", id="PLANS")["sha256"]
        self.note = self.read("source_get", review="R", id="NOTE")["sha256"]

    def read(self, op, **args): return store.execute(op, args, "dashboard", "")
    def stored(self, digest): return (store.DATA / "files" / digest).exists()
    def rows(self, sql, *args):
        with store.connection() as db: return [tuple(r) for r in db.execute(sql, args)]
    def count(self, sql, *args): return self.rows(sql, *args)[0][0]

    def fill(self):
        """Give review R a row in every table that names a review, and leave an agent at work on a hand-off."""
        self.scale({"paper": 1, "real": 20, "unit": "ft"})
        moved = self.write("comment_create", review="R", comment={"id": "C-2", "text": "Renumbered"})
        self.write("comment_renumber", review="R", id="C-2", version=moved["version"], new_id="C-9")       # leaves its old number as an alias
        dropped = self.write("comment_create", review="R", comment={"id": "C-3", "text": "Deleted"})
        self.write("comment_delete", review="R", id="C-3", version=dropped["version"])                      # leaves its number reserved
        self.write("comment_create", review="R", comment={"id": "H-1", "text": "Check the note", "status": "handoff", "ai": True})
        self.write("chat_post", review="R", id="H-1", message="Use the 2024 index.")
        claim = store.execute("work_claim", {"review": "R", "id": "H-1"}, "mcp", "Agent")
        store.execute("chat_list", {"review": "R", "id": "H-1", "token": claim["token"]}, "mcp", "Agent")  # a receipt for that message
        self.write("review_update", review="R", version=1, details={"stage": "60%"})
        self.write("pages_order", review="R", id="PLANS", order=[2, 1])                                    # a page change that can be undone
        return claim["token"]

    def neighbours(self):
        """A second review in the same project, on the same PDF, and another project."""
        pdf = base64.b64encode((store.DATA / "files" / self.plans).read_bytes()).decode()
        self.write("review_create", id="R2", project="P", name="90 percent", details={"stage": "90%"})
        self.write("source_add", review="R2", id="PLANS", name="plans.pdf", content=pdf)
        self.write("comment_create", review="R2", comment={"id": "C-1", "text": "Other review", "doc": "PLANS", "page": 1, "x": .2, "y": .2})
        self.write("markup_create", review="R2", markup={"doc": "PLANS", "page": 1, "type": "rectangle", "rect": [.5, .5, .6, .6]})
        self.write("scale_set", review="R2", doc="PLANS", page=1, scale={"paper": 1, "real": 40, "unit": "ft"})
        self.write("project_create", id="Q", name="Culvert", details={"number": "Q-1"})
        self.write("review_create", id="Q1", project="Q", name="Final")
        self.write("comment_create", review="Q1", comment={"id": "C-1", "text": "Other project"})

    def everything(self, review):
        """All that a review shows a reader: records, drawings, scale, hand-offs and history."""
        return dict(sync=self.read("review_sync", review=review), drawn=self.read("markups_list", review=review),
                    history=self.read("events_list", review=review, limit=1000), work=self.read("work_list", review=review))


class Refusals(DeletionCase):
    def test_what_holds_records_is_deleted_only_when_the_caller_says_so(self):
        said = self.refused(409, "review_delete", review="R")
        self.assertEqual(said, "This review holds 2 sources, 1 comment and 1 markup. Pass contents=true to delete them with the review. This cannot be undone.")
        self.assertIn("This project holds 1 review, 2 sources, 1 comment and 1 markup.", self.refused(409, "project_delete", id="P"))
        self.assertIn("contents=true", self.refused(409, "project_delete", id="P", contents=False))
        for wrong in ("true", 1, None):
            self.assertEqual(self.refused(400, "project_delete", id="P", contents=wrong), "contents must be true or false.")
            self.assertEqual(self.refused(400, "review_delete", review="R", contents=wrong), "contents must be true or false.")
        # No refusal took anything away.
        self.assertEqual(self.read("catalog"), {"projects": [{"id": "P", "name": "Bridge"}], "reviews": [{"id": "R", "project": "P", "name": "60 percent"}]})
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R")], ["C-1"])
        self.assertEqual(len(self.read("markups_list", review="R")), 1)
        self.assertTrue(self.stored(self.plans) and self.stored(self.note))
        self.assertEqual(self.count("SELECT COUNT(*) FROM events WHERE action LIKE '%.delete'"), 0)

    def test_a_project_with_only_an_empty_review_still_asks(self):
        self.write("project_create", id="E", name="Started by mistake")
        self.write("review_create", id="E1", project="E", name="Draft")
        self.assertEqual(self.refused(409, "project_delete", id="E"),
                         "This project holds 1 review. Pass contents=true to delete it with the project. This cannot be undone.")
        self.assertEqual(self.write("project_delete", id="E", contents=True)["reviews"], 1)

    def test_what_is_empty_is_deleted_directly(self):
        self.write("project_create", id="E", name="Started by mistake", details={"number": "X-1"})
        self.write("review_create", id="E1", project="E", name="Draft", details={"stage": "30%"})
        self.assertEqual(self.write("review_delete", review="E1"),
                         {"id": "E1", "name": "Draft", "project": "E", "deleted": True, "sources": 0, "comments": 0, "markups": 0})
        self.assertEqual(self.write("project_delete", id="E"),
                         {"id": "E", "name": "Started by mistake", "deleted": True, "reviews": 0, "sources": 0, "comments": 0, "markups": 0})
        self.assertEqual([p["id"] for p in self.read("catalog")["projects"]], ["P"])
        self.assertEqual(self.count("SELECT COUNT(*) FROM project_details WHERE id IN ('E','E1')"), 0)

    def test_what_is_not_there_is_reported(self):
        self.assertEqual(self.refused(404, "project_delete", id="NOPE", contents=True), "Project not found")
        self.assertEqual(self.refused(404, "review_delete", review="NOPE", contents=True), "Review not found")
        self.refused(400, "project_delete", id="not an id")
        self.write("project_delete", id="P", contents=True)
        self.refused(404, "project_delete", id="P"); self.refused(404, "review_delete", review="R")
        for op in ("review_sync", "comments_list", "sources_list", "markups_list", "events_list"): self.refused(404, op, review="R")

    def test_a_hand_off_someone_is_working_on_keeps_its_review_and_project(self):
        token = self.fill()
        for said in (self.refused(409, "review_delete", review="R", contents=True), self.refused(409, "project_delete", id="P", contents=True)):
            self.assertIn("Agent is working on the hand-off for comment H-1 in 60 percent right now.", said)
        self.assertEqual(len(self.read("comments_list", review="R")), 3)
        store.execute("work_release", {"review": "R", "id": "H-1", "token": token}, "mcp", "Agent")
        self.assertTrue(self.write("project_delete", id="P", contents=True)["deleted"])

    def test_the_writer_is_named(self):
        with self.assertRaises(store.Problem) as nameless: store.execute("project_delete", {"id": "P", "contents": True}, "api", "")
        self.assertEqual(nameless.exception.status, 400)
        self.assertEqual(len(self.read("catalog")["projects"]), 1)


class WhatGoes(DeletionCase):
    def test_nothing_of_a_deleted_review_is_left_and_its_neighbours_are_untouched(self):
        self.fill(); self.neighbours()
        with store.connection(True) as db: db.execute("UPDATE work_claims SET expires=0")      # the agent stopped; its lease ran out
        tables = [name for (name,) in self.rows("SELECT name FROM sqlite_master WHERE type='table'")
                  if any(column[1] == "review" for column in self.rows(f"PRAGMA table_info({name})"))]
        self.assertEqual(set(tables), {"sources", "comments", "comment_aliases", "deleted_comment_ids", "events", "work_claims", "markups", "scales", "page_edits"},
                         "a new table that names a review needs a line in store.erase_review and a row from fill()")
        for name in tables:
            self.assertGreater(self.count(f"SELECT COUNT(*) FROM {name} WHERE review='R'"), 0, name + " has something to lose")
        self.assertGreater(self.count("SELECT COUNT(*) FROM chat_delivery"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM project_details WHERE kind='review' AND id='R'"), 1)
        before = {review: self.everything(review) for review in ("R2", "Q1")}
        overview = lambda: [r for r in self.read("workspace_overview")["reviews"] if r["id"] != "R"]
        listed = overview()

        gone = self.write("review_delete", review="R", contents=True)
        self.assertEqual(gone, {"id": "R", "name": "60 percent", "project": "P", "deleted": True, "sources": 2, "comments": 3, "markups": 1})
        for name in tables: self.assertEqual(self.count(f"SELECT COUNT(*) FROM {name} WHERE review='R'"), 0, name)
        self.assertEqual(self.count("SELECT COUNT(*) FROM reviews WHERE id='R'"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM chat_delivery"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM project_details WHERE kind='review' AND id='R'"), 0)
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])
        self.assertEqual({review: self.everything(review) for review in ("R2", "Q1")}, before)
        self.assertEqual(overview(), listed)
        self.assertEqual(self.read("catalog")["projects"], [{"id": "P", "name": "Bridge"}, {"id": "Q", "name": "Culvert"}])

    def test_a_project_goes_with_all_its_reviews_and_leaves_the_others(self):
        self.neighbours()
        before = self.everything("Q1")
        gone = self.write("project_delete", id="P", contents=True)
        self.assertEqual(gone, {"id": "P", "name": "Bridge", "deleted": True, "reviews": 2, "sources": 3, "comments": 2, "markups": 2})
        self.assertEqual(self.read("catalog"), {"projects": [{"id": "Q", "name": "Culvert"}], "reviews": [{"id": "Q1", "project": "Q", "name": "Final"}]})
        for name in ("sources", "comments", "markups", "scales", "events"):
            self.assertEqual(self.count(f"SELECT COUNT(*) FROM {name} WHERE review IN ('R','R2')"), 0, name)
        self.assertEqual(self.rows("SELECT kind,id FROM project_details ORDER BY id"), [("project", "Q")])
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])
        self.assertEqual(self.everything("Q1"), before)
        self.assertEqual([p["id"] for p in self.read("workspace_overview")["projects"]], ["Q"])

    def test_a_failure_part_way_leaves_the_whole_project_in_place(self):
        self.neighbours()
        before = {review: self.everything(review) for review in ("R", "R2")}
        calls = []
        def fail_on_the_second(db, review):
            calls.append(review)
            if len(calls) == 2: raise store.Problem("The disk is full.", 507)
            return erase(db, review)
        erase = store.erase_review
        with patch.object(store, "erase_review", fail_on_the_second):
            self.refused(507, "project_delete", id="P", contents=True)
        self.assertEqual(calls, ["R", "R2"])
        self.assertEqual({review: self.everything(review) for review in ("R", "R2")}, before)
        self.assertTrue(self.stored(self.plans) and self.stored(self.note))
        self.assertEqual(self.count("SELECT COUNT(*) FROM removed_files"), 0)

    def test_files_go_once_no_review_or_stamp_uses_them(self):
        self.neighbours()
        seal = base64.b64encode(png()).decode()
        self.write("stamp_add", name="seal.png", content=seal)
        picture = self.write("source_add", review="R", id="SEAL", name="seal.png", content=seal)["sha256"]
        self.write("review_delete", review="R", contents=True)
        self.assertFalse(self.stored(self.note), "only the deleted review had the note")
        self.assertTrue(self.stored(self.plans), "the other review still opens the same PDF")
        self.assertTrue(self.stored(picture), "the stamp library still draws the same picture")
        self.assertEqual(self.count("SELECT COUNT(*) FROM removed_files"), 0)
        self.write("project_delete", id="P", contents=True)
        self.assertFalse(self.stored(self.plans))
        self.assertTrue(self.stored(picture))

    def test_a_new_review_with_the_same_id_starts_clean(self):
        self.fill()
        with store.connection(True) as db: db.execute("UPDATE work_claims SET expires=0")
        self.write("review_delete", review="R", contents=True)
        self.write("review_create", id="R", project="P", name="Second try")
        self.assertEqual([e["action"] for e in self.read("events_list", review="R")], ["review.create"])
        fresh = self.read("review_sync", review="R")
        self.assertEqual((fresh["docs"], fresh["rows"], fresh["work"], fresh["aliases"]), ([], [], [], {}))
        self.assertEqual(self.read("workspace_overview")["reviews"][0]["details"], {}, "the old stage is not shown for the new review")
        # A number the old review had retired is free, and a comment given the old hand-off's number has no old chat.
        self.assertEqual(self.write("comment_create", review="R", comment={"id": "C-3", "text": "Free again"})["id"], "C-3")
        self.write("comment_create", review="R", comment={"id": "H-1", "text": "New hand-off", "status": "handoff", "ai": True})
        self.assertEqual(self.read("chat_list", review="R", id="H-1"), [])
        self.assertEqual(self.refused(404, "comment_get", review="R", id="C-2"), "Comment not found", "the old alias leads nowhere")

    def test_the_workspace_log_says_what_was_deleted_and_by_whom(self):
        self.neighbours()
        self.write("project_update", id="P", version=1, details={"client": "County"})
        self.write("review_delete", review="R2", contents=True)
        self.write("project_delete", id="P", contents=True)
        log = [(entity, action, actor, json.loads(changes)) for entity, action, actor, changes in
               self.rows("SELECT entity,action,actor,changes FROM events WHERE review='' AND action LIKE '%.delete' ORDER BY seq")]
        self.assertEqual(log, [
            ("R2", "review.delete", "Reviewer", {"name": "90 percent", "project": "P", "sources": 1, "comments": 1, "markups": 1}),
            ("P", "project.delete", "Reviewer", {"name": "Bridge", "reviews": 1, "sources": 2, "comments": 1, "markups": 1, "deleted_reviews": [{"id": "R", "name": "60 percent"}]})])
        # The project's own entries held its details. They are gone; the other project's are not.
        self.assertEqual(self.rows("SELECT entity,action FROM events WHERE review='' AND action LIKE 'project.%' AND action<>'project.delete'"),
                         [("Q", "project.create"), ("Q", "project.update")])


class EveryCaller(DeletionCase):
    """The same two operations for the screen, REST, the command line, MCP and the built-in assistant."""

    def test_both_are_listed_as_writes_with_their_one_option(self):
        for name, required in (("project_delete", ["id"]), ("review_delete", ["review"])):
            self.assertIn(name, qc.OPS); self.assertIn(name, store.WRITES); self.assertIn(name, store.FILE_REMOVALS)
            spec = qc.schema(name)
            self.assertEqual((spec["required"], set(spec["properties"]), spec["additionalProperties"]), (required, set(required) | {"contents"}, False))
            self.assertEqual(spec["properties"]["contents"]["type"], "boolean")
            self.assertIn("agreed to lose", spec["properties"]["contents"]["description"])
            self.assertIn("cannot be undone", qc.OPS[name][0])
            path = qc.openapi()["paths"]["/api/" + name]["post"]
            self.assertTrue(next(h for h in path["parameters"] if h["name"] == "X-Actor")["required"])
            tool = next(t for t in qc.WORKSPACE_ASSISTANT.tools if t["name"] == name)
            self.assertEqual(set(tool["parameters"]["properties"]), set(required) | {"contents"})
        self.assertIn("project_delete or review_delete", wa.GUIDE); self.assertIn("for approval first", wa.GUIDE)

    def test_over_http_with_the_viewers_told(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        feed = patch.object(live, "feed", live.Feed()); feed.start(); self.addCleanup(feed.stop)
        def call(op, body, expect, actor="Roadway QA"):
            headers = {"Content-Type": "application/json", "X-Client": "api"} | ({"X-Actor": actor} if actor else {})
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/api/{op}", data=json.dumps(body).encode(), headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=30) as reply: status, result = reply.status, json.load(reply)
            except urllib.error.HTTPError as error:
                with error: status, result = error.code, json.load(error)
            self.assertEqual(status, expect, result)
            return result
        self.neighbours()
        self.assertIn("contents=true", call("review_delete", {"review": "R2"}, 409)["error"])
        call("review_delete", {"review": "R2", "contents": True}, 400, actor="")
        call("review_delete", {"review": "R2", "contents": True, "also": 1}, 400)
        self.assertEqual(call("review_delete", {"review": "R2", "contents": True}, 200)["deleted"], True)
        self.assertEqual(call("project_delete", {"id": "P", "contents": True}, 200)["reviews"], 1)
        self.assertEqual(call("catalog", {}, 200)["projects"], [{"id": "Q", "name": "Culvert"}])
        saved = [(e["op"], e["target"]) for e in live.feed.items if e["phase"] == "saved"]
        self.assertEqual(saved, [("review_delete", {"review": "R2", "mode": "projects"}), ("project_delete", {"project": "P", "mode": "projects"})])
        failed = [e["op"] for e in live.feed.items if e["phase"] == "failed"]
        self.assertEqual(failed, ["review_delete", "review_delete"], "the refusal for want of contents=true and the nameless attempt were shown as failed")


class Assistant(DeletionCase):
    """The built-in assistant proposes a deletion. Only the reviewer's yes carries it out."""

    def setUp(self):
        super().setUp()
        self.account = Mock(path=self.root / "browser", generation=1, lock=threading.RLock())
        self.account.status.return_value = {"sharing": True}
        self.session = self.op("assistant_new")["id"]

    def op(self, op, **args):
        return qc.WORKSPACE_ASSISTANT.endpoint(op, dict(session=getattr(self, "session", ""), **args), self.account, "Reviewer")

    def run_turn(self, model, message="Delete the Bridge project"):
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
    def answer(text="Ready to delete."): return [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
    @staticmethod
    def results(payload): return [json.loads(item["output"][0]["text"]) for item in payload["input"] if item.get("type") == "function_call_output"]

    def deleting(self, op, args, seen):
        """A model that asks to delete, is told what would be lost, and then says so."""
        def model(account, generation, name, effort, payload, on_text=None):
            results = self.results(payload)
            if not results: return [self.call(op, args)]
            if len(results) == 1:
                seen.append(results[0])
                return [self.call(op, dict(args, contents=True))]
            seen.append(results[1])
            return self.answer()
        return model

    def test_one_deletion_waits_for_a_yes_even_where_one_change_is_saved_directly(self):
        seen = []
        turn = self.run_turn(self.deleting("project_delete", {"id": "P"}, seen))
        self.assertIn("This project holds 1 review, 2 sources, 1 comment and 1 markup.", seen[0]["error"])
        self.assertEqual(seen[1], {"id": "P", "name": "Bridge", "deleted": True, "reviews": 1, "sources": 2, "comments": 1, "markups": 1})
        self.assertEqual((turn["status"], turn["approval_question"]), ("pending", wa.APPROVAL_QUESTION))
        self.assertEqual(turn["summary"], [{"review": "", "id": "P", "action": "project.delete", "fields":
                         {"name": "Bridge", "reviews": 1, "sources": 2, "comments": 1, "markups": 1, "deleted_reviews": [{"id": "R", "name": "60 percent"}]}}])
        # The proposal changed nothing: the records, the files and the log are as they were.
        self.assertEqual(len(self.read("catalog")["projects"]), 1)
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R")], ["C-1"])
        self.assertTrue(self.stored(self.plans) and self.stored(self.note))
        self.assertEqual(self.count("SELECT COUNT(*) FROM events WHERE action LIKE '%.delete'"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM removed_files"), 0)
        steps = [(s["op"], s["phase"], s["label"]) for s in turn["steps"] if s["op"] == "project_delete"]
        self.assertEqual(steps, [("project_delete", "working", "Delete project"), ("project_delete", "failed", "Delete project"),
                                 ("project_delete", "working", "Delete project"), ("project_delete", "preview", "Delete project")])

        applied = self.op("assistant_confirm", id=turn["id"], via="button")
        self.assertEqual((applied["status"], applied["approved_via"]), ("applied", "button"))
        self.assertEqual(self.read("catalog"), {"projects": [], "reviews": []})
        self.assertFalse(self.stored(self.plans) or self.stored(self.note), "the files went as soon as the deletion was approved")
        self.assertEqual(self.rows("SELECT entity,action,actor FROM events WHERE action LIKE '%.delete'"),
                         [("P", "project.delete", "Assistant · Reviewer · " + self.session[:8])])
        self.assertIn(("project.delete", "saved", "Delete project"), [(s["op"], s["phase"], s["label"]) for s in applied["steps"]])

    def test_automatic_saving_does_not_cover_a_deletion(self):
        self.op("assistant_approval_set", approval_mode="auto")
        turn = self.run_turn(self.deleting("review_delete", {"review": "R"}, []), "Delete the 60 percent review")
        self.assertEqual((turn["status"], turn["approval_question"]), ("pending", wa.APPROVAL_QUESTION))
        self.assertNotIn("approved_via", turn)
        self.assertEqual(turn["summary"], [{"review": "", "id": "R", "action": "review.delete", "fields":
                         {"name": "60 percent", "project": "P", "sources": 2, "comments": 1, "markups": 1}}])
        self.assertEqual(len(self.read("catalog")["reviews"]), 1)
        canceled = self.op("assistant_cancel", id=turn["id"], via="voice")
        self.assertEqual((canceled["status"], canceled["canceled_via"]), ("canceled", "voice"))
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R")], ["C-1"])
        self.assertTrue(self.stored(self.plans))

    def test_a_proposal_is_held_when_the_records_changed_before_the_yes(self):
        turn = self.run_turn(self.deleting("review_delete", {"review": "R"}, []))
        self.write("comment_create", review="R", comment={"id": "C-2", "text": "Added while the proposal waited"})
        held = self.op("assistant_confirm", id=turn["id"])
        self.assertEqual(held["status"], "needs_input")
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R")], ["C-1", "C-2"])

    def test_what_the_same_turn_proposed_inside_the_deleted_review_goes_with_it(self):
        # "Move this comment to the 90 percent review, then delete the 60 percent one."
        self.neighbours()
        seen = []
        def model(account, generation, name, effort, payload, on_text=None):
            results = self.results(payload)
            if not results:
                return [self.call("comment_create", {"review": "R2", "comment": {"id": "C-5", "text": "Check the ramp"}}),
                        self.call("comment_delete", {"review": "R", "id": "C-1", "version": 1}),
                        self.call("review_delete", {"review": "R", "contents": True})]
            seen.extend(results)
            return self.answer("The comment is in the 90 percent review and the 60 percent review is ready to delete.")
        turn = self.run_turn(model, "Move the comment to the 90 percent review, then delete the 60 percent review")
        self.assertEqual([r.get("error") for r in seen], [None, None, None])
        self.assertEqual((seen[2]["comments"], turn["status"]), (0, "pending"))
        self.assertEqual([(e["review"], e["id"], e["action"]) for e in turn["summary"]], [("R2", "C-5", "comment.create"), ("", "R", "review.delete")])
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R")], ["C-1"], "nothing is saved before the yes")
        applied = self.op("assistant_confirm", id=turn["id"])
        self.assertEqual((applied["status"], applied["summary"]), ("applied", turn["summary"]))
        self.assertEqual([r["id"] for r in self.read("catalog")["reviews"]], ["R2", "Q1"])
        self.assertEqual([r["id"] for r in self.read("comments_list", review="R2")], ["C-1", "C-5"])
        self.assertEqual(self.count("SELECT COUNT(*) FROM events WHERE review='R'"), 0)

    def test_a_project_made_and_deleted_in_one_turn_leaves_no_proposal_behind(self):
        def model(account, generation, name, effort, payload, on_text=None):
            if not self.results(payload):
                return [self.call("project_create", {"id": "T", "name": "Trial", "details": {"number": "T-1"}}),
                        self.call("review_create", {"id": "T1", "project": "T", "name": "Draft"}),
                        self.call("project_delete", {"id": "T", "contents": True})]
            return self.answer("Nothing is left of the trial project.")
        turn = self.run_turn(model, "Try creating a project, then delete it again")
        self.assertEqual([(e["id"], e["action"]) for e in turn["summary"]], [("T", "project.delete")])
        self.assertEqual(turn["status"], "pending")
        self.op("assistant_confirm", id=turn["id"])
        self.assertEqual([p["id"] for p in self.read("catalog")["projects"]], ["P"])


if __name__ == "__main__":
    unittest.main()
