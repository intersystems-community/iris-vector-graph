# Cross-Artifact Analysis: 182-communities-objectscript

**Date**: 2026-05-31 (auto-accepted)
**Artifacts**: spec.md, plan.md

## Consistency Check

| Spec FR | Plan coverage | Status |
|---------|---------------|--------|
| FR-001 (class compiles, no %AI/Python/libs) | AD-1, Constitution Check | ✓ consistent |
| FR-002 (TriangleCountJson) | Phase 2, Algorithm Notes | ✓ |
| FR-003 (SCCJson directed Tarjan) | Phase 3, AD-3, Algorithm Notes | ✓ |
| FR-004 (KCoreJson Batagelj-Zaversnik) | Phase 4, Algorithm Notes | ✓ |
| FR-005 (LeidenJson) | Phase 5, AD-5 spike | ✓ (risk-flagged) |
| FR-006 (contiguous 0..K-1 by desc size) | AD-4 (Python wrapper sorts) | ✓ |
| FR-007 (ERROR:^NKG not built) | matches centrality convention | ✓ |
| FR-008 (rewire SQL functions) | Phase 6 | ✓ |
| FR-009 (un-xfail 4 tests) | Phases 2-5 | ✓ |
| FR-010 (no ? in JSON_TABLE) | already fixed in translator (_sql_arg) | ✓ |
| FR-011 (Python API unchanged) | AD-5, additive | ✓ |
| FR-012 (Leiden fallback gate) | AD-5 spike decision | ✓ |

## Findings

1. **No contradictions** between spec and plan.
2. **Ambiguity resolved**: FR-006 says "sorted by descending group size" but AD-4 places the sort on the Python wrapper. Confirmed consistent — the existing `_*_lazykg` Python wrappers already do this sort+slice, and the SQL path returns through the same wrappers? NO — the Cypher path does NOT pass through the Python wrappers; it goes SQL function → JSON_TABLE → result rows directly. **Resolution**: the ObjectScript `*Json` methods MUST themselves emit IDs sorted by descending size and assign contiguous 0..K-1, because the Cypher path has no Python post-processing (per IRIS SQL design rule #1). Plan AD-4 updated below.
3. **Risk concentration**: Leiden (FR-005) is the only high-risk item; correctly isolated to P3 with an explicit fallback (FR-012). The three deterministic algorithms are independently shippable — good MVP slicing.
4. **Coverage gap**: spec SC-002 requires Cypher-path parity tests (not just Python API). Plan Phase 2-4 say "un-xfail existing tests" — the existing xfail tests already exercise the Cypher path, so coverage is adequate. Add explicit networkx-parity assertions in the un-xfailed tests if not already present.

## Correction applied to plan (AD-4)

ObjectScript `*Json` methods MUST emit results already sorted by descending
group size with contiguous 0..K-1 IDs — the Cypher path has NO Python
post-processing (IRIS SQL design rule #1: all query logic expressible in pure
IRIS SQL / ObjectScript). The Python LazyKG wrappers independently do the same
sort for the Python API surface. Both surfaces produce identical ordering.

## Verdict

**PASS** — artifacts are consistent after the AD-4 correction. Ready for /tasks.
The Leiden risk is acknowledged and bounded; the feature delivers value (3 of 4
algorithms) even if the Leiden spike fails.

## Addendum 2026-05-31: why pure ObjectScript (not embedded Python)

Empirically verified on `ivg-iris` (intersystemsdc/iris-community:latest):
the IRIS **embedded Python** environment has NONE of leidenalg, igraph, numpy,
networkx installed (`irispython -c "import leidenalg"` → ModuleNotFoundError).

Therefore a `Language=python` LeidenJson would fail at `import leidenalg` for
any user on a stock IRIS container — violating FR-001 (must work on any IRIS
2024.1+ with no extra setup). Pure ObjectScript has zero dependencies.

Two-surface architecture confirmed:
- engine.leiden_communities() — EXTERNAL Python client, uses leidenalg from the
  user's pip venv ([communities] extra). Canonical Traag-2019 Leiden.
- CALL ivg.leiden(...) — server-side Cypher path, pure ObjectScript greedy
  modularity. No dependencies, lower quality, works everywhere.

This is consistent with Centrality.cls / NKGAccel.cls / Algorithms.cls /
PageRank.cls — all 0 Language=python methods; all server-side graph algorithms
are pure ObjectScript over ^NKG/^KG.
