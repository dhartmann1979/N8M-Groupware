"""📦 Umzug aus dem N8-Portal – N8-Mail des ADN-FRN-Servers in N8M-Groupware übernehmen.

Bis adn-frn-server 2.79 steckte die Groupware im Portal. Ein Backup des Portals (``*.frnbak``, 💾 Admin → System → Backup)
enthält alles, was N8M-Groupware braucht. Dieses Modul liest es und übernimmt:

* **Benutzer** mit ihren Passwörtern (die Mail-Passwörter gleich mit), Rollen und Anzeigenamen – die Konten von N8M-Groupware
  werden dabei ersetzt (die Nummern der Benutzer bleiben, so passen alle Verweise);
* **N8-Mail**: Aliase, Signaturen, freigegebene Postfächer, Gruppen und Berechtigungen, Abwesenheit, Regeln;
* **Anmeldung**: 2FA (Authenticator-App, Wiederherstellungscodes, Passkeys), App-Passwörter, OAuth der Mailprogramme;
* **Telefone und EWS-Programme** (Synchronisationsstand – passt, solange die Maildirs mit umziehen);
* **Einstellungen** ``mail.*``, ``auth.*``, Sitzungsdauer, Datenbank-Wartung; BIMI-Logo, Kalender-Abos, Impressum/Datenschutz;
* **Kalender und Adressbücher** (Radicale, ``data/dav``).

Nicht im Backup und darum von Hand (siehe docs/de/umzug.md): die Mails selbst (``/var/mail/n8mail``) und die DKIM-Schlüssel
(``/var/lib/rspamd/dkim``) – beides mit ``rsync`` vom alten Server holen, sonst entsteht ein neuer DKIM-Schlüssel (DNS ändern).

Nur Standardbibliothek; die Datenbank des Portals liegt im Backup unverschlüsselt (das Backup selbst ist verschlüsselt).
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import backup

PORTAL_FORMAT = "adn-frn-server-backup"
PORTAL_DB = "frnadn.db"
# order: parents first (users), children after – deleted in reverse order
TABLES = ("users", "mail_aliases", "mail_signatures", "mail_shared", "mail_oof", "mail_rules", "mail_groups",
          "mail_group_members", "mail_perms", "auth_mfa", "auth_recovery", "auth_passkeys", "mail_app_passwords",
          "mail_oauth_clients", "mail_oauth_grants", "mail_oauth_tokens", "eas_devices", "eas_state", "ews_state")
SETTING_PREFIXES = ("mail.", "auth.", "dbmaint.")
SETTING_KEYS = ("dashboard.session_hours",)
KV_PREFIXES = ("mail.bimi_svg", "mail.mx_test_extra", "mail.auto_skip", "mail.webmail_secret", "dav.feed.", "dav.feedof.",
               "n8.legal", "eas.")
EMERGENCY_DISPLAY = "🆘 Notzugang"          # accounts the emergency access made in the portal stay behind


class ImportError_(Exception):
    """Shown to the admin."""


def open_portal_backup(path: Path, password: str, dest_tar: Path) -> Dict[str, Any]:
    """Decrypt a .frnbak of the portal and check it (only data/… and frn/…, no links, size limits)."""
    try:
        return backup.open_backup(path, password, dest_tar, PORTAL_FORMAT, PORTAL_DB)
    except backup.BackupError as e:
        raise ImportError_(str(e)) from None


def _extract_db(tar_path: Path, dest: Path) -> None:
    with tarfile.open(tar_path, "r:gz") as tar:
        m = tar.getmember("data/" + PORTAL_DB)
        with tar.extractfile(m) as src, open(dest, "wb") as out:
            shutil.copyfileobj(src, out)


def _tables(con) -> List[str]:
    return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]


def _cols(con, table: str) -> List[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def preview(tar_path: Path) -> Dict[str, Any]:
    """What would be taken over – counts per table, mail domains, users, calendars."""
    manifest = backup.check_tar(tar_path, PORTAL_FORMAT, PORTAL_DB)
    with tempfile.TemporaryDirectory(prefix="n8m-import-") as tmp:
        dbp = Path(tmp) / "portal.db"
        _extract_db(tar_path, dbp)
        con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        try:
            have = set(_tables(con))
            counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES if t in have}
            users = [{"username": r[0], "role": r[1], "display_name": r[2]} for r in
                     con.execute("SELECT username, role, display_name FROM users WHERE display_name != ? ORDER BY id", (EMERGENCY_DISPLAY,))]
            st = {r[0]: json.loads(r[1]) for r in con.execute("SELECT key, value FROM settings")
                  if r[0].startswith(SETTING_PREFIXES) or r[0] in SETTING_KEYS}
        finally:
            con.close()
    with tarfile.open(tar_path, "r:gz") as tar:
        dav = sum(1 for m in tar if m.isfile() and m.name.startswith("data/dav/") and "/.Radicale" not in m.name)
    return {"manifest": {k: manifest.get(k) for k in ("app", "version", "created", "created_by", "host", "title")},
            "counts": counts, "users": users[:200], "user_count": len(users), "dav_files": dav,
            "mail_enabled": bool(st.get("mail.enabled")), "domains": str(st.get("mail.domains") or ""),
            "settings": sorted(st)}


def apply(tar_path: Path, db, data: Path, actor: str = "") -> Dict[str, Any]:
    """Take everything over (see the module text). ``db`` is the open database of N8M-Groupware (n8m.db.DB).
    The old state of N8M-Groupware is kept in ``<data>/before-import-<time>/`` (database copy, calendars)."""
    data = Path(data)
    backup.check_tar(tar_path, PORTAL_FORMAT, PORTAL_DB)
    keep = data / time.strftime("before-import-%Y%m%d-%H%M%S")
    keep.mkdir(mode=0o700)
    try:                                           # a plain copy of the current database (also when it is encrypted)
        from . import n8_dbcrypt
        n8_dbcrypt.export_plain(Path(db.path), n8_dbcrypt.load_key(data), keep / "n8m.db")
    except Exception:  # noqa: BLE001 – the copy is a courtesy, the import works without it
        pass
    out: Dict[str, Any] = {"tables": {}, "settings": 0, "kv": 0, "dav": 0, "kept": str(keep)}
    with tempfile.TemporaryDirectory(prefix="n8m-import-") as tmp:
        dbp = Path(tmp) / "portal.db"
        _extract_db(tar_path, dbp)
        src = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        try:
            have = set(_tables(src))
            stmts: List[tuple] = []
            for t in reversed(TABLES):
                stmts.append((f"DELETE FROM {t}", ()))
            stmts.append(("DELETE FROM sessions", ()))
            for t in TABLES:
                if t not in have:
                    continue
                mine = set(_cols_db(db, t))
                cols = [c for c in _cols(src, t) if c in mine]
                where = " WHERE display_name != ?" if t == "users" else ""
                args = (EMERGENCY_DISPLAY,) if t == "users" else ()
                rows = src.execute(f"SELECT {', '.join(cols)} FROM {t}{where}", args).fetchall()
                for r in rows:
                    stmts.append((f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(r)))
                out["tables"][t] = len(rows)
            now = time.time()
            for k, v in src.execute("SELECT key, value FROM settings"):
                if k.startswith(SETTING_PREFIXES) or k in SETTING_KEYS:
                    stmts.append(("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
                                  "updated_by=excluded.updated_by", (k, v, now, f"Umzug aus dem Portal ({actor})" if actor else "Umzug aus dem Portal")))
                    out["settings"] += 1
            for k, v in src.execute("SELECT key, value FROM kv"):
                if k.startswith(KV_PREFIXES):
                    stmts.append(("INSERT INTO kv (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v)))
                    out["kv"] += 1
        finally:
            src.close()
        _tx_without_fk(db, stmts)
    # users whose emergency-made account stayed behind: drop rows that point to a missing user (foreign keys)
    _drop_orphans(db)
    out["dav"] = _copy_dav(tar_path, data, keep)
    return out


def _cols_db(db, table: str) -> List[str]:
    return [r[1] for r in db.q(f"PRAGMA table_info({table})")]


def _tx_without_fk(db, stmts: List[tuple]) -> None:
    """All in one transaction; foreign keys are checked at the end (the order of the portal is kept)."""
    with db.lock:
        db.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            db.conn.execute("BEGIN")
            try:
                for sql, args in stmts:
                    db.conn.execute(sql, args)
                db.conn.execute("COMMIT")
            except Exception:
                db.conn.execute("ROLLBACK")
                raise
        finally:
            db.conn.execute("PRAGMA foreign_keys = ON")


def _drop_orphans(db) -> None:
    with db.lock:
        for row in db.conn.execute("PRAGMA foreign_key_check").fetchall():
            table, rowid = row[0], row[1]
            if rowid is not None:
                db.conn.execute(f"DELETE FROM {table} WHERE rowid = ?", (rowid,))


def _copy_dav(tar_path: Path, data: Path, keep: Path) -> int:
    """Calendars and address books of the portal (Radicale store) – the old store of N8M goes to before-import-…/dav."""
    n = 0
    dav = data / "dav"
    with tarfile.open(tar_path, "r:gz") as tar:
        members = [m for m in tar if m.name.startswith("data/dav/") and (m.isfile() or m.isdir())]
        if not members:
            return 0
        if dav.exists():
            shutil.move(str(dav), str(keep / "dav"))
        base = data.resolve()
        for m in members:
            target = (data / m.name[5:]).resolve()
            if not str(target).startswith(str(base)) or "/.Radicale.cache" in m.name or "/.Radicale.lock" in m.name:
                continue
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            n += 1
    return n


def remember(db, result: Dict[str, Any], manifest: Optional[Dict[str, Any]] = None) -> None:
    db.kv_set("migr.portal_import", json.dumps({"at": time.time(), "result": result, "manifest": manifest or {}}, ensure_ascii=False))
