# Tasks — Spec 216: ledger.history() Source Filter

## Phase 1: Unit tests + implementation (US1, US2)

**Phase gate**: `pytest tests/unit/test_216_ledger_history_filter.py -v` — all unit tests pass.

- [ ] T001 [US1] Write unit test `test_history_correlation_id_filter_adds_where_clause` — mock cursor; `history(correlation_id="acme-health|iris-acme-health")` → SQL contains "correlation_id = ?" and param list includes "acme-health|iris-acme-health" — must FAIL before T005
- [ ] T002 [US2] Write unit test `test_history_source_filter_adds_where_clause` — `history(source="auto-ingest")` → SQL contains "source = ?" — must FAIL before T005
- [ ] T003 [US1] Write unit test `test_history_combined_filters` — `history(correlation_id="X", actor_type="ingest", limit=5)` → SQL WHERE has both correlation_id AND actor_type conditions — must FAIL before T005
- [ ] T004 [US1] Write unit test `test_history_no_filter_no_extra_where` — `history()` → SQL does NOT contain "correlation_id" — must FAIL if T005 adds unconditional filter
- [ ] T005 [P] [US1] Update `fetch_history()` in `iris_vector_graph/ledger/replay.py` to accept `correlation_id: Optional[str] = None` and `source: Optional[str] = None`; add to WHERE clause builder
- [ ] T006 [P] [US1] Update `GraphLedger.history()` in `iris_vector_graph/ledger/client.py` to accept and forward `correlation_id` and `source` kwargs
- [ ] T007 [US1] Run: `pytest tests/unit/test_216_ledger_history_filter.py -v` — T001-T004 pass ✅ Phase 1 gate

## Phase 2: E2E integration test (US1 — live container gate)

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_216_ledger_history_filter_e2e.py -v` — all pass before Phase 3.

- [ ] T008 [P] [US1] Write E2E test `test_correlation_id_filter_returns_only_matching_revisions` in `tests/integration/test_216_ledger_history_filter_e2e.py`: enable ledger; commit 3 changesets with distinct correlation_ids; `history(correlation_id=X, limit=50)` returns exactly the X revisions — must FAIL before T005/T006
- [ ] T009 [P] [US2] Write E2E test `test_source_filter_returns_only_matching_revisions`: commit 2 with source="auto", 1 with source="manual"; `history(source="auto")` returns 2 — must FAIL before T005/T006
- [ ] T010 [US1] Run E2E gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_216_ledger_history_filter_e2e.py -v` — T008-T009 pass ✅ Phase 2 gate

## Phase 3: Index + docs (US1)

- [ ] T011 [P] Add `idx_ledger_correlation` to `ensure_indexes()` in `iris_vector_graph/schema.py` as an optional index on `Graph_KG.ledger_revisions(correlation_id)`
- [ ] T012 Update `docs/USER_GUIDE.md` §10 History subsection to document `correlation_id` and `source` filter parameters with a multi-tenant example
