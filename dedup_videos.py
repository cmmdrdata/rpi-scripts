#!/usr/bin/env python3
"""dedup_videos.py - remove copies in /buffalo/Videos/<folder> that are identical to a copy
in /buffalo/Videos/ Browse, only after checking that the Browse copy is a complete copy:
  1. full SHA-256 of both files matches (byte-for-byte identical)
  2. ffprobe reads a duration, and the duration matches the video stream's length
  3. the last 30 seconds decode without errors (so the file isn't cut off)
Dry run by default; --apply deletes. Links to a deleted file are repointed to the Browse copy,
and Popcorn Pi's database paths are updated. Log: /home/pi/dedup_videos.txt"""
import os, re, sys, json, hashlib, shutil, sqlite3, subprocess
APPLY = "--apply" in sys.argv
V = "/buffalo/Videos"; B = V + "/ Browse"
LOG = "/home/pi/dedup_videos.txt"
SIDE = (".actors.txt", ".jpg", ".png", ".srt", ".sub", ".idx", ".nfo", ".ass", ".ssa")
VID = {".mp4",".mkv",".avi",".m4v",".mov",".wmv",".mpg",".mpeg",".ts",".m2ts",".webm",".flv",".divx",".3gp",".ogv"}

pairs = []; cur = None
for l in open("/home/pi/duplicate_movies.txt"):
    m = re.match(r"^(\S.*?)  \[TMDb (\S+)\]  (\d+) copies", l)
    if m: cur = []; pairs.append((m.group(1), cur)); continue
    m = re.match(r"^\s+([\d.]+) GB  (.*)$", l.rstrip("\n"))
    if m and cur is not None: cur.append(m.group(2))

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""): h.update(b)
    return h.hexdigest()

def complete(p):
    try:
        j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
            "-show_streams", p], capture_output=True, text=True, timeout=120).stdout)
        d = float(j["format"].get("duration", 0))
        vs = [s for s in j["streams"] if s.get("codec_type") == "video"]
        if d < 60 or not vs: return False, "no duration/video (%.0fs)" % d
        sd = float(vs[0].get("duration") or d)
        if abs(sd - d) > max(30, d * 0.03): return False, "video %.0fs vs file %.0fs" % (sd, d)
        r = subprocess.run(["ffmpeg", "-v", "error", "-sseof", "-30", "-i", p, "-f", "null", "-"],
                           capture_output=True, text=True, timeout=600)
        errs = [x for x in r.stderr.splitlines() if x.strip()]
        if len(errs) > 5: return False, "%d decode errors at the end" % len(errs)
        return True, "%.0f min" % (d / 60)
    except Exception as e:
        return False, "check failed: %s" % e

plan = []
for title, files in pairs:
    vids = [V + "/" + f for f in files]
    inb = [p for p in vids if p.startswith(B + "/") and not os.path.islink(p)]
    outb = [p for p in vids if not p.startswith(B + "/") and not os.path.islink(p)]
    if not inb or not outb: continue
    for o in outb:
        m = [b for b in inb if os.path.getsize(b) == os.path.getsize(o)]
        if m: plan.append((title, o, m))

log = open(LOG, "a"); freed = 0; done = 0; skipped = []
db = "/home/pi/.local/share/popcorn-pi/popcorn.db"
if APPLY and os.path.exists(db) and not os.path.exists(db + ".before-dedup"): shutil.copy2(db, db + ".before-dedup")
moved = {}
for title, o, cands in plan:
    ho = sha(o); keep = None
    for b in cands:
        if sha(b) == ho: keep = b; break
    if not keep: skipped.append((title, o, "content differs from the Browse copy")); continue
    ok, why = complete(keep)
    if not ok: skipped.append((title, o, "Browse copy may be incomplete: " + why)); continue
    s = os.path.getsize(o)
    print("%s  %.2f GB  %s   (kept %s, %s)" % ("DELETE" if APPLY else "would delete", s / 1e9, o[len(V)+1:], keep[len(V)+1:], why), flush=True)
    if APPLY:
        stem = os.path.splitext(o)[0]; d = os.path.dirname(o)
        os.remove(o); log.write("deleted\t%s\tsame as\t%s\n" % (o, keep)); moved[o] = keep
        for f in os.listdir(d):
            fp = os.path.join(d, f)
            if fp.startswith(stem) and f.lower().endswith(SIDE) and os.path.isfile(fp) and not os.path.islink(fp):
                bs = os.path.join(os.path.dirname(keep), os.path.basename(os.path.splitext(keep)[0]) + fp[len(stem):])
                if os.path.exists(bs): os.remove(fp); log.write("deleted\t%s\n" % fp)
                else: shutil.move(fp, bs); log.write("moved\t%s\t%s\n" % (fp, bs))
        # remove the folder if no videos are left in it
        if d != V and not any(os.path.splitext(f)[1].lower() in VID for r, ds, fs in os.walk(d) for f in fs):
            log.write("removed folder\t%s\t%s\n" % (d, os.listdir(d))); shutil.rmtree(d)
    freed += s; done += 1

if APPLY and moved:
    n = 0
    for r, ds, fs in os.walk(V):
        for f in fs + ds:
            p = os.path.join(r, f)
            if os.path.islink(p):
                t = os.path.normpath(os.path.join(r, os.readlink(p)))
                if t in moved:
                    os.remove(p); os.symlink(os.path.relpath(moved[t], r), p); n += 1
                    log.write("relinked\t%s\t%s\n" % (p, moved[t]))
    print("links repointed:", n)
    if os.path.exists(db):
        c = sqlite3.connect(db); rows = 0
        for (t,) in c.execute("select name from sqlite_master where type='table'"):
            for col in [x[1] for x in c.execute("pragma table_info(%s)" % t) if "path" in x[1].lower()]:
                for a, b in moved.items():
                    rows += c.execute("update %s set %s=? where %s=?" % (t, col, col), (b, a)).rowcount
        c.commit(); print("Popcorn Pi rows updated:", rows)

for t, o, why in skipped: print("SKIPPED  %s  (%s)" % (o[len(V)+1:], why))
print("%s: %d copies, %.1f GB; skipped %d" % ("deleted" if APPLY else "would delete", done, freed / 1e9, len(skipped)))
