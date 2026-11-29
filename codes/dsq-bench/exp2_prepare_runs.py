"""Split the mixed 544-row exp2 workload into per-depth runs, convert inputs for
the iRangeGraph / R-NSG binaries, and independently verify ranges/GT.

Order matters: all checks run before any downstream input is published, so a
failed check never leaves half-validated files behind.

Outputs (R = /mnt/d/.../exp2-run):
  exp2/irangegraph/ranges/rec/17.bin, gt/rec/17.bin, query/rec.bin     456 递归
  exp2/irangegraph/ranges/nonrec/0.bin, gt/nonrec/0.bin, query/nonrec.bin 88 非递归
  exp2/rnsg/{labels.json, query_rec.fvecs, query_nonrec.fvecs,
             qrange_rec.json, qrange_nonrec.json, gt_rec.json, gt_nonrec.json,
             data.fvecs}
"""
from __future__ import annotations

import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

R = Path("/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run")
sys.path.insert(0, str(R / "code"))
sys.path.insert(0, str(R / "scripts"))

import exp2_build_bins as exp2  # noqa: E402
from common import io  # noqa: E402

K = 10
E = R / "exp2" / "irangegraph"
OUT_RNSG = R / "exp2" / "rnsg"


def write_pairs(path: Path, pairs):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        for l, r in pairs:
            f.write(struct.pack("ii", int(l), int(r)))


