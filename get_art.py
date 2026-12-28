#!/usr/bin/env python3
"""get_art.py - find a movie's poster and title art (logo) on TMDb.

    python3 get_art.py "Inception"
    python3 get_art.py "Rear Window" 1954
    python3 get_art.py "Rear Window" 1954 --save "/buffalo/Videos/ Browse/Rear Window (1954)"

--save downloads the poster as poster.jpg into that folder (never overwrites one that's
there), where Popcorn Pi shows it.

Library mode: a poster for every video that has a cast file from find_actors.py (it holds
the TMDb id, so no searching) and no picture yet:

    python3 get_art.py --library /buffalo/Videos [--delay 60] [--limit N] [--dry-run]

  movies  -> "<video name>.jpg" next to the video (safe in folders holding many movies)
  TV      -> one poster.jpg in a folder whose videos are all from that show
Waits --delay seconds between downloads; copies of the same movie reuse the one already
fetched. Never overwrites a picture, so it can be stopped and run again any time.
"""
import argparse
import fcntl
import os
import re
import shutil
import time

import requests

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
KEY = open(os.path.expanduser("~/.tmdb_api_key")).read().strip()

# ~/.tmdb_api_key can hold a v4 read token ("eyJ...", sent as a Bearer header)
# or a v3 API key (sent as ?api_key=...). find_actors.py accepts both too.
if KEY.startswith("eyJ"):
    HEADERS, AUTH = {"accept": "application/json", "Authorization": f"Bearer {KEY}"}, {}
else:
    HEADERS, AUTH = {"accept": "application/json"}, {"api_key": KEY}


def tmdb(path, **params):
    r = requests.get(API + path, headers=HEADERS, params={**AUTH, **params}, timeout=20)
    r.raise_for_status()          # a clear error (401 bad key, 404...) instead of a JSON error
    return r.json()


def find_movie(movie_title, year=None):
    """The best TMDb search result, or None."""
    params = {"query": movie_title}
    if year:
        params["year"] = year
    results = tmdb("/search/movie", **params).get("results")
    return results[0] if results else None


def best(images):
    return max(images, key=lambda x: (x.get("vote_average", 0), x.get("width", 0))) if images else None


def get_movie_poster(movie, language="en", size="w780"):
    """Poster URL. size: w92 w154 w185 w342 w500 w780 or original."""
    posters = tmdb(f"/movie/{movie['id']}/images",
                   include_image_language=f"{language},null").get("posters", [])
    pick = best([p for p in posters if p.get("iso_639_1") == language]) or best(posters)
    path = pick["file_path"] if pick else movie.get("poster_path")   # fall back to the main poster
    return IMG + size + path if path else None


def get_movie_title_art(movie, language="en"):
    """Title art (transparent logo) URL."""
    logos = tmdb(f"/movie/{movie['id']}/images",
                 include_image_language=f"{language},null").get("logos", [])
    pick = best(logos)
    return IMG + "original" + pick["file_path"] if pick else None


def get_tv_poster(tv_id, language="en", size="w780"):
    posters = tmdb(f"/tv/{tv_id}/images", include_image_language=f"{language},null").get("posters", [])
    pick = best([p for p in posters if p.get("iso_639_1") == language]) or best(posters)
    if not pick:
        path = tmdb(f"/tv/{tv_id}").get("poster_path")
        return IMG + size + path if path else None
    return IMG + size + pick["file_path"]


IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
SKIP_DIRS = {"backups", "lost+found", "@eaDir", "sample", "samples", "featurettes", "extras"}


def library_jobs(root):
    """(kind, tmdb id, destination) for every video with a cast file and no picture."""
    jobs = []
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.lower() not in SKIP_DIRS)
        low = {f.lower() for f in files}
        has_img = lambda stem: any(stem.lower() + e in low for e in IMAGE_EXT)
        has_folder_img = any(b + e in low for b in ("poster", "folder", "cover") for e in IMAGE_EXT)
        here = []
        for f in sorted(files):
            p = os.path.join(d, f)
            if not f.endswith(".actors.txt") or f.startswith(".") or os.path.islink(p):
                continue
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    head = fh.readline()
            except OSError:
                continue
            m = re.search(r"TMDb (movie|tv)/(\d+)", head)
            if m:
                here.append((m.group(1), m.group(2), f[:-len(".actors.txt")]))
        tv_ids = {i for k, i, _ in here if k == "tv"}
        one_show = len(tv_ids) == 1 and all(k == "tv" for k, _, _ in here)
        if one_show and not has_folder_img and not any(has_img(st) for _, _, st in here):
            jobs.append(("tv", here[0][1], os.path.join(d, "poster.jpg")))
            continue
        for kind, i, stem in here:
            if not has_img(stem) and not (kind == "tv" and has_folder_img):
                jobs.append((kind, i, os.path.join(d, stem + ".jpg")))
    return jobs


