"""ElevenLabs speech: what each request carries, how replies are checked, and what the user is told on failure."""
import base64
import email
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import io
import json
import socket
import threading
import unittest
from unittest.mock import patch
from urllib import error
from urllib.parse import parse_qs, urlsplit
import wave

import elevenlabs_voice as eleven
from store import Problem

KEY = "eleven-test-key"
MP3 = b"\xff\xfb\x90\x64" + bytes(64)          # an MPEG audio frame header and some frame data
HALF = chr(0xD83D)                             # half of a two-part character, as damaged text can hold


def recording(frames=4800):
    """A 16 kHz mono 16-bit WAV file, as the app's recorder makes them."""
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes((400).to_bytes(2, "little", signed=True) * frames)
    return data.getvalue()


def form_fields(headers, body):
    """The parts of a multipart form as {name: (file name, content type, bytes)}."""
    message = email.message_from_bytes(b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + body)
    return {part.get_param("name", header="content-disposition"):
            (part.get_filename(), part.get_content_type(), part.get_payload(decode=True))
            for part in message.get_payload()}


class Handler(BaseHTTPRequestHandler):
    """A stand-in for ElevenLabs: it records each request and answers with what the test set."""

    def log_message(self, *args):
        pass

    def answer(self):
        size = int(self.headers.get("Content-Length", 0))
        self.server.calls.append((self.command, self.path, self.headers, self.rfile.read(size) if size else b""))
        status, kind, payload = self.server.reply(self.path)
        try:
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except ConnectionError:
            pass        # the client stops reading a reply that is larger than it accepts

    do_GET = do_POST = answer


class ElevenLabsCase(unittest.TestCase):
    def setUp(self):
        self.service = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.service.calls = []
        self.service.reply = lambda path: (200, "application/json", b"{}")
        threading.Thread(target=self.service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)
        self.host = f"http://127.0.0.1:{self.service.server_port}"
        self.url = self.host + "/v1"

    def replies(self, status, payload, kind="application/json"):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload).encode()
        self.service.reply = lambda path: (status, kind, payload)

    def failure(self, call, status=502):
        """Run a call that must fail and return what the user would be told."""
        with self.assertRaises(Problem) as raised:
            call()
        self.assertEqual(raised.exception.status, status)
        self.assertNotIn(KEY, str(raised.exception))
        return str(raised.exception)

    def calls(self, url=None):
        """One call of each kind, to check what all of them share."""
        url = self.url if url is None else url
        return {"transcribe": lambda: eleven.transcribe(KEY, recording(), url=url),
                "speak": lambda: eleven.speak(KEY, "Read this.", url=url),
                "voices": lambda: eleven.voices(KEY, url)}


class Defaults(unittest.TestCase):
    def test_calls_default_to_the_documented_address_models_and_voice(self):
        self.assertEqual(eleven.URL, "https://api.elevenlabs.io/v1")
        self.assertEqual(set(eleven.MODELS), {"stt", "tts"})
        defaults = {call.__name__: {key: value.default for key, value in inspect.signature(call).parameters.items()
                                    if value.default is not inspect.Parameter.empty}
                    for call in (eleven.transcribe, eleven.speak, eleven.voices)}
        self.assertEqual(defaults, {"transcribe": {"model": eleven.MODELS["stt"], "url": eleven.URL},
                                    "speak": {"model": eleven.MODELS["tts"], "voice": eleven.VOICE, "url": eleven.URL},
                                    "voices": {"url": eleven.URL}})
        for value in (*eleven.MODELS.values(), eleven.VOICE):
            self.assertRegex(value, r"^[A-Za-z0-9_]+$")


