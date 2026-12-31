"""File round trips; source of truth is what a fresh PDF reader sees."""
import base64
import unittest

import markups
import store
from test_markups import Workspace

fitz=markups._fitz()

def initial():
    with fitz.open() as pdf:
        page=pdf.new_page(width=612,height=792)
        page.insert_text((45,40),"Station 6")
        a=page.add_rect_annot((80,80,140,114))
        a.set_info(content="Check dimension",title="Design desk",subject="Pipe")
        a.update()
        b=page.add_circle_annot((180,80,220,116))
        b.set_info(content="Check clearance",title="Site")
        b.update()
        reply=page.add_text_annot((88,95),"Inspector reply")
        reply.set_info(title="Field team")
        reply.set_irt_xref(a.xref)
        reply.update()
        for ann in (a,b):
            pdf.xref_set_key(ann.xref,"NM","(same id from the other app)")
        return pdf.tobytes()

class RoundTrip(Workspace):
    def open(self,raw):
        r=self.write("pdf_open",name="Review.pdf",content=base64.b64encode(raw).decode())
        return r["review"],r["source"]
    def test_annotation_notes_and_reply_tree(self):
        r,d=self.open(initial())
        result=self.write("markups_list",review=r)
        self.assertEqual(len(result),2)
        a,b=sorted(result,key=lambda x:x["type"],reverse=True)
        self.assertNotEqual(a["id"],b["id"])
        self.assertEqual(a["pdf_note"],"Check dimension")
        row,=self.write("review_items",review=r,query="check dim")["items"]
        self.assertEqual(row["id"],a["id"])
        self.assertEqual(self.write("comments_list",review=r),[])
        def change(note):
            return self.write("markup_update",review=r,id=a["id"],version=a["version"],
                              changes=dict(pdf_note=note,color="green",rect=[.2,.2,.3,.3]))
        change("Check again · 4″ & 6″")
        with self.assertRaises(store.Problem):change("stale")
        self.write("markup_update",review=r,id=b["id"],version=b["version"],changes=dict(pdf_note=""))
        raw=markups.export_pdf(r,d)[1]
        with fitz.open(stream=raw,filetype="pdf") as pdf:
            sheet=pdf[0]
            by={a.type[1]:a for a in sheet.annots()}
            self.assertEqual(set(by),{"Square","Circle","Text"})
            self.assertEqual(by["Text"].irt_xref,by["Square"].xref)
            self.assertEqual(by["Text"].info["content"],"Inspector reply")
            self.assertEqual(by["Square"].info["content"],"Check again · 4″ & 6″")
            self.assertEqual(by["Square"].info["title"],"Design desk")
            self.assertEqual(by["Square"].info["subject"],"Pipe")
            self.assertFalse(by["Circle"].info["content"])
        r2,_=self.open(raw)
        self.assertEqual({m.get("pdf_note","") for m in self.write("markups_list",review=r2)},{"Check again · 4″ & 6″",""})
    def test_note_never_leaks_into_tool_template_or_private_thread(self):
        a=self.mark(type="rectangle",rect=[.2,.2,.3,.3],pdf_note="Public drawing note")
        self.write("comment_create",review="R",comment=dict(text="Private draft",notes="Not for export",doc="PLANS",page=1))
        t=self.write("toolset_save",review="R",id=a["id"],version=a["version"],name="Check",group_name="Checks")
        use=self.write("toolset_prepare",review="R",tool=t["id"],point=[.4,.4],doc="PLANS",page=1)
        self.assertNotIn("pdf_note",use["markup"])
        raw=markups.export_pdf("R","PLANS")[1]
        with fitz.open(stream=raw,filetype="pdf") as pdf:
            sheet=pdf[0]
            self.assertEqual([a.info["content"] for a in sheet.annots()],["Public drawing note"])
        with self.assertRaises(store.Problem):self.mark(type="text",text="text",rect=[.1,.1,.3,.3],pdf_note="hidden")
        with self.assertRaises(store.Problem):self.mark(type="ellipse",rect=[.1,.1,.3,.3],pdf_note="x"*8001)
    def test_stamp_keeps_original_art(self):
        with fitz.open() as pdf:
            page=pdf.new_page()
            a=page.add_stamp_annot((80,300,230,365))
            a.set_info(content="Stamp draft")
            art=a._getAP()
            raw=pdf.tobytes()
        r,d=self.open(raw)
        m,=self.write("markups_list",review=r)
        self.assertEqual(m["type"],"image")
        self.assertEqual(m["pdf_note"],"Stamp draft")
        self.write("markup_update",review=r,id=m["id"],version=m["version"],changes=dict(pdf_note="Good to go"))
        with fitz.open(stream=markups.export_pdf(r,d)[1],filetype="pdf") as pdf:
            sheet=pdf[0]
            a,=sheet.annots()
            self.assertEqual((a.info["content"],a._getAP()),("Good to go",art))
