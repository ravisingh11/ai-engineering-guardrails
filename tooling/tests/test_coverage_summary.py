from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class CoverageSummaryTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("coverage"), "coverage package is required")
    def test_runtime_named_test_execution_is_measured_while_demo_tests_are_excluded(self):
        script = """
import coverage, json, runpy
from pathlib import Path
root = Path.cwd()
measurement = coverage.Coverage(config_file=str(root / "tooling/coverage.ini"))
measurement.start()
runpy.run_path(str(root / "tooling/test_execution.py"), run_name="runtime_coverage_probe")
exec(compile("value = True", str(root / "examples/python-demo/test_app.py"), "exec"), {})
measurement.stop()
print(json.dumps(sorted(measurement.get_data().measured_files())))
"""
        with tempfile.TemporaryDirectory() as directory:
            environment = {**os.environ, "COVERAGE_FILE": str(Path(directory) / "probe.data")}
            result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=environment,
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        measured = {Path(path).resolve() for path in json.loads(result.stdout)}
        self.assertIn((ROOT / "tooling/test_execution.py").resolve(), measured)
        self.assertNotIn((ROOT / "examples/python-demo/test_app.py").resolve(), measured)

    def run_coverage(self, report: str, status: int, *, summary_enabled: bool = True,
                     measurements: bool = False, probe_git: bool = False, test_status: int = 0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tooling").mkdir()
            shutil.copy2(ROOT / "tooling/changed_code_coverage.sh", root / "tooling")
            shutil.copy2(ROOT / "tooling/proof_measurements.py", root / "tooling")
            shutil.copy2(ROOT / "tooling/test.sh", root / "tooling")
            shutil.copy2(ROOT / "tooling/test-suites.sh", root / "tooling")
            binaries = root / "bin"
            binaries.mkdir()
            coverage = binaries / "coverage"
            coverage.write_text(
                '#!/bin/bash\nset -eu\n'
                'if [[ "$1" == "run" && "${TEST_PROBE_GIT:-}" == 1 ]]; then\n'
                '  for key in maintenance.auto maintenance.autoDetach gc.auto gc.autoDetach; do\n'
                '    printf \'%s=%s\\n\' "$key" "$(git config --get "$key")"\n'
                '  done\n'
                'fi\n'
                'if [[ "$1" == "run" ]]; then exit "$TEST_SUITE_STATUS"; fi\n'
                'if [[ "$1" == "xml" ]]; then\n'
                '  printf \'%s\\n\' \'<class filename="full-test-suite/scripts/full_test_suite_runner.py"/>\' '
                '\'<class filename="full-test-suite/scripts/full_test_suite_executor.py"/>\' '
                '\'<class filename="issue-operator/scripts/gh_issue_helper.py"/>\' > "$3"\n'
                'fi\n', encoding="utf-8",
            )
            diff_cover = binaries / "diff-cover"
            diff_cover.write_text(
                '#!/bin/bash\nset -eu\n'
                'while (($#)); do\n'
                '  if [[ "$1" == "--format" ]]; then\n'
                '    IFS=, read -ra outputs <<< "$2"\n'
                '    for output in "${outputs[@]}"; do\n'
                '      case "$output" in\n'
                '        markdown:*) printf \'%s\\n\' "$TEST_REPORT" > "${output#markdown:}" ;;\n'
                '        json:*) printf \'%s\\n\' "$TEST_JSON" > "${output#json:}" ;;\n'
                '      esac\n'
                '    done\n'
                '    shift\n'
                '  fi\n'
                '  shift\n'
                'done\n'
                'exit "$TEST_STATUS"\n', encoding="utf-8",
            )
            coverage.chmod(0o755)
            diff_cover.chmod(0o755)
            environment = {
                **os.environ,
                "PATH": f"{binaries}:/usr/bin:/bin",
                "PROOF_COVERAGE_BASE_REF": "base-sha",
                "PROOF_COVERAGE_TARGET": "90",
                "TEST_REPORT": report,
                "TEST_STATUS": str(status),
                "TEST_SUITE_STATUS": str(test_status),
                "TEST_JSON": '{"total_num_lines": 20, "total_num_violations": 1}',
            }
            if probe_git:
                # Override inherited test.sh safeguards so the wrapper itself must
                # protect every coverage child, including on an enabled host.
                environment["TEST_PROBE_GIT"] = "1"
                environment["GIT_CONFIG_COUNT"] = "4"
                for index, (key, value) in enumerate((
                    ("maintenance.auto", "true"),
                    ("maintenance.autoDetach", "true"),
                    ("gc.auto", "1"),
                    ("gc.autoDetach", "true"),
                )):
                    environment[f"GIT_CONFIG_KEY_{index}"] = key
                    environment[f"GIT_CONFIG_VALUE_{index}"] = value
            environment.pop("PROOF_MEASUREMENTS_FILE", None)
            measurements_file = root / "measurements.json"
            if measurements:
                environment["PROOF_MEASUREMENTS_FILE"] = str(measurements_file)
            summary = root / "summary.md"
            if summary_enabled:
                summary.write_text("Earlier step summary\n", encoding="utf-8")
                environment["GITHUB_STEP_SUMMARY"] = str(summary)
            else:
                environment.pop("GITHUB_STEP_SUMMARY", None)
            completed = subprocess.run(
                ["bash", str(root / "tooling/changed_code_coverage.sh")],
                cwd=root, env=environment, capture_output=True, text=True,
                check=False, timeout=10,
            )
            if measurements:
                return completed, measurements_file.read_text() if measurements_file.exists() else None
            return completed, summary.read_text() if summary.exists() else None

    def test_empty_diff_explains_no_percentage_instead_of_claiming_full_coverage(self):
        completed, summary = self.run_coverage("No lines with coverage information in this diff.", 0)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIsNotNone(summary)
        self.assertIn("Earlier step summary", summary)
        self.assertIn("no changed lines to measure", summary)
        self.assertIn("No coverage percentage applies", summary)
        self.assertNotIn("100%", summary)

    def test_passing_comparison_publishes_the_real_report_and_target(self):
        report = "# Diff Coverage\n- **Total**: 20 lines\n- **Coverage**: 95.0%"
        completed, summary = self.run_coverage(report, 0)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIsNotNone(summary)
        self.assertIn("Passed", summary)
        self.assertIn("90%", summary)
        self.assertIn(report, summary)

    def test_failed_comparison_retains_failure_and_publishes_details(self):
        report = "# Diff Coverage\n- **Total**: 20 lines\n- **Coverage**: 80.0%"
        completed, summary = self.run_coverage(report, 1)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIsNotNone(summary)
        self.assertIn("Failed", summary)
        self.assertNotIn("**Result:** Passed", summary)
        self.assertIn(report, summary)

    def test_local_run_needs_no_github_summary_file(self):
        completed, summary = self.run_coverage("# Diff Coverage", 0, summary_enabled=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIsNone(summary)

    def test_measurements_file_records_self_reported_changed_line_coverage(self):
        completed, measurements = self.run_coverage("# Diff Coverage", 0, measurements=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIsNotNone(measurements)
        self.assertIn('"coverage": {"covered_lines": 19, "measured_lines": 20, "threshold_percent": 90}', measurements)

    def test_coverage_children_disable_automatic_git_maintenance(self):
        completed, _ = self.run_coverage("# Diff Coverage", 0, probe_git=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        configuration_lines = [line for line in completed.stdout.splitlines() if line.startswith(("maintenance.", "gc."))]
        self.assertEqual(configuration_lines, [
            "maintenance.auto=false", "maintenance.autoDetach=false",
            "gc.auto=0", "gc.autoDetach=false",
        ] * 8)

    def test_failed_tests_do_not_publish_a_passing_coverage_comparison(self):
        completed, summary = self.run_coverage("# Diff Coverage", 0, test_status=9)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertEqual(summary, "Earlier step summary\n")
        self.assertEqual(completed.stdout.count("Suite "), 8)
