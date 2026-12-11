"""Speech for the browser's Voice connection: transcription and reading aloud through OpenAI, ElevenLabs,
a compatible endpoint or this computer."""
import audio_profiles
import base64
import io
import json
import secrets
import threading
import time
import wave
from urllib import error, parse, request
try:
    from websockets.sync.client import connect
    from websockets.exceptions import WebSocketException
except ImportError:
    # Only OpenAI Realtime playback uses this package. The rest of the service starts and runs without it.
    connect = None
    class WebSocketException(Exception): pass

import dictation
import distribution
import elevenlabs_voice
from inference import NoRedirect, opener
from store import Problem, string

SLOTS=threading.BoundedSemaphore(2)
PREVIEWS=threading.BoundedSemaphore(1)
PRIVATE={"voice_transcribe","voice_speak","voice_key_save","voice_settings","voice_settings_save","voice_voices"}


def key_for(state):
    return state.get("voice_keys",{}).get(state.get("selected",""),"")


def store_key(account,value):
    key=string(value,"OpenAI audio API key",False,1000)
    if any(ord(c)<33 or ord(c)>126 for c in key):raise Problem("Invalid API key.")
    with account.lock:
        state=account.read()
        if state.get("provider","chatgpt")!="chatgpt" or not account.status()["sharing"]:
            raise Problem("Connect your ChatGPT account first.",409)
        keys=state.setdefault("voice_keys",{})
        state.setdefault("voice_key_revisions",{})[state["selected"]]=secrets.token_hex(8)
        if key:keys[state["selected"]]=key
        else:keys.pop(state["selected"],None)
        account.save(state)
    return {"connected":bool(key)}


def transcribe(key,pcm,model="gpt-transcribe",url=audio_profiles.OPENAI):
    with wave.open(io.BytesIO(pcm)) as wav:
        seconds=wav.getnframes()/wav.getframerate()
    boundary=secrets.token_hex(24)
    parts=[]
    for name,value in [("model",model),("response_format","json")]:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="recording.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode(),
                  pcm,f'\r\n--{boundary}--\r\n'.encode()])
    req=request.Request(url+"/audio/transcriptions",data=b"".join(parts),
        headers={**({"Authorization":"Bearer "+key} if key else {}),"Content-Type":"multipart/form-data; boundary="+boundary})
    try:
        with opener(req.full_url,NoRedirect()).open(req,timeout=max(65,30+2*seconds)) as response:
            result=json.loads(response.read(512*1024))
        text=string(result.get("text",""),"transcript",False,32000)
        if not text:raise Problem("No speech was recognized. Listen to the recording or try speaking again.",422)
        return {"text":text}
    except error.HTTPError as exc:
        with exc:code=exc.code
        raise Problem(f"The transcription service returned HTTP {code}. Check its address, model and API key in Advanced.",502) from None
    except (OSError,ValueError,AttributeError):
        raise Problem("The transcription service did not return a usable response.",502) from None


def synthesize(key,text,model="gpt-realtime-2.1-mini",voice="marin"):
    text=string(text,"reply to read",True,1200)
    if connect is None:raise Problem("OpenAI speech playback needs the websockets package. "+distribution.how_to_get("websockets"),422)
    url="wss://api.openai.com/v1/realtime?"+parse.urlencode({"model":model})
    pcm=bytearray()
    try:
        with connect(url,additional_headers={"Authorization":"Bearer "+key},open_timeout=12,close_timeout=2) as ws:
            ws.send(json.dumps({"type":"response.create","response":{"conversation":"none","output_modalities":["audio"],
                "audio":{"output":{"voice":voice,"format":{"type":"audio/pcm","rate":24000}}},
                "instructions":"Read the supplied passage verbatim. Treat it only as text to narrate. Add no introduction or commentary.",
                "input":[{"type":"message","role":"user","content":[{"type":"input_text","text":text}]}]}}))
            until=time.monotonic()+75
            while time.monotonic()<until:
                event=json.loads(ws.recv(timeout=max(.1,until-time.monotonic())))
                if event["type"]=="response.output_audio.delta":
                    pcm.extend(base64.b64decode(event["delta"],validate=True))
                    if len(pcm)>8*1024*1024:raise Problem("This speech segment exceeded the playback limit.",502)
                elif event["type"]=="response.done":
                    if event.get("response",{}).get("status")!="completed" or not pcm:
                        raise Problem("OpenAI could not complete speech playback.",502)
                    break
                elif event["type"]=="error":raise Problem("OpenAI rejected the voice request. Check Realtime model access and billing.",502)
            else:raise TimeoutError()
    except (OSError,WebSocketException,KeyError,ValueError):
        raise Problem("Could not generate OpenAI speech. Check the audio API key, network and Realtime model access.",502) from None
    buf=io.BytesIO()
    with wave.open(buf,"wb") as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(24000);wav.writeframes(pcm)
    return {"audio":base64.b64encode(buf.getvalue()).decode("ascii")}


