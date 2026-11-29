#!/usr/bin/env bash
set -euo pipefail
B=$(cd "$1" && pwd)
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$ROOT/results"
TMP=$(mktemp -d "$ROOT/results/.native-smoke.XXXXXX")
P="$TMP/run"
# Retain failed artifacts for diagnosis; remove only this test's successful fixture.
trap 'if [ "$?" = 0 ]; then rm -rf "$TMP"; else echo "Failed fixture: $TMP" >&2; fi' EXIT
"$B/dsq_fixture" create "$P"
"$B/dsq_prepare" --base "$P/base.bin" --queries "$P/queries.bin" --paths "$P/paths.json" \
  --scopes "$P/scopes.json" --output "$P/prepared" --k 5 --threads 2 --normalize 0
for arm in triehi irangegraph rnsg; do
  EXE="dsq_$arm"
  if [ "$arm" = rnsg ]; then EXE=dsq_rnsg_run; fi
  for mode in all search; do
    "$B/$EXE" --config "$P/config.json" --data "$P/prepared/base.bin" \
      --queries "$P/prepared/queries.bin" --workload "$P/prepared/workload.json" \
      --output "$P/${arm}_${mode}.csv" --index "$P/$arm.index" --mode "$mode"
  done
done
"$B/dsq_fixture" check "$P"
"$B/dsq_summary" --output "$P/summary.csv" "$P/triehi_all.csv" "$P/irangegraph_all.csv" "$P/rnsg_all.csv"
