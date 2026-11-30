#!/usr/bin/env bash
set -uo pipefail
cd ~/work/agent-vector-database
P=results/arxiv-multipath/Single
mkdir -p "$P"
echo "[$(date -u +%FT%TZ)] start Single build (M=64 efc=400 threads=16)" >> "$P/commands.log"
env OMP_DYNAMIC=FALSE OMP_PROC_BIND=close OMP_PLACES=cores \
  /usr/bin/time -v -o "$P/build.time.txt" \
  build/dsq_irg_mp \
    --data "$P/base.bin" \
    --workload "$P/workload.json" \
    --index "$P/irangegraph.index" \
    --mode build --arm Single \
    --M 64 --ef-construction 400 --threads 16 \
    > "$P/build.log" 2> "$P/build.stderr.log"
rc=$?
echo "[$(date -u +%FT%TZ)] exit=$rc arm=Single build" >> "$P/commands.log"
exit $rc
