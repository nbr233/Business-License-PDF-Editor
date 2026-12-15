"""Database layer for accounts, 18-character activation keys, single-device sessions, and presence.

Uses PostgreSQL via DATABASE_URL in production (e.g. Render), with a local SQLite
fallback only when DATABASE_URL is not set during local development.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import string
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Any, Iterator

try:
    import psycopg2
    import psycopg2.extras
    import psycopg2.pool
except ImportError:  # pragma: no cover
    psycopg2 = None

BASE_DIR = Path(__file__).resolve().parent
LOCAL_SQLITE_PATH = BASE_DIR / "local_dev.db"
ACTIVE_TTL_SECONDS = 15
_DB_LOCK = Lock()
_PG_POOL: Any = None
_PG_POOL_PID: int | None = None
_PG_POOL_LOCK = Lock()

# ---------------------------------------------------------------------------
# Activation key settings
# ---------------------------------------------------------------------------
KEY_LENGTH = 18
KEY_UPPER = string.ascii_uppercase
KEY_LOWER = string.ascii_lowercase
KEY_DIGITS = string.digits
KEY_SPECIAL = "!@#$%^&*-_+="
KEY_ALL = KEY_UPPER + KEY_LOWER + KEY_DIGITS + KEY_SPECIAL


def _build_random_key() -> str:
    """18 chars: at least 1 uppercase, 1 lowercase, 1 digit and 1 special character."""
    chars = [
        secrets.choice(KEY_UPPER),
        secrets.choice(KEY_LOWER),
        secrets.choice(KEY_DIGITS),
        secrets.choice(KEY_SPECIAL),
    ]
    chars += [secrets.choice(KEY_ALL) for _ in range(KEY_LENGTH - len(chars))]
    # Cryptographically secure shuffle so required chars are not always at the start
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _key_exists(key: str) -> bool:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT 1 FROM accounts WHERE activation_key = ?", pg),
            (key,),
        )
        return cur.fetchone() is not None


def generate_activation_key() -> str:
    """Generate a unique 18-character key (upper, lower, digit, special).

    NOTE: Do not call this inside an open `with _db_cursor()` block.
    """
    for _ in range(50):
        key = _build_random_key()
        if not _key_exists(key):
            return key
    raise RuntimeError("Could not generate a unique activation key.")


def _get_database_url() -> str:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres_configured() -> bool:
    return bool(_get_database_url())


def _normalize_sql(sql: str, use_postgres: bool) -> str:
    if use_postgres:
        return sql.replace("?", "%s")
    return sql


def _get_pg_pool(db_url: str) -> Any:
    global _PG_POOL, _PG_POOL_PID
    pid = os.getpid()
    if _PG_POOL is not None and _PG_POOL_PID == pid:
        return _PG_POOL
    with _PG_POOL_LOCK:
        if _PG_POOL is None or _PG_POOL_PID != pid:
            _PG_POOL = psycopg2.pool.ThreadedConnectionPool(
                minconn=1,
                maxconn=10,
                dsn=db_url,
                connect_timeout=10,
            )
            _PG_POOL_PID = pid
    return _PG_POOL


@contextmanager
def _db_cursor() -> Iterator[tuple[Any, bool]]:
    db_url = _get_database_url()
    if db_url:
        if psycopg2 is None:
            raise RuntimeError("psycopg2-binary is required when DATABASE_URL is set.")
        pool = _get_pg_pool(db_url)
        conn = pool.getconn()
        # Discard dead/closed pooled connections (e.g. after idle DB restart)
        try:
            if conn.closed:
                raise psycopg2.InterfaceError("closed connection")
            with conn.cursor() as ping_cur:
                ping_cur.execute("SELECT 1")
            conn.rollback()
        except Exception:
            pool.putconn(conn, close=True)
            conn = pool.getconn()

        broken = False
        try:
            with conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    yield cur, True
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            broken = True
            raise
        finally:
            pool.putconn(conn, close=broken or bool(conn.closed))
    else:
        with _DB_LOCK:
            conn = sqlite3.connect(LOCAL_SQLITE_PATH, timeout=5.0)
            conn.row_factory = sqlite3.Row
            try:
                cur = conn.cursor()
                yield cur, False
                conn.commit()
            finally:
                conn.close()


def ping_db() -> bool:
    """Verify database connectivity."""
    try:
        with _db_cursor() as (cur, _pg):
            cur.execute("SELECT 1")
            cur.fetchone()
        return True
    except Exception:
        return False


def init_db() -> None:
    """Create required tables and seed an initial admin if none exists."""
    with _db_cursor() as (cur, pg):
        if pg:
            # Serialize DDL across concurrent Gunicorn workers to prevent pg_type race
            cur.execute("SELECT pg_advisory_xact_lock(84920173)")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    userid TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
                    activation_key TEXT NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    active_session_token TEXT,
                    active_tab_id TEXT,
                    last_seen DOUBLE PRECISION,
                    created_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS active_tab_id TEXT"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS active_users (
                    client_id TEXT PRIMARY KEY,
                    userid TEXT,
                    last_seen DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_templates (
                    id SERIAL PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    country_name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    pdf_bytes BYTEA NOT NULL,
                    fields_json TEXT NOT NULL DEFAULT '[]',
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_more_values (
                    account_id INTEGER NOT NULL,
                    template_slug TEXT NOT NULL,
                    values_json TEXT NOT NULL DEFAULT '{}',
                    updated_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (account_id, template_slug)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_fonts (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    font_bytes BYTEA NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL
                )
                """
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    userid TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
                    activation_key TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    active_session_token TEXT,
                    active_tab_id TEXT,
                    last_seen REAL,
                    created_at REAL NOT NULL
                )
                """
            )
            cur.execute("PRAGMA table_info(accounts)")
            cols = {r[1] for r in cur.fetchall()}
            if "active_tab_id" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN active_tab_id TEXT")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS active_users (
                    client_id TEXT PRIMARY KEY,
                    userid TEXT,
                    last_seen REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    country_name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    pdf_bytes BLOB NOT NULL,
                    fields_json TEXT NOT NULL DEFAULT '[]',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_more_values (
                    account_id INTEGER NOT NULL,
                    template_slug TEXT NOT NULL,
                    values_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (account_id, template_slug)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_fonts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    font_bytes BLOB NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

        # Database-level guarantee that no two accounts share an activation key
        cur.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_activation_key "
            "ON accounts (activation_key)"
        )

        cur.execute("SELECT COUNT(*) AS cnt FROM accounts WHERE role = 'admin'")
        row = cur.fetchone()
        admin_count = int(row["cnt"] if isinstance(row, dict) else row[0])
        if admin_count == 0:
            admin_userid = (os.environ.get("INITIAL_ADMIN_USERID") or "admin").strip()
            admin_key = (
                os.environ.get("INITIAL_ADMIN_KEY") or "100000000000000001"
            ).strip()
            admin_name = (os.environ.get("INITIAL_ADMIN_NAME") or "Super Admin").strip()
            admin_email = (
                os.environ.get("INITIAL_ADMIN_EMAIL") or "admin@example.com"
            ).strip()
            if pg:
                sql = """
                INSERT INTO accounts (name, email, userid, role, activation_key, is_active, created_at)
                VALUES (%s, %s, %s, 'admin', %s, TRUE, %s)
                ON CONFLICT (userid) DO NOTHING
                """
            else:
                sql = """
                INSERT OR IGNORE INTO accounts (name, email, userid, role, activation_key, is_active, created_at)
                VALUES (?, ?, ?, 'admin', ?, 1, ?)
                """
            cur.execute(
                sql,
                (
                    admin_name,
                    admin_email,
                    admin_userid,
                    admin_key,
                    time.time(),
                ),
            )


def _row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_active"] = bool(d.get("is_active"))
    return d


def get_account_by_id(account_id: int) -> dict[str, Any] | None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM accounts WHERE id = ?", pg),
            (account_id,),
        )
        return _row_to_dict(cur.fetchone())


def get_account_by_userid(userid: str) -> dict[str, Any] | None:
    clean_id = (userid or "").strip()
    if not clean_id:
        return None
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM accounts WHERE LOWER(userid) = LOWER(?)", pg),
            (clean_id,),
        )
        return _row_to_dict(cur.fetchone())


def authenticate_account(userid: str, activation_key: str) -> tuple[dict[str, Any] | None, str | None]:
    """Validate userid + activation_key. Returns (account, error_message)."""
    clean_id = (userid or "").strip()
    clean_key = (activation_key or "").strip()
    if not clean_id or not clean_key:
        return None, "Please enter both User ID and Activation Key."

    account = get_account_by_userid(clean_id)
    # Encode to bytes so compare_digest works with any Unicode/special characters
    if not account or not secrets.compare_digest(
        account["activation_key"].encode("utf-8"), clean_key.encode("utf-8")
    ):
        return None, "Invalid User ID or Activation Key."

    if not account["is_active"]:
        return None, "This account has been deactivated by an administrator."

    return account, None


def start_user_session(account_id: int, tab_id: str | None = None) -> str:
    """Issue a new single-device/single-tab session token, invalidating prior sessions."""
    token = secrets.token_urlsafe(32)
    clean_tab = (tab_id or "").strip()[:128] or None
    now = time.time()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE accounts SET active_session_token = ?, active_tab_id = ?, last_seen = ? WHERE id = ?",
                pg,
            ),
            (token, clean_tab, now, account_id),
        )
    return token


def clear_account_session(account_id: int, expected_token: str | None = None) -> None:
    """Clear active_session_token and active_tab_id."""
    with _db_cursor() as (cur, pg):
        if expected_token is not None:
            cur.execute(
                _normalize_sql(
                    "UPDATE accounts SET active_session_token = NULL, active_tab_id = NULL "
                    "WHERE id = ? AND active_session_token = ?",
                    pg,
                ),
                (account_id, expected_token),
            )
        else:
            cur.execute(
                _normalize_sql(
                    "UPDATE accounts SET active_session_token = NULL, active_tab_id = NULL WHERE id = ?",
                    pg,
                ),
                (account_id,),
            )


def touch_account_last_seen(account_id: int) -> None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("UPDATE accounts SET last_seen = ? WHERE id = ?", pg),
            (time.time(), account_id),
        )


def create_account(*, name: str, email: str, userid: str, role: str) -> dict[str, Any]:
    """Create an admin or user with an auto-generated unique 18-character activation key."""
    clean_name = (name or "").strip()
    clean_email = (email or "").strip()
    clean_userid = (userid or "").strip()
    clean_role = (role or "").strip().lower()

    if clean_role not in ("admin", "user"):
        raise ValueError("Role must be 'admin' or 'user'.")
    if not clean_name or not clean_email or not clean_userid:
        raise ValueError("Name, Email, and User ID are required.")
    if get_account_by_userid(clean_userid) is not None:
        raise ValueError(f"User ID '{clean_userid}' already exists.")

    key = generate_activation_key()
    now = time.time()
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO accounts (name, email, userid, role, activation_key, is_active, created_at)
                VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                RETURNING *
                """,
                (clean_name, clean_email, clean_userid, clean_role, key, now),
            )
            return _row_to_dict(cur.fetchone())  # type: ignore[return-value]
        cur.execute(
            """
            INSERT INTO accounts (name, email, userid, role, activation_key, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (clean_name, clean_email, clean_userid, clean_role, key, now),
        )
        new_id = cur.lastrowid
        cur.execute("SELECT * FROM accounts WHERE id = ?", (new_id,))
        return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


def list_accounts() -> list[dict[str, Any]]:
    with _db_cursor() as (cur, _pg):
        cur.execute("SELECT * FROM accounts ORDER BY role ASC, created_at DESC")
        return [_row_to_dict(r) for r in cur.fetchall() if r is not None]


def regenerate_account_key(account_id: int) -> str:
    new_key = generate_activation_key()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE accounts SET activation_key = ?, active_session_token = NULL, active_tab_id = NULL WHERE id = ?",
                pg,
            ),
            (new_key, account_id),
        )
    return new_key


def toggle_account_active(account_id: int) -> bool:
    acc = get_account_by_id(account_id)
    if not acc:
        raise ValueError("Account not found.")
    new_state = not acc["is_active"]
    with _db_cursor() as (cur, pg):
        if new_state:
            cur.execute(
                _normalize_sql("UPDATE accounts SET is_active = ? WHERE id = ?", pg),
                (True if pg else 1, account_id),
            )
        else:
            cur.execute(
                _normalize_sql(
                    "UPDATE accounts SET is_active = ?, active_session_token = NULL, active_tab_id = NULL WHERE id = ?",
                    pg,
                ),
                (False if pg else 0, account_id),
            )
    return new_state


def delete_account(account_id: int) -> None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM accounts WHERE id = ?", pg),
            (account_id,),
        )


def update_active_users(
    client_id: str | None = None,
    *,
    userid: str | None = None,
    remove: bool = False,
) -> int:
    """Prune stale heartbeats, update/remove client_id, and return active user count."""
    now = time.time()
    cutoff = now - ACTIVE_TTL_SECONDS
    cid = (client_id or "").strip()[:128]
    uid = (userid or "").strip()[:128] or None

    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM active_users WHERE last_seen < ?", pg),
            (cutoff,),
        )
        if cid:
            if remove:
                cur.execute(
                    _normalize_sql("DELETE FROM active_users WHERE client_id = ?", pg),
                    (cid,),
                )
            else:
                if pg:
                    cur.execute(
                        """
                        INSERT INTO active_users (client_id, userid, last_seen)
                        VALUES (%s, %s, %s)
                        ON CONFLICT(client_id) DO UPDATE
                        SET userid = excluded.userid, last_seen = excluded.last_seen
                        """,
                        (cid, uid, now),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO active_users (client_id, userid, last_seen)
                        VALUES (?, ?, ?)
                        ON CONFLICT(client_id) DO UPDATE
                        SET userid = excluded.userid, last_seen = excluded.last_seen
                        """,
                        (cid, uid, now),
                    )
        cur.execute("SELECT COUNT(*) AS cnt FROM active_users")
        row = cur.fetchone()
        return int(row["cnt"] if isinstance(row, dict) else row[0])


