"""Film Guide weekly trivia (2026-12-25).

Makes four multiple-choice questions a day at three levels for each ISO week, from Wikidata (CC0),
with a short follow-up fact from the film's Wikipedia summary (CC BY-SA).

  matinee   = "Big hits": very famous films (55+ Wikipedias), any era
  buff      = "Classics": acclaimed films (any Oscar win/nomination, National Film Registry, National Board of Review
              top ten, or Cannes/Venice/Berlin top prize or competition) with 30+ Wikipedias; at most 1 of 4 from 1990 on
  cinephile = "Deep cuts" (15-45 Wikipedias): world cinema, silents, festival films, or by a well-known director

Question kinds: Directors, Release years, Stars, Filmographies (which film did X direct), Music (composer),
Oscars (which of these won Best Picture), Source material (based on a work by which author).
Every wrong option is checked against everyone credited on the film (cast, crew, authors). People used as answers
must have the matching job on Wikidata (actor / film director / composer / writer), two-word names for wrong answers,
and no politicians, monarchs or soldiers; cast entries marked self / archive footage / cameo / uncredited are skipped.

Weeks already published in film/trivia/ are kept as they are (the app may be mid-week), unless --rebuild.
Same inputs give the same questions: every random choice is seeded by the date and level.

Run:  python3 -I builder/trivia.py                      (this week + next 3)
      python3 -I builder/trivia.py --start 2026-12-21 --weeks 4 [--rebuild] [--refresh]
Out:  builder/out/trivia/<monday>.json, builder/out/trivia/index.json
Cache: builder/out/trivia-cache/ (6 days; --refresh ignores it)
Only stdlib; at most 3 requests at a time; identifies itself.
"""
import sys, json, time, re, random, hashlib, argparse, pathlib, threading
import datetime as dt, urllib.request, urllib.parse, urllib.error
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "out" / "trivia"
CACHE = HERE / "out" / "trivia-cache"
PUBLISHED = HERE.parent / "film" / "trivia"
UA = {"User-Agent": "FilmGuideBuilder/1.0 (thefilmcompanion.com)", "Accept": "application/json"}
SPARQL = "https://query.wikidata.org/sparql"
CREDITS = ["Questions: Wikidata (CC0)", "Facts: Wikipedia (CC BY-SA)"]
TODAY = dt.datetime.now(dt.timezone.utc).date()
CACHE_DAYS = 6
REFRESH = False
GATE = threading.Semaphore(3)  # never more than 3 requests in flight
FEMALE, MALE, USA, BEST_PICTURE = "Q6581072", "Q6581097", "Q30", "Q102427"

# Fame bands (wikibase:sitelinks = how many Wikipedias have an article)
LEVELS = ("matinee", "buff", "cinephile")  # app labels: Big hits, Classics, Deep cuts (rules in in_level)
# How often each kind of question is picked at each level
WEIGHTS = {
    "matinee":   {"dir": 3, "year": 3, "star": 3, "oscar": 1.2, "rev": 1, "comp": 0.4},
    "buff":      {"dir": 3, "year": 2, "star": 2, "rev": 2, "comp": 1.2, "oscar": 1, "based": 1.2},
    "cinephile": {"dir": 2, "year": 1, "star": 1.2, "rev": 2, "comp": 2, "based": 2},
}
# Wrong-answer people must be about as well known as the answer: at least this many Wikipedias
PERSON_FLOOR = {"matinee": 30, "buff": 30, "cinephile": 15}
TOPIC = {"dir": "Directors", "year": "Release years", "star": "Stars", "rev": "Filmographies",
         "comp": "Music", "oscar": "Oscars", "based": "Source material"}


# ---------- fetching (cached, polite, retried) ----------

def _cache_path(key):
    return CACHE / (hashlib.sha1(key.encode()).hexdigest() + ".json")


