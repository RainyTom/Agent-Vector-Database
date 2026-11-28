import numpy as np
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "code" / "rnsg-py"))
sys.path.insert(0, str(Path(__file__).parent.parent / "code"))

from rnsg_py import build_knng, _prune_numba, read_bin  # noqa: E402

R = Path(r"C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database")
OUT = R / "exp2" / "rnsg"
OUT.mkdir(parents=True, exist_ok=True)

data = np.asarray(read_bin(str(R / "exp2/irangegraph/data.bin")))
a = np.arange(data.shape[0], dtype=np.float64)  # 排序后行号即属性值

t0 = time.time()
knng = build_knng(data, k=48)
print(f"knng built in {time.time()-t0:.0f}s", flush=True)

t0 = time.time()
graph = _prune_numba(data, knng.astype(np.int64), a, 32)
print(f"pruned in {time.time()-t0:.0f}s", flush=True)

np.savez_compressed(OUT / "graph.npz", graph=graph, a=a)
print("graph ->", OUT / "graph.npz")
