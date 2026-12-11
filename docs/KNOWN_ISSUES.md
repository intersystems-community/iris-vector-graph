<!-- markdownlint-disable MD013 -->

# Known issues

These are the issues open on IVG 4.9.0. Each entry names the versions it affects; an entry first found on an earlier build says which. Application developers' issues are listed
before IRIS operators', and within each group the issues you are most likely to hit come first. Each entry gives the
symptom, the versions affected, a workaround, and what to check.

Issues fixed in earlier releases, and older entries that could not be confirmed on 4.6.0, are kept in
[the known-issues history](dev/notes/known-issues-history.md). Fixes are listed in [the changelog](../CHANGELOG.md).

The examples run against an engine opened as in the README's first query:

```python
import iris
from iris_vector_graph.engine import IRISGraphEngine

conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn, embedding_dimension=768)
engine.initialize_schema()
```

## For application developers

### A Cypher `CREATE` of a relationship that already exists adds nothing

- **Symptom:** outside multigraph mode, `CREATE (a)-[:R]->(b)` between a pair that already has an `R` relationship
  returns no error and writes nothing. openCypher adds a second, parallel relationship.
- **Versions:** all 4.x. Early 4.0 builds raised `SQLCODE -119` here instead. Parallel relationships by default are planned for 4.8.0.
- **Workaround:** turn on multigraph mode for the graph (`engine.set_multigraph(graph, True)`) when you need parallel
  relationships, or use `MERGE` when you mean "at most one".
- **Check:** count the relationships after the write.

```python
engine.set_multigraph("trips", True)
engine.execute_cypher("USE GRAPH 'trips' CREATE (:City {id: 'bos'}), (:City {id: 'nyc'})")
for _ in range(2):
    engine.execute_cypher("USE GRAPH 'trips' MATCH (a {id: 'bos'}), (b {id: 'nyc'}) CREATE (a)-[:TRIP]->(b)")
engine.execute_cypher("USE GRAPH 'trips' MATCH (:City {id: 'bos'})-[r:TRIP]->(:City {id: 'nyc'}) RETURN count(r) AS n")["rows"]
# → [[2]]
```

### A query over every graph cannot say which graph a row came from

- **Symptom:** without `USE GRAPH` a query reads every graph, and the same ID in two graphs is two nodes, but no
  function, column or property gives a row's graph: a node's `graph_id` and a relationship's `graph` read as null.
  Two rows for one ID can only be told apart by their other properties.
- **Versions:** 4.6.0.
- **Workaround:** run the query once per graph under `USE GRAPH` and tag the rows yourself: `USE GRAPH ''` for the
  default graph, and the names `engine.list_graphs()` returns, which are the named graphs that hold edges (a graph
  holding only nodes is not listed: keep its name yourself).
- **Check:** the number of rows per ID.

A `City` with ID `bos` in the default graph, beside the `trips` graph's `bos` above:

```python
engine.execute_cypher("CREATE (:City {id: 'bos'})")
engine.execute_cypher("MATCH (c:City {id: 'bos'}) RETURN c.id AS id, c.graph_id AS g")["rows"]
# → [['bos', None], ['bos', None]]
rows = []
for g in [""] + engine.list_graphs():
    r = engine.execute_cypher(f"USE GRAPH '{g}' MATCH (c:City {{id: 'bos'}}) RETURN c.id AS id")
    rows += [[g, *row] for row in r["rows"]]
rows
# → [['', 'bos'], ['trips', 'bos']]
```

### Some catalogue and property reads answer every graph's rows together

- **Symptom:** `get_property_pairs`, `get_property_values`, `property_value_exists`, `get_property_pairs_like` and
  `get_property_keys(label)` read every graph, and do not say which graph a row came from: a node ID held in two graphs
  gives two pairs, and `get_property_keys('L')` lists another graph's keys for a node of the same ID. `CALL db.labels()`,
  `CALL db.propertyKeys()` and `CALL db.relationshipTypes()` list every graph's names under `USE GRAPH` too.
- **Symptom (reifications):** `get_reifications(edge_id)` joins the reifier's properties on its ID alone, so a node of
  the same ID in another graph adds its properties to the reifier's.
- **Symptom (reifying):** `reify_edge` checks for an existing label or property of the reifier by its ID alone, so
  another graph's node of the same ID holding that label or key makes it skip writing the reifier's own.
- **Versions:** all 4.x, found on 4.8.0. `get_nodes_by_property`, `get_nodes_by_label`, `db.schema.nodeTypeProperties`
  and `apoc.meta.data` read one graph from 4.8.0.
- **Workaround:** read one graph in Cypher, `USE GRAPH 'g' MATCH (n) WHERE n.k IS NOT NULL RETURN n.id, n.k`, or
  `get_node_ids_by_property(key, graph='g')` and `get_nodes(ids, graph='g')`.
- **Check:** a node ID held in two graphs with different values of one key, read both ways.

### A product of a constant `WITH` value inside a `CALL { }` answers null

- **Symptom:** `WITH 5 AS w CALL (w) { RETURN w * 2 AS y } RETURN w, y` answers `[[5, None]]`; `w + 2` answers 7, and
  `MATCH (a) WITH a.i AS w CALL (w) { RETURN w * 2 AS y } RETURN w, y` answers the product.
- **Cause:** IRIS (2026.3) answers null for the `CASE` that guards a `*` when the lateral subquery reads a column of a
  CTE that is a constant; the same SQL outside the lateral subquery, and with a column read from a node, answers.
- **Versions:** 4.8.0.
- **Workaround:** compute the product outside the subquery, or import a value read from the graph or a parameter.
- **Check:** `RETURN w, y` has a `None` in `y`.

### A `CALL (n) { RETURN n.k }` and a `COLLECT { }` of an expression fail with `SQLCODE -23`

- **Symptom:** `MATCH (n:A) CALL (n) { RETURN n.k AS a } RETURN a` fails with `Label is not listed among the applicable
tables`; so does `RETURN COLLECT { MATCH (a)-[:R]->(b) RETURN b.n + 1 }` (`COLLECT { ... RETURN b.k }` of a bare
  property answers). `CALL () { MATCH (m:A) RETURN m.k AS a }` and `CALL (a, b) { RETURN a + b }` over `WITH` columns answer.
- **Versions:** 4.8.0.
- **Workaround:** re-match the node inside the subquery without importing it, import `WITH` columns, or collect the bare
  properties and add them in the outer query.
- **Check:** the statement raises, so there is no wrong answer to miss.

### A list-valued property read inside a pattern comprehension or `COLLECT { }` is the text of the list

- **Symptom:** `RETURN [(a)-[:R]->(b) | b.l]` where `b.l` is `[1, 2]` answers `[['[1, 2]']]`, a one-element list holding
  the text, and `COLLECT { MATCH (a)-[:R]->(b) RETURN b.l } + 3` answers `['[1, 2]', 3]`.
- **Versions:** 4.7.2, 4.8.0.
- **Workaround:** read the property outside the comprehension (`MATCH (a)-[:R]->(b) RETURN b.l`).
- **Check:** an element of the answer is a string that starts with `[`.

### `UNWIND` of a list that holds NaN or an infinity fails

- **Symptom:** `UNWIND [0.0/0, 2] AS x RETURN x` raises a JSON parse error from IRIS; `RETURN 0.0/0 AS x` answers NaN.
- **Cause:** the list is built as JSON text for `JSON_TABLE`, and JSON has no spelling for NaN or an infinity.
- **Versions:** 4.8.0 (not checked on older releases).
- **Workaround:** keep the non-finite value out of the list (`UNWIND [2] AS x RETURN x, 0.0/0 AS nan`).
- **Check:** the statement raises, so there is no wrong answer to miss.

### A variable-length hop inside a `CALL { }` is wrong or fails to compile

- **Symptom:** `MATCH (a {id: 'a1'}) CALL { WITH a MATCH (a)-[:R*2]->(t) RETURN t.id AS tid } RETURN tid` fails with
  SQLCODE -400 (`<UNDEFINED>aptv^%qaqpnl`); an uncorrelated `CALL { MATCH (s {id: 'a1'})-[:R*2]->(t) RETURN t.id AS
tid }` answers every node, as if the hop were not there. A parenthesised quantified path pattern of one relationship
  is the same hop and does the same.
- **Cause:** the hop is a recursive query, and the subquery's lateral join and uncorrelated CTE do not carry it. Found
  while testing `OPTIONAL CALL`; it is older than 4.8.0.
- **Versions:** 4.7.2, 4.8.0.
- **Workaround:** put the hop in the outer `MATCH` and pass the node ids into the `CALL`.
- **Check:** a `CALL` body with `*` or a quantifier answers an error or more rows than the hop reaches.

### A label or property key from a row: a write needs an UNWIND of a list or a parameter

- **Symptom:** `MATCH (m:A) WITH m.kind AS kind CREATE (n:$(kind) {id: 'z'})` and `... SET n[kind] = 1` are refused with
  `UnsupportedFeature` naming the `UNWIND` form. In a read (`MATCH (n:$(row.label))`, `n[row.key]`), a name that is not
  a string but a number or a boolean reads as its text and matches nothing, where the same name in a write raises
  `InvalidArgumentType`.
- **Cause:** a write's name is bound as a value once per row, which is known only for an `UNWIND` of a list literal or a
  parameter; the SQL a read runs sees the row's text.
- **Versions:** 4.8.0.
- **Workaround:** `UNWIND` the names (`UNWIND $rows AS row ...`), or run one statement per name.
- **Check:** the refusal names `UNWIND`; a read of a numeric name answers no rows.

### A relationship property computed from a node the same clause creates is refused

- **Symptom:** a `CREATE` or `MERGE` whose relationship property reads a node the same clause creates raises
  `GraphWriteError` and writes nothing: `CREATE (x:L {k: 1})-[:T {w: x.k}]->(y:L)`. A value computed from nodes an
  earlier clause bound (`MATCH (a:L), (b:L) CREATE (a)-[:T {w: a.k + b.k}]->(b)`), a literal, a parameter and a `WITH`'s
  column are stored (4.8.0; 4.6.0 and 4.7.x refused the first of these too, and 4.5.x lost it silently).
- **Cause:** the translator reads a computed value through a `WITH` column of its own, which a node the clause has not
  made yet cannot be read into.
- **Workaround:** write the relationship in a second clause: `CREATE (x:L {k: 1}), (y:L) WITH x, y CREATE
(x)-[:T {w: x.k}]->(y)`.
- **Check:** `MATCH (:L)-[r:T]->() RETURN properties(r)` answers the stored properties.

### A relationship's `SET` of a value a `WITH` carried is refused

- **Symptom:** `MATCH (c)-[q:T]->(d) WITH q, c.k AS s SET q.v = s` and `WITH 5 AS s MATCH (c)-[q:T]->(d) SET q.v =
s * 2` raise `UndefinedVariable: Variable 's' not defined` and write nothing. The same on a node is stored (4.8.0).
- **Cause:** a relationship's property is written by an UPDATE of its edge row, which reads a node's values per row
  through a capture of the row's pairs; the capture is built for a node target only.
- **Versions:** all.
- **Workaround:** write the value itself, or a parameter: `MATCH (c)-[q:T]->(d) SET q.v = c.k` or `SET q.v = $s * 2`.
- **Check:** `MATCH ()-[q:T]->() RETURN q.v`.

### `MERGE (a:L {k: 1})-[r:R]->(b:M {k: 2})` of a whole pattern of unbound nodes makes the pattern again on every run

- **Symptom:** run twice with nothing a MATCH or an earlier MERGE bound, the pattern exists twice: `MATCH (a:L)
RETURN count(a)`, the same for `b` and for `R`, answer 2. With `ON CREATE SET r.p = 'c'` or `ON MATCH SET r.p = 'm'`
  it fails with SQLCODE -1 and writes nothing. A MERGE of one node, and of a relationship between nodes a MATCH or
  another MERGE bound, is idempotent.
- **Cause:** the nodes of a whole pattern are looked up by their properties only when something bound them first; as
  one pattern they are made with it.
- **Versions:** all.
- **Workaround:** MERGE the nodes, then the relationship: `MERGE (a:L {k: 1}) MERGE (b:M {k: 2}) MERGE (a)-[r:R]->(b)
ON CREATE SET r.p = 'c'`.
- **Check:** `MATCH (a:L {k: 1}) RETURN count(a)` answers 1 after any number of runs.

