#!/usr/bin/env python3
"""N8 Mail – root helper of N8M-Groupware (Postfix, Dovecot, Rspamd).

The dashboard runs as an unprivileged user. It writes a specification (``<data>/mail/spec.json``) and calls, through one fixed
sudo rule each::

    sudo -n /usr/bin/python3 -I /opt/n8m-groupware/n8m/mailctl.py status|apply|install|certs|disable|standby|wake

This file is stdlib only and never imports the dashboard. Everything read from the specification is checked against strict
patterns before it reaches a configuration file, so a compromised dashboard cannot smuggle settings into Postfix or Dovecot.
``apply`` keeps a copy of every file it changes, checks the result with ``postfix check``, ``doveconf -n`` and
``rspamadm configtest`` and puts the old files back when a check fails. Only TLS: IMAPS 993, SMTPS 465, submission 587 with
STARTTLS required, port 25 with STARTTLS (optionally required), the upstream always encrypted. Dovecot 2.3 (Debian 12,
Ubuntu 24.04) and 2.4 (Debian 13) are both supported.

The last line of the output is one JSON object: {"ok": …, "message": …}.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ETC = Path("/etc/n8mail")
SSL = ETC / "ssl"
BACKUPS = ETC / "backups"
PF = Path("/etc/postfix")
PF_MAPS = PF / "n8mail"
DOVE = Path("/etc/dovecot")
DOVE_CONF = DOVE / "conf.d" / "99-n8mail.conf"
DOVE_USERS = DOVE / "n8mail-users"
DOVE_MASTER = DOVE / "n8mail-master"
DOVE_SIEVE = DOVE / "n8mail-spam.sieve"
DOVE_APP = DOVE / "n8mail-app"                     # 2.57: n8mail-app-1 … -10 – the n-th app password of every mailbox
DOVE_OAUTH = DOVE / "n8mail-oauth2.conf.ext"       # 2.57: Dovecot 2.3 – OAuth introspection at the dashboard
MAX_APP = 10
OAUTH_URL_RE = re.compile(r"^http://127\.0\.0\.1:\d{2,5}/introspect$")
RSPAMD_LOCAL = Path("/etc/rspamd/local.d")
DKIM_DIR = Path("/var/lib/rspamd/dkim")
VMAIL_USER = "n8vmail"
VMAIL_HOME = Path("/var/mail/n8mail")
PACKAGES = ["postfix", "dovecot-imapd", "dovecot-lmtpd", "dovecot-sieve", "rspamd", "fail2ban"]
UNITS = ["postfix", "dovecot", "rspamd", "fail2ban"]
F2B_JAIL = Path("/etc/fail2ban/jail.d/n8mail.local")
RSPAMD_FILES = ["dkim_signing.conf", "actions.conf", "greylist.conf", "milter_headers.conf"]
MILTER = "inet:127.0.0.1:11332"

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
LOCAL_RE = re.compile(r"^[a-z0-9]([a-z0-9._-]{0,62}[a-z0-9])?$")
HASH_RE = re.compile(r"^\{SHA512-CRYPT\}\$6\$(rounds=\d{4,9}\$)?[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}$")
SEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
HOST_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
SECRET_RE = re.compile(r"^[^\s:\\]{1,200}$")
PASS_RE = re.compile(r"^[^\s\\]{1,200}$")


class Fail(Exception):
    pass


# ---------------------------------------------------------------- helpers
def say(msg: str) -> None:
    print(msg, flush=True)


def run(cmd: List[str], check: bool = True, inp: Optional[str] = None, env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    try:
        p = subprocess.run(cmd, input=inp, capture_output=True, text=True, env={**os.environ, **(env or {})})
    except FileNotFoundError:
        if check:
            raise Fail(f"{cmd[0]} is missing")
        return 127, f"{cmd[0]} is missing"
    out = (p.stdout or "") + (p.stderr or "")
    if check and p.returncode != 0:
        raise Fail(f"{' '.join(cmd[:3])} failed (exit {p.returncode}): {out.strip()[-1500:]}")
    return p.returncode, out


def which(x: str) -> bool:
    return shutil.which(x) is not None


# N8M-Groupware: the unit comes from the installer (/etc) or from the DEB/RPM/Arch package (/usr/lib, /lib)
UNITS = (Path("/etc/systemd/system/n8m.service"), Path("/usr/lib/systemd/system/n8m.service"), Path("/lib/systemd/system/n8m.service"))


def _unit_value(prefix: str) -> str:
    for unit in UNITS:
        try:
            for line in unit.read_text().splitlines():
                if line.startswith(prefix):
                    return line[len(prefix):].strip()
        except OSError:
            continue
    return ""


def data_dir() -> Path:
    return Path(_unit_value("Environment=N8M_DATA=") or "/var/lib/n8m")


def svc_user() -> str:
    return _unit_value("User=") or "n8m"


def write(path: Path, text: str, mode: int = 0o644, owner: str = "root", group: str = "root") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".n8tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    shutil.chown(tmp, owner, group)
    tmp.replace(path)


def dovecot_major() -> Tuple[int, int]:
    _, out = run(["dovecot", "--version"], check=False)
    m = re.match(r"(\d+)\.(\d+)", out.strip())
    return (int(m.group(1)), int(m.group(2))) if m else (2, 3)


def installed() -> Dict[str, bool]:
    return {"postfix": which("postconf"), "dovecot": which("doveconf"), "rspamd": which("rspamadm")}


# ---------------------------------------------------------------- the specification
def load_spec(data: Path) -> Dict[str, Any]:
    p = data / "mail" / "spec.json"
    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Fail(f"No mail specification ({p}): {e}")
    return check_spec(spec, data)


def check_spec(spec: Dict[str, Any], data: Path) -> Dict[str, Any]:
    """Every value is checked here – nothing reaches a configuration file unchecked."""
    if spec.get("format") != "n8mail-1":
        raise Fail("Unknown specification format")
    doms = []
    for d in spec.get("domains") or []:
        name, host = str(d.get("name", "")), str(d.get("host", ""))
        if not DOMAIN_RE.fullmatch(name) or host != f"mail.{name}":
            raise Fail(f"Invalid mail domain {name!r}")
        doms.append({"name": name, "host": host})
    if not doms or len(doms) > 50:
        raise Fail("No (or too many) mail domains")
    names = {d["name"] for d in doms}

    def addr(a: Any) -> str:
        a = str(a or "")
        lp, _, dom = a.partition("@")
        if not LOCAL_RE.fullmatch(lp) or dom not in names:
            raise Fail(f"Invalid address {a!r}")
        return a

    boxes = []
    for b in spec.get("mailboxes") or []:
        h = str(b.get("hash", ""))
        if not HASH_RE.fullmatch(h):
            raise Fail("Invalid password hash")
        boxes.append({"address": addr(b.get("address")), "hash": h})
    if len({b["address"] for b in boxes}) != len(boxes):
        raise Fail("Duplicate mailbox")
    box_set = {b["address"] for b in boxes}
    aliases = []
    for a in spec.get("aliases") or []:
        src, dst = addr(a[0]), addr(a[1])
        if dst not in box_set or src in box_set:
            raise Fail(f"Invalid alias {src} → {dst}")
        aliases.append((src, dst))
    logins = []                                            # 2.54.1: other own addresses log in to the same mailbox
    for a in spec.get("logins") or []:
        src, dst = addr(a[0]), addr(a[1])
        if dst not in box_set or src in box_set:
            raise Fail(f"Invalid login {src} → {dst}")
        logins.append((src, dst))
    senders = []
    for a in spec.get("senders") or []:
        src, dst = addr(a[0]), addr(a[1])
        if dst not in box_set:
            raise Fail(f"Invalid sender {src}")
        senders.append((src, dst))
    relay = spec.get("relay")
    if relay:
        host = str(relay.get("host", "")).lower()
        port = int(relay.get("port", 0))
        tls = relay.get("tls")
        user, pw = str(relay.get("user", "")), str(relay.get("password", ""))
        if not HOST_RE.fullmatch(host) or not 1 <= port <= 65535 or tls not in ("starttls", "tls"):
            raise Fail("Invalid upstream")
        if (user or pw) and not (SECRET_RE.fullmatch(user) and PASS_RE.fullmatch(pw)):
            raise Fail("Upstream user or password contains spaces or forbidden characters")
        relay = {"host": host, "port": port, "tls": tls, "user": user, "password": pw}
    out = str(spec.get("outbound") or ("relay" if relay else "direct"))
    dip = str(spec.get("direct_ip") or "ipv4")
    if out not in ("direct", "relay") or dip not in ("ipv4", "prefer4", "any") or (out == "relay" and not relay):
        raise Fail("Invalid sending mode")
    if out == "direct":
        relay = None
    sel = str(spec.get("selector", ""))
    if not SEL_RE.fullmatch(sel):
        raise Fail("Invalid DKIM selector")
    quota = int(spec.get("quota_mb", 0))
    size = int(spec.get("max_size_mb", 0))
    junk, reject = int(spec["spam"]["junk"]), int(spec["spam"]["reject"])
    if not (50 <= quota <= 1048576 and 1 <= size <= 200 and 1 <= junk < reject <= 200):
        raise Fail("Invalid limits")
    cert = spec.get("cert")
    if cert:
        base = (data / "letsencrypt").resolve()
        paths = {}
        for k in ("fullchain", "privkey"):
            p = Path(str(cert.get(k, ""))).resolve()
            if base not in p.parents or not p.is_file():
                raise Fail(f"Certificate file outside {base} or missing: {cert.get(k)}")
            paths[k] = p
        cert = paths
    wm = spec.get("webmail") or {}
    if wm.get("master") != "n8webmail" or not HASH_RE.fullmatch(str(wm.get("hash", ""))):
        raise Fail("Invalid webmail access")
    pm = str(spec.get("postmaster") or "")
    if pm:
        addr(pm)
    owner = {b: b for b in box_set}
    owner.update({src: dst for src, dst in aliases + logins})
    filters = check_filters(spec.get("filters") or [], addr, owner, names)
    apps = []                                              # 2.57: app passwords per mailbox
    for a in spec.get("app_passwords") or []:
        ad = addr(a.get("address"))
        hs = [str(h) for h in a.get("hashes") or []]
        if ad not in box_set or not hs or len(hs) > MAX_APP or not all(HASH_RE.fullmatch(h) for h in hs):
            raise Fail(f"Invalid app passwords of {ad}")
        apps.append({"address": ad, "hashes": hs})
    oauth = spec.get("oauth") or None
    if oauth:
        if not OAUTH_URL_RE.fullmatch(str(oauth.get("introspect", ""))):
            raise Fail("Invalid OAuth address")
        oauth = {"introspect": str(oauth["introspect"])}
    return {"domains": doms, "hostname": doms[0]["host"], "mailboxes": boxes, "aliases": aliases, "senders": senders, "logins": logins,
            "filters": filters, "app_passwords": apps, "oauth": oauth,
            "relay": relay, "outbound": out, "direct_ip": dip, "inbound_tls": bool(spec.get("inbound_tls")), "quota_mb": quota, "max_size_mb": size,
            "selector": sel, "spam": {"junk": junk, "reject": reject}, "cert": cert, "webmail_hash": wm["hash"],
            "postmaster": pm or (boxes[0]["address"] if boxes else f"postmaster@{doms[0]['name']}")}


# ---------------------------------------------------------------- rendering (pure – tested without root)
def postfix_main(sp: Dict[str, Any]) -> List[str]:
    r = sp["relay"]
    v = [
        f"myhostname={sp['hostname']}", f"myorigin={sp['domains'][0]['name']}", "mydestination=localhost",
        "mynetworks=127.0.0.0/8 [::1]/128", "inet_interfaces=all", "inet_protocols=all",
        f"virtual_mailbox_domains=hash:{PF_MAPS}/domains", f"virtual_mailbox_maps=hash:{PF_MAPS}/mailboxes",
        f"virtual_alias_maps=hash:{PF_MAPS}/aliases", "virtual_transport=lmtp:unix:private/dovecot-lmtp",
        f"smtpd_tls_cert_file={SSL}/fullchain.pem", f"smtpd_tls_key_file={SSL}/privkey.pem",
        f"smtpd_tls_security_level={'encrypt' if sp['inbound_tls'] else 'may'}", "smtpd_tls_auth_only=yes",
        "smtpd_tls_protocols=>=TLSv1.2", "smtpd_tls_mandatory_protocols=>=TLSv1.2", "smtpd_tls_loglevel=1",
        "smtpd_tls_received_header=yes", "tls_preempt_cipherlist=yes",
        "smtpd_sasl_type=dovecot", "smtpd_sasl_path=private/auth", "smtpd_sasl_auth_enable=no",
        "smtpd_helo_required=yes", "disable_vrfy_command=yes", "strict_rfc821_envelopes=yes",
        "smtpd_banner=$myhostname ESMTP",                 # no software/distribution in the greeting
        # against flooding and password guessing (per client, anvil)
        "smtpd_client_connection_rate_limit=60", "smtpd_client_connection_count_limit=20", "smtpd_client_message_rate_limit=120",
        "smtpd_client_recipient_rate_limit=300", "smtpd_client_auth_rate_limit=20", "smtpd_error_sleep_time=5s",
        "smtpd_soft_error_limit=5", "smtpd_hard_error_limit=12", "smtpd_recipient_limit=100", "anvil_rate_time_unit=60s",
        "smtpd_relay_restrictions=permit_mynetworks,permit_sasl_authenticated,reject_unauth_destination",
        "smtpd_recipient_restrictions=permit_mynetworks,permit_sasl_authenticated,reject_unauth_destination,reject_unlisted_recipient",
        f"smtpd_sender_login_maps=hash:{PF_MAPS}/senders",
        f"message_size_limit={sp['max_size_mb'] * 1024 * 1024}", "mailbox_size_limit=0",
        f"smtpd_milters={MILTER}", f"non_smtpd_milters={MILTER}", "milter_default_action=accept", "milter_protocol=6",
        "smtp_tls_CAfile=/etc/ssl/certs/ca-certificates.crt", "smtp_tls_loglevel=1", "smtp_tls_protocols=>=TLSv1.2",
        "smtp_tls_mandatory_protocols=>=TLSv1.2",
    ]
    if r:
        hp = f"[{r['host']}]:{r['port']}"
        v += [f"relayhost={hp}", "smtp_tls_security_level=secure", "smtp_tls_verify_cert_match=hostname",
              f"smtp_tls_wrappermode={'yes' if r['tls'] == 'tls' else 'no'}",
              f"smtp_sasl_auth_enable={'yes' if r['user'] else 'no'}", f"smtp_sasl_password_maps=hash:{PF_MAPS}/relay_passwd",
              "smtp_sasl_security_options=noanonymous", "smtp_sasl_tls_security_options=noanonymous"]
    else:
        # 2.35: direct to the receiver's MX (Gmail, Outlook …): STARTTLS whenever offered, HELO = mail.<domain> (= PTR),
        # IPv4 only/first – receivers want a matching PTR for every sending address
        dip = sp.get("direct_ip", "ipv4")
        v += ["relayhost=", "smtp_tls_security_level=may", "smtp_tls_wrappermode=no", "smtp_sasl_auth_enable=no",
              "smtp_helo_name=$myhostname", "smtp_tls_note_starttls_offer=yes",
              f"smtp_address_preference={'ipv4' if dip in ('ipv4', 'prefer4') else 'any'}"]
    return v


def smtp_client_protocols(sp: Dict[str, Any]) -> str:
    """inet_protocols of the smtp client (master.cf): only IPv4 when chosen, otherwise like the server."""
    return "ipv4" if sp.get("relay") is None and sp.get("direct_ip", "ipv4") == "ipv4" else ""


SUBMISSION_OPTS = [
    "smtpd_tls_security_level=encrypt", "smtpd_sasl_auth_enable=yes", "smtpd_tls_auth_only=yes",
    "smtpd_client_restrictions=permit_sasl_authenticated,reject",
    "smtpd_sender_restrictions=reject_sender_login_mismatch",
    "smtpd_relay_restrictions=permit_sasl_authenticated,reject",
    "smtpd_recipient_restrictions=permit_sasl_authenticated,reject",
    "milter_macro_daemon_name=ORIGINATING",
]


def _merged(pairs) -> Dict[str, List[str]]:
    """2.49: one line per sender address – several logins (Send as) comma separated, Postfix keeps only the first duplicate."""
    out: Dict[str, List[str]] = {}
    for a, b in pairs:
        if b not in out.setdefault(a, []):
            out[a].append(b)
    return out


def postfix_maps(sp: Dict[str, Any]) -> Dict[str, Tuple[str, int]]:
    hosts = ""
    r = sp["relay"]
    if r and r["user"]:
        hosts = f"[{r['host']}]:{r['port']} {r['user']}:{r['password']}\n"
    return {
        "domains": ("".join(f"{d['name']} OK\n" for d in sp["domains"]), 0o644),
        "mailboxes": ("".join(f"{b['address']} {b['address'].split('@')[1]}/{b['address'].split('@')[0]}/\n" for b in sp["mailboxes"]), 0o644),
        "aliases": ("".join(f"{a} {b}\n" for a, b in sp["aliases"]), 0o644),
        "senders": ("".join(f"{a} {','.join(b)}\n" for a, b in _merged(sp["senders"]).items()), 0o644),
        "relay_passwd": (hosts, 0o600),
    }


def dovecot_users(sp: Dict[str, Any]) -> str:
    """Mailboxes, then every other own address of a mailbox (2.54.1): same password, `user=` makes Dovecot open the mailbox."""
    hashes = {b["address"]: b["hash"] for b in sp["mailboxes"]}
    out = "".join(f"{b['address']}:{b['hash']}::::::\n" for b in sp["mailboxes"])
    return out + "".join(f"{src}:{hashes[dst]}::::::user={dst}\n" for src, dst in sp.get("logins") or [] if dst in hashes)


def app_files(sp: Dict[str, Any]) -> List[str]:
    """2.57: n8mail-app-<n> holds the n-th app password of every mailbox (plus its other login addresses) – Dovecot tries
    one passdb after the other, so every app password of a mailbox works for IMAP and SMTP."""
    apps = {a["address"]: a["hashes"] for a in sp.get("app_passwords") or []}
    n = max((len(h) for h in apps.values()), default=0)
    out = []
    for i in range(n):
        txt = "".join(f"{a}:{h[i]}::::::\n" for a, h in apps.items() if i < len(h))
        txt += "".join(f"{src}:{apps[dst][i]}::::::user={dst}\n" for src, dst in sp.get("logins") or [] if i < len(apps.get(dst, [])))
        out.append(txt)
    return out


def oauth_ext(sp: Dict[str, Any]) -> str:
    """Dovecot 2.3: settings file of the oauth2 passdb (2.4 has an oauth2 { } block in the configuration)."""
    o = sp.get("oauth") or {}
    return (f"introspection_mode = post\nintrospection_url = {o.get('introspect', '')}\nusername_attribute = username\n"
            "username_format = %Lu\nactive_attribute = active\nactive_value = true\nforce_introspection = yes\ntimeout_msecs = 5000\n")


# ---------------------------------------------------------------- 2.55: 🏖️ automatic replies and 📋 rules (Sieve)
F_FIELDS = ("from", "to", "cc", "tocc", "subject", "header", "body", "size")
F_OPS = ("contains", "not_contains", "is", "starts", "ends", "over")
F_ACTS = ("move", "copy", "read", "flag", "forward", "redirect", "delete", "discard")
F_HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,60}$")
F_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
F_FOLDER_BAD = re.compile(r"[\x00-\x1f\x7f\"\\*%]")
F_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
F_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _ftext(v: Any, n: int, nl: bool = False) -> str:
    t = str(v if v is not None else "")
    if len(t) > n or F_CTRL.search(t) or (not nl and re.search(r"[\r\n]", t)):
        raise Fail("Invalid text in a rule or automatic reply")
    return t


def check_filters(items: Any, addr, owner: Dict[str, str], names: set) -> List[Dict[str, Any]]:
    """Automatic replies and rules per mailbox – every value checked again (the dashboard did it, too)."""
    if not isinstance(items, list) or len(items) > 5000:
        raise Fail("Invalid filters")
    out, seen = [], set()
    for f in items:
        box = addr(f.get("address"))
        if box not in owner or owner[box] != box or box in seen:
            raise Fail(f"Filter for an unknown mailbox {box!r}")
        seen.add(box)
        adrs = []
        for a in (f.get("addresses") or [])[:200]:
            a = addr(a)
            if owner.get(a) != box:
                raise Fail(f"{a} is not an address of {box}")
            adrs.append(a)
        if box not in adrs:
            adrs.insert(0, box)
        rules = []
        for r in (f.get("rules") or [])[:50]:
            match = r.get("match")
            if match not in ("all", "any"):
                raise Fail("Invalid rule")
            conds = []
            for c in (r.get("conditions") or [])[:10]:
                fld, op = c.get("field"), c.get("op")
                if fld not in F_FIELDS or op not in F_OPS or (fld == "size") != (op == "over"):
                    raise Fail("Invalid rule condition")
                val = _ftext(c.get("value"), 300)
                if fld == "size" and not (val.isdigit() and 1 <= int(val) <= 10 ** 7):
                    raise Fail("Invalid size")
                if not val:
                    raise Fail("Invalid rule condition")
                hdr = str(c.get("header") or "")
                if fld == "header" and not F_HEADER_RE.fullmatch(hdr):
                    raise Fail("Invalid header name")
                conds.append({"field": fld, "op": op, "value": val, "header": hdr if fld == "header" else ""})
            acts = []
            for a in (r.get("actions") or [])[:6]:
                t, arg = a.get("type"), str(a.get("arg") or "")
                if t not in F_ACTS:
                    raise Fail("Invalid rule action")
                if t in ("move", "copy") and (not arg or len(arg) > 200 or F_FOLDER_BAD.search(arg)):
                    raise Fail("Invalid folder in a rule")
                if t in ("forward", "redirect") and not F_EMAIL_RE.fullmatch(arg):
                    raise Fail("Invalid forward address in a rule")
                acts.append({"type": t, "arg": arg if t in ("move", "copy", "forward", "redirect") else ""})
            if not acts:
                raise Fail("Rule without action")
            rules.append({"name": _ftext(r.get("name"), 80), "match": match, "conditions": conds, "actions": acts, "stop": bool(r.get("stop"))})
        oof = None
        o = f.get("oof")
        if o:
            st, mode = o.get("state"), o.get("external_mode")
            if st not in (1, 2) or mode not in (0, 1, 2):
                raise Fail("Invalid automatic reply")
            start, end = str(o.get("start") or ""), str(o.get("end") or "")
            if st == 2 and not (F_ISO_RE.fullmatch(start) and F_ISO_RE.fullmatch(end) and start < end):
                raise Fail("Invalid time span of the automatic reply")
            doms = [d for d in (o.get("domains") or []) if d in names]
            contacts = [c.lower() for c in (o.get("contacts") or [])[:2000] if F_EMAIL_RE.fullmatch(str(c))]
            oof = {"state": st, "start": start if st == 2 else "", "end": end if st == 2 else "",
                   "subject": _ftext(o.get("subject"), 200) or "Automatische Antwort", "internal": _ftext(o.get("internal"), 4000, True),
                   "external": _ftext(o.get("external"), 4000, True), "external_mode": mode, "domains": doms, "contacts": contacts}
        if rules or oof:
            out.append({"address": box, "addresses": adrs, "rules": rules, "oof": oof})
    return out


def _sq(v: str) -> str:
    """A Sieve quoted string."""
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\r\n", "\n").replace("\n", "\r\n") + '"'


def _sl(vs: List[str]) -> str:
    return "[" + ", ".join(_sq(v) for v in vs) + "]"


def _glob(v: str) -> str:
    """Literal text inside a :matches pattern."""
    return v.replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")


def _sieve_cond(c: Dict[str, Any], req: set) -> str:
    f, op, v = c["field"], c["op"], c["value"]
    if f == "size":
        return f"size :over {int(v)}K"
    if op in ("starts", "ends"):
        m, pat = ":matches", (_glob(v) + "*" if op == "starts" else "*" + _glob(v))
    else:
        m, pat = (":is" if op == "is" else ":contains"), v
    if f in ("from", "to", "cc", "tocc"):
        hdrs = ["to", "cc"] if f == "tocc" else [f]
        t = f"address :all {m} {_sl(hdrs)} {_sq(pat)}"
    elif f == "body":
        req.add("body")
        t = f"body :text {m} {_sq(pat)}"
    else:
        t = f"header {m} {_sq(c['header'] if f == 'header' else 'subject')} {_sq(pat)}"
    return f"not {t}" if op == "not_contains" else t


def _sieve_rule(r: Dict[str, Any], req: set, ind: str) -> List[str]:
    conds = [_sieve_cond(c, req) for c in r["conditions"]]
    test = "true" if not conds else conds[0] if len(conds) == 1 else ("allof" if r["match"] == "all" else "anyof") + " (" + ", ".join(conds) + ")"
    lines = [f"{ind}# 📋 {r['name'].replace(chr(10), ' ')}", f"{ind}if {test} {{"]
    order = sorted(r["actions"], key=lambda a: 0 if a["type"] in ("read", "flag") else 1)    # flags first: they go with fileinto
    for a in order:
        t, arg = a["type"], a["arg"]
        if t == "read":
            req.add("imap4flags")
            lines.append(f'{ind}  addflag "\\\\Seen";')
        elif t == "flag":
            req.add("imap4flags")
            lines.append(f'{ind}  addflag "\\\\Flagged";')
        elif t == "move":
            req.update({"fileinto", "mailbox"})
            lines.append(f"{ind}  fileinto :create {_sq(arg)};")
        elif t == "copy":
            req.update({"fileinto", "mailbox", "copy"})
            lines.append(f"{ind}  fileinto :copy :create {_sq(arg)};")
        elif t == "forward":
            req.add("copy")
            lines.append(f"{ind}  redirect :copy {_sq(arg)};")
        elif t == "redirect":
            lines.append(f"{ind}  redirect {_sq(arg)};")
        elif t == "delete":
            req.add("fileinto")
            lines.append(f'{ind}  fileinto "Trash";')
        elif t == "discard":
            lines.append(f"{ind}  discard;")
    if r["stop"]:
        lines.append(f"{ind}  stop;")
    lines.append(f"{ind}}}")
    return lines


def _sieve_oof(f: Dict[str, Any], req: set, ind: str) -> List[str]:
    o = f["oof"]
    req.add("vacation")
    vac = lambda text, h: (f"vacation :days 1 :handle {_sq(h)} :from {_sq(f['address'])} :addresses {_sl(f['addresses'])} "  # noqa: E731
                           f":subject {_sq(o['subject'])} {_sq(text)};")
    branches: List[Tuple[str, str]] = []
    if o["internal"].strip() and o["domains"]:
        branches.append((f"address :domain :is \"from\" {_sl(o['domains'])}", vac(o["internal"], "n8-oof-int")))
    if o["external"].strip() and (o["external_mode"] == 2 or (o["external_mode"] == 1 and o["contacts"])):
        inner = "true" if o["external_mode"] == 2 else f"address :all :is \"from\" {_sl(o['contacts'])}"
        if branches:
            branches.append((inner, vac(o["external"], "n8-oof-ext")))
        else:          # no internal text: own domains get nothing
            dom = f"not address :domain :is \"from\" {_sl(o['domains'])}" if o["domains"] else "true"
            branches.append((dom if inner == "true" else f"allof ({dom}, {inner})", vac(o["external"], "n8-oof-ext")))
    if not branches:
        return []
    lines = [f"{ind}# 🏖️ automatic reply"]
    pre = ind
    if o["state"] == 2:
        req.update({"date", "relational"})
        lines.append(f"{ind}if allof (currentdate :zone \"+0000\" :value \"ge\" \"iso8601\" {_sq(o['start'])}, "
                     f"currentdate :zone \"+0000\" :value \"lt\" \"iso8601\" {_sq(o['end'])}) {{")
        pre = ind + "  "
    for i, (test, act) in enumerate(branches):
        lines.append(f"{pre}{'if' if i == 0 else 'elsif'} {test} {{")
        lines.append(f"{pre}  {act}")
        lines.append(f"{pre}}}")
    if o["state"] == 2:
        lines.append(f"{ind}}}")
    return lines


def sieve_script(sp: Optional[Dict[str, Any]] = None) -> str:
    """One global script (after the user scripts): spam → Junk, then per mailbox its automatic reply and its rules."""
    req = {"fileinto"}
    body: List[str] = []
    for f in (sp or {}).get("filters") or []:
        req.add("envelope")
        inner = (_sieve_oof(f, req, "  ") if f.get("oof") else [])
        for r in f["rules"]:
            inner += _sieve_rule(r, req, "  ")
        if inner:
            body += [f"# ✉️ {f['address']}", f"if envelope :all :is \"to\" {_sl(f['addresses'])} {{", *inner, "}"]
    head = (f"# N8 Mail – spam goes to Junk, automatic replies and rules (written by mailctl, do not edit)\n"
            f"require {_sl(sorted(req))};\n"
            'if anyof (header :contains "X-Spam" "Yes", header :contains "X-Spam-Status" "Yes") {\n  fileinto "Junk";\n  stop;\n}\n')
    return head + "".join(line + "\n" for line in body)


def ipv6() -> bool:
    return Path("/proc/net/if_inet6").exists()


def dovecot_conf(sp: Dict[str, Any], ver: Tuple[int, int], v6: Optional[bool] = None) -> str:
    main = sp["domains"][0]["name"]
    head = "# N8 Mail – written by mailctl.py from N8M-Groupware. Do not edit: the next „Apply“ overwrites it.\n"
    head += f"listen = {'*, ::' if (ipv6() if v6 is None else v6) else '*'}\n"
    lst = """service lmtp {
  unix_listener /var/spool/postfix/private/dovecot-lmtp {
    mode = 0600
    user = postfix
    group = postfix
  }
}
service auth {
  unix_listener /var/spool/postfix/private/auth {
    mode = 0660
    user = postfix
    group = postfix
  }
}
service imap-login {
  inet_listener imap {
    port = 0
  }
  inet_listener imaps {
    port = 993
    ssl = yes
  }
}
"""
    napp = len(app_files(sp))
    oauth = sp.get("oauth")
    mechs = "plain login" + (" xoauth2 oauthbearer" if oauth else "")
    if ver >= (2, 4):
        apps24 = "".join(f"""passdb n8app{i + 1} {{
  driver = passwd-file
  passwd_file_path = {DOVE_APP}-{i + 1}
  default_password_scheme = SHA512-CRYPT
}}
""" for i in range(napp))
        oauth24 = f"""oauth2 {{
  introspection_mode = post
  introspection_url = {oauth['introspect']}
  username_attribute = username
  active_attribute = active
  active_value = true
  force_introspection = yes
}}
""" if oauth else ""
        return head + f"""ssl = required
