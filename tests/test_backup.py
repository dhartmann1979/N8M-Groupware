"""Backup and restore of N8M-Groupware (.n8mbak)."""
import json
import sqlite3
import tarfile

import pytest

from n8m import backup as bk, n8mig


def _install(tmp_path):
    data = tmp_path / "data"
    (data / "dav" / "collection-root" / "anna").mkdir(parents=True)
    (data / "dav" / "collection-root" / "anna" / "termin.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n")
    (data / "letsencrypt").mkdir()
    (data / "letsencrypt" / "key.pem").write_text("secret, not in the backup")
    con = sqlite3.connect(str(data / "n8m.db"))
    con.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT); CREATE TABLE users(id INTEGER);"
                      "CREATE TABLE mail_aliases(id INTEGER); CREATE TABLE sessions(id INTEGER);"
                      "INSERT INTO settings VALUES('dashboard.title','\"N8M-Groupware Demo\"');"
                      "INSERT INTO users VALUES(1),(2),(3); INSERT INTO mail_aliases VALUES(1); INSERT INTO sessions VALUES(7);")
    con.commit()
    con.close()
    return data


def test_create_check_apply_roundtrip(tmp_path):
    data = _install(tmp_path)
    with pytest.raises(bk.BackupError):
        bk.create(data, "short", "boss")
    p = bk.create(data, "lang-genug-123", "boss")
    assert p.parent == data / "backups" and p.name.endswith(".n8mbak") and p.read_bytes().startswith(n8mig.MAGIC)
    assert bk.listing(data / "backups")[0]["name"] == p.name
    with pytest.raises(bk.BackupError, match="Wrong password"):
        bk.open_backup(p, "falsches-passwort", tmp_path / "x.tar")
    m = bk.open_backup(p, "lang-genug-123", tmp_path / "x.tar")
    assert m["format"] == bk.FORMAT and m["title"] == "N8M-Groupware Demo" and m["counts"]["users"] == 3 and m["counts"]["aliases"] == 1
    with tarfile.open(tmp_path / "x.tar") as t:
        names = t.getnames()
    assert "data/n8m.db" in names and "data/dav/collection-root/anna/termin.ics" in names
    assert not any("letsencrypt" in n or "backups" in n for n in names)
    sqlite3.connect(str(data / "n8m.db")).executescript("DELETE FROM users;")
    (data / "dav" / "collection-root" / "anna" / "termin.ics").unlink()
    res = bk.apply(tmp_path / "x.tar", data)
    con = sqlite3.connect(str(data / "n8m.db"))
    assert con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3
    assert con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0          # everybody logs in again
    assert (data / "dav" / "collection-root" / "anna" / "termin.ics").exists()
    assert (data / res["kept"].split("/")[-1] / "n8m.db").exists()


def test_portal_backup_is_not_a_groupware_backup(tmp_path):
    data = _install(tmp_path)
    p = bk.create(data, "lang-genug-123", "boss")
    with pytest.raises(bk.BackupError):
        bk.open_backup(p, "lang-genug-123", tmp_path / "x.tar", fmt="adn-frn-server-backup", db="frnadn.db")


def test_unsafe_archive_rejected(tmp_path):
    import io
    t = tmp_path / "evil.tar"
    with tarfile.open(t, "w:gz") as tar:
        for name, data in (("manifest.json", json.dumps({"format": bk.FORMAT}).encode()), ("data/n8m.db", b"x"), ("../etc/passwd", b"x")):
            ti = tarfile.TarInfo(name); ti.size = len(data); tar.addfile(ti, io.BytesIO(data))
    with pytest.raises(bk.BackupError, match="Unsafe"):
        bk.check_tar(t)


def test_pending_restore_at_start(tmp_path):
    data = _install(tmp_path)
    p = bk.create(data, "lang-genug-123", "boss")
    bk.open_backup(p, "lang-genug-123", data / bk.PENDING)
    sqlite3.connect(str(data / "n8m.db")).executescript("DELETE FROM users;")
    res = bk.apply_pending(data)
    assert res["ok"] and not (data / bk.PENDING).exists()
    assert json.loads((data / bk.DONE).read_text())["ok"]
    assert sqlite3.connect(str(data / "n8m.db")).execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3
    assert bk.apply_pending(data) is None
