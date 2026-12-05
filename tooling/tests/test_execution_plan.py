from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tooling"))
import checkpoints  # noqa: E402


class ExecutionGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / "repo"
        self.target.mkdir()
        shutil.copytree(ROOT / ".proof", self.target / ".proof", ignore=shutil.ignore_patterns("__pycache__"))
        (self.target / ".proof/commands.json").write_text(json.dumps({"version": 1, "setup": "unprinted setup value", "commands": {"unit-tests": "unprinted command value"}}))
        (self.target / "app.py").write_text("safe = True\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.target), *args], text=True).strip()

    def graph(self, checkpoint="pr", base=None):
        return checkpoints.plan(self.target, checkpoint, graph=True, base_ref=base or self.base)["execution_graph"]

    def test_graph_is_read_only_stable_and_has_closed_acyclic_dependencies_and_unknown_costs(self):
        before = {str(p.relative_to(self.target)): p.read_bytes() for p in self.target.rglob("*") if p.is_file()}
        with patch.dict(os.environ, {"PROOF_SETUP_COMMAND": "private environment value", "PROOF_UNIT_TEST_COMMAND": "private test command"}):
            graph = self.graph()
        self.assertEqual(graph, self.graph())
        self.assertEqual(graph["comparison_base"], self.base)
        self.assertTrue(graph["read_only"])
        self.assertFalse(graph["authorization_granted"])
        self.assertFalse(graph["authenticated_producer"])
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(len(nodes), len(graph["nodes"]))
        visiting, done = set(), set()

        def visit(identifier):
            self.assertNotIn(identifier, visiting)
            if identifier in done:
                return
            visiting.add(identifier)
            node = nodes[identifier]
            self.assertIsNone(node["cost"]["estimate"])
            for dependency in node["depends_on"]:
                visit(dependency)
            visiting.remove(identifier)
            done.add(identifier)

        for identifier in nodes:
            visit(identifier)
        unit = nodes["check:unit-tests:repository-unit-tests"]
        self.assertTrue(unit["configured_command_in_base"])
        self.assertEqual(unit["scope"]["kind"], "repository")
        self.assertIn("unsupported", unit["scope"]["test_selection"])
        self.assertIn("setup:unit-tests:repository-unit-tests", unit["depends_on"])
        self.assertNotIn("unprinted", json.dumps(graph))
        self.assertNotIn("private", json.dumps(graph))
        self.assertEqual({str(p.relative_to(self.target)): p.read_bytes() for p in self.target.rglob("*") if p.is_file()}, before)

    def test_supplemental_roles_and_credential_names_remain_planning_metadata(self):
        path = self.target / ".proof/providers.yaml"
        value = json.loads(path.read_text())
        value["selections"]["deep-sast"]["supplemental"] = ["snyk-code"]
        path.write_text(json.dumps(value))
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "explicit supplemental provider")
        # Candidate executable replacements must never be imported by planning.
        (self.target / ".proof/evaluate.py").write_text("raise AssertionError('candidate helper executed')")
        with patch.dict(os.environ, {"SNYK_TOKEN": "secret value must stay private"}):
            graph = self.graph(base="HEAD")
        nodes = {node["id"]: node for node in graph["nodes"]}
        supplemental = nodes["check:deep-sast:snyk-code"]
        self.assertEqual(supplemental["role"], "supplemental")
        self.assertFalse(supplemental["local_scan_supported"])
        self.assertEqual(nodes["check:deep-sast:github-codeql"]["role"], "authoritative")
        self.assertIn("SNYK_TOKEN", nodes["prerequisites:deep-sast:snyk-code"]["credential_names"])
        self.assertNotIn("secret value", json.dumps(graph))

    def test_candidate_policy_cannot_remove_base_selected_producers_even_for_docs_only_change(self):
        original = self.graph()
        policy = self.target / ".proof/policy.yaml"
        value = json.loads(policy.read_text())
        value["overrides"]["change"]["unit-tests"] = "not_activated"
        policy.write_text(json.dumps(value))
        (self.target / "README.md").write_text("documentation only\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "candidate downgrade")
        changed = self.graph()
        self.assertEqual([n for n in changed["nodes"] if n["kind"] == "producer"], [n for n in original["nodes"] if n["kind"] == "producer"])
        self.assertFalse(changed["routing"]["path_based_skips"])
        # Positive control: explicitly selecting that new base changes selection.
        new_base_graph = self.graph(base="HEAD")
        self.assertNotIn("check:unit-tests:repository-unit-tests", {n["id"] for n in new_base_graph["nodes"]})

    def test_independent_provenance_prerequisites_follow_committed_base_adoption(self):
        workflow = self.target / ".github/workflows/artifact-provenance.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text("name: Independent provenance fixture\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "adopt independent provenance")
        adopted = self.git("rev-parse", "HEAD")
        # A missing candidate workflow cannot remove adoption from the base.
        workflow.unlink()
        graph = self.graph(checkpoint="release", base=adopted)
        prerequisites = next(n for n in graph["nodes"] if n["id"] == "prerequisites:artifact-provenance:github-artifact-attestations")
        files = {entry["path"] for entry in prerequisites["files"]}
        self.assertIn(".github/workflows/artifact-provenance.yml", files)
        self.assertIn(".proof/prepare_release_attestation.py", files)
        self.assertIn("PROOF_ARTIFACT_PATH", prerequisites["variables"])
        self.assertNotIn(".github/workflows/lifecycle-verification.yml", files)
        self.assertNotIn(".proof/lifecycle.json", files)
        # Candidate-only adoption must not influence an older comparison base.
        workflow.write_text("name: Candidate-only spoof\n")
        old_graph = self.graph(checkpoint="release", base=self.base)
        old_prerequisites = next(n for n in old_graph["nodes"] if n["id"] == prerequisites["id"])
        old_files = {entry["path"] for entry in old_prerequisites["files"]}
        self.assertIn(".github/workflows/lifecycle-verification.yml", old_files)
        self.assertIn(".proof/lifecycle.json", old_files)
        self.assertNotIn(".github/workflows/artifact-provenance.yml", old_files)
        self.assertNotIn("PROOF_ARTIFACT_PATH", old_prerequisites["variables"])

    def test_combined_provider_graph_lists_exact_enablement_value(self):
        path = self.target / ".proof/providers.yaml"
        document = json.loads(path.read_text())
        for identifier in ("unit-tests", "changed-code-coverage"):
            document["selections"][identifier] = {"authoritative": "github-actions-combined-" + identifier, "supplemental": []}
        path.write_text(json.dumps(document))
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "select combined providers")
        graph = self.graph(base="HEAD")
        for identifier in ("unit-tests", "changed-code-coverage"):
            node = next(n for n in graph["nodes"] if n["id"] == "prerequisites:" + identifier + ":github-actions-combined-" + identifier)
            self.assertEqual(node["variables"], ["PROOF_COMBINED_TEST_VERIFICATION"])
            self.assertEqual(node["enabled_values"], {"PROOF_COMBINED_TEST_VERIFICATION": "toolkit-source-v1"})
            self.assertEqual(node["verification"], "not_run")

    def test_dependency_change_review_retains_comparison_range_scope(self):
        graph = self.graph()
        dependency_review = next(n for n in graph["nodes"] if n["id"] == "check:dependency-change-review:github-dependency-review")
        self.assertEqual(dependency_review["scope"]["kind"], "comparison-range")

    def test_invalid_or_missing_base_never_falls_back_to_candidate_contracts(self):
        for base in (None, "missing-base"):
            value = checkpoints.plan(self.target, "pr", graph=True, base_ref=base)
            self.assertIsNone(value["execution_graph"])
            self.assertIn("no candidate-config fallback", " ".join(value["gaps"]))
        policy = self.target / ".proof/policy.yaml"
        policy.write_text('{"invalid":true}')
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "bad base")
        shutil.copyfile(ROOT / ".proof/policy.yaml", policy)
        self.assertIsNone(self.graph(base="HEAD"))

    def test_base_symlinks_duplicate_keys_and_replacement_objects_are_rejected_or_ignored(self):
        path = self.target / ".proof/policy.yaml"
        blob = self.git("rev-parse", "HEAD:.proof/policy.yaml")
        path.write_text('{"invalid":true}')
        substitute = self.git("hash-object", "-w", str(path))
        self.git("replace", blob, substitute)
        self.assertIsNotNone(self.graph())
        self.git("replace", "-d", blob)
        path.write_text('{"version":2,"version":2}')
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "duplicate base")
        self.assertIsNone(self.graph(base="HEAD"))
        path.unlink()
        path.symlink_to("providers.yaml")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "symlink base")
        self.assertIsNone(self.graph(base="HEAD"))

    def test_graph_cli_keeps_checkpoint_and_operation_and_requires_explicit_base(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = checkpoints.main(["plan", "--checkpoint", "pr", "--target", str(self.target), "--graph", "--base-ref", self.base, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["execution_graph"]["operation"], "change")
        for args in (["plan", "--graph"], ["run", "--graph", "--base-ref", self.base], ["plan", "--base-ref", self.base]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = checkpoints.main([*args, "--target", str(self.target), "--json"])
            self.assertIn(code, (1, 2))
        release = self.graph(checkpoint="release")
        self.assertEqual(release["operation"], "release")
        self.assertIsNone(next(n for n in release["nodes"] if n["id"] == "subject")["subject"])


if __name__ == "__main__":
    unittest.main()
