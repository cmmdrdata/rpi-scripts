#!/usr/bin/env python3
"""find_dups.py - list movies that exist more than once, using the TMDb id that
find_actors.py wrote into each cast file. Reads only; writes a report.

    python3 find_dups.py /buffalo/Videos [--report ~/duplicate_movies.txt]

Parts of one movie (Part 1, CD 2, Disc 3) are kept apart. Links aren't counted.
"""
import argparse, collections, os, re, time

VID = (".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".webm",
       ".flv", ".divx", ".vob", ".3gp")
PART = re.compile(r"(?<![a-z])(part|pt|cd|disc|disk|vol|volume)[ ._-]*(\d{1,2})(?!\d)", re.I)


def scan(root):
    groups = collections.defaultdict(list)
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        names = set(files)
        for f in files:
            if not f.endswith(".actors.txt") or os.path.islink(os.path.join(d, f)):
                continue
            stem = f[:-len(".actors.txt")]
            video = next((stem + e for e in VID + tuple(x.upper() for x in VID) if stem + e in names), None)
            if not video or os.path.islink(os.path.join(d, video)):
                continue
            try:
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    head = fh.readline()
            except OSError:
                continue
            m = re.search(r"# Actors: (.*) - TMDb movie/(\d+)", head)
            if not m:
                continue
            p = PART.search(re.sub(r"[._]+", " ", stem))
            part = "%s %d" % (p.group(1).lower(), int(p.group(2))) if p else ""
            path = os.path.join(d, video)
            groups[(m.group(2), part)].append((path, os.path.getsize(path), m.group(1)))
    return {k: v for k, v in groups.items() if len(v) > 1}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--report", default=os.path.expanduser("~/duplicate_movies.txt"))
    a = ap.parse_args()
    dups = scan(a.root)
    extra = 0
    lines = []
    for (mid, part), copies in sorted(dups.items(), key=lambda kv: kv[1][0][2].lower()):
        copies.sort(key=lambda c: -c[1])
        same = len({c[1] for c in copies}) == 1
        waste = sum(c[1] for c in copies[1:])
        extra += waste
        lines.append("%s%s  [TMDb movie/%s]  %d copies, %s, %.1f GB beyond the biggest"
                     % (copies[0][2], " · " + part.title() if part else "", mid, len(copies),
                        "identical size (probably the same file)" if same else "different versions",
                        waste / 1e9))
        for path, size, _ in copies:
            lines.append("    %6.2f GB  %s" % (size / 1e9, os.path.relpath(path, a.root)))
        lines.append("")
    head = ["Duplicate movies under %s  (%s)" % (a.root, time.strftime("%F %T")),
            "%d movies have more than one copy; the extra copies take %.1f GB." % (len(dups), extra / 1e9),
            "Found by the TMDb id in each cast file. Parts are kept apart; links aren't counted.",
            "Nothing was changed.", ""]
    with open(a.report, "w", encoding="utf-8") as fh:
        fh.write("\n".join(head + lines))
    print("\n".join(head[:2]))
    print("report: " + a.report)


if __name__ == "__main__":
    main()
