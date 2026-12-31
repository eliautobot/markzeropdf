"""Bridge the immutable source PDF and the editable review layer.

Page bindings survive a markup deletion (a missing ID is a tombstone), and move
with the sheet through page edits/undo. Xrefs can change on page insertion,
so store positions among markup annotations, never globally trust PDF /NM IDs.
"""
from collections import OrderedDict
import base64
import hashlib
import json

import markups
import store

# Only counts, never titles, authors or document bytes. The key is the
# immutable PDF digest, not a review ID. The same PDF can have different
# tombstones/bindings in each review. Access under store.PDF_LOCK.
_candidate_counts=OrderedDict()

def record_counts(digest,counts):
    if len(counts)>10000:return
    _candidate_counts[digest]=tuple(counts)
    _candidate_counts.move_to_end(digest)
    while len(_candidate_counts)>48:_candidate_counts.popitem(last=False)

def retained_pages(source,numbers):
    counts=_candidate_counts.get(source["sha256"])
    if not counts or len(counts)!=len(source["pages"]):return list(numbers)
    return [n for n in numbers if n<=len(counts) and
            (counts[n-1] is None or counts[n-1]!=len(source["pages"][n-1].get("native",())))]

DECORATIONS = ("Underline", "StrikeOut", "Squiggly")


def signature(body):
    # Only fields that can affect a drawing. Reordering and moving pages do
    # not require regenerating an editor's (possibly custom) appearance.
    data = {k: v for k, v in body.items() if k not in ("doc", "page", "z", "author", "id")}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]


def candidates(page):
    pdf = page.parent
    for ref, _, _ in page.annot_xrefs():
        if not ref:
            continue
        kind = pdf.xref_get_key(ref, "Subtype")[1].lstrip("/")
        if kind not in ("Link", "Popup", "Widget") and pdf.xref_get_key(ref, "IRT")[0] == "null":
            yield ref, kind


def stamp_image(db, page, ref, actor, client):
    """Custom stamp art isn't necessarily text. Store an isolated, bounded
    preview for moving/copying it. The original vector AP stays in the PDF."""
    annot = page.load_annot(ref)
    edge = max(annot.rect.width, annot.rect.height)
    if not 0 < edge < 100000:
        raise ValueError("Invalid stamp bounds")
    fitz = markups._fitz()
    scale = min(3, 1600 / edge)
    pix = annot.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
    data = base64.b64encode(pix.tobytes("png")).decode()
    return markups._store_picture(db, dict(name="PDF stamp", content=data), actor, client, library=False)["id"]


def signed(pdf):
    """Detect a filled signature, not its validity. SigFlags alone can mean
    a completely blank signature widget. Never modify an ambiguous signed form."""
    if pdf.xref_get_key(pdf.pdf_catalog(),"Perms/DocMDP")[0]!="null":return True
    kind,raw=pdf.xref_get_key(pdf.pdf_catalog(),"AcroForm")
    if kind=="null":return False
    engine=markups._fitz()
    try:
        for page in pdf:
            for widget in page.widgets(types=[engine.PDF_WIDGET_TYPE_SIGNATURE]):
                if widget.is_signed:return True
                # Some editors write a value dictionary without marking the
                # field as signed. A present ByteRange must also be protected.
                if pdf.xref_get_key(widget.xref,"V/ByteRange")[0]!="null":return True
    except (ValueError,RuntimeError,TypeError):
        if pdf.get_sigflags()>0:return True
    return False


def public_note(pdf, ref, drawing):
    if drawing["type"] in markups.TEXT_BOXES + markups.measure.TYPES:
        return None
    kind, value = pdf.xref_get_key(ref, "Contents")
    if kind == "string" and value and len(value) <= 8000:
        return value


def _restore_note(db, review, doc, number, binding, pdf, ref):
    # A version 5 workspace kept the note only in the source PDF. Never
    # reconstruct a deleted drawing, or reset a user's prior geometry change.
    _, _, mid, baseline = binding
    row = db.execute("SELECT body FROM markups WHERE review=? AND doc=? AND page=? AND id=?",
                     (review, doc, number, mid)).fetchone()
    if row is None:
        return False
    drawing = json.loads(row[0])
    if "pdf_note" in drawing:
        return False
    value = public_note(pdf, ref, drawing)
    if not value:
        return False
    unchanged = signature(drawing) == baseline
    drawing["pdf_note"] = value
    if unchanged:
        binding[3] = signature(drawing)
    db.execute("UPDATE markups SET body=? WHERE review=? AND id=?", (store.pack(drawing), review, mid))
    return True


def annotated_page(page, policy):
    """Track public replies by parent xref, never by a vendor-supplied name.

    A negative count tells the fast path to inspect this page for metadata
    even if every top-level drawing was promoted. No author data is cached.
    """
    pdf = page.parent
    refs, children = [], {}
    extra = False
    for ref, _, _ in page.annot_xrefs():
        if not ref:
            continue
        kind = pdf.xref_get_key(ref, "Subtype")[1].lstrip("/")
        if kind in ("Link", "Popup", "Widget"):
            continue
        typ, parent = pdf.xref_get_key(ref, "IRT")
        if typ == "null":
            refs.append((ref, kind))
            if not extra and pdf.xref_get_key(ref, "OC")[0] != "null":
                extra = True
        elif typ == "xref" and kind == "Text" and pdf.xref_get_key(ref, "RT")[1] != "/Group":
            if policy.state(ref)[2]:
                extra = True
                children.setdefault(int(parent.split()[0]), []).append(ref)
    return refs, children, -1 if extra else len(refs)


