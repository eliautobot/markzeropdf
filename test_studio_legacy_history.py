"""Pin only the oldest reachable revision of a pre-Studio review on upgrade."""
from unittest.mock import patch

import markups
import pages
import store
from test_markups import Workspace
from test_pages import encoded, numbered_pdf


class LegacyOriginals(Workspace):
    def add(self, name="A", label="Plans"):
        raw = numbered_pdf(3, label)
        where = dict(review="R", id=name)
        self.write("source_add", **where, name=label+".pdf", content=encoded(raw))
        return where, raw

    def previous_format(self):
        # A v5 source stored all its page changes, but had no original member.
        with store.connection(True) as db:
            db.execute("UPDATE sources SET body=json_remove(body,'$.original')")
            db.execute("PRAGMA user_version=5")

    def retained(self, name="A"):
        return markups.export_pdf("R", name, mode="original")[1]

    def test_history_is_scoped_per_source_and_survives_branch(self):
        a, first = self.add()
        b, second = self.add("B", "Report")
        self.write("pages_order", **a, order=[3, 2, 1])
        self.write("pages_delete", **b, pages=[2])
        self.write("pages_delete", **a, pages=[1])
        self.write("pages_undo", **a)
        self.previous_format()
        store.initialize()
        self.assertEqual(self.retained(), first)
        self.assertEqual(self.retained("B"), second)
        self.write("pages_delete", **a, pages=[3])
        self.assertEqual(self.retained(), first)
        self.assertEqual(self.retained("B"), second)

    def test_only_undone_steps_never_promote_a_future_revision(self):
        key, first = self.add()
        self.write("pages_order", **key, order=[3, 1, 2])
        self.write("pages_undo", **key)
        self.previous_format()
        store.initialize()
        self.assertEqual(self.retained(), first)
        self.write("pages_redo", **key)
        self.assertEqual(self.retained(), first)

    def test_truncated_history_pins_the_earliest_available_revision(self):
        key, first = self.add()
        with patch.object(pages, "HISTORY", 2):
            self.write("pages_order", **key, order=[3, 1, 2])
            earliest = markups.export_pdf("R", "A", mode="source")[1]
            self.assertNotEqual(earliest, first)
            self.write("pages_order", **key, order=[1, 3, 2])
            self.write("pages_order", **key, order=[2, 3, 1])
            self.previous_format()
            store.initialize()
            self.assertEqual(self.retained(), earliest)
            self.write("pages_order", **key, order=[1, 3, 2])
            store.forget_unused_files()
            self.assertEqual(self.retained(), earliest)

    def test_broken_lineage_never_guesses_from_an_unrelated_file(self):
        key, _ = self.add()
        self.write("pages_order", **key, order=[3, 2, 1])
        self.previous_format()
        with store.connection(True) as db:
            db.execute("UPDATE page_edits SET body=json_set(body,'$.after',json_extract(body,'$.before'))")
        with self.assertRaisesRegex(store.Problem, "history does not match"):
            store.initialize()
        with store.connection() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
            self.assertNotIn("original", store.source(db, "R", "A"))
        self.assertEqual(len(list((store.DATA/"snapshots").glob("*.zip"))), 1)

