#!/usr/bin/env python3
"""Build the animated ASCII artwork and README.md for the GitHub profile.

  * Name: a big ASCII script lockup where character density follows stroke
    weight. It is written in pen order (ink flows along each stroke), every
    character landing as a hot glyph that cools. It never settles: a glint
    re-writes it every 10 s, ~260 characters flicker and a wave of ink sweeps
    through every 9 s.
  * Stars: anchor sparkles plus more scattered into free space, twinkling
    dust, and dotted constellation lines (a spanning tree over the stars)
    that draw themselves and fade to a faint map. Falling stars streak down
    at staggered intervals.
  * Terminal: ./build portfolio with a spinner and progress bar, then
    whoami / cat now.txt / ls links/. The links are ASCII boxes that draw
    outward from their corners.

GitHub serves README images through a proxy that blocks webfonts and scripts,
so every character is an outlined glyph (<use> of a <path>) and all motion
lives inside the SVG.

Timing model
  * One-shot events (appear, swap) are SMIL <set>s grouped into 30 ms buckets.
    Chrome drops short CSS animations whose window passes while a busy page
    stalls an <img> SVG, which left characters hidden; SMIL always lands.
  * Ambient loops (shimmer, flicker, twinkle, comets) are CSS, so they stop
    under prefers-reduced-motion. Comets rest off-canvas, so the still frame
    stays clean.

Edit CONTENT below (anything in [square brackets] renders muted as a
placeholder), then run:

    FONT_DIR=/path/to/fonts python3 design/build.py

Needs: pillow, numpy, fonttools, uharfbuzz.
Fonts (SIL OFL, github.com/google/fonts and github.com/IBM/plex):
  PinyonScript-Regular.ttf, IBMPlexMono-Medium.ttf
"""
import heapq
import html
import math
import os
import random
from pathlib import Path

import numpy as np
import uharfbuzz as hb
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = Path(os.environ.get("FONT_DIR", ROOT / "design" / ".fonts"))
OUT = ROOT / "assets"

# ---------------------------------------------------------------- content --
CONTENT = {
    "name": "Barbara Łuć",
    "role": "[Role]",
    "city": "[City]",
    "now": "[one sentence on what you design, and for whom]",
    "nav": [("portfolio", "#"), ("brand-work", "#"), ("behance", "#"), ("contact", "#")],
    "linkedin": "https://www.linkedin.com/in/barbara-%C5%82u%C4%87-116981446/",
}

THEMES = {
    "light": dict(ink="#000000", muted="#6e7781"),
    "dark": dict(ink="#e6edf3", muted="#8b949e"),
}

SCRIPT = "PinyonScript-Regular.ttf"
MONO = "IBMPlexMono-Medium.ttf"
HOT = "@%&$*=~"
SCALE = 880 / 1200  # the profile README column is about 880px wide


def n(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


class Face:
    """Outlines text to SVG path data with HarfBuzz shaping."""

    def __init__(self, file):
        data = (FONTS / file).read_bytes()
        self.hb = hb.Font(hb.Face(data))
        self.tt = TTFont(FONTS / file)
        self.upm = self.tt["head"].unitsPerEm
        self.gs = self.tt.getGlyphSet()
        self.order = self.tt.getGlyphOrder()

    def _shape(self, text):
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb, buf, {"kern": True, "liga": True})
        return buf.glyph_infos, buf.glyph_positions

    def width(self, text, size):
        _, poss = self._shape(text)
        return sum(p.x_advance for p in poss) * size / self.upm

    def path(self, text, x, y, size):
        s = size / self.upm
        infos, poss = self._shape(text)
        pen = SVGPathPen(self.gs, ntos=lambda v: f"{v:.1f}".removesuffix(".0"))
        cx = 0
        for info, pos in zip(infos, poss):
            t = (s, 0, 0, -s, x + (cx + pos.x_offset) * s, y - pos.y_offset * s)
            self.gs[self.order[info.codepoint]].draw(TransformPen(pen, t))
            cx += pos.x_advance
        return pen.getCommands()


_mono = None


def mono():
    global _mono
    if _mono is None:
        _mono = Face(MONO)
    return _mono


