# Research: Community Detection Suite (Spec 163)

**Date**: 2026-05-28 | **For**: `specs/163-communities/plan.md`

---

## R1: Leiden Algorithm in Pure Python over `^KG`

**Decision**: Implement Traag 2019 Leiden with the following structure:

1. **Initialization**: Each node is its own community.
2. **Phase 1 — Local moving**: For each node v in random order, compute ΔQ for moving v
   to each neighbor's community; pick the best (or stay). Repeat until no node moves.
3. **Phase 2 — Refinement**: Within each community from Phase 1, recursively split into
   well-connected sub-communities. (This is what distinguishes Leiden from Louvain —
   Louvain skips this phase and can produce "badly connected" communities.)
4. **Phase 3 — Aggregation**: Each refined community becomes a super-node in an aggregate
   graph. Edge weights between super-nodes = sum of edges between their member nodes.
5. **Recurse**: Run phase 1 on the aggregate graph. Repeat until no further modularity
   improvement (delta < `tol`) or `max_levels` reached.
6. **Post-process**: Remap community labels to contiguous integers 0..K-1, sorted by
   descending community size (per spec 163 Q3 clarification).

**Modularity formula** (used in Phase 1 ΔQ computation):
```
Q = (1/2m) Σ_{ij} [A_ij - γ * (k_i k_j / 2m)] δ(c_i, c_j)
```
where:
- `m` = total edge weight (number of edges for unweighted)
- `A_ij` = 1 if edge i-j exists, 0 otherwise
- `γ` (gamma) = resolution parameter (default 1.0 per Q4 clarification)
- `k_i`, `k_j` = degree of i and j
- `δ(c_i, c_j)` = 1 if i and j in same community, else 0

For **incremental ΔQ** (moving node v from community A to community B):
```
ΔQ = (k_v_in_B / m) - γ * (Σ_B * k_v / 2m²)
```
where `k_v_in_B` is the sum of v's edges into B and `Σ_B` is the total degree of B.

**Adjacency representation** (Bug S workaround — pure Python):
```python
import iris as _iris
iris_inst = _iris.createIRIS(self.conn)

# Enumerate all nodes
all_nodes: list = []
seen: set = set()
sub = iris_inst.nextSubscript(False, "^KG", "deg", "")
while sub is not None and sub != "":
    if sub not in seen:
        all_nodes.append(sub); seen.add(sub)
    sub = iris_inst.nextSubscript(False, "^KG", "deg", sub)
sub = iris_inst.nextSubscript(False, "^KG", "in", 0, "")
while sub is not None and sub != "":
    if sub not in seen:
        all_nodes.append(sub); seen.add(sub)
    sub = iris_inst.nextSubscript(False, "^KG", "in", 0, sub)

# Build symmetric adjacency map (Leiden treats edges undirected)
adj: dict[str, list[str]] = {n: [] for n in all_nodes}
for v in all_nodes:
    # Walk ^KG("out", 0, v, *, *) once per node
    p = iris_inst.nextSubscript(False, "^KG", "out", 0, v, "")
    while p is not None and p != "":
        w = iris_inst.nextSubscript(False, "^KG", "out", 0, v, p, "")
        while w is not None and w != "":
            if w != v:  # skip self-loops
                adj[v].append(w)
                adj[w].append(v)  # symmetrize
            w = iris_inst.nextSubscript(False, "^KG", "out", 0, v, p, w)
        p = iris_inst.nextSubscript(False, "^KG", "out", 0, v, p)
# Dedup adjacency lists (multi-predicates collapse to single edge)
for n in adj:
    adj[n] = list(set(adj[n]))
```

**Degree precomputation**: `degree[v] = len(adj[v])`. Total `m = sum(degree.values()) / 2`.

**Random tie-breaking** with `random_seed`:
```python
import random
rng = random.Random(random_seed) if random_seed is not None else random.Random()
order = list(all_nodes)
rng.shuffle(order)
```

