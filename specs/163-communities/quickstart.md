# Quickstart: Community Detection Suite (Spec 163)

**Audience**: IVG users running Leiden community detection, triangle counting, SCC
analysis, or k-core decomposition via Python, Cypher, or Bolt drivers.

---

## Prerequisites

- IRIS running (`scripts/test-container.sh up` for `ivg-iris` test container)
- IVG ≥ 1.99.0 (`pip install --upgrade iris-vector-graph`)
- Schema initialized + edges loaded:

```python
import iris.dbapi as dbapi
from iris_vector_graph.engine import IRISGraphEngine

conn = dbapi.connect(hostname="localhost", port=1972, namespace="USER",
                     username="_SYSTEM", password="SYS")
engine = IRISGraphEngine(conn)
engine.initialize_schema()

# Load a small social-network demo
engine.create_node("alice", labels=["Person"])
engine.create_node("bob", labels=["Person"])
engine.create_node("carol", labels=["Person"])
engine.create_node("dave", labels=["Person"])
engine.create_edge("alice", "KNOWS", "bob")
engine.create_edge("bob", "KNOWS", "carol")
engine.create_edge("alice", "KNOWS", "carol")    # triangle
engine.create_edge("dave", "KNOWS", "alice")
engine.conn.commit()

# Build ^KG adjacency (one-time after bulk load)
from iris_vector_graph.schema import _call_classmethod
_call_classmethod(engine.conn, "Graph.KG.Traversal", "BuildKG")
```

---

## Path 1: Python API

### Leiden community detection

```python
result = engine.leiden_communities(top_k=20, random_seed=42)
for row in result:
    if row.get("_approximate"):
        print(f"[!] Result is approximate: {row['_skipped_levels']} levels skipped")
        continue
    print(f"  {row['id']:30s}  community={row['community']}  size={row['size']}")
```

### Tune resolution with gamma

```python
# Higher gamma → more, smaller communities (fine-grained clustering)
fine = engine.leiden_communities(gamma=2.0, top_k=20)

# Lower gamma → fewer, larger communities (coarse-grained)
coarse = engine.leiden_communities(gamma=0.5, top_k=20)
```

### Reproducible runs with random_seed

```python
# Same graph + same seed = same community assignments
result_a = engine.leiden_communities(random_seed=42)
result_b = engine.leiden_communities(random_seed=42)
# result_a and result_b have identical community labels
```

### Stochastic mode (default)

```python
# Default — None seed; matches networkx/igraph/GDS convention
result = engine.leiden_communities()  # tie-breaking randomized
```

### Triangle count + LCC

```python
result = engine.triangle_count(top_k=10)
for row in result:
    print(f"  {row['id']:30s}  triangles={row['triangles']}  lcc={row['lcc']:.4f}")
```

### Strongly Connected Components (Tarjan)

```python
result = engine.strongly_connected_components(top_k=20)
for row in result:
    print(f"  {row['id']:30s}  component={row['component']}  size={row['size']}")
# component=0 is largest SCC; member nodes share component IDs
```

### K-Core decomposition

```python
result = engine.k_core(top_k=20)
for row in result:
    print(f"  {row['id']:30s}  coreness={row['coreness']}")

# Filter to the dense backbone (3-core or higher)
dense_nodes = [r["id"] for r in result if r["coreness"] >= 3]
```

### Progress callback for long-running ops

```python
def show_progress(current, total):
    pct = 100 * current / total if total else 0
    print(f"  Leiden level {current}/{total} ({pct:.1f}%)")

result = engine.leiden_communities(
    max_levels=20,
    progress_callback=show_progress,
)
```

### Memory-budget warnings (Leiden only)

```python
result = engine.leiden_communities(
    max_levels=20,
    mem_budget_mb=64,    # tight — likely to skip on dense graphs
)

if result and result[-1].get("_approximate"):
    print(f"WARNING: result is approximate; "
          f"{result[-1]['_skipped_levels']} levels skipped")

# Inspect persistent warnings log
warnings = engine.get_community_warnings(max_entries=20)
for w in warnings:
    print(f"  [{w['timestamp']}]  source={w['source']}  reason={w['reason']}")
```