def fetch_json(url, data=None, cache_key=None, tries=6):
    key = cache_key or (url + (data.decode() if data else ""))
    path = _cache_path(key)
    if not REFRESH and path.exists() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
        return json.loads(path.read_text())
    err = None
    for i in range(tries):
        wait = 0
        try:
            with GATE:
                req = urllib.request.Request(url, data=data, headers=UA)
                with urllib.request.urlopen(req, timeout=90) as r:
                    j = json.loads(r.read().decode("utf-8"))
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(j, ensure_ascii=False))
            return j
        except urllib.error.HTTPError as e:
            if e.code == 404:
                j = {"_missing": True}
                CACHE.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(j))
                return j
            err = e
            if e.code == 429:
                try:
                    wait = int(e.headers.get("Retry-After", "0"))
                except ValueError:
                    wait = 0
        except Exception as e:  # timeout, reset: back off and try again
            err = e
        time.sleep(max(wait, 2 * 2 ** i))
    raise err


def sparql(q):
    data = urllib.parse.urlencode({"query": q, "format": "json"}).encode()
    return fetch_json(SPARQL, data=data)["results"]["bindings"]


def qid(b):
    return b["value"].rsplit("/", 1)[1]


def batched(ids, n):
    ids = sorted(ids)
    return [ids[i:i + n] for i in range(0, len(ids), n)]


def run_batches(fn, ids, n):
    rows = []
    with ThreadPoolExecutor(3) as ex:
        for part in ex.map(fn, batched(ids, n)):
            rows.extend(part)
    return rows


def values(ids):
    return " ".join("wd:" + q for q in ids)


# ---------- data ----------

FILMS = {}   # qid -> dict
PEOPLE = {}  # qid -> {"label", "sl", "sex", "occ": set, "died": year}
NOT_DEPRECATED = "FILTER NOT EXISTS { ?st wikibase:rank wikibase:DeprecatedRank }"
# English label, else Wikidata's language-neutral "mul" label (many famous items now only have that)
LABEL = """OPTIONAL {{ {v} rdfs:label ?le FILTER(LANG(?le) = "en") }} OPTIONAL {{ {v} rdfs:label ?lm FILTER(LANG(?lm) = "mul") }}
          BIND(COALESCE(?le, ?lm) AS ?l)"""
# Cast entries that aren't real performances in the film: self, archive footage, uncredited, extra, cameo, stunt
NOT_ACTING = {"Q18086706", "Q101437313", "Q16582801", "Q658371", "Q191796", "Q465501", "Q135004907"}
# Jobs a person must have to be used as an answer or a wrong answer
ROLE_OCC = {
    "actor": {"Q33999", "Q10800557", "Q10798782", "Q2259451", "Q2405480"},
    "director": {"Q2526255"},
    "composer": {"Q36834", "Q1415090"},
    "author": {"Q36180", "Q6625963", "Q214917", "Q49757", "Q28389", "Q482980", "Q4853732", "Q1930187", "Q15949613",
               "Q18844224", "Q11774202", "Q12144794", "Q3589290", "Q1607826"},
}
# Never used at all: politicians, heads of state, monarchs, military
BAD_OCC = {"Q82955", "Q48352", "Q189290", "Q116", "Q372436", "Q47064", "Q193391", "Q2304859"}
FESTIVAL_TOP = {"Q179808", "Q209459", "Q154590"}  # Palme d'Or, Golden Lion, Golden Bear


def clean_title(t):
    return re.sub(r"\s*\((?:\d{4} )?(?:[A-Za-z ]+ )?film\)$", "", (t or "").replace("_", " ")).strip()


