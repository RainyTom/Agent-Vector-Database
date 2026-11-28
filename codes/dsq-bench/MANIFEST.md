# 迁移包 MANIFEST（2026-11-28）

打包命令（在仓库根目录）：
`tar cf ../agent-memory-system-with-vector-dataset.tar code data/ARXIV-Dir data/WIKI-Dir doc paper scripts exp2 MANIFEST.md`

## 内容

| 路径 | 大小 | 说明 |
|---|---|---|
| `code/source_openviking/` | — | TrieHI 论文宿主引擎快照（trie+精确路径 posting；仅 BruteForce 执行器） |
| `code/iRangeGraph/` | — | 已打 MinGW 兼容与计时拆分补丁（其自身 git `b031319`），`build/tests/*.exe` 已编译 |
| `code/R-NSG/` | — | 原始 C++（Windows 构建被 faiss→BLAS 阻塞；服务器 Linux 可 `xmake f -m release && xmake -r rnsg-new`） |
| `code/{common,OV-Baseline,PE-Online,PE-Offline,dsq_bench,rnsg-py}` | — | 我们的 DSQ 对比实现与 RNSG Python 移植 |
| `code/pyproject.toml` | — | uv 环境（numpy/pyroaring/orjson/pymupdf/faiss/sentence-transformers） |
| `data/ARXIV-Dir/` | ~13 GB | 语料向量 fvecs + metadata + 查询/GT（单绑定取 categories[0]） |
| `data/WIKI-Dir/` | ~9.5 GB | 语料向量 fvecs + paths + query + GT |
| `exp2/irangegraph/{query.bin,ranges/17.bin,gt/17.bin,meta.json}` | ~2 MB | DFS 序适配产物；**`data.bin` 不入包**——服务器上由 `scripts/exp2_build_bins.py` 从 WIKI fvecs 重新生成（数分钟） |
| `doc/` `paper/` `scripts/` | — | 分析文档、论文（含 TrieHI arXiv:2606.16903，**ICDE 2027 接收**）、翻译与实验脚本 |

## 服务器上的复现顺序

1. `cd code && uv sync`（或 pip 安装 pyproject 依赖）
2. `python scripts/exp2_build_bins.py` —— 生成 exp2/irangegraph/data.bin（按 DFS 序重排语料）
3. `cd code/iRangeGraph/build && cmake .. && make && tests/buildindex … && tests/search …`（Linux 下无需 MinGW 补丁分支）
4. `python scripts/exp2_rnsg_build.py` → `python scripts/exp2_rnsg_eval.py 200`
5. `python scripts/exp2_triehi_arm.py`
6. `python scripts/exp2_summary.py`

## 未入包

- `data/SIFT1B`、`data/SIFT1M`、`data/sift10m`（本轮实验未使用）
- `exp2/irangegraph/data.bin`（7.95GB，可由步骤 2 重新生成）
- `exp2/irangegraph/index.bin`（0 字节，构建中止产物，已删）
