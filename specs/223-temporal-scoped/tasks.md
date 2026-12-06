# Tasks — Spec 223: Graph-Scoped Temporal Storage

---

## Phase 1: ObjectScript — all 10 TemporalIndex methods + migration

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_223_temporal_graph_scope.py -v`
All Phase 1 E2E tests must pass before Phase 2 begins.

### Phase 1 tests (write BEFORE implementation)

- [ ] T001 [P] [US1] Write E2E test `test_querywindow_isolation` in `tests/integration/test_223_temporal_graph_scope.py`: insert identical (s,p,o,ts) into graph "acme" and graph "metro"; assert each QueryWindow returns only its own edge — must FAIL before T010
- [ ] T002 [P] [US2] Write E2E test `test_purge_scoped_to_graph`: insert edges in both graphs; PurgeRawBefore "acme" ts_end covers both; assert "acme" data gone, "metro" untouched — must FAIL before T010
- [ ] T003 [P] [US3] Write E2E test `test_velocity_scoped`: 100 edges in "acme" within 60s window, 0 in "metro"; GetVelocity for "acme" returns >0; for "metro" returns 0 — must FAIL before T010
- [ ] T004 [P] [US3] Write E2E test `test_aggregate_scoped`: edges in both graphs; GetAggregate count for "acme" matches only "acme" edges — must FAIL before T010
- [ ] T005 [P] [US4] Write E2E test `test_default_graph_backward_compat`: create_edge_temporal with no graph arg; get_edges_in_window with no graph arg returns it — must FAIL before T010
- [ ] T006 [P] [US5] Write E2E test `test_migration_utility`: write flat entries directly via embedded Python to ^KG("tout", ts, s, p, o); run MigrateToGraphScoped; verify get_edges_in_window for default graph returns them — must FAIL before T012
- [ ] T007 [P] [US5] Write E2E test `test_migration_idempotent`: run MigrateToGraphScoped twice; assert no duplicates, consistent count — must FAIL before T012

### Phase 1 implementation

- [ ] T010 [US1] Update `iris_src/src/Graph/KG/TemporalIndex.cls` InsertEdge: add `pGraphId As %String = ""` as first parameter; add normalization `Set tGraphKey = $Select(pGraphId="": 0, 1: $ZStrip(pGraphId,"*C"))`; rewrite all 5 temporal globals to use tGraphKey as first subscript: `^KG("tout", tGraphKey, timestamp, source, predicate, target)`, `^KG("tin", tGraphKey, ...)`, `^KG("bucket", tGraphKey, bucket, source)`, `^KG("tagg", tGraphKey, bucket, source, predicate, metric)`, `^KG("edgeprop", tGraphKey, timestamp, source, predicate, target, key)`
- [ ] T011 [US1] Update BulkInsert in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; pass to InsertEdge call
- [ ] T011b [US1] Update QueryWindow in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; normalize to tGraphKey; change outer loop to `$Order(^KG("tout", tGraphKey, ts))` — iterates only within graph
- [ ] T011c [US1] Update QueryWindowInbound in `TemporalIndex.cls`: same pattern using `^KG("tin", tGraphKey, ...)`
- [ ] T011d [US1] Update QueryWindowSources in `TemporalIndex.cls`: add graphId; scope source iteration to graph
- [ ] T011e [US2] Update PurgeRawBefore in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; scope Kill/iteration to `^KG("tout", tGraphKey, ...)`
- [ ] T011f [US2] Update PurgeBucketRange in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; scope Kill to `^KG("bucket", tGraphKey, ...)` and `^KG("tagg", tGraphKey, ...)`
- [ ] T011g [US3] Update GetVelocity in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; scope bucket iteration to graph key
- [ ] T011h [US3] Update FindBursts in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; scope burst detection to graph key
- [ ] T011i [US3] Update GetAggregate in `TemporalIndex.cls`: add `pGraphId As %String = ""` first param; scope aggregate read to `^KG("tagg", tGraphKey, ...)`
- [ ] T012 [US5] Add `MigrateToGraphScoped()` classmethod to `TemporalIndex.cls`: iterate `^KG("tout", ts, s, p, o)` (old flat pattern); for each entry write `^KG("tout", 0, ts, s, p, o)` and mirror to tin/edgeprop; Kill old keys; return count. Use TSTART/TCOMMIT in batches of 10000.
- [ ] T013 [US4] Fix `iris_src/src/Graph/KG/TemporalIndexMS.cls` GetBucketCount: add `pGraphId As %String = ""` param; read `^KG("bucket", $Select(pGraphId="":0,1:pGraphId), bucket, node)`
- [ ] T014 Delete `iris_src/src/Graph/KG/BenchSeeder.cls` — pre-spec-214 fossil, bypasses TemporalIndex seam
- [ ] T015 Deploy and compile: `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh tcp-deploy`
- [ ] T016 **Phase 1 E2E gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_223_temporal_graph_scope.py -v -k "not phase2"` — T001-T007 must pass ✅

