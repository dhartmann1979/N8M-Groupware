#!/usr/bin/env bash
# N8M-Groupware – Pakete bauen: DEB (Debian, Ubuntu, Raspberry Pi OS), RPM (Fedora, openSUSE), Arch (pacman) für
# amd64 und arm64 sowie das TAR.GZ zum Auspacken und Installieren mit scripts/install.sh.
#   packaging/build-packages.sh <version> <ziel-ordner>
# Braucht nfpm (https://nfpm.goreleaser.com). Das Programm ist reines Python – die Pakete beider Architekturen haben
# denselben Inhalt; die Python-Umgebung (venv) entsteht bei der Installation auf der Maschine selbst.
set -euo pipefail
cd "$(dirname "$0")/.."
V="${1:?Version fehlt}"; OUT="${2:?Ziel-Ordner fehlt}"
mkdir -p "$OUT"; OUT="$(realpath "$OUT")"
command -v nfpm >/dev/null || { echo "nfpm fehlt – siehe https://nfpm.goreleaser.com/install/" >&2; exit 1; }
grep -q "__version__ = \"$V\"" n8m/__init__.py || { echo "Version $V passt nicht zu n8m/__init__.py" >&2; exit 1; }
STAGE="$(mktemp -d)"; CFG="$(mktemp --suffix=.yaml)"; trap 'rm -rf "$STAGE" "$CFG"' EXIT
TREE="$STAGE/n8m-groupware"
mkdir -p "$TREE"
cp -a n8m static scripts systemd requirements.txt LICENSE CHANGELOG.md "$TREE/"
find "$TREE" -name '__pycache__' -prune -exec rm -rf {} +
find "$TREE" -type d -exec chmod 755 {} +
find "$TREE" -type f -exec chmod 644 {} +
chmod 755 "$TREE"/scripts/*.sh
# TAR.GZ: Programm zum Auspacken – sudo ./n8m-groupware/scripts/install.sh
tar -C "$STAGE" --owner=0 --group=0 -czf "$OUT/n8m-groupware-$V.tar.gz" n8m-groupware
for ARCH in amd64 arm64; do
  sed -e "s#\${N8_TREE}#$TREE#g" -e "s#\${N8_VERSION}#$V#g" -e "s#\${N8_ARCH}#$ARCH#g" packaging/nfpm.yaml > "$CFG"
  for p in deb rpm archlinux; do
    nfpm package -f "$CFG" -p "$p" -t "$OUT/"
  done
done
ls -l "$OUT"
