"""Film Guide genre index (2026-12-24).

For each genre term in genre-terms.json (Library of Congress-style labels), find the films three ways and
remember how each was found, so the app can offer Strict (category or tag) and Broad (also the description):
  c = in the genre's Wikipedia category (editors file films there, much like a library heading)
  t = tagged with the genre (or a sub-genre) on Wikidata
  d = the Wikipedia article's opening sentences call it that ("...is a 1937 American screwball comedy film")
Then one batch of details per film from Wikidata: title, year, critics' score, Bechdel test, first-billed actor.

Why: Wikidata tags alone are thin (13 screwball comedies 1930-45; the Wikipedia category has 100).

Run:  python3 -I genres.py            (every term)
      python3 -I genres.py screwball  (one term, for testing)
Out:  out/genres/index.json, out/genres/<key>.json
Only stdlib; one request at a time; identifies itself.
"""
import sys, json, time, re, datetime as dt, urllib.request, urllib.parse, pathlib

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "out" / "genres"
UA = {"User-Agent": "FilmGuide-genrebuilder/0.1 (+https://thefilmcompanion.com)"}
WP = "https://en.wikipedia.org/w/api.php?format=json&formatversion=2&"
WD = "https://www.wikidata.org/w/api.php?format=json&formatversion=2&"
CREDITS = ["Film details: Wikidata (CC0)", "Genre categories and descriptions: Wikipedia (CC BY-SA)",
           "Genre labels follow Library of Congress Genre/Form Terms"]
# Feature films and their usual kinds (animated, documentary, TV film, musical film…)
FILMISH = {"Q11424", "Q202866", "Q93204", "Q506240", "Q24869", "Q842256", "Q226730", "Q20650540", "Q17517379", "Q29168811"}
RT = "Q105584"
NOW = dt.datetime.now(dt.timezone.utc)


def get(url, data=None, tries=4):
    err = None
    for i in range(tries):
        time.sleep(0.7 + 5 * i)
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # rate limit or timeout: wait longer and try again
            err = e
    raise err


def sparql(q):
    data = urllib.parse.urlencode({"query": q, "format": "json"}).encode()
    return get("https://query.wikidata.org/sparql", data=data)["results"]["bindings"]


# ---------- finding the films ----------

def category_items(cat, phrase, depth=1):
    """Wikidata ids of the articles in a Wikipedia category (and matching subcategories one level down)."""
    items, subcats = set(), []
    cont = {}
    while True:
        j = get(WP + "action=query&generator=categorymembers&gcmlimit=500&gcmtype=page|subcat&prop=pageprops&ppprop=wikibase_item&gcmtitle="
                + urllib.parse.quote("Category:" + cat) + "".join(f"&{k}={urllib.parse.quote(str(v))}" for k, v in cont.items()))
        for p in j.get("query", {}).get("pages", []):
            if p.get("ns") == 14:
                subcats.append(p["title"][9:])
            elif p.get("ns") == 0 and p.get("pageprops", {}).get("wikibase_item"):
                items.add(p["pageprops"]["wikibase_item"])
        if "continue" not in j:
            break
        cont = {k: v for k, v in j["continue"].items()}
    if depth > 0:
        word = phrase.split()[0].lower()
        for sc in subcats:
            if word in sc.lower():
                items |= category_items(sc, phrase, depth - 1)
    return items


def tagged_items(qs):
    """Films tagged with the genre or any of its sub-genres on Wikidata."""
    vals = " ".join("wd:" + q for q in qs)
    rows = sparql(f"""SELECT DISTINCT ?item WHERE {{ VALUES ?g {{ {vals} }} ?sub wdt:P279* ?g. ?item wdt:P136 ?sub; wdt:P31 wd:Q11424. }} LIMIT 5000""")
    return {r["item"]["value"].rsplit("/", 1)[1] for r in rows}


def described_items(label, phrase, pages=10):
    """Articles whose opening sentences use the genre's name (search, then check the first two sentences)."""
    items, offset = set(), 0
    pat = re.compile(re.escape(phrase.lower()))
    for _ in range(pages):
        j = get(WP + "action=query&generator=search&gsrnamespace=0&gsrlimit=20&gsroffset=" + str(offset)
                + "&gsrsearch=" + urllib.parse.quote(f'"{label}" film')
                + "&prop=extracts|pageprops&ppprop=wikibase_item&exintro=1&explaintext=1&exsentences=2&exlimit=20")
        for p in j.get("query", {}).get("pages", []):
            text = (p.get("extract") or "").lower()
            q = p.get("pageprops", {}).get("wikibase_item")
            if q and pat.search(text) and re.search(r"\b(film|movie|picture)\b", text):
                items.add(q)
        if "continue" not in j:
            break
        offset = j["continue"].get("gsroffset", offset + 20)
    return items


# ---------- details for each film (shared across terms) ----------

DETAILS = {}
PASS = set()  # Wikidata ids meaning "passes the Bechdel test" (looked up in main)


def claim_values(claims, prop):
    out = []
    for c in claims.get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        out.append((v, c))
    return out


