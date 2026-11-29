"""汇总 exp2 三臂（triehi / irangegraph / rnsg）到 experiments/exp2_summary.csv。

输入（由 exp2_prepare_runs.py / 各臂运行产生）：
  experiments/exp2_triehi_arm.csv                        triehi 逐行 × ef
  exp2/irangegraph/results/rec/result17.csv              无表头: ef,recall,qps,dco,hop,filtertime(s/query)
  exp2/irangegraph/results/nonrec/result0.csv
  exp2/rnsg/runs/wiki_rec/rnsg_new_curve.csv             R-NSG 曲线（有表头）
  exp2/rnsg/runs/wiki_nonrec/rnsg_new_curve.csv
  exp2/mem/{triehi,irangegraph,rnsg}.json                arm, peak_gb, build_s
深度：-1 = 递归（456 行），0 = 非递归（88 行）。

单位：resolve/search 全部 ms。
"""
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

R = Path("/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run")
E = R / "experiments"
IG = R / "exp2" / "irangegraph"
RN = R / "exp2" / "rnsg" / "runs"


def load_mem():
    mem = {}
    p = R / "exp2" / "mem"
    if p.exists():
        for f in p.glob("*.json"):
            d = json.loads(f.read_text())
            mem[d["arm"]] = d
    return mem


def triehi_rows(rows):
    p = E / "exp2_triehi_arm.csv"
    if not p.exists():
        return
    for r in csv.DictReader(open(p, encoding="utf-8")):
        rows.append({
            "arm": "triehi",
            "depth": int(r["depth"]),
            "knob": f"ef={r['ef']}",
            "recall": float(r["recall@10"]),
            "resolve_ms": float(r["t_resolve_us"]) / 1000,
            "search_ms": float(r["t_ann_us"]) / 1000,
            "n": 1,
            "cand": int(r["n_candidates"]),
        })


def irange_rows(rows):
    for depth, path in ((-1, IG / "results/rec/result17.csv"),
                        (0, IG / "results/nonrec/result0.csv")):
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as f:
            for rec in csv.reader(f):
                if len(rec) < 6:
                    continue
                ef, recall, qps, dco, hop, ftime = rec[:6]
                lat_ms = 1000.0 / max(float(qps), 1e-9)
                filt_ms = float(ftime) * 1000.0
                rows.append({
                    "arm": "irangegraph",
                    "depth": depth,
                    "knob": f"ef={int(float(ef))}",
                    "recall": float(recall),
                    "resolve_ms": filt_ms,
                    "search_ms": lat_ms - filt_ms,
                    "n": -1,
                    "cand": -1,
                })


def rnsg_rows(rows):
    # recall 由 exp2_rnsg_post.py 用 exp2 二进制 GT 统一重算（R-NSG 以 --qps-only 跑）
    p = E / "exp2_rnsg_arm.csv"
    if not p.exists():
        return
    for r in csv.DictReader(open(p, encoding="utf-8")):
        rows.append({
            "arm": "rnsg",
            "depth": int(r["depth"]),
            "knob": f"beam={r['beam']},trunc={r['trunc']}",
            "recall": float(r["recall@10"]),
            "resolve_ms": 0.0,
            "search_ms": float(r["t_search_ms"]),
            "n": -1,
            "cand": -1,
        })


def main():
    mem = load_mem()
    rows = []
    triehi_rows(rows)
    irange_rows(rows)
    rnsg_rows(rows)

    agg = defaultdict(list)
    for r in rows:
        agg[(r["arm"], r["depth"], r["knob"])].append(r)

    out_rows = []
    for (arm, depth, knob), rs in sorted(agg.items()):
        m = mem.get(arm, {})
        out_rows.append({
            "arm": arm,
            "depth": depth,
            "knob": knob,
            "recall@10": round(statistics.mean(x["recall"] for x in rs), 4),
            "resolve_ms": round(statistics.mean(x["resolve_ms"] for x in rs), 3),
            "search_ms": round(statistics.mean(x["search_ms"] for x in rs), 3),
            "build_s": m.get("build_s", ""),
            "peak_mem_gb": m.get("peak_gb", ""),
            "n_rows": len(rs) if rs[0]["n"] == 1 else 456 if depth == -1 else 88,
            "n_candidates_median": (statistics.median(x["cand"] for x in rs)
                                    if rs[0]["cand"] > 0 else ""),
        })

    E.mkdir(parents=True, exist_ok=True)
    outp = E / "exp2_summary.csv"
    with open(outp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    print(f"{'arm':<12} {'depth':>5} {'knob':<20} {'recall@10':>9} "
          f"{'resolve_ms':>10} {'search_ms':>9} {'build_s':>8} {'mem_gb':>7}")
    for r in out_rows:
        print(f"{r['arm']:<12} {r['depth']:>5} {r['knob']:<20} "
              f"{r['recall@10']:>9.3f} {r['resolve_ms']:>10.2f} "
              f"{r['search_ms']:>9.2f} {r['build_s']:>8} {r['peak_mem_gb']:>7}")
    print("->", outp)


if __name__ == "__main__":
    main()
