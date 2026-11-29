# 服务器实验协议 v1：锁版本、统一数据、提交可复核证据

服务器 Agent 按本协议执行，先完成拉取、来源检查和小数据验收，再按批次运行。本文规定的是实验参数与交付要求，不是已完成的服务器运行记录。固定配置为 `codes/common/configs/server.json`；所有新增数值均为本协议的预注册设置，不冒充论文参数。

## 1. 拉取计划：批次开始前更新，运行期间不更新

仓库：`https://github.com/RainyTom/Agent-Vector-Database.git`。交接人提供本计划发布时的完整 `PROJECT_REF`；服务器必须记录解析后的完整 commit SHA。实现基线为 `facf254997`，计划和配置随本次交接提交发布。

- 首次拉取使用 partial clone + sparse checkout，取 `codes/`、根说明及发布证据；不展开旧的 OpenViking 应用快照和历史数据。
- 每个新批次开始前 fetch 一次；只运行已审阅的 `PROJECT_REF`，不直接追随浮动 `main`。
- 实验期间禁止 `git pull`、切换编译器、改参数或更新依赖。没有周期性自动 pull 任务。
- 已有目录存在未提交修改时停止更新，不运行 reset、clean、stash，不覆盖服务器数据。

首次部署，在项目尚不存在的目录执行：

```bash
set -euo pipefail
: "${PROJECT_REF:?Set the reviewed full commit SHA from the handoff}"
PROJECT_DIR=${PROJECT_DIR:-"$HOME/work/agent-vector-database"}
test ! -e "$PROJECT_DIR"
mkdir -p "$(dirname "$PROJECT_DIR")"
git clone --filter=blob:none --no-checkout \
  https://github.com/RainyTom/Agent-Vector-Database.git "$PROJECT_DIR"
cd "$PROJECT_DIR"
git sparse-checkout set --no-cone '/codes/' '/README.md' '/.gitignore' '/.gitattributes' '/results/published/'
git fetch --prune origin
git switch --detach "$PROJECT_REF"
CODE_SHA=$(git rev-parse HEAD)
test "$CODE_SHA" = "$(git rev-parse "$PROJECT_REF^{commit}")"
ROOT=$PWD
BATCH="$(date -u +%Y%m%d-%H%M%Sz)-${CODE_SHA:0:12}"
mkdir -p "results/admin/$BATCH"
printf '%s\n' "$CODE_SHA" > "results/admin/$BATCH/code-sha.txt"
```

已有干净项目只做 fetch、核对指定 ref、detached checkout。原始数据保留原位置；不重复下载、不重算 embedding。不要把本机的 `127.0.0.1` 代理地址复制到服务器。

## 2. 准入检查：来源、工具链和硬件先留档

要求 Linux、GNU GCC/C++20、CMake ≥ 3.24、Ninja、OpenMP、OpenBLAS/LAPACK、Eigen3、nlohmann-json、spdlog；操作工具包括 Bash、jq、GNU time/coreutils、gzip、sha256sum。GNU GCC 15.2 是本机已验证版本；服务器使用其他 GNU 版本时记录差异，并通过下面的验收。

原件校验，必须在仓库根目录执行；不通过就停止，不改 manifest 中的预期哈希：

```bash
set -euo pipefail
jq -r '.retained_files[] | "\(.sha256)  codes/RNSG/\(.path)"' codes/RNSG/source.json | sha256sum -c -
jq -r '.files[] | "\(.sha256)  \(.extracted_path)"' \
  codes/TrieHI/source-manifest.json codes/third_party/OpenViking/source-manifest.json | sha256sum -c -
while IFS=$'\t' read -r file expected; do
  test "$(git hash-object --no-filters "codes/iRangeGraph/$file")" = "$expected"
done < <(jq -r '.files | to_entries[] | [.key,.value] | @tsv' codes/iRangeGraph/source.json)
```

构建不复用其他机器的 `-march=native` 二进制。编译并行度设为 4，实验构建线程另外固定为 16：

