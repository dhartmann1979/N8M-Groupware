"""Full backup and restore of N8M-Groupware.

A backup (``*.n8mbak``) is a tar.gz, encrypted with a password of your choice (format ``n8mig``: scrypt + SHAKE-256 +
HMAC-SHA-256, standard library only – see n8mig.py; HBlink4-FreeRadioID uses the same format):

    manifest.json            app, format, version, time, host, title, counts
    data/n8m.db              the whole SQLite database (consistent copy via the SQLite backup API): settings, users,
                             aliases, shared mailboxes, permissions, rules, automatic replies, 2FA, app passwords …
    data/dav/…               calendars and address books (Radicale)
    data/mail/…              configuration of the mail server (specification, DKIM keys)

Not included: the mails themselves (Maildirs of Dovecot under /var/mail/n8mail – back them up with the system backup), Let's
Encrypt certificates (fetched again), logs, update state, older backups, the database key (.dbkey).

Database encryption (2.34): the database goes into the backup as a plain SQLite file – the backup itself is encrypted
with its password – so it can be restored on any machine. On restore it is encrypted again with the key of the machine
it is restored on (if that machine encrypts its database).

Restore
    • web:     Admin center → System → 💾 Backup – the upload is checked, then N8M-Groupware restarts and applies it
               before it opens the database (``restore.pending.tar``)
    • console: ``n8m restore FILE`` (service stopped) – also used by ``scripts/install.sh`` (N8M_RESTORE=…)
The current state is kept in ``<data>/before-restore-<time>/`` first.
"""
import io
import json
import os
import shutil
import socket
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, n8_dbcrypt, n8mig

FORMAT = "n8m-groupware-backup"
APP = "n8m-groupware"
DBNAME = "n8m.db"
PREFIX = "n8m-backup-"
SCHEMA = 1
PENDING = "restore.pending.tar"
DONE = "restore.done.json"
MIN_PASSWORD = 10
MAX_FILES = 20000
MAX_BYTES = 4 * 1024 ** 3
KEEP = 5
SKIP_DATA = {"backups", "letsencrypt", "update.pending", "update.pending.tmp", "update.result", PENDING, DONE,
             DBNAME, DBNAME + "-wal", DBNAME + "-shm", "restore-upload.n8mbak", "portal-import.frnbak", "portal-import.tar",
             n8_dbcrypt.RESULT}


class BackupError(Exception):
    pass


def _name() -> str:
    return time.strftime(f"{PREFIX}{socket.gethostname()}-%Y%m%d-%H%M%S.n8mbak")


