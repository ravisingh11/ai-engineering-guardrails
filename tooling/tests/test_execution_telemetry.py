"""Timing, identity and redaction contracts for portable execution exports."""
import copy
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("execution_telemetry", ROOT / "tooling/execution_telemetry.py")
telemetry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(telemetry)
SUBJECT = {"type": "git-commit", "revision": "a" * 40}


def sample():
    nodes = [{"id": "subject", "depends_on": []}, {"id": "check:test:local", "depends_on": ["subject"]},
             {"id": "check:lint:local", "depends_on": ["subject"]},
             {"id": "check:review:ci", "depends_on": ["check:test:local", "check:lint:local"]}]
    observations = []
    for key, start, phases in [("subject", 0, (0, 0, 0)), ("check:test:local", 0, (2, 3, 10)),
                               ("check:lint:local", 0, (1, 1, 5)), ("check:review:ci", 20, (0, 0, 4))]:
        observations.append({"node_id": key, "subject": dict(SUBJECT), "run_id": "run-1", "run_attempt": 1,
                             "status": "passed", "source": {"kind": "local_observation", "links": []},
                             "timing": dict(zip(telemetry.PHASES, phases), start_offset_seconds=start,
                                            end_offset_seconds=start + sum(phases)),
                             "waiting_reasons": [], "repair_cycles": 0,
                             "cost": {"amount": None, "currency": None, "provenance": "unknown", "source_links": []}})
    return {"version": 1, "task_id": "task-1", "subject": dict(SUBJECT), "run": {"id": "run-1", "attempt": 1},
            "execution_graph": {"graph_id": "sha256:demo", "nodes": nodes}, "observations": observations}


