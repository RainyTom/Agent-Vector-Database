# 目录作用域的第二层：路径 DAG、别名边与谓词族

| 项 | 值 |
|---|---|
| 基线 | `doc/triehi-report.md`（TrieHI 论文与 OpenViking 实现对照）；`paper/2606.16903.md` |
| 范围 | TrieHI 模型边界修正；下层 ANN 的谓词相关性分析；scope 谓词族的评测口径 |
| 结论 | TrieHI 的 DAG 化只解决元数据；ANN 层要按**谓词族**设计，而不是按单谓词或完全无关 |
| 标注 | `[推断]` = 未实测的推断；`[未验证]` = 缺数据；直接引用的数字给出处 |

## 0. 结论先行

1. **树假设只在 inode 层成立。** Linux/macOS 的 `link(2)` 对目录返回 `EPERM`，NTFS 不支持目录硬链接；符号链接、junction、bind mount、文件硬链接打破的是"路径唯一"，所以 DAG 在**路径/条目层**，不在 inode 层。
2. **元数据层能推广，但写协议变了。** `Inc` 变成 DAG 上的可达性不动点；折叠闭包会把"删一条链接"变成递减可达性（删边后目标可能仍可达），TrieHI 的 `A⁻/A⁺` 直接失效。推荐边表 + 查询时展开，不物化闭包。
3. **TrieHI 只产出候选位图，不改变下层 ANN 的成本。** 真正的瓶颈是"在低选择性集合 $S$ 内做 kNN"：全局图 + 位图在 $s$ 很小时候选供给枯竭（ACORN-1 在 $s=0.1\%$ 时 100% 查询不足 $k$，RACORN 表 I）。
4. **过滤索引按"建时知道什么谓词"分三类**：P-specific（每谓词一份索引）、F-specific（一个谓词族，实例无关）、P-agnostic（任意谓词）。"谓词相关"主要是前两类；目录作用域属于 F，不是 P。
5. **目录作用域是可归约的族**：树 → laminar；DAG → union-closed，tree cover 给 $m$ 段。DFS 线性化后，子树谓词就是 1D 区间，range-filtered ANN（iRangeGraph/SeRF 类）原则上可用；剩下的真问题是动态（relabel）、别名（$m$ 段）、内聚度与 ACL 回退。
6. **研究目标不是"再造一个谓词无关索引"**（任意子集最坏情形退回线性扫描 `[推断]`），而是"**一个索引服务整个 scope 谓词族，且对族内最坏实例有界**"：scope-aligned 分区 + $m$ 段执行器 + planner。
7. **拷贝成本要单独算**：range graph 的层复制是 $O(nd\log n)$（每个 item 每层一次），DAG 展开再乘路径重数 $k$（可指数）；命名空间层级把它降到 $O(n t_{\text{hot}}d)$，$t_{\text{hot}}$ 可选。不要把"能展开成树"当成"应该展开"。

---

## 1. 模型边界：inode 树，路径 DAG

TrieHI 的定义默认两件事：一条路径唯一确定一个对象；因此 scope 是一个子树。真实文件系统只保证前者的 **inode 版本**，后者不成立。

- **目录的 inode 图仍是树**：每个目录只有一个真实父。POSIX 允许实现拒绝目录硬链接，Linux/macOS 实际拒绝；NTFS 不支持目录硬链接。
- **打破"一路径一对象"的是别名**：符号链接、Windows junction / reparse point、bind mount（`..` 在挂载点处按挂载命名空间解析）、文件硬链接、快照、大小写不敏感与 Unicode 归一。它们让**路径图**变成 DAG。
- 所以"一个目录挂在多个父下"在 inode 层是假命题；在路径层它是别名边。两者查询侧代价相同（scope 并上目标），写协议完全不同：别名是"加/删一条边"，不是"改一个父指针"。

| 边 | 方向 | 闭合性 | 查询侧 | 写侧 |
|---|---|---|---|---|
| 包含 `dir → child` | 祖先看到全部后代 | 上闭 | 子树 / 区间 | 重挂 + 改祖先聚合 |
| 别名 `entry → target` | 只有源路径的祖先看到目标；目标的真实祖先不变 | **不闭合** | scope 并上目标 scope | 加/删一条边；**不要**物化闭包 |
| 授权 `principal → object` | 任意 | 无 | 位图 / 复制 | 成员变更 $O(1)$ |

