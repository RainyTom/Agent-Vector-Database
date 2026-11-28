#!/usr/bin/env python
"""Render DSQ experiment figures (TrieHI Table-IV style) as SVG.

Source of truth: ../results/dsq_{wiki,arxiv}_e2e.csv (per mode/depth/design) and
../results/dsq_{wiki,arxiv}_search.csv (shared ANN search time).
Outputs fig-dsq-resolve.svg and fig-dsq-e2e.svg to this dir, doc/figures/, and
the vault attachments dir.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE.parent / "results"
REPO_DOC = HERE.parents[3] / "doc" / "figures"
VAULT = Path(r"C:/Users/24809/PersonalWorkspace/PersonalDocuments/attachments")

plt.rcParams.update({
    "font.size": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7,
    "legend.fontsize": 7, "svg.fonttype": "path",
    "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 200,
})

DESIGNS = [("ov", "OV code (trie, exact postings)", ""),
           ("pe-online", "PE-ONLINE", "///"),
           ("pe-offline-paper", "TRIEHI (paper diff-set)", "..."),
           ("pe-offline", "TRIEHI-Local (fix)", "xx")]
COLORS = {"ov": "#bdbdbd", "pe-online": "#8da0cb", "pe-offline-paper": "#2b5d8a", "pe-offline": "#c49a6c"}
SCEN = [
    ("wiki", "derived", "-1", "WIKI rec"),
    ("wiki", "derived", "0", "WIKI non-rec"),
    ("arxiv", "cat-recursive", "-1", "ARXIV cat rec"),
    ("arxiv", "cat-non-recursive", "0", "ARXIV cat non-rec"),
    ("arxiv", "time-recursive", "-1", "ARXIV time rec"),
    ("arxiv", "time-non-recursive", "0", "ARXIV time non-rec"),
]


def load():
    data = {}
    for ds in ("wiki", "arxiv"):
        rows = list(csv.DictReader(open(RES / f"dsq_{ds}_e2e.csv", encoding="utf-8")))
        for dskey, mode, depth, label in SCEN:
            if dskey != ds:
                continue
            by = defaultdict(dict)
            for r in rows:
                if r["mode"] == mode and r["depth"] == depth:
                    by[r["design"]] = {
                        "res": float(r["res_mean_us"]),
                        "res_p99": float(r["res_p99"]),
                        "search": float(r["search_mean_ms"]) * 1000,
                        "e2e": float(r["e2e_mean_ms"]) * 1000,
                        "cand": float(r["cand_mean"]),
                    }
            data[label] = by
    return data


def bars(ax, metric, title, ylabel, data, legend=False):
    x = np.arange(len(data))
    w = 0.20
    for i, (d, lab, hatch) in enumerate(DESIGNS):
        v = [data[s][d][metric] for s in data]
        ax.bar(x + (i - 1.5) * w, v, w, label=lab, color=COLORS[d], hatch=hatch,
               edgecolor="black", linewidth=0.4)
    ax.set_yscale("log")
    ax.set_xticks(x)
    ax.set_xticklabels(list(data), rotation=18, ha="right")
    ax.set_ylabel(ylabel)
    ax.set_title(title, fontsize=8, pad=4)
    ax.grid(axis="y", which="major", color="0.85", linewidth=0.5)
    ax.set_axisbelow(True)
    if legend:
        ax.legend(loc="lower left", frameon=False, ncol=3, fontsize=6)


def save(fig, name):
    for d in (HERE, REPO_DOC, VAULT):
        d.mkdir(parents=True, exist_ok=True)
        fig.savefig(d / name, bbox_inches="tight")
        fig.savefig(d / name.replace(".svg", ".png"), bbox_inches="tight")


def main():
    data = load()

    fig, axes = plt.subplots(1, 2, figsize=(7.16, 2.6), sharey=True)
    bars(axes[0], "res", "(a) mean", "Directory resolution (µs, log)", data)
    bars(axes[1], "res_p99", "(b) p99", "", data)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, frameon=False,
               bbox_to_anchor=(0.5, 1.02))
    fig.tight_layout(pad=0.4, rect=(0, 0, 1, 0.93))
    save(fig, "fig-dsq-resolve.svg")
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(7.16, 2.6))
    bars(axes[0], "e2e", "(a) end-to-end mean", "Latency (µs, log)", data)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, frameon=False,
               bbox_to_anchor=(0.5, 1.02))
    x = np.arange(len(data))
    search = [data[s]["pe-offline"]["search"] for s in data]
    axes[1].bar(x, search, 0.55, color="#c49a6c", hatch="xx", edgecolor="black", linewidth=0.4)
    axes[1].set_yscale("log")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(list(data), rotation=18, ha="right")
    axes[1].set_title("(b) ANN search (design-independent)", fontsize=8, pad=4)
    axes[1].set_ylabel("Latency (µs, log)")
    axes[1].grid(axis="y", which="major", color="0.85", linewidth=0.5)
    axes[1].set_axisbelow(True)
    fig.tight_layout(pad=0.4, rect=(0, 0, 1, 0.93))
    save(fig, "fig-dsq-e2e.svg")
    print("wrote figures")


if __name__ == "__main__":
    main()