def thread(pdf, root, children):
    """Preserve nesting and skip malformed cycles without recursive traversal."""
    result, seen = [], {root}
    pending = [(ref, 1) for ref in reversed(children.get(root, ()))]
    while pending:
        ref, depth = pending.pop()
        if ref in seen:
            continue
        seen.add(ref)
        row = {"depth": depth}
        for key, field, size in (("Contents", "text", 8000), ("T", "author", 200), ("M", "date", 40)):
            typ, value = pdf.xref_get_key(ref, key)
            if typ == "string" and value:
                row[field] = value[:size]
        if row.get("text"):
            result.append(row)
        pending.extend((child, depth + 1) for child in reversed(children.get(ref, ())))
    return result


def intake(db, review, source, actor, client, numbers=None, *, upgrade=False):
    """Promote only annotations that validate and render. Leave all others
    on the base sheet. Called once per new source or new sheet, not on reload."""
    import native_reader

    fitz = markups._fitz()
    doc = source["id"]
    cache = {"sources": {doc: source}}
    adopted = 0
    enriched = False
    with store.PDF_LOCK, fitz.open(store.blob_path(source["sha256"]), filetype="pdf") as pdf:
        if numbers is None and signed(pdf):
            source["signed"]=True
            db.execute("UPDATE sources SET body=? WHERE review=? AND id=?",(store.pack(source),review,doc))
        if not pdf.permissions & fitz.PDF_PERM_ANNOTATE:
            return 0
        policy = native_reader.AnnotationPolicy(pdf)
        counts=[None]*len(source['pages'])
        for n in numbers if numbers is not None else range(1, len(source["pages"]) + 1):
            sheet = source["pages"][n - 1]
            if "native" in sheet and not upgrade:
                continue
            page = pdf[n - 1]
            try:
                refs, _, counts[n-1] = annotated_page(page, policy)
            except (ValueError, RuntimeError):
                continue
            bindings = sheet.get("native", [])
            existing = {item[0]: item for item in bindings}
            if any(i >= len(refs) or i < 0 or refs[i][1] != b[1] for i, b in existing.items()):
                continue  # Never guess a replacement object for a damaged binding.
            old_count = len(bindings)
            for index, (ref, kind) in enumerate(refs):
                try:
                    if index in existing:
                        if upgrade and policy.state(ref)[2]:
                            enriched |= _restore_note(db, review, doc, n, existing[index], pdf, ref)
                        continue
                    raw = native_reader.decode(page, ref, policy)
                    if not raw:
                        continue
                    if kind in DECORATIONS or kind == "Text":
                        raw["variant"] = kind
                    if kind == "Stamp" and raw["type"] == "stamp" and pdf.xref_get_key(ref, "AP/N")[0] == "xref":
                        raw = dict(type="image", image=stamp_image(db, page, ref, actor, client), rect=raw["rect"])
                    # Drawing notes are public PDF Contents, not private review
                    # threads. Keep the two channels independent.
                    note = public_note(pdf, ref, raw)
                    if note:
                        raw["pdf_note"] = note
                    author = pdf.xref_get_key(ref, "T")
                    author = author[1][:200] if author[0] == "string" else ""
                    # Place below any work already done in an older workspace.
                    raw.update(doc=doc, page=n, z=float(index - len(refs)))
                    body = markups.clean(db, review, raw, actor=author, source=source)
                    if not markups.shapes(db, review, body, cache):
                        continue
                except (ValueError, TypeError, KeyError, IndexError, RuntimeError, ArithmeticError, store.Problem):
                    # Corrupt or unsupported: never hide it from the base page.
                    continue
                # Replaying an assistant preview must yield the same ID for a
                # newly imported annotation, without using a vendor's /NM as a key.
                basis=store.pack([review,doc,source["sha256"],n,index]).encode()
                mid="MK-"+hashlib.sha256(basis).hexdigest()[:16].upper()
                if db.execute("SELECT 1 FROM markups WHERE review=? AND id=?",(review,mid)).fetchone():
                    mid="MK-"+store.newkey().upper()
                db.execute("INSERT INTO markups VALUES(?,?,?,?,?,?)", (review, mid, 1, doc, n, store.pack(body)))
                bindings.append([index, kind, mid, signature(body)])
            if bindings:
                sheet["native"] = bindings
                adopted += len(bindings) - old_count
        if numbers is None:record_counts(source['sha256'],counts)
    if adopted or enriched:
        db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(source), review, doc))
    if adopted:
        store.event(db, actor, client, review, doc, "source.annotations", dict(doc=doc, count=adopted))
    return adopted


