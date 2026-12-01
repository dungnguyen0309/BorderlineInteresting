"""Build data/relations.json for the Relations tab: voting alignment in the UN General Assembly, memberships of
international organisations, declarations accepting the ICJ's compulsory jurisdiction, and aid received.

Sources, with their terms as read on 30 November 2026 (the file's "sources" repeats them for the Sources section):
- UN General Assembly voting data, UN Dag Hammarskjöld Library: non-commercial use with attribution. The Library's
  terms do not permit automated downloads, so this script never fetches the file. Download the CSV by hand from
  https://digitallibrary.un.org/record/4060887 and pass its path; without a path the votes of the last build are kept.
- CIA World Factbook through the factbook/factbook.json mirror (public domain): memberships.
- International Court of Justice, declarations recognising its jurisdiction as compulsory (non-commercial use).
- World Bank World Development Indicators (CC BY 4.0): net official development assistance received.
Left out because their terms rule out republishing: the party lists of the ICC and the UN Treaty Collection (Rome
Statute, Paris Agreement) and the trade partners in WITS / UN Comtrade. UNFCCC allows reuse but turns scripts away.

Standard library only. Run after build_data.py:  python scripts/build_relations.py [path/to/votes_ga.csv]
Pages and files fetched are kept for a day in a folder outside the repository (BI_CACHE, or the system temp folder).
"""
import collections
import concurrent.futures
import csv
import datetime
import hashlib
import html
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import unicodedata
import urllib.request

from build_profiles import FACTBOOK_RAW, FACTBOOK_TREE
from build_security import fips_codes

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "relations.json"
CACHE = pathlib.Path(os.environ.get("BI_CACHE") or pathlib.Path(tempfile.gettempdir()) / "borderline-interesting-cache")
UA = {"User-Agent": "Borderline-Interesting-research-map/1.0 (static site build script)"}
WB = "https://api.worldbank.org/v2"
VOTES_URL = "https://digitallibrary.un.org/record/4060887"
ICJ_URL = "https://www.icj-cij.org/declarations"
FACTBOOK_COMMITS = "https://api.github.com/repos/factbook/factbook.json/commits?path=europe&per_page=100"  # data, not the README

POWERS = ["USA", "CHN", "RUS"]
FIRST_SESSION = 46  # opened in September 1991
MIN_VOTES = 10  # a session with fewer shared votes gives no figure
VOTES_UNIT = ("% of recorded votes on adopted resolutions cast the same way (yes, no or abstain), "
              "counting only votes in which both states voted")
OLDEST_YEAR = 2020  # a country that has left the list of aid recipients keeps its last year in the series; leave those out

# The Factbook's list mixes memberships with other things. Left out, by role and by name:
# bodies a country's private organisations join, not the state, and rotating seats that were out of date years ago;
SKIP_ROLES = {"ngos", "national committees", "temporary"}
# chambers of commerce and trade union federations (the "NGOs" mark is sometimes missing), the elected Human Rights
# Council, groupings replaced before the Factbook closed (USMCA, G-7, EAEU and UNASUR are listed beside them),
SKIP_NAMES = {"ICC", "ITUC", "WFTU", "GCTU", "UNHRC", "NAFTA", "G-8", "EAEC", "CSN", "Union Latina"}
# bodies of the EU (membership of the EU comes from data/blocs.json, kept by hand: the Factbook still has the UK in it),
# the International Criminal Court (that is treaty status, and the Factbook misses every state that joined after 2019),
SKIP_NAMES |= {"ECB", "EIB", "EMU", "ICCt"}
# and peace operations a country sent personnel to (the Security tab has deployments).
SKIP_NAMES |= {"ATMIS", "MINURCAT", "MINURSO", "MINUSCA", "MINUSMA", "MINUSTAH", "MNJTF", "MONUSCO", "UNAMA", "UNAMID",
               "UNDOF", "UNFICYP", "UNIFIL", "UNISFA", "UNMHA", "UNMIL", "UNMIS", "UNMISS", "UNMIT", "UNMOGIP", "UNOCI",
               "UNSMIL", "UNSOM", "UNSOS", "UNTSO", "UNVIM"}
# One spelling for each body and each role.
SAME_ORG = {"G- 9": "G-9", "ICCT": "ICCt", "UNSC": "UN Security Council", "WBG": "World Bank Group", "BCIE": "CABEI",
            "Commonwealth of Nations": "C", "Francophonie": "OIF", "EEU": "EAEU"}
