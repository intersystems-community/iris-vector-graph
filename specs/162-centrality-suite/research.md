# Research: Centrality Suite (Spec 162)

**Date**: 2026-05-27 | **For**: `specs/162-centrality-suite/plan.md`

---

## R1: Brandes' Algorithm in Pure ObjectScript over `^KG`

**Decision**: Implement Brandes 2001 with the following ObjectScript-native data structures:
- Forward BFS uses **layer-by-layer expansion** (mirrors `Traversal.TraverseWithPredicateFast`) but additionally captures `σ(v)` (shortest-path count) and `π(v)` (predecessors) per node.
- Reverse pass walks an **explicit BFS-order stack** stored in `^||BC.stack(idx) = node_id` (push during forward pass, decrement-iterate during reverse).
- All accumulators in process-private globals; `^KG` is read-only during a Brandes run.

**Storage layout** (process-private):
```
^||BC.bc(v)           = float    # accumulating BC score across sources
^||BC.dist(v)         = int      # distance from current source (per-source, killed between sources)
^||BC.sigma(v)        = int      # shortest-path count to v from current source
^||BC.preds(v, p)     = ""       # predecessors of v on shortest paths (set semantics)
^||BC.stack(idx)      = node_id  # BFS-order push stack (idx ascending = breadth order)
^||BC.stackTop        = int      # current top index (after each push)
^||BC.delta(v)        = float    # dependency δ(v) during reverse pass
^||BC.budgetCount     = int      # running estimate of preds subscript count for memBudget check
```

**Forward BFS pseudocode** (per source `s`):
```
Kill ^||BC.dist, ^||BC.sigma, ^||BC.preds, ^||BC.stack, ^||BC.delta
Set ^||BC.stackTop = 0
Set ^||BC.dist(s) = 0
Set ^||BC.sigma(s) = 1
Set frontier(s) = ""
Set hop = 0
While $Data(frontier) {
    Set ^||BC.stackTop = ^||BC.stackTop + 1
    Set ^||BC.stack(^||BC.stackTop) = <pop frontier into stack in ANY order — order within layer doesn't matter for correctness>
    Kill nextFrontier
    Set v = ""
    For { Set v = $Order(frontier(v))   Quit:v=""
        // Walk ^KG("out",0,v,p,o) (or "in" based on direction)
        Set p = ""
        For { Set p = $Order(^KG("out", 0, v, p))   Quit:p=""
            Set w = ""
            For { Set w = $Order(^KG("out", 0, v, p, w))   Quit:w=""
                If '$Data(^||BC.dist(w)) {
                    Set ^||BC.dist(w) = hop + 1
                    Set ^||BC.sigma(w) = ^||BC.sigma(v)
                    Set ^||BC.preds(w, v) = ""
                    Set ^||BC.budgetCount = ^||BC.budgetCount + 1
                    Set nextFrontier(w) = ""
                } ElseIf ^||BC.dist(w) = (hop + 1) {
                    Set ^||BC.sigma(w) = ^||BC.sigma(w) + ^||BC.sigma(v)
                    Set ^||BC.preds(w, v) = ""
                    Set ^||BC.budgetCount = ^||BC.budgetCount + 1
                }
            }
        }
    }
    // Memory budget check
    If ^||BC.budgetCount > (memBudgetMB * 10485) {  // ~100 bytes/subscript estimate
        Kill ^||BC (everything per-source)
        Set ^IVG.warnings("centrality", $H, s) = "BC mem budget exceeded for source"
        Set skippedSources = skippedSources + 1
        Continue  // skip to next source
    }
    Set hop = hop + 1
    Kill frontier   Merge frontier = nextFrontier
}
```

Note: forward pass pushes nodes to stack as they're added to nextFrontier (not as they're
popped). This guarantees stack order = BFS order, which is what reverse pass needs.

