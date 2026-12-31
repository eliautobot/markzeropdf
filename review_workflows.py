"""Tools, assignments, sign-off and client handoff for a local review.
No accounts or claimed verification of the identity of a named reviewer.
"""
import hashlib
import json
import store
from store import Problem

SCHEMA="""
CREATE TABLE IF NOT EXISTS studio_tools (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, group_name TEXT NOT NULL,
 spec TEXT NOT NULL, width REAL NOT NULL, height REAL NOT NULL,
 created TEXT NOT NULL, UNIQUE(group_name,name)
);
"""
OPS={
 "toolset_list":("List reusable workspace tools grouped by set. The shared library is independent of reviews.",["review"],[]),
 "toolset_save":("Save the selected editable markup as a reusable tool in a named set. Excludes links, author and source metadata. Explicitly opt in to any included text.",["review","id","version","name","group_name"],["include_text","new_id"]),
 "toolset_remove":("Remove a tool from the shared library without changing placed markups.",["review","tool"],[]),
 "toolset_prepare":("Prepare a new markup, without saving, centered at a normalized point. Keeps physical size on different sheets. Use markup_create or markup_batch to place it.",["review","tool","doc","page","point"],["text"]),
 "toolset_apply":("Place a reusable tool at a normalized [x,y] point on a PDF page as an editable markup. Optional text overrides the template.",["review","tool","doc","page","point"],["text","new_id"]),
 "review_assign":("Assign a batch of comments to an owner and/or due date. Each item requires id and version. An empty owner or due clears that field. All-or-nothing.",["review","items"],["owner","due"]),
 "review_status":("Read revision-bound local sign-off, decision history, counts and the current review token. Local display names are not verified identities.",["review"],[]),
 "review_submit":("Submit the exact current review for sign-off. expected must be the token from review_status. This records a local assignment; no email is sent.",["review","expected","reviewer"],["message","due"]),
 "review_decide":("Record a reviewer decision in the local dashboard on an unchanged submission. Human confirmation required; agents may prepare, not self-certify.",["review","expected","decision"],["message","ack_open"]),
 "takeoff_summary":("Summarize quantities grouped by compatible types, label and unit. Excludes uncalibrated length/area from totals, retains those rows for inspection. Returns a local Excel download path.",["review"],["doc"]),
 "delivery_manifest":("Check a client package and prepare a local download link bound to this revision. Default: current marked PDFs, public register and quantities, no pins. Set ids to limit PDFs. Includes source content; not redaction. No sending or file writes.",["review"],["ids","pins","flatten","include_register","include_quantities","include_unplaced","final"]),
}
FIELDS={"items":"array","group_name":"string","include_text":"boolean","new_id":"string","tool":"string","point":"array","text":"string",
        "reviewer":"string","message":"string","due":"string","decision":"string","ack_open":"boolean","flatten":"boolean",
        "include_register":"boolean","include_quantities":"boolean","include_unplaced":"boolean","final":"boolean"}
WRITES={"review_assign","toolset_save","toolset_remove","toolset_apply","review_submit","review_decide"}
def schema(name,props):
    if name=="review_assign":props["items"].update(minItems=1,maxItems=250,items={"type":"object","properties":{"id":{"type":"string"},"version":{"type":"integer"}},"required":["id","version"],"additionalProperties":False})
    if "point" in props:props["point"].update(items={"type":"number","minimum":0,"maximum":1},minItems=2,maxItems=2)
    if "decision" in props:props["decision"]["enum"]=["approve","changes"]
    if "due" in props:props["due"]["description"]="Local due date YYYY-MM-DD or empty"

def flag(p,name,default=False):
    v=p.get(name,default)
    if type(v)!=bool:raise Problem(f"{name} must be true or false")
    return v

def tool_row(row):
    item=json.loads(row["spec"])
    return dict(id=row["id"],name=row["name"],group_name=row["group_name"],type=item["type"],
                color=item.get("color"),text=item.get("text",""),created=row["created"])

