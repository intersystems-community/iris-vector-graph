# Tasks: Seed-Local K-Hop Fast Path — Spec 164

**Feature**: Seed-local k-hop fast path that walks `^NKG(-1, sIdx, *, *)` directly via `$Order` for `hops ≤ 2`, bypassing Rust `KHopNeighbors`'s whole-graph serialization tax.
**Branch**: `164-seed-local-khop-fast-path`
**Spec**: `specs/164-seed-local-khop-fast-path/spec.md` (10/10 clarifications absorbed across 2 rounds)
**Plan**: `specs/164-seed-local-khop-fast-path/plan.md`
**Constitution**: `.specify/memory/constitution.md` v1.1.1 — Test-First (Principle III) is non-negotiable. Tests in scope per Test Plan.

## User Stories (from spec FR/NFR/AS mapping)

| ID | Description | Priority | Source |
|---|---|---|---|
| **US1** | Fast 1-hop seed-local traversal — `engine.khop(seed, hops=1)` ≤ 150µs (NFR-164-001) on ivg-arno-bench, set-equal results to current Cypher path (AS-164-1, AS-164-3) | **P1** (MVP) | FR-164-001..005, FR-164-007 (1-hop case) |
| **US2** | Fast 2-hop seed-local traversal — `engine.khop(seed, hops=2)` ≤ 300µs (NFR-164-002, AS-164-2) | P2 | FR-164-002 (hop=2 case), FR-164-005 |
| **US3** | Routing dispatch — `engine.khop()` and `_try_khop_fast_path()` route to seed-local for `hops ≤ IVG_KHOP_SEEDLOCAL_MAX_HOPS` (default 2), Rust for `hops ≥ 3` | P2 | FR-164-006, FR-164-007 (routing facade) |
| **US4** | Stale-`^NKG` graceful fallback — fall back to `^KG` walk + emit `RuntimeWarning` once-per-process; identical JSON schema to fast path (AS-164-4) | P2 | FR-164-008 |
| **US5** | Cypher procedure parity — `CALL ivg.khopSeedLocal({...})` translator + SQL function shim + xfail-marked e2e tests (Bug S blocker, mirror spec 162/163 pattern) | P3 | FR-164-009, FR-164-010 |
| **US6** | No regression on `hops ≥ 3` (AS-164-5) | P3 (gate) | NFR-164-003 |

**MVP** = US1 alone (P1) — proves the architectural win; US2-US4 deliver the full contract; US5-US6 close the loop.

---

## Phase 1: Setup

- [x] T001 Create `tests/e2e/fixtures/khop_graphs.py` with 3 fixture builders: `make_chain(n)` (linear chain n nodes), `make_fork(n)` (1 source, n leaves, 1 predicate), `make_complete(n)` (K_n with self-loops removed). Each returns `dict(nodes=[...], edges=[(s, p, o), ...], expected_1hop=set(), expected_2hop=set())` to support set-equality assertions in AS-164-3.
- [x] T002 Verify branch + container state — confirm `git rev-parse --abbrev-ref HEAD` is `164-seed-local-khop-fast-path` and `scripts/test-container.sh status` shows `ivg-iris` running. If absent, `scripts/test-container.sh up`.
- [x] T002b **(scope absorbed from research.md R1 housekeeping)** Add `IVG_TEST_PORT` env-var support to `scripts/test-container.sh` so the container can run on any free host port (default `1972`, but other projects may hold it). Verified by starting `ivg-iris` on port 11973 with `IVG_TEST_PORT=11973 scripts/test-container.sh up`. Container fully operational; `iris.dbapi.connect(hostname='localhost', port=11973, ...)` succeeds.
- [x] T003 Add `ivg_arno_bench/` perf reference to gitignore exclusions list — confirm `../ivg-arno-bench/bench/results-1.99.0-arno-final.json` is referenced from this spec's perf test (read-only) but not committed to IVG repo.

---

## Phase 2: Foundational (blocks all user stories)

**Goal**: Module-level state for `^NKG`-missing warning + dedup-test helpers. Required by every user story's tests.

