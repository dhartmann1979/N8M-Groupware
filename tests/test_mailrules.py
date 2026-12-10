"""2.55: 🔑 login with the mail address, 🏖️ automatic replies and 📋 rules (Sieve), 💤 standby of the backup."""
import json
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from n8m import mailcfg, mailctl, mailrules

H = {"X-N8": "1"}
S = {"mail.enabled": True, "mail.domains": "example.org, example.net", "mail.quota_mb": 2048, "mail.max_size_mb": 25,
     "mail.dkim_selector": "n8mail", "mail.spam_junk": 6, "mail.spam_reject": 15, "mail.outbound": "direct"}


def _db(tmp_path):
    from n8m.auth import Auth
    from n8m.db import DB
    db = DB(tmp_path / "t.db")
    a = Auth(db)
    a.set_superadmin("dennis", "geheim-passwort-1")
    chef = [u for u in a.users() if u["username"] == "dennis"][0]
    a.create(chef, "Max.Muster", "max-passwort-12", "user")
    uid = {u["username"]: u["id"] for u in a.users()}
    return db, a, uid


# ---------------------------------------------------------------- 🔑 login with the mail address
def test_login_user_with_mail_address(tmp_path):
    db, a, uid = _db(tmp_path)
    db.x("INSERT INTO mail_aliases(user_id, address, created_at) VALUES(?,?,?)", (uid["Max.Muster"], "chef@example.org", time.time()))
    lu = lambda n: mailcfg.login_user(db, S, n)  # noqa: E731
    assert lu("max.muster") == "Max.Muster"
    assert lu("Max.Muster@Example.org") == "Max.Muster"
    assert lu("max.muster@example.net") == "Max.Muster"            # second mail domain
    assert lu("chef@example.org") == "Max.Muster"                  # own alias
    assert lu("EXAMPLE\\max.muster@example.org") == "Max.Muster"   # Windows form of Outlook
    assert lu("nobody@example.org") is None and lu("") is None and lu("max.muster@evil.org") is None
    a.resolve = lambda n: mailcfg.login_user(db, S, n)
    assert a.login("max.muster@example.net", "max-passwort-12", "1.2.3.4")
    with pytest.raises(Exception):
        a.login("max.muster@example.net", "falsch-passwort-1", "1.2.3.4")


def test_dovecot_logins(tmp_path):
    db, _, _ = _db(tmp_path)
    spec = json.loads(json.dumps(mailcfg.build_spec(db, S, None, tmp_path)))
    assert ["max.muster@example.net", "max.muster@example.org"] in spec["logins"]
    sp = mailctl.check_spec(spec, tmp_path)
    users = mailctl.dovecot_users(sp)
    assert "\nmax.muster@example.net:{SHA512-CRYPT}" in users and users.rstrip().endswith("user=max.muster@example.org") \
        or "user=max.muster@example.org\n" in users
    bad = json.loads(json.dumps(spec))
    bad["logins"].append(["evil@example.org", "nobody@example.org"])
    with pytest.raises(mailctl.Fail):
        mailctl.check_spec(bad, tmp_path)


# ---------------------------------------------------------------- 🏖️ automatic replies
def test_oof_store_and_check(tmp_path):
    db, _, uid = _db(tmp_path)
    u = uid["Max.Muster"]
    assert mailrules.oof_get(db, u)["state"] == 0
    with pytest.raises(mailrules.RuleError):
        mailrules.oof_set(db, u, {"state": 1})                                   # no text
    with pytest.raises(mailrules.RuleError):
        mailrules.oof_set(db, u, {"state": 2, "internal": "x", "start": 200, "end": 100})
    with pytest.raises(mailrules.RuleError):
        mailrules.oof_set(db, u, {"state": 7, "internal": "x"})
    o = mailrules.oof_set(db, u, {"state": 2, "start": 1000, "end": 2000, "subject": "Weg\r\nBcc: x", "internal": "Bin im Urlaub\x00.",
                                  "external": "Out of office", "external_mode": 1})
    assert o["subject"] == "Weg  Bcc: x" and o["internal"] == "Bin im Urlaub."
    assert mailrules.oof_active(o, 1500) and not mailrules.oof_active(o, 2500)
    assert mailrules.oof_get(db, u)["external_mode"] == 1
    assert mailrules.html_to_text("<p>Hallo&nbsp;Welt</p><p>Gruß<br>Max</p>") == "Hallo Welt\nGruß\nMax"


