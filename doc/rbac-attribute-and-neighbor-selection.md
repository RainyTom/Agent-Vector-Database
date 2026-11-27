# RBAC、属性过滤与邻居选择：与目录 scope 的交叉

| 项 | 值 |
|---|---|
| 基线 | `doc/directory-scope-dag-ann.md`（目录 scope/DAG/range search）、`doc/triehi-report.md` |
| 范围 | RBAC/ABAC 模型；属性过滤检索；向量索引与邻居选择；与多归属文件系统的交叉 |
| 结论 | 用户可见集 = 两个 DAG（角色层级 + 资源层级）+ grant 关系；scope 是否可区间化决定 range 索引 vs 分区/复制；邻居选择必须保证 scope 诱导子图可导航 |
| 标注 | `[推断]` = 未实测；数字给出处；摘要级性质明确标注 |

## 0. 结论先行

1. **RBAC 的角色层级本身就是 DAG。** RBAC96 / NIST RBAC 的角色继承是偏序，允许多父；公司的"部门有多个上级"就是这棵 DAG。用户激活多个角色，权限是并集。
2. **资源侧是第二棵 DAG。** 多归属文件系统 / 共享知识库让文档有多个父路径；共享 KB 是别名边或跨部门 grant。用户可见集 = 角色闭包 ∘ grant ∘ 资源子树。现有 RBAC 向量工作（Honeybee / Veda / SIEVE）把角色→文档压成一个固定集合 $A(r)$，没有利用资源层级。
3. **grant 的形态决定索引路线。** 若 grant 是"部门子树"，RBAC 退化成目录 scope（tree cover 给 $m$ 段），range-filtered ANN（SeRF / iRangeGraph / RNSG）可以直接用；若 grant 是显式 ACL，集合任意，只能分区/复制/图遍历。中间是"子树 + 少数例外"，例外应走 ACL 覆盖层，不塞进拓扑。
4. **属性过滤检索提供了任意谓词的基线**（Filtered-DiskANN / ACORN / RACORN / NaviX），但访问控制是它最难的特例：并集语义、deny 差集、撤销、泄漏。索引能跑，但不知道集合结构。
5. **邻居选择决定 scope 被过滤后是否还可导航。** HNSW / NSG / DiskANN 的剪枝都是全局几何的；scope 删掉节点后，诱导子图 $G[S]$ 可能断连。RRNG（RNSG）证明了 1D range 的"结构遗传"；DAG scope 的对应性质没有现成工作 `[推断]`。
6. **论文的定位**：不是再造一个 RBAC 分区器，也不是再造一个 range 索引，而是**资源层级 + 角色层级 + scope-hereditary 邻居选择**三者联合：元数据层给 $m$ 段，索引层保证每段/每 scope 可导航，写层处理授权与链接变更。

---

## 1. RBAC/ABAC 与资源层级

### 1.1 经典模型

- **RBAC96**（Sandhu et al., IEEE Computer 1996, DOI 10.1109/2.485845）：RBAC0–3；RBAC1 引入角色层级，角色继承是**偏序**，允许多继承；RBAC2 加入约束（含静态/动态职责分离）；会话激活角色子集。
- **NIST RBAC**（Ferraiolo et al., ACM TISSEC 2001, DOI 10.1145/501978.501980）：统一参考模型与功能规范；层级 RBAC；静态/动态 SoD。
- **ABAC**（NIST SP 800-162, 2014）：主体/客体/环境属性 + 策略；表达力更强，但策略求值通常不能直接变成一个可排序/可枚举的索引键。

### 1.2 公司场景：两个 DAG + 一个 grant 关系

```mermaid
flowchart LR
  subgraph RD[角色 DAG]
    U[user] --> RA[dept A]
    U --> RB[dept B]
    RA --> P[parent dept]
    RB --> P
  end
  subgraph KD[资源 DAG]
    K[KB root] --> KA[dept A KB]
    K --> KB[dept B KB]
    K --> KS[shared KB]
  end
  RA -. grant .-> KA
  RB -. grant .-> KB
  P -. grant .-> KS
```

形式化：

- 角色集 $R$，偏序 $\preceq_R$：$r\preceq_R r'$ 表示 $r'$ 继承 $r$ 的权限（$r'$ 更 senior）。用户 $u$ 激活角色集 $U(u)\subseteq R$。
- 资源集 $V$，资源层级是一棵树或 DAG（多归属：同一文档多个父路径）。
- grant 关系 $g:R\to 2^V$。有效可见集：

$$
\mathrm{Vis}(u)=\bigcup_{r\in U(u)}\ \bigcup_{r'\succeq_R r} g(r')
$$

