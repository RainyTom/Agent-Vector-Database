"""Shared IO / scoring components for DSQ experiments.

These mirror the components OpenViking uses (see code/source_openviking):
- fvecs vector reader (benchmark reads precomputed .fvecs, bypassing embeddings)
- brute-force ANN scoring over a candidate bitmap (OpenViking native backend is
  BruteForceIndex: src/index/detail/vector/common/bruteforce.h; the paper's PG/IVF
  backends are not present in this snapshot)
- directory path parsing consistent with OpenViking's uri normalization
  (src/index/detail/scalar/bitmap_field_group.h:277-282 prepends "/")
"""
from __future__ import annotations

import mmap
import re
from pathlib import Path

import numpy as np

DIM = 1024
RECORD = 4 + DIM * 4  # fvecs record: int32 dim + 1024 floats


def read_fvecs(path: str | Path) -> np.memmap:
    """Open an fvecs file as a read-only (n, 1024) float32 memmap."""
    p = Path(path)
    size = p.stat().st_size
    n = size // RECORD
    return np.memmap(p, dtype=np.float32, mode="r", shape=(n, DIM))


def read_query_fvecs(path: str | Path) -> np.ndarray:
    """Read a small fvecs file fully into memory."""
    p = Path(path)
    size = p.stat().st_size
    n = size // RECORD
    a = np.memmap(p, dtype=np.float32, mode="r", shape=(n, DIM))
    return np.asarray(a)


# ---------------------------------------------------------------- streaming IO

_CHUNK = 1 << 23


def _stream_matches(path: str | Path, pattern: re.Pattern[str]):
    """Yield regex matches over a (large) file.

    The Dir datasets' JSON is ASCII-only (ids, category slugs, ISO dates), so a
    single whole-file decode (~0.5-1GB for 460-600MB files) is cheaper and safer
    than chunked matching, which loses matches at 8MB boundaries.
    """
    data = Path(path).read_bytes().decode("utf-8", "ignore")
    yield from pattern.finditer(data)


PATH_PAIR = re.compile(r'"id":\s*(\d+),\s*"path":\s*"((?:[^"\\]|\\.)*)"')
META_OBJ = re.compile(
    r'"id":\s*(\d+),\s*"categories":\s*\[(?P<cats>[\s\S]*?)\],[\s\S]{0,500}?"time":\s*"([^"]*)"',
)


def load_wiki_paths(path: str | Path) -> np.ndarray:
    """dbpedia_dir_2m_corpus_paths.json -> np.ndarray[str] indexed by entry id."""
    n = 0
    pairs: dict[int, str] = {}
    for m in _stream_matches(path, PATH_PAIR):
        i = int(m.group(1))
        pairs[i] = m.group(2)
        n = max(n, i + 1)
    assert len(pairs) == n, f"wiki ids not contiguous: {len(pairs)} vs {n}"
    out = np.empty(n, dtype=object)
    for i, s in pairs.items():
        out[i] = normalize_path(s)
    return out


def load_arxiv_meta(path: str | Path) -> tuple[list[list[str]], np.ndarray]:
    """arxiv_corpus_metadata.json -> (subject_paths_per_entry, time_paths).

    subject: ALL categories per entry (the paper's dataset binds every category;
    multi-binding gives ~5.9M pairs). time: single path per entry.
    """
    n = 0
    subj: dict[int, list[str]] = {}
    time: dict[int, str] = {}
    for m in _stream_matches(path, META_OBJ):
        i = int(m.group(1))
        cats = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(2))
        subj[i] = [normalize_path(c) for c in cats] or ["/"]
        time[i] = normalize_path(m.group(3))
        n = max(n, i + 1)
    assert len(subj) == n == len(time), f"arxiv ids not contiguous: {len(subj)} vs {n}"
    s = [subj[i] for i in range(n)]
    t = np.empty(n, dtype=object)
    for i in range(n):
        t[i] = time.get(i, "/")
    return s, t


def normalize_path(p: str) -> str:
    """OpenViking path-key normalization: leading '/', keep trailing '/'."""
    if not p.startswith("/"):
        p = "/" + p
    return p


def load_wiki_gt(path: str | Path) -> dict[int, list[int]]:
    """dbpedia_dir_2m_groundtruth.tsv: query-id -> corpus ids."""
    gt: dict[int, list[int]] = {}
    with open(path, encoding="utf-8") as f:
        next(f)
        for line in f:
            q, c, _ = line.split("\t")
            gt.setdefault(int(q), []).append(int(c))
    return gt


def load_arxiv_gt(path: str | Path) -> np.ndarray:
    """arxiv ground truth: line i = space-separated ids for query i."""
    lines = Path(path).read_text().splitlines()
    return np.array([[int(x) for x in ln.split()] for ln in lines if ln.strip()])


def lca_dir(paths: list[str]) -> str:
    """Longest common directory prefix (with trailing '/')."""
    if not paths:
        return "/"
    parts = [p.strip("/").split("/") for p in paths]
    prefix = parts[0]
    for segs in parts[1:]:
        k = 0
        while k < min(len(prefix), len(segs)) and prefix[k] == segs[k]:
            k += 1
        prefix = prefix[:k]
        if not prefix:
            return "/"
    return "/" + "/".join(prefix) + "/"
