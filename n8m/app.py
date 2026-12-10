"""
N8M-Groupware – mail, calendar and contacts of Die N8schicht as a server of its own (FastAPI + asyncio).

Postfix, Dovecot and Rspamd are set up by the root helper ``mailctl.py``; calendars and address books come from Radicale
(CalDAV/CardDAV, ``dav.py``), phones sync with Exchange ActiveSync (``eas.py``), Outlook for Mac and MailCraft with EWS
(``ews.py``); the web client N8M looks like Outlook on the web. Users, settings and everything else live in SQLite
(encrypted with N8 DB-Crypt).

Taken out of the ADN-FRN-Server (adn-frn-server 2.79.0) – the same code, now installable on its own.

Environment:
  N8M_DATA      data directory (SQLite database, Radicale store); default <repo>/data
  N8M_BIND      web listen address, default 0.0.0.0
  N8M_PORT      web port (HTTP), default 8090
  N8M_DEMO      1 = demo mode (made-up mailboxes, nothing is changed on the system)
  N8M_MAILAUTH_PORT  port of the Dovecot OAuth introspection on 127.0.0.1, default 8024
"""
from __future__ import annotations

import asyncio
from collections import deque
import random
import contextlib
import hashlib
import json
import logging
import os
import re
import socket
import secrets
import sys
import threading
import time
import base64
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import n8_security as _sec
from .n8_admin import N8Admin, own_unit
from . import backup as fbackup
from . import mailcfg, mailrules
from . import webmail as fwebmail
from . import n8_dbcrypt
from . import n8_dbmaint as fdbmaint
from . import htmlsafe
from . import dav as fdav
from . import mailshare
from . import eas as feas
from . import autodiscover as fad
from . import ews as fews
from . import oauthbase as foauth
from . import mfa as fmfa
from . import mailoauth as fmoauth
from . import n8_emergency, n8feed, n8_ticker
from . import portalimport
from . import __version__, updater
from .auth import ADMIN_ROLES, Auth, AuthError
from .db import DB
from .settings import Settings, SettingsError
from .system import System

log = logging.getLogger("n8m")
ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
DATA = Path(os.environ.get("N8M_DATA", ROOT / "data"))
DEMO = os.environ.get("N8M_DEMO", "") not in ("", "0")
COOKIE = "n8m_session"
NAME_RE = re.compile(r"[^<>\r\n,]{1,40}")
EMAIL_RE = re.compile(r"[^@\s<>,]+@[^@\s<>,]+")


class Ctx:
    def __init__(self):
        DATA.mkdir(parents=True, exist_ok=True)
        # 🔐 N8 DB-Crypt: with a key file (.dbkey) the database is a SQLCipher file (encrypted); new installations start so
        self.db = DB(DATA / "n8m.db", n8_dbcrypt.load_key(DATA))
        self.auth = Auth(self.db)
        self.auth.resolve = lambda n: mailcfg.login_user(self.db, self.settings.all(), n)   # login with the mail address
        self.auth.notify = lambda uid, ev, d="": _sec_notify(uid, ev, ip=d)                # security mails
        self.settings = Settings(self.db)
        self.system = System(demo=DEMO)
        self.n8 = N8Admin(DATA, demo=DEMO)      # services, permissions, „Update now“ through scripts/n8-admin.sh
        if DEMO and not (DATA / "n8-admin.json").exists():   # demo: what scripts/n8-admin.sh sudo-setup would write
            all5 = ["start", "stop", "restart", "enable", "disable"]
            (DATA / "n8-admin.json").write_text(json.dumps({"version": 1, "name": "N8M-Groupware", "id": "n8m", "systemctl": "/usr/bin/systemctl",
                "self": str(ROOT / "scripts" / "n8-admin.sh"), "update_unit": "n8m-update.service", "request": str(DATA / "update.request"),
                "log": str(DATA / "update.log"), "result": str(DATA / "update.result"), "units": [
                    {"unit": "n8m.service", "label": "N8M-Groupware", "actions": all5},
                    {"unit": "postfix.service", "label": "Postfix (SMTP)", "actions": all5},
                    {"unit": "dovecot.service", "label": "Dovecot (IMAP)", "actions": all5},
                    {"unit": "rspamd.service", "label": "Rspamd (Spam)", "actions": all5},
                    {"unit": "n8m-update.path", "label": "Update-Auslöser („Update jetzt“)", "actions": all5}]}), "utf-8")
        self.restart_needed = False
        self.dashboard_restart_needed = False
        self.tasks: List[asyncio.Task] = []


# 🛡️ 2.79: scripts only from our own files – no inline <script>, no onclick= (static/act.js hands clicks out instead);
# n8_security.py stays the same in every N8 system, the stricter rule is passed with csp=
CSP = _sec.CSP.replace("script-src 'self' 'unsafe-inline'", "script-src 'self'")

ctx: Optional[Ctx] = None
app = FastAPI(title="n8m", **{"docs_url": None, "redoc_url": None, "openapi_url": None, **_sec.FASTAPI_KWARGS})
app.add_middleware(GZipMiddleware, minimum_size=800)
# N8 Guard: request budget per IP (flooding), websocket limit, body size – the same in every N8 system
from .n8_guard import Guard, LoginGuard  # noqa: E402
# 🛡️ 2.79: max_body 8 MB für alles – größer nur, wo es nötig ist (Mail mit Anhängen, DAV, ActiveSync/EWS, MCP, Downloads,
# Wiederherstellen; die Präfixe gelten ohne Rücksicht auf Groß-/Kleinschreibung, N8 Guard 1.2.1)
MAX_BODY = 8 * 1024 * 1024
BIG_BODIES = (("/api/mail/", 64 * 1024 * 1024), ("/dav", 64 * 1024 * 1024), ("/microsoft-server-activesync", 64 * 1024 * 1024),
              ("/ews/", 64 * 1024 * 1024), ("/api/admin/restore/upload", 4 * 1024 ** 3), ("/api/admin/portal-import", 4 * 1024 ** 3))
app.add_middleware(Guard, api_per_min=1200, page_per_min=600, auth_per_min=30, max_body=MAX_BODY, big=BIG_BODIES)
LOGIN_GUARD = LoginGuard()


class HTTPError(Exception):
    def __init__(self, status: int, msg: str):
        self.status, self.msg = status, msg


@app.exception_handler(HTTPError)
async def _http_error(request: Request, exc: HTTPError):
    return JSONResponse({"error": exc.msg}, status_code=exc.status)


