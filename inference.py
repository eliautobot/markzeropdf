"""The browser's model connections (the Brain): the ChatGPT sign-in, Claude and OpenAI-compatible endpoints,
with the Chat Completions transport the endpoints use."""
import ipaddress
import json
import socket
import uuid
from urllib import error, parse, request
import assistant_stream

from store import Problem, string

PRIVATE = {"inference_status", "inference_save", "inference_select", "inference_remove",
           "inference_models", "inference_test", "inference_run"}


def base_url(value):
    value = string(value, "base URL", True, 2048)
    try:
        url = parse.urlsplit(value)
        url.port
        valid = url.hostname and url.scheme in ("https", "http") and url.username is None
    except ValueError:
        valid = False
    if not valid or url.query or url.fragment or any(c.isspace() or c == "\\" for c in value):
        raise Problem("Enter an HTTP or HTTPS API base URL without credentials, a query or a fragment.")
    return value.rstrip("/") if url.path.strip("/") else value.rstrip("/") + "/v1"


def settings(account, op, args):
    import claude_models    # that module builds on this one, so it is loaded when first needed
    with account.lock:
        state = account.read()
        profiles = state.setdefault("connections", {})
        active = state.get("provider", "chatgpt")
        key = args.get("id")
        if op == "inference_save":
            if key and key not in profiles:
                raise Problem("Connection no longer exists.", 409)
            url = base_url(args.get("url"))
            old = profiles.get(key, {})
            secret = args.get("api_key")
            if secret is None:
                secret = old.get("key", "") if old.get("url") == url else ""
            secret = string(secret, "API key", False, 8192)
            if any(ord(c)<33 or ord(c)>126 for c in secret):
                raise Problem("The API key contains an invalid character.")
            label = string(args.get("label"), "connection name", True, 90)
            model = string(args.get("model", ""), "default model", False, 200)
            key = key or uuid.uuid4().hex
            profiles[key] = dict(label=label, url=url, key=secret, model=model)
            active = key
        elif op == "inference_select":
            if key not in ("chatgpt", "claude") and key not in profiles:
                raise Problem("Unknown connection.", 404)
            active = key
        elif op == "inference_remove":
            if key not in profiles:
                raise Problem("Unknown connection.", 404)
            del profiles[key]
            state.get("audio_profiles",{}).pop("endpoint:"+key,None)
            state.get("assistant_prompts",{}).pop("endpoint/"+key,None)
            if active == key:
                active = "chatgpt"
        if op != "inference_status":
            state["provider"] = active
            account.save(state)
            account.generation += 1
        rows = [{"id":"chatgpt", "kind":"chatgpt", "label":"ChatGPT", "ready":account.status()["sharing"],
                 "openai_audio":bool(state.get("voice_keys",{}).get(state["selected"]) and account.status()["sharing"])},
                dict(claude_models.status(account), id="claude", kind="claude", label="Claude")]
        rows.extend(dict(id=k, kind="endpoint", label=v["label"], url=v["url"], model=v["model"],
                         has_key=bool(v["key"]), ready=True) for k,v in profiles.items())
        return {"active":active, "connections":rows}


def resolve(account, expected=None):
    import claude_models
    with account.lock:
        state = account.read()
        active = state.get("provider", "chatgpt")
        if expected is not None and expected != active:
            raise Problem("The active connection changed. Reopen the model picker.", 409)
        if active == "chatgpt":
            return BoundChatGPT(account)
        if active == "claude":
            return claude_models.Claude(account, state.get("claude", {}))
        return Endpoint(account, active, state["connections"][active])


class BoundChatGPT:
    id = "chatgpt"
    label = "ChatGPT"

    def __init__(self, account):
        self.account = account
        self.path, self.lock = account.path, account.lock
        self.initial_generation = account.generation

    @property
    def generation(self):
        return self.account.generation

    def status(self):
        with self.lock:
            if self.generation != self.initial_generation:
                raise Problem("The active connection changed.", 409)
            return self.account.status()

    def token(self, generation):
        if generation != self.initial_generation:
            raise Problem("The active connection changed.", 409)
        return self.account.token(self.initial_generation)

    def models(self):
        self.status()
        return self.account.models()


