#!/usr/bin/env python3
"""find_art.py - find a movie's poster and title art (logo) on TMDb.

    python3 find_art.py "Inception"
    python3 find_art.py "Rear Window" 1954
    python3 find_art.py "Rear Window" 1954 --save "/buffalo/Videos/ Browse/Rear Window (1954)"

--save downloads the poster as poster.jpg into that folder (never overwrites one that's
there), where Popcorn Pi shows it.

Library mode: a poster for every video that has a cast file from find_actors.py (it holds
the TMDb id, so no searching) and no picture yet:

    python3 find_art.py --library /buffalo/Videos [--delay 60] [--limit N] [--dry-run]

  movies  -> "<video name>.jpg" next to the video (safe in folders holding many movies)
  TV      -> one poster.jpg in a folder whose videos are all from that show
Waits --delay seconds between downloads; copies of the same movie reuse the one already
fetched. Never overwrites a picture, so it can be stopped and run again any time.

Each library run first removes orphaned posters: pictures this script made (listed in
~/.cache/find_art/made.txt) whose video is gone. Pictures it didn't make are never touched.
If more than 50 look orphaned (say a drive is half-mounted), it removes none and says so.
--no-cleanup skips this step; --dry-run only lists them. Removals: ~/orphans_removed.txt
"""
import argparse
import fcntl
import os
import re
import shutil
import time

import requests

try:                                   # screenshot-sheet check (needs Pillow); same folder
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from sheet_detect import is_sheet
except ImportError:
    is_sheet = None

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
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts",
             ".webm", ".flv", ".divx", ".3gp", ".ogv", ".vob"}
SKIP_DIRS = {"homemovies", "backups", "lost+found", "@eadir", "sample", "samples", "featurettes", "extras"}


SHEETS = os.path.expanduser("~/.cache/find_art/sheets.json")     # verdicts, by path+size+mtime
SHEET_LOG = os.path.expanduser("~/find_art_sheets.txt")
MAX_SHEETS = 30                        # renamed out of the way per run, at most


def sheet_verdicts():
    try:
        import json
        with open(SHEETS) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_verdicts(v):
    import json
    tmp = SHEETS + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(v, fh)
    os.replace(tmp, SHEETS)


def looks_like_sheet(path, verdicts):
    """True if the picture is a grid of screenshots that came with a download."""
    if is_sheet is None:
        return False
    try:
        st = os.stat(path)
    except OSError:
        return False
    k = "%s|%d|%d" % (path, st.st_size, int(st.st_mtime))
    if k not in verdicts:
        verdicts[k] = bool(is_sheet(path)[0])
    return verdicts[k]


def library_jobs(root):
    """(kind, tmdb id, destination, sheet) for every video with a cast file and no picture.
    sheet: a screenshot sheet named like the video (from the download) that the real
    poster replaces; it's renamed to <name>.screens.jpg, not deleted."""
    jobs = []
    verdicts = sheet_verdicts()
    made = set(made_pictures())
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.strip().lower() not in SKIP_DIRS)
        low = {f.lower() for f in files}
        videos = {os.path.splitext(f)[0] for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT}
        has_img = lambda stem: any(stem.lower() + e in low for e in IMAGE_EXT)
        has_folder_img = any(b + e in low for b in ("poster", "folder", "cover") for e in IMAGE_EXT)
        here = []
        for f in sorted(files):
            p = os.path.join(d, f)
            if not f.endswith(".actors.txt") or f.startswith(".") or os.path.islink(p):
                continue
            if f[:-len(".actors.txt")] not in videos:       # cast file left behind by a removed video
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
            jobs.append(("tv", here[0][1], os.path.join(d, "poster.jpg"), None))
            continue
        for kind, i, stem in here:
            if kind == "tv" and has_folder_img:
                continue
            if not has_img(stem):
                jobs.append((kind, i, os.path.join(d, stem + ".jpg"), None))
                continue
            own = [f for f in files if f.lower() in {stem.lower() + e for e in IMAGE_EXT}]
            if kind == "movie" and own and os.path.join(d, own[0]) not in made \
                    and looks_like_sheet(os.path.join(d, own[0]), verdicts):
                jobs.append((kind, i, os.path.join(d, stem + ".jpg"), os.path.join(d, own[0])))
    try:
        save_verdicts(verdicts)
    except OSError:
        pass
    return jobs


MADE = os.path.expanduser("~/.cache/find_art/made.txt")       # every picture this script saved
ORPHAN_LOG = os.path.expanduser("~/orphans_removed.txt")
MAX_CLEAN = 50                                                # more than this looks like a mount problem


def record(dest):
    os.makedirs(os.path.dirname(MADE), exist_ok=True)
    with open(MADE, "a", encoding="utf-8") as fh:
        fh.write(dest + "\n")