形式化（follow 语义）：

$$
\mathrm{Reach}(v)=\mathrm{Local}(v)\cup\!\!\bigcup_{e=(v,w)\in E_c\cup E_a}\!\!\mathrm{Reach}(w),
\qquad
\mathrm{Scope}(p)=\bigcup_{v\in\rho(p)}\mathrm{Reach}(v)
$$

$\rho(p)$ 是路径 $p$ 解析出的节点集合（别名使它多值）。$|E_a|=0$ 时退化为 TrieHI 的 `Inc` 不变量；$|E_a|>0$ 时它是 DAG 上的可达性不动点。**式子不变，闭包与去重变了。**

四个必须写死的语义开关：

| 开关 | 取值 | 影响 |
|---|---|---|
| follow | nofollow / follow | nofollow 下路径图是树，TrieHI 精确；follow 下是可达性 |
| 返回粒度 | 条目（路径）/ 对象（inode/内容） | 决定标签重数与去重口径 |
| 递归 | 子树 / 仅直接子项 | 非递归只在"直接子项"层生效 |
| 快照 | live / point-in-time | 链接在 crawl 与 query 之间变化时结果不同 |

两个直接后果：

1. **路径字符串不再是稳定的 scope 键。** 加/删一条别名边会改变所有"解析时经过它"的路径的 scope，而路径字符串不变。按路径缓存 scope 的命中率随 link churn 下降；"scope 是可复用对象"只在键 = 解析后的节点集合时成立。
2. **折叠别名边会变成递减可达性。** 树里 MOVE 能按 $A^-/A^+$ 直接增删，因为目标只有唯一父；别名图里目标可能经另一条路径仍可达（菱形），删边不能从祖先聚合里减掉，需要引用计数或重算。TrieHI 的更新协议在这里失效。

### 1.1 方案：树层不动，别名做覆盖层

不要为了链接把整个索引改成 DAG。树层保留 TrieHI / 区间标签（负责 nofollow 与规范位置），别名作为**边表 + 查询时展开**：

$$
\mathrm{Scope}(p)=\mathrm{Inc}_{tree}(p)\;\cup\bigcup_{e\in E_a(\mathrm{subtree}(p))}\mathrm{Scope}(e.\mathrm{target})
$$

- 源码子树里的别名边集合，本身又是一次"子树聚合"——同一套结构复用两层。
- 插入/删除一条边 = 只改**源路径祖先**上的边集合，$O(|Anc(source)|)$；**不需要**碰目标的祖先，也不需要可达性引用计数。
- 删边永远安全：目标若还有另一条路径可达，查询时的并集自然保留它；若没有，它自然消失。
- 代价落在查询：$O(|E_a(\mathrm{scope})|+\sum|L(\mathrm{target})|)$。根查询会枚举全部别名，但根查询本来就不需要 scope 剪枝。

这是对"$A^-/A^+$ 在 DAG 上不成立"的直接回答：**不物化闭包，就不需要递减可达性。**

三种物化程度，按 link churn 选：

| 策略 | 每对象标签 | 插入边 | 删除边 | 查询 | 适用 |
|---|---|---|---|---|---|
| **懒展开（推荐）** | 1 | $O(\lvert Anc(source)\rvert)$ | $O(\lvert Anc(source)\rvert)$ | 别名子树的并 | 真实 FS（链接稀疏且会变）`[推断]` |
| **闭包折叠** | 1 | $O(\lvert Anc(source)\rvert\cdot\lvert L(target)\rvert)$ | 引用计数 / 重算 | $O(1)$ | 只读快照、热 scope |
| **路径多重集** | $k$ | $O(1)$ | $O(1)$ | $k$ 次查找 + 去重 | 文件级硬链接多、目录别名少 |

**$k$ 不是硬链接数**：目录别名会让目标子树里每个对象的路径重数相乘，$k$ 可以爆炸。目录别名只能走"折叠/展开"，不能走路径多重集；文件别名（$k=\mathrm{nlink}$）才适合多重集。