SAME_ROLE = {"partners": "partner", "nonregional members": "nonregional member", "candidates": "candidate",
             "associate member": "associate", "associated member": "associate"}
# Wikidata's item for Denmark is the Kingdom, which carries no Factbook code.
FIPS_EXTRA = {"DNK": "DA"}

# Full names for the Factbook's abbreviations. Names already written out (Arctic Council, Paris Club) need none.
ORG_NAMES = {
    "ABEDA": "Arab Bank for Economic Development in Africa", "ACP": "Organisation of African, Caribbean and Pacific States",
    "ACS": "Association of Caribbean States", "ADB": "Asian Development Bank",
    "AFESD": "Arab Fund for Economic and Social Development", "AIIB": "Asian Infrastructure Investment Bank",
    "ALBA": "Bolivarian Alliance for the Peoples of Our America", "AMF": "Arab Monetary Fund", "AMU": "Arab Maghreb Union",
    "ANZUS": "Australia, New Zealand, United States Security Treaty", "AOSIS": "Alliance of Small Island States",
    "APEC": "Asia-Pacific Economic Cooperation", "ARF": "ASEAN Regional Forum", "ASEAN": "Association of Southeast Asian Nations",
    "AU": "African Union", "AfDB": "African Development Bank", "BA": "Baltic Assembly",
    "BDEAC": "Central African States Development Bank",
    "BIMSTEC": "Bay of Bengal Initiative for Multi-Sectoral Technical and Economic Cooperation",
    "BIS": "Bank for International Settlements", "BSEC": "Organization of the Black Sea Economic Cooperation",
    "Benelux": "Benelux Union", "C": "Commonwealth of Nations", "CABEI": "Central American Bank for Economic Integration",
    "CACM": "Central American Common Market", "CAEU": "Council of Arab Economic Unity", "CAN": "Andean Community", "CARIBCAN": "Caribbean-Canada Trade Agreement",
    "CARIFORUM": "Caribbean Forum", "CBI": "Caribbean Basin Initiative", "CBSS": "Council of the Baltic Sea States",
    "CD": "Community of Democracies", "CDB": "Caribbean Development Bank", "CE": "Council of Europe",
    "CEI": "Central European Initiative", "CELAC": "Community of Latin American and Caribbean States",
    "CEMAC": "Economic and Monetary Community of Central Africa", "CEPGL": "Economic Community of the Great Lakes Countries",
    "CERN": "European Organization for Nuclear Research",
    "CICA": "Conference on Interaction and Confidence Building Measures in Asia", "CIS": "Commonwealth of Independent States",
    "COMESA": "Common Market for Eastern and Southern Africa", "CP": "Colombo Plan",
    "CPLP": "Community of Portuguese Language Countries", "CSME": "Caricom Single Market and Economy",
    "CSTO": "Collective Security Treaty Organization", "Caricom": "Caribbean Community",
    "D-8": "D-8 Organization for Economic Cooperation", "EAC": "East African Community", "EADB": "East African Development Bank",
    "EAEU": "Eurasian Economic Union", "EAPC": "Euro-Atlantic Partnership Council", "EAS": "East Asia Summit",
    "EBRD": "European Bank for Reconstruction and Development",
    "ECCU": "Eastern Caribbean Currency Union", "ECO": "Economic Cooperation Organization",
    "ECOWAS": "Economic Community of West African States", "EFTA": "European Free Trade Association",
    "EITI": "Extractive Industries Transparency Initiative", "EPA": "Economic Partnership Agreement with the European Union",
    "ESA": "European Space Agency", "ESCAP": "UN Economic and Social Commission for Asia and the Pacific",
    "EU": "European Union", "Entente": "Council of the Entente", "FAO": "Food and Agriculture Organization",
    "FATF": "Financial Action Task Force", "FIFA": "International Federation of Association Football", "FZ": "Franc Zone",
    "G-10": "Group of 10", "G-11": "Group of 11", "G-15": "Group of 15", "G-20": "Group of 20", "G-24": "Group of 24",
    "G-3": "Group of 3", "G-5": "Group of 5", "G-7": "Group of 7", "G-77": "Group of 77", "G-9": "Group of 9",
    "GCC": "Gulf Cooperation Council", "GUAM": "Organization for Democracy and Economic Development",
    "IADB": "Inter-American Development Bank", "IAEA": "International Atomic Energy Agency",
    "IBRD": "International Bank for Reconstruction and Development", "ICAO": "International Civil Aviation Organization",
    "ICGLR": "International Conference on the Great Lakes Region",
    "ICRM": "International Red Cross and Red Crescent Movement",
    "ICSID": "International Centre for Settlement of Investment Disputes", "IDA": "International Development Association",
    "IDB": "Islamic Development Bank", "IEA": "International Energy Agency",
    "IFAD": "International Fund for Agricultural Development", "IFC": "International Finance Corporation",
    "IFRCS": "International Federation of Red Cross and Red Crescent Societies",
    "IGAD": "Intergovernmental Authority on Development", "IHO": "International Hydrographic Organization",
    "ILO": "International Labour Organization", "IMF": "International Monetary Fund",
    "IMO": "International Maritime Organization", "IMSO": "International Mobile Satellite Organization",
    "IOC": "International Olympic Committee", "IOM": "International Organization for Migration",
    "IORA": "Indian Ocean Rim Association", "IPU": "Inter-Parliamentary Union",
    "ISO": "International Organization for Standardization", "ITC": "International Trade Centre",
    "ITSO": "International Telecommunications Satellite Organization", "ITU": "International Telecommunication Union",
    "InOC": "Indian Ocean Commission", "Interpol": "International Criminal Police Organization",
    "LAES": "Latin American and Caribbean Economic System", "LAIA": "Latin American Integration Association",
    "LAS": "League of Arab States", "LCBC": "Lake Chad Basin Commission", "MIGA": "Multilateral Investment Guarantee Agency",
    "MSG": "Melanesian Spearhead Group", "Mercosur": "Southern Common Market", "NAM": "Non-Aligned Movement",
    "NATO": "North Atlantic Treaty Organization", "NC": "Nordic Council", "NEA": "Nuclear Energy Agency",
    "NIB": "Nordic Investment Bank", "NSG": "Nuclear Suppliers Group",
    "OAPEC": "Organization of Arab Petroleum Exporting Countries", "OAS": "Organization of American States",
    "OECD": "Organisation for Economic Co-operation and Development", "OECS": "Organisation of Eastern Caribbean States",
    "OIC": "Organisation of Islamic Cooperation", "OIF": "Organisation internationale de la Francophonie",
    "OPANAL": "Agency for the Prohibition of Nuclear Weapons in Latin America and the Caribbean",
    "OPCW": "Organisation for the Prohibition of Chemical Weapons", "OPEC": "Organization of the Petroleum Exporting Countries",
    "OSCE": "Organization for Security and Co-operation in Europe", "PCA": "Permanent Court of Arbitration",
    "PFP": "Partnership for Peace", "PIF": "Pacific Islands Forum",
    "PROSUR": "Forum for the Progress and Integration of South America", "Quad": "Quadrilateral Security Dialogue",
    "SAARC": "South Asian Association for Regional Cooperation", "SACEP": "South Asia Co-operative Environment Programme",
    "SACU": "Southern African Customs Union", "SADC": "Southern African Development Community",
    "SCO": "Shanghai Cooperation Organisation", "SELEC": "Southeast European Law Enforcement Center",
    "SICA": "Central American Integration System", "SPC": "Pacific Community",
    "Sparteca": "South Pacific Regional Trade and Economic Cooperation Agreement", "UN": "United Nations",
    "UNASUR": "Union of South American Nations", "UNCDF": "UN Capital Development Fund",
    "UNCTAD": "UN Conference on Trade and Development", "UNDP": "UN Development Programme",
    "UNECA": "UN Economic Commission for Africa", "UNEP": "UN Environment Programme",
    "UNESCO": "UN Educational, Scientific and Cultural Organization", "UNFPA": "UN Population Fund",
    "UNHCR": "UN High Commissioner for Refugees", "UNICEF": "UN Children's Fund",
    "UNIDO": "UN Industrial Development Organization", "UNITAR": "UN Institute for Training and Research",
    "UNOOSA": "UN Office for Outer Space Affairs", "UNOPS": "UN Office for Project Services",
    "UNRWA": "UN Relief and Works Agency for Palestine Refugees in the Near East", "UNWTO": "World Tourism Organization",
    "UPU": "Universal Postal Union", "USMCA": "United States-Mexico-Canada Agreement", "WADB": "West African Development Bank",
    "WAEMU": "West African Economic and Monetary Union", "WCO": "World Customs Organization", "WFP": "World Food Programme",
    "WHO": "World Health Organization", "WIPO": "World Intellectual Property Organization",
    "WMO": "World Meteorological Organization", "WTO": "World Trade Organization", "ZC": "Zangger Committee",
}


