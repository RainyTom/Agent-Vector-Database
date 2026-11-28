#!/usr/bin/env bash
# iRangeGraph search：在 exp2 的 data.bin / query.bin / ranges/17.bin / gt/17.bin 上跑，
# 输出 result17.csv（ef,recall,qps,dco,hop,filtertime）。需先完成 buildindex（index.bin）。
set -u
R="C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database"
E="$R/exp2/irangegraph"
mkdir -p "$E/results"
cd "$R/code/iRangeGraph/build/tests"
./search.exe \
  --data_path "$E/data.bin" \
  --query_path "$E/query.bin" \
  --range_saveprefix "$E/ranges/17." \
  --groundtruth_saveprefix "$E/gt/17." \
  --index_file "$E/index.bin" \
  --result_saveprefix "$E/results/" \
  --M 16
echo "search done"
