"""2.60: Admin → 🛡️ 2FA & Anmeldung – overview, help desk actions, rights, and 2FA stays voluntary by default."""
from urllib.parse import parse_qs, urlsplit

from n8m.settings import FIELDS
from .test_mfa import H, c, enable_totp, form, login, oauth_connect  # noqa: F401  (fixture c)


def _uid(c, name):
    return c.A.ctx.db.q("SELECT id FROM users WHERE username = ?", (name,))[0]["id"]


def _client(c):
    return c.__class__(c.A.app, base_url=str(c.base_url))


def _row(d, name):
    return next(u for u in d["users"] if u["username"] == name)


def test_two_factor_is_voluntary_by_default(c):
    f = next(f for f in FIELDS if f.key == "auth.mfa_required")
    assert f.default == "off"
    login(c)
    c.post("/api/admin/users", json={"username": "anna", "password": "anna-passwort-1", "role": "user"}, headers=H)
    d = c.get("/api/admin/mfa").json()
    assert d["policy"] == "off" and d["stats"]["active"] == 0
    assert not any(u["missing"] for u in d["users"])           # nobody has to set anything up
    anna = _client(c)
    assert login(anna, "anna-passwort-1", "anna").status_code == 200
    assert anna.get("/api/info").json()["user"].get("mfa_setup") is None


def test_overview_and_help_desk(c):
    A = c.A
    login(c)
    c.post("/api/admin/users", json={"username": "anna", "password": "anna-passwort-1", "role": "user"}, headers=H)
    anna = _client(c)
    login(anna, "anna-passwort-1", "anna")
    enable_totp(anna)
    ap = anna.post("/api/account/app-passwords", json={"name": "iPhone Mail"}, headers=H).json()
    uid = _uid(c, "anna")
    sent = []
    A.ctx.auth.notify = lambda *a: None
    A._sec_notify, old = (lambda u, ev, d="", ip="": sent.append((u, ev))), A._sec_notify
    try:
        d = c.get("/api/admin/mfa").json()
        a = _row(d, "anna")
        assert a["totp"] and a["active"] and a["recovery_left"] == 10 and a["manage"]
        assert [p["name"] for p in a["app_passwords"]] == ["iPhone Mail"] and "hash" not in a["app_passwords"][0]
        assert d["stats"]["active"] == 1 and d["stats"]["totp"] == 1 and d["stats"]["app_passwords"] == 1
        assert {e["action"] for e in d["events"]} >= {"mfa_totp_on"}
        # remove the app password
        assert c.delete(f"/api/admin/users/{uid}/app-passwords/{ap['id']}", headers=H).status_code == 200
        assert c.delete(f"/api/admin/users/{uid}/app-passwords/{ap['id']}", headers=H).status_code == 404
        assert A.ctx.auth.mfa.app_password_user(ap["password"]) is None
        assert (uid, "admin_changed") in sent
        # code lock: the admin lifts it
        for _ in range(10):
            A.ctx.auth.mfa.code_failed(uid)
        assert _row(c.get("/api/admin/mfa").json(), "anna")["code_locked"]
        assert c.post(f"/api/admin/users/{uid}/mfa-unlock", json={}, headers=H).status_code == 200
        assert not A.ctx.auth.mfa.code_locked(uid)
        # sign out everywhere
        assert _row(c.get("/api/admin/mfa").json(), "anna")["sessions"] == 1
        assert c.delete(f"/api/admin/users/{uid}/sessions", headers=H).json()["ended"] == 1
        assert anna.get("/api/account/security").status_code == 401
        # the admin's own login stays when the admin signs out the own account elsewhere
        assert c.delete(f"/api/admin/users/{_uid(c, 'chef')}/sessions", headers=H).json()["ended"] == 0
        assert c.get("/api/admin/mfa").status_code == 200
        acts = {e["action"] for e in c.get("/api/admin/mfa").json()["events"]}
        assert {"mfa_admin_app_password_removed", "mfa_admin_unlocked", "mfa_admin_sessions_ended"} <= acts
    finally:
        A._sec_notify = old


def test_admin_removes_oauth_connection(c):
    login(c)
    cid, v, page = oauth_connect(c)
    r = c.post("/oauth/mail/authorize", data=form(page), follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    tok = c.post("/oauth/mail/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": cid,
                                            "redirect_uri": "http://127.0.0.1:50000/cb", "code_verifier": v}).json()
    me = _uid(c, "chef")
    g = _row(c.get("/api/admin/mfa").json(), "chef")["oauth"]
    assert len(g) == 1 and g[0]["client"] == "Testmail"
    assert c.delete(f"/api/admin/users/{me}/oauth/{g[0]['id']}", headers=H).status_code == 200
    assert c.A._dav_login("Bearer " + tok["access_token"], "3.3.3.3") is None
    assert c.delete(f"/api/admin/users/{me}/oauth/{g[0]['id']}", headers=H).status_code == 404


def test_admins_only_manage_users(c):
    login(c)
    for n, r in (("adm", "admin"), ("adm2", "admin"), ("anna", "user")):
        c.post("/api/admin/users", json={"username": n, "password": n + "-passwort-1", "role": r}, headers=H)
    adm = _client(c)
    assert login(adm, "adm-passwort-1", "adm").status_code == 200
    d = adm.get("/api/admin/mfa").json()
    assert not _row(d, "adm2")["manage"] and not _row(d, "chef")["manage"]
    assert _row(d, "anna")["manage"] and _row(d, "adm")["manage"]
    assert adm.post(f"/api/admin/users/{_uid(c, 'adm2')}/mfa-unlock", json={}, headers=H).status_code == 403
    assert adm.delete(f"/api/admin/users/{_uid(c, 'chef')}/sessions", headers=H).status_code == 403
    assert adm.post(f"/api/admin/users/{_uid(c, 'anna')}/mfa-unlock", json={}, headers=H).status_code == 200
    anna = _client(c)
    login(anna, "anna-passwort-1", "anna")
    assert anna.get("/api/admin/mfa").status_code == 403
    assert c.delete("/api/admin/users/9999/sessions", headers=H).status_code == 404
