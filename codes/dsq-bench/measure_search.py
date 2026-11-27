"""Measure ANN search cost once per query (candidate sets are identical across designs).

Reads experiments/dsq_{dataset}_resolve.csv (four designs, identical candidate
counts — verified), dedupes queries, resolves candidates with PE-OFFLINE (fastest
build; same exact set), and times the shared brute-force scorer. Output joins with
the resolve CSV to give per-design end-to-end = resolve + search.
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / "code"))
from common import io
from common.scoring import BruteForceScorer
import importlib

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
D = R / "data"


def resolver_cls(name: str):
    m = {"ov": ("OV-Baseline", "OVDirIndexResolver"), "pe-online": ("PE-Online", "PEOnlineResolver"),
         "pe-offline": ("PE-Offline", "PEOfflineResolver"), "pe-offline-paper": ("PE-Offline", "PEOfflinePaperResolver")}[name]
    return getattr(importlib.import_module(m[0] + ".resolver"), m[1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["wiki", "arxiv"], required=True)
    ap.add_argument("--query-vectors", default="")
    ap.add_argument("--cosine", action="store_true")
    ap.add_argument("--k", type=int, default=10)
    args = ap.parse_args()

    rows = list(csv.DictReader(open(R / f"experiments/dsq_{args.dataset}_resolve.csv", encoding="utf-8")))
    seen: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in rows:
        key = (r["mode"], r["query_id"], r["depth"], r["anchor"])
        if key not in seen:
            seen[key] = {"mode": r["mode"], "query_id": int(r["query_id"]),
                         "depth": int(r["depth"]), "anchor": r["anchor"]}
    print(f"unique queries: {len(seen)}")

    cp = D / ("ARXIV-Dir" if args.dataset == "arxiv" else "WIKI-Dir") / (
        "arxiv_corpus_vectors.fvecs" if args.dataset == "arxiv" else "dbpedia_dir_2m_corpus_vectors.fvecs")
    scorer = BruteForceScorer(cp, normalize=args.cosine)
    print("scorer ready", flush=True)

    if args.dataset == "arxiv":
        subj, timep = io.load_arxiv_meta(D / "ARXIV-Dir/arxiv_corpus_metadata.json")
        ns = {"subject": [(i, p) for i, cats in enumerate(subj) for p in cats],
              "time": [(i, str(timep[i])) for i in range(len(timep))]}
        mode_ns = {"cat": "subject", "time": "time"}
        qv = io.read_query_fvecs(D / "ARXIV-Dir/arxiv_query_vectors.fvecs" if not args.query_vectors else Path(args.query_vectors))
    else:
        paths = io.load_wiki_paths(D / "WIKI-Dir/dbpedia_dir_2m_corpus_paths.json")
        ns = {"uri": [(i, str(p)) for i, p in enumerate(paths)]}
        mode_ns = {m: "uri" for m in ("derived", "paper-depths")}
        qpath = Path(args.query_vectors) if args.query_vectors else D / "WIKI-Dir/dbpedia_dir_2m_query_vectors.fvecs"
        qv = io.read_query_fvecs(qpath)

    res = resolver_cls("pe-offline")()
    out_rows = []
    cur_ns = None
    for key, q in seen.items():
        m = q["mode"]
        nskey = "uri" if args.dataset == "wiki" else ("subject" if m.startswith("cat") else "time")
        if nskey != cur_ns:
            res = resolver_cls("pe-offline")()
            t0 = time.perf_counter()
            res.build(ns[nskey])
            print(f"built [{nskey}] in {time.perf_counter()-t0:.1f}s", flush=True)
            cur_ns = nskey
        anchor = q["anchor"] if q["anchor"].endswith("/") else q["anchor"] + "/"
        bm = res.resolve(anchor, q["depth"])
        cand = np.frombuffer(bm.to_array(), dtype=np.uint32).astype(np.int64) if len(bm) else np.zeros(0, np.int64)
        tq = qv[q["query_id"]] if q["query_id"] < len(qv) else qv[0]
        t1 = time.perf_counter()
        if len(cand):
            scorer.topk(tq, cand, args.k)
        dt = (time.perf_counter() - t1) * 1e6
        out_rows.append({**q, "n_candidates": int(len(cand)), "t_search_us": round(dt, 2)})

    out = R / f"experiments/dsq_{args.dataset}_search.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    print(f"wrote {out} ({len(out_rows)} rows)")


if __name__ == "__main__":
    main()
