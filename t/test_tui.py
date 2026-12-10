# SPDX-License-Identifier: GPL-2.0-only
"""Drive the curses interface through a pseudo terminal."""
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time
import fcntl
import unittest

from test_bst import BST, Repo


class Term:
    def __init__(self, repo, cols=100, rows=30, env=None):
        self.repo = repo
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(repo.dir)
            os.environ.update(repo.env, TERM='xterm', LINES=str(rows),
                              COLUMNS=str(cols), BST_THEME='dark')
            os.environ.update(env or {})
            os.execv(sys.executable, [sys.executable, BST])
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                    struct.pack('HHHH', rows, cols, 0, 0))
        self.buf = b''
        self.log = []
        self.start = None

    def read(self, secs=0.25, first=10):
        # Wait up to `first` s for output, then until idle for secs.
        start = time.time()
        last = None
        while True:
            now = time.time()
            if last is None and now - start > first:
                break
            if last is not None and now - last > secs:
                break
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                self.buf += data
                if self.start is None:
                    self.start = b''
                if len(self.start) < 40000:
                    self.start += data
                last = time.time()

    def send(self, keys, secs=0.25):
        self.buf = b''
        os.write(self.fd, keys.encode())
        self.read(secs)
        self.log.append((keys, self.buf))
        return self.buf.decode(errors='replace')

    def close(self):
        try:
            os.write(self.fd, b'q')
            self.read(0.3, first=0.5)
        except OSError:
            pass
        try:
            os.kill(self.pid, 9)
        except OSError:
            pass
        os.waitpid(self.pid, 0)
        os.close(self.fd)


