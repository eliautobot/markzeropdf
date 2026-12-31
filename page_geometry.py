"""Quarter turns in the normalized, displayed frame shared by marks and pins."""
import json
import store

def point(x,y,turn):
    return {0:(x,y),90:(1-y,x),180:(1-x,1-y),270:(y,1-x)}[turn%360]

def moved(body,turn):
    def xy(p):return [round(v,9) for v in point(*p,turn)]
    def flat(q):return [v for i in range(0,len(q),2) for v in xy(q[i:i+2])]
    m=dict(body)
    if m.get("calibration") and turn%180:
        c=m["calibration"]
        m["calibration"]=dict(c,x=c["y"],y=c["x"])
    if m.get("rect"):
        a,b,c,d=flat(m["rect"])
        m["rect"]=[min(a,c),min(b,d),max(a,c),max(b,d)]
    for key in ("points","tips"):
        if key in m:m[key]=[xy(p) for p in m[key]]
    if "paths" in m:m["paths"]=[[xy(p) for p in stroke] for stroke in m["paths"]]
    if "quads" in m:m["quads"]=[flat(q) for q in m["quads"]]
    if "x" in m and m.get("x") is not None:m["x"],m["y"]=xy([m["x"],m["y"]])
    return m

def turn_records(db,review,doc,page,turn):
    import native_pdf
    if not turn:return {}
    changed={}
    for r in db.execute("SELECT id,body FROM markups WHERE review=? AND doc=? AND page=?",(review,doc,page)).fetchall():
        original=json.loads(r["body"])
        m=moved(original,turn)
        # Keep a text or stamp's original baseline as the page turns. Marks
        # drawn on the already rotated view start in the current frame.
        if m.get("type") in ("callout","text","stamp","image"):
            angle=(m.get("page_turn",0)+turn)%360
            if angle:m["page_turn"]=angle
            else:m.pop("page_turn",None)
        changed[r["id"]]=(native_pdf.signature(original),native_pdf.signature(m))
        db.execute("UPDATE markups SET body=?,version=version+1 WHERE review=? AND id=?",(store.pack(m),review,r["id"]))
    for r in db.execute("SELECT id,body FROM comments WHERE review=? AND json_extract(body,'$.doc')=? AND json_extract(body,'$.page')=?",(review,doc,page)).fetchall():
        c=moved(json.loads(r["body"]),turn)
        db.execute("UPDATE comments SET body=?,version=version+1 WHERE review=? AND id=?",(store.pack(c),review,r["id"]))
    # An exaggerated measurement is directional. A quarter-turn must change
    # the axis used for the scale, including when the operation is undone.
    if turn in (90,270):
        row=db.execute("SELECT body FROM scales WHERE review=? AND doc=? AND page=?",(review,doc,page)).fetchone()
        if row:
            scale=json.loads(row["body"])
            if scale.get("exaggeration",1)!=1:
                scale["swap_axes"]=not scale.get("swap_axes",False)
                db.execute("UPDATE scales SET body=? WHERE review=? AND doc=? AND page=?",(store.pack(scale),review,doc,page))

    return changed


def rotated_display(items,w,h,angle):
    """Convert a display list to the requested paper coordinates, once, before PDF or SVG."""
    def xy(x,y):
        return {0:(x,y),90:(h-y,x),180:(w-x,h-y),270:(y,w-x)}[angle]
    def segment(seg):return (seg[0],*(n for i in range(1,len(seg),2) for n in xy(seg[i],seg[i+1])))
    for item in items:
        if item["kind"]=="path":item["segments"]=[segment(seg) for seg in item["segments"]]
        elif item["kind"]=="text":
            item["x"],item["y"]=xy(item["x"],item["y"])
            item["angle"]=(item.get("angle",0)+angle)%360
        else:
            x0,y0,x1,y1=item["rect"]
            x,y=xy(x0,y0);a,b=xy(x1,y1)
            item.update(rect=(min(x,a),min(y,b),max(a,x),max(b,y)),turn=angle)
    return items
