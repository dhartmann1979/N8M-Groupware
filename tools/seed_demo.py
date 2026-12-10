#!/usr/bin/env python3
"""
Startet N8M-Groupware mit erfundenen Demo-Daten – für Vorführungen und die Screenshots der Doku. Nie auf einer echten
Installation benutzen: die Postfächer liegen nur im Speicher (tests/fakemail.py statt IMAP), nichts wird am System geändert.

    N8M_DATA=/tmp/n8mdemo N8M_PORT=18091 python3 tools/seed_demo.py
    → http://127.0.0.1:18091/n8m   (anna / anna-passwort-1, Superadmin chef / chef-passwort-1)
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("N8M_DEMO", "1")
os.environ.setdefault("N8M_DATA", "/tmp/n8mdemo")
os.environ.setdefault("N8M_MAILAUTH_PORT", "18924")

from n8m import app as A, eas, mailshare            # noqa: E402
from tests import fakemail as fm                     # noqa: E402

DOM = "example.org"
PEOPLE = [("chef", "Dennis Muster", "superadmin"), ("anna", "Anna Berger", "admin"), ("bernd", "Bernd Krüger", "user"),
          ("clara", "Clara Neumann", "user"), ("elke", "Elke Schmidt", "user")]
H = 3600


def seed() -> None:
    A.ctx = A.Ctx()
    c = A.ctx
    c.settings.update({"mail.enabled": True, "mail.domains": f"{DOM}, verein-demo.de", "dashboard.title": "N8M-Groupware",
                       "dashboard.subtitle": "Mail · Kalender · Kontakte", "feed.enabled": True, "feed.key": "d" * 40}, "demo")
    if not c.auth.has_superadmin():
        c.auth.set_superadmin("chef", "chef-passwort-1")
    boss = c.db.q("SELECT * FROM users WHERE username = 'chef'")[0]
    c.db.x("UPDATE users SET display_name = 'Dennis Muster' WHERE id = ?", (boss["id"],))
    for name, disp, role in PEOPLE[1:]:
        if not c.db.q("SELECT 1 FROM users WHERE username = ?", (name,)):
            c.auth.create(dict(boss), name, f"{name}-passwort-1", role if role != "superadmin" else "user", display_name=disp)
    s = c.settings.all()
    try:
        team = mailshare.shared_create(c.db, s, "team", "Team N8schicht", "demo")
        mailshare.shared_create(c.db, s, "info", "Info-Postfach", "demo")
        uid = {r["username"]: r["id"] for r in c.db.q("SELECT id, username FROM users")}
        mailshare.set_grant(c.db, "box", team["ref"], f"u:{uid['anna']}", ["read", "write", "send_as"], "demo")
        mailshare.set_grant(c.db, "box", team["ref"], f"u:{uid['bernd']}", ["read"], "demo")
    except Exception as e:  # noqa: BLE001 – schon angelegt
        print("Freigaben:", e)
    for user, dev, typ, ua, ver in (("anna", "ANNAIPHONE15", "iPhone", "Apple-iPhone15C2/2201.51", "16.1"),
                                    ("bernd", "SEC1A2B3C4D5E6F7", "SAMSUNG", "Android-SAMSUNG-SM-S921B/14", "16.1"),
                                    ("chef", "OUTLOOKC0FFEE42", "WindowsOutlook15", "Outlook/16.0 (Windows 11)", "16.1")):
        eas.touch_device(c.db, user, dev, typ, ua, "198.51.100.%d" % (len(user) * 7), "Sync", ver)
    now = time.time()
    a = f"anna@{DOM}"
    mails = [
        ("Bernd Krüger <bernd@example.org>", "Angebot Antennenmast – bitte bis Freitag", "Hallo Anna,\n\nanbei das Angebot für den neuen Mast. Passt das für euch?\n\nGruß Bernd", 0.4 * H, False, True),
        ("Clara Neumann <clara@example.org>", "Re: Fieldday im Juni", "Hi Anna,\n\nich bringe den Generator und zwei Zelte mit.\n\nClara", 2 * H, False, False),
        ("DARC Ortsverband <ov@verein-demo.de>", "Einladung: Jahreshauptversammlung", "Liebe Mitglieder,\n\nwir laden herzlich ein …", 5 * H, True, False),
        ("Elke Schmidt <elke@example.org>", "Fotos vom Treffen", "Hier sind die Bilder vom Sonntag.", 26 * H, True, False),
        ("Frank Weber <frank@example.net>", "QSL-Karten sind gedruckt", "Die neuen Karten sind da – 500 Stück.", 30 * H, True, False),
        ("Rechnungen <rechnung@shop.example>", "Ihre Rechnung 2026-1187", "Vielen Dank für Ihre Bestellung.", 50 * H, True, False),
        ("Hotspot <hotspot@example.org>", "Wöchentlicher Bericht", "412 Verbindungen, keine Störung.", 70 * H, True, False),
        ("Team N8schicht <team@example.org>", "Dienstplan Dezember", "Der Dienstplan steht im Team-Postfach.", 96 * H, True, True),
    ]
    if not fm.box(a)["INBOX"]:
        for frm, subj, text, ago, seen, flag in mails:
            fm.put(a, "INBOX", fm.mail(frm, a, subj, text, now - ago), seen=seen, flagged=flag)
        for f in ("Projekte", "Projekte.Fieldday", "Projekte.Antenne", "Vereine", "Vereine.DARC", "Archiv"):
            fm.box(a).setdefault(f, {})
        fm.put(a, "Projekte.Fieldday", fm.mail("Clara Neumann <clara@example.org>", a, "Zeltplan", "Plan im Anhang.", now - 200 * H), seen=False)
        fm.put(a, "Sent", fm.mail(f"Anna Berger <{a}>", "bernd@example.org", "Re: Angebot", "Danke, schaue ich mir an.", now - H), seen=True)
        t = f"team@{DOM}"
        fm.put(t, "INBOX", fm.mail("Clara Neumann <clara@example.org>", t, "Schichttausch 12.12.", "Kann jemand tauschen?", now - 3 * H))
        fm.put(t, "INBOX", fm.mail("Elke Schmidt <elke@example.org>", t, "Dienstplan Dezember", "Steht.", now - 30 * H), seen=True)


def main() -> None:
    seed()
    A.fwebmail.Box = fm.FakeBox
    A.main()


if __name__ == "__main__":
    main()
