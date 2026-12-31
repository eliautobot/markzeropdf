"""Approval boundaries apply to every edit, not just multi-item plans."""
import unittest

import store
import test_studio_assistant as fixture
from test_studio_assistant import tool, text


class ApprovalPolicy(unittest.TestCase):
    setUp = fixture.StudioAssistant.setUp
    svc = fixture.StudioAssistant.svc
    send = fixture.StudioAssistant.send
    op = fixture.StudioAssistant.op

    def record(self):
        return self.svc("comment_get",review="R",id="C")

    def propose(self,*steps,scope="page"):
        return self.send([list(steps),[text()]],scope=scope)

    def edit(self):
        return tool("comment_update",review="R",id="C",version=1,changes={"owner":"Office"})

    def new(self):
        return tool("markup_create",review="R",markup={"type":"rectangle","doc":"D","page":1,"rect":[.2,.3,.4,.6]})

    def test_manual_delete_cancel_then_confirm_and_repeat(self):
        def erase():
            return self.propose(tool("comment_delete",review="R",id="C",version=1),scope="review")
        pending=erase()
        self.assertEqual(pending["status"],"pending",pending)
        self.assertEqual(self.record()["version"],1)
        rejected=self.op("assistant_cancel",id=pending["id"])
        self.assertEqual(rejected["status"],"canceled")
        self.assertEqual(self.op("assistant_confirm",id=pending["id"])["status"],"canceled")
        self.assertEqual(self.record()["version"],1)
        retry=erase()
        self.assertEqual(retry["status"],"pending",retry)
        accepted=self.op("assistant_confirm",id=retry["id"],via="voice")
        self.assertEqual(accepted["status"],"applied")
        self.assertEqual(self.op("assistant_confirm",id=retry["id"]),accepted)
        self.assertEqual([c["id"] for c in self.svc("comments_list",review="R")],["C2"])

    def test_change_to_read_only_prevents_approval(self):
        pending=self.propose(self.edit())
        self.assertEqual(pending["status"],"pending",pending)
        self.op("assistant_approval_set",mode="readonly")
        with self.assertRaises(store.Problem):
            self.op("assistant_confirm",id=pending["id"])
        self.assertEqual(self.record()["owner"],"")
        self.op("assistant_cancel",id=pending["id"])
        self.assertEqual(self.record()["version"],1)

    def test_auto_additions_never_edits_or_mixed_turn(self):
        self.op("assistant_approval_set",mode="auto")
        inserted=self.propose(self.new())
        self.assertEqual(inserted["status"],"applied",inserted)
        self.assertEqual(inserted["approved_via"],"auto")
        self.assertEqual(self.op("assistant_confirm",id=inserted["id"]),inserted)
        before=self.svc("markups_list",review="R")
        self.assertEqual(len(before),1)
        mixed=self.propose(self.new(),self.edit())
        self.assertEqual(mixed["status"],"pending",mixed)
        self.assertEqual(self.record()["owner"],"")
        self.assertEqual(self.svc("markups_list",review="R"),before)
        self.op("assistant_cancel",id=mixed["id"])
        pending=self.propose(self.edit())
        self.assertEqual(pending["status"],"pending",pending)
        self.assertEqual(self.record()["version"],1)
        self.assertEqual(self.op("assistant_confirm",id=pending["id"])["status"],"applied")
        self.assertEqual(self.record()["owner"],"Office")

    def test_auto_additions_do_not_hide_a_delete_in_markup_batch(self):
        added=self.svc("markup_create",review="R",markup={"type":"rectangle","doc":"D","page":1,"rect":[.2,.3,.4,.6]})
        self.op("assistant_approval_set",mode="auto")
        request=tool("markup_batch",review="R",actions=[
            dict(action="delete",id=added["id"],version=added["version"]),
            dict(action="create",markup={"type":"rectangle","doc":"D","page":1,"rect":[.5,.6,.7,.8]})])
        pending=self.propose(request,scope="review")
        self.assertEqual(pending["status"],"pending",pending)
        self.assertEqual([m["id"] for m in self.svc("markups_list",review="R")],[added["id"]])
        self.op("assistant_cancel",id=pending["id"])

    def test_claim_then_delete_needs_confirmation(self):
        self.svc("comment_create",review="R",comment={"id":"T","text":"Duplicate","status":"handoff","ai":True})
        self.ctx["comment"]="T"
        turn=self.propose(tool("work_claim",review="R",id="T"),
                          tool("comment_delete",review="R",id="T",version=1),scope="workspace")
        self.assertEqual(turn["status"],"pending",turn)
        self.assertEqual(self.svc("comment_get",review="R",id="T")["text"],"Duplicate")
        self.op("assistant_cancel",id=turn["id"])
        self.assertEqual(self.svc("comment_get",review="R",id="T")["version"],1)
