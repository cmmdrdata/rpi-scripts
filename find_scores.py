#!/usr/bin/env python3
"""Fetch Rotten Tomatoes scores (Tomatometer %) for films, slowly, for Popcorn Pi.

Films come from find_actors' filmographies.json: first the library movies, then the
"other films" shown on actor pages. Movies with the --first actors go first, then
actors who are in the most library movies.

For each film: its IMDb id from TMDb (no OMDb lookup used), then one OMDb lookup for
the Rotten Tomatoes rating. OMDb's free key allows 1,000 lookups a day, so by default
one lookup is made every 86.5 seconds; when OMDb says the limit is reached it waits an
hour and tries again. Runs until every film has been looked up, then checks for new
films every 6 hours. Safe to stop and start: progress is saved after every film.

Keys: ~/.tmdb_api_key, ~/.omdb_api_key (never printed).
Output: ~/.cache/find_actors/scores.json
  {"version": 1, "films": {"<tmdb id>": {"imdb": "tt..." | null, "rt": 87 | null, "t": unix time}}}

  find_scores.py                       # run (as the find-scores service does)
  find_scores.py --status              # how far it has got
  find_scores.py --first "Bill Murray, Matt Damon"
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from find_actors import TMDb, KEY_FILE, FILMO, NOT_A_ROLE  # noqa: E402

HOME = os.path.expanduser("~")
OMDB_KEY_FILE = os.path.join(HOME, ".omdb_api_key")
SCORES = os.path.join(HOME, ".cache", "find_actors", "scores.json")
OMDB = "https://www.omdbapi.com/"
FIRST = "Bill Murray, Matt Damon, Edward Norton"
OTHER_PER_ACTOR = 10        # as many "other films" per actor as Popcorn Pi shows
NO_SCORE_RETRY_DAYS = 120   # films with no RT score yet: look again after this long


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def norm(name):
    return re.sub(r"[^a-z]", "", name.lower())


def queue(filmo, first):
    """Film ids in the order to look them up."""
    lib = filmo.get("movies", {})
    people = filmo.get("people", {})
    lib_count = {}                       # person id -> library movies they're in
    for m in lib.values():
        for pid, _name in m.get("people", []):
            lib_count[str(pid)] = lib_count.get(str(pid), 0) + 1
    first_rank = {norm(n): i for i, n in enumerate(first)}

    def person_rank(pid):
        name = (people.get(str(pid)) or {}).get("name", "")
        r = first_rank.get(norm(name))
        return (0, r) if r is not None else (1, -lib_count.get(str(pid), 0))

    def film_rank(mid):
        ranks = [person_rank(pid) for pid, _ in lib[mid].get("people", [])]
        return min(ranks) if ranks else (2, 0)

    order = sorted(lib, key=lambda mid: (film_rank(mid), mid))
    seen = set(order)
    for pid in sorted(people, key=person_rank):
        n = 0
        for mid, _title, _year, char in people[pid].get("films", []):
            mid = str(mid)
            if mid in lib or NOT_A_ROLE.search(char or ""):
                continue
            n += 1
            if mid not in seen:
                seen.add(mid)
                order.append(mid)
            if n >= OTHER_PER_ACTOR:
                break
    return order, len(lib)


def omdb(key, imdb):
    """('ok', rt or None) | ('limit', None) | ('badkey', None) | ('error', None)"""
    url = OMDB + "?" + urllib.parse.urlencode({"i": imdb, "apikey": key})
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            try:
                d = json.load(e)
            except ValueError:
                return "badkey", None
        else:
            return "error", None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return "error", None
    if d.get("Response") == "False":
        err = (d.get("Error") or "").lower()
        if "limit" in err:
            return "limit", None
        if "invalid api key" in err or "no api key" in err:
            return "badkey", None
        return "ok", None                         # not found: no score
    for r in d.get("Ratings", []):
        if r.get("Source") == "Rotten Tomatoes":
            m = re.match(r"(\d+)%", r.get("Value", ""))
            if m:
                return "ok", int(m.group(1))
    return "ok", None


def due(entry, now):
    if entry is None:
        return True
    if entry.get("rt") is None and entry.get("imdb"):
        return now - entry.get("t", 0) > NO_SCORE_RETRY_DAYS * 86400
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--first", default=FIRST, help="actors whose films go first (comma separated)")
    ap.add_argument("--every", type=float, default=86.5, help="seconds between OMDb lookups")
    ap.add_argument("--status", action="store_true", help="show progress and exit")
    a = ap.parse_args()
    first = [n.strip() for n in a.first.split(",") if n.strip()]

    scores = load(SCORES, {"version": 1, "films": {}})
    films = scores.setdefault("films", {})
    if a.status:
        order, n_lib = queue(load(FILMO, {}), first)
        lib_done = sum(1 for mid in order[:n_lib] if mid in films)
        rt = sum(1 for v in films.values() if v.get("rt") is not None)
        print(f"library: {lib_done} of {n_lib} looked up; other films: "
              f"{sum(1 for mid in order[n_lib:] if mid in films)} of {len(order) - n_lib}; "
              f"{rt} have a Rotten Tomatoes score")
        left = sum(1 for mid in order if due(films.get(mid), time.time()))
        print(f"left: {left} (about {left * a.every / 86400:.1f} days at one every {a.every:g} s)")
        return

    tmdb = TMDb(open(KEY_FILE).read())
    key = open(OMDB_KEY_FILE).read().strip()
    log("started; first:", ", ".join(first))
    last_call = 0.0
    while True:
        order, n_lib = queue(load(FILMO, {}), first)
        todo = [mid for mid in order if due(films.get(mid), time.time())]
        if not todo:
            log("all films looked up; checking again in 6 hours")
            time.sleep(6 * 3600)
            continue
        for mid in todo:
            entry = films.get(mid) or {}
            imdb = entry.get("imdb")
            if not imdb:
                try:
                    ext = tmdb.get(f"/movie/{mid}/external_ids") or {}
                except Exception as e:   # TMDb down: try again later
                    log("TMDb error:", e)
                    time.sleep(600)
                    break
                imdb = ext.get("imdb_id") or None
                if not imdb:             # nothing for OMDb to look up
                    films[mid] = {"imdb": None, "rt": None, "t": int(time.time())}
                    save(SCORES, scores)
                    continue
            wait = a.every - (time.time() - last_call)
            if wait > 0:
                time.sleep(wait)
            last_call = time.time()
            status, rt = omdb(key, imdb)
            if status == "badkey":       # a new key works only after its email link is clicked
                log("OMDb says the key is not valid (not activated yet? check the email); "
                    "trying again in an hour")
                time.sleep(3600)
                break
            if status == "limit":
                log("OMDb daily limit reached; waiting an hour")
                time.sleep(3600)
                break
            if status == "error":
                log("OMDb not answering; waiting 10 minutes")
                time.sleep(600)
                break
            films[mid] = {"imdb": imdb, "rt": rt, "t": int(time.time())}
            save(SCORES, scores)
            where = "library" if mid in order[:n_lib] else "other"
            log(f"{where} {mid} {imdb}: " + (f"RT {rt}%" if rt is not None else "no RT score"))


if __name__ == "__main__":
    main()
