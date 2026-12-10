"""N8 Ticker 1.0 – 📰 News-Ticker des N8-Portals für die anderen N8-Systeme (gleich in allen Repositorys).

Das N8-Portal (adn-frn-server, https://www.auf-der-nachtschicht.de) liefert die neuesten Schlagzeilen unter
``GET /api/portal/ticker``. Jedes N8-System zeigt sie mit ``N8Kit.ticker()`` (N8 Kit 1.7.0) als schmale Leiste unter der
Kopfzeile. Damit der Browser der Besucher dafür **nicht** selbst beim Portal anfragen muss (Datenschutz, Content-Security-Policy
``connect-src 'self'``), holt der Server des Systems die Schlagzeilen und reicht sie unter ``/api/n8/ticker`` weiter:

* höchstens einmal je ``ttl`` Sekunden (Standard 120) – egal wie viele Besucher die Seite offen haben,
* bedingt: schickt das Portal ein ``ETag``, fragt der nächste Abruf mit ``If-None-Match`` – ohne Änderung antwortet es mit 304,
  es wird nichts übertragen,
* ist das Portal nicht erreichbar, bleibt die letzte Antwort bis zu einer Stunde stehen, danach ist der Ticker ausgeblendet.

    ticker = N8Ticker(lambda: "https://www.auf-der-nachtschicht.de")   # Adresse des Portals (z. B. die Quelle von N8 Legal)
    ticker.get()    -> {"enabled", "title", "portal", "items": [{id, title, category, category_label, icon, pinned, published_at, url}]}

Nur Standardbibliothek, hängt an keinem Web-Framework.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

VERSION = "1.0.0"
PATH = "/api/portal/ticker"
DEFAULT_PORTAL = "https://www.auf-der-nachtschicht.de"
MAX_BYTES = 256 * 1024
MAX_ITEMS = 15
STALE = 3600                     # so lange bleibt die letzte Antwort stehen, wenn das Portal nicht antwortet
OFF: Dict[str, Any] = {"enabled": False, "title": "", "portal": "", "items": []}


def _http_fetch(url: str, headers: Dict[str, str]):
    req = urllib.request.Request(url, headers={"User-Agent": "N8-Ticker/" + VERSION, "Accept": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:          # noqa: S310 – nur http(s), siehe _url()
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, {k.lower(): v for k, v in (e.headers or {}).items()}, b""
        raise


def _url(u: Any) -> str:
    u = str(u or "").strip()
    p = urllib.parse.urlparse(u)
    return u if p.scheme in ("http", "https") and p.netloc else ""


def _s(v: Any, n: int = 200) -> str:
    return str(v if v is not None else "")[:n]


def clean(d: Any) -> Dict[str, Any]:
    """Nur die bekannten Felder, gekürzt, nur http(s)-Links – das Portal ist eine fremde Quelle."""
    if not isinstance(d, dict):
        raise ValueError("keine Ticker-Antwort")
    items = []
    for n in (d.get("items") or [])[:MAX_ITEMS]:
        if not isinstance(n, dict) or not _s(n.get("title")).strip():
            continue
        try:
            ts = float(n.get("published_at") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        items.append({"id": _s(n.get("id"), 20), "title": _s(n.get("title")).strip(), "category": _s(n.get("category"), 20),
                      "category_label": _s(n.get("category_label"), 40), "icon": _s(n.get("icon"), 8), "pinned": bool(n.get("pinned")),
                      "published_at": ts, "url": _url(n.get("url"))})
    return {"enabled": bool(d.get("enabled")) and bool(items), "title": _s(d.get("title"), 120), "portal": _url(d.get("portal")), "items": items}


class N8Ticker:
    def __init__(self, portal: Callable[[], str] = lambda: DEFAULT_PORTAL, *, ttl: int = 120,
                 fetch: Optional[Callable[[str, Dict[str, str]], Any]] = None) -> None:
        self._portal = portal
        self.ttl = max(30, int(ttl))
        self._fetch = fetch or _http_fetch
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = dict(OFF)
        self._etag = ""
        self._ok_at = 0.0          # letzte gültige Antwort
        self._at = float("-inf")   # letzter Versuch
        self._src = ""
        self.fetches = 0           # Abrufe beim Portal (für Tests und den Status)
        self.not_modified = 0      # davon mit 304 beantwortet
        self.error = ""

    def source(self) -> str:
        base = _url(str(self._portal() or DEFAULT_PORTAL).rstrip("/")) or DEFAULT_PORTAL
        return base.rstrip("/") + PATH

    def get(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now is None else now
        with self._lock:
            src = self.source()
            if src != self._src:                       # andere Portal-Adresse: neu anfangen
                self._src, self._etag, self._data, self._ok_at, self._at = src, "", dict(OFF), 0.0, float("-inf")
            if now - self._at >= self.ttl:
                self._at = now
                self._refresh(src, now)
            if now - self._ok_at > STALE:
                return dict(OFF)
            return self._data

    def _refresh(self, src: str, now: float) -> None:
        self.fetches += 1
        try:
            status, headers, body = self._fetch(src, {"If-None-Match": self._etag} if self._etag else {})
            if status == 304 and self._etag:
                self.not_modified += 1
                self._ok_at, self.error = now, ""
                return
            if status != 200:
                raise OSError(f"HTTP {status}")
            if len(body or b"") > MAX_BYTES:
                raise ValueError("Antwort zu groß")
            self._data = clean(json.loads(body))
            self._etag = str((headers or {}).get("etag") or "")
            self._ok_at, self.error = now, ""
        except Exception as e:  # noqa: BLE001 – der Ticker darf nie eine Seite stören
            self.error = str(e)[:200]

    def status(self) -> Dict[str, Any]:
        return {"source": self._src or self.source(), "fetches": self.fetches, "not_modified": self.not_modified,
                "ok_at": self._ok_at, "error": self.error, "items": len(self._data.get("items") or [])}
