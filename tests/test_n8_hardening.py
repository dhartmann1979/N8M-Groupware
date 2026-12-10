"""Härtung 12/2026 (gleich in allen N8-Repos): wöchentliche DB-Pflege (n8_dbmaint 1.1 Weekly)."""
import importlib
import sqlite3
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _mod(name):
    for pkg in ("n8m", "dashboard", "n8crosslink", "n8crosslink.web", "n8gateway", "n8gateway.web", "n8hotspot"):
        try:
            return importlib.import_module(f"{pkg}.{name}")
        except ImportError:
            continue
    return None


DBM = _mod("n8_dbmaint")


def _fill(p: Path, shared: bool = False):
    c = sqlite3.connect(str(p), check_same_thread=False)
    c.execute("CREATE TABLE t (x TEXT)")
    c.executemany("INSERT INTO t VALUES (?)", [("x" * 400,)] * 3000)
    c.commit()
    c.execute("DELETE FROM t")
    if not shared:
        c.commit()
        c.close()
        return None
    return c                       # offene Transaktion: Weekly muss vorher committen


def test_weekly_shrinks_files_and_shared_connections(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    _fill(a)
    con = _fill(b, shared=True)
    lock = threading.RLock()
    w = DBM.Weekly(lambda: [a, (b, con, lock), tmp_path / "fehlt.db"], tmp_path / "dbmaint.json")
    r = w.run_all("test")
    assert r["ok"] and set(r["dbs"]) == {"a.db", "b.db"}
    assert all(d["mode"] == "vacuum" and d["check"] == "ok" for d in r["dbs"].values())
    assert r["freed_bytes"] > 500_000
    assert w.last()["time"] == r["time"]
    assert w.check() is None                     # gerade gelaufen → erst in ≥ 6 Tagen wieder
    r2 = w.run_all("test")                       # danach nur noch inkrementell
    assert all(d["mode"] == "incremental" for d in r2["dbs"].values())
    st = w.status()
    assert st["next"] > r["time"] and {d["name"] for d in st["dbs"]} == {"a.db", "b.db"}
    con.execute("SELECT 1").fetchall()           # die geteilte Verbindung bleibt offen und benutzbar


def test_weekly_never_raises_on_broken_file(tmp_path):
    bad = tmp_path / "kaputt.db"
    bad.write_bytes(b"das ist keine Datenbank" * 100)
    r = DBM.Weekly([bad], tmp_path / "s.json").run_all("test")
    assert r["ok"] is False and r["dbs"]["kaputt.db"]["error"]


if __name__ == "__main__":
    import tempfile
    for fn in (test_weekly_shrinks_files_and_shared_connections, test_weekly_never_raises_on_broken_file):
        fn(Path(tempfile.mkdtemp()))
    print("OK")
