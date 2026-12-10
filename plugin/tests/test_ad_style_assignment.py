"""Run with python3 plugin/tests/test_ad_style_assignment.py."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin-server"))
from study_store import StudyStore, ad_style_for_index


class StyleAssignmentTests(unittest.TestCase):
    def test_index_sequence(self):
        self.assertEqual([ad_style_for_index(i) for i in range(6)], ["native-link", "card"] * 3)

    def test_legacy_styles_are_backfilled_by_order_and_valid_styles_remain(self):
        with tempfile.TemporaryDirectory() as directory:
            users = [{"nickname": f"u{i}", "password": hashlib.sha256(b"pw").hexdigest()}
                     for i in range(5)]
            users[2]["ad_style"] = "invalid"
            users[3]["ad_style"] = "native-link"
            users[4]["ad_style"] = "card"
            path = Path(directory) / "users.json"
            original = json.dumps(users)
            path.write_text(original, encoding="utf-8")
            store = StudyStore(directory)
            expected = ["native-link", "card", "native-link", "native-link", "card"]
            self.assertEqual([store.user_style(u["nickname"], "") for u in users], expected)
            self.assertEqual(store.register({"nickname": "next"}, "pw"), "card")
            self.assertEqual(StudyStore(directory).user_style("next", ""), "card")
            self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
