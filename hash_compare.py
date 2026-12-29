#!/usr/bin/env python3
"""hash_compare.py - compare the videos on several drives by their content (SHA-256),
whatever their names or folders.

    hash_compare.py /buffalo/Videos /mnt/expansion/Videos /mnt/backuphub/Videos
                    [--quick] [--report ~/hash_compare.txt] [--hash-only]

Hashes every video (one thread per drive, low disk priority) and keeps the results in
~/.cache/video_hashes.db, keyed by path, size and modified time: a stopped run carries on
where it left off, and later runs only hash new or changed files.
--quick hashes size + 3 x 4 MB samples (start, middle, end) instead of the whole file:
minutes instead of hours; catches different files but not damage inside a copy.

The report lists, for each drive, content that's on another drive but not on it (with
where it is there), and files with the same name but different content (a re-encode, or
a damaged copy). Links aren't counted. Only reads the videos; writes the cache and report.
"""
import argparse, collections, hashlib, os, queue, sqlite3, sys, threading, time

VID = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".webm",
       ".flv", ".divx", ".vob", ".3gp", ".mts", ".m2ts"}
DB = os.path.expanduser("~/.cache/video_hashes.db")
CHUNK = 4 << 20


def videos(root):
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x != "lost+found")
        for f in sorted(files):
            p = os.path.join(d, f)
            if os.path.splitext(f)[1].lower() in VID and not f.startswith("._") and not os.path.islink(p):
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                yield p, st.st_size, st.st_mtime_ns


def digest(path, size, quick):
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as fh:
        if quick:
            h.update(str(size).encode())
            for off in sorted({0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)}):
                fh.seek(off)
                h.update(fh.read(CHUNK))
        else:
            while True:
                b = fh.read(CHUNK)
                if not b:
                    break
                h.update(b)
    return h.hexdigest()


def worker(root, todo, quick, out, progress):
    try:
        os.setpriority(os.PRIO_PROCESS, 0, 10)
    except OSError:
        pass
    for p, size, mt in todo:
        try:
            out.put((p, size, mt, quick, digest(p, size, quick)))
        except OSError as e:
            out.put(("ERR", p, str(e)))
        progress[root][0] += 1
        progress[root][1] += size
    out.put(("DONE", root))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--report", default=os.path.expanduser("~/hash_compare.txt"))
    ap.add_argument("--hash-only", action="store_true", help="hash, don't write a report")
    a = ap.parse_args()
    roots = [os.path.abspath(r) for r in a.roots]
    kind = "quick" if a.quick else "full"
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db = sqlite3.connect(DB)
    db.execute("create table if not exists h (path text, size int, mtime int, kind text, sha text,"
               " primary key (path, kind))")

    files, todo, progress = {}, {}, {}
    for r in roots:
        files[r] = list(videos(r))
        known = {}
        for p, s, m, sha in db.execute("select path, size, mtime, sha from h where kind=? and path like ?",
                                       (kind, r.rstrip("/") + "/%")):
            known[p] = (s, m, sha)
        todo[r] = [(p, s, m) for p, s, m in files[r] if known.get(p, (None, None))[:2] != (s, m)]
        progress[r] = [0, 0]
        print("%s: %d videos, %d to hash (%.2f TB)" % (r, len(files[r]), len(todo[r]),
              sum(s for _, s, _ in todo[r]) / 1e12), flush=True)

    out, running, errors = queue.Queue(), 0, []
    for r in roots:
        if todo[r]:
            threading.Thread(target=worker, args=(r, todo[r], a.quick, out, progress), daemon=True).start()
            running += 1
    last = time.time(); start = last; n = 0
    while running:
        try:
            item = out.get(timeout=30)
        except queue.Empty:
            item = None
        if item and item[0] == "DONE":
            running -= 1
        elif item and item[0] == "ERR":
            errors.append(item[1:])
        elif item:
            db.execute("insert or replace into h values (?,?,?,?,?)", (item[0], item[1], item[2], kind, item[4]))
            n += 1
            if n % 20 == 0:
                db.commit()
        if time.time() - last > 600:
            last = time.time()
            db.commit()
            print(time.strftime("%F %T"), "  ".join("%s %d/%d (%.0f GB)" % (os.path.basename(os.path.dirname(r)) or r,
                  progress[r][0], len(todo[r]), progress[r][1] / 1e9) for r in roots), flush=True)
    db.commit()
    print("%s hashing done in %.1f h, %d errors" % (time.strftime("%F %T"), (time.time() - start) / 3600,
          len(errors)), flush=True)
    for p, e in errors[:20]:
        print("  error:", p, e)
    if a.hash_only:
        return

    sha = {}
    for p, s, m, h in db.execute("select path, size, mtime, sha from h where kind=?", (kind,)):
        sha[p] = (s, m, h)
    content = collections.defaultdict(lambda: collections.defaultdict(list))   # sha -> root -> [(rel,size)]
    names = collections.defaultdict(lambda: collections.defaultdict(set))      # name -> root -> {sha}
    for r in roots:
        for p, s, m in files[r]:
            got = sha.get(p)
            if not got or got[:2] != (s, m):
                continue
            content[got[2]][r].append((os.path.relpath(p, r), s))
            names[os.path.basename(p).lower()][r].add(got[2])

    lines, summary = [], []
    for r in roots:
        miss = [h for h in content if r not in content[h]]
        miss.sort(key=lambda h: next(iter(content[h].values()))[0][0].lower())
        gb = sum(next(iter(content[h].values()))[0][1] for h in miss) / 1e9
        summary.append("  missing on %-28s %5d files (%.1f GB)" % (r, len(miss), gb))
        lines += ["=" * 100, "CONTENT MISSING ON %s: %d" % (r, len(miss)), "=" * 100]
        for h in miss:
            for other, copies in content[h].items():
                for rel, s in copies[:1]:
                    lines.append("%-60s  on %s  (%.2f GB)" % (rel, other, s / 1e9))
        lines.append("")
    differ = [(n, v) for n, v in names.items() if len(v) > 1 and len(set().union(*v.values())) > 1
              and all(len(x) == 1 for x in v.values())]
    lines += ["=" * 100, "SAME NAME, DIFFERENT CONTENT on different drives: %d (re-encoded, or a damaged copy)"
              % len(differ), "=" * 100]
    for n, v in sorted(differ):
        lines.append(n)
        for r, hs in v.items():
            rel, s = next(c for c in content[next(iter(hs))][r] if os.path.basename(c[0]).lower() == n)
            lines.append("    %-28s %.3f GB  %s" % (r, s / 1e9, rel))
    dup_in = {r: sum(1 for h in content if len(content[h].get(r, [])) > 1) for r in roots}
    head = ["Compared by %s SHA-256 of the content  (%s)" % (kind, time.strftime("%F %T")),
            "  %d different files; %d are on every drive" % (len(content),
                sum(1 for h in content if len(content[h]) == len(roots)))] + summary + [
            "  identical copies within one drive: " + ", ".join("%s %d" % (r, dup_in[r]) for r in roots),
            "  same name, different content: %d" % len(differ),
            "Links aren't counted. Nothing was changed.", ""]
    with open(a.report, "w", encoding="utf-8") as fh:
        fh.write("\n".join(head + lines))
    print("\n".join(head))
    print("report: " + a.report)


if __name__ == "__main__":
    main()
