# Feature Specification: IVG Temporal Engine Polish

**Feature Branch**: `207-temporal-engine-polish`
**Created**: 2026-09-01
**Status**: Draft

## Overview

Three correctness and reliability gaps in the temporal graph engine surfaced by
production ConsumerA adoption. A13 fixes a silent data-corruption hazard in
re-scrape workflows. A11/A10 fixes silent swallowing of batch-delete failures
and adds missing adjacency-deletion coverage. A8.1/A8.2 promotes millisecond
mode to a first-class supported configuration and fixes two velocity methods
that return 0 forever in ms mode.

---

## User Scenarios & Testing

### User Story 1 — InsertEdge correct re-scrape (Priority: P2) — A13

An operator re-scrapes a billing source and calls `create_edge_temporal()` for
edges that already exist with stale attribute values. Today, `upsert=False`
silently merges new attributes with old (leaves stale fields), and `upsert=True`
skips the edge entirely. Neither produces a correct re-scrape. After this fix,
the operator passes `mode="update"` and gets a full overwrite of both the
timestamp and the edge attributes, producing the correct billing count.

**Why this priority**: Correctness hazard. Re-scrape workflows permanently
understate billing counts because stale attributes are never cleared. Not urgent
while fleet billing ingest is off, but P2 because the silent data corruption
compounds with every re-scrape cycle.

**Independent Test**: Insert an edge with attrs `{"amount":10}`, then re-insert
with `mode="update"` and attrs `{"amount":20}`. Assert resolved attrs equal
`{"amount":20}` with no stale keys.

**Acceptance Scenarios**:

1. **Given** a temporal edge at `(src, pred, tgt, ts=100)` with `attrs={"amount":10}`,
   **When** `create_edge_temporal(src, pred, tgt, ts=200, mode="update", attrs={"amount":20})`
   is called, **Then** the edge timestamp is updated to 200 and attrs are `{"amount":20}`.
2. **Given** an existing edge, **When** `mode="skip"` is used, **Then** the
   existing edge is unchanged and the call returns without error.
3. **Given** an existing edge, **When** `mode="insert"` is used, **Then** the
   call raises an error or returns a failure indicator (edge already exists).
4. **Given** code using the old `upsert=True` boolean, **When** called without
   change, **Then** behaviour is identical to `mode="skip"` (backward compat).
5. **Given** code using the old `upsert=False` boolean, **When** called without
   change, **Then** behaviour is identical to `mode="insert"` (backward compat).

---

### User Story 2 — bulk_delete_nodes failure visibility (Priority: P2) — A11

An operator bulk-deletes 1000 nodes. Today, if a batch fails mid-way (SQLCODE
error, connection drop), the method returns 0 — indistinguishable from
"nothing was deleted". The operator retries the entire operation, unknowingly
re-deleting already-deleted nodes and wasting time. After this fix, the method
returns `(deleted, failed)` counts, and batches are chunked against the IRIS
statement-length limit so SQLCODE -202 never triggers.

**Why this priority**: Reliability. Silent failure masking means operators
cannot distinguish success from total failure. Combined with the undocumented
500-node ceiling (SQLCODE -202), this makes bulk cleanup operations unreliable.

**Independent Test**: Inject a SQL failure on one batch; assert the return value
distinguishes successful deletions from the failed batch.

**Acceptance Scenarios**:

1. **Given** 1000 nodes to delete with no errors, **When** `bulk_delete_nodes`
   runs, **Then** it returns `(1000, 0)` indicating all deleted, none failed.
2. **Given** a batch where the SQL layer raises an error, **When**
   `bulk_delete_nodes` runs, **Then** it returns `(deleted_so_far, failed_count)`
   rather than silently returning 0.
3. **Given** node IDs long enough to exceed the IRIS statement-length limit,
   **When** `bulk_delete_nodes` runs, **Then** it automatically chunks the batch
   to stay within limits (no SQLCODE -202).
4. **Given** an empty node list, **When** `bulk_delete_nodes` runs, **Then** it
   returns `(0, 0)`.

---

### User Story 3 — BulkDeleteAdjacency (Priority: P2) — A10

