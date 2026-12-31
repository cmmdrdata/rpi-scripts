"""sheet_detect.py - tell a screenshot sheet ("contact sheet") from a real poster.

Downloads often come with a picture named like the video that is really a grid of
screenshots (Media Player Classic thumbnails, "Tech Sheet" pages...). Its thumbnails'
edges line up: straight edges running nearly the whole height and the whole width, in a
regular grid of at least 2 columns and 2 rows, in a picture wider than a poster
(posters built from panels of faces have grids too, but they are tall).

    is_sheet(path) -> (True/False, reason)
    python3 sheet_detect.py PICTURE...        (prints the verdict for each)
"""
import sys

from PIL import Image

W = 720                      # pictures are judged at this width
STEP = 18                    # brightness jump that counts as an edge
TALL = 1.3                   # posters are about 1.5 times as tall as wide; sheets are wider
LONG = 0.45                  # an edge line covers this much of the height / width
GROUP = 0.03                 # edges this close together (a gutter's two sides) are one line


def _lines(score, size, long_):
    """Centres of edge lines: runs of positions whose score is high, merged."""
    hits = [i for i, s in enumerate(score) if s >= long_]
    groups = []
    for i in hits:
        if groups and i - groups[-1][-1] <= size * GROUP:
            groups[-1].append(i)
        else:
            groups.append([i])
    return [(g[0], g[-1]) for g in groups]


def _cells(lines, size):
    """Spans between the lines and the picture's edges, slivers (margins) dropped."""
    cuts = [(-1, -1)] + lines + [(size, size)]
    spans = [(a[1] + 1, b[0] - 1) for a, b in zip(cuts, cuts[1:])]
    return [s for s in spans if s[1] - s[0] > size * 0.06]


def _even(spans):
    """The regular run of equal cells (drops a header or footer of another size)."""
    if len(spans) < 2:
        return spans
    sizes = sorted(b - a for a, b in spans)
    med = sizes[len(sizes) // 2]
    return [s for s in spans if abs((s[1] - s[0]) - med) <= 0.2 * med]


def is_sheet(path):
    try:
        im = Image.open(path)
        w, h = im.size                    # read from the header: cheap
        if w < 200 or h < 200:
            return False, "too small"
        if h > w * TALL:         # poster-shaped: posters made of panels look like grids too
            return False, "poster-shaped"
        im.draft("L", (W, W * 3))
        im = im.convert("L")
    except OSError as ex:
        return False, "unreadable: %s" % ex
    im = im.resize((W, max(1, int(h * W / w))))
    w, h = im.size
    data = im.tobytes()
    row = lambda y: data[y * w:(y + 1) * w]
    vscore = [0] * w                      # vertical edges: jump between x-1 and x, per row
    for y in range(0, h, 2):
        r = row(y)
        for x in range(1, w):
            if abs(r[x] - r[x - 1]) > STEP:
                vscore[x] += 1
    n = len(range(0, h, 2))
    vscore = [v / n for v in vscore]
    hscore = [0.0] * h                    # horizontal edges: jump between y-1 and y
    prev = row(0)
    for y in range(1, h):
        r = row(y)
        hscore[y] = sum(1 for x in range(0, w, 2) if abs(r[x] - prev[x]) > STEP) / len(range(0, w, 2))
        prev = r
    # a sheet's edges run through all its thumbnails: allow for a header above the grid
    vlines = _lines(vscore, w, LONG * 0.75)
    hlines = _lines(hscore, h, LONG)
    vin = [l for l in vlines if w * 0.08 < l[0] and l[1] < w * 0.92]
    if not vin or len(hlines) < 2:
        return False, "no grid (%d vertical, %d horizontal edges)" % (len(vin), len(hlines))
    cols = _even(_cells(vlines, w))
    rows = _even(_cells(hlines, h))
    if len(cols) < 2 or len(rows) < 2 or len(cols) * len(rows) < 4:
        return False, "grid too small (%d x %d)" % (len(cols), len(rows))
    return True, "%d x %d grid of screenshots" % (len(cols), len(rows))


if __name__ == "__main__":
    for p in sys.argv[1:]:
        ok, why = is_sheet(p)
        print("%-5s %-34s %s" % ("SHEET" if ok else "-", why, p))