**Reverse pass** (Brandes' dependency accumulation):
```
For idx = ^||BC.stackTop:-1:1 {
    Set w = ^||BC.stack(idx)
    Set v = ""
    For { Set v = $Order(^||BC.preds(w, v))   Quit:v=""
        Set ^||BC.delta(v) = $Get(^||BC.delta(v), 0) + (^||BC.sigma(v) / ^||BC.sigma(w)) * (1 + $Get(^||BC.delta(w), 0))
    }
    If w '= s {
        Set ^||BC.bc(w) = $Get(^||BC.bc(w), 0) + ^||BC.delta(w)
    }
}
```

**Rationale**:
1. Layer-by-layer BFS with predecessor capture matches Brandes' canonical implementation
   (cf. networkx `_single_source_shortest_path_basic`).
2. Process-private globals avoid `^KG` writes — algorithm is pure read; matches Principle V.
3. `^||BC.stack(idx)` with `^||BC.stackTop` is the cleanest IRIS pattern for a stack — `$Order` with a counter, not a recursive structure.
4. Memory budget check after each forward pass, not per-edge — keeps the hot loop tight.
   `memBudgetMB * 10485` constant comes from rough 100 bytes/subscript estimate (10485 ≈ 1MB/100).
5. Disconnected nodes: if `s` cannot reach `v`, `^||BC.dist(v)` is never set, so `v` never enters the stack and contributes nothing to BC. Correct by construction.

**Sampling (Brandes-Pich)**: when `sampleSize > 0`, instead of iterating all nodes as
sources, randomly select `sampleSize` sources via `$Random(nodeCount)`. After accumulation,
multiply each `^||BC.bc(v)` by `nodeCount / sampleSize` to get an unbiased estimator.
Cost drops from O(V·E) to O(sampleSize·E).

**Memory budget reality check**:
- Process-private globals are limited by IRIS process memory (default ~256MB on community).
- 256MB budget ≈ 2.6M subscripts at 100 bytes each.
- For a graph with avg degree 10, a single source's `^||BC.preds` has at most `n_reachable * avg_degree` ≈ 100K * 10 = 1M subscripts. Fits comfortably for graphs ≤100K nodes.
- For graphs >100K nodes, exact Betweenness should use `sampleSize > 0`. Memory budget catches the pathological cases (high-degree hubs with millions of predecessors).

**Direction handling**:
- `direction="out"`: forward BFS walks `^KG("out", 0, v, p, w)`
- `direction="in"`: forward BFS walks `^KG("in", 0, v, p, w)` (predecessors become successors)
- `direction="both"`: forward BFS walks both globals (union); algorithm semantics match GDS UNDIRECTED orientation

**Alternatives considered**:
- **Use Rust callout via `arno`**: rejected for v1 — adds Rust dependency, Brandes pseudocode in pure ObjectScript is well-understood, Rust port is a future optimization (parallel to spec 094).
- **Recursive ObjectScript**: rejected — IRIS recursion has frame-stack limits at deep BFS depth.
- **Materialize BFS results to SQL temp table**: rejected — process-private globals are 10× faster for this access pattern.
- **Reverse BFS instead of stack**: rejected — Brandes specifically requires nodes processed deepest-first by BFS distance, which the stack gives us; reverse-BFS would require a second BFS pass.

---

## R2: Neo4j GDS Centrality Conventions for Drop-In Compatibility

**Decision**: Match GDS parameter names where reasonable, but prefer IVG-native conventions
where they conflict. Result column name: `node` (string node_id), `score` (float),
optional `degree` (int) for Degree Centrality only.

**Comparison table**:

| Algorithm | GDS param | GDS default | IVG spec 162 | Notes |
|---|---|---|---|---|
| **Degree** | `orientation` | `NATURAL` | `direction="out"` | IVG uses string match (out/in/both) — matches BFS convention |
| Degree | (no `topK` in GDS stream) | unlimited | `topK=10000` | IVG cap protects JSON size; GDS streams unbounded |
| **Betweenness** | `samplingSize` | n (full graph) | `sampleSize=0` | IVG uses 0 for "exact"; GDS uses node-count |
| Betweenness | `samplingSeed` | None | (not in v1) | Sampling seed is randomization control; IVG uses `$Random` — non-reproducible. **Future enhancement** |
| Betweenness | `relationshipWeightProperty` | None | (not in v1, FR-029) | Weighted variant Phase 2 |
| **Closeness** | `useWasserman` | false | `formula="harmonic"` (default) or `"classical"` | GDS calls Wasserman-Faust formula "useWasserman=true"; IVG uses harmonic by default per Q3 clarification |
| Closeness | `relationshipWeightProperty` | None | (not in v1) | Weighted Phase 2 |
| **Eigenvector** | `maxIterations` | 20 | `maxIter=30` | IVG default higher (no damping = slower convergence) |
| Eigenvector | `tolerance` | 1e-7 | `tol=1e-6` | Relaxed slightly to compensate for accumulated FP error in pure-ObjectScript arithmetic |
| Eigenvector | `scaler` | NONE | (L2 normalize each step) | IVG always L2-normalizes; matches networkx `eigenvector_centrality_numpy` |
| Eigenvector | `sourceNodes` | empty | (not in v1) | "Personalized eigenvector" with seeds = future PR |

**Result column convention**:
- GDS stream mode yields: `nodeId` (Long internal ID), `score` (Double)
- networkx returns: dict `{node_id_str: score_float}`
- IVG yields: `node` (string node_id, matching existing `ivg.ppr` and `ivg.retrieve`), `score` (float)
- Degree Centrality additionally yields `degree` (int raw count)

**Disconnected component handling**:
- networkx classical Closeness: returns 0 for any node not connected to all others (matches GDS `useWasserman=false` default)
- networkx harmonic Closeness: sums reciprocal distances over reachable nodes only — robust
- GDS Closeness: same — `useWasserman=true` for harmonic
- **IVG choice**: harmonic by default (FR-004), matches GDS `useWasserman=true` semantics

**Eigenvector vs PageRank semantic check**:
- PageRank with `α=1.0` and uniform initial vector ≠ Eigenvector exactly. PageRank still has the teleport term `(1-α)*teleport`; with `α=1.0` that term is 0, so it does collapse to pure power iteration over `M = D^-1 A` (column-stochastic adjacency).
- Eigenvector centrality is the principal eigenvector of `A` (raw adjacency) — different matrix.
- networkx `eigenvector_centrality_numpy` uses raw adjacency `A`, not `M`. We will match networkx.
- **Implementation note**: Eigenvector iteration is `x' = A·x` then L2-normalize, NOT `x' = (αM·x + (1-α)e/n)`. This means we **cannot** simply call `PageRankGlobalJson(damping=1.0)` — we need a separate iteration loop. Spec is updated: Eigenvector reuses `PageRank.cls` *structure* (the For/While/Kill/Merge pattern), not the math.

**Alternatives considered**:
- **Use `nodeId` instead of `node` to match GDS exactly**: rejected — IVG's `ivg.ppr`, `ivg.retrieve`, and other procedures all yield `node`. Consistency within IVG > drop-in compat with GDS.
- **Match GDS default `tolerance=1e-7`**: rejected — IRIS double precision is 14 digits; with 30 iterations of accumulated multiplication, a 1e-7 tolerance can fail to converge on float-noise alone. 1e-6 is safe and gives same ranking quality.
- **Default `maxIterations=20` to match GDS**: rejected — without damping, eigenvector takes longer to converge in disconnected graphs. 30 is a safe upper bound; early termination kicks in for well-conditioned graphs.

---

## R3: Progress Callback Pattern Compatible with Process-Private Globals

**Decision**: Use **inline callback between sources** (no thread, no JOB), matching the
existing IVG pattern in `embed_nodes`, `embed_edges`, `bulk_create_edges`. The Python
wrapper does **not** poll a global — it controls the loop driver itself.

**Architecture** (revised from initial spec):

The spec originally proposed a daemon thread polling `^||CENT.progress` while ObjectScript
runs. **This won't work** because:
1. `^||CENT` is process-private — only the IRIS process executing the ClassMethod sees it
2. A separate Python thread would need a separate IRIS connection — that connection's
   process cannot read the first connection's process-private global
3. JOB-spawning a worker process could write to a regular `^IVG.progress(<jobid>)`, but
   adds significant complexity (job lifecycle, cleanup, security)

**Better pattern**: drive the iteration loop from **Python**, calling ObjectScript per-source
or per-batch. This matches `embed_nodes(progress_callback=...)` exactly:

```python
def betweenness_centrality(
    self,
    sample_size: int = 0,
    direction: str = "out",
    max_hops: int = 0,
    top_k: int = 10000,
    mem_budget_mb: int = 256,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]:
    if progress_callback is None:
        # Single ObjectScript call — no progress reporting
        return self._store.execute_betweenness(sample_size, direction, max_hops, top_k, mem_budget_mb)
    
    # Progress mode: drive per-source iteration from Python
    # 1. Get source list (sample if sample_size > 0)
    sources = self._get_centrality_sources(sample_size)
    n_total = len(sources)
    
    # 2. Initialize per-source accumulator on IRIS side
    self._call_classmethod("Graph.KG.Centrality", "BetweennessInit", direction, mem_budget_mb)
    
    try:
        for i, source in enumerate(sources):
            # 3. Process one source (forward BFS + reverse pass)
            self._call_classmethod("Graph.KG.Centrality", "BetweennessProcessSource", source, max_hops)
            progress_callback(i + 1, n_total)
        
        # 4. Finalize: sort, top_k, JSON return
        return self._call_classmethod("Graph.KG.Centrality", "BetweennessFinalize", top_k, sample_size, n_total)
    finally:
        # 5. Cleanup on success or failure
        self._call_classmethod("Graph.KG.Centrality", "BetweennessCleanup")
```

**Implication for ObjectScript design**: split each algorithm into 4 methods when progress
is needed:
- `<Algo>Init(...)` — set up `^||BC.bc`, params, etc.
- `<Algo>ProcessSource(source, ...)` — one source's worth of work
- `<Algo>Finalize(topK, ...)` — sort, format JSON, return result
- `<Algo>Cleanup()` — kill process-private globals

For the simple `<Algo>Json(...)` no-progress path, retain a single classmethod that does
all four phases inline (still calls the helpers internally).

**Process-private global lifetime concern**: process-private globals are scoped to the
IRIS process. If `engine` uses a single connection (typical), all classmethod calls land
in the same process, so `^||BC.*` survives across calls. If `engine` uses connection
pooling (`cypher_api.py` does for Bolt), this breaks — the pool may give each call a
different connection/process. **Mitigation**: explicitly require all four phases run on
the same connection. The `IRISGraphStore.execute_betweenness` method holds the connection
for the duration of the iteration.

**Existing IVG callback signature** (from grep on `engine.py`):
- `embed_nodes`: `progress_callback(n_done, n_to_embed)` — current/total
- `embed_edges`: `progress_callback(n_done, n_to_embed)` — current/total
- `bulk_create_edges`: `progress_callback(n_done, total_count)` — current/total
- `load_obo`: `progress_callback(n_nodes, n_edges)` — running counts (different — emit at intervals)

IVG's standard signature is `progress_callback(current, total)`. Spec 162 will match.
For `eigenvector_centrality`, `current` = iteration done, `total` = `max_iter`.

**Alternatives considered**:
- **Daemon thread polling `^||CENT.progress`**: rejected — process-private globals not visible across connections.
- **JOB-spawned worker writing to `^IVG.progress(<jobid>)`**: rejected — adds job lifecycle complexity, security setup (JOB needs explicit grant on community IRIS), no current IVG precedent. Defer to a future spec if multi-process becomes important.
- **No progress at all (mark FR-022 deferred)**: rejected — long-running ops without progress UX is bad and consumer sessions will request it. Inline-driven loop is simple enough to ship in v1.
- **ObjectScript `WRITE` to a callback predicate**: rejected — IRIS WRITE goes to device, not Python. Would require %Net stream plumbing; massive overkill.

---

## Summary

| Question | Decision | Spec impact |
|---|---|---|
| R1: Brandes' algorithm structure | Layer-by-layer BFS + explicit `^||BC.stack` + reverse pass on stack | FR-003 unchanged; data-model.md must specify `^||BC.*` layout |
| R2: GDS conventions to match | `direction` (not `orientation`); `node` column (not `nodeId`); harmonic Closeness default; separate Eigenvector loop (not PageRank with α=1) | FR-005 refined: "Eigenvector reuses PageRank.cls *structure*, not the math — separate iteration loop computes A·x then L2-normalizes" |
| R3: Progress callback pattern | Inline Python-driven loop calling ObjectScript per-source; no daemon thread, no JOB | **FR-022 needs revision**: drop "spawns daemon thread polling `^||CENT.progress` global"; replace with "Python wrapper iterates per-source, calling Graph.KG.Centrality.BetweennessProcessSource with callback fired between sources" |

**Spec revision required**: FR-022 must be updated to reflect the inline-loop pattern.
This is recorded in the plan and will be applied to spec.md as part of Phase 1 design
(spec is the source of truth, plan defers to spec on contract-level decisions).
