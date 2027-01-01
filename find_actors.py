#!/usr/bin/env python3
"""find_actors.py - write a cast list next to each video.

For every video under the given folder that has no "<video name>.actors.txt" yet,
guess the title (and year, or SxxEyy for TV) from the file or folder name, look it
up on TMDb (The Movie Database) and write the cast to "<video name>.actors.txt":

    # Actors: Napoleon Dynamite (2004) - TMDb movie/8193
    # Video: Napoleon.Dynamite.2004.1080p.BrRip.x264.YIFY.mp4
    # Director: Jared Hess
    Jon Heder (as Napoleon Dynamite)
    ...

"# Director: (none on TMDb)" marks a file whose director TMDb doesn't know.

--add-directors goes through existing cast files instead and adds the "# Director:"
line to those that lack it, using the TMDb id in their first line; the cast lines
are kept exactly as they are. It never overwrites a cast file. Videos it can't match
confidently are listed in ~/actors_unmatched.txt and retried after RETRY_DAYS days.

Each run first removes orphaned cast files: ones whose video (same name, or the file named
on their "# Video:" line) is no longer in the folder. If more than 50 look orphaned (say a
drive is half-mounted), it removes none and says so. --no-cleanup skips this step;
--dry-run only lists them. Removals are listed in ~/orphans_removed.txt.

--filmographies stores, for the top-billed actors and the directors of every matched movie,
the other films they were in or directed (from TMDb), so Popcorn Pi can list them under the
person even when they aren't in the library. One file, ~/.cache/find_actors/filmographies.json; each movie's cast and each
actor's films are refreshed after REFRESH_DAYS days. The cast files aren't changed. It also
saves those actors' TMDb photos (185 px wide) as ~/.cache/find_actors/photos/<person id>.jpg;
--no-photos skips that.

Usage:  find_actors.py /buffalo/Videos [--dry-run] [--limit N] [--retry-skipped] [--no-cleanup]
        find_actors.py /buffalo/Videos --filmographies [--top 10] [--limit N] [--dry-run]
        find_actors.py --ignore VIDEO             (never look this video up; listed in
                                                   ~/actors_ignore.txt)
        find_actors.py --set VIDEO movie/9506     (or tv/ID: fix a wrong or missing match by hand;
                                                   replaces that video's cast file)
        find_actors.py /buffalo/Videos --add-directors [--dry-run] [--limit N]
API key: ~/.tmdb_api_key (TMDb v3 key, or a v4 read token).
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts",
             ".webm", ".flv", ".divx", ".vob", ".3gp"}
SKIP_DIRS = {"homemovies", "backups", "lost+found", "@eadir", "sample", "samples", "featurettes",
             "extras", "subs", "subtitles"}
HOME = os.path.expanduser("~")
KEY_FILE = os.path.join(HOME, ".tmdb_api_key")
UNMATCHED = os.path.join(HOME, "actors_unmatched.txt")
STATE = os.path.join(HOME, ".cache", "find_actors", "skipped.json")
RETRY_DAYS = 30
IGNORE = os.path.join(HOME, "actors_ignore.txt")      # videos never to look up, one path a line
ORPHAN_LOG = os.path.join(HOME, "orphans_removed.txt")
MAX_CLEAN = 50                       # more orphans than this looks like a mount problem
MIN_SIZE = 20 * 1024 * 1024          # ignore clips/samples under 20 MB
FILMO = os.path.join(HOME, ".cache", "find_actors", "filmographies.json")
REFRESH_DAYS = 30                    # re-fetch a movie's cast / an actor's films after this
FILMO_TOP = 10                       # actors per movie whose films are stored
PHOTOS = os.path.join(HOME, ".cache", "find_actors", "photos")
PHOTO_URL = "https://image.tmdb.org/t/p/w185"
# credits that aren't acting roles in a film: appearances as themselves, archive clips, voice-only
# narration of documentaries, and so on
NOT_A_ROLE = re.compile(r"^(self|himself|herself|themselves|narrator)\b|archive (footage|sound|recording)|"
                        r"\(uncredited\)", re.I)
API = "https://api.themoviedb.org/3"

# Words that end the title part of a release name.
JUNK = re.compile(
    r"\b(2160p|1080p|1080i|720p|576p|480p|360p|4k|uhd|hdr|hdr10|dv|bluray|blu ray|brrip|"
    r"bdrip|bd|webrip|web dl|webdl|web|hdrip|dvdrip|dvdscr|dvd|hdtv|pdtv|tvrip|vhsrip|"
    r"remux|x264|x265|h264|h 264|h265|h 265|hevc|avc|xvid|divx|10bit|8bit|aac|aac2|aac5|"
    r"ac3|dts|dd5|ddp5|truehd|atmos|5 1|7 1|6ch|2ch|yify|yts|rarbg|galaxyrg|extended|"
    r"unrated|remastered|directors cut|theatrical|proper|repack|internal|limited|"
    r"multi|dual audio|eng|english|subs|leaked|complete|full movie|free full movies)\b", re.I)
YEAR = re.compile(r"(?<!\d)(19[2-9]\d|20[0-4]\d)(?!\d)")
EPISODE = re.compile(r"\b[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})\b|\b(\d{1,2})x(\d{2})\b")


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- TMDb client
class TMDb:
    def __init__(self, key):
        self.key = key.strip()
        self.bearer = self.key.startswith("eyJ")
        self.last = 0.0

    def get(self, path, **params):
        if not self.bearer:
            params["api_key"] = self.key
        url = API + path + "?" + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json"}
        if self.bearer:
            headers["Authorization"] = "Bearer " + self.key
        for attempt in range(4):
            wait = 0.05 - (time.time() - self.last)     # stay well under TMDb's rate limit
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                            timeout=20) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code == 429 or e.code >= 500:
                    time.sleep(int(e.headers.get("Retry-After", "2")) + attempt)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 + attempt * 3)
        raise RuntimeError("TMDb not answering: " + path)


# ---------------------------------------------------------------- name parsing
def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s.lower().replace("&", " and "))
    return re.sub(r"^(the|a|an) ", "", s.strip())


def parse_name(name):
    """'Rear.Window.1954.1080p.Bluray.x265' -> ('Rear Window', 1954, None)
       'Game.of.Thrones.S07.E06.720p'      -> ('Game of Thrones', None, (7, 6))"""
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", name)          # [YTS.MX], {inyd}
    s = re.sub(r"[._]+", " ", s)
    ep = None
    m = EPISODE.search(s)
    if m:
        season, episode = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        ep = (int(season), int(episode))
        s = s[:m.start()]
    year = None
    lead = re.match(r"\s*(19[2-9]\d|20[0-4]\d)\s+-\s+", s)      # "1997 - VeggieTales - Josh ..."
    if lead:
        year = int(lead.group(1))
        s = s[lead.end():]
    years = [] if year else list(YEAR.finditer(s))
    # the year is the last 4-digit year that isn't the very start of the title ("2012", "1917")
    for y in reversed(years):
        if y.start() > 0:
            year = int(y.group(1))
            s = s[:y.start()]
            break
    j = JUNK.search(s)
    if j and j.start() > 0:
        s = s[:j.start()]
    s = re.sub(r"\([^)]*\)", " ", s)                         # leftover (…)
    s = re.sub(r"\s*-\s*$|^\s*-\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -([,")
    return s, year, ep


_folder_cache = {}


def release_folder(d):
    if d not in _folder_cache:
        try:
            n = sum(1 for f in os.listdir(d) if os.path.splitext(f)[1].lower() in VIDEO_EXT)
            subdirs = sum(1 for f in os.listdir(d) if os.path.isdir(os.path.join(d, f)))
        except OSError:
            n, subdirs = 99, 99
        _folder_cache[d] = n <= 3 and subdirs <= 3
    return _folder_cache[d]


def candidates(path):
    """Names to try, best first: the file name, then its folder (release folders often
    hold the clean name, e.g. 'Forrest Gump (1994)/movie.mkv')."""
    stem = os.path.splitext(os.path.basename(path))[0]
    folder = os.path.basename(os.path.dirname(path))
    out = []
    t, y, ep = parse_name(stem)
    out.append((t, y, ep))
    ft, fy, fep = parse_name(folder)
    # only a folder that holds one film (or one show's episodes) names its video;
    # collection folders like "Browse" or "kids shows" don't
    if not release_folder(os.path.dirname(path)):
        return [c for c in out if len(norm(c[0])) >= 2]
    if ft and norm(ft) != norm(t):
        out.append((ft, fy or y, fep or ep))
    elif fy and not y:
        out.append((t, fy, ep))
    return [c for c in out if len(norm(c[0])) >= 2]


# ---------------------------------------------------------------- matching
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}


def sequel(s):
    """The sequel number written in a normalised title: 'rocky iv' -> 4, 'jaws 3 d' -> 3,
    'back to the future part ii' -> 2; None if it has none ('rocky balboa').
    Numbers after 'season', 'volume', 'episode', 'disc' or 'cd' don't count."""
    w = s.split()
    for prev, tok in zip(w, w[1:]):
        if prev in ("season", "volume", "vol", "episode", "ep", "disc", "cd"):
            continue
        if tok in ROMAN:
            return ROMAN[tok]
        if tok.isdigit() and len(tok) == 1:
            return int(tok)
    return None