---

## Path 2: Cypher API

> ⚠️ **Bug S notice**: Cypher CALL paths are currently xfail-marked because IRIS's
> SQL bindings server cache fails to find user classes. The Python API path above
> is the production surface. When Bug S is upstream-fixed, the queries below will
> turn green automatically. Documented in ENGINEERING_DEBT.md.

### Leiden (xfail until Bug S resolved)

```cypher
CALL ivg.leiden({gamma: 1.5, randomSeed: 42, topK: 100}) YIELD node, community, size
RETURN community, size, count(*) AS members
ORDER BY size DESC LIMIT 10
```

### Triangle count (xfail)

```cypher
CALL ivg.triangleCount({topK: 50}) YIELD node, triangles, lcc
RETURN node, triangles, lcc
ORDER BY triangles DESC LIMIT 10
```

### SCC (xfail)

```cypher
CALL ivg.scc() YIELD node, component, size
RETURN component, size, collect(node)[..5] AS sample_members
ORDER BY size DESC LIMIT 5
```

### K-Core filter (xfail)

```cypher
CALL ivg.kcore() YIELD node, coreness
WITH node, coreness WHERE coreness >= 3
RETURN node, coreness ORDER BY coreness DESC
```

---

## Path 3: Bolt Driver (Neo4j-compatible) — pending Bug S

```python
from neo4j import GraphDatabase

driver = GraphDatabase.driver("bolt://localhost:7687", auth=("user", "pass"))
with driver.session() as session:
    rows = list(session.run("""
        CALL ivg.leiden({gamma: 1.0, randomSeed: 42}) YIELD node, community, size
        RETURN community, count(*) AS member_count
        ORDER BY member_count DESC LIMIT 5
    """))
    for r in rows:
        print(f"  community={r['community']}  members={r['member_count']}")
```

---

## Correctness Validation: networkx Parity

The 100-node toy graph correctness gate (FR-020):

```python
import networkx as nx
from sklearn.metrics import adjusted_rand_score

# Build a 100-node Erdős-Rényi graph with seed=42
G = nx.erdos_renyi_graph(100, 0.1, seed=42, directed=True)

# Load into IVG
engine = IRISGraphEngine(conn)
engine.initialize_schema()
for n in G.nodes():
    engine.create_node(f"n{n}")
for u, v in G.edges():
    engine.create_edge(f"n{u}", "EDGE", f"n{v}")
engine.conn.commit()
_call_classmethod(engine.conn, "Graph.KG.Traversal", "BuildKG")

# Run all four IVG community algorithms
ivg_leiden = engine.leiden_communities(random_seed=42, top_k=0)
ivg_triangle = engine.triangle_count(top_k=0)
ivg_scc = engine.strongly_connected_components(top_k=0)
ivg_kcore = engine.k_core(top_k=0)

# networkx references
nx_louvain = nx.community.louvain_communities(G, seed=42)
nx_triangle = nx.triangles(nx.Graph(G))
nx_scc = list(nx.strongly_connected_components(G))
nx_kcore = nx.core_number(nx.Graph(G))

# 1. Leiden ARI gate
ivg_labels = [r["community"] for r in ivg_leiden]
nx_labels_dict = {}
for cid, comm in enumerate(sorted(nx_louvain, key=len, reverse=True)):
    for n in comm:
        nx_labels_dict[n] = cid
nx_labels = [nx_labels_dict[r["id"][1:]] for r in ivg_leiden]  # strip "n" prefix
ari = adjusted_rand_score(ivg_labels, nx_labels)
assert ari > 0.85, f"Leiden ARI = {ari:.3f}"

# 2. Triangle Count exact match (after node-id reindexing)
for r in ivg_triangle:
    assert r["triangles"] == nx_triangle.get(int(r["id"][1:]), 0), \
        f"Triangle count mismatch at {r['id']}"

# 3. SCC exact set-equality
ivg_groups = {}
for r in ivg_scc:
    ivg_groups.setdefault(r["component"], set()).add(r["id"][1:])
ivg_sccs = sorted([frozenset(g) for g in ivg_groups.values()], key=len, reverse=True)
nx_sccs = sorted([frozenset(str(n) for n in c) for c in nx_scc], key=len, reverse=True)
assert ivg_sccs == nx_sccs, "SCC partition mismatch"

# 4. K-Core exact per-node match
for r in ivg_kcore:
    assert r["coreness"] == nx_kcore.get(int(r["id"][1:]), 0), \
        f"K-Core mismatch at {r['id']}"
```

