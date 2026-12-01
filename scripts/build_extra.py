"""Build data/extra.json: governance, displacement and migration, energy and environment, health and education
figures per country, for folded sections in the Institutions, People and Geography tabs.

Sources, each with a licence that allows redistributing derived figures with credit (terms read on 2026-11-30;
the credits the licences ask for are written into the file's "sources" list for the app's Sources section):
- World Bank, World Development Indicators and Worldwide Governance Indicators (CC BY 4.0)
- UNHCR Refugee Population Statistics Database (CC BY 4.0 with UNHCR's Terms of Use for Datasets)
- UNDP, Human Development Index (CC BY 3.0 IGO)
- V-Dem's Regimes of the World as processed by Our World in Data (CC BY-SA 4.0: the regime figures, and anything
  adapted from them, stay under that licence)
Only the derived per-country figures are written; no source file is kept in the repository.
Standard library only. Run after build_data.py:  python scripts/build_extra.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the downloads from disk.
"""
import collections
import concurrent.futures
import csv
import datetime
import hashlib
import io
import json
import pathlib
import re
import sys
import time
import urllib.request

from build_atlas import OLDEST_YEAR, WB

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "extra.json"
CACHE = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
UA = {"User-Agent": "Borderline-Interesting-research-map/1.0 (static site build script)"}
TODAY = datetime.date.today()

# Net migration is the UN's World Population Prospects 2024, whose estimates end in 2023. The later years the World
# Bank carries are projections (they assume Ukraine's refugees go home, which turns Germany's figure negative).
# shortcut: the API does not mark projections, so this year is set by hand; latest() stops the build when the
# series gains a year, which is when to look for a newer revision and raise it.
NET_LAST = 2023

# Latest values: group -> key -> (World Bank code, decimals kept[, last year to read]). Each is stored as [value, year].
FIGS = {
    # Worldwide Governance Indicators on the 0-100 score scale (higher is better governance).
    "gov": {"va": ("GOV_WGI_VA.SC", 1), "pv": ("GOV_WGI_PV.SC", 1), "ge": ("GOV_WGI_GE.SC", 1),
            "rq": ("GOV_WGI_RQ.SC", 1), "rl": ("GOV_WGI_RL.SC", 1), "cc": ("GOV_WGI_CC.SC", 1)},
    "mig": {"stock": ("SM.POP.TOTL.ZS", 1), "net": ("SM.POP.NETM", 0, NET_LAST), "remit": ("BX.TRF.PWKR.DT.GD.ZS", 2)},
    "energy": {"imports": ("EG.IMP.CONS.ZS", 1), "use": ("EG.USE.PCAP.KG.OE", 0), "access": ("EG.ELC.ACCS.ZS", 1),
               "water": ("ER.H2O.FWST.ZS", 1), "protected": ("ER.PTD.TOTL.ZS", 1), "pm25": ("EN.ATM.PM25.MC.M3", 1)},
    "health": {"mmr": ("SH.STA.MMRT", 0), "spend": ("SH.XPD.CHEX.GD.ZS", 1), "doctors": ("SH.MED.PHYS.ZS", 2),
               "measles": ("SH.IMM.MEAS", 0), "literacy": ("SE.ADT.LITR.ZS", 1), "tertiary": ("SE.TER.ENRR", 1),
               "eduSpend": ("SE.XPD.TOTL.GD.ZS", 1)},
}
GHG, GHG_FIRST = "EN.GHG.ALL.MT.CE.AR5", 1990  # Mt CO2e, excluding land use change and forestry
# Places the governance source lists without a World Bank country id, by its name for them.
WB_NAMES = {"Taiwan, China": "TWN", "Cook Islands": "COK", "Niue": "NIU", "Jersey": "JEY", "Anguilla": "AIA"}

UNHCR = "https://api.unhcr.org/population/v1/population/?limit=100000&"
MIG_FIRST = 2000
# UNHCR publishes end-of-year counts each June; until then the newest year in its API holds mid-year counts,
# which are provisional, so the build stops at the last year that is certain to be complete.
MIG_LAST = TODAY.year - 1 if TODAY.month >= 7 else TODAY.year - 2
PEOPLE = ("refugees", "asylum_seekers", "oip")  # oip: other people in need of international protection

