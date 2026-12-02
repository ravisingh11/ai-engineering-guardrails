from __future__ import annotations

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class OnboardingRuntimeTests(unittest.TestCase):
    def test_unsupported_source_interpreter_exits_before_cli_imports(self):
        stderr = io.StringIO()
        with patch.object(sys, "version_info", (3, 10)), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_path(str(ROOT / "tooling/ai_toolkit/__main__.py"), run_name="__main__")
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("Python 3.11+", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_archive_rejects_old_python_before_extracting(self):
        spec = importlib.util.spec_from_file_location("bootstrap_archive", ROOT / "tooling/build_archive.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        namespace = {"__name__": "launcher_test"}
        exec(module.LAUNCHER, namespace)
        with patch.object(sys, "version_info", (3, 10)), patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(namespace["main"](), 2)
        self.assertIn("Python 3.11+", stderr.getvalue())

    def test_launcher_selects_supported_python_and_preserves_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory)
            (binary / "python3").write_text("#!/bin/sh\nexit 1\n")
            (binary / "python3.11").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            for path in binary.iterdir():
                path.chmod(0o755)
            environment = dict(os.environ, PATH=f"{binary}:/usr/bin:/bin")
            result = subprocess.run(["/bin/bash", str(ROOT / "tooling/ai-toolkit"), "--version"],
                                    env=environment, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ai-toolkit", result.stdout)
            (binary / "python3.11").unlink()
            result = subprocess.run(["/bin/bash", str(ROOT / "tooling/ai-toolkit"), "--version"],
                                    env=environment, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Python 3.11+", result.stderr)