# ---------------------------------------------------------------- 📋 rules
def test_rules_store_and_check(tmp_path):
    db, _, uid = _db(tmp_path)
    u = uid["Max.Muster"]
    for bad in ({"actions": []}, {"actions": [{"type": "rm -rf"}]}, {"actions": [{"type": "move", "arg": 'a"b'}]},
                {"actions": [{"type": "forward", "arg": "kein-mail"}]},
                {"conditions": [{"field": "header", "header": "X Bad", "value": "1"}], "actions": [{"type": "read"}]},
                {"conditions": [{"field": "size", "value": "groß"}], "actions": [{"type": "read"}]},
                {"conditions": [{"field": "subject", "value": " "}], "actions": [{"type": "read"}]}):
        with pytest.raises(mailrules.RuleError):
            mailrules.rules_set(db, u, [bad])
    items = mailrules.rules_set(db, u, [
        {"name": "Newsletter", "match": "any", "conditions": [{"field": "from", "op": "ends", "value": "@news.example.com"},
                                                               {"field": "size", "op": "contains", "value": "500"}],
         "actions": [{"type": "move", "arg": "Newsletter"}, {"type": "read"}], "stop": True},
        {"name": "", "enabled": False, "actions": [{"type": "flag"}]}])
    assert [r["name"] for r in items] == ["Newsletter", "Regel"]
    assert items[0]["conditions"][1] == {"field": "size", "op": "over", "value": "500"} and items[0]["stop"] and not items[1]["enabled"]
    assert len(mailrules.rules_set(db, u, items[:1])) == 1                       # the whole list is replaced
    with pytest.raises(mailrules.RuleError):
        mailrules.rules_set(db, u, [{"actions": [{"type": "read"}]}] * 51)


def _filters_spec(tmp_path):
    db, _, uid = _db(tmp_path)
    u = uid["Max.Muster"]
    mailrules.oof_set(db, u, {"state": 2, "start": 1764547200, "end": 1766534400, "subject": 'Abwesend "Urlaub"',
                              "internal": "Hallo Team,\nbin bis 24.12. weg.", "external": "Guten Tag,\nich bin nicht da.", "external_mode": 2})
    mailrules.rules_set(db, u, [
        {"name": "Newsletter", "match": "any", "conditions": [{"field": "from", "op": "ends", "value": "@news*.example.com"},
                                                               {"field": "subject", "op": "not_contains", "value": "Angebot"},
                                                               {"field": "header", "header": "List-Id", "op": "contains", "value": "news"},
                                                               {"field": "body", "op": "contains", "value": "abmelden"},
                                                               {"field": "size", "value": "500"}, {"field": "tocc", "op": "starts", "value": "team"}],
         "actions": [{"type": "move", "arg": "Newsletter/2026"}, {"type": "read"}, {"type": "flag"}, {"type": "copy", "arg": "Archiv"},
                     {"type": "forward", "arg": "chef@example.com"}], "stop": True},
        {"name": "Alles", "actions": [{"type": "redirect", "arg": "x@example.com"}, {"type": "delete"}, {"type": "discard"}]},
        {"name": "Aus", "enabled": False, "actions": [{"type": "discard"}]}])
    return db, json.loads(json.dumps(mailcfg.build_spec(db, S, None, tmp_path)))


