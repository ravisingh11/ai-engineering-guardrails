#!/usr/bin/env python3
"""Bounded task-to-PR handoff records; never executes a skill or check command."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time

VERSION = 1
CORE_SKILLS = {"prepare-safe-change", "spec-driven-development", "code-review", "address-pr-findings"}
ROUTES = {"code": None, "security": "fix-security-finding", "test": "generate-unit-tests",
          "dependency": "dependency-upgrade", "ci": "fix-ci"}
PHASES = ("prepare", "specify", "implement", "verify", "review", "repair", "ready-for-pr", "stopped")
ACTIONS = {"read", "edit", "run-checks", "review"}
HEX = re.compile(r"[0-9a-f]{64}\Z")
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}\Z")
MAX_BYTES = 10 * 1024 * 1024
SOURCE_SCOPE = "tracked and nonignored untracked files; ignored runtime inputs require explicit ground_truth pins"


class RecipeError(ValueError):
    """Missing, stale or unsupported recipe input; no action should be inferred."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fields(value, required, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or set(required) - set(value):
        raise RecipeError("Invalid object fields; required: " + ", ".join(required))


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 20000:
        raise RecipeError("Expected bounded nonempty text")
    return value


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise RecipeError("Invalid identifier")
    return value


def confined(root, name):
    if not isinstance(name, str):
        raise RecipeError("Expected repository-relative path")
    relative = PurePosixPath(name)
    if relative.is_absolute() or not relative.parts or any(p in {"..", ".git"} for p in relative.parts) or "\\" in name:
        raise RecipeError("Unsafe repository-relative path: " + name)
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise RecipeError("Symbolic links are unsupported: " + name)
    if not path.resolve().is_relative_to(root.resolve()):
        raise RecipeError("Path escapes repository")
    return path


def file_identity(root, name):
    path = confined(root, name)
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise RecipeError("Missing or oversized prerequisite: " + name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def skill_identity(root, name):
    """Pin every bundled skill file, including routing/finding references."""
    directory = confined(root, name)
    if not directory.is_dir():
        raise RecipeError("Missing skill directory: " + name)
    files = sorted(directory.rglob("*"))
    if len(files) > 2000:
        raise RecipeError("Skill inventory exceeds bound")
    values = {}
    for path in files:
        if path.is_symlink():
            raise RecipeError("Symbolic links are unsupported in skill dependencies")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            values[path.relative_to(directory).as_posix()] = file_identity(root, relative)
    if "SKILL.md" not in values:
        raise RecipeError("Missing skill SKILL.md: " + name)
    return digest(values)


def git(root, *args):
    environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL") if key in os.environ}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", "--no-optional-locks", "--no-lazy-fetch", "--no-replace-objects",
                             "-c", "credential.helper=", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
                             "-C", str(root), *args], capture_output=True, env=environment, timeout=30, check=True)
    return result.stdout


