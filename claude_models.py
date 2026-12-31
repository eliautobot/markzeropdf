"""Claude (Anthropic) models as a MarkZeroPDF brain, through Anthropic's official `anthropic` package.

The rest of the app speaks one request shape (OpenAI Responses: `instructions`, `input` items, `tools`) and expects
`message` and `function_call` items back. This module translates both ways and nothing else: it reads no project
data and keeps no conversation of its own.

Three rules of the Claude API shape the code below:

* A reply is sent back exactly as it arrived. Claude signs its thinking, and the signature covers everything said
  before it, so an edited or reordered conversation can be rejected. The first item returned by `complete()`
  therefore carries the Claude messages of that turn under "claude_content", and they are replayed as they are.
* The current models refuse a forced tool choice. When a caller needs one tool called, Claude is told so in the
  conversation, the reply is checked, and it is asked once more if the call is missing.
* Thinking is left to the model (never switched off, never given a budget) and its depth is set with the effort
  level. Sampling settings such as temperature are never sent.
* A tool loop sends its tools, its instructions and its growing conversation again at every step. They are marked
  for the service to keep ready, which makes each repeat cost a fraction of the first time. That, and the fallback
  for a declined request, are extras: a request that is turned down with them is asked again without them.

The package is imported only when a request needs it, so the app starts without it.
"""
import importlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import queue
import threading
import time

import distribution
import inference
from store import Problem, string

PRIVATE = {"claude_status", "claude_key_save"}  # browser-only operations, answered by operation()

EFFORTS = ["low", "medium", "high", "xhigh", "max"]
# Offered when the service's own list cannot be read. The first one is the default.
MODELS = [
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "efforts": EFFORTS},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "efforts": EFFORTS},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "efforts": EFFORTS},
]

TIME_LIMIT = 240     # seconds one model call may take in all; the app calls a turn stale after 300 s without progress
CONNECT_LIMIT = 15   # seconds to reach the service
CATALOG_LIMIT = 20   # seconds to read the list of models
MAX_TOKENS = 64000   # room in one streamed reply for thinking, the answer and tool requests
REISSUES = 2         # times a reply with an unreadable tool request is asked for again
PAUSES = 5           # times a paused reply is resumed
FINISHED = {"end_turn", "tool_use", "stop_sequence"}  # stop reasons of a reply that is complete

# When one of these models declines a request under Anthropic's safety rules, the service retries it on the model
# Anthropic recommends, inside the same call. Claude Haiku 5.5 has no such fallback.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

# The service keeps what is marked with this ready for five minutes, and reading it again costs a fraction of sending
# it anew. The assistant sends the same tools and instructions at every step of a turn, so this is most of its cost.
CACHE = {"type": "ephemeral"}
# The fallback adds a second chance and the service's own choice of what to keep ready saves money: a request means
# the same without them. They are also the settings that an account, a model or a release of the anthropic package
# may not offer. So a request that is turned down before any answer is asked again without one of them, then
# without the other, then without both, and what had to be left off is left off for that model until the app
# starts again.
EXTRAS = (("betas", "fallbacks"), ("cache_control",))
_left_off = {}                 # model: the names of the extras that are no longer sent with it
_left_off_lock = threading.Lock()

INSTALL_NOTE = "Claude models need the anthropic package, which is not installed. " + distribution.how_to_get("anthropic")
SIGN_IN_NOTE = ("Claude needs credentials: paste an API key from the Claude Console, or sign in on this computer with "
                "Anthropic's ant auth login; a Claude.ai chat subscription cannot be used by other apps, which are "
                "billed through a separate Claude Console account.")
SAVED_KEY_NOTE = "Claude will use the API key saved in MarkZeroPDF."
COMPUTER_NOTE = ("Claude will use the API key or sign-in already set up on this computer; run the connection test to "
                 "confirm it still works, because that cannot be checked without calling Claude.")
NO_SIGN_IN = ("Claude could not sign in: no API key is saved in MarkZeroPDF and no working sign-in was found on this "
              "computer. Paste an API key from the Claude Console, or sign in with Anthropic's ant auth login. If you "
              "have just signed in, the anthropic package may be too old to read that sign-in. "
              + distribution.how_to_get("anthropic", newer=True))
SIGN_IN_REFUSED = ("Claude did not accept the API key or sign-in found on this computer. Sign in again with "
                   "Anthropic's ant auth login, or paste an API key from the Claude Console.")