This script is shipped as `tests/e2e/test_communities_e2e.py::test_networkx_parity_master_gate`.

---

## Zachary's Karate Club (Leiden ground-truth validation)

```python
import networkx as nx
from sklearn.metrics import adjusted_rand_score

G = nx.karate_club_graph()
engine = IRISGraphEngine(conn)
engine.initialize_schema()
for n in G.nodes():
    engine.create_node(f"karate_{n}", properties={"club": G.nodes[n]["club"]})
for u, v in G.edges():
    engine.create_edge(f"karate_{u}", "KNOWS", f"karate_{v}")
engine.conn.commit()
_call_classmethod(engine.conn, "Graph.KG.Traversal", "BuildKG")

# Run Leiden
result = engine.leiden_communities(random_seed=42, top_k=0)
ivg_labels = {r["id"]: r["community"] for r in result}

# Ground truth: Mr. Hi's faction (club="Mr. Hi") vs Officer's (club="Officer")
truth = {f"karate_{n}": (0 if G.nodes[n]["club"] == "Mr. Hi" else 1) for n in G.nodes()}

ari = adjusted_rand_score(
    [truth[k] for k in ivg_labels.keys()],
    [ivg_labels[k] for k in ivg_labels.keys()],
)
assert ari > 0.85, f"Karate club ARI = {ari:.3f} (expected > 0.85)"
```

---

## Troubleshooting

### "NotImplementedError: Communities.leiden not supported by store ArnoFjallStore"

The injected `GraphStore` doesn't implement Leiden. Use `IRISGraphStore` for the full
algorithm suite:

```python
from iris_vector_graph.stores import IRISGraphStore
engine = IRISGraphEngine(conn, store=IRISGraphStore(conn))
```

### Leiden result has `_approximate: True`

Memory budget exceeded for one or more aggregation levels. Either:
1. Increase `mem_budget_mb` (default 256)
2. Lower `max_levels` (default 10) to terminate earlier
3. Pre-filter to a k-core: `engine.k_core()` then run Leiden on dense backbone only

### Different Leiden runs give different community labels

Default mode is **stochastic** — random tie-breaking matches networkx/igraph/GDS conventions.
Pass `random_seed=<int>` for reproducibility:

```python
result = engine.leiden_communities(random_seed=42)  # always same result
```

### "Run on a quiescent graph"

All 4 algorithms read `^KG` live (no snapshot, no lock per spec 163 FR-018,
inherited from spec 162 FR-021). Concurrent `create_edge` / `delete_edge` calls
during a multi-second run will produce inconsistent scores. Pause writes during
community-detection runs for reproducible results.

### SCC produces 1 component per node

Your graph is acyclic — every node is its own singleton SCC. SCC requires directed
cycles. To find weakly-connected groups, use `engine.kg_WCC()` (existing IVG method).

### Triangle Count returns 0 for every node

Your graph has no triangles. Either:
- Graph is sparse — try the karate club graph as a sanity check (~45 triangles)
- Symmetrization didn't help (e.g., bipartite graph has no triangles by construction)
- Self-loops were the only "edges" — they're skipped during triangle counting

---

## See Also

- `docs/COMMUNITIES.md` (Phase 9 polish) — formulas, complexity, parameter reference
- `specs/163-communities/spec.md` — full feature specification
- `specs/163-communities/research.md` — Leiden algorithm, Tarjan SCC, K-Core, networkx parity
- spec 156 (GraphStore Protocol) — how communities plug into pluggable backends
- spec 162 (Centrality Suite) — sibling spec, same gref-bypass production pattern
- ENGINEERING_DEBT.md Bug S — Cypher path xfail rationale
- Neo4j GDS docs — for parameter mapping reference
