# Data Model: AQL Parser and Translator — Spec 157

## AQL AST Entities

### `AQLQuery` (root)

| Field | Type | Notes |
|-------|------|-------|
| `for_clause` | `ForClause \| ShortestPathClause` | The traversal source |
| `filter_clauses` | `list[FilterClause]` | Zero or more FILTER clauses |
| `let_clauses` | `list[LetClause]` | Zero or more LET clauses |
| `collect_clause` | `Optional[CollectClause]` | At most one COLLECT |
| `sort_clause` | `Optional[SortClause]` | At most one SORT |
| `limit_clause` | `Optional[LimitClause]` | At most one LIMIT |
| `return_clause` | `ReturnClause` | Required |

### `ForClause`

| Field | Type | Notes |
|-------|------|-------|
| `vertex_var` | `str` | e.g. `"v"` |
| `edge_var` | `Optional[str]` | e.g. `"e"` (omitted if `FOR v IN ...`) |
| `path_var` | `Optional[str]` | e.g. `"p"` (omitted if no path variable) |
| `min_depth` | `int` | `≥ 1` |
| `max_depth` | `int` | `≥ min_depth` |
| `direction` | `AQLDirection` | OUTBOUND / INBOUND / ANY |
| `start_expr` | `AQLExpression` | Bind var or string literal |
| `graph_or_collections` | `list[str]` | GRAPH name (len=1) or collection names |
| `is_graph` | `bool` | True → GRAPH syntax, False → collection list |

### `ShortestPathClause`

| Field | Type | Notes |
|-------|------|-------|
| `vertex_var` | `str` | Vertex variable |
| `edge_var` | `Optional[str]` | Edge variable |
| `direction` | `AQLDirection` | OUTBOUND / INBOUND / ANY |
| `start_expr` | `AQLExpression` | Start vertex |
| `end_expr` | `AQLExpression` | End vertex (the TO target) |
| `graph_or_collections` | `list[str]` | GRAPH or collections |
| `is_graph` | `bool` | |

### Expression Types

| Type | Fields | AQL example |
|------|--------|-------------|
| `AQLVariable` | `name: str` | `v`, `e`, `p` |
| `AQLPropertyAccess` | `object: AQLExpression`, `property: str` | `v.name`, `e.weight` |
| `AQLKeyAccess` | `object: AQLExpression`, `key: str` | `v._key`, `v._id`, `v._rev` |
| `AQLBindVar` | `name: str` | `@start` → name=`"start"` |
| `AQLLiteral` | `value: str\|int\|float\|bool\|None` | `"human"`, `42`, `true`, `null` |
| `AQLBinaryOp` | `operator: str`, `left: AQLExpression`, `right: AQLExpression` | `v.score > 0.5` |
| `AQLUnaryOp` | `operator: str`, `operand: AQLExpression` | `NOT v.deleted` |
| `AQLFunctionCall` | `name: str`, `args: list[AQLExpression]` | `LENGTH(p.edges)` |
| `AQLObjectLiteral` | `fields: dict[str, AQLExpression]` | `{ id: v._key, name: v.name }` |
| `AQLArrayLiteral` | `items: list[AQLExpression]` | `[1, 2, 3]` |

---

## Translation Mapping: AQL AST → Cypher AST

### ForClause → MatchClause + WhereClause

```
ForClause
  vertex_var="v", edge_var="e", path_var="p"
  min_depth=1, max_depth=3
  direction=OUTBOUND
  start_expr=AQLBindVar("start")
  graph_or_collections=["proteins"]
  is_graph=True
→
MatchClause(
  patterns=[GraphPattern(
    nodes=[NodePattern(variable="start"), NodePattern(variable="v")],
    relationships=[RelationshipPattern(
      types=[],                          # empty = all types (GRAPH 'name')
      direction=Direction.OUTGOING,
      variable="e",
      variable_length=VariableLength(min_hops=1, max_hops=3)
    )]
  )],
  named_paths=[NamedPath(variable="p", pattern=<same GraphPattern>)]
)
+
WhereClause(condition=BooleanExpression(
  operator=BooleanOperator.EQUALS,
  operands=[PropertyReference("start","node_id"), Literal("proteins/TP53")]
))
+ UserWarning (GRAPH 'name')
```

### FilterClause → AND-chained WhereClause conditions

```
FilterClause(condition=AQLBinaryOp("==", AQLPropertyAccess(v, "organism"), AQLLiteral("human")))
→
BooleanExpression(
  operator=BooleanOperator.EQUALS,
  operands=[PropertyReference("v","organism"), Literal("human")]
)
  added to existing WhereClause with AND
```

### SortClause → OrderByClause

```
SortClause(items=[(AQLPropertyAccess(e, "confidence"), False)])
→ OrderByClause(items=[OrderByItem(expression=PropertyReference("e","confidence"), ascending=False)])
```

### LimitClause → skip + limit on CypherQuery

```
LimitClause(offset=5, count=10)  →  CypherQuery(..., skip=5, limit=10)
LimitClause(offset=None, count=25) →  CypherQuery(..., skip=None, limit=25)
```

### ReturnClause field mapping

| AQL | Cypher ReturnItem |
|-----|------------------|
| `v._key` | `PropertyReference("v","node_id")`, alias=`"v_key"` |
| `v._id` | `PropertyReference("v","node_id")`, alias=`"v_id"` |
| `v._rev` | dropped + `UserWarning` |
| `v.name` | `PropertyReference("v","name")`, alias=`None` |
| `e.weight` | `PropertyReference("e","weight")`, alias=`None` |
| `{ id: v._key, score: e.w }` | Two separate ReturnItems: `v.node_id AS id`, `e.w AS score` |
| `p.edges` | `FunctionCall("relationships", [Variable("p")])` |
| `p.vertices` | `FunctionCall("nodes", [Variable("p")])` |

---

## Error Types

### `AQLParseError`

```python
class AQLParseError(Exception):
    message: str
    line: int
    column: int
```

Raised by `AQLParser` on syntax errors.

### `AQLTranslationError`

```python
class AQLTranslationError(Exception):
    message: str
    aql_construct: str   # e.g. "nested FOR", "@@collection", "K_SHORTEST_PATHS", "SEARCH"
```

Raised by `AQLTranslator` on untranslatable constructs. Fail-fast — no partial translation.

---

## Token Types (AQLLexer)

Key token categories:

```
KEYWORD: FOR IN OUTBOUND INBOUND ANY RETURN FILTER LET SORT LIMIT
         COLLECT WITH COUNT INTO GRAPH SHORTEST_PATH TO DISTINCT
         ASC DESC AND OR NOT NULL TRUE FALSE ALL AGGREGATE
IDENT: [a-zA-Z_][a-zA-Z0-9_]*  (not a keyword)
BIND_VAR: @[a-zA-Z_][a-zA-Z0-9_]*
DYN_COLLECTION: @@[a-zA-Z_][a-zA-Z0-9_]*   (tokenized; raises AQLTranslationError later)
INT: [0-9]+
FLOAT: [0-9]+\.[0-9]+
STRING: '...' | "..." | `...`
RANGE: ..   (two dots, for 1..3)
OPERATOR: == != < <= > >= =~ !~ + - * / %
DOT: .
AT: @  (standalone — prefix of BIND_VAR)
LPAREN RPAREN LBRACKET RBRACKET LBRACE RBRACE COMMA COLON
EOF
```
