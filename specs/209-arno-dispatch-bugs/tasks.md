# Tasks: Arno Algorithm Dispatch Bugs

**Input**: Design documents from `/specs/209-arno-dispatch-bugs/`
**Branch**: `209-arno-dispatch-bugs`

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: Which user story this task belongs to (US1, US2, US3)

---

## Phase 1: Setup

**Purpose**: Verify container and test infrastructure before any story work.

- [X] T001 Confirm `ivg-iris-enterprise` container running: `scripts/enterprise-container.sh status`
- [X] T002 Confirm `arno_iris_connection` fixture available in `tests/conftest.py`
- [X] T003 Confirm `Graph.KG.Algorithms` compiled in enterprise container via `iris_obj.classMethodValue("Graph.KG.Algorithms", "WCCJson")` smoke call

**Checkpoint**: Container up, fixture available, Algorithms class accessible.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Create the shared test graph fixture used by all three user stories.

- [X] T004 Create `tests/integration/test_arno_dispatch_bugs.py` with module docstring,
  imports, and `_make_dispatch_graph` fixture that builds a 10-node ring + cross-edges
  graph in `tests/integration/test_arno_dispatch_bugs.py`
- [X] T005 Add `dispatch_graph` session fixture to `tests/integration/test_arno_dispatch_bugs.py`
  that yields `(eng, conn)` with Arno loaded (uses `arno_loaded_connection` from spec 208
  pattern) and `IVG_DISABLE_ARNO` unset

**Checkpoint**: `pytest tests/integration/test_arno_dispatch_bugs.py --collect-only`
succeeds with no import errors.

---

## Phase 3: User Story 1 — PPR via Arno returns results (Priority: P1) 🎯 MVP

**Goal**: `execute_ppr(seed_ids, ...)` routes to `ArnoAccel.PPRJson` with the full JSON
array, eliminating the silent parsing error when Arno is loaded.

**Independent Test**: With Arno loaded, call `execute_ppr(["node"], 0.85, 20)` on the
dispatch graph. Assert non-empty rows, no error.

### Tests for User Story 1

> **Write these FIRST — verify they FAIL on current code before implementing the fix.**

- [X] T006 [US1] Write `TestPPRDispatch.test_ppr_arno_single_seed_returns_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with Arno loaded, call
  `eng._store.execute_ppr(["d209_0"], 0.85, 20)`, assert `not result.error` and
  `len(result.rows) > 0`
- [X] T007 [US1] Write `TestPPRDispatch.test_ppr_arno_multiseed_returns_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with Arno loaded, call
  `eng._store.execute_ppr(["d209_0","d209_5"], 0.85, 20)`, assert `result.rows is not None`
  and no `ValueError`
- [X] T008 [US1] Write `TestPPRDispatch.test_ppr_fallback_returns_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with `IVG_DISABLE_ARNO=1`, call
  `eng._store.execute_ppr(["d209_0"], 0.85, 20)`, assert `len(result.rows) > 0`
- [X] T009 [US1] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestPPRDispatch -v`
  and **confirm T006 and T007 FAIL** on current code (T008 may pass or fail)

### Implementation for User Story 1

- [X] T010 [US1] In `iris_vector_graph/stores/iris_sql_store.py` line ~616, change Arno
  PPR dispatch from `"Graph.KG.NKGAccel", "PPRJson"` to `"Graph.KG.ArnoAccel", "PPRJson"`
