# Änderungen

Format: neueste Version zuerst. Die Versionsnummer steht in `n8m/__init__.py`.

## 1.0.1 – 2026-12-10

### 📱 ActiveSync: geänderte Einzeltermine einer Serie vom Handy
- Verschiebt oder ändert das Handy **einen einzelnen Termin einer Serie** (andere Zeit, anderer Titel oder Ort, andere Erinnerung),
  wird das jetzt übernommen – bisher kamen nur gelöschte Einzeltermine an. Was das Handy nicht mitschickt, kommt von der Serie;
  Teilnehmer und andere Angaben, die z. B. Thunderbird an dem Termin gesetzt hat, bleiben erhalten.
- Der **Web-Client N8M** zeigt einen geänderten Einzeltermin an seinem neuen Platz statt zusätzlich zum ursprünglichen.
- Andere Handys bekommen die Änderung als Ausnahme der Serie.

### 🐞 Behoben
- Termine, die im Web-Client N8M angelegt wurden, ließen sich am Handy nicht ändern oder löschen (Radicale antwortete
  `409 no-uid-conflict`).

### 📦 Veröffentlichung
- Erste Version auf dem Zweig **`main`** – von dort kommen *Update jetzt*, die Pakete und die N8-Paketquelle.

## 1.0.0 – 2026-12-10

### ✉️ N8M-Groupware – die Groupware der N8schicht als eigenes System

Bis jetzt steckte die Groupware im **N8-Portal** (ADN-FRN-Server bis 2.79). Ab heute gibt es sie **ausgekoppelt zum
Selbst-Installieren**: eigener Installer, eigenes Admin-Center, eigene Benutzer, eigene Pakete. Der Funktionsumfang ist der des
Portals 2.79 – nichts fällt weg.

#### 📬 Was drin ist
- **Mailserver** mit Postfix, Dovecot und Rspamd – eingerichtet aus dem Admin-Center: Mail-Domains, Direktversand oder Smarthost,
  DKIM, DMARC, BIMI, MTA-STS, TLS-RPT, DNS-Vorlagen und **🔎 DNS prüfen**, nur TLS mit Let's Encrypt.
- **Web-Client N8M** im Stil von Outlook im Web (`/n8m`, `/owa`, `/mail`, `/webmail` oder eine eigene Domain): Ordner wie bei
  Exchange, N8 Editor, Signaturen, Regeln, Abwesenheit, Kalender, Kontakte, Hell/Dunkel, Handy-Ansicht.
- **Freigaben**: Postfach- und Kalenderrechte für Benutzer, Gruppen und alle; freigegebene Postfächer (`team@`, `info@`),
  *Senden als* und *Senden im Auftrag von*.
- **Exchange ActiveSync, EWS und Autodiscover** – Handys und Outlook richten das Konto aus Adresse und Passwort selbst ein;
  eigener Exchange-Host möglich.
- **CalDAV/CardDAV** (Radicale) für Thunderbird, iPhone, DAVx⁵.
- **Anmeldung**: 2FA mit Authenticator-App, Passkeys, Wiederherstellungscodes, App-Passwörter, Mail-OAuth (XOAUTH2/OAUTHBEARER),
  Sicherheits-Mails, Geräteliste, Sudo-Modus. **2FA bleibt freiwillig** (Vorgabe *aus*).

#### ⚙️ Admin-Center (neu, `/admin`)
- Eigene Oberfläche mit N8-Kopfzeile: Übersicht, Benutzer, Postfächer, freigegebene Postfächer, ActiveSync-Geräte, Mailserver,
  Mail-Domains, DNS, DMARC/BIMI, Domains & HTTPS, Ports, 2FA & Anmeldung, Einstellungen, Datenbank-Verschlüsselung,
  Notzugang, N8-Portal, Impressum & Datenschutz, Datensicherung, Umzug, Protokoll, System (Update, Dienste, Berechtigungen,
  Keep-Alive, Abstürze).
