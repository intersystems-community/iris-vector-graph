# Tasks: AQL Parser and Translator — Spec 157

**Input**: Design documents from `specs/157-aql-parser/`  
**Spec**: `specs/157-aql-parser/spec.md` | **Plan**: `specs/157-aql-parser/plan.md`

---

## Phase 1: Setup

**Purpose**: Create package skeleton. Unblocks all subsequent phases.

- [ ] T001 Create `iris_vector_graph/cypher/aql/` package directory with empty `iris_vector_graph/cypher/aql/__init__.py`
- [ ] T002 Create empty stub files: `iris_vector_graph/cypher/aql/lexer.py`, `iris_vector_graph/cypher/aql/ast.py`, `iris_vector_graph/cypher/aql/parser.py`, `iris_vector_graph/cypher/aql/translator.py`
- [ ] T003 Create empty test files: `tests/unit/test_aql_lexer.py`, `tests/unit/test_aql_parser.py`, `tests/unit/test_aql_translator.py`, `tests/e2e/test_aql_e2e.py`
- [ ] T004 Verify `from iris_vector_graph.cypher.aql import translate_aql` raises `ImportError` (not `ModuleNotFoundError`) — stubs exist but not yet implemented

**Checkpoint**: Package structure exists; imports fail cleanly on missing implementation.

---

## Phase 2: Foundational — AQL Lexer + AST (Blocking Prerequisite)

**Purpose**: `AQLLexer` and AQL AST dataclasses must exist before parser or translator can be implemented or tested.

- [ ] T005 Implement `AQLTokenType` enum (all keywords, operators, delimiters, literals) in `iris_vector_graph/cypher/aql/lexer.py` — reference `antlr/grammars-v4/aql/ArangoDbLexer.g4` for completeness; required tokens: FOR, IN, OUTBOUND, INBOUND, ANY, RETURN, FILTER, LET, SORT, LIMIT, COLLECT, WITH, COUNT, INTO, GRAPH, SHORTEST_PATH, TO, DISTINCT, ASC, DESC, AND, OR, NOT, NULL, TRUE, FALSE, ALL, AGGREGATE
- [ ] T006 Implement `AQLToken` dataclass (`kind`, `value`, `line`, `column`) in `iris_vector_graph/cypher/aql/lexer.py`
- [ ] T007 Implement `AQLLexer.__init__(self, source: str)` and `AQLLexer.tokenize() → list[AQLToken]` in `iris_vector_graph/cypher/aql/lexer.py` — strip `/* */` and `//` comments; tokenize integers, floats, single-quoted/double-quoted/backtick strings; tokenize `@name` as BIND_VAR; tokenize `@@name` as DYN_COLLECTION; tokenize `..` as RANGE before individual `.`
- [ ] T008 [P] Implement all AQL AST dataclasses in `iris_vector_graph/cypher/aql/ast.py`: `AQLQuery`, `ForClause`, `ShortestPathClause`, `FilterClause`, `LetClause`, `CollectClause`, `SortClause`, `LimitClause`, `ReturnClause`, `AQLDirection` enum (OUTBOUND/INBOUND/ANY)
- [ ] T009 [P] Implement all AQL expression dataclasses in `iris_vector_graph/cypher/aql/ast.py`: `AQLVariable`, `AQLPropertyAccess`, `AQLKeyAccess`, `AQLBindVar`, `AQLLiteral`, `AQLBinaryOp`, `AQLUnaryOp`, `AQLFunctionCall`, `AQLObjectLiteral`, `AQLArrayLiteral`
- [ ] T010 Implement `AQLParseError(message, line, column)` in `iris_vector_graph/cypher/aql/__init__.py`
- [ ] T011 Implement `AQLTranslationError(message, aql_construct)` in `iris_vector_graph/cypher/aql/__init__.py`
- [ ] T012 Write lexer unit tests in `tests/unit/test_aql_lexer.py`: (a) verify each of the 27 FR-001 keywords tokenizes as the correct `AQLTokenType` — FOR, IN, OUTBOUND, INBOUND, ANY, RETURN, FILTER, LET, SORT, LIMIT, COLLECT, WITH, COUNT, INTO, GRAPH, SHORTEST_PATH, TO, DISTINCT, ASC, DESC, AND, OR, NOT, NULL, TRUE, FALSE, AGGREGATE; (b) integer/float literals; (c) single/double/backtick-quoted strings; (d) `@bindvar` as BIND_VAR; (e) `@@collection` as DYN_COLLECTION; (f) `..` as RANGE operator not two DOTs; (g) `==` as operator not two `=`; (h) `/* block comment */` and `// line comment` stripped — all must PASS before parser work begins

