"""HTML from the N8 editor (webmail and news, 2.38) – reduced to a safe allowlist before it is stored or sent.

Only formatting survives: text styles (font, size, colour, bold, italic, underline, strike-through), alignment, lists, quotes,
headings, links (http, https, mailto), tables, line, pictures whose address the caller allows (``img_ok``). Everything else –
scripts, event handlers, forms, frames, foreign styles, ``javascript:`` – is dropped. Plain standard library (html.parser).
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Callable, Dict, List, Optional

TAGS = {"p", "div", "span", "br", "b", "strong", "i", "em", "u", "s", "strike", "del", "sub", "sup", "font", "ul", "ol", "li",
        "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "a", "img", "table", "thead", "tbody", "tr", "td", "th", "pre",
        "code", "figure", "figcaption", "small", "big", "mark"}
VOID = {"br", "hr", "img"}
DROP_WITH_CONTENT = {"script", "style", "head", "title", "iframe", "object", "embed", "noscript", "template", "svg", "math",
                     "form", "select", "textarea", "button", "video", "audio", "canvas"}
STYLE_PROPS = {"font-family", "font-size", "font-weight", "font-style", "text-decoration", "text-decoration-line", "color",
               "background-color", "text-align", "margin-left", "padding-left", "width", "max-width", "float", "line-height",
               "vertical-align", "border", "border-collapse", "text-indent", "display", "margin", "height"}
CLASSES = {"md-fig", "md-left", "md-right", "md-center", "md-gallery", "n2", "n3", "n4", "md-size", "md-s", "md-l", "md-xl",
           "md-inline", "n8-img", "n8-left", "n8-right", "n8-center",
           # 2.49: pictures with caption, galleries and looks (N8 Editor and MCP)
           "n8-fig", "n8-gallery", "n8-gcap", "n8-shadow", "n8-round", "n8-frame"}
BAD_VALUE = re.compile(r"url\s*\(|expression|javascript:|@import|behavio(u)?r|[<>\\]", re.I)


def _style(v: str) -> str:
    out = []
    for decl in str(v or "").split(";"):
        k, _, val = decl.partition(":")
        k, val = k.strip().lower(), val.strip()
        if k in STYLE_PROPS and val and len(val) < 120 and not BAD_VALUE.search(val):
            out.append(f"{k}: {val}")
    return "; ".join(out)


def _href(v: str) -> Optional[str]:
    v = str(v or "").strip()
    if re.fullmatch(r"/(dl|news)/\d{1,9}", v):          # 2.41: own downloads and news of this portal
        return v
    if re.fullmatch(r"/downloads(/[a-z0-9]{1,20})?", v):  # 2.62: download center, also one project
        return v
    return v if re.match(r"^(https?://|mailto:)", v, re.I) and not re.search(r"[\s\"'<>]", v) else None


class _Clean(HTMLParser):
    def __init__(self, img_ok: Callable[[str], bool]):
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.stack: List[str] = []
        self.skip = 0
        self.img_ok = img_ok

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag in DROP_WITH_CONTENT:
                self.skip += 1
            return
        if tag in DROP_WITH_CONTENT:
            self.skip = 1
            return
        if tag not in TAGS:
            return
        a: Dict[str, str] = {}
        for k, v in attrs:
            k = (k or "").lower()
            if k == "style":
                st = _style(v)
                if st:
                    a["style"] = st
            elif k == "class":
                c = " ".join(x for x in str(v or "").split() if x in CLASSES)
                if c:
                    a["class"] = c
            elif k == "href" and tag == "a":
                h = _href(v)
                if h:
                    a["href"] = h
                    a["target"] = "_blank"
                    a["rel"] = "noopener noreferrer"
            elif k == "src" and tag == "img":
                if v and self.img_ok(str(v)):
                    a["src"] = str(v)
            elif k in ("alt", "title") and tag in ("img", "a"):
                a[k] = str(v or "")[:200]
            elif k == "data-wrap" and tag in ("img", "figure", "div") and str(v or "") in ("left", "right", "center", "wide", "blockleft", "blockright", "inline"):
                a[k] = str(v)
            elif k == "data-gap" and tag in ("img", "figure", "div") and str(v or "").isdigit() and int(v) <= 100:
                a[k] = str(v)
            elif k in ("width", "height") and tag == "img" and str(v or "").isdigit():
                a[k] = str(v)
            elif k in ("colspan", "rowspan") and tag in ("td", "th") and str(v or "").isdigit():
                a[k] = str(v)
            elif k == "face" and tag == "font" and re.fullmatch(r"[\w ,'\-]{1,80}", str(v or "")):
                a[k] = str(v)
            elif k == "size" and tag == "font" and re.fullmatch(r"[1-7]", str(v or "")):
                a[k] = str(v)
            elif k == "color" and tag == "font" and re.fullmatch(r"#?[\w]{1,20}", str(v or "")):
                a[k] = str(v)
            elif k == "align" and tag in ("p", "div", "td", "th", "img") and str(v or "").lower() in ("left", "right", "center", "justify"):
                a[k] = str(v).lower()
        if tag == "img" and "src" not in a:
            return
        attr = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in a.items())
        self.out.append(f"<{tag}{attr}>")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1] == tag:
            self.stack.pop()
            self.out.append(f"</{tag}>")

    def handle_endtag(self, tag):
        if self.skip:
            if tag in DROP_WITH_CONTENT:
                self.skip -= 1
            return
        if tag in VOID or tag not in TAGS or tag not in self.stack:
            return
        while self.stack:
            t = self.stack.pop()
            self.out.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def clean(doc: str, img_ok: Optional[Callable[[str], bool]] = None, limit: int = 2_000_000) -> str:
    """The allowed part of an HTML fragment. img_ok(src) decides which pictures stay (default: none)."""
    p = _Clean(img_ok or (lambda s: False))
    p.feed(str(doc or "")[:limit])
    p.close()
    return p.result().strip()


def to_text(doc: str) -> str:
    """Plain text of an HTML fragment (for text/plain next to text/html)."""
    s = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", "", str(doc or ""))
    s = re.sub(r"(?i)<li[^>]*>", "\n• ", s)
    s = re.sub(r'(?is)<a\s[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', lambda m: m.group(2) + (f" ({m.group(1)})" if m.group(1) not in m.group(2) else ""), s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</ul>|</ol>|</blockquote>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()