An operator deletes a batch of nodes from the graph. The SQL tables are cleaned
(via Story 2), but the in-memory `^KG("out"/"in"/"deg")` adjacency globals still
contain stale entries for those nodes, causing BFS traversals to visit deleted
nodes. After this fix, a `BulkDeleteAdjacency(nodeIdsJSON)` call removes all
adjacency entries for the given nodes and returns the count removed.

**Why this priority**: Data integrity. Stale adjacency entries cause BFS
traversals to visit deleted nodes, producing incorrect query results. The
adjacency bulk-ops class (`EdgeScan`) already has bulk ingest paths but no
deletion path — this is the missing symmetric operation.

**Independent Test**: Insert nodes/edges, build adjacency, delete nodes via
`BulkDeleteAdjacency`, assert BFS from a surviving node no longer visits deleted
nodes.

**Acceptance Scenarios**:

1. **Given** nodes with adjacency entries in `^KG("out"/"in"/"deg")`, **When**
   `BulkDeleteAdjacency(nodeIdsJSON)` is called, **Then** all `^KG("out")`,
   `^KG("in")`, and `^KG("deg")` entries for those nodes are removed and the
   method returns the count of nodes removed from adjacency.
2. **Given** a node ID not present in adjacency, **When** it is included in
   `nodeIdsJSON`, **Then** the method skips it silently (no error).
3. **Given** an empty JSON array, **When** `BulkDeleteAdjacency("[]")` is called,
   **Then** it returns 0 and performs no deletions.

---

### User Story 4 — ms-mode as first-class configuration (Priority: P3) — A8.1/A8.2

An operator running a millisecond-precision ingest currently must subclass
`TemporalIndex` and override `BUCKET_SIZE` (or write their own one-liner
`TemporalIndexMS` class). After this fix, ms mode is a documented, supported
configuration: either a `TemporalIndexMS` subclass with `BUCKET_SIZE=300000` is
promoted to the public API, or a `bucket_width` parameter is accepted on the
relevant classmethods. Additionally, `GetVelocity` and `FindBursts` currently
return 0 in ms mode because they compute "now" in seconds then compare against
ms-precision timestamps; after the fix they accept an explicit `now_ts`
parameter so callers can pass the correct epoch value.

**Why this priority**: P3 — nobody calls `GetVelocity`/`FindBursts` today (the
bugs are silent), and every ms consumer manages the subclass workaround. Low
urgency, but the cost of the workaround accumulates with every new consumer.

**Independent Test**: Call `GetVelocity` with a known `now_ts` value and assert
it returns a non-zero count for a populated ms-precision graph.

**Acceptance Scenarios**:

1. **Given** a ms-precision graph (`BUCKET_SIZE=300000`), **When**
   `GetVelocity(source, pred, now_ts=1_800_000_000_000)` is called with an
   explicit now timestamp, **Then** it returns the correct edge count (not 0).
2. **Given** ms-precision edges, **When** `FindBursts(source, pred, now_ts=...)`
   is called, **Then** it returns the correct burst windows (not empty).
3. **Given** a caller using `TemporalIndexMS` (the subclass), **When** they
   upgrade, **Then** their code continues to work without modification.
4. **Given** a new ms consumer, **When** they call the promoted API without
   subclassing, **Then** they get correct ms-mode behaviour.

---

### Edge Cases

- `mode="update"` on a non-existent edge: behaves identically to `mode="insert"`
  (insert new edge, no error).
- `bulk_delete_nodes` with node IDs containing special characters (quotes,
  spaces): must not cause SQL injection or statement parsing errors.
- `BulkDeleteAdjacency` with a JSON payload exceeding the IRIS string limit:
  must either chunk internally or raise a clear error (not silent corruption).
- `GetVelocity`/`FindBursts` with `now_ts=0` (default): existing second-mode
  callers must not see a regression; the method falls back to `$ZH` when
  `now_ts` is 0 or omitted.
- `TemporalIndexMS` backward compat: any existing subclass inheriting from
  `TemporalIndex` with `BUCKET_SIZE=300000` must continue to compile and
  function after the promotion.

---

## Requirements

### Functional Requirements

