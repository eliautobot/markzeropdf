"""Tests for claude_models, run against a stand-in for the `anthropic` package.

No test here reaches the network or needs the real package. A small stand-in module is put in its place, with the
client, the streaming helper, the model list and the error classes named as Anthropic's documentation names them.

The stand-in proves the translation logic only: what MarkZeroPDF sends, what it does with each kind of reply and
how it words each failure. It does not prove that the real service accepts those requests. The connection test
on the settings page, with a real key or sign-in, is the proof of that.
"""
import importlib.machinery
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from chatgpt_account import Account
import claude_models
from store import Problem

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
THINKING = {"type": "thinking", "thinking": "", "signature": "signed-1"}  # the text is empty by default: kept anyway
READ = {"type": "function", "name": "read_source", "description": "Read one page.", "strict": False,
        "parameters": {"type": "object", "properties": {"page": {"type": "integer"}}, "required": ["page"],
                       "additionalProperties": False}}
PIN = {"type": "function", "name": "page_findings", "description": "Report the findings.", "strict": False,
       "parameters": {"type": "object", "properties": {"items": {"type": "array"}}, "required": ["items"]}}
FORCE_PIN = {"type": "function", "name": "page_findings"}
JPEG, PNG = "data:image/jpeg;base64,SlBFRw==", "data:image/png;base64,UE5H"


def text(words):
    return {"type": "text", "text": words}


def use(call, name, **arguments):
    return {"type": "tool_use", "id": call, "name": name, "input": arguments}


def picture(kind, data):
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}}


class Service:
    """What the stand-in service will answer, in order, and everything it was asked."""

    def __init__(self):
        self.replies = []   # one per request: a reply, or an error to raise as the stream opens
        self.requests = []  # each request as sent; "beta" tells which of the two endpoints took it
        self.clients = []   # the arguments each client was made with
        self.options = []   # the arguments of each with_options() call
        self.catalog = []   # the rows of the model list, or an error to raise
        self.sign_in = None  # an error to raise when a client is made without a key
        self.outdated = False  # behave like a release of the package that does not know a setting of the request
        self.unknown = ()    # the settings an older release of the package does not know; the rest it takes
        self.closed = threading.Event()


def stand_in(service):
    """A module that looks like `anthropic` from where claude_models stands."""
    sdk = types.ModuleType("anthropic")
    sdk.__spec__ = importlib.machinery.ModuleSpec("anthropic", None)

    class AnthropicError(Exception):
        pass

    class APIError(AnthropicError):
        def __init__(self, message="", body=None):
            super().__init__(message)
            self.message, self.body = message, body

    class APIConnectionError(APIError):
        pass

    class APITimeoutError(APIConnectionError):
        pass

    class APIStatusError(APIError):
        status_code = 200  # what an error that arrives inside a stream carries

        def __init__(self, message="", kind=None, body=None):
            super().__init__(message, body)
            self.type = kind

    class InternalServerError(APIStatusError):
        status_code = 500

    for name, code, base in (("BadRequestError", 400, APIStatusError), ("AuthenticationError", 401, APIStatusError),
                             ("PermissionDeniedError", 403, APIStatusError), ("NotFoundError", 404, APIStatusError),
                             ("ContentTooLargeError", 413, APIStatusError), ("RateLimitError", 429, APIStatusError),
                             ("UnprocessableEntityError", 422, APIStatusError),
                             ("GatewayTimeoutError", 504, InternalServerError),
                             ("OverloadedError", 529, InternalServerError)):
        setattr(sdk, name, type(name, (base,), {"status_code": code}))

    class Timeout:
        def __init__(self, total, **parts):
            self.total, self.parts = total, parts

    class Stream:
        def __init__(self, reply):
            self.reply = reply

        def __iter__(self):
            for step in self.reply.get("events", ()):
                if callable(step):
                    step()
                elif isinstance(step, Exception):
                    raise step
                else:
                    yield types.SimpleNamespace(type="text", text=step) if isinstance(step, str) else step
            # Each tool request then arrives as the text Claude wrote, in two pieces, and every block is closed.
            for block in self.reply.get("content", ()):
                if block["type"] == "tool_use":
                    written = self.reply.get("written", {}).get(block["id"], json.dumps(block["input"]))
                    for piece in (written[:5], written[5:]):
                        yield types.SimpleNamespace(type="input_json", partial_json=piece)
                yield types.SimpleNamespace(type="content_block_stop",
                                            content_block=types.SimpleNamespace(type=block["type"], id=block.get("id")))

        def get_final_message(self):
            message = {key: value for key, value in self.reply.items() if key not in ("events", "written")}
            return types.SimpleNamespace(to_json=lambda: json.dumps(message))

    class Manager:
        def __init__(self, reply):
            self.reply = reply

        def __enter__(self):
            if isinstance(self.reply, Exception):
                raise self.reply
            return Stream(self.reply)

        def __exit__(self, *failure):
            service.closed.set()
            return False

    class Messages:
        def __init__(self, beta):
            self.beta = beta

        def stream(self, **request):
            if service.outdated or any(name in request for name in service.unknown):
                raise TypeError("stream() got an unexpected keyword argument")
            # The round trip through JSON copies the request and proves that it is plain data.
            service.requests.append(json.loads(json.dumps(dict(request, beta=self.beta))))
            return Manager(service.replies.pop(0))

    class Models:
        def list(self):
            if isinstance(service.catalog, Exception):
                raise service.catalog
            return iter(service.catalog)

    class Anthropic:
        def __init__(self, **settings):
            if service.sign_in and "api_key" not in settings:
                raise service.sign_in
            service.clients.append(settings)
            self.messages = Messages(False)
            self.beta = types.SimpleNamespace(messages=Messages(True))
            self.models = Models()

        def with_options(self, **options):
            service.options.append(options)
            return self

    for item in (AnthropicError, APIError, APIConnectionError, APITimeoutError, APIStatusError, InternalServerError,
                 Timeout, Anthropic):
        setattr(sdk, item.__name__, item)
    sdk.transform_schema = lambda schema: dict(schema, transformed=True)
    return sdk


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.service = Service()
        self.sdk = stand_in(self.service)
        self.start(patch.dict(sys.modules, {"anthropic": self.sdk}))
        # No Anthropic setting of this computer reaches a test, and the sign-in folder is an empty one of our own.
        env = {name: value for name, value in os.environ.items() if not name.startswith("ANTHROPIC_")}
        self.start(patch.dict(os.environ, dict(env, ANTHROPIC_CONFIG_DIR=str(self.folder / "sign-in")), clear=True))
        self.account = Account(self.folder / "profile")
        self.claude = claude_models.Claude(self.account, {"key": "saved-key"})
        for kept in (claude_models._left_off, claude_models._asking):  # nothing of one test reaches the next
            kept.clear()
            self.addCleanup(kept.clear)
        self.addCleanup(self.never_sent)

    def start(self, change):
        value = change.start()
        self.addCleanup(change.stop)
        return value

    @property
    def sent(self):
        return self.service.requests

    def reply(self, *content, stop="end_turn", **more):
        self.service.replies.append(dict(content=list(content), stop_reason=stop, **more))

    def ask(self, on_text=None, **body):
        body.setdefault("model", HAIKU)
        body.setdefault("input", "Hello")
        return self.claude.complete(self.account.generation, body, on_text)

    def fails(self, status, words, call=None):
        with self.assertRaises(Problem) as raised:
            (call or self.ask)()
        self.assertEqual(raised.exception.status, status)
        self.assertIn(words, str(raised.exception))

    def never_sent(self):
        """Settings the current models reject must not appear in any request, whatever the test was about."""
        for request in self.sent:
            for banned in ("thinking", "temperature", "top_p", "top_k", "stream", "stop_sequences"):
                self.assertNotIn(banned, request)
            self.assertNotIn("budget_tokens", json.dumps(request))
            self.assertIn(request.get("tool_choice", {"type": "auto"})["type"], ("auto",))
            self.assertEqual(request["max_tokens"], 64000)
            self.assertFalse(any(tool.get("strict") for tool in request.get("tools", [])))