```bash
cmake -S codes/common -B build -G Ninja 2>&1 | tee "results/admin/$BATCH/configure.log"
cmake --build build -j 4 2>&1 | tee "results/admin/$BATCH/compile.log"
ctest --test-dir build -R '^native_smoke$' --output-on-failure 2>&1 | tee "results/admin/$BATCH/smoke.log"
{
  date -u
  git rev-parse HEAD
  uname -srmo
  cat /etc/os-release
  lscpu
  grep -E 'Cpus_allowed_list|Mems_allowed_list' /proc/self/status
  free -b
  df -Pk .
  g++ --version
  cmake --version
  ninja --version
  /usr/bin/time --version
  ldd build/rnsg-new
  cmake -LA -N build
} > "results/admin/$BATCH/environment.txt" 2>&1
```

检查三个方法目标的编译命令均含 `-O3 -march=native`，保存 `build/compile_commands.json` 的 SHA256。依赖下载版本与 SHA256 见 `codes/third_party/CMakeLists.txt`；记录服务器包版本或模块清单，批次内冻结。环境文件不得包含 token、私钥或完整环境变量转储。

调度器必须分配至少 16 个 CPU 执行槽；不足时停止，先提交新的配置版本，不静默降线程。一个时刻只运行一个方法及其原生子进程。运行前确认内存、磁盘配额，尤其是三个构建副本、RNSG 的 fvecs 拷贝和 KNN 图；不得把向量矩阵大小当作整个索引的内存预算。

## 3. 数据冻结：服务器现有数据只读，prepare 只做一次

按服务器现有清单定位 WIKI-Dir、ARXIV-Dir，别猜目录或下载第二份。缺少任一数据集就明确列为未测；一个数据集的结果不写成跨数据集结论。两者是否来自不同 embedding 模型，必须看元数据，不能按名称推定。

每个数据集在正式运行前提交以下事实到运行 manifest：

|字段|要求|
|---|---|
|数据身份|名称、版本/来源 URL、原始文件绝对路径、字节数、SHA256|
|向量|实际 N、维度 d、float32、little-endian、embedding 模型与版本；未知项为 null 并写原因|
|查询|查询文件及 SHA256、distinct qid 数、每种 depth 的 scope 行数|
|过滤语义|路径映射 SHA256；scope 来源为 explicit_scopes 或 relevance_LCA；记录空范围和候选数小于 k 的数量|
|预处理|`normalize=1`，base/query 同时单位化，距离为 squared L2；GT 使用 k=10|
|派生数据|prepared 的 base.bin、queries.bin、workload.json、order.u32、dataset.json 的 SHA256|

优先使用显式 scopes，保留空目录和短范围。若只有 anchors TSV，允许使用当前 `--anchors` 路径，但必须标注：它按相关文档 LCA 构造递归 scope，且自动省略没有本目录向量的 non-recursive 行（`prepare.cpp:175–178`）；不得称作完整的递归/非递归配对集合。

正式数据应满足每种 depth 的主队列至少有 1000 个不同 qid；不足则交付 pilot 数据，不能靠重复同一查询补足样本。使用冻结 workload 中全部合格行；任何抽样必须在看结果前固定 qid 清单、选择规则与 SHA256。

显式 scopes 入口如下。变量由服务器清单填写，缺少就停止；`DATASET` 使用 `wiki` 或 `arxiv`。输出目录必须是新目录：

```bash
: "${DATASET:?Set wiki or arxiv}"
: "${BASE:?Set the existing base fvecs or bin absolute path}"
: "${QUERIES:?Set the matching existing query matrix absolute path}"
: "${PATHS_JSON:?Set the complete id/path JSON absolute path}"
: "${SCOPES_JSON:?Set the frozen qid/depth/path JSON absolute path}"
PREP="$ROOT/results/prepared/${DATASET}-$BATCH"
test ! -e "$PREP"
./build/dsq_prepare --base "$BASE" --queries "$QUERIES" --paths "$PATHS_JSON" \
  --scopes "$SCOPES_JSON" --output "$PREP" --k 10 --threads 16 --normalize 1
(
  cd "$PREP"
  sha256sum base.bin queries.bin workload.json order.u32 dataset.json > checksums.sha256
)
```

