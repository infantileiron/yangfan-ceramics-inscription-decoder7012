import sqlite3
import unittest

from service.domain import advisories, releases
from service.errors import ServiceError


class NoticeSeries(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        releases.configure(self.db)
        advisories.configure(self.db)
        releases.stage(self.db, "work", 0, lambda _: {"records": {"one": {}, "two": {}}})
        releases.activate(self.db, {"key": "work", "base_step": 0, "revision": 1, "cause": "base"})
        self.base = {"key": "work", "target": "one", "step": 1, "sequence": 1,
                     "begin": 20, "until": 40, "mode": "hold", "reason": "checking"}

    def issue(self, **changes):
        return advisories.post(self.db, self.base | changes, {"hold"})

    def test_future_notice_does_not_affect_current_query(self):
        self.issue()
        self.assertEqual(advisories.current(self.db, "work", 19), {})
        self.assertEqual(advisories.current(self.db, "work", 20)["one"].mode, "hold")

    def test_end_boundary_and_clear_are_exclusive(self):
        self.issue()
        self.assertEqual(advisories.current(self.db, "work", 40), {})
        self.issue(sequence=2, mode="clear", begin=24, until=30)
        self.assertEqual(advisories.current(self.db, "work", 24), {})
        self.assertEqual(advisories.current(self.db, "work", 30), {})

    def test_identical_notice_is_idempotent_but_revision_must_advance(self):
        self.assertTrue(self.issue()["created"])
        self.assertFalse(self.issue()["created"])
        with self.assertRaises(ServiceError):
            self.issue(reason="rewritten")

    def test_notices_are_record_specific_and_stale_step_rejects(self):
        with self.assertRaises(ServiceError) as unknown:
            self.issue(target="absent")
        self.assertEqual(unknown.exception.status, 404)
        with self.assertRaises(ServiceError) as stale:
            self.issue(step=2)
        self.assertEqual(stale.exception.status, 409)

    def test_event_time_must_not_move_backward(self):
        self.issue()
        with self.assertRaises(ServiceError) as backward:
            self.issue(sequence=2, begin=19)
        self.assertEqual(backward.exception.code, "notice_order")

    def test_transitions_do_not_report_superseded_endpoints(self):
        self.issue()
        self.issue(sequence=2, begin=30, until=50)
        result = advisories.transitions(self.db, {"key": "work", "start": 0, "end": 60})
        self.assertEqual([row["time"] for row in result["changes"]], [20, 30, 50])
