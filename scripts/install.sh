#!/usr/bin/env bash
# =============================================================================
#  N8M-Groupware – geführte Installation auf Debian / Ubuntu / Raspberry Pi OS
#
#  Installiert Mail, Kalender und Kontakte als eigenständigen Server:
#    • Web-Client N8M (wie Outlook im Web) und Admin-Center
#    • Exchange ActiveSync, EWS, Autodiscover, CalDAV/CardDAV (Radicale)
#    • den Mailserver (Postfix, Dovecot, Rspamd) richtet danach ein Knopf
#      im Admin-Center ein (✉️ E-Mail → 📮 Mailserver)
#
#    sudo ./scripts/install.sh
#
#  Aus dem DEB/RPM/Arch-Paket ruft die Paketverwaltung dieses Skript mit
#  N8M_YES=1 selbst auf; danach einmal: sudo n8m set-superadmin NAME
#
#  Umgebungsvariablen (optional):
#    N8M_DIR=/opt/n8m-groupware    Programmverzeichnis
#    N8M_PORT=8090                 Web-Port (HTTP); eine vorhandene Installation behält ihren Port
#    N8M_DATA=/var/lib/n8m         Datenverzeichnis
#    N8M_YES=1                     keine Fragen, Vorgaben übernehmen
#    N8M_RESTORE=/pfad/x.n8mbak    statt Einrichtung ein Backup von N8M-Groupware einspielen
#    N8M_IMPORT=/pfad/x.frnbak     statt Einrichtung aus einem Backup des N8-Portals übernehmen (Umzug)
#    N8M_PASSWORD_FILE=/pfad       Passwort des Backups (erste Zeile) für N8M_RESTORE / N8M_IMPORT
#    N8M_BEHIND_PROXY=1            eigenes HTTPS aus (ein Reverse-Proxy übernimmt Port 80/443)
#    N8M_DB_ENCRYPT=0              Datenbank NICHT verschlüsseln (Vorgabe: verschlüsseln, SQLCipher)
#    N8M_DBSALT_FILE=/pfad         Salz für die Verschlüsselung (erste Zeile) statt Frage/Erzeugen
#    N8M_PACKAGE=1                 aus dem Paket (postinstall): keine Paketverwaltung aufrufen
# =============================================================================
set -euo pipefail

DIR="${N8M_DIR:-/opt/n8m-groupware}"
OLD_PORT="$(sed -n 's/^Environment=N8M_PORT=//p' /etc/systemd/system/n8m.service 2>/dev/null | head -1 | tr -dc 0-9 || true)"
PORT="${N8M_PORT:-${OLD_PORT:-8090}}"
DATA="${N8M_DATA:-/var/lib/n8m}"
SVC_USER=n8m
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG=/var/log/n8m-install.log
YES="${N8M_YES:-0}"
STEPS=7

C='\033[0;36m'; G='\033[0;32m'; Y='\033[1;33m'; R='\033[0;31m'; B='\033[1m'; D='\033[2m'; N='\033[0m'
step()  { echo; echo -e "${C}━━ Schritt $1/${STEPS}: $2${N}"; }
ok()    { echo -e "   ${G}✓${N} $*"; }
warn()  { echo -e "   ${Y}!${N} $*"; }
fail()  { echo -e "   ${R}✗ $*${N}"; exit 1; }
info()  { echo -e "   ${D}$*${N}"; }
ask() {
    local __v="$1" q="$2" def="${3:-}" ans=""
    if [ "$YES" = 1 ] || [ ! -t 0 ]; then printf -v "$__v" '%s' "$def"; return 0; fi
    read -r -p "   $q [${def}]: " ans || true
    printf -v "$__v" '%s' "${ans:-$def}"
}
ask_secret() { local __v="$1" q="$2" ans=""; read -r -s -p "   $q: " ans || true; echo; printf -v "$__v" '%s' "$ans"; }
yesno() { local __yn=""; ask __yn "$1 (j/n)" "$2"; [[ "$__yn" =~ ^[jJyY] ]]; }
interactive() { [ "$YES" != 1 ] && [ -t 0 ]; }

[ "$(id -u)" -eq 0 ] || fail "Bitte mit sudo starten: sudo $0"
touch "$LOG" && chmod 600 "$LOG"
exec > >(tee -a "$LOG") 2>&1