### 1.2 连续性

- **目录别名**（symlink/junction 到子树）：目标 scope 本身就是规范序里的区间 → $m$ 段连续扫描，不复制、不 gather。
- **文件别名**（硬链接/文件 symlink）：目标是单个叶子，落在别的子树 → 每次查询 $k$ 次单点 gather；$k$ 小可忽略。
- **一个对象不可能在两个位置都连续**：要两份 scope 都连续就得复制向量（或 PQ 码）；不复制就只能"主位置连续 + $k$ 次间接访问"。
- 查询 `/` 或同时包含源与目标时，同一对象会从两条路径被扫到；去重 $O(|R|)$，与结果集同阶。

---

## 2. 下层 ANN：谓词无关为什么在低选择性下退化

TrieHI 的 scope 解析只占端到端 0.1–1%（`doc/triehi-report.md` §3 与论文 Table IV）；剩下的是"给定候选集合 $S$，在 $S$ 内做 kNN"。这一步的选择只有三种：

- **in-filter**：在图上遍历，只把通过谓词的节点放进候选队列。ACORN-1 的 $|\mathrm{expand}(u)|\to 0$（$s$ 下降）→ 候选队列枯竭、返回不足 $k$ 条。RACORN 表 I 实测：$s=0.1\%$、$k=100$ 时 100% 查询不足 $k$，recall 0.003–0.005（arXiv:2607.00768）。
- **HNSW + 位图**：每个访问节点都算距离，队列不枯竭，但要访问约 $\mathrm{ef}/s$ 个节点才凑满 $\mathrm{ef}$ 个通过的；$s$ 小则尾部放大。
- **pre-filter**：先物化 $S$ 再精确检索；$S$ 小且能免费获得时最快，$S$ 大或要扫描时退化为全扫。

所以"谓词无关"不是没有代价：它把成本转移到候选供给或过采样上。**任意子集的最坏情形只能退回 $O(|P|)$ 扫描（或为指数多个 $P$ 预物化答案）`[推断]`；近似只改善常数与尾部，不改变量级。** 要跨族可证明地高效，必须利用谓词族的结构。

---

## 3. 三类谓词知识，目录作用域在哪一类

| 类别 | 建时知道什么 | 例子 | 任意 $P$ | 低选择性 |
|---|---|---|---|---|
| **P-specific** | 一个具体谓词实例 | 每租户/每角色/每 scope 一份分区；RBAC 复制（Honeybee/Veda） | 否 | 好 |
| **F-specific** | 一个谓词族 $F$，不知道实例 | iRangeGraph/SeRF/DIGRA/Filtered-DiskANN（区间/标签）；scope-aligned 分区（子树） | 只对 $F$ | 好，若数据内聚 |
| **P-agnostic** | 不知道谓词 | HNSW+bitmap、ACORN/RACORN、post-filter | 是 | 退化（$\mathrm{ef}/s$、队列枯竭） |

目录作用域属于 **F-specific**：

- 树（无链接）：$F$ = 全部子树，**laminar**。任意子树可用 1 个区间表示，索引按树序组织即可，**不需要知道查询哪个子树**。
- DAG（有链接）：$F$ = 可达性集合，**union-closed**，不再 laminar。tree cover 给每个节点 $m$ 段区间；$m$ 随重链增长。
- 任意 ACL 集合：不属于任何有结构族，只能 P-specific 复制或 P-agnostic 位图。**目录作用域与 RBAC 必须分层**：前者是族成员，后者是例外。

ACORN/RACORN 标题里的 "predicate-agnostic" 是"任意谓词都能跑"，不是"对任意谓词都高效"；它没有族级保证。反过来，iRangeGraph/SeRF 这类索引是"族相关、实例无关"：建一次，回答该族的任意区间。**这正是目录作用域应该站的位置。**

---

## 4. 把 scope 族归约成 1D：DFS 线性化

树包含谓词可以写成先序区间：$u$ 是 $v$ 的祖先 $\iff \mathrm{tin}(u)\le\mathrm{tin}(v)\le\mathrm{tout}(u)$。于是：

