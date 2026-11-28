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

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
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
            t = max(t, dir_pos[d] + n_bound[d] - 1)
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
            f.write(np.asarray(row[:K], dtype=np.int32).tobytes())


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
    del data
    qv = io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs")
    write_bin(OUT / "query.bin", np.asarray(qv))

    # 2. per-query scopes from GT-LCA (derived workload), recursive + non-recursive
    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    scorer = BruteForceScorer(OUT / "data.bin", normalize=False, fmt="bin")  # WIKI unit norm
    pairs, gt_rows = [], []
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        # recursive: entries with pos in [dir_pos, sub_max] -> rank interval
        start = np.searchsorted(pos_sorted, dir_pos[anchor], side="left")
        end = np.searchsorted(pos_sorted, sub_max[anchor], side="right") - 1
        pairs.append((int(start), int(end)))
        cand = np.arange(start, end + 1, dtype=np.int64)
        top_sorted, _ = scorer.topk(qv[qid], cand, K) if len(cand) else ([], [])
        gt_rows.append(list(top_sorted))
        # non-recursive: the n_bound entries bound directly at anchor
        start2 = np.searchsorted(pos_sorted, dir_pos[anchor], side="right")
        nb = n_bound.get(anchor, 0)
        if nb:
            pairs.append((int(start2), int(start2 + nb - 1)))
            cand2 = np.arange(start2, start2 + nb, dtype=np.int64)
            top2, _ = scorer.topk(qv[qid], cand2, K) if len(cand2) else ([], [])
            gt_rows.append(list(top2))
    (OUT / "ranges").mkdir(exist_ok=True)
    (OUT / "gt").mkdir(exist_ok=True)
    write_pairs(OUT / "ranges" / "17.bin", pairs)
    write_gt(OUT / "gt" / "17.bin", gt_rows)
    json.dump({"entries": n, "dirs": len(dirs), "total_positions": total,
               "queries": len(pairs), "k": K}, open(OUT / "meta.json", "w"))
    print(f"entries={n} dirs={len(dirs)} positions={total} query_rows={len(pairs)}")


if __name__ == "__main__":
    main()
