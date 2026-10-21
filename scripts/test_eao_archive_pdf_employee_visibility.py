#!/usr/bin/env python3
"""Offline, bounded regression for Archive PDF employee tool visibility and SSE."""
from __future__ import annotations
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


hermes = load("archive_profile_installer", "eao-hermes-qualification.py")
accept = load("archive_profile_acceptance", "eao-enterprise-employee-acceptance.py")
gateway = load("archive_pdf_stream_gate", "eao-archive-pdf-employee-acceptance.py")
ARCHIVE = {"command": "mcp", "args": ["server.py"], "env": {},
           "tools": {"include": ["archive_read_pdf_text", "archive_search"]}}


class FakeResponse:
    status = 200

    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return iter(self.lines)


class ArchiveInstallationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        skills = self.base / "approved"
        skills.mkdir()
        (skills / "SKILL.md").write_text("# synthetic", encoding="utf-8")
        self.skills = [str(skills)]
        self.home = self.base / "hermes-home"
        self.file = self.home / "profiles/general/config.yaml"
        self.file.parent.mkdir(parents=True)
        self.file.write_text("model: {}\n", encoding="utf-8")

    def test_pdf_employee_eager_and_deny_regression(self):
        hermes.safe_config(self.file, "selected-model", "openai-api",
                           mcp_python=self.base / "venv/bin/python",
                           skill_dirs=self.skills, extra_mcp={"enterprise-archive": ARCHIVE})
        cfg = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        self.assertIs(cfg["tools"]["tool_search"]["enabled"], False)
        self.assertEqual(cfg["mcp_servers"]["enterprise-archive"], ARCHIVE)
        self.assertEqual(cfg["platform_toolsets"]["api_server"],
                         ["skills", "mcp-weknora", "mcp-enterprise-archive"])
        accept.verify_hermes_profile(self.home, "general", {"enterprise-archive": ARCHIVE})
        del cfg["tools"]
        self.file.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "deferred tool_search"):
            accept.verify_hermes_profile(self.home, "general", {"enterprise-archive": ARCHIVE})

    def test_without_pdf_grant_does_not_change_visibility(self):
        hermes.safe_config(self.file, "selected-model", "openai-api",
                           mcp_python=self.base / "venv/bin/python",
                           skill_dirs=self.skills)
        cfg = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        self.assertNotIn("tools", cfg)
        self.assertEqual(set(cfg["mcp_servers"]), {"weknora"})


class ArchiveStreamGateTest(unittest.TestCase):
    def test_streamed_marker_must_arrive_before_done(self):
        fixture = {"allowed_share": "Synthetic-Public",
                   "pdf_relpath": "fixtures/EAO-QA-PDF.pdf",
                   "expected_pdf_text_marker": "EAO-QA-HIDDEN-PAGE-MARKER"}
        reply = b'data: {"choices":[{"delta":{"content":"EAO-QA-HIDDEN-PAGE-MARKER"}}]}\n'
        done = b'data: [DONE]\n'
        with patch.object(gateway.urllib.request, "urlopen",
                          return_value=FakeResponse([reply, done])):
            result = gateway.check(origin="http://127.0.0.1:8642",
                                   profile="general", bearer="fake-credential",
                                   fixture=fixture)
        self.assertEqual(result["status"], "EMPLOYEE_ARCHIVE_PDF_TEXT_E2E_PASS")
        self.assertTrue(result["stream_completed"])
        self.assertIn("elapsed_seconds", result)
        with patch.object(gateway.urllib.request, "urlopen",
                          return_value=FakeResponse([reply])):
            with self.assertRaisesRegex(ValueError, "did not finish"):
                gateway.check(origin="http://127.0.0.1:8642",
                              profile="general", bearer="fake-credential",
                              fixture=fixture)


if __name__ == "__main__":
    unittest.main()
