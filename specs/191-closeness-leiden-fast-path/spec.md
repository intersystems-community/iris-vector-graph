# Closeness + Leiden Fast Path (igraph enablement) with Dependency-Free MSBFS Fallback

**Feature Branch**: `191-closeness-leiden-fast-path`
**Version**: 1.0
**Date**: 2026-06-02

---

## Overview

Two embedded-Python fast paths already exist in the codebase but never fire in our
deployed containers because `igraph` (and `leidenalg`) are not installed in IRIS
embedded Python. Both `Graph.KG.Communities.ClosenessJsonPy` and
`Graph.KG.Communities.LeidenJsonAuto` return `PYUNAVAIL`, so the engine silently
falls through to slower tiers:

| Algorithm | Intended fast tier | What actually runs today | Measured (ER-2000) |
|-----------|--------------------|--------------------------|--------------------|
| Closeness | igraph C closeness | `NKGAccel.ClosenessGlobal` (ObjectScript sequential all-pairs BFS) | ~750 ms |
| Leiden    | igraph + leidenalg (canonical Traag 2019) | ObjectScript greedy / networkx Louvain (degraded ARI) | quality loss |

`igraph`'s closeness is **bit-identical to networkx** (Pearson r = 1.0) and ~17×
faster (C-backed Brandes/BFS). The package is a **6.6 MB** binary wheel
(`manylinux_2_28_aarch64`, abi3) with a **single** pure-Python transitive dep
(`texttable`). It is already declared in `pyproject.toml` under the `[communities]`
and `[full]` extras — this is a **deploy gap, not missing code or a new dependency**.

This spec has three layers, in priority order:

- **Path A (primary)** — enable `igraph` + `leidenalg` in the test containers'
  embedded Python so the existing fast tiers fire. Near-zero new code.
- **Path B (fallback for locked-down deployments)** — a dependency-free
  Multi-Source BFS (MSBFS) rewrite of `ClosenessGlobal` in pure ObjectScript using
  IRIS bit-string intrinsics (`$BITLOGIC`, `$BITCOUNT`). For environments where
  installing packages into the production IRIS server's Python is prohibited.
- **Path C (future ceiling)** — MSBFS in the arno Rust callout. Documented as
  future work; **out of scope** for this spec.

---

## Goals

1. Closeness centrality on ER-2000 drops from ~750 ms to <100 ms when igraph is
   present, with results matching networkx (Pearson r ≥ 0.9999).
2. Server-side Leiden uses canonical leidenalg (not the Louvain/greedy fallback)
   when igraph+leidenalg are present.
3. Every fast path degrades gracefully: if igraph is absent or fails to import,
   the existing ObjectScript / LazyKG fallbacks run unchanged. **No path may
   hard-fail.**
4. The igraph install is a documented, scripted deploy step on both containers —
   never an implicit assumption.
5. (Path B) A pure-ObjectScript MSBFS closeness exists and is selected when
   igraph is unavailable, giving a substantial speedup with zero dependency.

## Non-Goals

- Arno Rust MSBFS (Path C) — future spec.
- Changing the public Python API of `engine.closeness_centrality()` /
  `engine.leiden_communities()` — signatures and return shapes unchanged.
- Installing igraph into a customer/production IRIS — this spec scopes the
  **test containers** and documents the deploy step; production install is a
  deployment decision, not a code change.
- Multi-core parallelism — igraph closeness is single-threaded C; Path B MSBFS is
  single-threaded ObjectScript. Out of scope.

---

## Background: the existing fallback chains (already implemented)

These chains exist today and are correct. This spec does not add fallbacks — it
makes the top tier actually fire and (Path B) improves the dependency-free tier.

### Closeness (`store.execute_closeness`, `max_hops=0`)
1. `_closeness_serverside` → `Graph.KG.Communities.ClosenessJsonPy` (igraph) — **PYUNAVAIL today**
2. `_closeness_gref` → `Graph.KG.NKGAccel.ClosenessGlobal` (ObjectScript BFS) — **runs today**
3. LazyKG pure-Python per-source BFS — last resort