### A `MERGE` key IVG cannot work out before it writes is refused

- **Symptom:** `MERGE (m:L {k: size('abc')})`, `MERGE (m:L {k: sqrt(4)})` and `MERGE (m:L {k: [1, 2] + 3})` raise
  `MERGE cannot work out the value of property 'k' before it writes` and write nothing. A key of literals, parameters,
  arithmetic, `CASE`, `coalesce`, `toString`, `toUpper`, `abs`, `ceil`, `floor`, `toInteger` and a subscript of a list
  or map known before the query runs is worked out, and a key read from the rows (`n.k + 1`) runs one row at a time.
  Before 4.8.0 these stored the key under the expression's own text, and made the node again on every run.
- **Versions:** 4.8.0.
- **Workaround:** compute the value in a `WITH`: `WITH size('abc') AS k MERGE (m:L {k: k}) SET m.q = 2`.
- **Check:** `RETURN size('abc')`.

### `UNWIND range(...)` or a collected list of more than 10,000 rows is refused before a `MERGE ... WITH m, i SET ...`

- **Symptom:** `UNWIND range(1, $n) AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i` with `$n` = 20000, and `MATCH (s:S)
WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i` over more than 10,000 `S`, raise
  `ValueError` naming the limit and write nothing. Below it the statement runs one row at a time in one transaction, each
  row seeing what the rows before it wrote.
- **Cause:** a list the statement does not hold until it runs is run row by row, which costs about a statement per row;
  a limit stops a statement that would run for minutes.
- **Versions:** 4.8.0.
- **Workaround:** write the rows in batches, or pass them as a `$parameter` list: `UNWIND $ids AS i MERGE (m:L {k: i})
WITH m, i SET m.q = i`.
- **Check:** `MATCH (m:L) RETURN count(m)`.

### The `*`, `-`, `/` of two relationship properties in a `SET` is refused, and `size()` of a `WITH` column of a list `+` raises

