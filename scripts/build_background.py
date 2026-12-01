"""Build data/background.json: the CIA World Factbook's Background text and its Independence, National holiday
and Constitution lines per country, for the History section at the end of Overview.

The wording is the Factbook's own: only HTML, entities and stray spaces are removed, nothing is cut or rewritten.
Source: the CIA World Factbook (public domain) through the factbook/factbook.json mirror (CC0 1.0). The CIA closed
the Factbook on 4 February 2026, so the mirror's last data update is the final edition and the text is frozen there.
Standard library only. Run after build_data.py:  python scripts/build_background.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the downloads from disk.
"""
import concurrent.futures
import datetime
import hashlib
import html
import json
import pathlib
import re
import statistics
import sys
import urllib.parse

from build_people_groups import PARTS, SPARQL, get
from build_profiles import ALIAS, BACK, FACTBOOK_RAW, FACTBOOK_TREE, FIPS_FALLBACK

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "background.json"
CACHE = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
COMMITS = "https://api.github.com/repos/factbook/factbook.json/commits?per_page=100"
CLOSED = "2026-02-04"  # https://www.cia.gov/stories/story/spotlighting-the-world-factbook-as-we-bid-a-fond-farewell/
# Government fields kept as one line each: key -> (Factbook field, sub-field holding the text).
LINES = {"ind": ("Independence", None), "hol": ("National holiday", None), "con": ("Constitution", "history")}
# Staleness filter: Western Sahara left the Factbook in December 2020 and the mirror's file stops there.
DROPPED = {"WI"}
PLACEHOLDER = re.compile(r"NA|N/A|none|unknown|not (applicable|available)|see entry for .+", re.I)
LEFTOVER = re.compile(r"</?[a-z]+[ >]|&[a-z]+;|&nbsp|\xa0|\n|  ")


def fetch(url):
    if not CACHE:
        return get(url)
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")
    if not f.exists():
        f.write_text(json.dumps(get(url)), encoding="utf-8")
    return json.loads(f.read_text(encoding="utf-8"))


def clean(s):
    """Factbook HTML to plain text, one paragraph per line; the wording is left as it is."""
    s = re.sub(r"<br\s*/?>|</?p[^>]*>", "\n", s or "")
    s = html.unescape(html.unescape(re.sub(r"<[^>]+>", "", s)))  # twice: one entry ends in a double-escaped "&amp;nbsp"
    return "\n".join(p for p in (re.sub(r"\s+", " ", line).strip() for line in s.split("\n")) if p)


def text_of(field):
    """One Government line, or None when the Factbook left it empty or put a placeholder."""
    text = clean((field or {}).get("text")).replace("\n", " ")
    return None if not text or PLACEHOLDER.fullmatch(text) else text


def notes_of(field):
    note = field.get("note")
    parts = clean(note if isinstance(note, str) else "").split("\n")
    return [n for n in (re.sub(r"^note( \d+)?:\s*", "", p, flags=re.I) for p in parts) if n]


def record(fb):
    rec, notes = {}, {}
    bg = clean(((fb.get("Introduction") or {}).get("Background") or {}).get("text"))
    if bg and not PLACEHOLDER.fullmatch(bg):
        rec["bg"] = bg.split("\n")
    gov = fb.get("Government") or {}
    for key, (name, sub) in LINES.items():
        field = gov.get(name) or {}
        text = text_of(field.get(sub) if sub else field)
        if text:
            rec[key] = text
            if notes_of(field):  # a Constitution note sits beside "history", not inside it
                notes[key] = notes_of(field)
    if notes:
        rec["notes"] = notes
    return rec


def fips_codes(isos):
    values = " ".join(f'"{ALIAS.get(i, i)}"' for i in isos)
    q = f"""SELECT ?iso ?fips WHERE {{ VALUES ?iso {{ {values} }}
  ?c wdt:P298 ?iso . FILTER NOT EXISTS {{ ?c wdt:P576 ?gone }} ?c wdt:P901 ?fips }}"""
    out = {}
    for r in fetch(SPARQL + urllib.parse.quote(q))["results"]["bindings"]:
        out.setdefault(BACK.get(r["iso"]["value"], r["iso"]["value"]), set()).add(r["fips"]["value"].upper())
    # Wikidata's item for Denmark lost its FIPS code in November 2026.
    for iso, f in {**FIPS_FALLBACK, "DNK": "DA"}.items():
        out.setdefault(iso, {f})
    return out


def day(d):
    return f"{d.day} {d:%B %Y}"


