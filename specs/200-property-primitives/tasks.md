# Tasks: Property-Side Read Primitives (200-property-primitives)

**Feature**: Property-side read primitives for IRISGraphEngine
**Branch**: `200-property-primitives`
**Created**: 2026-07-29
**Status**: All tasks complete — implementation committed

---

## Phase 1: Setup

- [X] T001 Verify `.specify/` prerequisites script passes on feature branch `200-property-primitives`
- [X] T002 Create `specs/200-property-primitives/` directory structure with spec.md, plan.md, tasks.md, checklists/

---

## Phase 2: Foundational

- [X] T003 Read `iris_vector_graph/_engine/nodes_edges.py` to understand insertion point after `get_nodes_by_label`
- [X] T004 Read `iris_vector_graph/schema.py` to confirm `rdf_props PRIMARY KEY (s, key)` and table naming convention
- [X] T005 Read `ConsumerC/specs/066-kg-write-ivg-engine/IVG-ENHANCEMENT-property-primitives.md` to confirm all 9 requested signatures

---

## Phase 3: Core property scan (US1 + US2)

Phase gate: `TestGetNodeIdsByPropertyUnit` and `TestGetNodesByPropertyUnit` (32 unit tests) pass.

- [X] T006 [US1] Write `TestGetNodeIdsByPropertyUnit` unit tests in `tests/unit/test_property_primitives.py` (7 tests: key_only, key_and_val, limit_positive, limit_zero, limit_negative, empty_result, filters_none_rows)
- [X] T007 [US2] Write `TestGetNodesByPropertyUnit` unit tests (2 tests: delegates_to_get_nodes, empty_ids_skips_get_nodes)
- [X] T008 [US1] Implement `get_node_ids_by_property(key, val=None, limit=None) -> list[str]` in `iris_vector_graph/_engine/nodes_edges.py` — single-table `rdf_props` scan, TOP n, no JOIN
- [X] T009 [US2] Implement `get_nodes_by_property(key, val=None, limit=None) -> list[dict]` — delegates to `get_node_ids_by_property` + `get_nodes`

---

## Phase 4: Pair and value scans (US3 + US4)

Phase gate: unit tests for US3/US4 pass; integration test `TestPropertyPrimitivesIntegration` phase gate after T025.

- [X] T010 [US3] Write `TestGetPropertyPairsUnit` unit tests (2 tests: returns_subject_value_pairs, filters_none_subject)
- [X] T011 [US3] Write `TestGetPropertyPairsLikeUnit` unit tests (3 tests: returns_pairs, limit_positive_emits_top, limit_zero_no_top)
- [X] T012 [US4] Write `TestGetPropertyValuesUnit` unit tests (2 tests: returns_values_list, filters_none)
- [X] T013 [US4] Write `TestPropertyValueExistsUnit` unit tests (3 tests: true_when_row_found, false_when_no_row, false_on_exception)
- [X] T014 [US4] Write `TestCountSubjectsWithPropertyUnit` unit tests (4 tests: returns_count, with_val_filter, returns_zero_on_empty, returns_zero_on_exception)
- [X] T015 [US3] Implement `get_property_pairs(key) -> list[tuple[str, str]]` in `iris_vector_graph/_engine/nodes_edges.py`
- [X] T016 [US3] Implement `get_property_pairs_like(key, like, limit=None) -> list[tuple[str, str]]`
- [X] T017 [US4] Implement `get_property_values(key) -> list[str]`
- [X] T018 [US4] Implement `property_value_exists(key, like) -> bool` — TOP 1 probe
- [X] T019 [US4] Implement `count_subjects_with_property(key, val=None) -> int`

---

## Phase 5: Utility and JSON extraction (US5 + US6)

- [X] T020 [US5] Write `TestGetJsonFieldValuesUnit` unit tests (2 tests: extracts_field, filters_none)
- [X] T021 [US6] Write `TestGetNodeIdsLikeUnit` unit tests (2 tests: returns_matching_ids, filters_none)
- [X] T022 [US5] Implement `get_json_field_values(key, field) -> list[str]` — server-side `$PIECE` extraction
- [X] T023 [US6] Implement `get_node_ids_like(pattern) -> list[str]` — nodes table LIKE scan

---

## Phase 6: B3/B4 documentation tests

- [X] T024 Write `TestKgNeighborsCypherUnit` (3 tests documenting kg_NEIGHBORS uses execute_cypher)
- [X] T025 Write `TestKgKnnVecFallbackSignalUnit` (2 tests documenting B4 WARNING log on fallback)

---

## Phase 7: Integration tests (E2E phase gate)

Phase gate: All 15 integration tests in `TestPropertyPrimitivesIntegration` pass against ivg-iris.

- [X] T026 [P] Write integration test fixtures: insert 5 test nodes with (name, status, score) properties using uuid-prefixed ids
- [X] T027 [P] Write cleanup fixture: DELETE rdf_props and nodes WHERE s/node_id LIKE prefix
- [X] T028 [US1] Integration: `test_get_node_ids_by_property_key_only` — expects 5 prefix-matching ids
- [X] T029 [US1] Integration: `test_get_node_ids_by_property_key_val` — expects 3 "active" nodes (nodes 0, 2, 4)
- [X] T030 [US1] Integration: `test_get_node_ids_by_property_limit` — expects <= 2 results with limit=2
- [X] T031 [US2] Integration: `test_get_nodes_by_property` — expects 3 hydrated dicts for active nodes
- [X] T032 [US3] Integration: `test_get_property_pairs` — expects 5 (id, status_value) pairs
- [X] T033 [US4] Integration: `test_get_property_values` — expects "active" and "inactive" in result
- [X] T034 [US4] Integration: `test_property_value_exists_true` — LIKE "Test Node%"
- [X] T035 [US4] Integration: `test_property_value_exists_false` — LIKE "NONEXISTENT_XYZ%"
- [X] T036 [US3] Integration: `test_get_property_pairs_like` — 5 pairs matching "Test Node%"
- [X] T037 [US3] Integration: `test_get_property_pairs_like_limit` — <= 2 pairs
- [X] T038 [US5] Integration: `test_get_json_field_values` — extracts source_url from JSON metadata
- [X] T039 [US6] Integration: `test_get_node_ids_like` — exactly 5 ids for prefix:%
- [X] T040 [US4] Integration: `test_count_subjects_with_property` — count >= 5
- [X] T041 [US4] Integration: `test_count_subjects_with_property_val` — count >= 3 for "active"
- [X] T042 Integration: `test_kg_neighbors_returns_neighbors` — kg_NEIGHBORS via Cypher on clean container

---

## Phase 8: Version bump and changelog

- [X] T043 Bump version `pyproject.toml`: `"2.4.8"` → `"2.5.0"`
- [X] T044 Add `CHANGELOG.md` v2.5.0 section documenting all 9 primitives and B3/B4 fixes

---

## Dependencies

- T008 depends on T006 (tests first)
- T009 depends on T007, T008
- T015-T019 depend on T010-T014
- T022-T023 depend on T020-T021
- T028-T042 depend on T008-T023 (all implementations complete before integration)
- T043-T044 depend on T042 (phase gate passed)

## Parallel Opportunities

- T010-T014 can run in parallel (different test classes, no inter-dependency)
- T015-T019 can run in parallel after T010-T014
- T020-T021 can run in parallel
- T026-T027 (fixture setup/teardown) are parallel within integration class setup
- T028-T042 are all read-only integration tests against isolated prefixed data — can run in parallel
