"""Checks for desktop and connected-agent operation (no model/network required)."""
import base64,json,os,subprocess,sys
from pathlib import Path
import pymupdf
import store,qc
import test_studio_assistant as ai
import test_studio_access as access
from test_studio_assistant import tool,text

class ProposalSafety(ai.StudioAssistant):
    def proposal(self):
        actions=[dict(create=dict(type="rectangle",color="#ef3444",doc="D",width=4,page=1,rect=[x,.3,x+.15,.4])) for x in (.1,.45)]
        turn=self.send([[tool("markup_batch",review="R",actions=actions)],[text()]])
        self.assertEqual(turn["status"],"pending",turn["answer"])
        return turn["id"]

    def test_partial_preview_is_exactly_the_committed_image(self):
        id=self.proposal()
        both=self.op("assistant_preview",id=id,index=0)
        single=self.op("assistant_preview",id=id,index=0,selected=[0])
        self.assertEqual(single["selected"],1)
        self.assertNotEqual(both["after"],single["after"])
        self.assertEqual(both["before"],single["before"])
        with self.assertRaises(store.Problem):self.op("assistant_preview",id=id,index=1,selected=[0])
        outcome=self.op("assistant_confirm",id=id,selected=[0])
        self.assertEqual(outcome["receipt"],dict(applied=1,skipped=1))
        current=self.op("assistant_preview",id=id,index=0)
        self.assertEqual(single["after"],current["after"])

    def test_connection_change_blocks_approval(self):
        id=self.proposal()
        self.acc.generation+=1
        with self.assertRaisesRegex(store.Problem,"connection changed"):
            self.op("assistant_confirm",id=id)
        self.assertEqual(self.svc("markups_list",review="R"),[])
        self.assertEqual(self.op("assistant_cancel",id=id)["status"],"canceled")

    def test_selection_is_scoped_in_the_builtin_assistant(self):
        result=self.send([[tool("open_view",review="R",doc="D",page=1,surface="review",panel="compare",zoom=1.5)],[text()]])
        self.assertEqual(result["status"],"applied",result.get("answer"))
        self.assertEqual(result["view"]["panel"],"compare")
        denied=self.send([[tool("open_view",review="R",doc="D",page=2,surface="read")],[text()]])
        self.assertEqual(denied["status"],"needs_input")
        self.assertFalse(denied.get("view"))

    def test_comparison_images_reach_the_model_not_as_text(self):
        turn=self.send([[tool("revision_compare",review="R",id="D",page=1,sides=True)],[text()]],scope="document")
        self.assertEqual(turn["status"],"applied",turn["answer"])
        packets=[p["output"] for p in self.requests[-1]["input"] if p.get("type")=="function_call_output"]
        self.assertEqual(len(packets),1)
        parts=packets[0]
        self.assertEqual([p["type"] for p in parts],["input_text","input_image","input_image","input_image"])
        self.assertNotIn("base64,",parts[0]["text"])
        self.assertEqual(turn["proofs"][0]["page"],1)

class ConnectedImages(access.Scoped):
    def test_mcp_images_with_scoped_key(self):
        key=self.issue()
        env={**os.environ,"MARKZERO_ACCESS_TOKEN":key["key"],"MARKZERO_DATA":str(store.DATA)}
        queries=[("pdf_thumbnail",{}),("revision_compare",dict(sides=True)),("source_read",{})]
        messages=[dict(id=i,method="tools/call",params=dict(name=name,arguments=dict(review="A",id="D",page=1,**extra))) for i,(name,extra) in enumerate(queries)]
        result=subprocess.run([sys.executable,"-B",str(Path(qc.__file__)),"mcp","--url",self.base],text=True,input="".join(json.dumps(r)+"\n" for r in messages),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25,env=env)
        self.assertEqual(result.returncode,0,result.stderr[-300:])
        replies=[json.loads(line)["result"] for line in result.stdout.splitlines()]
        self.assertEqual(len(replies),3)
        for row,n in zip(replies,(1,3,1)):
            parts=row["content"]
            self.assertNotIn("base64",parts[0]["text"])
            self.assertEqual(len(parts),n+1,parts[0]["text"][:140])
            for p in parts[1:]:
                self.assertEqual(p["type"],"image")
                pix=pymupdf.Pixmap(base64.b64decode(p["data"]))
                self.assertGreater(pix.width,1)
    def test_invalid_views_are_refused(self):
        key=self.issue()
        view=dict(action="view",review="A",doc="D",page=1,panel="output",surface="read")
        self.assertIn("seq",json.loads(self.request(key,"/api/agent_focus",view)))
        for bad in (dict(zoom=0),dict(surface="other"),dict(panel="confirm"),dict(page=-1),dict(find="x",panel="forms")):
            self.request(key,"/api/agent_focus",dict(view,**bad),400)
        self.request(key,"/api/agent_focus",dict(view,review="B"),403)
        self.request(key,"/api/agent_focus",dict(view,markup_id="missing"),404)