class TuiTest(unittest.TestCase):
    def setUp(self):
        self.r = Repo('regression')
        self.t = Term(self.r)
        self.t.read(0.4)

    def tearDown(self):
        res = self._outcome.result
        if any(t is self for t, _ in res.failures + res.errors):
            print('--- startup %r' % self.t.start, file=sys.stderr)
            for keys, out in self.t.log[-8:]:
                print('--- sent %r\n%r' % (keys, out[-600:]),
                      file=sys.stderr)
        self.t.close()

    def test_start_answer_undo(self):
        r, t = self.r, self.t
        self.assertIn('Start a new bisection',
                      t.start.decode(errors='replace'))
        t.send('\t')                # the form opens by itself: to "Bad"
        t.send('%s\n' % r.c[20])
        t.send('%s\n' % r.c[1])
        s = t.send('tui test')
        self.assertIn('--desc', s)              # live preview
        t.send('\n')               # description -> test command
        t.send('\n')               # -> paths
        t.send('\n')               # -> files to save
        s = t.send('.config\n')    # -> first-parent check
        self.assertIn('--artifact', s)
        t.send('\n')               # -> buttons
        t.send('\n')               # [ Start ]
        self.assertIn('tui test', r.bst('status').stdout)
        mid = r.head()
        with open(os.path.join(r.dir, '.config'), 'w') as f:
            f.write('CFG\n')
        t.send('y')
        self.assertIn('1 answered', r.bst('status').stdout)
        self.assertEqual(r.bst('artifact', 'cat', '1', '.config').stdout,
                         'CFG\n')
        self.assertNotEqual(mid, r.head())
        t.send('u')
        self.assertIn('0 answered', r.bst('status').stdout)
        self.assertEqual(mid, r.head())
        t.send('r')
        self.assertIn('1 answered', r.bst('status').stdout)
        t.send('n')
        t.send('m')                 # note for the answered step
        t.send('slow boot\n')
        self.assertIn('slow boot', r.bst('log').stdout)
        s = t.send('?')
        self.assertIn('undo the last answer', s)

    def screen(self, cols):
        """Restart the TUI at a given width; text drawn at start-up."""
        self.t.close()
        self.t = Term(self.r, cols=cols)
        self.t.read(0.4)
        return self.t.start.decode(errors='replace')

    def test_layouts(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes')
        r.bst('undo')
        s = self.screen(120)                    # two panes
        for w in ('Steps & redo history', 'START', 'redo buffer', 'NOW'):
            self.assertIn(w, s)
        s = self.screen(100)                    # stacked
        for w in ('STEP', '1 Summary', 'redo buffer', 'TESTING'):
            self.assertIn(w, s)
        self.assertNotIn('Steps & redo history', s)
        s = self.t.send('2')                    # diff tab
        self.assertIn('diff --git', s)
        s = self.screen(70)                     # compact: no tab bar
        self.assertIn('STEP', s)
        self.assertNotIn('1 Summary', s)

    def test_commit_list(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes')
        s = self.screen(120)
        s = self.t.send('5')                    # commits tab
        self.assertIn('Commits', s)
        self.assertIn(r.head()[:9], s)
        s = self.t.send('c')                    # browser
        self.assertIn('Commits around', s)
        s = self.t.send('\n')                   # show one commit
        self.assertIn('Author', s)
        self.t.send('q')
        s = self.t.send('q')
        self.assertNotIn('Commits around', s)

    def test_pick(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        self.assertIn(r.c[5][:12], r.bst('pick', r.c[5]).stdout)
        self.assertEqual(r.head(), r.c[5])
        self.assertEqual(r.bst('pick', 'nonsense', check=False).returncode, 1)
        r.bst('yes')
        self.assertIn('1 answered', r.bst('status').stdout)

    def test_autorun_live(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('A')
        t.send('\x15test ! -e bug; echo step-done\n')   # command
        s = t.send('\n', 3)                    # no timeout: runs
        self.assertIn('step-done', s)
        for _ in range(20):
            if 'finished' in r.bst('status').stdout:
                break
            t.read(0.5)
        self.assertIn('finished', r.bst('status').stdout)
        t.send('q')                             # close the result popup
        self.assertIn(r.culprit, r.git('bisect', 'log'))

    def themed(self, **env):
        self.t.close()
        self.t = Term(self.r, env=env)
        self.t.read(0.4)
        return self.t.start

    def test_themes(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        env = {'TERM': 'xterm-256color'}
        s = self.themed(BST_THEME='dark', **env)
        self.assertIn(b'48;5;24m', s)           # dark title bar
        s = self.themed(BST_THEME='light', **env)
        self.assertIn(b'48;5;25m', s)
        self.assertNotIn(b'48;5;24m', s)
        s = self.themed(BST_THEME='mono', **env)
        self.assertNotIn(b'48;5;', s)
        r.git('config', 'bst.color.sel', 'no such color')
        s = self.themed(BST_THEME='dark', **env)
        self.assertIn(b'bad bst.color', s)

    def test_theme_key(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        cfg = os.path.join(r.dir, '.git', 'global-config')
        r.env['GIT_CONFIG_GLOBAL'] = cfg
        self.themed(BST_THEME='', GIT_CONFIG_GLOBAL=cfg, TERM='xterm')
        self.t.send('T')                        # auto -> dark
        self.t.send('T')                        # -> light
        self.assertEqual(r.git('config', '--file', cfg, 'bst.theme').strip(),
                         'light')
        self.assertIn('theme: light', self.t.log[-1][1].decode(
            errors='replace'))

    def test_add_artifact(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        with open(os.path.join(r.dir, 'oops.txt'), 'w') as f:
            f.write('trace\n')
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('y')
        t.send('a')                 # menu: second entry adds a file
        t.send('\x1bOB')
        t.send('\n')
        t.send('/')                 # in the browser: type a path
        t.send('\x15oops.txt\n')
        self.assertEqual(r.bst('artifact', 'cat', '1', 'oops.txt').stdout,
                         'trace\n')

    def test_save_key(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('y')
        t.send('S')                 # save, not skip
        t.send('\n')               # automatic name
        self.assertIn('saved', r.bst('list').stdout)
        self.assertIn('No bisect session', r.bst('status').stdout)

    def test_save_bad_name_dialog(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('y')
        t.send('S')
        s = t.send('a b\n')
        self.assertIn('Error', s)
        self.assertIn('invalid session name', s)
        t.send('\n')              # close the dialog
        self.assertNotIn('a b', r.bst('list').stdout)

    def test_pattern_before_first_answer(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        with open(os.path.join(r.dir, '.config'), 'w') as f:
            f.write('CFG\n')
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('a')                 # no steps yet: capture pattern only
        t.send('\n')
        t.send('/')
        t.send('\x15.config\n')
        t.send('y')
        self.assertEqual(r.bst('artifact', 'cat', '1', '.config').stdout,
                         'CFG\n')

    def test_browse_artifact(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        os.mkdir(os.path.join(r.dir, 'sub'))
        with open(os.path.join(r.dir, 'sub', 'a.txt'), 'w') as f:
            f.write('deep\n')
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        t.send('y')
        t.send('a')
        t.send('\x1bOB')
        t.send('\n')               # add a file: the browser opens
        t.send('\x1bOB')           # entries: .., sub/, f: down to sub/
        t.send('\n')               # enter it
        t.send('\x1bOB')           # down to a.txt
        t.send('\n')               # choose it
        self.assertEqual(r.bst('artifact', 'cat', '1', 'sub/a.txt').stdout,
                         'deep\n')

    def test_finish_and_reset(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        for _ in range(8):
            t.send('y' if r.has_bug() else 'n')
            if 'finished' in r.bst('status').stdout:
                break
        self.assertIn('finished', r.bst('status').stdout)
        t.send('q')                 # close the result pager
        t.send('x')
        t.send('y')
        self.assertIn('No bisect session', r.bst('status').stdout)

    def test_finish_hook_screen(self):
        r, t = self.r, self.t
        out = r.dir + '.screen'
        r.git('config', 'bst.hook.finished', 'cp "$BST_SCREEN" ' + out)
        r.bst('start', r.c[20], r.c[1])
        t.close()
        self.t = t = Term(r)
        t.read(0.4)
        for _ in range(8):
            t.send('y' if r.has_bug() else 'n')
            if 'finished' in r.bst('status').stdout:
                break
        with open(out) as f:
            scr = f.read()
        os.unlink(out)
        self.assertEqual(len(scr.split('\n')), 30)
        self.assertIn('\x1b[', scr)
        self.assertIn('finished', scr)
        t.send('q')


if __name__ == '__main__':
    unittest.main()
