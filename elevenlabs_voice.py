"""ElevenLabs speech: dictation to text, replies read aloud, and the list of an account's voices.

Each request is a plain HTTPS request made with the standard library. The requests follow the ElevenLabs API
reference at https://elevenlabs.io/docs/api-reference (speech to text, text to speech, list voices).
"""
import base64
import http.client
import io
import json
import secrets
import wave
from urllib import error, parse, request

from inference import NoRedirect, opener
from store import Problem, string

URL = "https://api.elevenlabs.io/v1"
# "stt" is the model ElevenLabs names for recorded audio. "tts" is the model its speech call uses when none is named.
# ElevenLabs recommends it over its faster models where numbers are read out, and review comments are full of
# stations, slopes and percentages.
MODELS = {"stt": "scribe_v3", "tts": "eleven_multilingual_v2"}
# "Eldrin", one of the ElevenLabs Infinity voices. They replace the earlier default voices, which ElevenLabs
# withdraws at the end of 2026. voices() lists what a particular account can use.
VOICE = "6WwXjDDEMyNmFG95zycZ"
FORMAT = "mp3_44100_128"            # the format ElevenLabs uses when none is named: MP3, which every browser plays

TRANSCRIPT_LIMIT = 512 * 1024       # bytes accepted in one transcription reply
TRANSCRIPT_LENGTH = 32000           # characters accepted in one transcript
AUDIO_LIMIT = 8 * 1024 * 1024       # bytes accepted in one spoken reply
VOICE_PAGE_LIMIT = 8 * 1024 * 1024  # bytes accepted in one page of the voice list, which holds 100 long records
VOICE_PAGE = 100                    # voices asked for at a time, the most the service allows
VOICE_PAGES = 10                    # pages read before the list is cut off
ID_LENGTH = 200                     # characters allowed in a model or voice ID

_PLAN = "ElevenLabs needs a paid plan or more credits for this request."
_RECORDING = "ElevenLabs could not use the recording. Record it again."
# What to do about an error, by the cause ElevenLabs names in its reply. It is more exact than the HTTP status.
_CAUSES = {
    "quota_exceeded": _PLAN,
    "insufficient_credits": _PLAN,
    "subscription_required": _PLAN,
    "audio_too_short": _RECORDING,
    "invalid_audio": _RECORDING,
    "invalid_audio_format": _RECORDING,
    "voice_not_found": "Check the voice.",
    "invalid_voice_id": "Check the voice.",
    "voice_access_denied": "This ElevenLabs plan or API key cannot use that voice. Choose another voice.",
    "model_not_found": "Check the model.",
    "unsupported_model": "Check the model.",
    "model_access_denied": "This ElevenLabs plan or API key cannot use that model. Choose another model.",
}
# What to do about an error when the reply names no cause known here, by HTTP status.
_HINTS = {
    401: "Check the ElevenLabs API key.",
    402: _PLAN,
    403: "Check that the API key and the ElevenLabs plan allow this request.",
    429: "The ElevenLabs quota or rate limit was reached. Wait a moment and try again.",
}


def _address(url, path, version="v1"):
    """The address of one API call.

    Speech is served under /v1 and the voice list under /v2 of the same host, so the base address may end in
    /v1 or name the host alone.
    """
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise Problem("Check the ElevenLabs service address. It starts with https://.")
    return f"{url.rstrip('/').removesuffix('/v1')}/{version}{path}"


def _visible(value):
    """Whether text holds only visible ASCII characters, as every ElevenLabs key and ID does."""
    return all(32 < ord(c) < 127 for c in value)


def _whole(text):
    """Text from a reply with any half-character replaced, so that it can always be passed on to the browser."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _signed(key):
    """The header that carries the account's API key."""
    if not isinstance(key, str) or not key:
        raise Problem("Add your ElevenLabs API key first.", 409)
    if not _visible(key):
        raise Problem("The ElevenLabs API key contains an invalid character.")
    return {"xi-api-key": key}


def _identifier(value, name):
    """A model or voice ID, refused when it could not be one."""
    value = string(value, name, True, ID_LENGTH)
    if not _visible(value):
        raise Problem(f"The {name} contains an invalid character.")
    return value


def _named_causes(detail):
    """The causes an ElevenLabs error reply names: {"detail": {"code": ..., "status": ...}}.

    "code" is the current name for the cause and "status" the earlier one. A reply can carry both, worded
    differently.
    """
    try:
        info = json.loads(detail)["detail"]
        named = (info.get("code"), info.get("status"))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return []
    return [cause for cause in named if isinstance(cause, str)]


def _hint(code, detail, settings):
    """What the user can do about an error reply. `settings` names what this call lets them change."""
    for cause in _named_causes(detail):
        if cause in _CAUSES:
            return _CAUSES[cause]
    if code in _HINTS:
        return _HINTS[code]
    if 300 <= code < 400:
        return "Check the service address: it passes requests on to another address."
    if code == 422:
        return f"The request was not accepted. Check {settings}."
    if code >= 500:
        return "ElevenLabs had a problem of its own. Try again in a moment."
    return f"Check {settings}."


