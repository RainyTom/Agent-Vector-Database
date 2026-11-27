"""PE-ONLINE — paper §III-A.

Only direct-parent directory postings are stored, keyed by the full path
string; recursion is resolved by enumerating all descendant directory keys with
an auxiliary prefix index (sorted keys + range scan) and unioning their
postings. Non-recursive is a single exact-key posting lookup.
"""
from __future__ import annotations

import bisect

from pyroaring import BitMap


class PEOnlineResolver:
    name = "pe-online"

    def __init__(self) -> None:
        self.postings: dict[str, BitMap] = {}
        self.keys: list[str] = []  # sorted; rebuilt after build()

    def build(self, entries: list[tuple[str, str]]) -> None:
        for eid, path in entries:
            bm = self.postings.get(path)
            if bm is None:
                bm = BitMap()
                self.postings[path] = bm
                self.keys.append(path)
            bm.add(eid)
        self.keys.sort()

    def resolve(self, anchor: str, depth: int) -> BitMap:
        if depth == 0:
            bm = self.postings.get(anchor)
            return BitMap(bm) if bm is not None else BitMap()
        # prefix range scan over sorted keys: all keys starting with anchor
        keys = self.keys
        lo = bisect.bisect_left(keys, anchor)
        hi = lo
        n = len(keys)
        while hi < n and keys[hi].startswith(anchor):
            hi += 1
        out = BitMap()
        for i in range(lo, hi):
            out |= self.postings[keys[i]]
        return out
