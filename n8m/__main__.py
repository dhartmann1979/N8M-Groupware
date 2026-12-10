"""
N8M-Groupware – Befehle (als Dienstbenutzer: sudo n8m …)

Start:              python -m n8m
Superadmin:         n8m set-superadmin USERNAME              (fragt nach dem Passwort)
Neues Passwort:     n8m reset-password USERNAME
Aktuelle Werte:     n8m show-settings                        (JSON, für install.sh)
Einrichtung:        n8m apply-setup FILE.json                (JSON aus install.sh)
Hinter einem Proxy: n8m behind-proxy                         (eigenes HTTPS aus; gibt Domain/E-Mail als JSON aus)
Backup:             n8m backup [DIR]                         (verschlüsselte .n8mbak; fragt nach einem Passwort, min. 10)
Wiederherstellen:   n8m restore FILE.n8mbak                  (vorher systemctl stop n8m; fragt nach dem Backup-Passwort)
Umzug aus dem Portal: n8m import-portal FILE.frnbak          (vorher systemctl stop n8m; Backup des N8-Portals)
Verschlüsselung:    n8m db-status | db-salt | db-encrypt | db-key-recover

Passwörter können auch aus der Umgebungsvariablen N8M_PASSWORD kommen (Skripte).
"""
import getpass
import json
import os
import sys
from pathlib import Path

G, R, N = "\033[0;32m", "\033[0;31m", "\033[0m"
DB_NAME = "n8m.db"
APP_NAME = "n8m-groupware"


def _data() -> Path:
    return Path(os.environ.get("N8M_DATA", Path(__file__).resolve().parent.parent / "data"))


def _ctx():
    from . import app as a
    a.ctx = a.Ctx()
    return a.ctx


def _password(prompt: str, min_len: int = 10) -> str:
    pw = os.environ.get("N8M_PASSWORD")
    if pw is None:
        pw = getpass.getpass(prompt)
        if getpass.getpass("Wiederholen: ") != pw:
            raise SystemExit("Die Passwörter sind verschieden.")
    if len(pw) < min_len:
        raise SystemExit(f"Mindestens {min_len} Zeichen.")
    return pw


def apply_setup(path: str) -> int:
    """{"settings": {...}, "superadmin": {"username", "password"}}"""
    c = _ctx()
    data = json.loads(open(path, encoding="utf-8").read())
    settings = {k: v for k, v in (data.get("settings") or {}).items() if v is not None}
    changed = c.settings.update(settings, "setup")
    print(f"   {G}✓{N} Einstellungen in SQLite gespeichert ({len(changed)} geändert)")
    sa = data.get("superadmin") or {}
    if sa.get("username") and sa.get("password"):
        c.auth.set_superadmin(sa["username"], sa["password"])
        print(f"   {G}✓{N} Superadmin {sa['username']} angelegt (Passwort als scrypt-Hash gespeichert)")
    return 0


def dbcrypt_cli(cmd: str) -> int:
    """🔐 N8 DB-Crypt on the console – used by scripts/install.sh (new installations are encrypted by default)."""
    from . import n8_dbcrypt as dc
    data = _data()
    if cmd == "db-status":
        print(json.dumps(dc.status(data, DB_NAME), ensure_ascii=False, indent=1))
        return 0
    if cmd == "db-salt":
        print(dc.new_salt())
        return 0
    salt = os.environ.get("N8M_DBSALT")
    if salt is None:
        salt = getpass.getpass("Salz: ")
    try:
        if cmd == "db-key-recover":
            fp = dc.recover(data, DB_NAME, salt, APP_NAME)
            print(f"{G}✓{N} Schlüsseldatei {data / dc.KEYFILE} neu angelegt – Fingerabdruck {fp}. Jetzt: systemctl start n8m")
            return 0
        if not dc.available():
            print(f"{R}✗{N} SQLCipher (Python-Paket sqlcipher3) fehlt.", file=sys.stderr)
            return 3
        data.mkdir(parents=True, exist_ok=True)
        job = dc.prepare(data, salt, APP_NAME, os.environ.get("SUDO_USER") or "console")
        res = dc.apply_pending(data, DB_NAME) or {}
        if not res.get("ok"):
            print(f"{R}✗{N} {res.get('error')}", file=sys.stderr)
            return 2
        print(f"{G}✓{N} Datenbank verschlüsselt (SQLCipher, AES-256) – Fingerabdruck {job['fingerprint']}")
        return 0
    except dc.CryptError as e:
        print(f"{R}✗{N} {e}", file=sys.stderr)
        return 2


