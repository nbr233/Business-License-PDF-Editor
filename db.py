"""Database layer for accounts, 18-character activation keys, single-device sessions, and presence.

Uses PostgreSQL via DATABASE_URL in production (e.g. Render), with a local SQLite
fallback only when DATABASE_URL is not set during local development.
"""

from __future__ import annotations

import json
import logging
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
ACTIVE_TTL_SECONDS = 45
_DB_LOCK = Lock()
_PG_POOL: Any = None
_PG_POOL_PID: int | None = None
_PG_POOL_LOCK = Lock()
_LAST_PRUNE_AT: float = 0.0
_CACHE_LOCK = Lock()
_SETTINGS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_ACTIVE_PLANS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
CACHE_TTL_SECONDS = 15.0
MAX_SUBSCRIPTION_PLANS = 3

DEFAULT_SETTINGS: dict[str, str] = {
    "trial_duration_hours": "3",
    "currency": "BDT",
    "payment_phone": "",
    "payment_methods": "bKash, Nagad, Rocket",
    "payment_instructions": "Send the exact plan amount to the payment number below and submit your Transaction ID (TXID) and sender phone number for verification.",
    "payment_extra_details": "",
}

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
                maxconn=20,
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
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS phone TEXT NOT NULL DEFAULT ''"
            )
            cur.execute(
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS trial_used BOOLEAN NOT NULL DEFAULT FALSE"
            )
            cur.execute(
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS trial_started_at DOUBLE PRECISION"
            )
            cur.execute(
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS trial_expires_at DOUBLE PRECISION"
            )
            cur.execute(
                "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS allowed_templates TEXT"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subscription_plans (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    price DOUBLE PRECISION NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    features_json TEXT NOT NULL DEFAULT '[]',
                    badge TEXT NOT NULL DEFAULT '',
                    display_order INTEGER NOT NULL DEFAULT 1,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id SERIAL PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    plan_id INTEGER,
                    plan_name TEXT NOT NULL,
                    plan_price DOUBLE PRECISION NOT NULL DEFAULT 0,
                    plan_currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'expired', 'rejected', 'suspended')),
                    is_trial BOOLEAN NOT NULL DEFAULT FALSE,
                    starts_at DOUBLE PRECISION,
                    expires_at DOUBLE PRECISION,
                    source TEXT NOT NULL DEFAULT 'payment',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS payment_submissions (
                    id SERIAL PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    plan_id INTEGER,
                    plan_name TEXT NOT NULL,
                    amount DOUBLE PRECISION NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL,
                    txid TEXT NOT NULL,
                    payment_phone TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'verified', 'rejected')) DEFAULT 'pending',
                    rejection_reason TEXT NOT NULL DEFAULT '',
                    reviewed_by INTEGER,
                    reviewed_at DOUBLE PRECISION,
                    subscription_id INTEGER,
                    created_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS payment_methods (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    account_number TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL DEFAULT '',
                    qr_image BYTEA,
                    qr_mime TEXT NOT NULL DEFAULT '',
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    display_order INTEGER NOT NULL DEFAULT 1,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS recovery_rate_limits (
                    id SERIAL PRIMARY KEY,
                    rate_key TEXT NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL
                )
                """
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
            if "phone" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
            if "trial_used" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN trial_used INTEGER NOT NULL DEFAULT 0")
            if "trial_started_at" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN trial_started_at REAL")
            if "trial_expires_at" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN trial_expires_at REAL")
            if "allowed_templates" not in cols:
                cur.execute("ALTER TABLE accounts ADD COLUMN allowed_templates TEXT")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subscription_plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    features_json TEXT NOT NULL DEFAULT '[]',
                    badge TEXT NOT NULL DEFAULT '',
                    display_order INTEGER NOT NULL DEFAULT 1,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    plan_id INTEGER,
                    plan_name TEXT NOT NULL,
                    plan_price REAL NOT NULL DEFAULT 0,
                    plan_currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'expired', 'rejected', 'suspended')),
                    is_trial INTEGER NOT NULL DEFAULT 0,
                    starts_at REAL,
                    expires_at REAL,
                    source TEXT NOT NULL DEFAULT 'payment',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS payment_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    plan_id INTEGER,
                    plan_name TEXT NOT NULL,
                    amount REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'BDT',
                    duration_days INTEGER NOT NULL,
                    txid TEXT NOT NULL,
                    payment_phone TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'verified', 'rejected')) DEFAULT 'pending',
                    rejection_reason TEXT NOT NULL DEFAULT '',
                    reviewed_by INTEGER,
                    reviewed_at REAL,
                    subscription_id INTEGER,
                    created_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS recovery_rate_limits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rate_key TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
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
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS payment_methods (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    account_number TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL DEFAULT '',
                    qr_image BLOB,
                    qr_mime TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    display_order INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

        # Database-level guarantee that no two accounts share an activation key or username
        cur.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_activation_key "
            "ON accounts (activation_key)"
        )
        cur.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_userid_lower "
            "ON accounts (LOWER(userid))"
        )
        cur.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_txid_lower "
            "ON payment_submissions (LOWER(txid))"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_subscriptions_account_status "
            "ON subscriptions (account_id, status, expires_at)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_payments_account_status "
            "ON payment_submissions (account_id, status)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_payments_created_at "
            "ON payment_submissions (created_at)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_recovery_rate_key "
            "ON recovery_rate_limits (rate_key, created_at)"
        )

        # Seed default settings without overwriting existing values
        seed_ts = time.time()
        for skey, sval in DEFAULT_SETTINGS.items():
            if pg:
                cur.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES (%s, %s, %s) ON CONFLICT (key) DO NOTHING",
                    (skey, sval, seed_ts),
                )
            else:
                cur.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (skey, sval, seed_ts),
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


def parse_allowed_templates(raw: Any) -> list[str] | None:
    """Parse allowed_templates column. None means unrestricted (all templates allowed)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, list):
        return [str(x).strip().lower() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception:
            return None
        if isinstance(data, list):
            return [str(x).strip().lower() for x in data if str(x).strip()]
    return None


def set_account_allowed_templates(account_id: int, allowed: list[str] | None) -> None:
    """Update allowed templates for a user. Pass None to allow all templates."""
    if allowed is None:
        raw_val: str | None = None
    else:
        cleaned: list[str] = []
        seen: set[str] = set()
        for s in allowed:
            slug = str(s).strip().lower()
            if slug and slug not in seen:
                seen.add(slug)
                cleaned.append(slug)
        raw_val = json.dumps(cleaned)
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("UPDATE accounts SET allowed_templates = ? WHERE id = ?", pg),
            (raw_val, account_id),
        )


