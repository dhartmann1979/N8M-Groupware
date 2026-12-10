"""N8 DB-Wartung (n8_dbmaint.py, 2.44): weekly check, shrink, optimize, checkpoint – plain and SQLCipher."""
import sqlite3
import time

import pytest

from n8m import n8_dbcrypt as dc
from n8m import n8_dbmaint as dm
from n8m.db import DB

KEY = "ab" * 32


def _fill(db: DB, n: int = 4000) -> None:
    db.many("INSERT INTO audit (ts, action, detail) VALUES (?,?,?)", [(time.time() - 90 * 86400, "Test", "x" * 400) for _ in range(n)])


def _check(db: DB) -> None:
    _fill(db)
    db.x("PRAGMA wal_checkpoint(TRUNCATE)")
    big = db.path.stat().st_size
    assert db.purge("audit", "ts < ?", (time.time() - 30 * 86400,), batch=500) == 4000
    r = db.maintain()
    assert r["ok"], r["error"]
    assert r["check"] == "ok" and r["mode"] == "vacuum"                 # first run: switched to incremental auto_vacuum
    assert r["after"]["auto_vacuum"] == "incremental" and r["after"]["free_pages"] == 0
    assert r["after"]["wal_bytes"] == 0 and db.path.stat().st_size < big
    _fill(db, 2000)
    db.x("DELETE FROM audit")
    r2 = db.maintain()
    assert r2["ok"] and r2["mode"] == "incremental" and r2["after"]["free_pages"] == 0
    assert [s["step"] for s in r2["steps"]] == ["check", "incremental_vacuum", "optimize", "checkpoint"]


def test_plain(tmp_path):
    db = DB(tmp_path / "n8m.db")
    assert db.q("PRAGMA journal_size_limit")[0][0] == dm.WAL_LIMIT
    _check(db)


@pytest.mark.skipif(not dc.available(), reason="sqlcipher3 is not installed")
def test_encrypted(tmp_path):
    db = DB(tmp_path / "n8m.db", KEY)
    assert db.encrypted
    _check(db)
    db.conn.close()
    assert dc.is_encrypted_file(tmp_path / "n8m.db")                 # VACUUM keeps the encryption and the key
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(str(tmp_path / "n8m.db")).execute("SELECT * FROM audit").fetchall()
    assert DB(tmp_path / "n8m.db", KEY).q("SELECT COUNT(*) FROM users")[0][0] == 0


def test_purge_callback_and_errors(tmp_path):
    db = DB(tmp_path / "n8m.db")
    r = db.maintain(purge=lambda: {"audit": 3})
    assert r["ok"] and r["purged"] == {"audit": 3} and r["steps"][0]["step"] == "purge"

    def boom():
        raise RuntimeError("purge failed")
    r = db.maintain(purge=boom)                                          # never raises
    assert not r["ok"] and "purge failed" in r["error"]


def test_no_vacuum_without_disk_space(tmp_path, monkeypatch):
    db = DB(tmp_path / "n8m.db")
    monkeypatch.setattr(dm.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    r = db.maintain()
    assert r["ok"] and r["mode"] == "none" and "free disk space" in r["skipped_vacuum"]


def test_due_and_next_run():
    sun4 = time.mktime((2026, 11, 29, 4, 30, 0, 0, 0, -1))              # Sunday, 04:30 local time
    assert dm.due(None, sun4, weekday=6, hour=4)                        # never run: the planned hour
    assert not dm.due(None, sun4 + 3600, weekday=6, hour=4)             # … but not at any other hour
    assert not dm.due({"time": sun4 - 3 * 86400}, sun4, 6, 4)           # only 3 days ago
    assert dm.due({"time": sun4 - 7 * 86400}, sun4, 6, 4)
    assert dm.due({"time": sun4 - 9 * 86400}, sun4 + 5 * 3600, 6, 4)    # missed (machine was off): any hour
    nxt = dm.next_run({"time": sun4}, sun4 + 60, 6, 4)
    lt = time.localtime(nxt)
    assert (lt.tm_wday, lt.tm_hour) == (6, 4) and 6 * 86400 < nxt - sun4 < 8 * 86400


def test_api_and_weekly_plan(app_mod):
    from fastapi.testclient import TestClient
    H = {"X-N8": "1"}
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(A.app) as c:
        assert c.get("/api/admin/dbmaint").status_code == 401
        assert c.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H).status_code == 200
        st = c.get("/api/admin/dbmaint").json()
        assert st["on"] is True and (st["weekday"], st["hour"]) == (6, 4) and st["last"] is None and st["next"]
        A.ctx.db.many("INSERT INTO audit (ts, action, detail) VALUES (?,?,?)", [(time.time() - 400 * 86400, "Test", "x" * 300)] * 500)
        r = c.post("/api/admin/dbmaint/run", json={}, headers=H).json()
        assert r["ok"] and r["result"]["purged"]["audit"] == 500 and r["status"]["last"]["ok"]
        assert r["status"]["info"]["auto_vacuum"] == "incremental" and len(r["status"]["history"]) == 1
        assert c.post("/api/admin/dbmaint/run", json={"vacuum": True}, headers=H).json()["result"]["mode"] == "vacuum"
        assert A.ctx.auth.audit_log()[0]["action"] == "db_maintenance"
        A.ctx.settings.update({"dbmaint.weekday": "3", "dbmaint.hour": 2}, "test")    # Wednesday 02:00
        assert A._dbmaint_plan() == (2, 2)