def load_films():
    rows = sparql("""SELECT ?f ?sl ?a WHERE { ?f wdt:P31 wd:Q11424; wikibase:sitelinks ?sl. FILTER(?sl >= 15)
      ?a schema:about ?f; schema:isPartOf <https://en.wikipedia.org/>. }""")
    for r in rows:
        art = urllib.parse.unquote(r["a"]["value"].rsplit("/wiki/", 1)[1])
        FILMS[qid(r["f"])] = {"sl": int(r["sl"]["value"]), "article": art, "label": None, "y0": None, "y1": None,
                              "dirs": set(), "comps": set(), "authors": set(), "countries": set(), "crew": set(), "cast": {},
                              "win": False, "nom": False, "canon": set()}
    print(f"  {len(FILMS)} films with an English article and 15+ Wikipedias")

    def labels_dates(chunk):
        return sparql(f"""SELECT ?f (SAMPLE(?l) AS ?lab) (MIN(YEAR(?d)) AS ?y0) (MAX(YEAR(?d)) AS ?y1) WHERE {{ VALUES ?f {{ {values(chunk)} }}
          {LABEL.format(v="?f")} OPTIONAL {{ ?f p:P577 ?st. ?st ps:P577 ?d. {NOT_DEPRECATED} }} }} GROUP BY ?f""")
    for r in run_batches(labels_dates, FILMS, 400):
        f = FILMS[qid(r["f"])]
        f["label"] = clean_title(r["lab"]["value"] if "lab" in r else f["article"])
        if "y0" in r:
            f["y0"], f["y1"] = int(r["y0"]["value"]), int(r["y1"]["value"])

    def facts(chunk):
        return sparql(f"""SELECT ?f ?k ?v WHERE {{ VALUES ?f {{ {values(chunk)} }}
          {{ ?f p:P57 ?st. ?st ps:P57 ?v. {NOT_DEPRECATED} BIND("d" AS ?k) }}
          UNION {{ ?f p:P86 ?st. ?st ps:P86 ?v. {NOT_DEPRECATED} BIND("c" AS ?k) }}
          UNION {{ ?f wdt:P495 ?v. BIND("n" AS ?k) }}
          UNION {{ ?f p:P58|p:P162|p:P344|p:P1040|p:P2554|p:P1431 ?st. ?st ps:P58|ps:P162|ps:P344|ps:P1040|ps:P2554|ps:P1431 ?v. BIND("w" AS ?k) }}
          UNION {{ ?f p:P144 ?st. ?st ps:P144 ?w. {NOT_DEPRECATED} ?w wdt:P50 ?v. FILTER NOT EXISTS {{ ?w wdt:P31 wd:Q11424 }} BIND("a" AS ?k) }} }}""")
    keymap = {"d": "dirs", "c": "comps", "n": "countries", "a": "authors", "w": "crew"}
    for r in run_batches(facts, FILMS, 250):
        if r["v"]["type"] == "uri" and "/entity/Q" in r["v"]["value"]:
            FILMS[qid(r["f"])][keymap[r["k"]["value"]]].add(qid(r["v"]))

    bad_roles = " ".join("wd:" + q for q in sorted(NOT_ACTING))

    def cast(chunk):
        return sparql(f"""SELECT ?f ?p ?psl ?sex ?bad WHERE {{ VALUES ?f {{ {values(chunk)} }}
          ?f p:P161 ?st. ?st ps:P161 ?p. {NOT_DEPRECATED} ?p wikibase:sitelinks ?psl. OPTIONAL {{ ?p wdt:P21 ?sex }}
          OPTIONAL {{ VALUES ?bad {{ {bad_roles} }} ?st pq:P453|pq:P2868|pq:P3831 ?bad }} }}""")
    for r in run_batches(cast, FILMS, 150):
        if "/entity/Q" not in r["p"]["value"]:
            continue
        f, p = FILMS[qid(r["f"])], qid(r["p"])
        acting = "bad" not in r and (p not in f["cast"] or f["cast"][p][2])
        f["cast"][p] = (int(r["psl"]["value"]), qid(r["sex"]) if "sex" in r else None, acting)

    for r in sparql("""SELECT ?f ?k WHERE { { ?f p:P166/ps:P166 wd:Q102427 BIND("w" AS ?k) }
          UNION { ?f p:P1411/ps:P1411 wd:Q102427 BIND("n" AS ?k) } ?f wdt:P31 wd:Q11424 }"""):
        f = FILMS.get(qid(r["f"]))
        if f:
            f["win" if r["k"]["value"] == "w" else "nom"] = True

    # Canon markers: any Oscar win or nomination, National Film Registry, National Board of Review top ten,
    # top prize (or competition) at Cannes / Venice / Berlin
    fest = " ".join("wd:" + q for q in sorted(FESTIVAL_TOP))
    for r in sparql(f"""SELECT DISTINCT ?f ?k WHERE {{ ?f wdt:P31 wd:Q11424.
          {{ ?f wdt:P166|wdt:P1411 ?aw. ?aw wdt:P31 wd:Q19020. BIND("oscar" AS ?k) }}
          UNION {{ ?f wdt:P361 wd:Q823422. BIND("nfr" AS ?k) }}
          UNION {{ ?f wdt:P166 wd:Q1966965. BIND("nbr" AS ?k) }}
          UNION {{ VALUES ?aw {{ {fest} }} ?f wdt:P166 ?aw. BIND("fest" AS ?k) }}
          UNION {{ VALUES ?aw {{ {fest} }} ?f wdt:P1411 ?aw. BIND("festnom" AS ?k) }} }}"""):
        f = FILMS.get(qid(r["f"]))
        if f:
            f["canon"].add(r["k"]["value"])