OWID = "https://ourworldindata.org/grapher/political-regime"
OWID_CODES = {"OWID_KOS": "XKX"}
REGIMES = {"Closed autocracy", "Electoral autocracy", "Electoral democracy", "Liberal democracy"}

# UNDP's terms ask for the latest report's figures, so the build takes the file its download page lists and a rerun
# after a new report picks that up. A file already on the server before its release day is not listed, and not used.
HDR = "https://hdr.undp.org"
HDR_PAGE = HDR + "/data-center/documentation-and-downloads"
HDR_FILE = r"/sites/default/files/(\d{4})_HDR/HDR\d\d_Composite_indices_complete_time_series\.csv"
HDI_FIRST = 1990


def fetch(url, tries=4):
    """The bytes at url, from the cache folder when one was given."""
    f = CACHE and CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".bin")
    if f and f.exists():
        return f.read_bytes()
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                body = r.read()
            break
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))
    if f:
        f.write_bytes(body)
    return body


def tidy(v, decimals):
    """Rounded, and a whole number as an int so the file does not carry ".0". A small value keeps one digit
    instead of becoming 0 (Congo's water stress, 0.027%)."""
    r = round(v, decimals) or float(f"{v:.1g}")
    return int(r) if r == int(r) else r


def sig3(v):
    r = float(f"{v:.3g}")
    return int(r) if r == int(r) else r


def trim(values):
    """A yearly list without its trailing gaps (the app pads to the year range), or None with under two points."""
    while values and values[-1] is None:
        values.pop()
    return values if sum(v is not None for v in values) >= 2 else None


def wb(code, query):
    """One World Bank indicator: [(iso3, year, value)] for the rows with a value, and the date of its last update."""
    meta, rows = json.loads(fetch(f"{WB}/country/all/indicator/{code}?format=json&per_page=20000&{query}"))
    assert meta["pages"] <= 1, code
    out = []
    for r in rows or []:
        # A row without a country id is a place outside the World Bank's own list, and its ISO field cannot be
        # trusted (the governance source files Taiwan under SYR): match those by name or leave them out.
        iso = r["countryiso3code"] if r["country"]["id"] else WB_NAMES.get(r["country"]["value"])
        if iso and r["value"] is not None:
            out.append((iso, int(r["date"]), r["value"]))
    assert len(out) > 100, f"{code}: {len(out)} rows, the indicator may have been withdrawn"
    return out, meta["lastupdated"]


def latest(code, decimals, last=None):
    """Each country's newest value as [value, year]; with last, its newest value up to that year."""
    rows, updated = wb(code, f"date={OLDEST_YEAR}:{TODAY.year}" if last else "mrnev=1")
    if last:
        assert max(y for _, y, _ in rows) <= last + 2, f"{code} has a new year: check that {last} is still its last estimate"
        rows = list({iso: (iso, y, v) for iso, y, v in sorted(rows, key=lambda r: r[1]) if y <= last}.values())
    assert len({iso for iso, _, _ in rows}) == len(rows), f"{code}: two rows for one country"
    # A value a hundred times under the last kept decimal is a broken source row, not a figure (Somalia's
    # education spending arrives as 0.000008% of GDP).
    return {iso: [tidy(v, decimals), y] for iso, y, v in rows
            if y >= OLDEST_YEAR and not 0 < abs(v) < 10 ** -(decimals + 2)}, updated


def series(code, start):
    rows, updated = wb(code, f"date={start}:{TODAY.year}")
    out = collections.defaultdict(dict)
    for iso, y, v in rows:
        out[iso][y] = v
    return out, updated


def num(v):
    """UNHCR sends counts as numbers, zero as "0" and an empty cell as "-"."""
    return v if isinstance(v, int) else int(v) if str(v).isdigit() else 0


def unhcr(query):
    d = json.loads(fetch(UNHCR + query))
    assert d["maxPages"] <= 1 and d["items"], query
    return d["items"]