anchors 变体只替换 `--scopes "$SCOPES_JSON"` 为 `--anchors "$ANCHORS_TSV"`，仍要冻结并校验该 TSV。不要在旧 prepared 目录上重跑 prepare。索引 sidecar 校验 base 路径/大小/mtime，开始构建后不得重写或 touch prepared 文件。

## 4. 参数锁定：构建与查询分开控制

`server.json` 与默认配置的区别是显式构建线程数和 `warmup=0`；默认配置文件不改。统一关闭额外 harness warmup，保留原作者执行器的生命周期。

|项目|本协议设置|
|---|---|
|k / 距离 / 归一化|10 / squared L2 / base 与 query 均 normalize=1|
|构建 / 查询线程|构建请求 16；查询 `--threads 1`，BLAS 线程 1|
|重复|每个数据集 3 次全新构建 b00/b01/b02；每个索引 3 次查询测量|
|seed|harness 记录 0；作者内部 RNG 未受控，不能称为 3 个受控随机种子|
|iRangeGraph 搜索|efSearch 扫描 100、200、400|
|RNSG 搜索|beam_size 扫描 100、200、400；trunc_size=64|
|RNSG 构建|knng_k=128，range_step=1500，ef_max=200；保留作者 rnsg-new 路由|
|OpenViking Exact|M/ef 不适用，结果记录 0；原生串行构建与查询|
|资源上限|每个 build 或 search 命令最长 24 小时，TERM 后最多等待 60 秒|

这是按规模耦合的 iRangeGraph 构建参数，不是 M 与 efConstruction 的完整笛卡尔网格：

|实际 N|M|efConstruction|
|---|---:|---:|
|N ≤ 100000|16|100|
|100000 < N ≤ 1000000|32|200|
|1000000 < N ≤ 2147483647|64|400|

efSearch 与 efConstruction 是不同参数；RNSG 的 beam 也不代表与 iRangeGraph 相同的计算量。本轮固定工程参数，不冒充各方法的最优配置。若需扩网格，先建立协议 v2 和新 batch，不能修改已开始的批次。PE-ONLINE、PE-OFFLINE 不运行。

## 5. 分阶段运行：先验收，再执行三个构建副本

|阶段|执行内容|放行条件|
|---|---|---|
|S0|锁 commit、原件哈希、环境记录、native_smoke|全部成功|
|S1|冻结数据，prepare 与 exact GT 一次|数据/查询模型匹配、GT 宽度与 scope 合法、校验和留档|
|S2|b00：逐方法构建与查询|三臂均完成；raw、sidecar、资源记录完整，结果审计通过|
|S3|b01、b02：用相同 prepared 数据全新构建|只复用输入，不复用前一次索引；不同时运行|
|S4|每个 run 生成发布包，先提交 b00，再补齐 b01/b02|第 7 节契约通过|

S0 已覆盖小型合成端到端验收。当前 prepare 没有 `--limit` 或 `--max-rows`，本协议不虚构小规模截断命令；b00 是首次真实全量运行，不额外重复一次完整构建。数据或源码有问题时停在该阶段，不继续消耗后续副本预算。

对每个数据集执行下面的循环。`PREP` 指向 S1 已冻结的 prepared 目录。不要直接使用 `run.sh` 代替本协议：它把构建与查询合在一个 all 调用，无法独立固定两个阶段的线程参数。

