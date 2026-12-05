#!/usr/bin/env python3
"""Export redacted, advisory execution observations and a dependency timing report.

No producer, network, enforcement, evidence evaluation, or cost lookup is executed.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

VERSION = 1
MAX_BYTES = 2_000_000
MAX_NODES = 500
STATES = {"passed", "failed", "blocked", "not_run", "running", "unknown"}
WAITS = {"dependency", "approval", "capacity", "repair", "external", "unknown"}
SUBJECTS = {"git-commit", "git-tree", "artifact", "environment", "pull-request"}
PHASES = ("queue_seconds", "setup_seconds", "execution_seconds")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,199}\Z")


def _object(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def _id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded public identifier")
    return value


def _number(value: Any, name: str) -> int | float | None:
    if value is not None and (type(value) not in (int, float) or not 0 <= value <= 1e12 or not math.isfinite(value)):
        raise ValueError(f"{name} must be null or a finite nonnegative number <= 1e12")
    return value


def _choice(value: Any, choices: set[str], name: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{name} has an unsupported value")
    return value


def _list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list) or len(value) > MAX_NODES:
        raise ValueError(f"{name} must be a list with at most {MAX_NODES} entries")
    return value


def _subject(value: Any) -> dict[str, str]:
    obj = _object(value, "subject")
    kind = _choice(obj.get("type"), SUBJECTS, "subject.type")
    revision = _id(obj.get("revision"), "subject.revision")
    if kind in {"git-commit", "git-tree"} and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("Git subjects require an exact lowercase object ID")
    return {"type": kind, "revision": revision}


def _links(value: Any) -> list[str]:
    links = _list(value, "links")
    result = []
    for link in links:
        if not isinstance(link, str) or len(link) > 1000 or re.search(r"[\s<>\[\](){}\\]", link):
            raise ValueError("links must be bounded public HTTPS references")
        parsed = urlsplit(link)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or any(char in link for char in '%?#"`|')):
            raise ValueError("links cannot contain credentials, queries, fragments, or escapes")
        # Check invalid ports too; urlsplit otherwise accepts malformed authorities.
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("invalid link port")
        result.append(link)
    if len(result) != len(set(result)):
        raise ValueError("duplicate links")
    return result


def _cost(value: Any) -> dict[str, Any]:
    obj = _object({} if value is None else value, "cost")
    provenance = _choice(obj.get("provenance", "unknown"), {"reported", "estimated", "unknown"}, "cost.provenance")
    amount = _number(obj.get("amount"), "cost.amount")
    currency = obj.get("currency")
    if currency is not None and (not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency)):
        raise ValueError("cost.currency must be null or an uppercase three-letter currency code")
    refs = _links(obj.get("source_links", []))
    if (provenance == "unknown") != (amount is None) or (amount is not None and (currency is None or not refs)):
        raise ValueError("known costs require amount, currency, and provenance links; unknown costs require null amount")
    return {"amount": amount, "currency": currency, "provenance": provenance, "source_links": refs}


def _ordered(nodes: list[dict[str, Any]]) -> list[str]:
    by_id = {node["id"]: node for node in nodes}
    if len(by_id) != len(nodes):
        raise ValueError("duplicate graph node IDs")
    pending = set(by_id)
    order: list[str] = []
    for node in nodes:
        if len(node["depends_on"]) != len(set(node["depends_on"])):
            raise ValueError("duplicate dependency IDs")
        if any(dep not in by_id for dep in node["depends_on"]):
            raise ValueError("graph dependency is missing")
    while pending:
        ready = sorted(key for key in pending if all(dep not in pending for dep in by_id[key]["depends_on"]))
        if not ready:
            raise ValueError("graph contains a cycle")
        order.extend(ready)
        pending.difference_update(ready)
    return order


def export_telemetry(document: Any, *, expected_subject: dict[str, str] | None = None) -> dict[str, Any]:
    """Copy only allowlisted fields; all CI claims remain unauthenticated.

    The caller owns safe public identifiers/URLs. Arbitrary text fields, commands,
    environment, output, graph routing/paths and other unknown keys are dropped.
    ``expected_subject`` must come from the consumer's independently resolved target.
    """
    obj = _object(document, "telemetry")
    if type(obj.get("version")) is not int or obj["version"] != VERSION:
        raise ValueError("unsupported telemetry version")
    subject = _subject(obj.get("subject"))
    if expected_subject is not None and subject != _subject(expected_subject):
        raise ValueError("telemetry subject does not match the requested subject")
    run = _object(obj.get("run"), "run")
    attempt = run.get("attempt")
    if type(attempt) is not int or not 1 <= attempt <= 1_000_000:
        raise ValueError("run.attempt must be an integer from 1 to 1000000")
    run = {"id": _id(run.get("id"), "run.id"), "attempt": attempt, "links": _links(run.get("links", []))}
    graph = _object(obj.get("execution_graph", obj.get("graph")), "execution_graph")
    nodes = []
    for item in _list(graph.get("nodes"), "graph.nodes"):
        node = _object(item, "node")
        nodes.append({"id": _id(node.get("id"), "node.id"), "depends_on": [
            _id(dep, "dependency") for dep in _list(node.get("depends_on"), "depends_on")]})
    if not nodes:
        raise ValueError("graph.nodes cannot be empty")
    order = _ordered(nodes)
    graph = {"graph_id": _id(graph.get("graph_id"), "graph_id"), "nodes": sorted(nodes, key=lambda node: node["id"])}
    observations: dict[str, Any] = {}
    for item in _list(obj.get("observations"), "observations"):
        observation = _object(item, "observation")
        key = _id(observation.get("node_id"), "node_id")
        if key not in order or key in observations:
            raise ValueError("unknown or duplicate observation node_id")
        if _subject(observation.get("subject")) != subject:
            raise ValueError("observation subject is stale or mismatched")
        if (observation.get("run_id") != run["id"] or type(observation.get("run_attempt")) is not int
                or observation.get("run_attempt") != attempt):
            raise ValueError("observation run identity does not match")
        source = _object(observation.get("source"), "source")
        source = {"kind": _choice(source.get("kind"), {"local_observation", "ci_reported"}, "source.kind"),
                  "authentication": "not_verified", "links": _links(source.get("links", []))}
        timing_obj = _object(observation.get("timing", {}), "timing")
        timing = {field: _number(timing_obj.get(field), field) for field in
                  (*PHASES, "start_offset_seconds", "end_offset_seconds")}
        start, end = timing["start_offset_seconds"], timing["end_offset_seconds"]
        if start is not None and end is not None:
            if end < start:
                raise ValueError("timing end precedes start")
            recorded = sum(timing[phase] for phase in PHASES if timing[phase] is not None)
            if recorded > end - start + 1e-6:
                raise ValueError("recorded phases exceed the observed interval")
            if all(timing[phase] is not None for phase in PHASES) and not math.isclose(
                    recorded, end - start, rel_tol=1e-9, abs_tol=1e-6):
                raise ValueError("phase durations do not match timing offsets")
        repairs = observation.get("repair_cycles")
        if repairs is not None and (type(repairs) is not int or not 0 <= repairs <= 1_000_000):
            raise ValueError("repair_cycles must be null or a bounded nonnegative integer")
        waits = _list(observation.get("waiting_reasons", []), "waiting_reasons")
        waits = [_choice(wait, WAITS, "waiting reason") for wait in waits]
        if len(waits) != len(set(waits)):
            raise ValueError("duplicate waiting reasons")
        observations[key] = {"node_id": key, "subject": dict(subject), "run_id": run["id"], "run_attempt": attempt,
                             "status": _choice(observation.get("status"), STATES, "status"), "source": source,
                             "timing": timing, "waiting_reasons": waits, "repair_cycles": repairs,
                             "evidence_links": _links(observation.get("evidence_links", [])),
                             "cost": _cost(observation.get("cost"))}
    for node in nodes:
        current = observations.get(node["id"], {}).get("timing", {}).get("start_offset_seconds")
        for dep in node["depends_on"]:
            previous = observations.get(dep, {}).get("timing", {}).get("end_offset_seconds")
            if current is not None and previous is not None and current < previous:
                raise ValueError("node starts before its dependency completes")
    return {"version": VERSION, "kind": "execution-telemetry", "read_only": True,
            "authorization_granted": False, "task_id": _id(obj.get("task_id"), "task_id"),
            "subject": subject, "run": run, "graph": graph,
            "observations": [observations[key] for key in sorted(observations)]}


def summarize(document: Any, *, expected_subject: dict[str, str] | None = None) -> dict[str, Any]:
    """Model unlimited parallel capacity; unknown durations contribute only a lower bound."""
    export = export_telemetry(document, expected_subject=expected_subject)
    nodes = {node["id"]: node for node in export["graph"]["nodes"]}
    observations = {item["node_id"]: item for item in export["observations"]}
    finishes: dict[str, float] = {}
    paths: dict[str, list[str]] = {}
    unknown = []
    for key in _ordered(list(nodes.values())):
        timing = observations.get(key, {}).get("timing", {})
        values = [timing.get(phase) for phase in PHASES]
        if any(value is None for value in values):
            unknown.append(key)
        parent = max(nodes[key]["depends_on"], key=lambda dep: (finishes[dep], dep), default=None)
        finishes[key] = (finishes[parent] if parent else 0) + sum(value for value in values if value is not None)
        paths[key] = (paths[parent] if parent else []) + [key]
    last = max(finishes, key=lambda key: (finishes[key], key))
    offsets = [observations.get(key, {}).get("timing", {}) for key in nodes]
    complete_offsets = all(item.get("start_offset_seconds") is not None and item.get("end_offset_seconds") is not None
                           for item in offsets)
    # The run origin is offset zero, including pre-node waiting; never sum parallel durations as elapsed time.
    elapsed = max(item["end_offset_seconds"] for item in offsets) if complete_offsets else None
    costs = [observations.get(key, {}).get("cost", {}) for key in nodes]
    currencies = {item.get("currency") for item in costs}
    known_cost = all(item.get("amount") is not None for item in costs) and len(currencies) == 1
    return {"dependency_path_seconds": finishes[last] if not unknown else None,
            "known_path_lower_bound_seconds": finishes[last], "path": paths[last], "unknown_timing_nodes": unknown,
            "observed_elapsed_seconds": elapsed,
            "cost": {"amount": sum(item["amount"] for item in costs) if known_cost else None,
                     "currency": next(iter(currencies)) if known_cost else None,
                     "provenance": ("estimated" if any(item.get("provenance") == "estimated" for item in costs)
                                    else "reported") if known_cost else "unknown"},
            "missing_observation_nodes": sorted(set(nodes) - set(observations))}


def render_markdown(document: Any, *, expected_subject: dict[str, str] | None = None) -> str:
    """Render only validated identifiers and numbers; no raw producer text is rendered."""
    export = export_telemetry(document, expected_subject=expected_subject)
    summary = summarize(export, expected_subject=expected_subject)
    def display(value: Any) -> str:
        return "unknown" if value is None else str(value)
    lines = ["# Execution report", "", "Advisory observations; CI references are not authenticated by this report.", "",
             f"Task: `{export['task_id']}`. Run: `{export['run']['id']}` attempt {export['run']['attempt']}.",
             f"Subject: `{export['subject']['type']}` `{export['subject']['revision']}`.",
             f"Graph: `{export['graph']['graph_id']}`.", "",
             f"Observed elapsed seconds from run origin: {display(summary['observed_elapsed_seconds'])}.",
             f"Dependency path model seconds: {display(summary['dependency_path_seconds'])}.",
             f"Known dependency path lower bound seconds: {summary['known_path_lower_bound_seconds']}.",
             "Model assumes unlimited parallel capacity and no unrecorded scheduling gaps; it is not a performance claim.",
             "Unknown durations never count as zero in the complete model. Parallel node durations are not summed as elapsed time.",
             f"Model path: {' → '.join('`' + key + '`' for key in summary['path'])}.",
             f"Cost: {display(summary['cost']['amount'])} {summary['cost']['currency'] or ''} ({summary['cost']['provenance']}).", "",
             "| Node | Status | Source | Queue s | Setup s | Execution s | Wait reasons | Repairs | Cost |",
             "| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- |"]
    observations = {item["node_id"]: item for item in export["observations"]}
    for node in export["graph"]["nodes"]:
        item = observations.get(node["id"], {})
        timing, cost = item.get("timing", {}), item.get("cost", {})
        values = [node["id"], item.get("status", "not_recorded"), item.get("source", {}).get("kind", "unknown"),
                  *(display(timing.get(phase)) for phase in PHASES),
                  ", ".join(item.get("waiting_reasons", [])) or "unknown", display(item.get("repair_cycles")),
                  f"{display(cost.get('amount'))} {cost.get('currency') or ''} ({cost.get('provenance', 'unknown')})"]
        lines.append("| " + " | ".join(str(value) for value in values) + " |")
    lines += ["", "Original references (no evidence status is inferred):", ""]
    references = set(export["run"]["links"])
    for item in export["observations"]:
        references.update(item["source"]["links"] + item["evidence_links"] + item["cost"]["source_links"])
    lines += [f"- <{link}>" for link in sorted(references)] or ["No original references recorded."]
    lines += ["", "Missing observations: " + (", ".join(summary["missing_observation_nodes"]) or "none") + ".",
              "Unknown phase timings: " + (", ".join(summary["unknown_timing_nodes"]) or "none") + ".", ""]
    return "\n".join(lines)


def _read_json(path: Path) -> Any:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("input exceeds telemetry size limit")
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON object key")
            obj[key] = value
        return obj
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--subject-type", choices=sorted(SUBJECTS))
    parser.add_argument("--revision")
    args = parser.parse_args(argv)
    try:
        if bool(args.subject_type) != bool(args.revision):
            raise ValueError("subject-type and revision must be supplied together")
        expected = {"type": args.subject_type, "revision": args.revision} if args.revision else None
        document = export_telemetry(_read_json(args.input), expected_subject=expected)
        content = (json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n" if args.format == "json"
                   else render_markdown(document, expected_subject=expected))
        if args.output.resolve() == args.input.resolve():
            raise ValueError("input and output must differ")
        args.output.write_text(content, encoding="utf-8")
    except (ValueError, OSError, TypeError, OverflowError, RecursionError):
        # Input values and paths may be sensitive; diagnostics must not echo them.
        print("execution telemetry: invalid input or unavailable output", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