class Translation(Case):
    def test_system_prompt_text_and_pictures(self):
        self.reply(text("Hi"))
        out = self.ask(instructions="Be brief.", input=[
            {"role": "user", "content": "One"},
            {"role": "user", "content": [{"type": "input_text", "text": "Two"}, {"type": "input_image", "image_url": JPEG},
                                         {"type": "input_image", "image_url": "https://example.com/sheet.png"}]}])
        sent = self.sent[0]
        self.assertEqual((sent["model"], sent["system"]), (HAIKU, "Be brief."))
        self.assertEqual(sent["messages"], [{"role": "user", "content": [
            text("One"), text("Two"), picture("image/jpeg", "SlBFRw=="),
            {"type": "image", "source": {"type": "url", "url": "https://example.com/sheet.png"}}]}])
        self.assertEqual(out, [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hi"}],
                                "claude_content": [{"role": "assistant", "content": [text("Hi")]}]}])
        self.reply(text("Hi"))
        self.ask(input="Plain question")
        self.assertEqual(self.sent[1]["messages"], [{"role": "user", "content": [text("Plain question")]}])
        self.assertNotIn("system", self.sent[1])
        self.assertNotIn("tools", self.sent[1])
        self.fails(400, "not in a form Claude can read",
                   lambda: self.ask(input=[{"role": "user", "content": [{"type": "input_image", "image_url": "data:,x"}]}]))
        self.fails(400, "nothing new to ask", lambda: self.ask(input=[]))

    def test_a_turn_is_replayed_unchanged_and_its_tool_results_share_one_message(self):
        first = [THINKING, text("Looking."), use("toolu_1", "read_source", page=1), use("toolu_2", "read_source", page=2)]
        self.reply(*first, stop="tool_use")
        inputs = [{"role": "user", "content": "Check pages 1 and 2."}]
        out = self.ask(input=inputs, tools=[READ])
        self.assertEqual([(item["type"], item.get("name"), item.get("call_id")) for item in out],
                         [("message", None, None), ("function_call", "read_source", "toolu_1"),
                          ("function_call", "read_source", "toolu_2")])
        self.assertEqual(out[0]["content"], [{"type": "output_text", "text": "Looking."}])
        self.assertEqual([json.loads(item["arguments"]) for item in out[1:]], [{"page": 1}, {"page": 2}])
        self.assertEqual([key for item in out for key in item if key == "claude_content"], ["claude_content"])
        json.dumps(out)  # the app stores and measures what it gets back as JSON

        # The caller appends the items unchanged, then one result per call: a picture in one, a failure in the other.
        inputs += out
        inputs.append({"type": "function_call_output", "call_id": "toolu_1",
                       "output": [{"type": "input_text", "text": '{"page":1}'}, {"type": "input_image", "image_url": PNG}]})
        inputs.append({"type": "function_call_output", "call_id": "toolu_2",
                       "output": '{"error":"No such page.","action":"Retry."}'})
        inputs.append({"role": "user", "content": "Finish with what you have."})
        self.reply(text("Done."))
        self.ask(input=inputs, tools=[READ])
        again = self.sent[1]["messages"]
        self.assertEqual(json.dumps(again[:1]), json.dumps(self.sent[0]["messages"]))
        self.assertEqual(again[1], {"role": "assistant", "content": first})  # thinking included, nothing added or dropped
        self.assertEqual(again[2:], [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "content": [text('{"page":1}'), picture("image/png", "UE5H")]},
            {"type": "tool_result", "tool_use_id": "toolu_2", "is_error": True,
             "content": [text('{"error":"No such page.","action":"Retry."}')]},
            text("Finish with what you have.")]}])
        self.assertEqual(self.sent[0]["tools"], self.sent[1]["tools"])

    def test_a_turn_from_another_connection_is_rebuilt_from_its_plain_items(self):
        self.reply(text("Fine."))
        self.ask(tools=[READ], input=[
            {"role": "user", "content": "Start."},
            {"type": "reasoning", "encrypted_content": "another provider's own"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Reading."}]},
            {"type": "function_call", "name": "read_source", "arguments": '{"page": 3}', "call_id": "call_9"},
            {"type": "function_call", "name": "read_source", "arguments": '{"page": 4', "call_id": "call_10"},
            {"type": "function_call_output", "call_id": "call_9", "output": "Page three."},
            {"type": "function_call_output", "call_id": "call_10", "output": '{"error":"Invalid arguments."}'},
            {"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": "I cannot."}]},
            {"role": "user", "content": "Go on."}])
        self.assertEqual(self.sent[0]["messages"], [
            {"role": "user", "content": [text("Start.")]},
            # Arguments that were never a JSON object cannot go to Claude as they are; the call keeps its place.
            {"role": "assistant", "content": [text("Reading."), use("call_9", "read_source", page=3),
                                              use("call_10", "read_source")]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_9", "content": [text("Page three.")]},
                {"type": "tool_result", "tool_use_id": "call_10", "is_error": True,
                 "content": [text('{"error":"Invalid arguments."}')]}]},
            {"role": "assistant", "content": [text("I cannot.")]},
            {"role": "user", "content": [text("Go on.")]}])

    def test_tool_schemas_are_adapted_without_changing_what_a_tool_accepts(self):
        renumber = {"type": "function", "name": "comment_renumber", "description": "Renumber a comment.", "strict": False,
                    "parameters": {"type": "object", "additionalProperties": False, "required": ["page"],
                                   "properties": {"page": {"type": ["integer", "null"], "minimum": 1},
                                                  "new_id": {"type": "string"}, "series": {"type": "string"}},
                                   "oneOf": [{"required": ["new_id"]}, {"required": ["series"]}]}}
        either = {"type": "function", "name": "either", "strict": False,
                  "parameters": {"type": "object", "properties": {}, "anyOf": [{"minProperties": 1}, {"required": ["a"]}]}}
        bare = {"type": "function", "name": "bare", "description": "No arguments."}
        loose = {"type": "function", "name": "loose", "parameters": {"properties": {"word": {"type": "string"}}}}
        before = json.dumps([renumber, either, bare, loose])
        self.reply(text("ok"))
        self.ask(tools=[renumber, either, bare, loose])
        first, second, third, fourth = self.sent[0]["tools"]
        self.assertEqual(fourth, {"name": "loose", "eager_input_streaming": True,  # the API insists on the type
                                  "input_schema": {"type": "object", "properties": {"word": {"type": "string"}}}})
        schema = dict(renumber["parameters"])
        del schema["oneOf"]
        self.assertEqual(first, {"name": "comment_renumber", "input_schema": schema, "eager_input_streaming": True,
                                 "description": "Renumber a comment. Input rule: give exactly one of these: new_id; series."})
        self.assertEqual(first["input_schema"]["properties"]["page"], {"type": ["integer", "null"], "minimum": 1})
        self.assertEqual(second["description"], 'Input rule: the input must match at least one of these JSON Schemas: '
                                                '[{"minProperties": 1}, {"required": ["a"]}].')
        self.assertEqual(second["input_schema"], {"type": "object", "properties": {}})
        self.assertEqual(third, {"name": "bare", "description": "No arguments.", "eager_input_streaming": True,
                                 "input_schema": {"type": "object", "properties": {}}})
        self.assertEqual(json.dumps([renumber, either, bare, loose]), before)  # the app's own definitions are untouched
        self.assertNotIn("tool_choice", self.sent[0])

    def test_effort_is_the_only_thinking_control(self):
        self.reply(text("a"))
        self.ask(reasoning={"effort": "xhigh"})
        self.assertEqual(self.sent[0]["output_config"], {"effort": "xhigh"})
        self.reply(text("b"))
        self.ask()
        self.assertNotIn("output_config", self.sent[1])
        self.fails(400, "no reasoning effort called minimal", lambda: self.ask(reasoning={"effort": "minimal"}))
        self.assertEqual(len(self.sent), 2)

    def test_refusal_fallbacks_only_where_the_service_offers_them(self):
        self.reply(text("a"))
        self.ask(model=OPUS)
        self.assertEqual((self.sent[0]["beta"], self.sent[0]["betas"], self.sent[0]["fallbacks"]),
                         (True, ["server-side-fallback-2026-07-01"], "default"))
        self.reply(text("b"))
        self.ask(model=HAIKU)
        self.assertFalse(self.sent[1]["beta"])
        self.assertNotIn("betas", self.sent[1])
        self.assertNotIn("fallbacks", self.sent[1])