**Checkpoint**: `AQLLexer("FOR v IN 1..3 OUTBOUND @s g RETURN v._key").tokenize()` produces correct token stream. All T012 tests pass.

---

## Phase 3: US3+US2 — Parser Core (Bind Vars + FILTER)

**Goal**: AQL string → `AQLQuery` AST for the core traversal + filter patterns (US2, US3).

**Independent test**: `translate_aql("FOR v IN 1..2 OUTBOUND @s g FILTER v.x == 'y' RETURN v._key", bind_vars={"s":"n1"})` returns cypher string containing `WHERE` and params dict with `s="n1"`.

- [ ] T013 [US2] [US3] Write parser unit test stubs in `tests/unit/test_aql_parser.py` that FAIL — test `AQLParser` on: basic FOR traversal, FILTER with `==`, `@bindvar` in start position, RETURN with `v._key` — assert `AQLQuery.for_clause` has correct `vertex_var`, `min_depth`, `max_depth`, `direction`
- [ ] T014 [US2] [US3] Implement `AQLParser.__init__(self, tokens: list[AQLToken])` and core `parse()` method in `iris_vector_graph/cypher/aql/parser.py` — return `AQLQuery` root node
- [ ] T015 [US2] [US3] Implement `_parse_for_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `FOR v IN min..max DIR start g` and `FOR v, e IN ...` and `FOR v, e, p IN ...`; raise `AQLParseError` on nested FOR
- [ ] T016 [US2] [US3] Implement `_parse_filter_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle comparison operators `== != < <= > >= =~ !~`, `AND OR NOT`, `IN` list, `null`, `true`, `false`
- [ ] T017 [US2] [US3] Implement `_parse_expression()` in `iris_vector_graph/cypher/aql/parser.py` — handle property access `v.name`, `v._key`, `v._id`, `v._rev`, function calls `LENGTH(...)`, `CONTAINS(...)`, object literals `{ id: v._key }`, array literals `[...]`, bind vars `@name`, string/int/float/bool/null literals
- [ ] T018 [US2] [US3] Implement `_parse_return_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `RETURN v._key`, `RETURN v.name, e.weight`, `RETURN { id: v._key, name: v.name }`, `RETURN DISTINCT`
- [ ] T019 [US2] [US3] Verify T013 parser tests now pass

**Checkpoint**: Parser produces `AQLQuery` with correct `ForClause`, `FilterClause`, `ReturnClause` for basic traversal + filter queries.

---

## Phase 4: US1+US7 — Translator Core + Engine Integration (P0 Gate)

**Goal**: `translate_aql()` works end-to-end; `engine.execute_aql()` returns `IVGResult`.

**Independent test (US1)**: `engine.execute_aql("FOR v IN 1..3 OUTBOUND @s GRAPH 'g' RETURN v._key", bind_vars={"s":"mesh:D003924"})` returns `IVGResult` with no error against live IRIS.

- [ ] T020 [US1] Write translator unit test stub in `tests/unit/test_aql_translator.py` that FAILS — assert `translate_aql("FOR v IN 1..3 OUTBOUND @start g RETURN v._key", bind_vars={"start":"n1"})` returns `(cypher_str, {"start":"n1"})` where cypher_str contains `MATCH` and `WHERE`
- [ ] T021 [US1] [US7] Implement `AQLTranslator.translate(aql_query, bind_vars) → CypherQuery` in `iris_vector_graph/cypher/aql/translator.py` — translate `ForClause` to `MatchClause` + `WhereClause` with start node filter; map `AQLDirection` → `Direction`; handle GRAPH 'name' (emit UserWarning) and collection list (set `types=collections`)
- [ ] T022 [US1] [US7] Implement `_translate_expression(expr, bind_vars) → Cypher AST node` in `iris_vector_graph/cypher/aql/translator.py` — map `AQLPropertyAccess` → `PropertyReference`; `AQLBindVar` → param lookup; `AQLKeyAccess._key/_id` → `PropertyReference(node_id)`; `AQLKeyAccess._rev` → `UserWarning` + drop; `AQLLiteral` → `Literal`; `AQLBinaryOp` → `BooleanExpression`
- [ ] T023 [US1] [US7] Implement `_translate_function(fn) → Cypher expression` in `iris_vector_graph/cypher/aql/translator.py` — map all 20+ AQL functions per spec table; raise `AQLTranslationError` for unmapped functions with `aql_construct=fn.name`
- [ ] T024 [US1] [US7] Implement `_translate_return(return_clause) → ReturnClause` in `iris_vector_graph/cypher/aql/translator.py` — flatten `AQLObjectLiteral` to individual `ReturnItem`s with aliases; map `v._key`/`v._id` to `node_id`
- [ ] T024a [US1] [US7] Implement `_cypher_ast_to_str(cypher_ast, params) → str` in `iris_vector_graph/cypher/aql/translator.py` — serialize a `CypherQuery` AST to a Cypher string (e.g. `"MATCH (start)-[*1..3]->(v) WHERE start.node_id = $start RETURN v.node_id AS v_key"`); walk `MatchClause`, `WhereClause`, `ReturnClause`, `OrderByClause`, `WithClause`, skip/limit; this is the human-readable output of `translate_aql()`
- [ ] T025 [US1] [US7] Implement `translate_aql(aql, bind_vars) → (str, dict)` public function in `iris_vector_graph/cypher/aql/__init__.py` — wire `AQLLexer` → `AQLParser` → `AQLTranslator` → call `_cypher_ast_to_str(cypher_ast, resolved_params)` → return `(cypher_string, resolved_params_dict)`
- [ ] T026 [US1] [US7] Add `execute_aql(self, aql, bind_vars=None) → IVGResult` to `IRISGraphEngine` in `iris_vector_graph/engine.py` — calls `translate_aql(aql, bind_vars or {})` then `self.execute_cypher(cypher, parameters=params)`
- [ ] T027 [US1] [US7] Add `translate_aql` to exports in `iris_vector_graph/__init__.py`
- [ ] T028 [US1] [US7] Verify T020 translator unit test now passes
- [ ] T029 [US7] Write `tests/e2e/test_aql_e2e.py` — US7 test: `engine.execute_aql("FOR v IN 1..2 OUTBOUND @s GRAPH 'g' RETURN v._key", bind_vars={"s":"mesh:D003924"})` returns `IVGResult` with `result.error is None` — uses `iris_connection` fixture; `SKIP_IRIS_TESTS=false`
- [ ] T030 [US1] Run e2e test T029 against live `iris_vector_graph` container — must pass

**Checkpoint (P0 Gate)**: US1 and US7 pass. `execute_aql` works end-to-end. This is the MVP.

---

## Phase 5: US2+US3 — Filter and Bind Var Translator

**Goal**: FILTER clauses and `@bindVar` round-trip correctly through translator.

**Independent test (US2)**: `translate_aql("FOR v IN 1..2 OUTBOUND @s g FILTER v.organism == 'human' RETURN v._key", bind_vars={"s":"n1"})` produces cypher with `WHERE` containing `organism` and `"human"` (or `?`).

- [ ] T031 [US2] [US3] Implement `_translate_filter_clauses(filters, bind_vars)` in `iris_vector_graph/cypher/aql/translator.py` — AND-chain multiple FilterClauses into single WhereClause; add to existing start-node WhereClause condition
- [ ] T032 [US2] [US3] Write and verify US2 test in `tests/unit/test_aql_translator.py`: FILTER with `==`, `!=`, `<`, `>`, `AND`, `OR`, `NOT`, `IN [...]`, `null` comparison, `=~` (regex match), `!~` (regex not match) — assert WHERE clause present in output and each operator maps to the Cypher equivalent per spec function table
- [ ] T033 [US3] Write and verify US3 test in `tests/unit/test_aql_translator.py`: `@start` and `@name` bind vars appear in params dict with correct values; `@start` resolves to start node WHERE condition

**Checkpoint**: US2 and US3 unit tests pass.

---

## Phase 6: US4 — SORT, LIMIT, SKIP

**Goal**: SORT, LIMIT with offset, LIMIT without offset translate correctly.

**Independent test**: Output cypher contains `ORDER BY ... DESC` and `SKIP 5 LIMIT 10` for input with `SORT e.conf DESC` and `LIMIT 5, 10`.

- [ ] T034 [US4] Implement `_parse_sort_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `SORT expr ASC`, `SORT expr DESC`, multiple sort items
- [ ] T035 [US4] Implement `_parse_limit_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `LIMIT n` and `LIMIT offset, count`
- [ ] T036 [US4] Implement `_translate_sort(sort_clause)` in `iris_vector_graph/cypher/aql/translator.py` — map to `OrderByClause` with `OrderByItem(expr, ascending)` items
- [ ] T037 [US4] Implement limit/skip in `_build_cypher_query()` in `iris_vector_graph/cypher/aql/translator.py` — set `CypherQuery(skip=offset, limit=count)`
- [ ] T038 [US4] Write and verify US4 test in `tests/unit/test_aql_translator.py`

**Checkpoint**: US4 unit test passes.

---

## Phase 7: US5 — SHORTEST_PATH

**Goal**: `FOR v IN OUTBOUND SHORTEST_PATH start TO end GRAPH 'g' RETURN p` translates to `shortestPath` Cypher pattern.

**Independent test**: Output cypher contains `shortestPath` or `shortest` for SHORTEST_PATH input.

- [ ] T039 [US5] Implement `_parse_shortest_path_clause()` in `iris_vector_graph/cypher/aql/parser.py` — detect `FOR v IN DIR SHORTEST_PATH start TO end` pattern
- [ ] T040 [US5] Implement `_translate_shortest_path(clause, bind_vars)` in `iris_vector_graph/cypher/aql/translator.py` — map to `MatchClause` with `VariableLength(shortest=True)` + two WhereClause conditions for start and end nodes
- [ ] T041 [US5] Write and verify US5 test in `tests/unit/test_aql_translator.py`

**Checkpoint**: US5 unit test passes.

---

## Phase 8: US6 — Error Cases (Fail-Fast)

**Goal**: All unsupported constructs raise `AQLTranslationError` immediately with correct `aql_construct`.

**Independent test**: `translate_aql("FOR v IN 1..2 OUTBOUND @s g SEARCH v.name == 'TP53' RETURN v")` raises `AQLTranslationError` with `aql_construct == "SEARCH"`.

- [ ] T042 [US6] Implement `@@collection` detection in `AQLParser` — raise `AQLTranslationError("dynamic collection binding not supported", aql_construct="@@collection")` when DYN_COLLECTION token is encountered
- [ ] T043 [US6] Implement nested FOR detection in `AQLParser._parse_for_clause()` — raise `AQLTranslationError("nested FOR traversal not supported", aql_construct="nested FOR")` when second FOR keyword found before RETURN
- [ ] T044 [US6] Implement K_SHORTEST_PATHS / K_PATHS detection — raise `AQLTranslationError("K_SHORTEST_PATHS not supported in Spec 157, await Spec 158", aql_construct="K_SHORTEST_PATHS")` when these keywords are tokenized
- [ ] T045 [US6] Implement SEARCH keyword detection — raise `AQLTranslationError("SEARCH not supported in Spec 157, await Spec 159", aql_construct="SEARCH")`
- [ ] T046 [US6] Write and verify US6 tests in `tests/unit/test_aql_translator.py`: SEARCH, @@collection, nested FOR, K_SHORTEST_PATHS all raise `AQLTranslationError` with correct `aql_construct`; also test `AQLParseError` includes `line` and `column`

**Checkpoint**: US6 unit tests pass.

---

## Phase 9: US8+US9 — COLLECT and LET

**Goal**: COLLECT WITH COUNT translates to aggregation; LET translates to WITH alias.

**Independent test (US8)**: Output cypher contains `count(*)` or `COUNT` for COLLECT WITH COUNT input.

- [ ] T047 [US8] Implement `_parse_collect_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `COLLECT var = expr WITH COUNT INTO n`
- [ ] T048 [US8] Implement `_translate_collect(clause, bind_vars)` in `iris_vector_graph/cypher/aql/translator.py` — map `COLLECT type = v.type WITH COUNT INTO n` to `ReturnClause` with `FunctionCall("count", [Variable("*")])` as `n` alias
- [ ] T049 [US8] Write and verify US8 test in `tests/unit/test_aql_translator.py`
- [ ] T050 [US9] Implement `_parse_let_clause()` in `iris_vector_graph/cypher/aql/parser.py` — handle `LET var = expression`
- [ ] T051 [US9] Implement `_translate_let(clauses, bind_vars)` in `iris_vector_graph/cypher/aql/translator.py` — map to `WithClause` items with aliases before the RETURN clause
- [ ] T052 [US9] Write and verify US9 test in `tests/unit/test_aql_translator.py`

