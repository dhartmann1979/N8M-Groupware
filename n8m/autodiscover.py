"""🔎 Autodiscover for N8 Mail – mail programs and phones set the account up from the address and the password alone.

* **Exchange Autodiscover (POX)** – ``https://autodiscover.<domain>/autodiscover/autodiscover.xml`` (and the same path on every
  host of the dashboard). Two answers, chosen by the AcceptableResponseSchema of the request:
  *outlook* (2006a) → IMAP 993 / SMTP 465 settings, *mobilesync* (2006) → the ActiveSync address. Needs Basic auth, like Exchange.
* **Autodiscover v2 (JSON)** – ``/autodiscover/autodiscover.json/v1.0/<address>?Protocol=ActiveSync|AutodiscoverV1`` – what
  Outlook (new, mobile) asks first; it gives only public addresses, so it needs no login.
* **Mozilla Autoconfig** – ``https://autoconfig.<domain>/mail/config-v1.1.xml`` and ``/.well-known/autoconfig/mail/config-v1.1.xml``
  for Thunderbird, Evolution, K-9/Thunderbird for Android, KMail …
* **Apple profile** – a ``.mobileconfig`` with the ActiveSync account (or IMAP/SMTP) for iPhone, iPad and Mac, made in the webmail.
"""
from __future__ import annotations

import re
import time
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Dict, Optional, Tuple
from xml.sax.saxutils import escape

NS_REQ_OUTLOOK = "http://schemas.microsoft.com/exchange/autodiscover/outlook/requestschema/2006"
NS_REQ_MOBILE = "http://schemas.microsoft.com/exchange/autodiscover/mobilesync/requestschema/2006"
NS_RESP = "http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006"
OUTLOOK = "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"
MOBILE = "http://schemas.microsoft.com/exchange/autodiscover/mobilesync/responseschema/2006"
EMAIL_RE = re.compile(r"^[^@\s<>\"(),;:]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")


def parse_request(body: bytes) -> Tuple[str, str]:
    """(e-mail address, wanted schema) of a POX request – schema '' when it cannot be read."""
    if not body or len(body) > 64 * 1024 or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        return "", ""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return "", ""
    mail, schema = "", ""
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "EMailAddress" and el.text:
            mail = el.text.strip()
        elif tag == "AcceptableResponseSchema" and el.text:
            schema = el.text.strip()
    return mail, schema


def _wrap(inner: str) -> str:
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            f'<Autodiscover xmlns="{NS_RESP}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n' + inner + "\n</Autodiscover>\n")


def error(code: int = 600, msg: str = "Invalid Request", schema: str = "") -> str:
    t = time.strftime("%H:%M:%S")
    ns = f' xmlns="{schema}"' if schema else ""
    return _wrap(f'  <Response{ns}>\n    <Error Time="{t}" Id="{uuid.uuid4().int % 10 ** 9}">\n      <ErrorCode>{code}</ErrorCode>\n'
                 f'      <Message>{escape(msg)}</Message>\n      <DebugData />\n    </Error>\n  </Response>')


def outlook(address: str, name: str, mail_host: str) -> str:
    """IMAP and SMTP (both TLS from the start) – Outlook for Windows/Mac sets up the account by itself."""
    a, n, h = escape(address), escape(name or address), escape(mail_host)
    proto = ("    <Protocol>\n      <Type>{t}</Type>\n      <Server>{h}</Server>\n      <Port>{p}</Port>\n      <DomainRequired>off</DomainRequired>\n"
             "      <LoginName>{a}</LoginName>\n      <SPA>off</SPA>\n      <SSL>on</SSL>\n      <Encryption>SSL</Encryption>\n"
             "      <AuthRequired>on</AuthRequired>{x}\n    </Protocol>")
    imap = proto.format(t="IMAP", h=h, p=993, a=a, x="")
    smtp = proto.format(t="SMTP", h=h, p=465, a=a, x="\n      <UsePOPAuth>off</UsePOPAuth>\n      <SMTPLast>off</SMTPLast>")
    return _wrap(f'  <Response xmlns="{OUTLOOK}">\n    <User>\n      <DisplayName>{n}</DisplayName>\n      <AutoDiscoverSMTPAddress>{a}</AutoDiscoverSMTPAddress>\n'
                 f'    </User>\n    <Account>\n      <AccountType>email</AccountType>\n      <Action>settings</Action>\n{imap}\n{smtp}\n'
                 '    </Account>\n  </Response>')


