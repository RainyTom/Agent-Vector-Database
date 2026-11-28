# TRIEHI 论文与 OpenViking 代码实现对照报告

| 项 | 值 |
|---|---|
| 论文 | *Directory-Aware Query and Maintenance in Vector Databases* |
| 作者/机构 | Mengzhao Wang, Zheng Gong, Jingpei Hu, Jiajie Fu, Maojia Sheng, Junwen Chen, Yifan Zhu；杭州电子科技大学 / 浙江大学 / 字节跳动 |
| arXiv | [2606.16903v1](https://arxiv.org/abs/2606.16903)，cs.DB，2026-06-15，8 页 |
| 本地 PDF | `paper/2606.16903.pdf` |
| 本地 Markdown | `paper/2606.16903.md`（MinerU `vlm`，原始产物在 `paper/mineru/2606.16903/`，图片在 `paper/images/`） |
| 代码基线 | `OpenViking` @ `902913a31`（2026-11-25） |
| 数据集/代码链接 | `https://github.com/KurtPatrickHere/dir-vector-dataset`、`https://github.com/volcengine/OpenViking`（取自 PDF 脚注；MinerU 的 `paper/2606.16903.md` 未保留脚注，原始 URL 见 `paper/mineru/2606.16903/*content_list.json`） |

> 标注约定：直接读码/读论文得到的结论不加标注；未运行的复杂度或性能推断标 `[推断]`；引用本仓工作区不存在的文件时标 `[HEAD]`（该文件在工作区被删除，内容取自同一 commit）。

---

## 0. 结论先行

1. 论文把**目录语义**提升为向量库一等操作：DSQ（Directory-Semantic Query）负责层级作用域检索，DSM（Directory-Semantic Maintenance）负责拓扑变更；并给出三种实现 PE-ONLINE、PE-OFFLINE、TRIEHI。
2. TRIEHI 的核心不是“有棵树”，而是**每个目录节点维护 `Inc(v)`（子树内全部 entry id 的聚合位图）**，并满足 `Inc(v) = Local(v) ∪ ⋃ Inc(child)`；递归查询退化为“路径遍历 + 取一个聚合集合”，MOVE 退化为“重挂子树根 + 更新受影响祖先的聚合”。
3. 本仓 `OpenViking` 实现的是**“目录前缀树 + PE-ONLINE 语义”**：`DirIndex` 只存拓扑和“精确 path key → bitmap”，没有 `Inc(v)`；递归 DSQ 在查询时对子树做 DFS 收集叶子 bitmap 再 `FastUnion`。
4. DSM 在本仓是**应用层 URI 重写**：读出子树记录 → 用新 URI 重算主键 → 重新 upsert → 删除旧主键；向量不重算，但写放大为 `O(子树记录数)`。代码里没有 trie 节点级 MOVE/MERGE，也没有空节点回收。
5. 因此论文 Table IV/V 的 TRIEHI 数据（WIKI-Dir 递归目录解析均值 273 µs、存储 +5%）**不能由本仓代码直接复现**；本仓实现大致落在论文的 PE-ONLINE（存储）与 TRIEHI（拓扑表示）之间。

---

## 1. 问题背景

### 1.1 现实工作负载

代码仓库、企业 wiki、个人文件系统、agent 的 memory/resource/skill 命名空间，都是**嵌套目录**：`/src/core/payment.py` 的语义来自其祖先 `/src/`、`/src/core/`；作用域查询通常要“整棵子树包含/排除”，而不是“字符串前缀匹配”。

论文图 1 给出三类目录结构知识库；图 2 的示例库（`/HR/`、`/HR/Policies/`、`/Finance/`、`/Dept_A/OKR/`、`/Archive/HR/`）贯穿全文。

### 1.2 现有向量库的缺口

- 元数据是**扁平标量**（`category = "finance"`、`price < 100`），混合检索 + 标量过滤对扁平属性有效，但对拓扑无效。
- 递归查询的常见 workaround：应用层先从外部元数据存储枚举后代路径，再拼成 `path IN [...]` 的大析取谓词提交给向量库。
  - 读路径：作用域解析变成不透明预处理，无法与 ANN 剪枝协同，延迟膨胀。
  - 写路径：MOVE/MERGE 要跨“外部目录存储 + 向量元数据”协调，一个逻辑子树操作退化成大量 document/path 级更新，产生写放大与一致性风险。
- 把 path 当普通标量还会造成**语义相似但上下文非法**的召回：`/docs/v2.0/` 的现行文档与 `/archive/v1.0/` 的过期文档同时命中；`/logs/` 的噪声稀释 `/docs/` 的相关内容。

### 1.3 设计需求（论文 §II-D）

| 需求 | 含义 |
|---|---|
| Scope correctness | DSQ 在向量排序**之前**解析出正确的递归/非递归作用域 |
| Query efficiency | 解析作用域不能每次扫描/展开整个子树 |
| Maintenance efficiency | 结构变更尽量避免重写子树内每个 entry 或物化路径 |
| ANN-index independence | 目录语义是 scope-resolution 层，不改 ANN 算法/布局 |

---

## 2. 形式化定义

### 2.1 目录与节点

- 路径是分段的序列；每个前缀是一个目录作用域。根节点对应 `/`，边标签是一个路径段。
- 对节点 $v$：
  - $Local(v)$：直接绑定在 $v$ 的 entry id 集合；
  - $Child(v)$：直接子目录；
  - $Inc(v)$：$v$ 及其所有后代中的 entry id 集合（inclusive ids）。

TRIEHI 维护的不变式：

$$
Inc(v) = Local(v) \;\cup\; \bigcup_{w \in Child(v)} Inc(w)
$$

该不变式让“目录节点”本身成为**可复用的物化作用域**。

### 2.2 DSQ（读路径）

两个基元：

- **递归查询** $Rec(p)$：$p$ 及其所有后代中的 entry。
- **非递归查询** $NonRec(p)$：只含直接绑定在 $p$ 的 entry，排除子目录。
- **排除查询**是派生操作：整库减去某分支的递归作用域（`must_not` + 递归 scope）。

不同实现的解析式：

$$
\begin{aligned}
\text{PE-ONLINE:}\quad & Rec(p) = \bigcup_{k \in Subtree(p)} Post(k), \quad NonRec(p) = Post(p) \\
\text{PE-OFFLINE:}\quad & Rec(p) = AncPost(p), \quad NonRec(p) = AncPost(p) \setminus \bigcup_{w \in Child(p)} AncPost(w) \\
\text{TRIEHI:}\quad & Rec(p) = Inc(p), \quad NonRec(p) = Inc(p) \setminus \bigcup_{w \in Child(p)} Inc(w)
\end{aligned}
$$

其中 $Post(k)$ 是“精确目录键 $k$ 的倒排表”，$AncPost(k)$ 是“祖先物化倒排表”。

### 2.3 DSM（写路径）

- **MOVE**：把子树根 $s$ 挂到新父节点。令 $S = Inc(s)$，$A^-$ / $A^+$ 为去掉公共祖先后的“仅旧祖先 / 仅新祖先”链。语义更新：从 $A^-$ 的 `Inc` 中减去 $S$，向 $A^+$（以及新父）中加入 $S$，然后重挂 `parent/children`。
- **MERGE**：把源子树并入目标子树，同名目录递归合并。
  - 先用 $S = Inc(s)$ 更新 $A^-$ / $A^+$；
  - 非冲突子节点整棵重挂（改一个父指针 + 两个 children map）；
  - 同名子节点递归合并，代价与冲突节点数 $r$ 相关。
- 其他生命周期操作（create/delete/rename）可视为二者的简化变体。

### 2.4 论文给出的代价画像

| 方面 | PE-ONLINE | PE-OFFLINE | TRIEHI |
|---|---|---|---|
| 索引存储 | 低：每 entry 一条父路径倒排 | 高：每 entry $t$ 条祖先倒排 | 树拓扑 + 每节点 inclusive 集合 |
| 写入 | 1 次 posting + 1 次目录键更新 | $t$ 次 posting + 目录键更新 | $O(t)$ 节点访问 + $O(t)$ 聚合更新 |
| 递归 DSQ | $O(m_q)$ 次 posting 查找 + 并集 | 1 次物化查找 | $O(t)$ 遍历 + 1 次集合访问 |
| 非递归 DSQ | 1 次精确查找 | $O(t+c)$ + 并/差 | $O(t+c)$ + 并/差 |
| MOVE | $O(m_u)$ 路径键重映射 | $O(m_u)$ 重映射 + $O(t)$ 祖先更新 | 子树重挂 + 受影响祖先聚合更新 |
| MERGE | $O(m_u)$ 键合并 + 冲突并集 | $O(m_u+t)$ + 冲突并集 | $O(t+r)$ + 冲突相关并集 |

$m_q$：查询子树内目录键数；$m_u$：变更子树内目录键数；$t$：深度/受影响祖先上界；$c$：直接子目录数；$r$：MERGE 递归访问的源节点数。

### 2.5 论文实验结论（仅摘可核验数字）

数据来自论文 Table IV / V / VI / VII（`paper/2606.16903.md:281-345`），**本次未在本地重跑**。

| 指标 | WIKI-Dir | ARXIV-Dir |
|---|---|---|
| 规模 | 363,467 目录、平均深度 11.95、1.94M entry、456 查询、bge-m3 1024d、1,000 MOVE + 1,000 MERGE | 2.76M 摘要；subject 168 目录（深度 2.19）+ temporal 432 目录（深度 1.92）；mxbai-embed-large-v1 |
| 递归 DSQ 仅目录侧均值 | PE-ONLINE 365,000.80 µs；PE-OFFLINE 235.23 µs；TRIEHI 273.10 µs | 1,089.20 µs；0.12 µs；0.43 µs |
| 非递归 DSQ 仅目录侧均值 | 29.07 µs；1,037.07 µs；945.17 µs | 4.35 µs；163.91 µs；112.49 µs |
| PG 索引大小 | baseline 7,925 MB；PE-ONLINE 8,143；PE-OFFLINE 8,213；TRIEHI 8,326 | 11,227 MB；11,239；11,241；11,519 |
| 建索引时间（PG） | 1,491.27 s → 1,502.49 / 1,515.25 / 1,502.21 s | 720.13 s → 729.07 / 733.62 / 729.60 s |

[TRIEHI 相对 baseline 的存储增幅：WIKI-Dir +5.1%，ARXIV-Dir +2.6%，由 Table V 两列相除得到]

端到端（论文 Table VI/VII）：LOCOMO 上 OpenClaw native 24.20% → +OpenViking 82.08%，平均查询时间 95.14 s → 38.8 s；HotpotQA 上 OpenViking top-20 91.00% 准确率、0.23 s/查询。

---

## 3. 论文三种方案

### 3.1 PE-ONLINE（查询时展开）

- 结构：entry→父目录映射；`parent-path inverted index`（目录键 → 直接 entry）；`auxiliary directory index`（目录键集合，支持前缀枚举/直接子目录）。
- 写入：只把 entry 挂到**精确父路径**的 posting；新目录键注册到辅助索引。
- 递归 DSQ：辅助索引枚举子树键 $K$，取每个 key 的 posting，做并集 → $O(m_q)$ 次查找 + 并集。
- 非递归 DSQ：一次精确查找。
- DSM：按**目录键**重映射；MOVE/MERGE 仍要遍历子树内目录键。

### 3.2 PE-OFFLINE（写入时展开）

- 结构：entry→父目录；辅助目录索引；路径展开器（父路径 → 祖先序列）；`ancestor-materialized inverted index`（每个目录键 → 位于该目录或其下的 entry）。
- 写入：深度 $t$ 的 entry 写 $t$ 条祖先 posting；`/` 这类高层键会物化巨大集合。
- 递归 DSQ：一次物化查找。
- 非递归 DSQ：`SetTotal \ SetChildren`，需要枚举直接子目录并做并/差。
- DSM：子树内路径键重映射 + 子树外祖先 posting 的增删（$A^-/A^+$），代价 $O(m_u+t)$。

### 3.3 TRIEHI

**节点字段**：`segment`、`children: map<segment, node>`、`parent`、`inclusive_ids`。外加 entry→node catalog。

**写入**：沿路径建节点，把 entry id 加入终端节点及其**所有祖先**的 `Inc`，$O(t)$ 次集合更新。

**DSQ**：路径遍历 + 读 `Inc(p)`；非递归再做一次直接子节点并集与差集。

**DSM**：
- MOVE：定位 $s$、旧父、新父；用 $S=Inc(s)$ 更新 $A^-/A^+$；改三条指针（旧父 children 删除、新父 children 插入、`parent` 赋值）。与后代目录数无关。
- MERGE：先更新祖先聚合，再递归对同名子目录合并；非冲突子树整棵重挂。
- 一致性：一次变更内固定顺序“收集受影响 entry 集合 → 改父子链接 → 刷新 catalog 与祖先聚合 → 移除过期命名绑定”；重叠路径的变更串行化。

### 3.4 集成到 OpenViking 的叙事（论文 §IV-C）

论文声称 TRIEHI 是 OpenViking（`viking://` 虚拟文件系统）的目录底座，支撑三件事：

1. **文件系统式组织**：URI 段即目录节点；递归取上下文 = 递归 DSQ；URI 子树重组 = DSM。
2. **分层上下文加载**：L0 abstract / L1 overview / L2 全文共享目录作用域，先轻量后细节。
3. **目录递归检索**：TRIEHI 先把目录解析为候选 entry，再由向量打分排序。

---

## 4. 代码级实现映射

### 4.1 总体分层

```mermaid
flowchart LR
    A["Python 检索层<br/>hierarchical_retriever / viking_fs._grep"] --> B["作用域 AST<br/>PathScope(field='uri', depth)"]
    B --> C["DSL 降级<br/>must + para:-d=N"]
    C --> D["C++ 标量过滤器<br/>MustOp / MustNotOp"]
    D --> E["FieldBitmapGroup(dir)<br/>精确 path → Roaring bitmap"]
    E --> F["DirIndex 前缀树<br/>子树 DFS 收集叶子 bitmap"]
    F --> G["候选 ID 位图 / filter_token"]
    G --> H["ANN 执行器<br/>PG / IVF"]
```

关键点：目录语义在**标量过滤层**实现，ANN 只接收候选集或 native filter token；这与论文“scope-resolution 层独立于 ANN”的定位一致。

### 4.2 Schema：`uri` 是 `path` 字段

- 统一上下文集合把 `uri` 声明为 `path`：

```python
# OpenViking/openviking/storage/collection_schemas.py:90
{"FieldName": "uri", "FieldType": "path"},
```

- `path` 类型在 C++ 侧注册为目录组：

```cpp
// OpenViking/src/index/detail/scalar/scalar_index.cpp:13-25
} else if (field_type == "path") {
    return BitmapGroupBase::kBitmapGroupDir;
}
```

- `FieldBitmapGroupSet::add_field_group` 把该字段加入 `path_field_names_`，供过滤器判断走目录分支：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:378-380
if (field_bitmap_group->get_type_id() == BitmapGroupBase::kBitmapGroupDir) {
  path_field_names_.insert(field_name);
}
```

- `level` 字段区分 L0/L1/L2，且注释明确 URI 命名规则（`{目录}/.abstract.md`、`{目录}/.overview.md`、`{文件路径}`）：

```python
# OpenViking/openviking/storage/collection_schemas.py:108-118
#   - 0 = L0（abstract，摘要）
#   - 1 = L1（overview，概览）
#   - 2 = L2（detail/content，详情/内容，默认）
{"FieldName": "level", "FieldType": "int64"},
```

### 4.3 Python 侧：`PathScope` 与 depth

```python
# OpenViking/openviking/storage/expr.py:60-68
@dataclass(frozen=True)
class PathScope:
    """Path prefix scope expression with optional depth control."""
    field: str
    path: str
    depth: int = -1
```

`build_scope_filter` 把目标目录列表包成 `PathScope`，默认 `target_depth=-1`（递归）：

```python
# OpenViking/openviking/storage/scope_filter.py:55-56
targets = [target for target in target_directories or [] if target]
target_scopes = [PathScope("uri", target, depth=target_depth) for target in targets]
```

降级为后端 DSL 的代码在 `vectordb_adapters/base.py`（工作区缺失，以下引 `[HEAD]`）：

```python
# [HEAD] OpenViking/openviking/storage/vectordb_adapters/base.py:397-408
if isinstance(expr, PathScope):
    path = (
        self._encode_uri_field_value(expr.path)
        if expr.field in self._URI_FIELD_NAMES
        else expr.path
    )
    return {
        "op": "must",
        "field": expr.field,
        "conds": [path],
        "para": f"-d={expr.depth}",
    }
```

因此后端的目录语义接口实际上就是 `must/must_not + para="-d=N"` 这一“扩展参数”。

### 4.4 C++：DirIndex 的真实结构

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/dir_index.h:15-29
struct TrieNode {
  std::string path_segment_;
  TrieNode* parent_ = nullptr;
  std::unordered_map<std::string, std::unique_ptr<TrieNode>> children_;
  // Non-owning pointer into BitmapGroupBase::bitmap_group_...
  const Bitmap* leaf_bitmap_ = nullptr;
  bool is_leaf_ = false;
  ...
};
```

与论文 `TrieNode(segment, children, parent, inclusive_ids)` 对比：

| 论文字段 | 本仓字段 | 差异 |
|---|---|---|
| `segment` | `path_segment_` | 一致 |
| `children` | `children_` | 一致 |
| `parent` | `parent_` | 一致 |
| `inclusive_ids` | **无** | 缺核心聚合；只有 `leaf_bitmap_` |

写入路径：`FieldBitmapGroup::add_field_data` 只对**精确路径**取/建 bitmap，并把 bitmap 绑定到 trie 叶子：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.h:150-160
} else {
  const std::string norm_key =
      dir_index_ ? normalize_path_key(field_str) : field_str;
  const bool is_new_bitmap = !exist_bitmap(norm_key);
  Bitmap* temp_p = get_editable_bitmap(norm_key);
  if (temp_p) {
    if (dir_index_ && is_new_bitmap) {
      dir_index_->add_key(norm_key, temp_p);
    }
    temp_p->Set(offset);
  }
}
```

`normalize_path_key` 只补前导 `/`：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.h:277-282
static std::string normalize_path_key(const std::string& key) {
  if (key.empty() || key[0] == '/') {
    return key;
  }
  return "/" + key;
}
```

