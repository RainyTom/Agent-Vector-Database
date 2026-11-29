#!/usr/bin/env bash
# R-NSG（原始 C++ rnsg-new）：先 knng+build（共享一次索引），再对 rec/nonrec 两个
# qrange 跑 query_batch 曲线。GT 由 exp2_rnsg_post.py 用 exp2 二进制 GT（-1 填充）
# 统一重算 recall@10 —— R-NSG 内部 recall 依赖 gt id 重映射，无法表达 -1。
# knobs：knng-k=128, range-step=1500, ef_max=200, reverse-refine=incoming,
#        sorted-range-index on, seed policy=header；beam:trunc 网格见 GRID。
set -euo pipefail
W=/mnt/d/2026040404-yiming/2026-11-vector-database
B=$W/codes/dsq-bench/R-NSG
D=$W/exp2-run/exp2/rnsg
OUT=$D/runs
BIN=$B/build/linux/x86_64/release/rnsg-new
PY=$W/exp2-run/.venv/bin/python
GRID="24:8,32:12,48:16,64:24,80:32,96:40,128:48,160:64,192:80,256:96"

mkdir -p "$OUT/wiki_rec" "$OUT/wiki_nonrec"

/usr/bin/time -v python3 "$B/scripts/run_rnsg_new_curve.py" all \
  --tag wiki_rec \
  --dataset-file "$D/data.fvecs" \
  --query-file "$D/query_rec.fvecs" \
  --label-file "$D/labels.json" \
  --qrange-file "rec=$D/qrange_rec.json" \
  --binary "$BIN" --out-dir "$OUT/wiki_rec" \
  --threads 16 --topk 10 --knng-k 128 --range-step 1500 --ef-max 200 \
  --qps-only --query-grid "$GRID" 2> "$OUT/wiki_rec/time.txt"

/usr/bin/time -v python3 "$B/scripts/run_rnsg_new_curve.py" query \
  --tag wiki_nonrec \
  --dataset-file "$D/data.fvecs" \
  --query-file "$D/query_nonrec.fvecs" \
  --label-file "$D/labels.json" \
  --qrange-file "nonrec=$D/qrange_nonrec.json" \
  --binary "$BIN" --out-dir "$OUT/wiki_nonrec" \
  --knng-file "$OUT/wiki_rec/wiki_rec_k128.knng.graph" \
  --index-file "$OUT/wiki_rec/wiki_rec_rnsg_new_k128_rs1500_m200.graph" \
  --threads 16 --topk 10 --query-grid "$GRID" \
  --qps-only --no-summary 2> "$OUT/wiki_nonrec/time.txt"

"$PY" "$W/codes/dsq-bench/exp2_rnsg_post.py"
echo "rnsg done"