def advance(size):
    return mono().width("M", size)


CSS = """
@keyframes flA{0%{opacity:1}72%{opacity:0}88%{opacity:1}}
@keyframes flB{0%{opacity:0}72%{opacity:1}88%{opacity:0}}
@keyframes tw{0%,100%{opacity:.2;transform:scale(.62)}50%{opacity:1;transform:scale(1)}}
@keyframes sh{0%,100%{opacity:0}3%,6%{opacity:1}11%{opacity:0}}
.tw{transform-box:fill-box;transform-origin:center}
@media (prefers-reduced-motion:reduce){*{animation:none!important}.cur{display:none}}
"""


class Glyphs:
    """One outlined <path> per (char, size), referenced with <use>."""

    def __init__(self):
        self.defs = {}

    def id(self, ch, size):
        key = f"g{ord(ch):x}_{n(size).replace('.', 'p')}"
        if key not in self.defs:
            self.defs[key] = f'<path id="{key}" d="{mono().path(ch, 0, 0, size)}"/>'
        return key

    def svg(self):
        return "".join(self.defs.values())


def svg(w, h, body, title, g, extra_css="", extra_defs=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'role="img" aria-label="{html.escape(title)}"><title>{html.escape(title)}</title>'
            f'<style>{CSS}{extra_css}</style><defs>{g.svg()}{extra_defs}</defs>{body}</svg>\n')


def at(d, to=1):
    """SMIL child: snap opacity at `d` seconds and hold it."""
    return f'<set attributeName="opacity" to="{to}" begin="{n(d)}s" fill="freeze"/>'


