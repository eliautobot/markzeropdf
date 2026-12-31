"""Produce local downloads from one read snapshot, never a live outbound send.
The client workbook uses an allow-list, not a filtered copy of the database.
"""
import hashlib
import html
import io
import json
import re
import urllib.parse
import zipfile
import store
import review_workflows as workflow
from store import Problem

XLSX="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def safe_name(name):
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',name).strip(" .")
    return name[:125].rstrip(" .") or "Review"

def takeoff(db,p):
    import markups,markup_measure
    review=p["review"]
    doc=store.key(p["doc"]) if "doc" in p else None
    if doc:store.source(db,review,doc)
    data=markups.measurements(db,review,dict(doc=doc) if doc else {})
    cache={}
    for m in data["rows"]:
        scale=markups.scale_of(db,review,m["doc"],m["page"],cache)
        m["scale"]=("Drawing · "+m["drawing_scale"] if m.get("drawing_scale") else
                    (scale or {}).get("label") or ("Not needed" if m["scaled"] else "Check scale"))
    data["totals"]=markup_measure.totals([r for r in data["rows"] if r["scaled"]])
    data["unscaled"]=sum(not i["scaled"] for i in data["rows"])
    token=workflow.status(db,review,1)["token"]
    data.update(expected=token,download="/takeoff/"+urllib.parse.quote(review,safe="")+("/"+urllib.parse.quote(doc,safe="") if doc else "")+"?expected="+token)
    return data

