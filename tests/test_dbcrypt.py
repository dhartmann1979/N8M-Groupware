"""🔐 N8 DB-Crypt: SQLite with SQLCipher – salt → key, encrypt at start, rekey, recover, backups, the assistant's API."""
import importlib
import sqlite3
import tarfile

import pytest
from fastapi.testclient import TestClient

from n8m import backup as bk, n8_dbcrypt as dc
from n8m.db import DB

pytestmark = pytest.mark.skipif(not dc.available(), reason="sqlcipher3 is not installed")
H = {"X-N8": "1"}


def test_salt_normalize_and_derive():
    s = dc.new_salt()
    assert len(s) == 47 and dc.kind_of(s) == "generated"
    sloppy = s.lower().replace("-", " ")
    assert dc.normalize(sloppy) == s and dc.derive(sloppy, "x") == dc.derive(s, "x")
    assert dc.derive(s, "adn-frn-server") != dc.derive(s, "n8crosslink")      # every system its own key
    own = "Mein Funk-Salz für die Nachtschicht 73"
    assert dc.kind_of(own) == "own" and dc.derive(own, "a") != dc.derive(own.lower(), "a")   # an own phrase counts exactly
    for bad in ("kurz", "a" * 30):
        with pytest.raises(dc.CryptError):
            dc.check_salt(bad)
    assert len(dc.fingerprint(dc.derive(s, "a"))) == 9


def test_encrypt_at_start_rekey_recover(tmp_path):
    d = tmp_path
    db = DB(d / "n8m.db")
    assert not db.encrypted
    db.kv_set("geheim", "73 de DL1ABC")
    db.x("INSERT INTO news (title, created_at, updated_at) VALUES ('Hallo', 1, 1)")
    db.conn.close()
    salt = dc.new_salt()
    job = dc.prepare(d, salt, "adn-frn-server", "chef")
    assert job["mode"] == "encrypt" and (d / dc.PENDING).is_file()
    res = dc.apply_pending(d, "n8m.db")
    assert res["ok"] and res["tables"] > 10 and not (d / dc.PENDING).exists()
    assert dc.is_encrypted_file(d / "n8m.db") and b"DL1ABC" not in (d / "n8m.db").read_bytes()
    assert not (d / "n8m.db.plain-old").exists() and oct((d / dc.KEYFILE).stat().st_mode & 0o777) == "0o600"
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(str(d / "n8m.db")).execute("SELECT * FROM kv").fetchall()
    db = DB(d / "n8m.db", dc.load_key(d))
    assert db.encrypted and db.kv_get("geheim") == "73 de DL1ABC"
    db.conn.close()
    st = dc.status(d, "n8m.db")
    assert st["encrypted"] and st["fingerprint"] == job["fingerprint"] and st["result"]["ok"]
    with pytest.raises(dc.CryptError, match="already"):
        dc.prepare(d, salt, "adn-frn-server", "chef")
    # new salt → rekey
    s2 = dc.new_salt()
    dc.prepare(d, s2, "adn-frn-server", "chef")
    assert dc.apply_pending(d, "n8m.db")["ok"]
    assert DB(d / "n8m.db", dc.load_key(d)).kv_get("geheim") == "73 de DL1ABC"
    # key file lost → the database does not open; recover with the salt (a wrong salt does not fit)
    (d / dc.KEYFILE).unlink()
    with pytest.raises(dc.CryptError, match="key file"):
        DB(d / "n8m.db", None)
    with pytest.raises(dc.CryptError, match="does not fit"):
        dc.recover(d, "n8m.db", salt, "adn-frn-server")
    assert dc.recover(d, "n8m.db", s2, "adn-frn-server") == dc.fingerprint(dc.derive(s2, "adn-frn-server"))
    assert DB(d / "n8m.db", dc.load_key(d)).kv_get("geheim") == "73 de DL1ABC"


def test_new_installation_is_created_encrypted(tmp_path):
    dc.prepare(tmp_path, dc.new_salt(), "adn-frn-server", "install")
    assert dc.apply_pending(tmp_path, "n8m.db")["ok"]
    db = DB(tmp_path / "n8m.db", dc.load_key(tmp_path))
    db.kv_set("a", "b")
    assert db.encrypted and dc.is_encrypted_file(tmp_path / "n8m.db")


