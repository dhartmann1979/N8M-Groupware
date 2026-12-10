"""N8 Guard (same file in every N8 system): request budget per IP, websocket limit, body size, login lockout."""
import asyncio
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for _m in ("n8m.n8_guard", "dashboard.n8_guard", "n8crosslink.n8_guard", "n8hotspot.n8_guard"):
    try:
        G = importlib.import_module(_m)
        break
    except ImportError:
        continue


def _scope(path="/api/x", ip="192.0.2.1", kind="http", method="GET", headers=()):
    return {"type": kind, "path": path, "method": method, "client": (ip, 1234), "headers": list(headers)}


def _run(guard, scope):
    sent = []

    async def send(m):
        sent.append(m)

    async def recv():
        return {"type": "http.request"}
    asyncio.run(guard(scope, recv, send))
    return sent


def test_budget_per_ip_and_kind():
    calls = []

    async def app(scope, receive, send):
        calls.append(scope["path"])
    g = G.Guard(app, api_per_min=3, page_per_min=2)
    for _ in range(3):
        assert _run(g, _scope()) == []
    r = _run(g, _scope())
    assert r[0]["status"] == 429 and (b"retry-after", b"20") in r[0]["headers"]
    assert _run(g, _scope(path="/static/app.js")) == []               # static files are never limited
    assert _run(g, _scope(ip="192.0.2.2")) == []                      # other IPs unaffected
    assert _run(g, _scope(ip="127.0.0.1")) == []                      # local proxy / keep-alive
    assert len(calls) == 6


def test_body_size_and_websockets():
    async def app(scope, receive, send):
        await asyncio.sleep(0)
    g = G.Guard(app, max_body=100, ws_per_ip=1)
    r = _run(g, _scope(method="POST", headers=[(b"content-length", b"1000")]))
    assert r[0]["status"] == 413
    g.ws_open["192.0.2.5"] = 1                                       # one websocket already open
    r = _run(g, _scope(path="/ws", ip="192.0.2.5", kind="websocket"))
    assert r[0]["type"] == "websocket.close"


def test_login_guard():
    lg = G.LoginGuard(per_ip=10, per_user=5)
    for _ in range(5):
        lg.failed("192.0.2.7", "chef")
    assert not lg.allowed("192.0.2.7", "chef") and lg.allowed("192.0.2.7", "other")
    for i in range(5):
        lg.failed("192.0.2.7", f"u{i}")
    assert not lg.allowed("192.0.2.7", "anyone")                     # changing names from one IP does not help
    assert lg.allowed("192.0.2.8", "chef")


def test_memory_is_bounded():
    g = G.Guard(lambda *a: None, max_ips=100)
    for i in range(1000):
        g.take(f"10.0.{i // 250}.{i % 250}", "api")
    assert len(g.buckets) <= 100


def test_chunked_body_is_cut_off():
    """1.1: a body without Content-Length is counted while it arrives – over max_body the client gets 413."""
    got = {}

    async def app(scope, receive, send):
        body = b""
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                got["disconnect"] = True
                break
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        got["body"] = body
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    g = G.Guard(app, max_body=100)
    sent, chunks = [], [{"type": "http.request", "body": b"x" * 60, "more_body": True}] * 5

    async def send(m):
        sent.append(m)

    async def recv():
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}
    asyncio.run(g(_scope(method="POST", headers=[(b"transfer-encoding", b"chunked")]), recv, send))
    assert got.get("disconnect") and len(got["body"]) <= 100
    assert [m.get("status") for m in sent if m["type"] == "http.response.start"] == [413]
    small = _run(g, _scope(method="POST"))                          # small bodies pass as before
    assert small and small[0]["status"] == 200


def test_big_body_only_for_named_paths():
    """1.2: max_body stays small; only the paths in ``big`` (e.g. restoring a backup) may send more."""
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    g = G.Guard(app, max_body=100, big=(("/api/admin/restore", 10_000),))
    big = [(b"content-length", b"5000")]
    assert _run(g, _scope(path="/api/login", method="POST", headers=big))[0]["status"] == 413
    assert _run(g, _scope(path="/api/admin/restore", method="POST", headers=big))[0]["status"] == 200
    assert _run(g, _scope(path="/api/admin/restore/inspect", method="POST", headers=big))[0]["status"] == 200
    too_big = [(b"content-length", b"20000")]
    assert _run(g, _scope(path="/api/admin/restore", method="POST", headers=too_big))[0]["status"] == 413
    assert g.body_limit("/api/x") == 100 and g.body_limit("/api/admin/restore") == 10_000


def test_big_body_prefix_ignores_case():
    """1.2.1: ActiveSync/EWS clients write their paths in any case – the big limit must still apply."""
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    g = G.Guard(app, max_body=100, big=(("/Microsoft-Server-ActiveSync", 10_000),))
    big = [(b"content-length", b"5000")]
    for path in ("/Microsoft-Server-ActiveSync", "/microsoft-server-activesync", "/MICROSOFT-SERVER-ACTIVESYNC"):
        assert _run(g, _scope(path=path, method="POST", headers=big))[0]["status"] == 200
    assert g.body_limit("/microsoft-server-ACTIVESYNC") == 10_000 and g.body_limit("/other") == 100
