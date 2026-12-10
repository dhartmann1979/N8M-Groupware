"""🔐 OAuth 2.0 / 2.1 for N8 Mail (2.57) – mail programs and apps log in with a token instead of the password.

Like the OAuth of the authoring system (mcpauth.py), but for every user and for the mailbox:

* RFC 8414 metadata        /.well-known/oauth-authorization-server/oauth/mail   (issuer ``https://<host>/oauth/mail``)
* RFC 7591 registration    POST /oauth/mail/register   – public clients (PKCE), return to the own computer (loopback),
                           to an app (private scheme ``com.example.app:/…``, RFC 8252) or to an https address
* built-in client          ``n8mail`` – for programs where only the client id can be entered (loopback / app scheme)
* authorization code+PKCE  GET/POST /oauth/mail/authorize – the user logs in (with 2FA or passkey) and allows it
* token endpoint           POST /oauth/mail/token  – code exchange and refresh (rotating, reuse = connection ended)
* RFC 7009 revocation      POST /oauth/mail/revoke
* RFC 7662 introspection   only from this machine – Dovecot asks it for IMAP/SMTP (XOAUTH2, OAUTHBEARER)

Where the token works: IMAP and SMTP (SASL XOAUTH2 / OAUTHBEARER via Dovecot), ActiveSync, EWS, CalDAV/CardDAV and
Autodiscover (``Authorization: Bearer``) and the webmail API (/api/mail/…). Every connection is a *grant* the user sees under
🛡️ Security & login and can end there; tokens: access 1 hour, refresh as long as the grant (30/90/365 days).
"""
from __future__ import annotations

import html
import json
import re
import secrets
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlsplit

from .oauthbase import LOOPBACK, OAuthError, _h, _pkce, page

ACCESS_PREFIX, REFRESH_PREFIX = "n8mat_", "n8mrt_"
ACCESS_TTL, CODE_TTL = 3600, 120
DAYS = (30, 90, 365)
MAX_CLIENTS, MAX_GRANTS = 300, 50
SCOPES = ("mail",)
IGNORED_SCOPES = ("openid", "email", "profile", "offline_access")
BUILTIN = "n8mail"
PRIVATE_SCHEME = re.compile(r"^(?!(?:javascript|data|file|vbscript|about|blob|http|https|ftp|ws|wss|mailto):)"
                            r"[a-z][a-z0-9+.-]*\.[a-z0-9+.-]+:/[A-Za-z0-9._~/?=&%:@!$'()*+,;-]*$")
HTTPS = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/?=&%:@!$'()*+,;-]*)?$")
PROTOS = ("imap", "smtp", "activesync", "ews", "dav", "webmail", "autodiscover")


def issuer(base: str) -> str:
    return f"{base}/oauth/mail"


def server_metadata(base: str) -> Dict[str, Any]:
    iss = issuer(base)
    return {"issuer": iss, "authorization_endpoint": f"{iss}/authorize", "token_endpoint": f"{iss}/token",
            "registration_endpoint": f"{iss}/register", "revocation_endpoint": f"{iss}/revoke",
            "response_types_supported": ["code"], "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"], "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(SCOPES) + list(IGNORED_SCOPES),
            "service_documentation": "https://github.com/dhartmann1979/n8m-groupware/blob/main/docs/de/handbuch.md"}


# ---------------------------------------------------------------- clients
def redirect_ok(uri: str) -> bool:
    return bool(LOOPBACK.match(uri or "") or PRIVATE_SCHEME.match(uri or "") or HTTPS.match(uri or ""))


def _same_redirect(given: str, registered: List[str]) -> bool:
    if given in registered:
        return True
    if not LOOPBACK.match(given or ""):
        return False
    strip = lambda u: re.sub(r"^(http://[^/:]+|http://\[::1\])(:\d+)?", r"\1", u)    # loopback: any port (RFC 8252 7.3)
    return any(LOOPBACK.match(r) and strip(r) == strip(given) for r in registered)


