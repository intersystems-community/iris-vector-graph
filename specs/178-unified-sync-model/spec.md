# Feature Specification: Unified Sync Model

**Feature Branch**: `178-unified-sync-model`
**Created**: 2026-05-30
**Status**: Done
**Related**: RUBRIC.md (Principles 3, 4); 175 (IndexNotSyncedError)

---

## Motivation

Users must currently know about two internal globals and three rebuild verbs:
`rebuild_kg()` (rebuilds `^KG`), `rebuild_nkg()` (rebuilds `^NKG`, the integer
acceleration index), the `auto_rebuild_kg=` flag, and the internal `_nkg_dirty`
flag that emits a `RuntimeWarning` (not an error) when bulk edges aren't synced.

`rebuild_nkg` puts an internal global name in a public method name (Principle 3).
The warning-not-error path lets variable-length BFS silently return incomplete
results (Principle 2). The manual remember-to-rebuild coupling fails Principle 4
(zero-config common path).

`^KG`/`^NKG` themselves are legitimate IRIS internals — fine in architecture
docs and `status(internals=True)`. What's wrong is exposing them as the verb a
Python user must call.

---

## Clarifications

### 2026-05-30 — One public verb: engine.sync()
`engine.sync()` becomes the single public "make indexes consistent with recent
writes" operation. It performs whatever `^KG` + `^NKG` (+ 2-hop stats, adj-cache
invalidation) work is needed, choosing the Rust accelerator path when available.
`rebuild_kg`/`rebuild_nkg` become private `_sync_kg`/`_sync_nkg` helpers.

### 2026-05-30 — Auto-sync by default, opt-out for batching
Bulk write methods (`bulk_create_edges`, `bulk_ingest_edges`) auto-call `sync()`
on completion by default (`auto_sync=True`). Power users batching many bulk
calls pass `auto_sync=False` and call `engine.sync()` once at the end.

### 2026-05-30 — Stale reads raise, not warn
Variable-length BFS / acceleration paths that require a synced `^NKG` raise
`IndexNotSyncedError` (175) when `_nkg_dirty` and `auto_sync` was disabled,
instead of emitting a `RuntimeWarning` and returning partial data.

---

## Requirements

- **FR-178-001** `engine.sync() -> bool` — unified, idempotent; encapsulates `^KG`+`^NKG`+stats+cache.
- **FR-178-002** `bulk_create_edges(..., auto_sync=True)` and `bulk_ingest_edges(..., auto_sync=True)`.
- **FR-178-003** `rebuild_kg`/`rebuild_nkg` removed from public surface (→ `_sync_kg`/`_sync_nkg`).
- **FR-178-004** Stale variable-length BFS raises `IndexNotSyncedError` when dirty and not auto-synced.
- **FR-178-005** `status()` reports sync state conceptually ("in sync" / "N pending"); globals only under `internals=True` (spec 180).

---

## Acceptance Criteria (rubric-gated)

- **P3**: no public method named after a global; `sync()` is conceptual.
- **P4**: `bulk_create_edges(edges)` then `MATCH` works with no manual rebuild.
- **P2**: skipping sync on the opt-out path raises a typed error with remedy, never silent partial results.
- e2e (live `ivg-iris`): bulk-load edges; MATCH sees them without manual call; with `auto_sync=False`, varlen BFS raises `IndexNotSyncedError`; after `sync()` it succeeds.
