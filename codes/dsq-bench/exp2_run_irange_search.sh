#!/usr/bin/env bash
# iRangeGraph: 两次 search（17.=递归 456 行；0.=非递归 88 行），EF 网格内建于 search。
# 前置：exp2_prepare_runs.py 已写出 ranges/{rec,nonrec}/、gt/{rec,nonrec}/、query/{rec,nonrec}.bin，
#       且 buildindex 已产出 index.bin。
set -euo pipefail
W=/mnt/d/2026040404-yiming/2026-11-vector-database
E=$W/exp2-run/exp2/irangegraph
T=$W/codes/dsq-bench/iRangeGraph/build/tests
mkdir -p "$E/results/rec" "$E/results/nonrec"
cd "$T"

/usr/bin/time -v ./search \
  --data_path "$E/data.bin" \
  --query_path "$E/query/rec.bin" \
  --range_saveprefix "$E/ranges/rec/" \
  --groundtruth_saveprefix "$E/gt/rec/" \
  --index_file "$E/index.bin" \
  --result_saveprefix "$E/results/rec/result" \
  --M 16 2> "$E/results/rec/search.time.txt"

/usr/bin/time -v ./search \
  --data_path "$E/data.bin" \
  --query_path "$E/query/nonrec.bin" \
  --range_saveprefix "$E/ranges/nonrec/" \
  --groundtruth_saveprefix "$E/gt/nonrec/" \
  --index_file "$E/index.bin" \
  --result_saveprefix "$E/results/nonrec/result" \
  --M 16 2> "$E/results/nonrec/search.time.txt"

echo "irange search done"
