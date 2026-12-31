"""The pages of a PDF source: a new order, deleting, inserting and extracting pages, undoing and redoing those
changes, and saving the PDF with its markups to a file on this computer.

A page change makes a new revision of the PDF in the workspace's file store. The file the PDF came from is not
touched until it is saved. What is recorded on a page goes with it: its markups, measurements, sheet scale and
comment pins. A deleted page takes its markups, measurements and scale with it, and its comment pins leave the
sheet: those comments stay in the review, off the sheet. The change keeps all of it, so an undo puts it back.

Every change is an operation in qc.OPS, so an agent can do what a reviewer does with the page thumbnails.
"""
import base64
import bisect
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import store
from store import Problem

HISTORY = 30          # page changes of one PDF that can be undone
KNOWN = 100           # files a PDF has been saved as, remembered so that opening one of them opens its record again
SHA256 = re.compile(r"[0-9a-f]{64}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS page_edits(seq INTEGER PRIMARY KEY AUTOINCREMENT,review TEXT NOT NULL REFERENCES reviews(id),doc TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('done','undone')),body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS page_edit_doc ON page_edits(review,doc,seq);
"""

_UNDO = " Undo it with pages_undo."
OPS = {
    "pages_list": ("List the pages of a PDF source in their order, with each page's size and rotation and what is recorded on it: how many "
                   "markups and measurements, how many comment pins, and whether it has a sheet scale. undo and redo name the page change "
                   "that pages_undo and pages_redo would take back or make again, with its edit number.", ["review", "id"], []),
    "pages_order": ("Put the pages of a PDF source in a new order. order lists every page number once, in the order the pages should "
                    "have. Markups, measurements, sheet scales and comment pins move with their pages." + _UNDO, ["review", "id", "order"], []),
    "pages_delete": ("Delete pages from a PDF source. pages lists their numbers. A page with markups or measurements is refused unless "
                     "markups=true, and a page with comment pins unless unpin=true, which keeps those comments in the review, off the "
                     "sheet. A PDF keeps at least one page." + _UNDO, ["review", "id", "pages"], ["markups", "unpin"]),
    "pages_insert": ("Insert pages into a PDF source before page at; at one more than the page count adds them at the end. Take them "
                     "from a PDF given as base64 content, or copy them from a PDF source of the workspace named by from_id, in the review "
                     "from_review or this one. pages chooses which of its pages, in that order; all of them when left out. Pages copied "
                     "from the workspace bring their markups, measurements and sheet scales; comments stay where they are." + _UNDO,
                     ["review", "id", "at"], ["content", "name", "from_review", "from_id", "pages"]),
    "pages_extract": ("Make a new PDF of some pages of a PDF source, for example to send one sheet on its own. pages lists them in the "
                      "order wanted. The review's markups are written in as annotations unless markups=false. Returns the file as base64 "
                      "content with a file name to give it. The source is not changed. GET /pages-pdf/{review}/{id}?pages=1,3-5 "
                      "returns the same file.", ["review", "id", "pages"], ["markups"]),
    "pages_undo": ("Undo the latest page change of a PDF source: a new order, a deletion or an insertion, made by anyone. The pages and "
                   "what is recorded on them go back as they were. Pass edit, the number pages_list gives, to undo only that change.",
                   ["review", "id"], ["edit"]),
    "pages_redo": ("Make again the page change of a PDF source that pages_undo took back last. Pass edit, the number pages_list gives, to "
                   "redo only that change.", ["review", "id"], ["edit"]),
    "pdf_save": ("Save a PDF source with the review's markups to a file on this computer, as editable annotations, like Save in a PDF "
                 "editor. Without path it saves over the file the PDF was opened from, when MarkZeroPDF was given that file's place; this "
                 "is refused when another program changed the file since it was opened or saved here, unless replace=true. With path, a "
                 "full path ending in .pdf, it saves the PDF there, like Save As, and later saves go there; a file already there is "
                 "replaced only with replace=true. Opening the same verified path resumes this record. A different copy requires explicit resume. Returns the saved location.",
                 ["review", "id"], ["path", "replace"]),
    "pdf_saved": ("Record that a copy of a PDF source, with its markups, was saved to a file by the caller, for example from GET "
                  "/markup-pdf/{review}/{id}. Pass the SHA-256 of the saved bytes, file name and expected revision. Use pdf_matches "
                  "and explicit resume on another device or path. Pass save_as=true when it was a Save As, so that the PDF now lives in that "
                  "file: a PDF opened on its own is then called by the new file name, and pdf_save without path no longer saves over the "
                  "file it came from, which the caller has left.", ["review", "id", "sha256"], ["name", "save_as"]),
}
READS = {"pages_list", "pages_extract"}
EDITS = {"pages_order", "pages_delete", "pages_insert", "pages_undo", "pages_redo"}
WRITES = EDITS | {"pdf_save", "pdf_saved"}
OUTSIDE = {"pages_extract", "pdf_save"}      # long file work that runs outside the write transaction


def adjust_schema(name, props):
    number = {"type": "integer", "minimum": 1}
    if "order" in props: props["order"] = {"type": "array", "items": number, "minItems": 1, "uniqueItems": True, "description": "Every page number of the PDF once, in the new order."}
    if "pages" in props: props["pages"] = {"type": "array", "items": number, "minItems": 1, "uniqueItems": True,
                                           "description": {"pages_delete": "The page numbers to delete.", "pages_extract": "The page numbers to put in the new PDF, in order.",
                                                           "pages_insert": "Which pages of the PDF to insert, in order. All of them when left out."}[name]}
    if "at" in props: props["at"].update(minimum=1, description="The new pages go before this page. One more than the page count adds them at the end.")
    if "edit" in props: props["edit"].update(minimum=1, description="The edit number of the change, from pages_list.")
    if "sha256" in props: props["sha256"].update(pattern="^[0-9a-f]{64}$", description="SHA-256 of the saved file, as 64 lowercase hex digits.")
    if "markups" in props and name == "pages_delete": props["markups"]["description"] = "true to delete the markups and measurements on those pages with them."
    if "markups" in props and name == "pages_extract": props["markups"]["description"] = "false to leave the review's markups out of the new PDF."
    if "unpin" in props: props["unpin"]["description"] = "true to take the comment pins on those pages off the sheet. The comments stay in the review."
    if "path" in props: props["path"]["description"] = "Full path of the file to save, ending in .pdf. Leave out to save over the file the PDF was opened from."
    if "replace" in props: props["replace"]["description"] = "true to replace a file that is already there, or that another program changed."
    if "save_as" in props: props["save_as"]["description"] = "true when it was a Save As: the PDF now lives in the file named by name."
    if "content" in props and name == "pages_insert": props["content"]["description"] = "A PDF file as base64, to take the pages from."
    if "from_id" in props: props["from_id"]["description"] = "A PDF source of the workspace to copy the pages from."
    if "from_review" in props and name == "pages_insert": props["from_review"]["description"] = "The review that holds from_id. This review when left out."


# --- small helpers -------------------------------------------------------------------------------------------

def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        raise Problem("Page changes need PyMuPDF. Run python -m pip install -r requirements.txt", 422)
    return fitz


def _plural(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def page_words(numbers):
    """Page numbers as a reader writes them: 3, 5-7 and 9."""
    runs, numbers = [], list(numbers)
    for n in numbers:
        if runs and n == runs[-1][1] + 1: runs[-1][1] = n
        else: runs.append([n, n])
    parts = [str(a) if a == b else f"{a}-{b}" for a, b in runs]
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else ""


def _named(numbers):
    return ("page " if len(numbers) == 1 else "pages ") + page_words(numbers)


def pdf_source(db, review, doc):
    s = store.source(db, review, doc)
    if not s["pages"]:
        raise Problem(s["name"] + " is not a PDF. Pages belong to a PDF source.")
    return s


def _numbers(value, count, name):
    """Page numbers given by a caller: whole numbers of pages this PDF has, each once."""
    if not isinstance(value, list) or not value:
        raise Problem(name + " must list page numbers.")
    for n in value:
        if type(n) is not int or not 1 <= n <= count:
            raise Problem(f"{name}: {n!r} is not a page of this PDF. It has {_plural(count, 'page')}.")
    if len(set(value)) != len(value):
        raise Problem(name + " names a page more than once.")
    return value


def _bytes(sha):
    path = store.blob_path(sha)
    if not path.exists():
        raise Problem("The stored file of this PDF is missing. Restore the workspace from a backup.", 409)
    return path.read_bytes()


def _keep(raw):
    """Put a file in the store. Returns what a source records about it."""
    digest = hashlib.sha256(raw).hexdigest()
    dest = store.blob_path(digest)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            f.write(raw); tmp = f.name
        os.replace(tmp, dest)
    return dict(sha256=digest, pages=store.pdf_info(raw)[0], size=len(raw))


def _rebuild(raw, change, *, compress=False):
    """Open a PDF, let change rework its pages, and return the new file."""
    fitz = _fitz()
    try:
        with store.PDF_LOCK, fitz.open(stream=raw, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise Problem("This PDF is protected with a password, so its pages cannot be changed.")
            change(pdf, fitz)
            # Objects of pages that were taken out are left behind unreferenced. Drop those, and only those.
            return pdf.tobytes(garbage=3,deflate=True,deflate_images=True,deflate_fonts=True,use_objstms=1,no_new_id=True) if compress else pdf.tobytes(garbage=1, deflate=True,no_new_id=True)
    except Problem:
        raise
    except Exception as exc:
        raise Problem("The pages could not be changed: " + str(exc), 422) from None


def known(source):
    """Every file this PDF is known by: as it was opened, as it has been changed here, and as it was saved."""
    return [source["sha256"], *source.get("known", [])]


def _remember(source, *digests):
    """The list of known files with these added. The first one, the file as it was first opened, is never dropped."""
    seen = [h for h in source.get("known", []) if h not in digests]
    seen += [h for h in digests if h]
    return seen[:1] + seen[1:][-(KNOWN - 1):] if len(seen) > KNOWN else seen


# --- moving what is recorded on the pages --------------------------------------------------------------------

def _apply(db, review, source, target, mapping, restore, actor, client, what):
    """Make target the file of a PDF source and carry what is recorded on its pages along.

    target is {sha256, pages, size} of a file in the store. mapping maps each page that stays, numbered as it was,
    to its number in target. The records on every other page are taken off and returned: markups and measurements
    whole, sheet scales, and the place of each comment pin, whose comment stays in the review off the sheet.
    restore holds records taken off by an earlier change, numbered as the pages of target, to put back.
    """
    doc = source["id"]
    # Page operations can renumber PDF objects. Carry the per-sheet bindings
    # with exactly the same mapping as the editable rows, including on undo.
    for old, new in mapping.items():
        if "native" in source["pages"][old - 1]:
            target["pages"][new - 1]["native"] = source["pages"][old - 1]["native"]
        delta=(target["pages"][new-1].get("rotation",0)-source["pages"][old-1].get("rotation",0))%360
        if delta:
            import page_geometry
            changed=page_geometry.turn_records(db,review,doc,old,delta)
            sheet=target["pages"][new-1]
            if sheet.get("native"):
                sheet["native"]=[[index,kind,mid,changed[mid][1] if mid in changed and changed[mid][0]==sig else sig]
                                 for index,kind,mid,sig in sheet["native"]]
    gone = [n for n in range(1, len(source["pages"]) + 1) if n not in mapping]
    taken = dict(markups=[], scales=[], pins=[])
    for n in gone:
        for r in db.execute("SELECT id,version,body FROM markups WHERE review=? AND doc=? AND page=?", (review, doc, n)).fetchall():
            taken["markups"].append(dict(id=r["id"], version=r["version"], page=n, body=json.loads(r["body"])))
        for r in db.execute("SELECT body FROM scales WHERE review=? AND doc=? AND page=?", (review, doc, n)).fetchall():
            taken["scales"].append(dict(page=n, body=json.loads(r["body"])))
        for r in db.execute("SELECT id,body FROM comments WHERE review=? AND json_extract(body,'$.doc')=? AND json_extract(body,'$.page')=?",
                            (review, doc, n)).fetchall():
            c = json.loads(r["body"])
            taken["pins"].append(dict(id=r["id"], page=n, x=c.get("x"), y=c.get("y")))
            db.execute("UPDATE comments SET body=? WHERE review=? AND id=?", (store.pack(dict(c, page=None, x=None, y=None)), review, r["id"]))
        db.execute("DELETE FROM markups WHERE review=? AND doc=? AND page=?", (review, doc, n))
        db.execute("DELETE FROM scales WHERE review=? AND doc=? AND page=?", (review, doc, n))
    # In two steps, so no page is given a number another page still holds.
    moved = {old: new for old, new in mapping.items() if old != new}
    for old, new in moved.items():
        db.execute("UPDATE markups SET page=? WHERE review=? AND doc=? AND page=?", (-new, review, doc, old))
        db.execute("UPDATE scales SET page=? WHERE review=? AND doc=? AND page=?", (-new, review, doc, old))
        db.execute("UPDATE scales SET body=json_set(body,'$.from_page',?) WHERE review=? AND doc=? AND json_extract(body,'$.from_page')=?", (-new, review, doc, old))
        db.execute("UPDATE comments SET body=json_set(body,'$.page',?) WHERE review=? AND json_extract(body,'$.doc')=? AND json_extract(body,'$.page')=?",
                   (-new, review, doc, old))
    if moved:
        db.execute("UPDATE markups SET page=-page,body=json_set(body,'$.page',-page) WHERE review=? AND doc=? AND page<0", (review, doc))
        db.execute("UPDATE scales SET page=-page WHERE review=? AND doc=? AND page<0", (review, doc))
        db.execute("UPDATE scales SET body=json_set(body,'$.from_page',-json_extract(body,'$.from_page')) WHERE review=? AND doc=? AND json_extract(body,'$.from_page')<0",
                   (review, doc))
        db.execute("UPDATE comments SET body=json_set(body,'$.page',-json_extract(body,'$.page')) WHERE review=? AND json_extract(body,'$.doc')=? AND json_extract(body,'$.page')<0",
                   (review, doc))
    put = dict(markups=0, scales=0, pins=0)
    for m in (restore or {}).get("markups", []):
        if db.execute("SELECT 1 FROM markups WHERE review=? AND id=?", (review, m["id"])).fetchone():
            continue                                   # its ID was given to another markup in the meantime
        db.execute("INSERT INTO markups VALUES(?,?,?,?,?,?)", (review, m["id"], m["version"] + 1, doc, m["page"], store.pack(dict(m["body"], doc=doc, page=m["page"]))))
        put["markups"] += 1
    for s in (restore or {}).get("scales", []):
        put["scales"] += db.execute("INSERT OR IGNORE INTO scales VALUES(?,?,?,?)", (review, doc, s["page"], store.pack(s["body"]))).rowcount
    for pin in (restore or {}).get("pins", []):
        cid = store.comment_id(db, review, pin["id"])
        row = db.execute("SELECT body FROM comments WHERE review=? AND id=?", (review, cid)).fetchone()
        if not row:
            continue
        c = json.loads(row[0])
        if c.get("doc") != doc or c.get("page") is not None:
            continue                                   # it was given another place in the meantime
        db.execute("UPDATE comments SET body=? WHERE review=? AND id=?", (store.pack(dict(c, page=pin["page"], x=pin["x"], y=pin["y"])), review, cid))
        put["pins"] += 1
    source.setdefault("original",dict(sha256=source["sha256"],size=source["size"]))
    body = dict(source, sha256=target["sha256"], pages=target["pages"], size=target["size"], known=_remember(source, source["sha256"], target["sha256"]))
    db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(body), review, doc))
    counts = {k: len(v) for k, v in taken.items()}
    store.event(db, actor, client, review, doc, "source.pages", dict(what, doc=doc, pages=len(target["pages"]), moved=len(moved),
                                                                      removed=counts, restored=put, sha256=target["sha256"]))
    return taken, put, body


def retain_legacy_original(db, review, source):
    """Pin the oldest recoverable PDF before pre-Studio Undo history can expire.

    Known save names and hashes may include unrelated output copies. Follow
    only the applied edits of this source, anchored at its current revision.
    The pre-upgrade snapshot has already verified the underlying files.
    """
    if not source["pages"] or "original" in source:
        return
    current = (source["sha256"], source["size"])
    rows = db.execute("""SELECT json_extract(body,'$.before.sha256'), json_extract(body,'$.before.size'),
                                json_extract(body,'$.after.sha256'), json_extract(body,'$.after.size')
                         FROM page_edits WHERE review=? AND doc=? AND state='done' ORDER BY seq DESC""",
                      (review, source["id"]))
    first = None
    for digest, size, after, length in rows:
        if ((after, length) != current or not isinstance(digest, str) or not SHA256.fullmatch(digest)
                or type(size) is not int or size < 0):
            raise Problem("The saved page history does not match its PDF. Restore a verified backup before upgrading.", 409)
        current = first = (digest, size)
    if first is not None:
        source["original"] = dict(sha256=first[0], size=first[1])
        db.execute("UPDATE sources SET body=? WHERE review=? AND id=?",
                   (store.pack(source), review, source["id"]))


def _history(db, review, doc):
    return db.execute("SELECT seq,state,body FROM page_edits WHERE review=? AND doc=? ORDER BY seq", (review, doc)).fetchall()


def _next_undo(rows):
    return next((r for r in reversed(rows) if r["state"] == "done"), None)


def _next_redo(rows):
    last = max((r["seq"] for r in rows if r["state"] == "done"), default=0)
    return next((r for r in rows if r["state"] == "undone" and r["seq"] > last), None)


def _release(db, rows):
    """Forget history entries. Their files are named for deletion; they go once nothing else uses them."""
    for r in rows:
        body = json.loads(r["body"])
        for side in ("before", "after"):
            db.execute("INSERT OR IGNORE INTO removed_files VALUES(?)", (body[side]["sha256"],))
        db.execute("DELETE FROM page_edits WHERE seq=?", (r["seq"],))


def forget(db, review, doc=None):
    """Forget the page history of a review, or of one of its sources, which is being deleted."""
    sql, args = "SELECT seq,body FROM page_edits WHERE review=?", [review]
    if doc is not None:
        sql += " AND doc=?"; args.append(doc)
    _release(db, db.execute(sql, args).fetchall())


def _record(db, review, doc, entry):
    entry["annotation_version"] = store.DATA_VERSION
    # A new change ends the ones that were undone: they can no longer be made again.
    _release(db, db.execute("SELECT seq,body FROM page_edits WHERE review=? AND doc=? AND state='undone'", (review, doc)).fetchall())
    seq = db.execute("INSERT INTO page_edits(review,doc,state,body) VALUES(?,?,'done',?)", (review, doc, store.pack(entry))).lastrowid
    _release(db, db.execute("SELECT seq,body FROM page_edits WHERE review=? AND doc=? ORDER BY seq DESC LIMIT -1 OFFSET ?", (review, doc, HISTORY)).fetchall())
    return seq


def _summary(entry):
    return dict(edit=entry["seq"], action=entry["action"], text=entry["text"])


def _state(db, review, source):
    rows = _history(db, review, source["id"])
    undo, redo = _next_undo(rows), _next_redo(rows)
    info = lambda r: dict(edit=r["seq"], **{k: json.loads(r["body"])[k] for k in ("action", "text")}) if r else None
    return dict(undo=info(undo), redo=info(redo))


def _result(db, review, source, **extra):
    return dict(id=source["id"], name=source["name"], label=source.get("label", source["name"]), sha256=source["sha256"],
                count=len(source["pages"]), pages=source["pages"], **_state(db, review, source), **extra)


# --- the operations ------------------------------------------------------------------------------------------

def listing(db, review, source):
    doc = source["id"]
    drawn = dict(db.execute("SELECT page,COUNT(*) FROM markups WHERE review=? AND doc=? GROUP BY page", (review, doc)).fetchall())
    pinned = dict(db.execute("""SELECT json_extract(body,'$.page'),COUNT(*) FROM comments WHERE review=? AND json_extract(body,'$.doc')=?
                                AND json_extract(body,'$.page') IS NOT NULL GROUP BY 1""", (review, doc)).fetchall())
    scaled = {r[0] for r in db.execute("SELECT page FROM scales WHERE review=? AND doc=?", (review, doc))}
    pages = [dict(page=n, w=round(g["w"], 2), h=round(g["h"], 2), rotation=g.get("rotation", 0), markups=drawn.get(n, 0), pins=pinned.get(n, 0), scale=n in scaled)
             for n, g in enumerate(source["pages"], 1)]
    return dict(_result(db, review, source), pages=pages)


def change(db, op, p, actor, client):
    review, doc = p["review"], store.key(p.get("id"))
    source = pdf_source(db, review, doc)
    if op == "pages_list":
        return listing(db, review, source)
    if op in ("pages_undo", "pages_redo"):
        return _step(db, op, p, source, actor, client)
    if source.get("signed"):raise Problem("This PDF contains a digital signature. Use an unsigned source for page editing.",409)
    count = len(source["pages"])
    raw = _bytes(source["sha256"])
    copies = None
    if op == "pages_order":
        order = _numbers(p.get("order"), count, "order")
        if len(order) != count:
            raise Problem(f"order must list every page of this PDF once, 1 to {count}. To take pages out, use pages_delete.")
        if order == list(range(1, count + 1)):
            return _result(db, review, source, changed=False)
        text = _moves(order)
        new = _rebuild(raw, lambda pdf, fitz: pdf.select([n - 1 for n in order]))
        mapping = {old: place for place, old in enumerate(order, 1)}
        what = dict(action="order", text=text, order=order)
    elif op == "pages_delete":
        chosen = sorted(_numbers(p.get("pages"), count, "pages"))
        if len(chosen) == count:
            raise Problem("A PDF keeps at least one page. To take the whole PDF away, " +
                          ("delete it with review_delete." if store.standalone(db, review) else "remove it from the review with source_remove."), 409)
        marks = ",".join("?" * len(chosen))
        drawn = db.execute(f"SELECT COUNT(*) FROM markups WHERE review=? AND doc=? AND page IN ({marks})", (review, doc, *chosen)).fetchone()[0]
        pinned = db.execute(f"SELECT COUNT(*) FROM comments WHERE review=? AND json_extract(body,'$.doc')=? AND json_extract(body,'$.page') IN ({marks})",
                            (review, doc, *chosen)).fetchone()[0]
        if drawn and not store.said(p, "markups"):
            raise Problem(f"{_plural(drawn, 'markup or measurement is', 'markups and measurements are')} drawn on {_named(chosen)}. "
                          "Pass markups=true to delete " + ("it" if drawn == 1 else "them") + " with the pages. pages_undo puts everything back.", 409)
        if pinned and not store.said(p, "unpin"):
            raise Problem(f"{_plural(pinned, 'comment is', 'comments are')} pinned on {_named(chosen)}. Pass unpin=true to keep "
                          + ("it" if pinned == 1 else "them") + " in the review, off the sheet.", 409)
        store.said(p, "markups"); store.said(p, "unpin")
        keep = [n for n in range(1, count + 1) if n not in set(chosen)]
        new = _rebuild(raw, lambda pdf, fitz: pdf.select([n - 1 for n in keep]))
        mapping = {old: place for place, old in enumerate(keep, 1)}
        what = dict(action="delete", text="Deleted " + _named(chosen), pages_deleted=chosen)
    elif op == "pages_insert":
        at = p.get("at")
        if type(at) is not int or not 1 <= at <= count + 1:
            raise Problem(f"at must be a page number from 1 to {count + 1}: the new pages go before that page, and {count + 1} adds them at the end.")
        if "from_review" in p and "from_id" not in p:
            raise Problem("from_review names the review of from_id. Pass from_id too.")
        if ("content" in p) == ("from_id" in p):
            raise Problem("Give the pages to insert as base64 content, or name a PDF source of the workspace with from_id. Not both.")
        if "content" in p:
            try: other = base64.b64decode(p["content"], validate=True)
            except (ValueError, TypeError): raise Problem("Invalid base64 file content")
            if b"%PDF-" not in other[:1024]:
                raise Problem((store.string(p.get("name", "The file"), "name", False, 250) or "The file") + " is not a PDF.")
            origin = Path(store.string(p.get("name") or "the file", "name", False, 250)).name or "the file"
            available = len(store.pdf_info(other)[0])
        else:
            home = store.key(p.get("from_review") or review)
            store.require_review(db, home)
            donor = pdf_source(db, home, store.key(p["from_id"]))
            other, origin, available = _bytes(donor["sha256"]), donor.get("label") or donor["name"], len(donor["pages"])
        pick = _numbers(p["pages"], available, "pages") if p.get("pages") is not None else list(range(1, available + 1))
        if "content" not in p:
            copies = _records(db, home, donor, pick)
        def insert(pdf, fitz):
            with fitz.open(stream=other, filetype="pdf") as donor_pdf:
                if donor_pdf.needs_pass:
                    raise Problem(origin + " is protected with a password, so its pages cannot be copied.")
                if pick != list(range(1, available + 1)):
                    donor_pdf.select([n - 1 for n in pick])
                import pdf_merge
                pdf_merge.insert(pdf, donor_pdf, at - 1, fitz)
        new = _rebuild(raw, insert)
        mapping = {old: old if old < at else old + len(pick) for old in range(1, count + 1)}
        where = "at the end" if at == count + 1 else f"before page {at}"
        what = dict(action="insert", text=f"Inserted {_plural(len(pick), 'page')} from {origin} {where}", at=at, added=len(pick))
    else:
        raise Problem("Unknown operation", 404)
    before = dict(sha256=source["sha256"], pages=source["pages"], size=source["size"])
    after = _keep(new)
    taken, _, body = _apply(db, review, source, after, mapping, None, actor, client, what)
    added = 0
    if copies:
        added = _copy(db, review, body, at, copies, actor, client)
    elif op == "pages_insert":
        import native_pdf
        added = native_pdf.intake(db, review, body, actor, client, range(at, at + len(pick)))
    entry = dict(action=what["action"], text=what["text"], before=before, after=after, map=sorted(mapping.items()), taken=taken)
    seq = _record(db, review, doc, entry)
    return _result(db, review, body, changed=True, edit=seq, text=what["text"], removed={k: len(v) for k, v in taken.items()}, copied=added,
                   map=sorted(mapping.items()))


def _moves(order):
    """A new order in words. The pages that moved are those outside the longest run that kept its order."""
    tails, ends, before = [], [], [None] * len(order)
    for i, n in enumerate(order):
        k = bisect.bisect_left(tails, n)
        if k == len(tails): tails.append(n); ends.append(i)
        else: tails[k] = n; ends[k] = i
        before[i] = ends[k - 1] if k else None
    stayed, i = set(), ends[-1]
    while i is not None:
        stayed.add(order[i]); i = before[i]
    moved = [n for n in order if n not in stayed]
    places = [order.index(n) + 1 for n in moved]
    if len(moved) == 1:
        return f"Moved page {moved[0]} to page {places[0]}"
    if moved == list(range(moved[0], moved[0] + len(moved))) and places == list(range(places[0], places[0] + len(places))):
        return f"Moved pages {page_words(moved)} to pages {page_words(places)}"
    return "Put the pages in a new order"


def _records(db, review, donor, pick):
    """The markups and scales of some pages, to copy with them."""
    out = []
    doc = donor["id"]
    for n in pick:
        marks = [(r["id"], json.loads(r["body"])) for r in db.execute("SELECT id,body FROM markups WHERE review=? AND doc=? AND page=? ORDER BY json_extract(body,'$.z'),rowid",
                                                           (review, doc, n))]
        scale = db.execute("SELECT body FROM scales WHERE review=? AND doc=? AND page=?", (review, doc, n)).fetchone()
        out.append(dict(markups=marks, native=donor["pages"][n - 1].get("native"), scale=json.loads(scale[0]) if scale else None))
    return out


def _copy(db, review, source, at, copies, actor, client):
    """Put copies of markups and scales on the pages that were just inserted. A copy is a new markup, linked to no comment."""
    import markups
    made = 0
    doc = source["id"]
    for offset, page in enumerate(copies):
        number = at + offset
        ids = {}
        for old_id, body in page["markups"]:
            while True:
                id = "MK-" + store.newkey()[:8].upper()
                if not db.execute("SELECT 1 FROM markups WHERE review=? AND id=?", (review, id)).fetchone(): break
            ids[old_id] = id
            body = dict(body, doc=doc, page=number, comment="")
            db.execute("INSERT INTO markups VALUES(?,?,?,?,?,?)", (review, id, 1, doc, number, store.pack(body)))
            store.event(db, actor, client, review, id, "markup.create", dict(markups._summary(body), after=body, copied=True))
            made += 1
        if page["native"]:
            # A source annotation deleted from the donor stays deleted even
            # when its old ID is still in use on another sheet.
            source["pages"][number - 1]["native"] = [
                [index, kind, ids.get(mid), baseline] for index, kind, mid, baseline in page["native"]]
        if page["scale"] is not None:
            db.execute("INSERT OR REPLACE INTO scales VALUES(?,?,?,?)", (review, doc, number, store.pack({k: v for k, v in page["scale"].items() if k != "from_page"})))
    if any(p["native"] for p in copies):
        db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(source), review, doc))
    return made


def _step(db, op, p, source, actor, client):
    review, doc = p["review"], source["id"]
    rows = _history(db, review, doc)
    undo = op == "pages_undo"
    row = _next_undo(rows) if undo else _next_redo(rows)
    if not row:
        raise Problem(f"There is no page change of this PDF to {'undo' if undo else 'redo'}.", 409)
    if p.get("edit") is not None:
        if type(p["edit"]) is not int: raise Problem("edit must be a whole number from pages_list.")
        if p["edit"] != row["seq"]:
            raise Problem(f"Edit {p['edit']} is not the page change that would be {'undone' if undo else 'made again'}: another page change came after it. Read pages_list again.", 409)
    entry = json.loads(row["body"])
    start, goal = ("after", "before") if undo else ("before", "after")
    if source["sha256"] != entry[start]["sha256"]:
        raise Problem("This PDF changed after that page change, so it cannot be " + ("undone." if undo else "made again."), 409)
    if not store.blob_path(entry[goal]["sha256"]).exists():
        raise Problem("The version of this PDF that change needs is no longer stored, so it cannot be " + ("undone." if undo else "made again."), 409)
    mapping = {new: old for old, new in entry["map"]} if undo else dict(entry["map"])
    what = dict(action="undo" if undo else "redo", text=("Undid: " if undo else "Redid: ") + entry["text"], edit=row["seq"])
    taken, put, body = _apply(db, review, source, entry[goal], mapping, entry.get("taken") if undo else entry.get("back"), actor, client, what)
    if entry.get("annotation_version", 0) < 6:
        # Bind the previously removed pages only after restoring their
        # drawings. Both a live binding and a tombstone take precedence.
        restored = sorted(set(range(1, len(body["pages"]) + 1)) - set(mapping.values()))
        if restored:
            import native_pdf
            native_pdf.intake(db, review, body, actor, client, restored, upgrade=True)
        entry["annotation_version"] = store.DATA_VERSION
    entry["back" if undo else "taken"] = taken
    db.execute("UPDATE page_edits SET state=?,body=? WHERE seq=?", ("undone" if undo else "done", store.pack(entry), row["seq"]))
    return _result(db, review, body, changed=True, edit=row["seq"], text=what["text"], removed={k: len(v) for k, v in taken.items()}, restored=put,
                   map=sorted(mapping.items()))


# --- new files from the pages --------------------------------------------------------------------------------

def stem(name):
    return re.sub(r"\.pdf$", "", Path(name).name, flags=re.I) or "PDF"


def extract(p):
    """A new PDF of some pages, with the review's markups unless the caller leaves them out."""
    review, doc = store.key(p.get("review")), store.key(p.get("id"))
    with store.connection() as db:
        store.require_review(db, review)
        source = pdf_source(db, review, doc)
    chosen = _numbers(p.get("pages"), len(source["pages"]), "pages")
    marked = store.said(p, "markups") if "markups" in p else True
    import markups
    mode=p.get("mode","current" if marked else "clean")
    if "markups" in p and "mode" in p and (mode=="current")!=marked:raise Problem("Choose mode or markups, not conflicting values.")
    _, raw, counts = markups.export_pdf(review, doc, pages=chosen, mode=mode, pins=store.said(p,"pins"))
    name = f"{stem(source['name'])} - {_named(chosen) if len(chosen) <= 12 else _plural(len(chosen), 'page')}.pdf"
    return dict(name=name, content=base64.b64encode(raw).decode(), pages=chosen, size=len(raw), markups=counts["markups"], pins=counts["pins"], mode=mode)


def parse_pages(text, count):
    """Page numbers written as 1,3-5 in a link."""
    out = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part: continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m: raise Problem("Write pages as numbers and ranges, such as 1,3-5.")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a > b or b > count or a < 1: raise Problem(f"Pages {part} are not all in this PDF, which has {_plural(count, 'page')}.")
        out.extend(range(a, b + 1))
    if not out: raise Problem("Name the pages, such as 1,3-5.")
    return out


# --- saving to a file on this computer -----------------------------------------------------------------------

def _digest_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()


def _write(target, raw):
    """Write a file whole or not at all: into a new file beside it, which then takes its place."""
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix="~" + target.stem[:40] + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException as exc:
        try: os.unlink(tmp)
        except OSError: pass
        if isinstance(exc, PermissionError):
            raise Problem(f"{target.name} could not be saved. It may be open in another program, or the folder may not allow changes. "
                          "Close it there and save again, or save it under another name.", 409) from None
        if isinstance(exc, OSError):
            raise Problem(f"{target.name} could not be saved: {exc.strerror or exc}", 409) from None
        raise


def _renamed(db, review, source, name):
    """A PDF opened on its own is called after its file. Saved under a new name, it is called by that name, unless it was given a name of its own."""
    if not store.standalone(db, review) or name == source["name"]:
        return source
    label = name if source.get("label") in (None, source["name"]) else source["label"]
    row = db.execute("SELECT name FROM reviews WHERE id=?", (review,)).fetchone()
    if row and row["name"] == source["name"]:
        db.execute("UPDATE reviews SET name=? WHERE id=?", (name, review))
    return dict(source, name=name, label=label)


def save(p, actor, client):
    """Save the PDF with its markups over the file it came from, or as a new file."""
    review, doc = store.key(p.get("review")), store.key(p.get("id"))
    with store.connection() as db:
        store.require_review(db, review)
        source = pdf_source(db, review, doc)
    replace = store.said(p, "replace")
    if p.get("path") is not None:
        target = Path(store.string(p["path"], "path", True, 1000)).expanduser()
        if not target.is_absolute():
            raise Problem("path must be a full path, such as C:\\Plans\\Sheet 3.pdf.")
        if target.suffix.lower() != ".pdf":
            raise Problem("path must end in .pdf.")
        if not target.parent.is_dir():
            raise Problem(f"The folder {target.parent} was not found.", 404)
        if target.is_dir():
            raise Problem(f"{target} is a folder. Name the file to save, ending in .pdf.")
        if target.exists() and not replace:
            raise Problem(f"{target.name} is already in {target.parent}. Pass replace=true to replace it.", 409)
    else:
        if not source.get("path"):
            raise Problem("MarkZeroPDF does not know which file on this computer this PDF came from, so there is nothing to save over. "
                          "Save it as a file with path.", 409)
        target = Path(source["path"])
        if not target.parent.is_dir():
            raise Problem(f"The folder this PDF came from, {target.parent}, is not there any more. Save it somewhere else with path.", 409)
        if target.exists() and not replace and _digest_of(target) not in known(source):
            raise Problem(f"{target.name} was changed by another program after MarkZeroPDF opened or saved it. Saving now would replace those "
                          "changes. Pass replace=true to replace it anyway, or save it under another name with path.", 409)
    if target.exists():
        # Inspect the actual destination, including Save As and explicit
        # replace. Do not assume the current document owns that path.
        import native_pdf
        engine=_fitz()
        try:
            with store.PDF_LOCK,engine.open(target,filetype="pdf") as existing:
                if existing.needs_pass or native_pdf.signed(existing):
                    raise Problem("The destination is protected or digitally signed. Save a separate review copy under another name.",409)
        except (RuntimeError,ValueError,engine.FileDataError):
            if not replace:raise Problem("The destination could not be checked. Save under a new name instead.",409) from None
    import markups
    with store.connection() as db, store.share_transaction(db):
        revision=store.document_revision(db,review,doc)
        _, raw, counts = markups.export_pdf(review, doc)
    _write(target, raw)
    digest = hashlib.sha256(raw).hexdigest()
    with store.connection(True) as db:
        source = pdf_source(db, review, doc)          # read again: it may have changed while the file was written
        body = dict(_renamed(db, review, source, target.name), known=_remember(source, digest), path=str(target), saved_revision=revision,
                    save_receipt=dict(name=target.name,at=store.now(),method="file"))
        db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(body), review, doc))
        store.event(db, actor, client, review, doc, "pdf.save", dict(doc=doc, name=target.name, folder=str(target.parent), size=len(raw), markups=counts["markups"]))
    return dict(id=doc, path=str(target), name=target.name, size=len(raw), sha256=digest, markups=counts["markups"])


