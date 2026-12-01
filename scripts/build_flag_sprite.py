"""Builds the Flags map's sprite: every country's flag in one image, so the map costs one image request and
no SVG is parsed until a flag is drawn larger than its cell.

Source: flag-icons 7.5.0 by Panayiotis Lipiridis (github.com/lipis/flag-icons, MIT licence), the 4:3 SVGs,
loaded from jsDelivr and drawn by headless Chromium, the way maps/flags.js draws the same files on the globe.

Writes, under data/maps/flags/:
  sprite.webp  one 128 x 96 cell for each country code in data/atlas.json that flag-icons has a flag for;
               around each cell its own edge pixels are repeated, so scaling a cell never picks up its neighbour
  sprite.json  the cell size and each code's top left corner: {"w": 128, "h": 96, "cells": {"ad": [2, 2], ...}}
  LICENSE      flag-icons' own licence file, which the MIT licence asks to keep with copies of the flags

Run after build_atlas.py:  python scripts/build_flag_sprite.py
Needs Pillow and Playwright with its Chromium (pip install pillow playwright; playwright install chromium),
or another Chromium or Chrome named in the CHROMIUM environment variable.
"""
import io
import json
import os
import pathlib
import urllib.request

from PIL import Image
from playwright.sync_api import sync_playwright

PACKAGE = "https://cdn.jsdelivr.net/npm/flag-icons@7.5.0"
SVG = PACKAGE + "/flags/4x3/{}.svg"
ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "maps" / "flags"
W, H, PAD, COLS = 128, 96, 2, 16  # 128 px: a 43 px flag on a 3x phone; most flags at world zoom are narrower
WHITE = ((255, 255),) * 3


def draw(codes):
    """The flags as one PNG, and each drawn code's corner. A code flag-icons has no file for is left out."""
    html = "<body style='margin:0;background:#fff'>" + "".join(
        f"<img id='{c}' src='{SVG.format(c)}' style='position:absolute;width:{W}px;height:{H}px'>" for c in codes)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        page = browser.new_page(device_scale_factor=1)
        page.set_content(html, wait_until="load", timeout=120_000)
        missing = page.evaluate("[...document.images].filter(i => !i.naturalWidth).map(i => i.id)")
        codes = [c for c in codes if c not in missing]
        cells = {c: [PAD + i % COLS * (W + 2 * PAD), PAD + i // COLS * (H + 2 * PAD)] for i, c in enumerate(codes)}
        page.evaluate("""([cells, missing]) => {
            for (const id of missing) document.getElementById(id).remove();
            for (const [id, [x, y]] of Object.entries(cells)) Object.assign(document.getElementById(id).style, { left: x + 'px', top: y + 'px' });
        }""", [cells, missing])
        size = {"width": COLS * (W + 2 * PAD), "height": -(-len(codes) // COLS) * (H + 2 * PAD)}
        page.set_viewport_size(size)
        png = page.screenshot(clip={"x": 0, "y": 0, **size})
        browser.close()
    return Image.open(io.BytesIO(png)).convert("RGB"), cells, missing


def rim(sheet, x, y):
    """Repeats a cell's edge pixels PAD pixels outwards: left and right first, then top and bottom with the corners."""
    for box, size, at in (((x, y, x + 1, y + H), (PAD, H), (x - PAD, y)),
                          ((x + W - 1, y, x + W, y + H), (PAD, H), (x + W, y)),
                          ((x - PAD, y, x + W + PAD, y + 1), (W + 2 * PAD, PAD), (x - PAD, y - PAD)),
                          ((x - PAD, y + H - 1, x + W + PAD, y + H), (W + 2 * PAD, PAD), (x - PAD, y + H))):
        sheet.paste(sheet.crop(box).resize(size, Image.NEAREST), at)


def main():
    atlas = json.loads((ROOT / "data" / "atlas.json").read_text(encoding="utf-8"))
    codes = sorted({c["a2"].lower() for c in atlas["countries"].values() if c.get("a2")})
    sheet, cells, missing = draw(codes)
    for x, y in cells.values():
        assert sheet.crop((x, y, x + W, y + H)).getextrema() != WHITE, f"blank cell at {x},{y}"
        rim(sheet, x, y)
    OUT.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT / "sprite.webp", "WEBP", lossless=True, method=6)
    (OUT / "sprite.json").write_text(json.dumps({"w": W, "h": H, "cells": cells}, separators=(",", ":")), encoding="utf-8", newline="\n")
    (OUT / "LICENSE").write_bytes(urllib.request.urlopen(PACKAGE + "/LICENSE", timeout=60).read())
    kb = (OUT / "sprite.webp").stat().st_size / 1024
    print(f"{len(cells)} flags, {sheet.width} x {sheet.height} px, {kb:.0f} KB" + (f"; no flag for {', '.join(missing)}" if missing else ""))


if __name__ == "__main__":
    main()
