"""N8 Notzugang 1.0 – ein Admin-Zugang für den Notfall, festgelegt im N8-Portal und an alle N8-Systeme verteilt.
Gemeinsamer Baustein der N8schicht-Projekte (gleich in allen Repositorys, wie n8feed.py und n8_legal.py).

Wozu: Sind auf einem N8-System die eigenen Konten kaputt, vergessen oder gesperrt, kommt ein Admin trotzdem hinein – mit dem
Notzugang, den das Portal (adn-frn-server, 🔐 Admin → 🆘 Notzugang) festlegt. Das Portal verteilt ihn an HBlink4-FreeRadioID,
N8 Crosslink, N8 Hotspot und N8 Gateway (und über Master & Backup an den Backup-Server).

Übertragung: im Portal-Feed (n8feed.py), also Ende-zu-Ende verschlüsselt und signiert mit dem Sync-Schlüssel des Widgets, nur
an Systeme mit gültigem Schlüssel, Antwort nur auf eine gültige Anfrage. Übertragen wird **nur der scrypt-Hash** des
Passworts, nie das Passwort. Jede Änderung trägt eine Revision (Zeit in ms); ein System übernimmt nur eine neuere – ein
aufgezeichneter alter Stand kann einen Widerruf nicht rückgängig machen.

    Portal → System, in den Daten jeder Feed-Anfrage:
        data["emergency"] = {"v": 1, "rev": 1764670000000, "active": true, "user": "n8-notzugang", "hash": "scrypt$…",
                             "by": "daniel", "set_at": 1764670000.0}
        widerrufen:         {"v": 1, "rev": …, "active": false}

    System → Portal, in jeder Zusammenfassung (Antwort und Push), nur wenn das System einen Stand des Portals hat:
        summary["emergency"] = {"v": 1, "rev": <angekommene Revision>, "active": bool, "accept": bool,
                                "events": [{"id", "ts", "kind": "login" | "locked" | "revoked", "user", "ip"}]}

    Das Portal nimmt "emergency" aus der Zusammenfassung heraus (nie öffentlich), merkt sich je System die angekommene Revision,
    trägt neue Ereignisse ins Protokoll ein und schickt den Admins eine Sicherheits-Mail.

Auf dem System:

    em = N8Emergency(load, save, system="N8 Crosslink", ensure_user=…, drop_user=…, log=…)
        load() -> dict | None, save(dict)   Zustand (JSON) in der Datenbank des Systems
        ensure_user(name) -> bool           lokales Admin-Konto „name“ anlegen bzw. entsperren; True = neu angelegt
        drop_user(name)                     ein (vom Notzugang angelegtes) Konto samt Sitzungen entfernen
        log(level, text)                    Ereignis ins eigene Protokoll
    em.from_feed(data)                      in on_data von n8feed.answer_request – übernimmt einen neueren Stand
    em.login(user, password, ip) -> str|None   nach einer fehlgeschlagenen lokalen Anmeldung: Name des lokalen Kontos oder None
    em.report()                             für die Zusammenfassung (None, solange kein Stand des Portals da ist)
    em.status()                             für das Adminpanel (ohne Hash)
    em.set_accept(bool)                     „Notzugang vom Portal annehmen“ (Standard: an)

Sperre: 5 falsche Passwörter für den Notzugang in 15 Minuten sperren ihn für 15 Minuten (das Portal erfährt es).
2FA bleibt freiwillig – der Notzugang selbst hat keinen zweiten Faktor, darum: langes Passwort, sparsam verwenden.
Hängt an keinem Web-Framework, nur Standardbibliothek.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional

VERSION = "1.0.0"
FEED_KEY = "emergency"
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
HASH_RE = re.compile(r"^scrypt\$(\d{4,7})\$(\d{1,2})\$(\d)\$([A-Za-z0-9+/=]{16,64})\$([A-Za-z0-9+/=]{40,100})$")
MIN_PASSWORD = 12
MAX_FAILS = 5
WINDOW = 900
MAX_EVENTS = 30
EVENT_KINDS = ("login", "locked", "revoked")
_N, _R, _P = 2 ** 14, 8, 1

DEFAULTS: Dict[str, Any] = {
    "rev": 0,            # Revision des Portals (0 = noch nie etwas bekommen)
    "active": False,
    "user": "",
    "hash": "",
    "by": "",
    "set_at": 0.0,
    "received": 0.0,     # wann dieser Stand ankam
    "accept": True,      # Notzugang vom Portal annehmen (im Adminpanel abschaltbar)
    "made": [],          # Konten, die der Notzugang selbst angelegt hat (nur die werden beim Widerruf entfernt)
    "events": [],        # letzte Ereignisse, gehen ans Portal
    "fails": [],         # Zeitpunkte falscher Passwörter
    "locked_until": 0.0,
}


class EmergencyError(Exception):
    """Text wird dem Admin gezeigt."""


# ---------------------------------------------------------------- Hash (gleiches Format wie die Konten der N8-Systeme)
def make_hash(password: str) -> str:
    if len(password or "") < MIN_PASSWORD:
        raise EmergencyError(f"Das Passwort des Notzugangs braucht mindestens {MIN_PASSWORD} Zeichen.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def check_hash(stored: str) -> bool:
    """Nur vernünftige Parameter (ein manipulierter Stand darf das System nicht mit riesigem scrypt lahmlegen)."""
    m = HASH_RE.match(stored or "")
    if not m:
        return False
    n, r, p = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return n in (2 ** 14, 2 ** 15, 2 ** 16) and r == 8 and 1 <= p <= 2


def verify(password: str, stored: str) -> bool:
    if not check_hash(stored):
        return False
    try:
        _, n, r, p, salt, want = stored.split("$")
        want_b = base64.b64decode(want)
        dk = hashlib.scrypt((password or "").encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                            dklen=len(want_b), maxmem=160 * 1024 * 1024)
        return hmac.compare_digest(dk, want_b)
    except Exception:  # noqa: BLE001
        return False


def new_rev(old: int = 0) -> int:
    """Revision = Zeit in ms, mindestens alte + 1 (auch wenn die Uhr zurückspringt)."""
    return max(int(time.time() * 1000), int(old or 0) + 1)


# ---------------------------------------------------------------- Portal-Seite
def payload(cfg: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Was das Portal in jeder Feed-Anfrage mitschickt (None = noch nie ein Notzugang festgelegt)."""
    if not cfg or not int(cfg.get("rev") or 0):
        return None
    if not cfg.get("active") or not cfg.get("hash"):
        return {"v": 1, "rev": int(cfg["rev"]), "active": False}
    return {"v": 1, "rev": int(cfg["rev"]), "active": True, "user": cfg["user"], "hash": cfg["hash"],
            "by": str(cfg.get("by") or "")[:40], "set_at": float(cfg.get("set_at") or 0)}


