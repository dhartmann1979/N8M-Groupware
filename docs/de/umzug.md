<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 🚚 Umzug aus dem N8-Portal

[← Übersicht](../../README.md) · [Installation](installation.md) · [Admin-Center](admin-center.md) · [Handbuch](handbuch.md) · **Umzug aus dem Portal** · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

Bis zum Portal 2.79 steckte die Groupware im **ADN-FRN-Server / N8-Portal** (N8 Mail, N8M, ActiveSync, EWS …). Seit Portal 2.80
gibt es sie als eigenes System. Wer schon Postfächer im Portal hat, nimmt alles mit: Benutzer und Passwörter, Freigaben, Regeln,
Kalender, Kontakte, 2FA, App-Passwörter und angemeldete Handys – die Nutzer merken vom Umzug kaum etwas.

**Das Portal muss nicht umziehen.** Das eingebaute N8 Mail im Portal läuft weiter, bis du es selbst ausschaltest.

<p align="center"><img src="../images/admin-umzug.png" alt="Umzug im Admin-Center" width="90%"></p>

## Was übernommen wird

Das Backup des Portals (`*.frnbak`, verschlüsselt) enthält alles außer den Mails selbst. N8M-Groupware übernimmt daraus:

| Bereich | Inhalt |
|---|---|
| 👤 **Benutzer** | Benutzername, Anzeigename, Rolle, Passwort (gleichzeitig das Mail-Passwort). Die Konten von N8M-Groupware werden **ersetzt** – danach meldest du dich mit deinem Konto aus dem Portal an. |
| ✉️ **N8-Mail** | Aliase, Signaturen, freigegebene Postfächer (`team@`, `info@` …), Gruppen, Berechtigungen (Lesen, Senden als, Senden im Auftrag …), Abwesenheit, Regeln (Sieve) |
| 🔐 **Anmeldung** | 2FA (Authenticator-App, Wiederherstellungscodes, Passkeys), App-Passwörter, OAuth der Mailprogramme |
| 📱 **Geräte** | ActiveSync-Handys und EWS-Programme mit ihrem Synchronisationsstand – sie müssen nicht neu eingerichtet werden, solange die Maildirs mitkommen |
| ⚙️ **Einstellungen** | alle `mail.*` und `auth.*`, Sitzungsdauer, Datenbank-Wartung; BIMI-Logo, Kalender-Abos, Impressum/Datenschutz |
| 📅 **Kalender und Kontakte** | der komplette Radicale-Speicher (`data/dav`) |

**Nicht übernommen** wird, was nur das Portal betrifft: FRN-Server, Stationen, Chat, News, Galerie, Downloads, Widgets, Statistik,
MCP. Konten, die der 🆘 Notzugang des Portals angelegt hat (Anzeigename „🆘 Notzugang“), bleiben zurück.
Was in N8M-Groupware vorher da war, wird nicht gelöscht, sondern unter `/var/lib/n8m/before-import-<zeit>/` aufgehoben.

## Schritt für Schritt

### 1. N8M-Groupware auf dem neuen Server installieren

Siehe [Installation](installation.md). **Eigener Server**: auf einer Maschine läuft immer nur ein Mailserver (Postfix/Dovecot belegen
die Ports 25, 465, 587, 993). Danach im Admin-Center **✉️ E-Mail → 📮 Mailserver → ⚙️ Mailserver installieren** – noch **nicht**
die DNS umstellen.

### 2. Backup im Portal erstellen

Im Portal: **⚙️ Admin → 💾 Backup → Backup erstellen**, Passwort vergeben, Datei `…​.frnbak` herunterladen.

### 3. Backup übernehmen

**Im Browser:** Admin-Center → **📦 Umzug aus dem Portal** → Datei und Passwort → **🔍 Prüfen**. N8M-Groupware zeigt, was im Backup steckt
(Portal-Version, Anzahl Benutzer, Postfächer, Regeln, Kalenderdateien …). **✅ Übernehmen** spielt es ein und startet neu.

**Oder in der Kommandozeile** (Dienst vorher anhalten):