def _row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_active"] = bool(d.get("is_active"))
    d["allowed_templates_list"] = parse_allowed_templates(d.get("allowed_templates"))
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


def _normalize_phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", (phone or "").strip())


def get_account_by_phone(phone: str) -> dict[str, Any] | None:
    target = _normalize_phone_digits(phone)
    if not target:
        return None
    with _db_cursor() as (cur, _pg):
        cur.execute("SELECT * FROM accounts WHERE phone IS NOT NULL AND TRIM(phone) <> ''")
        for r in cur.fetchall():
            d = _row_to_dict(r)
            if d and _normalize_phone_digits(d.get("phone") or "") == target:
                return d
    return None


def create_account(*, name: str, email: str, userid: str, role: str, phone: str = "") -> dict[str, Any]:
    """Create an admin or user with an auto-generated unique 18-character activation key."""
    clean_name = (name or "").strip()
    clean_email = (email or "").strip().lower()
    clean_userid = (userid or "").strip()
    clean_role = (role or "").strip().lower()
    clean_phone = (phone or "").strip()

    if clean_role not in ("admin", "user"):
        raise ValueError("Role must be 'admin' or 'user'.")
    if not clean_name or not clean_email or not clean_userid:
        raise ValueError("Name, Email, and User ID are required.")
    if not _EMAIL_RE.match(clean_email):
        raise ValueError("Please enter a valid email address.")
    if clean_phone and not _PHONE_RE.match(clean_phone):
        raise ValueError("Please enter a valid phone number.")
    duplicates: list[str] = []
    if get_account_by_userid(clean_userid) is not None:
        duplicates.append("Username")
    if get_accounts_by_email(clean_email):
        duplicates.append("Email")
    if clean_phone and get_account_by_phone(clean_phone) is not None:
        duplicates.append("Phone number")
    if duplicates:
        raise ValueError(f"{', '.join(duplicates)} already exists. Please use a unique value.")

    key = generate_activation_key()
    now = time.time()
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO accounts (name, email, phone, userid, role, activation_key, is_active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, %s)
                RETURNING *
                """,
                (clean_name, clean_email, clean_phone, clean_userid, clean_role, key, now),
            )
            return _row_to_dict(cur.fetchone())  # type: ignore[return-value]
        cur.execute(
            """
            INSERT INTO accounts (name, email, phone, userid, role, activation_key, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (clean_name, clean_email, clean_phone, clean_userid, clean_role, key, now),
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
    """Prune stale heartbeats (throttled), update/remove client_id, and return active user count."""
    global _LAST_PRUNE_AT
    now = time.time()
    cutoff = now - ACTIVE_TTL_SECONDS
    cid = (client_id or "").strip()[:128]
    uid = (userid or "").strip()[:128] or None
    should_prune = (now - _LAST_PRUNE_AT) >= 10.0

    with _db_cursor() as (cur, pg):
        if should_prune:
            cur.execute(
                _normalize_sql("DELETE FROM active_users WHERE last_seen < ?", pg),
                (cutoff,),
            )
            _LAST_PRUNE_AT = now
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
        cur.execute(
            _normalize_sql("SELECT COUNT(*) AS cnt FROM active_users WHERE last_seen >= ?", pg),
            (cutoff,),
        )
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


# ---------------------------------------------------------------------------
# App Settings (Trial Duration, Payment Settings) — In-Memory TTL Cached
# ---------------------------------------------------------------------------
def _invalidate_settings_cache() -> None:
    with _CACHE_LOCK:
        _SETTINGS_CACHE["ts"] = 0.0
        _SETTINGS_CACHE["data"] = None


def _invalidate_plans_cache() -> None:
    with _CACHE_LOCK:
        _ACTIVE_PLANS_CACHE["ts"] = 0.0
        _ACTIVE_PLANS_CACHE["data"] = None


def get_app_settings(*, force_refresh: bool = False) -> dict[str, str]:
    now = time.time()
    if not force_refresh:
        with _CACHE_LOCK:
            if _SETTINGS_CACHE["data"] is not None and (now - _SETTINGS_CACHE["ts"]) < CACHE_TTL_SECONDS:
                return dict(_SETTINGS_CACHE["data"])

    settings = dict(DEFAULT_SETTINGS)
    with _db_cursor() as (cur, _pg):
        cur.execute("SELECT key, value FROM app_settings")
        for row in cur.fetchall():
            if row is not None:
                k = row["key"] if isinstance(row, dict) else row[0]
                v = row["value"] if isinstance(row, dict) else row[1]
                settings[str(k)] = str(v)

    with _CACHE_LOCK:
        _SETTINGS_CACHE["ts"] = now
        _SETTINGS_CACHE["data"] = dict(settings)
    return settings


def update_app_settings(updates: dict[str, str]) -> dict[str, str]:
    now = time.time()
    with _db_cursor() as (cur, pg):
        for key, val in updates.items():
            if key not in DEFAULT_SETTINGS:
                continue
            sval = str(val if val is not None else "")
            if pg:
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (key) DO UPDATE
                    SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, sval, now),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (key) DO UPDATE
                    SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, sval, now),
                )
    _invalidate_settings_cache()
    return get_app_settings(force_refresh=True)


def get_trial_duration_hours() -> float:
    raw = get_app_settings().get("trial_duration_hours", "3")
    try:
        hours = float(raw)
        if hours < 0:
            return 0.0
        return min(hours, 720.0)  # cap at 30 days
    except (TypeError, ValueError):
        return 3.0


# ---------------------------------------------------------------------------
# User Registration, Recovery Lookup & Rate Limiting
# ---------------------------------------------------------------------------
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,40}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+\-\s()]{7,24}$")


