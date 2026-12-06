# Implementation Plan: AQL Parser and Translator — Spec 157

**Branch**: `157-aql-parser` | **Date**: 2026-05-15 | **Spec**: `specs/157-aql-parser/spec.md`

---

## Summary

Add an AQL (ArangoDB Query Language) parser and translator to IVG. A hand-written recursive descent parser (same architecture as the existing Cypher parser) converts AQL traversal queries to the existing Cypher AST, which the existing translator then executes. Zero new runtime dependencies. Additive only — `execute_aql()` is a new method, `execute_cypher()` unchanged.

---

## Technical Context

**Language/Version**: Python 3.11  
**Parser approach**: Hand-written recursive descent — same pattern as `iris_vector_graph/cypher/lexer.py` + `parser.py`. No Lark, no ANTLR, no new dependencies.  
**Grammar reference**: ANTLR4 grammar at `antlr/grammars-v4/aql` (ArangoDbLexer.g4 + ArangoDbParser.g4) used as correctness reference; implemented in Python without Java build tooling.  
**Translation target**: Existing `iris_vector_graph/cypher/ast.py` classes — verified available: `CypherQuery`, `QueryPart`, `MatchClause`, `RelationshipPattern`, `VariableLength`, `NodePattern`, `NamedPath`, `WhereClause`, `ReturnClause`, `WithClause`, `OrderByClause`, `BooleanExpression`, `FunctionCall`, `PropertyReference`, `Variable`, `Literal`.  
**No new dependencies**: `translate_aql` output feeds into the existing `translate_to_sql()` pipeline unchanged.  
**Testing**: pytest, no IRIS needed for unit tests; `iris_vector_graph` container for e2e.  
**Scope**: Single-FOR traversal queries only. Nested FOR → `AQLTranslationError`. All 5 clarification questions resolved in spec.

---

## Constitution Check

- **Principle I (Library-First)**: ✅ Pure library — new subpackage `iris_vector_graph/cypher/aql/`
- **Principle II (Compatibility-First)**: ✅ `execute_aql()` is additive; `execute_cypher()` unchanged
- **Principle III (Test-First)**: ✅ Unit test stubs written before implementation; must FAIL before code
- **Principle IV (IRIS e2e)**: ✅ `tests/e2e/test_aql_e2e.py` — non-optional; `iris_vector_graph` container; no hardcoded ports
- **Principle V (Simplicity)**: ✅ Same hand-written parser pattern already in codebase
- **Principle VI (Grounding)**: ✅ All AST field names verified against live codebase (see Technical Context above)

**Gate result**: PASS — no violations.

---

## Project Structure

```
iris_vector_graph/
└── cypher/
    └── aql/
        ├── __init__.py          # translate_aql(), AQLParseError, AQLTranslationError
        ├── lexer.py             # AQLTokenType, AQLToken, AQLLexer
        ├── ast.py               # AQL AST dataclasses
        ├── parser.py            # AQLParser: AQL string → AQLQuery
        └── translator.py        # AQLTranslator: AQLQuery → CypherQuery (existing AST)

tests/
├── unit/
│   ├── test_aql_lexer.py        # Tokenization tests
│   ├── test_aql_parser.py       # Parsing tests (AQL → AQL AST)
│   └── test_aql_translator.py   # Translation tests (AQL → Cypher string + params)
└── e2e/
    └── test_aql_e2e.py          # US1 + US7 against live IRIS
```

---

## Implementation Phases

### Phase 1 — AQL Lexer (`aql/lexer.py`)

Tokenize the AQL keywords needed for single-FOR traversal scope:

**Keywords**: `FOR`, `IN`, `OUTBOUND`, `INBOUND`, `ANY`, `RETURN`, `FILTER`, `LET`, `SORT`, `LIMIT`, `COLLECT`, `WITH`, `COUNT`, `INTO`, `AGGREGATE`, `GRAPH`, `SHORTEST_PATH`, `TO`, `DISTINCT`, `ASC`, `DESC`, `AND`, `OR`, `NOT`, `NULL`, `TRUE`, `FALSE`, `ALL`, `ANY`  
**Operators**: `==`, `!=`, `<`, `<=`, `>`, `>=`, `=~`, `!~`, `..`, `+`, `-`, `*`, `/`, `%`  
**Delimiters**: `(`, `)`, `[`, `]`, `{`, `}`, `,`, `.`, `:`, `@`  
**Literals**: integer, float, single-quoted string, double-quoted string, backtick-quoted identifier  
**Bind vars**: `@name` (user bind var), `@@collection` (dynamic — tokenized but raises at parse time)  
**Comments**: `/* ... */` and `// ...` — stripped by lexer

### Phase 2 — AQL AST (`aql/ast.py`)

Minimal dataclasses for single-FOR traversal scope:

