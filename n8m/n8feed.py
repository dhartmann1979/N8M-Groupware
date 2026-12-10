"""N8 Portal-Feed – Live-Zusammenfassung eines N8-Systems für die Portal-Seite des adn-frn-server.

Die Portal-Seite des adn-frn-server holt sich alle 30 Sekunden von HBlink4-FreeRadioID, N8 Crosslink, N8 Hotspot und
N8 Gateway eine kleine Zusammenfassung (Status, Kennzahlen, wer gerade spricht, zuletzt gehört), speichert sie in
SQLite zwischen und zeigt sie als Widgets am Rand. Diese Datei ist in allen N8-Systemen gleich.

Übertragung – Ende-zu-Ende verschlüsselt mit dem Sync-Schlüssel (zusätzlich zu HTTPS; der Schlüssel selbst reist nie):

    jede Anfrage und jede Antwort = b"N8PF1\\n" | salt (16) | nonce (16) | Geheimtext | tag (32)
    enc_key, mac_key = scrypt(Schlüssel, salt, 2^14, 8, 1)   (wie Master & Backup und die N8-Datensicherung)
    Geheimtext = JSON XOR SHAKE-256-Schlüsselstrom · tag = HMAC-SHA-256(mac_key, Kopf | Geheimtext)

    Anfrage  POST /api/n8/feed  {"path", "ts", "id", "data"}  – nur mit gültigem tag, für diesen Pfad, höchstens 5 min alt, einmal
    Antwort  {"id", "ts", "data": Zusammenfassung}             – muss die id der Anfrage tragen

Seit 2026-11-29 trägt die Anfrage in ``data`` die **Links des N8-Netzes**: ``{"links": [{"system", "title", "url", "local"}]}`` – das
Portal selbst und alle anderen Systeme mit Widget. Das gefragte System zeigt sie in seiner Link-Liste über Kreuz (wie Master und
Backup, mit dem Logo des Systems); ``links_from()`` prüft sie, ``NetLinks`` hält sie (verfallen nach 24 h ohne neue Anfrage).

⚡ Seit 2026-12-01 (adn-frn-server 2.66) **schickt das System selbst, sobald sich etwas ändert** (Push) – die Portal-Seite
ist damit so live wie die eigene Seite, bei wenig Verkehr: eine kleine Nachricht nur bei einer Änderung (höchstens 1× je
Sekunde) und sonst alle 5 Minuten ein Lebenszeichen. Das Portal sagt in jeder Anfrage, wohin:

    data["push"] = {"url": "https://www.example.org/api/n8/feed/push", "id": <Nummer des Widgets>, "min": 1, "beat": 300}

    Push  POST <url>  Kopf X-N8-Feed-Widget: <id>  Körper = seal({"path": "/api/n8/feed/push", "ts", "id", "data": Zusammenfassung})

``Pusher`` erledigt das auf der Seite des Systems (``note()`` mit den Daten jeder Anfrage, ``start()`` einmal beim Start);
``open_push()`` prüft auf der Seite des Portals. Ohne Push (ältere Systeme) fragt das Portal weiter im eingestellten Abstand,
mit Push nur noch alle 15 Minuten (damit das System die Adresse behält). Fragt das Portal 30 Minuten lang nicht, hört das
System auf zu schicken.

Zusammenfassung (``summary()``):

    {"feed": 1, "system": "hblink4" | "crosslink" | "hotspot" | "gateway" | "groupware", "title", "version", "time",
     "status": "ok" | "warn" | "down", "status_text",
     "kpis":       [{"label", "value"}]                                   – höchstens 4
     "on_air":     [{"call", "name", "where"}]                            – wer gerade spricht
     "last_heard": [{"call", "name", "where", "ts", "duration"}]}         – höchstens 8, neueste zuerst

Keine IP-Adressen, keine Ports, keine Konten – nur, was die öffentliche Live-Seite auch zeigt.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Union

MAGIC = b"N8PF1\n"
PATH = "/api/n8/feed"
CTYPE = "application/x-n8-feed"
MAX_AGE = 300
MIN_KEY = 24
CHUNK = 1 << 20
SYSTEMS = ("hblink4", "crosslink", "hotspot", "gateway", "groupware")
PUSH_PATH = "/api/n8/feed/push"
PUSH_HEADER = "X-N8-Feed-Widget"
PUSH_MIN = 1.0           # seconds between two pushes at least
PUSH_BEAT = 300          # a push at least this often, also without a change – the portal sees the push is alive
PUSH_TTL = 1800          # without a request of the portal for this long the system stops pushing


class FeedError(Exception):
    """Text is shown to the admin."""


def new_key() -> str:
    return secrets.token_urlsafe(32)


# ---------------------------------------------------------------- encryption
def _keys(secret: str, salt: bytes):
    k = hashlib.scrypt(secret.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=64, maxmem=64 * 1024 * 1024)
    return k[:32], k[32:]


def _xor(data: bytes, enc: bytes, nonce: bytes, i: int) -> bytes:
    ks = hashlib.shake_256(enc + nonce + i.to_bytes(8, "big")).digest(len(data))
    return (int.from_bytes(data, "big") ^ int.from_bytes(ks, "big")).to_bytes(len(data), "big")


def seal(obj: Any, key: str) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(16)
    enc, mac = _keys(key, salt)
    plain = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
    ct = b"".join(_xor(plain[o:o + CHUNK], enc, nonce, i) for i, o in enumerate(range(0, len(plain), CHUNK)))
    head = MAGIC + salt + nonce
    return head + ct + hmac.new(mac, head + ct, hashlib.sha256).digest()


def unseal(blob: bytes, key: str) -> Any:
    n = len(MAGIC)
    if not key or not isinstance(blob, (bytes, bytearray)) or len(blob) < n + 64 or blob[:n] != MAGIC:
        raise FeedError("not encrypted with the sync key")
    salt, nonce, ct, tag = blob[n:n + 16], blob[n + 16:n + 32], blob[n + 32:-32], blob[-32:]
    enc, mac = _keys(key, salt)
    if not hmac.compare_digest(tag, hmac.new(mac, blob[:n + 32] + ct, hashlib.sha256).digest()):
        raise FeedError("wrong sync key")
    plain = b"".join(_xor(ct[o:o + CHUNK], enc, nonce, i) for i, o in enumerate(range(0, len(ct), CHUNK)))
    try:
        return json.loads(plain)
    except ValueError:
        raise FeedError("broken message") from None


class Replay:
    """Request ids of the last minutes – a recorded request cannot be sent again."""
    def __init__(self) -> None:
        self.seen: Dict[str, float] = {}

    def check(self, msg: Dict[str, Any], path: str = PATH) -> None:
        now = time.time()
        self.seen = {k: t for k, t in self.seen.items() if now - t < 2 * MAX_AGE}
        rid = str(msg.get("id") or "")
        if msg.get("path") != path or not rid or abs(now - float(msg.get("ts") or 0)) > MAX_AGE:
            raise FeedError("request expired or for another address – are the clocks right?")
        if rid in self.seen:
            raise FeedError("request already used")
        self.seen[rid] = now


# ---------------------------------------------------------------- the side that answers (HBlink4, Crosslink, Hotspot, Gateway)
def is_local(ip: str) -> bool:
    """LAN or this machine – N8 Hotspot and N8 Gateway answer only there."""
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return a.is_private or a.is_loopback or a.is_link_local


def answer_request(blob: bytes, key: str, replay: Replay, build, on_data=None) -> bytes:
    """Open the request (FeedError if not valid), build the summary with ``build()`` and seal the answer.
    ``on_data(data)`` gets what the portal sent along (the links of the N8 network) – only from a valid request."""
    if not key or len(key) < MIN_KEY:
        raise FeedError("portal feed is off (no sync key set)")
    if len(blob or b"") > 64 * 1024:
        raise FeedError("too large")
    msg = unseal(blob, key)
    if not isinstance(msg, dict):
        raise FeedError("broken message")
    replay.check(msg)
    if on_data is not None and isinstance(msg.get("data"), dict):
        try:
            on_data(msg["data"])
        except Exception:  # noqa: BLE001 – the links never stop the answer
            pass
    return seal({"id": msg.get("id"), "ts": time.time(), "data": build()}, key)


# ---------------------------------------------------------------- ⚡ push: the system sends when something changes (2026-12-01)
_URL_RE = r"^https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~\-/]*)?$"


def push_target(portal_url: str, wid: int, beat: int = PUSH_BEAT) -> Dict[str, Any]:
    """What the portal sends along in every request: where and how often the system may push."""
    return {"url": (portal_url or "").strip().rstrip("/") + PUSH_PATH, "id": int(wid), "min": PUSH_MIN, "beat": int(beat)}


def push_target_from(data: Any) -> Optional[Dict[str, Any]]:
    """The push target of a request – checked (http(s) address ending in the push path, a widget number, sane intervals)."""
    t = data.get("push") if isinstance(data, dict) else None
    if not isinstance(t, dict):
        return None
    url = str(t.get("url") or "").strip()
    try:
        wid = int(t.get("id"))
        mn = max(PUSH_MIN, min(60.0, float(t.get("min") or PUSH_MIN)))
        beat = max(30, min(3600, int(t.get("beat") or PUSH_BEAT)))
    except (TypeError, ValueError):
        return None
    if wid <= 0 or not url.endswith(PUSH_PATH) or not re.match(_URL_RE, url):
        return None
    return {"url": url, "id": wid, "min": mn, "beat": beat}


def _sig(summary: Dict[str, Any]) -> str:
    """Fingerprint of a summary without its time – only a real change counts."""
    return hashlib.sha256(json.dumps({k: v for k, v in summary.items() if k != "time"}, sort_keys=True, ensure_ascii=False,
                                     default=str).encode()).hexdigest()


class Pusher:
    """The side that answers (HBlink4, Crosslink, Hotspot, Gateway): sends the summary to the portal when it changes.

        pusher = n8feed.Pusher(lambda: settings["portal_feed_key"], build_summary, agent="N8 Crosslink/1.30")
        pusher.start()                                         # once, a small thread – asks build() every second
        n8feed.answer_request(blob, key, replay, build_summary, on_data=lambda d: (links.store(d), pusher.note(d)))

    ``build()`` must be cheap (it is the same function the portal's requests use). Nothing is sent before the portal asked once,
    and nothing after 30 minutes without a request of the portal."""

    def __init__(self, key: Union[str, Callable[[], str]], build: Callable[[], Dict[str, Any]], agent: str = "n8feed",
                 timeout: float = 8) -> None:
        self.key, self.build, self.agent, self.timeout = key, build, agent, timeout
        self.target: Optional[Dict[str, Any]] = None
        self.seen = 0.0                   # last request of the portal
        self.last = 0.0                   # last push (sent or tried)
        self.sig = ""
        self.fails = 0
        self.sent = 0
        self.error = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def note(self, data: Any) -> None:
        """Call with the data of every valid request of the portal (``on_data`` of ``answer_request``)."""
        t = push_target_from(data)
        if t:
            if not self.target or t["url"] != self.target["url"] or t["id"] != self.target["id"]:
                self.sig, self.fails = "", 0           # a new portal gets the summary at once
            self.target, self.seen = t, time.time()

    def _key(self) -> str:
        return (self.key() if callable(self.key) else self.key) or ""

    def tick(self, now: Optional[float] = None) -> bool:
        """One check: push if the summary changed (or the heartbeat is due). True if something was sent."""
        now = time.time() if now is None else now
        t = self.target
        key = self._key()
        if not t or now - self.seen > PUSH_TTL or len(key) < MIN_KEY:
            return False
        if self.fails and now - self.last < min(300, 5 * 2 ** min(self.fails, 6)):
            return False                                  # the portal is not reachable – try again later, less often
        if now - self.last < t["min"]:
            return False
        summary = self.build()
        sig = _sig(summary)
        if sig == self.sig and now - self.last < t["beat"]:
            return False
        self.last = now
        body = seal({"path": PUSH_PATH, "ts": time.time(), "id": secrets.token_hex(16), "data": summary}, key)
        req = urllib.request.Request(t["url"], data=body, method="POST",
                                     headers={"X-N8": "1", "Content-Type": CTYPE, PUSH_HEADER: str(t["id"]), "User-Agent": self.agent})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ssl.create_default_context()) as r:
                r.read(4096)
        except urllib.error.HTTPError as e:
            self.fails += 1
            self.error = f"HTTP {e.code}"
            if e.code in (403, 404, 410):                 # the portal does not want it (any more) – wait for its next request
                self.target = None
            return False
        except (urllib.error.URLError, OSError) as e:
            self.fails += 1
            self.error = f"not reachable ({getattr(e, 'reason', e)})"
            return False
        self.sig, self.fails, self.error = sig, 0, ""
        self.sent += 1
        return True

    def run(self, every: float = 1.0) -> None:
        while not self._stop.wait(every):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 – the push never stops the system
                self.fails += 1

    def start(self, every: float = 1.0) -> "Pusher":
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self.run, args=(every,), name="n8feed-push", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> Dict[str, Any]:
        return {"active": bool(self.target) and time.time() - self.seen <= PUSH_TTL, "sent": self.sent, "last": self.last,
                "error": self.error}


def open_push(blob: bytes, key: str, replay: Replay) -> Dict[str, Any]:
    """The portal's side: open a push, check it (key, path, age, once) and return the summary."""
    if len(blob or b"") > 64 * 1024:
        raise FeedError("too large")
    msg = unseal(blob, key)
    if not isinstance(msg, dict):
        raise FeedError("broken message")
    replay.check(msg, PUSH_PATH)
    data = msg.get("data")
    if not isinstance(data, dict) or data.get("feed") != 1:
        raise FeedError("this is not a portal feed of an N8 system")
    return data


# ---------------------------------------------------------------- 🔗 links of the N8 network (across, like Master & Backup)
NET_SYSTEMS = ("frn", "hblink4", "crosslink", "hotspot", "gateway", "groupware")
NET_ICONS = {"frn": "🎙️", "hblink4": "📡", "crosslink": "🔀", "hotspot": "📶", "gateway": "🛰️", "groupware": "✉️"}
NET_MAX_AGE = 24 * 3600


def links_from(data: Any) -> List[Dict[str, Any]]:
    """The links the portal sent – checked: known systems, http(s) addresses, short titles, at most 8."""
    out, seen = [], set()
    for x in (data or {}).get("links") or [] if isinstance(data, dict) else []:
        if not isinstance(x, dict):
            continue
        sysid, url = str(x.get("system") or ""), str(x.get("url") or "").strip().rstrip("/")
        if sysid not in NET_SYSTEMS or not re.match(r"^https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~\-/]*)?$", url) or url in seen:
            continue
        seen.add(url)
        out.append({"system": sysid, "title": _cut(x.get("title"), 60) or sysid, "url": url + "/", "local": bool(x.get("local"))})
        if len(out) >= 8:
            break
    return out


class NetLinks:
    """Links of the N8 network for the link list of this system – kept in a small JSON file, gone after 24 h without the portal."""
    def __init__(self, path) -> None:
        self.path = path

    def store(self, data: Any) -> None:
        if not isinstance(data, dict) or "links" not in data:
            return                                    # e.g. the FRN backup – it asks too, but only the master sends the links
        links = links_from(data)
        old = self.read(raw=True)
        if old.get("links") == links and time.time() - float(old.get("time") or 0) < 600:
            return                                    # every 30 s a request – write at most every 10 minutes
        tmp = str(self.path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"time": time.time(), "links": links}, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def read(self, raw: bool = False) -> Dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        if raw:
            return d if isinstance(d, dict) else {}
        if not isinstance(d, dict) or time.time() - float(d.get("time") or 0) > NET_MAX_AGE:
            return {"time": 0, "links": []}
        return d

    def items(self, viewer_local: bool = True, logo_base: str = "/static/n8logos/") -> List[Dict[str, Any]]:
        """Entries for the link list: logo of the system, local-only systems (hotspot, gateway) only for viewers in the LAN."""
        return [{"label": x["title"], "url": x["url"], "icon": NET_ICONS.get(x["system"], "🔗"), "logo": f"{logo_base}{x['system']}-mini.svg",
                 "system": x["system"], "new_tab": True, "site_icon": False, "auto": "n8net"}
                for x in self.read().get("links", []) if viewer_local or not x.get("local")]


def _cut(v: Any, n: int = 60) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:n]


