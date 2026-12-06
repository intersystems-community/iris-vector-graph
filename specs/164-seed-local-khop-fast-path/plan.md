# Implementation Plan: Seed-Local K-Hop Fast Path

**Branch**: `164-seed-local-khop-fast-path` | **Date**: 2026-05-29 | **Spec**: `specs/164-seed-local-khop-fast-path/spec.md`
**Input**: Feature specification from `/specs/164-seed-local-khop-fast-path/spec.md`
**Predecessor**: 028 (NKG integer index), 163 (community detection — established the chunked-NODEMAP pattern that this spec deliberately avoids for short paths)
**Target**: v1.99.1 patch (small surface area) or v2.0.0 (if bundled)

## Summary

Add `Graph.KG.NKGAccel.KHopNeighborsSeedLocal()` ObjectScript ClassMethod that walks `^NKG(-1, sIdx, *, *)` directly via `$Order` for `hops ≤ IVG_KHOP_SEEDLOCAL_MAX_HOPS` (env var, default 2). Bypasses the Rust `KHopNeighbors` path which currently calls `read_kg_adjacency_auto()` (kg_ffi.rs:1172) and serializes the entire graph for single-seed queries. Closes the 86µs (raw `^NKG`) vs 179µs (Rust khop) gap measured on ivg-arno-bench Q2b/Q2c. Falls back to walking `^KG("out", 0, ...)` when `^NKG` is missing/stale; emits one `RuntimeWarning` per Python process. Routing change at `engine.khop()` (engine.py:5992) and `_try_khop_fast_path()` (engine.py:1699) for ID-list 1-hop / 2-hop. New Cypher procedure `CALL ivg.khopSeedLocal({...})` xfail-marked pending Bug S, mirroring spec 163's pattern.

