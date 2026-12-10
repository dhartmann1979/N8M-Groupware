<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 🩺 Betrieb, Sicherung und Fehlersuche

[← Übersicht](../../README.md) · [Installation](installation.md) · [Admin-Center](admin-center.md) · [Handbuch](handbuch.md) · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · **Betrieb**

## Wo liegt was?

| Pfad | Inhalt |
|---|---|
| `/opt/n8m-groupware` | Programm (Git-Stand, TAR.GZ oder Paket) mit eigener Python-Umgebung `venv/` |
| `/var/lib/n8m` | Daten: Datenbank `n8m.db`, Kalender und Adressbücher `dav/`, Backups `backups/`, Zertifikate |
| `/var/mail/n8mail` | die Mails (Maildirs von Dovecot, Benutzer `n8vmail`) |
| `/var/lib/rspamd/dkim` | DKIM-Schlüssel |
| `/etc/postfix`, `/etc/dovecot/conf.d/99-n8mail.conf`, `/etc/rspamd/local.d` | Konfiguration des Mailservers – schreibt N8M-Groupware bei **Anwenden** |
| `/etc/systemd/system/n8m.service` | Dienst (Benutzer `n8m`, Port 8090) |

## 🖥️ System im Admin-Center

<p align="center"><img src="../images/admin-system.png" alt="System im Admin-Center" width="90%"></p>

**⚙️ System** zeigt Version, Laufzeit, Zahlen (Benutzer, Aliase, Freigaben, Regeln, Geräte, App-Passwörter), Datenbank und
Verschlüsselung, die Datenbank-Wartung und den Rechner. Im selben Menü-Zweig liegen **Update**, **Dienste**, **Berechtigungen &
sudo**, **Keep-Alive** und **Abstürze** – dieselben Bausteine (`n8-admin.sh`, N8 Kit) wie in allen N8-Systemen.

- **Keep-Alive**: ein systemd-Timer (`n8m-keepalive.timer`) fragt jede Minute die Weboberfläche (`/api/info`) und – wenn der
  Mailserver an ist – SMTP 25 und IMAPS 993. Antwortet etwas nicht, wird der Dienst neu gestartet und es steht im Protokoll.
- **Abstürze**: beendet systemd einen Dienst (Fehlercode, Speicher voll, Watchdog), erscheint er mit Grund und Zeit; **✔ Gelesen**
  räumt die Liste.
- **Berechtigungen**: `sudo /opt/n8m-groupware/scripts/n8-admin.sh fix-perms` stellt Besitzer, Rechte und die sudo-Regeln
  (`/etc/sudoers.d/n8m`) wieder her – hilft fast immer nach Handarbeit auf dem Server.

## 💾 Datensicherung

<p align="center"><img src="../images/admin-backup.png" alt="Datensicherung" width="90%"></p>

Admin-Center → **💾 Backup → Backup erstellen** packt Datenbank, Einstellungen, Kalender und Adressbücher in eine **verschlüsselte**
Datei `*.n8mbak` (Passwort vergeben, nirgends gespeichert). Die letzten **5** bleiben auf dem Server, jede lässt sich herunterladen.
Kommandozeile: `sudo n8m backup /root/sicherung`.

**Nicht im Backup**: die Mails selbst (`/var/mail/n8mail`) und die DKIM-Schlüssel (`/var/lib/rspamd/dkim`) – die gehören in die
normale Systemsicherung (z. B. `rsync`, Borg, restic, Snapshot des VPS).

**Einspielen**: im Admin-Center hochladen und **Wiederherstellen** (startet neu), oder

```bash
sudo systemctl stop n8m
sudo n8m restore /root/sicherung/n8m-2026-12-10.n8mbak
sudo systemctl start n8m
```

Bei einer Neuinstallation geht es in einem Schritt: `sudo N8M_RESTORE=/root/x.n8mbak ./scripts/install.sh`.

## 🔐 Datenbank-Verschlüsselung (N8 DB-Crypt)

<p align="center"><img src="../images/admin-dbcrypt.png" alt="Datenbank-Verschlüsselung" width="90%"></p>

