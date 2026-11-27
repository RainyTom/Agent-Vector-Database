"""Diagnose vector/GT coherence: in-scope top-k vs published GT + norm structure."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io  # noqa: E402

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
DIM, REC = 1024, 4100


def norms_at(p: Path, idx: np.ndarray) -> np.ndarray:
    n = p.stat().st_size // REC
    mm = np.memmap(p, dtype=np.uint8, mode="r", shape=(n, REC))
    rows = np.asarray(mm[idx]).copy()
    assert np.all(rows[:, :4].view(np.int32).ravel() == DIM)
    v = rows[:, 4:].copy().view(np.float32)
    return np.linalg.norm(v, axis=1)


def load_gpu(p: Path):
    n = p.stat().st_size // REC
    raw = np.memmap(p, dtype=np.int32, mode="r", shape=(n, REC // 4))
    data = np.ascontiguousarray(raw[:, 1:]).view(np.float32).reshape(n, DIM)
    return torch.from_numpy(data).to("cuda", dtype=torch.float16)


def topk_in(mat, q: torch.Tensor, cand: np.ndarray, k: int = 100, row_norms=None):
    q = q.to("cuda", dtype=torch.float16)
    qn = torch.linalg.norm(q.float())
    out_i, out_v = [], []
    for lo in range(0, len(cand), 500_000):
        c = torch.from_numpy(cand[lo:lo + 500_000]).to("cuda")
        sub = mat.index_select(0, c).float()
        s = (sub @ q.float()) / (torch.linalg.norm(sub, dim=1) * qn + 1e-9)
        kk = min(k, s.numel())
        v, i = torch.topk(s, kk)
        out_i.append(c[i].cpu())
        out_v.append(v.cpu())
    v = torch.cat(out_v)
    i = torch.cat(out_i)
    vv, pos = torch.topk(v, min(k, v.numel()))
    return i[pos].numpy()


def arxiv_scope(subj, anchor: str) -> np.ndarray:
    return np.array([i for i, cats in enumerate(subj) if any(p.startswith(anchor) for p in cats)], dtype=np.int64)


def main():
    ds = sys.argv[1]
    if ds == "arxiv":
        cp = R / "data/ARXIV-Dir/arxiv_corpus_vectors.fvecs"
        print("norm sample (first 10):", np.round(norms_at(cp, np.arange(10)), 3))
        n = cp.stat().st_size // REC
        print("norm sample (last 10):", np.round(norms_at(cp, np.arange(n - 10, n)), 3))
        rng = np.random.default_rng(0)
        ns = norms_at(cp, rng.choice(n, 200, replace=False))
        print("norm random200: mean=%.2f p50=%.2f min=%.2f max=%.2f" % (ns.mean(), np.median(ns), ns.min(), ns.max()))
        subj, _ = io.load_arxiv_meta(R / "data/ARXIV-Dir/arxiv_corpus_metadata.json")
        cons = __import__("orjson").loads((R / "data/ARXIV-Dir/arxiv_category_query_constraint.json").read_bytes())
        cgt = io.load_arxiv_gt(R / "data/ARXIV-Dir/arxiv_category_ground_truth.txt")
        qv = io.read_query_fvecs(R / "data/ARXIV-Dir/arxiv_category_query_vectors.fvecs")
        mat = load_gpu(cp)
        for q in range(3):
            anchor = "/" + cons[q]["constraints"]["category"]
            cand = arxiv_scope(subj, anchor)
            ids = topk_in(mat, torch.from_numpy(qv[q]), cand)
            hits = len(set(ids.tolist()) & set(cgt[q].tolist()))
            print(f"cat q{q} scope={len(cand)} GT={len(cgt[q])} overlap@100={hits}")
    else:
        cp = R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs"
        n = cp.stat().st_size // REC
        rng = np.random.default_rng(0)
        ns = norms_at(cp, rng.choice(n, 200, replace=False))
        print("wiki norm random200: mean=%.4f min=%.4f max=%.4f" % (ns.mean(), ns.min(), ns.max()))
        paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
        gt = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
        qv = io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs")
        mat = load_gpu(cp)
        for q in sorted(gt)[:3]:
            anchor = io.lca_dir([str(paths[d]) for d in gt[q]])
            cand = np.array([i for i, p in enumerate(paths) if str(p).startswith(anchor)], dtype=np.int64)
            ids = topk_in(mat, torch.from_numpy(qv[q]), cand)
            hits = len(set(ids.tolist()) & set(gt[q]))
            print(f"wiki q{q} anchor={anchor[:60]} scope={len(cand)} GT={len(gt[q])} overlap@100={hits}")


if __name__ == "__main__":
    main()