class Extras(Case):
    """Keeping the repeated part of a tool loop ready, the refusal fallback, and doing without either."""
    KEPT = {"type": "ephemeral"}
    FALLBACK = frozenset({"betas", "fallbacks"})

    def loop(self, model=OPUS, **body):
        return self.ask(model=model, instructions="Be brief.", tools=[READ], **body)

    def refusal(self, words="fallbacks: Extra inputs are not permitted", kind=None):
        return (kind or self.sdk.BadRequestError)(body={"type": "error", "error": {"type": "invalid_request_error",
                                                                                   "message": words}})

    def test_what_a_tool_loop_repeats_is_kept_ready(self):
        self.reply(text("a"))
        self.loop(HAIKU)
        self.assertEqual(self.sent[0]["system"], [dict(text("Be brief."), cache_control=self.KEPT)])
        self.assertEqual(self.sent[0]["cache_control"], self.KEPT)
        self.reply(text("b"))
        self.ask(tools=[READ])  # no instructions: the conversation is still kept ready
        self.assertNotIn("system", self.sent[1])
        self.assertEqual(self.sent[1]["cache_control"], self.KEPT)
        # A question asked once would only pay for the keeping: a forced tool call, or a request without tools.
        self.reply(use("toolu_1", "page_findings", items=[]), stop="tool_use")
        self.ask(instructions="Be brief.", tools=[PIN], tool_choice=FORCE_PIN)
        self.reply(text("c"))
        self.ask(instructions="Be brief.")
        for once in self.sent[2:]:
            self.assertEqual(once["system"], "Be brief.")
            self.assertNotIn("cache_control", once)
        self.assertNotIn("cache_control", json.dumps(self.sent[2:]))

    def test_a_fallback_the_service_does_not_offer_is_left_off_for_that_model(self):
        self.service.replies += [self.refusal(), dict(content=[text("Hi")], stop_reason="end_turn")]
        heard = []
        out = self.loop(on_text=heard.append)
        self.assertEqual(out[0]["content"], [{"type": "output_text", "text": "Hi"}])
        first, second = self.sent
        self.assertEqual((first["beta"], first["fallbacks"], second["beta"]), (True, "default", False))
        self.assertEqual({name: value for name, value in first.items() if name not in ("beta", "betas", "fallbacks")},
                         {name: value for name, value in second.items() if name != "beta"})  # nothing else changed
        self.assertEqual(second["cache_control"], self.KEPT)
        self.assertEqual(claude_models._left_off, {OPUS: self.FALLBACK})
        # From then on the model is asked without it at once; another model is asked as before.
        self.reply(text("Again"))
        self.loop()
        self.assertEqual(len(self.sent), 3)
        self.assertNotIn("fallbacks", self.sent[2])
        self.reply(text("Sonnet"))
        self.loop("claude-sonnet-5-5")
        self.assertEqual(self.sent[3]["fallbacks"], "default")

    def test_only_what_the_service_will_not_take_is_given_up(self):
        # The service's own keeping is what it refuses here: the fallback is tried without first, then put back.
        self.service.replies += [self.refusal("cache_control: Extra inputs are not permitted"),
                                 self.refusal("cache_control: Extra inputs are not permitted"),
                                 dict(content=[text("Hi")], stop_reason="end_turn")]
        self.loop()
        self.assertEqual([("fallbacks" in sent, "cache_control" in sent) for sent in self.sent],
                         [(True, True), (False, True), (True, False)])
        self.assertEqual(self.sent[2]["system"], [dict(text("Be brief."), cache_control=self.KEPT)])  # the mark stays
        self.assertEqual(claude_models._left_off, {OPUS: frozenset({"cache_control"})})
        # Neither is offered: a permission answer counts as well, and both are left off.
        claude_models._left_off.clear()
        self.service.replies += [self.refusal(), self.refusal(kind=self.sdk.PermissionDeniedError), self.refusal(),
                                 dict(content=[text("Hi")], stop_reason="end_turn")]
        self.loop()
        self.assertEqual([("fallbacks" in sent, "cache_control" in sent) for sent in self.sent[3:]],
                         [(True, True), (False, True), (True, False), (False, False)])
        self.assertEqual(claude_models._left_off, {OPUS: self.FALLBACK | {"cache_control"}})
        self.reply(text("Plain"))
        self.loop()
        self.assertEqual(len(self.sent), 8)

    def test_a_request_that_fails_without_them_too_reports_that_failure(self):
        self.service.replies += [self.refusal("prompt is too long")] * 4
        self.fails(502, "Anthropic's explanation: prompt is too long", self.loop)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(claude_models._left_off, {})  # the extras were not the reason, so they are sent again
        self.reply(text("Hi"))
        self.loop()
        self.assertEqual((self.sent[4]["fallbacks"], self.sent[4]["cache_control"]), ("default", self.KEPT))
        # Any other failure is reported at once: asking again would not change it.
        self.service.replies.append(self.sdk.RateLimitError())
        self.fails(429, "Wait a minute and try again", self.loop)
        self.assertEqual(len(self.sent), 6)

    def test_an_answer_that_had_begun_is_not_asked_for_again(self):
        self.service.replies.append({"events": ["Half an ans", self.refusal()]})
        heard = []
        self.fails(502, "did not accept this request", lambda: self.loop(on_text=heard.append))
        self.assertEqual((len(self.sent), heard), (1, ["Half an ans"]))
        self.assertEqual(claude_models._left_off, {})

    def test_an_older_package_gets_the_request_without_the_settings_it_lacks(self):
        self.service.unknown = ("cache_control",)
        self.reply(text("Hi"))
        self.loop()
        self.assertEqual(len(self.sent), 1)  # the package turned the others down itself, before anything was sent
        self.assertEqual((self.sent[0]["fallbacks"], "cache_control" in self.sent[0]), ("default", False))
        self.assertEqual(claude_models._left_off, {OPUS: frozenset({"cache_control"})})
        self.service.unknown = ("cache_control", "fallbacks")
        self.reply(text("Hi"))
        self.loop("claude-sonnet-5-5")
        self.assertEqual(("fallbacks" in self.sent[1], "cache_control" in self.sent[1], self.sent[1]["beta"]),
                         (False, False, False))
        # A setting the request cannot do without is still said as it is.
        self.service.unknown = ("model",)
        self.fails(422, claude_models.OUTDATED, lambda: self.loop(HAIKU))

    def test_one_question_answered_as_json_does_without_a_fallback_too(self):
        self.service.replies += [self.refusal(), dict(content=[text('{"choice": "A"}')], stop_reason="end_turn")]
        answer = claude_models.structured({"key": "saved-key"}, OPUS, "", "Which?", {"type": "object"})
        self.assertEqual(answer, {"choice": "A"})
        self.assertEqual([sent["beta"] for sent in self.sent], [True, False])
        self.assertNotIn("cache_control", json.dumps(self.sent))


