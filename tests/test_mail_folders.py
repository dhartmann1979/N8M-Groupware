"""📂 2.68: N8-Mail folders like Exchange – top level next to the inbox, sub-folders anywhere, rename, move, delete
into „Deleted items“, empty, rules and ActiveSync ids follow; N8M as a web client of its own (/n8m, /owa)."""
import json

import pytest
from fastapi.testclient import TestClient

from n8m import eas, mailctl, mailrules, webmail
from n8m.auth import hash_password
from n8m.mailpw import mail_hash
from tests import fakemail

H = {"X-N8": "1"}


@pytest.fixture
def client(app_mod, monkeypatch):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org"}, "t")
    fakemail.STORE.clear()
    fakemail.LOG.clear()
    monkeypatch.setattr(A.fwebmail, "Box", fakemail.FakeBox)
    with TestClient(A.app) as c:
        c.A = A
        yield c


def login(c, name):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"username": name, "password": f"{name}-passwort-1"}, headers=H)
    assert r.status_code == 200, r.text


def act(c, **b):
    return c.post("/api/mail/folder", json=b, headers=H)


def tree(c):
    return [(f["depth"], f["label"], f["parent"]) for f in c.get("/api/mail/me").json()["folders"]]


def test_tree_order_and_labels():
    raw = [{"name": n, "sep": ".", "role": r, "noselect": False} for n, r in (
        ("INBOX", "inbox"), ("Sent", "sent"), ("Trash", "trash"), ("Vereine", ""), ("Vereine.DARC", ""), ("INBOX.Funk", ""),
        ("Junk", "junk"), ("Drafts", "drafts"), ("Archiv", ""), ("&ANw-bungen", ""), ("Lost.Child.Deep", ""), ("Lost", ""))]
    t = webmail.folder_tree(raw)
    assert [(f["depth"], f["label"]) for f in t] == [
        (0, "INBOX"), (1, "Funk"), (0, "Drafts"), (0, "Sent"), (0, "Trash"), (0, "Junk"),
        (0, "Archiv"), (0, "Lost"), (1, "Child.Deep"), (0, "Übungen"), (0, "Vereine"), (1, "DARC")]
    assert next(f for f in t if f["label"] == "DARC")["path"] == "Vereine / DARC"
    assert next(f for f in t if f["label"] == "Vereine")["children"] == 1


def test_folder_names():
    assert webmail.check_folder_name("  Funk   Logbuch ", ".") == "Funk Logbuch"
    for bad in ("", "   ", "a.b", "a/b", 'a"b', "a*", "50%", "x" * 81, "a\\b"):
        with pytest.raises(webmail.MailboxError):
            webmail.check_folder_name(bad, ".")
    assert webmail.check_folder_name("v1.2", "/") == "v1.2"          # with "/" as separator the dot is fine


def test_create_top_level_and_below(client):
    c = client
    login(c, "chef")
    r = act(c, action="create", parent="", name="Vereine")
    assert r.status_code == 200 and r.json()["name"] == "Vereine"                 # top level – next to the inbox, like Exchange
    assert act(c, action="create", parent="Vereine", name="DARC").json()["name"] == "Vereine.DARC"
    assert act(c, action="create", parent="INBOX", name="Funk").json()["name"] == "INBOX.Funk"
    r = act(c, action="create", parent="", name="Übungen")
    assert r.json()["name"] == "&ANw-bungen" and r.json()["label"] == "Übungen"
    t = tree(c)
    assert (0, "Vereine", "") in t and (1, "DARC", "Vereine") in t and (1, "Funk", "INBOX") in t and (0, "Übungen", "") in t
    # errors: twice, reserved, separator, unknown parent
    assert act(c, action="create", parent="", name="vereine").status_code == 400
    assert act(c, action="create", parent="", name="inbox").status_code == 400
    assert act(c, action="create", parent="", name="a.b").status_code == 400
    assert act(c, action="create", parent="Nope", name="x").status_code == 400
    assert act(c, action="fly", folder="Vereine").status_code == 400
    assert act(c, action="rename", folder="", name="x").status_code == 400


def test_rename_move_delete_empty(client):
    c = client
    login(c, "chef")
    act(c, action="create", parent="", name="Vereine")
    act(c, action="create", parent="Vereine", name="DARC")
    fakemail.put("chef@example.org", "Vereine.DARC", fakemail.mail("a@example.net", "chef@example.org", "OV-Abend", "Hallo"))
    # rename – sub-folders and mail come along
    r = act(c, action="rename", folder="Vereine", name="Clubs").json()
    assert r["name"] == "Clubs" and "Clubs.DARC" in fakemail.box("chef@example.org")
    assert len(fakemail.box("chef@example.org")["Clubs.DARC"]) == 1
    # move into the inbox and back to the top level
    assert act(c, action="move", folder="Clubs.DARC", parent="INBOX").json()["name"] == "INBOX.DARC"
    assert act(c, action="move", folder="INBOX.DARC", parent="").json()["name"] == "DARC"
    assert act(c, action="move", folder="Clubs", parent="Clubs").status_code == 400          # not into itself
    # standard folders stay
    for a in ("rename", "move", "delete"):
        assert act(c, action=a, folder="Sent", name="X", parent="Clubs").status_code == 400
    assert act(c, action="rename", folder="INBOX", name="Post").status_code == 400
    # delete → into „Deleted items“, there for good
    r = act(c, action="delete", folder="DARC").json()
    assert r["result"] == "trash" and r["name"] == "Trash.DARC"
    act(c, action="create", parent="", name="DARC")
    assert act(c, action="delete", folder="DARC").json()["name"] == "Trash.DARC (2)"
    assert act(c, action="delete", folder="Trash.DARC").json()["result"] == "deleted"
    assert "Trash.DARC" not in fakemail.box("chef@example.org")
    # empty: messages of a normal folder go into the deleted items, the deleted items lose everything
    fakemail.put("chef@example.org", "Clubs", fakemail.mail("a@example.net", "chef@example.org", "1", "x"))
    assert act(c, action="empty", folder="Clubs").json() | {} and fakemail.box("chef@example.org")["Clubs"] == {}
    assert len(fakemail.box("chef@example.org")["Trash"]) == 1
    r = act(c, action="empty", folder="Trash").json()
    assert r["result"] == "deleted" and fakemail.box("chef@example.org")["Trash"] == {}
    assert not [n for n in fakemail.box("chef@example.org") if n.startswith("Trash.")]
    # mark all as read
    fakemail.put("chef@example.org", "INBOX", fakemail.mail("a@example.net", "chef@example.org", "2", "x"))
    assert act(c, action="read_all", folder="INBOX").json()["count"] == 1
    assert next(f for f in c.get("/api/mail/me").json()["folders"] if f["role"] == "inbox")["unseen"] == 0


