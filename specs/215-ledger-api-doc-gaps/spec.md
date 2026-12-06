# Spec 215 — Ledger API Documentation Gaps: DiffEntry Shape + Fingerprint Scope

**Feature Branch**: `215-ledger-api-doc-gaps`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P1 — blocks callers who need diff data or reliable idempotency replay
**Type**: Doc fix + minor API enhancement

---

## Problem Statement

Two undiscovered behaviors in the Ledger API cause caller confusion and incorrect
idempotency logic in production:

### Gap A — DiffEntry.entity_id for relationships is an opaque stmt_id

`ledger.diff(from_id, to_id)` returns `DiffEntry` objects. For relationship entries
(`entity_kind == "rel"`), `entity_id` is a numeric statement-identity string
(`^IVG.Ledger("stmt", N)`) — not the human-readable `(s, p, o)` tuple. The actual
subject, predicate, and object are encoded in `DiffEntry.after` as a JSON string
`{"s": "...", "p": "...", "o": "...", "graph": "..."}`. This is invisible from the
class signature and undocumented.

**Current code** (`replay.py:317–336`): `DiffEntry` has no `rel_info` field; callers
must parse `after` / `before` JSON and know the embedded shape by inspection.

**Impact**: Callers cannot display or filter diff entries for relationships without
reverse-engineering the format. ConsumerA's `InteropRCA.Diagnose` hit this when
building a change timeline.

### Gap B — Changeset fingerprint includes {actor, actor_type, ops} only, but docs say nothing

`Changeset.fingerprint()` (`changeset.py:301–307`) hashes only:

```python
{"actor": self.actor, "actor_type": self.actor_type, "ops": [...]}
```

`expected_head` and `idempotency_key` are **excluded**. This is the correct design
(a retry with a different head is the same logical operation). But it is not
documented anywhere. Callers who read the idempotency docs assume that changing
`expected_head` changes the fingerprint and prevents replay; it does not.

**Impact**: Callers who set `expected_head` believing it scopes the idempotency check
get surprising `replayed=True` results when retrying against a different head.

---

## User Scenarios & Testing

### US-1 — Reading a relationship diff entry

A developer calls `engine.ledger.diff(rev_a, rev_b)` and iterates the result. For
relationship entries, they want to display `A -[CALLS]-> B was added`.

**Acceptance criteria**:
1. `DiffEntry` has a `rel_info` property (or field) that returns
   `{"s": "...", "p": "...", "o": "...", "graph": "..."}` when
   `entity_kind == "rel"`, else `None`.
2. The `rel_info` values are the raw node IDs — no additional lookup required.
3. `DiffEntry.to_wire()` includes `rel_info` as a nullable dict.
4. Existing wire format is unchanged (no breaking change to `entity_id` or `after`).

### US-2 — Understanding which fields are hashed

A developer reads `Changeset.fingerprint()` docs or docstring and knows:
1. The exact fields included in the hash: `actor`, `actor_type`, `ops`.
2. Fields explicitly excluded: `expected_head`, `idempotency_key`, `message`,
   `correlation_id`, `committed_at`.
3. Implication: two changesets with the same actor+ops but different `expected_head`
   values produce the **same** fingerprint and the second will return `replayed=True`.

**Acceptance criteria**:
1. `Changeset.fingerprint()` has a docstring that names the included fields.
2. `docs/USER_GUIDE.md` §10 (Revision Ledger) has a "Idempotency" subsection that
   states the fingerprint scope and gives an example.
3. `CommitResult` docstring notes that `replayed=True` can occur even with a
   different `expected_head` if actor+ops match.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | `DiffEntry` exposes a `rel_info: Optional[dict]` property returning `{"s", "p", "o", "graph"}` parsed from `after` when `entity_kind == "rel"` and `after` is not None; returns None otherwise. |
| FR-002  | `DiffEntry.rel_info` is read-only (property, not stored field) — no wire format change. `to_wire()` is NOT modified; `rel_info` is a Python-only convenience property derived from the existing `after`/`before` fields. |
| FR-004  | `Changeset.fingerprint()` docstring states: "Hashed fields: actor, actor_type, ops. Excluded: expected_head, idempotency_key, message, correlation_id." |
| FR-005  | `docs/USER_GUIDE.md` §10 Idempotency subsection documents the fingerprint scope and the replay behavior with differing `expected_head`. |
| FR-006  | A unit test asserts `cs1.fingerprint() == cs2.fingerprint()` when cs1 and cs2 differ only in `expected_head`. |
| FR-007  | A unit test asserts `DiffEntry(entity_kind="rel", ...).rel_info` returns the correct dict after parsing `after`. |

---

## Implementation Notes

**FR-001 implementation** (`iris_vector_graph/ledger/replay.py`):

```python
@property
def rel_info(self) -> Optional[dict]:
    if self.entity_kind != "rel":
        return None
    src = self.after if self.after is not None else self.before
    if src is None:
        return None
    try:
        return json.loads(src)
    except Exception:
        return None
```

`after` for a `create_rel` record is the `TupleJson` string `{"s":...,"p":...,"o":...,"graph":...}` written by `LedgerApply.Rec`. For a `delete_rel`, `before` carries the same shape.

**FR-005 placement**: add to `docs/USER_GUIDE.md` §10 after the existing "Commit" subsection.

---

## Success Criteria

- `DiffEntry.rel_info` works correctly in unit tests with no container required.
- `docs/USER_GUIDE.md` §10 Idempotency subsection is present and accurate.
- No wire format change — existing consumers unaffected.
- Both unit tests (FR-006, FR-007) pass.