class Timeline:
    """Elements bucketed by (on, off) time at 30 ms grain: one <g> plus <set>s per bucket."""
    Q = .03

    def __init__(self):
        self.b = {}

    def add(self, on, el, off=None):
        k = (round(on / self.Q), None if off is None else round(off / self.Q))
        self.b.setdefault(k, []).append(el)

    def svg(self):
        out = []
        for (on, off), v in sorted(self.b.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
            sets = at(on * self.Q) + ("" if off is None else at(off * self.Q, 0))
            out.append(f'<g opacity="0">{sets}{"".join(v)}</g>')
        return "".join(out)


# ------------------------------------------------------------ rasterising --
def lockup_grid(items, cell_w, cell_h, W, H, bold=.02, oversample=4):
    """Ink coverage per cell over a W x H banner; items are (text, x, baseline, size)."""
    k = oversample
    img = Image.new("L", (int(W * k), int(H * k)), 0)
    dr = ImageDraw.Draw(img)
    for text, x, base, size in items:
        f = ImageFont.truetype(str(FONTS / SCRIPT), int(size * k))
        dr.text((x * k, base * k), text, font=f, fill=255, anchor="ls",
                stroke_width=int(size * k * bold), stroke_fill=255)
    cols, rows = int(W / cell_w), int(H / cell_h)
    img = img.crop((0, 0, int(cols * cell_w * k), int(rows * cell_h * k)))
    return np.asarray(img.resize((cols, rows), Image.BOX), dtype=np.float32) / 255.0


RAMP = [(0.07, "."), (0.17, "-"), (0.30, "+"), (0.46, "#")]
NEXT = {".": "-", "-": "+", "+": "#", "#": "+"}


def to_char(v):
    out = None
    for th, c in RAMP:
        if v >= th:
            out = c
    return out


def cells_of(grid):
    rows, cols = grid.shape
    return [(c, r, ch) for r in range(rows) for c in range(cols) if (ch := to_char(grid[r, c]))]


# ------------------------------------------------------- shared elements --
def typed(g, text, x, y, size, ink, muted, start, cps=30, instant=False):
    """Mono text that types itself; [placeholders] in the muted colour."""
    adv = advance(size)
    tl, t, inb = Timeline(), start, False
    for i, ch in enumerate(text):
        if ch == "[":
            inb = True
        if ch != " ":
            tl.add(start if instant else t,
                   f'<use href="#{g.id(ch, size)}" x="{n(x + i * adv)}" y="{n(y)}" fill="{muted if inb else ink}"/>')
        if ch == "]":
            inb = False
        if not instant:
            t += 1 / cps
    return tl.svg(), (start if instant else t)


def star_points(arms, seed):
    rng = random.Random(seed)
    pts = set()
    for k in range(2, arms + 1):
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            pts.add((dx * k, dy * k))
    for dx in range(-2, 3):
        dy = 2 - abs(dx)
        pts.add((dx, dy))
        pts.add((dx, -dy))
    for _ in range(arms // 2):
        k = rng.randint(2, arms)
        pts.add((rng.choice((-1, 1)), k * rng.choice((-1, 1))) if rng.random() < .5
                else (k * rng.choice((-1, 1)), rng.choice((-1, 1))))
    return pts


def dot_sparkle(cx, cy, arms, s, r, ink, delay, dur, seed):
    """Four-point star in dots: long arms around a hollow diamond core."""
    dots = "".join(f'<circle cx="{n(cx + dx * s)}" cy="{n(cy + dy * s)}" r="{n(r)}"/>'
                   for dx, dy in star_points(arms, seed))
    return (f'<g opacity="0">{at(delay)}<g class="tw" fill="{ink}" '
            f'style="animation:tw {n(dur)}s ease-in-out {n(delay)}s infinite">{dots}</g></g>')


def comet_css(name, x0, y0, x1, y1, active=.16):
    """Keyframes that streak a group from (x0,y0) to (x1,y1), fading in and
    out on the way, then rest invisible for the rest of the period."""
    p = active * 100
    return (f"@keyframes {name}{{0%{{transform:translate({n(x0)}px,{n(y0)}px);opacity:0}}"
            f"{n(p * .1)}%,{n(p * .7)}%{{opacity:1}}"
            f"{n(p)}%,100%{{transform:translate({n(x1)}px,{n(y1)}px);opacity:0}}}}")


# ---------------------------------------------------------------- terminal --
TERM = dict(x=60, y=410, size=16, lh=27, start=3.2)
PROMPT = "barbara@łuć ~ % "


def terminal(g, th):
    """Returns (svg, end time). Prompt muted, commands in ink, a cursor that rides the typing."""
    size_t, lh, tx = TERM["size"], TERM["lh"], TERM["x"]
    adv = advance(size_t)
    ink, mut = th["ink"], th["muted"]
    y, t = TERM["y"], TERM["start"]
    body = ""

    def cmd(text, y, t, last=False):
        out, _ = typed(g, PROMPT, tx, y, size_t, mut, mut, t, instant=True)
        sx = tx + len(PROMPT) * adv
        txt, t_end = typed(g, text, sx, y, size_t, ink, mut, t + .35, 26)
        out += txt
        move = ""
        if text:
            vals = ";".join(f"{n(j * adv)} 0" for j in range(len(text) + 1))
            move = (f'<animateTransform attributeName="transform" type="translate" calcMode="discrete" '
                    f'values="{vals}" dur="{n((len(text) + 1) / 26)}s" begin="{n(t + .35)}s" fill="freeze"/>')
        rect = (f'<rect x="{n(sx)}" y="{n(y - size_t * .82)}" width="{n(adv * .9)}" height="{n(size_t * 1.02)}" '
                f'fill="{ink}">{move}</rect>')
        if last:
            rect = (f'<g><animate attributeName="opacity" values="1;0" calcMode="discrete" dur="1.05s" '
                    f'begin="{n(t + .35)}s" repeatCount="indefinite"/>{rect}</g>')
            out += f'<g class="cur" opacity="0">{at(t)}{rect}</g>'
        else:
            out += f'<g class="cur" opacity="0">{at(t)}{at(t_end + .25, 0)}{rect}</g>'
        return out, t_end + .3

    def line(text, y, t):
        out, _ = typed(g, text, tx, y, size_t, ink, mut, t, instant=True)
        return out, t + .4

    # build step: spinner, filling progress bar, percentage, then done
    s_, t = cmd("./build portfolio", y, t)
    body += s_
    y += lh
    bar_n, bar_dur, period = 18, 1.7, .36
    reps = math.ceil(bar_dur / period)
    for k, ch in enumerate("|/-\\"):
        vals = ";".join("1" if (j - k) % 4 == 0 else "0" for j in range(4))
        body += (f'<use href="#{g.id(ch, size_t)}" x="{tx}" y="{y}" fill="{ink}" opacity="0">'
                 f'<animate attributeName="opacity" values="{vals}" calcMode="discrete" dur="{period}s" '
                 f'begin="{n(t)}s" repeatCount="{reps}"/></use>')
    done_at = t + reps * period
    tl = Timeline()
    tl.add(done_at, f'<use href="#{g.id("✓", size_t)}" x="{tx}" y="{y}" fill="{ink}"/>')
    bx = tx + 2 * adv
    tl.add(t, f'<use href="#{g.id("[", size_t)}" x="{n(bx)}" y="{y}" fill="{mut}"/>'
              f'<use href="#{g.id("]", size_t)}" x="{n(bx + (bar_n + 1) * adv)}" y="{y}" fill="{mut}"/>')
    for j in range(bar_n):
        xx = n(bx + (j + 1) * adv)
        fill_at = t + (j + 1) * bar_dur / bar_n
        tl.add(t, f'<use href="#{g.id("░", size_t)}" x="{xx}" y="{y}" fill="{mut}"/>', fill_at)
        tl.add(fill_at, f'<use href="#{g.id("█", size_t)}" x="{xx}" y="{y}" fill="{ink}"/>')
    px = bx + (bar_n + 3) * adv
    for p in range(0, 101, 5):
        on = t + p / 100 * bar_dur
        off = None if p == 100 else t + (p + 5) / 100 * bar_dur
        for j, ch in enumerate(f"{p:>3}%"):
            if ch != " ":
                tl.add(on, f'<use href="#{g.id(ch, size_t)}" x="{n(px + j * adv)}" y="{y}" fill="{ink}"/>', off)
    body += tl.svg()
    s_, _ = typed(g, "done", px + 5 * adv, y, size_t, mut, mut, done_at, instant=True)
    body += s_
    t = done_at + .35
    y += lh
    for kind, text in [("cmd", "whoami"), ("out", f'{CONTENT["role"]}, based in {CONTENT["city"]}'),
                       ("cmd", "cat now.txt"), ("out", CONTENT["now"]),
                       ("cmd", "ls links/"), ("out", "   ".join(lb for lb, _ in CONTENT["nav"]))]:
        s_, t = cmd(text, y, t) if kind == "cmd" else line(text, y, t)
        body += s_
        y += lh
    s_, t = cmd("", y, t, last=True)
    return body + s_, t, (tx - 12, TERM["y"] - lh, tx + 52 * adv, y + 8)


# -------------------------------------------------------------------- hero --
W, H = 1200, 660
STAR_S = 6.2
# Hand-placed anchor stars (x, y, arm length); more are scattered into free space.
ANCHORS = [(70, 60, 6), (455, 50, 5), (880, 70, 3), (1120, 95, 9), (1170, 270, 4),
           (690, 400, 3), (640, 625, 3), (1160, 630, 4)]
EXTRA_STARS = [5, 4, 4, 3, 3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2]
DUST = 80
# Falling stars: start, end, period (s), first delay (s), trail style.
FALLING = [((900, -60), (330, 720), 9, 3.4, "dot"),
           ((1320, 60), (560, 720), 12, 5.2, "ascii"),
           ((430, -60), (-120, 520), 10.5, 6.8, "dot"),
           ((1280, -40), (760, 600), 14, 8.3, "dot"),
           ((720, -60), (180, 700), 11, 10.6, "ascii"),
           ((1320, 280), (860, 720), 13, 4.4, "dot"),
           ((-120, -40), (520, 430), 15.5, 12.2, "dot"),
           ((1100, -60), (640, 520), 8.5, 14.1, "dot")]
# The name is written once, then a glint re-writes it every `rewrite` seconds.
WRITE = dict(start=.25, dur=3.6, cool=.18, rewrite=10, first_rewrite=7.5, flicker=260)


def writing_order(cells, cw, chh, split_y):
    """Pen-order time fraction (0..1) per cell.

    Ink flows along each stroke from its leftmost point (geodesic distance
    through inked cells), letters left to right, line by line. Small marks
    (accents, the bar of the Ł) are added right after the letter they sit on.
    """
    occ = {(c, r) for c, r, _ in cells}
    steps = [(dc, dr, math.hypot(dc * cw, dr * chh))
             for dc in range(-2, 3) for dr in range(-2, 3) if dc or dr]
    seen, comps = set(), []
    for p in sorted(occ):
        if p in seen:
            continue
        seen.add(p)
        stack, comp = [p], []
        while stack:
            q = stack.pop()
            comp.append(q)
            for dc, dr, _ in steps:
                nb = (q[0] + dc, q[1] + dr)
                if nb in occ and nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        comps.append(comp)
    info = []
    for comp in comps:
        s0 = min(comp, key=lambda p: (p[0], -p[1]))
        cs, dist, heap = set(comp), {s0: 0.0}, [(0.0, s0)]
        while heap:
            d, q = heapq.heappop(heap)
            if d > dist[q]:
                continue
            for dc, dr, w in steps:
                nb = (q[0] + dc, q[1] + dr)
                if nb in cs and d + w < dist.get(nb, 1e18):
                    dist[nb] = d + w
                    heapq.heappush(heap, (d + w, nb))
        info.append(dict(dist=dist, n=len(comp), minc=s0[0], maxc=max(c for c, _ in comp),
                         cx=sum(c for c, _ in comp) / len(comp),
                         line=int(sum(r for _, r in comp) / len(comp) * chh > split_y),
                         L=max(dist.values()) + cw, marks=[]))
    big_n = max(i["n"] for i in info) * .04
    bigs = sorted([i for i in info if i["n"] >= big_n], key=lambda i: (i["line"], i["minc"]))
    for i in info:
        if i["n"] < big_n:
            same = [b for b in bigs if b["line"] == i["line"]] or bigs
            inside = [b for b in same if b["minc"] <= i["cx"] <= b["maxc"]] or same
            min(inside, key=lambda b: abs(b["cx"] - i["cx"]))["marks"].append(i)
    seq = []
    for b in bigs:
        seq += [b] + sorted(b["marks"], key=lambda i: i["minc"])
    lift = 18 * cw  # pen lift between strokes, in path units
    total = sum(i["L"] for i in seq) + lift * (len(seq) - 1)
    out, off = {}, 0.0
    for i in seq:
        for p, d in i["dist"].items():
            out[p] = (off + d) / total
        off += i["L"] + lift
    return out


def falling_star(g, th, k, p0, p1, period, delay, kind):
    """A star that falls along p0 -> p1 now and then, invisible at rest."""
    (x0, y0), (x1, y1) = p0, p1
    L = math.hypot(x1 - x0, y1 - y0)
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    if kind == "dot":
        parts = [f'<circle cx="{n(-ux * j * 7)}" cy="{n(-uy * j * 7)}" r="{n(2.3 * (1 - j / 19))}" '
                 f'opacity="{n(1 - j / 17)}"/>' for j in range(16)]
        parts += [f'<circle cx="{n(dx)}" cy="{n(dy)}" r="1.1"/>'
                  for dx, dy in ((5, 0), (-5, 0), (0, 5), (0, -5), (9, 0), (-9, 0), (0, 9), (0, -9))]
    else:
        size = 16
        a = advance(size)
        parts = [f'<use href="#{g.id(ch, size)}" x="{n(-ux * j * 11 - a / 2)}" y="{n(-uy * j * 11 + size * .35)}" '
                 f'opacity="{n(1 - j / 9)}"/>' for j, ch in enumerate("*+=-:...") ]
    css = comet_css(f"fs{k}", x0, y0, x1, y1, 1.25 / period)
    el = (f'<g fill="{th["ink"]}" opacity="0" '
          f'style="animation:fs{k} {n(period)}s cubic-bezier(.4,.05,.7,.9) {n(delay)}s infinite">{"".join(parts)}</g>')
    return el, css


def hero(th):
    g = Glyphs()
    size = 10.5
    cw, chh = advance(size), size * 1.06
    first, last = CONTENT["name"].split(" ", 1)
    grid = lockup_grid([(first, 30, 300, 300), (last, 690, 560, 300)], cw, chh, W, H, .02)
    cells = cells_of(grid)
    occupied = {(c, r) for c, r, _ in cells}
    order = writing_order(cells, cw, chh, 380)

    # --- the name: written in pen order, each character landing as a hot
    # glyph that cools into its density. A glint then keeps re-writing it,
    # ~260 characters flicker and a wave of ink sweeps through: it never rests.
    rng = random.Random(3)
    start, dur, cool, P, rw0 = (WRITE[k] for k in ("start", "dur", "cool", "rewrite", "first_rewrite"))
    end = start + dur + cool
    pool = [(c, r) for c, r, ch in cells if ch != "."]
    flick = set(rng.sample(pool, min(WRITE["flicker"], len(pool))))
    buckets, bands = {}, {}
    for c, r, ch in cells:
        x, y = n(c * cw), n((r + 1) * chh - size * .28)
        hot, fin = buckets.setdefault(round((start + order[(c, r)] * dur) / .03), ([], []))
        hot.append(f'<use href="#{g.id(rng.choice(HOT), size)}" x="{x}" y="{y}"/>')
        if (c, r) in flick:
            fd, fdl = rng.uniform(1.6, 4.8), rng.uniform(0, 4)
            fin.append(f'<use href="#{g.id(ch, size)}" x="{x}" y="{y}" '
                       f'style="animation:flA {n(fd)}s steps(1) {n(end + fdl)}s infinite"/>'
                       f'<use href="#{g.id(NEXT[ch], size)}" x="{x}" y="{y}" opacity="0" '
                       f'style="animation:flB {n(fd)}s steps(1) {n(end + fdl)}s infinite"/>')
        else:
            fin.append(f'<use href="#{g.id(ch, size)}" x="{x}" y="{y}"/>')
        if ch != "#":
            bands.setdefault(c // 3, []).append(f'<use href="#{g.id(NEXT[ch], size)}" x="{x}" y="{y}"/>')
    cut = n(cool / P * 100)
    css = (f"@keyframes rg{{0%{{opacity:1}}{cut}%,100%{{opacity:0}}}}"
           f"@keyframes rb{{0%{{opacity:0}}{cut}%,100%{{opacity:1}}}}"
           "@keyframes dust{0%,100%{opacity:.12}50%{opacity:.85}}")
    defs = ""
    body = f'<g fill="{th["ink"]}">'
    for k, (hot, fin) in sorted(buckets.items()):
        d = k * .03
        defs += f'<g id="h{k}">{"".join(hot)}</g>'
        rw = n(d + rw0)
        # first pass (SMIL, always lands), then the re-writing glint (CSS loop)
        body += (f'<g opacity="0">{at(d)}{at(d + cool, 0)}<use href="#h{k}"/></g>'
                 f'<use href="#h{k}" opacity="0" style="animation:rg {P}s steps(1) {rw}s infinite"/>'
                 f'<g opacity="0">{at(d + cool)}<g style="animation:rb {P}s steps(1) {rw}s infinite">'
                 f'{"".join(fin)}</g></g>')
    for b, uses in sorted(bands.items()):  # a wave of extra ink every 9 s
        body += (f'<g opacity="0" style="animation:sh 9s ease-in-out {n(end + 1.2 + b * .022)}s infinite">'
                 f'{"".join(uses)}</g>')
    body += "</g>"

    # --- terminal
    term, t_end, (bx0, by0, bx1, by1) = terminal(g, th)

    def blocked(x, y):
        c, r = int(x / cw), int(y / chh)
        if any((c + dc, r + dr) in occupied for dc in (-1, 0, 1) for dr in (-1, 0, 1)):
            return True
        return bx0 <= x <= bx1 and by0 <= y <= by1

    # --- stars: anchors plus more scattered into the free space
    def reach(a):
        return (a + 1.5) * STAR_S

    def fits(x, y, a, placed):
        R = reach(a)
        if x - R < 8 or x + R > W - 8 or y - R < 8 or y + R > H - 8 or blocked(x, y):
            return False
        for deg in range(0, 360, 30):
            for f in (.4, .75, 1):
                if blocked(x + math.cos(math.radians(deg)) * R * f, y + math.sin(math.radians(deg)) * R * f):
                    return False
        return all(math.hypot(x - px, y - py) > R + reach(pa) + 16 for px, py, pa in placed)

    stars = list(ANCHORS)
    prng = random.Random(17)
    for a in EXTRA_STARS:
        for _ in range(800):
            x, y = prng.uniform(0, W), prng.uniform(0, H)
            if fits(x, y, a, stars):
                stars.append((round(x), round(y), a))
                break

    # --- constellation: a spanning tree over the larger stars, preferring
    # clear sky; dotted lines draw star to star, break around text, then dim
    big = [i for i, s in enumerate(stars) if s[2] >= 3]

    def edge(i, j):
        (ax, ay, aa), (bx, by, ba) = stars[i], stars[j]
        L = math.hypot(bx - ax, by - ay)
        pts = []
        for m in range(max(0, int((L - reach(aa) - reach(ba)) / 8))):
            f = (reach(aa) + m * 8) / L
            pts.append((ax + (bx - ax) * f, ay + (by - ay) * f))
        clear = [p for p in pts if not blocked(*p)]
        frac = 1 - len(clear) / max(1, len(pts))
        return L * (1 + 4 * frac), frac, clear

    tree, inside = [], {big[0]}
    while len(inside) < len(big):
        best = None
        for i in inside:
            for j in big:
                if j in inside:
                    continue
                w, frac, clear = edge(i, j)
                if best is None or w < best[0]:
                    best = (w, i, j, frac, clear)
        _, i, j, frac, clear = best
        inside.add(j)
        if frac < .5 and math.hypot(stars[i][0] - stars[j][0], stars[i][1] - stars[j][1]) < 420:
            tree.append(clear)
    lines, t = Timeline(), 2.4
    for clear in tree:
        for m, (px, py) in enumerate(clear):
            lines.add(t + m * .01, f'<circle cx="{n(px)}" cy="{n(py)}" r="1.1"/>')
        t += len(clear) * .01
    body += (f'<g fill="{th["muted"]}"><animate attributeName="opacity" values="1;.38" dur="1.6s" '
             f'begin="{n(t + .6)}s" fill="freeze"/>{lines.svg()}</g>')
    srng = random.Random(5)
    for k, (x, y, a) in enumerate(stars):
        body += dot_sparkle(x, y, a, STAR_S, 1.9 if a > 2 else 1.6, th["ink"], 1.5 + k * .07,
                            srng.uniform(2.2, 5.2), k)

    # --- dust: single dots twinkling in the gaps
    dust, drng, placed = Timeline(), random.Random(23), 0
    while placed < DUST:
        x, y = drng.uniform(10, W - 10), drng.uniform(10, H - 10)
        if blocked(x, y) or any(math.hypot(x - sx, y - sy) < reach(sa) + 6 for sx, sy, sa in stars):
            continue
        placed += 1
        on = drng.uniform(1.2, 4.5)
        dust.add(on, f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(drng.uniform(.9, 1.6))}" '
                     f'style="animation:dust {n(drng.uniform(2, 6))}s ease-in-out {n(on + drng.uniform(0, 3))}s infinite"/>')
    body += f'<g fill="{th["ink"]}">{dust.svg()}</g>'

    body += term

    # --- falling stars
    for k, spec in enumerate(FALLING):
        el, c = falling_star(g, th, k, *spec)
        body += el
        css += c
    return svg(W, H, body, CONTENT["name"], g, css, defs), t_end


def nav(th, i, label, start):
    """ASCII box that draws outward from its corners, then the label types in."""
    g = Glyphs()
    size = 18
    adv = advance(size)
    inner = f" 0{i + 1} {label} "
    wch = len(inner) + 2
    lh = size * 1.05
    ys = [4 + (k + 1) * lh - size * .25 for k in range(3)]
    tl = Timeline()
    for x in (0, wch - 1):
        for yy in (ys[0], ys[2]):
            tl.add(start, f'<use href="#{g.id("+", size)}" x="{n(3 + x * adv)}" y="{n(yy)}"/>')
    for j in range(1, wch - 1):
        dist = min(j, wch - 1 - j)
        for yy in (ys[0], ys[2]):
            tl.add(start + .05 + dist * .025, f'<use href="#{g.id("-", size)}" x="{n(3 + j * adv)}" y="{n(yy)}"/>')
    for x in (0, wch - 1):
        tl.add(start + .05, f'<use href="#{g.id("|", size)}" x="{n(3 + x * adv)}" y="{n(ys[1])}"/>')
    half = (wch - 1) // 2
    txt, _ = typed(g, inner, 3 + adv, ys[1], size, th["ink"], th["muted"], start + .05 + half * .025, 45)
    w = wch * adv + 6
    return svg(int(w), int(3 * lh + 10), f'<g fill="{th["ink"]}">{tl.svg()}</g>{txt}', label, g), int(w)


# ------------------------------------------------------------------ readme --
def themed(name, alt, href, width=None):
    """Light and dark copies of an image, each inside a link whose href ends in
    #gh-light-mode-only / #gh-dark-mode-only. GitHub's CSS hides the one that
    doesn't match the viewer's GitHub theme. (<picture> with prefers-color-scheme
    follows the OS instead, so a dark GitHub theme on a light Mac got the light
    art.) No whitespace between the pair, so the hidden copy leaves no gap."""
    wa = f' width="{width}"' if width else ""
    base = href.split("#")[0]
    return "".join(f'<a href="{base}#gh-{mode}-mode-only"><img src="assets/{name}-{mode}.svg" '
                   f'alt="{html.escape(alt)}"{wa}></a>' for mode in ("light", "dark"))


def body_md(c):
    return f"""I'm Barbara, a visual designer based in **{c['city']}**. [PLACEHOLDER: one sentence on what you design and who it's for.]

[PLACEHOLDER: one or two sentences on how you work and what you care about.]

<table>
<tr><td><b>Now</b></td><td>[Role] at [Company], since [Month Year]</td></tr>
<tr><td><b>Focus</b></td><td>[e.g. brand identity, packaging, editorial layout]</td></tr>
<tr><td><b>Tools</b></td><td>[e.g. Figma, Illustrator, InDesign, After Effects]</td></tr>
<tr><td><b>Not taking</b></td><td>[e.g. spec work, logo-only projects]</td></tr>
<tr><td><b>Elsewhere</b></td><td><a href="{c['linkedin']}">LinkedIn</a>, <a href="#">[Behance]</a>, <a href="mailto:hello@example.com">[email]</a></td></tr>
</table>

<!-- Artwork: edit CONTENT in design/build.py and re-run it. Anything in [brackets] is a placeholder. -->
<!-- Last reviewed: [date]. Review when: role changes, new portfolio launch, job search. -->
"""


def readme(widths):
    links = [themed(f"nav-0{i + 1}", label, href, int(widths[i] * SCALE))
             for i, (label, href) in enumerate(CONTENT["nav"])]
    hero_link = "https://github.com/luc-barbara"
    return (f'<p>{themed("hero", CONTENT["name"], hero_link)}</p>\n\n<p>\n' + "\n".join(links)
            + f"\n</p>\n\n{body_md(CONTENT)}")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for mode, th in THEMES.items():
        s, t_end = hero(th)
        (OUT / f"hero-{mode}.svg").write_text(s)
        widths = []
        for i, (label, _) in enumerate(CONTENT["nav"]):
            s, w = nav(th, i, label, WRITE["start"] + WRITE["dur"] + .6 + i * .25)
            (OUT / f"nav-0{i + 1}-{mode}.svg").write_text(s)
            widths.append(w)
    (ROOT / "README.md").write_text(readme(widths))
    print(f"hero {(OUT / 'hero-light.svg').stat().st_size // 1024} KB, terminal ends at {t_end:.1f}s")


if __name__ == "__main__":
    main()