def register_user_with_trial(
    *,
    email: str,
    phone: str,
    username: str,
    name: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Register a new user with unique username, unique 18-char key, and automatic free trial.

    Returns (account_dict, trial_subscription_dict_or_none).
    """
    clean_email = (email or "").strip().lower()
    clean_phone = (phone or "").strip()
    clean_username = (username or "").strip()
    clean_name = (name or clean_username).strip()

    if not clean_name:
        raise ValueError("Full name is required.")
    if not clean_email or not _EMAIL_RE.match(clean_email):
        raise ValueError("Please enter a valid email address.")
    if not clean_phone or not _PHONE_RE.match(clean_phone):
        raise ValueError("Please enter a valid phone number.")
    if not clean_username or not _USERNAME_RE.match(clean_username):
        raise ValueError(
            "Username must be 3-40 characters (letters, numbers, dot, underscore, or hyphen)."
        )
    duplicates: list[str] = []
    if get_account_by_userid(clean_username) is not None:
        duplicates.append("Username")
    if get_accounts_by_email(clean_email):
        duplicates.append("Email")
    if get_account_by_phone(clean_phone) is not None:
        duplicates.append("Phone number")
    if duplicates:
        raise ValueError(f"{', '.join(duplicates)} already exists. Please use a unique value.")

    trial_hours = get_trial_duration_hours()
    key = generate_activation_key()
    now = time.time()
    trial_expires = now + (trial_hours * 3600.0) if trial_hours > 0 else None

    try:
        with _db_cursor() as (cur, pg):
            if pg:
                cur.execute(
                    """
                    INSERT INTO accounts
                        (name, email, phone, userid, role, activation_key, is_active,
                         trial_used, trial_started_at, trial_expires_at, created_at)
                    VALUES (%s, %s, %s, %s, 'user', %s, TRUE, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        clean_name,
                        clean_email,
                        clean_phone,
                        clean_username,
                        key,
                        trial_hours > 0,
                        now if trial_hours > 0 else None,
                        trial_expires,
                        now,
                    ),
                )
                account = _row_to_dict(cur.fetchone())
            else:
                cur.execute(
                    """
                    INSERT INTO accounts
                        (name, email, phone, userid, role, activation_key, is_active,
                         trial_used, trial_started_at, trial_expires_at, created_at)
                    VALUES (?, ?, ?, ?, 'user', ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        clean_name,
                        clean_email,
                        clean_phone,
                        clean_username,
                        key,
                        1 if trial_hours > 0 else 0,
                        now if trial_hours > 0 else None,
                        trial_expires,
                        now,
                    ),
                )
                new_id = cur.lastrowid
                cur.execute("SELECT * FROM accounts WHERE id = ?", (new_id,))
                account = _row_to_dict(cur.fetchone())

            trial_sub = None
            if account and trial_hours > 0 and trial_expires is not None:
                label = (
                    f"Free Trial ({int(trial_hours)}h)"
                    if float(trial_hours).is_integer()
                    else f"Free Trial ({trial_hours:g}h)"
                )
                if pg:
                    cur.execute(
                        """
                        INSERT INTO subscriptions
                            (account_id, plan_id, plan_name, plan_price, plan_currency,
                             duration_days, status, is_trial, starts_at, expires_at,
                             source, notes, created_at, updated_at)
                        VALUES (%s, NULL, %s, 0, %s, 0, 'active', TRUE, %s, %s,
                                'trial', 'Auto-started on registration', %s, %s)
                        RETURNING *
                        """,
                        (account["id"], label, get_app_settings().get("currency", "BDT"), now, trial_expires, now, now),
                    )
                    trial_sub = _sub_row_to_dict(cur.fetchone())
                else:
                    cur.execute(
                        """
                        INSERT INTO subscriptions
                            (account_id, plan_id, plan_name, plan_price, plan_currency,
                             duration_days, status, is_trial, starts_at, expires_at,
                             source, notes, created_at, updated_at)
                        VALUES (?, NULL, ?, 0, ?, 0, 'active', 1, ?, ?,
                                'trial', 'Auto-started on registration', ?, ?)
                        """,
                        (account["id"], label, get_app_settings().get("currency", "BDT"), now, trial_expires, now, now),
                    )
                    sub_id = cur.lastrowid
                    cur.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,))
                    trial_sub = _sub_row_to_dict(cur.fetchone())

            return account, trial_sub  # type: ignore[return-value]
    except Exception as exc:
        msg = str(exc).lower()
        if "unique" in msg or "duplicate" in msg:
            raise ValueError("Username or account information already exists. Please try again.")
        raise


def get_account_by_activation_key(activation_key: str) -> dict[str, Any] | None:
    clean_key = (activation_key or "").strip()
    if not clean_key:
        return None
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM accounts WHERE activation_key = ?", pg),
            (clean_key,),
        )
        return _row_to_dict(cur.fetchone())


def get_accounts_by_email(email: str) -> list[dict[str, Any]]:
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return []
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM accounts WHERE LOWER(email) = LOWER(?) ORDER BY created_at DESC", pg),
            (clean_email,),
        )
        return [_row_to_dict(r) for r in cur.fetchall() if r is not None]


def check_and_record_rate_limit(
    rate_key: str, *, max_attempts: int = 5, window_seconds: int = 900
) -> bool:
    """Return True if allowed (and record attempt), False if rate limit exceeded."""
    now = time.time()
    cutoff = now - window_seconds
    clean_key = (rate_key or "unknown")[:160]
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM recovery_rate_limits WHERE created_at < ?", pg),
            (cutoff,),
        )
        cur.execute(
            _normalize_sql(
                "SELECT COUNT(*) AS cnt FROM recovery_rate_limits WHERE rate_key = ? AND created_at >= ?",
                pg,
            ),
            (clean_key, cutoff),
        )
        row = cur.fetchone()
        cnt = int(row["cnt"] if isinstance(row, dict) else row[0])
        if cnt >= max_attempts:
            return False
        cur.execute(
            _normalize_sql("INSERT INTO recovery_rate_limits (rate_key, created_at) VALUES (?, ?)", pg),
            (clean_key, now),
        )
        return True


# ---------------------------------------------------------------------------
# Subscription Plans (Max 3 Plans, Dynamic, In-Memory Cached)
# ---------------------------------------------------------------------------
def _plan_row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_active"] = bool(d.get("is_active", True))
    d["price"] = float(d.get("price") or 0.0)
    d["duration_days"] = int(d.get("duration_days") or 0)
    d["display_order"] = int(d.get("display_order") or 1)
    try:
        feats = json.loads(d.get("features_json") or "[]")
        d["features"] = [str(f).strip() for f in feats if str(f).strip()] if isinstance(feats, list) else []
    except Exception:
        d["features"] = []
    return d


def list_subscription_plans(*, active_only: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    if active_only:
        with _CACHE_LOCK:
            if _ACTIVE_PLANS_CACHE["data"] is not None and (now - _ACTIVE_PLANS_CACHE["ts"]) < CACHE_TTL_SECONDS:
                return [dict(p) for p in _ACTIVE_PLANS_CACHE["data"]]

    with _db_cursor() as (cur, pg):
        if active_only:
            active_val = True if pg else 1
            cur.execute(
                _normalize_sql(
                    "SELECT * FROM subscription_plans WHERE is_active = ? ORDER BY display_order ASC, id ASC",
                    pg,
                ),
                (active_val,),
            )
        else:
            cur.execute("SELECT * FROM subscription_plans ORDER BY display_order ASC, id ASC")
        plans = [_plan_row_to_dict(r) for r in cur.fetchall() if r is not None]

    if active_only:
        with _CACHE_LOCK:
            _ACTIVE_PLANS_CACHE["ts"] = now
            _ACTIVE_PLANS_CACHE["data"] = [dict(p) for p in plans]
    return plans  # type: ignore[return-value]


def get_subscription_plan_by_id(plan_id: int) -> dict[str, Any] | None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM subscription_plans WHERE id = ?", pg),
            (plan_id,),
        )
        return _plan_row_to_dict(cur.fetchone())


def create_subscription_plan(
    *,
    name: str,
    price: float,
    currency: str,
    duration_days: int,
    description: str = "",
    features: list[str] | None = None,
    badge: str = "",
    display_order: int = 1,
    is_active: bool = True,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Plan name is required.")
    if price < 0:
        raise ValueError("Plan price cannot be negative.")
    if duration_days < 1:
        raise ValueError("Duration must be at least 1 day.")

    clean_currency = (currency or "BDT").strip().upper()[:10] or "BDT"
    clean_feats = [str(f).strip() for f in (features or []) if str(f).strip()]
    now = time.time()

    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute("SELECT pg_advisory_xact_lock(84920174)")
        cur.execute("SELECT COUNT(*) AS cnt FROM subscription_plans")
        row = cur.fetchone()
        cnt = int(row["cnt"] if isinstance(row, dict) else row[0])
        if cnt >= MAX_SUBSCRIPTION_PLANS:
            raise ValueError(f"Maximum {MAX_SUBSCRIPTION_PLANS} subscription plans are allowed. Edit or delete an existing plan first.")

        if pg:
            cur.execute(
                """
                INSERT INTO subscription_plans
                    (name, price, currency, duration_days, description, features_json,
                     badge, display_order, is_active, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    clean_name,
                    float(price),
                    clean_currency,
                    int(duration_days),
                    (description or "").strip(),
                    json.dumps(clean_feats),
                    (badge or "").strip()[:40],
                    int(display_order or 1),
                    bool(is_active),
                    now,
                    now,
                ),
            )
            plan = _plan_row_to_dict(cur.fetchone())
        else:
            cur.execute(
                """
                INSERT INTO subscription_plans
                    (name, price, currency, duration_days, description, features_json,
                     badge, display_order, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_name,
                    float(price),
                    clean_currency,
                    int(duration_days),
                    (description or "").strip(),
                    json.dumps(clean_feats),
                    (badge or "").strip()[:40],
                    int(display_order or 1),
                    1 if is_active else 0,
                    now,
                    now,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM subscription_plans WHERE id = ?", (new_id,))
            plan = _plan_row_to_dict(cur.fetchone())

    _invalidate_plans_cache()
    return plan  # type: ignore[return-value]


def update_subscription_plan(
    plan_id: int,
    *,
    name: str,
    price: float,
    currency: str,
    duration_days: int,
    description: str = "",
    features: list[str] | None = None,
    badge: str = "",
    display_order: int = 1,
    is_active: bool = True,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Plan name is required.")
    if price < 0:
        raise ValueError("Plan price cannot be negative.")
    if duration_days < 1:
        raise ValueError("Duration must be at least 1 day.")

    clean_currency = (currency or "BDT").strip().upper()[:10] or "BDT"
    clean_feats = [str(f).strip() for f in (features or []) if str(f).strip()]
    now = time.time()

    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                """
                UPDATE subscription_plans
                SET name = ?, price = ?, currency = ?, duration_days = ?,
                    description = ?, features_json = ?, badge = ?,
                    display_order = ?, is_active = ?, updated_at = ?
                WHERE id = ?
                """,
                pg,
            ),
            (
                clean_name,
                float(price),
                clean_currency,
                int(duration_days),
                (description or "").strip(),
                json.dumps(clean_feats),
                (badge or "").strip()[:40],
                int(display_order or 1),
                bool(is_active) if pg else (1 if is_active else 0),
                now,
                plan_id,
            ),
        )
    _invalidate_plans_cache()
    updated = get_subscription_plan_by_id(plan_id)
    if not updated:
        raise ValueError("Plan not found.")
    return updated


def toggle_subscription_plan(plan_id: int) -> bool:
    plan = get_subscription_plan_by_id(plan_id)
    if not plan:
        raise ValueError("Plan not found.")
    new_state = not plan["is_active"]
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("UPDATE subscription_plans SET is_active = ?, updated_at = ? WHERE id = ?", pg),
            (new_state if pg else (1 if new_state else 0), time.time(), plan_id),
        )
    _invalidate_plans_cache()
    return new_state


def delete_subscription_plan(plan_id: int) -> None:
    """Safely delete a plan only if no subscription or payment record references it."""
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT COUNT(*) AS cnt FROM subscriptions WHERE plan_id = ?", pg),
            (plan_id,),
        )
        r1 = cur.fetchone()
        sub_cnt = int(r1["cnt"] if isinstance(r1, dict) else r1[0])

        cur.execute(
            _normalize_sql("SELECT COUNT(*) AS cnt FROM payment_submissions WHERE plan_id = ?", pg),
            (plan_id,),
        )
        r2 = cur.fetchone()
        pay_cnt = int(r2["cnt"] if isinstance(r2, dict) else r2[0])

        if sub_cnt > 0 or pay_cnt > 0:
            raise ValueError(
                "Cannot delete this plan because existing subscription or payment records reference it. Disable it instead."
            )
        cur.execute(
            _normalize_sql("DELETE FROM subscription_plans WHERE id = ?", pg),
            (plan_id,),
        )
    _invalidate_plans_cache()


# ---------------------------------------------------------------------------
# Subscriptions & Automatic Expiry Calculation
# ---------------------------------------------------------------------------
def _sub_row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_trial"] = bool(d.get("is_trial"))
    d["plan_price"] = float(d.get("plan_price") or 0.0)
    d["duration_days"] = int(d.get("duration_days") or 0)
    return d


def format_remaining_time(seconds: float) -> str:
    if seconds <= 0:
        return "Expired"
    total_sec = int(seconds)
    days = total_sec // 86400
    hours = (total_sec % 86400) // 3600
    mins = (total_sec % 3600) // 60
    if days >= 1:
        return f"{days}d {hours}h left"
    if hours >= 1:
        return f"{hours}h {mins}m left"
    return f"{max(1, mins)}m left"


def get_user_subscription_summary(account: dict[str, Any]) -> dict[str, Any]:
    """Compute live subscription status, auto-expire stale active subscriptions, and return summary."""
    now = time.time()
    account_id = int(account["id"])

    if account.get("role") == "admin":
        return {
            "has_access": True,
            "status": "active",
            "status_label": "Admin",
            "plan_name": "Administrator",
            "is_trial": False,
            "expires_at": None,
            "remaining_seconds": None,
            "remaining_days": None,
            "remaining_text": "Unlimited",
            "subscription_id": None,
            "has_pending_payment": False,
        }

    expired_ids: list[int] = []
    subs: list[dict[str, Any]] = []
    pending_payment = None

    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                """
                SELECT * FROM subscriptions
                WHERE account_id = ?
                ORDER BY
                    CASE status
                        WHEN 'active' THEN 1
                        WHEN 'suspended' THEN 2
                        WHEN 'pending' THEN 3
                        WHEN 'expired' THEN 4
                        ELSE 5
                    END,
                    COALESCE(expires_at, 0) DESC,
                    id DESC
                LIMIT 10
                """,
                pg,
            ),
            (account_id,),
        )
        for row in cur.fetchall():
            sd = _sub_row_to_dict(row)
            if not sd:
                continue
            if sd["status"] == "active" and sd.get("expires_at") and float(sd["expires_at"]) <= now:
                expired_ids.append(int(sd["id"]))
                sd["status"] = "expired"
            subs.append(sd)

        if expired_ids:
            for eid in expired_ids:
                cur.execute(
                    _normalize_sql(
                        "UPDATE subscriptions SET status = 'expired', updated_at = ? WHERE id = ? AND status = 'active'",
                        pg,
                    ),
                    (now, eid),
                )

        cur.execute(
            _normalize_sql(
                "SELECT id, plan_name, amount, currency, txid, created_at FROM payment_submissions WHERE account_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
                pg,
            ),
            (account_id,),
        )
        prow = cur.fetchone()
        pending_payment = dict(prow) if prow is not None else None

    # Find currently active non-expired subscription
    active_sub = next(
        (s for s in subs if s["status"] == "active" and (not s.get("expires_at") or float(s["expires_at"]) > now)),
        None,
    )
    if active_sub:
        exp = float(active_sub["expires_at"]) if active_sub.get("expires_at") else None
        rem_sec = max(0.0, exp - now) if exp else None
        rem_days = int((rem_sec + 86399) // 86400) if rem_sec is not None else None
        return {
            "has_access": True,
            "status": "active",
            "status_label": "Free Trial" if active_sub["is_trial"] else "Active",
            "plan_name": active_sub["plan_name"],
            "is_trial": active_sub["is_trial"],
            "expires_at": exp,
            "remaining_seconds": rem_sec,
            "remaining_days": rem_days,
            "remaining_text": format_remaining_time(rem_sec) if rem_sec is not None else "Active",
            "subscription_id": active_sub["id"],
            "has_pending_payment": pending_payment is not None,
            "pending_payment": pending_payment,
        }

    # No active sub — report latest relevant status
    latest = subs[0] if subs else None
    if pending_payment:
        status = "pending"
        label = "Pending Verification"
        plan_name = pending_payment["plan_name"]
    elif latest:
        status = latest["status"]
        label = status.title()
        plan_name = latest["plan_name"]
    else:
        status = "expired"
        label = "No Active Plan"
        plan_name = "None"

    return {
        "has_access": False,
        "status": status,
        "status_label": label,
        "plan_name": plan_name,
        "is_trial": bool(latest["is_trial"]) if latest else False,
        "expires_at": latest.get("expires_at") if latest else None,
        "remaining_seconds": 0.0,
        "remaining_days": 0,
        "remaining_text": "Expired" if status == "expired" else label,
        "subscription_id": latest["id"] if latest else None,
        "has_pending_payment": pending_payment is not None,
        "pending_payment": pending_payment,
    }


def list_user_subscriptions(account_id: int) -> list[dict[str, Any]]:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "SELECT * FROM subscriptions WHERE account_id = ? ORDER BY created_at DESC",
                pg,
            ),
            (account_id,),
        )
        return [_sub_row_to_dict(r) for r in cur.fetchall() if r is not None]  # type: ignore[return-value]


def list_all_subscriptions(*, limit: int = 200) -> list[dict[str, Any]]:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                """
                SELECT s.*, a.userid, a.name AS user_name, a.email AS user_email
                FROM subscriptions s
                JOIN accounts a ON a.id = s.account_id
                ORDER BY s.created_at DESC
                LIMIT ?
                """,
                pg,
            ),
            (limit,),
        )
        out = []
        for r in cur.fetchall():
            d = _sub_row_to_dict(r)
            if d:
                out.append(d)
        return out


def activate_manual_subscription(
    *,
    account_id: int,
    duration_days: int,
    plan_id: int | None = None,
    plan_name: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Manually activate a subscription for an account by number of days."""
    days = int(duration_days)
    if days < 1 or days > 3650:
        raise ValueError("Duration must be between 1 and 3650 days.")

    acc = get_account_by_id(account_id)
    if not acc:
        raise ValueError("Account not found.")

    currency = get_app_settings().get("currency", "BDT")
    price = 0.0
    resolved_name = (plan_name or f"Manual Plan ({days} days)").strip()
    resolved_plan_id = None
    if plan_id:
        plan = get_subscription_plan_by_id(int(plan_id))
        if plan:
            resolved_plan_id = plan["id"]
            resolved_name = plan["name"]
            price = plan["price"]
            currency = plan["currency"]

    now = time.time()
    expires_at = now + (days * 86400.0)
    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO subscriptions
                    (account_id, plan_id, plan_name, plan_price, plan_currency,
                     duration_days, status, is_trial, starts_at, expires_at,
                     source, notes, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'active', FALSE, %s, %s, 'manual', %s, %s, %s)
                RETURNING *
                """,
                (account_id, resolved_plan_id, resolved_name, price, currency, days, now, expires_at, notes.strip(), now, now),
            )
            return _sub_row_to_dict(cur.fetchone())  # type: ignore[return-value]
        cur.execute(
            """
            INSERT INTO subscriptions
                (account_id, plan_id, plan_name, plan_price, plan_currency,
                 duration_days, status, is_trial, starts_at, expires_at,
                 source, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, 'manual', ?, ?, ?)
            """,
            (account_id, resolved_plan_id, resolved_name, price, currency, days, now, expires_at, notes.strip(), now, now),
        )
        sid = cur.lastrowid
        cur.execute("SELECT * FROM subscriptions WHERE id = ?", (sid,))
        return _sub_row_to_dict(cur.fetchone())  # type: ignore[return-value]


def extend_user_subscription(account_id: int, extra_days: int) -> dict[str, Any]:
    """Extend the user's current active subscription (or create a new manual one if expired)."""
    days = int(extra_days)
    if days < 1 or days > 3650:
        raise ValueError("Extension days must be between 1 and 3650.")
    now = time.time()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                """
                SELECT * FROM subscriptions
                WHERE account_id = ? AND status = 'active'
                ORDER BY COALESCE(expires_at, 0) DESC
                LIMIT 1
                """,
                pg,
            ),
            (account_id,),
        )
        row = cur.fetchone()
        if row:
            sub = _sub_row_to_dict(row)
            base_exp = max(now, float(sub["expires_at"] or now))  # type: ignore[index]
            new_exp = base_exp + (days * 86400.0)
            new_dur = int(sub["duration_days"] or 0) + days  # type: ignore[index]
            cur.execute(
                _normalize_sql(
                    "UPDATE subscriptions SET expires_at = ?, duration_days = ?, updated_at = ? WHERE id = ?",
                    pg,
                ),
                (new_exp, new_dur, now, sub["id"]),  # type: ignore[index]
            )
            cur.execute(
                _normalize_sql("SELECT * FROM subscriptions WHERE id = ?", pg),
                (sub["id"],),  # type: ignore[index]
            )
            return _sub_row_to_dict(cur.fetchone())  # type: ignore[return-value]
    return activate_manual_subscription(
        account_id=account_id,
        duration_days=days,
        notes=f"Extended/Activated by admin (+{days} days)",
    )