def acting_cast(f):
    return {p: v for p, v in f["cast"].items() if v[2]}


def top_cast(f):
    """The best-known cast member of a film (used as a plausible wrong answer for other films)."""
    c = acting_cast(f)
    if not c:
        return None
    return max(c.items(), key=lambda kv: (kv[1][0], kv[0]))[0]


def load_people():
    need = set()
    for f in FILMS.values():
        need |= f["dirs"] | f["comps"] | f["authors"] | f["crew"]
        t = top_cast(f)
        if t:
            need.add(t)
    fetch_people(need)


def fetch_people(ids):
    need = [p for p in ids if p not in PEOPLE]
    if not need:
        return

    def chunk_q(chunk):
        return sparql(f"""SELECT ?p (SAMPLE(?l) AS ?lab) (SAMPLE(?sl0) AS ?sl) (SAMPLE(?sex0) AS ?sex)
          (GROUP_CONCAT(DISTINCT STR(?o); separator=" ") AS ?occ) (MIN(YEAR(?dod)) AS ?died) WHERE {{ VALUES ?p {{ {values(chunk)} }}
          {LABEL.format(v="?p")} OPTIONAL {{ ?p wikibase:sitelinks ?sl0 }} OPTIONAL {{ ?p wdt:P21 ?sex0 }}
          OPTIONAL {{ ?p wdt:P106 ?o }} OPTIONAL {{ ?p wdt:P570 ?dod }} }} GROUP BY ?p""")
    for r in run_batches(chunk_q, need, 300):
        PEOPLE[qid(r["p"])] = {"label": r["lab"]["value"] if "lab" in r else None,
                               "sl": int(r["sl"]["value"]) if "sl" in r else 0,
                               "sex": qid(r["sex"]) if "sex" in r else None,
                               "occ": set(re.findall(r"Q\d+", r["occ"]["value"])) if "occ" in r else set(),
                               "died": int(r["died"]["value"]) if "died" in r else None}
    for p in need:
        PEOPLE.setdefault(p, None)


def label(p):
    d = PEOPLE.get(p)
    if not d or not d["label"] or re.fullmatch(r"Q\d+", d["label"]):
        return None
    return d["label"]


def fits(p, role):
    """Has a name, the right job for the question, and isn't a politician/monarch/soldier (or long dead, for film people)."""
    d = PEOPLE.get(p)
    if not d or not label(p) or d["occ"] & BAD_OCC or not d["occ"] & ROLE_OCC[role]:
        return False
    if role != "author" and d["died"] and d["died"] < 1900:
        return False
    return True


def billed(fq):
    """Cast in billing order (Wikidata keeps statement order), via the Wikidata REST API; skips self/archive/cameo entries."""
    j = fetch_json(f"https://www.wikidata.org/w/rest.php/wikibase/v1/entities/items/{fq}/statements?property=P161")
    out = []
    for st in j.get("P161", []):
        if st.get("rank") == "deprecated":
            continue
        quals = {(q.get("value") or {}).get("content") for q in st.get("qualifiers", [])
                 if (q.get("property") or {}).get("id") in ("P453", "P2868", "P3831")}
        if quals & NOT_ACTING:
            continue
        v = st.get("value", {})
        if v.get("type") == "value" and isinstance(v.get("content"), str):
            out.append(v["content"])
    return out


