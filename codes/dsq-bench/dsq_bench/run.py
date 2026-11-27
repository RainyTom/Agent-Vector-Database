"""DSQ benchmark runner: vector + target directory -> recursive/non-recursive top-k.

Three directory representations share identical components:
- identical ingestion data (corpus .fvecs, paths, query .fvecs),
- identical brute-force ANN scorer (OpenViking's only native executor),
- identical query protocol and metrics.

Workloads:
  wiki   : 456 queries; anchors derived from GT LCA (derived) and from the
           paper Fig.10 depth mix 1/2/4/9 = 83/39/72/114 (paper-depths),
           recursive/non-recursive 50/50, seed 20261127.
  arxiv  : 1000 real category constraints (recursive) + 1000 time constraints
           (recursive) + non-recursive variants on the same anchors.
"""
from __future__ import annotations

import argparse
import csv
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from pyroaring import BitMap

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import importlib

from common import io
from common.scoring import BruteForceScorer


def _resolver_cls(name: str):
    mod = {
        "ov": ("OV-Baseline", "OVDirIndexResolver"),
        "pe-online": ("PE-Online", "PEOnlineResolver"),
        "pe-offline": ("PE-Offline", "PEOfflineResolver"),
        "pe-offline-paper": ("PE-Offline", "PEOfflinePaperResolver"),
    }[name]
    return getattr(importlib.import_module(mod[0] + ".resolver"), mod[1])

ROOT = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
DATA = ROOT / "data"
OUT = ROOT / "experiments"


def build_trie_depths(entries: list[tuple[str, str]]) -> dict[str, int]:
    """path -> depth (segment count), for workload sampling."""
    depths: dict[str, int] = {}
    for _, path in entries:
        segs = [s for s in path.strip("/").split("/") if s]
        key = path if path.endswith("/") else path + "/"
        depths.setdefault(key, len(segs))
    return depths


def wiki_workloads(paths: np.ndarray, gt: dict[int, list[int]], seed: int = 20261127):
    """Two WIKI workloads: derived (GT LCA) and paper-depths (Fig.10 mix)."""
    wl = {"derived": [], "paper-depths": []}
    for qid in sorted(gt):
        docs = gt[qid]
        anchor = io.lca_dir([paths[d] for d in docs])
        wl["derived"].append((qid, anchor, -1))
        wl["derived"].append((qid, anchor, 0))
    # paper Fig.10: depth 1/2/4/9 with counts 83/39/72/114
    depth_of = build_trie_depths([(i, p) for i, p in enumerate(paths)])
    by_depth: dict[int, list[str]] = defaultdict(list)
    for path, d in depth_of.items():
        by_depth.setdefault(d, []).append(path)
    rng = random.Random(seed)
    counts = {1: 83, 2: 39, 4: 72, 9: 114}
    qid = 0
    for d, cnt in counts.items():
        pool = by_depth.get(d, [])
        if not pool:
            continue
        picks = [pool[rng.randrange(len(pool))] for _ in range(cnt)]
        for a in picks:
            mode = -1 if qid % 2 == 0 else 0
            wl["paper-depths"].append((qid, a, mode))
            qid += 1
    return wl


def arxiv_workloads(subj: np.ndarray, timep: np.ndarray, constraints_cat, constraints_time):
    wl = {"cat-recursive": [], "cat-non-recursive": [], "time-recursive": [], "time-non-recursive": []}
    for c in constraints_cat:
        qid = c["query_id"]
        if "category" not in c["constraints"]:
            continue
        a = io.normalize_path(c["constraints"]["category"])
        wl["cat-recursive"].append((qid, a, -1))
        wl["cat-non-recursive"].append((qid, a, 0))
    for c in constraints_time:
        qid = c["query_id"]
        if "time" not in c["constraints"]:
            continue
        a = io.normalize_path(c["constraints"]["time"])
        wl["time-recursive"].append((qid, a, -1))
        wl["time-non-recursive"].append((qid, a, 0))
    return wl


