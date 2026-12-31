"""A bounded, cursor-based feed of observed operations on the shared workspace."""
from collections import deque
from contextvars import ContextVar
import hashlib
import math
import threading
import time
import uuid

import store

FOCUS = "agent_focus"
VIEW_PROPERTIES={
    "surface":{"type":"string","enum":["read","markup","review"],"description":"Document workspace. Use toolbar panels to show detail."},
    "panel":{"type":"string","enum":["none","pages","outline","search","kit","forms","signature","ocr","redact","compress","rotate","merge","styles","compare","register","takeoff","signoff","output","tabs","file-status"],"description":"Show a workspace panel without submitting it; none closes panels."},
    "markup_id":{"type":"string","description":"Select an existing markup on the specified page."},
    "find":{"type":"string","maxLength":180,"description":"Search the current PDF, showing matches in the search panel."},
    "zoom":{"type":"number","minimum":0.25,"maximum":5,"description":"Fit-width multiple. 1 fits available width."}
}
SPEC = ("Show the reviewer your current page, pin, comment or draft field. When following is enabled use action=view and a review, doc and page to navigate, zoom, select a markup or show a Studio panel. No edit, export or signature occurs. Call before composing or working between tool calls, update when the target or actual draft changes, and finish or cancel when done. This only changes live presence.",["action"],["review","project","mode","id","doc","page","x","y","field","text",*VIEW_PROPERTIES])
COMMENT_OPS={"comment_create","comment_update","comment_renumber","comment_delete","comment_get","work_claim","work_ask","work_release","chat_post","chat_delete","chat_list","handoff_context","chat_wait"}
MARKUP_OPS={"markups_list","markup_get","markup_create","markup_update","markup_delete","markup_batch","markup_order","scale_get","scale_set","measurements_list"}
BULK={"pdf_import","comments_import","carry_forward"}
QUIET={"work_heartbeat"}
FIELDS={"text","title","response","notes","status","owner","ai","pin","delete","chat","markup"}
SAFE_KEYS={"project","review","doc","comment","field","text","mode","page","x","y",*VIEW_PROPERTIES}
records=ContextVar("activity_imports",default=None)


class Feed:
    def __init__(self,limit=4096):
        self.lock=threading.Lock()
        self.items=deque(maxlen=limit)
        self.instance=uuid.uuid4().hex
        self.seq=0
        self.closed={}
        self.latest={}

    def publish(self,who,op,phase,target,*,passive=False):
        with self.lock:
            if who["origin"]=="Assistant" and who["agent"] in self.closed:
                return self.closed[who["agent"]]
            self.seq+=1
            event=dict(seq=self.seq,at=int(time.time()*1000),agent=who["agent"],label=who["label"],origin=who["origin"],
                       op=op,phase=phase,target=clean(target))
            if passive:event["passive"]=True
            self.items.append(event)
            self.latest.pop(who["agent"],None)
            self.latest[who["agent"]]=event
            if len(self.latest)>self.items.maxlen:self.latest.pop(next(iter(self.latest)))
            if who["origin"]=="Assistant" and op=="assistant_turn" and phase in ("finished","canceled","failed","needs_input"):
                self.closed[who["agent"]]=event
                if len(self.closed)>self.items.maxlen:self.closed.pop(next(iter(self.closed)))
            return event

    def last_target(self,who,review,max_age=None):
        with self.lock:
            last=self.latest.get(who["agent"],{})
            if max_age is not None and time.time()*1000-last.get("at",0)>max_age:return {}
            target=last.get("target",{})
            return target if review is None or target.get("review")==review else {}

    def page(self,after,instance):
        with self.lock:
            reset=instance!=self.instance or after>self.seq or (self.items and after<self.items[0]["seq"]-1)
            if reset:
                # Restore the newest position for each recently observed agent, without replaying old navigation.
                latest={}
                now=int(time.time()*1000)
                for e in self.latest.values():
                    ttl=120000 if e["phase"] in ("working","draft","preview","thinking") else 12000
                    if now-e["at"]<ttl:latest[e["agent"]]=e
                    else:latest.pop(e["agent"],None)
                rows=sorted(latest.values(),key=lambda e:e["seq"])[-128:]
            else:
                rows=[]
                if after<self.seq:
                    for e in self.items:
                        if e["seq"]>after:rows.append(e)
                        if len(rows)==128:break
            return dict(instance=self.instance,reset=bool(reset),events=rows,
                        cursor=self.seq if reset or not rows else rows[-1]["seq"],latest=self.seq)


