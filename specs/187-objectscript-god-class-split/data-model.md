# Phase 1 Data Model — Class/Method Decomposition

For a code-restructure feature the "entities" are classes and their method clusters.
Line numbers are from the current source (2026-05-31); **T1 must re-verify** ranges and
every `Private` helper's call sites before moving.

## Entity: `Graph.KG.NKGAccel` (1,629 lines, 37 ClassMethods) → facade + 4 superclasses

### NKGAccel.Loader  (loader / cache / capability)
UseNKG, ResetCache, Load, Unload, IsLoaded, InvalidateAdjCache, WarmAdjCache,
CacheNKGAdj `[Private]`, Capabilities, BuildNKGRust, GetFirstNKGNode

### NKGAccel.Adjacency  (adjacency export + chunked I/O)
ExportAdjacency, ExportAdjacencyNKG `[Private]`, ExportAdjacencyKG `[Private]`,
ExportAdjacencyFromSeed `[Private]`, ExportAdjacencyWithPreds `[Private]`,
StoreLargeOut `[Private]`, ReadLargeOutChunk, ReadKHopResults

### NKGAccel.Traversal  (k-hop / PPR / walks / BFS / shortest-path / counts)
KHopNeighbors, KHopNeighborsSorted, KHopJson, PPRNative, PPRJson, RandomWalkJson,
BFSJson, ShortestPathNKG, CountDistinctKHop, Build2HopExact
> ⚠ `KHopNeighborsSorted` contains a column-1 label `KHSDone` (Goto target, line 353).
> Move verbatim — labels are valid inside ClassMethod bodies.

### NKGAccel.Centrality  (closeness / eigenvector / betweenness + parallel workers)
ClosenessGlobal, EigenvectorGlobal, BetweennessGlobal, BetweennessWorker,
BetweennessGlobalParallel, BuildBitAdj `[Private]`, BetweennessNeighborhood,
BetweennessNeighborhoodOS `[Private]`

### NKGAccel  (facade)
`Class Graph.KG.NKGAccel Extends (%RegisteredObject, Graph.KG.NKGAccel.Loader, Graph.KG.NKGAccel.Adjacency, Graph.KG.NKGAccel.Traversal, Graph.KG.NKGAccel.Centrality)` — no own methods.

## Entity: `Graph.KG.Traversal` (1,302 lines, 40 ClassMethods) → facade + 4 superclasses

### Traversal.Build  (graph/index build + counts)
BuildKG, InitNKGSkeleton, NKGEdgeCount, NKGNodeCount, BuildNKG, BackfillDegp,
Build2HopStats, Build2HopExactStats, KGEdgeCount, NKGPopulated

### Traversal.BFS  (BFS variants + frontier traversal helpers + chunk readers)
BFS, BFSFast, BFSJSON, BFSFastJson, BFSFastJsonChunked, BFSFastJsonSorted,
BFSFastCountDistinct, ReadBFSChunk, ReadBFSResults, ReadBFSPage,
TraverseWithPredicate `[Private]`, TraverseAllPredicates `[Private]`,
TraverseWithPredicateFast `[Private]`, TraverseAllPredicatesFast `[Private]`,
TraverseWithPredicateFastInbound `[Private]`, TraverseAllPredicatesFastInbound `[Private]`,
TraverseWithPredicatePy `[Private, Language=python]`
> ⚠ Heavy `^||frontier`/`^||seen` process-private global use across these — process-scoped,
> survives the split. The `Language=python` helper keeps its keywords (bridge rule).

### Traversal.Paths  (shortest path / Dijkstra / SQL proc)
ShortestPathJson, BuildPaths `[Private]`, DFSPaths `[Private]`, BacktrackPath `[Private]`,
DijkstraJson, DijkstraBacktrack `[Private]`, DijkstraProc `[SqlProc, SqlName=DijkstraPath]`
> ⚠ `DijkstraProc` SQL projection — verify `Graph_KG.DijkstraPath(...)` resolves post-move (SC-5).

### Traversal.KHop  (1-hop / 2-hop neighbor counts + ids)
KHopCount, KHopNeighborIds, KHop2Count, KHop2NeighborIds, KHop2CountFast, KHop2CountExact

### Traversal  (facade)
`Class Graph.KG.Traversal Extends (%RegisteredObject, Graph.KG.Traversal.Build, Graph.KG.Traversal.BFS, Graph.KG.Traversal.Paths, Graph.KG.Traversal.KHop) [ SqlSchemaName = Graph_KG ]`
> Keep `SqlSchemaName = Graph_KG` on the facade (and/or on Traversal.Paths) so DijkstraPath projects.

## Cross-cluster reference risk (verify in T1/T4 via compiler)

Any method calling a `..PrivateHelper()` now in a different cluster still resolves via the
shared inheritance graph — but each such call must compile. Known intra-class private
calls to check: BFS facade methods → `Traverse*` helpers (same cluster, safe);
ShortestPathJson → BuildPaths/DFSPaths/BacktrackPath (same cluster, safe);
Centrality BetweennessGlobal → BuildBitAdj/BetweennessNeighborhoodOS (same cluster, safe).
Most private helpers cluster naturally with their public callers → low cross-cluster risk.

## Invariants (must hold post-split)
- Total ClassMethods across facade+superclasses == original count (37 / 40). None dropped/dup'd.
- Each moved method byte-identical to original (signature, body, keywords, decorators).
- Facade ≤ 100 lines; every superclass ≤ 800 lines.
- All `^KG`/`^NKG`/`^ArnoKG` global references unchanged.
