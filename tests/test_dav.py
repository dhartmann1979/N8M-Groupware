"""2.38: 📅 calendar & 👤 contacts – CalDAV/CardDAV gateway (Radicale), JSON API, iMIP invitations (Outlook-compatible)."""
import base64
import email

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("radicale")
from n8m import dav as D  # noqa: E402
from n8m import webmail  # noqa: E402

H = {"X-N8": "1"}


@pytest.fixture
def client(app_mod, monkeypatch):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org"}, "t")
    sent = []

    async def fake_deliver(addr, frm, name, b, store="", sender=None):
        m, r = webmail.compose(frm, name, b, on_behalf=sender)
        sent.append((frm, r, m))
        return r
    monkeypatch.setattr(A, "_deliver", fake_deliver)
    with TestClient(A.app) as c:
        c.A, c.sent = A, sent
        c.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
        yield c


def test_contacts_api(client):
    r = client.post("/api/mail/contacts", json={"given": "Max", "family": "Muster", "emails": ["max@example.net", "kaputt"],
                                                "callsign": "dl1abc", "phones": ["+49 571 1"]}, headers=H).json()
    uid = r["item"]["uid"]
    items = client.get("/api/mail/contacts").json()["items"]
    assert items[0]["name"] == "Max Muster" and items[0]["emails"] == ["max@example.net"] and items[0]["callsign"] == "DL1ABC"
    assert client.post("/api/mail/contacts", json={"name": ""}, headers=H).status_code == 400
    vcf = "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Erika\r\nEMAIL:erika@example.com\r\nEND:VCARD\r\n"
    assert client.post("/api/mail/contacts/import", json={"text": vcf}, headers=H).json()["count"] == 1
    assert "erika@example.com" in client.get("/api/mail/contacts/export").text
    assert client.delete(f"/api/mail/contacts/{uid}", headers=H).json()["ok"]
    assert [c["name"] for c in client.get("/api/mail/contacts").json()["items"]] == ["Erika"]