- 递归 scope = `tin ∈ [tin(p), tout(p)]` 的一次范围过滤；
- 非递归 scope = `tin == tin(p)`；
- 目录别名 = 目标子树的区间（$m$ 段）；
- 文件别名 = 单点区间。

这意味着 range-filtered ANN（iRangeGraph/SeRF 类，按过滤属性建层次图/段图）**原则上可以直接用**：把过滤属性换成 `tin`，任意子树就是一个区间，建一次索引服务整个子树族。它的代价是存储 $O(nd\log n)$（iRangeGraph §2.2：每个对象在每层出现一次、每层最大出度 $d$）和 relabel 成本，但谓词侧不再需要为每个 scope 重建。

| 设计 | 谓词族 | 查询 | 存储 | 更新 | 主要风险 |
|---|---|---|---|---|---|
| DFS 区间 + range index | 树/森林的子树（+ $m$ 段别名） | 区间下降 | $O(nd\log n)$ | MOVE 要 relabel 或 order-maintenance | 顺序是命名空间，不是向量几何 |
| scope-aligned 分区（目录=分区） | 同上 | 下钻节点 | $O(N)$ + 每节点索引 | 局部重建 | 节点内不内聚时剪枝失效 |
| 全局图 + 位图 | 任意 | $\mathrm{ef}/s$ | $O(N)$ | 无 | 低选择性尾部 |

### 4.1 拷贝成本：层复制 × 路径重数

记 range graph 的出度为 $d$（iRangeGraph 论文记作 $m$），scope 的 tree-cover 段数为 $m$。两个独立的拷贝源：

1. **层复制（range graph 自身）**：segment-tree 式索引把每个 item 放进每一层一次。iRangeGraph §2.2 明确：每个对象在每层出现一次、每层最大出度 $d$，空间 $O(nd\log n)$。纯树、无别名也要付这份。
2. **路径复制（DAG 展开）**：把 DAG 按路径展开成树，item 的副本数 = 路径重数 $k$；$r$ 个菱形有 $2^r$ 条路径。展开后再建 range graph，成本是 $O(knd\log n)$。

算术（$n=1.94$M，$\log_2 n\approx21$，$d=16$，边 ID 4B，$k=10$；向量全局共享 7.9 GB）：

| 结构 | 索引边存储 | 备注 |
|---|---|---|
| 规范序 + range graph（树） | $nd\log n\cdot4B\approx2.6$ GB | 层复制，$\log n$ 固定 |
| DAG 展开 $k=10$ + range graph | ~26 GB | $k$ 可指数 |
| 命名空间层级，全层物化（$t\approx12$） | $ntd\cdot4B\approx1.5$ GB | 层数 = 树深，扇出 = 目录子数 |
| 命名空间层级，仅叶子 | $nd\cdot4B\approx124$ MB | 查询要扫子树 |

数字是算术不是实测 `[推断]`；$d=16$、4B/边、$t=12$、向量共享是假设。量级结论：**DAG 展开的 $k$ 是唯一可能指数爆炸的因子；层复制是多项式、可调的。**

而且拷贝不均匀：共享子树里的 item 会被反复复制，尾部远差于均值；只报平均空间会低估。层级索引的关键是**共享**——一个子树在层级里是一个节点，被多个别名引用；展开/按 scope 物化则是整棵子树的副本。

树覆盖给出另一条路：item 仍只有 1 个规范位置，DAG 的代价变成节点标签的 $m$ 段，不是 item 的 $k$ 份拷贝。$m$ 单节点最坏 $O(|V|)$（总索引最坏 $O(|V|^2)$），真实别名图通常个位数 `[推断]`；$k$ 可以是指数。这是"展开 vs 区间标签"的本质差别。

**对 laminar 族，range graph 还是过度设计。** 子树在命名空间层级里是**一个节点**；在 range graph 里是 $O(\log n)$ 个 canonical 段。查询上，前者一次节点查找，后者 $O(\log n)$ 段合并。存储上，前者层数 = 树深 $t$、扇出 = 目录子数（多分支 → 层少），后者固定 $\log n$ 层。iRangeGraph 自己的 future work 也指出"多分支树减少层数可降内存"——命名空间层级正好是那棵多分支树。

