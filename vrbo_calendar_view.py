#!/usr/bin/env python3
"""vrbo_calendar_view.py - show the Vrbo calendar pictures side by side on the Pi desktop.

One borderless window, half the screen wide (drag a month to move it), with "Vrbo calendar <Mon YYYY>.png" from ~/Desktop: two months
side by side, each scaled to fit its half. Wayward draws this month and the next three;
the ▶ button on the right month scrolls ahead a month, and "◀ This month" on the left
month scrolls back (it also goes back by itself after 5 minutes). vrbo_calendar.py replaces the pictures nightly; this window checks
every minute and redraws when they change. Today's square is highlighted in yellow
(found from the picture's grid lines; left plain if the grid isn't found). Only one copy runs at a time.

    vrbo_calendar_view.py [--dir ~/Desktop]      (q on a keyboard closes it; Esc doesn't,
                                                 since the remote's Back tap sends Esc)
Autostart: ~/.config/autostart/vrbo-calendar-view.desktop
"""
import argparse
import calendar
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
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

GAP = 60                              # see-through space between the two months
TODAY_FILL = (255, 214, 0, 70)        # see-through yellow over today's square
TODAY_EDGE = (245, 170, 0, 255)       # and a thick gold border round it
SHOWN = 2                             # months side by side
BACK_AFTER = 300                      # seconds scrolled ahead before going back to this month

PREFIX = "Vrbo calendar "


def pictures(folder):
    """[(month, path)] for this month and the next three, oldest first."""
    this = dt.date.today().replace(day=1)
    found = []
    for p in glob.glob(os.path.join(folder, PREFIX + "*.png")):
        m = re.search(r"([A-Z][a-z]{2}) (\d{4})\.png$", p)
        if m:
            month = dt.datetime.strptime("%s %s" % m.groups(), "%b %Y").date()
            if month >= this:
                found.append((month, p))
    return sorted(found)[:4]


def grid_lines(im, horizontal):
    """Positions of the calendar's light grey grid lines (runs of adjacent pixels merged)."""
    w, h = im.size
    a = np.asarray(im.convert("RGB"), dtype=np.int16)
    grey = (np.abs(a - np.array([203, 213, 225])) < 12).all(axis=2)
    if horizontal:
        # > 1/10 of the width: the first and last weeks' lines can span just one square
        hits = np.nonzero(grey[:, ::2].sum(axis=1) > w / 20)[0].tolist()
    else:
        hits = np.nonzero(grey[::2, :].sum(axis=0) > h / 4)[0].tolist()
    lines = []
    for v in hits:
        if lines and v - lines[-1][-1] <= 2:
            lines[-1].append(v)
        else:
            lines.append([v])
    return [sum(run) / len(run) for run in lines]


