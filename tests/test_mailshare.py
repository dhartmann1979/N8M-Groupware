"""🔑 2.49: N8 Mail permissions – shared mailboxes, groups, mailbox and calendar sharing, „Send as“ / „Send on behalf of“."""
import json

import pytest
from fastapi.testclient import TestClient

from n8m import mailcfg, mailctl, mailshare, webmail
from n8m.auth import hash_password
from n8m.mailpw import mail_hash
from tests import fakemail

H = {"X-N8": "1"}


@pytest.fixture
def client(app_mod, monkeypatch):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org, example.net"}, "t")
    fakemail.STORE.clear()
    fakemail.LOG.clear()
    monkeypatch.setattr(A.fwebmail, "Box", fakemail.FakeBox)
    sent = []

    def fake_send(env_from, msg, rcpts):
        sent.append((env_from, rcpts, msg))
    monkeypatch.setattr(A.fwebmail, "send", fake_send)
    with TestClient(A.app) as c:
        c.A, c.sent = A, sent
        yield c


def login(c, name):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"username": name, "password": f"{name}-passwort-1"}, headers=H)
    assert r.status_code == 200, r.text


def uid_of(c, name):
    return c.A.ctx.db.q("SELECT id FROM users WHERE username = ?", (name,))[0]["id"]


