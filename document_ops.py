"""Document operations shared by the reader, CLI, API, assistant and MCP.
All writes operate on immutable input bytes and stay inside the current DB
transaction. Local downloads are kept separate from editing the workspace.
"""
import base64
import hashlib
import io
import json
import re
import store
import pdf_toolkit
import revision_compare
import review_workflows
import agent_actions
SCHEMA=review_workflows.SCHEMA+agent_actions.SCHEMA
from store import Problem

OPS={
 "pdf_bookmarks":("List the embedded PDF outline and drawing revision. Page numbers are one-based.",["review","id"],[]),
 "pdf_bookmark":("Add or remove a bookmark in the PDF. Pass expected from pdf_bookmarks. For add pass title and page; for remove pass editable zero-based position. Undo via pages_undo.",["review","id","action","expected"],["title","page","position"]),
 "review_items":("List review comments, measurements, editable and preserved PDF annotations, with location, authors and evidence for direct navigation.",["review"],["doc","page","query"]),
}
WRITES={"pdf_bookmark"}
FIELDS={"title":"string",**pdf_toolkit.FIELDS}
OPS.update(pdf_toolkit.OPS)
OPS.update(revision_compare.OPS)
FIELDS.update(revision_compare.FIELDS)
WRITES.update(pdf_toolkit.WRITES)
WRITES.update(review_workflows.WRITES)
OPS.update(review_workflows.OPS)
FIELDS.update(review_workflows.FIELDS)
OPS.update(agent_actions.OPS)
FIELDS.update(agent_actions.FIELDS)
WRITES.update({"agent_preview","agent_apply","agent_undo","agent_propose"})

def schema(name,props):
    if name in agent_actions.OPS:agent_actions.schema(name,props)
    if name in review_workflows.OPS:review_workflows.schema(name,props)
    if name in revision_compare.OPS:revision_compare.schema(name,props)
    if name in pdf_toolkit.OPS:pdf_toolkit.schema(name,props)
    if name=="pdf_bookmark":props["action"]["enum"]=["add","remove"]

def fitz():
    import markups
    return markups._fitz()

def review_items(db,p):
    import markups,native_pdf,native_reader
    review=p["review"]
    doc=store.key(p["doc"]) if p.get("doc") else None
    page=p.get("page")
    if page is not None and (type(page)!=int or page<1):raise Problem("page must be a positive number")
    match=store.string(p.get("query",""),"query",False,400).casefold()
    rows=[]
    def add(row):
        if doc and doc!=row.get("doc") or page and page!=row.get("page"):return
        rows.append(row)
    for r in db.execute("SELECT id,version,body FROM comments WHERE review=? ORDER BY rowid",(review,)):
        c=json.loads(r["body"]);meta=c.get("meta",{})
        origin=meta.get("origin");evidence=meta if c.get("page") and (origin or meta.get("revision")) else None
        add(dict(kind="comment",id=r["id"],version=r["version"],title=c["text"],author=c.get("reviewer") or c.get("owner"),
                 owner=c.get("owner"),due=c.get("due",""),subtitle=store.STATES.get(c["status"],c["status"]),status=c["status"],doc=c["doc"],
                 ai=bool(c["ai"] or origin=="ai_finding"),evidence=evidence,x=c["x"],y=c["y"],page=c["page"],notes=c.get("notes")))
    cache={}
    for r in db.execute("SELECT id,version,body FROM markups WHERE review=? ORDER BY doc,page,rowid",(review,)):
        item=json.loads(r["body"])
        if doc and item["doc"]!=doc or page and item["page"]!=page:continue
        m=markups.present(db,review,r["id"],r["version"],item,compact=True,cache=cache)
        label=m["type"].capitalize()
        measure=m.get("measure")
        title=m.get("pdf_note") or m.get("text") or label
        if measure:title+=" · "+str(measure.get("text") or measure.get("display") or f'{measure["value"]} {measure["unit"]}')
        add(dict(kind="measure" if measure else "item",id=r["id"],version=r["version"],doc=m["doc"],page=m["page"],box=m["box"],
                 author=m.get("author"),color=m.get("color"),type=m["type"],title=title,subtitle=label))
    drawings={(row["doc"],row["page"],row["id"]):row for row in rows if row["kind"]!="comment"}
    for r in db.execute("SELECT id,body FROM sources WHERE review=?",(review,)):
        if doc and r["id"]!=doc:continue
        src=json.loads(r["body"])
        if not src["pages"]:continue
        # Inspect only source annotations which weren't promoted. Never add
        # deleted promoted items back into the register as read-only items.
        engine=fitz()
        with store.PDF_LOCK:
            numbers=native_pdf.retained_pages(src,[page] if page else range(1,len(src["pages"])+1))
        if not numbers:continue
        with store.PDF_LOCK,engine.open(store.blob_path(src["sha256"]),filetype="pdf") as pdf:
            counts=[None]*len(pdf)
            policy=native_reader.AnnotationPolicy(pdf)
            for n in numbers:
                if n>len(pdf):continue
                sheet=pdf[n-1]
                done={x[0]:x[2] for x in src["pages"][n-1].get("native",[])}
                candidates,children,counts[n-1]=native_pdf.annotated_page(sheet,policy)
                for index,(ref,kind) in enumerate(candidates):
                    if index in done and counts[n-1]>=0:continue
                    layer,reason,visible=policy.state(ref)
                    if not visible:continue
                    if index in done:
                        row=drawings.get((r["id"],n,done[index]))
                        if row is None:continue
                    else:
                        try:info=sheet.load_annot(ref).info
                        except (RuntimeError,ValueError,AttributeError):info={}
                        row=dict(kind="retained",id="PDF-"+str(ref),doc=r["id"],page=n,title=info.get("content") or kind,
                                 author=info.get("title"),subtitle="Preserved · "+kind,
                                 reason=reason or "This PDF drawing format is not editable yet")
                        add(row)
                    if layer:row["layer"]=layer
                    if ref in children:
                        replies=native_pdf.thread(pdf,ref,children)
                        if replies:row["replies"]=replies
            if not page and len(numbers)==len(pdf):native_pdf.record_counts(src["sha256"],counts)
    if match:rows=[r for r in rows if any(match in str(v).casefold() for v in r.values())]
    rows.sort(key=lambda r:(r.get("doc") or "",r.get("page") or 0))
    return dict(items=rows,count=len(rows))


