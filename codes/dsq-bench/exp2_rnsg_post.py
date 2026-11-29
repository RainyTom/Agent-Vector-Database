"""R-NSG 结果后处理：用 exp2 的二进制 GT（-1 填充，与 triehi/iRangeGraph 同口径）
重算 recall@10 = |top10 ∩ gt| / 10。R-NSG 以 --qps-only 运行（其内部 recall 依赖
gt 文件的 id 重映射，无法表达 -1），故 recall 全部在此统一计算。

输入：exp2/rnsg/runs/wiki_{rec,nonrec}/rnsg_new_curve.csv（每 grid 点一行，
result_file 指向逐查询 id 的 JSON 数组，长度 = query_nb * topk）。
输出：experiments/exp2_rnsg_arm.csv
"""
import csv
import json
import statistics
from pathlib import Path

R = Path("/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run")
IG = R / "exp2" / "irangegraph"
RN = R / "exp2" / "rnsg" / "runs"
E = R / "experiments"
K = 10


def load_gt(path: Path):
    return __import__("numpy").frombuffer(
        open(path, "rb").read(), dtype=__import__("numpy").int32
    ).reshape(-1, K)


def main():
    rows = []
    for depth, run_dir, gt_path in (
        (-1, RN / "wiki_rec", IG / "gt/rec/17.bin"),
        (0, RN / "wiki_nonrec", IG / "gt/nonrec/0.bin"),
    ):
        gt = load_gt(gt_path)
        curve = run_dir / "rnsg_new_curve.csv"
        if not curve.exists():
            print(f"missing {curve}")
            continue
        for r in csv.DictReader(open(curve, encoding="utf-8")):
            if r.get("status") != "completed":
                continue
            rf = Path(r.get("result_file") or "")
            if not rf.is_absolute():
                rf = run_dir / rf.name
            if not rf.exists():
                continue
            ids = json.load(open(rf))
            nq = len(gt)
            if len(ids) < nq * K:
                print(f"short result {rf}: {len(ids)} < {nq * K}")
                continue
            rec = []
            for i in range(nq):
                top = set(ids[i * K:(i + 1) * K])
                g = {int(x) for x in gt[i] if x >= 0}
                rec.append(len(top & g) / K)
            rows.append({
                "arm": "rnsg", "depth": depth,
                "beam": int(r["beam_size"]), "trunc": int(r["trunc_size"]),
                "recall@10": round(statistics.mean(rec), 4),
                "t_search_ms": round(float(r["average_query_time_ns"]) / 1e6, 3),
                "n_rows": nq,
            })

    if not rows:
        raise SystemExit("no completed rnsg runs found")
    E.mkdir(parents=True, exist_ok=True)
    outp = E / "exp2_rnsg_arm.csv"
    with open(outp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    for depth in (-1, 0):
        rs = [r for r in rows if r["depth"] == depth]
        rs.sort(key=lambda r: r["beam"])
        for r in rs:
            print(f"depth {depth:>2} beam={r['beam']:>3} trunc={r['trunc']:>3} "
                  f"recall@10={r['recall@10']:.4f} search={r['t_search_ms']:.2f}ms")
    print("->", outp)


if __name__ == "__main__":
    main()