def register(db, b: Dict[str, Any], ip: str) -> Dict[str, Any]:
    uris = b.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > 5 or not all(isinstance(u, str) and len(u) < 400 for u in uris):
        raise OAuthError("invalid_redirect_uri", "redirect_uris: 1 to 5 addresses")
    bad = [u for u in uris if not redirect_ok(u)]
    if bad:
        raise OAuthError("invalid_redirect_uri", "Allowed: http://127.0.0.1 / localhost (any port), an app scheme with a dot "
                                                 "(com.example.app:/callback) or https://.")
    if str(b.get("token_endpoint_auth_method") or "none") != "none":
        raise OAuthError("invalid_client_metadata", "Only public clients (token_endpoint_auth_method=none, PKCE).")
    for g in b.get("grant_types") or ["authorization_code"]:
        if g not in ("authorization_code", "refresh_token"):
            raise OAuthError("invalid_client_metadata", f"grant type {g} not supported")
    if db.q("SELECT COUNT(*) n FROM mail_oauth_clients")[0]["n"] >= MAX_CLIENTS:
        db.x("DELETE FROM mail_oauth_clients WHERE id IN (SELECT id FROM mail_oauth_clients WHERE id NOT IN "
             "(SELECT DISTINCT client_id FROM mail_oauth_grants) ORDER BY COALESCE(last_used, created_at) LIMIT 20)")
        if db.q("SELECT COUNT(*) n FROM mail_oauth_clients")[0]["n"] >= MAX_CLIENTS:
            raise OAuthError("temporarily_unavailable", "Too many registered programs.", 503)
    cid = "n8mc_" + secrets.token_urlsafe(18)
    name = re.sub(r"[\x00-\x1f<>]", "", str(b.get("client_name") or "Mail program"))[:60] or "Mail program"
    now = time.time()
    db.x("INSERT INTO mail_oauth_clients (id, name, redirect_uris, created_at, created_ip) VALUES (?,?,?,?,?)",
         (cid, name, json.dumps(uris), now, ip[:60]))
    return {"client_id": cid, "client_id_issued_at": int(now), "client_name": name, "redirect_uris": uris,
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none"}


def client(db, cid: str) -> Optional[Dict[str, Any]]:
    cid = str(cid or "")[:80]
    if cid == BUILTIN:
        return {"id": BUILTIN, "name": "Mail program", "redirect_uris": [], "builtin": True}
    r = db.q("SELECT * FROM mail_oauth_clients WHERE id = ?", (cid,))
    if not r:
        return None
    d = dict(r[0])
    d["redirect_uris"] = json.loads(d["redirect_uris"] or "[]")
    return d


def check_request(db, q: Dict[str, str]) -> Dict[str, Any]:
    c = client(db, q.get("client_id", ""))
    if not c:
        raise OAuthError("invalid_client", "Unknown program (client_id) – register it again.")
    ru = q.get("redirect_uri") or (c["redirect_uris"][0] if len(c["redirect_uris"]) == 1 else "")
    if c.get("builtin"):
        if not (LOOPBACK.match(ru or "") or PRIVATE_SCHEME.match(ru or "")):
            raise OAuthError("invalid_request", "The built-in client returns only to this computer (http://127.0.0.1:PORT) or an app.")
    elif not ru or not _same_redirect(ru, c["redirect_uris"]):
        raise OAuthError("invalid_request", "This return address is not registered for the program.")
    req = {"client_id": c["id"], "client_name": c["name"], "redirect_uri": ru, "state": q.get("state", "")[:500],
           "login_hint": re.sub(r"[^A-Za-z0-9.@_+\\-]", "", q.get("login_hint", ""))[:120]}
    if q.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "Only response_type=code.", 302)
    ch, meth = q.get("code_challenge", ""), q.get("code_challenge_method", "")
    if meth != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", ch):
        raise OAuthError("invalid_request", "PKCE with S256 is required.", 302)
    asked = [s for s in re.split(r"\s+", q.get("scope", "").strip()) if s]
    unknown = [s for s in asked if s not in SCOPES and s not in IGNORED_SCOPES]
    if unknown:
        raise OAuthError("invalid_scope", f"Unknown scope {unknown[0]} – N8 Mail knows: mail", 302)
    req.update({"code_challenge": ch, "scopes": ["mail"]})
    return req


def error_redirect(req: Dict[str, Any], err: str, desc: str, iss: str) -> str:
    p = {"error": err, "error_description": desc, "iss": iss}
    if req.get("state"):
        p["state"] = req["state"]
    return req["redirect_uri"] + ("&" if "?" in req["redirect_uri"] else "?") + urlencode(p)