- Willkommens-Kachel bei der Ersteinrichtung mit dem Befehl für den Superadmin.

#### 📦 Installation und Pakete
- **Pakete** `n8m-groupware` für **DEB, RPM und Arch**, jeweils **amd64 und arm64**, dazu das **TAR.GZ** – auch über die
  signierte **N8-Paketquelle** (`apt`, `dnf`, `pacman`). Paket-Installationen aktualisieren sich mit dem System.
- **`scripts/install.sh`** für Git und TAR.GZ in 7 Schritten (apt, dnf oder pacman): Benutzer `n8m`, venv, systemd-Dienst `n8m`
  (Port 8090), sudo-Regeln, Firewall, Superadmin und Mail-Domain; Variablen `N8M_*` für unbeaufsichtigte Installation,
  `N8M_RESTORE`, `N8M_IMPORT`, `N8M_DB_ENCRYPT`.
- Kommandozeile `n8m`: `set-superadmin`, `reset-password`, `backup`, `restore`, `import-portal`, `db-status`, `db-salt`,
  `db-encrypt`, `db-key-recover`.
- `n8-admin.sh` wie in allen N8-Systemen: Berechtigungen, Keep-Alive (jede Minute Web, SMTP, IMAPS), Abstürze, Update.

#### 🚚 Umzug aus dem N8-Portal
- Admin-Center → **📦 Umzug aus dem Portal** oder `n8m import-portal`: liest das Backup des Portals (`.frnbak`) und übernimmt Benutzer mit
  Passwörtern, Aliase, Signaturen, Freigaben, Gruppen, Rechte, Abwesenheit, Regeln, 2FA, Passkeys, App-Passwörter, OAuth,
  ActiveSync- und EWS-Stand, alle `mail.*`/`auth.*`-Einstellungen, Kalender und Adressbücher. Der vorherige Stand bleibt unter
  `before-import-<zeit>/` erhalten; Notzugang-Konten des Portals bleiben zurück.
- Anleitung für Maildirs und DKIM-Schlüssel per `rsync` (`/var/mail/n8mail`, `/var/lib/rspamd/dkim`).

#### 📰 Zusammenarbeit mit dem N8-Portal
- **Live-Box** auf der Portal-Seite (Widget-Art *✉️ N8M-Groupware* ab Portal 2.80), verschlüsselt und signiert mit dem Sync-Schlüssel,
  mit Push bei Änderungen.
- **🆘 Notzugang** vom Portal (abschaltbar), **News-Ticker**, **Impressum & Datenschutz** standardmäßig vom Portal.
- App-Menü von N8M mit Eintrag **📰 N8-Portal**, sobald dessen Adresse bekannt ist.

#### 🛡️ Sicherheit und Daten
- Strenge Content-Security-Policy ohne Inline-Skripte, Header `X-N8` für schreibende Anfragen, Anmeldesperren, Audit-Protokoll.
- **N8 DB-Crypt** (SQLCipher mit Salz-Assistent) und **wöchentliche Datenbank-Wartung** (Integritätsprüfung, incremental VACUUM,
  ANALYZE/optimize, WAL-Checkpoint) – auch verschlüsselt. Protokolle älter als 365 Tage werden entfernt.
- Verschlüsselte Backups `*.n8mbak` (die letzten 5 bleiben).

#### 🎨 Logo und Doku
- Eigenes **Logo-Set** im N8-Stil: Logo, Banner, Mini-Logo, Symbol, **Favicon** und **Icon-Set** (16–512 px, Apple Touch, Web-App-Manifest).
- Deutsche Doku mit Screenshots (erfundene Demo-Daten): [Installation](docs/de/installation.md), [Admin-Center](docs/de/admin-center.md),
  [Handbuch](docs/de/handbuch.md), [Umzug](docs/de/umzug.md), [N8-Portal](docs/de/n8-portal.md), [Sicherheit](docs/de/sicherheit.md),
  [Betrieb](docs/de/betrieb.md).
