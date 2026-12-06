# Implementation Plan: Smooth Multi-Million-Edge Bulk Loading

**Branch**: `184-smooth-bulk-load` | **Spec**: [spec.md](spec.md)

## Technical Context

**Language**: Python 3.11 (engine) + existing ObjectScript `EdgeScan` (reused, not modified)
**Surfaces touched**: `iris_vector_graph/engine.py` (new context manager + reconnect-in-bulk), `scripts/load_drkg.py` (use it), docs
**No new deps**, no schema changes, no new globals.
**Container**: `ivg-iris` via `scripts/test-container.sh`

## Root-cause recap (from the code map)

| Cost | Where | Fix |
|---|---|---|
| 11 `CREATE INDEX` (O(table-size)) **per call** | `bulk_create_edges` → `GraphSchema.rebuild_indexes` per call | disable once / rebuild once via session |
| `sync()` (BuildKG+BuildNKG) **per call** | `bulk_create_edges(auto_sync=True)` default | `auto_sync=False` in-session, one sync at exit |
| No reconnect in bulk loop | `bulk_*` never call `_reconnect_if_stale()` | retry+reconnect wrapper around each batch |
| Loader used the slow method | `scripts/load_drkg.py` used `bulk_create_edges` | switch to session + `bulk_ingest_edges` |

`bulk_ingest_edges` → `EdgeScan.BulkIngestEdgesSQL` is already churn-free; the session just brackets the one-time index disable/rebuild and sync around many `bulk_ingest_edges` calls.

## Architecture Decisions

### AD-1: `bulk_load_session()` as a `@contextmanager`
```python
@contextmanager
def bulk_load_session(self, max_retries=3, rebuild_indexes=True):
    stats = {...}
    if rebuild_indexes:
        GraphSchema.disable_indexes(self.conn.cursor())   # once
    session = _BulkLoadSession(self, stats, max_retries)
    try:
        yield session
    finally:
        if rebuild_indexes:
            t=...; GraphSchema.rebuild_indexes(cursor); self.conn.commit()
            stats["index_rebuild_seconds"]=...
        t=...; self.sync(); stats["sync_seconds"]=...     # once
        session.stats = stats
```
`_BulkLoadSession.add_edges(batch)` / `.add_nodes(batch)` call
`engine.bulk_ingest_edges(batch, auto_sync=False)` / `bulk_create_nodes` wrapped
in the retry helper. Exposes `.stats`.

### AD-2: Reconnect+retry helper (used by the session, available to bulk methods)
```python
def _with_reconnect(self, fn, *a, max_retries=3, **kw):
    delay = 0.5
    for attempt in range(max_retries + 1):
        try:
            return fn(*a, **kw)
        except Exception as e:
            if not _is_conn_drop(e) or attempt == max_retries:
                raise
            self._reconnect_if_stale()
            time.sleep(delay); delay *= 2
```
`_is_conn_drop` matches `COMMUNICATION LINK`, `EPIPE`, `Broken pipe`, `BrokenPipeError`, `OperationalError`. Reuses the existing `_reconnect_if_stale()` (engine.py:266) and `_connection_params`.

### AD-3: In-session edge path = `bulk_ingest_edges` (server-side, churn-free)
Per clarify: the session does the single index disable/rebuild; the per-batch
calls use `bulk_ingest_edges(auto_sync=False)` which hits `EdgeScan` and never
touches indexes or sync. This is the combination that removes the O(N) per-call
cost.

### AD-4: Non-breaking guidance on the slow path
`bulk_create_edges`: if `len(edges) > _LARGE_LOAD_HINT` (e.g. 250K) AND
`disable_indexes` default, emit a one-time `logger.info` pointing to
`bulk_load_session`. No behavior change.

### AD-5: Stats object, not just side effects
Session exposes `.stats` dict (FR-006) so the loader and tests can assert
throughput and report wall-time breakdown.

## Phases

1. **Setup**: `_is_conn_drop()` + `_with_reconnect()` helpers on `IRISGraphEngine`.
2. **Session**: `bulk_load_session()` context manager + `_BulkLoadSession` with
   `add_edges`/`add_nodes` + `.stats`.
3. **Wire reconnect** into `bulk_create_edges`/`bulk_create_nodes`/
   `bulk_ingest_edges` commit/execute (so even non-session callers survive EPIPE).
4. **Loader**: rewrite `scripts/load_drkg.py` to use the session; capture stats.
5. **Tests**: unit (session disables-once/rebuilds-once, retry on simulated EPIPE,
   stats shape) + e2e throughput-decay guard (SC-002) + a real DRKG timing run
   (SC-001) recorded to DRKG_SCALE.md.
6. **Docs**: README/USER_GUIDE recommended bulk path; update DRKG_SCALE.md wall
   time; FR-009.

## Constitution / IRIS rules check
- No Python post-processing of query results (this is ingestion, not query) — N/A. PASS.
- No new `Language=python` classmethods. PASS.
- Reuses server-side `EdgeScan` (pure ObjectScript). PASS.
- objectscript-guardrails: no ObjectScript changes in this spec. PASS.
- Non-breaking: existing bulk methods keep semantics (FR-008). PASS.

## Risk
- **Low**. The fast path (`EdgeScan`) and disable/rebuild primitives already
  exist and are tested. This spec *composes* them correctly + adds resilience.
  The main risk is the reconnect-retry interacting with an open transaction —
  mitigated by per-batch commit boundaries (each `bulk_ingest_edges` chunk
  TCOMMITs server-side; a retry re-runs an idempotent batch).
