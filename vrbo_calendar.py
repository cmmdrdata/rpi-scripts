#!/usr/bin/env python3
"""vrbo_calendar.py - put wayward's Vrbo calendar pictures on the Pi desktop.

Wayward draws vrbo_calendar_<Mon>_<YYYY>.png hourly (next month's only from the 19th),
its nightly snapshot (wayward-db-backup) includes this month's and next month's, and
pull-wayward-db.sh copies that snapshot to /buffalo/wayward/YYYY-MM-DD/ at 03:15.
This copies the pictures from the newest snapshot to ~/Desktop as
"Vrbo calendar Dec 2026.png" etc. (double-click opens them in the picture viewer),
and removes ones of past months that it put there.

    python3 vrbo_calendar.py [--desktop DIR] [--snapshots DIR]

Cron (after the pull):  40 3 * * * /usr/bin/python3 -I $HOME/bin/vrbo_calendar.py
"""
import argparse
import datetime as dt
import glob
import os
import re
import shutil

PREFIX = "Vrbo calendar "


def month_of(text):
    m = re.search(r"([A-Z][a-z]{2})[_ ](\d{4})\.png$", text)
    return dt.datetime.strptime("%s %s" % m.groups(), "%b %Y").date() if m else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--desktop", default=os.path.expanduser("~/Desktop"))
    ap.add_argument("--snapshots", default="/buffalo/wayward")
    a = ap.parse_args()
    snaps = sorted(d for d in glob.glob(os.path.join(a.snapshots, "20??-??-??"))
                   if glob.glob(os.path.join(d, "vrbo_calendar_*.png")))
    if not snaps:
        raise SystemExit("no calendar pictures in any snapshot under %s" % a.snapshots)
    snap = snaps[-1]
    this = dt.date.today().replace(day=1)
    now = dt.datetime.now().strftime("%F %T")
    for src in sorted(glob.glob(os.path.join(snap, "vrbo_calendar_*.png"))):
        month = month_of(src)
        if not month or month < this:
            continue
        dst = os.path.join(a.desktop, "%s%s.png" % (PREFIX, month.strftime("%b %Y")))
        shutil.copyfile(src, dst + ".tmp")
        os.replace(dst + ".tmp", dst)
        print("%s %s <- %s" % (now, dst, src))
    for old in glob.glob(os.path.join(a.desktop, PREFIX + "*.png")):
        month = month_of(old)
        if month and month < this:
            os.remove(old)
            print("%s removed past month %s" % (now, old))


if __name__ == "__main__":
    main()
