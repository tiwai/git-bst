# SPDX-License-Identifier: GPL-2.0-only
"""Built-in celebration: fireworks over the screen (plain ANSI, no curses)."""
import math
import os
import random
import sys
import time
import unicodedata

PALETTE = (196, 202, 208, 214, 220, 226, 118, 46, 51, 39, 201, 213, 255)
FADE = '@*+.\''


def text_cells(lines, h, w):
    """Background cells {(y, x): (char, sgr)} with lines centered."""
    cells = {}
    y0 = max(0, (h - len(lines)) // 2)
    for i, line in enumerate(lines[:h]):
        x = max(0, (w - len(line)) // 2)
        for ch in line[:w]:
            if x >= w:
                break
            cells[y0 + i, x] = (ch, '\x1b[1m')
            x += 1
    return cells


class Show:
    """Rockets and sparks; step() returns the particles to draw."""
    def __init__(self, h, w, rng=random):
        self.h, self.w, self.rng = h, w, rng
        self.rockets, self.sparks = [], []

    def launch(self):
        r = self.rng
        x = r.uniform(self.w * .15, self.w * .85)
        top = r.uniform(self.h * .15, self.h * .5)
        v = math.sqrt(2 * .02 * max(1, self.h - top))   # reaches ~top
        self.rockets.append([x, self.h - 1, r.uniform(-.15, .15), -v, top])

    def burst(self, x, y):
        r = self.rng
        col = r.choice(PALETTE)
        n = r.randint(24, 48)
        ring = r.random() < .5
        for i in range(n):
            a = 2 * math.pi * i / n
            s = 1.0 if ring else r.uniform(.2, 1.1)
            self.sparks.append([x, y, math.cos(a) * s * 1.8,   # cells are
                                math.sin(a) * s * .9, 0,       # ~2x taller
                                r.randint(12, 22), col])

    def step(self, launch=True):
        r = self.rng
        if launch and r.random() < .12:
            self.launch()
        out = []
        for k in self.rockets[:]:
            k[0] += k[2]
            k[1] += k[3]
            k[3] += .02
            if k[3] >= -.05 or k[1] <= k[4]:
                self.rockets.remove(k)
                self.burst(k[0], k[1])
            else:
                out.append((k[1], k[0], '|', 250))
        for s in self.sparks[:]:
            s[0] += s[2] * .5
            s[1] += s[3] * .5
            s[3] += .03                   # gravity
            s[4] += 1
            if s[4] >= s[5]:
                self.sparks.remove(s)
                continue
            i = min(len(FADE) - 1, s[4] * len(FADE) // s[5])
            out.append((s[1], s[0], FADE[i], s[6] if i < 3 else 244))
        return out

    def busy(self):
        return bool(self.rockets or self.sparks)


def fireworks(cells, h, w, secs=5.0, fps=25, out=None, rng=random):
    """Animate over `cells`, restoring the background as sparks fade."""
    out = out or sys.stdout
    show = Show(h, w, rng)
    shown = set()

    def put(y, x, s):
        out.write('\x1b[%d;%dH%s' % (y + 1, x + 1, s))

    def bg(y, x):
        ch, sg = cells.get((y, x), (' ', '\x1b[0m'))
        return sg + ch + '\x1b[0m'

    out.write('\x1b[?1049h\x1b[?25l\x1b[0m\x1b[2J')
    for pos in cells:
        put(*pos, bg(*pos))
    try:
        t0 = time.monotonic()
        while True:
            live = time.monotonic() - t0 < secs
            if not live and not show.busy():
                break
            now = {}
            for y, x, ch, col in show.step(live):
                y, x = int(round(y)), int(round(x))
                if not (0 <= y < h and 0 <= x < w):
                    continue
                c = cells.get((y, x))
                if c and (c[0] == '' or cells.get((y, x + 1), ('x',))[0] == ''
                          or unicodedata.east_asian_width(c[0]) in 'WF'):
                    continue            # keep wide characters intact
                now[y, x] = '\x1b[1;38;5;%dm%s\x1b[0m' % (col, ch)
            for pos in shown - set(now):
                put(*pos, bg(*pos))
            for pos, s in now.items():
                put(*pos, s)
            shown = set(now)
            out.flush()
            time.sleep(1.0 / fps)
        time.sleep(.6)
    except KeyboardInterrupt:
        pass
    finally:
        out.write('\x1b[0m\x1b[?25h\x1b[?1049l')
        out.flush()


def enabled():
    from . import gitx
    p = gitx.run('config', '--type=bool', 'bst.celebrate', check=False)
    return p.stdout.strip() == 'true' and sys.stdout.isatty()


def celebrate(lines, cells=None):
    """Fireworks over `cells`, or over the centered `lines` if None."""
    try:
        w, h = os.get_terminal_size()
    except OSError:
        return
    fireworks(cells if cells is not None else text_cells(lines, h, w), h, w)
