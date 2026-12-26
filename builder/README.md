# Film Guide city files

`build.py` makes `film/cities.json` and `film/<city>.json` (published at thefilmcompanion.com/film/).
The GitHub Action `build-film.yml` runs it once a day. Things We See and Live Guide read these files.

- **Films:** what's in US theaters nationally from Wikidata (opened in the last 6 weeks = `now`, next 60 days = `soon`). Same list in every city.
- **Theaters:** cinemas within `radius_km` of the city from OpenStreetMap (Overpass).
- **Showtimes:** none (no free source). `showtimes` stays empty; each theater has `showtimes_url` and `fandango_url` link-outs.
- **Links:** `open` on each film/theater opens Film Guide (`thingswewatch://film?q=…`, `thingswewatch://theater?osm=…`).
- **Add a city:** copy `cities/providence.json` (same key as Live Guide's city), set lat/lon/tz/radius_km, run `python3 -I builder/build.py <key>`.
- Credits to show: Wikidata (CC0), © OpenStreetMap contributors (ODbL), Wikipedia (CC BY-SA). Fetch posters from Wikipedia with `article` when shown; don't copy them.

## Weekly trivia

`trivia.py` makes `film/trivia/<monday>.json` (one file per ISO week, named by its Monday) and `film/trivia/index.json`.
The GitHub Action `build-trivia.yml` runs it on Sundays (10:17 UTC) for this week + the next 3, checks the files with
`check_trivia.py`, and publishes them. Film Guide's daily trivia reads these files.

- **Each day:** 4 questions at each of three levels: `matinee` (very famous films, 70+ Wikipedias), `buff` (35–90, mostly before 1990), `cinephile` (15–45, about half from outside the US). At least 3 topics a day, never the same film twice in a day, no film reused for 26 weeks.
- **Kinds:** Directors, Release years, Stars (first-billed cast), Filmographies (which film did X direct), Music (composer), Oscars (which of these won Best Picture; wrong options are Best Picture nominees that didn't win, so no ceremony-year guesswork), Source material (based on a work by which author). Wrong options are checked against all of the film's values (co-directors, whole cast, every author).
- **Fact:** first 1–2 sentences of the film's Wikipedia summary (≤ 220 chars), checked so it doesn't give away another answer that day.
- **Stable:** weeks already in `film/trivia/` are kept as they are (the app may be mid-week); `--rebuild` remakes them. Random choices are seeded by date and level.
- **Run:** `python3 -I builder/trivia.py --start 2026-12-21 --weeks 4` (downloads cached 6 days in `out/trivia-cache/`; `--refresh` ignores the cache). Then `python3 -I builder/check_trivia.py builder/out/trivia`.
- Credits to show: Questions: Wikidata (CC0), Facts: Wikipedia (CC BY-SA). `wikidata`/`article` on each question = the film it's about.
