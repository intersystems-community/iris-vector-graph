# Feature Specification: IVG Temporal Engine Gaps (Spec 205)

**Feature Branch**: `205-temporal-engine-gaps`
**Created**: 2026-09-01
**Status**: Draft

## Overview

Seven targeted additions and fixes to the temporal property graph engine
(`Graph.KG.TemporalIndex` ObjectScript class and the `iris_vector_graph`
Python engine layer). These close gaps discovered during ConsumerA spec 028
integration that blocked direct-global elimination and caused silent data
corruption or severe performance regressions.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Bounded-window raw purge (Priority: P1)

A caller holds a mixed-unit graph: metric edges use millisecond timestamps
(~1.8e12 range) and structural edges use second timestamps (~1.8e9 range).
Today `PurgeRawBefore(tsEnd)` with a millisecond cutoff deletes every
second-precision edge in the graph because ms values sort above all
second-precision values. The caller needs to purge only edges in a bounded
`[tsStart, tsEnd)` window.

**Why this priority**: Blocking ConsumerA spec 028 migration. The last 8
executable `^KG` statements in `iris/src/ConsumerA/` (`MetricPurge.cls:44-70`)
exist only because this call is unusable in a mixed-unit graph.

**Independent Test**: Insert one ms-range edge and one sec-range edge. Call
`PurgeRawBefore(tsEnd=2e12, tsStart=1e11)`. Verify ms edge deleted, sec edge
survives. Return value includes both deleted and skipped counts.

**Acceptance Scenarios**:

1. **Given** a graph with ms-range edges (ts=1.5e12) and sec-range edges
   (ts=1.5e9), **When** `PurgeRawBefore(tsEnd=2e12, tsStart=1e11)` is called,
   **Then** only ms-range edges are deleted; sec-range edges survive; deleted
   count reflects ms edges only; skipped count reflects sec edges below floor.
2. **Given** `PurgeRawBefore(tsEnd, tsStart=0)` (default), **When** called by
   any existing caller, **Then** behavior is byte-identical to the v2.8.0
   signature `PurgeRawBefore(tsEnd)`.
3. **Given** a bounded call where no edges fall in `[tsStart, tsEnd)`, **When**
   called, **Then** deleted=0, skipped=count of edges outside window.
4. **Given** edges exactly at `tsStart`, **When** called, **Then** edge at
   `tsStart` is included (closed lower bound: `tsStart <= ts < tsEnd`).

---

### User Story 2 — suppress-reverse-index on bulk ingest (Priority: P2)

A caller bulk-inserts METRIC_AT edges that are never queried inbound. The
per-edge `InsertEdge(..., suppressReverseIndex=1)` flag exists but `BulkInsert`
has no equivalent, forcing the caller to pay `^KG("tin")` write IOPS on a
reader-less index for every batch.

**Why this priority**: Bulk is the dominant write path; per-edge suppression
exists but the high-volume path is missing it. Net effect is doubled temporal
write IOPS for every ConsumerA metric ingest batch.

**Independent Test**: Bulk-insert 1000 METRIC_AT edges with `"sri":1` in each
item. Verify `^KG("tin")` contains zero entries for those edges. Verify
`^KG("tout")` contains all 1000.

**Acceptance Scenarios**:

1. **Given** a batch JSON where items carry `"sri":1`, **When** `BulkInsert`
   is called, **Then** `^KG("tin")` is not written for those items; all other
   globals (tout, bucket, tagg, HLL, edgeprop) are written normally.
2. **Given** a batch where some items carry `"sri":1` and others do not,
   **When** `BulkInsert` is called, **Then** suppression applies per-item.
3. **Given** a batch with no `"sri"` keys (existing callers), **When**
   `BulkInsert` is called, **Then** behavior is byte-identical to today.

---

### User Story 3 — bulk_load_session suppresses auto_sync (Priority: P1)

A caller uses `engine.bulk_load_session()` as a context manager and calls
`engine.bulk_create_edges(batch)` inside the session. Today this triggers a
full `BuildKG + BuildNKG + Build2HopStats` sync per batch, not per session-end.
A 225k-edge ingest that should take 22–35 seconds was killed after 60 minutes.

