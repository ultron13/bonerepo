#!/usr/bin/env bash
#
# Run a JMeter plan without its window, and fail if it was slow or broken.
#
#   API_HOST=staging.example.com THREADS=10 DURATION=60 load-test.sh perf/checkout.jmx
#
# JMeter exits 0 however many requests failed, so the limits are checked here,
# against the numbers of the report it writes.
#
# The plan reads ${__P(threads)}, ${__P(rampup)}, ${__P(duration)} and
# ${__P(API_HOST)}, which is what Plimsoll gives it too: one plan does for both.
set -euo pipefail
plan="${1:?usage: load-test.sh <plan.jmx>}"

rm -rf results
mkdir results

# Not with -J: JMeter writes every -J to its log, with its value. SECRETS names
# the variables that hold one, and they are read from here instead.
secrets() {
  local name
  for name in ${SECRETS:-}; do
    printf '%s=%s\n' "$name" "$(printf '%s' "${!name}" | sed 's/\\/\\\\/g')"
  done
}

jmeter -n -t "$plan" -q <(secrets) \
  -l results/results.jtl -j results/jmeter.log -e -o results/report \
  -Jthreads="${THREADS:-10}" -Jrampup="${RAMPUP:-10}" -Jduration="${DURATION:-60}" \
  -JAPI_HOST="${API_HOST:-}"

# No report, or one with nothing in it, is a failure and not a pass.
jq -e -r --argjson errors "${MAX_ERROR_PERCENT:-1}" --argjson p95 "${MAX_P95_MS:-1000}" '
  .Total
  | "\(.sampleCount) requests, \(.errorPct)% failed, 95% within \(.pct2ResTime) ms",
    (if .sampleCount > 0 and .errorPct <= $errors and .pct2ResTime <= $p95 then "Passed."
     else "FAILED: the limits are \($errors)% failed and 95% within \($p95) ms.", false end)
' results/report/statistics.json
