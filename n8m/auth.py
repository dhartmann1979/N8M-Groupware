"""
Users, logins and sessions.

* Three roles, as on the DMR Die N8schicht server:
  ``superadmin`` – one account, created by the guided installation (or the CLI);
  manages admins and users. ``admin`` – everything except other admins.
  ``user`` – sees the dashboard also when it is not public, and hidden rooms.
* There is no factory login. Passwords are stored as scrypt hashes;
  sessions as SHA-256 of a random token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from typing import Any, Dict, List, Optional

from .db import DB

ROLES = ("superadmin", "admin", "user")
ADMIN_ROLES = ("superadmin", "admin")
_N, _R, _P = 2 ** 14, 8, 1


class AuthError(Exception):
    """Message is shown to the user."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, want = stored.split("$")
        if algo != "scrypt":
            return False
        want_b = base64.b64decode(want)
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                            dklen=len(want_b), maxmem=128 * 1024 * 1024)
        return hmac.compare_digest(dk, want_b)
    except Exception:
        return False


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, db: DB):
        self.db = db
        self._fails: Dict[str, List[float]] = {}
        self.on_mail_change = None          # set by the app: mailbox passwords changed → write the mail server's user list
        from .mfa import MFA
        self.mfa = MFA(db)                  # 2.57: 🛡️ second factor, passkeys, app passwords
        self.db.x("UPDATE users SET role='user' WHERE role='viewer'")

    def has_superadmin(self) -> bool:
        return bool(self.db.q("SELECT 1 FROM users WHERE role='superadmin' AND disabled=0 LIMIT 1"))

    def set_superadmin(self, username: str, password: str, display_name: str = "") -> None:
        """Create or replace the superadmin (installation / CLI). Any other superadmin becomes admin."""
        username = (username or "").strip()
        self._check(username, password)
        rows = self.db.q("SELECT id FROM users WHERE username = ?", (username,))
        if rows:
            self.db.x("UPDATE users SET password_hash=?, role='superadmin', disabled=0, default_pw=0 WHERE id=?",
                      (hash_password(password), rows[0]["id"]))
            uid = rows[0]["id"]
        else:
            uid = self.db.x("INSERT INTO users (username, password_hash, role, display_name, created_at) VALUES (?,?,?,?,?)",
                            (username, hash_password(password), "superadmin", display_name[:64], time.time())).lastrowid
        self.db.x("UPDATE users SET role='admin' WHERE role='superadmin' AND id<>?", (uid,))
        self.db.x("DELETE FROM sessions WHERE user_id=?", (uid,))
        self._set_mail(uid, password)
        self.audit("superadmin_set", username, "installation / command line")

    # ------------------------------------------------------------ mailbox password (2.25)
    def _set_mail(self, uid: int, password: str) -> None:
        """Every dashboard user has a mailbox with the same password – Dovecot gets it as SHA512-CRYPT."""
        from .mailpw import mail_hash
        self.db.x("UPDATE users SET mail_hash = ? WHERE id = ?", (mail_hash(password), uid))
        if self.on_mail_change:
            try:
                self.on_mail_change()
            except Exception:  # noqa: BLE001 – the mail server must never block a login
                pass

    def mail_changed(self) -> None:
        if self.on_mail_change:
            try:
                self.on_mail_change()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ helpers
    @staticmethod
    def public(row) -> Dict[str, Any]:
        return {"id": row["id"], "username": row["username"], "role": row["role"],
                "display_name": row["display_name"], "disabled": bool(row["disabled"]),
                "default_pw": bool(row["default_pw"]), "created_at": row["created_at"],
                "last_login": row["last_login"]}

    def audit(self, action: str, username: str = "", detail: str = "", ip: str = "") -> None:
        self.db.x("INSERT INTO audit (ts, action, username, detail, ip) VALUES (?,?,?,?,?)",
                  (time.time(), action, username, detail[:500], ip))
        self.db.x("DELETE FROM audit WHERE id <= (SELECT MAX(id) - 2000 FROM audit)")

    def audit_log(self, limit: int = 300) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.q("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------ login
    def _throttled(self, key: str) -> bool:
        now = time.time()
        recent = [t for t in self._fails.get(key, []) if now - t < 900]
        self._fails[key] = recent
        return len(recent) >= 5

    def login(self, username: str, password: str, ip: str = "", ua: str = "",
              hours: float = 12, code: Optional[str] = None) -> Dict[str, Any]:
        """Password check. With two-factor login on (2.57) the answer is ``{"mfa": {"ticket", "methods"}}`` instead of a session –
        unless ``code`` (authenticator or recovery code) is given right away (OAuth pages, CLI-like callers)."""
        key = f"{ip}|{(username or '').lower()}"
        if self._throttled(key):
            raise AuthError("Too many failed attempts. Please wait 15 minutes.")
        rows = self.db.q("SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
        resolve = getattr(self, "resolve", None)         # 2.54.1: also with the mail address (app.py sets it)
        if not rows and resolve and ("@" in (username or "") or "\\" in (username or "")):
            who = resolve(username)
            rows = self.db.q("SELECT * FROM users WHERE username = ?", (who,)) if who else []
        row = rows[0] if rows else None
        if not row or row["disabled"] or not verify_password(password or "", row["password_hash"]):
            self._fails.setdefault(key, []).append(time.time())
            self.audit("login_failed", (username or "")[:64], "", ip)
            raise AuthError("Wrong username or password.")
        from .mailpw import verify as mail_ok
        if not row["mail_hash"] or not mail_ok(password, row["mail_hash"]):
            self._set_mail(row["id"], password)          # users from before 2.25 get their mailbox at the next login
        if self.mfa.active(row["id"]):                   # 🛡️ 2.57: second factor
            if code is None:
                self._fails.pop(key, None)
                return {"mfa": {"ticket": self.mfa.ticket(row["id"], hours=hours, ip=ip),
                                "methods": self.mfa.methods(row["id"])}, "user": None}
            how = self._code(row, code, ip)
            if not how:
                self._fails.setdefault(key, []).append(time.time())
                raise AuthError("Wrong code of the authenticator app.")
            self._fails.pop(key, None)
            return self.start_session(row["id"], ip, ua, hours, how)
        self._fails.pop(key, None)
        return self.start_session(row["id"], ip, ua, hours)

    def _code(self, row, code: str, ip: str) -> Optional[str]:
        """2.58: check a code – wrong codes count per account; at the limit codes pause and the user gets a security mail."""
        from .mfa import MFAError
        try:
            how = self.mfa.check_code(row["id"], code)
        except MFAError as e:
            raise AuthError(str(e))
        if not how:
            self.audit("login_2fa_failed", row["username"], "", ip)
            if self.mfa.code_failed(row["id"]):
                self.audit("login_2fa_locked", row["username"], "10 wrong codes in 15 min", ip)
                self.notify(row["id"], "code_lock", ip)
        return how

    def notify(self, uid: int, event: str, detail: str = "") -> None:
        """2.58: security mail to the user (app.py replaces it; nothing without N8 Mail)."""

    def second_factor(self, ticket: str, code: str, ip: str = "", ua: str = "") -> Dict[str, Any]:
        """2.57: second step of the login with the code of the authenticator app or a recovery code."""
        t = self.mfa.ticket_get(ticket)
        if not t:
            raise AuthError("The login has expired – please enter the password again.")
        how = self._code(self._get(t["uid"]), code, ip)
        if not how:
            self.mfa.ticket_fail(ticket)
            raise AuthError("Wrong code.")
        self.mfa.ticket_done(ticket)
        return self.start_session(t["uid"], ip, ua, t.get("hours") or 12, how)

    def start_session(self, uid: int, ip: str = "", ua: str = "", hours: float = 12, how: str = "") -> Dict[str, Any]:
        row = self._get(uid)
        if row["disabled"]:
            raise AuthError("This account is locked.")
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.db.x("INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip, user_agent) VALUES (?,?,?,?,?,?)",
                  (_th(token), row["id"], now, now + hours * 3600, ip, ua[:200]))
        self.db.x("UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"]))
        self.db.x("DELETE FROM sessions WHERE expires_at < ?", (now,))
        self.audit("login", row["username"], {"totp": "with authenticator app", "recovery": "with recovery code",
                                              "passkey": "with security key", "passkey_only": "with passkey",
                                              "emergency": "🆘 with the emergency access of the portal"}.get(how, ""), ip)
        return {"token": token, "user": self.public(row), "max_age": int(hours * 3600)}

    def session_user(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        rows = self.db.q("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.token_hash = ? AND s.expires_at > ? AND u.disabled = 0", (_th(token), time.time()))
        return self.public(rows[0]) if rows else None

    def logout(self, token: Optional[str]) -> None:
        if token:
            self.db.x("DELETE FROM sessions WHERE token_hash = ?", (_th(token),))

    def sessions(self) -> List[Dict[str, Any]]:
        rows = self.db.q("SELECT s.*, u.username, u.role FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.expires_at > ? ORDER BY s.created_at DESC", (time.time(),))
        return [{"id": r["token_hash"][:12], "username": r["username"], "created_at": r["created_at"],
                 "expires_at": r["expires_at"], "ip": r["ip"], "user_agent": r["user_agent"], "role": r["role"]} for r in rows]

    def revoke(self, short_id: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{12}", short_id or ""):
            raise AuthError("Unknown session.")
        self.db.x("DELETE FROM sessions WHERE substr(token_hash, 1, 12) = ?", (short_id,))

    # ------------------------------------------------------------ users
    def users(self) -> List[Dict[str, Any]]:
        return [self.public(r) for r in self.db.q("SELECT * FROM users ORDER BY CASE role WHEN 'superadmin' THEN 0 "
                                                  "WHEN 'admin' THEN 1 ELSE 2 END, username COLLATE NOCASE")]

    def _get(self, uid: int):
        rows = self.db.q("SELECT * FROM users WHERE id = ?", (uid,))
        if not rows:
            raise AuthError("Unknown user.")
        return rows[0]

    @staticmethod
    def _check(username: Optional[str] = None, password: Optional[str] = None, role: Optional[str] = None):
        if username is not None and not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", username):
            raise AuthError("Username: 3–32 characters, letters, digits, . _ -")
        if password is not None and len(password) < 10:
            raise AuthError("The password needs at least 10 characters.")
        if role is not None and role not in ROLES:
            raise AuthError("Unknown role.")

    def _admins_left(self, excluding: int) -> int:
        return len(self.db.q("SELECT id FROM users WHERE role='admin' AND disabled=0 AND id != ?", (excluding,)))

    @staticmethod
    def _may_manage(actor: Dict[str, Any], role: str) -> None:
        if actor["role"] not in ADMIN_ROLES:
            raise AuthError("Admins only.")
        if role == "superadmin":
            raise AuthError("The superadmin is set by the installation (n8m set-superadmin).")
        if role == "admin" and actor["role"] != "superadmin":
            raise AuthError("Only the superadmin manages admins.")

    def create(self, actor: Dict[str, Any], username: str, password: str, role: str = "user",
               display_name: str = "", ip: str = "") -> Dict[str, Any]:
        username = (username or "").strip()
        self._check(username, password, role)
        self._may_manage(actor, role)
        if self.db.q("SELECT 1 FROM users WHERE username = ?", (username,)):
            raise AuthError("This username already exists.")
        self.db.x("INSERT INTO users (username, password_hash, role, display_name, created_at) VALUES (?,?,?,?,?)",
                  (username, hash_password(password), role, (display_name or "")[:64], time.time()))
        self.audit("user_created", actor["username"], f"{username} ({role})", ip)
        row = self.db.q("SELECT * FROM users WHERE username = ?", (username,))[0]
        self._set_mail(row["id"], password)
        return self.public(row)

    def update(self, actor: Dict[str, Any], uid: int, changes: Dict[str, Any], ip: str = "") -> Dict[str, Any]:
        row = self._get(uid)
        if uid != actor["id"]:
            self._may_manage(actor, row["role"])
            if "role" in changes:
                self._may_manage(actor, changes["role"])
        elif "role" in changes and changes["role"] != row["role"]:
            raise AuthError("You cannot change your own role.")
        sets, args, notes = [], [], []
        if "username" in changes and changes["username"] != row["username"]:
            name = (changes["username"] or "").strip()
            self._check(username=name)
            if self.db.q("SELECT 1 FROM users WHERE username = ? AND id != ?", (name, uid)):
                raise AuthError("This username already exists.")
            sets.append("username = ?"); args.append(name); notes.append(f"renamed to {name}")
        if "display_name" in changes:
            sets.append("display_name = ?"); args.append((changes["display_name"] or "")[:64])
        if "role" in changes and changes["role"] != row["role"]:
            self._check(role=changes["role"])
            sets.append("role = ?"); args.append(changes["role"]); notes.append(f"role {changes['role']}")
        if "disabled" in changes:
            dis = bool(changes["disabled"])
            if dis and row["role"] == "superadmin":
                raise AuthError("The superadmin cannot be locked.")
            if dis and uid == actor["id"]:
                raise AuthError("You cannot lock yourself out.")
            sets.append("disabled = ?"); args.append(1 if dis else 0); notes.append("locked" if dis else "unlocked")
        if changes.get("password"):
            self._check(password=changes["password"])
            sets.append("password_hash = ?"); args.append(hash_password(changes["password"]))
            sets.append("default_pw = 0"); notes.append("new password")
        if sets:
            self.db.x(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", (*args, uid))
            if changes.get("password") or changes.get("disabled"):
                self.db.x("DELETE FROM sessions WHERE user_id = ?", (uid,))
            if changes.get("password"):
                self._set_mail(uid, changes["password"])
            elif "disabled" in changes or "username" in changes:
                self.mail_changed()
            self.audit("user_changed", actor["username"], f"{row['username']}: {', '.join(notes) or 'details'}", ip)
        return self.public(self._get(uid))

    def delete(self, actor: Dict[str, Any], uid: int, ip: str = "") -> None:
        row = self._get(uid)
        if uid == actor["id"]:
            raise AuthError("You cannot delete yourself.")
        self._may_manage(actor, row["role"])
        self.db.x("DELETE FROM users WHERE id = ?", (uid,))
        try:                                            # 2.52: the user's ActiveSync devices and their sync state go too
            from .eas import forget_user
            forget_user(self.db, row["username"])
        except Exception:  # noqa: BLE001
            pass
        self.audit("user_deleted", actor["username"], row["username"], ip)
        self.mail_changed()

    def change_own(self, user: Dict[str, Any], old: str, new: str, new_username: str = "", ip: str = "") -> Dict[str, Any]:
        row = self._get(user["id"])
        if not verify_password(old or "", row["password_hash"]):
            raise AuthError("The current password is wrong.")
        changes: Dict[str, Any] = {"password": new}
        if new_username and new_username != row["username"]:
            changes["username"] = new_username
        self._check(password=new)
        out = self.update(user, user["id"], changes, ip)
        self.audit("password_changed", out["username"], "", ip)
        return out

    def reset(self, username: str, password: str) -> None:
        """CLI: set a password (and unlock) without the old one."""
        self._check(password=password)
        rows = self.db.q("SELECT id FROM users WHERE username = ?", (username,))
        if rows:
            self.db.x("UPDATE users SET password_hash=?, disabled=0, default_pw=0 WHERE id=?",
                      (hash_password(password), rows[0]["id"]))
            self._set_mail(rows[0]["id"], password)
        else:
            raise AuthError(f"Unknown user {username}. The superadmin is created with set-superadmin.")
        self.db.x("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE username = ?)", (username,))
        self.audit("password_reset_cli", username)
