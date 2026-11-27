"""OpenViking DirIndex replica — the repo baseline.

Mirrors code/source_openviking/src/index/detail/scalar/bitmap_holder/dir_index.{h,cpp}
and bitmap_field_group.h:131-168:
- postings exist ONLY for exact uri path keys (leaf nodes bind a bitmap via
  add_key / Set(offset));
- no Inc(v) aggregates, no ancestor bitmaps;
- recursive scope = DirIndex::get_merged_bitmaps: find start node, DFS children,
  push leaf bitmaps, merge (FastUnion);
- non-recursive scope (depth 0) = exact-key bitmap lookup;
- delete only Unsets (no reclamation) — irrelevant for DSQ-only runs.
"""
from __future__ import annotations

from pyroaring import BitMap


class _Node:
    __slots__ = ("children", "leaf")

    def __init__(self) -> None:
        self.children: dict[str, "_Node"] = {}
        self.leaf: BitMap | None = None


class OVDirIndexResolver:
    name = "ov-baseline"

    def __init__(self, namespace: str = "uri") -> None:
        self.namespace = namespace
        self.root = _Node()

    def build(self, entries: list[tuple[str, str]]) -> None:
        """entries: (entry_id, path). One uri field per record, like the benchmark."""
        for eid, path in entries:
            node = self.root
            for seg in path.strip("/").split("/"):
                if not seg:
                    continue
                node = node.children.setdefault(seg, _Node())
            if node.leaf is None:
                node.leaf = BitMap()
            node.leaf.add(eid)

    def resolve(self, anchor: str, depth: int) -> BitMap:
        node = self.root
        for seg in anchor.strip("/").split("/"):
            if not seg:
                continue
            node = node.children.get(seg)
            if node is None:
                return BitMap()
        if depth == 0:
            return BitMap(node.leaf) if node.leaf is not None else BitMap()
        # get_merged_bitmaps: DFS subtree, union leaf bitmaps
        out = BitMap()
        stack = [node]
        while stack:
            cur = stack.pop()
            if cur.leaf is not None:
                out |= cur.leaf
            stack.extend(cur.children.values())
        return out
