"""Exercise concurrent followers and transaction boundaries using disposable review data."""
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, mock

import live_activity as live
import store


class FeedTest(TestCase):
    def test_concurrent_publish_wrap_reconnect_and_page(self):
        feed=live.Feed(1024)
        def publish(i):
            actor=live.identity("REST","Inspector",str(i))
            return [feed.publish(actor,"agent_focus","draft",{"page":j+1})["seq"] for j in range(1200)]
        with ThreadPoolExecutor(8) as workers:
            sequences=list(workers.map(publish,range(8)))
        self.assertEqual(sorted(s for run in sequences for s in run),list(range(1,9601)))
        self.assertTrue(all(run==sorted(run) for run in sequences))
        reset=feed.page(3,feed.instance)
        self.assertTrue(reset["reset"])
        self.assertEqual(reset["cursor"],9600)
        self.assertEqual(len(reset["events"]),8)
        self.assertTrue(all(e["target"]["page"]==1200 for e in reset["events"]))
        first=feed.page(9600-1024,feed.instance)
        self.assertFalse(first["reset"])
        self.assertEqual(len(first["events"]),128)
        self.assertEqual(first["cursor"],9600-1024+128)
        self.assertEqual(feed.page(9601,feed.instance)["cursor"],9600)
        self.assertTrue(feed.page(0,"obsolete")["reset"])

    def test_cancellation_and_sanitized_payload(self):
        feed=live.Feed();worker=live.identity("Assistant","Test model","turn")
        event=feed.publish(worker,"assistant_turn","canceled",{"token":"secret","text":"a"*2000,"x":float("nan")})
        self.assertEqual(set(event["target"]),{"text"})
        self.assertEqual(len(event["target"]["text"]),1600)
        self.assertEqual(feed.publish(worker,"source_read","working",{}),event)
        self.assertEqual(feed.seq,1)


class OperationTest(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        for change in (mock.patch.object(store,"DATA",Path(temp.name)),mock.patch.object(live,"feed",live.Feed())):
            change.start();self.addCleanup(change.stop)
        store.initialize()
        self.actor=live.identity("REST","Inspection agent","one")
        store.execute("project_create",dict(id="P",name="Project"),"test","QA")
        store.execute("review_create",dict(id="R",name="Review",project="P"),"test","QA")
    def call(self,op,**p):
        args=dict(review="R",**p)
        return live.observe(self.actor,op,args,lambda:store.execute(op,args,"test","QA"))
    def test_external_renumber_tracks_original_and_new_pin(self):
        self.call("comment_create",comment=dict(id="QC-A",text="Bench"))
        self.call("comment_renumber",id="QC-A",new_id="PL-10",version=1)
        changes=[e for e in live.feed.items if e["op"]=="comment_renumber"]
        self.assertEqual([(e["phase"],e["target"]["comment"]) for e in changes],[("working","QC-A"),("saved","PL-10")])
        self.assertEqual(changes[-1]["target"]["text"],"QC-A → PL-10")
        self.call("comment_get",id="QC-A")
        self.assertEqual(live.feed.items[-1]["target"]["comment"],"PL-10")
        self.call("comment_renumber",id="QC-A",new_id="PL-11",version=2)
        self.assertEqual(live.feed.items[-1]["target"]["text"],"PL-10 → PL-11")
    def test_external_delete_displays_last_location_without_saved_pin(self):
        from base64 import b64encode
        import pymupdf as fitz
        with fitz.open() as pdf:
            pdf.new_page();self.call("source_add",id="D",name="source.pdf",content=b64encode(pdf.tobytes()).decode())
        self.call("comment_create",comment=dict(id="A",text="Delete this",doc="D",page=1,x=.4,y=.5))
        self.call("comment_renumber",id="A",version=1,new_id="B")
        self.call("comment_delete",id="A",version=2)
        working,saved=[event for event in live.feed.items if event["op"]=="comment_delete"]
        self.assertEqual((working["phase"],working["target"]["comment"],working["target"]["x"]),("working","B",.4))
        self.assertEqual((saved["phase"],saved["target"]["comment"],saved["target"]["doc"],saved["target"]["page"],
                          saved["target"]["field"]),("saved","B","D",1,"delete"))
        self.assertNotIn("x",saved["target"]);self.assertNotIn("y",saved["target"])
    def test_bulk_preview_save_and_rollback(self):
        items=[dict(id="A",text="Item A"),dict(id="B",text="Item B")]
        self.call("comments_import",comments=items)
        events=lambda phase:[r["target"]["comment"] for r in live.feed.items if r["phase"]==phase]
        self.assertEqual(events("preview"),["A","B"])
        self.assertEqual(store.execute("comments_list",dict(review="R")),[])
        self.call("comments_import",comments=items,dry_run=False)
        self.assertEqual(events("saved"),["A","B"])
        with self.assertRaises(store.Problem):
            self.call("comments_import",comments=[dict(id="C",text="new"),dict(id="!",text="bad")],dry_run=False)
        self.assertEqual(events("saved"),["A","B"])
        self.assertEqual(live.feed.items[-1]["phase"],"failed")
        self.assertEqual([r["id"] for r in store.execute("comments_list",dict(review="R"))],["A","B"])
    def test_focus_terminal_reuses_target_and_conflicts_are_not_saves(self):
        self.call("agent_focus",action="draft",id="C",field="text",text="Working")
        self.call("agent_focus",action="cancel")
        self.assertEqual(live.feed.items[-1]["target"]["text"],"Working")
        self.assertEqual(store.execute("comments_list",dict(review="R")),[])
        self.call("comment_create",comment=dict(id="C",text="Reviewed"))
        with self.assertRaises(store.Problem):
            self.call("comment_update",id="C",version=0,changes=dict(text="Stale"))
        self.assertEqual(live.feed.items[-1]["phase"],"failed")
        self.assertEqual(store.execute("comment_get",dict(review="R",id="C"))["text"],"Reviewed")
        for args in (dict(x=.2),dict(page=2),dict(field="unknown"),dict(action="oops")):
            with self.assertRaises(store.Problem):self.call("agent_focus",**(dict(action="draft")|args))

