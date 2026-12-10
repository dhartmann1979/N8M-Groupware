<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 📘 Handbuch – Mail, Kalender, Kontakte und Exchange

[← Übersicht](../../README.md) · [Installation](installation.md) · [Admin-Center](admin-center.md) · **Handbuch** · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

N8M-Groupware bringt ein komplettes **Postfachsystem** mit: **Postfix** (SMTP), **Dovecot** (IMAP) und **Rspamd**
(Spam, DKIM-Signatur, SPF/DKIM/DMARC-Prüfung) laufen auf demselben Rechner, das Admin-Center richtet sie mit einem Knopf ein.

- **Jeder Benutzer hat ein Postfach** `benutzername@hauptdomain` – mit **demselben Passwort** wie bei N8M.
- **Eigene Mail-Domains**, beliebig viele; jede weitere Domain ist ein Alias für dieselben Postfächer.
- **Ausschließlich TLS** mit dem **Let's-Encrypt-Zertifikat** – `mail.<domain>` jeder Mail-Domain kommt mit aufs Zertifikat.
- **Versand direkt** an den Mailserver des Empfängers (z. B. **Gmail**) **oder über einen Upstream** (Smarthost) – mit **🩺 Direktversand prüfen**.
- **DKIM, DMARC, BIMI, MTA-STS und TLS-RPT** werden automatisch vorbereitet und als **DNS-Vorlagen** ausgegeben.
- **🪟 N8M** – der Web-Client im Stil von Outlook im Web unter `/n8m` (auch `/owa`, `/mail` oder eigene Domain): Ordner wie bei
  Exchange, **N8 Editor**, Signaturen, Regeln, automatische Antworten, **📅 Kalender** und **👤 Kontakte**.
- **🔑 Freigaben** für Postfächer und Kalender, **👥 freigegebene Postfächer** wie `team@`, **Senden als** und **im Auftrag von**.
- **📱 Exchange ActiveSync**, **🔎 Autodiscover**, **🧭 EWS** (Outlook für Mac) und **CalDAV/CardDAV** für Handys und Mailprogramme.
- **🔐 2FA, Passkeys, App-Passwörter und OAuth** für Mailprogramme.

<p align="center"><img src="../images/n8m.png" alt="N8M – Mail im Stil von Outlook im Web" width="95%"></p>

## Einrichten – Reihenfolge

1. **DNS:** `mail.<domain>` (A, ggf. AAAA) auf diesen Server; MX der Domain auf `mail.<domain>`.
2. **🌐 Netz, Ports & Domains → 🔒 Domains & HTTPS:** N8M-Groupware hat seine Domain, HTTPS mit Let's Encrypt ist an.
3. **🌐 Netz, Ports & Domains → ✉️ Mail-Domains:** Mail-Domain(s) eintragen – oder automatisch ergänzen lassen (siehe unten). Das Zertifikat wird **ohne Neustart erweitert**, sobald der DNS stimmt,
   um `mail.<domain>` (und `mta-sts.<domain>`, wenn MTA-STS an ist). In *🔒 Domains & HTTPS* stehen diese Namen mit dem Etikett ✉️ Mail.
4. **✉️ E-Mail → 📮 Mailserver:** **⚙️ Mailserver installieren** (nur Superadmin; installiert `postfix dovecot-imapd dovecot-lmtpd
   dovecot-sieve rspamd` mit apt), **Versand** wählen (📤 direkt oder 🔁 über den Upstream), **✅ Übernehmen**.
5. **✉️ E-Mail → 🧾 DNS-Vorlagen:** SPF, DKIM, DMARC, BIMI, MTA-STS, TLS-RPT und SRV beim DNS-Anbieter eintragen, **PTR (Reverse-DNS)**
   beim Hoster auf `mail.<hauptdomain>` setzen. **🔎 DNS jetzt prüfen** vergleicht jeden Eintrag mit dem, was das DNS gerade sagt.
6. **🔌 Ports:** 25, 465, 587, 993 eingehend in Firewall und Router freigeben (die Ports-Seite listet sie, sobald der Mailserver an ist).

<p align="center"><img src="../images/admin-maildomains.png" alt="Mail-Domains" width="95%"></p>

## 🔄 Automatisch: Mail-Domains und Zertifikate

läuft das meiste von selbst (Schalter *Mail-Domains automatisch ergänzen* unter ✉️ Mail-Domains, Standard an):

1. Jede Domain unter **🔒 Domains & HTTPS** bringt ihre Hauptdomain als **Mail-Domain** mit (`news.example.org` → `example.org`).
2. **Sobald der DNS-Eintrag** von `mail.<domain>` (bzw. `mta-sts.<domain>`) auf diesen Server zeigt, holt N8M-Groupware das
   **Let's-Encrypt-Zertifikat** mit dem neuen Namen – **im laufenden Betrieb, ohne Neustart**. Namen ohne DNS warten (⏳ wartet auf DNS),
   damit sie das Zertifikat der übrigen Domains nicht blockieren.
3. Danach **übernimmt der Mailserver** die neue Domain und das Zertifikat von selbst (Adressen, Aliase, DKIM-Schlüssel).

Geprüft wird alle 30 Minuten, sofort nach jeder Änderung und mit **🔄 Jetzt prüfen**. Eine von Hand entfernte Mail-Domain wird nicht
wieder ergänzt. Jeder Schritt steht im 📜 Protokoll.

## 📮 Mailserver

<p align="center"><img src="../images/admin-mailserver.png" alt="Mailserver" width="95%"></p>

- **Status:** Dienste Postfix/Dovecot/Rspamd, Versionen, eingerichtet ja/nein, Mail-Domains, Zertifikat (Tage, Namen), Warteschlange,
  aktive Postfächer und Speicher, zuletzt übernommen. Hinweise oben nennen, was noch fehlt (HTTPS aus, Namen nicht im Zertifikat,
  Direktversand noch nicht geprüft oder mit offenen Punkten, Benutzer ohne Mail-Passwort, BIMI ohne passende DMARC-Richtlinie).
- **Knöpfe:** 🔄 Status prüfen · ✅ Übernehmen · ⚙️ Installieren / reparieren (Superadmin) · ⏻ Ausschalten (Superadmin; Dovecot und
  Rspamd stoppen, Postfix bekommt seine Konfiguration von vor N8M zurück; Postfächer und DKIM-Schlüssel bleiben).
- **Versand, TLS & Grenzen:**

| Einstellung | Standard | Wirkung |
|---|---|---|
| Mailserver an | aus | schaltet N8M im Admin-Center ein (Menüpunkt ✉️ Mail, Zertifikatsnamen) |
| **Versand** | 📤 Direkt | **📤 Direkt:** dieser Server stellt selbst beim MX des Empfängers zu (Gmail, Outlook, GMX …). **🔁 Über den Upstream:** alles läuft über den Smarthost deines Anbieters. Die Upstream-Felder erscheinen nur bei „Über den Upstream“ und bleiben beim Umschalten erhalten. |
| **Direkt: senden über** | Nur IPv4 | Nur IPv4 (empfohlen) · zuerst IPv4, bei Bedarf IPv6 · IPv4 und IPv6. Gmail lehnt IPv6-Mails ohne passenden PTR ab – deshalb ist IPv4 die Vorgabe |
| Upstream (Smarthost) | leer | nur bei „Über den Upstream“: z. B. `smtp.provider.de` |
| Upstream-Port / -Verschlüsselung | 587 / STARTTLS | Auswahl **587** (STARTTLS), **465** (TLS von Anfang an) oder **2525** (STARTTLS, Ausweich-Port vieler Relay-Dienste) – **immer verschlüsselt**, Zertifikat des Upstreams wird geprüft (`secure`) |
| Upstream-Benutzer / -Passwort | leer | Zugang beim Anbieter (SASL) |
| SPF des Upstreams | leer | z. B. `include:_spf.provider.de` – kommt in die SPF-Vorlage |
| Port 25: Verschlüsselung Pflicht | aus | an = andere Mailserver müssen STARTTLS nutzen (die wenigen ohne TLS werden abgelehnt, auch Prüftools wie MXToolbox: „530 Must issue a STARTTLS command first“; RFC 3207 rät bei öffentlichen MX davon ab) |
| Postfachgröße / größte Nachricht | 2048 MB / 25 MB | Quota je Postfach (Dovecot) und Größe je Mail (Postfix) |
| Postmaster | leer | Benutzer, der postmaster@, abuse@, hostmaster@, dmarc@ und tls-reports@ jeder Domain bekommt – leer = Superadmin |
| Spam-Wert → Spam-Ordner / ablehnen | 6 / 15 | Rspamd: ab 6 in „Spam“ (Sieve), ab 15 schon beim Empfang abgelehnt |

### Nur verschlüsselt

| Port | Dienst | TLS |
|---|---|---|
| 993 | IMAPS | TLS 1.2+ von Anfang an – IMAP 143 ist aus |
| 465 | SMTPS (Senden aus Mailprogrammen) | TLS 1.2+ von Anfang an |
| 587 | Submission | STARTTLS **Pflicht**, Anmeldung erst nach TLS |
| 25 | MX (Empfang) | STARTTLS angeboten (oder Pflicht, siehe oben), TLS 1.2+ |
| → Upstream | Smarthost | immer verschlüsselt, Zertifikat geprüft |
| → direkt | MX des Empfängers (Port 25) | STARTTLS, sobald die Gegenseite es anbietet (Gmail immer), TLS 1.2+; HELO = `mail.<hauptdomain>` |

Weitere Schutzmaßnahmen: Anmeldung nur über TLS, Benutzer senden nur mit ihrer eigenen Adresse (oder ihren Aliasen; `reject_sender_login_mismatch`),
kein offenes Relay, Systembenutzer (PAM) können sich an Dovecot nicht anmelden, Dovecot bekommt nur SHA512-CRYPT-Hashes.

### Schutz vor Brute-Force und Spam

- **fail2ban** wird mitinstalliert und überwacht Dovecot (IMAP/POP3-Anmeldung) und Postfix (SMTP-AUTH, Protokollfehler): 10 Fehlversuche
  sperren die IP für 1 Stunde, Wiederholungstäter immer länger (`bantime.increment`). Jail-Datei: `/etc/fail2ban/jail.d/n8mail.local`.