def run(args):
    t0 = time.perf_counter()
    vec_corpus = DATA / ("ARXIV-Dir" if args.dataset == "arxiv" else "WIKI-Dir") / (
        "arxiv_corpus_vectors.fvecs" if args.dataset == "arxiv"
        else "dbpedia_dir_2m_corpus_vectors.fvecs"
    )
    has_vectors = vec_corpus.exists() and vec_corpus.stat().st_size > 100 * 1024 * 1024
    scorer = None
    if has_vectors and args.vectors:
        scorer = BruteForceScorer(vec_corpus, normalize=args.cosine)

    if args.dataset == "arxiv":
        subj, timep = io.load_arxiv_meta(DATA / "ARXIV-Dir/arxiv_corpus_metadata.json")
        cat_c = (DATA / "ARXIV-Dir/arxiv_category_query_constraint.json").read_bytes()
        t_c = (DATA / "ARXIV-Dir/arxiv_query_constraint.json").read_bytes()
        import orjson
        wl = arxiv_workloads(subj, timep, orjson.loads(cat_c), orjson.loads(t_c))
        qvecs = io.read_query_fvecs(DATA / "ARXIV-Dir/arxiv_query_vectors.fvecs")
        gt_maps = {
            "cat-recursive": {int(i): ids.tolist() for i, ids in enumerate(io.load_arxiv_gt(DATA / "ARXIV-Dir/arxiv_category_ground_truth.txt"))},
            "time-recursive": {int(i): ids.tolist() for i, ids in enumerate(io.load_arxiv_gt(DATA / "ARXIV-Dir/arxiv_ground_truth.txt"))},
        }
        entry_ns: dict[str, list[tuple[str, str]]] = {
            "subject": [(i, p) for i, cats in enumerate(subj) for p in cats],
            "time": [(i, str(timep[i])) for i in range(len(timep))],
        }
        ns_of_mode = {"cat-recursive": "subject", "cat-non-recursive": "subject",
                      "time-recursive": "time", "time-non-recursive": "time"}
    else:
        paths = io.load_wiki_paths(DATA / "WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
        gt = io.load_wiki_gt(DATA / "WIKI-Dir/dbpedia_dir_2m_groundtruth.tsv")
        wl = wiki_workloads(paths, gt)
        qpath = Path(args.query_vectors) if args.query_vectors else DATA / "WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"
        qvecs = io.read_query_fvecs(qpath)
        entries = [(i, str(p)) for i, p in enumerate(paths)]
        entry_ns = {"uri": entries}
        ns_of_mode = {m: "uri" for m in wl}
        gt_maps = {}
    print(f"load+workload: {time.perf_counter()-t0:.1f}s  vectors={has_vectors}", flush=True)

    designs = args.designs.split(",")
    rows = []
    set_equal = True
    for mode, queries in wl.items():
        if args.modes != "all" and args.modes not in mode and (args.modes == "recursive" and mode.split("-")[-1] != "recursive"):
            pass
        ns = ns_of_mode[mode]
        for dname in designs:
            t0b = time.perf_counter()
            resolver = _resolver_cls(dname)()
            resolver.build(entry_ns[ns])
            t_build = time.perf_counter() - t0b
            print(f"built {dname} [{mode}/{ns}] in {t_build:.1f}s", flush=True)
            gt_map = gt_maps.get(mode)
            gt_missing = 0
            gt_checked = 0
            for qid, anchor, depth in queries:
                if depth == 0 and not anchor.endswith("/"):
                    anchor = anchor + "/"
                tq = qvecs[qid] if qid < len(qvecs) else qvecs[0]
                t1 = time.perf_counter()
                bm = resolver.resolve(anchor, depth)
                t_res = (time.perf_counter() - t1) * 1e6
                cands = np.fromiter(bm, dtype=np.int64, count=len(bm)) if len(bm) else np.zeros(0, np.int64)
                if args.vectors and scorer is not None:
                    t2 = time.perf_counter()
                    top, _ = scorer.topk(tq, cands, args.k) if len(cands) else (np.zeros(0, np.int64), None)
                    t_search = (time.perf_counter() - t2) * 1e6
                else:
                    top, t_search = cands[: args.k], 0.0
                rows.append({
                    "dataset": args.dataset, "mode": mode, "design": dname,
                    "query_id": qid, "anchor": anchor, "depth": depth,
                    "n_candidates": len(cands), "t_build_s": round(t_build, 4),
                    "t_resolve_us": round(t_res, 2), "t_search_us": round(t_search, 2),
                    "topk": " ".join(map(str, top)),
                })
                if gt_map is not None and depth != 0:
                    gt = gt_map.get(qid)
                    if gt:
                        gt_checked += 1
                        bm_ids = set(bm)
                        if any(g not in bm_ids for g in gt):
                            gt_missing += 1
            if gt_map is not None and gt_checked:
                print(f"GT coverage [{mode}/{dname}]: {gt_checked-gt_missing}/{gt_checked} queries fully in scope", flush=True)
            # cross-design equality check on this mode
        if args.check_sets:
            per_q: dict[tuple, list[np.ndarray]] = defaultdict(list)
            for r in rows:
                if r["mode"] == mode:
                    per_q[(r["query_id"], r["depth"])].append(r["n_candidates"])
            for key, vals in per_q.items():
                if len(set(vals)) > 1:
                    set_equal = False
                    print(f"MISMATCH candidates {mode} {key}: {vals}", flush=True)
    OUT.mkdir(exist_ok=True)
    out_csv = OUT / f"dsq_{args.dataset}_{'vec' if args.vectors else 'resolve'}.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"set_equal={set_equal} rows={len(rows)} -> {out_csv}", flush=True)
    agg: dict[tuple, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        a = agg[(r["dataset"], r["mode"], r["design"])]
        a["t_resolve_us"].append(float(r["t_resolve_us"]))
        a["t_search_us"].append(float(r["t_search_us"]))
        a["n_candidates"].append(int(r["n_candidates"]))
    sum_csv = OUT / f"dsq_{args.dataset}_summary.csv"
    with open(sum_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dataset", "mode", "design", "n_queries", "cand_mean",
                    "res_mean_us", "res_p50", "res_p99", "res_max",
                    "search_mean_us", "search_p99", "search_max"])
        for (ds, mode, design), a in sorted(agg.items()):
            r1, r2, c = sorted(a["t_resolve_us"]), sorted(a["t_search_us"]), a["n_candidates"]
            w.writerow([ds, mode, design, len(c), round(sum(c) / len(c), 1),
                        round(sum(r1) / len(r1), 2), round(r1[len(r1) // 2], 2),
                        round(r1[int(len(r1) * .99)], 2), round(r1[-1], 2),
                        round(sum(r2) / len(r2), 2), round(r2[int(len(r2) * .99)], 2), round(r2[-1], 2)])
    print(f"summary -> {sum_csv}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["wiki", "arxiv"], required=True)
    ap.add_argument("--designs", default="ov,pe-online,pe-offline,pe-offline-paper")
    ap.add_argument("--modes", default="all")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--vectors", action="store_true")
    ap.add_argument("--cosine", action="store_true")
    ap.add_argument("--query-vectors", default="")
    ap.add_argument("--check-sets", action="store_true", default=True)
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
