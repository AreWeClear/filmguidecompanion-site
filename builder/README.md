# Film Guide city files

`build.py` makes `film/cities.json` and `film/<city>.json` (published at thefilmcompanion.com/film/).
The GitHub Action `build-film.yml` runs it once a day. Things We See and Live Guide read these files.

- **Films:** what's in US theaters nationally from Wikidata (opened in the last 6 weeks = `now`, next 60 days = `soon`). Same list in every city.
- **Theaters:** cinemas within `radius_km` of the city from OpenStreetMap (Overpass).
- **Showtimes:** none (no free source). `showtimes` stays empty; each theater has `showtimes_url` and `fandango_url` link-outs.
- **Links:** `open` on each film/theater opens Film Guide (`thingswewatch://film?q=…`, `thingswewatch://theater?osm=…`).
- **Add a city:** copy `cities/providence.json` (same key as Live Guide's city), set lat/lon/tz/radius_km, run `python3 -I builder/build.py <key>`.
- Credits to show: Wikidata (CC0), © OpenStreetMap contributors (ODbL), Wikipedia (CC BY-SA). Fetch posters from Wikipedia with `article` when shown; don't copy them.
