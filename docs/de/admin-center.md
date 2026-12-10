<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# ⚙️ Admin-Center

[← Übersicht](../../README.md) · [Installation](installation.md) · **Admin-Center** · [Handbuch](handbuch.md) · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

Das Admin-Center liegt unter **`/admin`** (oder auf einer eigenen Domain wie `admin.example.org`). Es ist nur für Admins und den Superadmin;
alle anderen landen nach der Anmeldung in [N8M](handbuch.md#-n8m--der-web-client). Oben steht die **N8-Kopfzeile** mit dem
N8M-Groupware-Logo, den Reitern **✉️ N8M** und **⚙️ Admin-Center** und dem Benutzermenü; darunter die **Statusleiste** (Mailserver,
Benutzer und freigegebene Postfächer, Geräte, Version) und – wenn mit dem N8-Portal verbunden – der **📰 Nachrichtenticker** des Portals.
Links führt das **Menü** in Gruppen durch alle Bereiche, die Gruppen klappen auf und zu.

> Alle Bilder auf dieser Seite zeigen erfundene Demo-Daten (`example.org`, Anna Berger, Bernd Krüger …).

## 🏠 Übersicht – Einrichtung in 5 Schritten

<p align="center"><img src="../images/admin-uebersicht.png" alt="Übersicht: Kachel N8M-Groupware und Einrichtung in 5 Schritten" width="95%"></p>

Links steht der Zustand auf einen Blick: **Version** und Laufzeit, **Mailserver**, **Mail-Domains**, **Benutzer** mit Aliasen und
freigegebenen Postfächern, **Geräte** (ActiveSync) und die **Datenbank** (Größe, verschlüsselt oder nicht). Rechts die
**Einrichtung in 5 Schritten** – jeder Schritt hakt sich von selbst ab, sobald er erledigt ist, und **Öffnen →** springt hin:

1. **Mail-Domain eintragen** – unter 🌐 Netz → ✉️ Mail-Domains, z. B. `example.org`.
2. **HTTPS mit Let's Encrypt** – Domain und Zertifikat unter 🌐 Netz → 🔒 Domains & HTTPS; der Mailserver nutzt dasselbe Zertifikat.
3. **Mailserver installieren** – Postfix, Dovecot und Rspamd mit einem Knopf unter ✉️ E-Mail → 📮 Mailserver.
4. **DNS-Einträge setzen** – MX, SPF, DKIM, DMARC, Autodiscover: fertige Vorlagen unter 🧾 DNS-Vorlagen.
5. **Benutzer anlegen** – jeder Benutzer hat sein Postfach. Wer aus dem N8-Portal kommt: 📦 [Umzug aus dem Portal](umzug.md).

Darunter sammelt **⚠️ Hinweise**, was noch fehlt (z. B. „HTTPS ist aus“ oder „Direktversand noch nicht geprüft“).

## ✉️ E-Mail

### 📮 Mailserver

<p align="center"><img src="../images/admin-mailserver.png" alt="Mailserver: Zustand, Versand, TLS und Grenzen" width="95%"></p>

Links der **Zustand** von Postfix, Dovecot und Rspamd und die Knöpfe **🔄 Status prüfen** und **⚙️ Mailserver installieren** bzw.
**Anwenden**. Rechts **Versand, TLS & Grenzen**: direkt an den MX des Empfängers oder über einen Upstream, IPv4/IPv6, Postfachgröße,
größte Nachricht, Postmaster, Spam-Schwellen. Alles Weitere im [Handbuch → Mailserver](handbuch.md#-mailserver).

### 📬 Postfächer & Aliase

<p align="center"><img src="../images/admin-postfaecher.png" alt="Postfächer und Aliase" width="95%"></p>

Jeder Benutzer hat automatisch ein Postfach – Benutzername = Adresse, Passwort = N8M-Passwort. Hier siehst du, welche Postfächer bereit sind,
und vergibst **Aliase** (✏️). Die Rollenadressen `postmaster@`, `abuse@`, `hostmaster@`, `dmarc@` gehen an den Superadmin.

### 👥 Freigegebene Postfächer und Gruppen

<p align="center"><img src="../images/admin-freigegeben.png" alt="Freigegebene Postfächer mit Berechtigungen" width="95%"></p>

Postfächer ohne eigene Anmeldung wie `team@` oder `info@` – wer lesen, ändern, löschen, *senden als* oder *im Auftrag senden* darf,
legst du mit 🔑 **Berechtigungen** fest. **Gruppen** sparen Arbeit: eine Gruppe „Funkteam“ statt jeder Person einzeln.
In N8M erscheinen die Postfächer im Ordnerbaum:

<p align="center"><img src="../images/n8m-team.png" alt="Freigegebenes Postfach Team N8schicht in N8M" width="85%"></p>

### 📱 ActiveSync, EWS & Autodiscover

<p align="center"><img src="../images/admin-activesync.png" alt="ActiveSync, EWS und Autodiscover" width="95%"></p>

Schalter für **Autodiscover**, **Exchange ActiveSync** und **EWS**, eigener **Exchange-Host**, Zeitzone; rechts die Adressen je Domain,
unten die **Geräte** aller Benutzer mit **Sperren** und **Entfernen**.

### 🛡️ DMARC & BIMI · 🧾 DNS-Vorlagen

<p align="center"><img src="../images/admin-dmarc.png" alt="DKIM, DMARC, MTA-STS und BIMI-Logo" width="48%"> <img src="../images/admin-dns.png" alt="DNS-Vorlagen" width="48%"></p>

DKIM-Selektor, DMARC-Richtlinie, MTA-STS und das **BIMI-Logo** (wird aus dem Titel gemacht oder als SVG hochgeladen). Die
**DNS-Vorlagen** enthalten alle Einträge zum Kopieren – mit **🔎 DNS jetzt prüfen** siehst du, was schon stimmt.

## 👥 Benutzer & Zugang

<p align="center"><img src="../images/admin-benutzer.png" alt="Benutzer" width="48%"> <img src="../images/admin-2fa.png" alt="2FA & Anmeldung" width="48%"></p>

- **👤 Benutzer** – anlegen, Rolle (Superadmin, Admin, Benutzer), Anzeigename, sperren, löschen. Jeder neue Benutzer hat sofort ein Postfach.
- **🛡️ 2FA & Anmeldung** – wer welchen zweiten Faktor hat, Hilfe für Benutzer (2FA zurücksetzen), Regeln. **2FA bleibt freiwillig**,
  solange du unter *Regeln* nichts anderes wählst.
- **🆘 Notzugang** – siehe [N8-Portal](n8-portal.md#-notzugang).
- **🔑 Sitzungen** – alle angemeldeten Geräte, einzeln abmelden. **📜 Protokoll** – jede Anmeldung und Änderung mit Zeit, Person und IP.

## 🌐 Netz, Ports & Domains

<p align="center"><img src="../images/admin-domains.png" alt="Domains & HTTPS" width="48%"> <img src="../images/admin-maildomains.png" alt="Mail-Domains" width="48%"></p>

- **🔌 Ports** – Web-, HTTP- und HTTPS-Port sowie alle Mail-Ports (25, 465, 587, 993) mit Richtung.
- **🔒 Domains & HTTPS** – eigene Domains mit Zertifikat von Let's Encrypt. Je Domain wählst du, was sie **zeigt**: ✉️ **N8M** oder
  ⚙️ **Admin-Center**. Namen mit `admin.` oder `verwaltung.` zeigen von selbst das Admin-Center.
- **✉️ Mail-Domains** – die erste ist die Hauptdomain, weitere sind Aliase. `mail.<domain>`, `autodiscover.<domain>` und
  `mta-sts.<domain>` kommen automatisch aufs Zertifikat, sobald ihr DNS-Eintrag auf diesen Server zeigt.

<p align="center"><img src="../images/admin-ports.png" alt="Ports" width="70%"></p>

## ⚙️ Einstellungen

<p align="center"><img src="../images/admin-einstellungen.png" alt="Einstellungen: Groupware und Daten" width="95%"></p>

- **✉️ Groupware** – Titel und Untertitel (stehen in N8M und hier oben), wie lange eine Anmeldung gilt, 2FA-Pflicht, Sicherheits-Mails.
- **🗄️ Daten** – die **wöchentliche Wartung** der Datenbank (Wochentag, Stunde).
- **📰 N8-Portal** – Live-Box im Portal und Sync-Schlüssel, siehe [N8-Portal](n8-portal.md).
- **⚖️ Impressum & Datenschutz** – siehe [N8-Portal](n8-portal.md#-impressum--datenschutz).

## 🖥️ System

<p align="center"><img src="../images/admin-system.png" alt="Server & Daten" width="95%"></p>

- **Server & Daten** – Version, Laufzeit, Zähler, **🧹 Datenbank-Wartung** (jetzt optimieren, volles VACUUM), Rechner (Speicher, Platte,
  Last), Neustart und Ausschalten der Maschine (nur Superadmin).
- **Ereignisse & Journal** – die letzten Ereignisse und das Journal von `n8m`, `postfix`, `dovecot` und `rspamd`.
- **Update** – prüft jede volle Stunde auf GitHub, installiert auf Knopfdruck, prüft danach die Weboberfläche und geht bei einem Fehler
  zurück. Aus einem Paket installiert: Update über die Paketverwaltung.
- **Dienste**, **Berechtigungen & sudo**, **Keep-Alive**, **Abstürze** – dieselben Bausteine wie in allen N8-Systemen ([Betrieb](betrieb.md)).
- **💾 Backup** – verschlüsseltes Backup `.n8mbak` erstellen, herunterladen, einspielen.
- **📦 Umzug aus dem Portal** – [Umzug](umzug.md).
- **🔐 Datenbank-Verschlüsselung** – der Assistent von N8 DB-Crypt ([Sicherheit](sicherheit.md#-verschlüsselte-datenbank-n8-db-crypt)).

<p align="center"><img src="../images/admin-backup.png" alt="Backup und Wiederherstellen" width="48%"> <img src="../images/admin-dbcrypt.png" alt="Datenbank-Verschlüsselung" width="48%"></p>
<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
