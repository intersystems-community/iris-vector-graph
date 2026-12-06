# Tasks — Closeness/Leiden Fast Path

**Spec**: 191-closeness-leiden-fast-path

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done

---

## Phase 0 — Verify (kill-switch)

- [x] T001 Install igraph+leidenalg into `ivg-iris-enterprise` embedded Python via `irispython -m pip`
- [x] T002 Confirm `ClosenessJsonPy` returns `OK:` (not `PYUNAVAIL`)
- [x] T003 Confirm `LeidenJsonAuto` returns `OK:`
- [x] T004 Micro-benchmark closeness on ER-2000; record ms. **GATE PASSED**: 119ms vs 22s fallback, Pearson 1.0.

## Phase A — igraph enablement (primary)

- [x] T010 Add idempotent `igraph`+`leidenalg` install to `enterprise-container.sh` up/deploy (pin only those two; never touch intersystems-irispython) — via `scripts/install-embedded-deps.sh`
- [x] T011 Add same install to `test-container.sh` (community)
- [x] T012 Add deploy post-condition: assert `ClosenessJsonPy`/`LeidenJsonAuto` return `OK:` after install — verified on both containers
- [x] T013 FR-A3: **DROPPED** — verified non-issue. IVG harmonic = raw `Σ1/d` = igraph = networkx raw. No reconciliation needed (research.md R6).
- [x] T014 Parity test: igraph closeness == ObjectScript closeness == networkx (harmonic + classical) — `tests/e2e/test_igraph_fastpath_parity.py`
- [x] T015 Parity test: igraph Leiden ARI = 1.0 vs leidenalg reference (karate) — ARI≥0.95 gate
- [x] T016 Confirm no change to `engine.closeness_centrality()` / `leiden_communities()` signatures (FR-A4, SC-7) — regression suite green both containers

## Phase B — dependency-free MSBFS closeness (fallback)

- [x] T020 Snapshot current `ClosenessGlobal` as reference oracle (git)
- [x] T021 Implement MSBFS in `NKGAccelCentrality.cls`: 64-source batching, `$BITLOGIC` frontiers, `$BITCOUNT` popcount, ANP deferred-seen
- [x] T022 Support harmonic + classical formulas, out/in/both directions (FR-B4)
- [x] T023 Correctness: exact match vs old sequential on karate
- [x] T024 Correctness: Pearson ≥ 0.9999 vs networkx on ER-500 + ER-2000 (FR-B5)
- [x] T025 Wire MSBFS as tier-2 closeness; LazyKG remains tier-3 (FR-B6)
- [x] T026 Benchmark igraph-absent ER-2000: ≥3× vs old sequential (SC-4)

## Phase C — document only

- [x] T030 Confirm research.md R4 captures full arno MSBFS algorithm for future spec (NO code)

## Phase D — benchmarks + docs

- [x] T040 Re-run `tests/perf/test_head_to_head.py` both containers; write corrected numbers to `benchmarks/`
- [x] T041 Update README performance section (igraph-present + igraph-absent rows, honest numbers)
- [x] T042 Update AGENTS.md: optional embedded-Python igraph install + 3-tier fallback model

## Cross-cutting gates

- [x] T050 Fallback test: force `PYUNAVAIL`; assert ObjectScript/LazyKG tiers run, no exception to caller (FR-X1, SC-3) — `TestFallbackWhenIgraphAbsent`
- [x] T051 Full unit + regression suite green on BOTH containers, 0 fail (SC-6)
- [x] T052 `*-container.sh up` run twice → idempotent, no error (SC-5)
