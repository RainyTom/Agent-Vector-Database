"""RNSG arm：在 544 行 scope 上评估 Recall@10 与检索耗时（结构已建，纯查询）。

行序与 exp2 的 ranges/gt 生成一致（qid 升序，递归在前、非递归在后）。
GT：gt/17.bin（自算 in-scope top-10，sorted 行空间）。cosine = IP（语料已归一化）。
"""
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
sys.path.insert(0, str(R / "code" / "rnsg-py"))
sys.path.insert(0, str(R / "scripts"))

from rnsg_py import search_range, read_ranges, read_gt, read_bin  # noqa: E402
import exp2_build_bins as exp2  # noqa: E402
from common import io  # noqa: E402


def main():
    k = 10
    ef = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    graph_npz = R / "exp2/rnsg/graph.npz"
    z = np.load(graph_npz)
    graph, a = z["graph"], z["a"]

    data = np.ascontiguousarray(read_bin(str(R / "exp2/irangegraph/data.bin")))
    norms = np.linalg.norm(data, axis=1, keepdims=True)
    data_n = data / (norms + 1e-12)
    del data

    qv = io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs")

    # 重建 scope 行（与 exp2 一致）
    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    pos, dir_pos, n_bound, children, sub_max, total = exp2.build_trie_order(paths)
    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    rows = []
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        rows.append((qid, -1, anchor))
        if n_bound.get(anchor, 0):
            rows.append((qid, 0, anchor))

    ranges = read_ranges(str(R / "exp2/irangegraph/ranges/17.bin"))
    gt = read_gt(str(R / "exp2/irangegraph/gt/17.bin"), k)
    assert len(ranges) == len(gt) == len(rows), (len(ranges), len(gt), len(rows))

    out = []
    for i, (qid, depth, anchor) in enumerate(rows):
        l, r = ranges[i]
        g = set(int(x) for x in gt[i])
        t0 = time.perf_counter()
        top = search_range(graph, a, data_n, np.ascontiguousarray(qv[qid]),
                           l, r, k, ef)
        dt = (time.perf_counter() - t0) * 1e6
        rec = len(set(top) & g) / k
        out.append({"row": i, "qid": qid, "depth": depth, "design": "rnsg",
                    "n_candidates": r - l + 1, "t_search_us": round(dt, 2),
                    "recall@10": round(rec, 3)})

    outp = R / "experiments" / "exp2_rnsg_arm.csv"
    with open(outp, "w", newline="", encoding="utf-8") as f:
        import csv
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"wrote {outp}", flush=True)
    for depth in sorted({r["depth"] for r in out}):
        rs = [r for r in out if r["depth"] == depth]
        ms = statistics.mean(r["t_search_us"] for r in rs) / 1000
        rec = statistics.mean(r["recall@10"] for r in rs)
        print(f"depth {depth:>2}: n={len(rs)} search={ms:.2f}ms recall@10={rec:.3f}", flush=True)


if __name__ == "__main__":
    main()
