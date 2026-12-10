"""2.52: 📱 Exchange ActiveSync and 🔎 Autodiscover – a simulated phone against the dashboard (IMAP is a fake, Radicale real)."""
import base64
import contextlib
import email
import struct
import time

import pytest
from fastapi.testclient import TestClient

from n8m import eas as E
from n8m import eas_tz as T
from n8m import autodiscover as AD
from n8m.wbxml import Node, decode, encode

pytest.importorskip("radicale")
H = {"X-N8": "1"}
PW = "chef-passwort-1"
AUTH = "Basic " + base64.b64encode(f"chef:{PW}".encode()).decode()


# ---------------------------------------------------------------- a small IMAP stand-in
class FakeMail:
    def __init__(self):
        self.f = {n: {"uidv": 7, "next": 1, "msgs": {}} for n in ("INBOX", "Sent", "Trash", "Drafts", "Junk", "Projekte")}
        self.roles = {"Sent": "sent", "Trash": "trash", "Drafts": "drafts", "Junk": "junk", "INBOX": "inbox"}

    def put(self, folder, raw, flags=(), ts=None):
        b = self.f[folder]
        uid = b["next"]
        b["next"] += 1
        b["msgs"][uid] = [raw, set(flags), ts or time.time()]
        return uid

    # the interface of eas.ImapMail
    def folders(self):
        return [{"name": n, "sep": "/", "role": self.roles.get(n, "")} for n in self.f]

    def role(self, r):
        return next((n for n, x in self.roles.items() if x == r), "INBOX")

    def token(self, name):
        b = self.f[name]
        return f"{b['next']}|{len(b['msgs'])}|" + ",".join(f"{u}{''.join(sorted(m[1]))}" for u, m in sorted(b["msgs"].items()))

    def items(self, name, since):
        b = self.f[name]
        return b["uidv"], {str(u): ("r" if "\\Seen" in m[1] else "") + ("f" if "\\Flagged" in m[1] else "")
                           for u, m in b["msgs"].items() if not since or m[2] >= since.timestamp()}

    def fetch(self, name, uids):
        b = self.f[name]["msgs"]
        return {str(u): (b[int(u)][0], " ".join(sorted(b[int(u)][1])), b[int(u)][2]) for u in uids if int(u) in b}

    def flag(self, name, uid, seen=None, flagged=None):
        m = self.f[name]["msgs"][int(uid)]
        for on, fl in ((seen, "\\Seen"), (flagged, "\\Flagged")):
            if on is True:
                m[1].add(fl)
            elif on is False:
                m[1].discard(fl)

    def add_flag(self, name, uid, flag):
        self.f[name]["msgs"][int(uid)][1].add(flag)

    def expunge(self, name, uids):
        for u in uids:
            self.f[name]["msgs"].pop(int(u), None)

    def move(self, name, uid, dest):
        m = self.f[name]["msgs"].pop(int(uid))
        return str(self.put(dest, m[0], m[1], m[2]))

    def append(self, name, raw, flags="(\\Seen)"):
        self.put(name, raw, {"\\Seen"})

    def search(self, name, text, limit=100):
        return [str(u) for u, m in sorted(self.f[name]["msgs"].items(), reverse=True) if text.lower().encode() in m[0].lower()][:limit]

    def all_uids(self, name):
        return [str(u) for u in self.f[name]["msgs"]]

    def create(self, name):
        self.f[name] = {"uidv": 1, "next": 1, "msgs": {}}

    def rename(self, old, new):
        self.f[new] = self.f.pop(old)

    def delete_folder(self, name):
        self.f.pop(name)


def mail(subject="Hallo", frm="Max <max@example.net>", text="Erste Zeile\nZweite Zeile", att=False, html=False):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "chef@example.org", subject
    m["Date"] = email.utils.formatdate()
    m["Message-ID"] = email.utils.make_msgid()
    m.set_content(text)
    if html:
        m.add_alternative(f"<p><b>{text}</b></p>", subtype="html")
    if att:
        m.add_attachment(b"PDFDATA" * 10, maintype="application", subtype="pdf", filename="plan.pdf")
    return m.as_bytes()


@pytest.fixture
def phone(app_mod, monkeypatch):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", PW)
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org"}, "t")
    fm = FakeMail()
    sent = []
    monkeypatch.setattr(A, "_eas_mailbox", lambda addr: contextlib.nullcontext(fm))
    monkeypatch.setattr(A, "_eas_send", lambda sender, msg, rcpts: sent.append((sender, msg, rcpts)))
    with TestClient(A.app) as c:
        c.A, c.fm, c.sent, c.key = A, fm, sent, ""
        yield c


def call(c, cmd, node=None, raw=None, key=None, dev="TESTDEV1", version="14.1", query=None):
    hdr = {"Authorization": AUTH, "MS-ASProtocolVersion": version, "Content-Type": "application/vnd.ms-sync.wbxml", "User-Agent": "Apple-iPhone/2101"}
    k = c.key if key is None else key
    if k:
        hdr["X-MS-PolicyKey"] = k
    q = query or f"Cmd={cmd}&User=chef&DeviceId={dev}&DeviceType=iPhone"
    r = c.post(f"/Microsoft-Server-ActiveSync?{q}", content=encode(node) if node is not None else (raw or b""), headers=hdr)
    return r, (decode(r.content) if r.content[:1] == b"\x03" else None)


def provision(c, dev="TESTDEV1"):
    p = Node("Provision:Provision")
    p.add("Settings:DeviceInformation").add("Settings:Set").add("Settings:Model", "iPhone15,3")
    p.add("Policies").add("Policy").add("PolicyType", E.POLICY_TYPE)
    r, d = call(c, "Provision", p, key="0", dev=dev)
    assert d.get("Status") == "1"
    pol = d.path("Policies", "Policy")
    assert pol.get("Status") == "1" and pol.find("Data") is not None
    temp = pol.get("PolicyKey")
    p2 = Node("Provision:Provision")
    x = p2.add("Policies").add("Policy")
    x.add("PolicyType", E.POLICY_TYPE)
    x.add("PolicyKey", temp)
    x.add("Status", 1)
    r, d = call(c, "Provision", p2, key=temp, dev=dev)
    final = d.path("Policies", "Policy").get("PolicyKey")
    assert final and final != temp
    c.key = final
    return final


