"""Open another editor's PDF, edit the annotations, and hand it back as ordinary PDF objects."""
import base64
import hashlib

import pymupdf as fitz

import markups
import store
from test_markups import Workspace


def encoded(data):
    return base64.b64encode(data).decode()


def reviewed_sheet():
    """Created directly with a PDF library, without the MarkZeroPDF writer or any app metadata."""
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=800)
        page.insert_text((30, 30), "Review copy")
        square = page.add_rect_annot((60, 60, 180, 140))
        square.set_info(title="Civil", content="Keep this note")
        square.set_colors(stroke=(0, 0, 1), fill=(0, 1, 0))
        square.set_border(width=2, dashes=[4, 2])
        square.update(opacity=.6)
        page.add_circle_annot((220, 60, 350, 150))
        page.add_line_annot((40, 210), (160, 210))
        arrow = page.add_line_annot((240, 210), (400, 240))
        arrow.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
        arrow.update()
        page.add_polyline_annot([(50, 300), (90, 330), (180, 310)])
        page.add_polygon_annot([(240, 300), (310, 310), (280, 350)])
        page.add_freetext_annot((40, 380, 240, 430), "Revise this dimension", fontsize=12)
        page.add_freetext_annot((380, 350, 570, 400), "Check grade",
                                callout=[(300, 450), (360, 390), (380, 370)])
        page.add_ink_annot([[(365, 510), (390, 550), (410, 500)], [(420, 520), (430, 550)]])
        page.add_highlight_annot([fitz.Rect(40, 600, 170, 620), fitz.Rect(40, 630, 120, 650)])
        return pdf.tobytes()


