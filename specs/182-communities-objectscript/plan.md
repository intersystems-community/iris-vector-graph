# Implementation Plan: Community Detection in ObjectScript (Communities.cls)

**Branch**: `182-communities-objectscript` | **Spec**: [spec.md](spec.md)

## Technical Context

**Language**: ObjectScript (IRIS 2024.1+), with Python test harness
**Storage**: read-only over existing `^NKG` integer-index global (no new globals/tables)
**Dependencies**: none new — pure ObjectScript, no `%AI.*`, no embedded Python, no external libs
**Test surface**: `tests/e2e/test_communities_e2e.py` (Cypher path) + `networkx` reference in tests
**Container**: `ivg-iris` (community 2025.1) via `scripts/test-container.sh`

## NKG Global Read Patterns (reference)

```
^NKG("$NI", nodeId) = idx          ; node-id → integer index
^NKG("$ND", idx) = nodeId          ; integer index → node-id
^NKG("$meta","nodeCount") = N      ; total node count
^NKG(-1, srcIdx, negPredIdx, dstIdx) = weight   ; outbound adjacency
^NKG(-2, dstIdx, negPredIdx, srcIdx) = weight   ; inbound adjacency
^NKG(-3, srcIdx)                   ; outbound-degree root (source nodes)
```

To enumerate all neighbors of `vIdx` (predicate-agnostic):
- outbound: `$Order(^NKG(-1, vIdx, negP))` then `$Order(^NKG(-1, vIdx, negP, dstIdx))`
- inbound:  `$Order(^NKG(-2, vIdx, negP))` then `$Order(^NKG(-2, vIdx, negP, srcIdx))`
- symmetrized neighbor set = union of outbound dst + inbound src.

This is identical to the BFS loops already in `ClosenessGlobal` / `BetweennessWorker`, so the patterns are proven.

## Architecture Decisions

### AD-1: One class, four ClassMethods, JSON string return
Mirror `Graph.KG.Centrality` / `NKGAccel` exactly: pure ObjectScript ClassMethods returning `"OK:[...json...]"` or `"ERROR:..."`. The SQL functions strip the `OK:` prefix via the existing translator CTE pattern. No new abstractions.

### AD-2: Process-private globals for working state
Use `^||cc*` process-private globals for adjacency snapshots, queues, component stacks, and bucket sorts — same pattern as `BetweennessWorker`'s `^||bw*`. Kill at method entry and exit.

### AD-3: Build a symmetrized neighbor adjacency once per call (for triangle/kcore/leiden)
Walk `^NKG(-1,...)` + `^NKG(-2,...)` once, materialize `^||ccAdj(idx, neighborIdx)=1` (dedup, skip self-loops). SCC uses the directed `^NKG(-1)` adjacency directly (no symmetrization).

### AD-4: Sort + topK + contiguous IDs in ObjectScript (corrected by analyze)
The Cypher CALL path (`CALL ivg.leiden ... → kg_Leiden SQL function → LeidenJson → JSON_TABLE`) has **NO Python post-processing** (IRIS SQL design rule #1). Therefore the ObjectScript `*Json` methods MUST themselves: (a) assign contiguous community/component IDs `0..K-1` sorted by descending group size, and (b) emit nodes in a deterministic order. `topK` truncation, if done in ObjectScript, MUST use an explicit emitted counter AFTER sorting — never the `$Length(json,",")` pattern (the closeness bug just fixed). The Python `_*_lazykg` wrappers independently apply the same sort for the Python API surface, so both surfaces agree.

### AD-5: Leiden is a spike-gated P3
Implement triangle/scc/kcore first (deterministic, exact-verifiable). Then time-box a Leiden spike. Decision gate per FR-012:
- **Spike target**: greedy modularity local-moving (one level) over symmetrized adjacency, CPM/modularity quality. If ARI > 0.75 on karate → ship it.
- **If spike fails**: keep `kg_Leiden` → `LeidenJson` returning a documented greedy-modularity result, OR keep only the Leiden Cypher test xfail with accurate reason. The three deterministic algos ship regardless.

## Algorithm Notes

### TriangleCount (FR-002)
For each node u: triangles(u) = |{(v,w) : v,w ∈ N(u), v<w, w ∈ N(v)}|, N = symmetrized neighbors. LCC(u) = 2·triangles(u) / (deg(u)·(deg(u)-1)), 0 if deg < 2. Matches `networkx.triangles(networkx.Graph(G))`.

### SCC (FR-003)
Iterative Tarjan over directed `^NKG(-1)`: explicit work-stack of `(node, neighborIterPos)` frames in `^||ccTarjanStack`; `^||ccIndex`, `^||ccLow`, `^||ccOnStack`, `^||ccSccStack`. Avoids ObjectScript recursion depth limits. Exact set-equality with networkx.

### KCore (FR-004)
Batagelj-Zaversnik bucket sort over symmetrized adjacency: compute degrees, bucket nodes by degree, repeatedly remove min-degree node, decrement neighbors' effective degree, coreness = degree at removal. O(V+E). Exact per-node match with `networkx.core_number`.

### Leiden (FR-005, spike)
Symmetrized adjacency. Modularity (gamma=1.0) or CPM (gamma≠1.0). Local-moving phase: for each node, move to the neighboring community giving max modularity gain; iterate to convergence or `maxLevels`. Refinement + aggregation are the hard parts — spike decides depth.

## Constitution Check

- **No external network/filing**: pure local ObjectScript + tests. PASS.
- **Test-first**: e2e Cypher tests already exist (xfail); un-xfail as each algo lands. PASS.
- **No new deps**: pure ObjectScript. PASS.
- **IRIS SQL design rules**: no Python post-processing required for correctness (sort/slice is ergonomic, results are correct from ObjectScript). The Cypher CALL → SQL function → JSON_TABLE path already works for centrality. PASS.
- **ObjectScript guardrails**: use `For`/`$Order` loops, `$Number(_,15)` capping for any float accumulation, process-private globals for temp state, `Quit` (not `Return`) inside `For`. Apply objectscript-guardrails checklist before presenting.

## Phases

1. **Setup**: create `iris_src/src/Graph/KG/Communities.cls` skeleton with 4 method stubs returning `"ERROR:not implemented"`; compile.
2. **TriangleCount** (P1): implement + un-xfail `test_cypher_call_ivg_triangle_count`; add Cypher-path parity test.
3. **SCC** (P1): implement + un-xfail `test_cypher_call_ivg_scc`.
4. **KCore** (P2): implement + un-xfail `test_cypher_call_ivg_kcore`.
5. **Leiden spike** (P3): implement local-moving; measure karate ARI; apply FR-012 gate.
6. **Wire + verify**: confirm `schema.py` SQL functions point at `Graph.KG.Communities`; run full community + centrality e2e + unit suite.
