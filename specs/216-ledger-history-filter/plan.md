# Plan — Spec 216: ledger.history() Source Filter

## Stack
- Python: `iris_vector_graph/ledger/replay.py`, `client.py`
- No ObjectScript changes (columns already in ledger_revisions)
- Schema: add optional index `idx_ledger_correlation` via `ensure_indexes()`

## Phases
### Phase 1 — Unit tests (mock cursor)
- Update `fetch_history()` signature and WHERE clause builder
- Unit test with mock

### Phase 2 — Integration E2E gate (live container)
- `history(correlation_id=X)` returns only matching revisions
- `history(source=Y)` works similarly
- Index creation tested

## E2E gate
Phase 2 requires `ivg-iris-enterprise` running. Must pass before Phase 3 (docs).

### Phase 3 — Docs
- USER_GUIDE §10 History subsection update
