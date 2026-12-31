"""Decode bounded provider streams while forwarding only user-visible response text."""
import json
import time

from store import Problem


def events(response):
    total = 0
    limit = 8 * 1024 * 1024
    started = time.monotonic()
    while True:
        if time.monotonic() - started > 150:
            raise Problem("The provider reached the time limit for this model response.", 504)
        try:
            line = response.readline(limit - total + 1)
        except TimeoutError:
            raise Problem("The provider stopped sending its response before it finished.", 504) from None
        except OSError:
            raise Problem("The connection to the model was interrupted during its response.", 502) from None
        if not line:
            return
        total += len(line)
        if total > limit:
            raise Problem("The model returned more than 8 MiB in one response.", 502)
        if not line.startswith(b"data:"):
            continue
        raw = line[5:].strip()
        if raw == b"[DONE]":
            return
        if raw:
            try:
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise ValueError()
            except (ValueError, RecursionError):
                raise Problem("The provider sent an unreadable streaming event.", 502) from None
            yield event


def chat_completion(response, on_text):
    text, reasoning, calls = [], [], {}
    finish = usage = None
    for event in events(response):
        if isinstance(event.get("usage"),dict):usage=event["usage"]
        if event.get("error"):
            raise Problem("The inference server interrupted its response.", 502)
        for choice in event.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta", {})
            part = delta.get("content")
            if isinstance(part, str) and part:
                text.append(part)
                on_text(part)
            private = delta.get("reasoning_content")
            if isinstance(private, str):
                reasoning.append(private)
            for item in delta.get("tool_calls") or []:
                index = item["index"]
                if type(index) is not int or not 0 <= index < 1024:
                    raise Problem("The inference server sent an invalid tool call index.", 502)
                call = calls.setdefault(index, {"id": [], "name": [], "arguments": []})
                if item.get("id"):
                    call["id"].append(item["id"])
                function = item.get("function") or {}
                for key in ("name", "arguments"):
                    if function.get(key):
                        call[key].append(function[key])
            if choice.get("finish_reason"):
                finish = choice["finish_reason"]
    if not finish:
        raise Problem("The inference stream ended before the model finished its reply.", 502)
    message = {"content": "".join(text), "reasoning_content": "".join(reasoning), "tool_calls": []}
    for index in sorted(calls):
        call = calls[index]
        message["tool_calls"].append({"id": "".join(call["id"]), "type": "function",
                                      "function": {key: "".join(call[key]) for key in ("name", "arguments")}})
    result={"choices":[{"message":message,"finish_reason":finish}]}
    if usage is not None:result["usage"]=usage
    return result
