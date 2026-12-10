"""Härtung: strenge Content-Security-Policy ohne Inline-Code (static/act.js) und kleine Anfragen (N8 Guard + JSON beim Lesen begrenzt)."""
import glob
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

H = {"X-N8": "1"}
ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
PAGES = ["admin.html", "n8m.html"]
INLINE = re.compile(r"""\son(click|change|submit|input|keydown|keyup|error|load|toggle|mouse\w+|focus|blur)\s*=\s*\\?["']""", re.I)


@pytest.fixture
def client(app_mod):
    app_mod.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(app_mod.app) as c:
        c.A = app_mod
        yield c


def _scripts():
    return sorted(glob.glob(str(STATIC / "*.js")))


# ------------------------------------------------------------------ CSP
def test_no_inline_handlers_or_scripts():
    for f in _scripts() + [str(STATIC / p) for p in PAGES]:
        text = Path(f).read_text(encoding="utf-8")
        m = INLINE.search(text)
        assert m is None, f"Inline-Handler in {f}: {m and m.group(0)}"
        assert 'href="javascript:' not in text
    for p in PAGES:
        html = (STATIC / p).read_text(encoding="utf-8")
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) is None, f"Inline-<script> in {p}"
        assert "/static/act.js" in html
        # act.js vor allen Seitenskripten (ACT() wird beim Zeichnen gebraucht)
        assert html.index("/static/act.js") < min(html.index(s) for s in ("/static/admin.js", "/static/n8m.js") if s in html)


def test_every_handler_name_is_a_global_function():
    js = "\n".join(Path(f).read_text(encoding="utf-8") for f in _scripts())
    markup = js + "".join((STATIC / p).read_text(encoding="utf-8") for p in PAGES)
    names = set(re.findall(r'data-(?:click|change|input|submit|toggle|enter)="([A-Za-z_$][\w$]*)"', markup))
    assert len(names) > 40
    for n in names:
        assert re.search(rf"(?m)^\s*(async\s+)?function\s+{re.escape(n)}\(", js) or re.search(rf"window\.{re.escape(n)}\s*=", js), \
            f"Handler {n} ist keine globale Funktion"


def test_act_placeholders_and_image_fallback():
    act = (STATIC / "act.js").read_text(encoding="utf-8")
    for p in ("'@this'", "'@event'", "'@value'", "'@checked'", "'@form'"):
        assert p in act
    assert "dataset.err === 'src'" in act and "[data-stop]" in act


def test_csp_header_without_unsafe_inline_scripts(client):
    for path in ("/", "/admin", "/n8m", "/api/info"):
        csp = client.get(path).headers["content-security-policy"]
        script = next(p for p in csp.split(";") if p.strip().startswith("script-src"))
        assert script.strip() == "script-src 'self'", path
        assert "object-src 'none'" in csp
    # die gemeinsame n8_security.py bleibt unverändert – die strengere Regel kommt über csp=
    assert "script-src 'self' 'unsafe-inline'" in client.A._sec.CSP


def test_footer_links_have_space():
    assert ".site-footer .n8legal-links" in (STATIC / "app.css").read_text(encoding="utf-8")


# ------------------------------------------------------------------ Größen
def test_request_size_limits(client):
    A = client.A
    r = client.post("/api/auth/login", content=b"x" * (9 * 1024 * 1024), headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 413                                       # N8 Guard: 8 MB
    r = client.post("/api/auth/login", content=b" " * (5 * 1024 * 1024) + b"{}", headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 413                                       # JSON: 4 MB, beim Lesen begrenzt
    assert A.json_limit("/api/mail/send") == 64 * 1024 * 1024 and A.json_limit("/api/admin/settings") == 4 * 1024 * 1024
    big = dict(A.BIG_BODIES)
    assert big["/api/mail/"] == big["/microsoft-server-activesync"] == big["/ews/"] == 64 * 1024 * 1024
    # Mail darf größer – hier scheitert es erst an der Anmeldung, nicht an der Größe
    r = client.post("/api/mail/send", content=b" " * (9 * 1024 * 1024) + b"{}", headers={**H, "Content-Type": "application/json"})
    assert r.status_code != 413


def test_json_body_is_still_readable_twice(client):
    r = client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    assert r.status_code == 200
