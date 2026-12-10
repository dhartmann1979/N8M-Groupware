"""✉️ N8 Mail: password hashes, specification, checks of the root helper, rendered configuration, DNS templates, BIMI, API."""
import json
import shutil
import socket
import struct
import subprocess
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from n8m import mailcfg, mailctl
from n8m.mailpw import mail_hash, sha512_crypt, verify

H = {"X-N8": "1"}


def test_sha512_crypt_matches_openssl():
    assert sha512_crypt("Hello world!", "saltstringsaltstring", 10000) == \
        "$6$rounds=10000$saltstringsaltst$OW1/O6BYHV6BcXZu8QVeXbDWra3Oeqh0sbHbbMCVNSnCM/UrjmM0Dp8vOuZeHBy/YTBmSK6H9qs/y3RnOaw5v."
    if shutil.which("openssl"):
        for pw in ("geheim", "äöü € long password " * 4):
            out = subprocess.run(["openssl", "passwd", "-6", "-salt", "abcdEFGH", pw], capture_output=True, text=True).stdout.strip()
            assert out == sha512_crypt(pw, "abcdEFGH")
    h = mail_hash("pw-12345678")
    assert h.startswith("{SHA512-CRYPT}$6$rounds=100000$") and verify("pw-12345678", h) and not verify("x", h)
    assert mailctl.HASH_RE.fullmatch(h)


def _db(tmp_path):
    from n8m.auth import Auth
    from n8m.db import DB
    db = DB(tmp_path / "t.db")
    a = Auth(db)
    a.set_superadmin("dennis", "geheim-passwort-1")
    chef = [u for u in a.users() if u["username"] == "dennis"][0]
    a.create(chef, "Max.Muster", "max-passwort-12", "user")
    a.create(chef, "abuse", "abuse-passwort-1", "user")
    a.create(chef, "neu", "neu-passwort-123", "user")
    db.x("UPDATE users SET mail_hash='' WHERE username='neu'")
    return db, a


S = {"mail.enabled": True, "mail.domains": "Example.org, example.net, bad_domain", "mail.relay_host": "smtp.provider.de", "mail.relay_port": 465,
     "mail.relay_tls": "tls", "mail.relay_user": "u@example.org", "mail.relay_password": "p:a$s", "mail.quota_mb": 2048, "mail.max_size_mb": 25,
     "mail.dkim_selector": "n8mail", "mail.spam_junk": 6, "mail.spam_reject": 15, "mail.mta_sts": "testing", "mail.bimi": True,
     "mail.dmarc_policy": "quarantine", "mail.relay_spf": "include:_spf.provider.de", "mail.outbound": "relay"}


