#!/usr/bin/env python3
"""N8schicht logo set – one design for every N8schicht project (night-sky badge, crescent moon, antenna, „N8“, product pill).

    python3 tools/n8logos/make.py          → static/n8logos/*.svg|png and static/n8logos/set.json

Per system three files (SVG, plus PNG renders with rsvg-convert if present):
  <id>.svg / <id>.png             app icon / badge 512×512 (favicon, link list, news)
  <id>-logo.svg / <id>-logo.png   wide logo 1200×360 (header of a news item, docs, social media)
  <id>-symbol.svg                 the symbol alone on transparent background (inline icon)
  <id>-mini.svg                   small badge (symbol on the night sky) – link lists, favicons, readable down to 16 px
The same files are copied into every N8schicht repository (link lists use them across the systems).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "static" / "n8logos"
FONT = "'SF Pro Display','Inter','Segoe UI','Helvetica Neue',Arial,sans-serif"

# glyphs: drawn around (0, 0), about 130 px wide – used in the badge (at 392/318), in the wide logo and as symbol
G = {
    "mic": '''<rect x="-22" y="-62" width="44" height="78" rx="22" fill="#0a84ff" stroke="#c9dcff" stroke-width="5"/>
      <g stroke="#c9dcff" stroke-width="5" opacity="0.8"><line x1="-12" y1="-38" x2="12" y2="-38"/><line x1="-12" y1="-24" x2="12" y2="-24"/><line x1="-12" y1="-10" x2="12" y2="-10"/></g>
      <path d="M-40 -6 Q-40 40 0 40 Q40 40 40 -6" fill="none" stroke="#9fb7e8" stroke-width="8" stroke-linecap="round"/>
      <path d="M0 40 L0 62 M-24 64 L24 64" stroke="#9fb7e8" stroke-width="8" stroke-linecap="round"/>''',
    "bars": '''<g stroke-linecap="round">
      <rect x="-58" y="20" width="22" height="34" rx="6" fill="#5ac8fa"/>
      <rect x="-26" y="-6" width="22" height="60" rx="6" fill="#0a84ff"/>
      <rect x="6" y="-32" width="22" height="86" rx="6" fill="#5e5ce6"/>
      <rect x="38" y="-58" width="22" height="112" rx="6" fill="#bf5af2"/></g>''',
    "nodes": '''<g stroke="#9fb7e8" stroke-width="7" stroke-linecap="round" opacity="0.9">
      <line x1="0" y1="-44" x2="-40" y2="26"/><line x1="0" y1="-44" x2="40" y2="26"/><line x1="-40" y1="26" x2="40" y2="26"/></g>
      <circle cx="0" cy="-44" r="17" fill="#0a84ff" stroke="#c9dcff" stroke-width="4"/>
      <circle cx="-40" cy="26" r="17" fill="#30d158" stroke="#c9dcff" stroke-width="4"/>
      <circle cx="40" cy="26" r="17" fill="#ff9f0a" stroke="#c9dcff" stroke-width="4"/>''',
    "hotspot": '''<path d="M28 -18 L28 -66" stroke="#9fb7e8" stroke-width="8" stroke-linecap="round"/>
      <circle cx="28" cy="-70" r="8" fill="#30d158"/>
      <g fill="none" stroke="#30d158" stroke-width="6" stroke-linecap="round" opacity="0.8"><path d="M8 -84 A28 28 0 0 0 8 -56"/><path d="M48 -84 A28 28 0 0 1 48 -56"/></g>
      <rect x="-60" y="-20" width="120" height="74" rx="14" fill="#1f2a5a" stroke="#c9dcff" stroke-width="5"/>
      <circle cx="-36" cy="4" r="7" fill="#30d158"/><circle cx="-14" cy="4" r="7" fill="#ffd60a"/><circle cx="8" cy="4" r="7" fill="#0a84ff"/>
      <rect x="-40" y="26" width="80" height="10" rx="5" fill="#5ac8fa" opacity="0.7"/>''',
    "dish": '''<path d="M-56 -8 A64 64 0 0 0 26 64 Z" fill="#ff9f0a" stroke="#c9dcff" stroke-width="5" stroke-linejoin="round"/>
      <path d="M-14 26 L30 -18" stroke="#c9dcff" stroke-width="6" stroke-linecap="round"/><circle cx="34" cy="-22" r="9" fill="#ffd60a"/>
      <g fill="none" stroke="#ffd60a" stroke-width="6" stroke-linecap="round"><path d="M46 -48 A36 36 0 0 1 60 -10" opacity="0.9"/><path d="M50 -72 A60 60 0 0 1 84 -8" opacity="0.55"/></g>
      <path d="M-10 52 L-24 70 L24 70 L10 52" fill="#9fb7e8"/>''',
    "mail": '''<rect x="-62" y="-42" width="124" height="88" rx="14" fill="#64d2ff" stroke="#c9dcff" stroke-width="5"/>
      <path d="M-56 -34 L0 10 L56 -34" fill="none" stroke="#0c1230" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="50" cy="-42" r="18" fill="#ff453a" stroke="#c9dcff" stroke-width="4"/>''',
    "groupware": '''<rect x="-6" y="-64" width="72" height="76" rx="11" fill="#f2f6ff" stroke="#c9dcff" stroke-width="4"/>
      <path d="M-6 -48 a11 11 0 0 1 11 -16 h50 a11 11 0 0 1 11 11 v13 h-72z" fill="#0f6cbd"/>
      <g fill="#0f6cbd"><rect x="5" y="-26" width="12" height="10" rx="2"/><rect x="24" y="-26" width="12" height="10" rx="2"/><rect x="43" y="-26" width="12" height="10" rx="2" opacity="0.45"/>
        <rect x="5" y="-10" width="12" height="10" rx="2" opacity="0.45"/><rect x="24" y="-10" width="12" height="10" rx="2" fill="#ff453a"/></g>
      <rect x="-68" y="-22" width="98" height="70" rx="12" fill="#64d2ff" stroke="#c9dcff" stroke-width="5"/>
      <path d="M-61 -14 L-19 18 L23 -14" fill="none" stroke="#0c1230" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="46" cy="40" r="24" fill="#30d158" stroke="#c9dcff" stroke-width="4"/>
      <circle cx="46" cy="32" r="8" fill="#ffffff"/><path d="M32 54 a14 12 0 0 1 28 0z" fill="#ffffff"/>''',
    "news": '''<rect x="-58" y="-56" width="104" height="116" rx="12" fill="#f2f6ff" stroke="#c9dcff" stroke-width="4"/>
      <rect x="-44" y="-42" width="76" height="22" rx="4" fill="#ff375f"/>
      <g stroke="#5a6b96" stroke-width="7" stroke-linecap="round"><line x1="-44" y1="-6" x2="32" y2="-6"/><line x1="-44" y1="12" x2="32" y2="12"/><line x1="-44" y1="30" x2="10" y2="30"/></g>
      <rect x="46" y="-30" width="20" height="90" rx="8" fill="#9fb7e8"/>''',
    "phone": '''<rect x="-38" y="-64" width="76" height="128" rx="16" fill="#1f2a5a" stroke="#c9dcff" stroke-width="5"/>
      <rect x="-28" y="-50" width="56" height="86" rx="6" fill="#0a84ff"/>
      <circle cx="0" cy="-8" r="16" fill="none" stroke="#ffd60a" stroke-width="6"/><path d="M0 8 L0 22" stroke="#ffd60a" stroke-width="6" stroke-linecap="round"/>
      <circle cx="0" cy="50" r="6" fill="#c9dcff"/>''',
    "radio": '''<path d="M-18 -40 L-18 -82" stroke="#9fb7e8" stroke-width="9" stroke-linecap="round"/>
      <rect x="-36" y="-44" width="72" height="112" rx="14" fill="#1f2a5a" stroke="#c9dcff" stroke-width="5"/>
      <rect x="-24" y="-30" width="48" height="26" rx="5" fill="#30d158"/>
      <g fill="#5a6b96"><circle cx="-12" cy="14" r="5"/><circle cx="0" cy="14" r="5"/><circle cx="12" cy="14" r="5"/><circle cx="-12" cy="28" r="5"/><circle cx="0" cy="28" r="5"/><circle cx="12" cy="28" r="5"/></g>
      <rect x="-24" y="42" width="48" height="12" rx="6" fill="#ff9f0a"/>''',
    "pin": '''<path d="M0 66 C-10 40 -54 6 -54 -20 A54 54 0 0 1 54 -20 C54 6 10 40 0 66 Z" fill="#ff453a" stroke="#c9dcff" stroke-width="5"/>
      <circle cx="0" cy="-20" r="20" fill="#f2f6ff"/><path d="M-8 -26 L8 -26 L0 -10 Z" fill="#ff453a"/>''',
    "moonstar": '''<path d="M-10 -62 l7 19 19 7 -19 7 -7 19 -7 -19 -19 -7 19 -7z" fill="#ffd60a"/>
      <circle cx="10" cy="22" r="44" fill="#5ac8fa" opacity="0.25"/><circle cx="10" cy="22" r="30" fill="#0a84ff"/>
      <path d="M-14 22 L34 22 M10 -2 L10 46" stroke="#c9dcff" stroke-width="6" stroke-linecap="round"/>''',
    "repeater": '''<g transform="translate(0 14) scale(0.78)"><path d="M0 -58 L-34 66 M0 -58 L34 66 M-20 14 L20 14 M-28 42 L28 42" stroke="#9fb7e8" stroke-width="8" stroke-linecap="round" fill="none"/>
      <circle cx="0" cy="-62" r="12" fill="#bf5af2"/>
      <g fill="none" stroke="#bf5af2" stroke-width="7" stroke-linecap="round"><path d="M-26 -86 A36 36 0 0 0 -26 -38"/><path d="M26 -86 A36 36 0 0 1 26 -38"/><path d="M-48 -100 A60 60 0 0 0 -48 -24" opacity="0.6"/><path d="M48 -100 A60 60 0 0 1 48 -24" opacity="0.6"/></g></g>''',
}
#        id            title (wide logo)          tagline                                   glyph       pill text        pill colours
SET = [
    ("n8schicht",  "Die N8schicht",           "Amateurfunk · FRN · DMR · APRS",          "moonstar", "N8SCHICHT",      ("#0a84ff", "#bf5af2")),
    ("frn",        "ADN-FRN-Server",          "Auf der NachtSchicht · FRN",              "mic",      "FRN",            ("#0a84ff", "#0a84ff")),
    ("hblink4",    "HBlink4 DMR",             "DMR-Server · FreeRadioID",                "repeater", "DMR",            ("#5e5ce6", "#bf5af2")),
    ("crosslink",  "N8 Crosslink",            "FRN · DMR · Zello",                       "nodes",    "CROSSLINK",      ("#0a84ff", "#bf5af2")),
    ("hotspot",    "N8 Hotspot",              "MMDVM · DMR-Hotspot",                     "hotspot",  "HOTSPOT",        ("#30d158", "#0a84ff")),
    ("gateway",    "N8 Gateway",              "Gateway · Bridges",                       "dish",     "GATEWAY",        ("#ff9f0a", "#ff375f")),
    ("mail",       "N8 Mail",                 "Mail · Kalender · Kontakte",              "mail",     "MAIL",           ("#64d2ff", "#0a84ff")),
    ("groupware",  "N8M-Groupware",           "Mail · Kalender · Kontakte · Exchange",   "groupware", "GROUPWARE",     ("#0f6cbd", "#64d2ff")),
    ("portal",     "N8 Portal",               "News · Live · Widgets",                   "news",     "PORTAL",         ("#ff375f", "#bf5af2")),
    ("client",     "N8 Client",               "FRN-Client für PC und Handy", "phone", "CLIENT",       ("#0a84ff", "#30d158")),
    ("walkitalki", "N8 WalkiTalki",           "Funkgerät in der Tasche",                 "radio",    "WALKITALKI",     ("#30d158", "#ff9f0a")),
    ("aprs",       "N8 APRS",                 "APRS-Karte · Server · Uplink",            "pin",      "APRS",           ("#ff453a", "#ff9f0a")),
    ("stats",      "N8 Statistik",            "Wer · wann · wie lange",                  "bars",     "STATS",          ("#5ac8fa", "#bf5af2")),
]

DEFS = '''<defs>
    <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#14204a"/><stop offset="0.55" stop-color="#0c1230"/><stop offset="1" stop-color="#251055"/></linearGradient>
    <radialGradient id="glow" cx="0.3" cy="0.28" r="0.6"><stop offset="0" stop-color="#ffd60a" stop-opacity="0.16"/><stop offset="1" stop-color="#ffd60a" stop-opacity="0"/></radialGradient>
    <linearGradient id="moon" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff3b0"/><stop offset="0.5" stop-color="#ffd60a"/><stop offset="1" stop-color="#ff9f0a"/></linearGradient>
    <linearGradient id="wave" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5ac8fa"/><stop offset="1" stop-color="#0a84ff"/></linearGradient>
    <linearGradient id="txt" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#c9dcff"/></linearGradient>
    <linearGradient id="pill" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient>
    <mask id="crescent"><rect x="-2000" y="-2000" width="5000" height="5000" fill="#fff"/><circle cx="186" cy="118" r="70" fill="#000"/></mask>
    {clip}
  </defs>'''
STARS = '''<g fill="#ffffff"><circle cx="300" cy="78" r="3.2" opacity="0.9"/><circle cx="300" cy="200" r="2.4" opacity="0.7"/><circle cx="60" cy="262" r="2.2" opacity="0.6"/>
      <circle cx="250" cy="150" r="1.8" opacity="0.6"/><circle cx="462" cy="292" r="2" opacity="0.5"/><path d="M262 54 l5 13 13 5 -13 5 -5 13 -5 -13 -13 -5 13 -5z" opacity="0.95"/></g>'''
ANTENNA = '''<g fill="none" stroke="url(#wave)" stroke-width="11" stroke-linecap="round"><path d="M-30 -30 A42 42 0 0 0 -30 30"/><path d="M30 -30 A42 42 0 0 1 30 30"/>
      <path d="M-52 -52 A74 74 0 0 0 -52 52" opacity="0.65"/><path d="M52 -52 A74 74 0 0 1 52 52" opacity="0.65"/></g>
    <circle r="12" fill="#5ac8fa"/><path d="M0 10 L-18 70 M0 10 L18 70 M-11 44 L11 44" stroke="#9fb7e8" stroke-width="7" stroke-linecap="round" fill="none"/>'''


def pill(text: str, cx: float, y: float, max_w: float = 420):
    fs, ls = 27, 5
    w = 56 + len(text) * (fs * 0.68 + ls)
    if w > max_w:
        fs = max(18, int(fs * max_w / w)); ls = 3; w = 56 + len(text) * (fs * 0.68 + ls)
    return (f'<rect x="{cx - w / 2:.0f}" y="{y}" width="{w:.0f}" height="48" rx="24" fill="url(#pill)" opacity="0.95"/>'
            f'<text x="{cx}" y="{y + 33}" text-anchor="middle" font-family="{FONT}" font-weight="800" font-size="{fs}" letter-spacing="{ls}" fill="#ffffff">{text}</text>')


def icon(sid, title, glyph, label, cols):
    clip = '<clipPath id="badge"><rect x="16" y="16" width="480" height="480" rx="112"/></clipPath>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="{title}">
  <!-- N8schicht logo set: {sid} (tools/n8logos/make.py) -->
  {DEFS.format(c1=cols[0], c2=cols[1], clip=clip)}
  <rect x="16" y="16" width="480" height="480" rx="112" fill="url(#sky)"/>
  <g clip-path="url(#badge)"><circle cx="150" cy="150" r="260" fill="url(#glow)"/>{STARS}
    <path d="M16 452 Q256 412 496 452 L496 496 L16 496z" fill="#070a1c" opacity="0.6"/></g>
  <circle cx="142" cy="146" r="78" fill="url(#moon)" mask="url(#crescent)"/>
  <g transform="translate(404 150)">{ANTENNA}</g>
  <text x="190" y="372" text-anchor="middle" font-family="{FONT}" font-weight="900" font-size="190" letter-spacing="-8" fill="url(#txt)">N<tspan fill="url(#moon)">8</tspan></text>
  <g transform="translate(392 318)">{G[glyph]}</g>
  {pill(label, 256, 406)}
</svg>
'''


def wide(sid, title, tag, glyph, label, cols):
    clip = '<clipPath id="badge"><rect x="0" y="0" width="1200" height="360" rx="72"/></clipPath>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 360" role="img" aria-label="{title}">
  <!-- N8schicht logo set: {sid}, wide (tools/n8logos/make.py) -->
  {DEFS.format(c1=cols[0], c2=cols[1], clip=clip)}
  <rect width="1200" height="360" rx="72" fill="url(#sky)"/>
  <g clip-path="url(#badge)"><circle cx="160" cy="120" r="300" fill="url(#glow)"/>
    <g fill="#ffffff"><circle cx="520" cy="60" r="3" opacity="0.9"/><circle cx="760" cy="40" r="2.2" opacity="0.7"/><circle cx="1020" cy="70" r="2.6" opacity="0.8"/>
      <circle cx="1150" cy="300" r="2" opacity="0.6"/><circle cx="640" cy="320" r="1.8" opacity="0.5"/><path d="M940 30 l4 11 11 4 -11 4 -4 11 -4 -11 -11 -4 11 -4z" opacity="0.95"/></g>
    <path d="M0 330 Q600 290 1200 330 L1200 360 L0 360z" fill="#070a1c" opacity="0.55"/></g>
  <g transform="translate(14 8) scale(0.62)"><circle cx="142" cy="146" r="78" fill="url(#moon)" mask="url(#crescent)"/></g>
  <text x="214" y="270" text-anchor="middle" font-family="{FONT}" font-weight="900" font-size="170" letter-spacing="-8" fill="url(#txt)">N<tspan fill="url(#moon)">8</tspan></text>
  <g transform="translate(404 198) scale(1.0)">{G[glyph]}</g>
  <line x1="480" y1="70" x2="480" y2="290" stroke="#c9dcff" stroke-opacity="0.25" stroke-width="3"/>
  <text x="520" y="176" font-family="{FONT}" font-weight="900" font-size="78" letter-spacing="-1" fill="url(#txt)"{' textLength="560" lengthAdjust="spacingAndGlyphs"' if len(title) > 12 else ''}>{title}</text>
  <text x="522" y="232" font-family="{FONT}" font-weight="600" font-size="34" fill="#c9dcff" opacity="0.85">{tag}</text>
  <g transform="translate(-256 0)">{pill(label, 1040, 262, 300).replace('x="1040"', 'x="1040"')}</g>
  <g transform="translate(1128 74) scale(0.5)">{ANTENNA}</g>
</svg>
'''


def symbol(sid, title, glyph, cols):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="-80 -90 160 170" role="img" aria-label="{title}">
  <!-- N8schicht logo set: {sid}, symbol only (tools/n8logos/make.py) -->
  <defs><linearGradient id="pill" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{cols[0]}"/><stop offset="1" stop-color="{cols[1]}"/></linearGradient></defs>
  {G[glyph]}
</svg>
'''


def mini(sid, title, glyph, cols):
    """Small badge for link lists and favicons: only the symbol on the night sky, readable down to 16 px."""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="{title}">
  <!-- N8schicht logo set: {sid}, mini badge (tools/n8logos/make.py) -->
  <defs><linearGradient id="sky" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#14204a"/><stop offset="0.55" stop-color="#0c1230"/><stop offset="1" stop-color="#251055"/></linearGradient>
    <linearGradient id="pill" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{cols[0]}"/><stop offset="1" stop-color="{cols[1]}"/></linearGradient>
    <linearGradient id="moon" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff3b0"/><stop offset="1" stop-color="#ff9f0a"/></linearGradient>
    <clipPath id="b"><rect width="128" height="128" rx="30"/></clipPath></defs>
  <rect width="128" height="128" rx="30" fill="url(#sky)"/>
  <g clip-path="url(#b)"><rect y="114" width="128" height="14" fill="url(#pill)"/></g>
  <path d="M24 14 a14 14 0 1 0 12 22 a11 11 0 1 1 -12 -22z" fill="url(#moon)"/>
  <g transform="translate(68 62) scale(0.62)">{G[glyph]}</g>
</svg>
'''


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rsvg = shutil.which("rsvg-convert")
    meta = []
    for sid, title, tag, glyph, label, cols in SET:
        files = {f"{sid}.svg": icon(sid, title, glyph, label, cols), f"{sid}-logo.svg": wide(sid, title, tag, glyph, label, cols),
                 f"{sid}-symbol.svg": symbol(sid, title, glyph, cols), f"{sid}-mini.svg": mini(sid, title, glyph, cols)}
        for name, text in files.items():
            (OUT / name).write_text(text, encoding="utf-8")
        if rsvg:
            subprocess.run([rsvg, "-w", "512", "-h", "512", "-o", str(OUT / f"{sid}.png"), str(OUT / f"{sid}.svg")], check=True)
            subprocess.run([rsvg, "-w", "1200", "-h", "360", "-o", str(OUT / f"{sid}-logo.png"), str(OUT / f"{sid}-logo.svg")], check=True)
        meta.append({"id": sid, "title": title, "tagline": tag, "pill": label})
    (OUT / "set.json").write_text(json.dumps({"set": "N8schicht", "version": 1, "systems": meta}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(SET)} systems → {OUT}")


if __name__ == "__main__":
    main()
