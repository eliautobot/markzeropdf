"""Workspace, batch-edit and PDF-scan regression tests using disposable records."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch

import pymupdf as fitz
import qc
import store
import workspace_agent as wa


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        data=patch.object(store,"DATA",self.root/"data");data.start();self.addCleanup(data.stop)
        store.initialize()
        self.account=Mock(path=self.root/"browser",generation=1,lock=threading.RLock())
        self.account.status.return_value={"sharing":True}
        self.session=self.op("assistant_new")["id"]
        self.project=self.write("project_create",name="Bridge",details={"number":"B7","instructions":"Use station and offset."})["id"]
        self.review=self.write("review_create",project=self.project,name="30 percent")["id"]

    def write(self,op,**args):return store.execute(op,args,"dashboard","Reviewer")
    def op(self,op,**args):return qc.WORKSPACE_ASSISTANT.endpoint(op,dict(session=getattr(self,"session",""),**args),self.account,"Reviewer")
    def run_turn(self,call,context=None):
        id=store.newkey()
        with patch.object(wa,"model_output",side_effect=call):
            self.op("assistant_send",id=id,model="fixture",effort="high",message="Review the plan",context=context or {"project":self.project,"review":self.review})
            worker=next((t for t in threading.enumerate() if t.name=="markzeropdf-turn-"+id),None)
            if worker:self.addCleanup(worker.join,6)
            for _ in range(300):
                turns=self.op("assistant_get")["turns"]
                if turns and turns[-1]["status"]!="running":return turns[-1]
                time.sleep(.02)
        self.fail("Worker did not finish")
    @staticmethod
    def call(name,args):return {"type":"function_call","name":name,"call_id":store.newkey(),"arguments":json.dumps(args)}
    @staticmethod
    def answer():return [{"type":"message","content":[{"type":"output_text","text":"Reviewed requested actions."}]}]

    def test_withdraw_message_as_workspace_assistant(self):
        key=dict(review=self.review,id="NORTH")
        self.write("comment_create",review=self.review,comment=dict(id="NORTH",text="North arrow",status="handoff",ai=True))
        original=store.execute("chat_post",dict(key,message="Move the north arrow."),"workspace-assistant","Assistant")["seq"]
        keep=self.write("chat_post",**key,message="Keep the legend.")["seq"]
        def model(account,g,m,e,payload,on_text=None):
            results=[item for item in payload["input"] if item.get("type")=="function_call_output"]
            if not results:
                spec=next(t["parameters"] for t in payload["tools"] if t["name"]=="chat_delete")
                self.assertEqual(set(spec["required"]),{"review","id","seq"})
                self.assertEqual(spec["properties"]["seq"]["type"],"integer")
                return [self.call("chat_list",key)]
            if len(results)==1:
                messages=json.loads(results[0]["output"][0]["text"])
                match=next(m for m in messages if m["text"]=="Move the north arrow.")
                self.assertEqual((match["delivery"],match["deletable"],match["seq"]),("pending",True,original))
                return [self.call("chat_delete",dict(key,seq=match["seq"]))]
            return self.answer()
        result=self.run_turn(model,dict(review=self.review,comment="NORTH"))
        self.assertEqual(result["status"],"applied",result.get("answer"))
        self.assertEqual(result["summary"],[dict(review=self.review,id="NORTH",action="chat.delete",fields=dict(seq=original,text="Move the north arrow."))])
        self.assertEqual([m["seq"] for m in self.write("chat_list",**key)],[keep])
        self.assertEqual(self.write("comment_get",**key)["text"],"North arrow")
        self.assertTrue(any(s["op"]=="chat.delete" and s["target"].get("field")=="chat" for s in result["steps"]))

    def test_receive_instruction_after_assistant_previews_deletion(self):
        key=dict(review=self.review,id="WAIT")
        self.write("comment_create",review=self.review,comment=dict(id="WAIT",text="Check drainage",status="handoff",ai=True))
        seq=self.write("chat_post",**key,message="Check the inlet.")["seq"]
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("chat_delete",dict(key,seq=seq)),self.call("request_approval",{})]
            return self.answer()
        result=self.run_turn(model)
        self.assertEqual(result["status"],"pending",result.get("answer"))
        token=store.execute("work_claim",key,"mcp","Assigned worker")["token"]
        store.execute("chat_list",dict(key,token=token),"mcp","Assigned worker")
        self.assertEqual(self.op("assistant_confirm",id=result["id"])["status"],"needs_input")
        saved=self.write("chat_list",**key)
        self.assertEqual([(m["seq"],m["deletable"]) for m in saved],[(seq,False)])

    def test_model_chat_pagination_preserves_message_identity(self):
        data=[{"seq":i,"text":"notes "*600,"deletable":True} for i in range(1,9)]
        def read(op,args):return [m for m in data if m["seq"]>args.get("after",0)]
        cursor=0
        collected=[]
        while True:
            part=wa.model_chat_list({"after":cursor},read)
            if isinstance(part,list):
                collected.extend(part)
                break
            collected.extend(part["messages"])
            self.assertGreater(part["next_after"],cursor)
            cursor=part["next_after"]
        self.assertEqual(collected,data)

    def test_assistant_deletes_named_duplicates_across_sheet_filters(self):
        with fitz.open() as pdf:
            pdf.new_page();pdf.new_page()
            self.write("source_add",review=self.review,id="DOC",name="plans.pdf",content=base64.b64encode(pdf.tobytes()).decode())
        self.write("comment_create",review=self.review,comment=dict(id="KEEP",text="Combined comment",doc="DOC",page=1,x=.1,y=.3))
        ids=["DUP-"+str(n) for n in range(1,5)]
        for i,cid in enumerate(ids):
            position=dict(doc="DOC",page=2,x=.4,y=.2) if i==0 else {}
            self.write("comment_create",review=self.review,comment=dict(id=cid,text="Duplicate",**position))
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                tools={t["name"]:t for t in payload["tools"]}
                spec=tools["comment_delete"]["parameters"]
                self.assertEqual(set(spec["required"]),{"review","id","version"})
                self.assertNotIn("token",spec["properties"])
                return [self.call("comment_get",dict(review=self.review,id=cid)) for cid in ids]
            calls=[c for c in payload["input"] if c.get("type")=="function_call_output"]
            if len(calls)==4:
                return [self.call("comment_delete",{k:r[k] for k in ("id","version")}|dict(review=self.review))
                        for r in (json.loads(c["output"][0]["text"]) for c in calls)]
            return self.answer()
        pending=self.run_turn(model,dict(review=self.review,project=self.project,doc="DOC",page=1,mode="sheet",comment="KEEP"))
        self.assertEqual(pending["status"],"pending",pending["answer"])
        self.assertEqual([s["id"] for s in pending["summary"] if s["action"]=="comment.delete"],ids)
        self.assertEqual({c["id"] for c in self.write("comments_list",review=self.review)},set(ids+["KEEP"]))
        pic=self.op("assistant_preview",id=pending["id"],index=0)
        self.assertEqual((pic["source"],pic["page"],pic["x"],pic["y"]),("DOC",2,.4,.2))
        confirmed=self.op("assistant_confirm",id=pending["id"],via="voice")
        self.assertEqual(confirmed["status"],"applied")
        self.assertEqual([c["id"] for c in self.write("comments_list",review=self.review)],["KEEP"])
        removed=[s["target"] for s in confirmed["steps"] if s["op"]=="comment.delete" and s["phase"]=="saved"]
        self.assertEqual([s["comment"] for s in removed],ids)
        self.assertTrue(all(s["field"]=="delete" and "x" not in s and "y" not in s for s in removed))
        self.assertEqual((removed[0]["doc"],removed[0]["page"]),("DOC",2))

    def test_delete_refreshes_claimed_selection_and_stale_batch(self):
        for cid in ("A","B"):
            self.write("comment_create",review=self.review,comment=dict(id=cid,text="Check"))
        def batch(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("comment_delete",dict(review=self.review,id=cid,version=1)) for cid in ("A","B")]
            return self.answer()
        pending=self.run_turn(batch);self.assertEqual(pending["status"],"pending")
        self.write("comment_update",review=self.review,id="B",version=1,changes={"notes":"Updated elsewhere"})
        self.assertEqual(self.op("assistant_confirm",id=pending["id"])["status"],"needs_input")
        self.assertEqual([c["id"] for c in self.write("comments_list",review=self.review)],["A","B"])
        self.write("comment_create",review=self.review,comment=dict(id="WORK",text="Duplicate",status="handoff",ai=True))
        ctx=dict(review=self.review,project=self.project,comment="WORK")
        def single(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("work_claim",dict(review=self.review,id="WORK")),
                        self.call("comment_delete",dict(review=self.review,id="WORK",version=1))]
            return self.answer()
        applied=self.run_turn(single,ctx);self.assertEqual(applied["status"],"applied",applied["answer"])
        with store.connection() as db:self.assertNotIn("comment",wa.selected_records(db,ctx))
        self.assertEqual(self.write("work_list",review=self.review),[])

    def test_marker_only_request_keeps_record_and_page(self):
        with fitz.open() as pdf:
            pdf.new_page()
            self.write("source_add",review=self.review,id="DOC",name="plans.pdf",content=base64.b64encode(pdf.tobytes()).decode())
        self.write("comment_create",review=self.review,comment=dict(id="C",text="Keep this",doc="DOC",page=1,x=.2,y=.7))
        def unpin(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:return [self.call("comment_update",dict(review=self.review,id="C",version=1,changes=dict(x=None,y=None)))]
            return self.answer()
        self.assertEqual(self.run_turn(unpin)["status"],"applied")
        row=self.write("comment_get",review=self.review,id="C")
        self.assertEqual((row["x"],row["y"],row["page"],row["doc"],row["text"]),(None,None,1,"DOC","Keep this"))

    def test_model_comment_search_pages_keep_ids_versions_and_full_lookup(self):
        with fitz.open() as pdf:
            pdf.new_page()
            source=self.write("source_add",review=self.review,name="fixture.pdf",content=base64.b64encode(pdf.tobytes()).decode())
        filters=dict(review=self.review,doc=source["id"],page=1)
        records=[dict(id=store.newkey(),doc=source["id"],page=1,text=f"Check dimension {i}.",notes="context "*180) for i in range(55)]
        records[-1]["text"]="Recheck the headwall."
        self.write("comments_import",review=self.review,comments=records,dry_run=False)
        seen=[]
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:return [self.call("comments_list",filters)]
            reply=json.loads(payload["input"][-1]["output"][0]["text"])
            if isinstance(reply,list):
                self.assertEqual(reply,self.write("comments_list",**filters,query="headwall"))
                return self.answer()
            self.assertEqual(reply["common"],dict(doc=source["id"],page=1,status="unaddressed"))
            self.assertEqual(reply["columns"],["id","version","snippet"])
            self.assertIn("comment_get",reply["detail"])
            self.assertLess(len(store.pack(reply)),4500)
            seen.extend(row[0] for row in reply["rows"])
            if "next_offset" in reply:
                self.assertEqual(reply["next_offset"],len(seen))
                return [self.call("comments_list",dict(filters,offset=reply["next_offset"]))]
            return [self.call("comments_list",dict(filters,query="headwall"))]
        turn=self.run_turn(model)
        self.assertEqual(turn["status"],"applied",turn["answer"])
        self.assertEqual(seen,[r["id"] for r in records])
        last=records[-1]["id"]
        self.write("comment_update",review=self.review,id=last,version=1,changes=dict(notes="Long engineering note. "*600))
        result=wa.model_comment_list(dict(filters,query="headwall"),lambda op,args:self.write(op,**args))
        self.assertEqual(result["rows"],[[last,2,"Recheck the headwall."]])
        self.assertNotIn("next_offset",result)
        self.assertGreater(len(self.write("comment_get",review=self.review,id=last)["notes"]),4200)

    def test_manual_pin_numbers_preview_then_voice_approval(self):
        with fitz.open() as pdf:
            pdf.new_page()
            self.write("source_add",review=self.review,id="DOC",name="sheet.pdf",content=base64.b64encode(pdf.tobytes()).decode())
        self.write("comment_create",review=self.review,comment={"id":"PL-105","text":"Existing"})
        for id,x in (("QC-A",.2),("QC-B",.6)):
            self.write("comment_create",review=self.review,comment=dict(id=id,doc="DOC",page=1,x=x,y=.4,title="Bench",text="Check the bench."))
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                tool=next(t for t in payload["tools"] if t["name"]=="comment_renumber")
                self.assertEqual(set(tool["parameters"]["properties"]),{"review","id","version","series","new_id"})
                return [self.call("comment_renumber",dict(review=self.review,id=id,version=1,series="PL-")) for id in ("QC-A","QC-B")]
            return self.answer()
        turn=self.run_turn(model)
        self.assertEqual(turn["status"],"pending",turn["answer"])
        pairs=[(effect["fields"]["old_id"],effect["id"]) for effect in turn["summary"]]
        self.assertEqual(pairs,[("QC-A","PL-106"),("QC-B","PL-107")])
        for index,(old,new) in enumerate(pairs):
            result=self.op("assistant_preview",id=turn["id"],index=index)
            self.assertEqual((result["text"],result["source"],result["page"]),(old+" → "+new,"DOC",1))
            self.assertEqual(self.write("comment_get",review=self.review,id=old)["id"],old)
        self.assertEqual([s["target"]["comment"] for s in turn["steps"] if s["phase"]=="preview"],["QC-A","QC-B"])
        applied=self.op("assistant_confirm",id=turn["id"],via="voice")
        self.assertEqual((applied["status"],applied["approved_via"]),("applied","voice"))
        self.assertEqual([s["target"]["comment"] for s in applied["steps"] if s["phase"]=="saved"],["PL-106","PL-107"])
        with store.connection() as db:
            for old,new in pairs:
                selected=wa.selected_records(db,dict(review=self.review,comment=old))["comment"]
                self.assertEqual((selected["id"],selected["title"],selected["version"]),(new,"Bench",2))

    def test_renumber_series_conflict_holds_entire_preview(self):
        for id in ("PL-009","QC-A","QC-B"):
            self.write("comment_create",review=self.review,comment={"id":id,"text":"Bench"})
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("comment_renumber",dict(review=self.review,id=id,version=1,series="PL-")) for id in ("QC-A","QC-B")]
            return self.answer()
        pending=self.run_turn(model)
        self.assertEqual(pending["status"],"pending")
        self.write("comment_create",review=self.review,comment={"id":"PL-010","text":"Added elsewhere"})
        result=self.op("assistant_confirm",id=pending["id"])
        self.assertEqual(result["status"],"needs_input")
        remaining={r["id"]:r["version"] for r in self.write("comments_list",review=self.review)}
        self.assertEqual(remaining,dict.fromkeys(("QC-A","QC-B","PL-009","PL-010"),1))

    def test_renumber_link_repair_shows_linked_pins_own_page(self):
        with fitz.open() as pdf:
            pdf.new_page();pdf.new_page()
            self.write("source_add",review=self.review,id="D",name="plan.pdf",content=base64.b64encode(pdf.tobytes()).decode())
        self.write("comment_create",review=self.review,comment=dict(id="QC",text="Pin",doc="D",page=1,x=.3,y=.2))
        self.write("comment_create",review=self.review,comment=dict(id="B",text="Related pin",doc="D",page=2,x=.7,y=.8,linked=["QC"]))
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:return [self.call("comment_renumber",dict(review=self.review,id="QC",version=1,new_id="PL-7"))]
            return self.answer()
        turn=self.run_turn(model)
        places=[s["target"] for s in turn["steps"] if s["phase"]=="preview"]
        self.assertEqual([(p["comment"],p["page"],p["x"]) for p in places],[("B",2,.7),("QC",1,.3)])

    def test_claim_renumber_then_edit_same_record(self):
        self.write("comment_create",review=self.review,comment=dict(id="QC-A",text="Bench",status="handoff",ai=True))
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("work_claim",dict(review=self.review,id="QC-A")),
                        self.call("comment_renumber",dict(review=self.review,id="QC-A",version=1,new_id="B-20")),
                        self.call("comment_update",dict(review=self.review,id="B-20",version=2,changes={"notes":"Measured"}))]
            return self.answer()
        applied=self.run_turn(model)
        self.assertEqual(applied["status"],"applied",applied["answer"])
        record=self.write("comment_get",review=self.review,id="QC-A")
        self.assertEqual((record["id"],record["version"],record["notes"]),("B-20",3,"Measured"))
        self.assertEqual({s["target"]["comment"] for s in applied["steps"] if s["phase"]=="preview"},{"QC-A"})

    def test_initial_turn_has_current_scoped_selection(self):
        with fitz.open() as pdf:
            pdf.new_page();raw=pdf.tobytes()
        self.write("source_add",review=self.review,id="DOC",name="roadway.pdf",label="Roadway",content=base64.b64encode(raw).decode())
        self.write("comment_create",review=self.review,comment=dict(id="C1",title="Legend",text="Shade the symbols",doc="DOC",page=1))
        self.write("comment_update",review=self.review,id="C1",version=1,changes={"status":"pending","notes":"x"*20000})
        ctx=dict(project=self.project,review=self.review,doc="DOC",page=1,mode="sheet",comment="C1",filters={"doc":"DOC","page":1,"status":"pending"})
        def model(account,g,m,e,body,on_text=None):
            supplied=json.loads(body["input"][0]["content"])
            self.assertEqual(supplied["selection"]["filters"],ctx["filters"])
            selected=supplied["selected_records"]
            self.assertEqual(selected["source"],{"id":"DOC","name":"roadway.pdf","label":"Roadway","page_count":1})
            record=selected["comment"]
            self.assertEqual((record["id"],record["title"],record["version"],record["disposition"]),("C1","Legend",2,"Pending review"))
            self.assertEqual(record["truncated_fields"],["notes"]);self.assertLess(len(record["notes"]),20000)
            return self.answer()
        self.assertEqual(self.run_turn(model,ctx)["status"],"applied")
        other=self.write("review_create",project=self.project,name="60 percent")["id"]
        with store.connection() as db:
            self.assertNotIn("comment",wa.selected_records(db,dict(ctx,review=other)))
            self.assertNotIn("comment",wa.selected_records(db,dict(ctx,project="different")))
            self.assertNotIn("comment",wa.selected_records(db,dict(ctx,page=2)))

    def test_context_lookups_stay_at_comment_and_explicit_views_retarget(self):
        self.write("comment_create",review=self.review,comment={"id":"A","text":"Check legend."})
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                return [self.call("comment_get",{"review":self.review,"id":"A"}),
                        self.call("workspace_overview",{}),self.call("sources_list",{"review":self.review}),
                        self.call("comments_list",{"review":self.review})]
            return self.answer()
        turn=self.run_turn(model)
        self.assertEqual(turn["status"],"applied")
        for step in turn["steps"][1:]:
            self.assertEqual(step["target"].get("comment"),"A",step)
            self.assertEqual(step["target"].get("review"),self.review,step)
        view={"project":self.project,"review":self.review,"doc":"OLD","page":4,"comment":"A"}
        wa.update_view(view,{"page":5})
        self.assertEqual(view,{"project":self.project,"review":self.review,"doc":"OLD","page":5})
        wa.update_view(view,{"doc":"NEXT"})
        self.assertNotIn("page",view)
        wa.update_view(view,{"comment":"B"})
        self.assertNotIn("doc",view)
        wa.update_view(view,{"mode":"register"})
        self.assertNotIn("comment",view)
        wa.update_view(view,{"mode":"projects","project":"OTHER"})
        self.assertEqual(view,{"mode":"projects","project":"OTHER"})
        page={}
        wa.update_view(page,{"page":2},{"review":"R","doc":"MAP","page":1})
        self.assertEqual(page,{"review":"R","doc":"MAP","page":2})
        wa.update_view(view,{"review":"R2"})
        self.assertEqual(view,{"review":"R2"})

    def test_session_bulk_stale_approval_and_undo_preview(self):
        for id in ["A","B"]:self.write("comment_create",review=self.review,comment={"id":id,"text":id})
        def model(account,g,m,e,body,on_text=None):
            self.assertEqual(e,"high")
            if len(body["input"])==1:
                self.assertIn("Use station and offset",body["input"][0]["content"])
                return [self.call("comment_update",dict(review=self.review,id=id,version=1,changes={"status":"closed","response":"Verified."})) for id in ["A","B"]]
            return self.answer()
        turn=self.run_turn(model);self.assertEqual(turn["status"],"pending");self.assertEqual(len(turn["summary"]),2)
        self.assertEqual(self.write("comment_get",review=self.review,id="A")["status"],"unaddressed")
        self.write("comment_update",review=self.review,id="B",version=1,changes={"owner":"New reviewer"})
        result=self.op("assistant_confirm",id=turn["id"])
        self.assertEqual(result["status"],"needs_input")
        self.assertTrue(result["answer"].endswith("?"))
        self.assertEqual(len(result["followup"]["requested_changes"]),2)
        self.assertEqual(self.write("comment_get",review=self.review,id="A")["version"],1)
        self.assertEqual(self.op("assistant_confirm",id=turn["id"])["status"],"needs_input")
        self.assertEqual(self.run_turn(lambda *args:self.answer())["status"],"applied")

    def test_scan_new_attached_pdf_and_repeat(self):
        with fitz.open() as pdf:
            a=pdf.new_page();a.insert_text((50,70),"Engineering plan")
            note=a.add_text_annot((80,90),"Check ramp dimension.");note.update()
            b=pdf.new_page();b.insert_text((80,100),"Add curb ramp.",color=(1,0,0))
            raw=pdf.tobytes()
        file=self.op("assistant_attach",name="marked.pdf",content=base64.b64encode(raw).decode())
        visual_x=.4
        def model(account,g,m,e,body,on_text=None):
            if body["tools"][0]["name"]=="page_findings":
                page=body["input"][0]["content"][0]["text"];self.assertEqual(body["input"][0]["content"][1]["type"],"input_image")
                items=[dict(text="Add curb ramp.",x=visual_x,y=.6,origin="reviewer_markup")] if "Add curb ramp." in page else []
                return [self.call("page_findings",{"items":items})]
            if len(body["input"])==1:
                calls=[]
                if not self.write("sources_list",review=self.review):calls.append(self.call("source_add",dict(review=self.review,id="P",attachment=file["id"])))
                return calls+[self.call("scan_pdf",dict(review=self.review,id="P",mode="markup"))]
            return self.answer()
        result=self.run_turn(model);self.assertEqual(result["status"],"pending",result)
        idx=next(i for i,f in enumerate(result["summary"]) if f["fields"].get("page")==2)
        proof=self.op("assistant_preview",id=result["id"],index=idx)
        self.assertTrue(proof["image"].startswith("data:image/jpeg;base64,"));self.assertEqual((proof["x"],proof["y"]),(.4,.6))
        self.assertEqual(list((store.DATA/"files").iterdir()),[])
        self.op("assistant_confirm",id=result["id"]);self.op("assistant_confirm",id=result["id"])
        rows=self.write("comments_list",review=self.review);self.assertEqual(len(rows),2)
        self.assertEqual({r["meta"]["capture"] for r in rows},{"native_annotation","visual_scan"})
        self.assertEqual(sorted(r["page"] for r in rows),[1,2])
        repeat=self.run_turn(model);self.assertEqual(repeat["summary"],[])
        self.assertEqual(len(self.write("comments_list",review=self.review)),2)
        for row in rows:self.write("comment_delete",review=self.review,id=row["id"],version=row["version"])
        visual_x=.41
        repeat=self.run_turn(model);self.assertEqual(repeat["status"],"applied",repeat["answer"])
        self.assertEqual(repeat["summary"],[])
        self.assertEqual(self.write("comments_list",review=self.review),[])

    def test_single_disposition_and_carry_forward(self):
        for id in ["A","B"]:self.write("comment_create",review=self.review,comment={"id":id,"text":id,"owner":"QA"})
        def model(account,g,m,e,body,on_text=None):
            if len(body["input"])==1:return [self.call("comment_update",dict(review=self.review,id="A",version=1,changes={"status":"closed","response":"Checked"}))]
            return self.answer()
        self.assertEqual(self.run_turn(model)["status"],"applied")
        dest=self.write("review_create",project=self.project,name="60 percent")["id"]
        forecast=self.write("carry_forward",review=dest,from_review=self.review)
        self.assertEqual([i["original"] for i in forecast["items"]],["B"])
        self.write("carry_forward",review=dest,from_review=self.review,expected=forecast["stamp"],dry_run=False)
        copy=self.write("comments_list",review=dest)[0]
        self.assertEqual(copy["meta"]["carried_from"]["id"],"B");self.assertIsNone(copy["x"])
        self.assertEqual(self.write("carry_forward",review=dest,from_review=self.review)["items"],[])
        overview=self.write("workspace_overview");self.assertEqual(overview["projects"][0]["details"]["number"],"B7")

    def test_private_sessions_and_model_registry(self):
        names={x["name"] for x in qc.WORKSPACE_ASSISTANT.tools}
        # Every operation is a tool of the built-in assistant, except those that write files on the computer or print.
        self.assertEqual(set(qc.OPS)-names,set(qc.OPS)&wa.NOT_TOOLS)
        self.assertTrue({"pdf_save","pages_extract"}<=wa.NOT_TOOLS)
        other=Mock(path=self.root/"other")
        with self.assertRaises(store.Problem):qc.WORKSPACE_ASSISTANT.endpoint("assistant_get",{"session":self.session},other,"Other")
        self.assertNotEqual(self.op("assistant_new")["id"],self.session)
        self.assertEqual(len(self.op("assistant_list")),2)
        with self.assertRaises(store.Problem):
            self.write("project_update",id=self.project,version=0,details={},name="Lost update")

    def add_pair(self):
        for id in ("A","B"):
            self.write("comment_create",review=self.review,comment={"id":id,"text":"Check "+id})

    def edit_pair(self,*,offer=False,between=None):
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                calls=[self.call("comment_update",dict(review=self.review,id=id,version=1,changes={"owner":"Reviewer"})) for id in ("A","B")]
                if offer:calls.append(self.call("request_approval",{}))
                return calls
            if between:between()
            return self.answer()
        return self.run_turn(model)

    def test_approval_preference_defaults_private_and_survives_restart(self):
        self.assertEqual(self.op("assistant_get")["approval_mode"],"manual")
        # An earlier release can have stored chats before the preference table existed.
        with store.connection(True) as db:db.execute("DROP TABLE assistant_approval")
        store.initialize()
        self.assertEqual(self.op("assistant_get")["approval_mode"],"manual")
        self.op("assistant_approval_set",approval_mode="auto")
        store.initialize()
        self.assertEqual(self.op("assistant_get")["approval_mode"],"auto")
        other_chat=self.op("assistant_new")["id"]
        other_state=qc.WORKSPACE_ASSISTANT.endpoint("assistant_get",{"session":other_chat},self.account,"Reviewer")
        self.assertEqual(other_state["approval_mode"],"manual")
        self.assertNotIn("assistant_approval_set",{t["name"] for t in qc.WORKSPACE_ASSISTANT.tools})
        other=Mock(path=self.root/"someone-else")
        with self.assertRaises(store.Problem) as error:
            qc.WORKSPACE_ASSISTANT.endpoint("assistant_approval_set",{"session":self.session,"approval_mode":"manual"},other,"Other")
        self.assertEqual(error.exception.status,404)
        with self.assertRaises(store.Problem):self.op("assistant_approval_set",approval_mode="sometimes")

    def test_auto_applies_whole_batch_once(self):
        self.add_pair()
        self.op("assistant_approval_set",approval_mode="auto")
        turn=self.edit_pair()
        self.assertEqual((turn["status"],turn["approved_via"],len(turn["summary"])),("applied","auto",2))
        self.assertNotIn("approval_question",turn)
        self.assertEqual(self.op("assistant_confirm",id=turn["id"],via="voice"),turn)
        for id in ("A","B"):
            row=self.write("comment_get",review=self.review,id=id)
            self.assertEqual((row["owner"],row["version"]),("Reviewer",2))

    def test_changing_mode_does_not_commit_an_existing_or_inflight_preview(self):
        self.add_pair()
        set_mode=lambda mode:self.op("assistant_approval_set",approval_mode=mode)
        first=self.edit_pair(between=lambda:set_mode("auto"))
        self.assertEqual(first["status"],"pending")
        self.assertEqual(self.op("assistant_turn",id=first["id"])["status"],"pending")
        self.assertEqual(self.op("assistant_cancel",id=first["id"],via="chat")["canceled_via"],"chat")
        def switch_twice():
            set_mode("manual");set_mode("auto")
        second=self.edit_pair(between=switch_twice)
        self.assertEqual(second["status"],"pending")
        self.assertEqual(self.write("comment_get",review=self.review,id="A")["version"],1)
        applied=self.op("assistant_confirm",id=second["id"],via="voice")
        self.assertEqual((applied["status"],applied["approved_via"]),("applied","voice"))
        self.assertEqual(applied["proposal_answer"],second["answer"])
        self.assertNotIn("approval_question",applied)
        self.assertEqual(self.op("assistant_confirm",id=second["id"],via="button"),applied)

    def test_auto_preserves_explicit_review_request_for_one_change(self):
        self.add_pair()
        self.op("assistant_approval_set",approval_mode="auto")
        def model(account,g,m,e,payload,on_text=None):
            if len(payload["input"])==1:
                self.assertEqual(json.loads(payload["input"][0]["content"])["approval_mode"],"auto")
                return [self.call("comment_update",dict(review=self.review,id="A",version=1,changes={"owner":"Reviewer"})),
                        self.call("request_approval",{})]
            return self.answer()
        turn=self.run_turn(model)
        self.assertEqual((turn["status"],turn["approval_question"]),("pending",wa.APPROVAL_QUESTION))
        self.assertEqual(self.write("comment_get",review=self.review,id="A")["version"],1)
        result=self.op("assistant_confirm",id=turn["id"],via="chat")
        self.assertEqual((result["status"],result["approved_via"]),("applied","chat"))

    def test_auto_does_not_commit_stale_batch(self):
        self.add_pair();self.op("assistant_approval_set",approval_mode="auto")
        def other_edit():
            self.write("comment_update",review=self.review,id="B",version=1,changes={"owner":"Another reviewer"})
        turn=self.edit_pair(between=other_edit)
        self.assertEqual(turn["status"],"needs_input");self.assertNotIn("approved_via",turn)
        self.assertEqual(self.write("comment_get",review=self.review,id="A")["version"],1)
        self.assertEqual(self.write("comment_get",review=self.review,id="B")["owner"],"Another reviewer")

    def test_voice_and_button_racing_for_one_pending_batch(self):
        self.add_pair();turn=self.edit_pair()
        barrier=threading.Barrier(4)
        def confirm(via):
            barrier.wait(5)
            return self.op("assistant_confirm",id=turn["id"],via=via)
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies=list(pool.map(confirm,("button","voice","chat","voice")))
        self.assertTrue(all(turn==replies[0] for turn in replies))
        self.assertEqual(replies[0]["status"],"applied")
        for id in ("A","B"):self.assertEqual(self.write("comment_get",review=self.review,id=id)["version"],2)

