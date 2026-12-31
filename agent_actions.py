"""Exactly-once, review-bound edit batches for connected clients.

A dry run and a commit execute the same registered domain operations as the
dashboard. A retry after a lost response can look up just the receipt. No
second command executor, copy of a document, chat or secret is stored here.
"""
import copy
import hashlib
import json
import store
from store import Problem

SCHEMA="""
CREATE TABLE IF NOT EXISTS operation_receipts(
 review TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
 principal TEXT NOT NULL, request_id TEXT NOT NULL, request_hash TEXT NOT NULL,
 receipt TEXT NOT NULL, PRIMARY KEY(review, principal, request_id));
CREATE INDEX IF NOT EXISTS pending_suggestions ON operation_receipts(review)
 WHERE json_extract(receipt,'$.state')='pending';
"""
# Only deterministic in-review changes without external side effects. Never a
# recursive tool, installation, account, signoff, export, or filesystem action.
ACTIONS=frozenset("""
 comment_create comment_update markup_create markup_update markup_delete
 markup_order markup_batch review_assign scale_set pdf_bookmark pdf_form_fill pdf_rotate
""".split())
SUGGEST=frozenset("comment_create comment_update markup_create markup_update markup_delete markup_batch".split())
MAX_STEPS=32
MAX_BYTES=1024*1024
OPS={
 "agent_preview":("Validate up to 32 ordered edits in a single review without saving them. Each step is {op,args}; omit review in args. Each drawing inside markup_batch counts as one edit. A request_id is a new unique key for this batch. Inspect effects and send the same request plus expected to agent_apply, or agent_propose when using a Suggest connection. This is not signoff.",["review","request_id","steps"],[]),
 "agent_apply":("Apply an agent_preview in one transaction. Same request_id and steps replay the original receipt without duplicating work. A 409 means request a fresh preview or use a new ID for different edits.",["review","request_id","steps","expected"],[]),
 "agent_propose":("Send an agent_preview to the reviewer’s approval inbox using the same request_id, steps and expected token. Requires a review-scoped Suggest connection. Suggest drawing edits or comment text, title, location and placement only. No edits happen until the reviewer approves. Poll agent_receipt for the outcome.",["review","request_id","steps","expected"],[]),
 "agent_undo":("Reverse your own eligible agent_apply transaction, only while the review is unchanged. Supply its request_id and revision as expected. Returns the original receipt marked undone. Never retries the original edits.",["review","request_id","expected"],[]),
 "agent_receipt":("Look up your own committed batch by request_id. Returns missing if this connection has no receipt for that review and key.",["review","request_id"],[])
}
FIELDS={"request_id":"string","steps":"array","expected":"string"}