class ForcedTool(Case):
    def test_a_forced_tool_choice_becomes_an_instruction(self):
        asked = {"role": "user", "content": [{"type": "input_text", "text": "Inspect."}, {"type": "input_image", "image_url": JPEG}]}
        self.reply(THINKING, use("toolu_1", "page_findings", items=[]), stop="tool_use")
        out = self.ask(input=[asked], tools=[PIN], tool_choice=FORCE_PIN)
        sent = self.sent[0]
        self.assertEqual(sent["tool_choice"], {"type": "auto", "disable_parallel_tool_use": True})
        self.assertEqual(len(sent["messages"]), 1)  # the instruction joins the user's own message
        self.assertEqual(sent["messages"][0]["content"],
                         [text("Inspect."), picture("image/jpeg", "SlBFRw=="), text(claude_models.MUST_CALL.format(name="page_findings"))])
        self.assertEqual([(item["type"], item["name"]) for item in out], [("function_call", "page_findings")])
        # On the next request the instruction is still where it was, so the signed thinking stays valid.
        self.reply(text("Thanks."))
        self.ask(input=[asked, *out, {"type": "function_call_output", "call_id": "toolu_1", "output": "ok"}], tools=[PIN])
        self.assertEqual(json.dumps(self.sent[1]["messages"][:1]), json.dumps(sent["messages"]))
        self.assertEqual(self.sent[1]["messages"][1]["content"], [THINKING, use("toolu_1", "page_findings", items=[])])
        self.assertNotIn("tool_choice", self.sent[1])

    def test_a_missing_call_is_asked_for_once_more(self):
        lookup = dict(READ, name="lookup")
        self.reply(text("Plain answer."), use("toolu_0", "lookup", page=1), stop="tool_use")
        self.reply(use("toolu_1", "page_findings", items=[1]), stop="tool_use")
        out = self.ask(tools=[PIN, lookup], tool_choice=FORCE_PIN)
        again = self.sent[1]["messages"]
        self.assertEqual(again[-2], {"role": "assistant", "content": [text("Plain answer."), use("toolu_0", "lookup", page=1)]})
        self.assertEqual(again[-1]["content"], [
            {"type": "tool_result", "tool_use_id": "toolu_0", "is_error": True,
             "content": "Not run: this step only accepts a call to page_findings."},
            text(claude_models.CALL_NOW.format(name="page_findings"))])
        self.assertEqual([(item["type"], item["name"]) for item in out], [("function_call", "page_findings")])
        self.assertEqual([message["role"] for message in out[0]["claude_content"]], ["user", "assistant", "user", "assistant"])

    def test_a_call_that_never_comes_is_left_to_the_caller(self):
        self.reply(text("No."))
        self.reply(text("Still no."))
        out = self.ask(tools=[PIN], tool_choice=FORCE_PIN)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual([(item["type"], item["content"][0]["text"]) for item in out], [("message", "Still no.")])

    def test_connection_test(self):
        self.reply(use("toolu_1", "connection_check"), stop="tool_use")
        self.assertEqual(self.claude.test(OPUS), {"message": "Tool calling verified with claude-opus-5-5."})
        self.assertEqual(self.sent[0]["tool_choice"], {"type": "auto", "disable_parallel_tool_use": True})
        self.assertEqual([tool["name"] for tool in self.sent[0]["tools"]], ["connection_check"])
        self.reply(text("Hello."))
        self.reply(text("Hello again."))
        self.fails(422, "did not call the test tool", lambda: self.claude.test(OPUS))


