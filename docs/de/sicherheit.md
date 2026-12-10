<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 🔐 Sicherheit

[← Übersicht](../../README.md) · [Installation](installation.md) · [Admin-Center](admin-center.md) · [Handbuch](handbuch.md) · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

Diese Seite beschreibt, wie N8M-Groupware sich schützt, was du als Betreiber noch tun kannst (Reverse-Proxy), und das **N8 Kit** – die gemeinsamen Bausteine, die adn-frn-server, HBlink4-FreeRadioID, N8-HotSpot und N8 Crosslink gleich aussehen und sich gleich verhalten lassen.

## Was N8M-Groupware selbst tut

### Keine offene API-Beschreibung

FastAPI legt normalerweise unter `/docs`, `/redoc` und `/openapi.json` eine vollständige Beschreibung aller Routen an – mit allen Admin-Endpunkten und ihren Datenformaten. Das ist **abgeschaltet**; die drei Adressen antworten mit 404.

Zum Entwickeln lässt sie sich einschalten, nur mit einer Umgebungsvariablen beim Start:

```bash
N8_API_DOCS=1 ./venv/bin/python -m n8m
```

### Sicherheits-Header bei jeder Antwort

| Header | Wert | Wofür |
|---|---|---|
| `Content-Security-Policy` | `default-src 'self'`; Skripte, Styles, Schriften nur vom eigenen Server; Bilder auch `https:` (Kartenkacheln, Avatare); Verbindungen nur zum eigenen Server (`ws:`/`wss:` für Live-Daten); `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'self'` | fremde Skripte, Plugins, `<base>`-Tricks, fremde Formularziele und Einbetten in fremde Seiten werden vom Browser blockiert |
| `Strict-Transport-Security` | `max-age=31536000` | nur wenn die Seite über **HTTPS** kommt (direkt oder über einen Proxy mit `X-Forwarded-Proto: https`); verhindert SSL-Stripping |
| `Permissions-Policy` | Kamera, Mikrofon, Zahlung, USB, Seriell, Sensoren aus; Standort nur für die eigene Seite | Seiten können diese Geräte nicht ansprechen |
| `X-Content-Type-Options` | `nosniff` | Dateien werden nur als das ausgeführt, was sie sind |
| `X-Frame-Options` | `SAMEORIGIN` | kein Einbetten in fremde Seiten (Clickjacking) |
| `Referrer-Policy` | `same-origin` | Adressen von N8M-Groupware gehen nicht an fremde Seiten |
| `Cross-Origin-Opener-Policy` / `-Resource-Policy` | `same-origin` / `same-site` | Fenster und Dateien sind von fremden Seiten getrennt |

Der Header `server: uvicorn` wird **nicht** mehr gesendet.

**Für Skripte gilt `script-src 'self'` – ohne `'unsafe-inline'`.** Der Browser führt nur noch Skripte aus, die als
Datei vom eigenen Server kommen. Ein eingeschleuster `<script>`-Block oder ein `onclick="…"` in einem Text (Rufzeichen, Chat,
Mail, News) läuft nicht, selbst wenn das Escapen irgendwo eine Lücke hätte.

So funktioniert es ohne Inline-Code:

- Die Seiten (`admin.html`, `n8m.html`) haben keine `<script>`-Blöcke; der Start steht in `admin-boot.js`
  und `n8m-boot.js`.
- Statt `onclick="fn(1,'x')"` steht im Markup `data-click="fn"` und die Argumente als JSON in `data-args` (geschrieben mit
  `ACT(…)`, das alle Sonderzeichen maskiert). Ebenso `data-change`, `data-input`, `data-submit`, `data-enter`, `data-toggle`.
  `static/act.js` verteilt die Ereignisse an die globalen Funktionen. Platzhalter: `"@this"` (das Element), `"@event"`,
  `"@value"`, `"@checked"`, `"@form"` (sein Formular).
- `data-stop` ersetzt `event.stopPropagation()`; `data-err="remove"` / `data-err="src"` (+ `data-src`) ersetzen `onerror=` an Bildern.
- `n8_security.py` bleibt in allen N8-Systemen gleich; die strengere Regel gibt `app.py` mit `csp=` weiter.
- Styles dürfen weiter inline sein (`style-src 'unsafe-inline'`) – darüber lässt sich kein Code ausführen.

Der Test `tests/test_hardening_279.py` prüft, dass keine Seite und kein Skript wieder Inline-Handler bekommt und dass jeder Name in
`data-click` & Co. eine globale Funktion ist.

