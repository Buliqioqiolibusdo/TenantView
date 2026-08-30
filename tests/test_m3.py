from __future__ import annotations

import unittest

from tenantview.m3 import _pct


class PctTests(unittest.TestCase):
    def test_p50_odd(self) -> None:
        self.assertEqual(_pct([1, 2, 3], 50), 2)


if __name__ == "__main__":
    unittest.main()
