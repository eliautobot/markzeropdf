"""Speech routes, credential isolation, request fidelity and incremental transcription."""
import base64
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import socket
import threading
import unittest
from unittest.mock import patch

import inference
import openai_voice
import qc
from store import Problem
import test_audio
from test_audio import recording


class ServiceHandler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path,self.headers.get("Authorization"),body))
        stt=self.path.endswith("/transcriptions")
        payload=b'{"text":"Confirm the plan sheet."}' if stt else recording()
        self.send_response(200);self.send_header("Content-Length",str(len(payload)))
        self.send_header("Content-Type","application/json" if stt else "audio/wav");self.end_headers();self.wfile.write(payload)


class VoiceProfiles(unittest.TestCase):
    def setUp(self):
        test_audio.AudioCase.setUp(self)
        self.remote=ThreadingHTTPServer(("127.0.0.1",0),ServiceHandler)
        self.remote.calls=[]
        self.thread=threading.Thread(target=self.remote.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.remote.server_close);self.addCleanup(self.remote.shutdown)
        self.url=f"http://127.0.0.1:{self.remote.server_port}/v1"
        self.current=self.call("voice_settings",{})["selection"]
    def call(self,op,p):
        return openai_voice.audio_operation(self.account,op,p)
    def save(self,**changes):
        args=dict(provider="chatgpt",stamp=self.current["stamp"],stt=dict(kind="default"),tts=dict(kind="default"))
        args.update(changes)
        info=self.call("voice_settings_save",args);self.current=info["selection"];return info
    def test_actual_services_receive_selected_audio_and_voice(self):
        public=self.save(stt=dict(kind="compatible",url=self.url,key="stt-secret",model="capture-model"),
                         tts=dict(kind="compatible",url=self.url,key="tts-secret",model="speak-model",voice="carmen"))
        self.assertNotIn("secret",str(public))
        req=dict(provider="chatgpt",stamp=self.current["stamp"],route="compatible")
        for partial in (True,False):
            self.assertEqual(self.call("voice_transcribe",dict(req,audio=self.p["audio"],partial=partial))["text"],"Confirm the plan sheet.")
        out=self.call("voice_speak",dict(req,text="Read my comment."))
        self.assertEqual((out["mime"],base64.b64decode(out["audio"])),("audio/wav",recording()))
        for path,auth,body in self.remote.calls[:2]:
            self.assertEqual((path,auth),("/v1/audio/transcriptions","Bearer stt-secret"))
            self.assertIn(b"capture-model",body);self.assertIn(recording(),body)
        path,auth,body=self.remote.calls[2]
        self.assertEqual((path,auth),("/v1/audio/speech","Bearer tts-secret"))
        self.assertEqual(json.loads(body),dict(model="speak-model",voice="carmen",input="Read my comment.",response_format="wav"))
    def test_full_five_minute_http_upload_reaches_compatible_service(self):
        self.save(stt=dict(kind="compatible",url=self.url,model="long-form"))
        full=recording(frames=300*16000)
        app=qc.LocalServer(("127.0.0.1",0),qc.Handler)
        threading.Thread(target=app.serve_forever,daemon=True).start()
        self.addCleanup(app.server_close);self.addCleanup(app.shutdown)
        connection=HTTPConnection(*app.server_address,timeout=10)
        self.addCleanup(connection.close)
        token="A"*43
        headers={"Content-Type":"application/json","Origin":f"http://127.0.0.1:{app.server_port}",
                 "Cookie":f"markzeropdf_session_{app.server_port}={token}"}
        payload=dict(provider="chatgpt",stamp=self.current["stamp"],route="compatible",
                     partial=False,audio=base64.b64encode(full).decode("ascii"))
        with patch.object(qc.BROWSER_ACCOUNTS,"get",return_value=self.account) as lookup:
            connection.request("POST","/api/voice_transcribe",json.dumps(payload).encode(),headers)
            with connection.getresponse() as response:
                self.assertEqual(response.status,200)
                self.assertEqual(json.load(response)["text"],"Confirm the plan sheet.")
            lookup.assert_called_once_with(token)
        self.assertEqual(len(self.remote.calls),1)
        path,auth,body=self.remote.calls[0]
        self.assertEqual(path,"/v1/audio/transcriptions")
        self.assertIn(b"long-form",body)
        self.assertIn(full,body)
        # Ordinary endpoints reject an oversized request based on its declared length.
        connection.request("POST","/api/catalog",headers={"Content-Type":"application/json",
                                                         "Content-Length":str(4*1024*1024+1)})
        connection.sock.shutdown(socket.SHUT_WR)
        with connection.getresponse() as response:
            self.assertEqual(response.status,413)
    def test_retained_secrets_stay_bound_to_endpoint_and_the_voice_stays_with_the_browser(self):
        audio=dict(kind="compatible",url=self.url,model="one")
        before=self.current.copy();self.save(stt=dict(audio,key="only-here"))
        self.assertTrue(self.save(stt=audio)["config"]["stt"]["has_key"])
        with self.assertRaises(Problem):self.call("voice_settings_save",dict(before,stt=audio,tts={"kind":"local"}))
        changed=self.save(stt=dict(audio,url=self.url+"/other"))
        self.assertFalse(changed["config"]["stt"]["has_key"])
        # The voice connection belongs to the browser. Another ChatGPT registration, or another brain, keeps it.
        other=self.account.read();other["selected"]="b";self.account.save(other)
        self.assertEqual(self.call("voice_settings",{})["selection"],changed["selection"])
        inference.settings(self.account,"inference_save",dict(label="Local",url="http://127.0.0.1:9/v1",model="m"))
        kept=self.call("voice_settings",{})["selection"]
        self.assertEqual((kept["stt"],kept["stamp"],kept["provider"]!="chatgpt"),("compatible",changed["selection"]["stamp"],True))
    def test_local_and_openai_can_be_overridden_independently(self):
        self.save(tts=dict(kind="openai",key="only-audio",model="realtime-custom",voice="cedar"))
        with patch.object(openai_voice,"synthesize",return_value={"audio":"ok"}) as synth:
            self.call("voice_speak",dict(provider="chatgpt",stamp=self.current["stamp"],route="openai",text="Read."))
            synth.assert_called_once_with("only-audio","Read.","realtime-custom","cedar")
        with patch.object(openai_voice.dictation,"transcribe",return_value={"text":"note"}) as trans:
            self.call("voice_transcribe",dict(audio=self.p["audio"],partial=True,route="local"));self.assertTrue(trans.call_args.args[0]["partial"])
        openai_voice.store_key(self.account,"replacement")
        self.assertEqual(self.call("voice_settings",{})["config"]["tts"]["voice"],"cedar")
    def test_empty_and_failed_interim_never_reach_provider(self):
        self.save(stt=dict(kind="compatible",url=self.url,key="capture",model="speech"))
        with self.assertRaises(Problem):
            self.call("voice_transcribe",dict(route="compatible",partial=True,audio=base64.b64encode(recording(0)).decode()))
        self.assertEqual(self.remote.calls,[])
        with openai_voice.PREVIEWS:
            self.assertEqual(self.call("voice_transcribe",dict(route="compatible",partial=True,audio=self.p["audio"])),{"text":"","partial":True})
            self.assertEqual(self.call("voice_transcribe",dict(route="compatible",partial=False,audio=self.p["audio"]))["text"],"Confirm the plan sheet.")

