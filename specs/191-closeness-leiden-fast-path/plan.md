# Implementation Plan — Closeness/Leiden Fast Path

**Spec**: 191-closeness-leiden-fast-path
**Date**: 2026-06-02

---

## Phase 0 — Verify the win is real (before any code)

Prove the hypothesis on one container before committing to the spec.

1. Install `igraph` + `leidenalg` into `ivg-iris-enterprise` embedded Python via
   the IRIS-managed pip:
   ```
   docker exec ivg-iris-enterprise irispython -m pip install "igraph>=1.0" "leidenalg>=0.10"
   ```
2. Confirm `ClosenessJsonPy("harmonic",3)` returns `OK:...` (not `PYUNAVAIL`).
3. Confirm `LeidenJsonAuto(...)` returns `OK:...`.
4. Micro-benchmark closeness on the existing ER-2000 data; record ms.

**Gate**: if closeness is not dramatically faster and correct, stop and reassess.

## Phase A — igraph enablement (primary deliverable)

1. Add idempotent embedded-Python install to `enterprise-container.sh` and
   `test-container.sh` `up`/deploy. Pin to `igraph` + `leidenalg` only; never
   touch `intersystems-irispython`.
2. Add a deploy post-condition check: after install, call `ClosenessJsonPy` +
   `LeidenJsonAuto` and assert `OK:`. Surface a clear error if still `PYUNAVAIL`.
3. Reconcile harmonic normalization (FR-A3): make the igraph path produce the same
   values as the ObjectScript path for `harmonic` and `classical`. Add a parity
   test.
4. Re-run centrality + community e2e on both containers.

## Phase B — dependency-free MSBFS closeness (fallback deliverable)

1. Snapshot the current `ClosenessGlobal` (git) as the reference oracle.
2. Implement MSBFS variant in `NKGAccelCentrality.cls` per research.md R4:
   batch sources by 64, bit-string frontiers via `$BITLOGIC`, popcount via
   `$BITCOUNT`, ANP deferred-seen, harmonic+classical, out/in/both.
3. Validate exact-match vs the old sequential path on small graphs (karate),
   then Pearson ≥ 0.9999 vs networkx on ER-500/ER-2000.
4. Wire MSBFS as tier-2; keep LazyKG as tier-3.
5. Benchmark igraph-absent ER-2000; confirm ≥3× vs old sequential (SC-4).

## Phase C — DOCUMENT ONLY (no code)

Record arno Rust MSBFS as future work (research.md R4 already has the algorithm).
No implementation in this spec.

## Phase D — Benchmarks + docs

1. Re-run `tests/perf/test_head_to_head.py` on both containers; write corrected
   numbers to `benchmarks/`.
2. Update README performance section with honest closeness/Leiden numbers
   (igraph-present and igraph-absent rows).
3. Update AGENTS.md: document the optional embedded-Python igraph install and the
   three-tier fallback model.

---

## Test Strategy

- **Parity tests** (new): igraph closeness == ObjectScript closeness == networkx
  (harmonic + classical). igraph Leiden == leidenalg reference (ARI=1.0 karate).
- **Fallback tests** (new): force `PYUNAVAIL` (monkeypatch import) and assert the
  ObjectScript/LazyKG tiers run and return valid results with no exception.
- **MSBFS correctness** (new): exact match vs old sequential; Pearson vs networkx.
- **No-regression**: full unit + regression suite on both containers (SC-6, SC-7).

## Sequencing / Risk

- Phase 0 is the cheap kill-switch — do it first.
- Phase A and Phase B are independent; A ships the headline win, B ships the
  locked-down-deployment story. Either can land first.
- Do NOT start Phase C.
