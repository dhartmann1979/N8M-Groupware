"""📱 Exchange ActiveSync (EAS 12.1 / 14.0 / 14.1) for N8 Mail – mail, calendar and contacts on phones and Outlook.

The dashboard *is* the ActiveSync server (``/Microsoft-Server-ActiveSync``): no PHP, no second web server. It speaks WBXML
(wbxml.py) and works on the same data as the webmail:

* **Mail** – Dovecot over IMAP with the webmail's master login (``<address>*n8webmail``), so the password of the user is only
  checked by the dashboard. Folders, read/flag state, delete (to the trash), move, fetch, attachments, server search.
* **Calendar and contacts** – the user's Radicale collections (dav.py), the same as CalDAV/CardDAV and the webmail.
* **Sending** – SendMail / SmartReply / SmartForward go through the local Postfix (DKIM) like the webmail, with the same limit
  of 200 recipients per hour, From only the user's own address or alias, a copy in „Sent“.

State (sync keys and what a device already has) lives in SQLite (``eas_devices``, ``eas_state``). A device first has to
fetch the policy (Provision); an admin can block or remove a device. Protocol: MS-ASCMD, MS-ASEMAIL, MS-ASCAL, MS-ASCNTC,
MS-ASAIRS, MS-ASPROV (Microsoft Open Specifications).
"""
from __future__ import annotations

import base64
import datetime as dt
import email
import email.policy
import hashlib
import html as _html
import imaplib
import json
import logging
import re
import secrets
import struct
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid, parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import eas_tz as TZ
from .wbxml import Node, WBXMLError, decode, encode

log = logging.getLogger("n8m.eas")
VERSIONS = "12.1,14.0,14.1"
COMMANDS = ("Sync,SendMail,SmartForward,SmartReply,GetAttachment,FolderSync,FolderCreate,FolderDelete,FolderUpdate,MoveItems,"
            "GetItemEstimate,MeetingResponse,Search,Settings,Ping,ItemOperations,Provision,ResolveRecipients")
CMD_CODES = {0: "Sync", 1: "SendMail", 2: "SmartForward", 3: "SmartReply", 4: "GetAttachment", 9: "FolderSync",
             10: "FolderCreate", 11: "FolderDelete", 12: "FolderUpdate", 13: "MoveItems", 14: "GetItemEstimate",
             15: "MeetingResponse", 16: "Search", 17: "Settings", 18: "Ping", 19: "ItemOperations", 20: "Provision",
             21: "ResolveRecipients", 22: "ValidateCert"}
TOP = {"Sync": "AirSync:Sync", "FolderSync": "FolderHierarchy:FolderSync", "FolderCreate": "FolderHierarchy:FolderCreate",
       "FolderDelete": "FolderHierarchy:FolderDelete", "FolderUpdate": "FolderHierarchy:FolderUpdate",
       "GetItemEstimate": "GetItemEstimate:GetItemEstimate", "MoveItems": "Move:MoveItems", "Ping": "Ping:Ping",
       "ItemOperations": "ItemOperations:ItemOperations", "Settings": "Settings:Settings", "Search": "Search:Search",
       "MeetingResponse": "MeetingResponse:MeetingResponse", "ResolveRecipients": "ResolveRecipients:ResolveRecipients",
       "SendMail": "ComposeMail:SendMail", "SmartReply": "ComposeMail:SmartReply", "SmartForward": "ComposeMail:SmartForward",
       "Provision": "Provision:Provision"}
CT = "application/vnd.ms-sync.wbxml"
POLICY_TYPE = "MS-EAS-Provisioning-WBXML"
CAL_ID, CON_ID = "cal", "con"
DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MAIL_FILTER = {1: 1, 2: 3, 3: 7, 4: 14, 5: 31, 6: 92, 7: 183}         # FilterType → days back (0 / 8 = all)
CAL_FILTER = {4: 14, 5: 31, 6: 92, 7: 183}
MAX_WINDOW_MAIL, MAX_WINDOW = 100, 512
HEARTBEAT_MIN, HEARTBEAT_MAX = 60, 3540
MAX_PING_FOLDERS = 300
ROLE_NAMES = {"inbox": "Posteingang", "drafts": "Entwürfe", "sent": "Gesendet", "trash": "Papierkorb", "junk": "Spam"}
ROLE_TYPES = {"inbox": 2, "drafts": 3, "trash": 4, "sent": 5}
DOW = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]                       # bit 1 << i


class EASError(Exception):
    pass


class SendFailed(Exception):
    def __init__(self, status: int, msg: str = ""):
        super().__init__(msg)
        self.status = status


# ---------------------------------------------------------------- request line
def parse_query(q: str) -> Dict[str, str]:
    """Plain (Cmd=Sync&User=…&DeviceId=…&DeviceType=…) or base64 encoded query (MS-ASHTTP 2.2.1.1.1.1)."""
    q = q or ""
    if not q or re.search(r"(?i)(^|&)(cmd|user|deviceid|devicetype)=", q):
        return {k: v[-1] for k, v in urllib.parse.parse_qs(q, keep_blank_values=True).items()}
    try:
        b = base64.b64decode(urllib.parse.unquote(q) + "=" * (-len(q) % 4))
        out: Dict[str, str] = {"ProtocolVersion": f"{b[0] / 10:.1f}", "Cmd": CMD_CODES.get(b[1], "")}
        pos = 4
        n = b[pos]
        dev = b[pos + 1:pos + 1 + n]
        pos += 1 + n
        out["DeviceId"] = dev.decode("ascii") if dev.isascii() and dev.decode("ascii").isprintable() else dev.hex()
        n = b[pos]
        if n == 4:
            out["PolicyKey"] = str(struct.unpack_from("<I", b, pos + 1)[0])
        pos += 1 + n
        n = b[pos]
        out["DeviceType"] = b[pos + 1:pos + 1 + n].decode("utf-8", "replace")
        pos += 1 + n
        names = {0: "AttachmentName", 1: "CollectionId", 3: "ItemId", 4: "LongId", 6: "Occurrence", 8: "User"}
        while pos + 2 <= len(b):
            tag, ln = b[pos], b[pos + 1]
            val = b[pos + 2:pos + 2 + ln]
            pos += 2 + ln
            if tag == 7:
                flags = val[0] if val else 0
                if flags & 1:
                    out["SaveInSent"] = "T"
            elif tag in names:
                out[names[tag]] = val.decode("utf-8", "replace")
        return out
    except (IndexError, ValueError, struct.error):
        return {}


# ---------------------------------------------------------------- devices and state (SQLite)
def touch_device(db, username: str, device_id: str, device_type: str, ua: str, ip: str, cmd: str, version: str) -> Dict[str, Any]:
    now = time.time()
    rows = db.q("SELECT * FROM eas_devices WHERE username = ? AND device_id = ?", (username, device_id))
    if not rows:
        db.x("INSERT INTO eas_devices (username, device_id, device_type, user_agent, version, first_seen, last_seen, last_ip, last_cmd) "
             "VALUES (?,?,?,?,?,?,?,?,?)", (username, device_id, device_type[:64], ua[:200], version[:8], now, now, ip, cmd[:32]))
        rows = db.q("SELECT * FROM eas_devices WHERE username = ? AND device_id = ?", (username, device_id))
        log.info("ActiveSync: neues Gerät %s (%s) für %s", device_id, device_type, username)
    else:
        db.x("UPDATE eas_devices SET last_seen = ?, last_ip = ?, last_cmd = ?, user_agent = ?, version = ?, device_type = ? WHERE id = ?",
             (now, ip, cmd[:32], ua[:200] or rows[0]["user_agent"], version[:8] or rows[0]["version"],
              device_type[:64] or rows[0]["device_type"], rows[0]["id"]))
    return dict(rows[0])