| 设计 | item 副本 | 子树查询 | 别名 | 更新 |
|---|---|---|---|---|
| DAG 展开 + range graph | $k\cdot O(\log n)$ | $O(\log n)$ 段 | 已展开 | 展开结构重建 |
| 规范序 + range graph | $O(\log n)$ | $O(\log n)$ 段 | $m\cdot O(\log n)$ 段 | relabel |
| 命名空间层级，仅叶子物化 | 1 | 下钻 + 扫子树 | $m$ 个节点 | 局部 |
| 命名空间层级，按层物化 | $O(t_{\text{hot}})$ | 1 个节点 | $m$ 个节点 | 局部重建 |

**没有零拷贝又 $O(1)$ 查询的方案；区别是拷贝因子是否可控。** 展开的因子是 $k$（可指数），range graph 的因子是 $\log n$（固定），层级物化的因子是 $t_{\text{hot}}$（你选）。所以对目录作用域：层级骨架 + 选择性物化；range graph 只留给非层级属性（时间、价格）的区间查询。

这些设计不是互斥：热/静态 scope 用前两种，任意 ACL 用第三种，小 $S$ 直接精确扫描。

**内聚度是隐藏变量。** 命名空间顺序与向量分布无关：一个目录里的向量可能横跨整个空间。若内聚度低，按 scope 分区只是把全局搜索切成很多小全局搜索，剪枝收益归零。scope-aligned 设计必须在节点内加学习分区（k-means/IVF），并用内聚度指标（within-scope kNN 距离 / 全局）预测收益，而不能只看 $|S|$。

---

## 5. 执行器与 planner

```mermaid
flowchart LR
  P["path p"] --> R["resolve (BFS + visited set)"]
  R --> S["scope: tree intervals + alias targets"]
  S --> PL{"planner"}
  PL -->|"small S"| E0["exact / PQ SIMD scan"]
  PL -->|"aligned, cohesive"| E1["scope-aligned partition / DFS range index"]
  PL -->|"arbitrary ACL"| E2["global graph + bitmap"]
  E0 --> D["dedupe by object id"]
  E1 --> D
  E2 --> D
```

| 级别 | 条件 | 机制 | 失效 |
|---|---|---|---|
| 0 精确扫描 | $\lvert S\rvert\le 10^4$–$10^5$ | PQ/RaBitQ 码 SIMD | $S$ 大 |
| 1 对齐分区 | $10^5<\lvert S\rvert\le 10^7$，内聚 | 沿命名空间层级下钻；$m$ 段并集 | 内聚度低 |
| 2 全局图 + 位图 | 任意 ACL，$s$ 不太小 | ACORN/RACORN | $s<0.1\%$ 尾部 |
| 3 复制 | 热点 scope、有存储预算 | 每 scope 一份索引 | 存储 $\times$ scope 数 |

planner 的输入：$|S|$、$m$、深度、内聚度、churn、存储预算。输出是级别与预算，不是单一索引。评测必须报 planner 的**族内最坏情形**，而不是平均。

---

## 6. 评测：按谓词族，而不是几条 query

- **族采样**：所有深度的子树（或分层采样），按 $|S|$ 对数分桶；加对抗样本（深、低选择性、别名密集）。不要只报 456 条手选 query。
- **指标**：recall@k、p50/p99、访问节点数、距离计算数、谓词评估数、内存；分开展示"解析 / ANN / 端到端"三层。
- **基线**：精确扫描（下界）、每 scope 索引（上界）、全局 HNSW+bitmap、ACORN/RACORN、scope-aligned、DFS range index。
- **等 recall 或等 deadline 比**，不要等 ef 比；HNSW 的 ef 是离散档位，低 recall 目标的加速比可能来自对手没有更小档。
- **去重口径写死**：recall 的分母是对象还是条目？重复结果算不算命中？否则同一实现能报出两个数。
- **外部效度**：WIKI-Dir 是把分类 DAG 压成树，没有真实链接；用它评测 follow 语义等于没测。