- **Dovecot** antwortet nach einem falschen Passwort erst nach 2 Sekunden (`auth_failure_delay`) – Passwort-Raten wird sehr langsam.
- **Postfix** begrenzt je Client-IP gleichzeitige Verbindungen, Verbindungen und Nachrichten pro Minute sowie Anmeldeversuche
  (`smtpd_client_*_limit`, Anvil); ein Mailserver aus dem Internet merkt davon im normalen Betrieb nichts.
- Der Begrüßungstext lautet nur `<Hostname> ESMTP` – keine Programm- oder Versionsangabe.
- **Webmail** sendet höchstens an **200 Empfänger pro Stunde und Benutzer**; darüber kommt eine Meldung. Ein übernommenes Konto kann so
  keine Spam-Welle über den Relay schicken. Die Anmeldung am Webmail läuft über die N8M-Anmeldung und ihre Login-Sperre.

### 📤 Direktversand – auch an Gmail

Mit **Versand: 📤 Direkt** liefert der Server selbst beim Mailserver des Empfängers ab – ohne Smarthost. Gmail, Outlook & Co. nehmen
solche Mails nur an, wenn **alles** passt. Die Kachel **🩺 Direktversand** prüft es auf Knopfdruck und sagt bei jedem Punkt, was zu tun ist:

<p align="center"><img src="../images/admin-mail-direktversand.png" alt="Direktversand prüfen" width="95%"></p>

| Prüfung | Warum | Was tun |
|---|---|---|
| **Port 25 ausgehend** | verbindet sich mit dem MX von gmail.com und liest die Begrüßung (sendet nichts) | viele Anschlüsse/Clouds sperren Port 25 ausgehend – beim Anbieter freischalten lassen, sonst über einen Upstream senden |
| **Reverse-DNS (PTR)** | die sendende IPv4 (bzw. IPv6) braucht einen PTR, der **vorwärts bestätigt** ist; am besten `mail.<hauptdomain>` | im Kundenmenü des Hosters (rDNS) setzen |
| **HELO-Name** | `mail.<hauptdomain>` muss auf die sendende Adresse zeigen | A/AAAA aus 🧾 DNS-Vorlagen |
| **SPF** je Domain | muss die sendende Adresse erlauben – im Direktbetrieb schreibt die Vorlage `v=spf1 mx ip4:<deine IP> -all` (statt des Upstreams) | SPF aus 🧾 DNS-Vorlagen übernehmen (nur ein SPF je Domain) |
| **DKIM** je Domain | der veröffentlichte Schlüssel muss zum Schlüssel des Servers passen | TXT `n8mail._domainkey.<domain>` |
| **DMARC** je Domain | Gmail verlangt DMARC | TXT `_dmarc.<domain>` |
| **Sperrliste** Spamhaus ZEN | gelistete Adressen werden abgewiesen | bei öffentlichen DNS-Resolvern nicht prüfbar (⚪) – dann von Hand auf check.spamhaus.org |
| **📮 MX-Test** | verbindet sich mit dem Mailserver von **gmail.com, outlook.com, yahoo.com, icloud.com, t-online.de, gmx.net, web.de und posteo.de** (und eigenen Domains) auf Port 25 – wie eine echte Zustellung: Begrüßung, `EHLO mail.<hauptdomain>`, wird STARTTLS angeboten? – und verabschiedet sich, **ohne eine Mail zu senden** | eine Ablehnung wie `554 …` (typisch T-Online ohne passenden PTR) zeigt, was der Anbieter nicht mag; Feld *MX-Test: weitere Domains* für eigene Ziele (wird gemerkt) |

#### Welche Ports braucht der Versand?

**Zwischen Mailservern gibt es nur Port 25** – Gmail, Outlook & Co. nehmen Mails von anderen Servern ausschließlich auf Port 25 an
(mit STARTTLS). Die Ports 465 und 587 sind für **Mailprogramme und Smarthosts** (mit Anmeldung) da; einen „modernen“ Ersatzport für den
Direktversand gibt es nicht. Wenn dein Anbieter Port 25 ausgehend sperrt (bei Heimanschlüssen und vielen Clouds üblich), bleibt:
Port 25 freischalten lassen **oder** auf **🔁 Über den Upstream** umstellen.

| Richtung | Port | wofür |
|---|---|---|
| ausgehend | **25** | 📤 Direktversand an den MX des Empfängers |
| ausgehend | **587** | 🔁 Upstream mit STARTTLS (Standard) |
| ausgehend | **465** | 🔁 Upstream mit TLS von Anfang an |
| ausgehend | **2525** | 🔁 Upstream, Ausweich-Port vieler Relay-Dienste (z. B. SMTP2GO, Mailjet, Brevo), wenn auch 587 gesperrt ist |
| ausgehend | 53 (UDP/TCP), 443 | DNS der Empfänger, Let's Encrypt, Prüfungen |
| eingehend | 25 · 465 · 587 · 993 | Empfang (MX) · Mailprogramme senden (SMTPS, Submission) · Mailprogramme lesen (IMAPS) |

Ist Port 25 gesperrt, prüft **🩺 Direktversand prüfen** zusätzlich, welche der Ports **587, 465 und 2525** ausgehend offen sind, und
schlägt den passenden Upstream vor. Unter **🌐 Netz, Ports & Domains → 🔌 Ports** stehen alle Mail-Ports – ausgehend je nach Versandart.

<p align="center"><img src="../images/admin-ports.png" alt="Ports – E-Mail" width="90%"></p>

Der MX-Test ersetzt den Test von Hand (`telnet gmail-smtp-in.l.google.com 25`) – er läuft **auf dem Server**, gleichzeitig für alle
Domains, und zeigt je Anbieter MX, IP, Begrüßung, EHLO, STARTTLS und Antwortzeit.

Die öffentliche Adresse ermittelt der Server selbst (hinter NAT über `api4.ipify.org`); das Ergebnis bleibt gespeichert, oben im Mailserver
erscheint ein Hinweis, solange etwas fehlt. **Testmail:** im Webmail an deine Gmail-Adresse schreiben, dort *⋮ → Original anzeigen* –
**SPF, DKIM und DMARC müssen PASS** zeigen.

Technik: `relayhost=` leer, `smtp_tls_security_level=may`, `smtp_helo_name=$myhostname`, `smtp_address_preference=ipv4`; bei „Nur IPv4“
zusätzlich `inet_protocols=ipv4` nur für den SMTP-Client (`master.cf`, Empfang bleibt auf IPv4 und IPv6).

### Prüfen mit MXToolbox & Co.

- **„Reverse DNS does not match SMTP Banner“:** der PTR der Server-IP zeigt noch auf den Namen des Hosters. Im Kundenmenü des Hosters
  (Reverse-DNS / rDNS) auf `mail.<hauptdomain>` setzen. N8M-Groupware zeigt den aktuellen Wert unter 📮 Mailserver.
- **„530 Must issue a STARTTLS command first“:** *Port 25: Verschlüsselung Pflicht* ist an – Prüftools ohne STARTTLS werden abgewiesen.
- Die Begrüßung lautet `220 mail.<domain> ESMTP` (ohne Software und Distribution).

## 📬 Postfächer

<p align="center"><img src="../images/admin-postfaecher.png" alt="Postfächer" width="95%"></p>

- Jeder Benutzer → `benutzername@hauptdomain`, dazu `benutzername@weitere-domain` als Alias. Gesperrte Benutzer haben kein
  aktives Postfach, gelöschte Benutzer verschwinden aus der Liste des Mailservers (die Mails bleiben auf der Platte).
- **Passwort = N8M-Passwort.** N8M-Groupware speichert dafür zusätzlich einen SHA512-CRYPT-Hash, den nur Dovecot bekommt.
  Benutzer, die es schon vor dem Mailserver gab, haben ihn noch nicht – er entsteht bei ihrer **nächsten Anmeldung** im Admin-Center (oder wenn ein Admin ein neues
  Passwort setzt). Bis dahin steht *wartet auf Anmeldung*.
- Neue Benutzer, neue Passwörter, Sperren, Umbenennen und Löschen erreichen den Mailserver von selbst (nach 3 Sekunden).
- Benutzernamen, die keine gültige Adresse ergeben, und die Rollennamen postmaster, abuse, hostmaster, dmarc, tls-reports bekommen kein Postfach.

### ✏️ Aliase je Benutzer

<p align="center"><img src="../images/admin-mail-aliase.png" alt="Aliase eines Benutzers" width="70%"></p>

- In der Postfach-Liste öffnet **✏️ Aliase** die Aliase eines Benutzers: Teil vor dem @ eingeben, Mail-Domain wählen, **＋ Hinzufügen**;
  **🗑** löscht. Mails an den Alias landen im Postfach des Benutzers, im Webmail kann er ihn als **Absender** wählen.
- Frei wählbar – geprüft wird: nur Buchstaben, Ziffern und `. _ -`, die Domain muss eine Mail-Domain sein, keine Rollen-Adresse
  (postmaster, abuse, …), keine Adresse eines anderen Postfachs oder Alias, höchstens 50 je Benutzer.
- Die automatischen Aliase (`benutzername@weitere-domain`) bleiben und stehen darunter. Gespeichert in SQLite (`mail_aliases`),
  der Mailserver bekommt sie nach 3 Sekunden; wird der Benutzer gelöscht, gehen seine Aliase mit. API:
  `POST /api/admin/mail/aliases` `{"user_id", "address"}`, `DELETE /api/admin/mail/aliases/<adresse>`.

## 🛡️ DMARC & BIMI

<p align="center"><img src="../images/admin-dmarc.png" alt="DMARC & BIMI" width="95%"></p>

- **DKIM:** je Domain ein RSA-2048-Schlüssel (`/var/lib/rspamd/dkim/<domain>.<selektor>.key`), beim ersten Übernehmen erzeugt und
  behalten. Rspamd signiert jede ausgehende Mail (auch aus dem Webmail); der öffentliche Schlüssel steht in den DNS-Vorlagen.
