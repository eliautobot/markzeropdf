"""Disposable browser test server; the provider is a local test double."""
import io,json,tempfile,time,os,sys,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
temp=tempfile.TemporaryDirectory()
root=Path(temp.name)
if os.environ.get("REVIEW_TEST_AUDIO") and os.environ.get("REVIEW_TEST_CAPTURE_PATH"):
    import wave
    with wave.open(os.environ["REVIEW_TEST_AUDIO"],"rb") as src, wave.open(os.environ["REVIEW_TEST_CAPTURE_PATH"],"wb") as dest:
        dest.setparams(src.getparams())
        dest.writeframes(bytes(src.getframerate()*src.getsampwidth()*src.getnchannels()//2))
        dest.writeframes(src.readframes(src.getnframes()))
        dest.writeframes(bytes(src.getframerate()*src.getsampwidth()*src.getnchannels()*4))
os.environ["MARKZERO_DATA"]=str(root/"store")
# Browser tests never ask GitHub for new versions, unless a test stands in for it (REVIEW_TEST_UPDATES = its address).
if os.environ.get("REVIEW_TEST_UPDATES"):os.environ["MARKZERO_UPDATE_API"]=os.environ["REVIEW_TEST_UPDATES"]
else:os.environ["MARKZERO_UPDATE_CHECK"]="0"
import chatgpt_account as auth
import review_agent as agent
import qc,store
import base64
import pymupdf as fitz
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from unittest.mock import Mock,patch

original_transcribe=qc.openai_voice.transcribe
def audio_transcribe(key,pcm,*args):
    if args:return original_transcribe(key,pcm,*args)
    assert key=="fixture-audio-key" and pcm[:4]==b"RIFF"
    return {"text":"Provider audio was received."}
def audio_speak(key,text):
    assert key=="fixture-audio-key" and text.strip()
    return {"audio":base64.b64encode(Path(os.environ["REVIEW_TEST_AUDIO"]).read_bytes()).decode()}
qc.openai_voice.transcribe=audio_transcribe
qc.openai_voice.synthesize=audio_speak
if os.environ.get("REVIEW_TEST_SPEECH_INSTALL"):
    # Stands in for the 250 MB download: it reports progress, takes the given seconds and leaves the engine's files in place.
    os.environ["MARKZERO_SPEECH"]=str(root/"speech")
    def pretend_install(report):
        report("  whisper-bin-x64.zip: 3 MB of 6 MB");time.sleep(float(os.environ["REVIEW_TEST_SPEECH_INSTALL"]))
        target=qc.install_speech.location();target.mkdir(parents=True)
        for name in ("whisper-cli.exe",qc.install_speech.MODEL,qc.install_speech.VAD):(target/name).write_bytes(b"")
    qc.install_speech.install=pretend_install
if os.environ.get("REVIEW_TEST_ELEVENLABS"):
    # ElevenLabs has one fixed address. A browser test stands in for the service at this one.
    qc.openai_voice.elevenlabs_voice.URL=os.environ["REVIEW_TEST_ELEVENLABS"]
if os.environ.get("REVIEW_TEST_CLAUDE"):
    # Anthropic's package is replaced by the stand-in of the unit tests, and the service behind it by claude_answer().
    # Each request that reaches the stand-in is added to the file the variable names, one JSON object to a line,
    # with the key it came with, so that a browser test can check what the app really sends.
    import types
    import test_claude_models as claude_fixture
    for name in [name for name in os.environ if name.startswith("ANTHROPIC_")]:del os.environ[name]
    os.environ["ANTHROPIC_CONFIG_DIR"]=str(root/"no-claude-sign-in")
    claude_service=claude_fixture.Service()
    claude_levels={"effort":{level:{"supported":level!="max"} for level in ("low","medium","high","xhigh","max")}}
    claude_service.catalog=[types.SimpleNamespace(id=id,display_name=label,max_tokens=128000,capabilities=claude_levels)
                            for id,label in (("claude-haiku-5-5","Claude Haiku 5.5"),("claude-opus-5-5","Claude Opus 5.5"))]
    claude_sdk=claude_fixture.stand_in(claude_service)
    def claude_answer(index):
        request=claude_service.requests[-1];key=claude_service.clients[-1].get("api_key");count=str(len(claude_service.requests))
        seen=json.loads(json.dumps(request))
        for message in seen["messages"]:
            for part in message["content"]:
                for picture in [part,*(part.get("content") if isinstance(part.get("content"),list) else [])]:
                    if picture["type"]=="image" and "data" in picture["source"]:picture["source"]["data"]=len(picture["source"]["data"])
        tools=[tool["name"] for tool in request.get("tools",[])]
        with open(os.environ["REVIEW_TEST_CLAUDE"],"a",encoding="utf-8") as log:log.write(json.dumps(dict(seen,tools=tools,key=key))+"\n")
        if key!="fixture-claude-key":return claude_sdk.AuthenticationError()
        answered=any(part["type"]=="tool_result" for message in request["messages"] if message["role"]=="user" for part in message["content"])
        thought={"type":"thinking","thinking":"","signature":"fixture-signature-"+count}
        call=lambda name,**args:{"type":"tool_use","id":"toolu_fixture_"+count,"name":name,"input":args}
        if tools==["connection_check"]:content=[call("connection_check")]
        elif tools==["page_findings"]:content=[thought,call("page_findings",items=[{"text":"Clarify slope.","x":.3,"y":.7,"origin":"reviewer_markup"}])]
        elif "submit_proposal" in tools:
            content=([call("submit_proposal",action="Use note N.",response="Reviewed the note.",references=[{"id":"N","page":1}])] if answered
                     else [thought,call("read_source",id="N")])
        elif answered:
            return dict(content=[{"type":"text","text":"The two pins are ready for review."}],stop_reason="end_turn",events=["The two pins ","are ready for review."])
        else:content=[thought,{"type":"text","text":"Scanning both sheets."},call("scan_pdf",review="R",id="PLANS",mode="markup")]
        return dict(content=content,stop_reason="tool_use")
    claude_service.replies=types.SimpleNamespace(pop=claude_answer)
    sys.modules["anthropic"]=claude_sdk

key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
patch("jwt.PyJWKClient.get_signing_key_from_jwt",return_value=Mock(key=key.public_key())).start()
qc.BROWSER_ACCOUNTS.install=auth.Account(root/"host.bin")
def remote(url, *, form=None, body=None, token=None,stream=False):
    if url==auth.TOKEN_URL:
        assert form["code"]=="synthetic-code"
        nonce=remote.nonce
        claims=dict(sub="test-account",iss=auth.ISSUER,aud="fixture-client",iat=time.time(),exp=time.time()+3600,nonce=nonce,email="fixture@example.invalid")
        return dict(access_token="test-access",refresh_token="test-refresh",scope=auth.SCOPES,
                    expires_in=3600,id_token=jwt.encode(claims,key,algorithm="RS256"))
    if url.endswith("/models"):return {"models":[{"visibility":"list","slug":"model-fixture","display_name":"Fixture model","supported_reasoning_levels":[{"effort":"low"},{"effort":"high"}]}]}
    if url.endswith("/responses"):
        assert token=="test-access"
        if isinstance(body["input"],str):output=[{"type":"message","content":[{"type":"output_text","text":"OK"}]}]
        elif body.get("tools") and body["tools"][0]["name"]=="page_findings":
            output=[dict(type="function_call",name="page_findings",call_id="page",arguments=json.dumps({"items":[{"text":"Add curb ramp.","x":.45,"y":.61,"origin":"reviewer_markup"}]}))]
        elif any(t["name"]=="scan_pdf" for t in body.get("tools",[])):
            if len(body["input"])>1:
                output=[{"type":"message","content":[{"type":"output_text","text":"The requested workspace actions are ready."}]}]
            else:
                assert body.get("reasoning",{}).get("effort")=="high"
                msg=json.loads(body["input"][0]["content"])["request"]
                if "Scan" in msg:actions=[("scan_pdf",dict(review="R",id="PLANS",mode="markup"))]
                elif msg=="Create a project and two reviews":actions=[("project_create",dict(id="W",name="North Parkway",details={"number":"NP-7"})),
                              ("review_create",dict(project="W",id="W30",name="30% submittal")),
                              ("review_create",dict(project="W",id="W60",name="60% submittal")),
                              ("open_view",dict(mode="projects",project="W"))]
                else:actions=[]
                output=([dict(type="function_call",name=n,call_id="c"+str(i),arguments=json.dumps(a)) for i,(n,a) in enumerate(actions)]
                        or [dict(type="message",content=[dict(type="output_text",text="Ready for the next sheet.")])])
        elif len(body["input"])==1:output=[dict(type="function_call",name="read_source",call_id="one",arguments='{"id":"N"}')]
        else:
            assert "mark the fixture" in str(body["input"][-1])
            output=[dict(type="function_call",name="submit_proposal",call_id="two",
                arguments=json.dumps(dict(action="Check fixture note.",response="Proposed fixture response.",references=[dict(id="N",page=1)])))]
        return io.BytesIO(b"data: "+json.dumps({"type":"response.completed","response":{"output":output}}).encode()+b"\n")
    if url.endswith("openid-configuration"):return {"revocation_endpoint":auth.ISSUER+"/revoke"}
    assert url.endswith("/revoke")
    return {}
auth.remote=remote
original=auth.Account.finish
def finish(account,query):
    if query.get("state") in account.pending:remote.nonce=account.pending[query["state"]][3]
    return original(account,query)
auth.Account.finish=finish
import printing
class FixturePrinters:
    """Stands in for the printers of the computer, so that no browser test prints on a real one. Two printers and one that
    saves a file, as Microsoft Print to PDF does; each sheet
    sent takes REVIEW_TEST_PRINT_DELAY seconds, and what it was is added to the file REVIEW_TEST_PRINTS names, as JSON."""
    PAPERS={"Office laser":[dict(id=1,name="Letter",w=8.5,h=11),dict(id=5,name="Legal",w=8.5,h=14),dict(id=3,name="Tabloid",w=11,h=17)],
            "Plotter":[dict(id=1,name="Letter",w=8.5,h=11),dict(id=24,name="ARCH D",w=24,h=36)],
            "PDF writer":[dict(id=1,name="Letter",w=8.5,h=11)]}
    def printers(self):
        return [dict(name="Office laser",default=True,status="Ready",ready=True,location="Second floor",comment="",to_file=False),
                dict(name="Plotter",default=False,status="Offline",ready=False,location="",comment="",to_file=False),
                dict(name="PDF writer",default=False,status="Ready",ready=True,location="",comment="",to_file=True)]
    def default(self):return "Office laser"
    def papers(self,name):return dict(printer=name,papers=[dict(p) for p in self.PAPERS[name]],paper=1,orientation="portrait")
    def sheet(self,name,paper,landscape):
        size=next(p for p in self.PAPERS[name] if p["id"]==paper)
        w,h=(size["h"],size["w"]) if landscape else (size["w"],size["h"])
        return dict(w=w,h=h,area=(.25,.25,w-.5,h-.5),dpi=(300,300))
    def send(self,name,title,sheets,job,output=None):
        for page,paper,landscape in sheets:
            time.sleep(float(os.environ.get("REVIEW_TEST_PRINT_DELAY","0.1")))
            if job.cancelled():return
            with store.PDF_LOCK:words=page.get_text().split()
            if os.environ.get("REVIEW_TEST_PRINTS"):
                with open(os.environ["REVIEW_TEST_PRINTS"],"a",encoding="utf-8") as out:
                    out.write(json.dumps(dict(printer=name,title=title,paper=paper,landscape=landscape,words=words[:6],
                                              size=[round(page.rect.width/72,2),round(page.rect.height/72,2)]))+"\n")
            job.sheet_sent()
printing._SYSTEM=FixturePrinters()
if os.environ.get("REVIEW_TEST_UPDATES"):
    # The fixture runs from the program folder itself: an update test must not replace it. The copy acts as a source copy
    # whose install step is recorded instead of carried out, and the version it reports is the one the test names.
    qc.VERSION=os.environ.get("REVIEW_TEST_UPDATE_FROM","0.0.1")
    qc.updates.kind=lambda home=None:"source"
    qc.updates.apply_source=lambda path,version,home=None:{"replaced":3,"backup":"none","restart":True}
store.initialize()
for op,args in [("project_create",dict(id="P",name="Browser fixture")),("review_create",dict(id="R",project="P",name="Fixture review")),
    ("source_add",dict(review="R",id="N",name="fixture.md",content="bWFyayB0aGUgZml4dHVyZQ==")),
    ("comment_create",dict(review="R",comment=dict(id="C",text="Please check note N",status="handoff",ai=True)))]:
    store.execute(op,args,"fixture","Tester")
server=qc.LocalServer(("127.0.0.1",0),qc.Handler)
with fitz.open() as pdf:
    for i in range(2):pdf.new_page().insert_text((55,75),"Add curb ramp.",color=(1,0,0))
    store.execute("source_add",{"review":"R","id":"PLANS","name":"plans.pdf","content":base64.b64encode(pdf.tobytes()).decode()},"fixture","Tester")
print("http://127.0.0.1:"+str(server.server_port),flush=True)
def stop_on_eof():
    sys.stdin.buffer.read()
    server.shutdown()
threading.Thread(target=stop_on_eof,daemon=True).start()
with server:
    server.serve_forever()
temp.cleanup()

