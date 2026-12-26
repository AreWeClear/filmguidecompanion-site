"""Checks trivia week files against the schema Film Guide expects.  Run: python3 -I builder/check_trivia.py builder/out/trivia"""
import sys, json, pathlib, datetime as dt, re

LEVELS = ("matinee", "buff", "cinephile")


def check_week(p):
    errs = []
    j = json.loads(p.read_text())
    wk = dt.date.fromisoformat(j.get("week", "x") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", j.get("week", "")) else "1900-01-01")
    if j.get("v") != 1: errs.append("v != 1")
    if p.stem != j.get("week") or wk.weekday() != 0: errs.append("week is not this file's Monday")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", j.get("built", "")): errs.append("built")
    if not j.get("credits"): errs.append("credits")
    want = [(wk + dt.timedelta(days=i)).isoformat() for i in range(7)]
    days = j.get("days", {})
    if sorted(days) != want: errs.append(f"days {sorted(days)}")
    films = []
    for d, lv in days.items():
        if sorted(lv) != sorted(LEVELS): errs.append(f"{d} levels {sorted(lv)}")
        for lvl, qs in lv.items():
            if len(qs) != 4: errs.append(f"{d} {lvl}: {len(qs)} questions")
            if len({q.get("topic") for q in qs}) < 3: errs.append(f"{d} {lvl}: fewer than 3 topics")
            if len({q.get("wikidata") for q in qs}) != len(qs): errs.append(f"{d} {lvl}: same film twice")
            for n, q in enumerate(qs):
                where = f"{d} {lvl} #{n}"
                if set(q) != {"q", "opts", "a", "topic", "fact", "wikidata", "article"}: errs.append(f"{where} keys {sorted(q)}")
                o = q.get("opts", [])
                if len(o) != 4 or len({s.strip().lower() for s in o}) != 4 or not all(isinstance(s, str) and s.strip() for s in o):
                    errs.append(f"{where} opts {o}")
                if not isinstance(q.get("a"), int) or not 0 <= q["a"] < 4: errs.append(f"{where} a")
                if not q.get("q", "").endswith("?"): errs.append(f"{where} q")
                if not q.get("fact") or len(q["fact"]) > 230: errs.append(f"{where} fact")
                if not re.fullmatch(r"Q\d+", q.get("wikidata", "")): errs.append(f"{where} wikidata")
                if not q.get("article") or " " in q["article"]: errs.append(f"{where} article")
                films.append(q.get("wikidata"))
    return errs, films


def main():
    folder = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "builder/out/trivia")
    bad, films, slots = 0, [], {}
    for p in sorted(folder.glob("????-??-??.json")):
        errs, f = check_week(p)
        films += f
        print(f"{p.name}: {'OK' if not errs else str(len(errs)) + ' problems'} ({len(f)} questions)")
        for e in errs[:20]:
            print("   ", e)
        bad += len(errs)
        for d in json.loads(p.read_text())["days"].values():
            for qs in d.values():
                for q in qs:
                    slots[q["a"]] = slots.get(q["a"], 0) + 1
    idx = json.loads((folder / "index.json").read_text())
    if idx.get("v") != 1 or not idx.get("weeks"):
        print("index.json: bad"); bad += 1
    else:
        print(f"index.json: OK ({len(idx['weeks'])} weeks)")
    print(f"answer slots {dict(sorted(slots.items()))}; films reused: {len(films) - len(set(films))}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