- 两种极端：
  - **子树 grant**：$g(r)=\mathrm{subtree}(d_r)$。$\mathrm{Vis}(u)$ 是若干子树 → tree cover 给 $m$ 段 → 目录 scope。
  - **显式 ACL**：$g(r)$ 是任意文档集合。$\mathrm{Vis}(u)$ 是任意并集 → 不能区间化 → 分区/复制/图遍历。
- **deny / SoD**：可见集变成差集或受约束的并集；"并集"假设失效，现有分区收益模型全部要改（Veda 假设静态、Honeybee 无撤销指标）。
- **共享 KB**：是 grant 或别名边，不是资源层级的父边。把它塞进拓扑会让每次共享变成拓扑变更，并让祖先标签膨胀。

### 1.3 向量检索下的 RBAC 工作

| 工作 | 机制 | 存储 / 延迟 | 关键限制 |
|---|---|---|---|
| RLS / post-filter（基线） | 单张全局图，检索后丢弃 | SA 1×；低选择性延迟随 $1/s$ 涨 | 过采样；不保证不泄漏 |
| 角色专用索引（上界） | 每角色一张图 | SA 7×（Honeybee 实测单角色） | 角色多、共享多 → 内存爆炸 |
| SIEVE（PVLDB'25） | 从历史负载挖高利润过滤组合，建一簇索引，其余回退 | SA <2.15×；最高 8.06× 加速 | 没见过的组合退化 |
| Honeybee（SIGMOD'26） | 角色级重叠分区 + 策略性复制 + 解析延迟/召回模型 → MINLP/贪心 | top-k=100 SA 1.24×；13.5× vs RLS | 需要 per-index 模型；撤销弱 |
| Veda / EffVeda（2026） | 角色组合的互斥块 + 访问格；copy/merge；pure-first + 距离界剪枝 | 预算 $\beta$ 控制，默认 SA 1.1；Oracle SA 5.3–15.1 | 假设 $D,R$ 静态；cost function 需校准 |
| ACORN / RACORN | 单图 in-search 过滤；RACORN 加桥 | SA 1×；低 $s$ 尾部 | 不知道谓词结构 |
| Policy-aware Vector Search（vision） | 形式化 FGAC 策略模型与 enforcement | — | 无系统实现 |
| OrgAccess（EMNLP'26） | 组织规模 RBAC 的 LLM 评测基准 | — | 不是索引基准 |

三家机制的实质差异只有一个问题：**哪些向量值得被复制一份。** 专用索引全复制；SIEVE 复制历史热门组合；Honeybee/Veda 复制角色/角色组合块；ACORN/RACORN 不复制，用遍历预算换延迟。

### 1.4 与目录 scope 的关系

- 若 grant 按部门子树定义，RBAC 是目录 scope 的**特例**：$\mathrm{Vis}(u)$ = 若干子树，tree cover 给 $m$ 段，元数据层直接复用 TrieHI/区间标签。
- 若 grant 是显式 ACL，$\mathrm{Vis}(u)$ 是任意并集；目录 scope 的区间/前缀技巧失效。此时只能走 RBAC 的三条路线（post-filter / 分区复制 / in-search）。
- **区间化率**是判据：一个角色/用户的可见集需要多少段区间表示。中位数小 → 走 scope 索引；大 → 走分区/复制。这正是项目里 R1 要测的量。
- **两个 DAG 的组合**：角色继承闭包 × 资源子树。查询是并集，结果按对象去重；别把角色 DAG 的边和资源 DAG 的边混成一张图，否则写协议和缓存失效都会错。

---

## 2. 属性过滤检索：访问控制是它的最难特例

### 2.1 三条路线与两轴

| 路线 | 做法 | 失效 |
|---|---|---|
| post-filter | 先无过滤检索，再按谓词筛 | 低选择性要过采样 |
| in-filter | 遍历中评估谓词（ACORN/RACORN） | 候选供给枯竭；桥预算 |
| pre-filter | 物化通过集合，在其中精确检索 | 集合大或要扫描 |

第二轴：**谓词是否进入索引结构**。
- *predicate-aware*：Filtered-DiskANN（标签感知图，两个变体：流式/批量）、SeRF/iRangeGraph/RNSG（范围）。
- *predicate-agnostic*：ACORN（HNSW 扩展，filter-first 遍历）、RACORN（低选择性桥）、NaviX（GDBMS 原生磁盘 HNSW）。

### 2.2 代表工作