class EndpointHTTPError(Problem):
    def __init__(self, status, hint, unsupported_choice=False, unsupported_stream=False):
        super().__init__(f"Endpoint returned HTTP {status}. "+hint,502)
        self.unsupported_choice=unsupported_choice
        self.unsupported_stream=unsupported_stream


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def on_this_computer(url):
    host = (parse.urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def opener(url, *handlers):
    """An opener for one address. Services on this computer are never routed through an office proxy."""
    if on_this_computer(url):
        handlers = (request.ProxyHandler({}), *handlers)
    return request.build_opener(*handlers)


class Connection:
    """A model connection that answers requests itself, through complete().

    The ChatGPT sign-in is the one connection that is not of this kind: it hands out a plan token, and the
    Responses transport in review_agent makes the call."""

    def __init__(self, account, key, label):
        self.account, self.id, self.label = account, key, label
        self.path, self.lock = account.path, account.lock
        self.initial_generation = account.generation

    @property
    def generation(self):
        return self.account.generation

    def check(self, generation):
        if generation != self.generation or generation != self.initial_generation:
            raise Problem("The assistant connection changed. Start the request again.", 409)


class Endpoint(Connection):
    """Any server that speaks the OpenAI Chat Completions protocol."""

    def __init__(self, account, key, config):
        super().__init__(account, key, config["label"])
        self.config = config

    def status(self):
        self.check(self.generation)
        return {"sharing":True}

    def fetch(self, path, body=None, on_text=None):
        self.check(self.initial_generation)
        headers = {"Accept":"text/event-stream, application/json" if on_text else "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode()
        if self.config["key"]:
            headers["Authorization"] = "Bearer " + self.config["key"]
        req = request.Request(self.config["url"] + path, data=data, headers=headers)
        try:
            with opener(req.full_url, NoRedirect()).open(req, timeout=150 if data else 10) as reply:
                if on_text and reply.headers.get_content_type()=="text/event-stream":
                    return assistant_stream.chat_completion(reply,on_text)
                raw = reply.read(8*1024*1024+1)
                if len(raw)>8*1024*1024:
                    raise Problem("The endpoint returned more than 8 MiB.", 502)
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise ValueError()
                return result
        except error.HTTPError as exc:
            with exc:
                detail=exc.read(4096).lower()
            unsupported_choice=exc.code in (400,422) and any(v in detail for v in (b"tool_choice",b"tool choice"))
            unsupported_stream=(exc.code in (400,422,501) and b"stream" in detail and
                                any(v in detail for v in (b"unsupported",b"not support",b"not implemented",b"must be false",b"unknown",b"not permitted")))
            hints = {400:"Check the model's tool, image, context and effort support.",
                     401:"Check the API key.",403:"Check the API key and its permissions.",
                     404:"Check the API base URL and model ID.",429:"Retry after the endpoint has capacity."}
            raise EndpointHTTPError(exc.code,hints.get(exc.code,"Check the inference server."),unsupported_choice,unsupported_stream) from None
        except (TimeoutError,socket.timeout):
            raise Problem("The model exceeded the inference time limit. Try a lower reasoning effort or a faster model.",504) from None
        except (error.URLError, OSError):
            raise Problem("The inference server could not be reached or timed out. Check its address and server log.",502) from None
        except (ValueError, UnicodeError, RecursionError):
            raise Problem("The endpoint returned an invalid JSON response.",502) from None

    def models(self):
        preset = self.config["model"]
        try:
            rows = self.fetch("/models").get("data")
            if not isinstance(rows,list):
                raise Problem("The model catalog is unavailable. Enter a model ID in connection settings.",502)
        except Problem:
            if not preset:
                raise
            rows = []
        ids = [r["id"] for r in rows if isinstance(r,dict) and isinstance(r.get("id"),str) and r["id"]]
        return [dict(id=m,label=m,efforts=[]) for m in dict.fromkeys(([preset] if preset else [])+ids)]

    def complete(self, generation, body, on_text=None):
        self.check(generation)
        payload = {"model":body["model"], "messages":messages(body), "stream":on_text is not None}
        if body.get("tools"):
            payload["tools"] = [{"type":"function","function":{k:t[k] for k in ("name","description","parameters")}} for t in body["tools"]]
        choice = body.get("tool_choice")
        if isinstance(choice,dict):
            payload["tool_choice"] = {"type":"function","function":{"name":choice["name"]}}
        elif choice:
            payload["tool_choice"] = choice
        if body.get("reasoning"):
            payload["reasoning_effort"] = body["reasoning"]["effort"]
        while True:
            try:
                result = self.fetch("/chat/completions", payload, on_text if payload["stream"] else None)
                break
            except EndpointHTTPError as exc:
                if exc.unsupported_stream and payload["stream"]:
                    payload["stream"]=False
                elif exc.unsupported_choice and isinstance(payload.get("tool_choice"),dict) and len(payload.get("tools",[]))==1:
                    del payload["tool_choice"]
                else:
                    raise
        self.check(generation)
        try:
            import agent_usage
            agent_usage.record(result.get("usage"))
            choice = result["choices"][0]
            if choice.get("finish_reason") in ("length","content_filter"):
                raise Problem("The model stopped before completing its response. Check its context and output limits.",502)
            msg = choice["message"]
            output = []
            if msg.get("content"):
                if not isinstance(msg["content"],str):
                    raise ValueError()
                output.append(dict(type="message", role="assistant",content=[dict(type="output_text",text=msg["content"])]))
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                if not isinstance(fn["name"],str) or not isinstance(fn["arguments"],str):
                    raise ValueError()
                output.append(dict(type="function_call",name=fn["name"],arguments=fn["arguments"],
                                   call_id=call.get("id") or uuid.uuid4().hex))
            if msg.get("reasoning_content") and output:
                output[0]["reasoning_content"] = msg["reasoning_content"]
            return output
        except (TypeError,KeyError,IndexError,ValueError):
            raise Problem("The endpoint returned an invalid Chat Completions message.",502) from None

    def test(self, model):
        name = "connection_check"
        tool = dict(name=name,description="Confirm that MarkZeroPDF can call tools.",parameters={"type":"object","properties":{}})
        out = self.complete(self.generation,dict(model=model, tools=[tool],input="Call connection_check now."))
        if not any(c.get("name")==name for c in out):
            raise Problem("The endpoint responded, but this model did not call the test tool. Choose a tool-capable model.",422)
        return {"message":"Tool calling verified with "+model+"."}


def parts(content):
    if isinstance(content,str):
        return content
    return [({"type":"image_url","image_url":{"url":p["image_url"]}} if p["type"]=="input_image"
             else {"type":"text","text":p["text"]}) for p in content]


def messages(body):
    result = []
    if body.get("instructions"):
        result.append({"role":"system","content":body["instructions"]})
    inputs = body["input"]
    if isinstance(inputs,str):
        return result + [{"role":"user","content":inputs}]
    assistant = None
    images = []
    for item in inputs:
        kind = item.get("type")
        if kind != "function_call_output" and images:
            result.append(dict(role="user",content=images))
            images = []
        if kind in ("message","function_call"):
            if assistant is None:
                assistant = {"role":"assistant","content":None}
                result.append(assistant)
            if kind == "message":
                assistant["content"] = "".join(p["text"] for p in item["content"])
            else:
                assistant.setdefault("tool_calls",[]).append(dict(type="function",id=item["call_id"],
                    function=dict(name=item["name"],arguments=item["arguments"])))
            if item.get("reasoning_content"):
                assistant["reasoning_content"] = item["reasoning_content"]
            continue
        assistant = None
        if kind == "function_call_output":
            value = parts(item["output"])
            if isinstance(value,list):
                pictures = [p for p in value if p["type"]=="image_url"]
                if pictures:
                    images.extend([{"type":"text","text":"Evidence from tool call "+item["call_id"]},*pictures])
                value = "\n".join(p["text"] for p in value if p["type"]=="text")
            result.append(dict(role="tool",tool_call_id=item["call_id"],content=value))
        else:
            result.append(dict(role=item["role"],content=parts(item["content"])))
    if images:
        result.append(dict(role="user",content=images))
    return result

