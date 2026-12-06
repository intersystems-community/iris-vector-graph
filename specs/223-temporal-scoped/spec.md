# Feature Specification: Graph-Scoped Temporal Storage

**Feature Branch**: `223-temporal-scoped`
**Created**: 2026-09-11
**Status**: Draft

---

## Overview

Every temporal edge written to the graph must be isolated within its named graph.
Two tenants using the same IRIS namespace and writing metric series with identical
coordinates must never see each other's data — in window queries, analytics, purge
operations, or traversal. This feature extends the graph-scoping pattern introduced
for structural adjacency in spec-214 to cover all five temporal index globals.

---

## User Scenarios & Testing

### User Story 1 — Tenant isolation in window queries (P1)

An operator ingests metric series for two healthcare customers, Acme Health and
Metro Hospital, into the same IRIS namespace. Both customers have services with
identical names (`svc-auth`, `svc-db`) and generate edges at the same timestamps.
Querying Acme's window must return only Acme's edges.

**Why this priority**: Without this, any query that omits a graph filter silently
returns cross-tenant data. This is the foundational safety property.

**Independent Test**: Run against a live container. Insert one temporal edge for
graph `"acme"` and one for graph `"metro"` with identical (source, predicate,
target, timestamp). Query each graph's window — each must return exactly one edge,
its own.

**Acceptance Scenarios**:

1. **Given** two temporal edges at identical coordinates in graphs `"acme"` and
   `"metro"`, **when** `get_edges_in_window` is called for graph `"acme"`, **then**
   exactly one edge is returned and it belongs to `"acme"`.
2. **Given** the same setup, **when** `get_edges_in_window` is called for graph
   `"metro"`, **then** exactly one edge is returned and it belongs to `"metro"`.
3. **Given** the same setup, **when** `get_edges_in_window` is called with no graph
   specified (default graph), **then** zero edges are returned (neither `"acme"` nor
   `"metro"` is the default graph).

---

### User Story 2 — Purge scoped to one graph (P1)

An operator purges all temporal data older than a retention window for Acme Health.
Metro Hospital's data must be completely unaffected.

**Why this priority**: A purge that crosses graph boundaries is data loss for
multi-tenant deployments. It must be impossible to purge another tenant's data
by mistake.

**Independent Test**: Insert edges for both graphs. Purge graph `"acme"` with a
ts_end that covers both edges. Query both graphs — Acme's data is gone, Metro's
is present.

**Acceptance Scenarios**:

1. **Given** temporal edges in both `"acme"` and `"metro"` at timestamp T, **when**
   `purge_raw_before` is called for graph `"acme"` with ts_end > T, **then** Acme's
   edge is deleted and Metro's edge is unchanged.
2. **Given** bucket-group aggregates for both graphs, **when** Acme's data is purged,
   **then** Metro's aggregate counts are unchanged.

---

### User Story 3 — Analytics scoped per graph (P2)

An operator queries velocity and burst detection for one tenant's services without
contamination from another tenant's traffic patterns.

**Why this priority**: Analytics methods that cross graph boundaries would give
misleading spike/burst signals in a multi-tenant deployment.

**Independent Test**: Insert high-frequency edges into `"acme"` and none into
`"metro"`. Run `find_burst_nodes` for graph `"acme"` — detects the burst. Run for
graph `"metro"` — detects nothing.

**Acceptance Scenarios**:

1. **Given** 100 edges in graph `"acme"` within a 60-second window and 0 in
   `"metro"`, **when** burst detection runs for `"acme"`, **then** the source node
   is identified as a burst node.
2. **Given** the same setup, **when** burst detection runs for `"metro"`, **then**
   no burst nodes are returned.
3. **Given** edges in `"acme"` and `"metro"`, **when** `get_temporal_aggregate`
   runs for `"acme"`, **then** the count, sum, min, and max reflect only `"acme"`
   edges.

---

### User Story 4 — Single-tenant callers require no changes (P1)

Existing callers that write and query temporal edges without specifying a graph
must continue to work without modification. Their data lands in the default graph
and is retrieved from the default graph.

**Why this priority**: Backward compatibility with all existing code is mandatory.
No caller should need to change to opt in to the new layout.

**Independent Test**: Run the full existing temporal test suite on the new layout.
Zero regressions.

**Acceptance Scenarios**:

1. **Given** a call to `create_edge_temporal` with no `graph` argument, **when**
   the edge is committed, **then** it is visible via `get_edges_in_window` called
   with no graph argument.
2. **Given** all existing temporal integration tests, **when** run against the new
   layout, **then** all pass with no modifications.

---

### User Story 5 — Migration of existing flat temporal data (P2)

A deployment with temporal edges written before this feature ships must be able to
migrate its data to the graph-scoped layout without data loss. All flat entries are
assigned to the default graph.

**Why this priority**: Any production deployment that upgrades must have a migration
path. Entries with no graph context are unambiguously the default graph.

**Independent Test**: Write edges in the old flat layout directly via globals.
Run migration. Verify the edges are now readable via `get_edges_in_window` for the
default graph with correct weights and attrs.

**Acceptance Scenarios**:

1. **Given** flat temporal entries at `^KG("tout", ts, s, p, o)`, **when** the
   migration utility runs, **then** the entries are accessible at the new subscript
   path under the default graph key.