`DirIndex::add_key` 在建节点时不带任何聚合，只在终端节点标 `is_leaf_` 并绑 bitmap：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/dir_index.h:36-51（节选）
for (const auto& segment : split_path(key)) { ... 建/走子节点 ... }
node->is_leaf_ = true;
bind_leaf_bitmap(node, bitmap);
```

**结论**：本仓的存储模型是“trie 拓扑 + 每精确 path 一个 posting”，即论文 PE-ONLINE 的存储 + trie 化的目录索引；没有 `Inc(v)`，写入不更新祖先。

### 4.5 递归 DSQ：子树枚举 + Roaring 并集

`MustOp` 解析 `para` 的 depth，然后走 path 分支：

```cpp
// OpenViking/src/index/detail/scalar/filter/filter_ops.cpp:750-770
depth_ = parse_dir_semantic_para(json_doc);
...
if (field_group_set_ptr->is_path_field_name(fields_[0])) {
  pres = field_group_set_ptr->make_path_field_copy(fields_[0], type_conds_, depth_);
} else {
  pres = field_group_set_ptr->make_field_copy(fields_[0], type_conds_);
}
```

`depth` 的解析与钳制（`-1` 表示无限递归，上限 50）：

```cpp
// OpenViking/src/index/detail/scalar/filter/filter_ops.cpp:153-162
if (para_str.rfind("-d=", 0) == 0) {
  depth = std::stoi(para_str.substr(3));
  ...
  depth = std::max(-1, std::min(50, depth));
}
```

`make_path_field_copy` 不走任何聚合，直接让 DirIndex 收集子树叶子 bitmap 并做并集：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:470-485
std::vector<const Bitmap*> bitmaps_to_union;
for (const auto& path_prefix : keys) {
  dip->get_merged_bitmaps(path_prefix, depth, bitmaps_to_union);
}
auto final_bitmap = std::make_shared<Bitmap>();
if (!bitmaps_to_union.empty()) {
  final_bitmap->FastUnion(bitmaps_to_union);
}
```

