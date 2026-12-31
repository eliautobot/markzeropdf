"""Signature safeguards use structural fixtures, not a trust or certificate validation service."""
from test_markups import Workspace
from test_pages import encoded
import store,native_pdf,pymupdf as fitz

def with_field(signed=False):
    with fitz.open() as d:
        p=d.new_page()
        for kind,name,y in [(fitz.PDF_WIDGET_TYPE_TEXT,"Initials",60),(fitz.PDF_WIDGET_TYPE_SIGNATURE,"Authorizer",140)]:
            w=fitz.Widget();w.field_name=name;w.field_type=kind;w.rect=fitz.Rect(55,y,300,y+35);p.add_widget(w)
        if signed:
            ref=list(p.widgets())[-1].xref
            d.xref_set_key(ref,"V","<</Type/Sig /ByteRange[0 0 0 0] /Contents<00>>>")
        d.new_page()
        assert d.get_sigflags()>0
        return d.tobytes()

class DocumentPolicy(Workspace):
    def open_form(self,signed=False):
        name="Record.pdf";raw=with_field(signed);self.path=self.root/name;self.path.write_bytes(raw)
        result=self.write("pdf_open",name=name,path=str(self.path),content=encoded(raw))
        self.arg=dict(review=result["review"],id=result["source"])
        return self.write("pdf_form_fields",**self.arg)
    def test_blank_signature_allows_normal_form_completion(self):
        result=self.open_form()
        self.assertFalse(result["signed"])
        self.assertTrue(result["fields"][0]["editable"])
        self.assertFalse(result["fields"][1]["editable"])
        self.write("pdf_form_fill",**self.arg,expected=result["revision"],values=[dict(page=1,ref=result["fields"][0]["ref"],value="AR")])
        self.write("pdf_save",**self.arg)
        with fitz.open(self.path) as pdf:
            page=pdf[0];widgets=list(page.widgets())
            self.assertEqual(widgets[0].field_value,"AR")
            self.assertFalse(native_pdf.signed(pdf))
    def test_signed_source_is_never_replaced(self):
        result=self.open_form(True);before=self.path.read_bytes()
        self.assertTrue(result["signed"])
        self.assertFalse(any(f["editable"] for f in result["fields"]))
        self.refused(409,"pdf_save",**self.arg)
        self.refused(409,"pdf_save",**self.arg,path=str(self.path),replace=True)
        self.refused(409,"pdf_rotate",**self.arg,expected=result["revision"],degrees=90)
        self.refused(409,"pages_order",**self.arg,order=[2,1])
        self.assertEqual(self.path.read_bytes(),before)