**FR-001 (A13)** — `InsertEdge` must accept a `mode` parameter with values
`"insert"`, `"skip"`, `"update"`. `"update"` overwrites both the timestamp entry
and the edge attributes. `"insert"` fails if the edge already exists. `"skip"`
no-ops if the edge already exists. The boolean `upsert` parameter must continue
to work: `upsert=False` → `mode="insert"`, `upsert=True` → `mode="skip"`.

**FR-002 (A13)** — `create_edge_temporal()` on the Python engine must expose the
same `mode` parameter and pass it through to `InsertEdge`.

**FR-003 (A11)** — `bulk_delete_nodes` must return `(deleted: int, failed: int)`
rather than a single integer, and must not swallow per-batch SQL exceptions
without counting them in `failed`.

**FR-004 (A11)** — `bulk_delete_nodes` must compute batch sizes dynamically
against the IRIS statement-length limit (not a fixed `batch_size` parameter) so
that SQLCODE -202 is never triggered by oversized IN-list literals.

**FR-005 (A10)** — `Graph.KG.EdgeScan` must expose a `BulkDeleteAdjacency(nodeIdsJSON)`
classmethod that deletes all `^KG("out"/"in"/"deg")` entries for the given nodes
and returns the count of nodes removed from adjacency.

**FR-006 (A8.1)** — ms-mode must be accessible without subclassing, either by
promoting `TemporalIndexMS` as a documented public subclass or by adding a
`bucket_width` parameter to the relevant classmethods.

**FR-007 (A8.2)** — `GetVelocity` and `FindBursts` must accept an optional
`now_ts` parameter. When provided, it is used instead of `$ZH` for the "now"
reference point.

### Non-Functional Requirements

**NFR-001** — FR-001/FR-002 must be backward-compatible: existing `upsert`
boolean callers must not require code changes.

**NFR-002** — FR-003 changes the `bulk_delete_nodes` return type from `int` to a
`(int, int)` tuple. Callers using `if count > 0:` or `count == 0` checks must
still work (a `DeleteResult` namedtuple with `__int__` = `deleted` is acceptable
for soft compat).

**NFR-003** — FR-007 `now_ts=0` (default) must preserve existing second-mode
behaviour exactly: `$ZH` is used when `now_ts` is 0 or not provided.

---

## Success Criteria

### Measurable Outcomes

1. A re-scrape workflow using `mode="update"` produces edge attrs with zero
   stale fields remaining after the operation.
2. `bulk_delete_nodes` on 1000+ nodes completes without SQLCODE -202; the return
   value accurately reflects partial failures when a batch SQL error is injected.
3. After `BulkDeleteAdjacency`, BFS traversal from a surviving node visits zero
   previously-deleted nodes.
4. `GetVelocity` and `FindBursts` return non-zero results for a ms-precision
   graph when called with a correct `now_ts` value.
5. All existing callers of `upsert=True/False` and `bulk_delete_nodes` (treating
   return as int) continue to work without modification.
6. Full test suite (unit + E2E) passes with no regressions.

---

## Assumptions

- `InsertEdge` `mode="update"` on a non-existent edge inserts it (no pre-check
  required); this is consistent with standard upsert semantics.
- The IRIS statement-length ceiling for IN-list literals is approximately
  32 KB; batch sizing will target ~16 KB per batch to stay safely below it,
  adjusting for average node ID length.
- `TemporalIndexMS` promotion = adding `BUCKET_SIZE = 300000` as a class-level
  constant to a documented `TemporalIndexMS` subclass in the same `.cls` file.
- `now_ts=0` (integer zero) is the sentinel meaning "use $ZH" because no real
  epoch value is 0 in either seconds or ms mode.
- A10 (`BulkDeleteAdjacency`) operates on `^KG("out"/"in"/"deg")` only; it does
  not touch temporal globals (`tout`/`tin`) — those are handled by the purge API.

---

## Dependencies

- `iris_src/src/Graph/KG/TemporalIndex.cls` (A13: InsertEdge, A8.1/A8.2)
- `iris_src/src/Graph/KG/EdgeScan.cls` (A10: BulkDeleteAdjacency)
- `iris_vector_graph/_engine/temporal.py` (A13: create_edge_temporal, A8.1/A8.2)
- `iris_vector_graph/_engine/nodes_edges.py` (A11: bulk_delete_nodes)
