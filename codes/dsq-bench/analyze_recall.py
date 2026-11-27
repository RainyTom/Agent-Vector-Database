"""Post-run recall / latency analysis for DSQ vector CSVs."""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
sys.path.insert(0, str(R / "code"))
from common import io  # noqa: E402


def wiki_gt():
    return io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")


def summarize(csv_path: Path, gt_map, k: int = 10):
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    agg = defaultdict(lambda: {"rec": [], "rec100": [], "t_search": [], "n": 0})
    for r in rows:
        top = [int(x) for x in r["topk"].split()] if r["topk"] else []
        q = int(r["query_id"])
        gt = set(gt_map.get(q, []))
        a = agg[(r["mode"], r["design"])]
        if gt:
            a["rec"].append(len(set(top) & gt) / min(len(gt), k))
            a["rec100"].append(len(set(top[:100]) & gt) / len(gt))
        a["t_search"].append(float(r["t_search_us"]))
        a["n"] += 1
    print(f"{'mode':<18} {'design':<18} {'n':>5} {'recall@10':>10} {'cov@100':>8} {'search_ms':>10}")
    for key in sorted(agg):
        a = agg[key]
        rec = sum(a["rec"]) / len(a["rec"]) if a["rec"] else float("nan")
        cov = sum(a["rec100"]) / len(a["rec100"]) if a["rec100"] else float("nan")
        ms = sum(a["t_search"]) / len(a["t_search"]) / 1000 if a["t_search"] else 0.0
        print(f"{key[0]:<18} {key[1]:<18} {a['n']:>5} {rec:>10.3f} {cov:>8.3f} {ms:>10.2f}")


if __name__ == "__main__":
    summarize(Path(sys.argv[1]), wiki_gt() if "wiki" in sys.argv[1] else {})
