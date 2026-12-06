# Implementation Plan: Centrality Suite (Spec 162)

**Branch**: `162-centrality-suite` | **Date**: 2026-05-27 | **Spec**: `specs/162-centrality-suite/spec.md`
**Input**: Feature specification from `/specs/162-centrality-suite/spec.md`

---

## Summary

Add four classical centrality algorithms to IVG — Degree, Betweenness, Closeness, Eigenvector
— exposed via Python engine methods, `GraphStore` protocol, and Cypher procedures
(`CALL ivg.degreeCentrality()`, etc.). All four ride on existing `^KG` global infrastructure
(`^KG("deg")`, `^KG("degp")`, `^KG("out", 0, ...)`, `^KG("in", 0, ...)`) and existing
ObjectScript BFS engine (`Graph.KG.Traversal.BFSFastJsonSorted`). New code: one `Centrality.cls`
ObjectScript class (~600 lines), four Python wrappers on `IRISGraphEngine`, four `GraphStore`
protocol methods, four Cypher translator procedure handlers.

**Technical approach**: Pure additive feature. No schema changes, no new dependencies, no
new Rust callouts. `Graph.KG.PageRank.cls` and `Graph.KG.Algorithms.cls` remain unchanged
(zero regression risk to in-flight v1.97.x bug fixes). The four classmethods follow the same
JSON-result + `^||CENT` process-private sort pattern as `PageRank.RunJson`. Memory pressure
on Betweenness handled via per-source `memBudgetMB` skip; long runs report progress via a
Python-driven per-source iteration loop that calls `<Algo>Init` / `<Algo>ProcessSource` /
`<Algo>Finalize` / `<Algo>Cleanup` ObjectScript helpers and fires `progress_callback(current,
total)` between sources. (An earlier design proposed a daemon thread polling
`^||CENT.progress`; rejected during R3 research because process-private globals are not
visible across IRIS connections — see research.md R3.)

---

## Technical Context

**Language/Version**: Python 3.11 (project target per `pyproject.toml` py39–py312); ObjectScript (IRIS 2024.1+)
**Primary Dependencies**: `intersystems-irispython`, `iris-devtester` (test only) — **no new deps**
**Storage**: Existing `^KG("out", 0, s, p, o)`, `^KG("in", 0, o, p, s)`, `^KG("deg", node)`, `^KG("degp", node, pred)` globals — read-only access; results sorted via process-private `^||CENT(-score, node)`. New `^IVG.warnings("centrality", ...)` global for memory-budget skip log
**Testing**: pytest — unit (mocked store, translator, validation), e2e (live `gqs-ivg-test` container via `iris-devtester`), correctness gate (networkx parity on 100-node toy graph)
**Target Platform**: Python library callable from external irispython, embedded Python (`Language=python` methods), and Cypher procedures (Bolt + HTTP API)
**Project Type**: Single project (Python library + ObjectScript classes in `iris_src/src/`)
**Performance Goals**:
  - Degree Centrality: <100ms on 1M-node graph (single `$Order` walk)
  - Closeness Centrality: <60s on 100K-node graph with `maxHops=4`
  - Betweenness Centrality: <60s on 1M-node graph with `sampleSize=1000`
  - Eigenvector Centrality: convergence in <30 iterations for connected graphs