echo -e "
   ${B}✉️  N8M-Groupware – Mail · Kalender · Kontakte · Exchange${N}
   Web-Client N8M · ActiveSync · EWS · CalDAV/CardDAV · Admin-Center · Die N8schicht
   Fragen haben eine Vorgabe in [Klammern] – Enter übernimmt sie.
"

# ---------------------------------------------------------------------------
step 1 "System prüfen"
. /etc/os-release 2>/dev/null || true
ok "${PRETTY_NAME:-Linux} · $(dpkg --print-architecture 2>/dev/null || uname -m)"
command -v systemctl >/dev/null || fail "systemd wird gebraucht."
if [ -f /etc/dovecot/conf.d/99-n8mail.conf ] && systemctl is-active --quiet frnadn.service 2>/dev/null; then
    warn "Auf dieser Maschine läuft schon das N8-Portal mit eingebautem N8-Mail."
    info "Es gibt nur einen Mailserver je Maschine. Für einen Umzug auf diese Maschine: im Portal ✉️ E-Mail → Mailserver ausschalten"
    info "und dann hier mit N8M_IMPORT=… übernehmen – oder N8M-Groupware auf einem eigenen Server installieren (empfohlen)."
fi

# ---------------------------------------------------------------------------
step 2 "Pakete: Python und certbot"
if [ "${N8M_PACKAGE:-0}" = 1 ]; then
    info "aus dem Paket installiert – Python, sudo, curl und certbot bringt die Paketverwaltung mit"
elif command -v apt-get >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null || warn "apt-get update mit Fehler – versuche es trotzdem"
    apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=120 python3 python3-venv python3-pip sudo curl ca-certificates certbot >/dev/null \
        || fail "Pakete ließen sich nicht installieren (apt-get install python3-venv certbot …)"
elif command -v dnf >/dev/null; then
    dnf install -y -q python3 python3-pip sudo curl ca-certificates certbot >/dev/null || warn "dnf: nicht alle Pakete installiert"
elif command -v pacman >/dev/null; then
    pacman -S --needed --noconfirm python python-pip sudo curl ca-certificates certbot >/dev/null || warn "pacman: nicht alle Pakete installiert"
else
    warn "Keine bekannte Paketverwaltung – Python 3.9+, venv, sudo, curl und certbot bitte selbst installieren."
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || fail "Python 3.9 oder neuer wird gebraucht."
ok "Python $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')$(command -v certbot >/dev/null && echo " · certbot $(certbot --version 2>&1 | awk '{print $2}')")"

# ---------------------------------------------------------------------------
step 3 "Programm nach ${DIR}"
id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /usr/sbin/nologin "$SVC_USER"
mkdir -p "$DIR" "$DATA"
if [ "$SRC_DIR" != "$DIR" ]; then
    rm -rf "$DIR/n8m" "$DIR/static"
    if [ -d "$SRC_DIR/.git" ]; then      # das ganze Repository – sonst hält „Update jetzt“ fehlende Dateien für von Hand gelöscht
        rm -rf "$DIR/.git"
        tar -C "$SRC_DIR" --exclude=./venv --exclude=./data --exclude='__pycache__' -cf - . | tar -C "$DIR" -xf -
        git -c "safe.directory=$DIR" -C "$DIR" checkout -q -- . 2>/dev/null || true
    else
        cp -a "$SRC_DIR/n8m" "$SRC_DIR/static" "$SRC_DIR/scripts" "$SRC_DIR/systemd" "$SRC_DIR/requirements.txt" "$DIR/"
    fi
