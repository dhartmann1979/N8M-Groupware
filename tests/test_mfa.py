"""2.57: 🛡️ two-factor login (TOTP, recovery codes), passkeys / FIDO2 (WebAuthn), app passwords and OAuth for N8 Mail
(XOAUTH2 / OAUTHBEARER via Dovecot introspection, Bearer for ActiveSync, EWS, DAV and the webmail API)."""
import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from n8m import mailctl, mfa, qrsvg, webauthn as wa

H = {"X-N8": "1"}
HOST = "www.example.org"
ORIGIN = f"https://{HOST}"
RP = "example.org"


# ---------------------------------------------------------------- a software authenticator (ES256), for the tests only
def _sign(d: int, msg: bytes) -> bytes:
    e = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(wa.N - 1) + 1
        r = wa._ec_mul(k, wa.G)[0] % wa.N
        s = pow(k, -1, wa.N) * (e + r * d) % wa.N
        if r and s:
            break

    def der(i: int) -> bytes:
        b = i.to_bytes((i.bit_length() + 8) // 8, "big")
        return b"\x02" + bytes([len(b)]) + b
    body = der(r) + der(s)
    return b"\x30" + bytes([len(body)]) + body


class Key:
    def __init__(self, uv=True):
        self.d = secrets.randbelow(wa.N - 1) + 1
        self.x, self.y = wa._ec_mul(self.d, wa.G)
        self.cid = secrets.token_bytes(16)
        self.count = 0
        self.uv = uv
        self.handle = b""

    def cose(self) -> dict:
        return {1: 2, 3: -7, -1: 1, -2: self.x.to_bytes(32, "big"), -3: self.y.to_bytes(32, "big")}

    def _ad(self, rp: str, at: bool) -> bytes:
        self.count += 1
        flags = wa.FLAG_UP | (wa.FLAG_UV if self.uv else 0) | (wa.FLAG_AT if at else 0)
        ad = hashlib.sha256(rp.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big")
        if at:
            ad += b"\0" * 16 + len(self.cid).to_bytes(2, "big") + self.cid + wa.cbor_encode(self.cose())
        return ad

    def create(self, opts: dict, origin=ORIGIN) -> dict:
        pk = opts["publicKey"]
        self.handle = wa.unb64u(pk["user"]["id"])
        cd = json.dumps({"type": "webauthn.create", "challenge": pk["challenge"], "origin": origin}).encode()
        att = wa.cbor_encode({"fmt": "none", "attStmt": {}, "authData": self._ad(pk["rp"]["id"], True)})
        return {"id": wa.b64u(self.cid), "rawId": wa.b64u(self.cid), "type": "public-key",
                "response": {"clientDataJSON": wa.b64u(cd), "attestationObject": wa.b64u(att), "transports": ["usb"]}}

    def get(self, opts: dict, origin=ORIGIN) -> dict:
        pk = opts["publicKey"]
        cd = json.dumps({"type": "webauthn.get", "challenge": pk["challenge"], "origin": origin}).encode()
        ad = self._ad(pk["rpId"], False)
        sig = _sign(self.d, ad + hashlib.sha256(cd).digest())
        return {"id": wa.b64u(self.cid), "rawId": wa.b64u(self.cid), "type": "public-key",
                "response": {"clientDataJSON": wa.b64u(cd), "authenticatorData": wa.b64u(ad), "signature": wa.b64u(sig),
                             "userHandle": wa.b64u(self.handle)}}


# ---------------------------------------------------------------- building blocks
def test_totp_rfc6238_vector_and_window():
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert mfa.totp(secret, 59 // 30) == "287082"                   # RFC 6238 appendix B (T = 59), last 6 digits
    assert mfa.totp(secret, 1111111109 // 30) == "081804"
    now = 1111111109
    assert mfa.totp_match(secret, "081804", now) == 1111111109 // 30
    assert mfa.totp_match(secret, "081 804", now + 30) == 1111111109 // 30       # 30 s clock drift is fine
    assert mfa.totp_match(secret, "081804", now + 95) is None
    assert mfa.totp_match(secret, "081804", now, after=1111111109 // 30) is None  # used up


def test_qr_code_matrix():
    uri = mfa.otpauth_uri(mfa.new_secret(), "daniel@example.org")
    m = qrsvg.matrix(uri)
    n = len(m)
    assert n in (41, 45, 49) and all(len(r) == n for r in m)
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):                # three finder patterns
        assert all(m[r0][c0 + i] == 1 for i in range(7)) and m[r0 + 2][c0 + 2] == 1 and m[r0 + 1][c0 + 1] == 0
    assert qrsvg.svg("hi").startswith("<svg")
    qrcode = pytest.importorskip("qrcode")                         # the reference library: same modules for every mask
    data = uri.encode()
    ver = (n - 17) // 4
    for mk in range(8):
        q = qrcode.QRCode(version=ver, error_correction=qrcode.constants.ERROR_CORRECT_M, mask_pattern=mk, border=0)
        q.add_data(qrcode.util.QRData(data, mode=qrcode.util.MODE_8BIT_BYTE))
        q.make(fit=False)
        ref = [[1 if v else 0 for v in r] for r in q.get_matrix()]
        assert ref == qrsvg._place(qrsvg._base(ver), qrsvg._codewords(data, ver), mk, ver)


def test_signatures_and_cbor():
    k = Key()
    assert wa.es256_verify(k.x, k.y, b"msg", _sign(k.d, b"msg"))
    assert not wa.es256_verify(k.x, k.y, b"msg!", _sign(k.d, b"msg"))
    v = {1: 2, -1: b"\x01\x02", "a": [True, None, 300, -500]}
    assert wa.cbor_decode(wa.cbor_encode(v))[0] == v
    # Ed25519: RFC 8032 test 1
    pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    assert wa.ed25519_verify(pub, b"", sig) and not wa.ed25519_verify(pub, b"x", sig)


def test_mailctl_renders_app_passwords_and_oauth():
    h = "{SHA512-CRYPT}$6$abcdefgh$" + "a" * 86
    sp = {"domains": [{"name": "example.org", "host": "mail.example.org"}], "quota_mb": 100, "postmaster": "a@example.org",
          "app_passwords": [{"address": "a@example.org", "hashes": [h, h]}], "logins": [["a@example.net", "a@example.org"]],
          "oauth": {"introspect": "http://127.0.0.1:8024/introspect"}}
    files = mailctl.app_files(sp)
    assert len(files) == 2 and "a@example.net:" in files[1] and "user=a@example.org" in files[1]
    c24 = mailctl.dovecot_conf(sp, (2, 4), False)
    assert "auth_mechanisms = plain login xoauth2 oauthbearer" in c24 and "passdb n8app2 {\n" in c24
    assert "introspection_url = http://127.0.0.1:8024/introspect" in c24 and "{{" not in c24
    c23 = mailctl.dovecot_conf(sp, (2, 3), False)
    assert "driver = oauth2" in c23 and "n8mail-app-2" in c23
    assert "introspection_mode = post" in mailctl.oauth_ext(sp)
    assert "xoauth2" not in mailctl.dovecot_conf({**sp, "oauth": None, "app_passwords": []}, (2, 4), False)


# ---------------------------------------------------------------- the app
@pytest.fixture
def c(app_mod):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org", 
                           "web.hosts": f"{HOST}=n8m"}, "t")
    with TestClient(A.app, base_url=ORIGIN) as cl:
        cl.A = A
        yield cl


def login(c, pw="chef-passwort-1", name="chef"):
    return c.post("/api/auth/login", json={"username": name, "password": pw}, headers=H)


def enable_totp(c):
    s = c.post("/api/account/totp", json={"action": "begin"}, headers=H).json()
    assert s["qr"].startswith("<svg") and s["uri"].startswith("otpauth://totp/")
    secret = s["secret"].replace(" ", "")
    code = mfa.totp(secret, int(time.time() // 30))
    r = c.post("/api/account/totp", json={"action": "enable", "code": code}, headers=H)
    assert r.status_code == 200, r.text
    assert len(r.json()["recovery"]) == 10
    return secret, r.json()["recovery"]


def test_totp_login_flow(c):
    assert login(c).status_code == 200
    secret, rec = enable_totp(c)
    c.post("/api/auth/logout", json={}, headers=H)
    r = login(c)
    assert r.status_code == 200 and "mfa" in r.json() and "user" not in r.json()
    assert c.get("/api/account/security").status_code == 401                 # no session yet
    t = r.json()["mfa"]
    assert set(t["methods"]) == {"totp", "recovery"}
    assert c.post("/api/auth/mfa", json={"ticket": t["ticket"], "code": "000000"}, headers=H).status_code == 400
    # the code used at the setup is used up – the next step works
    code = mfa.totp(secret, int(time.time() // 30) + 1)
    ok = c.post("/api/auth/mfa", json={"ticket": t["ticket"], "code": code}, headers=H)
    assert ok.status_code == 200 and ok.json()["user"]["username"] == "chef"
    assert c.get("/api/account/security").json()["totp"] is True
    # a recovery code works once
    c.post("/api/auth/logout", json={}, headers=H)
    t = login(c).json()["mfa"]
    assert c.post("/api/auth/mfa", json={"ticket": t["ticket"], "code": rec[0].upper()}, headers=H).status_code == 200
    c.post("/api/auth/logout", json={}, headers=H)
    t = login(c).json()["mfa"]
    assert c.post("/api/auth/mfa", json={"ticket": t["ticket"], "code": rec[0]}, headers=H).status_code == 400
    # switching off needs the password
    c.post("/api/auth/mfa", json={"ticket": t["ticket"], "code": rec[1]}, headers=H)
    assert c.post("/api/account/totp", json={"action": "disable", "password": "falsch-falsch"}, headers=H).status_code == 403
    assert c.post("/api/account/totp", json={"action": "disable", "password": "chef-passwort-1"}, headers=H).status_code == 200
    c.post("/api/auth/logout", json={}, headers=H)
    assert "user" in login(c).json()


def test_passkey_register_and_login(c):
    login(c)
    k = Key(uv=True)
    o = c.post("/api/account/passkeys/options", json={}, headers=H).json()
    assert o["publicKey"]["rp"]["id"] == RP
    r = c.post("/api/account/passkeys", json={"cid": o["cid"], "credential": k.create(o), "name": "YubiKey 5"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["passkey"] is True and len(r.json()["recovery"]) == 10
    # same key twice is refused
    o2 = c.post("/api/account/passkeys/options", json={}, headers=H).json()
    assert len(o2["publicKey"]["excludeCredentials"]) == 1
    c.post("/api/auth/logout", json={}, headers=H)
    # 1) passkey instead of name + password
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    assert o["publicKey"]["userVerification"] == "required" and "allowCredentials" not in o["publicKey"]
    r = c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": k.get(o)}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "chef"
    c.post("/api/auth/logout", json={}, headers=H)
    # 2) second factor after the password
    t = login(c).json()["mfa"]
    assert "passkey" in t["methods"]
    o = c.post("/api/auth/passkey/options", json={"ticket": t["ticket"]}, headers=H).json()
    assert o["publicKey"]["allowCredentials"][0]["id"] == wa.b64u(k.cid)
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": k.get(o), "ticket": t["ticket"]}, headers=H).status_code == 200
    c.post("/api/auth/logout", json={}, headers=H)
    # wrong origin, replayed challenge, cloned key (counter goes back)
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": k.get(o, origin="https://evil.example.com")}, headers=H).status_code == 401
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    cred = k.get(o)
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": cred}, headers=H).status_code == 200
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": cred}, headers=H).status_code == 401
    k.count = 1
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": k.get(o)}, headers=H).status_code == 401


def test_security_key_without_uv_is_only_a_second_factor(c):
    login(c)
    k = Key(uv=False)
    o = c.post("/api/account/passkeys/options", json={}, headers=H).json()
    assert c.post("/api/account/passkeys", json={"cid": o["cid"], "credential": k.create(o)}, headers=H).json()["passkey"] is False
    c.post("/api/auth/logout", json={}, headers=H)
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    assert c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": k.get(o)}, headers=H).status_code == 401


def test_app_passwords_and_mail_password_lock(c):
    A = c.A
    login(c)
    ap = c.post("/api/account/app-passwords", json={"name": "Thunderbird"}, headers=H).json()
    assert re.fullmatch(r"[a-z]{4}-[a-z]{4}-[a-z]{4}-[a-z]{4}", ap["password"])
    basic = lambda u, p: "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()   # noqa: E731
    assert A._dav_login(basic("chef@example.org", ap["password"]), "1.1.1.1", "activesync") == "chef"
    assert A._dav_login(basic("chef", "chef-passwort-1"), "1.1.1.2") == "chef"
    spec = A.mailcfg.build_spec(A.ctx.db, A.ctx.settings.all(), None, A.DATA)
    assert spec["app_passwords"][0]["address"] == "chef@example.org" and spec["oauth"]["introspect"].endswith(":8024/introspect")
    mailctl.check_spec(json.loads(json.dumps(spec)), A.DATA)
    pw_hash = spec["mailboxes"][0]["hash"]
    # locking needs a second factor first
    assert c.post("/api/account/mail-password", json={"off": True}, headers=H).status_code == 400
    enable_totp(c)
    assert c.post("/api/account/mail-password", json={"off": True}, headers=H).status_code == 200
    assert A._dav_login(basic("chef", "chef-passwort-1"), "1.1.1.3") is None
    assert A._dav_login(basic("chef", ap["password"]), "1.1.1.3") == "chef"
    spec = A.mailcfg.build_spec(A.ctx.db, A.ctx.settings.all(), None, A.DATA)
    assert spec["mailboxes"][0]["hash"] != pw_hash                            # Dovecot gets a hash nobody knows
    assert c.get("/api/account/security").json()["app_passwords"][0]["last_proto"] == "activesync"
    # unlocking needs the password; deleting the app password ends it
    assert c.post("/api/account/mail-password", json={"off": False, "password": "chef-passwort-1"}, headers=H).status_code == 200
    assert c.delete(f"/api/account/app-passwords/{ap['id']}", headers=H).status_code == 200
    assert A._dav_login(basic("chef", ap["password"]), "1.1.1.4") is None


def oauth_connect(c, redirect="http://127.0.0.1:43123/cb"):
    meta = c.get("/.well-known/oauth-authorization-server/oauth/mail").json()
    assert meta["issuer"] == f"{ORIGIN}/oauth/mail"
    reg = c.post("/oauth/mail/register", json={"client_name": "Testmail", "redirect_uris": [redirect]})
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]
    v = secrets.token_urlsafe(48)
    ch = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    page = c.get("/oauth/mail/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": redirect.replace("43123", "50000"),
                                                   "state": "s1", "code_challenge": ch, "code_challenge_method": "S256", "scope": "mail offline_access"})
    assert page.status_code == 200, page.text
    return cid, v, page


def form(page, **kw):
    rid = re.search(r'name="rid" value="([^"]+)"', page.text).group(1)
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    return {"rid": rid, "csrf": csrf, "action": "allow", "days": "90", **kw}


def test_mail_oauth_flow_bearer_and_introspection(c):
    A = c.A
    secret = None
    login(c)
    secret, _ = enable_totp(c)
    c.post("/api/auth/logout", json={}, headers=H)
    cid, v, page = oauth_connect(c)
    assert "Zugriff auf N8 Mail" in page.text and "script-src 'self'" in page.headers["content-security-policy"]
    # password alone is not enough with 2FA on
    r = c.post("/oauth/mail/authorize", data=form(page, username="chef@example.org", password="chef-passwort-1"), follow_redirects=False)
    assert r.status_code == 401 and "Authenticator" in r.text
    code = mfa.totp(secret, int(time.time() // 30) + 1)
    r = c.post("/oauth/mail/authorize", data=form(r, username="chef@example.org", password="chef-passwort-1", code=code), follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    assert loc.startswith("http://127.0.0.1:50000/cb?")
    q = parse_qs(urlsplit(loc).query)
    assert q["state"] == ["s1"] and q["iss"] == [f"{ORIGIN}/oauth/mail"]
    t = c.post("/oauth/mail/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": cid,
                                          "redirect_uri": "http://127.0.0.1:50000/cb", "code_verifier": v})
    assert t.status_code == 200, t.text
    tok = t.json()
    assert tok["access_token"].startswith("n8mat_") and tok["scope"] == "mail"
    # ActiveSync / EWS / DAV with Bearer, and the token as password
    assert A._dav_login("Bearer " + tok["access_token"], "2.2.2.2", "ews") == "chef"
    assert A._dav_login("Basic " + base64.b64encode(f"chef:{tok['access_token']}".encode()).decode(), "2.2.2.2") == "chef"
    # webmail API with Bearer
    me = c.get("/api/account/security")
    assert me.status_code == 401
    # Dovecot introspection (only on 127.0.0.1) – XOAUTH2 / OAUTHBEARER for IMAP and SMTP
    with TestClient(A.mailauth_app) as ic:
        j = ic.post("/introspect", data={"token": tok["access_token"]}).json()
        assert j == {**j, "active": True, "username": "chef@example.org", "scope": "mail"}
        assert ic.post("/introspect", data={"token": "n8mat_nope"}).json() == {"active": False}
    # refresh rotation, reuse ends the connection
    r1 = c.post("/oauth/mail/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).json()
    assert A._dav_login("Bearer " + r1["access_token"], "2.2.2.3") == "chef"
    bad = c.post("/oauth/mail/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert bad.status_code == 400
    assert A._dav_login("Bearer " + r1["access_token"], "2.2.2.4") is None
    # 401 of ActiveSync offers Bearer next to Basic
    A.ctx.settings.update({"mail.activesync": True}, "t")
    r = c.post("/Microsoft-Server-ActiveSync?Cmd=Sync&User=x&DeviceId=abc&DeviceType=x")
    assert r.status_code == 401 and any(h.startswith("Bearer") for h in r.headers.get_list("www-authenticate"))


def test_oauth_grants_listed_and_revoked(c):
    login(c)
    cid, v, page = oauth_connect(c)
    r = c.post("/oauth/mail/authorize", data=form(page), follow_redirects=False)          # logged in: no password needed
    q = parse_qs(urlsplit(r.headers["location"]).query)
    tok = c.post("/oauth/mail/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": cid,
                                            "redirect_uri": "http://127.0.0.1:50000/cb", "code_verifier": v}).json()
    me = c.get("/api/mail/me", headers={"Authorization": "Bearer " + tok["access_token"]})
    assert me.status_code != 401
    g = c.get("/api/account/security").json()["grants"]
    assert len(g) == 1 and g[0]["client"] == "Testmail"
    assert c.delete(f"/api/account/oauth/{g[0]['id']}", headers=H).status_code == 200
    assert c.A._dav_login("Bearer " + tok["access_token"], "3.3.3.3") is None
    # foreign redirect schemes are refused
    assert c.post("/oauth/mail/register", json={"redirect_uris": ["javascript:alert(1)"]}).status_code == 400
    assert c.post("/oauth/mail/register", json={"redirect_uris": ["com.example.mailapp:/oauth"]}).status_code == 201


def test_admin_sees_and_resets_2fa(c):
    login(c)
    enable_totp(c)
    A = c.A
    uid = A.ctx.db.q("SELECT id FROM users WHERE username='chef'")[0]["id"]
    u = c.get("/api/admin/users").json()["users"][0]
    assert u["mfa"]["active"] and u["mfa"]["totp"]
    assert c.post(f"/api/admin/users/{uid}/mfa-reset", json={}, headers=H).status_code == 200
    assert not A.ctx.auth.mfa.active(uid)