def issue_code(db, req: Dict[str, Any], uid: int, days: int, iss: str) -> str:
    days = days if days in DAYS else 365
    code = secrets.token_urlsafe(32)
    now = time.time()
    db.x("INSERT INTO mail_oauth_tokens (hash, kind, client_id, data, created_at, expires_at) VALUES (?,?,?,?,?,?)",
         (_h(code), "code", req["client_id"], json.dumps({"redirect_uri": req["redirect_uri"], "challenge": req["code_challenge"],
          "scopes": req["scopes"], "uid": uid, "days": days, "client_name": req["client_name"]}), now, now + CODE_TTL))
    db.x("DELETE FROM mail_oauth_tokens WHERE expires_at < ?", (now - 86400,))
    p = {"code": code, "iss": iss}
    if req.get("state"):
        p["state"] = req["state"]
    return req["redirect_uri"] + ("&" if "?" in req["redirect_uri"] else "?") + urlencode(p)


def _tokens(db, grant_id: int, client_id: str, scopes: List[str], expires: float) -> Dict[str, Any]:
    now = time.time()
    at, rt = ACCESS_PREFIX + secrets.token_urlsafe(32), REFRESH_PREFIX + secrets.token_urlsafe(32)
    db.x("INSERT INTO mail_oauth_tokens (hash, kind, grant_id, client_id, created_at, expires_at) VALUES (?,?,?,?,?,?)",
         (_h(at), "access", grant_id, client_id, now, min(now + ACCESS_TTL, expires)))
    db.x("INSERT INTO mail_oauth_tokens (hash, kind, grant_id, client_id, created_at, expires_at) VALUES (?,?,?,?,?,?)",
         (_h(rt), "refresh", grant_id, client_id, now, expires))
    if client_id != BUILTIN:
        db.x("UPDATE mail_oauth_clients SET last_used = ? WHERE id = ?", (now, client_id))
    return {"access_token": at, "token_type": "Bearer", "expires_in": int(min(ACCESS_TTL, expires - now)),
            "refresh_token": rt, "scope": " ".join(scopes)}


def _user_ok(db, uid: int) -> bool:
    r = db.q("SELECT disabled FROM users WHERE id = ?", (uid,))
    return bool(r) and not r[0]["disabled"]


def token(db, f: Dict[str, str]) -> Dict[str, Any]:
    gt, now = f.get("grant_type", ""), time.time()
    cid = f.get("client_id", "")
    if gt == "authorization_code":
        r = db.q("SELECT * FROM mail_oauth_tokens WHERE hash = ? AND kind = 'code'", (_h(f.get("code", "")),))
        if not r:
            raise OAuthError("invalid_grant", "Unknown code.")
        row, d = r[0], json.loads(r[0]["data"])
        if row["used"] or not db.x("UPDATE mail_oauth_tokens SET used = 1 WHERE hash = ? AND used = 0", (row["hash"],)).rowcount:
            if row["grant_id"]:                                 # 2.58: atomic – two parallel requests never both get tokens
                revoke_grant(db, row["grant_id"])
            raise OAuthError("invalid_grant", "Code already used.")
        if row["expires_at"] < now:
            raise OAuthError("invalid_grant", "Code expired.")
        if cid and cid != row["client_id"]:
            raise OAuthError("invalid_grant", "Code belongs to another program.")
        if f.get("redirect_uri", d["redirect_uri"]) != d["redirect_uri"]:
            raise OAuthError("invalid_grant", "redirect_uri does not match.")
        if not _pkce(f.get("code_verifier", ""), d["challenge"]):
            raise OAuthError("invalid_grant", "PKCE check failed.")
        if not _user_ok(db, d["uid"]):
            raise OAuthError("invalid_grant", "The account is locked.")
        n = db.q("SELECT COUNT(*) n FROM mail_oauth_grants WHERE user_id = ?", (d["uid"],))[0]["n"]
        if n >= MAX_GRANTS:                                    # the oldest unused connection makes room
            old = db.q("SELECT id FROM mail_oauth_grants WHERE user_id = ? ORDER BY COALESCE(last_used, created_at) LIMIT 1", (d["uid"],))
            revoke_grant(db, old[0]["id"])
        expires = now + d["days"] * 86400
        cur = db.x("INSERT INTO mail_oauth_grants (user_id, client_id, scopes, created_at, expires_at) VALUES (?,?,?,?,?)",
                   (d["uid"], row["client_id"], " ".join(d["scopes"]), now, expires))
        db.x("UPDATE mail_oauth_tokens SET grant_id = ? WHERE hash = ?", (cur.lastrowid, row["hash"]))
        return _tokens(db, cur.lastrowid, row["client_id"], d["scopes"], expires)
    if gt == "refresh_token":
        r = db.q("SELECT * FROM mail_oauth_tokens WHERE hash = ? AND kind = 'refresh'", (_h(f.get("refresh_token", "")),))
        if not r:
            raise OAuthError("invalid_grant", "Unknown refresh token.")
        row = r[0]
        if row["used"] or not db.x("UPDATE mail_oauth_tokens SET used = 1 WHERE hash = ? AND used = 0", (row["hash"],)).rowcount:
            revoke_grant(db, row["grant_id"])
            raise OAuthError("invalid_grant", "Refresh token already used – the connection was ended for safety.")
        if cid and cid != row["client_id"]:
            raise OAuthError("invalid_grant", "Refresh token belongs to another program.")
        g = db.q("SELECT * FROM mail_oauth_grants WHERE id = ?", (row["grant_id"],))
        if not g or row["expires_at"] < now or g[0]["expires_at"] < now or not _user_ok(db, g[0]["user_id"]):
            raise OAuthError("invalid_grant", "Connection ended or expired – please log in again.")
        db.x("DELETE FROM mail_oauth_tokens WHERE grant_id = ? AND kind = 'access' AND expires_at < ?", (row["grant_id"], now))
        db.x("DELETE FROM mail_oauth_tokens WHERE grant_id = ? AND kind = 'refresh' AND used = 1 AND created_at < ?",
             (row["grant_id"], now - 7 * 86400))
        return _tokens(db, row["grant_id"], row["client_id"], g[0]["scopes"].split(), g[0]["expires_at"])
    raise OAuthError("unsupported_grant_type", "Only authorization_code and refresh_token.")