def score(query, year, title, date):
    q, t = norm(query), norm(title)
    # "Rocky I" is not "Rocky IV", "Drunken Master II" is not "Drunken Master III"
    sq, st = sequel(q), sequel(t)
    if sq is not None and st is not None and sq != st:
        return 0.0
    r = difflib.SequenceMatcher(None, q, t).ratio()
    # "Borat Subsequent Moviefilm" vs "Borat Subsequent Moviefilm: Delivery of ..."
    short, long_ = sorted((q, t), key=len)
    if len(short.split()) >= 2 and (long_ + " ").startswith(short + " "):
        r = max(r, 0.9)
    ry = int(date[:4]) if date and date[:4].isdigit() else None
    if year and ry:
        if abs(year - ry) > 1:
            return 0.0
        r += 0.1 if year == ry else 0.0
    return r


def best_match(results, query, year, title_keys, date_key, need):
    best, best_s = None, 0.0
    for res in results[:10]:
        # a placeholder entry (no release date, no votes) is never the real film or show;
        # misspelled titles like "Anger Managment" otherwise match one exactly
        if not res.get(date_key) and not res.get("vote_count"):
            continue
        s = max(score(query, year, res.get(k) or "", res.get(date_key) or "") for k in title_keys)
        if s > best_s:
            best, best_s = res, s
    # without a year a near-exact title is required; with one, a close title
    return best if best and best_s >= (need if year else max(need, 0.92)) else None