def run_library(root, delay, limit, dry_run):
    # one library run at a time (the daily cron job and a manual run never overlap)
    lock_path = os.path.expanduser("~/.cache/get_art.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock = open(lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("%s: another poster run is still going; leaving it to finish" % time.strftime("%F %T"))
        return
    jobs = library_jobs(root)
    distinct = len({(k, i) for k, i, _ in jobs})
    print("%s: %d pictures to add, %d different movies/shows to download, about %.1f hours at %ds apart"
          % (time.strftime("%F %T"), len(jobs), distinct, distinct * delay / 3600, delay), flush=True)
    got, done, fails, downloads = {}, 0, 0, 0
    for kind, i, dest in jobs:
        if os.path.exists(dest):
            continue
        key = (kind, i)
        if dry_run:
            print("[would save] %s  (TMDb %s/%s)" % (dest, kind, i))
            continue
        if key in got:                              # a copy of one already fetched: no wait
            if got[key]:
                shutil.copyfile(got[key], dest + ".part")
                os.replace(dest + ".part", dest)
                done += 1
                print("[copied] %s" % dest, flush=True)
            continue
        if limit and downloads >= limit:
            break
        if downloads:
            time.sleep(delay)
        downloads += 1
        try:
            url = get_tv_poster(i) if kind == "tv" else get_movie_poster({"id": int(i)})
            if not url:
                got[key] = None
                print("[none]  no poster on TMDb for %s/%s (%s)" % (kind, i, dest), flush=True)
                continue
            save(url, os.path.dirname(dest), os.path.basename(dest))
            got[key] = dest
            done += 1
            print("[saved] %s" % dest, flush=True)
        except Exception as e:                      # network trouble: note it, carry on
            fails += 1
            got.pop(key, None)
            print("[error] %s: %s" % (dest, e), flush=True)
            if fails >= 10 and not done:
                print("too many errors in a row; stopping", flush=True)
                break
    print("%s done: %d pictures added, %d downloads, %d errors"
          % (time.strftime("%F %T"), done, downloads, fails), flush=True)


def save(url, folder, name="poster.jpg"):
    dest = os.path.join(folder, name)
    if os.path.exists(dest):
        return dest + " (already there, left alone)"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(r.content)
    os.replace(tmp, dest)
    return dest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Find a movie's poster and title art on TMDb.")
    ap.add_argument("title", nargs="?", default="Inception")
    ap.add_argument("year", nargs="?")
    ap.add_argument("--size", default="w780", help="poster size: w342, w500, w780 or original")
    ap.add_argument("--save", metavar="FOLDER", help="download the poster to FOLDER/poster.jpg")
    ap.add_argument("--library", metavar="ROOT", help="add posters across a whole library")
    ap.add_argument("--delay", type=int, default=60, help="seconds between downloads (library)")
    ap.add_argument("--limit", type=int, default=0, help="stop after N downloads (library)")
    ap.add_argument("--dry-run", action="store_true", help="list what it would save (library)")
    a = ap.parse_args()
    if a.library:
        run_library(a.library, a.delay, a.limit, a.dry_run)
        raise SystemExit

    movie = find_movie(a.title, a.year)
    if not movie:
        raise SystemExit("No match on TMDb for %r" % a.title)
    print("Movie:", movie["title"], "(%s)" % (movie.get("release_date") or "")[:4],
          "- TMDb movie/%d" % movie["id"])
    poster = get_movie_poster(movie, size=a.size)
    print("Poster URL:", poster)
    print("Title Art URL:", get_movie_title_art(movie))
    if a.save and poster:
        print("Saved:", save(poster, a.save))