**Why this priority**: Silent regression introduced in v2.8.0 — `_sync_nkg()`
previously died on missing `Build2HopStats`, masking the per-batch sync as a
no-op. Now it runs. Anyone on this pattern hits it on upgrade.

**Independent Test**: Open a `bulk_load_session`, call `bulk_create_edges` 10
times with `auto_sync=True` (the default). Verify `BuildKG` was called exactly
once (at session exit), not 10 times.

**Acceptance Scenarios**:

1. **Given** an active `bulk_load_session`, **When** `bulk_create_edges` or
   `bulk_create_nodes` is called with `auto_sync=True` (explicit or default),
   **Then** the sync is deferred to session exit; a `DEBUG`-level log message
   is emitted per suppressed call.
2. **Given** an active `bulk_load_session`, **When** the session context exits
   normally, **Then** exactly one sync runs.
3. **Given** no active session, **When** `bulk_create_edges(auto_sync=True)` is
   called, **Then** behavior is unchanged from today.
4. **Given** an active session and explicit `auto_sync=False`, **When** called,
   **Then** no sync at all (same as today with explicit flag).

---

### User Story 4 — PurgeBefore bucket-boundary bug fix (Priority: P1)

`PurgeBefore(tsEnd)` kills `^KG("tagg", bucket)` where `bucket = ts \ BUCKET`.
When `tsEnd` falls mid-bucket, this destroys pre-aggregated data for edges
newer than `tsEnd` in the same bucket. Aggregates for live data are silently
destroyed.

**Why this priority**: Data corruption bug. Aggregate queries return wrong
results after any `PurgeBefore` call where `tsEnd` is not a bucket boundary.

**Independent Test**: Insert edges in bucket N. Set `tsEnd` to the middle of
bucket N. Call `PurgeBefore(tsEnd)`. Verify `^KG("tagg", N)` still exists and
returns correct counts.

**Acceptance Scenarios**:

1. **Given** edges in bucket N with some `ts < tsEnd` and some `ts >= tsEnd`,
   **When** `PurgeBefore(tsEnd)` is called, **Then** `^KG("tagg", N)` is not
   killed; edges with `ts < tsEnd` are removed from `^KG("tout"/"tin")`.
2. **Given** a bucket N that is entirely expired (`max_ts_in_bucket < tsEnd`),
   **When** `PurgeBefore(tsEnd)` is called, **Then** `^KG("tagg", N)` is killed.
3. **Given** A1's `PurgeRawBefore`, **When** implemented, **Then** it also
   applies the same bucket-boundary guard (no inherited bug).

---

### User Story 5 — InternLabelSet retention and type contract (Priority: P2)

Callers building on `InternLabelSet`/`ResolveLabelSet` need two guarantees
documented: (a) interned label sets outlive raw edges — `PurgeRawBefore` and
`PurgeBefore` never touch `^KG("labelset")`; (b) type fidelity — numeric and
boolean values intern as their native types, not as strings.

**Why this priority**: Load-bearing assumption for ConsumerA 13-month aggregate
retention. Silent type divergence causes hash mismatches when callers build
`%DynamicObject` differently.

**Independent Test**: Intern `{"port":1972}`. Resolve and parse. Verify
`port` is integer 1972, not string "1972". Run `PurgeRawBefore` on all edges.
Verify the label set resolves correctly after purge.

**Acceptance Scenarios**:

1. **Given** an interned label set, **When** `PurgeRawBefore` or `PurgeBefore`
   runs, **Then** `^KG("labelset")` is untouched; `ResolveLabelSet` still
   returns the canonical JSON.
2. **Given** `{"port":1972}` interned via `InternLabelSet`, **When** resolved,
   **Then** the JSON encodes `port` as a number, not a quoted string.
3. **Given** `{"ok":true}` interned, **When** resolved, **Then** the JSON
   encodes `ok` as a boolean, not `"1"` or `"true"`.
4. **Given** the same attributes in different key order, **When** interned twice,
   **Then** both calls return the same hash (canonicalization is documented).

---

### User Story 6 — All-sources predicate window queries (Priority: P3)