fi
[ -x "$DIR/venv/bin/python" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q --upgrade pip >/dev/null
"$DIR/venv/bin/pip" install -q -r "$DIR/requirements.txt" >/dev/null || fail "Python-Pakete ließen sich nicht installieren ($DIR/venv/bin/pip install -r requirements.txt)"
ok "Python-Umgebung mit FastAPI, uvicorn und Radicale"
for g in systemd-journal adm; do getent group "$g" >/dev/null && usermod -aG "$g" "$SVC_USER"; done
chown -R "$SVC_USER:$SVC_USER" "$DATA"
chmod 750 "$DATA"
install -d -m 700 -o "$SVC_USER" -g "$SVC_USER" "$DATA/backups" "$DATA/dav"
for f in "$DATA"/n8m.db*; do [ -e "$f" ] && chmod 600 "$f"; done
ok "Benutzer ${SVC_USER} · Daten in ${DATA} (SQLite) · Kalender und Kontakte in ${DATA}/dav"

PY="$DIR/venv/bin/python"
run_app() { (cd "$DIR" && sudo -u "$SVC_USER" env N8M_DATA="$DATA" "$PY" -m n8m "$@"); }
cat > /usr/local/bin/n8m <<EOF
#!/bin/sh
# N8M-Groupware: n8m set-superadmin NAME | reset-password NAME | show-settings | backup | restore | import-portal | db-status
cd "$DIR" && exec sudo -u $SVC_USER env N8M_DATA=$DATA \${N8M_PASSWORD:+N8M_PASSWORD="\$N8M_PASSWORD"} "$PY" -m n8m "\$@"
EOF
chmod 755 /usr/local/bin/n8m
ok "Befehl ${B}n8m${N} (z. B. sudo n8m reset-password NAME)"

# ---------------------------------------------------------------------------
step 4 "Datenbank verschlüsseln (SQLCipher)"
sc_ok() { "$PY" -c 'from sqlcipher3 import dbapi2' >/dev/null 2>&1; }
sc_ok || "$DIR/venv/bin/pip" install -q --prefer-binary sqlcipher3-binary >/dev/null 2>&1 || true
if ! sc_ok && [ "${N8M_PACKAGE:-0}" != 1 ] && command -v apt-get >/dev/null; then
    info "Kein fertiges Paket für $(uname -m) – SQLCipher wird gegen libsqlcipher gebaut (dauert einige Minuten) …"
    apt-get install -y -q --no-install-recommends libsqlcipher-dev build-essential python3-dev >/dev/null 2>&1 || true
    "$DIR/venv/bin/pip" install -q --no-binary sqlcipher3 sqlcipher3 >/dev/null 2>&1 || true
fi
DB_ENC="${N8M_DB_ENCRYPT:-1}"
[ -s "$DATA/n8m.db" ] && DB_ENC=0                                  # vorhandene Datenbank: der Assistent im Admin-Center übernimmt
norm_salt() { local x; x="$(printf '%s' "$1" | tr -d '[:space:]_-' | tr '[:lower:]' '[:upper:]')"
    if [ ${#x} -eq 40 ] && [[ "$x" =~ ^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]+$ ]]; then echo "$x"; else printf '%s' "$1" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'; fi; }
if ! sc_ok; then
    warn "SQLCipher ließ sich nicht installieren – die Datenbank bleibt vorerst unverschlüsselt."
    DB_ENC=0
elif [ "$DB_ENC" = 1 ]; then
    info "Die Datenbank enthält Benutzer, Passwort-Hashes, Freigaben, Regeln, 2FA und Geräte."
    interactive && { yesno "Datenbank verschlüsseln? (empfohlen)" j || DB_ENC=0; }
fi
if [ "$DB_ENC" = 1 ]; then
    SALT=""
    if [ -n "${N8M_DBSALT_FILE:-}" ]; then
        SALT="$(head -n1 "$N8M_DBSALT_FILE")"
    elif interactive; then
        info "Das Salz ist dein Wiederherstellungsschlüssel – es wird nirgends gespeichert. Schreib es auf!"
        SALT="$(run_app db-salt)"
        echo -e "\n   ${B}┌─────────────────────────────────────────────────────┐${N}\n   ${B}│${N}   ${Y}${SALT}${N}   ${B}│${N}\n   ${B}└─────────────────────────────────────────────────────┘${N}"
        while :; do
            ask_secret SALT2 "Zur Kontrolle das Salz von deiner Notiz abtippen (Groß/klein, Leerzeichen, Striche egal)"
            [ "$(norm_salt "$SALT2")" = "$(norm_salt "$SALT")" ] && break
            warn "Stimmt nicht – bitte noch einmal von der Notiz abtippen."
        done
        unset SALT2
    else
        SALT="$(run_app db-salt)"
        ( umask 077; printf 'N8M-Groupware – Salz der Datenbank (N8 DB-Crypt)\n%s\nWiederherstellen: sudo n8m db-key-recover\n' "$SALT" > /root/n8m-groupware-salz.txt )
        warn "Salz erzeugt und in /root/n8m-groupware-salz.txt abgelegt – an einen sicheren Ort übertragen und die Datei dann löschen!"
    fi
    if (cd "$DIR" && sudo -u "$SVC_USER" env N8M_DATA="$DATA" N8M_DBSALT="$SALT" "$PY" -m n8m db-encrypt); then
        ok "Datenbank wird verschlüsselt angelegt (SQLCipher, AES-256) – Schlüssel in ${DATA}/.dbkey (600)"
    else
        warn "Verschlüsselung nicht eingerichtet – später im Admin-Center: System → 🔐 Datenbank-Verschlüsselung"
    fi
    unset SALT
else
    ok "Datenbank unverschlüsselt – jederzeit nachholen: Admin-Center → System → 🔐 Datenbank-Verschlüsselung"
fi

# ---------------------------------------------------------------------------
step 5 "Einrichten"
SA_USER=""
from_backup() {   # $1 = restore | import-portal, $2 = Datei
    [ -f "$2" ] || fail "Backup nicht gefunden: $2"
    [ -f "${N8M_PASSWORD_FILE:-}" ] || fail "N8M_PASSWORD_FILE fehlt (Passwort des Backups)"
    systemctl stop n8m 2>/dev/null || true
    local tmp="$DATA/install-$(basename "$2")"
    install -m 600 -o "$SVC_USER" -g "$SVC_USER" "$2" "$tmp"
    (cd "$DIR" && sudo -u "$SVC_USER" env N8M_DATA="$DATA" N8M_PASSWORD="$(head -n1 "$N8M_PASSWORD_FILE")" "$PY" -m n8m "$1" "$tmp") \
        || { rm -f "$tmp"; fail "Backup nicht eingespielt (Passwort falsch oder Datei beschädigt)"; }
    rm -f "$tmp"
}
if [ -n "${N8M_RESTORE:-}" ]; then
    from_backup restore "$N8M_RESTORE"; ok "Backup von N8M-Groupware eingespielt – Anmeldung mit den Konten aus dem Backup"
elif [ -n "${N8M_IMPORT:-}" ]; then
    from_backup import-portal "$N8M_IMPORT"; ok "Aus dem N8-Portal übernommen – Anmeldung mit den Konten aus dem Portal"
    info "Mails und DKIM-Schlüssel noch vom alten Server holen: docs/de/umzug.md"
else
    CUR="$(run_app show-settings 2>/dev/null || echo '{}')"
    cget() { python3 -c "import json,sys; d=json.loads(sys.argv[1] or '{}'); v=d.get(sys.argv[2], ''); print(v)" "$CUR" "$1" 2>/dev/null || true; }
    SA_PASS=""; DOMAIN=""; TITLE=""
    if [ "$(cget _superadmin)" = "True" ]; then
        ok "Ein Superadmin ist schon angelegt."
    elif interactive; then
        info "Der Superadmin darf alles – Admins anlegen, Mailserver einrichten, die Maschine neu starten."
        info "Er bekommt wie jeder Benutzer ein Postfach. Es gibt keinen Werks-Login."
        while :; do
            ask SA_USER "Benutzername des Superadmins (wird auch die Mailadresse: name@domain)" "admin"
            [[ "$SA_USER" =~ ^[A-Za-z0-9._-]{2,32}$ ]] && break
            warn "2–32 Zeichen: Buchstaben, Ziffern, . _ -"
        done
        while :; do
            ask_secret SA_PASS "Passwort für ${SA_USER} (min. 10 Zeichen)"
            [ ${#SA_PASS} -ge 10 ] || { warn "zu kurz"; continue; }
            ask_secret SA_REP "Passwort wiederholen"
            [ "$SA_PASS" = "$SA_REP" ] && break
            warn "Die Passwörter sind verschieden."
        done
        unset SA_REP
    else
        warn "Keine Eingabe möglich – Superadmin danach anlegen: ${B}sudo n8m set-superadmin NAME${N}"
    fi
    if interactive; then
        ask TITLE "Titel (oben in N8M und im Admin-Center)" "$(cget dashboard.title)"
        ask DOMAIN "Mail-Domain (z. B. example.org – leer = später im Admin-Center)" "$(cget mail.domains)"
    fi
    umask 077
    python3 - "$SA_USER" "$SA_PASS" "$TITLE" "$DOMAIN" > /tmp/n8m-setup.json <<'PYEOF'
import json, sys
su, sp, title, dom = sys.argv[1:5]
s = {}
if title:
    s["dashboard.title"] = title
if dom:
    s["mail.domains"] = dom.strip().lower()
print(json.dumps({"settings": s, "superadmin": {"username": su, "password": sp} if su else {}}))
PYEOF
    umask 022
    chown "$SVC_USER" /tmp/n8m-setup.json
    run_app apply-setup /tmp/n8m-setup.json || { rm -f /tmp/n8m-setup.json; fail "Einrichtung fehlgeschlagen"; }
    rm -f /tmp/n8m-setup.json
    unset SA_PASS
    ok "Einstellungen gespeichert$( [ -n "$SA_USER" ] && echo " · Superadmin ${SA_USER}")"
fi
if [ "${N8M_BEHIND_PROXY:-0}" = 1 ]; then
    run_app behind-proxy >/dev/null && ok "Eigenes HTTPS aus – Port 80/443 übernimmt der Reverse-Proxy"
fi

# ---------------------------------------------------------------------------
step 6 "Dienst n8m"
if [ -z "${N8M_PORT:-}" ] && [ -z "$OLD_PORT" ]; then ask PORT "Web-Port (HTTP)" "$PORT"; fi
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || fail "Web-Port „$PORT“ ist keine gültige Portnummer."
if [ "$PORT" != "${OLD_PORT:-}" ] && command -v ss >/dev/null && ss -Hltn "sport = :$PORT" 2>/dev/null | grep -q .; then
    warn "Port $PORT ist schon belegt – N8M-Groupware startet dort nicht. Anderen Port mit N8M_PORT=… wählen."
fi
sed -e "s#/opt/n8m-groupware#${DIR}#g" -e "s#^Environment=N8M_PORT=.*#Environment=N8M_PORT=${PORT}#" -e "s#/var/lib/n8m#${DATA}#g" \
    "$DIR/systemd/n8m.service" > /etc/systemd/system/n8m.service
systemctl daemon-reload
systemctl enable -q n8m
systemctl restart n8m
chmod 755 "$DIR/scripts/n8-admin.sh"
"$DIR/scripts/n8-admin.sh" fix-perms || warn "Berechtigungen: siehe oben – später: sudo $DIR/scripts/n8-admin.sh fix-perms"
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    for p in "$PORT" 80 443 25 465 587 993; do ufw allow "$p/tcp" >/dev/null; done
    ok "Firewall (ufw): ${PORT}, 80/443 (HTTPS, ActiveSync), 25/465/587 (SMTP) und 993 (IMAPS) freigegeben"
fi
ok "n8m läuft und startet beim Booten"

# ---------------------------------------------------------------------------
step 7 "Prüfen"
UP=0
for _ in $(seq 1 30); do
    sleep 1
    curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/info" >/dev/null 2>&1 && { UP=1; break; }
done
[ "$UP" = 1 ] && ok "Weboberfläche antwortet" || warn "Noch keine Antwort – journalctl -u n8m -n 50"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
SFX=""; [ "$PORT" != "80" ] && SFX=":$PORT"
echo -e "
${G}━━ ✅ Fertig!${N}
   Admin-Center: ${B}http://${IP}${SFX}/admin${N}$( [ -n "$SA_USER" ] && echo " – Anmeldung als ${B}${SA_USER}${N}")
   N8M (Mail):   ${B}http://${IP}${SFX}/n8m${N}
   Nächste Schritte im Admin-Center (Übersicht → Einrichtung in 5 Schritten):
     Mail-Domain · HTTPS mit Let's Encrypt · Mailserver installieren · DNS-Einträge · Benutzer
   Befehle: sudo n8m reset-password NAME · sudo n8m backup · journalctl -u n8m -f
"