def test_mailboxes_and_spec(tmp_path):
    db, a = _db(tmp_path)
    assert mailcfg.domains(S) == ["example.org", "example.net"]
    assert mailcfg.cert_names(S) == ["mail.example.org", "mta-sts.example.org", "autodiscover.example.org", "autoconfig.example.org",
                                     "mail.example.net", "mta-sts.example.net", "autodiscover.example.net", "autoconfig.example.net"]
    assert mailcfg.cert_names({**S, "mail.autodiscover": False}) == ["mail.example.org", "mta-sts.example.org", "mail.example.net", "mta-sts.example.net"]
    mb = mailcfg.mailboxes(db, S)
    assert [b["address"] for b in mb["boxes"]] == ["dennis@example.org", "max.muster@example.org", "neu@example.org"]
    assert [x["username"] for x in mb["skipped"]] == ["abuse"]               # role address is reserved
    assert [b["username"] for b in mb["waiting"]] == ["neu"]                  # gets the mailbox at the next login
    le = tmp_path / "letsencrypt" / "config" / "live" / "x"
    le.mkdir(parents=True)
    (le / "fullchain.pem").write_text("c")
    (le / "privkey.pem").write_text("k")
    spec = mailcfg.build_spec(db, S, (str(le / "fullchain.pem"), str(le / "privkey.pem")), tmp_path)
    assert [b["address"] for b in spec["mailboxes"]] == ["dennis@example.org", "max.muster@example.org"]
    assert ["max.muster@example.net", "max.muster@example.org"] in spec["aliases"]
    assert ["postmaster@example.net", "dennis@example.org"] in spec["aliases"]
    sp = mailctl.check_spec(json.loads(json.dumps(spec)), tmp_path)
    main = "\n".join(mailctl.postfix_main(sp))
    assert "relayhost=[smtp.provider.de]:465" in main and "smtp_tls_wrappermode=yes" in main and "smtp_tls_security_level=secure" in main
    assert "smtpd_tls_auth_only=yes" in main and "smtpd_tls_security_level=may" in main
    maps = mailctl.postfix_maps(sp)
    assert maps["relay_passwd"] == ("[smtp.provider.de]:465 u@example.org:p:a$s\n", 0o600)
    assert "max.muster@example.org example.org/max.muster/" in maps["mailboxes"][0]
    for ver in ((2, 3), (2, 4)):
        conf = mailctl.dovecot_conf(sp, ver, v6=False)
        assert "ssl = required" in conf and "port = 0" in conf and "port = 993" in conf and "listen = *\n" in conf
    assert "auth_allow_cleartext = no" in mailctl.dovecot_conf(sp, (2, 4)) and "disable_plaintext_auth = yes" in mailctl.dovecot_conf(sp, (2, 3))
    assert "reject = 15;" in mailctl.rspamd_files(sp)["actions.conf"]


@pytest.mark.parametrize("bad", [
    lambda s: s["relay"].update(password="a b\nrelayhost=evil"),
    lambda s: s["mailboxes"][0].update(hash="{PLAIN}x"),
    lambda s: s["mailboxes"][0].update(address="dennis@evil.org"),
    lambda s: s["aliases"].append(["x@example.org", "nobody@example.org"]),
    lambda s: s.update(selector="n8;rm -rf"),
    lambda s: s["domains"].append({"name": "evil.org\nmydestination", "host": "mail.evil.org"}),
    lambda s: s.update(cert={"fullchain": "/etc/shadow", "privkey": "/etc/shadow"}),
    lambda s: s["webmail"].update(master="root"),
])
def test_mailctl_refuses_bad_spec(tmp_path, bad):
    db, _ = _db(tmp_path)
    spec = json.loads(json.dumps(mailcfg.build_spec(db, S, None, tmp_path)))
    bad(spec)
    with pytest.raises(mailctl.Fail):
        mailctl.check_spec(spec, tmp_path)


def test_dns_templates_and_zone():
    t = mailcfg.dns_templates(S, {"dkim": {"example.org": "MIIBIjANBg"}}, "https://frn.example.org", {"v4": ["192.0.2.5"], "v6": ["2001:db8::5"]})
    r = {(x["type"], x["name"]): x["value"] for x in t[0]["records"]}
    assert r[("MX", "example.org")] == "mail.example.org."
    assert r[("TXT", "example.org")] == "v=spf1 mx include:_spf.provider.de -all"
    assert r[("TXT", "n8mail._domainkey.example.org")] == "v=DKIM1; k=rsa; p=MIIBIjANBg"
    assert r[("TXT", "_dmarc.example.org")].startswith("v=DMARC1; p=quarantine;")
    assert r[("TXT", "default._bimi.example.org")].startswith("v=BIMI1; l=https://frn.example.org/.well-known/bimi/example.org.svg")
    assert r[("AAAA", "mail.example.org")] == "2001:db8::5" and ("TXT", "_mta-sts.example.org") in r
    z = mailcfg.zone_text(t[0])
    assert 'example.org.\t3600\tIN\tMX\t10 mail.example.org.' in z and "; PTR 192.0.2.5" in z


