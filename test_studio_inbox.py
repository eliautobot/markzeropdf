"""Exercise connected approvals through the HTTP boundary, not internal calls."""
import json
import time
from unittest.mock import patch

import store
import test_studio_access


class Suggestions(test_studio_access.Scoped):
    def owner_call(self, name, status=200, **p):
        code, value = self.ask(self.base+"/api/connections_"+name, p, Origin=self.base, Cookie=self.cookie)
        self.assertEqual(code, status, value[:180])
        return json.loads(value)

    def proposal(self, conn, key="proposal-1"):
        data=dict(review="A", request_id=key, steps=[
            dict(op="markup_batch", args=dict(actions=[
                dict(action="create",markup=dict(type="rectangle",doc="D",page=1,rect=[.1,.2,.3,.4])),
                dict(create=dict(type="ellipse",doc="D",page=1,rect=[.4,.2,.5,.4]))])),
            dict(op="comment_create",args=dict(comment=dict(text="Inspect this area",doc="D",page=1,x=.4,y=.3)))])
        preview=json.loads(self.request(conn,"/api/agent_preview",data))
        data["expected"]=preview["expected"]
        self.request(conn,"/api/agent_apply",data,403)
        result=json.loads(self.request(conn,"/api/agent_propose",data))
        self.assertEqual(result["state"],"pending")
        self.assertEqual(result["changes"],3)
        self.assertNotIn("_pending",result)
        self.assertEqual(json.loads(self.request(conn,"/api/agent_propose",data))["id"],result["id"])
        return result["id"]

    def getstate(self, conn, key="proposal-1"):
        return json.loads(self.request(conn,"/api/agent_receipt",dict(review="A",request_id=key)))

    def test_suggestions_only_edit_content_and_position(self):
        conn=self.issue("suggest")
        for op in ("comment_create","comment_update"):
            for unsafe in [dict(status="handoff",ai=True),dict(ai=True),dict(linked=["Y"]),
                           dict(owner="Other"),dict(due="2031-01-04"),dict(status="pending"),
                           dict(reviewer="Reviewer"),dict(meta={"arbitrary":True}),dict(notes="Private")]:
                data=dict(text="Visible",**unsafe)
                args=dict(comment=data) if op=="comment_create" else dict(id="X",version=1,changes=data)
                query=dict(review="A",request_id="invalid",steps=[dict(op=op,args=args)])
                with self.subTest(op=op,fields=unsafe):
                    self.request(conn,"/api/agent_preview",query,403)
        self.assertEqual(self.owner_call("inbox")["items"],[])
        self.assertEqual(store.execute("comments_list",dict(review="A")),[])

    def test_user_choice_visual_preview_and_one_time_undo(self):
        conn=self.issue("suggest")
        ident=self.proposal(conn)
        for op in ("connections_inspect","connections_preview","connections_decide","connections_undo",
                   "connections_inbox","agent_apply","agent_undo","markup_create","comment_create"):
            self.request(conn,"/api/"+op,dict(id=ident,review="A"),403)
        self.assertEqual(self.owner_call("inbox",review="B")["items"],[])
        self.assertEqual(len(self.owner_call("inbox",review="A")["items"]),1)
        self.assertEqual(store.execute("markups_list",dict(review="A")),[])
        self.assertEqual(store.execute("comments_list",dict(review="A")),[])
        row=self.owner_call("inspect",id=ident)
        self.assertEqual(len(row["items"]),3)
        pick=dict(id=ident,expected=row["expected"],selected=[0,2])
        preview=self.owner_call("preview",**pick,index=0)
        self.assertNotEqual(preview["before"],preview["after"])
        self.assertEqual(preview["selected"],2)
        self.owner_call("preview",409,**pick,index=1)
        self.owner_call("decide",409,**dict(pick,expected="wrong"),decision="approve")
        approved=self.owner_call("decide",**pick,decision="approve")
        self.assertEqual(approved["applied"],2)
        self.assertEqual(self.owner_call("decide",**pick,decision="approve"),approved)
        self.assertEqual([m["type"] for m in store.execute("markups_list",dict(review="A"))],["rectangle"])
        self.assertEqual(len(store.execute("comments_list",dict(review="A"))),1)
        receipt=self.getstate(conn)
        self.assertNotIn("Inspect this area",str(receipt))
        self.assertEqual(receipt["selected"],[0,2])
        self.assertEqual(self.owner_call("undo",id=ident)["state"],"undone")
        self.assertEqual(self.getstate(conn)["state"],"undone")
        self.assertEqual(store.execute("markups_list",dict(review="A")),[])
        self.assertEqual(store.execute("comments_list",dict(review="A")),[])

    def test_stale_revoked_and_expired_cannot_apply(self):
        conn=self.issue("suggest")
        ident=self.proposal(conn)
        data=self.owner_call("inspect",id=ident)
        pick=dict(id=ident,expected=data["expected"],selected=[1],decision="approve")
        store.execute("comment_create",dict(review="A",comment=dict(text="Another reviewer")),"dashboard","Owner")
        self.assertEqual(self.getstate(conn)["state"],"stale")
        self.owner_call("decide",409,**pick)
        self.assertEqual(self.owner_call("decide",id=ident,decision="reject")["state"],"rejected")
        self.assertEqual(self.getstate(conn)["state"],"rejected")
        ident=self.proposal(conn,"next")
        self.owner_call("revoke",id=conn["id"])
        self.assertEqual(self.owner_call("decide",**dict(pick,id=ident))["state"],"revoked")
        other=self.issue("suggest")
        ident=self.proposal(other)
        with patch("agent_inbox.time.time",return_value=time.time()+3660):
            self.assertEqual(self.owner_call("decide",**dict(pick,id=ident))["state"],"expired")
        self.assertFalse(store.execute("markups_list",dict(review="A")))
        with store.connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM operation_receipts WHERE receipt LIKE '%Inspect this area%'").fetchone())

    def test_revoke_keeps_another_connections_expiration_reason(self):
        first, other=self.issue("suggest"),self.issue("suggest")
        expired, revoked=self.proposal(first,"first"),self.proposal(other,"second")
        with store.connection(True) as db:
            db.execute("UPDATE operation_receipts SET receipt=json_set(receipt,'$.expires',1) WHERE request_id='first'")
        self.owner_call("revoke",id=other["id"])
        found={row["id"]:row["state"] for row in self.owner_call("inbox")["items"]}
        self.assertEqual(found,{expired:"expired",revoked:"revoked"})
        with store.connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM operation_receipts WHERE json_type(receipt,'$._pending') IS NOT NULL").fetchone())

    def test_restricted_suggestions_and_cascade(self):
        conn=self.issue("suggest")
        rid=self.proposal(conn)
        other=self.issue("suggest")
        self.assertEqual(self.getstate(other)["state"],"missing")
        for step in (dict(op="pages_delete",args=dict(id="D",pages=[1])),
                     dict(op="comment_create",args=dict(comment=dict(text="unsafe",response="Yes"))),
                     dict(op="markup_create",args=dict(review="B",markup={})),
                     dict(op="markup_create",args=dict(markup=dict(image="other")))):
            self.request(conn,"/api/agent_preview",dict(review="A",request_id="extra",steps=[step]),403)
        with store.connection(True) as db:
            store.erase_review(db,"A")
            self.assertFalse(db.execute("SELECT 1 FROM operation_receipts WHERE review='A'").fetchone())
        self.assertEqual(self.owner_call("inbox")["items"],[])
        self.owner_call("inspect",404,id=rid)
