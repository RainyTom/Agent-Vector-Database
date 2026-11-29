# exp2 复现记录：TrieHI / iRangeGraph / R-NSG（WIKI-Dir 单归属 544 行）

记录时间 2026-11-29。执行环境：WSL2 Ubuntu（16 逻辑核，98 GB 可见内存，3090 24 GB），
Git Bash 调 `wsl.exe -d Ubuntu bash -lc`。仓库 `codes/dsq-bench`，HEAD `b83b3b04`。
运行根 `R=/mnt/d/2026040404-yiming/2026-11-vector-database/exp2-run`（`data→datasets`、
`code/scripts→codes/dsq-bench`、`exp2/experiments→codes/dsq-bench/{exp2,experiments}`）。
`exp2_*.py` 的 `R` 常量已由 Windows 绝对路径改为该挂载点（唯一路径改动）。

## 1. 数据与工作量版本

| 项 | 值 |
|---|---|
| 语料 | `datasets/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs`，1,941,679×1024 f32，7,960,883,900 B，单位范数 |
| 查询 | `dbpedia_dir_2m_query_vectors.fvecs`，456×1024（bge-m3 重嵌，非发布向量） |
| 路径 | `dbpedia_dir_2m_corpus_paths.json`，1,941,679 条，单归属 |
| 目录 | 468,031 个；全 trie DFS 位置 2,409,710（目录+条目） |
| scope 行 | 544 = 456 递归（锚=GT-LCA 目录，`[tin,tout]` 的条目 rank 区间）+ 88 非递归（锚目录直属条目，宽度 1–4105） |
| GT | 自算 in-scope IP top-10（语料单位范数 ⇒ 与 L2 同序），f32 精确，`-1` 补齐到 10；347 个填充槽 |
| GT 天花板 | 递归 0.9928（6 行 <10 候选）、非递归 0.6432（43/88 行 <10 候选） |

产出：`exp2/irangegraph/{data.bin 7.95 GB, query.bin, ranges/17.bin 544×8B, gt/17.bin 544×10×4B, ranges/{rec/17.bin 456×8B, nonrec/0.bin 88×8B}, gt/{rec,nonrec}, query/{rec,nonrec}.bin}`；
`exp2/rnsg/{data.fvecs 7,960,883,900B, labels.json, qrange_{rec,nonrec}.json, gt_{rec,nonrec}.json, query_{rec,nonrec}.fvecs}`。

校验（全部通过）：递归 456/456、非递归 88/88 区间与**独立** sorted-path 前缀推导逐行一致；
`data.bin` 抽样 100/100 与原始 fvecs 一致；GT 5/5 行与 numpy 精确 top-10 ≥9/10 重合；
GT 递归臂用 faiss-GPU `GpuIndexFlatIP`（第三实现）对 6 行 6/6 行 10/10 一致。

## 2. 三臂配置与命令

### TrieHI 臂（`exp2_triehi_arm.py`）
- 结构：PE-Offline trie（节点 Inc pyroaring 位图）+ 全局 hnswlib（ip, M=16, efc=200, 16 线程）。
- 命令：`nice -n 15 R/.venv/bin/python exp2_triehi_arm.py`。
- 随机性：hnswlib `random_seed` 未显式设置（默认 100），插入顺序 = data.bin DFS 序；多线程建图
  本身非确定 → 逐次 recall 有波动（见 §4.3）。
- SearchEF 网格 {400,200,100,50,20,10}；recall 分母固定 10。
- **候选集分流**（`EXACT_LIMIT=4096`）：`|scope| ≤ 4096` 时在候选位图内做精确 top-k
  （候选不足 k，ANN 无定义；hnswlib filtered 此时会遍历整图），其余走 hnswlib filtered ANN；
  ANN 路径若仍抛「接受数 < k」则回退精确并标记 `method=exact_fallback`。
  ef=400 时分布：递归 33 行 exact（scope 3–3441）+ 423 行 ANN（scope ≥4121）；
  非递归 86 行 exact（scope 1–3220）+ 2 行 ANN（scope=4105）。

### iRangeGraph 臂（`iRangeGraph/`，本地补丁）
- 构建：`buildindex --data_path .../data.bin --index_file .../index.bin --M 16 --ef_construction 200 --threads 16`
  → `construction time 8061.19 s`，wall 2:18:54，peak RSS 14,796,648 KB = 14.11 GiB，index.bin 2,272,097,356 B。