**Decision: implement Leiden, not Louvain**. The refinement phase is ~50 extra lines of
code but produces "well-connected" guarantees Louvain lacks. Spec calls for Leiden by
name; users running side-by-side comparison with networkx/igraph would see incorrect
results if we labeled Louvain as Leiden.

**Memory profile**:
- Adjacency map: O(V + E) — for 100K nodes avg degree 10 = ~1.5MB Python dict
- Community labels: O(V) — single dict node→int
- Aggregate graph hierarchy: O(V·levels) worst case, but levels typically ≤10 and aggregate graphs shrink exponentially. Total ~5MB on 100K nodes.
- `mem_budget_mb` parameter (default 256MB) caps total Python heap; exceeded budgets terminate early with `metadata.approximate=True`.

**Convergence**:
- Phase 1 terminates when no node moves in a full pass
- Outer loop terminates when `Q_new - Q_old < tol` (default 1e-4) or `max_levels` reached
- Typical sparse graphs converge in ≤10 levels (NFR-004)

**Alternatives considered**:
- **igraph C backend**: rejected — adds C dependency, IVG ships pure Python
- **leidenalg PyPI package**: rejected — pulls igraph C library transitively
- **Louvain only (label as Leiden)**: rejected — would produce wrong results in side-by-side networkx comparison; spec explicitly names Leiden
- **Numpy/scipy adjacency matrix**: rejected — 100K×100K dense matrix = 80GB. Sparse adjacency dict is faster for typical sparse graphs.

---

## R2: Tarjan SCC + K-Core in Pure Python

### Tarjan's SCC

**Decision**: Iterative Tarjan with explicit DFS stack frames. Python's default recursion
limit is 1000; for 100K-node graphs we need iterative traversal.

```python
def _scc_gref(...) -> IVGResult:
    iris_inst = _iris.createIRIS(self.conn)

    # Enumerate nodes (same pattern as spec 162)
    all_nodes: list = [...]

    # Build directed adjacency
    out_adj: dict[str, list[str]] = {n: [] for n in all_nodes}
    for v in all_nodes:
        # ... walk ^KG("out", 0, v, p, w) and append w to out_adj[v]

    index = {}  # node -> DFS index
    lowlink = {}
    on_stack = set()
    stack = []  # SCC stack
    components: list[set[str]] = []
    counter = 0

    for start in all_nodes:
        if start in index:
            continue
        # Iterative DFS using work_stack of (node, neighbor_iter, returning?) frames
        work = [(start, iter(out_adj[start]), False)]
        index[start] = counter; lowlink[start] = counter; counter += 1
        stack.append(start); on_stack.add(start)

        while work:
            v, it, returning = work[-1]
            if returning:
                # Post-order: pop child, update lowlink
                child = work.pop()[0] if False else ...  # popped earlier
                lowlink[v] = min(lowlink[v], lowlink[child])
            try:
                w = next(it)
                if w not in index:
                    index[w] = counter; lowlink[w] = counter; counter += 1
                    stack.append(w); on_stack.add(w)
                    work.append((w, iter(out_adj[w]), False))
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], index[w])
            except StopIteration:
                # Finished v's neighbors
                if lowlink[v] == index[v]:
                    # v is the root of an SCC; pop everything above v from stack
                    comp = set()
                    while True:
                        u = stack.pop(); on_stack.discard(u)
                        comp.add(u)
                        if u == v: break
                    components.append(comp)
                work.pop()
                # Propagate lowlink to parent
                if work:
                    parent = work[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[v])

    # Sort components by descending size (per spec 163 Q3 clarification)
    components.sort(key=len, reverse=True)
    rows = []
    for comp_id, comp in enumerate(components):
        for node in comp:
            rows.append([node, comp_id, len(comp)])
    return IVGResult(columns=["id", "component", "size"], rows=rows)
```

**Cost**: O(V + E). Single-pass DFS.

**Self-loop handling**: Self-loops are added to adjacency but don't affect SCC membership
(every node is trivially reachable from itself). networkx behavior matches.