```python
@dataclass
class AQLQuery:
    for_clause: ForClause | ShortestPathClause
    filter_clauses: list[FilterClause]
    let_clauses: list[LetClause]
    collect_clause: Optional[CollectClause]
    sort_clause: Optional[SortClause]
    limit_clause: Optional[LimitClause]
    return_clause: ReturnClause

@dataclass
class ForClause:
    vertex_var: str
    edge_var: Optional[str]
    path_var: Optional[str]
    min_depth: int
    max_depth: int
    direction: AQLDirection        # OUTBOUND / INBOUND / ANY
    start_expr: AQLExpression
    graph_or_collections: list[str]
    is_graph: bool

@dataclass
class ShortestPathClause:
    vertex_var: str
    edge_var: Optional[str]
    direction: AQLDirection
    start_expr: AQLExpression
    end_expr: AQLExpression
    graph_or_collections: list[str]

# + FilterClause, LetClause, CollectClause, SortClause, LimitClause, ReturnClause
# + Expression types: AQLVariable, AQLPropertyAccess, AQLBindVar, AQLLiteral,
#                     AQLBinaryOp, AQLUnaryOp, AQLFunctionCall, AQLObjectLiteral,
#                     AQLArrayLiteral, AQLKeyAccess (_key, _id, _rev)
```

### Phase 3 — AQL Parser (`aql/parser.py`)

Recursive descent, same structure as `iris_vector_graph/cypher/parser.py`:

```
parse_query()
  → detect FOR vs FOR...SHORTEST_PATH
  → parse_for_clause() | parse_shortest_path_clause()
  → parse_filter_clauses()   (zero or more)
  → parse_let_clauses()      (zero or more)
  → parse_collect_clause()   (optional)
  → parse_sort_clause()      (optional)
  → parse_limit_clause()     (optional)
  → parse_return_clause()
```

**Nested FOR detection**: If a second `FOR` keyword is encountered before `RETURN`, raise `AQLParseError("nested FOR traversal not supported in Spec 157", line, column)`.

### Phase 4 — AQL Translator (`aql/translator.py`)

`AQLTranslator.translate(aql_query: AQLQuery, bind_vars: dict) → CypherQuery`

**Key translation steps:**

1. `ForClause` → `MatchClause` + `NamedPath` + start node `WhereClause`:
   ```python
   # AQL: FOR v, e, p IN 1..3 OUTBOUND @start interactions
   # → MATCH p = (start)-[e:interactions*1..3]->(v)
   #   WHERE start.node_id = $start
   node_start = NodePattern(variable="start")
   node_end = NodePattern(variable=vl.vertex_var)
   rel = RelationshipPattern(
       types=collections,          # [] if GRAPH 'name'
       direction=Direction.OUTGOING,
       variable=vl.edge_var,
       variable_length=VariableLength(min_hops=vl.min_depth, max_hops=vl.max_depth)
   )
   pattern = GraphPattern(nodes=[node_start, node_end], relationships=[rel])
   named_path = NamedPath(variable=vl.path_var, pattern=pattern) if vl.path_var else None
   match = MatchClause(patterns=[pattern], named_paths=[named_path] if named_path else [])
   where = WhereClause(condition=BooleanExpression(
       operator=BooleanOperator.EQUALS,
       operands=[PropertyReference("start", "node_id"), Literal(resolved_start)]
   ))
   ```

2. `FilterClause` → added to `WhereClause` with AND chaining  
3. `LET variable = expr` → `WithClause` with `ReturnItem(expr, alias=variable)`  
4. `CollectClause WITH COUNT INTO n` → `ReturnClause` with `FunctionCall("count", [Variable("*")])`  
5. `SortClause` → `OrderByClause` with `OrderByItem(expr, ascending)`  
6. `LimitClause(offset, count)` → `CypherQuery(skip=offset, limit=count)`  
7. `ReturnClause` → `ReturnClause` with `_key`/`_id` mapped to `node_id`, object literals flattened to individual `ReturnItem`s with aliases  
8. `ShortestPathClause` → `MatchClause` with `VariableLength(shortest=True)` + two `WhereClause` conditions

**GRAPH 'name' warning**: `warnings.warn(f"GRAPH '{name}' semantics not enforced — use collection list syntax to scope edge types", UserWarning, stacklevel=3)`

**Bind var resolution**: `@name` → look up in `bind_vars["name"]`; if missing → leave as `$name` in translated params and pass through.

**`@@collection`**: Raise `AQLTranslationError("dynamic collection binding not supported", aql_construct="@@collection")`

**AQL function mapping** (see spec translation table — 20+ functions).

### Phase 5 — Public API (`aql/__init__.py`)

