# Feature Specification: Arno Algorithm Dispatch Bugs

**Feature Branch**: `209-arno-dispatch-bugs`
**Created**: 2026-09-01
**Status**: Draft

## Clarifications

### Session 2026-09-01

- Q: When Arno is loaded and `execute_ppr` is called with multiple seeds, which PPR
  method should be used? → A: Route to `ArnoAccel.PPRJson` with the full JSON array;
  supports multi-seed and has its own Rust fast-path with ObjectScript fallback.

## Overview

Three correctness bugs in the Arno acceleration dispatch layer (`iris_sql_store.py`) cause
graph algorithms to silently return wrong results or empty data when Arno is loaded.
All three stem from routing to the wrong ObjectScript class or passing arguments in the
wrong format.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — PPR via Arno returns results (Priority: P1)

A developer calls `engine.execute_ppr(["node_a"], damping=0.85, max_iterations=20)` on a
graph where Arno is loaded. Today, the call is routed to `NKGAccel.PPRJson(seedId)` with
a JSON array string `'["node_a"]'` instead of the plain ID `"node_a"`, causing an IRIS
parsing error that is silently swallowed — the caller gets empty rows and no indication
anything went wrong.

**Why this priority**: PPR is a primary algorithm surface. Silent data loss is a
correctness bug — callers cannot distinguish "no results" from "call failed".

**Independent Test**: Call `execute_ppr(["node_a"], 0.85, 20)` on a graph with known PPR
reachability from `node_a`. Assert result rows are non-empty and contain `node_a`.

**Acceptance Scenarios**:

1. **Given** Arno loaded, `"ppr"` in capabilities, seed node exists, **When**
   `execute_ppr(["node_a"], 0.85, 20)` called, **Then** result contains non-empty rows
   and `result.error` is falsy.
2. **Given** Arno loaded, multi-seed list `["node_a", "node_b"]`, **When**
   `execute_ppr(["node_a", "node_b"], 0.85, 20)` called, **Then** either result contains
   rows (multi-seed supported) or raises `ValueError` with a clear message — never silent
   empty.
3. **Given** Arno NOT loaded, **When** `execute_ppr(["node_a"], 0.85, 20)` called,
   **Then** ObjectScript fallback path executes and returns correct results.

---

### User Story 2 — WCC and CDLP fallback to correct ObjectScript class (Priority: P2)

A developer calls `engine.execute_wcc()` or `engine.execute_cdlp(10)` when Arno is not
loaded (or when `"wcc"`/`"cdlp"` are not in its capabilities). Today, both methods
attempt to call `Graph.KG.PageRank.WCCJson` / `Graph.KG.PageRank.CDLPJson` — methods
that do not exist on that class. IRIS throws `<METHOD DOES NOT EXIST>`, the exception is
swallowed, and the caller gets empty rows.

**Why this priority**: The fallback path is the non-Arno production path. Any deployment
without a loaded `.so` (the majority today) hits this bug on every WCC/CDLP call.

**Independent Test**: With `IVG_DISABLE_ARNO=1`, call `execute_wcc()` and
`execute_cdlp(10)` on a graph with known community structure. Assert non-empty rows.

**Acceptance Scenarios**:

1. **Given** Arno disabled (`IVG_DISABLE_ARNO=1`), graph has nodes and edges, **When**
   `execute_wcc()` called, **Then** result contains component assignments, no error.
2. **Given** Arno disabled, graph has nodes and edges, **When** `execute_cdlp(10)` called,
   **Then** result contains community assignments, no error.
3. **Given** Arno loaded with `"wcc"` in capabilities, **When** `execute_wcc()` called,
   **Then** Arno path executes; if Rust returns error, ObjectScript fallback runs — result
   never empty due to a missing-method crash.

---

### User Story 3 — PageRank fallback routes to correct method (Priority: P2)

A developer calls `engine.execute_pagerank(0.85, 20)` when Arno is not loaded. Today,
the fallback calls `Graph.KG.PageRank.RunJson(damping, maxIter)` — but `RunJson` is a
PPR method that expects `(seedJson, alpha, maxIter, ...)`. The args are mismatched:
`damping` (a float) is passed as `seedJson` (a node list). Results are undefined.

**Why this priority**: PageRank is a core analytics primitive. The fallback must work
correctly on all deployments without Arno.

**Independent Test**: With `IVG_DISABLE_ARNO=1`, call `execute_pagerank(0.85, 20)` on a
graph. Assert result rows are non-empty and each row has a numeric score.

**Acceptance Scenarios**:

1. **Given** Arno disabled, graph has edges, **When** `execute_pagerank(0.85, 20)` called,
   **Then** result rows contain `(node_id, score)` pairs, no error.
2. **Given** Arno loaded with `"pagerank"` in capabilities, **When**
   `execute_pagerank(0.85, 20)` called, **Then** Arno path executes successfully.