feed=Feed()


def identity(origin,label,session):
    name=str(label or origin)[:120]
    key=hashlib.sha256((origin+"\0"+str(session or name)[:200]).encode()).hexdigest()[:24]
    return dict(agent=key,label=name,origin=origin)


def clean(data):
    result={}
    for k in SAFE_KEYS:
        v=data.get(k)
        if isinstance(v,str) and v:
            result[k]=v[:1600 if k=="text" else 180]
        elif k=="zoom" and type(v) in (int,float) and .25<=v<=5:result[k]=v
        elif k=="page" and type(v) is int and v>0:result[k]=v
        elif k in ("x","y") and type(v) in (int,float) and math.isfinite(v) and 0<=v<=1:result[k]=v
    return result


def from_row(row):
    return {"doc":row.get("doc"),"page":row.get("page"),"x":row.get("x"),"y":row.get("y"),"comment":row.get("id")}

def context_lookup(op,p):
    """Collection reads supply context without selecting a different workspace view."""
    return (op in {"workspace_overview","catalog","sources_list","review_sync","work_list"}
            or op=="comments_list" and not (p.get("doc") and p.get("page"))
            or op=="events_list" and not p.get("id"))


def markup_label(body):
    """Words a viewer sees beside a markup an agent is drawing."""
    name=str(body.get("type") or "markup").capitalize()
    words=body.get("text") or ""
    return name+": "+words if isinstance(words,str) and words else name


def markup_place(review,op,p,r):
    """Sheet and point of a markup operation, from the saved drawing, the request or its result."""
    import markups
    if op in ("markups_list","measurements_list","scale_get"):return {"doc":p.get("doc"),"page":p.get("page"),"mode":"sheet" if p.get("doc") else None}
    if op=="scale_set":
        saved=r.get("scale") if "scale" in r else None
        label=saved.get("label") if isinstance(saved,dict) else None
        return {"doc":p.get("doc"),"page":p.get("page"),"field":"markup","text":"Scale: "+label if label else "Sheet scale"}
    if op=="markup_batch":
        # A group of changes is followed at its first one.
        actions=p.get("actions") if isinstance(p.get("actions"),list) else []
        try:first=markups.batch_actions(actions)[0] if actions else None
        except store.Problem:return {"field":"markup","text":"Markups"}
        verb,detail=next(iter(first.items())) if isinstance(first,dict) and len(first)==1 else (None,None)
        if verb not in ("create","update","delete") or not isinstance(detail,dict):return {"field":"markup","text":"Markups"}
        results=r.get("results")
        saved=results[0] if isinstance(results,list) and results and isinstance(results[0],dict) else {}
        place=markup_place(review,"markup_"+verb,{"markup":detail} if verb=="create" else detail,saved)
        if len(actions)>1:place["text"]=f"{len(actions)} markups"
        return place
    if op=="markup_order":
        # A change of stacking order is followed at the first markup it names.
        ids=p.get("ids") if isinstance(p.get("ids"),list) else []
        results=r.get("results")
        saved=results[0] if isinstance(results,list) and results and isinstance(results[0],dict) else {}
        place=markup_place(review,"markup_get",{"id":ids[0] if ids else None},saved)
        if len(ids)>1:place["text"]=f"{len(ids)} markups"
        return place
    body={}
    if op!="markup_create" and review and isinstance(p.get("id"),str):
        try:
            with store.connection() as db:body=markups._load(db,review,p["id"])[0]
        except store.Problem:pass
    new=p.get("markup") if op=="markup_create" else p.get("changes")
    body={**body,**(new if isinstance(new,dict) else {})}
    if r.get("type"):body=r                       # the saved record is the best description
    place={"doc":body.get("doc"),"page":body.get("page"),"field":"markup","text":markup_label(body)}
    try:
        if r.get("deleted"):pass                  # nothing left on the sheet to point at
        elif "x" in r and "y" in r:place.update(x=r["x"],y=r["y"])
        elif isinstance(body.get("at"),list) and len(body["at"])==2 and not body.get("rect"):place.update(x=body["at"][0],y=body["at"][1])
        else:place["x"],place["y"]=markups.anchor(body)
    except (KeyError,ValueError,TypeError,IndexError):pass   # a request still missing its geometry has no point yet
    return place


