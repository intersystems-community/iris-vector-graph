# Feature Specification: Concept-First Status

**Feature Branch**: `180-concept-first-status`
**Created**: 2026-05-30
**Status**: Done
**Related**: RUBRIC.md (Principles 3, 8); 178 (sync state)

---

## Motivation

`engine.status()` currently leads with internal global names (`^KG`, `^NKG`,
`^BM25Idx`, `^IVF`, `^PLAID`), implying a user must understand them. Per the
audit, the global names should be a power-user affordance, not the headline.

IRIS-native users may *want* to see `^KG` at a glance — so the fix is not to
hide globals entirely, but to **lead with concepts and gate the globals behind
an opt-in flag** (Principle 3). Status doubles as the readiness surface
(Principle 8) for indexes and sync state.

---

## Clarifications

### 2026-05-30 — internals=False default
`status(internals=False)` (default) reports concepts:
```
Graph:           50,000 nodes · 220,000 edges
Vector index:    ready (50,000 indexed)
Full-text index: not built
Acceleration:    in sync
```
`status(internals=True)` adds the `^KG`/`^NKG`/`^BM25Idx`/… detail lines for
IRIS-native users and debugging.

### 2026-05-30 — EngineStatus model gains structured fields
`EngineStatus` (Pydantic, in `status.py`) gains conceptual fields
(`vector_index_state`, `fulltext_index_state`, `acceleration_state`,
`pending_sync`) plus an optional `internals: dict` populated only when requested.

---

## Requirements

- **FR-180-001** `engine.status(internals: bool = False) -> EngineStatus`.
- **FR-180-002** Default rendering uses concept labels, never raw global names.
- **FR-180-003** `internals=True` includes a `globals` sub-section with `^KG`/`^NKG`/index globals.
- **FR-180-004** `EngineStatus` exposes index readiness + sync state as typed fields (Principle 8).
- **FR-180-005** `__str__`/`__rich__` of `EngineStatus` renders the concept-first table.

---

## Acceptance Criteria (rubric-gated)

- **P3**: default `str(engine.status())` contains zero `^`-prefixed names.
- **P8**: `status().vector_index_state` ∈ {ready, empty, building, absent} for each index family.
- `status(internals=True)` still surfaces the globals for IRIS users (strength preserved).
- e2e (live `ivg-iris`): status before/after building an index reflects state transition; internals flag toggles global visibility.