- [X] T011 [US1] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestPPRDispatch -v`
  and confirm all three tests PASS

**Checkpoint**: All PPR tests pass. `execute_ppr` works with single and multi-seed via
Arno, and falls back correctly when Arno disabled.

---

## Phase 4: User Story 2 — WCC and CDLP fallback to correct class (Priority: P2)

**Goal**: `execute_wcc()` and `execute_cdlp()` non-Arno fallback routes to
`Graph.KG.Algorithms` (not `Graph.KG.PageRank`), eliminating `<METHOD DOES NOT EXIST>`.

**Independent Test**: With `IVG_DISABLE_ARNO=1`, call `execute_wcc()` and `execute_cdlp(10)`
on the dispatch graph. Assert non-empty rows, no error.

### Tests for User Story 2

> **Write these FIRST — verify they FAIL on current code before implementing the fix.**

- [X] T012 [US2] Write `TestWCCCDLPFallback.test_wcc_fallback_returns_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with `IVG_DISABLE_ARNO=1` and
  `eng._store._arno_available = None`, call `eng._store.execute_wcc()`, assert
  `not result.error` and `len(result.rows) > 0`
- [X] T013 [US2] Write `TestWCCCDLPFallback.test_cdlp_fallback_returns_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with `IVG_DISABLE_ARNO=1`, call
  `eng._store.execute_cdlp(10)`, assert `not result.error` and `len(result.rows) > 0`
- [X] T014 [US2] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestWCCCDLPFallback -v`
  and **confirm both tests FAIL** on current code

### Implementation for User Story 2

- [X] T015 [P] [US2] In `iris_sql_store.py` line ~647, change WCC fallback from
  `"Graph.KG.PageRank", "WCCJson"` to `"Graph.KG.Algorithms", "WCCJson"`
- [X] T016 [P] [US2] In `iris_sql_store.py` line ~664, change CDLP fallback from
  `"Graph.KG.PageRank", "CDLPJson"` to `"Graph.KG.Algorithms", "CDLPJson"`
- [X] T017 [US2] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestWCCCDLPFallback -v`
  and confirm both tests PASS

**Checkpoint**: WCC and CDLP return correct results when Arno is disabled. No
`<METHOD DOES NOT EXIST>` errors.

---

## Phase 5: User Story 3 — PageRank fallback routes to correct method (Priority: P2)

**Goal**: `execute_pagerank()` non-Arno fallback routes to
`PageRank.PageRankGlobalJson(damping, maxIter)` instead of `RunJson` (which is PPR).

**Independent Test**: With `IVG_DISABLE_ARNO=1`, call `execute_pagerank(0.85, 20)` on
the dispatch graph. Assert non-empty rows with numeric scores.

### Tests for User Story 3

> **Write these FIRST — verify they FAIL on current code before implementing the fix.**

- [X] T018 [US3] Write `TestPageRankFallback.test_pagerank_fallback_returns_scored_rows` in
  `tests/integration/test_arno_dispatch_bugs.py`: with `IVG_DISABLE_ARNO=1` and
  `eng._store._arno_available = None`, call `eng._store.execute_pagerank(0.85, 20)`,
  assert `len(result.rows) > 0` and each row's score is a float
- [X] T019 [US3] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestPageRankFallback -v`
  and **confirm test FAILS** on current code

### Implementation for User Story 3

- [X] T020 [US3] In `iris_sql_store.py` line ~633, change PageRank fallback from
  `"Graph.KG.PageRank", "RunJson", str(damping), str(max_iterations)` to
  `"Graph.KG.PageRank", "PageRankGlobalJson", str(damping), str(max_iterations)`
- [X] T021 [US3] Run `pytest tests/integration/test_arno_dispatch_bugs.py::TestPageRankFallback -v`
  and confirm test PASSES

**Checkpoint**: PageRank returns scored nodes when Arno is disabled.

---

## Phase 6: Unit Tests (Constitution Principle III — write before fixes, must FAIL first)

**Purpose**: Offline unit tests verifying dispatch routing without a live container. Mock
`_arno_call` and `_call_classmethod` to assert the correct class+method string is passed.
These run on any machine with no IRIS container required.