class Transcription(ElevenLabsCase):
    def test_request_carries_the_recording_and_the_documented_fields(self):
        self.replies(200, {"language_code": "eng", "text": "  Check the inlet at station 12+50.  ", "words": []})
        audio = recording()
        self.assertEqual(eleven.transcribe(KEY, audio, url=self.url), {"text": "Check the inlet at station 12+50."})
        (method, path, headers, body), = self.service.calls
        self.assertEqual((method, path), ("POST", "/v1/speech-to-text"))
        self.assertEqual(headers["xi-api-key"], KEY)
        self.assertIsNone(headers["Authorization"])
        self.assertEqual(headers.get_content_type(), "multipart/form-data")
        fields = form_fields(headers, body)
        self.assertEqual(set(fields), {"model_id", "tag_audio_events", "timestamps_granularity", "file"})
        self.assertEqual(fields["model_id"][2], eleven.MODELS["stt"].encode())
        self.assertEqual(fields["tag_audio_events"][2], b"false")
        self.assertEqual(fields["timestamps_granularity"][2], b"none")
        self.assertEqual(fields["file"], ("recording.wav", "audio/wav", audio))

    def test_chosen_model_and_regional_address_are_used(self):
        self.replies(200, {"text": "ok"})
        for url in (self.host, self.host + "/", self.url, self.url + "/"):
            eleven.transcribe(KEY, recording(), "scribe_v2", url)
        for _, path, headers, body in self.service.calls:
            self.assertEqual(path, "/v1/speech-to-text")
            self.assertEqual(form_fields(headers, body)["model_id"][2], b"scribe_v2")
        self.assertEqual(len(self.service.calls), 4)

    def test_empty_transcript_asks_the_user_to_speak_again(self):
        for text in ("", "   \n"):
            self.replies(200, {"text": text})
            self.assertIn("No speech was recognized",
                          self.failure(lambda: eleven.transcribe(KEY, recording(), url=self.url), 422))

    def test_damaged_characters_in_a_transcript_are_replaced(self):
        self.replies(200, {"text": f"Check the in{HALF}let."})
        result = eleven.transcribe(KEY, recording(), url=self.url)
        self.assertEqual(result, {"text": "Check the in?let."})
        json.dumps(result, ensure_ascii=False).encode()         # what the app does to answer the browser

    def test_unusable_replies_are_refused(self):
        for payload in (b"not json", b"[]", b'{"transcript":"x"}', b'{"text":5}', b'{"text":null}',
                        json.dumps({"text": "a" * (eleven.TRANSCRIPT_LENGTH + 1)}).encode()):
            with self.subTest(payload=payload[:20]):
                self.replies(200, payload)
                self.assertIn("usable transcript", self.failure(self.calls()["transcribe"]))

    def test_reply_size_is_capped(self):
        self.replies(200, {"text": "a", "words": "x" * eleven.TRANSCRIPT_LIMIT})
        self.assertIn("larger reply", self.failure(self.calls()["transcribe"]))

    def test_bad_input_never_reaches_the_service(self):
        for call, status in ((lambda: eleven.transcribe(KEY, b"not a wav file", url=self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording()[:20], url=self.url), 400),
                             (lambda: eleven.transcribe(KEY, b"", url=self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording(), "", self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording(), "scribe\r\nv3", self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording(), "scribe v3", self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording(), "scribe_v3" + HALF, self.url), 400),
                             (lambda: eleven.transcribe(KEY, recording(), "m" * (eleven.ID_LENGTH + 1), self.url), 400),
                             (lambda: eleven.transcribe("", recording(), url=self.url), 409),
                             (lambda: eleven.transcribe(None, recording(), url=self.url), 409)):
            self.failure(call, status)
        with self.assertRaises(Problem) as raised:
            eleven.transcribe("bad\r\nkey", recording(), url=self.url)
        self.assertNotIn("bad", str(raised.exception))
        self.assertEqual(self.service.calls, [])

    def test_wait_grows_with_the_recording(self):
        with patch.object(eleven, "opener") as opener:
            reply = opener.return_value.open.return_value.__enter__.return_value
            reply.read.return_value = b'{"text":"ok"}'
            eleven.transcribe(KEY, recording())
            self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 65)
            eleven.transcribe(KEY, recording(frames=300 * 16000))
            self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 630)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.elevenlabs.io/v1/speech-to-text")
            self.assertEqual(opener.call_args.args[0], request.full_url)
            self.assertIsInstance(opener.call_args.args[1], eleven.NoRedirect)
            reply.read.assert_called_with(eleven.TRANSCRIPT_LIMIT + 1)


