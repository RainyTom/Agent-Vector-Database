"""Prepare WIKI-Dir data for the iRangeGraph harness (single-binding DFS order).

DFS over the directory trie; after visiting directory d, its directly-bound
entries are emitted (each entry gets its own position in the sorted order).

Outputs (exp2/irangegraph/):
  data.bin      int32 n, int32 d, n*d float32  — corpus reordered by DFS position
  query.bin     456 query vectors (unchanged order)
  ranges/17.bin per-query (L, R) int32:
                recursive  -> [tin(d), last position in subtree(d)]
                non-recursive -> [tin(d), tin(d)+n_bound(d)-1]
  gt/17.bin     per-query top-10 int32 ids in SORTED-row space (exact brute force)
"""
from __future__ import annotations

import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io
from common.scoring import BruteForceScorer

R = Path("/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run")
OUT = R / "exp2" / "irangegraph"
DIM = 1024
K = 10


def build_trie_order(paths):
    """Full-trie DFS order: directory nodes + their bound entries.

    Returns (pos, dir_pos, n_bound, children, sub_max, total)."""
    from collections import defaultdict
    n = len(paths)
    bound = defaultdict(list)
    for i, p in enumerate(paths):
        bound[p].append(i)
    children = defaultdict(dict)
    dirs = set()
    for p in sorted(set(map(str, paths))):
        node = "/"
        segs = [s for s in p.strip("/").split("/") if s]
        for seg in segs:
            nxt = node if node.endswith("/") else node + "/"
            nxt = nxt + seg + "/"
            if seg not in children[node]:
                children[node][seg] = nxt
                dirs.add(nxt)
            node = nxt
    dirs.add("/")

    pos = np.empty(n, dtype=np.int64)
    dir_pos, n_bound = {}, {}
    stack, cnt = ["/"], 0
    while stack:
        d = stack.pop()
        dir_pos[d] = cnt
        cnt += 1
        for i in bound.get(d, []):
            pos[i] = cnt
            cnt += 1
        n_bound[d] = len(bound.get(d, []))
        for seg, nxt in sorted(children.get(d, {}).items(), key=lambda kv: kv[0], reverse=True):
            stack.append(nxt)
    total = cnt

    sub_max = {}
    for d in reversed(list(dir_pos.keys())):
        t = dir_pos[d]
        if n_bound.get(d, 0):
            # entries bound at d occupy dir_pos+1 .. dir_pos+n_bound
            t = max(t, dir_pos[d] + n_bound[d])
        for ch in children.get(d, {}).values():
            t = max(t, sub_max.get(ch, t))
        sub_max[d] = t
    return pos, dir_pos, n_bound, children, sub_max, total




def write_bin(path: Path, arr: np.ndarray):
    n, d = arr.shape
    with open(path, "wb") as f:
        f.write(struct.pack("ii", n, d))
        f.write(arr.astype(np.float32).tobytes())


def write_pairs(path: Path, pairs):
    with open(path, "wb") as f:
        for l, r in pairs:
            f.write(struct.pack("ii", int(l), int(r)))


def write_gt(path: Path, gt):
    with open(path, "wb") as f:
        for row in gt:
            # 固定 K 条：scope 不足 K 时以 -1 填补（任何臂都不会命中 -1）
            arr = np.full(K, -1, dtype=np.int32)
            row = list(row)[:K]
            arr[:len(row)] = row
            f.write(arr.tobytes())


