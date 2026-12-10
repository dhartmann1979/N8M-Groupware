"""🛡️ Two-factor login, passkeys and app passwords (2.57) – for the dashboard, the portal and N8 Mail.

* **TOTP** (RFC 6238, 6 digits, 30 s, SHA-1 – what every authenticator app does: Aegis, Google/Microsoft Authenticator,
  1Password, Bitwarden …). Set up with a QR code (qrsvg.py). A code works only once (the last used step is stored),
  ±30 s clock drift is accepted.
* **Recovery codes**: 10 one-time codes, only their SHA-256 is stored.
* **Passkeys / FIDO2 security keys** (WebAuthn, webauthn.py): as second factor after the password – or alone, instead of
  user name and password (a passkey that checks PIN or fingerprint is two factors in itself).
* **App passwords** for mail programs (IMAP, SMTP, ActiveSync, EWS, CalDAV/CardDAV): random, shown once, revocable one by one.
  With 2FA on, the user can lock the normal password for mail programs ("mail_pw_off") – then only app passwords and OAuth work.

Login with 2FA: the password check gives a short-lived *ticket* (5 minutes, 5 tries) instead of a session; the second step
(code, recovery code or security key) turns it into the session.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from . import webauthn as wa

ISSUER = "N8-Portal"
STEP, DIGITS, WINDOW = 30, 6, 1
TICKET_TTL, TICKET_TRIES, CHALLENGE_TTL = 300, 5, 300
CODE_FAILS, CODE_LOCK = 10, 900      # 2.58: 10 wrong codes per account in 15 min → codes paused for 15 min (passkeys still work)
RECOVERY_COUNT, MAX_PASSKEYS, MAX_APP_PW = 10, 20, 10      # app passwords: one Dovecot passdb each (mailctl.py)
_ALPHA = "abcdefghjkmnpqrstuvwxyz23456789"           # no 0/o, 1/l/i
APP_ALPHA = "abcdefghijklmnopqrstuvwxyz"


class MFAError(Exception):
    """Message is shown to the user."""


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ---------------------------------------------------------------- TOTP
def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.upper().replace(" ", "")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def totp(secret: str, step: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(n).zfill(DIGITS)


def totp_match(secret: str, code: str, now: Optional[float] = None, after: int = 0) -> Optional[int]:
    """The step the code belongs to (within ±WINDOW), or None. Steps up to ``after`` are used up."""
    code = re.sub(r"\s", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", code) or not secret:
        return None
    cur = int((time.time() if now is None else now) // STEP)
    for st in range(cur - WINDOW, cur + WINDOW + 1):
        if st > after and hmac.compare_digest(totp(secret, st), code):
            return st
    return None


def otpauth_uri(secret: str, account: str, issuer: str = ISSUER) -> str:
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP}")


def _norm_code(code: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(code or "").lower())


def new_recovery() -> List[str]:
    out = []
    for _ in range(RECOVERY_COUNT):
        c = "".join(secrets.choice(_ALPHA) for _ in range(10))
        out.append(f"{c[:5]}-{c[5:]}")
    return out


def new_app_password() -> str:
    c = "".join(secrets.choice(APP_ALPHA) for _ in range(16))          # 75 bit, easy to type on a phone
    return "-".join(c[i:i + 4] for i in range(0, 16, 4))


def app_hash(pw: str) -> str:
    return _h("n8app:" + _norm_code(pw))


def looks_like_app_password(pw: str) -> bool:
    return bool(re.fullmatch(r"[a-z]{4}-?[a-z]{4}-?[a-z]{4}-?[a-z]{4}", str(pw or "").strip().lower()))


class MFA:
    def __init__(self, db):
        self.db = db
        self._tickets: Dict[str, Dict[str, Any]] = {}
        self._challenges: Dict[str, Dict[str, Any]] = {}
        self._code_fails: Dict[int, List[float]] = {}

    # ------------------------------------------------------------ 2.58: wrong codes per account (not only per IP)
    def code_locked(self, uid: int) -> bool:
        """Too many wrong codes for this account – from whatever addresses. Whoever tries them knows the password."""
        now = time.time()
        recent = [t for t in self._code_fails.get(uid, []) if now - t < CODE_LOCK]
        if recent:
            self._code_fails[uid] = recent
        else:
            self._code_fails.pop(uid, None)
        return len(recent) >= CODE_FAILS

    def code_unlock(self, uid: int) -> None:
        """2.60: admin – the wrong codes were the user's own, codes work again at once."""
        self._code_fails.pop(uid, None)

    def code_failed(self, uid: int) -> bool:
        """Count a wrong code → True exactly when the account gets locked by this one."""
        was = self.code_locked(uid)
        self._code_fails.setdefault(uid, []).append(time.time())
        if len(self._code_fails) > 5000:
            self._code_fails.pop(next(iter(self._code_fails)))
        return not was and self.code_locked(uid)

    # ------------------------------------------------------------ state of a user
    def _row(self, uid: int):
        rows = self.db.q("SELECT * FROM auth_mfa WHERE user_id = ?", (uid,))
        return rows[0] if rows else None

    def _upsert(self, uid: int, **cols: Any) -> None:
        if not self._row(uid):
            self.db.x("INSERT INTO auth_mfa (user_id, updated_at) VALUES (?, ?)", (uid, time.time()))
        sets = ", ".join(f"{k} = ?" for k in cols)
        self.db.x(f"UPDATE auth_mfa SET {sets}, updated_at = ? WHERE user_id = ?", (*cols.values(), time.time(), uid))

    def passkeys(self, uid: int) -> List[Dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"], "alg": r["alg"], "created_at": r["created_at"], "last_used": r["last_used"],
                 "passkey": bool(r["uv"]), "synced": bool(r["backup"]), "rp_id": r["rp_id"],
                 "transports": json.loads(r["transports"] or "[]")}
                for r in self.db.q("SELECT * FROM auth_passkeys WHERE user_id = ? ORDER BY created_at", (uid,))]

    def totp_on(self, uid: int) -> bool:
        r = self._row(uid)
        return bool(r and r["totp_on"])

    def active(self, uid: int) -> bool:
        """Does the login of this user need a second factor?"""
        return self.totp_on(uid) or bool(self.db.q("SELECT 1 FROM auth_passkeys WHERE user_id = ? LIMIT 1", (uid,)))

    def methods(self, uid: int) -> List[str]:
        out = []
        if self.totp_on(uid):
            out.append("totp")
        if self.db.q("SELECT 1 FROM auth_passkeys WHERE user_id = ? LIMIT 1", (uid,)):
            out.append("passkey")
        if self.db.q("SELECT 1 FROM auth_recovery WHERE user_id = ? LIMIT 1", (uid,)):
            out.append("recovery")
        return out

    def mail_pw_off(self, uid: int) -> bool:
        r = self._row(uid)
        return bool(r and r["mail_pw_off"]) and self.active(uid)

    def status(self, uid: int) -> Dict[str, Any]:
        r = self._row(uid)
        return {"totp": bool(r and r["totp_on"]), "passkeys": self.passkeys(uid),
                "recovery_left": self.db.q("SELECT COUNT(*) AS n FROM auth_recovery WHERE user_id = ?", (uid,))[0]["n"],
                "active": self.active(uid), "mail_pw_off": self.mail_pw_off(uid),
                "app_passwords": self.app_passwords(uid)}

    def _after_change(self, uid: int) -> None:
        """No second factor left → the password works for mail programs again, recovery codes go."""
        if not self.active(uid):
            self.db.x("DELETE FROM auth_recovery WHERE user_id = ?", (uid,))
            if self._row(uid):
                self._upsert(uid, mail_pw_off=0)

    # ------------------------------------------------------------ TOTP set up / off
    def totp_begin(self, uid: int, account: str) -> Dict[str, Any]:
        from .qrsvg import svg
        if self.totp_on(uid):
            raise MFAError("The authenticator app is already set up – switch it off first.")
        secret = new_secret()
        self._upsert(uid, totp_secret=secret, totp_on=0)
        uri = otpauth_uri(secret, account)
        return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri, "qr": svg(uri, scale=5)}

    def totp_enable(self, uid: int, code: str) -> List[str]:
        r = self._row(uid)
        if not r or not r["totp_secret"] or r["totp_on"]:
            raise MFAError("Start the setup again.")
        st = totp_match(r["totp_secret"], code)
        if st is None:
            raise MFAError("The code is wrong – check the time on the phone and try the next code.")
        first = not self.active(uid)
        self._upsert(uid, totp_on=1, totp_step=st)
        return self.recovery_new(uid) if first or not self.methods(uid).count("recovery") else []

    def totp_disable(self, uid: int) -> None:
        self._upsert(uid, totp_on=0, totp_secret="", totp_step=0)
        self._after_change(uid)

    def recovery_new(self, uid: int) -> List[str]:
        codes = new_recovery()
        self.db.x("DELETE FROM auth_recovery WHERE user_id = ?", (uid,))
        now = time.time()
        for c in codes:
            self.db.x("INSERT INTO auth_recovery (user_id, hash, created_at) VALUES (?,?,?)", (uid, _h("n8rec:" + _norm_code(c)), now))
        return codes

    # ------------------------------------------------------------ second step: code or recovery code
    def check_code(self, uid: int, code: str) -> Optional[str]:
        """TOTP or recovery code → the method used ("totp", "recovery"), else None."""
        c = str(code or "").strip()
        if self.code_locked(uid):
            raise MFAError("Too many wrong codes – codes are paused for 15 minutes. A passkey still works.")
        r = self._row(uid)
        if r and r["totp_on"] and re.fullmatch(r"\d{3}\s?\d{3}", c):
            st = totp_match(r["totp_secret"], c, after=r["totp_step"])
            if st is not None:
                cur = self.db.x("UPDATE auth_mfa SET totp_step = ? WHERE user_id = ? AND totp_step < ?", (st, uid, st))
                return "totp" if cur.rowcount else None
            return None
        n = _norm_code(c)
        if len(n) == 10:
            cur = self.db.x("DELETE FROM auth_recovery WHERE user_id = ? AND hash = ?", (uid, _h("n8rec:" + n)))
            if cur.rowcount:
                return "recovery"
        return None

    # ------------------------------------------------------------ tickets (password ok, second factor missing)
    def _gc(self) -> None:
        now = time.time()
        for d, ttl in ((self._tickets, TICKET_TTL), (self._challenges, CHALLENGE_TTL)):
            for k in [k for k, v in d.items() if now - v["ts"] > ttl]:
                d.pop(k, None)
            while len(d) > 2000:
                d.pop(next(iter(d)))

    def ticket(self, uid: int, **extra: Any) -> str:
        self._gc()
        t = secrets.token_urlsafe(24)
        self._tickets[t] = {"uid": uid, "ts": time.time(), "tries": 0, **extra}
        return t

    def ticket_get(self, t: str) -> Optional[Dict[str, Any]]:
        self._gc()
        return self._tickets.get(str(t or ""))

    def ticket_fail(self, t: str) -> None:
        tk = self._tickets.get(t)
        if tk:
            tk["tries"] += 1
            if tk["tries"] >= TICKET_TRIES:
                self._tickets.pop(t, None)

    def ticket_done(self, t: str) -> None:
        self._tickets.pop(t, None)

    # ------------------------------------------------------------ WebAuthn
    def _challenge(self, **data: Any) -> Dict[str, str]:
        self._gc()
        ch = wa.b64u(secrets.token_bytes(32))
        cid = secrets.token_urlsafe(16)
        self._challenges[cid] = {"ch": ch, "ts": time.time(), **data}
        return {"cid": cid, "challenge": ch}

    def _take(self, cid: str, kind: str) -> Dict[str, Any]:
        c = self._challenges.pop(str(cid or ""), None)
        if not c or c.get("kind") != kind or time.time() - c["ts"] > CHALLENGE_TTL:
            raise MFAError("The request has expired – please try again.")
        return c

    def register_options(self, uid: int, username: str, display: str, rp_id: str, rp_name: str) -> Dict[str, Any]:
        if len(self.passkeys(uid)) >= MAX_PASSKEYS:
            raise MFAError(f"At most {MAX_PASSKEYS} keys.")
        c = self._challenge(kind="reg", uid=uid, rp=rp_id)
        return {"cid": c["cid"], "publicKey": {
            "challenge": c["challenge"], "rp": {"id": rp_id, "name": rp_name},
            "user": {"id": wa.b64u(f"n8u:{uid}".encode()), "name": username, "displayName": display or username},
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in wa.ALGS],
            "timeout": 120000, "attestation": "none",
            "authenticatorSelection": {"residentKey": "preferred", "requireResidentKey": False, "userVerification": "preferred"},
            "excludeCredentials": [{"type": "public-key", "id": p["id"]} for p in self.passkeys(uid)],
        }}

    def register(self, uid: int, cid: str, cred: Dict[str, Any], name: str, origins: List[str]) -> Dict[str, Any]:
        c = self._take(cid, "reg")
        if c["uid"] != uid:
            raise MFAError("The request has expired – please try again.")
        try:
            r = wa.verify_registration(cred, c["ch"], c["rp"], origins)
        except wa.WebAuthnError as e:
            raise MFAError(str(e))
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, UnicodeError):   # 2.58: broken answers → no 500
            raise MFAError("Invalid answer of the key")
        if self.db.q("SELECT 1 FROM auth_passkeys WHERE id = ?", (r["id"],)):
            raise MFAError("This key is already registered.")
        first = not self.active(uid)
        name = re.sub(r"[\x00-\x1f<>]", "", str(name or "")).strip()[:60] or ("Passkey" if r["uv"] else "Security key")
        self.db.x("INSERT INTO auth_passkeys (id, user_id, name, public_key, alg, sign_count, aaguid, transports, rp_id, uv, backup, "
                  "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (r["id"], uid, name, r["public_key"], r["alg"], r["count"], r["aaguid"], json.dumps(r["transports"]), c["rp"],
                   1 if r["uv"] else 0, 1 if r["backup"] else 0, time.time()))
        out = {"id": r["id"], "name": name, "passkey": r["uv"]}
        if first:
            out["recovery"] = self.recovery_new(uid)
        return out

    def passkey_rename(self, uid: int, kid: str, name: str) -> None:
        name = re.sub(r"[\x00-\x1f<>]", "", str(name or "")).strip()[:60]
        if not name or not self.db.x("UPDATE auth_passkeys SET name = ? WHERE id = ? AND user_id = ?", (name, kid, uid)).rowcount:
            raise MFAError("Unknown key.")

    def passkey_delete(self, uid: int, kid: str) -> None:
        if not self.db.x("DELETE FROM auth_passkeys WHERE id = ? AND user_id = ?", (kid, uid)).rowcount:
            raise MFAError("Unknown key.")
        self._after_change(uid)

    def login_options(self, rp_id: str, uid: Optional[int] = None, ticket: str = "") -> Dict[str, Any]:
        """uid None: passkey login without user name (discoverable credential, PIN/fingerprint required)."""
        c = self._challenge(kind="get", uid=uid, rp=rp_id, ticket=ticket)
        pk: Dict[str, Any] = {"challenge": c["challenge"], "rpId": rp_id, "timeout": 120000,
                              "userVerification": "required" if uid is None else "preferred"}
        if uid is not None:
            pk["allowCredentials"] = [{"type": "public-key", "id": p["id"], **({"transports": p["transports"]} if p["transports"] else {})}
                                      for p in self.passkeys(uid) if p["rp_id"] == rp_id]
            if not pk["allowCredentials"]:
                raise MFAError("No security key of this account is registered for this address.")
        return {"cid": c["cid"], "publicKey": pk}

    def login_verify(self, cid: str, cred: Dict[str, Any], origins: List[str]) -> Dict[str, Any]:
        """→ {"uid", "ticket"} of the key's owner. Without a ticket (passkey alone) PIN/fingerprint must have been checked."""
        c = self._take(cid, "get")
        if not isinstance(cred, dict):
            raise MFAError("Invalid answer of the key")
        kid = str(cred.get("id") or cred.get("rawId") or "")[:1400]
        rows = self.db.q("SELECT * FROM auth_passkeys WHERE id = ?", (kid,))
        if not rows or rows[0]["rp_id"] != c["rp"]:
            raise MFAError("This key is not registered here.")
        row = rows[0]
        if c["uid"] is not None and row["user_id"] != c["uid"]:
            raise MFAError("This key belongs to another account.")
        try:
            r = wa.verify_assertion(cred, c["ch"], c["rp"], origins, row["public_key"], row["sign_count"], need_uv=c["uid"] is None)
            handle = wa.unb64u(r["user_handle"]) if r["user_handle"] else b""
        except wa.WebAuthnError as e:
            raise MFAError(str(e))
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, UnicodeError):
            raise MFAError("Invalid answer of the key")
        if handle and handle != f"n8u:{row['user_id']}".encode():
            raise MFAError("This key belongs to another account.")
        self.db.x("UPDATE auth_passkeys SET sign_count = ?, last_used = ? WHERE id = ?", (r["count"], time.time(), kid))
        return {"uid": row["user_id"], "ticket": c.get("ticket") or "", "name": row["name"]}

    # ------------------------------------------------------------ app passwords
    def app_passwords(self, uid: int) -> List[Dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"], "hint": r["hint"], "created_at": r["created_at"], "last_used": r["last_used"],
                 "last_proto": r["last_proto"]}
                for r in self.db.q("SELECT * FROM mail_app_passwords WHERE user_id = ? ORDER BY created_at DESC", (uid,))]

    def app_password_new(self, uid: int, name: str) -> Dict[str, Any]:
        if len(self.app_passwords(uid)) >= MAX_APP_PW:
            raise MFAError(f"At most {MAX_APP_PW} app passwords – delete old ones first.")
        name = re.sub(r"[\x00-\x1f<>]", "", str(name or "")).strip()[:60] or "Mail program"
        from .mailpw import sha512_crypt
        pw = new_app_password()
        crypt = "{SHA512-CRYPT}" + sha512_crypt(pw)          # random 75 bit – 5000 rounds are plenty, IMAP logins stay fast
        cur = self.db.x("INSERT INTO mail_app_passwords (user_id, name, hash, hint, created_at, mail_hash) VALUES (?,?,?,?,?,?)",
                        (uid, name, app_hash(pw), pw[-4:], time.time(), crypt))
        return {"id": cur.lastrowid, "name": name, "password": pw}

    def app_password_delete(self, uid: int, pid: int) -> None:
        if not self.db.x("DELETE FROM mail_app_passwords WHERE id = ? AND user_id = ?", (pid, uid)).rowcount:
            raise MFAError("Unknown app password.")

    def app_password_user(self, pw: str, proto: str = "") -> Optional[int]:
        """Owner of an app password (any user) – or None."""
        if not looks_like_app_password(pw):
            return None
        rows = self.db.q("SELECT id, user_id, last_used FROM mail_app_passwords WHERE hash = ?", (app_hash(pw),))
        if not rows:
            return None
        if not rows[0]["last_used"] or time.time() - rows[0]["last_used"] > 300:
            self.db.x("UPDATE mail_app_passwords SET last_used = ?, last_proto = ? WHERE id = ?", (time.time(), proto[:20], rows[0]["id"]))
        return rows[0]["user_id"]

    def app_hashes(self) -> Dict[int, List[str]]:
        """For the mail server: user id → SHA512-CRYPT of each app password (oldest first)."""
        out: Dict[int, List[str]] = {}
        for r in self.db.q("SELECT user_id, mail_hash FROM mail_app_passwords WHERE mail_hash <> '' ORDER BY id"):
            out.setdefault(r["user_id"], []).append(r["mail_hash"])
        return out

    def set_mail_pw_off(self, uid: int, off: bool) -> None:
        if off and not self.active(uid):
            raise MFAError("Switch on two-factor login first.")
        self._upsert(uid, mail_pw_off=1 if off else 0)

    def reset(self, uid: int) -> None:
        """Admin: the user lost the phone and the keys – everything off, the password alone works again."""
        self.db.x("DELETE FROM auth_passkeys WHERE user_id = ?", (uid,))
        self.db.x("DELETE FROM auth_recovery WHERE user_id = ?", (uid,))
        self.db.x("DELETE FROM auth_mfa WHERE user_id = ?", (uid,))
        self.db.x("DELETE FROM mail_app_passwords WHERE user_id = ?", (uid,))    # 2.58: the lost phone had them too
        self._code_fails.pop(uid, None)

    def overview(self) -> Dict[int, Dict[str, Any]]:
        """Admin list: per user id {totp, passkeys, mail_pw_off}."""
        out: Dict[int, Dict[str, Any]] = {}
        for r in self.db.q("SELECT user_id, totp_on, mail_pw_off FROM auth_mfa"):
            out.setdefault(r["user_id"], {"totp": False, "passkeys": 0, "mail_pw_off": False})
            out[r["user_id"]].update(totp=bool(r["totp_on"]), mail_pw_off=bool(r["mail_pw_off"]))
        for r in self.db.q("SELECT user_id, COUNT(*) AS n FROM auth_passkeys GROUP BY user_id"):
            out.setdefault(r["user_id"], {"totp": False, "passkeys": 0, "mail_pw_off": False})["passkeys"] = r["n"]
        for v in out.values():
            v["active"] = v["totp"] or v["passkeys"] > 0
            v["mail_pw_off"] = v["mail_pw_off"] and v["active"]
        return out
