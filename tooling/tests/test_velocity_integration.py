"""Fresh consumer smoke checks for the optional velocity interfaces."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from test_ai_toolkit_cli import CliFixture, ROOT, run_cli
import task_recipe


class VelocityConsumerTests(CliFixture):
    def install_consumer(self):
        code, _, error = run_cli("init", "--target", str(self.target), "--components", "proof,skills",
                                 "--skills", ",".join(sorted(task_recipe.CORE_SKILLS)),
                                 "--clients", "codex", "--no-actions", "--yes")
        self.assertEqual(code, 0, error)
        (self.target / "AGENTS.md").write_text("Use the reviewed repository commands; preserve acceptance tests.\n")
        (self.target / "checks.json").write_text(json.dumps({"test": [sys.executable, "-m", "unittest"]}))
        sentinel = self.target / "unexpected-helper-execution"
        for name in ("execution_plan.py", "task_recipe.py", "execution_telemetry.py"):
            (self.target / ".proof" / name).write_text(
                f"from pathlib import Path\nPath({str(sentinel)!r}).touch()\nraise RuntimeError('target-helper')\n")
        self.git("add", ".")
        self.git("commit", "-qm", "install reviewed consumer")
        return self.git("rev-parse", "HEAD"), sentinel

    def invoke(self, *arguments):
        result = subprocess.run([sys.executable, str(ROOT / "tooling/ai_toolkit"), *arguments,
                                 "--target", str(self.target)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result

    def test_fresh_consumer_graph_and_task_use_trusted_distribution(self):
        base, sentinel = self.install_consumer()
        graph = json.loads(self.invoke("checkpoint", "plan", "--graph", "--base-ref", base, "--json").stdout)
        self.assertTrue(graph["execution_graph"]["read_only"])
        self.assertEqual(graph["execution_graph"]["comparison_base"], base)
        self.assertFalse(graph["execution_graph"]["authorization_granted"])
        producers = [node for node in graph["execution_graph"]["nodes"] if node["kind"] == "producer"]
        self.assertEqual(len(producers), 12)
        self.assertTrue(all(node["mode"] == "advisory" for node in producers))
        self.assertFalse((self.target / ".github/workflows/test-verification.yml").exists())
        pin = lambda name: {"path": name, "sha256": task_recipe.file_identity(self.target, name)}
        manifest = {"version": 1,
                    "task": {"id": "consumer-smoke", "intent": "Preserve the documented calculator behavior.",
                             "acceptance": [{"id": "sum", "example": "Adding ordinary integer inputs returns their sum.",
                                             "command": "test", "expected_exit": 0}]},
                    "comparison_base": base, "ground_truth": [pin("AGENTS.md")],
                    "skills": {name: {"path": ".agents/skills/" + name,
                                      "sha256": task_recipe.skill_identity(self.target, ".agents/skills/" + name)}
                               for name in sorted(task_recipe.CORE_SKILLS)},
                    "commands": {"test": {"argv": [sys.executable, "-m", "unittest"],
                                          "source": pin("checks.json"), "reviewed_by": "fixture-owner"}},
                    "finding_kinds": ["code"], "allowed_actions": ["read", "edit", "run-checks", "review"],
                    "budgets": {"max_steps": 10, "max_repair_rounds": 1, "max_seconds": 600}}
        path = self.root / "manifest.json"
        path.write_text(json.dumps(manifest))
        state = json.loads(self.invoke("task", "start", "--manifest", str(path), "--json").stdout)
        self.assertEqual(state["phase"], "prepare")
        self.assertFalse(state["execution_performed"])
        self.assertFalse(state["authorization_granted"])
        self.assertFalse(sentinel.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_fresh_consumer_can_export_redacted_telemetry(self):
        base, sentinel = self.install_consumer()
        data = json.loads((ROOT / "examples/execution-telemetry/synthetic-run.json").read_text())
        data["subject"] = {"type": "git-commit", "revision": base}
        for row in data["observations"]:
            row["subject"] = dict(data["subject"])
            row["raw_output"] = "private-output"
            row["source"]["authentication"] = "verified"
        source, output = self.root / "input.json", self.root / "export.json"
        source.write_text(json.dumps(data))
        self.invoke("telemetry", "--input", str(source), "--output", str(output),
                    "--subject-type", "git-commit", "--revision", base, "--format", "json")
        exported = json.loads(output.read_text())
        self.assertNotIn("private-output", output.read_text())
        self.assertTrue(all(row["source"]["authentication"] == "not_verified" for row in exported["observations"]))
        self.assertFalse(exported["authorization_granted"])
        self.assertFalse(sentinel.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