def made_pictures():
    """Pictures this script made: those in MADE plus every [saved]/[copied] line in ~/find_art.log."""
    found = []
    for logname in ("~/find_art.log", "~/get_art.log"):      # get_art.log: this script's old name
        try:
            for line in open(os.path.expanduser(logname), encoding="utf-8", errors="replace"):
                m = re.match(r"\[(saved|copied)\] (.+)$", line.rstrip("\n"))
                if m:
                    found.append(m.group(2))
        except OSError:
            pass
    try:
        found += [l.rstrip("\n") for l in open(MADE, encoding="utf-8") if l.strip()]
    except OSError:
        pass
    return list(dict.fromkeys(found))


def is_orphan(pic):
    """True if the video this picture belongs to is gone."""
    d, name = os.path.split(pic)
    try:
        files = os.listdir(d)
    except OSError:
        return False                                          # folder unreadable: leave it
    vids = [f for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT]
    if name == "poster.jpg":                                  # a TV show's folder poster
        return not vids
    stem = os.path.splitext(name)[0]
    return not any(os.path.splitext(f)[0] == stem for f in vids)


def clean_orphans(root, dry_run):
    if not os.path.isdir(root):
        print("%s: %s isn't there; skipping orphan clean-up" % (time.strftime("%F %T"), root))
        return
    root = os.path.abspath(root) + os.sep
    pics = made_pictures()
    keep = [p for p in pics if os.path.exists(p)]             # forget ones already gone
    orphans = [p for p in keep if p.startswith(root) and is_orphan(p)]
    if len(orphans) > MAX_CLEAN:
        print("%s: %d posters look orphaned, more than %d; removing none (is a drive missing?)"
              % (time.strftime("%F %T"), len(orphans), MAX_CLEAN), flush=True)
        return
    for p in orphans:
        if dry_run:
            print("[would remove orphan] %s" % p)
            continue
        try:
            os.remove(p)
            print("[removed orphan] %s" % p, flush=True)
            with open(ORPHAN_LOG, "a", encoding="utf-8") as fh:
                fh.write("%s\tremoved\t%s\tfind_art.py\n" % (time.strftime("%F %T"), p))
        except OSError as e:
            print("[error] can't remove %s: %s" % (p, e), flush=True)
    if not dry_run:
        gone = set(orphans)
        os.makedirs(os.path.dirname(MADE), exist_ok=True)
        with open(MADE + ".tmp", "w", encoding="utf-8") as fh:
            fh.writelines(p + "\n" for p in keep if p not in gone)
        os.replace(MADE + ".tmp", MADE)
    print("%s: orphaned posters %s: %d" % (time.strftime("%F %T"),
          "found" if dry_run else "removed", len(orphans)), flush=True)


def run_library(root, delay, limit, dry_run, cleanup=True):
    # one library run at a time (the daily cron job and a manual run never overlap)
    lock_path = os.path.expanduser("~/.cache/find_art.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock = open(lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("%s: another poster run is still going; leaving it to finish" % time.strftime("%F %T"))
        return
    if cleanup:
        clean_orphans(root, dry_run)
    jobs = library_jobs(root)
    distinct = len({(k, i) for k, i, *_ in jobs})
    sheets = sum(1 for j in jobs if j[3])
    if sheets:
        print("%s: %d of them replace screenshot sheets that came with downloads"
              % (time.strftime("%F %T"), sheets), flush=True)
    print("%s: %d pictures to add, %d different movies/shows to download, about %.1f hours at %ds apart"
          % (time.strftime("%F %T"), len(jobs), distinct, distinct * delay / 3600, delay), flush=True)
    got, done, fails, downloads, moved = {}, 0, 0, 0, 0
    for kind, i, dest, sheet in jobs:
        key = (kind, i)
        if dry_run:
            print("[would save] %s  (TMDb %s/%s)%s" % (dest, kind, i,
                  "  replacing screenshot sheet %s" % os.path.basename(sheet) if sheet else ""))
            continue
        if sheet:                                   # move the sheet aside, keep it
            if moved >= MAX_SHEETS:
                continue
            root_, ext = os.path.splitext(sheet)
            aside = root_ + ".screens" + ext
            if os.path.exists(aside):
                continue
            try:
                os.rename(sheet, aside)
            except OSError as e:
                print("[error] %s: %s" % (sheet, e), flush=True)
                continue
            moved += 1
            with open(SHEET_LOG, "a") as fh:
                fh.write("%s renamed screenshot sheet %s -> %s\n" % (time.strftime("%F %T"), sheet, aside))
            print("[sheet] %s -> %s" % (sheet, os.path.basename(aside)), flush=True)
        if os.path.exists(dest):
            continue
        if key in got and (got[key] is None or os.path.exists(got[key])):   # a copy of one already fetched
            if got[key]:
                try:
                    shutil.copyfile(got[key], dest + ".part")
                    os.replace(dest + ".part", dest)
                    record(dest)
                    done += 1
                    print("[copied] %s" % dest, flush=True)
                except OSError as e:
                    print("[error] %s: %s" % (dest, e), flush=True)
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
            record(dest)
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
    ap.add_argument("--no-cleanup", action="store_true", help="don't remove orphaned posters (library)")
    a = ap.parse_args()
    if a.library:
        run_library(a.library, a.delay, a.limit, a.dry_run, cleanup=not a.no_cleanup)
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
