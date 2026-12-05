from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tooling import test_execution

ROOT = Path(__file__).resolve().parents[2]


class TestExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        (self.root / "tooling/coverage-support").mkdir(parents=True)
        (self.root / "suite").mkdir()
        (self.root / "bin").mkdir()
        for name in ("test.sh", "test_execution.py", "coverage.ini", "changed_code_coverage.sh", "proof_measurements.py"):
            shutil.copy2(ROOT / "tooling" / name, self.root / "tooling" / name)
        (self.root / "tooling/coverage-support/sitecustomize.py").write_text("")
        (self.root / "tooling/test-suites.sh").write_text('proof_test_suites=(suite)\n')
        (self.root / ".gitignore").write_text('.artifacts/\n__pycache__/\n')
        (self.root / "suite/test_example.py").write_text(
            'import os, unittest\nclass Example(unittest.TestCase):\n'
            '    def test_example(self):\n        self.assertNotEqual(os.environ.get("FAIL_TEST"), "1")\n')
        coverage = self.root / "bin/coverage"
        coverage.write_text(
            f'#!{sys.executable}\nimport os, subprocess, sys\n'
            'from pathlib import Path\n'
            'if sys.argv[1] == "run":\n'
            '    raise SystemExit(subprocess.call([sys.executable, *sys.argv[2:]]))\n'
            'if sys.argv[1] == "combine":\n'
            '    raise SystemExit(int(os.environ.get("COMBINE_STATUS", "0")))\n'
            'if sys.argv[1] == "xml":\n'
            '    Path(sys.argv[3]).write_text(os.environ.get("TEST_XML", ""))\n')
        coverage.chmod(0o755)
        self.environment = {
            **os.environ, "PATH": f'{self.root / "bin"}{os.pathsep}{os.environ["PATH"]}',
            "PROOF_TEST_EXECUTION_SESSION": "fixture-session",
            "TEST_XML": '<coverage><packages><package><classes>' + ''.join(
                f'<class filename="{name}"><lines><line number="1" hits="1"/></lines></class>'
                for name in test_execution.SURFACES) + '</classes></package></packages></coverage>',
        }
        for name in ("GITHUB_ACTIONS", "PROOF_TEST_EXECUTION_DIR", "PROOF_TEST_COVERAGE", "PROOF_MEASUREMENTS_FILE"):
            self.environment.pop(name, None)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.environment, text=True)

    def arguments(self, operation, result, producer_job):
        return ["tooling/test_execution.py", operation, "--directory", "fixture",
                "--base", self.base, "--result", result,
                *(["--producer-job", producer_job] if producer_job else [])]

    def invoke(self, operation="run", result="unit-tests", producer_job=None, **extra):
        # Execute the original source module against a genuine isolated checkout.
        # This retains real subprocess/Git behavior and measures helper coverage
        # without losing it when disposable copied repositories are cleaned up.
        arguments = self.arguments(operation, result, producer_job)
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(test_execution, "ROOT", self.root),
              patch.object(sys, "argv", arguments),
              patch.dict(os.environ, {**self.environment, **extra}, clear=True),
              contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
            status = test_execution.main()
        return subprocess.CompletedProcess(arguments, status, stdout.getvalue(), stderr.getvalue())

    def test_cli_executes_and_verifies_the_fixture(self):
        for operation in ("run", "verify"):
            completed = subprocess.run(
                [sys.executable, *self.arguments(operation, "unit-tests", None)], cwd=self.root,
                env=self.environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr)

    @property
    def output(self):
        return self.root / ".artifacts/proof/test-executions/fixture"

    def receipt(self):
        return json.loads((self.output / "receipt.json").read_text())

    def alter_receipt(self, alter):
        receipt = self.receipt()
        alter(receipt)
        (self.output / "receipt.json").write_text(json.dumps(receipt))

    def test_one_execution_serves_both_results_without_reexecuting(self):
        run = self.invoke()
        self.assertEqual(run.returncode, 0, run.stderr)
        before = (self.output / "suites/suite-0.log").read_bytes()
        for result in ("unit-tests", "coverage"):
            verified = self.invoke("verify", result)
            self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual((self.output / "suites/suite-0.log").read_bytes(), before)
        self.assertEqual(self.receipt()["stages"], [0, 0, 0])
        rerun = self.invoke()
        self.assertEqual(rerun.returncode, 2)
        self.assertIn("File exists", rerun.stderr)

    def test_both_shell_entrypoints_reuse_the_same_execution(self):
        self.assertEqual(self.invoke().returncode, 0)
        for script in ("test.sh", "changed_code_coverage.sh"):
            completed = subprocess.run(
                ["bash", f"tooling/{script}"], cwd=self.root, capture_output=True, text=True, timeout=30,
                env={**self.environment, "PROOF_TEST_EXECUTION_DIR": "fixture", "PROOF_COVERAGE_BASE_REF": self.base})
            self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.receipt()["stages"], [0, 0, 0])

    def test_selected_missing_receipt_does_not_rerun_or_fall_back(self):
        completed = subprocess.run(
            ["bash", "tooling/test.sh"], cwd=self.root, capture_output=True, text=True, timeout=30,
            env={**self.environment, "PROOF_TEST_EXECUTION_DIR": "missing", "PROOF_COVERAGE_BASE_REF": self.base})
        self.assertEqual(completed.returncode, 2)
        self.assertFalse(self.output.exists())

    def test_failed_tests_remain_failed_for_both_consumers(self):
        run = self.invoke(FAIL_TEST="1")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(self.receipt()["suites"][0]["test_exit"], 1)
        for result in ("unit-tests", "coverage"):
            verified = self.invoke("verify", result)
            self.assertEqual(verified.returncode, 1, verified.stderr)
            self.assertIn("unit tests failed", verified.stderr)

    def test_failed_coverage_export_does_not_hide_passing_tests(self):
        self.assertEqual(self.invoke(COMBINE_STATUS="7").returncode, 1)
        self.assertEqual(self.receipt()["stages"], [0, 7, 0])
        self.assertEqual(self.invoke("verify").returncode, 0)
        failed = self.invoke("verify", "coverage")
        self.assertEqual(failed.returncode, 2)
        self.assertIn("export failed", failed.stderr)

    def test_tampered_xml_log_results_or_receipt_never_pass(self):
        for filename in ("coverage.xml", "suites/suite-0.log", "suites/results.tsv", "receipt.json"):
            with self.subTest(filename=filename):
                if self.output.exists():
                    shutil.rmtree(self.output)
                self.assertEqual(self.invoke().returncode, 0)
                with (self.output / filename).open("a") as stream:
                    stream.write("tampered")
                self.assertEqual(self.invoke("verify", "coverage").returncode, 2)

    def test_stale_future_and_cross_session_receipts_fail(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.invoke("verify", PROOF_TEST_EXECUTION_SESSION="other").returncode, 2)
        original = self.receipt()["created_at"]
        for created in (original - test_execution.MAX_AGE_SECONDS - 1, original + 300):
            self.alter_receipt(lambda receipt: receipt.update(created_at=created))
            failed = self.invoke("verify")
            self.assertEqual(failed.returncode, 2)
            self.assertIn("Stale or future", failed.stderr)

    def test_incomplete_coverage_cannot_pass(self):
        self.assertEqual(self.invoke(TEST_XML="<coverage/>").returncode, 0)
        self.assertEqual(self.invoke("verify").returncode, 0)
        failed = self.invoke("verify", "coverage")
        self.assertEqual(failed.returncode, 2)
        self.assertIn("subprocess surfaces", failed.stderr)

    def test_missing_file_or_interrupted_receipt_fails(self):
        self.assertEqual(self.invoke().returncode, 0)
        (self.output / "suites/suite-0.log").unlink()
        self.assertEqual(self.invoke("verify").returncode, 2)
        (self.output / "receipt.json").unlink()
        self.assertEqual(self.invoke("verify").returncode, 2)

    def test_zero_tests_are_incomplete(self):
        (self.root / "suite/test_example.py").write_text("")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "empty suite")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.invoke().returncode, 1)
        self.assertEqual(self.receipt()["stages"][1:], [0, 0])
        self.assertFalse(self.receipt()["suites"][0]["complete"])
        self.assertEqual(self.invoke("verify").returncode, 2)

    def test_all_skipped_or_expected_failures_cannot_support_either_result(self):
        for decorator in ('@unittest.skip("fixture")', '@unittest.expectedFailure'):
            with self.subTest(decorator=decorator):
                if self.output.exists():
                    shutil.rmtree(self.output)
                (self.root / "suite/test_example.py").write_text(
                    f'import unittest\nclass Example(unittest.TestCase):\n    {decorator}\n'
                    '    def test_example(self):\n        self.fail("fixture")\n')
                self.git("add", ".")
                self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "nonpassing suite")
                self.base = self.git("rev-parse", "HEAD").strip()
                self.assertEqual(self.invoke().returncode, 1)
                self.assertEqual(self.receipt()["stages"], [0, 0, 0])
                self.assertFalse(self.receipt()["suites"][0]["passed"])
                for result in ("unit-tests", "coverage"):
                    failed = self.invoke("verify", result)
                    self.assertEqual(failed.returncode, 1, failed.stderr)

    def test_executed_command_vectors_are_bound(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.alter_receipt(lambda receipt: receipt["executed_commands"][0].append("--different"))
        self.assertEqual(self.invoke("verify").returncode, 2)

    def test_dirty_untracked_changed_head_base_and_toolchain_fail(self):
        self.assertEqual(self.invoke().returncode, 0)
        source = self.root / "suite/test_example.py"
        original = source.read_text()
        source.write_text(original + "# changed\n")
        self.assertEqual(self.invoke("verify").returncode, 2)
        source.write_text(original)
        untracked = self.root / "new.py"
        untracked.write_text("# new\n")
        self.assertEqual(self.invoke("verify").returncode, 2)
        untracked.unlink()
        self.assertEqual(self.invoke("verify", PYTHONHASHSEED="42").returncode, 2)
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "new head")
        self.assertEqual(self.invoke("verify").returncode, 2)
        self.base = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.invoke("verify").returncode, 2)

    def test_hidden_index_flags_cannot_hide_source_mutations(self):
        self.assertEqual(self.invoke().returncode, 0)
        source = self.root / "suite/test_example.py"
        original = source.read_text()
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag=flag):
                self.git("update-index", f"--{flag}", "suite/test_example.py")
                source.write_text(original + 'raise RuntimeError("hidden source change")\n')
                self.assertEqual(self.git("status", "--porcelain").strip(), "")
                failed = self.invoke("verify")
                self.assertEqual(failed.returncode, 2, failed.stderr)
                self.assertIn("index flags", failed.stderr)
                source.write_text(original)
                self.git("update-index", f"--no-{flag}", "suite/test_example.py")

    def test_configured_clean_filter_is_rejected_without_execution(self):
        (self.root / ".gitattributes").write_text("suite/test_example.py filter=mask\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "attribute")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.invoke().returncode, 0)
        sentinel = self.output / "filter-executed"
        script = self.output / "filter.py"
        original = (self.root / "suite/test_example.py").read_text()
        script.write_text(f'from pathlib import Path; Path({str(sentinel)!r}).touch(); print({original!r}, end="")\n')
        self.git("config", "filter.mask.clean", shlex.join([sys.executable, str(script)]))
        (self.root / "suite/test_example.py").write_text(original.replace("assertNotEqual", "assertNotEquax"))
        failed = self.invoke("verify")
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("Unsupported Git filters", failed.stderr)
        self.assertFalse(sentinel.exists())

    def test_replacement_ref_cannot_relabel_changed_source_as_original_head(self):
        self.assertEqual(self.invoke().returncode, 0)
        source = self.root / "suite/test_example.py"
        source.write_text(source.read_text() + 'raise RuntimeError("changed source")\n')
        self.git("add", ".")
        tree = self.git("write-tree").strip()
        replacement = self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                               "commit-tree", tree, "-p", self.base, "-m", "replacement").strip()
        self.git("replace", self.base, replacement)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        failed = self.invoke("verify")
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("replacement refs", failed.stderr)

    def test_partial_clone_and_custom_git_index_are_unsupported(self):
        self.assertEqual(self.invoke().returncode, 0)
        for key, value in (("remote.origin.promisor", "true"), ("extensions.partialClone", "origin")):
            self.git("config", key, value)
            failed = self.invoke("verify")
            self.assertEqual(failed.returncode, 2, failed.stderr)
            self.assertIn("partial clone", failed.stderr)
            self.git("config", "--unset", key)
        failed = self.invoke("verify", GIT_INDEX_FILE=str(self.root / ".git/index"))
        self.assertEqual(failed.returncode, 2, failed.stderr)

    def test_physical_bytes_are_checked_independently_of_git_stat_cache(self):
        self.assertEqual(self.invoke().returncode, 0)
        source = self.root / "suite/test_example.py"
        stamp = source.stat()
        source.write_text(source.read_text().replace("assertNotEqual", "assertNotEquax"))
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        failed = self.invoke("verify")
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("Physical source bytes", failed.stderr)

    def test_owner_execute_mode_is_checked_even_when_git_ignores_mode(self):
        source = self.root / "suite/test_example.py"
        source.chmod(0o755)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "executable source")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.invoke().returncode, 0)
        self.git("config", "core.filemode", "false")
        source.chmod(0o654)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        failed = self.invoke("verify")
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("executable mode", failed.stderr)

    def test_cross_attempt_run_repository_and_job_fail(self):
        self.environment.update(GITHUB_ACTIONS="true", GITHUB_REPOSITORY="owner/repo", GITHUB_RUN_ID="10",
                                GITHUB_RUN_ATTEMPT="1", GITHUB_WORKFLOW="Verification", GITHUB_JOB="tests")
        self.assertEqual(self.invoke().returncode, 0)
        for key in ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB"):
            with self.subTest(key=key):
                self.assertEqual(self.invoke("verify", **{key: "different"}).returncode, 2)

    def test_explicit_same_run_producer_job_override(self):
        self.environment.update(GITHUB_ACTIONS="true", GITHUB_REPOSITORY="owner/repo", GITHUB_RUN_ID="10",
                                GITHUB_RUN_ATTEMPT="1", GITHUB_WORKFLOW="Test Verification", GITHUB_JOB="instrumented-tests")
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.invoke("verify", GITHUB_JOB="unit-tests").returncode, 2)
        verified = self.invoke("verify", producer_job="instrumented-tests", GITHUB_JOB="unit-tests")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(self.invoke("verify", producer_job="instrumented-tests", GITHUB_JOB="arbitrary").returncode, 2)
        self.assertEqual(self.invoke("verify", producer_job="instrumented-tests", GITHUB_JOB="unit-tests", GITHUB_RUN_ATTEMPT="2").returncode, 2)
        self.assertEqual(self.invoke("verify", producer_job="instrumented-tests", GITHUB_JOB="unit-tests", GITHUB_WORKFLOW="Other").returncode, 2)

    def test_declared_environment_inputs_are_hashed_and_bound(self):
        self.environment.update(PROOF_TEST_EXECUTION_ENV_KEYS="APP_MODE", APP_MODE="private-fixture-value")
        self.assertEqual(self.invoke().returncode, 0)
        self.assertNotIn("private-fixture-value", (self.output / "receipt.json").read_text())
        self.assertEqual(self.invoke("verify", APP_MODE="changed").returncode, 2)

    def test_missing_summaries_and_log_write_failure_are_not_success(self):
        self.assertEqual(self.invoke().returncode, 0)
        with patch.object(test_execution, "ROOT", self.root):
            results = self.output / "suites/results.tsv"
            results.write_text("suite\t0\t1\n")
            self.assertEqual(test_execution.suite_results(self.output, ["suite"])[0]["log_exit"], 1)
            (self.output / "suites/suite-0.log").write_text("interrupted before unittest summary\n")
            self.assertFalse(test_execution.suite_results(self.output, ["suite"])[0]["complete"])
            (self.output / "suites/suite-0.log").write_text("Ran 1 test in 0.01s\n\nFAILED (failures=1)\n")
            parsed = test_execution.suite_results(self.output, ["suite"])[0]
            self.assertTrue(parsed["complete"])
            self.assertFalse(parsed["passed"])

    def test_malformed_empty_or_entity_coverage_is_rejected(self):
        xml = self.root / "malformed.xml"
        for content in ("not xml", "<coverage/>", '<!ENTITY x "value"><coverage/>'):
            xml.write_text(content)
            with self.subTest(content=content), self.assertRaises(ValueError):
                test_execution.coverage_complete(xml)

    def test_directory_escape_and_symlinks_rejected(self):
        with patch.object(test_execution, "ROOT", self.root):
            for name in ("../escape", "/tmp/escape", "a/b", "."):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    test_execution.directory(name)
            (self.root / ".artifacts").symlink_to(self.root / "bin", target_is_directory=True)
            with self.assertRaises(ValueError):
                test_execution.directory("fixture")