OUTDATED = "The installed anthropic package is too old for this request. " + distribution.how_to_get("anthropic", newer=True)
SLOW = "The model exceeded the inference time limit. Try a lower reasoning effort or a faster model."
CUT_SHORT = "Claude reached its output limit before finishing. Try a lower reasoning effort or a narrower request."
TOO_LONG = "This conversation has become too long for the Claude model. Start a new chat or narrow the page range."
UNREADABLE = "Claude sent a tool request that could not be read. Try again."
MUST_CALL = ("This step must be answered through the {name} tool: begin your reply by calling {name} "
             "and put the whole answer in that call.")
CALL_NOW = "You have not called {name}. Call the {name} tool now; this step cannot be completed in plain text."
NOT_THIS_TOOL = "Not run: this step only accepts a call to {name}."
SEND_AGAIN = "Not run, because another tool request in the same reply could not be read. Send this request again."

# What the reviewer reads for each kind of error the service reports, and the status the app answers with. The
# service names the kind with an error type; for a few errors it adds a more exact error code, which comes first.
SERVICE_NOTES = {
    "enforced_spend_limit_reached": ("The Claude account has reached its monthly spending limit, so Claude will not "
                                     "answer until the limit is raised or a new month starts. Check the limits in "
                                     "the Claude Console.", 429),
    "authentication_error": ("Claude did not accept the API key saved in MarkZeroPDF. Check in the Claude Console "
                             "that the key is still valid, then save it again.", 422),
    "billing_error": ("The Claude account has a billing problem. Check its plan and credit in the Claude Console.",
                      422),
    "permission_error": ("This Claude account is not allowed to use the chosen model. Choose another model, or check "
                         "the account in the Claude Console.", 422),
    "not_found_error": ("Claude does not offer this model to this account. Choose another model.", 422),
    "request_too_large": ("The request is too large for Claude. Narrow the page range or start a new chat.", 422),
    "rate_limit_error": ("Claude's rate limit for this account was reached. Wait a minute and try again.", 429),
    "overloaded_error": ("Claude is busy right now. Try again shortly.", 503),
    "timeout_error": (SLOW, 504),
    "api_error": ("Claude had a problem on its side. Try again shortly.", 502),
    "invalid_request_error": ("Claude did not accept this request. Try a narrower page range, another model or "
                              "another reasoning effort.", 502),
}
# The SDK's error classes, most specific first: the class for "500 or above" would also catch a 504 and a 529.
SERVICE_CLASSES = (
    ("AuthenticationError", "authentication_error"), ("PermissionDeniedError", "permission_error"),
    ("NotFoundError", "not_found_error"), ("ContentTooLargeError", "request_too_large"),
    ("RateLimitError", "rate_limit_error"), ("GatewayTimeoutError", "timeout_error"),
    ("OverloadedError", "overloaded_error"), ("InternalServerError", "api_error"),
    ("BadRequestError", "invalid_request_error"), ("UnprocessableEntityError", "invalid_request_error"),
)


class _Unreadable(Exception):
    """The SDK could not read a tool request at all. There is nothing to answer, so the reply is asked for again."""


class _Outdated(Exception):
    """This release of the anthropic package does not know one of the settings of a request."""


# ---------------------------------------------------------------------------------------------------------------
# Setting up: the package, the credentials and the saved key
# ---------------------------------------------------------------------------------------------------------------

def installed():
    """Whether the anthropic package can be imported. It is only looked for here, never imported."""
    importlib.invalidate_caches()  # notice a package that was installed while the app is running
    return importlib.util.find_spec("anthropic") is not None


def _sdk():
    """The anthropic package, imported on first use."""
    if not installed():
        raise Problem(INSTALL_NOTE, 422)
    return importlib.import_module("anthropic")


def _on_this_computer():
    """Whether the SDK should find credentials by itself: an environment variable or an `ant auth login` sign-in.

    Only names are looked at: which variables are set, and whether a sign-in profile exists. No credentials file is
    opened and no key is copied. A sign-in can have run out, which only a real request shows, so this is a hint
    for the settings page and the connection test is the proof.
    """
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    try:
        if os.environ.get("ANTHROPIC_CONFIG_DIR"):
            folder = Path(os.environ["ANTHROPIC_CONFIG_DIR"])
        elif os.name == "nt":
            folder = Path(os.environ["APPDATA"]) / "Anthropic"
        else:
            folder = Path.home() / ".config" / "anthropic"
        return any(entry.suffix == ".json" for entry in (folder / "configs").iterdir())
    except (OSError, KeyError, RuntimeError):
        return False