### Leiden (`store.leiden_communities`)
1. `_leiden_arno` → `kg_leiden_run` (arno) — when libarno loaded
2. `_leiden_serverside` → `Graph.KG.Communities.LeidenJsonAuto` (leidenalg) — **PYUNAVAIL today**
3. `_leiden_lazykg` → LazyKG + leidenalg in external Python
4. networkx Louvain — degraded quality (ARI ≈ 0.62 vs Leiden > 0.95)

Each step catches failure and returns `None`/raises so the next tier runs. The
`PYUNAVAIL` sentinel is the documented contract for "Python package not present."

---

## User Stories

### US1 — Closeness is fast when igraph is installed (P1)

A developer runs `engine.closeness_centrality()` on a 2000-node graph in a
container with igraph installed. It completes in <100 ms and the scores match
networkx harmonic/classical closeness.

**Acceptance**: `ClosenessJsonPy` returns `OK:[...]` (not `PYUNAVAIL`); benchmark
shows <100 ms on ER-2000; Pearson r ≥ 0.9999 vs networkx reference.

### US2 — Leiden uses canonical algorithm when leidenalg is installed (P1)

A developer runs `engine.leiden_communities()` in a container with igraph+leidenalg
installed. The server-side `LeidenJsonAuto` path runs canonical Leiden, and karate
club ARI vs the leidenalg reference is 1.0.

**Acceptance**: `LeidenJsonAuto` returns `OK:[...]`; karate ARI = 1.0 vs leidenalg.

### US3 — Everything still works when igraph is absent (P1)

A developer runs the same calls in a container **without** igraph. Both complete
successfully via the ObjectScript / LazyKG fallbacks. No errors, no exceptions
surfaced to the caller — only slower execution.

**Acceptance**: `closeness_centrality()` and `leiden_communities()` return valid
results with exit code 0 on a container with no igraph. `PYUNAVAIL` is handled
internally and never reaches the user.

### US4 — Locked-down deployment gets fast closeness with no dependency (P2)

An operator on a hardened IRIS where `pip install` into embedded Python is
forbidden runs `engine.closeness_centrality()`. The pure-ObjectScript MSBFS path
(Path B) runs and is markedly faster than the old sequential BFS, with results
matching networkx.

**Acceptance**: With igraph absent, `ClosenessGlobal` (MSBFS variant) on ER-2000
is meaningfully faster than the current sequential baseline (target: ≥3× on a
small-world graph) and Pearson r ≥ 0.9999 vs networkx.

### US5 — The igraph install is documented and scripted (P2)

A developer reads `scripts/enterprise-container.sh` / `scripts/test-container.sh`
and AGENTS.md and sees exactly how igraph+leidenalg get into embedded Python, and
that it is optional.

**Acceptance**: Container scripts install igraph+leidenalg into embedded Python
idempotently; AGENTS.md documents the step and its optionality.

---

## Functional Requirements

### Path A — igraph enablement (primary)

- **FR-A1**: Container lifecycle scripts (`test-container.sh`, `enterprise-container.sh`)
  install `igraph>=1.0` and `leidenalg>=0.10` into IRIS embedded Python
  idempotently during `up`/deploy. Install must use the IRIS-managed Python
  (`irispython -m pip` or the mgr/python target) — **never** the host Python, and
  **never** install/upgrade `intersystems-irispython` as a side effect (AGENTS.md
  embedded-Python rule).
- **FR-A2**: After install, `ClosenessJsonPy` and `LeidenJsonAuto` return `OK:...`
  (verified by the deploy script as a post-condition; a `PYUNAVAIL` after install
  is a deploy error to surface, not swallow).
- **FR-A3**: Reconcile the harmonic-closeness normalization convention. igraph's
  `harmonic_centrality()` returns the raw `Σ 1/d`; IVG's documented convention
  (matching networkx default and the existing ObjectScript path) must be applied
  consistently. The igraph path must produce the **same** values as the
  ObjectScript path for the same formula argument.
- **FR-A4**: No change to `engine.closeness_centrality()` /
  `engine.leiden_communities()` signatures or return shapes.

### Path B — dependency-free MSBFS closeness (fallback)

- **FR-B1**: Rewrite `Graph.KG.NKGAccelCentrality.ClosenessGlobal` to use
  Multi-Source BFS: process sources in batches of 64, packing each batch's
  per-node frontier into an IRIS bit-string.
