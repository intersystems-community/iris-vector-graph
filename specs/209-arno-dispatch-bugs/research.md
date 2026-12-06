# Research: Arno Algorithm Dispatch Bugs (Spec 209)

All decisions grounded directly in source files — no external research required.

## Decision 1: PPR Arno dispatch target

**Decision**: Route `execute_ppr` Arno path to `ArnoAccel.PPRJson(seedJson, damping,
maxIter)` — not `NKGAccel.PPRJson(seedId)`.

**Rationale**: Verified in `iris_src/src/Graph/KG/ArnoAccel.cls:133` — `ArnoAccel.PPRJson`
accepts a JSON array string as `seedJson`, calls Rust `kg_ppr_global`, and has its own
ObjectScript fallback to `PageRank.RunJson`. `NKGAccel.PPRJson` (`NKGAccel.cls:174`) takes
a plain `seedId As %String` — a single node ID. Passing `json.dumps(["node"])` to it
causes `%Exception.General Parsing error` (confirmed by test run 2026-09-01).

**Alternatives considered**: Extract `seed_ids[0]` and pass to `NKGAccel.PPRJson` —
rejected because it silently discards seeds when `len(seed_ids) > 1`.

## Decision 2: WCC/CDLP fallback class

**Decision**: Route `execute_wcc` and `execute_cdlp` non-Arno fallback to
`Graph.KG.Algorithms.WCCJson` / `Graph.KG.Algorithms.CDLPJson`.

**Rationale**: Verified in `iris_src/src/Graph/KG/Algorithms.cls:6,85` — both methods
exist there with the correct signatures. `Graph.KG.PageRank` (current target) has only
`RunJson` and `PageRankGlobalJson` — `<METHOD DOES NOT EXIST>` confirmed by test run.

**Alternatives considered**: Add `WCCJson`/`CDLPJson` to `Graph.KG.PageRank` — rejected;
unnecessary ObjectScript change when the correct class already exists.

## Decision 3: PageRank fallback method

**Decision**: Route `execute_pagerank` non-Arno fallback to
`Graph.KG.PageRank.PageRankGlobalJson(damping, maxIter)`.

**Rationale**: Verified in `iris_src/src/Graph/KG/PageRank.cls:133` —
`PageRankGlobalJson(damping As %Double, maxIter As %Integer)` has the correct signature
for a global (non-seeded) PageRank run. Current target `RunJson` is a PPR method:
`RunJson(seedJson As %String, alpha, maxIter, ...)` — first arg is a seed node list,
not a damping factor.

**Alternatives considered**: None — `PageRankGlobalJson` is the only global PageRank
method on that class.

## Verified class/method inventory

| Method called | Class | Signature | Status |
|---|---|---|---|
| `PPRJson` | `Graph.KG.ArnoAccel` | `(seedJson, damping, maxIter)` | Correct target for execute_ppr Arno path |
| `PPRJson` | `Graph.KG.NKGAccel` | `(seedId, alpha, maxIter)` | Single-node only — NOT execute_ppr target |
| `WCCJson` | `Graph.KG.Algorithms` | `(maxIter)` | Correct fallback for execute_wcc |
| `CDLPJson` | `Graph.KG.Algorithms` | `(maxIter)` | Correct fallback for execute_cdlp |
| `PageRankGlobalJson` | `Graph.KG.PageRank` | `(damping, maxIter)` | Correct fallback for execute_pagerank |
| `RunJson` | `Graph.KG.PageRank` | `(seedJson, alpha, maxIter, ...)` | PPR only — NOT pagerank fallback |
| `WCCJson` | `Graph.KG.PageRank` | — | Does NOT exist — current broken target |
| `CDLPJson` | `Graph.KG.PageRank` | — | Does NOT exist — current broken target |