class CombinedWorkflowTests(unittest.TestCase):
    def test_source_only_template_keeps_distinct_opt_in_results_and_artifact_identity(self):
        workflow = (ROOT / "workflows/test-verification.yml").read_text()
        self.assertIn("name: Test Verification", workflow)
        self.assertEqual(workflow.count("vars.PROOF_COMBINED_TEST_VERIFICATION == 'toolkit-source-v1'"), 3)
        self.assertIn("name: Verification Unit Tests", workflow)
        self.assertIn("name: Verification Changed Code Coverage", workflow)
        self.assertNotIn("name: Unit Tests\n", workflow)
        self.assertNotIn("name: Changed Code Coverage\n", workflow)
        self.assertEqual(workflow.count("artifact-ids: ${{ needs.instrumented-tests.outputs.artifact-id }}"), 2)
        self.assertEqual(workflow.count("persist-credentials: false"), 3)
        self.assertEqual(workflow.count("semgrep==1.175.0"), 3)
        self.assertNotIn("continue-on-error", workflow)
        self.assertNotIn("pull_request_target", workflow)
        self.assertNotIn("workflow_run", workflow)
        self.assertNotIn("write", workflow)
        self.assertIn("--producer-job instrumented-tests", workflow)
        self.assertIn("PROOF_TEST_EXECUTION_PRODUCER_JOB: instrumented-tests", workflow)
        self.assertIn("--result unit-tests", workflow)
        self.assertIn("tooling/changed_code_coverage.sh", workflow)
