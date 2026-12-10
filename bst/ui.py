# SPDX-License-Identifier: GPL-2.0-only
"""Theme, drawing helpers and widgets for the curses interface."""
import curses
import locale
import os
import re
import time
import unicodedata

from . import gitx
from .i18n import _

B, D, R, U = (curses.A_BOLD, curses.A_DIM, curses.A_REVERSE,
              curses.A_UNDERLINE)

# entry: ((fg, bg) for 256 colors, (fg, bg) for 8 colors, attributes,
# attributes without colors)
DARK = {
    'text':     ((-1, -1), (-1, -1), 0, 0),
    'title':    ((231, 24), (7, 4), B, R | B),
    'frame':    ((73, -1), (6, -1), 0, 0),
    'accent':   ((80, -1), (6, -1), B, B),
    'bad':      ((203, -1), (1, -1), 0, 0),
    'good':     ((78, -1), (2, -1), 0, 0),
    'skip':     ((221, -1), (3, -1), 0, 0),
    'now':      ((213, -1), (5, -1), B, B),
    'dim':      ((250, -1), (-1, -1), 0, D),
    'sel':      ((231, 238), (0, 6), B, R),
    'key':      ((221, -1), (3, -1), B, B),
    'err':      ((203, -1), (1, -1), B, B),
    'ok':       ((78, -1), (2, -1), 0, 0),
    'label':    ((110, -1), (6, -1), 0, 0),
    'b_bad':    ((16, 203), (0, 1), B, R),
    'b_good':   ((16, 78), (0, 2), B, R),
    'b_skip':   ((16, 221), (0, 3), B, R),
    'b_now':    ((16, 213), (0, 5), B, R | B),
    'field':    ((231, 236), (-1, -1), U, U),
    'field_on': ((16, 117), (0, 6), B, R),
    'tab_on':   ((16, 80), (0, 6), B, R | B),
}
# Darker, saturated foregrounds for a white background.
LIGHT = {
    'text':     ((-1, -1), (-1, -1), 0, 0),
    'title':    ((231, 25), (7, 4), B, R | B),
    'frame':    ((67, -1), (4, -1), 0, 0),
    'accent':   ((25, -1), (4, -1), B, B),
    'bad':      ((160, -1), (1, -1), 0, 0),
    'good':     ((28, -1), (2, -1), 0, 0),
    'skip':     ((130, -1), (5, -1), 0, 0),
    'now':      ((127, -1), (5, -1), B, B),
    'dim':      ((241, -1), (-1, -1), D, D),
    'sel':      ((16, 153), (0, 6), B, R),
    'key':      ((166, -1), (4, -1), B, B),
    'err':      ((160, -1), (1, -1), B, B),
    'ok':       ((28, -1), (2, -1), 0, 0),
    'label':    ((24, -1), (4, -1), 0, 0),
    'b_bad':    ((231, 160), (7, 1), B, R),
    'b_good':   ((231, 28), (7, 2), B, R),
    'b_skip':   ((231, 130), (7, 5), B, R),
    'b_now':    ((231, 127), (7, 5), B, R | B),
    'field':    ((16, 254), (-1, -1), U, U),
    'field_on': ((231, 25), (7, 4), B, R),
    'tab_on':   ((231, 25), (7, 4), B, R | B),
}
# Solarized-like, for a dark base03 background.
SOLAR = {
    'text':     ((-1, -1), (-1, -1), 0, 0),
    'title':    ((230, 33), (7, 4), B, R | B),
    'frame':    ((37, -1), (6, -1), 0, 0),
    'accent':   ((33, -1), (4, -1), B, B),
    'bad':      ((160, -1), (1, -1), 0, 0),
    'good':     ((64, -1), (2, -1), 0, 0),
    'skip':     ((136, -1), (3, -1), 0, 0),
    'now':      ((162, -1), (5, -1), B, B),
    'dim':      ((247, -1), (-1, -1), 0, D),
    'sel':      ((254, 237), (0, 6), B, R),
    'key':      ((136, -1), (3, -1), B, B),
    'err':      ((160, -1), (1, -1), B, B),
    'ok':       ((64, -1), (2, -1), 0, 0),
    'label':    ((66, -1), (6, -1), 0, 0),
    'b_bad':    ((234, 160), (0, 1), B, R),
    'b_good':   ((234, 64), (0, 2), B, R),
    'b_skip':   ((234, 136), (0, 3), B, R),
    'b_now':    ((234, 162), (0, 5), B, R | B),
    'field':    ((254, 237), (-1, -1), U, U),
    'field_on': ((234, 33), (0, 4), B, R),
    'tab_on':   ((234, 37), (0, 6), B, R | B),
}
ENTRIES = tuple(DARK)
THEMES = {'dark': DARK, 'light': LIGHT, 'solarized': SOLAR, 'mono': DARK}
THEME_NAMES = ('auto', 'dark', 'light', 'solarized', 'mono')
ATTRS = {'bold': B, 'dim': D, 'reverse': R, 'underline': U}
COLOR_WORDS = ('black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan',
               'white')

