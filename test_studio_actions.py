"""Preview, idempotency and authorization exercised over real workspace APIs."""
import concurrent.futures
import json
import store
import test_studio_access
from test_markups import Workspace
import qc

def plan(review,doc):
    return dict(review=review,request_id="inspect-1",steps=[
        dict(op="comment_create",args=dict(comment=dict(text="Check pipe cover",doc=doc,page=1,x=.21,y=.4))),
        dict(op="markup_create",args=dict(markup=dict(type="rectangle",doc=doc,page=1,rect=[.2,.3,.35,.42])))])
class Transactions(Workspace):
    def test_atomic_replay_and_same_key_conflict(self):
        data=plan("R","PLANS")
        receipt=lambda:self.write("agent_receipt",review="R",request_id=data["request_id"])
        v=self.write("agent_preview",**data)
        self.assertEqual(v,self.write("agent_preview",**data))
        self.assertEqual(receipt()["state"],"missing")
        self.assertEqual(len(v["effects"]),2)
        self.assertEqual(self.write("comments_list",review="R"),[])
        self.assertEqual(self.write("markups_list",review="R"),[])
        call=lambda _:self.write("agent_apply",expected=v["expected"],**data)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(call,range(5)))
        self.assertEqual(sum(not r.get("replayed") for r in results),1)
        self.assertEqual(len(self.write("comments_list",review="R")),1)
        self.assertEqual(len(self.write("markups_list",review="R")),1)
        self.assertNotIn("Check pipe cover",str(receipt()))
        self.assertEqual([x["id"] for x in v["effects"]],[e["id"] for e in receipt()["events"]])
        data["steps"].pop()
        self.refused(409,"agent_apply",expected=v["expected"],**data)
    def test_stale_review_and_rollback(self):
        data=plan("R","PLANS")
        v=self.write("agent_preview",**data)
        self.mark(type="ellipse",rect=[.2,.2,.4,.4])
        self.refused(409,"agent_apply",expected=v["expected"],**data)
        self.assertEqual(self.write("comments_list",review="R"),[])
        data["steps"].append(dict(op="markup_delete",args=dict(id="MISSING",version=4)))
        self.refused(404,"agent_preview",**data)
        self.assertEqual(self.write("comments_list",review="R"),[])
        self.assertEqual(len(self.write("markups_list",review="R")),1)
    def test_protected_commands_and_malformed_requests(self):
        data=plan("R","PLANS")
        for op in ("agent_apply","review_decide","project_delete","pdf_save","print_start","source_remove","chat_post"):
            with self.subTest(op=op):
                self.refused(403,"agent_preview",**dict(data,steps=[dict(op=op,args={})]))
        for steps in ([],[dict(op="comment_update",args={})],data["steps"]*17):
            with self.assertRaises(store.Problem):self.write("agent_preview",**dict(data,steps=steps))
        self.assertEqual(qc.schema("agent_preview")["properties"]["steps"]["maxItems"],32)
    def test_pdf_changes_preview_and_undo(self):
        at=dict(review="R",id="PLANS")
        before=self.write("document_state",**at)["revision"]
        data=dict(review="R",request_id="rotate-1",steps=[dict(op="pdf_rotate",args=dict(id="PLANS",pages=[1],degrees=90,expected=before))])
        v=self.write("agent_preview",**data)
        self.assertEqual(self.write("document_state",**at)["revision"],before)
        self.write("agent_apply",expected=v["expected"],**data)
        self.assertNotEqual(self.write("document_state",**at)["revision"],before)
        self.write("pages_undo",**at)
        self.assertEqual(self.write("document_state",**at)["revision"],before)

class ConnectedTransactions(test_studio_access.Scoped):
    def test_no_elevation_through_nested_calls(self):
        key=self.issue("annotate");reader=self.issue("read")
        call=lambda k,op,p,status=200:self.request(k,"/api/"+op,p,status)
        data=plan("A","D")
        call(reader,"agent_preview",data,403)
        for step in [dict(op="comment_create",args=dict(review="B",comment=dict(text="no"))),
                     dict(op="markup_create",args=dict(markup=dict(doc="D",page=1,type="image",image="private"))),
                     dict(op="pdf_rotate",args=dict(id="D",pages=[1],expected="bad",degrees=90)),
                     dict(op="comment_update",args=dict(id="C1",version=1,changes=dict(status="closed",response="OK")))]:
            with self.subTest(step=step):call(key,"agent_preview",dict(data,steps=[step]),403)
        result=json.loads(call(key,"agent_preview",data))
        submit=dict(data,expected=result["expected"])
        other=self.issue("annotate")
        call(other,"agent_apply",submit,409)
        self.assertEqual(json.loads(call(key,"agent_apply",submit))["state"],"applied")
        check=dict(review="A",request_id=data["request_id"])
        self.assertEqual(json.loads(call(other,"agent_receipt",check))["state"],"missing")
        self.assertEqual(json.loads(call(key,"agent_receipt",check))["state"],"applied")
        self.assertTrue(json.loads(call(key,"agent_apply",submit))["replayed"])