class Replies(Case):
    def test_text_reaches_on_text_as_it_streams_and_thinking_does_not(self):
        self.reply(THINKING, text("Hello"), events=[
            "Hel", types.SimpleNamespace(type="thinking", thinking="private"),
            types.SimpleNamespace(type="input_json", partial_json="{"), "lo"])
        heard = []
        self.ask(on_text=heard.append)
        self.assertEqual(heard, ["Hel", "lo"])

    def test_a_stop_raised_by_on_text_reaches_the_caller(self):
        def stopped(_):
            raise InterruptedError("Turn stopped.")
        self.reply(text("Hello"), events=["Hel", "lo"])
        with self.assertRaises(InterruptedError):
            self.ask(on_text=stopped)

    def test_complete_replies(self):
        self.reply(THINKING, text("Answer."), stop="end_turn")
        self.assertEqual(self.ask()[0]["content"], [{"type": "output_text", "text": "Answer."}])
        self.reply(text("Answer."), stop="stop_sequence")
        self.assertEqual(self.ask()[0]["content"], [{"type": "output_text", "text": "Answer."}])
        self.reply(use("toolu_1", "read_source", page=4), stop="tool_use")
        self.assertEqual([item["type"] for item in self.ask(tools=[READ])], ["function_call"])

    def test_a_reply_cut_off_at_the_output_limit_is_not_passed_on(self):
        self.reply(text("Reading"), use("toolu_1", "read_source", page=1), stop="max_tokens")
        self.fails(502, "output limit", lambda: self.ask(tools=[READ]))

    def test_a_conversation_too_long_for_the_model_says_so(self):
        self.reply(text("Half"), use("toolu_1", "read_source", page=1), stop="model_context_window_exceeded")
        self.fails(502, "too long for the Claude model", lambda: self.ask(tools=[READ]))

    def test_an_unknown_stop_reason_or_an_empty_reply_is_a_failure(self):
        self.reply(text("Half"), stop="a_reason_added_later")
        self.fails(502, "(a_reason_added_later)")
        self.reply(THINKING)
        self.fails(502, "empty reply")

    def test_a_refusal_is_returned_as_one_and_not_replayed(self):
        self.reply(text("I was"), use("toolu_1", "read_source", page=1), stop="refusal",
                   stop_details={"category": "cyber", "explanation": "This request is not allowed."})
        out = self.ask(input=[{"role": "user", "content": "A"}], tools=[READ])
        self.assertEqual(len(out), 1)  # no tool request of a declined turn is passed on
        part = out[0]["content"][0]
        self.assertEqual((out[0]["type"], out[0]["role"], part["type"]), ("message", "assistant", "refusal"))
        self.assertIn("declined", part["refusal"])
        self.assertIn("This request is not allowed.", part["refusal"])
        self.reply(text("ok"))
        self.ask(input=[{"role": "user", "content": "A"}, *out, {"role": "user", "content": "B"}], tools=[READ])
        self.assertEqual(self.sent[1]["messages"], [{"role": "user", "content": [text("A"), text("B")]}])
        self.reply(stop="refusal", stop_details=None)  # declined before any output, with no details given
        self.assertEqual(self.ask()[0]["content"][0]["type"], "refusal")

    def test_a_paused_reply_is_sent_back_as_it_is_and_resumed(self):
        self.reply(THINKING, text("Part one. "), stop="pause_turn")
        self.reply(text("Part two."))
        out = self.ask()
        self.assertEqual(self.sent[1]["messages"], [*self.sent[0]["messages"],
                                                    {"role": "assistant", "content": [THINKING, text("Part one. ")]}])
        self.assertEqual(out[0]["content"], [{"type": "output_text", "text": "Part one. Part two."}])
        self.assertEqual(out[0]["claude_content"], [{"role": "assistant", "content": [THINKING, text("Part one. ")]},
                                                    {"role": "assistant", "content": [text("Part two.")]}])
        for _ in range(claude_models.PAUSES + 1):
            self.reply(text("More. "), stop="pause_turn")
        self.fails(502, "paused several times")

    def test_a_reply_moved_to_a_fallback_model_goes_back_by_the_documented_rule(self):
        switch = {"type": "fallback", "from": {"model": OPUS}, "to": {"model": "claude-opus-4-8"}}
        later = {"type": "thinking", "thinking": "", "signature": "signed-2"}
        self.reply(THINKING, text("Part"), use("toolu_old", "read_source", page=1), switch, later, text(" two"),
                   use("toolu_new", "read_source", page=2), stop="tool_use")
        out = self.ask(model=OPUS, tools=[READ])
        self.assertEqual(out[0]["content"], [{"type": "output_text", "text": "Part two"}])
        self.assertEqual([item["call_id"] for item in out[1:]], ["toolu_new"])  # the declined model's call is not run
        self.assertEqual(out[0]["claude_content"], [{"role": "assistant", "content": [
            text("Part"), switch, later, text(" two"), use("toolu_new", "read_source", page=2)]}])


