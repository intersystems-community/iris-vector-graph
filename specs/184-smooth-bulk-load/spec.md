# Feature Specification: Smooth Multi-Million-Edge Bulk Loading

**Feature Branch**: `184-smooth-bulk-load`
**Created**: 2026-05-31
**Status**: Done
**Input**: Make loading a real biomedical KG (DRKG: 97K nodes / 5.87M edges) into IVG *smooth* — fast, non-degrading, and resilient — before v2.0.0. The DRKG scale validation (`docs/performance/DRKG_SCALE.md`) proved IVG *can* hold the data but exposed that the load path degrades from ~7.5K to ~2K edges/s and drops the connection (EPIPE) on a ~40-minute load.

## Context: the measured problem

From the DRKG scale run (findings 1 & 2 in `DRKG_SCALE.md`):

- **`bulk_create_edges(disable_indexes=True)`** — the default — calls
  `GraphSchema.disable_indexes()` then `GraphSchema.rebuild_indexes()` **on every
  call**. `rebuild_indexes()` → `ensure_indexes()` runs **11 `CREATE INDEX`
  statements, each an O(table-size) full scan**. At 1000 edges/call over 5.87M
  edges that is ~5,870 calls × 11 full-table scans — the dominant cost (~80% of
  the 40-min wall time). Throughput therefore *degrades as the table grows*.
- **No reconnect in the bulk paths.** `_reconnect_if_stale()` exists
  (`engine.py:266`) but is only called from `execute_cypher`. A 40-minute load
  holds one connection open; when IRIS drops it (`<COMMUNICATION LINK ERROR>`
  EPIPE) the whole load aborts with no retry.
- **`bulk_ingest_edges`** already avoids per-call index churn — it routes to the
  server-side `Graph.KG.EdgeScan.BulkIngestEdgesSQL` (TSTART/TCOMMIT per 1000-edge
  chunk, writes `^KG` inline, no index disable/rebuild). It is the existing fast
  path; the DRKG loader simply used the wrong method.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Load a 5.87M-edge KG without degradation (Priority: P1)

A data engineer loads DRKG (or any multi-million-edge KG) and the load completes
at roughly constant throughput, in single-digit minutes, without the per-batch
slowdown.

**Why P1**: this is the headline — "smooth loading" — and the blocker for a
credible biomed-scale story.

**Independent Test**: load 1M edges in 100K-edge increments; assert per-increment
throughput does not decay more than 2× from first to last increment (vs. the
current ~3-4× decay), and total wall time is within the budget (SC-001).

**Acceptance Scenarios**:
1. **Given** an empty graph, **When** loading 5.87M edges via the bulk-load
   session, **Then** indexes are disabled once at start and rebuilt once at end
   (not per batch), and `^KG`/`^NKG` are synced once at end.
2. **Given** a load in progress, **When** throughput is sampled per 100K edges,
   **Then** the last-increment rate is ≥ 50% of the first-increment rate
   (no superlinear degradation).

---

### User Story 2 — Survive a dropped connection mid-load (Priority: P1)

A long load whose IRIS connection drops (EPIPE / `<COMMUNICATION LINK ERROR>`)
recovers automatically and continues, rather than aborting and losing 40 minutes.

**Why P1**: finding 2 cost the DRKG run its final 375K edges. Resilience is part
of "smooth."

**Independent Test**: load with a simulated connection drop (kill/restore the
connection mid-load, or force-close it); assert the load reconnects and finishes
with the correct final edge count, or fails with a clear, resumable error.

**Acceptance Scenarios**:
1. **Given** a bulk load and a transient connection drop, **When** a batch raises
   `OperationalError` containing `COMMUNICATION LINK` / EPIPE, **Then** the loader
   reconnects via stored connection params and retries the batch (bounded
   retries with backoff).
2. **Given** retries are exhausted, **When** the loader gives up, **Then** it
   raises a clear error reporting how many edges were committed, so the caller
   can resume from there (idempotent re-load — duplicate edges are skipped).

