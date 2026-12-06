# Tasks: v2.0.0 Technical-Debt Paydown (Spec 186)

**Legend**
- 🤖 = candidate for `/simplify` (code-simplifier agent, behavior-preserving) once files are dirty
- ✍️ = deliberate manual authoring (structural — simplifier won't do this)
- 🧪 = test/guard task
- Each task lists: target `file:line`, acceptance, and dependency.

Baseline before starting: `pytest` → record pass count (expect ≥1531). Tag git `pre-186-baseline`.

---

## Phase A — Observability & safety net  *(do first; unblocks parity checks)*

- [ ] **A1** 🧪 Golden-output fixtures for parity gate. Capture current outputs of degree/betweenness/closeness/eigenvector centrality + leiden/triangle/scc/kcore on karate + ER(500) into `tests/fixtures/algo_golden/`. Acceptance: a new `tests/regression/test_algo_golden.py` asserts post-refactor outputs match within existing Pearson/ARI tolerances. Dep: none.
- [ ] **A2** 🧪 Guard test `tests/regression/test_module_size.py` — assert no `iris_vector_graph/**/*.py` (excl. `browser_static`) > 2000 lines, no `iris_src/src/Graph/KG/*.cls` > 800 lines. Mark `@pytest.mark.xfail(reason="186 Phase C/E")` initially. Dep: none.
- [ ] **A3** 🧪 Guard test `tests/regression/test_complexity.py` — assert max cyclomatic complexity in `cypher/translator.py` ≤ 25 (use `radon cc` or `ast`-based counter). Mark `xfail` initially. Dep: none.
- [ ] **A4** 🧪 Guard test `tests/regression/test_no_silent_swallow.py` — grep `Graph.KG.*.cls` for empty `Catch {}` and `iris_vector_graph/**/*.py` for `except Exception:\s*\n\s*pass` with no adjacent log. Mark `xfail` initially. Dep: none.
- [ ] **A5** ✍️ Add WARN logging to ObjectScript silent catches: `Traversal.cls:70` (BuildNKG), `:106` (InvalidateAdjCache), BFS fallbacks `:464,497,547,657`; `PageRank.cls:22` (`Catch{Return "[]"}` → log + return typed error string). Acceptance: A4 ObjectScript half flips green. Dep: A4.
- [ ] **A6** ✍️ Add WARN logging to Python silent suppressions: `iris_sql_store.py:60,64,263,314` (Arno detect — log once at debug, keep fallback), `arno_bridge.py:542` (cache invalidation), `bulk_loader.py:392` (connection cleanup). Acceptance: A4 Python half flips green. Dep: A4.

---

## Phase B — Translator decomposition  *(highest leverage)*

Target: `iris_vector_graph/cypher/translator.py` (3,910 lines).

- [ ] **B1** ✍️ Decompose `translate_expression` (lines **2713–3489**, cx 211) into a dispatch on expression node type → per-type handler functions (`_expr_literal`, `_expr_identifier`, `_expr_function_call`, `_expr_binary_op`, `_expr_list`, `_expr_map`, `_expr_case`, `_expr_subscript`, …). Keep a thin `translate_expression` that routes. Acceptance: each handler ≤ 120 lines / cx ≤ 25; Cypher e2e + translator unit suite unchanged. Dep: A1, A3.
- [ ] **B2** ✍️ Decompose `translate_relationship_pattern` (lines **2136–2516**, cx 57, 381L) — extract direction handling, var-length expansion, EdgeScan-CTE construction, temporal-bound application into named helpers. Acceptance: ≤ 120L/cx25 each; suite green. Dep: A1.
- [ ] **B3** ✍️ Decompose `translate_to_sql` (line **1084**, cx 67, 305L) — extract clause-orchestration stages (MATCH/WHERE/WITH/RETURN assembly) into helpers. Acceptance: ≤cx25; suite green. Dep: A1.
- [ ] **B4** ✍️ Decompose `translate_subquery_call` (line **1866**, cx 53, 198L) and `translate_boolean_expression` (cx 42, 148L). Acceptance: ≤cx25; suite green. Dep: A1.
- [ ] **B5** 🤖 Run `/simplify iris_vector_graph/cypher/translator.py` to remove any dead branches / duplicate conditionals exposed by B1–B4. Acceptance: no behavior change; suite green. Dep: B1–B4.
- [ ] **B6** 🧪 Flip `test_complexity.py` (A3) from xfail → pass. Acceptance: SC-002 met. Dep: B1–B5.

---

## Phase C — Engine split  *(largest; breaking changes OK)*

Target: `iris_vector_graph/engine.py` (8,073 lines, `IRISGraphEngine` 163 public + 54 private).

- [ ] **C1** ✍️ Map the 217 methods to domains. Produce `specs/186-v2-debt-paydown/engine-method-map.md`: each method → {query | schema | algorithms | embeddings | temporal | vector | snapshot | admin}. Acceptance: every method assigned exactly one domain. Dep: none.
- [ ] **C2** ✍️ `_try_system_procedure` (lines **2140–2572**, 433L) → `PROCEDURE_HANDLERS: dict[str, Callable]` in a new `engine_procedures.py`; one handler fn per procedure type; `_try_system_procedure` becomes a registry lookup. Acceptance: FR-002; each handler unit-tested; suite green. Dep: C1.
- [ ] **C3** ✍️ Extract domain mixins/modules — `engine/_query.py`, `engine/_schema.py`, `engine/_algorithms.py`, `engine/_embeddings.py`, `engine/_temporal.py`, `engine/_vector.py`, `engine/_snapshot.py`. `IRISGraphEngine` composes them (mixin inheritance or delegation). Public method signatures + `from iris_vector_graph import IRISGraphEngine` import path UNCHANGED. Acceptance: SC-001 (no module > 2000L); suite green. Dep: C1, C2.
- [ ] **C4** ✍️ `docs/migration/v2.0.0.md` — before→after for any moved public symbol; deprecation re-export shims in old locations emitting `DeprecationWarning`. Acceptance: SC-007 (100% coverage); a test imports every old path and asserts it still resolves. Dep: C3.
- [ ] **C5** 🧪 Regression: confirm `IVG.CypherEngine.cls` + MCP tools still reach the Python layer (ObjectScript-callers edge case). Dep: C3.
- [ ] **C6** 🤖 `/simplify` the new `engine/` modules. Dep: C3.
- [ ] **C7** 🧪 Flip `test_module_size.py` (A2) Python half → pass. Acceptance: SC-001. Dep: C3.

---

## Phase D — Dispatch consolidation

Targets: `engine.py` (algo entry points), `stores/iris_sql_store.py`, `stores/arno_bridge.py`, `stores/lazy_kg.py`.

- [ ] **D1** ✍️ Single Arno-capability detection. Collapse the 4 repeated detect/`except` sites (`iris_sql_store.py:60,64,263,314`) into one `ArnoCapabilities` probe (cached). Acceptance: SC-004 detect-count = 1; suite green. Dep: A6.
- [ ] **D2** ✍️ `AlgorithmDispatcher` protocol — `run(algo, *, prefer=("rust","objectscript","python"))` resolving tiers in one place. Migrate degree/betweenness/closeness/eigenvector + leiden/triangle/scc/kcore wrappers to call it. Acceptance: adding a stub algo touches ≤2 files (SC-004); parity gates (A1) hold. Dep: D1.
- [ ] **D3** 🤖 `/simplify` the dispatch files to remove the now-redundant per-algorithm 3-tier wrappers. Acceptance: no behavior change; suite green. Dep: D2.

---

## Phase E — ObjectScript cleanup  *(lowest urgency)*

- [ ] **E1** ✍️ Extract Communities helpers — `BuildSymAdj()` (symmetrized adjacency from `^NKG`) and `EmitTopKJson(sortGlobal, dataGlobal, topK)` (negative-key descending top-K). Migrate `TriangleCountJson`/`KCoreJson`/`SCCJson` to call them. Acceptance: FR-007; `Communities.cls` shrinks ~60–180L; community e2e parity holds. Dep: A1.
- [ ] **E2** ✍️ Split `Traversal.cls` (**1,302L**) → `Traversal` (BFS) + `ShortestPath` + `TemporalTraversal` (or cohesive sub-classes). Update callers (`engine.py` algo paths, `IVG.CypherEngine`, translator BFS bridge). Acceptance: each ≤ 800L; traversal/shortest-path/temporal e2e green. Dep: C5.
- [ ] **E3** ✍️ Split `NKGAccel.cls` (**1,629L**) → build / cache / Rust-FFI cohesive units. Acceptance: each ≤ 800L; NKG + arno e2e green. Dep: E2 (shared callers).
- [ ] **E4** ✍️ Bridge-landmine hygiene (FR-010): add one-line justification comment to each `Language=python` method in `PyOps.cls`/`MCPTools.cls`/`Communities.cls`/`Traversal.cls` stating it is SQL-function-path-only and never reached via the external bridge; remove `EdgeScan.cls:103` DEPRECATED method if `grep` finds no live caller. Acceptance: comments present; dead method gone or kept-with-reason. Dep: none.
- [ ] **E5** 🧪 Flip `test_module_size.py` (A2) ObjectScript half → pass. Acceptance: SC-005. Dep: E2, E3.

---

## Exit criteria (all phases)

- [ ] All A2/A3/A4 guard tests flipped to **pass** (SC-001/002/003/005).
- [ ] `test_algo_golden.py` green — zero numeric drift (FR-009, SC-006).
- [ ] Unit suite ≥ 1531 passing; centrality/community/traversal/temporal e2e green.
- [ ] `docs/migration/v2.0.0.md` complete (SC-007).
- [ ] CHANGELOG entry for v2.0.0 listing the breaking import-path moves.

## Effort estimate (rough)

| Phase | Effort | Risk |
|---|---|---|
| A | 0.5 day | low |
| B | 1.5 days | medium (well-tested surface) |
| C | 2–3 days | high (breaking, largest) |
| D | 1 day | medium |
| E | 1.5 days | medium (ObjectScript recompile churn) |

Shippable prefix: **A→B** alone already retires the two HIGH-severity complexity smells; C is the headline god-object fix; D/E can slip to 2.0.x.