`get_merged_bitmaps` 是“找到起点节点 + DFS 收集 leaf bitmap（受 depth 限制）”：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/dir_index.cpp:57-95（结构）
TrieNode* start_node = find_node(path_prefix);
collect_bitmaps_recursive(start_node, 0, depth, bitmaps);
...
if (node->is_leaf_) { push leaf_bitmap_ (+ collisions) }
if (max_depth != -1 && current_depth >= max_depth) return;
for (child : node->children_) collect_bitmaps_recursive(child, current_depth+1, max_depth, ...);
```

bitmap 是 CRoaring 封装，`FastUnion` 使用 lazy OR：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap.h:16
#include <croaring/roaring.hh>
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap.cpp:30-64
roaring_bitmap_lazy_or_inplace(&roaring_.roaring, &bitmaps[i]->roaring_.roaring,
                               LAZY_OR_BITSET_CONVERSION);
...
roaring_bitmap_repair_after_lazy(&roaring_.roaring);
```

**复杂度**：$O(t)$ 找到起点 + 遍历子树（$m_q$ 个目录/文件键）+ $m_q$ 次 bitmap 并集；与论文 TRIEHI 的 `O(t)+O(1)` 聚合访问不同，**仍随子树规模增长**。

### 4.6 非递归 DSQ 与排除

