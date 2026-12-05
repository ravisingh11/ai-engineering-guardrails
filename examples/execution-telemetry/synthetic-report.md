# Execution report

Advisory observations; CI references are not authenticated by this report.

Task: `synthetic-demo`. Run: `run-1` attempt 1.
Subject: `git-commit` `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`.
Graph: `sha256:demo`.

Observed elapsed seconds from run origin: 24.
Dependency path model seconds: 19.
Known dependency path lower bound seconds: 19.
Model assumes unlimited parallel capacity and no unrecorded scheduling gaps; it is not a performance claim.
Unknown durations never count as zero in the complete model. Parallel node durations are not summed as elapsed time.
Model path: `subject` → `check:test:local` → `check:review:ci`.
Cost: unknown  (unknown).

| Node | Status | Source | Queue s | Setup s | Execution s | Wait reasons | Repairs | Cost |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- |
| check:lint:local | passed | local_observation | 1 | 1 | 5 | unknown | 0 | unknown  (unknown) |
| check:review:ci | passed | ci_reported | 0 | 0 | 4 | capacity | unknown | unknown  (unknown) |
| check:test:local | passed | local_observation | 2 | 3 | 10 | unknown | 0 | unknown  (unknown) |
| subject | passed | local_observation | 0 | 0 | 0 | unknown | 0 | unknown  (unknown) |

Original references (no evidence status is inferred):

- <https://example.org/actions/runs/1>

Missing observations: none.
Unknown phase timings: none.
