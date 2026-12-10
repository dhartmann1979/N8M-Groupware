"""An in-memory stand-in for webmail.Box (IMAP via Dovecot) – for tests and the demo screenshots of the webmail."""
import email
import email.policy
import time
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone

from n8m import webmail

STORE = {}          # address → {folder: {uid: {"raw": bytes, "flags": set, "date": ts}}}
LOG = []            # (address, action, …) – what the webmail did


def mail(frm, to, subject, text, ts=None, html=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subject
    m["Date"] = format_datetime(datetime.fromtimestamp(ts or time.time(), timezone.utc))
    m["Message-ID"] = f"<{abs(hash((frm, subject, ts)))}@demo>"
    m.set_content(text)
    if html:
        m.add_alternative(html, subtype="html")
    return m.as_bytes()


def box(address):
    return STORE.setdefault(address.lower(), {"INBOX": {}, "Drafts": {}, "Sent": {}, "Junk": {}, "Trash": {}})


def put(address, folder, raw, seen=False, flagged=False):
    f = box(address).setdefault(folder, {})
    uid = max(f, default=0) + 1
    f[uid] = {"raw": raw, "flags": ({"\\Seen"} if seen else set()) | ({"\\Flagged"} if flagged else set())}
    return uid


class FakeBox(webmail.Box):
    def __init__(self, address, secret):          # noqa: D401 – no IMAP
        self.address = address.lower()
        box(self.address)
        LOG.append((self.address, "open"))

    def __exit__(self, *a):
        pass

    # 📂 2.68: the IMAP primitives of the folder management (Dovecot Maildir++: separator ".")
    def _list_raw(self):
        roles = {"INBOX": "inbox", "Drafts": "drafts", "Sent": "sent", "Junk": "junk", "Trash": "trash"}
        return [{"name": n, "sep": ".", "role": roles.get(n, ""), "noselect": False} for n in box(self.address)]

    def _counts(self, name):
        f = box(self.address).get(name, {})
        return len(f), sum(1 for m in f.values() if "\\Seen" not in m["flags"])

    def _create(self, name):
        box(self.address)[name] = {}
        LOG.append((self.address, "create", name))

    def _rename(self, old, new):
        b = box(self.address)
        for n in [n for n in b if n == old or n.startswith(old + ".")]:
            b[new + n[len(old):]] = b.pop(n)
        LOG.append((self.address, "rename", old, new))

    def _delete(self, name):
        box(self.address).pop(name, None)
        LOG.append((self.address, "delete_folder", name))

    def _uids(self, folder):
        if folder not in box(self.address):
            raise webmail.MailboxError("Folder not found")
        return sorted(box(self.address)[folder])

    def _purge(self, folder):
        n = len(self._uids(folder))
        box(self.address)[folder].clear()
        return n

    def quota(self):
        return {"used_kb": 1840, "limit_kb": 2048 * 1024}

    def list(self, folder, page=0, per=40, query=""):
        f = box(self.address).get(folder)
        if f is None:
            raise webmail.MailboxError("Folder not found")
        items = []
        for uid, m in f.items():
            h = email.message_from_bytes(m["raw"], policy=email.policy.default)
            if query and query.lower() not in (str(h["Subject"]) + str(h["From"])).lower():
                continue
            frm = email.utils.getaddresses([str(h["From"])])[0]
            items.append({"uid": uid, "subject": str(h["Subject"]), "from": {"name": frm[0], "address": frm[1]},
                          "to": [a for _, a in email.utils.getaddresses([str(h["To"])])], "date": email.utils.parsedate_to_datetime(h["Date"]).timestamp(),
                          "seen": "\\Seen" in m["flags"], "flagged": "\\Flagged" in m["flags"], "answered": "\\Answered" in m["flags"],
                          "size": len(m["raw"]), "attachment": False, "preview": (h.get_body(("plain",)).get_content() if h.get_body(("plain",)) else "")[:140]})
        items.sort(key=lambda x: -x["date"])
        return {"folder": folder, "total": len(items), "page": page, "per": per, "items": items[page * per:(page + 1) * per]}

    def _fetch(self, folder, uid, readonly):
        m = box(self.address).get(folder, {}).get(int(uid))
        if not m:
            raise webmail.MailboxError("Message not found")
        return email.message_from_bytes(m["raw"], policy=email.policy.default)

    def message(self, folder, uid, mark=True):
        msg = self._fetch(folder, uid, True)
        if mark:
            box(self.address)[folder][int(uid)]["flags"].add("\\Seen")
        LOG.append((self.address, "read", folder, int(uid), mark))
        body = msg.get_body(("plain",))
        return {"uid": int(uid), "folder": folder, "subject": str(msg["Subject"]), "from": str(msg["From"]), "to": str(msg["To"]),
                "cc": "", "reply_to": "", "date": email.utils.parsedate_to_datetime(msg["Date"]).timestamp(),
                "message_id": str(msg["Message-ID"]), "references": "", "text": body.get_content() if body else "",
                "html": msg.get_body(("html",)) is not None, "attachments": [], "invite": None,
                "checks": {"spf": "pass", "dkim": "pass", "dmarc": "pass"}, "spam": False}

    def flags(self, folder, uids, add, remove):
        names = {"seen": "\\Seen", "flagged": "\\Flagged"}
        for u in uids:
            m = box(self.address)[folder][int(u)]
            m["flags"] |= {names[x] for x in add}
            m["flags"] -= {names[x] for x in remove}
        LOG.append((self.address, "flags", folder, list(uids), add, remove))

    def move(self, folder, uids, to):
        b = box(self.address)
        for u in uids:
            m = b[folder].pop(int(u))
            b.setdefault(to, {})[max(b[to], default=0) + 1] = m
        LOG.append((self.address, "move", folder, list(uids), to))

    def delete(self, folder, uids):
        self.move(folder, uids, "Trash")
        return "trash"

    def append(self, folder, raw, flags="(\\Seen)"):
        put(self.address, folder, raw, seen=True)
        LOG.append((self.address, "append", folder))

    @property
    def imap(self):
        class I:
            def select(*a, **k):
                return "OK", [b""]

            def uid(*a, **k):
                return "OK", [b""]
        return I()
