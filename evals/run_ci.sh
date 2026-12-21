#!/usr/bin/env bash
# Retain the result of the checker even when the summary is piped to tee.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python=${PROMPTFOO_PYTHON:-python3}
lane=${1:?expected mock or ab}
case "$lane" in
  mock) config=promptfooconfig.mock.yaml ;;
  ab) config=promptfooconfig.yaml ;;
  *) exit 2 ;;
esac
report=$PWD/pf-$lane.json
: > "$report"
runner=0
(cd "$here" && promptfoo eval -c "$config" --no-table --no-share -j 1 -o "$report") || runner=$?
# Only the negative mock fixtures are expected to fail assertions (exit 100).
if [[ $runner != 0 && ( $lane != mock || $runner != 100 ) ]]; then
  exit "$runner"
fi
if [[ $lane == mock ]]; then
  "$python" "$here/check_separation.py" "$report"
else
  "$python" "$here/check_ab.py" "$report" --strict-delta --delta "${STRICT_DELTA:-0}" | tee -a "${GITHUB_STEP_SUMMARY:?}"
fi
