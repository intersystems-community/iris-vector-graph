# Quickstart: AQL Translator (Spec 157)

## Translate AQL to Cypher

```python
from iris_vector_graph.cypher.aql import translate_aql, AQLParseError, AQLTranslationError

# Basic traversal
cypher, params = translate_aql(
    "FOR v, e IN 1..3 OUTBOUND @start GRAPH 'proteins' "
    "FILTER v.organism == 'human' "
    "SORT e.confidence DESC "
    "LIMIT 25 "
    "RETURN v._key, v.name, e.confidence",
    bind_vars={"start": "proteins/TP53"}
)
# cypher: "MATCH (start)-[e*1..3]->(v) WHERE start.node_id = $start AND ..."
# params: {"start": "proteins/TP53"}
# UserWarning: GRAPH 'proteins' semantics not enforced

# With edge collection (no warning)
cypher, params = translate_aql(
    "FOR v IN 1..2 OUTBOUND @start interactions, pathways RETURN v._key",
    bind_vars={"start": "mesh:D003924"}
)
# → MATCH (start)-[:interactions|pathways*1..2]->(v) WHERE start.node_id = $start

# Shortest path
cypher, params = translate_aql(
    "FOR v, e, p IN OUTBOUND SHORTEST_PATH @from TO @to GRAPH 'g' RETURN p",
    bind_vars={"from": "n1", "to": "n5"}
)
# → MATCH p = shortestPath((from)-[*]->(to)) WHERE from.node_id = $from AND to.node_id = $to
```

## Execute AQL Directly

```python
from iris_vector_graph import IRISGraphEngine
import iris

conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn)

result = engine.execute_aql(
    "FOR v IN 1..2 OUTBOUND @start interactions RETURN v._key, v.name",
    bind_vars={"start": "mesh:D003924"}
)
# result.columns == ["v_key", "name"]
# result.rows == [["mesh:D000001", "Protein A"], ...]
```

## Error Handling

```python
# Syntax error
try:
    translate_aql("FOR v IN bad syntax")
except AQLParseError as e:
    print(e.message, e.line, e.column)

# Unsupported construct
try:
    translate_aql("FOR v IN 1..2 OUTBOUND @s g SEARCH v.name == 'TP53' RETURN v")
except AQLTranslationError as e:
    print(e.aql_construct)   # "SEARCH"

# Nested FOR (not supported in Spec 157)
try:
    translate_aql("FOR v IN 1..2 OUTBOUND @s g FOR w IN 1..1 OUTBOUND v drugs RETURN w")
except AQLTranslationError as e:
    print(e.aql_construct)   # "nested FOR"

# Dynamic collection binding
try:
    translate_aql("FOR v IN 1..2 OUTBOUND @s @@coll RETURN v", bind_vars={"s": "n1"})
except AQLTranslationError as e:
    print(e.aql_construct)   # "@@collection"
```

## AQL → Cypher Reference

| AQL Pattern | Cypher Equivalent |
|---|---|
| `FOR v IN 1..3 OUTBOUND @s g` | `MATCH (s)-[*1..3]->(v) WHERE s.node_id = $s` |
| `FOR v, e, p IN 1..2 OUTBOUND @s g` | `MATCH p = (s)-[e*1..2]->(v) WHERE s.node_id = $s` |
| `FOR v IN INBOUND @s g` | `MATCH (s)<-[*1..1]-(v) WHERE s.node_id = $s` |
| `FOR v IN ANY @s g` | `MATCH (s)-[*1..1]-(v) WHERE s.node_id = $s` |
| `FOR v IN 1..2 OUTBOUND @s e1, e2` | `MATCH (s)-[:e1\|e2*1..2]->(v)` |
| `FILTER v.x == "y"` | `WHERE v.x = "y"` |
| `SORT v.score DESC` | `ORDER BY v.score DESC` |
| `LIMIT 5, 10` | `SKIP 5 LIMIT 10` |
| `RETURN v._key` | `RETURN v.node_id AS v_key` |
| `RETURN { id: v._key }` | `RETURN v.node_id AS id` |
| `LENGTH(p.edges)` | `length(p)` |
| `p.edges` | `relationships(p)` |
| `p.vertices` | `nodes(p)` |

## Limitations (Spec 157 Scope)

- **Nested FOR**: not supported — use Cypher directly
- **K_SHORTEST_PATHS / K_PATHS**: deferred to Spec 158
- **SEARCH** (ArangoSearch): deferred to Spec 159
- **@@collection** dynamic binding: must resolve before calling `translate_aql`
- **INSERT/UPDATE/REMOVE**: deferred to Spec 160
- **GRAPH 'name'**: traverses all edge types; use collection list syntax for scoping
- **`v._rev`**: no IVG equivalent; dropped with UserWarning