- **Filtered-DiskANN**（WWW 2023, DOI 10.1145/3543507.3583552）：把标签集纳入图构建，"只按几何连接"改成同时看标签；两个变体分别支持流式与批量构建。摘要称比 SOTA 快一个数量级（摘要级）。
- **ACORN**（SIGMOD 2024, DOI 10.1145/3654923）：在 HNSW 上做 predicate-agnostic 混合搜索；扩展已有 HNSW 库；谓词可以是任意布尔条件。
- **RACORN**（arXiv:2607.00768）：修 ACORN-1 在 $s<1\%$ 的候选队列枯竭；失败节点作为桥进入候选队列、不进结果集；$s=0.1\%$ 时 ACORN-1 100% 查询不足 $k$（表 I）。
- **NaviX**（PVLDB 2025, DOI 10.14778/3749646.3749704）：图数据库内的原生磁盘 HNSW，predicate-agnostic filtered ANN。
- **"Beyond Vector Search"**（DOI 10.1145/3769765）：把 categorical/numerical 谓词放进 $k$-ANN 查询的统一讨论，可作为属性过滤的入口综述。

### 2.3 访问控制为什么更难

1. **并集语义**：`doc ∈ ⋃_{r} A(r)`，不是 range 也不是 label；不能预先枚举。
2. **deny / SoD**：差集与约束，破坏"通过集合单调"的假设。
3. **撤销是批量变更**：一条撤销改变多个角色的可见集；分区/复制结构没有增量维护。
4. **泄漏**：返回项授权 ≠ 未授权项不可推断；impure 索引的剪枝边界依赖非授权向量。
5. **recall 口径**：授权集合内的暴力 top-k，而非全库。

---

## 3. 向量索引与邻居选择

### 3.1 常见索引技术

| 索引 | 结构 | 过滤方式 | 适用 |
|---|---|---|---|
| IVF / PQ | 粗量化 + 倒排 + 码 | 限制 probe 的 list | 大规模、内存紧 |
| HNSW | 多层 NSW | in-search + bitmap | 通用、低延迟 |
| NSG | 单层 MRNG 近似 | in-search | 高召回、内存图 |
| DiskANN / Vamana | 单层图 + SSD | in-search | 十亿级、磁盘 |
| FreshDiskANN | Vamana + 流式插入/删除 | in-search | 动态语料 |
| RRNG（RNSG） | 单张 range-aware 图 | 范围诱导子图 | range filter |

### 3.2 邻居选择算法

| 算法 / 索引 | 选边规则 | 保证的性质 | scope 兼容性 |
|---|---|---|---|
| RNG（Toussaint 1980） | $(u,v)$ 存在当且仅当不存在 $w$ 使 $d(u,w)<d(u,v)$ 且 $d(v,w)<d(u,v)$ | 稀疏、保形、导航好；构建贵 | 全局图，无 scope 保证 |
| HNSW heuristic（arXiv:1603.09320） | 从候选里选"多样"邻居：保留 $c$ 若对每个已选 $s$，$d(c,q)<d(c,s)$ | 近似 RNG；高 recall/聚类数据提升大；对数搜索 | 全局剪枝，无 scope 保证 |
| NSG / MRNG（arXiv:1707.00143） | 先建近似 KNN 图，再用 occlusion 剪枝；选 navigator | MRNG 保证单调搜索、搜索路径短；NSG 近似它 | 单调性在**全图**上，scope 删点后不保证 |
| Vamana / DiskANN（NeurIPS'19） | robust prune（$\alpha$-prune）保留长边 | 高 recall、OOD 查询鲁棒、十亿级单机 | 全局剪枝，无 scope 保证 |
| FreshDiskANN（arXiv:2105.09613） | Vamana + 流式插入/删除 + consolidation | >95% 5-recall@5；维护成本降 5–10× | 更新模型是向量级，不是 scope 级 |
| RRNG / RNSG（arXiv:2603.12913） | RNG 条件 + 属性邻近；range-aware | 单调可搜索 + **结构遗传**：任意 range 诱导子图仍是 RRNG | 只证了 1D range；DAG scope 无对应定理 `[推断]` |

要点：

- **RNG 是"多样邻居"的理论原型**；HNSW 的 heuristic 是它的实用近似。全局 RNG 边的存在性只看三点距离，不看 scope。
- **NSG 的 MRNG 保证的是"从 navigator 出发的单调搜索"**；scope 过滤会删掉节点，单调路径可能被切断。
- **Vamana 的 robust prune 用 $\alpha$ 保留长边**，提升连通性和 OOD 鲁棒性；它优化的是全图，不是每个 scope。
- **RRNG 是唯一显式证明 scope 诱导子图性质的工作**：任意 range 的子图仍是 RRNG，所以搜索仍可导航。但它只处理 1D 总序，不处理树/DAG 的 reachability。

### 3.3 Scope 诱导子图的可导航性

