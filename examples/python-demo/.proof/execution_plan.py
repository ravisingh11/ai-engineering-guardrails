#!/usr/bin/env python3
"""Read-only dependency graph from an explicitly chosen committed base contract."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

MAX_DOCUMENT = 2 * 1024 * 1024
SUBJECTS = ("git-commit", "pull-request", "artifact", "environment")
INSTALLED = (".proof/policy.yaml", ".proof/profiles.yaml", ".proof/control-catalog.yaml", ".proof/providers.yaml")
SOURCE = ("proof/baseline.yaml", "policies/profiles.yaml", "policies/control-catalog.yaml", "policies/provider-config.yaml")
LOCAL_PROVIDERS = {
    "repository-validator", "repository-change-scope", "repository-build", "repository-unit-tests",
    "repository-changed-code-coverage", "repository-format-and-lint", "repository-migration-validation", "semgrep-ce", "gitleaks",
}


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate graph configuration field")
        result[key] = value
    return result


def _document(target, base, path, git, *, optional=False):
    entry = git(target, "ls-tree", "-z", base, "--", path, binary=True)
    if not entry and optional:
        return None, None
    if not entry or len(entry.split(b"\0")) != 2:
        raise ValueError("Graph requires regular committed configuration: " + path)
    metadata, name = entry.rstrip(b"\0").split(b"\t", 1)
    mode, kind, oid = metadata.decode("ascii").split()
    if mode not in {"100644", "100755"} or kind != "blob" or name.decode() != path:
        raise ValueError("Graph configuration must be a regular committed file: " + path)
    size = int(git(target, "cat-file", "-s", oid))
    if not 0 < size <= MAX_DOCUMENT:
        raise ValueError("Graph configuration exceeds bounded document size")
    raw = git(target, "cat-file", "blob", oid, binary=True)
    value = json.loads(raw, object_pairs_hook=_object)
    if not isinstance(value, dict):
        raise ValueError("Graph configuration requires an object")
    return value, hashlib.sha256(raw).hexdigest()


def build(target: Path, checkpoint: str, operation: str, *, base_ref: str,
          source_revision: str | None, subject: dict | None, git, evaluator, activation, placement) -> dict:
    """Never resolve commands, read environment values, execute producers or grant authority.

    The caller owns selection of a trusted target ref; local Git contents cannot
    authenticate that ref as a platform target. Candidate configuration is never
    consulted when selecting graph producers.
    """
    if not base_ref:
        raise ValueError("Execution graph requires --base-ref naming the caller's trusted comparison base")
    base = git(target, "rev-parse", "--verify", "--end-of-options", base_ref + "^{commit}")
    paths = INSTALLED
    if not git(target, "ls-tree", "-z", base, "--", INSTALLED[0], binary=True):
        paths = SOURCE
    documents, identities = [], []
    for path in paths:
        document, digest = _document(target, base, path, git)
        documents.append(document)
        identities.append({"path": path, "sha256": digest})
    contracts, controls, providers = {}, {}, {}
    for kind in SUBJECTS:
        selected, controls, providers = evaluator.effective_controls(*documents, operation, kind)
        contracts.update(selected)

    names = git(target, "ls-tree", "-rz", "--name-only", base, binary=True).split(b"\0")
    if len(names) > 20001:
        raise ValueError("Graph base exceeds bounded path inventory")
    base_paths = {name.decode("utf-8") for name in names if name}
    command_config, command_digest = _document(target, base, ".proof/commands.json", git, optional=True)
    if command_config is not None:
        # Validate structure without resolving candidate directories or environment.
        if (type(command_config.get("version")) is not int or command_config["version"] != 1
                or set(command_config) - {"version", "commands", "setup", "working_directory"}
                or not isinstance(command_config.get("commands", {}), dict)
                or set(command_config.get("commands", {})) - activation.COMMANDS.keys()
                or any(not isinstance(value, str) for value in [*command_config.get("commands", {}).values(), command_config.get("setup", ""), command_config.get("working_directory", ".")])):
            raise ValueError("Invalid committed command configuration for graph")
        identities.append({"path": ".proof/commands.json", "sha256": command_digest})

    def cost():
        return {"estimate": None, "unit": "seconds", "reason": "Unknown; no measured producer cost is supplied."}

    nodes = [{"id": "configuration", "kind": "configuration", "depends_on": [], "files": identities, "cost": cost()},
             {"id": "subject", "kind": "subject", "depends_on": [], "subject": subject, "cost": cost()}]
    decisions = []
    for identifier, control in controls.items():
        selected = contracts.get(identifier)
        reason = (f"Selected by committed base policy for {operation} and {control['evidence_subject']}."
                  if selected else f"Not activated for {operation} and this control's evidence subject in committed base policy.")
        decisions.append({"check": identifier, "selected": bool(selected), "reason": reason})
        if not selected:
            continue
        for role, provider_id in [("authoritative", selected["authoritative"]), *[("supplemental", p) for p in selected["supplemental"]]]:
            hint = activation.hints(control, provider_id, providers[provider_id], installed_paths=base_paths)
            node_id = f"check:{identifier}:{provider_id}"
            prerequisites = [{"path": path, "present_in_base": path in base_paths} for path in hint["installed_files"]]
            prerequisite_id = "prerequisites:" + identifier + ":" + provider_id
            command = identifier in activation.COMMANDS and provider_id == "repository-" + identifier
            nodes.append({"id": prerequisite_id, "kind": "prerequisite", "depends_on": ["configuration"],
                          "files": prerequisites, "variables": hint["variables"], "enabled_values": hint["enabled_values"], "credential_names": hint["credential_names"],
                          "verification": "not_run", "cost": cost()})
            dependencies = ["subject", prerequisite_id]
            if command:
                # Setup remains per producer; execution does not deduplicate it.
                setup_id = "setup:" + identifier + ":" + provider_id
                nodes.append({"id": setup_id, "kind": "setup", "depends_on": [prerequisite_id],
                              "configured_in_base": bool(command_config and command_config.get("setup", "").strip()),
                              "environment_override": "uninspected", "cost": cost()})
                dependencies.append(setup_id)
            scope = "comparison-range" if identifier in {"change-scope", "documentation-validation", "changed-code-coverage", "dependency-change-review"} else "repository"
            if control["evidence_subject"] != "git-commit":
                scope = control["evidence_subject"]
            nodes.append({"id": node_id, "kind": "producer", "depends_on": dependencies, "check": identifier,
                          "provider": provider_id, "role": role, "mode": selected["mode"],
                          "evidence_subject": control["evidence_subject"], "selection_reason": reason,
                          "recommended_here": checkpoint in placement(control),
                          "scope": {"kind": scope, "test_selection": "full configured command; affected-test selection unsupported"} if command else {"kind": scope},
                          "local_scan_supported": control["evidence_subject"] == "git-commit" and provider_id in LOCAL_PROVIDERS,
                          "configured_command_in_base": bool(command_config and command_config.get("commands", {}).get(identifier, "").strip()) if command else None,
                          "cost": cost()})
    graph = {"version": 1, "kind": "execution-graph", "checkpoint": checkpoint, "operation": operation,
             "read_only": True, "authorization_granted": False, "authenticated_producer": False,
             "comparison_base": base, "source_revision": source_revision, "nodes": nodes, "selection": decisions,
             "routing": {"base_configuration_only": True, "path_based_skips": False, "affected_test_selection": "unsupported",
                         "reason": "Every base-selected applicable provider remains selected, including for documentation-only changes."},
             "limits": ["Caller must obtain the trusted target ref independently; this graph does not authenticate platform refs.",
                        "Prerequisites, setup and cost are planning metadata, never executed or passing evidence.",
                        "Environment overrides and provider internals are uninspected; dependencies are known prerequisites, not a scheduler or complete execution trace.",
                        "Checkpoint placement does not authorize execution; local scan support does not imply checkpoint runner support."]}
    graph["graph_id"] = "sha256:" + hashlib.sha256(json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return graph