def revise(db,p,source,actor,client,action,text,change):
    """Apply a non-structural modification and use the standard Undo/Redo log."""
    import pages
    review,doc=p["review"],source["id"]
    store.check_revision(db,review,doc,p.get("expected"))
    before={k:source[k] for k in ("sha256","size","pages")}
    mapping={i:i for i in range(1,len(source["pages"])+1)}
    def mutate(pdf,engine):
        import native_pdf
        if native_pdf.signed(pdf):raise Problem("This PDF may contain a digital signature. Work on an unsigned copy instead.",409)
        if not pdf.permissions & engine.PDF_PERM_MODIFY and action not in ("form_fill",):raise Problem("This PDF does not permit editing.",403)
        change(pdf,engine)
    new=pages._rebuild(pages._bytes(source["sha256"]),mutate,compress=action=="compress")
    # Some results (for example, which scans had new text) are known only
    # after the edit. Resolve once for the event, history and all clients.
    if callable(text):text=text()
    if action=="compress" and len(new)>=source["size"]:
        return pages._result(db,review,source,changed=False,text="Already optimized. The original is smaller.",map=sorted(mapping.items()))
    after=pages._keep(new)
    if len(after["pages"])!=len(mapping):raise Problem("The document unexpectedly changed page count.",409)
    taken,_,body=pages._apply(db,review,source,after,mapping,None,actor,client,dict(action=action,text=text))
    entry=dict(action=action,text=text,before=before,after=after,map=sorted(mapping.items()),taken=taken)
    seq=pages._record(db,review,doc,entry)
    return pages._result(db,review,body,changed=True,edit=seq,text=text,map=entry["map"])


def bookmarks(db,p,source):
    with store.PDF_LOCK,fitz().open(store.blob_path(source["sha256"]),filetype="pdf") as pdf:
        toc=pdf.get_toc()
    result=[]
    for i,(level,title,page) in enumerate(toc):
        leaf=i==len(toc)-1 or toc[i+1][0]<=level
        result.append(dict(level=level,title=title,page=page if page>0 else None,editable=leaf and page>0,position=i))
    return dict(items=result,revision=store.document_revision(db,p["review"],source["id"]))

def bookmark(db,p,source,actor,client):
    action=p.get("action")
    if action not in ("add","remove"):raise Problem("Choose add or remove.")
    def apply(pdf,engine):
        toc=pdf.get_toc(simple=False)
        if action=="add":
            title=store.string(p.get("title"),"title",True,250)
            page=p.get("page")
            if type(page)!=int or not 1<=page<=len(pdf):raise Problem("Choose a valid page.")
            toc.append([1,title,page])
        else:
            idx=p.get("position")
            if type(idx)!=int or not 0<=idx<len(toc):raise Problem("Choose an existing bookmark.")
            if toc[idx][2]<1 or idx+1<len(toc) and toc[idx+1][0]>toc[idx][0]:raise Problem("Nested outlines and external links are protected.")
            toc.pop(idx)
        pdf.set_toc(toc,collapse=0)
    return revise(db,p,source,actor,client,"bookmark","Added bookmark" if action=="add" else "Removed bookmark",apply)

def operation(db,op,p,actor,client):
    import pages
    if op in agent_actions.OPS:return agent_actions.operation(db,op,p,actor,client)
    if op in review_workflows.OPS:return review_workflows.operation(db,op,p,actor,client)
    if op in revision_compare.OPS:return revision_compare.operation(db,op,p,actor,client)
    if op in pdf_toolkit.OPS:return pdf_toolkit.operation(db,op,p,actor,client)
    if op=="review_items":return review_items(db,p)
    src=pages.pdf_source(db,p["review"],store.key(p.get("id")))
    if op=="pdf_bookmarks":return bookmarks(db,p,src)
    if op=="pdf_bookmark":return bookmark(db,p,src,actor,client)
    raise Problem("Unknown document operation.",404)