**Constraints**:
  - Zero breaking changes to `IRISGraphEngine` public API; all 1827+ currently-passing tests must pass unchanged
  - `Graph.KG.PageRank.cls` and `Graph.KG.Algorithms.cls` not modified (regression isolation from v1.97.x bug cascade)
  - Bit-exact match with networkx on a 100-node toy graph (rel error <1e-4) — correctness gate FR-020
  - `progress_callback` adds zero overhead when `None` (no daemon thread, no JOB; iteration runs in caller's loop)
**Scale/Scope**:
  - 4 algorithms, 1 new `Centrality.cls` class (~600 lines ObjectScript)
  - 4 new `GraphStore` protocol methods, 4 new `_validate.py` Pydantic models, 4 new Python wrapper methods
  - 4 new Cypher translator procedure handlers
  - ~12 new test files (4 unit, 4 e2e, 4 fixture/correctness)

---

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

### Principle I — Library-First
- ✅ All centrality logic lives in `iris_vector_graph/` (Python) and `iris_src/src/Graph/KG/Centrality.cls` (ObjectScript). No application-specific code.
- ✅ Self-contained: no consumer-side workarounds; everything testable in isolation via mocked store.
- ✅ Documented: each algorithm gets ClassMethod docstrings + Python wrapper docstrings + `docs/CENTRALITY.md` reference.

### Principle II — Compatibility-First Interfaces
- ✅ Pure additive: 4 new methods, 4 new procedures, 4 new protocol methods. Zero existing method signatures change.
- ✅ FR-019 explicitly forbids modifying `Graph.KG.PageRank.cls` or `engine.kg_PAGERANK()`.
- ✅ `GraphStore` protocol gains 4 capability keys; existing `IRISGraphStore` declares them all `True`. Non-IRIS stores get `NotImplementedError` with clear message — no silent behavior change.

### Principle III — Test-First (Non-Negotiable)
- ✅ Plan dedicates Phase 1 to writing failing tests before any implementation:
  - Unit tests for translator procedure parsing (per algorithm)
  - Unit tests for `GraphStore` protocol additions (MockStore)
  - Unit tests for Pydantic input validation
  - E2E tests with networkx parity assertions (correctness gate FR-020)
- ✅ Each ObjectScript classmethod gets `tests/e2e/test_centrality_e2e.py::test_<algo>_*` written first; expected to fail with `<METHOD DOES NOT EXIST>` before `Centrality.cls` is implemented.

### Principle IV — Integration & End-to-End Testing for IRIS (NON-NEGOTIABLE)

**Required gate items** (per template):

- [x] A dedicated, named IRIS container managed by `iris-devtester`
  - Per `tests/conftest.py`: container is `gqs-ivg-test` via `IVG_TEST_CONTAINER` env var
  - Container is verified-from-conftest, NOT borrowed from another project (Principle VI)
  - **NOTE**: `docker-compose.yml` uses `iris_vector_graph` for the dev container; `tests/conftest.py` uses `gqs-ivg-test` for the test container. Tests will use `gqs-ivg-test` to match existing test infrastructure (consistent with v1.94.0/v1.95.0/v1.97.x test runs).
- [x] An explicit e2e test phase covering all user stories
  - Phase 4 (e2e tests) is non-optional; covers US1–US10 against live container
- [x] `SKIP_IRIS_TESTS` defaulting to `"false"` in all new test files
  - Inherited from existing conftest pattern
- [x] No hardcoded IRIS ports
  - All new tests use `iris_connection` fixture from `tests/conftest.py` which resolves port via `IRISContainer.attach()`

### Principle V — Simplicity and Clarity

- ✅ Pattern-match existing code: `Centrality.cls` mirrors `PageRank.cls` structure exactly (process-private global sort, JSON result, top-K cap).
- ✅ No new abstractions: reuses `BFSFastJsonSorted` for forward BFS in Brandes/Closeness; reuses `_call_classmethod` bridge in IRISGraphStore.
- ✅ Each layer has a concrete justification (FR-001 to FR-029).

### Principle VI — Grounding Rule (Verify Before You Write)

Verified against authoritative sources before writing this plan:
| Detail | Authoritative source | Verified value |
|---|---|---|
| Test container name | `tests/conftest.py` line `_GQS_CONTAINER` | `gqs-ivg-test` |
| IRIS port | resolved via `IRISContainer.attach()` (no hardcoding) | dynamic |
| Package version | `pyproject.toml` | 1.97.10 (current); next release 1.98.0 |
| Schema prefix | `iris_vector_graph/engine.py:126` | `Graph_KG` |
| ^KG layout | `iris_src/src/Graph/KG/Traversal.cls`, `PageRank.cls` | shard-0: `^KG("out", 0, s, p, o)` etc. |
| Existing PPR ClassMethod | `iris_src/src/Graph/KG/PageRank.cls` | `RunJson(seedJson, alpha, maxIter, bidir, revWeight)` |
| Process-private global pattern | `iris_src/src/Graph/KG/PageRank.cls:97-128` | `^||PPR(-score, node)` for descending sort |

**Gate result**: ✅ All gates passed. No constitutional violations. No complexity tracking entries needed.

---

## Project Structure

### Documentation (this feature)

```text
specs/162-centrality-suite/
├── spec.md              # Feature specification (5 clarifications integrated, 29 FRs)
├── plan.md              # THIS FILE
├── research.md          # Phase 0 output — Brandes implementation, GDS conventions, progress threading
├── data-model.md        # Phase 1 output — protocol additions, ClassMethod signatures, ^||CENT layout
├── quickstart.md        # Phase 1 output — Python + Cypher usage examples, networkx parity demo
├── contracts/
│   ├── centrality_protocol.py    # GraphStore protocol additions (4 methods)
│   └── centrality_classmethods.cls.txt  # ObjectScript ClassMethod signatures
└── tasks.md             # Phase 2 output (created by /speckit.tasks — NOT this command)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── engine.py                          # MODIFY — add 4 wrapper methods
├── store_protocol.py                  # MODIFY — add 4 protocol methods + 4 capability keys
├── stores/
│   └── iris_sql_store.py              # MODIFY — implement 4 execute_* methods
├── _validate.py                       # MODIFY — add 4 Pydantic input models
├── cypher/
│   └── translator.py                  # MODIFY — add 4 _translate_* procedure handlers
└── __init__.py                        # MODIFY — no new top-level exports (engine methods only)

iris_src/src/Graph/KG/
└── Centrality.cls                     # NEW — DegreeCentralityJson, BetweennessJson,
                                       #       ClosenessJson, EigenvectorJson

tests/
├── unit/
│   ├── test_centrality_unit.py        # NEW — input validation, capabilities, MockStore routing
│   └── test_centrality_translator.py  # NEW — Cypher → SQL CTE translation per procedure
├── e2e/
│   ├── test_centrality_e2e.py         # NEW — live IRIS, all 10 user scenarios
│   └── fixtures/
│       └── centrality_graphs.py       # NEW — toy graph fixtures (Erdős-Rényi, disconnected, cycle)
└── conftest.py                        # UNCHANGED — uses existing gqs-ivg-test container

docs/
└── CENTRALITY.md                      # NEW — formulas, complexity, Cypher examples,
                                       #       quiescent-graph contract documentation

README.md                              # MODIFY — add Centrality section to Graph Analytics
```

**Structure Decision**: Single project, additive layout. All four algorithms colocate in
one new `Centrality.cls` (matches the `PageRank.cls` precedent of grouping related
algorithms). The Python wrapper methods extend `IRISGraphEngine` directly (matches
`engine.kg_PAGERANK()` precedent — methods on the engine, not a separate `Centrality`
Python class).

---

## Phase 0: Outline & Research

### Research questions

Three real unknowns that must be resolved before Phase 1:

**R1: Brandes' algorithm in pure ObjectScript over `^KG`** *(launched as `bg_6eb0716d`)*
- How to track predecessors π(v) and shortest-path counts σ(v) during BFS using IRIS process-private globals
- How to walk the BFS-order stack in reverse for δ accumulation
- Memory profile of `^||BC.preds(v, p)` on high-fanout graphs — what's the realistic budget per 256MB?
- Whether `^KG("in", 0, ...)` inbound traversal can simplify the reverse pass

**R2: Neo4j GDS centrality conventions for parameter parity** *(launched as `bg_08bf1e07`, ✅ complete)*
- Exact procedure signatures, default values, result column names for GDS `gds.degreeCentrality`,
  `gds.betweenness`, `gds.closeness`, `gds.eigenvector`
- networkx equivalent function signatures and disconnected-component handling
- Decision: which conventions to match for drop-in compatibility

**R3: Progress callback threading pattern with process-private globals** *(launched as `bg_e32ad240`, ✅ complete)*
- `^||CENT.progress` is process-private — Python's poll thread on a separate IRIS connection cannot see it
- Patterns evaluated:
  (a) Run ObjectScript in Python thread, poll from main thread on the same connection between batched calls
  (b) Use `JOB`/`%SYSTEM.Task` to spawn worker process; worker writes to regular `^IVG.progress(<jobid>)`; main process polls
  (c) Existing IVG patterns in `embed_nodes`, `load_obo`, `embed_edges`, `bulk_create_edges` — Python-driven loop calling per-batch ObjectScript with inline callback
- **Decision (resolved by research.md R3)**: pattern (c) — Python wrapper drives a per-source iteration loop calling `Graph.KG.Centrality.<Algo>Init` / `<Algo>ProcessSource` / `<Algo>Finalize` / `<Algo>Cleanup` ObjectScript helpers, firing `progress_callback(current, total)` between sources. No daemon thread, no JOB. Spec FR-022 was corrected to match this pattern; the original daemon-thread design was rejected.

**Output**: `research.md` consolidating findings. Format per template:
- Decision: [chosen approach]
- Rationale: [why]
- Alternatives considered: [what else was evaluated]

Each research item maps to one or more FRs in the spec — research findings refine the
implementation specifics, not the contract.

---

## Phase 1: Design & Contracts

**Prerequisites**: `research.md` complete

### Artifacts produced

**`data-model.md`** — entities and their relationships:
1. `Graph.KG.Centrality` — new ObjectScript class, 4 ClassMethods, no instance state
2. `^||CENT` — process-private global, layout: `^||CENT(-score, node) = ""` for descending sort
3. `^||BC` (Brandes-only) — process-private accumulators: `^||BC.bc(v)`, `^||BC.sigma(v)`, `^||BC.dist(v)`, `^||BC.preds(v, p)`, `^||BC.stack(idx)`, `^||BC.budget` counter
4. `^||CENT.progress(current, total)` — progress reporting global; lifecycle: created at run start, killed at run end
5. `^IVG.warnings("centrality", $H, source)` — durable warning log for memory-budget skips
6. `GraphStore` protocol — 4 new methods, 4 new capability keys
7. Pydantic input models in `_validate.py` — 4 new models (`DegreeCentralityInput`, `BetweennessInput`, `ClosenessInput`, `EigenvectorInput`)

**`contracts/centrality_protocol.py`** — full Python signatures for the 4 new `GraphStore`
methods with type annotations, docstrings, and IVGResult column specifications.

**`contracts/centrality_classmethods.cls.txt`** — ObjectScript signatures for the 4 new
`Graph.KG.Centrality` ClassMethods with parameter docs and return JSON shape.

**`quickstart.md`** — three usage paths:
1. Python — `engine.degree_centrality()`, etc., with progress callback example
2. Cypher — `CALL ivg.betweenness({sampleSize: 100, topK: 50}) YIELD node, score`
3. Bolt driver — round-trip via `bolt://localhost:7687`
4. networkx parity demonstration — same 100-node graph, same result rankings

**Agent context update**: Run `.specify/scripts/bash/update-agent-context.sh opencode`
to add Spec 162 entries to `AGENTS.md` "Recent Changes" and "Active Technologies" sections.

### Constitution re-check after design

After `data-model.md` and contracts are drafted, re-evaluate the gates:
- Library-First: ✅ all artifacts live inside `iris_vector_graph/` and `iris_src/src/`
- Compatibility-First: ✅ pure additive; existing tests + APIs untouched
- Test-First: ✅ Phase 1 design produces test scaffolding before Phase 2 implementation tasks
- IRIS Integration: ✅ test container is `gqs-ivg-test` per existing conftest; e2e covers all 10 user scenarios
- Simplicity: ✅ one new ClassMethod per algorithm, four new Python wrappers, no new abstractions
- Grounding Rule: ✅ all infrastructure facts traced to authoritative source files

---

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

No constitutional violations. This section intentionally empty.

The closest thing to "complexity" in this spec is the Python-driven per-source iteration
loop for `progress_callback` (Init / ProcessSource / Finalize / Cleanup ObjectScript
helpers driven from Python). It is justified by FR-022/FR-023 (matching existing IVG
`embed_nodes` / `load_obo` / `embed_edges` / `bulk_create_edges` callback convention) and
is **not** a new abstraction — it is the standard IVG pattern applied to a new set of
methods. The earlier daemon-thread design was rejected during R3 research because
process-private globals are not visible across IRIS connections. Full design captured in
research R3 and `data-model.md`.

---

## Out-of-Scope (Reaffirmed)

These items are explicitly **not** addressed by this plan and remain deferred:
- Article Rank, Katz, HITS — candidate for follow-up spec 166 if customer demand emerges
- Weighted Betweenness/Closeness (Dijkstra-based) — Phase 2; v1 rejects `weighted=true` (FR-029)
- `mutate` mode (writing centrality scores back as node properties) — separate method, separate spec
- Approximate Eigenvector via random projection — not needed (power iteration converges in O(30) iters)
- Article Rank's PageRank-with-different-damping variant — collapses into existing PageRank

---

## Stop Conditions

This `/speckit.plan` execution stops at end of Phase 1 (data-model + contracts + quickstart
+ agent-context update). It does **not** generate `tasks.md` — that is `/speckit.tasks`'s job.
