# Implementation Plan: Community Detection & Cluster Analysis Suite (Spec 163)

**Branch**: `163-communities` | **Date**: 2026-05-28 | **Spec**: `specs/163-communities/spec.md`
**Input**: Feature specification from `/specs/163-communities/spec.md`

---

## Summary

Add four community-detection and cluster-analysis algorithms to IVG — Leiden,
Triangle Count + LCC, Strongly Connected Components (Tarjan), K-Core Decomposition —
exposed via Python engine methods, `GraphStore` protocol, and Cypher procedures.
Closes the second-largest GDS coverage gap after spec 162 (centrality).

**Technical approach (REVISED 2026-05-28 per Q6 clarification)**: **Dual-path architecture**
that combines a LazyKG Python adapter with an arno Rust accelerator. Both paths are Bug S
immune. The store routes per-algorithm: try arno via `$ZF(-5)` rzf first; fall back to
LazyKG pure-Python on `<FUNCTION DOES NOT EXIST>` or library not loaded.

| Layer | Role | Solves |
|---|---|---|
| `arno-callout` Rust kernels (`kg_leiden_global` etc.) via `$ZF(-5)` | Primary path when libarno loaded | C-speed adjacency walk + algorithm; 1M+ node graphs feasible (NFR-007) |
| `LazyKG` Python adapter (`iris_vector_graph/stores/lazy_kg.py`) | Always-available fallback | Bug S immune; subgraph-only workloads (sampled Brandes, top-K Eigenvector); CI without libarno |
| Routing logic in `IRISGraphStore.execute_<algo>` | Auto-detection | `arno_available()` cached on first probe; `IVG_DISABLE_ARNO=1` forces fallback for testing |

**Bonus**: spec 162 retrofit (FR-026) — `_betweenness_gref` / `_closeness_gref` /
`_eigenvector_gref` updated to use LazyKG, gaining huge speedups on sampled / top-K paths.
Free win since LazyKG is foundational anyway.

ObjectScript classmethods remain deferred (FR-023) — Bug S still applies to `##class()`
lookup; arno's `$ZF(-5)` callout path bypasses Bug S entirely.

---

## Technical Context