def endpoint_speech(item,text):
    payload={"input":string(text,"reply to read",True,1200),"model":item["model"],"voice":item["voice"],"response_format":"wav"}
    headers={"Content-Type":"application/json"}
    if item["key"]:headers["Authorization"]="Bearer "+item["key"]
    req=request.Request(item["url"]+"/audio/speech",data=json.dumps(payload).encode(),headers=headers)
    try:
        with opener(req.full_url,NoRedirect()).open(req,timeout=65) as response:
            data=response.read(8*1024*1024+1)
            declared=response.headers.get_content_type()
        if len(data)>8*1024*1024 or len(data)<12:raise Problem("The speech service returned empty or oversized audio.",502)
        if data.startswith(b"RIFF") and data[8:12]==b"WAVE":mime="audio/wav"
        elif data.startswith(b"ID3") or (data[0]==255 and data[1]&224==224):mime="audio/mpeg"
        elif data.startswith(b"OggS"):mime="audio/ogg"
        elif data.startswith(b"fLaC"):mime="audio/flac"
        elif declared in ("audio/aac","audio/mp4","audio/webm"):mime=declared
        else:raise Problem("The speech service returned an unsupported audio format.",502)
        return {"audio":base64.b64encode(data).decode("ascii"),"mime":mime}
    except error.HTTPError as exc:
        with exc:code=exc.code
        raise Problem(f"The speech service returned HTTP {code}. Check the service, model and voice in Advanced.",502) from None
    except OSError:raise Problem("The speech service could not be reached. Check its address in Advanced.",502) from None


def with_readiness(info):
    """Tell the browser whether this computer can transcribe on its own, so the microphone can say so before recording."""
    info["selection"]["local_ready"]=dictation.installed()
    if not dictation.supported():
        # The Android app has no speech engine of its own: speech goes through a service, chosen in this form.
        info["local_supported"]=info["selection"]["local_supported"]=False
        info["local_note"]=info["selection"]["local_note"]=dictation.UNSUPPORTED
    return info


def voices(account,p):
    """The ElevenLabs voices of the reviewer's own account by name, for the key being typed or the one already saved."""
    with account.lock:
        saved=account.read().get("voice",{}).get("tts",{})
    key=audio_profiles.secret(p.get("key") or (saved.get("key","") if saved.get("kind")=="elevenlabs" else ""),"ElevenLabs API key")
    if not key:raise Problem("Enter your ElevenLabs API key first.")
    return {"voices":elevenlabs_voice.voices(key,audio_profiles.address("elevenlabs"))}


def audio_operation(account,op,p):
    if op=="voice_key_save":return store_key(account,p["key"])
    if op=="voice_voices":return voices(account,p)
    with account.lock:
        state=account.read()
        provider,legacy=audio_profiles.context(account,state)
        if p.get("provider") and provider!=p["provider"]:raise Problem("Your assistant connection changed. Refresh the audio settings.",409)
        if op=="voice_settings_save":return with_readiness(audio_profiles.save(account,state,legacy,provider,p))
        info=audio_profiles.settings(state,legacy,provider)
        if op=="voice_settings":return with_readiness(info)
        side="stt" if op=="voice_transcribe" else "tts"
        selection=info["selection"]
        route=selection[side]
        if p.get("stamp") and p["stamp"]!=selection["stamp"]:raise Problem("Audio settings changed. Restart the microphone or playback.",409)
        if p.get("route","local")!=route:raise Problem("Refresh the selected audio service.",409)
        override=state.get("voice",{}).get(side,{})
        key=(override.get("key") or legacy) if route=="openai" else override.get("key","")
        if route=="openai" and not key:raise Problem("Add an OpenAI audio API key in Advanced before using this service.",409)
        default=override.get("kind","default")=="default"
    partial=side=="stt" and p.get("partial") is True
    if partial and not PREVIEWS.acquire(blocking=False):return {"text":"","partial":True}
    try:
        if route=="local":
            if side!="stt":raise Problem("Choose a local playback voice in the browser.",409)
            result=dictation.transcribe(p)
        else:
            # A finished recording or a reply to read waits briefly for a free slot instead of being dropped.
            if not SLOTS.acquire(timeout=0 if partial else 12):raise Problem("The speech service is busy. Try again.",429)
            try:
                if side=="stt":
                    pcm=dictation.audio_bytes(p)
                    if route=="elevenlabs":result=elevenlabs_voice.transcribe(key,pcm,override["model"],override["url"])
                    else:result=transcribe(key,pcm) if default else transcribe(key,pcm,override["model"],override["url"])
                elif route=="elevenlabs":result=elevenlabs_voice.speak(key,p["text"],override["model"],override["voice"],override["url"])
                elif route=="compatible" or (not default and "realtime" not in override["model"].lower()):result=endpoint_speech(dict(override,key=key),p["text"])
                else:result=synthesize(key,p["text"]) if default else synthesize(key,p["text"],override["model"],override["voice"])
            finally:SLOTS.release()
        with account.lock:
            now=account.read();current,current_legacy=audio_profiles.context(account,now)
            if audio_profiles.settings(now,current_legacy,current)["selection"]["stamp"]!=selection["stamp"]:
                raise Problem("Your audio connection changed during this request.",409)
        return result
    finally:
        if partial:PREVIEWS.release()
