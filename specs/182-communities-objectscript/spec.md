# Feature Specification: Community Detection in ObjectScript (Communities.cls)

**Feature Branch**: `182-communities-objectscript`
**Created**: 2026-05-31
**Status**: Clarified
**Input**: Implement `Graph.KG.Communities` ObjectScript class so the four community-detection Cypher procedures (`ivg.leiden`, `ivg.triangleCount`, `ivg.scc`, `ivg.kcore`) work end-to-end via the SQL-function path, closing the 4 community xfail tests. Currently these algorithms exist only as Python LazyKG implementations; the SQL functions in `schema.py` reference `##class(Graph.KG.Communities).*Json` methods that do not exist.

## Context & Constraints

The four community algorithms already ship as validated Python implementations in `iris_vector_graph/stores/iris_sql_store.py`:
- `_leiden_lazykg` — delegates to the `leidenalg` C library (Traag 2019)
- `_triangle_count_lazykg` — symmetrized neighbor-intersection triangle count + LCC
- `_scc_lazykg` — iterative Tarjan (1972), directed
- `_k_core_lazykg` — Batagelj-Zaversnik (2003), symmetrized

The Cypher CALL path routes `CALL ivg.leiden(...)` → SQL function `Graph_KG.kg_Leiden` → `##class(Graph.KG.Communities).LeidenJson(...)`. That ObjectScript method does not exist, so the 4 Cypher procedure e2e tests are xfail.

**Hard constraint — no external libraries in ObjectScript.** `leidenalg` is a C library invoked from Python. ObjectScript cannot call it. A pure-ObjectScript Leiden must reimplement the Leiden algorithm (local-moving + refinement + aggregation) over `^NKG` globals — this is the high-risk part of this feature.

**Storage.** All four algorithms read the existing `^NKG` integer-index global (same global the centrality methods read):
- `^NKG(-1, srcIdx, negPredIdx, dstIdx) = weight` — outbound adjacency
- `^NKG(-2, dstIdx, negPredIdx, srcIdx) = weight` — inbound adjacency
- `^NKG(-3, srcIdx)` — node has outbound edges (degree root)
- `^NKG("$NI", nodeId) = idx` — node-id → integer index
- `^NKG("$ND", idx) = nodeId` — integer index → node-id
- `^NKG("$meta", "nodeCount")` — total node count

No new globals or SQL tables are introduced.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Triangle count via Cypher (Priority: P1)

A biomedical researcher running IVG inside IRIS (ObjectScript or any external surface) calls `CALL ivg.triangleCount({topK: 100}) YIELD node, triangles, lcc` and gets per-node triangle counts and local clustering coefficients — identical to the Python `engine.triangle_count()` results — without a Python runtime on the query path.

**Why this priority**: Triangle count is the simplest of the four (symmetrized neighbor intersection, no iteration), lowest implementation risk, and validates the whole SQL-function → ObjectScript → JSON wiring end-to-end. It is the MVP that proves the pattern.

**Independent Test**: Load a complete graph K5, call `CALL ivg.triangleCount(...)`; every node must report `triangles=6` (C(4,2)) and `lcc=1.0`. Matches `networkx.triangles(networkx.Graph(...))`.

**Acceptance Scenarios**:

1. **Given** a compiled `Graph.KG.Communities` and a populated `^NKG`, **When** `CALL ivg.triangleCount({topK:10}) YIELD node, triangles, lcc` runs, **Then** the result columns are `node, triangles, lcc` and per-node triangle counts match `networkx.triangles` with Pearson > 0.95.
2. **Given** a graph with no triangles (a directed path), **When** triangleCount runs, **Then** every node reports `triangles=0` and `lcc=0`.

---

### User Story 2 - Strongly connected components via Cypher (Priority: P1)

An engineer analyzing a service-call graph calls `CALL ivg.scc({topK: 100}) YIELD node, component, size` to find feedback loops (cycles) in the directed graph.

**Why this priority**: SCC is directed Tarjan — deterministic, exactly verifiable against networkx (set equality, not correlation), and a core graph primitive. Medium implementation risk (iterative DFS in ObjectScript).

**Independent Test**: Load a directed cycle a→b→c→a; all three nodes must be in one component of size 3. A DAG must produce N singleton components. Matches `networkx.strongly_connected_components` exactly.

**Acceptance Scenarios**:

1. **Given** a directed cycle of n nodes, **When** `CALL ivg.scc(...)` runs, **Then** all n nodes share one component with `size=n`.
2. **Given** a directed acyclic graph, **When** scc runs, **Then** the component set exactly equals `networkx.strongly_connected_components` (set equality).
3. **Given** a graph with deep DFS chains (long directed paths), **When** scc runs, **Then** it completes without stack overflow (iterative, explicit-stack Tarjan).

