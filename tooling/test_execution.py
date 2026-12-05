#!/usr/bin/env python3
"""Bounded, self-reported instrumented test reuse; never a Proof receipt."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
GIT = ["git", "--no-optional-locks", "--no-replace-objects", "--no-pager",
       "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}"]


def git_environment() -> dict[str, str]:
    return {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_RECEIPT_BYTES = 128 * 1024
MAX_AGE_SECONDS = 6 * 60 * 60
SURFACES = (
    "full-test-suite/scripts/full_test_suite_runner.py",
    "full-test-suite/scripts/full_test_suite_executor.py",
    "issue-operator/scripts/gh_issue_helper.py",
)
COMMANDS = [
    ["bash", "tooling/test.sh"],
    ["coverage", "combine", "--quiet"],
    ["coverage", "xml", "-o", "coverage.xml"],
]


def command(args: list[str]) -> str:
    if args[0] == "git":
        args = [*GIT, *args[1:]]
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False,
                            env=git_environment() if args[0] == "git" else None)
    if result.returncode:
        raise ValueError(f"Cannot establish execution identity: {args[0]}")
    return result.stdout.strip()


def digest(path: Path, limit: int = MAX_FILE_BYTES) -> str:
    if any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Execution file ancestors must not be symlinks")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Missing, symlinked or oversized execution file: {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def directory(name: str) -> Path:
    # Restrict outputs to ignored task-owned directories, never overwrite a run.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", name):
        raise ValueError("directory must be a bounded execution name, not a path")
    path = ROOT / ".artifacts" / "proof" / "test-executions" / name
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink():
            raise ValueError("Execution paths must not contain symlinks")
        if ancestor == ROOT:
            break
    return path


def inventory() -> list[str]:
    return command(["bash", "-c", 'source tooling/test-suites.sh; printf "%s\\n" "${proof_test_suites[@]}"']).splitlines()


def safe_git_configuration() -> str:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_GRAFT_FILE",
                 "GIT_SHALLOW_FILE", "GIT_REPLACE_REF_BASE", "GIT_NAMESPACE"):
        if os.environ.get(name):
            raise ValueError("Custom Git repository/object/index environment is unsupported")
    configured = subprocess.run(
        [*GIT, "config", "--name-only", "--get-regexp",
         r"^(filter\.|extensions\.partialclone$|remote\..*\.(promisor|partialclonefilter)$)"],
        cwd=ROOT, env=git_environment(), capture_output=True, text=True, check=False)
    if configured.returncode != 1:
        raise ValueError("Unsupported Git filters, partial clone configuration, or Git configuration error")
    if command(["git", "for-each-ref", "--format=%(refname)", "refs/replace/"]):
        raise ValueError("Git replacement refs are unsupported")
    grafts = Path(command(["git", "rev-parse", "--git-path", "info/grafts"]))
    if not grafts.is_absolute():
        grafts = ROOT / grafts
    if grafts.exists():
        raise ValueError("Git grafts are unsupported")
    if Path(command(["git", "rev-parse", "--show-toplevel"])).resolve() != ROOT:
        raise ValueError("Execution must use this exact Git checkout")
    if command(["git", "rev-parse", "--is-shallow-repository"]) != "false":
        raise ValueError("Shallow Git history cannot support exact comparison reuse")
    object_format = command(["git", "rev-parse", "--show-object-format"])
    if object_format not in ("sha1", "sha256"):
        raise ValueError("Unsupported Git object format")
    return object_format


def physical_source(object_format: str) -> str:
    fingerprint = hashlib.sha256()
    # Read physical bytes independently of Git's stat cache, clean filters and
    # attributes; otherwise a clean status can hide source the tests executed.
    for entry in command(["git", "ls-tree", "-r", "-z", "--full-tree", "HEAD"]).split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        mode, kind, expected = metadata.split(" ")
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Invalid Git source path")
        path = ROOT / name
        if mode not in ("100644", "100755", "120000") or kind != "blob":
            raise ValueError("Submodules and unsupported Git source modes cannot support reuse")
        if any(parent.is_symlink() for parent in path.parents):
            raise ValueError("Git source paths must not traverse symlinks")
        if mode == "120000":
            if not path.is_symlink():
                raise ValueError("Git source symlink changed")
            contents = os.fsencode(os.readlink(path))
        else:
            digest(path)
            contents = path.read_bytes()
            executable = bool(path.stat().st_mode & 0o100)
            if executable != (mode == "100755"):
                raise ValueError("Git source executable mode changed")
        actual = hashlib.new(object_format, b"blob " + str(len(contents)).encode() + b"\0" + contents).hexdigest()
        if actual != expected:
            raise ValueError("Physical source bytes do not match the recorded HEAD")
        fingerprint.update(name.encode() + b"\0" + actual.encode() + b"\0")
    return fingerprint.hexdigest()


def identity(base: str, producer_job: str | None = None) -> dict:
    object_format = safe_git_configuration()
    entries = command(["git", "ls-files", "-v", "-z"]).split("\0")
    if any(entry and (entry[0].islower() or entry[0] == "S") for entry in entries):
        raise ValueError("Instrumented reuse rejects assume-unchanged and skip-worktree index flags")
    source_sha256 = physical_source(object_format)
    if command(["git", "status", "--porcelain", "--untracked-files=all"]):
        raise ValueError("Instrumented reuse requires a clean tracked and untracked source checkout")
    head = command(["git", "rev-parse", "--verify", "HEAD^{commit}"])
    comparison = command(["git", "rev-parse", "--verify", f"{base}^{{commit}}"])
    remote = subprocess.run([*GIT, "remote", "get-url", "origin"], cwd=ROOT, env=git_environment(), capture_output=True, text=True)
    if remote.returncode not in (0, 2):
        raise ValueError("Cannot establish repository identity")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        names = ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_WORKFLOW", "GITHUB_JOB")
        execution = {name: os.environ.get(name, "") for name in names}
        if not all(execution.values()):
            raise ValueError("GitHub reuse requires complete repository/run/attempt/workflow/job identity")
        if producer_job is not None:
            if (producer_job != "instrumented-tests" or execution["GITHUB_WORKFLOW"] != "Test Verification"
                    or execution["GITHUB_JOB"] not in ("unit-tests", "changed-code-coverage")):
                raise ValueError("Cross-job reuse is restricted to the Test Verification producer")
            execution["GITHUB_JOB"] = producer_job
    else:
        if producer_job is not None:
            raise ValueError("Cross-job reuse requires GitHub run identity")
        session = os.environ.get("PROOF_TEST_EXECUTION_SESSION", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", session):
            raise ValueError("Local reuse requires PROOF_TEST_EXECUTION_SESSION")
        execution = {"local_session": session}
    tools = {}
    for name in ("coverage", "diff-cover"):
        executable = shutil.which(name)
        if not executable:
            raise ValueError(f"{name} is required; install tooling/requirements-ci.txt")
        tools[name] = {"path": str(Path(executable).resolve()), "sha256": digest(Path(executable).resolve()),
                       "version": importlib.metadata.version(name)}
    extra_keys = os.environ.get("PROOF_TEST_EXECUTION_ENV_KEYS", "")
    if extra_keys and not re.fullmatch(r"[A-Z_][A-Z0-9_]*(?:,[A-Z_][A-Z0-9_]*)*", extra_keys):
        raise ValueError("Invalid PROOF_TEST_EXECUTION_ENV_KEYS")
    environment_keys = sorted(set(("VIRTUAL_ENV", "CI", "TZ", "LANG", "LC_ALL",
                                   "PROOF_TEST_EXECUTION_ENV_KEYS", *filter(None, extra_keys.split(",")),
                                   *(name for name in os.environ if name.startswith("PYTHON")))))
    return {
        "root": str(ROOT), "head": head, "base": comparison, "source_sha256": source_sha256,
        # URLs may contain credentials: retain a fingerprint, never the URL.
        "origin_sha256": hashlib.sha256(remote.stdout.strip().encode()).hexdigest(),
        "execution": execution, "commands": COMMANDS, "suites": inventory(),
        "python": {"executable": str(Path(sys.executable).resolve()), "version": sys.version},
        "packages_sha256": hashlib.sha256(command([sys.executable, "-m", "pip", "freeze", "--all"]).encode()).hexdigest(),
        "tools": tools,
        "inputs": {name: digest(ROOT / name) for name in (
            "tooling/test.sh", "tooling/test-suites.sh", "tooling/test_execution.py",
            "tooling/coverage.ini", "tooling/coverage-support/sitecustomize.py")},
        "environment": {name: hashlib.sha256(os.environ.get(name, "").encode()).hexdigest()
                        for name in environment_keys},
    }


def suite_results(path: Path, suites: list[str]) -> list[dict]:
    digest(path / "suites" / "results.tsv")
    rows = (path / "suites" / "results.tsv").read_text().splitlines()
    if len(rows) != len(suites):
        raise ValueError("Incomplete suite inventory")
    results = []
    for index, (line, expected) in enumerate(zip(rows, suites)):
        columns = line.split("\t")
        if len(columns) != 3 or columns[0] != expected or not all(re.fullmatch(r"[0-9]{1,3}", item) for item in columns[1:]):
            raise ValueError("Invalid suite result")
        log = path / "suites" / f"suite-{index}.log"
        digest(log)
        summaries = re.findall(
            r"^Ran ([0-9]+) tests? in [^\n]+\n\n(OK(?: \([^\n]*\))?|FAILED \([^\n]*\))$",
            log.read_text(errors="replace"), re.MULTILINE)
        # Zero tests, missing summaries, interrupted runners and failed log writes
        # cannot be reused as a completed passing suite.
        complete = bool(summaries and int(summaries[-1][0]) > 0)
        summary = summaries[-1][1] if summaries else ""
        nonpassing = sum(int(count) for count in re.findall(r"(?:skipped|expected failures)=([0-9]+)", summary))
        passed = bool(complete and summary.startswith("OK") and int(summaries[-1][0]) > nonpassing)
        results.append({"suite": expected, "test_exit": int(columns[1]),
                        "log_exit": int(columns[2]), "complete": complete, "passed": passed})
    return results


def manifest(path: Path, count: int) -> dict[str, str]:
    files = ["suites/results.tsv", "execution.log", *[f"suites/suite-{index}.log" for index in range(count)]]
    if (path / "coverage.xml").exists():
        files.append("coverage.xml")
    return {name: digest(path / name) for name in files}


def execution_commands(path: Path) -> list[list[str]]:
    return [args if args[-1] != "coverage.xml" else [*args[:-1], str(path / "coverage.xml")]
            for args in COMMANDS]


def run(name: str, base: str) -> int:
    context = identity(base)
    path = directory(name)
    path.mkdir(parents=True, exist_ok=False)
    (path / "suites").mkdir()
    environment = dict(os.environ)
    for key in ("PROOF_TEST_EXECUTION_DIR", "PROOF_MEASUREMENTS_FILE"):
        environment.pop(key, None)
    environment.update({
        "PROOF_TEST_COVERAGE": "1", "PROOF_TEST_RESULTS_DIR": str(path / "suites"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "COVERAGE_FILE": str(path / "coverage.data"),
        "COVERAGE_RCFILE": str(ROOT / "tooling/coverage.ini"),
        "PYTHONPATH": str(ROOT / "tooling/coverage-support") + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""),
    })
    statuses = []
    with (path / "execution.log").open("w") as log:
        for actual in execution_commands(path):
            # Execute all stages even after failed tests; preserve independent raw
            # exits. Coverage consumption below still requires passing tests.
            result = subprocess.run(actual, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, check=False)
            statuses.append(result.returncode)
    results = suite_results(path, context["suites"])
    if context != identity(base):
        raise ValueError("Execution inputs changed during the run; receipt not written")
    record = {"version": 1, "authority": "self-reported-local-execution", "created_at": time.time(),
              "identity": context, "executed_commands": execution_commands(path),
              "stages": statuses, "suites": results,
              "files": manifest(path, len(results))}
    (path / "receipt.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"Execution retained: {path}")
    print(f"Raw stage exits (tests, combine, XML): {statuses}")
    return 0 if statuses == [0, 0, 0] and all(
        item["passed"] and item["test_exit"] == 0 and item["log_exit"] == 0 for item in results) else 1


def coverage_complete(path: Path) -> None:
    xml = path.read_text()
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("Coverage XML declarations are not supported")
    try:
        report = ET.fromstring(xml)
    except ET.ParseError as error:
        raise ValueError("Coverage XML is malformed") from error
    classes = {item.get("filename"): item for item in report.findall(".//class")}
    if report.tag != "coverage" or not all(surface in classes for surface in SURFACES):
        raise ValueError("Coverage is missing required subprocess surfaces")
    for item in classes.values():
        for line in item.findall("./lines/line"):
            if not re.fullmatch(r"[1-9][0-9]*", line.get("number", "")) or not re.fullmatch(r"[0-9]+", line.get("hits", "")):
                raise ValueError("Coverage contains invalid line measurements")
    if not all(classes[surface].findall("./lines/line") for surface in SURFACES):
        raise ValueError("Coverage subprocess surfaces contain no measured lines")


def verify(name: str, base: str, result: str, producer_job: str | None = None) -> int:
    path = directory(name)
    digest(path / "receipt.json", MAX_RECEIPT_BYTES)
    record = json.loads((path / "receipt.json").read_text())
    if not isinstance(record, dict) or record.get("version") != 1 or record.get("authority") != "self-reported-local-execution":
        raise ValueError("Unsupported execution receipt")
    age = time.time() - record["created_at"]
    if not 0 <= age <= MAX_AGE_SECONDS:
        raise ValueError("Stale or future execution receipt")
    context = identity(base, producer_job)
    if record.get("executed_commands") != execution_commands(path):
        raise ValueError("Executed command vectors or output paths changed")
    if record["identity"] != context:
        raise ValueError("Execution subject, session, toolchain or command identity changed")
    if record["files"] != manifest(path, len(context["suites"])):
        raise ValueError("Execution files changed or are incomplete")
    results = suite_results(path, context["suites"])
    if record["suites"] != results or not all(item["complete"] for item in results):
        raise ValueError("Incomplete or altered suite results")
    stages = record["stages"]
    if len(stages) != 3 or any(type(status) is not int for status in stages):
        raise ValueError("Invalid raw stage outcomes")
    if stages[0] != 0 or any(not item["passed"] or item["test_exit"] != 0 or item["log_exit"] != 0 for item in results):
        print("Instrumented unit tests failed", file=sys.stderr)
        return 1
    if result == "coverage":
        if stages[1:] != [0, 0] or "coverage.xml" not in record["files"]:
            raise ValueError("Coverage export failed or is incomplete")
        coverage_complete(path / "coverage.xml")
        print(path / "coverage.xml")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("run", "verify"))
    parser.add_argument("--directory", required=True, help="new bounded name under .artifacts/proof/test-executions")
    parser.add_argument("--base", required=True, help="exact comparison commit/ref; resolved before execution")
    parser.add_argument("--producer-job", choices=("instrumented-tests",), help="explicit same-run Test Verification artifact consumer")
    parser.add_argument("--result", choices=("unit-tests", "coverage"), default="unit-tests")
    args = parser.parse_args()
    try:
        if args.operation == "run" and args.producer_job:
            raise ValueError("Producer job override is only valid when verifying")
        return run(args.directory, args.base) if args.operation == "run" else verify(args.directory, args.base, args.result, args.producer_job)
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError, importlib.metadata.PackageNotFoundError) as error:
        print(f"Test execution unavailable: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
