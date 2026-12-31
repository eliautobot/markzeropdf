"""User-controlled undo for approved and connected changes."""
import base64
import unittest

import store
import test_studio_assistant as fixture
from test_markups import Workspace
from test_studio_interop import initial
from test_studio_assistant import tool, text
from test_studio_actions import plan


class OwnerUndo(unittest.TestCase):
    setUp=fixture.StudioAssistant.setUp
    op=fixture.StudioAssistant.op
    svc=fixture.StudioAssistant.svc
    send=fixture.StudioAssistant.send

    def create(self,x):
        return tool("markup_create",review="R",markup=dict(doc="D",page=1,type="rectangle",rect=[x,.2,x+.1,.4]))

    def apply(self, steps, selected=None):
        turn=self.send([steps,[text()]])
        self.assertEqual(turn["status"],"pending",turn)
        result=self.op("assistant_confirm",id=turn["id"],selected=selected)
        self.assertEqual(result["status"],"applied",result)
        self.assertTrue(result.get("can_undo"),result)
        self.assertNotIn("_undo",result)
        return result

    def test_partial_then_undo_and_retry(self):
        result=self.apply([self.create(.2),self.create(.4)],[1])
        self.assertEqual(len(self.svc("markups_list",review="R")),1)
        undo=self.op("assistant_undo",id=result["id"])
        self.assertFalse(undo["can_undo"])
        self.assertTrue(undo["undone_at"])
        self.assertEqual(self.svc("markups_list",review="R"),[])
        self.assertEqual(self.op("assistant_undo",id=result["id"]),undo)
        self.assertEqual(self.op("assistant_confirm",id=result["id"]),undo)
        self.assertEqual(self.svc("markups_list",review="R"),[])

    def test_update_undo_is_new_version_not_overwrite(self):
        result=self.apply([self.create(.5),tool("comment_update",review="R",id="C",version=1,changes={"owner":"Rita"})])
        self.assertEqual(self.svc("comment_get",review="R",id="C")["owner"],"Rita")
        self.op("assistant_undo",id=result["id"])
        c=self.svc("comment_get",review="R",id="C")
        self.assertEqual((c["owner"],c["version"],c["notes"]),("",3,"PRIVATE-OWNER"))
        self.assertFalse(self.svc("markups_list",review="R"))

    def test_a_later_change_or_read_only_blocks_all(self):
        self.op("assistant_approval_set",mode="auto")
        result=self.send([[self.create(.1),self.create(.6)],[text()]])
        self.assertTrue(result["can_undo"])
        self.op("assistant_approval_set",mode="readonly")
        with self.assertRaises(store.Problem) as e:self.op("assistant_undo",id=result["id"])
        self.assertEqual(e.exception.status,403)
        self.op("assistant_approval_set",mode="manual")
        self.svc("comment_update",review="R",id="C",version=1,changes={"owner":"Human"})
        with self.assertRaises(store.Problem) as e:self.op("assistant_undo",id=result["id"])
        self.assertEqual(e.exception.status,409)
        self.assertEqual(len(self.svc("markups_list",review="R")),2)


class NativeUndo(Workspace):
    def test_reverse_reply_linked_drawing_and_original_author(self):
        opened=self.write("pdf_open",name="Field.pdf",content=base64.b64encode(initial()).decode())
        r=opened["review"]
        m,n=sorted(self.write("markups_list",review=r),key=lambda a:a["type"])
        payload=dict(review=r,request_id="FieldChanges",steps=[
            dict(op="markup_update",args=dict(id=m["id"],version=m["version"],changes=dict(pdf_note="Review in person",color="red"))),
            dict(op="markup_delete",args=dict(id=n["id"],version=n["version"]))])
        receipt=self.write("agent_apply",**payload,expected=self.write("agent_preview",**payload)["expected"])
        undo=dict(review=r,request_id=payload["request_id"],expected=receipt["revision"])
        self.assertTrue(receipt["can_undo"])
        self.assertNotIn("_undo",receipt)
        self.refused(409,"agent_undo",**dict(undo,expected="wrong"))
        self.assertEqual(self.write("agent_undo",**undo)["state"],"undone")
        self.assertTrue(self.write("agent_undo",**undo)["replayed"])
        self.assertEqual(self.write("agent_apply",**payload,expected="retry")["state"],"undone")
        for old in (m,n):
            fresh=self.write("markup_get",review=r,id=old["id"])
            for field in ("pdf_note","color","author","rect"):self.assertEqual(old[field],fresh[field])
            self.assertGreater(fresh["version"],old["version"])
        replies=self.write("review_items",review=r,query="inspector reply")["items"]
        self.assertEqual(len(replies),1)
        self.assertEqual(replies[0]["author"],"Design desk")

    def test_receipt_undo_rejects_changed_review_and_preserves_all(self):
        request=plan("R","PLANS")
        receipt=self.write("agent_apply",expected=self.write("agent_preview",**request)["expected"],**request)
        self.mark(type="ellipse",rect=[.1,.2,.3,.4])
        self.refused(409,"agent_undo",review="R",request_id=request["request_id"],expected=receipt["revision"])
        self.assertEqual(len(self.write("comments_list",review="R")),1)
        self.assertEqual(len(self.write("markups_list",review="R")),2)

    def test_reverse_new_pin_and_drawing(self):
        request=plan("R","PLANS")
        receipt=self.write("agent_apply",expected=self.write("agent_preview",**request)["expected"],**request)
        self.write("agent_undo",review="R",request_id=request["request_id"],expected=receipt["revision"])
        self.assertEqual(self.write("comments_list",review="R"),[])
        self.assertEqual(self.write("markups_list",review="R"),[])
