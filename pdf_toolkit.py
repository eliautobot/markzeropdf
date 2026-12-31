"""Offline PDF tools. Destructive changes never target the original file."""
import base64
import hashlib
import math
import re
import store
from store import Problem

OPS={
 "pdf_rotate":("Rotate the selected pages clockwise by 90, 180 or 270 degrees, with drawings, pins, widgets and scales. Reversible via pages_undo.",["review","id","expected","degrees"],["pages"]),
 "pdf_form_fields":("Inspect standard AcroForm fields on one or all pages. Returns revision, name, type, page, field reference, choices and editable state. Password values are omitted.",["review","id"],["page"]),
 "pdf_form_fill":("Update standard form fields in one transaction. Each value supplies a widget page and ref from pdf_form_fields. Use true/false for checkboxes and radios. Digital signatures are never synthesized.",["review","id","expected","values"],[]),
 "pdf_ocr":("Recognize English text locally on selected image-only pages. Adds searchable invisible text, preserves artwork and skips pages with text. Returns page edit for Undo.",["review","id","expected"],["pages"]),
 "pdf_compress":("Lossless PDF stream compression, removing unused objects. Never increases the workspace PDF. Preserves editable annotations; undo with pages_undo.",["review","id","expected"],[]),
 "redaction_preview":("Preview opaque masks over a current marked page. Areas are page and rect [left,top,right,bottom] fractions. This preview is not redacted output.",["review","id","page","areas","expected"],[]),
 "pdf_redact":("Create a separate sanitized image-only PDF in the workspace. Original remains sensitive. All pages lose text, links, forms, annotations and hidden data. Set confirm=true only after reviewing areas. Never overwrite original.",["review","id","areas","expected","confirm"],["new_id","name","dpi"]),
}
FIELDS=dict(degrees="integer",values="array",confirm="boolean",dpi="integer")
WRITES={"pdf_rotate","pdf_form_fill","pdf_ocr","pdf_compress","pdf_redact"}

def schema(name,props):
    if name=="pdf_rotate":props["degrees"]["enum"]=[90,180,270]
    if "pages" in props:props["pages"].update(items={"type":"integer","minimum":1},minItems=1,uniqueItems=True)
    if "values" in props:props["values"].update(minItems=1,maxItems=500,items=dict(type="object",required=["page","ref","value"],properties=dict(page={"type":"integer","minimum":1},ref={"type":"integer","minimum":1},value={"type":["string","boolean"]}),additionalProperties=False))
    if "areas" in props:props["areas"].update(type="array",minItems=1,maxItems=200,items=dict(type="object",required=["page","rect"],properties=dict(page={"type":"integer","minimum":1},rect=dict(type="array",minItems=4,maxItems=4,items=dict(type="number",minimum=0,maximum=1))),additionalProperties=False))
    if name=="pdf_redact":props["dpi"].update(minimum=100,maximum=300)

def chosen(p,src):
    import pages
    n=len(src["pages"])
    return pages._numbers(p["pages"],n,"pages") if "pages" in p else list(range(1,n+1))

def _field(widget,engine,page):
    kind={2:"checkbox",3:"combo",4:"list",5:"radio",6:"signature",7:"text"}.get(widget.field_type,"button")
    flags=widget.field_flags or 0
    private=kind=="text" and bool(flags&engine.PDF_TX_FIELD_IS_PASSWORD)
    fixed=bool(flags&engine.PDF_FIELD_IS_READ_ONLY) or private or kind in ("signature","button")
    value=widget.field_value
    if kind in ("checkbox","radio"):value=bool(value and value not in ("Off","No") and value==widget.on_state())
    if private or kind=="signature":value=None
    box=widget.rect*page.rotation_matrix
    rect=[max(0,min(1,v/d)) for v,d in zip(box,(page.rect.width,page.rect.height)*2)]
    return dict(ref=widget.xref,page=page.number+1,name=widget.field_name or "",label=widget.field_label or widget.field_name or kind,
                type=kind,value=value,editable=not fixed,required=bool(flags&engine.PDF_FIELD_IS_REQUIRED),rect=rect,
                choices=list(widget.choice_values or []),max_length=widget.text_maxlen or 0,private=private)