def _status(config):
    has_key = bool(config.get("key"))
    found = installed()
    computer = not has_key and _on_this_computer()
    note = INSTALL_NOTE if not found else SAVED_KEY_NOTE if has_key else COMPUTER_NOTE if computer else SIGN_IN_NOTE
    return {"installed": found, "has_key": has_key, "computer": computer,
            "ready": found and (has_key or computer), "note": note}


def status(account):
    """What the settings page shows for Claude. The key itself is never part of the answer."""
    with account.lock:
        config = account.read().get("claude", {})
    return _status(config)


def save_key(account, value):
    """Save the API key in this browser profile's protected settings; an empty value removes it."""
    key = string(value, "API key", False, 8192)
    if any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise Problem("The API key contains an invalid character.")
    with account.lock:
        state = account.read()
        config = state.setdefault("claude", {})
        if key:
            config["key"] = key
        else:
            config.pop("key", None)
        account.save(state)
        account.generation += 1
    return status(account)


def operation(account, op, p):
    if op == "claude_status":
        return status(account)
    if op == "claude_key_save":
        return save_key(account, p.get("key"))
    raise Problem("Unknown Claude operation.", 404)


def _client(sdk, config, limit):
    """An SDK client. A key saved in the app is used when there is one; otherwise the SDK resolves credentials by
    itself: ANTHROPIC_API_KEY, then ANTHROPIC_AUTH_TOKEN, then the `ant auth login` sign-in."""
    limits = sdk.Timeout(limit, connect=CONNECT_LIMIT)
    if config.get("key"):
        return sdk.Anthropic(api_key=config["key"], timeout=limits)
    try:
        return sdk.Anthropic(timeout=limits)
    except sdk.AnthropicError:  # a sign-in on this computer that the SDK cannot load
        raise Problem(NO_SIGN_IN, 422) from None


_asking = {}                   # the client structured() last used, and the credentials and time limit it was made for
_asking_lock = threading.Lock()


def _asker(sdk, config, limit):
    """The client for structured(): the one it used last when nothing about it changed, else a new one."""
    made_for = (sdk, config.get("key"), limit)
    with _asking_lock:
        if _asking.get("for") != made_for:
            _asking.update({"for": made_for, "client": _client(sdk, config, limit)})
        return _asking["client"]


# ---------------------------------------------------------------------------------------------------------------
# From the app's request to Claude's
# ---------------------------------------------------------------------------------------------------------------

def _text(words):
    return {"type": "text", "text": words}


def _picture(address):
    """A picture as Claude takes it: the app's data: URLs become base64 blocks, a web address stays a link."""
    if not address.startswith("data:"):
        return {"type": "image", "source": {"type": "url", "url": address}}
    kind, marker, data = address[5:].partition(";base64,")
    if not (kind and marker and data):
        raise Problem("A picture in this request is not in a form Claude can read.")
    return {"type": "image", "source": {"type": "base64", "media_type": kind.split(";")[0], "data": data}}


def _blocks(content):
    """What a user or a tool sent (plain text, or the app's text and picture parts) as Claude content blocks."""
    if isinstance(content, str):
        return [_text(content)] if content else []
    blocks = []
    for part in content:
        if part.get("type") == "input_image":
            blocks.append(_picture(part["image_url"]))
        elif part.get("text"):
            blocks.append(_text(part["text"]))
    return blocks


def _failed(words):
    """Whether a tool result reports a failure. The app reports one as a JSON object with an "error" message."""
    if '"error"' not in words:
        return False
    try:
        value = json.loads(words)
    except ValueError:
        return False
    return isinstance(value, dict) and isinstance(value.get("error"), str) and bool(value["error"])


def _result(item):
    """The outcome of one tool request, as the block that answers it. Pictures stay inside the result."""
    blocks = _blocks(item["output"])
    result = {"type": "tool_result", "tool_use_id": item["call_id"]}
    if blocks:
        result["content"] = blocks
    if _failed("".join(block["text"] for block in blocks if block["type"] == "text")):
        result["is_error"] = True
    return result


