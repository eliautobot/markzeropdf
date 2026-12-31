"""Compare rendered PDF revisions on aligned, normalized paper.

Use text/outline cues to suggest matching pages, not engineering conclusions.
The actual difference mask compares RGB samples and exposes both sides.
"""
from collections import Counter,defaultdict
import base64
import hashlib
import math
import re
import statistics
import store
from store import Problem

OPS={
 "revision_match":("Compare the selected PDF to from_id in from_review (defaults to this review), or to its original file. Match sheets by title, printed words and visual fingerprints. Report added, removed, moved and visually changed pages; confirm uncertain matches.",["review","id"],["from_review","from_id","first","last"]),
 "revision_compare":("Render the earlier sheet against the current page. Green-blue denotes new ink, red removed ink. Includes changed-region coordinates in page fractions and an overlay image; sides=true also includes both page images. Omit from_id to compare to the original PDF.",["review","id","page"],["from_review","from_id","from_page","align","sides","sensitivity","expected","baseline"]),
}
FIELDS=dict(first="integer",last="integer",from_page="integer",align="boolean",sides="boolean",sensitivity="integer",baseline="string")

def schema(name,props):
    for k in ("first","last","page","from_page"):
        if k in props:props[k].update(minimum=1)
    if "sensitivity" in props:props["sensitivity"].update(minimum=1,maximum=100)

def refs(db,p):
    import pages
    review=p["review"];doc=p["id"]
    src=pages.pdf_source(db,review,doc)
    earlier=p.get("from_review",review)
    old=p.get("from_id")
    if old:
        store.require_review(db,earlier)
        prev=pages.pdf_source(db,earlier,old)
        baseline=store.document_revision(db,earlier,old)
    else:
        if "from_review" in p:raise Problem("Choose the previous document with from_id.")
        prev=dict(src,sha256=src.get("original",{}).get("sha256") or src["sha256"])
        baseline=prev["sha256"]
    rev=store.document_revision(db,review,doc)
    if "expected" in p and p["expected"]!=rev or "baseline" in p and p["baseline"]!=baseline:
        raise Problem("One of these drawings changed. Compare the latest revisions.",409)
    return src,prev,rev,baseline

def _load(db,review,src,current):
    import markups
    if current:
        with store.share_transaction(db):
            return markups.export_pdf(review,src["id"])[1]
    return store.blob_path(src["sha256"]).read_bytes()

def _words(page):
    words=page.get_text("words",sort=True)[:5000]
    return [(w[4].casefold(),w[:4]) for w in words if len(w[4])>1]

def descriptor(pdf,number,titles):
    import pages
    f=pages._fitz()
    page=pdf[number-1]
    r=page.rect
    thumb=page.get_pixmap(matrix=f.Matrix(220/r.width,220/r.height),colorspace=f.csGRAY,alpha=False)
    tiny=page.get_pixmap(matrix=f.Matrix(16/r.width,16/r.height),colorspace=f.csGRAY,alpha=False)
    raw=thumb.samples
    words=Counter(w for w,_ in _words(page))
    return dict(page=number,title=titles.get(number,""),words=words,digest=hashlib.sha256(raw).hexdigest(),
                tiny=tiny.samples,size=[round(r.width,2),round(r.height,2)])

def match_pages(old,new,p):
    first=p.get("first",1);last=p.get("last",len(new))
    if type(first)!=int or type(last)!=int or not 1<=first<=last<=len(new):raise Problem("Choose an existing page range.")
    if last-first>=300 or len(old)>1500:raise Problem("Select a smaller revision set (up to 300 new and 1500 previous pages).")
    def describe(pdf,numbers):
        titles={n:t for _,t,n in pdf.get_toc() if n>0}
        return [descriptor(pdf,i,titles) for i in numbers]
    prev=describe(old,range(1,len(old)+1));now=describe(new,range(first,last+1))
    # Identify exact copies before handling similar pages to keep a newly
    # inserted sheet from stealing its neighbour's perfect match.
    candidates=[]
    for a in prev:
        for b in now:
            same=a["size"]==b["size"] and a["digest"]==b["digest"] and a["words"]==b["words"]
            if same:score=1.
            else:
                lex=sum((a["words"]&b["words"]).values())/max(1,sum((a["words"]|b["words"]).values()))
                distance=sum(abs(x-y) for x,y in zip(a["tiny"],b["tiny"]))
                visual=1-min(1,distance/max(1,sum(255-x for x in a["tiny"])+sum(255-y for y in b["tiny"])))
                score=.68*lex+.32*visual if a["words"] or b["words"] else .83*visual
                if a["title"] and a["title"]==b["title"]:score=max(.86,score)
                score=min(.995,score)
            if score>=.30:candidates.append((score,-abs(a["page"]-b["page"]),a["page"],b["page"],same))
    matched={};taken=set()
    for score,_,a,b,same in sorted(candidates,reverse=True):
        if b in matched or a in taken:continue
        taken.add(a)
        matched[b]=dict(from_page=a,similarity=round(score,3),state="same" if same else "changed",
                        moved=b!=a,uncertain=score<.68)
    rows=[dict(page=r["page"],title=r["title"],**matched.get(r["page"],dict(state="added",from_page=None,uncertain=True))) for r in now]
    removed=[r["page"] for r in prev if r["page"] not in taken] if first==1 and last==len(new) else []
    return dict(matches=rows,removed=removed,partial=first!=1 or last!=len(new),before=len(old),after=len(new),
                note="Visual and text matching suggests page pairs. Confirm uncertain matches and inspect both pages.")