def fields(db,p,src):
    import pages
    engine=pages._fitz()
    with store.PDF_LOCK,engine.open(store.blob_path(src["sha256"]),filetype="pdf") as pdf:
        import native_pdf
        signed=native_pdf.signed(pdf)
        allowed=bool(pdf.permissions & (engine.PDF_PERM_FORM|engine.PDF_PERM_MODIFY))
        rows=[]
        for n in (pages._numbers([p["page"]],len(pdf),"page") if "page" in p else range(1,len(pdf)+1)):
            page=pdf[n-1]
            for widget in page.widgets():
                row=_field(widget,engine,page)
                if not allowed or signed:row["editable"]=False
                rows.append(row)
    return dict(revision=store.document_revision(db,p["review"],p["id"]),fields=rows,signed=signed,can_fill=allowed and not signed)

def fill_form(pdf,engine,p):
    values=p.get("values")
    if not pdf.permissions & (engine.PDF_PERM_FORM|engine.PDF_PERM_MODIFY):raise Problem("This PDF does not permit filling forms.",403)
    if not isinstance(values,list) or not 1<=len(values)<=500:raise Problem("Provide between 1 and 500 field updates.")
    seen=set()
    for v in values:
        if not isinstance(v,dict) or set(v)!={"ref","page","value"}:raise Problem("Each field needs its page, ref and value.")
        ref,n,value=v["ref"],v["page"],v["value"]
        if type(ref)!=int or type(n)!=int or not 1<=n<=len(pdf) or ref in seen:raise Problem("Check the form field references.")
        seen.add(ref)
        page=pdf[n-1]
        widget=next((w for w in page.widgets() if w.xref==ref),None)
        if widget is None:raise Problem("The form field has changed. Read the form again.",409)
        row=_field(widget,engine,page)
        if not row["editable"]:raise Problem(row["label"]+" is protected or requires a signature.",403)
        kind=row["type"]
        if kind in ("checkbox","radio"):
            if type(value)!=bool:raise Problem("Use true or false for a check or radio field.")
            if kind=="radio" and not value:raise Problem("Activate the intended radio choice rather than clearing it.")
            widget.field_value=widget.on_state() if value else "Off"
        else:
            if not isinstance(value,str) or len(value)>min(row["max_length"] or 50000,50000):raise Problem("Invalid value or field length for "+row["label"])
            if kind in ("list","combo") and value not in row["choices"]:raise Problem("Choose one of the listed values.")
            widget.field_value=value
        widget.update()

def recognize(pdf,engine,numbers):
    data=store.ASSETS/"vendor"/"tessdata"
    if not (data/"eng.traineddata").is_file():raise Problem("The English OCR language pack is missing from this build.",422)
    done=[]
    for n in numbers:
        page=pdf[n-1]
        if page.get_text().strip():continue
        # Convert a bounded raster to Tesseract's searchable PDF. Keep only
        # the invisible text objects; never replace original art with a JPEG.
        angle=page.rotation
        if angle:page.set_rotation(0)
        try:
            area=page.rect.width*page.rect.height
            dpi=min(240,int(72*math.sqrt(12000000/max(1,area))))
            if dpi<40:raise Problem(f"Page {n} is too large for safe on-device recognition.",422)
            pix=page.get_pixmap(dpi=dpi,colorspace=engine.csRGB,alpha=False,annots=False)
            try:stream=pix.pdfocr_tobytes(language="eng",tessdata=str(data))
            except RuntimeError as exc:raise Problem(f"Local OCR is unavailable for page {n}: {exc}",422) from None
            with engine.open(stream=stream,filetype="pdf") as layer:
                sheet=layer[0]
                if not sheet.get_text().strip():continue
                for xref,*_ in sheet.get_images():sheet.delete_image(xref)
                page.show_pdf_page(page.rect,layer,0,keep_proportion=False,overlay=True)
                done.append(n)
        finally:
            if angle:page.set_rotation(angle)
    if not done:raise Problem("No new text recognized. Pages with existing text were left unchanged.",409)
    return done

def areas_of(p,src):
    import markups
    given=p.get("areas")
    if not isinstance(given,list) or not 1<=len(given)<=200:raise Problem("Choose between 1 and 200 areas to redact.")
    regions={}
    for item in given:
        if not isinstance(item,dict) or set(item)!={"page","rect"}:raise Problem("Each area needs page and rect.")
        n=item["page"]
        if type(n)!=int or not 1<=n<=len(src["pages"]):raise Problem("Choose a page of the PDF.")
        rect=markups._rect(item["rect"])
        if rect[2]<=rect[0] or rect[3]<=rect[1]:raise Problem("Redactions must cover visible paper.")
        regions.setdefault(n,[]).append(rect)
    return regions