def _counts(db_path: Path) -> Dict[str, int]:
    out = {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        for key, table in (("users", "users"), ("aliases", "mail_aliases"), ("shared", "mail_shared"), ("groups", "mail_groups"),
                           ("rules", "mail_rules"), ("devices", "eas_devices")):
            try:
                out[key] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                out[key] = 0
        try:
            row = con.execute("SELECT value FROM settings WHERE key='dashboard.title'").fetchone()
            out["_title"] = json.loads(row[0]) if row else ""
        except (sqlite3.Error, ValueError):
            out["_title"] = ""
    finally:
        con.close()
    return out


def create(data: Path, password: str, actor: str, out_dir: Optional[Path] = None) -> Path:
    """Creates an encrypted backup in out_dir (default <data>/backups) and returns its path."""
    if len(password or "") < MIN_PASSWORD:
        raise BackupError(f"The backup password needs at least {MIN_PASSWORD} characters.")
    data = Path(data)
    out_dir = Path(out_dir or data / "backups")
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    with tempfile.TemporaryDirectory(prefix="n8m-backup-", dir=out_dir) as tmp:
        snap = Path(tmp) / DBNAME
        try:                     # consistent plaintext copy, also of an encrypted database (SQLCipher export)
            n8_dbcrypt.export_plain(data / DBNAME, n8_dbcrypt.load_key(data), snap)
        except n8_dbcrypt.CryptError as e:
            raise BackupError(str(e)) from None
        counts = _counts(snap)
        title = counts.pop("_title", "")
        manifest = {"app": APP, "format": FORMAT, "schema": SCHEMA, "version": __version__, "created": time.time(),
                    "created_by": actor, "host": socket.gethostname(), "title": title, "counts": counts,
                    "contents": ["Settings", "Users", "Aliases", "Shared mailboxes", "Permissions", "Rules",
                                 "Automatic replies", "2FA & app passwords", "Calendars", "Address books", "DKIM keys"]}
        plain = Path(tmp) / "backup.tar.gz"
        with tarfile.open(plain, "w:gz") as tar:
            m = json.dumps(manifest, indent=1, ensure_ascii=False).encode()
            ti = tarfile.TarInfo("manifest.json")
            ti.size, ti.mtime, ti.mode = len(m), int(time.time()), 0o600
            tar.addfile(ti, io.BytesIO(m))
            tar.add(snap, arcname="data/" + DBNAME)
            for item in sorted(data.iterdir()):
                if item.name in SKIP_DATA or item.name.startswith(("before-restore-", ".")) or item.is_symlink():
                    continue
                tar.add(item, arcname="data/" + item.name, filter=_clean)
        out = out_dir / _name()
        n8mig.encrypt_file(plain, out, password)
    prune(out_dir)
    return out


def _clean(ti: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
    if not (ti.isfile() or ti.isdir()) or ti.name.endswith(("-wal", "-shm")) or "/logs/" in ti.name + "/":
        return None
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    return ti


def prune(out_dir: Path) -> None:
    files = sorted(Path(out_dir).glob(PREFIX + "*.n8mbak"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP:]:
        old.unlink(missing_ok=True)


def listing(out_dir: Path) -> List[Dict[str, Any]]:
    d = Path(out_dir)
    if not d.is_dir():
        return []
    return [{"name": p.name, "size": p.stat().st_size, "created": p.stat().st_mtime}
            for p in sorted(d.glob(PREFIX + "*.n8mbak"), key=lambda p: p.stat().st_mtime, reverse=True)]


def check_tar(tar_path: Path, fmt: str = FORMAT, db: str = DBNAME) -> Dict[str, Any]:
    """Every member is checked before anything is changed: only data/… (and frn/… of a portal backup), no links, no .., size limits."""
    total, n, manifest = 0, 0, None
    try:
        with tarfile.open(tar_path, "r:gz") as tar:
            for m in tar:
                n += 1
                total += m.size
                name = m.name
                if n > MAX_FILES or total > MAX_BYTES:
                    raise BackupError("The backup is too large.")
                if name.startswith("/") or ".." in Path(name).parts or not (m.isfile() or m.isdir()):
                    raise BackupError(f"Unsafe entry in the backup: {name}")
                if name == "manifest.json":
                    manifest = json.loads(tar.extractfile(m).read(1_000_000))
                elif not (name.startswith(("data/", "frn/")) or name in ("data", "frn")):
                    raise BackupError(f"Unexpected entry in the backup: {name}")
            names = tar.getnames()
    except (tarfile.TarError, OSError, ValueError) as e:
        raise BackupError(f"The backup is damaged: {e}") from None
    if not manifest or manifest.get("format") != fmt:
        raise BackupError("This is not a backup of N8M-Groupware." if fmt == FORMAT else "This is not a backup of the N8-Portal (adn-frn-server).")
    if "data/" + db not in names:
        raise BackupError("The backup has no database.")
    return manifest


def open_backup(path: Path, password: str, dest_tar: Path, fmt: str = FORMAT, db: str = DBNAME) -> Dict[str, Any]:
    """Decrypts a .frnbak into dest_tar (600) and checks it. Returns the manifest."""
    try:
        n8mig.decrypt_file(path, dest_tar, password)
    except n8mig.MigrationError as e:
        msg = str(e)
        if "passt nicht" in msg:
            msg = "Wrong password or damaged file."
        elif "Kein N8" in msg:
            msg = "This is not a backup file (.n8mbak / .frnbak)."
        raise BackupError(msg) from None
    try:
        return check_tar(dest_tar, fmt, db)
    except BackupError:
        Path(dest_tar).unlink(missing_ok=True)
        raise


RESTORED = (DBNAME, DBNAME + "-wal", DBNAME + "-shm", "dav", "mail")


def apply(tar_path: Path, data: Path) -> Dict[str, Any]:
    """Replaces database, calendars and mail configuration with the backup. The old state goes to before-restore-<time>/."""
    data = Path(data)
    manifest = check_tar(tar_path)
    keep = data / time.strftime("before-restore-%Y%m%d-%H%M%S")
    keep.mkdir(mode=0o700)
    for name in RESTORED:
        if (data / name).exists():
            shutil.move(str(data / name), str(keep / name))
    try:
        _extract(tar_path, data)
    except Exception:
        _rollback(keep, data)
        raise
    return {"manifest": manifest, "kept": str(keep)}


def _rollback(keep: Path, data: Path) -> None:
    for name in RESTORED:
        t = data / name
        if t.is_dir():
            shutil.rmtree(t, ignore_errors=True)
        else:
            t.unlink(missing_ok=True)
        if (keep / name).exists():
            shutil.move(str(keep / name), str(t))


def _extract(tar_path: Path, data: Path) -> None:
    with tarfile.open(tar_path, "r:gz") as tar:
        for m in tar:
            if m.name == "manifest.json" or m.name == "data" or not m.name.startswith("data/"):
                continue
            base, rel = data, m.name[5:]
            target = (base / rel).resolve()
            if not str(target).startswith(str(base.resolve())):
                raise BackupError(f"Unsafe entry in the backup: {m.name}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(target, 0o640 if target.suffix != ".db" else 0o600)
    if n8_dbcrypt.is_encrypted_file(data / DBNAME):
        raise BackupError("The database in the backup is encrypted – this backup was not made by N8M-Groupware.")
    con = sqlite3.connect(str(data / DBNAME))
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.execute("DELETE FROM sessions")          # everybody logs in again
        con.commit()
    finally:
        con.close()
    if ok != "ok":
        raise BackupError(f"Database in the backup is damaged: {ok}")
    key = n8_dbcrypt.load_key(data)         # this machine encrypts its database: encrypt the restored one with its key
    if key:
        try:
            n8_dbcrypt.encrypt_file(data / DBNAME, key)
        except n8_dbcrypt.CryptError as e:
            raise BackupError(f"The database could not be encrypted again: {e}") from None


def apply_pending(data: Path) -> Optional[Dict[str, Any]]:
    """At start, before the database is opened: apply a restore that the web interface has prepared."""
    p = Path(data) / PENDING
    if not p.is_file():
        return None
    try:
        res = apply(p, data)
        res.update(ok=True, applied=time.time())
    except Exception as e:   # never block the start – the old state stays (or is in before-restore-*)
        res = {"ok": False, "error": str(e), "applied": time.time()}
    p.unlink(missing_ok=True)
    tmp = Path(data) / (DONE + ".tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False))
    tmp.replace(Path(data) / DONE)
    return res
