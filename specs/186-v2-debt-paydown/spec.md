# Feature Specification: v2.0.0 Technical-Debt Paydown

**Feature Branch**: `186-v2-debt-paydown`
**Created**: 2026-05-31
**Status**: Draft
**Input**: A pre-v2.0.0 architecture audit (codebase-memory knowledge graph + filesystem scan) surfaced concentrated structural debt: an 8K-line god module (`engine.py`), a 777-line / cyclomatic-211 translator function, a 433-line procedural dispatch chain, an 8×3 algorithm-dispatch duplication lattice, two 1.3K+-line ObjectScript god classes, and ~27 silent error-swallowing sites. v2.0.0 is a major bump, so **breaking public-API/import-path changes are explicitly in scope** (per owner decision 2026-05-31). Pay this down now, before the version is cut.

## Context: the measured problem

All metrics below are from the knowledge-graph scan (`iris-vector-graph`, 33,378 nodes) cross-checked against the working tree on 2026-05-31.

| Smell | Evidence | Severity |
|---|---|---|
| God module | `engine.py` = **8,073 lines**, `IRISGraphEngine` = **217 methods** (163 public + 54 private) | HIGH |
| Complexity bomb | `translate_expression` — **cx 211, lines 2713–3489 (777 lines)**, `cypher/translator.py` | HIGH |
| Procedural dispatch | `_try_system_procedure` — **433 lines, 2140–2572**, `engine.py` (20+ inline procedure branches) | HIGH |
| Translator hotspots | `translate_to_sql` (cx 67), `translate_relationship_pattern` (cx 57/381L), `translate_subquery_call` (cx 53/198L), `translate_boolean_expression` (cx 42) | HIGH |
| Dense kernel | `_betweenness_gref` — cx 35, 152L, `stores/iris_sql_store.py:941` | MEDIUM |
| Dispatch duplication | 8 algorithms × 3 tiers (Rust ▸ ObjectScript ▸ Python) scattered across `engine.py` / `iris_sql_store.py` / `arno_bridge.py` / `lazy_kg.py`; Arno-detect boilerplate repeated 4× | MEDIUM |
| ObjectScript god class | `Graph/KG/NKGAccel.cls` = **1,629 lines**, `Graph/KG/Traversal.cls` = **1,302 lines** | MEDIUM |
| Copy-paste | `Graph/KG/Communities.cls` ~35% duplicated skeleton across TriangleCountJson / KCoreJson / SCCJson | MEDIUM |
| Silent error swallow | `Traversal.cls:70,106` (`Try{}Catch{}`), `PageRank.cls:22` (`Catch{Return "[]"}`); Python `iris_sql_store.py:60,64,263,314`, `arno_bridge.py:542`, `bulk_loader.py:392` | MEDIUM |
| Bridge-rule landmine | `Language=python` + `iris.gref()`/`iris.cls()` in `PyOps.cls`, `MCPTools.cls`, `Communities.cls`, `Traversal.cls`, `EdgeScan.cls` (the latter self-marked DEPRECATED) | LOW–MEDIUM |
| Hardcoded port `1972` | `engine.py:177,195`, `bulk_loader.py`, `cypher_api.py:135` (all overridable) | LOW |

**Clean (do not touch / regression-guard only):** zero TODO/FIXME/HACK in non-test code; zero large commented-out blocks; process-private globals all killed on entry/exit.

## Guiding principles

1. **Behavior-preserving.** Every phase must leave the full unit + e2e suite green (baseline: 1531 unit passing). No algorithm output may change — centrality/community parity gates (Pearson > 0.85 vs networkx, ARI gates) must hold byte-for-comparable.
2. **Reviewable in isolation.** Each phase is an independent PR-sized unit with its own acceptance test. No "big bang" rewrite.
3. **Simplifier during execution, not before.** The `code-simplifier` agent (`/simplify`) handles the *mechanical* sub-steps (dead code, duplicate conditionals) on git-dirty files inside a phase. It does **not** do structural decomposition — that is authored deliberately.
4. **Breaking changes are allowed but must be cataloged.** Every changed public symbol / import path goes into `docs/migration/v2.0.0.md` with a before→after mapping and (where cheap) a deprecation shim.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A contributor can understand the Cypher translator (Priority: P1)

A new contributor opens `cypher/translator.py` to add an expression type and can locate, read, and unit-test the relevant branch without holding 777 lines in their head.

