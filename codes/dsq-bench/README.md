# dsq-bench — DSQ 实验：OpenViking 基线 vs PE-ONLINE vs PE-OFFLINE

数据集：`ScholarWorkspace/agent-memory-system-with-vector-database/data/{WIKI-Dir,ARXIV-Dir}`
（TrieHI 论文 arXiv:2606.16903 的发布数据集）。运行环境：`uv sync`（code/pyproject.toml），
GPU 用系统 Python 的 CUDA torch。

## 设计与公平性

| 目录表示 | 实现 | 论文对应 |
|---|---|---|
| `ov` | 精确路径 posting + trie DFS + 位图并集，镜像 `dir_index.{h,cpp}` 与 `bitmap_field_group.h:131-168` | **PE-ONLINE 语义**（枚举结构换成 trie），不是 TRIEHI |
| `pe-online` | 仅直接父 posting（路径字符串键）+ 排序键前缀区间枚举 | §III-A PE-ONLINE |
| `pe-offline` | 节点级 `Inc(v)`（trie 节点）+ 非递归读 `Local(v)` | **TRIEHI 的存储/递归查询**；非递归为多归属修正（论文没有） |
| `pe-offline-paper` | 同一节点级 `Inc(v)` + 论文差集 `Inc(p) − ⋃Inc(child)` | **TRIEHI 的非递归语义**（PE-OFFLINE 定义相同；DSQ 代价相同，差别在存储布局与 MOVE） |

论文真正的 PE-OFFLINE（扁平 path-key 祖先 posting）未单独成臂：与 TRIEHI 的 DSQ 代价相同
（一次查表 + c 次子查 + 差集），区别在存储（重复路径字符串、无拓扑共享）与 MOVE
（重写子树 path key vs 重挂节点）。

**实现保真度**：本实验的 `ov` 把条目绑定在逻辑父目录键（论文 PE-ONLINE 模型）；
仓库 benchmark 的 `resource_uri` 在路径末尾追加条目 id（`.../<path>/<id>`），
因此其 posting 落在每个条目的叶子键上（每条 1 个 id），且后端 `_build_scope_filter`
固定 `target_depth=-1`，只走递归；非递归 DSQ 不在该调用链上。
故 `ov` 是代码语义的理想化复刻（同算法、不同 uri 布局），绝对解析延迟偏乐观。

**位图分布**（WIKI，实测）：trie 节点 468,030 = 363,467 个"注册过精确路径"的目录 +
104,563 个纯前缀节点；前者有位图，其中 70,358 个同时是内部节点（既有直接条目又有子目录）。
所以"位图全在叶节点"不成立——位图挂在**有 posting 的节点**（代码里的 `is_leaf_` 指"有位图"，不是 trie 叶）。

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

## 数据完整性核验（2026-11-28，`scripts/verify_vectors.py`）

| 项 | WIKI-Dir | ARXIV-Dir |
|---|---|---|
| 条目 | 1,941,679（论文 1.94M）✓ | 2,763,543（论文 2.76M）✓ |
| 目录 | 363,467（论文同值）✓ | subject 159 / temporal 397（论文 168 / 432，疑为含内部/空节点口径） |
| 语料 fvecs | 7,960,883,900B = N×4100 ✓；1024d；范数≈1 | 11,330,526,300B = N×4100 ✓；1024d；**范数≈16.8（未归一化）** |
| query fvecs | 456×1024；范数 0.999 | 2×1000×1024；范数≈18–19（未归一化） |
| query↔语料同空间 | **否**（到 GT 文档 cos≈随机；30 万语料最大 cos 0.11–0.14；bge-m3/mxbai/e5 重嵌文本 cos≈0） | 是（到 GT 文档 cos 0.853 vs 随机 0.392） |
| GT 是否向量 top-k | 否（scope 内中位 rank 592,926/1.94M） | 否（100 条中 3 条进 top-100，中位 rank 3,641/14,294） |

结论：
1. **文件级完整性通过**：条数/字节数/维度/无截断全部与论文一致。
2. WIKI 发布 query 向量不可用于检索；经授权仅重嵌 456 条 query 文本
   （`scripts/embed_wiki_queries.py` → `dbpedia_dir_2m_query_vectors.bge-m3.fvecs`，
   验证 cos(GT)=0.44–0.51 vs 随机 0.24–0.27），语料向量不改。
3. 两个数据集的发布 GT 都不是“向量 top-k”，而是相关性标注；因此
   recall 对发布 GT 无意义（实测 WIKI derived recall@10≈0.03）。召回改用
   **自算 in-scope 暴力 top-k**；发布 GT 仅用于 scope 包含验证
   （ARXIV cat 1000/1000、time 501/501）。
4. 相似度统一用 cosine（WIKI 语料已归一化；ARXIV 需 normalize，`--cosine`）。

## 运行

```bash
cd code
.venv/Scripts/python.exe dsq_bench/run.py --dataset arxiv --modes all            # 解析实验
.venv/Scripts/python.exe dsq_bench/run.py --dataset wiki  --modes all --vectors   # 向量实验
```

输出：`experiments/dsq_{wiki,arxiv}_{resolve,vec}.csv`。

## 三方案对比（exp2：TrieHI / iRangeGraph / R-NSG，DFS 序单归属口径）

同一语料、同一 544 行 scope（456 递归 + 88 非递归）、同一自算 GT（in-scope top-10）下的横向对比。
设计见 `exp-design-triehi-vs-range.md`，数据适配见 `exp2_build_bins.py`。

| 目录 | 内容 |
|---|---|
| `iRangeGraph/` | 官方实现 + 我们的 MinGW 兼容与计时拆分补丁（`range_filter` 与 `TopDown_nodeentries_search` 分开计时，CSV 增 `filtertime` 列） |
| `R-NSG/` | 官方 C++（Linux: `xmake f -m release && xmake -r rnsg-new`） |
| `rnsg-py/` | RNSG 的 Python 移植（faiss HNSW KNNG + numba RRNG 剪枝 + 范围束搜索） |
| `exp2_*.py|sh` | 数据适配 / 三臂评估 / 汇总 |

### 复现顺序

```bash
# 0) 依赖：uv sync（repo 根）；RNSG 原始 C++ 需 faiss（xmake 自动拉取）
python exp2_build_bins.py          # WIKI fvecs -> DFS 序 data.bin/query.bin/ranges/gt
# 1) iRangeGraph
cd iRangeGraph/build && cmake .. -DCMAKE_BUILD_TYPE=Release && make -j8
./tests/buildindex --data_type float --base_file ../../exp2/irangegraph/data.bin \
  --index_file ../../exp2/irangegraph/index.bin --M 16 --efc 200 --threads 8
./tests/search --data_type float --base_file ../../exp2/irangegraph/data.bin \
  --query_file ../../exp2/irangegraph/query.bin --range_saveprefix ../../exp2/irangegraph/ranges/17. \
  --groundtruth_saveprefix ../../exp2/irangegraph/gt/17. --index_file ../../exp2/irangegraph/index.bin \
  --result_saveprefix ../../exp2/irangegraph/results/ --M 16
# 2) R-NSG（服务器 Linux）或 Python 移植
python exp2_rnsg_build.py && python exp2_rnsg_eval.py 200
# 3) TrieHI 臂（本 repo 的 dsq_bench ov/triehi 单归属口径）
python exp2_triehi_arm.py
# 4) 汇总
python exp2_summary.py             # -> experiments/exp2_summary.csv
```

数据（WIKI-Dir / ARXIV-Dir 语料与查询）不在本仓库；见 `MANIFEST.md` 与数据集说明。
