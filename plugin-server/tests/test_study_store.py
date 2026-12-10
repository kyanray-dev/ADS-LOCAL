import csv
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from study_store import NicknameTaken, StudyStore


class StudyStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)

    def test_failed_migration_rolls_back_then_imports_once(self):
        digest = hashlib.sha256(b"old password").hexdigest()
        (self.directory / "users.json").write_text(json.dumps([
            {"nickname": "李", "password": digest, "legacy_field": "kept"}
        ]), encoding="utf-8")
        feedback = self.directory / "feedback.json"
        feedback.write_text("[broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "feedback.json"):
            StudyStore(self.directory)
        feedback.write_text('[{"pq1":0,"legacy":"kept"}]', encoding="utf-8")
        store = StudyStore(self.directory)
        self.assertIsNone(store.login("李", "wrong"))
        self.assertEqual(store.login("李", "old password"), "native-link")
        self.assertEqual(store.login("李", "old password"), "native-link")
        with sqlite3.connect(store.path) as db:
            stored = db.execute("SELECT password FROM users").fetchone()[0]
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))
        self.assertEqual(store.page("users", stored, 1, 10)["total"], 0)
        data = StudyStore(self.directory).all_records()
        self.assertEqual(data["users"], [{"nickname": "李", "ad_style": "native-link", "legacy_field": "kept"}])
        self.assertEqual(data["feedback"], [{"pq1": 0, "legacy": "kept"}])
        self.assertEqual(list(csv.DictReader(store.csv_chunks("feedback"))), [{"pq1": "0", "legacy": "kept"}])

    def test_concurrent_registration_and_events(self):
        store = StudyStore(self.directory)

        def register(nickname):
            try:
                return store.register({"nickname": nickname}, "pw")
            except NicknameTaken:
                return "taken"

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(register, ["shared"] * 4 + [str(i) for i in range(9)]))
            self.assertEqual(results.count("taken"), 3)
            self.assertEqual(results.count("native-link"), 5)
            self.assertEqual(results.count("card"), 5)
            list(pool.map(store.add_event, [{"ad_id": i} for i in range(12)]))
        result = store.page("users", "", 2, 3)
        expected = {"users": 10, "feedback": 0, "ad_events": 12}
        self.assertEqual({name: result["counts"][name] for name in expected}, expected)
        users = store.all_records()["users"]
        self.assertEqual([u["ad_style"] for u in users], ["native-link", "card"] * 5)
        self.assertEqual(result["items"], list(reversed(users))[3:6])

    def test_search_page_and_csv_keep_their_record_boundaries(self):
        store = StudyStore(self.directory)
        for i in range(103):
            store.add_event({"ad_id": i, "ad_title": "CAFÉ 100%" if i < 3 else "other"})
        store.add_event({"ad_id": 103, "comment": "=text", "legacy": "value, with comma"})
        page = store.page("ad_events", "café 100%", 999, 2)
        self.assertEqual((page["page"], page["total"]), (2, 3))
        self.assertEqual([row["ad_id"] for row in page["items"]], [0])
        self.assertEqual(store.page("ad_events", "ad_title", 1, 1)["total"], 0)
        chunks = store.csv_chunks("ad_events")
        header = next(chunks)
        store.add_event({"ad_id": 104, "new_field": "later"})
        rows = list(csv.DictReader(io.StringIO(header + "".join(chunks))))
        self.assertEqual(len(rows), 104)
        self.assertEqual(rows[-1]["legacy"], "value, with comma")
        self.assertEqual(rows[-1]["comment"], "'=text")
        self.assertNotIn("new_field", rows[0])

    def test_existing_matches_survive_v1_upgrade_without_inflating_funnel(self):
        path = self.directory / "research.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE ad_events (id INTEGER PRIMARY KEY, record TEXT NOT NULL)")
            db.execute('INSERT INTO ad_events(record) VALUES (?)', ('{"ad_id":1}',))
            db.execute("PRAGMA user_version = 1")
        store = StudyStore(self.directory)
        self.assertEqual(store.funnel("ad")["total"]["matched"], 0)
        store.add_event({"tracking_id": "ref", "ad_id": 1, "product_title": "测试", "ad_style": "card"})
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda _: store.track("ref", "impression", "once", {}), range(12)))
        self.assertEqual(store.funnel("ad")["total"]["impressions"], 1)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ad_events").fetchone()[0], 2)
        self.assertEqual(StudyStore(self.directory).funnel("ad"), store.funnel("ad"))


if __name__ == "__main__":
    unittest.main()
