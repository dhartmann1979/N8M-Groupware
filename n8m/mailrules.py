"""📋 Rules and 🏖️ automatic replies of N8 Mail (2.55) – like Outlook/Exchange, but run by the mail server itself (Sieve).

* **Automatic replies** (Exchange „Automatische Antworten“, ActiveSync ``Settings/Oof``): off, on, or only in a time span;
  one text for senders of the own mail domains (*internal*) and one for everybody else (*external*: nobody, only contacts of
  the own address books, or everybody). Each sender gets the reply at most once a day.
* **Rules** (Outlook „Regeln“): conditions (from, to, cc, to or cc, subject, any header, text, size) with *all* or *any*,
  actions (move, copy, mark read, flag, forward, redirect, delete, delete for good) and „stop processing more rules“.

Both are stored in the database (tables ``mail_oof`` and ``mail_rules``, synced with Master & Backup) and given to the
mail server in the specification of ``mailctl.py`` (``filters``). mailctl checks every value again and writes one Sieve
script that Dovecot runs for every delivered mail (after the spam filter) – so the rules work even if no Outlook, phone or
webmail is open. The webmail, ActiveSync (phones, Outlook) and the API use the functions here.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import mailcfg

FIELDS = ("from", "to", "cc", "tocc", "subject", "header", "body", "size")
OPS = ("contains", "not_contains", "is", "starts", "ends")
ACTIONS = ("move", "copy", "read", "flag", "forward", "redirect", "delete", "discard")
MAX_RULES, MAX_CONDS, MAX_ACTS = 50, 10, 6
MAX_TEXT = 4000
HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,60}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
FOLDER_BAD = re.compile(r"[\x00-\x1f\x7f\"\\*%]")


class RuleError(Exception):
    """Message is shown to the user."""


def _clean(v: Any, n: int = 300) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(v or ""))[:n]


# ---------------------------------------------------------------- 🏖️ automatic replies
DEFAULT_OOF = {"state": 0, "start": 0.0, "end": 0.0, "subject": "", "internal": "", "external": "", "external_mode": 2}


def oof_get(db, user_id: int) -> Dict[str, Any]:
    r = db.q("SELECT * FROM mail_oof WHERE user_id=?", (user_id,))
    if not r:
        return dict(DEFAULT_OOF)
    r = dict(r[0])
    return {"state": r["state"], "start": r["start_ts"] or 0.0, "end": r["end_ts"] or 0.0, "subject": r["subject"],
            "internal": r["internal"], "external": r["external"], "external_mode": r["external_mode"]}


def oof_set(db, user_id: int, d: Dict[str, Any]) -> Dict[str, Any]:
    cur = oof_get(db, user_id)
    o = {**cur, **{k: d[k] for k in DEFAULT_OOF if k in d}}
    try:
        o["state"] = int(o["state"])
        o["external_mode"] = int(o["external_mode"])
        o["start"], o["end"] = float(o["start"] or 0), float(o["end"] or 0)
    except (TypeError, ValueError):
        raise RuleError("Invalid value") from None
    if o["state"] not in (0, 1, 2) or o["external_mode"] not in (0, 1, 2):
        raise RuleError("Invalid value")
    o["subject"] = _clean(o["subject"], 200).replace("\n", " ").replace("\r", " ")
    o["internal"], o["external"] = _clean(o["internal"], MAX_TEXT), _clean(o["external"], MAX_TEXT)
    if o["state"] == 2 and not (o["start"] and o["end"] and o["end"] > o["start"]):
        raise RuleError("For a time span enter a start and an end after it")
    if o["state"] and not (o["internal"].strip() or (o["external_mode"] and o["external"].strip())):
        raise RuleError("Enter the text of the automatic reply")
    db.x("INSERT INTO mail_oof(user_id,state,start_ts,end_ts,subject,internal,external,external_mode,updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
         "ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, start_ts=excluded.start_ts, end_ts=excluded.end_ts, subject=excluded.subject, "
         "internal=excluded.internal, external=excluded.external, external_mode=excluded.external_mode, updated_at=excluded.updated_at",
         (user_id, o["state"], o["start"], o["end"], o["subject"], o["internal"], o["external"], o["external_mode"], time.time()))
    return o


def oof_active(o: Dict[str, Any], now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    return o["state"] == 1 or (o["state"] == 2 and o["start"] <= now < o["end"])


def html_to_text(h: str) -> str:
    """ActiveSync may send the reply as HTML – the mail server answers with text."""
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", h or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    for a, b in (("&nbsp;", " "), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&amp;", "&")):
        t = t.replace(a, b)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------------------------------------------------------------- 📋 rules
def rules_get(db, user_id: int) -> List[Dict[str, Any]]:
    out = []
    for r in db.q("SELECT * FROM mail_rules WHERE user_id=? ORDER BY position, id", (user_id,)):
        try:
            conds, acts = json.loads(r["conditions"] or "[]"), json.loads(r["actions"] or "[]")
        except ValueError:
            conds, acts = [], []
        out.append({"id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]), "match": r["match"], "conditions": conds,
                    "actions": acts, "stop": bool(r["stop"])})
    return out


def check_rule(x: Dict[str, Any]) -> Dict[str, Any]:
    name = _clean(x.get("name"), 80).strip() or "Regel"
    match = x.get("match") if x.get("match") in ("all", "any") else "all"
    conds = []
    for c in (x.get("conditions") or [])[:MAX_CONDS]:
        f, op = str(c.get("field") or ""), str(c.get("op") or "contains")
        if f not in FIELDS or (op not in OPS and not (f == "size" and op == "over")):
            raise RuleError("Unknown condition")
        val = _clean(c.get("value"), 300).strip()
        hdr = ""
        if f == "header":
            hdr = str(c.get("header") or "").strip()
            if not HEADER_RE.fullmatch(hdr):
                raise RuleError("Header name: letters, digits and - only")
        if f == "size":
            try:
                kb = int(val)
            except ValueError:
                raise RuleError("Size in KB as a number") from None
            if not 1 <= kb <= 10 ** 7:
                raise RuleError("Size in KB as a number")
            val, op = str(kb), "over"
        elif not val:
            raise RuleError("Every condition needs a value")
        conds.append({"field": f, "op": op, "value": val, **({"header": hdr} if hdr else {})})
    acts = []
    for a in (x.get("actions") or [])[:MAX_ACTS]:
        t, arg = str(a.get("type") or ""), _clean(a.get("arg"), 200).strip()
        if t not in ACTIONS:
            raise RuleError("Unknown action")
        if t in ("move", "copy") and (not arg or FOLDER_BAD.search(arg)):
            raise RuleError("Choose a folder")
        if t in ("forward", "redirect") and not EMAIL_RE.fullmatch(arg):
            raise RuleError("Forward: enter a valid address")
        acts.append({"type": t, **({"arg": arg} if t in ("move", "copy", "forward", "redirect") else {})})
    if not acts:
        raise RuleError("A rule needs at least one action")
    return {"name": name, "enabled": bool(x.get("enabled", True)), "match": match, "conditions": conds, "actions": acts,
            "stop": bool(x.get("stop"))}


def rules_set(db, user_id: int, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The whole list at once (order = order of the rules)."""
    if len(items or []) > MAX_RULES:
        raise RuleError(f"At most {MAX_RULES} rules")
    clean = [check_rule(x) for x in items or []]
    now = time.time()
    st = [("DELETE FROM mail_rules WHERE user_id=?", (user_id,))]
    for i, r in enumerate(clean):
        st.append(("INSERT INTO mail_rules(user_id,position,name,enabled,match,conditions,actions,stop,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (user_id, i, r["name"], int(r["enabled"]), r["match"], json.dumps(r["conditions"], ensure_ascii=False),
                    json.dumps(r["actions"], ensure_ascii=False), int(r["stop"]), now, now)))
    db.tx(st)
    return rules_get(db, user_id)


