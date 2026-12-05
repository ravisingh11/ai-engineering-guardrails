from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tooling"))
import activation  # noqa: E402
from ai_toolkit import VERSION, report  # noqa: E402


class ActivationIndexTests(unittest.TestCase):
    def test_guide_tracks_every_catalog_check_and_actual_provider_contract(self):
        catalog = json.loads((ROOT / "policies/control-catalog.yaml").read_text())
        providers = json.loads((ROOT / "policies/provider-config.yaml").read_text())
        guide = (ROOT / "docs/activation.md").read_text()
        self.assertEqual(guide, activation.render_guide(catalog, providers))
        self.assertEqual(len(catalog["controls"]), 33)
        for control in catalog["controls"]:
            with self.subTest(check=control["id"]):
                self.assertEqual(guide.count(f"### {control['id']}\n"), 1)
                provider_id = providers["selections"][control["id"]]["authoritative"]
                hint = activation.hints(control, provider_id, providers["providers"][provider_id])
                self.assertIn(control["purpose"], guide)
                self.assertTrue(hint["guide"].endswith("#" + control["id"]))

    def test_declared_snapshot_paths_override_target_without_filesystem_inspection(self):
        catalog = json.loads((ROOT / "policies/control-catalog.yaml").read_text())
        providers = json.loads((ROOT / "policies/provider-config.yaml").read_text())
        control = next(c for c in catalog["controls"] if c["id"] == "artifact-provenance")
        provider = providers["providers"]["github-artifact-attestations"]
        workflow = ".github/workflows/artifact-provenance.yml"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            (target / workflow).parent.mkdir(parents=True)
            (target / workflow).write_text("name: Independent fixture\n")
            live = activation.hints(control, "github-artifact-attestations", provider, target=target)
            self.assertEqual(live["workflow"], workflow)
            with patch.object(Path, "is_file", side_effect=AssertionError("snapshot hints inspected candidate filesystem")):
                absent = activation.hints(control, "github-artifact-attestations", provider, target=target, installed_paths=set())
                present = activation.hints(control, "github-artifact-attestations", provider, target=target, installed_paths={workflow})
            self.assertEqual(absent["workflow"], ".github/workflows/lifecycle-verification.yml")
            self.assertEqual(present["workflow"], workflow)
            self.assertIn("PROOF_ARTIFACT_PATH", present["variables"])

    def test_combined_test_provider_hints_require_exact_source_adapter_gate(self):
        for identifier, provider_id in (("unit-tests", "github-actions-combined-unit-tests"),
                                        ("changed-code-coverage", "github-actions-combined-changed-code-coverage")):
            # Keep a provider fixture so hints do not depend on default selection.
            provider = {"checks": {identifier: {"workflow_path": ".github/workflows/test-verification.yml"}},
                        "template": "workflows/test-verification.yml", "template_available": True, "secrets": []}
            hint = activation.hints({"id": identifier}, provider_id, provider)
            self.assertEqual(hint["variables"], ["PROOF_COMBINED_TEST_VERIFICATION"])
            self.assertEqual(hint["enabled_values"], {"PROOF_COMBINED_TEST_VERIFICATION": "toolkit-source-v1"})
            self.assertEqual(hint["details"], "test-execution.md")
            self.assertIn(".github/workflows/test-verification.yml", hint["installed_files"])

    def test_fork_guidance_does_not_offer_unsupported_secret_bypass(self):
        guidance = report.REASON_ACTIONS["credential-withheld"]
        self.assertIn("withheld", guidance)
        self.assertNotIn("SCAN_FORKS", guidance)

    def test_distribution_entry_points_report_one_version(self):
        spec = importlib.util.spec_from_file_location("installer_version", ROOT / "tooling/install.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        self.assertEqual(module.VERSION, VERSION)
        for command in ([sys.executable, "tooling/install.py", "--version"],
                        [sys.executable, "tooling/ai_toolkit", "--version"]):
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)
            self.assertIn(VERSION, result.stdout)
        self.assertEqual(json.loads((ROOT / "proof/control-catalog.schema.json").read_text())["properties"]["version"]["const"], 2)
