"""Build data/trade.json: each country's five largest export destinations and import origins for goods, with the
value in US dollars and the share of its total, for the latest full year.

Source: IMF, International Trade in Goods (by partner country) (IMTS, formerly Direction of Trade Statistics),
through the IMF's SDMX API. Terms read on 1 December 2026 (https://www.imf.org/en/about/copyright-and-terms, "The
Use of IMF Data"): IMF statistical data may be downloaded, used, published and distributed, derivative works
included, with the IMF credited as the source; a material transformation must be stated; commercial reuse needs the
IMF's permission. The build makes one API request. UN Comtrade and WITS are not used: their terms rule out
republishing.
Figures are the IMF's, which mix the country's own reports with IMF staff estimates. Partner rows the IMF marks as
estimated (mostly derived from the partner's reports, for countries that report little) carry a flag.
Only the derived per-country figures are written; no source file is kept in the repository.
Standard library only. Run after build_data.py:  python scripts/build_trade.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the download from disk.
"""
import collections
import datetime
import json
import pathlib
import re
import xml.etree.ElementTree as ET

from build_extra import CACHE, day, fetch

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "trade.json"
TODAY = datetime.date.today()
DATASET = "https://data.imf.org/en/datasets/IMF.STA:IMTS"
FLOWS = {"exp": "XG_FOB_USD", "imp": "MG_CIF_USD"}  # exports valued FOB, imports CIF, both in US$
FIRST, LAST = TODAY.year - 3, TODAY.year - 1  # full years only; a country whose newest total is older is left out
API = (f"https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS/.{'+'.join(FLOWS.values())}..A"
       f"?startPeriod={FIRST}&endPeriod={LAST}")
WORLD = "G001"
# IMF codes that differ from the ISO codes on this map. Other partner codes are country groups (G...), unallocated
# trade (TX...) or states that no longer exist (SUN, YUG...), and are not ranked.
ALIAS = {"KOS": "XKX", "WBG": "PSE"}
GONE = {"ANT", "CSK", "DDR", "SCG", "SUN", "YAR", "YMD", "YUG"}
TOP = 5
MSG = "{http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message}"


def rows(xml):
    """{(reporter, flow, year): {partner: (value, estimated)}} from the SDMX message, and the dataset's update date."""
    root = ET.fromstring(xml)
    ds = root.find(f"{MSG}DataSet")
    flows = {v: k for k, v in FLOWS.items()}
    out = {}
    for s in ds.iter("Series"):
        rep, partner = (ALIAS.get(s.get(k), s.get(k)) for k in ("COUNTRY", "COUNTERPART_COUNTRY"))
        assert s.get("FREQUENCY") == "A" and s.get("INDICATOR") in flows, s.attrib
        for o in s.iter("Obs"):
            if o.get("OBS_VALUE") is None:
                continue
            # "e" is the only status the dataset uses; a new one stops the build so its meaning can be checked.
            assert o.get("STATUS") in (None, "e"), o.attrib
            out.setdefault((rep, flows[s.get("INDICATOR")], int(o.get("TIME_PERIOD"))), {})[partner] = (
                float(o.get("OBS_VALUE")), o.get("STATUS") == "e")
    return out, ds.get("UPDATE_DATE")[:10]


def ranked(partners, rep, total):
    """The largest country partners as [iso3, US$, % of total] plus 1 when the IMF marks the value estimated."""
    real = [(p, v, e) for p, (v, e) in partners.items()
            if re.fullmatch("[A-Z]{3}", p) and p not in GONE and p != rep and v > 0]
    return [[p, round(v), round(100 * v / total, 1)] + ([1] if e else []) for p, v, e in sorted(real, key=lambda r: -r[1])[:TOP]]


def flow(data, rep, key):
    """The newest full year with a world total for this country and flow, or None."""
    totals = {y: data[rep, key, y][WORLD][0] for y in range(LAST, FIRST - 1, -1)
              if data.get((rep, key, y), {}).get(WORLD, (0,))[0] > 0}
    if not totals:
        return None
    ys = sorted(totals, reverse=True)
    y = ys[0]
    # shortcut: a total that falls by over a third or rises by over half against the year before is more often
    # missing months or a currency slip in the source than real trade (Nigeria's 2025 imports are half its statistics
    # office's figure, New Zealand's 2025 values look like NZ dollars), so the year before is shown. Upgrade if the
    # IMF starts flagging incomplete years.
    if len(ys) > 1 and not 2 / 3 <= totals[y] / totals[ys[1]] <= 3 / 2:
        y = ys[1]
    top = ranked(data[rep, key, y], rep, totals[y])
    return {"year": y, "total": round(totals[y]), "top": top} if top else None


# Self-checks on the helpers.
_t = ranked({"G001": (100.0, False), "GX170": (90.0, False), "GBR": (1.0, False), "DEU": (30.0, True), "FRA": (5.0, False), "SUN": (9.0, False), "TX898": (40.0, False),
             "ITA": (12.04, False), "ESP": (0.0, False)}, "FRA", 100.0)