def backup_cli(cmd: str, args) -> int:
    from . import backup as bk
    data = _data()
    try:
        if cmd == "backup":
            pw = _password("Passwort für das Backup (min. 10): ", bk.MIN_PASSWORD)
            p = bk.create(data, pw, "cli", Path(args[1]) if len(args) > 1 else None)
            print(f"{G}✓{N} {p} ({p.stat().st_size // 1024} KB) – Passwort aufheben, ohne es lässt sich das Backup nicht öffnen.")
            print("  Die Mails selbst liegen in /var/mail/n8mail – mit der Systemsicherung mitnehmen.")
            return 0
        if len(args) < 2:
            print("Aufruf: n8m restore DATEI.n8mbak", file=sys.stderr)
            return 2
        pw = os.environ.get("N8M_PASSWORD")
        if pw is None:
            pw = getpass.getpass("Passwort des Backups: ")
        tmp = data / "restore-cli.tar"
        try:
            m = bk.open_backup(Path(args[1]), pw, tmp)
            res = bk.apply(tmp, data)
        finally:
            tmp.unlink(missing_ok=True)
        print(f"{G}✓{N} Backup von {m.get('host')} ({m.get('version')}) eingespielt – alter Stand in {res['kept']}.")
        print("  Jetzt: systemctl start n8m – danach im Admin-Center „Mailserver → Anwenden“.")
        return 0
    except bk.BackupError as e:
        print(f"{R}✗{N} {e}", file=sys.stderr)
        return 2


def import_portal_cli(args) -> int:
    """📦 Umzug: ein Backup des N8-Portals (adn-frn-server, .frnbak) übernehmen – Benutzer, N8-Mail, 2FA, Kalender."""
    from . import portalimport as pi
    if len(args) < 2:
        print("Aufruf: n8m import-portal DATEI.frnbak", file=sys.stderr)
        return 2
    data = _data()
    pw = os.environ.get("N8M_PASSWORD")
    if pw is None:
        pw = getpass.getpass("Passwort des Portal-Backups: ")
    tmp = data / "portal-import-cli.tar"
    try:
        pi.open_portal_backup(Path(args[1]), pw, tmp)
        prev = pi.preview(tmp)
        c = _ctx()
        res = pi.apply(tmp, c.db, data, os.environ.get("SUDO_USER") or "console")
        pi.remember(c.db, res, prev.get("manifest"))
    except pi.ImportError_ as e:
        print(f"{R}✗{N} {e}", file=sys.stderr)
        return 2
    finally:
        tmp.unlink(missing_ok=True)
    t = res["tables"]
    print(f"{G}✓{N} Aus dem Portal übernommen: {t.get('users', 0)} Benutzer, {t.get('mail_aliases', 0)} Aliase, "
          f"{t.get('mail_shared', 0)} freigegebene Postfächer, {res['dav']} Kalender-/Adressbuchdateien, {res['settings']} Einstellungen.")
    print(f"  Alter Stand von N8M-Groupware: {res['kept']}")
    print("  Mails und DKIM-Schlüssel vom alten Server holen (siehe docs/de/umzug.md), dann: systemctl start n8m")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("run", "serve"):
        from .app import main as run
        run()
        return 0
    cmd = args[0]
    if cmd == "set-superadmin" and len(args) > 1:
        c = _ctx()
        c.auth.set_superadmin(args[1], _password(f"Passwort für {args[1]} (min. 10): "))
        print(f"{G}✓{N} {args[1]} ist der Superadmin.")
        return 0
    if cmd == "reset-password" and len(args) > 1:
        c = _ctx()
        c.auth.reset(args[1], _password(f"Neues Passwort für {args[1]} (min. 10): "))
        print(f"{G}✓{N} Passwort von {args[1]} gesetzt. Alle Sitzungen von {args[1]} beendet.")
        return 0
    if cmd == "show-settings":
        c = _ctx()
        s = c.settings.all()
        s.pop("mail.relay_password", None)
        s.pop("feed.key", None)
        s["_superadmin"] = c.auth.has_superadmin()
        print(json.dumps(s, ensure_ascii=False, indent=1))
        return 0
    if cmd == "apply-setup" and len(args) > 1:
        return apply_setup(args[1])
    if cmd in ("backup", "restore"):
        return backup_cli(cmd, args)
    if cmd == "import-portal":
        return import_portal_cli(args)
    if cmd in ("db-status", "db-salt", "db-encrypt", "db-key-recover"):
        return dbcrypt_cli(cmd)
    if cmd == "behind-proxy":
        # Behind a reverse proxy (N8M_BEHIND_PROXY=1 in install.sh): nginx takes ports 80/443 and the domain.
        c = _ctx()
        before = {"https_was": bool(c.settings.get("https.enabled")), "domain": c.settings.get("https.domain") or "",
                  "email": c.settings.get("https.email") or "", "title": c.settings.get("dashboard.title") or ""}
        if before["https_was"]:
            c.settings.update({"https.enabled": False}, "install")
        print(json.dumps(before))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
