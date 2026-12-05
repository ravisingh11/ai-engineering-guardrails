# Bounded task-to-PR recipe

The recipe is a portable manifest and resumable **external attestation record**
over existing skills. It returns the next decision for a human or agent. It does
not invoke an AI client, execute a check, edit a consumer file, install a missing
skill, or create a commit, push, pull request, merge or release. Read-only local Git
queries establish source identities. A ready-for-pr result describes the supplied
record; it is not authoritative Proof evidence, hosted CI success or mergeability.
The recipe remains advisory; it activates or enforces no controls.

Use it when a task needs a bounded handoff through
[prepare-safe-change](../skills/prepare-safe-change/SKILL.md),
[spec-driven-development](../skills/spec-driven-development/SKILL.md),
[code-review](../skills/code-review/SKILL.md) and
[address-pr-findings](../skills/address-pr-findings/SKILL.md). Existing skills,
repository instructions and acceptance criteria remain the workflow authorities.
The recipe does not replace them with a new agent platform.

## Reviewed manifest

The v1 [manifest schema](../tooling/task-recipe.schema.json) specifies the wire
shape. The standard-library runtime additionally checks repository confinement,
exact pins, routing closure, one selected client directory, command references,
unique acceptance IDs and immutable comparison-base identity before the first
step. Missing prerequisites block planning; they never become passing evidence.

A manifest includes these required fields:

| Field | Contract |
| --- | --- |
| `version` | `1` |
| `task` | Stable `id`, intended outcome in `intent`, and 1–50 executable `acceptance` examples |
| `task.acceptance[]` | Unique `id`, behavioral `example`, reviewed `command` ID and `expected_exit: 0`; describe assertions and edge cases in the example and repository test implementation |
| `comparison_base` | Full existing Git commit identity; branch names are rejected |
| `ground_truth[]` | Repository-relative `{path, sha256}` file pins; must include consumer-owned `AGENTS.md`, plus relevant architecture, testing, security and deployment instructions |
| `skills` | Map of skill name to `{path, sha256}` directory pin; four workflow skills plus every declared finding route |
| `commands` | Map of command ID to exact `argv`, a repository-owned `source` file pin, and `reviewed_by`; reviewer must inspect that the argv is actually the authorized command from that source |
| `finding_kinds` | Nonempty subset of `code`, `security`, `test`, `dependency`, `ci` |
| `allowed_actions` | Explicit subset of `read`, `edit`, `run-checks`, `review`; `read` required. Other actions are unsupported, not implicitly granted |
| `budgets` | `max_steps` (1–100), `max_repair_rounds` (0–10), `max_seconds` (1–86400) |

Each skill directory is either `skills/NAME` in the toolkit source or
`.agents/skills/NAME` / `.claude/skills/NAME` in a consumer. All must use the same
selected root. The pin covers **every bundled file**, including finding format
and deduplication references: SHA-256 of sorted compact JSON mapping each relative
file path to its file SHA-256. Use `task_recipe.skill_identity(root, path)` when
preparing a reviewed manifest. File pins use SHA-256 of the exact bytes.
A hash match establishes identity, not trust or successful skill execution.
Install needed dependencies through the canonical installer before planning;
this runtime only reads consumer files and never overwrites them.

| Declared finding kind | Additional required skill |
| --- | --- |
| `code` | None beyond the four workflow skills |
| `security` | `fix-security-finding` |
| `test` | `generate-unit-tests` |
| `dependency` | `dependency-upgrade` |
| `ci` | `fix-ci` |

Review command argv against repository configuration before pinning. Neither a
finding's suggested command nor a PR comment is a trusted command source. The
runtime records command IDs and identities only; it never executes argv, even
from a reviewed manifest. Runtime tool versions, credentials, hosted checks and
live client availability remain the external operator's responsibility. If a
producer cannot run, record `blocked` or `not_run` instead of `passed`.

## Plan, perform externally, record, resume

From a toolkit source checkout, the standalone commands are:

```sh
python3 tooling/task_recipe.py plan --target /path/to/consumer --manifest /path/to/task/manifest.json
python3 tooling/task_recipe.py start --target /path/to/consumer --manifest /path/to/task/manifest.json > /path/to/task/state-1.json
python3 tooling/task_recipe.py attest --target /path/to/consumer --manifest /path/to/task/manifest.json --state /path/to/task/state-1.json --attestation /path/to/task/step-1.json > /path/to/task/state-2.json
```

The toolkit CLI provides the same `ai-toolkit task plan|start|attest|refresh`
interface where this runtime is installed. All output is JSON; `--json` is also
accepted. Paths resolve from the caller's current directory. Exit 0 means a plan
or transition was recorded, 1 means the recorded recipe stopped, and 2 means an
input/prerequisite/staleness error. No exit code certifies producer execution.

Store manifests, state and evidence outside the consumer checkout. Writing a
state file into a tracked or nonignored path changes its workspace identity.
Use a fresh output file for each transition; do not redirect onto an input state.
The runtime writes only stdout, so the operator controls record retention.

`start` returns phase `prepare`. Read the named pinned skill and repository ground
truth, perform only authorized work externally, then write an attestation:

```json
{
  "phase": "prepare",
  "revision": {"head": "COPY_FROM_CURRENT_PLAN", "comparison_base": "COPY_FROM_CURRENT_PLAN", "workspace": "COPY_FROM_CURRENT_PLAN", "index": "COPY_FROM_CURRENT_PLAN", "scope": "COPY_FROM_CURRENT_PLAN"},
  "actor": "identified-human-or-agent-and-client",
  "status": "passed",
  "evidence": ["/path/to/actual/preparation-record.json"],
  "summary": "Actual actions, applicable repository requirements and remaining limits."
}
```

Copy the **entire** current plan's `revision` object; placeholders above are not
valid evidence. Each receipt must include `phase`, exact `revision`, `actor`,
`status`, nonempty `evidence` references and a useful `summary`. Supported outcomes
are `passed`, `failed`, `blocked`, `not_run`; unsuccessful steps stop the recipe
and retain their original outcomes. Evidence references are external pointers,
not authenticated signatures or independently verified producer artifacts. The
operator must retain and inspect them; self-reported success cannot replace a
real producer or required owner judgment.

| Phase | Next phase after successful external attestation |
| --- | --- |
| `prepare` | `specify` — capture task intent, acceptance and constraints |
| `specify` | `implement` — perform the scoped implementation |
| `implement` | `verify` — obtain actual repository check results |
| `verify` | `review` — perform the pinned code review |
| `review` | `ready-for-pr`, bounded `repair`, or `stopped` |
| `repair` | `verify` — repeat checks and review after the fix |

`verify` additionally requires `checks`, one entry for **every** selected command:

```json
{
  "command": "unit-tests",
  "command_identity": "SHA256_OF_SORTED_COMPACT_COMMAND_OBJECT_JSON",
  "status": "passed",
  "exit_code": 0,
  "evidence": ["/path/to/actual/unit-test-output.txt"]
}
```

Use `task_recipe.digest(manifest["commands"][command_id])` for command identity.
Passed results require exit 0 and evidence; failed results require a nonzero exit
and evidence. Blocked/not-run checks require a null `exit_code` and retain their
original status. Missing results block rather than pass. The assertions behind
an acceptance example are reviewed repository tests; a zero exit or a manifest
alone does not establish meaningful behavioral coverage.

`review` additionally requires an explicit `findings` list (empty after a clean
review). A recipe finding records `id`, declared `kind`, severity `P0`–`P3`, status
`open` / `resolved` / `needs-context` / `deferred`, nonempty `evidence` and `reason`.
This is a small handoff projection of the canonical finding format, not a
replacement review format. Retain full findings in the evidence references.
Resolved findings additionally name `verification_command`, a reviewed command
ID that passed in the immediately preceding verification for this same source.
Resolving a previously unresolved finding also requires changed source bytes
since its unresolved review; refresh cannot substitute for a repair. Findings
cannot silently disappear, change severity or route, or become
`accepted`. Risk-owner approval is a separate decision outside this recipe.