def folder_sync(c, key="0"):
    n = Node("FolderHierarchy:FolderSync")
    n.add("SyncKey", key)
    r, d = call(c, "FolderSync", n)
    return d


def sync(c, cid, key, commands=None, body_type=2, window=50, filter_type=None):
    s = Node("AirSync:Sync")
    col = s.add("Collections").add("Collection")
    col.add("SyncKey", key)
    col.add("CollectionId", cid)
    if key != "0":
        col.add("DeletesAsMoves", 1)
        col.add("GetChanges")
        col.add("WindowSize", window)
        o = col.add("Options")
        if filter_type is not None:
            o.add("FilterType", filter_type)
        bp = o.add("AirSyncBase:BodyPreference")
        bp.add("AirSyncBase:Type", body_type)
        bp.add("AirSyncBase:TruncationSize", 200000)
    if commands is not None:
        col.children.append(commands)
    r, d = call(c, "Sync", s)
    assert r.status_code == 200, r.content
    return d.path("Collections", "Collection")


# ---------------------------------------------------------------- units
def test_wbxml_roundtrip_and_query():
    n = Node("AirSync:Sync")
    c = n.add("Collections").add("Collection")
    c.add("SyncKey", "0")
    c.add("AirSyncBase:BodyPreference").add("AirSyncBase:Type", 2)
    c.add("ComposeMail:Mime", b"\x00\x01binary")
    c.add("Email:Read", "1")
    raw = encode(n)
    assert raw[:4] == b"\x03\x01\x6a\x00"
    assert decode(raw) == n
    assert decode(raw).path("Collections", "Collection").get("SyncKey") == "0"
    # base64 query (MS-ASHTTP): version 14.1, Cmd Sync, DeviceId, policy key, device type, User
    b = bytes([141, 0]) + struct.pack("<H", 0x0407) + bytes([6]) + b"ABC123" + bytes([4]) + struct.pack("<I", 4242) + bytes([6]) + b"iPhone"
    b += bytes([8, 4]) + b"chef"
    q = E.parse_query(base64.b64encode(b).decode())
    assert q == {"ProtocolVersion": "14.1", "Cmd": "Sync", "DeviceId": "ABC123", "PolicyKey": "4242", "DeviceType": "iPhone", "User": "chef"}
    assert E.parse_query("Cmd=Ping&DeviceId=x1&DeviceType=SAMSUNG")["Cmd"] == "Ping"
    assert E.utf7_decode("Entw&APw-rfe") == "Entwürfe" and E.utf7_encode("Entwürfe") == "Entw&APw-rfe"


def test_timezone_blob():
    z = T.BlobTZ(T.blob("Europe/Berlin", 2026))
    assert z.bias == -60 and z.dst_bias == -60
    assert z.local_date(T.parse_time("20261130T230000Z")).isoformat() == "2026-12-01"      # winter: UTC+1
    assert z.local_date(T.parse_time("20260714T220000Z")).isoformat() == "2026-07-15"      # summer: UTC+2
    assert T.BlobTZ(T.blob("UTC")).bias == 0


