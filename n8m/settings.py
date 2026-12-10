"""
Settings of N8M-Groupware, stored in SQLite (table ``settings``). A setting never saved has its default.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .db import DB


class SettingsError(Exception):
    """Message is shown to the user."""


@dataclass(frozen=True)
class Field:
    key: str
    section: str
    label: str
    kind: str                 # text | int | bool | choice | password | longtext
    default: Any
    help: str = ""
    choices: Sequence[Tuple[Any, str]] = ()
    min: Optional[float] = None
    max: Optional[float] = None
    pattern: str = ""


SECTIONS: List[Tuple[str, str, str]] = [
    ("dashboard", "✉️ Groupware", "Name of the groupware, login and security"),
    ("data", "🗄️ Data", "Weekly maintenance of the database"),
    ("feed", "📰 N8-Portal", "Live box of N8M-Groupware on the N8-Portal, emergency access and news ticker of the portal"),
    ("https", "🔒 HTTPS & web", "Automatic HTTPS certificates with Let’s Encrypt (requires public DNS and ports 80/443)"),
]

FIELDS: List[Field] = [
    Field("dashboard.title", "dashboard", "Title", "text", "N8M-Groupware"),
    Field("dashboard.subtitle", "dashboard", "Subtitle", "text", "Mail · Kalender · Kontakte"),
    Field("dashboard.session_hours", "dashboard", "Login valid for (hours)", "int", 12, min=1, max=720),
    Field("auth.mfa_required", "dashboard", "Two-factor login required", "choice", "off",
          "Who must use an authenticator app or a passkey. Without it the admin area stays closed (admins) or the account shows the setup first (everybody)",
          choices=[("off", "Nobody (everybody may)"), ("admins", "Admins"), ("all", "Everybody")]),
    Field("auth.notify", "dashboard", "Security mails", "bool", True,
          "With N8 Mail: users get a mail into their own mailbox when two-factor login, passkeys, app passwords or OAuth connections change, and when somebody enters many wrong codes"),
    Field("dbmaint.on", "data", "Optimize and shrink the database once a week", "bool", True,
          "Check, give free space back (incremental VACUUM), ANALYZE/optimize and WAL checkpoint – works with the encrypted database too"),
    Field("dbmaint.weekday", "data", "Maintenance day", "choice", "0", "",
          choices=[("1", "Monday"), ("2", "Tuesday"), ("3", "Wednesday"), ("4", "Thursday"), ("5", "Friday"), ("6", "Saturday"), ("0", "Sunday")]),
    Field("dbmaint.hour", "data", "Maintenance hour", "int", 4, "Local time of the server, 0–23 – a quiet hour at night", min=0, max=23),
    Field("feed.enabled", "feed", "Answer the N8-Portal", "bool", False,
          "The N8-Portal shows a live box of this server (mailboxes, devices, state of the mail server) and hands out its 🆘 emergency access"),
    Field("feed.key", "feed", "Sync key", "password", "",
          "The same key as in the widget on the portal (📰 Portal → 🧩 Widgets → ✉️ N8M-Groupware) – „🔑 New key“ makes one"),
    Field("web.hosts", "web", "Domains and what they show", "longtext", "",
          "Set under 🌐 Network, ports & domains → 🔒 Domains & HTTPS"),
    Field("mail.enabled", "mail", "Mail server on", "bool", False,
          "Postfix + Dovecot + Rspamd on this machine: every dashboard user gets a mailbox with the same password"),
    Field("mail.domains", "mail", "Mail domains", "text", "",
          "Comma separated, the first one is the main domain – each one gets mail.<domain> on the Let's Encrypt certificate",
          pattern=r"[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}(\s*,\s*[A-Za-z0-9.\-]+\.[A-Za-z]{2,63})*"),
    Field("mail.auto_domains", "mail", "Add mail domains automatically", "bool", True,
          "Every domain under 🔒 Domains & HTTPS also becomes a mail domain (news.example.org → example.org); mail.<domain> gets on the "
          "Let's Encrypt certificate by itself as soon as its DNS points to this server"),
    Field("mail.outbound", "mail", "Sending", "choice", "direct",
          "Direct: this server delivers to the mail server of the receiver itself (port 25 outgoing, PTR, SPF, DKIM – „🩺 Check direct "
          "sending“ shows what is missing). Upstream: everything goes through the server of your provider",
          choices=[("direct", "📤 Direct (to the receiver's MX)"), ("relay", "🔁 Through the upstream (smarthost)")]),
    Field("mail.direct_ip", "mail", "Direct: send over", "choice", "ipv4",
          "Gmail and others want a matching reverse DNS (PTR) for every sending address – for IPv6 it is often missing",
          choices=[("ipv4", "IPv4 only (recommended)"), ("prefer4", "IPv4 first, IPv6 if needed"), ("any", "IPv4 and IPv6")]),
    Field("mail.relay_host", "mail", "Upstream (smarthost)", "text", "",
          "Only for „Through the upstream“: the server of your provider, e.g. smtp.provider.de",
          pattern=r"[A-Za-z0-9.\-]+"),
    Field("mail.relay_port", "mail", "Upstream port", "int", 587,
          "587 = STARTTLS, 465 = TLS from the start, 2525 = STARTTLS on the alternative port of many relay services (when 587 is blocked too)",
          choices=[(587, "587 – Submission (STARTTLS)"), (465, "465 – SMTPS (TLS)"), (2525, "2525 – alternative (STARTTLS)")], min=1, max=65535),
    Field("mail.relay_tls", "mail", "Upstream encryption", "choice", "starttls", "Always encrypted – never plain text",
          choices=[("starttls", "STARTTLS (port 587)"), ("tls", "TLS / SMTPS (port 465)")]),
    Field("mail.relay_user", "mail", "Upstream user", "text", ""),
    Field("mail.relay_password", "mail", "Upstream password", "password", ""),
    Field("mail.relay_spf", "mail", "SPF of the upstream", "text", "",
          "For the DNS template, e.g. include:_spf.provider.de – your provider names it", pattern=r"[A-Za-z0-9.:_/\- ]*"),
    Field("mail.inbound_tls", "mail", "Port 25: encryption required", "bool", False,
          "On: other mail servers must use TLS (STARTTLS) to deliver – the few without TLS are refused, test tools like MXToolbox too (530 Must issue a STARTTLS command first). RFC 3207 advises against it for a public MX. Mail programs always need TLS."),
    Field("mail.quota_mb", "mail", "Mailbox size (MB)", "int", 2048, "", min=50, max=1048576),
    Field("mail.signature", "mail", "Server signature", "longtext", "",
          "Offered to every user in the webmail (✍️ Signatures). HTML or text; placeholders: {name} {username} {address} {domain} {title}"),
    Field("mail.signature_force", "mail", "Add the server signature to every webmail mail", "bool", False,
          "On: it is added below every mail sent from the webmail (e.g. a legal notice) – the users cannot remove it"),
    Field("mail.dav", "mail", "Calendar and contacts (CalDAV/CardDAV)", "bool", True,
          "On: every mailbox gets a calendar and an address book – in the webmail and for Thunderbird, iPhone, Android (DAVx⁵) and Outlook at https://<domain>/dav/"),
    Field("mail.autodiscover", "mail", "Autodiscover (Outlook, phones, Thunderbird)", "bool", True,
          "On: Outlook, iPhone, Android and Thunderbird set up the account from the address and the password alone – autodiscover.<domain> and autoconfig.<domain> come onto the certificate as soon as their DNS points here"),
    Field("mail.activesync", "mail", "Exchange ActiveSync", "bool", True,
          "On: phones and Outlook sync mail, calendar and contacts over ActiveSync (Exchange account) at https://mail.<domain>/Microsoft-Server-ActiveSync – login with the dashboard user name or the address and the dashboard password"),
    Field("mail.ews", "mail", "Exchange Web Services (EWS)", "bool", True,
          "On: mail programs with an Exchange (EWS) account – e.g. Outlook for Mac, MailCraft, Thunderbird with an EWS add-on – work at https://mail.<domain>/EWS/Exchange.asmx: folders, mail, sending, drafts, automatic replies and rules"),
    Field("mail.oauth", "mail", "OAuth for mail programs (XOAUTH2 / OAUTHBEARER)", "bool", True,
          "On: mail programs and apps can log in with OAuth 2.0 instead of the password – IMAP and SMTP (XOAUTH2, OAUTHBEARER), ActiveSync, EWS, CalDAV/CardDAV and the webmail API. Issuer https://<domain>/oauth/mail, built-in client id n8mail. Users with two-factor login can lock their password for mail programs – then only OAuth and app passwords work"),
    Field("mail.exchange_host", "mail", "Own Exchange host (subdomain)", "text", "",
          "Own name for Exchange – ActiveSync and Autodiscover answer there, e.g. exchange → https://exchange.<domain>/autodiscover/autodiscover.xml (or a full name like exchange.example.org). Empty = mail.<domain>. Comes onto the certificate as soon as its DNS points here",
          pattern=r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"),
    Field("mail.timezone", "mail", "Time zone for calendars", "text", "Europe/Berlin",
          "Time zone of all-day events for ActiveSync devices (IANA name, e.g. Europe/Berlin)", pattern=r"[A-Za-z]+(/[A-Za-z0-9_+-]+){0,2}"),
    Field("mail.max_size_mb", "mail", "Largest message (MB)", "int", 25, "", min=1, max=200),
    Field("mail.postmaster", "mail", "Postmaster", "text", "",
          "Dashboard user who gets postmaster@, abuse@ and the DMARC reports – empty = the superadmin", pattern=r"[^\s:]*"),
    Field("mail.dkim_selector", "mail", "DKIM selector", "text", "n8mail", "", pattern=r"[a-z0-9][a-z0-9-]{0,30}"),
    Field("mail.dmarc_policy", "mail", "DMARC policy", "choice", "quarantine",
          "What receivers do with mail that fails – BIMI needs quarantine or reject",
          choices=[("none", "none – only reports"), ("quarantine", "quarantine – into spam"), ("reject", "reject")]),
    Field("mail.dmarc_alignment", "mail", "DMARC alignment", "choice", "r", "",
          choices=[("r", "relaxed (subdomains count)"), ("s", "strict")]),
    Field("mail.dmarc_rua", "mail", "DMARC reports to", "text", "", "Empty = dmarc@<main domain>",
          pattern=r"([^@\s,;]+@[^@\s,;]+)?"),
    Field("mail.bimi", "mail", "BIMI logo", "bool", True, "Logo next to your mails in Gmail, Apple Mail, Yahoo … (needs DMARC quarantine/reject)"),
    Field("mail.bimi_vmc", "mail", "BIMI certificate (VMC/CMC)", "text", "",
          "Optional https:// address of a VMC or CMC – Gmail and Apple show the logo only with one", pattern=r"(https://[^\s;]+)?"),
    Field("mail.mta_sts", "mail", "MTA-STS", "choice", "testing", "Tells other servers to deliver to you only encrypted",
          choices=[("off", "off"), ("testing", "testing – report only"), ("enforce", "enforce")]),
    Field("mail.spam_junk", "mail", "Spam score → Junk folder", "int", 6, "", min=1, max=100),
    Field("mail.spam_reject", "mail", "Spam score → refuse", "int", 15, "", min=2, max=200),
    Field("https.enabled", "https", "Enable HTTPS with Let's Encrypt", "bool", False,
          "Needs a public DNS name pointing to this server and inbound TCP ports 80 and 443. Save, then restart N8M-Groupware."),
    Field("https.domain", "https", "Public domain", "text", "",
          "Example: dashboard.example.org. Do not enter http:// or a path.", pattern=r"(?=.{4,253}$)([A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}"),
    Field("https.email", "https", "Certificate e-mail", "text", "",
          "Let's Encrypt expiry and important certificate notices."),
    Field("https.staging", "https", "Use test certificates (staging)", "bool", False,
          "For testing only; browsers do not trust staging certificates."),
    Field("https.http_port", "https", "HTTP challenge / redirect port", "int", 80,
          "Public TCP port used by HTTP-01 challenge and HTTP → HTTPS redirect.", min=1, max=65535),
    Field("https.port", "https", "HTTPS port", "int", 443,
          "Public HTTPS port. Standard is 443.", min=1, max=65535),
]
BY_KEY = {f.key: f for f in FIELDS}


def validate(f: Field, raw: Any) -> Any:
    k = f.kind
    if k == "bool":
        if isinstance(raw, str):
            return raw.strip().lower() in ("1", "true", "on", "yes", "ja")
        return bool(raw)
    if k == "int":
        try:
            v = int(str(raw).strip())
        except ValueError:
            raise SettingsError(f"{f.label}: please enter a whole number.")
        if f.min is not None and v < f.min or f.max is not None and v > f.max:
            raise SettingsError(f"{f.label}: allowed {int(f.min)}–{int(f.max)}.")
        return v
    if k == "ports":
        out = []
        for p in re.split(r"[,\s;]+", str(raw if not isinstance(raw, list) else ",".join(map(str, raw))).strip()):
            if not p:
                continue
            if not p.isdigit() or not 1 <= int(p) <= 65535:
                raise SettingsError(f"{f.label}: '{p}' is not a port.")
            out.append(int(p))
        return out
    if k == "choice":
        v = str(raw)
        if v not in [str(c[0]) for c in f.choices]:
            raise SettingsError(f"{f.label}: invalid choice.")
        return v
    v = "" if raw is None else str(raw)
    if k != "longtext":
        v = v.strip()
        if "\n" in v or "\r" in v:
            raise SettingsError(f"{f.label}: one line only.")
    if len(v) > 4000:
        raise SettingsError(f"{f.label}: too long.")
    if f.pattern and v and not re.fullmatch(f.pattern, v):   # leer = nicht gesetzt (z. B. Domain entfernt)
        raise SettingsError(f"{f.label}: '{v}' is not valid.")
    if f.key == "https.email":
        v = v.lower()
        if v and not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", v):
            raise SettingsError(f"{f.label}: not an e-mail address.")
    return v


class Settings:
    def __init__(self, db: DB):
        self.db = db
        self._cache: Optional[Dict[str, Any]] = None

    def all(self) -> Dict[str, Any]:
        if self._cache is None:
            stored = {r["key"]: r["value"] for r in self.db.q("SELECT key, value FROM settings")}
            self._cache = {f.key: (json.loads(stored[f.key]) if f.key in stored else f.default) for f in FIELDS}
        return dict(self._cache)

    def get(self, key: str) -> Any:
        return self.all()[key]

    def meta(self) -> Dict[str, Tuple[float, str]]:
        return {r["key"]: (r["updated_at"], r["updated_by"]) for r in self.db.q("SELECT * FROM settings")}

    def update(self, changes: Dict[str, Any], who: str = "") -> List[Field]:
        """Validate everything first, then store. Returns the fields that changed."""
        current = self.all()
        clean: Dict[str, Any] = {}
        for key, raw in changes.items():
            f = BY_KEY.get(key)
            if not f:
                raise SettingsError(f"Unknown setting: {key}")
            if f.kind == "password" and raw in (None, "••••••••"):
                continue
            clean[key] = validate(f, raw)
        changed = [BY_KEY[k] for k, v in clean.items() if current.get(k) != v]
        now = time.time()
        for f in changed:
            self.db.x("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
                      "updated_by=excluded.updated_by", (f.key, json.dumps(clean[f.key]), now, who))
        self._cache = None
        return changed

    def describe_section(self, sid: str) -> List[Dict[str, Any]]:
        """Fields of one section that is not listed under Settings (e.g. the portal page)."""
        values, meta = self.all(), self.meta()
        out = []
        for f in FIELDS:
            if f.section != sid:
                continue
            ts, by = meta.get(f.key, (None, ""))
            out.append({"key": f.key, "label": f.label, "kind": f.kind, "value": values[f.key], "help": f.help,
                        "choices": [list(c) for c in f.choices], "min": f.min, "max": f.max, "updated_at": ts, "updated_by": by})
        return out

    def describe(self) -> List[Dict[str, Any]]:
        values, meta = self.all(), self.meta()
        out = []
        for sid, title, sub in SECTIONS:
            fields = []
            for f in FIELDS:
                if f.section != sid:
                    continue
                v = values[f.key]
                if f.kind == "password":
                    v = "••••••••" if v else ""
                elif f.kind == "ports":
                    v = ", ".join(str(x) for x in v or [])
                ts, by = meta.get(f.key, (None, ""))
                fields.append({"key": f.key, "label": f.label, "kind": f.kind, "value": v, "help": f.help,
                               "choices": [list(c) for c in f.choices], "min": f.min, "max": f.max,
                               "updated_at": ts, "updated_by": by})
            out.append({"id": sid, "title": title, "subtitle": sub, "fields": fields})
        return out