class TelemetryTests(unittest.TestCase):
    def test_parallel_dependency_path_and_observed_gap(self):
        summary = telemetry.summarize(sample(), expected_subject=SUBJECT)
        self.assertEqual(summary["dependency_path_seconds"], 19)
        self.assertEqual(summary["observed_elapsed_seconds"], 24)
        self.assertEqual(summary["path"], ["subject", "check:test:local", "check:review:ci"])
        # Summing parallel work (26s) is not wall-clock time (24s).
        self.assertIsNone(summary["cost"]["amount"])
        self.assertEqual(summary["cost"]["provenance"], "unknown")

    def test_unknown_is_never_zero_or_complete(self):
        document = sample()
        document["observations"][1]["timing"]["execution_seconds"] = None
        summary = telemetry.summarize(document)
        self.assertIsNone(summary["dependency_path_seconds"])
        self.assertEqual(summary["known_path_lower_bound_seconds"], 11)
        self.assertEqual(summary["observed_elapsed_seconds"], 24)
        self.assertEqual(summary["unknown_timing_nodes"], ["check:test:local"])
        document["observations"].pop()
        summary = telemetry.summarize(document)
        self.assertIsNone(summary["observed_elapsed_seconds"])
        self.assertEqual(summary["missing_observation_nodes"], ["check:review:ci"])
        self.assertIn("not_recorded", telemetry.render_markdown(document))

    def test_redaction_and_unauthenticated_ci(self):
        document = sample()
        document["command"] = "secret-command"
        document["env"] = {"TOKEN": "secret-env"}
        document["output"] = "secret-output"
        document["execution_graph"]["routing"] = {"changed_paths": ["private/path"]}
        document["observations"][0]["stdout"] = "secret-stdout"
        document["observations"][0]["source"] = {"kind": "ci_reported", "authentication": "verified", "token": "secret"}
        original = copy.deepcopy(document)
        export = telemetry.export_telemetry(document)
        encoded = json.dumps(export)
        for private in ["secret-command", "secret-env", "secret-output", "private/path", "secret-stdout", "token"]:
            self.assertNotIn(private, encoded)
        self.assertEqual(export["observations"][-1]["source"]["authentication"], "not_verified")
        self.assertEqual(document, original)
        self.assertEqual(export, telemetry.export_telemetry(export))
        self.assertFalse(export["authorization_granted"])

    def test_subject_and_run_binding(self):
        for mutation in [lambda d: d["subject"].update(revision="b" * 40),
                         lambda d: d["observations"][0]["subject"].update(revision="b" * 40),
                         lambda d: d["observations"][0].update(run_id="run-2"),
                         lambda d: d["observations"][0].update(run_attempt=2),
                         lambda d: d["observations"][0].update(run_attempt=True)]:
            with self.subTest(mutation=mutation):
                document = sample()
                mutation(document)
                with self.assertRaises(ValueError):
                    telemetry.export_telemetry(document, expected_subject=SUBJECT)
        for revision in ["main", "abc123", "A" * 40]:
            document = sample()
            document["subject"]["revision"] = revision
            with self.assertRaises(ValueError):
                telemetry.export_telemetry(document)

    def test_duplicate_missing_and_cyclic_nodes(self):
        for mutation in [lambda d: d["execution_graph"]["nodes"].append(d["execution_graph"]["nodes"][0]),
                         lambda d: d["observations"].append(d["observations"][0]),
                         lambda d: d["execution_graph"]["nodes"][0].update(depends_on=["missing"]),
                         lambda d: d["execution_graph"]["nodes"][0].update(depends_on=["check:review:ci"]),
                         lambda d: d["execution_graph"]["nodes"][1].update(depends_on=["subject", "subject"])]:
            document = sample()
            mutation(document)
            with self.assertRaises(ValueError):
                telemetry.export_telemetry(document)

    def test_malformed_types_and_ranges(self):
        for field, value in [("queue_seconds", -1), ("setup_seconds", True), ("execution_seconds", "12"),
                             ("queue_seconds", float("nan")), ("queue_seconds", float("inf")),
                             ("queue_seconds", 1e13), ("queue_seconds", 10 ** 1000), ("start_offset_seconds", -1), ("end_offset_seconds", -1)]:
            document = sample()
            document["observations"][1]["timing"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                telemetry.export_telemetry(document)
        for field, value in [("status", "verified"), ("repair_cycles", -1), ("repair_cycles", True),
                             ("waiting_reasons", ["secret free text"]), ("timing", []), ("source", []), ("cost", [])]:
            document = sample()
            document["observations"][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                telemetry.export_telemetry(document)
        for document in [None, [], {}, {**sample(), "version": True}, {**sample(), "observations": {}}]:
            with self.assertRaises(ValueError):
                telemetry.export_telemetry(document)

    def test_inconsistent_phase_arithmetic_and_dependency_timing(self):
        document = sample()
        document["observations"][1]["timing"]["end_offset_seconds"] = 14
        with self.assertRaises(ValueError):
            telemetry.export_telemetry(document)
        document = sample()
        document["observations"][1]["timing"].update(queue_seconds=100, execution_seconds=None)
        with self.assertRaises(ValueError):
            telemetry.export_telemetry(document)
        document = sample()
        document["observations"][-1]["timing"].update(start_offset_seconds=10, end_offset_seconds=14)
        with self.assertRaises(ValueError):
            telemetry.export_telemetry(document)

    def test_unknown_and_estimated_costs_with_provenance(self):
        document = sample()
        for observation in document["observations"]:
            observation["cost"] = {"amount": 0.25, "currency": "USD", "provenance": "estimated",
                                   "source_links": ["https://example.org/prices"]}
        self.assertEqual(telemetry.summarize(document)["cost"],
                         {"amount": 1.0, "currency": "USD", "provenance": "estimated"})
        document["observations"][0]["cost"]["currency"] = "EUR"
        self.assertIsNone(telemetry.summarize(document)["cost"]["amount"])
        for cost in [{"amount": 1, "provenance": "unknown"}, {"amount": None, "provenance": "reported"},
                     {"amount": 1, "currency": "USD", "provenance": "reported"},
                     {"amount": -1, "currency": "USD", "provenance": "reported"}, {"currency": "usd"}]:
            document["observations"][0]["cost"] = cost
            with self.assertRaises(ValueError):
                telemetry.export_telemetry(document)

    def test_link_and_markdown_injection(self):
        for value in ["<script>alert(1)</script>", "x|y", "x`y", "x\ny", "![x](https://evil.org)"]:
            document = sample()
            document["task_id"] = value
            with self.assertRaises(ValueError):
                telemetry.render_markdown(document)
        for link in ["javascript:alert(1)", "https://host/path?q=secret", "https://user:pass@host/a",
                     "https://host/a#secret", "https://host/%3cscript%3e", "https://host/<script>",
                     "https://host/a\nfoo", "https://host/a)b", "https://host:bad/path"]:
            document = sample()
            document["run"]["links"] = [link]
            with self.subTest(link=link), self.assertRaises(ValueError):
                telemetry.render_markdown(document)
        document = sample()
        document["run"]["links"] = ["https://example.org/actions/runs/123"]
        report = telemetry.render_markdown(document)
        self.assertIn("<https://example.org/actions/runs/123>", report)
        self.assertIn("not authenticated", report)

    def test_schema_declares_the_export_contract(self):
        schema = json.loads((ROOT / "proof/execution-telemetry.schema.json").read_text())
        export = telemetry.export_telemetry(sample())
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(export))
        self.assertEqual(set(schema["properties"]), set(export))
        observation = schema["properties"]["observations"]["items"]
        self.assertFalse(observation["additionalProperties"])
        self.assertEqual(set(observation["required"]), set(export["observations"][0]))
        self.assertEqual(set(observation["properties"]["status"]["enum"]), telemetry.STATES)
        self.assertEqual(observation["properties"]["source"]["properties"]["authentication"]["const"], "not_verified")
        self.assertEqual(schema["properties"]["authorization_granted"]["const"], False)

    def test_fixture_report_is_reproducible(self):
        directory = ROOT / "examples/execution-telemetry"
        fixture = json.loads((directory / "synthetic-run.json").read_text())
        self.assertEqual(telemetry.render_markdown(fixture), (directory / "synthetic-report.md").read_text())
        self.assertEqual(fixture, telemetry.export_telemetry(fixture))

    def test_cli_duplicate_keys_diagnostics_no_secrets_and_original_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / "input.json", Path(temporary) / "report.md"
            source.write_text(json.dumps(sample()))
            self.assertEqual(telemetry.main(["--input", str(source), "--output", str(target), "--format", "markdown",
                                             "--subject-type", "git-commit", "--revision", "a" * 40]), 0)
            self.assertTrue(target.read_text().startswith("# Execution report"))
            for invalid in ['{"secret":"secret-value","secret":"again"}', json.dumps({**sample(), "task_id": "<secret>"})]:
                source.write_text(invalid)
                before = target.read_text()
                diagnostic = io.StringIO()
                with redirect_stderr(diagnostic):
                    self.assertEqual(telemetry.main(["--input", str(source), "--output", str(target)]), 2)
                self.assertEqual(target.read_text(), before)
                self.assertNotIn("secret", diagnostic.getvalue())
            source.write_text(json.dumps(sample()))
            original = source.read_text()
            with redirect_stderr(io.StringIO()):
                self.assertEqual(telemetry.main(["--input", str(source), "--output", str(source)]), 2)
            self.assertEqual(source.read_text(), original)


if __name__ == "__main__":
    unittest.main()
