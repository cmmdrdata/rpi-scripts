#!/usr/bin/env python3
"""rename_title.py - fix a misspelled title in file and folder names under the video library.

    sudo HOME=/home/pi python3 -I rename_title.py "A.Few.Good.Me." "A.Few.Good.Men." [OLD NEW ...]
    ... --apply     (without it, only shows what it would rename)

Each OLD text is replaced by NEW in every file, folder and link name under /buffalo/Videos
(or --root) that contains it. Along with the rename it:
  - fixes the "# Video:" line in cast files (find_actors.py)
  - points links whose target was renamed at the new name
  - updates path columns in Popcorn Pi's database (backed up to popcorn.db.before-rename)
  - updates find_art.py's list of pictures it made, and find_actors.py's ignore list
Never overwrites: a rename whose new name already exists is skipped. Log: ~/renamed_titles.txt
"""
import argparse
import os
import shutil
import sqlite3
import sys
import time

HOME = os.path.expanduser("~")
LOG = os.path.join(HOME, "renamed_titles.txt")
DB = os.path.join(HOME, ".local/share/popcorn-pi/popcorn.db")
TEXT_LISTS = [os.path.join(HOME, ".cache/find_art/made.txt"), os.path.join(HOME, "actors_ignore.txt")]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pairs", nargs="+", help="OLD NEW [OLD NEW ...]")
    ap.add_argument("--root", default="/buffalo/Videos")
    ap.add_argument("--apply", action="store_true", help="rename (default: dry run)")
    a = ap.parse_args()
    if len(a.pairs) % 2:
        ap.error("give OLD NEW pairs")
    pairs = list(zip(a.pairs[::2], a.pairs[1::2]))
    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        sys.exit("%s isn't there" % root)

    # everything whose own name contains an OLD text, deepest first so parents rename last
    todo = []
    for d, ds, fs in os.walk(root, topdown=False):
        for n in fs + ds:
            new = n
            for old, rep in pairs:
                new = new.replace(old, rep)
            if new != n:
                todo.append((os.path.join(d, n), os.path.join(d, new)))
    if not todo:
        print("nothing to rename")
        return

    moved = {}                       # old full path -> new full path (after parents rename too)
    log = open(LOG, "a", encoding="utf-8") if a.apply else None
    for old, new in todo:
        if os.path.lexists(new):
            print("SKIP (exists)  %s" % new[len(root) + 1:])
            continue
        print("%s  %s\n        -> %s" % ("RENAME" if a.apply else "would rename",
                                         old[len(root) + 1:], os.path.basename(new)))
        if not a.apply:
            continue
        os.rename(old, new)
        log.write("%s\trenamed\t%s\t%s\n" % (time.strftime("%F %T"), old, new))
        # fix paths of things already renamed inside this folder
        for k, v in list(moved.items()):
            if v.startswith(old + os.sep):
                moved[k] = new + v[len(old):]
        moved[old] = new
        if new.endswith(".actors.txt") and os.path.isfile(new):
            with open(new, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
            for i, l in enumerate(lines[:3]):
                if l.startswith("# Video:"):
                    fixed = l
                    for o, r in pairs:
                        fixed = fixed.replace(o, r)
                    lines[i] = fixed
            with open(new, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
    if not a.apply:
        print("dry run: nothing changed (%d to rename); add --apply" % len(todo))
        return

    def renamed(p):
        """The new path for p, if p or a folder above it was renamed."""
        best = None
        for o in moved:
            if p == o or p.startswith(o + os.sep):
                if best is None or len(o) > len(best):
                    best = o
        return moved[best] + p[len(best):] if best else None

    # links whose target was renamed
    n_links = 0
    for d, ds, fs in os.walk(root):
        for n in fs + ds:
            p = os.path.join(d, n)
            if os.path.islink(p):
                t = os.path.normpath(os.path.join(d, os.readlink(p)))
                nt = renamed(t)
                if nt:
                    os.remove(p)
                    os.symlink(os.path.relpath(nt, d), p)
                    n_links += 1
                    log.write("%s\trelinked\t%s\t%s\n" % (time.strftime("%F %T"), p, nt))
    print("links repointed:", n_links)

    # Popcorn Pi's database
    if os.path.exists(DB):
        shutil.copy2(DB, DB + ".before-rename")
        c = sqlite3.connect(DB)
        rows = 0
        for (t,) in c.execute("select name from sqlite_master where type='table'"):
            for col in [x[1] for x in c.execute("pragma table_info(%s)" % t) if "path" in x[1].lower()]:
                for (val,) in c.execute("select %s from %s" % (col, t)).fetchall():
                    nv = renamed(val) if isinstance(val, str) else None
                    if nv:
                        try:
                            rows += c.execute("update %s set %s=? where %s=?" % (t, col, col),
                                              (nv, val)).rowcount
                        except sqlite3.IntegrityError:
                            c.execute("delete from %s where %s=?" % (t, col), (val,))
        c.commit()
        print("Popcorn Pi rows updated:", rows)

    # find_art.py's made list and find_actors.py's ignore list
    for f in TEXT_LISTS:
        if not os.path.exists(f):
            continue
        lines = open(f, encoding="utf-8").read().splitlines()
        out = [renamed(l) or l for l in lines]
        if out != lines:
            with open(f + ".tmp", "w", encoding="utf-8") as fh:
                fh.write("\n".join(out) + "\n")
            os.replace(f + ".tmp", f)
            print("updated", f)
    print("renamed %d names; log: %s" % (len(moved), LOG))


if __name__ == "__main__":
    main()
