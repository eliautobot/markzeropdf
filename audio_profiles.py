"""The browser's speech settings (its Voice connection), kept inside the browser's encrypted profile.

One set of settings serves every model connection, so the voice stays the same when the reviewer changes the brain."""
import uuid
import elevenlabs_voice
from inference import base_url
from store import Problem, string

OPENAI="https://api.openai.com/v1"
MODELS={"stt":"gpt-transcribe","tts":"gpt-realtime-2.1-mini"}
KINDS=("default","local","openai","elevenlabs","compatible")


def address(choice):
    """The one address of a service that has no address to type. None for a compatible endpoint."""
    return {"openai":OPENAI,"elevenlabs":elevenlabs_voice.URL}.get(choice)


def defaults():
    """The model and voice each named service is set up with unless the reviewer chooses others."""
    return {"openai":dict(MODELS,voice="marin"),"elevenlabs":dict(elevenlabs_voice.MODELS,voice=elevenlabs_voice.VOICE)}


def secret(value,name):
    key=string(value,name,False,8192)
    if any(ord(ch)<33 or ord(ch)>126 for ch in key):raise Problem("The audio API key contains an invalid character.")
    return key


def context(account,state):
    """The active model connection, and the OpenAI audio key the reviewer's ChatGPT registration may carry.

    That key decides what the "default" service means: OpenAI audio while ChatGPT is the brain and the key is
    saved, this computer otherwise."""
    provider=state.get("provider","chatgpt")
    registered=provider=="chatgpt" and state.get("selected","") and account.status()["sharing"]
    legacy=state.get("voice_keys",{}).get(state.get("selected",""),"") if registered else ""
    return provider,legacy


def settings(state,legacy,provider):
    config=state.get("voice",{})
    result={"provider":provider,"stamp":"voice/"+config.get("revision","default")+"/"+(state.get("voice_key_revisions",{}).get(state.get("selected",""),"cloud") if legacy else "local")}
    public={}
    for side in ("stt","tts"):
        item=config.get(side,{})
        selected=item.get("kind","default")
        actual=("openai" if legacy else "local") if selected=="default" else selected
        result[side]=actual
        public[side]=dict(kind=selected,url=item.get("url",""),model=item.get("model",""),
                          voice=item.get("voice",""),has_key=bool(item.get("key")))
    result["system_voice"]=config.get("system_voice","")
    return {"selection":result,"config":public,"has_openai_key":bool(legacy),"defaults":defaults()}


def parse_side(kind,raw,previous):
    if not isinstance(raw,dict) or raw.get("kind") not in KINDS:
        raise Problem("Choose a speech service.")
    choice=raw["kind"]
    if choice in ("default","local"):return {"kind":choice}
    url=address(choice) or base_url(raw.get("url"))
    retained=previous.get("key","") if url==previous.get("url") else ""
    key=secret(raw.get("key",retained),"audio service API key")
    usual=defaults().get(choice,{})
    model=string(raw.get("model") or usual.get(kind,""),"audio model",True,200)
    if any(ord(c)<32 for c in model):raise Problem("Enter an audio model ID without control characters.")
    item=dict(kind=choice,url=url,key=key,model=model)
    if kind=="tts":
        item["voice"]=string(raw.get("voice") or usual.get("voice",""),"voice ID",True,200)
    return item


def save(account,state,legacy,provider,p):
    old=state.get("voice",{})
    known=settings(state,legacy,provider)["selection"]["stamp"]
    if p.get("stamp")!=known:raise Problem("Audio settings changed. Reopen the speech settings before saving.",409)
    fields={kind:parse_side(kind,p.get(kind),old.get(kind,{})) for kind in ("stt","tts")}
    # One key serves both directions of the same service, so the reviewer types it once.
    for side,other in (("stt","tts"),("tts","stt")):
        mine,theirs=fields[side],fields[other]
        if mine.get("url") and not mine["key"] and "key" not in p[side] and theirs.get("url")==mine["url"]:
            mine["key"]=theirs["key"]
    for item in fields.values():
        if item["kind"]=="openai" and not item["key"] and not legacy:raise Problem("Enter your OpenAI audio API key for this service.")
        if item["kind"]=="elevenlabs" and not item["key"]:raise Problem("Enter your ElevenLabs API key for this service.")
    fields["system_voice"]=string(p.get("system_voice",""),"system voice",False,512)
    fields["revision"]=uuid.uuid4().hex
    state["voice"]=fields
    account.save(state)
    return settings(state,legacy,provider)