- **Symptom:** `SET r.total = r.a * r.b`, `r.a - 1` and `r.a / 2` on a relationship raise `SyntaxError` ("a
  relationship's value can read only its own ..."); `r.a + r.b` works. `WITH n.l + n.m AS x RETURN size(x)` raises
  `TypeError` ("size() takes a list or a string"); `size(n.l + n.m)` and `WITH n.l + n.m AS x RETURN x` work. From
  4.9.0 a `+` of a list and a stored string keeps the string (`[1, 2] + '5'` answers `[1, 2, '5']`); a relationship
  string an earlier release wrote can still read as the number it spells (see "A relationship string written before
  4.9.0 reads as the number it spells").
- **Versions:** 4.8.0 and 4.9.0.
- **Workaround:** for a relationship's product or difference, read it with `MATCH ()-[r:T]->() RETURN r.a * r.b` and
  write it back as `SET r.total = $t`; take `size()` of the `+` itself, not of a `WITH` column of it.
- **Check:** `MATCH ()-[r:T]->() SET r.total = r.a * r.b` raises `SyntaxError`.

### A procedure's argument cannot read a variable, and a system procedure cannot follow another clause

- **Symptom:** `MATCH (n:X) CALL ivg.neighbors(n.id) YIELD neighbor ...` raises "argument must be a literal or
  parameter". `CALL db.labels() YIELD label CALL db.relationshipTypes() ...` says a second call is not supported, and
  `MATCH (n:X) CALL db.labels() YIELD label RETURN n.id, label` raises `Undefined variable: label`. Each raises; none
  returns a wrong row. (A second `CALL ivg.*`, and one after a `MATCH`, an `UNWIND` or a `WITH`, run from 4.8.0.)
- **Cause:** an `ivg.*` procedure is one CTE built while the query is translated, so its arguments are read then, not
  per row; `db.*`, `dbms.*`, `apoc.*` and `gds.*` procedures are answered by the engine outside SQL.
- **Versions:** all.
- **Workaround:** run the call as its own statement and pass its answer to the next as a `$parameter`.
- **Check:** the statement raises.

### A number computed by SQL from a row can read back as the other number type

- **Symptom:** `RETURN coalesce(n.zz, n.i + 1)` of an integer `n.i` of 3 answers `4.0`, and `UNWIND [[0.5, 0.5]] AS l
RETURN reduce(s = 0, x IN l | s + x)` answers the integer `1` (the float is `1.0`). A map element that is a string
  of digits (`WITH {a: '1'} AS m RETURN m['a'], m.a`) answers the integer 1 for both.
- **Cause:** IRIS does not carry an integer or a float through arithmetic, a `SUM` or `JSON_VALUE`; IVG decodes the
  column by what the query shows (a literal, a parameter, a stored value's own type). Where the query shows nothing
  (a sum over a list a row holds, an arithmetic result inside `coalesce`), a whole number reads as an integer, as
  `sum()` does, and a number-looking string read from a map reads as a number.
- **Versions:** all.
- **Workaround:** `toFloat()` or `toInteger()` of the value, and keep a digits-only string out of a map you read by key.
- **Check:** `RETURN reduce(s = 0, x IN $l | s + x)` with `[0.5, 0.5]` as `$l` (a parameter list is typed: 1.0).

### `EXISTS (...)` with several patterns refuses a property map

- **Symptom:** `EXISTS { (a)-->(b), (b)-->(c {k: 1}) }` raises "does not support a property map on a node: use WHERE".
- **Cause:** the several-pattern form builds one subquery over every pattern and does not apply a map (a single pattern
  does, 4.8.0).
- **Versions:** 4.8.0.
- **Workaround:** `EXISTS { (a)-->(b), (b)-->(c) WHERE c.k = 1 }`.
- **Check:** the statement raises.

### `MERGE ... ON CREATE SET n = {...}` and `ON MATCH SET n = {...}` on a node are refused

- **Symptom:** `MERGE (n:L {k: 1}) ON MATCH SET n = {k: 1, z: 2}` raises `SyntaxError` ("MERGE ... SET n = {...} on a
  node is not supported") and writes nothing; so does `ON CREATE SET n = {...}`. `ON MATCH SET n += {...}`, each
  property (`ON MATCH SET n.z = 2`) and a relationship's `ON MATCH SET r = {...}` are written.
- **Cause:** replacing every property of a node needs the ids of the nodes the MERGE matched or made, which each
  `ON CREATE` / `ON MATCH` branch finds its own way; only the key-by-key writes are built on them.
- **Versions:** 4.6.0 refuses it. 4.5.x and earlier 4.6.0 builds wrote a label named after the map (CHANGELOG, Fixed:
  Cypher writes) and no property.
- **Workaround:** a `SET` after the `MERGE`, which replaces the properties whether the node was made or matched:
  `MERGE (n:L {k: 1}) SET n = {k: 1, z: 2}`; for the matched case alone, a second query
  `MATCH (n:L {k: 1}) SET n = {k: 1, z: 2}` after the `MERGE`.
- **Check:** `MATCH (n:L {k: 1}) RETURN properties(n)` answers the stored properties.

### Some `MERGE ... ON CREATE SET` / `ON MATCH SET` values are refused

- **Symptom:** in a pattern MERGE, `MATCH (a) MERGE (a)-[:R]->(b {id: 'e'}) ON CREATE SET a.c = a.count + 1` answers
  `<ARGUMENT ERROR> Unsupported argument type`. A relationship's value read from another variable
  (`ON MATCH SET r.w = a.count + 1`) raises `SyntaxError`. `ON MATCH SET n.v = 1 / 0` raises -149 on a node the MERGE
  creates, though ON MATCH does not fire there. A value that reads the merged node itself (`ON MATCH SET n.c =
coalesce(n.c, 0) + 1`, `CASE`, `size(n.id)`), or the merged relationship's own property, works from 4.8.0.
- **Versions:** 4.6.5 to 4.7.2.
- **Workaround:** a `SET` after the `MERGE`, which computes the value on every path:
  `MERGE (n:L {id: $id}) SET n.s = size(n.id)`; for the matched case only, a second `MATCH ... SET`.

### A float computed as minus zero is stored as `0.0`

- **Symptom:** `MATCH ()-[r]->() SET r.f = -r.f` over `r.f = 0.0` stores `0.0`, not `-0.0`, and so does any
  arithmetic IVG computes in SQL whose result is minus zero (`SET n.f = n.f * -1`), and `RETURN -n.f` over a stored
  `0.0` answers `0.0`. openCypher answers `-0.0`. A node property holds no minus zero at all: `SET n.f = $v` with
  `v = -0.0` reads back as `0.0`. On a relationship, a `-0.0` written as a parameter or through the Python API
  (`SET r.f = $v`, `create_edge(qualifiers={"f": -0.0})`) is stored and reads back as `-0.0`.
- **Cause:** IRIS arithmetic has no negative zero: `$DOUBLE(-1) * 0` is `0`.
- **Versions:** all. Before 4.9.0 `RETURN r.f` also read a stored `-0.0` as `0.0`.
- **Workaround:** for a relationship, compute the value in your application and write it as a parameter.
- **Check:** read the value in Python: `math.copysign(1.0, engine.execute_cypher("MATCH ()-[r]->() RETURN r.f")["rows"][0][0])`
  is `-1.0` only for a minus zero.

### A relationship property read from a path by position answers null in some path shapes

- **Symptom:** `relationships(p)[i].w` answers null on a variable-length path
  (`MATCH p = (a)-[:R*1..2]->(b) RETURN relationships(p)[0].w`), with an index that is not a literal
  (`relationships(p)[$i].w`), and after `WITH p`; `last(relationships(p)).w` fails. On a fixed-length path, a literal
  index answers the property: `MATCH p = (a)-[r:R]->(b) RETURN relationships(p)[0].w` answers what `r.w` answers.
- **Cause:** in these shapes the SQL still reads the element of `relationships(p)` as 4.8.0 did: it takes the
  relationship's type name as the element and looks the property up as a node's, which finds no row.
- **Versions:** 4.9.0 for the shapes above; 4.8.0 for every `relationships(p)[i].w`. Earlier releases were not checked.
- **Workaround:** name the relationship in the pattern and read `r.w`; on a variable-length path, read the list
  `[x IN relationships(p) | x.w]` and index it (`[x IN relationships(p) | x.w][0]`).
- **Check:** `MATCH p = ()-[:R*1..1]->() RETURN relationships(p)[0].w LIMIT 1` answers null for a relationship that
  holds `w`.

### A whole-number result of `SET` arithmetic reads back as an integer

- **Symptom:** `MATCH (n {id: 'h'}) SET n.w = n.w * 1.5` over `w: 2` stores the integer `3`, though `RETURN 2 * 1.5`
  answers `3.0`; on a relationship, `SET r.w = r.w * 1.5` and `SET r.w = $v` with `v = 3.0` do the same. openCypher
  answers the float `3.0`. A result with a fraction (`3 * 1.5` is `4.5`), a literal `3.0`, a Python-written `3.0` and
  a node's `SET n.w = $v` keep the float.
- **Versions:** 4.6.5 and 4.7.0 (found during 4.7.0; planned for 4.7.1).
- **Workaround:** read the value with `toFloat(n.w)`, which answers `3.0`; comparisons (`n.w = 3`) are unaffected.

### `RETURN r.p` of a relationship number past 64-bit integers answers an integer

- **Symptom:** after `SET r.p = 1e20`, `RETURN r.p` answers the integer `100000000000000000000` where openCypher
  answers the float `1e+20`. `collect(r.p)`, an `UNWIND` of it and arithmetic (`r.p * 1.0`) answer `1e+20` (measured
  2026-11-12, 2026.3).
- **Versions:** 4.6.5 and 4.7.0 (found during 4.7.0; planned for 4.7.1).
- **Workaround:** `RETURN toFloat(r.p)`, which answers `1e+20`.
- **Check:** `RETURN r.p` after `SET r.p = 1e20` answers `100000000000000000000`.

<a id="a-property-cannot-tell-a-number-from-a-string-that-spells-it"></a>

### A relationship string written before 4.9.0 reads as the number it spells

- **Symptom:** a relationship property an earlier release stored as a JSON string that spells a number
  (`{"score": "0.95"}`, `{"n": "1"}`) reads in 4.9.0 as that number, as it did in 4.8.0: `RETURN r.score` and
  `properties(r)` answer 0.95, `WHERE r.score = 0.95` matches it, and `ORDER BY` and arithmetic read it as the number.
  Before 4.9.0 a Cypher `CREATE`, `SET` or `MERGE` stored every relationship number this way, so the reading keeps
  those numbers numbers; it also reads a string an earlier release stored (`create_edge(qualifiers={"score": "0.95"})`,
  a Cypher `{score: '0.95'}`) as the number. Only a string that spells a number as JSON does reads so: `".95"`,
  `"1e20"` and `"inf"` stay strings. A value 4.9.0 writes keeps its type: a Cypher write stores a number as a JSON
  number, and a string that spells a number carries a type marker, so `WHERE r.score = 0.95` matches the number and
  `<> 0.95` the string, as openCypher does.
- **Symptom (string filters):** such a value no longer equals the string it spells. On a namespace upgraded from 4.8.0,
  `WHERE r.since = '2021'` matched a stored `{"since": "2021"}` and now matches no row; write `WHERE r.since = 2021`.
- **Symptom (nodes):** a node number that `create_node`, `bulk_create_nodes`, `store_node` or another Python writer
  stored under 4.6.3 or earlier is the text `'0.95'`, and reads as the string `'0.95'`, as in 4.8.0. A node string
  4.9.0 or 4.8.0 wrote reads as the string.
- **Symptom (NDJSON import):** `import_graph_ndjson` reads a `"kind"`-line file (the format `export_graph_ndjson`
  writes, which has no header line) as a 4.8.0 export: a relationship qualifier that is a plain JSON string spelling a
  number, a boolean, a list or a map (`"qualifiers": {"n": "1"}`) imports as that value. Write the string as
  `{"$ivg_type": "string", "value": "1"}`, the form a 4.9.0 export writes it in, to keep it a string.
- **Cause:** the upgrade gives every existing value the type 4.8.0 read it as and writes no type marker for it, and a
  4.8.0 row does not record which of these strings were written as strings. An SQL `UPDATE` of a relationship row
  that is not a 4.9.0 typed write (IVG 4.8.0, or your own SQL) drops the row's type markers, and every leaf of that
  row then reads by its text in this way.
- **Versions:** 4.9.0, for relationship values written by 4.8.0 and earlier and for rows updated outside 4.9.0's
  writers. Before 4.9.0 every relationship string that spells a number read as the number, whoever wrote it, and so
  did `WHERE r.score = 0.95`.
- **Workaround:** write the values you know are strings again with 4.9.0, for example
  `MATCH ()-[r:SCORED]->() WHERE r.source = 'survey' SET r.score = toString(r.score)`, which stores the string with
  its marker. Numbers need nothing. For a node number an old Python writer stored as text, see
  [To 4.6.4](migration/upgrading-from-older-releases.md#to-464-numbers-the-python-api-writes). `toFloat(x.score)`
  answers the float for every stored form.
- **Check:** `SELECT qualifiers FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND o_id = ?` shows `"score": "0.95"`
  (quoted) for such a string; 4.9.0 stores the number 0.95 as `"score": 0.95`.

```python
engine.create_node("sc1", labels=["Scorer"])
for q in ("q1", "q2", "q3"):
    engine.create_node(q, labels=["Answer"])
engine.create_edge("sc1", "SCORED", "q1", qualifiers={"score": 0.95})
engine.create_edge("sc1", "SCORED", "q2", qualifiers={"score": ".95"})
engine.create_edge("sc1", "SCORED", "q3", qualifiers={"score": "0.95"})
engine.execute_cypher(
    "MATCH (:Scorer {id: 'sc1'})-[r:SCORED]->(q) RETURN q.id, r.score ORDER BY q.id"
)["rows"]
# → [['q1', 0.95], ['q2', '.95'], ['q3', '0.95']]
engine.execute_cypher(
    "MATCH (:Scorer {id: 'sc1'})-[r:SCORED]->(q) WHERE r.score = 0.95 RETURN q.id ORDER BY q.id"
)["rows"]
# → [['q1']]
```

On 4.8.0 the same calls answer `0.95` for `q3`, and the filter matches all three. After the upgrade, edges 4.8.0
wrote read as `RETURN` read them there, and the filter agrees with `RETURN`: `q3`'s string still answers `0.95` and
matches, until it is written again, and `q2`'s `'.95'` no longer matches.

<a id="a-string-inf-is-an-infinity-to-a-number-filter"></a>

### A node NaN or infinity the Python API writes reads as its text inside a list, a map or a whole node

- **Symptom:** after `create_node("m", properties={"p": float("inf"), "q": float("nan")})`, `RETURN n.p, n.q`,
  `get_node()`, `properties(n)`, a filter (`n.p >= $v` with `v = float('inf')`, `n.p > -1e308`) and `ORDER BY n.p`
  read the floats. Inside a list or map the query builds they read as the text `'inf'`, `'-inf'` or `'nan'`:
  `collect(n.p)`, `{k: n.p}`, `RETURN n` and `[x IN nodes(p) | x.p]`. `toFloat(n.q)` answers null and `n.q + 1`
  answers `'nan1'`. The REST API answers null for every node or relationship NaN and infinity, whoever wrote it, since
  JSON has no spelling for them. The same writes through Cypher (`SET n.p = $v`) read as the floats in a list, a map
  and a whole node.
- **Cause:** `create_node`, `store_node`, `bulk_create_nodes`, `BulkLoader.load_nodes`, `reify_edge`, `load_networkx`,
  `import_graph_ndjson` and `IRISGraphStore.write_nodes` store a node NaN or infinity as its text with a float marker.
  `RETURN n.p`, the filters and the sort read the marker; the readers that build a list or map read the text.
- **Versions:** 4.9.0. From 4.6.5 to 4.8.0 every reader answered the text, and the filters read the text `'inf'`,
  `'-inf'`, `'Infinity'` and `'-Infinity'` as the infinity, so a string written as such matched a number filter too.
  From 4.9.0 such a string is a string to every filter.
- **Workaround:** write a node NaN or infinity with a Cypher parameter, `MATCH (n {id: $id}) SET n.p = $v`, which
  stores the number; that also retypes one the Python API stored. Or read the value on its own (`RETURN n.p`).
- **Check:** `MATCH (n {id: $id}) RETURN collect(n.p)` answers `['inf']` for a node `create_node` gave `p: inf`.

### A relationship NaN or infinity reads as the text `'NAN'` in some expressions

- **Symptom:** a relationship property holding NaN or an infinity reads back as the float from `RETURN r.w`, but
  `min(r.w)`, `max(r.w)`, `toString(r.w)`, `r.w + 1`, a variable-length path's `[x IN relationships(p) | x.w]`, a
  list comprehension and the element `e` of `any(e IN [r.w] WHERE ...)` answer the text `'NAN'` (`'INF'`, `'-INF'`).
- **Cause:** the value is stored as the JSON string `"NAN"`, `"INF"` or `"-INF"` with a float marker, and those
  readers read the text. The writers that store one: `set_edge_weight(a, p, b, float("nan"))`,
  `BulkLoader.load_edges` and a Cypher `SET r.w = 0.0 / 0`. `create_edge`, `store_edge`, `bulk_create_edges`,
  `load_networkx` and the NDJSON import of a bare `NaN` refuse such a value with `ValueError`, as 4.8.0 did.
  `create_edge_temporal` refuses a NaN or minus-infinity weight and a NaN or infinite attribute; a weight of
  infinity is stored on the relationship row as `0`.
- **Versions:** 4.9.0. 4.8.0 stored `set_edge_weight`'s and Cypher's the same way and read them as the lower-case
  text `'nan'` (`'inf'`, `'-inf'`) in the same expressions, and `BulkLoader.load_edges` wrote the invalid JSON token
  `NaN`, which failed every read of the row. Planned for the next release.
- **Workaround:** keep NaN and the infinities out of relationship properties (store null, or a flag beside the
  number), or read the value on its own (`RETURN r.w`).
- **Check:** after `set_edge_weight("a", "R", "b", float("nan"))`, `MATCH ({id: 'a'})-[r:R]->() RETURN toString(r.weight)`
  answers `'NAN'`.

### By default the SHACL class hierarchy is read from every graph

- **Symptom:** a shape on `Employee` validating graph B also treats `X` as a subclass of `Employee` when graph A holds
  `X rdfs:subClassOf Employee`. Nodes labelled `X` in graph B are then checked against the shape, and `sh:class
Employee` accepts a node of class `X`. The hierarchy limit (10,000 `rdfs:subClassOf` edges, or
  `ledger.shape_hierarchy_limit` for the shape gate) counts the edges of all graphs, so one large ontology makes every
  graph's check refuse with `hierarchy_too_large`. This is the default, kept so that no 4.8.0 check changes.
- **Versions:** 4.8.0; from 4.9.0 only when `hierarchy_graphs` is not given.
- **Workaround:** name the graphs the hierarchy comes from: `engine.validate_shacl(shapes, hierarchy_graphs=["onto"])`,
  and `ledger.register_shape(name, shape, hierarchy_graphs=["onto"])` for the shape gate. The limit then counts the
  named graphs only. Before 4.9.0: keep `rdfs:subClassOf` edges that must not apply everywhere out of the namespace,
  or in a namespace of their own.
- **Check:** `SELECT graph_id, COUNT(*) FROM Graph_KG.rdf_edges WHERE p = 'http://www.w3.org/2000/01/rdf-schema#subClassOf'
GROUP BY graph_id` lists the hierarchy a default check reads; `ledger.shapes().get(name).hierarchy_graphs` is `None`
  for a shape that reads every graph.

### A commit that adds an `rdfs:subClassOf` edge is not checked against the nodes it brings under a shape

- **Symptom:** with a shape on `Employee` registered on the ledger, a commit that adds
  `Contractor rdfs:subClassOf Employee` is accepted even when nodes labelled `Contractor` lack what the shape asks
  for. The shape gate checks the entities a changeset reaches: here the two class nodes and the nodes one
  relationship from them. A node labelled `Contractor` has no relationship to the class node, so it is not checked. A
  node typed by an `rdf:type` edge to `Contractor` is one relationship away, and the commit is refused for it; a node
  typed with a subclass of `Contractor` is two away, and is not checked.
- **Versions:** 4.8.0 (the shape gate is new in 4.8.0).
- **Workaround:** after changing the class hierarchy, run `engine.validate_shacl(shapes)` over the whole graph, which
  checks every node, and repair what it reports.
- **Check:** `engine.validate_shacl(shapes).violations` after the commit lists the nodes the new edge put under the
  shape.

### Arithmetic and `size()` read a stored string that spells a number, a list or a map as one

- **Symptom:** after `CREATE (:C {code: '7'})`, `MATCH (c:C) RETURN c.code + 1` answers `8` (openCypher: `'71'`) and
  `c.code * 2` answers `14` (openCypher raises TypeError). For a stored `'[1, 2]'`, `size(n.p)` answers `2` (openCypher:
  `6`) and `n.p + 1` answers `[1, 2, 1]` (`'[1, 2]1'`); `size()` of a stored `'{"a": 1}'` answers `1` (`8`), and of
  `'true'` raises TypeError (`4`). `'' + 1` answers `1` (`'1'`), and `n.l + n.s` with `l = [1, 2]` and `s = '5'`
  answers `[1, 2, 5]` (`[1, 2, '5']`). The same holds for a `WITH` column of such a property. `RETURN n.p`, filters
  and `ORDER BY n.p` read the string.
- **Cause:** arithmetic and `size()` read the property's stored text and guess its type from the spelling; they do
  not read the type marker 4.9.0 writes with it.
- **Versions:** all; 4.8.0 answers the same, for strings written by the Python API and by Cypher.
- **Workaround:** convert first: `toString(c.code) + 1` answers `'71'` and `size(toString(n.p))` the length of the
  string.
- **Check:** `RETURN n.p, n.p + 1` on the row: the first column is the string, the second the number.

<a id="a-stored-string-that-spells-a-boolean-a-list-or-a-map-reads-as-one-and-u0000-as-the-empty-string"></a>

### A string written before 4.9.0 that spells a boolean, a list or a map reads as one, and `"\u0000"` as the empty string

- **Symptom:** a property an earlier release stored holding the string `'true'` or `'false'` reads in 4.9.0 as the
  boolean `True` or `False`, one holding JSON list or map text (`'[1, 2]'`, `'{"a": 1}'`) as the list or map, and one
  holding the one-character string `"\u0000"` as `''`, as in 4.8.0, on nodes and relationships, through every reader,
  filter and sort. openCypher reads back the strings. A string 4.9.0 writes reads as the string through every writer
  and reader (`create_node`, `create_edge`, `bulk_create_nodes`, NDJSON, Cypher `CREATE`, `SET` and `MERGE`;
  `RETURN x.p`, `get_node()`, `properties(x)`, a whole node or relationship, `collect()`, a `WITH` column, REST, Bolt
  and GraphQL): it carries a type marker. Only text that starts and ends with `[` and `]`, or `{` and `}`, and parses
  as JSON reads as a list or map: `'[a]'`, `' [1]'` and `'[1, 2'` stay strings.
- **Cause:** a boolean is stored as the text `true` or `false` and a list or map as its JSON, the same bytes as those
  strings, and IRIS SQL keeps the empty string as `$Char(0)`. The upgrade gives every existing value the type 4.8.0
  read it as and writes no marker for it. An SQL `UPDATE` of the row that is not a 4.9.0 typed write (IVG 4.8.0, or
  your own SQL) drops the row's markers, and its values then read this way.
- **Versions:** 4.9.0, for values written by 4.8.0 and earlier and for rows updated outside 4.9.0's writers. Before
  4.9.0 every such string read this way, whoever wrote it.
- **Workaround:** write the values you know are strings again with 4.9.0: `SET n.flag = toString(n.flag)` for a
  boolean spelling, or `SET n.text = $s` with the string as a parameter (`store_node` and `create_node` work too).
- **Check:** `RETURN x.p` next to `toString(x.p)` shows the type.

In `ORDER BY`, a string the query builds that spells a number or a list sorts as one, though it reads as the string:
`UNWIND ['7', '10', 'a', '[1]'] AS v RETURN v ORDER BY v` answers `'[1]', 'a', '7', '10'` (openCypher:
`'10', '7', '[1]', 'a'`); `ORDER BY toString(v)` gives the text order. A `node_id` sorts so too:
`MATCH (x:L) RETURN x.node_id ORDER BY x.node_id` puts the ids that spell a number after the others, `'9'` before
`'10'`, except where IVG answers a label scan natively, which sorts them as text.

```python
engine.create_node("note1", labels=["Note"], properties={"text": "[1, 2]", "tags": ["a", "b"]})
# → True
engine.execute_cypher("MATCH (n:Note {id: 'note1'}) RETURN n.text, n.tags")["rows"]
# → [['[1, 2]', ['a', 'b']]]
```

On 4.8.0 the same calls answer `[[[1, 2], ['a', 'b']]]`, and so does a `note1` 4.8.0 wrote after the upgrade, until
it is written again.

### The one-character string NUL reads as `''` inside a list, a map or `properties()`

- **Symptom:** a property holding the string `"\u0000"` reads back as `"\u0000"` from `RETURN x.p` and `get_node()`,
  but as `''` inside a list or map the query builds: `collect(x.p)`, `[x.p]`, `{v: x.p}`, `properties(x)`, and on a
  relationship also `RETURN r` and a path's relationships. `size(x.p)` answers `0`. openCypher answers `"\u0000"`, and
  a size of `1`. Every writer, on nodes and relationships.
- **Cause:** IRIS SQL keeps the empty string as `$Char(0)`, and its JSON functions spell an SQL `''` as `"\u0000"`, so
  inside JSON the one-character string NUL and the empty string are the same text. IVG reads `"\u0000"` in a list or
  map as `''`.
- **Versions:** 4.9.0. In 4.8.0 a stored NUL read as `''` through every reader.
- **Workaround:** read the property on its own (`RETURN x.p`), not inside a list or map.
- **Check:** `MATCH (n {id: $id}) RETURN n.z, collect(n.z)` answers `'\x00'` and `['']` for a node whose `z` is
  `"\u0000"`.

### A list holding NaN or an infinity is refused or stored as text, and a nested list is refused by `SET n += $m`

- **Symptom:** these writes raise and store nothing:
  - every relationship writer, for a list or map holding NaN or an infinity:
    `create_edge("a", "R", "b", qualifiers={"l": [1.0, float("nan")]})` raises `ValueError` ("NaN and infinities are
    refused inside a list or map"), and a Cypher write of such a list to a relationship raises `GraphWriteError`;
  - `MERGE ... ON CREATE SET n.p = $l` and `ON MATCH SET n.p = $l` with such a list: `GraphWriteError` ("a node
    property holds NaN or an infinity inside a list or map, which JSON cannot store: nothing written");
  - a node `SET` that reads such a list from another node or relationship (`SET m.p = n.l`): SQLCODE -149;
  - `SET n += $m` and `SET n = $m`, on a node or a relationship, when a value of `m` is a nested list
    (`{k: [[1], [2]]}`): `TypeError` (`InvalidPropertyType`: "must be a scalar or a list of scalars, not a map or a
    nested collection"). `SET n.p = [[1], [2]]` and `create_node(properties={"p": [[1], [2]]})` store it.

  A node list holding NaN or an infinity that `create_node` or `SET n.p = $l` stores is kept as its text
  `'[1.0, NaN]'`: `RETURN n.p` answers the list, `properties(n)` answers the text, and `size(n.p)` and `n.p[0]` fail
  with SQLCODE -149.

- **Cause:** IRIS's JSON has no NaN or infinity, so neither a relationship's JSON column nor IRIS's list functions can
  hold such a list. IVG refuses a value it cannot store as the value rather than store it changed, and keeps a node's
  as text that only `RETURN n.p` decodes.
- **Versions:** 4.6.0 and later.
- **Workaround:** keep NaN and the infinities out of lists (store such a value as a property of its own); write a nested
  list property with `SET n.p = $l`, not inside `SET n += $m`.
- **Check:** the write raises, so there is no wrong answer to miss; for a stored node list, `RETURN properties(n)`
  shows the text.

### `ORDER BY` of a list property sorts a string element that spells a number as the number

- **Symptom:** over nodes whose `p` is `['123']`, `['a']` and `[9]`, `MATCH (n:L) RETURN n.id ORDER BY n.p` puts `['a']`
  before `['123']`. openCypher compares the elements as strings, so `['123']` comes first. A string element that spells
  a boolean or a time sorts as that value too. `ORDER BY n.p[0]` sorts the same way.
- **Cause:** the sort key of a list reads each string element as the kind its text spells.
- **Versions:** 4.9.0; 4.8.0 sorts the same way.
- **Workaround:** store the sort key as a string property of its own and sort by it, or sort in the application.
- **Check:** the Symptom's query answers `['a']` before `['123']`.

### A stored string that spells a date or a duration compares as one with another stored value

- **Symptom:** over nodes whose `p` is the string `'P1D'` (written by `create_node` or `SET n.p = 'P1D'`) and
  `'P2D'`, `MATCH (a {id: 'a'}), (b {id: 'b'}) RETURN a.p < b.p, a.p = b.p` answers `null` and `false`, as two
  durations compare. openCypher compares the two strings: `true` and `false`. A string that spells a date, a time or
  a datetime compares with another stored value by its temporal order, and against a stored string that spells none
  answers `null` for `<`.
- **Cause:** a temporal value is stored as its ISO 8601 text with no type mark, the same bytes as a string that spells
  it, so a comparison of two stored values reads both as 4.8.0 did.
- **Versions:** 4.9.0; 4.8.0 compares them the same way. A comparison with a parameter or a literal string compares
  the strings.
- **Workaround:** pass one of the two strings as a parameter (`a.p < $b`).
- **Check:** the Symptom's query answers `null` and `false`.

### `WITH r.p AS x RETURN DISTINCT x` keeps 1 and 1.0 as two rows

- **Symptom:** over two relationships holding `p: 1` and `p: 1.0`, `MATCH ()-[r:R]->() WITH r.p AS x RETURN DISTINCT x`
  answers two rows, `1` and `1.0`. openCypher answers one, as `MATCH ()-[r:R]->() RETURN DISTINCT r.p` does. A node
  property answers one row in both forms.
- **Cause:** after a `WITH`, the `DISTINCT` compares the relationship value's typed text, in which `1` and `1.0` differ,
  where `RETURN DISTINCT r.p` compares the values.
- **Versions:** 4.9.0. 4.8.0 keeps `1` and `1.0` apart in both forms, and also answers a relationship string that
  spells a number or a boolean (`'1'`, `'true'`) as one row with that number or boolean.
- **Workaround:** `RETURN DISTINCT r.p` without the `WITH`, or `WITH toFloat(r.p) AS x` when every value is a number.
- **Check:** the Symptom's query answers two rows.

### `size()` of a stored string that spells a number, a boolean or a map raises

- **Symptom:** over a node or relationship whose `p` is the string `'7'`, `'true'` or `'{"a": 1}'`,
  `RETURN size(n.p)` fails the whole statement with `TypeError: InvalidArgumentType: size() takes a list or a string,
not a number, a boolean or a map`. openCypher answers the string's length (1, 4, 8).
- **Cause:** `size()` reads the stored text by the kind it spells, not by the type it is stored with.
- **Versions:** 4.9.0; 4.8.0 raises the same way.
- **Workaround:** `size(toString(n.p))`.
- **Check:** the Symptom's query raises.

### On a namespace without typed storage, a number comparison with a missing property answers false

- **Symptom:** on a namespace where typed storage is off (4.9.0 before `initialize_schema()` turns it on, and 4.8.0), over a node with no `p`, `RETURN n.p = 1`, `n.p <> 1` and `n.p = $v` with a number `v` answer
  `false`, also inside a map (`{k: n.p = 1}`) or a `WITH`. openCypher answers null. `n.p IN [1]` answers null, and a
  namespace with typed storage on answers null for every form.
- **Cause:** the comparison's SQL tests that the stored value is a number before it compares, and for a missing value
  that test is false, not null.
- **Versions:** 4.8.0, and 4.9.0 until `initialize_schema()` has run.
- **Workaround:** run `engine.initialize_schema()` once (the 4.9.0 upgrade step), or test for the property first:
  `CASE WHEN n.p IS NULL THEN null ELSE n.p = 1 END`.
- **Check:** `engine.status().typed_storage["on"]` is `False`, and `MATCH (n) WHERE n.p IS NULL RETURN n.p = 1 LIMIT 1`
  answers `false`.

### From ObjectScript, `IVG.CypherEngine` answers a list or a map as a string

- **Symptom:** `Set e = ##class(IVG.CypherEngine).Local()` then `e.QueryJson("MATCH (n {id: 'x'}) RETURN n.tags")`
  answers a list property `[1, 2]` as the JSON string `"[1, 2]"`, and a map as the string of its text; `e.Query(...)`
  holds the same strings. A list of strings is Python's text of it (`"['a', 'b']"`), which is not JSON. From Python,
  `execute_cypher` answers the list and the map.
- **Cause:** the ObjectScript entry points write each list or map cell of a result as its text. Typed ObjectScript
  reads are planned for the next release.
- **Versions:** all 4.x.
- **Workaround:** return the elements you need as separate columns (`RETURN n.tags[0], size(n.tags)`), or run the
  query from Python.
- **Check:** `{}.%FromJSON(e.QueryJson("RETURN [1, 2] AS l")).rows.%Get(0).%GetTypeOf(0)` answers `"string"`.

<a id="an-element-of-a-collected-boolean-expression-read-by-position-answers-1-or-0"></a>

### An element of a collected boolean expression, read by position, answers `1` or `0`

- **Symptom:** `UNWIND [1, 2, 3] AS k WITH k ORDER BY k WITH collect(k > 1) AS l RETURN l[0], head(l)`
  answers `0`, `0` where openCypher answers `false`, `false`. `RETURN l`, a `RETURN collect(k > 1)` and an
  `UNWIND l` answer booleans (measured 2026-11-11, 2026.3, both routes).
- **Cause:** the SQL lists a boolean expression's `1` / `0` with `JSON_ARRAYAGG`, as 4.6.5 did. Row 21's first form,
  `'[' || LIST(CASE ... THEN 'true' ...) || ']'`, failed at Prepare on IRIS 2026.3
  (`<LIST>LoadTableFunction+10^%qTable`) in TCK Precedence1 [21], [25]-[28]; the engine reads a `RETURN` column of
  such a list as booleans, and an `UNWIND` of it reads `true` / `false`, but a subscript reads the stored `1` / `0`.
- **Versions:** all 4.x.
- **Workaround:** `l[0] = 1` tests the element (`[b IN l | b = 1]` still answers `1` / `0`; measured
  2026-11-11).
- **Check:** `RETURN l[0]` of the Symptom's query answers `0`.

<a id="a-boolean-property-of-a-map-row-reads-as-false-in-a-case-when"></a>

### A boolean property of a map row reads as false in a `CASE WHEN`

- **Symptom:** the query below answers null on both rows (openCypher: `[2]`, then null), and `NOT input.fixed` is
  true on both. TCK Quantifier9-12's invariants hold anyway, since both sides read the same value (measured
  2026-11-11 on 4.6.5 and 4.7.0, both routes).

<!-- doc-test: skip reason="shows a wrong answer; tests/e2e/test_470_tck_unwind_shapes_e2e.py pins the right one as a strict xfail" -->

```cypher
UNWIND [{list: [2], fixed: true}, {list: [1, 2, 3], fixed: false}] AS input
RETURN CASE WHEN input.fixed THEN input.list ELSE null END AS l
```

- **Cause:** the predicate is `JSON_VALUE(..) = 'true'`, and `Graph_KG.JSON_VALUE` answers `'1'` for a JSON `true`.
- **Versions:** all 4.x.
- **Workaround:** `CASE WHEN input.fixed = true THEN ...` tests the boolean (measured 2026-11-11, both routes;
  the list it answers there still comes back as its text, `'[2]'`).
- **Check:** the Symptom's query answers null on its first row.

<a id="an-unwound-boolean-or-empty-string-of-a-list-built-at-run-time-reads-as-1-0-or-null"></a>

### `toString()` of an unwound boolean of a list built at run time answers `'1'` or `'0'`

- **Symptom:** `MATCH (n:Flag) WITH collect(n.flag) AS l UNWIND l AS x RETURN toString(x)` answers `'1'` and `'0'`
  for `true` and `false`, where openCypher answers `'true'` and `'false'`; so does `UNWIND $p AS x RETURN toString(x)`
  over a parameter list of booleans. `RETURN x`, `collect(x)`, a `WITH` of `x`,
  `x = true` and `x = ''` answer as openCypher does since 4.7.0 (before, `x` read as `'1'`, `'0'` or null for `true`,
  `false` and `''`, and `collect(exists(n.p))` listed `1` and `0`).
- **Cause:** IRIS's `JSON_TABLE`, which the `UNWIND` reads such a list with, hands a JSON boolean on as `1` or `0`.
  Since 4.7.0 the list goes through `CY_LIST_KINDS`, which puts each element's kind beside it, and the reads above
  consult it; `toString()` does not yet.
- **Versions:** all 4.x.
- **Workaround:** `CASE WHEN x = true THEN 'true' WHEN x = false THEN 'false' ELSE toString(x) END` answers
  `'true'` and `'false'` (measured 2026-11-10, both routes).
- **Check:** the Symptom's query over a node whose `flag` is `true` answers `'1'`.

### `nodes(p)` of a variable-length path answers node ids

- **Symptom:** `MATCH p = (a)-[:R*2]->(b) RETURN nodes(p)` answers `['a', 'b', 'c']`, the node ids, where openCypher
  answers the nodes, and so do `tail(nodes(p))` and `reverse(nodes(p))` of such a path. Of a fixed-length path
  `RETURN nodes(p), relationships(p)` answers the nodes and the relationships as `RETURN [a, b]` and `RETURN [r]` spell
  them (`{"_id", "_labels", "_props"}` and `{"type", "props"}` each; before 4.7.0 the ids and the types), and so do
  `tail()` and `reverse()` of them; `relationships(p)` of a variable-length path answers the relationships.
- **Cause:** a path is built in SQL as its ids and types; the nodes are read back where a query reads their
  properties, and a `RETURN` of `nodes(p)` itself of a fixed-length path.
- **Versions:** all 4.x (a fixed-length path's, before 4.7.0).
- **Workaround:** read what you need through the path: `[x IN nodes(p) | x.name]`, `[x IN nodes(p) | labels(x)]`,
  or a fixed-length pattern and `RETURN a, b`.
- **Check:** `RETURN nodes(p)` of a variable-length match answers strings, not maps.

### `UNWIND nodes(p) AS x WITH x ...` over a variable-length path fails with SQLCODE -149

- **Symptom:** `MATCH p = (a)-[:R*2]->(b) UNWIND nodes(p) AS x WITH x RETURN x.id` fails with `SQLCODE -149`, whatever
  the later clauses filter. The query never answers wrongly.
- **Cause:** not yet traced; queued for 4.8.0.
- **Versions:** all 4.x (the 4.7.2 review found it on the 4.7.1 base).
- **Workaround:** use a list comprehension over the path, which answers correctly:
  `RETURN [x IN nodes(p) WHERE x.p > 1 | x.id]`, or `UNWIND nodes(p) AS x RETURN x.id` with no `WITH` after it.
- **Check:** the error names `SQLCODE -149`.

### A range over a `$parameter` inside a path's `nodes(p)` fails with "Incorrect number of parameters"

- **Symptom:** `MATCH p = (a)-[:R*2]->(b) WHERE any(x IN nodes(p) WHERE x.p > $v) RETURN count(p)`, and the same range
  in a list comprehension over `nodes(p)` (`RETURN [x IN nodes(p) WHERE x.p > $v | x.id]`), fail with
  `<ARGUMENT ERROR> Incorrect number of parameters`. The query never answers wrongly.
- **Cause:** the parameter's value is bound once, and the generated SQL names it in three places.
- **Versions:** all 4.x. Found in the 4.7.2 review on the 4.7.1 base, with or without the number rule.
- **Workaround:** write the number into the query text (`x.p > 5`).
- **Check:** the error names `Incorrect number of parameters`.

### A list predicate over a list holding a stored NaN fails

- **Symptom:** over a list built from a node property holding NaN or an infinity a Cypher write stored
  (`any(e IN [n.p] WHERE ...)`, `all(...)`, `none(...)`, `single(...)`), the query fails with SQLCODE -400
  (`Parsing error`). So does an `UNWIND` of such a list (`WITH collect(n.p) AS c UNWIND c AS e RETURN e`).
- **Cause:** the predicates and the `UNWIND` read the list's elements through IRIS's `JSON_TABLE`, whose JSON has no
  NaN or infinity.
- **Versions:** all 4.x. A NaN or infinity the Python API (`create_node`, `bulk_create_nodes` and the other Python
  writers) stored is not affected: `any(e IN [n.p] WHERE e > 0)` over its infinity answers `true`. A Cypher-written NaN or infinity also fails in a
  path's node list: `MATCH p = (a)-[:R]->(n) RETURN [x IN nodes(p) | x.p]` fails with SQLCODE -400 (`ILLEGAL VALUE`
  in `JSON_ARRAYAGG`).
- **Workaround:** filter such values out first (`WHERE n.p = n.p`, which NaN fails, or `toString(n.p) <> 'NaN'`).
- **Check:** the error names `Parsing error`.

### Two `OPTIONAL MATCH` variable-length shapes are refused

- **Symptom:** an `OPTIONAL MATCH` over a variable-length hop raises `ValueError` naming the hop and the rewrite in
  two cases. The first is a new start walking to an end an earlier clause bound, when the query reads the hop's
  relationships or its path: `MATCH (x:L {name: 'c'}) OPTIONAL MATCH (a:L)-[r:R*1..2]->(x) RETURN a.name, size(r)`.
  The second is a hop from a bound node that walks more than 20,000 paths. The same hop without `r` or the path
  answers, and so does every hop from a bound start, with any `WHERE`, map or labels.
- **Cause:** IRIS cannot LEFT JOIN a `JSON_TABLE` that reads an outer row, so the engine walks such a hop from the
  bound node's rows and writes the paths into the statement. A walk from the bound end runs backwards, so its
  relationships and path would come out in the reverse of the pattern's order. A walk past 20,000 paths would make
  the statement too long.
- **Versions:** 4.6.0 refuses these. 4.5.x and earlier 4.6.0 builds answered them with rows of the wrong width and
  the start nulled, or raised `Undefined variable`.
- **Workaround:** match the hop alone and filter in a `WITH`:
  `OPTIONAL MATCH (a)-[r*1..2]->(b) WITH a, b, r WHERE ...`. That drops the row of nulls a node with no path keeps
  under `OPTIONAL MATCH`. For the bound end, write the pattern from it: `OPTIONAL MATCH (x)<-[r:R*1..2]-(a:L)`.
- **Check:** `"OPTIONAL MATCH" in str(error)` and `"WITH a, b WHERE" in str(error)`.

### A variable-length read of many paths fails past IRIS's string limit

- **Symptom:** a variable-length read that lists its paths (no `DISTINCT` on the far end), such as
  `MATCH (h {node_id: 'hub'})-[*1..2]->(x) RETURN x.node_id`, answers one row per path, as openCypher says it should.
  IVG builds each start node's paths as one JSON string (`CY_VLP_PATHS`) and IRIS refuses a string longer than
  3,641,144 characters. Past that the read answers no rows and an `IVGResult.error` ending
  `ObjectScript error: <MAXSTRING>zCYVLPPATHS+1^Graph.KG.funcCYVLPPATHS.1`; `raise_on_error=True` raises it as
  `RuntimeError`. IRIS can name the overflow `<STRINGSTACK>` instead: an outside run on IRIS 2026.1 met it at five hops
  and 5,273 trails, which is 3.64 million characters at the 690 or so each took, and 2026.3 reports it at 125,000
  leaves (`count(r)`; 100,000 gave `<MAXSTRING>`). How many paths fit depends on what the query
  reads of each (4.7.2 asks for only that): a query that reads nothing of the relationships (`RETURN x.node_id`,
  `count(*)`, `count(x)`, even with `r` bound) takes about 26 characters a path; one that reads `r` (`count(r)`,
  `RETURN r`, a test such as `all(x IN r WHERE x.state <> 'stale')`) about 330 at five hops with two properties
  on each relationship; one that also compares two hops' trails for a shared edge (two variable-length hops in one
  pattern), about 560; a named path `p` reads the node IDs and the types. Longer node IDs and more relationship
  properties raise those figures. Measured (4.7.2, 12-character node IDs, no relationship properties, a star): 125,000
  leaves answer a read of the nodes, 30,000 answer `count(r)` and `RETURN r`, and 100,000 do not answer those two. On
  4.6.0 to 4.7.1 every read took about 700 characters at five hops and 150 on the star, and 23,798 leaves was the most
  that answered (23,799 failed).
- **Versions:** 4.6.0 (4.5.x answered such a read with fewer rows than it has paths, some of them wrong). 4.7.2 raises
  the number of paths that fit, about 27 times for a read of the nodes and 2 times for a read of `r`; it does not
  remove the limit.
- **Workaround:** ask for the nodes rather than the paths. `RETURN DISTINCT x.node_id` and `count(DISTINCT x)` take
  another route, which holds no path, and answer on any hub; sort or cut the `DISTINCT` rows in Python. A test on the
  relationships (`all(x IN r WHERE ...)`) cannot take that route: five hops of 5,000 trails answer, six hops of
  20,000 do not. Where the test is on a status, store the status in the type (`extends` and `extends_stale`) and
  write the hop with the types it may take and `DISTINCT` on the far end (`-[:extends|calls*1..6]->`), which does:
  0.05 s through six hops on the outside run's graph.
- **Check:** `"<MAXSTRING>" in result.error or "<STRINGSTACK>" in result.error`.

On a hub with 30,000 leaves, listing the nodes of the paths answers (4.7.1 raised the error above) and so do the two
alternatives.

```python
engine.bulk_create_edges(
    [{"source_id": "ki071hub", "predicate": "R", "target_id": f"ki071l{i:05d}"} for i in range(30000)]
)
r = engine.execute_cypher("MATCH (h {node_id: 'ki071hub'})-[*1..2]->(x) RETURN x.node_id")
(len(r.rows), r.error)
# → (30000, None)
```

The nodes reached, each once:

```python
rows = engine.execute_cypher("MATCH (h {node_id: 'ki071hub'})-[*1..2]->(x) RETURN DISTINCT x.node_id").rows
(len(rows), sorted(rows)[0])
# → (30000, ['ki071l00000'])
```

How many:

```python
engine.execute_cypher("MATCH (h {node_id: 'ki071hub'})-[*1..2]->(x) RETURN count(DISTINCT x) AS n").rows
# → [[30000]]
```

### A variable-length property map whose value is an expression raises

- **Symptom:** a variable-length relationship property map raises `ValueError` ("takes literals and parameters
  only") where a value is an expression: `MATCH (a:L {name: 'cat'})-[r:R*1..2 {k: a.kind}]->(b) RETURN b.name`. It
  also raises where more than 20,000 paths hold a map SQL cannot check (a float in a list, or a map). Literals and
  parameters answer, under `OPTIONAL MATCH` too.
- **Cause:** the engine checks such a map on each path before the query's SQL reads the paths, so it needs the
  map's values before the rows are read.
- **Versions:** 4.6.0 raises. 4.5.x and earlier 4.6.0 builds compared the values as text and answered for the far
  end's columns only.
- **Workaround:** write the map as a `WHERE` on the hop: `-[r:R*1..2]-> ... WHERE all(x IN r WHERE x.k = a.kind)`.
- **Check:** the query raises `ValueError`; it never answers part of the rows.

### On IRIS 2026.3 a list of many whole nodes unwound by position can fail at Prepare

- **Symptom:** a read that puts many whole nodes, relationships or paths in one list and unwinds its positions twice
  answers no rows and an `IVGResult.error` ending
  `ERROR #5002: ObjectScript error: <LIST>LoadTableFunction+10^%qTable` (SQLCODE -400 at Prepare). It never answers
  wrong rows. The shape is TCK Comparison2 [3]'s:
  `MATCH p = (n)-[r]->() WITH [n, r, p, ...] AS types UNWIND range(0, size(types) - 1) AS i`
  `UNWIND range(0, size(types) - 1) AS j WITH types[i] AS lhs, types[j] AS rhs ...`. Measured on IRIS 2026.3 with
  every cached query purged: lists of 10 elements (the TCK's) and 20 answer with one graph and with two; 40 failed
  for `<=` and `>=` from a labelled start with one graph, and lists of 16 paths or 32 nodes failed in other forms.
  The limit is not a fixed size: IRIS's plan for the statement decides.
- **Cause:** each whole node in the list is its JSON text, read with subqueries, and the stages after it read the
  list. Past a point IRIS 2026.3 fails to load the statement's table functions. 4.6.0 names the list once in each
  `UNWIND` bound and computes each bound as a column of the stage, which moved the limit from about 10 elements to
  past 20.
- **Versions:** 4.6.0 on IRIS 2026.3. 2026.1 was not measured.
- **Workaround:** unwind the list itself rather than its positions, `UNWIND types AS lhs UNWIND types AS rhs`, which
  answers the 40-element form (it also pairs each element with itself); or list the values you compare instead of the
  whole nodes.
- **Check:** `"LoadTableFunction" in result.error`.

<a id="an-unwind-of-a-list-built-while-the-query-runs-can-read-a-nested-list-or-a-boolean-as-a-string"></a>

### An UNWIND of a parameter list after another clause can read a string that spells a list as the list

- **Symptom:** over a parameter list that holds a list or map beside a scalar, an `UNWIND` variable reads a string
  that is the same text as another element as that element, and a boolean as `'1'`, where the `UNWIND` follows
  another clause, or a `WITH` after it leads to a `CREATE`, `MERGE` or `DELETE`: with `$p = ['[2]', [2], true, '1']`,
  `MATCH (n:X) UNWIND $p AS e RETURN e` answers `[2], [2], '1', '1'` (openCypher: `'[2]', [2], true, '1'`), and
  `UNWIND $p AS e WITH e MATCH (n:X) WHERE n.id = e DETACH DELETE n` with `$p = ['x', [1], true]` deletes the node
  whose `id` is `'1'` too (measured 2026-11-10, both routes). Since
  4.7.0 the rest answer each element as itself: a read that opens with the `UNWIND`; a write in the `UNWIND`'s own
  clauses, which runs row by row from the list (`UNWIND $p AS e MATCH (n:X {id: 'x'}) SET n.f = e`); a `SET` or
  `REMOVE` after a `WITH` (`UNWIND $p AS e WITH e WHERE e = true MATCH (n:X) SET n.f = e` writes `true`; 4.6.5 wrote
  the string `'1'`, and its filter matched the string `'1'` too); and a parameter list of one kind, or of scalars and
  booleans only.
- **Also:**
  - an element compared with a stored property reads as its text:
    `UNWIND $p AS e MATCH (n:X) WHERE n.id = e RETURN n.id` with `$p = ['x', [1], true]` matches a node whose `id` is
    `'1'` for `true`;
  - a property of a map in a parameter list reads a list as its text and a boolean as `1`: `UNWIND $p AS m RETURN m.v`
    with `$p = [{v: [2]}, {v: true}]` answers `'[2]', 1`;
  - an ordering comparison (`<`, `<=`, `>`, `>=`) of an element of a list built while the query runs with a date,
    time or duration reads the element as text, because such a list holds a temporal value as its ISO text: over
    `collect()` of `[date('2020-01-01'), 'b']`, `x < 'c'` answers true for the date (openCypher: null). Against a
    number, a string or a boolean, an element of another kind answers null, as openCypher does (4.7.0).
- **Cause:** IRIS's `JSON_TABLE` reads each element into one text column: a nested list as its JSON text and a
  boolean as `'1'` or `'0'`, the same text as the string `'[1]'` or `'1'`. A list literal that holds a list or map
  beside a value of another kind (a literal of lists only, or of maps only, is read by `JSON_TABLE` alone), a list
  built at run time and (since 4.7.0) a read opening with `UNWIND $p` go through `CY_LIST_KINDS`, which puts each
  element's kind and JSON text beside it (the read is `WITH $p AS __l0 UNWIND __l0 AS e`). A `?` inside `JSON_TABLE(fn(...))` fails the
  statement on IRIS, so the parameter is held in a `WITH` first. IVG does not do that before a `CREATE`, `MERGE` or
  `DELETE` that follows a `WITH`: there the `WITH` form fails (SQLCODE -23, `Label is not listed among the applicable
tables`), as such a write fails anyway (the entry below).
- **Versions:** 4.6.0 and earlier for every such list; 4.7.0 for the cases above.
- **Workaround:** for a read, open the query with the `UNWIND` (`UNWIND $p AS e MATCH (n:X) RETURN e`), or bind the
  parameter in a `WITH` first: `WITH $p AS l UNWIND l AS e RETURN e` answers `'[2]', [2], true, '1'` (measured
  2026-11-10, both routes). For a write, write in the `UNWIND`'s own clauses (`UNWIND $p AS e MATCH ... SET ...`),
  or keep a list of one kind per parameter.
- **Check:** the answer holds a list where you passed a string, or `'1'` where you passed `true`.

### An `UNWIND` element `true` passed through `WITH` still matches a stored `'1'`

- **Symptom:** `UNWIND [true] AS e WITH e MATCH (n) WHERE n.f = e DETACH DELETE n` (and `{f: e}`, `{id: e}`, `SET`,
  `REMOVE`, and the read `UNWIND [true] AS e MATCH (n) WHERE n.f = e RETURN n`) also finds a node whose `f` is the
  string `'1'`. The literal `WHERE n.f = true`, and the write with no `WITH`, find only a stored `true` (FR-008).
- **Cause:** these forms compare the element through the 4.8.0 path, which reads `true` as `1`; the write with no
  `WITH` takes the typed comparison.
- **Versions:** 4.8.0 and 4.9.0.
- **Workaround:** for a write, put no `WITH` between the `UNWIND` and the `MATCH`; for a read, pass booleans and
  strings in separate lists.
- **Check:** the element is a boolean and the query has `WITH e` (or reads with `RETURN`).

### A `CREATE` or `MERGE` after `UNWIND $p AS e WITH e` fails with SQLCODE -119

- **Symptom:** `UNWIND $p AS e WITH e CREATE (:X {v: e})`, and `MERGE` in the same place, raise `GraphWriteError`
  (`execute_cypher failed (SQLCODE -119), nothing written`) for any list of two or more elements, `[1, 2]` included,
  on both routes (4.6.5 and 4.7.0, measured 2026-11-10). Nothing is written.
- **Cause:** the statement makes one node id for the whole query, and its property insert selects one row per element
  of the `WITH`'s stage with that id: the second element's row repeats the first's key in `rdf_props`.
- **Versions:** all 4.x; on the 4.7.1 list.
- **Workaround:** write in the `UNWIND`'s own clauses, with no `WITH` between: `UNWIND $p AS e CREATE (:X {v: e})`
  writes one node per element; filter with a `WHERE` on a `MATCH`, or filter the list before passing it.
- **Check:** the error names SQLCODE -119 and the query has a `WITH` between the `UNWIND` and the `CREATE`.

### A `MERGE` action's `SET n += {k: [...]}` with a list literal fails

- **Symptom:** `MERGE (n:T {id: 'a'}) ON CREATE SET n += {k: [1, 2]}` (and `ON MATCH`) raises: a `TypeError`
  ("Object of type Literal is not JSON serializable") in 4.9.0, `<ARGUMENT ERROR>` in 4.8.0. Nothing is written.
- **Cause:** the map's list value reaches the statement as its parse tree, which the driver cannot bind.
- **Versions:** 4.8.0 and 4.9.0.
- **Workaround:** set the key on its own, `ON CREATE SET n.k = [1, 2]`, or pass the map as a parameter,
  `ON CREATE SET n += $m`.
- **Check:** the query has `+=` with a map literal holding a list literal inside `ON CREATE` or `ON MATCH`.

### A relationship `SET` from a key of a map a `WITH` carried writes null

- **Symptom:** `UNWIND $rows AS row MATCH (a {id: row.id})-[r:R]->(b) WITH r, row SET r.q = row.t` stores null in
  `r.q` (the key is removed), with no error. The same `SET` of a node (`WITH m, row SET m.q = row.t`) stores the key's
  value.
- **Cause:** a relationship's `SET` reads `row.t` as the stored property `t` of a node `row`, which `row` is not.
- **Versions:** 4.8.0 and 4.9.0.
- **Workaround:** set the relationship in the `UNWIND`'s own clauses, with no `WITH` between:
  `UNWIND $rows AS row MATCH (a {id: row.id})-[r:R]->(b) SET r.q = row.t`.
- **Check:** `RETURN r.q` answers null after the write.

### The first large `UNWIND $rows ... MERGE` statement of a run is slow

- **Symptom:** the first 1,000-row `UNWIND $rows AS r MERGE (n:L {id: r.id}) SET ...` statement a process runs takes
  68 to 184 s; the second and third statements of the same shape take 1.5 to 30 s. Measured on 4.6.5 and 4.7.0 alike.
  It looks like a one-off prepare of the large statement the translation generates.
- **Versions:** 4.6.5 and 4.7.0; planned for 4.7.1.
- **Workaround:** make the first batch of a run small (a few rows) so the statement is prepared on it, or expect the
  cost once per process; later batches of the same shape are faster.
- **Check:** time the first and the second statement of the same batch shape in one process.

### A query that reads many properties prepares slowly

- **Symptom:** the first run of a query that reads properties many times on the SQL route takes seconds to prepare.
  Six comparisons of `x.v` with `y.v` (`RETURN x.v < y.v AS a, x.v <= y.v AS b, ...`) join 18 tables and took 41 s
  to prepare on 2026.3 (x86); written with one join per variable and key, the same query is 8 tables and 6.6 s, with
  the same rows. On 2026.3.0AI (ARM64, the laptop container) the query took 2.10 s the first time and 0.003 s the
  second. Bound in a `WITH` first, it took 0.21 s, and both answered `[[True, True, False, False, False, True]]`
  for `v` of 1 and 2.
- **Cause:** the SQL route joins `rdf_props` once for each use of a property, not once per variable and key, and IRIS
  prepares the plan over all of those joins.
- **Versions:** 4.6.0 and later, 4.7.0 included.
- **Workaround:** bind each property once in a `WITH`, then compare the bound values:
  `MATCH (x), (y) WITH x.v AS xv, y.v AS yv RETURN xv < yv AS a, xv <= yv AS b, ...`. IRIS caches the prepared
  plan, so only the first run of a query text pays the price; a query you run often pays it once.
- **Check:** the first run of the query is much slower than the second.

### A MATCH with many property equalities can take minutes to prepare

- **Symptom:** the first run of `MATCH (n:X) WHERE n.prop0 = 0 AND n.prop1 = 1 AND ... RETURN n` does not return
  for minutes once it has five or more equalities. Measured on 2026.3 enterprise (x86), namespace IVG470RR with 732
  `rdf_props` rows, running the translated SQL: 4.7.0 took 21.9 s at k = 4 equalities, and k = 5 did not finish in
  60 s; 4.6.5's translation took 5.9 s at k = 3 and 23.2 s at k = 4, and k = 5 did not finish in 60 s. At k = 10 a
  run was stopped after 13 minutes. The map pattern `MATCH (n:X {prop0: 0, ..., prop5: 5})` and the same six
  equalities did not finish in 60 s at k = 6 on either route. The cost is the first run's: once IRIS has a plan, the
  query answers in milliseconds. The number of graphs in the namespace decides how bad it is: on 2026.3.0AI (ARM64,
  770 `rdf_props` rows), a namespace holding one graph took 1.0 s at k = 5 and 21 s at k = 10, and one holding two
  graphs took 23 s at k = 4, and k = 5 did not finish in 60 s. A later `TUNE TABLE` (setup runs one) marks the cached plan stale, and IRIS's
  background regeneration plans it again while holding the cached query's lock, so other statements on that query
  wait.
- **Cause:** the SQL route joins `rdf_props` once per equality and adds an `EXISTS` on `rdf_props` for each, so k
  equalities give IRIS 2k `rdf_props` references (each also matched on `graph_id`), and its search over their join
  order at Prepare grows exponentially. A Prepare the client gives up on keeps running on the server.
- **Versions:** 4.6.5 and 4.7.0; planned for 4.7.1.
- **Workaround:** keep one equality in the `MATCH` and compare the rest on the properties map:
  `MATCH (n:X) WHERE n.prop0 = 0 WITH n, properties(n) AS p WHERE p.prop1 = 1 AND ... RETURN n`. With a node
  matching all of them and one differing in the last, k = 6 answered the matching node in 0.39 s on the SQL route
  and 0.02 s natively, and k = 10 in 0.32 s and 0.02 s. Splitting the equalities over `WITH n WHERE` steps of three
  is not enough: k = 6 took 44 to 50 s the first time and k = 7 took 78 s.
- **Check:** time the first run of the query in a new process; minutes, against milliseconds for the second run,
  is this issue.

### Reads on a typed namespace are slower than in 4.8.0

- **Symptom:** over the same data on the enterprise test container, 4.9.0 with typed storage on ran a grouping
  (`RETURN n.p, count(*)`) about 11–12% slower than 4.8.0, an `ORDER BY ... LIMIT` about 8% slower, and a relationship
  `RETURN r.p` about 4% slower. A relationship `RETURN r.p` over 100,000 edges whose property is a string with no type
  marker that begins with a digit and spells no date or time (`'007'`, `'2019-12-31x'`) runs about 20% slower than
  over 4.9.0's other values.
- **Cause:** each typed read checks every row's type marker, so a query that reads, sorts or groups many values pays
  that check once per row. A relationship string with no type marker that begins with a digit is also checked for a
  date or time it may spell.
- **Versions:** 4.9.0.
- **Workaround:** none; the answers are correct. The next release works on the per-row cost.
- **Check:** time the query on 4.8.0 and on 4.9.0 over the same data.

### The first call of a query with undirected hops compiles slowly

- **Symptom:** a query with up to three anchored undirected hops (`(a {name: $n})-[:L]-(b)-[:L]-(c)`) is rewritten into
  up to 8 `UNION ALL` branches; its first call compiles all of them, which takes seconds for large query shapes. Later
  calls of the same shape are fast.
- **Versions:** 4.3.0 and later (by design).
- **Workaround:** run each such query shape once at startup if first-call latency matters.
- **Check:** time the first and the second call of the shape.

### The first run of a long typed chain compiles for seconds in IRIS

- **Symptom:** a fixed chain of typed hops, each with a label (`MATCH (d:Doc)-[:PART_OF|CITES]->(s:Spec)<-[:PART_OF]-(d0:Doc)
-[:CITES]->(r:Req)-[:INTENT]-(m:Member)-[:MEMBER_OF]->(c:Class) RETURN DISTINCT d.node_id`), takes seconds the first
  time and a fraction of a second after. Measured on a 17,000-node, 55,000-edge typed graph (IRIS
  2026.3.0AI.113.0 Enterprise, one new query text in a new process each time): the first run of three
  hops 0.8 s, four hops 2.4 s, five hops 3.2 s, six hops 4.0 s; the runs after, 0.09, 0.20, 0.18 and 0.18 s. An
  outside run on a graph of the same size measured 4.3 s and 7.6 s for five and six hops, and 0.016 to 0.05 s after.
  The same five-hop chain with its first node named by a parameter and one undirected hop (the `UNION ALL` split
  above) took 8.3 s the first time.
- **Cause:** IRIS compiling the statement. The time is in `cursor.execute()` (3.09 s of the 3.24 s for five hops;
  `fetchall()` took 0.15 s), not in the translation (0.007 s) and not in anything IVG caches. Each hop adds an edge
  table, a node table and a label table to the JOIN, and the optimizer searches their order. IRIS keeps the compiled
  statement for the instance, so a second connection, a second process and a second engine run the same text at once
  (0.18 s), and a different value for the same parameter or literal is the same statement (0.006 s). A new query shape
  compiles again, and so does the first run after IRIS purges its cached queries (not measured here).
- **Versions:** all 4.x (not an IVG regression).
- **Workaround:** run each chain shape once at startup, with the query as it will be written. A statement given the join order with `FROM %INORDER` compiled
  in 0.37 s (five hops) and 0.42 s (six hops) and ran in 0.105 s on this graph, against 3.0 s and 0.18 s; IVG does not
  add it, because it fixes the order the translator wrote, which is not the cheapest on every graph.
- **Check:** time `cursor.execute()` apart from `fetchall()` on the first and the second run of the SQL
  (`result.sql`): the first run's time is all in `execute()`.

### Named graphs are not accelerated by Arno

- **Symptom:** Arno-accelerated BFS and personalized PageRank read the `^NKG` index, which has no graph dimension. Walks
  in a named graph, including a FHIR graph, always run in ObjectScript or Python. The answers are correct, but slower
  on large graphs.
- **Versions:** all 4.x.
- **Workaround:** none; expect the default graph to be the fast one.
- **Check:** `engine.status()` reports whether Arno is loaded; time the same walk in the default graph.

### `CALL ivg.vector.search ... YIELD node` answers the node's ID, or its three columns

- **Symptom:** `CALL ivg.vector.search('Doc', 'emb', $vec, 5) YIELD node, score`, with a list vector (a literal or a
  parameter) and nothing after the `YIELD` but a `RETURN` of the yielded names, answers `node` as one column holding
  the node ID (`[['doc1', 0.98], ...]`; over Bolt a string, not a Node). The same call with a text query or a seed
  node ID, or with anything else after the `YIELD` (an `ORDER BY`, a `WHERE`, a `MATCH`), answers the node as
  `RETURN n` does, three columns `node_id`, `node_labels`, `node_props`, as USER_GUIDE §3 says of a node a `CALL`
  yields.
- **Cause:** two routes answer the call. The engine's handler sends the vector to each graph's own vector route and
  answers the IDs it finds; the translated SQL reads the node's labels and properties too.
- **Versions:** all 4.x, 4.7.0 included.
- **Workaround:** read the node from the ID (`engine.get_node(node_id)`), or add an `ORDER BY score DESC` after the
  `YIELD` for the three columns: `CALL ivg.vector.search('Doc', 'emb', $vec, 5) YIELD node, score RETURN node, score
ORDER BY score DESC`.
- **Check:** the number of columns the call answers for `node`: one (the ID) or three.

### The SQL vector procedures read only the default graph's vectors

- **Symptom:** `CALL`/`SELECT ... FROM Graph_KG.kg_KNN_VEC(...)` or `kg_RRF_FUSE(...)` with a named graph whose
  vectors were written through the API raises an error (`SQLCODE -149`). The error names the graph's route table and
  says to use `engine.kg_KNN_VEC`, `engine.kg_RRF_FUSE` or `CALL ivg.retrieve`. Both procedures read
  `kg_NodeEmbeddings`, and a named graph's vectors are in its own route (`kg_emb_<hash>`). Before 4.6.0 they answered
  no rows for that graph, or failed with `SQLCODE -257` on the route's width.
- **Versions:** all 4.x; the error is new in 4.6.0.
- **Workaround:** search a named graph through the engine (`engine.kg_KNN_VEC(..., graph=g)`,
  `engine.kg_RRF_FUSE(..., graph=g)`), through Cypher (`USE GRAPH 'g' CALL ivg.retrieve(...)`), or through the
  `/vectorSearch` and `/hybridSearch` routes, which read the route. The default graph is read by the procedures as
  before.
- **Check:** `engine.resolve_route(graph=g, model_key=None).table_name` names the table the graph's vectors are in.

### The RDF extra needs rdflib 7

- **Symptom:** IVG's SPARQL and SHACL export builds rdflib `ConjunctiveGraph`, which rdflib 8 removes, so the `[rdf]`
  extra pins `rdflib<8`. Another package that needs rdflib 8 conflicts with it.
- **Versions:** all 4.x.
- **Workaround:** keep rdflib 7 in the environment that runs IVG's RDF features.
- **Check:** `pip show rdflib`.

### Inside IRIS, a `SELECT` of a raw VECTOR column raises

- **Symptom:** with embedded Python (`EmbeddedConnection`), fetching the rows of a `SELECT` that returns a VECTOR
  column raises `RuntimeError: <OBJECT DISPATCH>next+9^%SYS.Python.SQLResultSet.1 *Invalid argument type`. IRIS
  raises it while reading the row.
- **Versions:** all 4.x, seen on IRIS 2026.3. Before 4.6.0 IVG's embedded cursor dropped the error and answered an
  empty list.
- **Workaround:** select `VECTOR_COSINE(...)` or a `CAST` of the column instead of the raw vector.
- **Check:** `<OBJECT DISPATCH>` in the error.

### The `^NKG` algorithm procedures raise once a named graph has edges

- **Symptom:** `CALL ivg.betweenness`, `ivg.closeness`, `ivg.eigenvector`, `ivg.leiden`, `ivg.triangleCount`,
  `ivg.scc` and `ivg.kcore` raise `ValueError` without `USE GRAPH` on a namespace where a named graph has an edge. A
  query without `USE GRAPH` answers the union of each graph's own answer, and these cannot answer per graph: they read
  `^NKG`, which has no graph key, and once a named graph has an edge it holds those edges merged with the default
  graph's (a node ID used in two graphs is one node with both graphs' edges). The message names the Python method that
  answers the default graph: `betweenness_centrality`, `closeness_centrality`, `eigenvector_centrality`,
  `leiden_communities`, `triangle_count`, `strongly_connected_components` or `k_core`. On such a namespace those
  methods read the default graph's own edges, through Arno when it is loaded (the community methods) or a walk from
  Python, which on a large graph is much slower than reading `^NKG`. `gds.pageRank.stream`, `gds.betweenness.stream`
  and `gds.shortestPath.dijkstra.stream`, which read the default graph alone, raise there too.
- **Versions:** 4.6.0. Before, the procedures, and `betweenness_centrality`, `closeness_centrality` and
  `leiden_communities`, answered every graph merged, while the other four methods answered the default graph, so a
  method and its Cypher form disagreed; the `gds.*` procedures answered the default graph as if it were every graph.
  Under `USE GRAPH` the `^NKG` procedures raise `ValueError` too.
- **Workaround:** call the Python method for the default graph's answer, or the `gds.*` procedure under
  `USE GRAPH ''`. For a named graph's answer, keep that graph in a namespace of its own (the namespace is IVG's
  isolation unit), or read its edges with `USE GRAPH` and run the algorithm on them yourself. `ivg.degreeCentrality`
  and `ivg.ppr` answer per graph: the `USE GRAPH` graph, or without it a row per graph and node.
- **Check:** `engine.list_graphs()` lists the named graphs that hold edges; while it is empty the procedures answer.

With a 3-cycle in the default graph and another in graph `ki184`, the procedure raises and names the method, and the
method finds the default graph's cycle.

```python
for graph, ids in ((None, "abc"), ("ki184", "xyz")):
    for i in ids:
        engine.create_node(f"ki184{i}", graph=graph)
    for s, o in zip(ids, ids[1:] + ids[:1]):
        engine.create_edge(f"ki184{s}", "R", f"ki184{o}", graph=graph)
engine.sync()
try:
    engine.execute_cypher("CALL ivg.scc() YIELD node RETURN node.node_id AS id")
except ValueError as e:
    message = str(e)
"engine.strongly_connected_components()" in message
# → True
sorted(d["id"] for d in engine.strongly_connected_components() if d["id"].startswith("ki184"))
# → ['ki184a', 'ki184b', 'ki184c']
```

One named graph's edges, to run an algorithm on yourself:

```python
engine.execute_cypher(
    "USE GRAPH 'ki184' MATCH (a)-[r]->(b) RETURN a.node_id AS s, b.node_id AS o ORDER BY s"
)["rows"]
# → [['ki184x', 'ki184y'], ['ki184y', 'ki184z'], ['ki184z', 'ki184x']]
```

## For IRIS operators

### After an interrupted setup the engine accepts the namespace, and its edge writes fail

- **Symptom:** an `initialize_schema()` stopped part way (the process killed, the connection lost) leaves a namespace
  with some of IVG's tables, routines and classes and no IVG Schema record. Where it got far enough to create 4.6.0's
  SQL objects in the schema, the next engine is not refused: `status().schema` is `None` and its `errors` say
  "setup has not finished here ... Run initialize_schema() again". Where `Graph.KG.EdgeScan` is not yet compiled,
  `create_edge`, `set_edge_weight`, `delete_edge`, `bulk_ingest_edges` and `materialize_inference` raise
  `GraphWriteError` ("its ^KG adjacency write (Graph.KG.EdgeScan.WriteAdjacency) failed; the rows are rolled back,
  nothing written (IVG's classes are not compiled here: if setup did not finish, run initialize_schema() again)").
  Through 4.6.2 `create_edge` wrote the row, logged `create_edge ^KG write failed (BuildKG can recover)` at WARNING and
  answered `True`, so reads that use the adjacency index missed the edge. Where setup stopped earlier the first call
  raises `IVGSchemaError` ("setup has not finished here"), as the
  [errors](ADMIN_GUIDE.md#one-ivg-schema-per-namespace) describe. Seen by the expert walkthrough (Community 2026.1):
  16 of 18 tables left, accepted; 10 of 18, refused.
- **Cause:** the engine's first-call check refuses a namespace that lacks 4.6.0's SQL objects, and these were already
  there.
- **Versions:** 4.6.0 and later. Since 4.6.3 a write that cannot keep `^KG` raises and leaves no row; 4.6.0 to 4.6.2
  answered `True`.
- **Workaround:** run `initialize_schema()` again to the end before writing (it finishes the namespace and rebuilds
  `^KG` from the rows, so edges a 4.6.2 or earlier engine wrote meanwhile are indexed), and check `status().schema` is
  set and its `errors` empty before an application writes.
- **Check:** `engine.status().schema` is `None`, or a write raises `GraphWriteError` naming `Graph.KG.EdgeScan`.

### Upgrading a 2.x install quarantines a named-graph edge whose endpoints are only in the default graph

- **Symptom:** after `initialize_schema()` and `upgrade_to_4_0_0()` on a 2.x install, an edge a 2.x release wrote in a
  named graph between nodes it held only in the default graph is not in `rdf_edges`; it is in
  `Graph_KG.rdf_edges__ivg400unplaced`. The same data upgraded from 3.2.0 places the edge in its graph and gives its
  endpoints a node row there. Nothing is lost: the row is kept, not deleted.
- **Cause:** a 2.x install's edges are restored into the rebuilt `rdf_edges` during `initialize_schema()`, before the
  4.0.0 migration can register the endpoints in the edge's graph, so the rebuilt table's composite keys refuse the edge.
- **Versions:** 4.0.0 and later, upgrading from 2.x.
- **Workaround:** after the upgrade, give each endpoint a node row in the edge's graph and put the edge back:
  `INSERT INTO Graph_KG.nodes (node_id, graph_id) SELECT u.s, u.graph_id FROM Graph_KG.rdf_edges__ivg400unplaced u
WHERE NOT EXISTS (SELECT 1 FROM Graph_KG.nodes n WHERE n.node_id = u.s AND n.graph_id = u.graph_id)`, the same for
  `u.o_id`, then `INSERT INTO Graph_KG.rdf_edges (s, p, o_id, qualifiers, graph_id) SELECT s, p, o_id, qualifiers,
graph_id FROM Graph_KG.rdf_edges__ivg400unplaced`, and drop the table (migration/v4.0.0.md, "Your 3.2.0 edges").
- **Check:** `SELECT graph_id, s, p, o_id FROM Graph_KG.rdf_edges__ivg400unplaced` lists the quarantined rows.

### Snapshots made through the REST API land in the temporary directory

- **Symptom:** `POST /admin/snapshot` writes `ivg_snapshot_<time>.snapshot` to `IVG_SNAPSHOT_DIR`, and with the
  variable unset to the system temporary directory (`tempfile.gettempdir()`, `/tmp` on Linux), where a reboot can
  delete it.
- **Versions:** every release with the REST API, 4.x included.
- **Workaround:** set `IVG_SNAPSHOT_DIR` to a durable directory for the API process.
- **Check:** the `path` in the response.

### On IRIS 2026.3, grouping over an `UNWIND` of a long list reads the list once per element

- **Symptom:** a read that groups over an `UNWIND` of a list a `WITH` holds, such as
  `MATCH (n:Gene) WITH n.family AS f, collect(n) AS ns UNWIND ns AS x RETURN f, count(x)` (also `DISTINCT`, an
  aggregate after the `UNWIND`, or a later aggregating `WITH`), is slower than the same read without the grouping
  once the list's JSON text passes 511 characters (a few nodes, or about 150 small integers). The answer is right, but
  for an empty-string element: read by position, a `''` element reads as null. IRIS
  2026.3 fails the plain statement with `SQLCODE -400 <SUBSCRIPT>` in a `^||%t` temporary keyed by the list's text;
  IVG then runs it once more reading the list by position, which reads the list once for each element, so the cost
  grows with the square of its length (about 0.75 s for two lists of 1,000 nodes). The first time a statement shape
  takes this route the engine logs at INFO "reading it by position instead". A write that groups this way is not
  retried and still raises the `<SUBSCRIPT>` error.
- **Versions:** 4.6.0, on IRIS 2026.3 (`irishealth:2026.3.0AI.113.0`); before 4.6.0 the read failed. IRIS 2026.1
  does not fail the plain statement, so there the read is never retried.
- **Workaround:** aggregate before collecting where the question allows it (`MATCH (n:Gene) RETURN n.family AS f,
count(n)`), or return the unwound rows and group them in Python.
- **Check:** the INFO line from `iris_vector_graph._engine.query`.

### A graph grown one edge at a time inserts its edges about 15 times slower until its tables are tuned

- **Symptom:** `create_edge`, Cypher `CREATE` of a relationship and `bulk_create_edges` get slower as the graph grows, to
  about 6 ms an edge at 20,000 edges, against 0.4 ms. Setup tunes the tables while they are empty (it must: a table
  IRIS first tunes itself at about one row plans its point lookups as scans of the whole table, which only a
  `TUNE TABLE` at size undoes). With those statistics, each edge insert's existence check is planned as an
  intersection of three indexes: `EXPLAIN SELECT 1 FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND
COALESCE(graph_id, '') = ?` shows cost 607 and `idx_edges_graph_oid INTERSECT idx_edges_p_oid INTERSECT
idx_edges_s_p`, where tuned statistics give cost 200 and `Read index map Graph_KG.rdf_edges.u_spo_graph_ekey`. The
  bulk loaders tune the tables after a load (`bulk_load_session`), and since 4.8.0 a ledger commit and
  `bulk_create_nodes` tune each table they grow past 10,000 rows, and each tenfold after (ADMIN_GUIDE section 9,
  Table statistics); the writers named above never do. The answers are correct.
- **Versions:** 4.0.0 and later (setup tunes since spec 230), on any IVG Schema.
- **Workaround:** once a graph has grown by row-at-a-time writes, run `TUNE TABLE <schema>.rdf_edges` and
  `TUNE TABLE <schema>.nodes` (and again after it has grown by an order of magnitude), or load it with the bulk
  loaders.
- **Check:** time 100 `create_edge` calls, or run the `EXPLAIN` above and look for `INTERSECT`.

### A temporal purge costs about 40 µs per purged edge

- **Symptom:** a purge takes about 35 to 45 µs per purged edge, against a design target of about 6 µs, because each
  temporal-only edge row is deleted with its index maintenance. The answer is correct.
- **Versions:** 4.3.0 and later.
- **Workaround:** size purge windows by that rate (about 25,000 edges a second).
- **Check:** time a purge and divide by `deleted` in its result.

### After a column of `rdf_props` is dropped, a `SET` that changes only a value's type is refused

- **Symptom:** after `ALTER TABLE Graph_KG.rdf_props DROP COLUMN ...` (any column, one you added included), a Cypher
  `SET` whose new value has the stored value's text and another type fails with `PropWriteLayout`
  (`MATCH (n) SET n.p = toInteger(n.p)` over the string `'30'`). Nothing is written. Every other read and write of
  the table answers as usual.
- **Cause:** a dropped column leaves an empty slot in the table's storage. The in-place write of a same-text value
  checks the storage against the five columns IVG creates, in order, and refuses any other layout.
- **Versions:** 4.8.0 and 4.9.0. Planned for the next release.
- **Workaround:** write the value through a parameter of another text first, then the one you want, or keep the
  table's columns as IVG creates them.
- **Check:** `SELECT LIST(Value) FROM %Dictionary.CompiledStorageDataValue WHERE parent %STARTSWITH 'Graph.KG.rdfprops||'`
  lists an empty entry.

### `percentileDisc` answers a float

- **Symptom:** `UNWIND [1, 2, 3, 4] AS x RETURN percentileDisc(x, 0.5)` answers `2.0`; the manuals answer a discrete
  percentile as one of the input values, so `2`.
- **Versions:** all.
- **Workaround:** `toInteger(percentileDisc(x, 0.5))` when the inputs are integers.
- **Check:** the query above, on either Cypher route.

### `toIntegerList`, `toFloatList`, `toBooleanList` and `toStringList` refuse a list read from a row

- **Symptom:** `MATCH (n) RETURN toIntegerList(collect(n.born))` raises `UnsupportedFunction: toIntegerList() is not
supported for a list read from a row`. A list written in the query, a parameter's list and a list of column values
  written in brackets (`toIntegerList([n.born, '7'])`) convert.
- **Cause:** the conversion is built from the elements of a list the translator can see, written in the query or bound as
  a parameter. A list that is a column of a row (a property, `collect(...)`) has no elements to see, so it is refused
  by name rather than answered wrongly.
- **Versions:** 4.8.0.
- **Workaround:** convert before collecting: `RETURN collect(toInteger(n.born))`.
- **Check:** the query above.

### `all`, `any`, `none` and `single` over a variable bound to `null` by `WITH` answer a boolean

- **Symptom:** `WITH null AS l RETURN all(x IN l WHERE x > 0)` answers `true`; the manuals answer `null`. The same
  predicates over a literal `null` answer `null`.
- **Cause:** the null is known only when the translator sees it written; through a `WITH` variable the list is an
  ordinary column.
- **Versions:** 4.8.0.
- **Workaround:** guard with `CASE WHEN l IS NULL THEN null ELSE all(x IN l WHERE x > 0) END`.
- **Check:** the query above.
