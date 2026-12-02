# SPDX-License-Identifier: GPL-2.0-only
"""Colour themes: palettes, parsing, detection (no terminal needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))

from bst import ui  # noqa: E402


def rgb(n):
    """sRGB of an xterm 256-colour index (16-255)."""
    if n >= 232:
        v = 8 + 10 * (n - 232)
        return v, v, v
    n -= 16
    lv = (0, 95, 135, 175, 215, 255)
    return lv[n // 36], lv[n // 6 % 6], lv[n % 6]


def lum(c):
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = map(f, c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class ThemeTest(unittest.TestCase):
    def test_entries(self):
        for name, pal in ui.THEMES.items():
            self.assertEqual(set(pal), set(ui.ENTRIES), name)
        self.assertEqual(set(ui.THEME_NAMES),
                         set(ui.THEMES) | {'auto'})

    def test_contrast(self):
        base = {'dark': (0, 0, 0), 'light': (255, 255, 255),
                'solarized': rgb(234)}
        for name, bg in base.items():
            for e, ((fg, b), _, _, _) in ui.THEMES[name].items():
                if fg < 16:
                    continue
                other = bg if b < 0 else rgb(b)
                self.assertGreaterEqual(contrast(rgb(fg), other), 3.0,
                                        '%s/%s' % (name, e))

    def test_spec(self):
        p = ui.parse_color_spec
        self.assertEqual(p('black cyan bold'), (0, 6, ui.B))
        self.assertEqual(p('brightred'), (9, -1, 0))
        self.assertEqual(p('208 default underline'), (208, -1, ui.U))
        self.assertEqual(p('bold'), (-1, -1, ui.B))
        for bad in ('', 'chartreuse', '1 2 3', '300', 'red blue green'):
            self.assertIsNone(p(bad), bad)

    def test_detect(self):
        self.assertEqual(ui.parse_colorfgbg('0;15'), 'light')
        self.assertEqual(ui.parse_colorfgbg('15;default;0'), 'dark')
        self.assertIsNone(ui.parse_colorfgbg('x'))
        self.assertIsNone(ui.parse_colorfgbg(None))
        self.assertEqual(ui.parse_osc11(
            b'\x1b]11;rgb:ffff/ffff/ffff\x1b\\'), 'light')
        self.assertEqual(ui.parse_osc11(b'\x1b]11;rgb:1c/1c/1c\x07'), 'dark')
        self.assertIsNone(ui.parse_osc11(b'junk'))

    def test_pick(self):
        pick = ui.pick_theme
        self.assertEqual(pick('solarized', {}, None), 'solarized')
        self.assertEqual(pick('auto', {'COLORFGBG': '0;15'}, None), 'light')
        self.assertEqual(pick('auto', {}, lambda: 'light'), 'light')
        self.assertEqual(pick('auto', {}, lambda: None), 'dark')
        self.assertEqual(pick('bogus', {}, None), 'dark')
        # COLORFGBG is cheaper and wins over the terminal query
        self.assertEqual(pick('auto', {'COLORFGBG': '15;0'},
                              lambda: 'light'), 'dark')

    def test_pref(self):
        self.assertEqual(ui.theme_pref({'BST_THEME': 'Light'}), 'light')
        self.assertEqual(ui.theme_pref({'BST_THEME': 'nope'}), 'auto')


if __name__ == '__main__':
    unittest.main()
