# Feature Specification: SDK Error Model

**Feature Branch**: `175-sdk-error-model`
**Created**: 2026-05-30
**Status**: Implemented (pending tests + sign-off)
**Related**: specs 176–181 (ergonomics arc); RUBRIC.md (acceptance gate)

---

## Motivation

A usability audit of the public `IRISGraphEngine` surface found that
prerequisite failures are communicated by **silently returning `[]`** rather
than raising. Examples:

- `bm25_search` / `ivf_search` on a non-existent or empty index → `[]`
- `bfs_vector_rerank` with no bucket index → `[]`
- `bulk_create_edges` then `MATCH` before sync → empty, no error
- vector ops with no embeddings → `[]`

This violates Rubric Principle 2: a user cannot distinguish "valid query, no
data" from "you skipped a setup step." Debugging requires reading source.

There is already an `IVGError` base in `sdk.py` for client/transport errors,
but no engine-side prerequisite errors. This spec adds a typed engine-side
hierarchy rooted at that same `IVGError`, so the whole package shares one
catchable error tree.

---

## Clarifications

### 2026-05-30 — Single error root
The new engine exceptions descend from the existing `sdk.IVGError` (not a new
parallel root) so `except IVGError` catches both transport and prerequisite
failures. Confirmed acceptable: `IVGError` was previously only raised by the
HTTP/Bolt client; widening its meaning to "any IVG error" is a superset, not a
breaking change.

### 2026-05-30 — Raise vs return-empty boundary
Rule (from rubric): **raise** when the operation is structurally impossible to
satisfy (missing index, missing embeddings, unknown node, stale sync); **return
`[]`** only when a valid, ready query legitimately matched nothing.

### 2026-05-30 — Remedy strings are part of the contract
Every `PrerequisiteError` carries a `.remedy` attribute naming the method to
call. The remedy text is part of the public contract and appears in the string
message.

---

## Requirements

- **FR-175-001** A `PrerequisiteError(IVGError)` base with a `.remedy` attribute.
- **FR-175-002** `IndexNotFoundError(name, known=…)` — index name not registered.
- **FR-175-003** `IndexNotBuiltError(name, rows=…)` — index exists but empty.
- **FR-175-004** `EmbeddingsMissingError(scope, detail)` — vector op without embeddings.
- **FR-175-005** `IndexNotSyncedError(pending=…)` — bulk writes not yet synced.
- **FR-175-006** `NodeNotFoundError(node_id)` — referenced node absent.
- **FR-175-007** All of the above descend from `sdk.IVGError`.
- **FR-175-008** All are exported from the package root (`iris_vector_graph` + `__all__`).
- **FR-175-009** Consuming specs (176–181) replace silent-`[]` prerequisite paths
  with the appropriate exception from this module.

---

## Data Model

`iris_vector_graph/errors.py`:

```
IVGError                       (existing, sdk.py)
└── PrerequisiteError          (+ .remedy)
    ├── IndexNotFoundError     (+ .name)
    ├── IndexNotBuiltError     (+ .name, .rows)
    ├── EmbeddingsMissingError (+ .scope)
    └── IndexNotSyncedError    (+ .pending)
NodeNotFoundError(IVGError)    (+ .node_id)
```

---

## Acceptance Criteria (rubric-gated)

- **Principle 2**: every exception carries an actionable remedy; verified by unit
  test asserting `.remedy` non-empty and method-name present in message.
- **Principle 3**: exception attributes (`name`, `rows`, `node_id`) expose
  actionable detail; no internal global/class names appear in messages.
- Unit test: `issubclass(X, IVGError)` for all; `from iris_vector_graph import IndexNotBuiltError` works.

---

## Status

`errors.py` implemented and exported. Verified: imports, hierarchy, remedy
messages. **Remaining**: unit test file `tests/unit/test_error_model.py`;
consuming specs wire the raises.