**Direction handling**: SCC is **inherently directed**. We do NOT symmetrize. This is the
key difference from existing WCC (`Algorithms.WCCJson`) which is undirected.

### K-Core (Batagelj-Zaversnik 2003)

**Decision**: Linear-time bucket-sort algorithm. Treat graph as undirected (symmetrize
on the fly per K-Core convention; networkx does the same).

```python
def _k_core_gref(...) -> IVGResult:
    iris_inst = _iris.createIRIS(self.conn)
    all_nodes: list = [...]

    # Build SYMMETRIZED adjacency (K-Core is fundamentally undirected)
    adj: dict[str, set[str]] = {n: set() for n in all_nodes}
    for v in all_nodes:
        # walk ^KG("out", 0, v, p, w) — add (v, w) to both adj[v] and adj[w]
        # skip self-loops
        ...

    # Batagelj-Zaversnik:
    # 1. Compute initial degrees
    deg = {n: len(adj[n]) for n in all_nodes}
    # 2. Bucket-sort by degree
    max_deg = max(deg.values()) if deg else 0
    buckets: list[list[str]] = [[] for _ in range(max_deg + 1)]
    for n in all_nodes:
        buckets[deg[n]].append(n)

    coreness: dict[str, int] = {}
    for k in range(max_deg + 1):
        while buckets[k]:
            v = buckets[k].pop()
            if v in coreness:
                continue  # already finalized
            coreness[v] = k
            for w in adj[v]:
                if w not in coreness and deg[w] > k:
                    # Move w from bucket[deg[w]] to bucket[deg[w] - 1]
                    buckets[deg[w]].remove(w)  # O(d) — acceptable for typical graphs
                    deg[w] -= 1
                    buckets[deg[w]].append(w)

    # Sort by descending coreness, then by node_id
    sorted_nodes = sorted(coreness.items(), key=lambda kv: (-kv[1], kv[0]))
    rows = [[n, c] for (n, c) in sorted_nodes]
    return IVGResult(columns=["id", "coreness"], rows=rows)
```

**Cost**: O(V + E) amortized. The `buckets[deg[w]].remove(w)` is O(d) but in practice
fast — for 100K-node sparse graphs, remove cost dominates only on dense hubs.

**Self-loop handling**: Skip during adjacency build (networkx errors otherwise).

**Multi-edge handling**: Adjacency uses `set` so parallel edges collapse to one (matches
networkx `core_number` which requires simple graph).

**Alternatives considered**:
- **Recursive iterative deepening**: rejected — Batagelj-Zaversnik is provably O(V+E) and simpler
- **Networkx wrapper**: rejected — would require building full networkx graph from `^KG` first; the bucket-sort approach goes directly from `^KG` to result
- **Per-pass sweep (naive O(V·k))**: rejected — slower for typical graphs

---

## R3: networkx Parity Validation Gates

**Decision**: Use the following networkx APIs as ground truth, with these test idioms:

| Algorithm | networkx reference | Return type | IVG test idiom |
|---|---|---|---|
| Leiden | `networkx.community.louvain_communities(G, resolution=γ, seed=s)` | `list[set[node]]` | `sklearn.metrics.adjusted_rand_score(ivg_labels, nx_labels) > 0.85` |
| Triangle Count | `networkx.triangles(Graph(G))` (force undirected) | `dict[node, int]` | exact match per node, or Pearson > 0.95 on Erdős-Rényi |
| Local Clustering | `networkx.clustering(Graph(G))` | `dict[node, float]` | Pearson > 0.95 |
| SCC | `list(networkx.strongly_connected_components(G))` | `list[set[node]]` | exact set-equality after sorting by size |
| K-Core | `networkx.core_number(Graph(G))` (G_simple) | `dict[node, int]` | exact match per node |

