"""🧭 Exchange Web Services (EWS) for N8 Mail – mail programs with an „Exchange (EWS)“ account (2.56).

``https://<host>/EWS/Exchange.asmx`` speaks SOAP like Exchange 2013 and works on the same data as ActiveSync and the
webmail (eas.Engine: Dovecot over IMAP with the webmail's master login, sending through the local Postfix):

* **Folders** – GetFolder, FindFolder, SyncFolderHierarchy, CreateFolder, UpdateFolder (rename), DeleteFolder, EmptyFolder.
* **Mail** – FindItem (pages, search), GetItem (MIME, body, attachments), SyncFolderItems, UpdateItem (read, flag, drafts),
  DeleteItem, MoveItem, CopyItem, MarkAllItemsAsRead, GetAttachment, CreateAttachment, DeleteAttachment.
* **Sending and drafts** – CreateItem (SendOnly / SendAndSaveCopy / SaveOnly), SendItem – with the limits of ActiveSync.
* **Automatic replies and rules** – Get/SetUserOofSettings, GetInboxRules / UpdateInboxRules (mailrules.py → Sieve).
* **Notifications** – pull subscriptions (Subscribe / GetEvents / Unsubscribe); ResolveNames from the own mailboxes.

Calendar and contacts stay with ActiveSync and CalDAV/CardDAV. Protocol: MS-OXWSCORE, MS-OXWSFOLD, MS-OXWSSYNC,
MS-OXWSMSG, MS-OXWSATT, MS-OXWSOOF, MS-OXWSRULES, MS-OXWSNTIF (Microsoft Open Specifications).
"""
from __future__ import annotations

import base64
import binascii
import email
import email.policy
import html as _html
import json
import logging
import math
import re
import secrets
import time
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import eas as E

log = logging.getLogger("n8m.ews")
NS_S = "http://schemas.xmlsoap.org/soap/envelope/"
NS_M = "http://schemas.microsoft.com/exchange/services/2006/messages"
NS_T = "http://schemas.microsoft.com/exchange/services/2006/types"
NS_E = "http://schemas.microsoft.com/exchange/services/2006/errors"
NS_AD = "http://schemas.microsoft.com/exchange/2010/Autodiscover"
NS_WSA = "http://www.w3.org/2005/08/addressing"
NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"
for _p, _n in (("s", NS_S), ("m", NS_M), ("t", NS_T), ("e", NS_E), ("a", NS_WSA), ("i", NS_XSI)):
    ET.register_namespace(_p, _n)
VERSION = "Exchange2013_SP1"
SCHEMAS = "Exchange2007, Exchange2007_SP1, Exchange2010, Exchange2010_SP1, Exchange2010_SP2, Exchange2013, Exchange2013_SP1"
MAX_BODY = 40 * 1024 * 1024
ROOT = "root"
DISTINGUISHED = {"msgfolderroot": ROOT, "root": ROOT, "inbox": "inbox", "sentitems": "sent", "drafts": "drafts",
                 "deleteditems": "trash", "junkemail": "junk"}
ID_RE = re.compile(r"^(m[0-9a-f]{12}):(\d{1,10})(?::(\d{1,4}))?$")


def M(tag: str) -> str:
    return f"{{{NS_M}}}{tag}"


def T(tag: str) -> str:
    return f"{{{NS_T}}}{tag}"


class EWSError(Exception):
    def __init__(self, code: str, text: str = ""):
        super().__init__(text or code)
        self.code, self.text = code, text or code


# ---------------------------------------------------------------- XML helpers
def ln(el) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def kids(el, name: Optional[str] = None) -> List[Any]:
    return [c for c in (list(el) if el is not None else []) if name is None or ln(c) == name]


def kid(el, *path: str):
    for name in path:
        if el is None:
            return None
        el = next((c for c in el if ln(c) == name), None)
    return el


def text(el, *path: str, default: str = "") -> str:
    k = kid(el, *path) if path else el
    return (k.text or "").strip() if k is not None and k.text is not None else default


def sub(parent, tag: str, value: Any = None, **attrs) -> ET.Element:
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if value is not None:
        el.text = "true" if value is True else "false" if value is False else str(value)
    return el


def parse(body: bytes):
    """(header, operation element) of a SOAP request."""
    if not body or len(body) > MAX_BODY:
        raise EWSError("ErrorInvalidRequest", "empty or too large")
    m = re.search(rb"<[A-Za-z_]", body)                 # a DTD can only stand in the prolog – before the first element
    up = body[:m.start() if m else len(body)].upper()
    if b"<!DOCTYPE" in up or b"<!ENTITY" in up:
        raise EWSError("ErrorInvalidRequest", "DTD not allowed")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise EWSError("ErrorSchemaValidation", "The request failed schema validation") from None
    if ln(root) != "Envelope":
        raise EWSError("ErrorInvalidRequest", "no SOAP envelope")
    b = kid(root, "Body")
    ops = kids(b)
    if not ops:
        raise EWSError("ErrorInvalidRequest", "no operation")
    return kid(root, "Header"), ops[0]


def envelope(resp: ET.Element) -> bytes:
    env = ET.Element(f"{{{NS_S}}}Envelope")
    h = sub(env, f"{{{NS_S}}}Header")
    sub(h, T("ServerVersionInfo"), MajorVersion=15, MinorVersion=0, MajorBuildNumber=1497, MinorBuildNumber=2, Version=VERSION)
    sub(env, f"{{{NS_S}}}Body").append(resp)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(env, encoding="utf-8", xml_declaration=False)


def fault(code: str, msg: str) -> bytes:
    env = ET.Element(f"{{{NS_S}}}Envelope")
    f = sub(sub(env, f"{{{NS_S}}}Body"), f"{{{NS_S}}}Fault")
    sub(f, "faultcode", "s:Client")
    sub(f, "faultstring", msg)
    d = sub(f, "detail")
    sub(d, f"{{{NS_E}}}ResponseCode", code)
    sub(d, f"{{{NS_E}}}Message", msg)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(env, encoding="utf-8")


def ews_time(ts: Optional[float]) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts if ts is not None else time.time()))


def parse_time(v: str) -> float:
    import datetime as dt
    v = (v or "").strip()
    if not v:
        raise ValueError("no time")
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(v)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()


def item_id(fid: str, uid: str, part: Optional[int] = None) -> str:
    raw = f"{fid}:{uid}" + (f":{part}" if part is not None else "")
    return base64.b64encode(raw.encode()).decode()


def split_id(v: str) -> Tuple[str, str, Optional[int]]:
    try:
        raw = base64.b64decode((v or "").strip() + "=" * (-len((v or "").strip()) % 4), validate=False).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise EWSError("ErrorInvalidIdMalformed", "Id is malformed.") from None
    m = ID_RE.fullmatch(raw)
    if not m:
        raise EWSError("ErrorInvalidIdMalformed", "Id is malformed.")
    return m.group(1), m.group(2), int(m.group(3)) if m.group(3) is not None else None


def change_key(flags: str) -> str:
    return base64.b64encode(("ck:" + "".join(sorted(re.findall(r"\\(\w+)", flags or "")))).encode()).decode()


def _walk(msg) -> List[Tuple[Any, Any]]:
    """(parent, part) in the order of msg.walk() – the index is the attachment number (like eas.Engine.attachment)."""
    out = [(None, msg)]

    def rec(p):
        if p.is_multipart():
            for c in p.get_payload():
                out.append((p, c))
                rec(c)
    rec(msg)
    return out


def _is_attachment(part) -> bool:
    if part.is_multipart():
        return False
    disp = part.get_content_disposition()
    return disp == "attachment" or (disp == "inline" and bool(part.get_filename())) or \
        (disp is None and bool(part.get_filename())) or part.get_content_type() == "message/rfc822"


def _mailbox(parent, tag: str, name: str, addr: str) -> None:
    mb = sub(sub(parent, tag), T("Mailbox"))
    if name:
        sub(mb, T("Name"), name)
    sub(mb, T("EmailAddress"), addr)
    sub(mb, T("RoutingType"), "SMTP")
    sub(mb, T("MailboxType"), "OneOff")


def _recips(parent, tag: str, value: str) -> None:
    lst = [(n, a) for n, a in getaddresses([value]) if "@" in a] if value else []
    if not lst:
        return
    el = sub(parent, tag)
    for n, a in lst:
        mb = sub(el, T("Mailbox"))
        if n:
            sub(mb, T("Name"), n)
        sub(mb, T("EmailAddress"), a)
        sub(mb, T("RoutingType"), "SMTP")
        sub(mb, T("MailboxType"), "OneOff")


def _addresses(el) -> List[Tuple[str, str]]:
    """Mailbox elements below el → [(name, address)]."""
    out = []
    for mb in el.iter() if el is not None else []:
        if ln(mb) == "Mailbox" or ln(mb) == "Address":
            a = text(mb, "EmailAddress")
            if "@" in a:
                out.append((text(mb, "Name"), a))
    return out


def _date_of(msg, idate: Optional[float]) -> Optional[float]:
    try:
        d = msg.get("Date")
        return parsedate_to_datetime(str(d)).timestamp() if d else idate
    except (TypeError, ValueError, IndexError):
        return idate


class Shape:
    """What the client wants of an item (ItemShape)."""

    def __init__(self, el, get: bool):
        base = text(el, "BaseShape") or "Default"
        self.fields = {f.get("FieldURI", "") for f in (el.iter() if el is not None else []) if ln(f) == "FieldURI"}
        self.idonly = base == "IdOnly" and not (self.fields - {"item:ItemId"})
        self.mime = text(el, "IncludeMimeContent").lower() == "true" or "item:MimeContent" in self.fields
        self.body_type = text(el, "BodyType") or "Best"
        self.body = (get and base in ("Default", "AllProperties")) or bool(self.fields & {"item:Body", "item:TextBody", "item:UniqueBody",
                                                                                          "item:NormalizedBody"})
        self.headers = base == "AllProperties" or "item:InternetMessageHeaders" in self.fields
        self.full = self.mime or self.body or self.headers or bool(self.fields & {"item:Attachments", "item:HasAttachments"})


