import sqlite3
import unittest

from service.domain import releases
from service.errors import ServiceError


class ReleaseLine(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        releases.configure(self.db)

    def stage(self, step, outcome):
        return releases.stage(self.db, "index", step, lambda _: outcome)

    def activate(self, step, revision, restore=False):
        return releases.activate(self.db, {"key": "index", "base_step": step,
                                 "revision": revision, "cause": "operator"}, restore)

    def test_stage_is_invisible_until_activation(self):
        self.stage(0, {"size": 2})
        self.assertEqual(releases.head(self.db, "index"), 0)
        with self.assertRaises(ServiceError):
            releases.get(self.db, "index")
        self.activate(0, 1)
        self.assertEqual(releases.get(self.db, "index").view, {"size": 2})

    def test_duplicate_draft_on_same_head_uses_same_id(self):
        one = self.stage(0, {"size": 2})
        two = self.stage(0, {"size": 2})
        self.assertEqual(one["revision"], two["revision"])
        self.assertFalse(two["created"])

    def test_staged_competitor_fails_after_cutover(self):
        self.stage(0, {"size": 2})
        self.stage(0, {"size": 3})
        self.activate(0, 1)
        with self.assertRaises(ServiceError) as error:
            self.activate(1, 2)
        self.assertEqual(error.exception.code, "stale_preparation")

    def test_rollback_uses_new_step_and_old_revision(self):
        self.stage(0, {"size": 2})
        self.activate(0, 1)
        self.stage(1, {"size": 4})
        self.activate(1, 2)
        restored = self.activate(2, 1, True)
        self.assertEqual(restored, {"step": 3, "revision": 1, "changed": True})
        self.assertEqual(releases.get(self.db, "index").view, {"size": 2})
        self.assertEqual(releases.get(self.db, "index", 2).view, {"size": 4})

    def test_unpublished_draft_cannot_be_restored(self):
        self.stage(0, {"size": 2})
        with self.assertRaises(ServiceError) as error:
            self.activate(0, 1, True)
        self.assertEqual(error.exception.code, "not_historical")

    def test_stage_rejects_stale_parent_and_preserves_drafts(self):
        self.stage(0, {"size": 2})
        self.activate(0, 1)
        with self.assertRaises(ServiceError):
            self.stage(0, {"size": 12})
        ready = releases.prepared(self.db, {"key": "index"})
        self.assertEqual(len(ready["preparations"]), 1)
        self.assertEqual(ready["preparations"][0]["activations"], 1)