def get(url, tries=4):
    """Text of a URL, kept for a day in the cache folder."""
    f = CACHE / hashlib.sha1(url.encode()).hexdigest()
    if f.exists() and time.time() - f.stat().st_mtime < 86400:
        return f.read_text(encoding="utf-8")
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
                text = r.read().decode("utf-8")
            break
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return text


def session_of(date, session=""):
    """Regular session a vote counts in. Session N opens in September of 1945 + N. Special and emergency special
    sessions (ES-10, ES-11) have no regular number, so they count in the regular session running at the time."""
    d = datetime.date.fromisoformat(date.strip()[:10])
    by_date = d.year - 1945 if (d.month, d.day) >= (9, 15) else d.year - 1946
    s = session.strip()
    return int(s) if s.isdigit() and abs(int(s) - by_date) <= 1 else by_date


def alignment(rows, isos, min_votes=MIN_VOTES):
    """Share of votes each state cast the same way as each of POWERS, per session, from the Library's CSV rows.
    Returns the block for the top of the file, the per-country records and the member codes not on this map."""
    ballots = collections.defaultdict(dict)  # (session, resolution) -> {member: vote}
    last, unknown = "", collections.Counter()
    for r in rows:
        last = max(last, r["date"].strip()[:10])
        n = session_of(r["date"], r.get("session") or "")
        code, vote = r["ms_code"].strip().upper(), r["ms_vote"].strip().upper()
        if n < FIRST_SESSION or vote not in ("Y", "N", "A"):  # X: did not vote
            continue
        if code not in isos:
            unknown[code] += 1
            continue
        ballots[n, r.get("undl_link") or r["resolution"]][code] = vote
    # The session the last vote falls in may still be running; every one before it is complete.
    latest = session_of(last) - 1
    sessions = range(FIRST_SESSION, latest + 1)
    same, both = collections.Counter(), collections.Counter()
    for (n, _), cast in ballots.items():
        for p in POWERS:
            if p in cast and n <= latest:
                for c, v in cast.items():
                    both[c, p, n] += 1
                    same[c, p, n] += v == cast[p]
    out = {}
    for c in sorted({c for c, _, _ in both}):
        rec = {p: [round(100 * same[c, p, n] / both[c, p, n]) if both[c, p, n] >= min_votes else None for n in sessions]
               for p in POWERS if p != c}
        rec = {p: v for p, v in rec.items() if any(x is not None for x in v)}
        if rec:
            rec["n"] = {p: both[c, p, latest] for p in rec}  # votes counted in the latest session
            out[c] = rec
    head = {"unit": VOTES_UNIT, "with": POWERS, "years": [1945 + FIRST_SESSION, 1945 + latest], "session": latest,
            "minVotes": min_votes, "through": last}
    return head, out, unknown