ssl_server_cert_file = {SSL}/fullchain.pem
ssl_server_key_file = {SSL}/privkey.pem
ssl_min_protocol = TLSv1.2
auth_allow_cleartext = no
auth_mechanisms = {mechs}
auth_failure_delay = 2s
auth_username_format = %{{user | lower}}
auth_default_domain = {main}
auth_master_user_separator = *
mail_driver = maildir
mail_home = {VMAIL_HOME}/%{{user | domain}}/%{{user | username}}
mail_path = ~/Maildir
mail_inbox_path =
mail_uid = {VMAIL_USER}
mail_gid = {VMAIL_USER}
passdb n8master {{
  driver = passwd-file
  master = yes
  passwd_file_path = {DOVE_MASTER}
  default_password_scheme = SHA512-CRYPT
}}
passdb n8users {{
  driver = passwd-file
  passwd_file_path = {DOVE_USERS}
  default_password_scheme = SHA512-CRYPT
}}
{apps24}{oauth24}userdb n8users {{
  driver = passwd-file
  passwd_file_path = {DOVE_USERS}
}}
{lst}mail_plugins {{
  quota = yes
}}
quota "User quota" {{
  storage_size = {sp['quota_mb']}M
}}
protocol imap {{
  mail_plugins {{
    imap_quota = yes
  }}
}}
protocol lmtp {{
  auth_username_format = %{{user | lower}}
  postmaster_address = {sp['postmaster']}
  mail_plugins {{
    sieve = yes
  }}
}}
sieve_max_redirects = 4
sieve_script n8spam {{
  type = after
  driver = file
  path = {DOVE_SIEVE}
}}
namespace inbox {{
  # 📂 2.68: like Exchange – own folders on the top level next to INBOX, sub-folders below any folder
  inbox = yes
  prefix =
  mailbox Drafts {{
    auto = subscribe
  }}
  mailbox Junk {{
    auto = subscribe
  }}
  mailbox Trash {{
    auto = subscribe
  }}
  mailbox Sent {{
    auto = subscribe
  }}
}}
"""
    apps23 = "".join(f"""passdb {{
  driver = passwd-file
  args = scheme=SHA512-CRYPT username_format=%u {DOVE_APP}-{i + 1}
}}
""" for i in range(napp))
    oauth23 = f"""passdb {{
  driver = oauth2
  mechanisms = xoauth2 oauthbearer
  args = {DOVE_OAUTH}
}}
""" if oauth else ""
    return head + f"""protocols = imap lmtp