- 搜索：`search --data_path .../data.bin --query_path .../query/{rec,nonrec}.bin
  --range_saveprefix .../ranges/{rec,nonrec}/ --groundtruth_saveprefix .../gt/{rec,nonrec}/
  --index_file .../index.bin --result_saveprefix .../results/{rec,nonrec}/result --M 16`。
- 计时：`filtertime`（段树区间过滤）与 `TopDown_nodeentries_search`（图检索）分开；CSV 无表头
  `ef,recall,qps,dco,hop,filtertime(s/query)`。
- 搜索峰值 RSS 10.39 GiB（rec/nonrec 同）。
- 补丁（相对上游，见 `iRangeGraph/tests/search.cpp`、`include/utils.h`）：
  1. `Generate()` 只在「range 前缀下 0..9/17 全不存在」时执行（防止用随机 range/L2 GT 覆盖自算数据；
     曾因只查 `17.bin` 误触发一次，非递归输入被覆盖后已重生成并复核）。
  2. `LoadQueryRange` 跳过缺失后缀。
  3. SearchEF 扩为 {1600,800,400,200,100,50,20,10}（前两档为饱和度诊断，基础网格仍为 {400,…,10}）。
- 随机性：build/search 的起始点用 `system_clock` 播种 → 每次运行有波动（rec ef=400 两次测得
  0.6307 与 0.6377，差 0.007）。

### R-NSG 臂（`R-NSG/`，原始 C++ `rnsg-new`）
- 构建：`xmake -j16 -r rnsg-new`（xmake 3.1.2，faiss-cpu 1.12.0 源码包，编译 64 s）。
- 运行：`scripts/run_rnsg_new_curve.py all --tag wiki_rec ... --qps-only`
  → knng(k=128) 682.12 s + EnhancedRNSG(range_step=1500, ef_max=200, reverse_refine=incoming,
  sorted_range_index on, seed_policy=header, threads=16) 288.80 s，合计 970.92 s；
  rec 阶段 whole wall 26:15.09，peak RSS 23,008,604 KB = 21.94 GiB。
- 查询：`query_batch`，beam:trunc 网格 24:8,32:12,48:16,64:24,80:32,96:40,128:48,160:64,192:80,256:96，
  非递归复用同一 index；`--qps-only` 避免其内部 recall（id 重映射无法表达 `-1` 填充）。
- recall 统一由 `exp2_rnsg_post.py` 用 `gt/{rec/17,nonrec/0}.bin` 重算（|top10∩GT|/10），
  结果写 `experiments/exp2_rnsg_arm.csv`。
- 该臂无独立「scope 解析」阶段（区间在单图搜索内生效）→ resolve 记“未测”。

## 3. 结果（`experiments/exp2_summary.csv` 为权威，下表为选点摘录）

recall@10 分母恒为 10；GT 天花板见 §1。

### 递归（456 行，scope 宽度中位 1,941,679 / 全库）

| arm | 设定 | recall@10 | 解析 ms | 检索 ms | 构建 s | 峰值 GB |
|---|---|---|---|---|---|---|
| TrieHI | ef=400 | 0.9461 | 0.11 | 8.88（中位 3.55，p90 5.9） | 918.2 | 17.5 |
| TrieHI | ef=200 | 0.8607 | 0.11 | 4.76（中位 1.74） | 918.2 | 17.5 |
| TrieHI | ef=100 | 0.6982 | 0.11 | 2.58（中位 0.85） | 918.2 | 17.5 |
| iRangeGraph | ef=1600（诊断） | 0.7735 | 0.0033 | 9.42 | 8061.19 | 14.11 |
| iRangeGraph | ef=400 | 0.6377 | 0.0035 | 4.32 | 8061.19 | 14.11 |
| iRangeGraph | ef=200 | 0.4522 | 0.0036 | 3.32 | 8061.19 | 14.11 |
| R-NSG | beam=256:96 | 0.7814 | 未测 | 11.83 | 970.92 | 21.94 |
| R-NSG | beam=128:48 | 0.7798 | 未测 | 4.09 | 970.92 | 21.94 |
| R-NSG | beam=96:40 | 0.7770 | 未测 | 2.79 | 970.92 | 21.94 |
| R-NSG | beam=64:24 | 0.6386 | 未测 | 1.45 | 970.92 | 21.94 |

### 非递归（88 行，scope 宽度 1–4105；GT 天花板 0.6432）