def _send(req, seconds, limit, settings):
    """Send one request. Returns the reply's bytes and the content type it declares.

    Redirects are refused, so the API key only ever goes to the address it was sent to.
    """
    try:
        with opener(req.full_url, NoRedirect()).open(req, timeout=seconds) as reply:
            data = reply.read(limit + 1)
            declared = reply.headers.get_content_type()
    except error.HTTPError as exc:
        with exc:
            code = exc.code
            try:
                detail = exc.read(4096)
            except (OSError, http.client.HTTPException):
                detail = b""
        raise Problem(f"ElevenLabs returned HTTP {code}. {_hint(code, detail, settings)}", 502) from None
    except (OSError, http.client.HTTPException, UnicodeError):     # UnicodeError: an address that cannot exist
        raise Problem("ElevenLabs could not be reached or took too long to answer. "
                      "Check the internet connection and the service address.", 502) from None
    if len(data) > limit:
        raise Problem("ElevenLabs sent a larger reply than MarkZeroPDF accepts.", 502)
    return data, declared


def _audio_type(data, declared):
    """The kind of audio in a reply, read from its first bytes so the browser is told what it really is."""
    if len(data) < 12:
        raise Problem("ElevenLabs returned no audio.", 502)
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"ID3") or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    if data.startswith(b"fLaC"):
        return "audio/flac"
    if declared in ("audio/aac", "audio/mp4", "audio/webm"):
        return declared
    raise Problem("ElevenLabs returned an unsupported audio format.", 502)


def transcribe(key, pcm, model=MODELS["stt"], url=URL):
    """Turn a recording into text. `pcm` holds the bytes of a complete 16 kHz mono 16-bit WAV file."""
    try:
        with wave.open(io.BytesIO(pcm)) as wav:
            seconds = wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        raise Problem("The recording is not a complete WAV file. Record it again.") from None
    fields = {
        "model_id": _identifier(model, "transcription model"),
        "tag_audio_events": "false",           # dictation is the spoken words, without notes such as "(laughter)"
        "timestamps_granularity": "none",      # word timings are not used here
    }
    boundary = secrets.token_hex(24)
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in fields.items()]
    parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="recording.wav"\r\n'
              f'Content-Type: audio/wav\r\n\r\n'.encode(), pcm, f"\r\n--{boundary}--\r\n".encode()]
    req = request.Request(_address(url, "/speech-to-text"), data=b"".join(parts),
                          headers={**_signed(key), "Content-Type": "multipart/form-data; boundary=" + boundary})
    # A long recording takes longer to transcribe, so the wait grows with it.
    data, _ = _send(req, max(65, 30 + 2 * seconds), TRANSCRIPT_LIMIT, "the transcription model")
    try:
        text = json.loads(data)["text"]
    except (ValueError, KeyError, TypeError, RecursionError):
        text = None
    if not isinstance(text, str) or len(text) > TRANSCRIPT_LENGTH:
        raise Problem("ElevenLabs did not return a usable transcript.", 502)
    text = _whole(text).strip()
    if not text:
        raise Problem("No speech was recognized. Listen to the recording or try speaking again.", 422)
    return {"text": text}


def speak(key, text, model=MODELS["tts"], voice=VOICE, url=URL):
    """Read `text` aloud. Returns the audio as base64 with its type: {"audio": ..., "mime": "audio/mpeg"}."""
    payload = {"text": string(text, "reply to read", True, 1200), "model_id": _identifier(model, "speech model")}
    voice = parse.quote(_identifier(voice, "voice"), safe="")       # quoted, so a voice ID cannot change the address
    path = f"/text-to-speech/{voice}?{parse.urlencode({'output_format': FORMAT})}"
    req = request.Request(_address(url, path), data=json.dumps(payload).encode(),
                          headers={**_signed(key), "Content-Type": "application/json"})
    data, declared = _send(req, 65, AUDIO_LIMIT, "the voice and the model")
    return {"audio": base64.b64encode(data).decode("ascii"), "mime": _audio_type(data, declared)}


def voices(key, url=URL):
    """The voices this account can use, as [{"id": voice ID, "label": name}] in name order."""
    found = {}
    query = {"page_size": VOICE_PAGE, "sort": "name", "sort_direction": "asc", "include_total_count": "false"}
    for _ in range(VOICE_PAGES):
        req = request.Request(_address(url, "/voices?" + parse.urlencode(query), "v2"), headers=_signed(key))
        data, _ = _send(req, 20, VOICE_PAGE_LIMIT, "the service address")
        try:
            page = json.loads(data)
            rows, more, token = page["voices"], page.get("has_more"), page.get("next_page_token")
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            rows = None
        if not isinstance(rows, list):
            raise Problem("ElevenLabs did not return a usable list of voices.", 502)
        for row in rows:
            voice = row.get("voice_id") if isinstance(row, dict) else None
            if not isinstance(voice, str) or not 0 < len(voice) <= ID_LENGTH or not _visible(voice):
                continue
            name = row.get("name")
            label = _whole(name).strip()[:ID_LENGTH] if isinstance(name, str) else ""
            found.setdefault(voice, label or voice)     # listed once, even when two pages carry the voice
        if more is not True or not isinstance(token, str) or not token:
            break
        query["next_page_token"] = token
    return sorted(({"id": voice, "label": label} for voice, label in found.items()),
                  key=lambda row: (row["label"].casefold(), row["id"]))
