# Plan — Spec 218: post_commit_properties

## Stack
- Python: `iris_vector_graph/ledger/changeset.py`, `client.py`
- Direct SQL writes to `rdf_props` (Approach A — no new revision)
- No ObjectScript changes

## Phases
### Phase 1 — Changeset field + wire (unit tests)
- Add `post_commit_properties` field to `Changeset`
- Add `REVISION_ID_SENTINEL` constant
- Update `to_wire()` to include the field
- Unit test: sentinel substitution

### Phase 2 — commit() applies post_commit (E2E gate)
- After successful commit, apply post_commit_properties via direct SQL
- Integration test: node property equals revision_id post-commit

## E2E gate
Phase 2 requires live container. Must pass before Phase 3 (docs).
