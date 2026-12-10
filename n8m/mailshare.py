"""🔑 Permissions of N8 Mail (2.49) – shared mailboxes, shared calendars, „Send as“ and „Send on behalf of“.

Like Exchange/Outlook, but kept small:

* **Owners** are the mailbox of a dashboard user (``u:<id>``) or a **virtual shared mailbox** (``s:<id>``, table ``mail_shared``) –
  a mailbox without a login of its own (team@, info@ …). Dovecot keeps it like every other mailbox; it gets the hash of a
  random secret nobody knows, so only the dashboard (master login ``<address>*n8webmail``) opens it.
* **Grantees** are users (``u:<id>``), groups (``g:<id>``, tables ``mail_groups``/``mail_group_members``) or ``*`` (everyone with
  a mailbox). Rights of several grants add up.
* **Mailbox rights**: ``read`` (open and read), ``write`` (mark read/unread, flag, move inside, file mails),
  ``delete`` (delete, move away), ``send_as`` (From: the mailbox), ``send_on_behalf`` (From: the mailbox, Sender: the user –
  „im Auftrag von“), ``manage`` (give rights to others).
* **Calendar rights**: ``read``, ``write`` (create and change events), ``delete``, ``manage``.
* The owner of a mailbox always has every right on it; admins manage every permission (admin area), but get no access
  to the content by being admins.

Everything that reads mail (webmail, ActiveSync) asks :func:`box_rights` / :func:`boxes_for`, everything that reads calendars
:func:`cal_rights` / :func:`calendars_for`. The DAV gateway uses :func:`dav_permission` for CalDAV clients.
"""
from __future__ import annotations

import re
import secrets
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import mailcfg

BOX_RIGHTS = ("read", "write", "delete", "send_as", "send_on_behalf", "manage")
CAL_RIGHTS = ("read", "write", "delete", "manage")
RIGHTS = {"box": BOX_RIGHTS, "cal": CAL_RIGHTS}
# like the permission levels of Outlook – the dialog offers them, single rights stay possible
PRESETS = {
    "box": [("reviewer", "Prüfer", ["read"]), ("author", "Autor", ["read", "write"]),
            ("editor", "Bearbeiter", ["read", "write", "delete"]), ("full", "Vollzugriff", ["read", "write", "delete", "manage"])],
    "cal": [("reviewer", "Prüfer", ["read"]), ("editor", "Bearbeiter", ["read", "write", "delete"]),
            ("owner", "Besitzer", ["read", "write", "delete", "manage"])],
}
REF_RE = re.compile(r"^[us]:\d{1,9}$")
GRANTEE_RE = re.compile(r"^(\*|[ug]:\d{1,9})$")
MAX_SHARED, MAX_GROUPS, MAX_GRANTS = 200, 200, 300


class ShareError(Exception):
    """Message is shown to the user."""


# ---------------------------------------------------------------- owners: user mailboxes and shared mailboxes
def shared_rows(db) -> List[Dict[str, Any]]:
    try:
        return [dict(r) for r in db.q("SELECT * FROM mail_shared ORDER BY local COLLATE NOCASE")]
    except Exception:  # noqa: BLE001 – older database
        return []


