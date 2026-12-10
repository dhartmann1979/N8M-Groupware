"""⚖️ 2.53: Impressum und Datenschutzerklärung (N8 Legal) – öffentlich lesbar, nur für Admins änderbar."""
import pytest
from fastapi.testclient import TestClient

from n8m import n8_legal

H = {"X-N8": "1"}


@pytest.fixture
def client(app_mod):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", "chef-passwort-1")
    with TestClient(A.app, base_url="https://www.example.org") as c:
        yield c


def test_public_pages_with_defaults(client):
    r = client.get("/impressum")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "Dennis Prohl" in r.text and "info(at)auf-der-nachtschicht.de" in r.text and "§ 5 DDG" in r.text
    d = client.get("/datenschutz")
    assert d.status_code == 200 and "Datenschutzerklärung" in d.text and "E-Mail-Postfächer" in d.text
    assert client.get("/api/legal").json()["impressum"] == "/impressum"


def test_admin_only_and_save(client):
    assert client.get("/api/admin/legal").status_code == 401
    assert client.post("/api/admin/legal", json={"data": {"name": "X"}}, headers=H).status_code == 401
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    d = client.get("/api/admin/legal").json()
    assert d["data"]["confirmed"] is False and d["warnings"]
    r = client.post("/api/admin/legal", json={"data": {"name": "Erika Muster", "street": "Weg 1", "zip_city": "12345 Ort",
                                                       "email": "erika@example.org", "email_obfuscate": False,
                                                       "extra": "**fett** <script>alert(1)</script>"}}, headers=H)
    assert r.status_code == 200 and r.json()["warnings"] == []
    page = client.get("/impressum").text
    assert "Erika Muster" in page and "mailto:erika@example.org" in page and "<strong>fett</strong>" in page
    assert "<script>alert(1)" not in page
    assert client.post("/api/admin/legal", json={"data": {"email": "kaputt"}}, headers=H).status_code == 400
    client.post("/api/admin/legal/reset", json={}, headers=H)
    assert "Dennis Prohl" in client.get("/impressum").text


def test_custom_privacy_text():
    s = {}
    lg = n8_legal.N8Legal(lambda: s.get("v"), lambda d: s.__setitem__("v", d), system="T")
    lg.admin_set({"privacy_mode": "custom", "privacy_custom": "# Eigene Erklärung\n\n- Punkt"})
    html = lg.page("datenschutz")
    assert "Eigene Erklärung" in html and "<li>Punkt</li>" in html


# ---------------------------------------------------------------- 2.65: vom Portal übernehmen (N8 Legal 1.1)
class Net:
    """Mehrere N8-Systeme im Speicher: url → System; zählt Abrufe und übertragene Bytes."""

    def __init__(self):
        self.sites, self.calls, self.bytes, self.status = {}, [], 0, []

    def fetch(self, url, headers):
        base = url[: -len(n8_legal.EXPORT_PATH)]
        self.calls.append((url, dict(headers)))
        lg = self.sites.get(base)
        if lg is None:
            raise OSError("Name or service not known")
        exp = lg.export()
        tag = lg.etag(exp)
        if headers.get("If-None-Match") == tag:
            self.status.append(304)
            return 304, {"etag": tag}, b""
        raw = n8_legal.json.dumps(exp).encode()
        self.bytes += len(raw)
        self.status.append(200)
        return 200, {"etag": tag}, raw


def make(net, url=None, system="T", features=("accounts",)):
    s = {}
    lg = n8_legal.N8Legal(lambda: s.get("v"), lambda d: s.__setitem__("v", d), system=system, features=features,
                          sync_load=lambda: s.get("sync"), sync_save=lambda d: s.__setitem__("sync", d), fetch=net.fetch,
                          source_url="https://www.portal.example")
    if url:
        net.sites[url] = lg
    lg._store = s
    return lg


PORTAL = {"name": "Erika Muster", "street": "Weg 1", "zip_city": "12345 Ort", "email": "erika@example.org"}


def test_default_takes_over_from_the_portal_and_only_transfers_changes():
    net = Net()
    portal = make(net, "https://www.portal.example", system="Portal")
    portal.admin_set(PORTAL)
    site = make(net, system="N8 Crosslink", features=("accounts", "zello"))
    assert site.sync_info()["mode"] == "portal" and not site.inherited()
    assert site.sync()["result"] == "updated" and site.inherited()
    assert site.data()["name"] == "Erika Muster" and site.warnings() == []
    page = site.page("datenschutz")
    assert "Erika Muster" in page and "N8 Crosslink" in page and "Zello" in page      # Vorlage passend zum eigenen System
    sent = net.bytes
    assert site.sync()["result"] == "unchanged" and net.status[-1] == 304 and net.bytes == sent   # nichts geändert → nichts übertragen
    assert net.calls[-1][1]["If-None-Match"]
    portal.admin_set({"phone": "0123 456"})
    assert site.sync()["result"] == "updated" and site.data()["phone"] == "0123 456" and net.bytes > sent
    with pytest.raises(n8_legal.LegalError):
        site.admin_set({"name": "Fremd"})                   # übernommen: hier nur ansehen


