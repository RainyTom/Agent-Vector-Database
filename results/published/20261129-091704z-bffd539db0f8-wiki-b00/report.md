# run report: 20261129-091704z-bffd539db0f8-wiki-b00（triehi 臂，先提交）

## 状态
- status: partial_completed（triehi 完成；irangegraph/rnsg 构建仍在进行，完成后补提交）
- evidence_tier: pilot（每种 depth 主队列 456/88 行 < 1000 distinct qid；scope 来源为 relevance_LCA 派生的显式 scopes）
- code_commit: bffd539db0f88f9ca530e4ba25d75c7518b3b688（含 harness；未含本机并行化 dev-patch 证据，见 deviations）

## 数据
- dataset: WIKI-Dir（dbpedia_dir_2m），base 1,941,679×1024 float32，queries 456×1024（bge-m3 重嵌，语料未动）
- prepared: results/prepared/wiki-20261129-091704z-bffd539db0f8（normalize=1，base+query 单位化；metric=squared_l2；k=10）
- scope_source: explicit_scopes（456 递归 + 88 非递归；由发布 GT 的 LCA 锚目录显式给出）
- scope 行数：递归 456（scope 宽度 3–1,941,679，中位 1,941,679）、非递归 88（1–4,105，中位 10）
- distinct qid：456（<1000 ⇒ pilot）
- embedding 模型：语料未知 → null（原发布向量无模型元数据）；query=bge-m3（本机重嵌）

## triehi（OpenViking 原生：trie 目录过滤 + BruteForce 精确）
- 构建：build_s = 5.82669026017189 s（DirIndex+postings+Bruteforce 装载），threads=16，peak RSS 15.914688110351562 GiB
- M/ef_construction：不适用（记录 0）
- 查询：--threads 1，repeat=1，efs=100（exact，ef 无意义，仅一轮）
- 结果（均值，n=544）：
  - 递归（456）：recall_fixed_k=0.9928，recall_available=1.0000，resolve=648.53 ms，search=1570.47 ms，total=2219.01 ms
  - 非递归（88）：recall_fixed_k=0.6432（=min(10,C) 天花板），recall_available=1.0000，resolve=0.02 ms，search=0.03 ms
- 注意：resolve/search 为单查询计时边界（exact 暴力扫全 scope）；构建阶段与 irangegraph/rnsg 构建并发（资源争用，wall 时间受影响）
- GT：prepare 自算 in-scope squared-L2 top-10，不足补 -1；未做第三方对拍（本批未跑）

## deviations（验证模式，用户指示）
- M=16/efc=200 档位未按 apply_scale 的 64/400（irangegraph 臂）；triehi 臂无 M/efc
- 三臂并发而非串行；repeat=1（协议 3）
- DSQ_RESULTS_ROOT 归一化导致输出在 results/results/…，已人工归位到 results/…（路径见 artifacts.csv）

## 未测
- irangegraph / rnsg（进行中）
- 3 次全新构建副本（b01/b02）——验证阶段未跑
- 第三方 GT 对拍、Per-qid p95/p99

## 原始件索引
见 artifacts.csv；大件（base.bin 7.95GB、triehi.index 等）server_only。
