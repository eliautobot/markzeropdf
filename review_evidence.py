"""Review-scoped evidence access shared by the dashboard agent and external agents."""
import base64
import contextlib
from email import policy
from email.parser import BytesParser
import json
from pathlib import Path

import store
import portfolio
import markups as sheet_markups
import markup_pdf
from store import Problem


def find_text(review, id, query, page=None):
    """Locate printed words on a PDF source so pins and markups can be placed on them exactly."""
    source = store.execute("source_get", dict(review=review, id=id))
    if not source["pages"]:
        raise Problem("Text search works on PDF sources.")
    total = len(source["pages"])
    if page is not None and (type(page) is not int or not 1 <= page <= total):
        raise Problem("Page outside this source")
    found, more = sheet_markups.find(source, query, page or 1, page or total, 200)
    rows = [dict(page=number, box=[min(q[0::2]), min(q[1::2]), max(q[0::2]), max(q[1::2])], quad=q) for number, q in found]
    result = dict(source=id, query=query, matches=rows)
    if more:
        result["truncated"] = "Showing the first 200 matches. Narrow the text or choose a page."
    if not rows:
        result["note"] = "No selectable text matched. Sheets plotted from CAD often store lettering as linework; read the page image instead."
    return result


def context(review, id, token="", actor="", client="api"):
    with store.connection(store.receipt_possible(actor,client,token)) as db:
        store.require_review(db, review)
        id = store.comment_id(db, review, id)
        comment = dict(store.fetch(db, review, id), id=id)
        receive = store.worker_reader(db,review,id,actor,client,token)
        names = db.execute(
            "SELECT p.name,r.name,p.id FROM reviews r LEFT JOIN projects p ON p.id=r.project WHERE r.id=?", (review,)).fetchone()
        sources = []
        for row in db.execute("SELECT body FROM sources WHERE review=? ORDER BY rowid", (review,)):
            src = json.loads(row[0])
            sources.append({**src, "pages": len(src["pages"])})
        chat = []
        while True:
            batch = store.thread(db, review, id, chat[-1]["seq"] if chat else 0, receive=receive, actor=actor, client=client)
            chat.extend(batch)
            if len(batch) < 250:
                break
        linked = []
        for target in comment["linked"]:
            try:
                linked.append(dict(store.fetch(db, review, target), id=store.comment_id(db, review, target)))
            except Problem as exc:
                if exc.status != 404:
                    raise
        return dict(project=names[0], review=review, review_name=names[1], comment=comment,
                    project_info=portfolio.details(db,"project",names[2])["details"] if names[2] else {},review_info=portfolio.details(db,"review",review)["details"],
                    chat=chat, sources=sources, linked=linked)


def page_read(review, id, page=1, offset=0, sheet="", crop=None, markups=True):
    source = store.execute("source_get", dict(review=review, id=id))
    if type(page) is not int or page < 1 or type(offset) is not int or offset < 0:
        raise Problem("Choose a positive page and a nonnegative offset.")
    if type(markups) is not bool:
        raise Problem("markups must be true or false.")
    path = store.blob_path(source["sha256"])
    suffix = Path(source["name"]).suffix.lower()
    if suffix != ".pdf" and page != 1:
        raise Problem("Only PDFs have numbered pages. Use offset and sheet for a workbook.")
    result = dict(source=id, name=source["name"], sha256=source["sha256"], page=page)
    if suffix in (".pdf", ".png", ".jpg", ".jpeg"):
        try:
            import pymupdf as fitz
        except ImportError:
            raise Problem("Reading sheets requires PyMuPDF. Run python -m pip install -r requirements.txt", 422)
        drawn = {}
        if suffix == ".pdf" and markups:
            # The reader sees the sheet as the reviewer does: the team's markups are drawn on a copy in memory.
            with store.connection() as db:
                drawn = sheet_markups.page_entries(db, review, id, page)
                listing = sheet_markups.describe(db, review, id, page)
            if listing:
                result["markups"] = listing
        with store.PDF_LOCK, fitz.open(path, filetype=suffix[1:]) as doc:
            if page > len(doc):
                raise Problem("Page outside this source")
            if drawn:
                markup_pdf.mark(doc, drawn, sheet_markups.image_bytes)
            p = doc[page-1]
            rect = p.rect
            if crop is not None:
                if (not isinstance(crop, list) or len(crop) != 4 or
                    any(type(n) not in (int, float) or not 0 <= n <= 1 for n in crop) or
                    crop[0] >= crop[2] or crop[1] >= crop[3]):
                    raise Problem("Use an ordered normalized crop [left,top,right,bottom]")
                rect = fitz.Rect(crop[0]*rect.width,crop[1]*rect.height,crop[2]*rect.width,crop[3]*rect.height)
            scale = min(5, 1600/max(rect.width, rect.height))
            pix = p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=rect, alpha=False, annots=True)
            result["image"] = "data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=85)).decode()
            content = p.get_text() + "\n" + "\n".join(a.info.get("content","") for a in (p.annots() or []))
    elif suffix == ".xlsx":
        import openpyxl
        with path.open("rb") as f, contextlib.closing(openpyxl.load_workbook(f, read_only=True, data_only=True)) as wb:
            if sheet and sheet not in wb.sheetnames:
                raise Problem("Unknown worksheet")
            ws = wb[sheet] if sheet else wb.active
            rows = []
            for row in ws.iter_rows(min_row=offset+1, max_col=min(ws.max_column or 80, 80), values_only=True):
                rows.append([str(x)[:1200] if x is not None else "" for x in row])
                if len(rows) == 21:
                    break
            return dict(result, sheets=wb.sheetnames, sheet=ws.title, first_row=offset+1,
                        rows=rows[:20], next_offset=offset+20 if len(rows)>20 else None)
    elif suffix == ".eml":
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        part = msg.get_body(preferencelist=("plain", "html"))
        content = str(msg["Subject"]) + "\n" + (str(part.get_content()) if part else "")
    elif suffix in (".txt", ".md", ".csv", ".json"):
        content = path.read_text(encoding="utf-8-sig", errors="replace")
    else:
        raise Problem("This source format requires a desktop reviewer.", 422)
    result.update(text=content[offset:offset+12000], next_offset=offset+12000 if len(content)>offset+12000 else None)
    return result