def target(op,p,result=None):
    review=p.get("review")
    t={"review":review,"project":p.get("project")}
    r=result if isinstance(result,dict) else {}
    if op in MARKUP_OPS:
        t.update(markup_place(review,op,p,r))
        return clean(t)
    if op in COMMENT_OPS or op==FOCUS:
        new=p.get("comment") if op=="comment_create" else None
        new=new if isinstance(new,dict) else {}
        cid=p.get("id") or new.get("id")
        old={}
        if review and cid and op!="comment_create":
            try:
                with store.connection() as db:
                    cid=store.comment_id(db,review,cid)
                    old=store.fetch(db,review,cid)
            except store.Problem:pass
        changes=p.get("changes",{})
        if not isinstance(changes,dict):changes={}
        fields=old|new|changes
        if op in {"comment_get","comment_update","comment_create","comment_renumber","comment_delete"}:fields.update(r)
        if op=="handoff_context":fields.update(r.get("comment",{}))
        if op==FOCUS:
            if any(k in p and old.get(k)!=p[k] for k in ("doc","page")):
                fields.update(page=None,x=None,y=None)
            fields.update({k:v for k,v in p.items() if k in ("doc","page","x","y")})
        t.update(from_row(fields));t["comment"]=fields.get("id") or cid
        if op==FOCUS:
            t.update(field=p.get("field"),text=p.get("text"),mode=p.get("mode"))
            t.update({k:p[k] for k in VIEW_PROPERTIES if k in p})
        elif op.startswith("chat_") or op=="work_ask":t.update(field="chat",text=p.get("message"))
        elif op=="comment_renumber":
            requested=r.get("id") or p.get("new_id")
            previous=p.get("id") if r else cid
            t.update(field="pin",text=f"{previous} → {requested}" if requested else "")
        elif op=="comment_delete":
            t.update(field="delete",text=old.get("text",""))
            if r.get("deleted"):t.update(x=None,y=None)
        elif op in {"comment_create","comment_update"}:
            field=next((k for k in ("text","response","notes","title","status","owner","ai") if k in (new or changes)),"pin")
            t.update(field=field,text=str(fields.get(field,"")))
    elif op in {"source_read","source_get","source_native","pdf_import","scan_pdf","source_add","file_open","source_find"}:
        t.update(doc=p.get("id") or r.get("id"),page=p.get("page") or p.get("first") or (1 if op=="source_read" else None))
    elif op in {"pdf_rotate","pdf_bookmark","pdf_ocr","pdf_compress","pdf_thumbnail","pdf_form_fields","pdf_form_fill","redaction_preview","revision_compare","revision_match","pdf_annotations","pdf_bookmarks"}:
        t.update(doc=p.get("id"),mode="sheet",page=p.get("page"))
    elif op=="markup_export":t.update(doc=p.get("doc"),mode="sheet")
    elif op.startswith("pages_") or op in {"pdf_save","pdf_saved"}:
        chosen=p.get("pages") if isinstance(p.get("pages"),list) else []
        first=next((n for n in chosen if type(n) is int),None) if op!="pages_insert" else p.get("at")
        t.update(doc=p.get("id"),page=first if type(first) is int else None,mode="sheet")
    elif op in {"print_start","print_preview"}:t.update(doc=p.get("id"),mode="sheet")
    elif op in {"catalog","workspace_overview"}:t["mode"]="projects"
    elif op=="work_list":t["mode"]="inbox"
    elif op=="events_list":t.update(mode="activity",comment=p.get("id"))
    elif op.startswith("project_"):t.update(project=p.get("id") or r.get("id"),mode="projects")
    elif op=="review_create":t.update(review=p.get("id") or r.get("id"),mode="projects")
    elif op=="pdf_open":t.update(review=r.get("review"),doc=r.get("source"),page=1 if r.get("source") else None)
    elif op in {"review_update","review_delete"}:t["mode"]="projects"
    elif op=="open_view":t.update({k:v for k,v in p.items() if k in SAFE_KEYS and k!="text"})
    elif op in {"comments_list","review_sync"}:t.update(doc=p.get("doc"),page=p.get("page"),mode="sheet" if p.get("doc") else "register")
    elif op in {"sources_list","export_review","carry_forward"}:t["mode"]="register" if op!="sources_list" else "projects"
    return clean(t)


