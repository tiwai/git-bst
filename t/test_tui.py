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
    def __init__(self, repo):
        self.repo = repo
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(repo.dir)
            os.environ.update(repo.env, TERM='xterm', LINES='30',
                              COLUMNS='100')
            os.execv(sys.executable, [sys.executable, BST])
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                    struct.pack('HHHH', 30, 100, 0, 0))
        self.buf = b''
        self.log = []
        self.start = None

    def read(self, secs=0.6):
        # Wait up to 10s for the first output, then until idle for secs.
        start = time.time()
        last = None
        while True:
            now = time.time()
            if last is None and now - start > 10:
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
                if len(self.start) < 2000:
                    self.start += data
                last = time.time()

    def send(self, keys, secs=0.6):
        self.buf = b''
        os.write(self.fd, keys.encode())
        self.read(secs)
        self.log.append((keys, self.buf))
        return self.buf.decode(errors='replace')

    def close(self):
        try:
            os.write(self.fd, b'q')
            self.read(0.3)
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
        self.t.read(1.0)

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
        t.send('n')
        t.send('r')
        t.send('%s\n' % r.c[20])
        t.send('%s\n' % r.c[1])
        t.send('tui test\n')
        t.send('\n')
        t.send('\n')
        t.send('n')                 # no first-parent
        self.assertIn('tui test', r.bst('status').stdout)
        mid = r.head()
        t.send('y')
        self.assertIn('1 answered', r.bst('status').stdout)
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

    def test_add_artifact(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        with open(os.path.join(r.dir, 'oops.txt'), 'w') as f:
            f.write('trace\n')
        t.send('q')
        self.t = t = Term(r)
        t.read(1.0)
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
        t.send('q')
        self.t = t = Term(r)
        t.read(1.0)
        t.send('y')
        t.send('S')                 # save, not skip
        t.send('\n')               # automatic name
        self.assertIn('saved', r.bst('list').stdout)
        self.assertIn('No bisect session', r.bst('status').stdout)

    def test_pattern_before_first_answer(self):
        r, t = self.r, self.t
        r.bst('start', r.c[20], r.c[1])
        with open(os.path.join(r.dir, '.config'), 'w') as f:
            f.write('CFG\n')
        t.send('q')
        self.t = t = Term(r)
        t.read(1.0)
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
        t.send('q')
        self.t = t = Term(r)
        t.read(1.0)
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
        t.send('q')
        self.t = t = Term(r)
        t.read(1.0)
        for _ in range(8):
            t.send('y' if r.has_bug() else 'n')
            if 'finished' in r.bst('status').stdout:
                break
        self.assertIn('finished', r.bst('status').stdout)
        t.send('q')                 # close the result pager
        t.send('x')
        t.send('y')
        self.assertIn('No bisect session', r.bst('status').stdout)


if __name__ == '__main__':
    unittest.main()
