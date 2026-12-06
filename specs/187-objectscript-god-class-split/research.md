# Phase 0 Research — ObjectScript God-Class Split (FR-008)

All items resolved; no NEEDS CLARIFICATION remain.

## R1 — Decomposition mechanism: multiple inheritance vs delegation

**Decision:** ObjectScript **multiple inheritance**. Each god class becomes a facade
that `Extends (%RegisteredObject, <cluster1>, <cluster2>, ...)`.

**Rationale:**
- Idiomatic in this codebase — verified: `Graph.KG.Service Extends (%RegisteredObject, %CSP.REST)`.
- Resolution is by inheritance, so all `##class(Graph.KG.NKGAccel).Method()` and
  Python `classMethodValue("Graph.KG.NKGAccel","Method")` callers keep working with
  **zero edits and zero forwarding stubs**.
- Member-resolution order is left-to-right (primary superclass first); controllable via
  the `Inheritance` class keyword if a name clash arises (none expected — method names
  are unique across clusters).

**Alternatives considered:**
- *Delegation facade* (god class keeps method names, each forwards to a helper class):
  rejected — requires 77 hand-written forwarding methods, high transcription risk, and
  adds a call-indirection layer for no benefit.
- *Rename callers to point at split classes*: rejected — breaks Principle II
  (compatibility) and touches 7 caller `.cls` + ~42 Python call sites.

**Correction logged:** an earlier draft asserted "ObjectScript has no mixins." That is
false — multiple inheritance is the mixin mechanism. Tom flagged it; corrected here and
in the spec.

## R2 — Verbatim relocation technique

**Decision:** Deterministic source-slicing: locate each `ClassMethod`/`Method` by its
header line, capture through its matching closing brace, move the exact text block, then
**byte-diff each moved method against the original**.

**Rationale:** spec-186 hard lesson — a delegated LLM "move" silently rewrote
`_execute_parsed` (broke param unwrap) and 10 other methods. Mechanical slicing removes
that risk. No ObjectScript AST library is available locally, so brace-matching + diff is
the pragmatic equivalent of the AST source-slicing used for the Python mixins.

**Alternatives considered:** LLM copy (rejected — proven unsafe); IRIS-side class
export/manipulation APIs (rejected — overkill, the source is the source of truth).

## R3 — SqlProc and Language=python edge cases

**Decision:** Keep keywords verbatim on the moved methods. After moving
`Traversal.DijkstraProc [SqlProc, SqlName=DijkstraPath]` into `Traversal.Paths`, verify
`SELECT ... FROM Graph_KG.DijkstraPath(...)` still resolves (SC-5). If SQL projection
binds to the `SqlSchemaName`-bearing class, either (a) set `SqlSchemaName = Graph_KG` on
`Traversal.Paths`, or (b) leave `DijkstraProc` on the `Traversal` facade.
`TraverseWithPredicatePy [Private, Language=python]` keeps its keywords (AGENTS.md bridge
rule: SQL-function-path only, never the external bridge).

**Rationale:** SQL projection and embedded-Python dispatch are keyword-driven; preserving
keywords preserves behavior. Verification is cheap (one SQL call).

## R4 — Class vs package namespace coexistence

**Open → resolve in T1.** Need to confirm IRIS permits class `Graph.KG.NKGAccel` to
coexist with a package `Graph.KG.NKGAccel.*` (sub-classes `.Loader`, `.Centrality`).
**Fallback:** sibling naming `Graph.KG.NKGAccelLoader`, `Graph.KG.NKGAccelCentrality`,
etc. (no namespace nesting). Decision recorded in data-model.md once verified on the
live container.

## R5 — Authoritative method inventory source

**Decision:** Use `rg '^ClassMethod' iris_src/src/Graph/KG/{NKGAccel,Traversal}.cls`
(37 and 40 methods) as the authoritative list — NOT codebase-memory-mcp.

**Rationale:** the graph under-reports `DEFINES_METHOD` edges for these classes (10/37
for NKGAccel, 20/40 for Traversal — all Method *nodes* exist but ~half are unlinked from
their Class). Documented in `codebase-memory-findings.md` and reported to Tom. Using the
graph to enumerate methods would silently drop ~half the split work.

## R6 — Behavior-preservation oracle

**Decision:** Three gates, fast→slow:
1. **Compiler** (inner, seconds): `scripts/test-container.sh compile-all` after each
   class move — catches cross-cluster private-call resolution + SqlProc issues.
2. **Resolution test** (SC-3) + **DijkstraPath SQL** (SC-5): assert all 42 Python-called
   method names resolve on the facades and the SQL function executes.
3. **E2E** (outer): `test_centrality_e2e.py` + `test_communities_e2e.py` must stay at the
   spec-186 baseline (3 pre-existing closeness fails, nothing new).

**Rationale:** mirrors the spec-186 tiered gating (343 fast translator tests → e2e). The
compiler is the ObjectScript analog of the fast unit net.

## R4 RESOLVED (2026-06-01)
Nested namespace WORKS: `Graph.KG.Traversal.Probe` compiles + runs (Ping->pong) while class `Graph.KG.Traversal` exists. Use nested layout `Graph.KG.{Traversal,NKGAccel}.{Cluster}`. No sibling-name fallback needed.

## CRITICAL IMPLEMENTATION FINDING (2026-06-01, during T015)
**Pure multiple-inheritance facade is NON-VIABLE for the legacy class names.** The %SYS.DBSRV Native-API bridge (classMethodValue, used by all 21+ Python callers) does NOT resolve INHERITED ClassMethods on Graph.KG.Traversal. Two compounding causes: (1) a class cannot inherit ClassMethods from a package sharing its own name (Graph.KG.Traversal class + Graph.KG.Traversal.* package collide); (2) the legacy name carries persistent contaminated dictionary state surviving drop/reload/recompile/^oddDEF wipe (Oracle-verified). 
**RESOLUTION (Option A, Tom-approved):** sibling-named impl classes (Graph.KG.TraversalBuild, not .Build) + explicit thin delegators on the facade. NKGAccel phase (T017-T024) MUST use this pattern: NKGAccelLoader/NKGAccelAdjacency/NKGAccelTraversal/NKGAccelCentrality siblings + delegating NKGAccel facade. Recompile the facade AFTER siblings to regenerate .INT (stale .1 routine caused transient <CLASS DOES NOT EXIST>). 
**SqlProc**: keep on facade calling ##class(Sibling).Impl() fully-qualified (not ..Impl, which fails compile across MI).
