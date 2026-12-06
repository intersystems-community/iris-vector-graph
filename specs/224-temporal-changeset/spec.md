# Feature Specification: Temporal Ops in Changeset

**Feature Branch**: `224-temporal-changeset`
**Created**: 2026-09-11
**Status**: Draft
**Depends on**: Spec 223 (graph-scoped temporal storage)

---

## Overview

A graph operator needs to write structural mutations (adding nodes, relationships) and
temporal observations (metric samples, event edges) as a single, indivisible operation
with one revision identifier. Currently, structural and temporal writes are entirely
separate — there is no way to commit them atomically or reconstruct the combined state
at a past revision. This feature closes that gap by adding temporal edge operations to
the Changeset, making them first-class participants in the ledger's revision history.

---

## User Scenarios & Testing

### User Story 1 — Atomic commit of structural and temporal data (P1)

A data engineer ingests an OTLP batch: new service nodes are added and metric edges
are recorded in the same logical operation. The entire batch should either succeed or
fail together — no partial states. It should appear as one named revision in the
ledger history.

**Why this priority**: The platform's core promise is "versioned transactional graph
database." Without this, structural and temporal data can diverge — a structural write
succeeds while a temporal write fails (or vice versa), leaving the graph in an
inconsistent state with no way to detect or reconstruct the problem.

**Independent Test**: Run against a live container with ledger enabled. Create a
Changeset with one `create_node` op and one `create_temporal_edge` op. Commit it.
Assert that both the node and the temporal edge exist, and that they share exactly one
revision_id in the ledger history.

**Acceptance Scenarios**:

1. **Given** a Changeset with both a `create_node` and a `create_temporal_edge` op,
   **when** the Changeset is committed, **then** both ops succeed or both fail — no
   partial application.
2. **Given** a committed Changeset containing temporal and structural ops, **when**
   `ledger.history()` is queried, **then** exactly one revision appears for the entire
   Changeset.
3. **Given** a committed revision containing a temporal edge, **when**
   `get_edges_in_window` is called for the same graph and time range, **then** the
   temporal edge is returned.
4. **Given** the same revision, **when** `ledger.diff(prev_rev, this_rev)` is called,
   **then** the diff includes entries for both the structural node creation and the
   temporal edge creation.

---

### User Story 2 — Idempotent temporal op replay (P1)

The same OTLP batch may be re-processed due to a timeout or retry. Re-committing a
Changeset with the same `idempotency_key` must not duplicate temporal edges.

**Why this priority**: Observability pipelines are at-least-once by design. Idempotent
replay is the primary mechanism for handling retries safely.

**Independent Test**: Commit a Changeset with `idempotency_key="batch-001"` containing
a temporal edge. Commit the same Changeset again. Assert `replayed=True` on the second
result. Assert only one temporal edge exists at that timestamp.

**Acceptance Scenarios**:

1. **Given** a Changeset with `idempotency_key="batch-001"` and a temporal edge,
   **when** committed twice, **then** the second commit returns `replayed=True` and
   no duplicate temporal edge is written.
2. **Given** a temporal op with `mode="update"` (the default), **when** the same
   coordinates are written twice in separate revisions, **then** the second write
   updates the weight — it does not create a second entry.

---

### User Story 3 — Temporal ops in the diff and reconstruction record (P1)

A developer needs to understand what changed between two revisions, including metric
edge changes, to debug an observability anomaly.

**Why this priority**: Without temporal ops in the revision record, the ledger's diff
and reconstruct capabilities are incomplete — structural history is correct but temporal
history is invisible.

**Independent Test**: Commit a Changeset with a temporal edge. Call `ledger.diff`
across that revision. Assert at least one diff entry with `entity_kind="temporal_edge"`.

**Acceptance Scenarios**:

1. **Given** a revision containing a temporal edge creation, **when** `ledger.diff` is
   called spanning that revision, **then** the result includes a diff entry for the
   temporal edge.
2. **Given** a committed revision, **when** `ledger.reconstruct` is called at that
   revision, **then** the reconstruction includes the temporal edge state.

---

## Functional Requirements

| ID     | Requirement                                                                                                                                                    |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FR-001 | `Changeset` exposes a `create_temporal_edge(source, predicate, target, timestamp, weight, graph, attrs, mode)` method that adds a temporal op to the changeset. |
| FR-002 | The temporal op wire format uses a nested `tuple` field for `(source, predicate, target, graph)` — structurally identical to `create_rel`.                    |
| FR-003 | The default `mode` for temporal ops is `"update"` (idempotent last-write-wins).                                                                              |
| FR-004 | `engine.ledger.commit(cs)` applies temporal ops atomically alongside structural ops in a single transaction. If any op fails, the entire Changeset is rolled back. |
| FR-005 | Temporal ops inside a Changeset call `TemporalIndex.InsertEdge` through the established seam — they do not write temporal globals directly.                   |
| FR-006 | Temporal ops appear in the revision diff output with a distinct `entity_kind`.                                                                               |
| FR-007 | Temporal ops appear in the revision reconstruction record.                                                                                                   |
| FR-008 | The `engine.ledger.commit()` interface is unchanged — no new parameters, no new return fields (beyond what the revision record already provides).            |
| FR-009 | The `CommitResult` shape is unchanged.                                                                                                                       |
| FR-010 | Idempotent replay works for Changesets containing temporal ops: the same `idempotency_key` does not create duplicate temporal edges.                         |

---

## Non-Functional Requirements

| Attribute   | Target                                                                                                           |
| ----------- | ---------------------------------------------------------------------------------------------------------------- |
| Atomicity   | A Changeset with N structural ops and M temporal ops commits as exactly one transaction — all or nothing.       |
| Correctness | Spec-223 must be deployed before spec-224. `TemporalIndex.InsertEdge` must accept `graphId` as first parameter. |
| Compat      | Existing Changesets with no temporal ops are unaffected. No caller needs to change.                             |

---

## Key Entities

**Temporal Op**: A `create_temporal_edge` operation within a Changeset. Carries
source, predicate, target, timestamp, weight, graph, optional attrs, and mode. Applied
inside the ledger's transaction.

**Op Dispatcher**: The ObjectScript `LedgerApply` module that dispatches each op type
to its handler. Gains a new `OpCreateTemporalEdge` handler.

---

## Assumptions

1. Spec-223 is deployed. `TemporalIndex.InsertEdge` accepts `graphId As %String = ""`
   as first parameter.
2. The temporal op's `graph` field uses the same normalization as spec-223 (empty → key
   `0`).
3. `LedgerApply.OpCreateTemporalEdge` calls `TemporalIndex.InsertEdge` — never writes
   temporal globals directly (ADR-0002 compliance).
4. The `entity_kind` value for temporal op diff entries is `"temporal_edge"`.

---

## Success Criteria

1. A Changeset containing both `create_node` and `create_temporal_edge` commits as one
   revision, and both the node and the temporal edge are present and accessible after commit.
2. Re-committing the same Changeset with the same `idempotency_key` returns
   `replayed=True` and creates no duplicate temporal edges.
3. `ledger.diff` spanning a revision with temporal ops includes diff entries with
   `entity_kind="temporal_edge"`.
4. All existing Changeset tests pass without modification.

---

## Out of Scope

- `engine.graph_scope` authenticated execution context — spec-225 (planned)
- Cross-graph temporal queries
- Bulk temporal ops (batch insert as a single Changeset op) — future spec
