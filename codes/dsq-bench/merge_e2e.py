"""Join per-design resolve CSV with the shared search CSV -> end-to-end table."""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(len(v) * p))] if v else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    args = ap.parse_args()
    res = list(csv.DictReader(open(R / f"experiments/dsq_{args.dataset}_resolve.csv", encoding="utf-8")))
    srch = list(csv.DictReader(open(R / f"experiments/dsq_{args.dataset}_search.csv", encoding="utf-8")))
    key = lambda r: (r["mode"], r["query_id"], r["depth"], r["anchor"])
    smap = {key(r): float(r["t_search_us"]) for r in srch}
    agg = defaultdict(lambda: defaultdict(list))
    for r in res:
        k = key(r)
        if k not in smap:
            continue
        a = agg[(r["mode"], r["design"])]
        a["res"].append(float(r["t_resolve_us"]))
        a["search"].append(smap[k])
        a["e2e"].append(float(r["t_resolve_us"]) + smap[k])
        a["cand"].append(int(r["n_candidates"]))
    out = R / f"experiments/dsq_{args.dataset}_e2e.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dataset", "mode", "design", "n", "cand_mean", "res_mean_us", "res_p99",
                    "search_mean_ms", "e2e_mean_ms", "e2e_p50_ms", "e2e_p99_ms"])
        print(f"{'mode':<18} {'design':<18} {'n':>5} {'cand':>9} {'res_ms':>8} {'res_p99':>8} {'search_ms':>9} {'e2e_ms':>8} {'e2e_p99':>8}")
        for (mode, design), a in sorted(agg.items()):
            row = [args.dataset, mode, design, len(a["res"]), round(sum(a["cand"]) / len(a["cand"])),
                   round(sum(a["res"]) / len(a["res"]) / 1000, 3), round(pct(a["res"], 0.99) / 1000, 3),
                   round(sum(a["search"]) / len(a["search"]) / 1000, 2),
                   round(sum(a["e2e"]) / len(a["e2e"]) / 1000, 2),
                   round(pct(a["e2e"], 0.5) / 1000, 2), round(pct(a["e2e"], 0.99) / 1000, 2)]
            w.writerow(row)
            print(f"{mode:<18} {design:<18} {len(a['res']):>5} {row[4]:>9} {row[5]:>8} {row[6]:>8} {row[7]:>9} {row[8]:>8} {row[10]:>8}")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
