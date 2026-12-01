"""Build data/elections.json: each country's most recent national legislative and presidential election and national
referendum, and the next ones scheduled, for the Institutions tab.

Source: Wikidata (CC0 1.0, terms read on 1 December 2026), through its query service. Every date, name and winner in
the file comes from Wikidata. Its election items are uneven, so a type is left out for a country rather than shown
wrong:
- only items whose jurisdiction (P1001) is the country itself count, which drops state, local and constituency votes;
- by-elections, primaries, European Parliament, local and upper-house elections and vice-presidential votes are skipped;
- a past election needs an exact day (P585) whose year agrees with its label. A later item it links to as "followed by"
  (P156) that is neither held nor clearly ahead (no date, or a past date without a day) means Wikidata may be missing
  the true last election, so the type is dropped;
- each last and next election is checked against two English Wikipedia pages, used only as a check: the national
  electoral calendars (one page a year from 2015) and the "List of next general elections". The Wikidata date must be
  in the calendar and no later vote of that type may be listed there; the list's last legislative and presidential
  election must be the same vote (its date is the first round, Wikidata's the last) and its next one the same date.
  Calendar entries that link only to missing articles are ignored (one lists a 2025 Indian presidential election);
- a last election older than a full term plus a year, or a territory's election from before the calendars begin, is
  more often a missing item than a postponed vote, so it is dropped too (Palestine's 2006 legislature goes with it);
- a winner is kept for presidential elections only, when Wikidata names one successful candidate (P991) and the
  election's English Wikipedia article names that person in its introduction.
Standard library only. Run after build_data.py:  python scripts/build_elections.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the downloads from disk.
"""
import collections
import datetime
import hashlib
import json
import pathlib
import re
import sys
import unicodedata
import urllib.parse

from build_people_groups import SPARQL, get
from build_profiles import ALIAS, BACK

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "elections.json"
CACHE = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
TODAY = datetime.date.today()
FIRST = "2005-01-01"  # older items are not needed: MAX_AGE drops anything that old

# Election classes: type -> roots whose subclasses count. Legislative covers general elections too.
ROOTS = {"leg": ["Q2618461", "Q1076105"], "pres": ["Q858439"], "ref": ["Q43109"]}
PUBLIC = "Q40231"  # "public election", the bare class some national items carry; typed by their label
# By-election, European Parliament election, primary, local referendum, Swiss Federal Council election, municipal election.
SKIP_ROOTS = ["Q1057954", "Q1128324", "Q669262", "Q1021073", "Q1006573", "Q152450"]
# Upper-house classes filed under "legislative election", and Austria's citizens' initiative (a petition, not a vote).
SKIP_CLASSES = {"Q56821289", "Q11931634", "Q24333627", "Q11267647", "Q28333164", "Q2243695", "Q3587541", "Q3586673",
                "Q115536116", "Q24541623", "Q24833619", "Q2531827"}
SKIP_LABEL = re.compile(r"(?i)senat|rajya|councillors|council of states|seanad|house of lords|bundesrat|federation council|"
                        r"council of the republic|national council of provinces|bhutanese national council|vice[- ]pres|"
                        r"constituency|by-election|primar(y|ies)|local|municipal|recall")
NEXT = re.compile(r"(?i)^next\b")  # "next German federal election": a placeholder, never the last one held
# Longest regular terms (Liberia's House, six years; presidents of Cameroon or Kazakhstan, seven) plus one.
MAX_AGE = {"leg": 7, "pres": 8}