@app.exception_handler(AuthError)
async def _auth_error(request: Request, exc: AuthError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(SettingsError)
async def _settings_error(request: Request, exc: SettingsError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.middleware("http")
async def _mw(request: Request, call_next):
    low = request.url.path.lower()
    if low.startswith("/ews/"):                       # 2.56: EWS – /EWS/Exchange.asmx in any case
        request.scope["path"] = low
    if low == "/microsoft-server-activesync" or low.startswith("/autodiscover/"):   # 2.52: clients write these paths in any case
        request.scope["path"] = low if low.startswith("/microsoft") else "/autodiscover/" + request.url.path[len("/autodiscover/"):].split("/", 1)[0].lower() + \
            ("/" + request.url.path[len("/autodiscover/"):].split("/", 1)[1] if "/" in request.url.path[len("/autodiscover/"):] else "")
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE") \
            and request.headers.get("x-n8") != "1":
        return JSONResponse({"error": "Missing X-N8 header."}, status_code=403)
    resp = await call_next(request)
    if resp.status_code == 401 and str(resp.headers.get("www-authenticate", "")).startswith('Basic realm="N8 Mail') \
            and ctx is not None and ctx.settings.get("mail.oauth"):
        resp.headers.append("WWW-Authenticate", 'Bearer realm="N8 Mail"')      # 🔐 2.57: OAuth works there too
    _sec.headers(resp, https=_sec.is_https(request), csp=CSP)
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "public, max-age=604800, immutable" if request.url.query else "public, max-age=3600"
    return resp


# ---------------------------------------------------------------- helpers
def ip_of(conn) -> str:
    return conn.client.host if conn.client else ""


def user_of(conn) -> Optional[Dict[str, Any]]:
    u = ctx.auth.session_user(conn.cookies.get(COOKIE))
    if u is None and conn.url.path.startswith("/api/mail/"):      # 🔐 2.57: apps use the webmail API with an OAuth token
        h = conn.headers.get("authorization", "")
        if h[:7].lower() == "bearer " and ctx.settings.get("mail.oauth"):
            a = fmoauth.access_user(ctx.db, h[7:].strip(), "webmail")
            rows = ctx.db.q("SELECT * FROM users WHERE id = ?", (a["uid"],)) if a else []
            if rows and not rows[0]["disabled"]:
                return ctx.auth.public(rows[0])
    return u


def need_human_admin(request: Request) -> Dict[str, Any]:
    return need_admin(request)


def is_admin(u) -> bool:
    return bool(u) and u["role"] in ADMIN_ROLES


def need_admin(request: Request) -> Dict[str, Any]:
    u = user_of(request)
    if not u:
        raise HTTPError(401, "Please log in.")
    if not is_admin(u):
        raise HTTPError(403, "Admins only.")
    if _mfa_missing(u):                                 # 🛡️ 2.58: two-factor login required for admins
        raise HTTPError(403, "Two-factor login is required for admins – please set it up under 🛡️ Security & login.")
    return u


def _mfa_missing(u) -> bool:
    """2.58: the rule *Two-factor login required* applies to this user and the account has no second factor yet."""
    pol = ctx.settings.get("auth.mfa_required") if ctx is not None else "off"
    if not u or pol not in ("admins", "all") or (pol == "admins" and u.get("role") not in ADMIN_ROLES):
        return False
    if _em_account(u):                                  # 🆘 the emergency access of the portal has no second factor – on purpose
        return False
    return not ctx.auth.mfa.active(u["id"])


JSON_MAX = 4 * 1024 * 1024                            # 🛡️ 2.79: JSON wird beim Lesen begrenzt …
JSON_BIG = (("/api/mail/", 64 * 1024 * 1024),)       # … größer nur für Mail (Anhänge als base64)


def json_limit(path: str) -> int:
    for prefix, n in JSON_BIG:
        if path.startswith(prefix):
            return n
    return JSON_MAX


async def body(request: Request) -> Dict[str, Any]:
    """The JSON object of a request – read piece by piece and cut off at ``json_limit`` (413), so a huge body is never
    held in memory as a whole (2.79)."""
    limit, parts, size = json_limit(request.url.path), [], 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise HTTPError(413, "Request too large.")
            parts.append(chunk)
    except HTTPError:
        raise
    except Exception:
        raise HTTPError(400, "Invalid request.")
    data = b"".join(parts)
    request._body = data                               # a second read (request.body()) gets the same bytes
    try:
        b = json.loads(data or b"null")
    except Exception:
        raise HTTPError(400, "Invalid request.")
    if not isinstance(b, dict):
        raise HTTPError(400, "Invalid request.")
    return b


WS_SEND_TIMEOUT = 5.0


def portal_url() -> str:
    """📰 The N8-Portal for the app menu of N8M: the address the portal sent along with the live box (system "frn"), else the
    source of Impressum/Datenschutz when it is the portal. Empty without a portal."""
    try:
        for x in (json.loads(ctx.db.kv_get("n8.links") or "{}").get("links") or []):
            if x.get("system") == "frn" and str(x.get("url") or "").startswith(("https://", "http://")):
                return str(x["url"])
    except (ValueError, AttributeError):
        pass
    try:
        st = LEGAL.sync_state() or {}
    except Exception:  # noqa: BLE001
        st = {}
    url = str(st.get("url") or "")
    return url if url.startswith("https://") and st.get("mode") != "local" and not st.get("self") else ""


def info_for(u, host: str = "") -> Dict[str, Any]:
    s = ctx.settings.all()
    return {"title": s["dashboard.title"], "subtitle": s["dashboard.subtitle"], "version": __version__, "demo": DEMO,
            "product": "N8M-Groupware", "setup_needed": not ctx.auth.has_superadmin(), "portal_url": portal_url(),
            "mail": ({"webmail": True, "address": _mail_address(u)} if u and s["mail.enabled"] and mailcfg.domains(s) and _mail_address(u) else None)}


# ---------------------------------------------------------------- pages & public API
def _page(name: str) -> Response:
    html = (STATIC / name).read_text(encoding="utf-8").replace("{{V}}", __version__)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- domains and what they show (2.26)
HOST_TARGETS = [("n8m", "✉️ N8M (Web-Client)"), ("admin", "⚙️ Admin-Center")]
_HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def web_hosts(s: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str]]:
    """Every domain of N8M-Groupware with its target ("n8m" or "admin"); the certificate's main name comes first."""
    s = s or ctx.settings.all()
    out: List[Tuple[str, str]] = []
    for line in str(s.get("web.hosts") or "").splitlines():
        d, _, t = line.strip().partition("=")
        d, t = d.strip().lower().rstrip("."), t.strip()
        if _HOST_RE.fullmatch(d) and t in dict(HOST_TARGETS) and d not in dict(out):
            out.append((d, t))
    main = str(s.get("https.domain") or "").strip().lower()
    if main and main not in dict(out):
        out.insert(0, (main, "n8m"))
    elif main:
        out.sort(key=lambda x: x[0] != main)
    return out


def _hosts_changes(hosts: List[Tuple[str, str]]) -> Dict[str, Any]:
    return {"web.hosts": "\n".join(f"{d}={t}" for d, t in hosts)}


def auto_target(host: str) -> Optional[str]:
    """What a name shows by its form – admin.… the admin center, everything else the web client."""
    h = (host or "").split(":")[0].strip().lower().rstrip(".")
    if not _HOST_RE.fullmatch(h):
        return None                                      # IP address, localhost …
    return "admin" if h.split(".")[0] in ("admin", "verwaltung") else "n8m"


def host_target(host: str, s: Optional[Dict[str, Any]] = None) -> str:
    """What / shows on this host: its own setting (🔒 Domains & HTTPS), else by its form, else the web client."""
    s = s or ctx.settings.all()
    h = (host or "").split(":")[0].strip().lower().rstrip(".")
    return dict(web_hosts(s)).get(h) or auto_target(h) or "n8m"


def _url_of(d: str) -> str:
    s = ctx.settings.all()
    if s.get("https.enabled"):
        port = "" if int(s.get("https.port") or 443) == 443 else f":{s['https.port']}"
        return f"https://{d}{port}/"
    return f"http://{d}/"


@app.get("/")
async def index(request: Request):
    # every domain shows what it is set to under 🌐 Netz, Ports & Domains → 🔒 Domains & HTTPS (Live dashboard or 📰 portal);
    # 2.34: otherwise www.… the portal, frn…. the live dashboard, everything else the start page (default: 📰 portal)
    if not ctx.auth.has_superadmin() or host_target(request.headers.get("host", "")) == "admin":
        return _page("admin.html")                   # first start: the admin center sets up the superadmin
    return _page("n8m.html")


@app.get("/admin")
async def admin_page():
    return _page("admin.html")


# ✉️ 2.49: N8 Mail as an app of its own – the dashboard opened on the webmail, with the N8 Mail logo, icon set and manifest
MAIL_ICONS = "/static/n8logos/icons/n8m/"


# ✉️ 2.68: N8M – N8-Mail as a web client of its own, like Outlook on the web: /n8m (and /owa out of habit), or a domain of
# its own (🔒 Domains & HTTPS → „N8M web client“; n8m.…, webmail.… and owa.… show it by their name)
@app.get("/n8m")
async def n8m_page():
    return _page("n8m.html")


@app.get("/owa")
@app.get("/owa/")
@app.get("/mail")
@app.get("/mail/")
@app.get("/webmail")
async def owa_redirect():
    return RedirectResponse("/n8m", status_code=302)


@app.get("/n8m.webmanifest")
async def n8m_webmanifest():
    return JSONResponse({"name": "N8M – N8-Mail", "short_name": "N8M", "start_url": "/n8m", "scope": "/", "display": "standalone",
                         "theme_color": "#0b3a6e", "background_color": "#f3f5f9", "description": "Mail · Kalender · Kontakte",
                         "icons": [{"src": f"{MAIL_ICONS}icon-192.png", "sizes": "192x192", "type": "image/png"},
                                   {"src": f"{MAIL_ICONS}icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}]},
                        media_type="application/manifest+json")


# ⚖️ 2.53: Impressum und Datenschutzerklärung (N8 Legal, gleich in allen N8-Systemen) – gepflegt unter 🎨 Darstellung
from . import n8_legal as _n8legal  # noqa: E402

LEGAL = _n8legal.N8Legal(lambda: json.loads(ctx.db.kv_get("n8.legal") or "null"),
                         lambda d: ctx.db.kv_set("n8.legal", json.dumps(d, ensure_ascii=False)),
                         system="ADN FRN Server · N8-Portal", features={"accounts", "radio", "news", "mail", "stats"},
                         # 2.65: Angaben standardmäßig vom N8-Portal übernehmen (abschaltbar), Zustand mit Master→Backup gespiegelt
                         sync_load=lambda: json.loads(ctx.db.kv_get("n8.legal.sync") or "null"),
                         sync_save=lambda d: ctx.db.kv_set("n8.legal.sync", json.dumps(d, ensure_ascii=False)))
LEGAL_CSS = [f"/static/{x}?v={__version__}" for x in ("app.css", "n8-theme.css", "n8-light.css", "n8-kit.css")]


def _legal_page(kind: str) -> Response:
    html = LEGAL.page(kind, css=LEGAL_CSS, js=[f"/static/n8-theme.js?v={__version__}"],
                      title=ctx.settings.get("dashboard.title") or "Auf der NachtSchicht", icon=f"/branding/site-icon?v={__version__}")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/impressum")
async def impressum_page():
    return _legal_page("impressum")


@app.get("/datenschutz")
async def datenschutz_page():
    return _legal_page("datenschutz")


@app.get("/api/legal")
async def legal_public():
    return LEGAL.public()


@app.get("/api/legal/export")
async def legal_export(request: Request):
    """🔗 2.65: Angaben für andere N8-Systeme – mit ETag; unverändert → 304 ohne Inhalt (nichts wird übertragen)."""
    exp = LEGAL.export()
    tag = LEGAL.etag(exp)
    hdr = {"ETag": tag, "Cache-Control": "no-cache"}
    if tag in [x.strip() for x in (request.headers.get("if-none-match") or "").split(",")]:
        return Response(status_code=304, headers=hdr)
    return Response(json.dumps(exp, ensure_ascii=False), media_type="application/json", headers=hdr)


@app.post("/api/admin/legal/source")
async def admin_legal_source(request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        r = LEGAL.sync_set(b.get("mode"), b.get("url"))
    except _n8legal.LegalError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("legal_changed", u["username"], "Impressum & Datenschutz: " + (
        "vom Portal übernehmen" if r["sync"]["mode"] == "portal" else "eigene Angaben") + f" ({r['sync']['url']})", ip_of(request))
    if r["sync"]["mode"] == "portal":
        res = await asyncio.to_thread(LEGAL.sync)
        r = dict(LEGAL.admin_get(), last=res)
    return r


@app.post("/api/admin/legal/sync")
async def admin_legal_sync(request: Request):
    need_admin(request)
    res = await asyncio.to_thread(LEGAL.sync)
    return dict(LEGAL.admin_get(), last=res)


async def legal_sync_loop() -> None:
    """🔗 2.65: stündlich beim Portal nachsehen – bedingter Abruf, ohne Änderung wird nichts übertragen."""
    await asyncio.sleep(90 + random.randint(0, 240))
    while True:
        try:
            res = await asyncio.to_thread(LEGAL.sync)
            if res.get("result") in ("updated", "kept_local"):
                log.info("Impressum & Datenschutz vom Portal: %s", res["result"])
            elif res.get("result") == "error":
                log.warning("Impressum & Datenschutz: %s", res.get("error"))
        except Exception as e:  # noqa: BLE001
            log.warning("Impressum & Datenschutz: Abgleich fehlgeschlagen: %s", e)
        await asyncio.sleep(3600 + random.randint(0, 300))


@app.get("/api/admin/legal")
async def admin_legal_get(request: Request):
    need_admin(request)
    return LEGAL.admin_get()


@app.post("/api/admin/legal")
async def admin_legal_set(request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        r = LEGAL.admin_set(b.get("data") or {})
    except _n8legal.LegalError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("legal_changed", u["username"], "Impressum & Datenschutz gespeichert", ip_of(request))
    return r


@app.post("/api/admin/legal/reset")
async def admin_legal_reset(request: Request):
    u = need_admin(request)
    r = LEGAL.admin_reset()
    ctx.auth.audit("legal_changed", u["username"], "Impressum & Datenschutz auf Vorgaben zurückgesetzt", ip_of(request))
    return r


# ---------------------------------------------------------------- ✉️ N8 Mail (mailcfg.py, mailctl.py, webmail.py)
_mail_task: Optional[asyncio.Task] = None


def _mail_address(u) -> str:
    s = ctx.settings.all()
    doms = mailcfg.domains(s)
    lp = mailcfg.local_part(u["username"]) if u else None
    return f"{lp}@{doms[0]}" if lp and doms and lp not in mailcfg.ROLE_ALIASES else ""


def _web_base() -> str:
    s = ctx.settings.all()
    if s.get("https.domain") and s.get("https.enabled"):
        port = "" if int(s.get("https.port") or 443) == 443 else f":{s['https.port']}"
        return f"https://{s['https.domain']}{port}"
    return f"http://{s.get('frn.address') or '127.0.0.1'}:{_web_port()}"


def _mail_cert() -> Optional[tuple]:
    if _tls_manager is not None and _tls_manager.have_cert():
        return _tls_manager.cert_file, _tls_manager.key_file
    return None


async def _mailctl(action: str) -> Dict[str, Any]:
    if DEMO and action != "status":
        return {"ok": True, "message": f"Demo: mailctl {action} not run."}
    if os.geteuid() == 0:                       # tests/containers as root: no sudo needed
        cmd = [sys.executable, "-I", str(ROOT / "n8m" / "mailctl.py"), action]
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(p.communicate(), mailcfg.MAILCTL_TIMEOUT)
        text = out.decode("utf-8", "replace")
        try:
            last = json.loads(text.strip().splitlines()[-1])
        except (ValueError, IndexError):
            last = {"ok": p.returncode == 0, "message": text[-300:]}
        return {**last, "log": text[-6000:]}
    return await mailcfg.run_mailctl(ROOT, action)


async def _mail_apply(who: str = "") -> Dict[str, Any]:
    s = ctx.settings.all()
    try:
        spec = await asyncio.to_thread(mailcfg.build_spec, ctx.db, s, _mail_cert(), DATA)
    except mailcfg.MailError as e:
        return {"ok": False, "message": str(e)}
    await asyncio.to_thread(mailcfg.write_spec, DATA, spec)
    r = await _mailctl("apply")
    if who:
        ctx.auth.audit("mail_applied" if r.get("ok") else "mail_apply_failed", who, (r.get("message") or "")[:300])
    return r


async def _mail_after_cert(action: str) -> None:
    s = ctx.settings.all()
    if s.get("mail.enabled") and (mailcfg.read_state(DATA).get("configured")):
        r = await (_mail_apply("certificate") if action == "apply" else _mailctl("certs"))
        log.info("N8 Mail nach Zertifikat: %s", r.get("message"))


def _mail_users_changed() -> None:
    """Users or passwords changed → rewrite the mailbox list (debounced, in the background)."""
    global _mail_task
    _DAV_AUTH.clear()                                   # 2.58: no cached login of a mail program outlives a change
    s = ctx.settings.all()
    if not s.get("mail.enabled") or not mailcfg.read_state(DATA).get("configured"):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def later():
        await asyncio.sleep(3)
        r = await _mail_apply()
        log.info("N8 Mail: Postfächer aktualisiert: %s", r.get("message"))
    if _mail_task and not _mail_task.done():
        _mail_task.cancel()
    _mail_task = loop.create_task(later())


# ---------------------------------------------------------------- ✉️ automatic mail domains and certificates (2.27)
_tls_main = None                       # the running HTTPS server – its certificate is swapped in place
_mail_kick: Optional[asyncio.Event] = None


def _my_ips() -> set:
    """Addresses that mean "this server": its public addresses and what the dashboard's own domain resolves to."""
    ips = set(sum(mailcfg._ips().values(), []))
    main = str(ctx.settings.get("https.domain") or "")
    if main:
        ips |= mailcfg.resolve(main)
    return ips


def _cert_plan() -> Dict[str, Any]:
    """Names for the certificate: all web domains, and every mail name whose DNS already points here."""
    s = ctx.settings.all()
    web = [d for d, _ in web_hosts(s)][1:]
    mine = _my_ips()
    ready, waiting = [], []
    for n in mailcfg.cert_names(s):
        (ready if mailcfg.dns_ready(n, mine) else waiting).append(n)
    return {"extra": web + ready, "waiting": waiting}


async def tls_refresh(reason: str = "") -> bool:
    """Extend (or shrink) the Let's Encrypt certificate to the wanted names – in place, without a restart."""
    cm, main = _tls_manager, _tls_main
    if cm is None:
        return False
    plan = await asyncio.to_thread(_cert_plan)
    ctx.db.kv_set("mail.dns_waiting", json.dumps(plan["waiting"]))
    from .tls import _DOMAIN_RE as _TLS_RE
    want = [d for d in plan["extra"] if _TLS_RE.fullmatch(d) and d != cm.domain]
    if set(want) == set(cm.extra) and not cm.needs_expand():
        return False
    old = list(cm.extra)
    cm.extra = want
    log.info("Zertifikat wird angepasst (%s): %s", reason or "Domains", ", ".join(cm.names()))
    if await cm.obtain():
        if main is not None and main.config.ssl is not None:
            main.config.ssl.load_cert_chain(cm.cert_file, cm.key_file)
        ctx.auth.audit("certificate_extended", "system", ", ".join(cm.names())[:480])
        return True
    cm.extra = old
    log.error("Zertifikat für %s nicht erweitert – DNS und Port 80 prüfen", ", ".join(want))
    return False


async def mail_auto(reason: str = "") -> Dict[str, Any]:
    """Add the base domains of all web domains as mail domains, extend the certificate, give the mail server the result."""
    s = ctx.settings.all()
    out: Dict[str, Any] = {"added": [], "certificate": False, "applied": None}
    if not s.get("mail.enabled"):
        return out
    if s.get("mail.auto_domains"):
        cur = mailcfg.domains(s)
        try:
            skip = json.loads(ctx.db.kv_get("mail.auto_skip") or "[]")
        except ValueError:
            skip = []
        new = mailcfg.auto_domains([d for d, _ in web_hosts(s)], cur, skip)
        if new != cur:
            ctx.settings.update({"mail.domains": ", ".join(new)}, "auto")
            out["added"] = [d for d in new if d not in cur]
            ctx.auth.audit("mail_domains_auto", "system", ", ".join(out["added"]))
            log.info("N8 Mail: Mail-Domains automatisch ergänzt: %s", ", ".join(out["added"]))
    out["certificate"] = await tls_refresh(reason or "Mail-Domains")
    if (out["added"] or out["certificate"]) and mailcfg.read_state(DATA).get("configured"):
        r = await _mail_apply("auto")
        out["applied"] = r.get("message")
    return out


def mail_kick() -> None:
    if _mail_kick is not None:
        _mail_kick.set()


async def mail_auto_loop() -> None:
    """Every 30 minutes (and right after a change): new mail domains, certificate, mail server."""
    global _mail_kick
    _mail_kick = asyncio.Event()
    await asyncio.sleep(20)
    while True:
        try:
            await mail_auto("automatisch")
        except Exception as e:  # noqa: BLE001
            log.warning("N8 Mail automatisch: %s", e)
        try:
            await asyncio.wait_for(_mail_kick.wait(), 1800)
        except asyncio.TimeoutError:
            pass
        _mail_kick.clear()
        await asyncio.sleep(2)


@app.get("/.well-known/bimi/{name}")
async def bimi_logo(name: str):
    s = ctx.settings.all()
    dom = name[:-4] if name.endswith(".svg") else ""
    if not s.get("mail.bimi") or dom not in mailcfg.domains(s):
        raise HTTPError(404, "not found")
    svg = ctx.db.kv_get("mail.bimi_svg") or mailcfg.bimi_default(s.get("dashboard.title") or "N8")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400",
                                                              "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


@app.get("/.well-known/mta-sts.txt")
async def mta_sts(request: Request):
    s = ctx.settings.all()
    host = request.headers.get("host", "").split(":")[0].lower()
    dom = host[len("mta-sts."):] if host.startswith("mta-sts.") else ""
    if s.get("mail.mta_sts", "off") == "off" or dom not in mailcfg.domains(s):
        raise HTTPError(404, "not found")
    return Response(mailcfg.mta_sts_policy(s, dom), media_type="text/plain")


_PTR_CACHE: Dict[str, Any] = {"t": 0.0, "v": []}


def _ptr_check() -> List[Tuple[str, List[str]]]:
    """Reverse DNS of the public addresses of this server (cached 10 minutes)."""
    if time.time() - _PTR_CACHE["t"] > 600:
        out = []
        for ip in mailcfg._ips().get("v4", []):
            try:
                out.append((ip, mailcfg.dns_query(ip, "PTR")))
            except Exception:  # noqa: BLE001
                out.append((ip, []))
        _PTR_CACHE.update(t=time.time(), v=out)
    return _PTR_CACHE["v"]


def _mail_view(s: Dict[str, Any]) -> Dict[str, Any]:
    st = mailcfg.read_state(DATA)
    mb = mailcfg.mailboxes(ctx.db, s)
    names = mailcfg.cert_names(s)
    have = set((st.get("cert") or {}).get("names") or []) or set(_tls_manager.names() if _tls_manager else [])
    warn = []
    if s.get("mail.enabled"):
        if not mailcfg.domains(s):
            warn.append("Noch keine Mail-Domain – unter 🌐 Netz, Ports & Domains → ✉️ Mail-Domains eintragen.")
        if not (s.get("https.enabled") and s.get("https.domain")):
            warn.append("HTTPS mit Let's Encrypt ist aus – der Mailserver braucht das Zertifikat (🔒 Domains & HTTPS).")
        missing = [n for n in names if n not in have]
        if missing and s.get("https.enabled"):
            warn.append("Noch nicht im Zertifikat: " + ", ".join(missing) + " – sobald der DNS-Eintrag auf diesen Server zeigt, "
                        "holt N8M-Groupware das Zertifikat automatisch (Prüfung alle 30 Minuten oder „🔄 Jetzt prüfen“).")
        if s.get("mail.outbound") == "relay" and not str(s.get("mail.relay_host") or "").strip():
            warn.append("Versand „über den Upstream“ gewählt, aber kein Upstream eingetragen – Mails gehen bis dahin direkt raus.")
        if mailcfg.outbound(s) == "direct":
            try:
                dc = json.loads(ctx.db.kv_get("mail.direct_check") or "null")
            except ValueError:
                dc = None
            if not dc:
                warn.append("Direktversand: noch nicht geprüft – „🩺 Direktversand prüfen“ zeigt, ob Gmail & Co. deine Mails annehmen "
                            "(Port 25 ausgehend, PTR, SPF, DKIM, DMARC).")
            elif dc.get("bad"):
                warn.append(f"Direktversand: {dc['bad']} Punkt(e) fehlen noch – siehe „🩺 Direktversand prüfen“.")
        if mb["waiting"]:
            warn.append(f"{len(mb['waiting'])} Benutzer haben noch kein Mail-Passwort – es entsteht bei der nächsten Anmeldung bei N8M.")
        if mailcfg.domains(s):
            for ip, ptr in _ptr_check():
                want = mailcfg.host_of(mailcfg.domains(s)[0])
                if want not in [p.rstrip(".") for p in ptr]:
                    warn.append(f"Reverse-DNS (PTR) von {ip} ist {', '.join(p.rstrip('.') for p in ptr) or 'nicht gesetzt'} – beim Hoster auf "
                                f"{want} ändern. Sonst meldet die Gegenstelle „Reverse DNS does not match SMTP Banner“ und Mails landen eher im Spam.")
        if s.get("mail.inbound_tls"):
            warn.append("Port 25 verlangt TLS: Server und Prüftools ohne STARTTLS werden mit „530 Must issue a STARTTLS command first“ "
                        "abgewiesen (RFC 3207 rät bei öffentlichen MX davon ab) – für den Empfang meist besser aus.")
        if s.get("mail.bimi") and s.get("mail.dmarc_policy") == "none":
            warn.append("BIMI braucht DMARC „quarantine“ oder „reject“.")
    boxes = [{k: v for k, v in b.items() if k != "hash"} for b in mb["boxes"]]
    return {"state": st, "boxes": boxes, "skipped": mb["skipped"], "warnings": warn, "domains": mailcfg.domains(s),
            "cert_names": names, "fields": ctx.settings.describe_section("mail"),
            "dns_waiting": json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]"),
            "auto_skip": json.loads(ctx.db.kv_get("mail.auto_skip") or "[]"), "web_base": _web_base(), "demo": DEMO,
            "postmaster": (mailcfg.postmaster_box(ctx.db, s, [b for b in mb["boxes"] if b["hash"]]) or {}).get("address", "")}


@app.get("/api/admin/mail")
async def admin_mail(request: Request):
    need_admin(request)
    return await asyncio.to_thread(_mail_view, ctx.settings.all())


@app.post("/api/admin/mail/settings")
async def admin_mail_settings(request: Request):
    b = await body(request)
    changes = b.get("changes") or {}
    if not isinstance(changes, dict) or any(not str(k).startswith("mail.") for k in changes):
        raise HTTPError(400, "Invalid request.")
    before = mailcfg.domains(ctx.settings.all())
    keys = await _save(request, changes)
    after = mailcfg.domains(ctx.settings.all())
    if before != after:                         # removed by hand → not added again automatically; added again → allowed
        try:
            skip = set(json.loads(ctx.db.kv_get("mail.auto_skip") or "[]"))
        except ValueError:
            skip = set()
        skip = (skip | (set(before) - set(after))) - set(after)
        ctx.db.kv_set("mail.auto_skip", json.dumps(sorted(skip)))
    mail_kick()
    return {"ok": True, "changed": keys, "restart": False,
            "message": "Gespeichert. Mail-Domains, Let's-Encrypt-Zertifikat und Mailserver werden jetzt automatisch angepasst – "
                       "mail.<domain> kommt aufs Zertifikat, sobald sein DNS auf diesen Server zeigt."}


@app.post("/api/admin/mail/auto")
async def admin_mail_auto(request: Request):
    """Run the automatic step now (button „Jetzt prüfen“)."""
    u = need_admin(request)
    r = await mail_auto("von Hand")
    ctx.auth.audit("mail_auto", u["username"], json.dumps(r)[:400], ip_of(request))
    msg = []
    if r["added"]:
        msg.append("Neue Mail-Domains: " + ", ".join(r["added"]))
    msg.append("Zertifikat erweitert." if r["certificate"] else "Zertifikat unverändert.")
    if r["applied"]:
        msg.append(r["applied"])
    waiting = json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]")
    if waiting:
        msg.append("Wartet auf DNS: " + ", ".join(waiting))
    return {"ok": True, "message": " ".join(msg), **r, "view": await asyncio.to_thread(_mail_view, ctx.settings.all())}


@app.post("/api/admin/mail/action")
async def admin_mail_action(request: Request):
    u = need_admin(request)
    b = await body(request)
    act = str(b.get("action") or "")
    if act not in ("status", "apply", "install", "disable"):
        raise HTTPError(400, "Unknown action.")
    if act in ("install", "disable") and u["role"] != "superadmin":
        raise HTTPError(403, "Only the superadmin installs or switches off the mail server.")
    if act == "apply":
        r = await _mail_apply(u["username"])
    elif act == "install":
        if not ctx.settings.get("mail.enabled"):
            ctx.settings.update({"mail.enabled": True}, u["username"])
        try:
            spec = await asyncio.to_thread(mailcfg.build_spec, ctx.db, ctx.settings.all(), _mail_cert(), DATA)
            await asyncio.to_thread(mailcfg.write_spec, DATA, spec)
        except mailcfg.MailError:
            pass
        r = await _mailctl("install")
        ctx.auth.audit("mail_install", u["username"], (r.get("message") or "")[:300], ip_of(request))
    elif act == "disable":
        r = await _mailctl("disable")
        ctx.settings.update({"mail.enabled": False}, u["username"])
        ctx.auth.audit("mail_disabled", u["username"], (r.get("message") or "")[:300], ip_of(request))
    else:
        r = await _mailctl("status")
    return {**r, "view": await asyncio.to_thread(_mail_view, ctx.settings.all())}


@app.post("/api/admin/mail/aliases")
async def admin_mail_alias_add(request: Request):
    """2.38: own mail aliases per user – freely editable by admins."""
    u = need_admin(request)
    b = await body(request)
    try:
        a = await asyncio.to_thread(mailcfg.alias_add, ctx.db, ctx.settings.all(), int(b.get("user_id") or 0), str(b.get("address") or ""),
                                    u["username"])
    except (mailcfg.MailError, ValueError) as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_alias_added", u["username"], f"{a} → #{b.get('user_id')}", ip_of(request))
    _mail_users_changed()                       # the mail server gets the new alias list (debounced apply)
    return {"ok": True, "address": a, "view": await asyncio.to_thread(_mail_view, ctx.settings.all())}


@app.delete("/api/admin/mail/aliases/{address}")
async def admin_mail_alias_delete(address: str, request: Request):
    u = need_admin(request)
    if not await asyncio.to_thread(mailcfg.alias_delete, ctx.db, address):
        raise HTTPError(404, "No such alias.")
    ctx.auth.audit("mail_alias_deleted", u["username"], address, ip_of(request))
    _mail_users_changed()
    return {"ok": True, "view": await asyncio.to_thread(_mail_view, ctx.settings.all())}


@app.get("/api/admin/mail/direct-check")
async def admin_mail_direct_last(request: Request):
    need_admin(request)
    try:
        last = json.loads(ctx.db.kv_get("mail.direct_check") or "null")
    except ValueError:
        last = None
    return {"last": last, "outbound": mailcfg.outbound(ctx.settings.all()), "mx_default": mailcfg.MX_TEST_DOMAINS,
            "mx_extra": ctx.db.kv_get("mail.mx_test_extra")}


@app.post("/api/admin/mail/direct-check")
async def admin_mail_direct_check(request: Request):
    """🩺 2.35: can this server send directly (Gmail …)? Port 25 outgoing, PTR, HELO, SPF, DKIM, DMARC, blocklist."""
    u = need_admin(request)
    b = await body(request)
    if "domains" in b:                                   # 2.36.1: own domains for the MX test – remembered
        ctx.db.kv_set("mail.mx_test_extra", ", ".join(d for d in mailcfg.mx_test_domains(b.get("domains")) if d not in mailcfg.MX_TEST_DOMAINS))
    doms = mailcfg.mx_test_domains(ctx.db.kv_get("mail.mx_test_extra"))
    r = await asyncio.to_thread(mailcfg.direct_check, ctx.settings.all(), mailcfg.read_state(DATA), None, doms)
    ctx.db.kv_set("mail.direct_check", json.dumps(r))
    ctx.auth.audit("mail_direct_check", u["username"], f"{r['bad']} Fehler, {r['warn']} Hinweise", ip_of(request))
    return r


@app.get("/api/admin/mail/dns")
async def admin_mail_dns(request: Request, check: bool = False):
    need_admin(request)
    s = ctx.settings.all()
    tpl = await asyncio.to_thread(mailcfg.dns_templates, s, mailcfg.read_state(DATA), _web_base())
    if check:
        async def one(r):
            r["check"] = await asyncio.to_thread(mailcfg.check_record, r)
        await asyncio.gather(*[one(r) for t in tpl for r in t["records"]])
    return {"templates": tpl, "zones": {t["domain"]: mailcfg.zone_text(t) for t in tpl}, "checked": check}


@app.get("/api/admin/mail/bimi")
async def admin_mail_bimi(request: Request):
    need_admin(request)
    s = ctx.settings.all()
    own = ctx.db.kv_get("mail.bimi_svg")
    svg = own or mailcfg.bimi_default(s.get("dashboard.title") or "N8")
    return {"svg": svg, "own": bool(own), "problems": mailcfg.bimi_check(svg),
            "urls": {d: mailcfg.bimi_url(_web_base(), d) for d in mailcfg.domains(s)}}


@app.post("/api/admin/mail/bimi")
async def admin_mail_bimi_save(request: Request):
    u = need_admin(request)
    b = await body(request)
    if b.get("reset"):
        ctx.db.x("DELETE FROM kv WHERE key = 'mail.bimi_svg'")
        return {"ok": True, "message": "Standard-Logo"}
    if b.get("generate"):
        svg = mailcfg.bimi_default(str(b.get("title") or ctx.settings.get("dashboard.title") or "N8"), str(b.get("accent") or ""),
                                   str(b.get("text") or ""))
    else:
        svg = str(b.get("svg") or "")
    problems = mailcfg.bimi_check(svg)
    if problems:
        raise HTTPError(400, "Not usable for BIMI: " + "; ".join(problems))
    ctx.db.kv_set("mail.bimi_svg", svg)
    ctx.auth.audit("mail_bimi", u["username"], "logo saved", ip_of(request))
    return {"ok": True, "message": "BIMI-Logo gespeichert"}


# ---------------------------------------------------------------- ✉️ webmail (every logged-in user)
def _need_mail(request: Request):
    u = user_of(request)
    if not u:
        raise HTTPError(401, "Please log in.")
    s = ctx.settings.all()
    addr = _mail_address(u)
    if not s.get("mail.enabled") or not addr:
        raise HTTPError(404, "No mailbox.")
    if _mfa_missing(u):                                 # 🛡️ 2.58: rule "everybody" – first the second factor
        raise HTTPError(403, "Two-factor login is required – please set it up under 🛡️ Security & login.")
    return u, addr


def _box_access(request: Request, box: str = "", need: str = "read"):
    """🔑 2.49: the own mailbox or a shared one – (user, own address, mailbox address, rights). 403 without the right."""
    u, addr = _need_mail(request)
    box = str(box or "").strip().lower()
    if not box or box == addr.lower():
        return u, addr, addr, set(mailshare.BOX_RIGHTS)
    s = ctx.settings.all()
    o = mailshare.owner_by_address(ctx.db, s, box)
    r = mailshare.box_rights(ctx.db, s, u, box) if o else set()
    if not o or need not in r:
        raise HTTPError(403, "You have no permission for this mailbox.")
    return u, addr, o["address"], r


async def _box(addr: str, fn, *a):
    def work():
        with fwebmail.Box(addr, mailcfg.webmail_secret(ctx.db)) as b:
            return fn(b, *a)
    try:
        return await asyncio.to_thread(work)
    except fwebmail.MailboxError as e:
        raise HTTPError(400, str(e))


@app.get("/api/mail/me")
async def mail_me(request: Request):
    u, addr = _need_mail(request)
    s = ctx.settings.all()
    out = await _box(addr, lambda b: {"folders": b.folders(), "quota": b.quota()})
    return {"address": addr, "name": u.get("display_name") or u["username"], "ref": f"u:{u['id']}",
            "aliases": mailcfg.sender_addresses(ctx.db, s, u["username"])[1:],      # 2.38: also the own aliases – selectable as sender
            "server": {"host": mailcfg.host_of(mailcfg.domains(s)[0]), "imap": 993, "smtps": 465, "submission": 587},
            "dav": bool(s.get("mail.dav", True)) and fdav.available(),
            # 🔑 2.49: shared mailboxes and mailboxes of others, every From the user may choose (own, „Send as“, „on behalf of“)
            "boxes": await asyncio.to_thread(mailshare.boxes_for, ctx.db, s, u),
            "send": await asyncio.to_thread(mailshare.send_options, ctx.db, s, u), "admin": is_admin(u), **out}


@app.get("/api/mail/folders")
async def mail_folders(request: Request, box: str = ""):
    """🔑 2.49: folders of a shared mailbox (or the own one)."""
    _, _, baddr, r = _box_access(request, box, "read")
    out = await _box(baddr, lambda b: {"folders": b.folders(), "quota": b.quota()})
    return {"address": baddr, "rights": [x for x in mailshare.BOX_RIGHTS if x in r], **out}


def _sig_values(u, addr: str) -> Dict[str, str]:
    return {"name": u.get("display_name") or u["username"], "username": u["username"], "address": addr,
            "domain": addr.split("@")[-1], "title": ctx.settings.get("dashboard.title") or ""}


@app.get("/api/mail/signatures")
async def mail_sigs(request: Request):
    """✍️ 2.38: the user's signatures (kept on the server) and the server signature of the admins."""
    u, addr = _need_mail(request)
    s = ctx.settings.all()
    srv = fwebmail.sig_render(s.get("mail.signature") or "", _sig_values(u, addr)) if s.get("mail.signature") else ""
    return {"items": await asyncio.to_thread(fwebmail.sig_list, ctx.db, u["id"]), "server": srv, "force": bool(s.get("mail.signature_force") and srv)}


@app.post("/api/mail/signatures")
async def mail_sig_save(request: Request):
    u, _ = _need_mail(request)
    b = await body(request)
    try:
        r = await asyncio.to_thread(fwebmail.sig_save, ctx.db, u["id"], b)
    except fwebmail.MailboxError as e:
        raise HTTPError(400, str(e))
    return {"ok": True, "item": r}


@app.delete("/api/mail/signatures/{sid}")
async def mail_sig_delete(sid: int, request: Request):
    u, _ = _need_mail(request)
    if not await asyncio.to_thread(fwebmail.sig_delete, ctx.db, u["id"], sid):
        raise HTTPError(404, "No such signature.")
    return {"ok": True}


# 🏖️ 📋 2.55: automatic replies and rules – stored here, run by the mail server (Sieve, mailrules.py → mailctl.py)
def _filters_live() -> bool:
    return bool(ctx.settings.get("mail.enabled")) and bool(mailcfg.read_state(DATA).get("configured"))


@app.get("/api/mail/oof")
async def mail_oof_get(request: Request):
    u, _ = _need_mail(request)
    o = await asyncio.to_thread(mailrules.oof_get, ctx.db, u["id"])
    return {**o, "active": mailrules.oof_active(o), "live": _filters_live()}


@app.post("/api/mail/oof")
async def mail_oof_set(request: Request):
    u, _ = _need_mail(request)
    b = await body(request)
    try:
        o = await asyncio.to_thread(mailrules.oof_set, ctx.db, u["id"], b)
    except mailrules.RuleError as e:
        raise HTTPError(400, str(e))
    _mail_users_changed()                       # the mail server gets the new Sieve script (debounced apply)
    return {"ok": True, **o, "active": mailrules.oof_active(o), "live": _filters_live()}


@app.get("/api/mail/rules")
async def mail_rules_get(request: Request):
    u, _ = _need_mail(request)
    return {"items": await asyncio.to_thread(mailrules.rules_get, ctx.db, u["id"]), "live": _filters_live(),
            "fields": list(mailrules.FIELDS), "ops": list(mailrules.OPS), "actions": list(mailrules.ACTIONS)}


@app.put("/api/mail/rules")
async def mail_rules_set(request: Request):
    u, _ = _need_mail(request)
    b = await body(request)
    try:
        items = await asyncio.to_thread(mailrules.rules_set, ctx.db, u["id"], list(b.get("items") or []))
    except (mailrules.RuleError, AttributeError, TypeError) as e:
        raise HTTPError(400, str(e) if isinstance(e, mailrules.RuleError) else "Invalid rule")
    _mail_users_changed()
    return {"ok": True, "items": items, "live": _filters_live()}


@app.get("/api/mail/list")
async def mail_list(request: Request, folder: str = "INBOX", page: int = 0, q: str = "", box: str = ""):
    _, _, baddr, _ = _box_access(request, box, "read")
    return await _box(baddr, lambda b: b.list(folder, max(0, page), 40, q))


@app.get("/api/mail/msg")
async def mail_msg(request: Request, folder: str, uid: int, box: str = ""):
    _, _, baddr, r = _box_access(request, box, "read")
    return await _box(baddr, lambda b: b.message(folder, uid, mark="write" in r))     # read-only access leaves it unread


@app.get("/api/mail/html")
async def mail_html(request: Request, folder: str, uid: int, images: int = 0, box: str = ""):
    _, _, baddr, _ = _box_access(request, box, "read")
    doc = await _box(baddr, lambda b: b.html(folder, uid, bool(images)))
    img = "data: https:" if images else "data:"
    return Response(doc, media_type="text/html; charset=utf-8", headers={
        "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; img-src {img}; font-src data:; "
                                   "frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-popups allow-popups-to-escape-sandbox",
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/api/mail/att")
async def mail_att(request: Request, folder: str, uid: int, part: int, box: str = ""):
    _, _, baddr, _ = _box_access(request, box, "read")
    name, data = await _box(baddr, lambda b: b.attachment(folder, uid, part))
    from urllib.parse import quote
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})


_WEBMAIL_SENT: Dict[str, List[float]] = {}


async def _deliver(addr: str, frm: str, name: str, b: Dict[str, Any], store: str = "", sender: Optional[Tuple[str, str]] = None) -> List[str]:
    """Compose, send (limit 200 recipients/hour) and keep a copy in „Sent“ – webmail mails and 📅 invitations.
    2.49: store = mailbox for the copy and the ↩ mark (a shared mailbox), sender = (name, address) for „on behalf of“."""
    store = store or addr
    try:
        msg, rcpts = fwebmail.compose(frm, name, b, on_behalf=sender)
    except (fwebmail.MailboxError, ValueError) as e:
        raise HTTPError(400, str(e))
    # against spam from a taken-over account: at most 200 recipients per user and hour from the webmail
    now = time.time()
    sent = [t for t in _WEBMAIL_SENT.get(addr, []) if now - t < 3600]
    if len(sent) + len(rcpts) > 200:
        raise HTTPError(429, "Sending limit reached (200 recipients per hour) – please try again later.")
    _WEBMAIL_SENT[addr] = sent + [now] * len(rcpts)
    try:
        await asyncio.to_thread(fwebmail.send, sender[1] if sender else frm, msg, rcpts)
    except fwebmail.MailboxError as e:
        raise HTTPError(400, str(e))

    def after(box):
        box.append(box.role_folder("sent"), msg.as_bytes())
        if b.get("reply_folder") and b.get("reply_uid"):
            try:
                box.imap.select(fwebmail._q(str(b["reply_folder"])))
                box.imap.uid("STORE", str(int(b["reply_uid"])), "+FLAGS", "(\\Answered)")
            except Exception:  # noqa: BLE001
                pass
    try:
        await _box(store, after)
    except HTTPError:
        pass
    return rcpts


@app.post("/api/mail/send")
async def mail_send(request: Request):
    u, addr = _need_mail(request)
    b = await body(request)
    s = ctx.settings.all()
    frm = str(b.get("from") or addr).strip().lower()           # 2.38: send from an alias
    # 🔑 2.49: „Send as“ (From: the shared mailbox) and „Send on behalf of“ (From: the mailbox, Sender: the user)
    opt = next((o for o in await asyncio.to_thread(mailshare.send_options, ctx.db, s, u) if o["address"] == frm), None)
    if frm != addr and not opt:
        raise HTTPError(400, "You cannot send from this address.")
    mode = opt["mode"] if opt else "own"
    me = u.get("display_name") or u["username"]
    store, sender, name = addr, None, u.get("display_name") or ""
    if mode in ("as", "behalf"):
        owner = mailshare.owners(ctx.db, s).get(opt["ref"])
        name = owner["name"] if owner else ""
        if mode == "behalf":
            sender = (me, addr)
        if owner and "write" in mailshare.box_rights(ctx.db, s, u, owner["address"]) and s.get("mail.shared_sent_copy", True):
            store = owner["address"]                         # like Exchange: the copy goes to „Sent“ of the shared mailbox
    rb = str(b.get("reply_box") or "").strip().lower()
    if b.get("reply_uid") and rb and rb != store:
        b = {**b, "reply_uid": 0}                            # the ↩ mark only in the mailbox the copy goes to
    if s.get("mail.signature_force") and s.get("mail.signature"):     # 2.38: the server signature below every webmail mail
        srv = fwebmail.sig_render(s["mail.signature"], _sig_values(u, frm))
        if b.get("html"):
            b["html"] = str(b["html"]) + f'<div><br>{srv}</div>'
            b["text"] = ""
        else:
            b["text"] = str(b.get("text") or "") + "\n\n" + htmlsafe.to_text(srv)
    rcpts = await _deliver(addr, frm, name, b, store=store, sender=sender)
    if mode in ("as", "behalf"):
        ctx.auth.audit("mail_send_as" if mode == "as" else "mail_send_behalf", u["username"], f"{frm} → {len(rcpts)}", ip_of(request))
    word = {"as": f" als {frm}", "behalf": f" im Auftrag von {frm}"}.get(mode, "")
    return {"ok": True, "message": f"Gesendet{word} an {len(rcpts)} Empfänger"}


# ---------------------------------------------------------------- 📅 calendar & 👤 contacts (2.38, CalDAV/CardDAV via Radicale)

_DAV_AUTH: Dict[str, Tuple[float, str]] = {}
_DAV_FAILS: Dict[str, List[float]] = {}
DAV_METHODS = ["GET", "HEAD", "PUT", "POST", "DELETE", "OPTIONS", "PROPFIND", "PROPPATCH", "MKCOL", "MKCALENDAR", "REPORT", "MOVE", "COPY",
               "LOCK", "UNLOCK"]


def _dav() -> "fdav.Dav":
    if not getattr(ctx, "dav", None):
        ctx.dav = fdav.Dav(DATA)
        try:                                     # 🔑 2.49: CalDAV clients see the calendars shared with them, too
            from . import davrights
            davrights.HOOK = lambda user, path: mailshare.dav_permission(ctx.db, ctx.settings.all(), user, path)
        except Exception:  # noqa: BLE001 – without radicale nothing to hook
            pass
    return ctx.dav


def _dav_on() -> bool:
    s = ctx.settings.all()
    return bool(s.get("mail.enabled") and s.get("mail.dav", True))


def _need_dav(request: Request):
    u, addr = _need_mail(request)
    if not _dav_on():
        raise HTTPError(404, "Calendar and contacts are switched off.")
    if not fdav.available():
        raise HTTPError(503, "Calendar and contacts need the Python package radicale – please run the update.")
    return u, addr


def _cal_access(request: Request, cal: str = "", need: str = "read"):
    """🔑 2.49: own calendar or a shared one – (user, own address, DAV user, (organizer address, name), rights)."""
    u, addr = _need_dav(request)
    cal = str(cal or "").strip()
    if not cal or cal in (f"u:{u['id']}", u["username"]) or cal.lower() == addr.lower():
        return u, addr, u["username"], (addr, u.get("display_name") or u["username"]), set(mailshare.CAL_RIGHTS)
    s = ctx.settings.all()
    own = mailshare.owners(ctx.db, s)
    o = own.get(cal) or next((x for x in own.values() if x["dav"].lower() == cal.lower() or x["address"] == cal.lower()), None)
    r = mailshare.cal_rights(ctx.db, s, u, o["ref"]) if o else set()
    if not o or need not in r:
        raise HTTPError(403, "You have no permission for this calendar.")
    return u, addr, o["dav"], (o["address"], o["name"]), r


async def _davcall(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except fdav.DavError as e:
        raise HTTPError(400, str(e))


def _dav_login(header: str, ip: str, proto: str = "dav") -> Optional[str]:
    """Login of a mail program (CalDAV/CardDAV, ActiveSync, EWS, Autodiscover): dashboard user name or mail address + password
    → user name. 2.57: also an app password, or an OAuth token (``Authorization: Bearer`` – or as the password)."""
    hl = header[:7].lower()
    now = time.time()
    fails = [t for t in _DAV_FAILS.get(ip, []) if now - t < 900]
    if len(fails) >= 10:
        return None
    if hl == "bearer ":
        a = fmoauth.access_user(ctx.db, header[7:].strip(), proto) if ctx.settings.get("mail.oauth") else None
        if not a:
            _DAV_FAILS[ip] = fails + [now]
            return None
        return a["username"]
    if not header.lower().startswith("basic "):
        return None
    try:
        name, _, pw = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except Exception:  # noqa: BLE001
        return None
    key = hashlib.sha256(header.encode()).hexdigest()
    hit = _DAV_AUTH.get(key)
    if hit and now - hit[0] < 300:
        return hit[1]
    from .auth import verify_password
    name = name.strip()
    who = mailcfg.login_user(ctx.db, ctx.settings.all(), name)     # 2.54.1: user name, any own mail address, DOMAIN\name
    rows = ctx.db.q("SELECT * FROM users WHERE disabled = 0 AND username = ?", (who,)) if who else []
    row = rows[0] if rows else None
    ok = False
    if row:
        if pw.startswith(fmoauth.ACCESS_PREFIX):                   # token as password (some programs do that)
            a = fmoauth.access_user(ctx.db, pw, proto) if ctx.settings.get("mail.oauth") else None
            ok = bool(a and a["uid"] == row["id"])
        elif fmfa.looks_like_app_password(pw) and ctx.auth.mfa.app_password_user(pw, proto) == row["id"]:
            ok = True
        elif not ctx.auth.mfa.mail_pw_off(row["id"]):               # 🛡️ password locked for mail programs → only the above
            ok = verify_password(pw, row["password_hash"])
    if not ok:
        _DAV_FAILS[ip] = fails + [now]
        ctx.auth.audit("dav_login_failed", name[:64], proto, ip)
        return None
    _DAV_FAILS.pop(ip, None)
    if len(_DAV_AUTH) > 500:
        _DAV_AUTH.clear()
    _DAV_AUTH[key] = (now, row["username"])
    return row["username"]


@app.get("/.well-known/caldav")
@app.get("/.well-known/carddav")
async def dav_wellknown():
    return RedirectResponse("/dav/", status_code=301)


@app.api_route("/.well-known/caldav", methods=["PROPFIND", "OPTIONS"])
@app.api_route("/.well-known/carddav", methods=["PROPFIND", "OPTIONS"])
async def dav_wellknown_pf():
    return RedirectResponse("/dav/", status_code=301)


@app.api_route("/dav", methods=DAV_METHODS)
@app.api_route("/dav/{path:path}", methods=DAV_METHODS)
async def dav_gate(request: Request, path: str = ""):
    if not _dav_on() or not fdav.available():
        return Response("Calendar and contacts are not available on this server.", status_code=404)
    user = await asyncio.to_thread(_dav_login, request.headers.get("authorization", ""), ip_of(request))
    if not user:
        return Response("Login with the N8M user name (or mail address) and password.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="N8 Mail Kalender & Kontakte", charset="UTF-8"'})
    data = await request.body()
    if len(data) > 20 * 1024 * 1024:
        return Response("Too large.", status_code=413)
    hdrs = {k: v for k, v in request.headers.items() if k.lower() in (
        "content-type", "depth", "destination", "overwrite", "if-match", "if-none-match", "prefer", "brief", "accept", "if")}
    try:
        await asyncio.to_thread(_dav().ensure, user)
        first = path.strip("/").split("/")[0] if path.strip("/") else ""
        if first and first.lower() != user.lower() and fdav.USER_RE.fullmatch(first) and \
                await asyncio.to_thread(mailshare.dav_permission, ctx.db, ctx.settings.all(), user, first):
            await asyncio.to_thread(_dav().ensure, first)      # 2.49: a shared calendar that was never opened yet
        st, rh, out = await asyncio.to_thread(_dav().call, request.method, "/" + path, user, data, hdrs, "/dav",
                                              request.url.query, request.url.scheme, request.headers.get("host", "localhost"))
    except fdav.DavError as e:
        return Response(str(e), status_code=500)
    keep = {k: v for k, v in rh if k.lower() not in ("content-length", "connection", "transfer-encoding", "server")}
    return Response(out, status_code=st, headers=keep)


# ---------------------------------------------------------------- 🔎 Autodiscover & 📱 Exchange ActiveSync (2.52)
_EAS_PING: Dict[int, int] = {}
EAS_HEADERS = {"MS-Server-ActiveSync": "14.1", "Cache-Control": "private"}


def _ad_on() -> bool:
    s = ctx.settings.all()
    return bool(s.get("mail.enabled") and s.get("mail.autodiscover", True) and mailcfg.domains(s))


def _eas_on() -> bool:
    s = ctx.settings.all()
    return bool(s.get("mail.enabled") and s.get("mail.activesync", True) and mailcfg.domains(s))


def _https_port_suffix() -> str:
    s = ctx.settings.all()
    port = int(s.get("https.port") or 443) if s.get("https.enabled") else 443
    return "" if port == 443 else f":{port}"


def _mail_host_for(addr: str) -> str:
    """mail.<domain of the address> – or the main mail host while that name still waits for DNS (not on the certificate)."""
    s = ctx.settings.all()
    doms = mailcfg.domains(s)
    d = addr.split("@")[-1].lower() if "@" in addr else (doms[0] if doms else "")
    if d not in doms:
        d = doms[0] if doms else d
    try:
        waiting = set(json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]"))
    except ValueError:
        waiting = set()
    host = mailcfg.host_of(d)
    if host in waiting and doms and mailcfg.host_of(doms[0]) not in waiting:
        host = mailcfg.host_of(doms[0])
    if host in waiting and s.get("https.domain"):
        host = s["https.domain"]
    return host


def _exchange_host_for(addr: str) -> str:
    """2.54: host for ActiveSync and Autodiscover – the own Exchange name (e.g. exchange.<domain>) once it is on the
    certificate, else mail.<domain> (_mail_host_for)."""
    s = ctx.settings.all()
    doms = mailcfg.domains(s)
    d = addr.split("@")[-1].lower() if "@" in addr else (doms[0] if doms else "")
    if d not in doms:
        d = doms[0] if doms else d
    ex = mailcfg.exchange_host(s, d) if d else ""
    try:
        waiting = set(json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]"))
    except ValueError:
        waiting = set()
    return ex if ex and ex not in waiting else _mail_host_for(addr)


def _eas_url(addr: str) -> str:
    return f"https://{_exchange_host_for(addr)}{_https_port_suffix()}/Microsoft-Server-ActiveSync"


def _eas_mailbox(addr: str):
    """IMAP of a mailbox for ActiveSync (master login of the webmail) – tests put a fake here."""
    @contextlib.contextmanager
    def cm():
        with fwebmail.Box(addr, mailcfg.webmail_secret(ctx.db)) as b:
            yield feas.ImapMail(b.imap)
    return cm()


def _eas_send(sender: str, msg, rcpts: List[str]) -> None:
    fwebmail.send(sender, msg, rcpts)


def _eas_deliver_for(addr: str):
    def deliver(msg, rcpts: List[str], save: bool, sender: str) -> None:
        now = time.time()
        sent = [t for t in _WEBMAIL_SENT.get(addr, []) if now - t < 3600]
        if len(sent) + len(rcpts) > 200:                  # the same limit as the webmail: 200 recipients per hour
            raise feas.SendFailed(115, "sending limit reached")
        _WEBMAIL_SENT[addr] = sent + [now] * len(rcpts)
        try:
            _eas_send(sender, msg, rcpts)
        except fwebmail.MailboxError as e:
            raise feas.SendFailed(110, str(e))
        if save:
            try:
                with _eas_mailbox(addr) as m:
                    m.append(m.role("sent"), msg.as_bytes())
            except Exception as e:  # noqa: BLE001
                log.info("ActiveSync: Kopie in „Gesendet“ fehlgeschlagen: %s", e)
    return deliver


def _gal(query: str) -> List[Dict[str, str]]:
    """Global address list for ActiveSync (Search GAL, ResolveRecipients): the mailboxes of this server."""
    q = str(query or "").strip().lower()
    if not q:
        return []
    out = []
    for r in ctx.db.q("SELECT username, display_name FROM users WHERE disabled = 0 ORDER BY username COLLATE NOCASE"):
        u = dict(r)
        addr = _mail_address(u)
        if not addr:
            continue
        name = u.get("display_name") or u["username"]
        if q in name.lower() or q in addr.lower() or q in u["username"].lower():
            first, _, last = name.partition(" ")
            out.append({"name": name, "email": addr, "alias": u["username"], "first": first, "last": last})
        if len(out) >= 100:
            break
    return out


def _eas_account(username: str) -> Optional["feas.Account"]:
    rows = ctx.db.q("SELECT * FROM users WHERE username = ? AND disabled = 0", (username,))
    if not rows:
        return None
    u = dict(rows[0])
    addr = _mail_address(u)
    if not addr:
        return None
    s = ctx.settings.all()
    pim = feas.DavPim(_dav(), u["username"]) if _dav_on() and fdav.available() else None
    try:                                     # 2.49 mailshare: shared mailboxes with „send as“ may be the From, too
        send_as = [o["address"] for o in mailshare.send_options(ctx.db, s, u) if o["mode"] == "as"]
    except Exception:  # noqa: BLE001
        send_as = []
    return feas.Account(username=u["username"], address=addr, name=u.get("display_name") or u["username"],
                        addresses=mailcfg.sender_addresses(ctx.db, s, u["username"]) or [addr],
                        mail=lambda: _eas_mailbox(addr), pim=pim, deliver=_eas_deliver_for(addr), gal=_gal,
                        zone=s.get("mail.timezone") or "Europe/Berlin", extra={"send_as": send_as})


def _eas_engine(acct, dev_id: int, version: str, params: Dict[str, str], pk: str) -> "feas.Engine":
    rows = ctx.db.q("SELECT * FROM eas_devices WHERE id = ?", (dev_id,))
    return feas.Engine(ctx.db, acct, dict(rows[0]) if rows else {"id": dev_id}, version, params, pk)


async def _eas_ping(request: Request, acct, dev: Dict[str, Any], version: str, params: Dict[str, str], pk: str, data: bytes) -> Response:
    eng = _eas_engine(acct, dev["id"], version, params, pk)
    block = eng.policy_block("Ping")
    if block:
        return Response(block[2], status_code=block[0], headers={**EAS_HEADERS, **block[1]})
    try:
        req = feas.decode(data) if data else None
    except feas.WBXMLError:
        return Response(status_code=400)
    hb, folders = feas.parse_ping(req)
    try:
        saved = json.loads(dev.get("ping") or "{}")
    except ValueError:
        saved = {}
    hb = hb or saved.get("hb")
    folders = folders or saved.get("folders") or []
    ans = lambda *a, **k: Response(feas.ping_answer(*a, **k), headers={**EAS_HEADERS, "Content-Type": feas.CT})  # noqa: E731
    if hb and hb < feas.HEARTBEAT_MIN:
        return ans(5, heartbeat=feas.HEARTBEAT_MIN)
    if hb and hb > feas.HEARTBEAT_MAX:
        return ans(5, heartbeat=feas.HEARTBEAT_MAX)
    if not hb or not folders:
        return ans(3)
    if len(folders) > feas.MAX_PING_FOLDERS:
        return ans(6, max_folders=feas.MAX_PING_FOLDERS)
    ctx.db.x("UPDATE eas_devices SET ping = ? WHERE id = ?", (json.dumps({"hb": hb, "folders": folders}), dev["id"]))
    gen = _EAS_PING[dev["id"]] = _EAS_PING.get(dev["id"], 0) + 1
    deadline = time.monotonic() + hb - 10

    def check():
        e = _eas_engine(acct, dev["id"], version, params, pk)
        try:
            return e.ping_check(folders)
        finally:
            e.close()
    while True:
        try:
            status, changed = await asyncio.to_thread(check)
        except (fwebmail.MailboxError, feas.EASError, imaplib_error()) as e:
            log.info("ActiveSync Ping %s: %s", acct.username, e)
            return Response(status_code=503, headers={"Retry-After": "60"})
        if status != 1:
            return ans(status, changed)
        if _EAS_PING.get(dev["id"]) != gen or time.monotonic() >= deadline or await request.is_disconnected():
            return ans(1)
        await asyncio.sleep(max(1.0, min(20.0, deadline - time.monotonic())))


def imaplib_error():
    import imaplib
    return imaplib.IMAP4.error


@app.api_route("/microsoft-server-activesync", methods=["OPTIONS", "POST", "GET"])
async def eas_gate(request: Request):
    """📱 Exchange ActiveSync – mail, calendar and contacts for phones and Outlook (eas.py)."""
    if not _eas_on():
        return Response("ActiveSync is not switched on on this server.", status_code=404)
    ip = ip_of(request)
    user = await asyncio.to_thread(_dav_login, request.headers.get("authorization", ""), ip, "activesync")
    if not user:
        return Response("Login with the N8M user name (or mail address) and password.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="N8 Mail ActiveSync", charset="UTF-8"'})
    if request.method in ("OPTIONS", "GET"):
        return Response(status_code=200, headers={**EAS_HEADERS, "MS-ASProtocolVersions": feas.VERSIONS,
                        "MS-ASProtocolCommands": feas.COMMANDS, "Allow": "OPTIONS,POST", "Public": "OPTIONS,POST"})
    acct = await asyncio.to_thread(_eas_account, user)
    if acct is None:
        return Response("No mailbox for this user.", status_code=403)
    loop = asyncio.get_running_loop()               # 2.55: Oof set on the phone → the mail server gets the new Sieve script
    acct.extra["filters_changed"] = lambda: loop.call_soon_threadsafe(_mail_users_changed)
    params = feas.parse_query(request.url.query)
    cmd, dev_id = params.get("Cmd", ""), params.get("DeviceId", "")
    if cmd not in feas.COMMANDS.split(",") or not feas.DEVICE_RE.fullmatch(dev_id):
        return Response("Bad request.", status_code=400)
    version = request.headers.get("ms-asprotocolversion") or params.get("ProtocolVersion") or "14.1"
    data = await request.body()
    if len(data) > 40 * 1024 * 1024:
        return Response(status_code=413)
    dev = await asyncio.to_thread(feas.touch_device, ctx.db, user, dev_id, params.get("DeviceType", ""),
                                  request.headers.get("user-agent", ""), ip, cmd, version)
    if dev.get("blocked"):
        return Response("This device is blocked by the administrator.", status_code=403)
    if dev["first_seen"] == dev["last_seen"]:
        ctx.auth.audit("activesync_device", user, f"{params.get('DeviceType', '')} {dev_id}"[:200], ip)
    pk = request.headers.get("x-ms-policykey") or params.get("PolicyKey", "")
    if cmd == "Ping":
        return await _eas_ping(request, acct, dev, version, params, pk, data)
    deadline = None
    while True:
        eng = _eas_engine(acct, dev["id"], version, params, pk)
        try:
            st, hdrs, out = await asyncio.to_thread(eng.run, cmd, data)
        except (fwebmail.MailboxError, imaplib_error()) as e:
            log.info("ActiveSync %s %s: Postfach nicht erreichbar: %s", user, cmd, e)
            return Response(status_code=503, headers={"Retry-After": "60"})
        except Exception:  # noqa: BLE001
            log.exception("ActiveSync %s %s", user, cmd)
            return Response(status_code=500)
        # Sync with Wait / HeartbeatInterval: hold the answer until something changes (like Ping)
        if cmd == "Sync" and eng.idle and eng.wait and st == 200:
            if deadline is None:
                deadline = time.monotonic() + max(60, min(eng.wait, feas.HEARTBEAT_MAX)) - 10
            if time.monotonic() < deadline and not await request.is_disconnected():
                await asyncio.sleep(max(1.0, min(20.0, deadline - time.monotonic())))
                data = b""                  # the device's last Sync request (stored) – the same sync keys
                continue
        return Response(out, status_code=st, headers={**EAS_HEADERS, **hdrs})


# ---------------------------------------------------------------- 🧭 Exchange Web Services (2.56)
def _ews_on() -> bool:
    s = ctx.settings.all()
    return bool(s.get("mail.enabled") and s.get("mail.ews", True) and mailcfg.domains(s))


def _ews_url(addr: str) -> str:
    return f"https://{_exchange_host_for(addr)}{_https_port_suffix()}/EWS/Exchange.asmx"


EWS_AUTH = {"WWW-Authenticate": 'Basic realm="N8 Mail EWS", charset="UTF-8"'}


@app.api_route("/ews/exchange.asmx", methods=["GET", "POST", "OPTIONS"])
async def ews_gate(request: Request):
    """🧭 Exchange Web Services – mail programs with an Exchange (EWS) account (ews.py)."""
    if not _ews_on():
        return Response("EWS is not switched on on this server.", status_code=404)
    ip = ip_of(request)
    user = await asyncio.to_thread(_dav_login, request.headers.get("authorization", ""), ip, "ews")
    if not user:
        return Response("Login with the mail address (or dashboard user name) and the password.", status_code=401, headers=EWS_AUTH)
    if request.method != "POST":
        return Response("N8 Mail – Exchange Web Services", status_code=200, media_type="text/plain; charset=utf-8",
                        headers={"Allow": "GET,POST,OPTIONS"})
    acct = await asyncio.to_thread(_eas_account, user)
    if acct is None:
        return Response("No mailbox for this user.", status_code=403)
    data = await request.body()
    if len(data) > fews.MAX_BODY:
        return Response(status_code=413)
    rows = ctx.db.q("SELECT id FROM users WHERE username = ?", (user,))
    loop = asyncio.get_running_loop()
    svc = fews.Service(ctx.db, acct, rows[0]["id"] if rows else None,
                       filters_changed=lambda: loop.call_soon_threadsafe(_mail_users_changed))
    try:
        st, out = await asyncio.to_thread(svc.handle, data)
    except (fwebmail.MailboxError, imaplib_error()) as e:
        log.info("EWS %s: Postfach nicht erreichbar: %s", user, e)
        return Response(fews.fault("ErrorMailboxStoreUnavailable", "The mailbox is not reachable right now."), status_code=503,
                        media_type="text/xml; charset=utf-8", headers={"Retry-After": "60"})
    except Exception:  # noqa: BLE001
        log.exception("EWS %s", user)
        return Response(fews.fault("ErrorInternalServerError", "Internal error."), status_code=500, media_type="text/xml; charset=utf-8")
    return Response(out, status_code=st, media_type="text/xml; charset=utf-8")


@app.post("/autodiscover/autodiscover.svc")
@app.post("/autodiscover/autodiscover.svc/{rest:path}")
async def autodiscover_soap(request: Request, rest: str = ""):
    """🔎 SOAP Autodiscover (GetUserSettings) – EWS programs get the EWS address."""
    if not _ad_on() or not _ews_on():
        return Response("Not found.", status_code=404)
    user = await asyncio.to_thread(_dav_login, request.headers.get("authorization", ""), ip_of(request), "autodiscover")
    if not user:
        return Response("Login with your mail address and password.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="N8 Mail Autodiscover", charset="UTF-8"'})
    data = await request.body()
    if len(data) > 64 * 1024:
        return Response(status_code=413)
    s = ctx.settings.all()
    rows = ctx.db.q("SELECT * FROM users WHERE username = ?", (user,))
    u = dict(rows[0]) if rows else {}
    mine = {a.lower() for a in mailcfg.sender_addresses(ctx.db, s, user)} | ({_mail_address(u).lower()} if u and _mail_address(u) else set())

    def resolve(addr: str):
        if addr.lower() not in mine:
            return None
        return {"name": u.get("display_name") or user, "ews": _ews_url(addr), "eas": _eas_url(addr) if _eas_on() else "",
                "host": _mail_host_for(addr), "id": hashlib.sha1(addr.lower().encode()).hexdigest()}
    return Response(fews.autodiscover_soap(data, resolve), media_type="text/xml; charset=utf-8")


@app.api_route("/autodiscover/autodiscover.xml", methods=["GET", "POST"])
async def autodiscover_pox(request: Request):
    """🔎 Exchange Autodiscover (POX): Outlook gets IMAP/SMTP, phones the ActiveSync address."""
    xml = lambda t, code=200: Response(t, status_code=code, media_type="text/xml; charset=utf-8")  # noqa: E731
    if not _ad_on():
        return xml(fad.error(600, "Autodiscover is not switched on"), 404)
    data = await request.body() if request.method == "POST" else b""
    mail, schema = fad.parse_request(data)
    user = await asyncio.to_thread(_dav_login, request.headers.get("authorization", ""), ip_of(request), "autodiscover")
    if not user:
        return Response("Login with your mail address and password.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="N8 Mail Autodiscover", charset="UTF-8"'})
    rows = ctx.db.q("SELECT * FROM users WHERE username = ?", (user,))
    u = dict(rows[0]) if rows else None
    addr = _mail_address(u) if u else ""
    if not addr:
        return xml(fad.error(500, "No mailbox for this user"))
    mine = {a.lower() for a in mailcfg.sender_addresses(ctx.db, ctx.settings.all(), user)} | {addr.lower()}
    if mail and mail.lower() not in mine:
        return xml(fad.error(500, "The address does not belong to this login", schema))
    name = u.get("display_name") or user
    if schema == fad.MOBILE:
        if not _eas_on():
            return xml(fad.error(600, "ActiveSync is not switched on", fad.MOBILE))
        return xml(fad.mobilesync(mail or addr, name, _eas_url(mail or addr)))
    if schema in (fad.OUTLOOK, ""):
        return xml(fad.outlook(mail or addr, name, _mail_host_for(mail or addr)))
    return xml(fad.error(600, "Invalid Request", schema))


@app.get("/autodiscover/autodiscover.json")
@app.get("/autodiscover/autodiscover.json/v1.0/{address}")
async def autodiscover_json(request: Request, address: str = ""):
    """🔎 Autodiscover v2 (JSON) – public addresses only, no login."""
    if not _ad_on():
        return JSONResponse({"ErrorCode": "NotFound", "ErrorMessage": "Autodiscover is not switched on"}, status_code=404)
    q = {k.lower(): v for k, v in request.query_params.items()}
    address = address or q.get("email", "")
    proto = q.get("protocol", "")
    if address and not fad.EMAIL_RE.fullmatch(address):
        return JSONResponse({"ErrorCode": "InvalidUser", "ErrorMessage": "Invalid address"}, status_code=400)
    if proto.lower() == "activesync" and not _eas_on():
        return JSONResponse({"ErrorCode": "InvalidProtocol", "ErrorMessage": "ActiveSync is not switched on"}, status_code=400)
    doms = mailcfg.domains(ctx.settings.all())
    host = _exchange_host_for(address or (f"x@{doms[0]}" if doms else ""))
    if proto.lower() == "ews" and not _ews_on():
        return JSONResponse({"ErrorCode": "InvalidProtocol", "ErrorMessage": "EWS is not switched on"}, status_code=400)
    code, out = fad.json_v2(proto, f"https://{host}{_https_port_suffix()}", f"https://{host}{_https_port_suffix()}/Microsoft-Server-ActiveSync",
                            f"https://{host}{_https_port_suffix()}/EWS/Exchange.asmx")
    return JSONResponse(out, status_code=code)


@app.get("/mail/config-v1.1.xml")
@app.get("/.well-known/autoconfig/mail/config-v1.1.xml")
async def autoconfig_xml(request: Request):
    """🔎 Mozilla Autoconfig – Thunderbird, K-9, Evolution …"""
    if not _ad_on():
        return Response("Not found.", status_code=404)
    s = ctx.settings.all()
    doms = mailcfg.domains(s)
    mail = str(request.query_params.get("emailaddress") or "")
    host = (request.headers.get("host") or "").split(":")[0].lower()
    d = mail.split("@")[-1].lower() if "@" in mail else (host[len("autoconfig."):] if host.startswith("autoconfig.") else doms[0])
    if d not in doms:
        return Response("Unknown mail domain.", status_code=404)
    return Response(fad.autoconfig(d, _mail_host_for(f"x@{d}"), s.get("dashboard.title") or d), media_type="text/xml; charset=utf-8")


@app.get("/api/mail/devices")
async def mail_devices(request: Request):
    """📱 The own ActiveSync devices and the addresses for setting up phones and Outlook."""
    u, addr = _need_mail(request)
    return {"activesync": _eas_on(), "autodiscover": _ad_on(), "url": _eas_url(addr), "server": _mail_host_for(addr),
            "ews": _ews_url(addr) if _ews_on() else "",
            "address": addr, "user": u["username"], "dav": _dav_on() and fdav.available(),
            "items": await asyncio.to_thread(feas.devices, ctx.db, u["username"])}


@app.delete("/api/mail/devices/{dev_id}")
async def mail_device_remove(dev_id: int, request: Request):
    u, _ = _need_mail(request)
    if not await asyncio.to_thread(feas.device_remove, ctx.db, dev_id, u["username"]):
        raise HTTPError(404, "No such device.")
    ctx.auth.audit("activesync_device_removed", u["username"], f"#{dev_id}", ip_of(request))
    return {"ok": True}


@app.get("/api/mail/mobileconfig")
async def mail_mobileconfig(request: Request):
    """📱 Apple profile (.mobileconfig) for iPhone, iPad and Mac – ActiveSync, or IMAP/SMTP with CalDAV/CardDAV."""
    u, addr = _need_mail(request)
    s = ctx.settings.all()
    eas = request.query_params.get("type", "eas") == "eas" and _eas_on()
    host = _exchange_host_for(addr) + _https_port_suffix()
    dav = (s.get("https.domain") or _mail_host_for(addr)) if _dav_on() and fdav.available() else None
    text = fad.mobileconfig(addr, u.get("display_name") or u["username"], host, eas, _mail_host_for(addr),
                            s.get("dashboard.title") or "N8 Mail", dav)
    return Response(text, media_type="application/x-apple-aspen-config",
                    headers={"Content-Disposition": f'attachment; filename="{addr.split("@")[0]}-{"activesync" if eas else "imap"}.mobileconfig"'})


@app.get("/api/admin/mail/devices")
async def admin_mail_devices(request: Request):
    need_admin(request)
    s = ctx.settings.all()
    try:
        waiting = set(json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]"))
    except ValueError:
        waiting = set()
    doms = [{"domain": d, "eas": _eas_url(f"x@{d}"), "ews": _ews_url(f"x@{d}") if _ews_on() else "", "autodiscover": f"https://autodiscover.{d}/autodiscover/autodiscover.xml",
             "autoconfig": f"https://autoconfig.{d}/mail/config-v1.1.xml", "exchange": mailcfg.exchange_host(s, d),
             "exchange_autodiscover": (f"https://{mailcfg.exchange_host(s, d)}{_https_port_suffix()}/autodiscover/autodiscover.xml"
                                       if mailcfg.exchange_host(s, d) else ""),
             "waiting": sorted(n for n in waiting if n in (f"autodiscover.{d}", f"autoconfig.{d}", mailcfg.host_of(d), mailcfg.exchange_host(s, d)))}
            for d in mailcfg.domains(s)]
    return {"activesync": _eas_on(), "autodiscover": _ad_on(), "domains": doms, "fields": [f for f in ctx.settings.describe_section("mail")
            if f["key"] in ("mail.activesync", "mail.ews", "mail.autodiscover", "mail.exchange_host", "mail.timezone")],
            "items": await asyncio.to_thread(feas.devices, ctx.db)}


@app.post("/api/admin/mail/devices/{dev_id}")
async def admin_mail_device(dev_id: int, request: Request):
    u = need_admin(request)
    b = await body(request)
    act = str(b.get("action") or "")
    if act in ("block", "unblock"):
        ok = await asyncio.to_thread(feas.device_block, ctx.db, dev_id, act == "block")
    elif act == "remove":
        ok = await asyncio.to_thread(feas.device_remove, ctx.db, dev_id)
    else:
        raise HTTPError(400, "Unknown action.")
    if not ok:
        raise HTTPError(404, "No such device.")
    ctx.auth.audit(f"activesync_device_{act}", u["username"], f"#{dev_id}", ip_of(request))
    return {"ok": True, "items": await asyncio.to_thread(feas.devices, ctx.db)}


@app.get("/dav-feed/{token}.ics")
async def dav_feed(token: str):
    """Read-only ICS subscription (e.g. Outlook „Add calendar → From internet“) – secret link per user."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token) or not _dav_on():
        raise HTTPError(404, "Not found.")
    user = ctx.db.kv_get(f"dav.feed.{token}", "")
    if not user:
        raise HTTPError(404, "Not found.")
    text = await _davcall(_dav().raw_calendar, user)
    if not text.strip():
        text = f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:{fdav.PRODID}\r\nEND:VCALENDAR\r\n"
    return Response(text, media_type="text/calendar; charset=utf-8", headers={"Cache-Control": "no-store",
                    "Content-Disposition": 'inline; filename="kalender.ics"'})


@app.get("/api/mail/dav")
async def mail_dav_info(request: Request):
    u, addr = _need_dav(request)
    base = _web_base().rstrip("/")
    tok = ctx.db.kv_get(f"dav.feedof.{u['username']}", "")
    return {"base": f"{base}/dav/", "caldav": f"{base}/dav/{u['username']}/{fdav.CAL}/", "carddav": f"{base}/dav/{u['username']}/{fdav.BOOK}/",
            "user": u["username"], "address": addr, "feed": f"{base}/dav-feed/{tok}.ics" if tok else ""}


@app.post("/api/mail/dav/feed")
async def mail_dav_feed(request: Request):
    u, _ = _need_dav(request)
    b = await body(request)
    old = ctx.db.kv_get(f"dav.feedof.{u['username']}", "")
    if old:
        ctx.db.x("DELETE FROM kv WHERE key = ?", (f"dav.feed.{old}",))
        ctx.db.kv_set(f"dav.feedof.{u['username']}", "")
    if b.get("action") == "off":
        return {"ok": True, "feed": ""}
    tok = fdav.new_feed_token()
    ctx.db.kv_set(f"dav.feed.{tok}", u["username"])
    ctx.db.kv_set(f"dav.feedof.{u['username']}", tok)
    ctx.auth.audit("dav_feed", u["username"], "new ICS link", ip_of(request))
    return {"ok": True, "feed": f"{_web_base().rstrip('/')}/dav-feed/{tok}.ics"}


@app.get("/api/mail/contacts")
async def mail_contacts(request: Request):
    u, _ = _need_dav(request)
    return {"items": await _davcall(_dav().contacts, u["username"])}


@app.post("/api/mail/contacts")
async def mail_contact_save(request: Request):
    u, _ = _need_dav(request)
    b = await body(request)
    return {"ok": True, "item": await _davcall(_dav().contact_save, u["username"], b)}


@app.delete("/api/mail/contacts/{uid}")
async def mail_contact_delete(uid: str, request: Request):
    u, _ = _need_dav(request)
    if not await _davcall(_dav().contact_delete, u["username"], uid):
        raise HTTPError(404, "No such contact.")
    return {"ok": True}


@app.post("/api/mail/contacts/import")
async def mail_contacts_import(request: Request):
    u, _ = _need_dav(request)
    b = await body(request)
    text = str(b.get("text") or "")
    if len(text) > 5 * 1024 * 1024 or "BEGIN:VCARD" not in text.upper():
        raise HTTPError(400, "Please choose a vCard file (.vcf).")
    n = await _davcall(_dav().contacts_import, u["username"], text)
    return {"ok": True, "message": f"{n} Kontakte importiert", "count": n}


@app.get("/api/mail/contacts/export")
async def mail_contacts_export(request: Request):
    u, _ = _need_dav(request)
    text = await _davcall(_dav()._get, u["username"], fdav.BOOK)
    return Response(text, media_type="text/vcard; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="kontakte.vcf"'})


@app.get("/api/mail/calendar")
async def mail_calendar(request: Request, start: str, end: str, cal: str = ""):
    _, _, dav_user, _, _ = _cal_access(request, cal, "read")
    try:
        a = datetime.fromisoformat(start.replace("Z", "+00:00"))
        z = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPError(400, "Invalid time range.")
    a, z = (a if a.tzinfo else a.astimezone()), (z if z.tzinfo else z.astimezone())
    if (z - a).days > 400:
        raise HTTPError(400, "At most one year at a time.")
    return {"items": await _davcall(_dav().events, dav_user, a, z)}


@app.get("/api/mail/calendars")
async def mail_calendars(request: Request):
    """🔑 2.49: the own calendar and every calendar shared with the user (with the rights)."""
    u, _ = _need_dav(request)
    base = _web_base().rstrip("/")
    items = await asyncio.to_thread(mailshare.calendars_for, ctx.db, ctx.settings.all(), u)
    return {"items": [{**c, "caldav": f"{base}/dav/{c['dav']}/{fdav.CAL}/"} for c in items]}


@app.get("/api/mail/calendar/export")
async def mail_calendar_export(request: Request, cal: str = ""):
    _, _, dav_user, _, _ = _cal_access(request, cal, "read")
    text = await _davcall(_dav().raw_calendar, dav_user)
    return Response(text, media_type="text/calendar; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="kalender.ics"'})


async def _invite(u, addr: str, ev: Dict[str, Any], method: str, rcpts: List[Dict[str, Any]], note: str = "",
                  org: Optional[Tuple[str, str]] = None) -> int:
    """📅 iMIP: one mail with text/calendar;method=… to the attendees (Outlook, Gmail, Apple, Thunderbird show the buttons).
    2.49: org = organizer of a shared calendar – the mail goes out „on behalf of“ it."""
    me = (u.get("display_name") or u["username"], addr)
    if org and org[0].lower() != addr.lower():
        addr, name, sender = org[0], org[1], me
    else:
        name, sender = me[0], None
    to = [a["email"] for a in rcpts if fdav.EMAIL_RE.match(str(a.get("email") or "")) and a["email"].lower() != addr.lower()]
    if not to:
        return 0
    cal = fdav.ical(ev, (addr, name), method)
    when = str(ev.get("start") or "")[:16].replace("T", " ")
    word = {"REQUEST": "Einladung" if not ev.get("sequence") else "Geänderte Einladung", "CANCEL": "Abgesagt"}[method]
    text = f"{word}: {ev.get('summary')}\nWann: {when}\n" + (f"Wo: {ev['location']}\n" if ev.get("location") else "") + \
           (f"\n{ev['description']}\n" if ev.get("description") else "") + (f"\n{note}\n" if note else "") + \
           f"\nOrganisator: {name} <{addr}>\n"
    await _deliver(me[1], addr, name, {"to": ", ".join(to), "subject": f"{word}: {ev.get('summary')} ({when})", "text": text,
                                       "ics": {"method": method, "text": cal}}, store=me[1], sender=sender)
    return len(to)


@app.post("/api/mail/calendar")
async def mail_event_save(request: Request):
    b = await body(request)
    u, addr, dav_user, org, _ = _cal_access(request, str(b.get("cal") or ""), "write")
    ev = b.get("event") if isinstance(b.get("event"), dict) else b
    ev = {k: v for k, v in ev.items() if k != "cal"}
    old = await _davcall(_dav().event, dav_user, str(ev.get("uid") or "")) if ev.get("uid") else None
    saved, _ = await _davcall(_dav().event_save, dav_user, ev, org)
    n = 0
    if b.get("notify", True) and saved.get("attendees"):
        n = await _invite(u, addr, saved, "REQUEST", saved["attendees"], org=org)
        gone = [a for a in (old or {}).get("attendees", []) if a["email"].lower() not in {x["email"].lower() for x in saved["attendees"]}]
        if gone:
            await _invite(u, addr, {**saved, "attendees": gone}, "CANCEL", gone, org=org)
    return {"ok": True, "item": saved, "message": f"Gespeichert – Einladung an {n} Teilnehmer gesendet" if n else "Gespeichert"}


@app.delete("/api/mail/calendar/{uid}")
async def mail_event_delete(uid: str, request: Request, notify: int = 1, cal: str = ""):
    u, addr, dav_user, org, _ = _cal_access(request, cal, "delete")
    ev = await _davcall(_dav().event, dav_user, uid)
    if not ev:
        raise HTTPError(404, "No such event.")
    own = {a.lower() for a in mailcfg.sender_addresses(ctx.db, ctx.settings.all(), u["username"])} | {org[0].lower()}
    mine = not ev.get("organizer") or ev["organizer"]["email"].lower() in own
    if notify and mine and ev.get("attendees"):
        await _invite(u, addr, {**ev, "sequence": ev["sequence"] + 1}, "CANCEL", ev["attendees"], org=org)
    await _davcall(_dav().event_delete, dav_user, uid)
    return {"ok": True}


@app.post("/api/mail/invite")
async def mail_invite_respond(request: Request):
    """Answer an invitation from a mail: ACCEPTED / TENTATIVE / DECLINED (→ REPLY to the organizer), or take over a REPLY/CANCEL."""
    u, addr = _need_dav(request)
    b = await body(request)
    folder, uid = str(b.get("folder") or "INBOX"), int(b.get("uid") or 0)
    msg = await _box(addr, lambda x: x.message(folder, uid))
    inv = msg.get("invite")
    if not inv:
        raise HTTPError(400, "This mail has no invitation.")
    ev, method, user = inv["event"], inv["method"], u["username"]
    if method == "REPLY":
        r = await _davcall(fdav.apply_reply, _dav(), user, inv)
        return {"ok": True, "message": "Antwort im Kalender eingetragen" if r else "Der Termin ist nicht (mehr) in deinem Kalender"}
    if method == "CANCEL":
        await _davcall(_dav().event_delete, user, ev["uid"])
        return {"ok": True, "message": "Termin aus dem Kalender entfernt"}
    ps = str(b.get("partstat") or "").upper()
    if ps not in ("ACCEPTED", "TENTATIVE", "DECLINED"):
        raise HTTPError(400, "Please choose accept, tentative or decline.")
    org = ev.get("organizer") or {}
    if not org.get("email"):
        raise HTTPError(400, "The invitation has no organizer.")
    mine = {a.lower() for a in mailcfg.sender_addresses(ctx.db, ctx.settings.all(), user)}
    me = next((a for a in ev["attendees"] if a["email"].lower() in mine), None) or {"email": addr, "name": u.get("display_name") or user}
    for a in ev["attendees"]:
        if a is me:
            a["partstat"] = ps
    if ps == "DECLINED":
        await _davcall(_dav().event_delete, user, ev["uid"])
    else:
        await _davcall(_dav().event_store_raw, user, ev["uid"], fdav.ical(ev, (org["email"], org.get("name") or "")))
    reply = fdav.ical({**ev, "attendees": [{**me, "partstat": ps}]}, (org["email"], org.get("name") or ""), "REPLY", me["email"], ps)
    word = {"ACCEPTED": "Zugesagt", "TENTATIVE": "Vorläufig", "DECLINED": "Abgelehnt"}[ps]
    name = u.get("display_name") or user
    comment = str(b.get("comment") or "")[:2000]
    await _deliver(addr, me["email"].lower() if me["email"].lower() in mine else addr, name, {
        "to": org["email"], "subject": f"{word}: {ev.get('summary')}",
        "text": f"{name} hat die Einladung „{ev.get('summary')}“ beantwortet: {word}.\n" + (f"\n{comment}\n" if comment else ""),
        "ics": {"method": "REPLY", "text": reply}})
    return {"ok": True, "message": f"{word} – Antwort an {org['email']} gesendet", "partstat": ps}


@app.post("/api/mail/act")
async def mail_act(request: Request):
    b = await body(request)
    folder, uids, act = str(b.get("folder") or "INBOX"), [int(x) for x in (b.get("uids") or [])][:500], str(b.get("action") or "")
    _, _, addr, rights = _box_access(request, str(b.get("box") or ""), "read")
    need = {"delete": {"delete"}, "move": {"write", "delete"}, "spam": {"write", "delete"}, "inbox": {"write", "delete"}}.get(act, {"write"})
    if not need <= rights:
        raise HTTPError(403, "You have no permission for this in this mailbox.")
    if not uids:
        raise HTTPError(400, "Nothing selected.")
    if act in ("seen", "unseen", "flag", "unflag"):
        add = {"seen": ["seen"], "flag": ["flagged"]}.get(act, [])
        rem = {"unseen": ["seen"], "unflag": ["flagged"]}.get(act, [])
        await _box(addr, lambda x: x.flags(folder, uids, add, rem))
        return {"ok": True}
    if act == "delete":
        r = await _box(addr, lambda x: x.delete(folder, uids))
        return {"ok": True, "result": r}
    if act in ("move", "spam", "inbox"):
        def mv(x):
            to = str(b.get("to") or "") if act == "move" else (x.role_folder("junk") if act == "spam" else "INBOX")
            x.move(folder, uids, to)
        await _box(addr, mv)
        return {"ok": True}
    raise HTTPError(400, "Unknown action.")


# ---------------------------------------------------------------- 📂 2.68: folders like Exchange – top level and anywhere below
FOLDER_ACTS = {"create": {"write"}, "rename": {"write", "delete"}, "move": {"write", "delete"}, "delete": {"delete"},
               "empty": {"delete"}, "read_all": {"write"}}


@app.post("/api/mail/folder")
async def mail_folder(request: Request):
    """Create (on the top level or below any folder), rename, move, delete (into „Deleted items“, there for good), empty
    a folder, mark all as read. The same rights as for the messages: own mailbox, or a shared one with „Change“/„Delete“."""
    b = await body(request)
    act = str(b.get("action") or "")
    if act not in FOLDER_ACTS:
        raise HTTPError(400, "Unknown action.")
    u, own, addr, rights = _box_access(request, str(b.get("box") or ""), "read")
    if not FOLDER_ACTS[act] <= rights:
        raise HTTPError(403, "You have no permission for this in this mailbox.")
    folder, parent = str(b.get("folder") or ""), str(b.get("parent") or "")
    for n in (folder, parent):
        if n and not fwebmail.FOLDER_RE.fullmatch(n):
            raise HTTPError(400, "Folder not found")
    if act != "create" and not folder:
        raise HTTPError(400, "Choose a folder")

    def work(x):
        before = x._list_raw() if act in ("rename", "move", "delete") else []
        if act == "create":
            r = x.create_folder(parent, str(b.get("name") or ""))
        elif act in ("rename", "move"):
            r = x.rename_folder(folder, str(b.get("name")) if act == "rename" else None, parent if act == "move" else None)
        elif act == "delete":
            r = x.delete_folder(folder)
        elif act == "empty":
            r = x.empty_folder(folder)
        else:
            r = {"count": x.read_all(folder)}
        sep = next((f["sep"] for f in before if f["sep"]), ".")
        old, new = r.get("old"), (r.get("name") if r.get("result") != "deleted" else "")
        pairs = [(n, new + n[len(old):]) for n in (f["name"] for f in before) if new and old and old != new and (n == old or n.startswith(old + sep))]
        return r, pairs, old, new, sep
    r, pairs, old, new, sep = await _box(addr, work)
    if pairs and addr.lower() == own.lower():
        # the own mailbox: rules follow the folder, phones keep the folder ids (ActiveSync)
        if await asyncio.to_thread(mailrules.folder_renamed, ctx.db, u["id"], old, new, sep):
            _mail_users_changed()
        await asyncio.to_thread(feas.fmap_renamed, ctx.db, u["username"], pairs)
    folders = await _box(addr, lambda x: x.folders())
    return {"ok": True, **{k: v for k, v in r.items() if k in ("name", "old", "result", "count", "label", "parent")}, "folders": folders}


# ---------------------------------------------------------------- 🔑 permissions, shared mailboxes and groups (2.49, mailshare.py)
def _share_target(request: Request, kind: str, ref: str):
    u, addr = _need_mail(request)
    if kind not in mailshare.RIGHTS or not mailshare.REF_RE.fullmatch(str(ref or "")):
        raise HTTPError(400, "Invalid mailbox or calendar.")
    s = ctx.settings.all()
    o = mailshare.owners(ctx.db, s).get(ref)
    if not o:
        raise HTTPError(404, "No such mailbox.")
    if not mailshare.can_manage(ctx.db, s, u, kind, ref, is_admin(u)):
        raise HTTPError(403, "Only the owner (or someone with „manage“) gives permissions here.")
    return u, s, o


@app.get("/api/mail/shares")
async def mail_shares(request: Request, kind: str = "box", ref: str = ""):
    """Who may do what in a mailbox or calendar – plus the people and groups that can be chosen."""
    u, s, o = _share_target(request, kind, ref)
    people = [{"grantee": f"u:{b['id']}", "label": (b["display_name"] + f" ({b['username']})") if b["display_name"] else b["username"],
               "address": b["address"]} for b in mailcfg.mailboxes(ctx.db, s)["boxes"] if b["address"] and not b["disabled"]
              and f"u:{b['id']}" != ref]
    gr = [{"grantee": f"g:{g['id']}", "label": "👥 " + g["name"], "members": len(g["members"])} for g in mailshare.groups(ctx.db)]
    return {"kind": kind, "ref": ref, "owner": {"address": o["address"], "name": o["name"], "kind": o["kind"]},
            "grants": mailshare.grants(ctx.db, s, kind, ref), "rights": list(mailshare.RIGHTS[kind]),
            "presets": [{"id": i, "label": l, "rights": r} for i, l, r in mailshare.PRESETS[kind]],
            "people": people, "groups": gr}


@app.post("/api/mail/shares")
async def mail_share_set(request: Request):
    b = await body(request)
    kind, ref, grantee = str(b.get("kind") or ""), str(b.get("ref") or ""), str(b.get("grantee") or "")
    u, s, o = _share_target(request, kind, ref)
    before = {g["grantee"]: g["rights"] for g in mailshare.grants(ctx.db, s, kind, ref)}.get(grantee, [])
    try:
        r = mailshare.set_grant(ctx.db, kind, ref, grantee, b.get("rights") or [], u["username"])
    except mailshare.ShareError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_share", u["username"], f"{kind} {o['address']} → {grantee}: {','.join(r) or '–'}", ip_of(request))
    if kind == "box" and ("send_as" in r) != ("send_as" in before):
        _mail_users_changed()                       # mail programs: Postfix learns who may send as this mailbox
    return {"ok": True, "rights": r, "grants": mailshare.grants(ctx.db, s, kind, ref),
            "message": "Berechtigung gespeichert" if r else "Berechtigung entfernt"}


@app.get("/api/admin/mail/shared")
async def admin_mail_shared(request: Request):
    need_admin(request)
    s = ctx.settings.all()
    return {"items": await asyncio.to_thread(mailshare.shared_list, ctx.db, s), "groups": await asyncio.to_thread(mailshare.groups, ctx.db),
            "users": [{"id": b["id"], "username": b["username"], "display_name": b["display_name"], "address": b["address"]}
                      for b in mailcfg.mailboxes(ctx.db, s)["boxes"] if b["address"]],
            "domain": (mailcfg.domains(s) or [""])[0]}


@app.post("/api/admin/mail/shared")
async def admin_mail_shared_add(request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        item = await asyncio.to_thread(mailshare.shared_create, ctx.db, ctx.settings.all(), str(b.get("local") or ""),
                                       str(b.get("name") or ""), u["username"])
    except mailshare.ShareError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_shared_added", u["username"], item["address"], ip_of(request))
    _mail_users_changed()
    return {"ok": True, "item": item, "message": f"Freigegebenes Postfach {item['address']} angelegt"}


@app.post("/api/admin/mail/shared/{sid}")
async def admin_mail_shared_edit(sid: int, request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        mailshare.shared_update(ctx.db, sid, b)
    except mailshare.ShareError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_shared_changed", u["username"], f"#{sid}", ip_of(request))
    if "disabled" in b:
        _mail_users_changed()
    return {"ok": True}


@app.delete("/api/admin/mail/shared/{sid}")
async def admin_mail_shared_delete(sid: int, request: Request):
    u = need_admin(request)
    if not mailshare.shared_delete(ctx.db, sid):
        raise HTTPError(404, "No such shared mailbox.")
    ctx.auth.audit("mail_shared_deleted", u["username"], f"#{sid}", ip_of(request))
    _mail_users_changed()
    return {"ok": True, "message": "Postfach entfernt – die Mails bleiben auf dem Server, bis das Verzeichnis gelöscht wird"}


@app.post("/api/admin/mail/groups")
async def admin_mail_group_save(request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        g = mailshare.group_save(ctx.db, b)
    except mailshare.ShareError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_group_saved", u["username"], f"{g['name']} ({len(g['members'])})", ip_of(request))
    _mail_users_changed()
    return {"ok": True, "item": g}


@app.delete("/api/admin/mail/groups/{gid}")
async def admin_mail_group_delete(gid: int, request: Request):
    u = need_admin(request)
    if not mailshare.group_delete(ctx.db, gid):
        raise HTTPError(404, "No such group.")
    ctx.auth.audit("mail_group_deleted", u["username"], f"#{gid}", ip_of(request))
    _mail_users_changed()
    return {"ok": True}


_BUILD: Dict[str, Any] = {}


def build_info() -> Dict[str, Any]:
    """Version, commit and date of this installation for the footer (read once)."""
    if not _BUILD:
        v = updater.local_version()
        _BUILD.update(version=v["version"], commit=v["short"], date=v["date"])
    return dict(_BUILD)


@app.get("/api/info")
async def api_info(request: Request):
    u = user_of(request)
    i = info_for(u, request.headers.get("host", ""))
    if not u:
        return {"title": i["title"], "subtitle": i["subtitle"], "product": i["product"], "public": False, "user": None,
                "login_required": True, "setup_needed": i["setup_needed"], "version": __version__, "demo": DEMO}
    if u and _mfa_missing(u):                           # 🛡️ 2.58: the page opens the setup first
        u = {**u, "mfa_setup": True}
    return {**i, "user": u, "build": build_info()}


# ---------------------------------------------------------------- 📜 events of this server (Admin center → System → Ereignisse)
EVENTS: "deque[Dict[str, Any]]" = deque(maxlen=600)


def event(text: str, level: str = "info") -> None:
    EVENTS.append({"ts": time.time(), "level": level, "text": text})


_RESTORED: Dict[str, Any] = {}


# ---------------------------------------------------------------- 🆘 N8 Notzugang 1.0 (same in all N8 systems, n8_emergency.py)
# Admin access for an emergency, set in the N8-Portal and handed out with the portal feed (encrypted and signed with the sync
# key, only the hash). On its first use an admin account with its name is created; revoking it deletes that account.
EM_DISPLAY = "🆘 Notzugang"


def _em_ensure(name: str) -> bool:
    rows = ctx.db.q("SELECT id, display_name FROM users WHERE username = ?", (name,))
    if rows and rows[0]["display_name"] != EM_DISPLAY:
        raise RuntimeError("an own account of this name exists – that one counts, not the emergency access")
    if rows:
        ctx.db.x("UPDATE users SET disabled = 0, role = 'admin' WHERE id = ?", (rows[0]["id"],))
        return False
    from .auth import hash_password
    ctx.db.x("INSERT INTO users (username, password_hash, role, display_name, created_at) VALUES (?,?,?,?,?)",
             (name, hash_password(secrets.token_urlsafe(24)), "admin", EM_DISPLAY, time.time()))
    return True


def _em_drop(name: str) -> None:
    for r in ctx.db.q("SELECT id FROM users WHERE username = ? AND display_name = ?", (name, EM_DISPLAY)):
        ctx.db.x("DELETE FROM sessions WHERE user_id = ?", (r["id"],))
        ctx.db.x("DELETE FROM users WHERE id = ?", (r["id"],))


class _Emergency(n8_emergency.N8Emergency):
    """Opened lazily: the database exists only once the server runs."""
    def __init__(self) -> None:
        super().__init__(lambda: json.loads(ctx.db.kv_get("n8.emergency") or "null"),
                         lambda d: ctx.db.kv_set("n8.emergency", json.dumps(d, ensure_ascii=False)),
                         system="N8M-Groupware", ensure_user=_em_ensure, drop_user=_em_drop,
                         log=lambda lv, t: event(t, "warn" if lv in ("warn", "error") else "info"))


EMERGENCY = _Emergency()


def _em_account(u: Optional[Dict[str, Any]]) -> bool:
    """A user account that the emergency access of the portal has made (no mailbox, no second factor)."""
    return bool(u) and u.get("display_name") == EM_DISPLAY and EMERGENCY.is_user(u.get("username", ""))


@app.get("/api/admin/emergency")
async def emergency_get(request: Request):
    need_admin(request)
    return EMERGENCY.status()


@app.post("/api/admin/emergency")
async def emergency_set(request: Request):
    u = need_admin(request)
    b = await body(request)
    ctx.auth.audit("emergency_accept", u["username"], "an" if b.get("accept", True) else "aus", ip_of(request))
    return await asyncio.to_thread(EMERGENCY.set_accept, bool(b.get("accept", True)))


# ---------------------------------------------------------------- 📰 Portal feed: live box of N8M-Groupware on the N8-Portal (n8feed.py)
# The portal asks (encrypted with the sync key of its widget) for a short summary – mailboxes, devices, state of the mail
# server; with every request the emergency access of the portal arrives. Changes are pushed by this server itself.
FEED_MAX = 64 * 1024
_feed_replay = n8feed.Replay()
_feed_lock = asyncio.Lock()


def _feed_key() -> str:
    s = ctx.settings.all()
    return str(s.get("feed.key") or "") if s.get("feed.enabled") else ""


def _feed_summary_base() -> Dict[str, Any]:
    s = ctx.settings.all()
    st = mailcfg.read_state(DATA)
    mb = mailcfg.mailboxes(ctx.db, s)
    boxes = len([b for b in mb["boxes"] if b.get("hash")])
    dev = ctx.db.q("SELECT COUNT(*) n FROM eas_devices")[0]["n"]
    shared = ctx.db.q("SELECT COUNT(*) n FROM mail_shared")[0]["n"]
    services = st.get("services") or {}
    bad = [k for k, v in services.items() if v not in ("active", "", None)]
    on = bool(s.get("mail.enabled"))
    status = "ok" if on and not bad else "warn" if on else "down"
    txt = "" if status == "ok" else ("Mailserver aus" if not on else "nicht aktiv: " + ", ".join(bad))
    doms = mailcfg.domains(s)
    return n8feed.summary("groupware", s.get("dashboard.title") or "N8M-Groupware", __version__, status, txt,
                          [("Postfächer", boxes), ("Freigegeben", shared), ("Geräte", dev), ("Domains", len(doms))], [], [])


def feed_summary() -> Dict[str, Any]:
    out = _feed_summary_base()
    rep = EMERGENCY.report()
    if rep:
        out["emergency"] = rep                         # 🆘 the portal takes it out – never shown publicly
    return out


FEED_PUSHER = n8feed.Pusher(lambda: _feed_key(), lambda: feed_summary(), agent=f"N8M-Groupware/{__version__}")


def feed_poke() -> None:
    """Something changed – the pusher compares the summary every second and sends it when it differs (nothing to do here)."""


def _feed_data(d: Dict[str, Any]) -> None:
    EMERGENCY.from_feed(d)                             # 🆘 only from a valid (decrypted, signed) request
    links = n8feed.links_from(d)
    if links:                                          # 🔗 links of the N8 network – the portal's own address for the app menu
        ctx.db.kv_set("n8.links", json.dumps({"at": time.time(), "links": links}, ensure_ascii=False))
    FEED_PUSHER.note(d)
    if FEED_PUSHER.target:
        FEED_PUSHER.start()


@app.post(n8feed.PATH)
async def portal_feed(request: Request):
    key = _feed_key()
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > FEED_MAX:
            return JSONResponse({"detail": "too large"}, status_code=413)
    try:
        async with _feed_lock:          # one at a time – every request costs one scrypt, a wrong one too
            blob = await asyncio.to_thread(n8feed.answer_request, bytes(raw), key, _feed_replay, feed_summary, _feed_data)
    except n8feed.FeedError as e:
        await asyncio.sleep(1.0)
        return JSONResponse({"detail": str(e)}, status_code=403 if key else 404)
    return Response(blob, media_type=n8feed.CTYPE)


@app.post("/api/admin/feed/key")
async def feed_new_key(request: Request):
    """A new sync key for the widget on the N8-Portal (shown here once, then pasted into 📰 Portal → 🧩 Widgets)."""
    u = need_admin(request)
    k = n8feed.new_key()
    ctx.settings.update({"feed.key": k, "feed.enabled": True}, u["username"])
    ctx.auth.audit("feed_key", u["username"], "neuer Sync-Schlüssel", ip_of(request))
    return {"key": k}


# ---------------------------------------------------------------- 📰 N8 Ticker: headlines of the portal through this server
TICKER = n8_ticker.N8Ticker(lambda: (LEGAL.sync_state() or {}).get("url") or _n8legal.DEFAULT_SOURCE)


@app.get("/api/n8/ticker")
async def n8_ticker_get():
    return JSONResponse(await asyncio.to_thread(TICKER.get), headers={"Cache-Control": "public, max-age=60"})



# ---------------------------------------------------------------- auth
@app.post("/api/auth/login")
async def login(request: Request):
    b = await body(request)
    hours = 24 * 30 if b.get("remember") else float(ctx.settings.get("dashboard.session_hours"))
    ip, name = ip_of(request), str(b.get("username", ""))[:64]
    if not LOGIN_GUARD.allowed(ip, name):              # also blocks guessing with changing user names from one IP
        raise HTTPError(429, "Too many failed attempts. Please wait 15 minutes.")
    try:
        r = ctx.auth.login(name, str(b.get("password", "")), ip, request.headers.get("user-agent", ""), hours)
    except AuthError:
        em_user = await asyncio.to_thread(EMERGENCY.login, name, str(b.get("password", "")), ip)   # 🆘 emergency access of the portal
        rows = ctx.db.q("SELECT id FROM users WHERE username = ?", (em_user,)) if em_user else []
        if not rows:
            LOGIN_GUARD.failed(ip, name)
            await asyncio.sleep(0.4)
            raise
        r = ctx.auth.start_session(rows[0]["id"], ip, request.headers.get("user-agent", ""), min(hours, 12), "emergency")
        ctx.auth.audit("emergency_login", name[:64], "Notzugang des Portals", ip)
        feed_poke()
        LOGIN_GUARD.ok(ip, name)
        return _session_resp(request, r, False)
    LOGIN_GUARD.ok(ip, name)
    if r.get("mfa"):                                   # 🛡️ 2.57: password ok – now the second factor
        t = ctx.auth.mfa.ticket_get(r["mfa"]["ticket"])
        if t:
            t["remember"] = bool(b.get("remember"))
        return JSONResponse({"mfa": r["mfa"]})
    return _session_resp(request, r, bool(b.get("remember")))


@app.post("/api/auth/logout")
async def logout(request: Request):
    ctx.auth.logout(request.cookies.get(COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@app.post("/api/auth/password")
async def own_password(request: Request):
    u = user_of(request)
    if not u:
        raise HTTPError(401, "Please log in.")
    b = await body(request)
    return {"user": ctx.auth.change_own(u, str(b.get("old", "")), str(b.get("new", "")), str(b.get("username", "") or ""), ip_of(request))}


# ---------------------------------------------------------------- 🛡️ 2.57: second factor, passkeys, app passwords (mfa.py, webauthn.py)
def _session_resp(request: Request, r: Dict[str, Any], remember: bool) -> JSONResponse:
    _confirmed(r["token"])                             # 2.58: a fresh login counts as confirmed for 10 minutes
    user = r["user"]
    if user and _mfa_missing(user):
        user = {**user, "mfa_setup": True}
    resp = JSONResponse({"user": user})
    resp.set_cookie(COOKIE, r["token"], max_age=r["max_age"] if remember else None, httponly=True,
                    samesite="strict", secure=request.url.scheme == "https", path="/")
    return resp


def _rp(request: Request) -> Tuple[str, List[str]]:
    """WebAuthn relying party: the base domain of the address (www./frn./mail. share their keys) and the page's origin."""
    h = request.headers.get("host", "").strip().lower()
    name = h[1:].split("]")[0] if h.startswith("[") else h.rsplit(":", 1)[0]
    rp = mailcfg.base_domain(name) or name
    scheme = "https" if _sec.is_https(request) else request.url.scheme
    return rp, [f"{scheme}://{h}"]


def _me_row(request: Request):
    u = user_of(request)
    if not u:
        raise HTTPError(401, "Please log in.")
    return u


def _check_pw(request: Request, u: Dict[str, Any], pw: str) -> None:
    """Changes that weaken the login need the password again."""
    from .auth import verify_password
    ip = ip_of(request)
    if not LOGIN_GUARD.allowed(ip, u["username"]):
        raise HTTPError(429, "Too many failed attempts. Please wait 15 minutes.")
    row = ctx.db.q("SELECT password_hash FROM users WHERE id = ?", (u["id"],))
    ok = (EMERGENCY.confirm(u["username"], str(pw or ""), ip) if _em_account(u) else     # 🆘 its password is the one of the portal
          bool(row) and verify_password(str(pw or ""), row[0]["password_hash"]))
    if not ok:
        LOGIN_GUARD.failed(ip, u["username"])
        raise HTTPError(403, "The current password is wrong.")
    _confirmed(request.cookies.get(COOKIE))


# 2.58: "confirm with the password" – what adds a way into the account (authenticator app, passkey, app password) needs the
# password again, unless the login or the last confirmation of this session is younger than 10 minutes.
_REAUTH: Dict[str, float] = {}
REAUTH_TTL = 600


def _confirmed(token: Optional[str]) -> None:
    if not token:
        return
    now = time.time()
    if len(_REAUTH) > 2000:
        for k in [k for k, t in _REAUTH.items() if now - t > REAUTH_TTL]:
            _REAUTH.pop(k, None)
    _REAUTH[hashlib.sha256(token.encode()).hexdigest()] = now


def _need_recent(request: Request, u: Dict[str, Any], b: Dict[str, Any]) -> None:
    if b.get("password"):
        _check_pw(request, u, b.get("password"))
        return
    tok = request.cookies.get(COOKIE) or ""
    if not tok or time.time() - _REAUTH.get(hashlib.sha256(tok.encode()).hexdigest(), 0) > REAUTH_TTL:
        raise HTTPError(428, "Please confirm with your password.")


def _end_other_sessions(request: Request, uid: int) -> int:
    """2.58: the first second factor ends every other login of the account (a stolen cookie dies with it)."""
    tok = request.cookies.get(COOKIE) or ""
    from .auth import _th
    return ctx.db.x("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (uid, _th(tok))).rowcount


def _sec_notify(uid: int, event: str, detail: str = "", ip: str = "") -> None:
    """2.58: 🔔 security mail into the user's own mailbox (N8 Mail) – in the background, never blocks or fails the request."""
    try:
        s = ctx.settings.all()
        if not s.get("auth.notify", True) or not s.get("mail.enabled") or not mailcfg.read_state(DATA).get("configured"):
            return
        rows = ctx.db.q("SELECT * FROM users WHERE id = ?", (uid,))
        addr = _mail_address(ctx.auth.public(rows[0])) if rows else ""
        if not addr:
            return
    except Exception:  # noqa: BLE001
        return
    texts = {
        "totp_on": "Die Authenticator-App wurde als zweiter Faktor eingeschaltet.",
        "totp_off": "Die Authenticator-App wurde ausgeschaltet.",
        "passkey_added": f"Ein neuer Passkey bzw. Sicherheitsschlüssel wurde hinzugefügt: {detail}",
        "passkey_removed": "Ein Passkey bzw. Sicherheitsschlüssel wurde entfernt.",
        "recovery_new": "Es wurden neue Wiederherstellungscodes erzeugt – die alten gelten nicht mehr.",
        "app_password": f"Ein neues App-Passwort für Mailprogramme wurde erzeugt: {detail}",
        "oauth_granted": f"Ein Mailprogramm hat per OAuth Zugriff auf dein Postfach bekommen: {detail}",
        "mail_pw_locked": "Dein Passwort gilt nicht mehr für Mailprogramme – nur noch App-Passwörter und OAuth.",
        "mail_pw_unlocked": "Dein Passwort gilt wieder für Mailprogramme.",
        "mfa_reset": f"Ein Admin ({detail}) hat deine Zwei-Faktor-Anmeldung zurückgesetzt. Passkeys, App-Passwörter und "
                     "OAuth-Verbindungen wurden entfernt.",
        "admin_changed": f"Ein Admin hat deine Anmeldung geändert ({detail}).",
        "emergency": f"🆘 Notzugang: {detail}",
        "code_lock": "Jemand hat dein Passwort richtig, danach aber 10-mal einen falschen Code eingegeben. Codes sind für "
                     "15 Minuten gesperrt. Wenn du das nicht warst: Ändere sofort dein Passwort!",
    }
    if event not in texts:
        return
    when = time.strftime("%d.%m.%Y %H:%M", time.localtime())
    domain = addr.split("@", 1)[1]
    title = ctx.settings.get("dashboard.title") or "N8 Mail"
    body = (f"Hallo,\n\n{texts[event]}\n\nZeit: {when}" + (f"\nAdresse: {ip}" if ip else "") +
            "\n\nWarst du das? Dann ist alles in Ordnung.\nWenn nicht: Ändere dein Passwort und prüfe im Benutzermenü unter "
            "🛡️ Sicherheit & Anmeldung deine Passkeys, App-Passwörter und OAuth-Verbindungen.\n\n– " + title + "\n")

    def send() -> None:
        from email.message import EmailMessage
        from email.utils import formatdate, make_msgid
        from . import webmail
        m = EmailMessage()
        m["From"] = f"{title} Sicherheit <no-reply@{domain}>"
        m["To"] = addr
        m["Subject"] = "🛡️ Sicherheitsmeldung: " + texts[event].split(":")[0].split(" – ")[0][:90]
        m["Date"] = formatdate(localtime=True)
        m["Message-ID"] = make_msgid(domain=domain)
        m["Auto-Submitted"] = "auto-generated"
        m.set_content(body)
        try:
            webmail.send(f"no-reply@{domain}", m, [addr])
        except Exception as e:  # noqa: BLE001
            log.info("Sicherheitsmail an %s nicht gesendet: %s", addr, e)
    threading.Thread(target=send, daemon=True, name="n8-secmail").start()


@app.post("/api/auth/mfa")
async def login_second_factor(request: Request):
    """Second step of the login: code of the authenticator app or a recovery code."""
    b = await body(request)
    ip = ip_of(request)
    if not LOGIN_GUARD.allowed(ip, "mfa"):
        raise HTTPError(429, "Too many failed attempts. Please wait 15 minutes.")
    t = ctx.auth.mfa.ticket_get(str(b.get("ticket", "")))
    try:
        r = await asyncio.to_thread(ctx.auth.second_factor, str(b.get("ticket", "")), str(b.get("code", "")), ip,
                                    request.headers.get("user-agent", ""))
    except AuthError:
        LOGIN_GUARD.failed(ip, "mfa")
        await asyncio.sleep(0.4)
        raise
    return _session_resp(request, r, bool(t and t.get("remember")))


_PK_RATE: Dict[str, List[float]] = {}


@app.post("/api/auth/passkey/options")
async def login_passkey_options(request: Request):
    """WebAuthn request: with a ticket (second factor after the password) or without (passkey instead of name + password)."""
    b = await body(request)
    rp, _ = _rp(request)
    tk = str(b.get("ticket", ""))
    now, ip = time.time(), ip_of(request)              # 2.58: no flooding of the challenge store
    hits = [t for t in _PK_RATE.get(ip, []) if now - t < 60]
    if len(hits) >= 30:
        raise HTTPError(429, "Too many requests – please wait a little.")
    _PK_RATE[ip] = hits + [now]
    if len(_PK_RATE) > 5000:
        _PK_RATE.clear()
    try:
        if tk:
            t = ctx.auth.mfa.ticket_get(tk)
            if not t:
                raise HTTPError(401, "The login has expired – please enter the password again.")
            return ctx.auth.mfa.login_options(rp, t["uid"], tk)
        return ctx.auth.mfa.login_options(rp)
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))


@app.post("/api/auth/passkey")
async def login_passkey(request: Request):
    b = await body(request)
    ip = ip_of(request)
    if not LOGIN_GUARD.allowed(ip, "passkey"):
        raise HTTPError(429, "Too many failed attempts. Please wait 15 minutes.")
    _, origins = _rp(request)
    cred = b.get("credential") if isinstance(b.get("credential"), dict) else {}
    try:
        res = await asyncio.to_thread(ctx.auth.mfa.login_verify, str(b.get("cid", "")), cred, origins)
    except fmfa.MFAError as e:
        LOGIN_GUARD.failed(ip, "passkey")
        ctx.auth.audit("login_passkey_failed", "", str(e)[:120], ip)
        raise HTTPError(401, str(e))
    t = ctx.auth.mfa.ticket_get(res["ticket"]) if res["ticket"] else None
    if res["ticket"]:
        if not t or t["uid"] != res["uid"]:
            raise HTTPError(401, "The login has expired – please enter the password again.")
        ctx.auth.mfa.ticket_done(res["ticket"])
        hours, remember, how = t.get("hours") or 12, bool(t.get("remember")), "passkey"
    else:
        remember = bool(b.get("remember"))
        hours = 24 * 30 if remember else float(ctx.settings.get("dashboard.session_hours"))
        how = "passkey_only"
    try:
        r = await asyncio.to_thread(ctx.auth.start_session, res["uid"], ip, request.headers.get("user-agent", ""), hours, how)
    except AuthError as e:
        raise HTTPError(403, str(e))
    return _session_resp(request, r, remember)


@app.get("/api/account/security")
async def account_security(request: Request):
    u = _me_row(request)
    st = ctx.auth.mfa.status(u["id"])
    s = ctx.settings.all()
    base = _own_base(request)
    st.update(grants=fmoauth.grants(ctx.db, u["id"]), mail=bool(s.get("mail.enabled")), address=_mail_address(u),
              oauth={"on": bool(s.get("mail.oauth", True)), "issuer": fmoauth.issuer(base), "client_id": fmoauth.BUILTIN,
                     "authorize": f"{fmoauth.issuer(base)}/authorize", "token": f"{fmoauth.issuer(base)}/token"},
              rp_id=_rp(request)[0])
    return st


@app.post("/api/account/totp")
async def account_totp(request: Request):
    u = _me_row(request)
    b = await body(request)
    act, ip = str(b.get("action", "")), ip_of(request)
    try:
        if act == "begin":
            _need_recent(request, u, b)                # 2.58: a new way into the account needs the password
            return ctx.auth.mfa.totp_begin(u["id"], _mail_address(u) or u["username"])
        if act == "enable":
            _need_recent(request, u, b)
            first = not ctx.auth.mfa.active(u["id"])
            codes = ctx.auth.mfa.totp_enable(u["id"], str(b.get("code", "")))
            ctx.auth.audit("mfa_totp_on", u["username"], "", ip)
            ended = _end_other_sessions(request, u["id"]) if first else 0
            _sec_notify(u["id"], "totp_on", ip=ip)
            return {"ok": True, "recovery": codes, "sessions_ended": ended}
        if act == "disable":
            _check_pw(request, u, b.get("password"))
            ctx.auth.mfa.totp_disable(u["id"])
            ctx.auth.audit("mfa_totp_off", u["username"], "", ip)
            _sec_notify(u["id"], "totp_off", ip=ip)
            _mail_users_changed()
            return {"ok": True}
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))
    raise HTTPError(400, "Unknown action.")


@app.post("/api/account/recovery")
async def account_recovery(request: Request):
    u = _me_row(request)
    b = await body(request)
    _check_pw(request, u, b.get("password"))
    if not ctx.auth.mfa.active(u["id"]):
        raise HTTPError(400, "Switch on two-factor login first.")
    ctx.auth.audit("mfa_recovery_new", u["username"], "", ip_of(request))
    _sec_notify(u["id"], "recovery_new", ip=ip_of(request))
    return {"recovery": ctx.auth.mfa.recovery_new(u["id"])}


@app.post("/api/account/passkeys/options")
async def account_passkey_options(request: Request):
    u = _me_row(request)
    try:
        b = await body(request)
    except HTTPError:
        b = {}
    _need_recent(request, u, b)
    rp, _ = _rp(request)
    try:
        return ctx.auth.mfa.register_options(u["id"], u["username"], u.get("display_name") or "", rp,
                                             ctx.settings.get("dashboard.title") or "N8-Portal")
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))


@app.post("/api/account/passkeys")
async def account_passkey_add(request: Request):
    u = _me_row(request)
    b = await body(request)
    _, origins = _rp(request)
    cred = b.get("credential") if isinstance(b.get("credential"), dict) else {}
    try:
        out = await asyncio.to_thread(ctx.auth.mfa.register, u["id"], str(b.get("cid", "")), cred, str(b.get("name", "")), origins)
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mfa_passkey_added", u["username"], out["name"], ip_of(request))
    if out.get("recovery"):                            # the first second factor: other logins end
        out["sessions_ended"] = _end_other_sessions(request, u["id"])
    _sec_notify(u["id"], "passkey_added", out["name"], ip_of(request))
    return out


@app.post("/api/account/passkeys/{kid}")
async def account_passkey_change(request: Request, kid: str):
    u = _me_row(request)
    b = await body(request)
    try:
        if b.get("delete"):
            _check_pw(request, u, b.get("password"))
            ctx.auth.mfa.passkey_delete(u["id"], kid)
            ctx.auth.audit("mfa_passkey_removed", u["username"], kid[:12], ip_of(request))
            _sec_notify(u["id"], "passkey_removed", ip=ip_of(request))
            _mail_users_changed()
        else:
            ctx.auth.mfa.passkey_rename(u["id"], kid, str(b.get("name", "")))
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))
    return {"ok": True}


@app.post("/api/account/app-passwords")
async def account_app_password(request: Request):
    u = _me_row(request)
    b = await body(request)
    _need_recent(request, u, b)                        # 2.58: an app password opens the mailbox – password first
    try:
        out = ctx.auth.mfa.app_password_new(u["id"], str(b.get("name", "")))
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("mail_app_password", u["username"], out["name"], ip_of(request))
    _sec_notify(u["id"], "app_password", out["name"], ip_of(request))
    _mail_users_changed()
    return out


@app.delete("/api/account/app-passwords/{pid}")
async def account_app_password_delete(request: Request, pid: int):
    u = _me_row(request)
    try:
        ctx.auth.mfa.app_password_delete(u["id"], pid)
    except fmfa.MFAError as e:
        raise HTTPError(404, str(e))
    _DAV_AUTH.clear()
    _mail_users_changed()
    return {"ok": True}


@app.delete("/api/account/oauth/{gid}")
async def account_oauth_revoke(request: Request, gid: int):
    u = _me_row(request)
    if not fmoauth.revoke_user_grant(ctx.db, u["id"], gid):
        raise HTTPError(404, "Unknown connection.")
    _DAV_AUTH.clear()                                  # 2.58: also a token cached as password ends now
    ctx.auth.audit("mail_oauth_revoked", u["username"], str(gid), ip_of(request))
    return {"ok": True}


@app.post("/api/account/mail-password")
async def account_mail_password(request: Request):
    """Lock (or unlock) the normal password for mail programs – then only app passwords and OAuth work there."""
    u = _me_row(request)
    b = await body(request)
    off = bool(b.get("off"))
    if not off:
        _check_pw(request, u, b.get("password"))
    try:
        ctx.auth.mfa.set_mail_pw_off(u["id"], off)
    except fmfa.MFAError as e:
        raise HTTPError(400, str(e))
    _DAV_AUTH.clear()
    ctx.auth.audit("mail_password_locked" if off else "mail_password_unlocked", u["username"], "", ip_of(request))
    _sec_notify(u["id"], "mail_pw_locked" if off else "mail_pw_unlocked", ip=ip_of(request))
    _mail_users_changed()
    return {"ok": True}


def _mfa_target(request: Request, uid: int):
    """2.60: admin action on the login of a user – admins only touch plain users (and themselves), the superadmin everybody."""
    a = need_admin(request)
    row = ctx.db.q("SELECT * FROM users WHERE id = ?", (uid,))
    if not row:
        raise HTTPError(404, "Unknown user.")
    if row[0]["role"] == "superadmin" and a["role"] != "superadmin" or row[0]["role"] == "admin" and a["role"] != "superadmin" and uid != a["id"]:
        raise HTTPError(403, "Only the superadmin resets admins.")
    return a, row


@app.post("/api/admin/users/{uid}/mfa-reset")
async def admin_mfa_reset(request: Request, uid: int):
    """The user lost phone and keys: two-factor login off, the password alone works again."""
    a, row = _mfa_target(request, uid)
    ctx.auth.mfa.reset(uid)                            # factors, recovery codes, passkeys, app passwords
    n = fmoauth.revoke_user_all(ctx.db, uid)           # 2.58: and every OAuth connection – the lost phone had them
    ctx.db.x("DELETE FROM sessions WHERE user_id = ?", (uid,))
    _DAV_AUTH.clear()
    ctx.auth.audit("mfa_reset", a["username"], f"{row[0]['username']} ({n} OAuth)", ip_of(request))
    _sec_notify(uid, "mfa_reset", a["username"], ip_of(request))
    _mail_users_changed()
    return {"ok": True}


# ---------------------------------------------------------------- 🛡️ 2.60: Admin → 2FA & Anmeldung
_MFA_EVENTS = ("login_2fa_failed", "login_2fa_locked", "mfa_totp_on", "mfa_totp_off", "mfa_passkey_added", "mfa_passkey_removed",
               "mfa_recovery_new", "mfa_reset", "mail_password_locked", "mail_password_unlocked", "mfa_admin_passkey_removed",
               "mfa_admin_app_password_removed", "mfa_admin_oauth_removed", "mfa_admin_unlocked", "mfa_admin_mail_pw_unlocked",
               "mfa_admin_sessions_ended")


@app.get("/api/admin/mfa")
async def admin_mfa(request: Request):
    """Overview: who uses which second factor, passkeys, app passwords, OAuth connections, logins – and the recent events.
    Two-factor login stays voluntary; the rule *Two-factor login required* is off unless an admin switches it on."""
    a = need_admin(request)
    now = time.time()
    sess: Dict[int, Dict[str, Any]] = {}
    for r in ctx.db.q("SELECT user_id, COUNT(*) AS n, MAX(created_at) AS last FROM sessions WHERE expires_at > ? GROUP BY user_id", (now,)):
        sess[r["user_id"]] = {"n": r["n"], "last": r["last"]}
    users = []
    for u in ctx.auth.users():
        uid = u["id"]
        st = ctx.auth.mfa.status(uid)
        manage = not (u["role"] == "superadmin" and a["role"] != "superadmin" or u["role"] == "admin" and a["role"] != "superadmin" and uid != a["id"])
        users.append({"id": uid, "username": u["username"], "display_name": u.get("display_name") or "", "role": u["role"],
                      "disabled": bool(u.get("disabled")), "last_login": u.get("last_login"),
                      "totp": st["totp"], "active": st["active"], "recovery_left": st["recovery_left"], "mail_pw_off": st["mail_pw_off"],
                      "passkeys": [{k: p[k] for k in ("id", "name", "created_at", "last_used", "passkey", "synced")} for p in st["passkeys"]],
                      "app_passwords": [{k: p[k] for k in ("id", "name", "hint", "created_at", "last_used", "last_proto")} for p in st["app_passwords"]],
                      "oauth": fmoauth.grants(ctx.db, uid), "code_locked": ctx.auth.mfa.code_locked(uid),
                      "sessions": sess.get(uid, {}).get("n", 0), "missing": _mfa_missing(u), "manage": manage})
    n = len(users)
    on = sum(1 for u in users if u["active"])
    admins = [u for u in users if u["role"] in ADMIN_ROLES]
    stats = {"users": n, "active": on, "percent": round(100 * on / n) if n else 0, "totp": sum(1 for u in users if u["totp"]),
             "passkeys": sum(len(u["passkeys"]) for u in users), "app_passwords": sum(len(u["app_passwords"]) for u in users),
             "oauth": sum(len(u["oauth"]) for u in users), "admins": len(admins), "admins_active": sum(1 for u in admins if u["active"]),
             "locked": sum(1 for u in users if u["code_locked"]), "low_recovery": sum(1 for u in users if u["active"] and u["recovery_left"] < 3)}
    marks = ",".join("?" * len(_MFA_EVENTS))
    events = [dict(r) for r in ctx.db.q(f"SELECT * FROM audit WHERE action IN ({marks}) ORDER BY id DESC LIMIT 100", _MFA_EVENTS)]
    return {"policy": ctx.settings.get("auth.mfa_required") or "off", "notify": bool(ctx.settings.get("auth.notify")),
            "stats": stats, "users": users, "events": events}


@app.delete("/api/admin/users/{uid}/passkeys/{kid}")
async def admin_mfa_passkey(request: Request, uid: int, kid: str):
    a, row = _mfa_target(request, uid)
    try:
        ctx.auth.mfa.passkey_delete(uid, kid)
    except fmfa.MFAError as e:
        raise HTTPError(404, str(e))
    _DAV_AUTH.clear()
    ctx.auth.audit("mfa_admin_passkey_removed", a["username"], f"{row[0]['username']}: {kid[:12]}", ip_of(request))
    _sec_notify(uid, "admin_changed", f"{a['username']}: Passkey entfernt", ip_of(request))
    _mail_users_changed()                              # the last key gone → the password works for mail programs again
    return {"ok": True}


@app.delete("/api/admin/users/{uid}/app-passwords/{pid}")
async def admin_mfa_app_password(request: Request, uid: int, pid: int):
    a, row = _mfa_target(request, uid)
    try:
        ctx.auth.mfa.app_password_delete(uid, pid)
    except fmfa.MFAError as e:
        raise HTTPError(404, str(e))
    _DAV_AUTH.clear()
    ctx.auth.audit("mfa_admin_app_password_removed", a["username"], f"{row[0]['username']}: {pid}", ip_of(request))
    _sec_notify(uid, "admin_changed", f"{a['username']}: App-Passwort gelöscht", ip_of(request))
    _mail_users_changed()
    return {"ok": True}


@app.delete("/api/admin/users/{uid}/oauth/{gid}")
async def admin_mfa_oauth(request: Request, uid: int, gid: int):
    a, row = _mfa_target(request, uid)
    if not fmoauth.revoke_user_grant(ctx.db, uid, gid):
        raise HTTPError(404, "Unknown connection.")
    _DAV_AUTH.clear()
    ctx.auth.audit("mfa_admin_oauth_removed", a["username"], f"{row[0]['username']}: {gid}", ip_of(request))
    _sec_notify(uid, "admin_changed", f"{a['username']}: OAuth-Verbindung beendet", ip_of(request))
    return {"ok": True}


@app.post("/api/admin/users/{uid}/mfa-unlock")
async def admin_mfa_unlock(request: Request, uid: int):
    """Codes locked after many wrong ones – the admin knows it was the user: unlock now instead of in 15 minutes."""
    a, row = _mfa_target(request, uid)
    ctx.auth.mfa.code_unlock(uid)
    ctx.auth.audit("mfa_admin_unlocked", a["username"], row[0]["username"], ip_of(request))
    return {"ok": True}


@app.post("/api/admin/users/{uid}/mail-pw-unlock")
async def admin_mfa_mail_pw(request: Request, uid: int):
    """The password works again for mail programs (the user locked it and has no app password at hand)."""
    a, row = _mfa_target(request, uid)
    ctx.auth.mfa.set_mail_pw_off(uid, False)
    _DAV_AUTH.clear()
    ctx.auth.audit("mfa_admin_mail_pw_unlocked", a["username"], row[0]["username"], ip_of(request))
    _sec_notify(uid, "mail_pw_unlocked", ip=ip_of(request))
    _mail_users_changed()
    return {"ok": True}


@app.delete("/api/admin/users/{uid}/sessions")
async def admin_mfa_sessions(request: Request, uid: int):
    """Sign the user out everywhere (not the admin's own current login)."""
    a, row = _mfa_target(request, uid)
    n = _end_other_sessions(request, uid)
    ctx.auth.audit("mfa_admin_sessions_ended", a["username"], f"{row[0]['username']} ({n})", ip_of(request))
    return {"ok": True, "ended": n}


# ---------------------------------------------------------------- 2.58: confirm with the password, own logins
@app.post("/api/account/confirm")
async def account_confirm(request: Request):
    u = _me_row(request)
    b = await body(request)
    _check_pw(request, u, b.get("password"))
    return {"ok": True, "valid": REAUTH_TTL}


@app.get("/api/account/sessions")
async def account_sessions(request: Request):
    """Own logins (browsers) – the current one marked."""
    u = _me_row(request)
    from .auth import _th
    cur = _th(request.cookies.get(COOKIE) or "")
    rows = ctx.db.q("SELECT * FROM sessions WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC", (u["id"], time.time()))
    return {"sessions": [{"id": r["token_hash"][:12], "created_at": r["created_at"], "expires_at": r["expires_at"], "ip": r["ip"],
                          "user_agent": r["user_agent"], "current": r["token_hash"] == cur} for r in rows]}


@app.delete("/api/account/sessions/{sid}")
async def account_session_end(request: Request, sid: str):
    u = _me_row(request)
    if sid == "others":
        n = _end_other_sessions(request, u["id"])
    else:
        if not re.fullmatch(r"[0-9a-f]{12}", sid):
            raise HTTPError(404, "Unknown login.")
        n = ctx.db.x("DELETE FROM sessions WHERE user_id = ? AND substr(token_hash, 1, 12) = ?", (u["id"], sid)).rowcount
    ctx.auth.audit("sessions_ended", u["username"], str(n), ip_of(request))
    return {"ok": True, "ended": n}


def _net(request: Request) -> Tuple[str, bool, bool]:
    """(client IP, came over HTTPS, call from this computer itself).
    Forwarding headers are believed only from a reverse proxy on this computer (nginx with N8M_BEHIND_PROXY) –
    from anywhere else they could be made up. Behind the proxy the real client is the last X-Forwarded-For entry."""
    direct = request.client.host if request.client else ""
    loop = direct in ("127.0.0.1", "::1")
    proxied = any(h in request.headers for h in ("x-forwarded-for", "x-real-ip", "forwarded", "x-forwarded-proto"))
    if loop and proxied:
        xff = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
        ip = (xff[-1] if xff else request.headers.get("x-real-ip", "").strip()) or direct
        https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
        return ip, https, False
    return direct, request.url.scheme == "https", loop


def _own_base(request: Optional[Request] = None) -> str:
    """Our own address (https://…): the Host of the request if it is one of our domains, else the main domain."""
    s = ctx.settings.all()
    own = {d for d, _ in web_hosts(s)}
    if request is not None:
        h = request.headers.get("host", "").strip().lower()
        name = h.rsplit(":", 1)[0] if not h.startswith("[") else h
        if name in own:
            return f"https://{h}"
    return _web_base().rstrip("/")


_oauth_rate: Dict[str, List[float]] = {}


def _oauth_json(data: Dict[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store", "Pragma": "no-cache", "Access-Control-Allow-Origin": "*"})


# ---------------------------------------------------------------- 🔐 2.57: OAuth for N8 Mail (mailoauth.py)
_moauth_pending: Dict[str, Dict[str, Any]] = {}
MAIL_OAUTH_CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'self' http://localhost:* http://127.0.0.1:* https: *")


def _moauth_guard(request: Request, what: str, per: int, window: float) -> str:
    s = ctx.settings.all()
    if not s.get("mail.enabled") or not s.get("mail.oauth", True):
        raise HTTPError(404, "OAuth for N8 Mail is switched off.")
    ip, https, local = _net(request)
    if not https and not local:
        raise HTTPError(403, "Only over HTTPS.")
    now, key = time.time(), f"m{what}|{ip}"
    hits = [t for t in _oauth_rate.get(key, []) if now - t < window]
    if len(hits) >= per:
        raise HTTPError(429, "Too many requests – please wait a little.")
    _oauth_rate[key] = hits + [now]
    return ip


def _moauth_html(text: str, status: int = 200) -> Response:
    return Response(text, status_code=status, media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": MAIL_OAUTH_CSP, "X-Frame-Options": "DENY", "Cache-Control": "no-store",
                             "Referrer-Policy": "no-referrer"})


@app.get("/.well-known/oauth-authorization-server/oauth/mail")
@app.get("/oauth/mail/.well-known/oauth-authorization-server")
@app.get("/oauth/mail/.well-known/openid-configuration")
async def mail_oauth_meta(request: Request):
    _moauth_guard(request, "meta", 120, 60)
    return _oauth_json(fmoauth.server_metadata(_own_base(request)))


@app.post("/oauth/mail/register")
async def mail_oauth_register(request: Request):
    ip = _moauth_guard(request, "register", 10, 3600)
    try:
        b = json.loads((await request.body())[:20000] or b"{}")
        if not isinstance(b, dict):
            raise ValueError
        out = await asyncio.to_thread(fmoauth.register, ctx.db, b, ip)
    except ValueError:
        return _oauth_json({"error": "invalid_client_metadata", "error_description": "JSON expected"}, 400)
    except foauth.OAuthError as e:
        return _oauth_json(e.body(), e.status)
    ctx.auth.audit("mail_oauth_client", out["client_name"], out["client_id"][:12], ip)
    return _oauth_json(out, 201)


def _moauth_page(request: Request, rid: str, error: str = "", need_code: bool = False, status: int = 200) -> Response:
    p = _moauth_pending[rid]
    u = user_of(request)
    return _moauth_html(fmoauth.consent(p["req"], rid, p["csrf"], fmoauth.issuer(_own_base(request)), u,
                                        _mail_address(u) if u else "", error, need_code), status)


@app.get("/oauth/mail/authorize")
async def mail_oauth_authorize(request: Request):
    _moauth_guard(request, "authorize", 30, 600)
    iss = fmoauth.issuer(_own_base(request))
    q = {k: v for k, v in request.query_params.items()}
    try:
        req = await asyncio.to_thread(fmoauth.check_request, ctx.db, q)
    except foauth.OAuthError as e:
        if e.status == 302:
            return RedirectResponse(fmoauth.error_redirect({"redirect_uri": q.get("redirect_uri", ""), "state": q.get("state", "")},
                                                           e.error, e.desc, iss), 302)
        return _moauth_html(fmoauth.message("Anmeldung nicht möglich", e.desc), 400)
    now = time.time()
    for k in [k for k, v in _moauth_pending.items() if now - v["ts"] > 600]:
        _moauth_pending.pop(k, None)
    while len(_moauth_pending) > 300:                  # 2.58: the oldest go – a flood no longer drops every open login
        _moauth_pending.pop(next(iter(_moauth_pending)))
    rid = secrets.token_urlsafe(18)
    _moauth_pending[rid] = {"req": req, "csrf": secrets.token_urlsafe(24), "ts": now}
    return _moauth_page(request, rid)


@app.post("/oauth/mail/authorize")
async def mail_oauth_allow(request: Request):
    ip = _moauth_guard(request, "allow", 30, 600)
    iss = fmoauth.issuer(_own_base(request))
    from urllib.parse import parse_qs
    f = parse_qs((await request.body())[:20000].decode("utf-8", "replace"), keep_blank_values=True)
    one = lambda k: (f.get(k) or [""])[0]  # noqa: E731
    rid = one("rid")
    p = _moauth_pending.get(rid)
    if not p or not secrets.compare_digest(p["csrf"], one("csrf")) or time.time() - p["ts"] > 600:
        return _moauth_html(fmoauth.message("Abgelaufen", "Die Anfrage ist abgelaufen – bitte im Mailprogramm noch einmal anmelden."), 400)
    req = p["req"]
    if one("action") != "allow":
        _moauth_pending.pop(rid, None)
        return RedirectResponse(fmoauth.error_redirect(req, "access_denied", "The user did not allow it.", iss), 302)
    u = user_of(request)
    if not u:
        name = one("username")[:64]
        if not LOGIN_GUARD.allowed(ip, name):
            return _moauth_page(request, rid, "Zu viele Fehlversuche – bitte 15 Minuten warten.", status=429)
        try:
            r = await asyncio.to_thread(ctx.auth.login, name, one("password"), ip, request.headers.get("user-agent", ""), 0.05,
                                        one("code").strip() or None)
        except AuthError as e:
            LOGIN_GUARD.failed(ip, name)
            await asyncio.sleep(0.6)
            return _moauth_page(request, rid, str(e), need_code="code" in str(e).lower(), status=401)
        if r.get("mfa"):
            return _moauth_page(request, rid, "Bitte zusätzlich den Code deiner Authenticator-App eingeben (oder Passkey nutzen).",
                                need_code=True, status=401)
        LOGIN_GUARD.ok(ip, name)
        ctx.auth.logout(r["token"])                       # only the check – no dashboard session from this page
        u = r["user"]
    try:
        days = int(one("days") or 365)
    except ValueError:
        days = 365
    _moauth_pending.pop(rid, None)
    url = await asyncio.to_thread(fmoauth.issue_code, ctx.db, req, u["id"], days, iss)
    ctx.auth.audit("mail_oauth_granted", u["username"], req["client_name"][:60], ip)
    _sec_notify(u["id"], "oauth_granted", req["client_name"][:60], ip)
    return RedirectResponse(url, 302)


@app.post("/oauth/mail/token")
async def mail_oauth_token(request: Request):
    ip = _moauth_guard(request, "token", 60, 60)
    from urllib.parse import parse_qs
    f = {k: v[0] for k, v in parse_qs((await request.body())[:20000].decode("utf-8", "replace")).items()}
    try:
        out = await asyncio.to_thread(fmoauth.token, ctx.db, f)
    except foauth.OAuthError as e:
        ctx.auth.audit("mail_oauth_refused", f.get("grant_type", "")[:30], e.desc[:120], ip)
        return _oauth_json(e.body(), 400 if e.status == 302 else e.status)
    return _oauth_json(out)


@app.post("/oauth/mail/revoke")
async def mail_oauth_revoke(request: Request):
    _moauth_guard(request, "revoke", 60, 60)
    from urllib.parse import parse_qs
    f = parse_qs((await request.body())[:20000].decode("utf-8", "replace"))
    await asyncio.to_thread(fmoauth.revoke_token, ctx.db, (f.get("token") or [""])[0])
    return _oauth_json({})


def mail_introspect(token: str, user: str = "") -> Dict[str, Any]:
    """RFC 7662 for Dovecot (XOAUTH2 / OAUTHBEARER): token → active + the mailbox address."""
    a = fmoauth.access_user(ctx.db, token, "imap")
    if not a or not ctx.settings.get("mail.oauth"):
        return {"active": False}
    rows = ctx.db.q("SELECT * FROM users WHERE id = ?", (a["uid"],))
    addr = _mail_address(dict(rows[0])) if rows else ""
    if not addr:
        return {"active": False}
    return {"active": True, "username": addr.lower(), "sub": a["username"], "scope": "mail", "client_id": a["client_id"],
            "exp": a["exp"], "token_type": "Bearer"}


def _build_mailauth_app():
    """Only on 127.0.0.1 (N8M_MAILAUTH_PORT, default 8024): Dovecot checks OAuth tokens here."""
    from starlette.applications import Starlette
    from starlette.routing import Route

    async def introspect(request: Request):
        tok = ""
        h = request.headers.get("authorization", "")
        if h[:7].lower() == "bearer ":
            tok = h[7:].strip()
        if request.method == "POST":
            from urllib.parse import parse_qs
            f = parse_qs((await request.body())[:8000].decode("utf-8", "replace"))
            tok = (f.get("token") or [tok])[0]
        tok = tok or request.query_params.get("token", "")
        return JSONResponse(await asyncio.to_thread(mail_introspect, tok), headers={"Cache-Control": "no-store"})
    return Starlette(routes=[Route("/introspect", introspect, methods=["GET", "POST"])])


mailauth_app = _build_mailauth_app()


# ---------------------------------------------------------------- admin: settings
@app.get("/api/admin/settings")
async def get_settings(request: Request):
    need_admin(request)
    return {"sections": ctx.settings.describe(), "restart_needed": ctx.dashboard_restart_needed}


@app.post("/api/admin/settings")
async def save_settings(request: Request):
    need_admin(request)
    b = await body(request)
    changes = b.get("changes") or {}
    if not isinstance(changes, dict):
        raise HTTPError(400, "Invalid request.")
    keys = await _save(request, changes)
    return {"changed": keys, "restart_needed": ctx.dashboard_restart_needed}


# ---------------------------------------------------------------- updates
GITHUB_REPO = os.environ.get("N8M_GITHUB_REPO", updater.DEFAULT_REPO)
GITHUB_BRANCH = os.environ.get("N8M_GITHUB_BRANCH", "main")
_update_state: Dict[str, Any] = {"checked": None, "github": None}


def _packaged() -> bool:
    """Installed from the DEB/RPM/Arch package: updates come from the package manager (apt, dnf, pacman)."""
    return (ROOT / ".n8-paket").exists()


async def check_all_updates(force: bool = False) -> Dict[str, Any]:
    """N8M-Groupware on GitHub. Results are cached for ten minutes unless forced."""
    if not force and _update_state["checked"] and time.time() - _update_state["checked"] < 600:
        return {**_update_state, "result": ctx.n8.update_state()["result"], "packaged": _packaged()}
    gh = dict(await asyncio.to_thread(updater.check, GITHUB_REPO, GITHUB_BRANCH, True))
    # installed as root through scripts/n8-admin.sh („Update now“ → update.request → n8m-update.service)
    ready = ctx.n8.update_state()["ready"]
    gh["can_upgrade"] = bool(gh.get("update") and ready and not _packaged() and not str(gh.get("hint", "")).startswith("This dashboard has its own commits"))
    if _packaged():
        gh["hint"] = "Installiert aus der N8-Paketquelle – Updates kommen mit apt, dnf oder pacman (sudo apt upgrade)."
    elif gh.get("hint", "").startswith("Run once as root") or (gh.get("update") and not ready):
        gh["hint"] = "" if ready else f"Run once as root: sudo {updater.ROOT}/scripts/n8-admin.sh fix-perms (sets up “Update now”, permissions and sudo)."
    _update_state.update(checked=time.time(), github=gh)
    return {**_update_state, "result": ctx.n8.update_state()["result"], "packaged": _packaged()}


# ---------------------------------------------------------------- icons of N8M-Groupware (fixed icon set, static/n8logos/icons/n8m)
ICONS = STATIC / "n8logos" / "icons" / "n8m"


@app.get("/favicon.ico")
async def favicon_ico():
    return FileResponse(ICONS / "favicon.ico", media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/branding/icon-{size}.png")
async def branding_icon_png(size: int):
    name = {16: "favicon-16.png", 32: "favicon-32.png", 180: "apple-touch-icon.png", 192: "icon-192.png", 512: "icon-512.png"}.get(size)
    if not name:
        raise HTTPError(404, "no such icon size")
    return FileResponse(ICONS / name, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/admin/updates")
async def updates_check(request: Request):
    need_admin(request)
    return await check_all_updates()


@app.post("/api/admin/updates/check")
async def updates_force_check(request: Request):
    need_admin(request)
    return await check_all_updates(True)


@app.post("/api/admin/updates/upgrade")
async def updates_upgrade(request: Request):
    u = need_admin(request)
    # as root through scripts/n8-admin.sh update --auto: fast-forward, packages, permissions, restart, check, else roll back
    if _packaged():
        raise HTTPError(400, "Installiert aus der N8-Paketquelle – bitte mit dem Paketmanager aktualisieren (sudo apt upgrade).")
    if not (_update_state.get("github") or {}).get("update"):
        raise HTTPError(400, "Bitte zuerst nach Updates suchen.")
    ok, msg = ctx.n8.request_update()
    if not ok:
        raise HTTPError(400, msg)
    result = {"changed": True, "requested": True, "restarting": True, "message": msg}
    ctx.auth.audit("upgrade_github", u["username"], msg[:300], ip_of(request))
    return result


# ---------------------------------------------------------------- admin: users & sessions
@app.get("/api/admin/users")
async def users(request: Request):
    need_admin(request)
    mfa = ctx.auth.mfa.overview()
    return {"users": [{**u, "mfa": mfa.get(u["id"], {"active": False, "totp": False, "passkeys": 0, "mail_pw_off": False})}
                      for u in ctx.auth.users()]}


@app.post("/api/admin/users")
async def create_user(request: Request):
    u = need_admin(request)
    b = await body(request)
    return {"user": ctx.auth.create(u, str(b.get("username", "")), str(b.get("password", "")), str(b.get("role", "user")),
                                    str(b.get("display_name", "")), ip_of(request))}


@app.patch("/api/admin/users/{uid}")
async def update_user(uid: int, request: Request):
    u = need_admin(request)
    b = await body(request)
    allowed = {k: b[k] for k in ("username", "display_name", "role", "disabled", "password") if k in b}
    return {"user": ctx.auth.update(u, uid, allowed, ip_of(request))}


@app.delete("/api/admin/users/{uid}")
async def delete_user(uid: int, request: Request):
    u = need_admin(request)
    ctx.auth.delete(u, uid, ip_of(request))
    return {"ok": True}


@app.get("/api/admin/sessions")
async def sessions(request: Request):
    need_admin(request)
    return {"sessions": ctx.auth.sessions()}


@app.delete("/api/admin/sessions/{sid}")
async def revoke(sid: str, request: Request):
    u = need_admin(request)
    ctx.auth.revoke(sid)
    ctx.auth.audit("session_revoked", u["username"], sid, ip_of(request))
    return {"ok": True}


@app.get("/api/admin/audit")
async def audit(request: Request):
    need_admin(request)
    return {"entries": ctx.auth.audit_log()}


# ---------------------------------------------------------------- admin: system & logs
@app.get("/api/admin/system")
async def system(request: Request):
    need_admin(request)
    counts = {t: ctx.db.q(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
              for t in ("users", "mail_aliases", "mail_shared", "mail_groups", "mail_rules", "eas_devices", "mail_app_passwords")}
    db_size = sum(p.stat().st_size for p in DATA.glob("n8m.db*") if p.exists())
    return {"info": ctx.system.info(), "app_version": __version__, "demo": DEMO, "counts": counts, "db_size": db_size,
            "data_dir": str(DATA), "uptime": time.time() - ctx.system.started, "restart_needed": ctx.dashboard_restart_needed,
            "mail": mailcfg.read_state(DATA), "packaged": _packaged(),
            "dbcrypt": {"encrypted": ctx.db.encrypted, "fingerprint": n8_dbcrypt.key_info(DATA).get("fingerprint") if ctx.db.encrypted else None}}


# ---------------------------------------------------------------- backup & restore (superadmin, never with an API token)
def need_superadmin(request: Request) -> Dict[str, Any]:
    u = need_human_admin(request)
    if u["role"] != "superadmin":
        raise HTTPError(403, "Backups contain all access data – superadmin only.")
    return u


# ---------------------------------------------------------------- 📦 Umzug aus dem N8-Portal (portalimport.py, superadmin)
PORTAL_UPLOAD = DATA / "portal-import.frnbak"
PORTAL_TAR = DATA / "portal-import.tar"


@app.post("/api/admin/portal-import/upload")
async def portal_import_upload(request: Request):
    need_superadmin(request)
    size = 0
    tmp = PORTAL_UPLOAD.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        os.chmod(tmp, 0o600)
        async for chunk in request.stream():
            size += len(chunk)
            if size > fbackup.MAX_BYTES:
                f.close()
                tmp.unlink(missing_ok=True)
                raise HTTPError(413, "The file is too large.")
            f.write(chunk)
    with open(tmp, "rb") as f:
        if f.read(7) != fbackup.n8mig.MAGIC:
            tmp.unlink(missing_ok=True)
            raise HTTPError(400, "This is not a backup of the N8-Portal (.frnbak).")
    tmp.replace(PORTAL_UPLOAD)
    PORTAL_TAR.unlink(missing_ok=True)
    return {"ok": True, "size": size}


@app.post("/api/admin/portal-import/check")
async def portal_import_check(request: Request):
    """Decrypt the uploaded backup of the portal with its password and show what would be taken over."""
    need_superadmin(request)
    b = await body(request)
    if not PORTAL_UPLOAD.is_file():
        raise HTTPError(400, "Please upload the backup of the portal first.")
    try:
        await asyncio.to_thread(portalimport.open_portal_backup, PORTAL_UPLOAD, str(b.get("password") or ""), PORTAL_TAR)
        return await asyncio.to_thread(portalimport.preview, PORTAL_TAR)
    except portalimport.ImportError_ as e:
        raise HTTPError(400, str(e))
    except fbackup.BackupError as e:
        raise HTTPError(400, str(e))


@app.post("/api/admin/portal-import")
async def portal_import_apply(request: Request):
    """Take it over: users (the accounts of N8M-Groupware are replaced), N8-Mail, 2FA, calendars, settings."""
    u = need_superadmin(request)
    b = await body(request)
    if not b.get("confirm"):
        raise HTTPError(400, "Please confirm the takeover.")
    if not PORTAL_TAR.is_file():
        raise HTTPError(400, "Please check the backup with its password first.")
    try:
        prev = await asyncio.to_thread(portalimport.preview, PORTAL_TAR)
        res = await asyncio.to_thread(portalimport.apply, PORTAL_TAR, ctx.db, DATA, u["username"])
    except (portalimport.ImportError_, fbackup.BackupError) as e:
        raise HTTPError(400, str(e))
    ctx.settings._cache = None
    portalimport.remember(ctx.db, res, prev.get("manifest"))
    PORTAL_TAR.unlink(missing_ok=True)
    PORTAL_UPLOAD.unlink(missing_ok=True)
    ctx.auth.audit("portal_import", u["username"], json.dumps(res["tables"])[:300], ip_of(request))
    event(f"📦 Umzug aus dem Portal: {res['tables'].get('users', 0)} Benutzer, {res['dav']} Kalenderdateien")
    _mail_users_changed()
    mail_kick()
    return {"ok": True, **res, "relogin": True}


@app.get("/api/admin/portal-import")
async def portal_import_state(request: Request):
    need_superadmin(request)
    try:
        last = json.loads(ctx.db.kv_get("migr.portal_import") or "null")
    except ValueError:
        last = None
    return {"uploaded": PORTAL_UPLOAD.is_file(), "checked": PORTAL_TAR.is_file(), "last": last}


# ---------------------------------------------------------------- 🔐 database encryption (N8 DB-Crypt, assistant)
DBCRYPT_APP = "n8m-groupware"


def _dbcrypt_status() -> Dict[str, Any]:
    st = n8_dbcrypt.status(DATA, "n8m.db")
    try:
        until = float(ctx.db.kv_get("dbcrypt.banner_until") or 0)
    except ValueError:
        until = 0.0
    st["banner"] = bool(not st["encrypted"] and not st["pending"] and time.time() >= until)
    st["banner_until"] = until
    st["db_size"] = sum(p.stat().st_size for p in DATA.glob("n8m.db*") if p.exists())
    return st


@app.get("/api/admin/dbcrypt")
async def dbcrypt_status(request: Request):
    need_admin(request)
    return await asyncio.to_thread(_dbcrypt_status)


@app.post("/api/admin/dbcrypt/salt")
async def dbcrypt_salt(request: Request):
    need_superadmin(request)
    return {"salt": n8_dbcrypt.new_salt()}           # shown once in the assistant, stored nowhere


@app.post("/api/admin/dbcrypt/check")
async def dbcrypt_check(request: Request):
    need_superadmin(request)
    b = await body(request)
    try:
        salt = n8_dbcrypt.check_salt(str(b.get("salt") or ""))
    except n8_dbcrypt.CryptError as e:
        raise HTTPError(400, str(e))
    key = await asyncio.to_thread(n8_dbcrypt.derive, salt, DBCRYPT_APP)
    return {"ok": True, "kind": n8_dbcrypt.kind_of(salt), "salt": salt, "fingerprint": n8_dbcrypt.fingerprint(key)}


@app.post("/api/admin/dbcrypt/start")
async def dbcrypt_start(request: Request):
    """Last step of the assistant: the salt typed in again must match – then the service restarts and encrypts the database."""
    u = need_superadmin(request)
    b = await body(request)
    salt, again = str(b.get("salt") or ""), str(b.get("confirm") or "")
    if n8_dbcrypt.normalize(salt) != n8_dbcrypt.normalize(again):
        raise HTTPError(400, "The salt typed in again does not match – please check what you wrote down.")
    try:
        job = await asyncio.to_thread(n8_dbcrypt.prepare, DATA, salt, DBCRYPT_APP, u["username"])
    except n8_dbcrypt.CryptError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("dbcrypt_" + job["mode"], u["username"], f"Fingerprint {job['fingerprint']}", ip_of(request))
    _restart_soon("Datenbank verschlüsseln" if job["mode"] == "encrypt" else "Datenbank-Schlüssel wechseln")
    return {"ok": True, **job}


@app.post("/api/admin/dbcrypt/later")
async def dbcrypt_later(request: Request):
    u = need_admin(request)
    ctx.db.kv_set("dbcrypt.banner_until", str(time.time() + 7 * 86400))
    ctx.auth.audit("dbcrypt_later", u["username"], "Hinweis für 7 Tage ausgeblendet", ip_of(request))
    return {"ok": True}


BACKUPS = DATA / "backups"
UPLOAD = DATA / "restore-upload.n8mbak"
_BK_NAME = re.compile(r"^n8m-backup-[A-Za-z0-9._-]+-\d{8}-\d{6}\.n8mbak$")


@app.get("/api/admin/backups")
async def backups_list(request: Request):
    need_superadmin(request)
    try:
        last = json.loads((DATA / fbackup.DONE).read_text())
    except (OSError, ValueError):
        last = None
    return {"backups": fbackup.listing(BACKUPS), "last_restore": last, "min_password": fbackup.MIN_PASSWORD,
            "uploaded": UPLOAD.is_file(), "keep": fbackup.KEEP}


@app.post("/api/admin/backups")
async def backups_create(request: Request):
    u = need_superadmin(request)
    b = await body(request)
    try:
        p = await asyncio.to_thread(fbackup.create, DATA, str(b.get("password") or ""), u["username"])
    except fbackup.BackupError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("backup_created", u["username"], p.name, ip_of(request))
    return {"name": p.name, "size": p.stat().st_size}


@app.get("/api/admin/backups/{name}")
async def backups_download(name: str, request: Request):
    u = need_superadmin(request)
    p = BACKUPS / name
    if not _BK_NAME.match(name) or not p.is_file():
        raise HTTPError(404, "Backup not found.")
    ctx.auth.audit("backup_downloaded", u["username"], name, ip_of(request))
    return FileResponse(p, media_type="application/octet-stream", filename=name, headers={"Cache-Control": "no-store"})


@app.delete("/api/admin/backups/{name}")
async def backups_delete(name: str, request: Request):
    u = need_superadmin(request)
    p = BACKUPS / name
    if not _BK_NAME.match(name) or not p.is_file():
        raise HTTPError(404, "Backup not found.")
    p.unlink()
    ctx.auth.audit("backup_deleted", u["username"], name, ip_of(request))
    return {"ok": True}


@app.post("/api/admin/restore/upload")
async def restore_upload(request: Request):
    need_superadmin(request)
    size = 0
    tmp = UPLOAD.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        os.chmod(tmp, 0o600)
        async for chunk in request.stream():
            size += len(chunk)
            if size > fbackup.MAX_BYTES:
                f.close()
                tmp.unlink(missing_ok=True)
                raise HTTPError(413, "The file is too large.")
            f.write(chunk)
    with open(tmp, "rb") as f:
        if f.read(7) != fbackup.n8mig.MAGIC:
            tmp.unlink(missing_ok=True)
            raise HTTPError(400, "This is not a backup of N8M-Groupware (.n8mbak).")
    tmp.replace(UPLOAD)
    return {"ok": True, "size": size}


async def _open_upload(password: str, dest) -> Dict[str, Any]:
    if not UPLOAD.is_file():
        raise HTTPError(400, "Please upload the backup file first.")
    try:
        return await asyncio.to_thread(fbackup.open_backup, UPLOAD, password, dest)
    except fbackup.BackupError as e:
        await asyncio.sleep(1)
        raise HTTPError(400, str(e))


@app.post("/api/admin/restore/check")
async def restore_check(request: Request):
    need_superadmin(request)
    b = await body(request)
    tmp = DATA / "restore-check.tar"
    try:
        manifest = await _open_upload(str(b.get("password") or ""), tmp)
    finally:
        tmp.unlink(missing_ok=True)
    return {"manifest": manifest}


@app.post("/api/admin/restore")
async def restore_apply(request: Request):
    u = need_superadmin(request)
    b = await body(request)
    if b.get("confirmation") != "RESTORE":
        raise HTTPError(400, "Please type RESTORE to confirm.")
    manifest = await _open_upload(str(b.get("password") or ""), DATA / fbackup.PENDING)
    UPLOAD.unlink(missing_ok=True)
    ctx.auth.audit("backup_restore", u["username"], f"{manifest.get('host')} · {manifest.get('version')}", ip_of(request))
    asyncio.get_running_loop().call_later(1.0, os._exit, 3)     # systemd starts us again; the start applies the backup
    return {"ok": True, "manifest": manifest, "relogin": True}


@app.post("/api/admin/restart")
async def restart_app(request: Request):
    """Restart the whole program; systemd starts it again (Restart=always)."""
    u = need_admin(request)
    ctx.auth.audit("app_restart", u["username"], "", ip_of(request))
    from .n8_crash import mark_planned
    mark_planned(str(DATA), "n8m.service", "Neustart aus dem Adminbereich")   # kein „Absturz“ im Absturz-Wächter
    asyncio.get_running_loop().call_later(0.5, os._exit, 3)
    return {"ok": True}


# ---------------------------------------------------------------- 🌐 Netz, Ports & Domains (N8 Kit 1.4, Vorbild N8 Crosslink)
# HTTPS, Domain und die Web-Ports stehen NUR hier (nicht mehr unter Einstellungen).
_PORT_GROUPS = [
    ("🌐 Webinterface", "N8M (Web-Client), Admin-Center, ActiveSync, EWS, CalDAV/CardDAV und Autodiscover. HTTP- und HTTPS-Port gelten nur mit HTTPS (Let's Encrypt prüft immer auf Port 80).", [
        ("web.port", "Web-Port", "in", "TCP", "steht im systemd-Dienst (N8M_PORT) – mit HTTPS ist N8M unter dem HTTPS-Port erreichbar"),
        ("https.http_port", "HTTP-Port", "in", "TCP", "Let's-Encrypt-Prüfung und Weiterleitung auf HTTPS"),
        ("https.port", "HTTPS-Port", "in", "TCP", "https:// der Domain (Standard 443) – Telefone und Outlook erwarten 443")]),
]


def _mail_out_ports(vals: Dict[str, Any]) -> List[Dict[str, Any]]:
    """2.35.1: the outgoing ports of the mail server – depending on direct sending or upstream."""
    r = lambda k, lab, port, h, pr="TCP": {"key": k, "label": lab, "dir": "out", "proto": pr, "help": h, "value": port, "readonly": True}  # noqa: E731
    if mailcfg.outbound(vals) == "relay":
        tls = "TLS von Anfang an" if vals.get("mail.relay_tls") == "tls" else "STARTTLS"
        rows = [r("mail.up", "Upstream", int(vals.get("mail.relay_port") or 587), f"{vals.get('mail.relay_host')} – {tls}, Zertifikat geprüft")]
    else:
        rows = [r("mail.direct", "SMTP direkt (MX)", 25, "Zustellung an Gmail, Outlook & Co. – einziger Port zwischen Mailservern (STARTTLS); "
                                                            "ist er beim Anbieter gesperrt: Versand über einen Upstream (587, 465 oder 2525)")]
    rows += [r("mail.dns", "DNS", 53, "MX, SPF, DKIM, DMARC, DANE/MTA-STS der Empfänger nachschlagen", "UDP/TCP"),
             r("mail.https", "HTTPS", 443, "Let's Encrypt, Sperrlisten- und Adressprüfung (🩺 Direktversand prüfen)")]
    return rows


def _web_port() -> int:
    return int(os.environ.get("N8M_PORT", "8090") or 8090)


@app.get("/api/admin/ports")
async def admin_ports(request: Request):
    need_admin(request)
    vals = ctx.settings.all()
    groups = []
    for title, help_, rows in _PORT_GROUPS:
        out = []
        for k, lab, d, pr, h in rows:
            if k == "web.port":
                out.append({"key": k, "label": lab, "dir": d, "proto": pr, "help": h, "value": _web_port(), "readonly": True})
            elif k in vals:
                out.append({"key": k, "label": lab, "dir": d, "proto": pr, "help": h, "value": vals[k], "min": 1})
        groups.append({"title": title, "help": help_, "rows": out})
    if True:                                           # the mail ports are the heart of N8M-Groupware – always listed
        groups.append({"title": "✉️ E-Mail (N8 Mail)", "help": "Nur verschlüsselt: IMAP und SMTP für Mailprogramme nur mit TLS, Port 25 mit STARTTLS.",
                       "rows": [{"key": "mail.25", "label": "SMTP (MX)", "dir": "in", "proto": "TCP", "help": "Mail aus dem Internet (STARTTLS)", "value": 25, "readonly": True},
                                {"key": "mail.465", "label": "SMTPS", "dir": "in", "proto": "TCP", "help": "Senden aus Mailprogrammen, TLS von Anfang an", "value": 465, "readonly": True},
                                {"key": "mail.587", "label": "Submission", "dir": "in", "proto": "TCP", "help": "Senden aus Mailprogrammen, STARTTLS Pflicht", "value": 587, "readonly": True},
                                {"key": "mail.993", "label": "IMAPS", "dir": "in", "proto": "TCP", "help": "Lesen in Mailprogrammen (TLS)", "value": 993, "readonly": True},
                                *_mail_out_ports(vals)]})
    note = "Gespeichert, aber noch nicht aktiv – N8M-Groupware neu starten." if ctx.dashboard_restart_needed else ""
    return {"intro": "Alle Ports von N8M-Groupware an einer Stelle. Eingehend: in Firewall und Router freigeben, wenn das von außen "
                     "erreichbar sein soll. Ausgehend: die Gegenstelle muss erreichbar sein.",
            "groups": groups, "note": note, "restart": {"button": "N8M-Groupware neu starten", "url": "/api/admin/restart"}}


async def _save(request: Request, changes: Dict[str, Any]) -> List[str]:
    u = need_admin(request)
    try:
        changed = ctx.settings.update(changes, u["username"])
    except Exception as e:  # SettingsError
        raise HTTPError(400, str(e))
    keys = [f.key for f in changed]
    if any(k.startswith("https.") for k in keys):
        ctx.dashboard_restart_needed = True
    if keys:
        ctx.auth.audit("settings_changed", u["username"], ", ".join(keys), ip_of(request))
        event(f"⚙️ {u['username']}: Einstellungen {', '.join(keys)}")
        if any(k.startswith("feed.") for k in keys):
            feed_poke()
    return keys


@app.post("/api/admin/ports")
async def admin_ports_save(request: Request):
    b = await body(request)
    vals = b.get("values") or {}
    allowed = {"https.http_port", "https.port"}
    cur = ctx.settings.all()
    keys = await _save(request, {k: v for k, v in vals.items() if k in allowed and v != cur.get(k)})
    msg = "Nichts geändert." if not keys else "Gespeichert: " + ", ".join(keys) + "." + \
        (" N8M-Groupware braucht einen Neustart." if any(k.startswith("https.") for k in keys) else "")
    return {"ok": True, "message": msg, "changed": keys}


def _cert_info() -> Optional[Dict[str, Any]]:
    if _tls_manager is None or not _tls_manager.have_cert():
        return None
    try:
        import ssl as _ssl
        from datetime import datetime as _dt
        c = _ssl._ssl._test_decode_cert(str(_tls_manager.cert_file))
        exp = _dt.strptime(c.get("notAfter", ""), "%b %d %H:%M:%S %Y %Z")
        issuer = " ".join(v for part in c.get("issuer", ()) for k, v in part if k in ("organizationName", "commonName"))
        return {"days": (exp - _dt.utcnow()).days, "expires": exp.strftime("%d.%m.%Y"), "issuer": issuer, "staging": "STAGING" in issuer.upper()}
    except Exception:  # noqa: BLE001
        return {"days": None, "expires": "", "issuer": "", "staging": False}


def _dns(name: str) -> List[str]:
    try:
        return sorted({a[4][0] for a in socket.getaddrinfo(name, None)})
    except OSError:
        return []


@app.get("/api/admin/domains")
async def admin_domains(request: Request):
    need_admin(request)
    v = ctx.settings.all()
    on, dom = bool(v.get("https.enabled")), str(v.get("https.domain") or "").strip().lower()
    cert = _cert_info()
    targets = [{"id": i, "label": l} for i, l in HOST_TARGETS]
    sites = []
    for d, t in web_hosts(v):
        pending = bool(_tls_manager and (d not in _tls_manager.names() or _tls_manager.needs_expand()))
        info = ("HTTPS ist aus" if not on else "Zertifikat wird um diese Domain erweitert …" if pending
                else "Hauptname des Zertifikats" if d == dom else "gleiches Zertifikat")
        sites.append({"domain": d, "label": "🔒 Hauptname" if d == dom else "", "target": t, "targets": targets,
                      "https": on and cert is not None and not pending, "cert": cert if on and not pending else None,
                      "dns": await asyncio.to_thread(_dns, d), "info": info})
    waiting = set(json.loads(ctx.db.kv_get("mail.dns_waiting") or "[]"))
    for mh in mailcfg.cert_names(v):
        pending = bool(_tls_manager and (mh not in _tls_manager.names() or _tls_manager.needs_expand()))
        if mh in waiting:
            sites.append({"domain": mh, "label": "", "target_label": "✉️ Mail" if mh.startswith("mail.") else "✉️ MTA-STS",
                          "https": False, "cert": None, "dns": await asyncio.to_thread(_dns, mh), "remove": False, "renew": False,
                          "info": "wartet auf DNS – kommt automatisch aufs Zertifikat, sobald der Eintrag auf diesen Server zeigt"})
            continue
        sites.append({"domain": mh, "label": "", "target_label": "✉️ Mail" if mh.startswith("mail.") else "✉️ MTA-STS",
                      "https": on and cert is not None and not pending, "cert": cert if on and not pending else None,
                      "dns": await asyncio.to_thread(_dns, mh), "remove": False,
                      "info": ("HTTPS ist aus – der Mailserver braucht das Let's-Encrypt-Zertifikat" if not on else
                               "Zertifikat wird um diese Domain erweitert …" if pending else "gleiches Zertifikat – Postfix und Dovecot nutzen es")})
    hint = "HTTPS ist an, aber es ist keine Domain eingetragen." if on and not dom else \
        ("HTTPS ist eingeschaltet, läuft aber erst nach einem Neustart von N8M-Groupware." if on and _tls_manager is None else "")
    add = {"allowed": True, "email": v.get("https.email", ""), "staging": bool(v.get("https.staging")),
           "placeholder": "admin.example.org" if dom else "webmail.example.org", "targets": targets, "target": "n8m",
           "button": "Domain eintragen & Zertifikat holen",
           "reason": ("Jede Domain oder Subdomain zeigt, was du unter „Zeigt“ wählst: ✉️ den Web-Client N8M oder ⚙️ das Admin-Center – "
                      "jederzeit umstellbar. Vorschlag nach dem Namen: admin.… und verwaltung.… → ⚙️ Admin-Center, alles andere → ✉️ N8M. "
                      "Alle Domains kommen auf ein Let's-Encrypt-Zertifikat; die DNS-Einträge müssen auf diesen Server zeigen.")}
    return {"intro": "Eigene Domains und Subdomains mit kostenlosem Zertifikat von Let's Encrypt – je Domain wählbar, ob sie ✉️ N8M "
                     "(den Web-Client) oder das ⚙️ Admin-Center zeigt. Das Admin-Center gibt es immer auch unter /admin, N8M unter /n8m und /owa. "
                     "N8M-Groupware macht HTTPS selbst (certbot, ohne nginx). Voraussetzung: die Domains zeigen per DNS auf diesen Server und "
                     "der HTTP-Port (Let's Encrypt prüft immer auf 80) und der HTTPS-Port sind aus dem Internet erreichbar (siehe 🔌 Ports).",
            "hint": hint, "sites": sites, "renew_auto": True if (on and _tls_manager is not None) else None,
            "options": [{"key": "https.enabled", "label": "HTTPS mit Let's Encrypt", "value": on,
                         "help": "Aus = nur http://IP:Web-Port. Ein- und Ausschalten startet N8M-Groupware neu."}],
            "add": add}


def _restart_soon(why: str) -> None:
    from .n8_crash import mark_planned
    mark_planned(str(DATA), "n8m.service", why)
    asyncio.get_running_loop().call_later(1.0, os._exit, 3)


@app.post("/api/admin/domains")
async def admin_domains_add(request: Request):
    b = await body(request)
    dom = str(b.get("domain") or "").strip().lower().rstrip(".")
    if not _HOST_RE.fullmatch(dom):
        raise HTTPError(400, "Keine gültige Domain")
    hosts = web_hosts()
    target = str(b.get("target") or auto_target(dom) or "n8m")
    if target not in dict(HOST_TARGETS):
        raise HTTPError(400, "Unbekanntes Ziel")
    if dom in dict(hosts) or dom in mailcfg.cert_names(ctx.settings.all()):
        raise HTTPError(400, "Diese Domain ist schon eingetragen.")
    what = dict(HOST_TARGETS)[target]
    main = str(ctx.settings.get("https.domain") or "").strip().lower()
    if main:                                    # a further domain on the same certificate
        mail_kick()
        await _save(request, {**_hosts_changes(hosts + [(dom, target)]),
                              "https.email": str(b.get("email") or ctx.settings.get("https.email") or "").strip()})
        if ctx.settings.get("https.enabled"):
            if _tls_main is not None:            # 2.27: the certificate is extended in place – no restart
                ctx.tasks.append(asyncio.ensure_future(tls_refresh(f"Domain {dom}")))
                return {"ok": True, "message": f"{dom} zeigt jetzt {what}. Das Zertifikat wird im laufenden Betrieb erweitert – "
                                               f"in einer Minute unter https://{dom}/ öffnen."}
            _restart_soon("Domain hinzugefügt")
            return {"ok": True, "message": f"{dom} zeigt jetzt {what}. N8M-Groupware startet neu und erweitert das Zertifikat – "
                                           f"in einer Minute unter https://{dom}/ öffnen."}
        return {"ok": True, "message": f"{dom} zeigt jetzt {what} (HTTPS ist aus: http://{dom}/)."}
    await _save(request, {**_hosts_changes([(dom, target)] + hosts), "https.domain": dom, "https.email": str(b.get("email") or "").strip(),
                          "https.staging": bool(b.get("staging")), "https.enabled": True})
    _restart_soon("HTTPS/Domain geändert")
    return {"ok": True, "message": f"{dom} eingetragen ({what}), HTTPS ist an. N8M-Groupware startet neu und holt das Zertifikat – "
                                   f"in einer Minute unter https://{dom}/ öffnen."}


@app.post("/api/admin/domains/{domain}/target")
async def admin_domains_target(domain: str, request: Request):
    b = await body(request)
    d, target = domain.strip().lower(), str(b.get("target") or "")
    if target not in dict(HOST_TARGETS):
        raise HTTPError(400, "Unbekanntes Ziel")
    hosts = web_hosts()
    if d not in dict(hosts):
        raise HTTPError(404, "Diese Domain ist nicht eingetragen.")
    await _save(request, _hosts_changes([(h, target if h == d else t) for h, t in hosts]))
    what, note = dict(HOST_TARGETS)[target], ""
    return {"ok": True, "message": f"{d} zeigt jetzt {what} – sofort, ohne Neustart.{note}"}


@app.post("/api/admin/domains/{domain}/renew")
async def admin_domains_renew(domain: str, request: Request):
    need_admin(request)
    if _tls_manager is None:
        raise HTTPError(400, "HTTPS läuft noch nicht – erst einschalten und N8M-Groupware neu starten.")
    if domain.strip().lower() not in _tls_manager.names():
        _restart_soon("Zertifikat um eine Domain erweitern")
        return {"ok": True, "message": "Die Domain ist noch nicht im laufenden Zertifikat – N8M-Groupware startet neu und erweitert es."}
    fresh = not _tls_manager.have_cert() or _tls_manager.needs_expand()
    ok = await (_tls_manager.obtain() if fresh else _tls_manager.renew())
    have = _tls_manager.have_cert()
    return {"ok": bool(ok) or have, "message": "Zertifikat geholt bzw. aktuell." if ok or have else
            "certbot ist fehlgeschlagen – zeigt die Domain auf diesen Server und ist Port 80 von außen erreichbar? Einzelheiten im Log."}


@app.delete("/api/admin/domains/{domain}")
async def admin_domains_remove(domain: str, request: Request):
    d = domain.strip().lower()
    hosts = web_hosts()
    if d not in dict(hosts):
        raise HTTPError(404, "Diese Domain ist nicht eingetragen.")
    rest = [(h, t) for h, t in hosts if h != d]
    main = str(ctx.settings.get("https.domain") or "").strip().lower()
    if d != main:
        await _save(request, _hosts_changes(rest))
        if ctx.settings.get("https.enabled"):
            if _tls_main is not None:
                ctx.tasks.append(asyncio.ensure_future(tls_refresh(f"Domain {d} entfernt")))
            else:
                _restart_soon("Domain entfernt")
        return {"ok": True, "message": f"{domain} entfernt." + (" Die Portal-Seite bleibt unter /portal erreichbar." if dict(hosts)[d] == "portal" else "")}
    if rest:                                    # the next domain becomes the certificate's main name
        await _save(request, {**_hosts_changes(rest), "https.domain": rest[0][0]})
        _restart_soon("Hauptdomain entfernt")
        return {"ok": True, "message": f"{domain} entfernt – {rest[0][0]} ist jetzt der Hauptname des Zertifikats. N8M-Groupware startet neu."}
    await _save(request, {**_hosts_changes([]), "https.domain": "", "https.enabled": False})
    _restart_soon("HTTPS/Domain geändert")
    return {"ok": True, "message": f"{domain} entfernt, HTTPS ist aus. N8M-Groupware startet neu."}


@app.post("/api/admin/domains/options")
async def admin_domains_options(request: Request):
    b = await body(request)
    if "https.enabled" not in b:
        raise HTTPError(400, "unbekannte Option")
    await _save(request, {"https.enabled": bool(b["https.enabled"])})
    _restart_soon("HTTPS ein/aus")
    return {"ok": True, "message": "HTTPS " + ("eingeschaltet" if b["https.enabled"] else "ausgeschaltet") + " – N8M-Groupware startet neu."}


@app.post("/api/admin/power")
async def power(request: Request):
    u = need_admin(request)
    if u["role"] != "superadmin":
        raise HTTPError(403, "Only the superadmin may reboot the machine.")
    b = await body(request)
    try:
        r = await ctx.system.power(str(b.get("action", "")))
    except ValueError as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit(str(b.get("action")), u["username"], "", ip_of(request))
    return {"ok": r["rc"] == 0}


# ---------------------------------------------------------------- Dienste, Berechtigungen & sudo, Update-Protokoll (scripts/n8-admin.sh)
@app.get("/api/admin/services")
async def services_list(request: Request):
    need_admin(request)
    return {"ready": ctx.n8.ready, "units": await ctx.n8.units()}


@app.post("/api/admin/services/{unit}/{action}")
async def services_action(unit: str, action: str, request: Request):
    u = need_admin(request)
    ok, out = await ctx.n8.unit_action(unit, action)
    ctx.auth.audit("service", u["username"], f"{action} {unit}: {'ok' if ok else out[:120]}", ip_of(request))
    if not ok:
        raise HTTPError(400, out or "failed")
    return {"ok": ok, "message": out, "units": await ctx.n8.units(), "self": action in ("restart", "stop") and unit == own_unit()}


@app.get("/api/admin/perms")
async def perms_check(request: Request):
    need_admin(request)
    return await ctx.n8.check_perms()


@app.post("/api/admin/perms/fix")
async def perms_fix(request: Request):
    u = need_admin(request)
    ok, out = await ctx.n8.fix_perms()
    ctx.auth.audit("perms_fix", u["username"], "ok" if ok else "errors remain", ip_of(request))
    return {"ok": ok, "message": out, "check": await ctx.n8.check_perms()}


# Abstürze (N8 Kit 1.3): crash-hook von scripts/n8-admin.sh (auch für den Java-FRN-Server), Keep-Alive und n8_crash.CrashWatch
# schreiben <Datenordner>/crashes.jsonl – gleiche Adressen in allen N8-Systemen
@app.get("/api/admin/crashes")
async def crashes_get(request: Request):
    need_admin(request)
    return await asyncio.to_thread(ctx.n8.crashes)


@app.get("/api/admin/crashes/{cid}")
async def crash_get(cid: str, request: Request):
    need_admin(request)
    txt = await asyncio.to_thread(ctx.n8.crash_log, cid)
    if txt is None:
        raise HTTPError(404, "Befund nicht gefunden")
    return {"id": cid, "log": txt}


@app.post("/api/admin/crashes/ack")
async def crashes_ack(request: Request):
    need_admin(request)
    b = await body(request)
    b = b if isinstance(b, dict) else {}
    ids = b.get("ids") if isinstance(b.get("ids"), list) else []
    return await asyncio.to_thread(ctx.n8.crash_ack, [str(i) for i in ids][:500], bool(b.get("all")))

@app.post("/api/admin/crashes/delete")
async def crashes_delete(request: Request):
    need_admin(request)
    b = await body(request)
    b = b if isinstance(b, dict) else {}
    ids = b.get("ids") if isinstance(b.get("ids"), list) else []
    return await asyncio.to_thread(ctx.n8.crash_delete, [str(i) for i in ids][:500], bool(b.get("all")))


@app.get("/api/admin/keepalive")
async def keepalive_get(request: Request):
    need_admin(request)
    return ctx.n8.keepalive()


@app.post("/api/admin/keepalive")
async def keepalive_set(request: Request):
    u = need_admin(request)
    b = await body(request)
    try:
        c = ctx.n8.keepalive_set(b)
    except (ValueError, TypeError) as e:
        raise HTTPError(400, str(e))
    ctx.auth.audit("keepalive", u["username"], ", ".join(f"{k}={'…' if 'url' in k and v else v}" for k, v in c.items()), ip_of(request))
    return ctx.n8.keepalive()


@app.get("/api/n8/health")
async def n8_health(request: Request):
    """Für den Keep-Alive (scripts/n8-admin.sh): Zustand der Teile – nur direkt von diesem Rechner, nie über einen Proxy."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1") or any(h in request.headers for h in ("x-forwarded-for", "x-real-ip", "forwarded", "via")):
        raise HTTPError(403, "local only")
    st = await asyncio.to_thread(mailcfg.read_state, DATA)
    on = bool(ctx.settings.get("mail.enabled")) and bool(st.get("configured"))
    return {"ok": True, "items": {"web": {"ok": True}, "mail": {"ok": True, "warning": "" if on or DEMO else "Mailserver noch nicht eingerichtet"}}}


@app.get("/api/admin/update-log")
async def update_log(request: Request):
    need_admin(request)
    return ctx.n8.update_state()


@app.get("/api/admin/logs")
async def logs(request: Request):
    need_admin(request)
    return {"entries": list(EVENTS)}


@app.get("/api/admin/journal")
async def journal(request: Request, lines: int = 300, unit: str = "n8m"):
    """The journal of N8M-Groupware or of a part of the mail server (postfix, dovecot, rspamd)."""
    need_admin(request)
    unit = unit if unit in ("n8m", "postfix", "dovecot", "rspamd") else "n8m"
    return {"text": await ctx.system.journal(lines, unit)}


# ---------------------------------------------------------------- background
async def hourly_update_check() -> None:
    """One check shortly after start, then at every full hour. Never installs anything by itself."""
    await asyncio.sleep(30)
    while True:
        next_check = (int(time.time() // 3600) + 1) * 3600 + 5
        try: await check_all_updates(True)
        except Exception: log.exception("update check")
        await asyncio.sleep(max(1, next_check - time.time()))


async def background() -> None:
    n = 0
    while True:
        try:
            if n % 720 == 5:
                await asyncio.to_thread(cleanup)
            if n % 720 == 9:                            # 🧹 weekly database maintenance, checked every hour
                await dbmaint_check()
        except Exception:
            log.exception("background")
        n += 1
        await asyncio.sleep(5)


def cleanup() -> Dict[str, int]:
    """Every hour: expired logins, OAuth tokens and audit entries older than a year go – in batches, so nothing waits for a big DELETE."""
    now = time.time()
    out = {"sessions": ctx.db.purge("sessions", "expires_at < ?", (now,)),
           "mail_oauth": fmoauth.cleanup(ctx.db),
           "audit": ctx.db.purge("audit", "ts < ?", (now - 365 * 86400,))}       # the change log keeps one year
    ctx.db.x("PRAGMA optimize")
    return out


# ---------------------------------------------------------------- 🧹 2.44: weekly database maintenance (n8_dbmaint.py)
DBMAINT_KEY, DBMAINT_HIST = "dbmaint.last", "dbmaint.history"
_DBMAINT_RUN = threading.Lock()


def _dbmaint_last() -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(ctx.db.kv_get(DBMAINT_KEY) or "null")
        return d if isinstance(d, dict) else None
    except ValueError:
        return None


def _dbmaint_plan() -> Tuple[int, int]:
    """(weekday as in time.localtime – 0 = Monday, hour); the setting counts like cron (0 = Sunday)."""
    s = ctx.settings.all()
    try:
        wd = (int(s.get("dbmaint.weekday") or 0) - 1) % 7
    except ValueError:
        wd = 6
    return wd, max(0, min(23, int(s.get("dbmaint.hour") or 0)))


def db_maintenance(actor: str = "auto", vacuum: bool = False) -> Dict[str, Any]:
    """Purge old data, check, shrink, optimize, checkpoint – result in kv dbmaint.last (+ the last 12 in dbmaint.history)."""
    if not _DBMAINT_RUN.acquire(blocking=False):
        return {"ok": False, "error": "The maintenance is running already.", "running": True}
    try:
        res = ctx.db.maintain(purge=cleanup, vacuum=vacuum, actor=actor, log=log.warning)
        ctx.db.kv_set(DBMAINT_KEY, json.dumps(res))
        try:
            hist = json.loads(ctx.db.kv_get(DBMAINT_HIST) or "[]")
        except ValueError:
            hist = []
        hist = ([{k: res.get(k) for k in ("time", "ok", "mode", "duration", "freed_bytes", "check", "error", "actor")}]
                + [h for h in hist if isinstance(h, dict)])[:12]
        ctx.db.kv_set(DBMAINT_HIST, json.dumps(hist))
        mb = (res.get("freed_bytes") or 0) / 1048576
        if res.get("ok"):
            log.info("database maintenance: %s, %.1f MB freed, %.1f s", res.get("mode"), mb, res.get("duration") or 0)
            event(f"🧹 Datenbank optimiert ({res.get('mode')}, {mb:.1f} MB frei, {res.get('duration', 0):.1f} s)")
        else:
            log.error("database maintenance failed: %s", res.get("error"))
            event(f"⚠️ Datenbank-Wartung fehlgeschlagen: {res.get('error')}")
        return res
    finally:
        _DBMAINT_RUN.release()


async def dbmaint_check() -> None:
    """Called every hour from background(): runs the maintenance when it is due."""
    if not ctx.settings.get("dbmaint.on"):
        return
    wd, hour = _dbmaint_plan()
    if fdbmaint.due(_dbmaint_last(), weekday=wd, hour=hour):
        await asyncio.to_thread(db_maintenance, "auto")


def _dbmaint_status() -> Dict[str, Any]:
    wd, hour = _dbmaint_plan()
    last = _dbmaint_last()
    with ctx.db.lock:
        info = fdbmaint.info(ctx.db.conn, ctx.db.path)
    try:
        hist = json.loads(ctx.db.kv_get(DBMAINT_HIST) or "[]")
    except ValueError:
        hist = []
    return {"on": bool(ctx.settings.get("dbmaint.on")), "weekday": wd, "hour": hour, "info": info, "last": last,
            "history": hist, "next": fdbmaint.next_run(last, weekday=wd, hour=hour) if ctx.settings.get("dbmaint.on") else None,
            "running": _DBMAINT_RUN.locked(), "encrypted": ctx.db.encrypted, "version": fdbmaint.VERSION}


@app.get("/api/admin/dbmaint")
async def dbmaint_status(request: Request):
    need_admin(request)
    return await asyncio.to_thread(_dbmaint_status)


@app.post("/api/admin/dbmaint/run")
async def dbmaint_run(request: Request):
    """🧹 Optimize now – with {"vacuum": true} a full VACUUM (also defragments; holds the database a moment)."""
    u = need_admin(request)
    b = await body(request)
    vac = bool(b.get("vacuum"))
    ctx.auth.audit("db_maintenance", u["username"], "full VACUUM" if vac else "optimize", ip_of(request))
    res = await asyncio.to_thread(db_maintenance, u["username"], vac)
    if res.get("running"):
        raise HTTPError(409, res["error"])
    return {"ok": bool(res.get("ok")), "result": res, "status": await asyncio.to_thread(_dbmaint_status)}


async def _startup() -> None:
    global ctx
    if ctx is None:
        ctx = Ctx()
    ctx.auth.on_mail_change = _mail_users_changed      # ✉️ new users / passwords → mailbox list of the mail server
    if _RESTORED.get("ok"):
        ctx.auth.audit("backup_restored", "system", (_RESTORED.get("manifest") or {}).get("created_by", ""), "")
        mail_kick()
    ctx.tasks.append(asyncio.ensure_future(background()))
    ctx.tasks.append(asyncio.ensure_future(hourly_update_check()))
    if not DEMO:
        ctx.tasks.append(asyncio.ensure_future(legal_sync_loop()))     # ⚖️ Impressum & Datenschutz vom Portal
    ctx.tasks.append(asyncio.ensure_future(mail_auto_loop()))      # ✉️ new mail domains → certificate → mail server
    event(f"✉️ N8M-Groupware {__version__} gestartet")


async def _shutdown() -> None:
    if ctx:
        for t in ctx.tasks:
            t.cancel()


CRASH_SERVICES = [   # which part of N8M-Groupware is in a stack (crash reports, also for the crash hook)
    (r"/n8m/(eas|wbxml|eas_tz)\.py$", "ActiveSync"), (r"/n8m/ews\.py$", "EWS"), (r"/n8m/(dav|davrights)\.py$", "CalDAV/CardDAV"),
    (r"/n8m/(webmail|htmlsafe)\.py$", "Web-Client"), (r"/n8m/(mailcfg|mailshare|mailrules|mailpw)\.py$", "Mailserver"),
    (r"/n8m/(mfa|webauthn|mailoauth)\.py$", "Anmeldung (2FA, Passkeys, OAuth)"), (r"/n8m/db\.py$", "Datenbank"),
    (r"/n8m/(backup|n8mig|portalimport)\.py$", "Backup & Umzug"), (r"/n8m/updater\.py$", "Update-Prüfung"), (r"/n8m/tls\.py$", "HTTPS"),
    (r"/n8m/auth\.py$", "Anmeldung"), (r"/n8m/(settings|system)\.py$", "Einstellungen & System"),
    (r"/n8m/app\.py$", "N8M-Groupware"), (r"/(uvicorn|starlette|fastapi|radicale)/", "Webinterface"),
]


@contextlib.asynccontextmanager
async def lifespan(_app):
    if not DEMO:       # Absturz-Melder (N8 Kit): Hänger der Event-Loop, abgestürzte Tasks, harter Absturz → Admin → System → 💥 Abstürze
        try:
            from .n8_crash import CrashWatch
            CrashWatch(str(DATA), app="N8M-Groupware", unit="n8m.service", services=CRASH_SERVICES).install()
        except Exception as e:  # noqa: BLE001
            log.warning("Absturz-Melder nicht aktiv: %s", e)
    await _startup()
    yield
    await _shutdown()


app.router.lifespan_context = lifespan
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


_tls_manager = None


class _Server:
    """Uvicorn server without per-instance signal handlers (HTTP + HTTPS share one process)."""
    @staticmethod
    def make(app_, **kwargs):
        import contextlib
        import uvicorn

        class Server(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self):
                yield

        kwargs.setdefault("log_level", "warning")
        kwargs.setdefault("access_log", False)
        kwargs.setdefault("loop", "asyncio")
        kwargs.setdefault("proxy_headers", True)
        kwargs.setdefault("forwarded_allow_ips", "127.0.0.1")
        kwargs.setdefault("timeout_graceful_shutdown", 5)   # ⚡ 2.59: open live streams of the portal page do not hold a restart
        for k, v in _sec.UVICORN_KWARGS.items():
            kwargs.setdefault(k, v)          # no "server: uvicorn" header
        return Server(uvicorn.Config(app_, **kwargs))


_SELF = {"host": "127.0.0.1", "port": 8090}


async def _serve(host: str, port: int) -> None:
    """Run the dashboard and (when enabled) the ACME HTTP listener + HTTPS server."""
    _SELF.update(host=host, port=port)
    import signal
    global ctx, _tls_manager, _tls_main
    if ctx is None:
        res = fbackup.apply_pending(DATA)      # restore prepared in the web interface: before the DB opens
        if res:
            _RESTORED.update(res)
            log.warning("Backup restored: %s", "ok" if res.get("ok") else res.get("error"))
        res = n8_dbcrypt.apply_pending(DATA, "n8m.db")   # 🔐 assistant: encrypt the database before it is opened
        if res:
            log.warning("Database encryption: %s", "ok" if res.get("ok") else res.get("error"))
        ctx = Ctx()
    https_cfg = {
        "enabled": ctx.settings.get("https.enabled"),
        "domain": ctx.settings.get("https.domain"),
        "email": ctx.settings.get("https.email"),
        "staging": ctx.settings.get("https.staging"),
        "http_port": ctx.settings.get("https.http_port"),
        "port": ctx.settings.get("https.port"),
        "letsencrypt": True,
        # the portal page's own domain goes on the same certificate (one more name, SAN)
        "extra": _cert_plan()["extra"],          # further domains (Live, 📰 portal) and ✉️ mail names whose DNS is ready          # ✉️ mail.<domain> (and mta-sts.<domain>) of N8 Mail
    }
    servers, server_tasks, helpers = [], [], []
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stop_all():
        stopping.set()
        for srv in servers:
            srv.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_all)
        except (NotImplementedError, RuntimeError):
            pass

    async def serve_contained(srv):
        try:
            await srv.serve()
        except SystemExit:
            log.exception("Uvicorn server exited unexpectedly")

    async def start(srv, optional=False):
        servers.append(srv)
        task = asyncio.create_task(serve_contained(srv))
        while not srv.started and not task.done() and not stopping.is_set():
            await asyncio.sleep(0.05)
        if not srv.started and not stopping.is_set():
            servers.remove(srv)
            if optional:
                return None
            raise RuntimeError(f"Web-Port {srv.config.port} ist belegt oder nicht erlaubt.")
        server_tasks.append(task)
        return srv

    if https_cfg["enabled"]:
        from .tls import CertManager, build_http_app
        cm = CertManager(https_cfg, DATA)
        _tls_manager = cm
        http_app = build_http_app(cm, redirect=True)
        await start(_Server.make(http_app, host=host, port=cm.http_port, lifespan="off"), optional=False)

        def tls_server(lifespan):
            return _Server.make(app, host=host, port=cm.https_port, lifespan=lifespan,
                                ssl_certfile=cm.cert_file, ssl_keyfile=cm.key_file)

        async def renew_loop(main_server):
            while not stopping.is_set():
                await asyncio.sleep(12 * 3600)
                if await cm.renew() and main_server.config.ssl is not None:
                    main_server.config.ssl.load_cert_chain(cm.cert_file, cm.key_file)
                    log.info("Let's Encrypt Zertifikat neu geladen.")
                    await _mail_after_cert("certs")

        if cm.have_cert():
            main = await start(tls_server("on"))
            _tls_main = main
            log.info("N8M-Groupware HTTPS aktiv: %s", cm.https_url())
            if port not in (cm.http_port, cm.https_port):
                await start(_Server.make(http_app, host=host, port=port, lifespan="off"), optional=True)
            helpers.append(asyncio.create_task(renew_loop(main)))

            async def expand(main_server):
                """A domain was added (portal): fetch the certificate with all names, then reload it in place."""
                if await cm.obtain() and main_server.config.ssl is not None:
                    main_server.config.ssl.load_cert_chain(cm.cert_file, cm.key_file)
                    log.info("Zertifikat jetzt für %s", ", ".join(cm.names()))
                    await _mail_after_cert("apply")
                elif not stopping.is_set():
                    log.error("Zertifikat für %s konnte nicht erweitert werden – DNS und Port 80 prüfen", ", ".join(cm.names()))

            if cm.needs_expand():
                helpers.append(asyncio.create_task(expand(main)))
        else:
            # Keep the dashboard available while certbot obtains its first certificate.
            fallback_port = port if port not in (cm.http_port, cm.https_port) else 8080
            await start(_Server.make(app, host=host, port=fallback_port, lifespan="on"))
            log.info("Noch kein Zertifikat. N8M-Groupware vorübergehend unter http://%s:%s erreichbar.", host, fallback_port)

            async def obtain_then_serve():
                if await cm.obtain() and not stopping.is_set():
                    main = await start(tls_server("off"), optional=True)
                    if main:
                        global _tls_main
                        _tls_main = main
                        log.info("Let's Encrypt HTTPS ist aktiv: %s", cm.https_url())
                        await renew_loop(main)
                    else:
                        log.error("HTTPS-Port %s konnte nicht geöffnet werden.", cm.https_port)
                elif not stopping.is_set():
                    log.error("Let's Encrypt Zertifikat nicht verfügbar; N8M-Groupware bleibt vorübergehend auf HTTP.")

            helpers.append(asyncio.create_task(obtain_then_serve()))
    else:
        await start(_Server.make(app, host=host, port=port, lifespan="on"))
        log.info("N8M-Groupware HTTP aktiv auf %s:%s", host, port)

    # 🔐 2.57: Dovecot asks here whether an OAuth token is valid (XOAUTH2 / OAUTHBEARER) – only on 127.0.0.1
    auth_srv = _Server.make(mailauth_app, host="127.0.0.1", port=mailcfg.mailauth_port(), lifespan="off", log_level="warning")
    servers.append(auth_srv)
    helpers.append(asyncio.create_task(serve_contained(auth_srv)))

    stop_wait = asyncio.create_task(stopping.wait())
    if server_tasks:
        await asyncio.wait([*server_tasks, stop_wait], return_when=asyncio.FIRST_COMPLETED)
    stop_all()
    for task in helpers:
        task.cancel()
    pending = [task for task in server_tasks if not task.done()]
    if pending:
        await asyncio.wait(pending, timeout=8)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(_serve(os.environ.get("N8M_BIND", "0.0.0.0"),
                           int(os.environ.get("N8M_PORT", "8090"))))
    except KeyboardInterrupt:
        pass
