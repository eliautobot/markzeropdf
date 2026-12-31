from test_markups import Workspace
from test_pages import encoded
from test_studio_trust import sample
from test_native_pdf import reviewed_sheet
import pymupdf as f
import hashlib,json
import markups,qc,store,workspace_agent as wa

def data_pdf():
    doc=f.open()
    page=doc.new_page(width=612,height=420)
    page.insert_text((50,80),"Private 12345",fontsize=24)
    page.insert_text((50,130),"Visible",fontsize=24)
    page.add_text_annot((300,220),"Annotation")
    page.insert_link({"kind":f.LINK_URI,"uri":"https://example.org","from":f.Rect(48,48,209,87)})
    doc.set_metadata({"title":"Secret metadata"})
    doc.embfile_add("hidden.txt",b"Private attachment")
    for name,kind,y in [("Person",7,160),("Choice",2,210),("Region",3,260),("Frozen",7,310)]:
        widget=f.Widget()
        widget.field_name=name;widget.field_type=kind;widget.rect=f.Rect(40,y,220 if kind!=2 else 60,y+24)
        widget.border_color=(.1,.3,.9);widget.border_width=1
        if name=="Frozen":widget.field_flags=f.PDF_FIELD_IS_READ_ONLY
        if kind==3:widget.choice_values=["South","West","East"]
        page.add_widget(widget)
    doc.new_page(width=440,height=330).insert_text((30,120),"Another page")
    doc.set_toc([[1,"First",1],[1,"Second",2]])
    return doc.tobytes()

def scan(angle=0):
    with f.open() as d:
        page=d.new_page(width=500,height=150)
        page.insert_text((38,80),"REVIEW PACKET 2026",fontsize=28)
        image=page.get_pixmap(dpi=180).tobytes("png")
    with f.open() as d:
        page=d.new_page(width=500,height=150)
        page.insert_image(page.rect,stream=image)
        page.set_rotation(angle)
        return d.tobytes()