def owners(db, s: Dict[str, Any], mb: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """ref → {ref, kind (user|shared), id, address, aliases, name, username, dav, disabled} – every mailbox that can be shared."""
    doms = mailcfg.domains(s)
    mb = mb or mailcfg.mailboxes(db, s)
    out: Dict[str, Dict[str, Any]] = {}
    taken = set()
    for b in mb["boxes"]:
        if not b["address"]:
            continue
        out[f"u:{b['id']}"] = {"ref": f"u:{b['id']}", "kind": "user", "id": b["id"], "address": b["address"], "aliases": b["aliases"],
                               "name": b["display_name"] or b["username"], "username": b["username"], "dav": b["username"],
                               "disabled": b["disabled"]}
        taken |= {b["address"], *b["aliases"]}
    for r in shared_rows(db):
        if not doms:
            break
        addr = f"{r['local'].lower()}@{doms[0]}"
        if addr in taken:                                  # a user got the same name later – the user wins
            continue
        out[f"s:{r['id']}"] = {"ref": f"s:{r['id']}", "kind": "shared", "id": r["id"], "address": addr,
                               "aliases": [f"{r['local'].lower()}@{d}" for d in doms[1:]], "name": r["display_name"] or r["local"],
                               "username": "", "dav": addr, "disabled": bool(r["disabled"]), "hash": r["hash"]}
    return out


def owner_by_address(db, s: Dict[str, Any], address: str) -> Optional[Dict[str, Any]]:
    a = str(address or "").strip().lower()
    for o in owners(db, s).values():
        if a == o["address"] or a in o["aliases"]:
            return o
    return None


def owner_by_dav(db, s: Dict[str, Any], dav_user: str) -> Optional[Dict[str, Any]]:
    d = str(dav_user or "").strip().lower()
    return next((o for o in owners(db, s).values() if o["dav"].lower() == d), None)


# ---------------------------------------------------------------- groups
def user_groups(db, uid: int) -> Set[int]:
    try:
        return {r["group_id"] for r in db.q("SELECT group_id FROM mail_group_members WHERE user_id = ?", (int(uid),))}
    except Exception:  # noqa: BLE001
        return set()


def groups(db) -> List[Dict[str, Any]]:
    out = []
    for g in db.q("SELECT * FROM mail_groups ORDER BY name COLLATE NOCASE"):
        mem = db.q("SELECT u.id, u.username, u.display_name FROM mail_group_members m JOIN users u ON u.id = m.user_id "
                   "WHERE m.group_id = ? ORDER BY u.username COLLATE NOCASE", (g["id"],))
        out.append({**dict(g), "members": [dict(m) for m in mem]})
    return out


def group_save(db, d: Dict[str, Any]) -> Dict[str, Any]:
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()[:60]
    if not name:
        raise ShareError("Please give the group a name.")
    gid = int(d.get("id") or 0)
    other = db.q("SELECT id FROM mail_groups WHERE name = ? COLLATE NOCASE", (name,))
    if other and other[0]["id"] != gid:
        raise ShareError(f"The group „{name}“ already exists.")
    desc = str(d.get("description") or "")[:200]
    if gid:
        if not db.q("SELECT 1 FROM mail_groups WHERE id = ?", (gid,)):
            raise ShareError("No such group.")
        db.x("UPDATE mail_groups SET name = ?, description = ? WHERE id = ?", (name, desc, gid))
    else:
        if db.q("SELECT COUNT(*) AS n FROM mail_groups")[0]["n"] >= MAX_GROUPS:
            raise ShareError(f"At most {MAX_GROUPS} groups.")
        gid = db.x("INSERT INTO mail_groups (name, description, created_at) VALUES (?,?,?)", (name, desc, time.time())).lastrowid
    if "members" in d:
        ids = {int(x) for x in (d.get("members") or []) if str(x).isdigit()}
        known = {r["id"] for r in db.q("SELECT id FROM users")}
        db.x("DELETE FROM mail_group_members WHERE group_id = ?", (gid,))
        for uid in sorted(ids & known):
            db.x("INSERT INTO mail_group_members (group_id, user_id) VALUES (?,?)", (gid, uid))
    return next(g for g in groups(db) if g["id"] == gid)


def group_delete(db, gid: int) -> bool:
    db.x("DELETE FROM mail_perms WHERE grantee = ?", (f"g:{int(gid)}",))
    db.x("DELETE FROM mail_group_members WHERE group_id = ?", (int(gid),))
    return db.x("DELETE FROM mail_groups WHERE id = ?", (int(gid),)).rowcount > 0


# ---------------------------------------------------------------- shared mailboxes
def shared_list(db, s: Dict[str, Any]) -> List[Dict[str, Any]]:
    own = owners(db, s)
    out = []
    for r in shared_rows(db):
        o = own.get(f"s:{r['id']}")
        out.append({"id": r["id"], "ref": f"s:{r['id']}", "local": r["local"], "name": r["display_name"] or r["local"],
                    "address": o["address"] if o else "", "aliases": o["aliases"] if o else [], "disabled": bool(r["disabled"]),
                    "conflict": o is None, "created_at": r["created_at"], "created_by": r["created_by"],
                    "grants": grants(db, s, "box", f"s:{r['id']}"), "cal_grants": grants(db, s, "cal", f"s:{r['id']}")})
    return out


def shared_create(db, s: Dict[str, Any], local: str, name: str, actor: str) -> Dict[str, Any]:
    from .mailpw import mail_hash
    doms = mailcfg.domains(s)
    if not doms:
        raise ShareError("Enter a mail domain first.")
    lp = str(local or "").strip().lower()
    lp, _, dom = lp.partition("@")
    if dom and dom != doms[0]:
        raise ShareError(f"Shared mailboxes live at the first mail domain ({doms[0]}).")
    if not mailcfg.LOCAL_RE.fullmatch(lp) or ".." in lp:
        raise ShareError("Address: letters, digits and . _ - only (no dot at the start or end).")
    if lp in mailcfg.ROLE_ALIASES:
        raise ShareError(f"{lp}@ is reserved for the role addresses.")
    addr = f"{lp}@{doms[0]}"
    taken = set()
    for o in owners(db, s).values():
        taken |= {o["address"], *o["aliases"]}
    try:
        taken |= {r["address"].lower() for r in db.q("SELECT address FROM mail_aliases")}
    except Exception:  # noqa: BLE001
        pass
    if addr in taken or any(f"{lp}@{d}" in taken for d in doms):
        raise ShareError(f"{addr} is already in use.")
    if db.q("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (lp,)):
        raise ShareError(f"{lp} is a user name – choose another address.")
    if len(shared_rows(db)) >= MAX_SHARED:
        raise ShareError(f"At most {MAX_SHARED} shared mailboxes.")
    sid = db.x("INSERT INTO mail_shared (local, display_name, hash, created_at, created_by) VALUES (?,?,?,?,?)",
               (lp, re.sub(r"\s+", " ", str(name or "")).strip()[:80], mail_hash(secrets.token_urlsafe(32)), time.time(), actor)).lastrowid
    return next(x for x in shared_list(db, s) if x["id"] == sid)


def shared_update(db, sid: int, d: Dict[str, Any]) -> None:
    if not db.q("SELECT 1 FROM mail_shared WHERE id = ?", (int(sid),)):
        raise ShareError("No such shared mailbox.")
    if "name" in d:
        db.x("UPDATE mail_shared SET display_name = ? WHERE id = ?", (re.sub(r"\s+", " ", str(d["name"] or "")).strip()[:80], int(sid)))
    if "disabled" in d:
        db.x("UPDATE mail_shared SET disabled = ? WHERE id = ?", (1 if d["disabled"] else 0, int(sid)))


def shared_delete(db, sid: int) -> bool:
    db.x("DELETE FROM mail_perms WHERE target = ?", (f"s:{int(sid)}",))
    return db.x("DELETE FROM mail_shared WHERE id = ?", (int(sid),)).rowcount > 0


# ---------------------------------------------------------------- grants
def _clean(kind: str, rights: Iterable[str]) -> List[str]:
    if kind not in RIGHTS:
        raise ShareError("Unknown kind.")
    want = {str(r).strip().lower() for r in rights or []}
    out = [r for r in RIGHTS[kind] if r in want]
    if out and "read" not in out and any(r in out for r in ("write", "delete", "manage")):
        out = ["read"] + out                               # changing without reading makes no sense
    return out


def grants(db, s: Dict[str, Any], kind: str, target: str) -> List[Dict[str, Any]]:
    users = {r["id"]: r for r in db.q("SELECT id, username, display_name FROM users")}
    gr = {r["id"]: r for r in db.q("SELECT id, name FROM mail_groups")}
    out = []
    for r in db.q("SELECT grantee, rights, created_at, created_by FROM mail_perms WHERE kind = ? AND target = ? ORDER BY id", (kind, target)):
        g = r["grantee"]
        if g == "*":
            label = "Alle Benutzer"
        elif g.startswith("u:") and int(g[2:]) in users:
            x = users[int(g[2:])]
            label = (x["display_name"] + f" ({x['username']})") if x["display_name"] else x["username"]
        elif g.startswith("g:") and int(g[2:]) in gr:
            label = "👥 " + gr[int(g[2:])]["name"]
        else:
            continue                                        # user or group removed
        out.append({"grantee": g, "label": label, "rights": [x for x in r["rights"].split(",") if x],
                    "created_at": r["created_at"], "created_by": r["created_by"]})
    return out


def set_grant(db, kind: str, target: str, grantee: str, rights: Iterable[str], actor: str) -> List[str]:
    """Sets (or with no rights removes) one grant. Returns the rights that were stored."""
    if not REF_RE.fullmatch(str(target or "")) or not GRANTEE_RE.fullmatch(str(grantee or "")):
        raise ShareError("Invalid mailbox or person.")
    if grantee == target:
        raise ShareError("The owner always has every right.")
    if grantee.startswith("u:") and not db.q("SELECT 1 FROM users WHERE id = ?", (int(grantee[2:]),)):
        raise ShareError("Unknown user.")
    if grantee.startswith("g:") and not db.q("SELECT 1 FROM mail_groups WHERE id = ?", (int(grantee[2:]),)):
        raise ShareError("Unknown group.")
    r = _clean(kind, rights)
    if not r:
        db.x("DELETE FROM mail_perms WHERE kind = ? AND target = ? AND grantee = ?", (kind, target, grantee))
        return []
    if db.q("SELECT COUNT(*) AS n FROM mail_perms WHERE kind = ? AND target = ?", (kind, target))[0]["n"] >= MAX_GRANTS:
        raise ShareError(f"At most {MAX_GRANTS} permissions per mailbox.")
    db.x("INSERT INTO mail_perms (kind, target, grantee, rights, created_at, created_by) VALUES (?,?,?,?,?,?) "
         "ON CONFLICT (kind, target, grantee) DO UPDATE SET rights = excluded.rights, created_at = excluded.created_at, "
         "created_by = excluded.created_by", (kind, target, grantee, ",".join(r), time.time(), actor))
    return r


def _granted(db, kind: str, uid: int) -> Dict[str, Set[str]]:
    """target → rights of one user (own grants, grants of the groups, grants to everyone)."""
    keys = ["*", f"u:{int(uid)}"] + [f"g:{g}" for g in user_groups(db, uid)]
    out: Dict[str, Set[str]] = {}
    try:
        rows = db.q(f"SELECT target, rights FROM mail_perms WHERE kind = ? AND grantee IN ({','.join('?' * len(keys))})", (kind, *keys))
    except Exception:  # noqa: BLE001
        return out
    for r in rows:
        out.setdefault(r["target"], set()).update(x for x in r["rights"].split(",") if x)
    return out


def rights_of(db, user: Dict[str, Any], kind: str, target: str) -> Set[str]:
    if not user:
        return set()
    if target == f"u:{int(user['id'])}":
        return set(RIGHTS[kind])
    return _granted(db, kind, int(user["id"])).get(target, set())


def box_rights(db, s: Dict[str, Any], user: Dict[str, Any], address: str) -> Set[str]:
    """The rights of a dashboard user on the mailbox with this address (or one of its aliases) – empty when none."""
    o = owner_by_address(db, s, address)
    if not o or (o["disabled"] and o["kind"] == "shared"):
        return set()
    return rights_of(db, user, "box", o["ref"])


def cal_rights(db, s: Dict[str, Any], user: Dict[str, Any], owner: str) -> Set[str]:
    """Rights on a calendar – owner is the reference (u:1, s:2), the DAV user name or the mail address of its mailbox."""
    own = owners(db, s)
    o = own.get(owner) or next((x for x in own.values() if owner and (x["dav"].lower() == str(owner).lower()
                                                                     or x["address"] == str(owner).lower())), None)
    if not o or (o["disabled"] and o["kind"] == "shared"):
        return set()
    return rights_of(db, user, "cal", o["ref"])


def _listing(db, s: Dict[str, Any], user: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    own = owners(db, s)
    me = f"u:{int(user['id'])}"
    got = _granted(db, kind, int(user["id"]))
    out = []
    if me in own:
        out.append({**_pub(own[me]), "type": "own", "rights": list(RIGHTS[kind])})
    for ref, r in got.items():
        o = own.get(ref)
        if not o or ref == me or not r or (o["disabled"] and o["kind"] == "shared") or "read" not in r and kind == "cal":
            continue
        if kind == "box" and not (r & {"read", "send_as", "send_on_behalf"}):
            continue
        out.append({**_pub(o), "type": o["kind"], "rights": [x for x in RIGHTS[kind] if x in r]})
    out[1:] = sorted(out[1:], key=lambda x: (x["type"] != "shared", x["name"].lower()))
    return out


def _pub(o: Dict[str, Any]) -> Dict[str, Any]:
    return {"ref": o["ref"], "kind": o["kind"], "address": o["address"], "aliases": o["aliases"], "name": o["name"], "dav": o["dav"]}


def boxes_for(db, s: Dict[str, Any], user: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The mailboxes a user sees: the own one first, then shared mailboxes and mailboxes of others – each with its rights."""
    return _listing(db, s, user, "box")


def calendars_for(db, s: Dict[str, Any], user: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _listing(db, s, user, "cal")


def can_manage(db, s: Dict[str, Any], user: Dict[str, Any], kind: str, target: str, admin: bool) -> bool:
    if admin:
        return True
    return "manage" in rights_of(db, user, kind, target)


# ---------------------------------------------------------------- sending
def send_options(db, s: Dict[str, Any], user: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every From a user may choose: own address and aliases (mode own), mailboxes with send_as (mode as) or
    send_on_behalf (mode behalf – From: the mailbox, Sender: the user)."""
    out = [{"address": a, "mode": "own", "ref": f"u:{int(user['id'])}", "name": user.get("display_name") or user["username"]}
           for a in mailcfg.sender_addresses(db, s, user["username"])]
    for b in boxes_for(db, s, user)[1:]:
        mode = "as" if "send_as" in b["rights"] else "behalf" if "send_on_behalf" in b["rights"] else ""
        if mode:
            out += [{"address": a, "mode": mode, "ref": b["ref"], "name": b["name"]} for a in [b["address"]] + b["aliases"]]
    return out


def postfix_senders(db, s: Dict[str, Any], mb: Optional[Dict[str, Any]] = None) -> List[List[str]]:
    """Extra lines for smtpd_sender_login_maps: mailbox address → login of everyone with send_as (mail programs, too)."""
    mb = mb or mailcfg.mailboxes(db, s)
    own = owners(db, s, mb)
    login = {b["id"]: b["address"] for b in mb["boxes"] if b["address"] and not b["disabled"] and b["hash"]}
    members: Dict[int, Set[int]] = {}
    for r in db.q("SELECT group_id, user_id FROM mail_group_members"):
        members.setdefault(r["group_id"], set()).add(r["user_id"])
    out: List[List[str]] = []
    for r in db.q("SELECT target, grantee, rights FROM mail_perms WHERE kind = 'box'"):
        if "send_as" not in r["rights"].split(",") or r["target"] not in own:
            continue
        o = own[r["target"]]
        if o["disabled"] and o["kind"] == "shared":
            continue
        g = r["grantee"]
        uids = set(login) if g == "*" else {int(g[2:])} if g.startswith("u:") else members.get(int(g[2:]), set())
        for uid in sorted(uids):
            if uid in login and f"u:{uid}" != o["ref"]:
                out += [[a, login[uid]] for a in [o["address"]] + o["aliases"]]
    return out


def spec_mailboxes(db, s: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The shared mailboxes for the mail server (Dovecot user + Postfix mailbox)."""
    return [{"address": o["address"], "hash": o["hash"], "aliases": o["aliases"]}
            for o in owners(db, s).values() if o["kind"] == "shared" and not o["disabled"]]


# ---------------------------------------------------------------- CalDAV clients (Radicale rights, dav.py)
def dav_permission(db, s: Dict[str, Any], user: str, path: str) -> str:
    """Radicale permission letters for <user> (dashboard user name) on <path> – own collections like owner_only,
    shared calendars read (r) or read/write (rw)."""
    parts = [p for p in str(path or "").strip("/").split("/") if p]
    if not parts:
        return "R"
    if parts[0].lower() == str(user).lower():
        return "RW" if len(parts) == 1 else "rw" if len(parts) == 2 else ""
    row = db.q("SELECT * FROM users WHERE username = ? COLLATE NOCASE AND disabled = 0", (user,))
    if not row:
        return ""
    r = cal_rights(db, s, dict(row[0]), parts[0])
    if "read" not in r:
        return ""
    if len(parts) == 1:
        return "R"
    if len(parts) == 2 and parts[1] == "calendar":
        return "rw" if "write" in r else "r"
    return ""
