#!/usr/bin/env bash
# iRangeGraph buildindex：M=16, efc=200, threads=16。
# 注意：index.bin 只在构建完成后写出；中途失败=无产物。
set -euo pipefail
W=/mnt/d/2026040404-yiming/2026-11-vector-database
E=$W/exp2-run/exp2/irangegraph
T=$W/codes/dsq-bench/iRangeGraph/build/tests
cd "$T"
mkdir -p "$E/logs"
/usr/bin/time -v ./buildindex \
  --data_path "$E/data.bin" \
  --index_file "$E/index.bin" \
  --M 16 --ef_construction 200 --threads 16 \
  2> "$E/logs/buildindex.time.txt" | tee "$E/logs/buildindex.stdout.txt"
