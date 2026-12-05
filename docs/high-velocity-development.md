# High-velocity development candidate

The v2.4.0 candidate connects selective verification, checkpoint graphs, bounded
task handoffs and execution reporting. These are opt-in capabilities beside the
existing Proof contracts. Existing control selections, advisory defaults and
GitHub merge requirements are unchanged.

## What each component owns

| Component | Responsibility | Evidence boundary |
| --- | --- | --- |
| Toolkit | Repository-neutral planning, producer execution, task-state contracts and reports | Original subjects and raw outcomes remain explicit |
| Proof | Evaluate selected authoritative evidence for the requested operation and subject | A planning graph or local attestation is not authoritative CI evidence |
| Agent client | Perform the chosen skill step using application ground truth | Installation or an attested claim does not prove real client execution |
| AgentBay | Optional discovery and distribution of pinned skills/recipes | Discovery is not provider authority |
| Application repository | Business intent, architecture, commands, environments and allowed actions | Own and review application facts and execution scope |
| Engineering intelligence consumer | Authenticate external run data and explain critical paths, waits and cost | Local observations remain distinct from verified platform data |

## Operator entry points

- [Execution graph](execution-plan.md): use the existing checkpoint planner to
  inspect selection from an explicit trusted comparison base. It does not narrow
  affected tests by guessing, execute commands, grant permissions or create new
  Proof operations. Missing prerequisites and unknown costs remain visible.
- [Single test execution](test-execution.md): a toolkit-source adapter can retain
  one instrumented run and validate reuse of its tests and coverage artifacts.
  Existing standalone commands remain available; no cross-revision result is
  relabeled. This is a source-owned example, not a universal application test command.
- [Completion-driven scorecards](scorecard-completion.md): trusted completion
  metadata refreshes a current PR snapshot with bounded collection. Providers,
  workflow paths, attempts, subjects and PR identities are checked. Incomplete
  work never becomes passed, and privileged aggregation executes no PR code.
- [Task-to-PR handoff](task-to-pr.md): a reviewed manifest resolves skill and
  command identities before recording bounded, resumable step attestations.
  The runtime records externally performed work and returns the next decision;
  it does not launch an agent or independently authorize a commit, merge or deploy.
- [Execution telemetry](execution-telemetry.md): export redacted observations and
  a dependency timing report. Unknown durations and costs stay unknown, local
  claims remain unauthenticated, and a parallel dependency model is labeled as a
  model. Live application ingestion and billing integration require a consumer adapter.

These entry points are designed for the selected agent client and preserve the
application's ownership. Independent security jobs retain credential isolation.
A source workflow, schema, fixture or passing unit suite is not a demonstration
that a live service, client or consuming application has been verified.

## Adoption and migration

1. Preview the candidate installer/update in a test consuming repository. New
   helpers extend the runtime inventory; installer ownership and conflict handling
   continue to preserve consumer-kept files. The source CLI uses its trusted
   distribution for read-only planning/inspection.
2. Start with the execution graph and a small repository-owned task manifest.
   Review selected checks, source/skill/command identities, scopes and missing
   prerequisites. Existing `change` and `release` operations retain their contracts.
3. Exercise real success, failed/blocked execution, stale subject, changed base,
   rerun, cancellation, missing dependency and interrupted-task cases.
4. For single-execution hosted verification, explicitly adopt
   `workflows/test-verification.yml` and its documented toolkit-source prerequisites.
   The alternative providers are `github-actions-combined-unit-tests` and
   `github-actions-combined-changed-code-coverage`; their distinct checks are
   `Verification Unit Tests` and `Verification Changed Code Coverage`. They are
   unselected by default and no Core/starter/GitHub installation changes activation.
   The opt-in variable is `PROOF_COMBINED_TEST_VERIFICATION=toolkit-source-v1`.
5. Confirm exact workflow/helper provenance and compare compute use and wall-clock
   results in a representative repository. Review any required-check migration
   separately. Deselecting a provider does not stop its old workflow, so the
   adopter must explicitly retire duplicate execution after observing replacement
   checks. Never remove a required check while its replacement is unverified.
6. Feed execution observations to the consuming intelligence system with their
   original provenance. Authenticate external CI independently; do not promote
   local receipts or task attestations to verified provider evidence.

## Unchanged contracts and remaining activation

- The existing 33 controls and their scoring/authority semantics remain intact.
- Core remains advisory. AI review remains advisory-only. No branch protection,
  provider credential or enforcement mode is changed by these additions.
- Early/index observations retain their own scopes. PR-head evidence is never
  relabeled as the actual squash/merge result, artifact or environment.
- Real external provider demonstrations, live agent-client task demonstrations,
  consuming-application coverage adapters and intelligence-service ingestion
  remain separately verified adoption work.
- Runtime-soak, deployment and platform settings require the application's
  explicit configuration and authorization. These utilities do not enable them.

Use the [first-result guide](first-result.md) for basic installation and the
[activation index](activation.md) for the exact provider prerequisites of each
selected control. Keep the [recorded verification summary](verification-status.md)
separate from new execution observations.