SENT = re.compile(r"(?<!\b[A-Z])(?<!\b(?:Mr|Ms|Dr|St|Jr|Sr|vs|No|Mt))(?<!\bMrs)(?<!\bU\.S)([.!?])\s+(?=[A-Z\"'(])")


def summary_fact(article):
    j = fetch_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(article.replace(" ", "_"), safe=""))
    if j.get("_missing") or j.get("type") == "disambiguation":
        return None
    text = re.sub(r"\s+", " ", j.get("extract") or "").strip()
    text = re.sub(r"\s*\([^()]*\)", "", text) if len(text) > 220 else text  # drop asides like pronunciations
    if not text:
        return None
    sents, last = [], 0
    for m in SENT.finditer(text):
        sents.append(text[last:m.end(1)].strip())
        last = m.end()
    sents.append(text[last:].strip())
    fact = sents[0]
    if len(sents) > 1 and len(fact) + 1 + len(sents[1]) <= 220:
        fact += " " + sents[1]
    if len(fact) > 220:  # cut a long first sentence at a clause or word break
        cut = fact[:218]
        k = max(cut.rfind(", "), cut.rfind("; "))
        cut = cut[:k] if k > 120 else cut[:cut.rfind(" ")]
        fact = cut.rstrip(" ,;:") + "…"
    return fact


# ---------- building questions ----------

def credited(f):
    """Everyone credited on the film (whole cast, crew, authors), as ids and names."""
    ids = f["dirs"] | f["comps"] | f["authors"] | f["crew"] | set(f["cast"])
    return ids, [label(p) for p in ids if label(p)]


def people_opts(rng, f, lvl, role, candidates, correct_names):
    """Three wrong people: right job, two+ word names, well known enough, never anyone credited on the film."""
    ids, names = credited(f)
    floor = PERSON_FLOOR[lvl]
    good = [label(p) for p in candidates - ids
            if fits(p, role) and len(label(p).split()) >= 2 and PEOPLE[p]["sl"] >= floor
            and (role == "author" or not PEOPLE[p]["died"] or PEOPLE[p]["died"] >= f["y0"] - 2)]  # alive around then
    return pick_distinct(rng, good, names + list(correct_names))


def title_year(f):
    return f"{f['label']} ({f['y0']})"


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def pick_distinct(rng, pool, exclude, n=3):
    """n distinct strings from pool (list of strings), none matching exclude (case-insensitive)."""
    seen = {norm(x) for x in exclude}
    pool = sorted(set(pool))
    rng.shuffle(pool)
    out = []
    for s in pool:
        if norm(s) not in seen:
            out.append(s)
            seen.add(norm(s))
            if len(out) == n:
                break
    return out if len(out) == n else None


def near(level_films, f, span):
    return [g for g in level_films if g is not f and g["y0"] and abs(g["y0"] - f["y0"]) <= span]


def in_level(lvl, f):
    """Big hits = famous anywhere; Classics = acclaimed/canonical; Deep cuts = world cinema, silents, auteurs, festivals."""
    sl = f["sl"]
    if lvl == "matinee":
        return sl >= 55
    if lvl == "buff":
        return sl >= 30 and bool(f["canon"])
    if lvl == "cinephile":
        if not 15 <= sl <= 45:
            return False
        world = bool(f["countries"]) and USA not in f["countries"]
        auteur = any(PEOPLE.get(p) and PEOPLE[p]["sl"] >= 50 for p in f["dirs"])
        return world or f["y0"] < 1930 or bool(f["canon"] & {"fest", "festnom"}) or auteur