def mobilesync(address: str, name: str, eas_url: str) -> str:
    """The ActiveSync address – iPhone, Android (Gmail, Samsung, Nine …) and Windows Mail set up mail, calendar and contacts."""
    a, n, u = escape(address), escape(name or address), escape(eas_url)
    return _wrap(f'  <Response xmlns="{MOBILE}">\n    <Culture>de:de</Culture>\n    <User>\n      <DisplayName>{n}</DisplayName>\n'
                 f'      <EMailAddress>{a}</EMailAddress>\n    </User>\n    <Action>\n      <Settings>\n        <Server>\n'
                 f'          <Type>MobileSync</Type>\n          <Url>{u}</Url>\n          <Name>{u}</Name>\n        </Server>\n'
                 '      </Settings>\n    </Action>\n  </Response>')


def json_v2(protocol: str, base: str, eas_url: str, ews_url: str = "") -> Tuple[int, Dict[str, Any]]:
    p = (protocol or "").strip().lower()
    if p == "activesync":
        return 200, {"Protocol": "ActiveSync", "Url": eas_url}
    if p == "ews" and ews_url:                      # 2.56: EWS programs
        return 200, {"Protocol": "EWS", "Url": ews_url}
    if p == "autodiscoverv1":
        return 200, {"Protocol": "AutodiscoverV1", "Url": f"{base}/autodiscover/autodiscover.xml"}
    return 400, {"ErrorCode": "InvalidProtocol", "ErrorMessage": f"The given protocol value '{protocol}' is invalid. Supported values are 'ActiveSync,AutodiscoverV1,EWS'"}


def autoconfig(domain: str, mail_host: str, title: str) -> str:
    """Mozilla Autoconfig (Thunderbird & Co.) – %EMAILADDRESS% is filled in by the mail program."""
    d, h, t = escape(domain), escape(mail_host), escape(title or domain)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<clientConfig version="1.1">\n'
            f'  <emailProvider id="{d}">\n    <domain>{d}</domain>\n    <displayName>{t}</displayName>\n    <displayShortName>{t}</displayShortName>\n'
            f'    <incomingServer type="imap">\n      <hostname>{h}</hostname>\n      <port>993</port>\n      <socketType>SSL</socketType>\n'
            '      <authentication>password-cleartext</authentication>\n      <username>%EMAILADDRESS%</username>\n    </incomingServer>\n'
            f'    <outgoingServer type="smtp">\n      <hostname>{h}</hostname>\n      <port>465</port>\n      <socketType>SSL</socketType>\n'
            '      <authentication>password-cleartext</authentication>\n      <username>%EMAILADDRESS%</username>\n    </outgoingServer>\n'
            f'    <outgoingServer type="smtp">\n      <hostname>{h}</hostname>\n      <port>587</port>\n      <socketType>STARTTLS</socketType>\n'
            '      <authentication>password-cleartext</authentication>\n      <username>%EMAILADDRESS%</username>\n    </outgoingServer>\n'
            '  </emailProvider>\n</clientConfig>\n')


