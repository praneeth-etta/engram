"""Checks the golden set's files and checker. Never calls a model."""
import json
import os
import sys
import unittest

import _path  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))
import golden  # noqa: E402

CARD = {"kind": "gotcha", "title": "tomllib.load needs bytes", "in_short": "Open with 'rb'.", "pattern": "p"}


class GoldenCasesTest(unittest.TestCase):
    def test_cases_are_well_formed(self):
        cases = golden.load_cases()
        self.assertGreaterEqual(len(cases), 4)
        self.assertTrue(any(c["expect"]["max"] == 0 for c in cases), "need an expect-nothing case")
        for c in cases:
            with self.subTest(case=c["name"]):
                self.assertTrue(os.path.isfile(c["digest"]))
                self.assertIn("why", c["expect"])
                self.assertLessEqual(c["expect"]["min"], c["expect"]["max"])

    def test_check(self):
        e = {"min": 1, "max": 1, "kinds": ["gotcha"], "terms_any": ["rb"]}
        self.assertEqual(golden.check(e, json.dumps({"cards": [CARD]})), [])
        self.assertTrue(golden.check(e, '{"cards": []}'))
        self.assertTrue(golden.check(e, json.dumps({"cards": [dict(CARD, kind="flow")]})))
        self.assertTrue(golden.check(e, "Here are the cards: ..."))
        none = {"min": 0, "max": 0}
        self.assertEqual(golden.check(none, '{"cards": []}'), [])
        self.assertTrue(golden.check(none, json.dumps({"cards": [CARD]})))
        ext = {"min": 0, "max": 1, "extends_required": "x"}
        self.assertEqual(golden.check(ext, json.dumps({"cards": [dict(CARD, extends="x")]})), [])
        self.assertTrue(golden.check(ext, json.dumps({"cards": [CARD]})))


if __name__ == "__main__":
    unittest.main()
