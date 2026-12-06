# Spec 216 — ledger.history() Source Filter for Multi-Tenant Graphs

**Feature Branch**: `216-ledger-history-filter`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P1 — required for per-tenant history at scale in ConsumerA
**Type**: Enhancement

---

## Problem Statement

`engine.ledger.history()` already accepts `actor` and `actor_type` filters (pushed
to SQL). However, in multi-tenant deployments where node IDs are prefixed
`{tenant}|{instance}` and the `actor` field is set to e.g. `"ingest:acme-health"`,
callers who want history for a specific tenant instance must either:

1. Set `actor` exactly — fragile if multiple ingest actors write for the same tenant.
2. Fetch a large `limit=N`, then filter in Python — breaks at scale (a dense tenant
   may have thousands of revisions per hour).

The root cause is that there is no filter on `correlation_id` or `source` — the two
fields in `ledger_revisions` that ConsumerA uses to embed the tenant context
(`source = "otlp-ingest"`, `correlation_id = "acme-health|iris-acme-health"`).

**Current implementation**: `fetch_history()` in `replay.py:267–308` builds a WHERE
clause from `actor`, `actor_type`, `since_ms`, `until_ms`. The `ledger_revisions`
table also has `correlation_id`, `source`, and `message` columns that are stored but
never filterable.

---

## User Scenarios & Testing

### US-1 — Per-tenant history in a multi-tenant graph

An operator wants all ledger revisions for tenant `acme-health|iris-acme-health`.
Ingest sets `changeset.correlation_id = "acme-health|iris-acme-health"` on every
commit.

```python
page = engine.ledger.history(
    correlation_id="acme-health|iris-acme-health",
    limit=50,
)
assert all(r.correlation_id == "acme-health|iris-acme-health" for r in page.revisions)
```

**Acceptance criteria**:
1. `history(correlation_id="...")` returns only revisions with that `correlation_id`.
2. The filter is applied in SQL (`WHERE correlation_id = ?`), not in Python.
3. `limit` still applies after the filter.
4. Combining `correlation_id` with `actor_type`, `since_ms`, `until_ms` works.

### US-2 — Filter by source tag

An operator tags all automation commits with `source="auto-ingest"` and wants to
exclude them from a human-review history page.

```python
page = engine.ledger.history(source="auto-ingest", descending=True, limit=20)
```

**Acceptance criteria**:
1. `history(source="...")` filters by the `source` column.
2. `source=None` (default) returns all revisions regardless of source value.

### US-3 — Prefix filter for high-cardinality tenant IDs (stretch)

An operator wants all tenants matching prefix `acme-` without knowing the exact
`correlation_id` values in advance.

```python
page = engine.ledger.history(correlation_id_prefix="acme-")
```

This is a stretch requirement — implement only if the SQL layer can push a
`LIKE 'acme-%'` predicate efficiently (index on `correlation_id`). May be deferred.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | `GraphLedger.history()` accepts `correlation_id: Optional[str] = None`. When set, adds `WHERE correlation_id = ?` to the SQL query. |
| FR-002  | `GraphLedger.history()` accepts `source: Optional[str] = None`. When set, adds `WHERE source = ?`. |
| FR-003  | `fetch_history()` in `replay.py` is updated to accept and apply the new parameters. |
| FR-004  | `Revision` dataclass (or `RevisionInfo`) already exposes `correlation_id` and `source` — verify they are populated in `fetch_history` (they are, per `_REV_COLS`). |
| FR-005  | Unit test: mock cursor returns 2 revisions with different correlation_ids; assert filtered result contains only the matching one. |
| FR-006  | Integration test (live container): insert 3 revisions with distinct `correlation_id` values; `history(correlation_id=X)` returns exactly the X revisions. |
| FR-007  | `docs/USER_GUIDE.md` §10 History subsection documents `correlation_id` and `source` filter parameters with a multi-tenant example. |

---

## Implementation Notes

The `ledger_revisions` table has a `correlation_id VARCHAR(256)` column. The current
`fetch_history` SQL (`replay.py:296–299`) already builds a dynamic WHERE clause — add
`correlation_id` and `source` to the same pattern:

```python
if correlation_id is not None:
    where.append("correlation_id = ?")
    params.append(correlation_id)
if source is not None:
    where.append("source = ?")
    params.append(source)
```

No ObjectScript change needed — `Ledger.Commit` already persists both fields.

**Index consideration**: `Graph_KG.ledger_revisions` has `ActorIdx` and `CommittedIdx`
but no index on `correlation_id`. For large ledgers, a full table scan on
`correlation_id` is expensive. Add `CREATE INDEX idx_ledger_correlation ON
Graph_KG.ledger_revisions (correlation_id)` to `ensure_indexes()` as an optional
index (same pattern as `idx_props_val_ifind`).

---

## Success Criteria

- `history(correlation_id="acme-health|iris-acme-health")` returns only matching
  revisions in a live integration test.
- No Python-side filtering — verified by asserting `len(page.revisions) == expected`
  where `expected < limit`.
- `source` filter works identically.
- Docs updated.