**Checkpoint**: US8 and US9 unit tests pass.

---

## Phase 10: Path Variable (p.edges, p.vertices) and `_rev`

**Goal**: Path sub-array access translates per spec FR-023; `_rev` emits UserWarning and is dropped.

- [ ] T053 [P] Implement `p.edges` → `relationships(p)`, `p.vertices` → `nodes(p)`, `LENGTH(p.edges)` → `length(p)` in `_translate_expression()` in `iris_vector_graph/cypher/aql/translator.py`
- [ ] T054 [P] Implement `v._rev` UserWarning + drop in `_translate_expression()` in `iris_vector_graph/cypher/aql/translator.py`
- [ ] T055 [P] Write unit tests for path sub-arrays and `_rev` behavior in `tests/unit/test_aql_translator.py`

---

## Phase 11: E2E Tests (Principle IV — Non-Optional)

**Purpose**: Validate US1 and US7 against live IRIS container. `SKIP_IRIS_TESTS` defaults `"false"`.

- [ ] T056 Add US1 e2e test to `tests/e2e/test_aql_e2e.py`: basic traversal returns `IVGResult` with no error — uses `iris_connection` fixture; no hardcoded ports; scoped test data with UUID prefix
- [ ] T057 Add collection list syntax e2e test to `tests/e2e/test_aql_e2e.py`: `FOR v IN 1..2 OUTBOUND @s interactions RETURN v._key` (no GRAPH, no UserWarning)
- [ ] T058 Run `pytest tests/e2e/test_aql_e2e.py -v` against live `iris_vector_graph` container — must pass

