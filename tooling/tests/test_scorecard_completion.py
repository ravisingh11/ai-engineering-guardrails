from __future__ import annotations

import copy
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import URLError

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("scorecard_completion", ROOT / "tooling/github_evidence.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)
REPO = "owner/repo"
HEAD, BASE = "a" * 40, "b" * 40


def pull(number=7):
    return {"number": number, "state": "open", "title": "feat: sample", "body": "tested", "updated_at": "2026-12-05T00:00:00Z",
            "head": {"sha": HEAD, "repo": {"full_name": "fork/repo"}},
            "base": {"sha": BASE, "ref": "main", "repo": {"full_name": REPO}}}


def run(**overrides):
    value = {"id": 11, "run_attempt": 2, "status": "completed", "conclusion": "success", "name": "Unit Tests",
             "path": ".github/workflows/unit-tests.yml", "event": "pull_request", "head_sha": HEAD,
             "repository": {"full_name": REPO}, "pull_requests": [pull()]}
    value.update(overrides)
    return value


def providers():
    return {"providers": {"unit": {"checks": {"unit-tests": {
        "workflow": "Unit Tests", "workflow_path": ".github/workflows/unit-tests.yml"}}},
        "combined": {"checks": {"unit-tests": {"workflow": "Test Verification", "workflow_path": ".github/workflows/test-verification.yml"}}}},
        "selections": {"unit-tests": {"authoritative": "unit", "supplemental": []}}}


class ScorecardCompletionTests(unittest.TestCase):
    def request(self, source=None, prs=None, associations=None):
        source = source or run()
        prs = prs or {7: pull()}

        def request(url, *_):
            if "/actions/runs/" in url:
                return copy.deepcopy(source)
            if "/commits/" in url:
                return copy.deepcopy(associations if associations is not None else list(prs.values()))
            return copy.deepcopy(prs[int(url.rsplit("/", 1)[1])])
        return mock.Mock(side_effect=request)

    def targets(self, source=None, prs=None, signal=None, config=None, associations=None):
        request = self.request(source, prs, associations)
        value = MODULE.scorecard_completion_targets(REPO, signal or {"id": 11, "run_attempt": 2}, "token", config or providers(), request)
        return value, request

    def test_completion_is_a_current_metadata_signal_for_all_associated_open_prs(self):
        source = run(pull_requests=[pull(8), pull(), pull(8)])
        targets, request = self.targets(source, {7: pull(), 8: pull(8)})
        self.assertEqual(targets, [7, 8])
        self.assertTrue(all("/actions/runs/" in call.args[0] or "/pulls/" in call.args[0] for call in request.call_args_list))
        # Duplicate delivery is idempotent and never trusts the signal's conclusion or head.
        self.assertEqual(self.targets(signal={**source, "conclusion": "failure", "head_sha": "c" * 40})[0], [7])
        for conclusion in ("failure", "cancelled", "timed_out", "skipped", "neutral"):
            self.assertEqual(self.targets(run(conclusion=conclusion))[0], [7])

    def test_stale_attempt_pending_rerun_old_head_and_old_base_do_not_schedule(self):
        for source in (run(run_attempt=3), run(status="in_progress"), run(head_sha="c" * 40)):
            self.assertEqual(self.targets(source)[0], [])
        newer = pull(); newer["head"]["sha"] = "c" * 40
        self.assertEqual(self.targets(prs={7: newer})[0], [])
        closed = pull(); closed["state"] = "closed"
        self.assertEqual(self.targets(prs={7: closed})[0], [])
        newer = pull(); newer["base"]["sha"] = "c" * 40
        self.assertEqual(self.targets(run(event="pull_request_target", head_sha=BASE), {7: newer})[0], [])
        self.assertEqual(self.targets(run(event="pull_request_target", head_sha=BASE))[0], [7])
        self.assertEqual(self.targets(run(event="pull_request_target", pull_requests=[]))[0], [])

    def test_fork_missing_association_uses_current_commit_pr_lookup(self):
        targets, request = self.targets(run(pull_requests=[]))
        self.assertEqual(targets, [7])
        self.assertIn(f"/commits/{HEAD}/pulls?per_page=100", request.call_args_list[1].args[0])
        self.assertEqual(self.targets(run(event="workflow_dispatch", pull_requests=[]))[0], [7])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.targets(run(pull_requests=[]), associations=[pull()] * 100)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.targets(run(pull_requests=[]), associations={})

    def test_target_completion_recovers_only_declared_run_bound_subject_metadata(self):
        config = providers()
        contract = config["providers"]["unit"]["checks"]["unit-tests"]
        contract.update({"artifact_name_prefix": "proof-unit-", "artifact_member": "proof-evidence.json"})
        source = run(event="pull_request_target", head_sha=BASE, pull_requests=[])
        document = {"version": 1, "run_id": 11, "event": "pull_request_target", "repository": REPO,
                    "provider_id": "unit", "head_sha": HEAD, "base_sha": BASE, "base_ref": "refs/heads/main"}
        artifact = {"id": 99, "name": "proof-unit-11", "expired": False, "workflow_run": {"id": 11}}

        def request(url):
            if "/artifacts?" in url:
                return {"total_count": 1, "artifacts": [artifact]}
            return self.request(source)(url)
        with mock.patch.object(MODULE, "_request_bytes", return_value=b"bounded-json"), mock.patch.object(MODULE, "artifact_document", return_value=document):
            self.assertEqual(MODULE.scorecard_completion_targets(REPO, source, "token", config, request), [7])
            for field, value in (("run_id", 12), ("repository", "other/repo"), ("head_sha", "bad"), ("provider_id", "other")):
                with self.subTest(field=field), mock.patch.object(MODULE, "artifact_document", return_value={**document, field: value}), self.assertRaises(ValueError):
                    MODULE.scorecard_completion_targets(REPO, source, "token", config, request)
            for listing in ({}, {"total_count": 2, "artifacts": [artifact, artifact]},
                            {"total_count": 1, "artifacts": [{**artifact, "expired": True}]}):
                with self.subTest(listing=listing), self.assertRaises(ValueError):
                    MODULE.scorecard_artifact_associations(REPO, source, [{**contract, "provider_id": "unit"}], "token", lambda _: listing)
            self.assertEqual(MODULE.scorecard_artifact_associations(REPO, source, [{**contract, "provider_id": "unit"}], "token", lambda _: {"total_count": 0, "artifacts": []}), [])
            for prs in ({}, [pull()] * 100):
                def incomplete(url):
                    return {"total_count": 1, "artifacts": [artifact]} if "/artifacts?" in url else prs
                with self.assertRaises(ValueError):
                    MODULE.scorecard_artifact_associations(REPO, source, [{**contract, "provider_id": "unit"}], "token", incomplete)
            with mock.patch.object(MODULE, "artifact_document", side_effect=[document, {**document, "head_sha": "c" * 40}]), self.assertRaisesRegex(ValueError, "disagree"):
                MODULE.scorecard_artifact_associations(REPO, source, [{**contract, "provider_id": "unit"}] * 2, "token", request)

    def test_unselected_combined_source_is_rejected_until_explicitly_selected(self):
        source = run(name="Test Verification", path=".github/workflows/test-verification.yml")
        with self.assertRaisesRegex(ValueError, "trusted provider"):
            self.targets(source)
        config = providers(); config["selections"]["unit-tests"]["authoritative"] = "combined"
        self.assertEqual(self.targets(source, config=config)[0], [7])
        for source in (run(name="Spoof"), run(path=".github/workflows/spoof.yml"), run(event="push"),
                       run(id=12), run(repository={"full_name": "other/repo"}), run(pull_requests=None)):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.targets(source)
        for signal in ({"id": True, "run_attempt": 2}, {"id": 11, "run_attempt": 0}):
            with self.assertRaises(ValueError):
                self.targets(signal=signal)

    def test_managed_codeql_completion_requires_selected_exact_path_and_pr_ref(self):
        config = providers()
        config["providers"]["unit"]["checks"]["unit-tests"] = {"workflow": "CodeQL", "workflow_path": MODULE.CODEQL_DEFAULT_PATH}
        source = run(name="CodeQL", path=MODULE.CODEQL_DEFAULT_PATH, event="dynamic", pull_requests=[], head_branch="refs/pull/7/head")
        self.assertEqual(self.targets(source, config=config)[0], [7])
        with self.assertRaisesRegex(ValueError, "PR head ref"):
            self.targets({**source, "head_branch": "main"}, config=config)
        with self.assertRaisesRegex(ValueError, "not eligible"):
            self.targets(run(event="dynamic"))

    def test_invalid_current_pr_state_fails_closed(self):
        cases = [[], {"number": 8}, {**pull(), "head": {"sha": "bad"}},
                 {**pull(), "base": {**pull()["base"], "repo": None}},
                 {**pull(), "base": {**pull()["base"], "ref": "main\ninjected=true"}}]
        for value in cases:
            with self.subTest(value=value), mock.patch.object(MODULE, "_request", return_value=value), self.assertRaises(ValueError):
                MODULE.scorecard_pull_request(REPO, 7, "token")
        with self.assertRaises(ValueError):
            MODULE.scorecard_pull_request(REPO, True, "token")
        with self.assertRaises(URLError):
            MODULE.scorecard_completion_targets(REPO, {"id": 11, "run_attempt": 2}, "token", providers(), mock.Mock(side_effect=URLError("down")))

    def test_direct_pr_events_resolve_current_subject_or_ignore_stale_payload(self):
        event = {"repository": {"full_name": REPO}, "pull_request": pull()}
        with mock.patch.object(MODULE, "_request", return_value=pull()):
            self.assertEqual(MODULE.scorecard_targets(REPO, "pull_request_review", event, "token", providers()), [7])
            stale = copy.deepcopy(event); stale["pull_request"]["base"]["sha"] = "c" * 40
            self.assertEqual(MODULE.scorecard_targets(REPO, "pull_request_target", stale, "token", providers()), [])
        self.assertEqual(MODULE.scorecard_targets(REPO, "workflow_dispatch", event, "token", providers()), [0])
        for name, payload in (("push", event), ("workflow_dispatch", {}), ("workflow_run", event)):
            with self.assertRaises(ValueError):
                MODULE.scorecard_targets(REPO, name, payload, "token", providers())
        with mock.patch.object(MODULE, "_request", side_effect=self.request()):
            self.assertEqual(MODULE.scorecard_targets(REPO, "workflow_run", {"repository": {"full_name": REPO}, "action": "completed", "workflow_run": run()}, "token", providers()), [7])

    def test_context_freshness_checks_head_base_retarget_and_mutable_metadata(self):
        context = {"pull_request": pull()}
        with mock.patch.object(MODULE, "_request", return_value=pull()):
            self.assertTrue(MODULE.scorecard_context_current(REPO, context, "token"))
        self.assertTrue(MODULE.scorecard_context_current(REPO, {}, "token"))
        changes = [("head", "sha", "c" * 40), ("base", "sha", "c" * 40), ("base", "ref", "release")]
        for part, key, value in changes:
            current = pull(); current[part][key] = value
            with mock.patch.object(MODULE, "_request", return_value=current):
                self.assertFalse(MODULE.scorecard_context_current(REPO, context, "token"))
        for key in ("state", "title", "body", "updated_at"):
            current = pull(); current[key] = "changed"
            with mock.patch.object(MODULE, "_request", return_value=current):
                self.assertFalse(MODULE.scorecard_context_current(REPO, context, "token"))

    def test_resolver_cli_outputs_data_only_and_rechecks_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); event = root / "event.json"; config = root / "providers.json"
            output = root / "output.json"; github_output = root / "github-output"
            event.write_text(json.dumps({"repository": {"full_name": REPO}, "action": "completed", "workflow_run": run()}))
            config.write_text(json.dumps(providers()))
            common = ["--repo", REPO, "--token", "token", "--event", str(event), "--event-name", "workflow_run", "--providers", str(config), "--output", str(output), "--github-output", str(github_output)]
            with mock.patch.object(MODULE, "_request", side_effect=self.request()):
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-targets", *common]), 0)
                self.assertEqual(json.loads(output.read_text()), {"include": [{"number": 7}]})
                self.assertIn("has_targets=true", github_output.read_text())
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-context", *common, "--pull-request-number", "7"]), 0)
                context = json.loads(output.read_text())
                self.assertEqual(context["completion"], {"id": 11, "run_attempt": 2})
                self.assertEqual(context["pull_request"]["head"]["sha"], HEAD)
                self.assertIn("head_sha=" + HEAD, github_output.read_text())
                event.write_text(json.dumps(context))
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-current", *common]), 0)
            with mock.patch.object(MODULE, "_request", side_effect=self.request(run(run_attempt=3))), mock.patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-current", *common]), 2)
            event.write_text(json.dumps({"repository": {"full_name": REPO}}))
            dispatch = [*common]; dispatch[dispatch.index("workflow_run")] = "workflow_dispatch"
            self.assertEqual(MODULE.scorecard_event_main(["scorecard-context", *dispatch, "--pull-request-number", "0", "--revision", HEAD, "--ref", "refs/heads/main"]), 0)
            self.assertNotIn("pull_request", json.loads(output.read_text()))
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-context", *dispatch, "--pull-request-number", "0"]), 2)
                self.assertEqual(MODULE.scorecard_event_main(["scorecard-targets", *common, "--repo", "bad"]), 2)
            with mock.patch.object(MODULE, "scorecard_event_main", return_value=0) as resolve, mock.patch("sys.argv", ["github_evidence.py", "scorecard-targets"]):
                self.assertEqual(MODULE.main(), 0)
                resolve.assert_called_once_with(["scorecard-targets"])

    def test_workflow_keeps_trusted_runtime_no_candidate_execution_and_read_only_permissions(self):
        workflow = yaml.safe_load((ROOT / "workflows/proof-scorecard.yml").read_text())
        self.assertTrue(all(permission == "read" for permission in workflow["permissions"].values()))
        resolver = workflow["jobs"]["resolve"]
        self.assertIn("scorecard-targets", resolver["steps"][-1]["run"])
        self.assertNotIn("secrets.", json.dumps(resolver))
        job = workflow["jobs"]["scorecard"]
        steps = {step["name"]: step for step in job["steps"]}
        checkout = steps["Check out trusted Proof runtime"]
        self.assertNotIn("workflow_run.head", json.dumps(checkout))
        self.assertFalse(checkout["with"]["persist-credentials"])
        self.assertNotIn(".proof-candidate/", "".join(step.get("run", "") for step in job["steps"] if "Collect" in step["name"]))
        self.assertLess(list(steps).index("Reject context changed during collection"), list(steps).index("Render scorecard"))
        self.assertIn("-pr-{0}", steps["Upload scorecard evidence"]["with"]["name"])


if __name__ == "__main__":
    unittest.main()
