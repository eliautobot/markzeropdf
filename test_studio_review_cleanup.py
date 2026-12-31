"""Review removal with both pending work and completed, reversible edits."""
import store
import test_deletion
from test_studio_actions import plan


class ReviewRemoval(test_deletion.DeletionCase):
    def test_review_bound_receipts_and_adjacent_projects(self):
        self.fill()
        self.neighbours()
        # The agent is done with the claim. Populate the receipt table using
        # real operations with identical request keys in separate reviews.
        with store.connection(True) as db:
            db.execute("UPDATE work_claims SET expires=0")
        for review in ("R","R2"):
            args=plan(review,"PLANS")
            preview=self.write("agent_preview",**args)
            self.write("agent_apply",expected=preview["expected"],**args)
            self.assertEqual(self.write("agent_receipt",review=review,request_id=args["request_id"])["state"],"applied")
        before={k:self.everything(k) for k in ("R2","Q1")}
        sibling=self.rows("SELECT * FROM operation_receipts WHERE review='R2'")
        tables=[table for (table,) in self.rows("SELECT name FROM sqlite_master WHERE type='table'")
                if any(row[1]=="review" for row in self.rows(f"PRAGMA table_info({table})"))]
        self.assertIn("operation_receipts",tables)
        for table in tables:
            self.assertGreater(self.count(f"SELECT count(*) FROM {table} WHERE review='R'"),0,table)
        self.assertGreater(self.count("SELECT count(*) FROM chat_delivery"),0)
        self.assertTrue(self.write("review_delete",review="R",contents=True)["deleted"])
        for table in tables:
            self.assertEqual(self.count(f"SELECT count(*) FROM {table} WHERE review='R'"),0,table)
        self.assertEqual(self.count("SELECT count(*) FROM chat_delivery"),0)
        self.assertEqual(self.count("SELECT count(*) FROM reviews WHERE id='R'"),0)
        self.assertEqual(self.count("SELECT count(*) FROM project_details WHERE kind='review' AND id='R'"),0)
        self.assertEqual(self.rows("PRAGMA foreign_key_check"),[])
        self.assertEqual({k:self.everything(k) for k in ("R2","Q1")},before)
        self.assertEqual(self.rows("SELECT * FROM operation_receipts WHERE review='R2'"),sibling)