本仓没有 TRIEHI 的“父集合减子集合”，而是用 **depth 语义**：

- `depth=0`：只取与锚点**完全相同**的 path key → 精确条目（`dir_index.cpp:86-88` 的 `current_depth >= max_depth` 早退）。DSL 里对 URI 字段的 `Eq` 也会自动带 `para="-d=0"`。
- `depth=1`：锚点 + 直接子条目（entry 的 `uri` 是自身路径，所以“直接挂在目录下”是 1 段）→ **对应论文的非递归目录访问**，但不需要集合差。
- `depth=-1`：整棵子树 → 递归 DSQ。

调用侧的 depth 取值（路径段数，不是“目录层级”）：

```python
# OpenViking/openviking/storage/viking_vector_index_backend.py:2476-2483
PathScope("uri", canonical_uri,
          depth=-1 if recursive else 1 if include_direct_children else 0)
```

排除用 `must_not`，C++ 侧是“全集减子树”：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:489-493
BitmapPtr FieldBitmapGroupSet::make_path_field_exclude_copy(...) {
  BitmapPtr pres = make_full_temp();
  pres->Exclude(make_path_field_copy(field, keys, depth).get());
  return pres;
}
```

上层已有的排除用法（grep 的 `exclude_uri`）：

```python
# OpenViking/openviking/storage/viking_fs/_grep.py:48-58
RawDSL({"op": "must_not", "field": "uri", "conds": [exclude_uri], "para": "-d=-1"})
```

### 4.7 DSM：没有节点重挂，只有 URI 重写

文件系统层的 `mv` 先在 `[HEAD] openviking/storage/viking_fs/_ops.py:845-925` 准备 manifest 与向量转移计划，复制文件后调用 `_update_vector_store_uris`（`:911`），最后删源；向量侧入口才是 backend 的 `update_uri_mapping`。也就是说 DSM 的“树操作”被拆成了“文件复制 + 逐记录向量重写 + 源删除”。

真实 MOVE 入口：

```python
# OpenViking/openviking/storage/viking_vector_index_backend.py:3492-3514
async def update_uri_mapping(...):
    """Move every vector record in a URI scope with compensating rollback."""
    prepared = await self._prepare_uri_transfer(...)
    return await self._move_prepared_uri_mapping(ctx, prepared, restore_acl=restore_acl)
