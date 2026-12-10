"""2.58: hardening of the login – wrong codes per account, confirm with the password, own logins, 2FA as a rule,
security mails, atomic OAuth codes, robust WebAuthn parsing, admin reset ends everything."""
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from n8m import mfa, webauthn as wa
from .test_mfa import H, Key, c, enable_totp, form, login, oauth_connect  # noqa: F401  (fixture c)


def _uid(c, name="chef"):
    return c.A.ctx.db.q("SELECT id FROM users WHERE username = ?", (name,))[0]["id"]


def test_wrong_codes_lock_the_account_not_only_the_address(c):
    A = c.A
    login(c)
    secret, _ = enable_totp(c)
    sent = []
    A.ctx.auth.notify = lambda uid, ev, d="": sent.append((uid, ev))
    c.post("/api/auth/logout", json={}, headers=H)
    uid = _uid(c)
    for i in range(10):                                         # new ticket every 5 tries, new "address" each time
        A.LOGIN_GUARD.fails.clear()
        A.ctx.auth._fails.clear()
        t = login(c).json()["mfa"]["ticket"]
        assert c.post("/api/auth/mfa", json={"ticket": t, "code": "000000"}, headers=H).status_code == 400
    assert A.ctx.auth.mfa.code_locked(uid)
    assert sent == [(uid, "code_lock")]                         # exactly one security mail
    A.LOGIN_GUARD.fails.clear()
    A.ctx.auth._fails.clear()
    t = login(c).json()["mfa"]["ticket"]
    good = mfa.totp(secret, int(time.time() // 30) + 1)
    r = c.post("/api/auth/mfa", json={"ticket": t, "code": good}, headers=H)
    assert r.status_code == 400 and "paused" in r.json()["error"]
    A.ctx.auth.mfa._code_fails.clear()
    assert c.post("/api/auth/mfa", json={"ticket": t, "code": good}, headers=H).status_code == 200


def test_new_ways_in_need_the_password_and_first_factor_ends_other_logins(c):
    A = c.A
    login(c)
    other = c.__class__(A.app, base_url=str(c.base_url))
    assert login(other).status_code == 200
    assert other.get("/api/account/sessions").json()["sessions"]
    A._REAUTH.clear()                                           # the login is "old" now
    r = c.post("/api/account/app-passwords", json={"name": "Handy"}, headers=H)
    assert r.status_code == 428
    assert c.post("/api/account/totp", json={"action": "begin"}, headers=H).status_code == 428
    assert c.post("/api/account/passkeys/options", json={}, headers=H).status_code == 428
    assert c.post("/api/account/confirm", json={"password": "falsch-falsch"}, headers=H).status_code == 403
    assert c.post("/api/account/confirm", json={"password": "chef-passwort-1"}, headers=H).status_code == 200
    assert c.post("/api/account/app-passwords", json={"name": "Handy"}, headers=H).status_code == 200
    ss = c.get("/api/account/sessions").json()["sessions"]
    assert len(ss) == 2 and sum(s["current"] for s in ss) == 1
    secret, _ = enable_totp(c)                                  # the first factor: other logins end
    assert other.get("/api/account/security").status_code == 401
    assert len(c.get("/api/account/sessions").json()["sessions"]) == 1
    # end one / all other logins
    A.ctx.auth.mfa._code_fails.clear()
    t = login(other).json()["mfa"]["ticket"]
    assert other.post("/api/auth/mfa", json={"ticket": t, "code": mfa.totp(secret, int(time.time() // 30) + 1)}, headers=H).status_code == 200
    assert c.delete("/api/account/sessions/others", headers=H).json()["ended"] == 1
    assert other.get("/api/account/security").status_code == 401
    assert c.delete("/api/account/sessions/zz", headers=H).status_code == 404


def test_two_factor_required_for_admins(c):
    A = c.A
    login(c)
    A.ctx.settings.update({"auth.mfa_required": "admins"}, "t")
    assert c.get("/api/info").json()["user"]["mfa_setup"] is True
    r = c.get("/api/admin/settings")
    assert r.status_code == 403 and "Two-factor" in r.json()["error"]
    assert c.get("/api/account/security").status_code == 200     # the setup itself stays open
    enable_totp(c)
    assert c.get("/api/admin/settings").status_code == 200
    assert "mfa_setup" not in c.get("/api/info").json()["user"]


def test_two_factor_required_for_everybody_closes_webmail(c):
    A = c.A
    A.ctx.auth.create({"role": "superadmin", "username": "chef", "id": _uid(c)}, "anna", "anna-passwort-1")
    A.ctx.settings.update({"auth.mfa_required": "all"}, "t")
    r = login(c, "anna-passwort-1", "anna")
    assert r.json()["user"]["mfa_setup"] is True
    assert c.get("/api/mail/folders").status_code == 403


def test_security_mail_texts(c, monkeypatch):
    A = c.A
    from n8m import webmail
    got = []
    monkeypatch.setattr(webmail, "send", lambda sender, m, rcpts: got.append((sender, m, rcpts)))
    monkeypatch.setattr(A.mailcfg, "read_state", lambda d: {"configured": True})

    class T:                                                    # run the background thread right away
        def __init__(self, target, **kw):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(A.threading, "Thread", T)
    A._sec_notify(_uid(c), "app_password", "Handy", "1.2.3.4")
    sender, m, rcpts = got[0]
    assert rcpts == ["chef@example.org"] and sender == "no-reply@example.org"
    assert "App-Passwort" in m.get_content() and "1.2.3.4" in m.get_content() and m["Auto-Submitted"] == "auto-generated"
    A.ctx.settings.update({"auth.notify": False}, "t")
    A._sec_notify(_uid(c), "app_password", "Handy")
    assert len(got) == 1


def test_oauth_code_and_refresh_used_once_atomically(c):
    login(c)
    cid, v, page = oauth_connect(c)
    r = c.post("/oauth/mail/authorize", data=form(page), follow_redirects=False)
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    data = {"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": "http://127.0.0.1:50000/cb", "code_verifier": v}
    first = c.post("/oauth/mail/token", data=data)
    assert first.status_code == 200
    assert c.post("/oauth/mail/token", data=data).status_code == 400          # second use: refused and the grant ends
    assert c.A._dav_login("Bearer " + first.json()["access_token"], "9.9.9.9") is None
    # a used refresh token flag is set in one step – a parallel second request finds it used
    from n8m import mailoauth
    db = c.A.ctx.db
    db.x("UPDATE mail_oauth_tokens SET used = 1 WHERE kind = 'refresh'")
    with pytest.raises(Exception):
        mailoauth.token(db, {"grant_type": "refresh_token", "refresh_token": first.json()["refresh_token"]})


def test_admin_reset_ends_app_passwords_and_oauth(c):
    A = c.A
    login(c)
    uid = _uid(c)
    A.ctx.db.x("UPDATE users SET role = 'admin' WHERE id = ?", (uid,))
    A.ctx.auth.set_superadmin("boss", "boss-passwort-1")
    enable_totp(c)
    pw = c.post("/api/account/app-passwords", json={"name": "Handy"}, headers=H).json()["password"]
    cid, v, page = oauth_connect(c)
    r = c.post("/oauth/mail/authorize", data=form(page), follow_redirects=False)
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    tok = c.post("/oauth/mail/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid,
                                            "redirect_uri": "http://127.0.0.1:50000/cb", "code_verifier": v}).json()
    c.post("/api/auth/logout", json={}, headers=H)
    login(c, "boss-passwort-1", "boss")
    assert c.post(f"/api/admin/users/{uid}/mfa-reset", json={}, headers=H).status_code == 200
    assert not A.ctx.auth.mfa.app_passwords(uid)
    assert A.ctx.auth.mfa.app_password_user(pw) is None
    assert A._dav_login("Bearer " + tok["access_token"], "8.8.8.8") is None


def test_broken_webauthn_answers_are_refused_not_crashing(c):
    login(c)
    o = c.post("/api/account/passkeys/options", json={}, headers=H).json()
    k = Key()
    cred = k.create(o)
    cred["rawId"] = {"x": 1}                                    # not a string
    r = c.post("/api/account/passkeys", json={"cid": o["cid"], "credential": cred, "name": "x"}, headers=H)
    assert r.status_code == 400
    # CBOR map with a list as key, invalid text
    with pytest.raises(wa.WebAuthnError):
        wa.cbor_decode(bytes([0xA1, 0x80, 0x01]))
    with pytest.raises(wa.WebAuthnError):
        wa.cbor_decode(bytes([0x62, 0xFF, 0xFE]))
    # huge RSA keys are not accepted (CPU)
    with pytest.raises(wa.WebAuthnError):
        wa.cose_check({1: 3, 3: -257, -1: b"\x01" * 1024, -2: b"\x01\x00\x01"})
    assert wa.cose_check({1: 3, 3: -257, -1: b"\x01" * 256, -2: b"\x01\x00\x01"}) == -257
    # usernameless login with garbage → 401, not 500
    o = c.post("/api/auth/passkey/options", json={}, headers=H).json()
    r = c.post("/api/auth/passkey", json={"cid": o["cid"], "credential": {"id": "x", "response": {"clientDataJSON": 5}}}, headers=H)
    assert r.status_code == 401
