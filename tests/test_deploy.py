"""Static checks that the production image still has a buildable runtime stage."""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "deploy" / "Dockerfile"
COMPOSE = ROOT / "deploy" / "compose.yml"
ENTRYPOINT = ROOT / "deploy" / "entrypoint.sh"


def _runtime_stage(text: str) -> str:
    match = re.search(r"FROM \S+ AS runtime\n(.*?)(?:\nFROM |\Z)", text, re.S)
    if not match:
        raise AssertionError("runtime stage not found in Dockerfile")
    return match.group(1)


class DeployLayoutTests(unittest.TestCase):
    def test_runtime_copy_sources_exist(self) -> None:
        body = _runtime_stage(DOCKERFILE.read_text(encoding="utf-8"))
        copies = re.findall(r"^COPY (\S+) ", body, re.M)
        self.assertIn("tenantview", copies)
        self.assertIn("fsagent", copies)
        self.assertIn("pyproject.toml", copies)
        self.assertIn("deploy/entrypoint.sh", copies)
        for src in copies:
            path = ROOT / src
            self.assertTrue(path.exists(), f"Dockerfile COPY source missing: {src}")

    def test_fsagent_is_importable_shim(self) -> None:
        init = ast.parse((ROOT / "fsagent" / "__init__.py").read_text(encoding="utf-8"))
        main = ast.parse((ROOT / "fsagent" / "__main__.py").read_text(encoding="utf-8"))
        self.assertTrue(any(isinstance(n, ast.ImportFrom) and n.module == "tenantview" for n in init.body))
        self.assertTrue(
            any(isinstance(n, ast.ImportFrom) and n.module == "tenantview.cli" for n in main.body)
        )

    def test_compose_is_one_privileged_container(self) -> None:
        text = COMPOSE.read_text(encoding="utf-8")
        self.assertIn("privileged: true", text)
        self.assertIn("../data:/data", text)
        self.assertIn("TENANTVIEW_SERVE_TOKEN", text)
        self.assertIn("target: release", text)
        self.assertIn("/health", text)
        self.assertNotRegex(text, r"scale:\s*[2-9]")

    def test_entrypoint_serves_when_data_present(self) -> None:
        text = ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn("tenantview serve", text)
        self.assertIn("profile/", text)
        self.assertIn("skills/", text)
        self.assertTrue(ENTRYPOINT.stat().st_mode & 0o111)


if __name__ == "__main__":
    unittest.main()
