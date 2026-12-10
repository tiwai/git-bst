# SPDX-License-Identifier: GPL-2.0-only
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from bst.ui import cells, clip, wrap

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAVE_MSGFMT = shutil.which('msgfmt') is not None


def tr(env, msg):
    code = 'from bst.i18n import _; print(_(%r))' % msg
    e = dict(os.environ, **env)
    return subprocess.run([sys.executable, '-c', code], capture_output=True,
                          text=True, env=e, cwd=TOP, check=True).stdout.strip()


class I18n(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='bst-i18n-')
        self.addCleanup(shutil.rmtree, self.d)

    def catalog(self):
        d = os.path.join(self.d, 'ja', 'LC_MESSAGES')
        os.makedirs(d)
        subprocess.run(['msgfmt', '-o', os.path.join(d, 'git-bst.mo'),
                        os.path.join(TOP, 'po', 'ja.po')], check=True)

    MSG = 'No bisect session in progress.'

    def test_fallback_english(self):
        env = {'LANGUAGE': 'ja', 'BST_LOCALEDIR': self.d}
        self.assertEqual(tr(env, self.MSG), self.MSG)

    @unittest.skipUnless(HAVE_MSGFMT, 'msgfmt not available')
    def test_translated(self):
        self.catalog()
        env = {'LANGUAGE': 'ja', 'BST_LOCALEDIR': self.d}
        self.assertNotEqual(tr(env, self.MSG), self.MSG)
        env['LANGUAGE'] = 'C'
        self.assertEqual(tr(env, self.MSG), self.MSG)

    @unittest.skipUnless(HAVE_MSGFMT, 'msgfmt not available')
    def test_catalogs_valid(self):
        po = os.path.join(TOP, 'po')
        for f in sorted(os.listdir(po)):
            if f.endswith('.po'):
                subprocess.run(['msgfmt', '-c', '--check-format', '-o',
                                os.devnull, os.path.join(po, f)], check=True)

    @unittest.skipUnless(HAVE_MSGFMT, 'msgfmt not available')
    def test_start_hint_fits(self):
        # the hint line of the start dialog is clipped to 74 cells
        import gettext
        msg = (' Tab/Up/Down move  Space toggle  F2 pick  '
               'Enter next/start  Esc cancel')
        po = os.path.join(TOP, 'po')
        for f in sorted(os.listdir(po)):
            if not f.endswith('.po'):
                continue
            mo = os.path.join(self.d, f[:-3] + '.mo')
            subprocess.run(['msgfmt', '-o', mo, os.path.join(po, f)],
                           check=True)
            with open(mo, 'rb') as fp:
                t = gettext.GNUTranslations(fp)
            self.assertLessEqual(cells(t.gettext(msg)), 74, f)

    def test_width(self):
        self.assertEqual(cells('abc'), 3)
        self.assertEqual(cells('日本語'), 6)
        self.assertEqual(cells('é'), 1)
        self.assertEqual(clip('日本語', 5), '日本')
        self.assertEqual(clip('abc', 10), 'abc')

    def test_wrap(self):
        self.assertEqual(wrap('aaa bbb ccc', 8, '  '), ['aaa bbb', '  ccc'])
        self.assertEqual(wrap('', 10), [''])
        self.assertEqual(wrap('x' * 25, 10), ['x' * 10, 'x' * 10, 'x' * 5])
        text = '使えるのは英数字、のみです (空白やスラッシュは不可)'
        lines = wrap(text, 20, '  ')
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(cells(l) <= 20 for l in lines))
        self.assertEqual(''.join(l.strip() for l in lines).replace(' ', ''),
                         text.replace(' ', ''))


if __name__ == '__main__':
    unittest.main()