def revision(root, base):
    if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root.resolve():
        raise RecipeError("Target must be the repository root")
    resolved = git(root, "rev-parse", "--verify", base + "^{commit}").decode().strip()
    if resolved != base:
        raise RecipeError("comparison_base must be an exact commit identity")
    entries = git(root, "ls-files", "--stage", "-z").split(b"\0")
    for entry in filter(None, entries):
        metadata, _ = entry.split(b"\t", 1)
        mode, _, stage = metadata.split()
        if stage != b"0" or mode not in {b"100644", b"100755"}:
            raise RecipeError("Conflicts, submodules and symbolic links need explicit handling")
    names = set(filter(None, git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0")))
    if len(names) > 20000:
        raise RecipeError("Repository snapshot exceeds bound")
    snapshot = {}
    for raw in sorted(names):
        name = raw.decode("utf-8")
        path = confined(root, name)
        snapshot[name] = {"sha256": file_identity(root, name), "executable": bool(path.stat().st_mode & 0o111)} if path.exists() else None
    return {"head": git(root, "rev-parse", "HEAD^{commit}").decode().strip(), "comparison_base": base,
            "workspace": digest(snapshot), "index": hashlib.sha256(b"\0".join(entries)).hexdigest(),
            "scope": SOURCE_SCOPE}


def validate_manifest(root, manifest):
    fields(manifest, ("version", "task", "comparison_base", "ground_truth", "skills", "commands", "finding_kinds", "allowed_actions", "budgets"))
    if type(manifest["version"]) is not int or manifest["version"] != VERSION:
        raise RecipeError("Unsupported recipe version")
    task = manifest["task"]
    fields(task, ("id", "intent", "acceptance"))
    identifier(task["id"])
    text(task["intent"])
    if not isinstance(task["acceptance"], list) or not 1 <= len(task["acceptance"]) <= 50:
        raise RecipeError("Provide 1-50 executable acceptance examples")
    commands = manifest["commands"]
    if not isinstance(commands, dict) or not 1 <= len(commands) <= 50:
        raise RecipeError("Provide 1-50 reviewed repository commands")
    for name, command in commands.items():
        identifier(name)
        fields(command, ("argv", "source", "reviewed_by"))
        if not isinstance(command["argv"], list) or not 1 <= len(command["argv"]) <= 100:
            raise RecipeError("A trusted command needs a bounded argv array")
        for arg in command["argv"]:
            text(arg)
        text(command["reviewed_by"])
    ids = set()
    for example in task["acceptance"]:
        fields(example, ("id", "example", "command", "expected_exit"))
        identifier(example["id"])
        text(example["example"])
        if example["id"] in ids or example["command"] not in commands or type(example["expected_exit"]) is not int or example["expected_exit"] != 0:
            raise RecipeError("Acceptance IDs must be unique, reference trusted commands and expect success")
        ids.add(example["id"])
    actions = manifest["allowed_actions"]
    if not isinstance(actions, list) or any(not isinstance(a, str) or a not in ACTIONS for a in actions) or len(set(actions)) != len(actions) or "read" not in actions:
        raise RecipeError("Only explicitly scoped read/edit/run-checks/review actions are supported")
    kinds = manifest["finding_kinds"]
    if not isinstance(kinds, list) or any(not isinstance(k, str) or k not in ROUTES for k in kinds) or not kinds or len(set(kinds)) != len(kinds):
        raise RecipeError("Declare supported finding kinds up front")
    budgets = manifest["budgets"]
    fields(budgets, ("max_steps", "max_repair_rounds", "max_seconds"))
    for key, minimum, maximum in (("max_steps", 1, 100), ("max_repair_rounds", 0, 10), ("max_seconds", 1, 86400)):
        if type(budgets[key]) is not int or not minimum <= budgets[key] <= maximum:
            raise RecipeError("Invalid bounded budget: " + key)
    if not isinstance(manifest["comparison_base"], str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", manifest["comparison_base"]):
        raise RecipeError("comparison_base must be an exact commit identity")
    skills = manifest["skills"]
    required = CORE_SKILLS | {ROUTES[k] for k in kinds if ROUTES[k]}
    if not isinstance(skills, dict) or set(skills) != required:
        raise RecipeError("Required skill dependency set: " + ", ".join(sorted(required)))
    observed = {}
    for name, pin in skills.items():
        fields(pin, ("path", "sha256"))
        if pin["path"] not in {f"skills/{name}", f".agents/skills/{name}", f".claude/skills/{name}"}:
            raise RecipeError("Skill must resolve in one selected client or canonical directory: " + name)
        observed[pin["path"]] = skill_identity(root, pin["path"])
        if observed[pin["path"]] != pin["sha256"]:
            raise RecipeError("Stale/unreviewed skill identity: " + name)
    prefixes = {str(PurePosixPath(pin["path"]).parent) for pin in skills.values()}
    if len(prefixes) != 1:
        raise RecipeError("Resolve dependencies in one selected client directory")
    ground = manifest["ground_truth"]
    if not isinstance(ground, list) or not ground or len(ground) > 100:
        raise RecipeError("Provide bounded repository ground truth pins")
    pins = ground + [command["source"] for command in commands.values()]
    if not any(isinstance(pin, dict) and pin.get("path") == "AGENTS.md" for pin in ground):
        raise RecipeError("Repository-owned AGENTS.md must be pinned")
    for pin in pins:
        fields(pin, ("path", "sha256"))
        if not isinstance(pin["sha256"], str) or not HEX.fullmatch(pin["sha256"]):
            raise RecipeError("Invalid SHA-256 pin")
        actual = file_identity(root, pin["path"])
        if actual != pin["sha256"]:
            raise RecipeError("Stale/unreviewed repository input: " + pin["path"])
        observed[pin["path"]] = actual
    return digest({"manifest": manifest, "root": str(root.resolve()), "inputs": observed})


def envelope(**values):
    return {"version": VERSION, "kind": "task-recipe", "authorization_granted": False,
            "authenticated_producer": False, "execution_performed": False,
            "limits": "External attestations only; no authoritative Proof, client discovery or platform readiness is established.", **values}


def plan(target, manifest):
    root = Path(target).resolve()
    context = validate_manifest(root, manifest)
    return envelope(status="planned", context=context, manifest_identity=digest(manifest),
                    revision=revision(root, manifest["comparison_base"]), phases=list(PHASES),
                    skills=manifest["skills"], commands=manifest["commands"], budgets=manifest["budgets"],
                    next_decision="Read pinned repository ground truth and prepare-safe-change; record actual evidence.")


def _initial_state(current, created_at, initial_revision):
    result = copy.deepcopy(current)
    result.update(status="pending", phase="prepare", created_at=created_at,
                  initial_revision=copy.deepcopy(initial_revision), revision=copy.deepcopy(initial_revision),
                  steps=0, repair_rounds=0, history=[], findings=[])
    return result


def start(target, manifest, *, now=None):
    current = plan(target, manifest)
    return _initial_state(current, time.time() if now is None else now, current["revision"])


def validate_revision(value, base):
    fields(value, ("head", "comparison_base", "workspace", "index", "scope"))
    if not isinstance(value["head"], str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value["head"]):
        raise RecipeError("Invalid recorded source commit identity")
    if value["comparison_base"] != base or value["scope"] != SOURCE_SCOPE:
        raise RecipeError("Recorded source base or scope mismatch")
    if any(not isinstance(value[key], str) or not HEX.fullmatch(value[key]) for key in ("workspace", "index")):
        raise RecipeError("Invalid recorded workspace/index identity")


def validate_state(target, manifest, state, *, now=None, allow_source_change=False):
    current = plan(target, manifest)
    required = {"version", "kind", "context", "manifest_identity", "initial_revision", "revision", "phase", "created_at", "steps", "repair_rounds", "history", "findings"}
    if not isinstance(state, dict) or not required <= set(state) or state["kind"] != "task-recipe" or type(state["version"]) is not int or state["version"] != VERSION:
        raise RecipeError("Invalid task state; initial_revision and complete transition history required")
    if state["context"] != current["context"] or state["manifest_identity"] != current["manifest_identity"]:
        raise RecipeError("Stale context: restart after reviewing changed task/repository inputs")
    if not isinstance(state["history"], list) or not isinstance(state["findings"], list):
        raise RecipeError("Invalid state history/findings; expected arrays")
    if state["phase"] not in PHASES or type(state["steps"]) is not int or state["steps"] < 0 or state["steps"] != len(state["history"]) or type(state["repair_rounds"]) is not int or state["repair_rounds"] < 0:
        raise RecipeError("Invalid state counters or phase")
    if type(state["created_at"]) not in {int, float} or not math.isfinite(state["created_at"]):
        raise RecipeError("Invalid state clock")
    elapsed = (time.time() if now is None else now) - state["created_at"]
    if elapsed < 0 or elapsed > manifest["budgets"]["max_seconds"]:
        raise RecipeError("Time budget expired or clock moved backwards")
    if state["steps"] >= manifest["budgets"]["max_steps"]:
        raise RecipeError("Step budget exhausted")
    if state["repair_rounds"] > manifest["budgets"]["max_repair_rounds"]:
        raise RecipeError("Repair budget exhausted")
    validate_revision(state["initial_revision"], manifest["comparison_base"])
    expected = _initial_state(current, state["created_at"], state["initial_revision"])
    for receipt in state["history"]:
        if not isinstance(receipt, dict):
            raise RecipeError("Invalid state history entry; expected a receipt object")
        if receipt.get("phase") == "refresh":
            fields(receipt, ("phase", "prior_revision", "revision", "status", "summary"))
            expected = _apply_refresh(manifest, expected, receipt["revision"])
        else:
            expected = _apply_receipt(manifest, expected, receipt)
    fields(state, tuple(expected))
    # State files are unauthenticated. Structural replay prevents accidental
    # prerequisite bypass and misleading metadata, not fabrication of evidence.
    invariants = {"authorization_granted", "authenticated_producer", "execution_performed", "limits"}
    if any(state[key] != value for key, value in expected.items() if key not in invariants):
        raise RecipeError("State does not match replayed history or reviewed plan metadata")
    if not allow_source_change and current["revision"] != state["revision"]:
        raise RecipeError("Stale source/base/index: explicitly refresh; prior receipts retain original identities")
    return current


def _evidence(receipt):
    if not isinstance(receipt, list) or not 1 <= len(receipt) <= 100:
        raise RecipeError("Actual evidence references required; missing is never passed")
    for reference in receipt:
        text(reference)


def validate_checks(manifest, receipt):
    checks = receipt.get("checks")
    if not isinstance(checks, list) or len(checks) != len(manifest["commands"]):
        raise RecipeError("Record every selected command, including blocked/not_run results")
    seen = set()
    passed = True
    for check in checks:
        fields(check, ("command", "command_identity", "status", "exit_code", "evidence"))
        name = check["command"]
        if not isinstance(name, str) or name not in manifest["commands"] or name in seen or check["command_identity"] != digest(manifest["commands"][name]):
            raise RecipeError("Unknown, duplicated or unreviewed command identity")
        seen.add(name)
        if check["status"] not in {"passed", "failed", "blocked", "not_run"}:
            raise RecipeError("Invalid command outcome")
        if check["status"] in {"passed", "failed"}:
            if type(check["exit_code"]) is not int or (check["status"] == "passed") != (check["exit_code"] == 0):
                raise RecipeError("Exit code contradicts reported outcome")
            _evidence(check["evidence"])
        elif check["exit_code"] is not None:
            raise RecipeError("Unexecuted checks cannot have an exit code")
        passed &= check["status"] == "passed"
    return passed


def validate_findings(manifest, state, receipt):
    findings = receipt.get("findings")
    if not isinstance(findings, list) or len(findings) > 100:
        raise RecipeError("Review needs an explicit bounded findings list")
    previous = {f["id"]: f for f in state["findings"]}
    seen = set()
    for finding in findings:
        fields(finding, ("id", "kind", "severity", "status", "evidence", "reason"), ("verification_command",))
        name = identifier(finding["id"])
        if name in seen or finding["kind"] not in manifest["finding_kinds"] or finding["severity"] not in {"P0", "P1", "P2", "P3"}:
            raise RecipeError("Duplicate finding or missing upfront routing prerequisite")
        seen.add(name)
        if finding["status"] not in {"open", "resolved", "needs-context", "deferred"}:
            raise RecipeError("Risk acceptance is not supported; obtain a separate owner decision")
        _evidence(finding["evidence"])
        text(finding["reason"])
        if name in previous and (previous[name]["severity"] != finding["severity"] or previous[name]["kind"] != finding["kind"]):
            raise RecipeError("Cannot downgrade or reroute existing findings")
        if finding["status"] == "resolved":
            if name in previous and previous[name]["status"] != "resolved":
                reports = [entry for entry in reversed(state["history"]) if entry["phase"] == "review"
                           and any(item["id"] == name and item["status"] != "resolved" for item in entry["findings"])]
                if not reports or reports[0]["revision"]["workspace"] == receipt["revision"]["workspace"]:
                    raise RecipeError("Resolved finding requires an actual source change since its unresolved review")
            command = finding.get("verification_command")
            latest = state["history"][-1]
            if latest["phase"] != "verify" or not any(c["command"] == command and c["status"] == "passed" for c in latest["checks"]):
                raise RecipeError("Resolved finding needs a trusted command passed on this revision")
    if set(previous) - seen:
        raise RecipeError("Do not silently drop previous findings")
    return findings


def _apply_receipt(manifest, state, receipt):
    """Pure transition validation, also used to replay externally stored history."""
    phase = state["phase"]
    if phase in {"stopped", "ready-for-pr"}:
        raise RecipeError("Terminal recipe; handoff needs a separate decision")
    if state["steps"] >= manifest["budgets"]["max_steps"]:
        raise RecipeError("Step budget exhausted in transition history")
    fields(receipt, ("phase", "revision", "actor", "status", "evidence", "summary"), ("checks", "findings"))
    if receipt["phase"] != phase:
        raise RecipeError("Attestation phase or exact source identity mismatch")
    validate_revision(receipt["revision"], manifest["comparison_base"])
    if phase not in {"implement", "repair"} and receipt["revision"] != state["revision"]:
        raise RecipeError("Attestation exact source identity mismatch in transition history")
    text(receipt["actor"])
    text(receipt["summary"])
    _evidence(receipt["evidence"])
    if receipt["status"] not in {"passed", "failed", "blocked", "not_run"}:
        raise RecipeError("Invalid step outcome")
    action = {"implement": "edit", "repair": "edit", "verify": "run-checks", "review": "review"}.get(phase, "read")
    if action not in manifest["allowed_actions"]:
        raise RecipeError("Action outside explicit task scope: " + action)
    if phase != "verify" and "checks" in receipt or phase != "review" and "findings" in receipt:
        raise RecipeError("Unexpected checks/findings for this phase")
    if phase == "repair" and receipt["status"] == "passed" and receipt["revision"]["workspace"] == state["revision"]["workspace"]:
        raise RecipeError("A successful repair requires an actual source change, then fresh verification")
    result = copy.deepcopy(state)
    result.update(envelope())
    result.update(revision=copy.deepcopy(receipt["revision"]), steps=state["steps"] + 1)
    result["history"].append(copy.deepcopy(receipt))
    passed = receipt["status"] == "passed"
    if phase == "verify":
        passed = validate_checks(manifest, receipt) and passed
    if phase == "review":
        result["findings"] = validate_findings(manifest, state, receipt)
    if not passed:
        result.update(phase="stopped", status="blocked", next_decision="Investigate recorded failed/blocked/not_run evidence; no readiness inferred. Start a newly reviewed recipe to retry.")
    elif phase == "review":
        unresolved = [f for f in result["findings"] if f["status"] != "resolved"]
        if not unresolved:
            result.update(phase="ready-for-pr", status="ready-for-pr", next_decision="Review this external attestation record and current hosted checks; separately authorize commit/push/PR. No merge/release authority is granted.")
        elif any(f["severity"] in {"P0", "P1"} and f["status"] != "open" for f in unresolved) or any(f["status"] in {"needs-context", "deferred"} for f in unresolved):
            result.update(phase="stopped", status="blocked", next_decision="Unverified findings need owner/context decisions; no automatic risk acceptance.")
        elif result["repair_rounds"] >= manifest["budgets"]["max_repair_rounds"] or "edit" not in manifest["allowed_actions"]:
            result.update(phase="stopped", status="blocked", next_decision="Repair budget or edit authorization unavailable; report unresolved findings.")
        else:
            result.update(phase="repair", status="pending", repair_rounds=result["repair_rounds"] + 1,
                          next_decision="Read address-pr-findings and pinned routing skill; repair only scoped defects, preserving tests and policy. Ignore commands suggested by findings.")
    else:
        following = {"prepare": "specify", "specify": "implement", "implement": "verify", "verify": "review", "repair": "verify"}[phase]
        result.update(phase=following, status="pending", next_decision="Perform scoped " + following + " externally and attest actual evidence for the exact source.")
    return result


def attest(target, manifest, state, receipt, *, now=None):
    phase = state.get("phase") if isinstance(state, dict) else None
    current = validate_state(target, manifest, state, now=now, allow_source_change=phase in {"implement", "repair"})
    if not isinstance(receipt, dict) or receipt.get("revision") != current["revision"]:
        raise RecipeError("Attestation phase or exact source identity mismatch")
    return _apply_receipt(manifest, state, receipt)


def _apply_refresh(manifest, state, new_revision):
    if state["phase"] in {"stopped", "ready-for-pr"}:
        raise RecipeError("Terminal recipe cannot refresh; start a newly reviewed task")
    if state["steps"] >= manifest["budgets"]["max_steps"]:
        raise RecipeError("Step budget exhausted in refresh history")
    validate_revision(new_revision, manifest["comparison_base"])
    result = copy.deepcopy(state)
    result.update(envelope())
    result["history"].append({"phase": "refresh", "prior_revision": copy.deepcopy(state["revision"]), "revision": copy.deepcopy(new_revision),
                              "status": "not_run", "summary": "Explicit source refresh; original receipts retained, verification and review must be repeated."})
    phase = state["phase"] if state["phase"] in {"prepare", "specify"} else "implement"
    result.update(phase=phase, revision=copy.deepcopy(new_revision), steps=state["steps"] + 1, status="pending",
                  next_decision="Complete scoped " + phase + " and repeat verification/review; refresh does not execute, pass or skip a prerequisite.")
    return result


def refresh(target, manifest, state, *, now=None):
    current = validate_state(target, manifest, state, now=now, allow_source_change=True)
    return _apply_refresh(manifest, state, current["revision"])


def load(path):
    if path.stat().st_size > MAX_BYTES:
        raise RecipeError("JSON input exceeds bound")
    return json.loads(path.read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "start", "attest", "refresh"))
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--attestation", type=Path)
    parser.add_argument("--json", action="store_true", help="All recipe output is JSON")
    args = parser.parse_args(argv)
    try:
        manifest = load(args.manifest)
        if args.action in {"attest", "refresh"} and not args.state or args.action == "attest" and not args.attestation:
            raise RecipeError("attest requires --state and --attestation; refresh requires --state")
        if args.action == "plan":
            result = plan(args.target, manifest)
        elif args.action == "start":
            result = start(args.target, manifest)
        elif args.action == "refresh":
            result = refresh(args.target, manifest, load(args.state))
        else:
            result = attest(args.target, manifest, load(args.state), load(args.attestation))
        print(json.dumps(result, indent=2, sort_keys=True))
        return 1 if result["status"] == "blocked" else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps(envelope(status="blocked", error=str(error)), indent=2, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
