"""
One SQLite database (WAL mode) holds everything of N8M-Groupware:

* settings, users, sessions, audit, kv      – administration, logins, protocol
* mail_*                                    – aliases, signatures, shared mailboxes, groups, permissions, automatic
                                              replies, rules, app passwords, OAuth of the mail programs
* auth_mfa, auth_recovery, auth_passkeys    – second factor (TOTP, recovery codes, passkeys)
* eas_devices, eas_state, ews_state         – phones (ActiveSync) and EWS programs

Mails themselves live in the Maildirs of Dovecot, calendars and address books in the Radicale store (<data>/dav).

Maintenance (n8_dbmaint.py): once a week check, incremental VACUUM, ANALYZE/optimize, WAL checkpoint – DB.maintain().
Encryption (n8_dbcrypt.py): with a key the file is a SQLCipher database (AES-256).
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable, List, Optional

from . import n8_dbcrypt, n8_dbmaint

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',      -- superadmin | admin | user
    display_name  TEXT NOT NULL DEFAULT '',
    disabled      INTEGER NOT NULL DEFAULT 0,
    default_pw    INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL,
    last_login    REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    ip         TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    action   TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    detail   TEXT NOT NULL DEFAULT '',
    ip       TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_aliases (       -- 2.38: own mail aliases per user (mailcfg.py), freely editable by admins
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    address    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS eas_devices (        -- 2.52: 📱 Exchange ActiveSync devices (eas.py) – one row per user and device
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    device_id TEXT NOT NULL,
    device_type TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    friendly TEXT NOT NULL DEFAULT '',
    os TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    policy_key INTEGER NOT NULL DEFAULT 0,
    pending_key INTEGER NOT NULL DEFAULT 0,
    blocked INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    last_ip TEXT NOT NULL DEFAULT '',
    last_cmd TEXT NOT NULL DEFAULT '',
    last_sync REAL NOT NULL DEFAULT 0,
    ping TEXT NOT NULL DEFAULT '',
    last_sync_req BLOB,
    UNIQUE (username, device_id)
);
CREATE TABLE IF NOT EXISTS eas_state (          -- 2.52: sync keys and what a device already has, per collection ('' = folder list)
    device INTEGER NOT NULL,
    collection TEXT NOT NULL,
    synckey TEXT NOT NULL,
    data TEXT NOT NULL,
    created REAL NOT NULL,
    PRIMARY KEY (device, collection, synckey)
);
CREATE TABLE IF NOT EXISTS ews_state (          -- 2.56: 🧭 EWS – sync states (SyncFolderItems/Hierarchy) and pull subscriptions
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT NOT NULL,
    folder     TEXT NOT NULL,                 -- folder id, '__h' = folder list, '__sub' = subscription
    token      TEXT NOT NULL UNIQUE,
    data       TEXT NOT NULL,
    created    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ews_state_user ON ews_state(username, folder, created);
CREATE TABLE IF NOT EXISTS mail_signatures (    -- 2.38: signatures of the webmail, kept on the server (per user)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    html       TEXT NOT NULL DEFAULT '',
    def_new    INTEGER NOT NULL DEFAULT 0,
    def_reply  INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_oof (           -- 2.55: 🏖️ automatic replies like Exchange (mailrules.py, Sieve vacation)
    user_id       INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    state         INTEGER NOT NULL DEFAULT 0,          -- 0 off, 1 on, 2 only between start_ts and end_ts
    start_ts      REAL NOT NULL DEFAULT 0,
    end_ts        REAL NOT NULL DEFAULT 0,
    subject       TEXT NOT NULL DEFAULT '',
    internal      TEXT NOT NULL DEFAULT '',            -- reply to senders of the own mail domains
    external      TEXT NOT NULL DEFAULT '',            -- reply to everybody else
    external_mode INTEGER NOT NULL DEFAULT 2,          -- 0 nobody outside, 1 only own contacts, 2 everybody
    updated_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_rules (         -- 2.55: 📋 rules like Outlook, run by the mail server (mailrules.py, Sieve)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL DEFAULT 0,
    name       TEXT NOT NULL DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    match      TEXT NOT NULL DEFAULT 'all',          -- all | any
    conditions TEXT NOT NULL DEFAULT '[]',           -- JSON
    actions    TEXT NOT NULL DEFAULT '[]',           -- JSON
    stop       INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_mfa (           -- 2.57: 🛡️ second factor of a user (mfa.py): TOTP app, password lock for mail programs
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    totp_secret TEXT NOT NULL DEFAULT '',            -- base32, only while switched on (or being set up)
    totp_on     INTEGER NOT NULL DEFAULT 0,
    totp_step   INTEGER NOT NULL DEFAULT 0,          -- last used 30-second step – a code works only once
    mail_pw_off INTEGER NOT NULL DEFAULT 0,          -- 1: mail programs only with app password or OAuth, not with the password
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_recovery (       -- 2.57: one-time recovery codes (only the SHA-256)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    hash       TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_passkeys (       -- 2.57: 🔑 FIDO2 security keys and passkeys (WebAuthn, webauthn.py)
    id          TEXT PRIMARY KEY,                    -- credential id (base64url)
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL DEFAULT '',
    public_key  TEXT NOT NULL,                       -- COSE key (base64url)
    alg         INTEGER NOT NULL,
    sign_count  INTEGER NOT NULL DEFAULT 0,
    aaguid      TEXT NOT NULL DEFAULT '',
    transports  TEXT NOT NULL DEFAULT '[]',
    rp_id       TEXT NOT NULL DEFAULT '',
    uv          INTEGER NOT NULL DEFAULT 0,          -- checked PIN / fingerprint at registration → usable alone (passkey)
    backup      INTEGER NOT NULL DEFAULT 0,          -- synced passkey (iCloud, Google, 1Password …)
    created_at  REAL NOT NULL,
    last_used   REAL
);
CREATE TABLE IF NOT EXISTS mail_app_passwords (  -- 2.57: app passwords for mail programs (IMAP, SMTP, ActiveSync, EWS, DAV)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL DEFAULT '',
    hash       TEXT NOT NULL UNIQUE,                 -- SHA-256 of the password (random, 80 bit)
    hint       TEXT NOT NULL DEFAULT '',             -- last 4 characters
    mail_hash  TEXT NOT NULL DEFAULT '',             -- SHA512-CRYPT for Dovecot (IMAP/SMTP), see mailctl.py
    created_at REAL NOT NULL,
    last_used  REAL,
    last_proto TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_oauth_clients (  -- 2.57: OAuth clients of N8 Mail (mail programs, apps; RFC 7591 or built in)
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL DEFAULT '',
    redirect_uris TEXT NOT NULL DEFAULT '[]',
    created_at    REAL NOT NULL,
    created_ip    TEXT NOT NULL DEFAULT '',
    last_used     REAL
);
CREATE TABLE IF NOT EXISTS mail_oauth_grants (   -- 2.57: a mail program a user allowed (OAuth) – listed and revocable in the account
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id  TEXT NOT NULL,
    scopes     TEXT NOT NULL DEFAULT 'mail',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    last_used  REAL,
    last_proto TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_oauth_tokens (   -- 2.57: codes, access and refresh tokens of N8 Mail OAuth (only the SHA-256)
    hash       TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,                       -- code | access | refresh
    grant_id   INTEGER,
    client_id  TEXT NOT NULL DEFAULT '',
    data       TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_oauth_tokens_grant ON mail_oauth_tokens (grant_id);
CREATE TABLE IF NOT EXISTS mail_shared (         -- 2.49: 👥 virtual shared mailboxes of N8 Mail (mailshare.py) – no login of their own
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    local        TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- local part, the address is local@<first mail domain>
    display_name TEXT NOT NULL DEFAULT '',
    hash         TEXT NOT NULL,                        -- Dovecot needs a password: the hash of a random secret nobody knows
    disabled     INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    created_by   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_groups (         -- 2.49: groups for the permissions of N8 Mail (mailshare.py)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_group_members (
    group_id INTEGER NOT NULL REFERENCES mail_groups(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, user_id)
);
CREATE TABLE IF NOT EXISTS mail_perms (          -- 2.49: 🔑 who may do what in a mailbox or calendar (mailshare.py)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,                      -- box | cal
    target     TEXT NOT NULL,                      -- u:<user id> | s:<shared mailbox id>
    grantee    TEXT NOT NULL,                      -- u:<user id> | g:<group id> | *  (all users with a mailbox)
    rights     TEXT NOT NULL,                      -- comma list, e.g. read,write,delete,send_as,send_on_behalf,manage
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    UNIQUE (kind, target, grantee)
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

"""