def test_bimi_svg():
    good = mailcfg.bimi_default("Auf der NachtSchicht", "#ff2dd1")
    assert mailcfg.bimi_check(good) == []
    assert mailcfg.bimi_check(good.replace("<title>", "<script>alert(1)</script><title>"))
    assert mailcfg.bimi_check('<svg xmlns="http://www.w3.org/2000/svg"><image href="http://x"/></svg>')


def test_dns_client_parses_answers(monkeypatch):
    """A tiny DNS server on localhost answers TXT and MX – the parser must read both (with name compression)."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))

    def answer():
        for _ in range(2):
            q, addr = srv.recvfrom(512)
            qid, qt = q[:2], struct.unpack(">H", q[-4:-2])[0]
            hdr = qid + struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0)
            rr = b"\xc0\x0c" + struct.pack(">HHI", qt, 1, 60)
            data = (b"\x09v=spf1 mx" + b"\x05 -all") if qt == 16 else struct.pack(">H", 10) + b"\x04mail\xc0\x0c"
            srv.sendto(hdr + q[12:] + rr + struct.pack(">H", len(data)) + data, addr)
    th = threading.Thread(target=answer, daemon=True)
    th.start()
    monkeypatch.setattr(mailcfg, "_nameservers", lambda: ["127.0.0.1"])
    monkeypatch.setattr(mailcfg, "DNS_PORT", srv.getsockname()[1])
    assert mailcfg.dns_query("example.org", "TXT") == ["v=spf1 mx -all"]
    assert mailcfg.dns_query("example.org", "MX") == ["10 mail.example.org."]
    srv.close()


@pytest.fixture
def client(app_mod):
    app_mod.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(app_mod.app) as c:
        c.A = app_mod
        yield c


def test_mail_api(client):
    assert client.get("/api/admin/mail").status_code in (401, 403)
    r = client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    assert r.status_code == 200
    assert client.get("/api/info").json()["mail"] is None
    assert client.get("/api/mail/me").status_code == 404
    assert client.post("/api/admin/mail/settings", json={"changes": {"https.domain": "x.org"}}, headers=H).status_code == 400
    r = client.post("/api/admin/mail/settings", json={"changes": {"mail.enabled": True, "mail.domains": "example.org", "mail.bimi": True,
                                                                  "mail.mta_sts": "testing"}}, headers=H)
    assert r.json()["ok"]
    assert client.get("/api/info").json()["mail"] == {"webmail": True, "address": "chef@example.org"}
    v = client.get("/api/admin/mail").json()
    assert v["domains"] == ["example.org"] and v["boxes"][0]["address"] == "chef@example.org" and "hash" not in v["boxes"][0]
    assert client.get("/api/admin/mail/dns").json()["templates"][0]["domain"] == "example.org"
    svg = client.get("/.well-known/bimi/example.org.svg")
    assert svg.status_code == 200 and "tiny-ps" in svg.text and svg.headers["content-type"].startswith("image/svg+xml")
    assert client.get("/.well-known/bimi/other.org.svg").status_code == 404
    assert "mode: testing" in client.get("/.well-known/mta-sts.txt", headers={"host": "mta-sts.example.org"}).text
    assert client.get("/.well-known/mta-sts.txt", headers={"host": "example.org"}).status_code == 404
    bad = client.post("/api/admin/mail/bimi", json={"svg": "<svg><script>x</script></svg>"}, headers=H)
    assert bad.status_code == 400
    assert client.post("/api/admin/mail/bimi", json={"generate": True, "text": "N8"}, headers=H).json()["ok"]
    # every login gives users from before 2.25 their mailbox hash
    client.A.ctx.db.x("UPDATE users SET mail_hash=''")
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    h = client.A.ctx.db.q("SELECT mail_hash FROM users WHERE username='chef'")[0]["mail_hash"]
    assert verify("chef-passwort-1", h)


def test_base_and_auto_domains():
    assert mailcfg.base_domain("news.example.org") == "example.org"
    assert mailcfg.base_domain("frn.auf-der-nachtschicht.de") == "auf-der-nachtschicht.de"
    assert mailcfg.base_domain("www.shop.example.co.uk") == "example.co.uk"
    assert mailcfg.auto_domains(["frn.a.de", "news.b.org", "x.a.de"], ["a.de"], []) == ["a.de", "b.org"]
    assert mailcfg.auto_domains(["news.b.org"], ["a.de"], ["b.org"]) == ["a.de"]


def test_mail_domains_and_certificate_automatic(client, monkeypatch):
    A = client.A
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    A.ctx.settings.update({"https.domain": "frn.example.org", "mail.enabled": True, "mail.autodiscover": False}, "test")
    assert client.post("/api/admin/domains", json={"domain": "news.other.net", "target": "n8m"}, headers=H).json()["ok"]
    # DNS: only mail.example.org points to this server so far
    monkeypatch.setattr(A, "_my_ips", lambda: {"192.0.2.5"})
    monkeypatch.setattr(mailcfg, "resolve", lambda n: {"192.0.2.5"} if n == "mail.example.org" else set())

    class FakeCM:
        domain, extra, obtained = "frn.example.org", [], []
        cert_file = key_file = "x"
        def names(self): return [self.domain, *self.extra]
        def needs_expand(self): return False
        def have_cert(self): return False
        async def obtain(self):
            self.obtained.append(list(self.extra))
            return True
    cm = FakeCM()
    monkeypatch.setattr(A, "_tls_manager", cm)
    r = client.post("/api/admin/mail/auto", json={}, headers=H).json()
    assert r["added"] == ["example.org", "other.net"] and r["certificate"]
    assert A.ctx.settings.get("mail.domains") == "example.org, other.net"
    assert cm.extra == ["news.other.net", "mail.example.org"]                     # mail.other.net waits for its DNS
    assert set(json.loads(A.ctx.db.kv_get("mail.dns_waiting"))) == {"mail.other.net", "mta-sts.example.org", "mta-sts.other.net"}
    d = client.get("/api/admin/domains").json()
    assert any(s["domain"] == "mail.other.net" and "wartet auf DNS" in s["info"] for s in d["sites"])
    # the DNS of mail.other.net arrives → next run extends the certificate, nothing else changes
    monkeypatch.setattr(mailcfg, "resolve", lambda n: {"192.0.2.5"})
    r = client.post("/api/admin/mail/auto", json={}, headers=H).json()
    assert r["added"] == [] and r["certificate"] and "mail.other.net" in cm.extra
    assert client.post("/api/admin/mail/auto", json={}, headers=H).json()["certificate"] is False   # nothing to do
    # removed by hand → stays removed
    client.post("/api/admin/mail/settings", json={"changes": {"mail.domains": "example.org"}}, headers=H)
    client.post("/api/admin/mail/auto", json={}, headers=H)
    assert A.ctx.settings.get("mail.domains") == "example.org"
    assert "mail.other.net" not in cm.extra


def test_direct_sending(tmp_path, monkeypatch):
    """2.35: send directly to the receiver's MX (Gmail …) instead of the upstream – the upstream data stay for later."""
    db, _ = _db(tmp_path)
    D = {**S, "mail.outbound": "direct", "mail.direct_ip": "ipv4"}
    assert mailcfg.outbound(D) == "direct" and mailcfg.outbound(S) == "relay"
    assert mailcfg.outbound({**S, "mail.relay_host": ""}) == "direct"           # relay chosen, but no upstream
    spec = json.loads(json.dumps(mailcfg.build_spec(db, D, None, tmp_path)))
    assert spec["relay"] is None and spec["outbound"] == "direct"
    sp = mailctl.check_spec(spec, tmp_path)
    main = "\n".join(mailctl.postfix_main(sp))
    assert "relayhost=\n" in main + "\n" and "smtp_tls_security_level=may" in main and "smtp_helo_name=$myhostname" in main
    assert "smtp_address_preference=ipv4" in main and "smtp_sasl_auth_enable=no" in main
    assert mailctl.smtp_client_protocols(sp) == "ipv4" and mailctl.postfix_maps(sp)["relay_passwd"][0] == ""
    sp_any = mailctl.check_spec({**spec, "direct_ip": "any"}, tmp_path)
    assert mailctl.smtp_client_protocols(sp_any) == "" and "smtp_address_preference=any" in "\n".join(mailctl.postfix_main(sp_any))
    assert mailctl.smtp_client_protocols(mailctl.check_spec(json.loads(json.dumps(mailcfg.build_spec(db, S, None, tmp_path))), tmp_path)) == ""
    with pytest.raises(mailctl.Fail):
        mailctl.check_spec({**spec, "outbound": "relay"}, tmp_path)              # relay without upstream
    with pytest.raises(mailctl.Fail):
        mailctl.check_spec({**spec, "direct_ip": "ipv9"}, tmp_path)
    # SPF: the sending addresses of this server instead of the upstream
    ips = {"v4": ["192.0.2.5"], "v6": ["2001:db8::5"]}
    r = {(x["type"], x["name"]): x["value"] for x in mailcfg.dns_templates(D, {}, "https://x", ips)[0]["records"]}
    assert r[("TXT", "example.org")] == "v=spf1 mx ip4:192.0.2.5 -all"
    t = mailcfg.dns_templates({**D, "mail.direct_ip": "any"}, {}, "https://x", ips)[0]["records"]
    assert any(x["value"] == "v=spf1 mx ip4:192.0.2.5 ip6:2001:db8::5 -all" for x in t)
    assert [x["name"] for x in t if x["type"] == "PTR"] == ["192.0.2.5", "2001:db8::5"]


