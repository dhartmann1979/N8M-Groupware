<!-- n8logo -->
<p align="center"><img src="../images/n8logos/groupware-logo.png" alt="N8M-Groupware" width="340"></p>
<!-- /n8logo -->

# 📰 Zusammenarbeit mit dem N8-Portal

[← Übersicht](../../README.md) · [Installation](installation.md) · [Admin-Center](admin-center.md) · [Handbuch](handbuch.md) · [Umzug aus dem Portal](umzug.md) · [Sicherheit](sicherheit.md) · [Betrieb](betrieb.md)

N8M-Groupware läuft für sich allein – das N8-Portal (ADN-FRN-Server) ist **keine Voraussetzung**. Wer eins hat, verbindet beide
wie alle N8-Systeme: Live-Box auf der Portal-Seite, 🆘 Notzugang, News-Ticker sowie Impressum und Datenschutz aus einer Hand.

## 🧩 Live-Box auf der Portal-Seite

<p align="center"><img src="../images/admin-portal.png" alt="N8-Portal im Admin-Center" width="90%"></p>

Die Box zeigt öffentlich nur Zahlen: Zustand des Mailservers, Anzahl Postfächer, freigegebene Postfächer und angemeldete Geräte –
keine Namen, keine Adressen.

1. **Im Portal** (ab 2.80): **📰 Portal → 🧩 Widgets → ＋ ✉️ N8M-Groupware**, die Adresse dieses Servers eintragen
   (z. B. `https://mail.example.org`) und mit **🎲 Neuer Schlüssel** einen Sync-Schlüssel erzeugen und kopieren.
2. **Hier**: Admin-Center → **📰 N8-Portal** → **Dem N8-Portal antworten** an, denselben Schlüssel bei **Sync-Schlüssel** einfügen,
   **Speichern**.
3. Im Portal **💾 Speichern** – es fragt sofort an und zeigt, ob es klappt.

Der Schlüssel reist nie mit: Portal und Groupware verschlüsseln und signieren damit jede Anfrage und jede Antwort (wie Master und
Backup). Anfragen ohne gültige Signatur, ältere als 5 Minuten oder größer als 64 KB werden abgewiesen. Ändert sich etwas, schickt
N8M-Groupware die neuen Zahlen von selbst (Push), sonst fragt das Portal regelmäßig.

Mit derselben Anfrage kommen die **Links des N8-Netzes** mit. Daraus nimmt N8M die Adresse des Portals für den Eintrag
**📰 N8-Portal** im App-Menü (ohne Live-Box: die Quelle von Impressum und Datenschutz, solange sie das Portal ist).

### Portal leitet auf die Groupware

Läuft die Groupware nach einem [Umzug](umzug.md) auf eigenem Server, im Portal unter **✉️ E-Mail → 📮 Mailserver → ✉️ N8M-Groupware
auf eigenem Server** ihre Adresse eintragen. Dann führen `/mail`, `/n8m`, `/owa`, `/webmail` und der Knopf **✉️ Mail** des Portals hierher.
Umgekehrt zeigt N8M im App-Menü (Waffel) den Eintrag **📰 N8-Portal** (siehe oben).

## 🆘 Notzugang

<p align="center"><img src="../images/admin-notzugang.png" alt="Notzugang" width="90%"></p>

Das N8-Portal legt **einen** Notzugang für alle N8-Systeme fest und verteilt nur seinen **Hash** – verschlüsselt und signiert mit
dem Sync-Schlüssel über die Live-Box-Verbindung. Damit kommt ein Admin ins Admin-Center, auch wenn alle eigenen Konten gesperrt oder
vergessen sind.

- **Vom Portal annehmen** (Admin-Center → **🆘 Notzugang**) schaltet es ein oder aus.
- Das Notzugang-Konto hat **kein Postfach** und **keinen zweiten Faktor**; jede Anmeldung steht unter *Letzte Ereignisse* und im Protokoll.
- Nach mehreren falschen Passwörtern wird es zeitweise **gesperrt** (*Gesperrt bis*). Widerruft das Portal den Zugang, endet er hier
  mit der nächsten Anfrage.
- Ohne Verbindung zum Portal gibt es keinen Notzugang – dann hilft auf dem Server `sudo n8m reset-password NAME`.

## ⚖️ Impressum & Datenschutz

<p align="center"><img src="../images/admin-impressum.png" alt="Impressum und Datenschutz" width="90%"></p>

Wie alle N8-Systeme übernimmt N8M-Groupware Impressum und Datenschutzerklärung **standardmäßig vom N8-Portal** (stündlich; ohne
Änderung antwortet das Portal nur mit „nicht geändert“). Unter Admin-Center → **⚖️ Impressum & Datenschutz** lässt sich die Quelle
ändern oder ein eigener Text eintragen. Die Links stehen unten auf der Anmeldeseite und im Web-Client.

## 📰 News-Ticker

Aus derselben Quelle holt N8M-Groupware die Schlagzeilen des Portals (`/api/portal/ticker`) und zeigt sie als schmalen Ticker im
Admin-Center – ein Klick öffnet die News im Portal.

---
Weiter: [🚚 Umzug aus dem Portal](umzug.md) · [🩺 Betrieb](betrieb.md)
<!-- n8family -->
---
<p align="center"><sub>Teil der <b>N8schicht</b>-Familie</sub><br>
<a href="https://github.com/dhartmann1979/adn-frn-server"><img src="../images/n8logos/frn-mini.svg" width="34" alt="N8-Portal (ADN-FRN-Server)" title="N8-Portal (ADN-FRN-Server)"></a> <a href="https://github.com/dhartmann1979/n8m-groupware"><img src="../images/n8logos/groupware-mini.svg" width="34" alt="N8M-Groupware" title="N8M-Groupware"></a> <a href="https://github.com/dhartmann1979/HBlink4-FreeRadioID"><img src="../images/n8logos/hblink4-mini.svg" width="34" alt="HBlink4 DMR" title="HBlink4 DMR"></a> <a href="https://github.com/dhartmann1979/N8Crosslink"><img src="../images/n8logos/crosslink-mini.svg" width="34" alt="N8 Crosslink" title="N8 Crosslink"></a> <a href="https://github.com/dhartmann1979/N8-HotSpot"><img src="../images/n8logos/hotspot-mini.svg" width="34" alt="N8 Hotspot" title="N8 Hotspot"></a> <a href="https://github.com/dhartmann1979/N8-Gateway"><img src="../images/n8logos/gateway-mini.svg" width="34" alt="N8 Gateway" title="N8 Gateway"></a> <a href="https://github.com/dhartmann1979/N8-Client"><img src="../images/n8logos/client-mini.svg" width="34" alt="N8 Client" title="N8 Client"></a>
</p>
<!-- /n8family -->
