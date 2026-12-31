"""Both markup batch encodings share validation, scope and replay rules."""
import unittest

import agent_sharing
import markups
import store
from test_markups import Workspace

def box(page=1):
    return dict(doc="PLANS",page=page,type="rectangle",rect=[.1,.2,.3,.4])

class Batches(Workspace):
    def test_deterministic_connected_batch_and_limit(self):
        payload=dict(review="R",request_id="notes-1",steps=[dict(op="markup_batch",args=dict(
            actions=[dict(action="create",markup=box()),{"create":box(2)}]))])
        first=self.write("agent_preview",**payload)
        second=self.write("agent_preview",**payload)
        self.assertEqual(first,second)
        self.assertEqual(self.write("markups_list",review="R"),[])
        receipt=self.write("agent_apply",expected=first["expected"],**payload)
        self.assertEqual(len(receipt["events"]),2)
        self.assertTrue(self.write("agent_apply",expected=first["expected"],**payload)["replayed"])
        self.assertEqual(len(self.write("markups_list",review="R")),2)
        payload["request_id"]="long"
        payload["steps"][0]["args"]["actions"]=[dict(action="create",markup=box()) for n in range(33)]
        self.refused(400,"agent_preview",**payload)

    def test_either_shape_checks_every_page_and_action(self):
        settings=dict(scope="page",notes=False,attachments=False)
        ctx=dict(review="R",doc="PLANS",page=1)
        for item in (dict(action="create",markup=box(2)),dict(create=box(2))):
            with self.assertRaises(store.Problem) as blocked:
                agent_sharing.check("markup_batch",dict(review="R",actions=[dict(create=box()),item]),ctx,settings)
            self.assertEqual(blocked.exception.status,403)
        for bad in ({"action":"create","markup":box(),"delete":{"id":"other"}},
                    {"action":"delete","id":"missing"},{"action":None},{"action":{}},
                    {"action":"update","id":"a","version":1,"changes":{},"doc":"other"}):
            self.refused(400,"markup_batch",review="R",actions=[dict(create=box()),bad])
        self.assertEqual(self.write("markups_list",review="R"),[])

    def test_group_change_and_delete_in_both_encodings(self):
        a=self.mark(**{k:v for k,v in box().items() if k not in ("doc","page")})
        made=self.write("markup_batch",review="R",actions=[
            dict(action="update",id=a["id"],version=a["version"],changes=dict(pdf_note="Public")),
            dict(create=box(2))])["results"]
        self.assertEqual(made[0]["pdf_note"],"Public")
        self.write("markup_batch",review="R",actions=[
            dict(delete=dict(id=made[0]["id"],version=made[0]["version"])),
            dict(action="delete",id=made[1]["id"],version=made[1]["version"])])
        self.assertFalse(self.write("markups_list",review="R"))
