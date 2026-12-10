<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 📦 Installation

[← Übersicht](../../README.md) · **Installation** · [Admin-Center](admin-center.md) · [Handbuch](handbuch.md) · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

N8M-Groupware läuft auf jedem Linux-Server mit **systemd** und **Python 3.9 oder neuer** – getestet auf Debian 12/13, Ubuntu 22.04/24.04
und Raspberry Pi OS (64 Bit). Es gibt sie für **amd64 (PC, Server)** und **arm64 (Raspberry Pi 4/5, ARM-Server)**.

**Was du brauchst**

- Einen Server mit fester öffentlicher IPv4-Adresse (für den Mailempfang), am besten mit **Reverse-DNS (PTR)** auf `mail.<deine-domain>`.
- Eine eigene **Domain**, bei der du DNS-Einträge setzen kannst.
- Offene Ports: **80/443** (HTTPS, Let's Encrypt, ActiveSync, Autodiscover), **25** (Mail-Empfang), **465/587** (Senden aus
  Mailprogrammen), **993** (IMAPS). Der Web-Port `8090` muss nicht offen sein, sobald HTTPS läuft.
- **Nur ein Mailserver je Maschine:** Läuft auf derselben Maschine schon das N8-Portal mit eingebautem N8-Mail, installiere N8M-Groupware
  besser auf einem eigenen Server – siehe [Umzug aus dem Portal](umzug.md).

## Weg 1: Paketquelle der N8schicht (empfohlen)

Die signierte Paketquelle bringt N8M-Groupware und alle Updates über die normale Paketverwaltung. Die N8-Software-Seite im Portal zeigt
die Befehle passend zur Distribution.

**Debian, Ubuntu, Raspberry Pi OS (apt)**

```bash
curl -fsSL https://dhartmann1979.github.io/adn-frn-server/n8schicht.gpg | sudo tee /usr/share/keyrings/n8schicht.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/n8schicht.gpg] https://dhartmann1979.github.io/adn-frn-server/deb stable main" \
  | sudo tee /etc/apt/sources.list.d/n8schicht.list
sudo apt update && sudo apt install n8m-groupware
```

**Fedora, openSUSE (dnf/zypper)**

```bash
sudo curl -fsSL -o /etc/yum.repos.d/n8schicht.repo https://dhartmann1979.github.io/adn-frn-server/n8schicht.repo
sudo dnf install n8m-groupware
```

**Arch, Manjaro, CachyOS (pacman)**

```bash
curl -fsSL https://dhartmann1979.github.io/adn-frn-server/n8schicht.asc | sudo pacman-key --add -
sudo pacman-key --lsign-key "$(curl -fsSL https://dhartmann1979.github.io/adn-frn-server/n8schicht.json | grep -o '"fingerprint": *"[0-9A-F]*' | grep -o '[0-9A-F]*$')"
printf '\n[n8schicht]\nServer = https://dhartmann1979.github.io/adn-frn-server/arch/$arch\n' | sudo tee -a /etc/pacman.conf
sudo pacman -Sy n8m-groupware
```

Das Paket legt den Dienstbenutzer `n8m`, die Python-Umgebung unter `/opt/n8m-groupware/venv`, die Daten unter `/var/lib/n8m` und den
Dienst `n8m.service` an und verschlüsselt die neue Datenbank (das **Salz** liegt danach in `/root/n8m-groupware-salz.txt` – an einen
sicheren Ort übertragen und die Datei löschen). **Einmal danach:**

```bash
sudo n8m set-superadmin admin        # fragt nach dem Passwort (min. 10 Zeichen)
```

Dann im Browser `http://<server>:8090/admin` öffnen. Updates kommen mit `apt upgrade` / `dnf upgrade` / `pacman -Syu`;
„Update jetzt“ im Admin-Center verweist bei Paketinstallationen darauf.

## Weg 2: Einzelnes Paket oder TAR.GZ vom GitHub-Release

