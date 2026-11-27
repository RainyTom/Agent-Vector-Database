"""PE-OFFLINE — paper §III-B.

At ingest every entry id is posted into ALL ancestors of its directory, so a
recursive scope is a single posting lookup. Non-recursive = Inc(v) minus the
union of children postings (the paper's 差集, O(c) sub-queries). MOVE cost
(§III-B) would rewrite m_u path keys plus O(t) ancestor postings — out of scope
here (DSQ only).
"""
from __future__ import annotations

from pyroaring import BitMap


class _Node:
    __slots__ = ("children", "leaf", "inc")

    def __init__(self) -> None:
        self.children: dict[str, "_Node"] = {}
        self.leaf: BitMap = BitMap()
        self.inc: BitMap = BitMap()


class PEOfflineResolver:
    name = "pe-offline"

    def __init__(self) -> None:
        self.root = _Node()

    def build(self, entries: list[tuple[str, str]]) -> None:
        for eid, path in entries:
            path = path.rstrip("/") or "/"
            node = self.root
            for seg in path.strip("/").split("/"):
                if not seg:
                    continue
                node = node.children.setdefault(seg, _Node())
            node.leaf.add(eid)  # Local posting: only at the exact binding path
        # bottom-up: Inc(v) = Local(v) ∪ ⋃ Inc(child)
        stack = [(self.root, False)]
        while stack:
            node, visited = stack.pop()
            if visited:
                node.inc = BitMap(node.leaf)
                for ch in node.children.values():
                    node.inc |= ch.inc
            else:
                stack.append((node, True))
                stack.extend((ch, False) for ch in node.children.values())

    def resolve(self, anchor: str, depth: int) -> BitMap:
        node = self.root
        for seg in anchor.strip("/").split("/"):
            if not seg:
                continue
            node = node.children.get(seg)
            if node is None:
                return BitMap()
        if depth != 0:
            return BitMap(node.inc)
        # non-recursive: direct bindings at v. Under multi-membership the
        # paper's 差集 (Inc(v) − ⋃Inc(child)) is WRONG: an entry bound to both v
        # and a descendant of v (two of its categories) is subtracted away.
        # Correct = read the Local posting directly (kept for MOVE cost anyway).
        return BitMap(node.leaf)


class PEOfflinePaperResolver(PEOfflineResolver):
    """Paper-faithful non-recursive: Inc(v) \\ ⋃Inc(child).

    Exact only when each entry binds to a single directory; under
    multi-membership it loses ids bound to both v and a descendant of v.
    """

    name = "pe-offline-paper"

    def resolve(self, anchor: str, depth: int) -> BitMap:
        node = self.root
        for seg in anchor.strip("/").split("/"):
            if not seg:
                continue
            node = node.children.get(seg)
            if node is None:
                return BitMap()
        if depth != 0:
            return BitMap(node.inc)
        out = BitMap(node.leaf)
        for ch in node.children.values():
            out -= ch.inc
        return out
