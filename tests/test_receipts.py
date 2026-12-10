import sqlite3
import unittest

from service.domain import advisories, receipts, releases
from service.errors import ServiceError


def ranking(view, query, notices):
    key = query["content"]
    if key in notices or key not in view["records"]:
        return {"status": "empty", "results": []}
    return {"status": "accepted", "results": [{"id": key}]}


class HandoffState(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        releases.configure(self.db)
        advisories.configure(self.db)
        receipts.configure(self.db)
        self.catalog = {"records": {"a14": {}, "a15": {}}}
        releases.stage(self.db, "index", 0, lambda _: self.catalog)
        releases.activate(self.db, {"key": "index", "base_step": 0, "revision": 1, "cause": "base"})
        self.input = {"key": "index", "ticket": "job", "candidate": "a14", "step": 1,
                      "query": {"content": "a14"}, "time": 10}

    def issue(self, **kwargs):
        return receipts.issue(self.db, self.input | kwargs, ranking)

    def outcome(self, **kwargs):
        base = {"ticket": "job", "time": 12, "note": "approved", "decision": "use"}
        return receipts.resolve(self.db, base | kwargs, ranking, "use")

    def test_ticket_collision_preserves_original_handoff(self):
        self.issue()
        self.assertFalse(self.issue()["created"])
        with self.assertRaises(ServiceError) as error:
            self.issue(candidate="a15")
        self.assertEqual(error.exception.code, "ticket_reused")
        self.assertEqual(receipts.read(self.db, "job")["candidate"], "a14")

    def test_wrong_choice_is_rejected_before_handoff(self):
        with self.assertRaises(ServiceError) as error:
            self.issue(candidate="a15")
        self.assertEqual(error.exception.code, "recommendation_moved")
        self.assertEqual(receipts.work_queue(self.db, {"key": "index"})["queue"], [])

    def test_resolution_is_idempotent(self):
        self.issue()
        self.assertTrue(self.outcome()["changed"])
        self.assertFalse(self.outcome()["changed"])
        with self.assertRaises(ServiceError):
            self.outcome(note="rewritten")
        stats = receipts.pending_totals(self.db, {"key": "index", "time": 20})
        self.assertEqual(stats["stages"], [{"step": 1, "total": 1, "pending": 0, "stale": False}])

    def test_notice_blocks_resolution_but_permits_dismissal(self):
        self.issue()
        advisories.post(self.db, {"key": "index", "step": 1, "target": "a14", "sequence": 1,
                        "begin": 11, "until": 99, "mode": "hold", "reason": "damaged"}, {"hold"})
        with self.assertRaises(ServiceError) as blocked:
            self.outcome()
        self.assertEqual(blocked.exception.code, "decision_changed")
        self.assertTrue(self.outcome(decision="dismissed")["changed"])

    def test_new_version_invalidates_old_handoff(self):
        self.issue()
        releases.stage(self.db, "index", 1, lambda _: self.catalog)
        releases.activate(self.db, {"key": "index", "base_step": 1, "revision": 2, "cause": "rebuild"})
        check = receipts.inspect(self.db, {"ticket": "job", "time": 14}, ranking)
        self.assertEqual(check["freshness"], "segment_changed")

    def test_unrelated_notice_does_not_invalidate_handoff(self):
        self.issue()
        advisories.post(self.db, {"key": "index", "step": 1, "target": "a15", "sequence": 1,
                        "begin": 11, "until": 99, "mode": "hold", "reason": "irrelevant"}, {"hold"})
        self.assertTrue(self.outcome()["changed"])