def workbook(tables):
    try:
        import openpyxl
        from openpyxl.styles import Font,PatternFill,Alignment
        from openpyxl.utils import get_column_letter
    except ImportError:raise Problem("Excel export is not available in this installation.",422)
    book=openpyxl.Workbook()
    book.remove(book.active)
    for name,columns,rows in tables:
        sheet=book.create_sheet(name)
        sheet.sheet_view.showGridLines=False
        sheet.sheet_properties.pageSetUpPr.fitToPage=True
        sheet.page_setup.orientation="landscape";sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
        sheet.sheet_properties.tabColor="047864"
        sheet.freeze_panes="B2"
        labels,widths=zip(*columns)
        for n,width in enumerate(widths,1):sheet.column_dimensions[get_column_letter(n)].width=width
        for rownum,record in enumerate([labels,*rows],1):
            bg="16314B" if rownum==1 else "F0F6F9" if rownum%2==0 else "FFFFFF"
            height=25
            for col,value in enumerate(record,1):
                if isinstance(value,str):
                    value=re.sub("[\x00-\x08\x0b-\x0c\x0e-\x1f\ufffe\uffff]","",value)
                    if len(value)>32767:raise Problem("One client register entry exceeds Excel’s text limit. Shorten it before export.",422)
                    height=max(height,min(230,16*sum(1+len(line)//max(4,widths[col-1]-4) for line in value.splitlines())+9))
                cell=sheet.cell(rownum,col,value)
                if isinstance(value,str):cell.data_type="s"
                cell.font=Font(name="Calibri",size=11,bold=rownum==1,color="FFFFFF" if rownum==1 else "A13F1B" if value=="Check scale" else "17324B")
                cell.fill=PatternFill("solid",fgColor=bg)
                cell.alignment=Alignment(vertical="center",wrap_text=True,indent=1)
                if type(value)==float:cell.number_format='#,##0.00####'
            sheet.row_dimensions[rownum].height=height
        sheet.auto_filter.ref=sheet.dimensions
        sheet.print_title_rows="1:1"
    out=io.BytesIO();book.save(out);return out.getvalue()

def quantities(rows,names):
    import markup_measure
    total=markup_measure.totals([m for m in rows if m["scaled"]])
    return workbook([
        ("Calibrated totals",[("Category",22),("Label",38),("Measurements",20),("Total",20),("Unit",14),("Display",24)],
         ((r["kind"].title(),r["label"],r["count"],r["value"],r["unit"] or "each",r["text"]) for r in total)),
        ("Measurements",[("PDF",36),("Page",12),("ID",20),("Type",18),("Label",35),("Value",20),("Unit",12),("Display",24),("Scale",32),("Included in totals",25)],
         ((names[r["doc"]],r["page"],r["id"],r["type"],r["label"],r["value"],r["unit"] or "each",r["text"],r["scale"],
           "Yes" if r["scaled"] and r["type"] in markup_measure.GROUPS and r["value"] is not None else "No") for r in rows))])

def public_register(db,review,names,include_unplaced):
    import document_ops
    refs=store.review_pin_references(db,review)
    comments=[]
    for r in db.execute("SELECT id,body FROM comments WHERE review=? ORDER BY rowid",(review,)):
        c=json.loads(r["body"])
        if not (c["doc"] in names or not c["doc"] and include_unplaced):continue
        comments.append([r["id"],names.get(c["doc"],""),c["page"],store.STATES[c["status"]],c["text"],c["response"],c["owner"],c.get("due",""),c["reviewer"],refs[r["id"]]])
    marks=[]
    for doc in names:
        for item in document_ops.review_items(db,dict(review=review,doc=doc))["items"]:
            if item["kind"]=="comment":continue
            marks.append([item["id"],names[doc],item.get("page"),item["subtitle"],item["title"],item.get("author")])
    return workbook([
        ("Comments",[("ID",16),("PDF",36),("Page",12),("Status",24),("Comment",60),("Response",58),("Assigned to",24),("Due",17),("Reviewer",25),("Pin reference",18)],comments),
        ("PDF annotations",[("ID",20),("PDF",36),("Page",12),("Type",24),("Description",58),("Author",25)],marks)])

OPTIONS={"pins":False,"flatten":False,"include_register":True,"include_quantities":True,"include_unplaced":False,"final":False}

def manifest(db,p):
    review=p["review"]
    info=workflow.status(db,review,1)
    docs=info["documents"]
    ids=p.get("ids",[r["id"] for r in docs])
    if not isinstance(ids,list) or not ids or not all(isinstance(v,str) for v in ids) or len(ids)!=len(set(ids)):
        raise Problem("Choose one or more distinct PDFs.")
    if set(ids)-{doc["id"] for doc in docs}:raise Problem("A chosen PDF was not found in this review.",404)
    docs=[r for r in docs if r["id"] in ids]
    options={k:workflow.flag(p,k,v) for k,v in OPTIONS.items()}
    if options["final"] and info["state"]!="approved":
        raise Problem("Submit and approve this revision before issuing a final package.",409)
    warnings=[]
    if info["state"]!="approved":warnings.append("Not approved for final issue. This package is labeled Draft.")
    if info["counts"]["open"]:warnings.append(str(info["counts"]["open"])+" unresolved comments in the review.")
    quantities=takeoff(db,dict(review=review))["rows"] if options["include_quantities"] else []
    quantities=[q for q in quantities if q["doc"] in ids]
    unscaled=sum(not m["scaled"] for m in quantities)
    if unscaled:warnings.append(str(unscaled)+" measurements excluded from totals until calibrated.")
    comments=pins=unplaced=0
    for r in db.execute("SELECT body FROM comments WHERE review=?",(review,)):
        c=json.loads(r[0])
        if c["doc"] in ids:
            comments+=1
            if c["page"] and c["x"] is not None:pins+=1
        elif not c["doc"]:unplaced+=1
    if options["include_unplaced"]:comments+=unplaced
    files=["00 - Review summary.pdf"]
    for i,doc in enumerate(docs,1):
        doc["file"]=str(i).zfill(2)+" - "+safe_name(re.sub(r"(?i)\.pdf$","",doc["name"]))+".pdf"
        files.append(doc["file"])
    if options["include_register"]:files.append("Review register.xlsx")
    if quantities:files.append("Quantity takeoff.xlsx")
    files.append("Manifest.json")
    query=[("expected",info["token"])]+[("id",k) for k in ids]+[(k,"1" if v else "0") for k,v in options.items()]
    link="/delivery/"+urllib.parse.quote(review,safe="")+"?"+urllib.parse.urlencode(query)
    return dict(name=info["name"],label="Final" if options["final"] else "Draft",options=options,documents=docs,
                files=files,warnings=warnings,status=info["state"],revision=info["revision"],token=info["token"],
                comments=comments if options["include_register"] else 0,unplaced=unplaced,pins=pins if options["pins"] else 0,
                measurements=len(quantities),unscaled=unscaled,download=link)

def cover(info,decision,generated):
    import markups
    engine=markups._fitz()
    def esc(t):return html.escape(str(t))
    with store.PDF_LOCK,engine.open() as pdf:
        docs=info["documents"]
        for start in range(0,len(docs),12):
            page=pdf.new_page(width=595,height=842)
            page.draw_rect((0,0,595,10),fill=(.04,.54,.49),color=None)
            page.insert_text((42,55),"MARKZERO  /  REVIEW DELIVERY",fontsize=10,fontname="hebo",color=(.02,.44,.41))
            page.insert_text((497,55),info["label"].upper(),fontsize=12,fontname="hebo")
            page.insert_htmlbox((41,83,552,160),'<div style="font-family:sans-serif;font-size:24px;color:#102d42">'+esc(info["name"])+'</div>')
            lines=[f'{len(docs)} PDFs &nbsp; / &nbsp; {sum(v["pages"] for v in docs)} pages &nbsp; / &nbsp; {info["comments"]} register comments &nbsp; / &nbsp; {info["measurements"]} measurements']
            if decision:lines.append("Local approval for this revision: "+esc(decision["reviewer"])+" on "+esc(decision["at"][:10])+". Not a digital signature.")
            lines+=list(map(esc,info["warnings"]))
            page.insert_htmlbox((41,166,554,278),'<div style="font:11px sans-serif;color:#36566a;line-height:1.5">'+"<br>".join(lines)+"</div>")
            for n,doc in enumerate(docs[start:start+12]):
                y=284+37*n
                if n%2==0:page.draw_rect((36,y,558,y+36),fill=(.94,.97,.98),color=None)
                page.insert_htmlbox((43,y+6,485,y+34),'<div style="font:11px sans-serif;color:#17324b">'+esc(doc["file"])+'</div>')
                page.insert_text((501,y+21),str(doc["pages"])+" pp",fontsize=10,color=(.1,.24,.3))
            page.insert_text((42,768),"Revision  "+info["revision"][:18]+"    /    Prepared "+generated[:16].replace("T"," ")+" UTC",fontsize=9,color=(.23,.34,.42))
            page.insert_text((42,787),"Current annotations: "+("flattened" if info["options"]["flatten"] else "editable where supported")+"    /    Comment pins: "+str(info["pins"]),fontsize=9)
        return pdf.tobytes(garbage=4,deflate=True)

def download(db,parts,q):
    import markups
    review=store.key(parts[1]);store.require_review(db,review)
    status=workflow.status(db,review,1)
    if q.get("expected")!=[status["token"]]:raise Problem("The review changed. Refresh this preview before downloading.",409)
    if parts[0]=="takeoff":
        data=takeoff(db,dict(review=review,**({"doc":store.key(parts[2])} if len(parts)==3 else {})))
        names={d["id"]:d["name"] for d in status["documents"]}
        return "Quantity takeoff.xlsx",quantities(data["rows"],names),XLSX
    p=dict(review=review,ids=q.get("id",[]))
    for k in OPTIONS:
        v=q.get(k)
        if v not in (["1"],["0"]):raise Problem("Choose valid delivery options.")
        p[k]=v==["1"]
    info=manifest(db,p)
    approved=status["history"][0] if status["state"]=="approved" else None
    generated=store.now()
    public=dict(review=info["name"],issue=info["label"],revision=info["revision"],prepared=generated,
                options=info["options"],warnings=info["warnings"],files=[])
    if approved:public["approval"]={k:approved[k] for k in ("reviewer","at","revision","open")}
    out=io.BytesIO()
    names={d["id"]:d["file"] for d in info["documents"]}
    with zipfile.ZipFile(out,"w") as archive:
        def add(name,content):
            public["files"].append(dict(file=name,bytes=len(content),sha256=hashlib.sha256(content).hexdigest()))
            archive.writestr(name,content)
        add(info["files"][0],cover(info,approved,generated))
        for doc,name in names.items():
            _,raw,_=markups.export_pdf(review,doc,flatten=p["flatten"],pins=p["pins"],mode="current")
            add(name,raw)
        if p["include_register"]:add("Review register.xlsx",public_register(db,review,names,p["include_unplaced"]))
        if info["measurements"]:
            rows=[m for m in takeoff(db,dict(review=review))["rows"] if m["doc"] in names]
            add("Quantity takeoff.xlsx",quantities(rows,names))
        archive.writestr("Manifest.json",json.dumps(public,ensure_ascii=False,indent=2).encode())
    return safe_name(info["name"])+" - "+info["label"]+".zip",out.getvalue(),"application/zip"
