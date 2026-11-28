# Range Search 两篇代表作分析：iRangeGraph 与 RNSG

> 目标：为「目录树 DFS 序 → 1D 区间 → range-filtered ANN」这条映射路线选定与评估执行器。
> 本文件只做机制分析与映射推演，**不含实验**。原文中文译本：`paper/2409.02571-cn.md`、`paper/2603.12913-rnsg-cn.md`（Index-Translate-2B 自动翻译，公式/表格以原文为准）。
> 关联：`doc/directory-scope-dag-ann.md` §4（DFS 线性化与拷贝成本）、§8（range search 谱系）。

## 1. 映射背景：目录 scope 如何变成 range search

对树形目录做前序遍历（DFS），给每个目录节点编号 `tin/tout`，则：

| 目录 DSQ | 区间检索形式 |
|---|---|
| 递归 scope(p) | `tin ∈ [tin(p), tout(p)]` —— **一个区间** |
| 非递归 scope(p) | `tin = tin(p)` —— **单点（长度 1 的区间）** |
| 双层级（ARXIV subject + time） | 两个独立属性轴，各自一棵树、一个 DFS 序 |
| 多归属条目（多 category / 别名 / 硬链接） | 一个条目多个 tin → **m 段区间的并** |
| MOVE（子树换父） | 子树的 DFS 序是**连续块**：删除 + 插入两次块搬移，或换 order-maintenance 分数标签 |

关键前提：**属性轴由目录拓扑派生，不是应用自带的数值属性**。这带来两个原文不需要面对的问题：(a) MOVE/relabel 会让 tin 失效；(b) 多绑定条目有多个 tin。两篇论文都不处理这两点——这正是我们场景的差异所在。

## 2. iRangeGraph（arXiv:2409.02571，SIGMOD'25，NTU）

### 机制

- 索引：**段树（segment tree）分层**，共 `O(log n)` 层；第 `i` 层把有序域 `[1,n]` 切成 `2^i` 个互不重叠的段，**每段建一个基于 RNG（相对邻域图）的"元素图"（elemental graph）**。每个对象在每层恰好被一个段覆盖 → 每对象出现在 `O(log n)` 个元素图里。
- 查询：任意查询范围与 `O(log n)` 个段相交；**查询时用元素图的边"即兴"组装该范围的专用图**（按 RNG 修剪规则决定边保留与否），边只在需要访问邻居时才实例化。之后在该专用图上跑 ANN。
- 空间：每层每对象一个节点、最大出度 `d` → **`O(n·d·log n)`**（边）；向量只存一份。
- 构建：段树自底向上复用子段的 RNG 结果，避免逐段从头算。
- 多属性：扩展为多数值属性联合范围（§4），另给一个简单提升策略。
- 动态性：静态；不支持增量插入/删除。
- 论文数字（摘要/实验）：比"理想专用索引"（每范围一图，O(n²) 不可存）慢 **<2×**（0.9 recall）；总体优于现有方法 2–4×（vs SeRF/iRangeGraph 竞品与 UNIFY 等）。

### 与我们场景的匹配

- 优点：**任意区间一次搞定**——递归、非递归（单点区间）、别名（m 段区间 = m 次范围查询合并）都天然支持；不用为每个 scope 重建。
- 缺点：`O(n·d·log n)` 层复制（对 1.94M×1024，边存储 GB 级）；**静态**——目录 MOVE 触发 relabel，tin 变了所有含该子树的段失配，只能重建；查询时"即兴建图"有额外 CPU 开销（论文称低于专用图搜索成本）。

## 3. RNSG（arXiv:2603.12913，PVLDB'26，北理工/NTU）

### 机制

- 理论：**RRNG（Range-aware Relative Neighborhood Graph）** = MRNG 的剪枝见证条件加上**属性邻近**（`rlune`：见证 z 必须在向量空间与属性序上同时"夹"在 x、y 之间）。两个性质：
  1. **单调可搜索性**（继承 MRNG）：束搜索能正确到达最近邻；
  2. **结构遗传性**（新）：**任意范围诱导子图仍是合法 RRNG**——即 scope 过滤后的子图不需要重建，仍然可导航。
- 精确 RRNG 构建为 `O(n³)`（同 MRNG）；实用算法 **RNSG** 用"范围感知裁剪"近似，构建 `O(|C|·M_rnsg)`，`|C|` 实践中是小常数；单图、无层级。
- 实验数字：SIFT1M 0.95 recall 下 **5645 QPS**，vs iRangeGraph 2805（2×）、UNIFY 1401（4×）；**索引大小** WIT 上 0.38GB vs iRangeGraph 1.5GB、UNIFY 8.9GB（**3.9–23.4× 更省**）；构建更快。
- 动态性：静态（论文未给增量更新协议）。