ssl = required
ssl_cert = <{SSL}/fullchain.pem
ssl_key = <{SSL}/privkey.pem
ssl_min_protocol = TLSv1.2
ssl_prefer_server_ciphers = yes
disable_plaintext_auth = yes
auth_mechanisms = {mechs}
auth_failure_delay = 2 secs
auth_username_format = %Lu
auth_default_realm = {main}
auth_master_user_separator = *
mail_location = maildir:~/Maildir
mail_uid = {VMAIL_USER}
mail_gid = {VMAIL_USER}
mail_plugins = $mail_plugins quota
passdb {{
  driver = passwd-file
  master = yes
  pass = yes
  args = scheme=SHA512-CRYPT {DOVE_MASTER}
}}
passdb {{
  driver = passwd-file
  args = scheme=SHA512-CRYPT username_format=%u {DOVE_USERS}
}}
{apps23}{oauth23}userdb {{
  driver = passwd-file
  args = username_format=%u {DOVE_USERS}
  default_fields = uid={VMAIL_USER} gid={VMAIL_USER} home={VMAIL_HOME}/%d/%n
}}
{lst}protocol imap {{
  mail_plugins = $mail_plugins imap_quota
}}
protocol lmtp {{
  mail_plugins = $mail_plugins sieve
  postmaster_address = {sp['postmaster']}
}}
plugin {{
  quota = maildir:User quota
  quota_rule = *:storage={sp['quota_mb']}M
  quota_grace = 10%%
  sieve_after = {DOVE_SIEVE}
  sieve_max_redirects = 4
}}
namespace inbox {{
  # 📂 2.68: like Exchange – own folders on the top level next to INBOX, sub-folders below any folder
  inbox = yes
  prefix =
  mailbox Drafts {{
    special_use = \\Drafts
    auto = subscribe
  }}
  mailbox Junk {{
    special_use = \\Junk
    auto = subscribe
  }}
  mailbox Trash {{
    special_use = \\Trash
    auto = subscribe
  }}
  mailbox Sent {{
    special_use = \\Sent
    auto = subscribe
  }}
}}
"""


def fail2ban_jail() -> str:
    """fail2ban: block IPs that guess passwords at IMAP or SMTP (10 tries in 10 minutes → 1 hour, repeaters longer)."""
    return """# N8 Mail – written by mailctl.py, do not edit