- [X] T022 [P] [US1] Write `tests/unit/test_dispatch_routing.py::TestPPRRouting.test_ppr_arno_calls_arnoAccel`:
  mock `IRISGraphStore._arno_call`; call `execute_ppr(["n"], 0.85, 20)` with
  `_arno_available=True` and `_arno_capabilities={"algorithms":["ppr"]}`; assert mock
  called with `"Graph.KG.ArnoAccel"` as first arg (not `"Graph.KG.NKGAccel"`)
- [X] T023 [P] [US2] Write `tests/unit/test_dispatch_routing.py::TestWCCCDLPRouting.test_wcc_fallback_calls_algorithms`:
  mock `_call_classmethod`; call `execute_wcc()` with `_arno_available=False`; assert
  mock called with `"Graph.KG.Algorithms"` not `"Graph.KG.PageRank"`
- [X] T024 [P] [US2] Write `tests/unit/test_dispatch_routing.py::TestWCCCDLPRouting.test_cdlp_fallback_calls_algorithms`:
  same pattern for `execute_cdlp(10)` — assert `"Graph.KG.Algorithms"` called
- [X] T025 [P] [US3] Write `tests/unit/test_dispatch_routing.py::TestPageRankRouting.test_pagerank_fallback_calls_pageRankGlobalJson`:
  mock `_call_classmethod`; call `execute_pagerank(0.85, 20)` with `_arno_available=False`;
  assert mock called with `"PageRankGlobalJson"` not `"RunJson"`
- [X] T026 [US1] Write `tests/unit/test_dispatch_routing.py::TestPPRRouting.test_ppr_empty_seed_raises`:
  call `execute_ppr([], 0.85, 20)`; assert `ValueError` raised before any IRIS call
  (covers spec.md edge case and FR-006)
- [X] T027 Run `pytest tests/unit/test_dispatch_routing.py -v` and **confirm all unit
  tests FAIL** on current code before any fix is applied

**Checkpoint**: Unit tests written and confirmed failing. No container required.

---

## Phase 7: E2E Gate (Constitution Principle IV — non-optional, blocks Polish)

**Purpose**: Full integration verification against live `ivg-iris-enterprise` container.
All user story acceptance scenarios from spec.md must pass. This phase BLOCKS Phase 8.

- [X] T028 Run full dispatch bug integration suite:
  `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_arno_dispatch_bugs.py -v --tb=short`
  — all tests pass
- [X] T029 Run spec 208 regression tests:
  `pytest tests/integration/test_arno_deploy.py tests/integration/test_arno_deploy_flow.py tests/integration/test_arno_adjacency_helpers.py -v --tb=short`
  — 26 pass, 2 skip, zero failures
- [X] T030 Run unit tests as final gate:
  `pytest tests/unit/test_dispatch_routing.py -v` — all pass
- [X] T031 Measure coverage delta:
  `pytest tests/integration/test_arno_dispatch_bugs.py tests/unit/test_dispatch_routing.py --cov=iris_vector_graph/stores/iris_sql_store --cov-report=term-missing`
  — confirm `execute_ppr`, `execute_wcc`, `execute_cdlp`, `execute_pagerank` dispatch
  branches now covered (no uncovered lines in the fixed blocks)

**⚠️ GATE**: Do NOT proceed to Phase 8 until T028–T031 all pass.

---

## Phase 8: Polish

**Purpose**: Version bump, changelog, error surfacing fix, cleanup.

- [X] T032 [US1] In `iris_sql_store.py` `execute_ppr` except block (~line 623), change
  `return IVGResult(..., rows=[], error=str(e)[:200])` — verify `error` field is already
  populated (it is); add same pattern to `execute_wcc` (~line 654) and `execute_cdlp`
  (~line 671) which currently return bare `rows=[]` with no `error` field set (FR-006)
- [X] T033 [P] Bump version in `pyproject.toml` from `2.12.0` to `2.13.0`
- [X] T034 [P] Add v2.13.0 entry to `CHANGELOG.md` documenting the four dispatch fixes
  and FR-006 error surfacing
