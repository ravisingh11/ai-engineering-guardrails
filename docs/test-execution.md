# One instrumented test execution

The toolkit source repository can run its shared suite inventory once and reuse
that execution for separate unit-test and changed-code coverage feedback. This
is optional. Ordinary `tooling/test.sh` and `tooling/changed_code_coverage.sh`
continue to run independently unless reuse is explicitly selected.

This adapter belongs to the toolkit source repository: it uses
`tooling/test-suites.sh`, coverage.py, and the toolkit's subprocess coverage
surfaces. It is not installed into consuming repositories. A consumer needs an
explicit adapter for its own instrumented command, complete test-result report,
coverage report and scope. Missing consumer configuration remains unavailable;
copying this example does not establish consumer test or coverage success.

The source coverage configuration includes the production `tooling/test_execution.py`
adapter. Test exclusions target test directories and the demo's test modules;
a production module's `test_` prefix does not exempt it from measurement.

## Local execution

Commit candidate source changes first. The adapter rejects changed tracked
files and untracked files, and rejects `assume-unchanged`/`skip-worktree` index
flags without changing the index. It rejects configured Git clean/smudge filters,
replacement refs/grafts, shallow or partial/promisor clones and custom Git object/index
locations before status or comparison operations. Git identity reads disable
replacement interpretation, lazy fetching, filesystem monitors and hooks.
Physical source bytes and executable modes must match HEAD independently of
Git's stat cache and attributes. Unsupported byte transformations remain
unavailable; outputs live under ignored `.artifacts/`.
Install `tooling/requirements-ci.txt` and the Semgrep 1.175.0 fixture-test
prerequisite in the Python environment used for every command. Select the actual immutable comparison base and a fresh execution name:

```sh
export PROOF_COVERAGE_BASE_REF="$(git rev-parse --verify 'origin/main^{commit}')"
export PROOF_TEST_EXECUTION_SESSION="$(python3 -c 'import uuid; print(uuid.uuid4())')"
python3 tooling/test_execution.py run --directory candidate-1 \
  --base "${PROOF_COVERAGE_BASE_REF}"
export PROOF_TEST_EXECUTION_DIR=candidate-1
tooling/test.sh
tooling/changed_code_coverage.sh
unset PROOF_TEST_EXECUTION_DIR
```

Suite processes disable bytecode writes so instrumented subprocesses do not
pollute source and fixture trees. `run` executes every inventory entry once
under instrumentation, then attempts
coverage combination and XML export even when a suite fails. It retains the
original suite test/log exit codes and all three orchestration exits. Its exit
is nonzero when any stage fails or any suite lacks a complete unittest summary
with at least one actually passing test. All-skipped and all-expected-failure
suites cannot support passing results. In particular, an optional Semgrep suite
that skips every test because Semgrep is unavailable makes this adapter's
execution unavailable for passing reuse; install its actual prerequisites or
retain the standalone commands with their original scope. Never relabel those
skips as successful test execution.
A failed coverage export can coexist with passing unit tests; failed or
incomplete tests can never support a passing coverage result. The comparison
runs separately and uses the exact resolved comparison commit.

A selected receipt that is invalid fails closed; it never triggers a silent
rerun or uses an older report. Unset `PROOF_TEST_EXECUTION_DIR` to explicitly
return to the standalone fallback. Every new execution requires a new name;
existing executions are not overwritten. Receipts remain under
`.artifacts/proof/test-executions/<name>/`, together with logs, raw coverage data
and `coverage.xml`. Keep failed-run files when diagnosing a failure.

## Receipt scope and limits

The receipt records the clean Git HEAD and base commits, canonical checkout
path, origin URL fingerprint, suite inventory, actual command vectors, Python
and package versions, executable fingerprints and toolkit coverage configuration.
Local reuse requires the same explicit session. GitHub reuse requires the same
repository, workflow, run ID, run attempt and producer job. It expires after six
hours. Outputs are SHA-256 checked; symlinks, missing files, changed logs,
malformed coverage XML, missing subprocess surfaces, absent suite summaries
and zero-test suites are rejected. Receipt metadata is limited to 128 KiB and
each checked output to 32 MiB. Oversized files cannot support reuse; these
limits do not cap subprocess disk usage while a producer runs.