UNI = dict(tl='┌', tr='┐', bl='└', br='┘', h='─', v='│', lt='├', rt='┤',
           tt='┬', bt='┴', hh='━', dot='●', on='■', off='·', cur='▶', hit='★',
           ok='✓', no='✗', bar='█', bar0='░', redo='┄', undo='↶',
           arrow='←', bullet='•', ell='…', spin='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏')
ASC = dict(tl='+', tr='+', bl='+', br='+', h='-', v='|', lt='+', rt='+',
           tt='+', bt='+', hh='=', dot='o', on='#', off='.', cur='>', hit='*',
           ok='+', no='x', bar='#', bar0='-', redo='-', undo='<',
           arrow='<', bullet='*', ell='~', spin='|/-\\')



def cells(s):
    """Display width of s in terminal cells."""
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in 'WF' else 1
               for c in s)


def clip(s, n):
    """Longest prefix of s that fits in n cells."""
    w = 0
    for i, c in enumerate(s):
        d = cells(c)
        if w + d > n:
            return s[:i]
        w += d
    return s


def wrap(text, width, indent=''):
    """Wrap text to width cells; break at spaces, else between any chars."""
    out, line, lw, sp = [], '', 0, -1     # sp: index of last space in line
    for ch in text:
        d = cells(ch)
        if lw + d > width and line.strip():
            if sp > 0 and ch != ' ':
                out.append(line[:sp].rstrip())
                line = indent + line[sp:].lstrip()
            else:
                out.append(line.rstrip())
                line = indent
            lw, sp = cells(line), -1
            if ch == ' ':
                continue
        if ch == ' ':
            sp = len(line)
        line += ch
        lw += d
    if line.strip() or not out:
        out.append(line.rstrip())
    return out


class Theme:
    def __init__(self, name='dark', overrides=None):
        self.overrides = overrides or {}
        self.a = {}
        self.apply(name)

    def apply(self, name):
        """(Re)initialize the color pairs for theme `name`."""
        if name not in THEMES:
            name = 'dark'
        self.name = name
        color = name != 'mono' and curses.has_colors() and \
            'NO_COLOR' not in os.environ
        if color:
            try:
                curses.use_default_colors()
                color = curses.COLORS >= 8
            except curses.error:
                color = False
        wide = color and curses.COLORS >= 256
        for i, e in enumerate(ENTRIES, 1):
            c256, c8, attr, mono = THEMES[name][e]
            ov = self.overrides.get(e)
            if ov:
                mono = ov[2]
                attr = ov[2]
                c256 = c8 = (ov[0], ov[1])
            if not color:
                self.a[e] = mono
                continue
            fg, bg = c256 if wide else c8
            lim = curses.COLORS
            fg, bg = (fg if fg < lim else -1), (bg if bg < lim else -1)
            try:
                curses.init_pair(i, fg, bg)
            except curses.error:
                self.a[e] = mono
                continue
            self.a[e] = curses.color_pair(i) | attr


