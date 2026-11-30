"""ARXIV-Dir Single/Multi 两臂 prepare（验证模式，一次建图）。

GT 口径（用户指定）：pre-filter——每个 (arm, depth, dir) 组一次预过滤
（该 scope 的唯一 item 有序集合，冻结），组内全部 qid 共用一次分块精确扫描，
不是逐 (qid, scope) 重复 gather，也不是全库扫描。

Single：每 item 用 sha256("arxiv-single:<id>") 选一条学科路径（冻结映射，落盘）。
Multi：全部有效学科路径，物理行 = 绑定（item,dir）；目录树 DFS 下子树行连续。

输出 ~/work/agent-vector-database/results/arxiv-multipath/<arm>/：
  base.bin / queries.bin / workload.json / order.u32 / dataset.json
  Single/single-mapping.tsv.gz
"""
import collections
import gzip
import hashlib
import json
import os
import time

import numpy as np

D = "/mnt/d/2026040404-yiming/2026-11-vector-database/datasets/ARXIV-Dir/"
OUT = "/home/daihua/work/agent-vector-database/results/arxiv-multipath"
K = 10
DIM = 1024

t0 = time.time()
def log(msg):
    print(f"[{time.time()-t0:7.1f}s] {msg}", flush=True)

def norm_dir(p):
    p = p.strip()
    if not p.startswith("/"):
        p = "/" + p
    if not p.endswith("/"):
        p += "/"
    return p

log("loading metadata")
meta = json.load(open(D + "arxiv_corpus_metadata.json", encoding="utf-8"))
n = len(meta)
log(f"items={n}")

children = {}
leaf_items = {}          # Multi 直接绑定: dir -> [item ids]
all_dirs = set()
for e in meta:
    for cpath0 in e["categories"]:
        cpath = norm_dir(cpath0)
        segs = [s for s in cpath.strip("/").split("/") if s]
        node = "/"
        for seg in segs:
            nxt = node + seg + "/"
            children.setdefault(node, {})[seg] = nxt
            all_dirs.add(nxt)
            node = nxt
        all_dirs.add(node)
        leaf_items.setdefault(node, []).append(e["id"])
dirs_sorted = sorted(all_dirs)
log(f"dirs={len(dirs_sorted)}")

def pick_single(idx, paths):
    h = hashlib.sha256(f"arxiv-single:{idx}".encode()).digest()
    return norm_dir(paths[h[0] % len(paths)])

dupe_in_list = sum(1 for e in meta if len(set(e["categories"])) != len(e["categories"]))
log(f"items with duplicate category strings inside list: {dupe_in_list}")

single_pick = {e["id"]: pick_single(e["id"], e["categories"]) for e in meta}
single_leaf_items = collections.defaultdict(list)
for e in meta:
    single_leaf_items[single_pick[e["id"]]].append(e["id"])

def dfs_rows(leaf_map):
    order, row_dir = [], []
    stack = [("/", False)]
    while stack:
        node, exiting = stack.pop()
        if exiting:
            continue
        for it in leaf_map.get(node, []):
            order.append(it)
            row_dir.append(node)
        for seg in sorted(children.get(node, {}), reverse=True):
            stack.append((children[node][seg], False))
    return order

log("computing DFS orders")
order_multi = dfs_rows(leaf_items)
order_single = dfs_rows(single_leaf_items)
log(f"Single rows={len(order_single)}  Multi rows={len(order_multi)}")

log("loading corpus fvecs (memmap)")
src = np.memmap(D + "arxiv_corpus_vectors.fvecs", dtype=np.float32, mode="r", shape=(n, DIM + 1))
vecs = np.ascontiguousarray(src[:, 1:], dtype=np.float32)
del src
log("normalizing unique vectors")
vecs /= (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12)

queries_raw = np.memmap(D + "arxiv_category_query_vectors.fvecs", dtype=np.float32, mode="r", shape=(1000, DIM + 1))
queries = np.ascontiguousarray(queries_raw[:, 1:], dtype=np.float32)
del queries_raw
queries /= (np.linalg.norm(queries, axis=1, keepdims=True) + 1e-12)

