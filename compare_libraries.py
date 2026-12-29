#!/usr/bin/env python3
"""compare_libraries.py - compare the videos in two folders (e.g. /buffalo and a backup).

    compare_libraries.py /buffalo/Videos /mnt/expansion/Videos [--report FILE] [--check]

Every video is put in one group:
  same       same path on both, same size
  changed    same path on both, but a different size (re-encoded, or a broken copy)
  moved      same file name and size, but in a different folder
  renamed    no file of that name, but exactly one file of the same size elsewhere
             (probably the same movie under another name: worth a look)
  only A     on the first folder only
  only B     on the second folder only

Files are matched by name and size, which is fast. --check also compares the first and
last MB of each matched pair, to catch copies that are the right size but damaged.
Only reads: it never changes, moves or deletes anything. Links are not counted, since
they point at a movie that is counted where it really is.
The full list goes to the report file (tab-separated, opens in a spreadsheet).

--fix-script FILE writes a bash script (it runs nothing itself) that moves each "moved"
file on B to the folder it has on A, taking A as correct, along with files next to it
that share its name (.actors.txt, .srt, .nfo ...). Read it, then run it with sudo after
making B writable. It never overwrites: a move whose target exists is skipped.
"""
import argparse
import collections
import os
import shlex
import sys
import time

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts",
             ".webm", ".flv", ".divx", ".vob", ".3gp", ".iso"}
SKIP_DIRS = {"backups", "lost+found", "@eaDir", ".Trash-1000", ".Spotlight-V100", ".fseventsd"}
MIN_SIZE = 20 * 1024 * 1024        # ignore samples and clips under 20 MB


def gb(n):
    return "%.1f GB" % (n / 1e9)


def index(root):
    """relative path -> size, for every real (not linked) video under root."""
    out = {}
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            if f.startswith("._") or os.path.splitext(f)[1].lower() not in VIDEO_EXT:
                continue
            p = os.path.join(d, f)
            if os.path.islink(p):
                continue
            try:
                size = os.stat(p).st_size
            except OSError:
                continue
            if size >= MIN_SIZE:
                out[os.path.relpath(p, root)] = size
    return out


