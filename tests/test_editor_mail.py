"""2.38: N8 Editor (HTML cleaning), mail aliases per user, server-side signatures, news in HTML."""
import base64
import email

import pytest
from fastapi.testclient import TestClient

from n8m import htmlsafe, webmail

H = {"X-N8": "1"}


def test_htmlsafe():
    ok = lambda s: s.startswith("/api/portal/images/")
    out = htmlsafe.clean('<p style="text-align:center;color:red;background:url(x)" onclick="x">Hi <b>du</b><script>alert(1)</script>'
                         '<a href="javascript:x">a</a><a href="https://x.de">b</a><img src="/api/portal/images/3" style="width:50%;float:right" '
                         'data-wrap="right" data-gap="12" onerror="x"><img src="http://evil"><iframe>z</iframe><span style="font-family: Georgia; '
                         'font-size: 24px; text-decoration: line-through">s</span></p>', ok)
    assert "script" not in out and "onclick" not in out and "onerror" not in out and "javascript" not in out and "url(" not in out
    assert '<a href="https://x.de" target="_blank" rel="noopener noreferrer">b</a>' in out and "evil" not in out and "iframe" not in out
    assert 'data-wrap="right"' in out and "float: right" in out and "font-family: Georgia" in out and "line-through" in out
    assert htmlsafe.to_text("<p>Hallo <b>Welt</b></p><ul><li>a</li><li>b</li></ul>") == "Hallo Welt\n\n• a\n• b"


def test_compose_html_with_inline_picture():
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()
    m, r = webmail.compose("a@example.org", "A", {"to": "b@example.org", "subject": "x",
                                                  "html": f'<p style="text-align:justify">Hallo <u>du</u><img src="data:image/png;base64,{png}"></p><script>x</script>'})
    types = [p.get_content_type() for p in m.walk()]
    assert types == ["multipart/alternative", "text/plain", "multipart/related", "text/html", "image/png"]
    h = m.get_body(("html",)).get_content()
    assert "cid:" in h and "<script" not in h and "text-align: justify" in h
    assert "Hallo du" in m.get_body(("plain",)).get_content()


@pytest.fixture
def client(app_mod):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org, example.net"}, "t")
    with TestClient(A.app) as c:
        c.A = A
        c.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
        yield c


def test_aliases(client):
    A = client.A
    uid = [u for u in A.ctx.auth.users() if u["username"] == "chef"][0]["id"]
    r = client.post("/api/admin/mail/aliases", json={"user_id": uid, "address": "Info@example.org"}, headers=H).json()
    assert r["address"] == "info@example.org"
    for bad in ("info@example.org", "postmaster@example.org", "chef@example.net", "x@evil.org", "..a@example.org"):
        assert client.post("/api/admin/mail/aliases", json={"user_id": uid, "address": bad}, headers=H).status_code == 400
    box = [b for b in client.get("/api/admin/mail").json()["boxes"] if b["username"] == "chef"][0]
    assert "info@example.org" in box["aliases"] and box["custom_aliases"] == ["info@example.org"]
    from n8m import mailcfg
    assert mailcfg.sender_addresses(A.ctx.db, A.ctx.settings.all(), "chef") == ["chef@example.org", "chef@example.net", "info@example.org"]
    assert client.delete("/api/admin/mail/aliases/info@example.org", headers=H).json()["ok"]
    assert client.delete("/api/admin/mail/aliases/info@example.org", headers=H).status_code == 404


def test_signatures(client):
    A = client.A
    A.ctx.settings.update({"mail.signature": "<b>{name}</b> · {address}<script>x</script>"}, "t")
    d = client.get("/api/mail/signatures").json()
    assert d["items"] == [] and d["server"] == "<b>chef</b> · chef@example.org" and not d["force"]
    a = client.post("/api/mail/signatures", json={"name": "Privat", "html": "73 de <i>Dennis</i><img src='http://x'>", "def_new": True}, headers=H).json()["item"]
    assert a["html"] == "73 de <i>Dennis</i>" and a["def_new"] == 1
    b = client.post("/api/mail/signatures", json={"name": "Verein", "html": "Zeile 1\nZeile 2", "def_new": True, "def_reply": True}, headers=H).json()["item"]
    assert b["html"] == "Zeile 1<br>Zeile 2"
    items = {x["name"]: x for x in client.get("/api/mail/signatures").json()["items"]}
    assert items["Privat"]["def_new"] == 0 and items["Verein"]["def_new"] == 1                # only one default
    assert client.post("/api/mail/signatures", json={"name": " "}, headers=H).status_code == 400
    assert client.delete(f"/api/mail/signatures/{a['id']}", headers=H).json()["ok"]
    A.ctx.settings.update({"mail.signature_force": True}, "t")
    assert client.get("/api/mail/signatures").json()["force"]