def test_calendar_and_invitation(client):
    ev = {"summary": "OV-Abend", "start": "2026-12-01T19:00:00+01:00", "end": "2026-12-01T21:00:00+01:00", "repeat": "weekly",
          "reminder": 30, "location": "Minden", "attendees": [{"email": "max@example.net", "name": "Max"}]}
    r = client.post("/api/mail/calendar", json={"event": ev}, headers=H).json()
    assert r["ok"] and "1" in r["message"]
    frm, rcpts, m = client.sent[-1]
    assert frm == "chef@example.org" and rcpts == ["max@example.net"]
    cal = [p for p in m.walk() if p.get_content_type() == "text/calendar"][0]
    assert cal.get_param("method") == "REQUEST"
    text = cal.get_payload(decode=True).decode()
    assert "METHOD:REQUEST" in text and "ORGANIZER;CN=chef:mailto:chef@example.org" in text and "RSVP=TRUE" in text
    assert any(p.get_filename() == "invite.ics" for p in m.walk())
    items = client.get("/api/mail/calendar", params={"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}).json()["items"]
    assert len(items) == 5 and items[0]["summary"] == "OV-Abend" and items[0]["reminder"] == 30
    uid = items[0]["uid"]
    # the ICS subscription for Outlook
    feed = client.post("/api/mail/dav/feed", json={}, headers=H).json()["feed"]
    tok = feed.rsplit("/", 1)[1]
    assert "SUMMARY:OV-Abend" in client.get(f"/dav-feed/{tok}").text
    assert client.get("/dav-feed/" + "x" * 30 + ".ics").status_code == 404
    # cancel → CANCEL to the attendees
    assert client.delete(f"/api/mail/calendar/{uid}", headers=H).json()["ok"]
    assert "METHOD:CANCEL" in [p for p in client.sent[-1][2].walk() if p.get_content_type() == "text/calendar"][0].get_payload(decode=True).decode()


def test_answer_invitation(client, monkeypatch):
    inv = D.ical({"uid": "x1@outlook", "summary": "Treffen", "start": "2026-12-05T10:00:00+00:00", "end": "2026-12-05T11:00:00+00:00",
                  "attendees": [{"email": "chef@example.org", "name": "Chef"}, {"email": "b@example.com"}]}, ("boss@example.com", "Boss"), "REQUEST")
    parsed = D.parse_invite(inv)

    async def fake_box(addr, fn, *a):
        return {"invite": parsed}
    monkeypatch.setattr(client.A, "_box", fake_box)
    r = client.post("/api/mail/invite", json={"folder": "INBOX", "uid": 1, "partstat": "ACCEPTED"}, headers=H).json()
    assert r["ok"] and r["partstat"] == "ACCEPTED"
    frm, rcpts, m = client.sent[-1]
    assert rcpts == ["boss@example.com"]
    reply = [p for p in m.walk() if p.get_content_type() == "text/calendar"][0]
    assert reply.get_param("method") == "REPLY"
    t = reply.get_payload(decode=True).decode()
    assert "PARTSTAT=ACCEPTED" in t and "b@example.com" not in t
    items = client.get("/api/mail/calendar", params={"start": "2026-12-05T00:00:00+00:00", "end": "2026-12-06T00:00:00+00:00"}).json()["items"]
    assert items[0]["summary"] == "Treffen" and items[0]["organizer"]["email"] == "boss@example.com"
    # the organizer's event cannot be changed by the attendee
    assert client.post("/api/mail/calendar", json={"event": {**items[0], "summary": "x"}}, headers=H).status_code == 400


def test_dav_gateway(client):
    cred = base64.b64encode(b"chef@example.org:chef-passwort-1").decode()
    assert client.request("PROPFIND", "/dav/", headers={"Depth": "0"}).status_code == 401
    bad = base64.b64encode(b"chef:falsch").decode()
    assert client.request("PROPFIND", "/dav/", headers={"Depth": "0", "Authorization": "Basic " + bad}).status_code == 401
    r = client.request("PROPFIND", "/dav/", headers={"Depth": "0", "Authorization": "Basic " + cred})
    assert r.status_code == 207 and "/dav/chef/" in r.text
    r = client.request("PROPFIND", "/dav/chef/", headers={"Depth": "1", "Authorization": "Basic " + cred})
    assert r.status_code == 207 and "/dav/chef/calendar/" in r.text and "/dav/chef/contacts/" in r.text
    vcf = b"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:k1\r\nFN:Per DAV\r\nEMAIL:dav@example.com\r\nEND:VCARD\r\n"
    assert client.put("/dav/chef/contacts/k1.vcf", content=vcf, headers={"Authorization": "Basic " + cred,
                                                                       "Content-Type": "text/vcard"}).status_code == 201
    assert "Per DAV" in [c["name"] for c in client.get("/api/mail/contacts").json()["items"]]
    assert client.get("/dav/other/calendar/", headers={"Authorization": "Basic " + cred}).status_code == 403
    assert client.get("/.well-known/caldav", follow_redirects=False).headers["location"] == "/dav/"


def test_shared_calendar(client):
    """🔑 2.49: a calendar shared with another user – webmail API (read, write) and CalDAV clients."""
    from n8m.auth import hash_password
    A = client.A
    A.ctx.db.x("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)", ("anna", hash_password("anna-passwort-1"), "user", 0))
    anna = A.ctx.db.q("SELECT id FROM users WHERE username='anna'")[0]["id"]
    chef = A.ctx.db.q("SELECT id FROM users WHERE username='chef'")[0]["id"]
    client.post("/api/mail/calendar", json={"event": {"summary": "Fieldday", "start": "2026-12-05T10:00:00+01:00",
                                                      "end": "2026-12-05T16:00:00+01:00"}}, headers=H)
    rng = {"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}
    assert client.post("/api/mail/shares", json={"kind": "cal", "ref": f"u:{chef}", "grantee": f"u:{anna}", "rights": ["read"]},
                       headers=H).json()["ok"]
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "anna", "password": "anna-passwort-1"}, headers=H)
    cals = client.get("/api/mail/calendars").json()["items"]
    assert [c["dav"] for c in cals] == ["anna", "chef"] and cals[1]["rights"] == ["read"] and cals[1]["caldav"].endswith("/dav/chef/calendar/")
    items = client.get("/api/mail/calendar", params={**rng, "cal": f"u:{chef}"}).json()["items"]
    assert [e["summary"] for e in items] == ["Fieldday"]
    assert client.post("/api/mail/calendar", json={"cal": f"u:{chef}", "event": {"summary": "x", "start": "2026-12-06T10:00:00+01:00",
                                                                               "end": "2026-12-06T11:00:00+01:00"}}, headers=H).status_code == 403
    cred = base64.b64encode(b"anna:anna-passwort-1").decode()
    r = client.get("/dav/chef/calendar/", headers={"Authorization": "Basic " + cred})
    assert r.status_code == 200 and "Fieldday" in r.text
    assert client.put("/dav/chef/calendar/x.ics", content=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
                      headers={"Authorization": "Basic " + cred, "Content-Type": "text/calendar"}).status_code == 403
    assert client.get("/dav/chef/contacts/", headers={"Authorization": "Basic " + cred}).status_code == 403
    # write right: anna adds an event to the shared calendar – chef is the organizer
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    client.post("/api/mail/shares", json={"kind": "cal", "ref": f"u:{chef}", "grantee": f"u:{anna}", "rights": ["read", "write"]}, headers=H)
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "anna", "password": "anna-passwort-1"}, headers=H)
    r = client.post("/api/mail/calendar", json={"cal": f"u:{chef}", "event": {"summary": "OV-Treffen", "start": "2026-12-06T10:00:00+01:00",
                                                                            "end": "2026-12-06T11:00:00+01:00"}}, headers=H).json()
    assert r["ok"] and r["item"]["organizer"]["email"] == "chef@example.org"
    assert client.delete(f"/api/mail/calendar/{r['item']['uid']}", params={"cal": f"u:{chef}"}, headers=H).status_code == 403