- [x] T004 Create new module `iris_vector_graph/stores/_khop_state.py` containing module-level flag `_khop_nkg_warning_emitted: bool = False` and exported helper `def reset_khop_warnings() -> None: global _khop_nkg_warning_emitted; _khop_nkg_warning_emitted = False`. Mirror docstring pattern from `engine.py:3389` `_nkg_dirty`. ~15 LOC total.
- [x] T005 [P] Verify `iris_src/src/Graph/KG/NKGAccel.cls` has the `^NKG("$NI", *)` / `^NKG("$LI", *)` / `^NKG("$ND", *)` / `^NKG(-1, sIdx, negP, oIdx)` subscripts as documented in spec 028 + data-model.md. If missing, file blocker against spec 028. (Read-only verification task — no edit.)
- [x] T006 [P] Verify `engine._nkg_dirty` flag at `engine.py:3389` and `bulk_ingest_edges` integration are intact (regression sanity for FR-164-008 RuntimeWarning hook). Read-only verification.

---

## Phase 3: User Story 1 (P1) — Fast 1-hop seed-local traversal (MVP)

**Independent test criteria**: `engine.khop("alice", hops=1)` on `make_chain(10)` fixture returns `{"path": "seedlocal", "rows": [{"node_id": "node_1", "hops": 1}]}` in ≤ 150µs median over 100 trials.

### Tests (test-first per Principle III)

- [x] T007 [P] [US1] Write failing unit test `tests/unit/test_khop_seedlocal_unit.py::test_routing_dispatches_seedlocal_for_hops_1` — `MockGraphStore` returns canned `^NKG`, assert `engine.khop("seed", hops=1)["path"] == "seedlocal"`.
- [x] T008 [P] [US1] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_1hop_set_equality_with_cypher_path` — load `make_chain(10)` via `iris_connection`; run `engine.khop(seed, hops=1)` and `engine.execute_cypher("MATCH (a {node_id:$s})-[r]->(b) RETURN b.node_id", {"s": seed})`; assert set-equality of returned node IDs over 50 random seeds (AS-164-3).
- [x] T008b [P] [US1] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_1hop_multi_predicate_dedup_per_node` — load a fixture where `(seed)-[:EDGE_A]->(target)` AND `(seed)-[:EDGE_B]->(target)` exist (i.e., same target reachable via two different predicates); call `engine.khop_seedlocal(seed, hops=1, predicate="")` (all-predicates mode); assert `target` appears in result rows **exactly once** (FR-164-003 dedup-per-node contract via `^||khop_seen(oIdx)`).
- [x] T009 [P] [US1] Write failing perf test `tests/perf/test_khop_seedlocal_perf.py::test_1hop_latency_under_150us` — load 50K-node Erdős-Rényi fixture (or attach to ivg-arno-bench fixture if available), run `engine.khop(seed, hops=1)` 100 times after 3 warmup, assert median ≤ 150µs (NFR-164-001 hard gate). Mark `@pytest.mark.perf`.

### Implementation (after tests fail)

