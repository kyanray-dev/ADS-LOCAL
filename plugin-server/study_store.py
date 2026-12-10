"""Transactional storage for study records and one-time import of the JSON files."""

import csv
import hashlib
import hmac
import io
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

LEGACY_TABLES = ("users", "feedback", "ad_events")
TABLES = (*LEGACY_TABLES, "ad_interactions", "membership_orders")
AD_STYLES = ("native-link", "card")
PASSWORD_ITERATIONS = 600_000


def data_directory():
    return Path(os.environ.get("ADS_DATA_DIR") or Path(__file__).with_name("data"))


def ad_style_for_index(index):
    return AD_STYLES[index % len(AD_STYLES)]


def normalize_ad_style(style):
    return style if style in AD_STYLES else AD_STYLES[0]


def encode(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


def csv_value(value):
    if isinstance(value, (dict, list)):
        return encode(value)
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def hash_password(password):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


class NicknameTaken(Exception):
    pass


class SubmissionConflict(Exception):
    pass


class UnknownAttribution(Exception):
    pass


class UnavailableAdProduct(Exception):
    pass


class MissingAdClick(Exception):
    pass


class StudyStore:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "research.sqlite3"
        with self.connection() as db:
            # Both schema creation and the import roll back together on any bad file.
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            db.execute("""CREATE TABLE IF NOT EXISTS membership_orders (
                id INTEGER PRIMARY KEY, order_id TEXT NOT NULL UNIQUE, record TEXT NOT NULL
            )""")
            if version == 2:
                return
            if version not in (0, 1):
                raise RuntimeError(f"Unsupported study database version: {version}")
            if version == 0:
                db.execute("""CREATE TABLE users (
                    id INTEGER PRIMARY KEY, nickname TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL, record TEXT NOT NULL
                )""")
                db.execute("""CREATE TABLE feedback (
                    id INTEGER PRIMARY KEY, submission_id TEXT UNIQUE, record TEXT NOT NULL
                )""")
                db.execute("CREATE TABLE ad_events (id INTEGER PRIMARY KEY, record TEXT NOT NULL)")
                for table in LEGACY_TABLES:
                    path = directory / f"{table}.json"
                    if path.exists():
                        self._import_legacy(db, table, path)
            db.execute("ALTER TABLE ad_events ADD COLUMN tracking_id TEXT")
            db.execute("CREATE UNIQUE INDEX ad_tracking ON ad_events(tracking_id)")
            db.execute("""CREATE TABLE ad_interactions (
                id INTEGER PRIMARY KEY, match_id INTEGER NOT NULL REFERENCES ad_events(id),
                event TEXT NOT NULL, event_key TEXT NOT NULL, record TEXT NOT NULL,
                UNIQUE(match_id, event, event_key)
            )""")
            db.execute("PRAGMA user_version = 2")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    @staticmethod
    def _import_legacy(db, table, path):
        try:
            with path.open(encoding="utf-8") as source:
                records = json.load(source)
            if not isinstance(records, list):
                raise ValueError("expected a JSON array")
            for index, record in enumerate(records):
                if not isinstance(record, dict):
                    raise ValueError(f"record {index + 1} must be an object")
                if table == "users":
                    password = record.pop("password")
                    if record.get("ad_style") not in AD_STYLES:
                        record["ad_style"] = ad_style_for_index(index)
                    db.execute(
                        "INSERT INTO users(nickname, password, record) VALUES (?, ?, ?)",
                        (record["nickname"], password, encode(record)),
                    )
                else:
                    db.execute(f"INSERT INTO {table}(record) VALUES (?)", (encode(record),))
        except (KeyError, ValueError, sqlite3.IntegrityError) as exc:
            raise ValueError(f"Could not import {path.name}: {exc}") from exc

    def register(self, profile, password):
        digest = hash_password(password)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            style = ad_style_for_index(count)
            record = {**profile, "ad_style": style, "created_at": datetime.now().isoformat()}
            inserted = db.execute(
                """INSERT INTO users(nickname, password, record) VALUES (?, ?, ?)
                   ON CONFLICT(nickname) DO NOTHING""",
                (profile["nickname"], digest, encode(record)),
            )
            if not inserted.rowcount:
                raise NicknameTaken
            return style

    def login(self, nickname, password):
        with self.connection() as db:
            row = db.execute("SELECT password, record FROM users WHERE nickname = ?", (nickname,)).fetchone()
            if row is None:
                return None
            stored, record = row
            if stored.startswith("pbkdf2_sha256$"):
                _, iterations, salt, digest = stored.split("$")
                actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
                if not hmac.compare_digest(actual, bytes.fromhex(digest)):
                    return None
            else:
                # Old registrations used unsalted SHA-256. Upgrade on first valid login.
                if not hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored):
                    return None
                db.execute(
                    "UPDATE users SET password = ? WHERE nickname = ? AND password = ?",
                    (hash_password(password), nickname, stored),
                )
            return json.loads(record)["ad_style"]

    def user_style(self, nickname, fallback):
        if nickname:
            with self.connection() as db:
                row = db.execute(
                    "SELECT json_extract(record, '$.ad_style') FROM users WHERE nickname = ?", (nickname,)
                ).fetchone()
                if row is not None:
                    return row[0]
        return normalize_ad_style(fallback)

    def add_event(self, record):
        with self.connection() as db:
            db.execute("INSERT INTO ad_events(tracking_id, record) VALUES (?, ?)",
                       (record.get("tracking_id"), encode(record)))

    def membership_order(self, order_id, product_id, amount_fen, details):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT record FROM membership_orders WHERE order_id = ?", (order_id,)).fetchone()
            if previous:
                record = json.loads(previous[0])
                if record["product_id"] != product_id or record["amount_fen"] != amount_fen:
                    raise SubmissionConflict
                return record
            if details is None:
                return None
            record = {"order_id": order_id, "product_id": product_id, "amount_fen": amount_fen,
                      **details, "status": "pending", "timestamp": datetime.now().isoformat()}
            db.execute("INSERT INTO membership_orders(order_id, record) VALUES (?, ?)", (order_id, encode(record)))
            return record

    def track(self, tracking_id, event, event_key, details, *, available_skus=None, membership_sku=None):
        """Store one observed action and return its originally advertised product."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id, record FROM ad_events WHERE tracking_id = ?", (tracking_id,)).fetchone()
            if row is None:
                raise UnknownAttribution
            match_id, payload = row
            if event not in ("click", "impression") and not db.execute(
                "SELECT 1 FROM ad_interactions WHERE match_id = ? AND event = 'click' LIMIT 1", (match_id,)
            ).fetchone():
                raise MissingAdClick
            if membership_sku is not None:
                row_order = db.execute("SELECT record FROM membership_orders WHERE order_id = ?", (event_key,)).fetchone()
                if row_order is None:
                    raise SubmissionConflict
                order = json.loads(row_order[0])
                if order["product_id"] != membership_sku:
                    raise SubmissionConflict
                details = {**details, "amount_fen": order["amount_fen"]}
            match = json.loads(payload)
            if available_skus is not None:
                sku = match.get("ad_id")
                if type(sku) is not int or sku not in available_skus:
                    raise UnavailableAdProduct
            context = {key: match.get(key, "") for key in (
                "tracking_id", "ad_id", "ad_title", "ad_style", "nickname", "platform"
            )}
            record = {**context, "event": event, **details}
            inserted = db.execute(
                """INSERT INTO ad_interactions(match_id, event, event_key, record) VALUES (?, ?, ?, ?)
                   ON CONFLICT(match_id, event, event_key) DO NOTHING""",
                (match_id, event, event_key, encode({**record, "timestamp": datetime.now().isoformat()})),
            )
            if not inserted.rowcount and event not in ("click", "impression"):
                previous = json.loads(db.execute(
                    "SELECT record FROM ad_interactions WHERE match_id = ? AND event = ? AND event_key = ?",
                    (match_id, event, event_key),
                ).fetchone()[0])
                previous.pop("timestamp")
                # A prior order retains its first price even after catalog changes.
                conflict = previous["items"] != record["items"] if event == "purchase" else previous != record
                if conflict:
                    raise SubmissionConflict
            return match["ad_id"]

    def funnel(self, group_by):
        dimensions = {"ad": "product_title", "style": "ad_style", "platform": "platform"}
        field = dimensions[group_by]
        counts = """
            COUNT(DISTINCT m.id) AS matched,
            COUNT(DISTINCT seen.match_id) AS impressions,
            COUNT(DISTINCT CASE WHEN e.event = 'click' THEN m.id END) AS clicks,
            COUNT(DISTINCT CASE WHEN e.event = 'click' THEN seen.match_id END) AS seen_clicks,
            COUNT(DISTINCT CASE WHEN e.event = 'product_view' THEN m.id END) AS product_views,
            COUNT(DISTINCT CASE WHEN e.event = 'official_click' THEN m.id END) AS official_clicks,
            COUNT(DISTINCT CASE WHEN e.event = 'add_to_cart' THEN m.id END) AS cart_adds,
            COUNT(DISTINCT CASE WHEN e.event = 'purchase' THEN m.id END) AS purchasers,
            COUNT(DISTINCT json_extract(e.record, '$.order_id')) AS orders,
            COALESCE(SUM(json_extract(e.record, '$.amount_fen')), 0) AS amount_fen
        """
        joins = """FROM ad_events AS m LEFT JOIN ad_interactions AS e ON e.match_id = m.id
                   LEFT JOIN ad_interactions AS seen ON seen.match_id = m.id AND seen.event = 'impression'
                   WHERE m.tracking_id IS NOT NULL"""
        dimension = f"json_extract(m.record, '$.{field}')"
        if group_by == "ad":
            dimension = f"('#' || json_extract(m.record, '$.ad_id') || ' ' || {dimension})"
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total = dict(db.execute(f"SELECT {counts} {joins}").fetchone())
            groups = db.execute(f"""SELECT {dimension} AS label, {counts} {joins}
                                     GROUP BY label ORDER BY matched DESC, label""").fetchall()
            return {"total": total, "groups": [dict(row) for row in groups]}

    def all_records(self):
        with self.connection() as db:
            db.execute("BEGIN")
            return {
                table: [json.loads(row[0]) for row in db.execute(f"SELECT record FROM {table} ORDER BY id")]
                for table in TABLES
            }

    def page(self, table, query, page, page_size):
        if table not in TABLES or page_size < 1:
            raise ValueError("Invalid table or page size")
        query = query.strip()
        with self.connection() as db:
            db.execute("BEGIN")
            counts = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in TABLES}
            where = ""
            params = ()
            total = counts[table]
            if query:
                # SQLite's built-in lower() only handles ASCII.
                db.create_function("fold", 1, lambda value: str(value).casefold() if value is not None else "")
                where = " WHERE EXISTS (SELECT 1 FROM json_each(record) WHERE instr(fold(value), ?) > 0)"
                params = (query.casefold(),)
                total = db.execute(f"SELECT COUNT(*) FROM {table}" + where, params).fetchone()[0]
            page = max(1, min(page, (total + page_size - 1) // page_size))
            rows = db.execute(
                f"SELECT record FROM {table}" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            )
            return {"items": [json.loads(row[0]) for row in rows], "counts": counts,
                    "total": total, "page": page, "page_size": page_size}

    def csv_chunks(self, table):
        if table not in TABLES:
            raise ValueError("Invalid table")
        # Records are append-only. A high-water mark keeps columns and rows aligned
        # without holding a read transaction open while a client downloads.
        with self.connection() as db:
            last_id = db.execute(f"SELECT MAX(id) FROM {table}").fetchone()[0]
            if last_id is None:
                return
            fields = [row[0] for row in db.execute(
                f"""SELECT DISTINCT field.key FROM {table} AS t, json_each(t.record) AS field
                    WHERE t.id <= ? AND field.key != 'password' ORDER BY t.id, field.id""", (last_id,)
            )]
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        yield output.getvalue()
        after = 0
        while after < last_id:
            with self.connection() as db:
                rows = db.execute(
                    f"SELECT id, record FROM {table} WHERE id > ? AND id <= ? ORDER BY id LIMIT 100",
                    (after, last_id),
                ).fetchall()
            output.seek(0)
            output.truncate()
            for _, record in rows:
                writer.writerow({key: csv_value(value) for key, value in json.loads(record).items()})
            after = rows[-1][0]
            yield output.getvalue()