- **FR-B2**: Use IRIS bit-string intrinsics for the MSBFS inner loop:
  - frontier propagation: `visitNext[nbr] = $BITLOGIC(visitNext[nbr] _ visit[v], "OR")` (per Then et al. ANP strategy)
  - newly-seen mask: `new = $BITLOGIC(visitNext[u] _ $BITLOGIC(seen[u],"NOT"), "AND")`
  - distance accumulation: `farness[u] = farness[u] + ($BITCOUNT(new) * depth)` (popcount, no per-source loop)
- **FR-B3**: Implement the **Aggregated Neighbor Processing (ANP)** variant
  (deferred writes to `seen`) — one `(node, depth)` accumulation per level, not per
  incoming edge.
- **FR-B4**: Support both `harmonic` and `classical` formulas and `out`/`in`/`both`
  directions, identical semantics to the current `ClosenessGlobal`.
- **FR-B5**: Results from the MSBFS path must match networkx (Pearson r ≥ 0.9999)
  and the old sequential path (exact, modulo float noise).
- **FR-B6**: MSBFS is the new tier-2 closeness implementation; the LazyKG
  pure-Python BFS remains as tier-3 safety net.

### Cross-cutting

- **FR-X1**: No fast path may raise to the caller when its dependency is missing —
  the `PYUNAVAIL`/exception→next-tier contract is preserved and tested.
- **FR-X2**: Benchmarks (`tests/perf/test_head_to_head.py`) re-run on both
  containers; corrected closeness + Leiden numbers recorded in `benchmarks/` and
  the README performance section.

---

## Acceptance Criteria (Success Criteria)

- **SC-1**: On a container with igraph installed, `closeness_centrality()` on
  ER-2000 completes <100 ms; Pearson r ≥ 0.9999 vs networkx. *(US1, FR-A2)*
- **SC-2**: On a container with leidenalg installed, server-side Leiden karate ARI
  = 1.0 vs leidenalg reference. *(US2)*
- **SC-3**: On a container with **no** igraph, `closeness_centrality()` and
  `leiden_communities()` both return valid results, exit code 0, no exception to
  caller. *(US3, FR-X1)*
- **SC-4**: Path B MSBFS closeness, igraph absent, ER-2000: ≥3× faster than the
  current sequential `ClosenessGlobal`; Pearson r ≥ 0.9999 vs networkx. *(US4)*
- **SC-5**: `scripts/*-container.sh up` installs igraph+leidenalg idempotently into
  embedded Python; a second `up` does not error. Verified `OK:` post-condition.
  *(US5, FR-A1, FR-A2)*
- **SC-6**: Full unit + regression suite green on both containers
  (1707+ pass, 0 fail) with no regression in any existing centrality/community test.
- **SC-7**: No change to public engine method signatures (regression guard
  `tests/regression/test_engine_api.py` passes unchanged).

---

## Risks & Mitigations

| Risk | Severity | Mitigation |
|------|----------|------------|
| C extension (igraph) crashes the IRIS worker process | Med | igraph holds GIL during C calls (serialized); 18-yr-mature; every call wrapped with PYUNAVAIL/exception→fallback. A crashed import simply triggers the ObjectScript path. |
| `pip install` touches `intersystems-irispython` | High | Pin install to `igraph` + `leidenalg` + `texttable` only; never `--upgrade` the iris wrapper. Explicit AGENTS.md rule. |
| harmonic normalization mismatch (igraph raw vs networkx /(n-1)) | Med | FR-A3: reconcile explicitly; parity test asserts igraph path == ObjectScript path for both formulas. |
| MSBFS bit-string logic subtly wrong (Path B) | Med | Validate against networkx (SC-4) and against the old sequential path (exact). Keep old sequential path in git history for diff. |
| Locked-down customer can't install igraph | Low | That is precisely what Path B exists for. |

---

## Out of Scope / Future Work

- **Path C — arno Rust MSBFS**: highest performance ceiling, but requires the arno
  source (external repo), a Rust rebuild, a new `libarno_callout.so`, and is
  Enterprise-only. Deferred to a future spec. The MSBFS algorithm detail
  (Then et al. VLDB 2014, ANP strategy, 64-source u64 packing, popcount distance
  accumulation) is captured in `research.md` for that future work.
- Multi-core parallel closeness (igraph and Path B are both single-threaded).
- Betweenness MSBFS (same technique applies; separate spec if pursued).
