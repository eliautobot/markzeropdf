"""Local speech recognition and validation for recorded mono PCM."""
import base64
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import wave

import distribution
from install_speech import MODEL, PREVIEW_MODEL, VAD, location
from store import Problem

CAPACITY=threading.BoundedSemaphore(2)
SAMPLE_RATE=16_000
MAX_AUDIO_SECONDS=300
# Allow a small WAV header/metadata area in addition to five minutes of mono PCM16.
MAX_AUDIO_BYTES=SAMPLE_RATE*2*MAX_AUDIO_SECONDS+4096


def audio_bytes(p):
    try:
        encoded=p["audio"]
        if not isinstance(encoded,(str,bytes)) or len(encoded)>4*((MAX_AUDIO_BYTES+2)//3):
            raise ValueError()
        data=base64.b64decode(encoded,validate=True)
        if len(data)>MAX_AUDIO_BYTES:raise ValueError()
        with wave.open(io.BytesIO(data)) as wav:
            frames=wav.getnframes()
            if ((wav.getnchannels(),wav.getsampwidth(),wav.getframerate())!=(1,2,SAMPLE_RATE)
                    or not 0<frames<=SAMPLE_RATE*MAX_AUDIO_SECONDS):
                raise ValueError()
            pcm=wav.readframes(frames+1)
            if len(pcm)!=frames*2:raise ValueError()
        # Require actual speech-level energy in several 20 ms windows before recognition.
        samples=memoryview(pcm).cast("h")
        voiced=0
        for i in range(0,len(samples),320):
            block=samples[i:i+320]
            if sum(x*x for x in block)>len(block)*100**2:voiced+=1
            if voiced>=5:break
        if voiced<5:raise Problem("The recording is silent or too quiet. Check the input in Voice settings and try again.",422)
        if len(data)==44+len(pcm) and data[36:40]==b"data":
            return data
        # Forward exactly the validated samples, including when an input WAV carries extra chunks.
        normalized=io.BytesIO()
        with wave.open(normalized,"wb") as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(SAMPLE_RATE);wav.writeframes(pcm)
        return normalized.getvalue()
    except (ValueError,TypeError,KeyError,wave.Error,EOFError):
        raise Problem("Record up to five minutes of 16 kHz mono PCM speech.")


# The Windows app has no Python command to run, so there the button in the app is the one way named.
NOT_INSTALLED=("Speech recognition is not installed on this computer. Install it under Connections, Voice"+
               ("" if distribution.packaged() else " (or run python install_speech.py in the MarkZeroPDF folder)")+
               ", or choose another speech service there.")


# The Android app has no whisper.cpp of its own (the engine of install_speech.py is a Windows program).
UNSUPPORTED=("Speech recognition on the device itself is not available in the Android app. Choose OpenAI, ElevenLabs or "
             "an OpenAI-compatible service under Connections, Voice. Your recordings then go to that service.")


def supported():
    """Whether speech can be recognised on this device at all: everywhere but in the Android app."""
    import store
    return not store.android()


def installed():
    """Whether the local speech engine and its models are on this computer."""
    if not supported():return False
    runtime=location()
    return all((runtime/name).is_file() for name in ("whisper-cli.exe",MODEL,VAD))


def transcribe(p):
    # A missing engine is a setup problem, not an unclear recording. Its own status lets the browser say so at once.
    if not installed():raise Problem(NOT_INSTALLED if supported() else UNSUPPORTED,424)
    data=audio_bytes(p)
    partial=p.get("partial") is True
    # A live preview is skipped when the engine is busy. A finished recording waits its turn so no dictation is lost.
    if not CAPACITY.acquire(timeout=0 if partial else 25):raise Problem("Transcription is busy. Try again.",429)
    try:
        runtime=location();exe=runtime/"whisper-cli.exe";model=runtime/MODEL
        fast_preview=partial and (runtime/PREVIEW_MODEL).is_file()
        if fast_preview:model=runtime/PREVIEW_MODEL
        with wave.open(io.BytesIO(data)) as wav:seconds=wav.getnframes()/wav.getframerate()
        # Whisper encodes 50 audio context frames per second. Keep a second of padding
        # and preserve the normal 30-second window for long utterances.
        context=min(1500,max(512 if fast_preview else 160,math.ceil((seconds+1)*50/32)*32))
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)/"result"
            decoding=["-bs","1","-bo","1","-nf"] if partial else []
            result=subprocess.run([str(exe),*decoding,"-m",str(model),"-l","en","-ng","-sns","-ac",str(context),"--vad","-vm",str(runtime/VAD),"-vp","200","-vsd","600","-ojf","-of",str(out),"-f","-"],
                                  input=data,capture_output=True,timeout=max(100,math.ceil(30+2*seconds)),creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            if result.returncode:
                # Keep the engine's own explanation in the service window for whoever supports this computer.
                print("whisper-cli exited with",result.returncode,result.stderr[-600:].decode("utf-8","replace"),file=sys.stderr)
                raise Problem("Local Whisper could not transcribe the recording.",422)
            segments=json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["transcription"]
            text=" ".join(s["text"].strip() for s in segments).strip()
            if not text:raise Problem("No speech was recognized. Listen to the recording and check the selected microphone.",422)
            if partial and len(text.split())>max(8,seconds*6):return {"text":"","partial":True}
            probabilities=[t["p"] for s in segments for t in s.get("tokens",[]) if t.get("text","").strip() and not t["text"].startswith("[_")]
            uncertain=not probabilities or sum(probabilities)/len(probabilities)<.70
            return {"text":text,"review":uncertain}
    except subprocess.TimeoutExpired:raise Problem("Transcription timed out. Try a shorter recording.",422)
    finally:CAPACITY.release()

