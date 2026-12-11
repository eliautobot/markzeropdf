"""Run with python -m unittest -v test_review. All stores and accounts are disposable."""
import base64
import concurrent.futures
import contextlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs,urlsplit
import zipfile
from http.cookiejar import CookieJar
import threading
import urllib.error
import urllib.request

import pymupdf as fitz
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
import openpyxl

import chatgpt_account as auth
import qc
import recovery
import review_agent as agent
import review_evidence as evidence
import store


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        change=patch.object(store,"DATA",self.root/"data")
        change.start()
        self.addCleanup(change.stop)
        store.initialize()
        self.write("project_create",id="proj",name="Fixture")
        self.write("review_create",id="rv",project="proj",name="Submittal")
        with fitz.open() as pdf:
            p=pdf.new_page()
            p.insert_text((40,40),"Accessible fixture sheet")
            a=p.add_text_annot((44,80),"Check sidewalk width");a.update()
            self.source("P","marked.pdf",pdf.tobytes())
        self.source("N","instructions.md",b"Fixture note only.")
        self.write("comment_create",review="rv",comment=dict(id="C",text="Check dimension.",ai=True,
                   status="handoff",doc="P",page=1,x=.2,y=.4))
        self.key=dict(review="rv",id="C")

    def write(self,op,**kwargs):
        return store.execute(op,kwargs,"dashboard","Engineer")

    def source(self,id,name,content):
        return self.write("source_add",review="rv",id=id,name=name,content=base64.b64encode(content).decode())

    def test_delete_pending_comment_message_by_exact_seq_across_renumber(self):
        wrong=store.execute("chat_post",dict(self.key,message="Wrong instruction",request_id="original"),"workspace-assistant","Assistant")["seq"]
        keep=self.write("chat_post",**self.key,message="Other instruction")["seq"]
        self.write("comment_renumber",**self.key,new_id="C-2",version=1)
        self.write("comment_create",review="rv",comment={"id":"OTHER","text":"Other thread"})
        with self.assertRaises(store.Problem) as target:
            self.write("chat_delete",review="rv",id="OTHER",seq=wrong)
        self.assertEqual(target.exception.status,404)
        for invalid in (0,True,"1",2**70):
            with self.assertRaises(store.Problem):self.write("chat_delete",**self.key,seq=invalid)
        self.assertTrue(evidence.context("rv","C")["chat"][0]["deletable"])
        self.assertEqual(store.execute("chat_list",self.key,"workspace-assistant","Assistant")[0]["delivery"],"pending")
        result=self.write("chat_delete",review="rv",id="C-2",seq=wrong)
        self.assertEqual(self.write("chat_delete",**self.key,seq=wrong),result)
        self.assertEqual((result["id"],result["work"]["last_message"]),("C-2",keep))
        self.assertGreater(result["work"]["chat_revision"],keep)
        self.assertEqual([m["seq"] for m in self.write("chat_wait",**self.key,after=0,timeout=0)["messages"]],[keep])
        self.assertEqual([m["seq"] for m in evidence.context("rv","C-2")["chat"]],[keep])
        audit=self.write("events_list",review="rv",id="C")
        self.assertEqual([e["changes"] for e in audit if e["action"]=="chat.delete"],[{"seq":wrong}])
        with self.assertRaises(store.Problem) as duplicate:
            store.execute("chat_post",dict(self.key,message="Wrong instruction",request_id="original"),"workspace-assistant","Assistant")
        self.assertEqual(duplicate.exception.status,409)
        store.initialize()
        self.assertEqual(len(self.write("chat_list",**self.key)),1)

    def test_only_delivered_instructions_and_agent_replies_are_protected(self):
        first=self.write("chat_post",**self.key,message="Before the read")["seq"]
        second=self.write("chat_post",**self.key,message="After the cursor")["seq"]
        lease=store.execute("work_claim",self.key,"mcp","Worker")
        # Ordinary assistant, another integration with the same display name, and dashboards are observers.
        for client in ("dashboard","workspace-assistant","api"):
            self.assertTrue(all(m["deletable"] for m in store.execute("chat_list",self.key,client,"Worker")))
        received=store.execute("chat_list",dict(self.key,after=first),"mcp","Worker")
        self.assertEqual([(m["seq"],m["delivery"]) for m in received],[(second,"received")])
        self.assertEqual(self.write("chat_delete",**self.key,seq=first)["seq"],first)
        with self.assertRaises(store.Problem) as read:self.write("chat_delete",**self.key,seq=second)
        self.assertEqual(read.exception.status,409)
        newest=self.write("chat_post",**self.key,message="Please inspect this.")
        with self.assertRaises(store.Problem):evidence.context("rv","C",token=lease["token"],actor="Other",client="mcp")
        self.assertFalse(evidence.context("rv","C",token=lease["token"],actor="Worker",client="mcp")["chat"][-1]["deletable"])
        self.assertGreater(self.write("work_list",review="rv")[0]["chat_revision"],newest["seq"])
        last=self.write("chat_post",**self.key,message="Additional instruction")["seq"]
        reply=store.execute("work_ask",dict(self.key,token=lease["token"],message="What about the entrance?"),"mcp","Worker")
        for seq in (last,reply["seq"]):
            with self.assertRaises(store.Problem):self.write("chat_delete",**self.key,seq=seq)
        pending=self.write("chat_post",**self.key,message="Look at the second page.")["seq"]
        follow={"review":"rv","id":"C","timeout":0,"after":reply["seq"]}
        self.assertTrue(store.execute("chat_wait",follow,"workspace-assistant","Worker")["messages"][0]["deletable"])
        self.assertFalse(store.execute("chat_wait",follow,"mcp","Worker")["messages"][0]["deletable"])
        self.assertEqual(self.write("chat_list",**self.key)[-1]["seq"],pending)

    def test_withdraw_last_reply_restores_question_and_preserves_active_work(self):
        lease=store.execute("work_claim",self.key,"mcp","Worker")
        store.execute("work_ask",dict(self.key,token=lease["token"],message="Which option?"),"mcp","Worker")
        first=self.write("chat_post",**self.key,message="Option A")["seq"]
        second=self.write("chat_post",**self.key,message="See detail B")["seq"]
        self.assertEqual(self.write("chat_delete",**self.key,seq=first)["work"]["phase"],"queued")
        self.assertEqual(self.write("chat_delete",**self.key,seq=second)["work"]["phase"],"needs_input")
        third=self.write("chat_post",**self.key,message="Use Option C")["seq"]
        token=store.execute("work_claim",self.key,"mcp","Worker")["token"]
        self.assertEqual(self.write("chat_delete",**self.key,seq=third)["work"]["phase"],"working")
        store.execute("work_heartbeat",dict(self.key,token=token),"mcp","Worker")

    def test_withdrawal_leaves_newer_explicit_disposition(self):
        lease=store.execute("work_claim",self.key,"mcp","Worker")
        store.execute("work_ask",dict(self.key,token=lease["token"],message="Please confirm."),"mcp","Worker")
        reply=self.write("chat_post",**self.key,message="Old reply")["seq"]
        record=self.write("comment_get",**self.key)
        changed=self.write("comment_update",**self.key,version=record["version"],changes={"status":"unaddressed"})
        chosen=self.write("comment_update",**self.key,version=changed["version"],changes={"status":"handoff"})
        self.assertEqual(self.write("chat_delete",**self.key,seq=reply)["work"]["phase"],"queued")
        self.assertEqual(self.write("comment_get",**self.key)["version"],chosen["version"])

    def test_read_delete_race_has_one_outcome(self):
        token=store.execute("work_claim",self.key,"mcp","Worker")["token"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for i in range(12):
                seq=self.write("chat_post",**self.key,message=f"Instruction {i}")["seq"]
                start=threading.Barrier(2)
                def receive():
                    start.wait()
                    return store.execute("chat_list",dict(self.key,after=seq-1,token=token),"mcp","Worker")
                def remove():
                    start.wait()
                    try:return self.write("chat_delete",**self.key,seq=seq)["deleted"]
                    except store.Problem as exc:
                        self.assertEqual(exc.status,409);return False
                delivery=pool.submit(receive);deletion=pool.submit(remove)
                self.assertEqual(bool(delivery.result()),not deletion.result())

    def test_legacy_worker_reply_migrates_across_historical_numbers(self):
        first=self.write("chat_post",**self.key,message="Before old worker response")["seq"]
        self.write("comment_renumber",**self.key,version=1,new_id="NEW")
        worker=store.execute("work_claim",self.key,"mcp","Worker")
        store.execute("chat_post",dict(self.key,token=worker["token"],message="Received first message"),"mcp","Worker")
        uncertain=self.write("chat_post",**self.key,message="Before old worker release")["seq"]
        store.execute("work_release",dict(self.key,token=worker["token"]),"mcp","Worker")
        second=self.write("chat_post",**self.key,message="Unprocessed")["seq"]
        with store.connection(True) as db:
            db.execute("DROP TABLE chat_delivery")
            db.execute("PRAGMA user_version=0")
        store.initialize()
        rows={m["seq"]:m for m in evidence.context("rv","NEW")["chat"]}
        self.assertEqual((rows[first]["delivery"],rows[second]["delivery"]),("received","pending"))
        self.assertEqual(rows[uncertain]["delivery"],"prior_work")
        with self.assertRaises(store.Problem) as protected:self.write("chat_delete",**self.key,seq=uncertain)
        self.assertEqual(protected.exception.status,409)
        store.execute("work_claim",self.key,"mcp","Worker")
        self.assertTrue(all(m["delivery"]!="prior_work" for m in store.execute("chat_list",self.key,"mcp","Worker")))

    def test_atomic_claim_and_overlapping_updates(self):
        def race(n):
            try:
                return store.execute("work_claim",self.key,"mcp",f"Agent {n}")["token"]
            except store.Problem as exc:
                self.assertEqual(exc.status,409)
        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
            self.assertEqual(sum(bool(t) for t in pool.map(race,range(96))),1)
        def update(n):
            try:
                self.write("comment_update",**self.key,version=1,changes={"notes":str(n)})
                return 1
            except store.Problem as exc:
                self.assertEqual(exc.status,409)
                return 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
            self.assertEqual(sum(pool.map(update,range(96))),1)
        with store.connection(True) as db:db.execute("UPDATE work_claims SET expires=0")
        self.assertEqual(store.execute("work_list",{"review":"rv","phase":"queued"})[0]["id"],"C")
        self.assertIn("token",store.execute("work_claim",self.key,"mcp","Next"))

    def test_changes_take_turns_in_the_order_they_arrive(self):
        turns=store.Turns();order=[]
        self.assertTrue(turns.take(1))
        def change(n):
            if turns.take(5):
                order.append(n);time.sleep(.005);turns.give()
        threads=[]
        for n in range(6):
            thread=threading.Thread(target=change,args=(n,));thread.start();threads.append(thread)
            deadline=time.monotonic()+5
            while len(turns.line)<=n and time.monotonic()<deadline:time.sleep(.001)       # in line before the next one asks
            self.assertEqual(len(turns.line),n+1)
        self.assertFalse(turns.take(.05),"a change that has waited long enough is turned away")
        self.assertEqual(len(turns.line),6,"and no longer stands in line")
        turns.give()
        for thread in threads:thread.join(5)
        self.assertEqual(order,list(range(6)),"first come, first served")
        self.assertFalse(turns.taken or turns.line)
        self.assertTrue(turns.take(0))
        # A wait that is cut short leaves the line, and passes on a turn that reached it at that very moment.
        with patch.object(threading.Event,"wait",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):turns.take(1)
        self.assertEqual((len(turns.line),turns.taken),(0,True))
        def handed_over_then_cut_short(*_):
            turns.give()
            raise KeyboardInterrupt
        with patch.object(threading.Event,"wait",side_effect=handed_over_then_cut_short),self.assertRaises(KeyboardInterrupt):turns.take(1)
        self.assertEqual((len(turns.line),turns.taken),(0,False))
        def handed_over_as_the_wait_ran_out(*_):
            turns.give()
            return False
        self.assertTrue(turns.take(0))
        with patch.object(threading.Event,"wait",side_effect=handed_over_as_the_wait_ran_out):self.assertTrue(turns.take(1),"the turn arrived just in time, so it is kept")
        self.assertEqual((len(turns.line),turns.taken),(0,True));turns.give()
        # The service saves through those turns. Reading never waits, and a change that cannot get in says so.
        held,release=threading.Event(),threading.Event()
        def saving():
            with store.connection(True):
                held.set();release.wait(10)
        thread=threading.Thread(target=saving);thread.start()
        try:
            self.assertTrue(held.wait(5))
            self.assertEqual(store.execute("markups_list",dict(review="rv"),"api","Reader"),[])
            box=dict(doc="P",page=1,type="rectangle",rect=[.1,.1,.2,.2])
            with patch.object(store,"WRITE_PATIENCE",.2),self.assertRaises(store.Problem) as turned:
                self.write("markup_create",review="rv",markup=box)
            self.assertEqual(turned.exception.status,503);self.assertIn("busy",str(turned.exception))
            waiting=concurrent.futures.ThreadPoolExecutor(1).submit(self.write,"markup_create",review="rv",markup=box)
            deadline=time.monotonic()+5
            while not store.WRITE_TURNS.line and time.monotonic()<deadline:time.sleep(.001)
            self.assertFalse(waiting.done(),"the change waits for the one being saved")
        finally:
            release.set();thread.join(5)
        self.assertEqual(waiting.result(5)["version"],1)
        self.assertFalse(store.WRITE_TURNS.taken or store.WRITE_TURNS.line,"a refused or failed change gives its turn back")
        with self.assertRaises(ZeroDivisionError),store.connection(True):1/0
        self.assertFalse(store.WRITE_TURNS.taken)

    def test_paging_and_incremental_reads(self):
        with store.connection(True) as db:
            for n in range(540):
                store.event(db,"Engineer","dashboard","rv","C","chat.message",dict(text=str(n),role="human",kind="message",request_id=str(n)))
        self.assertEqual(len(evidence.context(**self.key)["chat"]),540)
        snapshot=store.execute("review_sync",{"review":"rv"})
        def poll(_):
            out=store.execute("review_sync",{"review":"rv","after":snapshot["seq"]})
            self.assertEqual(set(out),{"seq","leases","layout"})
        with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
            list(pool.map(poll,range(600)))
        self.source("N2","addendum.txt",b"Later")
        self.assertEqual(len(store.execute("review_sync",{"review":"rv","after":snapshot["seq"]})["docs"]),3)

    def test_renumber_preserves_pin_claim_chat_history_and_references(self):
        original=self.write("comment_get",**self.key)
        self.write("comment_create",review="rv",comment=dict(id="R",text="See C in the log",linked=["C"]))
        claim=store.execute("work_claim",self.key,"mcp","Worker")
        args=dict(self.key,token=claim["token"])
        message=dict(args,message="Inspect the pin",request_id="first")
        seq=store.execute("chat_post",message,"mcp","Worker")["seq"]
        with self.assertRaises(store.Problem) as owned:
            self.write("comment_renumber",**self.key,version=1,new_id="PL-006")
        self.assertEqual(owned.exception.status,409)
        renamed=store.execute("comment_renumber",dict(args,version=1,new_id="PL-006"),"mcp","Worker")
        self.assertEqual(renamed,dict(original,id="PL-006",version=2))
        self.assertEqual(self.write("comment_get",**self.key),renamed)
        self.assertEqual(self.write("comment_get",review="rv",id="R")["linked"],["PL-006"])
        self.assertEqual(self.write("comment_get",review="rv",id="R")["text"],"See C in the log")
        self.assertEqual(evidence.context("rv","R")["linked"][0],renamed)
        self.assertEqual(evidence.context("rv","C")["comment"],renamed)
        self.assertEqual(store.execute("chat_post",dict(message,id="PL-006"),"mcp","Worker")["seq"],seq)
        self.assertEqual(self.write("chat_wait",**self.key,timeout=0)["messages"][0]["seq"],seq)
        self.assertEqual(self.write("work_list",review="rv")[0]["last_message"],seq)
        self.assertEqual(store.execute("work_heartbeat",args,"mcp","Worker")["id"],"PL-006")
        history=self.write("events_list",review="rv",id="PL-006")
        self.assertEqual(history[0]["entity"],"C")
        self.assertEqual(history[-1]["changes"],dict(old_id="C",new_id="PL-006",doc="P",page=1,x=.2,y=.4))
        self.assertEqual(self.write("review_sync",review="rv")["aliases"],{"C":"PL-006"})
        with store.connection() as db:self.assertEqual(list(db.execute("PRAGMA foreign_key_check")),[])

    def test_delete_preserves_history_removes_links_and_honors_claim(self):
        self.write("chat_post",**self.key,message="Review the original pin.")
        self.write("comment_create",review="rv",comment=dict(id="OTHER",text="Related to C",linked=["C"]))
        previous=self.write("comment_renumber",**self.key,version=1,new_id="PL-007")
        claimed=store.execute("work_claim",self.key,"mcp","Worker")
        before=self.write("review_sync",review="rv")
        for version,token,actor in ((1,claimed["token"],"Worker"),(2,"","Engineer"),(2,claimed["token"],"Outsider")):
            with self.assertRaises(store.Problem) as held:
                store.execute("comment_delete",dict(self.key,token=token,version=version),"api",actor)
            self.assertEqual(held.exception.status,409)
        self.assertEqual(self.write("review_sync",review="rv")["seq"],before["seq"])
        receipt=store.execute("comment_delete",dict(self.key,version=2,token=claimed["token"]),"mcp","Worker")
        self.assertEqual(receipt,dict(deleted=True,id="PL-007",version=2,doc="P",page=1,x=.2,y=.4))
        after=self.write("review_sync",review="rv",after=before["seq"])
        self.assertEqual(after["aliases"],{})
        self.assertEqual(after["work"],[])
        self.assertEqual([(r["id"],r["version"],r["linked"],r["text"]) for r in after["rows"]],[("OTHER",3,[],"Related to C")])
        for id in ("C","PL-007"):
            with self.assertRaises(store.Problem) as gone:self.write("comment_get",review="rv",id=id)
            self.assertEqual(gone.exception.status,404)
            history=self.write("events_list",review="rv",id=id)
            self.assertTrue(any(e["action"]=="chat.message" for e in history))
            last=history[-1]
            self.assertEqual((last["action"],last["entity"],last["actor"]),("comment.delete","PL-007","Worker"))
            self.assertEqual(last["changes"]["before"],previous)
            with self.assertRaises(store.Problem):self.write("comment_create",review="rv",comment=dict(id=id,text="Reused"))
            with self.assertRaises(store.Problem):self.write("comment_renumber",review="rv",id="OTHER",version=3,new_id=id)
            with self.assertRaises(store.Problem):self.write("comment_update",review="rv",id="OTHER",version=3,changes=dict(linked=[id]))
            imp=self.write("comments_import",review="rv",comments=[dict(id=id,text="Reimported")],dry_run=False)
            self.assertEqual(imp["skipped"],[id])
        renumbered=self.write("comment_renumber",review="rv",id="OTHER",version=3,series="PL-")
        self.assertEqual(renumbered["id"],"PL-008")
        with store.connection() as db:self.assertEqual(list(db.execute("PRAGMA foreign_key_check")),[])

    def test_deleted_native_markup_and_carry_forward_stay_removed(self):
        imported=self.write("pdf_import",review="rv",id="P",dry_run=False)["added"][0]
        self.write("comment_renumber",review="rv",id=imported,version=1,new_id="P-12")
        self.write("comment_delete",review="rv",id=imported,version=2)
        self.assertEqual(self.write("pdf_import",review="rv",id="P",dry_run=False)["added"],[])
        with store.connection() as db:
            self.assertEqual([r["id"] for r in store.retired_source_comments(db,"rv","P")],["P-12"])
        self.write("review_create",project="proj",id="next",name="Next")
        args=dict(review="next",from_review="rv",dry_run=False)
        dest=self.write("carry_forward",**args)["items"][0]["id"]
        self.write("comment_delete",review="next",id=dest,version=1)
        self.write("comment_renumber",**self.key,version=1,new_id="C-NEW")
        self.assertEqual(self.write("carry_forward",**args)["items"],[])
        self.assertEqual(self.write("comments_list",review="next"),[])
        # A number belongs to its own review; a different review can still use it.
        self.assertEqual(self.write("comment_create",review="next",comment=dict(id="P-12",text="Other review"))["id"],"P-12")

    def test_concurrent_delete_is_atomic_for_an_off_sheet_comment(self):
        self.write("comment_create",review="rv",comment=dict(id="OFF",text="Transmittal note."))
        req=dict(review="rv",id="OFF",version=1)
        def remove(_):
            try:return self.write("comment_delete",**req)["deleted"]
            except store.Problem as gone:
                self.assertEqual(gone.status,404)
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(remove,range(16))),1)
        history=self.write("events_list",review="rv",id="OFF")
        self.assertEqual([e["action"] for e in history],["comment.create","comment.delete"])
        self.assertEqual(history[-1]["changes"]["before"]["page"],None)

    def test_renumber_reserves_ids_and_preserves_carry_forward(self):
        self.write("review_create",project="proj",id="next",name="Next")
        carry=dict(review="next",from_review="rv",ids=["C"],dry_run=False)
        dest=self.write("carry_forward",**carry)["items"][0]["id"]
        self.write("comment_renumber",review="next",id=dest,version=1,new_id="C")
        self.write("comment_renumber",**self.key,version=1,new_id="PL-105")
        self.write("comment_renumber",**self.key,version=2,new_id="FINAL-1")
        self.assertEqual(self.write("review_sync",review="rv")["aliases"],{"C":"FINAL-1","PL-105":"FINAL-1"})
        self.assertEqual([r["id"] for r in self.write("comments_list",review="rv",query="pl-105")],["FINAL-1"])
        self.assertEqual(self.write("carry_forward",**carry)["items"],[])
        self.assertEqual(self.write("carry_forward",**dict(carry,ids=["FINAL-1"]))["items"],[])
        self.assertEqual(self.write("comments_import",review="rv",comments=[dict(id="C",text="Check dimension.")],dry_run=False)["skipped"],["C"])
        self.write("comment_create",review="rv",comment=dict(id="NEW",text="Manually placed pin",linked=["C"]))
        self.assertEqual(self.write("comment_get",review="rv",id="NEW")["linked"],["FINAL-1"])
        for id in ("C","PL-105","FINAL-1"):
            with self.assertRaises(store.Problem) as collision:
                self.write("comment_renumber",review="rv",id="NEW",version=1,new_id=id)
            self.assertEqual(collision.exception.status,409)
        with self.assertRaises(store.Problem):
            self.write("comment_create",review="rv",comment=dict(id="C",text="Duplicate"))
        renamed=self.write("comment_renumber",review="rv",id="NEW",version=1,series="PL-")
        self.assertEqual(renamed["id"],"PL-106")
        with self.assertRaises(store.Problem) as stale:
            self.write("comment_renumber",review="rv",id="NEW",version=1,new_id="PL-300")
        self.assertEqual(stale.exception.status,409)
        self.write("comment_renumber",**self.key,version=3,new_id="C")
        self.assertEqual(self.write("comment_get",review="rv",id="PL-105")["id"],"C")
        self.assertEqual(self.write("comment_get",review="rv",id="NEW")["linked"],["C"])

    def test_next_pin_series_is_atomic_and_keeps_padding(self):
        self.write("comment_create",review="rv",comment=dict(id="S-009",text="A numbered pin"))
        for n in range(12):
            self.write("comment_create",review="rv",comment=dict(id=f"QC-{n}",text="A manually placed pin"))
        def allocate(n):
            return self.write("comment_renumber",review="rv",id=f"QC-{n}",version=1,series="S-")["id"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            self.assertEqual(set(pool.map(allocate,range(12))),{f"S-{n:03}" for n in range(10,22)})
        for args in ({},{"new_id":"bad number"},{"new_id":"S-1","series":"S-"},{"series":""}):
            with self.assertRaises(store.Problem):self.write("comment_renumber",**self.key,version=1,**args)
        self.assertEqual(self.write("comment_get",**self.key)["version"],1)
        # The manual Add pin path retries a generated number that appeared in a prior review event.
        self.write("comment_create",review="rv",comment=dict(id="QC-ABCD1234",text="Earlier pin"))
        self.write("comment_renumber",review="rv",id="QC-ABCD1234",version=1,new_id="P-100")
        with patch.object(store,"newkey",side_effect=["abcd1234","deadbeef"]):
            fresh=self.write("comment_create",review="rv",comment=dict(text="New manual pin"))
        self.assertEqual(fresh["id"],"QC-DEADBEEF")

    def test_search_uses_register_fields_and_filters_before_paging(self):
        self.write("comment_create",review="rv",comment=dict(id="LEG-2",text="Second note",title="Sidewalk legend"))
        self.write("comment_create",review="rv",comment=dict(id="ALT-1",text="Third note",notes="Revisit the SIDEWALK detail",meta={"category":"Revision cloud"}))
        def ids(**filters):return [r["id"] for r in self.write("comments_list",review="rv",**filters)]
        self.assertEqual(ids(query="SiDeWalK",page=None,status="unaddressed"),["LEG-2","ALT-1"])
        self.assertEqual(ids(query="sidewalk",offset=1,limit=1),["ALT-1"])
        self.assertEqual(ids(query="leg-2"),["LEG-2"])
        self.assertEqual(ids(query="revision cloud"),["ALT-1"])
        self.assertEqual(ids(query="dimension",doc="P",page=1,ai=True),["C"])
        self.assertEqual(ids(query="dimension",page=None),[])

    def test_evidence_formats(self):
        out=evidence.page_read("rv","P",crop=[.01,.01,.95,.95])
        self.assertIn("Check sidewalk width",out["text"])
        self.assertTrue(out["image"].startswith("data:image/jpeg;base64,"))
        with self.assertRaises(store.Problem): evidence.page_read("rv","P",page=2)
        with self.assertRaises(store.Problem): evidence.page_read("rv","P",crop=[1,1,0,0])
        self.source("M","mail.eml",b"Subject: direction\r\nContent-Type: text/plain\r\n\r\nCheck revision B.")
        self.assertIn("revision B",evidence.page_read("rv","M")["text"])
        with fitz.open() as pdf:
            self.source("I","thumbnail.png",pdf.new_page().get_pixmap().tobytes("png"))
        self.assertIn("image",evidence.page_read("rv","I"))
        wb=openpyxl.Workbook()
        for i in range(44): wb.active.append([i])
        b=io.BytesIO();wb.save(b);self.source("X","register.xlsx",b.getvalue())
        r=evidence.page_read("rv","X",offset=20)
        self.assertEqual((r["next_offset"],r["rows"][0]),(40,["20"]))
        with self.assertRaises(store.Problem): evidence.page_read("rv","NOMATCH")

    def test_backup_restore_and_corrupt_attachment(self):
        archive=self.root/"review.zip"
        recovery.backup(archive)
        self.assertEqual(recovery.restore(archive,self.root/"restored")["sources"],2)
        with self.assertRaises(store.Problem):recovery.restore(archive,self.root/"restored")
        with self.assertRaises(store.Problem):recovery.backup(archive)
        corrupt=self.root/"bad.zip"
        with zipfile.ZipFile(archive) as src,zipfile.ZipFile(corrupt,"w") as dst:
            for name in src.namelist():dst.writestr(name,b"broken" if name.startswith("files/") else src.read(name))
        with self.assertRaises(store.Problem):recovery.restore(corrupt,self.root/"failed")
        self.assertFalse((self.root/"failed").exists())

    def run_worker(self,call):
        account=Mock(generation=0,lock=agent.threading.RLock())
        claim=store.execute("work_claim",self.key,"embedded",agent.ACTOR)
        agent.CAPACITY.acquire()
        with patch.object(agent,"stream_call",side_effect=call):
            agent.work("rv","C","fixture-model",claim["token"],account,0)

    @staticmethod
    def output(name,**args):
        return [dict(type="function_call",call_id="tool-"+name,name=name,arguments=json.dumps(args))]

    def test_review_from_evidence_to_human_disposition(self):
        self.write("chat_post",**self.key,message="Check supporting note N.")
        def call(token,model,inputs):
            if len(inputs)==1:
                self.assertIn("Check supporting note N.",inputs[0]["content"][0]["text"])
                self.assertTrue(any(x["type"]=="input_image" for x in inputs[0]["content"]))
                return self.output("read_source",id="N")
            self.assertIn("Fixture note only.",str(inputs[-1]))
            return self.output("submit_proposal",action="Verify the marked dimension.",response="We propose revising the label.",
                               references=[{"id":"P","page":1},{"id":"N","page":1}])
        self.run_worker(call)
        row=store.execute("comment_get",self.key)
        self.assertEqual((row["status"],row["response"]),("needs_input",""))
        self.assertIn("/file/rv/P#page=1",store.execute("chat_list",self.key)[-1]["text"])
        self.write("chat_post",**self.key,message="Please revise.",request_id="retry")
        self.write("chat_post",**self.key,message="Please revise.",request_id="retry")
        self.assertEqual(store.execute("work_list",{"review":"rv"})[0]["phase"],"queued")
        self.assertEqual(len(store.execute("chat_list",self.key)),3)
        token=store.execute("work_claim",self.key,"mcp","Other")["token"]
        with self.assertRaises(store.Problem) as ctx:
            store.execute("comment_update",dict(self.key,token=token,version=row["version"]+1,
                          changes={"status":"closed","response":"Approved"}),"mcp","Other")
        self.assertEqual(ctx.exception.status,403)

    def test_concurrent_feedback_discards_stale_proposal(self):
        def update(*args):
            self.write("chat_post",**self.key,message="Use revised evidence.")
            return self.output("ask_reviewer",question="Old question")
        self.run_worker(update)
        log=store.execute("chat_list",self.key)
        self.assertTrue(next(m for m in log if m["text"]=="Use revised evidence.")["deletable"])
        self.assertNotIn("Old question",[m["text"] for m in log])
        self.assertIn("changed",log[-1]["text"])
        self.assertEqual(store.execute("work_list",{"review":"rv"})[0]["phase"],"queued")

    def test_worker_failure_and_citation_validation(self):
        def fail(*args):raise auth.provider_problem("subscription_sharing_usage_limit_exceeded",429)
        self.run_worker(fail)
        self.assertIn("usage limit",store.execute("chat_list",self.key)[-1]["text"])
        self.assertEqual(store.execute("work_list",{"review":"rv"})[0]["phase"],"queued")
        with self.assertRaises(store.Problem):agent.proposal("rv",dict(action="Do",response="Done",references=[{"id":"N","page":1}]),{})


class AccountCase(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.account=auth.Account(Path(self.temp.name)/"credentials")
        self.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        keys=patch("jwt.PyJWKClient.get_signing_key_from_jwt",return_value=Mock(key=self.key.public_key()))
        keys.start();self.addCleanup(keys.stop)
        self.callback="http://127.0.0.1:8743/auth/callback"

    def begin(self):
        url=self.account.start(self.callback,"")["url"]
        self.assertEqual(urlsplit(url).netloc,"auth.openai.com")
        return {k:v[0] for k,v in parse_qs(urlsplit(url).query).items()}

    def tokens(self,q,**overrides):
        claims=dict(sub="example",iat=int(time.time()),exp=int(time.time())+500,iss=auth.ISSUER,aud="client-fixture",nonce=q["nonce"])
        claims.update(overrides)
        return dict(access_token="fixture-access",refresh_token="fixture-refresh",id_token=jwt.encode(claims,self.key,algorithm="RS256"),
                    expires_in=1000,scope=auth.SCOPES)

    def finish(self,q,t):
        with patch.object(auth,"remote",return_value=t) as exchange:
            self.account.finish(dict(state=q["state"],client_id="client-fixture",code="fixture"))
            form=exchange.call_args.kwargs["form"]
            challenge=auth.base64.urlsafe_b64encode(auth.hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
            self.assertEqual(challenge,q["code_challenge"])

    def test_verified_grant_storage_refresh_and_logout(self):
        q=self.begin();self.finish(q,self.tokens(q))
        self.assertTrue(self.account.status()["sharing"])
        self.assertNotIn("fixture-access",str(self.account.status()))
        if auth.os.name=="nt":self.assertNotIn(b"fixture-access",self.account.path.read_bytes())
        other=auth.Account(self.account.path)
        self.assertEqual(other.token(),"fixture-access")
        state=other.read();state["profiles"]["client-fixture"]["expires"]=0;other.save(state)
        with patch.object(auth,"remote",return_value=dict(access_token="new",refresh_token="rotated",expires_in=3600)):
            self.assertEqual(other.token(),"new")
        with patch.object(auth,"remote",side_effect=[{"revocation_endpoint":auth.ISSUER+"/revoke"},{}]) as calls:
            other.logout()
            self.assertEqual(calls.call_args.kwargs["form"]["token"],"rotated")
        self.assertFalse(other.status()["signed_in"])
        self.assertEqual(other.status()["selected"],"client-fixture")

    def test_identity_scope_declined_and_validation(self):
        for invalid in ({"nonce":"wrong"},{"aud":"wrong"},{"iss":"wrong"},{"exp":1}):
            q=self.begin()
            with self.assertRaises(store.Problem):self.finish(q,self.tokens(q,**invalid))
            self.assertFalse(self.account.status()["signed_in"])
        q=self.begin()
        with self.assertRaises(store.Problem):self.account.finish(dict(state="unknown",code="missing"))
        self.assertIn(q["state"],self.account.pending)
        with self.assertRaises(store.Problem):self.account.finish(dict(state=q["state"],error="access_denied"))
        with self.assertRaises(store.Problem):self.account.finish(dict(state=q["state"],code="replay"))
        q=self.begin();t=self.tokens(q);t["scope"]="openid email";self.finish(q,t)
        self.assertTrue(self.account.status()["signed_in"])
        self.assertFalse(self.account.status()["sharing"])
        with self.assertRaises(store.Problem):self.account.token()

    def test_stream_completion_and_failure(self):
        for event in [None,{"type":"response.incomplete"},{"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}]:
            data=b"" if event is None else b"data: "+json.dumps(event).encode()+b"\n"
            with patch.object(auth,"remote",return_value=io.BytesIO(data)),self.assertRaises(store.Problem):
                agent.stream_call("fixture","model",[])
        with patch.object(auth,"remote",return_value=io.BytesIO(b'data: {"type":"response.completed","response":{"output":[]}}\n')) as api:
            self.assertEqual(agent.stream_call("fixture","model",[]),[])
            self.assertEqual((api.call_args.kwargs["body"]["store"],api.call_args.kwargs["body"]["stream"]),(False,True))

    def test_browser_and_callback_are_bound_to_same_profile(self):
        server=qc.LocalServer(("127.0.0.1",0),qc.Handler)
        with self.assertRaises(OSError):
            with qc.LocalServer(server.server_address,qc.Handler):pass
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        manager=qc.BrowserAccounts()
        manager.install=self.account
        origin=f"http://127.0.0.1:{server.server_port}"
        def browser():
            return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        def post(client,op,body=None):
            req=urllib.request.Request(origin+"/api/"+op, json.dumps(body or {}).encode(),
                                       {"Origin":origin,"Content-Type":"application/json"})
            with client.open(req) as response:return json.load(response)
        a,b=browser(),browser()
        with patch.object(qc,"BROWSER_ACCOUNTS",manager):
            self.assertFalse(post(a,"chatgpt_status")["signed_in"])
            self.assertFalse(post(b,"chatgpt_status")["signed_in"])
            url=post(a,"chatgpt_login")["url"]
            q={k:v[0] for k,v in parse_qs(urlsplit(url).query).items()}
            callback=q["redirect_uri"]+"?code=fixture&client_id=client-fixture&state="+q["state"]
            with b.open(callback) as rejected:self.assertIn(b"expired or was replaced",rejected.read())
            with patch.object(auth,"remote",return_value=self.tokens(q)),a.open(callback) as accepted:
                self.assertIn(b"account is connected",accepted.read())
            self.assertTrue(post(a,"chatgpt_status")["sharing"])
            self.assertFalse(post(b,"chatgpt_status")["sharing"])
            with self.assertRaises(urllib.error.HTTPError) as rejected_run:
                post(b,"chatgpt_run",dict(review="rv",id="C",model="fixture"))
            rejected_run.exception.close()
            with self.assertRaises(store.Problem):
                qc.call(origin,"chatgpt_status",{},"agent","mcp")


if __name__=="__main__":
    unittest.main()