def find_movie(db, title, year):
    for params in ({"query": title, "year": year} if year else None, {"query": title}):
        if not params:
            continue
        r = db.get("/search/movie", include_adult="false", **params) or {}
        m = best_match(r.get("results", []), title, year, ("title", "original_title"),
                       "release_date", 0.82)
        if m:
            return m
    return None


def find_show(db, title, year):
    r = db.get("/search/tv", query=title) or {}
    return best_match(r.get("results", []), title, year, ("name", "original_name"),
                      "first_air_date", 0.82)


def cast_lines(cast):
    out, seen = [], set()
    for c in cast:
        name = (c.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        ch = (c.get("character") or "").strip()
        if not ch and c.get("roles"):
            ch = (c["roles"][0].get("character") or "").strip()
        out.append("%s (as %s)" % (name, ch) if ch else name)
    return out


NO_DIRECTOR = "(none on TMDb)"


def director_names(crew):
    out = []
    for c in crew or []:
        n = (c.get("name") or "").strip()
        if c.get("job") == "Director" and n and n not in out:
            out.append(n)
    return out


def director_line(names):
    return "# Director: " + (", ".join(names) if names else NO_DIRECTOR)


def lookup(db, path):
    """(header, lines, directors) or (None, reason, None)."""
    reason = None
    for title, year, ep in candidates(path):
        if ep:
            show = find_show(db, title, year)
            if not show:
                reason = "no confident TV match for '%s'" % title
                continue
            sy = (show.get("first_air_date") or "")[:4]
            s, e = ep
            cr = db.get("/tv/%d/season/%d/episode/%d/credits" % (show["id"], s, e))
            if cr and (cr.get("cast") or cr.get("guest_stars")):
                lines = cast_lines((cr.get("cast") or []) + (cr.get("guest_stars") or []))
                dirs = director_names(cr.get("crew"))
                what = "S%02dE%02d - episode cast incl. guest stars" % (s, e)
            else:
                cr = db.get("/tv/%d/aggregate_credits" % show["id"]) or {}
                lines = cast_lines(cr.get("cast") or [])
                dirs = []                       # a whole series has no single director
                what = "S%02dE%02d - series cast (no episode cast on TMDb)" % (s, e)
            if lines:
                return ("%s (%s) %s - TMDb tv/%d" % (show["name"], sy, what, show["id"]), lines, dirs)
            reason = "no cast on TMDb for '%s'" % show["name"]
            continue
        mv = find_movie(db, title, year)
        if not mv:
            reason = "no confident movie match for '%s'%s" % (title, " (%d)" % year if year else "")
            continue
        cr = db.get("/movie/%d/credits" % mv["id"]) or {}
        lines = cast_lines(cr.get("cast") or [])
        if lines:
            my = (mv.get("release_date") or "")[:4]
            return ("%s (%s) - TMDb movie/%d" % (mv["title"], my, mv["id"]), lines,
                    director_names(cr.get("crew")))
        reason = "no cast on TMDb for '%s'" % mv["title"]
    return None, reason or "couldn't read a title from the name", None


def header_directors(db, header):
    """Directors for an existing cast file, from the TMDb id in its first line.
    None if the line can't be read."""
    m = re.search(r"TMDb movie/(\d+)", header)
    if m:
        cr = db.get("/movie/%s/credits" % m.group(1)) or {}
        return director_names(cr.get("crew"))
    m = re.search(r"S(\d+)E(\d+) - (episode|series) cast.* - TMDb tv/(\d+)", header)
    if m:
        if m.group(3) == "series":
            return []
        cr = db.get("/tv/%s/season/%d/episode/%d/credits"
                    % (m.group(4), int(m.group(1)), int(m.group(2)))) or {}
        return director_names(cr.get("crew"))
    return None


def add_directors(db, root, dry_run, limit):
    """Add the '# Director:' line to existing cast files that lack it."""
    done = skipped = errors = had = looked = 0
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.strip().lower() not in SKIP_DIRS)
        for f in sorted(files):
            p = os.path.join(d, f)
            if not f.endswith(".actors.txt") or f.startswith(".") or os.path.islink(p):
                continue
            try:
                with open(p, encoding="utf-8") as fh:
                    lines = fh.read().split("\n")
            except (OSError, UnicodeDecodeError) as e:
                errors += 1
                log("[error] can't read %s: %s" % (p, e))
                continue
            if any(l.startswith("# Director:") for l in lines):
                had += 1
                continue
            if limit and looked >= limit:
                break
            looked += 1
            try:
                names = header_directors(db, lines[0])
            except Exception as e:
                log("[error] TMDb lookup failed (%s); stopping this run" % e)
                errors += 1
                return done, skipped, errors, had
            if names is None:
                skipped += 1
                log("[skip]  %s  (no TMDb id in its first line)" % p)
                continue
            at = 2 if len(lines) > 1 and lines[1].startswith("# Video:") else 1
            new = lines[:at] + [director_line(names)] + lines[at:]
            if dry_run:
                log("[would add] %s  %s" % (p, director_line(names)))
                done += 1
                continue
            tmp = os.path.join(d, ".%s.tmp" % f)
            try:
                st = os.stat(p)
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(new))
                os.chmod(tmp, st.st_mode & 0o7777)
                os.utime(tmp, (st.st_atime, st.st_mtime))      # keep the file's date
                os.replace(tmp, p)
                done += 1
            except OSError as e:
                errors += 1
                log("[error] can't update %s: %s" % (p, e.strerror or e))
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        else:
            continue
        break
    return done, skipped, errors, had


