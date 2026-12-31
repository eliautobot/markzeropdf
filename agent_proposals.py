"""Map a transactional plan to selectable, replayable groups of changes.

A read or a no-op is never a selectable write. When a step creates related
events (e.g. a linked deletion), its effects are inseparable. A batch can be
split only when stable IDs give a unique mapping to its effects. On approval
the server still replays and compares every selected effect atomically.
"""
import json
import store
from store import Problem

def partition(item,events,offset):
    op,args=item["op"],item["args"]
    if not events:return []
    indices=list(range(offset,offset+len(events)))
    field={"comments_import":"comments","markup_batch":"actions","review_assign":"items"}.get(op)
    if field:
        rows=args.get(field,[])
        def identify(row):
            if not isinstance(row,dict):return None
            if field=="actions":
                if len(row)!=1:return None
                row=next(iter(row.values()))
            return row.get("id") if isinstance(row,dict) else None
        keys=list(map(identify,rows))
        emitted=[e["id"] for e in events]
        if (all(isinstance(k,str) for k in keys) and len(set(keys))==len(keys) and
                len(set(emitted))==len(emitted) and all(k in keys for k in emitted)):
            return [dict(indexes=[i],field=field,row=keys.index(k)) for i,k in zip(indices,emitted)]
    return [dict(indexes=indices)]

def groups(plan,summary):
    if not summary:return []
    atomic=[list(range(len(summary)))]
    if not plan or any("parts" not in item or item["op"] in ("project_delete","review_delete") for item in plan):return atomic
    parts=[part["indexes"] for step in plan for part in step["parts"]]
    return parts if [n for p in parts for n in p]==atomic[0] else atomic

def selection(body,chosen):
    plan=body["plan"];summary=body["summary"]
    if chosen is None:return plan,summary
    if not isinstance(chosen,list) or not chosen or any(type(i)!=int or not 0<=i<len(summary) for i in chosen):
        raise Problem("Choose at least one valid change to apply.")
    selected=set(chosen)
    if len(selected)!=len(chosen):raise Problem("Choose each change only once.")
    if len(selected)==len(summary):return plan,summary
    for part in groups(plan,summary):
        if selected.intersection(part) and not selected.issuperset(part):
            raise Problem("These changes depend on one another. Select the full group.",409)
    result=[]
    for step in plan:
        included=[p for p in step["parts"] if selected.issuperset(p["indexes"])]
        if not included:continue
        field=included[0].get("field")
        if field:
            args=step["args"]
            result.append(dict(op=step["op"],guards=step.get("guards",[]),args={**args,field:[args[field][i] for i in sorted(p["row"] for p in included)]}))
        else:result.append(step)
    if not result:raise Problem("Select a change to apply.")
    return result,[effect for i,effect in enumerate(summary) if i in selected]

def page_for(event):
    fields=event["fields"]
    doc=fields.get("doc")
    if not doc and event["action"]=="source.add":doc=event["id"]
    page=fields.get("page")
    if not page and event["action"] in ("source.pages","source.add"):page=1
    if not page or not doc or not event["review"]:return None
    return dict(review=event["review"],id=doc,page=page)

def change_values(event,changes):
    """Only the owner sees these deltas, never the agent or a shared receipt.
    Read the actual normalized preview events (not free-form model arguments).
    Two edits to one entity must show the intermediate value in the second row.
    Path arrays are intentionally represented by the visual preview."""
    if event["action"]=="markup.update":
        before,after=changes["before"],changes["after"]
        keys=[k for k in after if k not in {"paths","points","quads","tips"}]
        return ({k:before.get(k) for k in keys},{k:after.get(k) for k in keys})
    if event["action"]=="comment.update":
        return ({k:changes[k].get("before") for k in event["fields"]},dict(event["fields"]))
    return None