def translation(before,after):
    """Robustly estimate small sheet shifts using unique shared word centers."""
    import pages
    f=pages._fitz()
    def anchors(page):
        result=defaultdict(list)
        for word,box in _words(page):
            if len(word)<3:continue
            q=f.Rect(box)*page.rotation_matrix
            result[word].append(((q.x0+q.x1)/2/page.rect.width,(q.y0+q.y1)/2/page.rect.height))
        return {k:v[0] for k,v in result.items() if len(v)==1}
    a,b=anchors(before),anchors(after)
    shift=[(b[w][0]-a[w][0],b[w][1]-a[w][1]) for w in a.keys()&b.keys()]
    if len(shift)<4:return 0.,0.,0
    dx,dy=[statistics.median(v) for v in zip(*shift)]
    support=sum(abs(x-dx)<.002 and abs(y-dy)<.002 for x,y in shift)
    if support<max(4,len(shift)*.55) or max(abs(dx),abs(dy))>.08:return 0.,0.,0
    return dx,dy,support

def data_uri(pix):
    return "data:image/png;base64,"+base64.b64encode(pix.tobytes("png")).decode()

def clusters(cells,w,h,tile):
    result=[]
    while cells:
        start=cells.pop();work=[start];seen=[start]
        while work:
            x,y=work.pop()
            for i in range(x-1,x+2):
                for j in range(y-1,y+2):
                    if (i,j) in cells:
                        cells.remove((i,j));work.append((i,j));seen.append((i,j))
        xs,ys=zip(*seen)
        rect=[min(xs)*tile/w,min(ys)*tile/h,min(1,(max(xs)+1)*tile/w),min(1,(max(ys)+1)*tile/h)]
        result.append(dict(rect=[round(v,5) for v in rect],tiles=len(seen)))
    return sorted(result,key=lambda r:(-r["tiles"],r["rect"][1],r["rect"][0]))[:100]

def compare(before,after,params):
    import pages
    engine=pages._fitz()
    width,height=after.rect.width,after.rect.height
    ratio=1180/max(width,height);w,h=max(1,round(width*ratio)),max(1,round(height*ratio))
    sensitivity=params.get("sensitivity",70)
    if type(sensitivity)!=int or not 1<=sensitivity<=100:raise Problem("sensitivity must be 1 to 100")
    auto=store.said(params,"align") if "align" in params else True
    dx,dy,support=translation(before,after) if auto else (0.,0.,0)
    left,top=round(dx*w),round(dy*h)
    def draw(page,x=0,y=0):
        # Normalize to the same paper rectangle. Avoid off-by-one raster
        # extents from floating point arithmetic along the bottom or right.
        mat=engine.Matrix((w-.01)/page.rect.width,(h-.01)/page.rect.height)
        pix=page.get_pixmap(matrix=mat,colorspace=engine.csRGB,alpha=False)
        out=engine.Pixmap(engine.csRGB,engine.IRect(0,0,w,h),False);out.clear_with(255)
        pix.set_origin(x,y);out.copy(pix,pix.irect);return out
    a=draw(before,left,top);b=draw(after)
    first,second=a.samples,b.samples;dest=bytearray(len(first))
    tile=max(12,round(max(w,h)/48));cells=Counter()
    added=removed=0;cutoff=12+round((100-sensitivity)*1.15)
    for i in range(0,len(first),3):
        r,g,c=first[i],first[i+1],first[i+2];u,v,z=second[i],second[i+1],second[i+2]
        if max(abs(r-u),abs(g-v),abs(c-z))>=cutoff:
            pixel=i//3;cells[(pixel%w//tile,pixel//w//tile)]+=1
            if r+g+c>=u+v+z:
                dest[i:i+3]=b"\x00\x83\x81";added+=1
            else:
                dest[i:i+3]=b"\xe4\x37\x4a";removed+=1
        else:
            grey=145+(u+v+z)*110//765
            dest[i]=dest[i+1]=dest[i+2]=grey
    overlay=engine.Pixmap(engine.csRGB,w,h,bytes(dest),False)
    result=dict(image=data_uri(overlay),regions=clusters({q for q,n in cells.items() if n>=3},w,h,tile),
                change_fraction=round((added+removed)/(w*h),6),added_pixels=added,removed_pixels=removed,
                alignment=dict(x=round(dx,5),y=round(dy,5),anchors=support),size_changed=abs(width-before.rect.width)>.1 or abs(height-before.rect.height)>.1,
                note="Normalized render comparison, not a completeness guarantee. Teal: added/darker. Red: removed/lighter.")
    if store.said(params,"sides"):result.update(before_image=data_uri(a),after_image=data_uri(b))
    return result

def operation(db,op,p,actor,client):
    import pages
    src,old,rev,baseline=refs(db,p);engine=pages._fitz()
    a=_load(db,p.get("from_review",p["review"]),old,bool(p.get("from_id")))
    b=_load(db,p["review"],src,True)
    with store.PDF_LOCK,engine.open(stream=a,filetype="pdf") as before,engine.open(stream=b,filetype="pdf") as after:
        if op=="revision_match":result=match_pages(before,after,p)
        else:
            n=pages._numbers([p["page"]],len(after),"page")[0]
            m=pages._numbers([p.get("from_page",n)],len(before),"from_page")[0]
            result=compare(before[m-1],after[n-1],p)
            result.update(page=n,from_page=m)
    return dict(result,revision=rev,baseline=baseline,source_name=src["name"],previous_name=old["name"] if p.get("from_id") else "Original PDF")