[DEFAULT]
backend = systemd
bantime = 1h
bantime.increment = true
bantime.maxtime = 1w
findtime = 10m
maxretry = 10
ignoreip = 127.0.0.1/8 ::1

[dovecot]
enabled = true

[postfix-sasl]
enabled = true
mode = aggressive

[postfix]
enabled = true
mode = aggressive
"""


def rspamd_files(sp: Dict[str, Any]) -> Dict[str, str]:
    h = "# N8 Mail – written by mailctl.py, do not edit\n"
    return {
        "dkim_signing.conf": h + f"""enabled = true;
allow_username_mismatch = true;
allow_hdrfrom_mismatch = false;
sign_authenticated = true;
sign_local = true;
use_domain = "header";
use_esld = false;
selector = "{sp['selector']}";
path = "{DKIM_DIR}/$domain.$selector.key";
""",
        "actions.conf": h + f"reject = {sp['spam']['reject']};\nadd_header = {sp['spam']['junk']};\ngreylist = null;\n",
        "greylist.conf": h + "enabled = false;\n",
        "milter_headers.conf": h + 'use = ["x-spam-status", "authentication-results"];\nauthenticated_headers = ["authentication-results"];\n',
    }


# ---------------------------------------------------------------- actions
def backup(stamp: str, files: List[Path]) -> Path:
    d = BACKUPS / stamp
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    for f in files:
        if f.exists():
            dst = d / str(f).lstrip("/").replace("/", "__")
            shutil.copy2(f, dst)
    (d / "files.json").write_text(json.dumps([str(f) for f in files]))
    keep = sorted(BACKUPS.iterdir())
    for old in keep[:-10]:
        shutil.rmtree(old, ignore_errors=True)
    return d


def restore(d: Path) -> None:
    files = json.loads((d / "files.json").read_text())
    for f in map(Path, files):
        src = d / str(f).lstrip("/").replace("/", "__")
        if src.exists():
            shutil.copy2(src, f)
        elif f.exists() and str(f).startswith((str(PF_MAPS), str(DOVE_CONF), str(RSPAMD_LOCAL), str(DOVE_USERS), str(DOVE_MASTER), str(F2B_JAIL), str(DOVE_APP), str(DOVE_OAUTH))):
            f.unlink()


def ensure_vmail() -> None:
    import pwd
    try:
        pwd.getpwnam(VMAIL_USER)
    except KeyError:
        run(["useradd", "--system", "--home-dir", str(VMAIL_HOME), "--no-create-home", "--shell", "/usr/sbin/nologin",
             "--user-group", VMAIL_USER])
    VMAIL_HOME.mkdir(parents=True, exist_ok=True)
    shutil.chown(VMAIL_HOME, VMAIL_USER, VMAIL_USER)
    os.chmod(VMAIL_HOME, 0o750)


def dkim_keys(sp: Dict[str, Any]) -> Dict[str, str]:
    """One 2048-bit RSA key per domain (made once, kept). Returns {domain: public key base64}."""
    DKIM_DIR.mkdir(parents=True, exist_ok=True)
    try:
        shutil.chown(DKIM_DIR, "_rspamd", "_rspamd")
    except (LookupError, OSError):
        pass
    os.chmod(DKIM_DIR, 0o750)
    out = {}
    for d in sp["domains"]:
        key = DKIM_DIR / f"{d['name']}.{sp['selector']}.key"
        if not key.exists():
            run(["openssl", "genrsa", "-out", str(key), "2048"])
            say(f"DKIM key made for {d['name']} (selector {sp['selector']})")
        try:
            shutil.chown(key, "_rspamd", "_rspamd")
        except (LookupError, OSError):
            pass
        os.chmod(key, 0o640)
        _, pem = run(["openssl", "rsa", "-in", str(key), "-pubout", "-outform", "PEM"])
        b64 = "".join(l for l in pem.splitlines() if l and not l.startswith("-----") and "writing" not in l.lower())
        base64.b64decode(b64)
        out[d["name"]] = b64
    return out


def copy_certs(sp: Dict[str, Any]) -> bool:
    if not sp.get("cert"):
        return False
    SSL.mkdir(parents=True, exist_ok=True)
    os.chmod(SSL, 0o750)
    for k in ("fullchain", "privkey"):
        dst = SSL / f"{k}.pem"
        data = Path(sp["cert"][k]).read_bytes()
        if not dst.exists() or dst.read_bytes() != data:
            tmp = dst.with_suffix(".n8tmp")
            tmp.write_bytes(data)
            os.chmod(tmp, 0o600 if k == "privkey" else 0o644)
            tmp.replace(dst)
    return True


def cert_info() -> Dict[str, Any]:
    f = SSL / "fullchain.pem"
    if not f.exists():
        return {}
    rc, out = run(["openssl", "x509", "-in", str(f), "-noout", "-enddate", "-ext", "subjectAltName"], check=False)
    end = re.search(r"notAfter=(.+)", out)
    names = re.findall(r"DNS:([^,\s]+)", out)
    info: Dict[str, Any] = {"names": names}
    if end:
        try:
            ts = time.mktime(time.strptime(end.group(1).strip(), "%b %d %H:%M:%S %Y %Z"))
            info.update(expires=end.group(1).strip(), days=int((ts - time.time()) // 86400))
        except ValueError:
            info["expires"] = end.group(1).strip()
    return info


def dovecot_auth_system(off: bool) -> None:
    """Without this, system users (PAM) could log in to IMAP – N8 Mail only knows its own mailboxes."""
    f = DOVE / "conf.d" / "10-auth.conf"
    try:
        t = f.read_text()
    except OSError:
        return
    if off:
        t2 = re.sub(r"(?m)^(\s*)!include auth-system\.conf\.ext", r"\1#!include auth-system.conf.ext  # off: N8 Mail", t)
    else:
        t2 = t.replace("#!include auth-system.conf.ext  # off: N8 Mail", "!include auth-system.conf.ext")
    if t2 != t:
        f.write_text(t2)


def master_cf(sp: Dict[str, Any]) -> None:
    """587 (STARTTLS required) and 465 (TLS from the start) for mail programs."""
    _, cur = run(["postconf", "-M"], check=False)
    for line in cur.splitlines():
        name = line.split()[0] if line.split() else ""
        if name in ("submission/inet", "submissions/inet", "smtps/inet"):
            run(["postconf", "-MX", name], check=False)
    for port, wrap in (("587", False), ("465", True)):
        run(["postconf", "-M", f"{port}/inet={port} inet n - y - - smtpd"])
        opts = [f"syslog_name=postfix/{'submissions' if wrap else 'submission'}"] + SUBMISSION_OPTS
        if wrap:
            opts.append("smtpd_tls_wrappermode=yes")
        for o in opts:
            run(["postconf", "-P", f"{port}/inet/{o}"])
    # 2.35: outgoing smtp client – IPv4 only for direct sending (when chosen)
    proto = smtp_client_protocols(sp)
    if proto:
        run(["postconf", "-P", f"smtp/unix/inet_protocols={proto}"], check=False)
    else:
        run(["postconf", "-PX", "smtp/unix/inet_protocols"], check=False)


def checks(ver: Tuple[int, int]) -> List[str]:
    problems = []
    rc, out = run(["postfix", "check"], check=False)
    if rc != 0 or re.search(r"fatal|error", out, re.I):
        problems.append("postfix check: " + out.strip()[-1200:])
    rc, out = run(["doveconf", "-n"], check=False)
    if rc != 0:
        problems.append("doveconf: " + out.strip()[-1200:])
    if which("fail2ban-client") and F2B_JAIL.exists():
        rc, out = run(["fail2ban-client", "-t"], check=False)
        if rc != 0:
            problems.append("fail2ban: " + out.strip()[-800:])
    if which("rspamadm"):
        rc, out = run(["rspamadm", "configtest"], check=False)
        if rc != 0:
            problems.append("rspamadm configtest: " + out.strip()[-1200:])
    return problems


def reload_units(start: bool = True) -> List[str]:
    notes = []
    for u in UNITS:
        rc, _ = run(["systemctl", "is-active", "--quiet", u], check=False)
        if rc == 0:
            rc2, out = run(["systemctl", "reload-or-restart", u], check=False)
        elif start:
            rc2, out = run(["systemctl", "enable", "--now", u], check=False)
        else:
            continue
        if rc2 != 0:
            notes.append(f"{u}: {out.strip()[-300:]}")
    return notes


def status(data: Path) -> Dict[str, Any]:
    inst = installed()
    st: Dict[str, Any] = {"time": time.time(), "installed": all(inst.values()), "packages": inst, "services": {}, "versions": {}}
    for u in UNITS:
        rc, out = run(["systemctl", "is-active", u], check=False)
        word = (out.strip().split() or [""])[0]
        st["services"][u] = word if word in ("active", "inactive", "failed", "activating", "deactivating", "reloading") else "unknown"
    if inst["postfix"]:
        st["versions"]["postfix"] = run(["postconf", "-h", "mail_version"], check=False)[1].strip()
        rc, out = run(["postqueue", "-j"], check=False)
        st["queue"] = len([l for l in out.splitlines() if l.startswith("{")]) if rc == 0 else None
    if inst["dovecot"]:
        st["versions"]["dovecot"] = run(["dovecot", "--version"], check=False)[1].strip().split(" ")[0]
    if inst["rspamd"]:
        st["versions"]["rspamd"] = (re.findall(r"[\d.]+", run(["rspamd", "--version"], check=False)[1]) or [""])[0]
    st["cert"] = cert_info()
    st["configured"] = DOVE_CONF.exists()
    st["standby"] = standby_file(data).exists()
    try:
        old = json.loads((data / "mail" / "state.json").read_text())
        st["dkim"] = old.get("dkim", {})
        st["last_apply"] = old.get("last_apply")
    except (OSError, ValueError):
        st["dkim"] = {}
    if st["configured"] and DKIM_DIR.exists():
        for key in DKIM_DIR.glob("*.key"):
            dom = key.name.rsplit(".", 2)[0]
            if dom not in st["dkim"]:
                rc, pem = run(["openssl", "rsa", "-in", str(key), "-pubout"], check=False)
                if rc == 0:
                    st["dkim"][dom] = "".join(l for l in pem.splitlines() if l and not l.startswith("-----") and "writing" not in l.lower())
    try:
        out = run(["du", "-sk", str(VMAIL_HOME)], check=False)[1].split()
        st["storage_kb"] = int(out[0]) if out and out[0].isdigit() else None
    except (OSError, ValueError):
        st["storage_kb"] = None
    return st


def save_state(data: Path, st: Dict[str, Any]) -> None:
    d = data / "mail"
    d.mkdir(parents=True, exist_ok=True)
    user = svc_user()
    try:
        shutil.chown(d, user, user)
    except (LookupError, OSError):
        pass
    write(d / "state.json", json.dumps(st, indent=1), 0o600, user, user)


def apply(data: Path, certs_only: bool = False) -> Dict[str, Any]:
    inst = installed()
    if not all(inst.values()):
        raise Fail("The mail server is not installed yet – „Install mail server“ first.")
    sp = load_spec(data)
    ver = dovecot_major()
    if certs_only:
        if not copy_certs(sp):
            raise Fail("No certificate yet")
        notes = reload_units(start=False)
        return {"ok": not notes, "message": "Certificate taken over" + (": " + "; ".join(notes) if notes else ".")}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    sieve_note = ""
    files = [PF / "main.cf", PF / "master.cf", DOVE_CONF, F2B_JAIL, DOVE_USERS, DOVE_MASTER, DOVE_OAUTH,
             *[Path(f"{DOVE_APP}-{i + 1}") for i in range(MAX_APP)], DOVE / "conf.d" / "10-auth.conf", DOVE_SIEVE,
             *[PF_MAPS / n for n in ("domains", "mailboxes", "aliases", "senders", "relay_passwd")],
             *[RSPAMD_LOCAL / n for n in RSPAMD_FILES]]
    first = not (BACKUPS / "original").exists()
    bdir = backup(stamp, files)
    if first:                                     # the state before N8 Mail – „Switch off“ goes back to it
        shutil.copytree(bdir, BACKUPS / "original")
    say(f"Backup of the old configuration: {bdir}")
    try:
        ensure_vmail()
        if not copy_certs(sp):
            raise Fail("No Let's Encrypt certificate for the mail names yet – switch HTTPS on under 🌐 Netz, Ports & Domains "
                       "and wait until the certificate holds mail.<domain>.")
        dkim = dkim_keys(sp)
        PF_MAPS.mkdir(parents=True, exist_ok=True)
        for name, (text, mode) in postfix_maps(sp).items():
            write(PF_MAPS / name, text, mode)
            run(["postmap", f"hash:{PF_MAPS / name}"])
            if mode == 0o600:
                os.chmod(PF_MAPS / f"{name}.db", 0o600)
        for kv in postfix_main(sp):
            run(["postconf", "-e", kv])
        master_cf(sp)
        write(DOVE_USERS, dovecot_users(sp), 0o640, "root", "dovecot")
        apps = app_files(sp)                               # 2.57: app passwords – one file per position, old ones removed
        for i in range(MAX_APP):
            f = Path(f"{DOVE_APP}-{i + 1}")
            if i < len(apps):
                write(f, apps[i], 0o640, "root", "dovecot")
            elif f.exists():
                f.unlink()
        if sp.get("oauth"):
            write(DOVE_OAUTH, oauth_ext(sp), 0o640, "root", "dovecot")
        # the default domain is appended to every login name – the master user is listed with and without it
        write(DOVE_MASTER, f"n8webmail:{sp['webmail_hash']}::::::\nn8webmail@{sp['domains'][0]['name']}:{sp['webmail_hash']}::::::\n",
              0o640, "root", "dovecot")
        write(DOVE_SIEVE, sieve_script(sp))
        rc, out = run(["sievec", str(DOVE_SIEVE)], check=False)
        if rc not in (0, 127) and sp.get("filters"):      # 2.55: a script that does not compile must not cost the spam filter
            say(f"Sieve rules do not compile – only the spam filter stays: {out.strip()[-500:]}")
            sieve_note = "Rules/automatic replies could not be compiled: " + out.strip()[-300:]
            write(DOVE_SIEVE, sieve_script())
            run(["sievec", str(DOVE_SIEVE)], check=False)
        dovecot_auth_system(True)
        write(DOVE_CONF, dovecot_conf(sp, ver))
        RSPAMD_LOCAL.mkdir(parents=True, exist_ok=True)
        for name, text in rspamd_files(sp).items():
            write(RSPAMD_LOCAL / name, text)
        if which("fail2ban-client"):
            write(F2B_JAIL, fail2ban_jail())
        problems = checks(ver)
        if problems:
            raise Fail("Check failed – old configuration restored:\n" + "\n".join(problems))
    except Exception as e:
        restore(bdir)
        for name in ("domains", "mailboxes", "aliases", "senders", "relay_passwd"):
            if (PF_MAPS / name).exists():
                run(["postmap", f"hash:{PF_MAPS / name}"], check=False)
        raise Fail(str(e))
    if standby_file(data).exists():               # 2.55: backup in standby – configuration written, services stay off
        notes = []
        for u in STANDBY_UNITS:
            run(["systemctl", "stop", u], check=False)
    else:
        notes = reload_units(start=True)
    if sieve_note:
        notes.append(sieve_note)
    st = status(data)
    st["dkim"] = dkim
    st["last_apply"] = {"time": time.time(), "ok": not notes, "mailboxes": len(sp["mailboxes"]), "domains": [d["name"] for d in sp["domains"]],
                        "notes": notes}
    save_state(data, st)
    msg = f"Mail server configured: {len(sp['domains'])} domain(s), {len(sp['mailboxes'])} mailbox(es), Dovecot {ver[0]}.{ver[1]}."
    if not which("fail2ban-client"):
        msg += " fail2ban is missing – „Install again / repair“ adds it (blocks password guessing at IMAP/SMTP)."
    if notes:
        msg += " Services: " + "; ".join(notes)
    return {"ok": not notes, "message": msg}


def install(data: Path) -> Dict[str, Any]:
    if all(installed().values()):
        say("Mail packages already installed.")
    else:
        if not which("apt-get"):
            raise Fail("apt-get is missing – install postfix, dovecot-imapd, dovecot-lmtpd, dovecot-sieve and rspamd by hand.")
        host = "localhost"
        try:
            sp = load_spec(data)
            host = sp["hostname"]
        except Fail:
            pass
        run(["debconf-set-selections"], inp=f"postfix postfix/main_mailer_type select Internet Site\npostfix postfix/mailname string {host}\n",
            check=False)
        env = {"DEBIAN_FRONTEND": "noninteractive"}
        say("apt-get update …")
        run(["apt-get", "update", "-qq"], check=False, env=env)
        say("Installing " + " ".join(PACKAGES) + " …")
        run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=120", *PACKAGES], env=env)
    ensure_vmail()
    try:
        load_spec(data)
    except Fail as e:
        st = status(data)
        save_state(data, st)
        return {"ok": True, "message": f"Mail server installed. Next: mail domains and „Apply“ ({e})."}
    return apply(data)


def disable(data: Path) -> Dict[str, Any]:
    orig = BACKUPS / "original"
    for u in ("dovecot", "rspamd"):
        run(["systemctl", "disable", "--now", u], check=False)
    if orig.exists():
        restore(orig)
    for f in [DOVE_CONF, DOVE_USERS, DOVE_MASTER, DOVE_OAUTH] + [Path(f"{DOVE_APP}-{i + 1}") for i in range(MAX_APP)]:
        if f.exists():
            f.unlink()
    dovecot_auth_system(False)
    run(["systemctl", "reload-or-restart", "postfix"], check=False)
    st = status(data)
    save_state(data, st)
    return {"ok": True, "message": "Mail server switched off – Postfix has its configuration from before N8 Mail. Mailboxes stay in "
                                   f"{VMAIL_HOME}, DKIM keys in {DKIM_DIR}."}


# ---------------------------------------------------------------- 2.55: 💤 standby of the backup
STANDBY_UNITS = ["postfix", "dovecot", "rspamd"]


def standby_file(data: Path) -> Path:
    return data / "mail" / "standby"


def standby(data: Path, on: bool) -> Dict[str, Any]:
    """Backup: the mail server stays off while the master runs (``standby``) – and starts when it takes over (``wake``).
    The configuration stays up to date: „apply“ writes it, but does not start the services while the flag is set."""
    f = standby_file(data)
    notes = []
    if on:
        f.parent.mkdir(parents=True, exist_ok=True)
        write(f, json.dumps({"since": time.time()}), 0o644)
        for u in STANDBY_UNITS:
            rc, out = run(["systemctl", "disable", "--now", u], check=False)
            if rc != 0 and "not loaded" not in out and "does not exist" not in out:
                notes.append(f"{u}: {out.strip()[-200:]}")
        msg = "Mail server in standby (stopped) – the master serves the mail."
    else:
        if f.exists():
            f.unlink()
        if DOVE_CONF.exists():
            for u in STANDBY_UNITS:
                rc, out = run(["systemctl", "enable", "--now", u], check=False)
                if rc != 0:
                    notes.append(f"{u}: {out.strip()[-200:]}")
        msg = "Mail server started (standby over)."
    st = status(data)
    st["standby"] = on
    save_state(data, st)
    return {"ok": not notes, "message": msg + (" " + "; ".join(notes) if notes else ""), "standby": on}


def main(argv: List[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("status", "apply", "install", "certs", "disable", "standby", "wake"):
        print(json.dumps({"ok": False, "message": "usage: mailctl.py status|apply|install|certs|disable|standby|wake"}))
        return 2
    if os.geteuid() != 0:
        print(json.dumps({"ok": False, "message": "mailctl must run as root (sudo)"}))
        return 1
    os.umask(0o022)
    data = data_dir()
    act = argv[1]
    try:
        if act == "status":
            st = status(data)
            save_state(data, st)
            res = {"ok": True, "message": "", "status": st}
        elif act == "apply":
            res = apply(data)
        elif act == "certs":
            res = apply(data, certs_only=True)
        elif act == "install":
            res = install(data)
        elif act in ("standby", "wake"):
            res = standby(data, act == "standby")
        else:
            res = disable(data)
    except Fail as e:
        res = {"ok": False, "message": str(e)}
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "message": f"{type(e).__name__}: {e}"}
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
