"""Build data/treaties.json: where each state stands on eight multilateral treaties (party, signatory only, withdrawn
or not party) with the date it ratified or acceded, signed, or left.

Source, with its terms as read on 1 December 2026: the parties tables of English Wikipedia articles, CC BY-SA 4.0
(https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use; credit by a link to each article). Each article is read at
a fixed revision, recorded in the file, so a rerun gives the same result; to take in later changes, read the newer
revision against the depositary's status page and raise its id in TREATIES. The figures in data/treaties.json are
adapted from those tables and stay under CC BY-SA 4.0.
Not used as input: the UN Treaty Collection and the ICC, whose terms rule out compiling and republishing their lists
(they were read by hand to check the tables), and Wikidata, which on 1 December 2026 held parties for none of these
treaties (35 signatories of the Paris Agreement only). Left out: the 1951 Refugee Convention and its 1967 Protocol,
since no Wikipedia article tabulates their parties and UNHCR's list turns scripts away.
NPT, TPNW and CTBT status is in data/security.json and is not repeated here.

Standard library only. Run after build_data.py:  python scripts/build_treaties.py [cache_dir]
With a cache folder (keep it outside the repository) a rerun reads the downloads from disk.
"""
import datetime
import hashlib
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "treaties.json"
CACHE = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
UA = {"User-Agent": "Borderline-Interesting-research-map/1.0 (static site build script)"}
API = "https://en.wikipedia.org/w/api.php?"
TODAY = datetime.date.today()

# id -> (name, article, revision, {table number in the article: {column: field}}).
# Fields: "sig" signed, "dep" ratification or accession deposited, "out" withdrawal takes effect, "back" withdrawal rescinded.
TREATIES = {
    "icc": ("Rome Statute of the International Criminal Court", "States parties to the Rome Statute", 1388401236,
            {0: {1: "sig", 2: "dep"}, 3: {1: "sig", 2: "dep", 5: "out", 6: "back"}, 6: {1: "sig"}}),
    "paris": ("Paris Agreement", "List of parties to the Paris Agreement", 1362298540,
              {0: {2: "sig", 3: "dep"}, 2: {2: "sig", 3: "dep", 6: "out"}, 3: {2: "sig"}}),
    "unclos": ("United Nations Convention on the Law of the Sea",
               "List of parties to the United Nations Convention on the Law of the Sea", 1355853124,
               {0: {1: "sig", 2: "dep"}, 1: {1: "sig"}}),
    "mines": ("Anti-Personnel Mine Ban Convention (Ottawa Treaty)", "List of parties to the Ottawa Treaty", 1384963170,
              {0: {1: "sig", 2: "dep"}, 1: {1: "sig", 2: "dep", 4: "out"}}),
    "cluster": ("Convention on Cluster Munitions", "Convention on Cluster Munitions", 1387097487,
                {0: {1: "sig", 2: "dep"}, 1: {1: "sig"}, 2: {1: "sig", 2: "dep", 5: "out"}}),
    "att": ("Arms Trade Treaty", "Arms Trade Treaty", 1386255579, {0: {1: "sig", 2: "dep"}, 1: {1: "sig"}}),
    "genocide": ("Convention on the Prevention and Punishment of the Crime of Genocide",
                 "List of parties to the Genocide Convention", 1387687669, {0: {1: "sig", 2: "dep"}, 2: {1: "sig"}}),
    "torture": ("Convention against Torture", "United Nations Convention Against Torture", 1384960107,
                {0: {1: "sig", 2: "dep"}}),
}

