"""Source links are minted only from the capture path, not model HTML."""
import unittest
import agent_sharing
import copy

class FindingSources(unittest.TestCase):
    def test_link_replay_and_location_identity(self):
        q=dict(doc="plan",page=3,id="B",text="Review",meta={"revision":"v1"},x=.23,y=.33)
        evidence=[]
        v=dict(revision="v1",page=3,name="Storm plan.pdf",image="abc")
        agent_sharing.proof(evidence,"source_read",dict(review="R",id="plan"),v)
        self.assertEqual(v["evidence_id"],"E1")
        self.assertEqual(agent_sharing.finding_proof(evidence,"R",q),"E2")
        self.assertEqual(agent_sharing.finding_proof(evidence,"R",copy.deepcopy(q)),"E2")
        self.assertEqual(evidence[1]["point"],[.23,.33])
        self.assertEqual(evidence[1]["name"],v["name"])
        self.assertEqual(agent_sharing.finding_proof(evidence,"R",dict(q,id="C")),"E3")
        self.assertEqual(agent_sharing.finding_proof(evidence,"R",dict(q,meta={"revision":"v2"})),"E4")
        self.assertNotIn("finding_id",evidence[0])
        for bad in (dict(page=0),dict(meta={}),dict(x=None),dict(y=True),dict(x=float("nan")),dict(y=3)):
            self.assertIsNone(agent_sharing.finding_proof(evidence,"R",dict(q,**bad)))
        self.assertEqual(len(evidence),4)
