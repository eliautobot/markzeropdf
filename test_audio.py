"""Verify microphone input validation, audio credentials and the OpenAI wire formats."""
import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import wave

from chatgpt_account import Account,PLAN_SCOPE
import dictation
import inference
import openai_voice as voice
from store import Problem


def recording(sample=400,frames=4800):
    f=io.BytesIO()
    with wave.open(f,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(int(sample).to_bytes(2,"little",signed=True)*frames)
    return f.getvalue()


class AudioCase(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.account=Account(Path(t.name)/"profile")
        state=self.account.read();state["selected"]="a"
        state["profiles"]["a"]=dict(label="A",access_token="subscription-only",scopes=[PLAN_SCOPE])
        self.account.save(state)
        self.p=dict(provider="chatgpt",route="openai",audio=base64.b64encode(recording()).decode())
    def test_key_isolation_and_routing(self):
        with self.assertRaises(Problem):voice.audio_operation(self.account,"voice_transcribe",self.p)
        voice.store_key(self.account,"audio-test")
        state=inference.settings(self.account,"inference_status",{})
        self.assertTrue(state["connections"][0]["openai_audio"]);self.assertNotIn("audio-test",str(state))
        with patch.object(voice,"transcribe",return_value={"text":"test"}) as trans:
            self.assertEqual(voice.audio_operation(self.account,"voice_transcribe",self.p),{"text":"test"})
            trans.assert_called_once_with("audio-test",recording())
        with patch.object(voice,"synthesize",return_value={"audio":"sample"}) as synth:
            voice.audio_operation(self.account,"voice_speak",dict(self.p,text="Read this."));synth.assert_called_once_with("audio-test","Read this.")
        with self.assertRaises(Problem):voice.audio_operation(self.account,"voice_transcribe",dict(self.p,route="local"))
        state=self.account.read();state["selected"]="b";self.account.save(state)
        with self.assertRaises(Problem):voice.audio_operation(self.account,"voice_speak",dict(self.p,text="read"))
        state["selected"]="a";self.account.save(state);voice.store_key(self.account,"")
        with patch.object(dictation,"transcribe",return_value={"text":"local"}) as local:
            voice.audio_operation(self.account,"voice_transcribe",dict(self.p,route="local"));local.assert_called_once()
    def test_silent_and_truncated_recordings(self):
        for data in (recording(0),recording()[:-8],b"bad"):
            with self.assertRaises(Problem):dictation.audio_bytes({"audio":base64.b64encode(data)})
    def test_five_minute_audio_boundary(self):
        frames=300*16000
        full=recording(frames=frames)
        self.assertEqual(dictation.audio_bytes({"audio":base64.b64encode(full)}),full)
        for invalid in (recording(frames=frames+1), full[:-2], full+b'x'*4096):
            with self.assertRaises(Problem):
                dictation.audio_bytes({"audio":base64.b64encode(invalid)})
        # Data beyond the declared samples must not be interpreted as additional speech by another decoder.
        short=recording()
        self.assertEqual(dictation.audio_bytes({"audio":base64.b64encode(short+b'junk')}),short)
    def test_transcription_request(self):
        voice.store_key(self.account,"audio-test")
        full=recording(frames=300*16000)
        transcript="Review the roadway profile. "*700+"That is the final note."
        with patch.object(voice.request,"build_opener") as build:
            build.return_value.open.return_value=io.BytesIO(json.dumps({"text":transcript}).encode())
            result=voice.audio_operation(self.account,"voice_transcribe",dict(self.p,audio=base64.b64encode(full).decode()))
            self.assertEqual(result["text"],transcript)
            call=build.return_value.open.call_args
            self.assertGreaterEqual(call.kwargs["timeout"],300)
            req=call.args[0]
            self.assertEqual(req.full_url,"https://api.openai.com/v1/audio/transcriptions")
            self.assertEqual(req.get_header("Authorization"),"Bearer audio-test")
            self.assertIn(full,req.data);self.assertIn(b'gpt-transcribe',req.data)
    def test_realtime_output(self):
        with patch.object(voice,"connect") as conn:
            ws=conn.return_value.__enter__.return_value
            ws.recv.side_effect=[json.dumps({"type":"response.output_audio.delta","delta":"AAAAAA=="}),
                                  json.dumps({"type":"response.done","response":{"status":"completed"}})]
            result=voice.synthesize("audio-test","Read the review.")
            self.assertEqual(conn.call_args.kwargs["additional_headers"],{"Authorization":"Bearer audio-test"})
            req=json.loads(ws.send.call_args.args[0])["response"]
            self.assertEqual(req["input"][0]["content"][0]["text"],"Read the review.")
            with wave.open(io.BytesIO(base64.b64decode(result["audio"]))) as wav:self.assertEqual(wav.getframerate(),24000)

