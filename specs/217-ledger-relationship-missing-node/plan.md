# Plan — Spec 217: create_relationship Missing Node Error

## Stack
- Python: `iris_vector_graph/ledger/errors.py`, `client.py`, `changeset.py`
- No ObjectScript changes (LedgerApply already returns "node_not_found: 'X'")

## Phases
### Phase 1 — NodeNotFoundError + detection (unit tests)
- Add `NodeNotFoundError` to `errors.py`
- Parse `node_not_found: 'X'` in `commit()` → raise typed exception
- Unit test: mock outcome raises correct exception

### Phase 2 — auto_stub_missing_nodes (E2E gate)
- Add `auto_stub_missing_nodes` to `Changeset`
- Inject `upsert_node` stubs in `create_relationship()`
- Integration test: stub + relationship visible post-commit

## E2E gate
Phase 2 integration test gates Phase 3 (docs). Requires ledger enabled on container.
