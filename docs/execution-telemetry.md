# Portable execution telemetry

The execution telemetry exporter provides read-only, advisory metadata for a
specific task, run attempt, selected graph and evidence subject. A consuming
application can ingest the JSON and display its own job report. This repository
contains a generic Markdown report and an adapter contract; it does not contain
an application dashboard or a live ingestion service.

The exporter runs no checks, reads no environment variables, contacts no service,
and grants no authority to change policy, merge or deploy. `passed` is a recorded
observation, never an evaluator decision or proof of platform enforcement. All
CI claims remain `ci_reported` with `authentication: not_verified`; local results
remain `local_observation`. A platform URL is a reference, not authentication.

## Export and report

From a source checkout:

```sh
python3 tooling/execution_telemetry.py \
  --input examples/execution-telemetry/synthetic-run.json \
  --subject-type git-commit \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --format json --output /tmp/execution-export.json
python3 tooling/execution_telemetry.py \
  --input /tmp/execution-export.json \
  --subject-type git-commit \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --format markdown --output /tmp/execution-report.md
```

The [synthetic input](../examples/execution-telemetry/synthetic-run.json) and
[rendered example](../examples/execution-telemetry/synthetic-report.md) illustrate
parallel nodes and a scheduling gap. Their identifiers, references, statuses and
times are invented fixture data, not measured repository performance or CI
evidence. No improvement percentage or expected savings is inferred from them.

The CLI requires distinct input and output paths, limits input to 2 MB, rejects
duplicate JSON keys, and emits a generic error without echoing potentially
sensitive input. Invalid input does not replace an existing report. The Python
API exports `export_telemetry(document, expected_subject=...)`,
`summarize(document, expected_subject=...)` and
`render_markdown(document, expected_subject=...)` using the standard library.

## Adapter contract, version 1

[The export schema](../proof/execution-telemetry.schema.json) defines the
allowlisted JSON fields. The runtime additionally checks identities, graph
references/cycles, numbers, URL safety, dependency ordering and timing arithmetic.
Unknown fields are dropped at every export boundary. The output is deterministic
for the same input, with nodes and observations ordered by node ID.

| Field | Meaning and missing-value rule |
| --- | --- |
| `version`, `kind` | `1`, `execution-telemetry`; incompatible versions fail closed. |
| `read_only`, `authorization_granted` | Always `true`, `false`. |
| `task_id` | Public, non-sensitive identifier owned by the adapter. |
| `subject` | Exact `{type, revision}`; Git commit/tree revisions require full lowercase 40- or 64-character object IDs. |
| `run` | Original public run ID, positive attempt number and original public HTTPS links. |
| `graph` | Original declared `graph_id`, with all selected nodes `{id, depends_on}`. |
| `observations` | At most one observation per selected node in this run attempt. Missing nodes remain missing, never passed. |
| Observation identity | `node_id`, exact `subject`, `run_id`, `run_attempt`; mismatch or duplicate is rejected. |
| `status` | `passed`, `failed`, `blocked`, `not_run`, `running`, or `unknown`; preserved as unverified display metadata. |
| `source` | `kind: local_observation` or `ci_reported`, forced `authentication: not_verified`, original `links`. |
| `timing` | Nullable nonnegative `queue_seconds`, `setup_seconds`, `execution_seconds`, `start_offset_seconds`, `end_offset_seconds`; missing fields export as `null`. |
| `waiting_reasons` | Controlled labels: `dependency`, `approval`, `capacity`, `repair`, `external`, `unknown`. Empty means unrecorded. No free-text reasons. |
| `repair_cycles` | Nullable nonnegative count recorded by the adapter; unknown is `null`, not zero. |
| `evidence_links` | Original public references; these never upgrade an observation into authenticated evidence. |
| `cost` | Nullable `amount` and `currency`, `provenance: reported`, `estimated`, or `unknown`, and `source_links`. Known costs require currency and a provenance link. Unknown amounts remain `null`. |

The input may supply `execution_graph` directly from the graph planner instead of
`graph`; only `graph_id`, node IDs and dependencies are retained. Planner paths,
commands, scope metadata and configuration details are not exported. Graph IDs
are retained as declared correlation identifiers, not recomputed or authenticated
from this reduced representation. Missing dependencies, duplicate nodes or edges,
cycles, and observations outside the selected graph are rejected. Configuration,
subject, setup and prerequisite nodes remain in the graph; they need observations
for a complete timing model. An explicitly measured zero is acceptable, but the
exporter never supplies a zero for them automatically.