def snapshots(db,summary,diffs=None):
    """Add field-level before values and coordinates without copying private
    history to the model. This metadata goes to the owner UI only."""
    result=[]
    for i,e in enumerate(summary):
        prior={};point=None;f=e["fields"]
        if e["action"]=="comment.update":
            try:
                old=store.fetch(db,e["review"],e["id"])
                prior={k:old.get(k,"") for k in f}
                point={k:old.get(k) for k in ("doc","page","x","y")}
            except Problem:pass
        elif e["action"]=="markup.update":
            row=db.execute("SELECT body FROM markups WHERE review=? AND id=?",(e["review"],e["id"])).fetchone()
            if row:
                import markups
                old=json.loads(row[0])
                prior={k:old.get(k) for k in f.get("changed",[]) if k not in ("paths","points","quads","tips")}
                point=markups._summary(old)
        place=page_for({**e,"fields":{**(point or {}),**f}})
        coords={k:f.get(k,(point or {}).get(k)) for k in ("x","y")}
        current=dict(previous=prior,location=place,point=coords,before_point=point)
        if diffs and diffs[i]:
            current["previous"],current["proposed"]=diffs[i]
        result.append(current)
    return result

def check_sources(db,plan):
    for step in plan:
        for doc in step.get("guards",[]):
            store.check_revision(db,doc["review"],doc["id"],doc["revision"])

def protect(op,args):
    """Pin direct drawing edits to the document in view when they were staged,
    even if their own mark ID and version survive a replacement or reorder."""
    review=args.get("review")
    if not review:return []
    docs=set()
    with store.connection() as db:
        def add(action,item):
            if not isinstance(item,dict):return
            doc=item.get("doc")
            if action in ("update","delete"):
                row=db.execute("SELECT doc FROM markups WHERE review=? AND id=?",(review,item.get("id"))).fetchone()
                doc=row[0] if row else None
            if isinstance(doc,str) and doc:docs.add(doc)
        if op=="markup_create":add("create",args.get("markup"))
        if op in ("markup_update","markup_delete"):add(op[7:],args)
        if op in ("toolset_apply","scale_set","markup_order"):add("doc",args)
        if op=="comment_create":add("create",args.get("comment"))
        if op=="comments_import":
            for c in args.get("comments",[]):add("create",c)
        if op=="markup_batch":
            for action in args.get("actions",[]):
                if isinstance(action,dict) and len(action)==1:add(*next(iter(action.items())))
        guards=[]
        for doc in docs:
            try:revision=store.document_revision(db,review,doc)
            except Problem:continue # a document introduced earlier in this same plan
            guards.append(dict(review=review,id=doc,revision=revision))
        return guards

def preview(db,body,index,session,pending,transact,chosen=None):
    # Preview exactly what Confirm will apply. Never show a removed operation
    # in the after-image of an independently approved drawing.
    plan,summary=selection(body,chosen) if pending else ([],None)
    if pending and chosen is not None and index not in chosen:
        raise Problem("Select this change before previewing it.",409)
    event=body["summary"][index];fields=event["fields"]
    locations=body.get("comparisons")
    state=locations[index] if locations else {"location":page_for(event),"point":fields}
    target=state.get("location")
    if not target:raise Problem("This action has no document location.")
    actor=body["actor"]
    read={"op":"source_read","args":target}
    before=after=None
    if pending:
        check_sources(db,plan)
        try:
            prior=state.get("before_point") or {}
            at={**target,**({"id":prior["doc"],"page":prior["page"]} if prior.get("doc") and prior.get("page") else {})}
            before=transact([],actor,session,read=dict(read,args=at),db=db)[0]
        except Problem as exc:
            if exc.status not in (400,404):raise
    try:
        after=transact(plan,actor,session,read=read,db=db,expected=summary)[0]
    except Problem as exc:
        if not before or exc.status not in (400,404):raise
    if not (after or before):raise Problem("No page image is available.")
    pt=state["point"];prior=state.get("before_point") or pt
    import live_activity
    caption=(f"{fields['old_id']} → {fields['new_id']}" if event["action"]=="comment.renumber" else
             live_activity.markup_label(fields) if event["action"].startswith("markup.") else fields.get("text") or event["action"])
    return dict(image=(after or before).get("image"),before=(before or {}).get("image"),after=(after or {}).get("image"),
                before_x=prior.get("x"),before_y=prior.get("y"),x=pt.get("x"),y=pt.get("y"),
                page=target["page"],source=target["id"],review=target["review"],name=(after or before).get("name"),
                selected=len(summary) if summary is not None else None,
                revision=(after or before).get("revision"),text=caption)