class BrokenToolRequests(Case):
    def test_a_tool_request_that_is_not_an_object_goes_back_to_claude(self):
        bad = {"type": "tool_use", "id": "toolu_2", "name": "read_source", "input": "page 2"}
        self.reply(use("toolu_1", "read_source", page=1), bad, stop="tool_use")
        self.reply(use("toolu_3", "read_source", page=2), stop="tool_use")
        out = self.ask(tools=[READ])
        self.assertEqual(self.sent[1]["messages"][-2], {"role": "assistant", "content": [use("toolu_1", "read_source", page=1), bad]})
        self.assertEqual(self.sent[1]["messages"][-1], {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "is_error": True, "content": claude_models.SEND_AGAIN},
            {"type": "tool_result", "tool_use_id": "toolu_2", "is_error": True,
             "content": json.dumps({"INVALID_JSON": json.dumps("page 2")})}]})
        self.assertEqual([item["call_id"] for item in out], ["toolu_3"])
        self.assertEqual(len(out[0]["claude_content"]), 3)  # the exchange is part of the conversation from now on

    def test_a_tool_request_cut_short_by_a_stray_quotation_mark_is_not_passed_on(self):
        # Claude left the inch marks unescaped. Read leniently, as the SDK reads it, the comment ends at the first
        # one and the request still looks complete; the text Claude wrote shows that it is not.
        wrote = '{"page": 2, "text": "Replace the 18" RCP with a 24" RCP."}'
        self.reply(text("Adding."), use("toolu_1", "comment_add", page=2, text="Replace the 18"), stop="tool_use",
                   written={"toolu_1": wrote})
        self.reply(use("toolu_2", "comment_add", page=2, text='Replace the 18" RCP with a 24" RCP.'), stop="tool_use")
        out = self.ask(tools=[dict(READ, name="comment_add")])
        self.assertEqual(self.sent[1]["messages"][-1], {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "is_error": True,
             "content": json.dumps({"INVALID_JSON": wrote})}]})
        self.assertEqual([(item["type"], item.get("call_id")) for item in out], [("function_call", "toolu_2")])
        self.assertEqual(json.loads(out[0]["arguments"]), {"page": 2, "text": 'Replace the 18" RCP with a 24" RCP.'})
        # A request with no arguments has no text at all, or an empty object, and is complete either way.
        for wrote in ("", "{}"):
            self.reply(use("toolu_3", "read_source"), stop="tool_use", written={"toolu_3": wrote})
            self.assertEqual([item["arguments"] for item in self.ask(tools=[READ])], ["{}"])
        # Text that is whole JSON but not an object is no request either.
        for number in range(claude_models.REISSUES + 1):
            self.reply(use(f"toolu_{number}", "read_source"), stop="tool_use", written={f"toolu_{number}": "[1, 2]"})
        self.fails(502, "could not be read", lambda: self.ask(tools=[READ]))

    def test_tool_requests_that_stay_broken_end_the_turn(self):
        for number in range(claude_models.REISSUES + 1):
            self.reply({"type": "tool_use", "id": f"toolu_{number}", "name": "read_source", "input": None}, stop="tool_use")
        self.fails(502, "could not be read", lambda: self.ask(tools=[READ]))
        self.assertEqual(len(self.sent), claude_models.REISSUES + 1)

    def test_a_tool_request_the_sdk_cannot_parse_is_asked_for_again(self):
        self.service.replies.append({"events": ["Reading", ValueError("Unable to parse tool parameter JSON from model.")]})
        self.reply(use("toolu_1", "read_source", page=1), stop="tool_use")
        out = self.ask(tools=[READ])
        self.assertEqual(self.sent[0], self.sent[1])  # nothing to answer, so the same request goes out again
        self.assertEqual([item["call_id"] for item in out], ["toolu_1"])
        for _ in range(claude_models.REISSUES + 1):
            self.service.replies.append({"events": [ValueError("Unable to parse tool parameter JSON from model.")]})
        self.fails(502, "could not be read", lambda: self.ask(tools=[READ]))


