"""Pin down ARXIV vector/query/GT alignment."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import torch
import orjson

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io  # noqa: E402

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
DIM, REC = 1024, 4100
CP = R / "data/ARXIV-Dir/arxiv_corpus_vectors.fvecs"


def load_gpu(p: Path):
    n = p.stat().st_size // REC
    raw = np.memmap(p, dtype=np.int32, mode="r", shape=(n, REC // 4))
    data = np.ascontiguousarray(raw[:, 1:]).view(np.float32).reshape(n, DIM)
    return torch.from_numpy(data).to("cuda", dtype=torch.float16)


def vec_at(img, ids) -> torch.Tensor:
    c = torch.from_numpy(np.asarray(ids, dtype=np.int64)).to("cuda")
    return img.index_select(0, c).float()


def cos(q, v):
    return float((q @ v.T).mean() / (q.norm() * v.norm(dim=1).mean() + 1e-9)) if v.dim() == 2 else float(q @ v / (q.norm() * v.norm() + 1e-9))


def main():
    subj, timep = io.load_arxiv_meta(R / "data/ARXIV-Dir/arxiv_corpus_metadata.json")
    qA = io.read_query_fvecs(R / "data/ARXIV-Dir/arxiv_query_vectors.fvecs")
    qB = io.read_query_fvecs(R / "data/ARXIV-Dir/arxiv_category_query_vectors.fvecs")
    cgt = io.load_arxiv_gt(R / "data/ARXIV-Dir/arxiv_category_ground_truth.txt")
    gt = io.load_arxiv_gt(R / "data/ARXIV-Dir/arxiv_ground_truth.txt")
    cons_c = orjson.loads((R / "data/ARXIV-Dir/arxiv_category_query_constraint.json").read_bytes())
    q0 = 0
    anchor = "/" + cons_c[q0]["constraints"]["category"]
    scope = np.array([i for i, cats in enumerate(subj) if any(p.startswith(anchor) for p in cats)])
    in_scope = np.isin(cgt[q0], scope).mean() if len(cgt[q0]) else 0
    print(f"q0 anchor={anchor} scope={len(scope)} catGT_in_scope={in_scope:.2f} genGT_in_scope={np.isin(gt[q0], scope).mean():.2f}")
    img = load_gpu(CP)
    rng = np.random.default_rng(0)
    rand = rng.choice(img.shape[0], 2000, replace=False)
    for name, qv in [("A=arxiv_query_vectors", qA), ("B=category_query_vectors", qB)]:
        q = torch.from_numpy(qv[q0]).to("cuda").float()
        qn = q / q.norm()
        gt_v = vec_at(img, cgt[q0])
        rnd_v = vec_at(img, rand)
        c_gt = float((gt_v @ qn).mean())
        c_rnd = float((rnd_v @ qn).mean())
        print(f"{name}: cos to catGT mean={c_gt:.3f}, random mean={c_rnd:.3f}")
        # top100 in scope
        c = torch.from_numpy(scope).to("cuda")
        sub = img.index_select(0, c).float()
        s = (sub @ qn) / (sub.norm(dim=1) + 1e-9)
        v, i = torch.topk(s, 100)
        ids = c[i].cpu().numpy()
        print(f"   in-scope overlap@100 vs catGT={len(set(ids.tolist()) & set(cgt[q0].tolist()))}, vs genGT={len(set(ids.tolist()) & set(gt[q0].tolist()))}")
        print(f"   overlap with catGT+1={len(set(ids.tolist()) & set((cgt[q0]+1).tolist()))}, -1={len(set(ids.tolist()) & set((cgt[q0]-1).tolist()))}")


if __name__ == "__main__":
    main()