# Facts confirmed by hand on the depositary's status page (UN Treaty Collection, read 1 December 2026) where the
# article's table is silent, behind or wrong: treaty -> ISO3 -> fields merged into the parsed record. Every row of
# every table was compared with the depositary's list; these are all the differences found.
OVERRIDES = {
    "icc": {
        "USA": {"unsigned": "2002-05-06"},  # notified the Secretary-General it does not intend to become a party
        "ISR": {"unsigned": "2002-08-28"},  # same notice
        "SDN": {"unsigned": "2008-08-26"},  # same notice
        "RUS": {"unsigned": "2016-11-30"},  # same notice
    },
    "mines": {
        "KWT": {"d": "2007-07-30"},  # the depositary's date; the article's is off
        "MHL": {"d": "2025-03-12"},  # the depositary's date; the article's is off
        "SSD": {"d": "2011-11-11"},  # the article gives independence day; the succession was notified on this date
    },
    "cluster": {
        "AFG": {"d": "2011-09-08"}, "COK": {"d": "2011-08-23"}, "SWZ": {"d": "2011-09-13"},  # the depositary's date; the article's is off
        "GMB": {"d": "2018-12-11"}, "LSO": {"d": "2010-05-28"}, "MLI": {"d": "2010-06-30"},  # the depositary's date; the article's is off
        "MKD": {"d": "2009-10-08"}, "SVK": {"d": "2015-07-24"},  # the depositary's date; the article's is off
    },
    "att": {
        "USA": {"unsigned": "2019-07-18"},  # notified the Secretary-General it does not intend to become a party
        "ECU": {"s": "party", "d": "2026-02-25"},  # acceded; not yet in the article
        "VUT": {"s": "party", "d": "2025-09-05"},  # ratified; the article still lists it as a signatory
        "CHN": {"d": "2020-07-06"}, "DOM": {"d": "2014-08-07"}, "GRC": {"d": "2016-02-29"},  # the depositary's date; the article's is off
        "HND": {"d": "2017-03-01"}, "MRT": {"d": "2015-09-23"}, "NZL": {"d": "2014-09-02"},  # the depositary's date; the article's is off
        "NER": {"d": "2015-07-24"}, "MKD": {"d": "2014-03-06"}, "PSE": {"d": "2017-12-29"},  # the depositary's date; the article's is off
    },
    "genocide": {
        "MWI": {"s": "party", "d": "2017-07-14"},  # acceded; missing from the article
        "TKM": {"s": "party", "d": "2018-12-26"},  # acceded; missing from the article
        "LBR": {"d": "1950-06-20"},  # the depositary's date; the article's is off
        "YEM": {"d": "1989-04-06"},  # the article gives the former South Yemen's accession of 1987
    },
    "torture": {
        "HTI": {"s": "signed", "d": "2013-08-16"},  # signed; missing from the article
        "DEU": {"d": "1990-10-01"},  # the article gives the former East Germany's ratification of 1987
        "CZE": {"d": "1993-02-22"}, "SVK": {"d": "1993-05-28"},  # succession; the article gives Czechoslovakia's 1988 date
        "SRB": {"d": "2001-03-12"},  # succession; the article gives Yugoslavia's 1991 date
        "FJI": {"d": "2016-03-14"}, "ITA": {"d": "1989-01-12"}, "PAK": {"d": "2010-06-23"},  # the depositary's date; the article's is off
    },
}

# Names in the tables that differ from data/countries.json's names and alternatives.
NAMES = {"Gambia, The": "GMB", "Bahamas, The": "BHS", "Republic of the Congo": "COG", "Congo": "COG",
         "Democratic Republic of the Congo": "COD", "Ivory Coast": "CIV", "Côte d'Ivoire": "CIV", "Holy See": "VAT",
         "Vatican City": "VAT", "State of Palestine": "PSE", "Palestine": "PSE", "Federated States of Micronesia": "FSM",
         "Micronesia": "FSM", "East Timor": "TLS", "Timor-Leste": "TLS", "Cape Verde": "CPV", "Eswatini": "SWZ",
         "Swaziland": "SWZ", "North Korea": "PRK", "South Korea": "KOR", "Czech Republic": "CZE", "Turkey": "TUR",
         "Türkiye": "TUR", "Sao Tome and Principe": "STP", "São Tomé and Príncipe": "STP", "North Macedonia": "MKD",
         "Myanmar": "MMR", "Laos": "LAO", "Brunei": "BRN", "Russia": "RUS", "Syria": "SYR", "Iran": "IRN",
         "Moldova": "MDA", "Tanzania": "TZA", "Vietnam": "VNM", "Bolivia": "BOL", "Venezuela": "VEN",
         "United States": "USA", "United Kingdom": "GBR", "Netherlands": "NLD", "Kingdom of the Netherlands": "NLD",
         "Nauru": "NRU", "Naoero": "NRU", "China": "CHN", "People's Republic of China": "CHN", "Cabo Verde": "CPV",
         "Congo, Democratic Republic of the": "COD", "Congo, Republic of the": "COG", "Korea, South": "KOR",
         "St. Kitts and Nevis": "KNA", "St. Lucia": "LCA", "St. Vincent and the Grenadines": "VCT"}
NOT_STATES = {"European Union", "Tuvalu"}  # the EU is a party in its own right; Tuvalu is too small for the map
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def fetch(url, tries=4):
    """JSON at url, from the cache folder when one was given. Wikipedia turns away fast clients, so go slowly."""
    f = CACHE and CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")
    if f and f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    for i in range(tries):
        try:
            time.sleep(2)
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
                body = r.read().decode("utf-8")
            break
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(10 * (i + 1))
    if f:
        f.write_text(body, encoding="utf-8")
    return json.loads(body)


