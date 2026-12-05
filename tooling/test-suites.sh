#!/usr/bin/env bash
# One inventory for ordinary and instrumented repository tests.
proof_test_suites=(
  proof/tests
  tooling/tests
  tooling/validators/tests
  examples/python-demo
  skills/_shared-project-ops/scripts/tests
  skills/full-test-suite/scripts/tests
  skills/issue-operator/scripts/tests
  security/semgrep/tests
)