**Language/Version**: Python 3.11 (project target per `pyproject.toml` py39–py312); Rust 2024 edition for arno-callout kernels (separate repo `../arno`); Cypher translator additions in `iris_vector_graph/cypher/translator.py`
**Primary Dependencies**: `intersystems-irispython>=3.2.0`, `iris-devtester>=1.18.1` (test only) — **no new IVG runtime deps**. Test fixtures use `networkx` (already in test deps), `sklearn.metrics.adjusted_rand_score` (already in dev deps). **Optional runtime accelerator**: `libarno_callout.so` deployed to IRIS container via `$ZF(-4,1,...)` — IVG auto-detects availability and routes accordingly. arno-callout itself depends on `rzf`, `serde_json`, `petgraph` (existing arno-callout deps; no new ones added by spec 163)
**Storage**: Existing `^KG("out", 0, s, p, o)`, `^KG("in", 0, o, p, s)`, `^KG("deg", node)`, `^KG("degp", node, pred)` globals — read-only access. New durable warning log: `^IVG.warnings("communities", $H, source) = "..."` for memory-budget skip events (mirrors spec 162's `^IVG.warnings("centrality", ...)`)
**Testing**: pytest — unit (mocked store, translator, validation, LazyKG with MagicMock IRIS, arno_bridge with mocked $ZF), e2e (live `ivg-iris` container via `iris-devtester`), correctness gates (networkx parity per FR-020), arno-vs-LazyKG cross-check gates (NFR-008)
**Target Platform**: Python library callable from external irispython, embedded Python (`Language=python` methods), and Cypher procedures (Bolt + HTTP API). Cypher path xfail-marked pending Bug S resolution per FR-014
**Project Type**: Single project (Python library extension) + cross-repo work in `../arno/iris-integration/arno-callout/` for Rust kernels
**Performance Goals**:
  - **arno path** (when libarno loaded — primary):
    - Triangle Count: <3s on 100K-node graph (NFR-007)
    - SCC: <2s on 1M-node graph (NFR-007)
    - K-Core: <2s on 1M-node graph (NFR-007)
    - Leiden: <5s on 100K-node graph (NFR-007, ~10× speedup vs LazyKG)
  - **LazyKG fallback** (always available):
    - Triangle Count: <30s on 100K-node graph (NFR-001)
    - SCC: <60s on 1M-node graph (NFR-002, O(V+E) Tarjan)
    - K-Core: <60s on 1M-node graph (NFR-003)
    - Leiden: <60s on 100K-node graph, <10 levels (NFR-004)
**Constraints**:
  - Zero breaking changes to `IRISGraphEngine` public API; all currently-passing tests must pass unchanged
  - `Graph.KG.PageRank.cls`, `Graph.KG.Algorithms.cls`, `Graph.KG.Centrality.cls` (spec 162) NOT modified (FR-019 regression isolation gate)
  - Bit-exact match with networkx on 100-node toy graphs (FR-020): ARI > 0.85 for Leiden, Pearson > 0.95 for triangles, set-equality for SCC + K-Core
  - **arno-vs-LazyKG cross-check** on 100-node fixtures must produce identical results (NFR-008) — Leiden with same `random_seed`, same triangle counts, same SCC partitions, same coreness values
  - `progress_callback` adds zero overhead when `None` (no thread spawned)
  - LazyKG path must work when `libarno_callout.so` is NOT loaded (`IVG_DISABLE_ARNO=1` env var or absence of dll) — CI/dev environments without Rust toolchain
**Scale/Scope**:
  - 4 algorithms, ~600 lines of pure Python (Leiden ~300, Triangle ~80, SCC ~120, K-Core ~80)
  - 4 new `GraphStore` protocol methods, 4 new `_validate.py` Pydantic models, 4 new Python wrapper methods on `IRISGraphEngine`
  - 4 new Cypher translator procedure handlers, 4 new SQL function DDLs in `schema.py::get_procedures_sql_list()`
  - ~12 new test files (3 unit, 8 e2e tests against live container, 1 networkx parity master gate)

---

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

### Principle I — Library-First
- ✅ All algorithm logic lives in `iris_vector_graph/stores/iris_sql_store.py` (Python) and `iris_vector_graph/engine.py`. No application-specific code.
- ✅ Self-contained: testable in isolation via `MockGraphStore`; no consumer-side workarounds.
- ✅ Documented: each algorithm gets Pydantic model docstring + Python wrapper docstring + entry in `quickstart.md`.

### Principle II — Compatibility-First Interfaces
- ✅ Pure additive: 4 new methods, 4 new procedures, 4 new protocol methods. Zero existing method signatures change.
- ✅ FR-019 explicitly forbids modifying `Graph.KG.PageRank.cls`, `Graph.KG.Algorithms.cls`, or `Graph.KG.Centrality.cls`.
- ✅ `GraphStore` protocol gains 4 capability keys (`leiden`, `triangle_count`, `scc`, `k_core`); existing `IRISGraphStore` declares them all `True`. Existing `MockGraphStore` in `tests/unit/test_store_protocol.py` will gain stub methods (matches spec 162 pattern).
- ✅ Cypher procedure-call validator rejects unknown keys (FR-015) — `weighted` reserved for Phase 2.

### Principle III — Test-First (Non-Negotiable)
- ✅ Plan dedicates Phase 1 to writing failing tests before any implementation:
  - Unit tests for Pydantic input validation (`LeidenInput`, `TriangleCountInput`, `SCCInput`, `KCoreInput`)
  - Unit tests for `GraphStore` protocol additions (4 capability keys, MockStore routing)
  - Unit tests for Cypher translator (FR-014 procedure registration, FR-015 unknown-key rejection)
  - E2E tests with networkx parity assertions (FR-020 correctness gates)
- ✅ Each algorithm gets `tests/e2e/test_communities_e2e.py` written first; expected to fail with `NotImplementedError` before `_leiden_gref` etc. are implemented.

### Principle IV — Integration & End-to-End Testing for IRIS (NON-NEGOTIABLE)

**Required gate items**:

- [x] A dedicated, named IRIS container managed by `iris-devtester`
  - Per `tests/conftest.py:_GQS_CONTAINER`: container is `ivg-iris` (renamed from legacy `gqs-ivg-test` 2026-05-28 in spec 162)
  - Container is verified-from-conftest, NOT borrowed from another project (Principle VI)
  - Persistent lifecycle managed by `scripts/test-container.sh` (matches spec 162 pattern)
- [x] An explicit e2e test phase covering all user stories
  - Phase 4 (e2e tests) is non-optional; covers US1–US6 against live `ivg-iris` container
- [x] `SKIP_IRIS_TESTS` defaulting to `"false"` in all new test files
  - Inherited from existing `tests/conftest.py` pattern
- [x] No hardcoded IRIS ports
  - All new tests use `iris_connection` fixture from `tests/conftest.py` which resolves port via `IRISContainer.attach()` + container-IP fallback (the spec 162 OrbStack workaround)

### Principle V — Simplicity and Clarity

- ✅ Pattern-match existing code: `_leiden_gref`, `_triangle_count_gref`, `_scc_gref`, `_k_core_gref` mirror spec 162's `_betweenness_gref` exactly (Native API global access, no `##class()` calls).
- ✅ No new abstractions: reuses `iris.createIRIS().nextSubscript/get/set/kill`; reuses `progress_callback` convention from spec 162 FR-022.
- ✅ Each FR has a concrete justification. ObjectScript ClassMethods explicitly deferred (FR-023) — no premature abstraction.

### Principle VI — Grounding Rule (Verify Before You Write)

Verified against authoritative sources before writing this plan:

| Detail | Authoritative source | Verified value |
|---|---|---|
| Test container name | `tests/conftest.py:_GQS_CONTAINER` | `ivg-iris` |
| Test container script | `scripts/test-container.sh` | `up`, `down`, `status`, `deploy`, `compile`, `compile-all` |
| IRIS port | resolved via `IRISContainer.attach()` + container-IP fallback (no hardcoding) | dynamic |
| Package version | `pyproject.toml` | 1.98.0 (current); spec 163 will ship as 1.99.0 |
| Schema prefix | `iris_vector_graph/engine.py` | `Graph_KG` |
| ^KG layout | `iris_src/src/Graph/KG/Traversal.cls`, `PageRank.cls`, `Centrality.cls` | shard-0: `^KG("out", 0, s, p, o)`, etc. |
| Reference store gref pattern | `iris_vector_graph/stores/iris_sql_store.py::_betweenness_gref` | spec 162 v1.98.0 (proven in production) |
| Bug S workaround | `_degree_centrality_gref_fallback` + `_betweenness_gref` + `_closeness_gref` + `_eigenvector_gref` | spec 162: gref bypass via Native API; spec 163 generalizes via LazyKG adapter + adds arno `$ZF(-5)` rzf as primary path |
| Cypher translator allowlist | `iris_vector_graph/cypher/translator.py:3463` | `("VecSearch", "BM25", "PPR", "IVF_SEARCH", "DegCent", "Betweenness", "Closeness", "Eigenvector")` — will add 4 more |
| `^IVG.warnings` pattern | spec 162 v1.98.0 (`engine.get_centrality_warnings`) | `^IVG.warnings("centrality", $H, source)` — same idiom for "communities" |

**Gate result**: ✅ All gates passed. No constitutional violations. No complexity tracking entries needed.

---

## Project Structure

### Documentation (this feature)

```text
specs/163-communities/
├── spec.md              # Feature specification (5 clarifications integrated, 23 FRs)
├── plan.md              # THIS FILE
├── research.md          # Phase 0 output — Leiden algorithm, Tarjan/K-Core, networkx parity
├── data-model.md        # Phase 1 output — protocol additions, Python heap layout, Pydantic models
├── quickstart.md        # Phase 1 output — Python + Cypher usage examples, networkx parity demo
├── contracts/
│   ├── communities_protocol.py    # GraphStore protocol additions (4 methods)
│   └── communities_cypher.txt     # Cypher procedure signatures
└── tasks.md             # Phase 2 output (created by /speckit.tasks — NOT this command)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── engine.py                          # MODIFY — add 4 wrapper methods + get_community_warnings()
├── store_protocol.py                  # MODIFY — add 4 protocol methods + 4 capability keys
├── stores/
│   ├── iris_sql_store.py              # MODIFY — 4 execute_* methods routing arno→LazyKG; 4 _*_arno + 4 _*_lazykg helpers
│   ├── lazy_kg.py                     # NEW (FR-025) — LazyKG adapter wrapping iris.createIRIS() with on-demand fetching + cache
│   └── arno_bridge.py                 # NEW (FR-024) — arno_available() probe + arno_call() $ZF(-5) helpers + auto-load
├── _validate.py                       # MODIFY — add 4 Pydantic input models
├── cypher/
│   └── translator.py                  # MODIFY — add 4 _translate_* procedure handlers + alias allowlist
└── __init__.py                        # MODIFY — export 4 new Pydantic models

iris_src/src/Graph/KG/
└── (NO new ObjectScript classes — dual-path Python+Rust is production; ObjectScript deferred per FR-023)

iris_vector_graph/schema.py            # MODIFY — add 4 SQL function DDLs to get_procedures_sql_list() (Cypher xfail until Bug S)

tests/
├── unit/
│   ├── test_communities_unit.py            # NEW — input validation, capabilities, MockStore routing
│   ├── test_communities_translator.py      # NEW — Cypher → SQL translation per procedure
│   ├── test_lazy_kg.py                     # NEW (FR-025) — LazyKG with MagicMock IRIS (cache hit/miss, eviction, contracts)
│   └── test_arno_bridge.py                 # NEW (FR-024) — arno_available probe with mocked $ZF, fallback signal handling
├── e2e/
│   ├── test_communities_e2e.py             # NEW — live IRIS, all user scenarios + networkx parity (LazyKG path always; arno path when available)
│   ├── test_communities_arno_vs_lazykg.py  # NEW (NFR-008) — cross-check: both paths produce identical results on 100-node fixtures
│   ├── test_lazy_kg_e2e.py                 # NEW — LazyKG against live ivg-iris ^KG with real adjacency
│   └── fixtures/
│       └── community_graphs.py             # NEW — Zachary's karate club, 3-clique, K_5, star, path fixtures
└── conftest.py                             # UNCHANGED — uses existing ivg-iris infrastructure

docs/
└── COMMUNITIES.md                          # NEW (Phase 9 polish) — formulas, complexity, Cypher examples, Leiden gamma tuning, arno-vs-LazyKG performance guide

README.md                                  # MODIFY (Phase 9 polish) — add Communities section + v1.99.0 changelog

# Cross-repo (separate PR to ../arno):
../arno/iris-integration/arno-callout/
├── src/
│   ├── lib.rs                              # MODIFY — add 4 #[rzf] exports: kg_leiden, kg_triangle_count, kg_scc, kg_kcore
│   ├── kg_ffi.rs                           # MODIFY — add 4 ffi_kg_*_global wrappers calling native_algos
│   └── native_algos/                       # MODIFY (or create) — leiden_on_adj, triangle_count_on_adj, scc_on_adj, kcore_on_adj using read_kg_adjacency_auto pattern (mirrors existing wcc_on_adj, cdlp_on_adj)
└── (build via bash build_all_arno.sh arm64; deploy via docker cp libarno_callout_arm64_linux.so ivg-iris:/usr/irissys/mgr/libarno_callout.so)
```

**Structure Decision**: Dual-path additive layout per Q6 clarification. Two new modules in
`iris_vector_graph/stores/` (`lazy_kg.py`, `arno_bridge.py`) form the foundation. Each
algorithm has TWO implementations behind a single `execute_<algo>` routing method.
`Graph.KG.PageRank.cls`, `Graph.KG.Algorithms.cls`, `Graph.KG.Centrality.cls` remain
untouched (FR-019). New ObjectScript wrapper class (`Graph.KG.ArnoCommunities.cls`) is
NOT needed — Python invokes `$ZF(-5)` directly via Native API, bypassing both Bug S and
the need for any IRIS-side wrapper.

---

## Phase 0: Outline & Research

### Research questions

Three real unknowns must be resolved before Phase 1 (all dispatched as parallel agents):

**R1: Leiden algorithm pure-Python implementation** *(launched as `bg_4b9cde40`)*
- Three-phase algorithm: local-move, refinement, aggregation
- Modularity formula `Q = (1/2m) Σ [A_ij - γ * (k_i k_j / 2m)] δ(c_i, c_j)`
- Random tie-breaking with optional `random_seed` for reproducibility
- Reference impl: igraph + networkanalysis + networkx.community.louvain_communities
- Memory budget for community-graph hierarchy on 100K-node graphs
- Decision needed: full Leiden (with refinement) or simpler Louvain (label as Leiden if good enough)?

**R2: Tarjan SCC + K-Core pure-Python** *(launched as `bg_d7122721`)*
- Tarjan: iterative DFS (Python recursion limit at 1000 frames blocks 100K+ graphs)
- K-Core: Batagelj-Zaversnik 2003 — O(V+E) bucket-sort approach
- Direction handling: K-Core fundamentally undirected; how to project IVG's directed `^KG`?
- Self-loop and multi-edge handling per algorithm

**R3: networkx parity validation gates** *(launched as `bg_0651dff5`)*
- Exact networkx APIs: `community.louvain_communities`, `triangles`, `clustering`,
  `strongly_connected_components`, `core_number`
- `sklearn.metrics.adjusted_rand_score` for Leiden parity (FR-007)
- Zachary's karate club: `networkx.karate_club_graph()` ground truth labels
- Test idioms: how to compare partition vs partition (sort by size first)

**R4: arno-callout integration patterns** *(NEW — added during 2026-05-28 dual-path revision)*
- Existing pattern at `../arno/iris-integration/arno-callout/src/kg_ffi.rs`:
  - `read_kg_adjacency_auto(global_name) -> (nodes, out_adj)` — canonical adjacency loader
  - `wcc_on_adj`, `cdlp_on_adj`, `pagerank_on_adj` — algorithm-level functions taking
    adjacency tuples
  - `ffi_kg_wcc_global`, `ffi_kg_cdlp_global` — `#[cfg(feature = "zf_global")]` wrappers
  - `kg_wcc`, `kg_cdlp`, `kg_pagerank` — `#[rzf]` exports in `lib.rs`
- Spec 163 follows this exact pattern for 4 new algorithms
- `$ZF(-5)` invocation from external Python: research the canonical Python idiom
  (`iris.createIRIS().functionString("$ZF", -5, dllid, fnid, ...)` vs alternatives)
- Decision needed: do we need a small ObjectScript helper class on the IVG side
  (`Graph.KG.ArnoCommunities.cls`) to encapsulate the `$ZF(-5)` invocation, or can
  Python invoke `$ZF(-5)` directly without going through an IRIS-side wrapper?
- Bug S impact analysis: confirm `$ZF(-5)` does NOT route through `%SYS.DBSRV` — if it
  does, the whole arno path is also blocked

**R5: LazyKG cache strategy** *(NEW — added during 2026-05-28 dual-path revision)*
- Cache eviction: unbounded vs LRU vs size-aware
- Memory profiling: 100K-node graph with avg degree 10 → ~1M edge tuples cached → ~100MB
  in Python dicts (acceptable)
- Cache invalidation: spec FR-018 contract is "run on quiescent graph"; LazyKG can ignore
  invalidation (consistent with sibling spec 162 FR-021)
- Concurrent access: single LazyKG per algorithm run; no thread safety needed
- API surface: `iter_nodes()`, `out_neighbors(node)`, `in_neighbors(node)`, `degree(node)`,
  `degree_for_predicate(node, pred)`, `clear_cache()`

**Output**: `research.md` consolidating findings. Format per template:
- Decision: [chosen approach]
- Rationale: [why]
- Alternatives considered: [what else was evaluated]

Each research item maps to one or more FRs in the spec — research findings refine the
implementation specifics, not the contract.

---

## Phase 1: Design & Contracts

**Prerequisites**: `research.md` complete

### Artifacts produced

**`data-model.md`** — entities and their relationships:
1. `_leiden_gref(...)` — pure Python Leiden 3-phase algorithm; reads `^KG` via Native API
2. `_triangle_count_gref(...)` — symmetrized neighbor intersection per node (FR-008 clarification 1)
3. `_scc_gref(...)` — iterative Tarjan with explicit stack frames
4. `_k_core_gref(...)` — Batagelj-Zaversnik bucket-sort
5. `^IVG.warnings("communities", $H, source)` — durable warning log (mirrors spec 162 idiom)
6. `GraphStore` protocol — 4 new methods (`execute_leiden`, `execute_triangle_count`, `execute_scc`, `execute_k_core`), 4 new capability keys
7. Pydantic input models in `_validate.py` — 4 new models (`LeidenInput`, `TriangleCountInput`, `SCCInput`, `KCoreInput`)
8. Result row shapes: `[id, community, size]` for Leiden; `[id, triangles, lcc]` for Triangle; `[id, component, size]` for SCC; `[id, coreness]` for K-Core

**`contracts/communities_protocol.py`** — full Python signatures for the 4 new `GraphStore`
methods with type annotations, docstrings, and IVGResult column specifications.

**`contracts/communities_cypher.txt`** — Cypher procedure signatures with allowed map keys
(per FR-014/FR-015 forward-compat reservations).

**`quickstart.md`** — three usage paths:
1. Python — `engine.leiden_communities()`, `engine.triangle_count()`, etc., with progress callback
2. Cypher — `CALL ivg.leiden({gamma: 1.5, randomSeed: 42, topK: 100})` (xfail until Bug S resolved)
3. networkx parity demonstration — same Zachary's karate club graph, same result rankings

**Agent context update**: Run `.specify/scripts/bash/update-agent-context.sh opencode` to add
spec 163 entries to `AGENTS.md` "Recent Changes" and "Active Technologies" sections.

### Constitution re-check after design

After `data-model.md` and contracts are drafted, re-evaluate the gates:
- Library-First: ✅ all artifacts live inside `iris_vector_graph/`
- Compatibility-First: ✅ pure additive; existing tests + APIs untouched (verified by FR-019)
- Test-First: ✅ Phase 1 design produces test scaffolding before Phase 2 implementation tasks
- IRIS Integration: ✅ test container is `ivg-iris` per existing conftest; e2e covers all 6 user scenarios
- Simplicity: ✅ four new `_*_gref` helpers, four new Python wrappers, no new abstractions
- Grounding Rule: ✅ all infrastructure facts traced to authoritative source files

---

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

No constitutional violations. This section intentionally empty.

The closest thing to "complexity" in this spec is the Leiden three-phase algorithm itself
(local-move + refinement + aggregation), but this is **algorithmic complexity inherent to
the feature**, not architectural complexity introduced by the design. Pure Python
implementation follows the well-documented Traag 2019 paper. No new abstractions.

---

## Out-of-Scope (Reaffirmed)

These items are explicitly **not** addressed by this plan and remain deferred:
- **Louvain** — strictly worse than Leiden; not shipped separately
- **Modularity Optimization** — subsumed by Leiden's modularity-based phase 1
- **Speaker-Listener LPA** — overlapping communities; niche, defer to spec 166 if demand
- **Approximate Maximum K-Cut** — niche, skip
- **Weighted Leiden** — Phase 2; FR-015 reserves `weighted` map key for forward-compat
- **Mutate mode** (writing community IDs back as node properties) — separate spec
- **ObjectScript Brandes-style implementations** — deferred per FR-023; dual-path (arno Rust primary + LazyKG Python fallback) is the production architecture

---

## Stop Conditions

This `/speckit.plan` execution stops at end of Phase 1 (data-model + contracts + quickstart
+ agent-context update). It does **not** generate `tasks.md` — that is `/speckit.tasks`'s job.