class NativeAnnotations(Workspace):
    def opened(self, raw):
        opened = self.write("pdf_open", name="reviewed.pdf", content=encoded(raw))
        return opened["review"], opened["source"]

    def drawn(self, review, doc, page=1):
        return self.write("markups_list", review=review, doc=doc, page=page, render=True)

    def test_open_creates_editable_objects_not_comment_records_or_page_artwork(self):
        raw = reviewed_sheet()
        review, doc = self.opened(raw)
        rows = self.drawn(review, doc)
        self.assertCountEqual([m["type"] for m in rows],
                              ["rectangle", "ellipse", "line", "arrow", "polyline", "polygon",
                               "text", "callout", "pen", "highlight"])
        self.assertTrue(all(m["shapes"] for m in rows))
        kinds = {m["type"]: m for m in rows}
        box = kinds["rectangle"]
        self.assertEqual((box["color"], box["fill"], box["width"], box["dashed"]),
                         ("#0000ff", "#00ff00", 2, True))
        self.assertAlmostEqual(box["opacity"], .6, places=3)
        self.assertEqual(kinds["text"]["text"], "Revise this dimension")
        self.assertEqual(kinds["callout"]["tips"], [[.5, .5625]])
        self.assertEqual([len(path) for path in kinds["pen"]["paths"]], [3, 2])
        self.assertEqual(len(kinds["highlight"]["quads"]), 2)
        self.assertEqual(self.write("comments_list", review=review), [])
        self.assertEqual(self.opened(raw), (review, doc))
        self.assertEqual([m["id"] for m in self.drawn(review, doc)], [m["id"] for m in rows])

    def test_edit_move_delete_export_and_open_in_a_fresh_review(self):
        raw = reviewed_sheet()
        source = self.write("source_add", review="R", id="OLD", name="plans.pdf", content=encoded(raw))
        rows = {m["type"]: m for m in self.drawn("R", "OLD")}
        moved = self.change(rows["rectangle"], rect=[.4, .5, .6, .7], color="#ff0000")
        self.assertEqual(moved["rect"], [.4, .5, .6, .7])
        self.change(rows["text"], text="Revised by reviewer")
        circle = rows["ellipse"]
        self.write("markup_delete", review="R", id=circle["id"], version=circle["version"])
        _, result, _ = markups.export_pdf("R", "OLD")
        with fitz.open(stream=result, filetype="pdf") as pdf:
            page = pdf[0]
            annotations = list(page.annots())
            self.assertCountEqual([a.type[1] for a in annotations],
                                  ["Square", "Line", "Line", "PolyLine", "Polygon", "FreeText", "FreeText", "Ink", "Highlight"])
            square, = [a for a in annotations if a.type[1] == "Square"]
            self.assertEqual((square.info["title"], square.info["content"]), ("Civil", "Keep this note"))
            self.assertEqual(list(square.colors["stroke"]), [1, 0, 0])
            self.assertAlmostEqual((square.rect.x0 + square.rect.x1) / 2, 300, delta=.1)
            self.assertAlmostEqual((square.rect.y0 + square.rect.y1) / 2, 480, delta=.1)
            self.assertCountEqual([a.info["content"] for a in annotations if a.type[1] == "FreeText"],
                                  ["Revised by reviewer", "Check grade"])
        reopened = self.drawn(*self.opened(result))
        self.assertEqual(len(reopened), 9)
        self.assertEqual([m["text"] for m in reopened if m["type"] == "text"], ["Revised by reviewer"])
        self.assertEqual(source["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(store.blob_path(source["sha256"]).read_bytes(), raw)

    def test_import_and_move_an_arrow_on_a_cropped_rotated_sheet(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=720, height=900)
            page.set_cropbox(fitz.Rect(40, 80, 640, 880))
            arrow = page.add_line_annot((60, 160), (480, 640))
            arrow.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
            arrow.update()
            page.set_rotation(90)
            raw = pdf.tobytes()
        review, doc = self.opened(raw)
        row, = self.drawn(review, doc)
        self.assertEqual((row["type"], row["points"]), ("arrow", [[.8, .1], [.2, .8]]))
        self.write("markup_update", review=review, id=row["id"], version=row["version"],
                   changes=dict(points=[[.75, .2], [.25, .9]]))
        with fitz.open(stream=markups.export_pdf(review, doc)[1], filetype="pdf") as pdf:
            page = pdf[0]
            line, = page.annots()
            self.assertEqual(line.type[1], "Line")
            self.assertEqual(line.vertices, [(120, 200), (540, 600)])
            self.assertEqual(line.line_ends[1], fitz.PDF_ANNOT_LE_CLOSED_ARROW)

    def test_locked_and_unsupported_annotations_survive_deleting_the_only_editable_object(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            protected = page.add_rect_annot((90, 200, 150, 260))
            protected.set_info(content="Protected")
            protected.set_flags(protected.flags | fitz.PDF_ANNOT_IS_LOCKED)
            page.add_file_annot((80, 310), b"Attached bytes", "evidence.txt")
            page.add_circle_annot((90, 400, 160, 460))
            raw = pdf.tobytes()
        review, doc = self.opened(raw)
        circle, = self.drawn(review, doc)
        self.assertEqual(circle["type"], "ellipse")
        self.write("markup_delete", review=review, id=circle["id"], version=circle["version"])
        self.assertEqual(self.drawn(*self.opened(raw)), [], "reopening must not resurrect deletions")
        with fitz.open(stream=markups.export_pdf(review, doc)[1], filetype="pdf") as pdf:
            page = pdf[0]
            annotations = list(page.annots())
            self.assertCountEqual([a.type[1] for a in annotations], ["Square", "FileAttachment"])
            protected, = [a for a in annotations if a.type[1] == "Square"]
            self.assertTrue(protected.flags & fitz.PDF_ANNOT_IS_LOCKED)
            self.assertEqual(protected.info["content"], "Protected")
            attachment, = [a for a in annotations if a.type[1] == "FileAttachment"]
            self.assertEqual(attachment.get_file(), b"Attached bytes")

    def test_another_pdf_editor_can_change_a_markzeropdf_annotation(self):
        self.mark(type="text", text="Draft", rect=[.1, .2, .4, .3])
        with fitz.open(stream=markups.export_pdf("R", "PLANS")[1], filetype="pdf") as pdf:
            page = pdf[0]
            box, = page.annots()
            self.assertEqual(box.type[1], "FreeText")
            box.set_info(content="Edited outside the app")
            box.update()
            modified = pdf.tobytes(garbage=3)
        row, = self.drawn(*self.opened(modified))
        self.assertEqual((row["type"], row["text"]), ("text", "Edited outside the app"))

    def test_notes_text_styles_and_custom_stamps_keep_their_pdf_types(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.add_text_annot((50, 50), "Note from outside")
            page.add_underline_annot((35, 210, 170, 230))
            page.add_strikeout_annot((35, 240, 170, 260))
            page.add_squiggly_annot((35, 270, 170, 290))
            stamp = page.add_stamp_annot((80, 300, 230, 365))
            art = stamp._getAP()
            raw = pdf.tobytes()
        self.write("source_add", review="R", id="OTHER", name="mixed.pdf", content=encoded(raw))
        rows = self.drawn("R", "OTHER")
        self.assertCountEqual([m.get("variant", m["type"]) for m in rows],
                              ["Text", "Underline", "StrikeOut", "Squiggly", "image"])
        for row in rows:
            if row["type"] == "text":
                self.change(row, text="Updated note")
            elif row["type"] == "image":
                self.change(row, rect=[.4, .2, .7, .35])
            else:
                self.change(row, color="#0000ff")
        with fitz.open(stream=markups.export_pdf("R", "OTHER")[1], filetype="pdf") as pdf:
            page = pdf[0]
            items = {a.type[1]: a for a in page.annots()}
            self.assertEqual(items["Text"].info["content"], "Updated note")
            for kind in ("Underline", "StrikeOut", "Squiggly"):
                self.assertEqual(items[kind].colors["stroke"], [0, 0, 1])
            self.assertEqual(items["Stamp"]._getAP(), art)
            self.assertGreater(items["Stamp"].rect.x0, 200)

    def test_insert_copy_reorder_undo_and_extract(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.add_rect_annot((80, 80, 160, 160))
            page.add_circle_annot((200, 80, 280, 160))
            raw = pdf.tobytes()
        src = dict(review="R", id="INS")
        self.write("source_add", **src, name="plans.pdf", content=encoded(raw))
        self.write("pages_insert", **src, at=2, content=encoded(raw))
        square, circle = self.drawn("R", "INS", 2)
        self.write("markup_delete", review="R", id=circle["id"], version=circle["version"])
        self.change(square, color="#ff0000")
        self.write("pages_insert", **src, at=3, from_id="INS", pages=[2])
        self.write("pages_order", **src, order=[3, 1, 2])
        self.write("pages_undo", **src)
        self.write("pages_redo", **src)
        with fitz.open(stream=markups.export_pdf("R", "INS", pages=[2, 3, 1])[1], filetype="pdf") as pdf:
            self.assertEqual([len(list(p.annots())) for p in pdf], [2, 1, 1])
            for n in (1, 2):
                page = pdf[n]
                self.assertEqual(page.first_annot.colors["stroke"], [1, 0, 0])

    def test_upgrade_once_no_resurrection_after_delete(self):
        import json
        self.write("source_add", review="R", id="LEGACY", name="old.pdf", content=encoded(reviewed_sheet()))
        with store.connection(True) as db:
            # A pre-update workspace has only the original PDF and ordinary page metadata.
            src = store.source(db, "R", "LEGACY")
            src["pages"][0].pop("native")
            db.execute("UPDATE sources SET body=? WHERE review='R' AND id='LEGACY'", (json.dumps(src),))
            db.execute("DELETE FROM markups WHERE review='R' AND doc='LEGACY'")
            db.execute("PRAGMA user_version=4")
        store.initialize()
        rows = self.drawn("R", "LEGACY")
        self.assertEqual(len(rows), 10)
        self.write("markup_delete", review="R", id=rows[0]["id"], version=rows[0]["version"])
        store.initialize()
        self.assertEqual(len(self.drawn("R", "LEGACY")), 9)
        with fitz.open(stream=markups.export_pdf("R", "LEGACY")[1], filetype="pdf") as pdf:
            self.assertEqual(len(list(pdf[0].annots())), 9)

    def test_cloud_on_fractional_user_unit_page(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=400, height=500)
            cloud = page.add_polygon_annot([(40, 50), (240, 100), (240, 300), (60, 350)])
            pdf.xref_set_key(cloud.xref, "BE", "<</S /C /I 1>>")
            pdf.xref_set_key(cloud.xref, "BS", "<</W 2 /S /S>>")
            pdf.xref_set_key(page.xref, "UserUnit", "1.5")
            raw = pdf.tobytes()
        self.write("source_add", review="R", id="CLOUD", name="cloud.pdf", content=encoded(raw))
        row, = self.drawn("R", "CLOUD")
        self.assertEqual((row["variant"], row["points"][0], row["width"]), ("PolygonCloud", [.1, .1], 3))
        self.change(row, points=[[.2, .2], [.7, .3], [.7, .7], [.25, .8]])
        out = markups.export_pdf("R", "CLOUD")[1]
        with fitz.open(stream=out, filetype="pdf") as pdf:
            page = pdf[0]
            cloud, = page.annots()
            self.assertEqual(pdf.xref_get_key(cloud.xref, "BE/S")[1], "/C")
            self.assertEqual(pdf.xref_get_key(cloud.xref, "BS/W")[1], "2")
        other, = self.drawn(*self.opened(out))
        self.assertEqual(other["points"][0], [.2, .2])