Known Python environment inputs are fingerprinted. Declare any additional
runtime inputs *before execution* with, for example,
`PROOF_TEST_EXECUTION_ENV_KEYS=APP_MODE,FEATURE_FLAGS`. Values are hashed rather
than written to the receipt. The repository owner must identify all meaningful
runtime inputs and control ignored files, external services, clocks and mutable
resources. The helper cannot infer those dependencies. This source adapter does
not promise reproducible execution for undeclared runtime state.

This is a **self-reported execution record**, not signed provenance or a Proof
evidence document. Hashes detect changed files relative to the record; a source
process able to replace both files and record can forge self-reported data.
Never use local records to manufacture authoritative GitHub checks, accept
artifacts from another workflow/run/attempt, or relabel evidence after a head,
base, configuration or toolchain change. Original evidence identities survive
PR edits, reruns and merges. A new commit requires its own execution.

## Optional hosted source example

[The Test Verification template](../workflows/test-verification.yml) is source
only and is neither installed nor activated by default. It requires a checkout
of this toolkit source, not an installed `.proof/` consumer. It starts no
privileged workflow and uses read-only repository permissions, head-pinned
checkouts, disabled persisted credentials and pinned artifact actions.

After representative hosted validation and an explicit repository adoption,
copy the template to `.github/workflows/test-verification.yml` and set repository
variable `PROOF_COMBINED_TEST_VERIFICATION` to `toolkit-source-v1`. The example installs Semgrep 1.175.0 as well as the CI requirements in each
matching isolated toolchain so the declared Semgrep suite actually executes.
The `instrumented-tests` producer executes the suites once and uploads only the
receipt, XML and logs. Separate result jobs download its exact artifact ID from
`needs.instrumented-tests.outputs.artifact-id`; no artifact-name search,
cross-workflow cache or externally supplied run ID is accepted.

Both result jobs validate the same head/base and current toolchain. The explicit
`--producer-job instrumented-tests` exception permits cross-job consumption
only inside `Test Verification` with matching repository/run/attempt identity.
It does not relax any source, base, configuration, command or file hash check.
The coverage job compares changed lines only after that validation. Missing
artifacts and producer/setup failure leave results failed or unavailable.
Artifact upload and dependent result jobs use `always()` so results can be
inspected after producer failure. The producer retains its original failed
job conclusion; its raw test failure also causes both result jobs to fail.

| Control | Alternative provider ID | Hosted check name |
| --- | --- | --- |
| Unit tests | `github-actions-combined-unit-tests` | `Verification Unit Tests` |
| Changed coverage | `github-actions-combined-changed-code-coverage` | `Verification Changed Code Coverage` |

These are separate optional providers. Existing `Unit Tests` and
`Changed Code Coverage` workflows, provider selections and ruleset check names
remain unchanged. Enabling this example alone runs additional checks and does
not reduce existing executions. To adopt consolidation, separately select the
alternative providers, confirm exact workflow/job provenance and failure
behavior, update any required-check ruleset names, then explicitly retire the
legacy producers. Keep every control advisory until representative hosted
results verify the migration. A workflow file or a local receipt does not prove
activation, successful collection or enforcement.

After selecting either alternative provider, `doctor --github OWNER/REPO`
reports `PROOF_COMBINED_TEST_VERIFICATION` as a required repository variable.
The exact value is `toolkit-source-v1`: missing/unreadable metadata remains
unverified, and an empty or different value needs action. Local activation
inspection applies the same exact-value requirement. The read-only checkpoint
execution graph lists the variable and expected value as prerequisites; neither
configuration nor graph presence proves that the producer ran.

The toolkit's full repository validation still includes both standalone
commands by default. An owner may explicitly run the documented single-run
sequence for local feedback, but must report that exact scope. Hosted adoption,
consumer command adapters and enforcement are separate decisions.