### 📦 Größe von Anfragen

- N8 Guard lässt im Normalfall nur noch **8 MB** je Anfrage durch (bisher 64 MB). Größer dürfen nur: Mail (`/api/mail/…`, `/dav`,
  ActiveSync, EWS) 64 MB und das Hochladen einer Sicherung (bis 4 GB, wird direkt
  auf die Platte geschrieben). Die Pfade gelten ohne Rücksicht auf Groß-/Kleinschreibung (N8 Guard 1.2.1).
- JSON wird beim Lesen gezählt und bei **4 MB** abgeschnitten (`413`), für Mail bei 64 MB – ein riesiger Text liegt nie ganz im Speicher.
- Die Anfrage des N8-Portals (`POST /api/n8/feed`) nimmt höchstens **64 KB** an und entschlüsselt (scrypt, 64 MB Speicher) immer nur
  **eine** Meldung gleichzeitig – viele gefälschte Meldungen können den Server nicht mehr auslasten.

### Anmeldung

Sitzungs-Cookie `HttpOnly`, `SameSite`, über HTTPS `Secure`; jede schreibende Anfrage braucht den Header `X-N8` (CSRF-Schutz); Fehlversuche werden gebremst. IP-Adressen sehen nur Admins.

<p align="center"><img src="../images/anmeldung.png" alt="Anmeldefenster" width="45%"> <img src="../images/benutzermenue.png" alt="Benutzermenü" width="45%"></p>

Das **Anmeldefenster** ist in allen N8-Systemen gleich: Logo und Titel des Systems, Benutzername und Passwort mit 👁 zum Anzeigen, Hinweis bei
eingeschalteter Feststelltaste, Schalter „Angemeldet bleiben“, Sprachmenü und ein Hinweis, ob die Verbindung verschlüsselt ist. Ein falsches
Passwort oder eine Sperre wird direkt im Fenster gemeldet. Angemeldet zeigt die Kopfleiste **Avatar + Name ▾** – das Menü darunter enthält
Rolle, Konto bzw. Passwort, den Admin-Center und **Abmelden**.


### 🛡️ Zwei-Faktor-Anmeldung und Passkeys

Jeder Benutzer schaltet im Benutzermenü unter **🛡️ Sicherheit & Anmeldung** selbst einen zweiten Faktor ein. Das gilt für das
Admin-Center, N8M und die OAuth-Anmeldeseite für Mailprogramme.

<img src="../images/sicherheit-an.png" alt="Sicherheit & Anmeldung mit aktiver 2FA" width="48%" align="right">

- **📱 Authenticator-App** (TOTP nach RFC 6238: 6 Ziffern, 30 s, SHA-1 – Google/Microsoft Authenticator, Aegis, 2FAS, Bitwarden …).
  Einrichten mit **QR-Code** (wird auf dem Server als SVG erzeugt, kein fremder Dienst) oder geheimem Schlüssel zum Abtippen,
  danach einmal einen Code eingeben. Ein Code gilt nur **einmal** (Schutz vor Wiederholung), ±30 s Uhrabweichung sind erlaubt.
- **🔑 Passkeys & Sicherheitsschlüssel** (FIDO2/WebAuthn): YubiKey, Nitrokey, Windows Hello, Touch ID/Face ID, Android, Passwort-Manager.
  Ein Passkey mit PIN/Fingerabdruck (*User Verification*) reicht **allein** zur Anmeldung – ohne Name und Passwort. Ein Schlüssel ohne PIN
  zählt nur als **zweiter Faktor**. Geprüft werden Domain (Relying Party = Basis-Domain, also `example.org` gilt auch für `www.` und `mail.`),
  Herkunft, Signatur (ES256, EdDSA, RS256) und der Signaturzähler (geklonte Schlüssel fallen auf). Gespeichert wird nur der öffentliche Schlüssel.
- **🧾 Wiederherstellungscodes:** 10 Codes `xxxxx-xxxxx`, jeder einmal gültig, gespeichert nur als SHA-256. Sie erscheinen beim Einschalten
  des ersten Faktors; neue Codes machen die alten ungültig.
- Ändern oder Ausschalten verlangt das **Passwort**. Wird der letzte Faktor entfernt, ist 2FA aus.

<br clear="right">