def _arguments(words):
    """The arguments of a tool request that another connection made, as the JSON object Claude requires. A request
    whose arguments were never an object is kept, so that its result still has a place, with no arguments."""
    try:
        value = json.loads(words)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _add(messages, role, blocks):
    """Append one message the way the API lays out a conversation.

    Consecutive user content becomes one message with every tool result first, as the API requires. Assistant
    messages are never merged or changed: they go back exactly as Claude produced them.
    """
    if not blocks:
        return
    if role == "user" and messages and messages[-1]["role"] == "user":
        merged = messages[-1]["content"] + list(blocks)
        messages[-1]["content"] = ([block for block in merged if block["type"] == "tool_result"]
                                   + [block for block in merged if block["type"] != "tool_result"])
    else:
        messages.append({"role": role, "content": list(blocks)})


def _messages(inputs):
    """The caller's transcript as Claude messages.

    A turn that came from this module is replayed from its "claude_content", unchanged, and its plain items are
    skipped. A turn from another connection has no such key and is rebuilt from its plain items.
    """
    if isinstance(inputs, str):
        inputs = [{"role": "user", "content": inputs}]
    messages = []
    replayed = False   # the assistant turn in hand was replayed, so its plain items are passed over
    rebuilt = None     # an assistant turn being rebuilt from plain items
    for item in inputs:
        kind = item.get("type")
        if "claude_content" in item:
            for message in item["claude_content"]:
                _add(messages, message["role"], message["content"])
            replayed, rebuilt = True, None
        elif item.get("role") == "user" or kind == "function_call_output":
            replayed, rebuilt = False, None
            _add(messages, "user", [_result(item)] if kind == "function_call_output" else _blocks(item["content"]))
        elif kind in ("message", "function_call") and not replayed:
            if kind == "message":
                said = (part.get("text") or part.get("refusal") for part in item.get("content", []))
                blocks = [_text(words) for words in said if words]
            else:
                blocks = [{"type": "tool_use", "id": item["call_id"], "name": item["name"],
                           "input": _arguments(item.get("arguments"))}]
            if blocks and rebuilt is None:
                rebuilt = {"role": "assistant", "content": []}
                messages.append(rebuilt)
            if blocks:
                rebuilt["content"].extend(blocks)
        # Anything else is another provider's private note (its reasoning, for example) and is not Claude's to read.
    return messages


def _rule(word, options):
    """A top-level either/or rule of a tool's schema, said in words for the tool's description."""
    count = {"oneOf": "exactly one", "anyOf": "at least one", "allOf": "every one"}[word]
    if all(isinstance(option, dict) and list(option) == ["required"] for option in options):
        choices = "; ".join(" and ".join(option["required"]) for option in options)
        return f"Input rule: give {count} of these: {choices}."
    return f"Input rule: the input must match {count} of these JSON Schemas: {json.dumps(options)}."


def _tool(tool):
    """One of the app's tools as a Claude tool definition.

    The schema is sent as it is, union types such as ["integer", "null"] included, with two exceptions at its top
    level. The API requires the words "type": "object" there, so they are added when missing. And it has no place
    there for an either/or rule, which moves into the description in words. The app checks every tool request
    itself, so what a tool accepts does not change. Strict mode is not asked for, because the app's schemas use
    limits that strict mode does not allow.
    """
    schema = dict(tool.get("parameters") or {"properties": {}})
    schema.setdefault("type", "object")
    rules = [_rule(word, schema.pop(word)) for word in ("oneOf", "anyOf", "allOf") if word in schema]
    description = " ".join([tool.get("description") or "", *rules]).strip()
    claude = {"name": tool["name"]}
    if description:
        claude["description"] = description
    # Tool requests stream as they are written, without the service buffering and checking each one first; the
    # checks that replace it are in _whole() and _turn().
    return dict(claude, input_schema=schema, eager_input_streaming=True)


def _with_fallbacks(request):
    if request["model"] in FALLBACK_MODELS:
        request.update(betas=[FALLBACK_BETA], fallbacks="default")
    return request


def _without(request, names):
    """The same request without the named settings."""
    return {name: value for name, value in request.items() if name not in names}


