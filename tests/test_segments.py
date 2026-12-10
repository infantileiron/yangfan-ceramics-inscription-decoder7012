from types import SimpleNamespace
import unittest

from service.domain import segments


def entry(name, terms):
    return {"id": name, "label": name.title(), "facts": {"terms": terms}}


class SegmentCompilation(unittest.TestCase):
    def setUp(self):
        check = lambda d: d
        self.domain = SimpleNamespace(parse_record=check, parse_rules=check,
                                      check_segment=lambda rows, rules: None,
                                      index_terms=lambda row: row["facts"]["terms"])
        self.first = {"rules": {"property": 1}, "upserts": [
            entry("x0", ["exact", "broad", "exact"]), entry("x1", ["broad"])]}

    def test_postings_are_deduplicated_and_stably_sorted(self):
        view = segments.compile_view({}, self.first, self.domain)
        self.assertEqual(view["postings"], {"exact": ["x0"], "broad": ["x0", "x1"]})
        self.assertEqual(segments.indexed(view, ("exact", "broad"), 2), {"x0": 2})

    def test_incremental_update_rebuilds_postings_for_replaced_rows(self):
        before = segments.compile_view({}, self.first, self.domain)
        after = segments.compile_view(before, {"upserts": [entry("x0", ["different"])]}, self.domain)
        self.assertEqual(after["postings"], {"different": ["x0"], "broad": ["x1"]})
        self.assertIn("exact", before["postings"])
        self.assertEqual(after["rules"], before["rules"])

    def test_empty_after_delete_is_rejected(self):
        before = segments.compile_view({}, self.first, self.domain)
        with self.assertRaises(ValueError):
            segments.compile_view(before, {"delete": ["x0", "x1"]}, self.domain)

    def test_same_key_in_delete_and_upsert_cannot_be_applied(self):
        before = segments.compile_view({}, self.first, self.domain)
        with self.assertRaises(ValueError):
            segments.compile_view(before, {"delete": ["x1"], "upserts": [entry("x1", ["x"])]}, self.domain)

    def test_unknown_delete_cannot_silently_succeed(self):
        before = segments.compile_view({}, self.first, self.domain)
        with self.assertRaises(ValueError):
            segments.compile_view(before, {"delete": ["x9"]}, self.domain)

    def test_first_segment_needs_rules_and_nonduplicate_ids(self):
        with self.assertRaises(ValueError):
            segments.compile_view({}, {"upserts": self.first["upserts"]}, self.domain)
        with self.assertRaises(ValueError):
            segments.compile_view({}, self.first | {"upserts": [entry("x0", ["a"])]*2}, self.domain)

    def test_nonblank_inputs_are_normalized_before_indexing(self):
        self.assertEqual(segments.words(" Ａ  bÉta "), ["a", "béta"])
        with self.assertRaises(ValueError):
            segments.text(" \t ")
