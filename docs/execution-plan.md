# Selection-aware local execution and dependency planning

`ai-toolkit check` runs local producers only for the operation and evidence
subject selected by the evaluated policy. Each local producer must be the
selected authoritative provider or an explicitly selected supplemental provider.
This gate applies before command configuration, shared setup, validators,
Semgrep and Gitleaks execution. An unselected command never runs merely because
its environment variable or `.proof/commands.json` entry exists. Displaying all
catalog controls does not widen execution.

Selected missing producers remain `not_run`; raw failures and blocked outcomes
retain their original status. Existing exact-clean-HEAD binding still applies to
local commit evidence. External evidence keeps its original subject and provider
identity; selection does not authenticate an external file. Artifact and environment scans require an explicit exact subject revision and
consume supplied evidence rather than executing commit producers. Scanner flags
retain their existing commit/artifact/environment scope. The graph separately
reports mutable pull-request requirements; it does not add a PR scanner. The
existing `change` and `release` operations and four Proof subject types are
unchanged.

## Inspect a dependency graph without running producers

```sh
python3 tooling/ai_toolkit checkpoint plan \
  --checkpoint pre-merge --target /path/to/repo \
  --graph --base-ref origin/main --json
```

Choose the intended trusted target ref independently before invoking this
command. It does not fetch, authenticate a platform target, or establish that a
local ref is current. Missing objects and malformed or incomplete base contracts
leave the graph unavailable. There is no candidate-configuration fallback.

The existing checkpoint plan continues reporting current installed configuration
and evidence observations. Its optional `execution_graph` separately routes
producers from the exact committed base policy, profiles, catalog and provider
configuration. The toolkit source repository may use its canonical source
configuration when the base has no installed policy. Candidate edits cannot
remove or downgrade producers from this graph. To adopt a policy change, review
and integrate it into the independently chosen base first. This graph is not an
executor and does not override the explicitly supplied configuration of a local
`check` invocation or the hosted workflow's trusted policy selection.

The canonical graph builder is `tooling/execution_plan.py`;
`tooling/checkpoints.py` loads its own distribution copy. The version 1 graph
records:

| Field | Meaning |
| --- | --- |
| `graph_id` | SHA-256 identity of the canonical graph payload before adding this field |
| `comparison_base`, `source_revision` | Original base and current source commit identities; neither is renamed on merge |
| `nodes[].id`, `depends_on` | Stable identifiers and known dependency edges, including configuration, subject, prerequisites, per-producer setup and producers |
| `selection` | Selected and inactive checks with the reason from the base operation/subject contract |
| Producer `role`, `mode`, `evidence_subject` | Authoritative or supplemental role, original policy mode and required evidence subject |
| Producer `scope` | Whole repository, comparison range, PR, artifact or environment; command tests keep their complete configured scope |
| Prerequisite `files`, `variables`, `enabled_values`, `credential_names` | Declarative requirements, exact public enablement values and tracked presence in the base; no credential values or command text |
| `cost.estimate` | Always `null` until actual measurement is available; no invented savings or duration |

All base-selected applicable producers remain in the graph, including when a
change only touches documentation. Checkpoint placement is a recommendation,
not a path-based skip. There is no affected-test selector, dependency installation,
network access, scanner execution, setup execution, or credential inspection.
`local_scan_supported` identifies an available local adapter; it does not claim
that a runner exists for the chosen checkpoint. Provider surface hints follow adoption in the committed
base, including independent artifact provenance; candidate-only workflow files
cannot change those prerequisites. Known prerequisites are a
partial dependency model, not an execution schedule or a passing setup check.
Shared command setup remains per producer; the graph does not imply reuse.

Planning never emits passing evidence or grants authorization. Existing
checkpoint runners, receipt verification and hosted merge requirements retain
their own contracts. Core stays advisory; no workflow, hook, enforcement or
provider activation changes are made by planning. See [checkpoint commands](checkpoints.md)
and [producer authority](proof/producer-contract.md).

## Runtime update

Installed consumers need the refreshed `.proof/scan.py` and
`.proof/checkpoints.py`, plus the new `.proof/execution_plan.py` helper. Use the
supported toolkit update/install flow and review modified-file conflicts; do not
replace consumer-owned helper paths silently. The scanner's internal
`local_evidence` API now requires an explicit effective `selected` mapping.
An empty mapping executes no producers. This is not a new Proof policy or
evidence schema version.