cons = json.load(open(D + "arxiv_category_query_constraint.json", encoding="utf-8"))
roots = sorted({d.split("/")[1] + "/" for d in dirs_sorted})
log(f"roots={len(roots)}: {roots}")

# ---------- 行区间：子树连续 ----------
def build_spans(leaf_map):
    cnt = collections.Counter()
    for d, lst in leaf_map.items():
        cnt[d] = len(lst)
    sub, start, spans, direct = {}, {}, {}, {}
    def size(node):
        if node in sub:
            return sub[node]
        s = cnt.get(node, 0)
        for ch in children.get(node, {}).values():
            s += size(ch)
        sub[node] = s
        return s
    off = 0
    stack = [("/", False)]
    while stack:
        node, exiting = stack.pop()
        if exiting:
            continue
        start[node] = off
        off += cnt.get(node, 0)
        for seg in sorted(children.get(node, {}), reverse=True):
            stack.append((children[node][seg], False))
    for d in dirs_sorted:
        sz = size(d)
        spans[d] = (start[d], start[d] + sz - 1) if sz else (1, 0)
        c = cnt.get(d, 0)
        direct[d] = (start[d], start[d] + c - 1) if c else (1, 0)
    return spans, direct

log("computing spans (Single/Multi)")
spans_s, direct_s = build_spans(single_leaf_items)
spans_m, direct_m = build_spans(leaf_items)

# ---------- 唯一 item 集合（递归口径）----------
log("collecting unique items per dir (Single)")
uniq_s = {d: set(order_single[spans_s[d][0]: spans_s[d][1] + 1]) if spans_s[d][1] >= spans_s[d][0] else set()
          for d in dirs_sorted}
log("collecting unique items per dir (Multi)")
uniq_m = {d: set(order_multi[spans_m[d][0]: spans_m[d][1] + 1]) if spans_m[d][1] >= spans_m[d][0] else set()
          for d in dirs_sorted}
log("unique sets done")

# ---------- 分组：GT 按 (arm, depth, dir) 一次预过滤 + 组内全部 qid ----------
groups = collections.defaultdict(list)
for c in cons:
    dth = norm_dir(c["constraints"]["category"])
    qid = c["query_id"]
    for arm in ("Single", "Multi"):
        groups[(arm, -1, dth)].append(qid)
        groups[(arm, 0, dth)].append(qid)
for arm in ("Single", "Multi"):
    for dth in roots:
        key = "/" + dth                    # roots 是去前缀形式，树节点键带前导斜杠
        groups[(arm, -1, key)].append(0)   # 控制查询（复用 qid=0 向量，标 control）
log(f"GT groups={len(groups)}")

vecs_full = vecs  # (n, DIM) 归一化唯一 item 矩阵

def gt_for_group(arm, depth, dth, qids, leaf_map, single_leaf_map):
    """pre-filter：该 scope 的唯一 item 有序集合一次冻结，组内全部 qid 分块精确 top-k。

    返回 (m, K)：每查询 top-k 的唯一 item id（不足 K 用 -1 填充，已按距离降序）。"""
    if depth == -1:
        l, r = (spans_m if arm == "Multi" else spans_s)[dth]
        allowed = uniq_m[dth] if arm == "Multi" else uniq_s[dth]
    else:
        l, r = (direct_m if arm == "Multi" else direct_s)[dth]
        allowed = set(leaf_map.get(dth, ())) if arm == "Multi" else set(single_leaf_map.get(dth, ()))
    m = len(qids)
    if r < l or not allowed:
        return np.full((m, K), -1, dtype=np.int64)
    ids_arr = np.fromiter(sorted(allowed), dtype=np.int64, count=len(allowed))
    Q = queries[qids]                                  # (m, DIM)
    kk_cap = min(K, len(ids_arr))
    best_vals = np.full((m, kk_cap), -np.inf, dtype=np.float32)
    best_ids = np.zeros((m, kk_cap), dtype=np.int64)
    CH = 262144
    for lo in range(0, len(ids_arr), CH):
        chunk = ids_arr[lo:lo + CH]
        S = vecs_full[chunk] @ Q.T                     # (c, m)
        kk = min(kk_cap, len(chunk))
        idx = np.argpartition(-S, kk - 1, axis=0)[:kk]  # 每 m 列各取前 kk
        vals = np.take_along_axis(S, idx, axis=0)       # (kk, m)
        cids = chunk[idx]                               # (kk, m)
        cand_vals = np.concatenate([best_vals, vals.T], axis=1)   # (m, kk_cap+kk)
        cand_ids = np.concatenate([best_ids, cids.T], axis=1)     # (m, kk_cap+kk)
        order_ = np.argsort(-cand_vals, axis=1, kind="stable")[:, :kk_cap]
        best_vals = np.take_along_axis(cand_vals, order_, axis=1)
        best_ids = np.take_along_axis(cand_ids, order_, axis=1)
    gt = best_ids.astype(np.int64)
    gt[~np.isfinite(best_vals)] = -1
    return gt