# ---------------------------------------------------------------- the service of one request
class Service:
    def __init__(self, db, acct: "E.Account", user_id: Optional[int] = None, filters_changed: Optional[Callable[[], None]] = None):
        self.db, self.acct, self.user_id = db, acct, user_id
        self.filters_changed = filters_changed
        self.eng = E.Engine(db, acct, {"id": 0}, require_policy=False)

    # ------------------------------------------------------------ entry
    def handle(self, body: bytes) -> Tuple[int, bytes]:
        try:
            header, op = parse(body)
            if header is not None and any(ln(h) == "ExchangeImpersonation" for h in header):
                raise EWSError("ErrorImpersonationDenied", "Impersonation is not allowed on this server.")
            name = ln(op)
            fn = getattr(self, "op_" + name, None)
            if fn is None:
                return 500, fault("ErrorInvalidRequest", f"The operation {name} is not supported by N8 Mail.")
            return 200, envelope(fn(op))
        except EWSError as e:
            return 500, fault(e.code, e.text)
        finally:
            self.eng.close()

    # ------------------------------------------------------------ response helpers
    @staticmethod
    def _resp(op: str) -> Tuple[ET.Element, ET.Element]:
        r = ET.Element(M(op + "Response"))
        return r, sub(r, M("ResponseMessages"))

    @staticmethod
    def _ok(msgs, op: str, cls: str = "Success", code: str = "NoError") -> ET.Element:
        el = sub(msgs, M(op + "ResponseMessage"), ResponseClass=cls)
        sub(el, M("ResponseCode"), code)
        return el

    @staticmethod
    def _err(msgs, op: str, e: "EWSError") -> ET.Element:
        el = sub(msgs, M(op + "ResponseMessage"), ResponseClass="Error")
        sub(el, M("MessageText"), e.text)
        sub(el, M("ResponseCode"), e.code)
        sub(el, M("DescriptiveLinkKey"), 0)
        return el

    def _each(self, msgs, op: str, items, fn) -> None:
        for x in items:
            try:
                fn(x)
            except EWSError as e:
                self._err(msgs, op, e)
            except E.EASError as e:
                self._err(msgs, op, EWSError("ErrorItemNotFound" if "not found" in str(e) else "ErrorInternalServerError", str(e)))

    # ------------------------------------------------------------ folders
    def folders(self) -> Dict[str, Dict[str, Any]]:
        return {k: v for k, v in self.eng.folders().items() if "imap" in v}

    def fid_of(self, el) -> str:
        """FolderId / DistinguishedFolderId element → own folder id."""
        if el is None:
            raise EWSError("ErrorFolderNotFound", "The specified folder could not be found in the store.")
        fl = self.folders()
        if ln(el) == "DistinguishedFolderId":
            want = DISTINGUISHED.get(el.get("Id", ""))
            if want == ROOT:
                return ROOT
            fid = next((k for k, v in fl.items() if v["role"] == want), None) if want else None
            if not fid:
                raise EWSError("ErrorFolderNotFound", "The specified folder could not be found in the store.")
            return fid
        fid = el.get("Id", "")
        if fid == ROOT or fid in fl:
            return fid
        raise EWSError("ErrorFolderNotFound", "The specified folder could not be found in the store.")

    def folder_ids(self, container) -> List[Any]:
        return [c for c in kids(container) if ln(c) in ("FolderId", "DistinguishedFolderId")]

    def imap_of(self, fid: str) -> str:
        if fid == ROOT:
            raise EWSError("ErrorInvalidOperation", "The root folder holds no messages.")
        return self.folders()[fid]["imap"]

    def _parent(self, f: Dict[str, Any]) -> str:
        return ROOT if f["p"] == "0" else f["p"]

    def folder_el(self, parent, fid: str, tag: str = "Folder") -> ET.Element:
        fl = self.folders()
        el = sub(parent, T(tag))
        if fid == ROOT:
            sub(el, T("FolderId"), Id=ROOT, ChangeKey="AQAAAA==")
            sub(el, T("DisplayName"), "Oberste Ebene des Informationsspeichers")
            sub(el, T("TotalCount"), 0)
            sub(el, T("ChildFolderCount"), sum(1 for f in fl.values() if f["p"] == "0"))
            sub(el, T("UnreadCount"), 0)
            return el
        f = fl[fid]
        sub(el, T("FolderId"), Id=fid, ChangeKey=base64.b64encode(("fk:" + f["n"]).encode()).decode())
        sub(el, T("ParentFolderId"), Id=self._parent(f), ChangeKey="AQAAAA==")
        sub(el, T("FolderClass"), "IPF.Note")
        sub(el, T("DisplayName"), f["n"])
        total, unread = self.counts(f["imap"])
        sub(el, T("TotalCount"), total)
        sub(el, T("ChildFolderCount"), sum(1 for g in fl.values() if g["p"] == fid))
        sub(el, T("UnreadCount"), unread)
        return el

    def counts(self, imap: str) -> Tuple[int, int]:
        m = self.eng.mail()
        if hasattr(m, "counts"):
            try:
                return m.counts(imap)
            except Exception:  # noqa: BLE001
                pass
        _, items = m.items(imap, None)
        return len(items), sum(1 for v in items.values() if "r" not in v)

    def op_GetFolder(self, req) -> ET.Element:
        r, msgs = self._resp("GetFolder")

        def one(el):
            fid = self.fid_of(el)
            m = self._ok(msgs, "GetFolder")
            self.folder_el(sub(m, M("Folders")), fid)
        self._each(msgs, "GetFolder", self.folder_ids(kid(req, "FolderIds")), one)
        return r

    def _children(self, fid: str, deep: bool) -> List[str]:
        fl = self.folders()
        parent = "0" if fid == ROOT else fid
        out = []
        for k, v in fl.items():
            if v["p"] == parent:
                out.append(k)
                if deep:
                    out.extend(self._children(k, True))
        return out

    def op_FindFolder(self, req) -> ET.Element:
        r, msgs = self._resp("FindFolder")
        deep = req.get("Traversal", "Shallow") == "Deep"

        def one(el):
            fid = self.fid_of(el)
            ids = self._children(fid, deep)
            m = self._ok(msgs, "FindFolder")
            rf = sub(m, M("RootFolder"), TotalItemsInView=len(ids), IncludesLastItemInRange="true")
            fs = sub(rf, T("Folders"))
            for k in ids:
                self.folder_el(fs, k)
        self._each(msgs, "FindFolder", self.folder_ids(kid(req, "ParentFolderIds")), one)
        return r

    def op_CreateFolder(self, req) -> ET.Element:
        r, msgs = self._resp("CreateFolder")
        try:
            pid = self.fid_of(self.folder_ids(kid(req, "ParentFolderId"))[0] if self.folder_ids(kid(req, "ParentFolderId")) else None)
        except EWSError as e:
            self._err(msgs, "CreateFolder", e)
            return r

        def one(el):
            name = text(el, "DisplayName")
            if not name or not E.FOLDER_OK.fullmatch(name) or "/" in name or "." in name:
                raise EWSError("ErrorInvalidFolderId" if not name else "ErrorFolderSave", "Invalid folder name.")
            fl = self.folders()
            sep = next((f["sep"] for f in fl.values() if f.get("sep")), "/")
            imap = E.utf7_encode(name) if pid == ROOT else fl[pid]["imap"] + sep + E.utf7_encode(name)
            if any(f["imap"] == imap for f in fl.values()):
                raise EWSError("ErrorFolderExists", "A folder with the specified name already exists.")
            self.eng.mail().create(imap)
            self.eng._folders = None
            m = self._ok(msgs, "CreateFolder")
            f = sub(sub(m, M("Folders")), T("Folder"))
            sub(f, T("FolderId"), Id=E.folder_id(imap), ChangeKey="AQAAAA==")
        self._each(msgs, "CreateFolder", [c for c in kids(kid(req, "Folders"))], one)
        return r

    def op_DeleteFolder(self, req) -> ET.Element:
        r, msgs = self._resp("DeleteFolder")

        def one(el):
            fid = self.fid_of(el)
            f = self.folders().get(fid)
            if fid == ROOT or not f or f.get("role"):
                raise EWSError("ErrorDeleteDistinguishedFolder", "Distinguished folders cannot be deleted.")
            self.eng.mail().delete_folder(f["imap"])
            self.eng._folders = None
            self._ok(msgs, "DeleteFolder")
        self._each(msgs, "DeleteFolder", self.folder_ids(kid(req, "FolderIds")), one)
        return r

    def op_UpdateFolder(self, req) -> ET.Element:
        r, msgs = self._resp("UpdateFolder")

        def one(ch):
            fid = self.fid_of(next(iter(self.folder_ids(ch)), None))
            f = self.folders().get(fid)
            if fid == ROOT or not f:
                raise EWSError("ErrorFolderNotFound", "The specified folder could not be found in the store.")
            name = ""
            for st in kids(kid(ch, "Updates"), "SetFolderField"):
                fu = kid(st, "FieldURI")
                if fu is not None and fu.get("FieldURI") == "folder:DisplayName":
                    name = text(next((c for c in kids(st) if ln(c) != "FieldURI"), None), "DisplayName")
            if name:
                if f.get("role"):
                    raise EWSError("ErrorCannotRenameOrMoveDistinguishedFolder", "Distinguished folders cannot be renamed.")
                if not E.FOLDER_OK.fullmatch(name) or "/" in name or "." in name:
                    raise EWSError("ErrorFolderSave", "Invalid folder name.")
                head = f["imap"][:-len(f["imap"].rsplit(f["sep"], 1)[-1])] if f["sep"] and f["sep"] in f["imap"] else ""
                new = head + E.utf7_encode(name)
                self.eng.mail().rename(f["imap"], new)
                self.eng._fmap_rename(f["imap"], new, fid)
                self.eng._folders = None
            m = self._ok(msgs, "UpdateFolder")
            sub(sub(sub(m, M("Folders")), T("Folder")), T("FolderId"), Id=fid, ChangeKey="AQAAAA==")
        self._each(msgs, "UpdateFolder", kids(kid(req, "FolderChanges"), "FolderChange"), one)
        return r

    def op_EmptyFolder(self, req) -> ET.Element:
        r, msgs = self._resp("EmptyFolder")
        hard = req.get("DeleteType", "HardDelete") == "HardDelete"

        def one(el):
            fid = self.fid_of(el)
            imap = self.imap_of(fid)
            m = self.eng.mail()
            uids = m.all_uids(imap)
            trash = m.role("trash")
            if hard or imap == trash:
                m.expunge(imap, uids)
            else:
                for u in uids:
                    m.move(imap, u, trash)
            self._ok(msgs, "EmptyFolder")
        self._each(msgs, "EmptyFolder", self.folder_ids(kid(req, "FolderIds")), one)
        return r

    # ------------------------------------------------------------ items: reading
    def _meta(self, imap: str, uids: List[str], full: bool) -> Dict[str, Tuple[Any, str, Optional[float], int, Optional[bytes]]]:
        m = self.eng.mail()
        out = {}
        if not full and hasattr(m, "headers"):
            for u, (hdr, fl, idate, size) in m.headers(imap, uids).items():
                out[u] = (email.message_from_bytes(hdr, policy=email.policy.default), fl, idate, size, None)
            return out
        for u, (raw, fl, idate) in m.fetch(imap, uids).items():
            out[u] = (email.message_from_bytes(raw, policy=email.policy.default), fl, idate, len(raw), raw)
        return out

    def message_el(self, parent, fid: str, uid: str, data, shape: Shape, tag: str = "Message") -> ET.Element:
        msg, flags, idate, size, raw = data
        el = sub(parent, T(tag))
        if shape.mime and raw is not None:
            sub(el, T("MimeContent"), base64.b64encode(raw).decode(), CharacterSet="UTF-8")
        sub(el, T("ItemId"), Id=item_id(fid, uid), ChangeKey=change_key(flags))
        if shape.idonly:
            return el
        sub(el, T("ParentFolderId"), Id=fid, ChangeKey="AQAAAA==")
        sub(el, T("ItemClass"), "IPM.Note")
        sub(el, T("Subject"), E._hdr(msg, "Subject"))
        sub(el, T("Sensitivity"), "Normal")
        atts = []
        plain = doc = ""
        if raw is not None:
            plain, doc = E._text_of(msg)
            atts = [(i, p) for i, (_, p) in enumerate(_walk(msg)) if i and _is_attachment(p)]
        if shape.body and raw is not None:
            if shape.body_type == "Text" or (shape.body_type == "Best" and not doc):
                sub(el, T("Body"), plain, BodyType="Text")
            else:
                sub(el, T("Body"), doc or "<html><body><pre>" + _html.escape(plain) + "</pre></body></html>", BodyType="HTML")
        if atts:
            a_el = sub(el, T("Attachments"))
            for i, p in atts:
                fa = sub(a_el, T("FileAttachment"))
                sub(fa, T("AttachmentId"), Id=item_id(fid, uid, i))
                sub(fa, T("Name"), p.get_filename() or ("Nachricht.eml" if p.get_content_type() == "message/rfc822" else f"Anhang-{i}"))
                sub(fa, T("ContentType"), p.get_content_type())
                if p.get("Content-ID"):
                    sub(fa, T("ContentId"), str(p.get("Content-ID")).strip("<>"))
                payload = p.get_payload(decode=True) or b""
                sub(fa, T("Size"), len(payload))
                sub(fa, T("IsInline"), p.get_content_disposition() == "inline")
        sub(el, T("DateTimeReceived"), ews_time(idate))
        sub(el, T("Size"), size)
        imp = (E._hdr(msg, "Importance") or "").lower()
        prio = E._hdr(msg, "X-Priority")[:1]
        sub(el, T("Importance"), "High" if imp == "high" or prio in ("1", "2") else "Low" if imp == "low" or prio in ("4", "5") else "Normal")
        if E._hdr(msg, "In-Reply-To"):
            sub(el, T("InReplyTo"), E._hdr(msg, "In-Reply-To"))
        sub(el, T("IsSubmitted"), "\\Draft" not in flags)
        sub(el, T("IsDraft"), "\\Draft" in flags)
        frm = getaddresses([E._hdr(msg, "From")]) if E._hdr(msg, "From") else []
        mine = {a.lower() for a in self.acct.addresses or [self.acct.address]}
        sub(el, T("IsFromMe"), bool(frm and frm[0][1].lower() in mine))
        sub(el, T("IsResend"), False)
        sub(el, T("IsUnmodified"), "\\Draft" not in flags)
        if shape.headers:
            hs = sub(el, T("InternetMessageHeaders"))
            for k, v in msg.items():
                sub(hs, T("InternetMessageHeader"), re.sub(r"[\r\n]+\s*", " ", str(v)), HeaderName=k)
        sent = _date_of(msg, idate)
        sub(el, T("DateTimeSent"), ews_time(sent))
        sub(el, T("DateTimeCreated"), ews_time(idate))
        sub(el, T("DisplayCc"), ", ".join(n or a for n, a in getaddresses([E._hdr(msg, "Cc")])) if E._hdr(msg, "Cc") else "")
        sub(el, T("DisplayTo"), ", ".join(n or a for n, a in getaddresses([E._hdr(msg, "To")])) if E._hdr(msg, "To") else "")
        has = bool(atts) if raw is not None else E._hdr(msg, "Content-Type").lower().startswith("multipart/mixed")
        sub(el, T("HasAttachments"), has)
        sub(el, T("LastModifiedTime"), ews_time(idate))
        fl = sub(el, T("Flag"))
        sub(fl, T("FlagStatus"), "Flagged" if "\\Flagged" in flags else "NotFlagged")
        if plain:
            sub(el, T("Preview"), re.sub(r"\s+", " ", plain).strip()[:255])
        if frm:
            _mailbox(el, T("Sender"), frm[0][0], frm[0][1])
        _recips(el, T("ToRecipients"), E._hdr(msg, "To"))
        _recips(el, T("CcRecipients"), E._hdr(msg, "Cc"))
        _recips(el, T("BccRecipients"), E._hdr(msg, "Bcc"))
        sub(el, T("IsReadReceiptRequested"), bool(E._hdr(msg, "Disposition-Notification-To")))
        sub(el, T("ConversationTopic"), re.sub(r"(?i)^((re|aw|wg|fwd?)\s*:\s*)+", "", E._hdr(msg, "Subject")))
        if frm:
            _mailbox(el, T("From"), frm[0][0], frm[0][1])
        if E._hdr(msg, "Message-ID"):
            sub(el, T("InternetMessageId"), E._hdr(msg, "Message-ID"))
        sub(el, T("IsRead"), "\\Seen" in flags)
        if E._hdr(msg, "References"):
            sub(el, T("References"), E._hdr(msg, "References"))
        _recips(el, T("ReplyTo"), E._hdr(msg, "Reply-To"))
        return el

    def _uids(self, imap: str) -> List[str]:
        return sorted(self.eng.mail().all_uids(imap), key=int, reverse=True)

    def op_FindItem(self, req) -> ET.Element:
        r, msgs = self._resp("FindItem")
        shape = Shape(kid(req, "ItemShape"), get=False)
        view = kid(req, "IndexedPageItemView")
        view = view if view is not None else kid(req, "FractionalPageItemView")
        try:
            limit = max(1, min(1000, int(view.get("MaxEntriesReturned", "1000")))) if view is not None else 1000
            offset = max(0, int(view.get("Offset", "0"))) if view is not None and ln(view) == "IndexedPageItemView" else 0
        except ValueError:
            limit, offset = 1000, 0
        end = view is not None and view.get("BasePoint") == "End"
        asc = any(f.get("Order") == "Ascending" for f in kids(kid(req, "SortOrder")))
        query = text(req, "QueryString")
        restr = kid(req, "Restriction")

        def one(el):
            fid = self.fid_of(el)
            m = self._ok(msgs, "FindItem")
            if fid == ROOT or req.get("Traversal") == "Associated":
                rf = sub(m, M("RootFolder"), IndexedPagingOffset=0, TotalItemsInView=0, IncludesLastItemInRange="true")
                sub(rf, T("Items"))
                return
            imap = self.imap_of(fid)
            uids = self._filter(imap, query, restr)
            if asc:
                uids = uids[::-1]
            total = len(uids)
            start = max(0, total - offset - limit) if end else offset
            page = uids[start:start + limit]
            rf = sub(m, M("RootFolder"), IndexedPagingOffset=start + len(page), TotalItemsInView=total,
                     IncludesLastItemInRange="true" if start + len(page) >= total else "false")
            items = sub(rf, T("Items"))
            meta = self._meta(imap, page, shape.full) if page else {}
            for u in page:
                if u in meta:
                    self.message_el(items, fid, u, meta[u], shape)
        self._each(msgs, "FindItem", self.folder_ids(kid(req, "ParentFolderIds")), one)
        return r

    def _filter(self, imap: str, query: str, restr) -> List[str]:
        m = self.eng.mail()
        words = query.strip()
        read: Optional[bool] = None
        since: Optional[float] = None
        if restr is not None:
            for x in restr.iter():
                n = ln(x)
                if n == "Contains":
                    words = words or kid(x, "Constant").get("Value", "") if kid(x, "Constant") is not None else words
                elif n in ("IsEqualTo", "IsNotEqualTo", "IsGreaterThan", "IsGreaterThanOrEqualTo"):
                    fu = kid(x, "FieldURI")
                    c = kid(x, "FieldURIOrConstant", "Constant")
                    if fu is None or c is None:
                        continue
                    if fu.get("FieldURI") == "message:IsRead" and n in ("IsEqualTo", "IsNotEqualTo"):
                        read = (c.get("Value", "").lower() == "true") == (n == "IsEqualTo")
                    elif fu.get("FieldURI") == "item:DateTimeReceived" and n.startswith("IsGreaterThan"):
                        try:
                            since = parse_time(c.get("Value", ""))
                        except ValueError:
                            pass
        if words:
            uids = sorted(m.search(imap, words, 1000), key=int, reverse=True)
        else:
            uids = self._uids(imap)
        if read is not None or since is not None:
            import datetime as dt
            _, items = m.items(imap, dt.datetime.fromtimestamp(since, dt.timezone.utc) if since else None)
            uids = [u for u in uids if u in items and (read is None or ("r" in items[u]) == read)]
        return uids

    def _ids(self, container, tag: str = "ItemId") -> List[Any]:
        return [c for c in kids(container) if ln(c) == tag]

    def _load(self, el) -> Tuple[str, str, str]:
        fid, uid, _ = split_id(el.get("Id", ""))
        f = self.folders().get(fid)
        if not f:
            raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
        return fid, uid, f["imap"]

    def op_GetItem(self, req) -> ET.Element:
        r, msgs = self._resp("GetItem")
        shape = Shape(kid(req, "ItemShape"), get=True)

        def one(el):
            fid, uid, imap = self._load(el)
            meta = self._meta(imap, [uid], True)
            if uid not in meta:
                raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
            m = self._ok(msgs, "GetItem")
            self.message_el(sub(m, M("Items")), fid, uid, meta[uid], shape)
        self._each(msgs, "GetItem", self._ids(kid(req, "ItemIds")), one)
        return r

    # ------------------------------------------------------------ sync state
    def _state_get(self, folder: str, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        rows = self.db.q("SELECT data FROM ews_state WHERE username = ? AND folder = ? AND token = ?", (self.acct.username, folder, token))
        if not rows:
            raise EWSError("ErrorInvalidSyncStateData", "Synchronization state data is corrupt or otherwise invalid.")
        return json.loads(rows[0]["data"])

    def _state_put(self, folder: str, data: Dict[str, Any]) -> str:
        token = base64.b64encode(f"n8:{folder}:".encode() + secrets.token_bytes(12)).decode()
        now = time.time()
        old = self.db.q("SELECT id FROM ews_state WHERE username = ? AND folder = ? ORDER BY created DESC LIMIT -1 OFFSET 9",
                        (self.acct.username, folder))
        st = [("INSERT INTO ews_state(username, folder, token, data, created) VALUES(?,?,?,?,?)",
               (self.acct.username, folder, token, json.dumps(data, separators=(",", ":")), now)),
              ("DELETE FROM ews_state WHERE created < ? AND folder != '__sub'", (now - 60 * 86400,))]
        st += [("DELETE FROM ews_state WHERE id = ?", (r["id"],)) for r in old]
        self.db.tx(st)
        return token

    def op_SyncFolderItems(self, req) -> ET.Element:
        r, msgs = self._resp("SyncFolderItems")
        shape = Shape(kid(req, "ItemShape"), get=False)
        try:
            fid = self.fid_of(next(iter(self.folder_ids(kid(req, "SyncFolderId"))), None))
            imap = self.imap_of(fid)
            state = self._state_get(fid, text(req, "SyncState"))
            try:
                mx = max(1, min(512, int(text(req, "MaxChangesReturned") or 100)))
            except ValueError:
                mx = 100
            uidv, now = self.eng.mail().items(imap, None)
            old: Dict[str, str] = dict(state["items"]) if state else {}
            if state and state.get("uidv") != uidv:
                gone, old = list(old), {}
            else:
                gone = [u for u in old if u not in now]
            changed = [u for u in now if u in old and now[u] != old[u]]
            new = sorted((u for u in now if u not in old), key=int, reverse=True)
            todo = [("del", u) for u in gone] + [("chg", u) for u in changed] + [("new", u) for u in new]
            batch, rest = todo[:mx], todo[mx:]
            need = [u for k, u in batch if k == "new" or (k == "chg" and not shape.idonly)]
            meta = self._meta(imap, need, shape.full) if need and not shape.idonly else {}
            m = self._ok(msgs, "SyncFolderItems")
            items = dict(old) if not (state and state.get("uidv") != uidv) else {}
            if state and state.get("uidv") != uidv:
                items = {}
            ch_el = ET.Element(M("Changes"))
            for k, u in batch:
                if k == "del":
                    items.pop(u, None)
                    sub(sub(ch_el, T("Delete")), T("ItemId"), Id=item_id(fid, u), ChangeKey="AQAAAA==")
                    continue
                items[u] = now[u]
                if k == "chg" and old.get(u, "").replace("r", "") == now[u].replace("r", ""):
                    rc = sub(ch_el, T("ReadFlagChange"))
                    sub(rc, T("ItemId"), Id=item_id(fid, u), ChangeKey=change_key("\\Seen" if "r" in now[u] else ""))
                    sub(rc, T("IsRead"), "r" in now[u])
                    continue
                wrap = sub(ch_el, T("Create" if k == "new" else "Update"))
                flags = ("\\Seen " if "r" in now[u] else "") + ("\\Flagged" if "f" in now[u] else "")
                if shape.idonly or u not in meta:
                    msg_el = sub(wrap, T("Message"))
                    sub(msg_el, T("ItemId"), Id=item_id(fid, u), ChangeKey=change_key(flags))
                    if not shape.idonly:
                        sub(msg_el, T("IsRead"), "r" in now[u])
                else:
                    self.message_el(wrap, fid, u, meta[u], shape)
            sub(m, M("SyncState"), self._state_put(fid, {"uidv": uidv, "items": items}))
            sub(m, M("IncludesLastItemInRange"), not rest)
            m.append(ch_el)
        except EWSError as e:
            self._err(msgs, "SyncFolderItems", e)
        return r

    def op_SyncFolderHierarchy(self, req) -> ET.Element:
        r, msgs = self._resp("SyncFolderHierarchy")
        try:
            state = self._state_get("__h", text(req, "SyncState"))
            old = state["f"] if state else {}
            now = {k: [v["n"], self._parent(v)] for k, v in self.folders().items()}
            m = self._ok(msgs, "SyncFolderHierarchy")
            sub(m, M("SyncState"), self._state_put("__h", {"f": now}))
            sub(m, M("IncludesLastFolderInRange"), True)
            ch = sub(m, M("Changes"))
            order = sorted(now, key=lambda k: (now[k][1] != ROOT, k))
            for k in order:
                if k not in old:
                    self.folder_el(sub(ch, T("Create")), k)
                elif old[k] != now[k]:
                    self.folder_el(sub(ch, T("Update")), k)
            for k in old:
                if k not in now:
                    sub(sub(ch, T("Delete")), T("FolderId"), Id=k, ChangeKey="AQAAAA==")
        except EWSError as e:
            self._err(msgs, "SyncFolderHierarchy", e)
        return r

    # ------------------------------------------------------------ items: changing
    def op_UpdateItem(self, req) -> ET.Element:
        r, msgs = self._resp("UpdateItem")
        disp = req.get("MessageDisposition", "SaveOnly")

        def one(ch):
            idel = kid(ch, "ItemId")
            if idel is None:
                raise EWSError("ErrorInvalidIdMalformed", "Id is malformed.")
            fid, uid, imap = self._load(idel)
            m = self.eng.mail()
            rewrite: List[Tuple[str, str, Any]] = []
            for up in kids(kid(ch, "Updates")):
                fu = next((c for c in kids(up) if ln(c) in ("FieldURI", "IndexedFieldURI", "ExtendedFieldURI")), None)
                field = fu.get("FieldURI", "") if fu is not None else ""
                val = next((c for c in kids(up) if ln(c) not in ("FieldURI", "IndexedFieldURI", "ExtendedFieldURI")), None)
                kind = ln(up)
                if field == "message:IsRead":
                    m.flag(imap, uid, seen=(text(val, "IsRead").lower() == "true") if kind == "SetItemField" else False)
                elif field == "item:Flag":
                    on = kind == "SetItemField" and text(val, "Flag", "FlagStatus") == "Flagged"
                    m.flag(imap, uid, flagged=on)
                elif field in ("item:Subject", "item:Body", "message:ToRecipients", "message:CcRecipients", "message:BccRecipients",
                               "item:Importance", "message:From", "message:IsReadReceiptRequested"):
                    rewrite.append((kind, field, val))
                # categories, reminders, extended properties: not kept by this server – ignored like Exchange ignores unknown props
            new_uid = uid
            if rewrite:
                new_uid = self._rewrite(fid, uid, imap, lambda msg: self._apply_fields(msg, rewrite))
            if disp in ("SendOnly", "SendAndSaveCopy"):
                self._send_stored(imap, new_uid, disp == "SendAndSaveCopy")
                out = self._ok(msgs, "UpdateItem")
                sub(out, M("Items"))
                return
            out = self._ok(msgs, "UpdateItem")
            fl = self._flags(imap, new_uid)
            it = sub(sub(out, M("Items")), T("Message"))
            sub(it, T("ItemId"), Id=item_id(fid, new_uid), ChangeKey=change_key(fl))
            sub(out, M("ConflictResults")).append(_count(0))
        self._each(msgs, "UpdateItem", kids(kid(req, "ItemChanges"), "ItemChange"), one)
        return r

    def _flags(self, imap: str, uid: str) -> str:
        it = self.eng.mail().items(imap, None)[1].get(uid, "")
        return ("\\Seen " if "r" in it else "") + ("\\Flagged" if "f" in it else "")

    def _apply_fields(self, msg: EmailMessage, changes) -> None:
        for kind, field, val in changes:
            if field == "item:Subject":
                del msg["Subject"]
                if kind == "SetItemField":
                    msg["Subject"] = text(val, "Subject")
            elif field == "item:Body":
                b = kid(val, "Body")
                _set_body(msg, (b.text or "") if b is not None else "", (b.get("BodyType") if b is not None else "Text") == "HTML")
            elif field in ("message:ToRecipients", "message:CcRecipients", "message:BccRecipients"):
                h = {"message:ToRecipients": "To", "message:CcRecipients": "Cc", "message:BccRecipients": "Bcc"}[field]
                cur = getaddresses([E._hdr(msg, h)]) if (kind == "AppendToItemField" and E._hdr(msg, h)) else []
                lst = cur + _addresses(val) if kind != "DeleteItemField" else []
                del msg[h]
                if lst:
                    msg[h] = ", ".join(formataddr(x) for x in lst)
            elif field == "item:Importance":
                del msg["Importance"]
                del msg["X-Priority"]
                v = text(val, "Importance") if kind == "SetItemField" else ""
                if v in ("High", "Low"):
                    msg["Importance"] = v.lower()
                    msg["X-Priority"] = "1" if v == "High" else "5"
            elif field == "message:From":
                del msg["From"]
                a = _addresses(val)
                if a and kind == "SetItemField":
                    msg["From"] = formataddr(a[0])
            elif field == "message:IsReadReceiptRequested":
                del msg["Disposition-Notification-To"]
                if kind == "SetItemField" and text(val, "IsReadReceiptRequested").lower() == "true":
                    msg["Disposition-Notification-To"] = self.acct.address

    def _rewrite(self, fid: str, uid: str, imap: str, fn: Callable[[EmailMessage], None]) -> str:
        """IMAP messages cannot change – store the changed one and remove the old (drafts are edited like this)."""
        m = self.eng.mail()
        got = m.fetch(imap, [uid])
        if uid not in got:
            raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
        raw, flags, _ = got[uid]
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        fn(msg)
        keep = " ".join(f for f in ("\\Seen", "\\Draft", "\\Flagged", "\\Answered") if f in flags)
        new = self._append(imap, msg.as_bytes(), f"({keep})")
        m.expunge(imap, [uid])
        return new

    def _append(self, imap: str, raw: bytes, flags: str) -> str:
        m = self.eng.mail()
        before = set(m.all_uids(imap))
        uid = m.append(imap, raw, flags)
        if uid:
            return str(uid)
        after = [u for u in m.all_uids(imap) if u not in before]
        if not after:
            raise EWSError("ErrorItemSave", "The item could not be saved.")
        return max(after, key=int)

    def _send(self, raw: bytes, save: bool) -> None:
        try:
            self.eng.send(raw, save)
        except E.SendFailed as e:
            code = {107: "ErrorInvalidRecipients", 115: "ErrorMessageSizeExceeded" if "large" in str(e) else "ErrorSubmissionQuotaExceeded",
                    110: "ErrorMessageSubmissionBlocked"}.get(e.status, "ErrorMessageSubmissionBlocked")
            raise EWSError(code, str(e)) from None

    def _send_stored(self, imap: str, uid: str, save: bool) -> None:
        m = self.eng.mail()
        got = m.fetch(imap, [uid])
        if uid not in got:
            raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
        self._send(got[uid][0], save)
        if imap == m.role("drafts"):
            m.expunge(imap, [uid])

    def op_CreateItem(self, req) -> ET.Element:
        r, msgs = self._resp("CreateItem")
        disp = req.get("MessageDisposition", "SaveOnly")
        saved = self.folder_ids(kid(req, "SavedItemFolderId"))

        def one(it):
            if ln(it) != "Message":
                raise EWSError("ErrorUnsupportedTypeForConversion", "N8 Mail keeps calendar and contacts in CalDAV/CardDAV and ActiveSync – EWS takes mail only.")
            raw = self._mime_of(it)
            if disp in ("SendOnly", "SendAndSaveCopy"):
                self._send(raw, disp == "SendAndSaveCopy")
                out = self._ok(msgs, "CreateItem")
                sub(out, M("Items"))
                return
            fid = self.fid_of(saved[0]) if saved else self.fid_of(ET.Element("DistinguishedFolderId", {"Id": "drafts"}))
            imap = self.imap_of(fid)
            is_draft = self.folders()[fid].get("role") == "drafts" or text(it, "IsDraft").lower() == "true" or not saved
            flags = "(\\Seen \\Draft)" if is_draft else ("(\\Seen)" if text(it, "IsRead").lower() != "false" else "()")
            uid = self._append(imap, raw, flags)
            out = self._ok(msgs, "CreateItem")
            msg_el = sub(sub(out, M("Items")), T("Message"))
            sub(msg_el, T("ItemId"), Id=item_id(fid, uid), ChangeKey=change_key(flags))
            atts = kid(it, "Attachments")
            if atts is not None and len(atts):
                msg = email.message_from_bytes(raw, policy=email.policy.default)
                a_el = sub(msg_el, T("Attachments"))
                for i, (_, p) in enumerate(_walk(msg)):
                    if i and _is_attachment(p):
                        fa = sub(a_el, T("FileAttachment"))
                        sub(fa, T("AttachmentId"), Id=item_id(fid, uid, i), RootItemId=item_id(fid, uid), RootItemChangeKey=change_key(flags))
        self._each(msgs, "CreateItem", kids(kid(req, "Items")), one)
        return r

    def _mime_of(self, it) -> bytes:
        mc = kid(it, "MimeContent")
        if mc is not None and (mc.text or "").strip():
            try:
                return base64.b64decode(mc.text.strip())
            except (binascii.Error, ValueError):
                raise EWSError("ErrorMimeContentInvalid", "The MIME content is invalid.") from None
        msg = EmailMessage()
        frm = _addresses(kid(it, "From"))
        msg["From"] = formataddr(frm[0]) if frm else (formataddr((self.acct.name, self.acct.address)) if self.acct.name else self.acct.address)
        for tag, h in (("ToRecipients", "To"), ("CcRecipients", "Cc"), ("BccRecipients", "Bcc"), ("ReplyTo", "Reply-To")):
            lst = _addresses(kid(it, tag))
            if lst:
                msg[h] = ", ".join(formataddr(x) for x in lst)
        msg["Subject"] = text(it, "Subject")
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=self.acct.address.split("@")[-1])
        for tag, h in (("InReplyTo", "In-Reply-To"), ("References", "References")):
            if text(it, tag):
                msg[h] = text(it, tag)
        if text(it, "Importance") in ("High", "Low"):
            msg["Importance"] = text(it, "Importance").lower()
            msg["X-Priority"] = "1" if text(it, "Importance") == "High" else "5"
        if text(it, "IsReadReceiptRequested").lower() == "true":
            msg["Disposition-Notification-To"] = self.acct.address
        b = kid(it, "Body")
        _set_body(msg, (b.text or "") if b is not None else "", b is not None and b.get("BodyType") == "HTML")
        for fa in kids(kid(it, "Attachments"), "FileAttachment"):
            _add_attachment(msg, fa)
        return msg.as_bytes()

    def op_SendItem(self, req) -> ET.Element:
        r, msgs = self._resp("SendItem")
        save = req.get("SaveItemToFolder", "true").lower() == "true"

        def one(el):
            fid, uid, imap = self._load(el)
            self._send_stored(imap, uid, save)
            self._ok(msgs, "SendItem")
        self._each(msgs, "SendItem", self._ids(kid(req, "ItemIds")), one)
        return r

    def op_DeleteItem(self, req) -> ET.Element:
        r, msgs = self._resp("DeleteItem")
        hard = req.get("DeleteType", "MoveToDeletedItems") == "HardDelete"

        def one(el):
            fid, uid, imap = self._load(el)
            m = self.eng.mail()
            trash = m.role("trash")
            if uid not in m.items(imap, None)[1]:
                raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
            if hard or imap == trash or req.get("DeleteType") == "SoftDelete" and imap == trash:
                m.expunge(imap, [uid])
            else:
                m.move(imap, uid, trash)
            self._ok(msgs, "DeleteItem")
        self._each(msgs, "DeleteItem", self._ids(kid(req, "ItemIds")), one)
        return r

    def _move_copy(self, req, op: str) -> ET.Element:
        r, msgs = self._resp(op)
        try:
            dest = self.fid_of(next(iter(self.folder_ids(kid(req, "ToFolderId"))), None))
            dimap = self.imap_of(dest)
        except EWSError as e:
            self._err(msgs, op, e)
            return r

        def one(el):
            fid, uid, imap = self._load(el)
            m = self.eng.mail()
            if uid not in m.items(imap, None)[1]:
                raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
            if op == "MoveItem":
                nu = m.move(imap, uid, dimap) if imap != dimap else uid
            else:
                nu = m.copy(imap, uid, dimap) if hasattr(m, "copy") else None
                if nu is None and not hasattr(m, "copy"):
                    nu = self._append(dimap, m.fetch(imap, [uid])[uid][0], "(\\Seen)")
            out = self._ok(msgs, op)
            items = sub(out, M("Items"))
            if nu:
                sub(sub(items, T("Message")), T("ItemId"), Id=item_id(dest, str(nu)), ChangeKey="AQAAAA==")
        self._each(msgs, op, self._ids(kid(req, "ItemIds")), one)
        return r

    def op_MoveItem(self, req) -> ET.Element:
        return self._move_copy(req, "MoveItem")

    def op_CopyItem(self, req) -> ET.Element:
        return self._move_copy(req, "CopyItem")

    def op_MarkAllItemsAsRead(self, req) -> ET.Element:
        r, msgs = self._resp("MarkAllItemsAsRead")
        on = text(req, "ReadFlag").lower() != "false"

        def one(el):
            imap = self.imap_of(self.fid_of(el))
            m = self.eng.mail()
            for u, fl in m.items(imap, None)[1].items():
                if ("r" in fl) != on:
                    m.flag(imap, u, seen=on)
            self._ok(msgs, "MarkAllItemsAsRead")
        self._each(msgs, "MarkAllItemsAsRead", self.folder_ids(kid(req, "FolderIds")), one)
        return r

    # ------------------------------------------------------------ attachments
    def op_GetAttachment(self, req) -> ET.Element:
        r, msgs = self._resp("GetAttachment")

        def one(el):
            fid, uid, part = split_id(el.get("Id", ""))
            f = self.folders().get(fid)
            if not f or part is None:
                raise EWSError("ErrorInvalidAttachmentId", "The attachment id is invalid.")
            got = self.eng.mail().fetch(f["imap"], [uid])
            if uid not in got:
                raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")
            parts = _walk(email.message_from_bytes(got[uid][0], policy=email.policy.default))
            if part >= len(parts) or not _is_attachment(parts[part][1]):
                raise EWSError("ErrorInvalidAttachmentId", "The attachment id is invalid.")
            p = parts[part][1]
            data = p.get_payload(decode=True)
            if data is None and p.get_content_type() == "message/rfc822":
                data = p.get_payload()[0].as_bytes() if p.get_payload() else b""
            out = self._ok(msgs, "GetAttachment")
            fa = sub(sub(out, M("Attachments")), T("FileAttachment"))
            sub(fa, T("AttachmentId"), Id=el.get("Id", ""))
            sub(fa, T("Name"), p.get_filename() or f"Anhang-{part}")
            sub(fa, T("ContentType"), p.get_content_type())
            if p.get("Content-ID"):
                sub(fa, T("ContentId"), str(p.get("Content-ID")).strip("<>"))
            sub(fa, T("Size"), len(data or b""))
            sub(fa, T("IsInline"), p.get_content_disposition() == "inline")
            sub(fa, T("Content"), base64.b64encode(data or b"").decode())
        self._each(msgs, "GetAttachment", self._ids(kid(req, "AttachmentIds"), "AttachmentId"), one)
        return r

    def op_CreateAttachment(self, req) -> ET.Element:
        r, msgs = self._resp("CreateAttachment")
        try:
            pel = kid(req, "ParentItemId")
            fid, uid, imap = self._load(pel if pel is not None else ET.Element("x"))
            files = kids(kid(req, "Attachments"), "FileAttachment")
            if not files:
                raise EWSError("ErrorInvalidRequest", "Only file attachments are supported.")
            new = self._rewrite(fid, uid, imap, lambda msg: [_add_attachment(msg, fa) for fa in files])
            got = self.eng.mail().fetch(imap, [new])
            parts = _walk(email.message_from_bytes(got[new][0], policy=email.policy.default)) if new in got else []
            idx = [i for i, (_, p) in enumerate(parts) if i and _is_attachment(p)][-len(files):]
            ck = change_key(self._flags(imap, new))
            for i in idx:
                out = self._ok(msgs, "CreateAttachment")
                fa = sub(sub(out, M("Attachments")), T("FileAttachment"))
                sub(fa, T("AttachmentId"), Id=item_id(fid, new, i), RootItemId=item_id(fid, new), RootItemChangeKey=ck)
        except EWSError as e:
            self._err(msgs, "CreateAttachment", e)
        return r

    def op_DeleteAttachment(self, req) -> ET.Element:
        r, msgs = self._resp("DeleteAttachment")
        ids = self._ids(kid(req, "AttachmentIds"), "AttachmentId")
        by_item: Dict[Tuple[str, str], List[int]] = {}
        for el in ids:
            try:
                fid, uid, part = split_id(el.get("Id", ""))
            except EWSError as e:
                self._err(msgs, "DeleteAttachment", e)
                continue
            if part is not None:
                by_item.setdefault((fid, uid), []).append(part)
        for (fid, uid), parts in by_item.items():
            try:
                f = self.folders().get(fid)
                if not f:
                    raise EWSError("ErrorItemNotFound", "The specified object was not found in the store.")

                def drop(msg, parts=parts):
                    walked = _walk(msg)
                    for i in sorted(parts, reverse=True):
                        if 0 < i < len(walked) and _is_attachment(walked[i][1]):
                            walked[i][0].get_payload().remove(walked[i][1])
                new = self._rewrite(fid, uid, f["imap"], drop)
                for _ in parts:
                    out = self._ok(msgs, "DeleteAttachment")
                    sub(out, M("RootItemId"), RootItemId=item_id(fid, new), RootItemChangeKey=change_key(self._flags(f["imap"], new)))
            except EWSError as e:
                self._err(msgs, "DeleteAttachment", e)
        return r

    # ------------------------------------------------------------ names
    def op_ResolveNames(self, req) -> ET.Element:
        r, msgs = self._resp("ResolveNames")
        q = re.sub(r"(?i)^(smtp|sip):", "", text(req, "UnresolvedEntry"))
        found = self.acct.gal(q) if q else []
        if not found:
            self._err(msgs, "ResolveNames", EWSError("ErrorNameResolutionNoResults", "No results were found."))
            return r
        m = self._ok(msgs, "ResolveNames", "Success" if len(found) == 1 else "Warning",
                     "NoError" if len(found) == 1 else "ErrorNameResolutionMultipleResults")
        rs = sub(m, M("ResolutionSet"), TotalItemsInView=len(found), IncludesLastItemInRange="true")
        for g in found:
            mb = sub(sub(rs, T("Resolution")), T("Mailbox"))
            sub(mb, T("Name"), g.get("name", ""))
            sub(mb, T("EmailAddress"), g.get("email", ""))
            sub(mb, T("RoutingType"), "SMTP")
            sub(mb, T("MailboxType"), "Mailbox")
        return r

    # ------------------------------------------------------------ 🏖️ automatic replies
    def _check_mailbox(self, req) -> None:
        self._check_addr(text(req, "Mailbox", "Address") or text(req, "MailboxSmtpAddress"))

    def _check_addr(self, a: str) -> None:
        a = (a or "").lower()
        mine = {x.lower() for x in self.acct.addresses or [self.acct.address]}
        if a and a not in mine:
            raise EWSError("ErrorAccessDenied", "Only the own mailbox can be read or changed.")
        if self.user_id is None:
            raise EWSError("ErrorMailboxStoreUnavailable", "No mailbox.")

    def op_GetUserOofSettingsRequest(self, req) -> ET.Element:
        from . import mailrules
        r = ET.Element(M("GetUserOofSettingsResponse"))
        try:
            self._check_mailbox(req)
        except EWSError as e:
            rm = sub(r, M("ResponseMessage"), ResponseClass="Error")
            sub(rm, M("MessageText"), e.text)
            sub(rm, M("ResponseCode"), e.code)
            return r
        o = mailrules.oof_get(self.db, self.user_id)
        rm = sub(r, M("ResponseMessage"), ResponseClass="Success")
        sub(rm, M("ResponseCode"), "NoError")
        s = sub(r, T("OofSettings"))
        sub(s, T("OofState"), ("Disabled", "Enabled", "Scheduled")[o["state"]])
        sub(s, T("ExternalAudience"), ("None", "Known", "All")[o["external_mode"]])
        d = sub(s, T("Duration"))
        start = o["start"] or time.time()
        sub(d, T("StartTime"), ews_time(start))
        sub(d, T("EndTime"), ews_time(o["end"] if o["end"] > start else start + 86400))
        for tag, v in (("InternalReply", o["internal"]), ("ExternalReply", o["external"])):
            rep = sub(s, T(tag))
            sub(rep, T("Message"), _to_html(v) if v else "")
        sub(r, M("AllowExternalOof"), "All")
        return r

    def op_SetUserOofSettingsRequest(self, req) -> ET.Element:
        from . import mailrules
        r = ET.Element(M("SetUserOofSettingsResponse"))
        rm = sub(r, M("ResponseMessage"))
        try:
            self._check_mailbox(req)
            s = kid(req, "UserOofSettings")
            if s is None:
                raise EWSError("ErrorInvalidRequest", "UserOofSettings missing.")
            d: Dict[str, Any] = {}
            st = text(s, "OofState")
            if st:
                d["state"] = {"Disabled": 0, "Enabled": 1, "Scheduled": 2}.get(st, 0)
            aud = text(s, "ExternalAudience")
            if aud:
                d["external_mode"] = {"None": 0, "Known": 1, "All": 2}.get(aud, 2)
            if kid(s, "Duration") is not None:
                try:
                    d["start"] = parse_time(text(s, "Duration", "StartTime"))
                    d["end"] = parse_time(text(s, "Duration", "EndTime"))
                except ValueError:
                    raise EWSError("ErrorInvalidRequest", "Invalid duration.") from None
            for tag, key in (("InternalReply", "internal"), ("ExternalReply", "external")):
                if kid(s, tag) is not None:
                    d[key] = mailrules.html_to_text(text(s, tag, "Message"))
            try:
                mailrules.oof_set(self.db, self.user_id, d)
            except mailrules.RuleError as e:
                raise EWSError("ErrorInvalidRequest", str(e)) from None
            self._changed()
            rm.set("ResponseClass", "Success")
            sub(rm, M("ResponseCode"), "NoError")
        except EWSError as e:
            rm.set("ResponseClass", "Error")
            sub(rm, M("MessageText"), e.text)
            sub(rm, M("ResponseCode"), e.code)
        return r

    def _changed(self) -> None:
        if callable(self.filters_changed):
            try:
                self.filters_changed()
            except Exception:  # noqa: BLE001
                log.exception("EWS: mail apply failed")

    # ------------------------------------------------------------ 📋 inbox rules
    def op_GetInboxRules(self, req) -> ET.Element:
        from . import mailrules
        r = ET.Element(M("GetInboxRulesResponse"))
        try:
            self._check_mailbox(req)
        except EWSError as e:
            r.set("ResponseClass", "Error")
            sub(r, M("MessageText"), e.text)
            sub(r, M("ResponseCode"), e.code)
            return r
        r.set("ResponseClass", "Success")
        sub(r, M("ResponseCode"), "NoError")
        sub(r, M("OutlookRuleBlobExists"), False)
        rules = sub(r, M("InboxRules"))
        for i, x in enumerate(mailrules.rules_get(self.db, self.user_id)):
            self.rule_el(rules, x, i + 1)
        return r

    def _imap_to_fid(self, name: str) -> str:
        for k, v in self.folders().items():
            if v["imap"] == name:
                return k
        return E.folder_id(name)

    def rule_el(self, parent, x: Dict[str, Any], prio: int) -> None:
        el = sub(parent, T("Rule"))
        sub(el, T("RuleId"), str(x["id"]))
        sub(el, T("DisplayName"), x["name"])
        sub(el, T("Priority"), prio)
        sub(el, T("IsEnabled"), bool(x["enabled"]))
        cats: Dict[str, List[str]] = {}
        ok = True
        for c in x["conditions"]:
            cat = _COND_OUT.get((c["field"], c["op"]))
            if c["field"] in ("from", "to") and c["op"] == "is" and not re.fullmatch(r"[^@\s]+@[^@\s]+", c["value"]):
                cat = None
            if c["field"] == "to" and c["op"] == "contains" and "@" not in c["value"]:
                cat = None
            if cat is None:
                ok = False
                continue
            cats.setdefault(cat, []).append(c["value"])
        if x["match"] == "all" and any(len(v) > 1 for v in cats.values()):
            ok = False
        if x["match"] == "any" and len(cats) > 1:
            ok = False
        acts = [a for a in x["actions"] if a["type"] in _ACT_OUT]
        if len(acts) != len(x["actions"]):
            ok = False
        sub(el, T("IsNotSupported"), not ok)
        sub(el, T("IsInError"), False)
        ce = sub(el, T("Conditions"))
        for cat in _COND_ORDER:
            vals = cats.get(cat)
            if not vals:
                continue
            ve = sub(ce, T(cat))
            if cat == "WithinSizeRange":
                sub(ve, T("MinimumSize"), int(vals[0]) * 1024)
            elif cat in ("FromAddresses", "SentToAddresses"):
                for v in vals:
                    sub(sub(ve, T("Address")), T("EmailAddress"), v)
            else:
                for v in vals:
                    sub(ve, T("String"), v)
        sub(el, T("Exceptions"))
        ae = sub(el, T("Actions"))
        by = {a["type"]: a for a in acts}
        for t in ("copy", "delete", "forward", "read", "move", "discard", "redirect"):
            a = by.get(t)
            if not a:
                continue
            tag = _ACT_OUT[t]
            if t in ("move", "copy"):
                sub(sub(ae, T(tag)), T("FolderId"), Id=self._imap_to_fid(a["arg"]), ChangeKey="AQAAAA==")
            elif t in ("forward", "redirect"):
                sub(sub(sub(ae, T(tag)), T("Address")), T("EmailAddress"), a["arg"])
            else:
                sub(ae, T(tag), True)
        if x["stop"]:
            sub(ae, T("StopProcessingRules"), True)

    def rule_in(self, el) -> Dict[str, Any]:
        """EWS Rule → rule of mailrules (EWSError when it cannot be kept by this server)."""
        groups: List[List[Dict[str, str]]] = []
        for c in kids(kid(el, "Conditions")):
            n = ln(c)
            if n in ("ContainsSubjectStrings", "ContainsBodyStrings", "ContainsSenderStrings", "ContainsRecipientStrings"):
                field = {"ContainsSubjectStrings": "subject", "ContainsBodyStrings": "body", "ContainsSenderStrings": "from",
                         "ContainsRecipientStrings": "tocc"}[n]
                groups.append([{"field": field, "op": "contains", "value": (s.text or "").strip()} for s in kids(c, "String") if (s.text or "").strip()])
            elif n == "ContainsSubjectOrBodyStrings":
                vals = [(s.text or "").strip() for s in kids(c, "String") if (s.text or "").strip()]
                groups.append([{"field": f, "op": "contains", "value": v} for v in vals for f in ("subject", "body")])
            elif n in ("FromAddresses", "SentToAddresses"):
                field, op = ("from", "is") if n == "FromAddresses" else ("to", "contains")
                groups.append([{"field": field, "op": op, "value": a} for _, a in _addresses(c)])
            elif n == "WithinSizeRange":
                try:
                    kb = max(1, math.ceil(int(text(c, "MinimumSize") or 0) / 1024))
                except ValueError:
                    raise EWSError("ErrorInvalidValueForProperty", "Size") from None
                if text(c, "MaximumSize"):
                    raise EWSError("UnsupportedRule", "Only „larger than“ is supported for the size.")
                groups.append([{"field": "size", "op": "over", "value": str(kb)}])
            else:
                raise EWSError("UnsupportedRule", f"The condition {n} is not supported by N8 Mail.")
        groups = [g for g in groups if g]
        if kids(kid(el, "Exceptions")):
            raise EWSError("UnsupportedRule", "Exceptions are not supported by N8 Mail.")
        if len(groups) <= 1:
            match, conds = "any", (groups[0] if groups else [])
            if len(conds) <= 1:
                match = "all"
        elif all(len(g) == 1 for g in groups):
            match, conds = "all", [g[0] for g in groups]
        else:
            raise EWSError("UnsupportedRule", "Several words per condition together with other conditions are not supported by N8 Mail.")
        acts: List[Dict[str, str]] = []
        stop = False
        for a in kids(kid(el, "Actions")):
            n = ln(a)
            if n in ("MoveToFolder", "CopyToFolder"):
                fid = self.fid_of(next(iter(self.folder_ids(a)), None))
                acts.append({"type": "move" if n == "MoveToFolder" else "copy", "arg": self.imap_of(fid)})
            elif n in ("ForwardToRecipients", "ForwardAsAttachmentToRecipients", "RedirectToRecipients"):
                for _, addr in _addresses(a):
                    acts.append({"type": "redirect" if n == "RedirectToRecipients" else "forward", "arg": addr})
            elif n in ("MarkAsRead", "Delete", "PermanentDelete", "StopProcessingRules"):
                if (a.text or "").strip().lower() != "true":
                    continue
                if n == "StopProcessingRules":
                    stop = True
                else:
                    acts.append({"type": {"MarkAsRead": "read", "Delete": "delete", "PermanentDelete": "discard"}[n]})
            elif n in ("MarkImportance", "AssignCategories"):
                continue
            else:
                raise EWSError("UnsupportedRule", f"The action {n} is not supported by N8 Mail.")
        return {"name": text(el, "DisplayName") or "Regel", "enabled": text(el, "IsEnabled").lower() != "false", "match": match,
                "conditions": conds, "actions": acts, "stop": stop}

    def op_UpdateInboxRules(self, req) -> ET.Element:
        from . import mailrules
        r = ET.Element(M("UpdateInboxRulesResponse"))
        try:
            self._check_mailbox(req)
            cur = mailrules.rules_get(self.db, self.user_id)
            lst = [dict(x) for x in cur]
            for op in kids(kid(req, "Operations")):
                n = ln(op)
                if n == "DeleteRuleOperation":
                    rid = text(op, "RuleId")
                    lst = [x for x in lst if str(x.get("id")) != rid]
                    continue
                rel = kid(op, "Rule")
                if rel is None:
                    raise EWSError("ErrorInvalidRequest", "Rule missing.")
                new = self.rule_in(rel)
                try:
                    prio = int(text(rel, "Priority") or 0)
                except ValueError:
                    prio = 0
                if n == "SetRuleOperation":
                    rid = text(rel, "RuleId")
                    idx = next((i for i, x in enumerate(lst) if str(x.get("id")) == rid), None)
                    if idx is None:
                        raise EWSError("ErrorRuleNotFound", "The rule was not found.")
                    new["id"] = lst[idx].get("id")
                    lst.pop(idx)
                    lst.insert(prio - 1 if 0 < prio <= len(lst) + 1 else idx, new)
                elif n == "CreateRuleOperation":
                    lst.insert(prio - 1 if 0 < prio <= len(lst) + 1 else len(lst), new)
                else:
                    raise EWSError("ErrorInvalidRequest", f"Unknown operation {n}.")
            try:
                mailrules.rules_set(self.db, self.user_id, lst)
            except mailrules.RuleError as e:
                raise EWSError("ErrorInvalidRequest", str(e)) from None
            self._changed()
            r.set("ResponseClass", "Success")
            sub(r, M("ResponseCode"), "NoError")
        except EWSError as e:
            r.set("ResponseClass", "Error")
            sub(r, M("MessageText"), e.text)
            sub(r, M("ResponseCode"), "ErrorInboxRulesValidationError" if e.code == "UnsupportedRule" else e.code)
            if e.code == "UnsupportedRule":
                roe = sub(sub(r, M("RuleOperationErrors")), T("RuleOperationError"))
                sub(roe, T("OperationIndex"), 0)
                ve = sub(sub(roe, T("ValidationErrors")), T("Error"))
                sub(ve, T("FieldURI"), "Rule:Conditions")
                sub(ve, T("ErrorCode"), "UnsupportedRule")
                sub(ve, T("ErrorMessage"), e.text)
                sub(ve, T("FieldValue"), "")
        return r

    # ------------------------------------------------------------ 🔔 pull notifications
    def op_Subscribe(self, req) -> ET.Element:
        r, msgs = self._resp("Subscribe")
        pull = kid(req, "PullSubscriptionRequest")
        if pull is None:
            self._err(msgs, "Subscribe", EWSError("ErrorInvalidSubscriptionRequest", "N8 Mail offers pull subscriptions only."))
            return r
        try:
            if pull.get("SubscribeToAllFolders", "false").lower() == "true":
                fids = list(self.folders())
            else:
                fids = [self.fid_of(el) for el in self.folder_ids(kid(pull, "FolderIds"))]
            fids = [f for f in fids if f != ROOT]
            tokens = {f: self.eng.mail().token(self.folders()[f]["imap"]) for f in fids}
            sid = self._state_put("__sub", {"folders": fids, "tokens": tokens, "wm": 1})
            m = self._ok(msgs, "Subscribe")
            sub(m, M("SubscriptionId"), sid)
            sub(m, M("Watermark"), "1")
        except EWSError as e:
            self._err(msgs, "Subscribe", e)
        return r

    def op_GetEvents(self, req) -> ET.Element:
        r, msgs = self._resp("GetEvents")
        sid = text(req, "SubscriptionId")
        try:
            rows = self.db.q("SELECT id, data FROM ews_state WHERE username = ? AND folder = '__sub' AND token = ?", (self.acct.username, sid))
            if not rows:
                raise EWSError("ErrorSubscriptionNotFound", "The subscription was not found.")
            st = json.loads(rows[0]["data"])
            prev = str(st.get("wm", 1))
            fl = self.folders()
            changed = []
            for f in st["folders"]:
                if f not in fl:
                    continue
                tok = self.eng.mail().token(fl[f]["imap"])
                if tok != st["tokens"].get(f):
                    st["tokens"][f] = tok
                    changed.append(f)
            m = self._ok(msgs, "GetEvents")
            n = sub(m, M("Notification"))
            sub(n, T("SubscriptionId"), sid)
            sub(n, T("PreviousWatermark"), prev)
            sub(n, T("MoreEvents"), False)
            if changed:
                st["wm"] = int(prev) + 1
                for f in changed:
                    ev = sub(n, T("ModifiedEvent"))
                    sub(ev, T("Watermark"), str(st["wm"]))
                    sub(ev, T("TimeStamp"), ews_time(None))
                    sub(ev, T("FolderId"), Id=f, ChangeKey="AQAAAA==")
                    sub(ev, T("ParentFolderId"), Id=self._parent(fl[f]), ChangeKey="AQAAAA==")
                    sub(ev, T("UnreadCount"), self.counts(fl[f]["imap"])[1])
                self.db.x("UPDATE ews_state SET data = ?, created = ? WHERE id = ?", (json.dumps(st), time.time(), rows[0]["id"]))
            else:
                ev = sub(n, T("StatusEvent"))
                sub(ev, T("Watermark"), prev)
                self.db.x("UPDATE ews_state SET created = ? WHERE id = ?", (time.time(), rows[0]["id"]))
        except EWSError as e:
            self._err(msgs, "GetEvents", e)
        return r

    def op_Unsubscribe(self, req) -> ET.Element:
        r, msgs = self._resp("Unsubscribe")
        self.db.x("DELETE FROM ews_state WHERE username = ? AND folder = '__sub' AND token = ?", (self.acct.username, text(req, "SubscriptionId")))
        self._ok(msgs, "Unsubscribe")
        return r