def report_from(summary: Any) -> Optional[Dict[str, Any]]:
    """Die Rückmeldung eines Systems aus seiner Zusammenfassung – geprüft. Nimmt sie aus ``summary`` heraus."""
    if not isinstance(summary, dict):
        return None
    r = summary.pop(FEED_KEY, None)
    if not isinstance(r, dict):
        return None
    try:
        out = {"rev": int(r.get("rev") or 0), "active": bool(r.get("active")), "accept": bool(r.get("accept", True)), "events": []}
    except (TypeError, ValueError):
        return None
    for e in (r.get("events") or [])[:MAX_EVENTS] if isinstance(r.get("events"), list) else []:
        if not isinstance(e, dict) or e.get("kind") not in EVENT_KINDS or not re.fullmatch(r"[0-9a-f]{8,32}", str(e.get("id") or "")):
            continue
        try:
            ts = float(e.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        out["events"].append({"id": str(e["id"]), "ts": ts, "kind": e["kind"], "user": _cut(e.get("user"), 32), "ip": _cut(e.get("ip"), 64)})
    return out


# ---------------------------------------------------------------- System-Seite
def clean(d: Any) -> Optional[Dict[str, Any]]:
    """Ein Stand des Portals – geprüft (None = unbrauchbar)."""
    if not isinstance(d, dict) or d.get("v") != 1:
        return None
    try:
        rev = int(d.get("rev") or 0)
    except (TypeError, ValueError):
        return None
    if rev <= 0:
        return None
    if not d.get("active"):
        return {"rev": rev, "active": False, "user": "", "hash": "", "by": "", "set_at": 0.0}
    user, h = str(d.get("user") or ""), str(d.get("hash") or "")
    if not NAME_RE.match(user) or not check_hash(h):
        return None
    try:
        set_at = float(d.get("set_at") or 0)
    except (TypeError, ValueError):
        set_at = 0.0
    return {"rev": rev, "active": True, "user": user, "hash": h, "by": _cut(d.get("by"), 40), "set_at": set_at}


class N8Emergency:
    def __init__(self, load: Callable[[], Optional[Dict[str, Any]]], save: Callable[[Dict[str, Any]], None], system: str = "N8",
                 ensure_user: Optional[Callable[[str], bool]] = None, drop_user: Optional[Callable[[str], None]] = None,
                 log: Optional[Callable[[str, str], None]] = None) -> None:
        self._load, self._save, self.system = load, save, system
        self.ensure_user, self.drop_user, self._log = ensure_user, drop_user, log
        self.lock = threading.RLock()

    # ------------------------------------------------------------ Zustand
    def state(self) -> Dict[str, Any]:
        try:
            d = self._load() or {}
        except Exception:  # noqa: BLE001
            d = {}
        out = copy.deepcopy(DEFAULTS)
        if isinstance(d, dict):
            out.update({k: v for k, v in d.items() if k in DEFAULTS})
        return out

    def _put(self, st: Dict[str, Any]) -> None:
        self._save({k: st[k] for k in DEFAULTS})

    def log(self, level: str, text: str) -> None:
        if self._log:
            try:
                self._log(level, text)
            except Exception:  # noqa: BLE001
                pass

    def _event(self, st: Dict[str, Any], kind: str, user: str = "", ip: str = "") -> None:
        st["events"] = (list(st.get("events") or []) + [{"id": secrets.token_hex(8), "ts": time.time(), "kind": kind,
                                                         "user": _cut(user, 32), "ip": _cut(ip, 64)}])[-MAX_EVENTS:]

    # ------------------------------------------------------------ vom Portal
    def from_feed(self, data: Any) -> bool:
        """Übernimmt einen neueren Stand aus den Daten einer gültigen Feed-Anfrage. True = geändert."""
        if not isinstance(data, dict) or FEED_KEY not in data:
            return False
        new = clean(data.get(FEED_KEY))
        if not new:
            return False
        with self.lock:
            st = self.state()
            if new["rev"] <= int(st.get("rev") or 0):
                return False                             # älter oder gleich – ein alter Stand hebt keinen Widerruf auf
            old_user = st["user"] if st.get("active") else ""
            st.update(new, received=time.time(), fails=[], locked_until=0.0)
            gone = [u for u in st.get("made") or [] if not new["active"] or u.lower() != new["user"].lower()]
            for u in gone:                               # widerrufen oder umbenannt: das angelegte Konto verschwindet
                if self.drop_user:
                    try:
                        self.drop_user(u)
                    except Exception:  # noqa: BLE001
                        pass
            st["made"] = [u for u in st.get("made") or [] if u not in gone]
            if not new["active"] and old_user:
                self._event(st, "revoked", old_user)
            self._put(st)
        if new["active"]:
            self.log("info", f"🆘 Notzugang vom Portal übernommen: {new['user']}" + (f" (festgelegt von {new['by']})" if new["by"] else ""))
        else:
            self.log("info", "🆘 Notzugang vom Portal widerrufen")
        return True

    # ------------------------------------------------------------ Anmeldung
    def active(self) -> bool:
        st = self.state()
        return bool(st["accept"] and st["active"] and st["user"] and st["hash"])

    def is_user(self, name: str) -> bool:
        st = self.state()
        return bool(st["active"] and st["user"] and (name or "").strip().lower() == st["user"].lower())

    def confirm(self, username: str, password: str, ip: str = "") -> bool:
        """Passwort des Notzugangs noch einmal bestätigen (vor einer gefährlichen Aktion) – zählt Fehlversuche, ohne Ereignis."""
        return self.login(username, password, ip, confirm=True) is not None

    def login(self, username: str, password: str, ip: str = "", confirm: bool = False) -> Optional[str]:
        """Nach einer fehlgeschlagenen lokalen Anmeldung aufrufen. Gibt den Namen des lokalen Admin-Kontos zurück
        (angelegt bzw. entsperrt) oder None. Andere Namen kosten nichts (kein scrypt)."""
        name = (username or "").strip()
        with self.lock:
            st = self.state()
            if not (st["accept"] and st["active"] and st["user"] and st["hash"]) or name.lower() != st["user"].lower():
                return None
            now = time.time()
            if now < float(st.get("locked_until") or 0):
                return None
        ok = verify(password, st["hash"])                # scrypt außerhalb der Sperre
        with self.lock:
            st = self.state()
            if not st["active"] or name.lower() != st["user"].lower():
                return None
            now = time.time()
            if not ok:
                st["fails"] = [t for t in st.get("fails") or [] if now - float(t) < WINDOW] + [now]
                if len(st["fails"]) >= MAX_FAILS:
                    st["locked_until"], st["fails"] = now + WINDOW, []
                    self._event(st, "locked", st["user"], ip)
                    self.log("warn", f"🆘 Notzugang nach {MAX_FAILS} falschen Passwörtern für 15 Minuten gesperrt ({ip})")
                self._put(st)
                return None
            user = st["user"]
            if confirm:
                if st["fails"]:
                    st["fails"] = []
                    self._put(st)
                return user
            created = False
            if self.ensure_user:
                try:
                    created = bool(self.ensure_user(user))
                except Exception as e:  # noqa: BLE001
                    self.log("error", f"🆘 Notzugang: Konto {user} konnte nicht angelegt werden: {e}")
                    return None
            if created and user not in st["made"]:
                st["made"] = list(st["made"]) + [user]
            st["fails"] = []
            self._event(st, "login", user, ip)
            self._put(st)
        self.log("warn", f"🆘 Anmeldung mit dem Notzugang des Portals: {user} ({ip})")
        return user

    # ------------------------------------------------------------ Anzeige und Rückmeldung
    def set_accept(self, on: bool) -> Dict[str, Any]:
        with self.lock:
            st = self.state()
            st["accept"] = bool(on)
            if not on:
                for u in st.get("made") or []:
                    if self.drop_user:
                        try:
                            self.drop_user(u)
                        except Exception:  # noqa: BLE001
                            pass
                st["made"] = []
            self._put(st)
        self.log("info", "🆘 Notzugang vom Portal " + ("angenommen" if on else "abgelehnt (im Adminpanel ausgeschaltet)"))
        return self.status()

    def report(self) -> Optional[Dict[str, Any]]:
        st = self.state()
        if not int(st.get("rev") or 0):
            return None
        return {"v": 1, "rev": int(st["rev"]), "active": bool(st["active"]), "accept": bool(st["accept"]),
                "events": [dict(e) for e in st.get("events") or []][-MAX_EVENTS:]}

    def status(self) -> Dict[str, Any]:
        st = self.state()
        return {"version": VERSION, "rev": int(st["rev"] or 0), "active": bool(st["active"]), "accept": bool(st["accept"]),
                "user": st["user"] if st["active"] else "", "by": st["by"], "set_at": st["set_at"], "received": st["received"],
                "locked_until": st["locked_until"] if time.time() < float(st["locked_until"] or 0) else 0,
                "events": list(reversed(st.get("events") or []))[:10]}


def _cut(v: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:n]