**Why P1**: `translate_expression` (cx 211) is the highest per-branch risk in the codebase and blocks safe evolution of the query layer — the core product surface.

**Independent Test**: after decomposition, no function in `cypher/translator.py` exceeds **cyclomatic complexity 25** or **120 lines**; the full Cypher e2e + translator unit suite passes unchanged.

### User Story 2 — The engine is navigable by domain (Priority: P1)

A contributor looking for vector-search logic finds it in a vector-search module, not buried among 217 methods of unrelated concern.

**Why P1**: `engine.py` (8,073 lines) is the import target for nearly every caller; its god-object shape is the root maintainability blocker for v2.0.0.

**Independent Test**: no single Python module under `iris_vector_graph/` (excluding `browser_static/`) exceeds **2,000 lines**; `IRISGraphEngine` retains a thin public facade (delegating) but its implementation is split across domain modules; the full suite passes; `docs/migration/v2.0.0.md` lists every moved public symbol.

### User Story 3 — Adding an algorithm touches one dispatch site (Priority: P2)

A contributor adds a new graph algorithm and wires Rust/ObjectScript/Python tiers through a single dispatcher, not by copy-pasting a 3-tier wrapper into four files.

**Why P2**: high leverage for future algorithm work, but the current duplication is *working* code — lower urgency than the god-object/complexity smells.

**Independent Test**: a single `AlgorithmDispatcher` abstraction owns tier selection; Arno-capability detection exists in exactly **one** place (not 4); adding a stub algorithm requires editing ≤ 2 files; all centrality/community parity gates hold.

### User Story 4 — Failures are observable (Priority: P2)

When NKG rebuild, cache invalidation, or Arno detection fails, the failure is logged with context instead of vanishing.

**Why P2**: silent `Catch{}` / `except: pass` sites turn real failures into mysterious empty results — a debugging tax, but not a correctness bug today.

**Independent Test**: no `Try{}Catch{}` with an empty body and no bare `except Exception: pass` without a log line remains in `Graph/KG/*.cls` or `iris_vector_graph/**/*.py` (intentional fallbacks must log at WARN with context). A grep-based test enforces this.

### User Story 5 — ObjectScript algorithm classes are reviewable (Priority: P3)

The two ObjectScript god classes are split by responsibility and the Communities duplication is extracted to shared helpers.

**Why P3**: real debt, but the ObjectScript layer is less-frequently edited and the classes are internally cohesive; lowest urgency.

**Independent Test**: `NKGAccel.cls` and `Traversal.cls` each drop below **800 lines** (or are split into cohesive sub-classes); Communities `BuildSymAdj`/`EmitTopKJson` helpers exist and the three community algorithms call them; all ObjectScript-compiled e2e tests pass.

### Edge cases

- **Embedded-Python / SQL-function path must keep working.** Splitting modules must not break the `Language=python` SQL-function dispatch (Leiden/closeness server-side paths). Regression-guard with the existing server-side parity tests.
- **ObjectScript callers of the engine.** `IVG.CypherEngine.cls` and MCP tools call into the Python layer; any import-path change must keep those entry points intact (the AGENTS.md "works from ObjectScript before Python wrapping" rule).
- **Deprecation shims.** Where a public import path moves, a re-export shim in the old location (emitting `DeprecationWarning`) is preferred over a hard break, unless the symbol is clearly internal.

## Requirements *(mandatory)*

### Functional