# Self-checks on the cleaner, from real Factbook strings.
assert clean("<p>a&nbsp; b</p> <p>c <em>d </em>e.&amp;nbsp</p>") == "a b\nc d e."
assert clean("x.<br><br><strong>Ile Amsterdam:</strong> y&rsquo;s") == "x.\nIle Amsterdam: y’s"
assert text_of({"text": "Independence Day, 2 September (1945)<br><br>"}) == "Independence Day, 2 September (1945)"
assert text_of({"text": "NA"}) is None and text_of({"text": "none (territory of the US)"}) == "none (territory of the US)"
assert notes_of({"note": "<strong>note 1:</strong>\xa0x<br><br><strong>note 2:</strong> y"}) == ["x", "y"]
assert notes_of({"note": {"count": 1}}) == []
assert record({"Government": {"Constitution": {"history": {"text": "h"}, "note": "<strong>note:</strong> n"}}}) == {"con": "h", "notes": {"con": ["n"]}}


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"]
    isos = sorted({c["iso3"] for c in countries.values() if c.get("iso3")})
    names = {c["iso3"]: c["name"] for c in countries.values() if c.get("iso3")}

    tree = fetch(FACTBOOK_TREE)["tree"]
    files = [t["path"] for t in tree if t["path"].endswith(".json") and "/" in t["path"] and not t["path"].startswith("meta/")]
    fb_path = {pathlib.PurePosixPath(p).stem.upper(): p for p in files}
    assert len(fb_path) == len(files), "one Factbook code in two folders"
    fb_path = {code: p for code, p in fb_path.items() if code not in DROPPED}
    # README edits still land in the mirror; the weekly "auto-update" commits are the ones that changed the data.
    edition = next(c["commit"]["committer"]["date"][:10] for c in fetch(COMMITS) if c["commit"]["message"].startswith("auto-update"))
    assert edition < CLOSED, f"data commit on {edition}, after the Factbook closed: re-read the mirror's README and fix the sources"
    fips = fips_codes(isos)

    def build(iso):
        if iso in PARTS:  # background only, in the Factbook's own "Name: text" form for grouped entries
            bg = []
            for code, name in PARTS[iso].items():
                part = record(fetch(FACTBOOK_RAW + fb_path[code])).get("bg") or []
                bg += [f"{name}: {part[0]}", *part[1:]] if part else []
            return iso, {"bg": bg} if bg else {}
        paths = [fb_path[f] for f in sorted(fips.get(iso, ())) if f in fb_path]
        if len(paths) != 1:  # none, or an ambiguous join: leave the country out
            return iso, {}
        try:
            return iso, record(fetch(FACTBOOK_RAW + paths[0]))
        except Exception as e:  # one missing file should not stop the build
            print("no factbook entry for", iso, e)
            return iso, {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        out = {iso: rec for iso, rec in pool.map(build, isos) if rec}

    # Self-checks: a changed source format or a bad join shows up here.
    strings = [s for r in out.values() for v in r.values()
               for s in (v if isinstance(v, list) else sum(v.values(), []) if isinstance(v, dict) else [v])]
    assert not any(LEFTOVER.search(s) for s in strings), next(s for s in strings if LEFTOVER.search(s))
    assert out["VNM"]["bg"][0].startswith("Vietnam's early history") and len(out["VNM"]["bg"]) == 3, out["VNM"]["bg"]
    assert out["VNM"]["ind"] == "2 September 1945 (from France)" and out["VNM"]["hol"].endswith("2 September (1945)")
    assert out["DEU"]["ind"].startswith("18 January 1871") and "Weimar" in out["DEU"]["con"]
    assert "Germany" in out["DEU"]["bg"][0] and "Thirteen" in out["USA"]["bg"][0] and "Austria" not in out["AUS"]["bg"][0]
    assert out["PSE"]["bg"][0].startswith("West Bank: ") and any(p.startswith("Gaza Strip: ") for p in out["PSE"]["bg"])
    assert "Denmark" in out["DNK"]["bg"][0] and "Netherlands" in " ".join(out["NLD"]["bg"])
    assert out["GEO"]["notes"]["hol"][0].startswith("26 May 1918 was the date of independence from Soviet Russia")
    assert sum("bg" in r for r in out.values()) >= 200 and sum("ind" in r for r in out.values()) >= 190

    as_of = datetime.date.fromisoformat(edition)
    data = {
        "built": datetime.date.today().isoformat(),
        "edition": edition,
        "sources": [{
            "name": "The World Factbook, final edition",
            "url": "https://github.com/factbook/factbook.json",
            "licence": "Public domain (US government work); the mirror's files are CC0 1.0",
            "licenceUrl": "https://www.cia.gov/site-policies/",
            "attribution": f"Central Intelligence Agency, The World Factbook, final edition ({as_of:%B %Y}), "
                           "via github.com/factbook/factbook.json",
            "asOf": edition,
            "note": f"The CIA closed the Factbook on {day(datetime.date.fromisoformat(CLOSED))}. "
                    f"The text was last updated on {day(as_of)} and is no longer revised.",
        }],
        "countries": out,
    }
    PATH.write_bytes(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    counts = {k: sum(k in r for r in out.values()) for k in ("bg", *LINES, "notes")}
    chars = sorted(sum(map(len, r["bg"])) for r in out.values() if "bg" in r)
    paras = sorted(len(p) for r in out.values() for p in r.get("bg", []))
    missing = [f"{i} {names[i]}" for i in isos if i not in out]
    print(f"wrote {PATH} ({len(out)} of {len(isos)} countries; {counts}; {PATH.stat().st_size // 1024} KB; Factbook {edition})")
    print(f"background characters: median {statistics.median(chars):.0f}, longest {chars[-1]}; "
          f"paragraph median {statistics.median(paras):.0f}, longest {paras[-1]}")
    print("not in the Factbook, or no single match:", "; ".join(missing))


if __name__ == "__main__":
    main()
