from __future__ import annotations

import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("verification_summary", ROOT / "tooling/verification_status.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class VerificationSummaryTests(unittest.TestCase):
    def test_summary_preserves_provider_and_client_verification_boundaries(self):
        summary = MODULE.render(ROOT)
        self.assertIn("| SonarQube | no |", summary)
        self.assertIn("| fix-ci | codex | yes |", summary)
        self.assertIn("| fix-ci | claude-code | no |", summary)
        self.assertIn("984f34aecfb1aa57b96fb3b2823d79d5b06717dd", summary)
        self.assertEqual((ROOT / MODULE.OUTPUT).read_text(), summary)

    def test_ledger_rejects_duplicates_and_missing_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "ledger.md"
            for value in ("no rows", "| client | yes | date | revision |\n| client | no | date | revision |"):
                ledger.write_text(value)
                with self.assertRaises(ValueError):
                    MODULE.ledger_rows(ledger)

    def test_check_fails_when_summary_is_missing_or_stale_and_write_repairs_it(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "summary.md"
            with patch.object(MODULE, "OUTPUT", output), patch("sys.argv", ["summary", "--check"]):
                for value in (None, "stale"):
                    if value is not None:
                        output.write_text(value)
                    with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                        MODULE.main()
                    self.assertEqual(raised.exception.code, 1)
            with patch.object(MODULE, "OUTPUT", output), patch("sys.argv", ["summary"]):
                self.assertEqual(MODULE.main(), 0)
            with patch.object(MODULE, "OUTPUT", output), patch("sys.argv", ["summary", "--check"]):
                self.assertEqual(MODULE.main(), 0)
