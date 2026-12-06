# Tasks — Spec 217: create_relationship Missing Node Error

## Phase 1: NodeNotFoundError + detection (US1 — unit)

**Phase gate**: `pytest tests/unit/test_217_ledger_missing_node.py -v -k "error"` — Phase 1 tests pass.

- [ ] T001 [US1] Write unit test `test_node_not_found_error_raised_on_commit` — mock commit response with outcome="failed_op" reason="node_not_found: 'B'" → `NodeNotFoundError` raised with `.missing_node == "B"` — must FAIL before T003
- [ ] T002 [US1] Write unit test `test_node_not_found_error_is_ledger_error` — `NodeNotFoundError` is subclass of `LedgerError` — must FAIL before T003
- [ ] T003 [P] [US1] Add `NodeNotFoundError(LedgerError)` to `iris_vector_graph/ledger/errors.py` with `.missing_node: str` attribute and helpful message
- [ ] T004 [P] [US1] In `GraphLedger.commit()` in `client.py`, detect `outcome == "failed_op"` and `reason` starting with `"node_not_found: '"` → parse missing node ID and raise `NodeNotFoundError`
- [ ] T005 [P] [US1] Export `NodeNotFoundError` from `iris_vector_graph/ledger/__init__.py`
- [ ] T006 [US1] Run: `pytest tests/unit/test_217_ledger_missing_node.py -v -k "error"` — T001-T002 pass ✅ Phase 1 gate

## Phase 2: auto_stub_missing_nodes (US2 — E2E gate)

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_217_ledger_missing_node_e2e.py -v` — all pass before Phase 3.

- [ ] T007 [US2] Write unit test `test_auto_stub_prepends_upsert_nodes` — `Changeset(auto_stub_missing_nodes=True).create_relationship("A","CALLS","B")` → ops list contains upsert_node("A") and upsert_node("B") before create_rel — must FAIL before T009
- [ ] T008 [US2] Write unit test `test_auto_stub_skips_existing_ops` — changeset already has create_node("B"); create_relationship("A","CALLS","B") → no duplicate upsert_node for "B" — must FAIL before T009
- [ ] T009 [P] [US2] Add `auto_stub_missing_nodes: bool = False` to `Changeset.__init__` in `changeset.py`; in `create_relationship()`, when True, prepend `upsert_node` for source and target if not already in ops
- [ ] T010 [P] [US2] Write E2E test `test_auto_stub_creates_missing_node_and_relationship` in `tests/integration/test_217_ledger_missing_node_e2e.py`: enable ledger; `Changeset(auto_stub_missing_nodes=True).create_relationship("new-s","CALLS","new-o")`; after commit, `engine.get_nodes(["new-o"], [])` returns result and edge visible in diff — must FAIL before T009
- [ ] T011 [P] [US2] Write E2E test `test_missing_node_raises_node_not_found_error` in E2E file: ledger enabled; commit relationship to non-existent node without auto_stub → `NodeNotFoundError` raised with `.missing_node` set — must FAIL before T004
- [ ] T012 [US2] Run unit gate: `pytest tests/unit/test_217_ledger_missing_node.py -v` — T007-T008 pass ✅ unit gate
- [ ] T013 [US2] Run E2E gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_217_ledger_missing_node_e2e.py -v` — T010-T011 pass ✅ Phase 2 E2E gate

## Phase 3: Docs

- [ ] T014 Update `docs/USER_GUIDE.md` §10 to document `NodeNotFoundError` and `auto_stub_missing_nodes` parameter
