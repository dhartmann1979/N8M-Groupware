"""N8 DB-Crypt – the SQLite database of an N8schicht system, encrypted with SQLCipher (AES-256, HMAC-SHA512 per page).

The same module in every N8 system (adn-frn-server, HBlink4-FreeRadioID, N8 Crosslink, N8 Hotspot) – it only needs the
standard library and the SQLCipher binding ``sqlcipher3`` (wheel ``sqlcipher3-binary`` or built against libsqlcipher).

Salt and key
    The operator chooses – in a step-by-step assistant – a **salt**: generated (40 characters in 8 groups, about 200 bit) or
    an own phrase (at least 20 characters). The 256-bit database key is derived from it with scrypt (N=2^15, r=8, p=1)
    and an app-specific label, so the same salt gives each system its own key::

        key = scrypt(normalize(salt), salt=b"N8schicht/SQLCipher/v1/" + app, n=2**15, r=8, p=1, dklen=32)

    The key is kept next to the database in ``<data>/.dbkey`` (JSON, 0600, owned by the service user) so the service
    starts unattended. The salt itself is stored nowhere – it is the operator's recovery key: with it the key file can be
    created again (``n8m db-key-recover``) if it is lost, e.g. after copying only the database to a new machine.

What it protects
    The database file on its own – copies, snapshots, a disk taken out, a stray ``frnadn.db`` in a support ticket – is
    unreadable without the key (``file is not a database``). It does not protect against root on the running machine.

Switching on
    * new installation: ``scripts/install.sh`` runs the assistant on the console before the database is created
      (``n8m db-encrypt``) – encryption is the default;
    * existing installation: Admin → System → 🔐 Database encryption. The assistant writes ``<data>/.dbkey.pending``, the
      service restarts and converts the database **before it opens it** (``apply_pending``): export into an encrypted
      copy, check (integrity, row count of every table), swap, the old plaintext file is overwritten and removed.
      The result is in ``<data>/dbcrypt.result.json`` and shown in the assistant.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Optional

KEYFILE = ".dbkey"
PENDING = ".dbkey.pending"
RESULT = "dbcrypt.result.json"
LABEL = b"N8schicht/SQLCipher/v1/"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I – easy to write down
GROUPS, GROUP_LEN = 8, 5
MIN_OWN = 20
PLAIN_MAGIC = b"SQLite format 3\x00"
_GEN_RE = re.compile(rf"^[{ALPHABET}]{{{GROUP_LEN}}}(-[{ALPHABET}]{{{GROUP_LEN}}}){{{GROUPS - 1}}}$")

_sc = None


def _load():
    """The SQLCipher binding – optional: without it the database stays as it is. Imported again when it was missing, so a
    package installed while the service runs (update, „Fix“) is found without a restart."""
    global _sc
    if _sc is None:
        try:
            import importlib
            import site
            import sys
            importlib.invalidate_caches()
            for d in site.getsitepackages() if hasattr(site, "getsitepackages") else []:
                if d not in sys.path:
                    sys.path.append(d)
            from sqlcipher3 import dbapi2 as mod  # type: ignore
            _sc = mod
        except Exception:                         # noqa: BLE001 – ImportError, or a broken shared library
            _sc = None
    return _sc


_load()


class CryptError(Exception):
    """Message is shown to the operator."""


# ---------------------------------------------------------------- library and files
def available() -> bool:
    return _load() is not None


def library() -> str:
    if _load() is None:
        return ""
    try:
        c = _sc.connect(":memory:")
        v = c.execute("PRAGMA cipher_version").fetchone()[0]
        c.close()
        return f"SQLCipher {v}"
    except Exception:      # noqa: BLE001
        return "SQLCipher"


def driver(encrypted: bool):
    """The DB-API module to use: sqlcipher3 for an encrypted database, else the standard sqlite3."""
    if encrypted:
        if _load() is None:
            raise CryptError("The database is encrypted, but SQLCipher (python package sqlcipher3) is missing – run the update or "
                             "„Fix“ under Permissions & sudo, it installs it.")
        return _sc
    return sqlite3


def is_encrypted_file(db_path: Path) -> bool:
    p = Path(db_path)
    if not p.is_file() or p.stat().st_size == 0:
        return False
    with open(p, "rb") as f:
        return f.read(16) != PLAIN_MAGIC


def _read_json(p: Path) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write_private(p: Path, obj: Dict[str, Any]) -> None:
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def load_key(data_dir: Path) -> Optional[str]:
    """The key (64 hex characters) of this installation or None."""
    d = _read_json(Path(data_dir) / KEYFILE)
    k = str((d or {}).get("key") or "")
    return k if re.fullmatch(r"[0-9a-f]{64}", k) else None


def key_info(data_dir: Path) -> Dict[str, Any]:
    d = _read_json(Path(data_dir) / KEYFILE) or {}
    return {k: d.get(k) for k in ("fingerprint", "created", "created_by", "kind")}


# ---------------------------------------------------------------- salt → key
def new_salt() -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(GROUP_LEN)) for _ in range(GROUPS))


def normalize(salt: str) -> str:
    """Generated salts are forgiving (case, spaces, dashes); an own phrase counts exactly (Unicode NFC, outer spaces off)."""
    s = unicodedata.normalize("NFC", str(salt or "")).strip()
    g = re.sub(r"[\s\-_]+", "", s).upper()
    if len(g) == GROUPS * GROUP_LEN and all(c in ALPHABET for c in g):
        return "-".join(g[i:i + GROUP_LEN] for i in range(0, len(g), GROUP_LEN))
    return re.sub(r"\s+", " ", s)


def kind_of(salt: str) -> str:
    return "generated" if _GEN_RE.fullmatch(normalize(salt)) else "own"


def check_salt(salt: str) -> str:
    n = normalize(salt)
    if _GEN_RE.fullmatch(n):
        return n
    if len(n) < MIN_OWN:
        raise CryptError(f"An own salt needs at least {MIN_OWN} characters – or let the assistant generate one.")
    if len(set(n)) < 8:
        raise CryptError("This salt is too simple – use more different characters.")
    return n


def derive(salt: str, app: str) -> str:
    n = check_salt(salt)
    k = hashlib.scrypt(n.encode("utf-8"), salt=LABEL + app.encode(), n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return k.hex()


def fingerprint(key_hex: str) -> str:
    h = hashlib.sha256(b"n8-dbkey-fp\x00" + bytes.fromhex(key_hex)).hexdigest().upper()
    return f"{h[:4]}-{h[4:8]}"


# ---------------------------------------------------------------- connections
def _pragma_key(key_hex: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", key_hex or ""):
        raise CryptError("Invalid database key.")
    return f"PRAGMA key = \"x'{key_hex}'\""


def connect(db_path: Path, key: Optional[str], **kw):
    """Open the database – with SQLCipher and the key when it is encrypted (or a key is given for a new file)."""
    enc = is_encrypted_file(db_path) or (key is not None and not (Path(db_path).is_file() and Path(db_path).stat().st_size))
    if is_encrypted_file(db_path) and not key:
        raise CryptError("The database is encrypted, but the key file (.dbkey) is missing – recover it with the salt: "
                         "sudo n8m db-key-recover")
    mod = driver(enc)
    con = mod.connect(str(db_path), **kw)
    if enc:
        try:
            con.execute("PRAGMA cipher_log_level = NONE")
        except Exception:   # noqa: BLE001 – older SQLCipher
            pass
        con.execute(_pragma_key(key))
        try:
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except mod.DatabaseError:
            con.close()
            raise CryptError("The database key does not fit this database – recover it with the salt: sudo n8m db-key-recover") from None
    return con, mod


def _counts(con) -> Dict[str, int]:
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def _wipe(p: Path) -> None:
    """Overwrite a plaintext file once before removing it (best effort – SSDs and copy-on-write may keep old blocks)."""
    try:
        n = p.stat().st_size
        with open(p, "r+b") as f:
            left = n
            while left > 0:
                chunk = min(left, 1 << 20)
                f.write(b"\x00" * chunk)
                left -= chunk
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        pass
    p.unlink(missing_ok=True)


def encrypt_file(db_path: Path, key: str) -> Dict[str, int]:
    """Plain SQLite file → encrypted in place (checked; the plaintext is overwritten). Returns the row counts."""
    if _load() is None:
        raise CryptError("SQLCipher (python package sqlcipher3) is missing.")
    db_path = Path(db_path)
    tmp = db_path.with_name(db_path.name + ".enc-tmp")
    tmp.unlink(missing_ok=True)
    src = _sc.connect(str(db_path))
    try:
        src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = _counts(src)
        src.execute(f"ATTACH DATABASE ? AS enc KEY \"x'{key}'\"", (str(tmp),))
        src.execute("SELECT sqlcipher_export('enc')")
        uv = src.execute("PRAGMA main.user_version").fetchone()[0]
        src.execute(f"PRAGMA enc.user_version = {int(uv)}")
        src.execute("DETACH DATABASE enc")
    finally:
        src.close()
    chk = _sc.connect(str(tmp))
    try:
        chk.execute(_pragma_key(key))
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
        after = _counts(chk)
        chk.execute("PRAGMA journal_mode = WAL")
    finally:
        chk.close()
    if ok != "ok" or after != before:
        tmp.unlink(missing_ok=True)
        raise CryptError(f"Check of the encrypted copy failed ({ok}) – the database stays unencrypted.")
    os.chmod(tmp, 0o600)
    plain_old = db_path.with_name(db_path.name + ".plain-old")
    os.replace(db_path, plain_old)
    os.replace(tmp, db_path)
    for sfx in ("-wal", "-shm"):
        p = db_path.with_name(db_path.name + sfx)
        _wipe(p) if sfx == "-wal" else p.unlink(missing_ok=True)
    _wipe(plain_old)
    return after


def rekey_file(db_path: Path, old_key: str, new_key: str) -> None:
    con, _ = connect(db_path, old_key)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute(f"PRAGMA rekey = \"x'{new_key}'\"")
    finally:
        con.close()
    con, _ = connect(db_path, new_key)
    con.close()


def export_plain(db_path: Path, key: Optional[str], out_path: Path) -> None:
    """Consistent plaintext copy (for the encrypted .frnbak backup – it can be restored on any machine)."""
    out_path = Path(out_path)
    out_path.unlink(missing_ok=True)
    if not is_encrypted_file(db_path):
        src, dst = sqlite3.connect(str(db_path)), sqlite3.connect(str(out_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return
    con, _ = connect(db_path, key)
    try:
        con.execute("ATTACH DATABASE ? AS plain KEY ''", (str(out_path),))
        con.execute("SELECT sqlcipher_export('plain')")
        uv = con.execute("PRAGMA main.user_version").fetchone()[0]
        con.execute(f"PRAGMA plain.user_version = {int(uv)}")
        con.execute("DETACH DATABASE plain")
    finally:
        con.close()


# ---------------------------------------------------------------- assistant: prepare, apply at start, status
def prepare(data_dir: Path, salt: str, app: str, actor: str) -> Dict[str, Any]:
    """Step „encrypt“ of the assistant: derive the key and leave it for the next start (the service restarts)."""
    if _load() is None:
        raise CryptError("SQLCipher (python package sqlcipher3) is missing – press „🔧 Install SQLCipher now“ or run „Fix“ under Permissions & sudo first.")
    key = derive(salt, app)
    data_dir = Path(data_dir)
    old = load_key(data_dir)
    if old == key:
        raise CryptError("The database is already encrypted with this salt.")
    job = {"key": key, "fingerprint": fingerprint(key), "kind": kind_of(salt), "actor": actor, "time": time.time(),
           "mode": "rekey" if old else "encrypt"}
    _write_private(data_dir / PENDING, job)
    (data_dir / RESULT).unlink(missing_ok=True)
    return {"fingerprint": job["fingerprint"], "mode": job["mode"]}


def install_key(data_dir: Path, key: str, kind: str, actor: str) -> None:
    _write_private(Path(data_dir) / KEYFILE, {"v": 1, "key": key, "fingerprint": fingerprint(key), "kind": kind,
                                              "created": time.time(), "created_by": actor,
                                              "note": "N8 DB-Crypt: key of the SQLite database – keep the salt, not this file"})


def apply_pending(data_dir: Path, db_name: str) -> Optional[Dict[str, Any]]:
    """At start, before the database is opened. Never raises – the result goes to dbcrypt.result.json."""
    data_dir = Path(data_dir)
    p = data_dir / PENDING
    job = _read_json(p) if p.is_file() else None
    if not job:
        p.unlink(missing_ok=True)
        return None
    db = data_dir / db_name
    key, old = str(job.get("key") or ""), load_key(data_dir)
    res: Dict[str, Any] = {"time": time.time(), "fingerprint": job.get("fingerprint"), "mode": job.get("mode"), "actor": job.get("actor")}
    try:
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise CryptError("Damaged job file.")
        if not db.is_file() or db.stat().st_size == 0:
            res["tables"] = 0                                       # new installation: the database is created encrypted
        elif not is_encrypted_file(db):
            res["tables"] = len(encrypt_file(db, key))
        else:
            try:                                                    # interrupted before the key file was written
                c, _ = connect(db, key)
                c.close()
            except CryptError:
                if not old:
                    raise
                rekey_file(db, old, key)
            res["tables"] = None
        install_key(data_dir, key, str(job.get("kind") or ""), str(job.get("actor") or ""))
        res["ok"] = True
    except Exception as e:          # noqa: BLE001 – the database stays as it was, the service starts normally
        res.update(ok=False, error=str(e))
    p.unlink(missing_ok=True)
    _write_private(data_dir / RESULT, res)
    return res


def status(data_dir: Path, db_name: str) -> Dict[str, Any]:
    data_dir = Path(data_dir)
    db = data_dir / db_name
    enc = is_encrypted_file(db)
    info = key_info(data_dir) if load_key(data_dir) else {}
    return {"available": available(), "library": library(), "encrypted": enc, "key_file": bool(info),
            "fingerprint": info.get("fingerprint") if enc else None, "since": info.get("created") if enc else None,
            "by": info.get("created_by") if enc else None, "kind": info.get("kind") if enc else None,
            "pending": (data_dir / PENDING).is_file(), "result": _read_json(data_dir / RESULT),
            "key_path": str(data_dir / KEYFILE), "groups": GROUPS, "group_len": GROUP_LEN, "min_own": MIN_OWN}


def recover(data_dir: Path, db_name: str, salt: str, app: str, actor: str = "console") -> str:
    """Create the key file again from the salt (it must open the database). Returns the fingerprint."""
    key = derive(salt, app)
    db = Path(data_dir) / db_name
    if not is_encrypted_file(db):
        raise CryptError("The database is not encrypted – nothing to recover.")
    c, _ = connect(db, key)
    c.close()
    install_key(data_dir, key, kind_of(salt), actor)
    return fingerprint(key)