# ---------------------------------------------------------------- files
def videos(root):
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.strip().lower() not in SKIP_DIRS)
        for f in sorted(files):
            if os.path.splitext(f)[1].lower() in VIDEO_EXT and not f.startswith("."):
                p = os.path.join(d, f)
                try:
                    if os.path.getsize(p) >= MIN_SIZE and not re.search(r"\bsample\b", f, re.I):
                        yield p
                except OSError:
                    pass


def orphan_cast_files(root):
    """Cast files whose video is no longer next to them."""
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.strip().lower() not in SKIP_DIRS)
        stems = {os.path.splitext(f)[0] for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT}
        for f in sorted(files):
            p = os.path.join(d, f)
            if not f.endswith(".actors.txt") or f.startswith(".") or os.path.islink(p):
                continue
            if f[:-len(".actors.txt")] in stems:
                continue
            try:                                   # the "# Video:" line may name it differently
                with open(p, encoding="utf-8", errors="replace") as fh:
                    named = [l[len("# Video:"):].strip() for l in (fh.readline(), fh.readline())
                             if l.startswith("# Video:")]
            except OSError:
                continue
            if named and named[0] in files:
                continue
            yield p


def clean_orphans(root, dry_run):
    if not os.path.isdir(root):
        log("%s isn't there; skipping orphan clean-up" % root)
        return
    orphans = list(orphan_cast_files(root))
    if len(orphans) > MAX_CLEAN:
        log("%s: %d cast files look orphaned, more than %d; removing none (is a drive missing?)"
            % (time.strftime("%F %T"), len(orphans), MAX_CLEAN))
        return
    for p in orphans:
        if dry_run:
            log("[would remove orphan] %s" % p)
            continue
        try:
            os.remove(p)
            log("[removed orphan] %s" % p)
            with open(ORPHAN_LOG, "a", encoding="utf-8") as fh:
                fh.write("%s\tremoved\t%s\tfind_actors.py\n" % (time.strftime("%F %T"), p))
        except OSError as e:
            log("[error] can't remove %s: %s" % (p, e.strerror or e))
    log("%s: orphaned cast files %s: %d" % (time.strftime("%F %T"),
        "found" if dry_run else "removed", len(orphans)))


