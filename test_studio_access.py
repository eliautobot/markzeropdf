"""Connection contracts exercised against the real local service and bridges."""
import base64,json,os,subprocess,sys,time,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch

from test_access_token import Running
from test_markups import sheet_pdf
import qc,store,agent_access

class Scoped(Running):
    def setUp(self):
        super().setUp()
        for key in ["A","B"]:
            store.execute("project_create",{"name":"Project "+key,"id":"P"+key},"dashboard","Owner")
            store.execute("review_create",{"name":"Team "+key,"id":key,"project":"P"+key},"dashboard","Owner")
            store.execute("source_add",{"review":key,"id":"D","name":"Plans.pdf","content":base64.b64encode(sheet_pdf()).decode()},"dashboard","Owner")
        self.base=self.serve()
        self.secret=os.urandom(26).hex()
        self.cookie=self.login("connections_protect")
    def login(self,op):
        req=urllib.request.Request(self.base+"/api/"+op,data=json.dumps({"password":self.secret}).encode(),
                    headers={"Content-Type":"application/json","Origin":self.base})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req) as resp:
            self.assertEqual(resp.status,200)
            cookie=resp.headers["Set-Cookie"]
            self.assertIn("HttpOnly",cookie)
            return cookie.split(";")[0]
    def issue(self,role="read",downloads=False,review="A"):
        code,body=self.ask(self.base+"/api/connections_issue",dict(name="Document reviewer",role=role,hours=1,review=review,downloads=downloads),Origin=self.base,Cookie=self.cookie)
        self.assertEqual(code,200)
        return json.loads(body)
    def request(self,key,url,p=None,status=200):
        code,body=self.ask(self.base+url,p,Authorization="Bearer "+key["key"],X_Actor="Name",X_Client="dashboard",Origin=self.base,Cookie=self.cookie)
        self.assertEqual(code,status,(url,body[:115]))
        return body
    def test_owner_and_scoped_reads(self):
        key=self.issue()
        self.assertFalse((self.root/"data"/"local-access.sqlite3").read_bytes().find(key["key"].encode())>=0)
        self.assertEqual(self.ask(self.base+"/api/catalog",{})[0],401)
        self.assertIn(b"Unlock your workspace",self.ask(self.base+"/")[1])
        catalog=json.loads(self.request(key,"/api/catalog",{}))
        self.assertEqual([r["id"] for r in catalog["reviews"]],["A"])
        self.assertEqual([r["id"] for r in catalog["projects"]],["PA"])
        self.request(key,"/api/source_read",dict(review="A",id="D",page=1))
        self.request(key,"/api/source_get",dict(review="B",id="D"),403)
        self.request(key,"/api/revision_match",dict(review="A",id="D",from_review="B",from_id="D"),403)
        self.request(key,"/api/markup_create",dict(review="A",markup={}),403)
        self.request(key,"/api/review_decide",dict(review="A",decision="approve",expected="x"),403)
        self.request(key,"/api/connections_issue",dict(review="A"),403)
        self.request(key,"/api/assistant_sessions",{},403)
        for path in ["/file/A/D","/file/B/D","/live-activity","/export/A/json","/markup-pdf/A/D","/","/program-copy"]:
            self.request(key,path,status=403)
        self.assertNotIn("markup_create",str(json.loads(self.request(key,"/openapi.json"))["paths"].keys()))
        self.assertNotIn(b'"download"',self.request(key,"/api/delivery_manifest",dict(review="A")))
        self.assertEqual(self.ask(self.base+"/api/connections_lock",{},Cookie=self.cookie,Origin=self.base)[0],200)
        self.assertEqual(self.ask(self.base+"/api/catalog",{},Cookie=self.cookie)[0],401)
        self.cookie=self.login("connections_unlock")
        self.assertEqual(len(json.loads(self.ask(self.base+"/api/catalog",{},Cookie=self.cookie)[1])["reviews"]),2)
    def test_edit_scope_download_and_revocation(self):
        key=self.issue("annotate",True)
        self.request(key,"/api/comment_create",dict(review="A",comment=dict(text="Check curb")))
        comment=store.execute("comments_list",dict(review="A"))[0]
        self.request(key,"/api/comment_update",dict(review="A",id=comment["id"],version=1,changes=dict(response="done",status="closed")),403)
        self.request(key,"/api/pdf_rotate",{},403)
        self.assertTrue(self.request(key,"/markup-pdf/A/D").startswith(b"%PDF"))
        self.request(key,"/file/B/D",status=403)
        self.request(key,"/export/A/jsonl",status=403)
        pre=json.loads(self.request(key,"/api/delivery_manifest",dict(review="A")))
        self.assertTrue(self.request(key,pre["download"]).startswith(b"PK"))
        self.assertEqual(self.ask(self.base+"/api/connections_revoke",dict(id=key["id"]),Origin=self.base,Cookie=self.cookie)[0],200)
        self.request(key,"/api/catalog",{},401)
        self.assertEqual(self.ask(self.base+"/api/catalog",{})[0],401)
        other=self.issue()
        with patch("agent_access.time.time",return_value=time.time()+3700):self.request(other,"/api/catalog",{},401)
    def test_cli_mcp_and_file_open(self):
        key=self.issue("operate")
        env={**os.environ,"MARKZERO_ACCESS_TOKEN":key["key"],"MARKZERO_DATA":str(store.DATA)}
        def bridge(args,body=""):
            p=subprocess.run([sys.executable,"-B",str(Path(qc.__file__)),*args,"--url",self.base],text=True,input=body,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,env=env)
            self.assertEqual(p.returncode,0,p.stderr[-300:])
            return p.stdout
        toolset=json.loads(bridge(["tools"]))
        self.assertIn("pdf_rotate",toolset);self.assertNotIn("review_decide",toolset)
        self.assertNotIn("pdf_save",toolset)
        self.assertEqual(len(json.loads(bridge(["call","catalog"]))["reviews"]),1)
        messages=[dict(id=1,method="tools/list"),dict(id=2,method="tools/call",params=dict(name="document_state",arguments=dict(review="A",id="D"))),
            dict(id=3,method="tools/call",params=dict(name="document_state",arguments=dict(review="B",id="D")))]
        results=[json.loads(line)["result"] for line in bridge(["mcp"],"".join(json.dumps(r)+"\n" for r in messages)).splitlines()]
        self.assertEqual(set(toolset),{t["name"] for t in results[0]["tools"]})
        self.assertIn("revision",results[1]["content"][0]["text"]);self.assertTrue(results[2]["isError"])
        pdf=self.root/"open-me.pdf";pdf.write_bytes(sheet_pdf())
        self.assertIn("?pdf=",qc.open_file(self.base,pdf,"Owner")["address"])
        self.assertEqual(self.ask(self.base+"/api/catalog",{})[0],401)
    def test_removed_review_never_reuses_grant(self):
        key=self.issue("read")
        with store.connection(True) as db:
            store.erase_review(db,"A")
        store.execute("review_create",dict(id="A",name="Unrelated",project="PA"),"dashboard","Owner")
        self.request(key,"/api/catalog",{},403)