def effect_target(event,*,preview=False):
    f=event["fields"];action=event["action"]
    t={"review":event["review"]}
    if action.startswith(("comment.","work.","chat.")):
        t.update(from_row(f));t["comment"]=event["id"]
        field=next((k for k in ("text","response","notes","status","owner") if k in f),"pin")
        t.update(field="chat" if action.startswith("chat.") else field,text=str(f.get(field,"")))
        if action=="comment.renumber":
            t.update(comment=f["old_id"] if preview else f["new_id"],field="pin",text=f"{f['old_id']} → {f['new_id']}")
        elif action=="comment.delete":
            t.update(field="delete",text=f.get("text",""))
            if not preview:t.update(x=None,y=None)
    elif action.startswith("markup."):
        t.update(doc=f.get("doc"),page=f.get("page"),field="markup",text=markup_label(f))
        if action!="markup.delete" or preview:t.update(x=f.get("x"),y=f.get("y"))
    elif action=="scale.set":t.update(doc=f.get("doc"),page=f.get("page"),field="markup",text="Scale: "+str(f.get("scale") or ""))
    elif action.startswith("project."):t.update(project=event["id"],mode="projects")
    elif action.startswith("review."):t.update(review=event["id"],mode="projects")
    elif action=="pdf.open":t.update(doc=f.get("source"),page=1 if f.get("source") else None)
    elif action=="source.add":t["doc"]=event["id"]
    elif action in ("source.pages","pdf.save","pdf.print"):t["doc"]=event["id"]
    return clean(t)


def capture_import(review,cid,comment):
    buffer=records.get()
    if buffer is not None:
        buffer.append(clean(dict(from_row(comment),review=review,comment=cid,field="text",text=comment.get("text"))))


def validate_view(p):
    for key in ("surface","panel"):
        if key in p and p[key] not in VIEW_PROPERTIES[key]["enum"]:raise store.Problem("Unknown workspace "+key+".")
    if "find" in p:
        store.string(p["find"],"search phrase",True,180)
        if p.get("panel","search")!="search":raise store.Problem("Use the search panel with find.")
    if "zoom" in p and (type(p["zoom"]) not in (float,int) or not .25<=p["zoom"]<=5):raise store.Problem("Choose a zoom between 0.25 and 5.")
    if "markup_id" in p:
        if not all(p.get(k) for k in ("review","doc","page")):raise store.Problem("Choose the drawing and page of the markup.")
        with store.connection() as db:
            if not db.execute("SELECT 1 FROM markups WHERE review=? AND id=? AND doc=? AND page=?",
                (p["review"],store.key(p["markup_id"]),p["doc"],p["page"])).fetchone():
                raise store.Problem("That markup is no longer on this page.",404)
    if any(k in p for k in VIEW_PROPERTIES) and p.get("mode","sheet")!="sheet":
        raise store.Problem("Choose sheet mode to navigate a PDF.")