```bash
set -euo pipefail
CFG="$ROOT/codes/common/configs/server.json"
: "${BUILD_NO:?Set 00 first, then 01 and 02 after accepting each previous run}"
case "$BUILD_NO" in 00|01|02) ;; *) echo "Invalid BUILD_NO" >&2; exit 2;; esac
for BUILD_NO in "$BUILD_NO"; do
  RUN_ID="$BATCH-$DATASET-b$BUILD_NO"
  RUN="$ROOT/results/runs/$RUN_ID"
  test ! -e "$RUN"
  mkdir -p "$RUN/build" "$RUN/search" "$RUN/index"
  cp "$CFG" "$RUN/config.json"
  case "$BUILD_NO" in
    00) ORDER=(triehi irangegraph rnsg) ;;
    01) ORDER=(irangegraph rnsg triehi) ;;
    02) ORDER=(rnsg triehi irangegraph) ;;
  esac
  for ARM in "${ORDER[@]}"; do
    EXE="$ROOT/build/dsq_$ARM"
    if [ "$ARM" = rnsg ]; then EXE="$ROOT/build/dsq_rnsg_run"; fi
    COMMON=(--config "$RUN/config.json" --data "$PREP/base.bin" \
      --queries "$PREP/queries.bin" --workload "$PREP/workload.json" \
      --index "$RUN/index/$ARM.index")
    for PHASE in build search; do
      THREADS=16
      if [ "$PHASE" = search ]; then THREADS=1; fi
      CMD=(env OMP_NUM_THREADS="$THREADS" OMP_DYNAMIC=FALSE OMP_PROC_BIND=close \
        OMP_PLACES=cores OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
        "$EXE" "${COMMON[@]}" --mode "$PHASE" --threads "$THREADS" \
        --output "$RUN/$PHASE/$ARM.csv")
      printf '%q ' /usr/bin/time -v -o "$RUN/$PHASE/$ARM.time.txt" \
        timeout --signal=TERM --kill-after=60s 24h "${CMD[@]}" >> "$RUN/commands.log"
      printf ' >%q 2>%q\n' "$RUN/$PHASE/$ARM.stdout.log" \
        "$RUN/$PHASE/$ARM.stderr.log" >> "$RUN/commands.log"
      date -u +%FT%TZ > "$RUN/$PHASE/$ARM.started-at.txt"
      EXIT_CODE=0
      /usr/bin/time -v -o "$RUN/$PHASE/$ARM.time.txt" \
        timeout --signal=TERM --kill-after=60s 24h "${CMD[@]}" \
        > "$RUN/$PHASE/$ARM.stdout.log" 2> "$RUN/$PHASE/$ARM.stderr.log" || EXIT_CODE=$?
      date -u +%FT%TZ > "$RUN/$PHASE/$ARM.finished-at.txt"
      printf '%s\n' "$EXIT_CODE" > "$RUN/$PHASE/$ARM.exit-code.txt"
      test "$EXIT_CODE" -eq 0
    done
    awk -F, 'NR==1 || $7 >= $6' "$RUN/search/$ARM.csv" > "$RUN/search/$ARM.primary.csv"
  done
  "$ROOT/build/dsq_summary" --output "$RUN/search/summary.csv" \
    "$RUN/search/triehi.primary.csv" "$RUN/search/irangegraph.primary.csv" "$RUN/search/rnsg.primary.csv"
  "$ROOT/build/dsq_summary" --output "$RUN/search/all-scopes-summary.csv" \
    "$RUN/search/triehi.csv" "$RUN/search/irangegraph.csv" "$RUN/search/rnsg.csv"
 done
```

每次只执行指定的一个副本。服务器 Agent 先设置 `BUILD_NO=00`，完成 S2/S4 后用同一 BATCH/PREP 设置 `01`、再设置 `02`，重新执行同一命令块；不需要改脚本。不要删除 `test ! -e` 后重跑同一 RUN。交错方法顺序已固定，所有实际启动和结束 UTC 时间写入 manifest。

任一命令非零、timeout、OOM、磁盘满或结果审计失败：立即停止当前数据集的后续副本，提交失败状态和完整日志索引。禁止自动缩 N/Q、降低 M/ef、改 GT、重试到成功后只保留最后一次。修复建立新 commit、run_id，并用 `supersedes_run` 关联旧记录。不要自动删除索引或清空系统 page cache。

## 6. 结果审计：先统一 recall，再按计时边界解释性能

主队列只含 `C=scope_size ≥ k` 的行；上面 awk 的字段位置来自 `common.hpp:356`。完整 raw CSV 同时保留。`0<C<k` 和 `C=0` 分别报告样本数与 available recall；空范围的 available recall=1 不进入主表。RNSG 短范围原始输出含 padding 时单独标注，不能当作真实返回结果补齐 k。