def test_backup_is_portable_and_restore_encrypts_again(tmp_path):
    data, home = tmp_path / "data", tmp_path / "data" / "frn"
    (home / "acl").mkdir(parents=True)
    dc.prepare(data, dc.new_salt(), "adn-frn-server", "t")
    dc.apply_pending(data, "n8m.db")
    db = DB(data / "n8m.db", dc.load_key(data))
    db.x("INSERT INTO rooms (name) VALUES ('Nachtschicht')")
    db.conn.close()
    p = bk.create(data, home, "backup-passwort-1", "t")
    bk.open_backup(p, "backup-passwort-1", tmp_path / "x.tar")
    with tarfile.open(tmp_path / "x.tar") as t:
        names = t.getnames()
        raw = t.extractfile("data/n8m.db").read()
    assert raw.startswith(dc.PLAIN_MAGIC) and not any(".dbkey" in n for n in names)     # plain inside, no key in the backup
    bk.apply(tmp_path / "x.tar", data, home)                     # restore on this (encrypting) machine
    assert dc.is_encrypted_file(data / "n8m.db")
    assert DB(data / "n8m.db", dc.load_key(data)).q("SELECT name FROM rooms")[0]["name"] == "Nachtschicht"


@pytest.fixture
def client(app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "_restart_soon", lambda why: None)
    app_mod.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(app_mod.app) as c:
        c.A = app_mod
        yield c


def test_assistant_api(client, tmp_path):
    A = client.A
    assert client.get("/api/admin/dbcrypt").status_code in (401, 403)
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    st = client.get("/api/admin/dbcrypt").json()
    assert st["available"] and not st["encrypted"] and st["banner"]
    assert client.get("/api/admin/system").json()["dbcrypt"]["encrypted"] is False
    salt = client.post("/api/admin/dbcrypt/salt", json={}, headers=H).json()["salt"]
    chk = client.post("/api/admin/dbcrypt/check", json={"salt": salt.lower()}, headers=H).json()
    assert chk["salt"] == salt and chk["kind"] == "generated" and len(chk["fingerprint"]) == 9
    assert client.post("/api/admin/dbcrypt/check", json={"salt": "zu kurz"}, headers=H).status_code == 400
    assert client.post("/api/admin/dbcrypt/start", json={"salt": salt, "confirm": salt[:-1] + "X"}, headers=H).status_code == 400
    r = client.post("/api/admin/dbcrypt/start", json={"salt": salt, "confirm": salt.replace("-", " ")}, headers=H).json()
    assert r["ok"] and r["mode"] == "encrypt" and r["fingerprint"] == chk["fingerprint"]
    assert client.get("/api/admin/dbcrypt").json()["pending"]
    assert "dbcrypt_encrypt" in [e["action"] for e in A.ctx.auth.audit_log()]
    # what the restart does: apply before the database opens, then the new Ctx opens it with the key
    A.ctx.db.conn.close()
    assert dc.apply_pending(A.DATA, "n8m.db")["ok"]
    A.ctx = A.Ctx()
    assert A.ctx.db.encrypted and A.ctx.auth.has_superadmin()
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    st = client.get("/api/admin/dbcrypt").json()
    assert st["encrypted"] and st["fingerprint"] == chk["fingerprint"] and not st["banner"]


def test_banner_later_and_only_superadmin(client):
    A = client.A
    chef = [u for u in A.ctx.auth.users() if u["username"] == "chef"][0]
    A.ctx.auth.create(chef, "admin2", "admin2-passwort-1", "admin")
    client.post("/api/auth/login", json={"username": "admin2", "password": "admin2-passwort-1"}, headers=H)
    assert client.get("/api/admin/dbcrypt").json()["banner"]
    assert client.post("/api/admin/dbcrypt/salt", json={}, headers=H).status_code == 403
    assert client.post("/api/admin/dbcrypt/later", json={}, headers=H).json()["ok"]
    assert not client.get("/api/admin/dbcrypt").json()["banner"]


def test_library_found_after_install_without_restart(monkeypatch):
    """2.34.1: SQLCipher installed while the service runs („Fix“) is found without a restart."""
    monkeypatch.setattr(dc, "_sc", None)
    assert dc.available() and dc.library().startswith("SQLCipher")
