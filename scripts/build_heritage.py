"""Build data/heritage.json: the UNESCO World Heritage properties of each country, with name, year of inscription,
category (cultural, natural or mixed), whether the property is on the List of World Heritage in Danger, and one
representative point.

Source: Wikidata (CC0 1.0; terms read on 1 December 2026), through its query service with five small queries.
UNESCO's own list feed needs written permission to republish, so it is not read here; its state party pages were
only read by hand to check the result (all 20 countries compared match UNESCO's count; see the fixes below).
Wikidata keeps one item per property and often one per component part, all carrying the property's World Heritage
ID (P757, "1133bis-079"): the leading number is the property, so each property counts once. A transboundary property
is listed under every state Wikidata gives for it. A field Wikidata lacks (a year, a point) is left out.
Standard library only. Run after build_data.py:  python scripts/build_heritage.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the query results from disk.
"""
import collections
import datetime
import hashlib
import json
import pathlib
import re
import sys
import urllib.parse

from build_people_groups import SPARQL, get
from build_profiles import BACK

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "heritage.json"
CACHE = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
WHS, DANGER = "Q9259", "Q11409137"  # World Heritage Site; World Heritage in Danger (both as P1435 values)
# Wikidata items standing for a state that carry no ISO code of their own: the European part of the Netherlands.
NO_ISO = {"Q55": "NLD"}
# Territories with their own entry in the atlas whose sites Wikidata places there: UNESCO lists them under the
# sovereign state, which is added where Wikidata gives only the territory. A site in both is not "shared".
SOVEREIGN = {"CUW": "NLD", "GRL": "DNK"}
# Old City of Jerusalem and its Walls: UNESCO lists it as a site proposed by Jordan, under no state party.
NO_STATE = {"148"}
# Numbers Wikidata still carries that UNESCO retired: Panamá Viejo (790) became part of the Colonial Transisthmian
# Route of Panamá (1582). Checked on whc.unesco.org, 1 December 2026.
NOT_LISTED = {"790"}
# States Wikidata's items name that UNESCO does not list the property under. El Camino Real de Tierra Adentro runs on
# into the United States, but only its Mexican section is inscribed. Chersonese is in Crimea, which UNESCO lists under
# Ukraine, in line with UN General Assembly resolution 68/262.
NOT_IN = {"1351": {"USA"}, "1411": {"RUS"}}
# Official names on Wikidata that are not the property's (text in another language), found in the same comparison.
LABEL_NAME = {"169", "546", "1542"}
# Inscription years Wikidata gets wrong, found by comparing 20 countries with UNESCO's pages on 1 December 2026:
# left out rather than corrected, as UNESCO's list is not a source for this file.
WRONG_YEAR = {"483", "637", "866", "1665", "1687"}
SUFFIX = {"bis": 1, "ter": 2, "quater": 3}
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}

QUERIES = {
    "ids": """SELECT ?s ?id ?rank WHERE { ?s p:P757 ?st . ?st ps:P757 ?id ; wikibase:rank ?rank }""",
    "designations": """SELECT ?s ?st ?rank ?start ?end ?name WHERE { ?s wdt:P757 [] ; p:P1435 ?stmt .
  ?stmt ps:P1435 ?st ; wikibase:rank ?rank . VALUES ?st { wd:Q9259 wd:Q11409137 }
  OPTIONAL { ?stmt pq:P580 ?start } OPTIONAL { ?stmt pq:P582 ?end }
  OPTIONAL { ?stmt pq:P1448 ?name FILTER(LANG(?name) = "en") } }""",
    "items": """SELECT DISTINCT ?s ?label ?mul ?coord ?links ?inst WHERE { ?s wdt:P757 [] ; wikibase:sitelinks ?links .
  OPTIONAL { ?s rdfs:label ?label FILTER(LANG(?label) = "en") }
  OPTIONAL { ?s rdfs:label ?mul FILTER(LANG(?mul) = "mul") } OPTIONAL { ?s wdt:P625 ?coord }
  OPTIONAL { ?s wdt:P31 ?inst VALUES ?inst { wd:Q9259 } } }""",
    "countries": """SELECT DISTINCT ?s ?c ?iso WHERE { ?s wdt:P757 [] ; wdt:P17 ?c . OPTIONAL { ?c wdt:P298 ?iso } }""",
    "criteria": """SELECT DISTINCT ?s ?label WHERE { ?s wdt:P757 [] .
  { ?s wdt:P2614 ?crit } UNION { ?s p:P1435 ?stmt . ?stmt ps:P1435 wd:Q9259 ; pq:P2614 ?crit }
  ?crit rdfs:label ?label FILTER(LANG(?label) = "en") }""",
}


def fetch(q):
    url = SPARQL + urllib.parse.quote(q)
    if not CACHE:
        return get(url)["results"]["bindings"]
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")
    if not f.exists():
        f.write_text(json.dumps(get(url)), encoding="utf-8")
    return json.loads(f.read_text(encoding="utf-8"))["results"]["bindings"]


