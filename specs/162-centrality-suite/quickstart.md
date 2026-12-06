# Quickstart: Centrality Suite (Spec 162)

**Audience**: IVG users running centrality algorithms via Python, Cypher, or Bolt drivers.

---

## Prerequisites

- IRIS running (`docker compose up -d`)
- IVG ≥ 1.98.0 (`pip install --upgrade iris-vector-graph`)
- Schema initialized + edges loaded:

```python
import iris
from iris_vector_graph.engine import IRISGraphEngine

conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn)
engine.initialize_schema()

engine.create_node("alice", labels=["Person"])
engine.create_node("bob", labels=["Person"])
engine.create_node("carol", labels=["Person"])
engine.create_edge("alice", "KNOWS", "bob")
engine.create_edge("bob", "KNOWS", "carol")
engine.create_edge("alice", "KNOWS", "carol")
```

---

## Path 1: Python API

### Degree Centrality

```python
result = engine.degree_centrality()
for row in result[:5]:
    print(f"{row['id']:30s}  score={row['score']:.4f}  degree={row['degree']}")

# Filter by predicate and direction
inbound_cites = engine.degree_centrality(direction="in", predicate="CITES")

# Cap result size
top10 = engine.degree_centrality(top_k=10)
```

### Betweenness Centrality (with progress)

```python
def show_progress(current, total):
    pct = 100 * current / total if total else 0
    print(f"  Brandes: {current}/{total} sources ({pct:.1f}%)")

result = engine.betweenness_centrality(
    sample_size=0,          # exact (every source as start)
    direction="out",
    max_hops=0,             # unbounded
    top_k=20,
    progress_callback=show_progress,
)

for row in result:
    if row.get("_approximate"):
        print(f"\n[!] result is approximate: {row['_skipped_sources']} sources skipped")
    else:
        print(f"{row['id']:30s}  score={row['score']:.2f}")
```

### Sampling for huge graphs

```python
# 1M-node graph: exact betweenness is infeasible; use Brandes-Pich approximation
result = engine.betweenness_centrality(
    sample_size=1000,                # randomly sample 1000 sources
    direction="both",                # treat graph as undirected
    top_k=100,
    progress_callback=show_progress,
)
```

### Closeness Centrality

```python
result_harmonic = engine.closeness_centrality(formula="harmonic")

# For GDS bit-exact compatibility
result_classical = engine.closeness_centrality(formula="classical")

# Bounded BFS for very large graphs (k-step closeness)
result_bounded = engine.closeness_centrality(max_hops=4)
```

### Eigenvector Centrality

```python
result = engine.eigenvector_centrality(
    max_iter=50,
    tol=1e-6,
    top_k=20,
    progress_callback=lambda i, n: print(f"  iter {i}/{n}"),
)
```

### Memory-budget warnings (Brandes only)

```python
result = engine.betweenness_centrality(
    sample_size=0,
    mem_budget_mb=128,    # tight budget — likely to skip high-fanout sources
)

if result and result[-1].get("_approximate"):
    n_skipped = result[-1]["_skipped_sources"]
    print(f"WARNING: {n_skipped} sources exceeded mem budget — result is approximate")

# Inspect warnings log
warnings = engine.get_centrality_warnings(max_entries=20)
for w in warnings:
    print(f"  [{w['timestamp']}] source={w['source']}  reason={w['reason']}")
```

---

## Path 2: Cypher API

All four algorithms exposed as procedure calls. Default LIMIT-friendly shape:

### Degree Centrality

```cypher
CALL ivg.degreeCentrality() YIELD node, score, degree
RETURN node, score, degree ORDER BY score DESC LIMIT 5
```

### Predicate-filtered, inbound

```cypher
CALL ivg.degreeCentrality({direction: 'in', predicate: 'CITES'}) YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 10
```

### Betweenness with sampling

```cypher
CALL ivg.betweenness({sampleSize: 1000, topK: 50}) YIELD node, score
MATCH (n) WHERE n.node_id = node
RETURN n.name AS name, score
ORDER BY score DESC
```

### Closeness (harmonic default)

```cypher
CALL ivg.closeness() YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 20
```

### Eigenvector with custom params

```cypher
CALL ivg.eigenvector({maxIter: 50, tol: 1e-7, topK: 100}) YIELD node, score
RETURN node, score ORDER BY score DESC
```

### Combining centralities (multi-CTE pattern)

```cypher
CALL ivg.betweenness({sampleSize: 500}) YIELD node AS bc_node, score AS bc_score
WITH bc_node, bc_score
ORDER BY bc_score DESC LIMIT 100
CALL ivg.degreeCentrality() YIELD node AS deg_node, degree
WITH bc_node, bc_score, deg_node, degree
WHERE bc_node = deg_node
RETURN bc_node AS node, bc_score, degree
ORDER BY bc_score DESC
```

