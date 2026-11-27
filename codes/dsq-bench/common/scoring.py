"""Brute-force ANN scoring over a candidate set — shared by all designs.

OpenViking's native vector executor in this snapshot is BruteForceIndex
(src/index/detail/vector/vector_index_adapter.h:46-108; bruteforce.h), i.e. exact
scoring of every candidate in the filter bitmap. The paper's PG/IVF executors do
not exist in this checkout, so per the task ("ANN索引要一致") all designs score
candidates with the same exact IP brute force here.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

try:
    import torch

    _DEV = "cuda" if torch.cuda.is_available() else "cpu"
except Exception:  # pragma: no cover
    torch = None
    _DEV = "cpu"

_MAT: dict[str, "object"] = {}


class BruteForceScorer:
    """Inner-product brute-force scorer with a device-resident corpus matrix.

    dtype: fp16 storage + fp32 accumulation inside torch matmul (identical for
    every design; the published fvecs are fp32 but 1.9-2.8M x 1024 fp32 does not
    fit an 8GB GPU alongside the app).
    """

    def __init__(self, corpus_path: str | Path, normalize: bool = False):
        p = Path(corpus_path)
        from common.io import DIM, RECORD, read_fvecs

        n = p.stat().st_size // RECORD
        self.n = n
        self.dim = DIM
        self.normalize = normalize
        if torch is not None and _DEV == "cuda":
            mm = read_fvecs(p)
            self.mat = torch.from_numpy(np.asarray(mm)).to(_DEV, dtype=torch.float16)
            del mm
        else:
            self.mat = None  # numpy path scores on demand from memmap
            self.mm = read_fvecs(p)
        self.torch = torch
        self.row_norm = None
        if normalize and self.mat is not None:
            norms = []
            with torch.no_grad():
                for lo in range(0, self.n, 500_000):
                    chunk = self.mat[lo:lo + 500_000].float()
                    norms.append(chunk.pow(2).sum(1).sqrt())
                self.row_norm = torch.cat(norms)

    def topk(self, q: np.ndarray, candidates: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
        """Return (top-k candidate ids sorted by score desc, scores)."""
        c = np.sort(candidates.astype(np.int64))
        if self.mat is not None:
            with torch.no_grad():
                qv = torch.from_numpy(q.astype(np.float32)).to(_DEV)
                k2 = min(k, c.shape[0])
                # Large scopes: full-matrix matmul beats a scattered gather of >1GB.
                if c.shape[0] * 20 >= self.n:
                    scores = (self.mat @ qv.half()).float()
                    if self.normalize:
                        scores = scores / (self.row_norm * qv.norm() + 1e-9)
                    mask = torch.full_like(scores, float("-inf"))
                    idx = torch.from_numpy(c).to(_DEV)
                    mask[idx] = scores[idx]
                    vals, pos = torch.topk(mask, k2)
                    return c[pos.cpu().numpy()], vals.cpu().numpy()
                idx = torch.from_numpy(c).to(_DEV)
                sub = self.mat.index_select(0, idx)  # (m, d) fp16
                scores = sub @ qv.half()  # fp32 accumulate
                if self.normalize:
                    scores = scores / (self.row_norm[idx] * qv.norm() + 1e-9)
                vals, pos = torch.topk(scores.float(), k2)
                order = pos.cpu().numpy()
                return c[order], vals.cpu().numpy()
        q = q.astype(np.float32)
        scores = self.mm[c] @ q
        if self.normalize:
            scores = scores / (np.linalg.norm(self.mm[c], axis=1) * np.linalg.norm(q) + 1e-9)
        k2 = min(k, c.shape[0])
        pos = np.argpartition(-scores, k2 - 1)[:k2]
        order = pos[np.argsort(-scores[pos])]
        return c[order], scores[order]

    def brute_topk_all(self, q: np.ndarray, k: int) -> np.ndarray:
        """Global exact top-k (for our own ground truth)."""
        if self.mat is not None:
            with torch.no_grad():
                qv = torch.from_numpy(q.astype(np.float32)).to(_DEV)
                best_vals = torch.full((k,), -1e30, device=_DEV)
                best_ids = torch.zeros(k, dtype=torch.long, device=_DEV)
                step = 1_000_000
                for lo in range(0, self.n, step):
                    hi = min(lo + step, self.n)
                    scores = self.mat[lo:hi] @ qv
                    k2 = min(k, hi - lo)
                    vals, pos = torch.topk(scores.float(), k2)
                    vals = vals.to(_DEV)
                    ids = pos.to(_DEV) + lo
                    cat_vals = torch.cat([best_vals, vals])
                    cat_ids = torch.cat([best_ids, ids])
                    k3 = min(k, cat_vals.numel())
                    best_vals, order = torch.topk(cat_vals, k3)
                    best_ids = cat_ids[order][:k]
                    best_vals = best_vals[:k] if best_vals.numel() > k else best_vals
                return best_ids[:k].cpu().numpy()
        q = q.astype(np.float32)
        best_ids = np.zeros(k, dtype=np.int64)
        best_vals = np.full(k, -np.inf)
        for lo in range(0, self.n, 1_000_000):
            hi = min(lo + 1_000_000, self.n)
            scores = self.mm[lo:hi] @ q
            k2 = min(k, hi - lo)
            pos = np.argpartition(-scores, k2 - 1)[:k2]
            vals = scores[pos]
            ids = pos + lo
            all_v = np.concatenate([best_vals, vals])
            all_i = np.concatenate([best_ids, ids])
            top = np.argsort(-all_v)[:k]
            best_vals, best_ids = all_v[top], all_i[top]
        return best_ids
