# Feature Specification: ObjectScript God-Class Split (FR-008)

**Feature Branch**: `187-objectscript-god-class-split`
**Created**: 2026-05-31
**Status**: Draft
**Spec lineage**: Completes spec 186 FR-008, which was deferred (P3) while the
Python-side debt was paid down. With `engine.py` now decomposed (8,073→846 lines)
the two ObjectScript god classes are the last remaining structural debt for the
2.0 line.

## Context: the measured problem

| Class | Lines | ClassMethods | Threshold (spec 186 SC-005) |
|---|---|---|---|
| `iris_src/src/Graph/KG/NKGAccel.cls` | **1,629** | 37 | ≤ 800 |
| `iris_src/src/Graph/KG/Traversal.cls` | **1,302** | 40 | ≤ 800 |

Both `Extends %RegisteredObject`. Both are pure-`ClassMethod` utility classes
(no instance state) that have accreted multiple distinct responsibilities.

A regression guard already tracks this as a documented xfail:
`tests/regression/test_module_size.py::test_objectscript_god_classes_split`.
This spec flips it to pass.

## Architectural approach: ObjectScript multiple inheritance (NOT delegation)

**Correction to a prior assumption:** ObjectScript *does* support multiple
inheritance — it is the idiomatic mixin mechanism, already used in this codebase
(`Graph.KG.Service Extends (%RegisteredObject, %CSP.REST)`).

The split therefore mirrors the Python mixin approach from spec 186:

1. Extract each functional cluster into a focused superclass
   (e.g. `Graph.KG.NKGAccel.Centrality`, `Graph.KG.NKGAccel.Loader`).
2. Change the god class to inherit them:
   `Class Graph.KG.NKGAccel Extends (%RegisteredObject, Graph.KG.NKGAccel.Loader, Graph.KG.NKGAccel.Centrality, ...)`.
3. Every existing call site — `##class(Graph.KG.NKGAccel).BetweennessGlobal(...)`
   from Python (`classMethodValue`), ObjectScript, and SQL — **resolves unchanged
   via inheritance**. Zero caller edits, zero forwarding stubs.

This is strictly better than a delegation facade (which would require hand-written
forwarding methods for all 77 methods and risk transcription error).

### Why this is safe for these classes specifically

- **No instance state.** Both are 100% `ClassMethod` — no `Property` to split or share.
- **Process-private globals (`^||...`) are process-scoped, not class-scoped.** A
  helper in a superclass writing `^||frontier` and a method in the subclass reading
  it share the same process-private global. Cross-cluster `^||` coordination
  (heavy in BFS/Betweenness — 213 uses in NKGAccel, 103 in Traversal) is preserved.
- **`Private` ClassMethods remain callable via `..Method()`** from the subclass and
  sibling superclasses within the same inheritance graph, so private helpers move
  with their cluster without becoming public.
- **`[ SqlProc ]` / `[ SqlName ]` methods** (e.g. `Traversal.DijkstraProc` →
  `DijkstraPath`) keep their SQL projection as long as they stay reachable on the
  class that owns the `SqlSchemaName`; verify the SQL function still resolves
  post-split (see Edge cases).

## Proposed decomposition

### `NKGAccel.cls` (1,629 → facade + 4 superclasses)

| New superclass | Methods | Approx lines |
|---|---|---|
| `NKGAccel.Loader` | UseNKG, ResetCache, Load, Unload, IsLoaded, InvalidateAdjCache, WarmAdjCache, CacheNKGAdj, Capabilities, BuildNKGRust, GetFirstNKGNode | ~300 |
| `NKGAccel.Adjacency` | ExportAdjacency, ExportAdjacencyNKG, ExportAdjacencyKG, ExportAdjacencyFromSeed, ExportAdjacencyWithPreds, StoreLargeOut, ReadLargeOutChunk, ReadKHopResults | ~450 |
| `NKGAccel.Traversal` | KHopNeighbors, KHopNeighborsSorted, KHopJson, PPRNative, PPRJson, RandomWalkJson, BFSJson, ShortestPathNKG, CountDistinctKHop, Build2HopExact | ~450 |
| `NKGAccel.Centrality` | ClosenessGlobal, EigenvectorGlobal, BetweennessGlobal, BetweennessWorker, BetweennessGlobalParallel, BuildBitAdj, BetweennessNeighborhood, BetweennessNeighborhoodOS | ~430 |
| `NKGAccel` (facade) | `Extends (%RegisteredObject, NKGAccel.Loader, NKGAccel.Adjacency, NKGAccel.Traversal, NKGAccel.Centrality)` — no methods of its own (or only thin top-level orchestration) | <100 |