def memberships(text):
    """"ADB, OAS (observer), ICC (NGOs), WTO (2024)" -> (["ADB", "OAS", "WTO"], {"OAS": "observer"}, "").
    The last item is a sentence the Factbook puts before the list (Afghanistan's)."""
    text = html.unescape(re.sub(r"<[^>]+>", "", text or "")).replace("\xa0", " ").strip()
    text = re.sub(r"\s*\(\d{4}\)\s*$", "", text)  # the year of the entry, on one country only
    note, colon, rest = text.partition(": ")
    if colon and "," not in note:
        text = rest
    orgs, roles = [], {}
    for item in re.split(r"[,;]\s*(?![^()]*\))", text):  # a comma inside brackets belongs to the role
        name = re.sub(r"\s*\([^)]*\)", "", item).strip()
        name = SAME_ORG.get(name, name)
        role = ", ".join(SAME_ROLE.get(r.strip(), r.strip()) for r in re.findall(r"\(([^)]*)\)", item))
        if not name or name.lower() in ("none", "na") or name in SKIP_NAMES or role.lower() in SKIP_ROLES or name in orgs:
            continue
        orgs.append(name)
        if role:
            roles[name] = role
    return orgs, roles, note if colon and "," not in note else ""


def norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", s.replace("'", ""))).strip()


