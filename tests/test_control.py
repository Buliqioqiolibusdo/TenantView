from __future__ import annotations

import json
import os
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tenantview.control import ChatError, bind_employee
from tenantview.server import guard_public_bind, make_server


class BindTests(unittest.TestCase):
    def test_header_wins(self) -> None:
        uid, source = bind_employee(header_id="1886", body_id="1699")
        self.assertEqual(uid, "1886")
        self.assertEqual(source, "header")

    def test_body_fallback(self) -> None:
        uid, source = bind_employee(header_id=None, body_id="1886")
        self.assertEqual((uid, source), ("1886", "body"))

    def test_missing(self) -> None:
        with self.assertRaises(ChatError) as ctx:
            bind_employee(header_id="", body_id=None)
        self.assertEqual(ctx.exception.status, 400)


class PublicBindTests(unittest.TestCase):
    def test_loopback_without_token(self) -> None:
        os.environ.pop("TENANTVIEW_SERVE_TOKEN", None)
        os.environ.pop("FSAGENT_SERVE_TOKEN", None)
        guard_public_bind("127.0.0.1")

    def test_public_requires_token(self) -> None:
        os.environ.pop("TENANTVIEW_SERVE_TOKEN", None)
        os.environ.pop("FSAGENT_SERVE_TOKEN", None)
        with self.assertRaises(SystemExit):
            guard_public_bind("0.0.0.0")
        os.environ["TENANTVIEW_SERVE_TOKEN"] = "test-token"
        try:
            guard_public_bind("0.0.0.0")
        finally:
            os.environ.pop("TENANTVIEW_SERVE_TOKEN", None)

    def test_fsagent_token_still_accepted(self) -> None:
        os.environ.pop("TENANTVIEW_SERVE_TOKEN", None)
        os.environ["FSAGENT_SERVE_TOKEN"] = "legacy-token"
        try:
            guard_public_bind("0.0.0.0")
        finally:
            os.environ.pop("FSAGENT_SERVE_TOKEN", None)


class ServeHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = make_server("127.0.0.1", 0, default_engine="python", timeout=10)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://{cls.httpd.server_address[0]}:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def _json(self, path: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health(self) -> None:
        status, payload = self._json("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("version", payload)

    def test_missing_employee(self) -> None:
        status, payload = self._json("/v1/chat", method="POST", body={"message": "hi"})
        self.assertEqual(status, 400)
        self.assertIn("employeeId", payload["error"])

    def test_unknown_employee(self) -> None:
        status, payload = self._json(
            "/v1/chat",
            method="POST",
            body={"employeeId": "no-such-user", "message": "hi", "engine": "python"},
        )
        self.assertEqual(status, 404)

    def test_python_chat_without_gateway_is_502(self) -> None:
        for key in (
            "TENANTVIEW_BASE_URL",
            "TENANTVIEW_API_KEY",
            "FSAGENT_BASE_URL",
            "FSAGENT_API_KEY",
        ):
            os.environ.pop(key, None)
        status, payload = self._json(
            "/v1/chat",
            method="POST",
            body={"employeeId": "1886", "message": "hi", "engine": "python"},
        )
        self.assertEqual(status, 502)
        self.assertIn("missing TENANTVIEW_BASE_URL", payload.get("error", ""))


if __name__ == "__main__":
    unittest.main()