# the operations whose request element is named *Request
Service.op_GetUserOofSettings = Service.op_GetUserOofSettingsRequest
Service.op_SetUserOofSettings = Service.op_SetUserOofSettingsRequest

_COND_OUT = {("subject", "contains"): "ContainsSubjectStrings", ("body", "contains"): "ContainsBodyStrings",
             ("from", "contains"): "ContainsSenderStrings", ("from", "is"): "FromAddresses",
             ("tocc", "contains"): "ContainsRecipientStrings", ("to", "contains"): "SentToAddresses", ("to", "is"): "SentToAddresses",
             ("size", "over"): "WithinSizeRange"}
_COND_ORDER = ("ContainsBodyStrings", "ContainsRecipientStrings", "ContainsSenderStrings", "ContainsSubjectStrings",
               "FromAddresses", "SentToAddresses", "WithinSizeRange")
_ACT_OUT = {"move": "MoveToFolder", "copy": "CopyToFolder", "read": "MarkAsRead", "delete": "Delete", "discard": "PermanentDelete",
            "forward": "ForwardToRecipients", "redirect": "RedirectToRecipients"}


def _count(n: int) -> ET.Element:
    el = ET.Element(T("Count"))
    el.text = str(n)
    return el


def _to_html(t: str) -> str:
    return "<html><body>" + _html.escape(t).replace("\n", "<br>") + "</body></html>"


