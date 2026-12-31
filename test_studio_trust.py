"""Regression contracts for the Studio edition. Each test gets a private, throwaway workspace."""
from unittest.mock import patch
import base64,json,zipfile
import pymupdf as fitz
import markups,recovery,store,workspace_agent as wa
from test_markups import Workspace
from test_pages import numbered_pdf,encoded,sheets

def sample():
    with fitz.open() as pdf:
        page=pdf.new_page()
        page.insert_text((40,40),"Regular page content")
        page.add_freetext_annot((20,60,290,99),"Discarded private wording")
        page.add_freetext_annot((20,150,290,189),"Edit this")
        note=page.add_text_annot((310,260),"Locked note")
        note.set_flags(fitz.PDF_ANNOT_IS_LOCKED)
        note.update()
        field=fitz.Widget()
        field.field_name="Name"
        field.field_type=fitz.PDF_WIDGET_TYPE_TEXT
        field.rect=fitz.Rect(30,380,240,422)
        field.field_value="Visible form"
        page.add_widget(field)
        page.insert_link(dict(kind=fitz.LINK_URI,from_=fitz.Rect(8,8,50,50),**{"from":fitz.Rect(8,8,50,50)},uri="https://example.org"))
        return pdf.tobytes()

class Trust(Workspace):
    def test_copies_and_explicit_resume(self):
        raw=numbered_pdf(2)
        for folder in ("client A","client B"):
            (self.root/folder).mkdir()
            (self.root/folder/"plan.pdf").write_bytes(raw)
        def open_file(folder):
            return self.write("pdf_open",name="plan.pdf",path=str(self.root/folder/"plan.pdf"),content=encoded(raw))
        a=open_file("client A")
        self.write("markup_create",review=a["review"],markup=dict(type="text",doc=a["source"],page=1,text="A private note",at=[.2,.2]))
        self.write("comment_create",review=a["review"],comment=dict(doc=a["source"],text="A only",page=1,x=.5,y=.2))
        b=open_file("client B")
        self.assertNotEqual(a["review"],b["review"])
        self.assertEqual(self.write("comments_list",review=b["review"]),[])
        self.assertEqual(self.write("markups_list",review=b["review"]),[])
        self.assertEqual(open_file("client A")["review"],a["review"])
        c=self.write("pdf_open",name="plan.pdf",content=encoded(raw))
        self.assertNotIn(c["review"],(a["review"],b["review"]))
        self.assertEqual(self.write("pdf_open",name="new.pdf",resume=a["review"],content=encoded(raw))["review"],a["review"])
        self.refused(409,"pdf_open",name="plan.pdf",path=str(self.root/"client B"/"plan.pdf"),resume=a["review"],content=encoded(raw))
        self.write("pdf_save",review=a["review"],id=a["source"])
        self.assertEqual((self.root/"client B"/"plan.pdf").read_bytes(),raw)
        self.assertNotEqual((self.root/"client A"/"plan.pdf").read_bytes(),raw)

    def edited(self):
        self.write("source_add",review="R",id="IN",name="external.pdf",content=encoded(sample()))
        rows=self.write("markups_list",review="R",doc="IN")
        self.assertEqual(len(rows),2)
        for m in rows:
            if m["text"]=="Edit this":self.change(m,text="Updated wording")
            else:self.write("markup_delete",review="R",id=m["id"],version=m["version"])
        return rows

    def test_output_modes(self):
        self.edited()
        for mode,expected in (("source",["Discarded private wording","Edit this","Locked note"]),("current",["Updated wording","Locked note"]),("clean",[])):
            output=self.write("pages_extract",review="R",id="IN",pages=[1],mode=mode)
            with fitz.open(stream=base64.b64decode(output["content"]),filetype="pdf") as pdf:
                p=pdf[0]
                self.assertCountEqual([a.info["content"] for a in p.annots()],expected)
                self.assertIn("Regular page content",p.get_text())
                self.assertEqual(len(list(p.widgets())),1)
                self.assertEqual(len(p.get_links()),1)
                self.assertEqual(output["markups"],len(expected))
        self.assertEqual(self.write("pages_extract",review="R",id="IN",pages=[1],markups=False)["markups"],0)

    def test_current_scan_and_optimistic_approval(self):
        active=next(m for m in self.edited() if m["text"]=="Edit this")
        prompts=[];plan=[]
        def ask(request):
            prompts.append(request["input"][0]["content"][0]["text"])
            return [dict(type="function_call",name="page_findings",arguments=json.dumps({"items":[]}))]
        def stage(op,args):
            plan.append(dict(op=op,args=args))
            return wa.transact(plan,"Assistant","test")[0]
        wa.scan(dict(review="R",id="IN"),lambda op,args:wa.run_op(op,args,"Assistant","test"),stage,ask,lambda t:None)
        data=json.dumps([prompts,plan])
        self.assertIn("Updated wording",data)
        self.assertIn("Locked note",data)
        self.assertNotIn("Discarded private wording",data)
        self.assertNotIn("Edit this",data)
        self.assertIn(active["id"],data)
        self.change(active,text="Changed since proposal")
        with self.assertRaisesRegex(store.Problem,"changed"):
            wa.transact(plan,"Assistant","test",commit=True)
        self.assertFalse(self.write("comments_list",review="R"))
        self.assertEqual(len(self.write("pdf_import",review="R",id="IN",dry_run=False)["added"]),2)
        self.assertEqual(self.write("pdf_import",review="R",id="IN",dry_run=False)["added"],[])

    def test_archive_restores_entire_page_history(self):
        a=dict(review="R",id="BOOK")
        self.write("source_add",**a,name="book.pdf",content=encoded(numbered_pdf(3)))
        def read():
            src=self.write("source_get",**a)
            return sheets(store.blob_path(src["sha256"]).read_bytes())
        states=[read()]
        self.write("pages_order",**a,order=[3,2,1]);states.append(read())
        self.write("pages_delete",**a,pages=[1]);states.append(read())
        self.write("pages_insert",**a,at=1,content=encoded(numbered_pdf(2,"Intro")));states.append(read())
        self.write("pages_undo",**a)
        archive=self.root/"safe.zip"
        recovery.backup(archive)
        dest=self.root/"copy"
        recovery.restore(archive,dest)
        with patch.object(store,"DATA",dest):
            store.initialize()
            self.assertEqual(read(),states[2])
            for index in (1,0):
                self.write("pages_undo",**a)
                self.assertEqual(read(),states[index])
            for state in states[1:]:
                self.write("pages_redo",**a)
                self.assertEqual(read(),state)
        bad=self.root/"incomplete.zip"
        with zipfile.ZipFile(archive) as src,zipfile.ZipFile(bad,"w") as output:
            for entry in src.namelist()[:-1]:output.writestr(entry,src.read(entry))
        with self.assertRaisesRegex(store.Problem,"Incomplete archive"):recovery.restore(bad,self.root/"bad")
        self.assertFalse((self.root/"bad").exists())

    def test_upgrade_snapshot(self):
        with store.connection(True) as db:db.execute("PRAGMA user_version=5")
        store.initialize()
        saved,=list((store.DATA/"snapshots").glob("*.zip"))
        recovery.restore(saved,self.root/"previous")
