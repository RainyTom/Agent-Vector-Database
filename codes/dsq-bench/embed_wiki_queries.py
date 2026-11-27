"""Re-embed only the 456 WIKI query texts with bge-m3 (authorized scope: queries).

Published dbpedia_dir_2m_query_vectors.fvecs lives in a different vector space from
the published corpus vectors (cos to own GT docs ~ random), so retrieval with it is
undefined. This writes data/WIKI-Dir/dbpedia_dir_2m_query_vectors.bge-m3.fvecs and
validates it against the published corpus + GT.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import orjson
import torch
from transformers import AutoModel, AutoTokenizer

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io  # noqa: E402

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
MODEL = r"C:/Users/24809/models/bge-m3"
DIM, REC = 1024, 4100
OUT = R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.bge-m3.fvecs"


@torch.no_grad()
def encode(tok, model, texts):
    enc = tok(texts, padding=True, truncation=True, max_length=128, return_tensors="pt").to("cuda")
    out = model(**enc).last_hidden_state
    mask = enc["attention_mask"].unsqueeze(-1).to(out.dtype)
    emb = (out * mask).sum(1) / mask.sum(1).clamp(min=1)
    return torch.nn.functional.normalize(emb.float(), dim=1).cpu().numpy().astype(np.float32)


def write_fvecs(path: Path, mat: np.ndarray):
    with open(path, "wb") as f:
        for row in mat:
            f.write(struct.pack("i", DIM))
            f.write(row.astype(np.float32).tobytes())


def main():
    tok = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModel.from_pretrained(MODEL, torch_dtype=torch.float16).cuda().eval()
    qs = [orjson.loads(l) for l in open(R / "data/WIKI-Dir/dbpedia_dir_2m_query.jsonl", encoding="utf-8")]
    texts = [q["text"] for q in qs]
    emb = encode(tok, model, texts)
    assert emb.shape == (len(texts), DIM) and np.isfinite(emb).all()
    write_fvecs(OUT, emb)
    print(f"wrote {OUT} ({len(emb)}x{DIM}, norms {np.linalg.norm(emb, axis=1).mean():.4f})")

    # validation against published corpus + GT
    n = (R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs").stat().st_size // REC
    raw = np.memmap(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs", dtype=np.int32,
                    mode="r", shape=(n, REC // 4))
    data = np.ascontiguousarray(raw[:, 1:]).view(np.float32).reshape(n, DIM)
    img = torch.from_numpy(data).to("cuda", dtype=torch.float16)
    gt = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    rng = np.random.default_rng(0)
    rand = torch.from_numpy(rng.choice(n, 3000, replace=False)).to("cuda")

    for q in [0, 1, 2, 3, 4, 90]:
        qv = torch.from_numpy(emb[q]).to("cuda").float()
        g = img[torch.from_numpy(np.array(gt[q])).to("cuda")].float()
        cg = float((g @ qv).mean() / (g.norm(dim=1).mean() + 1e-9))
        rv = img[rand].float()
        cr = float((rv @ qv).mean() / (rv.norm(dim=1).mean() + 1e-9))
        print(f"q{q}: |GT|={len(gt[q])} cos(GT)={cg:.3f} cos(rand)={cr:.3f}")

    # in-scope top-100 vs GT for 3 queries
    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    for q in [0, 1, 2]:
        anchor = io.lca_dir([str(paths[d]) for d in gt[q]])
        cand = np.array([i for i, p in enumerate(paths) if str(p).startswith(anchor)], dtype=np.int64)
        c = torch.from_numpy(cand).to("cuda")
        sub = img.index_select(0, c).float()
        qv = torch.from_numpy(emb[q]).to("cuda").float()
        s = (sub @ qv) / (sub.norm(dim=1) + 1e-9)
        v, i = torch.topk(s, min(100, len(cand)))
        ids = c[i].cpu().numpy()
        print(f"q{q} anchor={anchor[:44]} scope={len(cand)} overlap@100 vs GT={len(set(ids.tolist()) & set(gt[q]))}")


if __name__ == "__main__":
    main()
