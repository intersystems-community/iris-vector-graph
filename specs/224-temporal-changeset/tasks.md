# Tasks — Spec 224: Temporal Ops in Changeset

**Prerequisite**: Spec-223 fully deployed (`TemporalIndex.InsertEdge` accepts `pGraphId` as first param).

---

## Phase 1: Python Changeset

**Phase gate**: `pytest tests/unit/test_224_temporal_changeset_unit.py -v` — all pass before Phase 2.

### Phase 1 unit tests (write BEFORE implementation)

- [ ] T001 [US1] Write unit test `test_create_temporal_edge_adds_op_to_changeset` in `tests/unit/test_224_temporal_changeset_unit.py`: call `cs.create_temporal_edge("svc-a","CALLS","svc-b",ts=1000,weight=0.5)`; assert `len(cs.ops)==1`; assert `cs.ops[0]["op"]=="create_temporal_edge"` — must FAIL before T010
- [ ] T002 [US1] Write unit test `test_create_temporal_edge_op_dict_shape`: assert op has `"tuple"` with `{"s","p","o","graph"}`; `"ts"` is int; `"weight"` is float; `"mode"` is str — must FAIL before T010
- [ ] T003 [US1] Write unit test `test_create_temporal_edge_default_mode_is_update`: no mode arg → `cs.ops[0]["mode"] == "update"` — must FAIL before T010
- [ ] T004 [US1] Write unit test `test_create_temporal_edge_graph_none_stored_as_none`: graph=None → `cs.ops[0]["tuple"]["graph"] is None` — must FAIL before T010
- [ ] T005 [US2] Write unit test `test_changeset_with_temporal_and_structural_ops`: add create_node + create_temporal_edge; assert len(cs.ops)==2; ops in order — must FAIL before T010
- [ ] T006 [US1] Write unit test `test_create_temporal_edge_wire_format_serializes`: `cs.to_wire()` contains the temporal op dict; JSON-serializable — must FAIL before T010

### Phase 1 implementation

- [ ] T010 [P] [US1] Add `create_temporal_edge(self, source: str, predicate: str, target: str, timestamp: int, weight: float = 1.0, graph: Optional[str] = None, attrs: Optional[dict] = None, mode: str = "update") -> OpRef` to `Changeset` in `iris_vector_graph/ledger/changeset.py`: build op dict `{"op": "create_temporal_edge", "tuple": {"s": source, "p": predicate, "o": target, "graph": graph}, "ts": int(timestamp), "weight": float(weight), "attrs": attrs, "mode": mode}`; call `self._add(op)`; return `OpRef(idx)`
- [ ] T011 **Phase 1 gate**: `pytest tests/unit/test_224_temporal_changeset_unit.py -v` — T001-T006 pass ✅

---

## Phase 2: ObjectScript LedgerApply + E2E

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_224_temporal_changeset_e2e.py -v` — all pass before Phase 3.

### Phase 2 E2E tests (write BEFORE ObjectScript implementation)

- [ ] T020 [P] [US1] Write E2E test `test_atomic_structural_and_temporal_commit` in `tests/integration/test_224_temporal_changeset_e2e.py`: enable ledger; Changeset with create_node("svc-a") + create_temporal_edge("svc-a","CALLS","svc-b",ts=1000,w=0.5); commit; assert node exists AND temporal edge visible in get_edges_in_window; assert exactly one revision in history — must FAIL before T030
- [ ] T021 [P] [US1] Write E2E test `test_temporal_op_in_diff`: commit Changeset with temporal edge; diff prev_rev→this_rev; assert at least one entry with entity_kind=="temporal_edge" — must FAIL before T030
- [ ] T022 [P] [US2] Write E2E test `test_idempotent_temporal_replay`: commit same Changeset (idempotency_key="batch-001") with temporal edge twice; assert second commit replayed=True; assert one temporal edge only — must FAIL before T030
- [ ] T023 [P] [US1] Write E2E test `test_rollback_on_partial_failure`: Changeset with valid create_node + invalid temporal edge (impossible coords); full commit fails; assert neither node nor temporal edge written — must FAIL before T030

### Phase 2 ObjectScript implementation

- [ ] T030 [US1] Add `OpCreateTemporalEdge` classmethod to `iris_src/src/Graph/KG/LedgerApply.cls`: unpack `pOp` to get tuple (s,p,o,graph), ts, weight, attrsJSON, mode; derive graphId via `$Select(graph="":0, 1:$ZStrip(graph,"*C"))`; call `##class(Graph.KG.TemporalIndex).InsertEdge(graphId, ts, s, p, o, weight, attrsJSON, 0, mode)`; write a record via `..Rec(.pRecords, "create_temporal_edge", "temporal_edge", ...)` for diff/reconstruct
- [ ] T031 [US1] Add dispatch entry to `LedgerApply.cls` Apply method after existing ElseIf chain (line ~37): `ElseIf tKind = "create_temporal_edge" { Set tReason = ..OpCreateTemporalEdge(tOp, .tCtx, .pRecords) }`
- [ ] T032 Deploy and compile: `scripts/enterprise-container.sh deploy && scripts/enterprise-container.sh tcp-deploy`
- [ ] T033 **Phase 2 E2E gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_224_temporal_changeset_e2e.py -v` — T020-T023 pass ✅

---

## Phase 3: Docs

- [ ] T040 [P] Update `docs/USER_GUIDE.md` §Revision Ledger: add "Temporal ops in Changeset" subsection with code example showing create_node + create_temporal_edge in one commit; note spec-223 prerequisite; document that temporal ops appear in diff output
- [ ] T041 Run full regression: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/ -q --tb=no -p no:warnings 2>&1 | tail -3` — 0 new failures ✅
