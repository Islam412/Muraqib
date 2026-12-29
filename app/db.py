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
    # Generous busy timeout: background imports write per-row while the UI and
    # API read/delete jobs concurrently.
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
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
            sale_price REAL,
            has_sale INTEGER,
            currency TEXT,
            row_hash TEXT,
            image_path TEXT,
            image_hash TEXT,
            extra_json TEXT DEFAULT '{}',
            image_paths_json TEXT DEFAULT '[]',
            meta_json TEXT DEFAULT '{}',
            FOREIGN KEY(batch_id) REFERENCES batches(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_products_batch ON products(batch_id);
        CREATE INDEX IF NOT EXISTS idx_products_sku ON products(sku);
        CREATE INDEX IF NOT EXISTS idx_products_row_hash ON products(row_hash);

        CREATE TABLE IF NOT EXISTS findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            product_id INTEGER,
            sku TEXT,
            field TEXT,
            type TEXT NOT NULL,
            severity TEXT NOT NULL,
            description TEXT,
            evidence TEXT,
            confidence REAL,
            source TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            suggested_fix TEXT,
            meta_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(batch_id) REFERENCES batches(id) ON DELETE CASCADE,
            FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_findings_batch ON findings(batch_id);
        CREATE INDEX IF NOT EXISTS idx_findings_product ON findings(product_id);
        CREATE INDEX IF NOT EXISTS idx_findings_type ON findings(batch_id, type);

        -- legacy table (kept so old batches still load; new code writes findings)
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

        CREATE TABLE IF NOT EXISTS evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER,
            golden_name TEXT,
            precision REAL,
            recall REAL,
            report_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS link_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            input_name TEXT,
            input_path TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            summary_json TEXT DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS link_rows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            row_index INTEGER,
            sku TEXT,
            source_url TEXT,
            image_url TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            error TEXT,
            result_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(job_id) REFERENCES link_jobs(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_link_rows_job ON link_rows(job_id);
        CREATE INDEX IF NOT EXISTS idx_link_rows_status ON link_rows(job_id, status);

        -- Persisted incomplete/failed item ledger for Link Import retries.
        -- stage: price | translation | marketing | images
        -- status: open | resolved
        CREATE TABLE IF NOT EXISTS link_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            row_id INTEGER,
            row_index INTEGER,
            sku TEXT,
            stage TEXT NOT NULL,
            target TEXT,
            target_key TEXT NOT NULL,
            reason_code TEXT,
            message TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_attempt_at TEXT,
            resolved_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(row_id, stage, target_key),
            FOREIGN KEY(job_id) REFERENCES link_jobs(id) ON DELETE CASCADE,
            FOREIGN KEY(row_id) REFERENCES link_rows(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_link_failures_job ON link_failures(job_id, status);
        CREATE INDEX IF NOT EXISTS idx_link_failures_stage ON link_failures(job_id, stage, status);
        CREATE INDEX IF NOT EXISTS idx_link_failures_row ON link_failures(row_id, status);

        -- Append-only retry history (missing-items retry, row retry, full job rerun).
        -- scope: job | row | full
        -- status: queued | running | done | error
        CREATE TABLE IF NOT EXISTS link_retry_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            scope TEXT NOT NULL DEFAULT 'job',
            row_index INTEGER,
            status TEXT NOT NULL DEFAULT 'queued',
            requested_at TEXT NOT NULL,
            finished_at TEXT,
            retried_rows INTEGER NOT NULL DEFAULT 0,
            failures_before INTEGER NOT NULL DEFAULT 0,
            failures_after INTEGER NOT NULL DEFAULT 0,
            ai_calls INTEGER NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            meta_json TEXT DEFAULT '{}',
            FOREIGN KEY(job_id) REFERENCES link_jobs(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_link_retry_events_job ON link_retry_events(job_id, id);
        CREATE INDEX IF NOT EXISTS idx_link_retry_events_status ON link_retry_events(status);

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            username TEXT,
            name TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
        CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

        -- Saved column-mapping presets for the Template Transfer feature.
        CREATE TABLE IF NOT EXISTS template_presets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL UNIQUE,
            template_headers_json TEXT DEFAULT '[]',
            entries_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    _ensure_columns(conn, "batches", {
        "excel_path": "TEXT",
    })
    _ensure_columns(conn, "products", {
        "sheet_name": "TEXT",
        "sale_price": "REAL",
        "has_sale": "INTEGER",
        "extra_json": "TEXT DEFAULT '{}'",
        "image_paths_json": "TEXT DEFAULT '[]'",
    })

    _ensure_columns(conn, "users", {
        "username": "TEXT",
        "phone": "TEXT DEFAULT ''",
        "permissions_json": "TEXT DEFAULT '[]'",
        "is_super": "INTEGER NOT NULL DEFAULT 0",
        "must_change_password": "INTEGER NOT NULL DEFAULT 0",
    })
    # Backfill usernames for pre-existing accounts (login accepts username or email).
    existing_users = conn.execute(
        "SELECT id, email FROM users WHERE username IS NULL OR trim(username)=''"
    ).fetchall()
    for u in existing_users:
        base = (u["email"] or "").split("@")[0].strip().lower() or f"user{u['id']}"
        candidate = base
        n = 1
        while conn.execute(
            "SELECT 1 FROM users WHERE lower(coalesce(username,''))=lower(?) AND id!=?",
            (candidate, u["id"]),
        ).fetchone():
            n += 1
            candidate = f"{base}{n}"
        conn.execute("UPDATE users SET username=? WHERE id=?", (candidate, u["id"]))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(lower(username)) "
        "WHERE username IS NOT NULL AND username != ''"
    )
    conn.commit()
    conn.close()


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def q(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def q1(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Findings helpers
# ---------------------------------------------------------------------------

def add_finding(
    conn: sqlite3.Connection,
    batch_id: int,
    product_id: int | None,
    sku: str | None,
    field: str | None,
    ftype: str,
    severity: str,
    description: str,
    evidence: str | None = None,
    confidence: float | None = None,
    source: str = "rule",
    suggested_fix: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    """Insert a finding, de-duplicating on (batch, product, field, type)."""
    row = q1(
        conn,
        "SELECT id FROM findings WHERE batch_id=? AND ifnull(product_id,0)=ifnull(?,0) AND ifnull(field,'')=ifnull(?,'') AND type=?",
        (batch_id, product_id, field or "", ftype),
    )
    payload = json.dumps(meta or {}, ensure_ascii=False)
    if row:
        conn.execute(
            "UPDATE findings SET severity=?, description=?, evidence=?, confidence=?, source=?, suggested_fix=?, meta_json=?, sku=? WHERE id=?",
            (severity, description, evidence, confidence, source, suggested_fix, payload, sku, row["id"]),
        )
        return
    conn.execute(
        """INSERT INTO findings(batch_id,product_id,sku,field,type,severity,description,evidence,confidence,source,status,suggested_fix,meta_json,created_at)
             VALUES(?,?,?,?,?,?,?,?,?,?,'open',?,?,?)""",
        (batch_id, product_id, sku, field, ftype, severity, description, evidence, confidence, source, suggested_fix, payload, utc_now()),
    )


def get_findings(conn: sqlite3.Connection, batch_id: int, include_rejected: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM findings WHERE batch_id=?"
    if not include_rejected:
        sql += " AND status!='rejected'"
    sql += " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, id"
    return q(conn, sql, (batch_id,))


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



def link_job_create(conn: sqlite3.Connection, input_name: str, input_path: str, summary: dict[str, Any] | None = None) -> int:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO link_jobs(created_at,input_name,input_path,status,summary_json) VALUES(?,?,?,?,?)",
        (utc_now(), input_name, input_path, 'pending', json.dumps(summary or {}, ensure_ascii=False)),
    )
    return int(cur.lastrowid)


def link_job_update(conn: sqlite3.Connection, job_id: int, *, status: str | None = None, summary: dict[str, Any] | None = None) -> None:
    row = q1(conn, "SELECT summary_json FROM link_jobs WHERE id=?", (job_id,))
    if not row:
        return
    cur_summary = {}
    try:
        cur_summary = json.loads(row.get('summary_json') or '{}')
    except Exception:
        cur_summary = {}
    if summary:
        cur_summary.update(summary)
    if status is None:
        conn.execute("UPDATE link_jobs SET summary_json=? WHERE id=?", (json.dumps(cur_summary, ensure_ascii=False), job_id))
    else:
        conn.execute("UPDATE link_jobs SET status=?, summary_json=? WHERE id=?", (status, json.dumps(cur_summary, ensure_ascii=False), job_id))


def link_row_upsert(conn: sqlite3.Connection, job_id: int, row_index: int, sku: str | None, source_url: str | None, image_url: str | None, result: dict[str, Any], status: str, error: str | None = None) -> int:
    existing = q1(conn, "SELECT id FROM link_rows WHERE job_id=? AND row_index=?", (job_id, row_index))
    payload = json.dumps(result or {}, ensure_ascii=False, default=str)
    if existing:
        conn.execute(
            "UPDATE link_rows SET sku=?, source_url=?, image_url=?, status=?, error=?, result_json=? WHERE id=?",
            (sku, source_url, image_url, status, error, payload, existing['id']),
        )
        return int(existing['id'])
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO link_rows(job_id,row_index,sku,source_url,image_url,status,error,result_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (job_id, row_index, sku, source_url, image_url, status, error, payload, utc_now()),
    )
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Link failure ledger helpers (incomplete items + retry tracking)
# ---------------------------------------------------------------------------

def link_failure_upsert(
    conn: sqlite3.Connection,
    job_id: int,
    row_id: int,
    row_index: int | None,
    sku: str | None,
    stage: str,
    target: str | None,
    target_key: str,
    reason_code: str | None,
    message: str | None,
) -> tuple[int, bool]:
    """Insert or refresh an open failure. Returns (id, created_or_reopened)."""
    now = utc_now()
    existing = q1(
        conn,
        "SELECT id, status FROM link_failures WHERE row_id=? AND stage=? AND target_key=?",
        (row_id, stage, target_key),
    )
    if existing:
        reopened = existing.get("status") != "open"
        conn.execute(
            """UPDATE link_failures
               SET job_id=?, row_index=?, sku=?, target=?, reason_code=?, message=?,
                   status='open', resolved_at=NULL, updated_at=?
               WHERE id=?""",
            (job_id, row_index, sku, target, reason_code, message, now, existing["id"]),
        )
        return int(existing["id"]), reopened
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO link_failures(
               job_id, row_id, row_index, sku, stage, target, target_key,
               reason_code, message, status, attempts, created_at, updated_at
           ) VALUES(?,?,?,?,?,?,?,?,?,'open',0,?,?)""",
        (job_id, row_id, row_index, sku, stage, target, target_key, reason_code, message, now, now),
    )
    return int(cur.lastrowid), True


def link_failure_attempt(
    conn: sqlite3.Connection,
    failure_id: int,
    reason_code: str | None = None,
    message: str | None = None,
) -> None:
    now = utc_now()
    sets = ["attempts=attempts+1", "last_attempt_at=?", "updated_at=?"]
    args: list[Any] = [now, now]
    if reason_code is not None:
        sets.append("reason_code=?")
        args.append(reason_code)
    if message is not None:
        sets.append("message=?")
        args.append(message)
    args.append(int(failure_id))
    conn.execute(f"UPDATE link_failures SET {', '.join(sets)} WHERE id=?", tuple(args))


def link_failure_resolve(conn: sqlite3.Connection, failure_id: int) -> None:
    now = utc_now()
    conn.execute(
        "UPDATE link_failures SET status='resolved', resolved_at=coalesce(resolved_at, ?), updated_at=? WHERE id=?",
        (now, now, int(failure_id)),
    )


def link_failure_resolve_stale(conn: sqlite3.Connection, row_id: int, keep_keys: set[tuple[str, str]]) -> int:
    open_rows = q(
        conn,
        "SELECT id, stage, target_key FROM link_failures WHERE row_id=? AND status='open'",
        (row_id,),
    )
    resolved = 0
    for f in open_rows:
        if (f.get("stage"), f.get("target_key")) not in keep_keys:
            link_failure_resolve(conn, int(f["id"]))
            resolved += 1
    return resolved


def link_failures_list(
    conn: sqlite3.Connection,
    job_id: int,
    status: str | None = None,
    stage: str | None = None,
    row_id: int | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM link_failures WHERE job_id=?"
    args: list[Any] = [int(job_id)]
    if status:
        sql += " AND status=?"
        args.append(status)
    if stage:
        sql += " AND stage=?"
        args.append(stage)
    if row_id is not None:
        sql += " AND row_id=?"
        args.append(int(row_id))
    sql += " ORDER BY row_index, stage, id"
    return q(conn, sql, tuple(args))


def link_failure_get(conn: sqlite3.Connection, failure_id: int) -> dict[str, Any] | None:
    return q1(conn, "SELECT * FROM link_failures WHERE id=?", (int(failure_id),))


def link_failure_counts(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    grouped = q(
        conn,
        """SELECT status, stage, COUNT(*) AS n, COALESCE(SUM(attempts), 0) AS attempts
           FROM link_failures WHERE job_id=?
           GROUP BY status, stage""",
        (int(job_id),),
    )
    open_by_stage: dict[str, int] = {}
    open_total = 0
    resolved_total = 0
    attempts_total = 0
    for g in grouped:
        n = int(g.get("n") or 0)
        attempts_total += int(g.get("attempts") or 0)
        if g.get("status") == "open":
            open_total += n
            st = str(g.get("stage") or "")
            open_by_stage[st] = open_by_stage.get(st, 0) + n
        elif g.get("status") == "resolved":
            resolved_total += n
    row = q1(
        conn,
        "SELECT COUNT(DISTINCT row_id) AS n FROM link_failures WHERE job_id=? AND status='open'",
        (int(job_id),),
    )
    return {
        "open": open_total,
        "resolved": resolved_total,
        "rows": int((row or {}).get("n") or 0),
        "by_stage": open_by_stage,
        "attempts": attempts_total,
    }


# ---------------------------------------------------------------------------
# Link retry history (log) helpers
# ---------------------------------------------------------------------------

_RETRY_EVENT_FIELDS = {
    "status", "finished_at", "retried_rows", "failures_before",
    "failures_after", "ai_calls", "total_tokens", "error", "meta_json",
}


def link_retry_event_create(
    conn: sqlite3.Connection,
    job_id: int,
    scope: str,
    row_index: int | None = None,
    failures_before: int = 0,
    meta: dict[str, Any] | None = None,
    status: str = "queued",
) -> int:
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO link_retry_events(
               job_id, scope, row_index, status, requested_at, failures_before, meta_json
           ) VALUES(?,?,?,?,?,?,?)""",
        (
            int(job_id), str(scope), row_index, str(status), utc_now(),
            int(failures_before or 0), json.dumps(meta or {}, ensure_ascii=False, default=str),
        ),
    )
    return int(cur.lastrowid)


def link_retry_event_update(conn: sqlite3.Connection, event_id: int, **fields: Any) -> None:
    pairs: list[str] = []
    args: list[Any] = []
    for k, v in fields.items():
        if k not in _RETRY_EVENT_FIELDS:
            continue
        if k == "meta_json" and not isinstance(v, str):
            v = json.dumps(v or {}, ensure_ascii=False, default=str)
        pairs.append(f"{k}=?")
        args.append(v)
    if not pairs:
        return
    args.append(int(event_id))
    conn.execute(f"UPDATE link_retry_events SET {', '.join(pairs)} WHERE id=?", tuple(args))


def link_retry_events_list(
    conn: sqlite3.Connection,
    job_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    lim = max(1, min(int(limit), 1000))
    if job_id is not None:
        rows = q(
            conn,
            "SELECT * FROM link_retry_events WHERE job_id=? ORDER BY id DESC LIMIT ?",
            (int(job_id), lim),
        )
    else:
        rows = q(
            conn,
            "SELECT * FROM link_retry_events ORDER BY id DESC LIMIT ?",
            (lim,),
        )
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["meta"] = json.loads(d.get("meta_json") or "{}")
        except Exception:
            d["meta"] = {}
        out.append(d)
    return out