`GetDistinctCount(source, predicate, tsStart, tsEnd)` and `QueryWindow` require
a non-empty `source`. Counting distinct targets across all sources for a single
predicate requires N round trips (one per source). With 2539 sources for
`PRECEDED_BY`, this is 2539 calls for one aggregate number.

**Why this priority**: Ergonomics/performance gap; workaround exists
(`get_window_sources` + loop). Correct behavior already exists for
`predicate=""` on `QueryWindowSources`.

**Independent Test**: Insert edges from 10 sources with predicate `PRECEDED_BY`.
Call `GetDistinctCount(source="", predicate="PRECEDED_BY", tsStart, tsEnd)`.
Verify result equals the sum of per-source distinct counts.

**Acceptance Scenarios**:

1. **Given** edges from multiple sources, **When** `GetDistinctCount("",
   predicate, tsStart, tsEnd)` is called, **Then** returns the total distinct
   target count across all sources.
2. **Given** `source=""` on `QueryWindow`, **When** called, **Then** returns
   all edges matching the predicate and time window regardless of source.
3. **Given** non-empty `source`, **When** called, **Then** behavior is
   unchanged.

---

### User Story 7 — Document suppressReverseIndex QueryWindowInbound blind spot (Priority: P3) <!-- markdownlint-disable-line MD013 -->

Edges written with `suppressReverseIndex=1` return empty from
`QueryWindowInbound`. This is intended, but callers who mix suppressed and
non-suppressed edges get empty results with no error — a silent data gap.

**Why this priority**: Documentation only; no code change needed. Prevents a
support trap for any caller mixing suppressed and non-suppressed writes.

**Independent Test**: Write one edge with suppression and one without. Call
`QueryWindowInbound` on the target. Verify only the non-suppressed edge appears.
Verify the method docstring explicitly mentions this behavior.

**Acceptance Scenarios**:

1. **Given** `InsertEdge(..., suppressReverseIndex=1)`, **When**
   `QueryWindowInbound` is called for that target, **Then** the edge does not
   appear (intended behavior, now documented).
2. **Given** the ObjectScript class and Python wrapper docstrings, **When**
   read, **Then** both explicitly state that suppressed edges are invisible to
   inbound queries.

---

## Functional Requirements

- **FR-001**: `PurgeRawBefore` accepts `tsStart As %Integer = 0` as a second
  parameter. Loop processes only edges where `tsStart <= ts < tsEnd`.
- **FR-002**: `PurgeRawBefore` returns a two-element result encoding both
  `deleted` and `skipped` counts. Python wrapper exposes both as a named tuple
  or dict.
- **FR-003**: `tsStart=0` default produces byte-identical output to the v2.8.0
  single-argument signature for all existing callers.
- **FR-004**: `BulkInsert` reads `"sri"` key from each batch item; when `1`,
  skips `^KG("tin")` write for that item only.
- **FR-005**: `BulkInsert` with no `"sri"` keys is byte-identical to current
  behavior.
- **FR-006**: `IRISGraphEngine._in_bulk_load` flag is set to `True` on session
  entry and `False` on session exit.
- **FR-007**: `bulk_create_edges` and `bulk_create_nodes` check `_in_bulk_load`;
  when `True`, any `auto_sync=True` call is downgraded to a no-op and emits one
  `logging.debug("auto_sync suppressed inside bulk_load_session")` message.
- **FR-008**: Session exit always triggers exactly one sync if any edges/nodes
  were added during the session.
- **FR-009**: `PurgeBefore` applies `maxSafeBucket = (tsEnd \ tBucketDiv) - 1`
  guard before killing any `^KG("tagg", bucket)` entry.
- **FR-010**: `PurgeRawBefore` (A1 implementation) must also apply the
  bucket-boundary guard if it ever kills bucket aggregates (it currently does
  not — confirm no regression).
- **FR-011**: Class-level documentation on `InternLabelSet` and `PurgeRawBefore`
  states: `^KG("labelset")` is never modified by any purge method.
- **FR-012**: Class-level documentation states InternLabelSet preserves JSON
  value types: numbers intern as numbers, booleans as booleans, nulls as null.
- **FR-013**: `GetDistinctCount` treats `source=""` as all-sources, aggregating
  HLL sketches across all `(source, predicate)` pairs in the time window.