def drop_templates(s, names):
    """s without the named templates, nested ones included (footnotes hold templates of their own)."""
    out, i = [], 0
    pat = re.compile(r"\{\{\s*(?:%s)\s*[|}]" % "|".join(names), re.I)
    while (m := pat.search(s, i)):
        out.append(s[i:m.start()])
        depth, j = 0, m.start()
        while j < len(s):
            if s.startswith("{{", j):
                depth, j = depth + 1, j + 2
            elif s.startswith("}}", j):
                depth, j = depth - 1, j + 2
                if depth == 0:
                    break
            else:
                j += 1
        i = j
    return "".join(out) + s[i:]


def clean(cell):
    cell = re.sub(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", "", cell, flags=re.S)
    return drop_templates(cell, ["efn", "refn", "ref label", "note", "dagger", "cn", "citation needed"])


def split_top(s, sep):
    """s split on sep where it is outside {{templates}} and [[links]]."""
    parts, depth, cur, i = [], 0, "", 0
    while i < len(s):
        two = s[i:i + 2]
        if two in ("{{", "[["):
            depth, cur, i = depth + 1, cur + two, i + 2
        elif two in ("}}", "]]"):
            depth, cur, i = depth - 1, cur + two, i + 2
        elif depth == 0 and s.startswith(sep, i):
            parts.append(cur)
            cur, i = "", i + len(sep)
        else:
            cur, i = cur + s[i], i + 1
    return parts + [cur]


def tables(text):
    """Each wikitable's rows, a row being its list of cell texts (attributes removed)."""
    out = []
    for body in re.findall(r"^\{\|.*?$(.*?)^\|\}", text, re.S | re.M):
        rows = []
        for raw in re.split(r"^\|-.*$", body, flags=re.M):
            cells, data = [], False
            for line in raw.split("\n"):
                if line and line[0] in "|!" and not line.startswith("|+"):
                    data = data or line[0] == "|"
                    for c in split_top(line[1:], "||" if line[0] == "|" else "!!"):
                        bits = split_top(c, "|")  # 'style="..." | text': keep the text
                        cells.append(bits[-1] if len(bits) > 1 and "=" in bits[0] and "{{" not in bits[0] else c)
                elif cells:
                    cells[-1] += "\n" + line
            if cells and data:  # a row of "!" cells only is a heading
                rows.append([clean(c).strip() for c in cells])
        out.append(rows)
    return out


def dates(cell):
    """The ISO dates in a cell, in order: {{dts}} in its forms, {{SortKey|yyyy-mm-dd|...}} and plain '9 May 1994'."""
    found = []

    def dts(m):
        args = [a.strip() for a in m.group(1).split("|") if "=" not in a and a.strip()]
        if len(args) == 1:
            found.append(parse_text(args[0]))
        else:
            y, mo, d = args[:3]
            mo = int(mo) if mo.isdigit() else MONTHS[mo[:3].lower()]
            found.append(datetime.date(int(y), mo, int(d)))
        return " "

    cell = re.sub(r"\{\{\s*dtsi?\s*\|([^{}]*)\}\}", dts, cell, flags=re.I)
    cell = re.sub(r"\{\{\s*sort(?:key)?\s*\|\s*(\d{4}-\d\d-\d\d)\s*\|[^{}]*\}\}",
                  lambda m: found.append(datetime.date.fromisoformat(m.group(1))) or " ", cell, flags=re.I)
    for m in re.finditer(r"\b(\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{4})\b", cell):
        found.append(parse_text(m.group(1)))
    return [d.isoformat() for d in found if d]


def parse_text(s):
    if re.fullmatch(r"\d{4}-\d\d-\d\d", s):
        return datetime.date.fromisoformat(s)
    d, mo, y = s.split()
    return datetime.date(int(y), MONTHS[mo[:3].lower()], int(d))


def state_name(cell):
    m = (re.search(r"\{\{\s*flag(?:country|u|icon)?\s*\|\s*([^|}]+)", cell, re.I)
         or re.search(r"\{\{([A-Z]{3})-UN\}\}", cell) or re.search(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", cell))
    return m.group(1).strip() if m else re.sub(r"[{}\[\]*]", "", cell).strip()


def record(fields, cols):
    """One state's status from its row. A withdrawal counts once it has taken effect and was not rescinded."""
    got = {f: (dates(fields[i]) or [None])[-1] for i, f in cols.items() if i < len(fields)}  # last date: rejoined
    if got.get("dep"):
        if got.get("out") and not got.get("back"):
            if got["out"] <= TODAY.isoformat():
                return {"s": "withdrawn", "d": got["out"], "joined": got["dep"]}
            return {"s": "party", "d": got["dep"], "leaving": got["out"]}
        return {"s": "party", "d": got["dep"]}
    if got.get("sig"):
        return {"s": "signed", "d": got["sig"]}
    return None


# Self-checks on the parsers, from real table cells.
assert dates("{{Dts|10 February 2003}}") == ["2003-02-10"] and dates("{{dts |1998|Sep|8}}") == ["1998-09-08"]
assert dates("{{dts|format=dmy|2020|7|29}}") == ["2020-07-29"] and dates("{{dts|1956|Mar|22|format=dmy}}") == ["1956-03-22"]
assert dates("{{SortKey|2008-12-03|3 December 2008}}") == ["2008-12-03"] and dates("11 May 1994 a") == ["1994-05-11"]
assert dates("{{Dts|3 September 2016}}<br/>{{Dts|20 January 2021}}") == ["2016-09-03", "2021-01-20"] and dates("—") == []
assert clean("{{Flag|Israel}}*{{Efn|group=upper-alpha|Signature withdrawn on {{Dts|28 August 2002}}.<ref name=x/>}}") == "{{Flag|Israel}}*"
assert state_name("{{Sort|Sao Tome and Principe|{{Flag|São Tomé and Príncipe}}}}") == "São Tomé and Príncipe"
assert state_name("{{AFG-UN}}") == "AFG" and state_name("{{flagcountry|Afghanistan|2013}}") == "Afghanistan"
assert tables('{|class="wikitable"\n! A\n|-\n|style="text-align:left" |{{Flag|Chad}}\n|x || {{dts|2001|Jan|2}}\n|}') == [[["{{Flag|Chad}}", "x", "{{dts|2001|Jan|2}}"]]]
assert record(["", "", "{{Dts|1 May 2003}}", "", "", "{{Dtsi|18 June 2099}}", "—"], {2: "dep", 5: "out", 6: "back"}) == {"s": "party", "d": "2003-05-01", "leaving": "2099-06-18"}
assert record(["", "{{Dts|1 May 2003}}", "{{Dts|1 May 2010}}", "{{Dts|1 May 2011}}"], {1: "dep", 2: "out", 3: "back"})["s"] == "party"
assert record(["", "{{Dts|1 May 2003}}", "{{Dts|1 May 2010}}"], {1: "dep", 2: "out"}) == {"s": "withdrawn", "d": "2010-05-01", "joined": "2003-05-01"}


def main():
    if CACHE:
        assert ROOT != CACHE and ROOT not in CACHE.parents, "keep the cache outside the repository"
        CACHE.mkdir(parents=True, exist_ok=True)
    countries = json.loads((ROOT / "data" / "countries.json").read_text(encoding="utf-8"))["countries"].values()
    iso_of = {n: c["iso3"] for c in countries if c.get("iso3") for n in [c["name"], *c.get("alt", [])]}
    iso_of.update(NAMES)
    states = {c["iso3"] for c in countries if c.get("status") in ("un", "observer")}
    isos = {c["iso3"] for c in countries if c.get("iso3")}

    revs = "|".join(str(t[2]) for t in TREATIES.values())
    meta = fetch(API + urllib.parse.urlencode({"action": "query", "revids": revs, "prop": "revisions",
                                               "rvprop": "ids|timestamp", "format": "json", "formatversion": 2}))
    stamp = {p["revisions"][0]["revid"]: p["revisions"][0]["timestamp"][:10] for p in meta["query"]["pages"]}

    status, unknown = {}, set()
    for key, (_, article, rev, spec) in TREATIES.items():
        text = fetch(API + urllib.parse.urlencode({"action": "parse", "oldid": rev, "prop": "wikitext",
                                                   "format": "json", "formatversion": 2}))["parse"]["wikitext"]
        found = tables(text)
        for n, cols in spec.items():
            for row in found[n]:
                name = state_name(row[0])
                iso = name if name in isos else iso_of.get(name)
                if not iso:
                    if name not in NOT_STATES:
                        unknown.add(name)
                    continue
                rec = record(row, cols)
                if rec:  # tables later in the article (withdrawals, signatories) refine the parties table
                    prev = status.setdefault(key, {}).get(iso)
                    if not (prev and prev["s"] == "party" and rec["s"] == "signed"):
                        status[key][iso] = rec
        for iso, extra in OVERRIDES.get(key, {}).items():
            status[key].setdefault(iso, {}).update(extra)
    assert not unknown, f"names to add to NAMES: {sorted(unknown)}"

    # Every UN member and observer gets a status for each treaty; places outside that set appear only where a table
    # names them (the Cook Islands and Niue join treaties in their own right).
    out = {}
    for iso in sorted(states | {i for t in status.values() for i in t}):
        out[iso] = {key: status[key].get(iso, {"s": "no"}) for key in TREATIES}

    count = lambda key, s="party": sum(r[key]["s"] == s for r in out.values())
    treaties = [{"id": key, "name": name, "article": article, "revision": rev, "asOf": stamp[rev],
                 "parties": count(key), "signedOnly": count(key, "signed"), "withdrawn": count(key, "withdrawn")}
                for key, (name, article, rev, _) in TREATIES.items()]
    data = {
        "built": TODAY.isoformat(),
        "treaties": treaties,
        "sources": [{
            "name": "Wikipedia: lists of states parties",
            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(TREATIES["icc"][1].replace(" ", "_")),
            "licence": "CC BY-SA 4.0", "licenceUrl": "https://creativecommons.org/licenses/by-sa/4.0/",
            "attribution": "Wikipedia contributors: " + "; ".join(f"\"{t['article']}\" (revision {t['revision']}, "
                                                                  f"https://en.wikipedia.org/w/index.php?oldid={t['revision']})"
                                                                  for t in treaties),
            "asOf": max(stamp.values()),
            "note": "Each treaty's date is that of the article revision read. The dates are those on which a state "
                    "deposited its ratification or accession, signed, or saw its withdrawal take effect; parties "
                    "include states that succeeded to a treaty. Checked against the depositary's status pages "
                    "(UN Treaty Collection). Adapted from the articles' tables and shared under CC BY-SA 4.0.",
        }],
        "countries": out,
    }

    # Self-checks against the depositary's figures and recent changes, read by hand on 1 December 2026.
    st = lambda key, iso: out[iso][key]["s"]
    assert out["FRA"]["icc"] == {"s": "party", "d": "2000-06-09"} and st("icc", "UKR") == "party"
    assert out["PHL"]["icc"] == {"s": "withdrawn", "d": "2019-03-17", "joined": "2011-08-30"} and st("icc", "BDI") == "withdrawn"
    assert out["HUN"]["icc"]["s"] == "party" and "leaving" not in out["HUN"]["icc"]  # withdrawal rescinded in May 2026
    assert all("leaving" in out[i]["icc"] for i in ("NER", "BFA", "MLI", "VEN", "TCD", "NRU", "TJK"))
    assert out["USA"]["icc"]["s"] == "signed" and out["USA"]["icc"]["unsigned"] and st("icc", "CHN") == st("icc", "IND") == "no"
    assert out["USA"]["paris"] == {"s": "withdrawn", "d": "2026-01-27", "joined": "2021-01-20"}
    assert st("paris", "IRN") == "signed" and st("unclos", "USA") == "no" and st("unclos", "CHN") == "party"
    assert all(out[i]["mines"]["s"] == "withdrawn" for i in ("EST", "LVA", "LTU", "FIN", "POL")) and st("mines", "UKR") == "party"
    assert out["LTU"]["cluster"]["s"] == "withdrawn" and st("cluster", "USA") == "no"
    assert out["USA"]["att"]["unsigned"] and st("genocide", "DOM") == "signed" and st("torture", "IND") == "signed"
    assert 120 <= count("icc") <= 126 and 192 <= count("paris") <= 194 and 165 <= count("unclos") <= 170
    assert 155 <= count("mines") <= 165 and 105 <= count("cluster") <= 115 and 110 <= count("att") <= 120
    assert 150 <= count("genocide") <= 155 and 170 <= count("torture") <= 176
    assert out["ECU"]["att"]["s"] == "party" and out["MWI"]["genocide"]["s"] == "party" and out["DEU"]["torture"]["d"] == "1990-10-01"
    assert all(r["s"] in ("party", "signed", "withdrawn", "no") and (r["s"] == "no") != ("d" in r) for c in out.values() for r in c.values())
    assert all(r["d"] <= TODAY.isoformat() for c in out.values() for r in c.values() if "d" in r)

    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    PATH.write_bytes(text.encode("utf-8"))
    print(f"wrote {PATH} ({len(out)} states; {PATH.stat().st_size // 1024} KB)")
    for t in treaties:
        print(f"  {t['id']}: {t['parties']} parties, {t['signedOnly']} signed only, {t['withdrawn']} withdrawn (as of {t['asOf']})")


if __name__ == "__main__":
    main()