def mobileconfig(address: str, name: str, host: str, eas: bool, mail_host: str, title: str, dav_host: Optional[str] = None) -> str:
    """Apple configuration profile (unsigned): ActiveSync account – or IMAP/SMTP plus CalDAV/CardDAV. No password inside."""
    a, n, h, t = escape(address), escape(name or address), escape(host), escape(title or "N8 Mail")
    ident = "de.n8schicht.mail." + re.sub(r"[^a-z0-9]+", "-", address.lower())
    u = lambda: str(uuid.uuid4()).upper()  # noqa: E731
    payloads = []
    if eas:
        payloads.append(
            "    <dict>\n      <key>PayloadType</key><string>com.apple.eas.account</string>\n      <key>PayloadVersion</key><integer>1</integer>\n"
            f"      <key>PayloadIdentifier</key><string>{ident}.eas</string>\n      <key>PayloadUUID</key><string>{u()}</string>\n"
            f"      <key>PayloadDisplayName</key><string>{t} (ActiveSync)</string>\n      <key>Host</key><string>{h}</string>\n"
            "      <key>SSL</key><true/>\n"
            f"      <key>EmailAddress</key><string>{a}</string>\n      <key>UserName</key><string>{a}</string>\n"
            f"      <key>UserDisplayName</key><string>{n}</string>\n      <key>MailNumberOfPastDaysToSync</key><integer>0</integer>\n"
            "    </dict>")
    else:
        mh = escape(mail_host)
        payloads.append(
            "    <dict>\n      <key>PayloadType</key><string>com.apple.mail.managed</string>\n      <key>PayloadVersion</key><integer>1</integer>\n"
            f"      <key>PayloadIdentifier</key><string>{ident}.mail</string>\n      <key>PayloadUUID</key><string>{u()}</string>\n"
            f"      <key>PayloadDisplayName</key><string>{t}</string>\n      <key>EmailAccountDescription</key><string>{t}</string>\n"
            f"      <key>EmailAccountName</key><string>{n}</string>\n      <key>EmailAccountType</key><string>EmailTypeIMAP</string>\n"
            f"      <key>EmailAddress</key><string>{a}</string>\n"
            f"      <key>IncomingMailServerHostName</key><string>{mh}</string>\n      <key>IncomingMailServerPortNumber</key><integer>993</integer>\n"
            f"      <key>IncomingMailServerUseSSL</key><true/>\n      <key>IncomingMailServerUsername</key><string>{a}</string>\n"
            "      <key>IncomingMailServerAuthentication</key><string>EmailAuthPassword</string>\n"
            f"      <key>OutgoingMailServerHostName</key><string>{mh}</string>\n      <key>OutgoingMailServerPortNumber</key><integer>465</integer>\n"
            f"      <key>OutgoingMailServerUseSSL</key><true/>\n      <key>OutgoingMailServerUsername</key><string>{a}</string>\n"
            "      <key>OutgoingMailServerAuthentication</key><string>EmailAuthPassword</string>\n      <key>OutgoingPasswordSameAsIncomingPassword</key><true/>\n"
            "    </dict>")
        if dav_host:
            dh = escape(dav_host)
            for typ, key in (("com.apple.caldav.account", "CalDAV"), ("com.apple.carddav.account", "CardDAV")):
                payloads.append(
                    f"    <dict>\n      <key>PayloadType</key><string>{typ}</string>\n      <key>PayloadVersion</key><integer>1</integer>\n"
                    f"      <key>PayloadIdentifier</key><string>{ident}.{key.lower()}</string>\n      <key>PayloadUUID</key><string>{u()}</string>\n"
                    f"      <key>PayloadDisplayName</key><string>{t} ({key})</string>\n"
                    f"      <key>{key}AccountDescription</key><string>{t}</string>\n      <key>{key}HostName</key><string>{dh}</string>\n"
                    f"      <key>{key}Port</key><integer>443</integer>\n      <key>{key}PrincipalURL</key><string>/dav/</string>\n"
                    f"      <key>{key}UseSSL</key><true/>\n      <key>{key}Username</key><string>{a}</string>\n    </dict>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict>\n  <key>PayloadContent</key>\n  <array>\n' + "\n".join(payloads) + "\n  </array>\n"
            f"  <key>PayloadDisplayName</key><string>{t} – {a}</string>\n  <key>PayloadIdentifier</key><string>{ident}</string>\n"
            "  <key>PayloadRemovalDisallowed</key><false/>\n  <key>PayloadType</key><string>Configuration</string>\n"
            f"  <key>PayloadUUID</key><string>{u()}</string>\n  <key>PayloadVersion</key><integer>1</integer>\n"
            f"  <key>PayloadDescription</key><string>Richtet {a} auf diesem Gerät ein. Das Passwort fragt das Gerät beim Installieren.</string>\n"
            "</dict>\n</plist>\n")