- **FR-014**: `QueryWindow` treats `source=""` as all-sources (matches existing
  behavior already present but confirm/document).
- **FR-015**: `QueryWindowInbound` ObjectScript doc comment and Python
  `get_edges_in_window(direction="in")` docstring both explicitly state that
  edges written with `suppressReverseIndex=1` will not appear.

## Non-Functional Requirements

- **NFR-001**: `PurgeRawBefore` with a 10 M-edge dataset and a 50% in-window
  fraction completes in under 60 seconds.
- **NFR-002**: `BulkInsert` throughput with all `"sri":1` items equals or
  exceeds current throughput (no regression from the conditional check).
- **NFR-003**: A 225k-edge ingest inside `bulk_load_session` completes in under
  60 seconds (regression guard for the v2.8.0 sync footgun).

## Success Criteria

- `PurgeRawBefore` with `tsStart=1e11, tsEnd=2e12` on a mixed-unit graph
  leaves all second-precision edges intact.
- Return value of `PurgeRawBefore` is parseable as `{deleted: int, skipped: int}`
  by all callers.
- `BulkInsert` with 1000 `"sri":1` items produces zero `^KG("tin")` writes.
- A 225k-edge ingest inside `bulk_load_session` completes in under 60 seconds
  without explicit `auto_sync=False`.
- `PurgeBefore(tsEnd)` with mid-bucket `tsEnd` leaves `^KG("tagg")` for the
  containing bucket intact.
- `ResolveLabelSet` for `{"port":1972}` returns JSON with `port` as a number
  after any purge operation.
- `GetDistinctCount("", "PRECEDED_BY", ts0, ts1)` returns the correct total
  without requiring per-source iteration.
- Both ObjectScript and Python docstrings for `QueryWindowInbound` /
  `get_edges_in_window(direction="in")` contain the suppression caveat.

## Key Entities

- `^KG("tout", ts, source, predicate, target)` — outbound temporal edge index
- `^KG("tin", ts, target, predicate, source)` — inbound reverse index
- `^KG("tagg", bucket, source, predicate, metric)` — pre-aggregated bucket stats
- `^KG("bucket", bucket, source)` — bucket edge counts
- `^KG("edgeprop", ts, source, predicate, target, key)` — per-edge attributes
- `^KG("labelset", hash)` — interned label set dictionary (append-only)
- `IRISGraphEngine._in_bulk_load: bool` — session flag (new)
- `PurgeRawBefore` return type: `%String` encoding `"{deleted}:{skipped}"` or
  a two-integer result; Python wrapper returns `PurgeResult(deleted, skipped)`

## Assumptions

- A1: `tsStart` is validated as non-negative; negative values treated as 0.
- A1: Return encoding uses `"{deleted}:{skipped}"` string split by Python
  wrapper into a named tuple; ObjectScript returns a single `%String`.
- A2: Per-item `"sri"` key; no method-level BulkInsert parameter needed (keeps
  signature stable).
- A3: `_in_bulk_load` is not thread-safe (single-engine, single-thread
  assumption consistent with existing engine design).
- A4: `PurgeRawBefore` does not kill `^KG("tagg")` at all (only raw edges) —
  confirm no bucket guard needed; add assertion test.
- A5: No refcounting required; label sets are permanently retained.
- A6: All-sources `GetDistinctCount` merges HLL registers across all
  `(source, predicate)` pairs in the window — approximation error is
  acceptable (same ~26% HLL error as per-source).
- A7: No code change; documentation-only update.

## Dependencies

- Spec 204 (v2.8.0) — `PurgeRawBefore`, `InternLabelSet`, `suppressReverseIndex`
  on `InsertEdge` already shipped. This spec extends those APIs.
- ConsumerA spec 028 — `MetricPurge.cls` migration to A1 is the primary
  consumer.

## Out of Scope

- Changing `PurgeBefore` return type (it returns void today; stays void).
- Refcounting or garbage-collection of `^KG("labelset")` entries.
- Thread-safe `_in_bulk_load` (multi-threaded engine not in scope).
- TSUNIT="ms" bucket-width migration (data decision, not an IVG code gap).