# columns added after the first release
MIGRATIONS = [
    ("users", "mail_hash", "TEXT NOT NULL DEFAULT ''"),            # SHA512-CRYPT of the password for the mailbox (mailpw.py)
]


class DB:
    """key: 64 hex characters of the SQLCipher key (n8_dbcrypt) – the database is then encrypted (a new file is created
    encrypted). Without a key a plain SQLite file is opened with the standard library."""

    def __init__(self, path: Path, key: Optional[str] = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn, mod = n8_dbcrypt.connect(self.path, key, check_same_thread=False, isolation_level=None, timeout=10)
        self.encrypted = mod is not sqlite3
        self.conn.row_factory = mod.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA temp_store = MEMORY")
        self.conn.execute("PRAGMA cache_size = -8000")
        n8_dbmaint.tune(self.conn)                    # 2.44: -wal file limited to 64 MB, planner statistics checked at start
        self.conn.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    def q(self, sql: str, args: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(args)).fetchall()

    def x(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(args))

    def many(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.executemany(sql, rows)
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def kv_get(self, key: str, default: str = "") -> str:
        rows = self.q("SELECT value FROM kv WHERE key = ?", (key,))
        return rows[0]["value"] if rows else default

    def kv_set(self, key: str, value: str) -> None:
        self.x("INSERT INTO kv (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def tx(self, statements: Iterable[tuple]) -> None:
        """Several statements in one transaction: [(sql, args), …]."""
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                for sql, args in statements:
                    self.conn.execute(sql, tuple(args))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def purge(self, table: str, where: str, args: Iterable[Any] = (), batch: int = 5000) -> int:
        """2.44: DELETE old rows in batches – the lock is free between them, the live data does not wait."""
        return n8_dbmaint.purge_batched(self.conn, table, where, args, batch=batch, lock=self.lock)

    def maintain(self, **kw) -> dict:
        """2.44: the weekly maintenance (n8_dbmaint.run) – never raises."""
        return n8_dbmaint.run(self.conn, self.path, lock=self.lock, **kw)
