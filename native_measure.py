"""Decode standard rectilinear PDF measurement annotations without guessing.

Each drawing can carry a different scale. Read the nested /NumberFormat arrays
using the PDF engine (including indirect objects); neither a caption nor a
vendor name is a calibration. Unsupported units, formats and geo projections
stay attached to the page in their original representation.
"""
import math
import re

import markup_measure as measure
import markup_pdf


def _unit(value, area=False):
    value=value.casefold().strip().replace("²","2").replace("′","'").replace("″",'"')
    value=re.sub(r"[ .^\-_]+","",value)
    labels={re.sub(r"\s+","",measure.LABELS[k]).replace("²","2"):k
            for k in (measure.AREA if area else measure.LENGTH)}
    labels.update({k:k for k in (measure.AREA if area else measure.LENGTH)})
    if area:
        labels.update(ft2="sf",sqft="sf",yd2="sy",sqyd="sy",in2="sqin",mi2="sqmi",acre="ac",acres="ac")
    else:
        labels.update({"'":"ft",'"':"in","foot":"ft","feet":"ft","inch":"in","inches":"in",
                       "meter":"m","meters":"m","metre":"m","metres":"m","yards":"yd","miles":"mi"})
    if value not in labels:
        raise ValueError("Unsupported PDF measurement unit")
    return labels[value]


def _formats(m, obj, key, *, area=False):
    seq=m.pdf_dict_gets(obj,key)
    if m.pdf_is_null(seq):
        return []
    if not m.pdf_is_array(seq) or not 1<=m.pdf_array_len(seq)<=2:
        raise ValueError("Unsupported PDF number format")
    out=[]
    for n in range(m.pdf_array_len(seq)):
        item=m.pdf_array_get(seq,n)
        if not m.pdf_is_dict(item):
            raise ValueError("Expected a number format")
        value=lambda k:m.pdf_dict_gets(item,k)
        if not m.pdf_is_string(value("U")) or not m.pdf_is_number(value("C")):
            raise ValueError("Missing measurement conversion")
        unit=_unit(m.pdf_to_text_string(value("U")),area)
        factor=m.pdf_to_real(value("C"))
        if not math.isfinite(factor) or factor<=0:
            raise ValueError("Invalid measurement conversion")
        fmt=m.pdf_to_name(value("F")) or "D"
        denom=m.pdf_to_real(value("D")) if m.pdf_is_number(value("D")) else 100
        if fmt in ("R","T"):places=0
        elif fmt=="D" and denom in (1,10,100,1000,10000):places=int(math.log10(denom))
        elif fmt=="F" and unit=="in" and denom==16:places=2
        else:raise ValueError("Unsupported measurement precision")
        out.append((unit,factor,places))
    return out


def _label(reader,reading):
    text=reader.get("Contents").partition("\n")[0].strip()
    if text.endswith(reading):
        text=text[:-len(reading)].rstrip(" :")
    elif re.fullmatch(r"[-+0-9¼½¾.,°\s'/\"′″²]+\s*[a-zA-Z²]*",text):
        text=""
    if len(text)>120:
        raise ValueError("Measurement label too long")
    return text


def _count(reader, style):
    """A set of count points has no portable PDF Stamp geometry. The standard
    Stamp and appearance are complete on their own. Optional coordinates are
    relative to its current Rect, so moving/resizing it elsewhere still works."""
    from native_reader import _numbers
    if reader.get("MarkZeroPDF/V")!="1" or reader.get("MarkZeroPDF/Kind")!="/Count":
        return None
    rect=_numbers(reader.get("Rect"))
    coords=_numbers(reader.get("MarkZeroPDF/Points"))
    low,high=measure_range("count")
    if len(rect)!=4 or len(coords)%2 or not low*2<=len(coords)<=high*2 or not all(0<=v<=1 for v in coords):
        return None
    x,y,u,v=rect
    pts=[reader.point(x+(u-x)*a,y+(v-y)*b) for a,b in zip(coords[::2],coords[1::2])]
    return dict(type="count",points=pts,text=_label(reader,format(len(pts),",")),**style)


def measure_range(kind):
    import markups
    return markups.POINT_RANGE[kind]


def read(reader, subtype, style):
    if subtype=="/Stamp":
        return _count(reader,style)
    kind={"/Line":"dimension","/PolyLine":"polylength","/Polygon":"area"}.get(subtype)
    if not kind:return None
    intent=reader.get("IT")
    if intent and intent!="/"+markup_pdf.INTENTS[kind]:
        return None
    # A radius or angle may share the PolyLine appearance, but those three
    # points alone do not determine its meaning.
    local=reader.get("MarkZeroPDF/V")=="1"
    if local and subtype=="/PolyLine" and not intent:
        kind={"/Radius":"radius","/Angle":"angle"}.get(reader.get("MarkZeroPDF/Kind"))
        if not kind:return None
    elif subtype=="/PolyLine" and not intent:return None
    m=markup_pdf.fitz_module().mupdf
    doc=m.pdf_document_from_fz_document(reader.doc.this)
    annot=m.pdf_load_object(doc,reader.xref)
    obj=m.pdf_dict_gets(annot,"Measure")
    if not m.pdf_is_dict(obj) or reader.get("Measure/Subtype","/RL")!="/RL":return None
    if float(reader.get("Measure/CYX","1"))!=1:return None
    x=_formats(m,obj,"X")
    y=_formats(m,obj,"Y") or x
    if len(x)!=1 or len(y)!=1 or y[0][0]!=x[0][0]:return None
    base=x[0][0]
    a,b=(t[0][1]*72/reader.unit for t in (x,y))
    if reader.page_rotation in (90,270):a,b=b,a
    calibration=dict(unit=base,x=float("%.8g"%a),y=float("%.8g"%b))
    scale=measure.drawing_scale(calibration)
    paper=local and reader.get("MarkZeroPDF/Calibrated")=="false"
    entries=_formats(m,obj,"A" if kind=="area" else "D",area=kind=="area")
    if not entries:return None
    unit,factor,precision=entries[0]
    expected=measure.LENGTH[base]**2/measure.AREA[unit] if kind=="area" else measure.LENGTH[base]/measure.LENGTH[unit]
    if not math.isclose(factor,expected,rel_tol=1e-5):return None
    if len(entries)==2:
        if unit!="ft" or entries[1][:2]!=("in",12):return None
        unit=measure.FEET_INCHES
        precision=entries[1][2]
    points=reader.points(reader.get("L" if kind=="dimension" else "Vertices"),*measure_range(kind))
    if kind=="area" and len(points)>3 and points[0]==points[-1]:points.pop()
    style.update(reader.border())
    if kind=="area":
        from native_reader import _numbers,_rgb
        style["fill"]=_rgb(_numbers(reader.get("IC","[]")))
    result=dict(type=kind,points=points,precision=precision,**style)
    if kind!="angle":result["unit"]=unit
    if not paper:result["calibration"]=calibration
    reading=measure.read(result,reader.width,reader.height,None if paper else scale)
    result["text"]=_label(reader,reading["text"])
    return result