def revoke_grant(db, grant_id: Optional[int]) -> None:
    if grant_id:
        db.x("DELETE FROM mail_oauth_tokens WHERE grant_id = ?", (grant_id,))
        db.x("DELETE FROM mail_oauth_grants WHERE id = ?", (grant_id,))


def revoke_token(db, tok: str) -> None:
    r = db.q("SELECT grant_id FROM mail_oauth_tokens WHERE hash = ? AND kind IN ('access', 'refresh')", (_h(tok or ""),))
    if r:
        revoke_grant(db, r[0]["grant_id"])


def access_user(db, tok: str, proto: str = "") -> Optional[Dict[str, Any]]:
    """Valid access token → {"uid", "username", "grant_id", "client_id", "exp"}; else None."""
    tok = str(tok or "").strip()
    if not tok.startswith(ACCESS_PREFIX) or len(tok) > 120:
        return None
    r = db.q("SELECT grant_id, client_id, expires_at FROM mail_oauth_tokens WHERE hash = ? AND kind = 'access'", (_h(tok),))
    if not r or r[0]["expires_at"] < time.time():
        return None
    g = db.q("SELECT g.*, u.username, u.disabled FROM mail_oauth_grants g JOIN users u ON u.id = g.user_id WHERE g.id = ?",
             (r[0]["grant_id"],))
    if not g or g[0]["disabled"] or g[0]["expires_at"] < time.time() or "mail" not in g[0]["scopes"].split():
        return None
    now = time.time()
    if not g[0]["last_used"] or now - g[0]["last_used"] > 300 or (proto and proto != g[0]["last_proto"]):
        db.x("UPDATE mail_oauth_grants SET last_used = ?, last_proto = ? WHERE id = ?", (now, proto[:20], g[0]["id"]))
    return {"uid": g[0]["user_id"], "username": g[0]["username"], "grant_id": g[0]["id"], "client_id": r[0]["client_id"],
            "exp": int(r[0]["expires_at"])}


def grants(db, uid: int) -> List[Dict[str, Any]]:
    out = []
    for g in db.q("SELECT * FROM mail_oauth_grants WHERE user_id = ? ORDER BY created_at DESC", (uid,)):
        c = client(db, g["client_id"]) or {"name": "?", "redirect_uris": []}
        out.append({"id": g["id"], "client": c["name"], "client_id": g["client_id"], "created_at": g["created_at"],
                    "expires_at": g["expires_at"], "last_used": g["last_used"], "last_proto": g["last_proto"]})
    return out


def revoke_user_all(db, uid: int) -> int:
    """2.58: end every OAuth connection of a user (admin reset after a lost phone)."""
    ids = [g["id"] for g in db.q("SELECT id FROM mail_oauth_grants WHERE user_id = ?", (uid,))]
    for gid in ids:
        revoke_grant(db, gid)
    return len(ids)


