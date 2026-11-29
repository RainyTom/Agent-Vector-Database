"""TrieHI arm：trie 聚合位图（TRIEHI-Local 语义）+ hnswlib 过滤 ANN。

与 iRangeGraph / RNSG 臂同口径：同语料、同 456 查询、同 scope 行（exp2 生成）、
同 GT（自算 in-scope top-10，sorted 行空间）。输出 recall@10、解析耗时、ANN 耗时、
构建时间与进程峰值内存。

SearchEF 网格与 iRangeGraph 一致：{400, 200, 100, 50, 20, 10}。
"""
import json
import importlib.util
import sys
import time
from pathlib import Path

import numpy as np

R = Path("/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run")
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

EFS = [400, 200, 100, 50, 20, 10]
THREADS = 16
EXACT_LIMIT = 4096  # scope 内条目 ≤ 此值时用位图内精确 top-k（候选不足 k 的必然情形）


def main():
    import resource

    import hnswlib

    exp2dir = R / "exp2" / "irangegraph"
    k = 10

    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    pos, dir_pos, n_bound, children, sub_max, total = exp2.build_trie_order(paths)
    order_rows = np.argsort(pos[: len(paths)])
    # 原始 id -> sorted 行号（与 exp2 的 GT 行空间对齐）

    # TrieHI 索引（节点 Inc，原 id 空间）
    t0 = time.time()
    res = PEOfflineResolver()
    res.build([(i, str(paths[i])) for i in range(len(paths))])
    t_trie = time.time() - t0
    print(f"trie built in {t_trie:.1f}s", flush=True)

    # 共享全局 HNSW（TrieHI 论文的用法：候选集交给 ANN 执行器）
    data = io.read_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs")
    t0 = time.time()
    idx = hnswlib.Index(space="ip", dim=data.shape[1])
    idx.init_index(max_elements=len(data), ef_construction=200, M=16,
                   allow_replace_deleted=False)
    idx.add_items(np.asarray(data), num_threads=THREADS)
    t_hnsw = time.time() - t0
    print(f"hnswlib built in {t_hnsw:.1f}s", flush=True)

    # 重建 scope 行（与 exp2 的 ranges 生成一致）
    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    qv = np.asarray(io.read_query_fvecs(
        R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"))
    rows = []
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        rows.append((qid, -1, anchor))
        if n_bound.get(anchor, 0):
            rows.append((qid, 0, anchor))

    raw = open(exp2dir / "gt" / "17.bin", "rb").read()
    gt_rows = np.frombuffer(raw, dtype=np.int32).reshape(-1, k)
    assert len(gt_rows) == len(rows), (len(gt_rows), len(rows))

    out = []
    for i, (qid, depth, anchor) in enumerate(rows):
        # GT（sorted 行空间）→ 原始 id
        gt_orig = {int(order_rows[g]) for g in gt_rows[i] if g >= 0}
        t1 = time.time()
        bm = res.resolve(anchor, depth)
        t_res = (time.time() - t1) * 1e6
        cand_ids = set(bm)
        for ef in EFS:
            idx.set_ef(ef)
            t2 = time.time()
            n_sc = len(cand_ids)
            method = "ann"
            if n_sc <= EXACT_LIMIT:
                # scope 内条目不足以填满 k：位图内精确 top-k（等价于候选集上的
                # 暴力执行器；hnswlib filtered 搜索此时会遍历整图，纯属伪影）
                method = "exact"
                ids_arr = np.fromiter(cand_ids, dtype=np.int64, count=n_sc)
                ids_arr.sort()
                sc = np.asarray(data[ids_arr]) @ qv[qid]
                t_exact = min(k, n_sc)
                top = ids_arr[np.argsort(-sc)[:t_exact]].tolist()
            else:
                try:
                    labels, _ = idx.knn_query(
                        qv[qid], k=k, filter=lambda x: x in cand_ids)
                    top = [int(v) for v in labels[0]]
                except RuntimeError:
                    # 大 scope 下接受数仍 <k（图未覆盖）：回退精确，分母不变
                    method = "exact_fallback"
                    ids_arr = np.fromiter(cand_ids, dtype=np.int64, count=n_sc)
                    ids_arr.sort()
                    sc = np.asarray(data[ids_arr]) @ qv[qid]
                    top = ids_arr[np.argsort(-sc)[:k]].tolist()
            t_ann = (time.time() - t2) * 1e6
            rec = len(set(top) & gt_orig) / k
            out.append({"row": i, "qid": qid, "depth": depth, "ef": ef,
                        "design": "triehi", "method": method,
                        "n_candidates": len(bm),
                        "t_resolve_us": round(t_res, 2),
                        "t_ann_us": round(t_ann, 2),
                        "recall@10": round(rec, 3)})

    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024
    for r in out:
        r["peak_rss_gb"] = round(peak_gb, 2)

    outp = R / "experiments" / "exp2_triehi_arm.csv"
    outp.parent.mkdir(parents=True, exist_ok=True)
    with open(outp, "w", newline="", encoding="utf-8") as f:
        w = __import__("csv").DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"wrote {outp} ({len(out)} rows)", flush=True)

    mem = R / "exp2" / "mem"
    mem.mkdir(parents=True, exist_ok=True)
    method_cnt = {}
    for r in out:
        key = f"{r['depth']}:{r['method']}"
        method_cnt[key] = method_cnt.get(key, 0) + 1
    json.dump({"arm": "triehi", "peak_gb": round(peak_gb, 2),
               "build_s": round(t_trie + t_hnsw, 1),
               "trie_build_s": round(t_trie, 1),
               "hnsw_build_s": round(t_hnsw, 1),
               "threads": THREADS, "M": 16, "efc": 200, "ef_grid": EFS,
               "exact_limit": EXACT_LIMIT, "method_counts": method_cnt},
              open(mem / "triehi.json", "w"))

    import statistics
    agg = {}
    for r in out:
        agg.setdefault((r["depth"], r["ef"]), []).append(r)
    for (depth, ef), rs in sorted(agg.items()):
        res_ms = statistics.mean(x["t_resolve_us"] for x in rs) / 1000
        ann_ms = statistics.mean(x["t_ann_us"] for x in rs) / 1000
        rec = statistics.mean(x["recall@10"] for x in rs)
        print(f"depth {depth:>2} ef={ef:>3}: n={len(rs)} "
              f"resolve={res_ms:.2f}ms ann={ann_ms:.2f}ms recall@10={rec:.3f}")


if __name__ == "__main__":
    main()
