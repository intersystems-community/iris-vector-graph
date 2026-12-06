# Spec 157: AQL Parser and Translator

**Feature Branch**: `157-aql-parser`  
**Created**: 2026-05-15  
**Status**: Draft  
**Cross-reference**: Spec 158 (K_SHORTEST_PATHS ObjectScript — deferred)

---

## Clarifications

### Session 2026-05-15

- Q: Does `translate_aql` normalize ArangoDB `collection/key` `_id` format to IVG `node_id`? → A: Pass through as-is. `@start = "proteins/TP53"` becomes `$start = "proteins/TP53"` in Cypher params. `translate_aql` is a syntax translator, not a data normalizer. Users are responsible for ensuring bind var values match their IVG `node_id` values.
- Q: What happens when AQL uses `GRAPH 'name'` (named graph traversal)? → A: Traverse all edge types with no filter; emit a `UserWarning` that named graph semantics are not enforced and that collection list syntax should be used if edge type scoping is needed.
- Q: How do AQL path sub-arrays (`p.edges`, `p.vertices`) translate? → A: `p.edges` → `relationships(p)`, `p.vertices` → `nodes(p)`, `LENGTH(p.edges)` → `length(p)`.
- Q: Partial translation: when one construct in an otherwise valid AQL query is untranslatable, what happens? → A: Raise `AQLTranslationError` immediately — fail fast, report the exact construct. No partial/silent translation.
- Q: Are nested FOR loops (chained traversals) in scope for Spec 157? → A: No — deferred to Spec 158. Spec 157 covers single-FOR traversal only. Nested FOR raises `AQLTranslationError("nested FOR traversal not supported — use Cypher directly or await Spec 158", aql_construct="nested FOR")`.

---

## Motivation