def _set_body(msg: EmailMessage, body: str, is_html: bool) -> None:
    """Replace the text of a message and keep its attachments."""
    from .webmail import _html_to_text
    atts = [p for p in msg.iter_attachments()] if msg.is_multipart() else []
    for h in ("Content-Type", "Content-Transfer-Encoding", "MIME-Version"):
        del msg[h]
    msg.set_payload(None)
    if is_html:
        msg.set_content(_html_to_text(body) or " ")
        msg.add_alternative(body or "<html><body></body></html>", subtype="html")
    else:
        msg.set_content(body or "")
    for p in atts:
        msg.attach(p) if msg.get_content_maintype() == "multipart" and msg.get_content_subtype() == "mixed" else _reattach(msg, p)


def _reattach(msg: EmailMessage, p) -> None:
    data = p.get_payload(decode=True) or b""
    mt, _, st = p.get_content_type().partition("/")
    msg.add_attachment(data, maintype=mt, subtype=st or "octet-stream", filename=p.get_filename() or "Anhang",
                       disposition=p.get_content_disposition() or "attachment", cid=p.get("Content-ID"))


def _add_attachment(msg: EmailMessage, fa) -> None:
    try:
        data = base64.b64decode(text(fa, "Content"))
    except (binascii.Error, ValueError):
        raise EWSError("ErrorInvalidRequest", "Attachment content is not base64.") from None
    if len(data) > MAX_BODY:
        raise EWSError("ErrorMessageSizeExceeded", "The attachment is too large.")
    ctype = text(fa, "ContentType") or "application/octet-stream"
    mt, _, st = ctype.partition("/")
    if not re.fullmatch(r"[A-Za-z0-9.+-]{1,60}", mt) or not re.fullmatch(r"[A-Za-z0-9.+-]{1,100}", st or "x"):
        mt, st = "application", "octet-stream"
    inline = text(fa, "IsInline").lower() == "true"
    cid = text(fa, "ContentId")
    if msg.get_content_maintype() != "multipart":
        msg.make_mixed()
    elif msg.get_content_subtype() != "mixed":
        msg.make_mixed()
    msg.add_attachment(data, maintype=mt, subtype=st or "octet-stream", filename=text(fa, "Name") or "Anhang",
                       disposition="inline" if inline else "attachment", cid=f"<{cid}>" if cid else None)


