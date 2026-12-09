<!-- markdownlint-disable MD013 -->

# IVG User Guide

For Python developers building applications on IVG. Each section is a task, in the order you are likely to meet them.
Method signatures are in the [API Reference](API_REFERENCE.md); running the IRIS side (installation, privileges,
backup) is in the [Admin Guide](ADMIN_GUIDE.md); open problems are in [Known issues](KNOWN_ISSUES.md).

The examples run in order, in one Python session, and build one small graph. Each shows its answer on a `# →` line,
worked out from the graph drawn in section 2. Start in a namespace with no graph in it: in a namespace that already
holds one (the Quickstart's, say), `engine.erase_all()` empties it first, or the counts differ.

---

## 1. Connect

```python
import json

import iris
from iris_vector_graph.engine import IRISGraphEngine

conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn, embedding_dimension=768)
engine.initialize_schema()["schema"]
# → 'Graph_KG'
```

The engine works in the namespace its connection is in. `initialize_schema()` compiles IVG's ObjectScript classes into
that namespace and creates its tables, functions and procedures in the **IVG Schema**, `Graph_KG` unless you name
another with `schema_prefix=` (or `IVG_SCHEMA_PREFIX`;
[choosing a name](ADMIN_GUIDE.md#one-ivg-schema-per-namespace)). It is safe to run again; run it after each upgrade of
the package. `embedding_dimension` is the width of the vectors you will store (section 7). An engine built without
one sets up at the width the namespace's vector tables already have (768 on a namespace that has none), and checks
and changes no table's width (4.8.0). The width belongs to each graph: `initialize_schema(graph="g")` checks the
engine's width only against graph `g`'s own vector tables (4.9.0, section 7).
The [README](../README.md#where-ivg-lives-in-a-namespace) explains what goes where.

An engine refuses a namespace that 4.6.0's `initialize_schema()` has not set up: its first database call raises
`IVGSchemaError`, naming what to run. To upgrade a namespace from 4.5 or earlier, read
[Migrating to 4.6.0](migration/v4.6.0.md).

`IRISGraphEngine.from_connect(hostname, port, namespace, username, password, embedding_dimension=768)` opens the
connection for you. `engine.close()` closes it, and the second connection the engine opens for its Native API calls
(one more licence unit on Community); a connection you passed to the constructor stays open, as it is yours. As a
context manager the engine closes itself on leaving the block:

<!-- doc-test: skip reason="needs an IRIS instance at localhost:1972" -->

```python
with IRISGraphEngine.from_connect("localhost", 1972, "USER", "_SYSTEM", "SYS", embedding_dimension=768) as engine:
    engine.execute_cypher("MATCH (n) RETURN count(n)")
```

A closed engine raises `EngineClosedError` on every call and opens no connection again; `close()` may be called again.

**One namespace per tenant.** Each namespace has its own tables and its own `^KG`, so two tenants in two namespaces
cannot read each other's graph, whatever a query says. Create the namespaces in IRIS first (an operator's task), then
connect to each and set it up:

<!-- doc-test: skip reason="needs two more namespaces, ACME_HEALTH and METRO_HOSPITAL, created by an operator" -->

```python
acme = IRISGraphEngine(iris.connect("localhost", 1972, "ACME_HEALTH", "_SYSTEM", "SYS"), embedding_dimension=768)
metro = IRISGraphEngine(iris.connect("localhost", 1972, "METRO_HOSPITAL", "_SYSTEM", "SYS"), embedding_dimension=768)
acme.initialize_schema()
metro.initialize_schema()
```

Derive the namespace from the caller's verified identity (a token, a client certificate), never from a field in the
request.

**Inside IRIS.** Code that runs in IRIS (`irispython`, or a `[ Language = python ]` method) uses the process's own
connection:

<!-- doc-test: skip reason="runs only inside IRIS (irispython or a Language = python method)" -->

```python
from iris_vector_graph.embedded import EmbeddedConnection
from iris_vector_graph.engine import IRISGraphEngine

engine = IRISGraphEngine(EmbeddedConnection(), embedding_dimension=768)
engine.initialize_schema()
```

Outside IRIS, `EmbeddedConnection()` raises an error that names `iris.connect` instead. Inside IRIS, a SQL `NULL`
comes back as `''`, and a `DELETE` that matches no row raises `SQLError` with SQLCODE 100 from raw `iris.sql.exec`
(the engine's own methods handle it).

---

## 2. Load a graph

The examples use five people and one company:

```text
alice -KNOWS-> bob -KNOWS-> carol -KNOWS-> dave -KNOWS-> erin
alice -KNOWS-> carol
alice, bob and erin -WORKS_AT-> acme
```

```python
people = [
    {"id": "alice", "labels": ["Person"], "properties": {"name": "Alice", "bio": "Builds graph databases and vector search"}},
    {"id": "bob",   "labels": ["Person"], "properties": {"name": "Bob",   "bio": "Vector search at scale"}},
    {"id": "carol", "labels": ["Person"], "properties": {"name": "Carol", "bio": "Temporal analytics"}},
    {"id": "dave",  "labels": ["Person"], "properties": {"name": "Dave",  "bio": "Graph algorithms"}},
    {"id": "erin",  "labels": ["Person"], "properties": {"name": "Erin",  "bio": "Search relevance"}},
]
engine.bulk_create_nodes(people)
# → ['alice', 'bob', 'carol', 'dave', 'erin']
engine.create_node("acme", labels=["Company"], properties={"name": "Acme"})
# → True
engine.create_edge("alice", "KNOWS", "bob", qualifiers={"since": 2019})
# → True
engine.bulk_create_edges([
    {"source_id": "bob",   "predicate": "KNOWS",    "target_id": "carol"},
    {"source_id": "alice", "predicate": "KNOWS",    "target_id": "carol"},
    {"source_id": "carol", "predicate": "KNOWS",    "target_id": "dave"},
    {"source_id": "dave",  "predicate": "KNOWS",    "target_id": "erin"},
    {"source_id": "alice", "predicate": "WORKS_AT", "target_id": "acme"},
    {"source_id": "bob",   "predicate": "WORKS_AT", "target_id": "acme"},
    {"source_id": "erin",  "predicate": "WORKS_AT", "target_id": "acme"},
])
# → 7
engine.node_count(), engine.edge_count()
# → (6, 8)
```

A node has an ID you choose (`alice`), labels, and properties. An edge has a source, a type (the predicate) and a
target, and properties of its own (`qualifiers`). `create_node` returns `False` for a node that is already there, and
`create_edge` for an edge that is; a write IRIS refuses raises `GraphWriteError` and leaves nothing behind. Both write
the `^KG` adjacency global in the same transaction as the rows, so a query sees them at once.

Other sources (NDJSON files, RDF, OBO ontologies, networkx graphs, existing SQL tables, millions of edges) are in
[Data formats](setup/DATA_FORMATS.md).

---

## 3. Query with Cypher

`execute_cypher` runs an openCypher query and returns an `IVGResult`: `rows` (a list of lists) and `columns`.

Every function the Cypher accepts, with its signature, an example and its exact answer, is in [Cypher functions](CYPHER_FUNCTIONS.md).

```python
r = engine.execute_cypher("MATCH (p:Person) RETURN p.name AS name ORDER BY name")
r.columns
# → ['name']
r.rows
# → [['Alice'], ['Bob'], ['Carol'], ['Dave'], ['Erin']]
```

`node_id` is the ID you gave the node. In a pattern, `{id: 'x'}` names the node x too, as `CREATE ({id: 'x'})` makes
it, whether or not the node has an `id` property; `n.id` in an expression reads the property. Every node an IVG writer
creates has one: since 4.8.0 that includes an endpoint `create_edge`, `bulk_create_edges`, `store_edge` or
`bulk_ingest_edges` creates because the edge names it (an endpoint already there is left as it is). A temporal edge's
endpoints are the exception: they stay bare, so that a purge can retire them (section 8).

The ID is the node's identity, so writing a node whose ID exists adds to that node and does not make a second one. A
Cypher `CREATE (n:T {id: 'p1', name: 'Dup'})` on an existing `p1` (labelled `P`, with `name: 'Orig'`) answers without
error and merges into it: `p1` gains the label `T` and any property it lacked, and the new `name` is dropped, so
`n.name` still reads `'Orig'`. `bulk_create_nodes` does the same for an ID that exists (new labels and new properties
added, old values kept) and returns the ID like any other; `create_node` returns `False` and adds nothing, not even a
label; `store_node` replaces the node's properties. To overwrite a value, `SET` it.

Pass values as parameters (`$id`) rather than pasting them into the text:

```python
engine.execute_cypher(
    "MATCH (a:Person {node_id: $id})-[:KNOWS]->(b) RETURN b.name AS friend ORDER BY friend", {"id": "alice"}
).rows
# → [['Bob'], ['Carol']]
```

A column without `AS` is named after its expression:

```python
engine.execute_cypher("MATCH (a {node_id: 'alice'})-[:KNOWS]->(b) RETURN b.name ORDER BY b.name").columns
# → ['b.name']
```

Filters and aggregates:

```python
engine.execute_cypher("MATCH (p:Person) WHERE p.bio CONTAINS 'search' RETURN p.name AS name ORDER BY name").rows
# → [['Alice'], ['Bob']]
engine.execute_cypher("MATCH (p:Person)-[:WORKS_AT]->(c:Company) RETURN c.name AS company, count(p) AS staff").rows
# → [['Acme', 3]]
```

String comparison is case-sensitive: Erin's bio says `Search`, so `CONTAINS 'search'` leaves her out.

A whole node in `RETURN` comes back as three columns, `<name>_id`, `<name>_labels` and `<name>_props`: the labels as
JSON text, and the properties as JSON text of a list of `{"key", "value"}` objects, each itself JSON text. To read
the properties as one map, return `properties(n)`, which answers the map:

```python
r = engine.execute_cypher("MATCH (n {node_id: 'acme'}) RETURN n")
r.columns
# → ['n_id', 'n_labels', 'n_props']
node_id, labels, props = r.rows[0]
node_id, json.loads(labels), sorted((p["key"], p["value"]) for p in map(json.loads, json.loads(props)))
# → ('acme', ['Company'], [('id', 'acme'), ('name', 'Acme')])
engine.execute_cypher("MATCH (n {node_id: 'acme'}) RETURN properties(n) AS p").rows[0][0]
# → {'id': 'acme', 'name': 'Acme'}
```

A node yielded by a `CALL` (`YIELD node`) comes back the same way, except where `ivg.vector.search` with a list vector
answers the node's ID alone
([Known issues](KNOWN_ISSUES.md#call-ivgvectorsearch--yield-node-answers-the-nodes-id-or-its-three-columns)). The `id` property is there because `create_node`,
`bulk_create_nodes` and `store_node` store one equal to the node ID, so that `{id: 'acme'}` finds the node.

### Variable-length paths

`-[:KNOWS*1..2]->` matches paths of one or two `KNOWS` edges, and a query returns one row per path. From Alice there
are four: to Bob, to Carol, to Carol through Bob, and to Dave through Carol.

```python
engine.execute_cypher(
    "MATCH (a {node_id: 'alice'})-[:KNOWS*1..2]->(b) RETURN b.name AS name, count(*) AS paths ORDER BY name"
).rows
# → [['Bob', 1], ['Carol', 2], ['Dave', 1]]
engine.execute_cypher(
    "MATCH (a {node_id: 'alice'})-[:KNOWS*1..2]->(b) RETURN DISTINCT b.name AS name ORDER BY name"
).rows
# → [['Bob'], ['Carol'], ['Dave']]
```

A path uses each relationship at most once. Undirected, Erin reaches Dave in one hop and Carol in two; the walk does not
come back to Erin over the edge it left by:

```python
engine.execute_cypher("MATCH (e {node_id: 'erin'})-[:KNOWS*1..2]-(x) RETURN count(DISTINCT x) AS n").rows
# → [[2]]
```

Shortest paths are in [section 6](#6-graph-algorithms).

### Writes

`CREATE`, `MERGE`, `SET`, `DELETE` and `REMOVE` change the graph. `read_only=True` refuses any of them with
`PermissionError` before anything runs, wherever the write appears in the query:

```python
try:
    engine.execute_cypher("MATCH (n {node_id: 'alice'}) SET n.city = 'Boston'", read_only=True)
except PermissionError:
    refused = True
refused
# → True
```

### Writes inside your transaction

An IVG write never commits or rolls back a transaction you opened on its connection. With none open, each write
(`create_node`, `create_edge`, `store_node`, `delete_node`, the bulk loaders, a Cypher `CREATE` or `MERGE`) is a
transaction of its own and is committed when the call returns, as before 4.6.4. With one open, the write joins it:
your commit keeps your work and the write, your rollback removes both.

```python
cur = conn.cursor()
cur.execute("START TRANSACTION")
engine.create_node("zoe", labels=["Person"])
cur.execute("ROLLBACK")
engine.get_node("zoe") is None
# → True
```

Your rollback removes the rows the write made and its adjacency entries (`^KG("out")`, `^KG("in")`, `^KG("label")`
and `^NKG`). It leaves two counters, because IRIS does not undo a `$Increment`. `^KG("__version")` goes up, so a cached
store built from it (`^NKG`, a cached algorithm answer) is rebuilt once more than it had to be. A rolled-back
`create_edge` also leaves `^KG("gen", 0, "<source>") = 1` (the graph name in place of `0`; a rolled-back `create_node`
leaves only the `__version` bump). `gen` counts the writes to a source so that a stored degree count can tell it is
out of date. It is a counter, not a row: no query, listing or check of the adjacency index sees a node or an edge in it,
the next write to that source counts on from it, and `erase_graph` clears it. It is harmless.

Another connection sees what your open transaction has written, uncommitted: IRIS reads uncommitted by default, so a
second connection's `MATCH` or `SELECT` finds the node `create_node` wrote until you roll back (a count of its rows
there reads 1 before the `ROLLBACK` and 0 after). A ledger `commit` in your transaction is seen the same way: while
your transaction is open, a second connection reads the revision's `ledger_revisions` row, its node rows and the
moved head (`^IVG.Ledger("head")` 12 where it was 11), and after your `ROLLBACK` none of them (0 rows, head 11). They
appear and go together, so at no moment does a reader see a revision without its writes or the writes without it.

A transaction is open after SQL `START TRANSACTION`, and also when you turn the driver's autocommit off
(`conn.setAutoCommit(False)`); then `conn.commit()` and `conn.rollback()` end it. A write that fails inside your
transaction raises (`GraphWriteError`) and takes back only its own part: your earlier statements are still in the
open transaction, to commit or roll back. A Cypher query that writes in several steps (a `MERGE` per row) is one
transaction too.

The write runs in IRIS as a nested ObjectScript transaction level (`TSTART` under yours, then `TCOMMIT` or
`TROLLBACK 1`), through the IVG Schema's functions `Txn_Begin`, `Txn_End` and `Txn_Undo`. A namespace whose classes
predate 4.6.4 has none: run `initialize_schema()`. Until then a write inside your transaction raises `IVGSchemaError`
before writing anything, rather than commit your work.

`bulk_load_session` and `embed_nodes` join your transaction too (4.7.0; they used to commit it). Inside one,
`bulk_load_session` leaves the indexes in place instead of dropping and rebuilding them, tunes no tables, does not
retry on a dropped connection, and leaves the adjacency to `sync()` after your commit (`status().pending_sync` is True
until then). The first vector `embed_nodes` (or `store_embeddings`) stores for a named graph or a new `model_key` makes
that route's table, which cannot wait for your commit: inside your transaction that raises `CallerTransactionOpenError`
before anything is written, so store the first one outside it. `initialize_schema()` raises `CallerTransactionOpenError`
inside your transaction, before doing anything: setup commits as it goes and compiles classes. Both refusals apply
once your transaction holds a write (`$TLEVEL` above 0); with autocommit off and nothing written yet, setup and a new
route run as without a transaction, since there is nothing of yours to commit.

The ledger's `commit` joins your transaction too (4.7.0): your rollback leaves no revision and none of its writes (its
`post_commit_properties` included), your commit keeps them. It used to run on the engine's Native API connection,
outside your transaction, or refuse (`LedgerTransactionOpenError`) on yours. The ledger's head stays locked until your
transaction ends, so another connection's `commit` waits for it and then raises `LedgerLockTimeoutError` (the lock
timeout is 30 s; the refusal came 40 s after the call on the test container): keep a transaction that commits to the
ledger short. `enable()` and `redact()` are not part of it: they refuse (below).

These join your transaction as well (4.7.0; each called `conn.commit()`, which committed your work): `embed_edges`,
the SQL table mappings (`map_sql_table`, `map_sql_relationship`, `remove_table_mapping`,
`attach_embeddings_to_table`), `code_crosswalk_add`, `fhir_bridge_add`, `migrate_fhir_bridges_to_crosswalk`,
`register_namespace`, `import_rdf`, `reify_edge`, `delete_reification`, `set_embedding_identity`, `place_quarantined`,
`measure_route_recall` and `retract_inference`. Others refuse to run once your transaction holds a write (`$TLEVEL` above 0),
before doing anything, because what they do cannot wait for your commit: `restore_snapshot` (it erases, may create
tables and commits table by table), every `BulkLoader` method (`%NOINDEX %NOCHECK` loads committed per batch, index and
`^KG` rebuilds), `import_rdf` on a namespace without the adjacency index (it rebuilds `^KG` on another connection), the
first registration of a FHIR graph in a namespace (it creates the FHIR graph tables), and an Arno algorithm call that
must first create one of its SQL functions (DDL and a class compile), `remove_legacy_objects(dry_run=False)`, the
migrations (`upgrade_to_4_0_0` and the steps it runs), and `retract_inference` on a namespace without the adjacency
index. Each raises `CallerTransactionOpenError`;
the ledger's `enable()` and `redact()` raise `LedgerTransactionOpenError`. Upgrades are not part of your transaction. A
write that IVG sends over a Native API connection of its own (`^KG` on a namespace without the adjacency index) runs
in another IRIS process, outside your transaction. The temporal edge writes join it (4.7.2, §8), on `iris.connect` and
`iris.dbapi.connect` connections alike.

### Errors

A query that does not parse raises `CypherParseError`. One that parses but is not valid Cypher (an undefined
variable, two columns with one name, an aggregate where none is allowed) raises `SyntaxError`, its message starting
with the openCypher error's name. A read that fails in IRIS comes back with `result.error` set and no rows, unless you
pass `raise_on_error=True`, which raises `RuntimeError` instead. Check `result.error` (or pass `raise_on_error=True`)
wherever an empty answer would be taken for "nothing found". A write that IRIS or IVG refuses raises `GraphWriteError`,
a `RuntimeError`, whatever `raise_on_error` says, after rolling the statement back; `read_only=True` refuses any write
with `PermissionError` before it runs. `delete_node` and the algorithm methods are not covered by this: a privilege
refusal there raises the driver's `iris.dbapi.OperationalError` or a plain `RuntimeError`
([migration notes](migration/v4.6.0.md#breaking-changes)), so catch `(RuntimeError, iris.dbapi.Error)` around them.

```python
from iris_vector_graph.cypher.parser import CypherParseError

try:
    engine.execute_cypher("MATCH (n RETURN n")
except CypherParseError:
    parse_failed = True
parse_failed
# → True
```

A `DELETE` of a node that still has relationships is refused, and nothing is deleted (`DETACH DELETE` removes the
relationships with it):

```python
from iris_vector_graph import GraphWriteError

try:
    engine.execute_cypher("MATCH (a {node_id: 'alice'}) DELETE a")
except GraphWriteError as e:
    refused = str(e)
refused.split(".")[0]
# → 'ConstraintVerificationFailed: Cannot delete node with existing relationships'
engine.execute_cypher("MATCH (a {node_id: 'alice'}) RETURN count(a)").rows
# → [[1]]
```

### Syntax from openCypher 25 and GQL

4.8.0 reads these forms. Each is the plain construct it spells, so it answers what the plain form answers, on either
route. Where IVG cannot answer a form, the error names it (`UnsupportedFeature: ...`, `InvalidArgumentType: ...`)
and nothing runs.

- **`||`** joins two strings or two lists: `RETURN n.first || ' ' || n.last`, `RETURN n.tags || ['new']`. It binds like
  `+`. A number, a boolean or a map written beside it (`1 || 2`, `'a' || 1`) is `InvalidArgumentType`: write
  `toString(1)`. A stored number is not checked, because IVG reads what a property holds when the query runs, not when
  it is translated.
- **A trailing `;`** ends the statement. A second statement after it is `MultipleStatements`.
- **A `WHERE` inside a pattern** is the `WHERE` of its `MATCH`: `MATCH (a:Person WHERE a.born > 1990)-[r:KNOWS WHERE
r.since > 2010]->(b)`. It is taken in the patterns of `MATCH` and `OPTIONAL MATCH`, not in `CREATE`, `MERGE` or on a
  variable-length hop.
- **Label expressions**: `(n:A&B)`, `(n:A|B)`, `(n:!A)`, `(n:%)` (any label), parentheses (`(n:(A|B)&!C)`), the same
  after `WHERE n:` and on a relationship type (`-[r:KNOWS|LIKES]->`, `-[r:!KNOWS]->`, `-[r:%]->`). Where a pattern
  writes, in `CREATE` and `MERGE`, only plain names are taken (`A:B`, or `A&B`, which is the same): `!`, `%` and `|` are
  refused by name (`UnsupportedFeature: label expression`), and so is a label expression in a pattern predicate, an
  `EXISTS { }` or a pattern comprehension.
- **The type predicate** `x IS :: INTEGER`, `x IS NOT :: STRING`, `x IS TYPED LIST<INTEGER | STRING>`. It knows
  `INTEGER`, `FLOAT`, `STRING`, `BOOLEAN`, `LIST`, `LIST<T>`, `MAP`, `NODE`, `RELATIONSHIP`, `PATH`, `NULL`, `ANY`, a
  union with `|`, and `NOT NULL`. `null` is a member of every type that is not `NOT NULL`, so `n.missing IS :: INTEGER`
  is true. A stored property is read by the type IRIS recorded: an integer, a double, a boolean or text that spells
  one, a list, a map. `DATE`, `DATETIME`, `DURATION`, `POINT`, `VECTOR`, `DECIMAL` and `BYTES` are refused by name,
  because IVG stores no marker for them. `LIST<T>` of a stored property is refused too (a stored list's elements are
  not typed).
- **Dynamic labels and property keys**: `MATCH (n:$($label))`, `CREATE (n:$($label))`, `SET n:$($label)`,
  `REMOVE n:$($label)`, `SET n[$key] = $value`, `RETURN n[$key]`. The name is a string, or a list of strings for a
  label, held by a `$parameter`, known when the query is translated. A name can also come from a row:
  `UNWIND $rows AS row MATCH (n:$(row.label) {id: row.id}) RETURN n`, `UNWIND $rows AS row CREATE (n:$(row.label)
{id: row.id})`, `UNWIND $rows AS row MATCH (n {id: row.id}) SET n[row.key] = row.value`, and `n[row.key]`,
  `n[$key]` in a read. A `MATCH` label and a read take the name from the row in SQL. A write (`CREATE`, `MERGE`,
  `SET`, `REMOVE`) takes it from an `UNWIND` of a list literal or a `$parameter`, where each row's name is known
  when the query is translated and is bound as a value, so a name such as ``x`) DETACH DELETE n //`` is stored as
  that label and runs nothing. A write whose name comes from a row the query computes (a `WITH`, a `MATCH`) is
  refused by name, and so are `$any(...)` in a `MATCH` of a name read from a row, and a label read from a row in a pattern predicate or a pattern comprehension. A missing parameter raises `MissingParameter`;
  a name that is not a string, or is empty, raises `InvalidArgumentType` (a non-string in a row the SQL reads, such
  as `UNWIND [5] AS l MATCH (n:$(l))`, reads as its text and matches nothing; only a null or an empty one raises).
  `n[$k]` of a null `$k` is null; before 4.8.0 a `$k` that was not given read the property named `k`.
- **`COUNT { pattern }` and `COLLECT { MATCH pattern RETURN x }`** over one relationship pattern, with an optional
  `WHERE` (`RETURN COUNT { (n)-[:KNOWS]->(m) WHERE m.age > 30 }`). They are the pattern comprehension that already
  worked. A pattern with no relationship, several comma-separated patterns, `DISTINCT`, `WITH`, an aggregate, `ORDER
BY`, `SKIP` and `LIMIT` inside the braces are refused by name.
- **A scoped `CALL`**: `CALL (a, b) { ... }` imports `a` and `b`, `CALL () { ... }` none, and `CALL (*) { ... }` every
  variable in scope. It is `CALL { WITH a, b ... }`. A subquery that reads a variable it did not import fails with
  `UndefinedVariable`. The subquery's columns follow `RETURN`, as for any other clause.
- **A quantifier on one relationship**: `-[:KNOWS]->+(b)` (one or more hops), `->*` (zero or more), `->?` (zero or
  one), `->{2}`, `->{1,3}`, `->{2,}`, `->{,3}`, and the undirected and left forms (`<-[:KNOWS]-{1,2}`,
  `-[:KNOWS]-+`). It is the variable-length hop `-[:KNOWS*1..]->`, so an open end stops at the limit `*` has, and
  the relationship variable is the list of the hops. A quantifier together with `*` on one relationship is refused by
  name.
- **A parenthesised quantified path pattern**: `(s) ((x)-[:KNOWS]->(y)){1,3} (t)`, `(s) (-[:KNOWS]->(y)){2} (t)`, and
  `+`, `*`, `?`, `{m}`, `{m,n}`, `{m,}` and `{,n}` on the group. The variables of the group (`x`, `y`) are lists, one
  element per repetition: `[v IN x | v.name]`, `size(x)`. A `WHERE` inside the group (`((x)-[:KNOWS]->(y) WHERE y.age >
30){2}`) filters every repetition, and a label inside it constrains every repetition's node. A group of one
  relationship is the variable-length hop, with that hop's limit (100 for an open end). Any other group is written out
  once per repetition count and joined by `UNION ALL`: it takes up to 8 repetitions (`{1,8}`; `+` and `{2,}` have no
  upper bound and are refused), one group per `MATCH`, and the query may not aggregate, `DISTINCT`, `ORDER BY` or
  `UNION`, nor return nothing. The variables of a group in an `OPTIONAL MATCH` are refused (the group itself is
  allowed). The refusals name the restriction; none of them answers differently.
- **`exists((a)-[:R]->())`** is the pattern predicate `(a)-[:R]->()`; `exists(n.prop)` is unchanged.
- **A `FOREACH` variable in a `SET` value**: `FOREACH (x IN [1, 2, 3] | SET n.v = x)` and `SET n.v = x + 1` run the body
  once per element, of a list known when the query is translated.
- **`OPTIONAL CALL`**: a row the call gives nothing for stays, with the call's columns null, as `OPTIONAL MATCH` keeps
  its row. `MATCH (a:Person) OPTIONAL CALL (a) { MATCH (a)-[:KNOWS]->(b) RETURN b.name AS friend } RETURN a.name,
friend` answers one row per friend and one row with a null `friend` for a person with none; a call that gives two
  rows gives two. It takes the scoped form `OPTIONAL CALL (a) { ... }`, `OPTIONAL CALL { WITH a ... }` and a body with
  no import, and `OPTIONAL CALL ivg.neighbors('x') YIELD neighbor` of an IVG procedure. A `WHERE` inside the braces
  filters the call, not the outer row. Refused by name: `OPTIONAL CALL` of a `db.`, `dbms.`, `apoc.` or `gds.`
  procedure (the engine answers those, with no row to keep), `OPTIONAL CALL proc() YIELD x WHERE ...` (filter in a
  `WITH` after the call), and an `OPTIONAL CALL proc()` that opens the query and is followed by anything but `RETURN`
  (it answers one row of nulls when the call is empty).
- **Refused by name**: a function named with three or more parts (`a.b.c(1)`), because IRIS has no SQL function with
  such a name; `schema.name(1)` is passed to SQL as it was.

On the graph of section 2 (no one has a `Retired` label, and `name` stands in for `born`):

```python
rows = engine.execute_cypher(
    "MATCH (a:Person&!Retired WHERE a.name = 'Alice')-[:KNOWS]->{1,2}(b:(Person|Company)) "
    "RETURN a.name || ' knows ' || b.name AS line, COUNT { (b)-[:KNOWS]->() } AS fans "
    "ORDER BY line"
).rows
rows
# → [['Alice knows Bob', 1], ['Alice knows Carol', 1], ['Alice knows Carol', 1], ['Alice knows Dave', 1]]
```

### Where a query runs

A read that IVG's native executor supports (a `MATCH` chain from a node's ID, with or without a label, a property or a
label; fixed and variable-length hops; `WHERE` comparisons; `DISTINCT`, `ORDER BY`, `LIMIT`; `count`; returning
properties and `node_id`) runs inside IRIS over `^KG`.
Everything else, and every write, is translated to IRIS SQL. Both give the same answer, with the same column names:

```python
sql_only = IRISGraphEngine(conn, embedding_dimension=768, native_cypher=False)
sql_only.execute_cypher("MATCH (p:Person) RETURN count(p) AS n").rows
# → [[5]]
```

`native_cypher=False` keeps one engine on the SQL path; `IVG_NATIVE_CYPHER=0` does it for every engine, and
`IVG_CYPHER_SHADOW=1` runs both paths and raises `NativeMismatch` where they differ. A native read with hops is also
compiled, in the background, into a class for its shape (`IVGC.P<n>`), which later reads of that shape use; a read on
the SQL path is not. The [Admin Guide](ADMIN_GUIDE.md#compiled-native-plans-ivgc) lists examples of each and tells
operators how to turn compiling off. The paths also agree on each value's type, under any version of the IRIS driver: a number a Cypher write stored
reads as that number on both (before 4.6.0 the SQL path read it as IRIS's text, `'.94999999999999995559'` for 0.95,
with intersystems-irispython 5.4.1). The one known difference between the paths is listed
in [Known issues](KNOWN_ISSUES.md).

### AQL

`execute_aql` translates an ArangoDB AQL query to Cypher and runs it:

```python
r = engine.execute_aql("FOR v IN 1..2 OUTBOUND @s KNOWS RETURN DISTINCT v._key", bind_vars={"s": "alice"})
sorted(row[0] for row in r.rows)
# → ['bob', 'carol', 'dave']
```

---

## 4. Named graphs

Every node and edge belongs to one graph. The **default graph** is the one you get when you name none: `graph=None`
or `graph=""` in Python, no `USE GRAPH` in a Cypher write. A **named graph** is any non-empty string. The same ID in two
graphs is two nodes, each with its own labels, properties and edges.

```python
engine.create_node("alice", labels=["Person"], properties={"name": "Alice (staging)"}, graph="staging")
# → True
engine.execute_cypher("USE GRAPH 'staging' CREATE (:Person {id: 'zed', name: 'Zed'})")
engine.create_edge("alice", "KNOWS", "zed", graph="staging")
# → True
engine.list_graphs()
# → ['staging']
engine.get_node("alice", graph="staging")["name"]
# → 'Alice (staging)'
```

`list_graphs()` lists the named graphs that hold edges; the default graph is never in it. `USE GRAPH` scopes a query
to one graph. A query without it reads every graph, and each node still meets only its own graph's edges; a `MATCH`
of two patterns (`MATCH (a:Person), (b:Person)`) pairs each graph's nodes with that graph's only:

```python
engine.execute_cypher("USE GRAPH 'staging' MATCH (a {node_id: 'alice'})-[:KNOWS]->(b) RETURN b.name AS name").rows
# → [['Zed']]
engine.execute_cypher("MATCH (a {node_id: 'alice'})-[:KNOWS]->(b) RETURN b.name AS name ORDER BY name").rows
# → [['Bob'], ['Carol'], ['Zed']]
```

A write without `USE GRAPH` changes what its `MATCH` bound, each node in its own graph: `MATCH (n {node_id: 'alice'})
SET n.seen = true` sets `seen` on both Alices, and `MATCH (n:Person {node_id: 'alice'}) SET n.seen = true` only on
each graph's Alice that is a `Person` there; a graph whose node of that ID the pattern does not match is not touched.
`SET`, `REMOVE` and `DELETE` work this way. `CREATE` and `MERGE` write the default graph, and a `MERGE` without
`USE GRAPH` also matches there only, so its `ON MATCH SET` changes the default graph's node. Under `USE GRAPH 'g'`
every write reads and writes graph g alone.

**The default graph's key.** In the `^KG` global a graph is the first subscript after the tree's name. A named graph's
key is its name; the default graph's key is `0`, because an IRIS subscript cannot be the empty string
(`^KG("out","","alice")` raises `<SUBSCRIPT>`). In an IRIS terminal in the same namespace, each edge's entry holds its
weight:

```objectscript
USER>write ^KG("out",0,"alice","KNOWS","bob")
1
USER>write ^KG("out","staging","alice","KNOWS","zed")
1
```

A delete that names no graph refuses an ID that more than one graph holds, and deletes nothing:

```python
try:
    engine.delete_node("alice")
except ValueError as e:
    refusal = str(e)
"staging" in refusal
# → True
```

Pass `graph=` to say which one. `erase_graph` removes one graph's content from every store (rows, `^KG`, the temporal
index) and returns the number of node and edge rows it removed; `verify_graph` checks that a graph's `^KG` entries
and rows agree:

```python
bool(engine.verify_graph("staging")["ok"])
# → True
engine.erase_graph("staging")
# → 3
engine.list_graphs()
# → []
```

After an erase, the next graph algorithm that reads `^NKG` (strongly connected components, k-core, triangle count,
Leiden, closeness, and the other `^NKG` centralities) first rebuilds `^NKG` once, because the erased graph's nodes are
still in its dictionary. That rebuild walks the whole namespace, not just the erased graph: 167 s at 1.9M edges in the
lab. On a large graph, call `engine.sync()` right after the erase to pay that cost when you choose
([ADMIN_GUIDE, The adjacency indexes](ADMIN_GUIDE.md#the-adjacency-indexes-kg-and-nkg)).

`erase_all()` empties every graph. `delete_edge(s, p, o, graph=...)` deletes one edge (`all_graphs=True` from every
graph). Python methods that write or read take `graph=`; omitted, they mean the default graph, never every graph.
The bulk writers `bulk_create_nodes` and `bulk_create_edges` take it too, and a node's or edge's own `graph` key wins
over it; `bulk_ingest_edges` and `bulk_load_session` write the default graph only.

A graph ID keeps two datasets from colliding; it is not a security boundary, because any caller can name any graph.
To keep tenants apart, give each a namespace (section 1).

**Parallel edges.** A graph holds at most one edge per `(source, type, target)`: writing the same edge twice leaves
one. `engine.set_multigraph(graph, True)` lets a graph hold several, as openCypher's `CREATE` expects; see the first
entry of [Known issues](KNOWN_ISSUES.md) for an example, and the API Reference for what changes.

---

## 5. Properties

```python
node = engine.get_node("alice")
node["labels"], node["name"]
# → (['Person'], 'Alice')
```

`get_node` reads the default graph unless you pass `graph=`, and returns `None` for a node that is not there. Its
dict holds `id` (the node ID), `labels` and the properties; a property named `id` or `labels` is returned as `p_id` or
`p_labels`, so the `id` property the write methods store comes back as `p_id`, equal to the node ID. Set a
property with Cypher (or `store_node`, which replaces a node's properties):

```python
engine.execute_cypher("MATCH (n {node_id: 'alice'}) SET n.city = 'Boston'")
engine.get_node("alice")["city"]
# → 'Boston'
```

A relationship's properties are read in Cypher as `r.<name>`. An edge without the property reads `None`:

```python
engine.execute_cypher(
    "MATCH (a {node_id: 'alice'})-[r:KNOWS]->(b) RETURN b.name AS friend, r.since AS since ORDER BY friend"
).rows
# → [['Bob', 2019], ['Carol', None]]
engine.execute_cypher(
    "MATCH (a {node_id: 'alice'})-[r:KNOWS]->(b {node_id: 'carol'}) SET r.since = 2022 RETURN r.since AS since"
).rows
# → [[2022]]
```

From Python, `create_edge` and `bulk_create_edges` update an edge's properties when you pass `on_exists` (4.9.0).
`on_exists="merge"` writes the given `qualifiers` and `weight` over the edge's own and keeps the others, as Cypher's
`SET r += {...}` does; `"replace"` makes them its only properties, as `SET r = {...}` does. The default, `"skip"`,
leaves an edge that is there as it is. Each edge given to `bulk_create_edges` may carry `weight` and `qualifiers`
keys, and the batch is one transaction: a failure part-way through leaves none of it. In a multigraph (section 4,
"Parallel edges") the edge updated is the triple's edge at key 0, the one `create_edge` writes; the parallel edges a
Cypher `CREATE` added keep their properties.

A relationship property comes back with its type: `2019` is an integer, as it was written. A node property comes back
with the type it is stored with: a Cypher `CREATE` or `SET` stores a number as a number, and so, from 4.6.4, do
`create_node`, `bulk_create_nodes`, `store_node` and the other Python writers, so `{"age": 34}` reads back as 34. A
number one of them stored under 4.6.3 or earlier is its text and reads back as the string `'34'`. Filters and
`ORDER BY` treat both as the number; read one with `toFloat()` or `toInteger()` to get a number whichever wrote it
(see [Known issues](KNOWN_ISSUES.md), "A relationship string written before 4.9.0 reads as the number it spells").

A list or map property reads back as the list or map, from every writer and on every read: `RETURN n.p`, `WITH`,
`DISTINCT`, `collect()`, a map projection, `properties(n)` and a whole node carry `['a', 'b']`, not the text
`'["a", "b"]'` it is stored as, on nodes and relationships alike:

```python
engine.create_node("dana", labels=["Person"], properties={"tags": ["a", "b"], "address": {"city": "Oslo"}})
# → True
engine.execute_cypher("MATCH (n {node_id: 'dana'}) RETURN n.tags AS tags, n.address AS address").rows
# → [[['a', 'b'], {'city': 'Oslo'}]]
engine.delete_node("dana")
# → True
```

A string that spells a JSON list or map reads as one too (see [Known issues](KNOWN_ISSUES.md), "A string that spells
a boolean, a list or a map reads as one").

---

## 6. Graph algorithms

The algorithms read the adjacency globals. `^KG` follows every write; the interned copy `^NKG`, which some algorithms
and the Arno library read, is rebuilt by `sync()`. Call it after loading and before running algorithms:

```python
engine.sync()
# → True
```

Every node of the graph is in every answer, a node with no edge too: it has a PageRank score, a degree and closeness
row (0), a component and a community of its own, coreness 0 and no triangles, and the `n` of the degree and
closeness formulas below is `node_count()`. So an answer is networkx's on the graph with every node, edgeless ones
included. Before 4.6.0 a node with no edge was in no answer and `n` counted only the nodes with an edge. Personalized
PageRank (`kg_PERSONALIZED_PAGERANK()`, `ppr()`, `CALL ivg.ppr`) answers 0.0 for a node the walk never reaches, one
with no edge too, as networkx does; before 4.7.0 such a node had no row. Ranked
answers go highest first and break a tie by node ID in IRIS collation (numbers first, by value, then text: `9`,
`10`, `07`, `a`); two scores equal to 12 decimal places are a tie, so float noise between two nodes in the same
position does not order them.

### PageRank

Global PageRank over the default graph, as `(node, score)` pairs, highest first. It is the textbook algorithm (damping
0.85, 20 iterations) over every node: a node with no out-edges (or no edge at all) spreads its rank over all of them,
and their scores sum to 1. The 20 are a fixed count, not a convergence test, so on some graphs the scores are still a
few hundredths from converged; pass `max_iterations=200` to compare them with networkx's `pagerank(G, weight=None)`.
With the Arno library loaded, in the `USER` namespace, the walk also stops once the scores have converged, within
about 2e-6 of the fixed count's.

```python
[(node, round(score, 3)) for node, score in engine.kg_PAGERANK()]
# → [('acme', 0.315), ('erin', 0.221), ('dave', 0.178), ('carol', 0.127), ('bob', 0.089), ('alice', 0.07)]
```

Acme ranks first: three people work there. Alice ranks last: nothing points to her.

Personalized PageRank ranks the graph around seed nodes. From Alice, Alice comes first (every restart returns to her)
and Acme second:

```python
scores = engine.kg_PERSONALIZED_PAGERANK(["alice"])
sorted(scores, key=scores.get, reverse=True)[:2]
# → ['alice', 'acme']
```

`kg_PAGERANK(seed_entities=[...])` is the same walk stopped after `kg_PAGERANK`'s 20 iterations, where
`kg_PERSONALIZED_PAGERANK` allows 100 and stops once converged; call `kg_PERSONALIZED_PAGERANK` for it.
`kg_PAGERANK`'s `bidirectional` and `reverse_weight` are accepted and ignored:

```python
engine.kg_PAGERANK(seed_entities=["alice"]) == engine.kg_PERSONALIZED_PAGERANK(["alice"], max_iterations=20)
# → True
```

`graph=` keeps the walk inside one graph, and `exclude_predicates=` leaves edge types out of it. The walk restarts
at the seeds with probability 0.15 and otherwise follows an out-edge. A node with no out-edges (Acme here) hands its
score back to the seeds, so the scores sum to 1 and are networkx's
`pagerank(G, alpha=damping_factor, personalization=seeds, tol=tolerance)`, with G as a multigraph. The walk stops
after `max_iterations`, or once the scores change by less than N × `tolerance` in total in one iteration (N: the
nodes holding a score), networkx's rule. Every route gives this answer, whether or not the Arno library is loaded.
Every node of the graph has a row, those the walk never reaches at 0.0 after the others, within the `top_k` (or
`CALL ivg.ppr`'s 1000-row) cut. `CALL ivg.ppr(...) YIELD node, score RETURN ... ORDER BY score DESC LIMIT k` (or
`LIMIT k` alone, with nothing between the `CALL` and the `LIMIT`) reads only the first k rows of the walk's answer, so
the zeros stop there. A seed that is not a node of the graph scores nothing: `['zz']` answers no row, and
`['a', 'zz']` the answer of `['a']` (before 4.7.0 such a seed scored 1.0). The damping factor (`alpha` in `ppr()` and
`CALL ivg.ppr`, `damping` in `kg_PAGERANK`, `dampingFactor` in `gds.pageRank.stream`) must be in the open interval
(0, 1) and the iteration count at least 1, or the call raises `ValueError` naming the argument; before 4.7.0 alpha
2.0 answered scores of 22.0 and -21.0, and the global PageRank negative scores.

### Shortest path

`shortestPath` in Cypher finds one shortest path. From Alice to Erin along `KNOWS` it is Alice, Carol, Dave, Erin
(three edges; the way through Bob takes four):

```python
r = engine.execute_cypher(
    "MATCH p = shortestPath((a {node_id: 'alice'})-[:KNOWS*]->(b {node_id: 'erin'})) "
    "RETURN length(p) AS hops, [n IN nodes(p) | n.name] AS names"
)
r.columns
# → ['hops', 'names']
r.rows[0]
# → [3, ['Alice', 'Carol', 'Dave', 'Erin']]
```

A list, a map or a path in a result row comes back as the Python list or dict, through `execute_cypher`, REST and
Bolt alike; a string is a string, even one that spells JSON (`RETURN '[1]'` answers `'[1]'`). Before 4.6.0 a list came
back as its JSON text, which callers read with `json.loads`. `RETURN p` gives the path itself, as node IDs and
relationship types:

```python
r = engine.execute_cypher(
    "MATCH p = shortestPath((a {node_id: 'alice'})-[:KNOWS*]->(b {node_id: 'erin'})) RETURN p"
)
r.rows[0][0]
# → {'nodes': ['alice', 'carol', 'dave', 'erin'], 'rels': ['KNOWS', 'KNOWS', 'KNOWS']}
```

`CALL ivg.shortestPath.weighted(from, to [, weightProp, maxCost, maxHops, direction, types]) YIELD path, totalCost`
finds the cheapest path by edge weight, in the `USE GRAPH` graph; without one, in each graph with edges, a row per
graph that has a path. The defaults are
`'weight'`, 9999, 10, `'out'` and every relationship type; `maxHops` bounds the path's relationships (0 for no bound).
`path` is a dict: `nodes` (the node IDs, from `from` to `to`), `rels` (the relationship types), `costs` (each
relationship's weight), `length` and `totalCost`, so `path.nodes` is a list. Before 4.6.0 it was the dict's JSON text.
An edge's weight is its `weight` property (`create_edge(..., weight=...)`, or `{weight: 2.5}` in Cypher), the one
property the adjacency index stores, so `weightProp` must be `'weight'`: any other name is an error, not a search by
that property. An edge without one costs 1.0, and `r.weight` reads it as null; `r.weight` reads a weight given to
`create_edge` back as the number it was (1.0 as 1.0, 1 as 1). `direction` is `'out'` (along the edges), `'in'`
(against them: a path from `from` to `to` over edges that point the other way) or `'both'` (either way); anything
else raises `ValueError`. Before 4.6.0 `'in'` walked no edge and answered no row, and so did a misspelt direction.

The edges here have no weight, so each costs 1.0, and the cheapest path from Alice to Erin is the shortest one:

```python
r = engine.execute_cypher(
    "CALL ivg.shortestPath.weighted('alice', 'erin') YIELD path, totalCost RETURN path, totalCost"
)
r.rows[0]
# → [{'nodes': ['alice', 'carol', 'dave', 'erin'], 'rels': ['KNOWS', 'KNOWS', 'KNOWS'], 'costs': [1.0, 1.0, 1.0], 'length': 3, 'totalCost': 3.0}, 3.0]
```

`path.costs` and `totalCost` are floats. Before 4.6.3 a whole-number cost read as an integer inside `path`
(`'costs': [1, 1, 1]`, `'totalCost': 3`), though `r.weight` reads a weight of 1.0 back as 1.0.
`gds.shortestPath.dijkstra.stream`'s `costs` holds something else, as in Neo4j GDS: the running totals, one per node
of `nodeIds`, from 0.0 at the start to `totalCost` at the end:

```python
engine.execute_cypher(
    "USE GRAPH '' CALL gds.shortestPath.dijkstra.stream('g', {sourceNode: 'alice', targetNode: 'erin', "
    "relationshipWeightProperty: 'weight'}) YIELD nodeIds, costs RETURN nodeIds, costs"
).rows
# → [[['alice', 'carol', 'dave', 'erin'], [0.0, 1.0, 2.0, 3.0]]]
```

### Breadth-first search

The nodes within two hops of Alice, over any edge type, are Bob, Carol and Acme (one hop) and Dave (two). In Cypher:

```python
engine.execute_cypher(
    "MATCH (a {node_id: 'alice'})-[*1..2]->(b) RETURN DISTINCT b.node_id AS id ORDER BY id"
).rows
# → [['acme'], ['bob'], ['carol'], ['dave']]
```

`khop` walks the same neighbourhood breadth-first and returns `{"nodes", "edges"}`: the node IDs, the start first and
then in the order the walk reached them, and the edges it walked, each `{"s", "p", "o", "w", "step"}`. The answer is
the same whether or not the Arno library is loaded (before 4.6.0 it had another shape with the library):

```python
sorted(engine.khop("alice", hops=2)["nodes"])
# → ['acme', 'alice', 'bob', 'carol', 'dave']
```

### Components and centrality

Weakly connected components label each node with its component; every node here is in one, labelled by its smallest
ID:

```python
components = engine.kg_WCC()
len(set(components.values())), components["erin"]
# → (1, 'acme')
```

Degree centrality counts edges per node: `degree` is the count, and `score` is the degree / (n - 1), n being the
number of the graph's nodes (here six). Out-degree, top two: alice has three out-edges and bob two,
and the other nodes number five, so their scores are 3/5 and 2/5:

```python
[(d["id"], d["degree"], d["score"]) for d in engine.degree_centrality(direction="out", top_k=2)]
# → [('alice', 3, 0.6), ('bob', 2, 0.4)]
```

`CALL ivg.degreeCentrality` yields the same `score` and `degree` (Cypher procedures, below), so compare `score` with
`score`: the procedure's 0.6 is the method's `degree` 3 over 5.

The others work the same way and return lists of dicts, highest first: `betweenness_centrality`, `closeness_centrality`,
`eigenvector_centrality`, `leiden_communities`, `kg_CDLP`, `strongly_connected_components`, `k_core` and
`triangle_count`. Their parameters are in the API Reference; [Communities](COMMUNITIES.md) explains the community
algorithms. Two definitions to know: `closeness_centrality()` is harmonic by default, the sum of 1/d over the nodes a
node reaches (not normalised), and `formula="classical"` is (n - 1) / (sum of d) for a node that reaches every other
node, else 0, n counted as for degree (so once a node has no edge, every classical score is 0). `direction="in"`
counts the hops from the nodes that reach a node, and `"both"` reads the graph as undirected (before 4.6.0 `"both"`
answered `"out"`'s scores). Closeness and degree list every node, zeros included; betweenness lists only the nodes
that lie on some shortest path between two others, so a node scoring 0 has no row (from the method,
`CALL ivg.betweenness` and `gds.betweenness.stream` alike): for the lowest betweenness, count each node with no row
as 0. `eigenvector_centrality()` is networkx's `eigenvector_centrality(G, max_iter=max_iter, tol=tol)` on the
directed graph: a node scores by the nodes pointing to it, each once however many edges it has to the node. It
iterates on A + I as networkx does, every node taking part (a node with no edge keeps a small score of its own, not
0), and stops once the scores' summed change is below N × `tol`. `max_iter` is 100 by default (at most 1000) and `tol`
1e-6, networkx's defaults. When `max_iter` runs out first it raises `PowerIterationFailedConvergence`, as networkx
does on the same graph; raise `max_iter` or `tol`. A graph with no cycle, or two separate cycles of the same weight,
converges slowly or not at all. Before 4.6.0 it iterated on A, defaulted to 30 rounds and answered the last round
without a word: on a graph whose only cycle was a directed 3-cycle with tails the answer changed with `max_iter`
mod 3 and matched networkx for no `max_iter`. `CALL ivg.eigenvector` answers the same. When it does not converge it
reports it as any failed read does: `execute_cypher` answers no rows with `result.error` holding IRIS's text, which
contains `PowerIterationFailedConvergence`, and `execute_cypher(..., raise_on_error=True)` raises
`PowerIterationFailedConvergence`.

Betweenness runs Brandes from `sample_size` source nodes and scales by the node count over `sample_size`. The default,
0, uses every source on a graph of up to 200 nodes and 200 of them above that, an approximation. Any `sample_size` at
or above the node count uses every source, so `sample_size=engine.node_count()` is exact on any graph: networkx's
`betweenness_centrality(G, normalized=False)`, or with `direction="both"` that of the undirected graph. A smaller
`sample_size`, even the node count minus one, is an approximation. Its sources are a fixed pseudo-random sample: the
node IDs that come first by the SHA-1 of their UTF-8 bytes, so every call, from Python or `CALL ivg.betweenness`,
takes the same ones. There is no seed to change them. Before 4.6.0 the sample was the first node IDs in ID order. Here carol and dave each lie on four shortest
paths, and erin on two (carol and dave to acme):

```python
exact = engine.betweenness_centrality(sample_size=engine.node_count())
[(r["id"], r["score"]) for r in exact if r["score"]]
# → [('carol', 4.0), ('dave', 4.0), ('erin', 2.0)]
```

`direction="out"` and `"in"` give the same scores, those of the directed graph; `"both"` gives the undirected graph's.
`max_hops=k` counts only the pairs of nodes at most k hops apart (0, the default, counts every pair). `top_k` keeps
the highest scores. `CALL ivg.betweenness({direction: "both", maxHops: 2, topK: 10})` means the same; before 4.6.0
the procedure ignored `direction` and `maxHops` and answered the directed, unbounded scores, and its `topK` kept the
first scoring nodes by ID rather than the highest.

Each has a Cypher form too, for example `CALL ivg.degreeCentrality({direction: "out", topK: 20}) YIELD node, score`.
A query without `USE GRAPH` answers the union of each graph's own answer, as every read does (section 4):
`ivg.degreeCentrality` and `ivg.ppr` run once in each graph with edges and return a row per graph and node, each with
that graph's own score, and whatever the query reads of the node after the `CALL` (`node.name`, a `MATCH` from it) is
that graph's. A node ID used in two graphs is two rows. Under `USE GRAPH 'g'` they read graph g. Betweenness,
closeness, eigenvector and the community procedures read `^NKG`, which holds every graph's edges with no graph key, so
they cannot answer per graph: `USE GRAPH` with them raises `ValueError`, and so does a query without it once a named
graph has an edge, the message naming the Python method that answers the default graph. While the default graph is
the only one with edges, `^NKG` is exactly its edges, and they answer. `gds.pageRank.stream`, `gds.betweenness.stream`
and `gds.shortestPath.dijkstra.stream` read the default graph alone, so without `USE GRAPH` they raise too once a
named graph has an edge; `USE GRAPH ''` asks for the default graph's answer. Before 4.6.0 the procedures answered the
default graph, or every graph's edges merged, whatever `USE GRAPH` said.

The Python methods answer one graph, never every graph: `degree_centrality(graph=...)` and
`kg_PERSONALIZED_PAGERANK(graph=...)` the graph named, and the default graph when `graph` is omitted (`None`); the
others take no graph and answer the default graph. Where a named graph has an edge, the methods whose fast path reads
`^NKG` read the default graph's own edges instead: through Arno when it is loaded (`leiden_communities`,
`triangle_count`, `strongly_connected_components`, `k_core`), otherwise by a walk from Python that is much slower on a
large graph. Before 4.6.0 `betweenness_centrality`, `closeness_centrality` and `leiden_communities` answered every
graph merged. For a named graph's answer from one of these, keep that graph in a namespace of its own (the namespace
is IVG's isolation unit), or read its edges with `USE GRAPH` (`MATCH (a)-[r]->(b) RETURN a.node_id, b.node_id`) and run
the algorithm on them yourself.
[Known issues](KNOWN_ISSUES.md#the-nkg-algorithm-procedures-raise-once-a-named-graph-has-edges) has an example.

With the optional Arno library loaded, some algorithms answer from it instead of ObjectScript, with the same results
(the [README](../README.md#where-ivg-lives-in-a-namespace) says what it is). `engine.status().report()` shows which one
answers.

### Cypher procedures

The procedures this section names, with what each takes. Options go in one map, as in
`CALL ivg.closeness({formula: 'classical', topK: 10})`, and an option not listed raises `ValueError` naming the ones
allowed. The centrality and community procedures take each option as the engine method of the same name does (`formula`,
`maxHops`, `topK` and the rest: the same values, the same range), and a value the method refuses raises `ValueError`
naming the procedure and the option; they take no positional argument. A `gds.*` procedure takes a graph name first, which IVG accepts and does not read (it has no graph
projections), then a configuration map: `CALL gds.shortestPath.dijkstra.stream('g', {sourceNode: 'alice',
targetNode: 'erin'})`. The defaults are in parentheses. The four `ivg.*` centrality procedures answer highest score first,
ties by node ID, and `topK` keeps the highest; before 4.6.0 `ivg.closeness` kept the first nodes by ID and
`ivg.eigenvector` ignored `topK`. The community procedures are in [Communities](COMMUNITIES.md#cypher-procedures).
The search procedures are in the table at the end of this section.

A `direction` (the procedures below, `ivg.neighbors`, and the methods `degree_centrality`, `betweenness_centrality`,
`closeness_centrality`, `kg_NEIGHBORS`, `kg_MENTIONS`, `fhir_expand_concepts` and `fhir_concept_ppr`) is `"out"`
(along the edges), `"in"` (against them) or `"both"` (either way, the graph read as undirected); the temporal reads
`get_edges_in_window` and `iter_edges_in_window` take `"out"` or `"in"`. Anything else raises `ValueError` naming the
values allowed, before anything is read. Before 4.6.0 `ivg.closeness` read an unknown direction as `"out"`,
`ivg.degreeCentrality` as `"both"`, `get_edges_in_window` as `"out"`, and `ivg.shortestPath.weighted` answered no
row.

| Procedure                          | Arguments                                                                                                          | Options                                                                                                        | Yields                                                               |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `ivg.degreeCentrality`             | none                                                                                                               | `direction` ("out"; "in", "both"), `predicate` (every type), `topK` (10000)                                    | `node`, `score`, `degree`                                            |
| `ivg.betweenness`                  | none                                                                                                               | `sampleSize` (0), `direction` ("out"), `maxHops` (0: no limit), `topK` (10000), `memBudgetMB` (256)            | `node`, `score`                                                      |
| `ivg.closeness`                    | none                                                                                                               | `formula` ("harmonic"; "classical"), `direction` ("out"), `maxHops` (0: no limit), `topK` (10000)              | `node`, `score`                                                      |
| `ivg.eigenvector`                  | none                                                                                                               | `maxIter` (100), `tol` (1e-6), `topK` (10000)                                                                  | `node`, `score`                                                      |
| `ivg.ppr`                          | `seeds` (a node ID or a list), `alpha` (0.85), `maxIter` (20)                                                      | none                                                                                                           | `node`, `score`                                                      |
| `ivg.shortestPath.weighted`        | `from`, `to`, `weightProp` ("weight"), `maxCost` (9999), `maxHops` (10), `direction` ("out"), `types` (every type) | none                                                                                                           | `path`, `totalCost`                                                  |
| `gds.pageRank.stream`              | `graphName` (not read)                                                                                             | `dampingFactor` (0.85), `maxIterations` (20)                                                                   | `nodeId`, `score`                                                    |
| `gds.betweenness.stream`           | `graphName` (not read)                                                                                             | `sampleSize`, `direction`, `maxHops`, `topK` (0: every node)                                                   | `nodeId`, `score`                                                    |
| `gds.shortestPath.dijkstra.stream` | `graphName` (not read)                                                                                             | `sourceNode`, `targetNode` (both needed), `relationshipWeightProperty` (none: unweighted), `relationshipTypes` | `index`, `sourceNode`, `targetNode`, `totalCost`, `nodeIds`, `costs` |

`gds.pageRank.stream` is the global PageRank of `kg_PAGERANK()`, and `gds.betweenness.stream` that of
`betweenness_centrality()`. A `gds.*` call answers `YIELD`, an optional `WHERE` and an optional `RETURN` of the
yielded names, and nothing after: sort or cut its rows in Python. From 4.7.0 any call takes a `WHERE`
straight after `YIELD` (`YIELD node, score WHERE score > 5 RETURN ...`; before, filter in a `WITH`). A `db.*`,
`dbms.*` or `apoc.*` call is answered outside SQL too, and takes after its `YIELD` only a `WHERE`, one `WITH` of
yielded names with a `WHERE`, a `RETURN` of yielded names, `ORDER BY`, `SKIP` and `LIMIT`; another clause raises,
naming it (before 4.7.0 a `WITH` or `MATCH` there was dropped). Over any of these calls the `WHERE` reads the yielded names, literals and
parameters with comparisons, `IN` a literal list, `IS NULL`, `AND`, `OR`, `XOR` and `NOT`, and raises for anything
else (a function, arithmetic, `STARTS WITH`). The out-degrees here, from the default graph (`USE GRAPH ''`; without it, the
`staging` graph of section 4 adds rows of its own):

```python
engine.execute_cypher(
    "USE GRAPH '' CALL ivg.degreeCentrality({direction: 'out', topK: 2}) YIELD node, score, degree "
    "RETURN node.node_id AS id, score, degree"
).rows
# → [['alice', 0.6, 3], ['bob', 0.4, 2]]
```

The `score` is the degree over the five other nodes, as for `degree_centrality()` above.

The search procedures take their arguments in order (defaults in parentheses); `ivg.vector.search` also takes an
options map. [Section 7](#7-text-and-vector-search) describes the indexes and the Python search methods they read.

| Procedure           | Arguments                                                                                                                           | Options                                                                                                       | Yields              |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- | ------------------- |
| `ivg.bm25.search`   | `name` (a BM25 index), `query` (text), `k`                                                                                          | none                                                                                                          | `node`, `score`     |
| `ivg.vector.search` | `label`, `property` (string literals), `query` (a vector, or a node ID whose stored vector is the query), `limit`                   | `similarity` ("cosine"; "dot_product"), `embedding_config` (an IRIS embedding configuration: `query` is text) | `node`, `score`     |
| `ivg.ivf.search`    | `name` (an IVF index), `query_vec` (a list of floats), `k`, `nprobe`                                                                | none                                                                                                          | `node`, `score`     |
| `ivg.retrieve`      | `query` (text), `limit` (10), `bm25_name` ("default"), `vec_label` ("\*"), `rrf_k` (60), `embedding_config` (the engine's embedder) | none                                                                                                          | `node`, `rrf_score` |
| `ivg.neighbors`     | `source_ids` (a node ID or a list), `predicate` (every type), `direction` ("out")                                                   | none                                                                                                          | `neighbor`          |

`ivg.retrieve` fuses a BM25 ranking with a vector ranking (reciprocal rank fusion), so it needs an embedder: without
one it answers no rows and `result.error` says so. [Section 7](#bm25-text-search) has an `ivg.bm25.search` example.

---

## 7. Text and vector search

### BM25 text search

A BM25 index covers one graph's nodes, over the properties you name:

```python
engine.bm25_build("bios", ["bio"])["indexed"]
# → 5
[node for node, score in engine.bm25_search("bios", "vector", k=3)]
# → ['bob', 'alice']
engine.execute_cypher(
    "CALL ivg.bm25.search('bios', 'vector', 3) YIELD node, score RETURN node.node_id AS id"
).rows
# → [['bob'], ['alice']]
```

Five people have a bio (Acme has none). Both Bob's and Alice's bios contain "vector" once; Bob's is shorter, so it
scores higher.

A document's score for a query is the sum, over the query's terms, of

```text
idf × tf × (k1 + 1) / (tf + k1 × (1 − b + b × len / avgdl))      idf = ln(1 + (N − n + 0.5) / (n + 0.5))
```

where `tf` is the term's count in the document, `len` the document's length in terms, `avgdl` the average length,
`N` the number of documents in the index and `n` the number holding the term. `k1` (1.5) and `b` (0.75) are the
`bm25_build` arguments of those names. A term the query repeats counts each time, and a term no document holds adds
nothing. Worked by hand, the query `beta` scores `1.347` against `alpha beta beta` in an index of that and two other
documents of 4 and 1 terms (N = 3, n = 1, avgdl = 8/3, tf = 2, len = 3).

Text is lower-cased and split into terms at every character that is not a letter or a digit (the pattern `?1AN`,
`Graph.KG.BM25Index.Tokenize`), so it breaks at punctuation and spaces: `state-of-the-art` is `state`, `of`, `the`, `art`; `don't` is `don` and `t`; `3.14` is `3` and `14`. It
keeps accents (`über` is not `uber`), and it does no stemming. Then 77 common English words are left out of documents
and queries, so they count in neither a document's length nor a score; `Graph.KG.BM25Index.InitStopwords` is the list:
a, an, the, and, or, but, in, on, at, to, for, of, with, by, from, is, are, was, were, be, been, being, have, has, had,
do, does, did, will, would, could, should, may, might, shall, this, that, these, those, it, its, i, we, you, he, she,
they, them, their, our, your, his, her, not, no, nor, so, yet, both, either, neither, each, all, any, such, as, if,
than, then, there, here, when, where, which, who, what, how.

`max_df_fraction=` skips query terms that occur in more than that fraction of the documents, and `bm25_insert` /
`bm25_delete` keep an index current. An index built before 4.2.0 needs `bm25_upgrade(name)` once before it accepts
writes.

Erasing a graph (`erase_graph`, `erase_all`) or deleting nodes (`delete_nodes_by_prefix` and the other node deletions)
takes the erased text out of the BM25 indexes built for that graph, in the same transaction: the postings and document
records go, so a search for a word only an erased node held answers nothing. `erase_graph` empties the index and keeps
its name and its `k1` and `b`; `bm25_drop` removes the index. An index records its graph when it is built, and an
index built before 4.0.0 records none and is read as the default graph's. `^IVF`, `^VecIdx` and `^PLAID` indexes record
no graph and are not changed by an erase: rebuild them after one.

### Vector search

A node's vector is stored in the IVG Schema's `kg_NodeEmbeddings`, at the engine's `embedding_dimension`. Choose it
before you store vectors. Since 4.7.0, `initialize_schema()` with another width than an empty vector table's raises
`EmbeddingIdentityConflict` naming both widths, before it changes anything (it used to re-declare the table without a
word, so a second process at another width re-declared the first one's). `initialize_schema(rewidth=True)`
re-declares the empty table at the engine's width: run it once when the namespace was first set up at another width,
such as the default 768 of the `ivg` CLI and the server. A table that holds vectors keeps its width: `rewidth=True`
raises for it too, and plain `initialize_schema()` leaves it, logging an error and listing it in the status's
`warnings`, so every write at the new width is then refused. To change the width of a table that holds vectors,
delete its vectors, run `initialize_schema(rewidth=True)` and store them again at the new width.
`initialize_schema(dry_run=True)` shows which it would be (`embedding_dimension` in its answer).

A named graph's vectors are not in `kg_NodeEmbeddings`: each graph and model has a table of its own (and one for
its edge vectors), at the width of the first vector stored there, so one namespace holds several widths and the
width belongs to each graph. A second application with a model of another width names its graph at setup:
`initialize_schema(graph="model-b")` checks the engine's width against that graph's tables alone, leaves the default
graph's tables and their width as they are, and reports the graph's tables in the status's `graph_width` (4.9.0).
Without `graph=`, the same engine is refused, as above, because the default graph's tables have another width:

<!-- doc-test: skip reason="needs a namespace set up at another width than the 4-wide vectors below" -->

```python
second = IRISGraphEngine(conn, embedding_dimension=4)
second.initialize_schema(graph="model-b")  # checks model-b's tables only
second.store_embeddings([{"node_id": "n1", "embedding": [0.0, 1.0, 0.0, 0.0]}], graph="model-b")
second.kg_KNN_VEC("[0.0, 1.0, 0.0, 0.0]", k=1, graph="model-b")
```

A graph's table at another width than the engine's is treated as a default table is: an empty one raises
`EmbeddingIdentityConflict` naming the graph, and `initialize_schema(graph="model-b", rewidth=True)` re-declares it;
one that holds vectors is left, named in `warnings` and in `graph_width["needs_manual_migration"]`. A graph with no
table yet passes, and its first vector decides its width. In every graph a write at another width than the graph's is
refused and the graph's vectors stay as they were: `store_embedding`, `store_embeddings`, `store_edge_embedding` and
`store_edge_embeddings` raise `ValueError`, `embed_nodes` and `embed_edges` count the batch in `errors`, and the embed
queue marks the entry `ERROR`. An engine built without
`embedding_dimension` checks no width at all, with or without `graph=` (4.8.0).

These test
vectors are 768 wide, with only their first two dimensions set:

```python
def vec(*head):
    return list(head) + [0.0] * (768 - len(head))

engine.store_embeddings([
    {"node_id": "alice", "embedding": vec(1.0, 0.0)},
    {"node_id": "bob",   "embedding": vec(0.8, 0.6)},
    {"node_id": "carol", "embedding": vec(0.0, 1.0)},
    {"node_id": "dave",  "embedding": vec(0.6, 0.8)},
])
# → True
[(node, round(score, 3)) for node, score in engine.search_nodes_by_vector(vec(1.0, 0.0), k=3)]
# → [('alice', 1.0), ('bob', 0.8), ('dave', 0.6)]
```

The score is the cosine similarity. `kg_KNN_VEC` takes the query as a JSON array, or as a node ID, whose own vector is
the query and which is left out of the answer:

```python
[(node, round(score, 3)) for node, score in engine.kg_KNN_VEC("alice", k=2)]
# → [('bob', 0.8), ('dave', 0.6)]
```

`label_filter="Person"` keeps nodes with that label; `graph=` searches one named graph's vectors.
`property_filters={"lang": "fr"}` keeps nodes that hold every given property value in the graph searched (a string, a
finite number or a boolean), and `node_ids=[...]` keeps only the nodes it names (4.9.0; `kg_KNN_VEC`,
`search_nodes_by_vector` and `IRISGraphOperators.kg_KNN_VEC`). Both are conditions of the one search statement, so
`k` counts only the nodes that pass: ask for the `k` you want rather than a wider `k` filtered afterwards. Every value
is bound as a parameter; an allow-list of more than 500 ids goes in as one JSON parameter, because IRIS refuses a
statement of 1,000 or more. On a large route with up to date table statistics IRIS reads the route's HNSW index and
tests the filters on its way; on a small or untuned table, or with a short `node_ids`, it scores the nodes that pass
exactly. A query vector of another width than the stored ones raises `ValueError` naming both widths; it is never
answered with no neighbours:

```python
try:
    engine.search_nodes_by_vector([1.0, 0.0, 0.0], k=3)
except ValueError as e:
    refused = str(e)
refused.split(",")[0]
# → 'query vector has 3 dimensions'
```

**Several models.** Vectors from another model, at another width, are stored under a `model_key`, which gives that
model (and graph) a table of its own:

```python
engine.store_embedding("carol", [0.0, 0.0, 1.0], model_key="toy3")
# → True
engine.embedding_count(model_key="toy3")
# → 1
[(node, round(score, 3)) for node, score in engine.search_nodes_by_vector([0.0, 0.0, 1.0], k=1, model_key="toy3")]
# → [('carol', 1.0)]
```

Each table records which model wrote it, and a writer that declares a different model at the same width is refused
with `EmbeddingIdentityConflict`, because vectors from two models at one width compare without error and rank
meaninglessly. `embed_nodes(model=...)` computes and stores vectors with a model you pass;
[Data formats](setup/DATA_FORMATS.md#7-embeddings) shows it.

---

## 8. Temporal edges

A temporal edge is an event between two nodes at a time (a message, a call, a metric sample), with a weight and
optional attributes. One pair can have any number of them. Timestamps are Unix seconds. The examples use
`T = 1_800_000_000` (2027-01-15 08:00 UTC), the start of one of the 5-minute buckets the aggregates are kept in.

```python
T = 1_800_000_000
engine.create_edge_temporal("alice", "MESSAGED", "bob", timestamp=T + 10, weight=1.0, attrs={"channel": "chat"})
# → True
written = engine.bulk_create_edges_temporal([
    {"s": "alice", "p": "MESSAGED", "o": "bob",   "ts": T + 70,  "w": 3.0},
    {"s": "alice", "p": "MESSAGED", "o": "carol", "ts": T + 400, "w": 2.0},
])
int(written), written.collisions
# → (2, 0)
```

Writing the same `(source, type, target, timestamp)` again changes nothing and is counted in `collisions`;
`mode="update"` overwrites instead.

A window, inclusive at both ends:

```python
[(e["o"], e["ts"] - T, e["w"]) for e in engine.get_edges_in_window("alice", "MESSAGED", T, T + 299)]
# → [('bob', 10, 1), ('bob', 70, 3)]
```

The weights written as `1.0` and `3.0` come back as the integers `1` and `3`: the temporal index keeps a weight as an
IRIS number, and IRIS keeps a whole number as an integer, so the `.0` is not stored. They compare equal to the floats
(`1 == 1.0`); call `float()` on `e["w"]` where the type matters. `iter_edges_in_window` answers the same. A plain
edge's `r.weight` is different: it reads back as written (§6, Shortest path).

```python
[type(e["w"]).__name__ for e in engine.get_edges_in_window("alice", "MESSAGED", T, T + 299)]
# → ['int', 'int']
```

`get_edges_in_window` returns at most about 35,000 edges and no attributes. `iter_edges_in_window` reads a window of
any size page by page, each edge with its attributes:

```python
[(e["ts"] - T, e["attrs"]) for e in engine.iter_edges_in_window(T, T + 59, source="alice", predicates=["MESSAGED"])]
# → [(10, {'channel': 'chat'})]
```

Aggregates are kept per 5-minute bucket as the edges are written, so a window of whole buckets costs the same however
many edges it holds. The answer is always exactly the window `[ts_start, ts_end]`: a bucket the window cuts is read
edge by edge, so an edge outside the window is never counted (before 4.6.0 every bucket the window touched counted
whole):

```python
engine.get_temporal_aggregate("alice", "MESSAGED", "count", T, T + 299)
# → 2
engine.get_temporal_aggregate("alice", "MESSAGED", "sum", T, T + 599)
# → 6.0
```

The metrics are `count`, `sum`, `avg`, `min` and `max`. `avg` is rounded to six decimal places on the server: the
mean of the weights 1, 2 and 5 is `2.666667`, not `8 / 3`. For the exact mean, divide `sum` by `count`. `get_bucket_groups(predicate, ts_start, ts_end)` answers
them for every source at once, over exactly the window too (from 4.6.0). `get_edge_velocity` and `find_burst_nodes` count recent
edges relative to now; pass `now_ts=` to anchor them to your data's time.

**Retention.** `purge_raw_before(ts)` deletes the raw edges older than `ts`, and the endpoint nodes that leaves with
no edge, label, property, document or embedding (4.7.0; `retire_bare_nodes=False` keeps them), and keeps the
aggregates:

```python
int(engine.purge_raw_before(T + 300))
# → 2
[(e["o"], e["ts"] - T) for e in engine.get_edges_in_window("alice", "MESSAGED", T, T + 599)]
# → [('carol', 400)]
engine.get_temporal_aggregate("alice", "MESSAGED", "count", T, T + 299)
# → 2
```

A purged bucket keeps only its aggregate, so a window that cuts it counts nothing of it; a window of whole buckets
still reads the aggregates.

A temporal write also asserts the plain edge for its `(source, type, target)`, so Cypher and the algorithms see that
the two nodes are connected; the purge removes that edge once none of its timestamps is left, unless an ordinary
write (`create_edge`, Cypher `CREATE`) asserted it too. `delete_edge_temporal(s, p, o, timestamp=...)` deletes one
event. Purging large volumes, and predicates that should not create plain edges at all, are covered in the
[Admin Guide](ADMIN_GUIDE.md).

**Inside your transaction** (4.7.2). `create_edge_temporal`, `bulk_create_edges_temporal` and `delete_edge_temporal` are a
transaction of IVG's own, nested in yours when you have one open (§3, "Writes inside your transaction"): your rollback
removes the edge from the temporal index (`^KG("tout")`, `"tin"`, `"edgeprop"`), its counts in the bucket and
aggregate stores that `get_temporal_aggregate`, `get_bucket_groups`, `get_edge_velocity` and `find_burst_nodes` read,
its plain edge, and its entry in the window readers; your commit keeps them. In 4.7.1 and before, with the driver's autocommit off
(`setAutoCommit(False)`) and no earlier write of yours, a rollback left the edge in `^KG("tout")` and `"tin"`, and after
any rollback the counts still counted it.
A write the server refuses part way (`GraphWriteError`) writes none of the batch, where 4.6.0 to 4.7.1 kept the edges
before the refused one. Two writers of the same source in the same 5-minute bucket take turns while either is in an
open transaction, since each changes that bucket's counts; the wait ends at the first writer's commit or rollback
(10 seconds at most, then the write raises). One call costs two more round trips to the server than before: a single
`create_edge_temporal` took 0.70 ms where it took 0.38 ms (IRIS 2026.3, same machine); a batch of 5,000 edges costs the
same per edge as before (0.13 ms), so load in batches.

---

## 9. The revision ledger

The ledger records the graph's history as numbered revisions. It is off until you enable it. A revision is made by
committing a `Changeset`, which applies completely or not at all.

```python
from iris_vector_graph.ledger import Changeset

genesis = engine.ledger.enable()
genesis.seq, genesis.kind
# → (1, 'genesis')

cs = Changeset(actor="app:onboarding", actor_type="ingest", message="new hire")
cs.create_node("frank", labels=["Person"], properties={"name": "Frank"})
cs.create_relationship("frank", "WORKS_AT", "acme")
result = engine.ledger.commit(cs)
result.revision.seq, result.replayed
# → (2, False)
engine.execute_cypher("MATCH (p:Person)-[:WORKS_AT]->(:Company) RETURN count(p) AS staff").rows
# → [[4]]
```

The genesis revision records the graph as it was when the ledger was enabled. History, differences, and a check that
replaying the revisions gives the current tables:

```python
[rev.kind for rev in engine.ledger.history(limit=10).revisions]
# → ['genesis', 'changeset']
changes = engine.ledger.diff(genesis.revision_id, result.revision.revision_id)
sorted({c.entity_kind for c in changes.entries})
# → ['node', 'rel']
```

Since 4.8.0 the same difference is also available in the terms a review decides in. `diff_report(from_id, to_id)`
groups each net change into exactly one of five groups, by what the item was in the first revision and what it is in the
second:

| Group        | In `from_id`       | In `to_id`                    |
| ------------ | ------------------ | ----------------------------- |
| `added`      | absent             | a value (`""` is a value)     |
| `changed`    | a value            | a different value             |
| `missing`    | a value            | absent                        |
| `unreadable` | a value, or absent | could not be read (see below) |
| `resolved`   | could not be read  | a value, or absent            |

```python
report = engine.ledger.diff_report(genesis.revision_id, result.revision.revision_id)
report.counts()                       # {'added': ..., 'changed': ..., 'missing': ..., 'unreadable': ..., 'resolved': ...}
for entry in report.added:            # a DiffEntry: entity_kind, entity_id, attr, before, after, graph
    print(entry.entity_kind, entry.entity_id, entry.attr, entry.before, entry.after)
print(report.to_text())               # one line per entry, for a person
```

Each entry is the `DiffEntry` that `diff()` returns, unchanged, and each group is in `diff()`'s order (nodes before
relationships, then entity id, attribute and graph). A relationship entry carries `rel_info` (subject, predicate, object
and graph), so a reviewer need not parse `before` and `after`. An item that could not be read is
`iris_vector_graph.ledger.state_root.UNREADABLE` on its side of the entry, and `{"unreadable": true}` on the wire; absent
is `None` (`null`), and the empty string stays `""`, so the three are never confused. An item that could not be read at
either end has no net change and is in no group. The lifecycle rule of `diff()` holds: a node deleted and created again
with the same id between the two revisions is `missing` and `added`, never `changed`.

`report.redacted` is how many records in the range a redaction (ADR-0013) removed. They contribute nothing, so a
report over a range that holds some may be incomplete by design, and `to_text()` says so. The report for the pair the
other way round is `report.inverse()` (`added` and `missing` swap, `changed` swaps its sides, `unreadable` and `resolved`
swap), and `diff_report(b, a)` returns the same. `report.to_wire()` is JSON-ready data and `report.to_json()` is its
canonical text (sorted keys, no spaces): the same pair of revisions gives the same bytes every time, and a revision
against itself gives five empty groups. An id the ledger does not hold raises `UnknownRevisionError` naming it; a report
is refused while a redaction runs (`RedactionInProgressError`). A report compares two revisions: to compare a revision
with the live tables, use `verify()`.

`engine.ledger.verify()` replays the revisions and compares the result with the current tables; `.result` is
`'equal'` when they agree. The plain edge a temporal write asserts (section 8) is derived from the temporal store and
is not governed by the ledger: neither the genesis nor `verify()` counts it (before 4.6.0 the genesis recorded it, and
`verify()` reported `'diverges'`):

```python
engine.ledger.verify().result
# → 'equal'
```

`verify()` reads every node by its graph (4.7.2). The same ID in the default graph and in a named graph is two nodes,
each with its own labels and properties, and a difference names its graph (`DiffEntry.graph`; `None` is the default
graph). A node that only a named graph holds, a copy deleted from one graph, and a node moved from one graph to
another outside the ledger each make `verify()` report `'diverges'`, and `verify(adopt=True)` records the difference in
the graph it is in. A ledger `commit` writes nodes, labels and properties in the default graph (it checks that the ID
exists in any graph first). The bare node row a relationship in a named graph needs for each endpoint (no label, no
property) belongs to that relationship, and `verify()` does not count it as a node of its own. Before 4.7.2 `verify()`
read the node tables without their graph, so the states above verified `'equal'`. A ledger enabled before 4.7.2
recorded every node with no graph: if your graph has nodes with labels or properties in named graphs, its first
`verify()` on 4.7.2 reports them, and `verify(adopt=True)` records them once.

Since 4.8.0 `verify()` also checks the history against itself. Every revision carries a chain hash (SHA-256 over the
previous revision's hash and the facts a redaction leaves in place: its position, kind, commit time, actor, actor type,
connection user, operation count and the digests of its records). `report.chain` says `intact`, `broken` or `unsealed`;
each failure in `report.chain.failures` names the revision (`seq`, `revision_id`) and, for a record, its `ordinal`, with
the value found and the one expected. The chain does not cover the random `revision_id`: a revision id is a handle,
not evidence, so when a reference must survive tampering, cite the `seq` and chain hash (the anchor below). A broken chain and a divergent store are two findings; `report.ok` is both:

```python
report = engine.ledger.verify()
report.result, report.chain.status, report.ok
# → ('equal', 'intact', True)
anchor = engine.ledger.anchor()               # keep this outside IVG
engine.ledger.verify(anchor=anchor).ok        # later: proves nothing was cut off or rewritten since
```

A ledger written before 4.8.0 has no chain. `engine.initialize_schema()`, the upgrade step, seals it: one revision of
kind `seal` (actor `system:ledger-seal`) that computes the hashes of the revisions already there, reported in setup's
status as `ledger_seal` (`initialize_schema(dry_run=True)` reports `would_seal` and writes nothing). A ledger setup has
not sealed (its classes were compiled another way, or it was disabled at setup) reports `chain.status == 'unsealed'`
until `engine.ledger.seal()`, or the first commit or redaction, which seals it in the same transaction. `seal()` on a
sealed ledger writes nothing. The chain is original from the seal on; `report.chain.sealed_through`
and `report.chain.original_from` say which span was hashed after the fact. A redaction (ADR-0013) changes no chain hash.
A ledger that has had a chain and has lost its head's entry is damaged, not unsealed: `verify()` reports
`missing_chain_hash`, and `commit`, `seal` and `redact` refuse it (`LedgerInconsistencyError`) and write nothing, because
a seal would compute a chain over the records as they are and vouch for them.

The history is append-only: no IVG interface edits, reorders or deletes a revision or a record (an `UPDATE`, a `DELETE`
and an object save or delete of a revision are refused), and the one exception is a redaction. A redaction changes no
chain hash and no record digest; it clears the free text (message, source, correlation id, idempotency key) of the
revisions it touched, and its own revision holds one record per touched revision, naming the seq and how many records
were tombstoned. A tombstone keeps its record's digest, so the chain cannot see one that no redaction wrote; `verify()`
holds each to those records and reports `report.redactions` (`ok`, `failures`, `tombstones`, `redaction_revisions`), which
`report.ok` needs. After a redaction `verify()` says the chain is intact and the store equal, and lists in
`report.roots.redacted` the revisions whose recorded root can no longer be recomputed: they are still covered by the chain,
so they are proven unaltered, and they are neither a pass nor a failure. The redaction revision records them too. What
IVG does not prevent but the chain finds (an administrator's `%NOTRIGGER` edit, a row inserted by SQL) is listed in
[docs/ledger-state-root.md](ledger-state-root.md). `restore_snapshot` refuses an archive that carries a ledger when the
database's own ledger has revisions (`LedgerHistoryExistsError`), because the restore writes the archive's records over
the ones there.
`verify()` raises `LedgerVerificationReadError` when it cannot read something it needs; it never reports `'equal'` for a
read that failed. The state root of a revision (`engine.ledger.state_root(revision_id)`) is a published construction you
can recompute from an export file without IVG: [docs/ledger-state-root.md](ledger-state-root.md).

Each revision also records the state root of the graph as it stands after it (`RevisionInfo.state_root`), inside the
chain hash and in the same transaction as the revision; a ledger's first revision records the root of the graph it
adopted. A recorded root is the replay's root or it is empty, never a guess: a ledger sealed by a build that recorded no
roots records none until `seal()` (or the next commit) builds the tree. `verify()` replays the records and compares, and
`report.roots` says what it found: `report.roots.status` is `ok`, `mismatch` or `none` (no root was recorded), with the
counts `checked` and `not_recorded`, the list `redacted` (revisions whose root a redaction made unrecomputable) and, for
a mismatch, `report.roots.failures`, each naming the revision (`seq`), the root the replay gives (`found`) and the one
recorded (`expected`). A root the replay cannot reproduce because a redaction removed content its state held is `redacted`, not
a mismatch, when a redaction revision names it (a record of kind `revision`, attribute `state_root`); it is a mismatch
when none does. `report.ok` needs the roots to hold as well. A commit costs about 10% more than without the root
(median, a 100-operation changeset; measured in [docs/ledger-state-root.md](ledger-state-root.md)).

A qualifier's number compares by value: a graph loaded with a qualifier of 0.8 verifies `'equal'` right after
`enable()` (the genesis stores the number as IRIS spells it, `.8`; 4.7.1 read it back as `0.8` and reported
`'diverges'`). A string `"0.8"` is a different value from the number 0.8, and a changed number is still a difference.

Inside a transaction you opened on the engine's connection, `commit` is part of it (4.7.0; "Writes inside your
transaction" in section 3 has the details). Your rollback takes the revision back, with its writes, and leaves no gap in
the chain: the next revision gets the next `seq` and the last kept revision as its parent. Until your transaction ends,
the ledger head stays locked, so another connection's `commit` waits and then raises `LedgerLockTimeoutError`.

- **Concurrency.** `Changeset(expected_head=engine.ledger.head().revision_id, ...)` makes `commit` raise
  `StaleHeadError`, writing nothing, if another writer committed first.
- **Retries.** Committing the same actor and operations again returns the first revision with `replayed=True`.
- **Recording the same state again.** Since 4.8.0 a changeset that changes nothing (every label, property, qualifier and
  relationship it states is already so, or it marks an item unreadable that already is, whatever the reason) creates no
  revision. `commit` returns `CommitResult(unchanged=True)` with `revision` the current head, `replayed=False`, and no
  `stmt_ids`; the head, the chain and the state roots stay exactly as they were, and a key you passed is not bound, so
  it is free for a later changeset that does change something. It is judged at commit, against the head at that
  moment: if another writer changed the graph first, the same changeset is a change and makes a revision. A changeset
  that changes some things and not others makes one revision holding the changes only. `expected_head` and a key that
  is already bound are decided first, as before (a stale `expected_head` still raises `StaleHeadError` for a changeset
  that would change nothing). `post_commit_properties` belong to a revision and are not written for an unchanged
  commit, and an observation (below) on it is discarded. `ledger.stats().unchanged_commits` (and `engine.status().ledger`)
  count these commits apart from `commits_ok`. Needs the 4.8.0 classes: run `initialize_schema()` once in each namespace.
- **Where a state was read from.** A changeset can say where the state it records was read: `Changeset(...,
observation={"instance": "plant-a", "connection": {"kind": "native-api", "endpoint": "plant-a-primary", "namespace":
"PROD"}, "read_ms": 1764000000000})` (or an `iris_vector_graph.ledger.Observation`). Each part is optional. `instance`
  is a label of up to 256 characters; `connection` is a flat object of at most 16 names, each value text or a number,
  whose JSON text (the compact form the ledger stores, quotes and separators counted) is at most 1,024 characters; `read_ms` is the time the caller read the state, in epoch milliseconds. They come
  back as `revision.observation` from `commit`, `head`, `get_revision` and `history`, and are `None` for a revision
  without one: nothing is taken from the committing connection (`conn_user` says that). `history(instance="plant-a")`
  returns the revisions that name it, in sequence order, filtered in the query. The read time orders nothing: history
  and as-of reads use the commit time the ledger assigned. The observation is metadata, like `message`: it is not
  chained, not graph state, not in `diff` and not in the state root, and a retry with the same key keeps the first
  commit's. A redaction clears it from each revision it touches, with that revision's message, source, correlation id
  and key. **A connection descriptor never holds a credential**: a name such as `password`, `token`, `secret`,
  `api_key` or `authorization`, or a value that has the shape of one (`user:password@host`, `pwd=...`, a bearer header,
  a JSON web token, a cloud key id, a private key block, a long opaque key), raises `ObservationCredentialError` from
  `commit` before anything is sent, and the full rule is the docstring of `iris_vector_graph.ledger.observation`. The
  instance label is held to the same rule. The server holds the same rule and the same limits (`Graph.KG.Ledger`), so
  a commit sent to `Graph.KG.Ledger.Commit` without the library is refused whole, with `observation_credential` or
  `invalid_observation`, and nothing is written; a descriptor that is too long is refused, never cut. `iris_vector_graph.ledger.observation.prov_lines(revision_iri, obs)` gives
  the triples the PROV-O export of revisions adds for an observation: `ivg:instance`, `ivg:readAtTime`,
  `ivg:connectionKind` and `ivg:connectionEndpoint`, never the rest of the descriptor. Needs the 4.8.0 classes: run
  `initialize_schema()` once in each namespace (the revision table gains three columns and one index).
- **Missing endpoints.** A relationship whose endpoint does not exist fails the commit with `NodeNotFoundError`;
  `Changeset(auto_stub_missing_nodes=True)` creates the missing nodes instead.
- **Could not look.** When a source could not be read, say so instead of leaving the item out or writing an empty
  value: `cs.mark_property_unreadable(node_id, key, reason, detail=None)`, and the same for
  `mark_labels_unreadable`, `mark_node_unreadable`, `mark_relationship_unreadable(source, type, target, reason)` and
  `mark_qualifier_unreadable(ref, key, reason)`. `reason` is `error`, `timeout`, `refused` or `unavailable`
  (`iris_vector_graph.ledger.UNREADABLE_REASONS`); `detail` is free text for a person. The chain covers the detail, and a redacted record keeps its digest, so a
  short detail can be confirmed by guessing: never put a secret or personal data in it. The reconstruction holds the
  item as `iris_vector_graph.ledger.state_root.UNREADABLE`, never as absent and never as `""`, and the state root tells
  the three apart; two items that could not be read for different reasons have the same root, because the reason is
  not state (the reason and the detail are in the record, which the chain covers). A plain read of the live tables
  shows the item as absent, since they hold values only; `ledger.unreadable_items()` lists what is unreadable now, with
  the revision that marked it. A later `set_property`, `remove_property`, `upsert_node` (which resolves a node or a
  label set), `create_relationship`, `delete_relationship`, `set_qualifier` or `remove_qualifier` on the item resolves
  it, and the record says so (`prior_unreadable`); history keeps the mark. Marking an item that is already unreadable
  records nothing. A node with live relationships cannot be marked. A node that could not be read can still be written
  to: a `set_property`, an `add_label` or a relationship that ends at it is recorded and kept (the tables get the
  node's row for it, and a relationship's row goes with its last relationship), and the node stays unreadable, so a
  read that depends on it still fails naming it; `upsert_node` ends the unreadable state and keeps what was recorded,
  overwriting only the values it names, and `delete_node` makes it absent. Marking the node again discards what it
  held. Its state root carries both (`docs/ledger-state-root.md`, vectors 12 and 13), and the export writes the known
  labels and properties on its `"unreadable":true` line. `verify()` reports `equal` when the store shows an
  unreadable item as absent, and a divergence when it holds a value there. `mark_unreadable` needs the 4.8.0 classes:
  run `initialize_schema()` once in each namespace. Not covered: redaction of a record that names a relationship that
  could not be read. A read as of a revision that depends on an unreadable item fails and names it (below).
- **Reading the past.** `ledger.reconstruct(revision_id)` returns the graph as of a revision, and
  `ledger.export_reconstruction(revision_id, path)` writes it as NDJSON for `import_graph_ndjson`.
- **Reading the graph as of a revision or a time.** `engine.execute_cypher(query, as_of=...)` answers a read from the
  graph as it stood, and `result.as_of` says which revision served it. `as_of` is a revision id (`str`), a `seq`
  (`int`), a timezone-aware `datetime`, or an `AsOf` (`AsOf.revision(id)`, `AsOf.seq(n)`,
  `AsOf.time("2026-11-29T12:00:00Z")`). A time given as text needs `AsOf.time`, because a bare string is a revision
  id; a time without a zone is refused, not guessed. A time is transaction time, the commit time the ledger assigned:
  it is served by the revision just before the first revision, in sequence order, committed after that time, so a
  clock that ran backwards changes nothing. A time before the genesis commit raises `NoGraphYetError`, a time after
  the head is served by the head, and a revision id or `seq` the ledger does not hold raises `UnknownRevisionError`.

```python
from iris_vector_graph.ledger import AsOf

people = "MATCH (p:Person) RETURN count(p) AS people"
then = engine.execute_cypher(people, as_of=genesis.revision_id)
now = engine.execute_cypher(people, as_of=AsOf.seq(result.revision.seq))
then.rows, now.rows
# → ([[5]], [[6]])
now.as_of.revision_id == result.revision.revision_id, now.as_of.selector
# → (True, 'seq')
```

The query reads nodes only on purpose: an earlier section of this guide made temporal edges in this namespace, and a
statement that reads relationships is refused while the namespace holds one (see "Temporal edges" below).

- **What an as-of read answers from.** The revision's reconstruction, never the live graph. It is loaded into four SQL
  global temporary tables (`IVGASOF1.nodes`, `rdf_labels`, `rdf_props` and `rdf_edges`), whose rows only the reading
  connection sees and which are empty again when the call returns, and the statement is translated and run as every
  read is, so it gives the rows the same statement gives on the graph as it stood. The live tables, `^KG`, the head,
  the history and the staleness signal are not touched.
  The first as-of read in a namespace creates the four tables; where the users who read may not create tables, run
  `engine.ledger.prepare_as_of()` once as one who may (it writes: it creates them). The reconstruction is bounded
  (spec 213, 250,000 entities unless `enable(recon_bound=...)` said otherwise): a graph over it raises
  `AsOfTooLargeError` with the bound and the largest size the replay reached (a count of its entities), and is never read
  truncated. Each call loads the whole
  reconstruction, about 150,000 rows a second, so reading one revision many times costs more than reading it once.
- **What an as-of read refuses.** It runs one read statement. A statement with `CREATE`, `MERGE`, `SET`, `DELETE`,
  `REMOVE` or `FOREACH` raises `AsOfWriteRefusedError` (a `PermissionError`) before anything is read or written.
  `AsOfUnsupportedError` names what a reconstruction cannot answer: a `CALL` of a procedure (procedures run in the
  engine over the live graph, and the scratch tables are not theirs to read), a shortest-path pattern or a `DISTINCT`
  aggregate over a variable-length walk (the engine walks the live adjacency indexes for them), a label mapped to a
  SQL table, and anything whose translated SQL would name a live table. A variable-length pattern (`*1..3`, `*`,
  `*2`, in either direction, optional, with a path variable) is answered: SQL expands it over the reconstruction. It
  is never answered from the live graph instead.
- **Temporal edges.** A temporal edge is read at event time from the temporal store, and a temporal write creates no
  revision, so the ledger never holds one. A statement that reads any relationship (`r.ts`, `r['ts']`,
  `properties(r)`, `count(r)`, a bare pattern, `EXISTS`, a pattern comprehension) raises `AsOfUnsupportedError` when
  the namespace holds a temporal edge, because its answer would leave the edge out and call that the graph as of the
  revision. A statement that reads nodes only is answered. `engine.has_temporal_edges()` says whether the namespace
  holds one. `ledger.resolve_as_of(at)` names the serving revision without reading
  it, and `ledger.read_as_of(at)` returns the reconstructed `GraphState` and the same description.
- **Redaction and unreadable items.** Content a redaction removed is absent, as in `reconstruct`, and
  `result.as_of.redaction_touched` and `redacted_seqs` say that a redaction touched revisions at or before the one
  served. If the answer depends on an item the ledger recorded as unreadable, the read raises `AsOfUnreadableError`
  naming it, and never answers with fewer rows as though it were absent: a property or a label set is depended on by
  any statement that reads that key or a label (or the whole node); a node or a relationship that could not be read is
  depended on by any statement that matches nodes or relationships, unless every node is pinned by `{id: 'x'}`. The
  rule errs toward refusing. `unreadable="marker"` returns `iris_vector_graph.ledger.state_root.UNREADABLE` where the
  item was (a label set reads as `[UNREADABLE]`; a node or relationship that could not be read at all is counted, with
  no labels, properties or qualifiers), and `result.as_of.unreadable_depended_on` lists what the statement read.
  A read that does not touch the item runs, and `result.as_of.unreadable_items` lists what the revision could not read.
- **What the ledger does not hold.** A property's value and a qualifier are text in the ledger, so a qualifier reads
  as a number, a boolean or JSON when its text is one, and a string otherwise. The ledger does not record a node's
  `id` property: read it with `id(n)` or `{id: 'x'}`, since `n.id` is absent as of a revision for a node whose
  `id` property only the live tables hold. Embeddings and the temporal graph are not in the ledger.
- **History as provenance.** `ledger.export_prov(path)` writes who changed what, when and why as W3C PROV-O
  (section 10).
- **Writes outside the ledger.** `create_node`, `create_edge` and the other methods still work with the ledger on.
  Their writes are not recorded, and `verify()` reports them (`verify(adopt=True)` records them). Strict mode refuses
  them instead:

```python
from iris_vector_graph.ledger import LedgerStrictModeError

engine.ledger.set_strict(True)
try:
    engine.create_node("bypass")
except LedgerStrictModeError:
    bypass_refused = True
engine.ledger.set_strict(False)
bypass_refused
# → True
```

- **Erased tenants.** After a tenant's rows are erased, `ledger.redact(...)` removes their content from the history
  and keeps the history verifiable ([ADR-0013](adr/0013-redaction-removes-content-from-history.md)).
- **Counters.** `engine.ledger.stats()`, `engine.status().ledger`, and a metrics hook for Prometheus
  ([ledger-prometheus-hook.md](ledger-prometheus-hook.md)).

A temporal edge can be part of a changeset too (`cs.create_temporal_edge(...)`), committed in the same transaction as
the structural operations.

### Shapes: a commit that breaks a shape is rejected

A ledger can hold SHACL shapes (the [SHACL validation](SEMANTIC_LAYER.md#shacl-validation) syntax and IRIs), and once it
holds one, a changeset is checked against them before it is recorded. A changeset that would leave the graph breaking a
shape is refused, nothing is written, and the error names every violation. This needs `pyshacl` and `rdflib` (the
`[rdf]` extra); with a shape registered and no validator installed, every commit is refused as `could not validate`
(`ValidatorNotInstalledError`), never recorded unchecked.

<!-- doc-test: skip reason="needs the [rdf] extra; shown for the shape of the calls and the errors" -->

```python
from iris_vector_graph.ledger import Changeset, ShapeViolationError

shape = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:TEdge a sh:NodeShape ;
    sh:targetSubjectsOf ivg:T ;
    sh:class ivg:A ;
    sh:property [ sh:path ivg:T ; sh:class ivg:B ] .
"""
registration = engine.ledger.register_shape("edges", shape)   # a revision of its own
registration.existing_violations                              # what the graph already breaks, if anything

cs = Changeset(actor="app:ingest", actor_type="ingest")
cs.create_node("a", labels=["A"])
cs.create_node("b", labels=["Wrong"])
cs.create_relationship("a", "T", "b")
try:
    engine.ledger.commit(cs)
except ShapeViolationError as e:
    [(v.shape_name, v.focus, v.value, v.operation_index) for v in e.report.violations]
```

- **Shapes are records of the ledger.** `register_shape(name, shape, allow_unreadable=False, hierarchy_graphs=None)`,
  `remove_shape(name)` and
  `ledger.shapes(at=None)` (the set in force now, or at a revision) are changes to the ledger's own state, so they have
  a revision, are read as of any revision, and are covered by `verify()`. They are stored as nodes labelled `IvgShape`
  with ids `ivg:shape:<name>`: they appear in the live graph, and editing one directly instead of through
  `register_shape` is not checked at registration (a shape the validator cannot load then fails every later commit
  closed, as `could not validate`). `ShapeSet.digest` is the SHA-256 of the set (name, text hash and allowance of each,
  and its hierarchy graphs when it was registered with them, sorted by name); it is `None` for an empty set. A shape too large for one record (60,000 characters) is refused.
- **What is checked.** The changeset is applied to a projection of the entities it reaches: the nodes it touches, the
  nodes one relationship away from them in either direction (so a change to one end of a relationship is checked
  against the shapes that name the other end), and the nodes the shapes' targets select among those. A touched
  entity's violations always refuse the commit. A violation on an entity that is only tied to one is refused only when
  the changeset introduced it, so content that already broke a shape does not block unrelated changes. A violation
  that a later operation of the same changeset repairs is not one: only the end state is checked, and `operation_index`
  on a violation is the last operation of the changeset that named its focus (else one that named an entity tied to it). A violation of severity `Warning` or `Info` does not
  refuse; it comes back in `result.validation.warnings`.
- **Subclasses.** When a shape uses `sh:targetClass` or `sh:class`, the `rdfs:subClassOf` edges of every graph are
  read with the scope (one indexed read), so a shape on `Employee` checks a node labelled `Technician` when the graph
  says `Technician` is a subclass of `Employee`, however many steps away. By default the hierarchy is read from every
  graph, and the limit counts the edges of all graphs together. To read it from some graphs only, register the shape
  with them: `register_shape("emp", shape, hierarchy_graphs=["onto"])` (graph ids, `""` for the default graph). Then
  the commits are checked against the `rdfs:subClassOf` edges of `onto` alone: an edge in another graph, read with the
  scope or written by the changeset, makes no node a target of the shape and no class acceptable to `sh:class`, and
  `ledger.shape_hierarchy_limit` counts the edges of `onto` only. Each shape keeps its own graphs, and shapes
  registered with different ones are checked separately. The graphs are recorded with the shape, so they are part of
  `ShapeSet.digest` and of what `validated_against` returns; registering the same text with other graphs is a new
  revision, and `ledger.shapes().get("emp").hierarchy_graphs` reads them back. The look at existing content at
  registration reads the same graphs. The changeset's own operations on those
  edges are applied first. Labels and class nodes meet by IRI (see
  [A shape on a class applies to its subclasses](SEMANTIC_LAYER.md#a-shape-on-a-class-applies-to-its-subclasses)).
  A changeset that adds an `rdfs:subClassOf` edge is checked on the entities it reaches, not on every node of the
  class it moves (see [Known issues](KNOWN_ISSUES.md)).
- **The shape set recorded with a commit.** A commit that was checked records the digest of the set it was checked
  against: `ledger.validated_against(revision_id)` returns it, or `None` for a revision made with no shape in force and
  for the system's own revisions. The digest is written in the commit's transaction, and the commit is pinned to the
  head it was checked against (`expected_head`), so a writer that loses a race is refused as stale, re-read, and
  checked again against the head that won; a check made at an older head is never what is recorded. The retry is
  bounded (3 attempts), then `StaleHeadError`; a changeset that pins `expected_head` itself is not retried and gets
  `StaleHeadError` at once. A commit inside your own transaction rolls back with it, shape check
  and digest included.
- **Could not validate is not valid.** A check that cannot be made raises `CouldNotValidateError` (never a
  `ShapeViolationError`, never a pass), with a `reason`: `validator_not_installed`, `read_failed` (the live tables
  or the registered shapes could not be read), `malformed_shape` (the validator cannot load a shape), `validator_error`
  (the validator failed for another reason), `scope_too_large` (more than `ledger.shape_scope_limit` nodes, 20,000 by
  default, would have to be read), `hierarchy_too_large` (more than `ledger.shape_hierarchy_limit` `rdfs:subClassOf`
  edges, 10,000 by default, for a shape that follows classes), `unresolved_reference` (a relationship named only by
  a statement id, which the gate cannot resolve) or `unreadable`. The last is the ledger's own "could not look" (see `mark_*_unreadable`
  above): a shape that needs an item recorded as unreadable cannot be shown satisfied, so a commit that depends on
  it is refused naming the item (`e.items`), unless the shape was registered with `allow_unreadable=True`, which
  says an unreadable item counts as satisfying that shape. The allowance is part of the shape's record and of its
  digest, and is per shape.
- **The system's own revisions are not gated.** An adoption (`verify(adopt=True)`) records what the tables already
  hold and is never refused; when that content breaks a shape, the adoption's `source["shape_check"]` carries the
  violations and the digest, and when the check could not be made it says so. A genesis, seal and redaction are not
  checked, and a shape's own registration is not checked against itself.
- **Cost.** With no shape registered a commit makes one indexed probe (0.16 ms measured on a scratch namespace; median
  commit 1.18 ms with the probe, 0.99 ms without). With shapes the commit reads the touched entities and their
  neighbours, and costs what pyshacl costs on that projection.

---

## 10. Export and snapshots

`import_graph_ndjson` reads IVG's NDJSON format (the format is in [Data formats](setup/DATA_FORMATS.md#3-ndjson)).
With `graph=` it imports into one named graph:

```python
with open("contractors.ndjson", "w") as f:
    f.write(json.dumps({"kind": "node", "id": "gina", "labels": ["Person"], "properties": {"name": "Gina"}}) + "\n")
    f.write(json.dumps({"kind": "node", "id": "hank", "labels": ["Person"], "properties": {"name": "Hank"}}) + "\n")
    f.write(json.dumps({"kind": "edge", "source": "gina", "predicate": "KNOWS", "target": "hank"}) + "\n")

engine.import_graph_ndjson("contractors.ndjson", graph="contractors")
# → {'nodes': 2, 'edges': 1, 'temporal_edges': 0, 'skipped': 0}
engine.list_graphs()
# → ['contractors']
```

A snapshot is a ZIP archive of every graph's rows and globals. `restore_snapshot` empties the namespace's graphs and
loads the archive; `merge=True` adds to what is there instead. `save_snapshot` reads every IVG table and global, so a
login that cannot read one of them gets an error naming it, and no archive.

```python
saved = engine.save_snapshot("people.zip", layers=["sql"])
saved["tables"]["Graph_KG.nodes"]
# → 9
engine.restore_snapshot("people.zip")["failed_rows"]
# → {}
engine.node_count(), engine.node_count(graph="contractors")
# → (7, 2)
```

The nine nodes are the six from section 2, Frank from the ledger, and Gina and Hank. `node_count()` and
`edge_count()` count one graph, the default graph unless you pass `graph=`, so Gina and Hank count in
`"contractors"`.
This namespace has a ledger with revisions (section 9), so the archive is taken with `layers=["sql"]`: the graph
tables and no globals, so no ledger. An archive with the ledger (the default, both layers) is refused by
`restore_snapshot` with `LedgerHistoryExistsError` when the database's ledger already holds revisions, because
restoring it would rewrite that history; nothing is erased or written. Restore it into a namespace whose ledger is
empty, or take the archive without its ledger as here.
`IRISGraphEngine.snapshot_info(path)` reads an archive's contents without a connection.

`export_graph_ndjson` writes the default graph as NDJSON, its nodes and then its edges, in the format
`import_graph_ndjson` reads:

```python
engine.export_graph_ndjson("graph.ndjson")
# → {'nodes': 7, 'edges': 9}
```

The seven nodes are the six from section 2 and Frank; the nine edges are the eight from section 2 and Frank's
`WORKS_AT`. It writes neither the `contractors` graph, where Gina and Hank are, nor temporal edges;
`export_temporal_edges_ndjson(path)` writes those. RDF export (`export_rdf`, Turtle, N-Triples,
N-Quads, JSON-LD) is in the [Semantic Layer guide](SEMANTIC_LAYER.md).

`ledger.export_reconstruction(revision_id, path)` (section 9) writes the graph as of a revision, in a form a
version-control system can diff: two ledgers that hold the same graph write the same bytes, however many revisions
built it and in whatever order the operations ran. The first line is a header,
`{"format":"ivg-ledger-export","type":"header","version":1}`. Then come the nodes by id, and the relationships by
subject, predicate, object, graph (the default graph first) and qualifiers, in Unicode code point order. Every line
has sorted keys and non-ASCII text as it is, the file is UTF-8, and each line ends in `\n` on every operating system.
The file holds a graph, not its history, so it has no revision id, time or actor. A relationship line has no
`stmt_id` (the ledger's own counter, which differs between ledgers): a relationship is identified by its subject,
predicate, object and graph. The summary's `nodes` and `rels` leave the header out. `import_graph_ndjson` reads the
file, and reads the files older IVG wrote, which have no header and a `stmt_id` on each relationship. A header whose
version it does not know, or a header of another format, raises `ValueError`, naming it, before it writes anything.
A graph that holds an item that could not be read (see "Could not look" above) writes version 2, with
`{"unreadable":true}` where the value, the label set, the node or the relationship would be; `import_graph_ndjson`
reads version 1 only and refuses a version 2 file the same way, because the tables cannot hold "could not be read".
A graph with no such item still writes version 1. The line shapes are in
[Data formats](setup/DATA_FORMATS.md#3-ndjson).

`ledger.export_prov(path)` writes the ledger's history, not a graph, as W3C PROV-O: who changed the graph, when, with
what message, and which nodes and relationships each revision created, deleted or changed. It only reads. It returns
the counts:

```python
summary = engine.ledger.export_prov("history.nt")
summary.revisions == len(engine.ledger.history(limit=1000).revisions)
# → True
```

`summary` also has `entities` (the nodes and relationships named) and `triples`. `since` and `until` are revision ids
that bound the range, both inclusive; `nodes` is one node id or a list, and keeps the revisions that created,
deleted or changed one of them, or a relationship with one of them as an endpoint, and exports those entities from
them. `format="turtle"` writes a readable copy (it needs the `[rdf]` extra and promises no layout). A `since` or
`until` that is not a revision, `since` after `until`, an empty `nodes` list and an unknown `format` raise
`ValueError` naming the argument, and nothing is written. A redaction that has not finished raises
`RedactionInProgressError`, as the other ledger readers do.

| Ledger                                        | PROV-O                                                                                                                                                                                                                                                                                                                           |
| --------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| a revision                                    | `prov:Activity` `urn:ivg:revision:<revision_id>`, with `prov:startedAtTime` and `prov:endedAtTime` (both the commit time: `xsd:dateTime`, UTC, milliseconds), `ivg:seq`, `ivg:opCount`, `ivg:kind`                                                                                                                               |
| its actor                                     | `prov:Agent` `urn:ivg:agent:<actor_type>:<actor>` (each part percent-encoded), linked by `prov:wasAssociatedWith`, with `ivg:actorType`. The connection user is not exported                                                                                                                                                     |
| message, source, correlation id, key          | `ivg:message`, `ivg:source` (the JSON text, keys sorted), `ivg:correlationId`, `ivg:idempotencyKey`, each when present                                                                                                                                                                                                           |
| its observation (spec 265)                    | `ivg:instance` (the label), `ivg:readAtTime` (`xsd:dateTime`, UTC, milliseconds), `ivg:connectionKind` and `ivg:connectionEndpoint` (the descriptor's `kind` and `endpoint`; nothing else of it, and a value that looks like a credential is left out), each when the revision holds it; none for a revision with no observation |
| a revision whose content a redaction cleared  | `ivg:redacted true`, none of the four above and no observation                                                                                                                                                                                                                                                                   |
| a node a revision created, or deleted         | `prov:Entity` `urn:ivg:entity/<node_id>` (the IRI `prov_export` gives it), `prov:wasGeneratedBy`, or `prov:wasInvalidatedBy`, the revision                                                                                                                                                                                       |
| a relationship it created, or deleted         | `prov:Entity` `urn:ivg:rel:<s>:<p>:<o>:<graph>` (each part percent-encoded, the graph empty for the default graph), linked the same way. The ledger's statement counter is never exported                                                                                                                                        |
| a label, property or qualifier it changed     | `prov:wasInfluencedBy` the revision. No value, label or qualifier value is exported                                                                                                                                                                                                                                              |
| a record that redaction replaced by tombstone | nothing: no entity and no link                                                                                                                                                                                                                                                                                                   |

`ivg:` is `urn:ivg:vocab/`. A node or relationship created together with its labels, properties or qualifiers is
linked twice to that revision, once as generated and once as influenced. Because no value is exported, the file cannot
show content that a redaction later removes; a revision whose records were redacted stays in the file, so the history's
shape is kept, and says so with `ivg:redacted true` in place of its free text (see
[ADR-0013](adr/0013-redaction-removes-content-from-history.md)). A qualifier change in a revision after the one that
created the relationship names the relationship from that earlier create record, read from the history before the range.

The default, `format="nt"`, is sorted N-Triples and is the contract: UTF-8, `\n` on every operating system, one triple
per line, the lines in Unicode code point order, no blank nodes, no duplicates, no header, one `\n` at the end, and no
`rdflib` needed. The same ledger gives the same bytes. Two ledgers built separately differ in each revision's id and
commit time (the ledger assigns both), and in nothing else, when they hold the same history. An empty ledger writes an
empty file.

```text
<urn:ivg:entity/pump-7> <http://www.w3.org/ns/prov#wasGeneratedBy> <urn:ivg:revision:2c1b9b7a5d0d4a7a8f0e6c5d9a1f3e44> .
<urn:ivg:revision:2c1b9b7a5d0d4a7a8f0e6c5d9a1f3e44> <http://www.w3.org/ns/prov#wasAssociatedWith> <urn:ivg:agent:ingest:etl-bot> .
```

The ledger's PROV-O export and `prov_export` (temporal edges, [Semantic Layer guide](SEMANTIC_LAYER.md)) are separate;
`prov_export` is unchanged.

---

## 11. More

**FHIR.** In a namespace that holds an InterSystems FHIR repository, `fhir_graph_register()` reads the repository as
a named graph, one node per resource and one edge per reference, and `fhir_concept_ppr` ranks patients around a
concept. In a namespace without a repository it raises.

<!-- doc-test: skip reason="needs an InterSystems FHIR repository in the namespace" -->

```python
reg = engine.fhir_graph_register()
engine.fhir_graph_rebuild(reg["graph_id"])
```

The model, the sync task and the reports are in [FHIR graph](FHIR_GRAPH.md).

- **RDF, SHACL and PROV-O.** Export to RDF, validate against SHACL shapes, temporal edges as PROV-O:
  [Semantic Layer](SEMANTIC_LAYER.md).
- **Bolt and HTTP.** A neo4j-driver compatible Bolt server and a REST API: [Admin API](ADMIN_API.md).
- **Status.** `engine.status()` reports the namespace's IVG Schema, row counts, the adjacency globals and what
  answers traversals; `engine.status().report()` prints it. Its counts are every graph's together (the report's
  `Graph:` line says `in every graph`), while `node_count()` and `edge_count()` count the default graph, or the one
  named by `graph=`; with a named graph that has nodes the two differ.

---

## Quick reference

| Task                  | Code                                                                  |
| --------------------- | --------------------------------------------------------------------- |
| Set up a namespace    | `engine.initialize_schema()`                                          |
| Add a node            | `engine.create_node("id", labels=[...], properties={...})`            |
| Add an edge           | `engine.create_edge("src", "TYPE", "dst", qualifiers={...})`          |
| Add many              | `engine.bulk_create_nodes([...])`, `engine.bulk_create_edges([...])`  |
| Query                 | `engine.execute_cypher("MATCH ... RETURN ...", {"param": value})`     |
| Read a node           | `engine.get_node("id")`                                               |
| Named graph           | `graph="name"` on writes; `USE GRAPH 'name'` in Cypher                |
| Erase a graph         | `engine.erase_graph("name")`                                          |
| Rebuild `^NKG`        | `engine.sync()`                                                       |
| PageRank              | `engine.kg_PAGERANK()`                                                |
| Personalized PageRank | `engine.kg_PERSONALIZED_PAGERANK(["seed"], graph=None)`               |
| Shortest path         | `MATCH p = shortestPath((a {node_id: $a})-[*]->(b {node_id: $b}))`    |
| Text search           | `engine.bm25_build(name, ["prop"])`, `engine.bm25_search(name, text)` |
| Vector search         | `engine.store_embeddings([...])`, `engine.search_nodes_by_vector(v)`  |
| Temporal edge         | `engine.create_edge_temporal(s, p, o, timestamp=ts, weight=w)`        |
| Temporal window       | `engine.get_edges_in_window(s, p, start, end)`                        |
| Ledger commit         | `engine.ledger.enable()`, `engine.ledger.commit(changeset)`           |
| Snapshot              | `engine.save_snapshot(path)`, `engine.restore_snapshot(path)`         |
| Status                | `engine.status().report()`                                            |