def rows(name):
    """Query results as plain dicts, item URIs cut to their Q id."""
    return [{k: v["value"].rsplit("/", 1)[-1] if v["type"] == "uri" else v["value"] for k, v in b.items()}
            for b in fetch(QUERIES[name])]


def point(wkt):
    """'Point(lon lat)' -> [lon, lat] to 3 decimals, or None for a point on another globe."""
    m = re.fullmatch(r"Point\((-?[\d.]+(?:e-?\d+)?) (-?[\d.]+(?:e-?\d+)?)\)", wkt)
    return [round(float(m.group(1)), 3), round(float(m.group(2)), 3)] if m else None


def medoid(points):
    """The given point closest to all the others: a real place, where a plain average of a site spread over two
    continents would fall in the sea."""
    return min(points, key=lambda p: sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for q in points)) if points else None


def category(crits):
    """Cultural with criteria (i)-(vi) only, natural with (vii)-(x) only, mixed with both."""
    nums = {ROMAN[m] for c in crits for m in re.findall(r"\(([ivx]+)\)", c) if m in ROMAN}
    if not nums:
        return None
    return "mixed" if min(nums) <= 6 < max(nums) else "cultural" if max(nums) <= 6 else "natural"


def main_item(prop, members, items):
    """The item for the whole property among those carrying its number: one that holds the property's own number
    rather than a component's ("1133bis", not "1133bis-079"), belongs to no other property, is an instance of World
    Heritage Site, carries the official name and the inscription date, the latest extension, criteria; then the best
    known."""
    def score(s):
        it = items[s]
        own = [re.fullmatch(prop + r"([a-z]*)", i) for i in it["ids"]]
        latest = max((SUFFIX.get(m.group(1), 0) for m in own if m), default=-1)  # 1468bis is 1468 after an extension
        alone = all(re.match(r"\d+", i).group() == prop for i in it["ids"])
        return (latest >= 0, alone, it["inst"], any(it["whs"]), latest, bool(it["names"]), bool(it["crit"]),
                it["links"], -int(s[1:]))
    return max(members, key=score)


def official(it, taken):
    """The English official name on the listing when there is exactly one and no other property carries it (Rila
    Monastery's listing has the Rock-Hewn Churches of Ivanovo's name); else the item's label."""
    return next(iter(it["names"])) if len(it["names"]) == 1 and taken[next(iter(it["names"]))] == 1 else it["label"]


# Self-checks on the helpers.
assert point("Point(78.042 27.175)") == [78.042, 27.175] and point("Point(1e-05 -2.5)") == [0.0, -2.5]
assert category(["(i)", "(iii)"]) == "cultural" and category(["(vii)", "(x)"]) == "natural"
assert category(["(iii)", "(ix)"]) == "mixed" and category([]) is None
assert medoid([[0, 0], [1, 0], [100, 0]]) == [1, 0]
assert official({"names": {"Royal Botanic Gardens, Kew"}, "label": "Kew Gardens"},
                {"Royal Botanic Gardens, Kew": 1}) == "Royal Botanic Gardens, Kew"