def _request(body):
    """The app's request as arguments for the SDK's streaming call, and the tool the caller insists on (or None)."""
    messages = _messages(body["input"])
    if not messages or messages[-1]["role"] != "user":
        raise Problem("There is nothing new to ask Claude.")
    request = {"model": body["model"], "max_tokens": MAX_TOKENS, "messages": messages}
    if body.get("instructions"):
        request["system"] = body["instructions"]
    forced = None
    if body.get("tools"):
        request["tools"] = [_tool(tool) for tool in body["tools"]]
        choice = body.get("tool_choice")
        if isinstance(choice, dict) and choice.get("name"):
            forced = choice["name"]
            request["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}  # at most one call
        else:
            # A tool loop sends the same tools and instructions, and its growing conversation, again at every
            # step. The tools and the instructions come first in a request, so the mark after the instructions
            # keeps both ready, whatever happens to the conversation; the setting for the whole request lets the
            # service keep the conversation ready as well. A question that is asked once (a forced tool call)
            # would only pay extra for either.
            if body.get("instructions"):
                request["system"] = [dict(_text(body["instructions"]), cache_control=CACHE)]
            request["cache_control"] = CACHE
    effort = (body.get("reasoning") or {}).get("effort")
    if effort:
        if effort not in EFFORTS:
            raise Problem(f"Claude has no reasoning effort called {effort}. Choose another effort.")
        request["output_config"] = {"effort": effort}
    return _with_fallbacks(request), forced


# ---------------------------------------------------------------------------------------------------------------
# Sending one request
# ---------------------------------------------------------------------------------------------------------------

def _read(client, request, events, stop):
    """The helper-thread half of _send(): run the SDK's streaming helper, pass on text as it arrives, then pass on
    the finished message, with the text of each tool request as Claude wrote it, or the failure."""
    try:
        start = client.beta.messages.stream if "betas" in request else client.messages.stream
        try:
            opening = start(**request)  # nothing is sent yet: that happens on entering the block below
        except TypeError:  # the call itself fails only when this release of the package lacks one of its settings
            raise _Outdated() from None
        written, pieces = {}, []
        with opening as stream:
            for event in stream:
                if stop.is_set():
                    return  # leaving the block closes the connection
                if event.type == "text":
                    events.put(("text", event.text))
                elif event.type == "input_json":
                    pieces.append(event.partial_json)
                elif event.type == "content_block_stop":
                    if event.content_block.type == "tool_use":
                        written[event.content_block.id] = "".join(pieces)
                    pieces = []
            message = stream.get_final_message()
        events.put(("message", (json.loads(message.to_json()), written)))
    except Exception as failure:  # handed to the calling thread, which decides what it means
        events.put(("failure", failure))


def _failure(sdk, failure, own_key):
    """What to raise for something that went wrong inside the anthropic package."""
    if isinstance(failure, sdk.APITimeoutError):  # a kind of connection error, so it is tested first
        return Problem(SLOW, 504)
    if isinstance(failure, sdk.APIConnectionError):
        return Problem("Claude could not be reached. Check the internet connection and try again.", 502)
    if isinstance(failure, sdk.APIStatusError):
        # An error code, when there is one, tells the most. Otherwise the class tells the kind of error. An error
        # that arrives inside a stream has only the general class, so there the service's own error type tells it.
        # The wording of an error is never matched.
        kind = getattr(failure, "error_code", None)
        if kind not in SERVICE_NOTES:
            kind = next((kind for name, kind in SERVICE_CLASSES if isinstance(failure, getattr(sdk, name, ()))),
                        getattr(failure, "type", None))
        if kind not in SERVICE_NOTES:
            kind = "api_error" if (getattr(failure, "status_code", None) or 0) >= 500 else "invalid_request_error"
        note, code = SERVICE_NOTES[kind]
        if kind == "authentication_error" and not own_key:
            note = SIGN_IN_REFUSED  # no key is saved here, so what was refused is what the SDK found by itself
        said = failure.body.get("error") if isinstance(getattr(failure, "body", None), dict) else None
        said = said.get("message") if isinstance(said, dict) else None
        if kind == "invalid_request_error" and isinstance(said, str) and said.strip():
            note += " Anthropic's explanation: " + " ".join(said.split())[:300]
        return Problem(note, code)
    if isinstance(failure, sdk.APIError):
        return Problem("Claude sent a reply this app could not read. Try again.", 502)
    if isinstance(failure, ValueError):
        return _Unreadable()
    if not own_key and isinstance(failure, (TypeError, sdk.AnthropicError)):
        # With no key saved here the SDK looks for credentials itself. It reports finding none with a plain
        # TypeError, and a sign-in it cannot use with an error of its own that is not an API error.
        return Problem(NO_SIGN_IN, 422)
    return failure


def _attempt(client, request, deadline, on_text):
    """Stream one request, once. Returns how it ended ("message" or "failure"), the finished message or the
    failure, and whether any of the reply had already been passed on.

    The SDK reads the stream on a helper thread, so that this thread can hold the whole call to one time limit
    whatever the connection is doing, and so that on_text runs on the caller's own thread. When time runs out, or
    on_text raises because the turn was stopped, the helper is told to stop and closes the connection at its next
    event, or when its own time limit ends a silent connection.
    """
    events, stop = queue.Queue(), threading.Event()
    threading.Thread(target=_read, args=(client, request, events, stop), name="markzeropdf-claude", daemon=True).start()
    heard = False
    try:
        while True:
            try:
                kind, value = events.get(timeout=max(deadline - time.monotonic(), 0))
            except queue.Empty:
                raise Problem(SLOW, 504) from None
            if kind != "text":
                return kind, value, heard
            heard = True
            if on_text:
                on_text(value)
    finally:
        stop.set()


def _turned_down(sdk, failure):
    """Whether a request was not accepted as it stands: by this release of the package, or by the service with the
    two answers it gives to a setting it does not know or does not offer to the account."""
    refusals = tuple(getattr(sdk, name) for name in ("BadRequestError", "PermissionDeniedError") if hasattr(sdk, name))
    return isinstance(failure, (_Outdated, *refusals))


def _send(sdk, client, request, deadline, on_text, own_key):
    """Stream one request. Returns the finished message as plain data, and the text of each tool request in it
    as Claude wrote it, by the request's id.

    A request that is turned down before anything of an answer arrived is sent again without its extras: each
    kind alone first, then all of them, so that only what the service will not take is given up (see EXTRAS). When
    that helps, those extras are left off for the model from then on. When it does not, the extras were not the
    reason, and the failure of the plain request is the one that is reported.
    """
    model = request["model"]
    with _left_off_lock:
        request = _without(request, _left_off.get(model, ()))
    kinds = [names for names in EXTRAS if any(name in request for name in names)]
    trials = [()] + [sum(chosen, ()) for count in range(1, len(kinds) + 1)
                     for chosen in itertools.combinations(kinds, count)]
    for dropped in trials:
        if time.monotonic() >= deadline:  # used up by earlier requests of the same turn: nothing more is sent
            raise Problem(SLOW, 504)
        kind, value, heard = _attempt(client, _without(request, dropped), deadline, on_text)
        if kind == "message":
            if dropped:
                with _left_off_lock:
                    _left_off[model] = frozenset(_left_off.get(model, ())) | frozenset(dropped)
            return value
        if heard or dropped == trials[-1] or not _turned_down(sdk, value):
            if isinstance(value, _Outdated):
                raise Problem(OUTDATED, 422) from None
            raise _failure(sdk, value, own_key) from None


# ---------------------------------------------------------------------------------------------------------------
# One assistant turn
# ---------------------------------------------------------------------------------------------------------------

def _kept(content):
    """The blocks of a reply that go back on later requests: all of them, unchanged, in the usual case.

    When the service moved a reply to a fallback model part-way through, it leaves a "fallback" block at the
    switch. What came before the last switch then goes back as its text only (the declined model's thinking and
    tool requests are dropped) and the fallback block stays exactly where it was.
    """
    switches = [index for index, block in enumerate(content) if block.get("type") == "fallback"]
    if not switches:
        return content
    return [block for index, block in enumerate(content)
            if index >= switches[-1] or block.get("type") in ("text", "fallback")]


def _declined(message):
    details = message.get("stop_details") or {}
    reason = details.get("explanation")
    words = "Claude declined this request under Anthropic's usage rules and gave no answer."
    if isinstance(reason, str) and reason.strip():
        words += " Its explanation: " + reason.strip()
    return words + " Rephrase the request, or choose another model."


def _unfinished(reason):
    """What to raise for a reply that stopped before it was complete. Nothing of such a reply is passed on: a tool
    request cut off at the output limit can look complete."""
    if reason == "max_tokens":
        return Problem(CUT_SHORT, 502)
    if reason == "model_context_window_exceeded":
        return Problem(TOO_LONG, 502)
    return Problem(f"Claude stopped before completing its reply ({reason}). Try again.", 502)


def _rejected(block, words):
    return {"type": "tool_result", "tool_use_id": block["id"], "is_error": True, "content": words}


def _whole(block, written):
    """Whether a tool request arrived whole.

    Tool requests stream without the service checking them, and the SDK reads them leniently: one that a stray
    quotation mark cut short still comes out as an object, only with part of it missing. So the text Claude wrote
    is read again here by the strict rules of JSON. Without that text (a request with no arguments has none) the
    object the SDK read stands.
    """
    if not isinstance(block.get("input"), dict):
        return False
    text = written.get(block["id"])
    if not text:
        return True
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _turn(sdk, client, request, forced, deadline, on_text, own_key):
    """Run one assistant turn to its end.

    Returns (refusal, added): the explanation when Claude declined, else None; and the Claude messages this turn
    adds after the caller's transcript, which is what has to be replayed on later requests. One turn is usually
    one request. It takes more when a reply has to be asked for again: a paused reply, a tool request that
    arrived broken, or a required tool call that was left out. All of them share one time limit.
    """
    added = []
    if forced:
        added.append({"role": "user", "content": [_text(MUST_CALL.format(name=forced))]})
    unreadable = repairs = pauses = 0
    reminded = False
    while True:
        messages = [dict(message) for message in request["messages"]]
        for message in added:
            _add(messages, message["role"], message["content"])
        try:
            message, written = _send(sdk, client, dict(request, messages=messages), deadline, on_text, own_key)
        except _Unreadable:
            unreadable += 1
            if unreadable > REISSUES:
                raise Problem(UNREADABLE, 502) from None
            continue
        unreadable = 0
        import agent_usage
        agent_usage.record(message.get("usage"))
        reason = message.get("stop_reason")
        if reason == "refusal":
            return _declined(message), []  # a declined turn is not replayed, and none of its tool requests is run
        content = _kept(message.get("content") or [])
        if reason == "pause_turn":
            pauses += 1
            if pauses > PAUSES:
                raise Problem("Claude paused several times without finishing its reply. Try again.", 502)
            _add(added, "assistant", content)  # sent back as it is; the service carries on from there
            continue
        if reason not in FINISHED:
            raise _unfinished(reason)
        calls = [block for block in content if block.get("type") == "tool_use"]
        broken = [block for block in calls if not _whole(block, written)]
        if broken:
            # A broken tool request is not passed on. Claude gets what it wrote back as an error, with the other
            # requests of the same reply, and sends them again.
            repairs += 1
            if repairs > REISSUES:
                raise Problem(UNREADABLE, 502)
            _add(added, "assistant", content)
            _add(added, "user", [_rejected(block, json.dumps({"INVALID_JSON": written.get(block["id"])
                                                              or json.dumps(block.get("input"))})
                                           if block in broken else SEND_AGAIN) for block in calls])
            continue
        if forced and not reminded and all(block["name"] != forced for block in calls):
            reminded = True
            _add(added, "assistant", content)
            _add(added, "user", [*(_rejected(block, NOT_THIS_TOOL.format(name=forced)) for block in calls),
                                 _text(CALL_NOW.format(name=forced))])
            continue
        _add(added, "assistant", content)
        return None, added


def _items(refusal, added):
    """The turn as the items the app expects, with the Claude messages to replay attached to the first one."""
    if refusal:
        return [{"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": refusal}],
                 "claude_content": []}]
    closing = []  # the assistant messages that end the turn: more than one only after a pause
    for message in reversed(added):
        if message["role"] != "assistant":
            break
        closing.insert(0, message)
    words = "".join(block["text"] for message in closing for block in message["content"] if block["type"] == "text")
    calls = [block for block in closing[-1]["content"] if block["type"] == "tool_use"] if closing else []
    items = []
    if words.strip():
        items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": words}]})
    for block in calls:
        items.append({"type": "function_call", "name": block["name"], "call_id": block["id"],
                      "arguments": json.dumps(block["input"], ensure_ascii=False)})
    if not items:
        raise Problem("The model returned an empty reply.", 502)
    items[0]["claude_content"] = added
    return items


