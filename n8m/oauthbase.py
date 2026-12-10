"""OAuth helpers of N8-Mail (from mcpauth.py of the N8-Portal): errors, PKCE, hashing, the page frame of the consent page."""
from __future__ import annotations

import base64
import hashlib
import html
import re
import secrets
from typing import Dict

LOOPBACK = re.compile(r"^http://(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?$")


class OAuthError(Exception):
    def __init__(self, error: str, desc: str = "", status: int = 400):
        super().__init__(desc or error)
        self.error, self.desc, self.status = error, desc, status

    def body(self) -> Dict[str, str]:
        return {"error": self.error, "error_description": self.desc} if self.desc else {"error": self.error}


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _pkce(verifier: str, challenge: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier or ""):
        return False
    d = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return secrets.compare_digest(d, challenge)


def page(title: str, body: str) -> str:
    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{html.escape(title)}</title><link rel="icon" href="/static/n8logos/icons/n8m/favicon-32.png">
<style>
:root{{color-scheme:dark}}*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;font:15px/1.5 Inter,system-ui,-apple-system,Segoe UI,sans-serif;
color:#e6edf3;background:radial-gradient(1200px 600px at 20% -10%,#1d3b6b55,transparent),radial-gradient(900px 500px at 110% 110%,#5b2a8655,transparent),#0b1020}}
.card{{width:min(560px,100%);background:rgba(20,28,48,.86);border:1px solid rgba(255,255,255,.1);border-radius:22px;padding:28px 30px;
box-shadow:0 24px 60px rgba(0,0,0,.45);backdrop-filter:blur(14px)}}
.head{{display:flex;gap:14px;align-items:center;margin-bottom:18px}}.head img{{width:56px;height:56px;border-radius:14px}}
h1{{font-size:20px;margin:0}}.sub{{color:#9aa4b8;font-size:13px}}
.who{{background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08);border-radius:14px;padding:12px 14px;margin:14px 0}}
.who b{{color:#fff}}.host{{font-family:ui-monospace,monospace;color:#5ac8fa;font-weight:700}}
.warn{{background:rgba(255,214,10,.08);border:1px solid rgba(255,214,10,.35);color:#ffe27a;border-radius:12px;padding:10px 12px;font-size:13px;margin:10px 0}}
.err{{background:rgba(255,99,99,.1);border:1px solid rgba(255,99,99,.4);color:#ffb3b3;border-radius:12px;padding:10px 12px;margin:10px 0}}
h2{{font-size:12px;letter-spacing:.07em;text-transform:uppercase;color:#9aa4b8;margin:18px 0 8px}}
label.sc{{display:flex;gap:10px;align-items:center;padding:7px 2px;cursor:pointer}}input[type=checkbox]{{width:18px;height:18px;accent-color:#5ac8fa}}
.row{{display:flex;flex-direction:column;gap:6px;margin:10px 0}}
input[type=text],input[type=password],select{{width:100%;padding:10px 12px;border-radius:11px;border:1px solid rgba(255,255,255,.14);
background:#0d1424;color:#e6edf3;font:inherit}}
.btns{{display:flex;gap:10px;justify-content:flex-end;margin-top:22px}}
button{{font:inherit;font-weight:700;border-radius:999px;padding:10px 20px;border:1px solid rgba(255,255,255,.14);cursor:pointer;
background:rgba(255,255,255,.06);color:#e6edf3}}button.go{{background:#5ac8fa;color:#06121f;border-color:#5ac8fa}}
.foot{{color:#7d879b;font-size:12px;margin-top:18px}}
button.pk{{padding:6px 14px;font-size:13px;margin-left:6px}}input[name=code]:not(:placeholder-shown){{letter-spacing:.12em}}
</style></head><body><main class="card">{body}</main></body></html>"""
