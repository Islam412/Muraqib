import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "db" / "muraqib.sqlite"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    conn = get_conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            excel_name TEXT,
            excel_hash TEXT,
            excel_path TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            summary_json TEXT DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            row_index INTEGER,
            sheet_name TEXT,
            sku TEXT,
            name_en TEXT,
            name_ar TEXT,
            desc_en TEXT,
            desc_ar TEXT,
            price REAL,
            currency TEXT,
            row_hash TEXT,
            image_path TEXT,
            image_hash TEXT,
            meta_json TEXT DEFAULT '{}',
            FOREIGN KEY(batch_id) REFERENCES batches(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_products_batch ON products(batch_id);
        CREATE INDEX IF NOT EXISTS idx_products_sku ON products(sku);
        CREATE INDEX IF NOT EXISTS idx_products_row_hash ON products(row_hash);

        CREATE TABLE IF NOT EXISTS issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            product_id INTEGER,
            sku TEXT,
            issue_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            field TEXT,
            comment TEXT,
            suggested_fix TEXT,
            source TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            meta_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(batch_id) REFERENCES batches(id) ON DELETE CASCADE,
            FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_issues_batch ON issues(batch_id);
        CREATE INDEX IF NOT EXISTS idx_issues_product ON issues(product_id);

        CREATE TABLE IF NOT EXISTS analysis_cache (
            cache_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS price_cache (
            cache_key TEXT PRIMARY KEY,
            query TEXT,
            payload_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );
        """
    )

    # lightweight migrations for existing DBs
    cols = {r[1] for r in conn.execute("PRAGMA table_info(batches)").fetchall()}
    if "excel_path" not in cols:
        conn.execute("ALTER TABLE batches ADD COLUMN excel_path TEXT")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "sheet_name" not in cols:
        conn.execute("ALTER TABLE products ADD COLUMN sheet_name TEXT")
    conn.commit()
    conn.close()


def q(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def q1(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def cache_get(conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    row = q1(conn, "SELECT payload_json FROM analysis_cache WHERE cache_key=?", (key,))
    if not row:
        return None
    return json.loads(row["payload_json"])


def cache_set(conn: sqlite3.Connection, key: str, kind: str, payload: dict[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO analysis_cache(cache_key, kind, payload_json, created_at) VALUES(?,?,?,?)",
        (key, kind, json.dumps(payload, ensure_ascii=False), utc_now()),
    )


def price_cache_get(conn: sqlite3.Connection, key: str, max_age_hours: int = 24) -> dict[str, Any] | None:
    row = q1(conn, "SELECT payload_json, fetched_at FROM price_cache WHERE cache_key=?", (key,))
    if not row:
        return None
    try:
        fetched = datetime.fromisoformat(row["fetched_at"])
        age_h = (datetime.now(timezone.utc) - fetched).total_seconds() / 3600
        if age_h > max_age_hours:
            return None
    except Exception:
        return None
    return json.loads(row["payload_json"])


def price_cache_set(conn: sqlite3.Connection, key: str, query: str, payload: dict[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO price_cache(cache_key, query, payload_json, fetched_at) VALUES(?,?,?,?)",
        (key, query, json.dumps(payload, ensure_ascii=False), utc_now()),
    )