<p align="center"><img src="../images/sicherheit-aus.png" alt="Sicherheit vor dem Einschalten" width="31%"> <img src="../images/sicherheit-totp-qr.png" alt="Authenticator-App mit QR-Code einrichten" width="31%"> <img src="../images/sicherheit-wiederherstellung.png" alt="Wiederherstellungscodes" width="31%"></p>

**Anmelden mit 2FA:** Nach dem richtigen Passwort erscheint im selben Fenster der zweite Schritt – Code der App, Wiederherstellungscode
oder **🔑 Mit Sicherheitsschlüssel / Passkey**. Der zweite Schritt gilt 5 Minuten und erlaubt 5 Versuche; danach muss das Passwort
erneut eingegeben werden. Das Anmeldefenster hat zusätzlich **🔑 Mit Passkey anmelden** (nur über HTTPS, WebAuthn braucht einen sicheren Kontext).

<p align="center"><img src="../images/login-passkey-knopf.png" alt="Anmeldefenster mit Passkey-Knopf" width="45%"> <img src="../images/login-zweiter-schritt.png" alt="Zweiter Schritt der Anmeldung" width="45%"></p>

**Handy verloren, kein Code mehr?** Ein Admin setzt unter *Admin-Center → 👥 Benutzer* oder *🛡️ 2FA & Anmeldung* mit **2FA zurücksetzen** alle Faktoren, Passkeys,
App-Passwörter und OAuth-Verbindungen des Benutzers zurück (Admins nur durch den Superadmin; steht im Protokoll). Die Spalte
**2FA** zeigt je Benutzer 🛡️ (aktiv), 📱 (App), 🔑 (Passkeys).

<p align="center"><img src="../images/admin-benutzer-2fa.png" alt="Benutzerliste mit 2FA-Spalte" width="85%"></p>

### 🔒 Härtung der Anmeldung

<img src="../images/sicherheit-bestaetigen.png" alt="Mit Passwort bestätigen" width="42%" align="right">

- **Mit Passwort bestätigen:** Was einen neuen Weg ins Konto öffnet – Authenticator-App einrichten, Passkey hinzufügen, App-Passwort
  erzeugen – verlangt das Passwort noch einmal, wenn die Anmeldung älter als 10 Minuten ist („Sudo-Modus“). Ein gestohlenes
  Sitzungs-Cookie reicht damit nicht, um sich dauerhaft einzunisten. Ausschalten und Löschen verlangten das Passwort schon vorher.
- **Falsche Codes pro Konto:** Neben der Sperre je IP-Adresse zählt jetzt jedes Konto. 10 falsche Codes in 15 Minuten – egal von
  welchen Adressen – sperren die **Codes** für 15 Minuten; ein **Passkey geht weiter**. Wer so viele Codes probiert, kennt das Passwort:
  der Benutzer bekommt sofort eine Sicherheits-Mail.
- **Erster Faktor beendet andere Anmeldungen:** Sobald die erste Authenticator-App oder der erste Passkey aktiv ist, werden alle
  anderen Browser-Anmeldungen des Kontos beendet.
- **💻 Angemeldete Geräte:** Im Fenster *Sicherheit & Anmeldung* stehen alle Browser-Anmeldungen (Browser, System, Adresse, seit
  wann) – einzeln oder *Alle anderen abmelden*.
- **🔑 Passkey-Vorschläge im Namensfeld:** Browser mit „Conditional UI“ (Chrome, Edge, Safari, Firefox ab 119) schlagen die
  gespeicherten Passkeys direkt im Feld *Benutzername* vor – antippen, Fingerabdruck, fertig.
- **Admin-Center → 2FA zurücksetzen** entfernt jetzt wirklich alles, was das verlorene Handy hatte: Faktoren, Passkeys, App-Passwörter und
  alle OAuth-Verbindungen.

<br clear="right">

<p align="center"><img src="../images/sicherheit-geraete.png" alt="Angemeldete Geräte" width="60%"></p>

#### 🛡️ Zwei-Faktor-Anmeldung als Pflicht

Unter *Admin-Center → ⚙️ Einstellungen → ✉️ Groupware* (auch unter *🛡️ 2FA & Anmeldung*) legt **Zwei-Faktor-Anmeldung Pflicht** fest, wer einen zweiten Faktor braucht:

