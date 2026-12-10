from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from service.application import Application
from service.domain import workflow
from service.scenario import load_steps, play


class RealOperatorCycle(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"scenario.sqlite3"
        self.steps = load_steps(Path(__file__).resolve().parent.parent/"fixtures/demo.json")

    def app(self):
        return Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def test_fresh_fixture_roundtrip_and_reopen(self):
        result = play(self.app(), self.steps)
        self.assertEqual(result["passed"], len(self.steps))
        current, _ = self.app().dispatch("inspect-handoff", {"ticket": "latest-2", "time": 155})
        self.assertEqual(current["freshness"], "current")
        self.assertEqual(current["step"], 3)
        self.assertIsNotNone(current["resolution"])

    def test_rejected_workflow_steps_do_not_add_audit_rows(self):
        app = self.app()
        play(app, self.steps)
        actions = app.recent_actions(100)
        self.assertEqual(len(actions), sum(not step.error for step in self.steps))
        self.assertGreater(sum(bool(step.error) for step in self.steps), 1)

    def test_preparation_rejects_a_double_delete(self):
        app = self.app()
        play(app, self.steps[:3])
        from service.errors import ServiceError
        with self.assertRaises(ServiceError) as error:
            app.dispatch("prepare-segment", {"key": "workbench", "base_step": 1, "delete": ["x", "x"]})
        self.assertEqual(error.exception.status, 422)

    def test_handoff_retains_checksum_of_different_activation(self):
        app = self.app()
        play(app, self.steps)
        old, _ = app.dispatch("inspect-handoff", {"ticket": "early-1", "time": 155})
        new, _ = app.dispatch("inspect-handoff", {"ticket": "latest-2", "time": 155})
        self.assertEqual(old["result"]["checksum"], new["result"]["checksum"])
        self.assertNotEqual(old["step"], new["step"])
        self.assertEqual(old["freshness"], "segment_changed")
