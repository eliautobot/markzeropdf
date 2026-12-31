"""No collisions between identically named objects in separate documents."""
import pymupdf as fitz
import markups
import store
from test_markups import Workspace
from test_studio_layers import fixture, content


class DonorIdentity(Workspace):
    def test_duplicate_layers_and_replies_in_separate_inputs(self):
        raw=fixture()
        opened=self.write("pdf_open", name="Drawings.pdf", content=content(raw))
        r,d=opened["review"],opened["source"]
        self.write("pages_insert",review=r,id=d,at=2,content=content(raw),pages=[1])
        items=self.write("review_items",review=r)["items"]
        approved=[m for m in items if m.get("layer")=="Approved"]
        self.assertEqual([m["page"] for m in approved],[1,2])
        self.assertTrue(all(m["reason"]=="Locked PDF layer" for m in approved))
        shown=[m for m in items if m.get("layer")=="Engineering"]
        self.assertEqual(len(shown),2)
        self.assertTrue(all(len(m["replies"])==2 for m in shown))
        self.assertTrue(all("Hidden" not in str(m) for m in items))
        self.write("markup_update",review=r,id=shown[1]["id"],version=shown[1]["version"],changes={"pdf_note":"New pipe"})
        with fitz.open(stream=markups.export_pdf(r,d)[1],filetype="pdf") as pdf:
            self.assertEqual(len(pdf),3)
            self.assertEqual(len(pdf.get_ocgs()),6)
            self.assertEqual(len(pdf.get_layer()["locked"]),2)
            for i,title in enumerate(("Clearance","New pipe")):
                page=pdf[i]
                annots={a.info["content"]:a for a in page.annots()}
                self.assertEqual(annots["Move pipe 2 ft left"].irt_xref,annots[title].xref)
                self.assertEqual(pdf.xref_get_key(annots[title].xref,"P")[1],f"{page.xref} 0 R")

    def test_inserting_interactive_form_and_link_keeps_fields(self):
        with fitz.open() as doc:
            p=doc.new_page()
            w=fitz.Widget()
            w.field_type=fitz.PDF_WIDGET_TYPE_TEXT
            w.field_name="Inspection date"
            w.field_value="June 12"
            w.rect=fitz.Rect(70,120,300,150)
            p.add_widget(w)
            p.insert_link(dict(kind=fitz.LINK_URI,uri="https://example.org/",from_=fitz.Rect(140,300,210,350),
                               **{"from":fitz.Rect(140,300,210,350)}))
            p.add_text_annot((70,210),"Review all dates")
            data=doc.tobytes()
        self.write("pages_insert",review="R",id="PLANS",at=2,content=content(data))
        with fitz.open(stream=markups.export_pdf("R","PLANS")[1],filetype="pdf") as pdf:
            p=pdf[1]
            self.assertEqual([w.field_value for w in p.widgets()],["June 12"])
            self.assertEqual([l["uri"] for l in p.get_links()],["https://example.org/"])
            self.assertEqual([a.info["content"] for a in p.annots()],["Review all dates"])