| Wert | Wirkung |
|---|---|
| Niemand (Standard) | alle dürfen, niemand muss |
| Admins | der Admin-Center bleibt für Admins ohne 2FA zu, bis sie eine App oder einen Passkey eingerichtet haben |
| Alle | zusätzlich bleibt der Webmailer zu; nach der Anmeldung öffnet sich zuerst *Sicherheit & Anmeldung* |

Das Einrichtungsfenster selbst bleibt immer erreichbar – niemand sperrt sich aus. Mailprogramme sind nicht betroffen.

<p align="center"><img src="../images/admin-2fa-pflicht.png" alt="Einstellung Zwei-Faktor-Anmeldung Pflicht" width="48%"> <img src="../images/sicherheit-pflicht.png" alt="Hinweis Pflicht beim Anmelden" width="48%"></p>

#### 🔔 Sicherheits-Mails

Ist N8M eingerichtet, bekommt jeder Benutzer eine Mail ins **eigene Postfach** (Absender `no-reply@<domain>`, Kennzeichen
`Auto-Submitted`), wenn

- die Authenticator-App ein- oder ausgeschaltet wird, ein Passkey dazukommt oder entfernt wird, neue Wiederherstellungscodes entstehen,
- ein App-Passwort erzeugt wird oder ein Mailprogramm per OAuth Zugriff bekommt,
- das Passwort für Mailprogramme gesperrt oder wieder erlaubt wird,
- ein Admin die 2FA zurücksetzt,
- jemand 10-mal einen falschen Code eingibt (das Passwort war dann richtig – sofort ändern!).

Abschaltbar mit *Sicherheits-Mails* in derselben Einstellungsgruppe.

#### 🛡️ 2FA-Verwaltung im Admin-Center

*Admin-Center → 👥 Benutzer & Zugang → 🛡️ 2FA & Anmeldung* zeigt auf einer Seite, wie die Konten geschützt sind – **2FA bleibt dabei
freiwillig**, die Pflicht ist ab Werk aus (*Niemand*).

<img src="../images/admin-2fa-uebersicht.png" alt="Admin: 2FA & Anmeldung" width="55%" align="right">

- **Zahlen:** Benutzer mit 2FA (Anteil), Admins mit 2FA, Authenticator-Apps und Passkeys, App-Passwörter und OAuth-Verbindungen.
  Hinweise bei gesperrten Codes und wenn jemand weniger als 3 Wiederherstellungscodes übrig hat.
- **⚙️ Regeln:** *Zwei-Faktor-Anmeldung Pflicht* (Niemand / Admins / Alle) und *Sicherheits-Mails* direkt hier. Vor dem Einschalten einer
  Pflicht sagt die Seite, wie viele Benutzer noch keinen zweiten Faktor haben.
- **👥 Benutzer:** Tabelle mit zweitem Faktor (📱 App, 🔑 Passkeys), übrigen Codes, Mailprogrammen (🔐 App-Passwörter, 🔗 OAuth,
  ✉️🔒 Passwort gesperrt), aktiven Anmeldungen und letzter Anmeldung. Filter *Mit 2FA*, *Ohne 2FA*, *Admins ohne 2FA*, *Code-Sperre*,
  *Mailprogramme* und Suche.
- **Details** je Benutzer – die Helpdesk-Knöpfe:
  - einzelnen **Passkey entfernen**, **App-Passwort löschen**, **OAuth-Verbindung beenden** (statt gleich alles zurückzusetzen),
  - **Code-Sperre aufheben** (10 falsche Codes – wenn es der Benutzer selbst war),
  - **Passwort für Mailprogramme wieder erlauben**,
  - **Überall abmelden**,
  - **2FA zurücksetzen** (Handy und Schlüssel verloren).
- **📜 Letzte Ereignisse:** falsche Codes, Sperren, Faktoren an/aus, Passkeys, Admin-Eingriffe – mit Zeit, Wer und Adresse.

<br clear="right">

Rechte wie bei *Benutzer*: Admins ändern normale Benutzer und sich selbst, nur der Superadmin auch andere Admins (andere Admins
sehen sie, aber ohne Knöpfe). Jeder Eingriff steht im Protokoll und löst – wenn eingeschaltet – eine Sicherheits-Mail an den Benutzer aus.
Geheimnisse (Code-Schlüssel, Passwort-Hashes) zeigt die Seite nie.

<p align="center"><img src="../images/admin-2fa-details.png" alt="Details eines Benutzers" width="58%"> <img src="../images/admin-2fa-reset.png" alt="2FA zurücksetzen" width="38%"></p>

#### Was es bewusst nicht gibt

