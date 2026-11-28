# 实验交接（exp2：TrieHI / iRangeGraph / R-NSG 三方案对比）

交接日期 2026-11-28。本机实验已停止，代码在 `git@github.com:RainyTom/Agent-Vector-Database.git`（commit `38eb8e84`，目录 `codes/dsq-bench/`），数据集在服务器。

## 目标

同一语料、同一 544 行 scope（456 递归 + 88 非递归）、同一自算 GT（in-scope cosine top-10）下，测三方案的 Recall@10、scope 解析耗时、检索耗时、构建内存：

| arm | 机制 |
|---|---|
| TrieHI（`exp2_triehi_arm.py`） | trie 节点 Inc 位图 + hnswlib 过滤 ANN |
| iRangeGraph（`iRangeGraph/`） | 属性序重排 + 区间图（合并 RNG），区间 = 递归 `[tin,tout]`、非递归 `[tin,tin]` |
| R-NSG（`R-NSG/` 或 `rnsg-py/`） | 属性序 + 范围约束图（RRNG 剪枝），范围束搜索 |

## 已完成的适配（不要重做，先验证）

- `exp2_build_bins.py`：WIKI fvecs → DFS 序 `exp2/irangegraph/data.bin`、`query.bin`、`ranges/17.bin`、`gt/17.bin`。
  - `ranges/17.bin` 是 **rank 空间**整数对（行 = 条目 rank）；递归 `[l,r]`，非递归 `[l, l+nb-1]`。
  - 544 行与 trie 推导的 rank 区间已逐行校验，0 mismatch。
  - `data.bin` 第 rank 行 = 原始 fvecs 第 `order_rows[rank]` 行，抽样 100 行 0 mismatch。
- 三臂共用 query、scope 行、GT；TrieHI 臂通过 `order_rows` 反向映射到原 id 空间比较。

## 必须知道的坑

1. **发布 GT 不可用于 recall**：WIKI/ARXIV 发布 GT 是相关性标注，不是向量 top-k（WIKI 实测 recall@10≈0.03）。只用 `gt/17.bin`（自算 in-scope 暴力 top-10）。
2. **WIKI 发布 query 向量不可用**（与语料不同空间）。已在授权下用 bge-m3 重嵌 456 条 query 文本（`scripts/embed_wiki_queries.py`），语料向量不改。
3. **相似度 = cosine**；WIKI 语料已归一化，ARXIV 需 normalize。
4. **iRangeGraph 构建极慢**：本机 8 线程 / 16 核跑 6h+ 未完成（顶层 layer 21 = 覆盖全量 1.94M 对象的单段 RNG，RSS 12.6GB）。服务器上建议：更多核（≥32 线程）、或先按层截断/子集构建并在报告中写明规模。`index.bin` 只在构建完成后写出。
5. **iRangeGraph 计时**：已打补丁把 `range_filter`（区间解析）与 `TopDown_nodeentries_search`（图检索）分开计时，`result17.csv` 增 `filtertime` 列。`17.bin` 混合递归/非递归，若要分深度出数，需拆成 `0.bin`（非递归）与 `17.bin`（递归）两次 search。
6. **R-NSG C++**：Windows 因 faiss→BLAS 依赖阻塞；Linux 上 `cd R-NSG && xmake f -m release && xmake -r rnsg-new` 即可，不要用 `rnsg-py` 替代（后者是移植版，保真度更低）。
7. **脚本里的数据路径是 Windows 绝对路径**：`exp2_*.py` 顶部 `R = Path(r"C:/Users/...")`，服务器上改成数据集挂载点。
8. **差集语义对照**：`PE-Offline`（Local 直读）与 `PE-Offline` 差集版（`pe-offline-paper` 风格）双臂保留——差集版在多父下 `set_equal` 失效，这是 DAG 问题定义的核心证据，不要删。

## 执行顺序

```bash
cd codes/dsq-bench
# 0) 路径：改 exp2_*.py 里的 R 常量
python exp2_build_bins.py            # 若 exp2/irangegraph/data.bin 不存在
# 1) iRangeGraph
cd iRangeGraph && mkdir -p build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release && make -j$(nproc)
./tests/buildindex --data_type float --base_file ../../../exp2/irangegraph/data.bin \
  --index_file ../../../exp2/irangegraph/index.bin --M 16 --efc 200 --threads 32
./tests/search --data_type float --base_file ../../../exp2/irangegraph/data.bin \
  --query_file ../../../exp2/irangegraph/query.bin \
  --range_saveprefix ../../../exp2/irangegraph/ranges/17. \
  --groundtruth_saveprefix ../../../exp2/irangegraph/gt/17. \
  --index_file ../../../exp2/irangegraph/index.bin \
  --result_saveprefix ../../../exp2/irangegraph/results/ --M 16
# 2) R-NSG
cd ../../R-NSG && xmake f -m release && xmake -r rnsg-new
#    或 Python 移植：python ../exp2_rnsg_build.py && python ../exp2_rnsg_eval.py 200
# 3) TrieHI 臂
cd .. && python exp2_triehi_arm.py
# 4) 汇总
python exp2_summary.py               # -> experiments/exp2_summary.csv
```

## 交付口径

- 表：arm × 深度（递归/非递归），列 = Recall@10、scope 解析 ms、检索 ms、构建时间、峰值内存。
- 每个数字附：命令、线程数、M/efc、SearchEF 网格（当前 {400,200,100,50,20,10}）、数据集版本。
- 与论文数字对比时同口径（论文 SearchEF 默认 32；我们精简网格须注明）。
- 停机前的本机状态：iRangeGraph buildindex 未完成（CPU 23,192s、RSS 12.6GB、index.bin 0 字节），RNSG 与 TrieHI 臂未运行。
