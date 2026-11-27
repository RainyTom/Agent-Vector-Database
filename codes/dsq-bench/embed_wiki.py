"""Embed WIKI-Dir corpus (bge-m3, fp16 GPU) -> fvecs, matching the paper's model.

Published dbpedia_dir_2m_corpus_vectors.fvecs is Drive-quota-blocked; we
regenerate embeddings with the same model (bge-m3, 1024-d, normalized). Query
cosine vs the published query vectors validates the pipeline.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

MODEL_DIR = r"C:/Users/24809/models/bge-m3"
ROOT = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
DIM = 1024


def load_model():
    tok = AutoTokenizer.from_pretrained(MODEL_DIR)
    model = AutoModel.from_pretrained(MODEL_DIR, torch_dtype=torch.float16).cuda().eval()
    return tok, model


@torch.no_grad()
def encode(tok, model, texts: list[str], max_len: int = 256) -> np.ndarray:
    enc = tok(texts, padding=True, truncation=True, max_length=max_len, return_tensors="pt").to("cuda")
    out = model(**enc).last_hidden_state  # (b, t, h) fp16
    mask = enc["attention_mask"].unsqueeze(-1).to(out.dtype)
    emb = (out * mask).sum(1) / mask.sum(1).clamp(min=1)
    return torch.nn.functional.normalize(emb.float(), dim=1).cpu().numpy().astype(np.float32)


def write_fvecs(path: Path, mat: np.ndarray, append_offset: int = 0) -> None:
    mode = "r+b" if path.exists() else "wb"
    with open(path, mode) as f:
        f.seek(append_offset * (4 + DIM * 4))
        for row in mat:
            f.write(struct.pack("i", DIM))
            f.write(row.astype(np.float32).tobytes())


def validate_queries(tok, model):
    import orjson
    qs = [orjson.loads(l) for l in open(ROOT / "data/WIKI-Dir/dbpedia_dir_2m_query.jsonl", encoding="utf-8")]
    texts = [q["text"] for q in qs]
    pub = np.memmap(ROOT / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs",
                    dtype=np.float32, mode="r", shape=(len(texts), DIM))
    pub_n = np.asarray(pub) / (np.linalg.norm(np.asarray(pub), axis=1, keepdims=True) + 1e-12)
    mine = encode(tok, model, texts)
    cos = np.sum(mine * pub_n, axis=1)
    print(f"query cosine: mean={cos.mean():.4f} p50={np.median(cos):.4f} "
          f"p05={np.percentile(cos, 5):.4f} min={cos.min():.4f}", flush=True)
    return cos.mean()


def embed_corpus(tok, model, batch: int, out: Path, limit: int = 0):
    import orjson
    fpath = ROOT / "data/WIKI-Dir/dbpedia_dir_2m_corpus.jsonl"
    done = 0
    t0 = time.time()
    buf: list[str] = []
    with open(fpath, encoding="utf-8") as f:
        for line in f:
            if limit and done >= limit:
                break
            r = orjson.loads(line)
            text = (r.get("title", "") + " " + r.get("text", "")).strip()
            buf.append(text if text else " ")
            if len(buf) >= batch:
                emb = encode(tok, model, buf)
                write_fvecs(out, emb, append_offset=done)
                done += len(buf)
                buf = []
                if done % (batch * 50) == 0:
                    rate = done / (time.time() - t0)
                    eta = (1941679 - done) / max(rate, 1) / 60
                    print(f"{done} docs, {rate:.0f} docs/s, eta {eta:.0f} min", flush=True)
    if buf:
        emb = encode(tok, model, buf)
        write_fvecs(out, emb, append_offset=done)
        done += len(buf)
    print(f"corpus embedded: {done} docs in {(time.time()-t0)/60:.1f} min -> {out}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--corpus", action="store_true")
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out")
    args = ap.parse_args()
    tok, model = load_model()
    out = Path(args.out) if args.out else ROOT / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.regenerated.fvecs"
    if args.validate:
        validate_queries(tok, model)
    if args.corpus:
        embed_corpus(tok, model, args.batch, out, args.limit)


if __name__ == "__main__":
    main()
