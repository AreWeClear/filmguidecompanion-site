"""Film Guide city files (first version, 2026-12-02).

What's in theaters nationally (Wikidata US release dates) plus the cinemas near each city
(OpenStreetMap, via Overpass). No showtimes: there is no free source (see
ThingsWeWatch docs/CONNECT-THINGS-WE-SEE.md). Things We See and Live Guide read these files;
the phone downloads one file and sends nothing about the person.

Run:  python3 -I build.py            (every city in cities/, plus out/cities.json)
      python3 -I build.py providence (one city, plus the index)
Out:  out/<city>.json, out/cities.json
Only stdlib. Polite: one request at a time, identifies itself.
"""
import sys, json, math, time, datetime as dt, urllib.request, urllib.parse, pathlib

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "out"
SITE = "https://thefilmcompanion.com/film/"
UA = {"User-Agent": "FilmGuide-citybuilder/0.1 (+https://thefilmcompanion.com)"}
CREDITS = ["Film details: Wikidata (CC0)", "Theaters: © OpenStreetMap contributors (ODbL)",
           "Summaries: Wikipedia (CC BY-SA)"]
NOW = dt.datetime.now(dt.timezone.utc)


def get(url, data=None, tries=3):
    for i in range(tries):
        time.sleep(1.0 + 4 * i)
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # rate limit or timeout: wait and try again
            err = e
    raise err


def sparql(q):
    url = "https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q)
    return get(url)["results"]["bindings"]


def day(offset):
    return (NOW + dt.timedelta(days=offset)).strftime("%Y-%m-%dT00:00:00Z")


# ---------- films (national, built once for all cities) ----------

FILM_Q = """SELECT ?item ?a (MIN(?d) AS ?date) (SAMPLE(?l) AS ?links) (SAMPLE(?imdb0) AS ?imdb)
  (SAMPLE(?mpaL) AS ?mpa) (SAMPLE(?m0) AS ?minutes) (SAMPLE(?sc0) AS ?rt)
  (GROUP_CONCAT(DISTINCT ?gL; separator="|") AS ?genres) (SAMPLE(?lbl) AS ?title) WHERE {
  ?item wdt:P31 wd:Q11424; p:P577 ?st; wikibase:sitelinks ?l. ?st ps:P577 ?d; pq:P291 wd:Q30.
  FILTER(?d >= "%s"^^xsd:dateTime && ?d <= "%s"^^xsd:dateTime) FILTER(?l >= 6)
  ?a schema:about ?item; schema:isPartOf <https://en.wikipedia.org/>.
  ?item rdfs:label ?lbl. FILTER(LANG(?lbl) = "en")
  OPTIONAL { ?item wdt:P345 ?imdb0 }
  OPTIONAL { ?item wdt:P1657 ?mpaI. ?mpaI rdfs:label ?mpaL. FILTER(LANG(?mpaL) = "en") }
  OPTIONAL { ?item wdt:P2047 ?m0 }
  OPTIONAL { ?item p:P444 ?rs. ?rs ps:P444 ?sc0; pq:P447 wd:Q105584. }
  OPTIONAL { ?item wdt:P136 ?g. ?g rdfs:label ?gL. FILTER(LANG(?gL) = "en") }
} GROUP BY ?item ?a ORDER BY %s LIMIT 40"""


def clean_genre(g):
    g = g.replace(" film", "").replace(" movie", "").strip()
    return g[:1].upper() + g[1:]


def films():
    rows = [("now", r) for r in sparql(FILM_Q % (day(-42), day(0), "DESC(?links)"))]
    rows += [("soon", r) for r in sparql(FILM_Q % (day(1), day(60), "ASC(?date)"))]
    out, seen = [], set()
    for status, r in rows:
        q = r["item"]["value"].rsplit("/", 1)[-1]
        if q in seen:
            continue
        seen.add(q)
        v = lambda k: r.get(k, {}).get("value")
        article = urllib.parse.unquote(v("a").split("/wiki/", 1)[1])
        mpa = (v("mpa") or "").replace("MPA rating ", "").replace("Motion Picture Association film rating ", "") or None
        minutes = v("minutes")
        rt = v("rt")
        genres = [clean_genre(g) for g in (v("genres") or "").split("|") if g][:3]
        out.append({
            "id": q, "title": v("title"), "year": int(v("date")[:4]), "status": status,
            "opened": v("date")[:10],
            "minutes": int(float(minutes)) if minutes else None,
            "mpa": mpa if mpa and len(mpa) <= 6 else None,
            "genres": genres, "rt": rt if rt and rt.endswith("%") else None, "imdb": v("imdb"),
            "article": article, "about": None,
            "open": "thingswewatch://film?q=" + q,
        })
    add_about(out)
    return out


