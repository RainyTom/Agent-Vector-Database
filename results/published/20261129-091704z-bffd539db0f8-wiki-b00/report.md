# run report: 20261129-091704z-bffd539db0f8-wiki-b00（triehi 臂，先提交）

## 状态
- status: partial_completed（triehi + irangegraph 完成；rnsg 暂缓；b01/b02 未跑）
- evidence_tier: pilot（每种 depth 主队列 456/88 行 < 1000 distinct qid；scope 来源为 relevance_LCA 派生的显式 scopes）
- code_commit: bffd539db0f88f9ca530e4ba25d75c7518b3b688（含 harness；未含本机并行化 dev-patch 证据，见 deviations）

## 数据
- dataset: WIKI-Dir（dbpedia_dir_2m），base 1,941,679×1024 float32，queries 456×1024（bge-m3 重嵌，语料未动）
- prepared: results/prepared/wiki-20261129-091704z-bffd539db0f8（normalize=1，base+query 单位化；metric=squared_l2；k=10）
- scope_source: explicit_scopes（456 递归 + 88 非递归；由发布 GT 的 LCA 锚目录显式给出）
- scope 行数：递归 456（scope 宽度 3–1,941,679，中位 1,941,679）、非递归 88（1–4,105，中位 10）
- distinct qid：456（<1000 ⇒ pilot）
- embedding 模型：语料未知 → null（原发布向量无模型元数据）；query=bge-m3（本机重嵌）

## irangegraph（作者原生 + 本机并行化 dev-patch，见 deviations）

查询路径的准确描述（修正此前"查询时无组装"的说法）：
- 构建期预计算**分层元素图**（每层每点 ≤M 条邻边，边表随 index.bin 加载进连续内存）。
- 查询期：`range_filter` 先把 [l,r] 分解为线段树节点（计 resolve_ms）；束搜索**每扩展一个点**
  调 `SelectEdge`（iRG_search.h:125–176）：从 tree->root 向下探，按子节点与查询区间的重叠是否
  相同跳过若干层，命中第一个"子树完全落入查询区间"的层后读取该层预建边表，即时过滤范围外/已访问
  邻居生成该点的临时邻接列表（`selected_edges`，上限 M）；这一"边搜边选"的成本包含在 search_ms 内，
  **不单独计时，也不等于 resolve_ms≈0**。即：复用预建分层图 + 按需选边 + 近似导航，避免对整个
  允许集合做距离计算；不是查询阶段完全没有组图工作。
- 构建：build_s = 6374.62 s（wall 1:49:05），threads=16，M=16/efc=200，peak RSS 23.19 GiB
- 查询（--threads 1，repeats=3，efs={100,200,400}；n=每格 1368/264）：
  - 递归（456）：ef=100 → 0.8607 / 0.703 ms；ef=200 → 0.9142 / 1.205 ms；ef=400 → 0.9414 / 2.151 ms（resolve 0.0017–0.0020 ms）
  - 非递归（88）：0.6402 / 0.6432 / 0.6432（非递归 fixed-k 的 per-row 上限均值 =0.6432，见 triehi 段说明）；search 0.023–0.045 ms
- dev-patch 内容（不改算法逻辑/参数）：process_node 内逐 pid 搜索按 4096 窗口并行（enterpoint RNG 串行预生成保持逐位一致）；搜索结果经 per-thread buffer 串行落盘消除 realloc 竞态；reverse 剪枝 per-pid OpenMP；叶子层（~105 万零工作节点）跳过线程创建。窗口内并发 pid 互不可见——与串行版不逐位一致（与 hnswlib 多线程建图同类），参数与流程不变。
- 串行版对照：同参数构建 8061 s（2h19m，exp2 期间另一机器跑法）→ 本机窗口并行 6374 s，且与 rnsg 构建并发争用。
- 构建工作量上界：每点每层一次受限搜索，1,941,679 × (max_depth+1=22) ≈ 4.27×10^7 次减去各层
  first-child 豁免；实际次数按构建执行路径统计，未单独插桩。

## triehi（OpenViking 原生：trie 目录过滤 + BruteForce 精确）
- 构建：build_s = 5.82669026017189 s（DirIndex+postings+Bruteforce 装载），threads=16，peak RSS 15.914688110351562 GiB
- M/ef_construction：不适用（记录 0）
- 查询：--threads 1，repeat=1，efs=100（exact，ef 无意义，仅一轮）
- 结果（均值，n=544）：
  - 递归（456）：recall_fixed_k=0.9928，recall_available=1.0000，resolve=648.53 ms，search=1570.47 ms，total=2219.01 ms
  - 非递归（88）：recall_fixed_k=0.6432，recall_available=1.0000，resolve=0.02 ms，search=0.03 ms
- recall 口径与"天花板"的准确说明：
  - recall_fixed_k = |返回∩GT有效项| / k（k=10 固定分母）；recall_available = |返回∩GT| / min(k,C)。
  - GT 不足 k 用 -1 填充，-1 不计入命中。
  - 本臂为 exact：全部 544 行 recall_available=1.0（每行找齐了全部可用正例）；C≥10 的 450 行
    递归行 recall_fixed_k 全为 1.0 —— exact 对 exact 与 GT 逐行一致（无并列置换差异）。
  - 0.9928 / 0.6432 **不是方法上限**，而是 fixed-k 口径下 per-row 上限 min(k,C)/k 的行均值：
    递归 6 行 C<10（C=7,4,3,3,3,7）、非递归 43 行 C<10 把均值拉到该值。对比方法搜索质量应使用
    C≥k 主队列的 recall_fixed_k（递归 456 行两口径相等）。
- 注意：resolve/search 为单查询计时边界（exact 暴力扫全 scope）；构建阶段与 irangegraph/rnsg 构建并发（资源争用，wall 时间受影响）
- GT：prepare 自算 in-scope squared-L2 top-10，不足补 -1；未做第三方对拍（本批未跑）

## 可比性限制
- 当前 triehi 臂为 OpenViking **exact** 路径，irangegraph 为 **approximate** 路径；两者无同 recall
  对照，也未包含论文 TrieHI 的 PG/IVF ANN 执行器。检索耗时的跨臂差距（暴力 1570 ms vs 图搜 2.15 ms
  @ef=400）只描述这两条执行路径，不能得出任一方法优于论文 TrieHI 的结论。

## deviations（验证模式，用户指示）
- M=16/efc=200 档位未按 apply_scale 的 64/400（irangegraph 臂）；triehi 臂无 M/efc
- 三臂并发而非串行；repeat=1（协议 3）
- DSQ_RESULTS_ROOT 归一化导致输出在 results/results/…，已人工归位到 results/…（路径见 artifacts.csv）

## 未测
- rnsg（用户指示暂缓；knng(k=128) 已完成 3574 s 并保留在服务器 raw 目录）
- 3 次全新构建副本（b01/b02）——验证阶段未跑
- 第三方 GT 对拍、Per-qid p95/p99

## 原始件索引
见 artifacts.csv；大件（base.bin 7.95GB、triehi.index 等）server_only。
