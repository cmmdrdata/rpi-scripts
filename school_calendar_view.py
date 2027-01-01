#!/usr/bin/env python3
"""school_calendar_view.py - the school year calendar (one page, 12 months) in a window on
the Pi desktop, with today's square highlighted in gold.

    school_calendar_view.py --make CALENDAR.pdf   picture + where every date is, from the PDF
    school_calendar_view.py                       show it (autostart; q closes it, not Esc,
                                                  since the remote's Back tap sends Esc)

--make draws the PDF as ~/Desktop/School calendar <years>.png and saves the box of every
date's square in ~/.local/share/school-calendar/cells.json, read from the PDF's own text
positions (pdftotext -bbox), so the highlight lands on the right square. The window is
borderless, about 60% of the screen's height; drag it to move it. It checks every minute
and moves the highlight when the day changes; months that are over are greyed out. Only one copy runs at a time.
Autostart: ~/.config/autostart/school-calendar-view.desktop
"""
import argparse
import calendar
import datetime as dt
import fcntl
import glob
import html
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile

DATA = os.path.expanduser("~/.local/share/school-calendar")
CELLS = os.path.join(DATA, "cells.json")
DESKTOP = os.path.expanduser("~/Desktop")
DPI = 160
PAD = 20
TODAY_FILL = (255, 230, 0, 165)        # bright yellow over today's square
TODAY_RING = (230, 0, 60, 255)         # thick red ring round it, edged in white
PAST_FILL = (90, 90, 90, 150)          # see-through grey over months that are over
TODAY_EDGE = (245, 170, 0, 255)
MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
DAY = re.compile(r"^(\d{1,2})[*^]*$")


