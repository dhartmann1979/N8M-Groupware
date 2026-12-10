<p align="center">
  <img src="docs/images/n8logos/groupware-logo.png" alt="N8M-Groupware – Mail, Kalender und Kontakte der N8schicht" width="520">
</p>

<p align="center">
  <b>Mail · Kalender · Kontakte · Exchange – auf dem eigenen Server</b><br>
  <sub>Postfix · Dovecot · Rspamd · Radicale · ActiveSync · EWS · Autodiscover · für amd64 und arm64</sub>
</p>

**N8M-Groupware** ist die Groupware der N8schicht zum Selbst-Installieren: ein eigener Mailserver mit dem Web-Client **N8M** im
Stil von Outlook im Web, Kalender und Kontakten, Exchange ActiveSync und EWS für Handys und Outlook – eingerichtet und verwaltet
komplett im Browser. Bis zum N8-Portal 2.79 steckte sie im [ADN-FRN-Server](https://github.com/dhartmann1979/adn-frn-server);
von dort zieht sie mit einem Klick um.

<p align="center"><img src="docs/images/n8m.png" alt="Web-Client N8M" width="95%"></p>

## Was sie kann

- **📬 Eigener Mailserver** – beliebig viele Mail-Domains, Direktversand oder Smarthost, DKIM, DMARC, BIMI, MTA-STS, DNS-Vorlagen
  mit Prüfung, nur TLS mit Let's Encrypt.
- **🪟 N8M** – Web-Client wie Outlook im Web: Ordner wie bei Exchange, Regeln, Abwesenheit, Signaturen, Kalender, Kontakte,
  Hell/Dunkel und Handy-Ansicht.
- **👥 Freigaben** – Postfach- und Kalenderrechte für Benutzer, Gruppen und alle; freigegebene Postfächer wie `team@`,
  *Senden als* und *Senden im Auftrag von*.
- **📱 Exchange ActiveSync, EWS, Autodiscover** – iPhone, Android und Outlook richten sich aus Adresse und Passwort selbst ein.
- **📅 CalDAV/CardDAV** für Thunderbird, iPhone und DAVx⁵.
- **🔐 Sicher anmelden** – 2FA (freiwillig), Passkeys, App-Passwörter, OAuth für Mailprogramme, Sicherheits-Mails.
- **⚙️ Admin-Center** – alles im Browser: Benutzer, Postfächer, Mailserver, DNS, HTTPS, Ports, Backups, Updates, Protokoll.
- **🗄️ Daten** – verschlüsselte Backups, Datenbank-Verschlüsselung (N8 DB-Crypt), wöchentliche Datenbank-Wartung, Keep-Alive.
- **📰 N8-Portal** – Live-Box auf der Portal-Seite, 🆘 Notzugang, News-Ticker, Impressum und Datenschutz vom Portal.

<p align="center">
  <img src="docs/images/admin-uebersicht.png" alt="Admin-Center" width="60%">
  <img src="docs/images/n8m-handy.png" alt="N8M auf dem Handy" width="22%">
</p>

## Schnell installieren

**Mit der N8-Paketquelle** (Debian, Ubuntu, Raspberry Pi OS):

```bash
curl -fsSL https://dhartmann1979.github.io/adn-frn-server/n8schicht.gpg | sudo tee /usr/share/keyrings/n8schicht.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/n8schicht.gpg] https://dhartmann1979.github.io/adn-frn-server/deb stable main" | sudo tee /etc/apt/sources.list.d/n8schicht.list
sudo apt update && sudo apt install n8m-groupware
sudo n8m set-superadmin chef
```

Dann `http://<server>:8090/admin` öffnen und dem Rundgang folgen. Fedora, openSUSE, Arch, einzelne Pakete und die Installation aus
Git stehen in der [Installationsanleitung](docs/de/installation.md) – und Schritt für Schritt auf der
[N8-Software-Seite](https://www.auf-der-nachtschicht.de/software/groupware) des Portals.

**Aus Git:**

```bash
sudo git clone https://github.com/dhartmann1979/n8m-groupware /opt/n8m-groupware
sudo /opt/n8m-groupware/scripts/install.sh
```

## Dokumentation

| | |
|---|---|
| 📦 [Installation](docs/de/installation.md) | Pakete, Paketquelle, Installer, Variablen, Kommandozeile, Entfernen |
| ⚙️ [Admin-Center](docs/de/admin-center.md) | alle Bereiche mit Screenshots, erste Schritte |
| 📖 [Handbuch](docs/de/handbuch.md) | Mailserver, DNS, N8M, Freigaben, Handys und Mailprogramme |
| 🚚 [Umzug aus dem Portal](docs/de/umzug.md) | N8-Mail aus dem ADN-FRN-Server übernehmen |
| 📰 [N8-Portal](docs/de/n8-portal.md) | Live-Box, Notzugang, Impressum & Datenschutz, Ticker |
| 🛡️ [Sicherheit](docs/de/sicherheit.md) | Anmeldung, 2FA, Passkeys, OAuth, Härtung |
| 🩺 [Betrieb](docs/de/betrieb.md) | Backup, Updates, Verschlüsselung, Wartung, Fehlersuche |
| 📝 [Änderungen](CHANGELOG.md) | |

## Entwickeln

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt pytest
N8M_DEMO=1 N8M_PORT=18091 N8M_DATA=/tmp/n8mdemo venv/bin/python -m n8m   # Demo mit erfundenen Daten: tools/seed_demo.py
venv/bin/python -m pytest -q
```

Pakete bauen: `packaging/build-packages.sh <version> <ordner>` (braucht [nFPM](https://nfpm.goreleaser.com)). Ein neuer Stand von
`n8m/__init__.py` und `CHANGELOG.md` auf `main` erzeugt das GitHub-Release mit allen Paketen; die N8-Paketquelle holt sie stündlich ab.

Lizenz: [GPL-3.0](LICENSE)

<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="docs/images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="docs/images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="docs/images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="docs/images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="docs/images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="docs/images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="docs/images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