**10 clarifications resolved across 2 rounds (see spec.md `## Clarifications`)**:
- Round 1: result ordering (BFS layer / `^NKG` subscript order), routing boundary tunable env var, warning frequency once-per-Python-process, multi-predicate dedup-per-node, `hops=0` and `max_results=0` edge cases.
- Round 2: `predicate=""` direct-API default, soft-deprecate (don't delete) existing `KHopNeighborIds`/`KHop2NeighborIds`, identical fallback JSON schema + dedup with `^||khop_seen_id` for string-keyed path, strict Cypher unknown-key validation per FR-015 precedent, observability deferred to a separate spec.

## Technical Context

**Language/Version**: Python 3.11+ (per `pyproject.toml`); ObjectScript on IRIS 2025.1+ / 2026.1 community
**Primary Dependencies**: `intersystems-irispython>=3.2.0` (Native API), `iris-devtester>=1.18.1` (test container lifecycle), existing IVG packages
**Storage**: `^NKG` global (integer-indexed adjacency, populated by `Graph.KG.Traversal.BuildNKG()`); `^KG("out", 0, *, *, *)` fallback (string-keyed)
**Testing**: `pytest` for Python; e2e via Python `pytest` against live IRIS through the existing `iris_connection` fixture in `tests/conftest.py`
**Target Platform**: Linux/macOS x86_64 + arm64 (development); IRIS Linux container for runtime
**Project Type**: Single project (Python library + ObjectScript classes)
**Performance Goals**: 1-hop ≤150µs median (down from 179µs); 2-hop ≤300µs median; raw ObjectScript Q2b proves 86µs achievable for 1-hop
**Constraints**: Bug-S-immune dispatch (no `##class()` from external Python — use `iris.classMethodValue` via `_call_classmethod`); preserve spec 162/163 paths; no regression on `hops≥3` (still routes to Rust); hot-path observability deferred per round-2 Q5
**Scale/Scope**: Validated on ivg-arno-bench fixture (50K nodes, 145K edges); production target 1M nodes / 10M edges (Rust path takes over there)
**Container name (NEEDS CLARIFICATION → resolved in research.md R1)**: docker-compose.yml says `iris_vector_graph` (Principle VI authoritative); shipped scripts/AGENTS.md/CI use `ivg-iris`; reconciliation deferred to a separate housekeeping spec. This plan uses the env-var-resolved name from `IVG_TEST_CONTAINER` (default `ivg-iris`).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

**Principle I — Library-First**: ✅ Pass. Feature lives entirely inside `iris_vector_graph/` package + `iris_src/src/Graph/KG/NKGAccel.cls` ObjectScript. No external workarounds.

**Principle II — Compatibility-First Interfaces**: ✅ Pass. Adds new ClassMethod (additive); modifies `engine.khop()` to dispatch differently for `hops≤2` but the public Python API signature is unchanged. New `engine.khop_seedlocal()` is purely additive. Existing `KHopNeighborIds` / `KHop2NeighborIds` ClassMethods soft-deprecated (kept) per round-2 Q2 → zero backward-compat risk for direct callers. The new Cypher procedure `CALL ivg.khopSeedLocal({...})` is a new shape, not a replacement.

**Principle III — Test-First (Non-Negotiable)**: ✅ Pass. Plan phases 1-4 explicitly write failing tests before code (1 unit + 5 e2e + 1 perf gate, all listed in spec.md "Test Plan" section).

**Principle IV — Integration & E2E Testing for IRIS**:
- [x] Dedicated, named IRIS container managed by `iris-devtester`. Container name resolved via `IVG_TEST_CONTAINER` env var (defaults `ivg-iris` per `scripts/test-container.sh`); honest acknowledgement that constitution and shipped code disagree — see Technical Context above and research.md R1.
- [x] Explicit e2e test phase as **Phase 1** (not "polish"). Five e2e tests defined, including stale-`^NKG` fallback (AS-164-4) which exercises the `^KG` walk path's identical-schema contract per round-2 Q3.
- [x] `SKIP_IRIS_TESTS` defaulting to `"false"` — already the convention in `tests/conftest.py`; no changes needed.
- [x] No hardcoded IRIS ports — all dispatch goes through `iris_connection` fixture which uses `IRISContainer.attach(...).get_exposed_port(1972)`.

**Principle V — Simplicity and Clarity**: ✅ Pass. Adds **one** ObjectScript ClassMethod (~80 LOC) and **two** Python routing edits. No new abstractions. Reuses existing patterns (`^||khop_seen` process-private dedup mirrors `BFSFastJsonSorted`; module-level `_khop_nkg_warning_emitted` flag mirrors `_nkg_dirty`). Soft-deprecation (round-2 Q2) is the simpler choice over deletion.

**Principle VI — Grounding Rule**: ⚠️ **Tension surfaced and documented**. The constitution says container is `iris_vector_graph`; the running scripts/AGENTS.md/CI use `ivg-iris`. I verified both authoritative sources (`docker-compose.yml`'s `container_name: iris_vector_graph` AND `scripts/test-container.sh`'s `CONTAINER="${IVG_TEST_CONTAINER:-ivg-iris}"`). The plan does not assume — it surfaces the conflict and resolves via env var. See research.md R1 for full chain of evidence and proposed reconciliation path (separate housekeeping ticket — out of scope for this spec).

**Constitution Check verdict**: PASS with one documented tension (Principle VI / IV container-name reconciliation deferred to a separate housekeeping spec).

## Project Structure

### Documentation (this feature)

```text
specs/164-seed-local-khop-fast-path/
├── plan.md              # This file
├── research.md          # Phase 0 output (3 NEEDS CLARIFICATION resolved)
├── data-model.md        # Phase 1 output (^NKG + ^KG subscripts + new state)
├── quickstart.md        # Phase 1 output (5-block executable walkthrough)
├── contracts/           # Phase 1 output
│   ├── khop_seedlocal_objectscript.md
│   ├── khop_seedlocal_python.py
│   └── khop_seedlocal_cypher.txt
├── spec.md              # Phase -1 (10 clarifications across 2 rounds)
└── tasks.md             # Phase 2 output (NOT created here)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── engine.py                       # MODIFIED: khop() routing (line 5992-6003);
│                                   #           _try_khop_fast_path() (line 1699-1792);
│                                   #           new khop_seedlocal() direct API
├── stores/
│   └── _khop_state.py              # NEW: module-level flags _khop_nkg_warning_emitted;
│                                   #      reset_khop_warnings() helper for tests
└── cypher/
    └── translator.py               # MODIFIED: dispatch ivg.khopSeedLocal procedure;
                                    #           _translate_khop_seedlocal() handler;
                                    #           _validate_khop_seedlocal_proc_map() per FR-015 precedent

iris_src/src/Graph/KG/
├── NKGAccel.cls                    # MODIFIED: add KHopNeighborsSeedLocal ClassMethod
└── Traversal.cls                   # MODIFIED: docstring soft-deprecate KHopNeighborIds + KHop2NeighborIds (round-2 Q2)

tests/
├── unit/
│   └── test_khop_seedlocal_unit.py # NEW: routing decision (mock GraphStore) + Cypher unknown-key validation
├── e2e/
│   ├── test_khop_seedlocal_e2e.py  # NEW: 5 e2e tests against ivg-iris (incl. fallback schema parity)
│   └── fixtures/
│       └── khop_graphs.py          # NEW: small fixture builders (chain, fork, complete)
└── perf/
    └── test_khop_seedlocal_perf.py # NEW: NFR-164-001 / NFR-164-002 perf gates
```

**Structure Decision**: Single Python project + sibling ObjectScript class extension. Mirrors spec 163's pattern (engine.py routing + new ObjectScript method + new test files). No new top-level packages. Constitution Principle V (Simplicity) — this is the smallest viable change set.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| Container-name conflict acknowledged in plan rather than fixed | Fix touches 8+ files + AGENTS.md + CI; out of scope for a perf fast-path | Inlining the rename here couples a perf fix to a housekeeping migration; risks delaying both |
| New module `iris_vector_graph/stores/_khop_state.py` for one flag | Mirrors `_nkg_dirty` pattern at engine.py:3389 — module-level state for cross-session reset; AS-164-4 needs an importable handle for `reset_khop_warnings()` | Inlining the flag in engine.py adds a global to a 7400-line file; testing the flag-reset for AS-164-4 needs an importable handle |
| Soft-deprecation rather than deletion of `KHopNeighborIds`/`KHop2NeighborIds` (round-2 Q2) | Direct-classMethodValue callers outside the engine layer might exist (custom dashboards, debug scripts) — undetectable from inside the IVG repo | Deletion has unbounded blast radius; soft-deprecation defers the audit-and-remove work to a future spec without delaying this one |

All three are PASS-with-justification; no Constitution gate failures.

## Phase 0 — Outline & Research

Phase 0 produces `research.md`. Three NEEDS CLARIFICATION / decision items (carried from initial plan run; preserved):

- **R1**: Container-name reconciliation strategy (constitution `iris_vector_graph` vs scripts `ivg-iris` vs running state)
- **R2**: ObjectScript dedup data structure for multi-predicate `predicate=""` walk (process-private global vs `%Library.GlobalCharacterStream` vs sorted in-memory list)
- **R3**: `^NKG` staleness detection — should we check `^NKG("$meta","version")` against an expected token, or trust `^NKG("$NI", seedId)` membership as the only signal?

(Phase 0 artifact `research.md` written in the prior `/speckit.plan` run; preserved unchanged — round-2 clarifications didn't add or invalidate any research items.)

## Phase 1 — Design & Contracts

Phase 1 artifacts pre-existed from the prior `/speckit.plan` run. Round-2 deltas applied below.

### Phase 1 deltas required this run (round-2 absorption)

1. **`data-model.md`**: add `^||khop_seen_id(node_id)` row to "New state" table for the `^KG` fallback dedup (round-2 Q3).
2. **`contracts/khop_seedlocal_objectscript.md`**: note that the fallback path uses the string-keyed dedup global and emits identical JSON schema (round-2 Q3); note that `KHopNeighborIds` / `KHop2NeighborIds` in `Graph.KG.Traversal` are soft-deprecated (round-2 Q2).
3. **`contracts/khop_seedlocal_cypher.txt`**: confirm `_validate_khop_seedlocal_proc_map` strict-validation language (round-2 Q4) — already present, no edit.
4. **`contracts/khop_seedlocal_python.py`**: already has `predicate=""` default per round-2 Q1 — no edit.
5. **`quickstart.md`**: no edit; the walkthrough already uses the `predicate=""` API surface.
6. Run `update-agent-context.sh opencode` again — should be a no-op since technologies haven't changed.

(Edits applied as part of this `/speckit.plan` run after the plan re-write; verified below in the post-design constitution re-check.)

## Re-check Constitution Post-Design

Phase 1 artifacts existed from the prior `/speckit.plan`; round-2 deltas above are minor (data-model + contract docstrings). Re-checking each principle:

- **Principle I (Library-First)**: ✅ unchanged.
- **Principle II (Compatibility-First)**: ✅ **strengthened** by round-2 Q2 (soft-deprecation explicitly preserves existing direct-classMethodValue callers).
- **Principle III (Test-First)**: ✅ unchanged. Test plan in spec.md remains 1 unit + 5 e2e + 1 perf, plus a new fallback-schema-parity assertion folded into AS-164-3.
- **Principle IV (IRIS e2e)**: ✅ unchanged. Container/port resolution unchanged. AS-164-4 now verifies fallback emits identical schema (round-2 Q3 absorbed).
- **Principle V (Simplicity)**: ✅ unchanged. Round-2 decisions chose the simpler alternative every time (default empty string, soft-deprecate not delete, identical schema not divergent, defer observability).
- **Principle VI (Grounding Rule)**: ✅ unchanged. Container-name conflict still surfaced, still resolved via env-var indirection.

**Final verdict**: PASS. No new violations introduced by round-2 clarifications. Ready for `/speckit.tasks`.

## Status

- 2026-05-29 — `/speckit.plan` initial run: plan.md scaffolded, Phase 0 + Phase 1 artifacts written.
- 2026-05-29 — `/speckit.clarify` round 2: 5 additional clarifications absorbed.
- 2026-05-29 — `/speckit.plan` re-run: plan.md refreshed to reflect 10/10 clarifications, Phase 1 deltas applied to data-model.md and contracts/. Constitution re-check PASS.