def set_subscription_status(subscription_id: int, status: str) -> None:
    if status not in ("pending", "active", "expired", "rejected", "suspended"):
        raise ValueError("Invalid subscription status.")
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE subscriptions SET status = ?, updated_at = ? WHERE id = ?",
                pg,
            ),
            (status, time.time(), subscription_id),
        )


def suspend_user_active_subscriptions(account_id: int) -> int:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE subscriptions SET status = 'suspended', updated_at = ? WHERE account_id = ? AND status = 'active'",
                pg,
            ),
            (time.time(), account_id),
        )
        return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
# Payment Submissions & Admin Verification (Atomic Transactions)
# ---------------------------------------------------------------------------
def _payment_row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["amount"] = float(d.get("amount") or 0.0)
    d["duration_days"] = int(d.get("duration_days") or 0)
    return d


def submit_payment_request(
    *,
    account_id: int,
    plan_id: int,
    txid: str,
    payment_phone: str,
) -> dict[str, Any]:
    """Create a Pending payment submission with snapshot of plan details and duplicate TXID guard."""
    clean_txid = (txid or "").strip().upper()
    clean_phone = (payment_phone or "").strip()
    if len(clean_txid) < 4 or len(clean_txid) > 80:
        raise ValueError("Please enter a valid Transaction ID (TXID).")
    if not clean_phone or not _PHONE_RE.match(clean_phone):
        raise ValueError("Please enter a valid payment sender phone number.")

    plan = get_subscription_plan_by_id(int(plan_id))
    if not plan or not plan["is_active"]:
        raise ValueError("Selected subscription plan is not available.")

    now = time.time()
    try:
        with _db_cursor() as (cur, pg):
            cur.execute(
                _normalize_sql(
                    "SELECT id FROM payment_submissions WHERE LOWER(txid) = LOWER(?)",
                    pg,
                ),
                (clean_txid,),
            )
            if cur.fetchone() is not None:
                raise ValueError("This Transaction ID (TXID) has already been submitted.")

            cur.execute(
                _normalize_sql(
                    "SELECT id FROM payment_submissions WHERE account_id = ? AND status = 'pending'",
                    pg,
                ),
                (account_id,),
            )
            if cur.fetchone() is not None:
                raise ValueError(
                    "You already have a pending payment waiting for verification. Please wait for admin review."
                )

            if pg:
                cur.execute(
                    """
                    INSERT INTO payment_submissions
                        (account_id, plan_id, plan_name, amount, currency, duration_days,
                         txid, payment_phone, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s)
                    RETURNING *
                    """,
                    (
                        account_id,
                        plan["id"],
                        plan["name"],
                        plan["price"],
                        plan["currency"],
                        plan["duration_days"],
                        clean_txid,
                        clean_phone,
                        now,
                    ),
                )
                return _payment_row_to_dict(cur.fetchone())  # type: ignore[return-value]
            cur.execute(
                """
                INSERT INTO payment_submissions
                    (account_id, plan_id, plan_name, amount, currency, duration_days,
                     txid, payment_phone, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    account_id,
                    plan["id"],
                    plan["name"],
                    plan["price"],
                    plan["currency"],
                    plan["duration_days"],
                    clean_txid,
                    clean_phone,
                    now,
                ),
            )
            pid = cur.lastrowid
            cur.execute("SELECT * FROM payment_submissions WHERE id = ?", (pid,))
            return _payment_row_to_dict(cur.fetchone())  # type: ignore[return-value]
    except Exception as exc:
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise ValueError("This Transaction ID (TXID) has already been submitted.")
        raise


def list_payment_submissions(
    *,
    status_filter: str = "",
    search: str = "",
    limit: int = 200,
) -> list[dict[str, Any]]:
    where = []
    params: list[Any] = []
    sf = (status_filter or "").strip().lower()
    if sf in ("pending", "verified", "rejected"):
        where.append("p.status = ?")
        params.append(sf)
    sq = (search or "").strip()
    if sq:
        like = f"%{sq}%"
        where.append("(LOWER(a.userid) LIKE LOWER(?) OR LOWER(a.email) LIKE LOWER(?) OR LOWER(p.txid) LIKE LOWER(?) OR LOWER(p.payment_phone) LIKE LOWER(?) OR LOWER(p.plan_name) LIKE LOWER(?))")
        params.extend([like, like, like, like, like])
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    params.append(int(limit))

    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                f"""
                SELECT p.*, a.userid, a.name AS user_name, a.email AS user_email
                FROM payment_submissions p
                JOIN accounts a ON a.id = p.account_id
                {where_sql}
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                pg,
            ),
            tuple(params),
        )
        return [_payment_row_to_dict(r) for r in cur.fetchall() if r is not None]  # type: ignore[return-value]


