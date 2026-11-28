"""汇总三 arm（triehi / irangegraph / rnsg）的 Recall@10 与耗时/内存。

输入：
  experiments/exp2_triehi_arm.csv（triehi 臂逐行）
  exp2/irangegraph/results/result17.csv（iRangeGraph：ef,recall,qps,dco,hop,filtertime）
  experiments/exp2_rnsg_arm.csv（rnsg 臂逐行）
内存：各 arm 构建后进程峰值由外部 powershell 快照记录，本脚本只读内存注记文件
  exp2/mem/*.txt（每行 JSON：{"peak_gb": x, "arm": name}）。
"""
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
E = R / "experiments"


def load_mem():
    mem = {}
    p = R / "exp2" / "mem"
    if p.exists():
        for f in p.glob("*.json"):
            d = json.loads(f.read_text())
            mem[d["arm"]] = d.get("peak_gb")
    return mem


def main():
    mem = load_mem()
    rows = []

    # triehi
    p = E / "exp2_triehi_arm.csv"
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            rows.append({"arm": "triehi", "depth": r["depth"], "n": 1,
                         "recall": float(r["recall@10"]),
                         "res_ms": float(r["t_resolve_us"]) / 1000,
                         "search_ms": float(r["t_ann_us"]) / 1000,
                         "cand": int(r["n_candidates"])})

    # irangegraph（result17.csv：ef,recall,qps,dco,hop,filtertime；按 EF 点展开）
    p = R / "exp2/irangegraph/results/result17.csv"
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            ef = int(r["ef"])
            recall = float(r["recall"])
            qps = float(r["qps"]) or 1e-9
            lat_ms = 1000.0 / qps
            for depth, share in (("-1", 1.0), ("0", 0.0)):
                pass
            rows.append({"arm": f"irangegraph(ef={ef})", "depth": "rec+non-rec",
                         "n": 456, "recall": recall,
                         "res_ms": float(r["filtertime"]),
                         "search_ms": lat_ms - float(r["filtertime"]),
                         "cand": -1})
        # NOTE: iRangeGraph 的 17.bin 行混合递归/非递归，仅能按合并口径报；
        # 分深度需要把 17.bin 拆成两个 suffix 文件（0.bin/17.bin），见 README 待办。

    # rnsg
    p = E / "exp2_rnsg_arm.csv"
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            rows.append({"arm": "rnsg", "depth": r["depth"], "n": 1,
                         "recall": float(r["recall@10"]),
                         "res_ms": 0.0, "search_ms": float(r["t_search_us"]) / 1000,
                         "cand": int(r["n_candidates"])})

    agg = defaultdict(lambda: {"rec": [], "res": [], "sea": [], "n": 0})
    for r in rows:
        a = agg[(r["arm"], r["depth"])]
        a["rec"].append(r["recall"]); a["res"].append(r["res_ms"])
        a["sea"].append(r["search_ms"]); a["n"] += r["n"]

    print(f"{'arm':<22} {'depth':>6} {'recall@10':>10} {'res_ms':>10} {'search_ms':>10}")
    for (arm, depth), a in sorted(agg.items()):
        rec = statistics.mean(a["rec"])
        res = statistics.mean(a["res"]) if a["res"] else 0.0
        sea = statistics.mean(a["sea"])
        mem_s = f" mem={mem.get(arm.split('(')[0], '?')}GB" if mem else ""
        print(f"{arm:<22} {depth:>6} {rec:>10.3f} {res:>10.2f} {sea:>10.2f}{mem_s}")

    out = E / "exp2_summary.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["arm", "depth", "recall@10", "resolve_ms", "search_ms"])
        for (arm, depth), a in sorted(agg.items()):
            w.writerow([arm, depth, round(statistics.mean(a["rec"]), 4),
                        round(statistics.mean(a["res"]), 3), round(statistics.mean(a["sea"]), 3)])
    print("->", out)


if __name__ == "__main__":
    main()
