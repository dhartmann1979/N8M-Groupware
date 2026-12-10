"""📅 Calendar and 👤 contacts of N8 Mail (2.38) – CalDAV and CardDAV with Radicale, the dashboard is the gate.

Radicale (pure Python, ``pip install radicale``) runs *inside* the dashboard process as a WSGI application – no own service,
no own port. Its collections live in ``<data>/dav`` (in the backup like everything else under data/). Radicale trusts the
user name the dashboard gives it (``http_x_remote_user``) and lets every user see only their own collections (``owner_only``).

* From outside: ``https://<domain>/dav/`` with the dashboard user name (or the mail address) and the dashboard password –
  Thunderbird, iOS/macOS, Android (DAVx⁵), Outlook (CalDav Synchronizer), Evolution … ``/.well-known/caldav`` and
  ``/.well-known/carddav`` point there.
* Inside: the webmail reads and writes through the same application (``Dav.call``) – contacts as vCard 3.0, events as
  iCalendar; this module turns them into JSON and back.
* Invitations (iTIP/iMIP, RFC 5546/6047) are made here as iCalendar with METHOD REQUEST, CANCEL or REPLY – the webmail sends
  them as ``text/calendar; method=…`` like Outlook does, so Outlook, Gmail, Apple and Thunderbird show „Accept / Decline“.
* Outlook without add-in: a read-only ICS subscription (``/dav-feed/<token>.ics``, secret link per user).
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
import secrets
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("n8m.dav")
CAL, BOOK = "calendar", "contacts"
USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
PRODID = "-//Die N8schicht//N8M-Groupware//DE"


class DavError(Exception):
    """Message is shown to the user."""


def available() -> bool:
    try:
        import radicale  # noqa: F401
        import vobject  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


class Dav:
    def __init__(self, data: Path):
        self.folder = Path(data) / "dav"
        self._app = None
        self._lock = threading.Lock()
        self._ensured: set = set()

    # ------------------------------------------------------------ Radicale
    def app(self):
        if self._app is None:
            with self._lock:
                if self._app is None:
                    if not available():
                        raise DavError("Calendar and contacts need the Python package radicale – run the update or „Fix“ under Permissions & sudo.")
                    import radicale
                    import radicale.config as rc
                    self.folder.mkdir(parents=True, exist_ok=True)
                    try:
                        self.folder.chmod(0o700)
                    except OSError:
                        pass
                    conf = rc.load([])
                    conf.update({"auth": {"type": "http_x_remote_user"}, "rights": {"type": "n8m.davrights"},   # 2.49: + shared calendars
                                 "storage": {"filesystem_folder": str(self.folder)}, "web": {"type": "none"},
                                 "logging": {"level": "warning", "mask_passwords": "True"}}, "n8m-groupware", privileged=True)
                    logging.getLogger("radicale").setLevel(logging.WARNING)
                    self._app = radicale.Application(conf)
        return self._app

    def call(self, method: str, path: str, user: str, body: bytes = b"", headers: Optional[Dict[str, str]] = None,
             script: str = "/dav", query: str = "", scheme: str = "https", host: str = "localhost") -> Tuple[int, List[Tuple[str, str]], bytes]:
        """One request to Radicale as <user> (already authenticated by the dashboard)."""
        if not USER_RE.fullmatch(user or ""):
            raise DavError("Invalid user name for the calendar.")
        env = {"REQUEST_METHOD": method, "SCRIPT_NAME": script, "PATH_INFO": path or "/", "QUERY_STRING": query, "SERVER_NAME": host,
               "SERVER_PORT": "443" if scheme == "https" else "80", "SERVER_PROTOCOL": "HTTP/1.1", "wsgi.url_scheme": scheme,
               "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)), "wsgi.errors": io.StringIO(),
               "REMOTE_ADDR": "127.0.0.1", "HTTP_X_REMOTE_USER": user, "HTTP_HOST": host}
        for k, v in (headers or {}).items():
            key = k.upper().replace("-", "_")
            if key in ("X_REMOTE_USER", "AUTHORIZATION", "HOST", "CONTENT_LENGTH"):
                continue
            env[key if key == "CONTENT_TYPE" else "HTTP_" + key] = v
        st: Dict[str, Any] = {}

        def start(status, hdrs, exc=None):
            st["s"], st["h"] = status, hdrs
        out = b"".join(self.app()(env, start))
        return int(str(st.get("s", "500")).split()[0]), list(st.get("h") or []), out

    def ensure(self, user: str) -> None:
        """The calendar „Kalender“ and the address book „Kontakte“ of a user – made on first use."""
        if user in self._ensured:
            return
        s, _, _ = self.call("PROPFIND", f"/{user}/{CAL}/", user, b"", {"Depth": "0"})
        if s == 404:
            self.call("MKCALENDAR", f"/{user}/{CAL}/", user, (
                '<?xml version="1.0" encoding="utf-8"?><C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" '
                'xmlns:I="http://apple.com/ns/ical/"><D:set><D:prop><D:displayname>Kalender</D:displayname><I:calendar-color>#5ac8fa</I:calendar-color>'
                '<C:supported-calendar-component-set><C:comp name="VEVENT"/></C:supported-calendar-component-set></D:prop></D:set></C:mkcalendar>').encode())
        s, _, _ = self.call("PROPFIND", f"/{user}/{BOOK}/", user, b"", {"Depth": "0"})
        if s == 404:
            self.call("MKCOL", f"/{user}/{BOOK}/", user, (
                '<?xml version="1.0" encoding="utf-8"?><D:mkcol xmlns:D="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav"><D:set><D:prop>'
                '<D:resourcetype><D:collection/><CR:addressbook/></D:resourcetype><D:displayname>Kontakte</D:displayname></D:prop></D:set></D:mkcol>').encode())
        self._ensured.add(user)

    def _get(self, user: str, coll: str) -> str:
        self.ensure(user)
        s, _, out = self.call("GET", f"/{user}/{coll}/", user)
        if s != 200:
            return ""
        return out.decode("utf-8", "replace")

    def _put(self, user: str, coll: str, uid: str, text: str, ctype: str) -> None:
        self.ensure(user)
        s, _, out = self.call("PUT", f"/{user}/{coll}/{_safe(uid)}.{'ics' if coll == CAL else 'vcf'}", user, text.encode("utf-8"),
                              {"Content-Type": ctype})
        if s not in (200, 201, 204):
            raise DavError(f"Could not save ({s}): {out.decode('utf-8', 'replace')[:200]}")

    def _delete(self, user: str, coll: str, uid: str) -> bool:
        self.ensure(user)
        s, _, _ = self.call("DELETE", f"/{user}/{coll}/{_safe(uid)}.{'ics' if coll == CAL else 'vcf'}", user)
        return s in (200, 204)

    # ------------------------------------------------------------ 👤 contacts (vCard 3.0)
    def contacts(self, user: str) -> List[Dict[str, Any]]:
        import vobject
        out = []
        text = self._get(user, BOOK)
        if not text.strip():
            return out
        try:
            cards = list(vobject.readComponents(text, ignoreUnreadable=True))
        except Exception:  # noqa: BLE001
            cards = []
        for c in cards:
            try:
                out.append(card_json(c))
            except Exception:  # noqa: BLE001
                continue
        return sorted(out, key=lambda x: (x["name"] or x["emails"][0] if x["emails"] else x["name"]).lower())

    def contact_save(self, user: str, d: Dict[str, Any]) -> Dict[str, Any]:
        uid = _safe(d.get("uid") or str(uuid.uuid4()))
        text = card_text(uid, d)
        self._put(user, BOOK, uid, text, "text/vcard")
        return {**d, "uid": uid}

    def contact_delete(self, user: str, uid: str) -> bool:
        return self._delete(user, BOOK, uid)

    def contacts_import(self, user: str, text: str) -> int:
        import vobject
        n = 0
        for c in vobject.readComponents(text, ignoreUnreadable=True):
            if c.name != "VCARD":
                continue
            d = card_json(c)
            if not (d["name"] or d["emails"]):
                continue
            self.contact_save(user, {**d, "uid": d["uid"] or None})
            n += 1
        return n

    # ------------------------------------------------------------ 📅 events (iCalendar)
    def raw_calendar(self, user: str) -> str:
        return self._get(user, CAL)

    def _vevents(self, user: str):
        import vobject
        text = self._get(user, CAL)
        if not text.strip():
            return []
        try:
            cal = vobject.readOne(text, ignoreUnreadable=True)
        except Exception:  # noqa: BLE001
            return []
        return [c for c in cal.getChildren() if c.name == "VEVENT"]

    def events(self, user: str, start: dt.datetime, end: dt.datetime) -> List[Dict[str, Any]]:
        """Every event (and every repetition) between start and end (aware datetimes)."""
        out = []
        evs = self._vevents(user)
        # Changed single occurrences of a series (VEVENT with RECURRENCE-ID, e.g. moved on the phone) replace that occurrence.
        moved: Dict[str, set] = {}
        for ev in evs:
            if hasattr(ev, "recurrence_id") and hasattr(ev, "uid"):
                try:
                    moved.setdefault(str(ev.uid.value), set()).add(_aware(ev.recurrence_id.value))
                except Exception:  # noqa: BLE001
                    continue
        for ev in evs:
            try:
                base = event_json(ev)
            except Exception:  # noqa: BLE001
                continue
            if hasattr(ev, "recurrence_id"):
                base["instance"] = _aware(ev.recurrence_id.value).isoformat()
                base["repeat"] = ""
            s0, e0 = _aware(ev.dtstart.value), _aware(ev.dtend.value) if hasattr(ev, "dtend") else None
            dur = (e0 - s0) if e0 else (dt.timedelta(days=1) if base["allday"] else dt.timedelta(hours=1))
            if hasattr(ev, "rrule"):
                try:
                    rs = ev.getrruleset(addRDate=True)
                    skip = moved.get(base["uid"], set())
                    for occ in rs.between(_naive_like(start, ev.dtstart.value) - dur, _naive_like(end, ev.dtstart.value), inc=True):
                        o = _aware(occ)
                        if o in skip:
                            continue
                        out.append({**base, "start": o.isoformat(), "end": (o + dur).isoformat(), "instance": o.isoformat()})
                except Exception:  # noqa: BLE001
                    out.append(base)
            elif s0 < end and s0 + dur > start:
                out.append(base)
        return sorted(out, key=lambda x: x["start"])

    def event(self, user: str, uid: str) -> Optional[Dict[str, Any]]:
        evs = [ev for ev in self._vevents(user) if str(ev.uid.value) == uid]
        ev = next((x for x in evs if not hasattr(x, "recurrence_id")), evs[0] if evs else None)
        return event_json(ev) if ev is not None else None

    def event_save(self, user: str, d: Dict[str, Any], organizer: Tuple[str, str]) -> Tuple[Dict[str, Any], str]:
        """Create or change an event. Returns (event, VCALENDAR text without METHOD) – the caller sends the invitations."""
        uid = _safe(d.get("uid") or f"{uuid.uuid4()}@n8mail")
        old = self.event(user, uid) if d.get("uid") else None
        seq = (old or {}).get("sequence", -1) + 1 if old else 0
        ev = {**d, "uid": uid, "sequence": seq}
        if old and old.get("organizer") and old["organizer"]["email"].lower() != organizer[0].lower():
            raise DavError("This invitation comes from someone else – only the organizer changes it.")
        text = ical(ev, organizer)
        self._put(user, CAL, uid, text, "text/calendar")
        return {**ev, "organizer": {"email": organizer[0], "name": organizer[1]}}, text

    def event_store_raw(self, user: str, uid: str, text: str) -> None:
        self._put(user, CAL, uid, text, "text/calendar")

    def event_delete(self, user: str, uid: str) -> bool:
        return self._delete(user, CAL, uid)


# ---------------------------------------------------------------- helpers: names, times
def _safe(uid: str) -> str:
    u = re.sub(r"[^A-Za-z0-9@._-]", "-", str(uid or ""))[:120].strip(".-")
    if not u:
        raise DavError("Invalid id.")
    return u


def _aware(v) -> dt.datetime:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.astimezone()
    return dt.datetime.combine(v, dt.time()).astimezone()


def _naive_like(t: dt.datetime, sample):
    if isinstance(sample, dt.datetime) and sample.tzinfo:
        return t
    if isinstance(sample, dt.datetime):
        return t.astimezone().replace(tzinfo=None)
    return t.astimezone().replace(tzinfo=None)


def _parse_time(s: str, allday: bool):
    s = str(s or "").strip()
    if allday:
        return dt.date.fromisoformat(s[:10])
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.astimezone()


def _esc(v: str) -> str:
    return str(v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, cur = [], line.encode("utf-8")
    while len(cur) > 74:
        cut = 74
        while (cur[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(cur[:cut].decode("utf-8"))
        cur = b" " + cur[cut:]
    out.append(cur.decode("utf-8"))
    return "\r\n".join(out)


def _ics_time(v, key: str) -> str:
    if isinstance(v, dt.datetime):
        return f"{key}:{v.astimezone(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    return f"{key};VALUE=DATE:{v.strftime('%Y%m%d')}"


EMAIL_RE = re.compile(r"^[^@\s<>\"(),;:]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")


def ical(e: Dict[str, Any], organizer: Tuple[str, str], method: str = "", attendee_only: Optional[str] = None,
         partstat: str = "") -> str:
    """VCALENDAR with one VEVENT. method REQUEST/CANCEL/REPLY for invitations (iTIP)."""
    allday = bool(e.get("allday"))
    try:
        start = _parse_time(e["start"], allday)
        end = _parse_time(e.get("end") or e["start"], allday)
    except (KeyError, ValueError):
        raise DavError("Start and end are needed (date and time).")
    if allday and end <= start:
        end = start + dt.timedelta(days=1)
    if not allday and end <= start:
        end = start + dt.timedelta(hours=1)
    title = re.sub(r"\s+", " ", str(e.get("summary") or "")).strip()[:200]
    if not title:
        raise DavError("Please give the event a title.")
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN"]
    if method:
        lines.append(f"METHOD:{method}")
    lines += ["BEGIN:VEVENT", f"UID:{e['uid']}", f"DTSTAMP:{now}", _ics_time(start, "DTSTART"), _ics_time(end, "DTEND"),
              f"SUMMARY:{_esc(title)}", f"SEQUENCE:{int(e.get('sequence') or 0)}"]
    if e.get("location"):
        lines.append(f"LOCATION:{_esc(str(e['location'])[:300])}")
    if e.get("description"):
        lines.append(f"DESCRIPTION:{_esc(str(e['description'])[:8000])}")
    freq = str(e.get("repeat") or "").upper()
    if freq in FREQS and method != "REPLY":
        rr = f"RRULE:FREQ={freq}"
        if e.get("until"):
            try:
                rr += ";UNTIL=" + dt.date.fromisoformat(str(e["until"])[:10]).strftime("%Y%m%d") + ("" if allday else "T235959Z")
            except ValueError:
                pass
        lines.append(rr)
    if method == "CANCEL":
        lines.append("STATUS:CANCELLED")
    else:
        lines.append("STATUS:CONFIRMED")
    org_mail, org_name = organizer
    att = [a for a in (e.get("attendees") or []) if EMAIL_RE.match(str(a.get("email") or ""))][:100]
    if att or method:
        lines.append(f"ORGANIZER;CN={_esc(org_name or org_mail)}:mailto:{org_mail}")
    for a in att:
        if attendee_only and a["email"].lower() != attendee_only.lower():
            continue
        ps = (partstat if attendee_only else str(a.get("partstat") or "NEEDS-ACTION")).upper()
        if ps not in ("NEEDS-ACTION", "ACCEPTED", "DECLINED", "TENTATIVE", "DELEGATED"):
            ps = "NEEDS-ACTION"
        cn = f";CN={_esc(a.get('name'))}" if a.get("name") else ""
        lines.append(f"ATTENDEE{cn};ROLE=REQ-PARTICIPANT;PARTSTAT={ps};RSVP={'FALSE' if attendee_only else 'TRUE'}:mailto:{a['email']}")
    try:
        rem = int(e.get("reminder") or 0)
    except (TypeError, ValueError):
        rem = 0
    if rem > 0 and method != "REPLY":
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(title)}", f"TRIGGER:-PT{rem}M", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def _addr(v: str) -> str:
    return re.sub(r"(?i)^mailto:", "", str(v or "")).strip()


def event_json(ev) -> Dict[str, Any]:
    s = ev.dtstart.value
    allday = not isinstance(s, dt.datetime)
    e = ev.dtend.value if hasattr(ev, "dtend") else (s + (dt.timedelta(days=1) if allday else dt.timedelta(hours=1)))
    org = None
    if hasattr(ev, "organizer"):
        o = ev.organizer
        org = {"email": _addr(o.value), "name": str(o.params.get("CN", [""])[0])}
    att = []
    for a in ev.contents.get("attendee", []):
        att.append({"email": _addr(a.value), "name": str(a.params.get("CN", [""])[0]),
                    "partstat": str(a.params.get("PARTSTAT", ["NEEDS-ACTION"])[0]).upper()})
    rr = str(ev.rrule.value) if hasattr(ev, "rrule") else ""
    freq = (re.search(r"FREQ=(\w+)", rr) or [None, ""])[1]
    until = (re.search(r"UNTIL=(\d{8})", rr) or [None, ""])[1]
    rem = 0
    for al in ev.contents.get("valarm", []):
        m = re.match(r"-P(?:T(?:(\d+)H)?(?:(\d+)M)?|(\d+)D)", str(al.trigger.value) if hasattr(al, "trigger") and isinstance(al.trigger.value, str) else "")
        if hasattr(al, "trigger") and isinstance(al.trigger.value, dt.timedelta):
            rem = int(-al.trigger.value.total_seconds() // 60)
        elif m:
            rem = int(m.group(1) or 0) * 60 + int(m.group(2) or 0) + int(m.group(3) or 0) * 1440
    return {"uid": str(ev.uid.value), "summary": str(getattr(ev, "summary", None).value if hasattr(ev, "summary") else ""),
            "location": str(ev.location.value) if hasattr(ev, "location") else "",
            "description": str(ev.description.value) if hasattr(ev, "description") else "",
            "allday": allday, "start": (s.isoformat() if allday else _aware(s).isoformat()), "end": (e.isoformat() if allday else _aware(e).isoformat()),
            "organizer": org, "attendees": att, "repeat": freq.lower(),
            "until": f"{until[:4]}-{until[4:6]}-{until[6:]}" if until else "", "reminder": rem,
            "sequence": int(ev.sequence.value) if hasattr(ev, "sequence") else 0,
            "status": str(ev.status.value).upper() if hasattr(ev, "status") else ""}


def parse_invite(text: str) -> Optional[Dict[str, Any]]:
    """A text/calendar part of a mail → {method, event} (or None)."""
    import vobject
    try:
        cal = vobject.readOne(text, ignoreUnreadable=True)
    except Exception:  # noqa: BLE001
        return None
    method = str(cal.method.value).upper() if hasattr(cal, "method") else ""
    evs = [c for c in cal.getChildren() if c.name == "VEVENT"]
    if not evs:
        return None
    return {"method": method, "event": event_json(evs[0])}


def apply_reply(dav: Dav, user: str, reply: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A REPLY of an attendee → their PARTSTAT in the organizer's event."""
    ev = dav.event(user, reply["event"]["uid"])
    if not ev:
        return None
    changed = False
    for r in reply["event"]["attendees"]:
        for a in ev["attendees"]:
            if a["email"].lower() == r["email"].lower() and a["partstat"] != r["partstat"]:
                a["partstat"] = r["partstat"]
                changed = True
    if changed and ev.get("organizer"):
        dav.event_store_raw(user, ev["uid"], ical(ev, (ev["organizer"]["email"], ev["organizer"]["name"])))
    return ev


