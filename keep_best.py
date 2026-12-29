#!/usr/bin/env python3
"""keep_best.py - for movies with several different versions (same length), keep the best one
(highest resolution, then most audio channels, then HEVC, then biggest) and remove the others,
only after checking that the kept copy is complete (duration matches its video track and the
last 30 seconds decode cleanly). Uses /home/pi/versions.json. Dry run unless --apply.
Log: /home/pi/keep_best.txt"""
import json, os, re, sys, shutil, sqlite3, subprocess

APPLY = "--apply" in sys.argv
V = "/buffalo/Videos"
LOG = "/home/pi/keep_best.txt"
DB = "/home/pi/.local/share/popcorn-pi/popcorn.db"
SIDE = (".actors.txt", ".jpg", ".png", ".srt", ".sub", ".idx", ".nfo", ".ass", ".ssa")
VID = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts",
       ".webm", ".flv", ".divx", ".3gp", ".ogv"}


def complete(p):
    """True if ffprobe reads a full-length video track and the last 30 s decode cleanly."""
    try:
        j = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", p],
            capture_output=True, text=True, timeout=120).stdout)
        d = float(j["format"].get("duration", 0))
        vs = [s for s in j["streams"] if s.get("codec_type") == "video"]
        if d < 60 or not vs:
            return False, "no duration/video (%.0fs)" % d
        sd = float(vs[0].get("duration") or d)
        if abs(sd - d) > max(30, d * 0.03):
            return False, "video %.0fs vs file %.0fs" % (sd, d)
        r = subprocess.run(["ffmpeg", "-v", "error", "-sseof", "-30", "-i", p, "-f", "null", "-"],
                           capture_output=True, text=True, timeout=600)
        errs = [x for x in r.stderr.splitlines() if x.strip()]
        if len(errs) > 5:
            return False, "%d decode errors at the end" % len(errs)
        return True, "%.0f min" % (d / 60)
    except Exception as e:
        return False, "check failed: %s" % e


def score(x):
    return (x["h"], x["ach"], x["vc"] in ("hevc", "h265"), x["s"])


G = json.load(open("/home/pi/versions.json"))
log = open(LOG, "a") if APPLY else None
moved = {}
freed = 0
nmov = 0
skipped = []
if APPLY and os.path.exists(DB) and not os.path.exists(DB + ".before-keep-best"):
    shutil.copy2(DB, DB + ".before-keep-best")

for g in sorted(G, key=lambda g: g["t"].lower()):
    r = [x for x in g["rows"] if os.path.isfile(x["p"]) and not os.path.islink(x["p"])]
    if len(r) < 2:
        continue
    durs = [x["dur"] for x in r if x["dur"] > 0]
    if any(re.search(r"/ Browse/(Christmas|Halloween Movies)/", x["p"]) for x in r):
        continue
    if durs and (max(durs) - min(durs)) > max(600, 0.15 * max(durs)):
        continue
    if len({x["q"] for x in r}) == 1:
        continue
    best = max(r, key=score)
    drop = [x for x in r if x is not best and x["q"] != best["q"]]
    if not drop:
        continue
    ok, why = complete(best["p"])
    if not ok:
        skipped.append((g["t"], best["p"], why))
        continue
    nmov += 1
    for x in drop:
        p = x["p"]
        d = os.path.dirname(p)
        stem = os.path.splitext(p)[0]
        print("%s %.2f GB  %s   (kept %s)" % ("REMOVE" if APPLY else "would remove", x["s"] / 1e9,
                                             p[len(V) + 1:], best["p"][len(V) + 1:]), flush=True)
        freed += x["s"]
        if not APPLY:
            continue
        os.remove(p)
        moved[p] = best["p"]
        log.write("removed\t%s\tkept\t%s\n" % (p, best["p"]))
        for f in os.listdir(d):
            fp = os.path.join(d, f)
            if fp.startswith(stem + ".") and f.lower().endswith(SIDE) and os.path.isfile(fp) \
                    and not os.path.islink(fp):
                os.remove(fp)
                log.write("removed\t%s\n" % fp)
        if d != V and os.path.isdir(d) and not any(
                os.path.splitext(f)[1].lower() in VID for _, _, fs in os.walk(d) for f in fs):
            log.write("removed folder\t%s\t%s\n" % (d, os.listdir(d)))
            shutil.rmtree(d)

if APPLY and moved:
    n = 0
    for root, ds, fs in os.walk(V):
        for f in fs + ds:
            p = os.path.join(root, f)
            if os.path.islink(p):
                t = os.path.normpath(os.path.join(root, os.readlink(p)))
                if t in moved:
                    os.remove(p)
                    os.symlink(os.path.relpath(moved[t], root), p)
                    n += 1
                    log.write("relinked\t%s\t%s\n" % (p, moved[t]))
    print("links repointed:", n)
    if os.path.exists(DB):
        c = sqlite3.connect(DB)
        rows = 0
        for (t,) in c.execute("select name from sqlite_master where type='table'"):
            for col in [x[1] for x in c.execute("pragma table_info(%s)" % t) if "path" in x[1].lower()]:
                for a, b in moved.items():
                    try:
                        rows += c.execute("update %s set %s=? where %s=?" % (t, col, col), (b, a)).rowcount
                    except sqlite3.IntegrityError:
                        c.execute("delete from %s where %s=?" % (t, col), (a,))
                        rows += 1
        c.commit()
        print("Popcorn Pi rows updated:", rows)

for t, p, why in skipped:
    print("SKIPPED  %s  (kept copy %s failed the check: %s)" % (t, p[len(V) + 1:], why))
print("%s: %d movies, %.1f GB; skipped %d movies" % ("removed" if APPLY else "would remove",
                                                     nmov, freed / 1e9, len(skipped)))