def test_portal_recognises_itself_and_backup_copy():
    net = Net()
    portal = make(net, "https://www.portal.example")
    portal.admin_set(PORTAL)
    assert portal.sync()["result"] == "self" and not portal.inherited() and portal.sync_info()["self"]
    portal.admin_set({"phone": "1"})                        # die Quelle bleibt änderbar
    assert portal.data()["phone"] == "1"
    backup = make(net)                                      # Backup: n8.legal und n8.legal.sync kommen gespiegelt vom Master
    backup._store.update(v=dict(portal._store["v"]), sync=dict(portal._store["sync"]))
    assert backup.sync()["result"] == "self" and backup.data()["phone"] == "1"


def test_own_details_and_switching():
    net = Net()
    portal = make(net, "https://www.portal.example")
    portal.admin_set(PORTAL)
    site = make(net)
    site.sync_set("local")
    assert site.sync()["result"] == "local" and not net.calls
    site.admin_set({"name": "Hans Eigen", "email": "hans@example.org"})
    assert site.data()["name"] == "Hans Eigen"
    site.sync_set("portal")
    assert site.sync()["result"] == "updated" and site.data()["name"] == "Erika Muster"
    assert site.local_data()["name"] == "Hans Eigen"         # eigene Angaben bleiben gespeichert
    with pytest.raises(n8_legal.LegalError):
        site.sync_set("portal", "http://example.org")       # nur https
    assert n8_legal.clean_url("www.example.org/pfad") == "https://www.example.org"


def test_first_sync_keeps_confirmed_own_details_of_other_operators():
    net = Net()
    portal = make(net, "https://www.portal.example")
    portal.admin_set(PORTAL)
    other = make(net)
    other.admin_set({"name": "Anderer Betreiber", "email": "x@example.net", "street": "A 1", "zip_city": "1 B"})
    assert other.sync()["result"] == "kept_local" and other.sync_info()["mode"] == "local"
    assert other.data()["name"] == "Anderer Betreiber"


def test_errors_keep_the_last_state_and_loops_end():
    net = Net()
    portal = make(net, "https://www.portal.example")
    portal.admin_set(PORTAL)
    site = make(net)
    site.sync()
    del net.sites["https://www.portal.example"]
    r = site.sync()
    assert r["result"] == "error" and site.data()["name"] == "Erika Muster" and site.warnings()
    # falsche Prüfsumme → nichts übernehmen
    bad = make(net, "https://bad.example")
    bad.admin_set({"name": "Böse", "email": "b@example.org"})
    real = bad.export

    def forged():
        e = real()
        e["data"]["name"] = "Gefälscht"
        return e
    bad.export = forged
    s2 = make(net)
    s2.sync_set("portal", "https://bad.example")
    assert s2.sync()["result"] == "error" and not s2.inherited()
    # A übernimmt von B, B von A → B erkennt sich als Ursprung, kein Kreislauf
    net2 = Net()
    a, b = make(net2, "https://a.example"), make(net2, "https://b.example")
    a.admin_set({"name": "A", "email": "a@example.org"}); b.admin_set({"name": "B", "email": "b@example.org"})
    a.sync_set("portal", "https://b.example"); b.sync_set("portal", "https://a.example")
    assert a.sync()["result"] == "updated" and a.data()["name"] == "B"
    assert b.sync()["result"] == "self" and b.data()["name"] == "B"


def test_export_endpoint_with_etag(client):
    r = client.get("/api/legal/export")
    assert r.status_code == 200 and r.headers["etag"].startswith('"n8l-')
    exp = r.json()
    assert exp["data"]["name"] == "Dennis Prohl" and exp["hash"] == n8_legal.digest(exp["data"]) and exp["origin"]
    again = client.get("/api/legal/export", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_admin_source_endpoints(client, app_mod):
    assert client.post("/api/admin/legal/source", json={"mode": "local"}, headers=H).status_code == 401
    client.post("/api/auth/login", json={"username": "chef", "password": "chef-passwort-1"}, headers=H)
    src = n8_legal.N8Legal(lambda: dict(PORTAL, confirmed=True), lambda d: None, system="Portal",
                           sync_load=lambda: {"instance": "p" * 32}, sync_save=lambda d: None)

    def fetch(url, headers):
        exp = src.export()
        return 200, {"etag": src.etag(exp)}, n8_legal.json.dumps(exp).encode()
    app_mod.LEGAL._fetch = fetch
    d = client.get("/api/admin/legal").json()
    assert d["sync"]["mode"] == "portal" and d["sync"]["url"] == n8_legal.DEFAULT_SOURCE
    r = client.post("/api/admin/legal/sync", json={}, headers=H).json()
    assert r["last"]["result"] == "updated" and r["sync"]["inherited"] and "Erika Muster" in client.get("/impressum").text
    assert client.post("/api/admin/legal", json={"data": {"name": "X"}}, headers=H).status_code == 400
    r = client.post("/api/admin/legal/source", json={"mode": "local"}, headers=H).json()
    assert r["sync"]["mode"] == "local" and "Dennis Prohl" in client.get("/impressum").text
    assert client.post("/api/admin/legal/source", json={"mode": "x"}, headers=H).status_code == 400
