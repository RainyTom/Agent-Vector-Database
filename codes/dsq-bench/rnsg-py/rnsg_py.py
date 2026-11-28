"""RNSG 的 Python 忠实移植（arXiv:2603.12913 / PVLDB'26；规格对应原始 C++ code/R-NSG）。

组成（与其它 arm 同口径：同语料 data.bin、同查询、同 scope、同 GT）：
- KNNG 候选：faiss IndexHNSWFlat（C++ 用 faiss IndexNNDescentFlat，同为"候选生成"角色）
- RRNG 剪枝：逐节点、候选按 |a(y)-a(x)| 升序（左右两侧连续扫描、共享 kept 集）、
  见证 = 向量 lune（δ(x,z)<δ(x,y) 且 δ(y,z)<δ(x,y)）∩ a(z) ∈ (min(a),max(a))；
  出度上限 m。numba njit 加速。
- 范围查询：结构遗传性 → scope 内诱导子图仍可导航；种子 = 区间内最接近区间中心的节点
  （a 有序 → 二分定位）；束搜索只在范围内扩展，出界邻居跳过。

CLI：
  python rnsg_py.py build --data exp2/irangegraph/data.bin --out exp2/rnsg/graph.npz
  python rnsg_py.py query --graph exp2/rnsg/graph.npz --ranges exp2/irangegraph/ranges/17.bin \
      --gt exp2/irangegraph/gt/17.bin --data exp2/irangegraph/data.bin --k 10 --ef 200
"""
from __future__ import annotations

import heapq
import struct
import time
from pathlib import Path

import numba
import numpy as np


# ---------------------------------------------------------------------- data io

def read_bin(path: str) -> np.ndarray:
    with open(path, "rb") as f:
        n, d = struct.unpack("ii", f.read(8))
    return np.memmap(path, dtype=np.float32, mode="r", offset=8, shape=(n, d))


def read_ranges(path: str):
    raw = open(path, "rb").read()
    return [struct.unpack("ii", raw[i * 8:(i + 1) * 8]) for i in range(len(raw) // 8)]


def read_gt(path: str, k: int = 10):
    raw = open(path, "rb").read()
    rows = len(raw) // (k * 4)
    return np.frombuffer(raw, dtype=np.int32).reshape(rows, k)


# ---------------------------------------------------------------------- KNNG

def build_knng(data: np.ndarray, k: int = 48, m_hnsw: int = 32, ef: int = 200) -> np.ndarray:
    import faiss
    faiss.omp_set_num_threads(8)
    d = data.shape[1]
    idx = faiss.IndexHNSWFlat(d, m_hnsw, faiss.METRIC_INNER_PRODUCT)
    idx.hnsw.efConstruction = ef
    idx.add(data)
    _, ids = idx.search(data, k + 1)
    out = np.full((data.shape[0], k), -1, dtype=np.int64)
    for i in range(data.shape[0]):
        row = ids[i][ids[i] != i][:k]
        out[i, : len(row)] = row
    return out


# ---------------------------------------------------------------------- RRNG prune

@numba.njit(parallel=True)
def _prune_numba(data: np.ndarray, cand: np.ndarray, a: np.ndarray, m: int) -> np.ndarray:
    n, d = data.shape
    adj = np.full((n, m), -1, dtype=np.int64)
    for x in numba.prange(n):
        ax = a[x]
        xv = data[x]
        # 收集有效候选
        ks = 0
        ys = np.empty(cand.shape[1], dtype=np.int64)
        for j in range(cand.shape[1]):
            y = cand[x, j]
            if y >= 0 and a[y] != ax:
                ys[ks] = y
                ks += 1
        # 按属性间隙升序排序（简单插入排序，ks 小）
        for i in range(1, ks):
            key_v = ys[i]
            key_g = abs(a[key_v] - ax)
            j2 = i - 1
            while j2 >= 0 and abs(a[ys[j2]] - ax) > key_g:
                ys[j2 + 1] = ys[j2]
                j2 -= 1
            ys[j2 + 1] = key_v
        kept_v = np.empty((m, d), dtype=data.dtype)
        kept_a = np.empty(m, dtype=a.dtype)
        kept_cnt = 0
        out_cnt = 0
        for t in range(ks):
            if out_cnt >= m:
                break
            y = ys[t]
            yv = data[y]
            ay = a[y]
            dxy2 = 0.0
            for dd in range(d):
                diff = xv[dd] - yv[dd]
                dxy2 += diff * diff
            dominated = False
            for zi in range(kept_cnt):
                z = kept_v[zi]
                az = kept_a[zi]
                lo = ax if ax < ay else ay
                hi = ax if ax > ay else ay
                if not (az > lo and az < hi):
                    continue
                dzx2 = 0.0
                dzy2 = 0.0
                for dd in range(d):
                    diff1 = xv[dd] - z[dd]
                    diff2 = yv[dd] - z[dd]
                    dzx2 += diff1 * diff1
                    dzy2 += diff2 * diff2
                if dzx2 < dxy2 and dzy2 < dxy2:
                    dominated = True
                    break
            if not dominated:
                adj[x, out_cnt] = y
                out_cnt += 1
                for dd in range(d):
                    kept_v[kept_cnt, dd] = yv[dd]
                kept_a[kept_cnt] = ay
                kept_cnt += 1
    return adj


# ---------------------------------------------------------------------- range search

def search_range(graph: np.ndarray, a: np.ndarray, data_norm: np.ndarray, q: np.ndarray,
                 l: int, r: int, k: int = 10, ef: int = 200):
    """范围 [l,r]（按 a 值，含端点）内的束搜索。data_norm 已归一化 → cosine=IP。"""
    c = (a[l] + a[r]) / 2.0
    seed = int(np.searchsorted(a, c))
    seed = min(max(seed, l), r)
    qn = q / (np.linalg.norm(q) + 1e-12)
    n = graph.shape[0]
    visited = np.zeros(n, dtype=np.bool_)
    visited[seed] = True
    cand = [(0.0, seed)]
    best = []  # (-dist, id)，仅范围内
    expansions = 0
    while cand:
        du, u = heapq.heappop(cand)
        if len(best) >= k and du > -best[0][0]:
            break
        if expansions >= ef:
            break
        expansions += 1
        nb = graph[u]
        for t in range(nb.shape[0]):
            v = int(nb[t])
            if v < 0 or visited[v]:
                continue
            visited[v] = True
            dv = 1.0 - float(np.dot(data_norm[v], qn))
            heapq.heappush(cand, (dv, v))
            if l <= a[v] <= r:
                if len(best) < k:
                    heapq.heappush(best, (-dv, v))
                elif -best[0][0] > dv:
                    heapq.heapreplace(best, (-dv, v))
    out = sorted(best, key=lambda t: -t[0])
    return [i for _, i in out]