- **FR-001**: No function in `cypher/translator.py` SHALL exceed cyclomatic complexity 25 or 120 lines after Phase B. `translate_expression` MUST be decomposed into per-expression-type handlers (literal, identifier, function-call, binary-op, list/map, CASE, etc.).
- **FR-002**: `_try_system_procedure` SHALL be replaced by a handler-registry dispatch (`PROCEDURE_HANDLERS: dict[str, Callable]`); each handler is independently unit-testable.
- **FR-003**: No Python module (excluding `browser_static/`) SHALL exceed 2,000 lines after Phase C. `IRISGraphEngine` implementation SHALL be split across domain modules (query, schema, algorithms, embeddings, temporal); the public class remains a facade.
- **FR-004**: A single `AlgorithmDispatcher` SHALL own Rust/ObjectScript/Python tier selection; Arno-capability detection SHALL exist in exactly one location.
- **FR-005**: Every error-suppression site SHALL either re-raise, return a typed error, or log at WARN with context. Empty `Catch{}` and bare `except: pass` are prohibited.
- **FR-006**: All public-API/import-path changes SHALL be documented in `docs/migration/v2.0.0.md` with before→after mapping; non-internal moves SHALL provide a deprecation re-export shim where feasible.
- **FR-007**: ObjectScript Communities algorithms SHALL share `BuildSymAdj` and `EmitTopKJson` helpers (no copy-pasted graph-load/top-K skeleton).
- **FR-008**: `NKGAccel.cls` and `Traversal.cls` SHALL each be ≤ 800 lines or split into cohesive sub-classes.
- **FR-009 (regression gate, all phases)**: The full unit suite (≥ 1531 passing) and the centrality/community parity e2e gates SHALL pass after every phase. Algorithm numeric outputs MUST NOT change.
- **FR-010**: Bridge-rule landmines (`Language=python` methods using `iris.gref()`/`iris.cls()` in `Graph.KG.*`) SHALL be documented inline with a one-line justification of why they are bridge-safe (SQL-function-path-only), or refactored to remove the forbidden call. `EdgeScan.cls` DEPRECATED method SHALL be removed if no live caller exists.

### Non-functional

- **NFR-001**: Net behavior change = zero. This is a refactor; no new features, no new dependencies.
- **NFR-002**: Each phase is a self-contained branch/PR with its own green test run.
- **NFR-003**: Hardcoded `1972` defaults are LOW priority and OUT of scope unless trivially co-located with other Phase-D changes.

## Phasing *(execution order — risk-and-leverage sorted)*

> Detailed task breakdown lives in `tasks.md`. This is the phase map.

- **Phase A — Observability & safety net (low risk, enables the rest).** Add the grep-based "no silent swallow" test (FR-005) and the "no module > 2000 lines / no fn > cx25" guard tests *first, as xfail*, so later phases flip them to pass. Add logging to the silent sites. Snapshot current algorithm outputs as golden fixtures for the parity gate.
- **Phase B — Translator decomposition (highest leverage).** Break `translate_expression` (cx 211) and the four other translator hotspots into handler functions. `/simplify` the touched files. Flip the translator complexity guard to pass.
- **Phase C — Engine split (largest, breaking).** Extract `IRISGraphEngine` into domain mixins/modules behind a facade; relocate `_try_system_procedure` to a handler registry (FR-002). Write `docs/migration/v2.0.0.md`. Add deprecation shims.
- **Phase D — Dispatch consolidation.** Introduce `AlgorithmDispatcher`; collapse the 8×3 duplication; single Arno-detect. `/simplify` the dispatch files.
- **Phase E — ObjectScript cleanup.** Split `NKGAccel.cls` / `Traversal.cls`; extract Communities helpers; document/refactor bridge landmines; drop dead `EdgeScan` method.

Each phase independently shippable; v2.0.0 can cut after any prefix (A→E) — later phases can land in 2.0.x if needed.

## Success Criteria *(mandatory, measurable)*

- **SC-001**: Largest Python module (excl. `browser_static/`) ≤ 2,000 lines (from 8,073). *[Phase C]*
- **SC-002**: Max function cyclomatic complexity in `cypher/translator.py` ≤ 25 (from 211). *[Phase B]*
- **SC-003**: Zero empty `Catch{}` and zero unlogged `except: pass` in `Graph.KG.*.cls` and `iris_vector_graph/**/*.py`. *[Phase A]*
- **SC-004**: Arno-capability detection in exactly 1 location (from 4); adding a stub algorithm touches ≤ 2 files. *[Phase D]*
- **SC-005**: `NKGAccel.cls` and `Traversal.cls` each ≤ 800 lines or split. *[Phase E]*
- **SC-006**: Unit suite ≥ 1531 passing and all parity e2e gates green after **every** phase. *[All]*
- **SC-007**: `docs/migration/v2.0.0.md` enumerates 100% of moved public symbols. *[Phase C]*

## Out of scope

- New algorithms, new query features, new storage backends.
- The `Graph.KG.*` → `IVG.Core.*` ObjectScript namespace rename (its own future spec per AGENTS.md) — Phase E only splits/dedups, it does not rename packages.
- Performance tuning (covered by specs 184/185 and the DRKG scale work).
- Hardcoded-port cleanup beyond incidental co-location.
