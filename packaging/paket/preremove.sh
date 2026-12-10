#!/bin/sh
# N8M-Groupware – vor dem Entfernen (nicht beim Update): Dienst anhalten und abmelden. Daten (/var/lib/n8m),
# Mails (/var/vmail) und der Mailserver bleiben; ganz löschen: siehe docs/de/installation.md.
case "$1" in upgrade|1) exit 0 ;; esac          # deb: upgrade, rpm: 1 = Update
if command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now n8m.service n8m-update.path n8m-keepalive.timer >/dev/null 2>&1 || true
fi
rm -f /etc/systemd/system/n8m.service /etc/sudoers.d/n8m-n8admin /usr/local/bin/n8m
command -v systemctl >/dev/null 2>&1 && systemctl daemon-reload >/dev/null 2>&1 || true
exit 0