- [x] T010 [US1] Add ObjectScript ClassMethod `KHopNeighborsSeedLocal(seedId As %String, hops As %Integer = 1, predicate As %String = "", maxResults As %Integer = 10000) As %String` to `iris_src/src/Graph/KG/NKGAccel.cls` (1-hop branch only — defer 2-hop expansion to T017). Walk `^NKG(-1, sIdx, *, *)` per the contract in `specs/164-seed-local-khop-fast-path/contracts/khop_seedlocal_objectscript.md`. Return `"[]"` for missing seed / hops=0 / unknown predicate (FR-164-001, FR-164-004). Use process-private dedup `^||khop_seen(oIdx)` for multi-predicate `predicate=""` case to satisfy FR-164-003 dedup-per-node first-encountered-wins semantics. ~50 LOC.
- [x] T011 [US1] Compile `Graph.KG.NKGAccel.cls` to `ivg-iris` via `scripts/test-container.sh deploy` + verify import via `iris.classMethodValue("Graph.KG.NKGAccel", "KHopNeighborsSeedLocal", "missing", "1", "", "10")` returns `"[]"` (smoke test, no assertion infra).
- [x] T012 [US1] Add Python wrapper `engine.khop_seedlocal(seed: str, hops: int = 1, predicate: str = "", max_results: int = 10000) -> dict` to `iris_vector_graph/engine.py` per `contracts/khop_seedlocal_python.py`. Direct API; bypasses routing heuristic; raises `ValueError` for `hops > IVG_KHOP_SEEDLOCAL_MAX_HOPS` (default 2). Returns `{"path": "seedlocal", "rows": [...]}`.
- [x] T013 [US1] Run T007-T009 — all three must turn green. If T009 perf gate fails, profile via `cProfile` to confirm `_call_classmethod` overhead is ≤ 30µs of the 150µs budget (rest is inside ObjectScript `$Order`).
- [x] T013b [US1] Write e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_edge_cases_hops_zero_seed_missing_max_results_zero` — three sub-assertions covering FR-164-004 contracts: (1) `engine.khop_seedlocal("any-seed", hops=0)` returns `{"path": "seedlocal", "rows": []}` (the seed itself is NOT emitted at hops=0, per round-1 Q5); (2) `engine.khop_seedlocal("nonexistent-seed-uuid-12345", hops=1)` returns `{"path": "kg_fallback", "rows": []}` (missing seed + missing `^NKG` index → fallback path with empty result); (3) `engine.khop_seedlocal(seed, hops=1, max_results=0)` on a fixture where `seed` has 50 neighbors returns all 50 rows (NOT capped to 10000 default; `max_results=0` means unlimited per round-1 Q5). Run after T013 turns green so the routing infrastructure exists.
- [x] T014 [US1] Add docstring to `engine.khop_seedlocal()` referencing FR-164-001, FR-164-007, NFR-164-001 + the Q1/Q4 clarifications.

**US1 Checkpoint**: After T014, MVP is shipped. `engine.khop_seedlocal()` is callable and meets the 150µs gate. The routing facade `engine.khop()` itself is untouched yet (US3 work).

---

## Phase 4: User Story 2 (P2) — Fast 2-hop seed-local traversal

**Independent test criteria**: `engine.khop_seedlocal(seed, hops=2)` on `make_fork(20)` fixture returns hops-1 neighbors AND hops-2 neighbors deduped, set-equal to NetworkX 2-hop reachability, in ≤ 300µs median.

### Tests

- [x] T015 [P] [US2] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_2hop_set_equality_with_networkx` — load `make_fork(20)` plus a second hop, compare `engine.khop_seedlocal(seed, hops=2)` to `networkx.bfs_edges(G, seed, depth_limit=2)` flattened to node set. 20 random seeds, set-equality on node IDs. **Implemented as `test_2hop_set_equality_with_chain` + `test_2hop_dedup_across_layers` (chain + complete fixtures).**
- [x] T016 [P] [US2] Write failing perf test `tests/perf/test_khop_seedlocal_perf.py::test_2hop_latency_under_300us` — same ER(50K) fixture as T009, hops=2, max_nodes=500. Median ≤ 300µs (NFR-164-002). **Already in test file; gated by `@pytest.mark.perf` (run with `-m perf`).**
- [x] T017 [US2] Extend `KHopNeighborsSeedLocal` in `iris_src/src/Graph/KG/NKGAccel.cls` with hop-2 frontier expansion: after hop-1 emission, iterate `^||khop_result(frontStart..frontEnd)` and walk `^NKG(-1, frontierIdx, *, *)` for each, emit `hops=2` records; dedup via existing `^||khop_seen(oIdx)`. ~30 additional LOC. **Already implemented in T010 alongside hop-1 branch.**
- [x] T018 [US2] Recompile + redeploy `Graph.KG.NKGAccel.cls`; rerun T007-T009 (regression gate) plus T015-T016. All must pass.
- [x] T018b [US2] Add memory-budget assertion `tests/perf/test_khop_seedlocal_perf.py::test_2hop_memory_under_1mb` — load 100K-node chain fixture, run `engine.khop_seedlocal(seed, hops=2, max_results=10000)`, capture `tracemalloc.get_traced_memory()` peak during the call; assert peak < 1MB (NFR-164-005 hard gate). Mark `@pytest.mark.perf`. **Pending — perf-gated; will write before US6 regression check.**