class Toolkit(Workspace):
    def create(self,raw,key="FILE"):
        self.arg=dict(review="R",id=key)
        self.write("source_add",**self.arg,name="Test.pdf",content=encoded(raw))
    def state(self):return self.write("document_state",**self.arg)["revision"]
    def change_pdf(self,op,**fields):return self.write(op,**self.arg,expected=self.state(),**fields)
    def inspect(self):
        src=self.write("source_get",**self.arg)
        return f.open(store.blob_path(src["sha256"]),filetype="pdf")

    def test_forms_atomic_and_visible(self):
        self.create(data_pdf())
        rows={r["name"]:r for r in self.write("pdf_form_fields",**self.arg)["fields"]}
        self.assertFalse(rows["Frozen"]["editable"])
        def field(name,value):return dict(page=1,ref=rows[name]["ref"],value=value)
        original=self.state()
        self.refused(403,"pdf_form_fill",**self.arg,expected=original,values=[field("Person","Tom"),field("Frozen","No")])
        self.assertEqual(self.state(),original)
        self.change_pdf("pdf_form_fill",values=[field("Person","Alex"),field("Choice",True),field("Region","West")])
        with self.inspect() as doc:
            page=doc[0]
            values={w.field_name:w.field_value for w in page.widgets()}
            self.assertEqual((values["Person"],values["Choice"],values["Region"]),("Alex","Yes","West"))
        self.refused(409,"pdf_form_fill",**self.arg,expected=original,values=[field("Person","Stale")])
        self.write("pages_undo",**self.arg)
        self.assertEqual(self.state(),original)

    def test_ocr_preserves_pixels_and_can_undo(self):
        for angle in (0,90):
            self.create(scan(angle),"S"+str(angle))
            with self.inspect() as doc:
                self.assertFalse(doc[0].get_text().strip())
                original=doc[0].get_pixmap().samples
            r=self.change_pdf("pdf_ocr")
            self.assertEqual(r["recognized"],[1])
            with self.inspect() as doc:
                self.assertIn("REVIEW PACKET",doc[0].get_text())
                self.assertEqual(original,doc[0].get_pixmap().samples)
                self.assertEqual(doc[0].rotation,angle)
            self.write("pages_undo",**self.arg)
            with self.inspect() as doc:self.assertFalse(doc[0].get_text().strip())

    def test_sanitized_copy_has_no_original_objects(self):
        self.create(data_pdf())
        arg=dict(areas=[dict(page=1,rect=[.025,.06,.48,.21])])
        self.refused(409,"pdf_redact",**self.arg,expected=self.state(),confirm=False,**arg)
        image=self.change_pdf("redaction_preview",page=1,**arg)
        self.assertTrue(image["image"].startswith("data:image/png;base64,"))
        made=self.change_pdf("pdf_redact",confirm=True,dpi=140,**arg)
        red=self.write("source_get",review=made["review"],id=made["source"])
        clean=store.blob_path(red["sha256"]).read_bytes()
        self.assertNotIn(b"Private",clean)
        with f.open(stream=clean,filetype="pdf") as doc:
            self.assertEqual(doc.page_count,2)
            self.assertFalse(doc.metadata["title"])
            self.assertFalse(doc.embfile_count())
            self.assertEqual(doc.get_toc(),[])
            for page in doc:
                self.assertEqual(page.get_text(),"")
                self.assertFalse(page.annot_xrefs())
                self.assertFalse(page.get_links())
                self.assertEqual(len(page.get_images()),1)
            pix=f.Pixmap(doc,doc[0].get_images()[0][0])
            self.assertEqual(pix.pixel(int(pix.width*.15),int(pix.height*.16)),(0,0,0))
            self.assertEqual(pix.pixel(int(pix.width*.9),int(pix.height*.1)),(255,255,255))
        with self.inspect() as doc:self.assertIn("Private",doc[0].get_text())

    def test_turn_geometry_undo_redo_appearance(self):
        self.create(reviewed_sheet())
        src=self.write("source_get",**self.arg)
        page=src["pages"][0]
        m=self.write("markup_create",review="R",markup=dict(doc="FILE",page=1,type="text",text="Turn with me",rect=[.10,.12,.36,.24]))
        c=self.write("comment_create",review="R",comment=dict(doc="FILE",page=1,text="A",x=.22,y=.33))
        listing=lambda:self.write("markup_get",review="R",id=m["id"],render=True)
        expected=listing()
        self.change_pdf("pdf_rotate",degrees=90)
        after=listing()
        self.assertEqual(after["rect"],[.76,.1,.88,.36])
        self.assertEqual(next(s for s in after["shapes"] if s["k"]=="text")["a"],90)
        pin=self.write("comment_get",review="R",id=c["id"])
        self.assertEqual((pin["x"],pin["y"]),(.67,.22))
        _,data,counts=markups.export_pdf("R","FILE")
        self.assertEqual(counts["markups"],11)
        with f.open(stream=data,filetype="pdf") as doc:
            self.assertEqual(doc[0].rect.width,page["h"])
            self.assertEqual(doc[0].rotation,90)
        self.write("pages_undo",**self.arg)
        self.assertEqual(listing()["shapes"],expected["shapes"])
        self.write("pages_redo",**self.arg)
        self.assertEqual(listing()["shapes"],after["shapes"])

    def test_bookmarks_visible_in_file(self):
        self.create(data_pdf())
        self.change_pdf("pdf_bookmark",action="add",page=2,title="Field notes")
        with self.inspect() as pdf:self.assertEqual(pdf.get_toc()[-1],[1,"Field notes",2])
        self.change_pdf("pdf_bookmark",action="remove",position=2)
        self.assertEqual(len(self.write("pdf_bookmarks",**self.arg)["items"]),2)
        self.write("pages_undo",**self.arg)
        self.assertEqual(len(self.write("pdf_bookmarks",**self.arg)["items"]),3)

    def test_agent_uses_same_tools_and_preview_is_repeatable(self):
        self.create(data_pdf())
        names={tool["name"] for tool in qc.WORKSPACE_ASSISTANT.tools}
        self.assertLessEqual({"pdf_rotate","pdf_ocr","pdf_bookmarks","pdf_redact","pdf_form_fill","review_items"},names)
        revision=self.state()
        plan=[dict(op="pdf_rotate",args=dict(self.arg,degrees=90,expected=revision))]
        result,summary=wa.transact(plan,"Agent","session")
        self.assertEqual(self.state(),revision)
        replay,actual=wa.transact(plan,"Agent","session",commit=True,expected=summary)
        self.assertEqual(result["sha256"],replay["sha256"])
        self.assertNotEqual(self.state(),revision)

    def test_compression_is_lossless_and_never_grows(self):
        self.create(data_pdf())
        with self.inspect() as d:before=d[0].get_pixmap().samples
        made=self.change_pdf("pdf_compress")
        self.assertLessEqual(made["size"],made["previous_size"])
        with self.inspect() as d:
            self.assertEqual(d[0].get_pixmap().samples,before)
            self.assertEqual(d.embfile_count(),1)
