# SPDX-License-Identifier: GPL-2.0-only
"""Fireworks simulation and rendering (no terminal needed)."""
import io
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..'))

from bst import effects  # noqa: E402


class T(unittest.TestCase):
    def test_show_stays_busy_then_ends(self):
        s = effects.Show(24, 80, random.Random(1))
        seen = 0
        for _ in range(300):
            seen += len(s.step())
        self.assertGreater(seen, 100)
        for _ in range(300):
            s.step(False)
        self.assertFalse(s.busy())

    def test_fireworks_restores_terminal(self):
        out = io.StringIO()
        cells = effects.text_cells(['hi', 'there'], 10, 20)
        effects.fireworks(cells, 10, 20, secs=.2, fps=1000, out=out,
                          rng=random.Random(2))
        v = out.getvalue()
        self.assertTrue(v.startswith('\x1b[?1049h'))
        self.assertTrue(v.endswith('\x1b[?25h\x1b[?1049l'))

    def test_text_cells_centered(self):
        c = effects.text_cells(['ab'], 5, 10)
        self.assertEqual(sorted(c), [(2, 4), (2, 5)])


if __name__ == '__main__':
    unittest.main()