---

## Path 3: Bolt Driver (Neo4j-compatible)

```python
from neo4j import GraphDatabase

driver = GraphDatabase.driver("bolt://localhost:7687", auth=("user", "pass"))
with driver.session() as session:
    rows = list(session.run("""
        CALL ivg.betweenness({sampleSize: 100, topK: 5}) YIELD node, score
        RETURN node, score ORDER BY score DESC
    """))
    for r in rows:
        print(f"{r['node']:30s}  {r['score']:.2f}")
```

---

## Correctness Validation: networkx Parity

The 100-node toy graph correctness gate (FR-020):

```python
import networkx as nx
import iris
from iris_vector_graph.engine import IRISGraphEngine

# Build a 100-node Erdős-Rényi graph with seed=42
G = nx.erdos_renyi_graph(100, 0.1, seed=42, directed=True)

# Load into IVG
conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn)
engine.initialize_schema()
for n in G.nodes():
    engine.create_node(f"n{n}")
for u, v in G.edges():
    engine.create_edge(f"n{u}", "EDGE", f"n{v}")

# Run all four IVG centralities
ivg_degree = {r["id"]: r["score"] for r in engine.degree_centrality()}
ivg_bc     = {r["id"]: r["score"] for r in engine.betweenness_centrality(sample_size=0)}
ivg_close  = {r["id"]: r["score"] for r in engine.closeness_centrality(formula="harmonic")}
ivg_eig    = {r["id"]: r["score"] for r in engine.eigenvector_centrality(max_iter=200)}

# Run networkx reference
nx_degree = {f"n{n}": v for n, v in nx.out_degree_centrality(G).items()}
nx_bc     = {f"n{n}": v for n, v in nx.betweenness_centrality(G, normalized=False).items()}
nx_close  = {f"n{n}": v for n, v in nx.harmonic_centrality(G).items()}
nx_eig    = {f"n{n}": v for n, v in nx.eigenvector_centrality_numpy(G).items()}

# Assert Pearson correlation > 0.999 (FR-020 gate)
import numpy as np
def correlation(a, b):
    keys = sorted(set(a) & set(b))
    av, bv = [a[k] for k in keys], [b[k] for k in keys]
    return np.corrcoef(av, bv)[0, 1]

assert correlation(ivg_degree, nx_degree) > 0.999
assert correlation(ivg_bc, nx_bc) > 0.999
assert correlation(ivg_close, nx_close) > 0.999
assert correlation(ivg_eig, nx_eig) > 0.999
```

This script is shipped as `tests/e2e/test_centrality_e2e.py::test_networkx_parity_100_node`.

---

## Troubleshooting

### "NotImplementedError: Centrality.betweenness not supported by store ArnoFjallStore"

The `GraphStore` you injected doesn't implement Betweenness yet. Use `IRISGraphStore` for
the full algorithm suite:

```python
from iris_vector_graph.stores import IRISGraphStore
engine = IRISGraphEngine(conn, store=IRISGraphStore(conn))
```

### Result has `_approximate: True`

Memory budget was exceeded for one or more sources. Either:
1. Increase `mem_budget_mb` (default 256)
2. Use `sample_size > 0` to reduce per-source memory pressure
3. Cap BFS depth via `max_hops`

### Eigenvector returns all zeros

Graph is fully disconnected (no edges) or all nodes are dangling. Eigenvector centrality
is undefined for such graphs. Use Degree or Closeness instead.

### Centrality is slow on 1M-node graph

- Degree should be <100ms — if not, `^KG` is stale; run `engine.rebuild_nkg()` or
  `Graph.KG.Traversal.BuildKG()`
- Betweenness/Closeness with `sample_size=0` is O(V·E) — switch to sampling
- Eigenvector should converge in <30 iterations — check `tol` is not too tight

### "Run on a quiescent graph"

Centrality reads `^KG` live (no snapshot, no lock per spec 162 clarification 1).
Concurrent `create_edge` / `delete_edge` calls during a multi-second run will produce
inconsistent scores. Pause writes during centrality runs for reproducible results.

---

## See Also

- `docs/CENTRALITY.md` — formulas, complexity, parameter reference
- `specs/162-centrality-suite/spec.md` — full feature specification
- `specs/162-centrality-suite/research.md` — Brandes algorithm, GDS conventions, threading
- spec 156 (GraphStore Protocol) — how centrality plugs into pluggable backends
- Neo4j GDS centrality docs — for parameter mapping reference
