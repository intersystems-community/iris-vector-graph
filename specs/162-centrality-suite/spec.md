# Spec 162: Centrality Suite — Degree, Betweenness, Closeness, Eigenvector

**Feature Branch**: `162-centrality-suite`
**Created**: 2026-05-27
**Status**: Draft
**Related**: spec 156 (GraphStore Protocol), spec 161 (Admin API)

---

## Motivation

IVG ships **one** centrality algorithm today: Personalized PageRank (`Graph.KG.PageRank.RunJson`)
plus Global PageRank (`PageRankGlobalJson`). Neo4j GDS ships **five** core centralities
(Degree, Betweenness, Closeness, Eigenvector, Article Rank) plus PageRank, and customers
expect every one of them. Of those five, only Degree is implicit in IVG today (it's already
maintained in `^KG("deg", node)` and `^KG("degp", node, pred)` but not exposed).

This is the lowest-cost, highest-visibility coverage gap to close. All four algorithms in
this spec ride on infrastructure that already exists:

| Algorithm | Reuses |
|---|---|
| Degree Centrality | `^KG("deg")` and `^KG("degp")` (zero new traversal) |
| Betweenness Centrality | `Graph.KG.Traversal.BFSFastJsonSorted` (per-source BFS, Brandes' algorithm) |
| Closeness Centrality | Same per-source BFS — harmonic variant by default |
| Eigenvector Centrality | `Graph.KG.PageRank.cls` power-iteration loop, minus damping |

No new Rust callouts. No new IRIS deps. No schema changes. Pure ObjectScript over `^KG`.

**Out of scope for this spec**: Article Rank (PageRank variant, low demand), Katz centrality
(eigenvector variant, lower demand), HITS Hubs/Authorities (alpha in GDS — defer). These
are candidates for a follow-up spec if customer demand emerges.

---

## Clarifications

### Session 2026-05-27

- Q: How should concurrent graph mutations during a long-running Betweenness or Closeness run be handled? → A: **Best-effort, document the contract**. Algorithm reads `^KG` live; concurrent `create_edge`/`delete_edge` calls during a multi-second run may produce slightly inconsistent scores (some sources see the new edge, earlier ones don't). Documented as "run on quiescent graph for reproducibility." Matches Neo4j GDS behavior. No snapshot copy, no graph-wide lock.

- Q: Should long-running centrality operations support progress reporting? → A: **Optional `progress_callback=lambda current, total: ...` on Python wrappers only**. Matches existing IVG pattern (`embed_nodes`, `load_obo`, `embed_edges`, `bulk_create_edges`). Implementation: when callback is provided, the Python wrapper drives a per-source iteration loop, calling `Graph.KG.Centrality.<Algo>ProcessSource` once per source and firing the callback between sources. When callback is `None`, a single `Graph.KG.Centrality.<Algo>Json` call runs the entire algorithm in ObjectScript. **Note**: an earlier design proposed a daemon thread polling `^||CENT.progress` — this was rejected during R3 research because process-private globals are not visible across IRIS connections. Cypher and Bolt callers do not see this parameter.

- Q: How many result rows should each centrality classmethod return? → A: **Configurable via `topK` parameter, default 10,000**. All four ObjectScript classmethods gain `topK As %Integer = 10000`; Python wrappers expose `top_k=10000`. `top_k=0` means uncapped, with `RuntimeWarning` emitted by the Python wrapper for graphs >100K nodes (caller acknowledges the JSON size cost). Matches Neo4j GDS `topK` convention. Cypher procedures forward the parameter via map syntax: `CALL ivg.betweenness({sampleSize: 100, topK: 50}) YIELD node, score`.

- Q: How does Betweenness handle memory pressure when per-source predecessor lists grow huge on high-fanout graphs? → A: **Per-source memory budget with graceful skip**. Configurable budget parameter `memBudgetMB As %Integer = 256` on `BetweennessJson`. After each source's forward BFS completes, the algorithm checks `^||BC.preds` total subscript count vs. the budget (rough estimate: 1 subscript ≈ 100 bytes). If exceeded, the source's `^||BC` accumulators are killed, the source is skipped, a warning is appended to `^IVG.warnings("centrality", $H, source)` with reason `"BC mem budget exceeded for source X"`, and the algorithm continues. Final result is marked approximate via a `"warnings"` field on the IVGResult metadata. Matches Neo4j GDS philosophy of "approximate when bounded."

- Q: How should `weighted=true` be handled in v1 (weighted variants are deferred to Phase 2)? → A: **Don't accept `weighted` parameter in v1**. The procedure-call map parameter is undocumented; passing it produces an `unknown parameter "weighted"` error from the Cypher translator (standard map-parameter validation). Phase 2 adds it cleanly without API breakage — Cypher map parameters are forward-extensible by design.

- Q: Should Betweenness sample sources or run exact? → A: **Both**. Default sample size
  `0` = exact (every source). Caller passes `sampleSize > 0` to randomly sample sources
  (Brandes-Pich approximation). Exact is feasible for graphs ≤100K nodes; sampling is
  required above that.
- Q: Should Closeness use harmonic or classical formula? → A: **Harmonic by default**
  (`sum(1/d(u,v))` over reachable v). Classical (`(n-1)/sum(d(u,v))`) is brittle in
  disconnected graphs — returns 0 for any node that can't reach all others. Harmonic
  handles disconnected components correctly. Add `formula="classical"|"harmonic"` parameter
  for callers who need GDS bit-exact compatibility.
- Q: Eigenvector Centrality vs. global PageRank — what's the user-visible difference?
  → A: PageRank has damping (`α=0.85` typically) which redistributes 15% of mass uniformly
  each iteration. Eigenvector has no damping — purely follows edges. Mathematically:
  Eigenvector = PageRank with α=1.0 and no teleport. Implementation reuses
  `PageRankGlobalJson` with damping=1.0 path; only difference is convergence handling
  (no teleport means dangling nodes need explicit zeroing).
- Q: Direction handling — does Betweenness count both inbound and outbound paths?
  → A: Configurable via `direction` parameter, matching `BFSFastJson`'s convention:
  `"out"` (default) | `"in"` | `"both"`. GDS treats Betweenness as inherently undirected
  on an undirected projection; we let the caller decide.
- Q: How are results returned to Cypher callers? → A: Same shape as `ivg.ppr` — `YIELD node, score`.
  All four centralities expose this identical signature.
- Q: Does Degree Centrality need normalization? → A: Yes — return both `degree` (raw count)
  and `score` (normalized to `degree / (n-1)` matching GDS). Cypher callers can
  `RETURN node, score` for ranking or `RETURN node, score, degree` for raw counts.
- Q: For non-IRIS stores, how does this interact with `GraphStore` protocol (spec 156)?
  → A: Each centrality becomes a new `GraphStore` method (`execute_degree_centrality`,
  `execute_betweenness`, etc.). `IRISGraphStore` implements them via the ObjectScript
  classmethods below. `ArnoFjallStore` / `ArnoGlobalsStore` get default Python fallbacks
  using neighbor-iteration via `store.execute_bfs()` — slower but functional. The
  `capabilities()` dict gains `degree_centrality`, `betweenness`, `closeness`,
  `eigenvector` keys.

---

## Architecture

### Class layout

```
iris_src/src/Graph/KG/
  Centrality.cls          ← NEW — all four centrality algorithms
  PageRank.cls            ← UNCHANGED — keep PPR + global PageRank where they are
  Algorithms.cls          ← UNCHANGED — WCC + CDLP stay
```

`Centrality.cls` is the new home. Existing `PageRank.cls` stays unchanged so PPR/PageRank
keep working without any compile-time risk to in-flight bug fixes.

### Method signatures on `Graph.KG.Centrality`

```objectscript
Class Graph.KG.Centrality Extends %RegisteredObject [ SqlSchemaName = Graph_KG ]
{

/// Degree Centrality.
/// Returns each node's out-degree (or in-degree, or total-degree) normalized to (n-1).
///
/// @param direction  "out" (default) | "in" | "both"
/// @param predicate  Optional predicate filter — empty string = all predicates
/// @param topK       Max rows to return (default 10000; 0 = uncapped)
/// @returns JSON: [{"id":"node","score":0.42,"degree":17}, ...] sorted desc by score
ClassMethod DegreeCentralityJson(direction As %String = "out", predicate As %String = "", topK As %Integer = 10000) As %String

/// Betweenness Centrality (Brandes' algorithm).
/// Counts shortest-path passages through each node.
///
/// @param sampleSize    0 = exact (every source); N>0 = randomly sample N sources
/// @param direction     "out" (default) | "in" | "both"
/// @param maxHops       Cap on BFS depth (default 0 = unlimited; useful for huge graphs)
/// @param topK          Max rows to return (default 10000; 0 = uncapped)
/// @param memBudgetMB   Per-source predecessor accumulator cap in MB (default 256).
///                       Sources exceeding the budget are skipped with a warning;
///                       final result is marked approximate.
/// @returns JSON: [{"id":"node","score":12345.6}, ...] sorted desc by score
ClassMethod BetweennessJson(sampleSize As %Integer = 0, direction As %String = "out", maxHops As %Integer = 0, topK As %Integer = 10000, memBudgetMB As %Integer = 256) As %String

/// Closeness Centrality (harmonic by default).
///
/// @param formula     "harmonic" (default) | "classical"
/// @param direction   "out" (default) | "in" | "both"
/// @param maxHops     Cap on BFS depth (default 0 = unlimited)
/// @param topK        Max rows to return (default 10000; 0 = uncapped)
/// @returns JSON: [{"id":"node","score":0.42}, ...] sorted desc by score
ClassMethod ClosenessJson(formula As %String = "harmonic", direction As %String = "out", maxHops As %Integer = 0, topK As %Integer = 10000) As %String

/// Eigenvector Centrality.
/// Power-iteration over adjacency matrix without damping (= PageRank with α=1).
///
/// @param maxIter   Max iterations (default 30)
/// @param tol       Convergence tolerance (default 1e-6)
/// @param topK      Max rows to return (default 10000; 0 = uncapped)
/// @returns JSON: [{"id":"node","score":0.42}, ...] sorted desc by score
ClassMethod EigenvectorJson(maxIter As %Integer = 30, tol As %Double = 0.000001, topK As %Integer = 10000) As %String

}
```

All four methods follow the same pattern as `PageRank.RunJson`:
- Pure ObjectScript walking `^KG` globals
- Process-private global `^||CENT(-score, node)` for descending sort
- JSON array result, top 10,000 nodes
- Empty result `"[]"` on error or empty graph (never throws)

### Python engine layer

Add to `IRISGraphEngine`:

```python
def degree_centrality(
    self,
    direction: str = "out",
    predicate: Optional[str] = None,
    top_k: int = 10000,
) -> list[dict]:
    """
    Returns: [{"id": str, "score": float, "degree": int}, ...] sorted desc.
    top_k=0 returns all nodes (RuntimeWarning emitted for graphs >100K nodes).
    """
    return self._store.execute_degree_centrality(direction, predicate or "", top_k)

def betweenness_centrality(
    self,
    sample_size: int = 0,
    direction: str = "out",
    max_hops: int = 0,
    top_k: int = 10000,
    mem_budget_mb: int = 256,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]:
    """
    Returns: [{"id": str, "score": float}, ...] sorted desc.
    sample_size=0 means exact (every source). Use sampling for graphs >100K nodes.
    top_k=0 returns all nodes (RuntimeWarning emitted for graphs >100K nodes).
    mem_budget_mb caps per-source predecessor accumulator size; sources exceeding
    the budget are skipped (warning logged) and the final result is marked approximate.
    progress_callback(current, total) invoked every 500ms while algorithm runs;
    `current` is sources processed, `total` is total sources to process.

    Result list may include a final dict {"_approximate": True, "_skipped_sources": N}
    when memory-budget skips occurred during the run.
    """
    return self._store.execute_betweenness(
        sample_size, direction, max_hops, top_k, mem_budget_mb, progress_callback
    )

def closeness_centrality(
    self,
    formula: str = "harmonic",
    direction: str = "out",
    max_hops: int = 0,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]:
    """
    Returns: [{"id": str, "score": float}, ...] sorted desc.
    Harmonic handles disconnected components; classical does not.
    top_k=0 returns all nodes (RuntimeWarning emitted for graphs >100K nodes).
    progress_callback fires every 500ms with (sources_processed, total_sources).
    """
    return self._store.execute_closeness(formula, direction, max_hops, top_k, progress_callback)

def eigenvector_centrality(
    self,
    max_iter: int = 30,
    tol: float = 1e-6,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]:
    """
    Returns: [{"id": str, "score": float}, ...] sorted desc.
    top_k=0 returns all nodes (RuntimeWarning emitted for graphs >100K nodes).
    progress_callback fires every 500ms with (iter_done, max_iter).
    """
    return self._store.execute_eigenvector(max_iter, tol, top_k, progress_callback)
```

### GraphStore protocol additions

Append to `iris_vector_graph/store_protocol.py`:

```python
def execute_degree_centrality(
    self, direction: str, predicate: str
) -> IVGResult:
    """
    Returns IVGResult with columns ["id", "score", "degree"].
    """
    ...

def execute_betweenness(
    self, sample_size: int, direction: str, max_hops: int
) -> IVGResult:
    """
    Returns IVGResult with columns ["id", "score"].
    """
    ...

def execute_closeness(
    self, formula: str, direction: str, max_hops: int
) -> IVGResult:
    """
    Returns IVGResult with columns ["id", "score"].
    """
    ...

def execute_eigenvector(
    self, max_iter: int, tol: float
) -> IVGResult:
    """
    Returns IVGResult with columns ["id", "score"].
    """
    ...
```

`capabilities()` gains four new keys: `degree_centrality`, `betweenness`, `closeness`,
`eigenvector` — all `True` for `IRISGraphStore`.

### Cypher procedure surface

Translator additions in `iris_vector_graph/cypher/translator.py`:

```cypher
-- Degree centrality across the whole graph
CALL ivg.degreeCentrality() YIELD node, score, degree
RETURN node, score ORDER BY score DESC LIMIT 10

-- Filtered to one predicate, inbound direction
CALL ivg.degreeCentrality({direction: 'in', predicate: 'CITES'}) YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 10

-- Betweenness: sample 1000 sources for speed on a 1M-node graph
CALL ivg.betweenness({sampleSize: 1000}) YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 20

-- Closeness centrality (harmonic, default)
CALL ivg.closeness() YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 20

-- Eigenvector centrality
CALL ivg.eigenvector({maxIter: 50}) YIELD node, score
RETURN node, score ORDER BY score DESC LIMIT 20
```

Each procedure follows the existing `_translate_ppr` pattern — emit a CTE with
`(node_id AS node, score, ...)` columns and pass through to `ORDER BY` / `LIMIT`.

---

## Algorithm details

### 1. Degree Centrality

Already in `^KG("deg", node)` and `^KG("degp", node, pred)`. The algorithm is essentially
a global iteration:

```objectscript
ClassMethod DegreeCentralityJson(direction As %String = "out", predicate As %String = "") As %String
{
    Set nodeCount = 0
    Set node = ""
    For {
        Set node = $Order(^KG("deg", node))
        Quit:node=""
        Set nodeCount = nodeCount + 1
    }
    If nodeCount <= 1 Return "[]"
    Set norm = 1.0 / (nodeCount - 1)
    
    Kill ^||CENT
    Set node = ""
    For {
        Set node = $Order(^KG("deg", node))
        Quit:node=""
        
        Set deg = 0
        If predicate = "" {
            // All predicates — direction-aware
            If direction = "out" {
                Set deg = +$Get(^KG("deg", node))
            } ElseIf direction = "in" {
                // Walk ^KG("in", 0, node, p) and count
                Set p = ""
                For {
                    Set p = $Order(^KG("in", 0, node, p))
                    Quit:p=""
                    Set s = ""
                    For {
                        Set s = $Order(^KG("in", 0, node, p, s))
                        Quit:s=""
                        Set deg = deg + 1
                    }
                }
            } Else {
                Set deg = +$Get(^KG("deg", node))  // out
                // + in count (same loop as above)
            }
        } Else {
            // Specific predicate
            If direction = "out" {
                Set deg = +$Get(^KG("degp", node, predicate))
            } Else {
                // walk ^KG("in", 0, node, predicate) ...
            }
        }
        
        Set score = deg * norm
        Set ^||CENT(-score, node) = deg
    }
    
    // ... emit JSON top 10,000 (same boilerplate as PageRank.RunJson)
}
```

**Cost**: O(n) for `direction="out", predicate=""` — single `$Order` walk. Higher for
inbound or filtered cases — proportional to edges scanned.

### 2. Betweenness Centrality (Brandes 2001)

Brandes' algorithm runs single-source shortest path from each source, accumulates
dependencies during a reverse-BFS pass, and sums them to per-node betweenness scores.

```
For each source s:
    Run BFS from s, recording predecessors π(v) and σ(v) [number of shortest paths to v]
    Process nodes in reverse BFS order:
        δ(v) ← 0 initially
        For each w with v ∈ π(w):
            δ(v) += (σ(v) / σ(w)) * (1 + δ(w))
    For each v ≠ s:
        BC(v) += δ(v)
```

Implementation: leverage existing `BFSFastJsonSorted` for the forward pass (it gives us
hop-ordered nodes), then post-process in ObjectScript for the dependency accumulation.

**Sampling (sampleSize > 0)**: Brandes-Pich estimator — pick `sampleSize` random sources,
multiply final BC values by `n / sampleSize`. Standard variance-reduction trick from
the Bader & Madduri paper.

**Storage during run**: process-private globals to avoid `^KG` writes:
- `^||BC.bc(v)` — accumulating BC score
- `^||BC.sigma(v)` — shortest path count from current source
- `^||BC.dist(v)` — distance from current source
- `^||BC.preds(v, p)` — predecessors of v
- `^||BC.stack` — BFS-order stack for reverse processing

**Cost**: O(V·E) exact, O(sampleSize·E) with sampling. Brandes is the gold-standard
algorithm — there is no asymptotically faster exact algorithm.

### 3. Closeness Centrality

Run BFS from each node, sum reciprocal distances:

```
For each source s:
    Run BFS from s
    For each reachable v with distance d(s,v):
        harmonic_sum(s) += 1.0 / d(s,v)    [skip s itself]
    closeness(s) = harmonic_sum(s) / (n - 1)
```

For classical formula: `closeness(s) = (n-1) / sum(d(s,v) for reachable v)` — undefined
if any node unreachable, hence the harmonic default.

Reuses `BFSFastJsonSorted` per source. **Cost**: O(V·E). Same complexity as Betweenness
but simpler accumulation (no reverse pass needed).

### 4. Eigenvector Centrality

`PageRank.cls` already does power iteration. **Eigenvector reuses the For/While/Kill/Merge
*structure* of PageRank.cls, but uses different math** — power iteration over raw adjacency
`A`, L2-normalized each step, no damping, no teleport:

```
Initialize: x(v) = 1/n for all v
Repeat until convergence:
    For each (u, v) ∈ E:
        x'(v) += x(u)              # Note: NOT divided by out_degree(u) — this is A·x, not M·x
    Normalize: x' /= ||x'||₂
    x ← x'
```

This is **NOT** equivalent to `PageRankGlobalJson(damping=1.0)` — that runs `M = D⁻¹A`
(transition matrix), not `A` (raw adjacency). Eigenvector centrality is the principal
eigenvector of `A`. Implementation will be a separate iteration loop in `Centrality.cls`,
copying the For/Kill/Merge skeleton from `PageRankGlobalJson` but using the raw-adjacency
matrix-vector product.

**Dangling-node handling**: nodes with `deg=0` contribute 0 to all neighbors. Without
teleport, their final score will be 0. This is the canonical eigenvector-centrality
behavior and matches `networkx.eigenvector_centrality_numpy`.

**Convergence**: tolerance check on max delta. Default `tol=1e-6` (PageRank uses 1e-4;
eigenvector needs tighter because there's no damping to stabilize).

---

## User Scenarios & Testing

### US1 — Degree centrality returns top influencers (P0)

```python
result = engine.degree_centrality()
top = result[0]
assert top["id"] is not None
assert 0.0 <= top["score"] <= 1.0
assert isinstance(top["degree"], int)
```

### US2 — Cypher CALL ivg.degreeCentrality (P0)

```cypher
CALL ivg.degreeCentrality() YIELD node, score, degree
RETURN node, score, degree ORDER BY score DESC LIMIT 5
```

Returns a 5-row IVGResult where `node` is a node_id string, `score` is normalized
degree centrality, `degree` is raw count.

### US3 — Predicate-filtered degree (P1)

```python
# How many things "cite" each paper?
inbound_citations = engine.degree_centrality(direction="in", predicate="CITES")
```

### US4 — Betweenness on small graph is exact (P0)

```python
# 10K-node graph
result = engine.betweenness_centrality(sample_size=0)
# Verify against networkx.betweenness_centrality on same graph
```

### US5 — Betweenness sampling for huge graph (P1)

```python
# 1M-node graph: exact infeasible, use sampling
result = engine.betweenness_centrality(sample_size=1000)
# Top-N rankings stable across sample seeds (smoke test)
```

### US6 — Closeness handles disconnected components (P0)

```python
# Graph with two disconnected cliques A and B
result = engine.closeness_centrality(formula="harmonic")
# Both A-nodes and B-nodes have non-zero scores (harmonic doesn't break)

result_classical = engine.closeness_centrality(formula="classical")
# A-nodes and B-nodes both score 0.0 (can't reach the other component)
```

### US7 — Eigenvector centrality on cycle (P0)

```python
# 5-node directed cycle: a→b→c→d→e→a
# All nodes equivalent — eigenvector should be uniform 1/√5
result = engine.eigenvector_centrality(max_iter=50)
scores = [r["score"] for r in result]
assert max(scores) - min(scores) < 0.01  # all approximately equal
```

### US8 — Centrality results round-trip through Bolt driver (P1)

```python
from neo4j import GraphDatabase
driver = GraphDatabase.driver("bolt://localhost:7687")
with driver.session() as session:
    rows = list(session.run(
        "CALL ivg.betweenness({sampleSize: 100}) YIELD node, score "
        "RETURN node, score ORDER BY score DESC LIMIT 5"
    ))
    assert len(rows) == 5
    assert all(r["score"] >= 0 for r in rows)
```

### US9 — `capabilities()` reflects new methods (P1)

```python
caps = engine._store.capabilities()
assert caps["degree_centrality"] is True
assert caps["betweenness"] is True
assert caps["closeness"] is True
assert caps["eigenvector"] is True
```

### US10 — MockGraphStore can stub centrality (P2)

```python
class MockStore:
    def execute_betweenness(self, sample_size, direction, max_hops):
        return IVGResult(columns=["id", "score"], rows=[["n1", 0.9]])
    def capabilities(self):
        return {"betweenness": True, "native_sql": False, ...}

engine = IRISGraphEngine(mock_conn, store=MockStore())
result = engine.betweenness_centrality()
assert result == [{"id": "n1", "score": 0.9}]
```

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-001 | `Graph.KG.Centrality` ObjectScript class created in `iris_src/src/Graph/KG/Centrality.cls` | P0 |
| FR-002 | `Centrality.DegreeCentralityJson(direction, predicate, topK)` returns JSON with `id`, `score`, `degree` columns (see also FR-024 for `topK`) | P0 |
| FR-003 | `Centrality.BetweennessJson(sampleSize, direction, maxHops, topK, memBudgetMB)` implements Brandes' algorithm; `sampleSize=0` is exact, `sampleSize>0` is Brandes-Pich approximation (see also FR-024 for `topK`, FR-026 for `memBudgetMB`) | P0 |
| FR-004 | `Centrality.ClosenessJson(formula, direction, maxHops, topK)` supports `"harmonic"` (default) and `"classical"` (see also FR-024 for `topK`) | P0 |
| FR-005 | `Centrality.EigenvectorJson(maxIter, tol, topK)` runs power iteration over raw adjacency `A` (NOT `M = D⁻¹A`), L2-normalized each step (see also FR-024 for `topK`; eigenvector ≠ PageRank with α=1, see research.md R2) | P0 |
| FR-006 | All four classmethods return `"[]"` on empty graph or invalid input — never throw | P0 |
| FR-007 | All four classmethods sort results descending by score, return up to `topK` rows (default 10,000); `topK=0` means uncapped | P0 |
| FR-008 | Process-private globals (`^||CENT`, `^||BC.*`) cleaned up at method exit | P0 |
| FR-009 | `engine.degree_centrality()`, `betweenness_centrality()`, `closeness_centrality()`, `eigenvector_centrality()` Python wrappers added to `IRISGraphEngine` | P0 |
| FR-010 | Each Python wrapper validates inputs via Pydantic schema (matches existing `_validate.py` pattern) | P1 |
| FR-011 | `GraphStore` Protocol gains `execute_degree_centrality`, `execute_betweenness`, `execute_closeness`, `execute_eigenvector` methods | P0 |
| FR-012 | `IRISGraphStore` implements all four `execute_*` methods via `_call_classmethod("Graph.KG.Centrality", ...)` | P0 |
| FR-013 | `capabilities()` dict gains `degree_centrality`, `betweenness`, `closeness`, `eigenvector` keys (all `True` for `IRISGraphStore`) | P0 |
| FR-014 | Engine fallback path: if `store.capabilities()` lacks an algorithm, engine raises `NotImplementedError` with clear message — no silent Python fallback in this spec | P1 |
| FR-015 | Cypher translator handles `CALL ivg.degreeCentrality(...)`, `ivg.betweenness(...)`, `ivg.closeness(...)`, `ivg.eigenvector(...)` — all yielding `node, score` (degree adds `degree` column) | P0 |
| FR-016 | Cypher procedures accept map parameters: `CALL ivg.betweenness({sampleSize: 100, direction: 'out'})` | P1 |
| FR-017 | All four centralities exposed via `engine.list_indexes()` admin endpoint as `algorithm: centrality` entries (informational, matches Neo4j GDS convention) | P2 |
| FR-018 | `iris_vector_graph/__init__.py` exports `degree_centrality`, `betweenness_centrality`, `closeness_centrality`, `eigenvector_centrality` as engine method names (no top-level functions) | P1 |
| FR-019 | Existing `engine.kg_PAGERANK()` and `Graph.KG.PageRank.cls` unchanged — no regression risk | P0 |
| FR-020 | All four algorithms tested against networkx reference implementations on a 100-node toy graph (correctness gate, not perf) | P0 |
| FR-021 | All four classmethods read `^KG` live — no snapshot, no lock; concurrent mutations during a run may produce inconsistent scores. Docstrings + `docs/CENTRALITY.md` state: "run on a quiescent graph for reproducible results." Matches Neo4j GDS contract | P0 |
| FR-022 | `betweenness_centrality()`, `closeness_centrality()`, `eigenvector_centrality()` accept optional `progress_callback: Callable[[int, int], None]` parameter. When `None`: single `<Algo>Json` ObjectScript call runs the full algorithm. When provided: Python wrapper drives per-source iteration via `<Algo>Init` / `<Algo>ProcessSource` / `<Algo>Finalize` / `<Algo>Cleanup` ObjectScript helpers, firing callback between sources. All four phases must execute on the same IRIS connection (process-private global lifetime). `degree_centrality()` does not need progress (single `$Order` walk). Zero overhead when callback is `None` | P1 |
| FR-023 | `progress_callback` is Python-only — not exposed via Cypher procedures or Bolt API. Cypher callers run synchronously without progress | P1 |
| FR-024 | All four ObjectScript classmethods accept `topK As %Integer = 10000` parameter; Python wrappers expose `top_k=10000`; `top_k=0` means uncapped and the Python wrapper emits `RuntimeWarning` when graph has >100K nodes | P1 |
| FR-025 | Cypher procedures forward `topK` via map syntax: `CALL ivg.betweenness({sampleSize: 100, topK: 50}) YIELD node, score` — translator extracts `topK` from procedure-call map and passes through | P1 |
| FR-026 | `BetweennessJson` accepts `memBudgetMB As %Integer = 256` parameter; algorithm checks `^||BC.preds` size after each source's BFS forward pass; sources exceeding the budget are skipped with `^IVG.warnings("centrality", $H, source) = "BC mem budget exceeded"` and counted in a `_skipped_sources` total | P1 |
| FR-027 | When any sources are skipped due to `memBudgetMB`, the result IVGResult includes `metadata.approximate = True` and `metadata.skipped_sources = N`; Python wrapper exposes these via final dict `{"_approximate": True, "_skipped_sources": N}` appended to the result list | P1 |
| FR-028 | `engine.get_centrality_warnings()` reads `^IVG.warnings("centrality")` and returns the last 50 entries — operations log for skipped sources, OOM events, etc. | P2 |
| FR-029 | Cypher procedure-call map parameters do not include `weighted` in v1; the translator's map-parameter validator rejects unknown keys with `unknown parameter "weighted"`. Phase 2 will add weighted variants without breaking v1 callers (Cypher map parameters are forward-extensible) | P1 |

---

## Non-Functional Requirements

| ID | Requirement |
|----|-------------|
| NFR-001 | Degree centrality completes in <100ms on a 1M-node graph (single `$Order` walk) |
| NFR-002 | Closeness centrality completes in <60s on a 100K-node graph with `maxHops=4` (per-source BFS) |
| NFR-003 | Betweenness centrality with `sampleSize=1000` completes in <60s on a 1M-node graph |
| NFR-004 | Eigenvector centrality converges in <30 iterations for connected graphs (matches PageRank convergence behavior) |
| NFR-005 | Memory: process-private globals freed at method exit; no `^KG` writes during centrality runs |
| NFR-006 | Bit-exact match with networkx on a 100-node toy graph (rel error <1e-4 for floating point) |

---

## File Changes

| File | Change |
|------|--------|
| `iris_src/src/Graph/KG/Centrality.cls` | **NEW** — four ClassMethod implementations (~600 lines) |
| `iris_vector_graph/store_protocol.py` | **MODIFY** — add 4 protocol methods + 4 capability keys |
| `iris_vector_graph/stores/iris_sql_store.py` | **MODIFY** — implement 4 `execute_*` methods |
| `iris_vector_graph/engine.py` | **MODIFY** — add 4 Python wrapper methods, route through `self._store` |
| `iris_vector_graph/_validate.py` | **MODIFY** — add `DegreeCentralityInput`, `BetweennessInput`, `ClosenessInput`, `EigenvectorInput` Pydantic models |
| `iris_vector_graph/cypher/translator.py` | **MODIFY** — add `_translate_degree_centrality`, `_translate_betweenness`, `_translate_closeness`, `_translate_eigenvector` |
| `iris_vector_graph/__init__.py` | **MODIFY** — no new top-level exports (methods on engine only) |
| `tests/unit/test_centrality_unit.py` | **NEW** — input validation, capabilities, MockStore routing |
| `tests/unit/test_centrality_translator.py` | **NEW** — Cypher → SQL CTE translation for all 4 procedures |
| `tests/e2e/test_centrality_e2e.py` | **NEW** — live IRIS, networkx reference comparison, all 10 user scenarios |
| `tests/e2e/fixtures/centrality_graphs.py` | **NEW** — toy graph fixtures (100-node, disconnected components, cycle) |
| `docs/CENTRALITY.md` | **NEW** — Centrality reference doc with formulas, complexity, Cypher examples |
| `README.md` | **MODIFY** — add Centrality section to Graph Analytics |

---

## Migration Guide

**No breaking changes.** All existing code continues to work.

**For users who want to use centrality:**

```python
# Python API
engine = IRISGraphEngine(conn)
top_influencers = engine.degree_centrality(direction="in")
bottlenecks = engine.betweenness_centrality(sample_size=500)
hubs = engine.eigenvector_centrality()

# Cypher API
result = engine.execute_cypher("""
    CALL ivg.betweenness({sampleSize: 500}) YIELD node, score
    MATCH (n) WHERE n.node_id = node
    RETURN n.name AS name, score
    ORDER BY score DESC LIMIT 10
""")
```

---

## Open Questions

1. **Weighted variants**: GDS supports weighted Betweenness and weighted Closeness using
   Dijkstra instead of BFS. IVG already has `Graph.KG.Traversal.DijkstraJson`. Should we
   add `weighted=true` parameters to both?
   → **Phase 2** — out of scope for this spec. Current spec is unweighted only. Resolved
   by clarification 5 (2026-05-27): v1 does not accept `weighted` in the procedure-call
   map; the translator rejects it as an unknown parameter. Phase 2 adds weighted variants
   non-breakingly.

2. **Storing centrality scores back to the graph**: GDS supports a `mutate` mode that
   writes scores back as node properties. Should `engine.degree_centrality(write_to="prop_name")`
   exist?
   → **Defer**. Users who want this can do `for r in result: engine.set_node_property(r["id"], prop, r["score"])`.
   Adding a `write_to` param is convenient but couples a read-only algorithm to a write
   path that could fail mid-stream. Better as a separate method.

3. **Approximate Eigenvector via random projection**: For huge graphs (>10M nodes), exact
   eigenvector becomes expensive. GDS has no approximate variant. Should we?
   → **No**. Power iteration converges in ~30 iterations regardless of graph size; the
   per-iteration cost is O(E) which IVG handles fine via `^KG` walking.

4. **Article Rank, Katz, HITS**: Should we bundle these into spec 162?
   → **No**. Keep this spec tight. Article Rank is a PageRank variant (`α=0.85`,
   `damping_factor=avg_out_degree`); Katz is an eigenvector variant (`x = αAx + β`); HITS
   is two algorithms (hubs + authorities). Each deserves its own clarification round.
   Candidate for spec 166 if customer demand exists.

---

## Relationship to Other Specs

| Spec | Relationship |
|------|-------------|
| 156 (GraphStore Protocol) | Centrality methods become new `GraphStore` protocol methods; this spec follows the same pattern as `execute_ppr` / `execute_pagerank` |
| 161 (Admin API) | `/indexes` endpoint will list centrality algorithms as available "computed properties" (informational) |
| 163 (Communities — proposed) | Triangle Count and SCC could share the BFS infrastructure that Betweenness and Closeness use; co-location worth considering |
| 165 (Embeddings — proposed) | FastRP / Node2Vec could optionally consume centrality scores as feature inputs |

---

## Validation Plan

1. **Correctness**: Compare against `networkx.betweenness_centrality`, `closeness_centrality`,
   `eigenvector_centrality_numpy`, `degree_centrality` on a 100-node Erdős-Rényi graph.
   Pearson correlation ≥ 0.999 across all 4 algorithms.
2. **Performance**: Benchmark on the existing `tests/e2e/fixtures/` 10K- and 100K-node
   graphs. NFR-001 through NFR-004 must hold.
3. **Disconnected components**: Verify harmonic closeness returns non-zero for every
   reachable component (regression test on a graph with 3 disconnected cliques).
4. **Sampling stability**: Run Betweenness with `sampleSize=1000` 5 times with different
   random seeds; top-20 set overlap should be ≥80% (Spearman correlation).
5. **Bolt round-trip**: Run all 4 procedures via Bolt driver; results match direct engine
   calls bit-exactly.
