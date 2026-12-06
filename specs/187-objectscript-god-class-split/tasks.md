# Tasks: ObjectScript God-Class Split (FR-008)

**Feature**: `187-objectscript-god-class-split`
**Input**: spec.md, plan.md, research.md, data-model.md, quickstart.md
**Tech**: ObjectScript (IRIS 2025.1+); container `iris_vector_graph` (alias `ivg-iris`)
via `iris-devtester` / `scripts/test-container.sh`. No Python changes.

## Format: `[ID] [P?] [Story] Description with file path`

## User Story → label map (from spec.md)
- **US1 (P1)** — A contributor can find/edit an algorithm in a focused class (≤800L).
- **US2 (P1)** — Every existing caller keeps working unchanged (zero source edits).
- US3/US4/US5 in spec are edge cases (SqlProc, Language=python, latent bugs) folded into
  US2's resolution tests + the OUT-OF-SCOPE bug filing.

## Delivery strategy
Per-god-class increments (each independently shippable per spec "Shippable increment").
**Order: Traversal first** (DijkstraPath SqlProc + Language=python edge cases live here —
resolve early), then NKGAccel. Inner gate = ObjectScript compiler; outer gate = e2e.

---

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 Ensure container is up and current source deployed: run `scripts/test-container.sh up` then `scripts/test-container.sh deploy` from repo root; confirm `scripts/test-container.sh status` is healthy
- [X] T002 Capture pre-split baseline: run `CI=true PYTHONPATH=. python3 -m pytest tests/e2e/test_centrality_e2e.py tests/e2e/test_communities_e2e.py -q -m "not perf"` and record the exact pass/fail set (expected: 3 failed / 32 passed) into `specs/187-objectscript-god-class-split/baseline.txt`
- [X] T003 Verify the authoritative method inventory from source (NOT the graph — see codebase-memory-findings.md): run `rg '^ClassMethod' iris_src/src/Graph/KG/NKGAccel.cls` (expect 37) and `rg '^ClassMethod' iris_src/src/Graph/KG/Traversal.cls` (expect 40); save both lists to `specs/187-objectscript-god-class-split/method-inventory.txt`

## Phase 2: Foundational (Blocking Prerequisites)

- [X] T004 Resolve R4 namespace question on the live container: test whether a class `Graph.KG.NKGAccel` can coexist with package `Graph.KG.NKGAccel.*` — create a throwaway `Graph.KG.NKGAccel.Probe` class + compile via `scripts/test-container.sh compile`; if it fails, switch all new class names to sibling form (`Graph.KG.NKGAccelLoader`, etc.) and update data-model.md. Record decision in `specs/187-objectscript-god-class-split/research.md` (R4)
- [X] T005 Write the verbatim source-slicer helper script `scripts/split_cls.py` that, given a `.cls` file + a list of method names, extracts each `ClassMethod`/`Method` header-to-matching-brace block verbatim, and byte-diffs the extracted text against the original (fail loudly on any mismatch). This is the spec-186 anti-rewrite safeguard (research R2)
- [X] T006 [P] Write the resolution+SQL e2e test `tests/e2e/test_objectscript_split_resolution.py` FIRST (test-first, Principle III): assert all 35 RESOLVABLE Python-called method names (14 NKGAccel + 21 Traversal, from method-inventory.txt — EXCLUDING the 6 phantom/misrouted names in T027) resolve on the facade classes via introspection, and `SELECT * FROM Graph_KG.DijkstraPath(...)` executes. `SKIP_IRIS_TESTS` defaults to `"false"`; no hardcoded ports (use the conftest container attach). It MUST pass against the un-split classes first (the 35 resolvable names already resolve pre-split) so a later regression is detectable

## Phase N-1: End-to-End Tests (IRIS — Principle IV, Non-Optional)

> The existing e2e suites are the behavior oracle; T006 adds the resolution/SQL contract.
> These run after each story's split (T0xx gates) — not deferred to polish.

---

## Phase 3: User Story 2 — Callers keep working (Priority: P1) 🎯 MVP-enabler

