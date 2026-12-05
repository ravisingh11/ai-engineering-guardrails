# Completion-driven scorecards

The scorecard samples selected providers with a 30-second polling budget, then
renders their actual results. A missing, queued, running, skipped or unconfigured
provider stays unverified; a cancelled producer stays blocked. The eight-minute
job timeout also bounds API calls, validation, rendering and upload. The polling
budget is not a wall-clock service-level guarantee: API requests take additional
time, and queued runners have no guaranteed start time.

PR creation, edits, synchronization, reopening and native review events retain
immediate feedback. An allowlisted provider workflow completing schedules a
fresh collection, including after a failure, cancellation or rerun. This does not
reuse a previous scorecard or make the completion event evidence of a pass.
Manual scorecard dispatch remains available for an explicit commit subject.
External app check updates that do not complete an allowlisted Actions workflow
need another supported event or manual refresh; there is no privileged arbitrary
`check_run` trigger.

## Trust and freshness

1. The resolver executes the trusted scorecard runtime and reads GitHub metadata.
   It corroborates the source run ID, current attempt, completed status, owning
   repository, workflow name and exact path with the Actions API. Both the static
   trigger list and the selected authoritative/supplemental provider contracts
   constrain eligible workflow names and paths. Merely defining an alternative
   provider does not activate completion collection for it.
2. Each associated open PR gets a scorecard job named `Proof Scorecard`. A fresh
   API lookup supplies its current head, base and mutable metadata. Duplicate
   associations are deduplicated. Old attempts, in-progress reruns, stale heads,
   closed PRs and obsolete target-run bases do not schedule evaluation. A later
   duplicate event safely recollects current evidence.
3. Fork PRs are metadata only. When GitHub omits associations for a source-head
   PR run or manual dispatch, the resolver can recover them using the exact
   source commit. For target runs, declared run-bound JSON metadata artifacts can recover the
   exact head/base/ref before looking up current PRs. These files are parsed with
   fixed size limits and never extracted or executed. Ambiguous subjects are
   rejected. Target runs without an association or usable declared metadata are
   ignored because their run head may identify the base. Managed CodeQL default-setup completions must
   identify the exact `refs/pull/N/head` ref and selected managed workflow path.
4. The aggregator checks out trusted code and fetches candidate policy data
   without checking out or executing candidate code. Trusted policy, provider
   contracts, check identities and provenance validation remain authoritative.
   PR source changes to trusted producer paths still make affected evidence
   unverified. Changed-code coverage, documentation validation and dependency
   review also require the producer run's original PR head/base association to
   match the current comparison. An absent original base remains unverified; a
   current PR lookup cannot invent the base originally tested. Artifact-backed
   change-scope evidence retains its existing exact-base validation. Provider activation hints remain explicit and do not change status.
5. Per-PR concurrency replaces superseded collection jobs. Current source attempt,
   PR head, base, branch and mutable metadata are checked again before rendering.
   An API error fails closed. No artifact is interpreted as a passing result
   merely because its producer completed.

The opt-in `Test Verification` source is eligible only after its alternative
providers are selected in trusted configuration. Existing separate `Unit Tests`
and `Changed Code Coverage` sources remain supported. Provider names, stable
check identities, subject authority and enforcement modes do not change.

## Artifacts and badge compatibility

Ordinary PR scorecards retain version 2 source bindings and the artifact name
`proof-scorecard-RUN-ATTEMPT`. Completion scorecards use version 3 bindings with
truthful `event: workflow_run` and a `completion` record containing the scheduling
provider's run `id` and `run_attempt`. Their artifacts append `-pr-N` so multiple
PR jobs cannot overwrite one another. These are private publisher provenance
records; the public Proof evidence schema and evaluator remain unchanged.

The badge publisher continues to accept historical version 1/2 bindings. For
completion scorecards it independently verifies the scheduling source against
trusted selected providers, the current scorecard attempt, the open PR head and
exact base, and the trusted runtime. It rejects stale or ambiguous artifacts and
never relabels a completion as a PR event. When one run contains several current
PR scorecards, it tries the highest PR number first. Its existing monotonic run
and attempt ordering prevents an older completed collection replacing a newer
publication. Overall multi-PR workflow failure does not turn another PR's
independently rendered allow result into a failure.

Refresh the runtime, scorecard workflow and publisher together, merge them to
the trusted default branch, and validate real hosted runs before relying on
completion refreshes. GitHub loads `workflow_run` triggers from the default
branch. Old trusted runtimes cannot resolve these new metadata commands; a
candidate-branch workflow does not activate the feature. Rulesets and required
checks are unchanged; advisory controls remain advisory, disabled/manual
providers remain explicit, and missing enforced evidence still blocks.

## Acceptance evidence

Local regression tests cover exact source allowlists, selected alternatives,
fork recovery, managed CodeQL refs, current PR snapshots, multiple associations,
old and duplicate deliveries, reruns, cancellation, base/head/metadata changes,
provider activation, source bindings, badge publication and bounded collection.
Local fixtures establish behavior; they do not establish hosted activation.
Representative hosted acceptance must measure initial and completion collection
latency, source reruns and cancellation, a fork PR, head/base updates during a
run, multiple associated PRs, publisher freshness and actual stable check names.