def parse_color_word(w):
    w = w.lower()
    if w in ('default', 'normal'):
        return -1
    if w in COLOR_WORDS:
        return COLOR_WORDS.index(w)
    if w.startswith('bright') and w[6:] in COLOR_WORDS:
        return 8 + COLOR_WORDS.index(w[6:])
    if w.isdigit() and int(w) < 256:
        return int(w)
    return None


def parse_color_spec(text):
    """"[fg [bg]] [bold] [dim] [reverse] [underline]" as (fg, bg, attrs),
    or None if it makes no sense."""
    cols, attr = [], 0
    for w in text.split():
        if w.lower() in ATTRS:
            attr |= ATTRS[w.lower()]
        else:
            c = parse_color_word(w)
            if c is None or len(cols) == 2:
                return None
            cols.append(c)
    if not cols and not attr:
        return None
    cols += [-1] * (2 - len(cols))
    return cols[0], cols[1], attr


def load_overrides():
    """({entry: spec}, [bad keys]) from git config bst.color.<entry>;
    entry names use '-' for '_' (b-bad, field-on, tab-on)."""
    ov, bad = {}, []
    for key, val in gitx.config_regexp(r'^bst\.color\.'):
        name = key[len('bst.color.'):].replace('-', '_')
        spec = parse_color_spec(val)
        if name in ENTRIES and spec:
            ov[name] = spec
        else:
            bad.append(key)
    return ov, bad


def parse_colorfgbg(v):
    """'light' or 'dark' from COLORFGBG ("fg;bg"), or None."""
    try:
        bg = int((v or '').split(';')[-1])
    except ValueError:
        return None
    return 'light' if bg in (7, 15) else 'dark' if 0 <= bg <= 8 else None


def parse_osc11(data):
    """'light' or 'dark' from a terminal's background color reply."""
    m = re.search(rb'rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/'
                  rb'([0-9a-fA-F]{1,4})', data)
    if not m:
        return None
    r, g, b = (int(h, 16) / (16 ** len(h) - 1) for h in m.groups())
    return 'light' if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else 'dark'


def query_background(timeout=0.15):
    """Ask the terminal for its background color (OSC 11)."""
    if os.environ.get('TERM', 'dumb') in ('dumb', 'linux') or not (
            os.isatty(0) and os.isatty(1)):
        return None
    import select
    import termios
    import tty
    old = termios.tcgetattr(0)
    try:
        tty.setcbreak(0)
        os.write(1, b'\x1b]11;?\x1b\\')
        buf, end = b'', time.time() + timeout
        while time.time() < end:
            if not select.select([0], [], [], max(0, end - time.time()))[0]:
                break
            buf += os.read(0, 64)
            if buf.endswith((b'\x07', b'\x1b\\')):
                break
        return parse_osc11(buf)
    except (OSError, termios.error):
        return None
    finally:
        termios.tcsetattr(0, termios.TCSAFLUSH, old)


def pick_theme(pref, env=None, detect=query_background):
    """Concrete theme name for a preference (auto, dark, ...)."""
    pref = (pref or 'auto').strip().lower()
    if pref in THEMES:
        return pref
    env = os.environ if env is None else env
    return parse_colorfgbg(env.get('COLORFGBG')) or \
        (detect() if detect else None) or 'dark'


def theme_pref(env=None):
    """Preference: BST_THEME, else git config bst.theme, else auto."""
    env = os.environ if env is None else env
    v = env.get('BST_THEME') or (gitx.config_all('bst.theme') or [''])[-1]
    v = v.strip().lower()
    return v if v in THEME_NAMES else 'auto'


def glyphs():
    enc = locale.getpreferredencoding(False).lower()
    if 'utf' in enc and not os.environ.get('BST_ASCII'):
        return UNI
    return ASC