```

`_prepare_uri_transfer` 先按 `PathScope(uri, depth=-1)` 读出整棵子树的记录（含 manifest 校验/重试），随后 `_move_prepared_uri_mapping` 对**每条记录**：

```python
# OpenViking/openviking/storage/viking_vector_index_backend.py:3547-3580（节选）
payload = rewrite_vector_record(record, source_uri=source_uri, target_uri=target_uri,
                                ctx=ctx, mode="move", timestamp=timestamp)
...
for offset in range(0, len(target_payloads), 100):
    written_ids = await self.upsert_many(payload_batch, ctx=ctx)
...
for offset in range(0, len(source_ids), 100):
    ... 删除旧 id ...
```

`rewrite_vector_record`（工作区缺失，引 `[HEAD]`）会按新 URI **重算主键**：

```python
# [HEAD] OpenViking/openviking/storage/vector_migration.py:70-86
rewritten_uri = rewrite_transfer_uri(record_uri, source_uri, target_uri)
payload = {...}
payload.update({
    "id": _vector_record_id(ctx.account_id, rewritten_uri, record.get("level", 2)),
    "uri": rewritten_uri,
    ...
})
```

主键定义就是 `md5(account_id : seed_uri(uri, level))`：

```python
# OpenViking/openviking/storage/vector_ids.py:52-60
seed_uri = seed_uri_for_vector_id(uri, level)
return hashlib.md5(f"{account_id}:{seed_uri}".encode("utf-8")).hexdigest()
```

**关键架构差异**：本仓 `uri` 同时承担“路径”和“记录身份”，主键由 URI 派生。因此即使 trie 支持节点重挂，MOVE 仍必须重写每条记录的 `uri/id`。论文 TRIEHI 的“子树稳定节点身份”在本仓需要额外的“路径无关 ID / 节点 ID 映射”才能成立。

同时，trie 侧没有删除/重命名 API：`delete_field_data` 只 `Unset(offset)`，空 bitmap 与空节点保留（`bitmap_field_group.h:201-227`；`DirIndex` 仅有 `add_key`）。所以 MOVE/DELETE 之后会留下**陈旧路径节点**。

### 4.8 序列化与重启恢复

- 目录组序列化：先写所有 `path_key → bitmap`，再写 trie 拓扑：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:242-252
} else if (bitmap_type_id == kBitmapGroupDir) {
  for (auto& itr : bitmap_group_) { write_str(key); write_str(bitmap_data); }
  dir_index_->serialize_to_stream(output);
}
```

- 反序列化后**重建叶子绑定**（指针不入盘）：

```cpp
// OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:320-327
dir_index_ = std::make_shared<DirIndex>();
dir_index_->parse_from_stream(input);
for (const auto& entry : bitmap_group_) {
  dir_index_->add_key(entry.first, entry.second.get());
}
```

- trie 序列化只写 `path_segment_ / is_leaf_ / children 数`（`dir_index.cpp:97-135`），不写 bitmap 指针。

### 4.9 上层怎么用目录语义

| 能力 | 代码位置 | 是否论文语义 |
|---|---|---|
| 检索目标目录 → 递归 scope | `OpenViking/openviking/retrieve/hierarchical_retriever.py:155-229`；`viking_vector_index_backend.py:3632-3661`（`target_depth=-1`） | 是（递归 DSQ） |
| 精确 URI 取记录 | `viking_vector_index_backend.py:2229-2238`（`depth=0`） | 是（exact entry，不是目录非递归） |
| 递归删除/盘点 | `viking_vector_index_backend.py:2476-2483`、`:2568-2579` | 是 |
| 子树搬迁 | `viking_vector_index_backend.py:3492-3600` + `[HEAD] vector_migration.py` | 否（应用层重写，非 TRIEHI relink） |
| grep 的作用域与排除 | `openviking/storage/viking_fs/_grep.py:37-58`；BFS 遍历 `:808-878` | 部分（scope 过滤 + 应用层遍历） |
| L0/L1/L2 分层 | `collection_schemas.py:108-118`；`abstract_overview.py:40, 574-575` | 是（目录作用域 + 层级条目） |

`_grep` 的 BFS 说明：它为了确切的“哪些文件匹配”会逐目录 `ls`（`_grep.py:816-872`），这是**应用层目录遍历**，与 DSQ 的候选集解析是两条路径。

### 4.10 差异矩阵（论文 TRIEHI vs 本仓）