def structured(config, model, system, text, schema, seconds=60):
    """Ask one question that must be answered as JSON matching `schema`, and return the parsed answer.

    The service guarantees the shape. It does not enforce number ranges or text and list lengths, so the SDK's
    transform_schema() moves those limits into the field descriptions, and the caller checks them in the answer.
    A release of the package without that helper gets the schema as it is.

    Questions asked one after the other with the same credentials share one connection to the service, so that
    a quick question does not start with a new connection every time.
    """
    sdk = _sdk()
    adapt = getattr(sdk, "transform_schema", None)
    request = {"model": model, "max_tokens": MAX_TOKENS, "messages": [{"role": "user", "content": [_text(text)]}],
               "output_config": {"format": {"type": "json_schema", "schema": adapt(schema) if adapt else schema}}}
    if system:
        request["system"] = system
    try:
        message, _ = _send(sdk, _asker(sdk, config, seconds), _with_fallbacks(request),
                           time.monotonic() + seconds, None, bool(config.get("key")))
    except _Unreadable:
        raise Problem("Claude sent a reply this app could not read. Try again.", 502) from None
    reason = message.get("stop_reason")
    if reason == "refusal":
        raise Problem(_declined(message), 502)
    if reason not in FINISHED:
        raise _unfinished(reason)
    words = "".join(block["text"] for block in message.get("content") or [] if block.get("type") == "text")
    try:
        answer = json.loads(words)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise Problem("Claude did not answer in the form that was asked for. Try again.", 502)
    return answer