class Speech(ElevenLabsCase):
    def test_request_names_voice_model_and_format(self):
        self.replies(200, MP3, "audio/mpeg")
        result = eleven.speak(KEY, "  Sheet 12 is ready.  ", url=self.url)
        self.assertEqual(result, {"audio": base64.b64encode(MP3).decode("ascii"), "mime": "audio/mpeg"})
        (method, path, headers, body), = self.service.calls
        self.assertEqual((method, path), ("POST", f"/v1/text-to-speech/{eleven.VOICE}?output_format=mp3_44100_128"))
        self.assertEqual(headers["xi-api-key"], KEY)
        self.assertIsNone(headers["Authorization"])
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(json.loads(body), {"text": "Sheet 12 is ready.", "model_id": eleven.MODELS["tts"]})

    def test_chosen_voice_and_model_are_sent_and_cannot_change_the_address(self):
        self.replies(200, MP3, "audio/mpeg")
        eleven.speak(KEY, "Read this.", "eleven_v4", "voice/../x?y=1&z#", self.host)
        (_, path, _, body), = self.service.calls
        self.assertEqual(path, "/v1/text-to-speech/voice%2F..%2Fx%3Fy%3D1%26z%23?output_format=mp3_44100_128")
        self.assertEqual(json.loads(body)["model_id"], "eleven_v4")

    def test_audio_type_is_read_from_the_bytes(self):
        riff = b"RIFF" + bytes(4) + b"WAVE" + bytes(20)
        for payload, declared, expected in ((b"ID3" + bytes(20), "application/octet-stream", "audio/mpeg"),
                                            (riff, "audio/mpeg", "audio/wav"),
                                            (b"OggS" + bytes(20), "audio/mpeg", "audio/ogg"),
                                            (b"fLaC" + bytes(20), "audio/mpeg", "audio/flac"),
                                            (bytes(24), "audio/aac", "audio/aac")):
            with self.subTest(expected=expected):
                self.replies(200, payload, declared)
                result = eleven.speak(KEY, "Read this.", url=self.url)
                self.assertEqual((result["mime"], base64.b64decode(result["audio"])), (expected, payload))
        self.replies(200, bytes(24), "application/octet-stream")
        self.assertIn("unsupported audio", self.failure(self.calls()["speak"]))
        self.replies(200, b'{"detail":"an error sent as audio"}', "application/json")
        self.assertIn("unsupported audio", self.failure(self.calls()["speak"]))
        self.replies(200, b"\xff\xfb", "audio/mpeg")
        self.assertIn("no audio", self.failure(self.calls()["speak"]))

    def test_audio_size_is_capped(self):
        with patch.object(eleven, "AUDIO_LIMIT", 4096):
            self.replies(200, MP3 + bytes(4096 - len(MP3)), "audio/mpeg")
            self.assertEqual(eleven.speak(KEY, "Read this.", url=self.url)["mime"], "audio/mpeg")
            self.replies(200, MP3 + bytes(4097 - len(MP3)), "audio/mpeg")
            self.assertIn("larger reply", self.failure(self.calls()["speak"]))
        self.assertEqual(eleven.AUDIO_LIMIT, 8 * 1024 * 1024)

    def test_text_is_limited_to_1200_characters(self):
        self.replies(200, MP3, "audio/mpeg")
        eleven.speak(KEY, "a" * 1200, url=self.url)
        self.assertEqual(len(self.service.calls), 1)
        for text in ("a" * 1201, "", "   ", None):
            self.failure(lambda: eleven.speak(KEY, text, url=self.url), 400)
        self.failure(lambda: eleven.speak(KEY, "Read this.", voice="", url=self.url), 400)
        for voice in ("voice\x00", "voice one", "voz" + chr(233), "voice" + HALF, 7):
            message = self.failure(lambda: eleven.speak(KEY, "Read this.", voice=voice, url=self.url), 400)
            self.assertNotIn("voice one", message)      # what was typed is not repeated
        self.failure(lambda: eleven.speak(KEY, "Read this.", model=None, url=self.url), 400)
        self.failure(lambda: eleven.speak("", "Read this.", url=self.url), 409)
        self.assertEqual(len(self.service.calls), 1)

    def test_wait_is_limited(self):
        with patch.object(eleven, "opener") as opener:
            reply = opener.return_value.open.return_value.__enter__.return_value
            reply.read.return_value = MP3
            reply.headers.get_content_type.return_value = "audio/mpeg"
            eleven.speak(KEY, "Read this.")
            self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 65)
            reply.read.assert_called_with(eleven.AUDIO_LIMIT + 1)
            self.assertEqual(opener.return_value.open.call_args.args[0].full_url,
                             f"https://api.elevenlabs.io/v1/text-to-speech/{eleven.VOICE}?output_format=mp3_44100_128")
            self.assertIsInstance(opener.call_args.args[1], eleven.NoRedirect)