assert official({"names": {"Rock-Hewn Churches of Ivanovo"}, "label": "Rila Monastery"},
                {"Rock-Hewn Churches of Ivanovo": 2}) == "Rila Monastery"


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"]
    isos = {c["iso3"] for c in countries.values() if c.get("iso3")}

    items = collections.defaultdict(lambda: {"ids": set(), "coords": [], "links": 0, "inst": False, "crit": set(),
                                             "c": set(), "whs": [], "names": set(), "danger": False, "ended": False,
                                             "label": None})
    for r in rows("ids"):
        if not r["rank"].endswith("DeprecatedRank"):  # an ID with an end date still names the property (Kakadu)
            items[r["s"]]["ids"].add(r["id"])
    for r in rows("items"):
        it = items[r["s"]]
        it["label"] = r.get("label") or r.get("mul") or it["label"]
        it["links"] = int(r["links"])
        it["inst"] |= "inst" in r
        p = point(r["coord"]) if "coord" in r else None
        if p and p not in it["coords"]:
            it["coords"].append(p)
    for r in rows("designations"):
        if r["rank"].endswith("DeprecatedRank") or "end" in r:
            # a deprecated claim, or a listing that ended (delisted, or taken off the danger list)
            items[r["s"]]["ended"] |= r["st"] == WHS and "end" in r
            continue
        if r["st"] == WHS:
            items[r["s"]]["whs"].append(int(r["start"][:4]) if "start" in r else None)
            if "name" in r:
                items[r["s"]]["names"].add(r["name"])
        else:
            items[r["s"]]["danger"] = True
    for r in rows("countries"):
        iso = BACK.get(r.get("iso"), r.get("iso")) or NO_ISO.get(r["c"])
        if iso in isos:  # a historical state (Roman Empire, Russian Empire) is not a place in the atlas
            items[r["s"]]["c"].add(iso)
    for r in rows("criteria"):
        items[r["s"]]["crit"].add(r["label"])

    groups = collections.defaultdict(list)
    for s, it in items.items():
        for prop in {re.match(r"\d+", i).group() for i in it["ids"] if re.match(r"\d+", i)}:
            groups[prop].append(s)

    names = [{n for s in members for n in items[s]["names"]} for members in groups.values()]
    taken = collections.Counter(n for group in names for n in group)  # an official name used by two properties
    out, skipped = collections.defaultdict(list), collections.Counter()
    for prop, members in groups.items():
        whole = [s for s in members if any(re.fullmatch(prop + r"[a-z]*", i) for i in items[s]["ids"])]
        listed = [s for s in members if items[s]["whs"]]
        if not listed and not any(items[s]["ended"] for s in members):
            listed = whole  # an item for the whole property that lacks the designation (Guanajuato)
        if not listed or prop in NOT_LISTED or prop in NO_STATE:
            skipped["no state party" if prop in NO_STATE else "not on the List now"] += 1
            continue
        m = items[main_item(prop, listed, items)]
        years = [y for y in m["whs"] if y]
        cat = category(m["crit"]) or category({c for s in members for c in items[s]["crit"]})
        states = {c for s in (set(whole) & set(listed) or listed) for c in items[s]["c"]}
        states |= {SOVEREIGN[c] for c in states if c in SOVEREIGN}
        states -= NOT_IN.get(prop, set())
        name = m["label"] if prop in LABEL_NAME else official(m, taken)
        if not (name and cat and states):
            skipped["incomplete in Wikidata"] += 1
            continue
        parties = {SOVEREIGN.get(c, c) for c in states}
        for iso in states:
            # A shared property takes its point from the parts that lie in this state alone, or goes without one.
            here = [p for s in members if items[s]["c"] == {iso} for p in items[s]["coords"]]
            at = (m["coords"] or [None])[0] if len(parties) == 1 else medoid(here)
            at = at or (medoid([p for s in members for p in items[s]["coords"]]) if len(parties) == 1 else None)
            site = {"id": int(prop), "name": name, "cat": cat}
            if years and prop not in WRONG_YEAR:
                site["year"] = min(years)
            if any(items[s]["danger"] for s in listed):
                site["danger"] = True
            if len(parties) > 1:
                site["shared"] = sorted(parties - {SOVEREIGN.get(iso, iso)})
            if at:
                site["at"] = at
            out[iso].append(site)
    out = {iso: sorted(sites, key=lambda x: (x.get("year", 9999), x["name"])) for iso, sites in sorted(out.items())}
    check(out)
    write(out, skipped)


def check(out):
    """Self-checks against UNESCO's state party pages, read on 1 December 2026 (whc.unesco.org/en/statesparties/)."""
    count = {iso: len(v) for iso, v in out.items()}
    names = {iso: {x["id"]: x for x in v} for iso, v in out.items()}
    assert count["NGA"] == 2 and {938, 1118} == set(names["NGA"]), names["NGA"]
    assert count["FRA"] >= 56 and count["IND"] >= 45 and count["CHN"] >= 61 and count["SMR"] == 1, count
    assert count["USA"] >= 27 and count["RUS"] >= 33 and count["PSE"] >= 6 and count["VAT"] == 2, count
    assert names["IND"][252]["name"] == "Taj Mahal" and names["IND"][252]["cat"] == "cultural", names["IND"][252]
    assert names["AUS"][147]["cat"] == "mixed" and names["AUS"][147]["year"] == 1981, names["AUS"][147]
    assert names["VAT"][91]["shared"] == ["ITA"] and names["PSE"][1565].get("danger"), (names["VAT"], names["PSE"])
    assert names["DEU"][1468]["shared"] == ["DNK", "GBR", "USA"] and "shared" not in names["GRL"][1149]
    assert 1411 in names["UKR"] and 1411 not in names["RUS"] and 1351 not in names["USA"] and 148 not in names["ISR"]
    assert len({x["id"] for v in out.values() for x in v}) >= 1250
    assert all(-180 <= x["at"][0] <= 180 and -90 <= x["at"][1] <= 90 for v in out.values() for x in v if "at" in x)


def write(out, skipped):
    today = datetime.date.today().isoformat()
    data = {
        "built": today,
        "sources": [{
            "name": "Wikidata",
            "url": "https://www.wikidata.org/wiki/Property:P757",
            "licence": "CC0 1.0 (public domain dedication)",
            "licenceUrl": "https://creativecommons.org/publicdomain/zero/1.0/",
            "attribution": "Wikidata contributors, World Heritage Site ID (P757) and heritage designation (P1435), "
                           "via query.wikidata.org",
            "asOf": today,
            "note": "Names are Wikidata's official English names or labels and can differ from UNESCO's titles. "
                    "A property counts once however many parts it has; a transboundary property is listed under each "
                    "state. Sites in overseas territories are listed under the sovereign state, as UNESCO does. "
                    "The year and the in-danger mark can lag behind UNESCO's own list.",
        }],
        "countries": out,
    }
    PATH.write_bytes(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    props = {x["id"] for v in out.values() for x in v}
    print(f"wrote {PATH} ({len(props)} properties in {len(out)} countries; {PATH.stat().st_size // 1024} KB); "
          f"left out: {dict(skipped)}")


if __name__ == "__main__":
    main()