```python
def translate_aql(aql: str, bind_vars: dict = None) -> tuple[str, dict]:
    """
    Translate AQL traversal query to Cypher string + params dict.
    
    Returns (cypher_string, params_dict).
    Raises AQLParseError on syntax errors.
    Raises AQLTranslationError on untranslatable constructs.
    Emits UserWarning on GRAPH 'name' traversal.
    """
    lexer = AQLLexer(aql)
    parser = AQLParser(lexer)
    aql_ast = parser.parse()
    translator = AQLTranslator()
    cypher_ast = translator.translate(aql_ast, bind_vars or {})
    sql_result = translate_to_sql(cypher_ast, bind_vars or {})
    # Return the Cypher string (not SQL) for transparency
    return _ast_to_cypher_string(cypher_ast), translator.resolved_params
```

### Phase 6 — Engine Integration (`engine.py`)

```python
def execute_aql(
    self,
    aql: str,
    bind_vars: Optional[dict] = None,
) -> IVGResult:
    """Execute an AQL traversal query. Translates to Cypher then dispatches through execute_cypher()."""
    from iris_vector_graph.cypher.aql import translate_aql
    cypher_query, params = translate_aql(aql, bind_vars or {})
    return self.execute_cypher(cypher_query, parameters=params)
```

### Phase 7 — Tests

**Unit** (no IRIS needed):
- `test_aql_lexer.py`: tokenization of all keyword/operator/literal types
- `test_aql_parser.py`: AQL → AQL AST for all in-scope patterns
- `test_aql_translator.py`: all 9 user scenarios + error cases (US1–US9 with assertions)

**E2E** (live IRIS — Principle IV non-optional):
- `test_aql_e2e.py`: US1 (basic traversal executes), US7 (execute_aql returns IVGResult)

---

## Research Notes

### R1: Hand-written lexer vs Lark

**Decision**: Hand-written, same as existing Cypher lexer.  
**Rationale**: No new deps (Principle I, NFR-001). Existing team familiarity with the pattern. AQL token grammar is simpler than Cypher (fewer edge cases). The ANTLR4 grammar at `antlr/grammars-v4/aql` provides a complete reference for correctness without requiring Java.  
**Alternatives**: Lark (used elsewhere in codebase) — rejected because the existing Cypher parser doesn't use it and consistency within the `cypher/` module matters more than using Lark globally.

### R2: AQL AST vs direct-to-Cypher-AST

**Decision**: Intermediate AQL AST (`aql/ast.py`), then translate to Cypher AST.  
**Rationale**: Clean separation of concerns. AQL parser produces a faithful AQL representation; translator handles semantic mapping. Makes it easier to add AQL features incrementally without touching the translator, and vice versa. Also makes unit testing tractable — can test parse step and translate step independently.  
**Alternatives**: Direct parse to Cypher AST — rejected because it makes the parser error-prone (would need to know both AQL and Cypher semantics simultaneously) and harder to test.

### R3: Cypher string return from `translate_aql`

**Decision**: `translate_aql` returns `(cypher_str, params_dict)` rather than `(CypherQuery_ast, params)`.  
**Rationale**: Transparent and debuggable for users — they can inspect the generated Cypher. The `execute_aql` engine method then calls `execute_cypher(cypher_str, parameters=params)` which re-parses; this is a ~0.1ms overhead acceptable per NFR-002.  
**Alternative**: Return AST directly — possible internal optimization later but complicates the public API.

### R4: `_rev` handling

**Decision**: `v._rev` access emits `UserWarning` and is dropped from translation (no IVG equivalent for document revision).  
**Rationale**: `_rev` is ArangoDB-internal (MVCC revision). IVG has no equivalent. Silently dropping with a warning is better than raising — users may have `_rev` in their query for ArangoDB-specific reasons and IVG simply can't honor it.

---

## Agent Context Update

```
Added to AGENTS.md Active Technologies:
- AQL (ArangoDB Query Language) translator: iris_vector_graph/cypher/aql/ — single-FOR traversal scope; hand-written recursive descent; translates to Cypher AST
```

---

## Quickstart Preview

```python
from iris_vector_graph import IRISGraphEngine
from iris_vector_graph.cypher.aql import translate_aql

# Inspect the generated Cypher
cypher, params = translate_aql(
    "FOR v, e IN 1..3 OUTBOUND @start GRAPH 'proteins' "
    "FILTER v.organism == 'human' "
    "SORT e.confidence DESC "
    "LIMIT 25 "
    "RETURN v._key, v.name, e.confidence",
    bind_vars={"start": "proteins/TP53"}
)
print(cypher)
# MATCH (start)-[e*1..3]->(v)
# WHERE start.node_id = $start AND v.organism = "human"
# RETURN v.node_id AS v_key, v.name AS name, e.confidence AS confidence
# ORDER BY e.confidence DESC
# LIMIT 25

# Execute directly
engine = IRISGraphEngine(conn)
result = engine.execute_aql(
    "FOR v IN 1..2 OUTBOUND @start interactions RETURN v._key",
    bind_vars={"start": "mesh:D003924"}
)
# → IVGResult(columns=["v_key"], rows=[...])
```