- 三臂使用相同 base/query/workload/GT SHA256，按相同 qid/row/depth 配对核对。recall_fixed_k 为去重 ID 命中数/k；available 的分母为 min(k,C)。GT 为 -1 的补位不计命中。
- 核对原始返回 ID：长度、去重、scope 合法性。RNSG 包装层会过滤非法/重复 ID，审计必须回看 `rnsg.index.raw` 中的原始 ID JSON，不能只看包装层 CSV。C≥k 时的非法 ID 直接判该 run 无效。
- 递归和非递归分别报告，候选规模同时留档；不把两者混成一个均值。候选数建议分桶为 0、1–9、10–99、100–999、1000–9999、≥10000，以 raw CSV 复核。
- `dsq_summary` 只在单一 dataset、单一 build 副本内使用。它没有 dataset/run_id 分组键；禁止把多个数据集或 b00/b01/b02 直接混进一次 summary 调用。跨副本报告使用三个副本各自的均值计算 mean 与样本 std（ddof=1），不把同一索引的重复查询当作独立构建样本。
- summary 的 n 是包括重复测量的观测行数，不能写成不同查询的数量 Q；Q 从冻结 workload 的 distinct qid 单独计算。

|项目|允许的报告口径|
|---|---|
|OpenViking Exact|原生目录过滤＋exact；不命名为论文 PG/IVF ANN 复现|
|iRangeGraph / Exact 时延|已有逐查询 resolve/search/total，可报告该边界下的均值和分位数|
|RNSG 时延|原生按 depth/beam 整批平均；不从重复填入的均值伪造逐查询分布或 p95/p99|
|QPS|在各自明确的计时边界内算；当前不同边界的 native QPS 不做跨方法冠军或加速倍数|
|构建|原生 build_s 分别记录；RNSG 包含 knng+build 子进程加载，不能当作同口径纯构建对比|
|外部资源|GNU time 文件记录完整命令 wall time 和其报告的 max RSS；含包装、加载与进程生命周期，不标成 ANN-only 时间；后代最大 RSS 不当作并发进程 RSS 总和|
|缺失数据|用 null/空值并说明来源；没有测量的 p95/RSS 不能填 0|

分离模式下，构建指标只读 `build/<arm>.csv.build.json`。查询 CSV 的 build_s 可能是 0，build_threads 反映本次查询调用参数，不代表索引构建线程上限；构建参数与时间必须链接到 build 记录。RNSG 包装进程 RSS 不能替代作者进程内存。

本批次输出统一 recall、每个原生执行器的性能曲线及工程资源记录；计时边界未对齐前，不输出统一 ANN 性能排名。数据不足或 embedding 来源未知时如实标为工程结果。论文对齐状态固定为 not_assessed，除非另有论文表号和同口径评测证据。

## 7. 数据提交：Git 放小型证据，服务器保留原件

每个 RUN 发布到 `results/published/<run_id>/`，只允许下表文件；原始数据、prepared 矩阵、query 向量、路径大 JSON、索引、graph、labels.json 不进 Git。单文件上限 **5 MiB**，单次结果提交新增证据总量上限 **50 MiB**；超限保留服务器 artifact，只提交位置、字节数和 SHA256，不用 git add -f 或拆成伪装文本。