rows_out = {"Single": [], "Multi": []}
log("computing GT (pre-filter grouped)")
for (arm, depth, dth), qids in sorted(groups.items()):
    gt = gt_for_group(arm, depth, dth, qids, leaf_items, single_leaf_items)
    if depth == -1:
        l, r = (spans_m if arm == "Multi" else spans_s)[dth]
    else:
        l, r = (direct_m if arm == "Multi" else direct_s)[dth]
    uniq_arm = (uniq_m if arm == "Multi" else uniq_s)
    leaf_arm = (leaf_items if arm == "Multi" else single_leaf_items)
    C = len(uniq_arm.get(dth, ())) if depth == -1 else len(leaf_arm.get(dth, ()))
    for j, qid in enumerate(qids):
        path_key = dth
        rows_out[arm].append({"qid": int(qid), "depth": depth, "path": path_key,
                              "l": int(l), "r": int(r),
                              "gt": [int(x) for x in gt[j]], "C": int(C),
                              "control": depth == -1 and path_key in roots})
log(f"workload rows: Single={len(rows_out['Single'])} Multi={len(rows_out['Multi'])}")

# ---------- 落盘 ----------
for arm, order_arr in (("Single", order_single), ("Multi", order_multi)):
    out = f"{OUT}/{arm}"
    os.makedirs(out, exist_ok=True)
    rows_n = len(order_arr)
    log(f"{arm}: writing base.bin ({rows_n} rows)")
    base = np.empty((rows_n, DIM), dtype=np.float32)
    base[:] = vecs[order_arr]
    with open(f"{out}/base.bin", "wb") as f:
        f.write(np.asarray([rows_n, DIM], dtype=np.int32).tobytes())
        f.write(base.tobytes())
    del base
    with open(f"{out}/queries.bin", "wb") as f:
        f.write(np.asarray([1000, DIM], dtype=np.int32).tobytes())
        f.write(np.ascontiguousarray(queries).tobytes())
    wl = {"paths": [int(x) for x in order_arr], "rows": rows_out[arm]}
    json.dump(wl, open(f"{out}/workload.json", "w"), separators=(",", ":"))
    with open(f"{out}/order.u32", "wb") as f:
        f.write(np.asarray(order_arr, dtype=np.uint32).tobytes())
    json.dump({"arm": arm, "rows": rows_n, "unique_items": n, "dim": DIM,
               "queries": 1000, "metric": "squared_l2", "normalized": True,
               "k": K, "scope_source": "explicit_scopes", "dirs": len(dirs_sorted),
               "control_rows": sum(1 for r in rows_out[arm] if r["control"])},
              open(f"{out}/dataset.json", "w"), indent=1)
    log(f"{arm}: done -> {out}")

with gzip.open(f"{OUT}/Single/single-mapping.tsv.gz", "wt") as f:
    for i in range(n):
        f.write(f"{i}\t{single_pick[i]}\n")
log("all done")