class Limits(Case):
    def test_a_call_that_takes_too_long_is_stopped(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.reply(text("early and late"), events=["early", lambda: release.wait(5), "late"])
        heard = []
        started = time.monotonic()
        with patch.object(claude_models, "TIME_LIMIT", 0.3):
            self.fails(504, "exceeded the inference time limit", lambda: self.ask(on_text=heard.append))
        self.assertLess(time.monotonic() - started, 3)
        release.set()
        self.assertTrue(self.service.closed.wait(3))  # the stream was closed, not left running
        self.assertEqual(heard, ["early"])

    def test_nothing_more_is_sent_once_the_time_of_a_turn_is_used_up(self):
        # A turn can take several requests (a paused reply, a broken tool request); they share one time limit.
        with self.assertRaises(Problem) as late:
            claude_models._send(self.sdk, None, {"model": HAIKU}, time.monotonic() - 1, None, True)
        self.assertEqual((late.exception.status, str(late.exception)), (504, claude_models.SLOW))
        self.assertEqual(self.sent, [])

    def test_each_failure_is_worded_for_the_reviewer(self):
        sdk = self.sdk
        too_long = {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long"}}
        capped, coded = sdk.RateLimitError(), sdk.RateLimitError()
        capped.error_code = "enforced_spend_limit_reached"  # the monthly cap: waiting a minute would not help
        coded.error_code = "a_code_added_later"
        for failure, status, words in (
                (capped, 429, "monthly spending limit"),
                (coded, 429, "Wait a minute and try again"),
                (sdk.APITimeoutError(), 504, "time limit"),
                (sdk.APIConnectionError(), 502, "could not be reached"),
                (sdk.AuthenticationError(), 422, "did not accept the API key saved in MarkZeroPDF"),
                (sdk.PermissionDeniedError(), 422, "not allowed to use the chosen model"),
                (sdk.NotFoundError(), 422, "does not offer this model"),
                (sdk.ContentTooLargeError(), 422, "too large"),
                (sdk.RateLimitError(), 429, "Wait a minute and try again"),
                (sdk.GatewayTimeoutError(), 504, "time limit"),
                (sdk.OverloadedError(), 503, "busy right now"),
                (sdk.InternalServerError(), 502, "problem on its side"),
                (sdk.BadRequestError(body=too_long), 502, "Anthropic's explanation: prompt is too long"),
                (sdk.UnprocessableEntityError(), 502, "did not accept this request"),
                (sdk.APIStatusError(kind="billing_error"), 422, "billing problem"),
                (sdk.APIStatusError(kind="something_new"), 502, "did not accept this request"),
                (sdk.APIError(), 502, "could not read")):
            with self.subTest(type(failure).__name__):
                self.service.replies.append(failure)
                self.fails(status, words)

    def test_an_error_inside_a_stream_is_told_by_its_type(self):
        for kind, status in (("overloaded_error", 503), ("rate_limit_error", 429), ("api_error", 502)):
            self.service.replies.append({"events": ["Half an ans", self.sdk.APIStatusError(kind=kind)]})
            self.fails(status, claude_models.SERVICE_NOTES[kind][0])

    def test_a_changed_connection_is_noticed_before_and_after_the_call(self):
        with self.assertRaises(Problem) as stale:
            self.claude.complete(self.account.generation + 1, {"model": HAIKU, "input": "x"})
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(self.sent, [])

        def change():
            self.account.generation += 1
        self.reply(text("Hi"), events=[change])
        self.fails(409, "connection changed")
        self.assertEqual(len(self.sent), 1)
        for call in (self.claude.status, self.claude.models):
            self.fails(409, "connection changed", call)


class Credentials(Case):
    def test_the_saved_key_is_used_and_one_client_serves_the_connection(self):
        self.reply(text("a"))
        self.reply(text("b"))
        self.ask()
        self.ask()
        self.assertEqual(len(self.service.clients), 1)
        made = self.service.clients[0]
        self.assertEqual(made["api_key"], "saved-key")
        self.assertEqual((made["timeout"].total, made["timeout"].parts), (240, {"connect": 15}))

    def test_without_a_saved_key_the_sdk_finds_its_own_credentials(self):
        claude = claude_models.Claude(self.account, {})
        self.reply(text("a"))
        claude.complete(self.account.generation, {"model": HAIKU, "input": "x"})
        self.assertEqual(list(self.service.clients[0]), ["timeout"])  # no credential argument at all
        for failure in (TypeError("Could not resolve authentication method."), self.sdk.AnthropicError("The sign-in ran out.")):
            self.service.replies.append(failure)
            self.fails(422, claude_models.NO_SIGN_IN, lambda: claude.complete(self.account.generation, {"model": HAIKU, "input": "x"}))
        # A key or sign-in that the service refuses is the computer's, not one saved here, and the note says so.
        self.service.replies.append(self.sdk.AuthenticationError())
        self.fails(422, "found on this computer. Sign in again with Anthropic's ant auth login",
                   lambda: claude.complete(self.account.generation, {"model": HAIKU, "input": "x"}))
        self.service.replies.append(TypeError("a programming error"))
        with self.assertRaises(TypeError):  # with a saved key this cannot be about credentials, so it is not disguised
            self.ask()
        # A sign-in the SDK cannot even load is the same story, and the model picker still gets its built-in list.
        self.service.sign_in = self.sdk.AnthropicError("The sign-in profile is damaged.")
        unsigned = claude_models.Claude(self.account, {})
        self.fails(422, "ant auth login", lambda: unsigned.complete(self.account.generation, {"model": HAIKU, "input": "x"}))
        self.assertEqual(unsigned.models()[0]["id"], OPUS)


class Settings(Case):
    def test_package_missing(self):
        with patch.dict(sys.modules, {"anthropic": None}):
            self.assertFalse(claude_models.installed())
            info = claude_models.status(self.account)
            self.assertEqual((info["installed"], info["ready"]), (False, False))
            self.assertIn("python -m pip install anthropic", info["note"])
            for call in (self.ask, lambda: self.claude.test(HAIKU),
                         lambda: claude_models.structured({}, HAIKU, "", "q", {"type": "object"})):
                self.fails(422, claude_models.INSTALL_NOTE, call)
            self.assertEqual(self.claude.status(), {"sharing": False})
            self.assertEqual(self.claude.models()[0]["id"], OPUS)  # the picker still has something to show
        self.assertTrue(claude_models.installed())

    def test_package_too_old_for_the_request(self):
        self.service.outdated = True
        unsigned = claude_models.Claude(self.account, {})
        for call in (self.ask, lambda: unsigned.complete(self.account.generation, {"model": HAIKU, "input": "x"})):
            self.fails(422, claude_models.OUTDATED, call)  # said as it is, and not taken for a sign-in problem
        self.assertIn("python -m pip install --upgrade anthropic", claude_models.OUTDATED)
        self.assertEqual(self.sent, [])
        self.fails(422, claude_models.OUTDATED, lambda: claude_models.structured({}, HAIKU, "", "q", {"type": "object"}))

    def test_no_credentials(self):
        info = claude_models.status(self.account)
        self.assertEqual(info, {"installed": True, "has_key": False, "computer": False, "ready": False,
                                "note": claude_models.SIGN_IN_NOTE})
        for words in ("API key from the Claude Console", "ant auth login", "Claude.ai chat subscription cannot be used"):
            self.assertIn(words, info["note"])
        self.assertEqual(claude_models.Claude(self.account, {}).status(), {"sharing": False})

    def test_saving_and_removing_a_key(self):
        before = self.account.generation
        info = claude_models.operation(self.account, "claude_key_save", {"key": "  sk-ant-test-key  "})
        self.assertEqual(info, {"installed": True, "has_key": True, "computer": False, "ready": True,
                                "note": claude_models.SAVED_KEY_NOTE})
        self.assertNotIn("sk-ant-test-key", json.dumps(info))
        self.assertEqual(self.account.read()["claude"], {"key": "sk-ant-test-key"})
        self.assertEqual(self.account.generation, before + 1)
        self.assertEqual(claude_models.operation(self.account, "claude_status", {}), info)
        removed = claude_models.save_key(self.account, "")
        self.assertEqual((removed["has_key"], removed["ready"]), (False, False))
        self.assertEqual(self.account.read()["claude"], {})
        self.assertEqual(self.account.generation, before + 2)
        self.fails(404, "Unknown Claude operation", lambda: claude_models.operation(self.account, "claude_other", {}))

    def test_a_key_must_be_plain_printable_text(self):
        for bad in ("two words", "k" + chr(233) + "y", "line\nbreak", "x" * 8193, None, 7):
            with self.subTest(repr(bad)[:20]), self.assertRaises(Problem):
                claude_models.save_key(self.account, bad)
        self.assertNotIn("claude", self.account.read())

    def test_credentials_on_this_computer(self):
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            with patch.dict(os.environ, {name: "from-this-computer"}):
                info = claude_models.status(self.account)
                self.assertEqual((info["has_key"], info["computer"], info["ready"]), (False, True, True))
                self.assertEqual(info["note"], claude_models.COMPUTER_NOTE)
                self.assertNotIn("from-this-computer", json.dumps(info))
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):  # an empty setting is not a credential
            self.assertFalse(claude_models.status(self.account)["computer"])
        # A sign-in profile made by `ant auth login`. Only its presence is looked at; this one is an empty stand-in.
        profiles = self.folder / "sign-in" / "configs"
        profiles.mkdir(parents=True)
        (profiles / "default.json").write_text("{}", encoding="utf-8")
        self.assertTrue(claude_models.status(self.account)["computer"])
        self.assertEqual(claude_models.Claude(self.account, {}).status(), {"sharing": True})
        claude_models.save_key(self.account, "sk-ant-test-key")  # a key saved in the app comes first
        info = claude_models.status(self.account)
        self.assertEqual((info["has_key"], info["computer"], info["ready"]), (True, False, True))


class ModelList(Case):
    def row(self, name, label, levels=None, room=128000):
        tree = None if levels is None else {"effort": {level: {"supported": level in levels} for level in claude_models.EFFORTS}}
        return types.SimpleNamespace(id=name, display_name=label, capabilities=tree, max_tokens=room)

    def test_the_services_list_with_the_default_first(self):
        self.service.catalog = [self.row("claude-haiku-4-5", "Claude Haiku 4.5", [], room=64000),
                                self.row("claude-sonnet-5-5", "Claude Sonnet 5.5", ["low", "medium", "high"]),
                                self.row("claude-opus-4-1", "Claude Opus 4.1", [], room=32000),  # too little room
                                self.row("claude-opus-5-5", "Claude Opus 5.5", claude_models.EFFORTS),
                                self.row("claude-haiku-5-5", "", room=None)]
        self.assertEqual(self.claude.models(), [
            {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "efforts": ["low", "medium", "high", "xhigh", "max"]},
            {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "efforts": ["low", "medium", "high"]},
            {"id": "claude-haiku-5-5", "label": "claude-haiku-5-5", "efforts": ["low", "medium", "high", "xhigh", "max"]},
            {"id": "claude-haiku-4-5", "label": "Claude Haiku 4.5", "efforts": []}])
        self.assertEqual(self.service.options, [{"timeout": 20, "max_retries": 0}])

    def test_the_built_in_list_when_the_service_cannot_be_read(self):
        for catalog in (self.sdk.APIConnectionError(), self.sdk.AuthenticationError(), TypeError("no credentials"), []):
            self.service.catalog = catalog
            models = self.claude.models()
            self.assertEqual([model["id"] for model in models], ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"])
            self.assertTrue(all(model["efforts"] == claude_models.EFFORTS and model["label"] for model in models))
        models[0]["efforts"].append("changed by a caller")
        self.assertEqual(claude_models.MODELS[0]["efforts"], ["low", "medium", "high", "xhigh", "max"])


class Structured(Case):
    SCHEMA = {"type": "object", "required": ["choice", "confidence"],
              "properties": {"choice": {"type": "string", "enum": ["yes", "no"]}, "confidence": {"type": "number", "minimum": 0}}}

    def test_one_question_answered_as_json(self):
        self.reply(THINKING, text('{"choice": "yes", "confidence": 0.9}'))
        answer = claude_models.structured({"key": "decision-key"}, HAIKU, "Sort the comment.", "Comment 1", self.SCHEMA, seconds=45)
        self.assertEqual(answer, {"choice": "yes", "confidence": 0.9})
        sent = self.sent[0]
        self.assertEqual(sent["output_config"], {"format": {"type": "json_schema", "schema": dict(self.SCHEMA, transformed=True)}})
        self.assertEqual((sent["model"], sent["system"], sent["messages"]),
                         (HAIKU, "Sort the comment.", [{"role": "user", "content": [text("Comment 1")]}]))
        self.assertFalse(sent["beta"])
        self.assertNotIn("tools", sent)
        made = self.service.clients[-1]
        self.assertEqual((made["api_key"], made["timeout"].total), ("decision-key", 45))

    def test_questions_share_one_connection_until_the_credentials_change(self):
        def ask(key, seconds=45):
            self.reply(text('{"choice": "no", "confidence": 1}'))
            return claude_models.structured({"key": key} if key else {}, HAIKU, "", "Comment", self.SCHEMA, seconds=seconds)
        for _ in range(3):
            ask("decision-key")
        self.assertEqual(len(self.service.clients), 1)
        ask("another-key")
        ask("another-key", seconds=20)
        ask(None, seconds=20)
        self.assertEqual([(made.get("api_key"), made["timeout"].total) for made in self.service.clients],
                         [("decision-key", 45), ("another-key", 45), ("another-key", 20), (None, 20)])

    def test_a_release_of_the_package_without_the_schema_helper_gets_the_schema_as_it_is(self):
        del self.sdk.transform_schema
        self.reply(text('{"choice": "yes", "confidence": 0.5}'))
        self.assertEqual(claude_models.structured({}, HAIKU, "", "Comment", self.SCHEMA)["choice"], "yes")
        self.assertEqual(self.sent[0]["output_config"], {"format": {"type": "json_schema", "schema": self.SCHEMA}})

    def test_an_answer_that_cannot_be_used_is_a_failure(self):
        for reply, words in ((dict(content=[text("Yes, I think so.")], stop_reason="end_turn"), "form that was asked for"),
                             (dict(content=[text("[1, 2]")], stop_reason="end_turn"), "form that was asked for"),
                             (dict(content=[], stop_reason="refusal", stop_details=None), "declined this request"),
                             (dict(content=[text('{"choice"')], stop_reason="max_tokens"), "output limit"),
                             (dict(content=[], stop_reason="pause_turn"), "(pause_turn)"),
                             (self.sdk.RateLimitError(), "Wait a minute")):
            self.service.replies.append(reply)
            with self.assertRaises(Problem) as failed:
                claude_models.structured({}, OPUS, "", "Comment 1", self.SCHEMA)
            self.assertIn(words, str(failed.exception))
        self.assertTrue(self.sent[-1]["beta"])
        self.assertEqual(self.sent[-1]["fallbacks"], "default")
        self.assertNotIn("system", self.sent[-1])
        self.assertEqual(list(self.service.clients[-1]), ["timeout"])


if __name__ == "__main__":
    unittest.main()