### `Traversal.cls` (1,302 → facade + 4 superclasses)

| New superclass | Methods | Approx lines |
|---|---|---|
| `Traversal.Build` | BuildKG, InitNKGSkeleton, NKGEdgeCount, NKGNodeCount, BuildNKG, BackfillDegp, Build2HopStats, Build2HopExactStats, KGEdgeCount, NKGPopulated | ~350 |
| `Traversal.BFS` | BFS, BFSFast, BFSJSON, BFSFastJson, BFSFastJsonChunked, BFSFastJsonSorted, BFSFastCountDistinct, ReadBFSChunk, ReadBFSResults, ReadBFSPage, TraverseWithPredicate*, TraverseAllPredicates*, TraverseWithPredicatePy (Language=python) | ~450 |
| `Traversal.Paths` | ShortestPathJson, BuildPaths, DFSPaths, BacktrackPath, DijkstraJson, DijkstraBacktrack, DijkstraProc (SqlProc) | ~330 |
| `Traversal.KHop` | KHopCount, KHopNeighborIds, KHop2Count, KHop2NeighborIds, KHop2CountFast, KHop2CountExact | ~220 |
| `Traversal` (facade) | `Extends (%RegisteredObject, Traversal.Build, Traversal.BFS, Traversal.Paths, Traversal.KHop)` | <100 |

> Method→cluster assignment is the first task (T1) and must be verified against the
> actual source, not this table — line counts are estimates.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A contributor can find and edit a traversal algorithm (P1)

A contributor fixing the BFS chunked-output path opens `Traversal.BFS` (~450 lines)
instead of scrolling a 1,302-line file mixing build, BFS, Dijkstra, and k-hop.

**Independent Test**: `NKGAccel.cls` and `Traversal.cls` (the facades) are each
≤ 100 lines; no new superclass exceeds 800 lines; the module-size guard passes.

### User Story 2 — Every existing caller keeps working unchanged (P1)

All Python (`classMethodValue`), ObjectScript (`##class(...)`), and SQL callers of
the 77 methods continue to resolve with **no source changes**.

**Independent Test**: the full unit + e2e suite shows **zero new failures** vs the
spec-186 baseline (centrality/communities e2e 3 pre-existing closeness fails;
1,631 unit pass). A targeted resolution test asserts every *resolvable* Python-called method
(14 NKGAccel + 21 Traversal = 35 names, enumerated from the caller inventory) is still
invocable on the facade class. (6 names Python calls — 5 phantom on NKGAccel + the
misrouted ReadBFSPage — are excluded; see T027.)

### Edge cases

- **SQL-projected method** `Traversal.DijkstraProc [ SqlProc, SqlName = DijkstraPath ]`:
  after moving to `Traversal.Paths`, confirm `SELECT ... FROM ... DijkstraPath(...)`
  still resolves. If SQL projection requires the method on the `SqlSchemaName`-bearing
  class, keep `DijkstraProc` on the `Traversal` facade (or set `SqlSchemaName` on the
  `Traversal.Paths` superclass).
- **`Language=python` method** `Traversal.TraverseWithPredicatePy` (and any in
  NKGAccel): the AGENTS.md hard rule says these must be SQL-function-path-only and
  never reached via the external bridge. Moving them to a superclass does not change
  that; preserve their `[ Private, Language = python ]` keywords verbatim.
- **Cross-cluster private-helper calls**: if a method in cluster A calls a `Private`
  helper now in cluster B, it still resolves via the shared inheritance graph — but
  verify each such call compiles (T-compile gate).
- **Process-private global handoff** across clusters (BFS frontier `^||...`,
  Betweenness sigma/dist) is process-scoped and survives the split; no change needed.
- **Pre-existing latent bugs found while scoping — OUT OF SCOPE, do not fix here,
  but record:** Python calls `Graph.KG.NKGAccel.{WCCJson,SubgraphJson,PageRankJson,
  CDLPJson}` which do **not** exist on NKGAccel (they live in `Algorithms`/`Subgraph`/
  `ArnoAccel`); `EmbedQueue.cls:48` calls `Graph.KG.Traversal.GetNodeDisplayText`
  which exists nowhere. These are separate dead/misrouted-call bugs — file them, do
  not let them block or scope-creep this refactor.

## Requirements *(mandatory)*

- **FR-008.1**: `NKGAccel.cls` and `Traversal.cls` SHALL each become a facade ≤ 100
  lines that inherits focused superclasses; no resulting class SHALL exceed 800 lines.