def slugify_country(country_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (country_name or "").strip().lower()).strip("-")
    return slug or "custom"


def _template_row_to_dict(row: Any, include_pdf: bool = True) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_active"] = bool(d.get("is_active", True))
    if include_pdf and "pdf_bytes" in d and d["pdf_bytes"] is not None:
        d["pdf_bytes"] = bytes(d["pdf_bytes"])
    try:
        d["fields"] = json.loads(d.get("fields_json") or "[]")
    except Exception:
        d["fields"] = []
    return d


def create_custom_template(
    *,
    country_name: str,
    original_filename: str,
    pdf_bytes: bytes,
    fields_config: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    clean_country = (country_name or "").strip()
    if not clean_country:
        raise ValueError("Country name is required.")
    base_slug = slugify_country(clean_country)
    if base_slug == "dubai":
        raise ValueError("'Dubai' is already used by the built-in template. Choose another country name.")

    slug = base_slug
    suffix = 2
    while get_custom_template_by_slug(slug, include_pdf=False) is not None:
        slug = f"{base_slug}-{suffix}"
        suffix += 1

    now = time.time()
    fields_json = json.dumps(fields_config or [])
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO custom_templates
                    (slug, country_name, original_filename, pdf_bytes, fields_json, is_active, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
                RETURNING *
                """,
                (
                    slug,
                    clean_country,
                    original_filename or "template.pdf",
                    psycopg2.Binary(pdf_bytes),
                    fields_json,
                    now,
                    now,
                ),
            )
            return _template_row_to_dict(cur.fetchone(), include_pdf=True)  # type: ignore[return-value]
        cur.execute(
            """
            INSERT INTO custom_templates
                (slug, country_name, original_filename, pdf_bytes, fields_json, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                slug,
                clean_country,
                original_filename or "template.pdf",
                sqlite3.Binary(pdf_bytes),
                fields_json,
                now,
                now,
            ),
        )
        new_id = cur.lastrowid
        cur.execute("SELECT * FROM custom_templates WHERE id = ?", (new_id,))
        return _template_row_to_dict(cur.fetchone(), include_pdf=True)  # type: ignore[return-value]


def list_custom_templates(*, include_pdf: bool = False) -> list[dict[str, Any]]:
    cols = (
        "*"
        if include_pdf
        else "id, slug, country_name, original_filename, fields_json, is_active, created_at, updated_at"
    )
    with _db_cursor() as (cur, _pg):
        cur.execute(f"SELECT {cols} FROM custom_templates ORDER BY created_at DESC")
        return [
            _template_row_to_dict(r, include_pdf=include_pdf)
            for r in cur.fetchall()
            if r is not None
        ]  # type: ignore[misc]


def get_custom_template_by_id(
    template_id: int, *, include_pdf: bool = True
) -> dict[str, Any] | None:
    cols = (
        "*"
        if include_pdf
        else "id, slug, country_name, original_filename, fields_json, is_active, created_at, updated_at"
    )
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(f"SELECT {cols} FROM custom_templates WHERE id = ?", pg),
            (template_id,),
        )
        return _template_row_to_dict(cur.fetchone(), include_pdf=include_pdf)