def revoke_user_grant(db, uid: int, gid: int) -> bool:
    if not db.q("SELECT 1 FROM mail_oauth_grants WHERE id = ? AND user_id = ?", (gid, uid)):
        return False
    revoke_grant(db, gid)
    return True


def cleanup(db) -> int:
    now = time.time()
    n = db.x("DELETE FROM mail_oauth_tokens WHERE expires_at < ?", (now - 86400,)).rowcount
    for g in db.q("SELECT id FROM mail_oauth_grants WHERE expires_at < ?", (now,)):
        revoke_grant(db, g["id"])
    return n


# ---------------------------------------------------------------- the consent page
def consent(req: Dict[str, Any], rid: str, csrf: str, iss: str, user: Optional[Dict[str, Any]], address: str,
            error: str = "", need_code: bool = False) -> str:
    e = html.escape
    ru = req["redirect_uri"]
    local = bool(LOOPBACK.match(ru))
    target = "einem Programm auf diesem Computer" if local else (
        f'<span class="host">{e(urlsplit(ru).hostname or "?")}</span>' if ru.startswith("https://") else
        f'der App <span class="host">{e(ru.split(":", 1)[0])}</span>')
    if user:
        login = f'<div class="who">Angemeldet als <b>{e(user.get("display_name") or user["username"])}</b> · {e(address)}</div>'
    else:
        login = (f'<h2>Anmelden</h2><div class="row"><input type="text" name="username" autocomplete="username" '
                 f'placeholder="Benutzername oder Mailadresse" value="{e(req.get("login_hint", ""))}" required>'
                 '<input type="password" name="password" autocomplete="current-password" placeholder="Passwort" required>'
                 f'<input type="text" name="code" inputmode="numeric" autocomplete="one-time-code" placeholder="'
                 f'{"Code der Authenticator-App oder Wiederherstellungscode" if need_code else "2FA-Code (nur wenn eingerichtet)"}"'
                 f'{" required autofocus" if need_code else ""}></div>'
                 '<div class="sub">… oder ohne Passwort: <button type="button" id="pkBtn" class="pk">🔑 Mit Passkey anmelden</button></div>'
                 '<div class="err" id="pkErr" hidden></div>')
    body = f"""<div class="head"><img src="/static/n8logos/icons/mail/apple-touch-icon.png" alt=""><div><h1>Zugriff auf N8 Mail erlauben?</h1>
<div class="sub">{e(iss)}</div></div></div>
{f'<div class="err">{e(error)}</div>' if error else ''}
<div class="who"><b>{e(req['client_name'])}</b> möchte E-Mails, Kalender und Kontakte deines Postfachs lesen und senden
(IMAP, SMTP, ActiveSync, EWS, CalDAV/CardDAV). Danach geht es zurück zu {target}.</div>
{'<div class="warn">⚠️ Erlaube das nur, wenn du das Mailprogramm gerade selbst eingerichtet hast.</div>' if not local else ''}
<form method="post" action="/oauth/mail/authorize" autocomplete="off">
<input type="hidden" name="rid" value="{e(rid)}"><input type="hidden" name="csrf" value="{e(csrf)}">
{login}
<h2>Gültig</h2><select name="days">{''.join(f'<option value="{d}"{" selected" if d == 365 else ""}>{d} Tage</option>' for d in DAYS)}</select>
<div class="btns"><button type="submit" name="action" value="deny" formnovalidate>Ablehnen</button>
<button class="go" type="submit" name="action" value="allow">✅ Erlauben</button></div>
</form>
<div class="foot">Das Programm bekommt <b>nie dein Passwort</b>, nur einen Schlüssel für dein Postfach. Du siehst jede Verbindung im Benutzermenü unter
🛡️ Sicherheit &amp; Anmeldung und kannst sie dort jederzeit beenden. Mit Zwei-Faktor-Anmeldung ist OAuth der sichere Weg für Mailprogramme.</div>
<script src="/static/n8-auth.js"></script><script src="/static/oauth-mail.js"></script>"""
    return page("N8 Mail – Zugriff erlauben", body)


def message(title: str, text: str) -> str:
    return page(title, f'<div class="head"><img src="/static/n8logos/icons/mail/apple-touch-icon.png" alt=""><div><h1>{html.escape(title)}</h1>'
                       f'</div></div><p>{html.escape(text)}</p>')
