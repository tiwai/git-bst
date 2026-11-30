# SPDX-License-Identifier: GPL-2.0-only
"""Full-screen interface (curses) started by a bare `git bst`."""
import contextlib
import curses
import os
import shlex
import sys
import tempfile

from . import gitx
from .core import SESS, STACK, Bst
from .gitx import Error
from .model import fmt_time, label_of

HELP = """\
 Answer         y / n / s     yes (bug present) / no / skip
                Y / N / S     the same, asking for a note first
 Rollback       u             undo the last answer
                r             redo an undone answer
                e             amend the selected step
 Steps          Up/Down       select a step
                Enter         details of the selected step
                m             edit its note
                a             saved files (add, view, diff, edit, remove)
 Automation     A             run a test command until the end
                v             commits still in range
 Sessions       S             save the session and end it
                L             saved/stacked sessions (restore, drop)
                P             push: stack it and start a new one
                p             pop: restore the stacked one
                x             reset (end the session)
 Other          ?             this help
                q             quit (the session stays as it is)
"""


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


class Quit(Exception):
    pass


class Tui:
    def __init__(self, scr, b):
        self.scr, self.b = scr, b
        self.sel = 0
        self.top = 0
        self.msg = ('', 0)
        self.j = None
        self.subj = {}
        curses.curs_set(0)
        curses.use_default_colors()
        for i, c in enumerate((curses.COLOR_RED, curses.COLOR_GREEN,
                               curses.COLOR_YELLOW, curses.COLOR_CYAN), 1):
            curses.init_pair(i, c, -1)

    # -- low level ----------------------------------------------------
    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if 0 <= y < h and x < w - 1:
            try:
                self.scr.addnstr(y, x, text, w - x - 1, attr)
            except curses.error:
                pass

    def say(self, text, level=0):
        """Message line; level 1 = error."""
        self.msg = (text, level)

    def key(self):
        while True:
            try:
                k = self.scr.get_wch()
            except KeyboardInterrupt:
                continue
            if k != curses.KEY_RESIZE:
                return k
            self.draw()

    def ask_key(self, text, keys):
        h, w = self.scr.getmaxyx()
        self.scr.move(h - 1, 0)
        self.scr.clrtoeol()
        self.put(h - 1, 0, text, curses.A_BOLD)
        self.scr.refresh()
        k = self.key()
        return k.lower() if isinstance(k, str) and k.lower() in keys else None

    def prompt(self, label, default=''):
        """Single line input; None when cancelled with Esc."""
        buf = list(default)
        curses.curs_set(1)
        try:
            while True:
                h, w = self.scr.getmaxyx()
                text = label + ''.join(buf)
                self.scr.move(h - 1, 0)
                self.scr.clrtoeol()
                self.put(h - 1, 0, text[-(w - 2):], curses.A_BOLD)
                self.scr.move(h - 1, min(len(text), w - 2))
                self.scr.refresh()
                k = self.key()
                if k in ('\n', '\r', curses.KEY_ENTER):
                    return ''.join(buf)
                if k == '\x1b':
                    return None
                if k in (curses.KEY_BACKSPACE, '\x7f', '\b'):
                    if buf:
                        buf.pop()
                elif k == '\x15':
                    buf = []
                elif isinstance(k, str) and k.isprintable():
                    buf.append(k)
        finally:
            curses.curs_set(0)

    def pager(self, title, lines):
        pos = 0
        while True:
            h, w = self.scr.getmaxyx()
            page = h - 2
            pos = max(0, min(pos, len(lines) - page))
            self.scr.erase()
            self.put(0, 0, ' %s ' % title, curses.A_REVERSE)
            for i, l in enumerate(lines[pos:pos + page]):
                self.put(1 + i, 0, l.expandtabs(8))
            self.put(h - 1, 0, ' q: close   Up/Down/PgUp/PgDn/g/G: scroll ',
                     curses.A_DIM)
            self.scr.refresh()
            k = self.key()
            if k in ('q', '\x1b', '\n'):
                return
            pos += {curses.KEY_DOWN: 1, 'j': 1, curses.KEY_UP: -1, 'k': -1,
                    curses.KEY_NPAGE: page, ' ': page,
                    curses.KEY_PPAGE: -page, 'g': -len(lines),
                    'G': len(lines)}.get(k, 0)

    def menu(self, title, items):
        """Choose one of `items`; returns the index or None."""
        i = 0
        while True:
            h, w = self.scr.getmaxyx()
            self.scr.erase()
            self.put(0, 0, ' %s ' % title, curses.A_REVERSE)
            for n, t in enumerate(items[max(0, i - h + 4):][:h - 2]):
                n += max(0, i - h + 4)
                self.put(1 + n - max(0, i - h + 4), 1, t,
                         curses.A_REVERSE if n == i else 0)
            self.put(h - 1, 0, ' Enter: choose   Esc/q: back ', curses.A_DIM)
            self.scr.refresh()
            k = self.key()
            if k in ('q', '\x1b'):
                return None
            if k in ('\n', '\r', curses.KEY_ENTER) and items:
                return i
            if k in (curses.KEY_DOWN, 'j'):
                i = min(i + 1, len(items) - 1)
            elif k in (curses.KEY_UP, 'k'):
                i = max(i - 1, 0)

    def browse(self, start):
        """Pick a file; returns its path or None.  Up/Down/Enter, Left or
        Backspace = parent, '.' toggles hidden files, '/' types a path."""
        d = os.path.abspath(start)
        hidden = False
        i = 0
        while True:
            try:
                names = os.listdir(d)
            except OSError as e:
                self.say(str(e), 1)
                d, names = os.path.dirname(d), []
                continue
            if not hidden:
                names = [n for n in names if not n.startswith('.')]
            ents = ['..'] + sorted(
                names, key=lambda n: (not os.path.isdir(os.path.join(d, n)),
                                      n.lower()))
            i = max(0, min(i, len(ents) - 1))
            h, w = self.scr.getmaxyx()
            page = h - 2
            top = max(0, i - page + 1)
            self.scr.erase()
            self.put(0, 0, ' %s ' % d, curses.A_REVERSE)
            self.scr.chgat(0, 0, w, curses.A_REVERSE)
            for r, n in enumerate(ents[top:top + page]):
                isd = os.path.isdir(os.path.join(d, n))
                self.put(1 + r, 1, n + ('/' if isd and n != '..' else ''),
                         (curses.A_REVERSE if top + r == i else 0) |
                         (curses.color_pair(4) if isd else 0))
            self.put(h - 1, 0, ' Enter: open/choose  Left: parent  .: hidden'
                     '  /: type path  Esc: cancel ', curses.A_DIM)
            self.scr.refresh()
            k = self.key()
            if k in ('q', '\x1b'):
                return None
            if k in (curses.KEY_DOWN, 'j'):
                i += 1
            elif k in (curses.KEY_UP, 'k'):
                i -= 1
            elif k == curses.KEY_NPAGE:
                i += page
            elif k == curses.KEY_PPAGE:
                i -= page
            elif k == '.':
                hidden = not hidden
            elif k == '/':
                t = self.prompt('Path: ', d + os.sep)
                if t:
                    return os.path.expanduser(t)
            elif k in (curses.KEY_LEFT, curses.KEY_BACKSPACE, '\x7f', 'h'):
                d, i = os.path.dirname(d), 0
            elif k in ('\n', '\r', curses.KEY_ENTER, curses.KEY_RIGHT, 'l'):
                full = os.path.normpath(os.path.join(d, ents[i]))
                if os.path.isdir(full):
                    d, i = full, 0
                elif k not in (curses.KEY_RIGHT, 'l'):
                    return full

    def suspended(self, fn):
        """Run fn on the plain terminal (editor, test command)."""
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
        done = any('is the first bad commit' in l or 'first bad commit:' in l
                   for l in out)
        if len(out) > 2 and (done or not ok or show_all):
            self.pager('Result' if ok else 'Error', out)
        if out:
            self.say(out[-1] if ok else out[0], 0 if ok else 1)
        return ok

    # -- data -----------------------------------------------------------
    def load(self):
        try:
            self.j = self.b.sync()
        except Error as e:
            self.j = None
            self.say(str(e).splitlines()[0], 1)
        j = self.j
        if j:
            revs = [s.rev for s in j.steps]
            cur = self.b.current_rev()
            if cur:
                revs.append(cur)
            self.subj = gitx.subjects(revs) if revs else {}
            self.sel = max(0, min(self.sel, len(j.steps) - 1))

    def step_lines(self, n):
        j = self.j
        s = j.steps[n - 1]
        lines = ['Step    : %d%s' % (n, '  (undone)' if n > j.applied else ''),
                 'Answer  : %s (%s)' % (label_of(j.meta['mode'], s.role),
                                        s.term),
                 'Commit  : %s' % s.rev,
                 '          %s' % self.subj.get(s.rev, ''),
                 'Time    : %s' % fmt_time(s.info.get('ts'))]
        if 'exit' in s.info:
            lines.append('Exit    : %s' % s.info['exit'])
        for k, sha in sorted(s.files.items()):
            lines.append('File    : %s' % k)
        if s.note:
            lines.append('Note    :')
            lines += ['  ' + l for l in s.note.splitlines()]
        return lines

    # -- drawing --------------------------------------------------------
    def draw(self):
        scr, b, j = self.scr, self.b, self.j
        scr.erase()
        h, w = scr.getmaxyx()
        if h < 10 or w < 40:
            self.put(0, 0, 'terminal too small')
            scr.refresh()
            return
        if not j:
            self.draw_idle(h, w)
            return
        m = j.meta
        new, old = m['terms']
        self.put(0, 0, ' git bst  %s ' % (m['desc'] or '(no description)'),
                 curses.A_REVERSE)
        scr.chgat(0, 0, w, curses.A_REVERSE)
        yes, no = (old, new) if m['mode'] == 'fix' else (new, old)
        self.put(1, 1, 'Mode: find-%s   yes = %s, no = %s' % (
            m['mode'], yes, no))
        left = b.range_left(j)
        if b.finished():
            self.put(2, 1, 'Finished: see the log for the first '
                     '%s commit' % new, curses.color_pair(2) | curses.A_BOLD)
        else:
            cur = b.current_rev() or ''
            self.put(2, 1, 'Now: %s %s' % (cur[:12], self.subj.get(cur, '')),
                     curses.A_BOLD)
        info = '%d answered' % j.applied
        if j.applied < len(j.steps):
            info += ', %d undone' % (len(j.steps) - j.applied)
        if left:
            info += ', ~%s revisions / ~%s steps left' % left
        self.put(3, 1, info)
        # step list
        dh = min(9, max(5, h // 3))
        lh = h - 5 - dh - 3
        self.put(4, 0, ' #   ans   commit        N A  subject',
                 curses.A_UNDERLINE)
        n = len(j.steps)
        if self.sel < self.top:
            self.top = self.sel
        if self.sel >= self.top + lh:
            self.top = self.sel - lh + 1
        for row in range(lh):
            i = self.top + row
            if i >= n:
                break
            s = j.steps[i]
            ans = label_of(m['mode'], s.role)
            attr = {'yes': curses.color_pair(1), 'no': curses.color_pair(2),
                    'skip': curses.color_pair(3)}[ans]
            if i >= j.applied:
                attr = curses.A_DIM
            line = '%s%3d  %-4s  %s  %s %s  %s' % (
                'x' if i >= j.applied else ' ', i + 1, ans, s.rev[:12],
                'N' if s.note else '-',
                'A' if any(k.startswith('artifacts/') for k in s.files)
                else '-', self.subj.get(s.rev, ''))
            if i == self.sel:
                attr |= curses.A_REVERSE
                self.put(5 + row, 0, ' ' * (w - 1), curses.A_REVERSE)
            self.put(5 + row, 0, line, attr)
        if not n:
            self.put(5, 2, '(no answers yet)', curses.A_DIM)
        # detail pane
        y = 5 + lh
        self.put(y, 0, '-' * (w - 1), curses.A_DIM)
        if n:
            for k, l in enumerate(self.step_lines(self.sel + 1)[:dh]):
                self.put(y + 1 + k, 1, l)
        self.footer(h, w)

    def draw_idle(self, h, w):
        self.put(0, 0, ' git bst  no bisect in progress ', curses.A_REVERSE)
        self.scr.chgat(0, 0, w, curses.A_REVERSE)
        self.put(2, 2, 'n   start a new bisection')
        self.put(3, 2, 'L   saved/stacked sessions')
        self.put(4, 2, '?   help        q   quit')
        self.footer(h, w)

    def footer(self, h, w):
        text, lvl = self.msg
        if text:
            self.put(h - 2, 0, text, curses.color_pair(1) if lvl
                     else curses.color_pair(4))
        if self.j:
            keys = ' y/n/s answer  u undo  r redo  e amend  m note  a files' \
                   '  A run  S save  L sessions  ? help  q quit'
        else:
            keys = ' n new  L sessions  ? help  q quit'
        self.put(h - 1, 0, keys, curses.A_DIM)
        self.scr.refresh()

    # -- actions --------------------------------------------------------
    def answer(self, word, note):
        if note:
            note = self.prompt('Note: ')
            if note is None:
                return
        self.do(self.b.answer, word, note=note or None)

    def amend(self):
        n = self.sel + 1
        k = self.ask_key('Amend step %d to [y]es [n]o [s]kip?' % n, 'yns')
        if k:
            self.do(self.b.amend, n, {'y': 'yes', 'n': 'no', 's': 'skip'}[k])

    def note(self):
        n = self.sel + 1
        t = self.prompt('Note for step %d: ' % n,
                        self.j.steps[n - 1].note.replace('\n', ' '))
        if t is not None:
            self.do(self.b.set_note, n, t)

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
        n = self.sel + 1
        have = bool(j.steps) and n <= j.applied
        s = j.steps[n - 1] if have else None
        names = sorted(k for k in s.files
                       if k.startswith('artifacts/') or k == 'run.log') \
            if have else []
        pats = gitx.config_all('bst.artifact') + j.meta.get('artifacts', [])
        head = ['+ capture a file at every answer' +
                (' (now: %s)' % ', '.join(pats) if pats else '')]
        if have:
            head.append('+ add a file to step %d' % n)
        i = self.menu('Files' + (' of step %d' % n if have else ''),
                      head + names)
        if i is None:
            return
        if i == 0:
            self.pattern()
            return
        if have and i == 1:
            path = self.browse(self.b.top)
            if path:
                self.do(lambda: print('added', self.b.add_artifact(n, path)))
            return
        k = names[i - len(head)]
        a = self.ask_key('[v]iew  [d]iff with previous  [e]dit  [r]estore  '
                         're[m]ove?', 'vder' + 'm')
        if a == 'e' and k.startswith('artifacts/'):
            self.suspended(lambda: self.edit(n, k))
        elif a == 'm' and k.startswith('artifacts/'):
            self.do(self.b.rm_artifact, n, k)
        elif a == 'v':
            self.pager(k, self.blob(s.files[k]).splitlines())
        elif a == 'd':
            prev = [t for t in self.j.steps[:n - 1] if k in t.files]
            if not prev:
                self.say('no earlier step has %s' % k, 1)
            elif prev[-1].files[k] == s.files[k]:
                self.say('unchanged since the previous step')
            else:
                p = gitx.run('diff', prev[-1].files[k], s.files[k],
                             check=False)
                self.pager('%s: previous -> step %d' % (k, n),
                           p.stdout.splitlines())
        elif a == 'r' and k.startswith('artifacts/'):
            self.do(lambda: print('restored', self.b.write_artifact(
                k, s.files[k])))

    def edit(self, n, k):
        try:
            if not self.b.edit_artifact(n, k):
                self.say('unchanged')
        except Error as e:
            self.say(str(e).splitlines()[0], 1)

    @staticmethod
    def blob(sha):
        return gitx.run('cat-file', 'blob', sha, binary=True).stdout.decode(
            errors='replace')

    def view(self):
        j, new = self.j, self.j.meta['terms'][0]
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + new)
        goods = [v for k, v in r.items()
                 if k.startswith('refs/bisect/%s-' % j.meta['terms'][1])]
        if not bad:
            self.say('no bad revision yet', 1)
            return
        p = gitx.run('log', '--oneline', '--decorate=no', bad, '--not',
                     *goods, check=False)
        self.pager('Commits still in range', p.stdout.splitlines())

    def autorun(self):
        cmd = self.prompt('Test command: ', self.j.meta.get('run') or '')
        if not cmd:
            return
        t = self.prompt('Timeout in seconds (empty: none): ')
        if t is None or (t and not t.isdigit()):
            return

        def go():
            try:
                self.b.run_test(cmd,
                                int(t) if t else None)
            except Error as e:
                print('bst: %s' % e)
            except KeyboardInterrupt:
                print('\nbst: interrupted')
            input('\n[Enter] to return to git bst ')
        self.suspended(go)

    def reset(self):
        if self.ask_key('End the session? Answers are lost unless saved '
                        '[y/N]', 'yn') == 'y':
            self.do(self.b.reset)

    def save(self):
        name = self.prompt('Save as (empty: automatic): ')
        if name is not None:
            self.do(self.b.save, name or None)

    def sessions(self):
        items, keys = [], []
        for title, prefix in (('stack', STACK), ('saved', SESS)):
            for name, j in self.b.sessions(prefix):
                items.append('%-6s %-8s %3d steps  %-10s %s' % (
                    title, name, j.applied, j.meta['mode'], j.meta['desc']))
                keys.append((prefix, name))
        if not items:
            self.say('no saved or stacked sessions', 1)
            return
        i = self.menu('Sessions (Enter: restore)', items)
        if i is None:
            return
        prefix, name = keys[i]
        k = self.ask_key('[r]estore  [d]rop?', 'rd')
        if k == 'd':
            self.do(lambda: gitx.update_refs({prefix + name: None}))
        elif k == 'r':
            if self.b.running():
                if self.ask_key('Stack the current session first? [y/N]',
                                'yn') != 'y':
                    return
                if not self.do(self.b.save, prefix=STACK):
                    return
            self.do(self.b.restore, name, drop=prefix == STACK,
                    prefix=prefix)

    def new(self):
        mode = self.ask_key('Find a [r]egression or a [f]ix?', 'rf')
        if not mode:
            return
        fix = mode == 'f'
        bad = self.prompt('%s revision (empty: choose later): ' %
                          ('Fixed' if fix else 'Bad'))
        if bad is None:
            return
        good = ''
        if bad:
            good = self.prompt('%s revisions (space separated): ' %
                               ('Broken' if fix else 'Good'))
            if good is None:
                return
        desc = self.prompt('Description: ')
        run = desc is not None and self.prompt('Test command (optional): ')
        paths = run is not None and desc is not None and \
            self.prompt('Paths (optional): ')
        if desc is None or run is None or paths is None:
            return
        fp = self.ask_key('Follow first parents only? [y/N]', 'yn') == 'y'
        self.do(self.b.start, 'fix' if fix else 'regression',
                shlex.split(bad) + shlex.split(good), shlex.split(paths),
                desc, run, [], fp, False, None)
        self.sel = 0

    def push(self):
        self.do(self.b.push)

    def pop(self):
        if self.ask_key('Drop the current session and restore the stacked '
                        'one? [y/N]', 'yn') == 'y':
            self.do(self.b.pop, force=True)

    # -- main loop --------------------------------------------------------
    def loop(self):
        while True:
            self.load()
            self.draw()
            k = self.key()
            self.msg = ('', 0)
            j = self.j
            if k == 'q':
                return
            if k == '?':
                self.pager('git bst keys', HELP.splitlines())
            elif k == 'L':
                self.sessions()
            elif not j:
                if k == 'n':
                    self.new()
                elif k == 'p':
                    self.pop()
            elif k in ('y', 'n', 's', 'Y', 'N', 'S'):
                self.answer({'y': 'yes', 'n': 'no', 's': 'skip'}[k.lower()],
                            k.isupper())
                self.sel = 10 ** 6
            elif k == 'u':
                self.do(self.b.undo)
                self.sel = 10 ** 6
            elif k == 'r':
                self.do(self.b.redo)
                self.sel = 10 ** 6
            elif k == 'e':
                if j.steps:
                    self.amend()
            elif k == 'm':
                if j.steps:
                    self.note()
            elif k == 'a':
                self.files()
            elif k in ('\n', '\r', curses.KEY_ENTER):
                if j.steps:
                    self.pager('Step %d' % (self.sel + 1),
                               self.step_lines(self.sel + 1))
            elif k in (curses.KEY_DOWN, 'j'):
                self.sel += 1
            elif k in (curses.KEY_UP, 'k'):
                self.sel -= 1
            elif k == 'A':
                self.autorun()
            elif k == 'v':
                self.view()
            elif k == 'S':
                self.save()
            elif k == 'P':
                self.push()
            elif k == 'p':
                self.pop()
            elif k == 'x':
                self.reset()


def main(b=None):
    b = b or Bst()

    def go(scr):
        Tui(scr, b).loop()
    os.environ.setdefault('ESCDELAY', '25')
    curses.wrapper(go)
