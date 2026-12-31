#!/usr/bin/env python3
"""vrbo_calendar_view.py - show the Vrbo calendar pictures side by side on the Pi desktop.

One maximized window with "Vrbo calendar <Mon YYYY>.png" from ~/Desktop (this month on
the left, next month on the right once wayward has drawn it, from the 19th), each scaled
to fit its half. vrbo_calendar.py replaces the pictures nightly; this window checks
every 5 minutes and redraws when they change. Only one copy runs at a time.

    vrbo_calendar_view.py [--dir ~/Desktop]      (Esc or q closes it)
Autostart: ~/.config/autostart/vrbo-calendar-view.desktop
"""
import argparse
import datetime as dt
import fcntl
import glob
import os
import re
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib, Gtk  # noqa: E402

PREFIX = "Vrbo calendar "


def pictures(folder):
    this = dt.date.today().replace(day=1)
    found = []
    for p in glob.glob(os.path.join(folder, PREFIX + "*.png")):
        m = re.search(r"([A-Z][a-z]{2}) (\d{4})\.png$", p)
        if m:
            month = dt.datetime.strptime("%s %s" % m.groups(), "%b %Y").date()
            if month >= this:
                found.append((month, p))
    return [p for _, p in sorted(found)[:2]]


class Viewer(Gtk.Window):
    def __init__(self, folder):
        super().__init__(title="Vrbo calendar")
        self.folder, self.seen, self.pix, self.size = folder, None, [], None
        self.set_icon_name("x-office-calendar")
        self.set_default_size(1600, 900)
        self.box = Gtk.Box(spacing=0, homogeneous=True)
        self.add(self.box)
        self.images = []
        self.note = Gtk.Label(label="No Vrbo calendar pictures yet (they arrive from wayward at 3:40 am)")
        self.connect("key-press-event", self.key)
        self.connect("size-allocate", self.resized)
        self.connect("destroy", Gtk.main_quit)
        self.reload()
        GLib.timeout_add_seconds(300, self.reload)
        self.maximize()
        self.show_all()

    def reload(self):
        files = pictures(self.folder)
        state = [(f, os.path.getmtime(f)) for f in files if os.path.exists(f)]
        if state != self.seen:
            self.seen, self.pix = state, []
            for f, _ in state:
                try:
                    self.pix.append(GdkPixbuf.Pixbuf.new_from_file(f))
                except GLib.Error:
                    pass
            for child in self.box.get_children():
                self.box.remove(child)
            self.images = [Gtk.Image() for _ in self.pix]
            for im in self.images or [self.note]:
                self.box.pack_start(im, True, True, 0)
            self.box.show_all()
            self.size = None
            self.fit()
        return True

    def resized(self, _w, _alloc):
        GLib.idle_add(self.fit)

    def fit(self):
        w, h = self.box.get_allocated_width(), self.box.get_allocated_height()
        if w < 50 or h < 50 or not self.pix or self.size == (w, h, len(self.pix)):
            return False
        self.size = (w, h, len(self.pix))
        slot = w / len(self.pix)
        for im, pb in zip(self.images, self.pix):
            sc = min(slot / pb.get_width(), h / pb.get_height())
            im.set_from_pixbuf(pb.scale_simple(max(int(pb.get_width() * sc), 1),
                                               max(int(pb.get_height() * sc), 1),
                                               GdkPixbuf.InterpType.BILINEAR))
        return False

    def key(self, _w, ev):
        from gi.repository import Gdk
        if ev.keyval in (Gdk.KEY_Escape, Gdk.KEY_q):
            self.destroy()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=os.path.expanduser("~/Desktop"))
    a = ap.parse_args()
    lock = open(os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "vrbo-calendar-view.lock"), "w")
    try:
        fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("already running")
    Viewer(a.dir)
    Gtk.main()


if __name__ == "__main__":
    main()