WIKI = "https://en.wikipedia.org/w/api.php?format=json&formatversion=2&"
CAL_YEARS = range(TODAY.year - 11, TODAY.year + 2)  # pages exist up to next year
NEXT_LIST = "List of next general elections"
RUNOFF = 70  # days from a first round or phase to the last one (India's 2024 vote ran six weeks)
MONTHS = "January February March April May June July August September October November December".split()
# Names in the Wikipedia pages that countries.json spells differently.
WIKI_NAMES = {"Czech Republic": "CZE", "Ivory Coast": "CIV", "East Timor": "TLS", "The Gambia": "GMB", "Gambia": "GMB",
              "Republic of the Congo": "COG", "Republic of Congo": "COG", "Democratic Republic of the Congo": "COD",
              "Federated States of Micronesia": "FSM", "Micronesia": "FSM", "Cape Verde": "CPV", "The Bahamas": "BHS",
              "Vatican City": "VAT", "Turkey": "TUR", "United States Virgin Islands": "VIR", "U.S. Virgin Islands": "VIR",
              "Saint Helena, Ascension and Tristan da Cunha": "SHN", "Saint Helena": "SHN", "Kosovo": "XKX",
              "Palestine": "PSE", "Åland": "ALA", "Netherlands": "NLD", "Republic of Macedonia": "MKD"}
LABELS = {"leg": "Legislative", "pres": "Presidential", "ref": "Referendum"}


def fetch(url):
    """JSON at url, from the cache folder when one was given."""
    f = CACHE and CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")
    if f and f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    for i in range(3):  # the query service sometimes cuts a long answer off mid-stream
        try:
            body = get(url)
            break
        except json.JSONDecodeError:
            if i == 2:
                raise
    if f:
        f.write_text(json.dumps(body), encoding="utf-8")
    return body


def sparql(q):
    return [{k: v["value"].rsplit("/", 1)[-1] if v["type"] == "uri" else v["value"] for k, v in b.items()}
            for b in fetch(SPARQL + urllib.parse.quote(q))["results"]["bindings"]]


def wiki(page):
    return fetch(WIKI + "action=parse&prop=wikitext&redirects=1&page=" + urllib.parse.quote(page))["parse"]["wikitext"]


def pages(titles, query):
    """Requested title -> page object, 20 titles a call, following normalisation and redirects."""
    titles, out = sorted(titles), {}
    for i in range(0, len(titles), 20):
        q = fetch(WIKI + f"action=query&redirects=1&{query}&titles=" + urllib.parse.quote("|".join(titles[i:i + 20])))["query"]
        moved = {x["from"]: x["to"] for x in q.get("normalized", []) + q.get("redirects", [])}
        found = {p["title"]: p for p in q["pages"]}
        for t in titles[i:i + 20]:
            out[t] = found.get(moved.get(moved.get(t, t), moved.get(t, t)), {"missing": True})
    return out


def batched(ids, n=150):
    ids = sorted(ids)
    for i in range(0, len(ids), n):
        yield " ".join("wd:" + x for x in ids[i:i + n])


def closure(roots):
    values = " ".join("wd:" + r for r in roots)
    return {r["cls"] for r in sparql(f"SELECT DISTINCT ?cls WHERE {{ VALUES ?root {{ {values} }} ?cls wdt:P279* ?root }}")}


def dated(where):
    """item -> {(ISO date, precision)} for the point-in-time statements that are not deprecated."""
    out = collections.defaultdict(set)
    for r in sparql(f"""SELECT ?e ?d ?p WHERE {{ {where} ?e p:P585 ?s . ?s psv:P585 [ wikibase:timeValue ?d ; wikibase:timePrecision ?p ] .
  FILTER NOT EXISTS {{ ?s wikibase:rank wikibase:DeprecatedRank }} }}"""):
        out[r["e"]].add((r["d"][:10], int(r["p"])))
    return out


def details(ids):
    """Label, classes, jurisdictions, successful candidates, "followed by" and "part of" for each item."""
    out = {}
    for values in batched(ids):
        for r in sparql(f"""SELECT ?e ?eLabel ?p ?v WHERE {{ VALUES ?e {{ {values} }}
  OPTIONAL {{ VALUES ?p {{ wdt:P31 wdt:P1001 wdt:P991 wdt:P156 wdt:P361 }} ?e ?p ?v }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }} }}"""):
            d = out.setdefault(r["e"], {"label": r["eLabel"], "P31": set(), "P1001": set(), "P991": set(), "P156": set(), "P361": set()})
            if "p" in r:
                d[r["p"]].add(r["v"])
    return out