def test_shared_mailbox_rights_and_send_as(client):
    c = client
    for n in ("anna", "bernd"):
        c.A.ctx.db.x("INSERT INTO users (username, password_hash, role, created_at, mail_hash) VALUES (?,?,?,?,?)",
                     (n, hash_password(f"{n}-passwort-1"), "user", 0, mail_hash(f"{n}-passwort-1")))
    login(c, "chef")
    # admin: a shared mailbox and a group
    r = c.post("/api/admin/mail/shared", json={"local": "team", "name": "Team N8"}, headers=H).json()
    assert r["ok"] and r["item"]["address"] == "team@example.org" and r["item"]["aliases"] == ["team@example.net"]
    ref = r["item"]["ref"]
    assert c.post("/api/admin/mail/shared", json={"local": "anna"}, headers=H).status_code == 400          # a user's mailbox
    assert c.post("/api/admin/mail/shared", json={"local": "postmaster"}, headers=H).status_code == 400    # role address
    assert c.post("/api/admin/mail/shared", json={"local": "Team"}, headers=H).status_code == 400          # taken
    g = c.post("/api/admin/mail/groups", json={"name": "Funkteam", "members": [uid_of(c, "anna")]}, headers=H).json()["item"]
    # permissions: the group reads and writes, bernd sends on behalf
    assert c.post("/api/mail/shares", json={"kind": "box", "ref": ref, "grantee": f"g:{g['id']}", "rights": ["write", "send_as"]},
                  headers=H).json()["rights"] == ["read", "write", "send_as"]
    c.post("/api/mail/shares", json={"kind": "box", "ref": ref, "grantee": f"u:{uid_of(c, 'bernd')}", "rights": ["read", "send_on_behalf"]}, headers=H)
    sh = c.get("/api/mail/shares", params={"kind": "box", "ref": ref}).json()
    assert [x["label"] for x in sh["grants"]] == ["👥 Funkteam", "bernd"] and sh["presets"][0]["label"] == "Prüfer"
    # the mail server: Dovecot/Postfix know the mailbox, Postfix lets anna send as team@ from a mail program
    S = c.A.ctx.settings.all()
    spec = mailcfg.build_spec(c.A.ctx.db, S, None, c.A.DATA)
    assert {"address": "team@example.org", "hash": spec["mailboxes"][-1]["hash"]} in spec["mailboxes"]
    assert ["team@example.net", "team@example.org"] in spec["aliases"]
    sp = mailctl.check_spec(json.loads(json.dumps(spec)), c.A.DATA)
    senders = mailctl.postfix_maps(sp)["senders"][0]
    assert "team@example.org anna@example.org\n" in senders and "bernd@example.org" not in senders.split("team@example.org")[1].split("\n")[0]
    # anna: sees the shared mailbox, reads, may not delete, sends as team@ – copy into „Sent“ of team@
    fakemail.put("team@example.org", "INBOX", fakemail.mail("Max <max@example.net>", "team@example.org", "Anfrage QSL", "Hallo Team"))
    login(c, "anna")
    me = c.get("/api/mail/me").json()
    assert [b["address"] for b in me["boxes"]] == ["anna@example.org", "team@example.org"]
    assert me["boxes"][1]["rights"] == ["read", "write", "send_as"]
    assert {"address": "team@example.org", "mode": "as", "ref": ref, "name": "Team N8"} in me["send"]
    items = c.get("/api/mail/list", params={"box": "team@example.org"}).json()["items"]
    assert items[0]["subject"] == "Anfrage QSL"
    assert c.get("/api/mail/msg", params={"box": "team@example.org", "folder": "INBOX", "uid": 1}).json()["text"].strip() == "Hallo Team"
    assert c.post("/api/mail/act", json={"box": "team@example.org", "folder": "INBOX", "uids": [1], "action": "delete"}, headers=H).status_code == 403
    assert c.post("/api/mail/act", json={"box": "team@example.org", "folder": "INBOX", "uids": [1], "action": "flag"}, headers=H).json()["ok"]
    r = c.post("/api/mail/send", json={"from": "team@example.org", "to": "max@example.net", "subject": "Re: Anfrage", "text": "Gern"}, headers=H).json()
    assert r["ok"] and "als team@example.org" in r["message"]
    env, rcpts, m = c.sent[-1]
    assert env == "team@example.org" and m["From"] == "Team N8 <team@example.org>" and m["Sender"] is None
    assert any(x[0] == "team@example.org" and x[1] == "append" and x[2] == "Sent" for x in fakemail.LOG)
    assert c.get("/api/mail/list", params={"box": "other@example.org"}).status_code == 403
    assert c.get("/api/mail/shares", params={"kind": "box", "ref": ref}).status_code == 403       # no „manage“
    # bernd: read-only – opening leaves the mail unread, sending on behalf sets Sender
    login(c, "bernd")
    fakemail.box("team@example.org")["INBOX"][1]["flags"].clear()
    c.get("/api/mail/msg", params={"box": "team@example.org", "folder": "INBOX", "uid": 1})
    assert "\\Seen" not in fakemail.box("team@example.org")["INBOX"][1]["flags"]
    assert c.post("/api/mail/act", json={"box": "team@example.org", "folder": "INBOX", "uids": [1], "action": "seen"}, headers=H).status_code == 403
    r = c.post("/api/mail/send", json={"from": "team@example.org", "to": "max@example.net", "subject": "Info", "text": "x"}, headers=H).json()
    assert "im Auftrag von team@example.org" in r["message"]
    env, rcpts, m = c.sent[-1]
    assert env == "bernd@example.org" and m["From"] == "Team N8 <team@example.org>" and m["Sender"] == "bernd <bernd@example.org>"
    assert c.post("/api/mail/send", json={"from": "chef@example.org", "to": "a@example.net", "text": "x"}, headers=H).status_code == 400
    # the owner shares the own mailbox, removing a right takes it away
    login(c, "anna")
    aref = f"u:{uid_of(c, 'anna')}"
    assert c.post("/api/mail/shares", json={"kind": "box", "ref": aref, "grantee": f"u:{uid_of(c, 'bernd')}", "rights": ["read"]}, headers=H).json()["ok"]
    login(c, "bernd")
    assert "anna@example.org" in [b["address"] for b in c.get("/api/mail/me").json()["boxes"]]
    login(c, "anna")
    c.post("/api/mail/shares", json={"kind": "box", "ref": aref, "grantee": f"u:{uid_of(c, 'bernd')}", "rights": []}, headers=H)
    login(c, "bernd")
    assert c.get("/api/mail/list", params={"box": "anna@example.org"}).status_code == 403
    # a switched-off shared mailbox is gone for everyone; deleting removes its permissions
    login(c, "chef")
    sid = int(ref[2:])
    c.post(f"/api/admin/mail/shared/{sid}", json={"disabled": True}, headers=H)
    assert mailshare.box_rights(c.A.ctx.db, c.A.ctx.settings.all(), {"id": uid_of(c, "anna")}, "team@example.org") == set()
    assert c.delete(f"/api/admin/mail/shared/{sid}", headers=H).json()["ok"]
    assert not c.A.ctx.db.q("SELECT 1 FROM mail_perms WHERE target = ?", (ref,))