def saved(db, p, actor, client):
    review, doc = p["review"], store.key(p.get("id"))
    source = pdf_source(db, review, doc)
    digest = p.get("sha256")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise Problem("sha256 must be the SHA-256 of the saved file, as 64 lowercase hex digits.")
    name = Path(store.string(p.get("name") or "", "name", False, 250)).name
    if name and not name.lower().endswith(".pdf"):
        raise Problem("name must be the name of the saved PDF, ending in .pdf.")
    moved = store.said(p, "save_as") if "save_as" in p else False
    if moved and not name:
        raise Problem("save_as needs name, the name of the file the PDF was saved as.")
    body = dict(_renamed(db, review, source, name) if moved else source, known=_remember(source, digest))
    if p.get("expected") is not None:
        if not isinstance(p["expected"],str) or not SHA256.fullmatch(p["expected"]):
            raise Problem("Use the document revision returned with the exported file.")
        body["saved_revision"]=p["expected"]
        body["save_receipt"]=dict(name=name or body["name"],at=store.now(),method="device")
    elif moved:
        # An old client can report Save As without proving the revision.
        body.pop("saved_revision",None)
        body.pop("save_receipt",None)
    if moved:
        body.pop("path", None)                       # the caller keeps the new file's place; this service no longer knows it
    db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(body), review, doc))
    store.event(db, actor, client, review, doc, "pdf.save", dict(doc=doc, name=name, sha256=digest, save_as=moved))
    return dict(id=doc, name=body["name"], label=body.get("label", body["name"]), sha256=digest, path=body.get("path"))
