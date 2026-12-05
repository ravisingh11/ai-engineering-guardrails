# Adoption export contract, version 1

The candidate source CLI exports JSON without running producers or changing
files, credentials, hooks, workflows or platform settings:

```sh
tooling/ai-toolkit adoption --target /path/to/application > adoption.json
```

Inspection runs the CLI distribution's diagnostic helpers. It reads the target's
configuration as data and never imports its installed diagnostic/command helpers.

The command retains doctor's exit status: 1 means configuration gaps, 2 means
a usage/runtime error. A valid report with gaps is still useful to a collector.
Parse the document before interpreting its exit status. This feature is not in
the published v2.3.4 archive.

| Field | Meaning |
| --- | --- |
| `version`, `kind` | `1`, `toolkit-adoption`; reject unsupported versions |
| `operation` | `change` or `release` |
| `components` | Installed component states, without machine paths |
| `checks[].id`, `provider` | Catalog identity and selected authoritative provider |
| `selected`, `mode` | Policy selection, independent of execution |
| `installed` | Declared prerequisite files are present |
| `configured` | No gaps detected by the diagnostic; no execution guarantee |
| `configuration_source` | `environment`, `.proof/commands.json`, `unconfigured`, invalid configuration, or null |
| `executed` | True only when a local report claims passed/failed; otherwise null (unknown) |
| `verified` | Always false: this export does not authenticate local-file provenance |
| `enforced.policy` | Whether policy selects enforced mode |
| `enforced.platform` | Always null: branch protection was not inspected |
| `subject` | Original observed evidence type and revision; null when absent |
| `current_head`, `bound_to_head` | Current commit identity and whether the original subject matches |
| `evidence.status` | Original passed, failed, blocked, not_run or missing status |
| `evidence.trust` | `unverified-local-file` |
| `evidence.links` | GitHub Actions run/attempt links extracted from the recorded result; not authenticated |
| `gaps`, `guide` | Diagnostic gaps and activation documentation |

Consumers such as engineering intelligence collectors can aggregate adoption
without confusing it with assurance. Authenticate original provider run records
and their subject before establishing verification in their own model. A forged
local file can claim execution; matching HEAD alone cannot establish trust.
Stale and mismatched subjects retain their original revision and raw status.
Never convert missing data into false certainty or infer platform enforcement
from a policy setting. No credentials, command text, setup text or raw producer
output are exported.

The renderer lives in `tooling/ai_toolkit/report.py`. Existing doctor JSON,
Proof evidence, operations and scorecard contracts are unchanged; adoption
observations are not a new Proof evidence format.

## Upgrade behavior

Refreshing the candidate runtime makes existing repository-owned command files
available to local `check`, as they already are to hosted command jobs. Review
those commands and setup before executing. Environment-only consumers retain
their precedence; empty or whitespace-only values allow file fallback. Use an
explicit no-op setup (`PROOF_SETUP_COMMAND=true`) when dependencies are ready.
The installer continues to preserve consumer command files. No policy mode,
provider selection, required GitHub check, or evidence schema is changed.

## Repository test execution

`tooling/test-suites.sh` defines one suite inventory. `tooling/test.sh` runs all
eight suites and records per-suite elapsed time. Changed-code coverage invokes
that same runner with instrumentation rather than maintaining a second list.
Distribution acceptance runs staged-snapshot tests only in its scanner-enabled
step. The test runner normalizes the temporary directory on macOS so security
fixtures retain their symlink checks. Documentation validation canonicalizes
repository roots before reporting relative link failures. Independently authoritative Unit Tests and Changed Code Coverage workflows
still execute separately: cross-workflow result reuse requires a provenance
contract and is not silently introduced here.

`tooling/verification_status.py` generates [recorded integration verification](verification-status.md)
from the provider/client ledgers. `--check` rejects summary drift during repository
validation. This does not contact providers or replace real client demonstrations.