| 维度 | 论文 TRIEHI | 本仓实现 | 影响 |
|---|---|---|---|
| 节点聚合 `Inc(v)` | 有，且是不变式 | 无 | 递归查询无法 O(1) 取集合 |
| 递归 DSQ | 路径遍历 + 1 次聚合访问 | 路径遍历 + 子树 DFS + $m_q$ 次 bitmap 并 | 子树越大越慢，但常数优于字符串枚举 |
| 非递归 DSQ | 父集合 − 子集合 | `depth=1` 对直接子条目取并集 | 本仓更便宜（无需集合差） |
| 排除 | 派生（递归 scope 相减） | `must_not` + 全量减子树 | 语义一致 |
| 写入 | $O(t)$ 节点 + $O(t)$ 聚合 | $O(t)$ 节点 + 1 次 bitmap set | 本仓写入更轻 |
| MOVE | 重挂 + 祖先聚合更新 | 读子树 → 重写 id/uri → upsert → 删旧 | 写放大 $O(N_{entry})$ |
| MERGE | 递归合并同名节点 | 按 URI 覆盖写；无递归冲突合并 | 语义缺失 |
| 存储 | 拓扑 + 每节点聚合（最大） | 拓扑 + 精确 posting（接近 PE-ONLINE） | 本仓更省 |
| 空节点回收 | 隐含（删除子树） | 无 | 长期运行 trie/bitmap 膨胀 |
| 路径规范化 | 论文未展开 | 只补前导 `/`；`split_path` 丢空段 | `"/a/"` 与 `"/a"` 同节点，靠 collision 列表兜底 |

### 4.11 一个容易忽略的正确性细节：collision

`split_path` 丢弃空段（`dir_index.cpp:7-20`），所以 `"/a/"`、`"/a"` 落到同一 trie 节点，但 `bitmap_group_` 里是两个不同 key、两个 bitmap。`bind_leaf_bitmap` 用 `leaf_bitmap_collisions_` 保存额外 bitmap，并在 `collect_bitmaps_recursive` 中一并加入并集（`dir_index.h:60-66`；`dir_index.cpp:38-55, 78-92`）。这保证了正确性，但也意味着同一逻辑路径可能存在多份 posting，影响空间与并集成本。

---

## 5. 性能与正确性分析

### 5.1 本仓的实际复杂度

设查询锚点深度 $t$、子树内不同 path key 数 $m_q$、子树内 entry 数 $N_q$、Roaring 并集按 word 计。

| 操作 | 本仓代价 | 论文 TRIEHI |
|---|---|---|
| 递归 DSQ | $O(t + m_q + \text{union}(N_q))$ | $O(t) + O(1)$ 集合访问 |
| 非递归 DSQ | $O(t+c)$ 直接子条目并集 | $O(t+c)$ + 集合差 |
| 写入一条 entry | $O(t)$ 节点访问 + $O(1)$ bitmap set | $O(t)$ 节点 + $O(t)$ 聚合更新 |
| MOVE 深度 $h$ 的子树 | $O(N_{sub})$ 读 + $O(N_{sub})$ 写 + 删除 + 陈旧节点 | 重挂 + 祖先聚合更新 |
| MERGE | 同上，逐 URI 覆盖 | $O(t+r)$ + 冲突并集 |

`[推断]` 递归查询在“浅层大子树”（WIKI-Dir 的典型形态，论文 Fig. 10）下，本仓仍会出现“收集大量 bitmap + 大并集”的开销；相对 PE-ONLINE 的优势是**不需要枚举/解析 path 字符串**，相对 TRIEHI 的劣势是**没有预聚合**。论文 Table IV 的 273 µs 量级在本仓实现上不成立，除非子树很小或 bitmap 已被缓存为 filter token。

### 5.2 正确性风险清单

1. **depth 语义混淆**：`-d=N` 是相对锚点的路径段数，不是“目录层级”：`depth=1` 命中 `dir/file`、`dir/.abstract.md`、`dir/sub`，不命中 `dir/sub/file`；`depth=0` 只命中 URI 恰为锚点的记录。因此“直接挂在目录下的 entry”要用 depth 1（exact lookup 才是 0）。需要严格层级时仍要按 URI 段数后过滤（见 `viking_vector_index_backend.py:2612` 的 `len(record_parts) - len(root_parts) > inventory_depth`）。
2. **无空节点回收**：删除/移动后 `bitmap_group_` 与 trie 节点残留，`collect_bitmaps_recursive` 仍会把空 bitmap 加入 `bitmaps_to_union`，产生无效并集。
3. **主键随 URI 变化**：MOVE 必须重写全部记录；这也是“节点重挂”无法单独生效的根因。
4. **并发**：`DirIndex` 的注释说明 bitmap 指针在 `IndexManager` 读写锁下稳定（`dir_index.h:19-21`）；一旦引入可变 `Inc` 聚合，必须把“读聚合 + ANN 搜索”纳入同一读锁/快照，否则会读到半更新的集合。`[推断]` 当前架构没有跨进程/跨副本的目录一致性协议。
5. **`para` 被静默钳制**：`depth` 超过 50 会变成 50，负值小于 -1 会变成 -1（`filter_ops.cpp:153-162`）；上层若传入异常 depth，不会报错。

---

## 6. 若要补齐为论文 TRIEHI（最小改造路线）

按依赖顺序，不要先做 MERGE：

1. **给 `TrieNode` 加 `inc_bitmap`**（或 `std::shared_ptr<Bitmap>`）。写入时沿 `split_path` 的每个前缀节点 `Set(offset)`；删除时 `Unset`。为控制内存，可先只对 `depth <= D` 的节点建聚合，深层回退到子树枚举。
2. **改 `get_merged_bitmaps`**：递归 DSQ 直接返回 `Inc(node)`；非递归改为 `Inc(p) \ ⋃ Inc(child)`，与论文式 (1) 对齐。
3. **加 `DirIndex::move_subtree/merge_subtree`**：先实现“重挂 + 祖先聚合差量”，再加 MERGE 的同名递归。注意：由于主键由 URI 派生，仍需一次 URI 批量重写；要真正消除写放大，需要**把记录身份与路径解耦**（稳定 node id + 路径别名），这是比索引更大的 schema 变更。
4. **加节点回收**：bitmap 为空时从 `bitmap_group_` 删除，并自底向上剪掉空 trie 节点；序列化格式加版本号。
5. **统一 depth**：把 `-d=N` 明确定义为“路径段数”，在 Python 侧提供 `direct_children()` / `recursive()` 两个构造器，避免调用方各自后过滤。
6. **基准**：用论文发布的 WIKI-Dir / ARXIV-Dir 跑三套实现；目录侧延迟单独计时（论文的 “directory-only latency”），否则会被 ANN 噪声淹没。