### 与我们场景的匹配

- 优点：**单图**（没有 log n 层复制，空间上是对 range graph 路线的直接回应）；**结构遗传性**正是我们想要的"scope 诱导子图仍可导航"性质的 1D 版本；查询就是"在给定范围上束搜索"，天然把位图过滤融进图遍历（pre-filter 语义）。
- 缺点：属性必须**全序、每条目一个值**——多绑定条目（多 category）一个条目多个 tin，RRNG 的剪枝见证按"属性间隙"排序扫描，多值条目打破该结构；仍静态，MOVE/relabel 未处理。

## 4. 对比表

| 维度 | iRangeGraph | RNSG |
|---|---|---|
| 结构 | 段树 × `O(log n)` 层元素图 | 单张 range-aware 图（RRNG 近似） |
| 任意范围 | 查询时即兴组装专用图 | 直接在单图上以范围约束搜索（子图遗传） |
| 空间 | `O(n·d·log n)` 边 | 单图，索引比对手少 3.9–23.4×（WIT 0.38GB） |
| 构建 | 自底向上复用子段 RNG | `O(|C|·M_rnsg)`，范围感知裁剪 |
| 查询（论文） | 比理想专用索引慢 <2× | SIFT1M 5645 QPS @0.95（2× iRangeGraph） |
| 多属性 | 支持（联合范围） | 论文未给（RRNG 定义是单属性序） |
| 动态 | 静态 | 静态 |
| 低选择率 | 专用图内搜索，候选供给充足 | 结构遗传保证子图仍可导航 |

## 5. 对目录 scope 的推演（暂不实验，仅推演）

1. **静态树 + 单绑定**（WIKI-Dir 形态）：DFS 序 → 每条目一个 tin → 两篇都能直接用。递归 scope = 一个区间；iRangeGraph 一次查询搞定，RNSG 一次范围搜索搞定。
2. **多绑定**（ARXIV 多 category、多归属文件系统）：一个条目 m 个 tin。
   - iRangeGraph：把条目复制到 m 个 tin 位置（元素图按位置建）→ 条目级复制，回到 §4.1 的拷贝账；或 m 次区间查询合并（m 常数小则可行）。
   - RNSG：RRNG 的见证按单一属性序定义，多值直接破坏定义——**这是把 RNSG 扩到多绑定的开放问题**，也是我们论文可以主张的理论点（"multi-membership breaks RRNG; 需要按 (entry, binding) 对建模或改用 Inc 集合语义"）。
3. **双层级**（ARXIV subject + time）：本来就有两个数值轴——正好落进 RNSG 的多属性/Grant 方向，或者建两棵独立索引（subject 树与 time 树各自 DFS 序）。TrieHI 论文的 ARXIV-Dir 也是这么组织的（168 subject 目录 + 432 time 目录）。
4. **别名/软链接**（目录 DAG）：目标子树的 tin 区间是现成的连续段 → 目录别名 = 把源路径的 scope 并上目标的区间（懒展开），不用复制位图。这与 `doc/range-search-analysis.md` §4.1 的"目录别名 = 区间重映射"一致。
5. **MOVE**：两篇都静态。DFS 序方案下 MOVE = 子树块搬移（tin 全变）→ 索引重建或 order-maintenance 标签（标签变长）。这是 range 路线相对 TrieHI（O(t) 重挂）的明确弱点，也是论文方向上"动态写路径"的开放点。

## 6. 结论与下一步（暂不开展实验）

- **静态树、读为主**的负载：RNSG 是当前最强候选（单图、空间省、结构遗传），iRangeGraph 胜在"任意区间即兴"与多属性扩展。
- **多归属 + 动态**（我们的场景）：两篇都不能直接用——RRNG 需要多值扩展，DFS 序需要 relabel 协议。这两个缺口恰好构成我们论文的 delta：**"multi-membership range-aware graph"（多绑定条目的 Inc 集合语义 + 结构遗传）与"relabel-free DFS 序"**。
- 若做对照实验（后续），建议矩阵：TrieHI（节点 Inc）vs DFS-iRangeGraph vs DFS-RNSG vs 全局 HNSW+位图，在 WIKI-Dir/ARXIV-Dir 的递归/非递归 DSQ 上同口径（cosine、同一语料）。