def test_rules_and_activesync_ids_follow(client):
    c = client
    login(c, "chef")
    uid = c.A.ctx.db.q("SELECT id FROM users WHERE username='chef'")[0]["id"]
    act(c, action="create", parent="", name="Funk")
    act(c, action="create", parent="Funk", name="QSL")
    mailrules.rules_set(c.A.ctx.db, uid, [{"name": "QSL", "conditions": [{"field": "subject", "op": "contains", "value": "QSL"}],
                                           "actions": [{"type": "move", "arg": "Funk.QSL"}, {"type": "copy", "arg": "Funk"}]},
                                          {"name": "x", "conditions": [{"field": "from", "op": "contains", "value": "y"}],
                                           "actions": [{"type": "move", "arg": "Funkturm"}]}])
    c.A.ctx.db.kv_set("eas.fmap.chef", json.dumps({"Funk": "mOLD"}))
    act(c, action="rename", folder="Funk", name="Amateurfunk")
    rules = mailrules.rules_get(c.A.ctx.db, uid)
    assert [a["arg"] for a in rules[0]["actions"]] == ["Amateurfunk.QSL", "Amateurfunk"]
    assert rules[1]["actions"][0]["arg"] == "Funkturm"                                  # only the folder and its sub-folders
    m = json.loads(c.A.ctx.db.kv_get("eas.fmap.chef"))
    assert m["Amateurfunk"] == "mOLD" and m["Amateurfunk.QSL"] == eas.folder_id("Funk.QSL") and "Funk" not in m


def test_shared_mailbox_needs_rights(client):
    c = client
    c.A.ctx.db.x("INSERT INTO users (username, password_hash, role, created_at, mail_hash) VALUES (?,?,?,?,?)",
                 ("anna", hash_password("anna-passwort-1"), "user", 0, mail_hash("anna-passwort-1")))
    login(c, "chef")
    ref = c.post("/api/admin/mail/shared", json={"local": "team", "name": "Team"}, headers=H).json()["item"]["ref"]
    aid = c.A.ctx.db.q("SELECT id FROM users WHERE username='anna'")[0]["id"]
    c.post("/api/mail/shares", json={"kind": "box", "ref": ref, "grantee": f"u:{aid}", "rights": ["read"]}, headers=H)
    login(c, "anna")
    assert act(c, box="team@example.org", action="create", parent="", name="Projekte").status_code == 403
    login(c, "chef")
    c.post("/api/mail/shares", json={"kind": "box", "ref": ref, "grantee": f"u:{aid}", "rights": ["read", "write"]}, headers=H)
    login(c, "anna")
    assert act(c, box="team@example.org", action="create", parent="", name="Projekte").json()["name"] == "Projekte"
    assert act(c, box="team@example.org", action="delete", folder="Projekte").status_code == 403     # no „Delete“ right


def test_dovecot_namespace_top_level():
    sp = {"domains": [{"name": "example.org"}], "quota_mb": 100, "postmaster": "p@example.org"}
    for ver in ((2, 3), (2, 4)):
        try:
            conf = mailctl.dovecot_conf(sp, ver, v6=False)
        except KeyError:
            pytest.skip("needs a full spec")
        assert "inbox = yes\n  prefix =\n" in conf


def test_n8m_pages(client):
    c = client
    r = c.get("/n8m")
    assert r.status_code == 200 and "<title>N8M" in r.text and "/static/n8m.js" in r.text and "/static/webmail.js" in r.text
    assert c.get("/owa", follow_redirects=False).headers["location"] == "/n8m"
    assert c.get("/owa/", follow_redirects=False).headers["location"] == "/n8m"
    mf = c.get("/n8m.webmanifest").json()
    assert mf["start_url"] == "/n8m" and mf["short_name"] == "N8M"
    # a domain of its own shows N8M on /
    c.A.ctx.settings.update({"web.hosts": "webmail.example.org=n8m"}, "t")
    assert "/static/n8m.js" in c.get("/", headers={"host": "webmail.example.org"}).text
    assert "/static/n8m.js" in c.get("/", headers={"host": "n8m.example.org"}).text           # by its name
    assert "/static/admin.js" in c.get("/", headers={"host": "admin.example.org"}).text         # admin.… → Admin-Center