---

## 7. 本次可复现的验证记录

已执行（工具输出即证据）：

```bash
# 论文元数据与全文
curl -s "https://export.arxiv.org/api/query?id_list=2606.16903"
# PDF → Markdown（MinerU vlm；旧 token 401，使用用户提供的新 token）
MINERU_TOKEN=<token> python .../anything_to_markdown.py precision-batch-file \
  --files paper/2606.16903.pdf --output paper/mineru/

# 代码事实
git -C OpenViking rev-parse --short HEAD          # 902913a31
git -C OpenViking status --short | grep -c '^ D'   # 7,639 条删除（工作区为裁剪快照）
grep -rn "kBitmapGroupDir\|get_merged_bitmaps\|para" OpenViking/src OpenViking/openviking
```

未执行：C++ 引擎构建与基准测试。原因：本工作区是裁剪快照，`openviking/storage/vectordb/engine/`、`vectordb_adapters/base.py`、`vector_migration.py` 等文件被删除，Python 引擎扩展与部分调用链缺失；`src/CMakeLists.txt` 仍在，但完整编译需要补齐被删源文件与依赖。本报告不对任何性能数字作“本地复现”声明。

---

## 8. 证据索引

| 主题 | 位置 |
|---|---|
| `path` 字段声明 | `OpenViking/openviking/storage/collection_schemas.py:90`；`OpenViking/src/index/detail/scalar/scalar_index.cpp:13-25` |
| 目录组注册 | `OpenViking/src/index/detail/scalar/bitmap_holder/bitmap_field_group.cpp:378-380` |
| `TrieNode` 字段 | `OpenViking/src/index/detail/scalar/bitmap_holder/dir_index.h:15-29` |
| `add_key` / 子树收集 | `dir_index.h:36-51`；`dir_index.cpp:57-95` |
| 精确 path 写入 | `bitmap_field_group.h:137-160`；`normalize_path_key` `:277-282` |
| `make_path_field_copy` | `bitmap_field_group.cpp:457-487` |
| `must_not` 排除 | `bitmap_field_group.cpp:489-493`；`filter_ops.cpp:816-826` |
| depth 解析/钳制 | `filter_ops.cpp:127-172`、`:750-770` |
| `PathScope` AST | `OpenViking/openviking/storage/expr.py:60-68`；`scope_filter.py:35-74` |
| PathScope → DSL | `[HEAD] OpenViking/openviking/storage/vectordb_adapters/base.py:397-408` |
| 递归检索 scope | `OpenViking/openviking/retrieve/hierarchical_retriever.py:155-229`；`viking_vector_index_backend.py:3632-3661` |
| depth 调用点 | `viking_vector_index_backend.py:2229-2238, 2476-2483, 2568-2579, 2845-2850` |
| MOVE 调用链 | `[HEAD] openviking/storage/viking_fs/_ops.py:845-925`（`:911` 调 `_update_vector_store_uris`） |
| MOVE 重写 | `viking_vector_index_backend.py:3492-3600`；`[HEAD] vector_migration.py:54-99`；`vector_ids.py:52-60` |
| 目录组序列化/恢复 | `bitmap_field_group.cpp:209-253, 311-327`；`dir_index.cpp:97-135` |
| Roaring 并集 | `bitmap.h:16, 55-76`；`bitmap.cpp:30-64` |
| grep 作用域/遍历 | `OpenViking/openviking/storage/viking_fs/_grep.py:37-58, 808-878` |
| L0/L1/L2 | `collection_schemas.py:108-118`；`abstract_overview.py:40, 574-575` |

论文证据：`paper/2606.16903.md`（§II 定义、§III 展开方案、§IV TRIEHI、Table I–V、§IV-C 集成、Table VI–VII）。

---

## 9. 复现实验（2026-11-28，`codes/dsq-bench/`）

在论文发布的 WIKI-Dir / ARXIV-Dir 上跑 DSQ（输入向量 + 目标目录 → 递归/非递归 top-k），
对比本仓实现、论文 §III 的 PE-ONLINE 与 §IV 的 TRIEHI。**命名修正**：

| 标签 | 实际实现 | 论文对应 |
|---|---|---|
| `ov` | OpenViking 代码：trie + 精确路径 posting；递归 = DFS 子树 + 叶位图并集 | **PE-ONLINE 语义**（枚举结构换成 trie），不是 TRIEHI |
| `pe-online` | 直接父 path posting + 排序键前缀枚举 | §III-A PE-ONLINE |
| `pe-offline` | 节点级 `Inc(v)` + 非递归读 `Local(v)` | **TRIEHI 的存储/递归查询**；非递归为多归属修正 |
| `pe-offline-paper` | 同一节点级 `Inc(v)` + 论文差集 `Inc(p) − ⋃Inc(child)` | **TRIEHI 的非递归语义**（PE-OFFLINE 定义相同；DSQ 代价相同，差别在存储布局与 MOVE） |

论文真正的 PE-OFFLINE（扁平 path-key 祖先 posting）未单独成臂：与 TRIEHI 的 DSQ 代价相同，
区别在存储（重复路径字符串、无拓扑共享）与 MOVE（重写子树 path key vs 重挂节点）。

**代码 vs 论文 TRIEHI**：代码节点只有 `segment/children/parent/leaf_bitmap`，无 `inclusive_ids`；
递归靠 DFS + FastUnion（PE-ONLINE 同阶）；非递归是精确键查表；DSM 是应用层 URI 重写
（O(子树记录数)），无 trie MOVE/MERGE；删除只 `Unset` 不回收。

