#!/usr/bin/env python3
"""compare_by_id.py - which movies and episodes are missing from which drive, whatever
folder they're in. Matches by the TMDb id in each video's cast file (from find_actors.py).

    compare_by_id.py /buffalo/Videos /mnt/expansion/Videos /mnt/backuphub/Videos
                     [--report ~/missing_by_id.txt]

Identity of a video:
  movie   TMDb movie id (+ Part/CD/Disc number, so parts stay apart)
  episode TMDb tv id + SxxEyy
A video with no cast file on its drive borrows the id of a file with the same name and
size on another drive. Videos with no id at all are matched by name and size instead.
Links aren't counted. Only reads; writes a report.
"""
import argparse, collections, os, re, time

VID = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".webm",
       ".flv", ".divx", ".vob", ".3gp", ".mts", ".m2ts"}
PART = re.compile(r"(?<![a-z])(part|pt|cd|disc|disk|vol|volume)[ ._-]*(\d{1,2})(?!\d)", re.I)
MOVIE = re.compile(r"^# Actors: (.*?) - TMDb movie/(\d+)")
TV = re.compile(r"^# Actors: (.*?) (S\d+E\d+) - (?:episode|series) cast.* - TMDb tv/(\d+)")


def scan(root):
    """[(path, size, key or None, label)] for every real video under root."""
    out = []
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x != "lost+found")
        for f in files:
            stem, ext = os.path.splitext(f)
            p = os.path.join(d, f)
            if ext.lower() not in VID or f.startswith("._") or os.path.islink(p):
                continue
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            key = label = None
            try:
                with open(os.path.join(d, stem + ".actors.txt"), encoding="utf-8", errors="replace") as fh:
                    head = fh.readline()
                m, t = MOVIE.match(head), TV.match(head)
                if m:
                    pm = PART.search(re.sub(r"[._]+", " ", stem))
                    part = " · %s %d" % (pm.group(1).title(), int(pm.group(2))) if pm else ""
                    key, label = ("movie", m.group(2), part), m.group(1) + part
                elif t:
                    key, label = ("tv", t.group(3), t.group(2).upper()), "%s %s" % (t.group(1), t.group(2))
            except OSError:
                pass
            out.append([p, size, key, label])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--report", default=os.path.expanduser("~/missing_by_id.txt"))
    a = ap.parse_args()
    if len(a.roots) < 2:
        raise SystemExit("give two or more folders to compare")
    data = {r: scan(r) for r in a.roots}

    by_file = {}                                   # (name, size) -> (key, label) from any drive
    for r in a.roots:
        for p, size, key, label in data[r]:
            if key:
                by_file.setdefault((os.path.basename(p), size), (key, label))
    where = collections.defaultdict(lambda: collections.defaultdict(list))
    labels, borrowed, noid = {}, 0, 0
    for r in a.roots:
        for v in data[r]:
            p, size, key, label = v
            if not key and (os.path.basename(p), size) in by_file:
                key, label = by_file[(os.path.basename(p), size)]
                borrowed += 1
            if not key:
                key, label = ("file", os.path.basename(p), size), os.path.basename(p) + "  (no TMDb id)"
                noid += 1
            labels.setdefault(key, label)
            where[key][r].append((os.path.relpath(p, r), size))

    lines, summary = [], []
    n = len(a.roots)
    for i, r in enumerate(a.roots):
        missing = sorted((k for k in where if r not in where[k]), key=lambda k: labels[k].lower())
        gb = sum(max(s for _, s in next(iter(where[k].values()))) for k in missing) / 1e9
        summary.append("  missing on %-28s %5d   (%.1f GB)" % (r, len(missing), gb))
        lines.append("=" * 100)
        lines.append("MISSING ON %s: %d" % (r, len(missing)))
        lines.append("=" * 100)
        for k in missing:
            kind = {"movie": "movie", "tv": "episode", "file": "file"}[k[0]]
            lines.append("%-7s %s" % (kind, labels[k]))
            for other, copies in where[k].items():
                for rel, size in copies[:2]:
                    lines.append("          on %s: %s  (%.2f GB)" % (other, rel, size / 1e9))
        lines.append("")
    on_all = sum(1 for k in where if len(where[k]) == n)
    head = ["Compared by TMDb id  (%s)" % time.strftime("%F %T"),
            "  %d different movies/episodes/files; %d are on every drive" % (len(where), on_all)] + summary + [
            "  ids borrowed from a same name+size file elsewhere: %d; videos with no id (matched by name+size): %d"
            % (borrowed, noid),
            "Links aren't counted. Nothing was changed.", ""]
    with open(a.report, "w", encoding="utf-8") as fh:
        fh.write("\n".join(head + lines))
    print("\n".join(head))
    print("report: " + a.report)


if __name__ == "__main__":
    main()
