# dsq-bench — DSQ 实验：OpenViking 基线 vs PE-ONLINE vs PE-OFFLINE

数据集：`ScholarWorkspace/agent-memory-system-with-vector-database/data/{WIKI-Dir,ARXIV-Dir}`
（TrieHI 论文 arXiv:2606.16903 的发布数据集）。运行环境：`uv sync`（code/pyproject.toml），
GPU 用系统 Python 的 CUDA torch。

## 设计与公平性

| 目录表示 | 实现 | 论文对应 |
|---|---|---|
| `ov`（OV-Baseline） | 精确路径 posting + trie DFS + 位图并集，镜像 `source_openviking/src/index/detail/scalar/bitmap_holder/dir_index.{h,cpp}` 与 `bitmap_field_group.h:131-168` | OpenViking 仓库实际版本（trie 形状的 PE-ONLINE） |
| `pe-online` | 仅直接父 posting（路径字符串键）+ 排序键前缀区间枚举 | §III-A |
| `pe-offline` | 每个祖先物化 Inc；递归一次读；非递归读 Local(v) | §III-B（修正版，见下） |
| `pe-offline-paper` | 非递归用论文的差集 `Inc(v) − ⋃Inc(child)` | §III-B 原文 |

共享组件（保证公平）：
- 语料/查询一律读发布方 `.fvecs`（`common/io.py: read_fvecs`），绕过 embedding；
- ANN 统一为**候选集精确 IP 暴力打分**（`common/scoring.py`）——OpenViking 本仓的原生
  执行器就是 BruteForceIndex（`src/index/detail/vector/common/bruteforce.h`），论文的
  PG/IVF 在本仓不存在；
- 路径规范化与 OpenViking 一致（前缀 `/`）；
- 每个 query 四种设计逐一比较候选集（`--check-sets`）。

## 已知数据问题（2026-11-27）

1. `*_corpus_vectors.fvecs`（7.96GB/11.3GB）被 Google Drive 配额锁死；
   `scripts/retry_drive_vectors.sh` 每 30 分钟重试。WIKI 语料已用 bge-m3 重算
   （`embed_wiki.py`，title+text，fp16，1024d，归一化）；ARXIV 元数据无文本，不可重算。
2. 发布方 `dbpedia_dir_2m_query_vectors.fvecs` 与 456 条 query 文本在 bge-m3 /
   mxbai-embed-large-v1 / e5-large-v2 下 cos≈0——向量空间无法归因。协议改为：
   **发布 query 向量（官方负载）+ 自算 in-scope 暴力 GT**；ANN 为精确打分时
   recall@k≡1，比较维度是 scope 解析延迟、候选规模、端到端延迟。
3. WIKI query 无目录约束（metadata 空）→ 两个 workload：
   `derived`（GT-LCA 锚点）、`paper-depths`（Fig.10 深度 1/2/4/9 = 83/39/72/114，
   递归/非递归各半，seed 20261127）。
4. ARXIV 多类别多绑定（5.9M 对）：GT 校验通过的前提是全类别绑定；
   单绑定（OpenViking benchmark 的 `categories[0]`）只覆盖 358/1000。

## 关键发现

**PE-OFFLINE 的非递归差集在 multi-membership 下不正确**：条目同时绑定 v 与 v 的
后代时，`Inc(v) − ⋃Inc(child)` 会把它从 v 的直接绑定里减掉。ARXIV 实测 76/1000
查询受损（少 1.2 万–147 万候选，最坏归零）；正确实现必须保留 Local(v) posting。
该结论直接支撑「多归属文件系统需要 scope 索引重新设计」的论文主张。

## 运行

```bash
cd code
.venv/Scripts/python.exe dsq_bench/run.py --dataset arxiv --modes all            # 解析实验
.venv/Scripts/python.exe dsq_bench/run.py --dataset wiki  --modes all --vectors   # 向量实验
```

输出：`experiments/dsq_{wiki,arxiv}_{resolve,vec}.csv`。