def out_path(video):
    return os.path.splitext(video)[0] + ".actors.txt"


def write_new(path, text):
    """Write only if the file doesn't exist; never overwrite."""
    tmp = os.path.join(os.path.dirname(path), ".%s.tmp" % os.path.basename(path))
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    try:
        os.link(tmp, path)            # fails if path exists
    finally:
        os.unlink(tmp)


def load_state():
    try:
        with open(STATE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(st, fh)
    os.replace(tmp, STATE)


def ignored():
    try:
        return {l.rstrip("\n") for l in open(IGNORE, encoding="utf-8") if l.strip()}
    except OSError:
        return set()


def set_by_hand(db, video, ref):
    """Write a video's cast file from a TMDb id given by hand (replaces the old one)."""
    m = re.fullmatch(r"(movie|tv)/(\d+)", ref.strip())
    if not m or not os.path.isfile(video):
        sys.exit("usage: --set VIDEO movie/ID (or tv/ID); VIDEO must be a video file")
    kind, i = m.group(1), int(m.group(2))
    info = db.get("/%s/%d" % (kind, i))
    if not info:
        sys.exit("TMDb has no %s/%d" % (kind, i))
    if kind == "movie":
        cr = db.get("/movie/%d/credits" % i) or {}
        name, date, dirs = info.get("title"), info.get("release_date") or "", director_names(cr.get("crew"))
    else:
        cr = db.get("/tv/%d/aggregate_credits" % i) or {}
        name, date, dirs = info.get("name"), info.get("first_air_date") or "", []
    lines = cast_lines(cr.get("cast") or [])
    if not lines:
        sys.exit("TMDb has no cast for %s (%s/%d)" % (name, kind, i))
    header = "%s (%s) - TMDb %s/%d" % (name, date[:4], kind, i)
    dest = out_path(video)
    old = None
    if os.path.exists(dest):
        with open(dest, encoding="utf-8", errors="replace") as fh:
            old = fh.readline().strip()
    tmp = os.path.join(os.path.dirname(dest), ".%s.tmp" % os.path.basename(dest))
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Actors: %s\n# Video: %s\n%s\n%s\n" % (header, os.path.basename(video),
                                                       director_line(dirs), "\n".join(lines)))
    os.replace(tmp, dest)
    st = load_state()
    if st.pop(video, None) is not None:
        save_state(st)
    log("%s [set by hand] %s  (%d actors; %s)%s" % (time.strftime("%F %T"), dest, len(lines), header,
        "\n          replaced: %s" % old if old else ""))