- [X] T035 [P] Run `ruff check iris_vector_graph/stores/iris_sql_store.py` — confirm no
  lint errors
- [X] T036 Commit: `fix(dispatch): v2.13.0 — PPR→ArnoAccel, WCC/CDLP→Algorithms, PageRank→PageRankGlobalJson, surface errors`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: No dependencies — start immediately
- **Phase 2 (Foundational)**: Depends on Phase 1
- **Phase 3 (US1 PPR)**: Depends on Phase 2 — can start as soon as T005 complete
- **Phase 4 (US2 WCC/CDLP)**: Depends on Phase 2 — independent of Phase 3, can run in
  parallel
- **Phase 5 (US3 PageRank)**: Depends on Phase 2 — independent of Phase 3 and 4, can run
  in parallel
- **Phase 6 (Unit Tests)**: Can start at Phase 2 — no container needed; write in parallel
  with Phases 3–5; must FAIL before any fix is applied
- **Phase 7 (E2E Gate)**: Depends on Phases 3, 4, 5, 6 all complete — BLOCKS Phase 8
- **Phase 8 (Polish)**: Depends on Phase 7 gate passing

### User Story Dependencies

- **US1 (PPR)**: Standalone — only touches dispatch line ~616
- **US2 (WCC/CDLP)**: Standalone — only touches dispatch lines ~647 and ~664
- **US3 (PageRank)**: Standalone — only touches dispatch line ~633

All three stories touch `iris_sql_store.py` but at different lines — no merge conflicts
if worked sequentially. Tests are all in the same new file `test_arno_dispatch_bugs.py`
and can be written in parallel (different classes).

### Parallel Opportunities

- T015 and T016 (WCC fix + CDLP fix) — different lines, apply together
- T006, T007, T008 (PPR integration tests) — different test methods, write in parallel
- T012, T013 (WCC/CDLP integration tests) — different test methods, write in parallel
- T022, T023, T024, T025, T026 (unit tests) — all different test methods, write in
  parallel; can overlap with integration test writing in Phases 3–5
- T033, T034, T035 (Polish) — different files, apply in parallel

---

## Parallel Example: Phase 3 (US1 PPR)

```bash
# Write all three PPR tests in parallel (different methods, same class):
Task: "test_ppr_arno_single_seed_returns_rows in test_arno_dispatch_bugs.py"
Task: "test_ppr_arno_multiseed_returns_rows in test_arno_dispatch_bugs.py"
Task: "test_ppr_fallback_returns_rows in test_arno_dispatch_bugs.py"
# Then apply the single dispatch fix (T010) and verify all pass (T011)
```

---

## Implementation Strategy

### MVP First (User Story 1 — PPR fix only)

1. Phase 1: Verify container
2. Phase 2: Create test file + fixture
3. Phase 3: Write PPR tests (fail), apply fix, verify pass
4. **STOP**: PPR is fixed, deployed and tested independently

### Incremental Delivery

1. Setup + Foundational → test file scaffolded
2. US1 (PPR) → PPR fixed, verified
3. US2 (WCC/CDLP) → fallback fixed, verified
4. US3 (PageRank) → fallback fixed, verified
5. Integration verification → full suite passes
6. Polish → version bump, changelog, commit

Each story is a single line change in `iris_sql_store.py` — independently verifiable,
independently committable.

---

## Notes

- All four dispatch fixes are in `iris_vector_graph/stores/iris_sql_store.py` at lines
  ~616, ~633, ~647, ~664
- No ObjectScript changes required — all correct classes already compiled in container
- `Graph.KG.Algorithms.WCCJson` and `CDLPJson` verified present in
  `iris_src/src/Graph/KG/Algorithms.cls`
- `Graph.KG.ArnoAccel.PPRJson(seedJson, damping, maxIter)` verified in `ArnoAccel.cls:133`
- `Graph.KG.PageRank.PageRankGlobalJson(damping, maxIter)` verified in `PageRank.cls:133`
