from test_markups import Workspace
from urllib.parse import urlsplit,parse_qs
import hashlib,io,json,zipfile
import openpyxl
import pymupdf as f
import store,qc,delivery

class ReviewWorkflows(Workspace):
    def runop(self,op,**kwargs):
        return self.write(op,review="R",**kwargs)

    def current(self):return self.runop("review_status")
    def submit(self):
        return self.runop("review_submit",expected=self.current()["token"],reviewer="Jordan",due="2027-03-17")
    def decide(self,**args):
        return self.runop("review_decide",expected=self.current()["token"],**args)

    def file(self,url):
        req=urlsplit(url)
        with store.connection() as db,store.share_transaction(db):
            return delivery.download(db,req.path[1:].split("/"),parse_qs(req.query))

    def test_comment_due_and_versioned_approval(self):
        comment=self.runop("comment_create",comment=dict(text="Check egress",owner="Lee",due="2028-02-29",doc="PLANS",page=1))
        self.assertEqual(self.runop("comments_list",query="2028-02")[0]["owner"],"Lee")
        key=dict(id=comment["id"],version=comment["version"])
        with self.assertRaises(store.Problem):self.runop("comment_update",**key,changes={"due":"2026-02-29"})
        submitted=self.submit()
        self.assertEqual(submitted["state"],"pending")
        with self.assertRaises(store.Problem):self.decide(decision="approve")
        with self.assertRaises(store.Problem):store.execute("review_decide",dict(review="R",decision="approve",ack_open=True,expected=submitted["token"]),"api","Jordan")
        self.assertEqual(self.decide(decision="changes",message="Owner needed")["state"],"changes")
        pending=self.submit()
        decision=self.decide(decision="approve",ack_open=True)
        self.assertEqual(decision["state"],"approved")
        self.runop("comment_update",**key,changes=dict(owner="Taylor"))
        self.assertEqual(self.current()["state"],"stale")
        with self.assertRaises(store.Problem):self.runop("delivery_manifest",final=True)
        with self.assertRaises(store.Problem):self.runop("review_submit",expected=pending["token"],reviewer="Taylor")
        self.submit()
        self.mark(type="rectangle",rect=[.1,.1,.2,.2])
        with self.assertRaises(store.Problem):self.decide(decision="approve",ack_open=True)

    def test_tool_library_and_geometry(self):
        m=self.mark(type="rectangle",rect=[.1,.1,.2,.3],color="#127B65",width=4)
        args=dict(id=m["id"],version=m["version"],name="Site",group_name="Field")
        t=self.runop("toolset_save",**args)
        self.assertEqual(self.runop("toolset_list")["items"],[t])
        with self.assertRaises(store.Problem):self.runop("toolset_save",**args)
        use=dict(tool=t["id"],doc="PLANS",page=2,point=[.9,.4])
        spec=self.runop("toolset_prepare",**use)["markup"]
        self.assertNotIn("author",spec)
        placed=self.runop("toolset_apply",**use)
        self.assertEqual(placed["rect"],spec["rect"])
        self.assertEqual(placed["color"],m["color"])
        self.assertAlmostEqual(sum(placed["rect"][1::2])/2,.4,places=4)
        self.runop("toolset_remove",tool=t["id"])
        self.assertFalse(self.runop("toolset_list")["items"])
        self.assertEqual(len(self.runop("markups_list")),2)

    def test_real_delivery_and_public_allowlist(self):
        self.runop("comment_create",comment=dict(text="=66*77",notes="PRIVATE-NOTES",owner="Taylor",due="2027-01-19",doc="PLANS",page=1,x=.2,y=.4))
        self.runop("comment_create",comment=dict(text="UNPLACED-INTERNAL"))
        self.mark(type="distance",points=[[.2,.5],[.4,.6]],text="Rail")
        self.mark(type="count",points=[[.6,.5],[.6,.6]],text="Lights")
        quantities=self.runop("takeoff_summary",doc="PLANS")
        self.assertEqual(quantities["unscaled"],1)
        self.assertEqual([(r["label"],r["value"]) for r in quantities["totals"]],[("Lights",2)])
        _,data,_=self.file(quantities["download"])
        wb=openpyxl.load_workbook(io.BytesIO(data))
        self.assertEqual(wb.active.max_row,2)
        draft=self.runop("delivery_manifest",pins=True)
        self.assertEqual(draft["comments"],1)
        self.assertEqual(draft["pins"],1)
        self.submit()
        with self.assertRaises(store.Problem):self.file(draft["download"])
        self.decide(decision="approve",ack_open=True,message="PRIVATE-MESSAGE")
        package=self.runop("delivery_manifest",pins=True,final=True)
        name,data,mime=self.file(package["download"])
        self.assertTrue(name.endswith("Final.zip"))
        with zipfile.ZipFile(io.BytesIO(data)) as files:
            self.assertEqual(files.namelist(),package["files"])
            manifest=json.loads(files.read("Manifest.json"))
            self.assertEqual(manifest["approval"]["reviewer"],"Jordan")
            self.assertNotIn("PRIVATE-MESSAGE",str(manifest))
            for entry in manifest["files"]:
                self.assertEqual(hashlib.sha256(files.read(entry["file"])).hexdigest(),entry["sha256"])
            with f.open(stream=files.read(package["files"][0]),filetype="pdf") as pdf:
                self.assertIn("FINAL",pdf[0].get_text())
                self.assertIn("Jordan",pdf[0].get_text())
            with f.open(stream=files.read(package["files"][1]),filetype="pdf") as pdf:
                self.assertEqual(len(pdf),2)
                page=pdf[0];self.assertEqual(len(list(page.annots())),3)
            wb=openpyxl.load_workbook(io.BytesIO(files.read("Review register.xlsx")))
            self.assertEqual(wb.active["E2"].value,"=66*77")
            self.assertEqual(wb.active["E2"].data_type,"s")
            self.assertNotIn("PRIVATE",str(list(wb.active.values)))
            self.assertNotIn("UNPLACED",str(list(wb.active.values)))