def resolve(name, names):
    """ISO3 for a name as an official list writes it: "Guinea, Republic of", "Cote d'Ivoire"."""
    head, _, tail = name.partition(", ")
    for form in (name, f"{tail} {head}", head):
        if norm(form) in names:
            return names[norm(form)]
    return None


def icj(names):
    page = get(ICJ_URL)
    rows = re.findall(r'<a href="/declarations/[^"]+">\s*([^<]+?)\s*<small><time datetime="(\d{4}-\d\d-\d\d)', page)
    stated = int(re.search(r"declarations of (\d+) States", page).group(1))
    assert len(rows) == stated, f"the ICJ page says {stated} declarations, {len(rows)} read"
    out = {}
    for name, date in rows:
        iso = resolve(html.unescape(name), names)
        assert iso, f"no country on this map for the ICJ's {name!r}"
        out[iso] = date
    assert len(out) == stated
    return out


def aid(isos):
    rows = json.loads(get(f"{WB}/country/all/indicator/DT.ODA.ODAT.GN.ZS?format=json&mrnev=1&per_page=500"))[1] or []
    return {r["countryiso3code"]: [round(r["value"], 2) + 0, int(r["date"])] for r in rows  # + 0: no "-0.0"
            if r["value"] is not None and int(r["date"]) >= OLDEST_YEAR and r["countryiso3code"] in isos}


# Self-checks on the parsers, the vote rows shaped as the Library's data dictionary describes them.
assert session_of("2025-12-01", "80") == 80 and session_of("2026-09-10", "80") == 80 and session_of("2026-09-17", "81") == 81
assert session_of("2026-02-24", "ES-11") == 80 and session_of("2026-02-24", "11") == 80 and session_of("1991-12-17") == 46
_votes = lambda res, date, session, **cast: [
    {"ms_code": c, "ms_vote": v, "date": date, "session": session, "resolution": res, "undl_link": ""} for c, v in cast.items()]
_head, _out, _unknown = alignment(
    _votes("A/RES/80/1", "2025-12-01", "80", USA="N", CHN="Y", RUS="Y", VNM="Y", DEU="A", YUG="Y")
    + _votes("A/RES/80/2", "2025-12-02", "80", USA="Y", CHN="Y", RUS="N", VNM="Y", DEU="Y")
    + _votes("A/RES/ES-11/9", "2026-02-24", "ES-11", USA="N", CHN="A", RUS="N", VNM="A", DEU="Y")
    + _votes("A/RES/80/3", "2026-03-01", "80", USA="Y", CHN="Y", RUS="Y", VNM="X", DEU="Y")
    + _votes("A/RES/81/1", "2026-09-17", "81", USA="N", CHN="Y", RUS="Y", VNM="Y", DEU="Y"),
    {"USA", "CHN", "RUS", "VNM", "DEU"}, min_votes=1)
assert _head["session"] == 80 and _head["years"] == [1991, 2025] and _head["through"] == "2026-09-17"
assert _out["VNM"]["USA"][-1] == 33 and _out["VNM"]["CHN"][-1] == 100 and _out["VNM"]["n"] == {"USA": 3, "CHN": 3, "RUS": 3}
assert _out["DEU"]["USA"][-1] == 50 and _out["DEU"]["n"]["USA"] == 4 and len(_out["VNM"]["USA"]) == 35
assert "USA" not in _out["USA"] and _out["USA"]["RUS"][-1] == 50 and _unknown == {"YUG": 1}
assert memberships("ADB, OAS (observer), ICC (NGOs), MONUSCO, EU (candidate, 2022), G- 9, IGAD (partners), WTO (2024)") == (
    ["ADB", "OAS", "EU", "G-9", "IGAD", "WTO"], {"OAS": "observer", "EU": "candidate, 2022", "IGAD": "partner"}, "")
assert memberships("Representatives do not take part: ADB, EITI (compliant country) (suspended), UNSC (temporary)") == (
    ["ADB", "EITI"], {"EITI": "compliant country, suspended"}, "Representatives do not take part")