assert _t == [["DEU", 30, 30.0, 1], ["ITA", 12, 12.0], ["GBR", 1, 1.0]], _t
assert flow({("ESP", "exp", LAST - 1): {"G001": (10.0, False), "PRT": (4.0, False)}}, "ESP", "exp") == \
    {"year": LAST - 1, "total": 10, "top": [["PRT", 4, 40.0]]}
assert flow({("ESP", "exp", LAST): {"PRT": (4.0, False)}}, "ESP", "exp") is None
_jump = {("NZL", "imp", LAST): {"G001": (19.0, False), "AUS": (5.0, False)}, ("NZL", "imp", LAST - 1): {"G001": (10.0, False), "CHN": (2.0, False)}}
assert flow(_jump, "NZL", "imp")["year"] == LAST - 1 and flow(_jump, "NZL", "exp") is None
_jump[("NZL", "imp", LAST)]["G001"] = (14.0, False)
assert flow(_jump, "NZL", "imp")["top"] == [["AUS", 5, 35.7]]


# Flows left out because the IMF figures disagree with the country's statistics office (checked 2026-12-01):
# Nigeria's exports to France fall from $4.9bn to $1.35bn while France reports $4.5bn of imports from Nigeria.
DROP = {("NGA", "exp")}


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"]
    isos = sorted({c["iso3"] for c in countries.values() if c.get("iso3")})
    data, updated = rows(fetch(API))

    out = {}
    for iso in isos:
        rec = {k: f for k in FLOWS if (f := flow(data, iso, k)) and (iso, k) not in DROP}
        if rec:
            out[iso] = rec
    out_years = sorted({f["year"] for c in out.values() for f in c.values()})
    # Partners not on the map would show as bare codes in the panel.
    off_map = sorted({p[0] for c in out.values() for f in c.values() for p in f["top"]} - set(isos))
    data_out = {"built": TODAY.isoformat(), "years": [out_years[0], out_years[-1]],
                "sources": [{
                    "name": "International Trade in Goods (by partner country)", "covers": "Main export and import partners",
                    "url": DATASET, "licence": "IMF Copyright and Usage: Use of IMF Data",
                    "licenceUrl": "https://www.imf.org/en/about/copyright-and-terms#data",
                    "attribution": f"Source: International Monetary Fund, International Trade in Goods (by partner country) (IMTS), {DATASET}",
                    "changes": "Reduced to each country's five largest partner countries in its latest full year; shares of "
                               "the country's total with the world are computed from the IMF's values and rounded to one decimal.",
                    "note": "Goods only. Exports are valued free on board, imports including cost, insurance and freight. "
                            "The IMF combines countries' own reports with its staff's estimates, partly from partner "
                            "countries' records; partners marked estimated are such figures. For EU members, trade "
                            "within the EU is credited to the member state goods were shipped from, so the Netherlands "
                            "and Belgium rank higher, and China and the US lower, than in national statistics. Unallocated trade and "
                            "country groups are not ranked. Where a country's total falls by over a third or rises by over "
                            "half in a year, the year before is shown. Taiwan is not a reporting economy in this dataset.",
                    "asOf": day(updated)}],
            "countries": out}

    # Self-checks: a changed source shape, a wrong join or a unit change would show up here.
    top = lambda iso, k: [p[0] for p in out[iso][k]["top"]]
    assert len(out) >= 190, len(out)
    assert not off_map, off_map
    assert "USA" in top("CHN", "exp") and {"CHN", "MEX", "CAN"} <= set(top("USA", "imp")) and top("FRA", "exp")[0] == "DEU"
    assert "CHN" in top("RUS", "exp") and "USA" in top("IND", "exp") and 1e12 < out["USA"]["exp"]["total"] < 5e12
    assert "XKX" in out and "PSE" in out and "TWN" not in out
    flows = [f for c in out.values() for f in c.values()]
    assert sum(f["year"] == LAST for f in flows) > 0.8 * len(flows), "many countries fell back a year: check the source"
    for c in out.values():
        for f in c.values():
            shares = [p[2] for p in f["top"]]
            assert LAST >= f["year"] >= FIRST and len(f["top"]) <= TOP and shares == sorted(shares, reverse=True)
            assert sum(p[1] for p in f["top"]) <= f["total"] * 1.001, f  # a partner bigger than the total is a broken row

    text = json.dumps(data_out, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-8")) < 200_000, len(text)
    PATH.write_bytes(text.encode("utf-8"))
    print(f"wrote {PATH} ({len(out)} countries, {PATH.stat().st_size // 1024} KB, years {data_out['years']})")
    for k in FLOWS:
        print(f"  {k}: {sum(k in c for c in out.values())} countries, years "
              f"{dict(sorted(collections.Counter(c[k]['year'] for c in out.values() if k in c).items()))}")


if __name__ == "__main__":
    main()
