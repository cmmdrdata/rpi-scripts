#!/usr/bin/env python3
"""delete_dup_dirs.py - remove folders in Videos/ that are exact copies of the folder with
the same name in Videos/ Browse/.

    delete_dup_dirs.py /buffalo/Videos /mnt/expansion/Videos          # dry run: lists only
    sudo delete_dup_dirs.py /buffalo/Videos /mnt/expansion/Videos --apply

For each folder D directly in a Videos folder (other than " Browse"), D is deleted only if:
  * Videos/ Browse/D exists and is a real, different folder (not a link to D or into it)
  * every video in D is in Browse/D at the same place, same size, same content
    (SHA-256 of size + start, middle and end 4 MB, read from both)
  * D holds nothing else that Browse/D lacks, except cast files and posters
    (<video>.actors.txt, <video>.jpg, poster.jpg), which are made again automatically
  * no link anywhere in that Videos folder points into D
  * D has at least one video, and contains no links itself
Each drive is checked on its own (Expansion's D against Expansion's Browse/D).
A drive mounted read-only is checked but can't be changed: remount it rw first.
"""
import argparse, hashlib, os, shutil, sys

VID = {".mp4", ".mkv", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".webm",
       ".flv", ".divx", ".vob", ".3gp", ".mts", ".m2ts"}
CHUNK = 4 << 20


def sample(path, size):
    h = hashlib.sha256(str(size).encode())
    with open(path, "rb", buffering=0) as fh:
        for off in sorted({0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)}):
            fh.seek(off)
            h.update(fh.read(CHUNK))
    return h.hexdigest()


def link_targets(root):
    """Resolved targets of every link under root (links to folders not followed)."""
    out = []
    for d, dirs, files in os.walk(root, followlinks=False):
        for n in dirs + files:
            p = os.path.join(d, n)
            if os.path.islink(p):
                out.append((p, os.path.realpath(p)))
    return out


def regenerable(rel, video_stems):
    base = os.path.basename(rel)
    folder = os.path.dirname(rel)
    if base.endswith(".actors.txt"):
        return True
    stem, ext = os.path.splitext(base)
    if ext.lower() == ".jpg":
        return base.lower() == "poster.jpg" or os.path.join(folder, stem) in video_stems
    return False


def check(videos, name, links):
    d = os.path.join(videos, name)
    b = os.path.join(videos, " Browse", name)
    if os.path.islink(d):
        return False, "is itself a link"
    if not os.path.isdir(b):
        return False, "no folder of that name in Browse"
    rd, rb = os.path.realpath(d), os.path.realpath(b)
    if rb == rd or rb.startswith(rd + os.sep) or rd.startswith(rb + os.sep):
        return False, "Browse copy is a link to it"
    into = [p for p, t in links if (t == rd or t.startswith(rd + os.sep)) and not p.startswith(rd + os.sep)]
    if into:
        return False, "%d link(s) point into it, e.g. %s" % (len(into), into[0])
    vids, others = [], []
    for dp, dirs, files in os.walk(d, followlinks=False):
        for n in dirs + files:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                return False, "contains a link: " + os.path.relpath(p, d)
        for f in files:
            rel = os.path.relpath(os.path.join(dp, f), d)
            (vids if os.path.splitext(f)[1].lower() in VID else others).append(rel)
    if not vids:
        return False, "has no videos"
    total = 0
    for rel in vids:
        a, c = os.path.join(d, rel), os.path.join(b, rel)
        if not os.path.isfile(c):
            return False, "video not in Browse copy: " + rel
        sa, sc = os.path.getsize(a), os.path.getsize(c)
        if sa != sc:
            return False, "different size in Browse: " + rel
        if os.path.samefile(a, c):
            continue                                # one file with two names: nothing to compare
        try:
            if sample(a, sa) != sample(c, sc):
                return False, "different content in Browse: " + rel
        except OSError as e:
            return False, "can't read %s (%s)" % (rel, e.strerror)
        total += sa
    stems = {os.path.splitext(v)[0] for v in vids}
    extra = [o for o in others if not os.path.exists(os.path.join(b, o)) and not regenerable(o, stems)]
    if extra:
        return False, "%d file(s) not in Browse copy, e.g. %s" % (len(extra), extra[0])
    return True, "%d video(s), %.2f GB" % (len(vids), total / 1e9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+", help="Videos folders, e.g. /buffalo/Videos /mnt/expansion/Videos")
    ap.add_argument("--apply", action="store_true", help="really delete (default: list only)")
    a = ap.parse_args()
    for videos in a.videos:
        videos = os.path.abspath(videos)
        if not os.path.isdir(os.path.join(videos, " Browse")):
            print("%s: no ' Browse' folder, skipped" % videos)
            continue
        ro = not os.access(videos, os.W_OK) or os.statvfs(videos).f_flag & os.ST_RDONLY
        links = link_targets(videos)
        names = sorted(n for n in os.listdir(videos)
                       if n != " Browse" and not n.startswith(".") and n != "lost+found"
                       and os.path.isdir(os.path.join(videos, n)))
        ok, gb = [], 0.0
        print("== %s: %d folders to check%s" % (videos, len(names), "  (read-only: listing only)" if ro else ""))
        for n in names:
            good, why = check(videos, n, links)
            print("%s %-55s %s" % ("DELETE" if good else "keep  ", n[:55], why), flush=True)
            if good:
                ok.append(n)
                gb += float(why.split(", ")[1].split()[0])
        print("-- %s: %d of %d folders are exact copies of their Browse folder (%.1f GB)"
              % (videos, len(ok), len(names), gb))
        if a.apply and ok:
            if ro:
                print("   read-only, nothing deleted: sudo mount -o remount,rw <mount> first")
                continue
            log = os.path.expanduser("~/deleted_dup_dirs.txt")
            with open(log, "a") as fh:
                for n in ok:
                    p = os.path.join(videos, n)
                    shutil.rmtree(p)
                    fh.write(p + "\n")
                    print("   deleted", p)
            print("   logged to", log)
    if not a.apply:
        print("\nDry run: nothing deleted. Add --apply to delete the DELETE folders.")


if __name__ == "__main__":
    main()
