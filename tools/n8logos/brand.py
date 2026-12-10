#!/usr/bin/env python3
"""N8schicht logo set → app icons and documentation (the same in every N8schicht project).

    brand.py icons <set-dir> <system> <out-dir> [name]
        favicon-16.png / favicon-32.png / favicon.ico (16+32+48, from the mini badge – readable when small),
        apple-touch-icon.png (180), icon-192.png, icon-512.png (from the full icon) and site.webmanifest.

    brand.py docs <set-dir> <repo-dir> <system> <lang> <file.md> [...]
        copies the logos into <repo>/docs/images/n8logos/ and puts, idempotent between markers,
        – the wide logo of the system above the first heading  (<!-- n8logo --> … <!-- /n8logo -->)
        – the "part of the N8schicht family" strip at the end   (<!-- n8family --> … <!-- /n8family -->)
        A file can name its own system: "aprs=docs/de/aprs.md"; "!readme.md" keeps its own banner (only the strip).

Needs rsvg-convert (librsvg2-bin) and Pillow.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

FAMILY = [  # system id, repository – the strip under every page
    ("frn", "adn-frn-server"), ("hblink4", "HBlink4-FreeRadioID"), ("crosslink", "N8Crosslink"),
    ("hotspot", "N8-HotSpot"), ("client", "N8-Client"), ("groupware", "n8m-groupware"),
]
GH = "https://github.com/dhartmann1979/"
PART = {"de": "Teil der <b>N8schicht</b>-Familie", "en": "Part of the <b>N8schicht</b> family",
        "fr": "Fait partie de la famille <b>N8schicht</b>", "fr-BE": "Fait partie de la famille <b>N8schicht</b>",
        "hu": "Az <b>N8schicht</b> család része", "sv": "En del av <b>N8schicht</b>-familjen",
        "nl": "Onderdeel van de <b>N8schicht</b>-familie", "it": "Parte della famiglia <b>N8schicht</b>",
        "es": "Parte de la familia <b>N8schicht</b>"}


def png(svg: Path, size: int) -> bytes:
    return subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), str(svg)], check=True, capture_output=True).stdout


def titles(set_dir: Path) -> dict:
    return {s["id"]: s for s in json.loads((set_dir / "set.json").read_text())["systems"]}


def icons(set_dir: Path, system: str, out: Path, name: str = "") -> None:
    from PIL import Image
    out.mkdir(parents=True, exist_ok=True)
    full, mini = set_dir / f"{system}.svg", set_dir / f"{system}-mini.svg"
    for n in (16, 32):
        (out / f"favicon-{n}.png").write_bytes(png(mini, n))
    big = Image.open(io.BytesIO(png(mini, 256))).convert("RGBA")
    big.save(out / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    for n, f in ((180, "apple-touch-icon.png"), (192, "icon-192.png"), (512, "icon-512.png")):
        (out / f).write_bytes(png(full, n))
    t = titles(set_dir).get(system, {})
    (out / "site.webmanifest").write_text(json.dumps({
        "name": name or t.get("title", system), "short_name": (name or t.get("title", system))[:12],
        "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
        "theme_color": "#0b1020", "background_color": "#0b1020", "display": "standalone"}, ensure_ascii=False, indent=2) + "\n")


def _block(text: str, tag: str, new: str, where: str) -> str:
    """Replace our own block. Markers count only on a line of their own – a mention in the text is never touched –
    the logo block only at the very top, the family strip only at the very end."""
    if where == "top":
        rx = re.compile(rf"\A\s*^<!-- {tag} -->$.*?^<!-- /{tag} -->$\n*", re.S | re.M)
        return new + "\n" + rx.sub("", text, count=1).lstrip("\n")
    rx = re.compile(rf"\n*^<!-- {tag} -->$(?:(?!^<!-- {tag} -->$).)*?^<!-- /{tag} -->$\s*\Z", re.S | re.M)
    return rx.sub("", text, count=1).rstrip("\n") + "\n\n" + new + "\n"


def docs(set_dir: Path, repo: Path, system: str, lang: str, files) -> None:
    t = titles(set_dir)
    dest = repo / "docs" / "images" / "n8logos"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        foot_only = f.startswith("!")                       # "!readme.md": the page has its own banner – only the family strip
        f = f.lstrip("!")
        sysid, f = (f.split("=", 1) if "=" in f else (system, f))
        p = repo / f
        rel = os.path.relpath(dest, p.parent)
        for name in (f"{sysid}-logo.png",) + tuple(f"{s}-mini.svg" for s, _ in FAMILY):
            shutil.copy2(set_dir / name, dest / name)
        title = t[sysid]["title"]
        head = (f'<!-- n8logo -->\n<p align="center"><img src="{rel}/{sysid}-logo.png" alt="{title}" width="340"></p>\n<!-- /n8logo -->\n')
        icons_ = " ".join(f'<a href="{GH}{r}"><img src="{rel}/{s}-mini.svg" width="34" alt="{t[s]["title"]}" title="{t[s]["title"]}"></a>'
                          for s, r in FAMILY)
        foot = (f'<!-- n8family -->\n---\n<p align="center"><sub>{PART.get(lang, PART["de"])}</sub><br>\n{icons_}\n</p>\n<!-- /n8family -->')
        s = p.read_text()
        if not foot_only:
            s = _block(s, "n8logo", head, "top")
        s = _block(s, "n8family", foot, "end")
        p.write_text(s)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["icons"]:
        icons(Path(a[1]), a[2], Path(a[3]), a[4] if len(a) > 4 else "")
    elif a[:1] == ["docs"]:
        docs(Path(a[1]), Path(a[2]), a[3], a[4], a[5:])
    else:
        sys.exit(__doc__)