def ends(path, size, n=1024 * 1024):
    with open(path, "rb") as fh:
        head = fh.read(n)
        fh.seek(max(0, size - n))
        return head, fh.read(n)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("a", help="first folder, e.g. /buffalo/Videos")
    ap.add_argument("b", help="second folder, e.g. /mnt/expansion/Videos")
    ap.add_argument("--report", default=os.path.expanduser("~/compare_report.tsv"))
    ap.add_argument("--check", action="store_true", help="also compare first/last MB of pairs")
    ap.add_argument("--show", type=int, default=15, help="examples to print per group")
    ap.add_argument("--fix-script", metavar="FILE",
                    help="write a bash script that moves B's 'moved' files to A's folders")
    a = ap.parse_args()
    for r in (a.a, a.b):
        if not os.path.isdir(r):
            sys.exit("not a folder: " + r)

    t = time.time()
    A, B = index(a.a), index(a.b)
    print("A %s: %d videos, %s" % (a.a, len(A), gb(sum(A.values()))))
    print("B %s: %d videos, %s  (read in %ds)" % (a.b, len(B), gb(sum(B.values())), time.time() - t))

    rows = []            # (group, path A, path B, size A, size B)
    left_a, left_b = [], set(B)
    for p, s in A.items():
        if p in B:
            left_b.discard(p)
            rows.append(("same" if B[p] == s else "changed", p, p, s, B[p]))
        else:
            left_a.append(p)

    # moved: same file name and size somewhere else
    by_name = collections.defaultdict(list)
    for p in left_b:
        by_name[(os.path.basename(p).lower(), B[p])].append(p)
    still_a = []
    for p in sorted(left_a):
        k = (os.path.basename(p).lower(), A[p])
        if by_name.get(k):
            q = by_name[k].pop(0)
            left_b.discard(q)
            rows.append(("moved", p, q, A[p], B[q]))
        else:
            still_a.append(p)

    # renamed: exactly one leftover file of the very same size on each side
    size_a = collections.Counter(A[p] for p in still_a)
    by_size_b = collections.defaultdict(list)
    for p in left_b:
        by_size_b[B[p]].append(p)
    for p in still_a:
        s = A[p]
        if size_a[s] == 1 and len(by_size_b.get(s, [])) == 1:
            q = by_size_b[s].pop()
            left_b.discard(q)
            rows.append(("renamed", p, q, s, s))
        else:
            rows.append(("only A", p, "", s, ""))
    rows += [("only B", "", q, "", B[q]) for q in left_b]

    if a.check:
        bad = 0
        for i, (g, pa, pb, sa, sb) in enumerate(rows):
            if g in ("same", "moved", "renamed"):
                try:
                    if ends(os.path.join(a.a, pa), sa) != ends(os.path.join(a.b, pb), sb):
                        rows[i] = ("damaged?", pa, pb, sa, sb)
                        bad += 1
                except OSError as e:
                    rows[i] = ("unreadable", pa, pb, sa, sb)
                    print("  can't read: %s (%s)" % (pa or pb, e.strerror))
        print("checked contents of matched pairs: %d differ" % bad)

    order = ["only A", "only B", "moved", "renamed", "changed", "damaged?", "unreadable", "same"]
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r[0]].append(r)
    names = {"only A": "only on A", "only B": "only on B", "moved": "moved (same file, other folder)",
             "renamed": "renamed? (same size, other name)", "changed": "changed (same path, other size)",
             "damaged?": "damaged? (same size, different contents)", "unreadable": "unreadable",
             "same": "same"}
    print()
    for g in order:
        rs = groups.get(g, [])
        if not rs:
            continue
        size = sum((r[3] or r[4] or 0) for r in rs)
        print("%-42s %5d  %s" % (names[g], len(rs), gb(size)))
        if g != "same":
            for r in sorted(rs, key=lambda r: r[1] or r[2])[:a.show]:
                if r[1] and r[2] and r[1] != r[2]:
                    print("      A: %s\n      B: %s" % (r[1], r[2]))
                else:
                    print("      %s" % (r[1] or r[2]))
            if len(rs) > a.show:
                print("      ... and %d more (see the report)" % (len(rs) - a.show))

    with open(a.report, "w", encoding="utf-8") as fh:
        fh.write("group\tpath on A (%s)\tpath on B (%s)\tsize A\tsize B\n" % (a.a, a.b))
        for r in sorted(rows, key=lambda r: (order.index(r[0]), r[1] or r[2])):
            fh.write("\t".join(str(x) for x in r) + "\n")
    print("\nfull list: " + a.report)
    if a.fix_script:
        write_fix_script(a.fix_script, a.a, a.b, groups.get("moved", []), B)


def links_under(root):
    """(link path, real target) for every link under root, files and folders."""
    out = []
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in dirs + files:
            p = os.path.join(d, n)
            if os.path.islink(p):
                out.append((p, os.path.realpath(p)))
    return out


def plan_relinks(root_a, root_b, moved, videos_b):
    """Links on B that point at something the moves change, and where they should point.
    Returns (relinks, new_links): relinks = [(link, new target)], new_links = [(link, target)]
    for links that A has where B's moved file used to be."""
    new_of = {os.path.join(root_b, pb): os.path.join(root_b, pa) for _, pa, pb, _, _ in moved}
    relinks = []
    for link, real in links_under(root_b):
        if real in new_of:                                  # a link to a moved file
            relinks.append((link, new_of[real]))
            continue
        if not os.path.isdir(real) or not real.startswith(root_b + os.sep):
            continue
        # a link to a folder: follow it only if everything in it moved to one new folder
        inside = [p for p in videos_b if os.path.join(root_b, p).startswith(real + os.sep)]
        if not inside or any(os.path.join(root_b, p) not in new_of for p in inside):
            continue
        tops = set()
        for p in inside:
            old, new = os.path.join(root_b, p), new_of[os.path.join(root_b, p)]
            rel = os.path.relpath(old, real)
            tops.add(new[:-len(rel)].rstrip(os.sep) if new.endswith(os.sep + rel) else None)
        if len(tops) == 1 and None not in tops:
            relinks.append((link, tops.pop()))
    new_links = []
    for _, pa, pb, _, _ in moved:
        la = os.path.join(root_a, pb)
        if os.path.islink(la) and os.path.realpath(la) == os.path.realpath(os.path.join(root_a, pa)):
            new_links.append((os.path.join(root_b, pb), os.path.join(root_b, pa)))
    return relinks, new_links


