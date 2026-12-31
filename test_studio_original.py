"""An original is not a fresh serialization of its page content or source annotations."""
from test_markups import Workspace
from test_pages import encoded
from test_studio_documents import with_field
import hashlib
import markups
import store
import pymupdf as fitz

class OriginalCopy(Workspace):
    def intake(self,raw):
        opened=self.write('pdf_open',name='Received.pdf',content=encoded(raw))
        return opened['review'],opened['source']
    def test_source_exact_when_unmodified_even_with_signature(self):
        original=with_field(signed=True)
        review,doc=self.intake(original)
        for mode in ('source','original'):
            copy=markups.export_pdf(review,doc,mode=mode)[1]
            self.assertEqual(copy,original)
    def test_source_and_original_differ_after_removing_pages(self):
        raw=with_field()
        review,doc=self.intake(raw)
        self.write('pages_delete',review=review,id=doc,pages=[2])
        at=dict(review=review,id=doc)
        current=store.execute('source_get',at,'dashboard','Owner')
        retained=markups.export_pdf(review,doc,mode='original')[1]
        revised=markups.export_pdf(review,doc,mode='source')[1]
        self.assertEqual(retained,raw)
        self.assertEqual(hashlib.sha256(revised).hexdigest(),current['sha256'])
        with fitz.open(stream=retained,filetype='pdf') as a,fitz.open(stream=revised,filetype='pdf') as b:
            self.assertEqual((len(a),len(b)),(2,1))
        for opts in (dict(flatten=True),dict(pages=[1]),dict(pins=True)):
            with self.assertRaises(store.Problem):markups.export_pdf(review,doc,mode='original',**opts)
        self.write('pages_undo',**at)
        self.assertEqual(markups.export_pdf(review,doc,mode='source')[1],raw)
