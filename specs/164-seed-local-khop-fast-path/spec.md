# Feature Specification: Seed-Local K-Hop Fast Path — Skip Whole-Graph Serialization for `hops≤2, single-seed`

**Status**: Draft (ready for /speckit.plan)
**Spec ID**: 164-seed-local-khop-fast-path
**Owner**: Tom Dyar
**Predecessor**: spec 028 (NKG integer index), spec 163 (community detection — established the chunked-NODEMAP pattern that this spec specifically AVOIDS for short paths)
**Target release**: v2.0.0 (likely v1.99.1 patch given small surface area)

## Clarifications

### Session 2026-05-29

- Q: When `engine.khop(seed, hops=2)` returns results, what ordering contract should consumers be able to rely on? → A: Hops-ascending, then `^NKG` subscript order within each hop (BFS layer order, `$Order`-natural). Cheap, deterministic, matches existing `BFSFastJsonSorted` output.
- Q: Hops boundary tuning — hard-coded vs configurable? → A: Env var `IVG_KHOP_SEEDLOCAL_MAX_HOPS=2` (default 2) overridable at the engine layer, mirroring `IVG_DISABLE_ARNO`. Tunable for ops without code change; ships locked at 2.
- Q: Stale-`^NKG` warning frequency on `^KG` fallback path? → A: Once per Python process via a module-level flag (mirrors `_nkg_dirty` at engine.py:3389). Predictable for tests; quiet for production logs.
- Q: Multi-predicate dedup — when `predicate=""` (all predicates), how many times does a destination reachable via multiple predicates appear? → A: Dedup per node — each unique `oIdx` appears exactly once via process-private `^||khop_seen(oIdx)`. First-encountered predicate wins; matches `BFSFastJsonSorted` and lets consumers treat results as a set.
- Q: Edge-case contracts for `hops=0` and `max_results=0`? → A: `hops=0` returns `[]` (empty array, no error); `max_results=0` means unlimited (matches spec 163's `top_k=0` convention). Forgiving, conventional, no silent-zero-result trap.

### Session 2026-05-29 (Round 2 — post-/speckit.plan re-clarify)

- Q: Direct API `predicate` parameter default — `None` or `""` or sentinel? → A: `predicate=""` (empty-string default). Matches ObjectScript signature, matches `engine.khop2_count_fast(node_id, predicate="")` precedent at engine.py:3344. One less translation at the dispatch boundary.
- Q: FR-164-009 fast-path consolidation — what happens to existing `KHopNeighborIds` / `KHop2NeighborIds`? → A: Keep + soft-deprecate. Don't delete; update routing only; add docstring note pointing at `KHopNeighborsSeedLocal`. Zero backward-compat risk; defers cleanup to a future spec.
- Q: `^KG` fallback path (FR-164-008) — same JSON shape and dedup as `^NKG` fast path? → A: Identical schema and dedup. Both paths emit `[{"node_id": ..., "hops": N}]` ordered hops-ascending, dedup via `^||khop_seen(oIdx)` (or `^||khop_seen_id(node_id)` for the string-keyed fallback). Only `result["path"]` ("seedlocal" vs "kg_fallback") differs at Python layer. Lets AS-164-3 set-equality test pass for both paths uniformly.
- Q: `CALL ivg.khopSeedLocal({...})` unknown-key handling — strict reject or lenient ignore? → A: Strict (reject unknown keys with `ValueError`). Matches spec 163 FR-015 precedent (`COMMUNITY_ALLOWED_KEYS` validator). Catches typos at the Cypher layer; forward-extension keys must be added explicitly to the allow-list when the spec admits them.
- Q: Observability — auto-record slow calls to `^IVG.warnings("khop_seedlocal",...)`? → A: Defer to a separate observability spec. Spec 164 ships without auto-monitoring to keep the hot path under 86µs budget. A future spec (164b or roll into 169 perf regression suite) defines a uniform `^IVG.warnings` contract across specs 162/163/164.

### Session 2026-05-29 (Round 3 — post-/speckit.analyze)

- Q: Fallback-path discriminator — sentinel-in-JSON vs separate Native-API probe? → A: Separate probe. Python wrapper calls `iris_inst.get("^NKG", "$NI", seed)` (~5µs cost) before the ClassMethod call; if empty, sets `result["path"] = "kg_fallback"` deterministically. JSON schema stays clean (round-2 Q3 invariant preserved); test assertions on `result["path"]` are reliable; no parsing of return values for control flow.

## TL;DR

`engine.khop(seed, hops=1)` currently routes to Rust `KHopNeighbors` which calls `read_kg_adjacency_auto()` and **serializes the entire `^KG` global** (50K nodes, 145K edges) just to traverse one seed's outbound list. Result: **179µs** per call vs **86µs** for raw ObjectScript `$Order` (Q2b in ivg-arno-bench). This spec adds `Graph.KG.NKGAccel.KHopNeighborsSeedLocal()` — a direct `^NKG(-1, sIdx, *, *)` walk that skips serialization entirely. Expected: 179µs → ~90-150µs, matching raw ObjectScript performance. Zero new infrastructure; uses the existing `^NKG` integer index from spec 028.

## The Problem (measured, definitive)

From ivg-arno-bench Q2c diagnosis (research session 2026-05-29, code at `../arno/iris-integration/arno-callout/src/kg_ffi.rs:1172-1182`):

```rust
pub fn read_kg_adjacency_auto(global_name: &str) -> Result<(Vec<String>, Vec<Vec<usize>>), String> {
    match read_nkg_adjacency() {                   // reads ^ArnoKG(...,"nkg_adj",1..N) chunks
        Ok((mut resolver, adj)) => Ok((resolver.to_vec(), adj)),
        Err(_) => match read_kg_native(global_name) { // walks ^KG via $Order, multi-RTT
            Ok((nodes, adj)) => Ok((nodes, adj)),
            Err(_) => read_kg_adjacency(global_name), // ^ArnoKG("KG","kg_json") JSON cache
        },
    }
}
```

**Every single khop call** (regardless of hops or seed count) goes through one of these three paths, each of which **materializes the full graph adjacency**. For a single-seed 1-hop query, this means serializing 50K nodes + 145K edges to traverse ~30 entries.

The benchmark clearly shows the cost:

| Path | What it does | Latency (50K nodes, 145K edges) |
|---|---|---|
| Q2b raw `^NKG $Order` | `$Order(^NKG(-1, sIdx, negP, ""))` loop in pure ObjectScript | **86µs** |
| Q2c Rust `KHopNeighbors` | `read_kg_adjacency_auto()` → ~90µs serialize → kernel runs in 5µs → return | **179µs** (2.1× slower) |
| Q2a Cypher → SQL `rdf_edges` | SQL JOIN through indexed `rdf_edges(s, p, o_id)` | 455µs (5.3× slower than Q2b) |

The 93µs gap between Q2c and Q2b **IS the serialization tax**.

## The Insight

For `hops=1, single-seed`, only one node's outbound adjacency is actually traversed. Reading the entire graph to do that is O(V+E) work for an O(d) result, where d = degree(seed).

Spec 163's `_build_kg_adjacency_serverside` (the 944ms→9-60ms win for whole-graph algorithms) is the **wrong shape** for this query: it amortizes a one-time cost over a *whole-graph* algorithm (Leiden, Triangle, SCC, K-Core). For *seed-local* queries, the cost dominates the entire query.

**The fix:** an ObjectScript ClassMethod that walks `^NKG(-1, sIdx, *, *)` directly via `$Order`, exactly mirroring `Bench.BFS.OneHopGlobal` from ivg-arno-bench (which clocks 86µs). Skip the Rust path entirely for `hops≤2`.

Reference implementation (already proven at 86µs):

```objectscript
ClassMethod OneHopGlobal(entityId As %String) As %String {
    Set sIdx = $Get(^NKG("$NI", entityId))
    If sIdx = "" Quit "[]"
    Set pIdx = $Get(^NKG("$LI", "MENTIONED_IN"))
    If pIdx = "" Quit "[]"
    Set negP = -(pIdx+1)
    Set result = ""
    Set sep = ""
    Set oIdx = $Order(^NKG(-1, sIdx, negP, ""))
    While oIdx '= "" {
        Set result = result_sep_$Get(^NKG("$ND", oIdx))
        Set sep = ","
        Set oIdx = $Order(^NKG(-1, sIdx, negP, oIdx))
    }
    Quit result
}
```

This spec generalizes the pattern to **any predicate** (or all predicates) and **`hops ∈ {1, 2}`**.

## Functional Requirements

- **FR-164-001**: New ObjectScript ClassMethod `Graph.KG.NKGAccel.KHopNeighborsSeedLocal(seedId, hops, predicateOrEmpty, maxResults)` that walks `^NKG(-1, sIdx, *, *)` directly and returns a JSON array of `{node_id, hops}` records ordered hops-ascending, then `^NKG` subscript order within each hop (BFS layer order). No call to `read_kg_adjacency_auto`, no Rust kernel invocation, no `^ArnoKG` serialization.
- **FR-164-002**: Method handles `hops=1` and `hops=2`. For `hops=2`, uses a frontier dedup via process-private `^||khop_seen` (mirroring the spec 163 pattern).
- **FR-164-003**: Method handles `predicateOrEmpty=""` (all predicates) by iterating outer subscript `negP` AND specific predicate (`negP = -(predIdx+1)` for given predicate). When iterating all predicates, the same destination `oIdx` reachable via multiple predicates is emitted **exactly once** via process-private `^||khop_seen(oIdx)` (first-encountered predicate-subscript order wins). Consumers may treat result rows as a set; this matches `BFSFastJsonSorted` semantics and the SQL `DISTINCT` behavior that AS-164-3 compares against.
- **FR-164-004**: Method handles `seedId` not found by returning `"[]"` (empty array). Method handles `hops=0` by returning `"[]"` (no error; the seed itself is not emitted at hops=0). Method handles `maxResults=0` as **unlimited** (matches spec 163's `top_k=0` convention).
- **FR-164-005**: Method respects `maxResults` cap (when `> 0`) by aborting iteration when result count reaches the limit. `maxResults=0` disables the cap entirely.
- **FR-164-006**: `engine.khop(seed, hops, max_nodes)` route layer (currently at `engine.py:5992-6003`) is updated to dispatch to `KHopNeighborsSeedLocal` when `hops <= IVG_KHOP_SEEDLOCAL_MAX_HOPS` (env var, default `2`). For larger `hops`, falls through to the existing Rust `KHopNeighbors` path (Rust amortizes serialization across deeper traversals). The boundary value is also exposed at `engine._khop_seedlocal_max_hops` for in-process override (tests, ops debugging).
- **FR-164-007**: New `engine.khop_seedlocal(seed, hops, predicate="", max_results=10000)` direct API exposed for benchmarking and explicit invocation, bypassing the routing heuristic. The `predicate=""` default means "all predicates with per-node dedup" (per FR-164-003); empty-string default matches ObjectScript ClassMethod signature and `engine.khop2_count_fast(node_id, predicate="")` precedent at engine.py:3344.
- **FR-164-008**: When `^NKG("$NI", seed)` is missing (i.e., `^NKG` was never built or is stale), method falls back to walking `^KG("out", 0, seed, *, *)` instead of failing. **Path discrimination** (round-3 clarification): Python wrapper performs a single `iris_inst.get("^NKG", "$NI", seed)` Native-API probe (~5µs) BEFORE invoking the ClassMethod; if empty, the wrapper invokes the fallback path AND sets `result["path"] = "kg_fallback"` deterministically. The fallback path **emits identical JSON schema** to the fast path (`[{"node_id": ..., "hops": N}]` ordered hops-ascending) and **uses identical dedup semantics** (process-private `^||khop_seen_id(node_id)` keyed on string node IDs since `^KG` is string-keyed; equivalent to `^||khop_seen(oIdx)` in the fast path). The only observable difference between paths is the Python-layer `result["path"]` discriminator ("seedlocal" vs "kg_fallback"); set-equality holds across both paths (AS-164-3). Emits `RuntimeWarning` **once per Python process** via a module-level flag (`iris_vector_graph.stores._khop_nkg_warning_emitted`, mirroring the `_nkg_dirty` pattern at `engine.py:3389`). Subsequent calls in the same process do not re-emit; restarting Python re-arms the warning. Tests can clear the flag explicitly via `iris_vector_graph.stores._khop_state.reset_khop_warnings()`.
- **FR-164-009**: Cypher fast-path detection in `engine._try_khop_fast_path()` (`engine.py:1699`) is extended to route 1-hop and 2-hop ID-list returns to `KHopNeighborsSeedLocal`. The existing `Graph.KG.Traversal.KHopNeighborIds` and `Graph.KG.Traversal.KHop2NeighborIds` ObjectScript ClassMethods are **kept and soft-deprecated** (not deleted) — a docstring note is added pointing at `KHopNeighborsSeedLocal` as the preferred path; any external caller invoking them directly via `iris.classMethodValue` continues to work with the existing semantics. Removal is deferred to a future spec that audits external callers. The 1-hop COUNT path that uses `KHopCount` (engine.py:1736) is preserved unchanged (it has the `^KG("degp")` O(1) shortcut that `KHopNeighborsSeedLocal` does not replicate).
- **FR-164-010**: `engine.khop_seedlocal()` is also reachable via Cypher: `CALL ivg.khopSeedLocal({seed: $s, hops: 1, predicate: $p, maxResults: $n}) YIELD node, hops`. Unknown keys in the procedure-args map are **rejected with `ValueError`** at the translator layer via `_validate_khop_seedlocal_proc_map` (allowed keys: `seed`, `hops`, `predicate`, `maxResults`). Mirrors spec 163's FR-015 strict-validation precedent (`COMMUNITY_ALLOWED_KEYS`). Forward-extension keys (e.g., a future `weighted` or `direction` parameter) must be added explicitly to the allow-list when the spec admits them.

## Non-Functional Requirements

- **NFR-164-001**: On the ivg-arno-bench fixture (50K nodes, 145K edges), `engine.khop(seed, hops=1)` median latency drops from **179µs to ≤ 150µs** (target ~90-100µs, matching raw ObjectScript Q2b). Hard gate: ≤ 150µs.
- **NFR-164-002**: 2-hop median latency on the same fixture drops below **300µs** (currently bounded by Q2b's 86µs × ~2 plus dedup overhead ≈ 200µs theoretical). Hard gate: ≤ 300µs.
- **NFR-164-003**: No regression on `hops ≥ 3` paths — those continue to dispatch to Rust `KHopNeighbors`. Verify by running spec 163 community e2e (which uses 3+ hop traversals via Leiden/SCC/etc.) — pass count unchanged.
- **NFR-164-004**: Stale-`^NKG` fallback path (FR-164-008) adds < 50µs overhead on the warning-emit path; subsequent calls reach the fast path.
- **NFR-164-005**: New ObjectScript method's memory footprint < 1MB process-private global usage even for 100K-node 2-hop queries (capped by `maxResults`).

## Acceptance Scenarios

### AS-164-1: 1-hop matches raw ObjectScript

**Given** the ivg-arno-bench fixture, libarno deployed, default config,
**When** running `engine.khop(seed_entity, hops=1)` 100 times after 3 warmup,
**Then** median latency ≤ 150µs (P95 ≤ 250µs).

### AS-164-2: 2-hop completes within budget

**Given** same fixture,
**When** running `engine.khop(seed_entity, hops=2, max_nodes=500)` 100 times,
**Then** median latency ≤ 300µs.

### AS-164-3: Result equivalence across paths

**Given** same fixture and 50 random seed entities,
**When** running `engine.khop(s, hops=1)` (new path) and `engine.execute_cypher("MATCH (a {id:$s})-[r]->(b) RETURN b.node_id", {s: s})` (Cypher → SQL path),
**Then** result sets are identical (set-equality on returned node IDs) for all 50 seeds, AND two consecutive `engine.khop(s, hops=1)` calls return rows in the **identical order** (BFS layer / `^NKG` subscript determinism per FR-164-001).

### AS-164-4: Stale `^NKG` graceful fallback

**Given** `^NKG` was never built (fresh container with `^KG` only) and the per-process warning flag is reset,
**When** running `engine.khop(seed, hops=1)` three times in succession,
**Then** all three calls succeed (using `^KG` walk fallback) with correct results, AND **exactly one** `RuntimeWarning` is captured (the first call) — calls 2 and 3 are silent.

### AS-164-5: hops≥3 still uses Rust

**Given** the spec 163 community e2e test suite,
**When** running `pytest tests/e2e/test_communities_e2e.py` after this spec lands,
**Then** all 13 e2e tests pass (no regression on Leiden/SCC/K-Core which traverse the full graph).

## Out of Scope

- **Caching adjacency across calls** — that's spec 165 (adjacency cache versioning).
- **`bfs_path` policy / per-call hint** — that's spec 166.
- **Var-length Cypher `[*1..N]` for N≥3** — already routes to Rust BFS via spec 094 / current `_execute_var_length_cypher`. This spec only changes the `N=1, N=2` paths.
- **`shortestPath()` openCypher syntax** — spec 047, separate.
- **Auto-recorded slow-call observability** — spec 164 hot path stays lean; auto-recording to `^IVG.warnings("khop_seedlocal",...)` is deferred to a separate observability spec (clarified round-2 Q5) that defines the contract uniformly across specs 162/163/164. The perf regression test (spec 169 or extension of `tests/perf/test_leiden_four_way.py`) is the v1.99.x mechanism for catching regressions.

## Risks

- **`^NKG` staleness silently producing wrong results**: If the user calls `bulk_ingest_edges()` without `rebuild_nkg()`, the new fast path would read stale adjacency. Mitigation: spec already has `^NKG("$meta","version")` versioning and `engine._nkg_dirty` flag (engine.py:3389) — extend to fast-path entry, raise `RuntimeWarning`.
- **Method-name collision with existing `KHopNeighbors`**: Use `KHopNeighborsSeedLocal` (distinct name); existing `KHopNeighbors` continues to serve `hops≥3`.
- **Cypher fast-path consolidation might lose the `^KG("degp")` O(1) shortcut for COUNT queries**: FR-164-009 explicitly preserves the existing 1-hop COUNT path that uses `KHopCount` (engine.py:1736); only the ID-list dispatch is rerouted. The existing `KHopNeighborIds` and `KHop2NeighborIds` are kept and soft-deprecated, not deleted (clarified round-2 Q2).

## Implementation Sketch

**ObjectScript** (~80 LOC, new method on existing class):

```objectscript
ClassMethod KHopNeighborsSeedLocal(seedId As %String, hops As %Integer, predicate As %String = "", maxResults As %Integer = 10000) As %String
{
    Set sIdx = $Get(^NKG("$NI", seedId))
    If sIdx="" {
        // Fallback: walk ^KG directly + emit warning
        Quit ..KHopFromKGGlobal(seedId, hops, predicate, maxResults)
    }
    
    Kill ^||khop_seen, ^||khop_result
    Set ^||khop_seen(sIdx) = 0  // hop 0 = seed itself, dedup
    Set count = 0, frontierStart = 1, frontierEnd = 0
    
    // Hop 1: walk ^NKG(-1, sIdx, *, *)
    If predicate'="" {
        Set pIdx = $Get(^NKG("$LI", predicate))
        If pIdx="" Quit "[]"
        Set negP = -(pIdx+1)
        Set oIdx = $Order(^NKG(-1, sIdx, negP, ""))
        While oIdx'="" && (count<maxResults) {
            If '$Data(^||khop_seen(oIdx)) {
                Set ^||khop_seen(oIdx) = 1
                Set count = count + 1
                Set frontierEnd = frontierEnd + 1
                Set ^||khop_result(count) = $$$YIELD($Get(^NKG("$ND", oIdx)), 1)
            }
            Set oIdx = $Order(^NKG(-1, sIdx, negP, oIdx))
        }
    } Else {
        // No predicate filter — iterate all negP
        Set negP = $Order(^NKG(-1, sIdx, ""))
        While negP'="" && (count<maxResults) {
            Set oIdx = $Order(^NKG(-1, sIdx, negP, ""))
            While oIdx'="" && (count<maxResults) {
                If '$Data(^||khop_seen(oIdx)) {
                    Set ^||khop_seen(oIdx) = 1
                    Set count = count + 1
                    Set frontierEnd = frontierEnd + 1
                    Set ^||khop_result(count) = $$$YIELD($Get(^NKG("$ND", oIdx)), 1)
                }
                Set oIdx = $Order(^NKG(-1, sIdx, negP, oIdx))
            }
            Set negP = $Order(^NKG(-1, sIdx, negP))
        }
    }
    
    // Hop 2 (if requested): expand the frontier
    If hops>=2 {
        For i=frontierStart:1:frontierEnd {
            // ... walk ^NKG(-1, frontierIdx, *, *) for each, dedup via ^||khop_seen
            // emit hop=2 records
        }
    }
    
    // Build JSON result from ^||khop_result(1..count)
    Quit ..BuildJsonFromTemp(count)
}
```

**Python** (~30 LOC, route layer in `engine.py:5992`):

```python
def khop(self, seed: str, hops: int = 2, max_nodes: int = 500, predicate: str = "") -> dict:
    if hops in (1, 2):
        try:
            raw = self._call_classmethod(
                "Graph.KG.NKGAccel", "KHopNeighborsSeedLocal",
                seed, str(hops), predicate, str(max_nodes)
            )
            return {"path": "seedlocal", "rows": json.loads(raw)}
        except Exception as e:
            logger.warning(f"khop seedlocal failed, falling back to Rust: {e}")
    
    # Existing path: hops>=3 or seedlocal failure
    if self._detect_arno() and "khop" in self._arno_capabilities.get("functions", set()):
        ...  # current Rust path
    return self._khop_fallback(seed, hops, max_nodes)
```

## Test Plan

- **Unit (1 test)**: `tests/unit/test_khop_seedlocal_unit.py` — MockGraphStore returns canned `^NKG`, verify routing decision is `seedlocal` for hops∈{1,2} and `rust` for hops≥3.
- **E2E (5 tests)**: `tests/e2e/test_khop_seedlocal_e2e.py`
  - 1-hop result-equivalence vs Cypher path on 50 random seeds (AS-164-3)
  - 2-hop result-equivalence on 20 random seeds
  - Stale-`^NKG` fallback emits warning + correct result (AS-164-4)
  - Latency gate: median ≤ 150µs over 100 trials (AS-164-1)
  - 2-hop latency gate: median ≤ 300µs (AS-164-2)
- **Perf regression**: extend `tests/perf/test_leiden_four_way.py` to add `test_khop_seedlocal_perf` measuring 1-hop and 2-hop on 50K-node fixture; assert NFR-164-001 and NFR-164-002.
- **Spec 163 regression**: `pytest tests/e2e/test_communities_e2e.py` — 13 tests still pass (AS-164-5).

## Implementation Roadmap

Estimate-level summary; **see `tasks.md` for the canonical task-level breakdown** (59 tasks across 9 execution phases mapped 1:1 to user stories).

- **Stage 1 (~3 days)**: Write `KHopNeighborsSeedLocal` ObjectScript ClassMethod + 5 e2e tests test-first. Compile to ivg-iris. Verify NFR-164-001. Maps to tasks.md Phase 1-3 (Setup + Foundational + US1).
- **Stage 2 (~2 days)**: Update `engine.khop()` routing (FR-164-006) + `engine.khop_seedlocal()` direct API (FR-164-007). Run full spec 163 + spec 162 regression suite — must stay 118 PASS / 5 XFAIL. Maps to tasks.md Phase 4-5 (US2 + US3).
- **Stage 3 (~1 day)**: Extend `_try_khop_fast_path` (FR-164-009) for ID-list 1-hop / 2-hop queries. Add Cypher procedure handler (FR-164-010, xfail-marked pending Bug S like spec 163). Maps to tasks.md Phase 6-7 (US4 + US5).
- **Stage 4 (~1 day)**: Perf regression test, docs update (`docs/COMMUNITIES.md` cross-link, README changelog), version bump 1.99.0 → 1.99.1 or 2.0.0. Maps to tasks.md Phase 8-9 (US6 + Polish).

**Total: ~1 week.** Word "Phase" reserved for tasks.md execution phases (Phase 1-9); spec.md uses "Stage" to disambiguate.

## Status

- **2026-05-29**: Spec drafted from research session findings. ivg-arno-bench Q2b/Q2c diff is the empirical justification.
- **TODO**: `/speckit.clarify` (1-2 questions max — likely "consolidate fast-path or keep separate?"); `/speckit.plan`; `/speckit.tasks`; implement.
