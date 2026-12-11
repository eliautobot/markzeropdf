"""Carry unresolved review items to a later submittal with traceable provenance."""
import hashlib
import json
import store

def carry(db,p,actor,client):
    target=p["review"];previous=store.key(p["from_review"])
    if target==previous:raise store.Problem("Choose two different reviews.")
    ids={r["id"]:r["project"] for r in db.execute("SELECT id,project FROM reviews WHERE id IN (?,?)",(previous,target))}
    # A PDF opened on its own belongs to no project, so there is no earlier or later review of it to carry between.
    if len(ids)!=2 or ids[previous] is None or ids[previous]!=ids[target]:raise store.Problem("Choose two reviews in the same project.")
    selected=p.get("ids")
    if selected is not None and (not isinstance(selected,list) or any(not isinstance(i,str) for i in selected)):raise store.Problem("Choose comment IDs.")
    filter_ids={store.comment_id(db,previous,id) for id in selected} if selected is not None else None
    origins=db.execute("""WITH origins(id) AS (SELECT json_extract(body,'$.meta.carried_from.id') FROM comments
                          WHERE review=? AND json_extract(body,'$.meta.carried_from.review')=?
                          UNION SELECT json_extract(changes,'$.before.meta.carried_from.id') FROM events
                          WHERE review=? AND action='comment.delete' AND json_extract(changes,'$.before.meta.carried_from.review')=?)
                          SELECT COALESCE(n.current_id,origins.id) FROM origins LEFT JOIN comment_numbers n
                          ON n.review=? AND n.number=origins.id""",(target,previous,target,previous,previous))
    carried={row[0] for row in origins}
    sources={}
    for r in db.execute("SELECT review,body FROM sources WHERE review IN (?,?)",(target,previous)):
        s=json.loads(r["body"]);sources[(r["review"],s["id"] if r["review"]==previous else s["sha256"])]=s
    rows=[];items=[]
    for r in db.execute("SELECT id,body,version FROM comments WHERE review=? ORDER BY rowid",(previous,)):
        id=r["id"];old=json.loads(r["body"])
        if id in carried or old["status"] in ("closed","disagreed") or filter_ids is not None and id not in filter_ids:continue
        key="CF-"+hashlib.sha256(store.pack([previous,id]).encode()).hexdigest()[:14]
        if store.number_info(db,target,key):continue
        src=sources.get((previous,old["doc"]));match=sources.get((target,src["sha256"])) if src else None
        origin=dict(review=previous,id=id,version=r["version"],doc=old["doc"],page=old["page"],x=old["x"],y=old["y"])
        meta={"carried_from":origin,"origin":old["meta"].get("origin","prior_review")}
        row=dict(id=key,text=old["text"],title=old["title"],owner=old["owner"],ai=old["ai"],reviewer=old["reviewer"],
                 scope=old["scope"],location=old["location"],meta=meta)
        if match:row.update(doc=match["id"],page=old["page"],x=old["x"],y=old["y"])
        rows.append(row);items.append(dict(id=key,original=id,version=r["version"],text=old["text"],doc=row.get("doc"),page=row.get("page")))
    stamp=hashlib.sha256(store.pack(items).encode()).hexdigest()
    if p.get("expected") and p["expected"]!=stamp:raise store.Problem("The source review changed. Preview the carry-forward again.",409)
    dry=p.get("dry_run",True)
    if type(dry)!=bool:raise store.Problem("dry_run must be a boolean")
    if not dry:
        for row in rows:store.insert(db,target,row,actor,client,"comment.import")
    return {"items":items,"stamp":stamp,"dry_run":dry}