```bash
sudo systemctl stop n8m
sudo N8M_PASSWORD='backup-passwort' n8m import-portal /root/portal-2026-12-10.frnbak
sudo systemctl start n8m
```

Schon bei der Installation geht es auch: `sudo N8M_IMPORT=/root/portal.frnbak ./scripts/install.sh` (fragt das Passwort ab).

### 4. Mails und DKIM-Schlüssel holen

Die Maildirs liegen auf dem alten Server in `/var/mail/n8mail`, die DKIM-Schlüssel in `/var/lib/rspamd/dkim`. Als root **auf dem neuen Server**:

```bash
systemctl stop dovecot postfix
rsync -aHAX root@ALTER-SERVER:/var/mail/n8mail/ /var/mail/n8mail/
chown -R n8vmail:n8vmail /var/mail/n8mail
rsync -a root@ALTER-SERVER:/var/lib/rspamd/dkim/ /var/lib/rspamd/dkim/
chown -R _rspamd:_rspamd /var/lib/rspamd/dkim      # Fedora/Arch: rspamd:rspamd
systemctl start dovecot postfix
```

Mit den alten DKIM-Schlüsseln bleibt der DKIM-Eintrag im DNS gültig. Ohne sie macht **Anwenden** einen neuen Schlüssel – dann den
TXT-Eintrag `n8mail._domainkey.<domain>` aus **🧾 DNS-Vorlagen** neu setzen.

Kurz vor dem DNS-Wechsel das `rsync` einfach noch einmal laufen lassen – es kopiert nur, was neu dazukam.

### 5. Anwenden

Admin-Center → **✉️ E-Mail → 📮 Mailserver → ✅ Anwenden**. Postfix, Dovecot und Rspamd bekommen die übernommenen Postfächer,
Aliase und Freigaben.

### 6. DNS umstellen

Die A-/AAAA-Einträge von `mail.<domain>`, `autodiscover.<domain>`, `autoconfig.<domain>` (und ggf. des eigenen Exchange-Hosts) auf die
neue IP; der MX zeigt weiter auf `mail.<domain>`. SPF enthält die neue IP (die **🧾 DNS-Vorlagen** zeigen es), **PTR** beim Hoster
auf `mail.<domain>` setzen. **🔒 Domains & HTTPS** holt das Zertifikat, sobald der DNS stimmt. **🔎 DNS prüfen** zeigt, ob alles passt.

### 7. Im Portal umschalten

Im Portal (ab 2.80) unter **✉️ E-Mail → 📮 Mailserver → ✉️ N8M-Groupware auf eigenem Server** die Adresse eintragen, z. B.
`https://mail.example.org`. Ab dann leiten `/mail`, `/n8m`, `/owa`, `/webmail` und der Knopf **✉️ Mail** im Dashboard dorthin.
Zum Schluss den Mailserver des Portals mit **⏻ Ausschalten** stilllegen (die Daten bleiben auf der Platte).

Optional: im Portal **🧩 Widgets → ＋ ✉️ N8M-Groupware** – siehe [N8-Portal](n8-portal.md).

## Gut zu wissen

- **Passwörter**: Benutzer melden sich in N8M-Groupware mit **demselben Passwort** an wie vorher im Portal.
- **Handys** (ActiveSync) synchronisieren nach dem DNS-Wechsel einfach weiter. Merkt ein Gerät den Wechsel nicht, einmal die
  Synchronisation anstoßen; nur wenn es gar nicht will, das Konto neu einrichten.
- **Master & Backup**: N8M-Groupware 1.0 ist ein einzelner Server. Für die Sicherheit sorgen die täglichen Backups
  (💾 Backup) und die Systemsicherung von `/var/mail/n8mail` – siehe [Betrieb](betrieb.md).
- **Zurück** geht auch: solange der Mailserver des Portals nicht gelöscht ist, reicht es, den DNS zurückzustellen, im Portal die
  Adresse wieder zu leeren und den Mailserver dort einzuschalten.

---
Weiter: [🩺 Betrieb](betrieb.md) · [📰 N8-Portal](n8-portal.md)
<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