---

### User Story 3 — One obvious, documented way to load at scale (Priority: P2)

A new user reading the docs finds a single recommended bulk-load API and uses it
correctly the first time — not the slow `bulk_create_edges` default.

**Why P2**: the DRKG loader itself used the wrong method. Discoverability matters.

**Acceptance Scenarios**:
1. **Given** the README / USER_GUIDE, **When** a user looks up "bulk load",
   **Then** the recommended path (bulk-load session) is documented with a
   multi-million-edge example and the throughput expectation.
2. **Given** `bulk_create_edges` is called with a very large `edges` list,
   **When** it would trigger many per-call rebuilds, **Then** it emits a one-time
   guidance log pointing to the session API. (Non-breaking; default behavior
   unchanged for small batches.)

---

### Edge Cases

- **Empty / tiny load** (< one batch): session API must be a no-op-safe wrapper
  (disable→load→rebuild still correct, just fast).
- **Duplicate edges across batches**: the server-side path already skips
  `SQLCODE=-119` (unique violation); re-loads must remain idempotent so a resume
  after failure does not double-count.
- **`^NKG` build at scale**: `BuildNKG` is O(edges) and took 180s on 5.5M edges
  (validated, finding 3 fixed). The session syncs once at end; the cost is
  bounded and acceptable, but must be reported in stats.
- **No `disable_indexes` available** (Community vs. enterprise index types):
  disable/rebuild must skip gracefully (already does — schema.py guards each).
- **Nodes before edges**: foreign keys (`rdf_edges.s/o_id → nodes.node_id`)
  require nodes loaded first; the session/docs must enforce or document ordering.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Provide an `engine.bulk_load_session()` context manager that
  disables `rdf_edges`/`rdf_labels`/`rdf_props` indexes **once** on entry and
  rebuilds them **once** on exit, then calls `engine.sync()` **once** on exit.
- **FR-002**: Inside a session, edge/node insertion MUST NOT disable or rebuild
  indexes per batch and MUST NOT call `sync()` per batch. Batches use the
  server-side `EdgeScan.BulkIngestEdgesSQL` (no per-call index churn) or a
  `disable_indexes=False` SQL path.
- **FR-003**: The bulk paths MUST detect `<COMMUNICATION LINK ERROR>` / EPIPE /
  `OperationalError` on commit/execute, call `_reconnect_if_stale()`, and retry
  the failed batch with bounded retries (default 3) and backoff.
- **FR-004**: On exhausted retries, the loader MUST raise a clear error that
  includes the count of successfully-committed edges/nodes, enabling resume.
- **FR-005**: Re-loading the same data MUST be idempotent (duplicate edges
  skipped via the existing unique-constraint handling) so a resume after partial
  failure does not corrupt counts.
- **FR-006**: The session MUST return / expose load stats:
  `{nodes, edges, load_seconds, index_rebuild_seconds, sync_seconds, retries}`.
- **FR-007**: `scripts/load_drkg.py` MUST use the bulk-load session API and serve
  as the reference example.
- **FR-008**: `bulk_create_edges` default behavior MUST remain unchanged for
  small batches (no breaking change); it MAY emit one-time guidance toward the
  session API when called with a large `edges` list.
- **FR-009**: Documentation (README + USER_GUIDE + DRKG_SCALE.md) MUST present the
  session API as the recommended multi-million-edge path with the validated
  throughput number.

### Key Entities

- **`BulkLoadSession`** — context manager bracketing a large load: disable-once /
  load-many / rebuild-once / sync-once, with reconnect+retry and stats.
- **`EdgeScan.BulkIngestEdgesSQL`** — existing server-side fast path (reused, not
  rewritten).
