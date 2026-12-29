#!/usr/bin/env bash
# The 24 hour soak (C7): talk to JINX for a day and watch memory, VRAM and the caches.
#
#   scripts/soak.sh                    24 hours
#   scripts/soak.sh --hours 1           a shorter run before a release
#   scripts/soak.sh --turns 200         fewer turns, same duration
#
# It runs inside the test image, so it measures the same code the containers run. Memory is the
# number the kernel reports for the process; VRAM is the model server's own report. The first few
# turns only warm the caches; after that both must stay flat, and the run fails if RSS grew more
# than SOAK_RSS_LIMIT_MB (default 24) in the rest of the run.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
hours=24
turns=${SOAK_TURNS:-100000}          # the time is the limit; the turn count only stops a runaway
while [ $# -gt 0 ]; do
  case $1 in
    --hours) hours=$2; shift 2 ;;
    --turns) turns=$2; shift 2 ;;
    -h|--help) sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
. scripts/lib.sh
echo "soaking $hours h / $turns turns"
start=$(date +%s)
seconds=$((hours * 3600))
# The test image carries pytest and the same code the containers run; nothing is downloaded here.
app --network none --tmpfs /soak:rw -v "$PWD:/src:ro" -v "$PWD/config:/config:ro" \
  -e JINX_CONFIG=/config/jinx.yaml -e PYTHONPATH=/src/services:/src/tests \
  -e SOAK_TURNS="$turns" -e SOAK_SECONDS="$seconds" \
  -e SOAK_RSS_LIMIT_MB="${SOAK_RSS_LIMIT_MB:-24}" \
  -w /src "$APP-test" python -m pytest -q tests/test_soak.py
echo "soak finished in $(( ($(date +%s) - start) / 60 )) minutes"