过滤查询实际在 $G[S]$ 上搜索（$S$ = scope）。全局剪枝可能删掉 $G[S]$ 的唯一路径。三条应对：

1. **scope-aligned 分区**：每个目录节点一张局部图，$G[S]$ 天然可导航；存储 $\times t_{\text{hot}}$，查询按节点下钻。
2. **scope-aware 剪枝**：在 LCA/祖先 scope 内做 RNG/robust prune，保留跨 scope 的桥边；需要新定理（"任意 reachability scope 的诱导子图可导航"）。
3. **单图 + 桥预算**：ACORN/RACORN 的路线；查询时修补连通性，低选择性下有尾部。

评测 $G[S]$ 的健康度：scope 内 recall、访问节点数、跨界边比例、连通分量数、p99。只报全图 recall 会掩盖断连。

---

## 4. 综合：对论文的定位

### 4.1 形式化

- 两个 DAG：角色层级 $R$（多继承）与资源层级 $V$（多归属文件系统）。
- 一个 grant 关系 $g:R\to 2^V$；用户激活角色 $U(u)$。
- 查询可见集 $\mathrm{Vis}(u)=\bigcup_{r\in U(u)}\bigcup_{r'\succeq r}g(r')$，按对象去重。
- 若 $g$ 是子树映射，$\mathrm{Vis}(u)$ 是 $m$ 段区间；否则是任意并集。deny 再做差集。

### 4.2 三种 regime 与 planner

| regime | 条件 | 元数据层 | 索引层 | 写层 |
|---|---|---|---|---|
| 子树 grant | 区间化率高 | tree cover，$m$ 段 | range index / scope-aligned 分区 | 拓扑变更 + 局部重建 |
| 显式 ACL | 集合任意 | 位图/分区 | RBAC 分区/复制 或 in-search | 撤销/授权批量更新 |
| 混合 | 大部分子树 + 少数例外 | 子树 + ACL 覆盖层 | scope 索引 + 例外剪枝 | 两条边分开维护 |

planner 的输入：区间化率、$|S|$、$m$、内聚度、churn、存储预算；输出执行器与预算。

### 4.3 论文的空白与贡献

- **空白 1**：现有 RBAC 向量工作（Honeybee/Veda/SIEVE）把角色→文档压成固定集合，没有利用资源层级；range 索引（SeRF/iRangeGraph/RNSG）不处理 ACL/撤销；邻居选择论文（HNSW/NSG/DiskANN）不保证 scope 诱导子图可导航。三者的交集没有工作 `[推断]`。
- **贡献候选**：
  1. 两个 DAG + grant 的形式化，给出区间化率判据与三种 regime 的代价模型。
  2. scope-hereditary 邻居选择：在树/DAG scope 上定义并构造"任意 scope 诱导子图可导航"的图；RRNG 是 1D 特例。
  3. 混合索引：子树层用 range/scope 索引，ACL 例外用覆盖层/位图；planner 统一。
  4. 评测：SA/QA、区间化率、scope 内 recall、撤销/relink P99、泄漏 AUC。
- **风险**：deny/SoD 让可见集变成差集，scope 结构被破坏；区间化率可能很低；scope-hereditary 图的构建/更新可能很贵；泄漏没有公认指标。

---

## 参考

- Sandhu et al., *Role-Based Access Control Models*, IEEE Computer, 1996, DOI 10.1109/2.485845。
- Ferraiolo et al., *Proposed NIST Standard for Role-Based Access Control*, ACM TISSEC, 2001, DOI 10.1145/501978.501980。
- NIST SP 800-162, *Guide to Attribute Based Access Control (ABAC) Definition and Considerations*, 2014。
- Honeybee, arXiv:2505.01538（SIGMOD'26）。
- Veda / EffVeda, arXiv:2605.01342。
- SIEVE, PVLDB 18, p4723（2025）。
- Policy-aware Vector Search, arXiv:2606.19803。
- OrgAccess, arXiv:2505.19165。
- Filtered-DiskANN, WWW 2023, DOI 10.1145/3543507.3583552。
- ACORN, SIGMOD 2024, DOI 10.1145/3654923。
- RACORN, arXiv:2607.00768。
- NaviX, PVLDB 2025, DOI 10.14778/3749646.3749704。
- HNSW, arXiv:1603.09320。
- NSG / MRNG, arXiv:1707.00143。
- DiskANN / Vamana, NeurIPS 2019。
- FreshDiskANN, arXiv:2105.09613。
- RRNG / RNSG, arXiv:2603.12913。
- Toussaint, *The relative neighbourhood graph of a finite planar set*, Pattern Recognition, 1980。
- Graph-based ANN survey, PVLDB 2021, DOI 10.14778/3476249.3476255。