def schema(name,props):
    props["request_id"].update(minLength=1,maxLength=100,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    if "steps" in props:
        props["steps"].update(minItems=1,maxItems=MAX_STEPS,items=dict(type="object",required=["op","args"],
            properties=dict(op=dict(type="string",enum=sorted(SUGGEST if name=="agent_propose" else ACTIONS)),
                            args=dict(type="object",description="Normal arguments for this operation, without review.")),
            additionalProperties=False))

def digest(value):
    try:
        data=json.dumps(value,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    except (TypeError,ValueError,RecursionError):
        raise Problem("Use finite numbers and ordinary JSON objects in edit batches.") from None
    if len(data)>MAX_BYTES:raise Problem("Use batches smaller than 1 MiB.",413)
    return hashlib.sha256(data).hexdigest()

def prepare(review,steps,grant,seed):
    from qc import OPS as registry
    if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS:
        raise Problem("Supply between 1 and 32 steps.")
    plan=[]
    remaining=MAX_STEPS
    for i,step in enumerate(steps,1):
        if (not isinstance(step,dict) or set(step)!={"op","args"} or
            not isinstance(step["op"],str) or step["op"] not in ACTIONS):
            raise Problem(f"Step {i} is not a supported in-review action.",403)
        op=step["op"]
        if grant and grant["role"]=="suggest" and op not in SUGGEST:
            raise Problem("Suggest only markup or comment changes inside this review.",403)
        params=copy.deepcopy(store.obj(step["args"]))
        if "review" in params and params["review"]!=review:
            raise Problem("Every step must belong to the same review.",403)
        params["review"]=review
        _,required,optional=registry[op]
        if set(required)-set(params) or set(params)-set(required+optional):
            raise Problem(f"Check the {op} parameters in step {i}.")
        if op=="markup_batch":
            import markups
            actions=markups.batch_actions(params["actions"])
            params["actions"]=actions
            for j,action in enumerate(actions,1):
                if "create" in action:
                    action["create"].setdefault("id","MK-"+digest((seed,i,j))[:16].upper())
            remaining-=len(actions)
        else:
            remaining-=1
        if remaining<0:
            raise Problem(f"Supply at most {MAX_STEPS} edits, including actions inside markup batches.")
        if grant:
            import agent_access
            agent_access.authorize(grant,op,params,proposal=grant["role"]=="suggest")
        if op in ("markup_create","comment_create"):
            record=store.obj(params[op.split("_")[0]])
            # A stable default identity also lets a caller compare previews.
            prefix="MK-" if op=="markup_create" else "QC-"
            record.setdefault("id",prefix+digest((seed,i))[:16].upper())
            if op=="comment_create" and (record.get("response") or record.get("status") in ("closed","disagreed")):
                raise Problem("The reviewer records final dispositions.",403)
        if op=="comment_update":
            changes=store.obj(params["changes"])
            if "response" in changes or changes.get("status") in ("closed","disagreed"):
                raise Problem("Use work_ask for a final response.",403)
        plan.append(dict(op=op,args=params))
    return plan

def operation(db,op,p,actor,client):
    import review_workflows
    import workspace_agent
    grant=store.connection_grant()
    subject=("grant",grant["id"]) if grant else ("local",client,store.string(actor,"actor",True,200))
    principal=digest(subject)
    review,request_id=p["review"],store.key(p["request_id"])
    key=(review,principal,request_id)
    row=db.execute("SELECT request_hash,receipt FROM operation_receipts WHERE review=? AND principal=? AND request_id=?",key).fetchone()
    def visible(value):
        public={k:v for k,v in value.items() if not k.startswith("_")}
        if grant and "agent_undo" not in agent_access.tools(grant):public.pop("can_undo",None)
        return public
    import agent_access
    if op=="agent_propose" and (not grant or grant["role"]!="suggest"):
        raise Problem("Use a review-scoped Suggest connection for proposals.",403)
    if op=="agent_receipt":
        if not row:return dict(state="missing",review=review,request_id=request_id)
        value=json.loads(row[1])
        if value["state"]=="pending":
            import agent_inbox
            value=agent_inbox.current(db,value)
        return visible(value)
    if op=="agent_undo":
        import agent_history
        if not row:raise Problem("This transaction was not found.",404)
        receipt=json.loads(row[1])
        if receipt["revision"]!=p.get("expected"):raise Problem("Check the revision on the original receipt.",409)
        if receipt["state"]=="undone":return dict(visible(receipt),replayed=True)
        receipt["undone_at"]=agent_history.undo(db,receipt.pop("_undo",None),actor,client)
        receipt.update(state="undone",can_undo=False)
        db.execute("UPDATE operation_receipts SET receipt=? WHERE review=? AND principal=? AND request_id=?",
                   (store.pack(receipt),*key))
        return visible(receipt)
    steps=p.get("steps")
    fingerprint=digest(steps)
    if row:
        if row[0]!=fingerprint:raise Problem("That request was already completed with different steps. Use a new request ID.",409)
        return dict(visible(json.loads(row[1])),replayed=True)
    plan=prepare(review,steps,grant,key)
    if grant and grant["role"]=="suggest":
        import agent_inbox
        plan=agent_inbox.canonical(plan)
    token=review_workflows.status(db,review,1)["token"]
    # Never convert a connected call into an owner or a workspace-assistant
    # request. Claims and response restrictions apply inside the transaction.
    def run(name,args):
        return store.execute(name,args,client,actor)
    undo_info={}
    def execute(commit=False,expected=None):
        return workspace_agent.transact(plan,actor,None,db=db,commit=commit,expected=expected,runner=run,receipt=undo_info)[1]
    effects=execute()
    if len(effects)>256:raise Problem("Too many affected review items. Split this batch.")
    expected=digest((key,fingerprint,token,digest(effects)))
    if grant and grant["role"]=="suggest" and len(effects)!=len(plan):
        raise Problem("Each suggested action must change exactly one comment or markup. Remove unchanged items.",409)
    if op=="agent_preview":
        return dict(state="preview",review=review,request_id=request_id,expected=expected,effects=effects,steps=len(plan))
    if p.get("expected")!=expected:
        raise Problem("The review, connection or proposed changes differ from the preview. Preview again.",409)
    if op=="agent_propose":
        import agent_inbox
        return visible(agent_inbox.submit(db,key,grant,fingerprint,steps,token,effects))
    execute(True,effects)
    # Only event references and changed field names are durable. A second
    # copy of personal annotations or form values would outlive deletion.
    events=[dict(id=e["id"],action=e["action"],fields=sorted(e["fields"])) for e in effects]
    receipt=dict(state="applied",review=review,request_id=request_id,at=store.now(),steps=len(plan),events=events,
                 revision=review_workflows.status(db,review,1)["revision"],**undo_info)
    db.execute("INSERT INTO operation_receipts VALUES(?,?,?,?,?)",(*key,fingerprint,store.pack(receipt)))
    return visible(receipt)