---

## 7. 未决问题

1. **$k$ 与 $\lambda$ 的分布**：真实 workload 的每对象路径重数、每目录链接数、被别名子树规模；pnpm/Nix 与普通仓库的差异决定懒展开 vs 折叠。
2. **懒展开 vs 闭包折叠的交叉点**：给定 $\lambda$、churn、查询分布，比较"每次查询并别名子树"与"建时折叠 + 引用计数"的总成本与 P99。
3. **内聚度的预测力**：within-scope kNN 距离能否预测 scope-aligned 剪枝的收益；阈值是多少。
4. **$m$ 段执行器**：$k$ 路有序归并 vs 位图并集；$m$ 大到多少退化成位图。
5. **动态 relabel**：order-maintenance 标签 vs 块搬移；标签在向量 payload 里时的写回成本。
6. **ACL 回退**：scope 不是族成员时 planner 必须切到 P-agnostic，此时没有族级保证——这也是 RBAC 与目录作用域必须分层的原因。

---

## 8. Range search 谱系：从 1D 段图到图谓词

> 这一节补 range-filtered ANN 主线，不局限 iRangeGraph。数字与性质取自各文摘要/引言；未读全文的标"摘要级"，不当作实测。

### 8.1 四条路线

| 工作 | 谓词 | 索引结构 | 关键性质（摘要级） | 动态 |
|---|---|---|---|---|
| SeRF（SIGMOD'24） | 单属性全序范围 | segment graph | 把每区间一索引的 O(n²) 方案压到平均 O(n log n)，索引成本降 Ω(n) | 静态 |
| iRangeGraph（2024） | 单/多属性范围 | elemental graphs | 空间 O(nd log n)，每对象每层一次；比理想专用索引慢 <2× | 静态 |
| UNIFY（PVLDB'24） | 单属性范围 | SIG / HSIG | 任意段组合的 PG 是子图；HSIG hybrid 查询 O(log n) | 静态 |
| ESG（2025） | 单属性范围 | elastic graphs | 子范围降到 ≤2，去掉 O(log n) 查询开销；1.5–6× | 静态 |
| WoW（2025） | 单属性范围 | window graphs | 增量构建；建索引 4.9× 快、0.4–0.5× 大小 | 增量插入 |
| Dynamic Segment Graph（PVLDB'25） | 单属性范围，流式 | dynamic segment graph | 插入期望 O(log \|D\|) 新边；压缩 O(\|D\|²) 的 HNSW 集合 | 动态 |
| RNSG（PVLDB'26） | 单属性范围 | 单张 RRNG | 单调可搜索 + 结构遗传；单图、紧凑 | 静态 |
| DIGRA（SIGMOD'25） | 单属性范围 | 动态多叉树 + 局部 ANNS | 查询/更新/构建/质量折中；lazy weight 更新 | 动态 |
| KHI（2026） | 多属性范围 | 属性划分树 + 节点 HNSW | skew-aware split，树高 O(log n) | 静态 |
| RaG-Tree（2026） | 多属性范围 | R-tree + partition-aware HNSW | 利用属性相关性与属性-向量相关性 | 静态 |
| Grant（2026） | 多属性范围 | 框架，任意 ANNS | 亚线性搜索时间；不依赖历史 workload | 静态 |
| DLH（2026） | 图距离范围（≤d） | distance-aware labeling + Bloom | 吞吐 +70.3%，recall >98.5% | 静态 |
| EMA（2026） | 混合数值/类别 | 图 + 边 Markers | 吞吐 1.2–28×；更新后 ~98% | 动态 |

四条路线：

- **A. 段分解**（SeRF / iRangeGraph / UNIFY / ESG / WoW / Dynamic Segment Graph）：任意范围拆成 $O(\log n)$ 个 canonical 段，每段一个图；查询在子图上搜索再合并。优点是不为每个范围建索引；代价是层复制与查询合并。
- **B. 单张 range-aware 图**（RNSG / DIGRA）：让一张图的任意范围诱导子图都可用，避免多份索引。RNSG 用"结构遗传"证明子图仍是 RRNG；DIGRA 用动态多叉树 + lazy weight 支持更新。
- **C. 属性空间划分 + 局部图**（KHI / RaG-Tree / Grant）：多属性范围；树负责属性剪枝，节点挂 HNSW/局部图。Grant 是框架层，不绑定具体 ANNS。
- **D. 图谓词与通用过滤**（DLH / EMA / Filtered-DiskANN / ACORN）：DLH 把谓词变成"过滤图上距离 ≤d"；EMA 支持混合属性 + 动态更新；Filtered-DiskANN/ACORN 是标签/任意谓词基线。