- **Eingehend** prüft Rspamd SPF, DKIM und DMARC (Ergebnis im Webmail als Abzeichen SPF/DKIM/DMARC).
- **DMARC-Richtlinie** none / quarantine (Standard) / reject, Abgleich relaxed/strict, Berichte an `dmarc@hauptdomain` (oder eigene Adresse).
- **BIMI:** Logo neben deinen Mails in Gmail, Yahoo, Apple Mail … N8M-Groupware **macht automatisch ein Logo** (SVG Tiny PS: Mond,
  Buchstaben, Farbe) oder nimmt ein hochgeladenes SVG und **prüft** es (baseProfile tiny-ps, version 1.2, title, keine Skripte,
  Bilder, Links oder Entities, höchstens 32 KB). Ausgeliefert wird es unter `https://<domain>/.well-known/bimi/<domain>.svg`.
  BIMI braucht DMARC quarantine oder reject; Gmail und Apple zeigen das Logo nur mit VMC/CMC-Zertifikat (Adresse optional eintragen).
- **MTA-STS** (aus / testing / enforce): Richtlinie unter `https://mta-sts.<domain>/.well-known/mta-sts.txt` (der Name kommt mit aufs
  Zertifikat), dazu TLS-RPT-Berichte an `tls-reports@hauptdomain`.

## 🧾 DNS-Vorlagen

<p align="center"><img src="../images/admin-dns.png" alt="DNS-Vorlagen" width="95%"></p>

