#!/usr/bin/env python3
"""Translate paper PDFs to Simplified Chinese and render -cn.pdf copies.

Pipeline per PDF:
  1. extract text blocks (PyMuPDF, two-column aware) or PaperDuet DB units
  2. translate chunks via a llama.cpp /v1/chat/completions server
  3. write <slug>-cn.md to 11-papers-pdf/.build/<domain>/
  4. pandoc (xelatex + CJK font) -> 11-papers-pdf/<domain>/<slug>-cn.pdf

Usage:
  python scripts/translate_paper.py <domain> <pdf> [--server URL] [--db SQLITE --doc-id ID]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz  # PyMuPDF

SERVER = "http://127.0.0.1:18080"
SYSTEM = (
    "你是专业的学术论文翻译。把英文逐段翻译成简体中文："
    "技术术语保留英文原形或用通行译名（HNSW、ANN、PQ、IVF、recall、QPS 等）；"
    "数字、公式、引用编号、图表编号保持原样；只输出译文正文，不要任何英文说明或解释。"
)

CJK = re.compile(r"[\u4e00-\u9fff]")
META_EN = re.compile(
    r"^(Please|Note|Translation|The translation|Ensure|Here is|Below is|I have|This translation)",
    re.I,
)


def call_server(url: str, text: str) -> str:
    body = json.dumps(
        {
            "model": "Index-Translate-2B.Q8_0",
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": text},
            ],
            "temperature": 0.1,
            "max_tokens": 2048,
        }
    ).encode()
    req = urllib.request.Request(
        url + "/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.load(r)
    return out["choices"][0]["message"]["content"]


def sanitize(cn: str) -> list[str]:
    lines = []
    for line in cn.splitlines():
        s = line.strip()
        if not s:
            lines.append("")
            continue
        if META_EN.match(s) and not CJK.search(s):
            continue  # model meta-commentary
        if not CJK.search(s) and len(s) > 200 and s.count(" ") > 25:
            continue  # long pure-English spill-over
        lines.append(line)
    out: list[str] = []
    for line in lines:
        if line == "" and (not out or out[-1] == ""):
            continue
        out.append(line)
    return out


def extract_fitz(pdf: Path) -> list[tuple[str, bool]]:
    doc = fitz.open(pdf)
    blocks_out: list[tuple[float, int, str, bool]] = []
    sizes: list[float] = []
    raw: list[tuple[int, float, float, str, bool]] = []
    for pno, page in enumerate(doc):
        w = page.rect.width
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            spans = [s for l in b["lines"] for s in l["spans"]]
            if not spans:
                continue
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            size = max(s["size"] for s in spans)
            x0, y0, x1, y1 = b["bbox"]
            col = 0 if (x0 + x1) / 2 <= w * 0.55 else 1
            if y1 > page.rect.height * 0.94 and len(text) < 6 and text.isdigit():
                continue  # page number
            raw.append((pno, col, y0, text, size))
            sizes.append(size)
    if not raw:
        return []
    body = sorted(sizes)[len(sizes) // 2]
    for pno, col, y0, text, size in sorted(raw, key=lambda t: (t[0], t[1], t[2])):
        heading = size >= body * 1.18 and len(text) < 120
        text = re.sub(r"-\n", "", text)
        blocks_out.append((text, heading))
    # merge adjacent non-heading blocks
    merged: list[tuple[str, bool]] = []
    buf: list[str] = []
    for text, heading in blocks_out:
        if heading:
            if buf:
                merged.append((" ".join(buf), False))
                buf = []
            merged.append((text, True))
        else:
            buf.append(text)
            if sum(len(t) for t in buf) > 1200:
                merged.append((" ".join(buf), False))
                buf = []
    if buf:
        merged.append((" ".join(buf), False))
    return merged


def extract_paperduet(db: Path, doc_id: str) -> list[tuple[str, bool]]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select unit_id, kind, blocks_json, source_text from units where doc_id=?",
        (doc_id,),
    ).fetchall()
    tr = {
        r["unit_id"]: "".join(
            s.get("text", "") for s in json.loads(r["sentences_json"] or "[]")
        )
        for r in con.execute(
            "select unit_id, sentences_json from translations where doc_id=?", (doc_id,)
        )
    }
    items = []
    for r in rows:
        blocks = json.loads(r["blocks_json"] or "[]")
        page = blocks[0]["page"] if blocks else 0
        y0 = blocks[0]["rect"]["y0"] if blocks else 0
        items.append((page, y0, r["unit_id"], r["kind"], r["source_text"] or ""))
    items.sort()
    out: list[tuple[str, bool]] = []
    for _, _, uid, kind, src in items:
        text = tr.get(uid) or src
        text = text.strip()
        if not text:
            continue
        if kind in ("title", "heading", "section-title", "section_heading"):
            out.append((text, True))
        elif kind in ("page-header", "page-header-f", "footer", "page-footer", "footnote"):
            continue
        else:
            out.append((text, False))
    return out


def translate(blocks: list[tuple[str, bool]], server: str) -> str:
    units: list[tuple[str, str]] = []  # (marker, text)
    for text, heading in blocks:
        units.append(("## " if heading else "", text))
    jobs: list[tuple[int, str]] = []
    cur: list[str] = []
    cur_len = 0
    for i, (marker, text) in enumerate(units):
        piece = marker + text
        if cur_len + len(piece) > 1600 and cur:
            jobs.append((i - len(cur), "\n\n".join(cur)))
            cur, cur_len = [], 0
        cur.append(piece)
        cur_len += len(piece)
    if cur:
        jobs.append((len(units) - len(cur), "\n\n".join(cur)))
    results: dict[int, list[str]] = {}
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(call_server, server, t): idx for idx, t in jobs}
        for fut, idx in futs.items():
            pass
        for fut in futs:
            idx = futs[fut]
            results[idx] = sanitize(fut.result())
    parts: list[str] = []
    for idx in sorted(results):
        parts.extend(results[idx])
    md = "\n\n".join(p for p in parts if p.strip())
    return re.sub(r"\n{3,}", "\n\n", md)


def to_pdf(md: Path, out: Path) -> None:
    subprocess.run(
        [
            "pandoc", str(md), "-o", str(out),
            "--pdf-engine=xelatex",
            "-V", "CJKmainfont=Microsoft YaHei",
            "-V", "mainfont=Calibri",
            "-V", "geometry:margin=2.2cm",
            "-V", "fontsize=10pt",
            "-V", "colorlinks",
        ],
        check=True,
        cwd=str(md.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("domain")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--title")
    ap.add_argument("--server", default=SERVER)
    ap.add_argument("--db", type=Path)
    ap.add_argument("--doc-id")
    args = ap.parse_args()

    pdf = args.pdf
    slug = pdf.stem
    root = pdf.parent.parent  # 11-papers-pdf/
    build = Path(tempfile.gettempdir()) / "papers-cn" / args.domain
    build.mkdir(parents=True, exist_ok=True)
    cn_md = build / f"{slug}-cn.md"
    cn_pdf = pdf.parent / f"{slug}-cn.pdf"

    if args.db and args.doc_id:
        blocks = extract_paperduet(args.db, args.doc_id)
    else:
        blocks = extract_fitz(pdf)
    if not blocks:
        print(f"no text extracted: {pdf}")
        return 1

    title = args.title or slug
    if args.db and args.doc_id:
        md = "\n\n".join(t for t, _ in blocks)
    else:
        md = translate(blocks, args.server)
    md = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", md)
    md = md.replace("\\n", " ")  # literal backslash-n breaks pandoc's TeX escape
    cn_md.write_text(
        f"# {title}（中文译本）\n\n> 由 Index-Translate-2B 自动翻译；公式/表格可能失真，以原文为准。\n\n{md}\n",
        encoding="utf-8",
    )
    to_pdf(cn_md, cn_pdf)
    print(f"done: {cn_pdf}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
