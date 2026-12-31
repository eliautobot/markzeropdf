"""Exercise real assistant turn boundaries with deterministic provider responses.
Only the model transport is replaced. Requests are inspected before answering.
"""
import base64,copy,json,threading,time,tempfile,unittest
from unittest.mock import patch,Mock
from pathlib import Path
import agent_usage,qc,store,workspace_agent as wa
from test_markups import sheet_pdf

def tool(name,**args):
    return dict(type="function_call",call_id=store.newkey(),name=name,arguments=json.dumps(args))
def text(value="Inspection complete."):
    return dict(type="message",content=[dict(type="output_text",text=value)])

class StudioAssistant(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        change=patch.object(store,"DATA",base/"workspace");change.start();self.addCleanup(change.stop)
        store.initialize()
        self.acc=Mock(path=base/"browser",generation=2,lock=threading.RLock())
        self.acc.status.return_value={"sharing":True};self.acc.token.return_value="fixture"
        self.app=qc.WORKSPACE_ASSISTANT
        self.session=self.op("assistant_new")["id"]
        self.ctx=dict(review="R",doc="D",mode="sheet",page=1,comment="C",project="P",open_documents=[dict(review="OTHER",page=2,id="OTHER")])
        self.svc("project_create",id="P",name="Project Name")
        self.svc("review_create",id="R",project="P",name="Review Name")
        self.svc("source_add",review="R",id="D",name="Set.pdf",content=base64.b64encode(sheet_pdf()).decode())
        self.svc("comment_create",review="R",comment=dict(id="C",doc="D",page=1,x=.3,y=.4,text="Check elevation",notes="PRIVATE-OWNER"))
        self.svc("comment_create",review="R",comment=dict(id="C2",doc="D",page=2,x=.3,y=.4,text="UNSHARED-PAGE"))
        self.requests=[]
    def op(self,operation,/,**args):
        if operation=="assistant_approval_set" and "mode" in args:args["approval_mode"]=args.pop("mode")
        return self.app.endpoint(operation,dict(session=getattr(self,"session",None),**args),self.acc,"Owner")
    def svc(self,name_,**args):return store.execute(name_,args,"dashboard","Owner")
    def send(self,replies,scope="page",**sharing):
        def answer(acc,generation,model,effort,payload,on_text=None):
            self.requests.append(copy.deepcopy(payload))
            agent_usage.record(dict(input_tokens=42,output_tokens=7,cost_usd=.05))
            return replies.pop(0)
        with patch.object(wa,"model_output",answer):
            id=store.newkey()
            self.op("assistant_send",id=id,message="Review this area",model="fixture",context=self.ctx,sharing=dict(scope=scope,**sharing))
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                turn=self.op("assistant_turn",id=id)
                if turn["status"]!="running":return turn
                time.sleep(.018)
            self.fail("Timed out waiting for turn")
    def test_share_only_this_page(self):
        turn=self.send([[tool("source_read",review="R",id="D",page=1),tool("comments_list",review="R")],[text("See [E1]")]])
        self.assertEqual(turn["status"],"applied",turn["answer"])
        self.assertEqual(turn["proofs"][0]["page"],1)
        self.assertEqual(turn["usage"]["input_tokens"],84)
        self.assertEqual(turn["usage"]["cost_usd"],.1)
        data=json.dumps([p["input"] for p in self.requests])
        for secret in ["OTHER","UNSHARED-PAGE","PRIVATE-OWNER","Project Name"]:self.assertNotIn(secret,data)
        self.assertIn("Check elevation",data)
        self.requests.clear()
        turn=self.send([[tool("source_read",review="R",id="D",page=2)],[text()]])
        self.assertEqual(turn["status"],"needs_input")
        self.assertNotIn("UNSHARED-PAGE",json.dumps(self.requests))
        self.requests.clear()
        turn=self.send([[text()]],scope="message")
        initial=json.loads(self.requests[0]["input"][0]["content"])
        self.assertFalse(initial["selection"] or initial["selected_records"] or initial["attachments"] or initial["recent_chat"])
        self.assertEqual([v["name"] for v in self.requests[0]["tools"]],["ask_user"])
    def test_individual_drawings_and_visual_replay(self):
        marks=[dict(create=dict(type="rectangle",color="#ef3444",doc="D",page=1,rect=[x,.3,x+.1,.4])) for x in (.1,.45)]
        turn=self.send([[tool("markup_batch",review="R",actions=marks)],[text()]])
        self.assertEqual(turn["status"],"pending",turn["answer"])
        self.assertEqual(turn["groups"],[[0],[1]])
        proof=self.op("assistant_preview",id=turn["id"],index=0)
        self.assertNotEqual(proof["before"],proof["after"])
        self.assertEqual(len(self.svc("markups_list",review="R")),0)
        with self.assertRaises(store.Problem):self.op("assistant_confirm",id=turn["id"],selected=[])
        result=self.op("assistant_confirm",id=turn["id"],selected=[1])
        self.assertEqual(result["status"],"applied")
        self.assertEqual(result["receipt"],dict(applied=1,skipped=1))
        saved=self.svc("markups_list",review="R")
        self.assertEqual([r["id"] for r in saved],[turn["summary"][1]["id"]])
    def test_reviewers_verify_and_readonly(self):
        issues=[dict(origin="ai_finding",text="Confirm grade",x=.4,y=.7),dict(origin="ai_finding",text="Verify height",x=.6,y=.8)]
        def replies():return [[tool("page_findings",items=r)] for r in [issues[:1],issues[1:],issues]]+[[text("Checked [E1]")]]
        turn=self.send(replies(),specialists=["coordination","quality"])
        self.assertEqual(turn["status"],"pending",turn["answer"])
        self.assertEqual(turn["groups"],[[0],[1]])
        self.assertEqual([r["role"] for r in turn["roles"]],["Coordination","Quality","Verification"])
        self.assertEqual(len(self.requests),4)
        self.assertIn("Confirm grade",json.dumps(self.requests[2]))
        self.assertIn("Verify height",json.dumps(self.requests[2]))
        updated=self.op("assistant_confirm",id=turn["id"],selected=[0])
        self.assertEqual(updated["status"],"applied",updated["answer"])
        rows=self.svc("comments_list",review="R")
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[-1]["meta"]["revision"],turn["proofs"][0]["revision"])
        self.op("assistant_approval_set",mode="readonly")
        again=self.send(replies(),specialists=["coordination","quality"])
        self.assertEqual(again["status"],"applied")
        self.assertEqual(len(self.svc("comments_list",review="R")),3)
        self.assertFalse({t["name"] for t in self.requests[-1]["tools"]}.intersection(store.WRITES))
    def test_stale_and_edit_decisions(self):
        def update():return [[tool("comment_update",review="R",id="C",version=1,changes=dict(owner="Pat"))],[text()]]
        turn=self.send(update())
        self.assertEqual(turn["status"],"pending",turn["answer"])
        self.assertEqual(turn["comparisons"][0]["previous"]["owner"],"")
        self.assertTrue(self.op("assistant_preview",id=turn["id"],index=0)["image"])
        self.svc("markup_create",review="R",markup=dict(type="rectangle",doc="D",page=1,rect=[.2,.1,.4,.35]))
        self.assertEqual(self.op("assistant_confirm",id=turn["id"])["status"],"needs_input")
        self.assertEqual(self.svc("comment_get",review="R",id="C")["owner"],"")
        fresh=self.send(update())
        self.assertEqual(self.op("assistant_confirm",id=fresh["id"])["status"],"applied")
        self.assertEqual(self.svc("comment_get",review="R",id="C")["owner"],"Pat")
    def test_deleting_chat_and_files_does_not_delete_review(self):
        file=self.op("assistant_attach",name="letter.txt",content="WA==")
        preview=self.op("assistant_sharing",context=self.ctx,sharing=dict(scope="review",attachments=False))
        self.assertFalse(preview["files"])
        self.op("assistant_detach",id=file["id"])
        self.assertFalse(self.op("assistant_get")["files"])
        self.op("assistant_attach",name="letter.txt",content="WA==")
        self.op("assistant_delete",confirm=True)
        with store.connection() as db:
            for table in ("assistant_files","assistant_turns","assistant_sessions","assistant_approval"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],0)
        self.assertEqual(self.svc("comment_get",review="R",id="C")["text"],"Check elevation")
