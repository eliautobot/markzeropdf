"""Migration snapshots must also work on app storage without hard links."""
from contextlib import closing
import sqlite3
import zipfile
from unittest.mock import patch

import recovery
import store
from test_markups import Workspace
from test_pages import encoded, numbered_pdf


class SnapshotPublication(Workspace):
    def legacy(self):
        self.write("source_add", review="R", id="BOOK", name="Plan.pdf", content=encoded(numbered_pdf(2)))
        self.write("pages_order", review="R", id="BOOK", order=[2, 1])
        with store.connection(True) as db:
            db.execute("UPDATE sources SET body=json_remove(body,'$.original')")
            db.execute("PRAGMA user_version=5")

    def schema(self, workspace):
        with closing(sqlite3.connect((workspace/"reviews.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def test_app_storage_upgrades_without_hard_links(self):
        self.legacy()
        with patch.object(recovery.os, "link", side_effect=PermissionError("hard links prohibited")):
            store.initialize()
        self.assertEqual(self.schema(store.DATA), 6)
        archive, = list((store.DATA/"snapshots").glob("*.zip"))
        with zipfile.ZipFile(archive) as reader:
            self.assertIsNone(reader.testzip())
        target=self.root/"rollback"
        recovery.restore(archive, target)
        self.assertEqual(self.schema(target), 5)
        with patch.object(store, "DATA", target):
            self.write("pages_undo", review="R", id="BOOK")

    def test_snapshot_cannot_be_published_before_sync(self):
        self.legacy()
        with patch.object(recovery.os, "fsync", side_effect=OSError("write interrupted")):
            with self.assertRaisesRegex(store.Problem,"paused before changing"):
                store.initialize()
        self.assertEqual(self.schema(store.DATA), 5)
        self.assertEqual(list((store.DATA/"snapshots").iterdir()), [])

    def test_publication_failure_leaves_the_old_schema_and_retry_is_safe(self):
        self.legacy()
        with patch.object(recovery.os, "rename", side_effect=OSError("not writable")):
            with self.assertRaisesRegex(store.Problem,"paused before changing"):
                store.initialize()
        self.assertEqual(self.schema(store.DATA), 5)
        self.assertEqual(list((store.DATA/"snapshots").iterdir()), [])
        store.initialize()
        self.assertEqual(self.schema(store.DATA), 6)
        self.assertEqual(len(list((store.DATA/"snapshots").glob("*.zip"))), 1)

    def test_existing_name_is_never_reused_by_a_manual_backup(self):
        target=self.root/"taken.zip"
        target.write_bytes(b"Existing file")
        with self.assertRaisesRegex(store.Problem, "new backup filename"):
            recovery.backup(target)
        self.assertEqual(target.read_bytes(), b"Existing file")