---

## Phase 12: Full Unit Test Suite

**Purpose**: Run all unit tests to confirm no regressions; verify 90%+ coverage of new `aql/` package files.

- [ ] T059 [P] Run `pytest tests/unit/test_aql_lexer.py tests/unit/test_aql_parser.py tests/unit/test_aql_translator.py -v` — all pass
- [ ] T060 [P] Run `pytest tests/unit/ -q --tb=no` — confirm 0 new failures in existing test suite
- [ ] T061 Measure coverage: `pytest tests/unit/test_aql_lexer.py tests/unit/test_aql_parser.py tests/unit/test_aql_translator.py --cov=iris_vector_graph/cypher/aql --cov-report=term` — each file ≥ 85%

---

## Phase 13: Polish & Cross-Cutting

- [ ] T062 Update `iris_vector_graph/AGENTS.md` — add `157-aql-parser` to Active Technologies (already done in plan; verify it persists)
- [ ] T063 Add `execute_aql` and `translate_aql` to `iris_vector_graph/__init__.__all__` list in `iris_vector_graph/__init__.py`
- [ ] T064 Run `ruff check iris_vector_graph/cypher/aql/` — fix any lint errors
- [ ] T065 Add brief AQL section to `docs/demos/BIOMEDICAL_DEMO.md` noting that AQL queries from ArangoDB-based bioinformatics tools can run on IVG via `execute_aql()`

