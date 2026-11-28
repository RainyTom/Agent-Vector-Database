# 实验设计：TrieHI vs iRangeGraph vs RNSG（单归属，Recall@10 / 效率 / 内存）

> 状态：设计与适配阶段（2026-11-28）。适配层代码：`scripts/exp2_build_bins.py`（准备 iRangeGraph 的 .bin/range/GT）、`code/dsq_bench`（TrieHI 臂）。
> 关联：`doc/range-search-analysis.md`（两篇论文机制）、`doc/triehi-report.md` §9（此前解析实验）。

## 1. 前提与口径

- **单归属**：每个条目恰好绑定一个目录。
  - WIKI-Dir 天然满足（1,941,679 条，每条一个路径）。
  - ARXIV-Dir 取 `categories[0]` 单绑定子集（注意：发布 GT 按多类别语义，故 ARXIV 的 recall 以**自算 in-scope GT** 为准；WIKI 的 GT-LCA/paper-depths workloads 同理）。
- **DFS 序**：对目录树前序遍历，目录节点与其直属条目各占一个位置 → 每个条目一个 `tin`；目录 `d` 的递归 scope = `[tin(d), tout(d)]`，非递归 = `[tin(d), tin(d)]`。
- **向量**：发布语料向量（1024d，WIKI 已归一化）。数据文件按 `tin` 升序重排。

## 2. 四个 arm（三方案，TrieHI 两种非递归语义）

| arm | 实现 | ANN | 候选集 |
|---|---|---|---|
| `triehi` | `code/dsq_bench`（节点 Inc，TRIEHI 结构） | 共享全局 HNSW（hnswlib，M=16，efSearch 调节）+ 候选集过滤回调 | trie 聚合位图 |
| `irangegraph` | 原始 C++（`code/iRangeGraph/build/tests/*.exe`，已修 MinGW 兼容） | 其自身的"即兴专用图"搜索（构建 + 束搜索，分开计时） | 段树区间机制原生 |
| `rnsg` | 原始 C++（`code/R-NSG`，xmake + C++20） | 其自身的 RRNG 范围束搜索 | 单图原生 |

公平性：同一语料/查询/scope/GT；TrieHI 臂的 ANN 是外加的（论文里 TRIEHI 也是把候选集交给 PG/IVF），iRangeGraph/RNSG 的 ANN 是设计内生。

## 3. 指标

- **Recall@10**：对每条查询，GT = 候选集内暴力 top-10（精确）；各 arm ANN 结果 vs GT。
- **效率**：分阶段计时——
  - TrieHI：解析（trie 定位 + Inc 位图读）+ ANN 搜索；
  - iRangeGraph：**即兴组装（选边/建图）** + 束搜索；两者分开计时（论文的 Table IV 只测解析，我们的 e2e 需要拆开）；
  - RNSG：范围约束搜索（单图，含跳过范围外邻居的开销）。
- **内存**：各 arm 构建后进程峰值工作集（`PeakWorkingSet64`），减去语料矩阵的公共部分（3.98GB fp16 / 7.9GB f32）对比元数据开销。
- 场景：WIKI derived 递归（1.64M 候选）、WIKI derived 非递归（32）、WIKI paper-depths 递归（23.5k）、ARXIV cat 单绑定（另行说明）。

## 4. iRangeGraph 适配（已完成构建，MinGW 补丁见 git diff）

输入格式：`.bin` = int32 n + int32 d + n×d float32，**数据按属性升序排好**。
查询流程：`tests/search.exe` 读 query .bin + range 文件（`<prefix><suffix>.bin`，suffix ∈ {0..9,17}，每查询两个 int32 `(ql,qr)`）+ GT 文件（每查询 `query_K` 个 int32）。
适配：写 `17.bin`（mixed）承载我们的每查询 `(tin(d), tout(d))`；GT `17.bin` 为自算 top-10；query .bin 直接给 456 条查询向量；data .bin 为按 `tin` 排序的语料。
指标读取：search 输出 recall/时间（buildindex/search 的 stdout），另用进程峰值测内存。

## 5. 进展与状态（2026-11-28 深夜更新）

| 项 | 状态 |
|---|---|
| iRangeGraph C++ 构建 | ✓（MinGW g++ 13.2 + CMake；补丁：`-lrt`、`sys/mman.h`、`aligned_alloc/madvise`；已提交其自身 git `b031319`） |
| iRangeGraph search 计时拆分 | ✓（`range_filter` 与 `TopDown_nodeentries_search` 分开计时，CSV 增 `filtertime` 列；SearchEF 精简为 {400,200,100,50,20,10}） |
| 数据适配（data.bin/query.bin/ranges/gt） | ✓（DFS 全 trie 2,409,710 位置；GT-LCA 锚点 272 个 → 544 行：456 递归 + 88 非递归） |
| TrieHI 臂代码 | ✓（`exp2_triehi_arm.py`：节点 Inc 位图 + hnswlib 过滤 ANN，与 GT 行空间经 rank 映射对齐） |
| RNSG 原始 C++ 构建 | **阻塞**：faiss-cpu 源码构建需 BLAS；无 MSVC、MinGW 无预编译包 → 按决定走 **Python 忠实移植**（`code/rnsg-py/`：faiss HNSW 建 KNNG（候选生成角色，对应 C++ NNDescent）+ numba RRNG 剪枝 + 范围束搜索；KNNG 为 RNSG 裁剪的输入，保真度边界已记录） |
| 内存约束 | buildindex 峰值 12.6GB（空闲 <3GB）→ 三 arm 串行执行，链式触发（index.bin 稳定 → RNSG；graph.npz 稳定 → TrieHI 臂） |
| 评估件 | ✓ `exp2_irange_run.sh`、`exp2_rnsg_eval.py`、`exp2_triehi_arm.py`、`exp2_summary.py` |

## 6. RNSG 适配

`xmake` 已装（GitHub release 便携版）；依赖解析在 Windows/MinGW 下失败（faiss-cpu/openblas 无 mingw 预编译）。尝试顺序：
1. `xmake f -p mingw` 让包从源码构建（openblas/faiss 源码构建耗时且可能失败）；
2. 失败则 **Python 移植**（与 `ov`/`pe-*` 同等待遇）：faiss IndexHNSWFlat 建 KNNG（faiss 已装），按 RRNG 剪枝规则（向量 + 属性序双见证）逐节点裁剪；查询 = 范围约束束搜索。保真度风险记录在案。