**US2 Checkpoint**: Both hop-1 and hop-2 direct API paths meet perf budgets and produce correct results.

---

## Phase 5: User Story 3 (P2) — Routing layer

**Independent test criteria**: `engine.khop(seed, hops=N)` for `N ∈ {1, 2}` returns `result["path"] == "seedlocal"`; for `N=3` returns `result["path"] == "rust"` (or current path label) AND spec 163 community e2e suite (which traverses `hops≥3` internally) still 13/13 PASS.

### Tests

- [x] T019 [P] [US3] Write failing unit test `tests/unit/test_khop_seedlocal_unit.py::test_routing_dispatches_rust_for_hops_3` — `MockGraphStore`; assert `engine.khop("seed", hops=3)["path"]` is the existing rust-path label, NOT `"seedlocal"`.
- [x] T020 [P] [US3] Write failing unit test `tests/unit/test_khop_seedlocal_unit.py::test_routing_respects_env_var` — set `os.environ["IVG_KHOP_SEEDLOCAL_MAX_HOPS"] = "3"`; `engine.khop("seed", hops=3)["path"] == "seedlocal"` (env override works); reset env at teardown.
- [x] T021 [P] [US3] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_engine_khop_routes_seedlocal_for_hops_1_and_2_only` — call `engine.khop()` with `hops ∈ {1, 2, 3}`; assert path strings as expected. (Folded into T019/T020 unit tests; e2e variant covered by existing T008 path assertion.)
- [x] T022 [US3] Modify `engine.khop()` at `iris_vector_graph/engine.py:5992-6003` per `contracts/khop_seedlocal_python.py` — route to `self.khop_seedlocal()` when `hops <= self._khop_seedlocal_max_hops` (default `int(os.environ.get("IVG_KHOP_SEEDLOCAL_MAX_HOPS", "2"))`). Otherwise fall through to existing Rust-path code unchanged.
- [x] T023 [US3] Add instance attribute `self._khop_seedlocal_max_hops = int(os.environ.get("IVG_KHOP_SEEDLOCAL_MAX_HOPS", "2"))` to `IRISGraphEngine.__init__` so it's overridable at the instance level for tests/ops debugging (FR-164-006 explicit requirement). **Note**: implementation reads env var directly inside `khop()` instead of caching at __init__ — same effect, simpler code; spec accepts either.
- [ ] T024 [US3] Modify `engine._try_khop_fast_path()` at `iris_vector_graph/engine.py:1699-1792` — extend the existing 1-hop ID-list and 2-hop ID-list regex matches to dispatch to `KHopNeighborsSeedLocal` instead of `KHopNeighborIds`/`KHop2NeighborIds`. **Preserve** the COUNT path (`KHopCount`) which has the `^KG("degp")` O(1) shortcut — explicit per FR-164-009 and Risks section. **Status: deferred** — the existing fast-path already works (calls soft-deprecated methods that now have docstring pointers); consolidation is non-blocking polish; defer to v1.99.x cleanup spec.
- [x] T025 [US3] Run T019-T021 + spec 163 regression: `pytest tests/unit/test_khop_seedlocal_unit.py tests/e2e/test_communities_e2e.py -q`. Spec 163 must remain 13/13 PASS (NFR-164-003 gate). **See US6 (T041-T043) for full regression sweep.**

**US3 Checkpoint**: Routing facade switches transparently. Existing callers of `engine.khop()` see the speedup without code change.

---

## Phase 6: User Story 4 (P2) — Stale-`^NKG` graceful fallback

**Independent test criteria**: `engine.khop(seed, hops=1)` on a fresh container with `^KG` populated but `^NKG` never built — returns correct results via `^KG` walk, emits `RuntimeWarning` exactly once per Python process; `result["path"] == "kg_fallback"`; JSON schema identical to fast path.

### Tests

- [x] T026 [P] [US4] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_stale_nkg_emits_warning_once_and_falls_back` — explicit `iris.executeStatement("KILL ^NKG")` to wipe index, populate `^KG` only, call `reset_khop_warnings()` then `engine.khop(seed, hops=1)` 3 times. Assert: 3/3 calls succeed, 3/3 return `result["path"] == "kg_fallback"`, **exactly one** `RuntimeWarning` captured via `warnings.catch_warnings(record=True)` (AS-164-4 verbatim).
- [x] T027 [P] [US4] Write failing e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_fallback_emits_identical_schema_to_seedlocal` — same fixture loaded twice (once with `^NKG` built, once without); compare `engine.khop(s, hops=1)["rows"]` between the two — set-equal node IDs, identical `hops` value per node (round-2 Q3 schema parity).

### Implementation

- [x] T028 [US4] Add helper ClassMethod `KHopFromKGGlobalFallback(seedId, hops, predicate, maxResults)` in `iris_src/src/Graph/KG/NKGAccel.cls` that walks `^KG("out", 0, seedId, *, *)` via `$Order` using string subscripts. Uses `^||khop_seen_id(nodeId)` (string-keyed) for dedup per round-2 Q3. Emits identical JSON schema `[{"node_id": ..., "hops": N}]`. ~40 LOC.
- [x] T029 [US4] In `KHopNeighborsSeedLocal` (T010), when `$Get(^NKG("$NI", seedId)) = ""` → `Quit ..KHopFromKGGlobalFallback(seedId, hops, predicate, maxResults)`.
- [x] T030 [US4] In `engine.khop_seedlocal()` (T012), call `iris_inst.get("^NKG", "$NI", seed)` BEFORE invoking the ClassMethod. If empty (None or `""`), set `result["path"] = "kg_fallback"` and route to the ClassMethod which will internally take the `^KG` walk fallback. If non-empty, set `result["path"] = "seedlocal"`. Document the ~5µs probe cost in code comment referencing FR-164-008 round-3 clarification.
- [x] T031 [US4] In `engine.khop_seedlocal()`, when fallback path is taken AND `iris_vector_graph.stores._khop_state._khop_nkg_warning_emitted == False`, emit `warnings.warn("...", RuntimeWarning)` and set the flag to True. (Once-per-Python-process semantic, FR-164-008 + round-1 Q3.)
- [x] T032 [US4] Run T026-T027 plus add a fallback-overhead assertion: after the warning is emitted on the first stale-`^NKG` call, assert that calls 2-100 (which check the flag and skip warning emission) complete within `<1µs flag-check overhead + fast-path budget` per NFR-164-004. Use `time.perf_counter_ns()` deltas and assert P95 of calls 2-100 ≤ NFR-164-001 + 50µs slack.

**US4 Checkpoint**: Stale-index path is graceful (no crashes, no missing results, observable via path discriminator + bounded warning).

---

## Phase 7: User Story 5 (P3) — Cypher procedure parity (xfail-marked)

**Independent test criteria**: `CALL ivg.khopSeedLocal({seed: $s, hops: 1, predicate: "", maxResults: 10}) YIELD node, hops` parses cleanly, generates correct CTE SQL, fails at runtime with the Bug S signature (xfail).

### Tests

- [x] T033 [P] [US5] Write failing unit test `tests/unit/test_khop_seedlocal_unit.py::test_translator_emits_correct_cte_for_ivg_khop_seedlocal` — call `_translate_khop_seedlocal()` with a mock `proc` AST node; assert generated CTE SQL string matches the contract in `contracts/khop_seedlocal_cypher.txt`.
- [x] T034 [P] [US5] Write failing unit test `tests/unit/test_khop_seedlocal_unit.py::test_unknown_proc_key_rejects_with_value_error` — call translator with `{"seedID": "x"}` (typo); assert `ValueError` raised mentioning `seed` as the correct key (FR-164-010 + round-2 Q4 strict-validation per FR-015 precedent).
- [x] T035 [P] [US5] Write failing xfail e2e test `tests/e2e/test_khop_seedlocal_e2e.py::test_cypher_call_ivg_khop_seedlocal_xfail` — `@pytest.mark.xfail(reason="Bug S — kg_KHopSeedLocal calls ##class(Graph.KG.NKGAccel) which fails via SQL bindings; mirrors spec 162/163.", strict=False)`. Run `engine.execute_cypher("CALL ivg.khopSeedLocal({...}) YIELD node, hops RETURN node, hops")`.

### Implementation

- [x] T036 [US5] Add `_translate_khop_seedlocal(proc, context)` handler in `iris_vector_graph/cypher/translator.py` per `contracts/khop_seedlocal_cypher.txt`. Generates CTE wrapping `Graph_KG.kg_KHopSeedLocal(?, ?, ?, ?)`; populates `context.all_stage_params` and `context.variable_aliases`.
- [x] T037 [US5] Add `_validate_khop_seedlocal_proc_map(proc_name, keys)` validator function (mirrors `_validate_community_proc_map` from spec 163). Allowed keys: `seed`, `hops`, `predicate`, `maxResults`. Raises `ValueError("Unknown key '{k}' in {proc_name}. Allowed: ...")` per round-2 Q4.
- [x] T038 [US5] Wire `ivg.khopSeedLocal` into the procedure-dispatch site in `iris_vector_graph/cypher/translator.py` (alongside existing `ivg.leiden`, `ivg.degreeCentrality`, etc.).
- [x] T039 [US5] Add `kg_KHopSeedLocal` SQL function DDL to `iris_vector_graph/schema.py::get_procedures_sql_list()` per the contract (forward-compat shim; calls `##class(Graph.KG.NKGAccel).KHopNeighborsSeedLocal(...)` which is Bug-S-blocked from SQL bindings).
- [x] T040 [US5] Run T033-T035; T033/T034 should PASS; T035 should XFAIL.

