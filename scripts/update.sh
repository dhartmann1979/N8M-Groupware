#!/usr/bin/env bash
# N8M-Groupware aktualisieren – dasselbe Verfahren wie „Update jetzt“ im Admin-Center (scripts/n8-admin.sh update):
# nur vorspulen auf origin, Python-Pakete, Berechtigungen und sudo prüfen/korrigieren, Dienst neu starten, Weboberfläche
# prüfen – antwortet sie nicht, zurück auf den alten Stand.
#   sudo /opt/n8m-groupware/scripts/update.sh
# Aus einem Paket installiert (DEB/RPM/Arch): stattdessen über die Paketverwaltung (apt upgrade, dnf upgrade, pacman -Syu).
set -euo pipefail
HERE="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
[ "$(id -u)" -eq 0 ] || { echo "Bitte mit sudo starten."; exit 1; }
if [ -f "$HERE/../.n8-paket" ]; then
    echo "N8M-Groupware kommt aus einem Paket – bitte über die Paketverwaltung aktualisieren (z. B. sudo apt update && sudo apt upgrade)."
    exit 1
fi
chmod 755 "$HERE/n8-admin.sh"
exec "$HERE/n8-admin.sh" update "$@"
