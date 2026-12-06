# Tasks: Community Detection in ObjectScript (Communities.cls)

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)
**Branch**: `182-communities-objectscript`

Task IDs are dependency-ordered. `[P]` = parallelizable with siblings.

## Phase 1: Setup

- [ ] **T001** Create `iris_src/src/Graph/KG/Communities.cls` skeleton: class `Graph.KG.Communities Extends %RegisteredObject [ SqlSchemaName = Graph_KG ]` with 4 ClassMethod stubs (`TriangleCountJson`, `SCCJson`, `KCoreJson`, `LeidenJson`) each returning `"ERROR:not implemented"`, plus a private `BuildSymAdj()` helper stub. Deploy + compile clean on `ivg-iris`.
- [ ] **T002** Add a shared private helper `BuildSymAdj(topKignored)` that walks `^NKG(-1)` + `^NKG(-2)` once and materializes `^||ccAdj(idx, nbrIdx)=1` (dedup, skip self-loops). Add `NodeCount()` reading `^NKG("$meta","nodeCount")`. Verify with a 3-node manual graph via `iris_execute`.

## Phase 2: TriangleCount (P1, MVP)

- [ ] **T003** Implement `TriangleCountJson(topK)`: symmetrized neighbor intersection per node; triangles + LCC; emit JSON sorted by descending triangles, contiguous order. `"ERROR:^NKG not built"` guard.
- [ ] **T004** Verify via `iris_execute` on K5 (expect triangles=6, lcc=1.0 each) and a directed path (expect 0).
- [ ] **T005** Un-xfail `tests/e2e/test_communities_e2e.py::TestCypherProcedureXfail::test_cypher_call_ivg_triangle_count`; add networkx-parity assertion (Pearson > 0.95). Run via Cypher path on `ivg-iris`.

## Phase 3: SCC (P1)

- [ ] **T006** Implement `SCCJson(topK)`: iterative Tarjan over directed `^NKG(-1)` with `^||ccTarjanStack` work-frames + `^||ccIndex/ccLow/ccOnStack/ccSccStack`. Assign component IDs 0..K-1 by descending size. `"ERROR:^NKG not built"` guard.
- [ ] **T007** Verify via `iris_execute`: directed cycle → 1 component size n; DAG → n singletons.
- [ ] **T008** Un-xfail `test_cypher_call_ivg_scc`; add networkx set-equality assertion. Run via Cypher path.

## Phase 4: KCore (P2)

- [ ] **T009** Implement `KCoreJson(topK)`: Batagelj-Zaversnik bucket sort over symmetrized `^||ccAdj`; coreness = degree at removal. Emit JSON sorted by descending coreness.
- [ ] **T010** Verify via `iris_execute`: K4 → coreness=3 each.
- [ ] **T011** Un-xfail `test_cypher_call_ivg_kcore`; add networkx `core_number` exact-match assertion. Run via Cypher path.

## Phase 5: Leiden (P3, spike-gated — FR-012)

- [ ] **T012** SPIKE: implement greedy modularity local-moving in `LeidenJson` over symmetrized adjacency (gamma=1.0 modularity, gamma≠1.0 CPM); single-level + iterate to `maxLevels` or convergence (`tol`); thread `randomSeed` into tie-break. Measure karate-club ARI vs leidenalg reference.
- [ ] **T013** GATE (FR-012): if ARI > 0.75 on karate → un-xfail `test_cypher_call_ivg_leiden` with modularity-within-0.05 + cardinality assertions. If ARI ≤ 0.75 → keep `LeidenJson` shipping the greedy result, keep the Leiden Cypher test xfail with accurate reason "pure-ObjectScript Leiden is greedy-only; use engine.leiden_communities() for canonical Leiden", document in ENGINEERING_DEBT.md. Either way, T002-T011 ship.

## Phase 6: Wire + Verify

- [ ] **T014** Confirm `iris_vector_graph/schema.py` SQL functions `kg_TriangleCount/kg_SCC/kg_KCore/kg_Leiden` call `##class(Graph.KG.Communities).*Json(...)` (already point there per spec context — verify signatures match the new method args). Re-run `initialize_schema()` to recreate functions.
- [ ] **T015** Add `Graph.KG.Communities` ordered compile to `tests/conftest.py` `_deploy_objectscript` and `schema.py` deploy (after GraphIndex, alongside the other classes — verify it's picked up by LoadDir).
- [ ] **T016** Run `objectscript-guardrails` checklist on `Communities.cls` (Quit-not-Return in For loops, `$Number(_,15)` capping on float accumulation, process-private global cleanup, no SQL reserved-word collisions).
- [ ] **T017** Full verification: `tests/e2e/test_communities_e2e.py` (all pass or Leiden xfail per T013), `tests/e2e/test_centrality_e2e.py` (16 pass, no regression), unit suite (1517+ pass, 0 fail).
- [ ] **T018** Update README changelog + ENGINEERING_DEBT.md (close or reclassify the community Cypher xfail note). Set spec.md Status → Done.

## Dependencies

- T001 → T002 → (T003, T006, T009 can then proceed; T003/T006/T009 are independent `[P]`)
- T003 → T004 → T005; T006 → T007 → T008; T009 → T010 → T011
- T002 → T012 → T013 (Leiden needs BuildSymAdj)
- All implementation → T014 → T015 → T016 → T017 → T018

## Parallelizable

- `[P]` T003, T006, T009 (three independent algorithms, same file — coordinate edits sequentially but logically independent)
- `[P]` T005, T008, T011 (test un-xfails, independent test functions)
