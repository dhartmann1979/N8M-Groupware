"""N8M-Groupware: Seiten, Anmeldung, Admin-Center, Notzugang und Live-Box fürs N8-Portal, Umzug aus dem Portal."""
import io
import json
import sqlite3
import tarfile
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from n8m import n8_emergency as n8em, n8feed, n8mig
from n8m.auth import hash_password
from n8m.db import DB

H = {"X-N8": "1"}
KEY = "k" * 40
PW = "Notfall-Passphrase-2026"


@pytest.fixture
def client(app_mod):
    app_mod.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(app_mod.app) as c:
        c.A = app_mod
        yield c


def login(c, user="chef", pw="chef-passwort-1"):
    r = c.post("/api/auth/login", json={"username": user, "password": pw}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- Seiten und Anmeldung
def test_setup_needed_without_superadmin(app_mod):
    with TestClient(app_mod.app) as c:
        i = c.get("/api/info").json()
        assert i["setup_needed"] is True and i["login_required"] is True
        assert "/static/admin.js" in c.get("/").text                         # ohne Superadmin: Admin-Center mit Hinweis
        assert c.post("/api/auth/login", json={"username": "admin", "password": "admin"}, headers=H).status_code in (400, 401)


def test_pages_and_icons(client):
    i = client.get("/api/info").json()
    assert i["setup_needed"] is False and i["title"] == "N8M-Groupware" and "user" in i
    assert "/static/n8m.js" in client.get("/").text                          # Start: der Web-Client
    adm = client.get("/admin").text
    assert "/static/admin.js" in adm and "/static/n8logos/groupware.svg" in adm and "/static/n8logos/icons/n8m/favicon-32.png" in adm
    for p in ("/favicon.ico", "/branding/icon-192.png", "/static/n8logos/groupware-logo.svg", "/static/n8logos/icons/n8m/site.webmanifest"):
        assert client.get(p).status_code == 200, p
    for gone in ("/dashboard", "/portal", "/api/live", "/api/stats", "/mcp"):
        assert client.get(gone, follow_redirects=False).status_code in (404, 405), gone


def test_admin_needs_login_and_header(client):
    assert client.get("/api/admin/settings").status_code in (401, 403)
    login(client)
    assert client.post("/api/admin/settings", json={"changes": {}}).status_code == 403    # ohne X-N8
    d = client.get("/api/admin/settings").json()
    ids = {s["id"] for s in d["sections"]}
    assert {"dashboard", "data", "feed", "https"} <= ids and not any(i.startswith(("frn", "portal", "cluster", "mcp")) for i in ids)


def test_system_counts_and_domain_targets(client):
    login(client)
    s = client.get("/api/admin/system").json()
    assert s["app_version"] and s["counts"]["users"] == 1 and "mail_shared" in s["counts"] and s["packaged"] is False
    d = client.get("/api/admin/domains").json()
    assert [t["id"] for t in d["add"]["targets"]] == ["n8m", "admin"] and "Portal-Seite" not in d["intro"]
    assert client.post("/api/admin/domains", json={"domain": "admin.example.org"}, headers=H).json()["ok"]
    assert client.A.web_hosts()[0] == ("admin.example.org", "admin")                     # admin.… → Admin-Center
    assert "/static/admin.js" in client.get("/", headers={"host": "admin.example.org"}).text


def test_ticker_endpoint(client):
    r = client.get("/api/n8/ticker")
    assert r.status_code == 200 and isinstance(r.json(), dict)


# ---------------------------------------------------------------- 📰 Live-Box im N8-Portal und 🆘 Notzugang
def _feed(c, data=None, key=KEY):
    msg = {"id": uuid.uuid4().hex, "ts": time.time(), "path": n8feed.PATH, "data": data or {}}
    return c.post(n8feed.PATH, content=n8feed.seal(msg, key), headers=H)     # das Portal schickt X-N8 mit (n8feed.fetch)


def test_feed_summary_and_emergency(client):
    A = client.A
    assert _feed(client).status_code == 404                                    # ohne Sync-Schlüssel aus
    login(client)
    key = client.post("/api/admin/feed/key", json={}, headers=H).json()["key"]
    assert len(key) >= 32 and A.ctx.settings.get("feed.enabled") is True
    assert _feed(client, key="falsch" * 8).status_code == 403
    cfg = {"rev": n8em.new_rev(), "active": True, "user": "n8-notzugang", "hash": n8em.make_hash(PW), "by": "chef", "set_at": time.time()}
    r = _feed(client, {"emergency": n8em.payload(cfg)}, key)
    assert r.status_code == 200
    ans = n8feed.unseal(r.content, key)["data"]
    assert ans["system"] == "groupware" and any(k["label"] == "Postfächer" for k in ans["kpis"])
    st = client.get("/api/admin/emergency").json()
    assert st["active"] and st["user"] == "n8-notzugang"
    # mit dem Notzugang anmelden: Admin, ohne Postfach-Passwort aus dem Portal
    client.post("/api/auth/logout", json={}, headers=H)
    assert client.post("/api/auth/login", json={"username": "n8-notzugang", "password": "falsch-falsch"}, headers=H).status_code in (400, 401)
    me = login(client, "n8-notzugang", PW)
    assert me["user"]["role"] in ("admin", "superadmin")
    assert any(e["kind"] == "login" for e in n8feed.unseal(_feed(client, {}, key).content, key)["data"]["emergency"]["events"])
    # Widerruf entfernt das Konto
    _feed(client, {"emergency": n8em.payload({**cfg, "rev": cfg["rev"] + 1, "active": False})}, key)
    assert not A.EMERGENCY.active() and not A.ctx.db.q("SELECT 1 FROM users WHERE username = 'n8-notzugang'")


def test_emergency_accept_switch(client):
    login(client)
    assert client.post("/api/admin/emergency", json={"accept": False}, headers=H).json()["accept"] is False
    assert client.get("/api/admin/emergency").json()["accept"] is False


# ---------------------------------------------------------------- 📦 Umzug aus dem N8-Portal
def _portal_backup(tmp_path, pw="portal-backup-1"):
    """Ein Backup des Portals (adn-frn-server, .frnbak) mit Mail-Tabellen, einem FRN-Raum und einem Notzugang-Konto."""
    src = tmp_path / "portal"
    (src / "dav" / "collection-root" / "anna" / "kalender").mkdir(parents=True)
    (src / "dav" / "collection-root" / "anna" / "kalender" / "t1.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n")
    db = DB(src / "frnadn.db")
    now = time.time()
    for name, role, disp in (("anna", "superadmin", "Anna"), ("bernd", "user", "Bernd"), ("n8-notzugang", "admin", "🆘 Notzugang")):
        db.x("INSERT INTO users (username, password_hash, role, display_name, created_at) VALUES (?,?,?,?,?)",
             (name, hash_password("portal-passwort-1"), role, disp, now))
    db.x("INSERT INTO mail_aliases (user_id, address, created_at) VALUES (2, 'info@example.org', ?)", (now,))
    db.x("INSERT INTO settings (key, value, updated_at) VALUES ('mail.domains', '\"example.org\"', ?)", (now,))
    db.x("INSERT INTO settings (key, value, updated_at) VALUES ('mail.enabled', 'true', ?)", (now,))
    db.x("INSERT INTO settings (key, value, updated_at) VALUES ('frn.port', '10024', ?)", (now,))
    db.x("CREATE TABLE rooms (id INTEGER PRIMARY KEY, name TEXT)")
    db.x("INSERT INTO rooms (name) VALUES ('Nachtschicht')")
    db.conn.commit()
    db.conn.close()
    plain = tmp_path / "portal.tar.gz"
    with tarfile.open(plain, "w:gz") as tar:
        m = json.dumps({"format": "adn-frn-server-backup", "app": "adn-frn-server", "version": "2.79.0", "host": "portal"}).encode()
        ti = tarfile.TarInfo("manifest.json"); ti.size = len(m); tar.addfile(ti, io.BytesIO(m))
        tar.add(src / "frnadn.db", arcname="data/frnadn.db")
        tar.add(src / "dav", arcname="data/dav")
    out = tmp_path / "portal-backup.frnbak"
    n8mig.encrypt_file(plain, out, pw)
    return out


def test_portal_import(client, tmp_path):
    A = client.A
    login(client)
    f = _portal_backup(tmp_path)
    assert client.post("/api/admin/portal-import/upload", content=b"kein backup", headers=H).status_code == 400
    assert client.post("/api/admin/portal-import/upload", content=f.read_bytes(), headers=H).json()["ok"]
    assert client.post("/api/admin/portal-import/check", json={"password": "falsch-falsch"}, headers=H).status_code == 400
    p = client.post("/api/admin/portal-import/check", json={"password": "portal-backup-1"}, headers=H).json()
    assert p["user_count"] == 2 and p["domains"] == "example.org" and p["dav_files"] == 1 and p["mail_enabled"]
    assert client.post("/api/admin/portal-import", json={}, headers=H).status_code == 400              # ohne Bestätigung
    r = client.post("/api/admin/portal-import", json={"confirm": True}, headers=H).json()
    assert r["ok"] and r["tables"]["users"] == 2 and r["dav"] == 1 and r["relogin"]
    names = {x["username"] for x in A.ctx.db.q("SELECT username FROM users")}
    assert names == {"anna", "bernd"}                                          # chef ersetzt, Notzugang bleibt im Portal
    assert A.ctx.settings.get("mail.domains") == "example.org" and A.ctx.settings.get("mail.enabled") is True
    assert A.ctx.db.q("SELECT address FROM mail_aliases")[0]["address"] == "info@example.org"
    assert not A.ctx.db.q("SELECT name FROM sqlite_master WHERE name = 'rooms'")
    assert (A.DATA / "dav" / "collection-root" / "anna" / "kalender" / "t1.ics").exists()
    assert login(client, "anna", "portal-passwort-1")["user"]["role"] == "superadmin"
    assert client.get("/api/admin/portal-import").json()["last"]["result"]["tables"]["users"] == 2


def test_backup_api(client):
    login(client)
    assert client.post("/api/admin/backups", json={"password": "kurz"}, headers=H).status_code == 400
    r = client.post("/api/admin/backups", json={"password": "lang-genug-123"}, headers=H).json()
    assert r["name"].endswith(".n8mbak") and r["size"] > 0
    assert client.get("/api/admin/backups").json()["backups"][0]["name"] == r["name"]


def test_portal_url_for_the_app_menu(client):
    """📰 Der App-Menü-Eintrag N8-Portal: Adresse aus den Links des N8-Netzes, sonst die Quelle von Impressum/Datenschutz."""
    A = client.A
    login(client)
    A.ctx.db.kv_set("n8.links", json.dumps({"links": [{"system": "frn", "title": "Portal", "url": "https://www.example.org"}]}))
    assert client.get("/api/info").json()["portal_url"] == "https://www.example.org"
    A.ctx.db.kv_set("n8.links", "{}")
    assert client.get("/api/info").json()["portal_url"] in ("", A.LEGAL.source_url)
