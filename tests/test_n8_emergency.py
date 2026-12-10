"""🆘 Notzugang des N8-Portals – gemeinsamer Baustein n8_emergency (gleich in allen N8-Systemen)."""
import time

import pytest

from n8m import n8_emergency as n8em

PW = "Notfall-Passphrase-2026"


# ---------------------------------------------------------------- gemeinsamer Baustein (gleich in allen Repos)
def system(users=None):
    st, users = {}, users if users is not None else {}
    logs = []

    def ensure(name):
        new = name not in users
        users[name] = "admin"
        return new
    em = n8em.N8Emergency(lambda: st.get("v"), lambda d: st.__setitem__("v", d), "Test", ensure_user=ensure,
                          drop_user=lambda n: users.pop(n, None), log=lambda lv, t: logs.append(t))
    return em, users, logs


def cfg(rev, active=True, user="n8-notzugang", pw=PW):
    return {"rev": rev, "active": active, "user": user, "hash": n8em.make_hash(pw) if active else "", "by": "chef", "set_at": time.time()}


def test_hash_only_and_checked():
    h = n8em.make_hash(PW)
    assert PW not in h and h.startswith("scrypt$16384$8$1$") and n8em.verify(PW, h) and not n8em.verify("falsch", h)
    with pytest.raises(n8em.EmergencyError):
        n8em.make_hash("kurz")
    assert not n8em.check_hash("scrypt$1048576$8$1$" + h.split("$", 4)[4])     # riesiges scrypt wird abgelehnt
    p = n8em.payload(cfg(5))
    assert set(p) == {"v", "rev", "active", "user", "hash", "by", "set_at"} and "password" not in str(p)
    assert n8em.payload(cfg(6, active=False)) == {"v": 1, "rev": 6, "active": False}
    assert n8em.payload({}) is None


def test_system_takes_only_newer_and_logs_in():
    em, users, logs = system()
    assert em.report() is None and not em.active()
    assert em.from_feed({"emergency": n8em.payload(cfg(10))})
    assert em.active() and em.status()["user"] == "n8-notzugang"
    assert em.login("n8-notzugang", "falsch") is None
    assert em.login("jemand", PW) is None                    # anderer Name: nichts
    assert em.login("N8-Notzugang", PW) == "n8-notzugang"   # Groß/klein egal
    assert users == {"n8-notzugang": "admin"}
    ev = em.report()["events"]
    assert [e["kind"] for e in ev] == ["login"]
    # ein älterer (aufgezeichneter) Stand ändert nichts, ein Widerruf entfernt das angelegte Konto
    assert not em.from_feed({"emergency": n8em.payload(cfg(9, user="alt"))})
    assert em.from_feed({"emergency": n8em.payload(cfg(11, active=False))})
    assert not em.active() and users == {} and em.login("n8-notzugang", PW) is None
    assert em.report()["events"][-1]["kind"] == "revoked"
    assert not em.from_feed({"emergency": n8em.payload(cfg(10))})          # Widerruf bleibt


def test_existing_account_is_not_deleted_on_revoke():
    em, users, _ = system({"n8-notzugang": "user"})
    em.from_feed({"emergency": n8em.payload(cfg(10))})
    assert em.login("n8-notzugang", PW) == "n8-notzugang" and users["n8-notzugang"] == "admin"
    em.from_feed({"emergency": n8em.payload(cfg(11, active=False))})
    assert "n8-notzugang" in users                          # nicht vom Notzugang angelegt → bleibt


def test_lock_after_five_wrong_and_accept_switch():
    em, users, _ = system()
    em.from_feed({"emergency": n8em.payload(cfg(10))})
    for _ in range(5):
        assert em.login("n8-notzugang", "falsch") is None
    assert em.login("n8-notzugang", PW) is None             # gesperrt
    assert em.report()["events"][-1]["kind"] == "locked" and em.status()["locked_until"]
    em2, users2, _ = system()
    em2.from_feed({"emergency": n8em.payload(cfg(10))})
    em2.login("n8-notzugang", PW)
    em2.set_accept(False)
    assert users2 == {} and em2.login("n8-notzugang", PW) is None and em2.report()["accept"] is False


def test_bad_data_is_ignored():
    em, _, _ = system()
    for bad in ({"v": 2, "rev": 5, "active": True}, {"v": 1, "rev": "x"}, {"v": 1, "rev": 5, "active": True, "user": "a b", "hash": "x"},
                {"v": 1, "rev": 5, "active": True, "user": "gut.name", "hash": "md5$abc"}, "kaputt"):
        assert not em.from_feed({"emergency": bad})
    assert em.report() is None


