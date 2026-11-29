#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -lt 2 ] || [ "$#" -gt 4 ]; then
  echo "Usage: bash codes/common/run.sh PREPARED_DIRECTORY RESULT_SUBDIRECTORY [CONFIG_JSON] [BUILD_DIRECTORY]" >&2
  exit 2
fi
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
DATA=$(cd -- "$1" && pwd)
CONFIG=$(realpath "${3:-"$HERE/configs/default.json"}")
BUILD=$(realpath "${4:-"$ROOT/build"}")
mkdir -p "$ROOT/results"
OUT=$(realpath -m "$ROOT/results/$2")
case "$OUT/" in "$ROOT/results/"*) ;; *) echo "Output escapes results/" >&2; exit 2;; esac
mkdir -p "$OUT"
cd "$OUT"
export OPENBLAS_NUM_THREADS=1
for arm in triehi irangegraph rnsg; do
  EXE="dsq_$arm"
  if [ "$arm" = rnsg ]; then EXE=dsq_rnsg_run; fi
  "$BUILD/$EXE" --config "$CONFIG" --data "$DATA/base.bin" --queries "$DATA/queries.bin" \
    --workload "$DATA/workload.json" --index "$OUT/$arm.index" --output "$OUT/$arm.csv" --mode all
done
"$BUILD/dsq_summary" --output "$OUT/summary.csv" "$OUT/triehi.csv" "$OUT/irangegraph.csv" "$OUT/rnsg.csv"