Wie in allen N8-Systemen lässt sich die Datenbank mit **SQLCipher** verschlüsseln: Admin-Center → **🔐 Datenbank-Verschlüsselung**,
der Assistent installiert SQLCipher, erzeugt das **Salz** (zum Ausdrucken oder als Datei – gut aufheben!) und verschlüsselt.
Der Schlüssel liegt danach nur lesbar für den Dienst unter `/var/lib/n8m/.dbkey`. Geht er verloren: `sudo n8m db-key-recover`
mit dem Salz. Bei der Installation gleich verschlüsselt: `N8M_DB_ENCRYPT=1`.

## 🧹 Wöchentliche Datenbank-Wartung

Einmal pro Woche (Vorgabe: Sonntag, 4 Uhr – unter **Einstellungen → Daten** änderbar) prüft N8M-Groupware die Datenbank
(Integritätsprüfung), gibt freien Platz zurück (`incremental_vacuum`), aktualisiert die Statistik (`ANALYZE`, `PRAGMA optimize`)
und schreibt das WAL zurück. Das funktioniert auch mit der verschlüsselten Datenbank. Der letzte Lauf steht in der Kachel
**🧹 Datenbank-Wartung**. Protokolleinträge, die älter als 365 Tage sind, räumt N8M-Groupware regelmäßig selbst weg.

## ⬆️ Updates

- **Paket aus der N8-Paketquelle**: mit den normalen System-Updates (`sudo apt upgrade`, `sudo dnf upgrade`, `sudo pacman -Syu`).
  Der eingebaute Updater ist dann bewusst aus (Merkmal `/opt/n8m-groupware/.n8-paket`).
- **Einzelnes Paket**: neue Datei laden und wie bei der Installation einspielen – Daten bleiben.
- **Git oder TAR.GZ**: Admin-Center → **⬆️ Update** oder `sudo /opt/n8m-groupware/scripts/update.sh`. Holt den neuen Stand,
  aktualisiert die Python-Umgebung, startet neu und prüft, ob die Weboberfläche wieder antwortet.

Nach einem Update, das den Mailserver betrifft (steht im [CHANGELOG](../../CHANGELOG.md)), einmal **✉️ E-Mail → 📮 Mailserver → ✅ Anwenden**.

## 📜 Protokolle

<p align="center"><img src="../images/admin-protokoll.png" alt="Protokoll" width="90%"></p>

- **📜 Protokoll** im Admin-Center: wer hat sich wann angemeldet, was wurde geändert (Benutzer, Freigaben, Einstellungen, 2FA …).
- Dienst: `journalctl -u n8m -f`
- Mailserver: `journalctl -u postfix -u dovecot -u rspamd -f` bzw. `/var/log/mail.log`
- Warteschlange: `sudo postqueue -p`, erneut zustellen: `sudo postqueue -f`

## Fehlersuche

| Problem | Ursache / Lösung |
|---|---|
| Weboberfläche antwortet nicht | `systemctl status n8m`, `journalctl -u n8m -n 50`. Port belegt? `N8M_PORT` in der Unit ändern. |
| „Mailserver installieren“ scheitert | Läuft schon ein anderer Mailserver (z. B. das Portal mit N8 Mail, Exim)? Auf einem Rechner nur einer. Paketquellen erreichbar? |
| Mails kommen nicht an | MX und `mail.<domain>` zeigen hierher? Port 25 eingehend offen (beim Hoster oft gesperrt)? **🩺 Direktversand prüfen** und **🔎 DNS prüfen**. |
| Gmail stuft als Spam ein | PTR (Reverse-DNS) auf `mail.<domain>`, SPF, DKIM und DMARC aus den **🧾 DNS-Vorlagen** setzen. |
| Handy findet das Konto nicht | `autodiscover.<domain>` im DNS? Steht es unter **🔒 Domains & HTTPS** auf dem Zertifikat? |
| Anmeldung im Mailprogramm scheitert | 2FA an und **Passwort für Mailprogramme gesperrt**? Dann App-Passwort oder OAuth verwenden. |
| Rechte-Fehler nach Handarbeit | `sudo /opt/n8m-groupware/scripts/n8-admin.sh fix-perms` |
| Superadmin-Passwort vergessen | `sudo n8m reset-password NAME` |

---
Weiter: [🛡️ Sicherheit](sicherheit.md) · [📰 N8-Portal](n8-portal.md)
<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
