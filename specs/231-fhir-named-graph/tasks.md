<!-- markdownlint-disable MD013 -->

# Tasks: FHIR Repository as a Named Graph

**Input**: `specs/231-fhir-named-graph/spec.md`, `plan.md`

Tests come first in every phase. A phase's E2E tests are its gate.

## Phase 1: Setup

- [X] T001 Create `tests/e2e/fixtures/fhir/IVGTest/FHIRLoad.cls` (in-process dispatch helper)
- [X] T002 Create the scratch FHIR namespace fixture `fhir_namespace` in `tests/e2e/fhir_conftest.py` (install once per session, deploy IVG, load helper)

## Phase 2: Foundational — 4.0.1 fixes (US5)

- [X] T003 [P] [US5] Unit tests `tests/unit/test_231_fhir_bridge_fixes.py`: `return_top_k` passed; `patient_id` URL-encoded; deprecation warnings
- [X] T004 [P] [US5] Unit tests `tests/unit/test_231_cypher_api_fhir_allowlist.py`: `fhir_base_url` refused unless in `IVG_FHIR_ALLOWED_BASES`
- [X] T005 [P] [US5] Unit tests `tests/unit/test_231_show_constraints_fhir.py`: probes `fhir_bridges` table, not `Graph.KG.FHIRBridge`
- [X] T006 [P] [US5] Unit tests `tests/unit/test_231_ppr_graph.py`: `graph=` reaches `RunJson` and the store; named graph skips Arno; fallback filters `graph_id`
- [X] T007 [US5] E2E `tests/e2e/test_231_ppr_graph_e2e.py`: PPR over a named graph walks only that graph
- [X] T008 [US5] Fix `iris_vector_graph/fhir_bridge.py` (`return_top_k`, `quote`)
- [X] T009 [US5] Fix `iris_vector_graph/cypher_api.py` allowlist
- [X] T010 [US5] Fix `iris_vector_graph/_engine/admin.py` constraint probe
- [X] T011 [US5] Fix `docs/SEMANTIC_LAYER.md`
- [X] T012 [US5] Add `pGraph` to `iris_src/src/Graph/KG/PageRank.cls:RunJson`; thread `graph` through `_engine/algorithms.py`, `stores/iris_sql_store.py`, `store_protocol.py`, `schema.py` SQL proc body

## Phase 3: US1 — Project a repository as a graph

- [X] T013 [P] [US1] Unit tests `tests/unit/test_231_fhir_graph_schema.py`: DDL for `fhir_graphs`, `fhir_unresolved`, `code_crosswalk` in the schema script
- [X] T014 [P] [US1] Unit tests `tests/unit/test_231_fhir_graph_engine.py`: engine methods call the right class methods with the right arguments and parse replies; graph-ID derivation
- [X] T015 [US1] E2E `tests/e2e/test_231_fhir_graph_build_e2e.py`: US1 scenarios 1–7, plus the colon round-trip (SC-003)
- [X] T016 [US1] DDL in `iris_vector_graph/schema.py`
- [X] T017 [US1] `iris_src/src/Graph/KG/FHIRGraph.cls`: `Register`, `Rebuild`, `Status`, shared resync machinery
- [X] T018 [US1] `iris_vector_graph/_engine/fhir_graph.py` mixin; wire into `engine.py`

## Phase 4: US2 — Sync

- [X] T019 [P] [US2] Unit tests `tests/unit/test_231_fhir_sync_task.py`: task class source contract (extends `%SYS.Task.Definition`, `GraphId`, `OnTask` calls `SyncOnce`)
- [X] T020 [US2] E2E `tests/e2e/test_231_fhir_graph_sync_e2e.py`: US2 scenarios 1–7 and SC-002, SC-006
- [X] T021 [US2] `FHIRGraph.SyncOnce`, `Schedule`, `Unschedule`; `iris_src/src/Graph/KG/FHIRGraphSyncTask.cls`

## Phase 5: US3 — Concept pipeline

- [X] T022 [P] [US3] Unit tests `tests/unit/test_231_fhir_concepts.py`: argument validation, relation check, pipeline wiring
- [X] T023 [US3] E2E `tests/e2e/test_231_fhir_concept_pipeline_e2e.py`: US3 scenarios, latency budget SC-005
- [X] T024 [US3] `FHIRGraph.ResolveConcepts`, `ExpandConcepts`; engine `fhir_resolve_concepts`, `fhir_concept_ppr`, `code_crosswalk_add`

## Phase 6: US4 — Crosswalk migration

- [X] T025 [P] [US4] Unit tests `tests/unit/test_231_crosswalk_migration.py`
- [X] T026 [US4] E2E in `tests/e2e/test_231_fhir_concept_pipeline_e2e.py`: migration re-runnable, write-through
- [X] T027 [US4] `migrate_fhir_bridges_to_crosswalk`; write-through in `fhir_bridge.py`

## Phase 7: CLI, deprecation, docs

- [X] T028 [P] Unit tests `tests/unit/test_231_cli_fhir.py`
- [X] T029 [P] Unit tests `tests/unit/test_231_fhir_event_deprecation.py`
- [X] T030 CLI `ivg fhir ...` in `iris_vector_graph/cli.py`
- [X] T031 `/fhir-event` `graph` param + deprecation in `api/routers/fhir_event.py`
- [X] T032 `docs/FHIR_GRAPH.md`, `CHANGELOG.md` (4.0.1 and 4.1.0 sections), `docs/KNOWN_ISSUES.md`

## Phase 8: Polish

- [X] T033 Full unit suite; the 231 E2E set; ObjectScript compile clean
- [X] T034 ruff on changed files; markdownlint + prettier on changed `.md`

## Dependencies

Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 6 → Phase 7 → Phase 8. US3 needs
`RunJson(pGraph)` from Phase 2.