- **FR-008.2**: All 77 ClassMethods SHALL move VERBATIM (identical body, signature,
  keywords incl. `Private`/`Internal`/`SqlProc`/`SqlName`/`Language=python`) into a
  superclass — exactly once each, none dropped, none duplicated.
- **FR-008.3**: The split SHALL use ObjectScript multiple inheritance; NO call site
  (Python/ObjectScript/SQL) may require modification.
- **FR-008.4**: Every superclass and facade SHALL compile cleanly via
  `scripts/test-container.sh compile-all`.
- **FR-008.5**: Net behavior change = zero. Full unit + e2e suites SHALL show no new
  failures vs the spec-186 baseline.
- **FR-008.6**: The SQL projection `DijkstraPath` and all `Language=python`
  SQL-function methods SHALL remain resolvable after the split (explicit test).
- **NFR-008.1**: No new dependencies; pure ObjectScript restructure.
- **NFR-008.2**: Each class is a separate `.cls` file under `iris_src/src/Graph/KG/`
  following the existing `Package.Class` → path convention.

## Success Criteria *(measurable)*

- **SC-1**: `wc -l` on every `Graph/KG/*.cls` ≤ 800; the two facades ≤ 100. *(flips
  `test_objectscript_god_classes_split` from xfail → pass.)*
- **SC-2**: `compile-all` succeeds with zero errors.
- **SC-3**: Method-resolution test: all 35 *resolvable* Python-called method names
  (14 NKGAccel + 21 Traversal) resolve on the two facade classes (introspect via
  `%Dictionary.CompiledMethod` or a probe). The 5 phantom names Python currently calls
  on NKGAccel (see Edge cases / T027) are explicitly EXCLUDED — they do not resolve
  pre- or post-split and are tracked as separate bugs, not assertions here.
- **SC-4**: Full unit suite ≥ 1,631 pass (no new failures); centrality/communities
  e2e at baseline (3 pre-existing closeness fails, nothing new).
- **SC-5**: `SELECT * FROM Graph_KG.DijkstraPath(...)` still executes.

## Tasks (high level — detailed breakdown in tasks.md)

- **T1**: Verify the method→cluster map against source (the tables above are
  estimates). Produce the authoritative assignment incl. every `Private` helper and
  its callers.
- **T2**: For each god class, create the N superclass `.cls` files by **deterministic
  source-slicing** (mirror the spec-186 AST-extraction lesson: do NOT hand-copy; cut
  exact method-text ranges to guarantee verbatim). ObjectScript has no AST tool here,
  so slice by `ClassMethod`/`Method` … matching-brace boundaries with a script and
  diff each moved method byte-for-byte against the original.
- **T3**: Rewrite each god class as a facade with the multiple-`Extends` clause.
- **T4**: `compile-all`; fix any cross-cluster private-call or SqlProc resolution
  issue surfaced by the compiler (the compiler is the tight inner gate here, akin to
  the 343 fast tests in spec 186).
- **T5**: Run method-resolution probe (SC-3) + the `DijkstraPath` SQL test (SC-5).
- **T6**: Run full unit + centrality/communities e2e; confirm baseline (SC-4).
- **T7**: Flip `test_objectscript_god_classes_split` xfail → pass; update the
  module-size guard if the new superclasses need to be in scope.
- **T8**: Changelog entry in AGENTS.md `## Recent Changes`.

## Out of scope

- The `Graph.KG.*` → `IVG.Core.*` package rename (its own future spec per AGENTS.md).
- Fixing the latent misrouted-call bugs (WCCJson/SubgraphJson/PageRankJson/CDLPJson
  on NKGAccel; Traversal.GetNodeDisplayText) — file separately.
- Any algorithm/behavior change, performance tuning, or new methods.
- Python-side (`iris_sql_store.py`) `_detect_arno`/dispatch — already done in spec 186.

## Risk & sequencing

- **Risk**: medium. No fast Python test net for ObjectScript — the **compiler is the
  inner loop** (fast: `compile-all` ~seconds) and the e2e suite is the outer gate
  (slower). Mitigated by verbatim source-slicing + per-class compile after each move.
- **Blast radius**: 7 caller `.cls` files + 35 resolvable Python-called method names,
  all preserved by inheritance (no edits) — the risk is in the *split*, not the callers.
- **Recommended order**: `Traversal` first (cleaner functional clusters, the
  `DijkstraPath`/`Language=python` edge cases live here so resolve them early), then
  `NKGAccel`.
- **Shippable increment**: each god class is independently splittable and committable;
  v2.0.x can take one without the other.