def compute_gt(qv, data, queries, K):
    """精确 in-scope top-K。GPU（fp32，禁用 TF32）优先，失败退回 CPU BLAS。

    同一 (l, r) 区间的查询合并成一次 sgemm（GT 行按 queries 顺序写回）。"""
    gt = np.full((len(queries), K), -1, dtype=np.int32)
    groups = defaultdict(list)
    for i, (_, lr) in enumerate(queries):
        groups[lr].append(i)

    import os
    use_gpu = os.environ.get("EXP2_GT_GPU", "1") != "0"
    torch = None
    if use_gpu:
        try:
            import torch as _torch
            if _torch.cuda.is_available():
                _torch.backends.cuda.matmul.allow_tf32 = False
                torch = _torch
        except Exception:
            torch = None

    BATCH = 24
    if torch is not None:
        M = torch.from_numpy(data).to("cuda")  # 1.94M x 1024 fp32 ~= 7.95GB
        for (l, r), idxs in groups.items():
            C = r - l + 1
            for b0 in range(0, len(idxs), BATCH):
                sel = idxs[b0:b0 + BATCH]
                Q = torch.from_numpy(
                    qv[[queries[i][0] for i in sel]].astype(np.float32)
                ).to("cuda")
                S = M[l:r + 1] @ Q.T                          # (C, g) fp32
                if C < K:
                    S = torch.cat([S, torch.full(
                        (K - C, S.shape[1]), -float("inf"), device="cuda")])
                _, take = torch.topk(S, K, dim=0)             # (K, g)
                ids = take + l
                if C < K:
                    ids = torch.where(take < C, ids,
                                      torch.full_like(ids, -1))
                gt[sel] = ids.T.cpu().numpy().astype(np.int32)
            print(f"gt group [{l},{r}] n={len(idxs)} done (gpu)", flush=True)
        del M
        return gt

    for (l, r), idxs in groups.items():
        C = r - l + 1
        for b0 in range(0, len(idxs), BATCH):
            sel = idxs[b0:b0 + BATCH]
            Q = qv[[queries[i][0] for i in sel]].astype(np.float32)
            if C >= K:
                S = data[l:r + 1] @ Q.T                       # (C, g) fp32
                take = np.argpartition(-S, K - 1, axis=0)[:K]  # (K, g)
                ids = take + l
            else:
                # scope 小于 K：补 -inf 行凑 K，越界项写 -1
                S = np.full((K, len(sel)), -np.inf, dtype=np.float32)
                S[:C] = data[l:r + 1] @ Q.T
                take = np.argpartition(-S, K - 1, axis=0)[:K]
                ids = np.where(take < C, take + l, -1)
            cols = np.arange(len(sel))
            vals = S[take, cols[None, :]]
            order = np.argsort(-vals, axis=0)
            gt[sel] = ids[order, cols[None, :]].T.astype(np.int32)
        print(f"gt group [{l},{r}] n={len(idxs)} done (cpu)", flush=True)
    return gt


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    n = len(paths)

    pos, dir_pos, n_bound, children, sub_max, total = build_trie_order(paths)
    pos_sorted = np.sort(pos[:n])


    # 1. data.bin sorted by pos
    order_rows = np.argsort(pos[:n])
    mm = io.read_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs")
    data = np.asarray(mm[order_rows], dtype=np.float32)
    write_bin(OUT / "data.bin", data)
    qv = np.asarray(io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"))
    write_bin(OUT / "query.bin", qv)

    # 2. per-query scopes from GT-LCA (derived workload), recursive + non-recursive
    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    queries = []  # (qid, (l, r)) —— 行序 = pairs 顺序
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        # recursive: entries with pos in [dir_pos, sub_max] -> rank interval
        start = int(np.searchsorted(pos_sorted, dir_pos[anchor], side="left"))
        end = int(np.searchsorted(pos_sorted, sub_max[anchor], side="right")) - 1
        queries.append((qid, (start, end)))
        # non-recursive: the n_bound entries bound directly at anchor
        start2 = int(np.searchsorted(pos_sorted, dir_pos[anchor], side="right"))
        nb = n_bound.get(anchor, 0)
        if nb:
            queries.append((qid, (start2, start2 + nb - 1)))

    # exact in-scope cosine/IP top-K（GPU fp32 优先，CPU BLAS 回退）
    gt = compute_gt(qv, data, queries, K)
    del data
    pairs = [lr for _, lr in queries]
    gt_rows = [list(row) for row in gt]
    (OUT / "ranges").mkdir(exist_ok=True)
    (OUT / "gt").mkdir(exist_ok=True)
    write_pairs(OUT / "ranges" / "17.bin", pairs)
    write_gt(OUT / "gt" / "17.bin", gt_rows)
    json.dump({"entries": n, "dirs": len(dir_pos), "total_positions": total,
               "queries": len(pairs), "k": K}, open(OUT / "meta.json", "w"))
    print(f"entries={n} dirs={len(dir_pos)} positions={total} query_rows={len(pairs)}")


if __name__ == "__main__":
    main()