class TextField:
    def __init__(self, label, value='', hint=''):
        self.label, self.text, self.hint = label, value, hint
        self.pos = len(value)
        self.focusable = True

    def handle(self, k):
        t, p = self.text, self.pos
        if k == curses.KEY_LEFT:
            p = max(0, p - 1)
        elif k == curses.KEY_RIGHT:
            p = min(len(t), p + 1)
        elif k in (curses.KEY_HOME, '\x01'):
            p = 0
        elif k in (curses.KEY_END, '\x05'):
            p = len(t)
        elif k in (curses.KEY_BACKSPACE, '\x7f', '\b'):
            if p:
                t, p = t[:p - 1] + t[p:], p - 1
        elif k == curses.KEY_DC:
            t = t[:p] + t[p + 1:]
        elif k == '\x15':
            t, p = t[p:], 0
        elif k == '\x0b':
            t = t[:p]
        elif k == '\x17':
            q = len(t[:p].rstrip())
            q = t.rfind(' ', 0, q) + 1
            t, p = t[:q] + t[p:], q
        elif isinstance(k, str) and k.isprintable():
            t, p = t[:p] + k + t[p:], p + 1
        else:
            return False
        self.text, self.pos = t, p
        return True

    def set(self, text):
        self.text, self.pos = text, len(text)

    def draw(self, ui, y, x, w, focus):
        iw = max(1, w - 4)
        off = max(0, self.pos - iw + 1)
        shown = self.text[off:off + iw].ljust(iw)
        ui.put(y, x, '[', ui.t.a['frame'])
        ui.put(y, x + 1, ' ' + shown + ' ',
               ui.t.a['field_on' if focus else 'field'])
        ui.put(y, x + w - 1, ']', ui.t.a['frame'])
        if focus:
            ui.cursor = (y, x + 2 + self.pos - off)


class Radio:
    def __init__(self, label, options, sel=0):
        self.label, self.options, self.sel = label, options, sel
        self.focusable = True

    def handle(self, k):
        if k == curses.KEY_LEFT:
            self.sel = max(0, self.sel - 1)
        elif k == curses.KEY_RIGHT:
            self.sel = min(len(self.options) - 1, self.sel + 1)
        elif k == ' ':
            self.sel = (self.sel + 1) % len(self.options)
        else:
            return False
        return True

    def draw(self, ui, y, x, w, focus):
        for n, o in enumerate(self.options):
            on = n == self.sel
            txt = '(%s) %s' % (ui.g['bullet'] if on else ' ', o)
            ui.put(y, x, txt, ui.t.a['field_on' if on and focus else
                                    'accent' if on else 'dim'])
            x += cells(txt) + 3


class Check:
    def __init__(self, label, on=False, text=''):
        self.label, self.on, self.text = label, on, text
        self.focusable = True

    def handle(self, k):
        if k != ' ':
            return False
        self.on = not self.on
        return True

    def draw(self, ui, y, x, w, focus):
        ui.put(y, x, '[%s] %s' % ('x' if self.on else ' ', self.text),
               ui.t.a['field_on' if focus else 'text'])


class Buttons:
    def __init__(self, labels):
        self.labels, self.sel = labels, 0
        self.label = ''
        self.focusable = True

    def handle(self, k):
        if k == curses.KEY_LEFT:
            self.sel = max(0, self.sel - 1)
        elif k == curses.KEY_RIGHT:
            self.sel = min(len(self.labels) - 1, self.sel + 1)
        else:
            return False
        return True

    def draw(self, ui, y, x, w, focus):
        for n, l in enumerate(self.labels):
            txt = '[ %s ]' % l
            ui.put(y, x, txt, ui.t.a['field_on' if focus and n == self.sel
                                    else 'accent'])
            x += cells(txt) + 3


class Form:
    """Focus handling over a list of widgets."""

    def __init__(self, items):
        self.items, self.f = items, 0

    @property
    def cur(self):
        return self.items[self.f]

    def move(self, d):
        self.f = (self.f + d) % len(self.items)

    def handle(self, k):
        if k in ('\t', curses.KEY_DOWN):
            self.move(1)
        elif k in (curses.KEY_BTAB, curses.KEY_UP):
            self.move(-1)
        else:
            return self.cur.handle(k)
        return True