AQL (ArangoDB Query Language) is the native query language of ArangoDB — a multi-model database with significant adoption in bioinformatics, life sciences, and knowledge graph applications. The [ArangoDB fraud graph notebook](https://github.com/aws/graph-notebook/blob/main/src/graph_notebook/notebooks/01-Neptune-Database/03-Sample-Applications/01-Fraud-Graphs/) and tools like [BioThings](https://biothings.io/) and pathway databases use AQL for exactly the kind of graph traversal IVG is built for.

Adding an AQL translator lets users who know AQL run their queries on IRIS via IVG without rewriting them in Cypher. It also opens IVG to the bioinformatics community where AQL has real footprint:

```aql
-- AQL: find proteins reachable from TP53 within 3 interaction hops
FOR v, e IN 1..3 OUTBOUND "proteins/TP53" protein_interactions
  FILTER v.organism == "human" AND v.reviewed == true
  SORT e.confidence DESC
  LIMIT 25
  RETURN { id: v._key, name: v.name, confidence: e.confidence }
```

becomes:

```cypher
MATCH (start)-[e*1..3]->(v)
WHERE start.node_id = "proteins/TP53"
  AND v.organism = "human"
  AND v.reviewed = true
RETURN v.node_id AS id, v.name AS name, e[0].confidence AS confidence
ORDER BY e[0].confidence DESC
LIMIT 25
```

which IVG's existing BFS engine executes natively.

---

## Architecture

### Parser strategy: hand-written recursive descent (no new dependencies)

The existing Cypher parser (`iris_vector_graph/cypher/parser.py`) is a hand-written recursive descent parser over a custom lexer. AQL uses the same approach — no ANTLR, no Lark, no new build tooling. The AQL parser follows the exact same structure as the Cypher parser.

The ANTLR4 grammar at `antlr/grammars-v4/aql` provides the authoritative grammar reference; we implement it in Python without requiring Java.

### Translation pipeline

```
AQL string
    ↓
AQLLexer        iris_vector_graph/cypher/aql/lexer.py
    ↓
AQLParser       iris_vector_graph/cypher/aql/parser.py   → AQL AST
    ↓
AQLTranslator   iris_vector_graph/cypher/aql/translator.py → Cypher AST
    ↓
(existing)      iris_vector_graph/cypher/translator.py    → SQL + BFS dispatch
    ↓
(existing)      IRISGraphEngine / IRISGraphStore           → IRIS execution
```

### File layout

```
iris_vector_graph/
└── cypher/
    └── aql/
        ├── __init__.py          # translate_aql(aql, bind_vars) public API
        ├── lexer.py             # AQLLexer, AQLToken, AQLTokenType
        ├── ast.py               # AQL AST node dataclasses (AQLQuery, ForClause, etc.)
        ├── parser.py            # AQLParser: AQL string → AQL AST
        └── translator.py        # AQLTranslator: AQL AST → Cypher AST
```

---

## AQL Grammar Coverage (Spec 157 Scope)

### In scope (P0/P1)

| AQL construct | Example | Cypher equivalent |
|---|---|---|
| Basic traversal | `FOR v, e IN 1..3 OUTBOUND start g` | `MATCH (start)-[e*1..3]->(v)` |
| Undirected | `FOR v IN ANY start g` | `MATCH (start)-[*1..1]-(v)` |
| Inbound | `FOR v IN INBOUND start g` | `MATCH (start)<-[*1..1]-(v)` |
| Named path | `FOR v, e, p IN 1..3 OUTBOUND start g` | `MATCH p = (start)-[*1..3]->(v)` |
| Fixed hops | `FOR v IN 2 OUTBOUND start g` | `MATCH (start)-[*2..2]->(v)` |
| Edge collection | `FOR v IN 1..2 OUTBOUND start interactions` | `MATCH (start)-[:interactions*1..2]->(v)` |
| Multiple edges | `FOR v IN 1..2 OUTBOUND start e1, e2` | `MATCH (start)-[:e1\|e2*1..2]->(v)` |
| FILTER | `FILTER v.organism == "human"` | `WHERE v.organism = "human"` |
| FILTER on edge | `FILTER e.weight > 0.5` | `WHERE e.weight > 0.5` |
| RETURN fields | `RETURN v.name, e.confidence` | `RETURN v.name, e.confidence` |
| RETURN object | `RETURN { id: v._key, name: v.name }` | `RETURN v._key AS id, v.name AS name` |
| LET | `LET score = e.weight * 2` | `WITH *, e.weight * 2 AS score` |
| SORT | `SORT v.name ASC` | `ORDER BY v.name ASC` |
| LIMIT | `LIMIT 10` | `LIMIT 10` |
| LIMIT with offset | `LIMIT 5, 10` | `SKIP 5 LIMIT 10` |
| COLLECT count | `COLLECT type = v.type WITH COUNT INTO n` | `RETURN v.type, count(*) AS n` |
| SHORTEST_PATH | `FOR v IN OUTBOUND SHORTEST_PATH a TO b g` | `MATCH p = shortestPath((a)-[*]->(b))` |
| Bind var | `@start`, `@name` | `$start`, `$name` |
| Comparison ops | `== != < <= > >= IN` | `= <> < <= > >= IN` |
| Boolean ops | `AND OR NOT` | `AND OR NOT` |
| String funcs | `CONTAINS(v.name, "kinase")` | `v.name CONTAINS "kinase"` |
| Array test | `LENGTH(v.tags) > 0` | `size(v.tags) > 0` |
| Null test | `v.x == null` | `v.x IS NULL` |
| Type coercions | `TO_STRING(v.id)` | `toString(v.id)` |

### Out of scope for Spec 157 (deferred)

| AQL construct | Reason | Future spec |
|---|---|---|
| `K_SHORTEST_PATHS` | Needs new `Graph.KG.Traversal.KShortestPathsJson` ObjectScript | Spec 158 |
| `K_PATHS` | Same | Spec 158 |
| **Nested FOR traversal** | Significant parser/translator complexity; single-FOR covers dominant use case | **Spec 158** |
| `SEARCH` (ArangoSearch) | Semantic overlap with `ivg.bm25.search()` but not a 1:1 map | Spec 159 |
| `@@collection` dynamic binding | No Cypher equivalent; must be resolved before translation | Spec 159 |
| `INSERT/UPDATE/REMOVE/UPSERT` | DML → maps to `CREATE/SET/DELETE` but needs careful semantic review | Spec 160 |
| Subqueries (`FOR … RETURN` inside `FILTER`) | Complex; maps to EXISTS subquery | Post-157 |
| Window functions (`WINDOW`) | No Cypher equivalent | Post-157 |
| `GRAPH` named graph routing | IVG has no named graph concept in traversal | Post-157 |

---

## Public API

### `execute_aql` on IRISGraphEngine

```python
result = engine.execute_aql(
    "FOR v, e IN 1..3 OUTBOUND @start GRAPH 'proteins' "
    "FILTER v.organism == 'human' RETURN v._key, e.confidence",
    bind_vars={"start": "proteins/TP53"}
)
# returns IVGResult (same as execute_cypher)
```

### `translate_aql` standalone

```python
from iris_vector_graph.cypher.aql import translate_aql

cypher_query, cypher_params = translate_aql(
    "FOR v IN 1..2 OUTBOUND @start interactions RETURN v._key",
    bind_vars={"start": "proteins/TP53"}
)
print(cypher_query)
# MATCH (start)-[:interactions*1..2]->(v)
# WHERE start.node_id = $start
# RETURN v.node_id AS v_key
print(cypher_params)
# {"start": "proteins/TP53"}
```

### Error type

```python
from iris_vector_graph.cypher.aql import AQLParseError, AQLTranslationError

try:
    translate_aql("FOR v IN bad syntax")
except AQLParseError as e:
    print(e.message, e.line, e.column)
except AQLTranslationError as e:
    print(e.message, e.aql_construct)  # which AQL construct couldn't be translated
```

---

## AQL AST Node Types

```python
# iris_vector_graph/cypher/aql/ast.py

@dataclass
class AQLQuery:
    for_clause: ForClause
    filter_clauses: list[FilterClause]      # zero or more FILTER clauses
    let_clauses: list[LetClause]            # zero or more LET clauses
    collect_clause: Optional[CollectClause]
    sort_clause: Optional[SortClause]
    limit_clause: Optional[LimitClause]
    return_clause: ReturnClause

@dataclass
class ForClause:
    vertex_var: str                          # "v"
    edge_var: Optional[str]                  # "e" (optional)
    path_var: Optional[str]                  # "p" (optional)
    min_depth: int                           # 1
    max_depth: int                           # 3
    direction: Direction                     # OUTBOUND / INBOUND / ANY
    start_expr: AQLExpression               # vertex ID or bind var
    graph_or_collections: list[str]         # GRAPH "name" or collection list
    is_graph: bool                          # True = GRAPH "name", False = collection list

@dataclass
class ShortestPathClause:
    vertex_var: str
    edge_var: Optional[str]
    direction: Direction
    start_expr: AQLExpression
    end_expr: AQLExpression
    graph_or_collections: list[str]
    is_graph: bool

@dataclass
class FilterClause:
    condition: AQLExpression

@dataclass
class LetClause:
    variable: str
    value: AQLExpression

@dataclass
class CollectClause:
    assignments: list[tuple[str, AQLExpression]]  # [(var, expr), ...]
    with_count_into: Optional[str]                 # count variable name
    aggregate: list[tuple[str, str, AQLExpression]] # [(var, AGGREGATE_FN, expr), ...]
    into: Optional[str]                             # INTO var

@dataclass
class SortClause:
    items: list[tuple[AQLExpression, bool]]  # (expr, ascending)

@dataclass
class LimitClause:
    offset: Optional[int]
    count: int

@dataclass
class ReturnClause:
    distinct: bool
    expression: AQLExpression

# Expression types
@dataclass
class AQLVariable:
    name: str

@dataclass
class AQLPropertyAccess:
    object: AQLExpression
    property: str   # v.name → property="name"

@dataclass
class AQLBindVar:
    name: str       # @start → name="start"

@dataclass
class AQLLiteral:
    value: Any      # string, int, float, bool, None

@dataclass
class AQLBinaryOp:
    operator: str   # "==", "!=", "<", ">", "AND", "OR", "IN", etc.
    left: AQLExpression
    right: AQLExpression

@dataclass
class AQLUnaryOp:
    operator: str   # "NOT", "-"
    operand: AQLExpression

@dataclass
class AQLFunctionCall:
    name: str       # "LENGTH", "CONTAINS", "TO_STRING", etc.
    args: list[AQLExpression]

@dataclass
class AQLObjectLiteral:
    fields: dict[str, AQLExpression]  # { id: v._key, name: v.name }

@dataclass
class AQLArrayLiteral:
    items: list[AQLExpression]

@dataclass
class AQLKeyAccess:
    object: AQLExpression
    key: str        # v._key, v._id, v._rev (ArangoDB meta-attributes)
```

---

## Key Translation Rules

### Vertex ID → node_id

ArangoDB uses `collection/key` format for `_id`. IVG uses `node_id`. `v._key` maps to `v.node_id`, `v._id` maps to `v.node_id`:

```python
# AQL
RETURN v._key, v._id

# Cypher
RETURN v.node_id AS v_key, v.node_id AS v_id
```

### Bind variables

AQL `@name` → Cypher `$name`. `@@collection` (dynamic collection name) raises `AQLTranslationError` with message "dynamic collection binding not supported — resolve @@collection before translation".

### Direction

```
OUTBOUND → OUTGOING (→)
INBOUND  → INCOMING (←)
ANY      → BOTH (-)
```

### GRAPH name vs edge collection list

AQL supports both `GRAPH 'myGraph'` (named graph) and bare collection names (`FOR v IN 1..2 OUTBOUND start interactions`). IVG has no named graph concept in traversal — both map to edge type filtering:

- `GRAPH 'proteins'` → no edge type filter (traverse all edge types)
- `FOR v IN 1..2 OUTBOUND start interactions, pathways` → `MATCH (start)-[:interactions|pathways*1..2]->(v)`

### AQL functions → Cypher functions

| AQL | Cypher |
|-----|--------|
| `LENGTH(x)` | `size(x)` |
| `CONTAINS(s, sub)` | `s CONTAINS sub` |
| `STARTS_WITH(s, pre)` | `s STARTS WITH pre` |
| `TO_STRING(x)` | `toString(x)` |
| `TO_NUMBER(x)` | `toFloat(x)` |
| `TO_BOOL(x)` | `toBoolean(x)` |
| `UPPER(s)` | `toUpper(s)` |
| `LOWER(s)` | `toLower(s)` |
| `TRIM(s)` | `trim(s)` |
| `REGEX_TEST(s, pat)` | `s =~ pat` |
| `ABS(x)` | `abs(x)` |
| `FLOOR(x)` | `floor(x)` |
| `CEIL(x)` | `ceil(x)` |
| `SQRT(x)` | `sqrt(x)` |
| `MIN(arr)` | `min(arr)` |
| `MAX(arr)` | `max(arr)` |
| `SUM(arr)` | `sum(arr)` |
| `AVERAGE(arr)` | `avg(arr)` |
| `COUNT(arr)` | `size(arr)` |
| `HAS(obj, key)` | `obj.key IS NOT NULL` |
| `NOT_NULL(x, y)` | `coalesce(x, y)` |
| `NULL_ARANGO_COMPATIBLE` | No equivalent — raises `AQLTranslationError` |
| `p.edges` (path access) | `relationships(p)` |
| `p.vertices` (path access) | `nodes(p)` |
| `LENGTH(p.edges)` | `length(p)` |

### COLLECT → WITH aggregation

```aql
-- AQL
FOR v IN 1..2 OUTBOUND @start g
  COLLECT type = v.type WITH COUNT INTO n
  RETURN { type: type, count: n }
```

```cypher
-- Cypher
MATCH (start)-[*1..2]->(v)
WHERE start.node_id = $start
RETURN v.type AS type, count(*) AS n
```

### SHORTEST_PATH

```aql
FOR v, e, p IN OUTBOUND SHORTEST_PATH @from TO @to GRAPH 'g'
  RETURN p
```

```cypher
MATCH p = shortestPath((from)-[*]->(to))
WHERE from.node_id = $from AND to.node_id = $to
RETURN p
```

---

## User Scenarios

### US1 — Basic traversal executes (P0)

```python
result = engine.execute_aql(
    "FOR v IN 1..3 OUTBOUND @start GRAPH 'proteins' RETURN v._key",
    bind_vars={"start": "proteins/TP53"}
)
assert result.error is None
assert result.columns == ["v_key"]
```

**Independent test**: Runs against live IRIS with `test_aql_e2e.py`.

### US2 — FILTER translates correctly (P0)

```python
cypher, params = translate_aql(
    "FOR v IN 1..2 OUTBOUND @s g FILTER v.organism == 'human' RETURN v._key",
    bind_vars={"s": "n1"}
)
assert "WHERE" in cypher
assert "organism" in cypher
assert "human" in cypher or "?" in cypher
```

### US3 — Bind vars map to Cypher params (P0)

```python
cypher, params = translate_aql(
    "FOR v IN 1..1 OUTBOUND @start g FILTER v.name == @name RETURN v._key",
    bind_vars={"start": "n1", "name": "TP53"}
)
assert "$start" in cypher or "?" in cypher
assert params.get("start") == "n1"
assert params.get("name") == "TP53"
```

### US4 — SORT, LIMIT, SKIP translate (P1)

```python
cypher, _ = translate_aql(
    "FOR v IN 1..2 OUTBOUND @s g SORT v.score DESC LIMIT 5, 10 RETURN v._key",
    bind_vars={"s": "n1"}
)
assert "ORDER BY" in cypher
assert "DESC" in cypher
assert "SKIP 5" in cypher
assert "LIMIT 10" in cypher
```

### US5 — SHORTEST_PATH translates (P1)

```python
cypher, params = translate_aql(
    "FOR v, e, p IN OUTBOUND SHORTEST_PATH @from TO @to GRAPH 'g' RETURN p",
    bind_vars={"from": "n1", "to": "n5"}
)
assert "shortestPath" in cypher.lower() or "shortest" in cypher.lower()
```

### US6 — Unsupported construct raises AQLTranslationError (P1)

```python
with pytest.raises(AQLTranslationError) as exc:
    translate_aql("FOR v IN 1..3 OUTBOUND @s g SEARCH v.name == 'TP53' RETURN v")
assert "SEARCH" in str(exc.value)
assert exc.value.aql_construct == "SEARCH"
```

### US7 — execute_aql on engine returns IVGResult (P0)

```python
result = engine.execute_aql(
    "FOR v IN 1..2 OUTBOUND @s GRAPH 'g' RETURN v._key",
    bind_vars={"s": "mesh:D003924"}
)
assert isinstance(result, IVGResult)
assert result.error is None or result.rows is not None
```

### US8 — COLLECT with COUNT translates to aggregation (P1)

```python
cypher, _ = translate_aql(
    "FOR v IN 1..2 OUTBOUND @s g "
    "COLLECT type = v.type WITH COUNT INTO n "
    "RETURN { type: type, count: n }",
    bind_vars={"s": "n1"}
)
assert "count" in cypher.lower()
assert "type" in cypher
```

### US9 — LET clause translates to WITH (P1)

```python
cypher, _ = translate_aql(
    "FOR v, e IN 1..2 OUTBOUND @s g "
    "LET score = e.weight * v.importance "
    "RETURN v._key, score",
    bind_vars={"s": "n1"}
)
assert "WITH" in cypher or "AS score" in cypher
```

---

## Edge Cases & Error Handling

- **Nested FOR loops** → `AQLTranslationError("nested FOR traversal not supported — use Cypher directly or await Spec 158", aql_construct="nested FOR")`
- **Any untranslatable construct anywhere in the query** → `AQLTranslationError` raised immediately with `aql_construct` identifying the specific AQL feature. No partial translation produced.
- **`@@collection` dynamic binding** → `AQLTranslationError("dynamic collection binding not supported — resolve @@collection before calling translate_aql", aql_construct="@@collection")`
- **`GRAPH 'name'` traversal** → translation proceeds (all edges), `UserWarning` emitted
- **Empty bind_vars when @param referenced** → translation proceeds (param left as `$param` in Cypher); `execute_aql` will raise at query execution time if param is missing
- **Syntax error in AQL** → `AQLParseError` with `line` and `column` of the offending token
- **`_key` / `_id` / `_rev` access on non-path variable** → translated to `.node_id` / `.node_id` / silently dropped (no IVG equivalent for revision)
- **`v._rev` access** → `UserWarning` that `_rev` has no IVG equivalent and is dropped from translation

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-001 | `AQLLexer` tokenizes all in-scope AQL keywords, operators, and literals | P0 |
| FR-002 | `AQLParser` produces `AQLQuery` AST from valid in-scope AQL | P0 |
| FR-003 | `AQLTranslator` converts `AQLQuery` to `CypherQuery` AST | P0 |
| FR-004 | `translate_aql(aql, bind_vars)` returns `(cypher_str, params_dict)` | P0 |
| FR-005 | `IRISGraphEngine.execute_aql(aql, bind_vars)` returns `IVGResult` | P0 |
| FR-006 | `@bindVar` maps to `$bindVar` in translated Cypher params | P0 |
| FR-007 | `v._key` and `v._id` map to `v.node_id` | P0 |
| FR-008 | OUTBOUND/INBOUND/ANY map to OUTGOING/INCOMING/BOTH direction | P0 |
| FR-009 | Edge collection list `start e1, e2` maps to `:e1\|e2` type filter | P1 |
| FR-010 | `GRAPH 'name'` (named graph) traverses all edge types (no filter) | P1 |
| FR-011 | All FILTER comparison operators translate correctly | P0 |
| FR-012 | All in-scope AQL functions translate to Cypher equivalents | P1 |
| FR-013 | SORT → ORDER BY, LIMIT with offset → SKIP+LIMIT | P1 |
| FR-014 | COLLECT WITH COUNT → aggregation RETURN | P1 |
| FR-015 | LET → WITH alias | P1 |
| FR-016 | SHORTEST_PATH → shortestPath() Cypher pattern | P1 |
| FR-017 | Out-of-scope constructs (K_SHORTEST_PATHS, SEARCH, @@collection) and any untranslatable function call raise `AQLTranslationError` immediately with `aql_construct` attribute — fail fast, no partial/silent translation | P0 |
| FR-018 | `AQLParseError` includes line and column of syntax error | P0 |
| FR-019 | `translate_aql` is importable from `iris_vector_graph.cypher.aql` | P0 |
| FR-020 | `execute_aql` is a method on `IRISGraphEngine` | P0 |
| FR-021 | `translate_aql` emits `UserWarning` when `GRAPH 'name'` syntax is used, stating named graph semantics are not enforced | P1 |
| FR-022 | `translate_aql` passes bind var values through as-is without normalizing `collection/key` format — no collection prefix stripping | P0 |
| FR-023 | AQL path sub-array access translates: `p.edges` → `relationships(p)`, `p.vertices` → `nodes(p)`, `LENGTH(p.edges)` → `length(p)` | P1 |
| FR-024 | Nested FOR loops raise `AQLTranslationError("nested FOR traversal not supported", aql_construct="nested FOR")` | P0 |

---

## Non-Functional Requirements

| ID | Requirement |
|----|-------------|
| NFR-001 | No new runtime dependencies — hand-written parser like Cypher, no Lark/ANTLR required |
| NFR-002 | `translate_aql()` overhead < 1ms for typical traversal queries |
| NFR-003 | `iris_vector_graph.cypher.aql` imports don't pull in any Cypher-specific internals (one-way dependency: AQL → Cypher AST, not reverse) |
| NFR-004 | `AQLParseError` and `AQLTranslationError` do not inherit from Cypher error classes |

---

## File Changes

| File | Change |
|------|--------|
| `iris_vector_graph/cypher/aql/__init__.py` | **NEW** — `translate_aql()`, `AQLParseError`, `AQLTranslationError` public exports |
| `iris_vector_graph/cypher/aql/lexer.py` | **NEW** — `AQLTokenType`, `AQLToken`, `AQLLexer` |
| `iris_vector_graph/cypher/aql/ast.py` | **NEW** — AQL AST dataclasses |
| `iris_vector_graph/cypher/aql/parser.py` | **NEW** — `AQLParser`: AQL string → `AQLQuery` |
| `iris_vector_graph/cypher/aql/translator.py` | **NEW** — `AQLTranslator`: `AQLQuery` → `CypherQuery` AST |
| `iris_vector_graph/engine.py` | **MODIFY** — add `execute_aql(aql, bind_vars)` method |
| `iris_vector_graph/__init__.py` | **MODIFY** — export `translate_aql` |
| `tests/unit/test_aql_parser.py` | **NEW** — unit tests: lexer, parser, translator (no IRIS needed) |
| `tests/unit/test_aql_translator.py` | **NEW** — unit tests: all 9 US scenarios, error cases |
| `tests/e2e/test_aql_e2e.py` | **NEW** — e2e: US1, US7 against live IRIS |

---

## Relationship to Other Specs

| Spec | Relationship |
|------|-------------|
| 039 (Temporal Cypher) | AQL has no temporal equivalent — temporal queries go through Cypher directly |
| 156 (GraphStore Protocol) | `execute_aql` calls `engine.execute_cypher` internally after translation — routing through store unchanged |
| 149 (Index Protocol) | No interaction — AQL translation happens before store dispatch |
| Spec 158 (planned) | K_SHORTEST_PATHS — needs new ObjectScript + AQL translator extension |
| Spec 159 (planned) | SEARCH + @@collection — semantic mapping to BM25/vector |

---

## Open Questions

1. **`_id` format**: ~~ArangoDB `_id` is `collection/key` (e.g. `proteins/TP53`). IVG `node_id` is typically `prefix:id` (e.g. `mesh:D003924`). Should `translate_aql` strip the collection prefix, or pass through as-is?~~ **Resolved**: Pass through as-is. `translate_aql` is a syntax translator; bind var values are the user's responsibility.

2. **GRAPH named graph routing**: ~~AQL's named graph means "traverse only edges in this graph definition." IVG has no equivalent in the traversal engine. Current spec: treat as no edge type filter (traverse all edges). If the user needs to scope to a specific edge type, they should use collection list syntax instead of GRAPH name. Document this limitation explicitly.~~ **Resolved**: Traverse all edge types (no filter); emit `UserWarning("GRAPH 'name' semantics are not enforced by IVG — use collection list syntax to scope edge types")` at translation time. FR-021 added.

3. **Path variable `p`**: ~~In AQL, `p.edges` and `p.vertices` give the path components. In IVG Cypher, `p` is the whole path. Should `p.edges` in AQL RETURN/FILTER translate to a path property access or be dropped? Recommendation: `p.edges` → `relationships(p)`, `p.vertices` → `nodes(p)`, `LENGTH(p.edges)` → `length(p)`.~~ **Resolved**: `p.edges` → `relationships(p)`, `p.vertices` → `nodes(p)`, `LENGTH(p.edges)` → `length(p)`. FR-023 added.