def _detach(page, remove):
    """Build a private /Annots array, retaining even direct dictionaries,
    links, form widgets and entries shared with other pages."""
    fitz = markups._fitz()
    m = fitz.mupdf
    doc = fitz._as_pdf_document(page.parent)
    obj = m.pdf_lookup_page_obj(doc, page.number)
    old = m.pdf_dict_gets(obj, "Annots")
    kept = m.pdf_new_array(doc, 0)
    for i in range(m.pdf_array_len(old)):
        item = m.pdf_array_get(old, i)
        if m.pdf_to_num(item) not in remove:
            m.pdf_array_push(kept, item)
    m.pdf_dict_puts(obj, "Annots", kept)


def without_markup(pdf):
    """Keep links and form widgets but remove all review annotations and popups,
    including locked items, reply trees and annotations stored as direct objects.
    This does not redact any underlying page content.
    """
    fitz=markups._fitz()
    m=fitz.mupdf
    doc=fitz._as_pdf_document(pdf)
    for page in pdf:
        obj=m.pdf_lookup_page_obj(doc,page.number)
        old=m.pdf_dict_gets(obj,"Annots")
        if not m.pdf_array_len(old): continue
        kept=m.pdf_new_array(doc,0)
        for i in range(m.pdf_array_len(old)):
            item=m.pdf_array_get(old,i)
            subtype=m.pdf_to_name(m.pdf_dict_gets(item,"Subtype"))
            if subtype in {"Link","Widget"}:m.pdf_array_push(kept,item)
        m.pdf_dict_puts(obj,"Annots",kept)
        pdf.reload_page(page)


def separate(pdf, source, entries=None, chosen=None, *, only=None):
    """Remove promoted originals from the background, never from the stored
    file. On save, hand their object numbers back to the writer in stack order."""
    for place, n in enumerate(chosen if chosen is not None else range(1, len(source["pages"]) + 1), 1):
        if only is not None and n!=only:continue
        bindings = source["pages"][n - 1].get("native")
        if not bindings:
            continue
        page = pdf[place - 1]
        refs = list(candidates(page))
        by_id = {e["markup"]["id"]: e for e in entries.get(place, [])} if entries is not None else {}
        remove, deleted = set(), set()
        for index, kind, mid, original in bindings:
            if index >= len(refs) or refs[index][1] != kind:
                raise store.Problem("This PDF's annotation list changed. Reopen the original PDF as a new source.", 409)
            ref = refs[index][0]
            remove.add(ref)
            entry = by_id.get(mid)
            if entry is None:
                deleted.add(ref)
            else:
                entry["original"] = ref
                entry["unchanged"] = signature(entry["markup"]) == original
        if deleted:
            # A popup or threaded reply can't stand alone after deletion.
            children = {}
            for ref, _, _ in page.annot_xrefs():
                if not ref:
                    continue
                key = "Parent" if pdf.xref_get_key(ref, "Subtype")[1] == "/Popup" else "IRT"
                typ, parent = pdf.xref_get_key(ref, key)
                if typ == "xref":
                    children.setdefault(int(parent.split()[0]), []).append(ref)
            while deleted:
                for child in children.pop(deleted.pop(), ()):
                    remove.add(child)
                    deleted.add(child)
        _detach(page, remove)
        pdf.reload_page(page)


def background(source, raw):
    if not any(p.get("native") for p in source["pages"]):
        return raw
    with store.PDF_LOCK, markups._fitz().open(stream=raw, filetype="pdf") as pdf:
        separate(pdf, source)
        return pdf.tobytes(garbage=1)


def revise(pdf, ref, replacement, markup):
    """Keep the source object and its author, name, dates, replies, popup,
    review metadata and non-text notes. Replace drawing and geometry together."""
    fitz = markups._fitz()
    if markup["type"] == "image" and pdf.xref_get_key(ref, "Subtype")[1] == "/Stamp":
        # Keep custom stamp artwork and name. PDF scales the appearance into /Rect.
        keys = ["Rect", "CA", "M"]
        if "pdf_note" in markup or markup.get("comment"):
            keys.append("Contents")
            pdf.xref_set_key(ref, "RC", "null")
        for key in keys:
            typ, value = pdf.xref_get_key(replacement, key)
            pdf.xref_set_key(ref, key, fitz.get_pdf_str(value) if typ == "string" else value)
        return
    keys = set(pdf.xref_get_keys(replacement))
    for key in ("IC", "C", "CL", "LE", "IT", "RD", "BE", "RC", "DS", "Border", "MarkZeroPDF"):
        if key not in keys and pdf.xref_get_key(ref, key)[0] != "null":
            pdf.xref_set_key(ref, key, "null")
    for key in keys:
        if key in ("NM", "T", "Subj", "CreationDate", "F") and pdf.xref_get_key(ref, key)[0] != "null":
            continue
        if (key == "Contents" and markup["type"] not in markups.TEXT_BOXES + markups.measure.TYPES
                and not markup.get("comment") and "pdf_note" not in markup):
            continue
        typ, value = pdf.xref_get_key(replacement, key)
        pdf.xref_set_key(ref, key, fitz.get_pdf_str(value) if typ == "string" else value)
