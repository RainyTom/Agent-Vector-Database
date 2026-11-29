# Agent Vector Database experiments

实验入口采用原作者 C++ 实现；PE-ONLINE、PE-OFFLINE 按当前安排暂缓，不用其他算法冒名替代。

## 目录与来源

|目录|内容与身份|
|---|---|
|`codes/TrieHI/src`|从现有 `code/src` 提取的 OpenViking 原始源码闭包，算法正文不改|
|`codes/TrieHI/benchmark.cpp`|原生 DirIndex、Bitmap、BruteforceSearch 的输入、调用与持久化适配|
|`codes/iRangeGraph`|作者仓库 `YuexuanXu7/iRangeGraph`，固定 revision 见 `source.json`；`benchmark.cpp` 是薄适配层|
|`codes/RNSG`|作者仓库 `fallleaves01/R-NSG`，固定 revision 见 `source.json`；运行作者 `rnsg-new`|
|`codes/common`|C++ 数据准备、GT、评测、汇总与运行入口，不实现替代 ANN 算法|
|`codes/third_party`|原始依赖与带 SHA256 的下载配置|
|`results`|准备后的数据、索引、原始输出、日志与汇总；原始产物不入库，发布证据只允许 `results/published/<run_id>/` 的指定文件|
|`code`|原有 OpenViking 来源快照，只读保留；不作为当前实验入口|

OpenViking 核心位置：`codes/TrieHI/src/index/detail/scalar/bitmap_holder/{dir_index,bitmap}.{h,cpp}` 与 `codes/TrieHI/src/index/detail/vector/common/bruteforce.h`。两份 `source-manifest.json` 记录每个提取文件的原路径和 SHA256。现有 `code/` 的 OpenViking upstream revision **未验证**；不要把主仓库 commit 当作 OpenViking 的版本号。

提取到的目录算法是 **leaf bitmap 的 DFS 收集与 FastUnion**，向量执行器是 **exact brute force**。它没有论文 PG/IVF 路径；不能据此宣称完成 TrieHI ANN 或论文数字复现。此前自写 HNSW、每节点聚合和自写 RNSG 适配实现已退出当前入口。旧输出可在提交 `79042f77` 中查阅，不作为本入口的结果；当前工作区未保留 `results/legacy` 归档。

## GCC 构建

需要 Linux、GCC、CMake ≥ 3.24、Ninja、OpenMP、OpenBLAS/LAPACK、Eigen3、nlohmann-json、spdlog。Windows 使用现有轻量 WSL `DSQ-Alpine`，无需安装 Ubuntu。

```sh
cmake -S codes/common -B build -G Ninja
cmake --build build -j 4
ctest --test-dir build -R '^native_smoke$' --output-on-failure
```

全部目标采用 GCC `-O3 -march=native -DNDEBUG`。FAISS/CLI11/phmap 下载版本与 SHA256 位于 `codes/third_party/CMakeLists.txt`，作者原本捆绑的 croaring 等依赖不替换。迁移到服务器后重新编译，不复制 `-march=native` 二进制。

## 数据与运行

`dsq_prepare` 接受 `.fvecs` 或 `N,D,float32[]` 的 little-endian 二进制矩阵、`[{"id":0,"path":"/a/"},...]` 路径映射，以及 `[{"qid":0,"depth":-1,"path":"/a/"},...]` scopes JSON。`depth=-1` 为递归目录，`0` 为本目录。也可读取现有 anchors TSV。准备工具负责统一 DFS 行序、可选归一化和同一份 squared-L2 GT；这属于数据适配，不属于被比较的方法。

```sh
build/dsq_prepare --base /data/wiki/base.fvecs --queries /data/wiki/queries.fvecs \
  --paths /data/wiki/paths.json --scopes /data/wiki/scopes.json \
  --output prepared/wiki --k 10 --threads 16 --normalize 1
bash codes/common/run.sh results/prepared/wiki runs/wiki
```

示例 `/data/wiki/*` 需替换为服务器实际输入。准备与运行输出均位于仓库根 `results/`；相对 `--output`、`--index` 从这里解析，公共工具拒绝写到其外。标准运行入口把原作者进程的 cwd 也设在结果目录中，防止日志落到源码目录。作者原始 CLI 保留其原有路径行为，请通过统一入口运行实验。

默认配置：`codes/common/configs/default.json`。iRangeGraph 的 `(M, ef_construction)` 随 N 使用 `(16,100)`、`(32,200)`、`(64,400)`；边界分别是 100000、1000000，搜索扫描 `100,200,400`。RNSG 使用作者的 `knng_k/range_step/ef_max/trunc_size` 与 beam_size，不能把这些参数改名为同义 M/ef。OpenViking 此执行器的 M/ef 不适用，CSV 以 `0` 标识，不重复跑虚假的 ANN 曲线。

## 结果口径与并行

- iRangeGraph 直接调用原生 `buildandsave`、`range_filter`、`TopDown_nodeentries_search`；不调用会重写工作负载与 GT 的作者测试程序 `Generate()`，不增加 exact fallback，不修改 RNG。
- RNSG 的构建/查询路由遵循作者 `rnsg-new`：EnhancedRNSG 构建、RNSG query_batch。结果保留原生 CSV/ID JSON，并用相同 prepared GT 在 C++ 中计算去重 ID recall。空范围不计命中，scope<k 另报 available recall；不采用作者可选的 distance-multiplicity recall。
- RNSG 原生入口仅提供整批平均查询时间；统一 CSV 的逐查询时延留空，汇总不伪造 p50/p95/p99，也不拿包装进程 RSS 当原生进程内存。构建时间是作者 knng+build 进程 wall time，包含其加载；与其他方法的纯构建计时不是同一口径，不能直接排名。
- `--threads` 使用作者已有的并行构建能力，不改原算法。OpenViking 提取的可变 trie/bitmap 接口无并发写入保证，维持原生串行构建并在元数据中明示；不承诺所有方案都并行。
- 原作者随机源保留；共同的 `seed` 记录不代表已经控制作者内部 RNG。作者 CLI 生命周期与 warmup 行为也保留，不据此宣称完成严格的跨方法性能公平性验证。

`native_smoke` 只检查小型合成数据上的原生调用、空/短范围、持久化重载和根目录输出路径；不启动 WIKI-Dir 全量实验。

## 服务器交接

按 [服务器实验协议](codes/common/server-plan.md) 锁定提交、核验数据、分阶段执行并提交结果；固定配置为 [server.json](codes/common/configs/server.json)。服务器协议与通用 `run.sh` 的阶段/线程控制不同，以协议内命令为准。
