from __future__ import annotations

import unittest

from tenantview.session import load_session, save_session, session_path


class SessionTests(unittest.TestCase):
    def test_roundtrip(self) -> None:
        path = session_path("1886", "unit-test")
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        save_session(path, messages)
        self.assertEqual(load_session(path), messages)
        path.unlink()

    def test_rejects_bad_id(self) -> None:
        with self.assertRaises(ValueError):
            session_path("1886", "../other")


if __name__ == "__main__":
    unittest.main()