class Voices(ElevenLabsCase):
    def test_every_page_is_read_and_listed_by_name(self):
        first_page = [{"voice_id": "v3", "name": "zoe"}, {"voice_id": "v1", "name": "Adam"}, {"voice_id": "v5"},
                      {"name": "no id"}, "junk", {"voice_id": 7}, {"voice_id": ""}]
        # A voice listed twice is kept once, an ID that could not be used is left out, and a damaged name is repaired.
        second_page = [{"voice_id": "v2", "name": "  Bella "}, {"voice_id": "v1", "name": "Adam again"},
                       {"voice_id": "v4", "name": "adam"}, {"voice_id": "v 6", "name": "Spaced"},
                       {"voice_id": "v7" + HALF, "name": "Cut"}, {"voice_id": "v8", "name": f"Hal{HALF}f"}]
        pages = {None: {"voices": first_page, "has_more": True, "next_page_token": "page two"},
                 "page two": {"voices": second_page, "has_more": False, "next_page_token": None}}

        def reply(path):
            token = parse_qs(urlsplit(path).query).get("next_page_token", [None])[0]
            return 200, "application/json", json.dumps(pages[token]).encode()

        self.service.reply = reply
        self.assertEqual(eleven.voices(KEY, self.url), [
            {"id": "v1", "label": "Adam"}, {"id": "v4", "label": "adam"}, {"id": "v2", "label": "Bella"},
            {"id": "v8", "label": "Hal?f"}, {"id": "v5", "label": "v5"}, {"id": "v3", "label": "zoe"}])
        first, second = self.service.calls
        self.assertEqual((first[0], urlsplit(first[1]).path, first[2]["xi-api-key"]), ("GET", "/v2/voices", KEY))
        self.assertIsNone(first[2]["Authorization"])
        self.assertEqual(parse_qs(urlsplit(first[1]).query), {
            "page_size": ["100"], "sort": ["name"], "sort_direction": ["asc"], "include_total_count": ["false"]})
        self.assertEqual(parse_qs(urlsplit(second[1]).query)["next_page_token"], ["page two"])

    def test_an_endless_list_is_cut_off(self):
        self.replies(200, {"voices": [{"voice_id": "v1", "name": "Adam"}], "has_more": True, "next_page_token": "more"})
        self.assertEqual(eleven.voices(KEY, self.host), [{"id": "v1", "label": "Adam"}])
        self.assertEqual(len(self.service.calls), eleven.VOICE_PAGES)

    def test_an_account_without_voices_has_an_empty_list(self):
        self.replies(200, {"voices": [], "has_more": False})
        self.assertEqual(eleven.voices(KEY, self.url), [])

    def test_unusable_and_oversized_lists_are_refused(self):
        for payload in (b"not json", b"[]", b'{"voices":"none"}', b'{"items":[]}'):
            with self.subTest(payload=payload):
                self.replies(200, payload)
                self.assertIn("usable list of voices", self.failure(self.calls()["voices"]))
        with patch.object(eleven, "VOICE_PAGE_LIMIT", 1024):
            self.replies(200, {"voices": [{"voice_id": "v1", "name": "a" * 2000}]})
            self.assertIn("larger reply", self.failure(self.calls()["voices"]))
        self.failure(lambda: eleven.voices("", self.url), 409)

    def test_wait_is_limited(self):
        with patch.object(eleven, "opener") as opener:
            reply = opener.return_value.open.return_value.__enter__.return_value
            reply.read.return_value = b'{"voices":[]}'
            self.assertEqual(eleven.voices(KEY), [])
            self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 20)
            self.assertTrue(opener.return_value.open.call_args.args[0].full_url.startswith(
                "https://api.elevenlabs.io/v2/voices?"))