def focus(who,p):
    action=p["action"]
    if any(k in p for k in VIEW_PROPERTIES):
        if not all(k in p for k in ("review","doc","page")):raise store.Problem("Provide a review, document and page to show a PDF workspace.")
        validate_view(p)
    if action not in ("view","draft","finish","cancel"):raise store.Problem("Unknown live focus action.")
    with store.connection() as db:
        if "review" in p:store.require_review(db,p["review"])
        elif any(k in p for k in ("id","doc","page","field","text","x","y")):raise store.Problem("Choose a review for this target.")
        if "mode" in p and p["mode"] not in ("projects","sheet","register","activity","inbox","misc"):raise store.Problem("Unknown workspace view.")
        if "project" in p and not db.execute("SELECT 1 FROM projects WHERE id=?",(store.key(p["project"]),)).fetchone():raise store.Problem("Project not found.",404)
        if "doc" in p:
            source=store.source(db,p["review"],p["doc"])
            if "page" in p and (type(p["page"])!=int or not 1<=p["page"]<=len(source["pages"])):raise store.Problem("Invalid focus page.")
        elif "page" in p:raise store.Problem("Specify the source document with the page.")
    if "id" in p:store.key(p["id"])
    if "field" in p and p["field"] not in FIELDS:raise store.Problem("Unknown focus field.")
    if "text" in p:store.string(p["text"],"draft text",False,24000)
    if "x" in p or "y" in p:
        if "page" not in p or any(type(p.get(k)) not in (int,float) or not 0<=p[k]<=1 for k in ("x","y")):
            raise store.Problem("A live pin requires a page and a pair of displayed coordinates.")
    place=target(FOCUS,p)
    if action in ("finish","cancel") and not (set(p)-{"review","action"}):place=feed.last_target(who,p.get("review")) or place
    e=feed.publish(who,FOCUS,{"view":"working","draft":"draft","finish":"finished","cancel":"canceled"}[action],place)
    return {"seq":e["seq"]}


def observe(who,op,p,execute,staged=False):
    if op==FOCUS:return focus(who,p)
    if op=="work_list":
        with feed.lock:previous=feed.latest.get(who["agent"])
        if previous and time.time()*1000-previous["at"]<120000:return execute()
    if op in QUIET or (op in {"review_sync","events_list","chat_list"} and "after" in p):return execute()
    lookup=context_lookup(op,p)
    t=feed.last_target(who,p.get("review"),120000) if lookup else target(op,p)
    feed.publish(who,op,"working",t,passive=lookup)
    bulk=deque(maxlen=feed.items.maxlen) if op in BULK else None
    cookie=records.set(bulk)
    try:
        result=execute()
    except BaseException:
        feed.publish(who,op,"failed",t,passive=lookup)
        raise
    finally:records.reset(cookie)
    preview=op in BULK and p.get("dry_run",True)
    phase="pending" if op=="agent_propose" and result.get("state")=="pending" else "preview" if preview or staged or op=="agent_preview" and result.get("state")=="preview" else (
        "viewed" if op in {"agent_preview","agent_receipt"} or op in {"agent_apply","agent_undo"} and result.get("replayed")
        else "saved" if op in store.WRITES else "viewed")
    if bulk:
        for item in bulk:feed.publish(who,op,phase,item)
    else:
        if op=="comment_renumber" and t.get("comment"):p=dict(p,id=t["comment"])
        feed.publish(who,op,phase,t if lookup else target(op,p,result),passive=lookup)
    return result