def fetch_details(ids):
    need = [q for q in ids if q not in DETAILS]
    for i in range(0, len(need), 50):
        chunk = need[i:i + 50]
        j = get(WD + "action=wbgetentities&props=labels|claims|sitelinks&languages=en&ids=" + "|".join(chunk))
        for q, e in j.get("entities", {}).items():
            cl = e.get("claims", {})
            kinds = {v.get("id") for v, _ in claim_values(cl, "P31") if isinstance(v, dict)}
            if not kinds & FILMISH:
                DETAILS[q] = None
                continue
            years = [int(v["time"][1:5]) for v, _ in claim_values(cl, "P577") if isinstance(v, dict) and v.get("time", "")[1:5].isdigit()]
            rt = None
            for v, c in claim_values(cl, "P444"):
                quals = c.get("qualifiers", {}).get("P447", [])
                if any(qq.get("datavalue", {}).get("value", {}).get("id") == RT for qq in quals) and isinstance(v, str) and v.endswith("%"):
                    rt = int(v[:-1]) if v[:-1].isdigit() else rt
            bech = None
            for v, c in claim_values(cl, "P5021"):
                if isinstance(v, dict) and v.get("id") == "Q4165246":
                    out = [qq.get("datavalue", {}).get("value", {}).get("id") for qq in c.get("qualifiers", {}).get("P9259", [])]
                    bech = 1 if any(o in PASS for o in out) else 0 if out else None
            cast = [v.get("id") for v, _ in claim_values(cl, "P161") if isinstance(v, dict)]
            sl = e.get("sitelinks", {})
            DETAILS[q] = {
                "title": e.get("labels", {}).get("en", {}).get("value"),
                "year": min(years) if years else None,
                "rt": rt, "bech": bech, "lead": cast[:2],
                "article": sl.get("enwiki", {}).get("title"), "links": len(sl),
            }


SEX = {}


def fetch_sex(ids):
    need = [q for q in set(ids) if q and q not in SEX]
    for i in range(0, len(need), 300):
        chunk = need[i:i + 300]
        rows = sparql("SELECT ?p ?s WHERE { VALUES ?p { " + " ".join("wd:" + q for q in chunk) + " } ?p wdt:P21 ?s }")
        for r in rows:
            SEX[r["p"]["value"].rsplit("/", 1)[1]] = r["s"]["value"].rsplit("/", 1)[1]
        for q in chunk:
            SEX.setdefault(q, None)


def check_bechdel_ids():
    """The Bechdel outcome items ("passes", "fails") are looked up once by label, so a renamed id can't silently break it."""
    rows = sparql('SELECT ?o ?l WHERE { ?f p:P5021 ?st. ?st ps:P5021 wd:Q4165246; pq:P9259 ?o. ?o rdfs:label ?l FILTER(LANG(?l)="en") } LIMIT 400')
    return {r["o"]["value"].rsplit("/", 1)[1]: r["l"]["value"] for r in rows}


# ---------- build ----------

def build_term(t):
    found = {}
    def add(ids, how):
        for q in ids:
            found.setdefault(q, set()).add(how)
    for cat in t.get("cats", []):
        try:
            add(category_items(cat, t["phrase"]), "c")
        except Exception as e:
            print("  category failed:", cat, e)
    try:
        add(tagged_items(t["q"]), "t")
    except Exception as e:
        print("  tags failed:", e)
    try:
        add(described_items(t["label"], t["phrase"]), "d")
    except Exception as e:
        print("  descriptions failed:", e)
    fetch_details(list(found))
    films = [(q, DETAILS[q], "".join(sorted(h))) for q, h in found.items() if DETAILS.get(q) and DETAILS[q]["title"] and DETAILS[q]["article"]]
    fetch_sex([p for _, d, _ in films for p in d["lead"]])
    rows = []
    for q, d, how in films:
        # A woman among the first two billed: 1 = billed first, 2 = billed second, 0 = neither, None = no cast listed
        sexes = [SEX.get(p) for p in d["lead"]]
        wlead = None if not sexes else 1 if sexes[0] == "Q6581072" else 2 if len(sexes) > 1 and sexes[1] == "Q6581072" else 0
        rows.append([q, d["title"], d["year"], d["rt"], how, d["bech"], wlead, d["article"], d["links"]])
    rows.sort(key=lambda r: (-r[8], r[1]))
    return rows


def main():
    terms = json.loads((HERE / "genre-terms.json").read_text())["terms"]
    only = sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    outcomes = check_bechdel_ids()
    PASS.update(q for q, l in outcomes.items() if l.lower().startswith("pass"))
    print("Bechdel outcomes:", outcomes)
    index = []
    for t in terms:
        if only and t["key"] not in only:
            continue
        print("•", t["label"])
        rows = build_term(t)
        print(f"  {len(rows)} films ({sum('c' in r[4] for r in rows)} category, {sum('t' in r[4] for r in rows)} tag, {sum(r[4] == 'd' for r in rows)} description only)")
        (OUT / f"{t['key']}.json").write_text(json.dumps({
            "v": 1, "key": t["key"], "label": t["label"], "built": NOW.strftime("%Y-%m-%d"), "credits": CREDITS,
            "fields": ["wikidata", "title", "year", "critics", "how", "bechdel", "womanBilled", "article", "sitelinks"],
            "films": rows}, ensure_ascii=False, separators=(",", ":")))
        index.append({k: t[k] for k in ("key", "label", "lcgft", "words")} | {"count": len(rows)})
    if not only:
        (OUT / "index.json").write_text(json.dumps({"v": 1, "built": NOW.strftime("%Y-%m-%d"), "credits": CREDITS, "terms": index}, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