assert memberships("none") == ([], {}, "") and memberships(None) == ([], {}, "")
_names = {norm(n): i for i, n in (("GIN", "Guinea"), ("GNB", "Guinea-Bissau"), ("IRN", "Islamic Republic of Iran"), ("CIV", "Côte d'Ivoire"))}
assert [resolve(n, _names) for n in ("Guinea, Republic of", "Guinea-Bissau", "Iran, Islamic Republic of", "Cote d'Ivoire", "Atlantis")] == ["GIN", "GNB", "IRN", "CIV", None]


def main():
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"].values()
    isos = sorted({c["iso3"] for c in countries if c.get("iso3")})
    # Other names first (two-letter codes left out), so that a country's own name wins where two collide.
    names = {norm(n): c["iso3"] for c in countries if c.get("iso3") for n in c.get("alt", []) if len(n) > 3}
    names.update({norm(c["name"]): c["iso3"] for c in countries if c.get("iso3")})
    today = datetime.date.today().isoformat()
    prev = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}
    out = {iso: {} for iso in isos}
    sources = []

    # Votes: from the CSV given on the command line, or carried over from the last build.
    if len(sys.argv) > 1:
        csv_path = pathlib.Path(sys.argv[1])
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            rows = csv.DictReader(f)
            lost = {"ms_code", "ms_vote", "date", "resolution"} - set(rows.fieldnames or [])
            if lost:
                sys.exit(f"{csv_path.name} has no column {sorted(lost)}: the Library changed the file's layout. "
                         f"Compare its metadata file at {VOTES_URL} with alignment() in this script.")
            try:
                votes, by_iso, unknown = alignment(rows, set(isos))
            except ValueError as e:  # a date that is not YYYY-MM-DD
                sys.exit(f"{csv_path.name}: {e}. The Library changed how it writes dates; update session_of() in this script.")
        saved = datetime.date.fromtimestamp(csv_path.stat().st_mtime)
        sources.append({
            "id": "votes", "name": "United Nations General Assembly voting data", "url": VOTES_URL,
            "licence": "Copyright United Nations; non-commercial use with attribution",
            "attribution": f"United Nations Dag Hammarskjöld Library, United Nations General Assembly Voting Data, United Nations, "
                           f"{saved.year}, downloaded from {VOTES_URL} on {saved.isoformat()}. © United Nations",
            "asOf": votes["through"]})
        print(f"votes: sessions {FIRST_SESSION}-{votes['session']}, {len(by_iso)} states; member codes not on this map: {dict(unknown)}")
        # A changed file layout or a wrong join would show up here.
        assert votes["session"] >= 80 and by_iso["ISR"]["USA"][-1] > 70 > by_iso["CUB"]["USA"][-1], "vote shares look wrong"
        assert by_iso["VNM"]["n"]["USA"] >= 40 and len(by_iso) >= 185
    else:
        votes = prev.get("votes")
        by_iso = {iso: rec["votes"] for iso, rec in prev.get("countries", {}).items() if "votes" in rec}
        sources += [s for s in prev.get("sources", []) if s.get("id") == "votes"]
        print("votes: kept from the last build" if votes else
              f"votes: none yet. The Library's terms do not allow a script to fetch them: download the CSV by hand from "
              f"{VOTES_URL} and run  python scripts/build_relations.py path/to/votes_ga.csv")
    for iso, rec in by_iso.items():
        if iso in out:
            out[iso]["votes"] = rec

    # Memberships. The mirror's last "auto-update" commit is the last time the Factbook itself changed.
    commits = json.loads(get(FACTBOOK_COMMITS))
    factbook_date = next(c["commit"]["committer"]["date"][:10] for c in commits if c["commit"]["message"].startswith("auto-update"))
    fips = dict(FIPS_EXTRA)
    for i in range(0, len(isos), 80):
        fips.update(fips_codes(isos[i:i + 80]))
    fb_path = {pathlib.PurePosixPath(t["path"]).stem.upper(): t["path"] for t in json.loads(get(FACTBOOK_TREE))["tree"]
               if t["path"].endswith(".json") and "/" in t["path"]}

    def member(iso):
        code = fips.get(iso)
        if not code or code not in fb_path:
            return iso, ([], {}, "")
        try:
            gov = json.loads(get(FACTBOOK_RAW + fb_path[code])).get("Government") or {}
        except Exception as e:  # one missing file should not stop the build
            print("no factbook entry for", iso, e)
            return iso, ([], {}, "")
        return iso, memberships((gov.get("International organization participation") or {}).get("text"))

    # The blocs the app keeps by hand (NATO, EU, BRICS, G7 ...) are current; the Factbook's lists of them are not.
    curated = {b["name"] for b in json.loads((ROOT / "data" / "blocs.json").read_text(encoding="utf-8"))["blocs"]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for iso, (orgs, roles, note) in pool.map(member, isos):
            orgs = [o for o in orgs if o.replace("-", "") not in curated]
            roles = {o: r for o, r in roles.items() if o in orgs}
            if orgs:
                out[iso].update({"orgs": orgs, **({"roles": roles} if roles else {}), **({"orgsNote": note} if note else {})})
    used = collections.Counter(o for r in out.values() for o in r.get("orgs", []))
    sources.append({
        "id": "orgs", "name": "The World Factbook, international organization participation",
        "url": "https://github.com/factbook/factbook.json", "licence": "Public domain (CC0 1.0)",
        "attribution": "Central Intelligence Agency, The World Factbook, through the factbook/factbook.json mirror. "
                       f"The CIA closed the Factbook in February 2026; the mirror's last update from it is dated {factbook_date}",
        "asOf": factbook_date})

    for iso, date in icj(names).items():
        out[iso]["law"] = {"icj": date}
    law = {"icj": {"name": "Declaration recognising the jurisdiction of the International Court of Justice as compulsory",
                   "date": "deposited", "asOf": today, "url": ICJ_URL}}
    sources.append({
        "id": "icj", "name": "Declarations recognizing the jurisdiction of the Court as compulsory", "url": ICJ_URL,
        "licence": "Non-commercial use (ICJ website disclaimer, paragraph 4)",
        "attribution": "International Court of Justice", "asOf": today})

    for iso, v in aid(set(isos)).items():
        out[iso]["oda"] = v
    sources.append({
        "id": "oda", "name": "Net ODA received (% of GNI), World Development Indicators",
        "url": "https://data.worldbank.org/indicator/DT.ODA.ODAT.GN.ZS", "licence": "CC BY 4.0",
        "attribution": "World Bank, World Development Indicators (DT.ODA.ODAT.GN.ZS), from the OECD Development Assistance Committee",
        "asOf": str(max(r["oda"][1] for r in out.values() if "oda" in r))})

    out = {iso: rec for iso, rec in out.items() if rec}
    data = {"built": today, **({"votes": votes} if votes else {}), "law": law,
            "orgNames": {k: ORG_NAMES[k] for k in sorted(used) if k in ORG_NAMES}, "sources": sources, "countries": out}

    # Self-checks: a changed source format or a bad join shows up here.
    assert {"APEC", "UN", "WTO"} <= set(out["VNM"]["orgs"]) and {"OECD", "OSCE", "CE"} <= set(out["DEU"]["orgs"])
    assert out["USA"]["roles"]["UN Security Council"] == "permanent" and "NC" in out["DNK"]["orgs"]
    assert out["VAT"]["roles"]["UN"] == "observer" and "Taliban" in out["AFG"]["orgsNote"] and "EFTA" in out["CHE"]["orgs"]
    assert not used.keys() & (SKIP_NAMES | {"EU", "NATO", "G-7"}) and sum("orgs" in r for r in out.values()) >= 225
    assert "2026-01-01" <= factbook_date <= today
    declared = {iso for iso, r in out.items() if "law" in r}
    assert "COD" in declared and not {"COG", "USA", "CHN", "RUS", "FRA"} & declared and out["GBR"]["law"]["icj"] == "2017-02-22"
    assert out["ETH"]["oda"][0] > 1 and "oda" not in out["DEU"] and sum("oda" in r for r in out.values()) >= 120
    print("written out in the Factbook, no full name given:", sorted(k for k in used if k not in ORG_NAMES))

    PATH.write_bytes(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    counts = {k: sum(k in r for r in out.values()) for k in ("votes", "orgs", "law", "oda")}
    print(f"wrote {PATH} ({len(out)} countries; {counts}; {len(used)} organisations; {PATH.stat().st_size // 1024} KB; "
          f"Factbook {factbook_date})")


if __name__ == "__main__":
    main()
