"""Exercise interactive recovery and streamed assistant turns using isolated review data."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from chatgpt_account import Account
import inference
import qc
import review_agent
import store
import workspace_agent as wa


class TurnCase(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.enter_patch(patch.object(store,"DATA",self.path/"data"))
        store.initialize()
        self.account=Mock(path=self.path/"browser",generation=1,lock=threading.RLock())
        self.account.status.return_value={"sharing":True}
        self.account.token.return_value="fixture"
        self.app=qc.WORKSPACE_ASSISTANT
        self.session=self.op("assistant_new")["id"]
        store.execute("project_create",dict(id="P",name="Project"),"test","QA")
        store.execute("review_create",dict(id="R",project="P",name="90 percent"),"test","QA")
        store.execute("comment_create",dict(review="R",comment={"id":"C","text":"Please revise the sidewalk legend."}),"test","QA")
    def enter_patch(self,change):
        value=change.start();self.addCleanup(change.stop);return value
    def op(self,op,**args):
        return self.app.endpoint(op,dict(session=getattr(self,"session",""),**args),self.account,"QA")
    def send(self,message):
        id=store.newkey()
        self.op("assistant_send",id=id,message=message,model="m",context={"project":"P","review":"R","comment":"C"})
        worker=next((t for t in threading.enumerate() if t.name=="markzeropdf-turn-"+id),None)
        if worker:self.addCleanup(worker.join,6)
        return id
    def wait(self,id,predicate=lambda t:t["status"]!="running"):
        until=time.monotonic()+5
        while time.monotonic()<until:
            t=self.op("assistant_turn",id=id)
            if predicate(t):return t
            time.sleep(.015)
        self.fail("Timed out on "+str(t))
    def record(self):return store.execute("comment_get",dict(review="R",id="C"))

    def test_future_work_requires_input_and_spoken_reply_resumes(self):
        proposed="We will shade the 4-inch concrete sidewalk gray."
        def call(name,args):return [dict(type="function_call",name=name,arguments=json.dumps(args),call_id=store.newkey())]
        def model(account,generation,model,effort,payload,on_text):
            history=payload["input"]
            packet=json.loads(history[0]["content"])
            if len(history)>1:return [dict(type="message",content=[dict(type="output_text",text="Marked pending with your note.")])]
            self.assertIn("planned work",payload["instructions"])
            if not packet["recent_chat"]:
                changes=dict(response=proposed)
            else:
                prior=packet["recent_chat"][-1]
                self.assertEqual(prior["status"],"needs_input")
                self.assertEqual(prior["selection"]["comment"],"C")
                self.assertEqual(prior["followup"]["draft_response"],proposed)
                changes=dict(status="pending",notes=prior["followup"]["draft_response"])
            return call("comment_update",dict(review="R",id="C",version=1,changes=changes))
        with patch.object(wa,"model_output",side_effect=model):
            first=self.wait(self.send("I agree. We will shade the 4-inch concrete sidewalk gray. Please add a response."))
            self.assertEqual(first["status"],"needs_input")
            self.assertIn("Notes as a draft",first["answer"])
            self.assertTrue(first["answer"].endswith("?"))
            self.assertIn(("comment_update","failed"),[(s["op"],s["phase"]) for s in first["steps"]])
            self.assertEqual((self.record()["version"],self.record()["response"]),(1,""))
            second=self.wait(self.send("Mark it pending with that note."))
            self.assertEqual(second["status"],"applied")
            self.assertEqual((self.record()["status"],self.record()["notes"]),("pending",proposed))
    def test_reopening_pending_comment_preserves_response_and_independent_notes(self):
        response="Agreed. We will shade the 4-inch concrete sidewalk gray."
        note="Apply the gray shading in both the legend and the plan view."
        store.execute("comment_update",dict(review="R",id="C",version=1,changes=dict(status="pending",response=response,notes=note)),"test","QA")
        def model(account,generation,model,effort,payload,on_text):
            history=payload["input"]
            if len(history)>1:
                return [dict(type="message",content=[dict(type="output_text",text="The comment is not addressed.")])]
            request=json.loads(history[0]["content"])["request"]
            changes={"status":"unaddressed"}
            if "remove the note" in request:changes["notes"]=""
            args=dict(review="R",id="C",version=self.record()["version"],changes=changes)
            return [dict(type="function_call",name="comment_update",call_id="update",arguments=json.dumps(args))]
        with patch.object(wa,"model_output",side_effect=model):
            first=self.wait(self.send("Just mark it as not addressed. Keep the response and notes."))
            self.assertEqual(first["status"],"applied")
            self.assertEqual(first["summary"][0]["fields"],{"status":"unaddressed"})
            row=self.record()
            self.assertEqual((row["version"],row["status"],row["response"],row["notes"]),(3,"unaddressed",response,note))
            store.execute("comment_update",dict(review="R",id="C",version=3,changes={"status":"pending"}),"test","QA")
            second=self.wait(self.send("You can remove the note and mark the disposition as not addressed."))
            self.assertEqual(second["status"],"applied")
            self.assertEqual(second["summary"][0]["fields"],{"status":"unaddressed","notes":""})
            row=self.record()
            self.assertEqual((row["version"],row["status"],row["response"],row["notes"]),(5,"unaddressed",response,""))
            repeat=self.wait(self.send("Mark it as not addressed."))
            self.assertEqual((repeat["status"],repeat["summary"],self.record()["version"]),("applied",[],5))

    def test_tool_can_retry_with_disposition_the_reviewer_already_specified(self):
        def model(account,generation,model,effort,payload,on_text):
            results=[i for i in payload["input"] if i.get("type")=="function_call_output"]
            if len(results)==2:
                return [dict(type="message",content=[dict(type="output_text",text="Saved the response and kept the comment open.")])]
            changes={"response":"Revision is planned."}
            if results:
                feedback=json.loads(results[0]["output"][0]["text"])
                self.assertIn("changes.status",feedback["action"])
                changes["status"]="unaddressed"
            args=dict(review="R",id="C",version=1,changes=changes)
            return [dict(type="function_call",name="comment_update",call_id=store.newkey(),arguments=json.dumps(args))]
        with patch.object(wa,"model_output",side_effect=model):
            result=self.wait(self.send("Record that a revision is planned and keep it Not addressed."))
        self.assertEqual(result["status"],"applied")
        self.assertEqual((self.record()["version"],self.record()["status"],self.record()["response"]),(2,"unaddressed","Revision is planned."))

    def test_explicit_open_status_accepts_response_without_changing_later_edits(self):
        def update(version,**changes):
            return store.execute("comment_update",dict(review="R",id="C",version=version,changes=changes),"browser","QA")
        with self.assertRaises(store.DispositionRequired):
            update(1,response="Proposed wording.")
        row=update(1,status="unaddressed",response="Working on the revised legend.")
        self.assertEqual((row["status"],row["response"]),("unaddressed","Working on the revised legend."))
        row=update(2,owner="Design")
        self.assertEqual((row["status"],row["response"],row["owner"]),("unaddressed","Working on the revised legend.","Design"))

    def test_tool_error_is_returned_to_model_and_corrected(self):
        def model(account,generation,model,effort,payload,on_text):
            items=payload["input"];outputs=[i for i in items if i.get("type")=="function_call_output"]
            if len(outputs)==2:
                self.assertEqual(json.loads(outputs[-1]["output"][0]["text"])["id"],"C")
                return [dict(type="message",content=[dict(type="output_text",text="I located comment C.")])]
            if outputs:self.assertIn("error",json.loads(outputs[-1]["output"][0]["text"]))
            return [dict(type="function_call",name="comment_get",call_id=store.newkey(),arguments=json.dumps({"review":"R","id":"C" if outputs else "Missing"}))]
        with patch.object(wa,"model_output",side_effect=model):result=self.wait(self.send("Find the legend comment."))
        self.assertEqual(result["status"],"applied");self.assertEqual(result["answer"],"I located comment C.")

    def server(self,serve):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(req):
                payload=json.loads(req.rfile.read(int(req.headers["Content-Length"])))
                serve(req,payload)
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"
    def test_chatgpt_real_sse_partial_visible_before_completion_and_cancel(self):
        release=threading.Event();self.addCleanup(release.set)
        def serve(req,payload):
            self.assertTrue(payload["stream"]);req.send_response(200);req.send_header("Content-Type","text/event-stream");req.end_headers()
            def push(event):
                req.wfile.write(b"data: "+json.dumps(event).encode()+b"\n\n");req.wfile.flush()
            push(dict(type="response.reasoning_text.delta",delta="private reasoning"))
            push(dict(type="response.output_text.delta",delta="The legend"))
            release.wait(5)
            push(dict(type="response.output_text.delta",delta=" is on sheet 2."))
            push(dict(type="response.completed",response=dict(output=[dict(type="message",content=[dict(type="output_text",text="The legend is on sheet 2.")])])))
        self.enter_patch(patch.object(review_agent.provider,"RESOURCE",self.server(serve)))
        id=self.send("Check the legend")
        partial=self.wait(id,lambda t:t.get("answer")=="The legend")
        self.assertEqual((partial["status"],partial["progress"]),("running","Writing reply"))
        self.assertNotIn("private reasoning",json.dumps(partial))
        self.op("assistant_cancel",id=id)
        release.set()
        self.assertEqual(self.wait(id)["status"],"canceled")
        self.assertEqual(self.wait(self.send("Read the legend"))["answer"],"The legend is on sheet 2.")
        self.assertEqual(self.op("assistant_turn",id=id)["status"],"canceled")
    def test_compatible_real_sse_text_and_fragmented_calls(self):
        release=threading.Event();started=threading.Event();self.addCleanup(release.set)
        def serve(req,payload):
            self.assertEqual(payload["messages"][0],{"role":"system","content":"Use the station and offset when reporting."})
            self.assertTrue(payload["stream"]);req.send_response(200);req.send_header("Content-Type","text/event-stream");req.end_headers()
            def push(delta,finish=None):
                req.wfile.write(b"data: "+json.dumps(dict(choices=[dict(index=0,delta=delta,finish_reason=finish)])).encode()+b"\n\n");req.wfile.flush()
            if any(m["role"]=="tool" for m in payload["messages"]):
                push(dict(content="Comment C"));started.set();release.wait(5);push(dict(content=" is open."),"stop")
            else:
                push(dict(reasoning_content="opaque",tool_calls=[dict(index=0,id="one",function=dict(name="comment_",arguments='{"review"'))]))
                push(dict(tool_calls=[dict(index=0,function=dict(name="get",arguments=':"R","id":"C"}'))]),"tool_calls")
            req.wfile.write(b"data: [DONE]\n\n")
        profile=Account(self.path/"compatible")
        key=inference.settings(profile,"inference_save",dict(label="Test",url=self.server(serve)))["active"]
        wa.role_settings(profile,key,"Use the station and offset when reporting.")
        self.account=inference.resolve(profile);self.session=self.op("assistant_new")["id"]
        id=self.send("Which record is open?")
        self.assertTrue(started.wait(5))
        partial=self.wait(id,lambda t:t.get("answer")=="Comment C")
        self.assertEqual(partial["status"],"running");self.assertNotIn("opaque",json.dumps(partial))
        self.assertIn(("comment_get","viewed"),[(s["op"],s["phase"]) for s in partial["steps"]])
        release.set()
        self.assertEqual(self.wait(id)["answer"],"Comment C is open.")
    def test_interrupted_stream_is_a_question_and_does_not_commit(self):
        self.enter_patch(patch.object(review_agent.provider,"remote",side_effect=lambda *args,**kw:io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"Partial"}\n\n')))
        turn=self.wait(self.send("Inspect the marked page"))
        self.assertEqual(turn["status"],"needs_input");self.assertTrue(turn["answer"].endswith("?"))
        self.assertEqual(self.record()["version"],1)

    def test_stalled_provider_and_recoverable_worker_expiry(self):
        id=store.newkey()
        body=dict(model="m",connection="ChatGPT",progress="Thinking · PT · p. 4 · C",message="Review this.",answer="")
        with store.connection(True) as db:
            db.execute("INSERT INTO assistant_turns VALUES(?,?,?,?,?,?)",(id,self.session,store.now(),time.time()-10,"running",store.pack(body)))
        self.assertRegex(self.op("assistant_turn",id=id)["progress"],r"Waiting for ChatGPT to respond · \d+s · PT · p\. 4 · C")
        with store.connection(True) as db:db.execute("UPDATE assistant_turns SET touched=? WHERE id=?",(time.time()-305,id))
        expired=self.op("assistant_turn",id=id)
        self.assertEqual(expired["status"],"needs_input");self.assertTrue(expired["answer"].endswith("?"))
        stalled=Mock();stalled.readline.side_effect=TimeoutError()
        stalled.__enter__=Mock(return_value=stalled);stalled.__exit__=Mock(return_value=None)
        self.enter_patch(patch.object(review_agent.provider,"remote",return_value=stalled))
        retry=self.wait(self.send("Retry that request."))
        self.assertEqual(retry["status"],"needs_input");self.assertIn("stopped sending",retry["answer"])
        self.assertEqual(retry["steps"][-1]["phase"],"needs_input")

    def test_readers_progress_while_other_writer_holds_transaction(self):
        id=store.newkey();body=dict(model="m",message="Review",progress="Thinking",steps=[],answer="")
        with store.connection(True) as db:
            db.execute("INSERT INTO assistant_turns VALUES(?,?,?,?,?,?)",(id,self.session,store.now(),time.time(),"running",store.pack(body)))
        with ThreadPoolExecutor(8) as pool,store.connection(True) as db:
            db.execute("UPDATE assistant_sessions SET title='New title' WHERE id=?",(self.session,))
            def read(i):
                return (self.op("assistant_turn",id=id) if i%2 else self.op("assistant_get")["turns"][-1])["status"]
            self.assertEqual(list(pool.map(read,range(64),timeout=3)),["running"]*64)

    def test_confirm_cancel_race_applies_all_or_nothing(self):
        store.execute("comment_create",dict(review="R",comment={"id":"D","text":"Second item"}),"test","QA")
        def model(account,generation,model,effort,payload,on_text):
            if len(payload["input"])==1:
                return [dict(type="function_call",name="comment_update",call_id=key,arguments=json.dumps(dict(review="R",id=key,version=1,changes={"owner":"QA"}))) for key in ("C","D")]
            return [dict(type="message",content=[dict(type="output_text",text="The assignments are ready.")])]
        with patch.object(wa,"model_output",side_effect=model):pending=self.wait(self.send("Assign both to QA"))
        self.assertEqual(pending["status"],"pending")
        barrier=threading.Barrier(2)
        def settle(op):
            barrier.wait(3)
            return self.op(op,id=pending["id"])
        with ThreadPoolExecutor(2) as pool:a,b=pool.map(settle,("assistant_confirm","assistant_cancel"))
        self.assertEqual(a["status"],b["status"])
        state=a["status"]
        self.assertIn(state,("applied","canceled"))
        self.assertEqual(a["steps"][-1]["phase"],"finished" if state=="applied" else "canceled")
        rows=store.execute("comments_list",dict(review="R"))
        self.assertEqual({r["version"] for r in rows},{2 if state=="applied" else 1})
        with patch.object(wa,"model_output",return_value=[dict(type="message",content=[dict(type="output_text",text="Ready.")])]):
            self.assertEqual(self.wait(self.send("Continue."))["answer"],"Ready.")
    def test_nonstream_fallback_only_for_explicit_stream_rejection(self):
        attempts=[]
        def serve(req,payload):
            attempts.append(payload["stream"])
            fail=payload["stream"]
            req.send_response(400 if fail else 200);req.send_header("Content-Type","application/json");req.end_headers()
            value={"error":"streaming is not supported"} if fail else {"choices":[{"finish_reason":"stop","message":{"content":"Ready."}}]}
            req.wfile.write(json.dumps(value).encode())
        account=Account(self.path/"connection")
        inference.settings(account,"inference_save",dict(label="Test",url=self.server(serve)))
        endpoint=inference.resolve(account)
        output=endpoint.complete(endpoint.generation,{"model":"m","input":"Hello."},lambda text:self.fail("Fabricated partial result."))
        self.assertEqual(output[0]["content"][0]["text"],"Ready.");self.assertEqual(attempts,[True,False])
    def test_settings_follow_browser_registration_and_endpoint(self):
        profile=Account(self.path/"settings")
        def select(id):
            state=profile.read();state["selected"]=id;profile.save(state)
        def settings(op="assistant_settings",**args):
            return self.app.endpoint(op,args,profile,"QA")
        select("account-one")
        default=settings(provider="chatgpt");self.assertFalse(default["custom"])
        settings("assistant_settings_save",prompt="Ask about stage approvals.",provider="chatgpt")
        select("account-two");self.assertEqual(settings()["prompt"],default["default_prompt"])
        select("account-one");self.assertEqual(settings()["prompt"],"Ask about stage approvals.")
        key=inference.settings(profile,"inference_save",dict(label="Local",url="http://localhost:4000"))["active"]
        self.assertFalse(settings(provider=key)["custom"])
        with self.assertRaises(store.Problem):settings("assistant_settings_save",provider="chatgpt",prompt="stale")
        settings("assistant_settings_save",provider=key,prompt="Local criteria")
        settings("assistant_settings_save",provider=key,prompt="")
        self.assertFalse(settings(provider=key)["custom"])
        self.assertFalse(wa.role_settings(Account(self.path/"other"),None)["custom"])
