# Plan — Spec 215: Ledger API Doc Gaps

## Stack
- Python only — `iris_vector_graph/ledger/replay.py`, `changeset.py`, `docs/USER_GUIDE.md`
- No IRIS/ObjectScript changes
- No schema changes

## Phases
### Phase 1 — DiffEntry.rel_info property
- Add `rel_info` property to `DiffEntry` in `replay.py`
- Unit tests only (no container)

### Phase 2 — Fingerprint docstring + docs
- Add docstring to `Changeset.fingerprint()`
- Add `CommitResult` docstring note
- Add Idempotency subsection to USER_GUIDE §10

## E2E gate
None required — all tests are unit-level (pure Python, no IRIS).

## Constraints
- `DiffEntry` is `@dataclass(frozen=True)` — property only, no new fields
- `to_wire()` unchanged (clarification: FR-003 removed)