- **SMS-Codes** – gelten als unsicher (SIM-Tausch) und brauchen einen fremden Dienst.
- **„Diesem Gerät vertrauen“** – wer angemeldet bleiben will, nutzt *Angemeldet bleiben* oder einen Passkey.
- **SCRAM-SHA-256 für IMAP** – bräuchte ein klartextgleiches Passwort auf dem Server; App-Passwörter und OAuth sind die bessere Wahl.
- **Prüfung gegen Passwort-Leaks im Internet** – würde Teile des Passwort-Hashes an einen fremden Dienst schicken.

Mailprogramme und Handys können keinen zweiten Faktor abfragen – dafür gibt es **App-Passwörter** und **OAuth**, siehe
[E-Mail → 🔐 OAuth, App-Passwörter und 2FA](email.md#-oauth-app-passwörter-und-2fa-für-mailprogramme-seit-257).

### 🆘 Notzugang für alle N8-Systeme

Ein Admin-Zugang für den Notfall, im N8-Portal festgelegt und verschlüsselt an alle N8-Systeme verteilt (nur der Hash) –
N8M-Groupware nimmt ihn an, wenn sie mit dem Portal verbunden ist: siehe [N8-Portal](n8-portal.md#-notzugang).

### 🔐 Verschlüsselte Datenbank (N8 DB-Crypt)

Die SQLite-Datenbank `n8m.db` enthält alles – Einstellungen, Benutzer mit Passwort-Hashes, Freigaben, Regeln,
2FA, Geräte. Sie wird mit **SQLCipher** verschlüsselt (AES-256 je Seite, HMAC-SHA512, Python-Paket `sqlcipher3`).

- **Neue Installationen**: verschlüsselt ist die **Vorgabe** – `install.sh` führt in **Schritt 4** durch (Salz erzeugen oder eigene
  Phrase, aufschreiben, zur Kontrolle abtippen), bevor die Datenbank angelegt wird. `N8M_DB_ENCRYPT=0` schaltet es ab.
- **Bestehende Installationen**: nach dem Update erscheint für Admins ein **Hinweisbalken** „🔐 Die Datenbank ist noch nicht
  verschlüsselt“ mit **🧭 Assistent starten** (nur Superadmin) und **Später (7 Tage)**. Der Assistent steht unter
  *Admin-Center → System → 🔐 Datenbank-Verschlüsselung*.

<p align="center"><img src="../images/admin-dbcrypt-hinweis.png" alt="Hinweisbalken nach dem Update" width="95%"></p>

**Der Assistent – Schritt für Schritt**

| Schritt | |
|---|---|
| **1 Was passiert** | Erklärung; Empfehlung, vorher ein 💾 Backup anzulegen |
| **2 Salz** | **🎲 Salz erzeugen** (empfohlen: 40 Zeichen in 8 Gruppen, ~200 Bit, ohne 0/O und 1/I) mit 📋 Kopieren und ⬇️ Als Textdatei speichern – oder **✍️ eigene Phrase** (mind. 20 Zeichen, zählt genau wie getippt) |
| **3 Aufschreiben** | Salz und **Fingerabdruck** des Schlüssels; Bestätigung „Ich habe das Salz aufgeschrieben“ |
| **4 Erneut eingeben** | Salz von der Notiz abtippen (beim erzeugten Salz sind Groß/klein, Leerzeichen und Striche egal; Einfügen ist gesperrt) |
| **5 Verschlüsseln** | Zusammenfassung → **🔐 Jetzt verschlüsseln**: N8M-Groupware startet neu, verschlüsselt die Datenbank **bevor es sie öffnet**, prüft Integrität und Zeilenzahl jeder Tabelle, tauscht die Datei und überschreibt die unverschlüsselte. Der Java-FRN-Server läuft weiter – Stationen bleiben verbunden |

<p align="center"><img src="../images/admin-dbcrypt-2.png" alt="Schritt 2: Salz" width="48%"> <img src="../images/admin-dbcrypt-3.png" alt="Schritt 3: Aufschreiben" width="48%"></p>
<p align="center"><img src="../images/admin-dbcrypt-4.png" alt="Schritt 4: erneut eingeben" width="48%"> <img src="../images/admin-dbcrypt-fertig.png" alt="Verschlüsselt" width="48%"></p>

**Salz und Schlüssel**
- Aus dem Salz wird der 256-Bit-Schlüssel abgeleitet: `scrypt(Salz, "N8schicht/SQLCipher/v1/adn-frn-server", N=2¹⁵, r=8, p=1)`.
  Jedes N8-System hat ein eigenes Etikett – **dasselbe Salz ergibt in jedem System einen anderen Schlüssel**.
- Gespeichert wird **nur der Schlüssel**, in `/var/lib/n8m/.dbkey` (JSON, 600, Dienstbenutzer), damit der Dienst unbeaufsichtigt startet.
  **Das Salz steht nirgends** – es ist dein Wiederherstellungsschlüssel.
- **Schlüsseldatei verloren** (z. B. nur die Datenbank auf eine neue Maschine kopiert): `sudo n8m db-key-recover` fragt das Salz und
  legt `.dbkey` neu an (ein falsches Salz passt nicht zur Datenbank). Ohne Salz und ohne `.dbkey` ist die Datenbank **nicht mehr lesbar**
  – dann hilft nur ein 💾 Backup.
- **🔁 Salz wechseln (neuer Schlüssel)**: derselbe Assistent, danach `PRAGMA rekey`.
- Der **Fingerabdruck** (`XXXX-XXXX`) steht unter *🔐 Datenbank-Verschlüsselung* und *🖥️ Server & Daten* – damit lässt sich ein Salz prüfen.

**Was es schützt – und was nicht**
- Die Datei für sich – Kopien, Snapshots, eine ausgebaute Platte, eine versehentlich weitergegebene `n8m.db` – ist ohne Schlüssel
  nicht lesbar (`file is not a database`).
- **Nicht** gegen root auf der laufenden Maschine (der Schlüssel liegt dort, der Dienst braucht ihn).
- **Backups** (`.n8mbak`) enthalten die Datenbank weiter **unverschlüsselt im Inneren** – das ganze Backup ist mit seinem eigenen Passwort
  verschlüsselt – und lassen sich so auf **jeder** Maschine einspielen; beim Einspielen wird die Datenbank sofort mit dem Schlüssel dieser
  Maschine verschlüsselt. `.dbkey` ist nie im Backup.

**Konsole**: `sudo n8m db-status` (JSON) · `sudo n8m db-salt` (neues Salz) · `sudo n8m db-encrypt` (Dienst gestoppt; Salz aus
`N8M_DBSALT` oder Abfrage) · `sudo n8m db-key-recover`.

**SQLCipher fehlt?** Dann zeigt der Assistent **🔧 SQLCipher jetzt installieren** – das führt *Korrigieren* (Berechtigungen & sudo) aus und
installiert SQLCipher; ein Neustart ist nicht nötig, danach geht es direkt mit dem Assistenten weiter.

<p align="center"><img src="../images/admin-dbcrypt-installieren.png" alt="SQLCipher aus dem Assistenten installieren" width="90%"></p>

**SQLCipher** installieren Installer, `update.sh`, „Update jetzt“ und *🔐 Berechtigungen & sudo → Korrigieren*: zuerst das fertige Paket
`sqlcipher3-binary` (x86_64), sonst wird `sqlcipher3` gegen `libsqlcipher-dev` aus apt gebaut (Raspberry Pi, ARM). Die
Berechtigungsprüfung meldet: SQLCipher fehlt · Datenbank unverschlüsselt · verschlüsselt, aber `.dbkey` fehlt; `.dbkey` muss 600 sein.

> Derselbe Assistent kommt in alle N8schicht-Systeme (HBlink4-FreeRadioID, N8 Crosslink, N8 Hotspot) – Modul `n8_dbcrypt.py`.

### Backups

Backups (*Admin-Center → System → 💾 Backup*, `n8m backup`) enthalten alle Zugangsdaten und sind deshalb **nur für den Superadmin** – kein
Admin kommt nicht an Anlegen, Herunterladen, Löschen oder Wiederherstellen. Die Datei ist mit einem eigenen Passwort
verschlüsselt (scrypt n=2¹⁴, SHAKE-256-Schlüsselstrom, HMAC-SHA256 über alles – encrypt-then-MAC); eine veränderte oder falsch entschlüsselte
Datei wird abgewiesen, bevor etwas entpackt wird. Beim Einspielen werden nur Einträge unter `data/` und `frn/` angenommen – keine absoluten
Pfade, kein `..`, keine Links –, höchstens 20 000 Dateien und 4 GiB. Auf dem Server liegen Backups mit Rechten 600 in einem 700-Ordner.
Downloads kommen mit `Cache-Control: no-store`.



### Schutz vor Flooding und Brute-Force (N8 Guard)

Seit dem Sicherheits-Update im November 2026 läuft in allen N8-Systemen derselbe Wächter **N8 Guard** vor N8M-Groupware:

| Was | Grenze je IP-Adresse | Antwort bei Überschreitung |
|---|---|---|
| API-Aufrufe (`/api/…`) | 1200 pro Minute (kurze Spitzen erlaubt) | `429 Too Many Requests` mit `Retry-After` |
| Seitenaufrufe | 600 pro Minute | `429` |
| Anmelde-Versuche (POST an Login/Setup) | 30 pro Minute | `429` |
| WebSocket-Verbindungen | 60 neue pro Minute, höchstens 24 gleichzeitig | Verbindung wird abgelehnt |
| Größe einer Anfrage | 8 MB, größer nur für die oben genannten Pfade – auch ohne `Content-Length` (`Transfer-Encoding: chunked`): die Daten werden beim Empfang gezählt und an der Grenze abgeschnitten (seit 2.44, N8 Guard 1.1) | `413 Payload Too Large` |

Dazu kommt die **Login-Sperre**: 5 Fehlversuche für denselben Benutzernamen oder 10 Fehlversuche von derselben IP innerhalb von
15 Minuten sperren für 15 Minuten (`429`, mit Hinweis in der Anmeldemaske). Eine erfolgreiche Anmeldung setzt den Zähler zurück.
Die Sperre gilt auch für Anmeldungen, deren Benutzername gar nicht existiert – von außen ist nicht zu erkennen, ob es ihn gibt.

Die IP-Adresse kommt immer aus der Verbindung selbst. Den Header `X-Forwarded-For` nimmt N8M-Groupware **nur vom eigenen Rechner**
(`127.0.0.1`, also vom Reverse-Proxy) an – ein Angreifer kann sich damit keine neue Adresse ausdenken, um die Sperren zu umgehen.
Statische Dateien (`/static/…`) und die Let's-Encrypt-Prüfung zählen nicht mit.

## Reverse-Proxy davor (empfohlen)

N8M-Groupware kann HTTPS mit Let's Encrypt selbst. Läuft auf dem Server ohnehin ein Webserver, ist ein **Reverse-Proxy** davor die sauberste Lösung: Zertifikate, Header und Protokolle an einer Stelle. N8M-Groupware lauscht dann nur lokal (Admin-Center → 🌐 Netz, Ports & Domains → 🔒 Domains & HTTPS: HTTPS **aus**; in `n8m.service` z. B. `Environment=N8M_PORT=8090`). Die Weiterleitungs-Header nimmt frn_adn von `127.0.0.1` an (`proxy_headers`).

**Caddy** (holt das Zertifikat selbst):

```caddy
frn.example.org {
    encode zstd gzip
    header {
        Strict-Transport-Security "max-age=31536000"
        -Server
    }
    reverse_proxy 127.0.0.1:8090
}
```

**nginx**:

```nginx
server {
    listen 443 ssl http2;
    server_name frn.example.org;
    ssl_certificate     /etc/letsencrypt/live/frn.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/frn.example.org/privkey.pem;
    server_tokens off;
    add_header Strict-Transport-Security "max-age=31536000" always;

    location / {
        proxy_pass http://127.0.0.1:8090;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;          # Live-Daten (WebSocket)
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;      # damit N8M-Groupware HSTS setzt
        proxy_read_timeout 1h;
    }
}
server { listen 80; server_name frn.example.org; return 301 https://$host$request_uri; }
```

Die übrigen Sicherheits-Header setzt N8M-Groupware selbst; der Proxy muss sie nur durchreichen (beide Beispiele tun das).

## N8 Kit

Gemeinsame Bausteine aller N8schicht-Systeme (N8-Portal, N8M-Groupware, HBlink4-FreeRadioID, N8-HotSpot, N8 Crosslink, N8-Gateway). Die Dateien sind in allen Repositories **identisch**; wer eine ändert, kopiert sie in die anderen.

| Datei | Inhalt |
|---|---|
| `static/n8-kit.js` | Sprache DE/EN, Übersetzung, Sprachumschalter, Update-Hinweis, Updates-Kachel, Update-Fortschritt |
| `static/n8-kit.css` | Aussehen dieser Bausteine, auf Basis der N8-Theme-2-Farben |
| `n8m/n8_security.py` | Sicherheits-Header, API-Doku aus, kein `server`-Header |
| `scripts/n8-admin.sh` + `n8m/n8_admin.py` | Update mit Prüfung und Zurücksetzen, Berechtigungsprüfer mit Korrektur, sudo-Freigaben, Dienste |
| `static/i18n-app.js` | die Texte dieser Oberfläche (eigene Datei je Projekt) |

### Sprache – neun Sprachen

<p align="center"><img src="../images/sprachmenue.png" alt="Sprachmenü in der Kopfleiste" width="55%"></p>
<p align="center"><img src="../images/kopfleiste-franzoesisch.png" alt="Kopfleiste auf Französisch" width="95%"></p>

- Das Sprachmenü **🌐 DE ▾** steht in der Kopfleiste neben der Anmeldung, auch ohne Anmeldung – und unten im Anmeldefenster.
- **Neun Sprachen:** Deutsch, English, Français, Français (Belgique), Magyar, Svenska, Nederlands, Italiano, Español. Übersetzt mit den
  Fachbegriffen des Funkbetriebs (Rufzeichen → *indicatif / hívójel / anropssignal / roepnaam / nominativo / indicativo*, Talkgroup, Time Slot,
  Color Code bleiben wie im DMR-Alltag).
- **Beim ersten Besuch gilt die Sprache des Browsers**, wenn es eine der neun ist, sonst Deutsch. Die Wahl gilt **sofort**, ohne Neuladen, und
  wird im Cookie `n8_lang` gespeichert. Cookies gelten für alle Ports eines Servers – wer auf mail.example.org Französisch wählt, sieht auch die anderen
  N8schicht-Oberflächen auf diesem Server auf Französisch.
- Datum, Uhrzeit und Zahlen folgen der Sprache (z. B. `26/11/2026` auf Französisch, `2026. 11. 26.` auf Ungarisch).
- Für einen Link in einer bestimmten Sprache: `?lang=fr` (bzw. `de`, `en`, `fr-BE`, `hu`, `sv`, `nl`, `it`, `es`) an die Adresse hängen.
- Übersetzt wird die fertige Seite: Texte und die Attribute `title`, `placeholder`, `aria-label`, `alt`. Neue Inhalte (Live-Daten, Fenster)
  werden übersetzt, sobald sie erscheinen; auch Rückfragen (`confirm`) folgen der Sprache. Rufzeichen, Raumnamen, Chat-Texte und Code bleiben, wie sie sind.
- **Technik:** Deutsch und Englisch sind immer geladen. Jede weitere Sprache liegt in einer eigenen Datei `n8-i18n-<sprache>.js` (rund 80 KB)
  und wird nur geladen, wenn sie gewählt ist – beim ersten Aufruf noch vor dem Anzeigen der Seite, damit nichts auf Deutsch aufblitzt.
  Die weiteren Sprachen sind nach dem englischen Text geordnet; ein deutscher Text wird erst ins Englische und dann in die Zielsprache übersetzt.
  Fehlt eine Übersetzung, erscheint der englische Text (Français (Belgique) nutzt zuerst die belgischen Abweichungen, dann Französisch).
- Fehlt ein deutsches oder englisches Wort: in `static/i18n-app.js` eine Zeile 'English text': 'Deutscher Text', – ohne führende Emojis und ohne Satzzeichen am Ende,
  Zahlen über die `rules` am Ende der Datei.

### Updates – überall gleich

| | |
|---|---|
| Prüfen | jede volle Stunde, auch ohne Anmeldung; installiert wird nur auf Knopfdruck |
| Hinweis | unter der Statusleiste, nur für Admins: *Update verfügbar: alt → neu* · Was ist neu? · Jetzt aktualisieren · Details · Später (ein Tag) |
| Installieren | Fenster mit Neuerungen, dann drei Schritte mit Fortschritt; die Seite lädt danach neu |
| Prüfung danach | die neue Version ruft ihre eigene Weboberfläche auf |
| Rollback | antwortet die Weboberfläche 90 s nach dem Update nicht, setzt `n8-admin.sh` auf den alten Stand zurück und startet erneut |
| Ergebnis | *Letztes Update* in Admin-Center → System: erfolgreich oder zurückgenommen, mit Zeit |

---

Weiter: [🩺 Betrieb](betrieb.md) · [📦 Umzug aus dem Portal](umzug.md)

<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
