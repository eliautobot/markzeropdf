"""Imported layers, public PDF threads, tombstones and older workspaces."""
import base64
import json
import unittest

import pymupdf as fitz
import markups
import native_pdf
import store
from test_markups import Workspace


def fixture():
    with fitz.open() as pdf:
        page = pdf.new_page()
        groups = [pdf.add_ocg("Engineering"), pdf.add_ocg("Obsolete", on=False), pdf.add_ocg("Approved")]
        pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties/D/Locked", f"[{groups[2]} 0 R]")
        for i, note in enumerate(["Clearance", "Hidden note", "No changes", "Store materials", "Remove me"]):
            y = 125 + 85 * i
            mark = page.add_rect_annot((60, y, 180, y + 55))
            mark.set_info(content=note, title="Desk")
            if i < 3:
                mark.set_oc(groups[i])
            mark.update()
            if i == 0:
                reply = page.add_text_annot((66, y), "Move pipe 2 ft left")
                reply.set_info(title="Plumbing")
                reply.set_irt_xref(mark.xref)
                reply.update()
                followup = page.add_text_annot((68, y), "Checked against addendum")
                followup.set_irt_xref(reply.xref)
                followup.update()
                hidden = page.add_text_annot((68, y), "Hidden response")
                hidden.set_flags(fitz.PDF_ANNOT_IS_HIDDEN)
                hidden.set_irt_xref(mark.xref)
                hidden.update()
        pdf.new_page()
        return pdf.tobytes()


def content(raw):
    return base64.b64encode(raw).decode()


class Layers(Workspace):
    def opened(self, raw):
        result = self.write("pdf_open", name="Layered.pdf", content=content(raw))
        return result["review"], result["source"]

    def assert_layers(self, review):
        rows = self.write("review_items", review=review)["items"]
        data = {r["title"]: r for r in rows}
        self.assertNotIn("Hidden note", data)
        self.assertEqual(data["No changes"]["kind"], "retained")
        self.assertEqual(data["No changes"]["reason"], "Locked PDF layer")
        self.assertEqual(data["No changes"]["layer"], "Approved")
        row = data["Clearance"]
        self.assertEqual(row["kind"], "item")
        self.assertEqual(row["layer"], "Engineering")
        self.assertEqual([v["depth"] for v in row["replies"]], [1, 2])
        self.assertEqual(row["replies"][0]["author"], "Plumbing")
        for query in ("Addendum", "ENGINEERING", "plumbing"):
            self.assertEqual(self.write("review_items", review=review, query=query)["items"], [row])
        return row

    def test_layers_replies_and_edit(self):
        raw = fixture()
        r, d = self.opened(raw)
        self.assertNotIn("Hidden", repr(store.pdf_info(raw, with_comments=True)[1]))
        m = self.assert_layers(r)
        self.assertEqual(len(self.write("markups_list", review=r)), 3)
        self.write("markup_update", review=r, id=m["id"], version=m["version"],
                   changes=dict(rect=[.22, .39, .45, .55], color="green"))
        self.assert_layers(r)
        result = markups.export_pdf(r, d)[1]
        with fitz.open(stream=result, filetype="pdf") as pdf:
            page = pdf[0]
            rows = {a.info["content"]: a for a in page.annots()}
            self.assertEqual(len(rows), 8)
            ref = rows["Clearance"].get_oc()
            self.assertEqual(pdf.get_ocgs()[ref]["name"], "Engineering")
            self.assertEqual(rows["Move pipe 2 ft left"].irt_xref, rows["Clearance"].xref)
            self.assertEqual(rows["Checked against addendum"].irt_xref, rows["Move pipe 2 ft left"].xref)
        self.assert_layers(self.opened(result)[0])

    def test_page_merge_preserves_thread_and_visibility(self):
        self.write("pages_insert", review="R", id="PLANS", at=1, content=content(fixture()))
        self.assert_layers("R")
        self.write("pages_undo", review="R", id="PLANS")
        self.write("pages_redo", review="R", id="PLANS")
        self.assert_layers("R")
        self.assert_layers(self.opened(markups.export_pdf("R", "PLANS")[1])[0])

    def simulate_version_five(self, r, d):
        with store.connection(write=True) as db:
            doc = store.source(db, r, d)
            sheet = doc["pages"][0]
            available = []
            for binding in sheet["native"]:
                idx, kind, mid, _ = binding
                if idx == 0:  # v5 left layers in the base PDF
                    db.execute("DELETE FROM markups WHERE review=? AND id=?", (r, mid))
                    continue
                if idx == 4:  # deliberate user deletion: keep the tombstone
                    db.execute("DELETE FROM markups WHERE review=? AND id=?", (r, mid))
                else:
                    drawing = json.loads(db.execute("SELECT body FROM markups WHERE review=? AND id=?", (r, mid)).fetchone()[0])
                    del drawing["pdf_note"]
                    binding[3] = native_pdf.signature(drawing)
                    drawing["rect"] = [.3,.4,.6,.7]  # previous edit must survive
                    db.execute("UPDATE markups SET body=? WHERE review=? AND id=?", (store.pack(drawing),r,mid))
                available.append(binding)
            sheet["native"] = available
            db.execute("UPDATE sources SET body=? WHERE review=? AND id=?", (store.pack(doc), r, d))
            db.execute("PRAGMA user_version=5")

    def test_v5_enrichment_and_no_resurrection(self):
        r, d = self.opened(fixture())
        self.simulate_version_five(r, d)
        with store.connection() as db:
            markups.upgrade(db)
            markups.upgrade(db)
        self.assert_layers(r)
        live = self.write("markups_list", review=r)
        self.assertEqual(len(live), 2)
        previous, = [m for m in live if m["pdf_note"] == "Store materials"]
        self.assertEqual(previous["rect"], [.3,.4,.6,.7])
        with fitz.open(stream=markups.export_pdf(r, d)[1], filetype="pdf") as pdf:
            page=pdf[0]
            drawings={a.info["content"]:a for a in page.annots()}
            self.assertNotIn("Remove me", drawings)
            self.assertAlmostEqual(drawings["Store materials"].rect.x0 / page.rect.width, .3, delta=.005)