---

## Phase 2: Python layer

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_223_temporal_graph_scope.py tests/unit/test_223_temporal_graph_scope_unit.py -v`

### Phase 2 unit tests (write BEFORE implementation)

- [ ] T020 [P] [US4] Write unit test `test_write_temporal_edge_passes_graph_to_insertedge` in `tests/unit/test_223_temporal_graph_scope_unit.py`: mock `_call_classmethod`; call `write_temporal_edge(..., graph="acme")`; assert first arg to InsertEdge is `"acme"` — must FAIL before T030
- [ ] T021 [P] [US4] Write unit test `test_write_temporal_edge_no_graph_defaults_to_empty`: call without graph; assert first arg to InsertEdge is `""` — must FAIL before T030
- [ ] T022 [P] [US4] Write unit test `test_create_edge_temporal_passes_graph_through`: mock store's write_temporal_edge; call engine.create_edge_temporal(..., graph="acme"); assert graph="acme" forwarded to store — must FAIL before T031

### Phase 2 implementation

- [ ] T030 [P] [US4] Update `iris_vector_graph/store_protocol.py` `write_temporal_edge`: add `graph: Optional[str] = None` parameter (after `mode`)
- [ ] T031 [P] [US4] Update `iris_vector_graph/stores/iris_sql_store.py` `write_temporal_edge`: add `graph: Optional[str] = None` parameter; prepend `graph or ""` as first positional arg to `_call_classmethod` InsertEdge call
- [ ] T032 [US4] Update `iris_vector_graph/_engine/temporal.py` `create_edge_temporal`: pass `graph` kwarg through to `self._store.write_temporal_edge(..., graph=graph)` (the `graph` param already exists at engine level; it was not reaching the store)
- [ ] T033 [US4] Add E2E test `test_python_graph_scoping` in `tests/integration/test_223_temporal_graph_scope.py`: Python `create_edge_temporal("s","CALLS","t", ts=1000, graph="acme")`; `get_edges_in_window("s","CALLS",0,9999, graph="acme")` returns edge; `get_edges_in_window(..., graph="metro")` returns empty — must FAIL before T031/T032
- [ ] T034 **Phase 2 E2E gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_223_temporal_graph_scope.py tests/unit/test_223_temporal_graph_scope_unit.py -v` — all pass ✅

---

## Phase 3: Docs

- [ ] T040 [P] Update `docs/USER_GUIDE.md` §Temporal Graph: document `graph` parameter on `create_edge_temporal`, `get_edges_in_window`, `purge_raw_before`, `get_edge_velocity`, `find_burst_nodes`, `get_temporal_aggregate`; document graph isolation guarantee and default graph behavior; add migration utility note
- [ ] T041 Run full regression: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/ -q --tb=no -p no:warnings 2>&1 | tail -3` — 0 new failures ✅
