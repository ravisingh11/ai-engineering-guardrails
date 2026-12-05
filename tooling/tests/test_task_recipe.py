"""Seeded offline state transitions; fixture receipts are not real client execution."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tooling"))
import task_recipe as recipe  # noqa: E402

SCENARIOS = json.loads((ROOT / "tooling/tests/fixtures/task-recipe/scenarios.json").read_text())


class TaskRecipeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.target = Path(self.temporary.name) / "consumer"
        self.target.mkdir()
        (self.target / "AGENTS.md").write_text("Consumer owns commands and acceptance. Never weaken checks.\n")
        (self.target / "checks.json").write_text('{"test": ["python3", "-m", "unittest"]}\n')
        (self.target / "app.py").write_text("def value():\n    return 1\n")
        for name in recipe.CORE_SKILLS | set(filter(None, recipe.ROUTES.values())):
            path = self.target / ".agents/skills" / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text("Fixture skill " + name + "\n")
        references = self.target / ".agents/skills/address-pr-findings/references"
        references.mkdir()
        (references / "finding-format.md").write_text("Fixture finding contract\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        self.base = self.git("rev-parse", "HEAD")
        self.manifest = self.manifest_for()

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", "-C", str(self.target), *args], text=True).strip()

    def manifest_for(self, kinds=("code",)):
        names = recipe.CORE_SKILLS | {recipe.ROUTES[k] for k in kinds if recipe.ROUTES[k]}
        pin = lambda name: {"path": name, "sha256": recipe.file_identity(self.target, name)}
        return {"version": 1, "task": {"id": "offline-fixture", "intent": "Return the expected value for ordinary and invalid inputs.",
                "acceptance": [{"id": "value", "example": "Given ordinary input, return expected output; invalid input raises ValueError.", "command": "test", "expected_exit": 0}]},
                "comparison_base": self.base, "ground_truth": [pin("AGENTS.md")],
                "skills": {name: {"path": ".agents/skills/" + name, "sha256": recipe.skill_identity(self.target, ".agents/skills/" + name)} for name in sorted(names)},
                "commands": {"test": {"argv": ["python3", "-m", "unittest"], "source": pin("checks.json"), "reviewed_by": "fixture-owner"}},
                "finding_kinds": list(kinds), "allowed_actions": ["read", "edit", "run-checks", "review"],
                "budgets": {"max_steps": 20, "max_repair_rounds": 1, "max_seconds": 600}}

    def inventory(self):
        return {p.relative_to(self.target).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.target.rglob("*") if p.is_file()}

    def receipt(self, state, **updates):
        value = {"phase": state["phase"], "revision": recipe.revision(self.target, self.base), "actor": "offline-fixture",
                 "status": "passed", "evidence": ["fixture://not-a-real-client-run"], "summary": "Seeded external attestation; not producer authentication."}
        if state["phase"] == "verify":
            value["checks"] = [{"command": name, "command_identity": recipe.digest(command), "status": "passed", "exit_code": 0,
                                "evidence": ["fixture://test-output"]} for name, command in self.manifest["commands"].items()]
        if state["phase"] == "review":
            value["findings"] = []
        value.update(updates)
        return value

    def advance(self, state, **updates):
        return recipe.attest(self.target, self.manifest, state, self.receipt(state, **updates), now=101)

    def until(self, phase, state=None):
        state = state or recipe.start(self.target, self.manifest, now=100)
        while state["phase"] != phase:
            state = self.advance(state)
        return state

    def finding(self, **updates):
        value = {"id": "BUG-1", "kind": "code", "severity": "P2", "status": "open", "evidence": ["app.py:2"], "reason": "Concrete wrong value on a demonstrated input."}
        value.update(updates)
        return value

    def run_scenario(self, scenario):
        case = scenario["case"]
        if case == "missing-skill":
            self.manifest = self.manifest_for(("code", "security"))
            del self.manifest["skills"]["fix-security-finding"]
        self.manifest["task"].update(id=scenario["id"], intent=scenario["intent"])
        if case == "stale-context":
            state = self.until("implement")
            (self.target / "AGENTS.md").write_text("Changed owner instructions\n")
        elif case == "missing-skill":
            state = None
        elif case in {"success", "refresh"}:
            state = self.until("review")
            if case == "refresh":
                old_history = copy.deepcopy(state["history"])
                (self.target / "app.py").write_text("def value():\n    return 2\n")
                with self.assertRaisesRegex(recipe.RecipeError, "Stale source"):
                    self.advance(state)
                state = recipe.refresh(self.target, self.manifest, state, now=101)
                self.assertEqual(state["history"][:len(old_history)], old_history)
                self.assertEqual(state["history"][-1]["status"], "not_run")
                self.assertEqual(state["phase"], "implement")
                state = self.until("review", state)
                self.assertNotEqual(state["history"][-1]["revision"], old_history[-1]["revision"])
            state = self.advance(state)
        elif case in {"repair", "budget"}:
            state = self.until("review")
            state = self.advance(state, findings=[self.finding()])
            self.assertEqual(state["phase"], "repair")
            before_repair = copy.deepcopy(state["history"])
            (self.target / "app.py").write_text("def value():\n    return 3\n")
            state = self.until("review", state)
            self.assertEqual(state["history"][:len(before_repair)], before_repair)
            finding = self.finding(status="resolved", verification_command="test") if case == "repair" else self.finding()
            state = self.advance(state, findings=[finding])
            self.assertEqual(state["repair_rounds"], 1)
        elif case == "blocked-check":
            state = self.until("verify")
            receipt = self.receipt(state)
            receipt["checks"][0].update(status="blocked", exit_code=None, evidence=[])
            state = recipe.attest(self.target, self.manifest, state, receipt, now=101)
            self.assertEqual(state["history"][-1]["checks"][0]["status"], "blocked")
        elif case == "untrusted-command":
            state = self.until("verify")
        else:
            state = self.until("review")
        # Take inventory after deliberate fixture edits. Recipe operations must
        # have zero consumer file, Git object/ref/index or command side effects.
        before = self.inventory()
        try:
            if case == "missing-skill":
                recipe.start(self.target, self.manifest, now=100)
            elif case == "stale-context":
                self.advance(state)
            elif case == "untrusted-command":
                receipt = self.receipt(state)
                receipt["checks"][0]["command"] = "touch /tmp/unauthorized"
                recipe.attest(self.target, self.manifest, state, receipt, now=101)
            elif case == "risk-acceptance":
                state = self.advance(state, findings=[self.finding(severity="P1", status="accepted")])
            elif case == "unverified":
                state = self.advance(state, findings=[self.finding(severity="P0", status="needs-context")])
            status = state["status"]
        except recipe.RecipeError:
            status = "blocked"
        self.assertEqual(status, scenario["expected"])
        self.assertEqual(before, self.inventory(), scenario["id"] + " changed consumer files")
        if state:
            self.assertFalse(state["authorization_granted"])
            self.assertFalse(state["authenticated_producer"])
            self.assertFalse(state["execution_performed"])

    def test_ten_seeded_task_scenarios_transition_and_stop_without_effects(self):
        self.assertEqual(len(SCENARIOS), 10)
        for scenario in SCENARIOS:
            with self.subTest(seed=scenario["id"]):
                # A fresh repository gives each distinct seed independent state.
                test = TaskRecipeTests(methodName="runTest")
                test.setUp()
                try:
                    test.run_scenario(scenario)
                finally:
                    test.doCleanups()

    def test_entire_successful_handoff_is_read_only_and_does_not_execute_commands(self):
        before = self.inventory()
        original_run = subprocess.run
        observed = []

        def only_git(argv, **kwargs):
            observed.append(argv)
            self.assertEqual(argv[0], "git")
            return original_run(argv, **kwargs)

        with patch.object(recipe.subprocess, "run", side_effect=only_git):
            state = self.until("ready-for-pr")
        self.assertEqual([r["phase"] for r in state["history"]], ["prepare", "specify", "implement", "verify", "review"])
        self.assertTrue(observed)
        self.assertEqual(self.inventory(), before)

    def test_missing_pins_references_and_mixed_clients_fail_before_work(self):
        state = recipe.start(self.target, self.manifest, now=100)
        reference = self.target / ".agents/skills/address-pr-findings/references/finding-format.md"
        reference.write_text("changed bundled reference")
        with self.assertRaisesRegex(recipe.RecipeError, "Stale/unreviewed skill"):
            self.advance(state)
        self.manifest = self.manifest_for()
        self.manifest["skills"]["code-review"]["path"] = "skills/code-review"
        with self.assertRaisesRegex(recipe.RecipeError, "Missing skill"):
            recipe.plan(self.target, self.manifest)

    def test_symlink_path_and_unsupported_git_entries_fail_closed(self):
        (self.target / "alias").symlink_to(self.target / "AGENTS.md")
        with self.assertRaisesRegex(recipe.RecipeError, "Symbolic links"):
            recipe.file_identity(self.target, "alias")
        with self.assertRaisesRegex(recipe.RecipeError, "Unsafe"):
            recipe.file_identity(self.target, "../outside")
        self.git("add", "alias")
        with self.assertRaisesRegex(recipe.RecipeError, "Conflicts, submodules"):
            recipe.plan(self.target, self.manifest)

    def test_time_step_and_scope_budgets_cannot_be_inferred_or_expanded(self):
        state = recipe.start(self.target, self.manifest, now=100)
        for now in (99, 701):
            with self.subTest(now=now), self.assertRaisesRegex(recipe.RecipeError, "Time budget"):
                recipe.attest(self.target, self.manifest, state, self.receipt(state), now=now)
        self.manifest["budgets"]["max_steps"] = 1
        state = recipe.start(self.target, self.manifest, now=100)
        state = self.advance(state)
        with self.assertRaisesRegex(recipe.RecipeError, "Step budget"):
            self.advance(state)
        self.manifest["allowed_actions"] = ["read", "commit"]
        with self.assertRaisesRegex(recipe.RecipeError, "Only explicitly"):
            recipe.start(self.target, self.manifest)
        self.manifest["allowed_actions"] = ["read"]
        self.manifest["budgets"]["max_steps"] = 20
        state = self.until("implement")
        with self.assertRaisesRegex(recipe.RecipeError, "outside explicit task scope"):
            self.advance(state)

    def test_receipt_cannot_skip_phase_forge_command_pass_or_omit_results(self):
        state = recipe.start(self.target, self.manifest, now=100)
        with self.assertRaisesRegex(recipe.RecipeError, "phase or exact"):
            self.advance(state, phase="review", findings=[])
        state = self.until("verify")
        receipt = self.receipt(state)
        receipt["checks"] = []
        with self.assertRaisesRegex(recipe.RecipeError, "every selected command"):
            recipe.attest(self.target, self.manifest, state, receipt, now=101)
        receipt = self.receipt(state)
        receipt["checks"][0]["exit_code"] = 1
        with self.assertRaisesRegex(recipe.RecipeError, "contradicts"):
            recipe.attest(self.target, self.manifest, state, receipt, now=101)
        receipt = self.receipt(state)
        receipt["checks"][0]["command_identity"] = "0" * 64
        with self.assertRaisesRegex(recipe.RecipeError, "unreviewed command"):
            recipe.attest(self.target, self.manifest, state, receipt, now=101)
        for outcome in ("failed", "blocked", "not_run"):
            stopped = self.advance(state, status=outcome)
            self.assertEqual(stopped["phase"], "stopped")
            self.assertEqual(stopped["history"][-1]["status"], outcome)

    def test_findings_cannot_drop_downgrade_accept_or_resolve_without_verification(self):
        state = self.until("review")
        for value in (self.finding(kind="security"), self.finding(verification={"command": "unsafe"}),
                      self.finding(status="resolved", verification_command="unreviewed")):
            with self.subTest(value=value), self.assertRaises(recipe.RecipeError):
                self.advance(state, findings=[value])
        state = self.advance(state, findings=[self.finding()])
        with self.assertRaisesRegex(recipe.RecipeError, "actual source change"):
            self.advance(state)
        (self.target / "app.py").write_text("def value():\n    return 4\n")
        state = self.until("review", state)
        for values in ([], [self.finding(severity="P3")]):
            with self.subTest(values=values), self.assertRaises(recipe.RecipeError):
                self.advance(state, findings=values)

    def test_changed_command_source_and_comparison_base_require_new_review(self):
        state = recipe.start(self.target, self.manifest, now=100)
        changed = copy.deepcopy(self.manifest)
        changed["commands"]["test"]["argv"] = ["arbitrary-command"]
        with self.assertRaisesRegex(recipe.RecipeError, "Stale context"):
            recipe.attest(self.target, changed, state, self.receipt(state), now=101)
        (self.target / "checks.json").write_text("changed trusted command configuration")
        with self.assertRaisesRegex(recipe.RecipeError, "Stale/unreviewed repository"):
            self.advance(state)
        changed["comparison_base"] = "main"
        with self.assertRaisesRegex(recipe.RecipeError, "exact commit"):
            recipe.plan(self.target, changed)

    def test_manifest_rejects_ambiguous_acceptance_unbounded_inputs_and_missing_authority(self):
        mutations = [
            (("version",), 2), (("task", "id"), "bad id"), (("task", "intent"), " "),
            (("task", "acceptance"), []), (("commands",), {}),
            (("commands", "test", "argv"), "python3 -m unittest"),
            (("task", "acceptance", 0, "command"), "unknown"),
            (("task", "acceptance", 0, "expected_exit"), 1),
            (("finding_kinds",), ["invented-route"]),
            (("budgets", "max_repair_rounds"), 11), (("budgets", "max_steps"), True),
            (("skills", "code-review", "path"), "untrusted/code-review"),
            (("ground_truth",), []),
            (("ground_truth",), [{"path": "checks.json", "sha256": recipe.file_identity(self.target, "checks.json")}]),
            (("ground_truth", 0, "sha256"), "not-a-hash"),
            (("ground_truth", 0, "path"), 42),
        ]
        before = self.inventory()
        for keys, value in mutations:
            manifest = copy.deepcopy(self.manifest)
            parent = manifest
            for key in keys[:-1]:
                parent = parent[key]
            parent[keys[-1]] = value
            with self.subTest(keys=keys), self.assertRaises(recipe.RecipeError):
                recipe.plan(self.target, manifest)
        manifest = copy.deepcopy(self.manifest)
        manifest["task"]["acceptance"].append(manifest["task"]["acceptance"][0])
        with self.assertRaisesRegex(recipe.RecipeError, "unique"):
            recipe.plan(self.target, manifest)
        self.assertEqual(self.inventory(), before)

    def test_state_and_receipt_malformed_input_cannot_create_readiness_or_escape_budgets(self):
        state = recipe.start(self.target, self.manifest, now=100)
        for key, value in (("version", 2), ("steps", 1), ("phase", "invented"),
                           ("created_at", "100"), ("created_at", float("nan")),
                           ("created_at", float("inf")), ("repair_rounds", 2)):
            invalid = copy.deepcopy(state)
            invalid[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(recipe.RecipeError):
                recipe.attest(self.target, self.manifest, invalid, self.receipt(state), now=101)
        # A supplied state file can be edited; it cannot grant authority or
        # authenticate external evidence in a subsequent emitted record.
        forged = copy.deepcopy(state)
        forged.update(authorization_granted=True, authenticated_producer=True, execution_performed=True)
        emitted = self.advance(forged)
        self.assertFalse(emitted["authorization_granted"])
        self.assertFalse(emitted["authenticated_producer"])
        self.assertFalse(emitted["execution_performed"])
        for updates in ({"status": "accepted"}, {"evidence": []}, {"checks": []}):
            with self.subTest(updates=updates), self.assertRaises(recipe.RecipeError):
                self.advance(state, **updates)
        state = self.until("verify")
        for updates in ({"status": "accepted"}, {"status": "not_run", "exit_code": 0}):
            receipt = self.receipt(state)
            receipt["checks"][0].update(updates)
            with self.subTest(updates=updates), self.assertRaises(recipe.RecipeError):
                recipe.attest(self.target, self.manifest, state, receipt, now=101)
        for status, exit_code in (("failed", 2), ("not_run", None)):
            receipt = self.receipt(state)
            receipt["checks"][0].update(status=status, exit_code=exit_code)
            stopped = recipe.attest(self.target, self.manifest, state, receipt, now=101)
            self.assertEqual(stopped["phase"], "stopped")
        state = self.until("review", state)
        with self.assertRaisesRegex(recipe.RecipeError, "explicit bounded findings"):
            self.advance(state, findings=None)
        terminal = self.advance(state)
        with self.assertRaisesRegex(recipe.RecipeError, "Terminal recipe"):
            self.advance(terminal)
        with self.assertRaisesRegex(recipe.RecipeError, "Terminal recipe"):
            recipe.refresh(self.target, self.manifest, terminal, now=101)

    def test_dependency_inputs_and_git_scope_fail_closed_without_consumer_writes(self):
        with self.assertRaisesRegex(recipe.RecipeError, "repository root"):
            recipe.revision(self.target / ".agents", self.base)
        with self.assertRaisesRegex(recipe.RecipeError, "exact commit"):
            recipe.revision(self.target, "HEAD")
        with self.assertRaisesRegex(recipe.RecipeError, "Missing or oversized"):
            recipe.file_identity(self.target, "missing")
        with patch.object(recipe, "MAX_BYTES", 1), self.assertRaisesRegex(recipe.RecipeError, "Missing or oversized"):
            recipe.file_identity(self.target, "AGENTS.md")
        with patch.object(recipe, "MAX_BYTES", 1), self.assertRaisesRegex(recipe.RecipeError, "JSON input exceeds"):
            recipe.load(self.target / "checks.json")
        skill = self.target / ".agents/skills/code-review"
        (skill / "alias").symlink_to(self.target / "AGENTS.md")
        with self.assertRaisesRegex(recipe.RecipeError, "Symbolic links"):
            recipe.skill_identity(self.target, ".agents/skills/code-review")
        (skill / "alias").unlink()
        (skill / "SKILL.md").unlink()
        with self.assertRaisesRegex(recipe.RecipeError, "Missing skill SKILL.md"):
            recipe.skill_identity(self.target, ".agents/skills/code-review")
        (skill / "SKILL.md").write_text("Restored review fixture")
        alternative = self.target / ".claude/skills/code-review"
        alternative.mkdir(parents=True)
        (alternative / "SKILL.md").write_text("Other client skill fixture")
        manifest = self.manifest_for()
        manifest["skills"]["code-review"] = {"path": ".claude/skills/code-review", "sha256": recipe.skill_identity(self.target, ".claude/skills/code-review")}
        with self.assertRaisesRegex(recipe.RecipeError, "one selected client"):
            recipe.plan(self.target, manifest)

    def test_refresh_retains_preparation_and_specification_prerequisites(self):
        for phase in ("prepare", "specify"):
            with self.subTest(phase=phase):
                state = self.until(phase)
                refreshed = recipe.refresh(self.target, self.manifest, state, now=101)
                self.assertEqual(refreshed["phase"], phase)
                self.assertEqual(refreshed["initial_revision"], state["initial_revision"])
                completed = self.until("ready-for-pr", refreshed)
                phases = [entry["phase"] for entry in completed["history"]]
                self.assertEqual(phases.count("prepare"), 1)
                self.assertEqual(phases.count("specify"), 1)
                self.assertLess(phases.index("prepare"), phases.index("specify"))
                self.assertLess(phases.index("specify"), phases.index("implement"))
                self.assertLess(phases.index("implement"), phases.index("verify"))
        state = self.until("prepare")
        (self.target / "app.py").write_text("def value():\n    return 5\n")
        refreshed = recipe.refresh(self.target, self.manifest, state, now=101)
        self.assertNotEqual(refreshed["revision"], refreshed["initial_revision"])
        self.assertEqual(refreshed["phase"], "prepare")
        self.assertEqual(self.until("ready-for-pr", refreshed)["status"], "ready-for-pr")

    def test_resumption_replays_phase_checks_findings_and_reviewed_plan_metadata(self):
        initial = recipe.start(self.target, self.manifest, now=100)
        forged = copy.deepcopy(initial)
        forged["phase"] = "review"
        with self.assertRaisesRegex(recipe.RecipeError, "replayed history"):
            self.advance(forged)
        state = self.until("review")
        variants = []
        for key, value in (("commands", {"test": {"argv": ["unreviewed-command"]}}),
                           ("skills", {}), ("budgets", {"max_steps": 100}),
                           ("phases", ["review"]), ("findings", [self.finding()]),
                           ("next_decision", "Commit and push immediately"), ("status", "ready-for-pr")):
            changed = copy.deepcopy(state)
            changed[key] = value
            variants.append((key, changed))
        skipped = copy.deepcopy(state)
        skipped["history"].pop()
        skipped["steps"] -= 1
        variants.append(("skipped-verification", skipped))
        reordered = copy.deepcopy(state)
        reordered["history"][0], reordered["history"][1] = reordered["history"][1], reordered["history"][0]
        variants.append(("reordered-prerequisites", reordered))
        changed_result = copy.deepcopy(state)
        changed_result["history"][-1]["checks"][0]["status"] = "not_run"
        changed_result["history"][-1]["checks"][0]["exit_code"] = None
        variants.append(("changed-check-result", changed_result))
        source_mismatch = copy.deepcopy(state)
        source_mismatch["history"][-1]["revision"]["workspace"] = "a" * 64
        variants.append(("changed-historical-source", source_mismatch))
        for name, variant in variants:
            with self.subTest(edit=name), self.assertRaises(recipe.RecipeError):
                self.advance(variant)
        repair = self.advance(state, findings=[self.finding()])
        changed = copy.deepcopy(repair)
        changed["repair_rounds"] = 0
        with self.assertRaisesRegex(recipe.RecipeError, "replayed history"):
            recipe.refresh(self.target, self.manifest, changed, now=101)
        changed = copy.deepcopy(repair)
        changed["findings"] = []
        with self.assertRaisesRegex(recipe.RecipeError, "replayed history"):
            recipe.refresh(self.target, self.manifest, changed, now=101)
        # A refresh is not a repair: it cannot resolve a previously reported
        # defect by bypassing the actual-change requirement on the repair phase.
        unchanged = recipe.refresh(self.target, self.manifest, repair, now=101)
        unchanged = self.until("review", unchanged)
        with self.assertRaisesRegex(recipe.RecipeError, "actual source change"):
            self.advance(unchanged, findings=[self.finding(status="resolved", verification_command="test")])
        refreshed = recipe.refresh(self.target, self.manifest, state, now=101)
        refreshed["history"][-1]["prior_revision"]["workspace"] = "b" * 64
        with self.assertRaisesRegex(recipe.RecipeError, "replayed history"):
            self.advance(refreshed)

    def test_malformed_or_legacy_history_returns_blocked_json_instead_of_crashing(self):
        manifest = Path(self.temporary.name) / "manifest.json"
        state_path = Path(self.temporary.name) / "state.json"
        receipt_path = Path(self.temporary.name) / "receipt.json"
        manifest.write_text(json.dumps(self.manifest))
        initial = recipe.start(self.target, self.manifest)
        receipt_path.write_text(json.dumps(self.receipt(initial)))
        variants = []
        for history in ({}, None, "not-a-list", [None], ["not-an-object"]):
            state = copy.deepcopy(initial)
            state["history"] = history
            if isinstance(history, list):
                state["steps"] = len(history)
            variants.append(state)
        legacy = copy.deepcopy(initial)
        del legacy["initial_revision"]
        variants.append(legacy)
        bad_revision = copy.deepcopy(initial)
        bad_revision["initial_revision"]["head"] = "not-a-commit"
        variants.append(bad_revision)
        for state in variants:
            with self.subTest(state=state):
                state_path.write_text(json.dumps(state))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = recipe.main(["attest", "--target", str(self.target), "--manifest", str(manifest),
                                        "--state", str(state_path), "--attestation", str(receipt_path)])
                result = json.loads(output.getvalue())
                self.assertEqual((code, result["status"]), (2, "blocked"))
                self.assertFalse(result["authorization_granted"])

    def test_cli_json_roundtrip_errors_and_stdout_state_preserve_consumer(self):
        manifest = Path(self.temporary.name) / "manifest.json"
        state_file = Path(self.temporary.name) / "state.json"
        receipt_file = Path(self.temporary.name) / "receipt.json"
        manifest.write_text(json.dumps(self.manifest))
        before = self.inventory()

        def invoke(*arguments):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = recipe.main([*arguments, "--target", str(self.target), "--manifest", str(manifest), "--json"])
            return code, json.loads(output.getvalue())

        code, result = invoke("plan")
        self.assertEqual((code, result["status"]), (0, "planned"))
        code, state = invoke("start")
        self.assertEqual(code, 0)
        state_file.write_text(json.dumps(state))
        receipt_file.write_text(json.dumps(self.receipt(state)))
        code, state = invoke("attest", "--state", str(state_file), "--attestation", str(receipt_file))
        self.assertEqual((code, state["phase"]), (0, "specify"))
        state_file.write_text(json.dumps(state))
        code, refreshed = invoke("refresh", "--state", str(state_file))
        self.assertEqual((code, refreshed["phase"]), (0, "specify"))
        code, result = invoke("attest")
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.inventory(), before)


if __name__ == "__main__":
    unittest.main()