---

### User Story 3 - K-core decomposition via Cypher (Priority: P2)

A network analyst calls `CALL ivg.kcore({topK: 100}) YIELD node, coreness` to find the structural backbone (high-coreness nodes) of the graph.

**Why this priority**: K-core is O(V+E) Batagelj-Zaversnik bucket sort — deterministic, exactly verifiable, but lower demand than triangle/SCC. Symmetrized (undirected).

**Independent Test**: Load K4 (complete graph, 4 nodes); every node must report `coreness=3`. Matches `networkx.core_number` per-node exactly.

**Acceptance Scenarios**:

1. **Given** a complete graph K_n, **When** `CALL ivg.kcore(...)` runs, **Then** every node reports `coreness=n-1`.
2. **Given** any graph, **When** kcore runs, **Then** per-node coreness exactly equals `networkx.core_number`.

---

### User Story 4 - Leiden community detection via Cypher (Priority: P3)

A data scientist calls `CALL ivg.leiden({gamma: 1.0, topK: 100}) YIELD node, community, size` to find dense communities in a graph, getting partition quality comparable to the Python `leidenalg` path.

**Why this priority**: Highest value (community detection is the headline algorithm) but **highest implementation risk** — a faithful pure-ObjectScript Leiden is a substantial algorithm. Deferred to P3 so the three deterministic algorithms ship first. If pure-ObjectScript Leiden cannot meet the quality bar, the fallback decision (FR-012) applies.

**Independent Test**: Load Zachary's karate club; the partition must achieve ARI > 0.75 vs the `leidenalg` reference partition and produce the expected community cardinality (matching spec 163's honest threshold).

**Acceptance Scenarios**:

1. **Given** a graph with clear community structure, **When** `CALL ivg.leiden({gamma:1.0}) YIELD node, community, size` runs, **Then** modularity Q is within 0.05 of the `leidenalg` reference partition's Q.
2. **Given** `gamma != 1.0`, **When** leiden runs, **Then** it uses the CPM (Constant Potts Model) resolution-parameter variant.
3. **Given** community IDs are assigned, **When** results are returned, **Then** community IDs are contiguous 0..K-1 sorted by descending community size (community 0 = largest), matching the Python output convention.

---

### Edge Cases