def save_tool(db,p,actor,client):
    import markups
    review=p["review"]
    _,body,_=markups._current(db,review,p.get("id"),p.get("version"))
    if body.get("image") or body.get("stamp") or body.get("turn"):
        raise Problem("Use the stamp library for pictures. Save a new, unrotated drawing for this tool.")
    name=store.string(p.get("name"),"name",True,80)
    group=store.string(p.get("group_name"),"group name",True,80)
    if db.execute("SELECT 1 FROM studio_tools WHERE group_name=? COLLATE NOCASE AND name=? COLLATE NOCASE",(group,name)).fetchone():
        raise Problem("That set already has a tool by this name. Choose another name.",409)
    spec={k:v for k,v in body.items() if k in markups.EDITABLE|{"type"} and k not in ("z","comment","fit","pdf_note","calibration")}
    if not flag(p,"include_text"):
        for key in ("text","subtext"):spec.pop(key,None)
        if body["type"] in set(markups.TEXT_BOXES)|{"stamp","note"}:
            raise Problem("This tool needs text. Choose Include label or select a different drawing.")
    # Validate saved geometry now, not at the next user's placement.
    markups.clean(db,review,dict(spec,doc=body["doc"],page=body["page"]),actor=actor)
    width,height=markups.page_size(store.source(db,review,body["doc"]),body["page"])
    key=store.key(p["new_id"]) if "new_id" in p else store.newkey()
    if db.execute("SELECT 1 FROM studio_tools WHERE id=?",(key,)).fetchone():raise Problem("This tool ID already exists.",409)
    db.execute("INSERT INTO studio_tools VALUES(?,?,?,?,?,?,?)",(key,name,group,store.pack(spec),width,height,store.now()))
    after=tool_row(db.execute("SELECT * FROM studio_tools WHERE id=?",(key,)).fetchone())
    store.event(db,actor,client,review,key,"toolset.save",{k:after[k] for k in ("name","group_name","type")})
    return after

def prepare(db,row,p):
    import markups
    body=json.loads(row["spec"])
    source=store.source(db,p["review"],p.get("doc"))
    w,h=markups.page_size(source,p.get("page"))
    x,y=markups._point(p.get("point"),"point")
    left,top,right,bottom=markups.box_of(body)
    sx,sy=row["width"]/w,row["height"]/h
    fit=max(1,(right-left)*sx,(bottom-top)*sy)
    sx/=fit;sy/=fit
    dx=min(max(x-(right+left)*sx/2,-left*sx),1-right*sx)
    dy=min(max(y-(bottom+top)*sy/2,-top*sy),1-bottom*sy)
    def moved(values):
        if not values:return []
        if isinstance(values[0],list):return [moved(v) for v in values]
        return [round(min(1,max(0,v*sy+dy if i%2 else v*sx+dx)),6) for i,v in enumerate(values)]
    for k in ("rect","points","tip","tips","quads","paths"):
        if k in body:body[k]=moved(body[k])
    if "text" in p:body["text"]=p["text"]
    body.update(doc=source["id"],page=p["page"])
    if "new_id" in p:body["id"]=store.key(p["new_id"])
    markups.clean(db,p["review"],body)
    return body

def status(db,review,limit=20):
    """Fingerprint everything being reviewed, not the viewer's scroll position,
    unrelated chat, tool library, or local file destinations."""
    import portfolio
    info=dict(db.execute("SELECT * FROM reviews WHERE id=?",(review,)).fetchone())
    h=hashlib.sha256()
    def add(v):
        h.update(json.dumps(v,sort_keys=True,separators=(",",":")).encode())
        h.update(b"\n")
    add(info)
    add(portfolio.details(db,"review",review))
    docs=[]
    for sid,body in db.execute("SELECT id,body FROM sources WHERE review=? ORDER BY id",(review,)):
        s=json.loads(body)
        add([sid,s["name"],s["label"],s["sha256"]])
        if s.get("pages"):docs.append({"id":sid,"name":s["name"],"pages":len(s["pages"])})
    counts=dict(comments=0,markups=0,open=0,unassigned=0)
    for r in db.execute("SELECT id,version,body FROM comments WHERE review=? ORDER BY id",(review,)):
        add(tuple(r)); c=json.loads(r["body"])
        counts["comments"]+=1
        if c["status"] not in ("closed","disagreed"):
            counts["open"]+=1
            if not c.get("owner"):counts["unassigned"]+=1
    for row in db.execute("SELECT id,version,body FROM markups WHERE review=? ORDER BY id",(review,)):
        add(tuple(row));counts["markups"]+=1
    for row in db.execute("SELECT doc,page,body FROM scales WHERE review=? ORDER BY doc,page",(review,)):add(tuple(row))
    revision=h.hexdigest()
    history=[]
    for seq,at,actor,raw in db.execute("SELECT seq,at,actor,changes FROM events WHERE review=? AND action='review.signoff' ORDER BY seq DESC LIMIT ?",(review,limit)):
        data=json.loads(raw)
        history.append(dict(data,seq=seq,at=at,actor=actor,current=data["revision"]==revision))
    last=history[0] if history else None
    state=("draft" if not last else "stale" if not last["current"] else last["state"])
    add(last["seq"] if last else 0)
    return dict(name=info["name"],state=state,revision=revision,token=h.hexdigest(),counts=counts,history=history,documents=docs)

