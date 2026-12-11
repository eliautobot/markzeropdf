"""Compatible HTTP transport, browser profile isolation, and multimodal tool history."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from chatgpt_account import Account
import inference
from store import Problem


class ConnectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.account = Account(Path(temp.name)/"profile")
        self.other = Account(Path(temp.name)/"other")
        self.seen = []
        def handle(req):
            size = int(req.headers.get("Content-Length", 0))
            payload = json.loads(req.rfile.read(size)) if size else None
            self.seen.append((req.path, req.headers.get("Authorization"), payload))
            status, result = self.reply(req.path,payload)
            req.send_response(status)
            if status==302:req.send_header("Location","/redirected")
            req.end_headers()
            req.wfile.write(json.dumps(result).encode())
        class Handler(BaseHTTPRequestHandler):
            do_GET = do_POST = handle
            def log_message(self,*args): pass
        self.server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/proxy/v1"
        self.reply = lambda path,payload:(200,{"data":[{"id":"discovered"}]})

    def save(self,**kwargs):
        args={"label":"Test endpoint","url":self.url,**kwargs}
        return inference.settings(self.account,"inference_save",args)

    def test_profile_lifecycle_and_destination_binding(self):
        state=self.save(api_key="secret-test",model="preferred")
        self.assertNotIn("secret-test",json.dumps(state))
        active=state["active"]
        self.assertEqual([c["id"] for c in inference.settings(self.other,"inference_status",{})["connections"]],["chatgpt","claude"])
        first=inference.resolve(self.account,active)
        self.assertEqual([m["id"] for m in first.models()],["preferred","discovered"])
        self.assertEqual(self.seen[-1][:2],("/proxy/v1/models","Bearer secret-test"))
        self.save(id=active,label="Renamed")
        with self.assertRaises(Problem):first.status()
        self.assertEqual(inference.resolve(self.account).config["key"],"secret-test")
        self.save(id=active,url=self.url+"/elsewhere")
        self.assertEqual(inference.resolve(self.account).config["key"],"")
        inference.settings(self.account,"inference_select",{"id":"chatgpt"})
        with self.assertRaises(Problem):inference.resolve(self.account,active)
        inference.settings(self.account,"inference_remove",{"id":active})
        self.assertEqual(inference.settings(self.account,"inference_status",{})["active"],"chatgpt")

    def test_roundtrip_tool_results_and_images(self):
        self.save(api_key="test-key")
        endpoint=inference.resolve(self.account)
        tools=[dict(name="inspect",description="Inspect",parameters={"type":"object","properties":{}})]
        def answer(path,body):
            calls=[dict(id=k,type="function",function=dict(name="inspect",arguments="{}")) for k in ("a","b")]
            return 200,{"choices":[{"finish_reason":"tool_calls","message":{"reasoning_content":"opaque","tool_calls":calls}}]}
        self.reply=answer
        inputs=[dict(role="user",content="check")]
        req=dict(model="m",tools=tools,instructions="project tools",input=inputs)
        outputs=endpoint.complete(endpoint.generation,req)
        self.assertEqual([o["call_id"] for o in outputs],["a","b"])
        inputs.extend(outputs)
        for k in ("a","b"):
            inputs.append(dict(type="function_call_output",call_id=k,output=[dict(type="input_text",text=k),
                dict(type="input_image",image_url="data:image/png;base64,test")]))
        endpoint.complete(endpoint.generation,dict(req,reasoning={"effort":"high"}))
        path,key,payload=self.seen[-1]
        self.assertEqual(path,"/proxy/v1/chat/completions")
        self.assertEqual(payload["reasoning_effort"],"high")
        self.assertEqual(payload["tools"][0]["function"]["name"],"inspect")
        history=payload["messages"]
        self.assertEqual([r["role"] for r in history],["system","user","assistant","tool","tool","user"])
        self.assertEqual(history[2]["reasoning_content"],"opaque")
        self.assertEqual([c["id"] for c in history[2]["tool_calls"]],["a","b"])
        self.assertEqual([p["type"] for p in history[-1]["content"]],["text","image_url","text","image_url"])

    def test_manual_model_and_provider_errors(self):
        self.save(model="manual",api_key="never-echo")
        endpoint=inference.resolve(self.account)
        self.reply=lambda p,b:(404,{"error":"never-echo"})
        self.assertEqual(endpoint.models()[0]["id"],"manual")
        with self.assertRaisesRegex(Problem,"HTTP 404") as cm:endpoint.test("manual")
        self.assertNotIn("never-echo",str(cm.exception))
        self.reply=lambda p,b:(302,{})
        with self.assertRaisesRegex(Problem,"HTTP 302"):endpoint.test("manual")
        self.assertFalse(any(p=="/redirected" for p,_,_ in self.seen))
        self.reply=lambda p,b:(200,{"choices":[{"finish_reason":"stop","message":{"content":"hello"}}]})
        with self.assertRaisesRegex(Problem,"did not call"):endpoint.test("manual")
        self.reply=lambda p,b:(200,{"choices":[{"finish_reason":"length","message":{"content":"cut"}}]})
        with self.assertRaisesRegex(Problem,"stopped before"):endpoint.test("manual")
        self.reply=lambda p,b:(200,{"choices":[]})
        with self.assertRaisesRegex(Problem,"invalid Chat Completions"):endpoint.test("manual")

    def test_single_required_tool_falls_back_on_unsupported_selection(self):
        self.save()
        model=inference.resolve(self.account)
        def respond(path,body):
            if "tool_choice" in body:
                return 400,{"error":"named tool_choice is unsupported"}
            call={"id":"pin","function":{"name":"page_findings","arguments":"{}"}}
            return 200,{"choices":[{"finish_reason":"tool_calls","message":{"tool_calls":[call]}}]}
        self.reply=respond
        request=dict(model="test",input="Report findings.",tool_choice={"type":"function","name":"page_findings"},
                     tools=[dict(name="page_findings",description="Inspect page",parameters={"type":"object"})])
        self.assertEqual(model.complete(model.generation,request)[0]["name"],"page_findings")
        self.assertEqual(len(self.seen),2)
        self.assertIn("tool_choice",self.seen[0][2])
        self.assertNotIn("tool_choice",self.seen[1][2])
        self.reply=lambda p,b:(401,{"error":"tool_choice"})
        with self.assertRaisesRegex(Problem,"HTTP 401"):model.complete(model.generation,request)
        self.assertEqual(len(self.seen),3)

    def test_url_rules(self):
        for value in ["file:///tmp/test","http://someone@localhost/v1","http://a:bad/v1","https://a/v1?key=x","https://a/#x"]:
            with self.subTest(value=value),self.assertRaises(Problem):inference.base_url(value)
        self.assertEqual(inference.base_url("http://[::1]:1234"),"http://[::1]:1234/v1")