# ---------------------------------------------------------------- for the mail server (spec of mailctl.py)
def folder_renamed(db, user_id: int, old: str, new: str, sep: str = ".") -> int:
    """📂 2.68: a folder was renamed or moved – rules that move or copy into it (or into a folder in it) follow, like in
    Exchange. ``new`` "" = the folder is gone: those actions stay and point at the old name (Sieve creates it again)."""
    if not new:
        return 0
    n = 0
    st = []
    for r in db.q("SELECT id, actions FROM mail_rules WHERE user_id=?", (user_id,)):
        try:
            acts = json.loads(r["actions"] or "[]")
        except ValueError:
            continue
        hit = False
        for a in acts:
            arg = a.get("arg") if a.get("type") in ("move", "copy") else None
            if arg and (arg == old or arg.startswith(old + sep)):
                a["arg"], hit = new + arg[len(old):], True
        if hit:
            n += 1
            st.append(("UPDATE mail_rules SET actions=?, updated_at=? WHERE id=?", (json.dumps(acts, ensure_ascii=False), time.time(), r["id"])))
    if st:
        db.tx(st)
    return n


def _contacts(data: Optional[Path], username: str, limit: int = 2000) -> List[str]:
    """Addresses of the own address books (Radicale) – „external: only my contacts“."""
    if data is None:
        return []
    root = Path(data) / "dav" / "collection-root" / username
    out: List[str] = []
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*.vcf")):
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.upper().startswith("EMAIL"):
                    a = line.split(":", 1)[-1].strip().lower()
                    if EMAIL_RE.fullmatch(a) and a not in out:
                        out.append(a)
        except OSError:
            continue
        if len(out) >= limit:
            break
    return out[:limit]


def spec_filters(db, s: Dict[str, Any], boxes: List[Dict[str, Any]], data: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Per mailbox with an automatic reply or rules: its addresses, the reply and the switched-on rules."""
    out = []
    doms = mailcfg.domains(s)
    for b in boxes:
        o = oof_get(db, b["id"])
        rules = [r for r in rules_get(db, b["id"]) if r["enabled"]]
        if not o["state"] and not rules:
            continue
        f: Dict[str, Any] = {"address": b["address"], "addresses": [b["address"]] + b["aliases"], "rules": rules}
        if o["state"]:
            fmt = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))  # noqa: E731
            f["oof"] = {"state": o["state"], "start": fmt(o["start"]) if o["state"] == 2 else "", "end": fmt(o["end"]) if o["state"] == 2 else "",
                        "subject": o["subject"] or "Automatische Antwort", "internal": o["internal"], "external": o["external"],
                        "external_mode": o["external_mode"], "domains": doms,
                        "contacts": _contacts(data, b["username"]) if o["external_mode"] == 1 else []}
        out.append(f)
    return out