def decide(db,op,p,actor,client):
    review=p["review"]
    current=status(db,review)
    if current["token"]!=p.get("expected"):raise Problem("The review changed. Check the latest version before continuing.",409)
    note=store.string(p.get("message",""),"message",False,2000)
    if op=="review_submit":
        reviewer=store.string(p.get("reviewer"),"reviewer",True,200)
        due=store.string(p.get("due",""),"due",False,10)
        if due:
            try:
                if store.dt.date.fromisoformat(due).isoformat()!=due:raise ValueError()
            except ValueError:raise Problem("Choose a valid due date.") from None
        if not current["documents"]:raise Problem("Add a PDF to submit this review.")
        state="pending"
    else:
        if client!="dashboard":raise Problem("A person must record the decision from the local review panel.",403)
        if current["state"]!="pending":raise Problem("Submit this version before recording a decision.",409)
        last=current["history"][0]
        reviewer,due=last["reviewer"],last["due"]
        state={"approve":"approved","changes":"changes"}.get(p.get("decision") if isinstance(p.get("decision"),str) else "")
        if not state:raise Problem("Choose Approve or Request changes.")
        if state=="changes" and not note:raise Problem("Describe the requested changes.")
        if state=="approved" and current["counts"]["open"] and not flag(p,"ack_open"):
            raise Problem("Acknowledge the unresolved comments before approval.",409)
    data=dict(state=state,revision=current["revision"],reviewer=reviewer,due=due,message=note,open=current["counts"]["open"])
    store.event(db,actor,client,review,review,"review.signoff",data)
    return status(db,review)

def operation(db,op,p,actor,client):
    review=p["review"]
    if op=="toolset_list":
        return dict(items=[tool_row(row) for row in db.execute("SELECT * FROM studio_tools ORDER BY group_name COLLATE NOCASE,name COLLATE NOCASE")])
    if op=="toolset_save":return save_tool(db,p,actor,client)
    if op.startswith("toolset_"):
        row=db.execute("SELECT * FROM studio_tools WHERE id=?",(store.key(p.get("tool")),)).fetchone()
        if not row:raise Problem("This tool is no longer in the library.",404)
        if op=="toolset_remove":
            store.event(db,actor,client,review,row["id"],"toolset.remove",dict(name=row["name"],group_name=row["group_name"]))
            db.execute("DELETE FROM studio_tools WHERE id=?",(row["id"],))
            return {"removed":True}
        spec=prepare(db,row,p)
        if op=="toolset_prepare":return {"markup":spec}
        import markups
        return markups.operation(db,"markup_create",dict(review=review,markup=spec),actor,client)
    if op=="review_assign":
        changes={k:p[k] for k in ("owner","due") if k in p}
        items=p.get("items")
        if not changes:raise Problem("Provide an owner or a due date.")
        if not isinstance(items,list) or not 1<=len(items)<=250:raise Problem("Choose between 1 and 250 comments.")
        seen=set()
        assigned=[]
        with store.share_transaction(db):
            for item in items:
                if set(store.obj(item))!={"id","version"}:raise Problem("Each assigned comment needs an id and version.")
                key=store.comment_id(db,review,store.key(item["id"]))
                if key in seen:raise Problem("Select each comment only once.")
                seen.add(key)
                result=store.execute("comment_update",dict(review=review,id=key,version=item["version"],changes=changes),client,actor)
                assigned.append(dict(id=result["id"],version=result["version"],owner=result["owner"],due=result.get("due","")))
        return dict(items=assigned)
    if op=="review_status":return status(db,review)
    if op in ("review_submit","review_decide"):return decide(db,op,p,actor,client)
    import delivery
    if op=="takeoff_summary":return delivery.takeoff(db,p)
    if op=="delivery_manifest":return delivery.manifest(db,p)
    raise Problem("Unsupported workflow.",404)
