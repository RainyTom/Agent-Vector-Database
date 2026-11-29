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

class BruteForceScorer:
    """Inner-product brute-force scorer with a device-resident corpus matrix.

    dtype: fp16 storage + fp32 accumulation inside torch matmul (identical for
    every design; the published fvecs are fp32 but 1.9-2.8M x 1024 fp32 does not
    fit an 8GB GPU alongside the app).
    """

    def __init__(self, corpus_path: str | Path, normalize: bool = False,
                 fmt: str = "fvecs", in_memory: bool = False):
        p = Path(corpus_path)
        from common.io import DIM, RECORD, read_fvecs

        if fmt == "bin":
            # exp2 .bin: int32 n, int32 dim, then n*dim float32 (no per-row header)
            n = (p.stat().st_size - 8) // (DIM * 4)
            mm_bin = lambda: np.memmap(p, dtype=np.float32, mode="r",
                                       offset=8, shape=(n, DIM))
        else:
            n = p.stat().st_size // RECORD
            mm_bin = lambda: read_fvecs(p)
        self.n = n
        self.dim = DIM
        self.normalize = normalize
        if torch is not None and _DEV == "cuda":
            mm = mm_bin()
            self.mat = torch.from_numpy(np.asarray(mm)).to(_DEV, dtype=torch.float16)
            del mm
        else:
            self.mat = None  # numpy path scores on demand from memmap
            self.mm = mm_bin()
            if in_memory:
                # keep the corpus resident so 456 full-corpus scans stay in RAM
                self.mm = np.ascontiguousarray(self.mm)
        self.chunk = 262144  # rows per block in the numpy top-k scan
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
                idx = torch.from_numpy(c).to(_DEV)
                sub = self.mat.index_select(0, idx)  # (m, d) fp16
                scores = sub @ qv.half()  # fp32 accumulate
                if self.normalize:
                    scores = scores / (self.row_norm[idx] * qv.norm() + 1e-9)
                vals, pos = torch.topk(scores.float(), k2)
                order = pos.cpu().numpy()
                return c[order], vals.cpu().numpy()
        q = q.astype(np.float32)
        qn = float(np.linalg.norm(q))
        k2 = min(k, c.shape[0])
        best_s = np.empty(0, dtype=np.float32)
        best_i = np.empty(0, dtype=np.int64)
        for lo in range(0, c.shape[0], self.chunk):
            blk = c[lo:lo + self.chunk]
            sub = self.mm[blk]
            s = (sub @ q).astype(np.float32)
            if self.normalize:
                s = s / (np.linalg.norm(sub, axis=1) * qn + 1e-9)
            kk = min(k2, s.shape[0])
            take = np.argpartition(-s, kk - 1)[:kk]
            all_s = np.concatenate([best_s, s[take]])
            all_i = np.concatenate([best_i, blk[take]])
            top = np.argsort(-all_s, kind="stable")[:k2]
            best_s, best_i = all_s[top], all_i[top]
        return best_i, best_s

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