def regular(found, count, size):
    """count evenly spaced grid lines from the ones found: at a small size the outermost
    lines are soft and get missed, so the rest are extended by the spacing (to the far
    end, where the picture's tight crop puts the grid's last line)."""
    if len(found) < 2:
        return found
    diffs = [b - a for a, b in zip(found, found[1:])]
    med = sorted(diffs)[len(diffs) // 2]
    pitch = sum(d for d in diffs if abs(d - med) < 0.15 * med) / max(1, sum(abs(d - med) < 0.15 * med for d in diffs))
    best = []                               # the longest run of lines one pitch apart:
    for k in range(len(found)):             # drops a bar's soft edge taken for a line
        run = [found[k]]
        for v in found[k + 1:]:
            if abs(v - run[-1] - pitch) < 0.15 * pitch:
                run.append(v)
        best = max(best, run, key=len)
    end = best[-1]
    while end + pitch <= size + 2:
        end += pitch
    return [end - i * pitch for i in range(count - 1, -1, -1)]


def with_today(path, month, today):
    """(pixbuf, first_week): the picture, today's square highlighted if today is in this
    month, and the middle of its first week's row as a fraction of the picture's height."""
    im = Image.open(path).convert("RGB")
    weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(month.year, month.month)
    rows = grid_lines(im, True)
    if len(rows) >= 2 and len(rows) != len(weeks) + 1:
        rows = regular(rows, len(weeks) + 1, im.height)
    first_week = (rows[0] + rows[1]) / 2 / im.height if len(rows) >= 2 else 0.2
    if (month.year, month.month) == (today.year, today.month):
        cols = grid_lines(im, False)
        if len(cols) != 8:
            cols = regular(cols, 8, im.width)
        if len(cols) == 8 and len(rows) == len(weeks) + 1:      # grid found as expected
            r = next(i for i, wk in enumerate(weeks) if today.day in wk)
            c = weeks[r].index(today.day)
            box = (cols[c] + 2, rows[r] + 2, cols[c + 1] - 2, rows[r + 1] - 2)
            over = Image.new("RGBA", im.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(over)
            d.rectangle(box, fill=TODAY_FILL)
            d.rectangle(box, outline=TODAY_EDGE, width=max(3, round(12 * im.width / 2170)))
            im = Image.alpha_composite(im.convert("RGBA"), over).convert("RGB")
    w, h = im.size
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(im.tobytes()),
                                           GdkPixbuf.Colorspace.RGB, False, 8, w, h, w * 3), first_week


class Viewer(Gtk.Window):
    def __init__(self, folder):
        super().__init__(title="Vrbo calendar")
        self.folder, self.seen, self.pix, self.size = folder, None, [], None
        self.all, self.offset, self.moved = [], 0, 0.0
        self.rows, self.back = [], None
        self.set_icon_name("x-office-calendar")
        # no title bar and a see-through background: the desktop shows between the months
        self.set_decorated(False)
        bar = Gtk.Box()                         # an empty title bar of our own, so the window
        bar.set_size_request(-1, 0)             # manager doesn't draw one across both months
        self.set_titlebar(bar)
        visual = self.get_screen().get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)
            self.set_app_paintable(True)
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window, box, image, overlay { background-color: rgba(0,0,0,0); }
            button.cal-nav { background-image: none; background-color: rgba(20,20,28,0.30);
                             color: #ffffff; border: 2px solid rgba(255,255,255,0.45);
                             text-shadow: 0 0 3px #000000, 0 0 6px #000000;
                             border-radius: 24px; padding: 6px 16px; margin: 10px;
                             font-size: 22px; font-weight: bold; box-shadow: none; }
            button.cal-nav:hover { background-color: rgba(245,170,0,0.55); }
        """)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        from gi.repository import Gdk
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect("button-press-event", self.drag)
        from gi.repository import Gdk
        mon = Gdk.Display.get_default().get_monitor(0)
        # half the screen's width, tall enough for two months side by side
        w = max(640, mon.get_geometry().width // 2) if mon else 960
        self.set_default_size(w + GAP, int(w / 2 * 1685 / 2171) + 4)
        self.box = Gtk.Box(spacing=GAP, homogeneous=True)
        self.add(self.box)
        self.images = []
        self.note = Gtk.Label(label="No Vrbo calendar pictures yet (they arrive from wayward at 3:40 am)")
        self.connect("key-press-event", self.key)
        self.connect("size-allocate", self.resized)
        self.connect("destroy", Gtk.main_quit)
        self.reload()
        GLib.timeout_add_seconds(60, self.reload)
        self.show_all()

    def reload(self):
        today = dt.date.today()
        files = [(m, f) for m, f in pictures(self.folder) if os.path.exists(f)]
        state = [today] + [(f, os.path.getmtime(f)) for _, f in files]
        if state != self.seen:                  # new pictures, or a new day to highlight
            self.seen, self.all = state, []
            for m, f in files:
                try:
                    self.all.append(with_today(f, m, today))
                except (OSError, GLib.Error):
                    pass
            self.layout()
        elif self.offset and GLib.get_monotonic_time() / 1e6 - self.moved > BACK_AFTER:
            self.scroll(-self.offset)
        return True

    def layout(self):
        """Show months offset..offset+1, with the scroll buttons over them."""
        self.offset = max(0, min(self.offset, len(self.all) - SHOWN))
        shown = self.all[self.offset:self.offset + SHOWN]
        self.pix = [pb for pb, _f in shown]
        self.rows = [f for _pb, f in shown]
        self.back = None
        for child in self.box.get_children():
            self.box.remove(child)
        self.images = []
        for k, pb in enumerate(self.pix):
            ov, im = Gtk.Overlay(), Gtk.Image()
            ov.add(im)
            self.images.append(im)
            if k == 0 and self.offset > 0:
                self.back = self.nav("◀  This month", -self.offset, Gtk.Align.START)
                ov.add_overlay(self.back)
            if k == len(self.pix) - 1 and self.offset + SHOWN < len(self.all):
                ov.add_overlay(self.nav("▶", 1, Gtk.Align.END))
            self.box.pack_start(ov, True, True, 0)
        if not self.pix:
            self.box.pack_start(self.note, True, True, 0)
        self.box.show_all()
        self.size = None
        self.fit()

    def nav(self, text, step, side):
        b = Gtk.Button(label=text)
        b.get_style_context().add_class("cal-nav")
        b.set_halign(side)
        b.set_valign(Gtk.Align.CENTER if step > 0 else Gtk.Align.START)    # back: moved to the
        # first week's row in fit(), once the picture's size on screen is known
        b.connect("clicked", lambda _b: self.scroll(step))
        return b

    def scroll(self, step):
        self.offset += step
        self.moved = GLib.get_monotonic_time() / 1e6
        self.layout()

    def resized(self, _w, _alloc):
        GLib.idle_add(self.fit)

    def fit(self):
        w, h = self.box.get_allocated_width(), self.box.get_allocated_height()
        if w < 50 or h < 50 or not self.pix or self.size == (w, h, len(self.pix)):
            return False
        self.size = (w, h, len(self.pix))
        slot = (w - GAP * (len(self.pix) - 1)) / len(self.pix)
        for im, pb in zip(self.images, self.pix):
            sc = min(slot / pb.get_width(), h / pb.get_height())
            im.set_from_pixbuf(pb.scale_simple(max(int(pb.get_width() * sc), 1),
                                               max(int(pb.get_height() * sc), 1),
                                               GdkPixbuf.InterpType.HYPER))
        if self.back is not None and self.pix:
            ph = self.pix[0].get_height() * min(slot / self.pix[0].get_width(), h / self.pix[0].get_height())
            bh = self.back.get_preferred_height()[1] + 20               # its height plus margins
            self.back.set_margin_top(max(0, int((h - ph) / 2 + self.rows[0] * ph - bh / 2)))
        return False

    def drag(self, _w, ev):
        if ev.button == 1:                      # drag either month to move the window
            self.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
        return True

    def key(self, _w, ev):
        from gi.repository import Gdk
        if ev.keyval == Gdk.KEY_q:              # not Esc: the remote's Back sends Esc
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
