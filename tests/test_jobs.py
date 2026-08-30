from __future__ import annotations

import json
import os
import threading
import unittest
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tenantview.jobs import JobError, job_path, load_cron_table, submit_job, tick_cron, wait_job
from tenantview.server import make_server


class JobPathTests(unittest.TestCase):
    def test_rejects_escape(self) -> None:
        with self.assertRaises(JobError):
            job_path("1886", "../1699")

    def test_cron_table_is_allowlist_not_profile_scan(self) -> None:
        table = load_cron_table()
        self.assertIsInstance(table, list)
        fired = tick_cron(table=[], force=True, wait=True)
        self.assertEqual(fired, [])

    def test_cron_same_minute_does_not_double_fire(self) -> None:
        now = datetime.now()
        table = [
            {
                "id": "unit-once",
                "uids": ["1886"],
                "hour": now.hour,
                "minute": now.minute,
                "timeout": 15,
                "argv": ["true"],
            }
        ]
        first = tick_cron(table=table, now=now, wait=True)
        second = tick_cron(table=table, now=now, wait=True)
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0].get("job") or first[0].get("error"))
        self.assertEqual(second, [])
        job = (first[0].get("job") or {}) if first else {}
        if job.get("id"):
            job_path("1886", str(job["id"])).unlink(missing_ok=True)


class JobHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = make_server("127.0.0.1", 0, default_engine="python", timeout=30)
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
            with urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_post_job_accepted(self) -> None:
        status, payload = self._json(
            "/v1/jobs",
            method="POST",
            body={
                "employeeId": "1886",
                "timeout": 20,
                "steps": [{"argv": ["true"]}],
            },
        )
        self.assertEqual(status, 202)
        job = payload["job"]
        self.assertTrue(str(job["id"]).startswith("j-"))
        self.assertIn("已受理", payload["events"][0]["note"])
        done = wait_job("1886", job["id"], timeout=20)
        self.assertEqual(done["status"], "done")
        job_path("1886", job["id"]).unlink(missing_ok=True)

    def test_other_user_cannot_get_job(self) -> None:
        job = submit_job("1886", timeout=15, steps=[{"argv": ["true"]}], wait=True, source="test")
        status, payload = self._json(f"/v1/jobs/{job['id']}", headers={"X-Employee-Id": "1699"})
        self.assertEqual(status, 404)
        self.assertIn("unknown job", payload["error"])
        job_path("1886", str(job["id"])).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