Unter [Releases](https://github.com/dhartmann1979/n8m-groupware/releases) liegen zu jeder Version:

| Datei | für |
|---|---|
| `n8m-groupware_<version>-1_amd64.deb` / `_arm64.deb` | Debian, Ubuntu, Raspberry Pi OS – `sudo apt install ./n8m-groupware_….deb` |
| `n8m-groupware-<version>-1.x86_64.rpm` / `.aarch64.rpm` | Fedora, openSUSE – `sudo dnf install ./n8m-groupware-….rpm` |
| `n8m-groupware-<version>-1-x86_64.pkg.tar.zst` / `-aarch64…` | Arch – `sudo pacman -U n8m-groupware-….pkg.tar.zst` |
| `n8m-groupware-<version>.tar.gz` | jede Distribution: auspacken, dann `sudo ./n8m-groupware/scripts/install.sh` |
| `SHA256SUMS` | Prüfsummen (`sha256sum -c SHA256SUMS --ignore-missing`) |

## Weg 3: Geführte Installation aus Git

```bash
git clone https://github.com/dhartmann1979/n8m-groupware.git
cd n8m-groupware
sudo ./scripts/install.sh
```

Der Installer fragt in **7 Schritten** nach allem und hat für jede Frage eine Vorgabe (Enter übernimmt sie):

1. **System prüfen** – Distribution, Architektur, systemd; Warnung, wenn hier schon das N8-Portal mit Mailserver läuft.
2. **Pakete** – Python, venv, pip, sudo, curl, certbot (apt, dnf oder pacman).
3. **Programm** nach `/opt/n8m-groupware`, Python-Umgebung mit FastAPI, uvicorn und Radicale, Dienstbenutzer `n8m`, Befehl `n8m`.
4. **Datenbank verschlüsseln** (SQLCipher, empfohlen) – das Salz wird angezeigt, du schreibst es auf und tippst es zur Kontrolle ab.
5. **Einrichten** – Superadmin (Name wird auch seine Mailadresse), Titel, Mail-Domain. Oder statt dessen ein Backup einspielen
   (`N8M_RESTORE`) bzw. **aus dem N8-Portal übernehmen** (`N8M_IMPORT`).
6. **Dienst** `n8m` mit Web-Port (Vorgabe `8090`), Berechtigungen und sudo-Regeln, Firewall (ufw) falls aktiv.
7. **Prüfen** – die Weboberfläche muss antworten; danach stehen die Adressen von Admin-Center und N8M da.

**Ohne Fragen** (z. B. für Ansible): alle Werte als Umgebungsvariablen.

| Variable | Bedeutung |
|---|---|
| `N8M_YES=1` | keine Fragen, Vorgaben übernehmen (Superadmin danach mit `sudo n8m set-superadmin NAME`) |
| `N8M_DIR` | Programmverzeichnis, Vorgabe `/opt/n8m-groupware` |
| `N8M_DATA` | Datenverzeichnis, Vorgabe `/var/lib/n8m` |
| `N8M_PORT` | Web-Port (HTTP), Vorgabe `8090`; eine vorhandene Installation behält ihren Port |
| `N8M_RESTORE=/pfad/x.n8mbak` | Backup von N8M-Groupware einspielen |
| `N8M_IMPORT=/pfad/x.frnbak` | Backup des N8-Portals übernehmen ([Umzug](umzug.md)) |
| `N8M_PASSWORD_FILE=/pfad` | Passwort des Backups (erste Zeile) für `N8M_RESTORE`/`N8M_IMPORT` |
| `N8M_BEHIND_PROXY=1` | eigenes HTTPS aus – ein Reverse-Proxy übernimmt 80/443 ([Sicherheit](sicherheit.md#reverse-proxy-davor-empfohlen)) |
| `N8M_DB_ENCRYPT=0` | Datenbank nicht verschlüsseln |
| `N8M_DBSALT_FILE=/pfad` | Salz für die Verschlüsselung (erste Zeile) |

## Nach der Installation

Im **Admin-Center** führt die Übersicht durch fünf Schritte – ausführlich in [Admin-Center](admin-center.md):

1. **Mail-Domain** eintragen · 2. **HTTPS** mit Let's Encrypt · 3. **Mailserver installieren** (Postfix, Dovecot, Rspamd – ein Knopf)
· 4. **DNS-Einträge** setzen (fertige Vorlagen) · 5. **Benutzer** anlegen.

<p align="center"><img src="../images/admin-uebersicht.png" alt="Admin-Center: Übersicht mit Einrichtung in 5 Schritten" width="95%"></p>

## Befehle auf der Konsole

| Befehl | Was |
|---|---|
| `sudo n8m set-superadmin NAME` | Superadmin anlegen oder neu setzen |
| `sudo n8m reset-password NAME` | neues Passwort, alle Sitzungen enden |
| `sudo n8m backup [ORDNER]` | verschlüsseltes Backup (`.n8mbak`) |
| `sudo systemctl stop n8m && sudo n8m restore DATEI.n8mbak` | Backup einspielen |
| `sudo systemctl stop n8m && sudo n8m import-portal DATEI.frnbak` | aus dem N8-Portal übernehmen |
| `sudo n8m db-status` · `db-key-recover` | Datenbank-Verschlüsselung |
| `sudo /opt/n8m-groupware/scripts/update.sh` | Update (nur Git-/TAR-Installation) |
| `sudo /opt/n8m-groupware/scripts/n8-admin.sh fix-perms` | Berechtigungen und sudo-Regeln prüfen und korrigieren |
| `journalctl -u n8m -f` | Protokoll |

## Entfernen

`sudo apt remove n8m-groupware` (bzw. `dnf remove`, `pacman -R`) hält den Dienst an und entfernt Programm, Dienst und sudo-Regeln.
**Daten bleiben**: `/var/lib/n8m` (Datenbank, Kalender, Backups), die Mails in `/var/mail/n8mail` und die Konfiguration des Mailservers.
Ganz löschen erst, wenn du sicher bist: `sudo rm -r /var/lib/n8m` – und den Mailserver vorher im Admin-Center ausschalten.
<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