- **`GraphSchema.disable_indexes` / `rebuild_indexes`** — called once per session
  instead of once per batch.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Full DRKG load (97K nodes + 5.87M edges + `^KG` + `^NKG`) completes
  in **single-digit minutes** on `ivg-iris`, with the **8-minute figure treated as
  a target to measure against, not a guarantee**. Fixed costs are known
  (`BuildKG` 46s + `BuildNKG` 180s ≈ 3.8 min); the open variable is the
  server-side `EdgeScan` ingest rate at 5.87M edges, which Phase 5 MUST measure
  before the number is committed to docs. If the measured total exceeds 8 min,
  SC-001 is revised to the honest measured value (the relative wins — no decay,
  resilience — are guaranteed regardless).
- **SC-002**: Per-100K-edge throughput last/first ratio ≥ 0.5 (no superlinear
  decay).
- **SC-003**: A simulated mid-load connection drop is recovered automatically; the
  load finishes with the correct final edge count.
- **SC-004**: `scripts/load_drkg.py` uses the session API and reproduces SC-001.
- **SC-005**: No regression — existing `bulk_create_edges` / `bulk_ingest_edges`
  unit + e2e tests stay green; small-batch behavior unchanged.
- **SC-006**: `docs/performance/DRKG_SCALE.md` updated with the new smooth-load
  wall time, replacing the 40-min degrading number.

## Out of scope (deferred)

- `EigenvectorGlobal` `<MAXSTRING>` at 97K nodes (finding 5) — separate fix.
- Triangle/community CPU cost on dense hubs (finding 6) — needs arno or
  degree-capped variant; separate work.
- `%SQL.Import` / file-based `LOAD DATA` fast path — a possible future
  acceleration, not required to hit SC-001.

## Clarifications

### Session 2026-05-31 (auto-accepted)

- **Q: Should the session API be a new method or fold into existing bulk methods?**
  → A: A new `engine.bulk_load_session()` context manager (FR-001). Existing
  `bulk_create_edges`/`bulk_ingest_edges` keep their per-call semantics
  (non-breaking, FR-008). The session wraps them with `auto_sync=False` and
  disable-once/rebuild-once.

- **Q: What does a batch inside the session use — bulk_create_edges or
  bulk_ingest_edges?** → A: `bulk_ingest_edges` (server-side `EdgeScan`,
  no per-call index churn) is the in-session edge path. It already writes `^KG`
  inline and uses TSTART/TCOMMIT per chunk. The session adds the single
  index-rebuild + single `BuildNKG` at exit. (Avoids the `bulk_create_edges`
  index-rebuild entirely inside the session.)

- **Q: Retry policy on EPIPE?** → A: bounded retries, default 3, exponential
  backoff (0.5s, 1s, 2s), reconnect via `_reconnect_if_stale()` before each
  retry. Configurable via session kwarg `max_retries`.

- **Q: Does the session disable indexes if bulk_ingest_edges already avoids
  rebuild?** → A: Yes — disabling `rdf_edges`/`rdf_labels`/`rdf_props` indexes for
  the duration still speeds the raw INSERTs (no incremental index maintenance per
  row), then one rebuild at end. Net faster than keeping indexes live for
  multi-million-row loads. The session owns the single disable/rebuild bracket;
  in-session `bulk_ingest_edges` calls do NOT touch indexes.

- **Q: Resume semantics after exhausted retries?** → A: idempotent re-run. The
  caller re-invokes the load; duplicate edges are skipped (unique constraint /
  `SQLCODE=-119`). FR-004 reports committed count so the caller can also choose
  to skip already-loaded input. No automatic checkpoint file in v1.

- **Q: Node ordering?** → A: the session does not auto-order; docs + the
  `load_drkg.py` reference enforce nodes-before-edges (FK requirement). A future
  enhancement could auto-create missing endpoint nodes, but that is out of scope.

- **Q: Throughput-decay guard — how measured in the test?** → A: load in 100K
  increments, record wall time per increment, assert
  `last_increment_rate / first_increment_rate ≥ 0.5` (SC-002). This catches the
  O(table-size) regression class without pinning an absolute rate.
