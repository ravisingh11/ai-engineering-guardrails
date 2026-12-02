#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${repo_root}"

# macOS commonly exposes its temporary directory through a system symlink.
# Security fixtures deliberately reject symlink ancestors; give every suite and
# child process the real directory without relaxing those production checks.
task_temp_root="$(python3 -c 'import tempfile; from pathlib import Path; print(Path(tempfile.gettempdir()).resolve())')"
export TMPDIR="${task_temp_root}"

# Tests create many throwaway git repositories. Newer git runs automatic maintenance
# after commits, detached in the background, which can still be writing into .git
# while a test's temporary directory is removed ("Directory not empty"). Turn it off
# for every git process the tests start, through git's environment configuration.
export GIT_CONFIG_COUNT=4
export GIT_CONFIG_KEY_0=maintenance.auto GIT_CONFIG_VALUE_0=false
export GIT_CONFIG_KEY_1=maintenance.autoDetach GIT_CONFIG_VALUE_1=false
export GIT_CONFIG_KEY_2=gc.auto GIT_CONFIG_VALUE_2=0
export GIT_CONFIG_KEY_3=gc.autoDetach GIT_CONFIG_VALUE_3=false

# Run every suite, keep each summary so CI can publish self-reported test
# totals (including failures), then return the combined result.
log_dir="$(mktemp -d "${TMPDIR:-/tmp}/engineering-standards-tests.XXXXXX")"
trap 'rm -rf "${log_dir}"' EXIT
source "${repo_root}/tooling/test-suites.sh"
suites=("${proof_test_suites[@]}")
test_runner=(python3)
if [[ "${PROOF_TEST_COVERAGE:-0}" == 1 ]]; then
  test_runner=(coverage run)
fi
# Child fixtures choose their own runner; do not leak this orchestration flag.
unset PROOF_TEST_COVERAGE
status=0
for index in "${!suites[@]}"; do
  suite_started=${SECONDS}
  "${test_runner[@]}" -m unittest discover -s "${suites[${index}]}" -p 'test_*.py' 2>&1 \
    | tee "${log_dir}/suite-${index}.log" || status=1
  printf 'Suite %s: %ss elapsed\n' "${suites[${index}]}" "$((SECONDS - suite_started))"
done

if [[ -n "${PROOF_MEASUREMENTS_FILE:-}" ]]; then
  python3 tooling/proof_measurements.py unittest "${log_dir}"/suite-*.log \
    --output "${PROOF_MEASUREMENTS_FILE}" \
    || echo "Test measurements were not recorded; test results are unaffected." >&2
fi
exit "${status}"