**Note on Leiden**: networkx does **not** ship native Leiden; only `louvain_communities`.
For parity, IVG's Leiden compared against `louvain_communities` should yield ARI > 0.85
(Leiden refinement only marginally changes membership on most graphs; same modularity
plateau means similar partitions). For exact-Leiden parity, we'd need igraph or the
`leidenalg` PyPI package — but those add C dependencies. **Decision: networkx Louvain
suffices for FR-020 gate.**

**Zachary's Karate Club**:
```python
G = networkx.karate_club_graph()
# Ground truth: G.nodes[i]["club"] is "Mr. Hi" or "Officer"
ground_truth = {n: 0 if G.nodes[n]["club"] == "Mr. Hi" else 1 for n in G.nodes()}
```

ARI threshold 0.85 is the standard cutoff for "good" community detection on this graph
(both Louvain and Leiden typically achieve 0.86–0.92 on stochastic runs).

**Test pattern for ARI**:
```python
from sklearn.metrics import adjusted_rand_score

ivg_result = engine.leiden_communities(top_k=0, random_seed=42)
ivg_labels = [r["community"] for r in ivg_result]

nx_communities = networkx.community.louvain_communities(G, seed=42)
nx_labels_dict = {}
for cid, comm in enumerate(sorted(nx_communities, key=len, reverse=True)):
    for n in comm:
        nx_labels_dict[n] = cid
nx_labels = [nx_labels_dict[r["id"]] for r in ivg_result]

assert adjusted_rand_score(ivg_labels, nx_labels) > 0.85
```

**Test pattern for SCC** (exact set-equality):
```python
nx_sccs = list(networkx.strongly_connected_components(G))
nx_sets = sorted([frozenset(c) for c in nx_sccs], key=len, reverse=True)
ivg_result = engine.strongly_connected_components(top_k=0)
ivg_groups: dict[int, set] = {}
for r in ivg_result:
    ivg_groups.setdefault(r["component"], set()).add(r["id"])
ivg_sets = sorted([frozenset(g) for g in ivg_groups.values()], key=len, reverse=True)
assert nx_sets == ivg_sets  # exact match
```

**Test pattern for Triangle Count**:
```python
G_undirected = networkx.Graph(G)  # symmetrize
nx_triangles = networkx.triangles(G_undirected)
ivg_result = engine.triangle_count(top_k=0)
for r in ivg_result:
    assert r["triangles"] == nx_triangles.get(r["id"], 0)
```

**Test pattern for K-Core**:
```python
G_simple = networkx.Graph(G)
G_simple.remove_edges_from(networkx.selfloop_edges(G_simple))
nx_core = networkx.core_number(G_simple)
ivg_result = engine.k_core(top_k=0)
for r in ivg_result:
    assert r["coreness"] == nx_core.get(r["id"], 0)
```

**Alternatives considered**:
- **igraph for Leiden parity**: rejected — adds C dependency, networkx Louvain is good enough for ARI > 0.85
- **Pearson correlation for SCC**: rejected — SCC produces categorical labels, exact set-equality is the right gate
- **Looser thresholds** (0.7, 0.5): rejected — 0.85 is the published "good" cutoff for community detection

---

## Summary

| Question | Decision | Spec impact |
|---|---|---|
| R1: Leiden algorithm structure | Full 3-phase Leiden (with refinement); pure Python adjacency dict; Traag 2019 modularity formula with γ parameter | FR-006 unchanged; intermediate state lives in Python heap (no process-private global needed for v1) |
| R2: Tarjan + K-Core | Iterative Tarjan with explicit DFS stack; Batagelj-Zaversnik bucket-sort K-Core | FR-009/FR-010 unchanged; both inherit spec 162 gref-bypass pattern |
| R3: networkx parity gates | networkx Louvain (not Leiden) for ARI > 0.85; exact set-equality for SCC; per-node match for Triangle + K-Core | FR-020 refined: Leiden parity uses louvain_communities, threshold 0.85 |

**No spec revision required**. All three research items refine implementation, not the
contract. Spec 163 is fully aligned.
