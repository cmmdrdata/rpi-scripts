#!/usr/bin/env python3
"""vrbo_calendar.py - put wayward's Vrbo calendar pictures on the Pi desktop.

Wayward draws vrbo_calendar_<Mon>_<YYYY>.png hourly (next month's only from the 19th),
its nightly snapshot (wayward-db-backup) includes this month's and next month's, and
pull-wayward-db.sh copies that snapshot to /buffalo/wayward/YYYY-MM-DD/ at 03:15.
This copies the pictures from the newest snapshot to ~/Desktop as
"Vrbo calendar Dec 2026.png" etc. (double-click opens them in the picture viewer),
and removes ones of past months that it put there.

    python3 vrbo_calendar.py [--desktop DIR] [--snapshots DIR]
    python3 vrbo_calendar.py --pull      fetch the pictures from wayward now, using the
                                         restricted key (wayward-db-send "calendar"); wayward
                                         publishes each picture as soon as it draws it

--pull reads where wayward is from vrbo_calendar.ini next to this script (not in git;
see vrbo_calendar.ini.example):
    [wayward]
    host = dbbackup@<wayward's address>
    key = ~/.ssh/<the restricted key>
A picture is only replaced when it has changed, so the desktop viewer redraws only then.
Cron:  40 3 * * *        /usr/bin/python3 -I $HOME/bin/vrbo_calendar.py
       */10 7-21 * * *   /usr/bin/python3 -I $HOME/bin/vrbo_calendar.py --pull
"""
import argparse
import datetime as dt
import glob
import os
import re
import shutil
import subprocess
import tempfile

PREFIX = "Vrbo calendar "
CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vrbo_calendar.ini")


def wayward():
    """(host, key) for --pull, from vrbo_calendar.ini (kept out of git)."""
    import configparser
    c = configparser.ConfigParser()
    if not c.read(CONFIG) or not c.has_option("wayward", "host") or not c.has_option("wayward", "key"):
        raise SystemExit("--pull needs %s with [wayward] host = ... and key = ..." % CONFIG)
    return c["wayward"]["host"], os.path.expanduser(c["wayward"]["key"])


def month_of(text):
    m = re.search(r"([A-Z][a-z]{2})[_ ](\d{4})\.png$", text)
    return dt.datetime.strptime("%s %s" % m.groups(), "%b %Y").date() if m else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--desktop", default=os.path.expanduser("~/Desktop"))
    ap.add_argument("--snapshots", default="/buffalo/wayward")
    ap.add_argument("--pull", action="store_true", help="fetch the pictures from wayward now")
    a = ap.parse_args()
    if a.pull:
        host, key = wayward()
        with tempfile.TemporaryDirectory() as tmp:
            ssh = subprocess.Popen(["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=30",
                                    host, "calendar"], stdout=subprocess.PIPE)
            tar = subprocess.run(["tar", "-C", tmp, "-xf", "-", "--wildcards", "vrbo_calendar_*.png"],
                                 stdin=ssh.stdout)
            ssh.stdout.close()
            if ssh.wait() != 0 or tar.returncode != 0:
                raise SystemExit("could not fetch the calendar pictures from wayward")
            copy(tmp, a.desktop)
        return
    snaps = sorted(d for d in glob.glob(os.path.join(a.snapshots, "20??-??-??"))
                   if glob.glob(os.path.join(d, "vrbo_calendar_*.png")))
    if not snaps:
        raise SystemExit("no calendar pictures in any snapshot under %s" % a.snapshots)
    copy(snaps[-1], a.desktop)


def same(a, b):
    try:
        with open(a, "rb") as x, open(b, "rb") as y:
            return x.read() == y.read()
    except OSError:
        return False


def copy(snap, desktop):
    class A:
        pass
    a = A()
    a.desktop = desktop
    this = dt.date.today().replace(day=1)
    now = dt.datetime.now().strftime("%F %T")
    for src in sorted(glob.glob(os.path.join(snap, "vrbo_calendar_*.png"))):
        month = month_of(src)
        if not month or month < this:
            continue
        dst = os.path.join(a.desktop, "%s%s.png" % (PREFIX, month.strftime("%b %Y")))
        if same(src, dst):
            continue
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