class Builder:
    def __init__(self):
        for q, f in FILMS.items():
            f["q"] = q
        self.all_films = [FILMS[q] for q in sorted(FILMS) if FILMS[q]["label"] and FILMS[q]["y0"] and FILMS[q]["y0"] <= TODAY.year]
        self.pools = {lvl: [f for f in self.all_films if in_level(lvl, f)] for lvl in LEVELS}
        self.title_count = {}
        for f in FILMS.values():
            if f["label"]:
                self.title_count[norm(f["label"])] = self.title_count.get(norm(f["label"]), 0) + 1

    def wide(self, lvl, f, span):
        cand = near(self.pools[lvl], f, span)
        return cand if len(cand) >= 40 else near(self.all_films, f, span)

    # each maker returns (question, correct, [3 wrong]) or None
    def mk_dir(self, f, lvl, rng):
        names = sorted(label(p) for p in f["dirs"] if fits(p, "director"))
        if not names or len(names) != len(f["dirs"]):
            return None
        correct = rng.choice(names)
        wrong = set()
        for g in self.wide(lvl, f, 15):
            wrong |= g["dirs"]
        opts = people_opts(rng, f, lvl, "director", wrong, names)
        return opts and (f"Who directed {title_year(f)}?", correct, opts)

    def mk_year(self, f, lvl, rng):
        y = f["y0"]
        if not y or f["y1"] != y or y < 1900:  # skip films whose listed release dates span two years
            return None
        if self.title_count.get(norm(f["label"]), 0) > 1:  # "Tarzan the Ape Man" has remakes: the title alone is ambiguous
            return None
        offs = [-6, -4, -3, -2, -1, 1, 2, 3, 4, 6]
        rng.shuffle(offs)
        wrong = []
        for o in offs:
            if y + o <= TODAY.year and str(y + o) not in wrong and (abs(o) >= 2 or len(wrong) == 2):
                wrong.append(str(y + o))
            if len(wrong) == 3:
                break
        return len(wrong) == 3 and (f"In which year was {f['label']} released?", str(y), wrong)

    def mk_star(self, f, lvl, rng):
        cast = acting_cast(f)
        if len(cast) < 2:
            return None
        order = [p for p in billed(f["q"]) if p in cast][:3]
        fetch_people(order)
        order = [p for p in order if fits(p, "actor")]
        if not order:
            return None
        star = max(order, key=lambda p: (cast[p][0], -order.index(p)))
        sex = cast[star][1]
        others = set()
        for g in self.wide(lvl, f, 10):
            t = top_cast(g)
            if t and (sex is None or g["cast"][t][1] == sex):
                others.add(t)
        opts = people_opts(rng, f, lvl, "actor", others, [label(star)])
        return opts and (f"Who starred in {title_year(f)}?", label(star), opts)

    def mk_rev(self, f, lvl, rng):
        if len(f["dirs"]) != 1:
            return None
        d = next(iter(f["dirs"]))
        if not fits(d, "director"):
            return None
        theirs = {norm(g["label"]) for g in self.all_films if d in g["dirs"]}
        dec = f["y0"] // 10
        others = [g["label"] for g in self.wide(lvl, f, 10)
                  if g["y0"] == g["y1"] and g["y0"] // 10 == dec and g["dirs"] and d not in g["dirs"]]
        opts = pick_distinct(rng, others, list(theirs) + [f["label"]])
        return opts and (f"Which of these films did {label(d)} direct?", f["label"], opts)

    def mk_comp(self, f, lvl, rng):
        names = sorted(label(p) for p in f["comps"] if fits(p, "composer"))
        if not names:
            return None
        correct = rng.choice(names)
        wrong = set()
        for g in self.wide(lvl, f, 15):
            wrong |= g["comps"]
        opts = people_opts(rng, f, lvl, "composer", wrong, names + [label(p) for p in f["comps"] if label(p)])
        return opts and (f"Who composed the score for {title_year(f)}?", correct, opts)

    def mk_oscar(self, f, lvl, rng):
        if not f["win"]:
            return None
        winners = {norm(g["label"]) for g in self.all_films if g["win"]}
        noms = [g["label"] for g in near(self.all_films, f, 9) if g["y0"] == g["y1"] and g["y0"] // 10 == f["y0"] // 10 and g["nom"] and not g["win"]]
        opts = pick_distinct(rng, noms, list(winners))
        return opts and ("Which of these films won the Academy Award for Best Picture?", f["label"], opts)

    def mk_based(self, f, lvl, rng):
        names = sorted(label(p) for p in f["authors"] if fits(p, "author"))
        if not names:
            return None
        correct = rng.choice(names)
        wrong = set()
        for g in self.all_films:
            if g["authors"] and abs(g["y0"] - f["y0"]) <= 25:
                wrong |= g["authors"]
        opts = people_opts(rng, f, lvl, "author", wrong, names + [label(p) for p in f["authors"] if label(p)])
        return opts and (f"{title_year(f)} is based on a work by which author?", correct, opts)

    def eligible(self, kind, f):
        if kind == "dir": return bool(f["dirs"])
        if kind == "year": return f["y0"] == f["y1"] and f["y0"] >= 1900
        if kind == "star": return len(f["cast"]) >= 2
        if kind == "rev": return len(f["dirs"]) == 1
        if kind == "comp": return bool(f["comps"])
        if kind == "oscar": return f["win"]
        if kind == "based": return bool(f["authors"])

    def choose_film(self, lvl, kind, rng, used, allow_new=True):
        pool = [f for f in self.pools[lvl] if f["q"] not in used and self.eligible(kind, f)]
        if lvl == "buff" and not allow_new:
            pool = [f for f in pool if f["y0"] < 1990]
        if lvl == "cinephile" and rng.random() < 0.5:
            pool = [f for f in pool if f["countries"] and USA not in f["countries"]] or pool
        return rng.choice(pool) if pool else None

    def day(self, date, lvl, used):
        rng = random.Random(f"{date}|{lvl}")
        w = WEIGHTS[lvl]
        kinds = sorted(w)
        plan = []
        while len(plan) < 3:  # three different kinds…
            k = rng.choices(kinds, [w[x] for x in kinds])[0]
            if k not in plan:
                plan.append(k)
        extra = [x for x in kinds if x != "oscar" or "oscar" not in plan]  # …and one more (only one Oscars question)
        plan.append(rng.choices(extra, [w[x] for x in extra])[0])
        rng.shuffle(plan)
        qs = []
        for n, kind in enumerate(plan):
            q = None
            # Classics: at most one of the four from 1990 on
            allow_new = not any(z["_film"]["y0"] >= 1990 for z in qs) and rng.random() < 0.3
            for attempt in range(60):
                # if this kind keeps failing, switch to a kind not already in today's plan (keeps 3+ topics)
                k = kind if attempt < 30 else rng.choice([x for x in kinds if x not in plan] or kinds)
                f = self.choose_film(lvl, k, rng, used, allow_new)
                if not f:
                    continue
                made = getattr(self, "mk_" + k)(f, lvl, random.Random(f"{date}|{lvl}|{n}|{f['q']}"))
                if not made:
                    continue
                text, correct, wrong = made
                fact = summary_fact(f["article"])
                if not fact:
                    continue
                cand = {"_k": k, "_film": f, "q": text, "correct": correct, "wrong": wrong, "fact": fact}
                if self.gives_away(cand, qs):
                    continue
                q = cand
                break
            if not q:
                raise RuntimeError(f"could not make a {kind} question for {date} {lvl}")
            plan[n] = q["_k"]
            used.add(q["_film"]["q"])
            qs.append(q)
        out = []
        for n, q in enumerate(qs):
            opts = [q["correct"]] + q["wrong"]
            random.Random(f"{date}|{lvl}|{n}").shuffle(opts)
            f = q["_film"]
            out.append({"q": q["q"], "opts": opts, "a": opts.index(q["correct"]), "topic": TOPIC[q["_k"]],
                        "fact": q["fact"], "wikidata": f["q"], "article": f["article"].replace(" ", "_")})
        return out

    @staticmethod
    def gives_away(cand, chosen):
        """True if this question's text/fact reveals an earlier answer that day, or the other way round."""
        def reveals(text, q):
            t = norm(text)
            if q["_k"] == "year":  # a year only gives it away next to that film's title
                return norm(q["_film"]["label"]) in t and q["correct"] in t
            return re.search(r"(?<!\w)" + re.escape(norm(q["correct"])) + r"(?!\w)", t) is not None
        for q in chosen:
            if q["_film"] is cand["_film"]:
                return True
            if reveals(cand["fact"], q) or reveals(cand["q"], q) or reveals(q["fact"], cand) or reveals(q["q"], cand):
                return True
        return False


# ---------- main ----------

def monday(d):
    return d - dt.timedelta(days=d.weekday())


def main():
    global REFRESH
    ap = argparse.ArgumentParser(description="Build weekly Film Guide trivia files")
    ap.add_argument("--start", help="any date in the first week (YYYY-MM-DD); default this week")
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--rebuild", action="store_true", help="remake weeks even if already published in film/trivia/")
    ap.add_argument("--refresh", action="store_true", help="ignore the download cache")
    args = ap.parse_args()
    REFRESH = args.refresh
    sys.stdout.reconfigure(line_buffering=True)
    t0 = time.time()
    start = monday(dt.date.fromisoformat(args.start) if args.start else TODAY)
    weeks = [start + dt.timedelta(weeks=i) for i in range(args.weeks)]
    OUT.mkdir(parents=True, exist_ok=True)

    published = {}
    if PUBLISHED.exists():
        for p in sorted(PUBLISHED.glob("????-??-??.json")):
            try:
                published[p.stem] = json.loads(p.read_text())
            except Exception:
                pass
    used = set()  # films already asked about: no repeats across the build (and recent published weeks)
    for wk, j in published.items():
        if args.rebuild and dt.date.fromisoformat(wk) in weeks:
            continue
        if dt.date.fromisoformat(wk) >= start - dt.timedelta(weeks=26):
            used |= {q["wikidata"] for d in j["days"].values() for lvl in d.values() for q in lvl}

    todo = [w for w in weeks if args.rebuild or w.isoformat() not in published]
    builder = None
    if todo:
        print("Loading films from Wikidata…")
        load_films()
        print(f"  films loaded ({time.time() - t0:.0f}s)")
        load_people()
        print(f"  people loaded ({time.time() - t0:.0f}s)")
        builder = Builder()
        for lvl in LEVELS:
            print(f"  {lvl}: {len(builder.pools[lvl])} films in the pool")

    samples = {lvl: [] for lvl in LEVELS}
    for w in weeks:
        key = w.isoformat()
        if w not in todo:
            (OUT / f"{key}.json").write_text(json.dumps(published[key], ensure_ascii=False, separators=(",", ":")))
            print(f"• {key}: kept as published")
            continue
        days = {}
        for i in range(7):
            d = (w + dt.timedelta(days=i)).isoformat()
            days[d] = {lvl: builder.day(d, lvl, used) for lvl in LEVELS}
            for lvl in LEVELS:
                samples[lvl].extend(days[d][lvl])
        (OUT / f"{key}.json").write_text(json.dumps({"v": 1, "week": key, "built": TODAY.isoformat(), "credits": CREDITS,
                                                     "days": days}, ensure_ascii=False, separators=(",", ":")))
        print(f"• {key}: built ({time.time() - t0:.0f}s so far)")

    all_weeks = sorted(set(published) | {w.isoformat() for w in weeks})
    (OUT / "index.json").write_text(json.dumps({"v": 1, "built": TODAY.isoformat(), "weeks": all_weeks}))

    print(f"\nDone in {time.time() - t0:.0f}s: {len(weeks)} weeks, {len(used)} films used")
    for lvl, qs in samples.items():
        if not qs:
            continue
        topics = {}
        for q in qs:
            topics[q["topic"]] = topics.get(q["topic"], 0) + 1
        print(f"\n{lvl}: {len(qs)} questions  " + ", ".join(f"{k} {v}" for k, v in sorted(topics.items())))
        for q in random.Random(lvl).sample(qs, min(3, len(qs))):
            print(f"  Q: {q['q']}")
            print("     " + " | ".join(("*" + o + "*") if i == q["a"] else o for i, o in enumerate(q["opts"])))
            print(f"     [{q['topic']}] {q['wikidata']} — {q['fact']}")


if __name__ == "__main__":
    main()