- Empty `^NKG` (not built) → each method returns `"ERROR:^NKG not built"` (same convention as centrality methods), surfaced as an empty Cypher result with the error in `result.error`.
- Single node, no edges → triangleCount/kcore return `[{node, 0/...}]`; scc returns one singleton component; leiden returns one community.
- Self-loops in `^NKG` → ignored (s = o skipped), matching the Python implementations.
- `topK` larger than node count → return all nodes.
- `topK = 0` → return all nodes (no truncation).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A new `Graph.KG.Communities` ObjectScript class MUST exist and compile on IRIS 2024.1+ Community Edition with no dependency on `%AI.*`, embedded Python, or any external library.
- **FR-002**: `Graph.KG.Communities.TriangleCountJson(topK)` MUST return a JSON array `[{"id":..,"triangles":N,"lcc":F}, ...]` computing symmetrized triangle counts and local clustering coefficients over `^NKG`, matching `networkx.triangles(networkx.Graph(G))` with Pearson > 0.95.
- **FR-003**: `Graph.KG.Communities.SCCJson(topK)` MUST return `[{"id":..,"component":K,"size":N}, ...]` computing strongly connected components via iterative (explicit-stack) Tarjan over directed `^NKG` adjacency, exactly matching `networkx.strongly_connected_components` (set equality).
- **FR-004**: `Graph.KG.Communities.KCoreJson(topK)` MUST return `[{"id":..,"coreness":K}, ...]` computing k-core decomposition via Batagelj-Zaversnik over symmetrized `^NKG` adjacency, exactly matching `networkx.core_number`.
- **FR-005**: `Graph.KG.Communities.LeidenJson(maxLevels, gamma, tol, topK, memBudgetMB, randomSeed)` MUST return `[{"id":..,"community":K,"size":N}, ...]` computing Leiden community detection over symmetrized `^NKG` adjacency. At `gamma=1.0` it MUST optimize modularity; at `gamma != 1.0` it MUST use CPM.
- **FR-006**: All four methods MUST assign output community/component IDs as contiguous integers `0..K-1` sorted by descending group size (group 0 = largest), matching the Python implementations' convention.
- **FR-007**: All four methods MUST return `"ERROR:^NKG not built"` when `^NKG("$NI")` is empty, consistent with the centrality methods' error convention.
- **FR-008**: The SQL functions `kg_TriangleCount`, `kg_SCC`, `kg_KCore`, `kg_Leiden` in `schema.py` MUST be rewired to call `##class(Graph.KG.Communities).*Json(...)` (they currently reference the nonexistent class).
- **FR-009**: The four community Cypher procedure e2e tests in `tests/e2e/test_communities_e2e.py::TestCypherProcedureXfail` MUST be un-xfailed and pass.
- **FR-010**: The `Graph.KG.Communities` methods MUST be exercised by the same SQL-function → JSON_TABLE → Cypher CTE path used by the centrality procedures, with no `?` bind parameters inside `JSON_TABLE` (args inlined via the translator's `_sql_arg`, already implemented).
- **FR-011**: The Python `engine.leiden_communities()` / `triangle_count()` / `strongly_connected_components()` / `k_core_decomposition()` API behavior MUST be unchanged — the ObjectScript path is additive (the Cypher surface), and the Python LazyKG path remains the validated reference and the fallback for environments where `^NKG` is not built.
- **FR-012**: If a faithful pure-ObjectScript Leiden cannot meet the FR-005 quality bar (ARI > 0.75 on karate), the implementation MUST either (a) ship a documented lower-quality greedy-modularity variant clearly labeled as such, OR (b) keep the Leiden Cypher procedure xfail with an accurate reason while shipping the other three (triangle/scc/kcore), whichever the implementer determines after a spike. The three deterministic algorithms MUST NOT be blocked by Leiden.

### Key Entities

- **Graph.KG.Communities** — new pure-ObjectScript class; four `*Json` ClassMethods reading `^NKG`, returning JSON arrays. No persistent state, no SQL projection.
- **`^NKG`** — existing integer-index adjacency global (read-only for this feature).
- **SQL functions** — `kg_TriangleCount/kg_SCC/kg_KCore/kg_Leiden` (exist; rewired).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 4 community Cypher procedure tests pass (un-xfailed) — for Leiden, subject to FR-012's spike outcome.
- **SC-002**: Triangle count Pearson > 0.95, SCC set-equality, K-core exact per-node match vs networkx, verified by new e2e tests that run the **Cypher path** (not just the Python API).
- **SC-003**: `Graph.KG.Communities` compiles clean on the `ivg-iris` community 2025.1 container with zero errors.
- **SC-004**: No regression in the existing Python community API tests or the 16 centrality e2e tests.
- **SC-005**: The full unit suite remains green (1517+ passed, 0 failed).

## Clarifications

### Session 2026-05-31 (auto-accepted)

- **Q: How should `topK` truncation interact with ranking?** → A: Each method emits all nodes, sorts by descending group-size (Leiden/SCC) or score (triangle/kcore) on the **Python wrapper side** after JSON parse, then slices to `topK`. The ObjectScript method MAY return all nodes when `topK` is large; it MUST NOT use the broken `$Length(json,",")` truncation pattern (the closeness bug). Prefer returning all and letting the wrapper slice, OR truncate by an explicit emitted counter only after sorting. (Matches the centrality fix.)

- **Q: Directed vs undirected per algorithm?** → A: Triangle count = symmetrized (undirected, matches `networkx.Graph(G)`). K-core = symmetrized (undirected). SCC = directed (inherently; does NOT symmetrize). Leiden = symmetrized (undirected community detection). These match the Python LazyKG implementations exactly.

- **Q: What is the Leiden fallback if pure-ObjectScript quality is insufficient?** → A: Per FR-012, run a time-boxed spike first. If pure-ObjectScript Leiden cannot reach ARI > 0.75 on karate within reasonable effort, ship triangle/scc/kcore (un-xfailed) and keep ONLY the Leiden Cypher procedure xfail with the accurate reason "pure-ObjectScript Leiden deferred; use Python engine.leiden_communities()". Do not block the three deterministic algorithms on Leiden.

- **Q: Memory budget enforcement (memBudgetMB)?** → A: For the three deterministic algorithms, memBudgetMB is accepted but advisory (they are O(V+E) and bounded). For Leiden, if implemented, honor it best-effort; on exceed, write a warning to `^IVG.warnings("communities", ...)` (same convention as centrality) and continue. Not a hard correctness requirement for v1.

- **Q: Weighted vs unweighted?** → A: v1 is unweighted (edge presence only), matching the current Python community implementations which build an unweighted igraph. The `weighted` map key remains reserved/rejected (FR-015 of spec 163 carries forward).

- **Q: Determinism / random seed for Leiden?** → A: `randomSeed` is threaded into the Leiden local-moving tie-break. Same seed → same partition. `randomSeed = -1` means "use a fixed default seed (0)" for reproducible test runs, matching the Python convention.