def list_user_payments(account_id: int) -> list[dict[str, Any]]:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "SELECT * FROM payment_submissions WHERE account_id = ? ORDER BY created_at DESC",
                pg,
            ),
            (account_id,),
        )
        return [_payment_row_to_dict(r) for r in cur.fetchall() if r is not None]  # type: ignore[return-value]


def verify_payment_and_activate(payment_id: int, admin_id: int) -> dict[str, Any]:
    """Atomically mark a pending payment verified and activate the subscription using its snapshot."""
    now = time.time()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT * FROM payment_submissions WHERE id = ?", pg),
            (payment_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("Payment submission not found.")
        pay = _payment_row_to_dict(row)
        assert pay is not None
        if pay["status"] != "pending":
            raise ValueError(f"Payment has already been {pay['status']}.")

        # Extend from existing active non-trial expiry if present; else start now
        cur.execute(
            _normalize_sql(
                """
                SELECT expires_at FROM subscriptions
                WHERE account_id = ? AND status = 'active' AND expires_at > ?
                ORDER BY expires_at DESC LIMIT 1
                """,
                pg,
            ),
            (pay["account_id"], now),
        )
        active_row = cur.fetchone()
        if active_row:
            active_exp = float(active_row["expires_at"] if isinstance(active_row, dict) else active_row[0])
            start_ts = active_exp
        else:
            start_ts = now
        expires_at = start_ts + (int(pay["duration_days"]) * 86400.0)

        if pg:
            cur.execute(
                """
                INSERT INTO subscriptions
                    (account_id, plan_id, plan_name, plan_price, plan_currency,
                     duration_days, status, is_trial, starts_at, expires_at,
                     source, notes, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'active', FALSE, %s, %s,
                        'payment', %s, %s, %s)
                RETURNING id
                """,
                (
                    pay["account_id"],
                    pay["plan_id"],
                    pay["plan_name"],
                    pay["amount"],
                    pay["currency"],
                    pay["duration_days"],
                    now,
                    expires_at,
                    f"TXID: {pay['txid']}",
                    now,
                    now,
                ),
            )
            sub_id = int(cur.fetchone()["id"])
        else:
            cur.execute(
                """
                INSERT INTO subscriptions
                    (account_id, plan_id, plan_name, plan_price, plan_currency,
                     duration_days, status, is_trial, starts_at, expires_at,
                     source, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?,
                        'payment', ?, ?, ?)
                """,
                (
                    pay["account_id"],
                    pay["plan_id"],
                    pay["plan_name"],
                    pay["amount"],
                    pay["currency"],
                    pay["duration_days"],
                    now,
                    expires_at,
                    f"TXID: {pay['txid']}",
                    now,
                    now,
                ),
            )
            sub_id = int(cur.lastrowid)

        cur.execute(
            _normalize_sql(
                """
                UPDATE payment_submissions
                SET status = 'verified', reviewed_by = ?, reviewed_at = ?, subscription_id = ?
                WHERE id = ? AND status = 'pending'
                """,
                pg,
            ),
            (admin_id, now, sub_id, payment_id),
        )
        return {"payment_id": payment_id, "subscription_id": sub_id, "expires_at": expires_at}


def reject_payment_request(payment_id: int, admin_id: int, reason: str = "") -> None:
    now = time.time()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("SELECT status FROM payment_submissions WHERE id = ?", pg),
            (payment_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("Payment submission not found.")
        st = row["status"] if isinstance(row, dict) else row[0]
        if st != "pending":
            raise ValueError(f"Payment has already been {st}.")
        cur.execute(
            _normalize_sql(
                """
                UPDATE payment_submissions
                SET status = 'rejected', rejection_reason = ?, reviewed_by = ?, reviewed_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                pg,
            ),
            ((reason or "").strip()[:300], admin_id, now, payment_id),
        )


def _normalize_payment_method_row(row: Any, *, include_qr: bool = False) -> dict[str, Any] | None:
    d = _row_to_dict(row)
    if not d:
        return None
    d["is_active"] = bool(d.get("is_active"))
    d["display_order"] = int(d.get("display_order") or 1)
    if include_qr:
        raw_qr = d.get("qr_image")
        if raw_qr is not None:
            d["qr_image"] = bytes(raw_qr)
        d["has_qr"] = bool(d.get("qr_image"))
    else:
        d["has_qr"] = bool(d.pop("has_qr", False) or d.get("qr_mime"))
        d.pop("qr_image", None)
    return d


def list_payment_methods(*, active_only: bool = False, include_qr: bool = False) -> list[dict[str, Any]]:
    cols = (
        "id, name, account_number, instructions, qr_image, qr_mime, is_active, display_order, created_at, updated_at"
        if include_qr
        else "id, name, account_number, instructions, (qr_image IS NOT NULL) AS has_qr, qr_mime, is_active, display_order, created_at, updated_at"
    )
    where = "WHERE is_active = ?" if active_only else ""
    with _db_cursor() as (cur, pg):
        if active_only:
            cur.execute(
                _normalize_sql(f"SELECT {cols} FROM payment_methods {where} ORDER BY display_order ASC, id ASC", pg),
                (True if pg else 1,),
            )
        else:
            cur.execute(f"SELECT {cols} FROM payment_methods ORDER BY display_order ASC, id ASC")
        out = []
        for r in cur.fetchall():
            item = _normalize_payment_method_row(r, include_qr=include_qr)
            if item:
                out.append(item)
        return out


def get_payment_method_by_id(method_id: int, *, include_qr: bool = False) -> dict[str, Any] | None:
    cols = (
        "id, name, account_number, instructions, qr_image, qr_mime, is_active, display_order, created_at, updated_at"
        if include_qr
        else "id, name, account_number, instructions, (qr_image IS NOT NULL) AS has_qr, qr_mime, is_active, display_order, created_at, updated_at"
    )
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(f"SELECT {cols} FROM payment_methods WHERE id = ?", pg),
            (method_id,),
        )
        return _normalize_payment_method_row(cur.fetchone(), include_qr=include_qr)


def create_payment_method(
    *,
    name: str,
    account_number: str,
    instructions: str = "",
    qr_image: bytes | None = None,
    qr_mime: str = "",
    is_active: bool = True,
    display_order: int = 1,
) -> dict[str, Any]:
    clean_name = (name or "").strip()[:80]
    clean_number = (account_number or "").strip()[:120]
    clean_instructions = (instructions or "").strip()[:1500]
    if not clean_name:
        raise ValueError("Payment method name is required.")
    if not clean_number:
        raise ValueError("Payment / Account number is required.")
    order_val = max(1, min(999, int(display_order or 1)))
    now = time.time()
    qr_val = bytes(qr_image) if qr_image else None
    mime_val = (qr_mime or "").strip()[:60] if qr_val else ""

    with _db_cursor() as (cur, pg):
        if pg:
            cur.execute(
                """
                INSERT INTO payment_methods
                    (name, account_number, instructions, qr_image, qr_mime, is_active, display_order, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, account_number, instructions, (qr_image IS NOT NULL) AS has_qr, qr_mime, is_active, display_order, created_at, updated_at
                """,
                (clean_name, clean_number, clean_instructions, qr_val, mime_val, bool(is_active), order_val, now, now),
            )
            return _normalize_payment_method_row(cur.fetchone(), include_qr=False)  # type: ignore[return-value]
        cur.execute(
            """
            INSERT INTO payment_methods
                (name, account_number, instructions, qr_image, qr_mime, is_active, display_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_name, clean_number, clean_instructions, qr_val, mime_val, 1 if is_active else 0, order_val, now, now),
        )
        new_id = cur.lastrowid
        cur.execute(
            "SELECT id, name, account_number, instructions, (qr_image IS NOT NULL) AS has_qr, qr_mime, is_active, display_order, created_at, updated_at FROM payment_methods WHERE id = ?",
            (new_id,),
        )
        return _normalize_payment_method_row(cur.fetchone(), include_qr=False)  # type: ignore[return-value]


def update_payment_method(
    method_id: int,
    *,
    name: str,
    account_number: str,
    instructions: str = "",
    qr_image: bytes | None = None,
    qr_mime: str = "",
    remove_qr: bool = False,
    is_active: bool = True,
    display_order: int = 1,
) -> dict[str, Any]:
    existing = get_payment_method_by_id(method_id, include_qr=False)
    if not existing:
        raise ValueError("Payment method not found.")
    clean_name = (name or "").strip()[:80]
    clean_number = (account_number or "").strip()[:120]
    clean_instructions = (instructions or "").strip()[:1500]
    if not clean_name:
        raise ValueError("Payment method name is required.")
    if not clean_number:
        raise ValueError("Payment / Account number is required.")
    order_val = max(1, min(999, int(display_order or 1)))
    now = time.time()

    with _db_cursor() as (cur, pg):
        active_val = bool(is_active) if pg else (1 if is_active else 0)
        if qr_image:
            cur.execute(
                _normalize_sql(
                    """
                    UPDATE payment_methods
                    SET name = ?, account_number = ?, instructions = ?, qr_image = ?, qr_mime = ?,
                        is_active = ?, display_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    pg,
                ),
                (clean_name, clean_number, clean_instructions, bytes(qr_image), (qr_mime or "").strip()[:60], active_val, order_val, now, method_id),
            )
        elif remove_qr:
            cur.execute(
                _normalize_sql(
                    """
                    UPDATE payment_methods
                    SET name = ?, account_number = ?, instructions = ?, qr_image = NULL, qr_mime = '',
                        is_active = ?, display_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    pg,
                ),
                (clean_name, clean_number, clean_instructions, active_val, order_val, now, method_id),
            )
        else:
            cur.execute(
                _normalize_sql(
                    """
                    UPDATE payment_methods
                    SET name = ?, account_number = ?, instructions = ?,
                        is_active = ?, display_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    pg,
                ),
                (clean_name, clean_number, clean_instructions, active_val, order_val, now, method_id),
            )
        cur.execute(
            _normalize_sql(
                "SELECT id, name, account_number, instructions, (qr_image IS NOT NULL) AS has_qr, qr_mime, is_active, display_order, created_at, updated_at FROM payment_methods WHERE id = ?",
                pg,
            ),
            (method_id,),
        )
        result = _normalize_payment_method_row(cur.fetchone(), include_qr=False)  # type: ignore[return-value]
    if qr_image or remove_qr:
        _reclaim_sqlite_storage()
    return result


def _reclaim_sqlite_storage() -> None:
    """Immediately reclaim freed DB file space on SQLite after deleting/replacing QR blobs."""
    if is_postgres_configured():
        return
    try:
        conn = sqlite3.connect(LOCAL_SQLITE_PATH, timeout=5.0)
        try:
            conn.execute("VACUUM")
        finally:
            conn.close()
    except Exception:
        logging.exception("SQLite VACUUM failed after QR cleanup")


def toggle_payment_method(method_id: int) -> bool:
    existing = get_payment_method_by_id(method_id, include_qr=False)
    if not existing:
        raise ValueError("Payment method not found.")
    new_state = not existing["is_active"]
    now = time.time()
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql(
                "UPDATE payment_methods SET is_active = ?, updated_at = ? WHERE id = ?",
                pg,
            ),
            ((new_state if pg else (1 if new_state else 0)), now, method_id),
        )
    return new_state


def delete_payment_method(method_id: int) -> None:
    with _db_cursor() as (cur, pg):
        cur.execute(
            _normalize_sql("DELETE FROM payment_methods WHERE id = ?", pg),
            (method_id,),
        )
    _reclaim_sqlite_storage()