def displaced(isos):
    """UNHCR counts per country: people hosted, people from it, internally displaced, and the largest pairs."""
    span = f"yearFrom={MIG_FIRST}&yearTo={MIG_LAST}"
    by_host, by_origin = unhcr(span + "&coa_all=true"), unhcr(span + "&coo_all=true")
    last = max(r["year"] for r in by_host)
    years = list(range(MIG_FIRST, last + 1))

    def totals(items, side):
        # Several UNHCR codes can share one ISO code, so rows are summed. [refugees, asylum seekers, oip, idps]
        out = {}
        for r in items:
            t = out.setdefault((r[side + "_iso"], r["year"]), [0, 0, 0, 0])
            for i, k in enumerate(PEOPLE + ("idps",)):
                t[i] += num(r[k])
        return out

    host, origin = totals(by_host, "coa"), totals(by_origin, "coo")
    pairs = collections.Counter()
    for r in unhcr(f"year={last}&coa_all=true&coo_all=true"):
        if r["coo_iso"] != r["coa_iso"]:
            pairs[r["coo_iso"], r["coa_iso"]] += sum(num(r[k]) for k in PEOPLE)
    # The pair rows and the per-country rows are separate queries of one table and must agree.
    for iso in ("DEU", "TUR", "COL", "UGA"):
        assert sum(n for (_, coa), n in pairs.items() if coa == iso) == sum(host[iso, last][:3]), iso

    def top(iso, mine, other):
        ranked = sorted(((p[other], n) for p, n in pairs.items() if p[mine] == iso and p[other] in isos and n), key=lambda x: -x[1])
        return [list(x) for x in ranked[:3]]

    out = {}
    for iso in isos:
        rec = {}
        h, o = host.get((iso, last)), origin.get((iso, last))
        if h and any(h[:3]):
            rec["host"] = h[:3]
        if o and any(o[:3]):
            rec["from"] = o[:3]
        if h and h[3]:
            rec["idp"] = h[3]
        rec["origins"], rec["hosts"] = top(iso, 1, 0), top(iso, 0, 1)
        for key, table in (("hostS", host), ("fromS", origin)):
            s = trim([sum(table[iso, y][:3]) if (iso, y) in table else None for y in years])
            if s and any(s):
                rec[key] = s
        rec = {k: v for k, v in rec.items() if v}
        if rec:
            out[iso] = {"dispYear": last, **rec}
    return out, years


def regimes():
    """Each country's current regime type and the year it last changed, from Our World in Data's file."""
    by = collections.defaultdict(dict)
    for r in csv.DictReader(io.StringIO(fetch(OWID + ".csv?v=1&csvType=full&useColumnShortNames=true").decode("utf-8"))):
        by[OWID_CODES.get(r["code"], r["code"])][int(r["year"])] = r["regime_row_owid"]
    by.pop("", None)  # Gaza and the West Bank are rated apart and carry no code
    year = max(y for s in by.values() for y in s)
    out = {}
    for iso, s in by.items():
        if year not in s:
            continue
        since = year
        while s.get(since - 1) == s[year]:
            since -= 1
        out[iso] = {"type": s[year], "year": year}
        # No start year when the run begins the file or follows a gap (Germany is rated from 1991, after the
        # two German states): the type did not change that year.
        if since - 1 in s:
            out[iso]["since"] = since
    meta = json.loads(fetch(OWID + ".metadata.json?v=1&csvType=full&useColumnShortNames=true"))["columns"]["regime_row_owid"]
    return out, meta


