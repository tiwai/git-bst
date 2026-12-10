# SPDX-License-Identifier: GPL-2.0-only
"""Full-screen interface (curses) started by a bare `git bst`."""
import contextlib
import curses
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from collections import deque

from . import gitx
from .core import SESS, STACK, Bst, role_for
from .gitx import Error
from .i18n import _, ngettext
from .model import INIT_RE, fmt_time, label_of, role_of
from .ui import (THEME_NAMES, UI, Buttons, Check, Form, Radio, TextField,
                 cells, clip,
                 load_overrides, pick_theme, setup_locale, sgr,
                 theme_pref)

HELP = _("""\
 Answer         y / n / s     yes (bug present) / no / skip
 Rollback       u             undo the last answer
                r             redo an undone answer
                e             amend the selected step
 Steps          Up/Down       select a step
                Enter         details of the selected step
                m             edit its note (also right after an answer)
                a             saved files (add, view, diff, edit, remove)
 Details        Tab, 1-5      summary / diff / files / run log / commits
                PgUp/PgDn     scroll the detail pane
                c             browse the commits around the selected one
                              (t there: test the chosen commit next)
 Automation     A             run a test command until the end (live)
                Esc           stop the run
                v             commits still in range
 Sessions       S             save the session and end it
                L             saved/stacked sessions (restore, drop)
                P             push: stack it and start a new one
                p             pop: restore the stacked one
                x             reset (end the session)
 Other          T             color theme: auto, dark, light, solarized,
                              mono (remembered in git config bst.theme)
                ?             this help
                q             quit (the session stays as it is)
""")

CHILD = ('import sys; sys.path.insert(0, %r); '
         'from bst.cli import main; sys.exit(main())')
TABS = (_('Summary'), _('Diff'), _('Files'), _('Run log'), _('Commits'))


@contextlib.contextmanager
def quiet():
    """Collect what git and bst print to fds 1 and 2."""
    res = []
    tmp = tempfile.TemporaryFile('w+b')
    sys.stdout.flush()
    sys.stderr.flush()
    s1, s2 = os.dup(1), os.dup(2)
    os.dup2(tmp.fileno(), 1)
    os.dup2(tmp.fileno(), 2)
    try:
        yield res
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(s1, 1)
        os.dup2(s2, 2)
        os.close(s1)
        os.close(s2)
        tmp.seek(0)
        res.extend(tmp.read().decode(errors='replace').splitlines())
        tmp.close()