class Claude(inference.Connection):
    """The Claude connection of one browser profile."""

    def __init__(self, account, config):
        super().__init__(account, "claude", "Claude")
        self.config = config
        self._client = None
        self._starting = threading.Lock()

    def _connected(self, sdk):
        """One SDK client for this connection, made on first use so that its requests share a network connection."""
        with self._starting:
            if self._client is None:
                self._client = _client(sdk, self.config, TIME_LIMIT)
            return self._client

    def status(self):
        self.check(self.generation)
        return {"sharing": _status(self.config)["ready"]}

    def models(self):
        """The models to choose from, the default first: the service's own list, or the built-in one without it."""
        self.check(self.generation)
        listed = []
        if installed():
            sdk = _sdk()
            try:
                catalog = self._connected(sdk).with_options(timeout=CATALOG_LIMIT, max_retries=0)
                # Every request asks for room for a reply of MAX_TOKENS, so a model that has less is left out.
                listed = [_model(entry) for entry in catalog.models.list()
                          if (getattr(entry, "max_tokens", None) or MAX_TOKENS) >= MAX_TOKENS]
            except (sdk.AnthropicError, TypeError, Problem):
                listed = []  # not signed in, offline or refused: the built-in list still lets the reviewer choose
        order = [model["id"] for model in MODELS]
        listed.sort(key=lambda model: order.index(model["id"]) if model["id"] in order else len(order))
        return listed or [dict(model, efforts=list(model["efforts"])) for model in MODELS]

    def complete(self, generation, body, on_text=None):
        self.check(generation)
        sdk = _sdk()
        request, forced = _request(body)
        refusal, added = _turn(sdk, self._connected(sdk), request, forced, time.monotonic() + TIME_LIMIT,
                               on_text, bool(self.config.get("key")))
        self.check(generation)
        return _items(refusal, added)

    def test(self, model):
        name = "connection_check"
        tool = {"type": "function", "name": name, "description": "Confirm that MarkZeroPDF can call tools.",
                "parameters": {"type": "object", "properties": {}}}
        output = self.complete(self.generation, {"model": model, "input": "Call connection_check now.",
                                                 "tools": [tool], "tool_choice": {"type": "function", "name": name}})
        if not any(item.get("type") == "function_call" and item["name"] == name for item in output):
            raise Problem("Claude answered, but this model did not call the test tool. Choose another model.", 422)
        return {"message": "Tool calling verified with " + model + "."}


def _model(entry):
    """One row of the service's model list as the model picker shows it, with the effort levels it supports."""
    capabilities = getattr(entry, "capabilities", None)
    levels = capabilities.get("effort") if isinstance(capabilities, dict) else None
    if isinstance(levels, dict):
        efforts = [level for level in EFFORTS if isinstance(levels.get(level), dict) and levels[level].get("supported")]
    else:
        efforts = next((list(model["efforts"]) for model in MODELS if model["id"] == entry.id), [])
    return {"id": entry.id, "label": getattr(entry, "display_name", None) or entry.id, "efforts": efforts}