---

### Edge Cases

- `execute_ppr` called with empty seed list → `ValueError` before any IRIS call.
- `execute_ppr` called with multi-seed list via Arno path → `ArnoAccel.PPRJson` accepts
  JSON array natively; no fallback required for multi-seed.
- Arno loaded but `^NKG` not populated → algorithms return empty result, `result.error`
  is populated with a human-readable message, not an IRIS exception string.
- Graph with zero nodes → algorithms return empty rows, no crash.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: When `execute_ppr(seed_ids, ...)` takes the Arno path, it MUST route to
  `ArnoAccel.PPRJson(seedJson, damping, maxIter)` passing `json.dumps(seed_ids)` as
  `seedJson`. This supports both single- and multi-seed PPR via the same call and
  matches the method's declared signature.
- **FR-002**: `execute_ppr` MUST NOT route to `NKGAccel.PPRJson` for the dispatch path;
  that method expects a plain single-seed string and is not the correct Arno PPR entry
  point. The `NKGAccel` path is reserved for direct single-node NKG traversal, not
  the `execute_ppr` public API.
- **FR-003**: `execute_wcc()` fallback (non-Arno path) MUST call `Graph.KG.Algorithms.WCCJson`,
  not `Graph.KG.PageRank.WCCJson`.
- **FR-004**: `execute_cdlp()` fallback (non-Arno path) MUST call
  `Graph.KG.Algorithms.CDLPJson`, not `Graph.KG.PageRank.CDLPJson`.
- **FR-005**: `execute_pagerank()` fallback (non-Arno path) MUST call the correct global
  PageRank method with the correct argument signature — `damping` and `max_iterations`
  as numeric parameters, not as a `seedJson` string.
- **FR-006**: All three algorithms (`execute_ppr`, `execute_wcc`, `execute_cdlp`) MUST
  populate `result.error` with a human-readable message when they encounter an IRIS
  exception, instead of swallowing the exception and returning empty rows silently.
- **FR-007**: All fixes MUST be covered by integration tests that run with
  `IVG_DISABLE_ARNO=1` (non-Arno path) and with Arno loaded (Arno path), asserting
  non-empty results on a known graph.

### Key Entities

- **`execute_ppr(seed_ids, damping, max_iterations)`** — dispatches PPR; Arno path MUST
  use `ArnoAccel.PPRJson(seedJson, damping, maxIter)` with `json.dumps(seed_ids)`;
  non-Arno fallback uses `Graph.KG.PageRank.RunJson`.
- **`execute_pagerank(damping, max_iterations)`** — dispatches global PageRank; Arno path
  uses `NKGAccel.PageRankJson`; fallback must use `Graph.KG.PageRank.PageRankGlobalJson`
  (not `RunJson`).
- **`execute_wcc()`** — dispatches WCC; Arno path uses `NKGAccel.WCCJson`; fallback must
  use `Graph.KG.Algorithms.WCCJson`.
- **`execute_cdlp(max_iterations)`** — dispatches CDLP; Arno path uses
  `NKGAccel.CDLPJson`; fallback must use `Graph.KG.Algorithms.CDLPJson`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: `execute_ppr(["node"], 0.85, 20)` on a seeded graph with Arno loaded returns
  at least one scored result row — zero failures across 100 consecutive calls.
- **SC-002**: `execute_wcc()` and `execute_cdlp(10)` with `IVG_DISABLE_ARNO=1` on a
  connected graph return non-empty component/community assignments — zero
  `<METHOD DOES NOT EXIST>` errors.
- **SC-003**: `execute_pagerank(0.85, 20)` with `IVG_DISABLE_ARNO=1` returns scored nodes
  on any graph with at least one edge — result rows non-empty, no argument-mismatch error.
- **SC-004**: All three bugs covered by integration tests that pass in both Arno-loaded
  and Arno-disabled configurations with zero failures.

## Assumptions

- `Graph.KG.Algorithms` is already compiled and available in the enterprise container;
  no new ObjectScript classes need to be written for the fallback fix.
- `Graph.KG.PageRank.PageRankGlobalJson(damping, maxIter)` is the correct global PageRank
  method for the non-Arno fallback — confirmed from `PageRank.cls`.
- `ArnoAccel.PPRJson(seedJson, damping, maxIter)` accepts a JSON array of seed IDs and is
  the correct Arno dispatch target when multiple seeds are provided (confirmed from
  `ArnoAccel.cls:133`).
- `ArnoAccel.PPRJson` is the canonical Arno dispatch target for `execute_ppr` regardless
  of seed count. `NKGAccel.PPRJson` is a single-node NKG traversal helper — not the
  `execute_ppr` dispatch target.
- No public API signature changes to `execute_ppr`, `execute_pagerank`, `execute_wcc`, or
  `execute_cdlp` — only internal dispatch routing is fixed.