def write_gt(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        for row in rows:
            assert len(row) == K, (len(row), row[:3])
            f.write(np.asarray(row, dtype=np.int32).tobytes())


def write_query_bin(path: Path, arr: np.ndarray):
    path.parent.mkdir(parents=True, exist_ok=True)
    n, d = arr.shape
    with open(path, "wb") as f:
        f.write(struct.pack("ii", n, d))
        f.write(arr.astype(np.float32).tobytes())


def write_fvecs(path: Path, arr: np.ndarray):
    """arr (n, d) float32 -> fvecs (per-row int32 dim + floats)."""
    n, d = arr.shape
    with open(path, "wb") as f:
        hdr = struct.pack("i", d)
        for i in range(n):
            f.write(hdr)
            f.write(np.ascontiguousarray(arr[i], dtype=np.float32).tobytes())


def main():
    paths = io.load_wiki_paths(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
    n = len(paths)
    pos, dir_pos, n_bound, children, sub_max, total = exp2.build_trie_order(paths)
    assert sub_max["/"] == total - 1, (sub_max["/"], total - 1)
    pos_sorted = np.sort(pos[:n])
    order_rows = np.argsort(pos[:n])
    rank_of_orig = np.empty(n, dtype=np.int64)
    rank_of_orig[order_rows] = np.arange(n)

    gt_map = io.load_wiki_gt(R / "data/WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
    qv = np.asarray(io.read_query_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"))

    # ---- rebuild rows exactly like exp2_build_bins.main() ----
    rows = []  # (qid, kind, anchor, (l, r))
    for qid in sorted(gt_map):
        anchor = io.lca_dir([str(paths[d]) for d in gt_map[qid]])
        if anchor not in dir_pos:
            continue
        start = np.searchsorted(pos_sorted, dir_pos[anchor], side="left")
        end = np.searchsorted(pos_sorted, sub_max[anchor], side="right") - 1
        rows.append((qid, "rec", anchor, (int(start), int(end))))
        start2 = np.searchsorted(pos_sorted, dir_pos[anchor], side="right")
        nb = n_bound.get(anchor, 0)
        if nb:
            rows.append((qid, "nonrec", anchor, (int(start2), int(start2 + nb - 1))))

    raw_ranges = open(E / "ranges" / "17.bin", "rb").read()
    got = np.frombuffer(raw_ranges, dtype=np.int32).reshape(-1, 2)
    assert got.shape[0] == len(rows), (got.shape, len(rows))
    want = np.asarray([r[3] for r in rows], dtype=np.int32)
    assert np.array_equal(got, want), "ranges/17.bin does not match recomputation"

    raw_gt = open(E / "gt" / "17.bin", "rb").read()
    assert len(raw_gt) == len(rows) * K * 4, (
        f"gt/17.bin size {len(raw_gt)} != {len(rows) * K * 4}")
    gt_rows = np.frombuffer(raw_gt, dtype=np.int32).reshape(-1, K)

    rec_idx = [i for i, r in enumerate(rows) if r[1] == "rec"]
    non_idx = [i for i, r in enumerate(rows) if r[1] == "nonrec"]
    print(f"rows={len(rows)} rec={len(rec_idx)} nonrec={len(non_idx)}")
    nb_vals = [rows[i][3][1] - rows[i][3][0] + 1 for i in non_idx]
    if nb_vals:
        print(f"nonrec candidate n: min={min(nb_vals)} max={max(nb_vals)}")

    # ---- independent check: sorted-path prefix sets vs ranges ----
    order_path = np.argsort(paths, kind="stable")
    sp = paths[order_path]

    def ranks_of_range(lo: int, hi: int) -> np.ndarray:
        return np.sort(rank_of_orig[order_path[lo:hi]])

    bad = []
    for i in rec_idx:
        _, _, anchor, (l, r) = rows[i]
        lo = int(np.searchsorted(sp, anchor, side="left"))
        hi = int(np.searchsorted(sp, anchor + "\x7f", side="left"))
        g = ranks_of_range(lo, hi)
        if len(g) != r - l + 1 or not np.array_equal(g, np.arange(l, r + 1)):
            bad.append(i)
    print(f"recursive range check: {len(rec_idx) - len(bad)}/{len(rec_idx)} exact")
    assert not bad, bad[:5]

    bad = []
    for i in non_idx:
        _, _, anchor, (l, r) = rows[i]
        lo = int(np.searchsorted(sp, anchor, side="left"))
        hi = int(np.searchsorted(sp, anchor, side="right"))
        g = ranks_of_range(lo, hi)
        if len(g) != r - l + 1 or not np.array_equal(g, np.arange(l, r + 1)):
            bad.append(i)
    print(f"nonrecursive range check: {len(non_idx) - len(bad)}/{len(non_idx)} exact")
    assert not bad, bad[:5]

    # ---- data.bin sample check against original fvecs ----
    orig = io.read_fvecs(R / "data/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs")
    db = np.memmap(E / "data.bin", dtype=np.float32, mode="r", offset=8, shape=(n, 1024))
    rng = np.random.default_rng(0)
    sample = rng.choice(n, size=100, replace=False)
    mism = sum(
        1 for rk in sample
        if not np.array_equal(np.asarray(db[int(rk)]),
                              np.asarray(orig[int(order_rows[int(rk)])]))
    )
    print(f"data.bin sample check: {100 - mism}/100 exact")
    assert mism == 0

    # ---- GT spot check: exact fp32 IP top-10 (overlap >= 9, ties allowed) ----
    picks = [rec_idx[0], rec_idx[100], rec_idx[-1]] + non_idx[:2]
    for i in picks:
        qid, _, _, (l, r) = rows[i]
        sc = np.asarray(db[l:r + 1], dtype=np.float32) @ qv[qid].astype(np.float32)
        if r - l + 1 >= K:
            top = set((np.argpartition(-sc, K - 1)[:K] + l).tolist())
        else:
            top = set((np.arange(r - l + 1) + l).tolist())
        want_set = {int(x) for x in gt_rows[i] if x >= 0}
        assert len(top & want_set) >= min(K, len(want_set)) - 1, (
            i, qid, r - l + 1, len(top & want_set))
    print("GT spot check: 5/5 (>=9/10 overlap)")

    # ---- publish iRangeGraph per-depth inputs ----
    write_pairs(E / "ranges" / "rec" / "17.bin", [rows[i][3] for i in rec_idx])
    write_pairs(E / "ranges" / "nonrec" / "0.bin", [rows[i][3] for i in non_idx])
    write_gt(E / "gt" / "rec" / "17.bin", [gt_rows[i] for i in rec_idx])
    write_gt(E / "gt" / "nonrec" / "0.bin", [gt_rows[i] for i in non_idx])
    write_query_bin(E / "query" / "rec.bin", qv[[rows[i][0] for i in rec_idx]])
    write_query_bin(E / "query" / "nonrec.bin", qv[[rows[i][0] for i in non_idx]])
    print("wrote iRangeGraph rec/nonrec inputs")

    # ---- publish R-NSG inputs ----
    OUT_RNSG.mkdir(parents=True, exist_ok=True)
    write_fvecs(OUT_RNSG / "query_rec.fvecs", qv[[rows[i][0] for i in rec_idx]])
    write_fvecs(OUT_RNSG / "query_nonrec.fvecs", qv[[rows[i][0] for i in non_idx]])
    for name, idx in (("rec", rec_idx), ("nonrec", non_idx)):
        rr = [rows[i][3] for i in idx]
        json.dump([int(x) for p in rr for x in p],
                  open(OUT_RNSG / f"qrange_{name}.json", "w"))
        # 提示：R-NSG 以 --qps-only 跑，recall 由 exp2_rnsg_post.py 用二进制 GT 重算；
        # 这里的 -1 填充仅供长度校验。
        json.dump([int(x) for i in idx for x in gt_rows[i]],
                  open(OUT_RNSG / f"gt_{name}.json", "w"))
    json.dump(list(range(n)), open(OUT_RNSG / "labels.json", "w"))
    print("wrote R-NSG json inputs")

    fv = OUT_RNSG / "data.fvecs"
    expect = n * (4 + 1024 * 4)
    if not fv.exists() or fv.stat().st_size != expect:
        with open(fv, "wb") as f:
            hdr = np.frombuffer(struct.pack("i", 1024), dtype=np.uint8)
            for lo in range(0, n, 65536):
                blk = np.ascontiguousarray(db[lo:lo + 65536], dtype=np.float32)
                m = blk.shape[0]
                buf = np.empty((m, 4100), dtype=np.uint8)
                buf[:, :4] = hdr
                buf[:, 4:] = blk.view(np.uint8).reshape(m, -1)
                f.write(buf.tobytes())
        assert np.frombuffer(open(fv, "rb").read(4), dtype=np.int32)[0] == 1024
        print("wrote data.fvecs")


if __name__ == "__main__":
    main()
