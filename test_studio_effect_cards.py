"""The approval UI must show normalized, event-specific values without disclosing them to the model."""
import json
import agent_proposals
import store
import workspace_agent
from test_markups import Workspace

class ApprovalCards(Workspace):
    def test_normalized_styles_are_visible_only_in_owner_diffs(self):
        self.write("markup_create",review="R",markup=dict(doc="PLANS",page=1,type="rectangle",
                   id="box",rect=[.1,.2,.3,.4],color="#303030"))
        steps=[dict(op="markup_update",args=dict(review="R",id="box",version=n,changes=dict(color=color)))
               for n,color in enumerate(["#c03020","#103080"],1)]
        comparisons=[]
        with store.connection(True) as db:
            _,summary=workspace_agent.transact(steps,"Person",None,db=db,comparisons=comparisons)
            cards=agent_proposals.snapshots(db,summary,comparisons)
            _,shared=workspace_agent.transact(steps,"Person",None,db=db)
        self.assertEqual(shared,summary)
        self.assertNotIn("#303030",json.dumps(summary))
        self.assertNotIn("_diff",json.dumps(summary))
        self.assertEqual([c["previous"]["color"] for c in cards],["#303030","#c03020"])
        self.assertEqual([c["proposed"]["color"] for c in cards],["#c03020","#103080"])
        live,=self.write("markups_list",review="R")
        self.assertEqual((live["color"],live["version"]),("#303030",1))

    def test_path_arrays_are_not_duplicated_on_cards(self):
        before,after=agent_proposals.change_values(dict(action="markup.update"),
                      dict(before=dict(width=1,paths=[[1,2]]),after=dict(width=2,paths=[[2,3]])))
        self.assertEqual((before,after),({"width":1},{"width":2}))