def split(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


class Tui:
    def __init__(self, scr, b, pref='auto', theme='dark', overrides=None):
        self.scr, self.b = scr, b
        self.pref, self.auto = pref, theme
        self.ui = UI(scr, theme, overrides)
        self.ui.bg = self.paint
        self.sel = 10 ** 6
        self.top = 0
        self.tab = 1
        self.dscroll = 0
        self.dkey = None
        self.dlen = self.dh = 0
        self.msg = ('', 0)
        self.j = None
        self.subj = {}
        self.ents = []
        self.idle = []
        self.isel = 0
        self.nstack = self.nsaved = 0
        self.cache = {}
        self.run = None
        self.rmap = None
        self.auto_new = True
        curses.curs_set(0)

    # -- low level ----------------------------------------------------
    def say(self, text, level=0):
        """Message line; level 1 = error."""
        self.msg = (text, level)

    def key(self, timeout=None):
        return self.ui.key(timeout)

    def draw(self):
        self.ui.frame(True)
        self.ui.flush()

    def prompt(self, label, default=''):
        r = self.ui.ask(label.strip(': '), [('', default)])
        return r[0] if r else None

    def pager(self, title, lines):
        ui, st = self.ui, {'pos': 0}

        def paint():
            h, w = ui.size()
            page = h - 2
            st['pos'] = max(0, min(st['pos'], len(lines) - page))
            ui.box(0, 0, h, w, title)
            for i, l in enumerate(lines[st['pos']:st['pos'] + page]):
                if isinstance(l, str):
                    l = [(l, ui.t.a['text'])]
                ui.segs(1 + i, 2, l, w - 2)
            ui.put(h - 1, 2, _(' q: close  Up/Down/PgUp/PgDn/g/G: scroll '),
                   ui.t.a['dim'])
            st['page'] = page
        old, ui.bg = ui.bg, paint
        try:
            while True:
                self.draw()
                k = self.key()
                if k in ('q', '\x1b', '\n'):
                    return
                st['pos'] += {
                    curses.KEY_DOWN: 1, 'j': 1, curses.KEY_UP: -1, 'k': -1,
                    curses.KEY_NPAGE: st['page'], ' ': st['page'],
                    curses.KEY_PPAGE: -st['page'], 'g': -len(lines),
                    'G': len(lines)}.get(k, 0)
        finally:
            ui.bg = old

    def browse(self, start):
        """Pick a file; returns its path or None.  Up/Down/Enter, Left or
        Backspace = parent, '.' toggles hidden files, '/' types a path."""
        ui = self.ui
        st = {'d': os.path.abspath(start), 'i': 0, 'hidden': False,
              'ents': []}

        def listing():
            d = st['d']
            try:
                names = os.listdir(d)
            except OSError as e:
                self.say(str(e), 1)
                st['d'], names = os.path.dirname(d), []
                return listing()
            if not st['hidden']:
                names = [n for n in names if not n.startswith('.')]
            st['ents'] = ['..'] + sorted(
                names, key=lambda n: (not os.path.isdir(os.path.join(d, n)),
                                      n.lower()))

        def paint():
            h, w = ui.size()
            d, ents = st['d'], st['ents']
            page = h - 2
            st['i'] = max(0, min(st['i'], len(ents) - 1))
            top = max(0, st['i'] - page + 1)
            ui.box(0, 0, h, w, d)
            for r, n in enumerate(ents[top:top + page]):
                sel = top + r == st['i']
                isd = os.path.isdir(os.path.join(d, n))
                a = ui.t.a['sel'] if sel else \
                    ui.t.a['accent'] if isd else ui.t.a['text']
                if sel:
                    ui.fill(1 + r, 1, w - 2, a)
                ui.put(1 + r, 2, n + ('/' if isd and n != '..' else ''), a)
            ui.put(h - 1, 2, _(' Enter: open/choose  Left: parent  '
                   '.: hidden  /: type path  Esc: cancel '), ui.t.a['dim'])
        old, ui.bg = ui.bg, paint
        try:
            while True:
                listing()
                self.draw()
                k = self.key()
                d, ents, i = st['d'], st['ents'], st['i']
                page = ui.size()[0] - 2
                if k in ('q', '\x1b'):
                    return None
                if k in (curses.KEY_DOWN, 'j'):
                    st['i'] += 1
                elif k in (curses.KEY_UP, 'k'):
                    st['i'] -= 1
                elif k == curses.KEY_NPAGE:
                    st['i'] += page
                elif k == curses.KEY_PPAGE:
                    st['i'] -= page
                elif k == '.':
                    st['hidden'] = not st['hidden']
                elif k == '/':
                    t = self.prompt(_('Path: '), d + os.sep)
                    if t:
                        return os.path.expanduser(t)
                elif k in (curses.KEY_LEFT, curses.KEY_BACKSPACE, '\x7f',
                           'h'):
                    st['d'], st['i'] = os.path.dirname(d), 0
                elif k in ('\n', '\r', curses.KEY_ENTER, curses.KEY_RIGHT,
                           'l'):
                    full = os.path.normpath(os.path.join(d, ents[i]))
                    if os.path.isdir(full):
                        st['d'], st['i'] = full, 0
                    elif k not in (curses.KEY_RIGHT, 'l'):
                        return full
        finally:
            ui.bg = old

    def suspended(self, fn):
        """Run fn on the plain terminal (editor)."""
        curses.def_prog_mode()
        curses.endwin()
        try:
            return fn()
        finally:
            curses.reset_prog_mode()
            self.scr.clear()

    # -- running bst operations ----------------------------------------
    def do(self, fn, *a, show_all=False, **kw):
        """Run an operation; report its output or error.  True if ok."""
        ok = True
        with quiet() as out:
            try:
                fn(*a, **kw)
            except Error as e:
                ok = False
                out.extend(str(e).splitlines())
        out = [l for l in out if l.strip()]
        # git >= 2.5x quotes the term: "is the first 'bad' commit"
        done = any(re.search(r"first '?\w+'? commit", l) for l in out)
        if done and ok and self.b.finished():
            self.finished_popup(out)
        elif done and ok:
            self.ui.text_popup(_('Only skipped commits left'), out,
                               self.ui.t.a['err'])
        elif (len(out) > 2 and show_all) or (out and not ok):
            self.ui.text_popup(_('Result') if ok else _('Error'), out,
                               None if ok else self.ui.t.a['err'])
        if out:
            self.say(out[-1] if ok else out[0], 0 if ok else 1)
        return ok

    def run_hooks(self):
        """Run deferred hooks; BST_SCREEN holds the current screen (ANSI)."""
        self.load()
        self.draw()
        self.b.cells = {k: (c, sgr(a)) for k, (c, a) in self.ui.cells.items()}
        with tempfile.NamedTemporaryFile('w', suffix='.ans') as f:
            f.write(self.ui.dump_ansi())
            f.flush()
            self.suspended(lambda: self.b.run_pending(screen=f.name))
        self.b.cells = None

    def finished_popup(self, fallback=()):
        log = self.b.read('BISECT_LOG') or ''
        m = [l for l in log.splitlines() if l.startswith('# first ')]
        lines, title = list(fallback), _('Bisection finished')
        if m:
            t = re.match(r'# first (\S+) commit', m[-1])
            if t:
                title = _('First %s commit found') % t.group(1)
            s = re.search(r'\[([0-9a-f]{40,64})\]', m[-1])
            if s:
                p = gitx.run('show', '--stat', '--format=fuller',
                             '--no-color', s.group(1), check=False)
                lines = p.stdout.splitlines()
        if self.b.pending:
            self.run_hooks()
        self.ui.text_popup(title, lines, self.ui.t.a['good'])

    # -- data -----------------------------------------------------------
    def load(self):
        try:
            self.j = self.b.sync(write=not self.run)
        except Error as e:
            self.j = None
            self.say(str(e).splitlines()[0], 1)
        j = self.j
        self.nstack = len(gitx.refs(STACK))
        self.nsaved = len(gitx.refs(SESS))
        if not j:
            self.idle = [(p, n, s) for p in (STACK, SESS)
                         for n, s in self.b.sessions(p)]
            self.isel = max(0, min(self.isel, len(self.idle) - 1))
            return
        revs = [s.rev for s in j.steps]
        cur = self.b.current_rev()
        if cur:
            revs.append(cur)
        self.subj = gitx.subjects(revs) if revs else {}
        e = [('start', 0)] + [('step', n) for n in range(1, j.applied + 1)]
        if not (self.b.finished() or self.b.exhausted()):
            e.append(('now', 0))
        e += [('redo', n) for n in range(j.applied + 1, len(j.steps) + 1)]
        self.ents = e
        if self.sel >= 10 ** 5:
            self.sel = next((i for i, x in enumerate(e) if x[0] == 'now'),
                            j.applied)
        self.sel = max(0, min(self.sel, len(e) - 1))

    def target(self):
        """Step number the selection stands for (the last answered one
        when the commit under test is selected), or None."""
        kind, n = self.ents[self.sel]
        if kind == 'step':
            return n
        if kind == 'now' and self.j.applied:
            return self.j.applied
        return None

    def cinfo(self, rev):
        if ('c', rev) not in self.cache:
            p = gitx.run('log', '-1', '--format=%an <%ae>%x00%ar', rev,
                         check=False)
            a, __, r = p.stdout.strip().partition('\0')
            self.cache['c', rev] = (a, r)
        return self.cache['c', rev]

    def numstat(self, a, b):
        if (a, b) not in self.cache:
            p = gitx.run('diff', '--numstat', a, b, check=False)
            f = p.stdout.split()
            self.cache[a, b] = '+%s -%s' % (f[0], f[1]) if len(f) > 1 \
                else 'changed'
        return self.cache[a, b]

    def file_lines(self, n):
        """[(name, summary)] of the saved files of step n."""
        j = self.j
        s = j.steps[n - 1]
        res = []
        for k in sorted(s.files):
            if not (k.startswith('artifacts/') or k == 'run.log'):
                continue
            prev = [t for t in j.steps[:n - 1] if k in t.files]
            if not prev:
                st = 'new'
            elif prev[-1].files[k] == s.files[k]:
                st = 'unchanged'
            else:
                st = self.numstat(prev[-1].files[k], s.files[k])
            res.append((k, st))
        return res

    def blob(self, sha):
        return gitx.run('cat-file', 'blob', sha, binary=True).stdout.decode(
            errors='replace')

    # -- range map ------------------------------------------------------
    def initial_range(self):
        """(bad, goods) when the range first had both ends, or None."""
        j = self.j
        new, old = j.meta['terms']
        bad, goods = None, []
        evs = []
        for l in j.pre:
            m = INIT_RE.match(l)
            if m:
                evs.append((role_of(m.group(1), new, old), m.group(2)))
        evs += [(s.role, s.rev) for s in j.steps[:j.applied]]
        for role, rev in evs:
            if role == 'new' and not bad:
                bad = rev
            elif role == 'old':
                goods.append(rev)
            if bad and goods:
                return bad, goods
        return None

    def map_cells(self, width):
        """[(char kind, answer)] for `width` cells, or None."""
        j = self.j
        ir = self.initial_range()
        if not ir or self.b.finished():
            return None
        if self.rmap is None or self.rmap[0] != ir:
            p = gitx.run('rev-list', '--topo-order', ir[0], '--not',
                         *ir[1], check=False)
            self.rmap = (ir, p.stdout.split()[::-1], None, None)
        key = (j.tip(), j.applied)
        if self.rmap[2] != key:
            self.rmap = self.rmap[:2] + (key, self.b.range_revs(j))
        commits, left = self.rmap[1], self.rmap[3]
        if not commits or not left:
            return None
        cur = self.b.current_rev()
        ans = {s.rev: label_of(j.meta['mode'], s.role)
               for s in j.steps[:j.applied]}
        n = len(commits)
        width = min(width, n)
        cells = []
        for i in range(width):
            part = commits[i * n // width:(i + 1) * n // width]
            if cur in part:
                cells.append(('cur', None))
            elif any(c in left for c in part):
                cells.append(('in', None))
            else:
                a = next((ans[c] for c in part if c in ans), None)
                cells.append(('out', a))
        return cells

    # -- drawing --------------------------------------------------------
    def paint(self):
        h, w = self.ui.size()
        if h < 12 or w < 40:
            self.ui.put(0, 0, _('terminal too small'))
        elif not self.j:
            self.paint_idle(h, w)
        else:
            self.paint_main(h, w)

    def status_label(self):
        parts = [_('stack: %d') % self.nstack, _('saved: %d') % self.nsaved]
        return (' %s ' % ' │ '.join(parts)
                if self.ui.g['v'] != '|' else ' %s ' % ' | '.join(parts))

    def paint_status(self, h, w):
        ui, a = self.ui, self.ui.t.a
        ui.hsep(h - 3, 0, w, self.status_label().strip())
        text, lvl = self.msg
        if text:
            mark = ui.g['no'] if lvl else ui.g['ok']
            t = ' %s %s ' % (mark, text)
            ui.put(h - 3, max(2, w - cells(t) - 2), clip(t, w - 4),
                   a['err'] if lvl else a['ok'])

    def paint_head(self, w):
        ui, a, j = self.ui, self.ui.t.a, self.j
        m = j.meta
        parts = [(' git bst ', a['title']), (' ', a['frame']),
                 (' %s ' % (_('FIND-FIX') if m['mode'] == 'fix'
                            else _('FIND-REGRESSION')), a['b_now']),
                 ('  "%s"' % m['desc'] if m['desc'] else _('  (no description)'),
                  a['text'])]
        ui.segs(0, 2, parts + [(' ', a['frame'])], w - 2)
        right = ''
        if self.run:
            right = _('%s running %d:%02d') % (
                ui.g['spin'][int(time.time() * 8) % len(ui.g['spin'])],
                *divmod(int(time.time() - self.run['t0']), 60))
        else:
            left = self.b.range_left(j)
            if self.b.finished():
                right = _('finished')
                rev = self.b.found_rev()
                if rev:
                    s = self.subj.get(rev) or gitx.subjects([rev]).get(rev, '')
                    right = _('finished: %s %s') % (rev[:12], s)
                    room = w - 8 - sum(cells(t) for t, __ in parts)
                    right = clip(right, max(8, room))
            elif left:
                right = _('~%s steps (%s commits)') % (left[1], left[0])
        if right:
            ui.put(0, max(2, w - cells(right) - 3), ' %s ' % right,
                   a['accent'])

    def paint_map(self, y, w):
        ui, a, g, m = self.ui, self.ui.t.a, self.ui.g, self.j.meta
        new, old = m['terms']
        lt, rt = '%s %s ' % (old, g['dot']), ' %s %s' % (g['dot'], new)
        cells = self.map_cells(w - 4 - len(lt) - len(rt))
        if not cells:
            return False
        x = ui.segs(y, 2, [(lt, a['dim'])])
        for kind, ans in cells:
            if kind == 'cur':
                ch, at = '?', a['now']
            elif kind == 'in':
                ch, at = g['on'], a['accent']
            elif ans:
                ch, at = g['dot'], a['bad' if ans == 'yes' else
                                     'good' if ans == 'no' else 'skip']
            else:
                ch, at = g['hh'], a['dim']
            ui.put(y, x, ch, at)
            x += 1
        ui.put(y, x, rt, a['dim'])
        return True

    def tab_parts(self):
        a = self.ui.t.a
        res = []
        e = self.ents[self.sel] if self.ents else ('start', 0)
        nf = 0
        if e[0] in ('step', 'redo'):
            nf = len(self.file_lines(e[1]))
        for n, name in enumerate(TABS, 1):
            t = ' %d %s%s ' % (n, name, ' (%d)' % nf if n == 3 and nf
                               else '')
            res.append((t, a['tab_on'] if n == self.tab else a['dim']))
        return res

    def keys(self):
        j, fin = self.j, self.b.finished()
        m = j.meta
        yes, no = (m['terms'][1], m['terms'][0]) if m['mode'] == 'fix' \
            else (m['terms'][0], m['terms'][1])
        if self.run:
            return [[('Esc', _('stop the run'))], [('Tab', _('tabs'))],
                    [('?', _('help'))]]
        g = [] if fin or self.b.exhausted() else [[('y', yes), ('n', no), ('s', _('skip'))]]
        g += [[('u', _('undo')), ('r', _('redo')), ('e', _('amend')), ('m', _('note'))],
              [('a', _('files')), ('c', _('commits'))] +
              ([('v', _('result'))] if fin else [('A', _('run')), ('v', _('range'))]),
              [('S', _('save')), ('x', _('reset'))],
              [('Tab', _('tabs')), ('T', _('theme')), ('?', _('help')),
               ('q', _('quit'))]]
        return g

    def paint_main(self, h, w):
        ui, g, a = self.ui, self.ui.g, self.ui.t.a
        kind = 'wide' if w >= 110 else 'stack' if w >= 80 else 'compact'
        ui.box(0, 0, h, w)
        self.paint_head(w)
        y = 1
        if kind != 'compact' and self.paint_map(y, w):
            y += 1
        ystat = h - 3
        self.paint_status(h, w)
        ui.keybar(h - 2, 0, w, self.keys())
        e = self.ents[self.sel]
        if kind == 'wide':
            xs = int(w * 0.45)
            ui.hsep(y, 0, w, _('Steps & redo history'))
            ui.segs(y, xs + 2, self.tab_parts(), w - 2)
            ui.put(y, xs, g['tt'], a['frame'])
            for r in range(y + 1, ystat):
                ui.put(r, xs, g['v'], a['frame'])
            ui.put(ystat, xs, g['bt'], a['frame'])
            self.paint_list(y + 1, 1, xs - 1, ystat - y - 1, True)
            self.paint_detail(e, y + 1, xs + 2, w - xs - 3, ystat - y - 1)
        elif kind == 'stack':
            dh = max(4, min(9, h // 3))
            ytab = ystat - dh - 1
            ui.hsep(ytab, 0, w)
            ui.segs(ytab, 2, self.tab_parts(), w - 2)
            self.paint_list(y, 1, w - 2, ytab - y, False, True)
            self.paint_detail(e, ytab + 1, 2, w - 4, dh)
        else:
            self.paint_list(y, 1, w - 2, ystat - y, False, True,
                            compact=True)

    def paint_list(self, y, x, w, rows, wide, header=False, compact=False):
        ui, g, a, j = self.ui, self.ui.g, self.ui.t.a, self.j
        if header:
            hd = ' STEP  ANS     COMMIT   SUBJECT'
            if not compact:
                hd = hd.ljust(w - 10) + ' TAGS'
            ui.put(y, x, hd, a['dim'])
            y, rows = y + 1, rows - 1
        vis = []
        for i, (kd, n) in enumerate(self.ents):
            if kd == 'redo' and not any(v[0] == 'sep' for v in vis):
                vis.append(('sep', 0, None))
            vis.append((kd, n, i))
        sv = next(k for k, v in enumerate(vis) if v[2] == self.sel)
        self.top = max(0, min(self.top, len(vis) - rows))
        if sv < self.top:
            self.top = sv
        if sv >= self.top + rows:
            self.top = sv - rows + 1
        for r in range(rows):
            if self.top + r >= len(vis):
                break
            kd, n, i = vis[self.top + r]
            if kd == 'sep':
                t = g['redo'] * 3 + _(' redo buffer ')
                ui.put(y + r, x + 1, t + g['redo'] * max(0, w - cells(t) - 2),
                       a['dim'])
            else:
                self.paint_row(y + r, x, w, kd, n, i == self.sel, compact)

    def paint_row(self, y, x, w, kd, n, sel, compact):
        ui, g, a, j = self.ui, self.ui.g, self.ui.t.a, self.j
        base = a['sel'] if sel else a['dim'] if kd == 'redo' else a['text']
        if sel:
            ui.fill(y, x, w, base)
        mark = g['cur'] if sel else ' '
        tags = ''
        found = self.b.found_rev() if kd in ('step', 'redo') else None
        if found and not sel and j.steps[n - 1].rev == found:
            mark = g['hit']
        if kd == 'start':
            num, badge, battr = '0', ' START', a['dim']
            rev, subj = '', self.start_text()
        elif kd == 'now':
            cur = self.b.current_rev() or ''
            num, badge, battr = str(j.applied + 1), '  NOW ', a['b_now']
            rev, subj = cur[:8], self.subj.get(cur, '')
            tags = '%s TESTING' % g['arrow']
        else:
            s = j.steps[n - 1]
            ans = label_of(j.meta['mode'], s.role)
            num = '(%d)' % n if kd == 'redo' else str(n)
            badge = ' %-5s' % s.term.upper()[:5]
            battr = a['dim'] if kd == 'redo' else a[
                {'yes': 'b_bad', 'no': 'b_good', 'skip': 'b_skip'}[ans]]
            rev, subj = s.rev[:8], self.subj.get(s.rev, '')
            tg = []
            if s.note:
                tg.append('N')
            na = sum(1 for k in s.files if k.startswith('artifacts/'))
            if na:
                tg.append('A%d' % na)
            if 'run.log' in s.files:
                tg.append('L')
            tags = ' '.join(tg)
        tw = 0 if compact else 10
        sw = max(0, w - 1 - 4 - 1 - 7 - 1 - 8 - 2 - tw)
        if cells(subj) > sw:
            subj = clip(subj, max(0, sw - 1)) + g['ell']
        x = ui.segs(y, x, [('%s%3s ' % (mark, num), base),
                           (badge + ' ', battr), (' ', base),
                           ('%-8s  ' % rev, base),
                           (subj.ljust(sw), base)])
        if tw:
            ui.put(y, x, ' ' + tags, a['accent'] if not sel else base)

    def start_text(self):
        j = self.j
        r = []
        for l in j.pre:
            m = INIT_RE.match(l)
            if m:
                r.append((m.group(1), m.group(2)[:7]))
        new, old = j.meta['terms']
        bad = [s for t, s in r if t == new]
        good = [s for t, s in r if t != new]
        if bad and good:
            return '%s..%s' % (' '.join(good), ' '.join(bad))
        return _('range not set yet')

    def ent_rev(self, e):
        kind, n = e
        if kind == 'now':
            return self.b.current_rev() or ''
        if kind in ('step', 'redo'):
            return self.j.steps[n - 1].rev
        return ''

    def around(self, rev):
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + self.j.meta['terms'][0])
        if ('n', rev, bad) not in self.cache:
            self.cache['n', rev, bad] = gitx.neighbors(
                rev, [bad] if bad else [])
        return self.cache['n', rev, bad]

    def left(self):
        """Commits still in the range (cached per set of bisect refs)."""
        key = ('rng', tuple(sorted(gitx.refs('refs/bisect/').items())))
        if key not in self.cache:
            self.cache[key] = self.b.range_revs(self.j)
        return self.cache[key]

    def commit_row(self, c, subj, target):
        a = self.ui.t.a
        left = self.left()
        out = left is not None and c not in left
        steps = self.j.steps[:self.j.applied]
        mark = next((label_of(self.j.meta['mode'], s.role) for s in steps
                     if s.rev == c), '')
        if c == self.b.current_rev():
            mark = 'now'
        at = {'yes': 'bad', 'no': 'good', 'skip': 'skip',
              'now': 'now'}.get(mark, 'dim')
        return [('>' if c == target else ' ', a['accent']),
                (' %s ' % c[:9], a['dim']), ('%-5s ' % mark, a[at]),
                (subj, a['accent'] if c == target else
                 a['dim'] if out and not mark else a['text'])]

    def commit_browser(self, rev):
        """Scrollable commit list around rev; Enter shows a commit."""
        ui = self.ui
        lst = self.around(rev)
        st = {'i': next((i for i, (c, __) in enumerate(lst) if c == rev), 0),
              'top': 0}

        def paint():
            h, w = ui.size()
            page = h - 2
            st['i'] = max(0, min(st['i'], len(lst) - 1))
            st['top'] = max(0, min(st['top'], len(lst) - page))
            st['top'] = min(max(st['top'], st['i'] - page + 1), st['i'])
            ui.box(0, 0, h, w, _('Commits around %s') % rev[:12])
            for r, (c, s) in enumerate(lst[st['top']:st['top'] + page]):
                parts = self.commit_row(c, s, rev)
                if st['top'] + r == st['i']:
                    parts = [(t, ui.t.a['sel']) for t, __ in parts]
                    parts.append((' ' * w, ui.t.a['sel']))
                ui.segs(1 + r, 1, parts, w - 1)
            ui.put(h - 1, 2, _(' Up/Down/PgUp/PgDn/g/G: move  Enter: show  '
                   't: test this next  q: close '), ui.t.a['dim'])
            st['page'] = page
        old, ui.bg = ui.bg, paint
        try:
            # center the target on entry
            st['top'] = max(0, st['i'] - ui.size()[0] // 2)
            while True:
                self.draw()
                k = self.key()
                if k in ('q', '\x1b'):
                    return
                if k in ('\n', '\r', curses.KEY_ENTER):
                    self.pager(lst[st['i']][0][:12],
                               self.show_lines(lst[st['i']][0], 'fuller'))
                    continue
                if k == 't':
                    c = lst[st['i']][0]
                    if self.b.finished():
                        self.say(_('the bisection is finished'), 1)
                    elif self.ui.confirm(_('Check out %s and test it next?')
                                         % c[:12], _('Test commit')):
                        try:
                            with quiet():
                                self.b.pick(c)
                        except Error as e:
                            self.ui.text_popup(_('Cannot test this commit'),
                                               str(e).splitlines(),
                                               self.ui.t.a['err'])
                        else:
                            self.say(_('testing %s next') % c[:12])
                            self.sel = 10 ** 6
                            return
                    continue
                st['i'] += {
                    curses.KEY_DOWN: 1, 'j': 1, curses.KEY_UP: -1, 'k': -1,
                    curses.KEY_NPAGE: st['page'], ' ': st['page'],
                    curses.KEY_PPAGE: -st['page'], 'g': -len(lst),
                    'G': len(lst)}.get(k, 0)
        finally:
            ui.bg = old

    def show_lines(self, rev, fmt):
        """Highlighted `git show` of rev as segment lists."""
        a = self.ui.t.a
        if (fmt, rev) not in self.cache:
            p = gitx.run('show', '--stat', '-p', '--no-color',
                         '--format=' + fmt, rev, check=False)
            self.cache[fmt, rev] = p.stdout.splitlines()[:3000]
        res = []
        for l in self.cache[fmt, rev]:
            at = a['good'] if l.startswith('+') else \
                a['bad'] if l.startswith('-') else \
                a['accent'] if l.startswith(('@@', 'diff ')) else \
                a['text']
            res.append([(l.expandtabs(8), at)])
        return res

    def detail_lines(self, e):
        j, a = self.j, self.ui.t.a
        kind, n = e
        L = []

        def kv(k, v, at='text'):
            L.append([('%-9s' % k, a['label']), (v, a[at])])
        if self.tab == 2:
            if kind == 'start':
                return [[(_('no commit selected'), a['dim'])]]
            rev = (self.b.current_rev() or '') if kind == 'now' \
                else j.steps[n - 1].rev
            return self.show_lines(rev, '%h %s%n%an, %ar')
        if self.tab == 5:
            rev = self.ent_rev(e)
            if not rev:
                return [[(_('no commit selected'), a['dim'])]]
            return [self.commit_row(c, s, rev) for c, s in self.around(rev)]
        if self.tab == 4:
            if self.run:
                return [[(l, a['text'])] for l in self.run['buf']]
            if kind in ('step', 'redo') and 'run.log' in j.steps[n - 1].files:
                return [[(l, a['text'])] for l in self.blob(
                    j.steps[n - 1].files['run.log']).splitlines()]
            return [[(_('no run log (see A: run a test command)'), a['dim'])]]
        if self.tab == 3:
            if kind not in ('step', 'redo'):
                return [[(_('files belong to answered steps'), a['dim'])]]
            fl = self.file_lines(n)
            if not fl:
                return [[(_('no saved files (a: add one)'), a['dim'])]]
            return [[('%-30s' % k, a['text']), (st, a['dim'])]
                    for k, st in fl]
        m = j.meta
        new, old = m['terms']
        if kind == 'start':
            yes, no = (old, new) if m['mode'] == 'fix' else (new, old)
            kv(_('Mode'), _('find-%s  (yes = %s, no = %s)') % (m['mode'], yes, no))
            kv(_('Goal'), m['desc'] or '-')
            kv(_('Range'), self.start_text())
            kv(_('Test'), m.get('run') or 'not set (A asks for it)')
            pats = gitx.config_all('bst.artifact') + m.get('artifacts', [])
            if pats:
                kv(_('Capture'), ', '.join(pats))
            return L
        if kind == 'now':
            cur = self.b.current_rev() or ''
            who, when = self.cinfo(cur)
            kv(_('Commit'), '%s  %s' % (cur[:12], self.subj.get(cur, '')))
            kv(_('Author'), '%s, %s' % (who, when))
            kv(_('Status'), _('checked out, awaiting your answer'), 'now')
            kv(_('Test'), m.get('run') or 'not set (A asks for it)')
            return L
        s = j.steps[n - 1]
        ans = label_of(m['mode'], s.role)
        kv(_('Step'), '%d%s' % (n, '  (undone)' if kind == 'redo' else ''))
        kv(_('Answer'), '%s (%s)' % (ans, s.term),
           {'yes': 'bad', 'no': 'good', 'skip': 'skip'}[ans])
        kv(_('Commit'), '%s  %s' % (s.rev[:12], self.subj.get(s.rev, '')))
        who, when = self.cinfo(s.rev)
        kv(_('Author'), '%s, %s' % (who, when))
        kv(_('Time'), fmt_time(s.info.get('ts')))
        if 'exit' in s.info:
            kv(_('Exit'), str(s.info['exit']))
        for k, st in self.file_lines(n):
            kv(_('File'), '%s  (%s)' % (k, st))
        if s.note:
            first = True
            for l in s.note.splitlines():
                L.append([('%-9s' % ('Note' if first else ''), a['label']),
                          (l, a['text'])])
                first = False
        return L

    def paint_detail(self, e, y, x, w, h):
        ui, a = self.ui, self.ui.t.a
        lines = self.detail_lines(e)
        key = (e, self.tab, self.j.applied)
        if key != self.dkey:
            self.dkey = key
            self.dscroll = None if self.tab == 4 else 0
        self.dlen, self.dh = len(lines), h
        off = self.dscroll
        if off is None or (self.run and self.tab == 4):
            off = max(0, len(lines) - h)
        off = max(0, min(off, len(lines) - h))
        for r, parts in enumerate(lines[off:off + h]):
            ui.segs(y + r, x, parts, x + w)
        if len(lines) > h:
            t = ' %d/%d ' % (off + h, len(lines))
            ui.put(y + h - 1, x + w - cells(t), t, a['dim'])

    def scroll_detail(self, d):
        top = max(0, self.dlen - self.dh)
        cur = top if self.dscroll is None else self.dscroll
        cur = max(0, min(cur + d, top))
        self.dscroll = None if (self.tab == 4 and cur >= top) else cur

    def paint_idle(self, h, w):
        ui, a, g = self.ui, self.ui.t.a, self.ui.g
        ui.box(0, 0, h, w)
        ui.segs(0, 2, [(' git bst ', a['title']),
                       ('  no bisect in progress ', a['text'])], w - 2)
        self.paint_status(h, w)
        ui.keybar(h - 2, 0, w, [
            [('n', _('new'))] + ([('Enter', _('restore')), ('d', _('drop'))]
                              if self.idle else []),
            [('T', _('theme')), ('?', _('help')), ('q', _('quit'))]])
        cw = min(w - 6, 78)
        ch = min(h - 6, max(9, len(self.idle) + 8))
        cy, cx = (h - 3 - ch) // 2 + 1, (w - cw) // 2
        ui.box(cy, cx, ch, cw, _('Start') if not self.idle else
               _('Start or restore'))
        ui.put(cy + 2, cx + 3, _('No bisect session is running.'), a['text'])
        ui.segs(cy + 3, cx + 3, [('n', a['key']),
                                 ('  start a new bisection', a['text'])])
        if not self.idle:
            ui.put(cy + 5, cx + 3, _('No saved or stacked sessions.'), a['dim'])
            return
        ui.put(cy + 5, cx + 3, _('Saved and stacked sessions:'), a['label'])
        rows = ch - 8
        top = max(0, self.isel - rows + 1)
        for r, (p, n, s) in enumerate(self.idle[top:top + rows]):
            sel = top + r == self.isel
            kind = _('stack') if p == STACK else _('saved')
            t = '%s %-10s %s  %-10s %s' % (
                kind + ' ' * (6 - cells(kind)), n,
                ngettext('%3d step', '%3d steps', s.applied) % s.applied,
                s.meta['mode'], s.meta['desc'])
            at = a['sel'] if sel else a['text']
            if sel:
                ui.fill(cy + 6 + r, cx + 2, cw - 4, at)
            ui.put(cy + 6 + r, cx + 3, clip(t, cw - 6), at)

    # -- actions --------------------------------------------------------
    def answer(self, word):
        j = self.b.need(False)
        try:
            self.b.check_repeat(j, self.b.current_rev())
        except Error:           # nothing left to test: no override
            self.do(self.b.answer, word)
            return
        try:
            self.b.check_contradiction(j, role_for(
                word, j.meta['mode'], *j.meta['terms']), None)
        except Error as e:
            msg = str(e).splitlines()[0].rstrip('.')+'.'
            if not self.ui.confirm(msg + _('  Answer anyway?'), _('Answer')):
                return
            self.do(self.b.answer, word, force=True)
            return
        self.do(self.b.answer, word)

    def amend(self):
        n = self.target()
        if not n:
            self.say(_('select an answered step first'), 1)
            return
        k = self.ui.choice(_('Amend step %d to:') % n,
                           [('y', 'yes'), ('n', 'no'), ('s', 'skip')],
                           _('Amend'))
        if k:
            self.do(self.b.amend, n, {'y': 'yes', 'n': 'no', 's': 'skip'}[k])

    def note(self):
        n = self.target()
        if not n:
            self.say(_('select an answered step first'), 1)
            return
        r = self.ui.ask(_('Note'), [(_('Step %d') % n,
                                  self.j.steps[n - 1].note.replace('\n', ' '))])
        if r is not None:
            self.do(self.b.set_note, n, r[0])

    def pattern(self):
        """Capture a file at every future answer."""
        path = self.browse(self.b.top)
        if not path:
            return
        rel = os.path.relpath(path, self.b.top)
        self.do(self.b.set_meta, 'artifact',
                path if rel.startswith('..') else rel)

    def files(self):
        j = self.j
        n = self.target()
        have = bool(n) and n <= j.applied
        s = j.steps[n - 1] if have else None
        names = sorted(k for k in s.files
                       if k.startswith('artifacts/') or k == 'run.log') \
            if have else []
        pats = gitx.config_all('bst.artifact') + j.meta.get('artifacts', [])
        head = [_('+ capture a file at every answer') +
                (_(' (now: %s)') % ', '.join(pats) if pats else '')]
        if have:
            head.append('+ add a file to step %d' % n)
        __, i = self.ui.listbox(_('Files') + (_(' of step %d') % n if have else ''),
                               head + names)
        if i is None:
            return
        if i == 0:
            self.pattern()
            return
        if have and i == 1:
            path = self.browse(self.b.top)
            if path:
                self.do(lambda: print(_('added'), self.b.add_artifact(n, path)))
            return
        k = names[i - len(head)]
        a = self.ui.choice(k, [('v', _('view')), ('d', _('diff with previous')),
                               ('e', _('edit')), ('r', _('restore')),
                               ('m', _('remove'))], _('File'))
        if a == 'e' and k.startswith('artifacts/'):
            self.suspended(lambda: self.edit(n, k))
        elif a == 'm' and k.startswith('artifacts/'):
            self.do(self.b.rm_artifact, n, k)
        elif a == 'v':
            self.pager(k, self.blob(s.files[k]).splitlines())
        elif a == 'd':
            prev = [t for t in self.j.steps[:n - 1] if k in t.files]
            if not prev:
                self.say(_('no earlier step has %s') % k, 1)
            elif prev[-1].files[k] == s.files[k]:
                self.say(_('unchanged since the previous step'))
            else:
                p = gitx.run('diff', prev[-1].files[k], s.files[k],
                             check=False)
                self.pager(_('%s: previous -> step %d') % (k, n),
                           p.stdout.splitlines())
        elif a == 'r' and k.startswith('artifacts/'):
            self.do(lambda: print(_('restored'), self.b.write_artifact(
                k, s.files[k])))

    def edit(self, n, k):
        try:
            if not self.b.edit_artifact(n, k):
                self.say(_('unchanged'))
        except Error as e:
            self.say(str(e).splitlines()[0], 1)

    def view(self):
        j, new = self.j, self.j.meta['terms'][0]
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + new)
        goods = [v for k, v in r.items()
                 if k.startswith('refs/bisect/%s-' % j.meta['terms'][1])]
        if not bad:
            self.say(_('no bad revision yet'), 1)
            return
        p = gitx.run('log', '--oneline', '--decorate=no', bad, '--not',
                     *goods, check=False)
        self.pager(_('Commits still in range'), p.stdout.splitlines())

    def reset(self):
        if self.ui.confirm(_('End the session?\nAnswers are lost unless '
                           'saved.'), _('Reset'), True):
            self.do(self.b.reset)

    def save(self):
        r = self.ui.ask(_('Save the session'), [(_('Name (empty: auto)'), '')],
                        hint=_('A-Z a-z 0-9 _ - .  Enter: ok  Esc: cancel'))
        if r is not None:
            self.do(self.b.save, r[0] or None)

    def session_items(self):
        items, keys = [], []
        for title, prefix in (('stack', STACK), ('saved', SESS)):
            for name, j in self.b.sessions(prefix):
                items.append('%-6s %-10s %3d steps  %-10s %s' % (
                    title, name, j.applied, j.meta['mode'], j.meta['desc']))
                keys.append((prefix, name))
        return items, keys

    def restore(self, prefix, name):
        if self.b.running():
            if not self.ui.confirm(_('Stack the current session first?'),
                                   _('Restore')):
                return
            if not self.do(self.b.save, prefix=STACK):
                return
        self.do(self.b.restore, name, drop=prefix == STACK, prefix=prefix)

    def drop(self, prefix, name):
        if self.ui.confirm(_('Drop %s?') % name, _('Drop'), True):
            self.do(lambda: gitx.update_refs({prefix + name: None}))

    def sessions(self):
        items, keys = self.session_items()
        if not items:
            self.say(_('no saved or stacked sessions'), 1)
            return
        k, i = self.ui.listbox(_('Sessions'), items, keys='d',
                               hint=_('Enter: restore  d: drop  Esc: back'))
        if i is None:
            return
        if k == 'd':
            self.drop(*keys[i])
        else:
            self.restore(*keys[i])

    # -- start form -----------------------------------------------------
    def check_revs(self, text):
        """(ok, message) for a revision list field; ok None = empty."""
        try:
            toks = shlex.split(text)
        except ValueError:
            return False, _('bad quoting')
        if not toks:
            return None, ''
        shas = []
        for t in toks:
            try:
                shas.append(gitx.rev_parse(t))
            except Error:
                return False, _('unknown revision: %s') % t
        if len(shas) == 1:
            return True, '%s %s' % (shas[0][:7],
                                    gitx.subjects(shas).get(shas[0], ''))
        return True, ngettext('%(n)d revision: %(list)s',
                              '%(n)d revisions: %(list)s', len(shas)) % {
            'n': len(shas), 'list': ' '.join(s[:7] for s in shas)}

    def refs_list(self):
        p = gitx.run('for-each-ref', '--sort=-creatordate', '--count=500',
                     '--format=%(refname:short)', 'refs/tags', 'refs/heads',
                     'refs/remotes', check=False)
        res = ['HEAD']
        for l in p.stdout.splitlines():
            if l and not l.endswith('/HEAD') and l not in res:
                res.append(l)
        return res

    def new(self):
        """The start form; True if a session was started."""
        ui, g, a = self.ui, self.ui.g, self.ui.t.a
        mode = Radio(_('Mode'), [_('Find regression'), _('Find fix')])
        bad, good = TextField(_('Bad')), TextField(_('Good'))
        desc, run = TextField(_('Description')), TextField(_('Test command'))
        paths = TextField(_('Paths'))
        arts = TextField(_('Save files'))
        fp = Check('', False, _('First parent only'))
        btn = Buttons([_('Start'), _('Cancel')])
        form = Form([mode, bad, good, desc, run, paths, arts, fp, btn])
        notes = {}
        st = {'last': 0}

        def preview(w):
            cmd = ['git', 'bst', 'start']
            if mode.sel:
                cmd.append('--fix')
            if desc.text.strip():
                cmd += ['--desc', desc.text.strip()]
            if run.text.strip():
                cmd += ['--run', run.text.strip()]
            for f in split(arts.text):
                cmd += ['--artifact', f]
            if fp.on:
                cmd.append('--first-parent')
            cmd += split(bad.text) + split(good.text)
            if paths.text.strip():
                cmd += ['--'] + split(paths.text)
            return textwrap.wrap(' '.join(shlex.quote(c) for c in cmd),
                                 max(10, w), subsequent_indent='  ',
                                 break_long_words=False)[:3]

        def paint():
            h, w = ui.size()
            fix = mode.sel == 1
            bad.label = _('Fixed') if fix else _('Bad')
            good.label = _('Broken') if fix else _('Good')
            if h < 19 or w < 60:
                ui.put(0, 0, _('terminal too small'))
                return
            roomy = h >= 22
            bw, bh = min(78, w - 2), 22 if roomy else 19
            x0, y0 = (w - bw) // 2, max(0, (h - bh) // 2)
            ui.box(y0, x0, bh, bw, _('Start a new bisection'))
            lw = min(22, max(cells(f.label) for f in form.items) + 2)
            fx, fw = x0 + 2 + max(12, lw), 0
            fw = bw - (fx - x0) - 12
            y = y0 + (2 if roomy else 1)

            def row(f, hint=''):
                nonlocal y
                ui.put(y, x0 + 2, f.label, a['label'])
                f.draw(ui, y, fx, fw if f not in (mode,) else bw, f is form.cur)
                if hint:
                    ui.put(y, fx + fw + 1, hint, a['dim'])
                y += 1

            def blank():
                nonlocal y
                y += 1 if roomy else 0
            row(mode)
            blank()
            for f, empty, gloss in (
                    (bad, _('empty: choose later'),
                     _('bug absent') if fix else _('bug present')),
                    (good, _('optional'),
                     _('bug present') if fix else _('bug absent'))):
                row(f, _('F2 refs'))
                ui.put(y, x0 + 2, clip('(%s)' % gloss, fx - x0 - 3), a['dim'])
                ok, t = notes.get(f, (None, empty))
                if ok is None:
                    ui.put(y, fx + 2, t, a['dim'])
                else:
                    ui.put(y, fx + 2, '%s %s' % (g['ok'] if ok else g['no'],
                                                 t),
                           a['ok'] if ok else a['err'])
                y += 1
            row(desc)
            row(run, _('F2 browse'))
            row(paths, _('F2 browse'))
            row(arts, _('F2 browse'))
            row(fp)
            blank()
            ui.box(y, x0 + 2, 5, bw - 4, _('Preview'))
            for i, l in enumerate(preview(bw - 8)):
                ui.put(y + 1 + i, x0 + 4, l, a['accent'])
            y += 5
            btn.draw(ui, y, x0 + (bw - 24) // 2, bw, btn is form.cur)
            ui.put(y + 1, x0 + 2, clip(_(' Tab/Up/Down move  Space toggle  F2 pick  '
                         'Enter next/start  Esc cancel'), bw - 4), a['dim'])

        def validate(f):
            if f in (bad, good):
                notes[f] = self.check_revs(f.text)

        def go():
            for f in (bad, good):
                validate(f)
                if notes[f][0] is False:
                    form.f = form.items.index(f)
                    return False
            fix = mode.sel == 1
            ok = self.do(self.b.start, 'fix' if fix else 'regression',
                         split(bad.text) + split(good.text),
                         split(paths.text), desc.text.strip(),
                         run.text.strip(), split(arts.text), fp.on, False, None)
            self.sel = 10 ** 6
            return ok

        old, ui.bg = ui.bg, paint
        try:
            while True:
                if form.f != st['last']:
                    validate(form.items[st['last']])
                    st['last'] = form.f
                self.draw()
                k = self.key()
                cur = form.cur
                if k == '\x1b':
                    return False
                if k == '\x13':
                    if go():
                        return True
                elif k in (curses.KEY_F2, '\x12'):
                    if cur in (bad, good):
                        names = self.refs_list()
                        __, i = ui.listbox(
                            _('Pick a revision'), names, filt=True,
                            hint=_('type: filter  Enter: pick  Esc: cancel'))
                        if i is not None:
                            cur.set(names[i] if cur is bad or not cur.text
                                    else cur.text + ' ' + names[i])
                    elif cur in (run, paths, arts):
                        p = self.browse(self.b.top)
                        if p:
                            rel = os.path.relpath(p, self.b.top)
                            p = p if rel.startswith('..') else rel
                            if cur is run and not os.path.isabs(p):
                                p = './' + p
                            q = shlex.quote(p)
                            cur.set(cur.text + ' ' + q if cur is not run
                                    and cur.text else q)
                elif k in ('\n', '\r', curses.KEY_ENTER):
                    if cur is btn:
                        if btn.sel == 1:
                            return False
                        if go():
                            return True
                    else:
                        form.move(1)
                else:
                    form.handle(k)
        finally:
            ui.bg = old

    def push(self):
        self.do(self.b.push)

    def cycle_theme(self):
        """T: next theme; remembered in the global git config."""
        i = THEME_NAMES.index(self.pref) if self.pref in THEME_NAMES else 0
        self.pref = THEME_NAMES[(i + 1) % len(THEME_NAMES)]
        name = self.auto if self.pref == 'auto' else self.pref
        self.ui.t.apply(name)
        self.scr.clear()
        if os.environ.get('BST_THEME'):
            self.say(_('theme: %s (BST_THEME is set: not saved)') % self.pref)
        elif gitx.run('config', '--global', 'bst.theme', self.pref,
                      check=False).returncode:
            self.say(_('theme: %s (could not save it)') % self.pref, 1)
        else:
            self.say(_('theme: %s') % self.pref)

    def pop(self):
        if self.ui.confirm(_('Drop the current session and restore\nthe '
                           'stacked one?'), _('Pop'), True):
            self.do(self.b.pop, force=True)

    # -- live auto-run ---------------------------------------------------
    def autorun(self):
        r = self.ui.ask(_('Run a test command until the end'), [
            (_('Command'), self.j.meta.get('run') or ''),
            (_('Timeout (s)'), '')],
            hint=_('exit 0: bug absent  125: skip  other: bug present'))
        if not r or not r[0].strip():
            return
        cmd, t = r[0].strip(), r[1].strip()
        if t and not t.isdigit():
            self.say(_('timeout must be a number of seconds'), 1)
            return
        top = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        argv = [sys.executable, '-c', CHILD % top, 'run'] + \
            (['--timeout', t] if t else []) + ['--', 'sh', '-c', cmd]
        p = subprocess.Popen(argv, cwd=self.b.top, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT,
                             start_new_session=True,
                             env=dict(os.environ, PYTHONUNBUFFERED='1'))
        self.run = {'p': p, 'buf': deque(maxlen=2000), 'part': '',
                    't0': time.time(), 'cmd': cmd}
        self.tab, self.dkey = 4, None

    def pump_run(self):
        """Read the child's output; True if something changed."""
        r = self.run
        fd = r['p'].stdout.fileno()
        changed = False
        while select.select([fd], [], [], 0)[0]:
            data = os.read(fd, 65536)
            if not data:
                break
            changed = True
            lines = (r['part'] + data.decode(errors='replace')).split('\n')
            r['part'] = lines.pop()
            r['buf'].extend(l.rstrip('\r') for l in lines)
        rc = r['p'].poll()
        if rc is None:
            return changed
        if r['part']:
            r['buf'].append(r['part'])
        r['p'].stdout.close()
        self.run = None
        last = next((l for l in reversed(r['buf']) if l.strip()), '')
        if rc == 0:
            self.say(_('run finished'))
        else:
            self.say(last or 'run exited with %d' % rc, 1)
        return True

    def stop_run(self):
        if self.run and self.ui.confirm(_('Stop the run?'), _('Auto-run'), True):
            try:
                os.killpg(self.run['p'].pid, signal.SIGINT)
            except OSError:
                pass

    def kill_run(self):
        if self.run:
            try:
                os.killpg(self.run['p'].pid, signal.SIGKILL)
            except OSError:
                pass
            self.run['p'].wait()
            self.run = None

    # -- main loop --------------------------------------------------------
    def idle_key(self, k):
        if k == 'n':
            self.new()
        elif k == 'p':
            self.pop()
        elif k in (curses.KEY_DOWN, 'j'):
            self.isel = min(self.isel + 1, len(self.idle) - 1)
        elif k in (curses.KEY_UP, 'k'):
            self.isel = max(0, self.isel - 1)
        elif self.idle and k in ('\n', '\r', curses.KEY_ENTER):
            p, n, __ = self.idle[self.isel]
            self.restore(p, n)
        elif self.idle and k == 'd':
            p, n, __ = self.idle[self.isel]
            self.drop(p, n)

    def loop(self):
        need = True
        while True:
            if need or not self.run:
                self.load()
            need = False
            if not self.j and self.auto_new and not self.idle:
                self.auto_new = False
                self.new()
                continue
            self.auto_new = False
            self.draw()
            k = self.key(120 if self.run else None)
            if self.run:
                need = self.pump_run()
                if not self.run and self.b.finished():
                    self.load()
                    self.finished_popup()
            if k is None:
                continue
            self.msg = ('', 0)
            j = self.j
            if k == 'T':
                self.cycle_theme()
                continue
            if self.run:
                if k in ('\x1b', '\x03'):
                    self.stop_run()
                elif k == 'q':
                    if self.ui.confirm(_('Stop the run and quit?'), _('Quit'),
                                       True):
                        self.kill_run()
                        return
                elif k == '?':
                    self.pager(_('git bst keys'), HELP.splitlines())
                elif self.nav(k):
                    pass
                elif isinstance(k, str) and k.isalpha():
                    self.say(_('auto-run in progress (Esc stops it)'), 1)
                continue
            if k == 'q':
                return
            if k == '?':
                self.pager(_('git bst keys'), HELP.splitlines())
            elif j and k == 'L':
                self.sessions()
            elif not j:
                self.idle_key(k)
            elif self.nav(k):
                pass
            elif k in ('y', 'n', 's'):
                self.answer({'y': 'yes', 'n': 'no', 's': 'skip'}[k])
                self.sel = 10 ** 6
            elif k == 'u':
                self.do(self.b.undo)
                self.sel = 10 ** 6
            elif k == 'r':
                self.do(self.b.redo)
                self.sel = 10 ** 6
            elif k == 'e':
                self.amend()
            elif k == 'm':
                self.note()
            elif k == 'a':
                self.files()
            elif k == 'c':
                rev = self.ent_rev(self.ents[self.sel])
                if rev:
                    self.commit_browser(rev)
                else:
                    self.say(_('no commit selected'), 1)
            elif k in ('\n', '\r', curses.KEY_ENTER):
                e = self.ents[self.sel]
                L = self.detail_lines(e) if self.tab != 2 else []
                kind, n = e
                rev = (self.b.current_rev() or '') if kind == 'now' else \
                    self.j.steps[n - 1].rev if kind in ('step', 'redo') \
                    else ''
                if rev:
                    L = L + [[]] + self.show_lines(rev, '%B')
                self.pager(_('Details'), L)
            elif k == 'A':
                if self.b.finished():
                    self.say(_('the bisection is finished'), 1)
                else:
                    self.autorun()
            elif k == 'v':
                if self.b.finished():
                    self.finished_popup()
                else:
                    self.view()
            elif k == 'S':
                self.save()
            elif k == 'P':
                self.push()
            elif k == 'p':
                self.pop()
            elif k == 'x':
                self.reset()

    def nav(self, k):
        """Selection, tabs and scrolling; True if handled."""
        if not self.j:
            return False
        if k in (curses.KEY_DOWN, 'j'):
            self.sel = min(self.sel + 1, len(self.ents) - 1)
        elif k in (curses.KEY_UP, 'k'):
            self.sel = max(self.sel - 1, 0)
        elif k == '\t':
            self.tab = self.tab % len(TABS) + 1
        elif k == curses.KEY_BTAB:
            self.tab = (self.tab - 2) % len(TABS) + 1
        elif k in ('1', '2', '3', '4', '5'):
            self.tab = int(k)
        elif k == curses.KEY_NPAGE:
            self.scroll_detail(max(1, self.dh - 1))
        elif k == curses.KEY_PPAGE:
            self.scroll_detail(-max(1, self.dh - 1))
        else:
            return False
        return True


def main(b=None):
    b = b or Bst()
    setup_locale()

    pref = theme_pref()
    theme = pick_theme(pref)
    overrides, bad = load_overrides()

    def go(scr):
        b.defer = True
        t = Tui(scr, b, pref, theme, overrides)
        if bad:
            t.say(_('ignored bad bst.color setting: %s') % ', '.join(bad), 1)
        try:
            t.loop()
        finally:
            t.kill_run()
    os.environ.setdefault('ESCDELAY', '25')
    curses.wrapper(go)
