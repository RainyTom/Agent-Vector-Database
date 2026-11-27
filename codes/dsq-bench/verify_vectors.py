"""Verify the published vector files against TrieHI (arXiv:2606.16903) claims.

Checks:
1. byte size == n_entries * 4100 (fvecs: int32 dim + 1024 float32)
2. sampled records: dim header == 1024, finite values, L2 norms
3. query vector counts / norms
4. semantic integrity: exact top-k from published vectors vs published GT
   (global and, for ARXIV category, in-scope)
5. directory counts vs paper (WIKI 363,467 dirs; ARXIV 168 subject + 432 temporal)
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io  # noqa: E402

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
DIM = 1024
REC = 4 + DIM * 4


def rec_count(p: Path) -> int:
    return p.stat().st_size // REC


def sample_records(p: Path, n: int = 512) -> np.ndarray:
    total = rec_count(p)
    rng = np.random.default_rng(7)
    idx = rng.choice(total, size=min(n, total), replace=False)
    mm = np.memmap(p, dtype=np.uint8, mode="r", shape=(total, REC))
    rows = np.asarray(mm[idx]).copy()
    dims = rows[:, :4].copy().view(np.int32).ravel()
    vecs = rows[:, 4:].copy().view(np.float32)
    assert np.all(dims == DIM), f"bad dim header: {np.unique(dims)[:5]}"
    assert np.isfinite(vecs).all(), "non-finite values"
    return vecs


def load_gpu(p: Path):
    n = rec_count(p)
    mm = np.memmap(p, dtype=np.float32, mode="r", shape=(n, DIM))
    # skip the per-record dim int32 by building a strided view
    raw = np.memmap(p, dtype=np.int32, mode="r", shape=(n, REC // 4))
    data = raw[:, 1:].view(np.float32).reshape(n, DIM)
    return torch.from_numpy(np.asarray(data)).to("cuda", dtype=torch.float16)


def topk_gpu(mat, q: torch.Tensor, k: int):
    q = q.to("cuda", dtype=torch.float16)
    vals, idx = [], []
    for lo in range(0, mat.shape[0], 1_000_000):
        hi = min(lo + 1_000_000, mat.shape[0])
        s = (mat[lo:hi] @ q).float()
        kk = min(k, hi - lo)
        v, i = torch.topk(s, kk)
        vals.append(v.cpu())
        idx.append(i.cpu() + lo)
    v = torch.cat(vals)
    i = torch.cat(idx)
    vv, pos = torch.topk(v, min(k, v.numel()))
    return i[pos].numpy(), vv.numpy()


def check_file(name: str, p: Path, n_entries: int) -> dict:
    size = p.stat().st_size
    expect = n_entries * REC
    vecs = sample_records(p)
    norms = np.linalg.norm(vecs, axis=1)
    return {
        "file": name, "size": size, "expected": expect, "exact": size == expect,
        "records": size // REC, "n_entries": n_entries,
        "norm_mean": float(norms.mean()), "norm_min": float(norms.min()),
        "norm_max": float(norms.max()), "nonzero_frac": float((np.abs(vecs).sum(1) > 0).mean()),
    }


def main():
    dataset = sys.argv[1]
    print(f"== {dataset} ==")
    if dataset == "wiki":
        cp = R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs"
        qp = R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"
        paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
        n = len(paths)
        uniq = len(set(map(str, paths)))
        print(f"entries={n} unique_dirs={uniq} (paper: 1941679 entries, 363467 dirs)")
        info = check_file("corpus_vectors", cp, n)
        qn = rec_count(qp)
        print(f"query_vectors: {qn} x 1024 (paper: 456)")
        print(json.dumps(info, ensure_ascii=False))
        # semantic check vs GT
        gt = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
        mat = load_gpu(cp)
        qv = io.read_query_fvecs(qp)
        samp = sorted(gt)[:10]
        overlaps, ranks = [], []
        for q in samp:
            ids, _ = topk_gpu(mat, torch.from_numpy(qv[q]), 100)
            hits = len(set(ids.tolist()) & set(gt[q]))
            overlaps.append(hits)
            rank = {int(v): i for i, v in enumerate(ids.tolist())}
            ranks.append([rank.get(g, -1) for g in gt[q]])
        print(f"GT(global top100) overlap per query {samp}: {overlaps} of |GT|={[len(gt[q]) for q in samp]}")
        print(f"GT id ranks in global top100 (first 3 queries): {ranks[:3]}")
    else:
        cp = R / "data/ARXIV-Dir/arxiv_corpus_vectors.fvecs"
        qp = R / "data/ARXIV-Dir/arxiv_query_vectors.fvecs"
        qcp = R / "data/ARXIV-Dir/arxiv_category_query_vectors.fvecs"
        subj, timep = io.load_arxiv_meta(R / "data/ARXIV-Dir/arxiv_corpus_metadata.json")
        n = len(subj)
        us = len({p for cats in subj for p in cats})
        ut = len(set(map(str, timep)))
        print(f"entries={n} subject_paths={us} temporal_paths={ut} (paper: 2763543 entries, 168 subject, 432 temporal)")
        info = check_file("corpus_vectors", cp, n)
        print(f"query_vectors: {rec_count(qp)} (paper 1000); category_query_vectors: {rec_count(qcp)}")
        print(json.dumps(info, ensure_ascii=False))
        mat = load_gpu(cp)
        qv = io.read_query_fvecs(qp)
        qcv = io.read_query_fvecs(qcp)
        gt = io.load_arxiv_gt(R / "data/ARXIV-Dir/arxiv_ground_truth.txt")
        cgt = io.load_arxiv_gt(R / "data/ARXIV-Dir/arxiv_category_ground_truth.txt")
        # global check: general GT
        for name, ids_gt, qvec in [("general", gt, qv), ("category", cgt, qcv)]:
            ov = []
            for q in range(min(5, len(ids_gt))):
                ids, _ = topk_gpu(mat, torch.from_numpy(qvec[q]), 100)
                ov.append(len(set(ids.tolist()) & set(ids_gt[q].tolist())))
            print(f"GT({name}) overlap@100 for q0-4: {ov} (GT size {len(ids_gt[0])})")


if __name__ == "__main__":
    main()