def test_direct_check(monkeypatch):
    zone = {("gmail.com", "MX"): ["5 gmail-smtp-in.l.google.com."], ("192.0.2.5", "PTR"): ["mail.example.org."],
            ("mail.example.org", "A"): ["192.0.2.5"], ("example.org", "TXT"): ["v=spf1 mx ip4:192.0.2.5 -all"],
            ("example.org", "MX"): ["10 mail.example.org."], ("n8mail._domainkey.example.org", "TXT"): ["v=DKIM1; k=rsa; p=ABC"],
            ("_dmarc.example.org", "TXT"): ["v=DMARC1; p=quarantine"], ("5.2.0.192.zen.spamhaus.org", "A"): ["127.255.255.254"]}
    monkeypatch.setattr(mailcfg, "dns_query", lambda n, t, timeout=3.0: zone.get((n, t), []))
    monkeypatch.setattr(mailcfg, "_smtp_banner", lambda h, fam, timeout=8.0: "220 mx.google.com ESMTP")
    monkeypatch.setattr(mailcfg, "_smtp_probe", lambda h, fam, helo, timeout=10.0: {"ip": "142.251.127.27", "banner": "220 mx.google.com ESMTP",
                                                                                    "ehlo_ok": True, "ehlo": "250 SMTPUTF8", "starttls": True, "ms": 40})
    D = {**S, "mail.domains": "example.org", "mail.outbound": "direct", "mail.direct_ip": "ipv4"}
    r = mailcfg.direct_check(D, {"dkim": {"example.org": "ABC"}}, {"v4": ["192.0.2.5"], "v6": ["2001:db8::5"]}, ["gmail.com"])
    st = {c["key"]: c["status"] for c in r["checks"]}
    assert r["ok"] and r["send"] == ["192.0.2.5"] and st["port25_IPv4"] == "ok" and st["ptr_192.0.2.5"] == "ok"
    assert st["spf_example.org"] == st["dkim_example.org"] == st["dmarc_example.org"] == st["helo"] == "ok" and st["dnsbl"] == "skip"
    # port 25 blocked, no PTR, SPF without this address
    def blocked(h, fam, timeout=8.0):
        raise OSError("timed out")
    monkeypatch.setattr(mailcfg, "_smtp_banner", blocked)
    monkeypatch.setattr(mailcfg, "_tcp_open", lambda h, p, timeout=6.0: p in (587, 2525))   # 2.35.1: ways out for an upstream
    zone[("example.org", "TXT")] = ["v=spf1 include:_spf.provider.de -all"]
    del zone[("192.0.2.5", "PTR")]
    r = mailcfg.direct_check(D, {"dkim": {"example.org": "XYZ"}}, {"v4": ["192.0.2.5"], "v6": []}, ["gmail.com"])
    st = {c["key"]: c["status"] for c in r["checks"]}
    assert not r["ok"] and st["port25_IPv4"] == st["ptr_192.0.2.5"] == st["spf_example.org"] == st["dkim_example.org"] == "bad"
    up = [c for c in r["checks"] if c["key"] == "upstream_ports"][0]
    assert up["status"] == "warn" and up["detail"] == "offen: 587, 2525" and "587/2525" in up["fix"]


