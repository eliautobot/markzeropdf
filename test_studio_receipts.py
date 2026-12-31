"""Final sign-off and work permissions take precedence over quick undo."""
from test_markups import Workspace
from test_studio_actions import plan

class AgentReceipts(Workspace):
    def test_submit_after_edits_prevents_any_silent_rollback(self):
        payload=plan("R","PLANS")
        receipt=self.write("agent_apply",**payload,expected=self.write("agent_preview",**payload)["expected"])
        state=self.write("review_status",review="R")
        self.write("review_submit",review="R",expected=state["token"],reviewer="Taylor",due="2028-06-24")
        self.refused(409,"agent_undo",review="R",request_id=receipt["request_id"],expected=receipt["revision"])
        self.assertEqual(self.write("agent_receipt",review="R",request_id=receipt["request_id"]),receipt)
        self.assertEqual(len(self.write("markups_list",review="R")),1)
        self.assertEqual(len(self.write("comments_list",review="R")),1)