---

## Dependencies & Execution Order

```
Phase 1 (Setup)      → no dependencies
Phase 2 (Lexer+AST)  → requires Phase 1
Phase 3 (Parser)     → requires Phase 2 (T005-T012)
Phase 4 (Translator) → requires Phase 3 (T013-T019)  ← P0 MVP gate
Phase 5 (Filter)     → requires Phase 4 (T020-T030)
Phase 6 (Sort/Limit) → requires Phase 4
Phase 7 (ShortestPath) → requires Phase 4
Phase 8 (Errors)     → requires Phase 2 (error types), Phase 3 (parser detects bad input)
Phase 9 (COLLECT/LET) → requires Phase 4
Phase 10 (Path/Rev)  → requires Phase 4
Phase 11 (E2E)       → requires Phase 4 (T025-T027 must be complete)
Phase 12 (Full Suite) → requires all phases complete
Phase 13 (Polish)    → requires Phase 12
```

**Phases 5-10 can run in parallel** after Phase 4 completes (each modifies different methods in different parser/translator sections).

---

## Parallel Execution Examples

### After Phase 4 — all of these can run simultaneously:

```
T034-T038  SORT/LIMIT    (parser + translator)
T039-T041  SHORTEST_PATH (parser + translator)
T042-T046  Error cases   (parser detection)
T047-T052  COLLECT/LET   (parser + translator)
T053-T055  Path/Rev      (translator expression handling)
```

