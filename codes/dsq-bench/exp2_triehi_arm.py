"""TrieHI arm：trie 聚合位图（TRIEHI-Local 语义）+ hnswlib 过滤 ANN。

与 iRangeGraph / RNSG-py 臂同口径：同语料、同 456 查询、同 scope 行（exp2 生成）、
同 GT（自算 in-scope top-10，sorted 行空间）。输出 recall@10、解析耗时、ANN 耗时、
构建内存（进程峰值）。
"""
import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
sys.path.insert(0, str(R / "code"))
sys.path.insert(0, str(R / "scripts"))

import exp2_build_bins as exp2  # noqa: E402
from common import io  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "pe_offline_resolver", R / "code" / "PE-Offline" / "resolver.py")
mod = importlib.util.module_from_spec(spec)
sys.modules["pe_offline_resolver"] = mod
spec.loader.exec_module(mod)
PEOfflineResolver = mod.PEOfflineResolver


def main():
    import hnswlib

    exp2dir = R / "exp2" / "irangegraph"
    k = 10
    ef = 200

    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    pos, dir_pos, n_bound, children, sub_max, total = exp2.build_trie_order(paths)
    pos_sorted = np.sort(pos[: len(paths)])
    # 原始 id -> sorted 行号（与 exp2 的 GT 行空间对齐）
    order_rows = np.argsort(pos[: len(paths)])
    rank_of_orig = np.empty(len(paths), dtype=np.int64)
    rank_of_orig[order_rows] = np.arange(len(paths))

    # TrieHI 索引（节点 Inc，原 id 空间）
    t0 = time.time()
    res = PEOfflineResolver()
    res.build([(i, str(paths[i])) for i in range(len(paths))])
    t_build = time.time() - t0
    print(f"trie built in {t_build:.1f}s", flush=True)

    # 共享全局 HNSW（TrieHI 论文的用法：候选集交给 ANN 执行器）
    data = io.read_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs")
    t0 = time.time()
    idx = hnswlib.Index(space="ip", dim=data.shape[1])
    idx.init_index(max_elements=len(data), ef_construction=200, M=16, allow_replace_deleted=False)
    idx.add_items(np.asarray(data), num_threads=8)
    idx.set_ef(ef)
    print(f"hnswlib built in {time.time()-t0:.1f}s", flush=True)

    # 重建 scope 行（与 exp2 的 ranges 生成一致）
    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    qv = io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs")
    rows = []
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        rows.append((qid, -1, anchor))
        if n_bound.get(anchor, 0):
            rows.append((qid, 0, anchor))

    import struct
    raw = open(exp2dir / "gt" / "17.bin", "rb").read()
    gt_rows = np.frombuffer(raw, dtype=np.int32).reshape(-1, k)
    assert len(gt_rows) == len(rows), (len(gt_rows), len(rows))

    out = []
    for i, (qid, depth, anchor) in enumerate(rows):
        # GT（sorted 行空间）→ 原始 id
        gt_orig = {int(order_rows[g]) for g in gt_rows[i]}
        t1 = time.time()
        bm = res.resolve(anchor, depth)
        t_res = (time.time() - t1) * 1e6
        cand_ids = set(bm)

        t2 = time.time()
        filt = lambda x: x in cand_ids  # noqa: E731
        labels, _ = idx.knn_query(np.asarray(qv[qid]), k=k, filter=filt)
        t_ann = (time.time() - t2) * 1e6
        top = [int(v) for v in labels[0]]
        rec = len(set(top) & gt_orig) / k
        out.append({"row": i, "qid": qid, "depth": depth, "design": "triehi",
                    "n_candidates": len(bm), "t_resolve_us": round(t_res, 2),
                    "t_ann_us": round(t_ann, 2), "recall@10": round(rec, 3)})

    outp = R / "experiments" / "exp2_triehi_arm.csv"
    with open(outp, "w", newline="", encoding="utf-8") as f:
        w = __import__("csv").DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"wrote {outp} ({len(out)} rows)", flush=True)

    import statistics
    agg = {}
    for r in out:
        key = (r["depth"],)
        agg.setdefault(key, []).append(r)
    for key, rs in sorted(agg.items()):
        res_ms = statistics.mean(r["t_resolve_us"] for r in rs) / 1000
        ann_ms = statistics.mean(r["t_ann_us"] for r in rs) / 1000
        rec = statistics.mean(r["recall@10"] for r in rs)
        print(f"depth {key[0]:>2}: n={len(rs)} resolve={res_ms:.2f}ms ann={ann_ms:.2f}ms recall@10={rec:.3f}")


if __name__ == "__main__":
    main()