def get_custom_template_by_slug(
    slug: str, *, include_pdf: bool = True
) -> dict[str, Any] | None:
    clean_slug = (slug or "").strip().lower()
    if not clean_slug:
        return None
    cols = (
        "*"
        if include_pdf
        else "id, slug, country_name, original_filename, fields_json, is_active, created_at, updated_at"
    )
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(f"SELECT {cols} FROM custom_templates WHERE slug = ?", pg),
            (clean_slug,),
        )
        return _template_row_to_dict(cur.fetchone(), include_pdf=include_pdf)


def update_custom_template(
    template_id: int, *, country_name: str, fields_config: list[dict[str, Any]]
) -> dict[str, Any]:
    clean_country = (country_name or "").strip()
    if not clean_country:
        raise ValueError("Country name is required.")
    if slugify_country(clean_country) == "dubai":
        raise ValueError("'Dubai' is reserved for the built-in template.")
    now = time.time()
    fields_json = json.dumps(fields_config)
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE custom_templates SET country_name = ?, fields_json = ?, updated_at = ? WHERE id = ?",
                pg,
            ),
            (clean_country, fields_json, now, template_id),
        )
    updated = get_custom_template_by_id(template_id, include_pdf=False)
    if not updated:
        raise ValueError("Template not found.")
    return updated