class Failures(ElevenLabsCase):
    def test_http_errors_say_what_to_check(self):
        settings = {"transcribe": "Check the transcription model.", "speak": "Check the voice and the model.",
                    "voices": "Check the service address."}
        expected = {400: settings,
                    401: "Check the ElevenLabs API key.",
                    402: "paid plan or more credits",
                    403: "API key and the ElevenLabs plan allow",
                    404: settings,
                    422: {name: "The request was not accepted. " + hint for name, hint in settings.items()},
                    429: "quota or rate limit",
                    500: "problem of its own",
                    503: "problem of its own"}
        for status, hint in expected.items():
            # The service's own words are never repeated: they can hold anything.
            self.replies(status, {"detail": {"code": "something_new", "message": "never shown " + KEY}})
            for name, call in self.calls().items():
                with self.subTest(status=status, call=name):
                    message = self.failure(call)
                    self.assertTrue(message.startswith(f"ElevenLabs returned HTTP {status}. "), message)
                    self.assertIn(hint[name] if isinstance(hint, dict) else hint, message)
                    self.assertNotIn("never shown", message)

    def test_named_cause_is_more_exact_than_the_status(self):
        plan, voice, model = "paid plan or more credits", "Check the voice.", "Check the model."
        recorded = "could not use the recording. Record it again."
        for call, status, detail, hint in (
                ("speak", 401, {"status": "quota_exceeded", "message": "..."}, plan),
                ("speak", 401, {"code": "unauthorized", "status": "quota_exceeded"}, plan),
                ("speak", 402, {"code": "insufficient_credits"}, plan),
                ("speak", 403, {"code": "subscription_required"}, plan),
                ("speak", 400, {"code": "invalid_voice_id"}, voice),
                ("speak", 404, {"code": "voice_not_found", "status": "voice_not_found"}, voice),
                ("speak", 403, {"code": "voice_access_denied"}, "cannot use that voice"),
                ("speak", 400, {"code": "unsupported_model"}, model),
                ("transcribe", 404, {"code": "model_not_found"}, model),
                ("transcribe", 403, {"code": "model_access_denied"}, "cannot use that model"),
                ("transcribe", 400, {"code": "audio_too_short"}, recorded),
                ("transcribe", 400, {"code": "invalid_audio"}, recorded),
                ("transcribe", 400, {"code": "invalid_audio_format"}, recorded)):
            with self.subTest(detail=detail):
                self.replies(status, {"detail": {"type": "error", "message": "never shown", **detail}})
                message = self.failure(self.calls()[call])
                self.assertTrue(message.startswith(f"ElevenLabs returned HTTP {status}. "), message)
                self.assertIn(hint, message)
                self.assertNotIn("never shown", message)
        # A reply that names its cause in an unexpected way falls back to the status.
        for payload in (b"plain text", b'{"detail":[{"loc":["body","text"],"msg":"missing"}]}',
                        b'{"detail":{"code":["voice_not_found"]}}', b'{"detail":"voice_not_found"}', b"null"):
            with self.subTest(payload=payload):
                self.replies(422, payload)
                self.assertEqual(self.failure(self.calls()["speak"]), "ElevenLabs returned HTTP 422. "
                                 "The request was not accepted. Check the voice and the model.")

    def test_redirects_are_refused(self):
        self.replies(302, b"")
        for name, call in self.calls().items():
            with self.subTest(call=name):
                self.assertIn("ElevenLabs returned HTTP 302. Check the service address", self.failure(call))
        self.assertEqual(len(self.service.calls), 3)
        self.assertFalse(any(path == "/elsewhere" for _, path, _, _ in self.service.calls))

    def test_unreachable_service_is_reported(self):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            closed = f"http://127.0.0.1:{unused.getsockname()[1]}/v1"
        self.assertIn("could not be reached", self.failure(lambda: eleven.voices(KEY, closed)))
        # An address that no computer can have is refused before anything is sent.
        for name, call in self.calls("http://a..b/v1").items():
            with self.subTest(call=name):
                self.assertIn("could not be reached", self.failure(call))

    def test_network_failures_say_what_to_check(self):
        for failure in (TimeoutError("timed out"), error.URLError(ConnectionRefusedError(10061, "refused")),
                        ConnectionResetError(10054, "reset"), http.client.RemoteDisconnected("closed")):
            with self.subTest(failure=failure), patch.object(eleven, "opener") as opener:
                opener.return_value.open.side_effect = failure
                for call in self.calls().values():
                    self.assertEqual(self.failure(call), "ElevenLabs could not be reached or took too long to answer. "
                                                         "Check the internet connection and the service address.")
        for failure in (TimeoutError("timed out"), http.client.IncompleteRead(b"")):     # the reply breaks off
            with self.subTest(reading=failure), patch.object(eleven, "opener") as opener:
                opener.return_value.open.return_value.__enter__.return_value.read.side_effect = failure
                for call in self.calls().values():
                    self.assertIn("could not be reached or took too long", self.failure(call))
        self.assertEqual(self.service.calls, [])

    def test_address_must_be_a_web_address(self):
        for url in ("api.elevenlabs.io", "ftp://api.elevenlabs.io/v1", "file:///C:/recordings", "", 5):
            for name, call in self.calls(url).items():
                with self.subTest(url=url, call=name):
                    self.assertIn("service address", self.failure(call, 400))
        self.assertEqual(self.service.calls, [])


if __name__ == "__main__":
    unittest.main()
