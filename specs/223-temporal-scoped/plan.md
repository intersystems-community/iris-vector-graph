# Implementation Plan — Spec 223: Graph-Scoped Temporal Storage

## Clarification status

No [NEEDS CLARIFICATION] markers in spec. Terminology consistent with CONTEXT.md and
ADR-0001/ADR-0002. Spec is ready for implementation.

## Tech stack

- **ObjectScript**: `iris_src/src/Graph/KG/TemporalIndex.cls` (primary),
  `iris_src/src/Graph/KG/TemporalIndexMS.cls` (minor fix),
  `iris_src/src/Graph/KG/BenchSeeder.cls` (delete)
- **Python store**: `iris_vector_graph/store_protocol.py`,
  `iris_vector_graph/stores/iris_sql_store.py`
- **Python engine**: `iris_vector_graph/_engine/temporal.py`
- **Tests**: `tests/integration/test_223_temporal_graph_scope.py` (E2E, live container),
  `tests/unit/test_223_temporal_graph_scope_unit.py` (Python layer, no container)

## Research findings (from source audit)

Current `InsertEdge` signature: 9 params, no graphId. Current global patterns:
- `^KG("tout", timestamp, source, predicate, target)` — flat
- `^KG("tin", timestamp, target, predicate, source)` — flat
- `^KG("bucket", bucket, source)` — flat
- `^KG("tagg", bucket, source, predicate, metric)` — flat
- `^KG("edgeprop", timestamp, source, predicate, target, key)` — flat

`QueryWindow` iterates `$Order(^KG("tout", ts))` — no graph filter.

Current `write_temporal_edge` (store_protocol.py:32, iris_sql_store.py:996):
no `graph` parameter; calls `InsertEdge` with 9 positional args.

## Architecture decisions (from grilling)

- Single layout — graphId always first subscript; no layout flag.
- Normalization: `$Select(graphId="": 0, 1: $ZStrip(graphId,"*C"))` — integer 0 for default.
- `graphId As %String = ""` as first parameter on all 10 methods (backward compat: default="" → 0).
- QueryWindow: graphId required (defaults to 0); iterates `^KG("tout", graphKey, ts, ...)`.
- MigrateToGraphScoped: rewrites flat entries to `(0, ts, ...)` atomically.
- All 10 methods + migration in one commit.
- BenchSeeder.cls deleted. TemporalIndexMS.GetBucketCount gains graphId param.
- `graph: Optional[str] = None` added to write_temporal_edge in protocol and store.

## Phases

### Phase 1 — ObjectScript (E2E gate)

Update all 10 TemporalIndex methods and add MigrateToGraphScoped. Delete BenchSeeder.
Fix TemporalIndexMS. Deploy and compile via enterprise-container.sh.

**E2E gate (must pass before Phase 2)**: Two-graph isolation test. Insert identical
(source, predicate, target, timestamp) into graphs "acme" and "metro". Each QueryWindow
returns only its own edge. PurgeRawBefore on "acme" leaves "metro" untouched.
Velocity, burst, aggregate counts are separated.

### Phase 2 — Python layer (E2E gate)

Add `graph: Optional[str] = None` to `write_temporal_edge` in store_protocol.py and
iris_sql_store.py. Wire `graph` from `create_edge_temporal` through `write_temporal_edge`
to `InsertEdge(graphId, ...)` as first arg. Unit tests mock the store.

**E2E gate (must pass before Phase 3)**: Python `create_edge_temporal("s","CALLS","t",
ts=1000, graph="acme")` writes to `^KG("tout", "acme", 1000, ...)`.
`get_edges_in_window("s","CALLS",0,9999, graph="acme")` returns it.
`get_edges_in_window(..., graph="metro")` returns empty.

### Phase 3 — Docs

Update `docs/USER_GUIDE.md` §Temporal Graph to document the `graph` parameter on
temporal write and query methods, and the graph isolation guarantee.

## Constraints

- The migration utility must be idempotent (safe to run twice).
- All existing temporal tests must pass without modification (backward compat).
- `write_temporal_edge` gains `graph` parameter with default `None` (→ `""` → key 0).
  No caller needs to change.