# ---------------------------------------------------------------- 🔎 SOAP Autodiscover (GetUserSettings) for EWS programs
def autodiscover_soap(body: bytes, resolve: Callable[[str], Optional[Dict[str, str]]]) -> bytes:
    """GetUserSettings of /autodiscover/autodiscover.svc – resolve(address) → {name, ews} or None."""
    users, wanted = [], set()
    try:
        _, op = parse(body)
        for el in op.iter():
            if ln(el) == "Mailbox" and el.text:
                users.append(el.text.strip())
            elif ln(el) == "Setting" and el.text:
                wanted.add(el.text.strip())
    except EWSError:
        op = None
    env = ET.Element(f"{{{NS_S}}}Envelope")
    h = sub(env, f"{{{NS_S}}}Header")
    sub(h, f"{{{NS_WSA}}}Action", f"{NS_AD}/Autodiscover/GetUserSettingsResponse").set(f"{{{NS_S}}}mustUnderstand", "1")
    sv = sub(h, f"{{{NS_AD}}}ServerVersionInfo")
    for k, v in (("MajorVersion", 15), ("MinorVersion", 0), ("MajorBuildNumber", 1497), ("MinorBuildNumber", 2), ("Version", VERSION)):
        sub(sv, f"{{{NS_AD}}}{k}", v)
    msg = sub(sub(env, f"{{{NS_S}}}Body"), f"{{{NS_AD}}}GetUserSettingsResponseMessage")
    resp = sub(msg, f"{{{NS_AD}}}Response")
    if op is None or ln(op) != "GetUserSettingsRequestMessage":
        sub(resp, f"{{{NS_AD}}}ErrorCode", "InvalidRequest")
        sub(resp, f"{{{NS_AD}}}ErrorMessage", "Only GetUserSettings is supported.")
        return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(env, encoding="utf-8")
    sub(resp, f"{{{NS_AD}}}ErrorCode", "NoError")
    sub(resp, f"{{{NS_AD}}}ErrorMessage", "")
    urs = sub(resp, f"{{{NS_AD}}}UserResponses")
    for u in users[:20]:
        ur = sub(urs, f"{{{NS_AD}}}UserResponse")
        info = resolve(u)
        if not info:
            sub(ur, f"{{{NS_AD}}}ErrorCode", "InvalidUser")
            sub(ur, f"{{{NS_AD}}}ErrorMessage", "Invalid user: " + u)
            sub(ur, f"{{{NS_AD}}}UserSettingErrors")
            sub(ur, f"{{{NS_AD}}}UserSettings")
            continue
        sub(ur, f"{{{NS_AD}}}ErrorCode", "NoError")
        sub(ur, f"{{{NS_AD}}}ErrorMessage", "No error.")
        sub(ur, f"{{{NS_AD}}}RedirectTarget").set(f"{{{NS_XSI}}}nil", "true")
        sub(ur, f"{{{NS_AD}}}UserSettingErrors")
        us = sub(ur, f"{{{NS_AD}}}UserSettings")
        have = {"UserDisplayName": info["name"], "AutoDiscoverSMTPAddress": u, "InternalEwsUrl": info["ews"],
                "ExternalEwsUrl": info["ews"], "EwsSupportedSchemas": SCHEMAS, "CasVersion": "15.0.1497.2",
                "UserDeploymentId": info.get("id", ""), "ExternalMailboxServer": info.get("host", ""),
                "ExternalMailboxServerRequiresSSL": "True", "ExternalMailboxServerAuthenticationMethods": "Basic",
                "MobileMailboxPolicy": "", "ActiveSyncUrl": info.get("eas", "")}
        for k, v in have.items():
            if (not wanted or k in wanted) and v:
                s = sub(us, f"{{{NS_AD}}}UserSetting")
                s.set(f"{{{NS_XSI}}}type", "StringSetting")
                sub(s, f"{{{NS_AD}}}Name", k)
                sub(s, f"{{{NS_AD}}}Value", v)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(env, encoding="utf-8")