def test_filters_spec_and_sieve(tmp_path):
    db, spec = _filters_spec(tmp_path)
    f = spec["filters"]
    assert len(f) == 1 and f[0]["address"] == "max.muster@example.org" and "max.muster@example.net" in f[0]["addresses"]
    assert [r["name"] for r in f[0]["rules"]] == ["Newsletter", "Alles"]                   # switched off rules stay out
    assert f[0]["oof"]["start"] == "2025-12-01T00:00:00" and f[0]["oof"]["domains"] == ["example.org", "example.net"]
    sp = mailctl.check_spec(spec, tmp_path)
    sv = mailctl.sieve_script(sp)
    assert sv.index('fileinto "Junk"') < sv.index("vacation :days")                                 # spam first – no reply to spam
    assert 'envelope :all :is "to" ["max.muster@example.org", "max.muster@example.net"]' in sv
    assert 'currentdate :zone "+0000" :value "ge" "iso8601" "2025-12-01T00:00:00"' in sv
    assert 'address :domain :is "from" ["example.org", "example.net"]' in sv and ':subject "Abwesend \\"Urlaub\\""' in sv
    assert '"*@news\\\\*.example.com"' in sv                                                   # * of the user is literal
    assert 'not header :contains "subject" "Angebot"' in sv and 'header :contains "List-Id" "news"' in sv and "size :over 500K" in sv
    assert sv.index('addflag "\\\\Seen"') < sv.index('fileinto :create "Newsletter/2026"')     # flags before fileinto
    assert 'redirect :copy "chef@example.com"' in sv and 'fileinto "Trash"' in sv and "discard;" in sv and "stop;" in sv
    assert mailctl.sieve_script() .count("\n") < 8 and "vacation" not in mailctl.sieve_script()
    if shutil.which("sievec"):                                                                 # the real compiler, if installed
        p = tmp_path / "t.sieve"
        p.write_text(sv)
        r = subprocess.run(["sievec", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("bad", [
    lambda f: f.update(address="dennis@example.org"),                     # a mailbox without filters – but the other one's addresses
    lambda f: f["addresses"].append("dennis@example.org"),
    lambda f: f["rules"][0]["actions"].append({"type": "move", "arg": 'x";\ndiscard;'}),
    lambda f: f["rules"][0]["conditions"].append({"field": "header", "header": "X\"y", "op": "is", "value": "1"}),
    lambda f: f["rules"][0]["conditions"].append({"field": "subject", "op": "is", "value": "a\r\nb"}),
    lambda f: f["rules"][0]["actions"].append({"type": "forward", "arg": "a b@c.de"}),
    lambda f: f["oof"].update(start="2025-12-01 00:00\" , true"),
    lambda f: f["oof"].update(state=5),
    lambda f: f["rules"][0].update(match="evil"),
])
def test_mailctl_refuses_bad_filters(tmp_path, bad):
    _, spec = _filters_spec(tmp_path)
    bad(spec["filters"][0])
    with pytest.raises(mailctl.Fail):
        mailctl.check_spec(spec, tmp_path)


def test_dovecot_redirect_limit(tmp_path):
    _, spec = _filters_spec(tmp_path)
    sp = mailctl.check_spec(spec, tmp_path)
    for ver in ((2, 3), (2, 4)):
        assert "sieve_max_redirects = 4" in mailctl.dovecot_conf(sp, ver, v6=False)


# ---------------------------------------------------------------- API of the webmail
@pytest.fixture
def mailuser(app_mod):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org"}, "t")
    with TestClient(A.app) as c:
        c.A = A
        assert c.post("/api/auth/login", json={"username": "chef@example.org", "password": "chef-passwort-1"}, headers=H).status_code == 200
        yield c


def test_api_oof_and_rules(mailuser):
    c = mailuser
    o = c.get("/api/mail/oof").json()
    assert o["state"] == 0 and o["active"] is False
    assert c.post("/api/mail/oof", json={"state": 1}, headers=H).status_code == 400
    r = c.post("/api/mail/oof", json={"state": 1, "internal": "Bin weg", "external_mode": 0}, headers=H).json()
    assert r["ok"] and r["active"]
    assert c.get("/api/mail/rules").json()["items"] == []
    bad = c.put("/api/mail/rules", json={"items": [{"actions": [{"type": "forward", "arg": "x"}]}]}, headers=H)
    assert bad.status_code == 400 and "address" in bad.json()["error"]
    r = c.put("/api/mail/rules", json={"items": [{"name": "Chef", "conditions": [{"field": "from", "op": "contains", "value": "chef"}],
                                                  "actions": [{"type": "flag"}]}]}, headers=H).json()
    assert r["ok"] and r["items"][0]["name"] == "Chef"
    assert c.put("/api/mail/rules", json={"items": []}).status_code == 403                    # X-N8 header needed