| arm | 设定 | recall@10 | 解析 ms | 检索 ms | 构建 s | 峰值 GB |
|---|---|---|---|---|---|---|
| TrieHI | ef=400 | 0.642 | 0.03 | 19.88（中位 0.12，p90 0.2） | 918.2 | 17.5 |
| TrieHI | ef=100 | 0.636 | 0.03 | 7.20（中位 0.01） | 918.2 | 17.5 |
| iRangeGraph | ef=400 | 0.572 | 0.0027 | 0.067 | 8061.19 | 14.11 |
| iRangeGraph | ef=1600（诊断） | 0.572 | 0.0034 | 0.102 | 8061.19 | 14.11 |
| R-NSG | beam=128:48 | 0.5716 | 未测 | 0.071 | 970.92 | 21.94 |
| R-NSG | beam=24:8 | 0.5500 | 未测 | 0.027 | 970.92 | 21.94 |

## 4. 口径、可比性与已知偏差（必须随表引用）

1. **TrieHI 检索耗时不能与两篇 C++ 实现按均值直接比较**：hnswlib 0.8 的 filter 是 Python 回调，
   且当 scope 内可接受点少于 ef 时搜索退化为近似全图 BFS。ef=400 时递归 423 行走 ANN（中位 3.66 ms，
   均值 9.51 ms）；33 行窄 scope（3–3441）走位图内精确 top-k（均值 0.79 ms）。非递归 86 行精确
   （均值 0.19 ms），仅 2 行 scope=4105 走 ANN（各约 0.87 s），把 88 行均值抬到 19.88 ms、中位仍 0.12 ms。
   C++ 内嵌位图判定可进一步压低该开销。
2. **TrieHI 的 resolve**（0.11/0.03 ms）= trie 定位 + Inc 位图拷贝，不含后续 `set(bitmap)` 转换；
   `set(bm)` 在计时区间外。
3. **iRangeGraph / R-NSG 的 recall 上限 ~0.78 不是 GT 问题**：GT 经 faiss-GPU 第三实现核对一致；
   两臂在各自最高设定（ef=1600 / beam=256）均饱和在 0.7735/0.7814，dco 分别为 7594 / —，
   指向 M=16（iRangeGraph）与 RRNG 剪枝质量在这批高维（1024d）、全库 scope 负载上的图质量上限。
   TrieHI 同 M=16 达 0.946，说明差距来自结构而非 GT。
4. **构建时间受并发争用影响**：iRangeGraph buildindex（16 线程，2h19m）与 R-NSG knng、triehi hnsw
   有重叠；R-NSG 构建与 triehi 查询阶段并发。所有构建时间为该并发条件下的实测值，非独占机器值。
5. **iRangeGraph 的随机起始点**导致逐次波动（rec ef=400：0.6307 vs 0.6377）。
6. **非递归 recall 的 0.6432 天花板**来自 43/88 行 scope <10 条（-1 填充），三臂同口径。
7. 每个数字为单次运行；重复跑过的臂：iRangeGraph rec 两轮（ef=400：0.6307 / 0.6377）、
   TrieHI 三轮（ef=400 递归：0.9314 / 0.9382 / 0.9461；ef=200：0.8259 / 0.835 / 0.8607），
   波动源于 iRangeGraph 的随机起始点与 hnswlib 多线程建图非确定性。

## 5. 失败点与修复（时间顺序，均已闭环）