def test_ports_page_mail(client):
    """2.35.1: outgoing mail ports – direct = 25, upstream = its port (587/465/2525), plus DNS and HTTPS."""
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers={"X-N8": "1"})
    client.A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org", "mail.outbound": "direct"}, "t")
    g = [x for x in client.get("/api/admin/ports").json()["groups"] if x["title"].startswith("✉️")][0]
    out = {r["key"]: r["value"] for r in g["rows"] if r["dir"] == "out"}
    assert out == {"mail.direct": 25, "mail.dns": 53, "mail.https": 443}
    client.A.ctx.settings.update({"mail.outbound": "relay", "mail.relay_host": "mail.smtp2go.com", "mail.relay_port": 2525}, "t")
    g = [x for x in client.get("/api/admin/ports").json()["groups"] if x["title"].startswith("✉️")][0]
    assert {r["key"]: r["value"] for r in g["rows"] if r["dir"] == "out"}["mail.up"] == 2525


def test_mx_test(monkeypatch):
    """2.36.1: MX test on several providers – greeting, EHLO, STARTTLS; refusals are explained."""
    zone = {("gmail.com", "MX"): ["5 gmail-smtp-in.l.google.com.", "10 alt1.gmail-smtp-in.l.google.com."],
            ("t-online.de", "MX"): ["10 mx00.t-online.de."], ("gmx.net", "MX"): ["10 mx00.emig.gmx.net."]}
    monkeypatch.setattr(mailcfg, "dns_query", lambda n, t, timeout=3.0: zone.get((n, t), []))
    seen = []

    def probe(h, fam, helo, timeout=10.0):
        seen.append((h, helo))
        if h == "mx00.t-online.de":
            return {"ip": "194.25.134.8", "banner": "554 IP=192.0.2.5 - A problem occurred.", "ehlo_ok": False, "ehlo": "", "starttls": False, "ms": 30}
        if h == "mx00.emig.gmx.net":
            raise OSError("timed out")
        return {"ip": "142.251.127.27", "banner": "220 mx.google.com ESMTP", "ehlo_ok": True, "ehlo": "250 SMTPUTF8", "starttls": True, "ms": 40}
    monkeypatch.setattr(mailcfg, "_smtp_probe", probe)
    r = {x["domain"]: x for x in mailcfg.mx_test(["gmail.com", "t-online.de", "gmx.net", "nomx.example"], "mail.example.org")}
    assert ("gmail-smtp-in.l.google.com", "mail.example.org") in seen                # lowest preference, own HELO
    assert r["gmail.com"]["status"] == "ok" and "STARTTLS ✓" in r["gmail.com"]["detail"]
    assert r["t-online.de"]["status"] == "bad" and "554" in r["t-online.de"]["detail"] and "PTR" in r["t-online.de"]["fix"]
    assert r["gmx.net"]["status"] == "bad" and "keine Verbindung" in r["gmx.net"]["detail"]
    assert r["nomx.example"]["detail"] == "kein MX-Eintrag gefunden"
    assert mailcfg.mx_test_domains("arcor.de, evil;rm -rf, gmail.com")[-1] == "arcor.de" and "gmail.com" in mailcfg.MX_TEST_DOMAINS
