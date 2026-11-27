#!/usr/bin/env python
"""Identify the embedding model behind the published WIKI query vectors."""
import sys
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io  # noqa: E402

ROOT = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")


def load_ms(model_id: str, name: str):
    import orjson
    import urllib.request
    dst = Path(rf"C:/Users/24809/models/{name}")
    dst.mkdir(parents=True, exist_ok=True)
    files = ["config.json", "tokenizer.json", "tokenizer_config.json",
             "special_tokens_map.json", "modules.json", "sentence_bert_config.json"]
    for f in files:
        out = dst / f
        if out.exists() and out.stat().st_size > 100:
            continue
        u = f"https://modelscope.cn/api/v1/models/{model_id}/repo?FilePath={f}"
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "dl/1.0"}), timeout=60)
        out.write_bytes(r.read())
    # weights
    for w in ["model.safetensors", "pytorch_model.bin"]:
        u = f"https://modelscope.cn/api/v1/models/{model_id}/repo?FilePath={w}"
        req = urllib.request.Request(u, method="HEAD")
        try:
            rr = urllib.request.urlopen(req, timeout=30)
            size = int(rr.headers.get("Content-Length", 0))
        except Exception:
            size = 0
        out = dst / w
        if size and (not out.exists() or out.stat().st_size != size):
            import subprocess
            subprocess.run([sys.executable, str(Path(__file__).parent / "dl_resume.py"), u, str(out)], check=True)
        if size and out.exists():
            break
    tok = AutoTokenizer.from_pretrained(dst)
    model = AutoModel.from_pretrained(dst, torch_dtype=torch.float16).cuda().eval()
    return tok, model


@torch.no_grad()
def encode(tok, model, texts, max_len=256, prefix=""):
    enc = tok([prefix + t for t in texts], padding=True, truncation=True, max_length=max_len,
              return_tensors="pt").to("cuda")
    out = model(**enc).last_hidden_state
    mask = enc["attention_mask"].unsqueeze(-1).to(out.dtype)
    emb = (out * mask).sum(1) / mask.sum(1).clamp(min=1)
    return torch.nn.functional.normalize(emb.float(), dim=1).cpu().numpy().astype(np.float32)


def main():
    import orjson
    qs = [orjson.loads(l) for l in open(ROOT / "data/WIKI-Dir/dbpedia_dir_2m_query.jsonl", encoding="utf-8")]
    texts = [q["text"] for q in qs][:100]
    pub = np.memmap(ROOT / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs",
                    dtype=np.float32, mode="r", shape=(456, 1024))
    pub_n = np.asarray(pub)[:100] / np.linalg.norm(np.asarray(pub)[:100], axis=1, keepdims=True)

    candidates = [
        ("BAAI/bge-large-en-v1.5", "bge-large-en-v1.5", ""),
        ("mixedbread-ai/mxbai-embed-large-v1", "mxbai-embed-large-v1", ""),
        ("intfloat/e5-large-v2", "e5-large-v2", "query: "),
    ]
    for mid, name, prefix in candidates:
        try:
            tok, model = load_ms(mid, name)
            mine = encode(tok, model, texts, prefix=prefix)
            del model, tok
            torch.cuda.empty_cache()
            cos = np.sum(mine * pub_n, axis=1)
            print(f"{name}: cos mean={cos.mean():.4f} p50={np.median(cos):.4f} p05={np.percentile(cos,5):.4f}", flush=True)
        except Exception as e:
            print(f"{name}: FAILED {repr(e)[:140]}", flush=True)


if __name__ == "__main__":
    main()