# ------------------------------------------------------------------ --make
def words(pdf):
    """[(text, x0, y0, x1, y1)] in PDF points, in reading order."""
    with tempfile.TemporaryDirectory() as t:
        out = os.path.join(t, "w.html")
        subprocess.run(["pdftotext", "-bbox", "-f", "1", "-l", "1", pdf, out], check=True)
        text = open(out, encoding="utf-8").read()
    page = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', text)
    ws = [(html.unescape(t), float(a), float(b), float(c), float(d)) for a, b, c, d, t in
          re.findall(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', text)]
    return ws, float(page.group(1)), float(page.group(2))


def find_cells(ws, page_w):
    """{'YYYY-MM-DD': (x0, y0, x1, y1)} in PDF points, for every date on the calendar."""
    heads = []                                  # month titles: 'July' then a bare year
    for i, (t, x0, y0, x1, y1) in enumerate(ws[:-1]):
        nt, nx0, ny0 = ws[i + 1][0], ws[i + 1][1], ws[i + 1][2]
        if t in MONTHS and re.fullmatch(r"20\d\d", nt) and abs(ny0 - y0) < 2 and nx0 - x1 < 15:
            side = "L" if x1 < page_w * 0.4 else "R" if x0 > page_w * 0.6 else None
            if side:
                heads.append((side, y0, int(nt), MONTHS[t]))
    cells = {}
    for side in "LR":
        col = sorted(h for h in heads if h[0] == side)
        for k, (_s, top, year, month) in enumerate(col):
            bottom = col[k + 1][1] if k + 1 < len(col) else 1e9
            inside = lambda x: x < page_w * 0.4 if side == "L" else x > page_w * 0.6
            days = [(int(DAY.match(t).group(1)), (x0 + x1) / 2, (y0 + y1) / 2)
                    for t, x0, y0, x1, y1 in ws
                    if DAY.match(t) and inside((x0 + x1) / 2) and top < y0 < bottom - 2]
            n = calendar.monthrange(year, month)[1]
            days = [d for d in days if 1 <= d[0] <= n]
            if len({d for d, _x, _y in days}) != n:
                raise SystemExit(f"{calendar.month_name[month]} {year}: found {len(days)} dates, expected {n}")
            xs = sorted({round(x) for _d, x, _y in days})
            ys = sorted({round(y) for _d, _x, y in days})
            cw = statistics.median(b - a for a, b in zip(xs, xs[1:]) if b - a > 5)
            ch = statistics.median(b - a for a, b in zip(ys, ys[1:]) if b - a > 3)
            for d, x, y in days:
                cells[dt.date(year, month, d).isoformat()] = (x - cw / 2, y - ch / 2, x + cw / 2, y + ch / 2)
    return cells


def make(pdf):
    from PIL import Image, ImageChops
    ws, page_w, _page_h = words(pdf)
    cells = find_cells(ws, page_w)
    first, last = min(cells), max(cells)
    years = f"{first[:4]}-{last[2:4]}"
    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["pdftoppm", "-png", "-r", str(DPI), "-singlefile", pdf, os.path.join(t, "p")], check=True)
        im = Image.open(os.path.join(t, "p.png")).convert("RGB")
    box = ImageChops.difference(im, Image.new("RGB", im.size, "white")).point(lambda v: 255 if v > 20 else 0).getbbox()
    cx, cy = max(0, box[0] - PAD), max(0, box[1] - PAD)
    im = im.crop((cx, cy, min(im.width, box[2] + PAD), min(im.height, box[3] + PAD)))
    k = DPI / 72
    px = {d: [round(a * k - cx), round(b * k - cy), round(c * k - cx), round(e * k - cy)]
          for d, (a, b, c, e) in cells.items()}
    os.makedirs(DATA, exist_ok=True)
    png = os.path.join(DESKTOP, f"School calendar {years}.png")
    im.save(png)
    with open(CELLS + ".tmp", "w") as fh:
        json.dump({"picture": png, "cells": px}, fh)
    os.replace(CELLS + ".tmp", CELLS)
    print(f"{png}: {im.size[0]}x{im.size[1]}, {len(px)} dates from {first} to {last}")


# ------------------------------------------------------------------ viewer
def run_viewer():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
    from PIL import Image, ImageDraw

    def picture(today):
        info = json.load(open(CELLS))
        im = Image.open(info["picture"]).convert("RGB")
        box = info["cells"].get(today.isoformat())
        over = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(over)
        # months that are over: greyed out, title bar and all
        months = {}
        for day, b in info["cells"].items():
            months.setdefault(day[:7], []).append((day, b))
        for ym, days in months.items():
            if max(day for day, _b in days) >= today.isoformat():
                continue
            x0 = min(b[0] for _d, b in days); x1 = max(b[2] for _d, b in days)
            y0 = min(b[1] for _d, b in days); y1 = max(b[3] for _d, b in days)
            row = days[0][1][3] - days[0][1][1]
            d.rectangle((x0, y0 - 2 * row - 2, x1, y1), fill=PAST_FILL)
        if box:
            x0, y0, x1, y1 = box
            d.rectangle(box, fill=TODAY_FILL)
            d.rectangle(box, outline=TODAY_EDGE, width=4)
            # a red ring well outside the square, so today stands out at a glance
            px, py = (x1 - x0) * 0.45 + 10, (y1 - y0) * 0.7 + 10
            ring = (x0 - px, y0 - py, x1 + px, y1 + py)
            d.ellipse((ring[0] - 4, ring[1] - 4, ring[2] + 4, ring[3] + 4), outline=(255, 255, 255, 255), width=14)
            d.ellipse(ring, outline=TODAY_RING, width=9)
        im = Image.alpha_composite(im.convert("RGBA"), over).convert("RGB")
        w, h = im.size
        return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(im.tobytes()),
                                               GdkPixbuf.Colorspace.RGB, False, 8, w, h, w * 3)

    class Viewer(Gtk.Window):
        def __init__(self):
            super().__init__(title="School calendar")
            self.seen, self.pb, self.size = None, None, None
            self.set_icon_name("x-office-calendar")
            self.set_decorated(False)
            bar = Gtk.Box()
            bar.set_size_request(-1, 0)
            self.set_titlebar(bar)
            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", self.drag)
            self.connect("key-press-event", self.key)
            mon = Gdk.Display.get_default().get_monitor(0)
            h = int(mon.get_geometry().height * 0.6) if mon else 640      # 60% of the screen's height
            self.set_default_size(int(h * 1216 / 1512), h)
            self.image = Gtk.Image()
            self.add(self.image)
            self.connect("size-allocate", lambda *_: GLib.idle_add(self.fit))
            self.connect("destroy", Gtk.main_quit)
            self.reload()
            GLib.timeout_add_seconds(60, self.reload)
            self.show_all()

        def reload(self):
            today = dt.date.today()
            try:
                state = (today, os.path.getmtime(CELLS))
            except OSError:
                return True
            if state != self.seen:
                try:
                    self.pb = picture(today)
                    self.seen, self.size = state, None
                    self.fit()
                except (OSError, ValueError, KeyError, GLib.Error):
                    pass
            return True

        def fit(self):
            w, h = self.get_allocated_width(), self.get_allocated_height()
            if not self.pb or w < 50 or h < 50 or self.size == (w, h):
                return False
            self.size = (w, h)
            sc = min(w / self.pb.get_width(), h / self.pb.get_height())
            self.image.set_from_pixbuf(self.pb.scale_simple(max(int(self.pb.get_width() * sc), 1),
                                                            max(int(self.pb.get_height() * sc), 1),
                                                            GdkPixbuf.InterpType.BILINEAR))
            return False

        def drag(self, _w, ev):
            if ev.button == 1:
                self.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
            return True

        def key(self, _w, ev):
            if ev.keyval == Gdk.KEY_q:
                self.destroy()

    lock = open(os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "school-calendar-view.lock"), "w")
    try:
        fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("already running")
    Viewer()
    Gtk.main()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--make", metavar="PDF", help="make the picture and date boxes from the calendar PDF")
    a = ap.parse_args()
    if a.make:
        make(a.make)
    else:
        run_viewer()


if __name__ == "__main__":
    main()