def add_about(fs):
    """First sentence of each Wikipedia intro, 20 titles per call."""
    for i in range(0, len(fs), 20):
        batch = fs[i:i + 20]
        titles = "|".join(f["article"].replace("_", " ") for f in batch)
        url = ("https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&prop=extracts"
               "&exintro=1&explaintext=1&exsentences=1&exlimit=20&redirects=1&titles=" + urllib.parse.quote(titles))
        try:
            j = get(url)
        except Exception:
            continue
        alias = {n["to"]: n["from"] for n in j["query"].get("normalized", []) + j["query"].get("redirects", [])}
        text = {}
        for p in j["query"].get("pages", []):
            t = p["title"]
            while t in alias:
                t = alias[t]
            text[t] = (p.get("extract") or "").strip() or None
        for f in batch:
            f["about"] = text.get(f["article"].replace("_", " "))


# ---------- theaters (per city) ----------

def miles(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def theaters(c):
    q = '[out:json][timeout:90];nwr["amenity"="cinema"](around:%d,%f,%f);out center tags;' % (
        c.get("radius_km", 25) * 1000, c["lat"], c["lon"])
    j = get("https://overpass-api.de/api/interpreter", data=urllib.parse.urlencode({"data": q}).encode())
    out = []
    for e in j["elements"]:
        t = e.get("tags", {})
        name = t.get("name")
        if not name:
            continue
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        if lat is None:
            continue
        osm = e["type"][0] + str(e["id"])
        street = " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x)
        address = ", ".join(x for x in (street, t.get("addr:city")) if x) or None
        blob = (name + " " + t.get("cinema:3D", "") + " " + t.get("screen", "")).upper()
        formats = [f for f in ("IMAX", "DOLBY", "4DX", "SCREENX") if f in blob]
        out.append({
            "id": "osm-" + osm, "name": name, "address": address,
            "lat": round(lat, 5), "lon": round(lon, 5), "tz": c["tz"],
            "miles": round(miles(c["lat"], c["lon"], lat, lon), 1),
            "website": t.get("website") or t.get("contact:website"),
            "screens": int(t["screen"]) if t.get("screen", "").isdigit() else None,
            "drive_in": t.get("drive_in") == "yes" or "DRIVE-IN" in name.upper() or None,
            "formats": formats,
            "showtimes_url": "https://www.google.com/search?q=" + urllib.parse.quote(f"{name} {t.get('addr:city', c['name'])} showtimes"),
            "fandango_url": "https://www.fandango.com/search?q=" + urllib.parse.quote(name) + "&mode=theaters",
            "open": "thingswewatch://theater?osm=" + osm + "&name=" + urllib.parse.quote(name),
        })
    out.sort(key=lambda x: x["miles"])
    return [{k: v for k, v in x.items() if v not in (None, [])} for x in out]


# ---------- files ----------

def local_now(tz):
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
    except Exception:
        return NOW.strftime("%Y-%m-%dT%H:%MZ")


def build_city(key, fs):
    c = json.loads((HERE / "cities" / f"{key}.json").read_text())
    ts = theaters(c)
    doc = {
        "v": 1, "city": key, "name": c["name"], "state": c["state"], "tz": c["tz"],
        "built": local_now(c["tz"]), "credits": CREDITS,
        "notes": "Films are what's in US theaters nationally (opened in the last 6 weeks, or opening in the next 60 days), "
                 "not a per-theater schedule. No showtimes yet: use showtimes_url / fandango_url.",
        "theaters": ts,
        "films": [{k: v for k, v in f.items() if v not in (None, [])} for f in fs],
        "showtimes": [],
    }
    OUT.mkdir(exist_ok=True)
    (OUT / f"{key}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    print(f"{key}: {len(ts)} theaters, {len(fs)} films")


def build_index():
    cities = []
    for f in sorted((HERE / "cities").glob("*.json")):
        key = f.stem
        c = json.loads(f.read_text())
        built = json.loads((OUT / f"{key}.json").read_text()) if (OUT / f"{key}.json").exists() else None
        if not built:
            pub = HERE.parent / "film" / f"{key}.json"
            built = json.loads(pub.read_text()) if pub.exists() else None
        if not built:
            continue
        cities.append({"key": key, "name": c["name"], "state": c["state"], "lat": c["lat"], "lon": c["lon"],
                       "tz": c["tz"], "file": SITE + key + ".json", "theaters": len(built["theaters"]),
                       "films": len(built["films"]), "built": built["built"]})
    OUT.mkdir(exist_ok=True)
    (OUT / "cities.json").write_text(json.dumps({"v": 1, "cities": cities}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    keys = sys.argv[1:] or [f.stem for f in sorted((HERE / "cities").glob("*.json"))]
    fs = films()
    if len(fs) < 5:
        sys.exit("Too few films from Wikidata; keeping the last published files.")
    failed = 0
    for k in keys:
        try:
            build_city(k, fs)
        except Exception as e:
            failed += 1
            print(f"!! {k} failed ({e}); last published file stays")
    build_index()
    sys.exit(1 if failed == len(keys) else 0)