def sgr(attr):
    """ANSI escape for a curses attribute word."""
    c = ['0']
    for a, n in ((curses.A_BOLD, '1'), (curses.A_DIM, '2'),
                 (curses.A_UNDERLINE, '4'), (curses.A_REVERSE, '7'),
                 (curses.A_STANDOUT, '7')):
        if attr & a:
            c.append(n)
    pair = curses.pair_number(attr & curses.A_COLOR)
    if pair:
        try:
            fg, bg = curses.pair_content(pair)
        except curses.error:
            fg = bg = -1
        if fg >= 0:
            c.append('38;5;%d' % fg)
        if bg >= 0:
            c.append('48;5;%d' % bg)
    return '\x1b[%sm' % ';'.join(c)


class UI:
    def __init__(self, scr, theme='dark', overrides=None):
        self.scr = scr
        self.t = Theme(theme, overrides)
        self.g = glyphs()
        self.bg = None          # redraws the screen below a popup
        self.cursor = None
        self.cells = {}         # (y, x) -> (char, attr): what is on screen

    # -- primitives ------------------------------------------------------
    def size(self):
        return self.scr.getmaxyx()

    def put(self, y, x, text, attr=0):
        h, w = self.size()
        if 0 <= y < h and 0 <= x < w and text:
            try:
                self.scr.addnstr(y, x, text, w - x, attr)
            except curses.error:
                pass
            for ch in text[:w - x]:
                if unicodedata.combining(ch):
                    continue
                self.cells[y, x] = (ch, attr)
                x += 1
                if unicodedata.east_asian_width(ch) in 'WF' and x < w:
                    self.cells[y, x] = ('', attr)
                    x += 1

    def segs(self, y, x, parts, maxx=None):
        """Draw [(text, attr)...]; returns the x after the last one."""
        maxx = maxx or self.size()[1]
        for text, attr in parts:
            text = clip(text, max(0, maxx - x))
            self.put(y, x, text, attr)
            x += cells(text)
        return x

    def fill(self, y, x, w, attr=0):
        self.put(y, x, ' ' * w, attr)

    def box(self, y, x, h, w, title='', attr=None):
        g, a = self.g, attr if attr is not None else self.t.a['frame']
        self.put(y, x, g['tl'] + g['h'] * (w - 2) + g['tr'], a)
        for r in range(1, h - 1):
            self.put(y + r, x, g['v'], a)
            self.put(y + r, x + w - 1, g['v'], a)
        self.put(y + h - 1, x, g['bl'] + g['h'] * (w - 2) + g['br'], a)
        if title:
            self.put(y, x + 2, ' %s ' % title, self.t.a['accent'])

    def hsep(self, y, x, w, label='', attr=None, tee=''):
        """Horizontal rule with tees; `tee` = column offsets of 'bt'."""
        g, a = self.g, attr if attr is not None else self.t.a['frame']
        self.put(y, x, g['lt'] + g['h'] * (w - 2) + g['rt'], a)
        if label:
            self.put(y, x + 2, ' %s ' % label, self.t.a['accent'])

    def keybar(self, y, x, w, groups):
        """groups: [[(key, label)...]...]; drops groups that don't fit."""
        a, sep = self.t.a, ' %s ' % self.g['v']
        parts, used = [], 0
        for gr in groups:
            seg = []
            for k, l in gr:
                seg += [(k, a['key']), (' ' + l + '  ', a['text'])]
            n = sum(cells(t) for t, __ in seg)
            if parts:
                n += cells(sep)
            if used + n > w - 2:
                break
            if parts:
                seg.insert(0, (sep, a['frame']))
            parts += seg
            used += n
        self.segs(y, x + 1, parts, x + w - 1)

    def bar(self, w, frac):
        n = int(round(max(0, min(1, frac)) * w))
        return self.g['bar'] * n + self.g['bar0'] * (w - n)

    # -- input -----------------------------------------------------------
    def key(self, timeout=None):
        self.scr.timeout(-1 if timeout is None else timeout)
        try:
            return self.scr.get_wch()
        except KeyboardInterrupt:
            return '\x03'
        except curses.error:
            return None

    def frame(self, keep=False):
        """Redraw the background; call at the start of a modal loop.
        Popups drop the cursor the background asked for."""
        self.scr.erase()
        self.cells.clear()
        self.cursor = None
        if self.bg:
            self.bg()
        if not keep:
            self.cursor = None

    def dump_ansi(self):
        """The screen as text with ANSI colors (no trailing newline)."""
        h, w = self.size()
        rows = []
        for y in range(h):
            line = [self.cells.get((y, x), (' ', 0)) for x in range(w)]
            while line and line[-1] == (' ', 0):
                line.pop()
            out, last = [], None
            for ch, attr in line:
                if attr != last:
                    out.append(sgr(attr))
                    last = attr
                out.append(ch)
            rows.append(''.join(out) + '\x1b[0m')
        return '\n'.join(rows)

    def flush(self):
        try:
            curses.curs_set(1 if self.cursor else 0)
        except curses.error:
            pass
        if self.cursor:
            self.scr.move(*self.cursor)
        self.scr.refresh()

    # -- popups ----------------------------------------------------------
    def popup(self, h, w, title='', attr=None):
        H, W = self.size()
        h, w = min(h, H), min(w, W)
        y, x = (H - h) // 2, (W - w) // 2
        for r in range(h):
            self.fill(y + r, x, w)
        self.box(y, x, h, w, title, attr)
        return y, x, h, w

    def text_popup(self, title, lines, attr=None, hint=_('Enter: close')):
        pos = 0
        while True:
            H, W = self.size()
            lines = [p for l in lines for p in
                     wrap(l.expandtabs(8), max(W - 8, 20), '  ') or ['']]
            w = min(max([cells(l) for l in lines] + [cells(hint), 30]) + 4,
                    W - 2)
            page = max(1, min(len(lines), H - 6))
            pos = max(0, min(pos, len(lines) - page))
            self.frame()
            y, x, h, w = self.popup(page + 4, w, title, attr)
            for i, l in enumerate(lines[pos:pos + page]):
                self.put(y + 2 + i, x + 2, clip(l.expandtabs(8), w - 4))
            more = ' (%d/%d)' % (pos + page, len(lines)) \
                if len(lines) > page else ''
            self.put(y + h - 1, x + 2, ' %s%s ' % (hint, more),
                     self.t.a['dim'])
            self.flush()
            k = self.key()
            if k in ('\n', '\r', curses.KEY_ENTER, 'q', '\x1b'):
                return
            pos += {curses.KEY_DOWN: 1, 'j': 1, curses.KEY_UP: -1, 'k': -1,
                    curses.KEY_NPAGE: page, ' ': page,
                    curses.KEY_PPAGE: -page, 'g': -len(lines),
                    'G': len(lines)}.get(k, 0)

    def confirm(self, text, title=_('Confirm'), danger=False):
        """Yes/No popup; the default is No.  True for Yes."""
        sel = 1
        lines = text.split('\n')
        while True:
            self.frame()
            w = max(max(cells(l) for l in lines) + 6, 30)
            y, x, h, w = self.popup(len(lines) + 5, w, title,
                                    self.t.a['err'] if danger else None)
            for i, l in enumerate(lines):
                self.put(y + 2 + i, x + 3, l)
            bx = x + (w - 20) // 2
            for n, l in enumerate((_('Yes'), _('No'))):
                self.put(y + h - 2, bx + n * 10, '[ %s ]' % l,
                         self.t.a['field_on' if n == sel else 'accent'])
            self.flush()
            k = self.key()
            if isinstance(k, str) and k.lower() in 'yn' and k.strip():
                return k.lower() == 'y'
            if k in ('\x1b', 'q'):
                return False
            if k in ('\n', '\r', curses.KEY_ENTER):
                return sel == 0
            if k in (curses.KEY_LEFT, curses.KEY_RIGHT, '\t', 'h', 'l'):
                sel = 1 - sel

    def choice(self, text, options, title=''):
        """Pick by hotkey or Left/Right+Enter; options [(key, label)]."""
        sel = 0
        while True:
            self.frame()
            row = '   '.join('[%s] %s' % o for o in options)
            w = max(cells(text), cells(row)) + 6
            y, x, h, w = self.popup(6, w, title)
            self.put(y + 2, x + 3, text)
            cx = x + 3
            for n, (k, l) in enumerate(options):
                t = '[%s] %s' % (k, l)
                self.put(y + 4, cx, t,
                         self.t.a['field_on' if n == sel else 'accent'])
                cx += cells(t) + 3
            self.flush()
            k = self.key()
            if k in ('\x1b', 'q'):
                return None
            for o in options:
                if isinstance(k, str) and k.lower() == o[0].lower():
                    return o[0]
            if k in ('\n', '\r', curses.KEY_ENTER):
                return options[sel][0]
            if k == curses.KEY_LEFT:
                sel = max(0, sel - 1)
            elif k in (curses.KEY_RIGHT, '\t'):
                sel = min(len(options) - 1, sel + 1)

    def ask(self, title, fields, hint=_('Enter: ok  Esc: cancel')):
        """Popup form of text fields [(label, default)]; list or None."""
        fs = [TextField(l, d) for l, d in fields]
        form = Form(fs)
        while True:
            self.frame()
            lw = max(cells(f.label) for f in fs) + 2
            H, W = self.size()
            w = min(max(60, cells(title) + 8), W - 2)
            y, x, h, w = self.popup(len(fs) + 4, w, title)
            for n, f in enumerate(fs):
                self.put(y + 2 + n, x + 2, f.label, self.t.a['label'])
                f.draw(self, y + 2 + n, x + 2 + lw, w - lw - 4,
                       n == form.f)
            self.put(y + h - 1, x + 2, ' %s ' % hint, self.t.a['dim'])
            self.flush()
            k = self.key()
            if k == '\x1b':
                return None
            if k in ('\n', '\r', curses.KEY_ENTER):
                if form.f == len(fs) - 1:
                    return [f.text for f in fs]
                form.move(1)
            else:
                form.handle(k)

    def listbox(self, title, items, i=0, hint=_('Enter: choose  Esc: back'),
                keys='', filt=False, attrs=None):
        """Choose from `items`; returns (key, index) or (None, None).
        key is '\\n' for Enter, or one of `keys`.  With `filt` typing
        narrows the list."""
        q = ''
        while True:
            H, W = self.size()
            shown = [n for n, t in enumerate(items)
                     if q.lower() in t.lower()]
            i = max(0, min(i, len(shown) - 1))
            page = max(1, min(max(len(shown), 1), H - 6))
            top = max(0, min(i - page + 1, len(shown) - page)) \
                if i >= page else 0
            w = min(max([cells(t) for t in items] + [cells(hint), 30]) + 6,
                    W - 2)
            self.frame()
            y, x, h, w = self.popup(page + 4, w, title)
            for r, n in enumerate(shown[top:top + page]):
                sel = top + r == i
                a = self.t.a['sel'] if sel else \
                    (attrs[n] if attrs else self.t.a['text'])
                self.fill(y + 2 + r, x + 1, w - 2, a if sel else 0)
                self.put(y + 2 + r, x + 2, clip(items[n], w - 4), a)
            if not shown:
                self.put(y + 2, x + 2, _('(nothing)'), self.t.a['dim'])
            self.put(y + h - 1, x + 2, ' %s%s ' % (
                ('/' + q + '  ') if q else '', hint), self.t.a['dim'])
            self.flush()
            k = self.key()
            if k == '\x1b' or (k == 'q' and not filt):
                return None, None
            if k in ('\n', '\r', curses.KEY_ENTER) and shown:
                return '\n', shown[i]
            if k in (curses.KEY_DOWN, 'j') and not (filt and k == 'j'):
                i += 1
            elif k in (curses.KEY_UP, 'k') and not (filt and k == 'k'):
                i -= 1
            elif k == curses.KEY_NPAGE:
                i += page
            elif k == curses.KEY_PPAGE:
                i -= page
            elif filt and k in (curses.KEY_BACKSPACE, '\x7f', '\b'):
                q = q[:-1]
            elif isinstance(k, str) and k in keys and shown:
                return k, shown[i]
            elif filt and isinstance(k, str) and k.isprintable():
                q += k


def setup_locale():
    try:
        locale.setlocale(locale.LC_ALL, '')
    except locale.Error:
        pass