### 8.2 对目录 scope 的含义

1. **A/B 都建立在属性的全序上**（SeRF 摘要明确写 "domain has a total order"）。目录 scope 是偏序。DFS 线性化能把子树变成区间，但索引层级随之变成命名空间树：子树 = 1 个节点，不是 $O(\log n)$ 个 canonical 段；A 类的层复制在层级索引里变成树深 $t$ 的层数。§4.1 的拷贝成本就是这条路的账。
2. **最值得迁移的是"任意 scope = 若干 canonical 节点的并"与"单图/子图"**。SIG/HSIG 的"任意段组合是子图"、RRNG 的"结构遗传"，对应目录 scope 的"任意 reachability scope 是 tree-cover 的 $m$ 段/子图"。但它们的范围由标量定义；reachability 版本没有现成证明 `[推断]`。
3. **动态工作的更新模型不同**。DIGRA / Dynamic Segment Graph / WoW / EMA 更新的是向量插入或属性值；目录链接变更改的是整棵子树的 reachability。期望 $O(\log |D|)$ 新边的界不能直接搬到 relink；relink 的代价是祖先集大小（§1/§4.1）。这是一个独立问题。
4. **多属性划分最接近"多个 scope"**，但那是合取（range ∧ range）；目录 scope 是析取（subtree ∪ subtree）。树本身编码了属性相关性，KHI/RaG-Tree 的划分树对目录场景的增量有限；缺的是每节点局部 ANN 与别名节点的合并/去重。
5. **DLH 是最近的图谓词基线**：距离 ≤d vs 无界 reachability；标签是距离感知的，不是区间/可达性标签；静态图假设也要改。可以用来做 DAG scope 的对照，但不是直接解。

结论：range search 提供了成熟工具箱（段分解、单图子图、动态更新、多属性划分），但目录 scope 需要**偏序索引**；可借的是"canonical 节点并集"与"单图/子图"，不能借的是全序假设与数值段树。

RBAC/属性过滤/邻居选择的详细调研见 `doc/rbac-attribute-and-neighbor-selection.md`。

---

## 参考

- Wang et al., *Directory-Aware Query and Maintenance in Vector Databases*, arXiv:2606.16903；本仓 `paper/2606.16903.md`、`doc/triehi-report.md`。
- Kim, Choe, *RACORN: Robust Predicate-Agnostic Filtered Vector Search under Extreme Selectivity*, arXiv:2607.00768（表 I：$s=0.1\%$ 时 ACORN-1 100% 查询不足 $k$）。
- iRangeGraph, arXiv:2409.02571（range-filtered ANN；空间 $O(nd\log n)$）。
- SeRF, SIGMOD 2024, DOI 10.1145/3639324。
- UNIFY, PVLDB 2024, DOI 10.14778/3717755.3717770；arXiv:2412.02448。
- ESG, arXiv:2504.04018。
- WoW, arXiv:2508.18617。
- DIGRA, SIGMOD 2025, DOI 10.1145/3725399。
- Dynamic Range-Filtering ANN（dynamic segment graph），PVLDB 2025, DOI 10.14778/3748191.3748193。
- RNSG, PVLDB 2026, DOI 10.14778/3828612.3828636；arXiv:2603.12913。
- Window Filters, arXiv:2402.00943。
- KHI, arXiv:2602.15488。
- RaG-Tree, arXiv:2608.01255。
- Grant, arXiv:2610.11563。
- DLH, arXiv:2607.00727。
- EMA, arXiv:2606.00734。
- Filtered-DiskANN, WWW 2023, DOI 10.1145/3543507.3583552。
