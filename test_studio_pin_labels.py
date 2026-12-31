"""Display labels are never used as record identities."""
from test_markups import Workspace
import store,delivery,markups,io,openpyxl
from unittest.mock import patch

class PinReferences(Workspace):
    def test_labels_and_collisions_match_the_register_and_the_drawing(self):
        ids=["QC-1","C-1","C-2","PIN-abcdef123456789","PIN-abczero789","E-B12","E-b12","X-"]
        for i,value in enumerate(ids):
            self.write("comment_create",review="R",comment=dict(id=value,text="Reference "+value,
                         doc="PLANS",page=1,x=.16+i*.08,y=.5))
        refs=store.execute("review_sync",dict(review="R"),"dashboard","")["pin_refs"]
        self.assertEqual(refs,store.pin_references(reversed(ids)))
        self.assertEqual(len(ids),len({s.lower() for s in refs.values()}))
        self.assertTrue(all(s and len(s)<=8 for s in refs.values()))
        self.assertEqual(refs["C-2"],"2")
        self.assertEqual(refs["C-1"],"C-1")
        with store.connection() as db:
            book=delivery.public_register(db,"R",{"PLANS":"Sheet"},False)
        wb=openpyxl.load_workbook(io.BytesIO(book))
        self.assertEqual({r[0]:r[-1] for r in list(wb.active.values)[1:]},refs)
        with patch.object(markups.draw,"pin_items",wraps=markups.draw.pin_items) as draw:
            markups.export_pdf("R","PLANS",pins=True)
        self.assertEqual([call.args[2] for call in draw.call_args_list],[refs[k] for k in ids])
