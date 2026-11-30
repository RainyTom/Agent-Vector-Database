"""Count exact recursive-scope intervals on directory and unique-item DFS orders."""
import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np


def normalize(path):
    return '/' + '/'.join(part for part in path.strip().split('/') if part) + '/'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--constraints', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    raw = args.metadata.read_bytes()
    source_hash = hashlib.sha256(raw).hexdigest()
    metadata = json.loads(raw)
    del raw
    count = len(metadata)
    assert sorted(entry['id'] for entry in metadata) == list(range(count))
    children = collections.defaultdict(set)
    direct = collections.defaultdict(list)
    parents = collections.defaultdict(set)
    multi_items = 0
    bindings = 0
    for entry in metadata:
        paths = sorted({normalize(path) for path in entry['categories']})
        assert paths
        multi_items += len(paths) > 1
        bindings += len(paths)
        for path in paths:
            parent = '/'
            for segment in path.strip('/').split('/'):
                child = parent + segment + '/'
                children[parent].add(child)
                parents[child].add(parent)
                parent = child
            direct[path].append(entry['id'])
    del metadata
    for path in direct:
        direct[path] = np.array(sorted(direct[path]), dtype=np.uint32)
    assert all(len(p) == 1 for p in parents.values())
    directory_order = []
    directory_spans = {}
    item_order = []
    seen_items = np.zeros(count, dtype=bool)

    def dfs(path):
        start = len(directory_order)
        directory_order.append(path)
        bound = direct.get(path, np.empty(0, dtype=np.uint32))
        fresh = bound[~seen_items[bound]]
        seen_items[fresh] = True
        item_order.extend(fresh.tolist())
        for child in sorted(children.get(path, ())):
            dfs(child)
        directory_spans[path] = (start, len(directory_order) - 1)

    dfs('/')
    order = np.array(item_order, dtype=np.uint32)
    del item_order
    assert seen_items.all() and len(order) == count and len(np.unique(order)) == count
    rank = np.empty(count, dtype=np.uint32)
    rank[order] = np.arange(count, dtype=np.uint32)
    order.astype('<u4').tofile(args.output / 'item-order.u32')
    (args.output / 'directory-order.json').write_text(json.dumps(directory_order, indent=2) + '\n')
    measured = []
    interval_arrays = []
    offsets = [0]
    for path in directory_order:
        lo, hi = directory_spans[path]
        pieces = [direct[d] for d in directory_order[lo:hi + 1] if d in direct]
        reachable = np.unique(np.concatenate(pieces)) if pieces else np.empty(0, dtype=np.uint32)
        positions = np.sort(rank[reachable])
        if len(positions):
            cut = np.flatnonzero(np.diff(positions.astype(np.int64)) > 1) + 1
            starts = np.r_[0, cut]
            ends = np.r_[cut - 1, len(positions) - 1]
            intervals = np.column_stack((positions[starts], positions[ends])).astype(np.uint32)
        else:
            intervals = np.empty((0, 2), dtype=np.uint32)
        # Independently verify the run boundaries with transitions in a membership mask.
        membership = np.zeros(count, dtype=bool)
        membership[rank[reachable]] = True
        assert np.array_equal(np.sort(order[membership]), reachable)
        expected_starts = np.flatnonzero(membership & ~np.r_[False, membership[:-1]])
        expected_ends = np.flatnonzero(membership & ~np.r_[membership[1:], False])
        assert np.array_equal(intervals[:, 0], expected_starts)
        assert np.array_equal(intervals[:, 1], expected_ends)
        assert sum(int(b) - int(a) + 1 for a, b in intervals) == len(reachable)
        interval_arrays.append(intervals)
        offsets.append(offsets[-1] + len(intervals))
        measured.append(dict(path=path,level=path.count('/') - 1 if path != '/' else 0,
                             child_dirs=len(children.get(path, ())),reachable_dirs=hi-lo+1,
                             directory_interval_l=lo,directory_interval_r=hi,
                             directory_interval_count=1,reachable_items=len(reachable),
                             item_interval_count=len(intervals),
                             mean_items_per_interval=len(reachable)/len(intervals) if len(intervals) else 0))
    # offsets[i]:offsets[i+1] addresses this directory's zero-based inclusive intervals.
    np.savez_compressed(args.output / 'recursive-item-intervals.npz',
                        offsets=np.array(offsets, dtype=np.uint64),
                        intervals=np.concatenate(interval_arrays),
                        paths=np.array(directory_order))
    with (args.output / 'directory-interval-counts.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(measured[0]))
        writer.writeheader()
        writer.writerows(measured)
    by_path = {row['path']: row for row in measured}
    constraints = json.loads(args.constraints.read_bytes())
    query_counts = [by_path[normalize(c['constraints']['category'])]['item_interval_count'] for c in constraints]

    def stats(values):
        return dict(n=len(values),mean=float(np.mean(values)),median=float(np.median(values)),
                    p95=float(np.percentile(values,95)),min=int(min(values)),max=int(max(values)),sum=int(sum(values)))

    nonroot = measured[1:]
    result = dict(command=sys.argv,metadata_sha256=source_hash,
                  numpy_version=np.__version__,python_version=sys.version,
                  graph='full-path directory tree plus shared unique item leaves',
                  traversal='directory children lexicographic; direct items ascending id before child directories; each item emitted on first visit',
                  intervals='zero-based inclusive maximal consecutive runs; exact, no false positives',
                  directory_nodes_including_root=len(directory_order),directory_edges=sum(map(len,parents.values())),
                  multi_parent_directory_nodes=sum(len(v)>1 for v in parents.values()),
                  unique_items=count,unique_bindings=bindings,multi_category_items=multi_items,
                  directory_only_mean_intervals=1.0,
                  item_intervals_excluding_root=stats([r['item_interval_count'] for r in nonroot]),
                  item_intervals_including_root=stats([r['item_interval_count'] for r in measured]),
                  top_level_item_intervals=stats([r['item_interval_count'] for r in nonroot if r['level']==1]),
                  leaf_directory_item_intervals=stats([r['item_interval_count'] for r in nonroot if r['child_dirs']==0]),
                  query_weighted_item_intervals=stats(query_counts),
                  one_interval_directories_excluding_root=sum(r['item_interval_count']==1 for r in nonroot),
                  exact_membership_checks_passed=len(measured),
                  top_ten=sorted(nonroot,key=lambda r:r['item_interval_count'],reverse=True)[:10])
    (args.output / 'metrics.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