def hdi():
    """UNDP's Human Development Index from the newest listed report: latest value, rank and the series, by ISO
    code, then the years of the series and the report's year."""
    listed = max(re.finditer(HDR_FILE, fetch(HDR_PAGE).decode("utf-8", "replace")), key=lambda m: m[1], default=None)
    assert listed, "no composite indices file is listed on " + HDR_PAGE
    rows = list(csv.DictReader(io.StringIO(fetch(HDR + listed[0]).decode("cp1252"))))
    year = int(next(c for c in rows[0] if re.fullmatch(r"hdi_rank_\d{4}", c))[-4:])
    assert year >= TODAY.year - 4, f"the newest listed HDI file stops at {year}: check {HDR_PAGE}"
    years = list(range(HDI_FIRST, year + 1))
    out = {}
    for r in rows:
        if not r[f"hdi_{year}"]:
            continue
        rec = {"hdi": [float(r[f"hdi_{year}"]), year]}
        if r[f"hdi_rank_{year}"]:
            rec["hdiRank"] = int(r[f"hdi_rank_{year}"])
        s = trim([float(r[f"hdi_{y}"]) if r.get(f"hdi_{y}") else None for y in years])
        if s:
            rec["hdiS"] = s
        out[r["iso3"]] = rec
    return out, years, int(listed[1])


def day(iso_date):
    d = datetime.date.fromisoformat(iso_date)
    return f"{d.day} {d:%B %Y}"


def sources(wgi_updated, wdi_updated, mig_year, owid, hdi_year, hdr_report):
    """The credit each licence asks for, for the app's Sources section. "changes" says how the figures differ
    from the source's, which the Creative Commons licences require."""
    return [
        {"name": "Worldwide Governance Indicators", "covers": "Governance scores",
         "url": "https://www.worldbank.org/en/publication/worldwide-governance-indicators",
         "licence": "CC BY 4.0", "licenceUrl": "https://creativecommons.org/licenses/by/4.0/",
         "attribution": "The World Bank: Worldwide Governance Indicators (www.govindicators.org)",
         "changes": "Scores rounded to one decimal.", "asOf": day(wgi_updated)},
        {"name": "World Development Indicators",
         "covers": "Migrant stock, net migration, remittances, energy, emissions, water, protected areas, air, health and education figures",
         "url": "https://databank.worldbank.org/source/world-development-indicators",
         "licence": "CC BY 4.0", "licenceUrl": "https://creativecommons.org/licenses/by/4.0/",
         "attribution": "The World Bank: World Development Indicators, compiled from the UN Population Division, IMF, "
                        "IEA, EDGAR (European Commission JRC), FAO AQUASTAT, Protected Planet (UNEP-WCMC and IUCN), "
                        "the Global Burden of Disease Study (IHME), WHO, UNICEF, UNFPA, OECD and the UNESCO Institute for Statistics",
         "changes": f"Values rounded. Net migration is the {NET_LAST} figure: the later years in the source are projections.",
         "asOf": day(wdi_updated)},
        {"name": "Refugee Data Finder", "covers": "Refugees, asylum seekers and internally displaced people",
         "url": "https://www.unhcr.org/refugee-statistics/",
         "licence": "CC BY 4.0", "licenceUrl": "https://creativecommons.org/licenses/by/4.0/",
         # UNHCR's terms fix this wording and ask that a link to the data also gives the terms' address.
         "attribution": "UNHCR Refugee Population Statistics Database",
         "terms": "https://www.unhcr.org/what-we-do/data-and-publications/data-and-statistics/terms-use-datasets",
         "changes": "Refugees, asylum seekers and other people in need of international protection are added up "
                    "for the yearly totals and the largest origins and hosts.",
         # Both limits come from what the database holds: UNRWA's count is a separate table (2.4 million in Jordan).
         "note": "Palestine refugees under UNRWA's mandate are not counted. Internally displaced people are those "
                 "UNHCR protects or assists.",
         "asOf": f"End of {mig_year}"},
        {"name": "Regimes of the World", "covers": "Regime type",
         "url": OWID, "licence": "CC BY-SA 4.0", "licenceUrl": "https://creativecommons.org/licenses/by-sa/4.0/",
         "attribution": owid["citationLong"].replace(" – ", ", "),
         "changes": "Reduced to each country's latest regime type and the year it last changed.",
         # V-Dem's own page sets the share-alike licence; Our World in Data's processing is CC BY 4.0.
         "shareAlike": "The regime types are adapted from V-Dem data and stay under CC BY-SA 4.0: a copy or adaptation "
                       "must credit V-Dem and Our World in Data, link the licence, say what was changed, be shared "
                       "under the same licence and add no further restrictions.",
         "asOf": day(owid["lastUpdated"])},
        {"name": "Human Development Index", "covers": "Human Development Index",
         "url": "https://hdr.undp.org/data-center/human-development-index",
         "licence": "CC BY 3.0 IGO", "licenceUrl": "https://creativecommons.org/licenses/by/3.0/igo/",
         "attribution": f"United Nations Development Programme, Human Development Report {hdr_report}",
         "changes": "None. Each report recalculates every year's values and ranks, so they cannot be compared with earlier reports.",
         "asOf": f"{hdr_report} report, figures for {hdi_year}"},
    ]