def write_fix_script(path, root_a, root_b, moved, videos_b):
    q = shlex.quote
    relinks, new_links = plan_relinks(root_a, root_b, moved, videos_b)
    rb = lambda p: os.path.relpath(p, root_b)
    L = ["#!/bin/bash",
         "# Moves files on %s into the folders they have on the main library." % root_b,
         "# Written by compare_libraries.py on %s: %d videos. Never overwrites." % (time.strftime("%F %T"), len(moved)),
         "set -u",
         "B=%s" % q(root_b),
         'touch "$B/.write-test" 2>/dev/null && rm "$B/.write-test" || '
         '{ echo "$B is read-only: sudo mount -o remount,rw <drive> first"; exit 1; }',
         "ok=0; skip=0; rl=0",
         'broken_before=$(find "$B" -xtype l | sort)',
         "mv1() {  # from to",
         '  # the destination is only a link to this same file: the real file replaces it',
         '  if [ -L "$B/$2" ] && [ -e "$B/$1" ] && [ "$(readlink -f "$B/$2")" = "$(readlink -f "$B/$1")" ]; then rm "$B/$2"; fi',
         '  if [ ! -e "$B/$1" ]; then echo "gone:   $1"; skip=$((skip+1)); return 1; fi',
         '  if [ -e "$B/$2" ]; then echo "exists: $2"; skip=$((skip+1)); return 1; fi',
         '  mkdir -p "$(dirname "$B/$2")" && mv -n "$B/$1" "$B/$2" && ok=$((ok+1))',
         "}",
         "side() {  # from-stem to-stem: files next to the video sharing its name",
         '  for f in "$B/$1".*; do [ -e "$f" ] || continue; ext=${f#"$B/$1"}',
         '    case "$ext" in .actors.txt|.srt|.*.srt|.sub|.idx|.ass|.ssa|.nfo) ;; *) continue ;; esac',
         '    [ -e "$B/$2$ext" ] || mv -n "$f" "$B/$2$ext"; done',
         "}",
         "relink() {  # link new-target: point an existing link at the moved file or folder",
         '  [ -L "$B/$1" ] && [ -e "$B/$2" ] && ln -sfnr "$B/$2" "$B/$1" && rl=$((rl+1))',
         "}",
         "newlink() {  # path target: a link the main library has where the file used to be",
         '  [ -e "$B/$1" ] || [ -L "$B/$1" ] || { [ -e "$B/$2" ] && ln -sr "$B/$2" "$B/$1" && rl=$((rl+1)); }',
         "}",
         "dirs=()", ""]
    for _, pa, pb, _, _ in sorted(moved, key=lambda r: r[1]):
        L.append("mv1 %s %s && side %s %s" % (q(pb), q(pa), q(os.path.splitext(pb)[0]),
                                                 q(os.path.splitext(pa)[0])))
        L.append("dirs+=(%s)" % q(os.path.dirname(pb)))
    L += ["", "# links on this drive that pointed at moved files or folders (%d)" % len(relinks)]
    L += ["relink %s %s" % (q(rb(l)), q(rb(t))) for l, t in sorted(relinks)]
    L += ["", "# links the main library has where a moved file used to be (%d)" % len(new_links)]
    L += ["newlink %s %s" % (q(rb(l)), q(rb(t))) for l, t in sorted(new_links)]
    L += ["",
          "# remove folders the moves left empty (only empty ones; ._ Mac files don't count)",
          'printf "%s\\0" "${dirs[@]}" | sort -zu | while IFS= read -r -d "" d; do',
          '  while [ -n "$d" ] && [ "$d" != "." ] && [ -d "$B/$d" ]; do',
          '    find "$B/$d" -maxdepth 1 -name "._*" -type f -size -8k -delete 2>/dev/null',
          '    rmdir "$B/$d" 2>/dev/null || break; echo "removed empty folder: $d"; d=$(dirname "$d")',
          "  done",
          "done",
          'echo "moved $ok, skipped $skip, links fixed or added $rl"',
          'newly_broken=$(comm -13 <(echo "$broken_before") <(find "$B" -xtype l | sort))',
          '[ -n "$newly_broken" ] && { echo "links now pointing at nothing:"; echo "$newly_broken" | sed "s#^$B/#  #"; }',
          'true']
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    os.chmod(path, 0o755)
    print("move script (%d videos, %d links to repoint, %d links to add): %s"
          % (len(moved), len(relinks), len(new_links), path))


if __name__ == "__main__":
    main()