def test_autodiscover(phone):
    c = phone
    req = (f'<?xml version="1.0" encoding="utf-8"?><Autodiscover xmlns="{AD.NS_REQ_MOBILE}"><Request><EMailAddress>chef@example.org</EMailAddress>'
           f'<AcceptableResponseSchema>{AD.MOBILE}</AcceptableResponseSchema></Request></Autodiscover>')
    r = c.post("/Autodiscover/Autodiscover.xml", content=req)
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    r = c.post("/Autodiscover/Autodiscover.xml", content=req, headers={"Authorization": AUTH})
    assert r.status_code == 200 and "<Type>MobileSync</Type>" in r.text
    assert "https://mail.example.org/Microsoft-Server-ActiveSync" in r.text
    req2 = req.replace(AD.NS_REQ_MOBILE, AD.NS_REQ_OUTLOOK).replace(AD.MOBILE, AD.OUTLOOK)
    r = c.post("/autodiscover/autodiscover.xml", content=req2, headers={"Authorization": AUTH})
    assert "<Type>IMAP</Type>" in r.text and "<Port>993</Port>" in r.text and "<Port>465</Port>" in r.text
    r = c.post("/autodiscover/autodiscover.xml", content=req.replace("chef@example.org", "fremd@example.org"), headers={"Authorization": AUTH})
    assert "<ErrorCode>500</ErrorCode>" in r.text
    assert c.post("/autodiscover/autodiscover.xml", content=b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', headers={"Authorization": AUTH}).status_code == 200
    j = c.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=ActiveSync").json()
    assert j == {"Protocol": "ActiveSync", "Url": "https://mail.example.org/Microsoft-Server-ActiveSync"}
    assert c.get("/AutoDiscover/AutoDiscover.json/v1.0/chef@example.org?Protocol=AutodiscoverV1").json()["Url"].endswith("/autodiscover/autodiscover.xml")
    assert c.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=Ews").json()["Url"].endswith("/EWS/Exchange.asmx")   # 2.56
    assert c.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=Pop3").status_code == 400
    x = c.get("/.well-known/autoconfig/mail/config-v1.1.xml?emailaddress=chef@example.org").text
    assert "<hostname>mail.example.org</hostname>" in x and "<port>993</port>" in x
    assert c.get("/mail/config-v1.1.xml", headers={"host": "autoconfig.example.org"}).status_code == 200
    c.A.ctx.settings.update({"mail.autodiscover": False}, "t")
    assert c.get("/.well-known/autoconfig/mail/config-v1.1.xml").status_code == 404


def test_own_exchange_host(phone):
    """2.54: own subdomain for Exchange – ActiveSync and Autodiscover answer at exchange.<domain>, IMAP/SMTP stay on mail.<domain>."""
    from n8m import mailcfg
    c = phone
    c.A.ctx.settings.update({"mail.exchange_host": "exchange"}, "t")
    s = c.A.ctx.settings.all()
    assert mailcfg.exchange_host(s, "example.org") == "exchange.example.org"
    assert "exchange.example.org" in mailcfg.cert_names(s)
    req = (f'<?xml version="1.0" encoding="utf-8"?><Autodiscover xmlns="{AD.NS_REQ_MOBILE}"><Request><EMailAddress>chef@example.org</EMailAddress>'
           f'<AcceptableResponseSchema>{AD.MOBILE}</AcceptableResponseSchema></Request></Autodiscover>')
    r = c.post("/autodiscover/autodiscover.xml", content=req, headers={"Authorization": AUTH, "host": "exchange.example.org"})
    assert "https://exchange.example.org/Microsoft-Server-ActiveSync" in r.text
    j = c.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=AutodiscoverV1").json()
    assert j["Url"] == "https://exchange.example.org/autodiscover/autodiscover.xml"
    x = c.get("/.well-known/autoconfig/mail/config-v1.1.xml?emailaddress=chef@example.org").text
    assert "<hostname>mail.example.org</hostname>" in x                       # IMAP/SMTP unchanged
    c.post("/api/auth/login", json={"username": "chef", "password": PW}, headers=H)
    d = c.get("/api/admin/mail/devices").json()["domains"][0]
    assert d["exchange_autodiscover"] == "https://exchange.example.org/autodiscover/autodiscover.xml"
    # while the name waits for DNS (not on the certificate yet), the phones get mail.<domain>
    c.A.ctx.db.kv_set("mail.dns_waiting", '["exchange.example.org"]')
    assert c.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=ActiveSync").json()["Url"] == \
        "https://mail.example.org/Microsoft-Server-ActiveSync"
    # a full name is taken as it is, and the setting goes to the backup with Master & Backup
    c.A.ctx.settings.update({"mail.exchange_host": "exchange.example.net"}, "t")
    assert mailcfg.exchange_host(c.A.ctx.settings.all(), "example.org") == "exchange.example.net"


def test_options_auth_and_policy(phone):
    c = phone
    assert c.options("/Microsoft-Server-ActiveSync").status_code == 401
    r = c.options("/Microsoft-Server-ActiveSync", headers={"Authorization": AUTH})
    assert r.status_code == 200 and "14.1" in r.headers["ms-asprotocolversions"] and "Sync" in r.headers["ms-asprotocolcommands"]
    bad = "Basic " + base64.b64encode(b"chef:falsch").decode()
    assert c.options("/Microsoft-Server-ActiveSync", headers={"Authorization": bad}).status_code == 401
    r, d = call(c, "FolderSync", Node("FolderHierarchy:FolderSync", [Node("FolderHierarchy:SyncKey", text="0")]))
    assert d.get("Status") == "142"                              # no policy yet → provision first
    r, d = call(c, "FolderSync", Node("FolderHierarchy:FolderSync", [Node("FolderHierarchy:SyncKey", text="0")]), version="12.1")
    assert r.status_code == 449
    provision(c)
    d = folder_sync(c)
    assert d.get("Status") == "1"
    dev = c.A.ctx.db.q("SELECT * FROM eas_devices")[0]
    assert dev["model"] == "iPhone15,3" and dev["device_type"] == "iPhone" and dev["policy_key"] == int(c.key)
    # admin: block → 403, remove → provision again
    lst = c.post("/api/auth/login", json={"username": "chef", "password": PW}, headers=H)
    assert lst.status_code == 200
    items = c.get("/api/admin/mail/devices").json()["items"]
    assert items[0]["device_id"] == "TESTDEV1" and items[0]["provisioned"]
    c.post(f"/api/admin/mail/devices/{items[0]['id']}", json={"action": "block"}, headers=H)
    assert call(c, "FolderSync", Node("FolderHierarchy:FolderSync", [Node("FolderHierarchy:SyncKey", text="0")]))[0].status_code == 403
    c.post(f"/api/admin/mail/devices/{items[0]['id']}", json={"action": "remove"}, headers=H)
    assert c.get("/api/admin/mail/devices").json()["items"] == []
    r, d = call(c, "FolderSync", Node("FolderHierarchy:FolderSync", [Node("FolderHierarchy:SyncKey", text="0")]))
    assert d.get("Status") == "144"                              # the old key is no longer valid


def test_mail_sync_flow(phone):
    c = phone
    fm = c.fm
    fm.put("INBOX", mail("Alt", text="alt"), {"\\Seen"}, ts=time.time() - 40 * 86400)
    u1 = fm.put("INBOX", mail("Hallo Welt", html=True, att=True))
    provision(c)
    fs = folder_sync(c)
    adds = {a.get("DisplayName"): (a.get("ServerId"), a.get("Type"), a.get("ParentId")) for a in fs.path("Changes").findall("Add")}
    assert adds["Posteingang"][1] == "2" and adds["Gesendet"][1] == "5" and adds["Papierkorb"][1] == "4" and adds["Entwürfe"][1] == "3"
    assert adds["Kalender"] == ("cal", "8", "0") and adds["Kontakte"] == ("con", "9", "0") and adds["Projekte"][1] == "12"
    inbox, trash = adds["Posteingang"][0], adds["Papierkorb"][0]
    assert folder_sync(c, fs.get("SyncKey")).path("Changes").get("Count") == "0"
    col = sync(c, inbox, "0")
    k1 = col.get("SyncKey")
    assert col.get("Status") == "1" and col.find("Commands") is None
    col = sync(c, inbox, k1, filter_type=5)                       # one month back – the old mail stays out
    items = col.path("Commands").findall("Add")
    assert len(items) == 1
    a = items[0].find("ApplicationData")
    assert a.get("Email:Subject") == "Hallo Welt" and a.get("Email:Read") == "0" and "max@example.net" in a.get("Email:From")
    body = a.find("AirSyncBase:Body")
    assert body.get("Type") == "2" and "<b>" in body.get("Data")
    att = a.path("AirSyncBase:Attachments", "AirSyncBase:Attachment")
    assert att.get("DisplayName") == "plan.pdf"
    sid = items[0].get("ServerId")
    assert sid == f"{inbox}:{u1}"
    k2 = col.get("SyncKey")
    # nothing new → the same key, no commands
    col = sync(c, inbox, k2, filter_type=5)
    assert col.get("SyncKey") == k2 and col.find("Commands") is None
    # a repeated request with the older key still works (lost answer)
    assert sync(c, inbox, k1, filter_type=5).path("Commands") is not None
    col = sync(c, inbox, k2, filter_type=5)
    # client marks read + flags
    cmds = Node("AirSync:Commands")
    ch = cmds.add("Change")
    ch.add("ServerId", sid)
    ad = ch.add("ApplicationData")
    ad.add("Email:Read", 1)
    ad.add("Email:Flag").add("Email:FlagStatus", 2)
    col = sync(c, inbox, k2, cmds, filter_type=5)
    k3 = col.get("SyncKey")
    assert fm.f["INBOX"]["msgs"][u1][1] >= {"\\Seen", "\\Flagged"} and col.find("Commands") is None
    # read on the server (webmail) → Change to the phone
    fm.flag("INBOX", str(u1), seen=False)
    col = sync(c, inbox, k3, filter_type=5)
    chg = col.path("Commands", "Change")
    assert chg.get("ServerId") == sid and chg.find("ApplicationData").get("Email:Read") == "0"
    k4 = col.get("SyncKey")
    # attachment over ItemOperations
    io = Node("ItemOperations:ItemOperations")
    f = io.add("Fetch")
    f.add("Store", "Mailbox")
    f.add("AirSyncBase:FileReference", att.get("FileReference"))
    r, d = call(c, "ItemOperations", io)
    assert base64.b64decode(d.path("Response", "Fetch", "Properties").get("Data")) == b"PDFDATA" * 10
    # Ping: a new mail arrives
    p = Node("Ping:Ping")
    p.add("HeartbeatInterval", 30)
    r, d = call(c, "Ping", p)
    assert d.get("Status") == "5" and d.get("HeartbeatInterval") == "60"
    u2 = fm.put("INBOX", mail("Neu"))
    p = Node("Ping:Ping")
    p.add("HeartbeatInterval", 600)
    fo = p.add("Folders").add("Folder")
    fo.add("Id", inbox)
    fo.add("Class", "Email")
    r, d = call(c, "Ping", p)
    assert d.get("Status") == "2" and d.path("Folders").get("Folder") == inbox
    col = sync(c, inbox, k4, filter_type=5)
    assert [x.find("ApplicationData").get("Email:Subject") for x in col.path("Commands").findall("Add")] == ["Neu"]
    k5 = col.get("SyncKey")
    # delete on the phone → into the trash
    cmds = Node("AirSync:Commands")
    cmds.add("Delete").add("ServerId", f"{inbox}:{u2}")
    col = sync(c, inbox, k5, cmds, filter_type=5)
    assert u2 not in fm.f["INBOX"]["msgs"] and len(fm.f["Trash"]["msgs"]) == 1
    # MoveItems
    mv = Node("Move:MoveItems")
    m = mv.add("Move")
    m.add("SrcMsgId", sid)
    m.add("SrcFldId", inbox)
    m.add("DstFldId", adds["Projekte"][0])
    r, d = call(c, "MoveItems", mv)
    assert d.path("Response").get("Status") == "3" and d.path("Response").get("DstMsgId").startswith(adds["Projekte"][0] + ":")
    assert len(fm.f["INBOX"]["msgs"]) == 1 and len(fm.f["Projekte"]["msgs"]) == 1          # only the old one stays
    # GetItemEstimate
    ge = Node("GetItemEstimate:GetItemEstimate")
    gc = ge.add("Collections").add("Collection")
    gc.add("AirSync:SyncKey", col.get("SyncKey"))
    gc.add("CollectionId", inbox)
    r, d = call(c, "GetItemEstimate", ge)
    assert d.path("Response").get("Status") == "1"
    # search on the server
    se = Node("Search:Search")
    st = se.add("Store")
    st.add("Name", "Mailbox")
    q = st.add("Query").add("And")
    q.add("AirSync:CollectionId", adds["Projekte"][0])
    q.add("FreeText", "Hallo")
    st.add("Options").add("Range", "0-9")
    r, d = call(c, "Search", se)
    res = d.path("Response", "Store")
    assert res.get("Total") == "1" and res.path("Result", "Properties").get("Email:Subject") == "Hallo Welt"
    # empty the trash
    io = Node("ItemOperations:ItemOperations")
    io.add("EmptyFolderContents").add("AirSync:CollectionId", trash)
    call(c, "ItemOperations", io)
    assert not fm.f["Trash"]["msgs"]


def test_folders_create_rename_delete(phone):
    c = phone
    provision(c)
    fs = folder_sync(c)
    key = fs.get("SyncKey")
    n = Node("FolderHierarchy:FolderCreate")
    n.add("SyncKey", key)
    n.add("ParentId", "0")
    n.add("DisplayName", "Funk & Technik")
    n.add("Type", 12)
    r, d = call(c, "FolderCreate", n)
    assert d.get("Status") == "1" and "Funk &- Technik" in c.fm.f
    sid, key = d.get("ServerId"), d.get("SyncKey")
    n = Node("FolderHierarchy:FolderUpdate")
    for k, v in (("SyncKey", key), ("ServerId", sid), ("ParentId", "0"), ("DisplayName", "Funk")):
        n.add(k, v)
    r, d = call(c, "FolderUpdate", n)
    assert d.get("Status") == "1" and "Funk" in c.fm.f
    key = d.get("SyncKey")
    n = Node("FolderHierarchy:FolderSync")
    n.add("SyncKey", key)
    d = call(c, "FolderSync", n)[1]
    assert d.path("Changes").get("Count") == "0" and d.get("SyncKey") == key      # the phone knows the change already
    names = {k: v["n"] for k, v in E.Engine(c.A.ctx.db, c.A._eas_account("chef"), {"id": 0}).folders().items()}
    assert names[sid] == "Funk"                                                     # renamed – same id
    n = Node("FolderHierarchy:FolderDelete")
    n.add("SyncKey", key)
    n.add("ServerId", sid)
    r, d = call(c, "FolderDelete", n)
    assert d.get("Status") == "1" and "Funk" not in c.fm.f
    n = Node("FolderHierarchy:FolderDelete")
    n.add("SyncKey", d.get("SyncKey"))
    n.add("ServerId", "cal")
    assert call(c, "FolderDelete", n)[1].get("Status") == "3"


def test_send_reply_forward(phone):
    c = phone
    u1 = c.fm.put("INBOX", mail("Frage", text="Wie geht's?", att=True))
    provision(c)
    inbox = next(a.get("ServerId") for a in folder_sync(c).path("Changes").findall("Add") if a.get("Type") == "2")
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Bcc"], m["Subject"] = "Fremd <evil@example.com>", "max@example.net", "geheim@example.net", "Test"
    m.set_content("Hallo vom Handy")
    sm = Node("ComposeMail:SendMail")
    sm.add("ClientId", "c1")
    sm.add("SaveInSentItems")
    sm.add("Mime", m.as_bytes())
    r, d = call(c, "SendMail", sm)
    assert r.status_code == 200 and not r.content
    sender, msg, rcpts = c.sent[-1]
    assert sender == "chef@example.org" and "chef@example.org" in msg["From"] and rcpts == ["max@example.net", "geheim@example.net"]
    assert msg["Bcc"] is None and len(c.fm.f["Sent"]["msgs"]) == 1
    # SmartReply: the server adds the quoted original
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = "chef@example.org", "max@example.net", "Re: Frage"
    m.set_content("Gut!")
    sr = Node("ComposeMail:SmartReply")
    sr.add("ClientId", "c2")
    src = sr.add("Source")
    src.add("FolderId", inbox)
    src.add("ItemId", f"{inbox}:{u1}")
    sr.add("Mime", m.as_bytes())
    call(c, "SmartReply", sr)
    text = c.sent[-1][1].get_body(("plain",)).get_content()
    assert "Gut!" in text and "> Wie geht's?" in text and "Ursprüngliche Nachricht" in text
    assert "\\Answered" in c.fm.f["INBOX"]["msgs"][u1][1]
    # SmartForward: the attachments of the original go along
    sf = Node("ComposeMail:SmartForward")
    sf.add("ClientId", "c3")
    src = sf.add("Source")
    src.add("FolderId", inbox)
    src.add("ItemId", f"{inbox}:{u1}")
    sf.add("Mime", m.as_bytes())
    call(c, "SmartForward", sf)
    assert any(p.get_filename() == "plan.pdf" for p in c.sent[-1][1].walk())
    # 12.1: raw MIME in the body
    r, _ = call(c, "SendMail", raw=m.as_bytes(), version="12.1",
                query="Cmd=SendMail&User=chef&DeviceId=TESTDEV1&DeviceType=iPhone&SaveInSent=T")
    assert r.status_code == 200 and len(c.sent) == 4
    # the limit of 200 recipients per hour
    c.A._WEBMAIL_SENT["chef@example.org"] = [time.time()] * 200
    r, d = call(c, "SendMail", sm)
    assert d.get("Status") == "115"


def test_calendar_and_contacts(phone):
    c = phone
    c.post("/api/auth/login", json={"username": "chef", "password": PW}, headers=H)
    ev = {"summary": "OV-Abend", "start": "2026-12-01T19:00:00+01:00", "end": "2026-12-01T21:00:00+01:00", "repeat": "weekly",
          "reminder": 30, "location": "Minden"}
    assert c.post("/api/mail/calendar", json={"event": ev}, headers=H).json()["ok"]
    c.post("/api/mail/contacts", json={"given": "Max", "family": "Muster", "emails": ["max@example.net"], "phones": ["+49 571 1"],
                                       "callsign": "DL1ABC"}, headers=H)
    provision(c)
    folder_sync(c)
    k = sync(c, "cal", "0").get("SyncKey")
    col = sync(c, "cal", k, body_type=1)
    a = col.path("Commands", "Add").find("ApplicationData")
    assert a.get("Calendar:Subject") == "OV-Abend" and a.get("Calendar:StartTime") == "20261201T180000Z"
    assert a.get("Calendar:Location") == "Minden" and a.get("Calendar:Reminder") == "30"
    rec = a.find("Calendar:Recurrence")
    assert rec.get("Type") == "1" and rec.get("DayOfWeek") == str(1 << 2)        # weekly on Tuesday
    k = col.get("SyncKey")
    # an all-day event from the phone (Berlin: midnight local = 23:00 UTC the day before)
    cmds = Node("AirSync:Commands")
    ad = cmds.add("Add")
    ad.add("ClientId", "n1")
    d = ad.add("ApplicationData")
    d.add("Calendar:TimeZone", T.blob("Europe/Berlin", 2026))
    d.add("Calendar:AllDayEvent", 1)
    d.add("Calendar:StartTime", "20261223T230000Z")
    d.add("Calendar:EndTime", "20261224T230000Z")
    d.add("Calendar:Subject", "Heiligabend")
    d.add("Calendar:Reminder", 60)
    d.add("AirSyncBase:Body").add("AirSyncBase:Data", "Familie")
    col = sync(c, "cal", k, cmds)
    resp = col.path("Responses", "Add")
    assert resp.get("Status") == "1" and resp.get("ClientId") == "n1"
    nsid, k = resp.get("ServerId"), col.get("SyncKey")
    items = c.get("/api/mail/calendar", params={"start": "2026-12-20T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}).json()["items"]
    xmas = next(i for i in items if i["summary"] == "Heiligabend")
    assert xmas["allday"] and xmas["start"] == "2026-12-24" and xmas["reminder"] == 60 and xmas["description"] == "Familie"
    # the phone changes it → the webmail sees the change, unknown properties stay
    cmds = Node("AirSync:Commands")
    ch = cmds.add("Change")
    ch.add("ServerId", nsid)
    d = ch.add("ApplicationData")
    d.add("Calendar:TimeZone", T.blob("Europe/Berlin", 2026))
    d.add("Calendar:AllDayEvent", 0)
    d.add("Calendar:StartTime", "20261224T150000Z")
    d.add("Calendar:EndTime", "20261224T170000Z")
    d.add("Calendar:Subject", "Bescherung")
    col = sync(c, "cal", k, cmds)
    k = col.get("SyncKey")
    items = c.get("/api/mail/calendar", params={"start": "2026-12-20T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}).json()["items"]
    b = next(i for i in items if i["uid"] == xmas["uid"])
    assert b["summary"] == "Bescherung" and not b["allday"] and b["reminder"] == 0
    assert col.find("Commands") is None                       # its own change does not come back
    # delete from the phone
    cmds = Node("AirSync:Commands")
    cmds.add("Delete").add("ServerId", nsid)
    sync(c, "cal", k, cmds)
    items = c.get("/api/mail/calendar", params={"start": "2026-12-20T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}).json()["items"]
    assert not any(i["uid"] == xmas["uid"] for i in items)
    # contacts both ways
    k = sync(c, "con", "0").get("SyncKey")
    col = sync(c, "con", k, body_type=1)
    a = col.path("Commands", "Add").find("ApplicationData")
    assert a.get("Contacts:FirstName") == "Max" and a.get("Contacts:LastName") == "Muster" and a.get("Contacts:Email1Address") == "max@example.net"
    msid, k = col.path("Commands", "Add").get("ServerId"), col.get("SyncKey")
    cmds = Node("AirSync:Commands")
    ch = cmds.add("Change")
    ch.add("ServerId", msid)
    d = ch.add("ApplicationData")
    d.add("Contacts:FirstName", "Maximilian")
    d.add("Contacts:LastName", "Muster")
    d.add("Contacts:Email1Address", "max@example.net")
    d.add("Contacts:MobilePhoneNumber", "+49 170 1234567")
    ad = cmds.add("Add")
    ad.add("ClientId", "k1")
    d = ad.add("ApplicationData")
    d.add("Contacts:FirstName", "Erika")
    d.add("Contacts:CompanyName", "OV Minden")
    d.add("Contacts:Email1Address", '"Erika" <erika@example.com>')
    sync(c, "con", k, cmds)
    cs = {x["name"]: x for x in c.get("/api/mail/contacts").json()["items"]}
    assert cs["Maximilian Muster"]["callsign"] == "DL1ABC" and "+49 170 1234567" in cs["Maximilian Muster"]["phones"]
    assert cs["Erika"]["emails"] == ["erika@example.com"] and cs["Erika"]["org"] == "OV Minden"
    # GAL search
    se = Node("Search:Search")
    st = se.add("Store")
    st.add("Name", "GAL")
    st.add("Query", "che")
    r, d = call(c, "Search", se)
    assert d.path("Response", "Store", "Result", "Properties").get("GAL:EmailAddress") == "chef@example.org"


def _series_change(sid, exceptions, with_exceptions=True):
    """A phone's Change of the weekly series "OV-Abend" (Tuesdays 19:00 Berlin) with a list of exceptions."""
    cmds = Node("AirSync:Commands")
    ch = cmds.add("Change")
    ch.add("ServerId", sid)
    d = ch.add("ApplicationData")
    d.add("Calendar:TimeZone", T.blob("Europe/Berlin", 2026))
    d.add("Calendar:AllDayEvent", 0)
    d.add("Calendar:StartTime", "20261201T180000Z")
    d.add("Calendar:EndTime", "20261201T200000Z")
    d.add("Calendar:Subject", "OV-Abend")
    d.add("Calendar:Location", "Minden")
    d.add("Calendar:Reminder", 30)
    rec = d.add("Calendar:Recurrence")
    rec.add("Calendar:Type", 1)
    rec.add("Calendar:Interval", 1)
    rec.add("Calendar:DayOfWeek", 1 << 2)
    if with_exceptions:
        ex = d.add("Calendar:Exceptions")
        for x in exceptions:
            e = ex.add("Calendar:Exception")
            for k, v in x.items():
                e.add(f"Calendar:{k}", v)
    return cmds


def test_changed_occurrence_from_phone(phone):
    """A phone moves one evening of a series and deletes another → the webmail shows exactly that, and it syncs back."""
    c = phone
    c.post("/api/auth/login", json={"username": "chef", "password": PW}, headers=H)
    ev = {"summary": "OV-Abend", "start": "2026-12-01T19:00:00+01:00", "end": "2026-12-01T21:00:00+01:00", "repeat": "weekly",
          "reminder": 30, "location": "Minden"}
    assert c.post("/api/mail/calendar", json={"event": ev}, headers=H).json()["ok"]
    provision(c)
    folder_sync(c)
    k = sync(c, "cal", "0").get("SyncKey")
    col = sync(c, "cal", k, body_type=1)
    sid, k = col.path("Commands", "Add").get("ServerId"), col.get("SyncKey")
    # 8 Dec: one hour later, elsewhere, other title · 15 Dec: cancelled
    moved = {"ExceptionStartTime": "20261208T180000Z", "StartTime": "20261208T190000Z", "EndTime": "20261208T210000Z",
             "Subject": "OV-Abend (verlegt)", "Location": "Porta Westfalica"}
    col = sync(c, "cal", k, _series_change(sid, [moved, {"ExceptionStartTime": "20261215T180000Z", "Deleted": 1}]))
    k = col.get("SyncKey")
    assert col.find("Commands") is None                       # its own change does not come back

    def december():
        r = c.get("/api/mail/calendar", params={"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"}).json()
        return [i for i in r["items"] if i["summary"].startswith("OV-Abend")]

    items = december()
    starts = {i["start"][:16]: i for i in items}
    assert sorted(starts) == ["2026-12-01T18:00", "2026-12-08T19:00", "2026-12-22T18:00", "2026-12-29T18:00"], sorted(starts)
    m = starts["2026-12-08T19:00"]
    assert m["summary"] == "OV-Abend (verlegt)" and m["location"] == "Porta Westfalica" and m["reminder"] == 30
    assert m["instance"].startswith("2026-12-08T18:00")
    assert starts["2026-12-22T18:00"]["summary"] == "OV-Abend" and starts["2026-12-22T18:00"]["location"] == "Minden"

    # a change of the series without <Exceptions> keeps the moved evening
    col = sync(c, "cal", k, _series_change(sid, [], with_exceptions=False))
    k = col.get("SyncKey")
    assert "2026-12-08T19:00" in {i["start"][:16] for i in december()}
    # the phone takes the change back (the list no longer has it) → the evening is normal again
    col = sync(c, "cal", k, _series_change(sid, [{"ExceptionStartTime": "20261215T180000Z", "Deleted": 1}]))
    starts = {i["start"][:16]: i for i in december()}
    assert "2026-12-08T18:00" in starts and "2026-12-08T19:00" not in starts and "2026-12-15T18:00" not in starts
    assert starts["2026-12-08T18:00"]["summary"] == "OV-Abend"
    # moved again and checked from a second phone: it gets the evening as an exception of the series
    sync(c, "cal", col.get("SyncKey"), _series_change(sid, [moved, {"ExceptionStartTime": "20261215T180000Z", "Deleted": 1}]))
    provision(c, dev="TESTDEV2")
    n = Node("FolderHierarchy:FolderSync")
    n.add("SyncKey", "0")
    call(c, "FolderSync", n, dev="TESTDEV2")
    s0 = Node("AirSync:Sync")
    cl = s0.add("Collections").add("Collection")
    cl.add("SyncKey", "0")
    cl.add("CollectionId", "cal")
    _, d = call(c, "Sync", s0, dev="TESTDEV2")
    s1 = Node("AirSync:Sync")
    cl = s1.add("Collections").add("Collection")
    cl.add("SyncKey", d.path("Collections", "Collection").get("SyncKey"))
    cl.add("CollectionId", "cal")
    cl.add("GetChanges", 1)
    _, d = call(c, "Sync", s1, dev="TESTDEV2")
    a = d.path("Collections", "Collection", "Commands", "Add").find("ApplicationData")
    exc = {e.get("Calendar:ExceptionStartTime"): e for e in a.find("Calendar:Exceptions").findall("Calendar:Exception")}
    assert exc["20261215T180000Z"].get("Calendar:Deleted") == "1"
    assert exc["20261208T180000Z"].get("Calendar:StartTime") == "20261208T190000Z"
    assert exc["20261208T180000Z"].get("Calendar:Subject") == "OV-Abend (verlegt)"
    # the second phone deletes the series (made in the webmail, its file name has an „@“) → gone with all its evenings
    s2 = Node("AirSync:Sync")
    cl = s2.add("Collections").add("Collection")
    cl.add("SyncKey", d.path("Collections", "Collection").get("SyncKey"))
    cl.add("CollectionId", "cal")
    cl.add("Commands").add("Delete").add("ServerId", sid)
    call(c, "Sync", s2, dev="TESTDEV2")
    assert december() == []


def test_cal_text_keeps_unknown_properties_of_an_override():
    """Attendees and X- properties of an occurrence changed elsewhere (e.g. Thunderbird) survive a change from the phone."""
    old = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//x//y//EN",
        "BEGIN:VEVENT", "UID:abc@x", "DTSTART:20261201T180000Z", "DTEND:20261201T200000Z", "RRULE:FREQ=WEEKLY;BYDAY=TU",
        "SUMMARY:OV-Abend", "SEQUENCE:2", "END:VEVENT",
        "BEGIN:VEVENT", "UID:abc@x", "RECURRENCE-ID;TZID=Europe/Berlin:20261208T190000", "DTSTART:20261208T190000Z",
        "DTEND:20261208T210000Z", "SUMMARY:alt", "ATTENDEE;CN=Max:mailto:max@example.net", "X-N8-TEST:bleibt",
        "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT5M", "END:VALARM", "END:VEVENT",
        "BEGIN:VEVENT", "UID:abc@x", "RECURRENCE-ID:20261222T180000Z", "DTSTART:20261222T170000Z",
        "DTEND:20261222T190000Z", "SUMMARY:fällt weg", "END:VEVENT",
        "END:VCALENDAR", ""])
    d = _series_change("1", [{"ExceptionStartTime": "20261208T180000Z", "StartTime": "20261208T193000Z",
                              "EndTime": "20261208T213000Z", "Subject": "neu"}]).path("Change", "ApplicationData")
    text, uid = E.cal_text(d, old, ("chef@example.org", "Chef"), "Europe/Berlin")
    assert uid == "abc@x"
    import vobject
    evs = [x for x in vobject.readOne(text).getChildren() if x.name == "VEVENT"]
    assert len(evs) == 2
    ov = next(x for x in evs if hasattr(x, "recurrence_id"))
    assert str(ov.summary.value) == "neu" and str(ov.location.value) == "Minden"
    assert ov.dtstart.value.strftime("%H%M") == "1930" and str(ov.attendee.value) == "mailto:max@example.net"
    assert ov.contents["x-n8-test"][0].value == "bleibt"
    assert [str(a.trigger.value) for a in ov.contents["valarm"]] == ["-1 day, 23:30:00"]     # the series' reminder
    assert int(ov.sequence.value) == 3


def test_meeting_request_and_response(phone):
    c = phone
    from n8m import dav as D
    inv = D.ical({"uid": "x1@outlook", "summary": "Treffen", "start": "2026-12-05T10:00:00+00:00", "end": "2026-12-05T11:00:00+00:00",
                  "attendees": [{"email": "chef@example.org", "name": "Chef"}]}, ("boss@example.com", "Boss"), "REQUEST")
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = "boss@example.com", "chef@example.org", "Einladung: Treffen"
    m.set_content("Bitte kommen")
    m.add_alternative(inv, subtype="calendar", params={"method": "REQUEST"})
    uid = c.fm.put("INBOX", m.as_bytes())
    provision(c)
    inbox = next(a.get("ServerId") for a in folder_sync(c).path("Changes").findall("Add") if a.get("Type") == "2")
    k = sync(c, inbox, "0").get("SyncKey")
    a = sync(c, inbox, k).path("Commands", "Add").find("ApplicationData")
    assert a.get("Email:MessageClass") == "IPM.Schedule.Meeting.Request"
    mr = a.find("Email:MeetingRequest")
    assert mr.get("Email:StartTime") == "2026-12-05T10:00:00.000Z" and mr.get("Email:GlobalObjId")
    n = Node("MeetingResponse:MeetingResponse")
    rq = n.add("Request")
    rq.add("UserResponse", 1)
    rq.add("CollectionId", inbox)
    rq.add("RequestId", f"{inbox}:{uid}")
    r, d = call(c, "MeetingResponse", n)
    res = d.find("Result")
    assert res.get("Status") == "1" and res.get("CalendarId")
    sender, msg, rcpts = c.sent[-1]
    assert rcpts == ["boss@example.com"] and "Zugesagt" in msg["Subject"]
    cal = [p for p in msg.walk() if p.get_content_type() == "text/calendar"][0].get_payload(decode=True).decode()
    assert "METHOD:REPLY" in cal and "PARTSTAT=ACCEPTED" in cal
    k = sync(c, "cal", "0").get("SyncKey")
    a = sync(c, "cal", k).path("Commands", "Add")
    assert a.get("ServerId") == res.get("CalendarId") and a.find("ApplicationData").get("Calendar:MeetingStatus") == "3"


def test_settings_and_devices_api(phone):
    c = phone
    provision(c)
    s = Node("Settings:Settings")
    s.add("UserInformation").add("Get")
    s.add("Oof").add("Get").add("BodyType", "Text")
    di = s.add("DeviceInformation").add("Set")
    di.add("FriendlyName", "Daniels iPhone")
    di.add("OS", "iOS 26.1")
    r, d = call(c, "Settings", s)
    assert d.path("UserInformation", "Get", "Accounts", "Account", "EmailAddresses").get("PrimarySmtpAddress") == "chef@example.org"
    c.post("/api/auth/login", json={"username": "chef", "password": PW}, headers=H)
    info = c.get("/api/mail/devices").json()
    assert info["activesync"] and info["url"] == "https://mail.example.org/Microsoft-Server-ActiveSync"
    assert info["items"][0]["friendly"] == "Daniels iPhone" and info["items"][0]["os"] == "iOS 26.1"
    prof = c.get("/api/mail/mobileconfig").text
    assert "com.apple.eas.account" in prof and "<string>mail.example.org</string>" in prof and "Password" not in prof.replace("EmailAuthPassword", "")
    assert "com.apple.mail.managed" in c.get("/api/mail/mobileconfig?type=imap").text
    assert c.delete(f"/api/mail/devices/{info['items'][0]['id']}", headers=H).json()["ok"]
    assert c.get("/api/mail/devices").json()["items"] == []
    c.A.ctx.settings.update({"mail.activesync": False}, "t")
    assert c.options("/Microsoft-Server-ActiveSync", headers={"Authorization": AUTH}).status_code == 404


def test_oof_get_and_set(phone):
    """2.55: 🏖️ automatic replies like Exchange – the phone shows and changes what the webmail stores (mail_oof → Sieve)."""
    c = phone
    provision(c)
    s = Node("Settings:Settings")
    s.add("Oof").add("Get").add("BodyType", "Text")
    r, d = call(c, "Settings", s)
    assert d.path("Oof", "Status").text == "1" and d.path("Oof", "Get").get("OofState") == "0"
    s = Node("Settings:Settings")
    st = s.add("Oof").add("Set")
    st.add("OofState", 2)
    st.add("StartTime", "2026-12-20T08:00:00.000Z")
    st.add("EndTime", "2027-01-06T08:00:00.000Z")
    m = st.add("OofMessage")
    m.add("AppliesToInternal")
    m.add("Enabled", 1)
    m.add("ReplyMessage", "<p>Bin im Urlaub.<br>Gruß</p>")
    m.add("BodyType", "HTML")
    for tag in ("AppliesToExternalKnown", "AppliesToExternalUnknown"):
        m = st.add("OofMessage")
        m.add(tag)
        m.add("Enabled", 1 if tag.endswith("Known") else 0)
        m.add("ReplyMessage", "Out of office")
        m.add("BodyType", "Text")
    r, d = call(c, "Settings", s)
    assert d.path("Oof", "Status").text == "1"
    uid = c.A.ctx.db.q("SELECT id FROM users WHERE username='chef'")[0]["id"]
    from n8m import mailrules
    o = mailrules.oof_get(c.A.ctx.db, uid)
    assert o["state"] == 2 and o["internal"] == "Bin im Urlaub.\nGruß" and o["external"] == "Out of office" and o["external_mode"] == 1
    assert time.strftime("%Y-%m-%d %H:%M", time.gmtime(o["start"])) == "2026-12-20 08:00"
    s = Node("Settings:Settings")
    s.add("Oof").add("Get").add("BodyType", "HTML")
    r, d = call(c, "Settings", s)
    g = d.path("Oof", "Get")
    assert g.get("OofState") == "2" and g.get("EndTime") == "2027-01-06T08:00:00.000Z"
    msgs = {next(x.name for x in mm.children if x.name.startswith("AppliesTo")): mm for mm in g.findall("OofMessage")}
    assert msgs["AppliesToInternal"].get("ReplyMessage") == "Bin im Urlaub.<br>Gruß" and msgs["AppliesToExternalKnown"].get("Enabled") == "1"
    assert msgs["AppliesToExternalUnknown"].get("Enabled") == "0"
    s = Node("Settings:Settings")                       # switched on without any text → refused
    st = s.add("Oof").add("Set")
    st.add("OofState", 1)
    m = st.add("OofMessage")
    m.add("AppliesToInternal")
    m.add("Enabled", 0)
    m = st.add("OofMessage")
    m.add("AppliesToExternalUnknown")
    m.add("Enabled", 0)
    r, d = call(c, "Settings", s)
    assert d.path("Oof", "Status").text == "2"
    s = Node("Settings:Settings")
    s.add("Oof").add("Set").add("OofState", 0)
    r, d = call(c, "Settings", s)
    assert d.path("Oof", "Status").text == "1" and mailrules.oof_get(c.A.ctx.db, uid)["state"] == 0
