#!/bin/sh
# N8M-Groupware – nach Installation/Update aus dem Paket: Benutzer, Python-Umgebung, Dienst und Rechte einrichten
# (scripts/install.sh ohne Fragen). Daten in /var/lib/n8m bleiben bei jedem Update erhalten.
set -e
N8M_YES=1 N8M_PACKAGE=1 N8M_DIR=/opt/n8m-groupware /opt/n8m-groupware/scripts/install.sh </dev/null || {
    echo "N8M-Groupware: Einrichtung nicht vollständig – Log: /var/log/n8m-install.log; erneut: sudo /opt/n8m-groupware/scripts/install.sh"
    exit 0
}
if ! /usr/local/bin/n8m show-settings 2>/dev/null | grep -q '"_superadmin": true'; then
    echo
    echo "  Noch kein Superadmin – jetzt einmal anlegen:  sudo n8m set-superadmin NAME"
    echo "  Danach im Browser: http://<diese-Maschine>:8090/admin"
fi
exit 0