**实现保真度**：本实验的 `ov` 把条目绑定在逻辑父目录键（论文 PE-ONLINE 模型）；
仓库 benchmark 的 `resource_uri` 在路径末尾追加条目 id（`.../<path>/<id>`），
因此其 posting 落在每个条目的叶子键上（每条 1 个 id），且后端 `_build_scope_filter`
固定 `target_depth=-1`，只走递归；非递归 DSQ 不在该调用链上。
故 `ov` 是代码语义的理想化复刻（同算法、不同 uri 布局），绝对解析延迟偏乐观。

**位图分布**（WIKI，实测）：trie 节点 468,030 = 363,467 个"注册过精确路径"的目录 +
104,563 个纯前缀节点；前者有位图，其中 70,358 个同时是内部节点（既有直接条目又有子目录）。
所以"位图全在叶节点"不成立——位图挂在**有 posting 的节点**（代码里的 `is_leaf_` 指"有位图"，不是 trie 叶）。

ANN 统一为精确暴力打分（本快照唯一原生执行器 BruteForceIndex；论文 PG/IVF 不在仓内），
四设计同口径。CSV 全量结果见 `codes/dsq-bench/results/`。

### 9.1 目录解析 + 端到端

| 场景 | 设计 | 候选均值 | 解析 mean | 解析 p99 | 检索 mean | e2e mean |
|---|---|---:|---:|---:|---:|---:|
| WIKI derived rec | ov | 1,642,831 | 353,243 µs | 451,325 µs | 89,110 µs | 442.4 ms |
| WIKI derived rec | pe-online | 1,642,831 | 491,277 µs | 625,875 µs | 89,110 µs | 580.4 ms |
| WIKI derived rec | **triehi (Local)** | 1,642,831 | **74.8 µs** | 152.8 µs | 89,110 µs | **89.2 ms** |
| WIKI derived non-rec | ov / pe-online / pe-offline | 32 | 16.1 / 15.8 / 13.8 µs | ≤39.9 µs | 300 µs | 0.31–0.32 ms |
| WIKI paper-depths rec | ov | 23,519 | 5,647 µs | 173,267 µs | 2,050 µs | 7.70 ms |
| WIKI paper-depths rec | **triehi (Local)** | 23,519 | **12.0 µs** | 82.2 µs | 2,050 µs | **2.06 ms** |
| ARXIV cat rec | ov | 615,955 | 1,231.5 µs | 3,177 µs | 58,290 µs | 59.52 ms |
| ARXIV cat rec | pe-online | 615,955 | 1,172.6 µs | 2,970 µs | 58,290 µs | 59.47 ms |
| ARXIV cat rec | **triehi (Local)** | 615,955 | **131.5 µs** | 261.4 µs | 58,290 µs | **58.42 ms** |
| ARXIV cat non-rec | ov / pe-online / pe-offline | 59,911 | 47.2 / 47.2 / 46.8 µs | ≤192 µs | 14,070 µs | 14.12 ms |
| ARXIV time rec | ov / pe-online / pe-offline | 79,852 | 34.7 / 35.6 / **12.3 µs** | 115 / 105 / 33.7 µs | 21,220 µs | 21.2 ms |

![DSQ resolution](figures/fig-dsq-resolve.svg)

![DSQ end-to-end](figures/fig-dsq-e2e.svg)

### 9.2 结论

1. **递归解析**：PE-OFFLINE 一致最优——WIKI 深层锚比 OV/PE-ONLINE 快 4,700× / 6,600×，ARXIV cat 快 9.4× / 8.9×，方向与论文 Table IV 一致（本实现为 Python，绝对值不可直接对标论文 C++）。
2. **非递归**：三设计同阶（µs 级）；论文差集变体更慢且候选错误（见下）。
3. **端到端**：候选集大时 ANN 主导（ARXIV cat 检索 58 ms，解析 <2%），与论文「解析只占端到端 0.1–1%」一致；候选集小时解析重新成为差异（WIKI paper-depths 7.70 → 2.06 ms）。

### 9.3 正确性发现：非递归差集在多归属下失效

`pe-offline-paper`（严格按 §III-B：`Inc(v) − ⋃Inc(child)`）在**多归属**数据上丢候选：
ARXIV cat non-recursive 76/1000 查询受损，候选均值 59,911 → 37,022，最坏归零。
原因：条目同时绑定 v 与 v 的后代时，差集把它从 v 的直接绑定中减掉。
正确实现需保留 Local(v) posting（即 `pe-offline`）。四设计递归候选集逐一相等，
ARXIV 发布 GT 100% 落在递归 scope 内（cat 1000/1000、time 501/501）。

### 9.4 数据完整性核验

| 项 | WIKI-Dir | ARXIV-Dir |
|---|---|---|
| 条目 / 文件大小 | 1,941,679 / 7,960,883,900B = N×4100 ✓ | 2,763,543 / 11,330,526,300B = N×4100 ✓ |
| 语料范数 | ≈1（已归一化） | ≈16.8（未归一化，需 cosine） |
| query↔语料同空间 | **否**（到 GT 文档 cos≈随机） | 是（0.853 vs 随机 0.392） |
| GT 是否向量 top-k | 否（中位 rank 592,926/1.94M） | 否（3/100 进 top-100，中位 rank 3,641/14,294） |

处置：WIKI 仅重嵌 456 条 query（bge-m3；`cos(GT)=0.44–0.51` vs 随机 0.24–0.27），
语料向量不动；发布 GT 仅用于 scope 包含验证，召回用自算 in-scope 暴力 GT。

复现入口：`codes/dsq-bench/README.md`；图源数据 `codes/dsq-bench/results/*.csv`；
图脚本 `codes/dsq-bench/figures/make_figs.py`。
