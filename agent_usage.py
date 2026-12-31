"""Per-turn provider accounting. Missing fields are unknown, never zero.
Only numbers enter the ledger; no keys, prompts or provider reasoning.
"""
import contextlib
import contextvars
import math
from store import pack
_receipt=contextvars.ContextVar("active_usage",default=None)

def begin():
    return dict(requests=0,measurements=0,input_tokens=0,output_tokens=0,token_reports=0,cost_usd=0.0,cost_reports=0,
                request_bytes=0,images=0,tools=[],duration_ms=0,decision_calls=0)

@contextlib.contextmanager
def measure(usage,payload):
    usage["requests"]+=1
    usage["request_bytes"]+=len(pack(payload).encode())
    usage["images"]+=sum(1 for msg in payload.get("input",[]) if isinstance(msg,dict)
                        for piece in msg.get("content",[]) if isinstance(piece,dict) and piece.get("type")=="input_image")
    slot=_receipt.set(usage)
    try:yield
    finally:_receipt.reset(slot)

def record(info):
    bucket=_receipt.get()
    if bucket is None:return
    bucket["measurements"]+=1
    if not isinstance(info,dict):return
    tokens_in=info.get("input_tokens",info.get("prompt_tokens"))
    tokens_out=info.get("output_tokens",info.get("completion_tokens"))
    if all(type(n)==int and 0<=n<10**12 for n in (tokens_in,tokens_out)):
        bucket["token_reports"]+=1
        bucket["input_tokens"]+=tokens_in;bucket["output_tokens"]+=tokens_out
    usd=info.get("cost_usd")
    if usd is None and info.get("currency")=="USD":usd=info.get("cost")
    if type(usd) in (int,float) and 0<=usd<10**9 and math.isfinite(usd):
        bucket["cost_reports"]+=1
        bucket["cost_usd"]=round(bucket["cost_usd"]+usd,10)
