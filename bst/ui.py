# SPDX-License-Identifier: GPL-2.0-only
"""Theme, drawing helpers and widgets for the curses interface."""
import curses
import locale
import os

B, D, R, U = (curses.A_BOLD, curses.A_DIM, curses.A_REVERSE,
              curses.A_UNDERLINE)

# name: (fg, bg) for 256 colours, (fg, bg) for 8 colours, attrs, attrs
# without colours.
PAL = {
    'text':     ((-1, -1), (-1, -1), 0, 0),
    'title':    ((231, 24), (7, 4), B, R | B),
    'frame':    ((73, -1), (6, -1), 0, 0),
    'accent':   ((80, -1), (6, -1), B, B),
    'bad':      ((203, -1), (1, -1), 0, 0),
    'good':     ((78, -1), (2, -1), 0, 0),
    'skip':     ((221, -1), (3, -1), 0, 0),
    'now':      ((213, -1), (5, -1), B, B),
    'dim':      ((244, -1), (-1, -1), D, D),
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

UNI = dict(tl='┌', tr='┐', bl='└', br='┘', h='─', v='│', lt='├', rt='┤',
           tt='┬', bt='┴', hh='━', dot='●', on='■', off='·', cur='▶',
           ok='✓', no='✗', bar='█', bar0='░', redo='┄', undo='↶',
           arrow='←', bullet='•', ell='…', spin='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏')
ASC = dict(tl='+', tr='+', bl='+', br='+', h='-', v='|', lt='+', rt='+',
           tt='+', bt='+', hh='=', dot='o', on='#', off='.', cur='>',
           ok='+', no='x', bar='#', bar0='-', redo='-', undo='<',
           arrow='<', bullet='*', ell='~', spin='|/-\\')


class Theme:
    def __init__(self):
        self.a = {}
        color = False
        if curses.has_colors() and 'NO_COLOR' not in os.environ:
            try:
                curses.use_default_colors()
                color = curses.COLORS >= 8
            except curses.error:
                pass
        wide = color and curses.COLORS >= 256
        for n, (c256, c8, attr, mono) in PAL.items():
            if not color:
                self.a[n] = mono
                continue
            fg, bg = c256 if wide else c8
            try:
                curses.init_pair(len(self.a) + 1, fg, bg)
            except curses.error:
                self.a[n] = mono
                continue
            self.a[n] = curses.color_pair(len(self.a) + 1) | attr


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
            x += len(txt) + 3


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
            x += len(txt) + 3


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


class UI:
    def __init__(self, scr):
        self.scr = scr
        self.t = Theme()
        self.g = glyphs()
        self.bg = None          # redraws the screen below a popup
        self.cursor = None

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

    def segs(self, y, x, parts, maxx=None):
        """Draw [(text, attr)...]; returns the x after the last one."""
        maxx = maxx or self.size()[1]
        for text, attr in parts:
            text = text[:max(0, maxx - x)]
            self.put(y, x, text, attr)
            x += len(text)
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
            n = sum(len(t) for t, _ in seg)
            if parts:
                n += len(sep)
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
        self.cursor = None
        if self.bg:
            self.bg()
        if not keep:
            self.cursor = None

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

    def text_popup(self, title, lines, attr=None, hint='Enter: close'):
        pos = 0
        while True:
            H, W = self.size()
            w = min(max([len(l) for l in lines] + [len(hint), 30]) + 4,
                    W - 2)
            page = max(1, min(len(lines), H - 6))
            pos = max(0, min(pos, len(lines) - page))
            self.frame()
            y, x, h, w = self.popup(page + 4, w, title, attr)
            for i, l in enumerate(lines[pos:pos + page]):
                self.put(y + 2 + i, x + 2, l.expandtabs(8)[:w - 4])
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

    def confirm(self, text, title='Confirm', danger=False):
        """Yes/No popup; the default is No.  True for Yes."""
        sel = 1
        lines = text.split('\n')
        while True:
            self.frame()
            w = max(max(len(l) for l in lines) + 6, 30)
            y, x, h, w = self.popup(len(lines) + 5, w, title,
                                    self.t.a['err'] if danger else None)
            for i, l in enumerate(lines):
                self.put(y + 2 + i, x + 3, l)
            bx = x + (w - 20) // 2
            for n, l in enumerate(('Yes', 'No')):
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
            w = max(len(text), len(row)) + 6
            y, x, h, w = self.popup(6, w, title)
            self.put(y + 2, x + 3, text)
            cx = x + 3
            for n, (k, l) in enumerate(options):
                t = '[%s] %s' % (k, l)
                self.put(y + 4, cx, t,
                         self.t.a['field_on' if n == sel else 'accent'])
                cx += len(t) + 3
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

    def ask(self, title, fields, hint='Enter: ok  Esc: cancel'):
        """Popup form of text fields [(label, default)]; list or None."""
        fs = [TextField(l, d) for l, d in fields]
        form = Form(fs)
        while True:
            self.frame()
            lw = max(len(f.label) for f in fs) + 2
            H, W = self.size()
            w = min(max(60, len(title) + 8), W - 2)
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

    def listbox(self, title, items, i=0, hint='Enter: choose  Esc: back',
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
            w = min(max([len(t) for t in items] + [len(hint), 30]) + 6,
                    W - 2)
            self.frame()
            y, x, h, w = self.popup(page + 4, w, title)
            for r, n in enumerate(shown[top:top + page]):
                sel = top + r == i
                a = self.t.a['sel'] if sel else \
                    (attrs[n] if attrs else self.t.a['text'])
                self.fill(y + 2 + r, x + 1, w - 2, a if sel else 0)
                self.put(y + 2 + r, x + 2, items[n][:w - 4], a)
            if not shown:
                self.put(y + 2, x + 2, '(nothing)', self.t.a['dim'])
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