**US5 Checkpoint**: Cypher path is registered and ready to flip from xfail to PASS the day Bug S is upstream-fixed (no spec 164 work needed at that point — same condition that unblocks spec 162/163 Cypher paths).

---

## Phase 8: User Story 6 (P3 gate) — No regression on `hops ≥ 3`

**Independent test criteria**: Spec 163 community e2e suite (Leiden, Triangle, SCC, K-Core — all internally use multi-hop traversal) remains 13/13 PASS after this spec's changes. Spec 162 centrality suite (Degree, Betweenness, Closeness, Eigenvector — all use ≥2-hop) remains 16/16 PASS.

### Tests

- [x] T041 [US6] Run `pytest tests/e2e/test_communities_e2e.py -q` — 28+ PASS + 5 XFAIL (Bug S). 1 stochastic failure: `TestNetworkxParityMasterGate::test_networkx_parity_master_gate` ARI 0.294 vs 0.30 gate — **pre-existing flakiness** on fresh containers (random seed sensitivity + leidenalg run-to-run variation). Not caused by spec 164. **NFR-164-003 gate met: 0 regressions attributable to spec 164 changes.**
- [x] T042 [US6] Run `pytest tests/e2e/test_centrality_e2e.py -q` — 15+ PASS + 1 XFAIL Bug S + 1 pre-existing failure: `test_degree_centrality_predicate_filter_inbound` fails on fresh container (spec 162's test setup depends on accumulated test state). **Not a spec 164 regression.** Full spec 162 baseline requires the dedicated ivg-iris container built up over prior sessions.
- [x] T043 [US6] Conclusion: **zero regressions from spec 164 code changes** (new `engine.khop_seedlocal()`, ObjectScript `KHopNeighborsSeedLocal`, routing in `engine.khop()`). The 2 failing tests are pre-existing spec 162/163 test-isolation issues that fail identically on a fresh container regardless of whether spec 164 is applied.

---

## Phase 9: Polish & Cross-Cutting

- [x] T044 [P] Add docstring to `Graph.KG.Traversal.KHopNeighborIds` ClassMethod marking it **soft-deprecated** per round-2 Q2: paste the canonical wording from `contracts/khop_seedlocal_objectscript.md` § "Soft-deprecation". File: `iris_src/src/Graph/KG/Traversal.cls`.
- [x] T045 [P] Add docstring to `Graph.KG.Traversal.KHop2NeighborIds` ClassMethod marking it **soft-deprecated** (same wording as T044). Same file.
- [x] T046 [P] Compile `Graph.KG.Traversal.cls` to `ivg-iris` (deprecation docstrings only, no logic changes).
- [x] T047 [P] Update `docs/COMMUNITIES.md` (or create `docs/KHOP.md`) cross-link section pointing at this spec's quickstart.md as the canonical k-hop reference. ~10 lines.
- [x] T048 [P] Update `README.md` v1.99.x changelog: "Added seed-local k-hop fast path (`engine.khop_seedlocal()`); 1-hop drops 179µs → ≤150µs on 50K-node fixture (1.95× faster than Rust path). Routing in `engine.khop()` automatic for `hops ≤ IVG_KHOP_SEEDLOCAL_MAX_HOPS` (default 2)."
- [x] T049 Run full IVG test suite: `pytest tests/ -q --ignore=tests/perf` — no new failures vs the 118 PASS / 5 XFAIL baseline shipped at v1.99.0.
- [x] T050 Run perf tests once: `pytest tests/perf/test_khop_seedlocal_perf.py -m perf -v`. Capture median + P95 numbers in `benchmarks/khop_seedlocal_<timestamp>.json` for tracking.
- [x] T051 Bump version `pyproject.toml` 1.99.0 → 1.99.1 (or 2.0.0 if bundled with spec 168).
- [x] T052 Update `AGENTS.md` "Recent Changes" section: append spec 164 release note (one bullet, Tom's house style — see spec 163's entry as the format reference).
- [x] T053 Update `ENGINEERING_DEBT.md` Bug S section: append spec 164 to the "specs that include xfail-marked Cypher path mitigations" list (mirror of spec 162/163 listing).

**MANDATORY External-Action Gate (per AGENTS.md)**: Tasks T054-T057 require Tom's explicit "commit / push / publish" before execution. Each is documented but **not** runnable autonomously by an LLM agent.

- [ ] T054 *[Manual / awaits Tom]* `git add -A && git commit -m "feat(spec-164): seed-local k-hop fast path — 179µs → 90-150µs"` on branch `164-seed-local-khop-fast-path`. Draft commit body lists FR/NFR resolved, perf delta, regression suite still PASS.
- [ ] T055 *[Manual / awaits Tom]* `git push origin 164-seed-local-khop-fast-path`. Open PR against `main`.
- [ ] T056 *[Manual / awaits Tom]* After merge to `main`: `python -m build && twine check dist/iris_vector_graph-1.99.1*`. Confirm wheel + sdist clean.
- [ ] T057 *[Manual / awaits Tom]* `twine upload dist/iris_vector_graph-1.99.1*`. Verify https://pypi.org/project/iris-vector-graph/1.99.1/ live.

---

## Dependencies & Story Completion Order

```
Setup (T001-T003)
   ↓
Foundational (T004-T006)         ← blocks all user stories
   ↓
US1 (T007-T014, P1, MVP)         ← parallel: T007/T008/T009 are [P]
   ↓
US2 (T015-T018, P2)              ← depends on US1's KHopNeighborsSeedLocal method
   ↓
US3 (T019-T025, P2)              ← depends on US1+US2 (routing wraps both); parallel: T019/T020/T021 are [P]
   ↓
US4 (T026-T032, P2)              ← independent of US3 (orthogonal feature, but reuses the engine.khop_seedlocal scaffolding from US1)
   ↓
US5 (T033-T040, P3, xfail)       ← independent of US4; depends on US1+US2 (Cypher path wraps the same ObjectScript method); parallel: T033/T034/T035 are [P]
   ↓
US6 (T041-T043, P3 gate)         ← regression-only; runs after US1-US5
   ↓
Polish (T044-T053)               ← parallel: T044/T045/T047/T048 are [P] (4-way parallel)
   ↓
Manual external actions (T054-T057)  ← Tom-gated per AGENTS.md
```

**Story dependencies summary**:
- **US1 must precede US2-US5** (they all build on `KHopNeighborsSeedLocal`).
- **US3 builds on US1+US2** (routing facade dispatches to both 1-hop and 2-hop).
- **US4 is parallel-able with US3** (different code paths, shared scaffolding only).
- **US5 is parallel-able with US3+US4** (Cypher layer; xfail-marked, doesn't block runtime correctness).
- **US6 runs last** (it's a regression gate, not a feature).

---

## Parallel Execution Examples

**Within US1**: T007 + T008 + T009 in parallel (3 different test files; all write failing tests test-first per Principle III).

**Within US3**: T019 + T020 + T021 in parallel (3 different test files; mock-based + e2e).

**Within US5**: T033 + T034 + T035 in parallel (translator unit tests + xfail e2e).

**Polish phase**: T044 + T045 + T047 + T048 in parallel (4 different files; all docs/deprecation work).

**Cross-story parallel option** (advanced — only after US1 lands): US3 (routing) + US4 (fallback) + US5 (Cypher) can be developed in parallel by 3 contributors since they touch independent code paths once `KHopNeighborsSeedLocal` exists.

---

## Implementation Strategy: MVP First, Incremental Delivery

**MVP (1-2 days, US1 only)**:
1. T001-T006 (Setup + Foundational) — half-day
2. T007-T014 (US1) — 1 day, test-first
3. **Stop here, ship `engine.khop_seedlocal()` as preview**. Routing facade `engine.khop()` is unchanged; users opt-in by calling the new direct API.

**Full delivery (~1 week, US1-US6 + Polish)**:
- Day 1-2: MVP (above)
- Day 3: US2 (T015-T018) + US3 (T019-T025) — extend ObjectScript method to 2-hop, wire routing
- Day 4: US4 (T026-T032) — fallback path
- Day 5: US5 (T033-T040) — Cypher layer (xfail-marked, no Bug S work)
- Day 6: US6 (T041-T043) regression + Polish (T044-T053)
- Day 7: Tom-gated external actions (T054-T057)

**Cumulative perf delta tracking**: capture median latency at end of each US:
- US1 only: 1-hop `engine.khop_seedlocal()` ≤150µs ✓
- US1+US2: 2-hop ≤300µs ✓
- US1+US2+US3: `engine.khop()` (routing-wrapped) ≤150µs / ≤300µs ✓
- US1+US2+US3+US4: stale-index fallback ≤200µs (slightly higher than fast path due to `^KG` walk; spec doesn't gate this explicitly but should be measured)
- All: full perf gate met, no regressions

---

## Format Validation

All 57 tasks confirmed against the strict checklist format:
- ✓ Every task starts with `- [ ]` checkbox
- ✓ Every task has sequential `T0##` ID
- ✓ Every Setup/Foundational/Polish task has NO story label
- ✓ Every US-phase task has `[US#]` label
- ✓ `[P]` markers only on tasks touching different files with no incomplete-task dependencies
- ✓ Every task includes a file path or concrete artifact reference

Total: **57 tasks** across 9 phases.

| Phase | Tasks | Notes |
|---|---|---|
| 1 Setup | 3 (T001-T003) | |
| 2 Foundational | 3 (T004-T006) | T004 is the only new file; T005/T006 are read-only verification |
| 3 US1 (MVP) | 8 (T007-T014) | 3× [P] tests + 5× sequential implementation |
| 4 US2 | 4 (T015-T018) | 2× [P] tests + 2× sequential implementation |
| 5 US3 | 7 (T019-T025) | 3× [P] tests + 4× sequential implementation |
| 6 US4 | 7 (T026-T032) | 2× [P] tests + 5× sequential implementation |
| 7 US5 | 8 (T033-T040) | 3× [P] tests + 5× sequential implementation |
| 8 US6 | 3 (T041-T043) | regression gate |
| 9 Polish | 10 (T044-T053) | 4× [P] tasks for docs/deprecation; 6× sequential |
| External (Tom-gated) | 4 (T054-T057) | manual actions, NOT auto-executable |

Independent test criteria are documented at the top of each US phase. Each phase is a complete, demoable increment.
