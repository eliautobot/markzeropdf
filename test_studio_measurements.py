"""Calibrations belong to drawings, not necessarily to the whole page."""
import base64
import markups
import store
import page_geometry
from test_markups import Workspace

fitz=markups._fitz()

class Measurements(Workspace):
    def opened(self,raw):
        r=self.write("pdf_open",name="Mixed scale.pdf",content=base64.b64encode(raw).decode())
        return r["review"],r["source"]

    def group(self,r):
        return {i["type"]:i for i in self.write("markups_list",review=r)}

    def test_separate_sheet_and_drawing_scale(self):
        m=self.mark(type="dimension",points=[[.2,.3],[.7,.3]],text="Curb",calibration=dict(unit="ft",x=20,y=10))
        r,d=self.opened(markups.export_pdf("R","PLANS")[1])
        self.assertEqual(list(self.group(r)),["dimension"])
        saved=self.group(r)["dimension"]
        self.assertEqual(saved["text"],"Curb")
        self.assertAlmostEqual(saved["measure"]["value"],m["measure"]["value"],places=4)
        for key in ["x","y"]:
            self.assertAlmostEqual(saved["calibration"][key],m["calibration"][key],places=4)
        self.write("scale_set",review=r,doc=d,page=1,scale=dict(real=10,unit="ft"))
        totals=self.write("takeoff_summary",review=r,doc=d)
        self.assertAlmostEqual(totals["totals"][0]["value"],m["measure"]["value"],places=4)
        self.assertIn("Drawing",totals["rows"][0]["scale"])
        updated=self.write("markup_update",review=r,id=saved["id"],version=saved["version"],changes=dict(calibration=None))
        self.assertNotIn("calibration",updated)
        self.assertAlmostEqual(updated["measure"]["value"],m["measure"]["value"]/2,places=4)

    def test_standard_measurements_and_count_travel_with_pdf(self):
        self.write("scale_set",review="R",doc="PLANS",page=1,scale=dict(unit="ft",real=20,exaggeration=2))
        self.mark(type="dimension",points=[[.2,.3],[.7,.3]],text="Curb",unit="yd")
        self.mark(type="area",points=[[.1,.5],[.4,.5],[.4,.8]],unit="ac",text="Wetland")
        self.mark(type="polylength",points=[[.5,.5],[.6,.6],[.7,.5]],unit="ft-in",text="Path")
        self.mark(type="angle",points=[[.9,.7],[.8,.7],[.8,.9]],text="Angle A")
        self.mark(type="radius",points=[[.7,.2],[.74,.21],[.8,.2]],text="Bend")
        self.mark(type="count",points=[[.9,.1],[.95,.1]],text="Lights")
        original=self.group("R")
        raw=markups.export_pdf("R","PLANS")[1]
        for turn in (0,90,180,270):
            with self.subTest(turn=turn),fitz.open(stream=raw,filetype="pdf") as doc:
                doc[0].set_rotation(turn)
                r,d=self.opened(doc.tobytes())
                fresh=self.group(r)
                self.assertEqual(set(fresh),set(original))
                for k,s in original.items():
                    m=fresh[k]
                    self.assertEqual(m["text"],s["text"],k)
                    self.assertEqual(m["measure"]["unit"],s["measure"]["unit"],k)
                    self.assertAlmostEqual(m["measure"]["value"],s["measure"]["value"],delta=max(.0001,s["measure"]["value"]*.0001),msg=k)
                    self.write("markup_update",review=r,id=m["id"],version=m["version"],changes=dict(color="red"))
                r2,_=self.opened(markups.export_pdf(r,d)[1])
                again=self.group(r2)
                self.assertEqual(set(again),set(original))
                for k,m in fresh.items():
                    self.assertEqual(again[k]["measure"]["text"],m["measure"]["text"],k)

    def test_paper_distances_do_not_enter_calibrated_totals(self):
        self.mark(type="dimension",points=[[.1,.4],[.9,.4]])
        raw=markups.export_pdf("R","PLANS")[1]
        r,d=self.opened(raw)
        self.assertEqual(list(self.group(r)),["dimension"])
        qty=self.write("takeoff_summary",review=r,doc=d)
        self.assertEqual(qty["unscaled"],1)
        self.assertEqual(qty["totals"],[])

    def test_preserve_unknown_measurement_instead_of_guessing(self):
        self.mark(type="dimension",points=[[.1,.4],[.9,.4]])
        raw=markups.export_pdf("R","PLANS")[1]
        with fitz.open(stream=raw,filetype="pdf") as pdf:
            sheet=pdf[0];a,=sheet.annots()
            pdf.xref_set_key(a.xref,"Measure/Subtype","/GEO")
            r,d=self.opened(pdf.tobytes())
        self.assertEqual(self.group(r),{})
        self.assertEqual(self.write("review_items",review=r)["items"][0]["kind"],"retained")
        with fitz.open(stream=markups.export_pdf(r,d)[1],filetype="pdf") as pdf:
            sheet=pdf[0];a,=sheet.annots()
            self.assertEqual(pdf.xref_get_key(a.xref,"Measure/Subtype")[1],"/GEO")

    def test_nonuniform_turn_and_bad_input(self):
        m=self.mark(type="dimension",points=[[.2,.1],[.2,.9]],calibration=dict(unit="ft",x=20,y=4))
        self.assertEqual(page_geometry.moved(m,90)["calibration"],dict(unit="ft",x=4,y=20))
        for c in [dict(unit="ft",x=float("nan"),y=4),dict(unit="ac",x=3,y=5),dict(unit="ft",x=-2,y=1),False]:
            with self.assertRaises(store.Problem):self.mark(type="area",points=[[.1,.1],[.2,.3],[.4,.1]],calibration=c)