**Goal**: The zero-breakage guarantee. Implemented as the contract test + the compiler
gate that every later split task must satisfy. (US2 precedes US1 mechanically: the split
work in US1 is only "done" when US2's guarantees hold.)

**Independent test**: T006 resolution test passes; `compile-all` clean; e2e at baseline.

- [X] T007 [US2] Confirm T006 resolution test passes against the CURRENT (un-split) classes — establishes the contract baseline before any split
- [X] T008 [US2] Confirm `scripts/test-container.sh compile-all` is clean on the current tree (no pre-existing compile breakage that would mask split errors)

**Checkpoint**: contract + compile baselines green → US1 split work can begin.

---

## Phase 4: User Story 1 — Split `Traversal.cls` into focused classes (Priority: P1)

**Goal**: `Traversal.cls` (1,302L/40 methods) → facade ≤100L + 4 superclasses ≤800L each.
**Independent test**: facade ≤100L; each new class ≤800L; `compile-all` clean; T006 +
centrality/communities e2e at baseline; `DijkstraPath` SQL resolves.

- [X] T009 [US1] Run `scripts/split_cls.py` to extract the **Traversal.Build** cluster (BuildKG, InitNKGSkeleton, NKGEdgeCount, NKGNodeCount, BuildNKG, BackfillDegp, Build2HopStats, Build2HopExactStats, KGEdgeCount, NKGPopulated) into `iris_src/src/Graph/KG/Traversal/Build.cls` (class `Graph.KG.Traversal.Build` per T004 decision); byte-diff verifies verbatim
- [X] T010 [US1] Extract the **Traversal.BFS** cluster (BFS, BFSFast, BFSJSON, BFSFastJson, BFSFastJsonChunked, BFSFastJsonSorted, BFSFastCountDistinct, ReadBFSChunk, ReadBFSResults, ReadBFSPage, all Traverse* helpers incl. `TraverseWithPredicatePy [Private,Language=python]`) into `iris_src/src/Graph/KG/Traversal/BFS.cls`; preserve every keyword verbatim; byte-diff verifies
- [X] T011 [US1] Extract the **Traversal.Paths** cluster (ShortestPathJson, BuildPaths, DFSPaths, BacktrackPath, DijkstraJson, DijkstraBacktrack, `DijkstraProc [SqlProc, SqlName=DijkstraPath]`) into `iris_src/src/Graph/KG/Traversal/Paths.cls`; set `SqlSchemaName = Graph_KG` on this class (or keep DijkstraProc on facade) per research R3; byte-diff verifies
- [X] T012 [US1] Extract the **Traversal.KHop** cluster (KHopCount, KHopNeighborIds, KHop2Count, KHop2NeighborIds, KHop2CountFast, KHop2CountExact) into `iris_src/src/Graph/KG/Traversal/KHop.cls`; byte-diff verifies
- [X] T013 [US1] Rewrite `iris_src/src/Graph/KG/Traversal.cls` as the facade: `Class Graph.KG.Traversal Extends (%RegisteredObject, Graph.KG.Traversal.Build, Graph.KG.Traversal.BFS, Graph.KG.Traversal.Paths, Graph.KG.Traversal.KHop) [ SqlSchemaName = Graph_KG ]` with no own methods (or only DijkstraProc if T011 left it here); ≤100 lines
- [X] T014 [US1] Gate: `scripts/test-container.sh deploy && scripts/test-container.sh compile-all` — fix any cross-cluster `..PrivateHelper()` resolution or SqlProc projection error the compiler surfaces (inner loop)
- [X] T015 [US1] Gate: run T006 resolution test + `pytest tests/e2e/test_ic13_shortest_path.py tests/e2e/test_cypher_vl_path_bfs.py -m "not perf"`; confirm no new failures vs baseline (compare to T002); confirm `Graph_KG.DijkstraPath(...)` executes (SC-5)
- [X] T016 [US1] Commit the Traversal split (independently shippable increment)

**Checkpoint**: Traversal split done, behavior at baseline, callers untouched.

---

## Phase 5: User Story 1 (cont.) — Split `NKGAccel.cls` into focused classes (Priority: P1)

**Goal**: `NKGAccel.cls` (1,629L/37 methods) → facade ≤100L + 4 superclasses ≤800L each.
**Independent test**: facade ≤100L; each new class ≤800L; `compile-all` clean; centrality
e2e (Closeness/Eigenvector/Betweenness) at baseline.

- [ ] T017 [US1] Extract the **NKGAccel.Loader** cluster (UseNKG, ResetCache, Load, Unload, IsLoaded, InvalidateAdjCache, WarmAdjCache, `CacheNKGAdj [Private]`, Capabilities, BuildNKGRust, GetFirstNKGNode) into `iris_src/src/Graph/KG/NKGAccel/Loader.cls`; byte-diff verifies
- [ ] T018 [US1] Extract the **NKGAccel.Adjacency** cluster (ExportAdjacency, ExportAdjacencyNKG, ExportAdjacencyKG, ExportAdjacencyFromSeed, ExportAdjacencyWithPreds — all `[Private]` — StoreLargeOut, ReadLargeOutChunk, ReadKHopResults) into `iris_src/src/Graph/KG/NKGAccel/Adjacency.cls`; byte-diff verifies
- [ ] T019 [US1] Extract the **NKGAccel.Traversal** cluster (KHopNeighbors, KHopNeighborsSorted — contains column-1 label `KHSDone`, move verbatim — KHopJson, PPRNative, PPRJson, RandomWalkJson, BFSJson, ShortestPathNKG, CountDistinctKHop, Build2HopExact) into `iris_src/src/Graph/KG/NKGAccel/Traversal.cls`; byte-diff verifies
- [ ] T020 [US1] Extract the **NKGAccel.Centrality** cluster (ClosenessGlobal, EigenvectorGlobal, BetweennessGlobal, BetweennessWorker, BetweennessGlobalParallel, `BuildBitAdj [Private]`, BetweennessNeighborhood, `BetweennessNeighborhoodOS [Private]`) into `iris_src/src/Graph/KG/NKGAccel/Centrality.cls`; byte-diff verifies
- [ ] T021 [US1] Rewrite `iris_src/src/Graph/KG/NKGAccel.cls` as the facade: `Class Graph.KG.NKGAccel Extends (%RegisteredObject, Graph.KG.NKGAccel.Loader, Graph.KG.NKGAccel.Adjacency, Graph.KG.NKGAccel.Traversal, Graph.KG.NKGAccel.Centrality)` with no own methods; ≤100 lines
- [ ] T022 [US1] Gate: `scripts/test-container.sh deploy && compile-all` — fix any cross-cluster private-call resolution error (esp. Betweenness*→BuildBitAdj, Centrality→Loader UseNKG)
- [ ] T023 [US1] Gate: run T006 resolution test + `pytest tests/e2e/test_centrality_e2e.py tests/e2e/test_communities_e2e.py -m "not perf"`; confirm exactly the 3 pre-existing closeness fails, nothing new (compare to T002)
- [ ] T024 [US1] Commit the NKGAccel split (independently shippable increment)

**Checkpoint**: both god classes split; all callers untouched; behavior at baseline.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T025 [P] Flip the size guard: remove `@pytest.mark.xfail` from `test_objectscript_god_classes_split` in `tests/regression/test_module_size.py`; extend its target globbing to include `iris_src/src/Graph/KG/NKGAccel/*.cls` and `Traversal/*.cls`; run `pytest tests/regression/test_module_size.py` — must pass (SC-1)
- [ ] T026 [P] Full regression: `CI=true PYTHONPATH=. python3 -m pytest tests/unit -q` — confirm ≥1,631 pass, no NEW failures vs spec-186 baseline (account for container data-state drift per spec-186 notes)
- [ ] T027 [P] File the OUT-OF-SCOPE latent misrouted/dead-call bugs found during scoping (do NOT fix here): (a) Python calls 5 methods on `Graph.KG.NKGAccel` that are not defined there — `WCCJson`/`SubgraphJson` (in ArnoAccel/Subgraph/Algorithms), `CDLPJson` (in Algorithms/ArnoAccel), `ReadBFSPage` (actually in `Graph.KG.Traversal`, misrouted), and `PageRankJson` (defined NOWHERE — dead call); (b) `EmbedQueue.cls:48` calls `Graph.KG.Traversal.GetNodeDisplayText` which exists nowhere
- [ ] T028 Changelog: add a `187-objectscript-god-class-split (v2.0.x)` entry to AGENTS.md `## Recent Changes` summarizing the split (Traversal 1302→facade+4, NKGAccel 1629→facade+4, multiple-inheritance, zero caller change, e2e at baseline)
- [ ] T029 [P] Update `specs/187-objectscript-god-class-split/codebase-memory-findings.md` status if the DEFINES_METHOD indexing bug gets addressed; optionally re-index and re-verify method linkage post-split

---

## Dependencies & Execution Order

- **Setup (T001-T003)** → **Foundational (T004-T006)** → **US2 contract baseline (T007-T008)** → **US1 Traversal split (T009-T016)** → **US1 NKGAccel split (T017-T024)** → **Polish (T025-T029)**.
- T004 (namespace decision) blocks all extraction tasks (T009+).
- T005 (slicer) blocks all extraction tasks (T009-T012, T017-T020).
- T006 (resolution test) blocks T007 and all gate tasks (T015, T023).
- Within Traversal: T009-T012 are independent extractions (different files) but all precede T013 (facade) → T014 (compile) → T015 (e2e) → T016 (commit). T013 depends on T009-T012.
- Within NKGAccel: T017-T020 independent → T021 → T022 → T023 → T024.
- Traversal phase (T009-T016) and NKGAccel phase (T017-T024) are independent of each other and could run in either order; spec recommends Traversal first (SqlProc/python edge cases).

## Parallel Execution Opportunities

- **T006** can be written in parallel with **T004/T005** (different files: test vs script).
- **Traversal extractions T009, T010, T011, T012** are `[P]` — each writes a separate new `.cls` file, no interdependency — but ALL must finish before T013 (facade Extends them).
- **NKGAccel extractions T017, T018, T019, T020** are `[P]` — same rationale, before T021.
- **Polish T025, T026, T027, T029** are `[P]` (different files/concerns).
- NOTE: extractions also EDIT the source god class (removing moved methods). If `split_cls.py` mutates the single source file in place, the four extractions per class are **serial on that file**, not parallel. Decide in T005: either (a) slicer reads original once and each task writes only its new file + a final task strips the god class, or (b) run serially. Prefer (a) to keep [P].

## Implementation Strategy

- **MVP = Traversal split alone** (T001-T016): retires the larger-risk class (SqlProc +
  Language=python edge cases), proves the inheritance pattern end-to-end, independently
  shippable. NKGAccel (T017-T024) follows as a second increment.
- **Inner loop**: ObjectScript compiler (`compile-all`, seconds) after every class move —
  the analog of spec-186's 343 fast translator tests.
- **Hard rule**: every method moved VERBATIM via `split_cls.py` byte-diff (no hand-copy —
  spec-186 `_execute_parsed` lesson). A failed byte-diff stops the task.
- **Gate discipline**: never advance past a checkpoint with a new e2e failure vs the T002
  baseline.