def _masked(page,regions,engine,dpi):
    # Mask the sample buffer itself. A PDF rectangle obscuring a retained
    # image, an annotations-only approach, or retaining input objects is unsafe.
    scale=min(dpi/72,math.sqrt(16000000/(max(page.rect.width*page.rect.height,1))))
    if scale*72<36:raise Problem("Page too large for a legible sanitized copy.",422)
    pix=page.get_pixmap(matrix=engine.Matrix(scale,scale),alpha=False,colorspace=engine.csRGB,annots=True)
    for l,t,r,b in regions:
        rect=engine.IRect(max(0,math.floor(pix.width*l)-2),max(0,math.floor(pix.height*t)-2),
                          min(pix.width,math.ceil(pix.width*r)+2),min(pix.height,math.ceil(pix.height*b)+2))
        if not pix.set_rect(rect,(0,0,0)):raise Problem("A redaction area missed the page. Nothing written.",422)
    return pix

def sanitize(db,p,src,actor,client,preview):
    import pages,markups
    from pathlib import Path
    review=p["review"]
    store.check_revision(db,review,src["id"],p.get("expected"))
    regions=areas_of(p,src)
    selected=pages._numbers([p["page"]],len(src["pages"]),"page") if preview else None
    if not preview and not store.said(p,"confirm"):raise Problem("Review the exact areas and confirm the sanitized copy.",409)
    dpi=p.get("dpi",172)
    if type(dpi)!=int or not 100<=dpi<=300:raise Problem("Choose an output resolution of 100–300 DPI.")
    engine=pages._fitz()
    with store.share_transaction(db):
        _,raw,_=markups.export_pdf(review,src["id"],pages=selected)
    with store.PDF_LOCK,engine.open(stream=raw,filetype="pdf") as original,engine.open() as out:
        for page in original:
            n=selected[0] if preview else page.number+1
            pix=_masked(page,regions.get(n,()),engine,dpi)
            if preview:
                while max(pix.width,pix.height)>1640:pix.shrink(1)
                return dict(image="data:image/png;base64,"+base64.b64encode(pix.tobytes("png")).decode(),page=n,masked=len(regions.get(n,())))
            clean=out.new_page(width=page.rect.width,height=page.rect.height)
            clean.insert_image(clean.rect,stream=pix.tobytes("png"),keep_proportion=False)
        # No input objects, text, links, layers, comments, scripts, XML,
        # form values, previous revisions or attachments are copied over.
        result=out.tobytes(garbage=4,deflate=True,no_new_id=True)
    name=Path(store.string(p.get("name","Sanitized copy.pdf"),"name",True,240)).name
    if not name.lower().endswith(".pdf"):raise Problem("Choose a .pdf filename.")
    args=dict(name=name,content=base64.b64encode(result).decode())
    if p.get("new_id"):args["id"]=p["new_id"]
    made=store.open_pdf(db,args,actor,client)
    return dict(made,areas=len(p["areas"]),size=len(result),image_only=True)

def operation(db,op,p,actor,client):
    import document_ops,pages
    src=pages.pdf_source(db,p["review"],store.key(p.get("id")))
    if op=="pdf_form_fields":return fields(db,p,src)
    if op in ("redaction_preview","pdf_redact"):return sanitize(db,p,src,actor,client,op=="redaction_preview")
    selected=chosen(p,src)
    result={}
    if op=="pdf_rotate":
        turn=p["degrees"]
        if type(turn)!=int or turn not in (90,180,270):raise Problem("Use 90, 180 or 270 degrees.")
        def change(pdf,engine):
            for n in selected:
                page=pdf[n-1]
                page.set_rotation((page.rotation+turn)%360)
        label=f"Rotated {pages._plural(len(selected), 'page')} by {turn}°"
    elif op=="pdf_form_fill":
        def change(pdf,engine):fill_form(pdf,engine,p)
        label="Filled PDF form"
    elif op=="pdf_ocr":
        def change(pdf,engine):result.update(recognized=recognize(pdf,engine,selected))
        def label():
            count=len(result["recognized"])
            return f"Recognized text on {pages._plural(count, 'page')}"
    elif op=="pdf_compress":
        def change(pdf,engine):pass
        label="Compressed PDF streams"
    else:raise Problem("Unknown PDF tool.",404)
    operation=op.removeprefix("pdf_")
    edit=document_ops.revise(db,p,src,actor,client,operation,label,change)
    return dict(edit,**result,previous_size=src["size"],size=store.source(db,p["review"],p["id"])["size"])