def test_rights_cleanup_and_dav_permission(tmp_path):
    from n8m.db import DB
    db = DB(tmp_path / "t.db")
    S = {"mail.domains": "example.org"}
    for i, n in enumerate(("anna", "bernd", "carla"), 1):
        db.x("INSERT INTO users (username, password_hash, role, created_at, mail_hash) VALUES (?,?,?,?,?)", (n, "x", "user", 0, "h"))
    with pytest.raises(mailshare.ShareError):
        mailshare.set_grant(db, "box", "u:1", "u:1", ["read"], "t")                 # the owner has everything anyway
    with pytest.raises(mailshare.ShareError):
        mailshare.set_grant(db, "box", "u:1; DROP", "u:2", ["read"], "t")
    assert mailshare.set_grant(db, "cal", "u:1", "*", ["write"], "t") == ["read", "write"]
    assert mailshare.set_grant(db, "cal", "u:1", "u:2", ["send_as", "bogus"], "t") == []      # no calendar right → removed
    assert mailshare.cal_rights(db, S, {"id": 3}, "anna") == {"read", "write"}
    assert [c["dav"] for c in mailshare.calendars_for(db, S, {"id": 3})] == ["carla", "anna"]
    # CalDAV clients: own collections, the shared calendar read/write, nothing else
    assert mailshare.dav_permission(db, S, "carla", "carla/calendar") == "rw"
    assert mailshare.dav_permission(db, S, "carla", "anna/calendar") == "rw"
    assert mailshare.dav_permission(db, S, "carla", "anna/contacts") == ""
    assert mailshare.dav_permission(db, S, "carla", "anna") == "R"
    assert mailshare.dav_permission(db, S, "carla", "bernd/calendar") == ""
    mailshare.set_grant(db, "cal", "u:1", "*", ["read"], "t")
    assert mailshare.dav_permission(db, S, "carla", "anna/calendar") == "r"
    g = mailshare.group_save(db, {"name": "OV", "members": [2, 99]})
    assert [m["username"] for m in g["members"]] == ["bernd"]
    mailshare.set_grant(db, "box", "u:3", f"g:{g['id']}", ["read", "delete"], "t")
    assert mailshare.box_rights(db, S, {"id": 2}, "carla@example.org") == {"read", "delete"}
    mailshare.group_delete(db, g["id"])
    assert mailshare.box_rights(db, S, {"id": 2}, "carla@example.org") == set()


def test_compose_on_behalf():
    m, r = webmail.compose("team@example.org", "Team", {"to": "x@example.net", "text": "hi"}, on_behalf=("Anna", "anna@example.org"))
    assert m["From"] == "Team <team@example.org>" and m["Sender"] == "Anna <anna@example.org>" and r == ["x@example.net"]
    m, _ = webmail.compose("anna@example.org", "", {"to": "x@example.net", "text": "hi"}, on_behalf=("Anna", "anna@example.org"))
    assert m["Sender"] is None


def test_n8mail_app_page(client):
    """Alte Adressen /mail und /webmail aus dem Portal führen zu N8M; Icon-Set und Manifest von N8M-Groupware."""
    for old in ("/mail", "/webmail", "/owa"):
        assert client.get(old, follow_redirects=False).headers["location"] == "/n8m"
    html = client.get("/n8m").text
    assert "/static/n8logos/icons/n8m/favicon-32.png" in html and "/static/n8logos/groupware-mini.svg" in html
    assert client.get("/static/n8logos/icons/n8m/icon-192.png").status_code == 200
    assert client.get("/favicon.ico").status_code == 200