# Self-checks on the helpers.
assert tidy(4.0, 0) == 4 and tidy(0.4731, 2) == 0.47 and tidy(-334072.0, 0) == -334072 and tidy(0.027, 1) == 0.03 and tidy(0.0, 1) == 0
assert sig3(674.3583) == 674 and sig3(0.012345) == 0.0123
assert trim([None, 1, None, 2, None, None]) == [None, 1, None, 2] and trim([None, 3, None]) is None
assert num(5) == 5 and num("0") == 0 and num("-") == 0
assert day("2026-11-11") == "11 November 2026"


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"]
    isos = sorted({c["iso3"] for c in countries.values() if c.get("iso3")})

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        jobs = {(g, k): pool.submit(latest, *spec) for g, figs in FIGS.items() for k, spec in figs.items()}
        ghg_job = pool.submit(series, GHG, GHG_FIRST)
        got = {gk: f.result() for gk, f in jobs.items()}
        ghg, _ = ghg_job.result()
    mig, mig_years = displaced(set(isos))
    regime, owid = regimes()
    index, hdi_years, hdr_report = hdi()
    ghg_years = list(range(GHG_FIRST, max(y for s in ghg.values() for y in s) + 1))

    out = {}
    for iso in isos:
        rec = {g: {k: got[g, k][0][iso] for k in figs if iso in got[g, k][0]} for g, figs in FIGS.items()}
        if iso in regime:
            rec["gov"]["regime"] = regime[iso]
        rec["mig"].update(mig.get(iso, {}))
        s = ghg.get(iso, {})
        if s and max(s) >= OLDEST_YEAR:
            rec["energy"]["ghg"] = [sig3(s[max(s)]), max(s)]
            line = trim([sig3(s[y]) if y in s else None for y in ghg_years])
            if line:
                rec["energy"]["ghgS"] = line
        rec["health"].update(index.get(iso, {}))
        rec = {g: v for g, v in rec.items() if v}
        if rec:
            out[iso] = rec

    wgi_updated = max(got["gov", k][1] for k in FIGS["gov"])
    wdi_updated = max(u for (g, _), (_, u) in got.items() if g != "gov")
    data = {"built": TODAY.isoformat(),
            "years": {"mig": [mig_years[0], mig_years[-1]], "ghg": [ghg_years[0], ghg_years[-1]], "hdi": [hdi_years[0], hdi_years[-1]]},
            "hdiRanked": sum("hdiRank" in r for r in index.values()),
            "sources": sources(wgi_updated, wdi_updated, mig_years[-1], owid, hdi_years[-1], hdr_report),
            "countries": out}

    # Self-checks: a changed source shape, a withdrawn indicator or a wrong join would show up here.
    gov = lambda iso: out[iso]["gov"]
    assert len(out) >= 210, len(out)
    assert all(0 <= v[0] <= 100 for c in out.values() for k, v in c.get("gov", {}).items() if k != "regime")
    assert gov("DEU")["va"][0] > 70 > 40 > gov("PRK")["va"][0] and gov("DEU")["va"][1] >= TODAY.year - 3
    assert gov("TWN")["va"][0] > 60 > 40 > gov("SYR")["va"][0], "Taiwan and Syria are mixed up in the governance rows"
    assert sum("regime" in c.get("gov", {}) for c in out.values()) >= 170
    assert all(c["gov"]["regime"]["type"] in REGIMES for c in out.values() if "regime" in c.get("gov", {}))
    assert gov("PRK")["regime"]["type"] == "Closed autocracy" and "regime" in gov("XKX") and "regime" not in out["PSE"].get("gov", {})
    assert all(c["gov"]["regime"].get("since", 0) <= c["gov"]["regime"]["year"] >= TODAY.year - 3 for c in out.values() if "regime" in c.get("gov", {}))
    m = lambda iso: out[iso]["mig"]
    assert m("DEU")["dispYear"] == mig_years[-1] >= TODAY.year - 2
    assert sum(m("DEU")["host"]) > 1e6 and sum(m("SYR")["from"]) > 3e6 and m("COL")["idp"] > 1e6 and m("COL")["host"][2] > 1e6
    assert "SYR" in [o for o, _ in m("DEU")["origins"]] and "DEU" in [h for h, _ in m("SYR")["hosts"]]
    assert dict(map(tuple, m("DEU")["origins"]))["SYR"] == next(n for h, n in m("SYR")["hosts"] if h == "DEU")
    assert m("DEU")["hostS"][-1] == sum(m("DEU")["host"]) and m("SYR")["fromS"][-1] == sum(m("SYR")["from"])
    assert all(len(c["mig"][k]) <= len(mig_years) for c in out.values() for k in ("hostS", "fromS") if k in c.get("mig", {}))
    assert all(len(c["mig"].get(k, [])) <= 3 and all(o in out or o in isos for o, _ in c["mig"].get(k, []))
               for c in out.values() if "mig" in c for k in ("origins", "hosts"))
    assert 5 < m("DEU")["stock"][0] < 40 and m("USA")["net"][0] > 0 and m("NPL")["remit"][0] > 10
    assert all(c["mig"]["net"][1] <= NET_LAST for c in out.values() if "net" in c.get("mig", {})) and m("DEU")["net"][1] == NET_LAST
    e = lambda iso: out[iso]["energy"]
    assert e("NOR")["imports"][0] < -100 and e("JPN")["imports"][0] > 50 and e("DEU")["access"][0] == 100
    assert e("CHN")["ghg"][0] > 10000 and e("CHN")["ghgS"][-1] == e("CHN")["ghg"][0] and len(e("CHN")["ghgS"]) == len(ghg_years)
    assert e("KWT")["water"][0] > 100 and 0 < e("DEU")["protected"][0] < 100 and e("IND")["pm25"][0] > 20
    h = lambda iso: out[iso]["health"]
    assert h("NOR")["hdi"][0] > 0.9 and h("NOR")["hdiRank"] < 10 and h("SOM")["hdi"][0] < 0.5 and 180 <= data["hdiRanked"] <= 200
    assert h("DEU")["hdiS"][0] < h("DEU")["hdiS"][-1] == h("DEU")["hdi"][0] and len(h("DEU")["hdiS"]) == len(hdi_years)
    assert h("TCD")["mmr"][0] > 300 > 20 > h("DEU")["mmr"][0] and h("CUB")["doctors"][0] > 5 and 2 < h("DEU")["spend"][0] < 25
    dated = {k for figs in FIGS.values() for k in figs} | {"ghg", "hdi"}
    assert all(TODAY.year >= g[k][1] >= OLDEST_YEAR for c in out.values() for g in c.values() for k in g if k in dated)
    assert all(set(s) >= {"name", "url", "licence", "attribution", "asOf"} for s in data["sources"])

    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-8")) < 400_000, len(text)
    PATH.write_bytes(text.encode("utf-8"))
    counts = {g: {k: sum(k in c.get(g, {}) for c in out.values()) for k in sorted({k for c in out.values() for k in c.get(g, {})})}
              for g in ("gov", "mig", "energy", "health")}
    print(f"wrote {PATH} ({len(out)} countries, {PATH.stat().st_size // 1024} KB, years {data['years']})")
    for g, c in counts.items():
        print(f"  {g}: {c}")


if __name__ == "__main__":
    main()