def label_years(label):
    years = [int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", label)]
    m = re.search(r"\b(20\d\d)[–-](\d\d)\b", label)
    return years + [int(m[1][:2] + m[2])] if m else years


def year_ok(label, day):
    """False when the label names years and the date's year is not among them ("2022 Bosnian ... election" dated 2026)."""
    return not label_years(label) or int(day[:4]) in label_years(label)


def label_type(label):
    """The type an item's label names, for bare "public election" items and joint polling days."""
    if re.search(r"(?i)referendum|plebiscite", label):
        return "ref"
    if re.search(r"(?i)presidential", label):
        return "pres"
    if re.search(r"(?i)general|legislative|parliamentary|national assembly|house of representatives|federal election", label):
        return "leg"


def shown(day, precision):
    """A future date at the precision Wikidata gives it: "2027-04-18", "2027-04" or "2027"."""
    return day if precision >= 11 else day[:7] if precision == 10 else day[:4]


def is_future(day, precision):
    """True or False when the date is clearly after or not after today, None when the precision leaves it open."""
    cut = 10 if precision >= 11 else 7 if precision == 10 else 4
    now = TODAY.isoformat()[:cut]
    return True if day[:cut] > now else False if day[:cut] < now or cut == 10 else None


def kinds(body):
    """The types a calendar entry names: "President (1st round), Chamber of Deputies and Senate" -> {pres, leg}."""
    found = set()
    if re.search(r"(?i)referend|plebiscit", body):
        found.add("ref")
    if re.search(r"(?<!Vice )President(?! of the State)|Presidency", body):
        found.add("pres")
    rest = re.sub(r"(?i)senate|council of states|upper house|house of lords|national council of provinces|federation council|"
                  r"council of the republic|house of councillors|supreme leader|federal council|vice president", "", body)
    if re.search(r"(?i)parliament|house|assembly|congress|chamber|duma|knesset|kurultai|majlis|legislat|states|pleas|diet|"
                 r"yuan|sabha|cortes|sejm|seimas|saeima|storting|riksdag|bundestag|tynwald|keys|general|council|jirga|khural|"
                 r"fono|riigikogu|eduskunta|althing|folketing|oireachtas|dáil|sobranie|skupština|sabor", rest):
        found.add("leg")
    return found


def calendar(year, text):
    """[(country, [ISO dates], types, linked articles)] from one year's calendar wikitext. A line "* 8 February:"
    dates the "**" lines under it; "* 15 January: [[Elections in Uganda|Uganda]], [[...|President]]" is one entry."""
    out, days = [], []
    for line in text.splitlines():
        if line.startswith("=="):
            days = []  # a new month, or "Unknown date" and the references, where nothing is dated
            continue
        line = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|\{\{[^{}]*\}\}", "", line).replace("''", "")  # '' sets territories in italics
        m = re.match(r"\*\s*([^*\[:]*?):\s*(.*)", line)
        if m:
            days = [datetime.date(year, MONTHS.index(mon) + 1, int(d)).isoformat()
                    for a, b, mon in re.findall(r"(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?\s+(" + "|".join(MONTHS) + ")", m[1])
                    for d in (a, b) if d]
            line = "** " + m[2]
        m = re.match(r"\*\*\s*\[\[(?:[^\]|]*\|)?([^\]]+)\]\],?\s*(.*)", line)
        if m and days:
            body = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", r"\1", m[2])
            out.append((m[1].strip(), days, kinds(body), re.findall(r"\[\[([^\]|#]+)", m[2])))
    return out


def dts(cell):
    """The date in a {{dts|...}} template at its precision: "2 Jul 2026" -> "2026-07-02", "Jul 2031" -> "2031-07",
    "2031" -> "2031"; None when the cell has no date ("Next", n/a)."""
    m = re.search(r"\{\{dts\|([^}]*)\}\}", cell or "")
    if not m:
        return None
    parts = [p.strip() for p in m[1].split("|") if p.strip() and "=" not in p]
    parts = parts[0].split() if len(parts) == 1 else parts
    if all(p.isdigit() for p in parts):  # {{dts|2026|07|02}}
        return "-".join([parts[0]] + [f"{int(p):02d}" for p in parts[1:]])
    year = next(p for p in parts if p.isdigit() and len(p) == 4)
    day = next((int(p) for p in parts if p.isdigit() and len(p) <= 2), None)
    month = next((MONTHS.index(x) + 1 for p in parts for x in MONTHS if not p.isdigit() and p[:3].lower() == x[:3].lower()), None)
    return year + (f"-{month:02d}" if month else "") + (f"-{day:02d}" if month and day else "")


def next_table(text):
    """Country -> {"leg": (last, next), "pres": (last, next)} from the list of next general elections, whose rows are
    country, then term, last and next for the legislature and for the president ("colspan=3" when there is none)."""
    out = {}
    for block in re.split(r"\n\|-", text):
        flag = re.search(r"^\|\s*(?:'')?\{\{Flag\|([^}|]+)", block.strip("\n"), re.M)
        cells = [c for line in block.strip("\n").split("\n")[1:] if line.startswith("|") and not line.startswith("|}")
                 for c in ([None] * 3 if "colspan=3" in line else [line[1:]])]
        if flag and len(cells) >= 6:
            out[flag[1].strip()] = {"leg": (dts(cells[1]), dts(cells[2])), "pres": (dts(cells[4]), dts(cells[5]))}
    return out


def plain(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn").replace("-", " ")


# Self-checks on the helpers, from real labels and wikitext.
assert year_ok("2022 Bosnian general election", "2022-10-02") and not year_ok("2022 Bosnian general election", "2026-10-04")
assert label_years("2025–26 Republika Srpska election") == [2025, 2026] and year_ok("51st General Election", "2026-02-08")
assert label_type("2024 Puerto Rican general election") == "leg" and label_type("2024 Taiwanese presidential election") == "pres"
assert shown("2027-04-18", 11) == "2027-04-18" and shown("2029-01-01", 9) == "2029" and shown("2027-05-01", 10) == "2027-05"
assert is_future("2029-01-01", 9) and is_future(TODAY.isoformat(), 9) is None and is_future(TODAY.isoformat(), 11) is False
assert SKIP_LABEL.search("2023 Indian Rajya Sabha elections") and NEXT.match("next Indian general election")
assert not SKIP_LABEL.search("2023 Austrian National Council election") and not SKIP_LABEL.search("2024 United Kingdom general election")
assert kinds("President (1st round), Chamber of Deputies and Senate") == {"pres", "leg"} and kinds("Senate (series 2)") == set()
assert kinds("Council of the Republic") == set() and kinds("Vice President") == set() and kinds("Constitutional referendum") == {"ref"}
assert calendar(2026, "==January==\n* 11 January:\n** [[Elections in Benin|Benin]], [[2026 Beninese parliamentary election|Parliament]]"
                      "<ref>x</ref>\n* 15 January: [[Elections in Uganda|Uganda]], [[2026 Ugandan general election|President and Parliament]]"
                      "\n==Unknown date==\n** [[Elections in Chad|Chad]], [[x|Parliament]]") == [
    ("Benin", ["2026-01-11"], {"leg"}, ["2026 Beninese parliamentary election"]),
    ("Uganda", ["2026-01-15"], {"pres", "leg"}, ["2026 Ugandan general election"])]
assert calendar(2024, "* 19 April – 1 June: [[Elections in India|India]], [[2024 Indian general election|Lok Sabha]]")[0][1] == ["2024-04-19", "2024-06-01"]
assert dts("[[x|{{dts|2 Jul 2026}}]]") == "2026-07-02" and dts("{{dts|Jul 2031}}") == "2031-07" and dts("{{dts|2026|07|02}}") == "2026-07-02"
assert dts("{{dts|2031}}") == "2031" and dts("[[Next Yemeni presidential election|Next]]") is None and dts(None) is None
assert next_table("\n|-\n|{{Flag|Antigua and Barbuda}}\n|5\n|[[a|{{dts|30 Apr 2026}}]]\n|{{dts|May 2031}}\n| colspan=3 {{n/a}}\n|\n|x\n|-") == {
    "Antigua and Barbuda": {"leg": ("2026-04-30", "2031-05"), "pres": (None, None)}}
assert plain("Ismaïl Omar Guelleh") == "ismail omar guelleh" and plain("Sassou-Nguesso") == "sassou nguesso"


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"]
    isos = sorted({c["iso3"] for c in countries.values() if c.get("iso3")})
    sovereign = {c["iso3"] for c in countries.values() if c.get("sov")}

    classes = {t: closure(roots) for t, roots in ROOTS.items()}
    skip = closure(SKIP_ROOTS) | SKIP_CLASSES

    def types(d):
        if d["P31"] & skip or SKIP_LABEL.search(d["label"]):
            return set()
        found = {t for t, c in classes.items() if d["P31"] & c} or ({label_type(d["label"])} - {None} if PUBLIC in d["P31"] else set())
        # "2024 Taiwanese presidential election" also carries the general-election class of the joint polling day.
        return {label_type(d["label"])} if len(found) > 1 and "general" not in d["label"].lower() and label_type(d["label"]) in found else found

    # Every dated item whose jurisdiction is a country or territory with an ISO code, then its details.
    values = " ".join(f'"{ALIAS.get(i, i)}"' for i in isos)
    juris = {r["j"]: BACK.get(r["iso"], r["iso"]) for r in sparql(f"SELECT ?j ?iso WHERE {{ VALUES ?iso {{ {values} }} ?j wdt:P298 ?iso }}")}
    dates = {}
    for i in range(0, len(isos), 60):  # in parts: the whole answer runs past what the service sends in one go
        values = " ".join(f'"{ALIAS.get(x, x)}"' for x in isos[i:i + 60])
        dates.update(dated(f'VALUES ?iso {{ {values} }} ?j wdt:P298 ?iso . ?e wdt:P1001 ?j . FILTER EXISTS {{ ?e wdt:P585 ?any FILTER(?any >= "{FIRST}T00:00:00Z"^^xsd:dateTime) }}'))
    info = details(dates)
    items = {e: d for e, d in info.items() if types(d) and len(d["P1001"]) == 1 and d["P1001"] <= juris.keys()}
    # Constituency and round items are parts of the national item of the same type.
    items = {e: d for e, d in items.items() if not any(p in items and types(items[p]) >= types(d) for p in d["P361"])}
    later = {n for d in items.values() for n in d["P156"]} - info.keys()
    while later:  # successors the first pass did not reach (no date, or no jurisdiction), a few links deep
        info.update(details(later))
        for values in batched(later):
            dates.update(dated(f"VALUES ?e {{ {values} }}"))
        later = {n for e in later for n in info.get(e, {}).get("P156", ())} - info.keys()

    def last_day(e):
        return max((d for d, p in dates.get(e, ()) if p >= 11), default=None)

    def held(e):
        day = last_day(e)
        return bool(day) and day <= TODAY.isoformat() and year_ok(info[e]["label"], day) and not NEXT.match(info[e]["label"])

    def upcoming(e):
        """(sort key, shown date, item) for an item clearly ahead whose label agrees with its date, else None."""
        fut = min(((d, p) for d, p in dates.get(e, ()) if is_future(d, p)), default=None)
        return (fut[0], shown(*fut), e) if fut and year_ok(info[e]["label"], fut[0]) else None

    def ahead_of(e):
        """True for an item clearly not held yet: dated ahead, or undated and named for a later year or "next"."""
        if upcoming(e) or dates.get(e):
            return bool(upcoming(e))
        years = label_years(info[e]["label"])
        return min(years) > TODAY.year if years else bool(NEXT.match(info[e]["label"]))

    by_country = collections.defaultdict(lambda: collections.defaultdict(list))
    for e, d in items.items():
        for t in types(d):
            by_country[juris[next(iter(d["P1001"]))]][t].append(e)
    out, dropped = {}, collections.Counter()
    for iso, by_type in by_country.items():
        for t, es in by_type.items():
            past = sorted((last_day(e), e) for e in es if held(e))
            ahead = [upcoming(e) for e in es if upcoming(e) and not held(e)]
            entry = {}
            if past:
                e = past[-1][1]
                # Walk "followed by". A successor already held becomes the last election; one neither held nor clearly
                # ahead means the true last one may be missing. Successors of another type are ignored, and so are
                # yearless ones (the class "general election" given as a successor), but a bare "public election" is not.
                while True:
                    nxt = [n for n in info.get(e, {}).get("P156", ()) if n not in info or
                           (not types(info[n]) or t in types(info[n])) and (label_years(info[n]["label"]) or NEXT.match(info[n]["label"]))]
                    done = [n for n in nxt if n in info and held(n) and last_day(n) > last_day(e)
                            and not (info[n]["P31"] & skip or SKIP_LABEL.search(info[n]["label"]))]
                    if not done:
                        break
                    e = max(done, key=last_day)
                if any(n not in info or not ahead_of(n) for n in nxt):
                    dropped["successor neither held nor ahead"] += 1
                    continue
                ahead += [upcoming(n) for n in nxt if upcoming(n)]
                entry["last"] = {"d": last_day(e), "name": info[e]["label"], "q": e}
                if t == "pres" and len(info[e]["P991"]) == 1:
                    entry["last"]["win"] = next(iter(info[e]["P991"]))
            if ahead:
                key, when, e = min(ahead)
                if key > entry.get("last", {}).get("d", ""):
                    entry["next"] = {"d": when, "name": info[e]["label"], "q": e}
            if entry:
                out.setdefault(iso, {})[t] = entry

    # The checks against Wikipedia. Calendars: (iso, type) -> every date listed.
    lookup = {n.lower(): c["iso3"] for c in countries.values() if c.get("iso3") for n in [c["name"], *c.get("alt", [])]}
    lookup.update({k.lower(): v for k, v in WIKI_NAMES.items()})
    entries, cal_years, unknown = [], set(), set()
    for year in CAL_YEARS:
        try:
            entries += calendar(year, wiki(f"{year} national electoral calendar"))
            cal_years.add(year)
        except Exception as e:  # next year's page may not exist yet
            print("no calendar for", year, e)
    linked = pages({a.strip() for *_, links in entries for a in links}, "prop=info")
    cal = collections.defaultdict(set)
    for name, days, found, links in entries:
        iso = lookup.get(name.lower())
        if not iso:
            unknown.add(name)
        elif not links or any("missing" not in linked[a.strip()] for a in links):
            for t in found:
                cal[iso, t].update(days)
    table = {}
    for name, row in next_table(wiki(NEXT_LIST)).items():
        if lookup.get(name.lower()):
            table[lookup[name.lower()]] = row
        else:
            unknown.add(name)
    assert len(cal_years) >= 10 and len(cal) > 400 and len(table) >= 180, (cal_years, len(cal), len(table))
    assert table["FRA"]["pres"][0] == "2022-04-10" and table["USA"]["pres"][0] == "2024-11-05", (table["FRA"], table["USA"])

    def gap(a, b):
        return (datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days

    def check_last(iso, t, day):
        listed = cal[iso, t]
        if t in MAX_AGE and int(day[:4]) < TODAY.year - MAX_AGE[t]:
            return "older than a full term"
        if iso not in sovereign and int(day[:4]) < min(cal_years):
            return "territory, before the calendars"
        if any(day < x <= TODAY.isoformat() for x in listed):
            return "a later vote in the calendar"
        if int(day[:4]) in cal_years and day not in listed:
            return "date not in the calendar"
        if iso in table and t in table[iso]:
            first = table[iso][t][0]
            if not first or len(first) < 10 or not 0 <= gap(day, first) <= RUNOFF:
                return "not the list's last election"

    def check_next(iso, t, when):
        listed = cal[iso, t]
        if any(TODAY.isoformat() < x < when for x in listed if not x.startswith(when)):
            return "an earlier vote in the calendar"
        if int(when[:4]) in cal_years and not any(x.startswith(when) for x in listed):
            return "date not in the calendar"
        if iso in table and t in table[iso]:
            other = table[iso][t][1] or ""
            cut = min(len(when), len(other))
            if not other or when[:cut] != other[:cut]:
                return "not the list's next election"
        elif int(when[:4]) not in cal_years:
            return "nothing to check it against"

    for iso, rec in out.items():
        for t, entry in list(rec.items()):
            why = "last" in entry and check_last(iso, t, entry["last"]["d"])
            if why:
                dropped[why] += 1
                del rec[t]  # the next vote alone, beside no last one, would read as a first election
                continue
            why = "next" in entry and check_next(iso, t, entry["next"]["d"])
            if why:
                dropped["next: " + why] += 1
                del entry["next"]
            if not entry:
                del rec[t]
    out = {iso: rec for iso, rec in out.items() if rec}

    # Winners: Wikidata's one successful candidate, kept when the election's article names them in its introduction.
    won = [e["last"] for rec in out.values() for e in rec.values() if "win" in e.get("last", {})]
    names, articles = {}, {}
    for values in batched({w["win"] for w in won}):
        for r in sparql(f'SELECT ?w ?wLabel WHERE {{ VALUES ?w {{ {values} }} SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }} }}'):
            names[r["w"]] = r["wLabel"]
    for values in batched({w["q"] for w in won}):
        for r in sparql(f"SELECT ?e ?t WHERE {{ VALUES ?e {{ {values} }} ?a schema:about ?e ; schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?t }}"):
            articles[r["e"]] = r["t"]
    intro = pages(set(articles.values()), "prop=extracts&exintro=1&explaintext=1&exlimit=20")
    for w in won:
        name = names.get(w["win"], "")
        text = plain(intro.get(articles.get(w["q"]), {}).get("extract", ""))
        if name and not re.fullmatch(r"Q\d+", name) and plain(name).split()[-1] in text:
            w["win"] = name
        else:
            del w["win"]
            dropped["winner not confirmed"] += 1

    data = {"built": TODAY.isoformat(), "asOf": TODAY.isoformat(), "labels": LABELS,
            "sources": [{"name": "Wikidata", "url": "https://www.wikidata.org/wiki/Wikidata:Main_Page",
                         "licence": "CC0 1.0", "licenceUrl": "https://creativecommons.org/publicdomain/zero/1.0/",
                         "attribution": "Wikidata contributors, Wikidata (www.wikidata.org)", "asOf": TODAY.isoformat(),
                         "note": "Election items with the country as jurisdiction. A type is left out where Wikidata's items "
                                 "disagreed with Wikipedia's national electoral calendars or its list of next general "
                                 "elections, which were used only as a check. A past date is the final round or polling "
                                 "day; a next date is the first round, at the precision known. Presidential elections "
                                 "include presidents chosen by parliament or an electoral college."}],
            "countries": dict(sorted(out.items()))}

    # Self-checks: a changed source shape or a broken check shows up here.
    rows = [(iso, t, e) for iso, rec in out.items() for t, e in rec.items()]
    assert len(out) >= 150 and sum(t == "leg" and "last" in e for _, t, e in rows) >= 120, len(out)
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d", e["last"]["d"]) and e["last"]["d"] <= TODAY.isoformat() for *_, e in rows if "last" in e)
    assert all(re.fullmatch(r"\d{4}(-\d\d){0,2}", e["next"]["d"]) and e["next"]["d"] > TODAY.isoformat()[:len(e["next"]["d"])] for *_, e in rows if "next" in e)
    assert all(t == "pres" for _, t, e in rows if "win" in e.get("last", {})) and all(re.fullmatch(r"Q\d+", e[k]["q"]) for *_, e in rows for k in e)
    assert out["DEU"]["leg"]["last"]["d"] >= "2025-02-23" and out["IND"]["leg"]["last"]["d"] >= "2024-06-01"
    assert out["USA"]["pres"]["last"]["d"] >= "2024-11-05" and out["GBR"]["leg"]["last"]["d"] >= "2024-07-04"
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    PATH.write_bytes(text.encode("utf-8"))

    counts = {t: {k: sum(k in rec.get(t, {}) for rec in out.values()) for k in ("last", "next")} for t in LABELS}
    print(f"wrote {PATH} ({len(out)} countries, {len(text.encode('utf-8')) // 1024} KB; {counts}; "
          f"{sum('win' in e.get('last', {}) for *_, e in rows)} winners)")
    print("left out:", json.dumps(dict(dropped)))
    print("names in the Wikipedia pages without an ISO code:", "; ".join(sorted(unknown)))
    return data


if __name__ == "__main__":
    main()