Je Mail-Domain: A/AAAA von `mail.<domain>` (die öffentlichen Adressen des Servers), MX, SPF (`v=spf1 mx <upstream> -all`), DKIM,
DMARC, BIMI, MTA-STS + TLS-RPT, SRV für Mailprogramme (`_imaps`, `_submissions`, `_submission`, `_imap` = aus), A/AAAA für `autodiscover.<domain>` und
`autoconfig.<domain>` sowie SRV `_autodiscover._tcp` (siehe [ActiveSync & Autodiscover](#-exchange-activesync---autodiscover)) und der PTR-Hinweis.
Jeder Wert mit **📋 Kopieren**, je Domain **📋 Alles kopieren** und **⬇ Zonendatei** (BIND-Format). **🔎 DNS jetzt prüfen** fragt die
Nameserver des Servers: ✓ gesetzt · ≠ weicht ab (Maus drüber zeigt, was eingetragen ist) · fehlt.

## ✉️ Webmail (N8M)

### 🪟 Outlook-Optik

Der Web-Client N8M sieht aus und bedient sich wie Outlook – unter der gewohnten **ADN-FRN-Kopfzeile**:

- **App-Leiste** ganz links: das **N8M-Logo**, darunter **✉️ Mail · 📅 Kalender · 👤 Kontakte** und **✍️ Signaturen**.
- **Menüband „Start“** mit Gruppen wie in Outlook: **Neue E-Mail** · *Löschen* (Löschen, Spam, Verschieben) · *Antworten*
  (Antworten, Allen antworten, Weiterleiten) · *Markierungen* (Gelesen/Ungelesen, Kennzeichnen) · *Postfach* (🔑 Berechtigungen,
  Aktualisieren) – dazu rechts die **Suche**. Was im geöffneten Postfach nicht erlaubt ist, ist ausgegraut.
- **Ordnerbaum**: zuerst das eigene Postfach, darunter jedes **freigegebene Postfach** (👥) und jedes Postfach, das dir jemand freigegeben
  hat (👤) – aufklappbar, mit ungelesenen Nachrichten. Rechtsklick auf ein Postfach: *Neue E-Mail aus diesem Postfach*, *Berechtigungen …*,
  *Kalender freigeben …*.
- **Nachrichtenliste** gruppiert nach **Heute · Gestern · Diese Woche · Letzte Woche · Früher in diesem Monat · Älter**, mit farbigem
  Kürzel des Absenders (beim Darüberfahren wird es zum Auswahlkästchen), Filter **Alle · Ungelesen · ⭐**; Ungelesenes hat einen blauen Rand.
- **Lesebereich** rechts mit Absender-Kürzel, SPF/DKIM/DMARC, Anhängen als Kacheln und ↩ ↩↩ ↪ ⋯. Ist nichts ausgewählt, zeigt er das
  **N8M-Logobanner**.
- Auf dem Handy wird die App-Leiste zur Zeile oben, das Menüband zeigt nur Symbole.

<p align="center"><img src="../images/n8m.png" alt="Lesebereich" width="95%"></p>
<p align="center"><img src="../images/n8m-handy.png" alt="N8M auf dem Handy" width="30%"></p>

### Funktionen

- Ordner (Posteingang, Entwürfe, Gesendet, Spam, Papierkorb) mit ungelesenen Nachrichten, Speicherbalken, Suche, Seiten.
- Lesen als Text oder **HTML in einem abgeschotteten Rahmen** (keine Skripte, keine Formulare, **Bilder aus dem Internet erst auf Knopfdruck**,
  Links öffnen außerhalb), Anhänge herunterladen, SPF/DKIM/DMARC-Ergebnis und Spam-Hinweis.
- Schreiben, Antworten, Allen antworten, Weiterleiten, Anhänge (bis 20 MB), Markieren, gelesen/ungelesen, Spam/kein Spam, Löschen
  (in den Papierkorb, dort endgültig). Gesendetes landet in „Gesendet“, mit DKIM-Signatur – direkt oder über den Upstream.
- Das Webmail meldet sich mit einem eigenen Master-Zugang am Dovecot an – das Passwort des Benutzers wird dafür nie gebraucht oder gespeichert.
- Auf dem Handy: Ordner oben, Liste, Nachricht mit ← Zurück.

<p align="center"><img src="../images/webmail-antworten.png" alt="Antworten" width="62%"> <img src="../images/n8m-handy.png" alt="Webmail auf dem Handy" width="26%"></p>

### ✍️ Schreiben mit dem N8 Editor

<p align="center"><img src="../images/webmail-editor.png" alt="Mail schreiben mit dem N8 Editor" width="90%"></p>

- **Schriftart, Größe, Fett, Kursiv, Unterstrichen, Durchgestrichen, Textfarbe, Hervorheben, linksbündig, zentriert, rechtsbündig,
  Blocksatz**, Listen, Einzug, Zitat, Überschrift, Link, Linie – derselbe Editor wie im Autorensystem des N8-Portals.
- **Bilder** über 🖼️, durch Hineinziehen oder **Einfügen (Strg+V)**; frei **skalierbar** (Anfasser, 5–100 %) und **platzierbar**
  (links/rechts mit Textumfluss, eigene Zeile links/zentriert/rechts, in der Zeile) mit **einstellbarem Abstand zum Text** (0–48 px).
  Sie gehen als eingebettete Bilder (`cid:`) mit – der Empfänger sieht sie ohne „Bilder laden“.
- Gesendet wird `multipart/alternative` mit **Text- und HTML-Teil**, damit jedes Mailprogramm die Mail lesen kann. Der Server säubert
  das HTML vorher (nur Formatierungen, keine Skripte).
- **Von:** die eigene Adresse oder einer der **Aliase**.
- **An/Cc/Bcc** schlagen beim Tippen **Kontakte** vor (Name, Adresse, Rufzeichen; ↑ ↓ Enter).

<p align="center"><img src="../images/webmail-adressvorschlag.png" alt="Adressvorschlag aus den Kontakten" width="70%"></p>

### ✍️ Signaturen auf dem Server

<p align="center"><img src="../images/webmail-signaturen.png" alt="Signaturen verwalten" width="75%"></p>

- **✍️ Signaturen** in der Seitenleiste: beliebig viele (höchstens 20) Signaturen mit Name, formatiert im N8 Editor (auch mit Bild,
  z. B. Logo – höchstens etwa 300 KB). **Standard für neue Mails** und **Standard für Antworten und Weiterleitungen** getrennt wählbar.
- Sie liegen **auf dem Server** (SQLite, `mail_signatures`) – auf jedem Gerät dieselben. Beim Schreiben unten auswählbar, die Signatur
  wird ausgetauscht, ohne den Text anzufassen; bei Antworten steht sie über dem Zitat.
- **Server-Signatur** (Admin-Center → 📮 Mailserver): Vorlage mit Platzhaltern `{name} {username} {address} {domain} {title}`, jedem Benutzer
  angeboten („Mit der Server-Signatur beginnen“). Mit **Server-Signatur unter jede Webmail-Mail setzen** hängt der Server sie an jede
  Mail aus dem Webmail an (z. B. Impressum) – die Benutzer können sie nicht entfernen.

### 🏖️ Automatische Antworten

<p align="center"><img src="../images/webmail-abwesenheit.png" alt="Automatische Antworten im Web-Client N8M" width="60%"></p>

Wie bei Exchange: **der Mailserver antwortet selbst** – auch wenn Outlook, Handy und Web-Client N8M zu sind. Knopf **🏖️ Abwesend** in der
linken Leiste:

| Einstellung | Was passiert |
|---|---|
| **Keine automatischen Antworten senden** | aus |
| **Automatische Antworten senden** | an, bis man sie ausschaltet |
| **Nur in diesem Zeitraum senden** | nur zwischen *Beginn* und *Ende* (Ortszeit des Browsers) – danach von selbst aus |
| **Innerhalb meiner Organisation** | Text für Absender der **eigenen Mail-Domains** |
| **Außerhalb meiner Organisation** | *keine Antwort* · **nur an meine Kontakte** (Adressen aus den eigenen Adressbüchern) · *an alle* – mit eigenem Text |

<p align="center"><img src="../images/webmail-abwesend-leiste.png" alt="Leiste „Automatische Antworten sind an“" width="85%"></p>

- Solange sie an sind, steht über den Ordnern **„Automatische Antworten sind an“** mit **Ausschalten**.
- Jeder Absender bekommt die Antwort **höchstens einmal am Tag**. Keine Antwort auf Spam, Mailinglisten, Mails ohne Absender und
  automatische Mails (`Auto-Submitted`, `Precedence: bulk`) und nur, wenn die eigene Adresse (oder ein Alias) in An/Cc steht.
- **Handy und Outlook (ActiveSync)** zeigen und ändern **dieselbe** Einstellung (Einstellungen → Automatische Antworten / Abwesenheit).
  Kommt der Text als HTML, macht der Server Text daraus.

### 📋 Regeln

<p align="center"><img src="../images/webmail-regeln.png" alt="E-Mail-Regeln im Web-Client N8M" width="60%"></p>

Wie die Regeln in Outlook – nur **führt sie der Mailserver aus**, für jede ankommende Mail, auch ohne offenes Programm. Knopf
**📋 Regeln** in der linken Leiste. Die Regeln laufen **von oben nach unten** (⬆️⬇️ ändert die Reihenfolge); **„Keine weiteren Regeln
verarbeiten“** beendet die Liste für diese Mail.

| Bedingungen (*alle* oder *eine davon*) | Aktionen |
|---|---|
| **Von**, **An**, **Cc**, **An oder Cc** – enthält / enthält nicht / ist / beginnt mit / endet auf | **In Ordner verschieben** (Ordner wird bei Bedarf angelegt) |
| **Betreff** | **In Ordner kopieren** |
| **Kopfzeile** (z. B. `List-Id`, `X-Mailer`) | **Als gelesen markieren**, **Mit Stern markieren** |
| **Nachrichtentext** | **Weiterleiten an** (Kopie bleibt hier), **Umleiten an** (Kopie bleibt nicht) |
| **Größer als … KB** | **Löschen** (Papierkorb), **Endgültig löschen** |

- Ohne Bedingung gilt eine Regel für **jede** Mail. Bis zu **50 Regeln**, je 10 Bedingungen und 6 Aktionen; ausgeschaltete Regeln bleiben
  gespeichert.
- **Spam** wird vorher in den Spam-Ordner gelegt – Regeln und automatische Antworten sehen ihn nicht.
- Höchstens **4 Weiterleitungen/Umleitungen** je Mail.

**Technik:** gespeichert in `mail_oof` und `mail_rules` (Master & Backup gleichen sie ab). Beim Anwenden steht alles in der Vorgabe
(`filters`); `mailctl` prüft jeden Wert noch einmal (nur eigene Postfächer und Adressen, keine Steuerzeichen, gültige Ordner, Adressen und
Kopfzeilen-Namen) und schreibt **ein Sieve-Skript** (`/etc/dovecot/n8mail-spam.sieve`): erst der Spamfilter, dann je Postfach
(`envelope "to"` = Postfach und seine Aliase) die automatische Antwort (`vacation`, `currentdate` für den Zeitraum) und die Regeln.
Kompiliert das Skript nicht (`sievec`), bleibt nur der Spamfilter aktiv und die Meldung steht beim Anwenden. Jede Änderung im Web-Client N8M
oder am Handy wendet die Mail-Konfiguration nach 3 Sekunden von selbst neu an.

### 🖱️ Rechtsklickmenü

- **In der Nachrichtenliste:** Öffnen, Antworten, Allen antworten, Weiterleiten, gelesen/ungelesen, Stern, Verschieben nach …,
  Spam/kein Spam, **Absender zu den Kontakten**, Löschen – auch für mehrere markierte Nachrichten.
- **Im Editor:** Ausschneiden, Kopieren, Einfügen, Formate, Schriftart, Größe, Ausrichtung, Bild (Größe, Lage), Link.
- **Im Kalender und bei Kontakten:** Neuer Termin, Bearbeiten, Mail an die Teilnehmer, Duplizieren, Löschen, Mail schreiben, Einladen.

## 🔑 Freigaben, freigegebene Postfächer und „Senden als“

N8M kennt jetzt ein **Rechtemanagement wie Exchange/Outlook**. Freigeben lassen sich **Postfächer** und **Kalender** – an einzelne
**Benutzer**, an **Gruppen** oder an **alle Benutzer**. Die Rechte mehrerer Freigaben (z. B. persönlich und über eine Gruppe) addieren sich.

### Rechte

| Recht | Postfach | Kalender |
|---|---|---|
| 👁 **Lesen** | Postfach öffnen und Mails lesen (bleiben dabei ungelesen, wenn *Ändern* fehlt) | Termine sehen |
| ✏️ **Ändern** | gelesen/ungelesen, kennzeichnen | Termine anlegen und ändern |
| 🗑 **Löschen** | löschen; zusammen mit *Ändern* auch verschieben und Spam | Termine löschen |
| 📤 **Senden als** | `Von:` ist das Postfach – auch im Mailprogramm (SMTP) | – |
| ✉️ **Senden im Auftrag** | `Von:` ist das Postfach, `Sender:` du – Outlook zeigt „X im Auftrag von Y“ | – |
| 🔑 **Rechte verwalten** | selbst Berechtigungen vergeben | selbst Berechtigungen vergeben |

Wie in Outlook gibt es **Berechtigungsstufen** als Abkürzung: Postfach **Prüfer** (lesen), **Autor** (+ ändern), **Bearbeiter** (+ löschen),
**Vollzugriff** (+ Rechte verwalten); Kalender **Prüfer**, **Bearbeiter**, **Besitzer**. Einzelne Häkchen bleiben möglich (*Benutzerdefiniert*).
Der Besitzer eines Postfachs hat immer alle Rechte. **Admins** verwalten alle Freigaben, bekommen aber **keinen** Zugriff auf fremde Inhalte,
nur weil sie Admin sind.

### 🔑 Eigenes Postfach oder eigenen Kalender freigeben

Im Web-Client N8M **Menüband → 🔑 Berechtigungen** (oder Rechtsklick auf das Postfach → *Berechtigungen …*). Person, Gruppe oder *Alle Benutzer*
wählen, Stufe wählen, **＋ Hinzufügen**. Änderungen gelten sofort; 🗑 entfernt eine Freigabe.

<p align="center"><img src="../images/n8mail-berechtigungen.png" alt="Postfach-Berechtigungen" width="80%"></p>

Wer Zugriff hat, sieht das Postfach im **Ordnerbaum** unter dem eigenen – mit allen Ordnern:

<p align="center"><img src="../images/n8m-team.png" alt="Freigegebenes Postfach im Ordnerbaum" width="95%"></p>

### 👥 Freigegebene (virtuelle) Postfächer

**Admin-Center → ✉️ E-Mail → 👥 Freigegebene Postfächer.** Ein freigegebenes Postfach (z. B. `team@`, `info@`, `qsl@`) ist ein echtes Postfach auf dem
Mailserver – mit Aliasen auf allen Mail-Domains –, aber **ohne eigene Anmeldung**: Dovecot bekommt den Hash eines zufälligen Geheimnisses,
das niemand kennt. Geöffnet wird es nur über N8M-Groupware, mit den vergebenen Rechten. Je Postfach: 🔑 Berechtigungen, 📅 Kalender
freigeben, ✏️ umbenennen, ⏸ ausschalten (dann nimmt der Mailserver keine Mails mehr an und niemand sieht es), 🗑 löschen (die Berechtigungen
verschwinden, die Mails bleiben auf der Platte). Die Adresse darf kein Benutzername, keine Rollenadresse und kein vorhandener Alias sein.

**👪 Gruppen** (gleiche Seite): Namen, Beschreibung, Mitglieder per Häkchen. Eine Freigabe an die Gruppe gilt für alle Mitglieder – wer
dazukommt oder geht, bekommt oder verliert die Rechte sofort.

<p align="center"><img src="../images/admin-freigegeben.png" alt="Freigegebene Postfächer und Gruppen" width="95%"></p>

### 📤 Senden als und Senden im Auftrag von

Im Fenster **Neue E-Mail** zeigt **Von** alle Adressen, die du benutzen darfst: die eigenen, die Aliase, Postfächer mit **Senden als** und
Postfächer mit **Senden im Auftrag** (*Dein Name – im Auftrag von Team …*). Antwortest du in einem freigegebenen Postfach, ist es schon vorgewählt.

<p align="center"><img src="../images/n8mail-senden-als.png" alt="Absender wählen: Senden als und im Auftrag von" width="80%"></p>

- **Senden als**: `Von: Team N8schicht <team@…>` – der Empfänger sieht nur das Postfach. Die Kopie landet wie bei Exchange in
  **„Gesendet“ des freigegebenen Postfachs** (wenn du dort *Ändern* darfst), sonst in deinem.
- **Senden im Auftrag**: `Von: Team N8schicht <team@…>`, `Sender: Dein Name <du@…>` (RFC 5322) – Outlook zeigt „Dein Name im Auftrag von Team“.
- **Mailprogramme**: *Senden als* gilt auch per SMTP (Thunderbird, Outlook, Handy) – Postfix bekommt die Liste in `smtpd_sender_login_maps`,
  ohne das Recht lehnt er den Absender ab (`reject_sender_login_mismatch`).
- Jeder Versand *als* oder *im Auftrag* steht im **Protokoll** (`mail_send_as`, `mail_send_behalf`).

### 📅 Kalender freigeben

Im Kalender: **Menüband → 🔑 Kalender freigeben** (oder Rechtsklick auf einen Kalender links). Links stehen **Meine Kalender** und
**Freigegebene Kalender** mit Farbe und Häkchen – die angehakten Kalender erscheinen übereinander in der Monatsansicht (👁 = nur lesen).
Ein neuer Termin fragt, in welchen Kalender er soll; in einem fremden Kalender ist dessen Besitzer der **Organisator**, Einladungen gehen
**im Auftrag** des Besitzers hinaus.

<p align="center"><img src="../images/n8m-kalender.png" alt="Eigene und freigegebene Kalender" width="95%"></p>
<p align="center"><img src="../images/n8mail-kalender-freigeben.png" alt="Kalender-Berechtigungen" width="80%"></p>

**CalDAV-Programme** (Thunderbird, iPhone, DAVx⁵) sehen freigegebene Kalender auch: unter `https://<domain>/dav/<besitzer>/calendar/`
(Rechtsklick auf den Kalender → *CalDAV-Adresse* kopiert sie) – mit **Lesen** nur lesend, mit **Ändern** auch schreibend. Kontakte bleiben privat.

### ✉️ Alte Adressen: `/mail`, `/webmail`, `/owa`

Lesezeichen aus der Zeit, als die Groupware noch im N8-Portal steckte, funktionieren weiter: `/mail`, `/webmail` und `/owa` leiten auf
`/n8m` weiter. N8M hat ein **eigenes Icon-Set** (Favicon, Apple-Touch-Icon, 192/512 px) und ein **Web-App-Manifest** – auf dem Handy legt
*Zum Home-Bildschirm* „N8M“ als App ab.

### 📂 Ordner wie bei Exchange

<img src="../images/n8m-neuer-ordner.png" alt="Neuer Ordner auf der obersten Ebene" width="30%" align="right">

N8M arbeitet mit Ordnern wie Exchange:

- **Echter Ordnerbaum:** Posteingang, Entwürfe, Gesendet, Papierkorb, Spam – darunter **deine Ordner auf der obersten Ebene**,
  alphabetisch (Umlaute richtig einsortiert). Unterordner stehen eingerückt unter ihrem Ordner, mit ▾/▸ zum Auf- und Zuklappen.
- **＋ Neuer Ordner** unter dem Baum (oder das ＋ neben dem Postfachnamen, oder Rechtsklick aufs Postfach) legt einen Ordner **auf der
  obersten Ebene** an – direkt im Baum tippen, **Enter** speichert, **Esc** bricht ab.
- **Rechtsklick auf einen Ordner:**
  - **Neuer Unterordner** – unter jedem Ordner, auch unter dem Posteingang.
  - **Umbenennen** – direkt im Baum; Unterordner und Mails kommen mit.
  - **Verschieben ›** – auf die *Oberste Ebene* oder unter einen anderen Ordner (mit Pfad wie *Vereine / DARC*).
  - **Alle als gelesen markieren**, **Ordner leeren** (im Papierkorb und Spam endgültig, sonst in den Papierkorb).
  - **Ordner löschen** – wie bei Exchange erst **in den Papierkorb** (mit allem Inhalt); dort gelöscht ist er endgültig weg.
- **Ziehen & Ablegen:** einen Ordner auf einen anderen ziehen macht ihn zum Unterordner, auf den Postfachnamen ziehen holt ihn auf die
  oberste Ebene. **Mails** lassen sich ebenso auf einen Ordner ziehen (mehrere: erst ankreuzen).
- Die Standardordner (Posteingang, Entwürfe, Gesendet, Papierkorb, Spam) lassen sich nicht umbenennen, verschieben oder löschen.
- **Regeln ziehen mit:** Verschiebt oder kopiert eine [Regel](#-regeln) in einen Ordner, der umbenannt oder verschoben wird,
  zeigt sie danach auf den neuen Namen – wie in Outlook. **Handys (ActiveSync)** behalten die Ordner-IDs: Sie sehen einen umbenannten
  Ordner statt eines gelöschten und eines neuen und laden nichts doppelt.
- **Freigegebene Postfächer:** Ordner anlegen mit dem Recht **Ändern**, umbenennen/verschieben mit **Ändern + Löschen**, löschen und
  leeren mit **Löschen**.
- **Mailserver:** Der Dovecot-Namensraum steht ausdrücklich auf `inbox = yes` mit leerem Präfix – Thunderbird, Outlook (IMAP), iPhone,
  ActiveSync und EWS legen Ordner damit ebenfalls auf der obersten Ebene an. Nach dem Update einmal **📮 Mailserver → Anwenden**.
- Erlaubt ist fast jeder Name bis 80 Zeichen; nicht erlaubt sind `.` (das Trennzeichen von Dovecot) sowie `/ \ " * %`.

<p align="center"><img src="../images/n8m-ordner-menue.png" alt="Rechtsklick auf einen Ordner: Neuer Unterordner, Umbenennen, Verschieben" width="80%"></p>

## 🪟 N8M – der Web-Client

<p align="center"><img src="../images/n8m.png" alt="N8M – N8M als Web-Client im Stil von Outlook im Web" width="95%"></p>

**N8M** ist der Web-Client von N8M-Groupware – aufgebaut wie **Outlook im Web (OWA)**: das ganze Fenster gehört der Mail.

**Direkt aufrufen**
- `https://<domain>/n8m` – und aus Gewohnheit auch **`/owa`** (leitet weiter).
- **Eigene Domain:** Unter **🌐 Netz, Ports & Domains → 🔒 Domains & HTTPS** gibt es das Ziel **✉️ N8M Web-Client** – z. B.
  `webmail.example.org` zeigt dann auf `/` gleich N8M. Ohne eigene Zuordnung zeigt jede Domain N8M; Namen, die mit `admin.` oder
  `verwaltung.` beginnen, zeigen das ⚙️ Admin-Center.
- Eigenes **Web-App-Manifest** (`/n8m.webmanifest`): auf dem Handy *Zum Home-Bildschirm* legt „N8M“ als App ab.

**Aufbau wie OWA**
- **Kopfleiste in N8-Blau:** ▦ App-Starter (Mail, Kalender, Kontakte, N8-Portal wenn verbunden, Admin-Center für Admins), **N8M-Logo + „N8M“**, in der Mitte
  die große **Suche** (Taste **/** springt hinein, **Esc** leert sie), rechts 🏖️ automatische Antworten, 🌙/☀️ hell/dunkel,
  ⚙️ Einstellungen, Sprache und dein **Kürzel** mit Konto-Menü (Sicherheit & Anmeldung, Admin-Center, Abmelden).
- Darunter als **helle Karten** auf grauem Grund: schmale **App-Leiste** (✉️ 📅 👤), **Menüband „Start“**, **Ordnerbaum**,
  **Nachrichtenliste** und **Lesebereich** – alles, was der Web-Client N8M kann (Freigaben, Senden als, Regeln, Signaturen, Kalender, Kontakte).
- **Taste N** schreibt eine neue Mail.
- **Hell wie OWA** als Standard, **dunkel** im N8-Nachtlook auf Knopfdruck (merkt sich der Browser).

<p align="center"><img src="../images/n8m-einstellungen.png" alt="Einstellungen in N8M" width="40%"> <img src="../images/n8m-handy.png" alt="N8M auf dem Handy" width="22%"> <img src="../images/n8m-handy-ordner.png" alt="Ordner auf dem Handy" width="22%"></p>

<img src="../images/n8m-anmelden.png" alt="Anmelden bei N8M" width="38%" align="right">

**Anmelden:** Wer nicht angemeldet ist, bekommt das gewohnte Anmeldefenster mit N8M-Logo – Mailadresse oder Benutzername,
Passwort, zweiter Faktor und **Passkeys** wie überall. Läuft die Sitzung ab, erscheint es wieder, ohne dass N8M neu lädt.

**Handy:** ☰ öffnet den Ordnerbaum als Schublade, die Suche bleibt oben.

<p align="center"><img src="../images/n8m-dunkel.png" alt="N8M im dunklen Modus" width="95%"></p>

## 📅 Kalender & 👤 Kontakte

Jedes Postfach hat einen **Kalender** und ein **Adressbuch**. Im Webmail in der App-Leiste links: **✉️ Mail · 📅 Kalender · 👤 Kontakte**.
Die Daten liegen auf dem Server und sind dieselben wie in **Thunderbird, iPhone/iPad/Mac, Android (DAVx⁵) und Outlook**.

### 📅 Kalender

<p align="center"><img src="../images/n8m-kalender.png" alt="Kalender im Webmail" width="95%"></p>

- **Monatsansicht** (‹ Heute ›) mit **Nächste Termine** daneben; ein Klick auf einen Tag zeigt seine Termine, **Doppelklick** oder
  **Rechtsklick → Neuer Termin** legt einen an.
- **Termin:** Titel, ganztägig, von/bis, Ort, **Wiederholen** (täglich, wöchentlich, monatlich, jährlich, optional bis zu einem Datum),
  **Erinnerung** (5 min bis 1 Woche vorher – das Handy/Thunderbird erinnert), **Teilnehmer** (mit Vorschlägen aus den Kontakten), Beschreibung.
- **Einladungen – Outlook-kompatibel:** Mit Teilnehmern und *Einladungen senden* geht an jeden eine Mail mit
  `text/calendar; method=REQUEST` und `invite.ics` (iTIP/iMIP, RFC 5546/6047) – genau wie Outlook es macht. **Outlook, Gmail,
  Apple Mail, Thunderbird** zeigen *Zusagen / Vorläufig / Ablehnen*. Änderungen gehen als neue Einladung (höhere SEQUENCE) hinaus,
  Löschen oder Austragen schickt eine **Absage** (`CANCEL`).
- **Antworten** der Teilnehmer (`REPLY`) zeigt das Webmail als Karte – **📅 Im Kalender zeigen** trägt die Zusage ein; im Termin steht
  je Teilnehmer ✅ ❔ ❌ ⏳.

<p align="center"><img src="../images/webmail-termin.png" alt="Termin mit Teilnehmern" width="58%"> <img src="../images/webmail-kalender-menu.png" alt="Rechtsklick im Kalender" width="38%"></p>

### ✉️ Einladungen empfangen

<p align="center"><img src="../images/webmail-einladung.png" alt="Einladung aus Outlook im Webmail" width="95%"></p>

Eine Einladung (z. B. aus Outlook oder Google Kalender) erscheint über dem Text als Karte mit Titel, Zeit, Ort, Organisator und
**✅ Zusagen · ❔ Vorläufig · ❌ Ablehnen**. Die Antwort geht als `REPLY` an den Organisator, der Termin kommt in deinen Kalender
(bei Ablehnen nicht). Eine **Absage** bietet **🗑️ Aus dem Kalender entfernen**. Einladungen anderer kannst du im Kalender nur ansehen
und löschen – ändern darf sie nur der Organisator.

### 👤 Kontakte

<p align="center"><img src="../images/webmail-kontakte.png" alt="Kontakte im Webmail" width="95%"></p>

- Liste mit Suche (Name, Adresse, **Rufzeichen**, Organisation, Telefon) und Buchstaben, rechts die Karte mit **✉️ Mail schreiben**,
  **📅 Einladen**, ✏️ Bearbeiten, 🗑️.
- Felder: Vorname, Nachname, Anzeigename, mehrere E-Mail-Adressen und Telefonnummern, **Rufzeichen** (vCard `X-CALLSIGN`),
  Organisation, Adresse, Geburtstag, Webseite, Notiz.
- **📥 Importieren** (vCard `.vcf`, auch viele auf einmal – z. B. aus Outlook, Google, Thunderbird) und **📤 Exportieren**.
- **Absender zu den Kontakten:** Rechtsklick auf eine Mail.

### 🔗 Abgleich mit Thunderbird, Handy und Outlook

<p align="center"><img src="../images/webmail-sync.png" alt="Abgleich-Einstellungen" width="70%"></p>

**🔗 Abgleich** zeigt die Adressen. Benutzer: N8M-Benutzername **oder** Mailadresse, Passwort: N8M-Passwort.

| Programm | So geht's |
|---|---|
| **Thunderbird** | Neuer Kalender → Im Netzwerk → `https://<domain>/dav/` – findet Kalender **und** Adressbuch |
| **iPhone / iPad / Mac** | Einstellungen → Kalender → Accounts → Andere → **CalDAV-Account** (und **CardDAV-Account** für Kontakte), Server: deine Domain |
| **Android** | App **DAVx⁵** → „Anmelden mit URL und Benutzername“ → `https://<domain>/dav/` |
| **Outlook** | Einladungen kommen als echte Besprechungsanfragen. Ganzer Kalender beidseitig: Add-in **CalDav Synchronizer**; nur lesen: **ICS-Link** |
| **Google Kalender, Webseite** | **ICS-Link** abonnieren |

- **ICS-Link** (*🔗 Link erzeugen*): geheime Adresse `https://<domain>/dav-feed/<zufall>.ics`, nur lesen. Wer den Link kennt, sieht
  die Termine – **Link erneuern** macht den alten ungültig, **Abschalten** löscht ihn.
- `/.well-known/caldav` und `/.well-known/carddav` leiten auf `/dav/` – Programme finden den Dienst selbst.

> **Und Exchange?** spricht N8M selbst **Exchange ActiveSync** – Handys und Outlook mobil richten das Konto als
> „Exchange“ ein und gleichen Mails, Kalender und Kontakte ohne Zusatz-App ab (siehe unten). MAPI-over-HTTP (das Protokoll von
> Outlook für Windows gegenüber Exchange) gibt es weiterhin nicht; Outlook für Windows bekommt per **Autodiscover** IMAP/SMTP
> eingetragen, Kalender und Kontakte dort weiter über *CalDav Synchronizer* oder den ICS-Link.

## 📱 Exchange ActiveSync & 🔎 Autodiscover

<p align="center"><img src="../images/admin-activesync.png" alt="ActiveSync & Autodiscover im Admin-Bereich" width="95%"></p>

N8M verhält sich für Handys und Mailprogramme jetzt **wie ein Exchange-Server**: Konto „Exchange“ hinzufügen, Adresse und
N8M-Passwort eingeben – den Rest findet das Gerät selbst. Eingeschaltet ist beides ab Werk; abschalten lässt es sich unter
**Admin-Center → ✉️ E-Mail → 📱 ActiveSync & Autodiscover**.

### 🔎 Autodiscover und Autoconfig

| Dienst | Adresse | Wer fragt |
|---|---|---|
| **Autodiscover (POX)** | `https://autodiscover.<domain>/Autodiscover/Autodiscover.xml` | Outlook (IMAP/SMTP), iPhone, Android, Windows Mail (ActiveSync) |
| **Autodiscover v2 (JSON)** | `https://autodiscover.<domain>/autodiscover/autodiscover.json?Email=…&Protocol=ActiveSync` | Outlook mobil, neuere Outlook-Versionen |
| **Autoconfig** | `https://autoconfig.<domain>/mail/config-v1.1.xml` (auch `/.well-known/autoconfig/…`) | Thunderbird, K-9/Thunderbird Android, Evolution |
| **SRV** | `_autodiscover._tcp.<domain>` → `0 0 443 mail.<domain>.` | Outlook, wenn `autodiscover.<domain>` fehlt |

- Antwort **mit Anmeldung** (Basic-Auth innerhalb von TLS): Outlook bekommt IMAP 993 und SMTP 465 mit SSL/TLS, Handys
  (`mobilesync`-Schema) die ActiveSync-Adresse `https://mail.<domain>/Microsoft-Server-ActiveSync`. Ohne gültige Anmeldung gibt es
  nur `401`. Anfragen mit `DOCTYPE`/`ENTITY` werden abgelehnt (kein XXE).
- `autodiscover.<domain>` und `autoconfig.<domain>` kommen **von selbst aufs Zertifikat**, sobald ihr DNS auf diesen Server zeigt
  (bis dahin „⏳ wartet auf DNS“ – das Zertifikat wird nicht blockiert).

<p align="center"><img src="../images/admin-dns-autodiscover.png" alt="DNS-Vorlagen mit Autodiscover-Einträgen" width="95%"></p>

### 🏢 Eigener Exchange-Host

<p align="center"><img src="../images/admin-mail-exchange-host.png" alt="Eigener Exchange-Host exchange.example.org" width="95%"></p>

Wer Exchange unter einem **eigenen Namen** anbieten will (z. B. `exchange.<domain>` statt `mail.<domain>`), trägt unter
**📱 ActiveSync & Autodiscover → Eigener Exchange-Host (Subdomain)** ein:

| Eingabe | ergibt |
|---|---|
| `exchange` | `https://exchange.<domain>/autodiscover/autodiscover.xml` und `https://exchange.<domain>/Microsoft-Server-ActiveSync` – je Mail-Domain |
| `exchange.example.org` | genau dieser Name, für alle Mail-Domains |
| leer | wie bisher `mail.<domain>` |

- Port ist **443** (bzw. der HTTPS-Port von N8M-Groupware). Autodiscover antwortet auf **jedem** Namen von N8M-Groupware, also auch dort.
- In den **🧾 DNS-Vorlagen** stehen die A/AAAA-Einträge des Exchange-Hosts; der SRV-Eintrag `_autodiscover._tcp.<domain>` zeigt auf ihn.
- Der Name kommt **von selbst aufs Zertifikat**, sobald sein DNS hierher zeigt. Bis dahin bekommen die Geräte weiter `mail.<domain>`
  (unter *Adressen* steht dann „⏳ wartet auf DNS“).
- Autodiscover (POX und v2), das iPhone-Profil und die Adressliste nennen den Exchange-Host. **IMAP und SMTP bleiben auf `mail.<domain>`.**
- Die Einstellung wird mit **Master & Backup** abgeglichen.

### 📱 Exchange ActiveSync

Adresse: `https://mail.<domain>/Microsoft-Server-ActiveSync` · Benutzer: Mailadresse (auch eine Adresse der weiteren Mail-Domains oder
ein eigener Alias, auch `DOMÄNE\name`) **oder** N8M-Benutzername ·
Passwort: N8M-Passwort. Protokollversionen **12.1, 14.0, 14.1** (alles, was iOS, Android, Samsung, Nine, Outlook mobil und
Windows Mail sprechen).

| Bereich | Was geht |
|---|---|
| ✉️ **Mail** | Alle IMAP-Ordner (Posteingang, Entwürfe, Gesendet, Spam, Papierkorb, eigene Ordner), neue Mails per **Push** (Ping, lange gehaltene Verbindung), gelesen/ungelesen, Fähnchen, löschen, verschieben, Anhänge, Ordner anlegen/umbenennen/löschen, Suche im Postfach |
| 📤 **Senden** | Neue Mail, Antworten und Weiterleiten (SmartReply/SmartForward mit Zitat und Anhängen des Originals), Kopie in „Gesendet“ |
| 📅 **Kalender** | Beidseitig mit dem N8-Kalender (CalDAV): Termine, ganztägige Termine, Serien (auch gelöschte Einzeltermine), Erinnerungen, Teilnehmer; **Einladungen annehmen/ablehnen** direkt im Handy |
| 👤 **Kontakte** | Beidseitig mit dem N8-Adressbuch (CardDAV): Namen, Telefon, Mail, Adressen, Firma, Geburtstag, Notizen. Felder, die das Handy nicht kennt, bleiben erhalten |
| 🔎 **Adressbuch** | Suche in der Benutzerliste des Servers (GAL) und Auflösen von Empfängern |
| 🏖️ **Automatische Antworten** | Lesen und Setzen: an/aus/Zeitraum, intern, extern bekannt/unbekannt – dieselbe Einstellung wie im Web-Client N8M |

### 🔐 Sicherheit

- **Nur HTTPS** mit dem Let's-Encrypt-Zertifikat von N8M-Groupware. Anmeldung wie bei CalDAV: **10 Fehlversuche je IP in 15 Minuten**,
  danach Sperre.
- **Richtlinie (Provision):** Jedes Gerät muss zuerst die Richtlinie abholen (Bildschirmsperre empfohlen, verschlüsselter Speicher
  bevorzugt); ohne gültigen Richtlinienschlüssel antwortet der Server mit `449`/Status 142 bzw. 144.
- **Senden:** nur mit der eigenen Adresse, den Aliasen oder einem Postfach mit *Senden als* – eine fremde `From:`-Adresse wird
  auf die eigene umgeschrieben, `Bcc:` aus der Kopfzeile entfernt. Höchstens **200 Empfänger pro Stunde** (gemeinsam mit dem Webmail),
  DKIM-Signatur wie im Webmail.
- **Geräte sperren und entfernen:** Admin-Center → 📱 ActiveSync & Autodiscover → *Geräte* (alle Benutzer) und im Web-Client N8M **📱 Geräte**
  (nur die eigenen). Ein gesperrtes Gerät bekommt `403`, ein entferntes muss sich neu einrichten. Wird ein Benutzer gelöscht,
  verschwinden auch seine Geräte.

### 📱 Im Web-Client N8M: Handy & Outlook

<p align="center"><img src="../images/n8m-geraete.png" alt="Dialog Handy & Outlook im Web-Client N8M" width="85%"></p>

Der Knopf **📱 Geräte** in der linken Leiste zeigt die Zugangsdaten, kurze Anleitungen je Gerät und die eigenen Geräte (entfernen
mit 🗑). Für **iPhone/iPad/Mac** gibt es fertige **Profile** zum Herunterladen (`.mobileconfig`, ohne Passwort – das fragt das Gerät):

- **iPhone-Profil (ActiveSync)** – Mail, Kalender und Kontakte als Exchange-Konto.
- **iPhone-Profil (IMAP + CalDAV)** – klassisch: IMAP/SMTP, CalDAV und CardDAV.

### Grenzen

- **Freigegebene Postfächer** erscheinen noch nicht als eigene Ordner im Handy; *Senden als* geht.
- **Geänderte Einzeltermine einer Serie**, die das Handy schickt, werden nicht übernommen (gelöschte schon).
- **Fernlöschen** (Remote Wipe) gibt es nicht – *Sperren* trennt das Gerät sofort.

## 🧭 Exchange Web Services – EWS

<p align="center"><img src="../images/admin-mail-ews.png" alt="EWS im Admin-Bereich: Schalter und Adresse" width="95%"></p>

Manche Mailprogramme richten ein Exchange-Konto nicht über ActiveSync ein, sondern über **EWS** (Exchange Web Services) – z. B.
**MailCraft**, **Outlook für Mac** im Exchange-Modus oder Thunderbird mit EWS-Erweiterung. Das Programm meldete bisher
„Exchange answered HTTP 404“. antwortet N8M auch dort:

| | |
|---|---|
| **Adresse** | `https://mail.<domain>/EWS/Exchange.asmx` (bzw. der eigene Exchange-Host, z. B. `https://exchange.<domain>/EWS/Exchange.asmx`). Die Adresse antwortet auf **jedem** Namen von N8M-Groupware, also auch unter `https://autodiscover.<domain>/EWS/Exchange.asmx` – Groß-/Kleinschreibung egal |
| **Benutzer** | Mailadresse (oder Alias, weitere Mail-Domain, `DOMÄNE\name`) oder N8M-Benutzername |
| **Passwort** | N8M-Passwort (Basic-Auth innerhalb von TLS; gleiche Sperre wie ActiveSync: 10 Fehlversuche je IP in 15 Minuten) |
| **Version** | meldet sich als Exchange 2013 SP1 – das verstehen alle EWS-Programme |

Das Programm **findet die Adresse auch selbst**: Autodiscover v2 (`…/autodiscover.json?Protocol=EWS`) und das SOAP-Autodiscover
(`/autodiscover/autodiscover.svc`, *GetUserSettings*) nennen `ExternalEwsUrl`/`InternalEwsUrl`.

| Bereich | Was geht |
|---|---|
| 📁 **Ordner** | Alle IMAP-Ordner mit Anzahl und Ungelesenen (Posteingang, Entwürfe, Gesendet, Spam, Papierkorb, eigene Ordner), Ordner anlegen, umbenennen, löschen, leeren; Abgleich der Ordnerliste (*SyncFolderHierarchy*) |
| ✉️ **Mails** | Liste seitenweise (neueste zuerst), Suche, nur Ungelesene, Mail als MIME, Text oder HTML, Anhänge laden; Abgleich (*SyncFolderItems*: neu, gelöscht, gelesen/ungelesen, Fähnchen); gelesen/ungelesen, Fähnchen, verschieben, kopieren, löschen (in den Papierkorb oder endgültig), *alles als gelesen markieren* |
| 📤 **Senden & Entwürfe** | Senden mit oder ohne Kopie in „Gesendet“, Entwürfe speichern, ändern (Betreff, Text, Empfänger), Anhänge hinzufügen und entfernen, Entwurf senden |
| 🏖️ **Automatische Antworten** | Lesen und Setzen (an/aus/Zeitraum, intern, extern: niemand/nur Kontakte/alle) – dieselbe Einstellung wie im Web-Client N8M und über ActiveSync |
| 📋 **Regeln** | Lesen, anlegen, ändern, löschen (*Get/UpdateInboxRules*) – dieselben Regeln wie im Web-Client N8M, ausgeführt vom Mailserver |
| 🔔 **Neue Mails** | Pull-Abos (*Subscribe/GetEvents*): das Programm fragt nach, welche Ordner sich geändert haben |
| 🔎 **Namen** | Empfänger auflösen aus der Benutzerliste des Servers |

**Regeln über EWS:** Bedingungen *Betreff/Text/Absender/Empfänger enthält*, *von Adresse*, *gesendet an*, *größer als*;
Aktionen *verschieben*, *kopieren*, *als gelesen markieren*, *löschen*, *endgültig löschen*, *weiterleiten*, *umleiten*,
*keine weiteren Regeln*. Regeln aus dem Web-Client N8M, die EWS nicht abbilden kann (z. B. *Kopfzeile*, *beginnt mit*, *Stern setzen*),
erscheinen im Programm als **„nicht unterstützt“** (nur lesbar) – im Web-Client N8M bleiben sie voll bearbeitbar. Eine EWS-Regel, die
N8M nicht ausführen kann (z. B. Ausnahmen, *hat Anhang*), wird mit einer klaren Fehlermeldung abgelehnt statt still verändert.

**Grenzen:** Kalender und Kontakte gibt es über **ActiveSync** und **CalDAV/CardDAV**, nicht über EWS. Push per Streaming
(*GetStreamingEvents*) und Fremdpostfächer (*Impersonation*) gibt es nicht – das Programm fragt dann regelmäßig nach.
Abschalten: **Admin-Center → ✉️ E-Mail → 📱 ActiveSync & Autodiscover → Exchange Web Services (EWS)**. Die Einstellung wird mit
Master & Backup abgeglichen; der Sync-Stand der Programme (`ews_state`) bleibt – wie bei ActiveSync – auf dem jeweiligen Server.

<p align="center"><img src="../images/webmail-geraete-ews.png" alt="Web-Client N8M: Handy & Outlook mit EWS-Adresse" width="80%"></p>

Im Web-Client N8M zeigt **📱 Geräte** die EWS-Adresse des eigenen Postfachs.

## 🔐 OAuth, App-Passwörter und 2FA für Mailprogramme

Der Web-Client N8M meldet sich wie N8M-Groupware an – mit **2FA** und **Passkeys** (siehe [Sicherheit](sicherheit.md)). Für Mailprogramme
(IMAP, SMTP, ActiveSync, EWS, CalDAV/CardDAV, Autodiscover) gibt es drei Wege, die nebeneinander gelten:

| Weg | Wofür | Anmeldung |
|---|---|---|
| **Passwort** | wie bisher | Mailadresse (oder Alias, Benutzername) + N8M-Passwort |
| **🔑 App-Passwort** | Programme ohne OAuth, Handys, Drucker/Scanner | Mailadresse + `abcd-efgh-ijkl-mnop` |
| **🔐 OAuth 2.0** | Programme und Werkzeuge mit OAuth | XOAUTH2 / OAUTHBEARER bei IMAP und SMTP, `Authorization: Bearer` bei ActiveSync, EWS, DAV |

<img src="../images/sicherheit-app-passwort.png" alt="Neues App-Passwort" width="40%" align="right">

### 🔑 App-Passwörter

Unter **🛡️ Sicherheit & Anmeldung → App-Passwörter** mit einem Namen anlegen („Handy“, „Thunderbird“). Das Passwort wird **nur einmal**
angezeigt, gespeichert werden SHA-256 (für ActiveSync/EWS/DAV) und ein SHA512-CRYPT-Hash für Dovecot. Bis zu **10** je Benutzer, jedes
einzeln löschbar; die Liste zeigt, wann und mit welchem Protokoll es zuletzt benutzt wurde.

**🔒 Passwort für Mailprogramme sperren:** Ist 2FA an, lässt sich das N8M-Passwort für Mailprogramme abschalten. Dann gehen
dort nur noch App-Passwörter und OAuth – ein gestohlenes Passwort reicht nicht mehr für das Postfach. Dovecot bekommt dafür einen
unbrauchbaren Hash, ActiveSync/EWS/DAV lehnen das Passwort ab.

<br clear="right">

### 🔐 OAuth 2.0 (XOAUTH2 / OAUTHBEARER)

N8M ist ein eigener OAuth-2.0-Server (gleicher Aufbau wie der MCP-Zugang für Claude):

| | Adresse |
|---|---|
| Metadaten | `https://www.example.org/.well-known/oauth-authorization-server/oauth/mail` |
| Aussteller (`issuer`) | `https://www.example.org/oauth/mail` |
| Anmeldung | `/oauth/mail/authorize` |
| Token | `/oauth/mail/token` |
| Widerruf | `/oauth/mail/revoke` |
| Client registrieren (DCR) | `/oauth/mail/register` |
| Fester öffentlicher Client | `client_id=n8mail` |
| Scope | `mail` |

- **Authorization Code + PKCE (S256, Pflicht)**. Erlaubte Rücksprung-Adressen: Loopback (`http://127.0.0.1:<port>/…`, `http://localhost:…`),
  eigene App-Schemata mit Punkt (`org.example.mail:/…`) und `https://`.
- **Access-Token** (`n8mat_…`) gilt 1 Stunde, **Refresh-Token** (`n8mrt_…`) so lange wie die Freigabe (30, 90 oder 365 Tage) und wird bei jeder
  Verwendung erneuert. Wird ein altes Refresh-Token noch einmal benutzt, endet die ganze Verbindung (Diebstahlschutz).
- Die **Zustimmungsseite** zeigt Programm, Rücksprung-Adresse und Laufzeit. Wer nicht angemeldet ist, meldet sich dort an – mit Passwort
  und 2FA-Code oder direkt mit **🔑 Passkey**.

<p align="center"><img src="../images/oauth-anmelden.png" alt="OAuth-Anmeldung für ein Mailprogramm" width="45%"> <img src="../images/oauth-zustimmung.png" alt="OAuth-Zustimmung" width="45%"></p>

- Jede Verbindung steht unter **🛡️ Sicherheit & Anmeldung → OAuth-Verbindungen** (zuletzt benutzt, Protokoll) und lässt sich dort beenden.
  Dort stehen auch die Einstellungen für das Mailprogramm (Server, Ports, Mechanismus).

<p align="center"><img src="../images/sicherheit-an-ganz.png" alt="Sicherheit & Anmeldung komplett" width="70%"></p>

**Getestet:** Dovecot 2.3.21 mit dieser Konfiguration – IMAP-Anmeldung mit App-Passwort, `XOAUTH2` und `OAUTHBEARER`
funktioniert, ein ungültiges Token und das Token eines anderen Benutzers werden abgelehnt. kann ein Autorisierungscode oder
Refresh-Token auch bei zwei gleichzeitigen Anfragen nur **einmal** eingelöst werden, und jede neue OAuth-Verbindung und jedes neue
App-Passwort meldet eine [Sicherheits-Mail](sicherheit.md#-sicherheits-mails).

**Mailserver:** Dovecot prüft OAuth-Tokens über eine **Introspection-Adresse nur auf 127.0.0.1** (`FRNADN_MAILAUTH_PORT`, Standard
`8024`, Pfad `/introspect`) – nie von außen erreichbar. Postfix nutzt die Dovecot-Anmeldung und kann damit XOAUTH2/OAUTHBEARER beim Senden.
`mailctl` schreibt dafür:

- `auth_mechanisms = plain login xoauth2 oauthbearer`
- Dovecot 2.4: einen `oauth2 { … }`-Block mit `introspection_mode = post`; Dovecot 2.3: eine `passdb { driver = oauth2 }` mit
  `/etc/dovecot/n8mail-oauth2.conf.ext`
- App-Passwörter als eigene passdb-Dateien `/etc/dovecot/n8mail-app-1` … `-10` (eine je Position, Rechte 640)

Abschaltbar unter Admin-Center → ✉️ E-Mail → *OAuth für Mailprogramme (XOAUTH2 / OAUTHBEARER)* (Standard: an). App-Passwörter und 2FA
bleiben davon unberührt.

> **Hinweis:** Thunderbird, Apple Mail und Outlook kennen OAuth nur für fest eingebaute Anbieter (Google, Microsoft …). Für sie ist
> das **App-Passwort** der Weg. OAuth ist für eigene Programme, Skripte und Werkzeuge gedacht, die einen OAuth-Server frei einstellen lassen.

## 📱 Mailprogramme

| | Server | Port | Sicherheit |
|---|---|---|---|
| Eingang (IMAP) | `mail.<domain>` | 993 | SSL/TLS |
| Ausgang (SMTP) | `mail.<domain>` | 465 | SSL/TLS |
| oder | `mail.<domain>` | 587 | STARTTLS |

Benutzername: die E-Mail-Adresse – auch jede weitere eigene Adresse (zweite Mail-Domain, eigener Alias) – oder nur der
N8M-Benutzername, Passwort: das N8M-Passwort oder ein **App-Passwort**. Dank der SRV-Einträge finden
Thunderbird & Co. die Einstellungen von selbst.

## Technik

- N8M-Groupware schreibt nie selbst in Systemdateien. Es schreibt eine **Vorgabe** (`<daten>/mail/spec.json`, 600) und ruft den
  Root-Helfer **`n8m/mailctl.py`** über feste sudo-Regeln auf (`status`, `apply`, `certs`, `install`, `disable`, `standby` und `wake` – angelegt von
  *System → Berechtigungen & sudo → Korrigieren*). `mailctl` prüft jeden Wert der Vorgabe mit strengen Mustern, bevor er in eine
  Konfigurationsdatei kommt.
- **Übernehmen** sichert vorher jede Datei (`/etc/n8mail/backups/`, die letzten 10, dazu `original` = vor N8M), schreibt Postfix
  (`postconf`, Tabellen unter `/etc/postfix/n8mail/`), Dovecot (`conf.d/99-n8mail.conf`, `n8mail-users`, `n8mail-master`, Sieve) und
  Rspamd (`local.d/`), prüft mit `postfix check`, `doveconf -n` und `rspamadm configtest` und **stellt bei einem Fehler alles wieder her**.
- **Dovecot 2.3** (Debian 12, Ubuntu 24.04) und **2.4** (Debian 13) werden erkannt und bekommen jeweils die passende Konfiguration.
  Getestet mit Postfix 3.8/3.10, Dovecot 2.3.21/2.4.1, Rspamd 3.8/3.12.
- Postfächer: Maildir unter `/var/mail/n8mail/<domain>/<name>/`, Systembenutzer `n8vmail`.
- Zertifikat: das Let's-Encrypt-Zertifikat von N8M-Groupware (mit allen Mail-Namen) wird nach `/etc/n8mail/ssl/` kopiert – nach jeder
  Erneuerung automatisch, Postfix und Dovecot laden neu.
- **Keep-Alive** prüft SMTP 25, IMAPS 993 und den Rspamd-Milter, **🧩 Dienste** zeigt Postfix, Dovecot und Rspamd, sobald N8M eingerichtet ist.
- Master & Backup: Benutzer mit Postfach-Passwort, Aliase, Signaturen, freigegebene Postfächer, Gruppen, Rechte,
  Kalender & Kontakte und die Mail-Richtlinien gehen zum Backup. Je Server bleiben: Mailserver an/aus, Mail-Domains, Versandweg und
  Relay-Zugang, eingehendes TLS, DKIM-Schlüssel – und die Postfachinhalte selbst (Maildir).
- **Kalender & Kontakte**: [Radicale](https://radicale.org) (reines Python, `pip install radicale`) läuft **im Prozess von
  N8M-Groupware** als WSGI-Anwendung unter `/dav/` – kein eigener Dienst, kein eigener Port. N8M-Groupware prüft die Anmeldung
  (Benutzername oder Mailadresse + N8M-Passwort, 10 Fehlversuche je IP in 15 min), Radicale vertraut dem übergebenen Namen
  (`http_x_remote_user`) und lässt jeden nur an die eigenen Sammlungen (`owner_only`). Daten: `<daten>/dav/` (700, im 💾 Backup).
  Abschaltbar unter Admin-Center → 📮 Mailserver → *Kalender und Kontakte (CalDAV/CardDAV)*. Modul `n8m/dav.py`, API
  `/api/mail/contacts`, `/api/mail/calendar`, `/api/mail/invite`, `/api/mail/dav`.
- **Freigaben**: Modul `n8m/mailshare.py`, Tabellen `mail_shared` (freigegebene Postfächer), `mail_groups`/`mail_group_members`
  und `mail_perms` (`kind` box/cal, `target` `u:<id>`/`s:<id>`, `grantee` `u:<id>`/`g:<id>`/`*`, `rights`). Der Web-Client N8M öffnet fremde
  Postfächer wie das eigene über den Dovecot-Master-Zugang – erst nachdem N8M-Groupware das Recht geprüft hat. Freigegebene Postfächer
  stehen in `spec.json` unter `mailboxes` (Hash eines Zufallsgeheimnisses), *Senden als* unter `senders` (mehrere Logins je Adresse,
  kommagetrennt in `smtpd_sender_login_maps`). Radicale nutzt statt `owner_only` den Rechte-Baustein `n8m/davrights.py`
  (eigene Sammlungen wie bisher, fremde Kalender nach `mail_perms`). API: `/api/mail/shares`, `/api/mail/folders`, `/api/mail/calendars`,
  `?box=` bei `/api/mail/list|msg|html|att`, `box` bei `/api/mail/act`, `?cal=`/`cal` beim Kalender, Admin `/api/admin/mail/shared`,
  `/api/admin/mail/groups`. Die gleichen Funktionen (`boxes_for`, `box_rights`, `cal_rights`, `send_options`) stehen auch für ActiveSync bereit.
- **ActiveSync & Autodiscover**: Module `n8m/wbxml.py` (WBXML-Kodierung, Codepages 0–24 nach MS-ASWBXML), `n8m/eas.py`
  (Befehle Provision, FolderSync/-Create/-Update/-Delete, Sync, GetItemEstimate, Ping, ItemOperations, GetAttachment, MoveItems,
  SendMail, SmartReply, SmartForward, MeetingResponse, Search, ResolveRecipients, Settings), `n8m/eas_tz.py` (TIME_ZONE_INFORMATION)
  und `n8m/autodiscover.py` (POX, JSON v2, Autoconfig, `.mobileconfig`). Mail läuft über IMAP mit dem Webmail-Master-Zugang
  (Änderungen per `HIGHESTMODSEQ`/Fingerabdruck erkannt), Kalender und Kontakte über Radicale im Prozess; geänderte Termine und
  Kontakte werden **zeilenweise zusammengeführt**, damit fremde Felder bleiben. Tabellen `eas_devices` (Gerät, Benutzer,
  Richtlinienschlüssel, gesperrt) und `eas_state` (Sync-Schlüssel und Stände je Ordner, der vorige bleibt für Wiederholungen).
  Einstellungen `mail.autodiscover`, `mail.activesync`, `mail.timezone`. API: `/api/mail/devices`, `/api/mail/mobileconfig?type=eas|imap`,
  Admin `/api/admin/mail/devices`.
- **EWS**: Modul `n8m/ews.py` (SOAP über `xml.etree`, ohne DTD) – nutzt `eas.Engine` für Ordner, IMAP und Versand, also
  dieselben Ordner-IDs, Absenderprüfung und Grenzen wie ActiveSync. Item-IDs sind `base64("<ordner-id>:<uid>")`, Anhang-IDs
  `base64("<ordner-id>:<uid>:<teil>")`. Tabelle `ews_state` (Sync-Stände je Ordner, `__h` = Ordnerliste, `__sub` = Abos; die letzten
  10 je Ordner, 60 Tage). Route `/EWS/Exchange.asmx` (jede Schreibweise), `/autodiscover/autodiscover.svc`; Einstellung `mail.ews`.

<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