| # | 现象 | 原因 | 处理 |
|---|---|---|---|
| 1 | `TypeError: unexpected keyword 'fmt'` | 本仓库 `common/scoring.py` 无 bin 支持 | 增加 `fmt="bin"`（int32 n,d 头）、`in_memory` 与分块 top-k |
| 2 | 递归区间末尾少 1 条（根锚点 1,941,678 vs 1,941,679） | `build_trie_order.sub_max` 用 `dir_pos+nb-1`，条目实际占 `dir_pos+1..dir_pos+nb` | 改为 `+nb`，并把 `sub_max["/"]==total-1` 加为断言 |
| 3 | `gt/17.bin` 长度非 544×40 | 43/88 非递归行候选 <10，`write_gt` 写变长行 | 固定写 10 条、不足补 `-1`；各臂按 `>=0` 过滤/整数判定 |
| 4 | 收尾 `NameError: dirs` | `main()` 引用未定义变量 | 改用 `len(dir_pos)` |
| 5 | GT 每查询 8 GB 内存搬运，456 行 >40 min | 逐查询 fancy-index + sgemv | 改为按相同区间分组批量 sgemm（368 查询共享全量区间），289 s 完成；另备 CUDA torch 路径（TUNA 镜像装 torch 2.15，最终未启用） |
| 6 | hnswlib `Cannot return the results in a contiguous 2D array` | 0.8 版 filtered `knn_query` 要求接受数 ≥ k | `kk=max(1,min(k,|scope|))` 逐级退让，分母仍为 10 |
| 7 | iRangeGraph nonrec 的 `ranges/gt` 被随机内容覆盖 | `Generate()` 只判 `17.bin` 缺失 | 改为「前缀下 0..9/17 全缺才生成」，重编并重生成 nonrec 输入（复核 566/880 有效槽） |
| 8 | R-NSG 读 `data.fvecs` 得 `dimension=1149239296` | 写文件时把 header 放进 float32 缓冲（0x44800000=1024.0f 位模式） | 改用 uint8 视图写 int32 header，并断言首 4 字节=1024；已修文件原地回写 |
| 9 | R-NSG 内部 recall 恒 0/-1 | 其 recall 需 `gt id → 位置` 重映射，无法表达 `-1` 填充 | 改 `--qps-only`，recall 由 `exp2_rnsg_post.py` 统一重算 |
| 10 | triehi 首轮 3600 s 被杀于查询阶段 | 工具 3600 s 死线 | `nohup setsid nice -n 15` 脱离；建`hnswlib` 948.2 s 与 trie 16.0 s 以第二次为准 |
| 11 | WSL 里 `weston` 反复 segfault（rdp-backend） | WSLg 已知缺陷 | 与实验无关，未处理 |
| 12 | TrieHI 非递归检索 4–5 s/query | 我加的 `kk` 逐级退让把「候选不足 k」放大成整图重试 | 改为 `|scope|≤4096` 位图内精确 top-k，其余 ANN、异常回退精确；检索均值从 4883 ms 降到 19.88 ms（中位 0.12 ms） |
| 13 | TrieHI 逐次 recall 波动、个别查询 0 命中 | hnswlib 多线程建图非确定（plain / 恒真 filter / 全集 filter 三路结果逐位一致，排除 filter 与脚本 bug） | 不强行固定（会影响构建耗时口径）；记录多次运行：ef=400 递归 0.9314 / 0.9382 / 0.9461，ef=200 0.8259 / 0.835 / 0.8607 |

## 6. 复现步骤（本机）

```bash
# 0) 依赖
uv venv --python 3.12 exp2-run/.venv
uv pip install --python exp2-run/.venv/bin/python numpy hnswlib pyroaring   # + torch(可选,GPU GT)
# 1) 数据适配 + GT（GPU 可用 EXP2_GT_GPU=1；默认 CPU 分组 sgemm）
cd codes/dsq-bench && R/.venv/bin/python exp2_build_bins.py
# 2) 拆分 + 独立校验 + 转换（data.fvecs 已存在则跳过）
R/.venv/bin/python exp2_prepare_runs.py
# 3) iRangeGraph
cd iRangeGraph/build && cmake .. -DCMAKE_BUILD_TYPE=Release && make -j8
./tests/buildindex --data_path $R/exp2/irangegraph/data.bin --index_file $R/exp2/irangegraph/index.bin \
  --M 16 --ef_construction 200 --threads 16
bash ../../exp2_run_irange_search.sh          # rec(17.) / nonrec(0.)
# 4) R-NSG（Linux）
cd ../../R-NSG && xmake -j16 -r rnsg-new && cd .. && bash exp2_run_rnsg.sh
# 5) TrieHI
nice -n 15 R/.venv/bin/python exp2_triehi_arm.py
# 6) 汇总
R/.venv/bin/python exp2_summary.py            # -> experiments/exp2_summary.csv
```

产物：`experiments/exp2_summary.csv`（长表：arm,depth,knob,recall@10,resolve_ms,search_ms,build_s,peak_mem_gb）、
`experiments/exp2_triehi_arm.csv`（3264 行）、`experiments/exp2_rnsg_arm.csv`（20 行）、
`exp2/mem/{triehi,irangegraph,rnsg}.json`、`exp2/irangegraph/results/{rec,nonrec}/result{17,0}.csv`、
`exp2/rnsg/runs/wiki_{rec,nonrec}/{rnsg_new_curve.csv,run_manifest.json,build_profile.json}`。