def delete_custom_template(template_id: int) -> None:
    tmpl = get_custom_template_by_id(template_id, include_pdf=False)
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM custom_templates WHERE id = ?", pg),
            (template_id,),
        )
        if tmpl:
            cur.execute(
                _normalize_sql("DELETE FROM user_more_values WHERE template_slug = ?", pg),
                (tmpl["slug"],),
            )


def get_user_more_values(account_id: int, template_slug: str) -> dict[str, str]:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "SELECT values_json FROM user_more_values WHERE account_id = ? AND template_slug = ?",
                pg,
            ),
            (account_id, template_slug),
        )
        row = cur.fetchone()
        if not row:
            return {}
        raw = row["values_json"] if isinstance(row, dict) else row[0]
        try:
            data = json.loads(raw or "{}")
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except Exception:
            return {}


def save_user_more_values(
    account_id: int, template_slug: str, values: dict[str, str]
) -> None:
    now = time.time()
    clean = {str(k): str(v) for k, v in (values or {}).items()}
    payload = json.dumps(clean)
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO user_more_values (account_id, template_slug, values_json, updated_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (account_id, template_slug) DO UPDATE
                SET values_json = excluded.values_json, updated_at = excluded.updated_at
                """,
                (account_id, template_slug, payload, now),
            )
        else:
            cur.execute(
                """
                INSERT INTO user_more_values (account_id, template_slug, values_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (account_id, template_slug) DO UPDATE
                SET values_json = excluded.values_json, updated_at = excluded.updated_at
                """,
                (account_id, template_slug, payload, now),
            )


def create_custom_font(
    *, name: str, original_filename: str, font_bytes: bytes
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Font name is required.")
    if not font_bytes:
        raise ValueError("Font file is empty.")
    now = time.time()
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO custom_fonts (name, original_filename, font_bytes, created_at)
                VALUES (%s, %s, %s, %s)
                RETURNING id, name, original_filename, created_at
                """,
                (clean_name, original_filename or "font.ttf", psycopg2.Binary(font_bytes), now),
            )
            return dict(cur.fetchone())
        cur.execute(
            """
            INSERT INTO custom_fonts (name, original_filename, font_bytes, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (clean_name, original_filename or "font.ttf", sqlite3.Binary(font_bytes), now),
        )
        return {
            "id": cur.lastrowid,
            "name": clean_name,
            "original_filename": original_filename or "font.ttf",
            "created_at": now,
        }


def list_custom_fonts(*, include_bytes: bool = False) -> list[dict[str, Any]]:
    cols = "*" if include_bytes else "id, name, original_filename, created_at"
    with _db_cursor() as (cur, _pg):
        cur.execute(f"SELECT {cols} FROM custom_fonts ORDER BY created_at DESC")
        out = []
        for row in cur.fetchall():
            if row is None:
                continue
            d = dict(row)
            if include_bytes and "font_bytes" in d and d["font_bytes"] is not None:
                d["font_bytes"] = bytes(d["font_bytes"])
            out.append(d)
        return out


def delete_custom_font(font_id: int) -> None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM custom_fonts WHERE id = ?", pg),
            (font_id,),
        )