# ---------------------------------------------------------------- vCard
def card_json(c) -> Dict[str, Any]:
    def all_(k):
        return [str(x.value) for x in c.contents.get(k, []) if str(x.value).strip()]
    n = c.n.value if hasattr(c, "n") else None
    adr = ""
    if hasattr(c, "adr"):
        a = c.adr.value
        adr = ", ".join(x for x in (a.street, f"{a.code} {a.city}".strip(), a.country) if x)
    bday = str(c.bday.value)[:10] if hasattr(c, "bday") else ""
    return {"uid": str(c.uid.value) if hasattr(c, "uid") else "", "name": str(c.fn.value) if hasattr(c, "fn") else "",
            "given": n.given if n else "", "family": n.family if n else "", "emails": all_("email"), "phones": all_("tel"),
            "org": (";".join(c.org.value) if isinstance(c.org.value, list) else str(c.org.value)) if hasattr(c, "org") else "",
            "address": adr, "birthday": bday, "note": str(c.note.value) if hasattr(c, "note") else "",
            "callsign": str(c.contents["x-callsign"][0].value) if "x-callsign" in c.contents else "",
            "url": str(c.url.value) if hasattr(c, "url") else ""}


def card_text(uid: str, d: Dict[str, Any]) -> str:
    clean = lambda v, n=200: re.sub(r"[\r\n]+", " ", str(v or "")).strip()[:n]  # noqa: E731
    given, family = clean(d.get("given"), 80), clean(d.get("family"), 80)
    name = clean(d.get("name"), 160) or " ".join(x for x in (given, family) if x)
    emails = [e for e in (clean(x, 254) for x in (d.get("emails") or [])) if EMAIL_RE.match(e)][:10]
    if not name and not emails:
        raise DavError("A contact needs a name or an e-mail address.")
    lines = ["BEGIN:VCARD", "VERSION:3.0", f"PRODID:{PRODID}", f"UID:{uid}", f"FN:{_esc(name or emails[0])}",
             f"N:{_esc(family)};{_esc(given)};;;"]
    lines += [f"EMAIL;TYPE=INTERNET:{e}" for e in emails]
    lines += [f"TEL:{_esc(clean(p, 40))}" for p in (d.get("phones") or [])[:10] if clean(p, 40)]
    if d.get("org"):
        lines.append(f"ORG:{_esc(clean(d['org']))}")
    if d.get("address"):
        lines.append(f"ADR;TYPE=HOME:;;{_esc(clean(d['address'], 300))};;;;")
    if d.get("birthday") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d["birthday"])):
        lines.append(f"BDAY:{d['birthday']}")
    if d.get("callsign"):
        lines.append(f"X-CALLSIGN:{_esc(clean(d['callsign'], 20).upper())}")
    if d.get("url") and re.match(r"^https?://", str(d["url"])):
        lines.append(f"URL:{clean(d['url'], 300)}")
    if d.get("note"):
        lines.append(f"NOTE:{_esc(str(d['note'])[:4000])}")
    lines.append("END:VCARD")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def new_feed_token() -> str:
    return secrets.token_urlsafe(24)