2. **Given** the migration utility has run, **when** `get_edges_in_window` is called
   for the default graph, **then** all previously flat entries are returned.
3. **Given** a deployment with no pre-existing temporal data, **when** the migration
   utility runs, **then** it completes successfully with zero entries migrated
   (not an error).

**Verified at real-release fidelity (2026-09-16)**: the Independent Test above seeds
the flat layout by hand, which tests it against what we believe v2.x wrote.
`tests/e2e/test_upgrade_migrate_globals_e2e.py` re-runs these scenarios starting from
every `^KG` node v2.16.0 and v2.20.0 actually wrote, captured from those tags' own
compiled ObjectScript. That found the migration sound and surfaced two hazards it
does not cover, both pre-214 structural rather than temporal — see spec-225 and
`docs/migration/upgrading-from-older-releases.md`.

---

## Functional Requirements

| ID     | Requirement                                                                                                                                                    |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FR-001 | Every temporal global (`tout`, `tin`, `bucket`, `tagg`, `edgeprop`) uses the graph key as its first subscript after the key name.                             |
| FR-002 | The empty-string graph identifier normalises to integer `0` before use as a subscript. Named graphs use their string value. No other normalisation is applied. |
| FR-003 | All 10 temporal index methods accept a graph identifier parameter. The default value is the empty string (resolves to `0`).                                   |
| FR-004 | Querying the default graph never returns data from named graphs. Querying a named graph never returns data from the default graph or other named graphs.       |
| FR-005 | Purge operations are scoped to the specified graph. Purging graph A cannot delete or modify graph B's temporal data.                                           |
| FR-006 | Analytics methods (velocity, burst detection, aggregate queries) are scoped to the specified graph. Cross-graph results are not possible through the normal interface. |
| FR-007 | Single-tenant callers that omit the graph parameter experience no change in behaviour. Their data is written to and read from the default graph.              |
| FR-008 | A migration utility converts existing flat temporal entries to the graph-scoped layout, assigning them to the default graph. It reports the count of migrated entries. |
| FR-009 | The temporal write path in the Python engine carries the graph identifier through from `create_edge_temporal` to the underlying temporal index write.         |
| FR-010 | The `BenchSeeder` class, which bypassed the temporal index seam by writing globals directly, is removed. All benchmark seeding uses the proper temporal index interface. |
| FR-011 | `TemporalIndexMS` (millisecond-precision subclass) continues to work correctly under the new graph-scoped layout.                                             |

---

## Non-Functional Requirements

| Attribute    | Target                                                                                                                                                    |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Performance  | Single-tenant ingest throughput at the new layout is within 5% of the pre-migration baseline.                                                             |
| Safety       | The migration utility is idempotent: running it twice on already-migrated data produces no duplicates and returns a consistent migrated count.             |
| Safety       | A cross-graph query via the normal interface is structurally impossible — the graph key is baked into the global subscript, not a filter applied in code.  |
| Correctness  | All existing temporal integration tests pass without modification after the layout change.                                                                |

---

## Key Entities

**Graph Identifier**: A string naming a graph partition. Empty string (`""`) is the
default graph. Non-empty strings name named graphs. Stored as integer `0` (default)
or the string itself (named) in the global subscript.

**Temporal Edge**: A timestamped, weighted event attached to a (source, predicate,
target) triple within a specific graph. Carries optional attribute key-value pairs.

**Temporal Index**: The set of five native globals (`tout`, `tin`, `bucket`, `tagg`,
`edgeprop`) that store temporal edges and their pre-aggregated statistics, keyed by
graph.

**Migration Utility**: A classmethod on the Temporal Index module that converts
flat (pre-spec-223) temporal entries to the graph-scoped layout. Assigns all flat
entries to the default graph.

---

## Assumptions

1. All existing callers of `create_edge_temporal` that do not pass `graph=` will
   receive `graphId=""` which normalises to default graph key `0`. No call-site
   changes are required.
2. The `rdf_edges.graph_id` SQL column (written as a mirror by `create_edge_temporal`
   since spec-214) provides the ground truth for migration: flat entries can be
   re-keyed to default graph `0` since they have no graph context.
3. Cross-graph scanning (e.g. "all temporal data across all graphs") is out of scope
   and requires a separate privileged administration API.
4. `TemporalIndexMS` (ms-precision subclass) inherits the new layout from
   `TemporalIndex` with only a minor fix to its test-helper method.

---

## Success Criteria

1. Two tenants with identical metric coordinates and timestamps coexist in the same
   namespace without any query returning the other's data.
2. Purging one tenant's data does not affect the other tenant's edge count or
   aggregate values.
3. The full temporal integration test suite passes without modification after the
   layout change.
4. The migration utility successfully converts flat temporal entries to the
   graph-scoped layout, with a count-verified round-trip test.
5. Single-tenant callers (no `graph` argument) experience zero regressions.

---

## Out of Scope

- Cross-graph scan API (admin-only, separate spec)
- Authenticated execution context (`engine.graph_scope`) — spec-224
- Temporal ops in the revision Changeset — spec-224
- Rust/Arno native adjacency graph-scoping (structural only, separate audit needed)