Consumers should always supply `expected_subject` or CLI subject arguments from
an independently resolved target. Without them, the exporter only verifies
internal agreement, not freshness against a current checkout or PR. Evidence from
an earlier commit or run is rejected when its identity differs. Do not rewrite
subjects or original links after a rebase, base change, squash or merge. Export a
separate run attempt for retries and retain the earlier attempt; `repair_cycles`
is a display count, not a substitute for that history.

## Timing and critical-path interpretation

All offsets use one adapter-defined monotonic run origin, in seconds. A node's
start is when its dependencies have completed and its own queue interval begins;
end is the completion of its execution interval. Queue, setup and execution are
non-overlapping phases. Dependency waiting before that start is represented by
the dependency edges and offsets, not counted again as node queue time. A platform
adapter whose job creation timestamp predates dependency readiness must normalize
its queue interval accordingly or leave those phase durations unknown.

Known phases cannot exceed the start/end interval. When all three phases are
known, their sum must equal that interval. A known child start before a known
parent end is rejected. The exporter does not infer missing timestamps from a
status, a command, a workflow file, or a different attempt.

The report computes the longest path through the dependency DAG, summing queue,
setup and execution on each path while allowing independent nodes to run in
parallel. This is a **dependency path model**, assuming unlimited parallel
capacity and no unrecorded scheduling gaps, not a claim to reconstruct the actual
critical path of a shared runner fleet. If any selected phase is unknown, the
complete model is `null`; a separately labelled known-path lower bound includes
only recorded durations. Its path can change when missing values become known.

Observed elapsed time is the maximum node end offset from the run origin, only
when every selected node has start and end offsets. This includes pre-node and
between-node gaps. It never adds parallel durations together. Differences between
the model and observed elapsed can include resource contention, approvals,
external waits and unrecorded scheduling delays; no cause or savings is inferred.
Waiting labels identify only adapter-reported reasons, without allocating time.

Costs are aggregated only when every selected node has a known amount in the
same currency. No exchange conversion, assumed free tier or missing-as-zero
fallback exists. If any constituent is estimated, the total remains estimated.
Per-node cost provenance and original links remain available even when a total
is unknown. Reported cost is an adapter claim, not a billing verification.

## Privacy and external integration

No raw command, environment, output, exception message, arbitrary wait text or
unknown payload is copied into the export or report. Identifiers use a bounded
public token alphabet, and reports reject HTML/Markdown delimiters. Links require
HTTPS and reject user credentials, query strings, fragments and percent escapes;
pre-signed artifact URLs are therefore unsuitable. Reports do not fetch links.

An allowlist is not a secret detector. The adapter must choose public opaque task,
run, graph and node IDs and scrub sensitive path segments from public references
before calling the exporter. Do not place customer names, private paths, access
tokens or secrets in identifiers or URL paths. A downstream UI must still escape
all values for its rendering context and must not automatically fetch arbitrary
links from an ingested document.

An external trusted importer can authenticate its CI provider using its own
credential boundary, retrieve the original run/check metadata, validate repository,
subject and attempt, and keep that authentication result separately from this
telemetry document. It must bind any authenticated evidence to the original exact
subject and use the repository's existing evidence/evaluation contract. It must
not infer authentication from `source.kind`, URLs, statuses or this report. This
version intentionally provides no field to claim verified CI evidence.

For a consuming application such as Binomial, remaining work is its adapter,
transport, authentication, persistent ingestion, deduplication key
`(task_id, run.id, run.attempt, subject.type, subject.revision, graph.graph_id)`,
privacy review and live provider/billing integration. None is activated by adding
this helper or schema. No platform enforcement or workflow settings change.

## Acceptance evidence

The focused suite `python3 -m unittest tooling.tests.test_execution_telemetry`
checks parallel paths, scheduling gaps, missing durations/observations, identity
mismatches, duplicate keys/nodes/edges, graph cycles, invalid numbers, timing
arithmetic, repair counts, unknown/estimated costs, redaction, unsafe links and
Markdown/HTML injection. It also checks schema field/enumeration parity and the
CLI's preservation of existing output on invalid input. These are local tests;
they do not execute or authenticate CI producers or validate a live integration.
