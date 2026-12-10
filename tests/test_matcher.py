import json
from pathlib import Path
import unittest

from service.domain import matcher, segments


class WeightedMakerMarks(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]/"fixtures"
        self.initial = json.loads((root/"initial-segment.json").read_text())
        self.query = json.loads((root/"sample-query.json").read_text())["query"]
        self.view = segments.compile_view({}, self.initial, matcher)

    def test_path_prefers_known_confusion_over_costlier_exact_glyph(self):
        rules = self.view["rules"]
        observed = [{"丼": 0, "井": 4}, {"每": 0}]
        self.assertEqual(matcher.weighted_path("井梅", observed, rules), (3, "丼每"))

    def test_formatted_stamp_discards_visual_separators(self):
        self.assertEqual(matcher.mark("  井 · 梅 "), "井梅")
        with self.assertRaises(ValueError):
            matcher.mark("井梅?")

    def test_earlier_stamp_and_other_glaze_are_not_ranked(self):
        outcome = matcher.rank(self.view, self.query, {})
        self.assertEqual([row["id"] for row in outcome["results"]], ["meiji-ink"])

    def test_sparse_glyph_lattice_cannot_start_without_normalized_baseline(self):
        with self.assertRaises(ValueError):
            matcher.cells([{"井": 1}])

    def test_near_tie_requests_a_new_reading(self):
        base = self.initial["upserts"][0]
        self.initial["upserts"].append(base | {"id": "second-workshop"})
        view = segments.compile_view({}, self.initial, matcher)
        self.assertEqual(matcher.rank(view, self.query, {})["status"], "review")

    def test_invalid_confusion_penalty_cannot_be_published(self):
        self.initial["rules"]["mismatch"] = 1
        with self.assertRaises(ValueError):
            segments.compile_view({}, self.initial, matcher)