def devices(db, username: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = "SELECT id, username, device_id, device_type, model, friendly, os, user_agent, version, blocked, first_seen, last_seen, last_ip, last_cmd, last_sync, policy_key FROM eas_devices"
    rows = db.q(sql + (" WHERE username = ?" if username else "") + " ORDER BY last_seen DESC", (username,) if username else ())
    out = []
    for r in rows:
        d = dict(r)
        d["provisioned"] = bool(d.pop("policy_key"))
        d["blocked"] = bool(d["blocked"])
        out.append(d)
    return out


def device_remove(db, dev_id: int, username: Optional[str] = None) -> bool:
    rows = db.q("SELECT id FROM eas_devices WHERE id = ?" + (" AND username = ?" if username else ""),
                (int(dev_id), username) if username else (int(dev_id),))
    if not rows:
        return False
    db.tx([("DELETE FROM eas_state WHERE device = ?", (int(dev_id),)), ("DELETE FROM eas_devices WHERE id = ?", (int(dev_id),))])
    return True


def device_block(db, dev_id: int, blocked: bool) -> bool:
    return db.x("UPDATE eas_devices SET blocked = ? WHERE id = ?", (1 if blocked else 0, int(dev_id))).rowcount > 0


def forget_user(db, username: str) -> None:
    for r in db.q("SELECT id FROM eas_devices WHERE username = ?", (username,)):
        device_remove(db, r["id"])


def state_get(db, dev: int, coll: str, key: str) -> Optional[Dict[str, Any]]:
    rows = db.q("SELECT data FROM eas_state WHERE device = ? AND collection = ? AND synckey = ?", (dev, coll, key))
    return json.loads(rows[0]["data"]) if rows else None


def state_latest(db, dev: int, coll: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    rows = db.q("SELECT synckey, data FROM eas_state WHERE device = ? AND collection = ? ORDER BY created DESC, rowid DESC LIMIT 1", (dev, coll))
    return (rows[0]["synckey"], json.loads(rows[0]["data"])) if rows else ("", None)


def state_put(db, dev: int, coll: str, data: Dict[str, Any], prev: str = "") -> str:
    """A new sync key for <data>; the previous one stays (a lost answer can be repeated), older ones go."""
    key = "{" + str(uuid.uuid4()) + "}" + str(int(data.get("n", 0)) + 1)
    data["n"] = int(data.get("n", 0)) + 1
    now = time.time()
    st = []
    if prev and prev != "0":
        r = db.q("SELECT created FROM eas_state WHERE device = ? AND collection = ? AND synckey = ?", (dev, coll, prev))
        if r:
            st.append(("DELETE FROM eas_state WHERE device = ? AND collection = ? AND created < ?", (dev, coll, r[0]["created"])))
        else:
            st.append(("DELETE FROM eas_state WHERE device = ? AND collection = ?", (dev, coll)))
    else:
        st.append(("DELETE FROM eas_state WHERE device = ? AND collection = ?", (dev, coll)))
    st.append(("INSERT INTO eas_state (device, collection, synckey, data, created) VALUES (?,?,?,?,?)",
               (dev, coll, key, json.dumps(data, separators=(",", ":")), max(now, _last_created(db, dev, coll) + 1e-6))))
    db.tx(st)
    return key


def _last_created(db, dev: int, coll: str) -> float:
    r = db.q("SELECT MAX(created) AS m FROM eas_state WHERE device = ? AND collection = ?", (dev, coll))
    return float(r[0]["m"] or 0) if r else 0.0


def state_patch_latest(db, dev: int, coll: str, fn: Callable[[Dict[str, Any]], None]) -> None:
    key, data = state_latest(db, dev, coll)
    if data is None:
        return
    fn(data)
    db.x("UPDATE eas_state SET data = ? WHERE device = ? AND collection = ? AND synckey = ?",
         (json.dumps(data, separators=(",", ":")), dev, coll, key))


# ---------------------------------------------------------------- modified UTF-7 (IMAP folder names)
def utf7_decode(s: str) -> str:
    def dec(m):
        b = m.group(1)
        if not b:
            return "&"
        b = b.replace(",", "/")
        return base64.b64decode(b + "=" * (-len(b) % 4)).decode("utf-16-be", "replace")
    return re.sub(r"&([A-Za-z0-9+,]*)-", dec, s)


def utf7_encode(s: str) -> str:
    out, buf = [], []

    def flush():
        if buf:
            out.append("&" + base64.b64encode("".join(buf).encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-")
            buf.clear()
    for ch in s:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


# ---------------------------------------------------------------- mail store (Dovecot over IMAP)
FOLDER_OK = re.compile(r"^[^\x00-\x1f\"\\*%]{1,200}$")


def _q(name: str) -> str:
    if not FOLDER_OK.fullmatch(name or ""):
        raise EASError("invalid folder")
    return '"' + name + '"'


class ImapMail:
    """The operations ActiveSync needs, on an logged-in imaplib connection (webmail.Box.imap)."""

    def __init__(self, imap):
        self.imap = imap
        self._sel: Optional[Tuple[str, bool]] = None
        self._uidv: Dict[str, int] = {}

    def folders(self) -> List[Dict[str, Any]]:
        typ, data = self.imap.list('""', "*")
        out = []
        items = list(data or [])
        i = 0
        while i < len(items):
            raw = items[i]
            i += 1
            if raw is None:
                continue
            if isinstance(raw, tuple):
                line = raw[0].decode("utf-8", "replace")
                name = raw[1].decode("utf-8", "replace")
                m = re.match(r'\((?P<flags>[^)]*)\) (?P<sep>"[^"]*"|NIL)', line)
            else:
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                m = re.match(r'\((?P<flags>[^)]*)\) (?P<sep>"[^"]*"|NIL) (?P<name>.+)$', line)
                name = m.group("name").strip() if m else ""
                if name.startswith('"') and name.endswith('"'):
                    name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            if not m:
                continue
            flags = m.group("flags")
            if "\\Noselect" in flags or "\\NonExistent" in flags:
                continue
            sep = m.group("sep").strip('"') if m.group("sep") != "NIL" else ""
            role = "inbox" if name.upper() == "INBOX" else next(
                (r for f, r in (("\\Sent", "sent"), ("\\Drafts", "drafts"), ("\\Trash", "trash"), ("\\Junk", "junk")) if f in flags), "")
            out.append({"name": name, "sep": sep, "role": role})
        return out

    def role(self, role: str) -> str:
        for f in self.folders():
            if f["role"] == role:
                return f["name"]
        return {"sent": "Sent", "trash": "Trash", "drafts": "Drafts", "junk": "Junk"}.get(role, "INBOX")

    def select(self, name: str, ro: bool = False) -> int:
        if self._sel == (name, ro) or (self._sel and self._sel[0] == name and not self._sel[1] and ro):
            return self._uidv.get(name, 0)
        typ, d = self.imap.select(_q(name), readonly=ro)
        if typ != "OK":
            raise EASError("folder not found")
        self._sel = (name, ro)
        uv = self.imap.response("UIDVALIDITY")[1]
        self._uidv[name] = int(uv[0]) if uv and uv[0] else 0
        return self._uidv[name]

    def token(self, name: str) -> str:
        """Changes whenever something in the folder changes (Ping)."""
        try:
            typ, st = self.imap.status(_q(name), "(MESSAGES UIDNEXT UIDVALIDITY HIGHESTMODSEQ)")
        except imaplib.IMAP4.error:
            typ, st = self.imap.status(_q(name), "(MESSAGES UIDNEXT UIDVALIDITY UNSEEN)")
        s = st[0].decode() if st and isinstance(st[0], bytes) else str(st[0] if st else "")
        return re.sub(r"^.*?\(", "(", s)

    def items(self, name: str, since: Optional[dt.datetime]) -> Tuple[int, Dict[str, str]]:
        uv = self.select(name, ro=True)
        if since:
            typ, data = self.imap.uid("SEARCH", None, "SINCE", since.strftime("%d-%b-%Y"))
            uids = [x.decode() for x in (data[0] or b"").split()] if typ == "OK" else []
        else:
            uids = ["1:*"]
        out: Dict[str, str] = {}
        if not uids:
            return uv, out
        for i in range(0, len(uids), 400):
            chunk = ",".join(uids[i:i + 400])
            typ, data = self.imap.uid("FETCH", chunk, "(UID FLAGS)")
            for part in data or []:
                line = part[0] if isinstance(part, tuple) else part
                if not line:
                    continue
                s = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
                m = re.search(r"UID (\d+)", s)
                f = re.search(r"FLAGS \(([^)]*)\)", s)
                if m:
                    fl = f.group(1) if f else ""
                    if "\\Deleted" in fl:
                        continue
                    out[m.group(1)] = ("r" if "\\Seen" in fl else "") + ("f" if "\\Flagged" in fl else "")
        return uv, out

    def fetch(self, name: str, uids: List[str]) -> Dict[str, Tuple[bytes, str, Optional[float]]]:
        self.select(name, ro=True)
        out: Dict[str, Tuple[bytes, str, Optional[float]]] = {}
        if not uids:
            return out
        typ, data = self.imap.uid("FETCH", ",".join(str(int(u)) for u in uids), "(UID FLAGS INTERNALDATE BODY.PEEK[])")
        for part in data or []:
            if not isinstance(part, tuple):
                continue
            meta = part[0].decode("utf-8", "replace")
            m = re.search(r"UID (\d+)", meta)
            if not m:
                continue
            fl = (re.search(r"FLAGS \(([^)]*)\)", meta) or [0, ""])[1]
            idate = None
            d = re.search(r'INTERNALDATE "([^"]+)"', meta)
            if d:
                try:
                    idate = dt.datetime.strptime(d.group(1), "%d-%b-%Y %H:%M:%S %z").timestamp()
                except ValueError:
                    idate = None
            out[m.group(1)] = (part[1], fl, idate)
        return out

    def flag(self, name: str, uid: str, seen: Optional[bool] = None, flagged: Optional[bool] = None) -> None:
        self.select(name)
        for on, f in ((seen, "\\Seen"), (flagged, "\\Flagged")):
            if on is not None:
                self.imap.uid("STORE", str(int(uid)), "+FLAGS" if on else "-FLAGS", f"({f})")

    def add_flag(self, name: str, uid: str, flag: str) -> None:
        try:
            self.select(name)
            self.imap.uid("STORE", str(int(uid)), "+FLAGS", f"({flag})")
        except Exception:  # noqa: BLE001
            pass

    def expunge(self, name: str, uids: List[str]) -> None:
        if not uids:
            return
        self.select(name)
        ids = ",".join(str(int(u)) for u in uids)
        self.imap.uid("STORE", ids, "+FLAGS", "(\\Deleted)")
        try:
            self.imap.uid("EXPUNGE", ids)
        except imaplib.IMAP4.error:
            self.imap.expunge()

    def move(self, name: str, uid: str, dest: str) -> Optional[str]:
        self.select(name)
        typ, data = self.imap.uid("MOVE", str(int(uid)), _q(dest))
        if typ != "OK":
            typ, data = self.imap.uid("COPY", str(int(uid)), _q(dest))
            if typ != "OK":
                raise EASError("move failed")
            self.expunge(name, [uid])
        cu = self.imap.response("COPYUID")[1]
        self._sel = None if self._sel and self._sel[0] == name else self._sel
        for v in cu or []:
            s = v.decode() if isinstance(v, bytes) else str(v)
            parts = s.split()
            if len(parts) >= 3 and parts[2].isdigit():
                return parts[2]
        for line in data or []:
            s = line.decode() if isinstance(line, bytes) else str(line or "")
            m = re.search(r"COPYUID \d+ \S+ (\d+)", s)
            if m:
                return m.group(1)
        return None

    def append(self, name: str, raw: bytes, flags: str = "(\\Seen)") -> Optional[str]:
        """2.56: returns the new UID (APPENDUID) when the server tells it."""
        typ, data = self.imap.append(_q(name), flags, imaplib.Time2Internaldate(time.time()), raw)
        for line in data or []:
            s = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line or "")
            m = re.search(r"APPENDUID \d+ (\d+)", s)
            if m:
                return m.group(1)
        return None

    def copy(self, name: str, uid: str, dest: str) -> Optional[str]:
        """2.56 (EWS CopyItem): copy one message, the new UID when the server tells it."""
        self.select(name, ro=True)
        typ, data = self.imap.uid("COPY", str(int(uid)), _q(dest))
        if typ != "OK":
            raise EASError("copy failed")
        for v in self.imap.response("COPYUID")[1] or []:
            parts = (v.decode() if isinstance(v, bytes) else str(v or "")).split()
            if len(parts) >= 3 and parts[2].isdigit():
                return parts[2]
        for line in data or []:
            s = line.decode() if isinstance(line, bytes) else str(line or "")
            m = re.search(r"COPYUID \d+ \S+ (\d+)", s)
            if m:
                return m.group(1)
        return None

    def counts(self, name: str) -> Tuple[int, int]:
        """2.56 (EWS): (messages, unread) of a folder."""
        typ, st = self.imap.status(_q(name), "(MESSAGES UNSEEN)")
        s = st[0].decode() if st and isinstance(st[0], bytes) else str(st[0] if st else "")
        m, u = re.search(r"MESSAGES (\d+)", s), re.search(r"UNSEEN (\d+)", s)
        return int(m.group(1)) if m else 0, int(u.group(1)) if u else 0

    def headers(self, name: str, uids: List[str]) -> Dict[str, Tuple[bytes, str, Optional[float], int]]:
        """2.56 (EWS FindItem): header, flags, arrival time and size – without loading the whole messages."""
        self.select(name, ro=True)
        out: Dict[str, Tuple[bytes, str, Optional[float], int]] = {}
        if not uids:
            return out
        typ, data = self.imap.uid("FETCH", ",".join(str(int(u)) for u in uids), "(UID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER])")
        for part in data or []:
            if not isinstance(part, tuple):
                continue
            meta = part[0].decode("utf-8", "replace")
            m = re.search(r"UID (\d+)", meta)
            if not m:
                continue
            fl = (re.search(r"FLAGS \(([^)]*)\)", meta) or [0, ""])[1]
            size = re.search(r"RFC822\.SIZE (\d+)", meta)
            idate = None
            d = re.search(r'INTERNALDATE "([^"]+)"', meta)
            if d:
                try:
                    idate = dt.datetime.strptime(d.group(1), "%d-%b-%Y %H:%M:%S %z").timestamp()
                except ValueError:
                    idate = None
            out[m.group(1)] = (part[1], fl, idate, int(size.group(1)) if size else len(part[1]))
        return out

    def search(self, name: str, text: str, limit: int = 100) -> List[str]:
        self.select(name, ro=True)
        q = re.sub(r'["\\\r\n]', " ", text)[:100]
        typ, data = self.imap.uid("SEARCH", "CHARSET", "UTF-8", "TEXT", f'"{q}"')
        uids = [x.decode() for x in (data[0] or b"").split()] if typ == "OK" else []
        return sorted(uids, key=int, reverse=True)[:limit]

    def all_uids(self, name: str) -> List[str]:
        self.select(name, ro=True)
        typ, data = self.imap.uid("SEARCH", None, "ALL")
        return [x.decode() for x in (data[0] or b"").split()] if typ == "OK" else []

    def create(self, name: str) -> None:
        typ, data = self.imap.create(_q(name))
        if typ != "OK":
            raise EASError(str(data))
        self.imap.subscribe(_q(name))

    def rename(self, old: str, new: str) -> None:
        typ, data = self.imap.rename(_q(old), _q(new))
        if typ != "OK":
            raise EASError(str(data))
        self._sel = None

    def delete_folder(self, name: str) -> None:
        if self._sel and self._sel[0] == name:
            self.imap.close()
            self._sel = None
        typ, data = self.imap.delete(_q(name))
        if typ != "OK":
            raise EASError(str(data))


# ---------------------------------------------------------------- calendar and contacts (Radicale)
_PARSED: Dict[Tuple[str, str], Any] = {}


class DavPim:
    """The user's Radicale collections „calendar“ and „contacts“ (dav.Dav)."""

    def __init__(self, dav, user: str):
        self.dav, self.user = dav, user

    def list(self, coll: str) -> Dict[str, Tuple[str, str, str]]:
        """{server id: (file name, etag, text)}."""
        self.dav.ensure(self.user)
        if coll == "calendar":
            body = ('<?xml version="1.0" encoding="utf-8"?><C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
                    '<D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"/></C:filter></C:calendar-query>')
        else:
            body = ('<?xml version="1.0" encoding="utf-8"?><CR:addressbook-query xmlns:D="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">'
                    '<D:prop><D:getetag/><CR:address-data/></D:prop></CR:addressbook-query>')
        s, _, out = self.dav.call("REPORT", f"/{self.user}/{coll}/", self.user, body.encode(),
                                  {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
        res: Dict[str, Tuple[str, str, str]] = {}
        if s != 207:
            return res
        try:
            root = ET.fromstring(out)
        except ET.ParseError:
            return res
        for r in root.iter("{DAV:}response"):
            href = urllib.parse.unquote((r.findtext("{DAV:}href") or "").rstrip("/").rsplit("/", 1)[-1])
            etag = r.findtext(".//{DAV:}getetag") or ""
            data = (r.findtext(".//{urn:ietf:params:xml:ns:caldav}calendar-data") or
                    r.findtext(".//{urn:ietf:params:xml:ns:carddav}address-data") or "")
            if href and data.strip():
                res[sid_of(href)] = (href, etag, data)
        return res

    def put(self, coll: str, href: Optional[str], text: str) -> Tuple[str, str]:
        self.dav.ensure(self.user)
        href = href or f"{uuid.uuid4()}.{'ics' if coll == 'calendar' else 'vcf'}"
        if "/" in href or href.startswith("."):
            raise EASError("bad href")
        s, h, out = self.dav.call("PUT", f"/{self.user}/{coll}/{href}", self.user, text.encode("utf-8"),
                                  {"Content-Type": "text/calendar" if coll == "calendar" else "text/vcard"})
        if s not in (200, 201, 204):
            raise EASError(f"put {s}: {out[:200]!r}")
        etag = next((v for k, v in h if k.lower() == "etag"), "")
        return href, etag

    def delete(self, coll: str, href: str) -> bool:
        if "/" in href or href.startswith("."):
            return False
        s, _, _ = self.dav.call("DELETE", f"/{self.user}/{coll}/{href}", self.user)
        return s in (200, 204)


def folder_id(imap_name: str) -> str:
    return "m" + hashlib.sha1(imap_name.encode("utf-8")).hexdigest()[:12]


def fmap_renamed(db, username: str, pairs: List[Tuple[str, str]]) -> None:
    """📂 2.68: folders were renamed or moved outside ActiveSync (N8M) – ``pairs`` (old IMAP name, new IMAP name) for the
    folder and each of its sub-folders. They keep their server ids, so phones see a renamed folder, not a deleted and a new one."""
    key = f"eas.fmap.{username}"
    try:
        m = json.loads(db.kv_get(key) or "{}")
    except ValueError:
        m = {}
    for old, new in pairs:
        m[new] = m.pop(old, None) or folder_id(old)
    db.kv_set(key, json.dumps(m))


def sid_of(href: str) -> str:
    return "i" + hashlib.sha1(href.encode("utf-8")).hexdigest()[:20]


def _parse_cached(href: str, etag: str, text: str, kind: str):
    import vobject
    k = (href, etag + kind)
    if etag and k in _PARSED:
        return _PARSED[k]
    try:
        v = list(vobject.readComponents(text, ignoreUnreadable=True))
        obj = v[0] if v else None
    except Exception:  # noqa: BLE001
        obj = None
    if len(_PARSED) > 5000:
        _PARSED.clear()
    if etag:
        _PARSED[k] = obj
    return obj


# ---------------------------------------------------------------- the account of a request
@dataclass
class Account:
    username: str
    address: str
    name: str
    addresses: List[str]
    mail: Callable[[], Any]                                  # → context manager yielding ImapMail
    pim: Optional[DavPim] = None
    deliver: Optional[Callable[[EmailMessage, List[str], bool, str], None]] = None   # (msg, rcpts, save in Sent, from)
    gal: Callable[[str], List[Dict[str, str]]] = lambda q: []
    zone: str = "Europe/Berlin"
    extra: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- helpers: text
def _s(v: Any) -> str:
    try:
        return str(v or "")
    except Exception:  # noqa: BLE001
        return ""


def _hdr(msg, k: str) -> str:
    try:
        return re.sub(r"[\r\n]+\s*", " ", _s(msg.get(k)))
    except Exception:  # noqa: BLE001
        return ""


def _text_of(msg) -> Tuple[str, str]:
    """(plain text, html) of a message."""
    text, doc = "", ""
    try:
        p = msg.get_body(preferencelist=("plain",))
        if p is not None:
            text = p.get_content()
    except Exception:  # noqa: BLE001
        text = ""
    try:
        h = msg.get_body(preferencelist=("html",))
        if h is not None:
            doc = h.get_content()
    except Exception:  # noqa: BLE001
        doc = ""
    if not text and doc:
        from .webmail import _html_to_text
        text = _html_to_text(doc)
    return text, doc


def _cut(s: str, limit: Optional[int]) -> Tuple[str, bool]:
    b = s.encode("utf-8")
    if limit is None or len(b) <= limit:
        return s, False
    return b[:max(0, limit)].decode("utf-8", "ignore"), True


def _raw_str(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def global_obj_id(uid: str) -> str:
    if re.fullmatch(r"(?i)040000008200E00074C5B7101A82E008[0-9A-F]+", uid or ""):
        return base64.b64encode(bytes.fromhex(uid)).decode()
    data = b"vCal-Uid" + struct.pack("<I", 1) + uid.encode("utf-8") + b"\0"
    raw = bytes.fromhex("040000008200E00074C5B7101A82E008") + bytes(4 + 8 + 8) + struct.pack("<I", len(data)) + data
    return base64.b64encode(raw).decode()


def _esc(v: str) -> str:
    return str(v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str) -> str:
    from .dav import _fold as f
    return f(line)


def _unfold(text: str) -> List[str]:
    out: List[str] = []
    for ln in re.split(r"\r?\n", text):
        if ln[:1] in (" ", "\t") and out:
            out[-1] += ln[1:]
        elif ln:
            out.append(ln)
    return out


def _pname(line: str) -> str:
    return re.split(r"[;:]", line, maxsplit=1)[0].upper()


# ---------------------------------------------------------------- options of a collection
def parse_options(c: Optional[Node]) -> Dict[str, Any]:
    o: Dict[str, Any] = {"filter": 0, "prefs": [], "mime": 0}
    if c is None:
        return o
    o["filter"] = int(c.get("FilterType") or 0) if (c.get("FilterType") or "0").isdigit() else 0
    o["mime"] = int(c.get("MIMESupport") or 0) if (c.get("MIMESupport") or "0").isdigit() else 0
    for bp in c.findall("AirSyncBase:BodyPreference"):
        try:
            o["prefs"].append({"type": int(bp.get("Type") or 1), "size": int(bp.get("TruncationSize")) if bp.get("TruncationSize") else None,
                               "all": bp.get("AllOrNone") == "1", "preview": int(bp.get("Preview") or 0)})
        except ValueError:
            continue
    if c.get("MIMETruncation"):
        o["mimetrunc"] = c.get("MIMETruncation")
    return o


def _body(o: Dict[str, Any], text: str, doc: str, raw: Optional[bytes] = None, tag: str = "AirSyncBase:Body") -> Node:
    prefs = o.get("prefs") or [{"type": 1, "size": None, "all": False, "preview": 0}]
    types = [p["type"] for p in prefs]
    if raw is not None and 4 in types:
        pref, typ, data = prefs[types.index(4)], 4, _raw_str(raw)
    elif 2 in types:
        pref, typ = prefs[types.index(2)], 2
        data = doc or ("<html><body><pre>" + _html.escape(text) + "</pre></body></html>" if text else "")
    else:
        pref, typ, data = prefs[types.index(1)] if 1 in types else prefs[0], 1, text
    full = len(data.encode("utf-8"))
    cut, trunc = _cut(data, pref.get("size"))
    b = Node(tag)
    b.add("AirSyncBase:Type", typ)
    b.add("AirSyncBase:EstimatedDataSize", full)
    if trunc:
        b.add("AirSyncBase:Truncated", "1")
    if not (trunc and pref.get("all")):
        b.add("AirSyncBase:Data", cut)
    if pref.get("preview"):
        b.add("AirSyncBase:Preview", re.sub(r"\s+", " ", text)[:min(255, pref["preview"])])
    return b


# ---------------------------------------------------------------- mail → ApplicationData
def _addr_list(v: str) -> str:
    return ", ".join(formataddr((n, a)) if n else a for n, a in getaddresses([v]) if a)


def mail_data(raw: bytes, flags: str, idate: Optional[float], o: Dict[str, Any], fid: str, uid: str,
              zone: str = "Europe/Berlin", parent: str = "AirSync:ApplicationData") -> Node:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    d = Node(parent)
    for k, tag in (("To", "To"), ("Cc", "Cc"), ("From", "From")):
        v = _addr_list(_hdr(msg, k))
        if v or k == "To":
            d.add(f"Email:{tag}", v)
    subj = _hdr(msg, "Subject")
    d.add("Email:Subject", subj)
    if _hdr(msg, "Reply-To"):
        d.add("Email:ReplyTo", _addr_list(_hdr(msg, "Reply-To")))
    ts = idate
    if ts is None:
        try:
            ts = parsedate_to_datetime(_hdr(msg, "Date")).timestamp()
        except Exception:  # noqa: BLE001
            ts = time.time()
    d.add("Email:DateReceived", TZ.eas_long(dt.datetime.fromtimestamp(ts, TZ.UTC)))
    d.add("Email:DisplayTo", "; ".join(n or a for n, a in getaddresses([_hdr(msg, "To")]) if a or n))
    d.add("Email:ThreadTopic", re.sub(r"^((re|aw|wg|fwd?)\s*:\s*)+", "", subj, flags=re.I))
    pri = (_hdr(msg, "Importance") + " " + _hdr(msg, "X-Priority")).lower()
    d.add("Email:Importance", 2 if ("high" in pri or re.search(r"\b[12]\b", pri)) else 0 if ("low" in pri or re.search(r"\b[45]\b", pri)) else 1)
    d.add("Email:Read", 1 if "\\Seen" in flags else 0)
    atts = Node("AirSyncBase:Attachments")
    invite = None
    for i, part in enumerate(msg.walk()):
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        if invite is None and ctype in ("text/calendar", "application/ics"):
            try:
                from . import dav
                invite = dav.parse_invite((part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace"))
            except Exception:  # noqa: BLE001
                invite = None
        fn = part.get_filename()
        disp = part.get_content_disposition()
        cid = _s(part.get("Content-ID")).strip("<> ")
        if fn or disp == "attachment" or (cid and part.get_content_maintype() == "image"):
            payload = part.get_payload(decode=True) or b""
            a = atts.add("AirSyncBase:Attachment")
            a.add("AirSyncBase:DisplayName", _s(fn) or f"part-{i}")
            a.add("AirSyncBase:FileReference", f"{fid}:{uid}:{i}")
            a.add("AirSyncBase:Method", 1)
            a.add("AirSyncBase:EstimatedDataSize", len(payload))
            if cid:
                a.add("AirSyncBase:ContentId", cid)
            if disp == "inline" or (cid and not fn):
                a.add("AirSyncBase:IsInline", 1)
    if atts.children:
        d.children.append(atts)
    text, doc = _text_of(msg)
    d.children.append(_body(o, text, doc, raw))
    method = (invite or {}).get("method", "")
    cls = "IPM.Note"
    if invite and method == "REQUEST":
        cls = "IPM.Schedule.Meeting.Request"
    elif invite and method == "CANCEL":
        cls = "IPM.Schedule.Meeting.Canceled"
    elif invite and method == "REPLY":
        ps = next((a.get("partstat") for a in invite["event"].get("attendees") or []), "")
        cls = {"ACCEPTED": "IPM.Schedule.Meeting.Resp.Pos", "DECLINED": "IPM.Schedule.Meeting.Resp.Neg"}.get(ps, "IPM.Schedule.Meeting.Resp.Tent")
    d.add("Email:MessageClass", cls)
    if invite and method in ("REQUEST", "CANCEL"):
        d.children.append(_meeting_request(invite["event"], zone))
    d.add("Email:InternetCPID", 65001)
    fl = d.add("Email:Flag")
    if "\\Flagged" in flags:
        fl.add("Email:FlagStatus", 2)
        fl.add("Email:FlagType", "for Follow Up")
    d.add("Email:ContentClass", "urn:content-classes:message")
    d.add("AirSyncBase:NativeBodyType", 2 if doc else 1)
    if invite and method in ("REQUEST", "CANCEL"):
        d.add("Email2:MeetingMessageType", 1)
    return d


def _meeting_request(ev: Dict[str, Any], zone: str) -> Node:
    m = Node("Email:MeetingRequest")
    allday = bool(ev.get("allday"))

    def t(v):
        if allday:
            return TZ.eas_long(TZ.local_midnight(dt.date.fromisoformat(v[:10]), zone))
        return TZ.eas_long(dt.datetime.fromisoformat(v))
    m.add("Email:AllDayEvent", 1 if allday else 0)
    m.add("Email:StartTime", t(ev["start"]))
    m.add("Email:DTStamp", TZ.eas_long(dt.datetime.now(TZ.UTC)))
    m.add("Email:EndTime", t(ev["end"]))
    m.add("Email:InstanceType", 0)
    if ev.get("location"):
        m.add("Email:Location", ev["location"])
    org = ev.get("organizer") or {}
    if org.get("email"):
        m.add("Email:Organizer", formataddr((org.get("name") or "", org["email"])))
    if ev.get("reminder"):
        m.add("Email:Reminder", int(ev["reminder"]) * 60)
    m.add("Email:ResponseRequested", 1)
    m.add("Email:Sensitivity", 0)
    m.add("Email:BusyStatus", 2)
    m.add("Email:TimeZone", TZ.blob(zone))
    m.add("Email:GlobalObjId", global_obj_id(ev.get("uid") or ""))
    return m


# ---------------------------------------------------------------- calendar ↔ ApplicationData
def _rrule_dict(s: str) -> Dict[str, str]:
    return {k.upper(): v for k, _, v in (p.partition("=") for p in str(s).split(";")) if k}


def _byday(v: str) -> Tuple[int, int]:
    """'MO,WE' → (mask, 0); '2TU' / '-1FR' → (mask, week)."""
    mask, week = 0, 0
    for d in v.split(","):
        m = re.fullmatch(r"([+-]?\d*)([A-Z]{2})", d.strip().upper())
        if not m or m.group(2) not in DOW:
            continue
        mask |= 1 << DOW.index(m.group(2))
        if m.group(1):
            n = int(m.group(1))
            week = 5 if n < 0 else min(n, 5)
    return mask, week


def _recurrence_out(rr: Dict[str, str], start, allday: bool, zone: str, tag: str = "Calendar") -> Optional[Node]:
    freq = rr.get("FREQ", "")
    r = Node(f"{tag}:Recurrence")
    sd = start if isinstance(start, dt.date) and not isinstance(start, dt.datetime) else start.date()
    mask, week = _byday(rr.get("BYDAY", ""))
    if rr.get("BYSETPOS") and mask:
        week = 5 if rr["BYSETPOS"].startswith("-") else min(int(rr["BYSETPOS"] or 1), 5)
    if freq == "DAILY":
        typ = 1 if mask else 0
    elif freq == "WEEKLY":
        typ, mask = 1, mask or 1 << ((sd.weekday() + 1) % 7)
    elif freq == "MONTHLY":
        typ = 3 if mask and week else 2
    elif freq == "YEARLY":
        typ = 6 if mask and week else 5
    else:
        return None
    r.add(f"{tag}:Type", typ)
    if rr.get("COUNT"):
        r.add(f"{tag}:Occurrences", rr["COUNT"])
    r.add(f"{tag}:Interval", rr.get("INTERVAL", "1"))
    if typ in (3, 6):
        r.add(f"{tag}:WeekOfMonth", week)
    if typ in (1, 3, 6):
        r.add(f"{tag}:DayOfWeek", mask)
    if typ in (5, 6):
        r.add(f"{tag}:MonthOfYear", rr.get("BYMONTH", str(sd.month)).split(",")[0])
    if rr.get("UNTIL"):
        u = TZ.parse_time(rr["UNTIL"]) if "T" in rr["UNTIL"] else None
        if u is None:
            try:
                day = dt.datetime.strptime(rr["UNTIL"][:8], "%Y%m%d").date()
                u = TZ.local_midnight(day, zone) + dt.timedelta(hours=23, minutes=59)
            except ValueError:
                u = None
        if u:
            r.add(f"{tag}:Until", TZ.eas_compact(u))
    if typ in (2, 5):
        r.add(f"{tag}:DayOfMonth", rr.get("BYMONTHDAY", str(sd.day)).split(",")[0])
    return r


def _recurrence_in(r: Node, allday: bool) -> str:
    typ = r.get("Type")
    parts = []
    mask = int(r.get("DayOfWeek") or 0) if (r.get("DayOfWeek") or "0").isdigit() else 0
    days = ",".join(DOW[i] for i in range(7) if mask & (1 << i))
    week = int(r.get("WeekOfMonth") or 0) if (r.get("WeekOfMonth") or "0").isdigit() else 0
    nth = "-1" if week == 5 else str(week or 1)
    if typ == "0":
        parts.append("FREQ=DAILY")
        if days:
            parts = ["FREQ=WEEKLY", f"BYDAY={days}"]
    elif typ == "1":
        parts += ["FREQ=WEEKLY"] + ([f"BYDAY={days}"] if days else [])
    elif typ == "2":
        parts += ["FREQ=MONTHLY"] + ([f"BYMONTHDAY={int(r.get('DayOfMonth'))}"] if r.get("DayOfMonth", "").isdigit() else [])
    elif typ == "3":
        parts += ["FREQ=MONTHLY"] + ([f"BYDAY={nth}{days.split(',')[0]}"] if days else [])
    elif typ == "5":
        parts.append("FREQ=YEARLY")
        if r.get("MonthOfYear", "").isdigit():
            parts.append(f"BYMONTH={int(r.get('MonthOfYear'))}")
        if r.get("DayOfMonth", "").isdigit():
            parts.append(f"BYMONTHDAY={int(r.get('DayOfMonth'))}")
    elif typ == "6":
        parts.append("FREQ=YEARLY")
        if r.get("MonthOfYear", "").isdigit():
            parts.append(f"BYMONTH={int(r.get('MonthOfYear'))}")
        if days:
            parts.append(f"BYDAY={nth}{days.split(',')[0]}")
    else:
        return ""
    if r.get("Interval", "").isdigit() and int(r.get("Interval")) > 1:
        parts.append(f"INTERVAL={int(r.get('Interval'))}")
    if r.get("Occurrences", "").isdigit():
        parts.append(f"COUNT={int(r.get('Occurrences'))}")
    elif r.get("Until"):
        u = TZ.parse_time(r.get("Until"))
        if u:
            parts.append("UNTIL=" + (u.strftime("%Y%m%d") if allday else TZ.eas_compact(u)))
    return "RRULE:" + ";".join(parts)


def _aware(v, zone: str) -> dt.datetime:
    if isinstance(v, dt.datetime):
        if v.tzinfo:
            return v
        try:
            from zoneinfo import ZoneInfo
            return v.replace(tzinfo=ZoneInfo(zone))
        except Exception:  # noqa: BLE001
            return v.replace(tzinfo=TZ.UTC)
    return TZ.local_midnight(v, zone)


def _addr(v: str) -> str:
    return re.sub(r"(?i)^mailto:", "", str(v or "")).strip()


def cal_span(obj, zone: str) -> Tuple[Optional[dt.datetime], Optional[dt.datetime], bool]:
    """(start, end, recurring) of the master event – for the sync window."""
    try:
        ev = next((c for c in obj.getChildren() if c.name == "VEVENT" and not hasattr(c, "recurrence_id")), None)
        if ev is None:
            return None, None, False
        s = _aware(ev.dtstart.value, zone)
        e = _aware(ev.dtend.value, zone) if hasattr(ev, "dtend") else s + dt.timedelta(days=1)
        return s, e, hasattr(ev, "rrule")
    except Exception:  # noqa: BLE001
        return None, None, False


def cal_data(obj, o: Dict[str, Any], me: List[str], zone: str, parent: str = "AirSync:ApplicationData") -> Node:
    evs = [c for c in obj.getChildren() if c.name == "VEVENT"]
    if not evs:
        raise EASError("no event")
    ev = next((c for c in evs if not hasattr(c, "recurrence_id")), evs[0])
    start = ev.dtstart.value
    allday = not isinstance(start, dt.datetime)
    if hasattr(ev, "dtend"):
        end = ev.dtend.value
    elif hasattr(ev, "duration"):
        end = start + ev.duration.value
    else:
        end = start + (dt.timedelta(days=1) if allday else dt.timedelta(hours=1))
    d = Node(parent)
    d.add("Calendar:TimeZone", TZ.blob(zone))
    d.add("Calendar:AllDayEvent", 1 if allday else 0)
    desc = _s(ev.description.value) if hasattr(ev, "description") else ""
    if desc:
        d.children.append(_body({"prefs": [p for p in o.get("prefs", []) if p["type"] in (1, 2)] or [{"type": 1, "size": None, "all": False, "preview": 0}]},
                                desc, ""))
    transp = _s(ev.transp.value).upper() if hasattr(ev, "transp") else ""
    d.add("Calendar:BusyStatus", 0 if transp == "TRANSPARENT" else 2)
    org = ev.organizer if hasattr(ev, "organizer") else None
    org_mail = _addr(org.value) if org is not None else ""
    if org is not None:
        d.add("Calendar:OrganizerName", _s(org.params.get("CN", [""])[0]) or org_mail)
        d.add("Calendar:OrganizerEmail", org_mail)
    stamp = ev.dtstamp.value if hasattr(ev, "dtstamp") and isinstance(ev.dtstamp.value, dt.datetime) else dt.datetime.now(TZ.UTC)
    d.add("Calendar:DtStamp", TZ.eas_compact(_aware(stamp, "UTC")))
    d.add("Calendar:EndTime", TZ.eas_compact(_aware(end, zone)))
    if hasattr(ev, "location") and _s(ev.location.value):
        d.add("Calendar:Location", _s(ev.location.value))
    for al in ev.contents.get("valarm", []):
        tr = al.trigger.value if hasattr(al, "trigger") else None
        if isinstance(tr, dt.timedelta):
            d.add("Calendar:Reminder", max(0, int(-tr.total_seconds() // 60)))
            break
    cls = _s(ev.contents["class"][0].value).upper() if "class" in ev.contents else ""
    d.add("Calendar:Sensitivity", {"PRIVATE": 2, "CONFIDENTIAL": 3}.get(cls, 0))
    d.add("Calendar:Subject", _s(ev.summary.value) if hasattr(ev, "summary") else "")
    d.add("Calendar:StartTime", TZ.eas_compact(_aware(start, zone)))
    d.add("Calendar:UID", _s(ev.uid.value) if hasattr(ev, "uid") else "")
    atts = ev.contents.get("attendee", [])
    mine = {a.lower() for a in me}
    cancelled = hasattr(ev, "status") and _s(ev.status.value).upper() == "CANCELLED"
    organizer_me = not org_mail or org_mail.lower() in mine
    status = 0 if not atts else (1 if organizer_me else 3)
    if cancelled and atts:
        status += 4
    d.add("Calendar:MeetingStatus", status)
    my_ps = ""
    if atts:
        an = d.add("Calendar:Attendees")
        for a in atts[:200]:
            mail = _addr(a.value)
            if not mail:
                continue
            ps = _s(a.params.get("PARTSTAT", ["NEEDS-ACTION"])[0]).upper()
            if mail.lower() in mine:
                my_ps = ps
            x = an.add("Calendar:Attendee")
            x.add("Calendar:Email", mail)
            x.add("Calendar:Name", _s(a.params.get("CN", [""])[0]) or mail)
            x.add("Calendar:AttendeeStatus", {"TENTATIVE": 2, "ACCEPTED": 3, "DECLINED": 4}.get(ps, 5))
            x.add("Calendar:AttendeeType", 2 if _s(a.params.get("ROLE", [""])[0]).upper() == "OPT-PARTICIPANT" else 1)
    cats = [c for x in ev.contents.get("categories", []) for c in (x.value if isinstance(x.value, list) else [x.value]) if c]
    if cats:
        cn = d.add("Calendar:Categories")
        for c in cats[:50]:
            cn.add("Calendar:Category", c)
    if hasattr(ev, "rrule"):
        r = _recurrence_out(_rrule_dict(ev.rrule.value), start, allday, zone)
        if r is not None:
            d.children.append(r)
    exc = Node("Calendar:Exceptions")
    for x in ev.contents.get("exdate", []):
        for v in (x.value if isinstance(x.value, list) else [x.value]):
            e = exc.add("Calendar:Exception")
            e.add("Calendar:Deleted", 1)
            e.add("Calendar:ExceptionStartTime", TZ.eas_compact(_aware(v, zone)))
    for ov in evs:
        if ov is ev or not hasattr(ov, "recurrence_id"):
            continue
        try:
            e = exc.add("Calendar:Exception")
            e.add("Calendar:ExceptionStartTime", TZ.eas_compact(_aware(ov.recurrence_id.value, zone)))
            if hasattr(ov, "summary"):
                e.add("Calendar:Subject", _s(ov.summary.value))
            e.add("Calendar:StartTime", TZ.eas_compact(_aware(ov.dtstart.value, zone)))
            if hasattr(ov, "dtend"):
                e.add("Calendar:EndTime", TZ.eas_compact(_aware(ov.dtend.value, zone)))
            if hasattr(ov, "location"):
                e.add("Calendar:Location", _s(ov.location.value))
        except Exception:  # noqa: BLE001
            continue
    if exc.children:
        d.children.append(exc)
    if status in (3, 7):
        d.add("Calendar:ResponseRequested", 1)
        d.add("Calendar:ResponseType", {"TENTATIVE": 2, "ACCEPTED": 3, "DECLINED": 4}.get(my_ps, 5))
    elif status in (1, 5):
        d.add("Calendar:ResponseType", 1)
    return d


CAL_MANAGED = {"DTSTART", "DTEND", "DURATION", "SUMMARY", "LOCATION", "TRANSP", "CLASS", "RRULE", "EXDATE", "CATEGORIES",
               "DTSTAMP", "SEQUENCE", "LAST-MODIFIED"}


def cal_text(app: Node, old: Optional[str], me: Tuple[str, str], zone: str) -> Tuple[str, str]:
    """ApplicationData of a device → VCALENDAR text (merged into the old one: unknown properties stay). Returns (text, uid)."""
    tzb = TZ.BlobTZ(app.get("TimeZone"))
    allday = app.get("AllDayEvent") == "1"
    st = TZ.parse_time(app.get("StartTime"))
    en = TZ.parse_time(app.get("EndTime")) or (st + dt.timedelta(hours=1) if st else None)
    if st is None:
        raise EASError("no start")
    times = _cal_times(allday, st, en, tzb)
    now = TZ.eas_compact(dt.datetime.now(TZ.UTC))
    seq = 0
    if old:
        m = re.search(r"(?m)^SEQUENCE:(\d+)", old)
        seq = int(m.group(1)) + 1 if m else 1
    lines = times + [f"SUMMARY:{_esc(app.get('Subject'))}", f"DTSTAMP:{now}", f"LAST-MODIFIED:{now}", f"SEQUENCE:{seq}"]
    if app.get("Location"):
        lines.append(f"LOCATION:{_esc(app.get('Location'))}")
    if app.get("BusyStatus") == "0":
        lines.append("TRANSP:TRANSPARENT")
    sens = app.get("Sensitivity")
    if sens in ("2", "3"):
        lines.append("CLASS:" + ("PRIVATE" if sens == "2" else "CONFIDENTIAL"))
    rec = app.find("Calendar:Recurrence")
    if rec is not None:
        rr = _recurrence_in(rec, allday)
        if rr:
            lines.append(rr)
    exc = app.find("Calendar:Exceptions")
    changed: List[Node] = []
    if exc is not None:
        for e in exc.findall("Calendar:Exception"):
            t = TZ.parse_time(e.get("ExceptionStartTime"))
            if not t:
                continue
            if e.get("Deleted") == "1":
                lines.append(f"EXDATE;VALUE=DATE:{tzb.local_date(t):%Y%m%d}" if allday else f"EXDATE:{TZ.eas_compact(t)}")
            else:
                changed.append(e)
    cats = app.find("Calendar:Categories")
    if cats is not None and cats.children:
        lines.append("CATEGORIES:" + ",".join(_esc(c.text or "") for c in cats.children if c.text))
    managed = set(CAL_MANAGED)
    body = app.find("AirSyncBase:Body")
    if body is not None or app.find("Calendar:Body") is not None:
        managed.add("DESCRIPTION")
        text = body.get("Data") if body is not None else app.get("Calendar:Body")
        if body is not None and body.get("Type") == "2":
            from .webmail import _html_to_text
            text = _html_to_text(text)
        if text.strip():
            lines.append(f"DESCRIPTION:{_esc(text[:20000])}")
    atts = app.find("Calendar:Attendees")
    if atts is not None:
        managed |= {"ATTENDEE", "ORGANIZER"}
        oldps = {m.group(2).lower(): m.group(1) for m in re.finditer(r"PARTSTAT=([A-Z-]+)[^\n]*?:mailto:([^\s]+)", old or "", re.I)}
        att_lines = []
        for a in atts.findall("Calendar:Attendee"):
            mail = a.get("Email").strip()
            if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", mail):
                continue
            ps = {"2": "TENTATIVE", "3": "ACCEPTED", "4": "DECLINED"}.get(a.get("AttendeeStatus"), oldps.get(mail.lower(), "NEEDS-ACTION"))
            role = "OPT-PARTICIPANT" if a.get("AttendeeType") == "2" else "REQ-PARTICIPANT"
            cn = f";CN={_esc(a.get('Name'))}" if a.get("Name") else ""
            att_lines.append(f"ATTENDEE{cn};ROLE={role};PARTSTAT={ps};RSVP=TRUE:mailto:{mail}")
        if att_lines:
            om = app.get("OrganizerEmail") or me[0]
            on = app.get("OrganizerName") or me[1]
            old_org = re.search(r"(?m)^(ORGANIZER[^\r\n]*)", old or "")
            lines.append(old_org.group(1) if old_org and not app.get("OrganizerEmail") else f"ORGANIZER;CN={_esc(on)}:mailto:{om}")
            lines += att_lines
    rem = app.get("Reminder")
    alarm = []
    if rem.isdigit():
        alarm = ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(app.get('Subject'))}", f"TRIGGER:-PT{int(rem)}M", "END:VALARM"]
    uid = ""
    if old:
        m = re.search(r"(?m)^UID:(.+?)\r?$", old)
        uid = m.group(1).strip() if m else ""
    uid = uid or app.get("UID") or f"{uuid.uuid4()}@n8mail"
    from .dav import PRODID
    if not old:
        out = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "BEGIN:VEVENT", f"UID:{uid}"]
        out += lines + alarm + ["END:VEVENT"]
        if rec is not None:
            master = {"allday": allday, "start": st, "end": en, "lines": lines, "alarm": alarm}
            for e in changed:
                out += _cal_override(e, None, uid, master, tzb, seq)
        out.append("END:VCALENDAR")
        return "\r\n".join(_fold(x) for x in out) + "\r\n", uid
    text = _merge(old, "VEVENT", managed, lines, alarm, master_only=True)
    if rec is None or exc is not None:
        # The phone sends the whole list of exceptions (or the event is no series any more): it replaces the old overrides.
        text, olds = _split_overrides(text, zone)
        blocks: List[str] = []
        if rec is not None:
            master = {"allday": allday, "start": st, "end": en, "lines": lines, "alarm": alarm}
            for e in changed:
                key = _rid_key_eas(TZ.parse_time(e.get("ExceptionStartTime")), allday, tzb)
                blocks += _cal_override(e, olds.get(key), uid, master, tzb, seq)
        if blocks:
            src = _unfold(text)
            end = max(i for i, x in enumerate(src) if x.upper() == "END:VCALENDAR")
            text = "\r\n".join(_fold(x) for x in src[:end] + blocks + src[end:]) + "\r\n"
    return text, uid


def _cal_times(allday: bool, st: dt.datetime, en: dt.datetime, tzb) -> List[str]:
    if allday:
        sd, ed = tzb.local_date(st), tzb.local_date(en)
        if ed <= sd:
            ed = sd + dt.timedelta(days=1)
        return [f"DTSTART;VALUE=DATE:{sd:%Y%m%d}", f"DTEND;VALUE=DATE:{ed:%Y%m%d}"]
    if en <= st:
        en = st + dt.timedelta(minutes=30)
    return [f"DTSTART:{TZ.eas_compact(st)}", f"DTEND:{TZ.eas_compact(en)}"]


def _rid_key_eas(t: Optional[dt.datetime], allday: bool, tzb) -> str:
    """The key of an occurrence (its original start) as the phone names it in ExceptionStartTime."""
    if t is None:
        return ""
    return tzb.local_date(t).strftime("%Y%m%d") if allday else TZ.eas_compact(t)


def _rid_key_ics(line: str, zone: str) -> str:
    """The same key from a RECURRENCE-ID line of the stored iCalendar (UTC, TZID or floating; date for all-day)."""
    head, _, val = line.rpartition(":")
    val = val.strip()
    if re.fullmatch(r"\d{8}", val):
        return val
    try:
        t = dt.datetime.strptime(val.rstrip("Zz"), "%Y%m%dT%H%M%S")
    except ValueError:
        return ""
    if val[-1:] in ("Z", "z"):
        return TZ.eas_compact(t.replace(tzinfo=TZ.UTC))
    m = re.search(r"(?i);TZID=\"?([^\";:]+)", head)
    return TZ.eas_compact(_aware(t, m.group(1) if m and _zone_ok(m.group(1)) else zone))


def _zone_ok(name: str) -> bool:
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return True
    except Exception:  # noqa: BLE001
        return False


def _split_overrides(text: str, zone: str) -> Tuple[str, Dict[str, List[str]]]:
    """Take the overrides (VEVENT with RECURRENCE-ID) out of <text>. Returns (rest, {occurrence key: unfolded lines})."""
    out: List[str] = []
    olds: Dict[str, List[str]] = {}
    buf: Optional[List[str]] = None
    depth = 0
    for ln in _unfold(text):
        up = ln.upper()
        if buf is None:
            if up == "BEGIN:VEVENT":
                buf, depth = [ln], 0
            else:
                out.append(ln)
            continue
        buf.append(ln)
        if up.startswith("BEGIN:"):
            depth += 1
        elif up.startswith("END:"):
            if depth:
                depth -= 1
                continue
            rid = next((x for x in buf[1:] if _pname(x) == "RECURRENCE-ID"), None)
            if rid is None:
                out += buf
            else:
                olds[_rid_key_ics(rid, zone)] = buf
            buf = None
    return "\r\n".join(_fold(x) for x in out) + "\r\n", olds


# Properties of a changed occurrence that come from the phone; everything else of an old override (attendees, X-…) stays.
OVR_MANAGED = {"DTSTART", "DTEND", "DURATION", "SUMMARY", "LOCATION", "TRANSP", "CLASS", "CATEGORIES", "DESCRIPTION",
               "DTSTAMP", "SEQUENCE", "LAST-MODIFIED", "RECURRENCE-ID", "UID", "RRULE", "RDATE", "EXDATE"}


def _cal_override(e: Node, old: Optional[List[str]], uid: str, master: Dict[str, Any], tzb, seq: int) -> List[str]:
    """One changed occurrence of a series from the phone (Calendar:Exception) → a VEVENT with RECURRENCE-ID.
    Fields the phone leaves out are taken from the series, like Exchange does."""
    orig = TZ.parse_time(e.get("ExceptionStartTime"))
    if orig is None:
        return []
    m_allday = master["allday"]
    rid = f"RECURRENCE-ID;VALUE=DATE:{tzb.local_date(orig):%Y%m%d}" if m_allday else f"RECURRENCE-ID:{TZ.eas_compact(orig)}"
    allday = (e.get("AllDayEvent") == "1") if e.find("Calendar:AllDayEvent") is not None else m_allday
    st = TZ.parse_time(e.get("StartTime")) or orig
    en = TZ.parse_time(e.get("EndTime")) or (st + max(master["end"] - master["start"], dt.timedelta(0)))
    inherit = {"SUMMARY", "LOCATION", "TRANSP", "CLASS", "CATEGORIES", "DESCRIPTION"}
    props: Dict[str, List[str]] = {}
    for ln in master["lines"]:
        if _pname(ln) in inherit:
            props.setdefault(_pname(ln), []).append(ln)
    if e.find("Calendar:Subject") is not None:
        props["SUMMARY"] = [f"SUMMARY:{_esc(e.get('Subject'))}"]
    if e.find("Calendar:Location") is not None:
        props["LOCATION"] = [f"LOCATION:{_esc(e.get('Location'))}"] if e.get("Location") else []
    if e.find("Calendar:BusyStatus") is not None:
        props["TRANSP"] = ["TRANSP:TRANSPARENT"] if e.get("BusyStatus") == "0" else []
    if e.find("Calendar:Sensitivity") is not None:
        sens = e.get("Sensitivity")
        props["CLASS"] = ["CLASS:" + ("PRIVATE" if sens == "2" else "CONFIDENTIAL")] if sens in ("2", "3") else []
    cats = e.find("Calendar:Categories")
    if cats is not None:
        props["CATEGORIES"] = ["CATEGORIES:" + ",".join(_esc(c.text or "") for c in cats.children if c.text)] if cats.children else []
    body = e.find("AirSyncBase:Body")
    if body is not None or e.find("Calendar:Body") is not None:
        text = body.get("Data") if body is not None else e.get("Calendar:Body")
        if body is not None and body.get("Type") == "2":
            from .webmail import _html_to_text
            text = _html_to_text(text)
        props["DESCRIPTION"] = [f"DESCRIPTION:{_esc(text[:20000])}"] if text.strip() else []
    alarm = master["alarm"]
    if e.find("Calendar:Reminder") is not None:
        rem = e.get("Reminder")
        alarm = ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(e.get('Subject') or 'Reminder')}", f"TRIGGER:-PT{int(rem)}M",
                 "END:VALARM"] if rem.isdigit() else []
    now = TZ.eas_compact(dt.datetime.now(TZ.UTC))
    kept: List[str] = []
    if old:
        skip = 0
        for ln in old[1:-1]:
            up = ln.upper()
            if skip:
                skip += 1 if up.startswith("BEGIN:") else -1 if up.startswith("END:") else 0
                continue
            if up == "BEGIN:VALARM":
                skip = 1
                continue
            if _pname(ln) not in OVR_MANAGED or up.startswith(("BEGIN:", "END:")):
                kept.append(ln)
    out = ["BEGIN:VEVENT", f"UID:{uid}", rid] + kept + _cal_times(allday, st, en, tzb)
    out += [f"DTSTAMP:{now}", f"LAST-MODIFIED:{now}", f"SEQUENCE:{seq}"]
    for k in ("SUMMARY", "LOCATION", "TRANSP", "CLASS", "CATEGORIES", "DESCRIPTION"):
        out += props.get(k, [])
    return out + alarm + ["END:VEVENT"]


def _merge(old: str, comp: str, managed: set, lines: List[str], nested: List[str], master_only: bool = False) -> str:
    """Replace the managed properties of the (master) component <comp> in <old>; nested blocks (VALARM) are replaced by <nested>."""
    src = _unfold(old)
    out: List[str] = []
    depth_comp = False
    done = False
    skip_nested = 0
    buf: List[str] = []
    is_override = False
    for ln in src:
        up = ln.upper()
        if not depth_comp:
            if up == f"BEGIN:{comp}" and not done:
                depth_comp, buf, is_override = True, [ln], False
                continue
            out.append(ln)
            continue
        # inside the component
        if skip_nested:
            if up.startswith("END:"):
                skip_nested -= 1
            elif up.startswith("BEGIN:"):
                skip_nested += 1
            continue
        if up.startswith("BEGIN:"):
            if up == "BEGIN:VALARM":
                skip_nested = 1
                continue
            buf.append(ln)
            continue
        if up == f"END:{comp}":
            if master_only and is_override:
                out += buf + [ln]
            else:
                kept = [x for x in buf if _pname(x) not in managed or x.upper().startswith("BEGIN:")]
                out += kept + lines + nested + [ln]
                done = True
            depth_comp = False
            continue
        if _pname(ln) == "RECURRENCE-ID":
            is_override = True
        buf.append(ln)
    return "\r\n".join(_fold(x) for x in out) + "\r\n"


# ---------------------------------------------------------------- contacts ↔ ApplicationData
_TEL_OUT = [("Contacts:MobilePhoneNumber", {"CELL"}), ("Contacts:BusinessFaxNumber", {"WORK", "FAX"}),
            ("Contacts:HomeFaxNumber", {"HOME", "FAX"}), ("Contacts:PagerNumber", {"PAGER"}), ("Contacts:CarPhoneNumber", {"CAR"}),
            ("Contacts:BusinessPhoneNumber", {"WORK"}), ("Contacts:Business2PhoneNumber", {"WORK"}),
            ("Contacts:HomePhoneNumber", {"HOME"}), ("Contacts:Home2PhoneNumber", {"HOME"}),
            ("Contacts2:CompanyMainPhone", {"MAIN"}), ("Contacts:RadioPhoneNumber", set())]
_TEL_IN = {"MobilePhoneNumber": "CELL", "BusinessFaxNumber": "WORK,FAX", "HomeFaxNumber": "HOME,FAX", "PagerNumber": "PAGER",
           "CarPhoneNumber": "CAR", "BusinessPhoneNumber": "WORK,VOICE", "Business2PhoneNumber": "WORK,VOICE",
           "HomePhoneNumber": "HOME,VOICE", "Home2PhoneNumber": "HOME,VOICE", "CompanyMainPhone": "WORK,MAIN",
           "RadioPhoneNumber": "VOICE", "AssistantPhoneNumber": "VOICE"}
_ADR = {"HOME": "Home", "WORK": "Business", "OTHER": "Other"}


def _types(p) -> set:
    out = set()
    for v in p.params.get("TYPE", []):
        out |= {x.strip().upper() for x in str(v).split(",") if x.strip()}
    return out


def card_data(c, o: Dict[str, Any], parent: str = "AirSync:ApplicationData") -> Node:
    d = Node(parent)
    n = c.n.value if hasattr(c, "n") else None
    fn = _s(c.fn.value) if hasattr(c, "fn") else ""
    if n is not None:
        for attr, tag in (("family", "LastName"), ("given", "FirstName"), ("additional", "MiddleName"), ("prefix", "Title"), ("suffix", "Suffix")):
            v = getattr(n, attr, "")
            v = " ".join(v) if isinstance(v, list) else _s(v)
            if v.strip():
                d.add(f"Contacts:{tag}", v.strip())
    if fn:
        d.add("Contacts:FileAs", fn)
    for i, e in enumerate([_s(x.value) for x in c.contents.get("email", []) if _s(x.value).strip()][:3]):
        d.add(f"Contacts:Email{i + 1}Address", e)
    used: set = set()
    tels = [(x, _types(x), _s(x.value)) for x in c.contents.get("tel", []) if _s(x.value).strip()]
    for tag, want in _TEL_OUT:
        for i, (x, ty, v) in enumerate(tels):
            if i in used:
                continue
            if (want and want <= ty and not ({"FAX"} & ty - want)) or (not want):
                if tag in ("Contacts:BusinessPhoneNumber", "Contacts:Business2PhoneNumber", "Contacts:HomePhoneNumber",
                           "Contacts:Home2PhoneNumber") and ({"FAX", "CELL", "PAGER"} & ty):
                    continue
                d.add(tag, v)
                used.add(i)
                break
    for a in c.contents.get("adr", []):
        ty = _types(a)
        key = next((k for k in ("WORK", "HOME", "OTHER") if k in ty), "HOME")
        pre = _ADR[key]
        if d.find(f"Contacts:{pre}Street") is not None or d.find(f"Contacts:{pre}City") is not None:
            continue
        v = a.value
        for attr, suf in (("street", "Street"), ("city", "City"), ("region", "State"), ("code", "PostalCode"), ("country", "Country")):
            x = getattr(v, attr, "")
            x = " ".join(x) if isinstance(x, list) else _s(x)
            if x.strip():
                d.add(f"Contacts:{pre}{suf}", x.strip())
    if hasattr(c, "org"):
        org = c.org.value if isinstance(c.org.value, list) else [c.org.value]
        if org and _s(org[0]):
            d.add("Contacts:CompanyName", _s(org[0]))
        if len(org) > 1 and _s(org[1]):
            d.add("Contacts:Department", _s(org[1]))
    if hasattr(c, "title") and _s(c.title.value):
        d.add("Contacts:JobTitle", _s(c.title.value))
    if hasattr(c, "bday"):
        m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", _s(c.bday.value))
        if m:
            d.add("Contacts:Birthday", f"{m.group(1)}-{m.group(2)}-{m.group(3)}T00:00:00.000Z")
    if hasattr(c, "url") and _s(c.url.value):
        d.add("Contacts:WebPage", _s(c.url.value))
    cats = [x for v in c.contents.get("categories", []) for x in (v.value if isinstance(v.value, list) else [v.value]) if x]
    if cats:
        cn = d.add("Contacts:Categories")
        for x in cats[:50]:
            cn.add("Contacts:Category", x)
    if hasattr(c, "photo"):
        v = c.photo.value
        if isinstance(v, bytes) and len(v) < 48_000:
            d.add("Contacts:Picture", base64.b64encode(v).decode())
    note = _s(c.note.value) if hasattr(c, "note") else ""
    if note:
        d.children.append(_body({"prefs": [p for p in o.get("prefs", []) if p["type"] == 1] or [{"type": 1, "size": None, "all": False, "preview": 0}]}, note, ""))
    if hasattr(c, "nickname") and _s(c.nickname.value):
        d.add("Contacts2:NickName", _s(c.nickname.value))
    return d


CARD_MANAGED = {"N", "FN", "EMAIL", "TEL", "ADR", "ORG", "TITLE", "BDAY", "URL", "CATEGORIES", "NICKNAME", "REV"}


def card_text_eas(app: Node, old: Optional[str]) -> str:
    g = lambda k: app.get(k).strip()  # noqa: E731
    first, last, middle = g("FirstName"), g("LastName"), g("MiddleName")
    fn = " ".join(x for x in (g("Title"), first, middle, last, g("Suffix")) if x) or g("FileAs") or g("CompanyName") or g("Email1Address") or "?"
    lines = [f"FN:{_esc(fn)}", f"N:{_esc(last)};{_esc(first)};{_esc(middle)};{_esc(g('Title'))};{_esc(g('Suffix'))}"]
    for i in (1, 2, 3):
        e = g(f"Email{i}Address")
        m = re.search(r"<([^>]+)>", e)
        e = (m.group(1) if m else e).strip().strip('"')
        if e:
            lines.append(f"EMAIL;TYPE=INTERNET:{e}")
    for tag, ty in _TEL_IN.items():
        v = g(tag)
        if v:
            lines.append(f"TEL;TYPE={ty}:{_esc(v)}")
    for ty, pre in _ADR.items():
        parts = [g(f"{pre}{s}") for s in ("Street", "City", "State", "PostalCode", "Country")]
        if any(parts):
            st, city, state, code, country = (_esc(x) for x in parts)
            lines.append(f"ADR;TYPE={ty}:;;{st};{city};{state};{code};{country}")
    if g("CompanyName") or g("Department"):
        lines.append(f"ORG:{_esc(g('CompanyName'))}" + (f";{_esc(g('Department'))}" if g("Department") else ""))
    if g("JobTitle"):
        lines.append(f"TITLE:{_esc(g('JobTitle'))}")
    b = TZ.parse_time(g("Birthday"))
    if b:
        lines.append(f"BDAY:{(b + dt.timedelta(hours=12)).date().isoformat()}")
    if g("WebPage"):
        lines.append(f"URL:{g('WebPage')}")
    cats = app.find("Contacts:Categories")
    if cats is not None and cats.children:
        lines.append("CATEGORIES:" + ",".join(_esc(c.text or "") for c in cats.children if c.text))
    if g("NickName"):
        lines.append(f"NICKNAME:{_esc(g('NickName'))}")
    lines.append(f"REV:{TZ.eas_compact(dt.datetime.now(TZ.UTC))}")
    managed = set(CARD_MANAGED)
    body = app.find("AirSyncBase:Body")
    if body is not None:
        managed.add("NOTE")
        if body.get("Data").strip():
            lines.append(f"NOTE:{_esc(body.get('Data')[:20000])}")
    pic = app.find("Contacts:Picture")
    if pic is not None:
        managed.add("PHOTO")
        data = pic.text if isinstance(pic.text, str) else ""
        if data and re.fullmatch(r"[A-Za-z0-9+/=\s]{8,2000000}", data):
            photo = re.sub(r'\s+', '', data)      # Python 3.11: no backslash inside an f-string expression
            lines.append(f"PHOTO;ENCODING=b;TYPE=JPEG:{photo}")
    from .dav import PRODID
    if not old:
        out = ["BEGIN:VCARD", "VERSION:3.0", f"PRODID:{PRODID}", f"UID:{uuid.uuid4()}"] + lines + ["END:VCARD"]
        return "\r\n".join(_fold(x) for x in out) + "\r\n"
    return _merge(old, "VCARD", managed, lines, [])


# ---------------------------------------------------------------- policy
def policy_doc() -> Node:
    d = Node("Provision:EASProvisionDoc")
    for tag, v in (("DevicePasswordEnabled", 0), ("AlphanumericDevicePasswordRequired", 0), ("PasswordRecoveryEnabled", 0),
                   ("RequireDeviceEncryption", 0), ("AttachmentsEnabled", 1), ("MinDevicePasswordLength", 1),
                   ("MaxInactivityTimeDeviceLock", 0), ("MaxDevicePasswordFailedAttempts", 0), ("AllowSimpleDevicePassword", 1),
                   ("DevicePasswordExpiration", 0), ("DevicePasswordHistory", 0), ("AllowStorageCard", 1), ("AllowCamera", 1),
                   ("AllowWiFi", 1), ("AllowTextMessaging", 1), ("AllowPOPIMAPEmail", 1), ("AllowBluetooth", 2), ("AllowIrDA", 1),
                   ("RequireManualSyncWhenRoaming", 0), ("AllowDesktopSync", 1), ("MaxCalendarAgeFilter", 0), ("AllowHTMLEmail", 1),
                   ("MaxEmailAgeFilter", 0), ("AllowBrowser", 1), ("AllowConsumerEmail", 1), ("AllowRemoteDesktop", 1),
                   ("AllowInternetSharing", 1)):
        d.add(f"Provision:{tag}", v)
    return d


def _key() -> int:
    return secrets.randbelow(2 ** 31 - 2) + 1


def _eas_time(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _eas_parse_time(v: str) -> float:
    """2026-11-30T11:00:00.000Z (ActiveSync) → unix time."""
    v = (v or "").strip()
    if not v:
        return 0.0
    t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp()


# ---------------------------------------------------------------- the engine
class Engine:
    """One ActiveSync request of one device."""

    def __init__(self, db, acct: Account, dev: Dict[str, Any], version: str = "14.1", params: Optional[Dict[str, str]] = None,
                 policy_key: str = "", require_policy: bool = True):
        self.db, self.acct, self.dev = db, acct, dev
        self.version = version if version in VERSIONS.split(",") else "14.1"
        self.v = float(self.version)
        self.params = params or {}
        self.policy_key = str(policy_key or self.params.get("PolicyKey") or "")
        self.require_policy = require_policy
        self._mail = None
        self._mail_cm = None
        self._pim_cache: Dict[str, Dict[str, Tuple[str, str, str]]] = {}
        self._folders: Optional[Dict[str, Dict[str, Any]]] = None
        self.wait = 0                               # Sync with Wait/HeartbeatInterval: seconds the caller may wait for changes
        self.idle = False                           # Sync without any change (the caller may wait and ask again)

    # ------------------------------------------------------------ resources
    def mail(self) -> ImapMail:
        if self._mail is None:
            self._mail_cm = self.acct.mail()
            self._mail = self._mail_cm.__enter__()
        return self._mail

    def close(self) -> None:
        if self._mail_cm is not None:
            try:
                self._mail_cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._mail_cm = self._mail = None

    def pim(self, coll: str, fresh: bool = False) -> Dict[str, Tuple[str, str, str]]:
        if self.acct.pim is None:
            return {}
        if fresh or coll not in self._pim_cache:
            self._pim_cache[coll] = self.acct.pim.list(coll)
        return self._pim_cache[coll]

    # ------------------------------------------------------------ folders
    def folders(self) -> Dict[str, Dict[str, Any]]:
        """{server id: {p: parent id, n: display name, t: type, imap: IMAP name}}."""
        if self._folders is not None:
            return self._folders
        out: Dict[str, Dict[str, Any]] = {}
        fl = self.mail().folders()
        fmap = self._fmap()
        ids = {f["name"]: fmap.get(f["name"]) or folder_id(f["name"]) for f in fl}
        for f in fl:
            name, sep = f["name"], f["sep"]
            parent, disp = "0", utf7_decode(name)
            if sep and sep in name and f["role"] != "inbox":
                head, _, tail = name.rpartition(sep)
                if head in ids:
                    parent, disp = ids[head], utf7_decode(tail)
            if f["role"] in ROLE_NAMES and parent == "0":
                disp = ROLE_NAMES[f["role"]]
            out[ids[name]] = {"p": parent, "n": disp, "t": ROLE_TYPES.get(f["role"], 12), "imap": name, "role": f["role"], "sep": sep}
        if self.acct.pim is not None:
            out[CAL_ID] = {"p": "0", "n": "Kalender", "t": 8}
            out[CON_ID] = {"p": "0", "n": "Kontakte", "t": 9}
        self._folders = out
        return out

    def _fmap(self) -> Dict[str, str]:
        """IMAP name → server id. A folder renamed over ActiveSync keeps its id (the phone knows it by that id)."""
        try:
            return json.loads(self.db.kv_get(f"eas.fmap.{self.acct.username}") or "{}")
        except ValueError:
            return {}

    def _fmap_rename(self, old: str, new: str, sid: str) -> None:
        m = {k: v for k, v in self._fmap().items() if k != old and not k.startswith(old + "/") and not k.startswith(old + ".")}
        m[new] = sid
        self.db.kv_set(f"eas.fmap.{self.acct.username}", json.dumps(m))

    def kind(self, cid: str) -> str:
        if cid == CAL_ID and self.acct.pim is not None:
            return "cal"
        if cid == CON_ID and self.acct.pim is not None:
            return "con"
        return "mail" if cid in self.folders() else ""

    # ------------------------------------------------------------ dispatcher
    def run(self, cmd: str, body: bytes) -> Tuple[int, Dict[str, str], bytes]:
        try:
            if cmd not in ("Provision",) and self.require_policy and not self._policy_ok():
                if self.v < 14 or cmd not in TOP or cmd in ("SendMail", "SmartReply", "SmartForward") and not body.startswith(b"\x03"):
                    return 449, {}, b""
                n = Node(TOP[cmd])
                n.add("Status" if cmd != "Ping" else "Ping:Status", 144 if self.policy_key not in ("", "0") else 142)
                return 200, {"Content-Type": CT}, encode(n)
            req = None
            if body and cmd not in ("GetAttachment",) and not (cmd in ("SendMail", "SmartReply", "SmartForward") and not body.startswith(b"\x03")):
                try:
                    req = decode(body)
                except WBXMLError as e:
                    log.info("ActiveSync %s: WBXML fehlerhaft (%s)", cmd, e)
                    return 400, {}, b""
            fn = getattr(self, "cmd_" + cmd, None)
            if fn is None:
                return 501, {}, b""
            res = fn(req, body)
            if res is None:
                return 200, {}, b""
            if isinstance(res, tuple):
                return res
            return 200, {"Content-Type": CT}, encode(res)
        finally:
            self.close()

    def policy_block(self, cmd: str) -> Optional[Tuple[int, Dict[str, str], bytes]]:
        """The answer for a device without a valid policy key (or None)."""
        if not self.require_policy or self._policy_ok():
            return None
        if self.v < 14 or cmd not in TOP:
            return 449, {}, b""
        n = Node(TOP[cmd])
        n.add("Status" if cmd != "Ping" else "Ping:Status", 144 if self.policy_key not in ("", "0") else 142)
        return 200, {"Content-Type": CT}, encode(n)

    def _policy_ok(self) -> bool:
        pk = int(self.dev.get("policy_key") or 0)
        return bool(pk) and self.policy_key == str(pk)

    # ------------------------------------------------------------ Provision
    def cmd_Provision(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("Provision:Provision")
        if req is None:
            out.add("Provision:Status", 2)
            return out
        di = req.find("Settings:DeviceInformation")
        if di is not None:
            self._device_info(di)
            x = out.add("Settings:DeviceInformation")
            x.add("Settings:Status", 1)
        if req.find("Provision:RemoteWipe") is not None:
            out.add("Provision:Status", 1)
            return out
        pol = req.path("Policies", "Policy")
        out.add("Provision:Status", 1)
        ps = out.add("Provision:Policies").add("Provision:Policy")
        ptype = pol.get("PolicyType") if pol is not None else POLICY_TYPE
        ps.add("Provision:PolicyType", ptype or POLICY_TYPE)
        if ptype and ptype != POLICY_TYPE:
            ps.add("Provision:Status", 3)
            return out
        if pol is not None and pol.get("PolicyKey"):
            # second step: the device confirms the temporary key → the final key
            if pol.get("PolicyKey") == str(self.dev.get("pending_key") or "") or pol.get("PolicyKey") == str(self.dev.get("policy_key") or "x"):
                final = _key()
                self.db.x("UPDATE eas_devices SET policy_key = ?, pending_key = 0 WHERE id = ?", (final, self.dev["id"]))
                ps.add("Provision:Status", 1)
                ps.add("Provision:PolicyKey", final)
            else:
                ps.add("Provision:Status", 5)
            return out
        temp = _key()
        self.db.x("UPDATE eas_devices SET pending_key = ? WHERE id = ?", (temp, self.dev["id"]))
        ps.add("Provision:Status", 1)
        ps.add("Provision:PolicyKey", temp)
        ps.add("Provision:Data").children.append(policy_doc())
        return out

    def _device_info(self, di: Node) -> None:
        s = di.find("Set") or di
        vals = {k: s.get(k)[:120] for k in ("Model", "FriendlyName", "OS", "UserAgent")}
        self.db.x("UPDATE eas_devices SET model = COALESCE(NULLIF(?, ''), model), friendly = COALESCE(NULLIF(?, ''), friendly), "
                  "os = COALESCE(NULLIF(?, ''), os), user_agent = COALESCE(NULLIF(?, ''), user_agent) WHERE id = ?",
                  (vals["Model"], vals["FriendlyName"], vals["OS"], vals["UserAgent"], self.dev["id"]))

    # ------------------------------------------------------------ Settings
    def cmd_Settings(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("Settings:Settings")
        out.add("Status", 1)
        for c in (req.children if req is not None else []):
            if c.name == "DeviceInformation":
                self._device_info(c)
                out.add("DeviceInformation").add("Status", 1)
            elif c.name == "UserInformation":
                u = out.add("UserInformation")
                u.add("Status", 1)
                g = u.add("Get")
                if self.v >= 14.1:
                    acc = g.add("Accounts").add("Account")
                    acc.add("UserDisplayName", self.acct.name)
                    em = acc.add("EmailAddresses")
                    em.add("PrimarySmtpAddress", self.acct.address)
                    for a in self.acct.addresses[1:20]:
                        em.add("SmtpAddress", a)
                else:
                    em = g.add("EmailAddresses")
                    for a in self.acct.addresses[:20] or [self.acct.address]:
                        em.add("SmtpAddress", a)
            elif c.name == "Oof":
                self._oof(c, out.add("Oof"))
            elif c.name == "DevicePassword":
                out.add("DevicePassword").add("Status", 1)
            elif c.name == "RightsManagementInformation":
                r = out.add("RightsManagementInformation")
                r.add("Status", 1)
                r.add("Get")
        return out

    # ------------------------------------------------------------ 🏖️ automatic replies (2.55, mailrules.py → Sieve)
    def _oof_user(self) -> Optional[int]:
        r = self.db.q("SELECT id FROM users WHERE username = ? AND disabled = 0", (self.acct.username,))
        return r[0]["id"] if r else None

    def _oof(self, c: Node, o: Node) -> None:
        from . import mailrules
        uid = self._oof_user()
        if uid is None:
            o.add("Status", 2)
            return
        g = c.find("Get")
        if g is not None:
            cur = mailrules.oof_get(self.db, uid)
            html = g.get("BodyType").upper() == "HTML"
            o.add("Status", 1)
            r = o.add("Get")
            r.add("OofState", cur["state"])
            if cur["state"] == 2:
                r.add("StartTime", _eas_time(cur["start"]))
                r.add("EndTime", _eas_time(cur["end"]))
            ext = cur["external"]
            for tag, on, text in (("AppliesToInternal", bool(cur["internal"].strip()), cur["internal"]),
                                  ("AppliesToExternalKnown", cur["external_mode"] >= 1 and bool(ext.strip()), ext),
                                  ("AppliesToExternalUnknown", cur["external_mode"] == 2 and bool(ext.strip()), ext)):
                m = r.add("OofMessage")
                m.add(tag)
                m.add("Enabled", 1 if on else 0)
                if text:
                    m.add("ReplyMessage", _html.escape(text).replace("\n", "<br>") if html else text)
                    m.add("BodyType", "HTML" if html else "TEXT")
            return
        st = c.find("Set")
        if st is None:
            o.add("Status", 2)
            return
        d: Dict[str, Any] = {}
        try:
            if st.find("OofState") is not None:
                d["state"] = int(st.get("OofState") or 0)
            if st.find("StartTime") is not None:
                d["start"] = _eas_parse_time(st.get("StartTime"))
            if st.find("EndTime") is not None:
                d["end"] = _eas_parse_time(st.get("EndTime"))
            msgs = {}
            for m in st.findall("OofMessage"):
                kind = next((k for k in ("AppliesToInternal", "AppliesToExternalKnown", "AppliesToExternalUnknown") if m.find(k) is not None), "")
                if not kind:
                    continue
                text = m.get("ReplyMessage")
                if m.get("BodyType").upper() == "HTML" or re.search(r"(?i)<(br|p|div|html|body)\b", text):
                    text = mailrules.html_to_text(text)
                msgs[kind] = (m.get("Enabled") == "1", text)
            if "AppliesToInternal" in msgs:
                on, text = msgs["AppliesToInternal"]
                d["internal"] = text if on else ""
            known, unknown = msgs.get("AppliesToExternalKnown"), msgs.get("AppliesToExternalUnknown")
            if known or unknown:
                if unknown and unknown[0]:
                    d["external_mode"], d["external"] = 2, unknown[1] or (known[1] if known else "")
                elif known and known[0]:
                    d["external_mode"], d["external"] = 1, known[1]
                else:
                    d["external_mode"] = 0
            mailrules.oof_set(self.db, uid, d)
        except (ValueError, mailrules.RuleError) as e:
            log.info("EAS Oof Set of %s refused: %s", self.acct.username, e)
            o.add("Status", 2)
            return
        changed = self.acct.extra.get("filters_changed")
        if callable(changed):
            try:
                changed()
            except Exception:  # noqa: BLE001
                log.exception("EAS: mail apply after Oof failed")
        o.add("Status", 1)

    # ------------------------------------------------------------ FolderSync & co.
    def _fstate_now(self) -> Dict[str, List[Any]]:
        return {k: [v["p"], v["n"], v["t"]] for k, v in self.folders().items()}

    def cmd_FolderSync(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("FolderHierarchy:FolderSync")
        key = req.get("SyncKey") if req is not None else "0"
        if key == "0":
            old: Dict[str, Any] = {"f": {}}
        else:
            old = state_get(self.db, self.dev["id"], "", key)
            if old is None:
                out.add("Status", 9)
                return out
        now = self._fstate_now()
        before = old.get("f", {})
        adds = [k for k in now if k not in before]
        dels = [k for k in before if k not in now]
        ups = [k for k in now if k in before and before[k] != now[k]]
        # parents before children
        order = {k: 0 for k in now}
        for k in now:
            p, depth = now[k][0], 0
            while p in now and depth < 20:
                p, depth = now[p][0], depth + 1
            order[k] = depth
        adds.sort(key=lambda k: order[k])
        out.add("Status", 1)
        if key != "0" and not (adds or dels or ups):
            out.add("SyncKey", key)
            out.add("Changes").add("Count", 0)
            return out
        nk = state_put(self.db, self.dev["id"], "", {"f": now, "n": old.get("n", 0)}, key)
        out.add("SyncKey", nk)
        ch = out.add("Changes")
        ch.add("Count", len(adds) + len(dels) + len(ups))
        for k in ups:
            u = ch.add("Update")
            u.add("ServerId", k)
            u.add("ParentId", now[k][0])
            u.add("DisplayName", now[k][1])
            u.add("Type", now[k][2])
        for k in dels:
            ch.add("Delete").add("ServerId", k)
        for k in adds:
            a = ch.add("Add")
            a.add("ServerId", k)
            a.add("ParentId", now[k][0])
            a.add("DisplayName", now[k][1])
            a.add("Type", now[k][2])
        return out

    def _folder_cmd(self, req: Optional[Node], top: str, fn) -> Node:
        out = Node(f"FolderHierarchy:{top}")
        key = req.get("SyncKey") if req is not None else ""
        latest, data = state_latest(self.db, self.dev["id"], "")
        if not key or data is None or key != latest:
            out.add("Status", 9)
            return out
        try:
            status, sid = fn(req)
        except EASError as e:
            log.info("ActiveSync %s: %s", top, e)
            status, sid = 6, ""
        out.add("Status", status)
        if status == 1:
            self._folders = None
            nk = state_put(self.db, self.dev["id"], "", {"f": self._fstate_now(), "n": data.get("n", 0)}, key)
            out.add("SyncKey", nk)
            if sid:
                out.add("ServerId", sid)
        return out

    def cmd_FolderCreate(self, req, raw) -> Node:
        def go(r: Node):
            name = r.get("DisplayName").strip()
            if r.get("Type") not in ("12", "1") or not name or re.search(r'[\x00-\x1f"\\*%]', name):
                return 3 if r.get("Type") not in ("12", "1") else 10, ""
            fl = self.folders()
            parent = r.get("ParentId") or "0"
            if parent != "0" and (parent not in fl or "imap" not in fl[parent]):
                return 5, ""
            sep = next((f["sep"] for f in fl.values() if f.get("sep")), "/")
            imap = (fl[parent]["imap"] + sep if parent != "0" else "") + utf7_encode(name.replace(sep, "-"))
            if any(f.get("imap") == imap for f in fl.values()):
                return 2, ""
            self.mail().create(imap)
            return 1, folder_id(imap)
        return self._folder_cmd(req, "FolderCreate", go)

    def cmd_FolderDelete(self, req, raw) -> Node:
        def go(r: Node):
            fl = self.folders()
            sid = r.get("ServerId")
            if sid not in fl:
                return 4, ""
            if fl[sid].get("role") or "imap" not in fl[sid]:
                return 3, ""
            self.mail().delete_folder(fl[sid]["imap"])
            return 1, ""
        return self._folder_cmd(req, "FolderDelete", go)

    def cmd_FolderUpdate(self, req, raw) -> Node:
        def go(r: Node):
            fl = self.folders()
            sid, name = r.get("ServerId"), r.get("DisplayName").strip()
            if sid not in fl:
                return 4, ""
            if fl[sid].get("role") or "imap" not in fl[sid]:
                return 2, ""
            if not name or re.search(r'[\x00-\x1f"\\*%]', name):
                return 10, ""
            parent = r.get("ParentId") or "0"
            if parent != "0" and (parent not in fl or "imap" not in fl[parent]):
                return 5, ""
            sep = fl[sid].get("sep") or "/"
            new = (fl[parent]["imap"] + sep if parent != "0" else "") + utf7_encode(name.replace(sep, "-"))
            self.mail().rename(fl[sid]["imap"], new)
            self._fmap_rename(fl[sid]["imap"], new, sid)
            return 1, ""
        return self._folder_cmd(req, "FolderUpdate", go)

    # ------------------------------------------------------------ Sync
    def cmd_Sync(self, req: Optional[Node], raw: bytes) -> Node:
        if req is None:
            cached = self.dev.get("last_sync_req")
            if not cached:
                out = Node("AirSync:Sync")
                out.add("Status", 13)
                return out
            req = decode(cached if isinstance(cached, bytes) else bytes(cached))
        else:
            self.db.x("UPDATE eas_devices SET last_sync_req = ?, last_sync = ? WHERE id = ?", (raw, time.time(), self.dev["id"]))
        try:
            self.wait = int(req.get("Wait") or 0) * 60 or int(req.get("HeartbeatInterval") or 0)
        except ValueError:
            self.wait = 0
        try:
            window = max(1, min(MAX_WINDOW, int(req.get("WindowSize") or 100)))
        except ValueError:
            window = 100
        out = Node("AirSync:Sync")
        cs = out.add("Collections")
        busy = False
        for c in req.path("Collections").findall("Collection") if req.path("Collections") is not None else []:
            node, changed = self._sync_collection(c, window)
            cs.children.append(node)
            busy = busy or changed
        self.idle = not busy
        return out

    def _items_now(self, kind: str, cid: str, o: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, Any]]:
        """Current items of a collection {server id: fingerprint} and extra state (uidvalidity, token)."""
        if kind == "mail":
            f = self.folders()[cid]
            days = MAIL_FILTER.get(int(o.get("filter") or 0))
            since = dt.datetime.now(TZ.UTC) - dt.timedelta(days=days) if days else None
            m = self.mail()
            tok = m.token(f["imap"])
            uv, items = m.items(f["imap"], since)
            return {f"{cid}:{u}": fp for u, fp in items.items()}, {"v": uv, "tok": tok}
        coll = "calendar" if kind == "cal" else "contacts"
        lst = self.pim(coll)
        days = CAL_FILTER.get(int(o.get("filter") or 0)) if kind == "cal" else None
        out = {}
        cut = dt.datetime.now(TZ.UTC) - dt.timedelta(days=days) if days else None
        for sid, (href, etag, text) in lst.items():
            if cut is not None:
                obj = _parse_cached(href, etag, text, kind)
                s, e, rec = cal_span(obj, self.acct.zone) if obj is not None else (None, None, False)
                if not rec and e is not None and e < cut:
                    continue
            out[sid] = etag or hashlib.sha1(text.encode()).hexdigest()[:16]
        return out, {"tok": hashlib.sha1(json.dumps(sorted(out.items())).encode()).hexdigest()[:16]}

    def _sync_collection(self, c: Node, window: int) -> Tuple[Node, bool]:
        key, cid = c.get("SyncKey"), c.get("CollectionId")
        res = Node("AirSync:Collection")
        kind = self.kind(cid)
        if not kind:
            res.add("SyncKey", key or "0")
            res.add("CollectionId", cid)
            res.add("Status", 12)
            return res, True
        try:
            win = max(1, min(MAX_WINDOW, int(c.get("WindowSize") or window)))
        except ValueError:
            win = window
        if kind == "mail":
            win = min(win, MAX_WINDOW_MAIL)
        coll = cid
        if key == "0":
            o = parse_options(c.find("Options"))
            nk = state_put(self.db, self.dev["id"], coll, {"items": {}, "o": o, "n": 0})
            res.add("SyncKey", nk)
            res.add("CollectionId", cid)
            res.add("Status", 1)
            return res, True
        st = state_get(self.db, self.dev["id"], coll, key)
        if st is None:
            res.add("SyncKey", "0")
            res.add("CollectionId", cid)
            res.add("Status", 3)
            return res, True
        o = parse_options(c.find("Options")) if c.find("Options") is not None else st.get("o") or parse_options(None)
        items: Dict[str, str] = dict(st.get("items") or {})
        gc = c.find("GetChanges")
        get_changes = gc is None or gc.text in (None, "", "1")
        dam = c.get("DeletesAsMoves", "1") != "0"
        responses = Node("AirSync:Responses")
        cmds = c.find("Commands")
        touched = False
        if cmds is not None:
            for x in cmds.children:
                touched = True
                try:
                    self._client_cmd(kind, cid, x, items, responses, o, dam)
                except Exception as e:  # noqa: BLE001
                    log.warning("ActiveSync %s %s: %s", x.name, cid, e)
                    r = responses.add(x.name)
                    if x.get("ClientId"):
                        r.add("ClientId", x.get("ClientId"))
                    if x.get("ServerId"):
                        r.add("ServerId", x.get("ServerId"))
                    r.add("Status", 6 if x.name == "Add" else 8 if x.name in ("Change", "Delete", "Fetch") else 5)
        commands = Node("AirSync:Commands")
        more = False
        extra: Dict[str, Any] = {k: st[k] for k in ("v", "tok") if k in st}
        if get_changes:
            now, extra = self._items_now(kind, cid, o)
            if kind == "mail" and st.get("v") and extra.get("v") and st["v"] != extra["v"]:
                res.add("SyncKey", "0")
                res.add("CollectionId", cid)
                res.add("Status", 3)
                return res, True
            adds = [k for k in now if k not in items]
            if kind == "mail":
                adds.sort(key=lambda k: int(k.rsplit(":", 1)[1]), reverse=True)
            changes = [k for k in now if k in items and items[k] != now[k]]
            dels = [k for k in items if k not in now]
            todo = [("d", k) for k in dels] + [("c", k) for k in changes] + [("a", k) for k in adds]
            more = len(todo) > win
            todo = todo[:win]
            if todo:
                self._emit(kind, cid, todo, now, items, commands, o)
        if not touched and not commands.children:
            res.add("SyncKey", key)
            res.add("CollectionId", cid)
            res.add("Status", 1)
            if not (st.get("o") == o):
                state_patch_latest(self.db, self.dev["id"], coll, lambda d: d.__setitem__("o", o))
            return res, False
        nk = state_put(self.db, self.dev["id"], coll, {"items": items, "o": o, "n": st.get("n", 0), **extra}, key)
        res.add("SyncKey", nk)
        res.add("CollectionId", cid)
        res.add("Status", 1)
        if responses.children:
            res.children.append(responses)
        if more:
            res.add("MoreAvailable")
        if commands.children:
            res.children.append(commands)
        return res, True

    def _emit(self, kind: str, cid: str, todo: List[Tuple[str, str]], now: Dict[str, str], items: Dict[str, str],
              commands: Node, o: Dict[str, Any]) -> None:
        if kind == "mail":
            f = self.folders()[cid]
            need = [k.rsplit(":", 1)[1] for t, k in todo if t == "a"]
            got: Dict[str, Tuple[bytes, str, Optional[float]]] = {}
            for i in range(0, len(need), 20):
                got.update(self.mail().fetch(f["imap"], need[i:i + 20]))
        for t, k in todo:
            if t == "d":
                n = commands.add("Delete")
                n.add("ServerId", k)
                items.pop(k, None)
                continue
            if kind == "mail":
                uid = k.rsplit(":", 1)[1]
                if t == "c":
                    n = commands.add("Change")
                    n.add("ServerId", k)
                    a = n.add("ApplicationData")
                    a.add("Email:Read", 1 if "r" in now[k] else 0)
                    fl = a.add("Email:Flag")
                    if "f" in now[k]:
                        fl.add("Email:FlagStatus", 2)
                        fl.add("Email:FlagType", "for Follow Up")
                    items[k] = now[k]
                    continue
                if uid not in got:
                    continue                              # gone meanwhile – the next sync sees it
                raw, flags, idate = got[uid]
                try:
                    data = mail_data(raw, flags, idate, o, cid, uid, self.acct.zone)
                except Exception as e:  # noqa: BLE001
                    log.warning("ActiveSync: Mail %s nicht umsetzbar: %s", k, e)
                    continue
                n = commands.add("Add")
                n.add("ServerId", k)
                n.children.append(data)
                items[k] = now[k]
            else:
                data = self._pim_data(kind, k, o)
                if data is None:
                    continue
                n = commands.add("Add" if t == "a" else "Change")
                n.add("ServerId", k)
                n.children.append(data)
                items[k] = now[k]

    def _pim_data(self, kind: str, sid: str, o: Dict[str, Any], parent: str = "AirSync:ApplicationData") -> Optional[Node]:
        coll = "calendar" if kind == "cal" else "contacts"
        hit = self.pim(coll).get(sid)
        if not hit:
            return None
        href, etag, text = hit
        obj = _parse_cached(href, etag, text, kind)
        if obj is None:
            return None
        try:
            if kind == "cal":
                return cal_data(obj, o, self.acct.addresses or [self.acct.address], self.acct.zone, parent)
            return card_data(obj, o, parent)
        except Exception as e:  # noqa: BLE001
            log.warning("ActiveSync: %s %s nicht umsetzbar: %s", kind, href, e)
            return None

    def _client_cmd(self, kind: str, cid: str, x: Node, items: Dict[str, str], responses: Node, o: Dict[str, Any], dam: bool) -> None:
        sid = x.get("ServerId")
        if x.name == "Fetch":
            r = responses.add("Fetch")
            r.add("ServerId", sid)
            data = self._item(kind, cid, sid, o)
            if data is None:
                r.add("Status", 8)
            else:
                r.add("Status", 1)
                r.children.append(data)
            return
        if kind == "mail":
            f = self.folders()[cid]
            if x.name == "Add":
                r = responses.add("Add")
                r.add("ClientId", x.get("ClientId"))
                r.add("Status", 6)
                return
            if not sid.startswith(cid + ":"):
                raise EASError("foreign id")
            uid = sid.rsplit(":", 1)[1]
            if x.name == "Change":
                a = x.find("ApplicationData") or Node("AirSync:ApplicationData")
                seen = a.get("Email:Read") if a.find("Email:Read") is not None else None
                flag = a.find("Email:Flag")
                fs = None if flag is None else flag.get("FlagStatus") == "2"
                self.mail().flag(f["imap"], uid, None if seen is None else seen == "1", fs)
                cur = items.get(sid, "")
                r_ = ("r" if seen == "1" else "") if seen is not None else ("r" if "r" in cur else "")
                f_ = ("f" if fs else "") if fs is not None else ("f" if "f" in cur else "")
                items[sid] = r_ + f_
            elif x.name == "Delete":
                m = self.mail()
                trash = next((v["imap"] for v in self.folders().values() if v.get("role") == "trash"), None)
                if dam and trash and trash != f["imap"]:
                    m.move(f["imap"], uid, trash)          # the trash gets it with its next sync
                else:
                    m.expunge(f["imap"], [uid])
                items.pop(sid, None)
            return
        coll = "calendar" if kind == "cal" else "contacts"
        pim = self.acct.pim
        if x.name == "Add":
            a = x.find("ApplicationData") or Node("AirSync:ApplicationData")
            if kind == "cal":
                text, _ = cal_text(a, None, (self.acct.address, self.acct.name), self.acct.zone)
            else:
                text = card_text_eas(a, None)
            href, etag = pim.put(coll, None, text)
            nsid = sid_of(href)
            self._pim_cache.pop(coll, None)
            items[nsid] = etag or self._etag_of(coll, nsid)
            r = responses.add("Add")
            r.add("ClientId", x.get("ClientId"))
            r.add("ServerId", nsid)
            r.add("Status", 1)
            return
        hit = self.pim(coll).get(sid)
        if x.name == "Change":
            if not hit:
                r = responses.add("Change")
                r.add("ServerId", sid)
                r.add("Status", 8)
                return
            a = x.find("ApplicationData") or Node("AirSync:ApplicationData")
            if kind == "cal":
                text, _ = cal_text(a, hit[2], (self.acct.address, self.acct.name), self.acct.zone)
            else:
                text = card_text_eas(a, hit[2])
            _, etag = pim.put(coll, hit[0], text)
            self._pim_cache.pop(coll, None)
            items[sid] = etag or self._etag_of(coll, sid)
        elif x.name == "Delete":
            if hit:
                pim.delete(coll, hit[0])
                self._pim_cache.pop(coll, None)
            items.pop(sid, None)

    def _etag_of(self, coll: str, sid: str) -> str:
        hit = self.pim(coll, fresh=True).get(sid)
        return (hit[1] or hashlib.sha1(hit[2].encode()).hexdigest()[:16]) if hit else ""

    def _item(self, kind: str, cid: str, sid: str, o: Dict[str, Any], parent: str = "AirSync:ApplicationData") -> Optional[Node]:
        if kind == "mail":
            f = self.folders().get(cid)
            if not f or not sid.startswith(cid + ":"):
                return None
            uid = sid.rsplit(":", 1)[1]
            got = self.mail().fetch(f["imap"], [uid])
            if uid not in got:
                return None
            raw, flags, idate = got[uid]
            return mail_data(raw, flags, idate, o, cid, uid, self.acct.zone, parent)
        return self._pim_data(kind, sid, o, parent)

    # ------------------------------------------------------------ GetItemEstimate
    def cmd_GetItemEstimate(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("GetItemEstimate:GetItemEstimate")
        colls = req.path("Collections").findall("Collection") if req is not None and req.path("Collections") is not None else []
        for c in colls:
            r = out.add("Response")
            cid = c.get("CollectionId")
            key = c.get("AirSync:SyncKey") or c.get("SyncKey")
            kind = self.kind(cid)
            if not kind:
                r.add("Status", 2)
                continue
            if not key or key == "0":
                r.add("Status", 3)
                continue
            st = state_get(self.db, self.dev["id"], cid, key)
            if st is None:
                r.add("Status", 4)
                continue
            opt = c.find("AirSync:Options")
            o = parse_options(opt) if opt is not None else (st.get("o") or parse_options(None))
            if c.get("AirSync:FilterType"):
                o = {**o, "filter": int(c.get("AirSync:FilterType") or 0)}
            now, _ = self._items_now(kind, cid, o)
            items = st.get("items") or {}
            n = sum(1 for k in now if k not in items or items[k] != now[k]) + sum(1 for k in items if k not in now)
            r.add("Status", 1)
            cc = r.add("Collection")
            cc.add("CollectionId", cid)
            cc.add("Estimate", n)
        return out

    # ------------------------------------------------------------ Ping (one check – the caller loops)
    def ping_check(self, folders: List[str]) -> Tuple[int, List[str]]:
        """(7, []) hierarchy changed · (2, ids) changes · (1, []) nothing yet."""
        latest, fs = state_latest(self.db, self.dev["id"], "")
        if fs is None:
            return 7, []
        self._folders = None
        if fs.get("f") != self._fstate_now():
            return 7, []
        changed = []
        for cid in folders:
            kind = self.kind(cid)
            if not kind:
                return 7, []
            key, st = state_latest(self.db, self.dev["id"], cid)
            if st is None:
                changed.append(cid)
                continue
            if kind == "mail":
                tok = self.mail().token(self.folders()[cid]["imap"])
                if tok == st.get("tok") or _PING_SEEN.get((self.dev["id"], cid)) == (key, tok):
                    continue
            else:
                self._pim_cache.clear()
            now, extra = self._items_now(kind, cid, st.get("o") or parse_options(None))
            items = st.get("items") or {}
            if any(k not in items or items[k] != now[k] for k in now) or any(k not in now for k in items):
                changed.append(cid)
            elif kind == "mail":
                _PING_SEEN[(self.dev["id"], cid)] = (key, extra.get("tok"))
        return (2, changed) if changed else (1, [])

    # ------------------------------------------------------------ ItemOperations
    def cmd_ItemOperations(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("ItemOperations:ItemOperations")
        out.add("Status", 1)
        resp = out.add("Response")
        for x in (req.children if req is not None else []):
            if x.name == "Fetch":
                resp.children.append(self._io_fetch(x))
            elif x.name == "EmptyFolderContents":
                e = resp.add("EmptyFolderContents")
                cid = x.get("AirSync:CollectionId")
                f = self.folders().get(cid) if self.kind(cid) == "mail" else None
                if not f:
                    e.add("Status", 6)
                else:
                    m = self.mail()
                    uids = m.all_uids(f["imap"])
                    for i in range(0, len(uids), 500):
                        m.expunge(f["imap"], uids[i:i + 500])
                    e.add("Status", 1)
                e.add("AirSync:CollectionId", cid)
            else:
                resp.add(x.name).add("Status", 2)
        return out

    def _io_fetch(self, x: Node) -> Node:
        r = Node("ItemOperations:Fetch")
        ref = x.get("AirSyncBase:FileReference")
        o = parse_options(x.find("Options"))
        if ref:
            try:
                ctype, data = self.attachment(ref)
            except EASError:
                r.add("Status", 15)
                r.add("AirSyncBase:FileReference", ref)
                return r
            rng = x.path("Options", "Range")
            total = len(data)
            if rng is not None and re.fullmatch(r"\d+-\d+", rng.text or ""):
                a, b = (int(v) for v in rng.text.split("-"))
                data = data[a:b + 1]
            r.add("Status", 1)
            r.add("AirSyncBase:FileReference", ref)
            p = r.add("Properties")
            if rng is not None:
                p.add("Range", f"0-{max(0, len(data) - 1)}" if not rng.text else rng.text)
                p.add("Total", total)
            p.add("AirSyncBase:ContentType", ctype)
            p.add("Data", base64.b64encode(data).decode())
            return r
        sid = x.get("AirSync:ServerId") or x.get("Search:LongId")
        cid = x.get("AirSync:CollectionId") or (sid.rsplit(":", 1)[0] if ":" in sid else "")
        kind = self.kind(cid)
        data = self._item(kind, cid, sid, o, "ItemOperations:Properties") if kind else None
        if data is None:
            r.add("Status", 6)
            return r
        r.add("Status", 1)
        if x.get("Search:LongId"):
            r.add("Search:LongId", sid)
        else:
            r.add("AirSync:CollectionId", cid)
            r.add("AirSync:ServerId", sid)
        r.add("AirSync:Class", {"mail": "Email", "cal": "Calendar", "con": "Contacts"}[kind])
        r.children.append(data)
        return r

    def attachment(self, ref: str) -> Tuple[str, bytes]:
        m = re.fullmatch(r"(m[0-9a-f]{12}):(\d+):(\d+)", ref or "")
        if not m:
            raise EASError("bad reference")
        f = self.folders().get(m.group(1))
        if not f:
            raise EASError("folder")
        got = self.mail().fetch(f["imap"], [m.group(2)])
        if m.group(2) not in got:
            raise EASError("message")
        msg = email.message_from_bytes(got[m.group(2)][0], policy=email.policy.default)
        for i, part in enumerate(msg.walk()):
            if i == int(m.group(3)) and not part.is_multipart():
                return part.get_content_type(), part.get_payload(decode=True) or b""
        raise EASError("part")

    def cmd_GetAttachment(self, req, raw) -> Tuple[int, Dict[str, str], bytes]:
        try:
            ctype, data = self.attachment(self.params.get("AttachmentName", ""))
        except EASError:
            return 500, {}, b""
        return 200, {"Content-Type": ctype}, data

    # ------------------------------------------------------------ MoveItems
    def cmd_MoveItems(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("Move:MoveItems")
        for mv in (req.findall("Move") if req is not None else []):
            src, sf, df = mv.get("SrcMsgId"), mv.get("SrcFldId"), mv.get("DstFldId")
            r = out.add("Response")
            r.add("SrcMsgId", src)
            fl = self.folders()
            if self.kind(sf) != "mail" or not src.startswith(sf + ":"):
                r.add("Status", 1)
                continue
            if self.kind(df) != "mail":
                r.add("Status", 2)
                continue
            if sf == df:
                r.add("Status", 4)
                continue
            uid = src.rsplit(":", 1)[1]
            try:
                got = self.mail().items(fl[sf]["imap"], None)[1]
                fp = got.get(uid)
                if fp is None:
                    r.add("Status", 1)
                    continue
                nu = self.mail().move(fl[sf]["imap"], uid, fl[df]["imap"])
            except EASError:
                r.add("Status", 5)
                continue
            r.add("Status", 3)
            if nu:
                dst = f"{df}:{nu}"
                r.add("DstMsgId", dst)
                state_patch_latest(self.db, self.dev["id"], df, lambda d: d.setdefault("items", {}).__setitem__(dst, fp))
            state_patch_latest(self.db, self.dev["id"], sf, lambda d: d.setdefault("items", {}).pop(src, None))
        return out

    # ------------------------------------------------------------ sending
    def cmd_SendMail(self, req: Optional[Node], raw: bytes):
        return self._compose("SendMail", req, raw)

    def cmd_SmartReply(self, req: Optional[Node], raw: bytes):
        return self._compose("SmartReply", req, raw)

    def cmd_SmartForward(self, req: Optional[Node], raw: bytes):
        return self._compose("SmartForward", req, raw)

    def _compose(self, cmd: str, req: Optional[Node], raw: bytes):
        if req is not None:
            mime = req.find("Mime")
            data = mime.text if mime is not None else b""
            data = data.encode("utf-8") if isinstance(data, str) else (data or b"")
            save = req.find("SaveInSentItems") is not None
            replace = req.find("ReplaceMime") is not None
            src = req.find("Source")
            fid = src.get("FolderId") if src is not None else ""
            iid = (src.get("ItemId") or src.get("LongId")) if src is not None else ""
        else:
            data, save, replace = raw, self.params.get("SaveInSent", "").upper() == "T", False
            fid, iid = self.params.get("CollectionId", ""), self.params.get("ItemId", "")
        try:
            self.send(data, save, cmd, fid, iid, replace)
        except SendFailed as e:
            log.info("ActiveSync %s: %s (%s)", cmd, e, e.status)
            if self.v < 14:
                return 500, {}, b""
            n = Node(TOP[cmd])
            n.add("Status", e.status)
            return n
        return None

    def send(self, data: bytes, save: bool, cmd: str = "SendMail", fid: str = "", iid: str = "", replace: bool = False) -> None:
        if not data or len(data) > 40 * 1024 * 1024:
            raise SendFailed(107 if not data else 115, "empty or too large")
        try:
            msg = email.message_from_bytes(data, policy=email.policy.default)
        except Exception:  # noqa: BLE001
            raise SendFailed(107, "invalid MIME")
        rcpts = [a for h in ("To", "Cc", "Bcc") if _hdr(msg, h) for _, a in getaddresses([_hdr(msg, h)]) if "@" in a]
        if not rcpts:
            raise SendFailed(107, "no recipients")
        del msg["Bcc"]
        mine = {a.lower() for a in (self.acct.addresses or [self.acct.address]) + list(self.acct.extra.get("send_as") or [])}
        frm = getaddresses([_hdr(msg, "From")]) if _hdr(msg, "From") else []
        if not frm or frm[0][1].lower() not in mine:
            del msg["From"]
            msg["From"] = formataddr((self.acct.name, self.acct.address)) if self.acct.name else self.acct.address
            sender = self.acct.address
        else:
            sender = frm[0][1].lower()
        if not msg.get("Message-ID"):
            msg["Message-ID"] = make_msgid(domain=sender.split("@")[1])
        if not msg.get("Date"):
            msg["Date"] = email.utils.formatdate(localtime=True)
        orig = None
        if cmd in ("SmartReply", "SmartForward") and iid:
            orig = self._original(fid, iid)
            if orig is None:
                raise SendFailed(150, "source item not found")
            if not replace:
                _combine(msg, orig[1], forward=cmd == "SmartForward")
        if self.acct.deliver is None:
            raise SendFailed(110, "sending is not available")
        self.acct.deliver(msg, rcpts, save, sender)
        if orig is not None:
            f, uid = orig[0]
            self.mail().add_flag(f, uid, "\\Answered" if cmd == "SmartReply" else "$Forwarded")

    def _original(self, fid: str, iid: str):
        cid = fid or (iid.rsplit(":", 1)[0] if ":" in iid else "")
        if self.kind(cid) != "mail" or not iid.startswith(cid + ":"):
            return None
        f = self.folders()[cid]
        uid = iid.rsplit(":", 1)[1]
        got = self.mail().fetch(f["imap"], [uid])
        if uid not in got:
            return None
        return (f["imap"], uid), email.message_from_bytes(got[uid][0], policy=email.policy.default)

    # ------------------------------------------------------------ MeetingResponse
    def cmd_MeetingResponse(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("MeetingResponse:MeetingResponse")
        from . import dav as D
        for rq in (req.findall("Request") if req is not None else []):
            res = out.add("Result")
            rid = rq.get("RequestId") or rq.get("Search:LongId")
            res.add("RequestId", rid)
            ps = {"1": "ACCEPTED", "2": "TENTATIVE", "3": "DECLINED"}.get(rq.get("UserResponse"))
            cid = rq.get("CollectionId") or (rid.rsplit(":", 1)[0] if ":" in rid else "")
            try:
                ev = None
                if self.kind(cid) == "mail":
                    got = self._original(cid, rid)
                    if got:
                        for part in got[1].walk():
                            if part.get_content_type() in ("text/calendar", "application/ics"):
                                inv = D.parse_invite((part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace"))
                                if inv and inv["method"] == "REQUEST":
                                    ev = inv["event"]
                                    break
                elif self.kind(cid) == "cal":
                    hit = self.pim("calendar").get(rid)
                    if hit:
                        obj = _parse_cached(hit[0], hit[1], hit[2], "cal")
                        vev = next((c for c in obj.getChildren() if c.name == "VEVENT" and not hasattr(c, "recurrence_id")), None)
                        ev = D.event_json(vev) if vev is not None else None
                if not ev or not ps or not (ev.get("organizer") or {}).get("email"):
                    res.add("Status", 2)
                    continue
                cal_sid = self._answer(ev, ps)
                res.add("Status", 1)
                if ps != "DECLINED" and cal_sid:
                    res.add("CalendarId", cal_sid)
            except Exception as e:  # noqa: BLE001
                log.warning("ActiveSync MeetingResponse: %s", e)
                res.add("Status", 4)
        return out

    def _answer(self, ev: Dict[str, Any], ps: str) -> str:
        """Take an invitation into the calendar (or out of it) and send the REPLY to the organizer."""
        from . import dav as D
        from . import webmail
        org = ev["organizer"]
        mine = {a.lower() for a in (self.acct.addresses or [self.acct.address])}
        me = next((a for a in ev.get("attendees") or [] if a["email"].lower() in mine), None) or {"email": self.acct.address, "name": self.acct.name}
        for a in ev.get("attendees") or []:
            if a is me:
                a["partstat"] = ps
        dav = self.acct.pim.dav if self.acct.pim is not None else None
        sid = ""
        if dav is not None:
            if ps == "DECLINED":
                dav.event_delete(self.acct.username, ev["uid"])
            else:
                dav.event_store_raw(self.acct.username, ev["uid"], D.ical(ev, (org["email"], org.get("name") or "")))
                sid = sid_of(f"{D._safe(ev['uid'])}.ics")
            self._pim_cache.clear()
        reply = D.ical({**ev, "attendees": [{**me, "partstat": ps}]}, (org["email"], org.get("name") or ""), "REPLY", me["email"], ps)
        word = {"ACCEPTED": "Zugesagt", "TENTATIVE": "Vorläufig", "DECLINED": "Abgelehnt"}[ps]
        frm = me["email"].lower() if me["email"].lower() in mine else self.acct.address
        msg, rcpts = webmail.compose(frm, self.acct.name, {"to": org["email"], "subject": f"{word}: {ev.get('summary')}",
                                                           "text": f"{self.acct.name} hat die Einladung „{ev.get('summary')}“ beantwortet: {word}.\n",
                                                           "ics": {"method": "REPLY", "text": reply}})
        if self.acct.deliver is not None:
            self.acct.deliver(msg, rcpts, True, frm)
        return sid

    # ------------------------------------------------------------ Search & ResolveRecipients
    def cmd_Search(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("Search:Search")
        store = req.find("Store") if req is not None else None
        if store is None:
            out.add("Status", 2)
            return out
        name = store.get("Name").upper()
        rn = store.path("Options", "Range")
        rng = rn.text if rn is not None and isinstance(rn.text, str) else "0-49"
        try:
            a, b = (int(v) for v in rng.split("-"))
        except ValueError:
            a, b = 0, 49
        b = min(b, a + 99)
        out.add("Status", 1)
        st = out.add("Response").add("Store")
        if name == "GAL":
            q = store.get("Query")
            hits = self.acct.gal(q) if len(q.strip()) >= 1 else []
            st.add("Status", 1)
            for h in hits[a:b + 1]:
                r = st.add("Result")
                p = r.add("Properties")
                p.add("GAL:DisplayName", h.get("name") or h.get("email"))
                for k, tag in (("first", "FirstName"), ("last", "LastName"), ("alias", "Alias"), ("email", "EmailAddress"),
                               ("company", "Company"), ("phone", "Phone"), ("mobile", "MobilePhone"), ("title", "Title")):
                    if h.get(k):
                        p.add(f"GAL:{tag}", h[k])
            if hits:
                st.add("Range", f"{a}-{min(b, len(hits) - 1)}")
            st.add("Total", len(hits))
            return out
        if name == "MAILBOX":
            q = store.find("Query")
            text, cid = "", ""
            for n in (q.walk() if q is not None else []):
                if n.name == "FreeText":
                    text = n.text if isinstance(n.text, str) else ""
                elif n.tag == "AirSync:CollectionId":
                    cid = n.text if isinstance(n.text, str) else ""
            if not text.strip():
                st.add("Status", 8)
                return out
            o = parse_options(store.find("Options"))
            targets = [cid] if self.kind(cid) == "mail" else [k for k, v in self.folders().items() if v.get("role") in ("inbox", "sent")]
            hits: List[Tuple[str, str]] = []
            for t in targets:
                for u in self.mail().search(self.folders()[t]["imap"], text, 200):
                    hits.append((t, u))
            hits.sort(key=lambda h: int(h[1]), reverse=True)
            st.add("Status", 1)
            for t, u in hits[a:b + 1]:
                data = self._item("mail", t, f"{t}:{u}", o, "Search:Properties")
                if data is None:
                    continue
                r = st.add("Result")
                r.add("AirSync:Class", "Email")
                r.add("Search:LongId", f"{t}:{u}")
                r.add("AirSync:CollectionId", t)
                r.children.append(data)
            if hits:
                st.add("Range", f"{a}-{min(b, len(hits) - 1)}")
            st.add("Total", len(hits))
            return out
        st.add("Status", 3)
        return out

    def cmd_ResolveRecipients(self, req: Optional[Node], raw: bytes) -> Node:
        out = Node("ResolveRecipients:ResolveRecipients")
        out.add("Status", 1)
        for to in (req.findall("To") if req is not None else []):
            q = to.text if isinstance(to.text, str) else ""
            hits = self.acct.gal(q)[:10]
            r = out.add("Response")
            r.add("To", q)
            r.add("Status", 1 if hits else 4)
            r.add("RecipientCount", len(hits))
            for h in hits:
                x = r.add("Recipient")
                x.add("Type", 1)
                x.add("DisplayName", h.get("name") or h["email"])
                x.add("EmailAddress", h["email"])
        return out


_PING_SEEN: Dict[Tuple[int, str], Tuple[str, str]] = {}


def parse_ping(req: Optional[Node]) -> Tuple[Optional[int], List[str]]:
    if req is None:
        return None, []
    hb = req.get("HeartbeatInterval")
    folders = [f.get("Id") for f in (req.path("Folders").findall("Folder") if req.path("Folders") is not None else [])]
    return (int(hb) if hb.isdigit() else None), folders


def ping_answer(status: int, folders: List[str] = (), heartbeat: Optional[int] = None, max_folders: Optional[int] = None) -> bytes:
    n = Node("Ping:Ping")
    n.add("Status", status)
    if status == 2 and folders:
        fs = n.add("Folders")
        for f in folders:
            fs.add("Folder", f)
    if heartbeat is not None:
        n.add("HeartbeatInterval", heartbeat)
    if max_folders is not None:
        n.add("MaxFolders", max_folders)
    return encode(n)


def _combine(msg: EmailMessage, orig, forward: bool) -> None:
    """SmartReply / SmartForward: the device only sends its own text – the server adds the quoted original (and for
    forwards the attachments of the original)."""
    text, doc = _text_of(orig)
    head = (f"\n\n-------- Ursprüngliche Nachricht --------\nVon: {_hdr(orig, 'From')}\nDatum: {_hdr(orig, 'Date')}\n"
            f"Betreff: {_hdr(orig, 'Subject')}\nAn: {_hdr(orig, 'To')}\n\n")
    quoted = head + (text if forward else "\n".join("> " + ln for ln in text.splitlines()))
    hhead = _html.escape(head).replace("\n", "<br>")
    hquote = doc if doc else "<pre>" + _html.escape(text) + "</pre>"
    hhtml = f'<br><div>{hhead}</div><blockquote style="margin:0 0 0 .8ex;border-left:1px solid #ccc;padding-left:1ex">{hquote}</blockquote>'
    plain = msg.get_body(preferencelist=("plain",))
    rich = msg.get_body(preferencelist=("html",))
    try:
        if plain is not None:
            plain.set_content(plain.get_content() + quoted)
        if rich is not None:
            body = rich.get_content()
            body = re.sub(r"(?i)</body>", hhtml + "</body>", body, 1) if re.search(r"(?i)</body>", body) else body + hhtml
            rich.set_content(body, subtype="html")
        if plain is None and rich is None and not msg.is_multipart():
            msg.set_content(quoted.lstrip())
    except Exception as e:  # noqa: BLE001
        log.info("ActiveSync: Zitat nicht angefügt (%s)", e)
    if forward:
        atts = list(orig.iter_attachments())
        if atts:
            if msg.get_content_type() != "multipart/mixed":
                msg.make_mixed()
            for a in atts[:50]:
                msg.attach(a)