|文件|内容|
|---|---|
|manifest.json|下文规定的运行身份、状态、参数、计时语义和 artifact 可用性|
|config.json|本次实际配置，逐字复制 RUN/config.json；参数不能只写在报告里|
|dataset.json|prepared 元数据的小文件副本；原始/派生文件 SHA256 另列 manifest|
|environment.txt|S0 的工具链、CPU/NUMA/线程分配、内存和库版本记录|
|commands.log|实际 argv、执行顺序；另在 manifest 留 UTC 开始/结束和退出码|
|resources.txt|三方法 build/search 的完整 GNU time 文本，逐段标明阶段和方法|
|build-metrics.json|三个 build/*.csv.build.json 的原始内容，按方法装入对象，不替换指标含义|
|summary.csv / all-scopes-summary.csv|当前 run 的主队列/全队列汇总，保留原字段名|
|triehi.csv.gz / irangegraph.csv.gz / rnsg.csv.gz|完整统一 raw CSV，使用 gzip -n，不只有挑选后的曲线点|
|artifacts.csv|原始日志、原生 RNSG CSV/ID、GT、order、索引等的位置/URI、字节数、SHA256、保留策略|
|checksums.sha256|发布目录中其他文件的 SHA256，排除本文件自身；上传后在另一个干净 checkout 复核|
|report.md|完成/失败结论、实际 N/d/Q、参数、每个数值的文件/列/过滤规则，以及未测项目|

manifest.json 必需键：`schema_version=1`、`protocol=server-v1`、`run_id`、`batch_id`、`dataset_id`、`build_no`、`code_commit`（完整 SHA）、`config_sha256`、`input_checksums`、`prepared_checksums`、`query_counts_by_depth`、`scope_source`、`normalized`、`metric`、`k`、`methods`、`build_thread_limit_by_method`、`query_threads=1`、`requested_seed=0`、`native_rng_controlled=false`、`method_order`、`cache_policy=natural_no_eviction`、`timing_scope_by_method`、`started_at_utc`、`finished_at_utc`、`exit_codes`、`status`、`evidence_tier`、`raw_availability`、`artifact_index_sha256`、`paper_alignment=not_assessed`。

status 只取 completed/failed/timeout/oom/invalid；evidence_tier 为 pilot 或 formal，样本量不足或来源未核实的运行使用 pilot。未知观测填 null 加说明，不能编数。线程字段记配置的并行上限，不冒充已观测的同时活跃线程数。

大件和完整原生日志在服务器保留原路径或带校验和的 archive。只有服务器本地副本时 `raw_availability=server_only`，不得称为已异地备份；有实际可访问的外部副本才记录 URI 和 mirrored。交接验收前不删除原始日志/GT/索引。失败 run 也提交 manifest、commands、resources、artifact 索引和报告，缺失的成功结果不补造。

提交前检查：只包含允许文件、无 symlink/密钥、单文件与总量限额、gzip 可解压、SHA256 全通过、三臂数据身份相同。设完整 workload 有 R 行，raw CSV 数据行数应为 TrieHI 的 3R、iRangeGraph/RNSG 各 9R；按 depth 分组检查同样的倍数，并验证 `(row,ef,repeat)` 无缺失或重复。主队列按相同输入 C≥k 规则筛选，不按召回结果挑查询。修改过数据、源码或参数的运行不能继续沿用旧 run_id。

结果推送使用独立 `results/<batch_id>` 分支，基于冻结 CODE_SHA；不直接改 main。若由 omp 提交，使用 selective commit，只选择本批 `results/published/<run_id>/`，脚本生成文件须逐项 take；人工提交也只选这一准确清单，禁止 git add .。推送普通非 force push，报告分支名和结果 commit SHA；main 的合并由项目负责人审阅。

## 8. 给服务器 Agent 的执行指令

按本文件 S0→S4 执行，PROJECT_REF 使用交接消息中的完整 SHA。先汇报实际数据路径、N/d/Q、scope 来源和资源分配，再启动真实数据 b00；每完成一个 run 立即提交发布证据。默认不扩参数、不改作者代码、不运行 PE，也不补造 TrieHI PG/IVF。遇到准入或审计失败就提交失败事实与日志索引，停止该数据集后续任务。交接回复必须包含 code/result commit、数据校验和、已完成阶段、三个方法的实际状态，以及 artifact 在何处；没有执行的步骤明确写未执行。

## 依据

- 数据与 GT：`codes/common/prepare.cpp:103–212`；规模档位：`codes/common/common.hpp:263–279`。
- CSV 与计时：`codes/common/common.hpp:350–383`；汇总分组：`codes/common/summary.cpp:36–92`。
- 原生执行边界：`codes/common/rnsg_run.cpp:61–118`、`codes/TrieHI/benchmark.cpp:122–137`。
- 原仓库身份：各方法 source.json / source-manifest.json。本文没有据此转述论文实验数字。