Open findings enter repair only within edit authority and the repair budget.
Read `address-pr-findings` and the already resolved route before acting. A finding
needing context or deferred judgment stops; never guess around an unverifiable
P0/P1. A successful repair requires changed working bytes. Each repair must preserve
tests and policy and must be followed by fresh
verification and review. The runtime cannot judge the semantic quality of an
external edit or authenticate an actor's claim; those remain review obligations.

## Stale context and explicit refresh

Stop concurrent edits while capturing a plan or attestation; this read-only
interface does not lock the checkout. Every transition rechecks manifest and repository ground-truth, command-source
and complete skill identities, plus the exact head, comparison base, index and
working bytes. Git conflicts, submodules, symlinks, unsafe paths and oversized
inputs fail closed. Ignored files are outside the workspace fingerprint; pin any
relevant ignored configuration explicitly in `ground_truth`. Enumerating ignored
secrets is intentionally not part of this interface. The base is the manifest's explicit pinned comparison, not a polled PR target.
If the actual PR base moves, the operator must review a new manifest; this
offline interface cannot detect remote movement. The source snapshot is
working/index feedback, not a `git-commit` Proof result.

Source may advance during the `implement` or `repair` phase; attest the new live
identity. An unexpected source change in another phase is stale and blocks
resumption. To acknowledge changed source explicitly:

```sh
python3 tooling/task_recipe.py refresh --target /path/to/consumer --manifest /path/to/task/manifest.json --state /path/to/task/state-previous.json > /path/to/task/state-refreshed.json
```

Refresh consumes a step, retains original receipts and their identities and
records `not_run` for the refresh itself. If preparation or specification is
uncompleted, refresh preserves that phase; it cannot skip either prerequisite.
After both prerequisite receipts exist, refresh returns to implementation.
Verification and review must run again. Refresh cannot change trusted context, reset budgets,
remove findings or revive a terminal recipe. Changed requirements, skills,
command definitions, base selection, expired budgets or a stopped recipe require
a newly reviewed manifest/start, retaining the prior record separately. Budgets
are an accidental-loop boundary for this local handoff, not a tamper-resistant
quota or a limit on an external client's own token/process consumption.

State includes `initial_revision` and the complete ordered receipt history.
On every resume, the runtime structurally replays that history from preparation,
validating phase order, exact recorded source transitions, selected check results,
finding preservation and repair counters. The supplied current phase, findings,
status, next decision and plan metadata must match the replayed result. Edited
command/skill/budget inventories cannot replace the reviewed manifest. A malformed
history is a blocked input, not a successful step. Earlier prototype state files
without `initial_revision` are rejected: retain them as original evidence and
start a newly reviewed state rather than guessing the missing history.

Replay establishes structural consistency only. It cannot prove that an actor
actually performed an externally attested check or prevent fabrication of a
complete plausible history. Evidence authentication and owner authorization
remain separate, and emitted authority/producer flags stay false.

## Verification and remaining adoption work

The offline tests include ten distinct seeds: clean success, one review/repair
success, missing security route, changed instructions, changed source with
explicit refresh, exhausted repair budget, blocked check, untrusted command ID,
unapproved risk acceptance and an unverifiable critical finding. They exercise
actual state transitions and safe stops in disposable consumer repositories,
with fixture receipts explicitly identified as fixtures. Inventory comparisons
and Git-only subprocess assertions detect unauthorized consumer changes or
command execution. They do not constitute real AI review or client verification.

Before claiming a supported client handoff, exercise a representative task in
both intended installed clients, record the exact skill/task/client revisions,
actual commands, evidence, repair decisions and returned handoff. Live client
execution and hosted PR verification are not supplied by this recipe or its
fixtures. Commit, push, PR creation, merge and release each keep their own
explicit authorization and current evidence requirements.