### Within Phase 2 — T008 and T009 are parallel:
```
T008  AQL clause dataclasses   (iris_vector_graph/cypher/aql/ast.py)
T009  AQL expression dataclasses (iris_vector_graph/cypher/aql/ast.py — different classes)
```

---

## Implementation Strategy

### MVP (Phases 1-4, ~4-5 hours)

Complete through T030. Delivers:
- `translate_aql("FOR v IN 1..3 OUTBOUND @s g RETURN v._key", bind_vars=...)` works
- `engine.execute_aql(aql, bind_vars)` returns `IVGResult`
- Basic FILTER works (US2 + US3)
- Live IRIS e2e test passes

### Full Delivery (All Phases, ~8-10 hours)

All 9 user stories covered, full unit test suite, 85%+ coverage.

---

## Notes

- **T007 tokenizer detail**: `..` must be tokenized before `.` — scan two chars ahead when `.` is encountered to avoid tokenizing `1..3` as `1`, `.`, `.`, `3`
- **T015 nested FOR**: Check for a second `FOR` keyword at the top-level parse loop (before encountering `RETURN`) — raise immediately, do not attempt partial parse
- **T021 `AQLDirection.ANY` → `Direction.BOTH`**: IVG uses `BOTH` for undirected; AQL uses `ANY`
- **T024 object literal flattening**: `RETURN { id: v._key, score: e.weight }` → `ReturnItem(PropertyReference("v","node_id"), alias="id"), ReturnItem(PropertyReference("e","weight"), alias="score")` — two separate items, not a map
- **T025 Cypher string generation**: `translate_aql` must return a human-readable Cypher string (not IRIS SQL). The correct approach: implement a private `_cypher_ast_to_str(cypher_ast: CypherQuery, params: dict) -> str` in `iris_vector_graph/cypher/aql/translator.py` that serializes the `CypherQuery` AST to a Cypher string by walking the AST nodes — this is a new ~60 line function. Do NOT call `translate_to_sql()` for the return value; that produces SQL for IRIS execution, not Cypher. The `execute_aql` engine method calls `execute_cypher(cypher_str, parameters=params)` which re-parses the Cypher string — this is intentional and the ~0.1ms re-parse overhead is acceptable (NFR-002).