# ---------------------------------------------------------------- filmographies
def library_movie_ids(root):
    """TMDb movie ids from the first line of every cast file under root."""
    ids = set()
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.strip().lower() not in SKIP_DIRS)
        for f in files:
            if not f.endswith(".actors.txt") or f.startswith("."):
                continue
            p = os.path.join(d, f)
            if os.path.islink(p):
                continue
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    m = re.search(r"TMDb movie/(\d+)", fh.readline())
            except OSError:
                continue
            if m:
                ids.add(m.group(1))
    return ids


def load_filmo():
    try:
        with open(FILMO, encoding="utf-8") as fh:
            f = json.load(fh)
        if f.get("version") == 1:
            return f
    except (OSError, ValueError):
        pass
    return {"version": 1, "movies": {}, "people": {}}


def save_filmo(f):
    os.makedirs(os.path.dirname(FILMO), exist_ok=True)
    f["saved"] = int(time.time())
    tmp = FILMO + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(f, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, FILMO)


def person_films(cr):
    """[[movie id, title, year or None, character], ...] - acting roles only, newest first."""
    out, seen = [], set()
    for c in (cr or {}).get("cast") or []:
        mid, title = c.get("id"), (c.get("title") or "").strip()
        ch = (c.get("character") or "").strip()
        if not mid or not title or mid in seen or NOT_A_ROLE.search(ch):
            continue
        seen.add(mid)
        y = (c.get("release_date") or "")[:4]
        out.append([mid, title, int(y) if y.isdigit() else None, ch])
    out.sort(key=lambda x: -(x[2] or 0))
    return out


def person_directed(cr):
    """[[movie id, title, year or None], ...] - films they directed, newest first."""
    out, seen = [], set()
    for c in (cr or {}).get("crew") or []:
        mid, title = c.get("id"), (c.get("title") or "").strip()
        if c.get("job") != "Director" or not mid or not title or mid in seen:
            continue
        seen.add(mid)
        y = (c.get("release_date") or "")[:4]
        out.append([mid, title, int(y) if y.isdigit() else None])
    out.sort(key=lambda x: -(x[2] or 0))
    return out


def download_photos(f, want):
    """Save each wanted actor's TMDb photo once, as PHOTOS/<person id>.jpg."""
    os.makedirs(PHOTOS, exist_ok=True)
    got = fails = 0
    for pid in sorted(want, key=int):
        path = (f["people"].get(pid) or {}).get("photo")
        dest = os.path.join(PHOTOS, pid + ".jpg")
        if not path or os.path.exists(dest):
            continue
        time.sleep(0.05)
        try:
            with urllib.request.urlopen(PHOTO_URL + path, timeout=20) as r:
                data = r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            fails += 1
            if fails >= 20:
                log("[error] photo downloads failing (%s); the rest next run" % e)
                break
            continue
        if data[:3] != b"\xff\xd8\xff":          # not a JPEG
            continue
        tmp = dest + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, dest)
        got += 1
        if got % 500 == 0:
            log("  %d photos" % got)
    return got