def summary(system: str, title: str, version: str, status: str = "ok", status_text: str = "",
            kpis: Optional[List] = None, on_air: Optional[List[Dict[str, Any]]] = None,
            last_heard: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    def person(d: Dict[str, Any], lh: bool) -> Dict[str, Any]:
        out = {"call": _cut(d.get("call"), 20), "name": _cut(d.get("name"), 40), "where": _cut(d.get("where"), 60)}
        if lh:
            try:
                out["ts"] = float(d.get("ts") or 0)
            except (TypeError, ValueError):
                out["ts"] = 0.0
            try:
                out["duration"] = round(float(d.get("duration") or 0), 1)
            except (TypeError, ValueError):
                out["duration"] = 0.0
        return out
    return {"feed": 1, "system": system if system in SYSTEMS else "other", "title": _cut(title, 80), "version": _cut(version, 30),
            "time": time.time(), "status": status if status in ("ok", "warn", "down") else "warn", "status_text": _cut(status_text, 120),
            "kpis": [{"label": _cut(k, 30), "value": _cut(v, 20)} for k, v in (kpis or [])][:4],
            "on_air": [person(x, False) for x in (on_air or [])][:4],
            "last_heard": [person(x, True) for x in (last_heard or [])][:8]}


def midnight(now: Optional[float] = None) -> float:
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def fmt_dur(s: float) -> str:
    s = int(s or 0)
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


# ---------------------------------------------------------------- the side that asks (portal of the adn-frn-server)
def fetch(url: str, key: str, timeout: float = 12, agent: str = "n8feed", data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ask a system for its summary (``data``: what goes along, e.g. the links of the N8 network). FeedError with a readable reason."""
    url = (url or "").strip().rstrip("/")
    if not re.match(r"^https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~\-/]*)?$", url):
        raise FeedError("address: enter the dashboard address of the system, e.g. https://dmr.example.org")
    if not key:
        raise FeedError("no sync key set")
    rid = secrets.token_hex(16)
    body = seal({"path": PATH, "ts": time.time(), "id": rid, "data": data or {}}, key)
    req = urllib.request.Request(url + PATH, data=body, method="POST",
                                 headers={"X-N8": "1", "X-Dashboard": "1", "Content-Type": CTYPE, "Accept": CTYPE, "User-Agent": agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            raw = r.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096) or b"{}")
            msg = msg.get("error") or msg.get("detail") or ""
        except ValueError:
            msg = ""
        if e.code in (401, 403):
            raise FeedError(f"refused: {msg or 'wrong sync key'}") from None
        if e.code in (404, 405):
            raise FeedError("the system does not know the portal feed yet – update it") from None
        raise FeedError(f"HTTP {e.code}{': ' + str(msg) if msg else ''}") from None
    except (urllib.error.URLError, OSError) as e:
        raise FeedError(f"not reachable ({getattr(e, 'reason', e)})") from None
    try:
        out = unseal(raw, key)
    except FeedError:
        raise FeedError("the answer is not encrypted with the sync key (wrong address or key?)") from None
    if not isinstance(out, dict) or out.get("id") != rid or not isinstance(out.get("data"), dict):
        raise FeedError("the answer does not belong to this request")
    return out["data"]
