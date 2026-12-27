#!/usr/bin/env python3
"""Render the control pages that the thresholds in scripts/ops/ai-visual.py rest on.

Usage (in Hako, where chromium is on PATH): controls.py OUTPUT_DIRECTORY
"""

import shutil
import subprocess
import sys
from pathlib import Path

PAGE = """<!doctype html><meta charset="utf-8"><style>
body {{ margin:0; width:1280px; font:14px "DejaVu Sans",sans-serif; color:#202b38; background:#f5f6f7 }}
main {{ padding:32px 48px }} h1 {{ font-size:28px }}
.row {{ display:flex; gap:16px; align-items:center; height:56px; border-bottom:1px solid #dfe3e6 }}
.name {{ width:420px }} .count {{ width:80px; font-size:12px }}
button {{ font:13px "DejaVu Sans",sans-serif; height:32px; padding:0 12px; border:0; border-radius:6px;
  color:#fff; background:#245c78; white-space:nowrap; overflow:hidden }}
svg {{ width:16px; height:16px }}
{style}
</style><main><h1>Aufgaben im Arbeitsbereich</h1>{rows}</main>"""

ICON = '<svg viewBox="0 0 16 16" fill="none" stroke="#586671" stroke-width="2"><circle cx="8" cy="8" r="6"/><path d="M8 4v4l3 2"/></svg>'

# name -> (stylesheet, text replacements). "harmless-" must pass, "real-" must fail.
CONTROLS = {
    "base": ("", ()),
    "harmless-rerender": ("", ()),
    "harmless-subpixel-quarter": (
        ".name,button{position:relative;transform:translateX(.25px)}",
        (),
    ),
    "harmless-subpixel-half": ("main{transform:translate(.5px,.5px)}", ()),
    "harmless-shift-button": ("#save{position:relative;left:1px}", ()),
    "harmless-shift-icon": (".row:nth-of-type(3) svg{position:relative;top:1px}", ()),
    "harmless-shift-label": (
        ".row:nth-of-type(2) .name{position:relative;left:1px}",
        (),
    ),
    "harmless-colour-rounding": ("button{background:#265e7a}", ()),
    "real-clipped-label": ("#save{width:78px}", ()),
    "real-button-colour": ("#save{background:#2e7d4f}", ()),
    "real-missing-icon": (".row:nth-of-type(3) svg{visibility:hidden}", ()),
    "harmless-subpixel-three-quarters": ("main{transform:translate(.75px,.25px)}", ()),
    "harmless-subpixel-vertical": ("main{transform:translateY(.5px)}", ()),
    "harmless-grayscale-aa": (
        "body{-webkit-font-smoothing:antialiased;will-change:transform}",
        (),
    ),
    "real-changed-word": ("", (("Rechnung prüfen", "Rechnung senden"),)),
    "real-digit-13-to-18": ("", ((">13<", ">18<"),)),
    "real-digit-7-to-8": ("", ((">27<", ">28<"),)),
    "real-digit-4-to-1": ("", ((">4<", ">1<"),)),
    "real-digit-9-to-8": ("", ((">9<", ">8<"),)),
    "real-digit-13-to-19": ("", ((">13<", ">19<"),)),
    "real-umlaut": (
        "",
        (("Startseite auf dem Handy prüfen", "Startseite auf dem Handy prufen"),),
    ),
    "real-missing-divider": (".row:nth-of-type(4){border-color:transparent}", ()),
    "real-moved-button": ("#save{position:relative;left:6px}", ()),
}


def page(style, replacements):
    rows = "".join(
        f'<div class="row">{ICON}<span class="name">{name}</span><span class="count">{count}</span>'
        f"<button{' id=save' if index == 1 else ''}>Speichern</button></div>"
        for index, (name, count) in enumerate(
            (
                ("Startseite auf dem Handy prüfen", "13"),
                ("Rechnung prüfen und ablegen", "4"),
                ("Termin mit dem Team abstimmen", "27"),
                ("Sicherung wiederherstellen", "9"),
            )
        )
    )
    html = PAGE.format(style=style, rows=rows)
    for old, new in replacements:
        assert old in html, old
        html = html.replace(old, new, 1)
    return html


def main(output):
    chrome = shutil.which("chromium")
    if not chrome:
        raise SystemExit("chromium is not on PATH")
    output.mkdir(parents=True, exist_ok=True)
    for name, (style, replacements) in CONTROLS.items():
        source = output / f"{name}.html"
        source.write_text(page(style, replacements), encoding="utf-8")
        subprocess.run(
            [
                chrome,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--hide-scrollbars",
                "--window-size=1280,520",
                f"--screenshot={output / f'{name}.png'}",
                source.resolve().as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        source.unlink()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