def filmographies(db, root, top, dry_run, limit, photos=True):
    f = load_filmo()
    now = time.time()
    old = now - REFRESH_DAYS * 86400
    ids = library_movie_ids(root)
    log("%d movies with a TMDb id; %d movies and %d actors already stored"
        % (len(ids), len(f["movies"]), len(f["people"])))
    fetched = errors = 0

    def budget():
        return not limit or fetched < limit

    # 1. each library movie's top-billed cast and directors, with TMDb person ids
    # (movies stored before directors were added are fetched again)
    todo = [i for i in sorted(ids) if f["movies"].get(i, {}).get("t", 0) < old
            or "directors" not in f["movies"][i]]
    log("movie casts to fetch: %d" % len(todo))
    for n, mid in enumerate(todo, 1):
        if not budget():
            break
        if dry_run:
            fetched += 1
            continue
        try:
            cr = db.get("/movie/%s/credits" % mid)
        except Exception as e:
            log("[error] TMDb: %s; stopping, the rest next run" % e)
            errors += 1
            break
        fetched += 1
        cast = sorted((cr or {}).get("cast") or [], key=lambda c: c.get("order", 999))
        f["movies"][mid] = {"t": int(now), "people": [[c["id"], c.get("name") or ""]
                                                      for c in cast[:top] if c.get("id")],
                            "directors": [[c["id"], c.get("name") or ""]
                                          for c in (cr or {}).get("crew") or []
                                          if c.get("job") == "Director" and c.get("id")]}
        if n % 100 == 0:
            save_filmo(f)
            log("  %d/%d movie casts" % (n, len(todo)))

    # 2. each of those people's films (acted in; and directed, for the directors)
    want, dirs = {}, set()
    for mid in ids:
        mv = f["movies"].get(mid, {})
        for pid, name in mv.get("people", []):
            want[str(pid)] = name
        for pid, name in mv.get("directors", []):
            want.setdefault(str(pid), name)
            dirs.add(str(pid))
    todo = [p for p in sorted(want, key=int) if f["people"].get(p, {}).get("t", 0) < old
            or (p in dirs and "directed" not in f["people"][p])]
    log("actors and directors: %d (%d directors); filmographies to fetch: %d"
        % (len(want), len(dirs), len(todo)))
    for n, pid in enumerate(todo, 1):
        if not budget() or errors:
            break
        if dry_run:
            fetched += 1
            continue
        try:
            info = db.get("/person/%s" % pid, append_to_response="movie_credits") or {}
        except Exception as e:
            log("[error] TMDb: %s; stopping, the rest next run" % e)
            errors += 1
            break
        fetched += 1
        f["people"][pid] = {"t": int(now), "name": want[pid], "photo": info.get("profile_path"),
                            "films": person_films(info.get("movie_credits")),
                            "directed": person_directed(info.get("movie_credits"))}
        if n % 200 == 0:
            save_filmo(f)
            log("  %d/%d filmographies" % (n, len(todo)))

    # 3. photos: actors stored before photos were added need their photo's address first
    if photos and not dry_run and not errors:
        need = [p for p in sorted(want, key=int) if p in f["people"] and "photo" not in f["people"][p]]
        if need:
            log("photo addresses to fetch: %d" % len(need))
        for n, pid in enumerate(need, 1):
            if not budget():
                break
            try:
                info = db.get("/person/%s" % pid) or {}
            except Exception as e:
                log("[error] TMDb: %s; stopping, the rest next run" % e)
                errors += 1
                break
            fetched += 1
            f["people"][pid]["photo"] = info.get("profile_path")
            if n % 500 == 0:
                save_filmo(f)
                log("  %d/%d photo addresses" % (n, len(need)))
        save_filmo(f)
        got = download_photos(f, want)
        log("photos: %d downloaded" % got)

    # 4. forget movies and actors no longer in the library
    if not dry_run and not errors and budget():
        gone_m = [m for m in f["movies"] if m not in ids]
        gone_p = [p for p in f["people"] if p not in want]
        for m in gone_m:
            del f["movies"][m]
        for p in gone_p:
            del f["people"][p]
            try:
                os.remove(os.path.join(PHOTOS, p + ".jpg"))
            except OSError:
                pass
        if gone_m or gone_p:
            log("removed %d movies and %d actors no longer in the library" % (len(gone_m), len(gone_p)))
    if not dry_run:
        save_filmo(f)
    films = sum(len(p.get("films", [])) for p in f["people"].values())
    log("%s done: %s %d lookups, errors %d; stored %d movies, %d actors, %d film credits%s"
        % (time.strftime("%F %T"), "would make" if dry_run else "made", fetched, errors,
           len(f["movies"]), len(f["people"]), films,
           "" if dry_run else " in " + FILMO))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("root", nargs="?")
    ap.add_argument("--ignore", metavar="VIDEO", help="never look this video up")
    ap.add_argument("--set", nargs=2, metavar=("VIDEO", "KIND/ID"),
                    help="write VIDEO's cast file from this TMDb id, e.g. movie/9506")
    ap.add_argument("--dry-run", action="store_true", help="look up, but write nothing")
    ap.add_argument("--limit", type=int, default=0, help="stop after N lookups")
    ap.add_argument("--retry-skipped", action="store_true", help="retry unmatched now")
    ap.add_argument("--no-cleanup", action="store_true", help="don't remove orphaned cast files")
    ap.add_argument("--add-directors", action="store_true",
                    help="add the director line to existing cast files instead")
    ap.add_argument("--filmographies", action="store_true",
                    help="store the other films of each movie's top-billed actors instead")
    ap.add_argument("--no-photos", action="store_true",
                    help="with --filmographies: don't fetch actors' photos")
    ap.add_argument("--top", type=int, default=FILMO_TOP,
                    help="with --filmographies: actors per movie (default %d)" % FILMO_TOP)
    a = ap.parse_args()

    try:
        key = open(KEY_FILE).read().strip()
    except OSError:
        sys.exit("No TMDb key in " + KEY_FILE)
    db = TMDb(key)
    if a.set:
        set_by_hand(db, a.set[0], a.set[1])
        return
    if a.ignore:
        v = os.path.abspath(a.ignore)
        if v not in ignored():
            with open(IGNORE, "a", encoding="utf-8") as fh:
                fh.write(v + "\n")
        log("%s [ignore] %s will never be looked up" % (time.strftime("%F %T"), v))
        return
    if not a.root:
        ap.error("give the library folder, e.g. /buffalo/Videos")
    state = load_state()
    now = time.time()
    wrote = skipped = errors = looked = already = 0
    log("%s start: %s%s" % (time.strftime("%F %T"), a.root, " (dry run)" if a.dry_run else ""))
    if a.filmographies:
        filmographies(db, a.root, max(1, a.top), a.dry_run, a.limit, photos=not a.no_photos)
        return
    if a.add_directors:
        done, skipped, errors, had = add_directors(db, a.root, a.dry_run, a.limit)
        log("%s done: director line %s %d, no TMDb id %d, errors %d, already had it %d"
            % (time.strftime("%F %T"), "would add to" if a.dry_run else "added to",
               done, skipped, errors, had))
        return

    if not a.no_cleanup:
        clean_orphans(a.root, a.dry_run)
    skip = ignored()
    for v in videos(a.root):
        if v in skip:
            continue
        dest = out_path(v)
        if os.path.exists(dest):
            already += 1
            continue
        prev = state.get(v)
        if prev and not a.retry_skipped and now - prev < RETRY_DAYS * 86400:
            continue
        if a.limit and looked >= a.limit:
            break
        looked += 1
        try:
            header, res, dirs = lookup(db, v)
        except Exception as e:                  # network trouble: stop, try again tomorrow
            log("[error] TMDb lookup failed (%s); stopping this run" % e)
            errors += 1
            break
        if not header:
            skipped += 1
            log("[skip]  %s\n          %s" % (v, res))
            if not a.dry_run:
                state[v] = now
                with open(UNMATCHED, "a", encoding="utf-8") as fh:
                    fh.write("%s\t(%s)\n" % (v, res))
            continue
        text = "# Actors: %s\n# Video: %s\n%s\n%s\n" % (header, os.path.basename(v),
                                                  director_line(dirs), "\n".join(res))
        if a.dry_run:
            log("[would write] %s  (%d actors; %s)" % (dest, len(res), header))
            continue
        try:
            write_new(dest, text)
            state.pop(v, None)
            wrote += 1
            log("[wrote] %s  (%d actors; %s)" % (dest, len(res), header))
        except FileExistsError:
            already += 1
        except OSError as e:
            errors += 1
            log("[error] can't write %s: %s" % (dest, e.strerror or e))

    if not a.dry_run:
        save_state(state)
    log("%s done: wrote %d, unmatched %d, errors %d, already had %d"
        % (time.strftime("%F %T"), wrote, skipped, errors, already))


if __name__ == "__main__":
    main()
