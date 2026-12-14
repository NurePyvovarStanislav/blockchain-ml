"""Pure Python checks of the fixture, deterministic output and recovery guards."""

import unittest

from offchain.oracle import GROUP, MODEL, checked_progress, classify, members
from offchain.storage import sha256


class OracleTest(unittest.TestCase):
    def setUp(self):
        self.group = members(MODEL.read_bytes())
        self.hashes = ["seed", "first", "last"]
        self.analysis = {"dataHash": "data", "reportHash": "report", "marksHash": "last",
                         "expectedCount": 2, "appliedCount": 1, "rollingHash": "first",
                         "completed": False}

    def test_fixture_matches_lr1_selection(self):
        # SHA-256 of sorted LR1 demo30 addresses, separated by LF, no trailing LF.
        actual = sha256("\n".join(sorted(self.group)).encode("ascii"))
        self.assertEqual(actual, "0xf6ae3c2769b108cebd855106629fa87f992b9b61f5ff9dc9bd187333fb1cd554")

    def test_unique_revealed_members_only_in_numeric_order(self):
        a, b = sorted(self.group)[:2]
        rows = [{"voter": v} for v in (b, "0x" + "ab" * 20, a, b)]
        expected = [{"voter": a, "groupId": GROUP}, {"voter": b, "groupId": GROUP}]
        self.assertEqual(classify(rows, self.group), expected)
        self.assertEqual(classify(list(reversed(rows)), self.group), expected)

    def test_empty_intersection(self):
        self.assertEqual(classify([], self.group), [])
        self.assertEqual(classify([{"voter": "0x" + "ab" * 20}], self.group), [])

    def test_resume_at_confirmed_prefix(self):
        self.assertEqual(checked_progress(self.analysis, "data", "report", self.hashes), 1)
        self.analysis.update(appliedCount=2, rollingHash="last", completed=True)
        self.assertEqual(checked_progress(self.analysis, "data", "report", self.hashes), 2)

    def test_reject_wrong_header_or_progress(self):
        for field, value in (("dataHash", "other"), ("reportHash", "other"),
                             ("marksHash", "other"), ("expectedCount", 3),
                             ("appliedCount", 3), ("rollingHash", "other"), ("completed", True)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                checked_progress({**self.analysis, field: value}, "data", "report", self.hashes)


if __name__ == "__main__":
    unittest.main()
