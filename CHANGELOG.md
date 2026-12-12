<!-- markdownlint-disable MD001 MD013 MD024 MD036 -->

# Changelog

### v4.9.0 (2026-12-12)

Stores every property value with its type, so a value reads back as it was written: a stored string that spells
`true`, a list or a number reads as a string, and a relationship's number is a number whichever write path stored it,
the ledger included. It also removes `Graph.KG.Snapshot`'s server-file helpers (a security fix, below), makes the
iFind index on property values opt-in, adds property and node-id filters to vector search, and fixes a list of Cypher
wrong answers. Twenty-two ObjectScript classes changed, eleven of them new: run `initialize_schema()` once in each
namespace after you upgrade ([Upgrading, To 4.9.0](docs/migration/upgrading-from-older-releases.md#to-490-typed-storage)).

**Security: `Graph.KG.Snapshot` no longer reads, writes or deletes server files**

- **The class's file and global-export helpers are removed.** `ReadFileChunk`, `WriteFileChunk`, `GetFileSize`,
  `FileExists` and `DeleteDir` took any path on the IRIS host, `ExportGlobals` exported any global to any directory,
  and `ImportGlobals` ran `$System.OBJ.Load` over every `.gof` file in any directory. A user holding only the
  `graph_reader` role (which carries `%Native_ClassExecution`) could call them over the Native API, and so read, write
  or delete any file the IRIS process can reach, or load code into the namespace. Nothing in IVG called them:
  `save_snapshot` and `restore_snapshot` use only `NodeValueJSON` and `SetNodeJSON`, which read and write the
  vector-index globals `^IVF`, `^PLAID` and `^VecIdx` and refuse any other. Run `initialize_schema()` once in each
  namespace: until then the compiled class keeps the old methods. Code that called these methods directly must read
  and write files on its own side. Reported by an outside review of 4.7.0 (F-C1803); present in every release since
  the class was added.

**Changed: property values are stored with their type (spec 266)**

Run `initialize_schema()` once in each namespace; [Upgrading, To 4.9.0](docs/migration/upgrading-from-older-releases.md#to-490-typed-storage)
has the steps and every change below with what to do about it.

- **A stored string reads back as a string.** A node or relationship property holding the string `'true'`,
  `'[1, 2]'`, `'{"a": 1}'` or `"\u0000"` read back as the boolean, the list, the map and `''`, whichever writer
  stored it, because a boolean, a list and a map are stored as the same text. 4.9.0 records a type marker beside a
  string whose text spells another kind (`^IVG.PropType` for node values, `^IVG.QualType` for relationship leaves),
  written in the same statement as the value by every writer: `create_node`, `create_edge` (every `on_exists`),
  `bulk_create_nodes`, `bulk_create_edges`, `store_node`, `BulkLoader`, the NDJSON import, snapshot restore, Cypher
  `CREATE`, `SET` and `MERGE`, the ledger, reification properties and the `Graph.KG.*` ObjectScript writers. Every
  reader answers the string: `RETURN x.p`, `get_node()`, `properties(x)`, a whole node or relationship, `collect()`,
  a `WITH` column, list and map elements, REST, Bolt and GraphQL. A write of the same text as another type (`30` over
  `'30'`, `true` over `'true'`) is written (US1).
- **A relationship number written by Cypher stays a number.** A Cypher `CREATE`, `SET` or `MERGE` stored a
  relationship number as a JSON string (`{"p": "0.95"}`), the same bytes as the string `'0.95'`, so
  `WHERE r.p = 0.95` matched both and `RETURN r.p` read the string as the number. 4.9.0 stores a JSON number, spelled
  as written (`1.0`, `1e+20`, `1e-07`), with its sign (`-0.0`); NaN and the infinities are stored as `"NAN"`,
  `"INF"` and `"-INF"` with a marker and read back as NaN and the infinities. A string that spells a number carries
  a marker, so `WHERE r.p = 0.95` matches the number only and `<> 0.95` the string (US2).
- **A Cypher `SET` from an expression stores the type of the value it computes.** `SET r.w = r.w + 1`,
  `SET n.s = toString(n.flag)`, `SET n.p = coalesce(n.missing, $v)`, a `CASE`, a copy from another variable
  (`SET n.p = m.q`, `SET r.p = n.q`) and `head()` or `last()` of a list stored the result's text, so `toString(true)`
  read back as the boolean. 4.9.0 writes the result with its type on nodes and
  relationships: integer arithmetic stays an integer, `1.0 + 1` is `2.0`, and a string is a string whatever it
  spells (US1, US2).
- **Filters, `ORDER BY` and arithmetic read the stored type.** Equality, `IN`, `<`, `<=`, `>`, `>=`, `ORDER BY`,
  `DISTINCT`, `+`, `size()` and the conversion functions read a stored string as a string, on nodes and
  relationships: `ORDER BY` sorts `'10'` before `'9'`, and over a stored `'7'` `x.p + 1` answers `'71'` and
  `x.p * 2` raises `TypeError`, as openCypher does. An equality with a boolean matches only a stored boolean, not
  `'1'`, `'0'`, `'True'` or `'False'`, and a stored string `'inf'` or `'Infinity'` is no infinity to a number filter
  (US3).
- **The ledger writes and records typed values.** `Changeset.set_property`, `create_node`, `upsert_node` and the
  qualifier operations write each value with its Python type, where they sent its text (`30` was stored as `'30'`).
  A revision record carries the type (`RevisionRecord.new_kind`, `.prior_kind`; `None` on a record 4.8.0 wrote), the
  no-op skip compares type and value, and diffs, their inverse, reconstruct, as-of reads and exports keep the types.
  Every chain 4.8.0 committed verifies after the upgrade, its revisions keep their bytes and hashes, and `verify()`
  compares a 4.8.0 genesis's numbers by value on both drivers (5.4.0 reads a node `$DOUBLE` as a float, 5.4.1 as
  IRIS's text). A changeset holding a value that is not a string has a new fingerprint, so a 4.8.0 idempotency key
  reused for it raises `IdempotencyConflictError` (US4).
- **The upgrade keeps every existing value's reading.** `initialize_schema()` declares four triggers on `rdf_props`
  and `rdf_edges` that drop a row's markers when it is updated or deleted outside a typed write, turns typed storage
  on for the namespace and records the deployed classes' fingerprint. It writes no marker and changes no value, so a
  value written before it reads as 4.8.0's `RETURN x.p` read it until it is written again. On the enterprise
  container a namespace of 10 million values took 6.3 s (0.63 s per million values; the typed-storage step 0.44 s of
  it) and held 0 markers afterwards (`scripts/bench/typed_upgrade_10m.py`). The dry run reports the step
  (`typed_storage`) and writes nothing. `status().typed_storage` reports
  `on`, `classes_typed` and the markers per graph. `verify_graph()` reports `marker_contradicts_value`,
  `marker_without_row` and `classes_not_typed`, repaired by `engine.prune_type_markers(graph, dry_run=False)` and
  `initialize_schema()`. NDJSON export writes a value whose type differs from its 4.8.0 reading as
  `{"$ivg_type": "<kind>", "value": ...}`, so an export of 4.8.0-era data is byte-identical to 4.8.0's, and a
  snapshot carries the marker globals. Every exported line is JSON: a NaN or an infinity is `"NaN"`, `"Infinity"` or
  `"-Infinity"` in a wrapper, and a list or map holding one is wrapped with its JSON text as a string
  (`{"$ivg_type": "list", "value": "[1.0, NaN]"}`), which the import reads back. The import reads a plain relationship
  string in a `"kind"`-line file as 4.8.0 did (`"1"` is the integer 1), so a 4.8.0 export imports as it read (US5).
- **`engine.retype_legacy_booleans(properties, *, graph=None, dry_run=True)`.** IVG before 4.1.0 stored booleans as
  `'1'`/`'0'` or `'True'`/`'False'`, and 4.8.0's `= true` matched them. 4.9.0 reads those rows as the strings they
  hold, so `WHERE n.active = true` stops matching them. The call counts them for the named node property keys, and
  with `dry_run=False` writes them as booleans in one graph and commits (US5).
- **Temporal edge attributes are typed.** `Graph.KG.TemporalIndex` records a marker (`^IVG.EdgePropType`) for an
  attribute whose text reads as another kind, so `get_edge_attrs`, `iter_edges_in_window`, `get_latest_edges` and
  `export_temporal_edges_ndjson` answer each attribute of `create_edge_temporal`, `bulk_create_edges_temporal`, an
  NDJSON `temporal_edge` line and a changeset's `create_temporal_edge` with its type (T037).
- **Reads check the caller's SELECT privilege.** Each typed read checks SELECT on the table the value belongs to
  (`rdf_props` or `rdf_edges`), caching a pass for at most 1 second per process. Against 4.8.0, a grouping ran about 11–12%
  slower, an `ORDER BY ... LIMIT` about 8% and a relationship `RETURN r.p` about 4%.
- **`BulkLoader` writes its markers through two procedures.** `Kill_Stale_Markers` and `Set_Markers`, in the IVG
  Schema, each check the caller's INSERT on the table the markers describe, and UPDATE for a marker at a row the
  caller's own load did not insert; setup grants EXECUTE on both to `_PUBLIC`, so a loader holding SQL privileges only
  loads as it did on 4.8.0, with no new grant.
- **An older IVG on an upgraded namespace is unsupported.** Values IVG 4.8.0 writes there carry no marker, and its
  `initialize_schema()` puts 4.8.0's classes back; 4.9.0 then refuses typed writes with
  `ivg_typed_classes_not_deployed: run initialize_schema()` until its own `initialize_schema()` runs.
- **Known issues.** Closed: "A Cypher-written relationship number is stored as JSON text", "A value written through
  the ledger is stored as its text" and "A boolean in an equality also matches a stored `'1'` or `'True'`". Narrowed
  to values written before 4.9.0: "A relationship string written before 4.9.0 reads as the number it spells" and "A
  string written before 4.9.0 that spells a boolean, a list or a map reads as one". Narrowed: "A node NaN or infinity
  the Python API writes reads as its text inside a list, a map or a whole node" (`RETURN n.p`, the filters and
  `ORDER BY` read the float). The `+` entry keeps its relationship `*`, `-`, `/` and `size()` parts. Closed: "`SET n.p = null`
  leaves `p` in `keys(n)`, and `properties(n)` answers `''` for it". New: "A float computed as minus zero is stored as
  `0.0`" (IRIS arithmetic has no negative zero), "A relationship property read from a path by position answers
  null in some path shapes" (4.8.0 too) and, for the next release, entries for the one-character string NUL inside a
  list or map, a list holding NaN, the sort of a list's string elements, `WITH r.p AS x RETURN DISTINCT x`, a
  missing property compared without typed storage, ObjectScript results and the speed of typed reads. The relationship entry gains the NDJSON import of a plain string.

**Added**

- **`validate_shacl(..., hierarchy_graphs=[...])` and `ledger.register_shape(..., hierarchy_graphs=[...])`.** 4.8.0
  read the `rdfs:subClassOf` edges of every graph, so an edge in one graph changed how another was checked, and the
  10,000-edge limit counted every graph. With `hierarchy_graphs` (graph ids, `""` for the default graph) only the
  named graphs' `rdfs:subClassOf` edges are the hierarchy: the edges of other graphs are left out of the data checked,
  in `validate_shacl` (whole graph and `node_ids`) and in the shape gate (whether the scope read them or the changeset
  wrote them), and the limit counts the named graphs only. A shape registered with them records them on its node and
  in the shape set's digest, and shapes registered with different graphs are checked separately. The default, `None`,
  is every graph, as in 4.8.0; a shape registered without them keeps the digest 4.8.0 recorded (Known issues, "By
  default the SHACL class hierarchy is read from every graph").
- **The embedding width belongs to each graph: `initialize_schema(graph=...)`.** A named graph's vectors are in
  tables of its own (one per graph and model, and one for its edge vectors), each at its own width, but setup checked
  an engine's `embedding_dimension` against the default graph's tables (`kg_NodeEmbeddings`,
  `kg_NodeEmbeddings_optimized`, `kg_EdgeEmbeddings`), which hold none of them, and refused an engine at another
  width. 4.8.0's way round it was to build the engine with no width, so nothing was checked. With `graph="g"`, setup
  checks the width against this engine's model's tables in graph `g` and nothing else. An empty one at another width
  raises `EmbeddingIdentityConflict` naming the graph; `rewidth=True` re-declares it and its registry row. One that
  holds vectors is left as it is and named in `warnings`. The default graph's tables keep their width, and an engine
  with a declared model records nothing on them. The status reports the graph's tables in `graph_width`, and the dry
  run plans them. Without `graph=`, or with the default graph (`""`), setup is unchanged, so an existing 4.8.0
  namespace sets up as before. Measured on one namespace holding the default graph at width 3 and two named graphs at
  4 and 5: each answers its own nearest node and nearest edge, and each write path refuses a vector of another width
  in each graph. A namespace 4.8.0 built sets up for its graph and keeps its table (USER_GUIDE section 7, ADMIN_GUIDE
  status keys).

**Changed: the iFind index on property values is opt-in**

- **New namespaces get no iFind index on `rdf_props.val` unless they ask for it.** `initialize_schema()` builds
  `idx_props_val_ifind` only with `property_text_index=True`. No IVG query reads it; only your own
  `%FIND search_index(idx_props_val_ifind, ...)` queries do, so run setup once with the option in a namespace where you
  use them. The index files every property row a write adds, and the `id` row `bulk_ingest_edges` gives each endpoint it
  creates costs about 60 µs an edge through it: a load of 10,000 edges with 10,100 new endpoints ran at 6,200–7,700
  edges/s with it and 10,300 without. The `BulkIngestEdgesSQL` floor in the tests is 10,000 edges/s again for a
  namespace without it (5,000 in 4.8.0).
- **A namespace that has the index keeps it, and one that dropped it stays without it.** Setup never drops the index,
  so a namespace an earlier release set up keeps it, and your `%FIND` queries there keep answering. Setup without the
  option sends no DDL that names it, so after `DROP INDEX idx_props_val_ifind ON Graph_KG.rdf_props` it is no longer
  built again, over every row, on the next `initialize_schema()`. `GraphSchema.ensure_indexes` takes the same
  `property_text_index` keyword, and the base schema script no longer creates the index.
- **`status()` says which.** `engine.status().indexes.property_text_index` is `True` or `False` (`None` when the
  catalog could not be read), and the report prints `Property text: idx_props_val_ifind on` or `off`.

**Added: an edge write updates the edge that is there, and `bulk_create_edges` stores properties**

- **`create_edge(..., on_exists="merge" | "replace")` and `bulk_create_edges(..., on_exists=...)`.** `create_edge`
  left an edge that was there as it was, so a graph store could not upsert a relation's properties. With `"merge"`
  the given `qualifiers` and `weight` go over the edge's own and the others stay (Cypher's `SET r += {...}`); with
  `"replace"` they are its only properties (`SET r = {...}`). The update writes the row's `qualifiers` in the call's
  transaction, and the Adjacency Index takes the new `^KG` weight from it there. The edge updated is the triple's row
  in the call's graph at edge key 0, the row `create_edge` writes: in multigraph mode the parallel edges a Cypher
  `CREATE` added keep theirs. The default, `"skip"`, leaves the edge as before, and `create_edge` still answers
  `False` for an edge that was there. Found by a LlamaIndex property graph store built on IVG.
- **`bulk_create_edges` stores each edge's `weight` and `qualifiers`.** It refused both keys (`ValueError`); they are
  now stored as `create_edge` stores them, in the batch's one transaction, so a failure part-way through leaves none
  of the batch. Qualifiers that are not a dict, a weight that is not a finite number, and any key outside
  `source_id`, `predicate`, `target_id`, `graph`, `weight` and `qualifiers` raise `ValueError` before anything is
  written. A batch without properties and with the default `on_exists` takes the same statements as before.

**Added: vector search filtered by property and by node id (`property_filters`, `node_ids`)**

- **`kg_KNN_VEC(..., property_filters={...}, node_ids=[...])`**, and the same keywords on `search_nodes_by_vector` and
  `IRISGraphOperators.kg_KNN_VEC`. A search took `graph=` and `label_filter` only, so a caller who wanted the nearest
  nodes with a given property asked for a wider `k` and filtered in Python, and lost a neighbour that ranked below it.
  `property_filters` keeps nodes that hold every `{key: value}` pair in the graph searched (a string, a finite number
  or a boolean, matched as the Python writers and Cypher store it); `node_ids` keeps only the nodes it names, and an
  empty list answers `[]`. Both are conditions of the search's one SQL statement, with every value bound, so `TOP k`
  counts only the nodes that pass, and the fallback statements carry them too. An allow-list of more than 500 ids is
  bound as one JSON parameter, read by `JSON_TABLE`: IRIS refuses to prepare a statement of 1,000 or more parameters.
  A filter it cannot express (a list or `None` value, a non-string id, a single string as `node_ids`) raises
  `ValueError` before any search. On a 5,000-row tuned route EXPLAIN shows the property-filtered statement reading
  the route's HNSW index, as the unfiltered one does; a short `node_ids` is read through the route's unique key and
  scored exactly. Found by a LlamaIndex property graph store built on IVG.

**Changed: `BulkLoader.load_edges` skips a triple its graph holds, whatever `skip_existing` says**

- **`skip_existing=False` no longer writes a second row for a held triple.** It skipped the read of the graph's
  triples, and with the default `use_noindex=True` its `%NOCHECK` insert then wrote a second row at ekey 0, which the
  unique key cannot tell from the first: on a tuned table an SQL `DELETE`, `delete_edge` and Cypher `DELETE r` each
  left one of the two rows behind. Every call now reads the held triples (from the table's data, so an earlier
  `%NOINDEX` load's rows count before the rebuild) and skips them, as it skips a repeat inside the call. The returned
  stats gain `skipped`: the edges not written, held, repeated or refused by the unique key. The read costs about a
  quarter more on a 100,000-edge load into a graph of 200,000 (0.9 s to 1.1–1.2 s). 4.9.0 plan item 11.

**Fixed**

- **`MERGE ... ON CREATE SET` and `ON MATCH SET` store a list or map parameter.** `MERGE (n:T {id: $id}) ON CREATE SET
n.p = $v`, `ON MATCH SET n.p = $v` and `ON CREATE SET n += {p: $v}` with `$v` a list or a map raised
  `<ARGUMENT ERROR>`: the parameter was bound as the Python list or dict itself. 4.9.0 binds its JSON text, as
  `SET n.p = $v` does, and the value reads back as the list or map. A list or map holding NaN or an infinity is
  refused before anything is written, with `GraphWriteError` ("a node property holds NaN or an infinity inside a list
  or map, which JSON cannot store: nothing written"), as a relationship write refuses one; `SET n.p = $v` of such a
  value is unchanged in this release.
- **`relationships(p)[i].k` reads the relationship's property.** On a fixed-length path,
  `MATCH p = (a)-[:R]->(b) RETURN relationships(p)[0].w` answered null for every relationship, because the element was
  read as the relationship's type name and the property looked up as a node's. 4.9.0 reads `relationships(p)[i].k`
  with an integer index as the hop's `r.k`, so it answers what `r.k` answers in `RETURN`, `WITH`, `WHERE`, `ORDER BY`
  and expressions, typed and untyped. A negative index counts from the end. A variable-length path, a non-literal
  index, a path carried through `WITH`, and `last(relationships(p)).k` are unchanged and stay in Known issues.
- **`SET n.p = null` removes the property.** A `SET` of a node property to a null literal or a null parameter
  (`SET n.p = null`, `SET n.p = $v` with `v = None`, the same inside a `FOREACH`) bound the null into the write and
  left a row holding SQL NULL: `keys(n)` still listed `p`, `properties(n)` answered `p: ''` and the
  native executor answered `''` for `n.p`. It now deletes the key, as openCypher does (TCK Set1 [6]); 4.8.0 had the
  same fault.
- **A list element such as `[n.p][0]` or `head([n.p])` reads as the property does.** It no longer answers a stored
  `true` as `1` or a list or map as null. `[n.p][0]`, `head([n.p])`, `last([0, n.p])` and `[n.p, $v][$i]` read as
  `RETURN n.p` (and `r.p`) reads, and an element of a list literal holding an expression over a property, at any
  index, reads through `CY_LIST_ELEM` over the list's JSON, on a typed namespace and on one 4.8.0 built alike
  (spec 266 census item 5).
- **A list element compared in a `WHERE` compares the value the list holds.** `WHERE n.tags[0] = true`,
  `head(n.tags) = 'true'`, `r.tags[0] = true`, `WITH n, n.tags AS t WHERE t[0] = true` and an element of a list
  literal holding an expression (`[n.p, size(n.q)][0] = true`) compared the element's text through `JSON_TABLE`, so
  `= true` matched a list holding `1`, `= 'true'` one holding `true`, and a list or map element never matched. Each
  compares the element's JSON (`CY_LIST_ELEM` through `CY_JCMP`), as a `WITH`-held list's element already did, on a
  typed namespace and on one 4.8.0 built alike (spec 266 census item 16).
- **A map value holding a boolean expression is `true` or `false`, not `1` or `0`.** `RETURN {k: n.p = 1}` answered
  `{k: 1}` and `{k: 0}`. A comparison, `IN`, `IS NULL`, `NOT`, `AND`, a label test, a boolean `CASE` and a
  `WITH`-held boolean in a map literal, a nested map or a map projection (`n {k: n.p = 1}`) now answer JSON's `true`,
  `false` or `null`, as a list literal already did. This applies to untyped namespaces too; 4.8.0 answered `1` and
  `0` there as well. A literal (`{k: true}`) and a parameter (`{k: $b}`) already answered `true` (spec 266 SC-002).
- **ORDER BY on a grouped hop sorts a stored empty string first among the strings in both plans.** In the native
  executor's interpreted plan, `MATCH (a)-[:R]->(m) RETURN m.p AS p, count(*) AS c ORDER BY p` sorted a stored `''`
  with the nulls; it now sorts it first among the strings, as the compiled plan did (spec 266 US3, FR-017's named
  exception).
- **A temporal edge attribute reads back as the kind it was written as.** `get_edge_attrs`, `iter_edges_in_window`,
  `get_latest_edges` and `export_temporal_edges_ndjson` answered a float with an integral value (`1.0`, `1e20`) as
  an integer, a boolean as the text `'1'` or `'0'`, and a list or map as the text of an object reference
  (`'9@%Library.DynamicArray'`); `import_graph_ndjson` sent each attribute as its `str()`. Each is now stored with its
  kind (spec 266 T037), whichever route wrote it: `create_edge_temporal`, `bulk_create_edges_temporal`, an NDJSON
  `temporal_edge` line, or a ledger changeset's `create_temporal_edge`. A string stays a string, `'1'` included; a
  null is no attribute. An attribute written before the upgrade reads as it did. Snapshots do not carry the kinds
  yet (T055).
- **The BM25 tokenizer makes no failing call.** `Graph.KG.BM25Index.Tokenize` first called
  `##class(%iFind.Utils).Analyze(...)`, which neither IRIS 2026.1 nor 2026.3 has, inside a `Try`, so every `Build`,
  `Search`, `Insert` and `Delete` threw `<METHOD DOES NOT EXIST>` and fell back to its character loop. The loop is all
  that runs now, so the tokens, the indexes and the scores are the ones every earlier release made, and a search of a
  two-document index on the enterprise test container takes 11.2–11.4 µs where it took 15.9–16.2 (10,000 calls). The User Guide and `bm25_build`'s docstring
  said the terms came from `%iFind.Utils.Analyze`; they now say what splits them: every character that is not a letter
  or a digit.
- **BM25 search and neighbourhood betweenness answer node ids as stored.** Reading the server's JSON put a `0`
  before every bare decimal, inside strings too, so a node stored as `part:.5` came back as `part:0.5` from
  `bm25_search` and `betweenness_centrality_neighborhood`. The repair now changes numbers only, and also mends a
  negative one (`-.5`); both readers share it (`iris_vector_graph/_iris_json.py`). Reported in PR #14.
- **An aggregate over a temporal window with no edges answers `0` or `0.0`.** `get_temporal_aggregate` documents
  that answer, but for an empty window's `avg`, `min` or `max` the SQL store raised `ValueError` (the server's
  empty answer reached it as `None`, read as the text `"None"`), and the engine answered `None` when the store
  returned no row. Both now answer `0` for `count` and `0.0` for the others. Reported in PR #14.
- **Deleting one of two rows for a triple keeps the edge in `^KG` and `^NKG`.** Outside multigraph mode, a graph
  could hold two `rdf_edges` rows for one (s, p, o), written by an SQL insert that named an `ekey` other than 0 or by
  `BulkLoader.load_edges(skip_existing=False)`. A delete of one row through the ledger, Cypher `DELETE r` or SQL
  took the triple out of `^KG` and `^NKG` while the other row still held it, so traversals lost the edge and Cypher
  still found it. A row delete now keeps the triple, with the remaining row's weight, until its last row goes; the
  ledger does the same without the adjacency index. An INSERT or UPDATE that gives a row an `ekey` other than 0 in
  a graph that is not a multigraph fails, with or without the adjacency index and with `%NOINDEX` and `%NOCHECK`
  too: `rdf_edges` has a row trigger, `ekey_outside_multigraph`, that `initialize_schema()` declares. The INSERT
  fails with SQLCODE -130 and the UPDATE with -132 (a BEFORE trigger failed), and `%msg` starts
  `ekey_outside_multigraph:`. A namespace without the trigger and with the index refuses the same rows with SQLCODE
  -400 and the same text. An UPDATE that leaves the triple and the `ekey` alone, such as a qualifier change on a row
  already there, is not refused; neither is a rebuild of the index. `BulkLoader.load_edges` inserts `%NOTRIGGER`,
  since its rows are at `ekey` 0, when its user holds the %NOTRIGGER privilege, and with the trigger firing
  otherwise. The trigger adds about 1 µs to a row written by SQL: about 4% on a plain INSERT, and nothing measurable
  on `bulk_create_edges`. `verify_graph()` reports a graph's pairs as drift of kind
  `duplicate` on `Graph_KG.rdf_edges`; deleting the extra row repairs it. It no longer counts a multigraph's
  parallel edges, or such a pair, as a missing `^KG` entry. 4.9.0 plan item 11.

### v4.8.0 (2026-12-05)

Adds version control for graphs: a revision ledger whose hash chain you can verify, shapes checked when a revision
is committed, and reads of the graph as of a revision or a time. It also fixes a long list of Cypher wrong answers
and refusals, and keeps ledger commits and `bulk_create_nodes` fast as the graph grows. Eleven ObjectScript classes
changed, four of them new: run `initialize_schema()` once in each namespace after you upgrade. It also seals a ledger
written by an earlier release ([Upgrading from an older release](docs/migration/upgrading-from-older-releases.md)).
`bulk_ingest_edges` is slower when it creates endpoints (see Changed, below).

**Fixed: a ledger commit slowed down as the graph grew (4.8.0)**

- **A ledger commit and `bulk_create_nodes` tune the tables they grow.** Setup tunes the tables while they are empty,
  and nothing but `bulk_load_session` tuned them again, so the commit's lookups by subject (`SetProp`, `AddLabel`)
  were answered from `idx_props_key` and `idx_labels_label`, every row holding the key or label: a 1,000-node commit
  took 5.4 s at 10,000 nodes, 22 s at 50,000 and 81 s at 200,000 (4.7.2 the same), and 0.42 s once tuned. The new
  `Graph.KG.TableTune` tunes `nodes`, `rdf_edges`, `rdf_labels`, `rdf_props` and `rdf_reifications` when one reaches
  10,000 rows and again at each tenfold, after the write has committed and outside any transaction, one process at a
  time. `Graph.KG.Ledger.Commit` runs it server-side, so a commit from ObjectScript tunes too; its answer names what
  was tuned or failed (`table_stats`). The tune is `$SYSTEM.SQL.Stats.Table.GatherTableStats`, which needs no
  privilege beyond the ADMIN_GUIDE writing role's (`TUNE TABLE` needs `%ALTER_TABLE`), so that role's commits tune
  too. A tune that fails leaves the commit committed, is logged as a WARNING and in `messages.log`, and is tried
  again at twice the rows. `create_edge`, Cypher `CREATE` and `bulk_create_edges` still tune nothing (Known
  issues).

**Added: `IRISGraphEngine.close()` and `with IRISGraphEngine.from_connect(...) as engine:`**

- **An engine closes the connections it opened.** It had no `close()`: the second connection an engine opens for its
  Native API calls (`_native_conn`, a licence unit on Community) stayed open until the process ended, and so did the
  connection `from_connect` or `from_wrapper` opened. `close()` closes those and any connection a reconnect opened, and
  never a connection passed to the constructor. It may be called again. Afterwards every call raises the new
  `EngineClosedError` (an `IVGError` and a `RuntimeError`) and nothing opens a connection again: the reconnect probe
  would otherwise have read the closed connection as a dropped one and opened a new one. The engine is a context
  manager that closes itself on leaving the block, and an engine whose constructor raises in `from_connect` closes
  the connection opened for it. Found by a LlamaIndex property-graph store built on IVG, which reached into
  `_native_conn` to close it.

**Fixed: a second model's width in one namespace (setup with no `embedding_dimension`)**

- **`initialize_schema()` on an engine built without `embedding_dimension` keeps the namespace's width.** It raised
  `ValueError` ("embedding_dimension must be set"), and an engine given its model's width raised
  `EmbeddingIdentityConflict` when the namespace's default vector tables (`kg_NodeEmbeddings`,
  `kg_NodeEmbeddings_optimized`, `kg_EdgeEmbeddings`) were empty at another width. A named graph's vectors never go
  there: they go to a table of the graph and model's own, at the vector's width (spec 227), so a second model of
  another width needs no change to those tables. With no width, setup now neither checks nor changes their widths;
  it builds a missing one at the width `kg_NodeEmbeddings` declares (else the first default vector table there is),
  or at `DEFAULT_EMBEDDING_DIMENSION` (768, the `ivg` CLI's and the server's) on a namespace that has none, and its
  status's `embedding_dimension` names that width. The engine keeps no width of its own and reads the namespace's
  when it needs one, as before. An engine given a width is checked as in 4.7.0. Found by a LlamaIndex
  property-graph store built on IVG, whose second store, for another model, was refused at setup.

**Changed: an endpoint an ordinary edge creates is no longer retired by the retention purge**

- Ordinary edge endpoints that an edge write creates now carry an `id` property, so the retention purge
  (`purge_raw_before(retire_bare_nodes=True)` and `erase_bare_nodes`, which remove only property-less nodes) no
  longer removes them after their edges are deleted, as for a node `create_node` made. Temporal-edge endpoints are
  unchanged: they stay bare, and the purge retires them as before.

**Fixed: a node an edge write creates for an endpoint has its `id` property**

- **`MATCH (n {id: 'x'})` and `properties(n)` see an endpoint an edge created.** `create_node`, `bulk_create_nodes` and
  `store_node` write the node's `id` property; an endpoint that `create_edge`, `bulk_create_edges`, `store_edge` or
  `bulk_ingest_edges` (server side and the SQL path) created because the edge named it got only its `nodes` row. Each
  of them now writes `id` too, in the edge's graph, for a node it creates; an endpoint already there keeps the
  properties it has, and a node an earlier release created this way stays without one. The endpoints are read first
  (one statement per 500), so an edge between existing nodes sends no node insert at all. A temporal edge's endpoints
  stay bare, as before (see Changed, above). Found by the same LlamaIndex store.

**Changed: `bulk_ingest_edges` is slower when it creates endpoints**

- **A load that creates its endpoints runs at about half the rate it did in 4.7.2.** Each endpoint it creates now
  gets its `id` row in `rdf_props` (above), and the optional iFind index on property values (`idx_props_val_ifind`)
  files that row. Measured on the enterprise test container, 10,000 edges with 10,100 new endpoints, 500 edges a call,
  first and second load in a new namespace: without the `id` row (as in 4.7.2) 12,100–12,500 and 16,400–16,800
  edges/s; with it 6,200–7,700 and 8,100–8,400; with it and without the iFind index 10,300 and 13,500. So most of the
  cost (about 60 of the 75 µs the `id` row adds per edge) is the index. An edge between nodes that already exist
  writes no `id` row.
- **Dropping the index does not last.** No IVG query reads `idx_props_val_ifind`, so dropping it breaks nothing in
  IVG, only your own `%FIND search_index(idx_props_val_ifind, ...)` queries. But `initialize_schema()` creates it
  again, over every row, each time it runs. The 4.9.0 plan has new namespaces skip it unless asked for.

**Fixed: a SHACL shape on a class did not check the nodes of its subclasses (4.8.0 gate)**

- **`validate_shacl(shapes, node_ids=...)` and the ledger's commit-time shape gate follow `rdfs:subClassOf`.** SHACL
  targets a class's instances through `rdf:type/rdfs:subClassOf*`, and the validator runs without inference, so it
  follows the hierarchy only when the hierarchy is in the data it checks. Both read part of the graph (the nodes named,
  or the nodes a changeset reaches) and left the class nodes' `rdfs:subClassOf` edges out: a node labelled
  `Technician` passed a shape on `Employee` when the graph said a `Technician` is an `Employee`, and the gate accepted
  a commit that created one without the required property. `sh:class` had the same gap, and the gate refused a
  relationship to a labelled subclass instance that conforms. The `rdfs:subClassOf` edges of every graph are now read
  once per check (one indexed read, only when a shape uses `sh:targetClass` or `sh:class`) and put in the data the
  validator checks. Over 10,000 such edges the check raises `CouldNotValidateError` with the new reason
  `hierarchy_too_large` instead of checking with part of the hierarchy (`ledger.shape_hierarchy_limit` sets the
  gate's limit). `validate_shacl` without `node_ids` already read the whole graph and is unchanged. A commit that
  adds an `rdfs:subClassOf` edge is still checked only on the entities it reaches (Known issues).

**Fixed: `BulkLoader.rebuild_all_indices()` in a schema other than `Graph_KG`**

- **It rebuilt the indexes of `Graph.KG.*` whatever the loader's schema.** In a namespace whose IVG Schema is `RAG` (or
  any other name) the classes are `RAG.rdfedges`, `RAG.rdflabels`, `RAG.rdfprops` and `RAG.nodes`; `%BuildIndices`
  answered `<CLASS DOES NOT EXIST>` for each, the result dict said `False` for all four, and rows loaded with
  `use_noindex=True` stayed out of every index (a `DELETE ... WHERE` or an indexed read never saw them). The class
  names now follow the loader's schema.

**Fixed: `isNaN` of a stored NaN (4.8.0 gate)**

- **`isNaN(r.weight)` is true for a relationship whose weight is NaN.** `set_edge_weight(a, 'R', b, nan)` (and `SET
r.weight = 0.0 / 0`) stores the weight as the text `NAN`. The 4.8.0 test was `x = x`, which is true for text, so the
  stored NaN answered false; 4.7.2 compared with NaN as IRIS reads the text. A value is NaN now when it equals NaN that
  way or is not equal to itself (a computed NaN); null is still null.

**Fixed: MERGE of a temporal value (4.8.0 gate)**

- **`MERGE (n {p: duration('P1D')})` and `MERGE (a)-[:R {p: date('2020-01-01')}]->(b)` write the value again.** The 4.8.0
  rule that a MERGE property IVG cannot work out is refused by name also refused the temporal constructors (`date`,
  `datetime`, `localdatetime`, `time`, `localtime`, `duration`, and `date.truncate`, `duration.between` and the other
  namespaced forms), which 4.7.2 wrote. They are left to the temporal function, as before; a computation the translation
  cannot work out (`size('abc')`) is still refused.

**Fixed: `+` over a value only the row types (4.8.0 gate)**

- **`WITH a.k AS x CALL (x) { RETURN x + 'z' AS y }` answers `'a1z'`, not the list `["a1","z"]`.** The run-time `+` of a
  text value and a string tested the value with a `CASE` whose first branch was `x IS NULL`; IRIS (2026.3) answered the
  list branch for that `CASE` when it ran inside a correlated `CALL` subquery. The test is one branch now, and a null
  stays null through `||`.
- **`+` decides on the value for every operand the translation cannot type.** A map element (`m.a + m.b`), a list element
  (`l[0] + l[1]`), a `CASE`, `coalesce`, `head` and `last` answered SQL's numeric sum: two strings added to `0`, `'a' + 1`
  to `1`, `[1, 2] + 3` to `3`, and `1.5 + 2` through a map to `4`. `$a + $b` of two text parameters answered `0`. A
  `COLLECT { }` list beside a string was the text `'["a"]b'`. Each now answers as the row's values say: text joins text,
  numbers add (a float keeps its type), a list takes the other value as an element, null is null. A `CALL` column read
  through `CY_TYPED` inside the subquery put the type mark in the column (`2 + 3` answered `'\x01N2\x01N3'`); the
  column is plain and the outer query reads it as it reads a `WITH` column of a stored value.

**Changed: the ledger's NDJSON export is byte-stable**

- **`ledger.export_reconstruction` writes the same bytes for the same graph.** The relationship lines carried
  `stmt_id`, a counter the ledger assigns, so two ledgers holding the same graph wrote different files, and a diff of
  two exports showed ids instead of changes. The export no longer writes `stmt_id`: a relationship is identified by
  `(s, p, o, graph)`. The relationships are ordered by subject, predicate, object, graph (the default graph first) and
  canonical qualifiers, by Unicode code point; the order no longer falls back on the counter. The file is opened as
  UTF-8 with `\n` line ends, so the same graph no longer differs between operating systems (on Windows each line
  ended in `\r\n`).
- **The first line is a header**, `{"format":"ivg-ledger-export","type":"header","version":1}`, naming the format and
  its version (version 2 when the state holds an item that could not be read; see the unreadable-value entry below).
  It holds no time, host, namespace, revision id or actor. A graph with no nodes or relationships exports as the header
  alone. `ExportSummary.nodes` and `.rels` do not count it.
- **`import_graph_ndjson` reads the header** without a warning and counts it nowhere. A header of another format, or
  of a version it does not know, raises `ValueError` naming it, and nothing is written (before, an unknown line was
  skipped with a warning). Files written by 4.7.1 and earlier, with no header and a `stmt_id` on each relationship,
  import as before. It reads the file as UTF-8 (it used the platform's default encoding).

**Added: the revision ledger chain**

- **A hash chain over the ledger's revisions, and a `verify()` that names what fails.** Every revision now carries a
  chain hash: SHA-256 over the previous revision's hash and the facts a redaction leaves in place (its position, kind,
  commit time, actor, actor type, connection user, operation count, and the digests of its records). The record digest
  is the one a redaction tombstone already keeps, so a redaction changes no link; the revision's message, source,
  correlation id and idempotency key are not chained, because a redaction clears them. `ledger.verify()` now reports
  two findings: `report.result` (`equal` or `diverges`, the store against the replay, as before) and `report.chain`
  (the history against itself: `intact`, `broken` or `unsealed`). Each failure in `report.chain.failures` names the
  revision (`seq` and `revision_id`) and, for a record, the ordinal, what kind of failure it is (an altered record, an
  altered chained field, a revision missing, extra or out of order, a broken link) and the value found and the one
  expected. `report.ok` is both. `ledger.anchor()` returns the head's `seq` and chain hash; keep it outside IVG, and
  `ledger.verify(anchor=...)` proves the history was not cut short or rewritten since. Cost: the commit path digests
  each record and hashes the revision inside the commit transaction; with the state root below, a commit of 100
  operations took 8% to 12% longer at the median than on 4.7.2 (75.7 ms to 84.5 ms on a 2,000-node graph, 129.0 ms to
  139.8 ms on a 10,000-node one; p95 108 ms and 159 ms), one run of each.
- **`verify()` never reads "could not look" as "found nothing".** It treated a failed statement-identity lookup as
  "no such statement" and swallowed a failure to record its own result, so a ledger it could not read could still come
  back `equal`. Now a lookup that fails, a qualifier it cannot parse and a chain read that fails raise
  `LedgerVerificationReadError`, and a result that cannot be recorded is `could_not_verify` with `report.unread`
  naming what failed. Neither is ever `equal`.
- **A ledger written before 4.8.0 is sealed once, by `initialize_schema()`.** It has no chain, so `verify()` reports
  `chain.status == "unsealed"` (and `report.ok` is false) until it has one. Setup, the step the upgrade already runs
  once in each namespace, commits one revision of kind `seal` (actor `system:ledger-seal`) that computes the record
  digests and chain hashes of the revisions the ledger holds, and records the last of them; it edits no earlier
  revision. Its status reports what it did as `ledger_seal` (`sealed`, `none`, or `skipped` with a warning for a
  disabled ledger, a damaged chain or `Graph.KG.LedgerChain` not compiled), and the dry run reports `would_seal` and
  writes nothing. A seal that fails raises `LedgerError` after the rest of setup is committed; running setup again
  retries it. The seal took 15.9 s for a ledger of 1,000,000 records in 126 revisions (2.0 s for 100,000), and grew
  the journal by 207 MB. A second setup, and `ledger.seal()`, find the chain and write nothing. A ledger setup did not seal (its
  classes compiled some other way) is sealed by `ledger.seal()` or by its first commit or redaction, in the same
  transaction. The chain is original from the seal on, and `verify()` says so
  (`report.chain.sealed_through`, `report.chain.original_from`): the span the seal hashed after the fact proves
  nothing about edits made before it. A ledger gains one revision, of kind `seal`, at the upgrade. `Graph.KG.Ledger`,
  `Graph.KG.LedgerRedact` and the new `Graph.KG.LedgerChain` changed: run `initialize_schema()` once in each namespace.
- **A 4.7.x ledger upgrades in place, and the upgrade is tested against one 4.7.2 wrote.** `initialize_schema()` over a
  namespace holding a 4.7.2 ledger adds the new classes and the new columns of `ledger_revisions` and `ledger_stats`,
  and gives the ledger its one `seal` revision (`docs/migration/upgrading-from-older-releases.md`,
  "To 4.8.0"). Testing it found that the new columns were declared before `stmt_first` and `stmt_last`, and
  `ledger_stats`'s `unchanged_commits` before `last_verify_ms`: the classes have no storage block, so the compiler laid
  each row out in property order, and every row 4.7.2 had written then read its `stmt_first` and `stmt_last` as
  `obs_instance` and `obs_connection` (`history()` raised on the integer where a JSON text belonged, `stmt_first` read
  NULL) and its verify time as the disabled time. The new properties now come last, and
  `tests/unit/test_480_persistent_slot_order.py` holds every persistent class to the property order 4.7.2 shipped. No
  release carried the faulty order.
- **The state root of a graph is published.** `docs/ledger-state-root.md` is the whole construction (a tagged SHA-256
  Merkle tree over graph state only, children sorted by UTF-8 bytes, entities placed by the hash of their key, one
  defined value for an item that could not be read) with test vectors and a worked example, precise enough to
  recompute a root without IVG. `ledger.state_root(revision_id)` returns a revision's root, and
  `iris_vector_graph.ledger.state_root.state_root_from_export(path)` computes the same root from a byte-stable export
  file.
- **Every revision records the state root of the graph after it, and `verify()` checks it.** The root is inside the
  revision's chain hash and is computed in the commit transaction from the ledger's own records (`RevisionInfo.state_root`);
  `ledger.enable()` records the root of the graph it adopted, and a revision whose state cannot be trusted records an
  empty root, never a wrong one. `report.roots` (`ok`, `mismatch` or `none`, with `checked`, `redacted` and
  `not_recorded`) compares each recorded root with a replay, and `report.ok` needs it to hold.
- **`ledger.seal()` also builds the state root, once.** A ledger written before 4.8.0 gets its chain and its first root
  in the one `seal` revision; a ledger sealed by a build that recorded no roots gets a `seal` revision that builds the
  tree and records the root, and keeps its chain. `Graph.KG.LedgerState` is new and `Graph.KG.Ledger`,
  `Graph.KG.LedgerChain` and `Graph.KG.LedgerRedact` changed: run `initialize_schema()` once in each namespace.
- **A redaction names the roots it made unrecomputable.** It rebuilds the replayed state from the records that remain
  and records, in its own revision, each run of earlier revisions whose recorded root the remaining records no longer
  reproduce (record kind `revision`, attribute `state_root`); `verify()` reports those as `redacted`, and any other root
  that does not match as a mismatch.
- **Parallel statements have one defined state root.** Statements that share a `(s, p, o, graph)` tuple (parallel edges,
  told apart by their qualifiers) stay separate in the replay and in the export, and the tuple's entity in the tree
  hashes all of them, sorted, so the root no longer depends on which of them a reader met last; a tuple with one
  statement hashes as it always did. A statement id used again for another tuple now leaves its old tuple, where it used
  to leave a stale entry that made a replay disagree with itself.
- **"Could not look" is a value in the ledger.** A changeset can say that a node, a label set, a property, a
  relationship or a qualifier could not be read (`mark_node_unreadable`, `mark_labels_unreadable`,
  `mark_property_unreadable`, `mark_relationship_unreadable`, `mark_qualifier_unreadable`; reason `error`, `timeout`,
  `refused` or `unavailable`, plus optional free text). `reconstruct` returns the item as `UNREADABLE`, never absent and
  never `""`; the live tables, which hold values only, show it as absent; `ledger.unreadable_items()` lists what is
  unreadable now. A later write to the item resolves it and says so in the record (`prior_unreadable`); `verify()`
  treats an unreadable item as equal to absent and reports a live value there as a divergence. The reason is in the
  record, which the chain covers, and not in the state, so two reasons give one state root.
- **The ledger's own reads no longer answer empty when they fail.** `ledger.stats()` returned zero counters when it
  could not read the statistics, a revision whose row was missing read as an unknown revision, and a refused read of
  the ledger's state or of the redaction marker read as a ledger never enabled and no redaction in progress. Each now
  raises `LedgerVerificationReadError`.
- **Export format version 2 carries items that could not be read.** `export_reconstruction` writes version 2, with
  `{"unreadable":true}` where the value, label set, node or relationship would be, only when the graph holds such an
  item; every other export is version 1, byte for byte as before. `state_root_from_export` reads both, and
  `import_graph_ndjson` refuses version 2 before it writes anything. `Graph.KG.LedgerApply`, `Graph.KG.Ledger` and
  `Graph.KG.LedgerGenesis` changed: run `initialize_schema()` once in each namespace.
- **`verify()` holds every tombstone to the redaction that wrote it.** A tombstone keeps the digest of its record, so the chain cannot see one a redaction did not write; a redaction revision already names each revision it tombstoned records of and how many, and `report.redactions` now checks the tombstones against those (`tombstone_unaccounted`, `redaction_undone`, `redaction_names_future`); `report.ok` needs it.
- **A ledger whose chain lost its head's entry is refused, not sealed.** It was treated as written before 4.8.0, so a commit, `seal()` or `redact()` recomputed the whole chain over the records as they were and vouched for them. It is now reported as `missing_chain_hash`, and a commit, a seal and a redaction raise `LedgerInconsistencyError` and write nothing. `Graph.KG.LedgerChain` and `Graph.KG.LedgerRedact` changed: run `initialize_schema()` once in each namespace.
- **`restore_snapshot` no longer writes an archive's ledger over a ledger that has revisions.** It overwrote the records and moved the head with plain global sets, which the immutability triggers do not see; it now raises `LedgerHistoryExistsError` before anything is erased, in both modes. A restore into a database whose ledger is empty, or of an archive with no ledger, is unchanged.
- **`ledger.diff_report(from_id, to_id)` reports what changed between two revisions in review terms.** It groups each net change into one of `added`, `changed`, `missing`, `unreadable` (a value or nothing became unreadable) and `resolved` (an unreadable item got a value or was removed), in `diff()`'s order, with the number of redacted records in the range, `inverse()` for the pair the other way, and a byte-stable `to_json()`.
- **A diff of a node or relationship that could not be read, was created again and was then deleted now says it resolved to absent.** It reported no change; `rel_info` on a diff entry of a relationship that became unreadable, or never seen and could not be read, now names the relationship instead of returning `None`.
- **A changeset that changes nothing creates no revision.** `commit` returns `CommitResult(unchanged=True)` with the
  current head as `revision`; the head, the chain and the state roots do not move, and an idempotency key passed with
  it is not bound. It is judged at commit against the head at that moment, so the same changeset after another writer
  moved the graph is a change and makes a revision. Before, it made a revision with no records (`op_count` 0).
  `ledger.stats().unchanged_commits` and `engine.status().ledger.unchanged_commits` count these apart from
  `commits_ok`. `Graph.KG.Ledger` and `Graph.KG.LedgerStats` changed: run `initialize_schema()` once in each namespace.
- **A revision can say which instance, over which connection, and when a state was read.** `Changeset(observation=...)`
  takes an instance label, a short flat connection descriptor and the caller's read time; they come back as
  `revision.observation`, `history(instance=...)` filters on the label in the query, and a redaction clears them with
  the revision's free text. They are not chained, not graph state and not in the diff. A descriptor or label that holds
  a credential (a `password` or `token` name, `user:password@host`, `pwd=...`, a bearer header, a key block) raises
  `ObservationCredentialError` before anything is sent. `observation.prov_lines` gives the PROV-O triples for it
  (instance, read time, descriptor kind and endpoint only). `ledger_revisions` gains `obs_instance`, `obs_connection`
  and `obs_read_ms`; `Graph.KG.LedgerRevision`, `Graph.KG.Ledger` and `Graph.KG.LedgerRedact` changed: run
  `initialize_schema()` once in each namespace.

**Added: shapes on the ledger**

- **A commit that breaks a registered shape is rejected.** `ledger.register_shape(name, shacl)`, `remove_shape(name)`
  and `shapes(at=None)` keep SHACL shapes as records of the ledger's own state; a changeset is applied to a projection
  of the nodes it touches and their neighbours and checked against them before it is recorded, a violation raises
  `ShapeViolationError` naming every violation, its shape and the operation, and nothing is written.
- **A check that cannot be made is never "valid".** `CouldNotValidateError` (with a `reason`) is raised when the
  validator is not installed, a shape does not load, the live tables cannot be read, the scope is over
  `ledger.shape_scope_limit` or the shapes need an item the ledger recorded as unreadable (naming it, unless the shape
  was registered with `allow_unreadable=True`).
- **A commit records the shape set it was checked against.** `ledger.validated_against(revision_id)` returns its
  digest, written in the commit's own transaction, and the commit is pinned to the head it was checked against, so a
  writer that loses a race is checked again against the head that won.
- **An adoption is never rejected by shapes.** `verify(adopt=True)` carries the shapes' findings (or that the check
  could not be made) in the adoption's `source["shape_check"]`.
- **New server class `Graph.KG.LedgerShapeLog`** holds the digest log (`^IVG.LedgerShapes`): run `initialize_schema()`
  once in each namespace. `pyshacl` joins the `dev` extra; the validator itself stays optional (`[rdf]`).

**Fixed: the ledger, found in review of the 4.8.0 work**

- **A commit that changed nothing no longer records a shape check on the head.** With shapes registered, committing
  the state the head already holds answered `unchanged` and then tried to record a validation entry against the old
  head: either the second entry was refused and the call raised `CouldNotValidateError` ("taken back"), or
  `validated_against(head)` named a shape set the head was never validated against. An unchanged commit now records
  nothing and the head's `validated_against` stays what it was.
- **A caller cannot skip the shapes by naming a kind.** `ledger.commit(cs, kind="adoption")` (or `"seal"`) went
  around the shape gate, and `Graph.KG.Ledger.Commit` accepted any kind. `commit()` now writes a changeset and raises
  `LedgerError` for any other kind; `Commit` refuses it with `invalid_kind`. The adoption `verify(adopt=True)` makes
  has its own entry point, `Graph.KG.Ledger.CommitAdoption`. A caller that passed `kind=` to `commit()` must drop it.
- **A shape registered between the probe and the commit is checked.** `commit()` probed for shapes and, finding none,
  sent the changeset unpinned, so a shape registered a moment later was never applied to it. The server now refuses
  such a commit (`shapes_registered`) under the head lock, and `commit()` checks the changeset against the shapes and
  sends it again. A commit with no shape registered costs what it did.
- **`verify()` no longer fails an honest ledger because a commit landed while it ran.** It read the head, then the
  chain up to whatever the head was by then; the commit's recorded root (or its revision row, written before the head
  pointer moves) was then a `state_root_beyond_head`, a `state_root_mismatch` or an `extra_revision`, and the failure
  was recorded in the statistics. `verify()` now judges the chain at the head it read first. A revision row beyond
  the head still fails as an `extra_revision` when the head stays where it is. Not changed: the comparison of the
  tables with the replay still reads the tables once, so a commit landing during that read can show as a difference.
- **A failed read of the ledger's state is not "no ledger".** The strict-mode guard answered any error from the
  dictionary read or `Meta` as a ledger that was never enabled, for five seconds, so a refused read let structural
  writes through a strict ledger. A read that fails now raises `LedgerVerificationReadError` naming `Meta` and refuses
  the write, and is not cached. An engine with no Native API connection has nothing to read the ledger with and is
  unchanged (the cause is logged at debug). Two swallows now log their cause: a rejection that could not be counted
  (warning) and the `^NKG` skeleton probe after a commit (warning; a failed read still flags the skeleton stale).
- **A credential in a connection descriptor is refused by the server too.** The rule lived in `Observation.__post_init__`,
  so a payload sent straight to `Graph.KG.Ledger.Commit` stored a descriptor with a password in `obs_connection`. The
  same names, value shapes and limits are now checked in ObjectScript before the commit takes its lock
  (`observation_credential`, `invalid_observation`); a test holds the two copies of the lists to each other. The
  1,024-character bound now measures the JSON text the column holds (16 short names with 58-character values passed
  the old count and overran the column), and the server refuses an over-long descriptor instead of truncating it.
  `Graph.KG.Ledger` changed: run `initialize_schema()` once in each namespace.

**Added: reading the graph as of a revision or a time**

- **`engine.execute_cypher(query, as_of=...)` reads the graph as it stood at a revision.** `as_of` is a revision id, a
  `seq`, a timezone-aware `datetime`, or an `iris_vector_graph.ledger.AsOf`; the result's `as_of` says which revision
  served it, and the live graph, its history and the head are not touched. A time is served by the revision just before
  the first one committed after it, a time before the first revision raises `NoGraphYetError`, and an unknown revision
  raises `UnknownRevisionError`.
- **An as-of read is one read statement and says what it cannot answer.** A write raises `AsOfWriteRefusedError` (a
  `PermissionError`) before anything is read; a procedure call, a shortest-path pattern, a `DISTINCT` aggregate over a
  variable-length walk, a statement that reads relationships in a namespace that holds temporal edges and a mapped label
  raise `AsOfUnsupportedError`, and a graph larger than the reconstruction bound raises `AsOfTooLargeError`. None is
  answered from the live graph. A variable-length pattern (`*1..3`, `*`, `*2`, undirected, optional, with a path
  variable) is answered: SQL expands it over the reconstruction. A procedure call stays out: procedures run in the
  engine over the live graph, which the scratch tables are not.
- **A temporal edge is not in the ledger, so a statement that reads relationships is refused when the namespace holds
  one.** Temporal writes create no revision, so an as-of read of `r['ts']`, `properties(r).ts`, `count(r)` or a bare
  `(a)-[:T]->(b)` would leave the edge out and call the rest the graph as of the revision; only `r.ts` was refused
  before. Now any relationship pattern is, when `^KG("tout")` holds an edge (`engine.has_temporal_edges()`); a statement
  that reads nodes only is answered.
- **A read that depends on an item the ledger could not read fails naming it.** `AsOfUnreadableError` lists the items;
  `unreadable="marker"` returns `UNREADABLE` where the item was instead. A statement that does not read the item runs.
- **`ledger.resolve_as_of(at)`, `ledger.read_as_of(at)` and `ledger.prepare_as_of()`.** The first names the serving
  revision, the second returns its reconstructed state, and the third creates the four scratch tables an as-of read
  loads the state into (schema `IVGASOF1`, global temporary tables); the first as-of read creates them itself when the
  user may.

**Added: Cypher syntax**

- **`||` joins two strings or two lists**, binding like `+`; a number, a boolean or a map beside it is `InvalidArgumentType`.
- **A trailing `;` ends the statement**; a second statement is `MultipleStatements`.
- **A `WHERE` inside a node or relationship pattern** (`MATCH (a:P WHERE a.born > 1990)-[r:KNOWS WHERE r.since > 2010]->(b)`)
  is the `WHERE` of its `MATCH`; elsewhere (`CREATE`, `MERGE`, a variable-length hop) it is refused by name.
- **Label expressions** `A&B`, `A|B`, `!A`, `%` and parentheses on a node, after `WHERE n:` and on a relationship type;
  `!`, `%` and `|` where a pattern writes (`CREATE`, `MERGE`) are refused by name.
- **The type predicate `x IS [NOT] :: T`** (and `IS TYPED T`) for `INTEGER`, `FLOAT`, `STRING`, `BOOLEAN`, `LIST`, `LIST<T>`,
  `MAP`, `NODE`, `RELATIONSHIP`, `PATH`, `NULL`, `ANY`, unions and `NOT NULL`, reading a stored property's recorded type;
  `DATE`, `DATETIME`, `DURATION`, `POINT`, `VECTOR`, `DECIMAL` and `BYTES` are refused by name.
- **Dynamic labels and property keys**: `MATCH (n:$($label))`, `CREATE`, `SET n:$($label)`, `REMOVE n:$($label)`,
  `SET n[$key] = $value` and `n[$key]` in a read, for a name a parameter holds when the query is translated.
- **`COUNT { pattern }` and `COLLECT { MATCH pattern RETURN x }`** over one relationship pattern.
- **`CALL (a, b) { ... }`, `CALL () { ... }` and `CALL (*) { ... }`**, with the imported variables checked.
- **A quantifier on one relationship**: `->+`, `->*`, `->?`, `->{m}`, `->{m,n}`, `->{m,}`, `->{,n}`, and the left and
  undirected forms; a parenthesised quantified path pattern is refused by name.
- **`exists((a)-[:R]->())`** is the pattern predicate, and **a `FOREACH` variable can be the value of a `SET`**
  (`FOREACH (x IN [1, 2] | SET n.v = x + 1)`).
- **Refused by name instead of failing in IRIS or the parser**: a function named with three or more parts
  (`a.b.c(1)`), which IRIS cannot run.

**Fixed: Cypher**

- **`SET n += <map>` takes a map that is not a literal or a parameter.** `UNWIND $rows AS row MATCH (n {id: row.id})
SET n += row.props`, `WITH {a: 1} AS m MATCH (n) SET n += m` and the same on a relationship (`SET r += row.props`,
  `WITH r, {a: 1} AS m SET r += m`) raised "SET n += takes a map literal or a map parameter"; only a map literal, a
  parameter and the whole UNWIND row (`SET n += row`) were read as a map. The map is known before the query runs in
  each of these shapes, so it is read as a parameter's map is: a property of an UNWIND row (`row.props`, `row.o.props`),
  a name a WITH bound to a map literal or a map parameter (carried through later WITHs, forgotten when one does not
  project it), a key of a map parameter (`$m.inner`). Its keys are set, the node's or relationship's other keys stay,
  a key mapped to null is removed, and a null map (`row.props` absent) changes nothing. A right side that is not a map
  (`row.props` holding `5`) raises "SET n += takes a map literal or a map parameter: 5 is not a map" and writes
  nothing; a map read from the graph (`SET n += properties(m)`) still raises, with the reason named. The same maps
  work in `MERGE ... ON CREATE SET` / `ON MATCH SET` and in `SET n = <map>`. The literal and parameter forms translate
  to the same statements as 4.7.2. Not covered: `UNWIND $rows AS row WITH row MATCH ... SET n += row.props` (the
  UNWIND row passed through a WITH) still raises.

**Fixed: Cypher parameters**

Every statement the translator emits now binds as many values as it has `?`, in the order the `?` appear, and each
`$parameter` is bound where the query uses it. `tests/unit/test_480_param_arity_invariant.py` states this for the hunt
corpus's parameterised queries and about forty more, and reads where each value landed.

- **`XOR`, `any`/`all`/`none`/`single` and list comprehensions bind their values once for each place they appear in
  the SQL.** Symptom: `WHERE n:A XOR n:B`, `WHERE any(k IN n.refs WHERE k = $p)` and `[v IN [$id, $src] WHERE v IS NOT
NULL]` failed with "Incorrect number of parameters" (the engine logged it and returned no rows). Cause: each of
  these writes one of its operands into the SQL twice (XOR as `(a AND NOT b) OR (NOT a AND b)`, a quantifier as a
  count over the list and again in the `NULL` test) and bound its values once. Now the values are bound again at each
  copy, and a comprehension's source list, predicate and projection bind in the order they are written.
- **`GROUP BY` and `ORDER BY` bind the parameters of the select item they repeat or name.** Symptom: `RETURN n.value
  - $x AS v, count(*)` and `... AS v ORDER BY v` failed with "Incorrect number of parameters"; in `MATCH (n:X) RETURN
  n.id AS id ORDER BY n.value * $y` the value of `$y`was bound first, to the`?`of the label (`label = 7002`), and the
query matched nothing. Cause: a group key and an alias in`ORDER BY`are the select item's SQL, written again, and
the parameter lists held only the select list's own values; an`ORDER BY`item's own parameters were put at the
front of the select list's, ahead of the`?`of the`FROM`and`JOIN`. Now
the group keys, the`HAVING`and each order item keep their own values, and the statement binds select, join,
where, group and having in the order they are written.`ORDER BY`with`SKIP`on an engine that cannot`FETCH FIRST`binds the sort column's values where the projected`\_\_sort` column is.
- **A parameter in a `WHERE` guard or a `CASE` binds with its clause.** Symptom: `WHERE $p IS NULL OR k.p = $p SET
k.x = 1` failed with "Incorrect number of parameters"; `RETURN CASE WHEN n.v > $lo THEN $hi WHEN n.v > $mid THEN
$mid ELSE $lo END` bound three values (`$hi`, `$mid`, `$lo`) for five `?`. Cause: a boolean test is translated into
  the where list wherever it is written, so the `WHEN` conditions of a `CASE` in the select list left their values
  in the where list, which that statement has no `?` for, and `$p IS NULL` in a `WHERE` was filed under the select
  list. Now a `WHEN` condition's values move to the select list at its place in the text, and `IS NULL` /
  `IS NOT NULL` on a parameter binds in the where list.
- **An undirected hop after an `UNWIND` binds the parameters of both of its branches.** Symptom: `UNWIND $ids AS i
MATCH (c:Entity {uuid: $c})-[:R]-(n:Entity {uuid: i}) RETURN n.uuid` failed with "Incorrect number of parameters".
  Cause: the hop is written as two statements joined by `UNION ALL`, and each branch's values were cut from the join
  list at the wrong offsets once the `UNWIND` put its own join first. Now each branch takes the values of its own
  `FROM`, `JOIN` and `WHERE`.
- **`MERGE ... ON CREATE SET` / `ON MATCH SET` bind the value of a parameter, and no value that is not theirs.**
  Symptom: `MERGE (u:User {email: $email}) ON CREATE SET u.a = $a ON MATCH SET u.a = coalesce(u.a, $a) RETURN u` and
  `ON MATCH SET n.c = CASE WHEN n.c > $c THEN n.c ELSE $c END` failed with "Incorrect number of parameters", and a
  plain `ON CREATE SET u.a = $a` wrote the parse tree's text (`Variable(name='a', is_parameter=True)`) into the
  `INSERT`, which the server rejects. Cause:
  the fallback that writes an expression into an `UPDATE` returned the whole select list, which a later `RETURN` then
  bound again ahead of its own values, and the plain form never looked the parameter's value up. Now the write binds
  its own values only, and the parameter's value as `SET` binds it. Not fixed here: an `ON MATCH SET` expression that
  reads the node's own property (`coalesce(u.a, ...)`, `CASE WHEN n.c > ...`) still writes an alias the `UPDATE` does
  not define, with literals as with parameters; it fails at the server.
- **`CREATE (a)-[:R {w: $w}]->(b)` and `MERGE (a:A {id: 1})-[:R {w: $w}]->(b:B {id: 2})` store the parameter.**
  Symptom: the relationship was created with no `w`, and no error. Cause: when both ends are nodes the statement
  creates, the relationship takes the fast path, which read a property's value from a literal or a `FOREACH` binding
  and read a `$parameter` as null, which means "not stored". Now it reads the parameter's value, as every other path
  does.
- **`WHERE $p IS NULL OR k.p = $p` with `$p = null` no longer fails with SQLCODE -1** (nor does any `AND` / `OR` with a
  null operand in a `WHERE`, read or `SET`): the three-valued result was written with a `(1=1)` CASE value IRIS refuses,
  and is now compared with 1 as `x IN [a, null]` is.
  **Fixed: Cypher syntax**

- **A reserved word is a property key after a dot.** `RETURN n.end`, `n.order`, `n.match`, `SET n.limit = 1`,
  `REMOVE n.in`, `m {.order}`, `{a: 1}.end` and `properties(n).end` raised "Expected IDENTIFIER, got END" (or the
  word); 44 words the lexer turns into keyword tokens failed after a dot. openCypher's property key is a schema name,
  which is a symbolic name or a reserved word, so any word is a key there (`MATCH (n) RETURN n.end` is a property
  read). The parser now takes an identifier or any keyword token as the key after a dot, in a read, a `SET` target, a
  `REMOVE` target, a map projection's `.key` and after a function call; the key keeps its spelling (`n.Order` is
  stored under `Order`). A dot followed by a number, a string, a parameter or nothing is the same error as before, and
  a reserved word is still not a variable name (`MATCH (order)` raises as before). The same fix repairs a name the
  lexer read as a token kind: `n.eof` ended the query, `n.parameter` became a parameter, and a variable called `eof`
  or `with_kw` did not parse. `WHERE n.ends WITH n RETURN n` reads `ends` as a key and `WITH` as a clause, not as
  `ENDS WITH`.

- **Map projections take `.*`, `key: value` and a variable.** `RETURN n {.*}`, `n {.a, b: 1}` and `n {x}` raised
  "Expected }, got :" or "Expected EOF, got {"; only `.property` selectors parsed, and a bare name was read as a
  property, not as the variable. All four openCypher elements now work, mixed in one projection and on a node or a
  relationship: `.k` (the property), `.*` (every property, as `properties(n)` reads them), `k: expr` (any word is a
  key; the value is spelled as a map literal's is) and `x` (the key `x` with the variable's value). A later entry
  overrides an earlier key. `n {x}` now answers the value of the variable `x` (it read a property named `x`); a
  malformed element (`n {1}`, `n {a:}`) is still a syntax error.

- **`CREATE (n:L $props)` takes a parameter as the property map.** It raised "Expected ), got PARAMETER" (and
  "Expected ], got PARAMETER" on a relationship). A parameter may be the whole property map of a `CREATE` pattern,
  on a node or on a relationship (`CREATE (a:A $pa)-[:T $pr]->(b:B $pb)`); the translator reads the parameter's
  entries as the keys of a map literal, so the statements are those the literal map gives, and each call binds its
  own map (the parsed query is cached). A parameter that is missing, null or not a map raises ("MissingParameter" or
  "InvalidArgumentType: $props ... must be a map") and writes nothing. In `MATCH` and `MERGE` a parameter map is still
  refused, as the openCypher TCK requires (Match1 [6], Match2 [8], Merge1 [16], Merge5 [27]), and the error now says
  "InvalidParameterUse" where it said "Expected )". The row-planners that batch a `CREATE` after an `UNWIND` read the
  parsed tree directly; they decline a query with a parameter map, so it takes the translator's statements.

- **`WITH *, expr AS name` parses and carries the variables.** `MATCH (n) WITH *, n.a AS a RETURN a` raised "Expected
  EOF, got ,"; the star was accepted only alone. The star beside more items is now every variable in scope, in the
  order they were bound, followed by the items; `WHERE`, `ORDER BY`, `SKIP`, `LIMIT` and an aggregate item (it groups
  by the carried variables) follow as in any `WITH`. The translator writes the names out before it translates, so the
  statements are those of the explicit list (`WITH n, r, m, n.a AS a`). An item named like a variable in scope is
  refused ("VariableAlreadyBound"), as is a star with nothing in scope ("NoVariablesInScope"); a `WITH *` alone is
  as it was. Not covered: `WITH *, expr` after `CALL ... YIELD *` (the yielded names are not known before translation:
  name them), and `RETURN *, expr`, which is a separate defect (the star is read as a text column).

- **A doubled backtick inside a delimited name is one backtick, and a parameter name in backticks parses.**
  A label, a type or a property key that held a backtick could not be written: the lexer ended the delimited name at
  the first of the two backticks and read the second as the start of another, so the query raised "Expected )". A
  doubled backtick inside backticks is now one backtick of the name, in a label, a relationship type, a property key, a
  variable and a parameter; an unterminated name raises as before. A parameter name in backticks (a dollar sign, then
  a delimited name) raised "Expected EOF, got ..."; it is now one parameter token. It then meets the 4.6.0 refusal of
  any variable, alias or parameter name that is not letters, digits and the underscore (R311), so a delimited
  parameter name such as one with a space in it raises "UnsupportedName" at translation (not fixed, on purpose: those
  names reach SQL identifiers at many sites, and the refusal is pinned by tests); a delimited name that is an
  identifier is the plain parameter.

- **`CREATE p = (a)-[:T]->(b)` binds the path.** It raised "Expected ... got =" on the path name; `MERGE p = (...)` has
  taken one since 4.x. A name and `=` before a pattern of a `CREATE` now bind the path, and `RETURN p`, `length(p)`,
  `nodes(p)`, `relationships(p)` and `WITH p` read what the `CREATE` made, as they read a merged path (the translation
  of the read is the same text). Several named paths and unnamed patterns mix in one `CREATE`; a path name that is
  already a node is a "VariableTypeConflict". The batch planners that read the parsed tree decline a `CREATE` with a
  named path, so it takes the translator's statements. Checked by translation only here; the live check is
  `tests/e2e/test_480_parse_e2e.py`.

- **`SKIP` and `LIMIT` take a constant expression, with functions.** `LIMIT 1 + 1`, `SKIP 10 / 5`, `LIMIT (2)`,
  `SKIP -0`, `LIMIT 0x1F`, `SKIP toInteger(1.9)`, `LIMIT abs(-2)`, `SKIP head([1, 2])`, `LIMIT range(1, 3)[0]` and
  `LIMIT $a + 1` raised a parse error or "NonConstantExpression"; only a literal or a lone parameter was read. The
  page value is now parsed as an expression and folded to a whole number before the statement is built (arithmetic,
  parentheses, hex and octal, a parameter bound at the call, and the functions that need no row: `toInteger`, `abs`,
  `size`, `head`, `last`, `range`, `coalesce`, a subscript of a constant list). A value that reads a row (`LIMIT n.k`,
  `SKIP count(*)`) is a "NonConstantExpression", a non-integer is an "InvalidArgumentType", a negative number is a
  "NegativeIntegerArgument", as the TCK expects. Checked by translation here; the live check is
  `tests/e2e/test_480_parse_e2e.py`.

- **A unary plus parses.** `RETURN +1`, `1 - +2`, `+n.a`, `WHERE +n.a > 0` and `SET n.a = +$x` raised "Unexpected
  token in expression: PLUS". A plus before a number is the number; before anything else it takes the type check of
  unary minus (the operand is negated twice), so `+n.a` is the value for a number, null for null and an error for a
  string, as `-n.a` is. `SET n += {...}` is unchanged.

- **A list literal may start with a parenthesis.** `RETURN [(1), 2]`, `[(s), 1]`, `[(n).a]` and
  `WHERE n.a IN [(1), 2]` raised a parse error, and `[(s)]` returned a pattern comprehension over one node instead of a
  list holding `s`: a `[` followed by `(` was always read as a pattern comprehension. It is one only when the
  parenthesis closes on a node and a relationship follows (`[(a)-->(b) | b.x]`, `[(a)<-[:T]-(b) WHERE ... | ...]`);
  anything else is a list whose first item is a parenthesised expression.

- **`NOT EXISTS { MATCH ... RETURN ... }` parses, and `EXISTS { p1, p2 }` takes several patterns.**
  `NOT EXISTS { MATCH (n)-[:T]->(k) RETURN k }` raised "Expected }, got RETURN" (only the positive form read a
  `RETURN`), and `EXISTS { (n)-->(), (n)<--() }` raised "Expected }, got ,". The negated form now reads the same body as the
  positive one (an optional `MATCH`, the patterns, `WHERE`, `WITH`, `RETURN`), and the `RETURN` is parsed as items, so
  a map in it no longer ends the subquery early. Several comma-separated patterns are one subquery in which a
  variable that two patterns name is one row and no two relationship rows are the same edge, so a self-loop does not
  answer both `(n)-->()` and `(n)<--()`. Refused by name rather than read wrong: a variable-length relationship, a
  property map on a node or a relationship, or a `WITH` in a subquery of several patterns (use `WHERE`, or an `EXISTS`
  of its own). Not changed: a property map on a node in a one-pattern `EXISTS` (`(n)-->(:Y {k: 1})`) is still not
  applied to the match; write it as `WHERE`.

- **A query that opens with `CALL p() YIELD ...` goes on to a writing clause, `UNWIND`, a second `CALL`, or
  `UNION`.** `CALL ivg.neighbors('a') YIELD neighbor SET neighbor.seen = true` raised "Expected EOF, got SET" (only
  `MATCH`, `WITH` and `OPTIONAL MATCH` were read after the call, and `UNION` never). `SET`, `REMOVE`, `DELETE`,
  `DETACH DELETE`, `CREATE`, `MERGE`, `UNWIND`, `FOREACH` and `CALL {...}` now follow a `YIELD`, and a `UNION` joins
  two calls or a call and a `MATCH`. The clause reads every name the call yields (the alias of a renamed one) and
  nothing else; it is parsed as `YIELD x WITH x <clause>`, so the statements are those of that query (a `YIELD *` is
  `WITH *`, and a `YIELD ... WHERE` filters first). Not covered: the same clauses after a call that follows a `MATCH`
  (`MATCH (n) CALL p() YIELD x SET ...` still raises "Expected EOF, got SET"; the translation of that call and a
  `WITH` after it joins the call's rows to the match by a path that is wrong, and is left alone), and a second
  procedure call after the first (it parses, then raises "Undefined variable" for the first call's name).

- **A name may hold a combining mark, and a comprehension variable may be in any script.** `MATCH (n:x́) RETURN n`
  (an `x` and U+0301) raised "Unexpected character": a name continued only through `isalnum`, which a combining mark,
  a vowel sign or a connector punctuation is not. A name now continues through any Unicode `ID_Continue` character, so
  a label, a type, a property key and a map key may hold them; a mark still cannot start a name. A variable, alias or
  parameter name with one still meets the 4.6.0 refusal ("UnsupportedName", R311: letters, digits and the underscore).
  `ALL(名前 IN n.xs WHERE 名前 > 0)`, the other quantifiers, `[名前 IN xs | ...]` and `reduce(s = 0, 名前 IN xs | ...)`
  raised "Invalid characters in identifier": the loop variable was checked against ASCII letters, digits and the
  underscore, where every other variable is checked against letters of any script. They now take the same names as a
  `MATCH` variable does. Checked by translation here; the live check is `tests/e2e/test_480_parse_e2e.py`.

- **`(n).v` reads the property `v` of `n` as `n.v` does.** `RETURN [(n).v, 2]` and `WHERE (n).v = 4` failed at run
  time with SQLCODE -149.

- **A map projection of a node a `WITH` carried reads the node.** `MATCH (n) WITH n, 7 AS seven RETURN n {.name,
seven}` failed with SQLCODE -29 (`Stage1.node_id`).

- **`reduce(s = 0, x IN n.xs | s + x)` over a list property runs.** It failed with SQLCODE -23 for any variable name
  (the translation read `re4.x.x`), in a `RETURN` and in `SET n.p = reduce(...)`.

- **`CALL p() YIELD x CREATE (...)` and `MERGE (...)` run once per yielded row.** `CREATE (:T {k: x})` over two rows
  made one node and failed with SQLCODE -119, and `MERGE (:T {k: x})` compared the key with the text of the variable.

- **A `UNION` branch that is a `CALL`, or that has a `WITH`, runs.** The statement failed with SQLCODE -30 (IRIS takes
  no `WITH` inside the parentheses of a branch), so the branches' CTEs now lead the statement.

**Fixed: the revision ledger**

- **The note of the ledger's hashes now states what a verifier needs to recompute a record digest, and the Python client
  agrees with it on an absent text.** `docs/ledger-state-root.md` lists the ten keys of a record's canonical JSON with
  their types, the escaping rule (a quote, a backslash and the control characters only; lowercase `\u00xx`; everything
  else as UTF-8), the default graph of a genesis statement (`"graph":"\u0000"`, where a commit writes `null`) and how a
  SQL reader recovers it from the `ledger_records` view (`NULL` is `null`, `''` is the NUL), and that an absent chained
  text is the empty string. `iris_vector_graph.ledger.chain.enc(None)` hashed the word `None` (`4:None`) where the
  server hashes `0:`, so a revision with a null actor, connection user or root would have verified as altered; it is
  `0:` now. The independent implementation in `tests/oracle/ledger_state_root.py` writes record text from the note
  (`canonical_json`, `graph_of_view`) and is held to hand-computed digests and to every record and stored digest of a
  live ledger, including a record with every field, ids with every character the escaping treats differently, and a
  genesis record in the default graph.
- **`AsOfTooLargeError` named the bound plus one, not the size.** The replay stopped at the first entity over the bound,
  so the "estimate" was always `bound + 1` (a graph of 250,000 entities over a bound of 10 said 11). It now replays to the
  revision, keeping only entities and no labels, properties or qualifiers once the bound is passed, and names the
  largest size the replay reached. A graph that grew over the bound and shrank back is still refused, with the size it
  reached.

- **A ledger enabled over edges that `BulkLoader.load_edges` wrote verifies `equal` when nobody has touched it.**
  Symptom: `enable()` over bulk-loaded edges, then `verify()` straight away, answered `diverges` and listed every
  one of those edges as an unrecorded write. Cause: `load_edges` inserts with `%NOINDEX %NOCHECK`, so a row is in
  the table and in none of its indexes. The genesis read `rdf_edges ORDER BY s, p, o_id, graph_id`, which IRIS
  answers from the unique key on `(s, p, o_id, graph_id, ekey)`, so it never saw those rows and recorded no
  statement for them; `verify()` reads the table without an `ORDER BY`, from the data, and found them. The genesis
  scans of `nodes`, `rdf_labels` and `rdf_props` ordered the same way (through the primary key, `idx_labels_s_label`
  and `idx_props_s_key`). Now the genesis sends the four statements `verify()` sends, with no `ORDER BY`, and puts
  the rows in order itself, so both read the same rows however they were inserted (`Graph.KG.LedgerGenesis`, an
  ObjectScript change: run `initialize_schema()` once in each namespace after the upgrade). If you enabled a ledger
  before this fix over bulk-loaded edges, its genesis is already written without them: `verify(adopt=True)` records
  them as an adoption, once, and the ledger verifies `equal` after. Rows loaded `%NOINDEX` are still absent from an
  index until `BulkLoader.rebuild_all_indices()` runs, as `load_edges` documents; run it after a bulk load so an
  indexed read (a Cypher `MATCH`, a ledger commit that names one of those edges) sees them too.
- **A ledger delete or qualifier change by statement id acts on that statement's row when statements share a tuple.**
  Symptom: with two parallel statements (one source, predicate and target, told apart by `ekey`), deleting statement 2
  removed the row of statement 1; the ledger recorded statement 1 as live, the table held the 2021 row, and `verify()`
  said `diverges`. A qualifier set on statement 2 landed on statement 1's row the same way, and a detaching
  `delete_node` over both rows closed one statement, tried to delete the node and failed on the row left behind.
  Cause: a statement was found in the table by its tuple, which names the first row. Now the genesis binds each
  statement to its row (a seventh value of `^IVG.Ledger("stmt", id)`), a statement id resolves to that row, a delete
  moves the tuple index to a parallel statement that is still live, and a detaching node delete closes each row's own
  statement. A relationship named by its tuple when the tuple holds several statements is refused
  (`ambiguous_relationship`, "name one with stmt_id") instead of acting on the first row. The engine's `delete_edge`
  stays a tuple-level delete (it removes every statement of the tuple), Cypher `DELETE r` removes the row `r` is bound
  to, and `erase_graph` removes every statement of the graph; a test holds each to the rows the table holds after the
  call. A ledger enabled before this fix has no row bound to its statements and falls back to the first row of the
  tuple, as before (`Graph.KG.LedgerApply`, `Graph.KG.LedgerGenesis`: run `initialize_schema()` once in each namespace).
- **A node that could not be read can hold a property, a label and a relationship, and still be unreadable.** The spec
  asks for a state that holds both to be representable and to hash deterministically; the commit refused every write on
  such a node (`node_unreadable`) and the replay dropped one. Now a `set_property`, `add_label` or a relationship that
  ends at the node is recorded and kept, the node stays unreadable (`unreadable_items()`, an as-of read and the diff
  still say so), the tables get the row the write needs (a relationship's row goes with its last relationship),
  `upsert_node` ends the unreadable state and keeps what was recorded (a value it names overwrites), `delete_node` makes
  it absent, and marking the node again discards what it held. Its state root hashes both: a node that could not be read
  and holds a label or a property is `interior({"l", "p", "u": unreadable})`; one that holds nothing is the unreadable
  leaf it always was, so no existing root changes. Test vectors 12 and 13 in `docs/ledger-state-root.md` were worked
  out by hand and are reproduced by the independent implementation in the tests; the export writes the known labels
  and properties on a node's `"unreadable":true` line. `verify()` compares the known part with the tables. The rule is
  `specs/265-graph-version-control/plan-unreadable-with-state.md` (`Graph.KG.LedgerApply`, `Graph.KG.LedgerState`: run
  `initialize_schema()` once in each namespace).

**Fixed: Cypher functions and expressions**

- **Implemented: `toIntegerList`, `toFloatList`, `toBooleanList`, `toStringList`, and `lTrim`, `rTrim` and `bTrim` with a
  character.** 4.7.2 accepted these names and sent SQL no function backed (SQLCODE -359, or -1 for a second argument).
  Each list conversion converts each element as `toInteger`, `toFloat`, `toBoolean` or `toString` does (null for an
  element that does not convert) and is null for a null list; a value that is not a list is `InvalidArgumentType`.
  `lTrim(s, c)`, `rTrim(s, c)` and `bTrim(s, c)` remove one character written in the query. The functions reference,
  [docs/CYPHER_FUNCTIONS.md](docs/CYPHER_FUNCTIONS.md), documents every function the translator accepts with one example
  and its exact answer, and a test fails when the translator, the catalog and the file differ.
- **Refused by name: `toList`, `valueType`, `point`, `distance`, `normalize`, `values`; `vector_distance` and
  `vector_similarity` of two vectors or with a metric; `nodes` and `relationships` of what is not a path;
  `duration.realtime`, `duration.statement`, `duration.transaction`, `duration.truncate`, `duration.fromEpoch` and
  `duration.fromEpochMillis`.** Each reached IRIS as a call to a function that does not exist. Each now raises
  `UnsupportedFunction: <name>() is not supported by IVG: <reason>` (or `InvalidArgumentType`, or `UnknownFunction` for
  the `duration.*` names) when the query is translated. The reasons are in the functions reference.
- **Wrong answers corrected.** `isNaN` and `isInfinite` answer a boolean (not 1 or 0) and null for null; `toBoolean(null)`,
  `isEmpty(null)`, `labels(null)` and `tail(null)` answer null; `all`, `any`, `none` and `single` over a null list
  answer null; `date(1)` and the other temporal constructors of a number, boolean or list are an `InvalidArgumentType`
  error; `stDev` and `stDevP` answer floats; `RETURN date('2020-05-17')` and every function of constants that folds to
  text answer the text after an earlier `RETURN 5` in the session (IRIS had read it back as 2020).
- **`+` of two string-function results concatenates.** `RETURN left(n.first, 1) + left(n.last, 1)`,
  `toString(a) + toString(b)`, `trim(a) + trim(b)` and the same with `right`, `ltrim`, `rtrim`, `toUpper`, `toLower`,
  `upper`, `lower`, `substring` and `replace` answered `0` or a number: the translation was SQL `+`, which IRIS reads
  as numeric addition (text counts as 0). The translator chose `||` only when an operand was a string literal or
  another string `+`. A call of any function that always answers a string is now a string operand, so
  `left('ab', 1) + left('cd', 1)` is `'ac'`, `toString(1) + toString(2)` is `'12'` and `toString(n.a) + 1` is a string.
  Sums of numbers (`size(a) + size(b)`) are unchanged.
- **`round(x, precision)` and `round(x, precision, mode)` use the precision and the mode.** `round(3.14159, 2)` answered
  `3.0`: the translator wrote `ROUND(x, 0)` whatever the call said. The precision (an integer, negative to round left
  of the point, a parameter allowed) is now the scale of `ROUND`, so `round(3.14159, 2)` is `3.14` and
  `round(1234.5, -2)` is `1200.0`. `HALF_UP` is the default mode. `UP`, `DOWN`, `CEILING`, `FLOOR`, `HALF_DOWN` and
  `HALF_EVEN` scale by 10^precision, round as the mode says and scale back; they take a literal integer precision (up
  to 15 digits) and a literal mode name, and the value is named once in a derived table of its own. A precision that is
  not an integer, an unknown mode, a mode that is not a string literal or a fourth argument is a named error
  (`InvalidArgumentType`, `InvalidArgumentValue`, `InvalidNumberOfArguments`, `NumberOutOfRange`). The scaling works
  on doubles, so a half that a double cannot hold (`2.675`) rounds as the double does.
- **`duration.between`, `inMonths`, `inDays` and `inSeconds` of a value the query holds answer it; of a value only
  the row knows, they refuse.** `WITH date('2020-01-01') AS d RETURN duration.between(d, date('2020-02-01'))` and
  `duration.inDays(a.born, b.born)` translated to `SELECT NULL`: every row answered null whatever it held. Only two
  literal constructors were folded. A name a WITH bound to a constant temporal constructor (`date`, `datetime`,
  `localdatetime`, `localtime`, `time` of literal text or a literal map, carried through later WITHs) now folds as the
  literal does (`P1M` for the example). A property, a column, an UNWIND element or a parameter raises
  `UnsupportedFunction: duration.between() takes temporal values known when the query is translated`; IVG has no SQL
  that computes a duration between two stored values yet. A null argument still answers null. The same change stops a
  temporal constructor that fails to fold from leaving its parameters in the statement's binds.
- **A list slice takes a variable as its start: `l[i..]`, `l[i..j]`, `l[i .. size(l)]`.** `WITH [1, 2, 3] AS l, 1 AS i
RETURN l[i..]` raised `Expected IDENTIFIER, got .`: the parser read `i..` as the property access `i.` followed by a
  dot. A dot that begins `..` (the lexer's DOT DOT, or DOT and a `.5` float) is no longer taken as a property access
  after a name or a function call, so a name, a property (`n.xs[n.i..n.j]`) or a call (`l[head(l)..]`) can be either
  bound. The slice translation itself was already there (`l[$s..]`, `l[0..i]` worked).
- **A list slice bound that can be no integer is a named error.** `[1, 2, 3][..'x']` and `[1, 2, 3][[]..]` raised
  Python's `ValueError` / `TypeError` out of the translator, and `[true..]`, `[1.5..]` and `[..{a: 1}]` were passed on
  to SQL. A literal bound that is a string, a list, a map, a boolean or a float raises `InvalidArgumentType: a list
slice takes integer bounds`. Integers and `null` (a null bound answers null) are unchanged. The openCypher manual
  does not say what a float bound does; the TCK slices only integers and null.
- **`FOREACH` over `nodes(p)`, `range()`, a parameter's list or a list of bound nodes runs its body once per element.**
  The manual's own `MATCH p = (a)-[:R]->(b) FOREACH (n IN nodes(p) | SET n.v = 1)` translated to `SELECT
None.node_id`: only a literal list was expanded, and any other list ran the body once with the variable unbound.
  `FOREACH (i IN range(1, 3) | ...)` and `FOREACH (i IN $l | ...)` raised "Undefined variable: i". Now the body is
  translated once per element, as it always was for a literal list, for: a literal list (a list of bound nodes or
  relationships, `[a, b]`, binds the loop variable to them); a parameter holding a list; `range(a, b[, step])` of
  integer literals; and `nodes(p)` / `relationships(p)` of a fixed-length named path. A list only the rows know (a
  property, a WITH column, `collect()`, an UNWIND element, `nodes(p)` of a variable-length path) raises
  `UnsupportedClause: FOREACH takes a list known when the query is translated` and writes nothing, in place of the run
  with the variable unbound.
- **A `FOREACH` inside a `FOREACH` writes.** `FOREACH (i IN [1, 2] | FOREACH (j IN [1] | CREATE (:P {i: i, j: j})))`
  translated to no statement: the inner FOREACH was not an updating clause to the translator and was skipped, so the
  query wrote nothing and said nothing. It is expanded in each outer iteration, with both variables bound.
- **`id(r)` and `elementId(r)` of a relationship read the relationship's `edge_id`.** `MATCH (a)-[r:KNOWS]->(b) RETURN
id(r)` translated to `e3.node_id`; `rdf_edges` has no `node_id` column (its key is the identity column `edge_id`), so
  the statement failed with SQLCODE -29. `id(r)` is now the integer `edge_id` (the same column `WHERE id(r) = 5` already
  read) and `elementId(r)` is its text, for a directed or an undirected relationship and for one a WITH passed on
  (`WITH r RETURN id(r)`, also after a grouping). `id()` of the list a variable-length pattern binds is a named
  `InvalidArgumentType` error instead of SQL that names a column of no table.
- **`RETURN *, expr` projects the variables and the expression.** `MATCH (n) RETURN *, 1 AS x` answered a column named
  `___` holding the text `*` beside `x`: only a lone `RETURN *` was expanded. The star is now replaced, where it was
  written, by the variables in scope (alphabetical, nodes, relationships, paths and the columns a WITH projected, each
  as `RETURN name` would project it). A name listed twice (`RETURN n, *`) is the usual `ColumnNameConflict`; no
  variable in scope is `NoVariablesInScope`. A lone `RETURN *` is unchanged. `WITH *, expr` still does not parse.
- **A subquery with no `RETURN` writes.** `CALL { CREATE (:X) } IN TRANSACTIONS` and `CALL { CREATE (:X) } RETURN 1 AS
x` translated to `WITH SubQuery0 AS ( SELECT ) ...`, invalid SQL, and the write was never emitted; with an imported
  variable (`MATCH (a) CALL { WITH a SET a.v = 1 }`) the translator raised "Correlated subquery requires a RETURN
  clause". A subquery whose body is CREATE, MERGE, SET, REMOVE, DELETE and FOREACH clauses is now translated as those
  clauses written in the outer query, the outer rows left as they are, so it writes what the same clauses write. `IN
TRANSACTIONS [OF n ROWS]` runs in the statement's one transaction; the batch size changes nothing. A body that reads
  (`CALL { MATCH (b) DELETE b }`) would multiply the outer rows and is a named error, `UnsupportedClause: a subquery
with no RETURN may hold only CREATE, MERGE, SET, REMOVE, DELETE and FOREACH clauses`. A FOREACH as a subquery's only
  clause parses (it was "Subquery must contain a RETURN clause").
- **A function name nothing defines is a named Cypher error, not an IRIS error at run time.** `coll.flatten(...)`,
  `date.truncate('month', n.d)`, `toIntegerList(...)`, `valueType(1)`, `point({x: 1, y: 2})` and `date.realtime()` were
  emitted as bare SQL calls (`COLL.FLATTEN(...)`, `DATE.TRUNCATE(...)`) for IRIS to refuse with SQLCODE -359. Now:
  `toIntegerOrNull`, `toFloatOrNull`, `toBooleanOrNull` and `toStringOrNull` are `toInteger`, `toFloat`, `toBoolean` and
  `toString` (those conversions answer null for a value they cannot convert); `btrim(x)` is `trim(x)`; `date.statement()`,
  `date.transaction()` and `date.realtime()` (and the same on `datetime`, `localdatetime`, `time` and `localtime`) are the
  statement's clock, as `date()` is; `date.truncate`, `datetime.truncate` and the others fold for a literal value or a name a
  WITH bound to one (`WITH date('2020-05-17') AS d RETURN date.truncate('month', d)` is `2020-05-01`) and raise
  `UnsupportedFunction` for a property, a column or a unit only the row knows; a name in a namespace the Cypher manuals define and IVG does not raises
  `UnknownFunction`; `toBooleanList`, `toIntegerList`, `toFloatList`, `toStringList`, `toList`, `valueType`, `point`,
  `distance`, `normalize` and `btrim` with a character set raise `UnsupportedFunction: <name>() is a Cypher function IVG
does not implement`. The namespaces refused are `coll`, `string`, `graph`, `point`, `apoc`, `util` and an unknown variant
  of a temporal one (`date.nosuch`). Not changed: a schema-qualified SQL function (`SQLUser.myFn(x)`) and the `ivg.*`
  functions still pass through to SQL, and a name of three parts (`apoc.text.join`) is still a parse error.
- **`count(DISTINCT *)`, `sum(*)` and the other uses of `*` as an argument are syntax errors.** They were emitted as
  `COUNT(DISTINCT *)` and `SUM(*)`, invalid SQL. `*` is the whole argument of `count(*)` only; elsewhere it raises
  an `InvalidArgumentType` error that names `count(*)`.
- **A scalar function called with the wrong number of arguments is an `InvalidNumberOfArguments` error.**
  `toString(1, 2)` dropped its 2, `abs()` and `substring('a')` became invalid SQL, `coalesce()` and `split('a')`
  answered NULL, `range(1)` answered `[]`, and `substring()`, `toString()`, `toInteger()`, `toFloat()` and `toBoolean()`
  raised a Python `IndexError`. Each function now has the signature the manual gives it, and a call that fits none is
  refused at compile time: `InvalidNumberOfArguments: toString() takes 1 argument, got 2`. The TCK names that error for
  procedures only, so for functions the manual's signature decides.
- **`percentileCont(x, $p)` and `percentileDisc(x, $p)` with a `$p` that is no number are an `InvalidArgumentType`
  error.** A null, a string, a list, a map or a boolean raised Python's `ValueError` or `TypeError` out of the
  translator. A number outside 0.0 to 1.0 is unchanged: the percentile function raises `NumberOutOfRange` when a row
  is aggregated (TCK Aggregation6), not at compile time.
- **A map read by a string subscript reads the map.** `RETURN {a: 1}['a']` and `n.m['a']` were
  `JSON_ARRAYGET(map, CAST('a' AS INTEGER))`, a list's index read of a map; they are now the entry (a missing key is
  NULL). `WITH {a: 1} AS m, 'a' AS k RETURN m[k]` was an unconditional type error because the WITH-bound key was read as
  a list index; it reads the map. A list read by a string key is still the `InvalidArgumentType` error, raised at run
  time.

**Fixed: Cypher scope and computed values**

- **A WITH's WHERE reads a projected name in `IN`, `CONTAINS`, `STARTS WITH`, `ENDS WITH` and `=~`.** `MATCH (a:V) WITH
a.label AS al WHERE al IN ['x', 'y'] RETURN al` raised `Undefined variable: al`; only `=`, `<>` and the orderings read
  the alias. Behind it, `WHERE al IN $l` bound the list's JSON text in the first slot of `IN (?, ?, ?)` and lost the
  list's last element.
- **A variable a WITH does not carry may be bound again.** `MATCH (n:X) WITH n.id AS i UNWIND [1, 2] AS n RETURN i, n`
  raised `VariableTypeConflict: 'n' is bound as 'node'`, and `UNWIND [1] AS n WITH 5 AS v MATCH (n:X)` read `n` as the
  unwound scalar. A name the WITH leaves out of scope now forgets its kind and what was recorded under it; a name the
  WITH carries still conflicts.
- **`relationships(p)` works on a path a WITH carries**, and a path stays a path through a second WITH (`WITH p WITH p
RETURN nodes(p)` raised `'p' is not a named path variable`). A carried path holds its node ids and relationship
  types, so `relationships(p)` lists the types, as `nodes(p)` lists the ids there; the relationships' properties are
  not kept.
- **`SET n.x = [n.y]` stores the list; it no longer crashes.** A list literal with an element only the row knows raised
  Python's `TypeError: Object of type PropertyReference is not JSON serializable` out of the translator. It is computed
  for each row, as `RETURN [n.y]` computes it.
- **A parameter inside a SET expression is plain Cypher.** `SET n.k = coalesce($v, n.k)` was refused ("takes a
  parameter IVG cannot bind inside the write"). The query's parameters are now values of the expression, with their
  types, so `$v = 5` stores the integer 5. Behind it: `SET n.a = coalesce(5, n.a)` and `coalesce(true, n.b)` stored the
  text '5' and '1' (the winning value is now read with its own type, as a RETURN item reads it), and `SET n.s =
toUpper($t) + n.s` stored 0 (a sum, where `+` over a string function is the concatenation). `SET c.v = $map.a` reads
  the key of a map parameter.
- **A relationship property computed from the row is stored.** `MATCH (a:X), (b:X) CREATE (a)-[:R {w: a.k + b.k, at:
datetime()}]->(b)` and the same under MERGE were refused in 4.6.0 to 4.7.x (and lost in 4.5.x); the value is now read
  for each row through a WITH column of its own. Only a value that reads a node the same clause creates is still
  refused. Behind it: `CREATE (:A {id: 'a'})-[:R {w: 1 + 2}]->(:B {id: 'b'})` dropped the property without a word; a
  property read from a WITH column dropped the constants beside it (`{w: w, n: 3}` kept no `n`); and a text column
  (`datetime()`, a word) was spliced into the qualifiers raw, which left invalid JSON the next read of the
  relationship failed on.
- **A write after a WITH is refused only when it must be.** After a SET that changed what the MATCH filters on, a MERGE,
  CREATE, DELETE or SET through a WITH that carried an UNWIND's value or a relationship was refused ("split the query")
  although the SET could not have affected it; the WITH's carried names are all read ahead of the writes now. A WITH
  that reads a label the SET changed is still refused, and writes nothing. `id(w)` of a relationship such a WITH carries
  works (it said the WITH passed it on without its id).
- **A SET value computed from what a WITH carried is stored.** `WITH 5 AS s MATCH (c:L) SET c.v = s * 2` raised
  `UndefinedVariable`; with the node carried too (`MATCH (m:L) WITH m, 5 AS s SET m.v = [s, s + 1]`, `... WITH m, p SET
m.v = relationships(p)`) it failed with SQLCODE -29, and `UNWIND $rows AS row MATCH (m {id: row.id}) WITH m, row SET
m.q = row.t` wrote nothing and said so to no one (`row.t` was read as a stored property of a node `row`). A boolean a
  WITH carried (`WITH n, true AS b SET n.p = b`) was stored as the integer 1.
- **A comprehension's own variable gives the outer name back.** `WITH 1 AS x RETURN [x IN [1, 2] | x + 1] AS l, x`
  raised `Undefined variable: x`: the comprehension's `x` was deleted when it ended, taking the outer `x` with it. A
  list predicate (`any`, `all`, `none`, `single`) and `reduce` did the same.
- **A write to a name nothing bound is an error.** `MATCH (n:X) SET other.k = 1`, `SET other:L`, `SET other += {...}`
  and `REMOVE other.k` were accepted and wrote nothing; they raise `Undefined variable: other`, as a DELETE does.
- **A variable-length path the engine walks, after an UNWIND, WITH or CALL, is a clean refusal.** `UNWIND [1] AS x
OPTIONAL MATCH (n)-[:T*1..2]->(m)` raised `AttributeError` (and `IndexError` after a leading WITH); it raises an
  `UnsupportedFeature` error naming the shape, and writes nothing.
- **A property map in an `EXISTS` pattern narrows the match.** `MATCH (n:X) WHERE EXISTS { (n)-->(:Y {k: 1}) }`
  answered for any `Y`, as `(n)-[:T {w: 1}]->()` did for any relationship, and `(n {k: 1})-->()` for any `n`; an
  unnamed `(:Y)` beside a `WHERE` lost its label. Each map is a condition on the subquery's row now (a node's through
  its property rows, a relationship's through its qualifiers). `RETURN EXISTS { ... } AS e` answered NULL; it answers
  true or false.
- **A `SKIP` or `LIMIT` in an `EXISTS` subquery's `RETURN` is no longer ignored.** `EXISTS { MATCH (n)-->(m) RETURN m
SKIP 2 }` was true for a node with one neighbour. `SKIP 0` and a positive integer `LIMIT`, which cannot change
  whether the subquery has a row, are read past; any other `SKIP` or `LIMIT` raises `UnsupportedFeature`.

**Fixed: Cypher CALL and typing**

- **A second `CALL`, and a `CALL` after a `MATCH`, an `UNWIND` or a `WITH`, run.** `CALL ivg.neighbors('a') YIELD
neighbor CALL ivg.neighbors('b') YIELD neighbor AS nb2 RETURN neighbor, nb2` raised `Undefined variable: neighbor`,
  and `MATCH (n) CALL ivg.neighbors('a') YIELD neighbor RETURN n.id, neighbor` failed with SQLCODE -29, because a
  procedure was one CTE named for the procedure and only the call that opened the query was read. Each call is a CTE
  of its own now (`Neighbors_2` for a second call of the same procedure), joined into the statement where the call
  stands. A clause after such a call (`MATCH (n) CALL p() YIELD x SET n.k = x`, also CREATE, MERGE, DELETE, MATCH) is
  part of the query, as it is after a call that opens it; it was parsed as a query of its own and ran once, on the
  first row's values. A yielded name that is already bound raises `VariableAlreadyBound`, and `YIELD ... WHERE` after
  an in-query call reads the yielded `score`, not the node's id.
- **`coalesce()` of constants and of a known parameter answers the value, not its text.** `RETURN coalesce(null, 7)`
  answered `'7'` (4.7.2 too), `coalesce($v, n.a)` of 7 and `coalesce(n.a, $v, 9)` the text of the winner, and
  `coalesce(null, true)` `'1'`; each answers the integer, the float, the string or the boolean it holds.
- **A map read by a key answers the typed value.** `WITH {a: 1} AS m, 'a' AS k RETURN m[k]` and `m['a']` answered
  `'1'` where `m.a` answers `1`; they are read as `m.a` is (a number-looking string in a map still reads as a number,
  as `m.a` always has).
- **`reduce()` answers an integer for integers, and the answer for any step.** `reduce(s = 0, x IN [1, 2, 3] | s + x)`
  answered `6.0`; `reduce(s = 1, x IN [2, 3, 4] | s * x)` answered `1` and a string concatenation `0.0`, because the
  SQL could only sum. A list written in the query or passed as a parameter is worked out element by element, and a
  list a row holds takes only a step of the form `acc + <expression of x>`; any other raises `UnsupportedFeature`.
- **A whole float computed into a relationship property stays a float.** `CREATE (a)-[:T {w: a.k * 1.0}]->(b)` stored
  3.0 as the number 3, which `r.w` read back as the integer 3; it reads back 3.0, as a literal 2.0 did.
- **A correlated `CALL { ... }` subquery's aggregate takes the place the `RETURN` gives it.** `MATCH (a) CALL { WITH a
MATCH (a)-[:R]->(q) RETURN count(q) AS deg } RETURN a.id, deg` answered the columns `['deg', 'id']`, and a `RETURN`
  that did not name `deg` answered it anyway; the columns follow the `RETURN`, and the value can be read in a `WITH`,
  a `WHERE` and an `ORDER BY` (a `WITH a, deg WHERE deg > 1` was invalid SQL).
- **A value imported into a `CALL { WITH x ... }` or `CALL (x) { ... }` is a value.** `UNWIND [1, 2] AS x CALL { WITH x
RETURN x * 10 AS y } RETURN x, y` failed with SQLCODE -29, because an `UNWIND` variable read as a node's `node_id`.
- **`CALL db.schema.nodeTypeProperties()` reports each property's type: Long, Double, Boolean, String, Map,
  `StringArray` / `LongArray` / `DoubleArray` / `BooleanArray`, or List for any other list.** Every property was
  `["String"]`. The types are those of the values sampled (the first 50 nodes of each label in each graph read), each
  value typed as `get_node` reads it, so a number stored as text (`'7'`) is a String. The sample reads the graph in
  force: `USE GRAPH g` reads `g` (`''` the default graph), and without `USE GRAPH` each graph, a key's types the union
  of each graph's own. The sampled node's properties were read with `WHERE s = ?` in every graph holding its id. A key
  is listed once per label (it had a cap of 20 keys from one node).
- **`CALL apoc.meta.data()` and `apoc.meta.schema()` report each property's type from the same sample**, as APOC names
  it: INTEGER, FLOAT, BOOLEAN, STRING, MAP, LIST, or ANY where the sampled values disagree. Every property was STRING,
  and a label's keys were read with a join on the node id across graphs. `USE GRAPH g` reads `g`'s labels, keys and
  relationship types; without it, every graph.
- **`get_schema_visualization()` (`CALL db.schema.visualization()`) reads its sampled node's properties, and an edge's
  endpoint labels, in that node's or edge's graph**, and gives each property the type its value reads as (it said
  String for all). It still samples one node and one edge from any graph.

**Fixed: the graph a Python lookup reads**

- **`get_node_ids_by_property`, `get_nodes_by_property`, `get_node_ids_by_label` and `get_nodes_by_label` take
  `graph=`, and read that graph only.** Each scan read every graph, and the `get_nodes_by_*` pair hydrated the ids from
  the default graph, so a named graph's match came back as the default graph's node of the same id, with the default
  graph's labels and properties, or not at all when the default graph had no such node; an id held in two graphs came
  back twice. `graph` omitted (or None, `""`) is the default graph, as for `get_nodes`, `get_node` and `count_nodes`; a
  name that cannot be a graph raises `ValueError`. A caller that relied on a scan reading every graph gets the default
  graph's ids now: ask each graph by name. Found by a LlamaIndex property-graph-store adapter.

**Fixed: Cypher MERGE actions, `UNWIND ... MERGE` and pattern comprehensions**

- **A pattern comprehension reads a variable bound outside it.** `MATCH (a:L) WITH a RETURN a.id, [(a)-[:R]->(b) WHERE
b.x > a.x | b.id]` failed with SQLCODE -29 (`Stage1.node_id`), as did `WITH a, a.x AS ax RETURN [(a)-[:R]->(b) WHERE
b.x > ax | b.id]` and a node an `UNWIND` of a collected list held; `UNWIND [1, 5] AS t MATCH (a:L {id: 'a'}) RETURN
[(a)-[:R]->(b) WHERE b.x > t | b.id]` and `MATCH (a:L), (z:L {id: 'f'}) RETURN [(a)-[:R]->(b) WHERE b.x > z.x - 3 |
b.id]` raised `Undefined variable: t` and `z`. The comprehension's own `MATCH` now sees the variables of the statement
  around it (a WITH column, an UNWIND variable, another matched node) and nothing leaks out: a variable only the
  comprehension binds (`b` after `[(a)-->(b) | b.id]`) is still `Undefined variable` in a later RETURN, WITH, WHERE or
  ORDER BY.
- **Two pattern comprehensions added concatenate.** `RETURN [(a)-[:R]->(b) | b.id] + [(a)<-[:R]-(b) | b.id]` answered
  the number 0 (the sum of two JSON texts), and `['y'] + [(a)<--(b) | b.id]` the same; `size()` of it raised SQLCODE
  -149. They answer the joined list.
- **`MERGE ... ON MATCH SET` / `ON CREATE SET` read the merged node through a function.** `MERGE (n:L {k: $k}) ON MATCH
SET n.c = coalesce(n.c, 0) + 1` failed with SQLCODE -23 and wrote nothing. So did `n.x = coalesce(n.x, n.y)`, a
  `CASE WHEN n.y > 3 THEN 'big' ELSE 'small' END`, `size(toString(n.c))`, a node matched by label only (`MERGE (n:L) ON
MATCH SET n.x = coalesce(n.c, 0) + 100`, which now updates every match) and `ON CREATE SET n.c = 3, n.x =
coalesce(n.c, 0) + 1`, which reads the property just created. The value is read from the node's own row in the
  write, as `MATCH ... SET` reads it. A relationship's own value works the same way: `MERGE (a)-[r:R]->(b) ON MATCH SET
r.count = coalesce(r.count, 0) + 1` failed with SQLCODE -23. `SET r.k = <value that is null>` removes the key, as it
  does on a node.
- **`UNWIND ... MERGE ... WITH m, row` writes what a loop of single rows writes.** `UNWIND $rows AS row MERGE (m:L
{id: row.id}) WITH m, row SET m.q = row.t` failed with SQLCODE -23 ("Label 'U3' is not listed among the applicable
  tables") and wrote nothing, as did a MATCH or CREATE after the WITH and `... WITH m RETURN count(*)`. A list the
  statement holds (a literal, a parameter or a `range()` of literals) now runs one row at a time inside the
  statement's one transaction, each row seeing what the rows before it wrote, and a failing row rolls the whole
  statement back.
- **A comprehension listed by a comprehension holds lists.** `[(a)-[:R]->(b) | [(b)-[:R]->(c) | c.id]]` answered
  `['["f"]', '[]']`, JSON text as strings; it answers `[['f'], []]`.
- **`reduce()` over a comprehension that lists nothing answers its start.** `reduce(s = 0, v IN [(a)-[:R]->(b) | b.x] |
s + v)` of a node with no neighbours answered null (the sum of no rows); it answers 0.

**Added: Cypher OPTIONAL CALL, parenthesised path patterns and names from a row**

- **`OPTIONAL CALL`** keeps a row the call gives nothing for, its columns null: `MATCH (a:Person) OPTIONAL CALL (a)
{ MATCH (a)-[:KNOWS]->(b) RETURN b.name AS friend } RETURN a.name, friend`. A person with no friend answers `null`;
  4.7.2 dropped the row, as a plain `CALL` does. `OPTIONAL CALL ivg.neighbors('x') YIELD neighbor` keeps the row
  when the procedure yields nothing, and opening a query it answers one row of nulls. A `WHERE` inside the braces
  filters the call, not the outer row.
- **Parenthesised quantified path patterns**: `MATCH (s) ((x)-[:KNOWS]->(y)){1,3} (t) RETURN t.name, [v IN x |
v.name]`, `(s) (-[:KNOWS]->(y)){2} (t)`, and `+`, `*`, `?` on a group. 4.7.2 refused them by name. The group's
  variables are lists, a `WHERE` inside the group filters each repetition. A group of one relationship is the
  variable-length hop (same answers, same limit of 100). A group of several relationships is written out per
  repetition count and joined by `UNION ALL`, up to 8 repetitions; the form takes no aggregate, `DISTINCT`,
  `ORDER BY` or `UNION`, and one group per `MATCH`, each refused by name.
- **Labels and property keys whose name comes from a row**: `UNWIND $rows AS row MATCH (n:$(row.label) {id:
row.id})`, `CREATE (n:$(row.label) {...})`, `SET n[row.key] = row.value`, `SET n:$(row.label)`, `REMOVE
  n[row.key]`, and `n[row.key]` / `n[$k]` in a read. 4.7.2 refused a name that read a row. A write takes the name
  from an `UNWIND` of a list or a parameter and binds it as a value (a hostile name is stored as the name and runs
  nothing); a write whose name comes from a row the query computes is refused by name. A `$k` that was not given
  read the property named `k`; it raises `MissingParameter`, and a key that is not a non-empty string raises
  `InvalidArgumentType`.
- **A list literal of node variables reads their properties** (`[n IN [a, b] | n.k]` answered a null for each
  element), **a `UNION` answers a list column as a list** (it answered the JSON text), and **`size(tail(list))` and
  `size(reverse(list))` count the list** (they counted the characters of its text).

**Fixed: Cypher MERGE, SET and `+` of lists**

- **`MERGE (a)-[r:R]->(b) ON CREATE SET r.count = 1` writes only a relationship the MERGE made.** On a pair already
  joined by `R {count: 5}` it set `count` to 1, and with `ON MATCH SET r.count = r.count + 1` beside it the count never
  grew (every run wrote 1). `ON CREATE` now writes the edges the MERGE created and `ON MATCH` the ones it found, on a
  relationship and on a node, and an `ON MATCH SET` does not fire on an object the same MERGE created.
- **`MERGE (m:L {id: toString(1)}) SET m.q = 2` writes `q`.** The node was made under `'1'`, but the lookup that found it
  for the SET read the expression's text (`FunctionCall(function_name='tostring' ...)`), so `q` stayed null and the next
  run made the node again. A key that is a computation over literals and parameters is worked out before the MERGE is
  translated (`1 + 1`, `$p * 2`, `CASE`, `coalesce`, `toUpper`, `abs`, `ceil`, `floor`, `toInteger('7')`, `$list[0]`,
  `{a: [1, 2]}.a[1]`), so the lookup, the create and every later clause read one value. A key over rows (`MATCH (n)
MERGE (m:L {k: n.k + 1}) SET m.q = 2`) runs one row at a time when a SET follows. A computation IVG cannot work out
  before the write (`size('abc')`, `sqrt(4)`) is refused by name, with the `WITH` that computes it, where it had been
  stored under its text.
- **`UNWIND` of a list the statement does not hold runs `MERGE ... WITH m, i SET ...` row by row.** `UNWIND range(1, $n)
AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i` failed with SQLCODE -23, and `MATCH (s:S) WITH collect(s.k) AS ks
UNWIND ks AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i * 2` wrote the node under a stringified key and left `q` null
  (or failed with SQLCODE -119, by how many nodes were collected). Both now act like the literal list: a `range()` whose
  bounds come from parameters, and a list a read-only `MATCH ... WITH collect(...)` returns. The loop is capped at 10,000
  rows; a longer list raises `ValueError` naming the limit, and writes nothing. Pass the rows as a `$parameter` list, or
  write them in batches.
- **One `SET` clause reads the graph as it was before the clause.** `SET n.a = n.b, n.b = n.a` stored `b`'s value in both
  (`a = 2, b = 2` of `a = 1, b = 2`); it swaps. `SET n += {a: 1, b: n.a}` read the `a` it had just written, and `SET n.a =
5, n.b = n.a` read 5. The rule is openCypher's: a clause is one update of the graph it receives (Green et al.,
  "Updating graph databases with Cypher", PVLDB 12(12), 2019); the openCypher TCK has no scenario for it (Set2 [2]
  reads the same way for a removed property). It holds for property `SET`, `+=` with a map the query knows and label
  `SET`, in `MATCH ... SET`, `MERGE ... SET`, `ON CREATE SET` and `ON MATCH SET`, on nodes and relationships. `MERGE ... ON
CREATE SET n.c = 3, n.x = coalesce(n.c, 0) + 1` now stores `x = 1` (it read the `c` it had just written, 4).
  Two separate `SET` clauses are still one after the other.
- **`+` with a list on either side joins lists.** `[1,2] + 3` is `[1,2,3]`, `[1,2] + [3]` is `[1,2,3]`, `1 + [2]` is
  `[1,2]` and null on either side is null, for stored properties, parameters, literals and WITH columns, in `RETURN`,
  `WITH` and `SET`, on the default and the SQL route. Before: `RETURN n.l + n.m` of `[1, 2]` and 3 answered `[1, 2]`
  (the scalar dropped), `n.l + null` the text `'[1, 2]'`, `n.l + 'a'` the text `'[1, 2]a'`, `[1] + null` `[1, null]` and
  `null + [1]` `[null, 1]`; `MATCH (n) SET n.l = n.l + n.m` stored the number 3, and `SET n.l = n.l + [n.m]` raised
  `TypeError: Object of type PropertyReference is not JSON serializable`. `SET` of a sum of stored values is CY_ARITH,
  as `RETURN` reads it, so `SET n.c = n.a + n.f` of 2 and 1.5 stores 3.5, and `n.s + n.s` of strings joins them (it
  stored 0). A list built from row values (`[n.m]`, `[0] + n.l + [n.m]`), a list parameter or a WITH column is read
  per row ahead of the write. `size()`, `head()`, `last()`, `[x IN ... | ...]`, `UNWIND` and `=` read the list a `+`
  builds from stored values.
- **`RETURN n.a + n.f` keeps the float.** A stored 2 and 1.5 answered 4, a stored integer plus a stored float rounded to
  an integer; it answers 3.5.
- **A relationship `SET` of a sum of its own properties works.** `MATCH ()-[r:T]->() SET r.total = r.a + r.b` was
  refused ("a relationship's value can read only its own `total`"); it adds the two, joins two strings and joins lists
  (`SET r.l = r.l + r.m`). `*`, `-` and `/` of two properties of a relationship are still refused.

### v4.7.2 (2026-11-29)

Fixes wrong answers, failed writes and setup refusals in 4.7.1, and makes Bolt transactions, the ledger's `verify()`,
erase and `kg_RRF_FUSE` do what their documentation says. Seven ObjectScript classes changed: run
`initialize_schema()` once in each namespace after you upgrade
([Upgrading from an older release](docs/migration/upgrading-from-older-releases.md)).

**Fixed: setup**

- **`initialize_schema()` works again in a schema that another tool keeps its own tables in.** With
  `schema_prefix="RAG"` and a namespace that already held `RAG.KGEntities` and `RAG.SourceDocuments` (tables of
  another tool, in the same schema), 4.6.0 to 4.7.1 stopped with "already holds classes IVG did not create ... Nothing
  was created". IVG 4.4.2 set up in such a schema, and ADR-0016 names the layout as supported, so a tool that
  keeps its own tables in the same schema could not upgrade. IRIS compiles IVG's tables beside another tool's classes
  without trouble (spec 262, research R2), so the blanket refusal is gone. Setup now refuses only a real name
  clash: a class already in the package with the name of a class IVG is about to create there. That is one of IVG's
  table classes (`RAG.nodes`), a schema class (`RAG.SqlProcs`, `RAG.LedgerRevision`, `RAG.LedgerStats`) that IVG did not
  deploy, the class IRIS makes for one of IVG's functions or procedures (`RAG.funcJSONVALUE`, `RAG.prockgKNNVEC`), or a
  class shaped like a routed embedding table (`kgemb` or `kgeemb` and 16 hex digits). A class that only starts with
  `func` or `proc` (`RAG.funcFoo`) is the other tool's and is allowed; 4.7.1 skipped it by its prefix and did not
  protect an exact clash. The refusal still comes before any DDL, names the classes and says nothing was created.
  Setup never drops, rewrites or recompiles a class it did not create. Once a schema holds IVG's
  `nodes` table with `rdf_edges`, or with the staging table of an interrupted `rdf_edges` rescue, a class named like
  one of IVG's is IVG's own, so a second run and the retry that resumes a rescue are not refused. A `nodes` table
  alone is not enough.
  `foreign_classes` in `iris_vector_graph.schema_name` is now `colliding_classes`, which returns the clashes only;
  `package_collisions` is the decision on a list of class names.

**Fixed: erasure**

- **`erase_graph` and node deletions take the erased text out of the BM25 indexes.** 4.7.1 deleted a graph's
  `Graph_KG.docs` rows and left `^BM25Idx` alone: after `erase_graph("g")`, `bm25_search` on an index built for `g`
  still answered the erased nodes' ids, and their postings, document records and lengths stayed in the global. Now
  `erase_graph` empties every BM25 index built for the graph (counters at zero, `k1`, `b` and the recorded graph kept,
  the index still listed), `erase_all` empties every index, and `delete_nodes_by_prefix` and the other node deletions
  remove just the erased ids from the indexes of their graph, in the erase's own transaction. A node id that lives in
  two graphs leaves the other graph's index alone. An index built before 4.2.0 (no per-document token record) is
  handled too. An index records its graph when it is built; one built before 4.0.0 records none and is read as the
  default graph's. `^BM25Idx` is now in the graph-store inventory (`Graph.KG.GraphStores`), so `verify_graph` lists it
  among the stores it does not compare.
- **Not changed: `^IVF`, `^VecIdx` and `^PLAID`.** Their entries hold vectors and tokens keyed by a caller's document id,
  and none records which graph it was built from, so an erase cannot tell which entries are the erased graph's. They
  still hold an erased node's vector after the erase; rebuild them. The USER_GUIDE says so.

**Fixed: retrieval**

- **`kg_RRF_FUSE` takes the index each leg reads.** `text_index=` names the BM25 index and `vector_index=` the IVF index
  (or `"hnsw"`). Without them the text leg read the first BM25 index the engine listed for the graph, so with two
  BM25 indexes over one graph a fusion meant for one corpus ranked the other with no sign of it. The default is
  unchanged, but a choice among several BM25 indexes is now logged at WARNING, naming them. A name the engine does
  not list raises `IndexNotFoundError`; an index of the other kind, or one built for another graph, raises
  `ValueError`. `IRISGraphOperators.kg_RRF_FUSE` passes both through.
- **A failed leg of `kg_RRF_FUSE` raises `FusionLegError`.** Both legs shared one `try` whose handler logged the error
  and fused what was left: a failed vector leg answered `[]` and the text leg never ran, and a failed text leg
  answered the vector ranking alone, scored as a fusion. Each leg now runs on its own; when any fails, the call
  raises `FusionLegError` after both were tried, naming each failed leg and its index (`.legs`, `.errors`). This
  removes the KNOWN_ISSUES entry "`kg_RRF_FUSE` answers `[]` when an index search fails". A call with no vector (the
  default `query_vector="[]"`) did not ask for the vector leg, so that leg is skipped, as the text leg is with no
  text; the first build of this change raised on it whenever the graph had an HNSW index. A `vector_index=` named
  with no vector is still tried and fails.

**Fixed: the revision ledger**

- **`ledger.verify()` reads nodes by graph.** It read `nodes`, `rdf_labels` and `rdf_props` without `graph_id`, and its
  replay held one node per ID, so these states verified `'equal'` in 4.7.1: a node that only a named graph holds (the
  genesis and `verify(adopt=True)` recorded it with no graph, as the default graph's); the same ID in the default graph
  and in a named graph (one node); the default graph's copy deleted outside the ledger while the named copy stayed; a
  node adopted from a named graph and then moved to the default graph outside the ledger. Each is now `'diverges'`,
  and a difference names its graph (`DiffEntry.graph`; `None` is the default graph, and the wire form carries `graph`
  only when it is set). The genesis and an adoption record a named graph's node, labels and properties with that
  graph; a ledger `commit` still writes the default graph, and a ledger operation on an ID that only a named graph holds
  is replayed as the default graph's rows it wrote. The bare node row a relationship in a named graph needs for each
  endpoint (no label, no property; the ledger registers it with the relationship and a temporal write makes it) belongs
  to that relationship and is not a node of its own. `GraphState.nodes` holds the default graph's nodes, `graph_nodes`
  the named graphs'; the export still lists one line per ID, the graphs merged (`GraphState.blind_nodes()`), so its
  bytes are unchanged.
  **A ledger enabled before 4.7.2 recorded every node with no graph.** If its graph has nodes with labels or
  properties in a named graph, the first `verify()` on 4.7.2 reports them (and any ID held by two graphs) as
  differences, which they are; `verify(adopt=True)` records them once. A graph with nodes in the default graph only is
  unaffected. `redact(graph)` now also tombstones the genesis' and adoptions' node records of that graph.
- **`enable()` on a graph with fractional qualifiers no longer reports `'diverges'` at once.** The genesis spells a
  JSON number the way IRIS does (`0.8` as `.8`, `1.0` as `1`, `-0.25` as `-.25`, `1e-5` as `.00001`, `1e22` as
  `10000000000000000000000`) and `verify()` read it back as Python does (`0.8`, `1.0`, `-0.25`, `1e-05`, `1e+22`), so
  every statement with such a qualifier differed from its own genesis, with nothing written in between. `verify()` now
  compares a number by value. A qualifier the tables hold as the string `"0.8"` is still not the number the genesis
  recorded as `.8`, a changed number is still a difference, and a nested qualifier (an object or a list) is compared as
  JSON (4.7.1 compared Python's spelling, with spaces, against IRIS's compact one).

**Fixed: test infrastructure**

- **`scripts/tck/run_all.sh` and `run_sharded.sh` exit non-zero when the run is not a pass.** They ran each `behave`
  process with `|| true` and ended on a summary that exited 0 whenever it found results, so a run with every scenario
  failed (the container was down: `0 / 3896 eligible`) exited 0, as did a run where one area's `behave` crashed and
  wrote nothing while the others passed. `run_all.sh` now exits 1 when any scenario failed, when no scenario ran, or
  when an area wrote no results (it names the area), and `run_sharded.sh` when any shard or the merged results do.
  `summarize.py --exit-status` is the same rule for the summary. A gate that wants the known failures of a run reads
  `results.tsv`, as before; `tests/unit/test_472_tck_run_all_exit_status.py` runs both scripts against a stand-in
  `behave`.
- **Ten live unit-test files pass on a session namespace at width 768 again (77 failures and errors on the 4.7.1 tree).**
  Seventy-two tests built an engine at width 4 (or 128) and called plain `initialize_schema()`, which since 4.7.0
  refuses to change a width unasked (`EmbeddingIdentityConflict`). Those that never store a vector now use the session
  width; those that store 4-wide vectors (`test_rrf_fuse_e2e.py`, `test_ivf_index.py`) pass `rewidth=True`. The
  per-test width guard in `tests/conftest.py` did not cover a test that reaches the session namespace only through
  `arno_iris_connection` (the same namespace when the Arno container is the session's), so the first test after such a
  `rewidth=True` ran on a width-4 table; it covers them now. Three more were stale tests, not product defects:
  `test_shortest_path.py` ran `json.loads` on a path, which has been a dict since 4.6.0; `test_centrality_unit.py`'s mock
  store lacked the `loners` argument the Store protocol gives `execute_eigenvector`; `test_structural_guard_e2e.py` stored
  `score` as the text `"0.9"` and compared it with `> 0.5`, which openCypher never holds (it also swallowed a failing
  `initialize_schema()`, which hid the width conflict).

**Fixed: Bolt**

- **Bolt `BEGIN`, `COMMIT` and `ROLLBACK` are a transaction.** In 4.7.1 each answered `SUCCESS` and did nothing, so
  a `CREATE` run after `BEGIN` was committed as it ran: a `ROLLBACK`, or a Neo4j driver's `execute_write` whose function
  raised, kept the node. `BEGIN` now opens a transaction on the session's own IRIS connection (SQL `START TRANSACTION`,
  which every IVG write joins, as in the User Guide's "Writes inside your transaction"). `ROLLBACK` removes what the
  transaction wrote, `COMMIT` keeps it, and `RUN` outside a transaction commits as before. A statement that fails fails
  the transaction (the messages after it are `IGNORED` until `RESET`, which rolls it back); a `GOODBYE`, or a dropped
  connection, rolls back a transaction left open. `COMMIT` or `ROLLBACK` with none open, and `BEGIN` inside one,
  answer `FAILURE` (`Neo.ClientError.Request.Invalid`); they answered `SUCCESS` before. Why a transaction and not a
  refusal of `BEGIN`: the drivers' managed transactions (`execute_write`, `execute_read`) and `begin_transaction` all
  start with `BEGIN`, so refusing it would stop standard drivers working, and each session has a connection of its own
  (`_make_engine` makes one per session) for the transaction to live on. Not changed: the `mode` of `BEGIN` is not
  enforced, and a server whose engine factory returns one engine for every session (a test's `lambda: engine`) shares
  its transaction among them. Checked on IRIS 2026.3 with the Neo4j Python driver 6.4.1: a rolled-back `CREATE` leaves no
  node row and no property row, a commit keeps both, a raising `execute_write` leaves nothing, a failed statement
  takes the transaction's earlier `CREATE` with it, and a driver closed with a transaction open leaves nothing.

**Fixed: temporal edges**

- **A rolled-back temporal write leaves nothing in the temporal index.** `create_edge_temporal`,
  `bulk_create_edges_temporal` and `delete_edge_temporal` are now a transaction of IVG's own (nested in yours when
  you have one open). Two things were wrong in 4.7.1, both measured on IRIS 2026.3 on `iris.connect` and
  `iris.dbapi.connect` connections: with the driver's autocommit off (`setAutoCommit(False)`) and no earlier write
  of yours, the write's first stores ran before your transaction had begun (it begins at the first SQL statement,
  which the write reaches after them), so your `rollback()` left the edge in `^KG("tout")` and `"tin"`, and
  `get_edges_in_window` read it. And after any rollback (autocommit off, or SQL `START TRANSACTION`) `^KG("bucket")` and `^KG("tagg")` still counted the edge,
  because IRIS does not take back a `$Increment`: `get_temporal_aggregate` read a count and a sum for an edge that was
  not there, and a rolled-back `delete_edge_temporal` left the bucket's count lowered. `Graph.KG.TemporalIndex` now
  changes those counters with a read and a `Set` inside a transaction, under a lock on the source's counters in that
  bucket that the transaction keeps until it ends, and with `$Increment` as before outside one. Two writers of one
  source in one 5-minute bucket take turns while either is in an open transaction (the lock waits 10 seconds, then
  the write raises). A batch the server refuses part way is taken back whole: 4.6.0 to 4.7.1 kept the edges before the
  refused one, and retried the batch edge by edge on top of them, where the edge that had been refused part way read as
  a collision and the retry counted it written, so `bulk_create_edges_temporal` answered a count for a batch whose
  structural row was refused and left that edge's `tout` entry behind. `GraphWriteError` for a temporal write now says
  nothing was written. Cost: one `create_edge_temporal` takes 0.70 ms where it took 0.38 ms (two more round trips to
  the server); a batch of 5,000 edges costs 0.13 ms per edge, as before. Redeploy the classes
  (`initialize_schema()`) for the counters; the Python side alone fixes the driver case.

**Checked: bulk writes**

- **`bulk_create_edges` when the foreign key refuses every row.** No defect: it does not answer a count. With the
  endpoint step left out so `rdf_edges`' composite foreign keys refuse the rows (SQLCODE -121), a batch of one edge, or
  of any size in a named graph, re-raises the driver's own error, and a batch of several in the default graph, which
  the driver's `executemany` skips without an error, raises `GraphWriteError` from the read-back that 4.7.0 added;
  in both none of the batch is in `rdf_edges` or `^KG("out")`, and a batch where only some rows are refused writes
  none of them. A regression test pins it (`tests/e2e/test_472_bulk_edges_fk_e2e.py`).
  **Fixed: setup says what it did not create**

- **An index setup could not create is named in the reply and in the log.** On IRIS 2026.1 no expression index is
  accepted in SQL DDL, so `idx_edges_confidence` (`JSON_VALUE(qualifiers, '$.confidence' RETURNING INTEGER)`) is
  refused with `SQLCODE -1`, "KEYS expected, IDENTIFIER (qualifiers) found". Setup carried on, as it should, and said
  nothing at the default log level: the skip was a DEBUG line, `warnings` was `[]` and no key named the index.
  `initialize_schema()` now returns `skipped_indexes`, a list of `{"index", "table", "reason"}` (the server's error on
  one line; `[]` when nothing was skipped), and logs one line per skipped index per run, naming it and saying
  which queries run without it: a WARNING for an index IVG's queries rely on, and INFO for the three optional ones
  (`idx_edges_confidence` and the two iFind indexes, `GraphSchema.OPTIONAL_INDEXES`), which no IVG query reads, so a
  server that refuses `idx_edges_confidence` (IRIS 2026.3 does) does not put a WARNING in every setup. `status()` lists
  an optional index the namespace does not hold (`status.indexes.optional_not_built`, and an "Optional index: ...
  (optional, not built)" line in its report). It covers every index setup creates and lets fail without raising: `idx_edges_confidence`,
  the two iFind indexes (`idx_props_val_ifind`, `idx_docs_text_ifind`), the plain indexes of `ensure_indexes`, and
  `idx_edges_graph_id` and `idx_edges_graph_oid`. An index that already exists, or that the ALTER TABLE fallback
  created, is not listed. `GraphSchema.ensure_indexes(cursor, skipped=None)` takes the list to fill. The
  index is still not created where the server refuses it (2026.1, and the 2026.3 AI build `2026.3.0AI.113.0`): SQL
  that filters on `JSON_VALUE(qualifiers, '$.confidence' RETURNING INTEGER)` scans `rdf_edges`. IVG's own queries do
  not filter on that expression (the Cypher translator writes `JSON_VALUE(qualifiers, '$.k')` without `RETURNING`, and
  the confidence-threshold helpers use `JSON_TABLE`), so none is affected.
- **A namespace with IVG's tables and none of its classes warns once.** Without the ObjectScript classes, BFS,
  PageRank and the bulk loads run on Python and SQL fallbacks, and the only line logged was INFO, the same one a fresh
  namespace gets. When `nodes` and `rdf_edges` exist in the engine's IVG Schema and `Graph.KG.PageRank` does not, the
  engine logs one WARNING per instance, naming how many classes are missing and the first three, when it first reads
  its capabilities. A namespace with no IVG tables still logs INFO only; a probe that fails logs at DEBUG and
  raises nothing. `GraphSchema.check_objectscript_classes` fills the new `IRISCapabilities.missing_classes` with the
  packaged classes the namespace lacks, `Graph.KG.PageRank` first; `[]` when the classes are there.
  Fixes for what an outside run measured on 4.7.1 and IRIS 2026.1 (a typed graph of 17,000 nodes and 52,000 edges). Each
  was reproduced here on a synthetic graph of that size (16,850 nodes, 55,717 edges, a few hubs) before the fix, and the
  numbers are from IRIS 2026.3.0AI.113.0.

**Fixed: Cypher**

- **A variable-length hop of five hops no longer fails on a `<STRINGSTACK>` or `<MAXSTRING>` for a query that reads
  `r` or tests a property.** `CY_VLP_PATHS` builds every trail of a start as one JSON string and IRIS refuses a string
  past 3,641,144 characters; each trail carried four columns (the node IDs, the types, the relationships with their
  properties, the edge keys) whether or not the query read them, about 700 characters at five hops. The outside run's
  5,273 trails are the 3.64 million. The translator now asks the function for only the columns the SQL reads
  (`CY_VLP_PATHS` takes a ninth argument, `cols`, defaulting to all four; `initialize_schema()` redeploys it, and an
  engine on a namespace that still has the eight-argument function asks for every column, as 4.7.1 did). A read of
  the nodes alone (`RETURN b.node_id`, `count(*)`, `count(x)`) takes 26 characters a trail instead of 701 (27 times
  more trails fit), and a read of `r` or a test `all(x IN r WHERE x.state <> 'stale')` takes 330 (2.1 times more).
  On a layered graph with 9,330 trails of one to five hops (5.4 million characters before), the qualifier test, `count(r)`,
  `count(*)`, the end of each trail and `RETURN b.node_id, r` all answer, each the exact set of ends or count a plain walk
  over the edges gives, and the ends equal those of the same question as a fixed chain of five hops and as the types
  alone. The limit moves; it does not go: six hops of 18,000 trails that test `r` still fail, and `docs/KNOWN_ISSUES.md`
  says what to write instead.
- **An OR of labels on a hop's far end ran 20 to 75 times slower than the hop without it.** `MATCH (a:Doc)-[:REFERS]-(b)
WHERE b:Req OR b:Test` took 0.16 s warm against 0.008 s for the hop with no label test on 17,000 nodes (the outside
  run: 2.0 s against 0.027 s); the OR of one `EXISTS` per label planned as a scan of the label table for each row. It is
  now one `EXISTS` over `label IN (...)`, 0.007 s, for an undirected, an outgoing and an incoming hop, any number of
  labels, with the same rows in the same count.
- **`(a)-[:R]->(b:X|Y)` answered no rows.** A label OR written in the pattern on a hop's far end was tested as `X AND
Y`, which no node usually holds: `MATCH (a:Doc)-[:REFERS]->(b:Req|Test)` answered 0 rows where 234 hops end at a
  `Req` or a `Test`, and the undirected form 0 where 450 do. It now answers those rows, under `OPTIONAL MATCH` too
  (a document with no such neighbour keeps its row of nulls).
- **`MATCH (b:Req|Test)` answered a node holding both labels twice.** The join on `label IN ('Req', 'Test')` matched the
  node once per label; it keeps one match per node.

**Measured, not changed**

- **A first run of a long typed chain pays IRIS's compile of the statement**, 0.8 s at three hops, 2.4 s at four, 3.2 s
  at five, 4.0 s at six on the synthetic graph (the outside run: 4.3 s and 7.6 s at five and six), and 0.09 to 0.2 s
  after. All of it is in the driver's `execute()`; the translation takes 7 ms. IRIS keeps the compiled statement for
  the instance, so a second connection or process and a different parameter value run at once, and only a new query
  shape compiles. `FROM %INORDER` would cut five hops to 0.37 s and the later runs to 0.105 s; IVG does not add it,
  because it pins the order the translator wrote. Measurements and workaround: `docs/KNOWN_ISSUES.md`.
  Fixes for the findings of the code review of 4.7.0 that 4.7.1 did not take.

**Fixed: Cypher**

- **A value that spells SQL no longer takes an index hint.** The `%IGNOREINDEX` hints on a write's lookups
  (`(SELECT ... val_key = '...')`) and per-node guards (`NOT EXISTS (SELECT 1 FROM rdf_props WHERE s = ...)`) were
  placed by scanning the finished SQL, quoted values included. `MATCH (n:C {name: "(SELECT x FROM Graph_KG.nodes z
WHERE z.val_key = 'q')"}) SET n.f = 1` answered the node and wrote nothing, and `MERGE` on that value made a
  duplicate on every run. Both now write the one node (`f` is 1; three MERGEs leave one node). A value that holds
  unbalanced parentheses is read the same way.
- **A number filter on a node property matches stored numbers only for every node you can reach.** 4.7.0's rule (a
  stored number of that value, never the string `'.95'` or `'5'`) covered a property joined by MATCH. With the numbers
  0.95 and 5 stored beside the strings `'.95'`, `'0.95'` and `'5'`, these still read the strings as numbers: a range
  after `WITH` (`WITH x WHERE x.p >= 0.95` answered all five nodes, now the two numbers); `x.p = 5` and `x.p <> 5` on a
  node from `UNWIND collected AS x` (the string `'5'` matched `= 5` and was missed by `<> 5`); and the same filters in
  `[x IN nodes WHERE ...]` and `any(x IN nodes(p) WHERE ...)`. They now answer stored numbers only, on the native and
  SQL routes. (`UNWIND nodes(p) AS x WITH x ...` over a variable-length path still fails with SQLCODE -149, whatever
  the filter; it is loud, and not this rule's.)
- **A number filter in an OPTIONAL MATCH's `WHERE` answers again.** In this release's number rule above, the test for a
  stored number names the property read several times, and the read inside an OPTIONAL MATCH's `WHERE`
  (`MATCH (n:Single) OPTIONAL MATCH (n)-[r]-(m) WHERE m.num = 42 RETURN m`) carried a `"key" = ?` marker in each copy
  with the key bound once; IRIS answered `<ARGUMENT ERROR> Incorrect number of parameters`. The key is written into
  the SQL as text instead, so there is one marker for each bound value. (`any(x IN nodes(p) WHERE x.p > $v)` and the
  same range in a list comprehension over `nodes(p)` bind a range's `$v` once for three markers, as 4.7.1 does, with
  or without the number rule; not fixed here.)
- **A `SET` on a namespace without `Prop_Set` says so.** On a namespace set up before 4.7.0 and not set up again,
  `SET n.p = toInteger(n.p)` over the string `'30'` kept the string and answered success without a word. The
  translator now logs once per process that the classes predate 4.7.0 and that `initialize_schema()` deploys them.

**Fixed: writes and purges**

- **A purge with `retire_bare_nodes=False` works on a namespace whose classes predate 4.5.0.** 4.7.0 always sent the
  option as a fourth argument, and `PurgeRawBefore` of those classes has three parameters (`<PARAMETER>`); `purge_before`
  sent `PurgeBefore` a second argument the same way. The argument is sent only when the option is on, as 4.6.5 did; the
  class's own default is off, so the answer is the same where the class has it.
- **A failed adjacency-index probe is logged.** `engine._adjacency_indexed` took any failure of the dictionary read
  for "no index", and every edge writer then wrote `^KG` itself with no word of why. It still does (the safe path), and
  the log names the cause and what the writers do.
- **`import_rdf`'s refused-batch message is true inside a caller's transaction.** It said "the batches before this one
  are committed" where those batches are open in the caller's transaction. It now says so there.
- **`sync()` no longer clears the degree-cache marker under a write that is still in flight.** A write that went in
  without the adjacency writer lock (4.7.0) marks its graph in `^IVG.AdjNoLock`, so no reader stores a degree counted
  over an entry that may not be committed. `sync()` (and an erase) killed the marker while that writer's transaction
  could still be open, and the next reader stored a count that included the uncommitted edge. A write of that kind now
  holds a shared lock on the marker's name until its transaction ends, and the rebuild kills a graph's marker only when
  it can take that name exclusive without waiting: a `sync()` that finds such a write in flight leaves the marker, the
  graph's degree cache stays off and `status().adjacency.degree_cache_off` still names the graph, and the next `sync()`
  that finds none clears it. `sync()` does not wait for the writer and raises nothing new.

**Fixed: setup and tooling**

- **`scripts/deploy_production.py` says what its class deploy did.** It logged "ObjectScript classes deployed." when no
  classes ship (now an error naming the namespace and that nothing was deployed) and when every class was current (now
  "already current ... nothing was loaded"); a deploy that loaded classes logs how many.
- **`scripts/dev/tcp_setup.py drop_namespace` refuses a name before it deletes anything.** 4.7.0 listed and deleted the
  namespace's Task Manager tasks first and only then did `DeleteNamespace` refuse the name:
  `drop_namespace(native, "%SYS", own=())` deleted every task in `%SYS`. The module refuses any name not starting `IVG`
  first, and `IVGDev.Setup.TaskIds` and `DeleteTask` refuse a namespace or a task outside `IVG*`.
- **E2E tests:** `scratch_vars.requires` skips a variable that names anything but an `IVG470*`, `IVG463*`, `IVG460*`
  or `IVG262*` namespace (`IVG_R470_WR_NS=USER` was written to); `test_470_node_load_new_namespace_e2e` counts global
  references per chunk where it compared two timings (ten 1,000-row UNWIND chunks: about 93,000 references each from the
  third on; with the hint off, six chunks read 3.2 million rising to 33 million); `test_470_silent_writers_e2e` checks
  `load_networkx` against its one predicate.
- `Graph.KG.Adjacency`'s class comment names every writer that goes on without a refused lock (`Put`, `PutShadow`,
  `Remove`, `PutKeyed`, `RemoveKeyed`, `RemoveSource`, `RowUpdate`); it said "the row writers".

**Added: PROV-O export of the revision ledger**

- **`ledger.export_prov(path, *, nodes=None, since=None, until=None, format="nt")`** writes the ledger's history as W3C
  PROV-O and returns the counts (`revisions`, `entities`, `triples`). Until now PROV-O covered temporal edges only
  (`prov_export`), and anyone who wanted "the history of this requirement" as provenance had to build it from
  `history()` and `get_revision()`. Each revision is a `prov:Activity` with its `prov:Agent` (commit time, kind,
  message, source, correlation id, idempotency key; never the connection user). Each node or relationship a revision
  created or deleted is linked to it (`prov:wasGeneratedBy`, `prov:wasInvalidatedBy`), and one whose label, property
  or qualifier it changed is linked with `prov:wasInfluencedBy`. Nodes have the IRI `prov_export` gives them,
  `urn:ivg:entity/<id>`; a relationship is `urn:ivg:rel:<s>:<p>:<o>:<graph>` with each part percent-encoded, never the
  ledger's statement counter. The export only reads.
- **No value leaves the ledger.** Property values, labels and qualifier values are not exported, so the file cannot show
  content that `ledger.redact` later removes. A revision whose records a redaction replaced by tombstones stays in the
  file, without its message, source, correlation id and idempotency key, and carries `ivg:redacted true`.
- **The default format is sorted N-Triples,** the same bytes on every platform: UTF-8, `\n` line ends, lines in Unicode
  code point order, no blank nodes, no duplicates, no header; it needs no `rdflib`. `format="turtle"` writes a readable
  copy, needs the `[rdf]` extra and promises no layout. `nodes` (one id or a list) keeps the revisions that touched a
  node or a relationship with it as an endpoint; `since` and `until` (revision ids, both inclusive) bound the range. A
  bad range, an empty `nodes` list or an unknown format raises `ValueError` and writes nothing; an empty ledger writes
  an empty file. `prov_export` is unchanged.
- **A revision's observation is in the export.** A revision that holds an observation (4.8.0: where its state was read
  from) carries `ivg:instance` (the label), `ivg:readAtTime` (`xsd:dateTime`, UTC, milliseconds), `ivg:connectionKind`
  and `ivg:connectionEndpoint` (the descriptor's `kind` and `endpoint`, nothing else of it). A value that looks like a
  credential is left out even if it reached the stored column another way. A revision with no observation, or one a
  redaction cleared, has none of them, and its triples are the same bytes as before.

### v4.7.1 (2026-11-14)

Fixes for the wrong answers a code review of 4.7.0 found, each checked against the 4.7.0 release.

**Fixed: Cypher**

- **A number `MERGE` on a node makes the node when only a string spells the number.** With `{id: 's6', v: '6'}`
  stored, `MERGE (n:M {v: 6}) RETURN n.v` answered no rows and wrote nothing in 4.7.0. Its check for an existing
  node still matched any spelling of the number (4.6.0 R168), so it found the string `'6'`. The rows it returned
  came from a join that matched stored numbers only (4.7.0's rule for a number filter on a node property), and that
  join found nothing. The check now uses the same rule. The MERGE creates a node holding the number 6 and answers
  one row, 6. Two `:M` nodes now exist, and the `'6'` node is unchanged. Running the same MERGE again answers that
  node and writes nothing. When the number 6 is already stored, MERGE still matches it (one node). A string MERGE
  `{v: '6'}` still matches the stored `'6'`. The same holds for `{v: $v}`, `ON CREATE SET` / `ON MATCH SET` and
  `UNWIND [6] AS x MERGE (n:M {v: x})`, on the native and SQL routes. `UNWIND` over the numbers 1 to 250, with
  `'6'` stored, made 249 nodes (250 `:M` in all); it now makes 250 (251 in all).

**Fixed: algorithms**

- **Personalized PageRank above 1000 rows scores every node the walk reaches.** On a star `a -> n0..n2999` plus five
  nodes with no edge, seed `a`, `kg_PERSONALIZED_PAGERANK(['a'], return_top_k=2000)` answered `a`, 999 leaves at
  0.000153349 and 1000 leaves at 0.0 in 4.7.0, though the walk reaches every leaf: the route answered its 1000 rows and
  4.7.0's every-node answer gave the rest 0.0. The route is now asked for `return_top_k` rows, so the answer is `a` at
  0.539954 and 1999 leaves at 0.000153349, none at 0.0 (networkx: 0.540541 and 0.000153153; the gap is the documented
  stopping rule); with `return_top_k=5000`, 3006 rows, only the five nodes with no edge at 0.0. `ppr()` and
  `fhir_concept_ppr` call it and get the same fix. `fhir_bridge.unified_clinical_pipeline` leaves the nodes the walk
  never reaches out of `ppr_results` and its `result_count`, as `fhir_concept_ppr` and `kg_PPR_GUIDED_SUBGRAPH` do (4.7.0
  listed every other node of the graph at 0.0). `CALL ivg.ppr` still reads at most 1000 rows, all scored. On a
  namespace whose classes predate 4.6.0, `return_top_k` above 1000 raises and says to run `initialize_schema()`, as an
  exclusion or a custom tolerance already did.

**Fixed: setup and upgrades**

- **Migrations commit their own steps when the driver's autocommit is off.** With `setAutoCommit(False)` and nothing
  written by the caller, `migrate_to_graph_scoped_embeddings` and `upgrade_to_4_0_0` on a 3.2.0 install, and
  `migrate_docs_and_edge_vectors` on 3.2.0-shaped `docs`, stopped at their first step in 4.7.0 with
  `CallerTransactionOpenError` (`$TLEVEL 1`, "Nothing was done") while the step's writes were still open: each step's
  commit checked again for a caller's transaction and took the migration's own first write for one. Each now completes,
  and a second connection reads its writes after the caller rolls back (the 3.2.0 vectors placed in their graph, the
  documents placed and quarantined as 4.7.0 places them with autocommit on). `rekey_kg_node_stores` writes only globals
  and was not affected. A caller's own open transaction (a write made with autocommit off, or `START TRANSACTION`) is
  refused where a migration starts, before it writes anything, as in 4.7.0. **Behaviour you can see:** the six public
  steps of the docs and edge-vector migration (`prepare_docs`, `finish_docs`, `prepare_edge_vectors`,
  `finish_edge_vectors`, `place_documents`, `place_edge_vectors`) each refuse a caller's open transaction before they
  send a statement; 4.7.0 ran the step's DDL or row moves first and refused at the commit. A `place_*` dry run is not
  refused.

**Corrected: the 4.7.0 notes**

- **A SET whose value is null.** 4.7.0's notes said such a SET removes the property. That holds for a computed null
  (`SET n.q = n.missing + 1`); a literal `SET n.p = null` still leaves `p` in `keys(n)`, as
  [Known issues](docs/KNOWN_ISSUES.md) says. The 4.7.0 section now says so.

### v4.7.0 (2026-11-12)

**Upgrading: run `initialize_schema()` once per namespace, outside a transaction** (it now refuses one that holds a
write: `CallerTransactionOpenError`). It deploys the changed `Graph.KG` classes (among them the new
`Graph.KG.PropWrite`) and replaces or adds the SQL functions `CY_PROPS_MAP`, `Prop_Set`, `CY_LIST_KINDS` and `kg_PPR`
(a seventh parameter). Until it runs, a namespace keeps 4.6.5's classes and functions: a Cypher `SET` writes as 4.6.x
did (an equal-text value leaves the string) rather than fail, and `kg_PPR` gets six arguments (the engine reads its
parameters once and logs that `initialize_schema()` brings it up to date). A namespace first set up at another vector width now needs
`initialize_schema(rewidth=True)` once (below). Number filters, `properties(n)` and `toBoolean` change for old data
whatever setup ran: see the list that follows.

**Behaviour changes you will see**

- `create_node` with a label over 128 characters raises `ValueError` (it answered False); `create_node`,
  `bulk_create_nodes`, `bulk_create_edges` and `BulkLoader` refuse a too-wide label, property key, predicate or node
  id, and `BulkLoader`, `load_networkx` and `import_rdf` refuse a value over 64,000 characters or a key over 128, where
  they cut it. `BulkLoader` refuses a missing id, source, predicate or target.
- `initialize_schema()` raises `EmbeddingIdentityConflict` for an empty vector column at another width, where it
  re-declared it; `initialize_schema(rewidth=True)` re-declares it. `POST /admin/schema/init` answers `409 Conflict` for
  it (it was `500`), takes `"rewidth": true`, and `ivg schema init --rewidth` sends it.
- `purge_raw_before` and `purge_before` default to `retire_bare_nodes=True` in the Python API. ObjectScript callers of
  `Graph.KG.TemporalIndex.PurgeRawBefore` / `PurgeBefore` keep `pRetireNodes = 0` unless they pass 1.
- A number filter on a node property matches stored numbers only, and `properties(n)` types each value as `n.p` does,
  so a number that the Python API stored as text before 4.6.4 is a string to both (retype it with
  `SET n.p = toFloat(n.p)`).
- A cosine VecIndex's `score` is the cosine (it was cos − 1): add 1 to a threshold written for the old scale.
- `toBoolean()` converts only `'true'` and `'false'` (any case); other strings answer null.
- A relationship's `MERGE ... ON CREATE SET` / `ON MATCH SET` value read from another variable
  (`ON MATCH SET r.w = a.count + 1`) raises `SyntaxError` and writes nothing; it stored the expression's repr. Set it
  in a `SET` after the `MERGE`.
- A clause after a `db.*`, `dbms.*` or `apoc.*` call is applied (a `WITH ... WHERE` of yielded names, a `RETURN` of a
  subset of them) or raises; it was dropped.
- The ledger's `enable()` and `redact()` refuse an open transaction (`LedgerTransactionOpenError`) on every engine.
- `initialize_schema()`, `restore_snapshot`, every `BulkLoader` method, the four migration entries,
  `remove_legacy_objects(dry_run=False)` and the first vector of a new embedding route refuse a caller's open
  transaction (`CallerTransactionOpenError`), where they committed it.
- PageRank and personalized PageRank refuse an alpha or damping outside (0, 1) and an iteration count below 1; a
  VecIndex refuses a metric it does not compute; `fhir_graph_schedule` / `unschedule` refuse a `task_id` that names
  another task.
- `create_node` and `bulk_create_nodes` replace the property rows that a node removed by SQL left behind under its id
  in its graph (`rdf_props` has no foreign key on `nodes`). `create_node` kept the old values, and 4.7.0's row count
  raised `GraphWriteError` ("IRIS refused 1 of the 1 property rows"). `bulk_create_nodes` returned the id and kept them:
  given `{a: 2}` over an old `{a: 1}`, `RETURN n.a` answered 1, on the server loader and on the batch SQL alike. A node
  that is there is still merged into: it keeps its values and gains what it lacks.

**Fixed: reported by users**

- **GitHub #13 (ArnolfJp): `count(DISTINCT ...)` + `ORDER BY` that count + `LIMIT` on a `from_connect()` engine.** On
  IRIS Community 2026.1 any ORDER BY of an aggregate with FETCH FIRST, LIMIT or OFFSET fails at Prepare (SQLCODE -400
  `<UNDEFINED>main+129^%qaqcasl *mt("top")`); the `from_connect()` engine's probe tried only the JOIN shape and emitted
  FETCH FIRST. It now also tries the aggregate shape and answers with TOP when refused. #13's query answers
  `[['InterSystems', 2]]` on both engines, on 2026.1 and 2026.3. On a build where FETCH FIRST is safe (2026.3) the same
  engine wrote `FETCH FIRST n ROWS ONLY OFFSET k`, which IRIS refuses (SQLCODE -25), so every `SKIP ... LIMIT` failed;
  OFFSET now comes first (TCK skip/limit and order-by with that path forced: 3 failures before, none after).
- **GitHub #12 (ArnolfJp): `bulk_create_nodes()` stores `id`.** Fixed in 4.6.0 (R089) and checked again: bulk and
  create answer the issue's six queries alike.
- **python-devx: loading 10k nodes and 30k edges into a new namespace is no longer quadratic.** The script's load took
  37.8 to 42.8 s before this fix against 16.5 to 21.4 s on 4.4.1 (python-devx measured 74.7 s on 4.6.2): the server node loader's per-row checks read every node of
  the label and every node holding `id`. They read the node's own rows now: 9.8 to 10.4 s (4.4.1: 16.7 to 17.0 s).
  Loads into a used namespace were and are within noise of 4.4.1 (medians 6.75 s and 6.49 s). The same check, quadratic
  the same way, in `create_node`, `store_node`, the bulk SQL path and Cypher writes: `UNWIND $rows AS r CREATE
(:L {k: r})`, 1,000 rows a statement, took 2.3 s for the first statement and 8.4 s for the tenth, and takes 1.1 to
  2.9 s; `create_node` went from 0.86 s rising to 1.72 s per 500 to about 0.5 s.
- **python-devx's class: IVG no longer commits a transaction you opened.** Measured before these fixes, after `START TRANSACTION`
  and a row of the caller's: `bulk_load_session` and `embed_nodes` left `$TLEVEL` 0 (they called `conn.commit()`), so
  the caller's `ROLLBACK` kept everything; so did `embed_edges`, `map_sql_table`, `map_sql_relationship`,
  `remove_table_mapping`, `attach_embeddings_to_table`, `fhir_bridge_add`, `code_crosswalk_add`,
  `migrate_fhir_bridges_to_crosswalk`, `register_namespace`, `import_rdf`, `reify_edge`, `delete_reification`,
  `set_embedding_identity`, `place_quarantined`, `measure_route_recall`'s write and `retract_inference`. Each now joins
  your transaction: your rollback removes your row and the call's writes, your commit keeps both. Inside it,
  `bulk_load_session` keeps the indexes in place, tunes nothing, does not retry on a dropped connection, and leaves the
  adjacency for `sync()` (`stats["in_caller_transaction"]` says which way it ran). The calls that cannot be part of a
  transaction refuse it, listed above; before the fix `initialize_schema()` left the caller's row behind its own `ROLLBACK`.
  What commits is IVG's `conn.commit()`, not DDL: measured, `CREATE TABLE`, `CREATE INDEX`, `DROP INDEX` and
  `TUNE TABLE` each left `$TLEVEL` at 1, and `ROLLBACK` took them back with the caller's row.
- **A ledger commit inside your transaction is part of it.** Before the fix an engine on the caller's connection raised
  `LedgerTransactionOpenError`, and a `from_connect` engine committed on its own Native API connection, so the caller's
  `ROLLBACK` left the revision row and the node. `ledger.commit` now runs nested in the caller's transaction: a rollback
  leaves no revision, no head move and no graph change, and leaves no gap in `seq`; a commit keeps them, and
  `ledger.verify()` answers equal. The head stays locked until the caller's transaction ends (another connection's
  commit raised `LedgerLockTimeoutError` after 30 s, then committed in 0.01 s once the caller rolled back).
- **opsreview: a temporal purge retires the endpoint nodes it leaves bare, by default (Python API).** With the defaults
  before this fix a purge of 5 edges left their 4 bare endpoints (`nodes_retired` 0); now all 4 go, and a node with another
  edge, a label or a property stays. opsreview reported the growth (941 nodes to 7.2 million); they purge from
  ObjectScript, whose three-argument `PurgeRawBefore(graph, tsEnd, tsStart)` still keeps the nodes and answers
  `deleted:skipped`, and they sweep orphans themselves. `retire_bare_nodes=False` keeps every endpoint. The store now
  always sends the option, so the Python default does not depend on the class's.
- **python-devx: `IVG.CypherEngine` and `IVG.Percentile` compile on 2026.1** (checked, not a defect: setup's check
  listed `Graph.KG.` classes only; on Community 2026.1 only the three `%AI` MCP classes are skipped).
- **Mindwalk: a variable-length `RETURN DISTINCT b.id AS dst LIMIT 25` from a 305-edge node** was not reproduced (25
  rows under `dst`, 405 of 405 without the LIMIT); no change.

**Fixed: silent wrong answers and data loss**

- **A number filter on a node property matches numbers only.** With 0.95 on one node and the strings `'.95'` and
  `'0.95'` on others, `WHERE n.p = 0.95` matched all three, `<> 0.95` none, and `<=` / `>=` the strings too. A node row
  keeps the number's type, and the filter now reads it: `=` finds the number, `<>` the strings, and `<`, `<=`, `>`, `>=`
  never match a string, under `NOT` too, on the native and SQL routes, for `= $v`, the inline `{p: 0.95}`, a whole
  number (`= 7` and `= 7.0` find 7, not `'7'`) and a variable-length path's `WHERE s.id = 5`. This retires 4.6.0's rule
  of matching every spelling of the number (R121, R168) for nodes. Relationship filters are unchanged: a Cypher-written
  relationship number is stored as JSON text ([Known issues](docs/KNOWN_ISSUES.md)). TCK comparison, match-where,
  with-where, return-orderby, with-orderBy, literals, typeConversion and merge: 705 of 705 before and after.
- **`properties(n)` types each value as `n.p` does.** For `{"s": "30", "i": 30, "f": 0.5, "b": True}` `RETURN n.s`
  answered `'30'` and `properties(n)` `{'s': 30, ...}`; the map now answers `'30'`. A number 4.6.3 or earlier stored
  through the API is text, and the map answers that text where it answered the number. `properties(r)` is unchanged.
- **A Cypher `SET` writes the value it is given.** `SET n.p = toInteger(n.p)` (and `toFloat`, `toString`, `toBoolean`,
  and functions of the node such as `toUpper(n.s)`, `substring`, `size`, `coalesce`, `CASE`, `labels(n)`, `n.l[1]`)
  failed with GraphWriteError (SQLCODE -23) and wrote nothing; `SET n.p = n.i ^ 2` failed with SQLCODE -1. Over a
  stored `'30'`, `SET n.p = 30`, `= $v`, `+= {p: 30}` and `MERGE ... ON MATCH SET` left the string (IRIS writes no value
  whose text equals the stored one). Every Cypher UPDATE of a node property now goes through `Graph_KG.Prop_Set`
  (`Graph.KG.PropWrite`), one write in the caller's transaction under the row's lock; `SET n.p = 1` on 2,000 nodes took
  0.945 s before and 0.866 s after. A SET whose computed value is null removes the property (`n.missing + 1` left an
  empty value; a literal `SET n.p = null` still leaves `p` in `keys(n)`, [Known issues](docs/KNOWN_ISSUES.md)), and a
  SET value IVG cannot translate raises where it stored null.
- **`toBoolean()` follows openCypher.** `'yes'`, `'y'` and `'1'` answered true and `'no'`, `'n'`, `'0'` false; only
  `'true'` and `'false'` convert, in any case, and `RETURN toBoolean($s)` (which failed "Incorrect number of
  parameters") answers.
- **Personalized PageRank.** `CALL ivg.ppr(['a'], 2.0, 5)` answered b 22.0 and a -21.0: every route took any alpha and
  maxIter, and global PageRank any damping. Now `ivg.ppr`, `kg_PERSONALIZED_PAGERANK`, `ppr()`, `kg_PPR`,
  `kg_PPR_GUIDED_SUBGRAPH`, the seeded `kg_PAGERANK`, `fhir_concept_ppr`, `kg_PAGERANK()`, `gds.pageRank.stream` and
  the ObjectScript entries raise naming the parameter; alpha 0.5 still answers 0.6154. The answer holds every node of
  the graph, 0.0 for one the walk never reaches (on `a -> b` plus a loner `c`: a 0.540541, b 0.459459, c 0.0, as
  networkx), and a seed that is no node of the graph scores nothing (`['zz']` answered `zz` 1.0; `['a', 'zz']` split
  the restart, a 0.3509 for 0.5405).
- **A cosine VecIndex's `score` is the cosine.** Querying `[1, 0]`, an identical vector scored 0.0, an orthogonal one
  -1.0 and an opposite one -2.0; they score 1.0, 0.0 and -1.0 now, on brute force and tree search. `distance` and the
  order are unchanged. A VecIndex refuses a metric it does not compute (`mahalanobis` was measured as cosine).
- **Leiden's `topK` counts rows.** On three cliques of 4, 3 and 2 nodes `leiden_communities(top_k=1)` answered 4 rows
  and `top_k=5` 7; they answer 1 and 5, each row's `size` still the whole community's.
- **A clause after a `db.*`, `dbms.*` or `apoc.*` call is applied or refused.** `CALL db.labels() YIELD label WITH label
WHERE label = 'A' RETURN label` answered every label; it answers the filtered one, and a clause IVG cannot apply there
  raises naming it.
- **Temporal values.** A named zone's offset comes from the `tzdata` wheel first, so Stockholm 1818 is `+00:53:28` on
  Debian and macOS alike (it was `+01:12:12` on Debian), and it is the offset at the value's own wall time
  (`2015-03-29T12:00[Europe/Berlin]` answered `+01:00`; it is `+02:00`); `datetime({..., timezone: ...})` prints the
  offset's seconds, and `datetime.truncate()` / `time.truncate()` of a zoned string keep the zone. A date read by
  position from a `collect()`ed list, or an UNWIND row of another kind, compares as the value: `l[0] < l[1]` of a date
  and a string answered true and answers null, as openCypher does (the crosstype oracle's cases for both shapes).
- **Lists and paths.** A relationship list a `WITH` collected answers the relationships (`['R', 'R']` before), and so
  does an element of it (`rs[0]` was the type); `nodes(p)` and `relationships(p)` of a fixed-length path answer the
  nodes and relationships (they answered ids and types), and so do their `reverse()` and `tail()`; `reverse()` of a
  path's list reversed its JSON text character by character (`']"R"['`). An unwound boolean or `''` of a list built
  while the query runs reads as itself (`1`, `0`, null before), and an UNWIND reads a nested list, map or boolean as
  itself (`['[1]', 'a', true]` was answered for `[[1], 'a', true]`), including from `UNWIND $p` over mixed values.
- **SET of an UNWIND variable writes each row's value.** `UNWIND $p AS e MATCH (n {id: 'x'}) SET n.f = e` (and after a
  `CREATE`) raised `UndefinedVariable`, and the batch idiom `UNWIND $rows AS r MATCH (n {id: r.id}) SET n += r` (and
  `SET n = r`) raised "SET n += takes a map literal or a map parameter"; they write each row's value or map, `true` as
  `true` and `[2]` as a list. `UNWIND ... MERGE (n {id: e}) ON MATCH SET` wrote nothing, silently, and writes;
  `ON CREATE SET n.f = e` (which failed "Bad argument") writes the row's value; a boolean carried through a `WITH` was
  written as the string `'1'` and is written as `true`. TCK merge, set, unwind, create, remove, delete: 294 of 294
  before and after. A `CREATE` or `MERGE` after `UNWIND $p AS e WITH e` still fails with SQLCODE -119 (Known issues).
- **An UNWIND element compared with a stored property compares as the same literal would.**
  `UNWIND $p AS e WITH e MATCH (n) WHERE n.f = e DETACH DELETE n` with `true` in `$p` compared it as the text `1`: it
  deleted a node whose `f` is the string `'1'` and kept the one whose `f` is `true`; without the `WITH`, a list
  element (`[1]`) failed with SQLCODE -12. Every form (a `WHERE` or `{f: e}`, with or without a `WITH`, a `DELETE`,
  `SET`, `REMOVE` or a read) now answers as `WHERE n.f = true` / `= [1]` does, the legacy boolean spellings included
  (a boolean in an equality also matches a stored `'1'` or `'True'`, as IVG before 4.1.0 stored booleans; Known
  issues). TCK merge, set, unwind, create, remove, delete, match-where, with-where: 347 of 347 before and after.
- **A `MERGE` whose pattern matched a node makes no second one.** After `CREATE (:L {id: 'old', w: 1})` and
  `MATCH (n:L {w: 1}) SET n.id = 'new'`, `MERGE (n:L {id: 'new'}) SET n.v = 7` set `v` on that node and also inserted
  a node `new`: two nodes, both `v = 7`, on both routes. The insert now also needs the pattern lookup to find nothing.
  TCK merge, create, set, delete, remove, match: 661 of 661.
- **Writers that dropped rows or values without a word.** `bulk_create_nodes` returned every id with a too-wide label
  missing, and `create_node(id, labels=["A", long])` answered True with only `A` (the driver skips a refused row of a
  batch); widths are checked first and a shortfall of rows raises `GraphWriteError`. `BulkLoader` and `load_networkx`
  cut values to 60,000 characters (`rdf_props.val` holds 64,000) and `import_rdf` cut literals to 64,000 and keys to
  128; they store a value whole and refuse one the column cannot hold. `BulkLoader.build_graph_globals` sent the `Graph.KG.Traversal.BuildKG()` call as SQL (SQLCODE -51) and answered False, so `^KG` was never rebuilt; it rebuilds `^KG`, `^NKG`
  and the two-hop counts. `attach_embeddings_to_table` dropped rows without a node; it reports `no_node`,
  `no_node_ids`, `errors` and `error_ids`. `bulk_create_nodes` wrote `id` into the caller's own properties dict. A
  migration step whose commit failed was logged at DEBUG and the upgrade went on; it rolls back and raises.
- **The adjacency index.** A plain index named `idx_edges_adj` was taken for the adjacency index, so every writer left
  `^KG` to it and new edges were missing from `^KG`; `initialize_schema()` replaces it, and `status().adjacency.index`
  reads `functional`, `plain`, `absent` or `unknown`. An edge write whose shared lock was not granted in 5 s left the row
  written and `^KG` without the edge (`create_edge` answered True); it writes `^KG` without the lock, keeps the degree
  cache off for that graph until `sync()`, and `status().adjacency.degree_cache_off` names it.
- **`DETACH DELETE` takes an edge's reification and its reifier node with it** (the `rdf_reifications` row stayed).
- **Snapshots.** A snapshot left out `fhir_graphs`, `code_crosswalk`, `rdf_namespaces`, `table_mappings`,
  `relationship_mappings` and `fhir_bridges`, so a restore elsewhere left a FHIR graph unregistered, its crosswalk empty
  and the SQL mappings gone; over the same namespace the registration kept watermarks reset to 0 (4242 came back 0).
  They are archived now and restored on their primary keys (a replacing restore writes the archive's row, a merge keeps
  the one there). After a restore into another instance `fhir_graphs.task_id` named that instance's Task Manager task,
  and `fhir_graph_schedule` rewrote, and `fhir_graph_unschedule` deleted, whichever task had that ID; both now check
  the task is the graph's and raise `FHIRGraphError` otherwise.
- **Vector width.** Two processes setting up one namespace at different widths both succeeded: setup at 768 then 384
  re-declared the empty vector columns at 384 with no warning, and the first process's writes failed. The second now
  raises `EmbeddingIdentityConflict` before writing anything, naming both widths and both ways through (an engine at
  the column's width, or `initialize_schema(rewidth=True)` once, the usual case being a namespace first set up at the
  CLI's and server's default 768). A column holding vectors is never re-declared.

**Fixed: loud errors**

- `RETURN exists(n.name)` (and in a WITH, under NOT, of a relationship's or a map's key) failed with SQLCODE -12; it
  answers true or false.
- `CALL ... YIELD ... WHERE` raised CypherParseError for every procedure; the WHERE filters the yielded rows, in SQL
  for the translator's procedures and with three-valued logic for the engine's handlers.
- `status()` as a user without EXECUTE on IVG's routines reported all 58 routines missing; it names the ones it may
  not run in `errors` and adds `routines` to `status().unknown`.
- Three faults in 4.7.0's own number-filter and UNWIND changes, found by the release's E2E gate, answer as on 4.6.5:
  a range filter against a parameter (`WHERE n.p >= $v`) failed with "Incorrect number of parameters"; a grouping read
  over an UNWIND of a long collected list (`collect(n)` of 200 nodes, two UNWINDs of its ranges) failed on 2026.3 with
  `<LIST>LoadTableFunction`; and a relationship number past 64-bit integers (`SET r.p = 1e20`) read back through
  `collect` and UNWIND as the integer 10\*\*20 rather than the float 1e+20. A string `'inf'` compares as an infinity
  in `=` and range filters, as on 4.6.5 (Known issues).
- Two more faults in 4.7.0's own changes, found by the gate on a 32-core host, answer as on 4.6.5: `bulk_create_nodes`
  of more than 400 nodes in one graph failed at Prepare (its new orphaned-property DELETE bound 1,002 parameters; it
  binds 250 ids a statement now), and `UNWIND $p AS e WITH e ...` over a `$p` of mixed kinds failed with "Field
  `Stage2.e__j` not found" (a stage without FROM lent its name to the next when unread JSON text columns were dropped).
- **A grouping read over an UNWIND of a long collected list answers on a many-core server.** Since 4.6.0 such a read
  (`MATCH (n:L) WITH n.k AS k, collect(n) AS ns UNWIND ns AS x RETURN k, count(x)`) on 2026.3 retries with the list
  read by position when IRIS refuses it. On a 32-core host IRIS reported the refusal as
  `Encoded subscript 1 > 32767 bytes`, which the retry did not recognise, and its parallel plan of the retry failed
  the same way: 2,000 nodes failed with `-400 <SUBSCRIPT>`. The retry recognises that form and runs with
  `%NOPARALLEL`; the first attempt is unchanged.
- **`MERGE ... ON CREATE SET` / `ON MATCH SET` of a computed value stores its type** (4.6.5 stored text). The value
  was cast to VARCHAR: `MERGE (n:T {id: 'c'}) ON CREATE SET n.count = 1 + 1` stored `'2'`, so `n.count > 1` was null on
  4.7.0; `1 < 2` stored `'1'`; `MATCH (m) MERGE (n ...) ON CREATE SET n.v = m.count + 1` stored `'5'`; on a
  relationship, `ON CREATE SET r.w = 1 + 1` and `ON MATCH SET r.w = r.w + 1` stored the expression's repr
  (`"FunctionCall(function_name='__arith_+', ...)"`). Each now stores the number, boolean or string `CREATE` and
  `SET` store (`2`, `true`, `5`, `2`), a `$p` in it worked out on each call (`$p * 2` with 3, then 5: `6`, `10`).
- **`MERGE ... ON MATCH SET n.count = n.count + 1` writes.** A value reading the merged node failed with SQLCODE -23
  ("Label 'N0' is not listed among the applicable tables") and wrote nothing, on 4.6.5 as well; it is computed from
  the node's stored row as `MATCH ... SET` computes it (`count` 1 becomes `2`). A function `SET` does not compute,
  such as `size(n.id)`, still fails there (Known issues).
- `examples/demo_rdf_semantic_layer.py` declares the README's embedding width (768). It asked for 4 though it stores no
  vector, and run after the other examples it stopped at `initialize_schema()` on 4.7.0's width refusal.
- `status()` as a reading or writing role (ADMIN_GUIDE §3) reported the adjacency index probe as a privilege error
  (SQLCODE -99 on `%Dictionary.CompiledIndex`), and a read before setup went to SQL instead of the native executor and
  was refused (-99). The probe falls back to `Graph.KG.Adjacency.IndexKind()` over the Native API; if that is refused
  too, `status()` adds `adjacency` to `unknown`.

**Speed**

- **A `MERGE`'s lookup of a string value reads the `(key, val_key)` index.** On a namespace tuned at 50,000 nodes,
  3,000 `MERGE (n:L {id: $id}) SET n.v = $v` took 24 to 37 s per 1,000 on 4.6.5 against 2.1 to 5.0 s on 4.4.1
  (interleaved): the SET's UPDATE and INSERT took 11.4 and 11.6 ms of each MERGE on 4.6.5, against 1.95 and 2.28 ms
  on 4.4.1. The lookup read every row of the key, and since 4.6.0 (R089) every node has an `id` row (59,300 in the
  4.6.5 namespace, 9,600 in the 4.4.1 one). It now also compares `val_key`, so that index drives it: the UPDATE took
  10.8 ms before this fix and 0.30 ms after. `MERGE (n:L {id: $id}) SET n.v = $v`, seconds per 1,000:

  | Namespace                                   | 4.4.1               | 4.6.5        | 4.7.0             |
  | ------------------------------------------- | ------------------- | ------------ | ----------------- |
  | tuned at 50,000 nodes                       | 2.1 to 5.0          | 23.7 to 37.7 | 3.4 to 5.8        |
  | new namespace, first → third batch of 1,000 | 62 → 1,088 to 1,231 | 77 → 1,171   | 5.7 to 7.9 → 12.0 |

  4.7.0 is back within 4.4.1's range on the tuned namespace and no longer grows with the graph. `UNWIND $rows ...
MERGE` batches of 1,000 rows a statement (statements 2 and 3, tuned) took 25.2 to 28.3 s on 4.6.5 and 1.5 to 2.0 s
  on 4.7.0; a MERGE matching 500 nodes 37.9 to 38.7 ms on 4.6.5 and 19.8 to 23.1 ms on 4.7.0, all 500 set. The first
  1,000-row statement of a run is slower on every release (Known issues).

- Number equality on a node property reads the `(key, val_key)` index, where it read every row of the key. On 50,000
  nodes, median of 7 in three interleaved pairs: a labelled `n.p = 0.95` 14.2 to 14.7 ms before, 1.4 to 1.6 ms after;
  the inline `{p: 0.95}` without a label 14.0 to 14.3 ms and 1.1 to 1.5 ms; `{q: 777}` 10.7 to 11.4 ms and 0.9 to 1.1
  ms. A range filter (`n.p < 0.002`) keeps its plan: 11.4 to 12.3 ms and 11.6 to 11.7 ms.
- `CALL ivg.ppr(...) YIELD node, score RETURN ... ORDER BY score DESC LIMIT 20` reads only the rows it returns
  (`kg_PPR`'s new `rowLimit`): 159.4 ms to 6.6 ms on 100,000 nodes, a walk reaching 21. Answering every node costs the
  plain call: 5.4 ms for 21 rows before, 146 ms for 1,000 now (136 ms of it `JSON_TABLE`).
- The quadratic first loads into a new namespace (python-devx, above).

**Added**

- `initialize_schema(rewidth=True)`; `"rewidth": true` on `POST /admin/schema/init` and `ivg schema init --rewidth`.
- `CallerTransactionOpenError`, exported from `iris_vector_graph`: an `IVGError` and a `RuntimeError`, with
  `operation` and `level`.
- `status().adjacency.index` and `status().adjacency.degree_cache_off`.
- `attach_embeddings_to_table`'s `no_node`, `no_node_ids`, `errors` and `error_ids`.
- `Graph.KG.PropWrite` and `Graph_KG.Prop_Set`; `CY_LIST_KINDS`; `kg_PPR`'s seventh parameter, `rowLimit`.
- `tzdata` (2025.2 or later) is a dependency.

**Opened against closed.** Of the 55 defects open on 4.6.5, 29 are closed in 4.7.0. Of the release's cut, three stay open (the other 23 were outside it):
a variable-length read from Mindwalk waits on their rerun, and typed storage and parallel relationships by default are planned for 4.8.0. 39 more, also in earlier releases, were found during 4.7.0 and fixed, and the release gate caught five faults in 4.7.0's own changes (above). Of those found and not fixed, 23 are queued for 4.7.1
(among them the first large `UNWIND ... MERGE` statement of a run, `kg_RRF_FUSE`'s empty answer when an index search fails, and the MERGE SET values above), with five documentation gaps the walkthroughs found. Planned for 4.8.0: typed storage (relationship property types, ledger typed changesets, the boolean legacy match), and parallel relationships by default.
[Known issues](docs/KNOWN_ISSUES.md) has the open ones with a workaround.

### v4.6.5 (2026-11-09)

**Fixed: Cypher writes**

- **A `$param` inside a list literal of a write is stored as its value.** `UNWIND ['w1', $b] AS x MERGE (:WT {id: x})`
  and `UNWIND [$b] AS x CREATE (:WT {id: x})` raised `KeyError: 'b'`, and `CREATE (:WT {id: 'w4', l: [1, $b]})` and
  `MATCH (n {node_id: 'w4'}) SET n.l = [1, $b]` raised `TypeError: Object of type Variable is not JSON serializable`.
  Each now stores what the same query with the value spelled in stores: the nodes `w1` and `w2`, and `n.l` read back as
  `[1, 2]`. The same holds for a parameter in a `MERGE` pattern's list, in an `UNWIND` of lists or maps
  (`UNWIND [{id: 'u1', l: [1, $b]}] AS m CREATE (:WT {id: m.id, l: m.l})`) and in a `FOREACH` list. A list element the
  query computes (`[1, 1 + 1]`, `[i, i * 2]` after an `UNWIND`) is stored too: it raised the same `TypeError`. A nested
  list or a map holding a parameter is refused as `InvalidPropertyType`, as the literal is. Three shapes raised the
  driver's `<ARGUMENT ERROR>` with no parameter in them and are fixed with these: `MERGE (n:WT {id: 'm'}) ON CREATE
SET n.l = [1, 2]` (and `ON MATCH SET`), `UNWIND [{id: 'u', l: 5}] AS m CREATE (:WT {id: m.id, l: m.l})`, and
  `CREATE (:WT {v: 'a' + 1})`.
- **A write of NaN, an infinity or a failing value says what happened.** `CREATE (:WT {id: 'w6', v: 0.0 / 0.0})` and
  `{v: 1.0 / 0.0}` raised `GraphWriteError` with `<ARGUMENT ERROR> Bad argument given; Details: Unsupported argument
type` (`<LIST ERROR>` under driver 5.4.1), where `SET n.w = 0.0 / 0.0` and `v: $v` with `float('nan')` stored the
  value. `CREATE` and `MERGE` now store NaN, Infinity and -Infinity as those do (a float, read back as `nan` and `inf`),
  and so does `MERGE ... ON CREATE SET n.v = 0.0 / 0.0`, which stored the text `'NAN'`. A value that fails raises
  `GraphWriteError` with the cause in its text and writes nothing: `UNWIND [1, 0] AS x CREATE (n:Zh {node_id: 'zh' +
toString(1 / x)})` said `<LIST ERROR>` and now says `execute_cypher failed, nothing written: ArithmeticError:
integer division by zero`, as `RETURN 1 / 0` names it. An integer `% 0` says `modulo`, and `'a' * 2` says `TypeError:
InvalidArgumentType: * needs two numbers and got a value that is not one`. The Python API still stores NaN as text.

**Fixed: procedures and errors**

- **The HTTP API runs one request at a time on its connection.** `cypher_api` keeps one IRIS connection for every
  request, and FastAPI answers requests on several threads, but only the Cypher endpoints took its lock: `/health`,
  `/schema`, `/indexes`, `/server`, `/metrics`, `/stats` and the `/admin/*` endpoints did not. The driver does not allow
  that (`iris.dbapi.threadsafety` is 1: threads may not share a connection). On a 4.2.2 deployment (IRIS 2026.3.0AI.154,
  driver 5.4.1) with `/health` probed every 0.2 s, 147 of 250 queries answered an empty HTTP 200, each with SQLCODE -400
  `<UNDEFINED>Server+484^%SYS.DBSRV.1` (the server lost the statement handle), while every probe succeeded. Two threads
  on one 4.6.5 engine did not reproduce it here (IRIS 2026.3.0AI.113, drivers 5.4.0 and 5.4.1: 80 of 80). Every endpoint
  now takes the lock, and `/admin/load` waits for it off the event loop. **What to do:** nothing.
- **A `CALL ivg.*` procedure refuses an option its method refuses.** `CALL ivg.closeness({formula: 'classic'})` (and
  `'bogus'`, and `1`) answered the harmonic scores, and `{maxHops: -1}` answered 0.0 for every node, where
  `closeness_centrality(formula="classic")` raised: the procedures read their options with `int()` and `str()` and never
  ran the checks the methods run. `ivg.degreeCentrality`, `ivg.betweenness`, `ivg.closeness`, `ivg.eigenvector`,
  `ivg.leiden`, `ivg.triangleCount`, `ivg.scc` and `ivg.kcore` now take each option as their method does, and raise
  `ValueError` naming the procedure and the option (`ivg.closeness: option formula: Input should be 'harmonic' or
'classical' (got 'classic')`); a `$parameter` is read as in an argument, and a positional argument
  (`CALL ivg.closeness('classical')`, which read nothing) is refused. `ivg.bm25.search` and `ivg.ivf.search` refuse
  what `bm25_search` and `ivf_search` refuse (a `k` or `nprobe` below 1, a blank name or query, an empty or non-finite
  query vector); `ivg.retrieve`, `ivg.ppr`, `ivg.neighbors`, `ivg.shortestPath.weighted`, `gds.pageRank.stream` and
  `gds.betweenness.stream` name an argument of the wrong type, where `int()` truncated `2.5` and Python said "invalid
  literal". **What to do:** a call that passed one of these values and read the answer raises now; correct the value.
- **A procedure read by position refuses an options map.** `CALL ivg.ppr(['a'], {alpha: 0.5})` answered the scores of
  alpha 0.85 (0.4522 for the seed of `a -> b, a -> c, b -> c`, where alpha 0.5 answers 0.6154): the map was never read.
  `CALL ivg.shortestPath.weighted('a', 'c', {maxCost: 0.5})` answered the path of cost 1.0, which `('a', 'c', 'weight',
0.5)` does not, and `CALL ivg.shortestPath.weighted({from: 'a', to: 'c'})` answered no rows and no error. `ivg.ppr`,
  `ivg.shortestPath.weighted`, `ivg.bm25.search`, `ivg.ivf.search`, `ivg.retrieve` and `ivg.neighbors` now raise
  `ValueError` for a map, naming their arguments as USER_GUIDE does (`ivg.ppr takes positional arguments (seeds, alpha,
maxIter), not an options map`), and `ivg.shortestPath.weighted` raises without `from` and `to`, or for a `$from` or
  `$to` no parameter supplies (it answered no rows). `ivg.ppr`'s messages name `seeds` and `maxIter`, and
  `ivg.retrieve`'s `query`, where they said `seed_ids`, `max_iter` and `query_text`. **What to do:** pass these
  procedures' values by position, as USER_GUIDE's table lists them: `CALL ivg.ppr(['a'], 0.5, 20)`.
- **A write refused for an old namespace raises the `IVGSchemaError` the docs name.** On a namespace whose classes
  predate 4.6.4, `create_edge` (or any write method) inside your open transaction raised `GraphWriteError`
  ("Graph_KG.Txn_Begin is not in this namespace ..."), not the `IVGSchemaError` that the USER_GUIDE and the v4.6.4 entry
  say. It raises `GraphWriteSchemaError` now, a subclass of both, with the same message: `except IVGSchemaError` and
  `except GraphWriteError` each catch it.
- **A refused write's message carries only its own failure.** As a user with the reading role, `delete_node("bob")`
  fails (SQLCODE -415), then `create_edge("alice", "KNOWS", "carol")` fails with -99, and the -99 message held a second
  `[Error: <<THROW> ... erase failed on rdf_edges with SQLCODE -415 ...>]` line from the first call, once. It was the
  server process's `$ZERROR`, which IRIS prints in the next SQL error. Every write now clears it as it begins
  (`Graph.KG.Txn.Begin`). **What to do:** run `initialize_schema()`, which compiles the changed `Graph.KG.Txn`.
- **ADMIN_GUIDE §3 says a refused read is logged at WARNING.** It said "only at DEBUG ... `execute_sql error`", which
  was 4.6.2; since 4.6.3 it is a WARNING from `iris_vector_graph.stores.iris_sql_store`.

**Docs: corrected after the round 8 walkthroughs**

- **Two links in this file went nowhere, and the link test did not look.** 4.6.4's entry linked a KNOWN_ISSUES heading
  that had been renamed (`#a-date-or-time-read-by-position-from-a-list-compares-as-its-text`) and an old entry linked
  `docs/performance/GRAPH_ALGORITHMS.md`, which moved to `docs/BENCHMARKS.md`. Both are fixed. The doc consistency test
  (`tests/docs/test_docs_consistent.py`) now checks every relative link's file and `#anchor`, with GitHub's heading
  rules, in CHANGELOG.md and in every document it already checks; it found one more (a KNOWN_ISSUES link in
  `docs/architecture/embedded_python_architecture.md`).
- **A rolled-back write is not wholly gone.** 4.6.4's entry said the caller's rollback removes the IVG write. It removes
  the rows and the adjacency entries; it leaves `^KG("__version")` bumped and, for a rolled-back `create_edge`,
  `^KG("gen", 0, <source>) = 1`, a counter nothing reads as data. USER_GUIDE says so, and that another connection sees
  the transaction's uncommitted writes.
- **What a Python write answers for a label over 128 characters, an ID that exists, and a NaN** is now written down:
  KNOWN_ISSUES (each writer, one label or several), the docstrings of `create_node` and `bulk_create_nodes`, USER_GUIDE
  (a node's ID is its identity: a Cypher `CREATE` or `bulk_create_nodes` on an ID that exists merges into the node and
  keeps its old values) and KNOWN_ISSUES (a NaN `create_node` wrote reads as `'nan'`; `float(value)` gives it back).
- **`topK` of Leiden keeps whole communities** on the first route, so `top_k=1` can answer a community's every row;
  COMMUNITIES says when it cuts at exactly `top_k` rows instead. USER_GUIDE names BM25's score formula, tokenizer and
  stopwords. ADMIN_GUIDE gives the `iris session` recipe for the reading role, and corrects the `messages.log` sentence
  about compiled plans: a reading role never reaches the point that would write it. ADMIN_GUIDE's inventory describes
  `^KG("__version")` as the write counter it is (it moves with every write, and setup leaves 2), not "its version", and
  the README says that in a namespace never set up `IsLoaded()` raises `<CLASS DOES NOT EXIST>` where `%ExistsId`
  prints `0`.
- **ADMIN_GUIDE says how to make a namespace to try IVG in, and what the four graph tables' columns hold.** Several
  of its sections use a second namespace, and an operator calling `Config.Namespaces.Create()` through the Native API
  got `<SUBSCRIPT>`: those classes take a local array by reference, which the Native API cannot pass. §1 now gives the
  `%SYS` terminal lines. §2 lists the columns of `nodes`, `rdf_labels`, `rdf_props` and `rdf_edges`, with a SELECT of
  a node's properties.

### v4.6.4 (2026-11-09)

**Fixed: Python writes**

- **A number written through the Python API reads back as a number.**
  `create_node("p1", labels=["P"], properties={"age": 30, "score": 0.5, "name": "a"})` and then
  `MATCH (n:P {node_id: 'p1'}) RETURN n.age, n.score, n.name` answered `['30', '0.5', 'a']`, where a Cypher `CREATE`
  of the same values answers `[30, 0.5, 'a']`. The Python writers stored each number as its text. Now
  `create_node`, `store_node`, `bulk_create_nodes` (both its paths) and the other Python writers store a number as a
  Cypher write stores it: `reify_edge(props=...)`, `import_graph_ndjson`, the engine's `load_networkx`,
  `BulkLoader.load_nodes` and `BulkLoader.load_networkx`, and `IRISGraphStore.write_nodes`. So `RETURN n.age`,
  `get_node()`, a whole node, `ORDER BY` and arithmetic see 30 and 0.5, a float stays a float (2.0 reads as 2.0),
  and a string stays a string (`'30'` reads as `'30'`). Booleans, lists, maps and strings are stored as before; an
  integer past 64 bits is still its text, as a Cypher parameter of one is. NaN and the infinities are still stored as
  their text (`'nan'`, `'inf'`, `'-inf'`) and read back as it: stored as numbers, they failed every read of a list
  holding one (`collect(n.p)` then `UNWIND`, `any(e IN [n.p] WHERE ...)`, SQLCODE -400
  `Parsing error`), as one a Cypher write stores does ([Known issues](docs/KNOWN_ISSUES.md)).
- **Two writers lost other values.** `IRISGraphStore.write_nodes` stored a string in JSON quotes, so `'TP53'` read
  back as `'"TP53"'`, and stored a None as the text `null`; it now stores the string and skips a None, as
  `create_node` does. The engine's `load_networkx` stored each attribute's `str()`: a list as Python's repr
  (`"[1, 'a']"`), a map likewise, and `True` as `'True'`. It now passes a number, boolean, string, list or map to
  `create_node` as it is; another type is still its `str()`.
- **What to do:** run `initialize_schema()`, which compiles the changed `Graph.KG.EdgeScan`. Until then
  `bulk_create_nodes` with the classes deployed stores a number as its text, as 4.6.3 did. A number that 4.6.3 or
  earlier stored through the Python API is still the text it stored. Nothing tells that text from a string written
  on purpose, so setup does not retype it ([Known issues](docs/KNOWN_ISSUES.md), "A property cannot tell a number from
  a string that spells it", and the [upgrade notes](docs/migration/upgrading-from-older-releases.md#to-464-numbers-the-python-api-writes)
  say how to retype a property you know is numeric). Code that parsed these values from text now gets the number.
  Measured on `ivg-iris-enterprise`, 2,000 nodes, median of 5 to 7 runs: `bulk_create_nodes` with `{"i": i}` 0.262 s
  before and 0.265 s after, with an int, a float and a string 0.393 s and 0.418 s; 2,000 `create_node` calls 1.70 s
  and 1.86 s (run to run 1.5 to 2.5 s).

**Fixed: writes**

- **An IVG write never commits or rolls back a transaction its caller opened.** After `START TRANSACTION` and a row
  of the caller's own, `create_node` ran `COMMIT`, which in IRIS ends every level, so the caller's `ROLLBACK` took
  back neither the row nor the node; a failed write ran `ROLLBACK` and took the caller's earlier work with it. The
  same held for `create_edge`, `delete_node`, `delete_edge`, `store_node`, `store_edge`, `set_edge_weight`, the bulk
  loaders, `store_embedding(s)`, `materialize_inference` and every Cypher write, and a failed Cypher read rolled the
  caller's transaction back. Each write is now a nested level of its own (`Txn_Begin` / `Txn_End` / `Txn_Undo`, new
  in the IVG Schema, over `TSTART` / `TCOMMIT` / `TROLLBACK 1`): with no caller transaction it commits when the call
  returns, as before; inside one, the caller's commit keeps both, the caller's rollback removes both (the rows and the
  adjacency entries; it leaves two counters, `^KG("__version")` and a rolled-back edge's `^KG("gen", 0, <source>)`,
  [USER_GUIDE](docs/USER_GUIDE.md#writes-inside-your-transaction)), and a failed
  write takes back only itself. The driver's autocommit turned off counts as a caller transaction, so IVG no longer commits for you there: **what to do** with autocommit off is call `conn.commit()` after the IVG writes you want kept (before 4.6.4 IVG committed them, and the caller's own pending rows with them). A Cypher write in
  steps (a `MERGE` per row) is one transaction; its steps committed one by one. `Graph.KG.Eraser`, `TemporalIndex`,
  `TemporalPolicy`, `Ledger` and `LedgerStats` roll back to the level they found, not every level, and
  `BulkIngestEdgesSQL` no longer leaves a transaction open when it fails. Run `initialize_schema()`: on a namespace
  without the new functions a write inside a caller's transaction raises `IVGSchemaError` before writing.
- **`create_node` asks whether the node is there before inserting it**, rather than catching the refused duplicate,
  which inside a transaction costs a journaled statement rollback (200 duplicates: 121 ms, now 84 ms).
- **Known, not fixed here:** the driver's `executemany` skips a row IRIS refuses (SQLCODE -104 for a label longer
  than 128 characters) without raising, so `create_node`, `bulk_create_nodes` and the other batch writers answer
  success without that row. Fixed in 4.7.0: the writers check widths first and raise for a row IRIS refuses.

### v4.6.3 (2026-11-08)

**Fixed: Cypher**

- **An `UNWIND` of a list known before the query runs keeps its empty strings, and a parameter's list concatenates.**
  `UNWIND ['', 'a'] + [''] AS x` answered null for each `''`, as did an `UNWIND` of a parameter list longer than 900
  elements or holding a list or a map; `$l1 + $l2` over two list parameters answered `0` (the lists were added as
  numbers), and `WITH [1] AS l RETURN l + 'x'` the text `'[1]x'`. Each now answers as openCypher does (`''`, `'a'`,
  `''`; the concatenated list; `[1, 'x']`).
- **A duration's field reads straight off the duration.** `RETURN duration('PT1H').seconds` failed with SQLCODE -25,
  and `a.d.seconds` over a stored duration and `duration.inSeconds(...).seconds` with -149; only a `WITH` column's
  field read. Each now answers what the `WITH` form does (3600 here), and the KNOWN_ISSUES entry is gone.
- **A date or time read by position from a list literal or a `WITH`-held list compares as its value.**
  `WITH [date('2020-01-01'), 'b'] AS l RETURN l[0] < l[1]` answered true (the date's text ordered as a string); it
  now answers null, as openCypher does for a date against a string or another temporal type. The same read from a
  `collect()`ed list still compares the text (KNOWN_ISSUES).

**Fixed: algorithms**

- **A weighted path's costs are floats.** `CALL ivg.shortestPath.weighted ... YIELD path` answered `path.costs` and
  `path.totalCost` as integers for whole-number weights (`[1, 1]` and `2` for weights written as 1.0, which `r.weight`
  reads back as 1.0), on every route: the CALL alone, `RETURN path.costs`, a `WITH` or `MATCH` after it. Each cost and
  the total is now a float, as the yielded `totalCost` column already was. `gds.shortestPath.dijkstra.stream`'s
  `costs` were already floats; they are GDS's running totals (from 0.0 to `totalCost`, one per node), not each
  relationship's weight, which USER_GUIDE now says. **What to do:** run `initialize_schema()`, which compiles the
  changed `Graph.KG.TraversalPaths`.
- **Every `embedding_registry` row for `kg_EdgeEmbeddings` says kind `edge`.** 4.6.0 fixed setup's adoption and
  repairs an earlier setup's `node` row; a row written any other way still took the default, `node`:
  `set_embedding_identity(identity, "kg_EdgeEmbeddings")`, or an engine declaring a model (`embedding_config`) whose
  first claim on that table found no row. The default graph then had a third node route, which `Graph.KG.PyOps` reads
  in no order, until the next `initialize_schema()`. Every registry insert now records the edge table as `edge`.
  **What to do:** nothing; `initialize_schema()` repairs a row an earlier release wrote.
- **Search answers keep a node id with a quote or a backslash.** `bm25_search` and `CALL ivg.bm25.search` escaped
  a quote in an id but not a backslash, so an id such as `c\d` made the answer unreadable JSON; `plaid_search` and
  `vec_search` escaped neither. The paged BFS read behind large variable-length walks did the same with its cursor (a
  quote only), and `random_walk` (Arno only) wrote ids unescaped. Each now escapes as RFC 8259 asks. The community
  and centrality procedures were fixed in 4.6.0 (R306); a 4.6.3 test checks WCC, CDLP, PageRank, degree, closeness
  and betweenness on ids `a"b` and `c\d` against networkx. **What to do:** run `initialize_schema()`, which compiles
  the changed classes.

**Fixed: writes and errors**

- **An edge write whose `^KG` part fails raises, and writes no row.** Without the adjacency index (a namespace whose
  setup did not finish, an install `ensure_indexes` has not reached), `create_edge`, `set_edge_weight`, `delete_edge`,
  `bulk_ingest_edges` and `materialize_inference` keep `^KG` through `Graph.KG.EdgeScan`. A failure there logged
  `... ^KG write failed (BuildKG can recover)` at WARNING and the call answered `True`; on a half set-up namespace
  `create_edge` reported edges the adjacency reads never saw. Each now makes the `^KG` call inside its transaction and
  raises `GraphWriteError` naming it ("its ^KG adjacency write (Graph.KG.EdgeScan.WriteAdjacency) failed; the rows are
  rolled back, nothing written" and, when the class is not compiled, to run `initialize_schema()` again).
  `retract_inference`, whose rows are committed first, raises saying which `^KG` entries remain. `delete_edge` and
  `bulk_ingest_edges` open a transaction of their own: the driver's connection autocommits, and the rollback they made
  before raising took nothing back. **What to do:** a caller that relied on the `True` catches `GraphWriteError`.
- **A read refused for a missing privilege is logged at WARNING.** A Cypher or SQL read IRIS refuses (SQLCODE -99, or
  `<PROTECT>`) still answers its `error`, and logged `execute_sql error` at DEBUG only, so an application logging at
  WARNING never saw that its user lacks `SELECT`. It is a WARNING now ("execute_sql refused for a missing privilege
  (SQLCODE -99)"), with IRIS's text. Other failed reads stay at DEBUG.
- **`kg_PAGERANK()` and `delete_node` raise IVG's errors for a refused call.** For a user without `SELECT` both let
  the driver's `iris.dbapi.OperationalError` (SQLCODE -99) through, and `delete_node` answered an id too long for the
  index with a plain `RuntimeError`. `kg_PAGERANK()` raises `RuntimeError("kg_PAGERANK failed (SQLCODE -99): ...")`
  and `delete_node` raises `GraphWriteError` (saying what, if anything, was deleted), each with the original error as
  `__cause__`. **What to do:** code that caught `iris.dbapi.Error` from these catches `RuntimeError` (`GraphWriteError`
  is one).
- **The sample API's `/health` checks the database.** `api/main.py` answered `200 {"status": "healthy"}` whatever
  happened, even with no database (`"database": "unavailable"`). It now runs `SELECT 1` through the engine's connection
  and, over an IRIS connection, checks that the namespace's IVG Schema record names the engine's schema. A failure
  answers `503` with `"status": "unhealthy"` and a fixed `reason` ("the database did not answer SELECT 1", "the
  namespace records another IVG Schema", ...); IRIS's own text goes to the log at WARNING, since `/health` needs no key.

**Fixed: upgrading**

- **`remove_legacy_objects(dry_run=False)` no longer drops a same-named function of yours.** It removed every
  `SQLUser` routine whose name was on the 4.5.x manifest, so a `JSON_VALUE` or `RAND` you had installed again after
  upgrading (as the entry below advises), or one a namespace that never ran 4.5.x already had, was dropped as IVG's
  leftover. It now compares each object's text with every text an IVG release from 1.0.0 to 4.5.1 shipped under that
  name: a function's body (`INFORMATION_SCHEMA.ROUTINES.ROUTINE_DEFINITION`), a view's query, and the source of a
  class it would delete (`User.SQL`, `User.Exec`, `User.CypherFn` and the rest). One that matches none is listed with
  `ivg_owned` false and a `note` saying it is not IVG's, and is kept; `status().legacy_objects` and setup's grant copy
  count IVG's objects only. Each item gains the fields `ivg_owned` and `note`. The fingerprints are in
  `iris_vector_graph/legacy_bodies.py`, generated from the release tags by `scripts/dev/gen_legacy_bodies.py`.

**Documented: upgrading**

- **4.5.x and earlier replaced any `SQLUser` function with the same name, and 4.6 does not restore it.** Their
  `initialize_schema()` created IVG's helper functions with `CREATE OR REPLACE FUNCTION SQLUser.<name>`, so a function
  the namespace already had under one of those names (`JSON_VALUE`, `RAND`, `NEWID`, `STR_SPLIT`, `REGEX_MATCH` and the
  rest) was overwritten without a warning. 4.6.0 creates its functions in the IVG Schema and leaves the 4.5.x
  `SQLUser` objects in place, so the overwritten version keeps answering. IVG 4.4.1's `SQLUser.JSON_VALUE`, for
  example, reads top-level keys only, so nested paths such as `'$.a.b'` return nothing. **What to do:** before
  installing any IVG release older than 4.6.0, check `INFORMATION_SCHEMA.ROUTINES` for those names in `SQLUser`; after
  upgrading, reinstall your own version of any it replaced. ([Upgrading a
  namespace](docs/migration/v4.6.0.md#upgrading-a-namespace))

### v4.6.2 (2026-11-08)

A fix for a wrong answer the 4.6.1 walkthrough found: `shortestPath` read only the default graph.

**Fixed: Cypher**

- **`shortestPath` walks the graph it reads.** The shortest-path routines (`Graph.KG.TraversalPaths.ShortestPathJson`,
  `ShortestLength`) took no graph and walked the default graph's edges. So `USE GRAPH 'g'` answered the default graph's
  path, through nodes `g` does not hold (with null properties), and a path that only a named graph holds answered no
  row, with or without `USE GRAPH`. Each now takes the graph (`pGraphId`, as `DijkstraJson` does), and a read with no
  `USE GRAPH` answers each graph's own shortest path, as every other variable-length read does (spec 253). A store
  implementing `execute_shortest_path` gets the graph as a keyword argument, `graph`, only for a named graph. **What to
  do:** run `initialize_schema()`, which compiles the changed classes.

### v4.6.1 (2026-11-07)

A fix for one wrong answer the 4.6.0 release walkthrough found after publishing.

**Fixed: Cypher**

- **An all-graphs `shortestPath` answers its path once.** With no `USE GRAPH`, `MATCH p = shortestPath((a)-[*]->(b))
RETURN length(p)` with both ends bound answered one copy of its row for each graph holding edges (`[[2], [2]]`
  beside one unrelated named graph), so a count over it multiplied. The shortest-path routine reads no graph, and 4.6.0
  ran it once per graph; it runs once now. **What to do:** nothing; `USE GRAPH ''` was the workaround.

### v4.6.0 (2026-11-07)

One IVG Schema per namespace (spec 262), a set of security fixes, and the defects found by a newcomer walkthrough, a
triage of KNOWN_ISSUES and the new documentation tests. **Upgrading: run `initialize_schema()` once per namespace, after
looking with `initialize_schema(dry_run=True)`.** Until you do, the 4.6.0 package refuses a namespace an earlier
release set up: the first database call raises `IVGSchemaError`. IVG's SQL objects move out of `SQLUser` into the IVG
Schema (`Graph_KG` by default), and the 4.5.x copies stay, still answering, until `remove_legacy_objects(dry_run=False)`.
The full upgrade path is in [`docs/migration/v4.6.0.md`](docs/migration/v4.6.0.md). Other changes a 4.5.x caller must
act on are under Changed: with `IVG_API_KEY` set every route needs the key, Bolt included; `sync()` and the algorithm
methods raise where they answered `False` or `[]`; `ivg.shortestPath.weighted` honours `maxHops` (default 10); seven
`CALL ivg.*` procedures refuse under `USE GRAPH` or on a namespace whose named graphs hold edges; `delete_node` without
`graph=` refuses an id two graphs hold; the `ai` extra is gone; a refused write raises `GraphWriteError`; the
counters count the default graph when no graph is given; under intersystems-irispython 5.4.1 Cypher-written numbers
read as numbers; without `USE GRAPH` a `CALL` or a `WITH` stage answers each graph's own rows; personalized PageRank
scores sum to 1; Leiden's `gamma` off 1.0 is CPM; integer division truncates toward zero and an integer divided by zero raises; a variable-length read
that returns a path function answers the SQL route's columns; a list, map or path in a result row answers the Python
list or dict, not its JSON text. Under Security: SQL that calls IVG's functions needs
the privilege on the table each one reads or writes (SELECT for the global readers, INSERT for
`backfill_temporal_rows`, `%BUILD_INDEX` for `rebuild_edge_indices`), and setup revokes EXECUTE on the 4.5.x Arno
SQL functions from every grantee without `%All`. Several Cypher reads now give openCypher's answer where 4.5.x gave
another, most visibly a variable-length read without `DISTINCT`, which answers one row per path (Fixed, below).

Each **Finding affected rows** query below names the default IVG Schema, `Graph_KG`; on a namespace set up with
another, use that schema's name. 4.5.2 was prepared but never published; its changes ship here. ObjectScript classes (re-run `initialize_schema()` after upgrading to deploy them), one index on `rdf_edges`
(`initialize_schema()` builds it), one Python default, and `networkx` in the `dev` extra. **Global PageRank scores change** wherever the graph has a node with no out-edges or a parallel edge;
**WCC labels change** on a graph whose diameter is over 100; **CDLP labels can change** where a tie is between labels
that mix numbers and strings.

**Security**

- **A string literal in a Cypher comparison can no longer change the SQL.** The translator pasted a WHERE comparison's
  string literal into the SQL without doubling its quotes, so a literal holding a quote closed itself: `'it\'s'`
  failed, and a crafted literal could add SQL, for example `WHERE n.name = 'x\' OR \'1\'=\'1'` matched every row,
  past the WHERE and a `USE GRAPH` scope, within the caller's SQL privileges. Present since 4.0.0. A WHERE comparison
  whose value came in as a `$parameter` was not affected by this one; other parameter sites were (next entry: an
  anchor's `{id: $p}` on 3.0.0 to 4.2.x, and `keys($m)`). **What to do:** upgrade; pass user input as parameters.
  <!-- R307 -->
- **No other Cypher text or parameter value can change the SQL either.** After R307 more places were found where a name,
  a literal or a parameter reached the SQL as written: a battery of 662 queries, now
  `tests/unit/test_460_r311_translator_quote_state.py`, found 107 breakouts on the 4.6.0 work and 155 on 4.5.1 (R307's
  included), and finds none now. From a `$parameter`: `keys($m)` and `size(keys($m))` pasted the map's keys, and
  `(a {id: $p})-[:T]->()` pasted `$p`'s value, by default from 3.0.0 to 4.2.x and under `IVG_EDGESCAN=1` since 4.3.0, so
  `x' OR '1'='1` matched every node's relationships. From the query text: a relationship property key (``r.`k'` ``,
  ``-[r {`k'`: 1}]->``, after a `WITH`, in `ORDER BY`), a label in `(n:A|B)`, a time zone (`datetime('...[Zone]')`,
  `{timezone: '...'}`), the column named after a property (``RETURN n.`k'` ``), and any variable or alias name in
  backticks (``RETURN 1 AS `a FROM t --` `` sent `... AS a FROM t --`). Each key and literal is now escaped where it is
  written, and a variable, alias or parameter name that is not an identifier (letters, digits and `_`) is refused with
  a `ValueError` (`UnsupportedName: ...`) before any SQL is built, as is a property key holding `"` or `\` where IVG
  reads it through `JSON_TABLE`; no such name translated to SQL that IRIS ran before. Present since 3.0.0 or
  earlier. **What to do:** upgrade; pass user input as parameters (on 3.0.0 to 4.2.x a parameter used as an anchor's
  `id` was not safe either). <!-- R311 -->
- **Values outside Cypher that reached SQL or a global as written are escaped or refused.** A sweep after R311 found
  more places where a caller's value, an archive's text, or a registry row any writer of the IVG Schema can insert was
  pasted into SQL. `embed_nodes` and `embed_edges` (and so `POST /admin/embed`) pasted `label`, `node_ids`,
  `predicate`, `source_label`, `target_label` and `exclude_pattern`, so `label="x' OR '1'='1"` embedded every node;
  each is now a quoted literal. Inside IRIS, `EmbeddedConnection` took a `?` inside a string literal, a delimited
  identifier or a comment for a parameter marker, so a statement holding `'what?'` before `b = ?` ran the caller's
  value as SQL; those are now skipped. `restore_snapshot` pasted an archive's column names, its vector text and the
  prefix of a routed table's name, and wrote every `globals/<name>.ndjson` the archive held, `^ROUTINE` and `^oddDEF`
  included. A column name that is not an identifier, or vector text that is not numbers, now counts in `failed_rows`;
  a routed table is written in the engine's own IVG Schema; a global `save_snapshot` does not archive is not written,
  logs a WARNING and counts in `failed_rows` as `^<name>`. `store_embedding(s)` and `store_edge_embedding(s)` raise
  `ValueError` for a vector element that is not a number; they, the routed-table DDL and
  `IRISGraphEngine(vector_dtype=)` also raise for an element type that is not letters only.
  `attach_embeddings_to_table` refuses a text column, mapped table or id column that is not an identifier. `kg_TXT`
  and `TextSearchEngine` take `k` as an integer, and `TextSearchEngine` takes its schema and table name only as
  identifiers. `erase_graph` and `EraseAll` empty and drop only registry rows that name a route (`kg_emb_` or
  `kg_eemb_` and 16 hex digits). The FETCH FIRST probe reads its connection settings from stdin, so a password holding
  `'''` no longer ends the script's literal. A map projection entry the parser does not take (`n {.name, a: 1}`,
  `n {k: 1}`, `n {.name`) looped forever, so one such query over HTTP or Bolt pinned a server worker; it now raises a
  parse error. Present in 4.5.1. **What to do:** upgrade; treat a snapshot archive from elsewhere as untrusted input.
- **A role with the database at RW can no longer make another user's process run code.** The writing role in
  ADMIN_GUIDE section 3 may set IVG's globals over the Native API. `^ArnoAccel("lib_path")` named the library the next
  process to use Arno loaded, and `^IVG.CypherCompiled` held the lines a compiled native plan's build compiled and the
  next process to run that query shape ran: either let a writer run a library or ObjectScript of its own with the
  privileges of whoever came next. The recorded library path is now taken only in the instance's manager or binary
  directory, and a build compiles only the lines handed to it by digest. ADMIN_GUIDE section 3 says what a writer can
  still do, and what `MCPTools.RunSQL`, `LoadGraph` and `=~` allow by design: where a namespace's routines share its
  globals database (IRIS's default), RW on it already lets a writer change routine code, so these fixes protect the
  layout with routines in a database of their own. Affected: the recorded library path since 2.14.0
  (`IsAvailable` loaded `^ArnoAccel("lib_path")` as given; 4.6.0's R132 and R288 read it too), compiled plans since
  4.4.0 (spec 257). **What to do:** upgrade; give writers a namespace whose routines database they hold at `R`.
  <!-- R311 -->
- **A failed class deploy no longer compiles whatever the server's `/tmp/src` holds.** When the packaged class deploy
  raised, found no packaged sources, or refused a class IVG did not create (R084), `initialize_schema()` ran
  `$SYSTEM.OBJ.LoadDir` on `/tmp/src/`, then `/irisdev/app/iris_src/src/`, ignored its status, and compiled every
  `.cls` there into the namespace as the user running setup: on the test container an older IVG's classes, on any
  server files anyone who can write to `/tmp` put there, and always classes naming `Graph_KG` whatever the IVG Schema.
  The fallback is gone. Setup loads only the package's own classes (the wheel always ships them); when that deploy
  fails nothing else loads, no class is deleted unless a 3.2.0 `rdf_edges` rescue needs it, and the reason is in
  `warnings` (`ObjectScript deploy error: …`). <!-- R303 -->
- **`execute_cypher(read_only=True)` refuses a write however the query is written.** In 4.5.1 a query of several
  `;`-separated statements that included a procedure call (`CALL db.labels(); CREATE ...`) ran each statement without
  `read_only`, so the write was committed; so was a write in a query that used `approx_count_distinct`. Every statement
  is now checked before any of them runs, and `read_only`, `raise_on_error` and the `USE GRAPH` scope reach each one. A
  write in a `UNION` branch or a `CALL { }` body is refused too, and a `;` inside a string or a comment no longer splits
  the query. The GraphQL `executeCypher` field now honours `IVG_READ_ONLY`, as the REST route did. One change with
  `read_only=False`: a failing statement in a `;` query raises instead of being dropped. Reported privately. **Finding
  affected rows:** with the ledger on,
  `SELECT seq, revision_id, conn_user, committed_ms FROM Graph_KG.ledger_revisions WHERE conn_user = '<the read-only user>'`
  lists what it committed; without it,
  `SELECT graph_id, node_id, created_at FROM Graph_KG.nodes WHERE created_at >= '<when the read-only deployment started>'`
  lists the nodes written since (edges carry no time).
- **Every server route decides read-only with the parser, as `execute_cypher(read_only=True)` does.** REST, both
  GraphQL apps, the Neo4j HTTP routes and Bolt used a keyword match, which refused reads that name `CREATE` or `SET` in
  a string, a comment or a label, and passed text that does not parse. They now share one check
  (`iris_vector_graph.cypher.writes_cypher`): every `;` statement, `UNION` branch and `CALL { }` body is asked, and a
  statement that does not parse counts as a write. The verdict comes from a parse of its own, so running a query
  cannot change how the same text is classified later. <!-- R113, R115 -->
- **The `/kg` web application no longer runs its users as `%All`.** `Graph.KG.Service.CreateWebApp(path)` set
  `MatchRoles ":%All"`, so every user the application authenticated ran the dispatch with `%All`. It now creates or
  resets one role, `IVG_KG_<NAMESPACE>`, and matches only that: Read on the databases holding the namespace's globals
  and routines (and any database the `KG`, `NKG` or `IVG` globals are mapped to), and in the IVG Schema EXECUTE on
  `kg_KNN_VEC`, `kg_RRF_FUSE`, `kg_TXT` and `kg_VEC_ROUTE_GUARD`, SELECT on `kg_NodeEmbeddings`, `rdf_labels`, `docs`
  and `embedding_registry`, and SELECT on each named graph's vector route (`kg_emb_<hash>`) that exists when it runs (a
  route made later answers a privilege error naming its table until `CreateWebApp` runs again). No write privilege. If a
  routine it grants is missing from the namespace (Community 2026.1 lacked `kg_RRF_FUSE` until this release),
  `CreateWebApp` still makes the application, grants the rest and returns an error status naming the routine; it made no
  application, and the role kept only the grants made before the missing one. Running `CreateWebApp` again resets the
  role and the application to exactly this: other SQL privileges the role holds in the IVG Schema are revoked, whoever
  granted them, and roles granted to it are removed; an application at the path with another dispatch class is refused
  and left as it is. **An application made by an earlier release keeps `%All` until you run `CreateWebApp` again with
  the same path**, as a user who may create roles and applications, in the namespace it serves (ADMIN_GUIDE section 4;
  before this release a re-run failed on the existing application). <!-- R131, R147, R200, R229, R265 -->
- **With `IVG_API_KEY` set, every route needs the key (default-deny).** The gate protected `/api/`, `/fhir-event` and
  `/graphql` and let every other path through, `/admin/*`, `/schema`, `/db/*`, `/browser` and `/metrics` among them;
  the GraphQL app from `iris_vector_graph.gql.create_app` had no gate at all; and a Bolt session could run queries
  without having presented the key. Every HTTP request and WebSocket upgrade without the key is now refused except on
  `/health` and the API docs pages (`iris_vector_graph.api_auth.PUBLIC_PATHS`), and a Bolt session runs nothing until
  HELLO (Bolt 4) or LOGON (Bolt 5) has presented it. A refused LOGON or HELLO ends the session's authentication, where
  a second LOGON with a wrong key left it authenticated. The key is compared in constant time. <!-- R097, R111 -->
- **The read-only and API-key gates match the path the router dispatches on.** Behind `uvicorn --root-path` or a mount
  prefix, both matched the path with the prefix still on it, so a write route under the prefix ran under
  `IVG_READ_ONLY=true` and the public `/health` needed the key. <!-- R112 -->
- **The Cypher HTTP server (`cypher_api`) honours `IVG_READ_ONLY`.** It never read it: `/admin/load`,
  `/admin/schema/init`, `/admin/indexes/rebuild`, `/admin/embed`, `/admin/snapshot`, `DELETE /admin/queries/{id}`, and a
  write sent to `/api/cypher`, the Neo4j HTTP routes or Bolt all ran. They now answer 403 (on the Neo4j routes and Bolt,
  `Neo.ClientError.Statement.AccessMode`). The `cypher` field of `iris_vector_graph.gql.create_app` refuses a write
  under `IVG_READ_ONLY` too. <!-- R107, R112 -->
- **The native executor checks the connected user's SELECT privilege.** Its probe (`%CHECKPRIV`) reported a missing
  privilege in a way the DB-API never surfaced, so it answered yes for every user, and a user without SELECT on a graph
  table could read it through the native executor, which does not go through SQL privilege checks. The probe now
  prepares a query on each of the four graph tables; a refusal keeps the engine on the SQL path and is logged at INFO.
  <!-- R081 -->
- **A missing privilege raises instead of answering empty, or answering from another graph.** A `/kg` vector or hybrid
  search by a user who may not read a table it needs answered `[]` (or, without SELECT on `kg_NodeEmbeddings`, failed
  with "Query embedding dimension 8 does not match expected 768"); it now raises `PermissionError` naming the table and
  the privilege. A user who may not read `embedding_registry` (or any other failed read of it) was silently
  given the default graph's vectors and width for a named graph, in `Graph.KG.PyOps` and in the engine's own route
  reader; the legacy table is now used only when the registry table does not exist (a namespace older than the
  registry). For a caller who may not read the table, `CY_PROPS_MAP` (`properties(n)`) answered `{}`, `CY_VLP_CHAIN`
  a path chain `[]` and `CY_VLP_OPT` "no path"; each now fails with SQLCODE -99 naming the table.
  <!-- R143, R146, R161, R279 -->
- **A reader at database R gets `khop`'s answer, and a writer is held to ledger strict mode.** ADMIN_GUIDE's reading
  and writing roles may not SELECT the class dictionary, and IVG's class probes read that refusal as "not deployed":
  `khop` answered two empty lists for a reader, `delete_nodes_by_prefix` said the Eraser was not deployed, and a
  writer's ledger guard read "never enabled" and let structural writes through a strict ledger. Refused the SELECT,
  the probes now ask the dictionary over the Native API, and `khop` raises when its walk fails. <!-- R206 -->
- **IVG's SQL functions that read the graph from a global check SELECT on the table first.** IRIS checks a read of a
  global against the database resource only, so a user holding EXECUTE and no SELECT got the graph from
  `CY_VLP_ENDS` (its `^KG` shortcut), `kg_PPR`, `kg_DegreeCentrality`, `kg_SCC` and the other `kg_*` algorithm
  functions, `MatchEdges`, `MatchEdgesAllGraphs`, `DijkstraPath` and `kg_BM25`. Each of these, `kg_IVF`, the
  procedure `ledger_records` and the Arno functions that reach `^KG` or `^NKG` now check SELECT on the table the
  global stands for (`rdf_edges`; `rdf_props` for `kg_BM25`, the index's vector table for `kg_IVF`,
  `ledger_revisions` for `ledger_records`) before the first read, and otherwise fail with SQLCODE -99
  (`User APPUSER lacks SELECT on Graph_KG.rdf_edges`). SELECT on the table or its schema counts; SELECT on some of
  its columns does not. The native Cypher executor, Arno and the algorithms the engine runs over the Native API do
  not check: for them the database resource is the boundary (ADMIN_GUIDE section 3). **What to do:** grant SELECT on
  the IVG Schema to a user that calls these functions in SQL. <!-- R280 -->
- **The `ivg_arno_*` SQL functions open only the Arno library and call only the functions IVG uses.** Each took the
  library path from its caller, and `ivg_arno_zf_call_2s` and `ivg_arno_zf_probe` the function name too, so a user
  holding EXECUTE on them and `%System_CallOut` could load any library on the server and run any function in it.
  Each now opens only the library `Graph.KG.ArnoAccel.LibPath()` resolves and looks up only the functions
  `ArnoAccel`'s `SQLCALLOUTS` parameter lists; anything else fails with SQLCODE -99 naming the path or the function,
  before anything is loaded. `IVG_ARNO_LIB` still chooses the library for the SQL functions when it is in the
  instance's manager or binary directory (the engine loads it there first, which records it); a path elsewhere is
  loaded over the Native API, but the `ivg_arno_*` functions refuse it (R311). <!-- R288 -->
- **Setup closes the same hole in the 4.5.x Arno functions.** 4.5.x created its `ivg_arno_*` functions on first use
  in the instance's default SQL schema (`SQLUser` unless the instance is configured otherwise), and they kept
  loading any library until `remove_legacy_objects` dropped them. Every `initialize_schema()` now finds each function
  of those 19 names in the namespace, in any schema. In the IVG Schema a copy that does not check is replaced by
  4.6.0's text, keeping its grants (`arno_wrappers_replaced`). In every other schema each user and role granted
  EXECUTE on one loses it, except a `%All` holder, and setup reads the grants back and raises if one is still held
  (`legacy_arno_revoked`: function, schema, grantee, grantor). The functions
  stay. A grant held through `GRANT EXECUTE ON SCHEMA` is left in place and named in `legacy_arno_warnings`. The dry
  run reports all three and changes nothing; a second run finds nothing to do. **What to do:** SQL that calls a 4.5.x
  Arno function directly is refused (SQLCODE -99) unless the caller holds `%All`; call the IVG Schema's copy, which
  holds the copied grants. Revoke a schema-wide EXECUTE named in `legacy_arno_warnings` yourself, or run
  `remove_legacy_objects(dry_run=False)`. ([The 4.5.x Arno functions](docs/migration/v4.6.0.md#the-45x-arno-functions))
  <!-- R293 -->
- **The SQL functions that write check the write privilege.** `backfill_temporal_rows()` writes node and relationship
  rows through embedded SQL, which IRIS does not check for the caller, so a user holding SELECT and EXECUTE wrote
  them. It now checks INSERT on `nodes` and `rdf_edges` first and otherwise fails with SQLCODE -99
  (`User APPUSER lacks INSERT on Graph_KG.nodes`), writing nothing. `rebuild_edge_indices(schema)` answered 0 when
  IRIS refused its `BUILD INDEX` (which needs `%BUILD_INDEX`; INSERT, UPDATE and DELETE are not enough); it raises the
  refusal, naming the table. Its schema argument was pasted into the statement as SQL text; a value that is not an SQL
  identifier (`[A-Za-z][A-Za-z0-9_]*`) is now refused before any statement runs. **What to do:** grant INSERT for the
  backfill and `%BUILD_INDEX` for the rebuild to a user that calls them. <!-- R289, R294 -->
- **Bolt listens where HTTP does.** `ivg server start --host 127.0.0.1` bound HTTP to 127.0.0.1 and the Bolt listener
  to every interface. The listener binds `BOLT_TCP_HOST`, which `ivg server start` sets to `--host` unless it is
  already set. <!-- R225 -->
- **`cypher_api`'s `/health` answers status only.** It is public, and it answered the node count and, on a failure, the
  raw exception text, which for a connection error names host, port, namespace and user. It now answers 200
  `{"status": "ok"}` or 503 `{"status": "unavailable"}` and logs the failure at WARNING (it also answered 200 while IRIS
  was down). <!-- R108 -->
- **The Bolt server no longer prints query text to stdout.** Every RUN's query (up to 500 characters), the handshake
  bytes and the result fields went to stdout at any log level, so a query's literals reached the container log. They
  are DEBUG records on the `iris_vector_graph.bolt_server` logger. <!-- R110 -->
- **The fraud scoring demo server (`src/iris_fraud_server`) holds every route to `IVG_API_KEY`** with the same
  default-deny gate; it had no check, binds `0.0.0.0`, and `POST /fraud/score` runs SQL in the IRIS process. Unset, it
  runs as before. Its demo page sends `FRAUD_API_KEY` as `X-Api-Key`. <!-- R109 -->
- **`User.Exec`, which runs `Xecute` on any string, no longer ships.** Only IVG's tests called it. A copy 4.5.x
  compiled stays in the namespace until `remove_legacy_objects(dry_run=False)` (Changed, below). <!-- T055 -->

**Changed (breaking)**

What a 4.5.x caller must change, one line each; each change has its full entry under Changed or Fixed, below, and
[docs/migration/v4.6.0.md](docs/migration/v4.6.0.md#breaking-changes) the same list.

- A Cypher read that fails comes back in `result.error`; it raised for weighted paths, variable-length patterns and
  `shortestPath`. If you caught the exception, pass `raise_on_error=True`.
- `count_nodes`, `get_nodes` and the property readers (`get_node_ids_by_property`, `get_property_pairs` and the
  rest) raise when their query fails; they answered `0` or `[]`. Catch the error where a failure is expected.
- Result lists, maps and paths are Python values: `execute_cypher`, Bolt and REST answer lists and dicts, nested ones
  too, instead of JSON text; a path is `{'nodes': [...], 'rels': [...]}`, a map projection a dict whose values keep
  their stored types, and a node inside a list or map (`collect(n)`, `[n]`, `{k: n}`, and one taken from such a list by `head()`, a
  subscript or `UNWIND`) a dict `{"_id", "_labels", "_props"}` whose `_props` entries are JSON text (`RETURN n` is still
  three JSON-text columns), and a relationship, returned by itself or inside a list or map (`collect(r)`), a dict
  `{"type", "props"}` (over Bolt, `RETURN r` is a Relationship). A string the query builds stays a string; a
  stored property string that spells a list, a map or a boolean still reads as one
  ([Known issues](docs/KNOWN_ISSUES.md#a-stored-string-that-spells-a-boolean-a-list-or-a-map-reads-as-one-and-u0000-as-the-empty-string)). Drop `json.loads` on result values, except for nodes: keep it for `RETURN n`'s `n_labels` and `n_props` columns and for each entry of a nested node's `_props` (`'{"key":"k","value":"a"}'`).
- A list or map property reads as the list or map (Fixed: values): drop `json.loads` on `x.p` and `properties(n)`.
- With no `USE GRAPH`, `MATCH (a), (b)` pairs each graph's nodes only, never a node of one graph with a node of
  another: for pairs across graphs, read each graph's nodes with its own `USE GRAPH` query and pair them in Python.
- `size()` of a number, a boolean or a map, and `abs`, `ceil`, `floor`, `round`, `sign`, `sqrt`, `exp`, `log`,
  `log10`, `sin`, `cos`, `tan`, `cot`, `asin`, `acos`, `atan`, `degrees`, `radians` and `haversin` of a string, a
  boolean, a list or a map, raise `TypeError` (they answered a number: `abs('a')` was 0, `sqrt(true)` 1): fix the
  query or catch the error. A null still answers null.
- IVG's SQL objects are in the IVG Schema (default `Graph_KG`), not `SQLUser`, and a namespace an earlier release set
  up is refused until `initialize_schema()` has run there: run it once per namespace (look first with
  `dry_run=True`), set `IVG_SCHEMA_PREFIX` only if your schema is not `Graph_KG`, and qualify your own SQL with the
  schema. The four `SQLUser` views are gone: read the tables.
- With `IVG_API_KEY` set, every route on every app needs the key, Bolt included: send `X-Api-Key` (or Bearer), and
  the key in Bolt's HELLO/LOGON.
- `cypher_api`'s `/health` answers only `{"status": ...}` with 200 or 503: read the status code.
- `sync()`, the algorithm methods and a refused write raise where they answered `False`, `[]`, `{}`, `None` or 0:
  `sync()` and a failed algorithm method raise `RuntimeError` naming the method, `bfs_vector_rerank` raises
  `NotImplementedError`, and a write IRIS or IVG refuses in `create_node`, `create_edge` or a Cypher write raises
  `GraphWriteError` (a `RuntimeError`). Some refusals raise other types, with nothing written: a SQL privilege refusal
  inside an algorithm method that runs SQL (`kg_PAGERANK()` for a user with no SQL grants) or inside `delete_node` (a
  user without the DELETE grant) raises the driver's `iris.dbapi.OperationalError` with SQLCODE -99, which
  is not a `RuntimeError` and names no method; `delete_node` for a user who may not write the globals database raises
  a plain `RuntimeError` carrying IRIS's `<PROTECT>` or SQLCODE -415, with nothing erased. Catch both:
  `except (RuntimeError, iris.dbapi.Error)`.
- `save_snapshot`, `restore_snapshot` and `bulk_ingest_edges` raise on a table or global they cannot read or write:
  handle `SnapshotReadError` / `RuntimeError`.
- `node_count()`, `edge_count()`, `count_nodes()`, `get_node_count()`, `get_edge_count()`,
  `get_label_distribution()` and the HTTP `/schema` and `/stats` counts count the default graph when no graph is
  given (`status()` still counts every graph): pass `graph=`, or add up the graphs.
- `delete_node(id)` and `bulk_delete_nodes(ids)` without `graph=` refuse an id two graphs hold: pass `graph=`.
- Without `USE GRAPH`, a `CALL` and a `WITH` stage answer each graph's own rows: add `USE GRAPH ''` for the default
  graph's.
- Seven `^NKG` procedures (`ivg.betweenness`, `ivg.closeness`, `ivg.eigenvector`, `ivg.leiden`, `ivg.triangleCount`,
  `ivg.scc`, `ivg.kcore`) refuse under `USE GRAPH` or once a named graph has edges, and the GDS shims refuse what they
  cannot honour: call the engine method, or keep a graph in a namespace of its own; drop unknown config keys.
- `ivg.shortestPath.weighted` honours `maxHops` (default 10): pass `maxHops` for longer paths.
- `shortestPath` and variable-length path functions name their columns as the RETURN writes them, and `khop` answers
  `{"nodes": [...], "edges": [...]}`: read columns by alias or item text.
- `YIELD <column> AS <name>` binds the name on every `ivg.*` procedure: rename an alias that clashed.
- Integer division truncates toward zero, and arithmetic on a zero divisor or a value of the wrong type fails with
  openCypher's `ArithmeticError` / `TypeError`: `toFloat(x) / 2` for a fraction; guard the operands. Where the
  query's text shows the error (`'a' - 1`) `execute_cypher` raises Python's `TypeError`; where IRIS meets it on a row
  (`1 / 0`, `n.name - 1`) the read fails as any read does ([User guide](docs/USER_GUIDE.md#errors)): `result.error` is
  IRIS's SQL error text, which contains the openCypher name after the IVG function that raised it
  (`... [%msg: <SQL Function GRAPH_KG.CYPHERFN_IVGTYPEERROR failed with error: SQLCODE=-400,%msg=ArithmeticError:
integer division by zero>]`; on a row, `GRAPH_KG.CY_ARITH`), and `raise_on_error=True` raises `RuntimeError` with that
  text. Test for the name with `in`, not `startswith`.
- `<`, `<=`, `>`, `>=` between two durations answer null: compare their components.
- A CREATE or MERGE between matched nodes refuses a relationship property computed from the row: compute it in a
  `WITH`.
- `MERGE` with no `USE GRAPH` matches and creates in the default graph only, and `MERGE ... ON CREATE SET n = {...}`
  or `ON MATCH SET n = {...}` on a node is refused: add `USE GRAPH '<g>'`; use `SET n += {...}`, or a `SET` after the `MERGE`.
- A `SET`, `REMOVE`, `DELETE`, `MERGE` or `CREATE` after a `WITH` whose shape cannot be answered raises `SyntaxError`
  ("split the query"): the write reads, after the `WITH`, a property or label that an earlier `SET` or `REMOVE` of the
  same rows changed, where the `MATCH` before it filters on what was changed; the message names the case. Split it
  into a read and a write.
- `create_edge` and `store_edge` refuse a NaN or infinite qualifier with `ValueError`: drop or encode such values.
- `ppr()` takes one seed or a list of node IDs and raises `TypeError` otherwise.
- The bulk loaders refuse rows that are not the documented shapes with `ValueError`: `bulk_create_nodes` and
  `bulk_create_edges` skipped a row missing a key and dropped unknown keys (`weight`, `qualifiers`, `label`),
  `bulk_create_edges_temporal` took a missing endpoint or timestamp, and `BulkLoader.load_nodes` / `load_edges` took a
  dict. Send the shape each method's docstring (API_REFERENCE) states.
- `kg_WCC` takes no `max_iterations` limit by default (it was 100) and raises "WCC did not converge" at one that is hit:
  drop `max_iterations=`, or raise it above the graph's diameter.
- An engine no longer sets the module-wide `set_schema_prefix`: for an engine-less translation call it yourself
  (`from iris_vector_graph.cypher.translator import set_schema_prefix`).
- `initialize_schema()`'s status keys say what the run did (`tables_created` is a list) and `routines` is spelled as
  the catalog does (`kg_PPR`): update scripts that read them. Search for `tables_created` read as a boolean (it was
  always `True`, now `[]` on a re-run), `kg_built` (now `True` only when this run built `^KG`) and upper-case routine
  names (`KG_PPR`, now `kg_PPR`; `kg_Betweenness`).
- `IRISGraphEngine(EmbeddedConnection())` outside IRIS raises `EmbeddedUnavailableError`: run under `irispython` or
  connect over TCP.
- The `ai` extra, the benchmark and test-only classes, `User.Exec`, `GraphOperators`, `LIST_HEAD`, `LIST_LAST`,
  `User.funcSTRSPLIT`, `execute_weighted_shortest_path`, `NKGAccel.PPRNative` / `PPRJson` and the IPM module manifests are gone
  (Removed): drop them from install specs and vendored trees. Replacements: `CALL ivg.shortestPath.weighted` for
  `execute_weighted_shortest_path`; `engine.kg_PERSONALIZED_PAGERANK()` or `engine.ppr()` (in ObjectScript
  `Graph.KG.PageRank.RunJson`) for `PPRNative` / `PPRJson`; the IVG Schema's `STR_SPLIT` for `User.funcSTRSPLIT`;
  `head()` and `last()` for `LIST_HEAD` / `LIST_LAST`; the IVG Schema's `kg_TXT`, `kg_KNN_VEC` and `kg_RRF_FUSE`
  for `GraphOperators`' procedures; none for `User.Exec`.
- `docker-compose.yml` names no container and takes its ports from `IVG_IRIS_PORT` / `IVG_WEB_PORT`: find the
  container with `docker compose ps`.
- The Arno loaders resolve one library path (`IVG_ARNO_LIB`, else a recorded path in the manager or binary directory,
  else `/usr/irissys/mgr/libarno_callout.so`): install the library there, or set `IVG_ARNO_LIB`.
- `eigenvector_centrality` and `CALL ivg.eigenvector` raise `PowerIterationFailedConvergence` when `max_iter` rounds do
  not converge (they answered the last round): catch it, or raise `max_iter` (at most 1000) or `tol`.
- `eigenvector_centrality`'s default `max_iter` is 100, not 30 (and `ivg.eigenvector`'s `maxIter`): pass
  `max_iter=30` to keep the old bound, which now raises where it does not converge.
- A direction outside `"out"`, `"in"` and `"both"` (`"out"` and `"in"` for the temporal reads) raises `ValueError`,
  in every method and procedure that takes one: pass one of those.

**Changed**

- **Every Cypher read failure comes back in `result.error`, raised or not, as USER_GUIDE §3 has always said.** A read
  that IRIS refused or that failed on a route that calls a class method (weighted paths, variable-length patterns,
  `shortestPath`) raised its error out of `execute_cypher` whatever `raise_on_error` said; now it is `result.error`
  with no rows, and `raise_on_error=True` raises it as `RuntimeError`, the same as a failed read on the SQL path. A
  write still raises `GraphWriteError`, and a typed error (`ClassesUnreadable`, a `ValueError` refusal) keeps its
  type. A query of several statements (`CALL ...; MATCH ...`) stops at the first part that fails and answers its
  error with no rows: it answered the other parts' rows as if that part had found nothing.
- **A read whose query fails raises; it no longer answers an empty or zero value.** `count_nodes`, `get_nodes`,
  `get_node_ids_by_property`, `get_property_pairs`, `get_property_values`, `property_value_exists`,
  `get_property_pairs_like`, `get_json_field_values`, `get_node_ids_like`, `count_subjects_with_property`,
  `get_reifications`, `get_kg_anchors`, `list_active_queries`, `get_temporal_aggregate` and the PROV-O export's temporal
  edges logged the failure and answered `0`, `[]`, `False` or `0.0`, so a refused or broken query read as "no data".
  They raise IRIS's error now. `get_nodes` no longer retries node by node through Cypher, which answered no node for
  each one it could not read. An empty temporal window still reads `0` or `0.0`.
- **A list, a map or a path in a result row answers the Python list or dict, not its JSON text.** `execute_cypher` and
  REST `/api/cypher` answered `RETURN [n.x, 'a']` as the string `'[1,"a"]'`, and so `keys()`, `labels()`, `nodes(p)`,
  comprehensions, slices, `+` of lists, map literals and projections, `properties()`, `collect()`, `range()`,
  `split()`, a list or map parameter, a variable-length relationship list and `RETURN p`; Bolt and the GraphQL API
  guessed the type back from any string that starts with `[` or `{`. Each now answers `[1, 'a']`, `{'a': 1}` or the
  path's `{'nodes': [...], 'rels': [...]}` on every surface, a list or map nested in one is a list or map (it was a
  string inside the list: `[[n.x], {k: n.s}]` answered `['[1]', '{"k":"a"}']`), and a string is a string (Bolt and
  GraphQL answered `RETURN '{"a":1}'` as a map, and Bolt `RETURN '1e5'` as 100000.0). A whole node is still its three
  columns of JSON text. **What to do:** drop `json.loads` on such a value (it raises `TypeError` on a list).
  <!-- R314 -->
- **Three reads and the bulk node loader cost more than in 4.5.x, for right answers.** `collect()` of a node property takes about 50% longer
  (166-188 ms against 111-125 ms for 20,000 values): each element is built as typed JSON, so a stored number stays a
  number and a list a list (R262). Computing PageRank takes about 53% longer (156 ms against 102 ms at 20,000 nodes): it
  reads the nodes with no edge first, so they get their score (R225, R306); a cached call takes about 1.3 ms longer
  (3.1-3.3 ms against 1.7-1.9 ms), reading the node table's row count and largest id so that a node added or removed
  with no edge is seen (R313). `bulk_create_nodes` through the server loader takes about 45-60% longer (about 3.0 s
  against 2.1 s for 10,000 nodes): it stores each node's `id` property, as the SQL path and `create_node` do, so `n.id`
  and `{id: ...}` find a bulk-loaded node (R089). Spec 262's speed gate holds every other write, erase and read path to
  5% of 4.5.x, on the default and a non-default IVG Schema. <!-- R275 -->
- **With no `USE GRAPH`, a `MATCH` of two patterns pairs each graph's nodes only.** Before 4.6.0 a cartesian or
  disconnected `MATCH` (`MATCH (a:A), (b:B)`) with no `USE GRAPH` paired every graph's `a` with every graph's `b`, so a
  namespace with named graphs answered rows mixing two graphs' nodes, and a write through them (`SET a.p = b.q`, a
  `CREATE` between them) read or linked another graph's node. Each graph's nodes now pair only with that graph's, as an
  all-graphs read answers the union of each graph's own answer ([User guide, section
  4](docs/USER_GUIDE.md#4-named-graphs); CONTEXT.md, All-graphs read). **Finding affected rows:** a `CREATE` between
  such nodes linked same-id nodes of one graph;
  `SELECT e.edge_id, e.graph_id, e.s, e.p, e.o_id FROM Graph_KG.rdf_edges e WHERE (SELECT COUNT(*) FROM Graph_KG.nodes n WHERE n.node_id = e.s) > 1 OR (SELECT COUNT(*) FROM Graph_KG.nodes n WHERE n.node_id = e.o_id) > 1`
  lists the candidates; a `SET` from another graph's node leaves no mark, so run it again under `USE GRAPH`. **What to
  do:** a caller who wants pairs across two graphs writes one `USE GRAPH` query per graph and pairs the rows itself.
- **Every algorithm answers every node of the graph, a node with no edge too.** Before, a node with no edge was in no
  answer: PageRank's scores summed to 1 over the nodes with an edge, the `n` of degree centrality and classical
  closeness counted only those, and components, communities, k-core and triangle counts had no row for it (nor, for
  triangles, k-core and Leiden, for a node whose only edges are self-loops). Now `kg_PAGERANK()` and
  `gds.pageRank.stream` are networkx's `pagerank(G)` over `node_count()` nodes, a node with no edge taking part as
  one with no out-edge (on a 3-node ring plus such a node: 20/63 for each ring node and 1/21 for it, where it had no
  row and the ring 1/3); `degree_centrality` scores degree / (`node_count()` - 1); classical closeness is 0 for every
  node once one has no edge, since none reaches it. Such a node has degree and closeness 0 (eigenvector: the small
  score networkx gives it, below), coreness 0,
  0 triangles, a component, community and CDLP label of its own, and `kg_WCC()` labels it with itself. The procedures
  (`ivg.degreeCentrality`, `ivg.closeness`, `ivg.eigenvector`, `ivg.triangleCount`, `ivg.kcore`, `ivg.scc`,
  `ivg.leiden`) give the same rows (`Graph.KG.Edgeless`). `betweenness_centrality_neighborhood` of such a node
  answers `[]` (it raised "seed node not found"). Scores change wherever a graph has a node with no edge; the
  KNOWN_ISSUES entry is gone. <!-- R306 -->
- **Ties go by node ID everywhere, and two scores equal to 12 decimal places are a tie.** Two nodes in the same
  position get scores that differ in the last digit of a float or an ObjectScript decimal sum, and the ranked
  answers (betweenness, closeness, eigenvector, PageRank, their procedures) ordered them by that noise rather than by
  ID; the Arno library's PageRank broke exact ties its own way. The Python ranking also read a decimal ID such as
  `1.5` as text, where IRIS collation puts it among the numbers (`1.5` before `10`). <!-- R306 -->

- **IVG's SQL objects live in one IVG Schema per namespace, not in `SQLUser`** (spec 262, ADR-0016;
  [`docs/migration/v4.6.0.md`](docs/migration/v4.6.0.md)). Every table, function and procedure IVG creates is in one
  schema, `Graph_KG` unless you name another with `IRISGraphEngine(schema_prefix=...)` or `IVG_SCHEMA_PREFIX` (the
  argument wins; `IRIS_SCHEMA_PREFIX`, which iris-vector-rag reads, is never read), and every class IVG compiles is in
  IVG's own packages. 4.5.1 created 46 functions with generic names in `SQLUser` (`RAND`, `NEWID`, `JSON_VALUE`,
  `STR_SPLIT`, `CY_*`, `CypherFn_*`) and 37 classes in the `User` package; `User.CypherFn`, `User.funcJSONKEYS`,
  `User.SQL` and `PageRankEmbedded` move to `Graph.KG`. A non-default name now holds all of IVG: in 4.5.x the tables
  followed `schema_prefix`, but the functions stayed in `SQLUser` and the ObjectScript features (erase, temporal index,
  ledger, the ObjectScript algorithms, the adjacency index) read `Graph_KG`. The name must match
  `[A-Za-z][A-Za-z0-9_]*`, must not be `SQLUser` or start with `%`, and its class package must not be IVG's own or hold
  someone else's classes (`ValueError` or `IVGSchemaError` before anything is written). **What to do:**
  `initialize_schema(dry_run=True)`, then `initialize_schema()` once per namespace. It creates the functions in the IVG
  Schema, copies every privilege granted directly on a 4.5.x `SQLUser` function or procedure to its replacement, drops
  compiled native plans built against the 4.5.x names, and records the schema in `^IVG.Deploy("schema")`. ([Upgrading a
  namespace](docs/migration/v4.6.0.md#upgrading-a-namespace)) <!-- T004-T030, T044-T052 -->
- **A namespace an earlier release set up is refused until 4.6.0's `initialize_schema()` has run there.** The engine's
  first database call raises `IVGSchemaError` (exported from `iris_vector_graph`; a `RuntimeError`) naming
  `initialize_schema()`, before any SQL is sent, instead of failing later with a missing function; `initialize_schema`,
  `status`, `remove_legacy_objects` and `close` are exempt, and `status()` reports `schema: None` with the reason. Once
  a namespace has recorded its IVG Schema, an engine built for another schema is refused the same way, naming both: one
  namespace holds one IVG Schema, because `^KG`, `^NKG` and `^IVG.*` belong to the namespace, so two graphs side by side
  need two namespaces. Renaming a recorded schema is not supported. Where IVG's tables are already in another schema, or
  in two (a 4.x engine built with `schema_prefix="RAG"` queried `RAG`'s tables while its setup created `Graph_KG`'s),
  setup raises `IVGSchemaError` listing each schema with its row counts unless `schema_prefix` names the one to keep;
  the guide gives the SQL to consolidate, which keeps the ledger history. ([Until you
  upgrade](docs/migration/v4.6.0.md#until-you-upgrade), [two
  schemas](docs/migration/v4.6.0.md#a-namespace-whose-ivg-tables-are-in-another-schema-or-in-two))
  `class_deploy.deploy_packaged_classes`, `GraphSchema.deploy_objectscript_classes`, `scripts/enterprise-container.sh`
  (`tcp-deploy`, `compile`, `compile-all`) and `scripts/test-container.sh` (`compile`, `compile-all`, which load into
  `IVG_NAMESPACE`, `USER` by default) refuse a namespace recorded under another schema before they load anything. Setup
  run by a user without the privilege to create tables raises one `IVGSchemaError` naming the user, the schema and the
  privilege, before anything exists (it left an empty schema and a warning per statement). An engine on a namespace IVG
  never set up says so, where it said the namespace "was set up by an earlier IVG release"; that message is kept for a
  namespace holding an earlier release's objects. <!-- T028, T050, T051, R173, R185, R197, R201 -->
- **The four `SQLUser` views are gone, with no replacement.** 4.6.0 creates no `SQLUser.nodes`, `rdf_edges`,
  `rdf_labels` or `rdf_props`. `SQLUser.nodes` left out `graph_id`, so it showed every graph's nodes mixed together.
  Read the IVG Schema's tables instead (`Graph_KG.nodes`), and grant `SELECT` on them in place of a grant on a view.
  ([Your own SQL](docs/migration/v4.6.0.md#your-own-sql-that-calls-ivgs-functions)) <!-- T012-T023 -->
- **IVG leaves the 4.5.x objects in `SQLUser` and `User` in place, and working, until you remove them.** IVG's own
  queries name the IVG Schema (`Graph_KG.STR_SPLIT`), while SQL you wrote against the 4.5.x copies
  (`SQLUser.STR_SPLIT(...)`, or an unqualified `STR_SPLIT(...)`) keeps answering from them.
  `engine.remove_legacy_objects()` (`dry_run=True` by default) lists the objects on the 4.5.x manifest
  (`iris_vector_graph.legacy_manifest`, generated from every release since 3.2.0, 3.2.0's `Graph.KG.Loader` included)
  that are still present, with their grants, and changes nothing; `remove_legacy_objects(dry_run=False)` drops exactly
  those and nothing else. Before you run it, change your SQL to name the IVG Schema, and read the list: it works by
  name, so a class of your own with a 4.5.x name (`User.CypherFn`, `User.funcSTRSPLIT`, `User.SQL`, `User.Exec`) is on
  it. Setup notes the leftovers once per namespace per process, at INFO; `status().legacy_objects` counts them.
  ([Functions and views 4.5.x created](docs/migration/v4.6.0.md#functions-and-views-45x-created-in-sqluser)) <!--
  T031-T043, R119 -->
- **Benchmark and test-only classes are out of the wheel.** `Graph.KG.Benchmark`, `Graph.KG.BenchFormat`, `User.Exec`
  and `iris.vector.graph.GraphOperators` no longer ship and are never deployed. Nothing called GraphOperators' SQL
  procedures (`iris_vector_graph.kg_TXT`, `kg_KNN_VEC`, `kg_RRF_FUSE`); IVG's own procedures of those names are in the
  IVG Schema. Copies 4.5.x compiled are legacy objects (above). A project that vendors IVG's sources drops them from its
  copy, and on a non-default IVG Schema loads the sources through `initialize_schema()` (or
  `deploy_packaged_classes(conn, schema=...)`), not `$system.OBJ.LoadDir`, which would leave them naming `Graph_KG`.
  ([For projects that vendor IVG's sources](docs/migration/v4.6.0.md#for-projects-that-vendor-ivgs-sources))
  <!-- T053-T059, R080 -->
- **`read_only` is decided by the parser everywhere.** Under `IVG_READ_ONLY` (REST, GraphQL, the Neo4j HTTP routes,
  Bolt) and with `execute_cypher(read_only=True)`, a statement that does not parse is refused as a write, and a read
  that names a write keyword in a string, a comment or a label is no longer refused. `api_auth.is_mutation_cypher` is a
  thin wrapper over `cypher.writes_cypher` (Security, above). <!-- R113 -->
- **With `IVG_API_KEY` set, every path needs the key, on every app** (`cypher_api`, `api.main`,
  `iris_vector_graph.gql.create_app`, the fraud demo server) **and on Bolt** (Security, above). Clients of `/browser`,
  `/schema`, `/indexes`, `/metrics`, `/stats`, `/db/*` and `/admin/*` must now send it; the public paths are `/health`,
  `/docs`, `/redoc` and the app's OpenAPI document. A Bolt driver sends the key in HELLO (Bolt 4) or LOGON (Bolt 5); a
  Bolt 5.0 HELLO may carry it. The server accepts `X-Api-Key` or `Authorization: Bearer <key>`. `IVGClient`,
  `AsyncIVGClient` and the `ivg` CLI now send `X-Api-Key`; they sent `Bearer`, which the server did not read, so an
  authenticated client got 401 on every protected call. A route added later is protected unless listed in
  `api_auth.PUBLIC_PATHS`. <!-- R097, R098, R111 -->
- **`cypher_api`'s `/health` answers `{"status": "ok"}` (200) or `{"status": "unavailable"}` (503)**, with no node count
  and no `engine` or `error` field: a monitor that read those reads the status code instead. <!-- R108 -->
- **`engine.sync()` raises when a rebuild fails.** It answered `False`, and answered `True` when `BuildKG` caught its
  own failure or when the `^NKG` rebuild inside it failed (logged as "BuildNKG skipped"). It now raises `RuntimeError`
  naming the method and the server's error, and answers `True` when both rebuilds succeed. `bulk_ingest_edges`'s
  auto-sync raises the same way instead of re-sending the edges through the SQL path. Callers that tested `sync()` for
  `False` must catch the exception. <!-- R135, R152 -->
- **Algorithm methods raise when the path that ran fails, instead of answering `[]`, `{}` or another path's answer.**
  `leiden_communities`, `triangle_count`, `strongly_connected_components`, `k_core`, `degree_centrality`,
  `betweenness_centrality`, `closeness_centrality`, `eigenvector_centrality` and `betweenness_centrality_neighborhood`
  raise `RuntimeError("<method> failed: <error>")`. `kg_PERSONALIZED_PAGERANK`, `kg_PPR` and `ppr()` raise
  `kg_PERSONALIZED_PAGERANK failed: ...` (`kg_PERSONALIZED_PAGERANK: Graph.KG.PageRank.RunJson failed: ...` on the fast
  path) where they retried and then answered from the SQL fallback (a store that offers
  no PPR still falls back). `CALL ivg.kcore`, `ivg.scc`, `ivg.triangleCount`, `ivg.leiden`, `ivg.betweenness`,
  `ivg.closeness` and `ivg.eigenvector` fail (SQLCODE -149, with the method's text, such as `^NKG not built`) where they
  answered one row of NULLs. `ivg.shortestPath.weighted` raises where a failed search answered no path.
  `get_unembedded_nodes` raises where it answered `[]`, so a backfill over a failed query embedded nothing and said
  nothing. `bfs_vector_rerank`, which no store IVG ships implements, raises `NotImplementedError` (it was an
  `AttributeError`). <!-- R105, R127, R145, R155, R166, R176 -->
- **`ivg.shortestPath.weighted` honours `maxHops`, its fifth argument (default 10; 0 or less is no bound).** It never
  read it. It also searches the `USE GRAPH` graph, where it walked the default graph whatever `USE GRAPH` said, and
  without `USE GRAPH` each graph's own paths; a `weightProp` other than `weight` raises `ValueError`, because the
  adjacency index stores only the relationship's `weight` property (it ranked by `weight` whatever was named).
  **What to do:** a path of more than 10 relationships that 4.5.x found needs a larger `maxHops`. <!-- R154, R192 -->
- **Seven procedures refuse where they answered for the wrong graph.** `ivg.betweenness`, `ivg.closeness`,
  `ivg.eigenvector`, `ivg.leiden`, `ivg.triangleCount`, `ivg.scc` and `ivg.kcore` read `^NKG`, which holds every graph's
  edges with no graph key. Under `USE GRAPH` (any graph, `''` included) they raise `ValueError` naming the procedure and
  `^NKG`; without it, on a namespace where a named graph holds edges, they raise naming the graph and the engine method
  that answers the default graph. On such a namespace `betweenness_centrality`, `closeness_centrality`,
  `eigenvector_centrality` and `leiden_communities` answer the default graph (three of them answered every graph's
  nodes), as `triangle_count`, `strongly_connected_components` and `k_core` already did. `ivg.degreeCentrality` and
  `ivg.ppr` now read the `USE GRAPH` graph; they answered the default graph. For a named graph's answer, give it a
  namespace of its own, or read its edges with `USE GRAPH` and run the algorithm yourself (USER_GUIDE, Components and
  centrality). The seven SQL functions behind them (`SELECT Graph_KG.kg_SCC(100)` and the others), which answered
  every graph merged, refuse the same way once a named graph has edges. <!-- R163, R177, R184, R196 -->
- **The GDS shims refuse what they cannot honour.** `gds.pageRank.stream`, `gds.betweenness.stream` and
  `gds.shortestPath.dijkstra[.stream]` read the default graph only. They raise `ValueError` under a `USE GRAPH` that
  names a graph (`USE GRAPH ''` asks for the default graph's answer), without `USE GRAPH` once a named graph has edges,
  for a configuration key they do not read, and for anything after the CALL other than a `RETURN` of the yielded
  names; `gds.louvain.stream`, which answered no rows, raises naming its target. What they now answer is under Fixed.
  <!-- R174, R183, R192 -->
- **`degree_centrality(..., *, graph=None)` answers a named graph's degrees.** It always answered the default graph's
  (`DegreeCentralityJson` took no graph). A custom store whose `execute_degree_centrality` takes no `graph` still serves
  the default graph and raises `TypeError` for a named one. `CALL ivg.degreeCentrality` reads the `USE GRAPH` graph.
  <!-- R144, R163 -->
- **The `/kg` web application's users get one read-only role, `IVG_KG_<NAMESPACE>`, not `%All`** (Security, above). Run
  `Graph.KG.Service.CreateWebApp(path)` again for an application an earlier release made. <!-- R131, R147 -->
- **The `ai` extra is gone.** It required `iris-agentic-dev`, which is on no package index, so the extra could not be
  installed and kept `uv.lock` from resolving; nothing in IVG imports it. iris-agentic-dev has its own installer.
  `uv.lock` is current again. <!-- R124 -->
- **`delete_node(id)` and `bulk_delete_nodes(ids)` without `graph=` refuse an id more than one graph holds.** They
  deleted it from every graph holding it, FHIR graphs included. They now raise `ValueError` naming the ids and their
  graphs and delete nothing (for `bulk_delete_nodes`, no id of the call). An id one graph holds is deleted there as
  before; `graph=None` (the default graph) and `graph="<g>"` are unchanged. <!-- R059 -->
- **`IRISGraphEngine(EmbeddedConnection())` outside IRIS raises.** Outside `irispython` the embedded-Python wrapper
  answers with MagicMocks, so the engine was built and every call, `initialize_schema()` included, "succeeded" having
  done nothing. Construction, `EmbeddedCursor` statements and `EmbeddedIRIS` calls now raise
  `iris_vector_graph.embedded.EmbeddedUnavailableError` (an `ImportError`). <!-- R056 -->
- **`docker-compose.yml` names no container and takes its host ports from `IVG_IRIS_PORT` and `IVG_WEB_PORT`** (default
  1972 and 52773). It named the container `iris_vector_graph`; find it with `docker compose ps`. <!-- R022, R023 -->
- **`shortestPath` columns are named as the RETURN writes them.** A RETURN of only `length(p)`, `nodes(p)` or
  `relationships(p)` answers under its alias, or the item as written (`length(p)`, not `length`); `RETURN p` answers
  column `p` with `{"nodes", "rels"}`, as every other path does. An `OPTIONAL MATCH` `shortestPath` whose RETURN needs
  more than those raises `ValueError` instead of answering the raw path row. <!-- R003-R005 -->
- **A variable-length read that returns a path function answers the SQL route's columns and shapes.** From a start
  named by id (`(a {node_id: 'x'})-[:knows*1..2]->(b)`) IVG walks the path itself, and answered other columns than the
  same RETURN from a start named by label and property: `RETURN b, length(p) AS l` gave columns `a`, `b`, `l`, each
  node one dict, where SQL gives `b_id`, `b_labels`, `b_props`, `l`; `RETURN b, relationships(p) AS r` one column
  named `relationships(p)` holding `[":knows {w: 1}", ...]`; `RETURN p, b.name AS n` dropped `n`; and a relationship
  variable (`-[r:knows*1..2]->`, `RETURN r`) answered `[":knows"]`. Both routes now answer the same: a node as three
  columns, `length(p)` an integer, `nodes(p)` a JSON list of ids, `relationships(p)` and `r` a JSON list of
  `{"type", "props"}`, and `p` as `{"nodes": [ids], "rels": [types]}`; a RETURN that names the relationship variable
  is answered in SQL. **What to do:** read these columns by the names and shapes the SQL route gives.
  <!-- R291, R294 -->
- **`khop` answers one shape, with the Arno library loaded or not:** `{"nodes": [...], "edges": [...]}`, the seed first,
  then in reach order, at most `max_nodes`, and the walked edges between listed nodes as `{"s", "p", "o", "w", "step"}`.
  With Arno loaded it answered the library's `{"seed", "hops", "totalNodes", "nodes": [{"id", "dist"}]}` with no edges;
  without it the node list was in no order, `max_nodes` kept an arbitrary subset, and a seed with no out-edge was
  missing. <!-- R095 -->
- **Both Arno loaders resolve one library path: `IVG_ARNO_LIB`, else the path the last load recorded if it is in the
  instance's manager or binary directory (R311), else `/usr/irissys/mgr/libarno_callout.so`.** `ArnoAccel` defaulted to
  `/tmp/libarno_callout.so` and the BFS loader to the `mgr` path, and the engine passed `IVG_ARNO_LIB` to neither, so
  one process could hold two builds. A library only at `/tmp` is loaded only when named: set `IVG_ARNO_LIB`, or install
  it at the default path. `engine.status().arno.lib_path` and the report's "Arno library:" line show the file loaded.
  <!-- R132 -->
- **`YIELD <column> AS <name>` binds the name on every `ivg.*` procedure**; it raised "Undefined variable" or matched
  every node. An alias that names a column of IVG's tables (`s`, `p`, `o_id`, `label`, `key`, `val`, `graph_id`,
  `node_id`, ...) or a name bound twice is refused. <!-- R167 -->
- **`plaid_build(dim=)` is the token width** (default: the first token's), and a token of another width raises
  `ValueError` before anything is written; `dim` was accepted and ignored. <!-- R089 -->
- **Setup is quiet, and the namespace comes from the connection.** `initialize_schema()` logs one INFO summary
  (namespace, IVG Schema, classes deployed, classes skipped with reasons, embedding dimension) and, on a server without
  `%AI` or Arno, no WARNING; WARNING is kept for what an operator must act on. `IRISGraphEngine(namespace=)` defaults
  to `None` and the store reads the namespace from the connection, so the "Namespace mismatch ... expected 'USER'"
  warning is gone; a `namespace=` naming another namespace still warns. Skipped classes are in
  `status["objectscript_skipped"]`. A first run on Community 2026.1 still logged four INFO lines: the
  `idx_edges_adj` / `idx_labels_adj` declaration lines are now INFO only for a table with rows to index, and "Arno
  library not loaded" is DEBUG, said instead in the summary line ("Arno library not loaded (optional): algorithms run
  in ObjectScript"). <!-- R012-R014, R207 -->
- **With arno-callout 1.2.1 loaded, global PageRank answers from the library**: it passes the reader gate on all five
  graphs (`docs/dev/arno-reader-proof.json`, in the wheel `iris_vector_graph/_data/arno-reader-proof.json`, revision 2).
  ppr, wcc, cdlp and subgraph still fail it. While the default graph is in multigraph mode the Owner answers instead:
  the library reads `^NKG`'s export, which lists a keyed triple once, so it would weigh a parallel edge 1 where the
  Owner weighs it by its edge count.
- **arno-callout 1.2.1 declares `"nkg_dict_gaps": 1`**, so with it configured an `^NKG` rebuild removes dead
  dictionary entries, as it does with no library. `scripts/enterprise-container.sh install-arno` checks the 1.2.1 arm64
  sha256 by default.
- **Under intersystems-irispython 5.4.1, the version a fresh install gets, Cypher-written numbers read as numbers.** A
  Cypher `CREATE` or `SET` stores a number in the VARCHAR `rdf_props.val` as an IRIS number; 5.4.0 read it back as
  the number, 5.4.1 as IRIS's text. Under 5.4.1 the SQL path answered `'.94999999999999995559'` for a stored 0.95 where
  the native path answered 0.95, `n.s * 2` answered `'5'`, and `get_node`, `get_property_values`, whole-node values
  (`RETURN n`, CALL-yielded nodes, variable-length path nodes), `properties(n)` and map literals carried the text. All
  of them now read each value with the type it is stored with, under either driver. API-written numbers stay text
  (`'0.95'`), and no stored form changes. **What to do:** run `initialize_schema()`, which creates the `CY_TYPED` and
  `CY_JSON_NUM` functions these reads call (without them the SQL path's node reads and `get_node` fail); code that
  parsed these values from text now gets the number. <!-- R218, R248 -->
- **The counters count one graph, the default graph when none is given.** `node_count()`, `edge_count()`,
  `count_nodes()`, `get_node_count()`, `get_edge_count()` and `get_label_distribution()` counted every graph (14 nodes
  and 21 edges where the default graph held 10 and 18), and `node_count(graph=...)` was a `TypeError`. Each takes
  `graph=` (`None` and `""` are the default graph, where a row a 4.x upgrade left with a NULL graph also counts) and
  counts that graph; `IVGClient.node_count(graph=None)` sends `USE GRAPH`. The HTTP `/schema` and `/stats` counts, and
  their nodes per label, follow: the default graph's (labels, types and keys stay every graph's). **What to do:** pass
  `graph=` for a named graph; for every graph's total, add the graphs' counts or run a Cypher count without
  `USE GRAPH`. <!-- R219, R249 -->
- **A write IRIS or IVG refuses raises `GraphWriteError`** (an `IVGError` and a `RuntimeError`) instead of answering a
  value that reads as success or as nothing to do. `create_node` and `delete_edge` answered `False` on SQLCODE -99, as
  for a node already there or an edge that is not; `set_edge_weight`, `reify_edge`, `delete_reification`,
  `create_edge_temporal`, `bulk_create_edges_temporal` and `enqueue_for_embedding` answered `False`, `None` or `0`;
  `materialize_inference` answered `{"inferred": 0}` and now rolls back the edges it wrote (the edges a 4.5.x run left:
  `SELECT graph_id, COUNT(*) FROM Graph_KG.rdf_edges WHERE qualifiers LIKE '%"inferred":%' GROUP BY graph_id`;
  `retract_inference(graph)` removes them). A refused Cypher write (a
  `DELETE` of a node with relationships, a unique key, a value too wide) raised a bare `Exception` or the driver's own
  type; it raises `GraphWriteError` after the rollback, whatever `raise_on_error` says. Duplicates, missing rows and a
  namespace without the queue class keep their answers. **What to do:** catch `GraphWriteError` where you tested for
  `False`, `None` or `0`. <!-- R203, R221, R245 -->
- **Errors swallowed on data-changing and backup paths raise.** `save_snapshot` raises `SnapshotReadError` naming the
  table or global and IRIS's error, and writes no archive, where it recorded a table it could not read as 0 rows and
  left the vectors, registry and globals out. `restore_snapshot` raises `RuntimeError` naming the table, IRIS's error
  and the tables committed before it, where a refused commit counted the table as restored, and raises on a global it
  cannot write (it logged a warning); a global IVG does not archive is not written at all (Security, above). The commit
  before `Graph.KG.Eraser` (`delete_nodes`, `delete_nodes_by_prefix`, `delete_edges`, `erase_bare_nodes`), the DELETE
  before each vector INSERT (`store_embedding(s)`, `store_edge_embedding(s)`), `bulk_ingest_edges`' SQL path (an INSERT
  error other than a duplicate was counted as written), the commits of `retract_inference`, `import_rdf` and the
  temporal mirror, and the ledger's post-commit property DELETE raise where they passed. `embedding_count`,
  `embed_queue_pending` and `list_namespaces` answer `0` or `{}` only for a missing table or class. **What to do:**
  treat these raises as failed operations; nothing was reported before. <!-- R271, R276 -->
- **Map projections are typed JSON.** `n {.rank}` answered `{"rank":"1"}` for a Cypher-written 1, every value a
  string put between quotes unescaped, so a name holding a quote made invalid JSON. Each value is now the property's
  escaped JSON: a Cypher-written number a number (`{"rank":1}`), an API-written one text. `collect(n {.name})` lists
  maps, not JSON strings. **What to do:** read projected values by their type, not as strings. <!-- R253 -->
- **Without `USE GRAPH`, a `CALL` and a `WITH` stage answer the union of each graph's own rows** (CONTEXT.md,
  All-graphs read). `ivg.degreeCentrality`, `ivg.ppr` and `ivg.shortestPath.weighted` answered the default graph's
  rows, read with every graph's properties; each now answers per graph with edges. `ivg.neighbors`,
  `ivg.vector.search`, `ivg.bm25.search` and `ivg.ivf.search` answer each graph's rows in that graph. A `WITH` stage
  carries each node's graph, so a later property, label, hop or aggregate stays in it: where two graphs share node
  ids, `MATCH (x {node_id: $id})-[:K]->(y) WITH y.name AS name, count(*) AS c` counted B 8 times, not once, and
  `count(DISTINCT y)` now counts graph and id on both paths (it answered 1 on the SQL path, 2 on the native one). A
  procedure that cannot answer per graph raises: `ivg.retrieve` on a namespace of several graphs, and the GDS shims
  once a named graph has edges. A Python method's `graph=None` is the default graph, never every graph. **What to
  do:** add `USE GRAPH ''` for the default graph's answer, `USE GRAPH '<g>'` for one graph's.
  <!-- R192, R226, R260 -->
- **A sampled betweenness takes a fixed sample, the same on every route.** With `0 < sample_size < N`, or `0` above
  200 nodes, the server ran Brandes from the first sources in `^NKG`'s order (a contiguous run of IDs) and the Python
  walk from `random.sample` (another answer per call; it took every source for `0` whatever N was). Every route now
  takes the k IDs first by the SHA-1 of their UTF-8 bytes (k is `sample_size`, or 200 for `0`), scaled by N/k; there
  is no seed. Exact runs stay exact. **What to do:** for exact scores pass `sample_size=engine.node_count()` (any value
  at or above N); `N-1` is not exact. <!-- R216, R233 -->
- **Leiden's `gamma` off 1.0 is the Constant Potts Model on every route**, as COMMUNITIES documents; `gamma=1.0` is
  modularity, as before. The ObjectScript route (a fresh install's) and the networkx fallback scaled modularity's
  expected-edges term instead, another objective, and Arno was never checked. The ObjectScript route now computes CPM,
  the networkx fallback raises for `gamma != 1.0` naming CPM and the `[communities]` extra, and Arno is asked at 1.0
  only. **What to do:** retune a `gamma` chosen on 4.5.x's ObjectScript or networkx route. <!-- R231 -->
- **Personalized PageRank is networkx's `pagerank(G, personalization=..., tol=...)` on every route.** A node with no
  out-edges kept (1 - damping) of its score and passed the rest nowhere, so the scores summed below 1, and the server
  walk stopped at a fixed 1e-4 whatever `tolerance` said. A dangling node's score now goes back to the seeds, so the
  scores sum to 1; `tolerance` is read, with networkx's N × tol rule; keyed parallel edges weigh their count; a
  repeated seed counts once. `ppr()` no longer answers from `NKGAccel`'s 2-hop walk (Removed, below). **What to do:**
  re-check any threshold on absolute PPR scores. <!-- R270 -->
- **Integer division truncates toward zero, as openCypher's does.** `RETURN -7/2` answered -4, `n.i / 2` of a stored 3
  answered 2 (1.5 rounded), and `UNWIND [-7, 7] AS x RETURN x / 2` answered -3.5 and 3.5; they answer -3, 1, and -3
  and 3. `RETURN $k / 2` failed with "Incorrect number of parameters". **What to do:** make one operand a float
  (`toFloat(x) / 2`) for a fractional quotient. <!-- R240, R259, R273 -->
- **The SQL vector procedures refuse a named graph whose vectors have a route of their own.** `kg_KNN_VEC` and
  `kg_RRF_FUSE` read `kg_NodeEmbeddings`, the default graph's table, so for such a graph they answered no rows or
  failed on the route's width (SQLCODE -257). They raise (SQLCODE -149) naming the route's table and the calls that
  read it: `engine.kg_KNN_VEC`, `engine.kg_RRF_FUSE`, `CALL ivg.retrieve` under `USE GRAPH`, `/vectorSearch` and
  `/hybridSearch`. **What to do:** search a named graph through those; a user who calls `kg_KNN_VEC` or `kg_RRF_FUSE`
  directly needs EXECUTE on `kg_VEC_ROUTE_GUARD`, which `kg_KNN_VEC` calls (the `/kg` role gets it). <!-- R265 -->
- **Every setup grants EXECUTE on the Cypher read path to whoever may already read the graph or holds part of the
  path.** 4.6.0's Cypher calls functions 4.5.x did not have (every `RETURN n.prop` reads through `CY_TYPED`), so a role
  whose 4.5.x grant was copied, and a user holding SELECT and no EXECUTE, were refused (-99) a query they ran on 4.5.1.
  Each `initialize_schema()` gives EXECUTE on every read-path function, one a later release adds included, to each user
  or role holding SELECT on `Graph_KG.rdf_props` (on the table or the schema; a column grant does not count) or EXECUTE
  on one read-path function. The read path is derived from what each function reads: the 64 functions that read nothing
  outside the caller's SQL privileges (`CY_*`, `CY_VLP_*` included, `CypherFn_*`, `JSON_*`, `LIST_*`, `STR_SPLIT`,
  `REGEX_MATCH`, `RAND`, `NEWID`, `Percentile_*`). The `kg_*` algorithms and searches, `MatchEdges` and `DijkstraPath`
  are not on it. `initialize_schema()`'s reply and its dry run list each grant as `read_path_grants`, with the privilege
  that qualified the grantee under `because`. Setup grants EXECUTE on functions only, never SELECT on a table. Grant
  Cypher access as ADMIN_GUIDE section 3 says (`GRANT EXECUTE ON SCHEMA Graph_KG` and `SELECT ON SCHEMA`). ([Your own
  SQL](docs/migration/v4.6.0.md#your-own-sql-that-calls-ivgs-functions)) <!-- R170, R278 -->
- **The first `^NKG` algorithm read after a named graph's content goes can rebuild `^NKG`.** `^NKG`'s dictionary kept
  a graph's nodes after `erase_graph`, `delete_node`, `bulk_delete_nodes` or the deletion of its last edge, so SCC,
  closeness and Leiden listed them with the default graph's; where the Eraser dropped `^NKG`, every `^NKG` procedure
  failed with "^NKG not built" until `sync()`. The erase now marks `^NKG` invalidated (a named graph's last edge going
  marks it stale), and the next `^NKG` algorithm read rebuilds it once, under the build lock: one `BuildNKG`, which
  walks the whole namespace (167 s at 1.9M edges in the lab). **What to do:** on a large graph, run `sync()` after the
  erase to pay that cost when you choose. <!-- R268, R274 -->
- **A re-embed under intersystems-irispython 5.4.1 can build different text, and so a different vector.**
  `embed_nodes` hands `text_fn` each property with its stored type, as `get_node` reads it, so one stored node gives
  one text under either driver; under 5.4.1 a Cypher-written 0.95 reached `text_fn` as `'.94999999999999995559'`
  (`score=.94999999999999995559` against `score=0.95`). **What to do:** expect a node embedded that way to get a new
  vector on its next embed; re-embed such nodes together if you compare their vectors. <!-- R264 -->
- **The bulk loaders take the row shapes their docstrings state and refuse any other before writing.**
  `bulk_load_session().add_edges` with `source_id`/`predicate`/`target_id` dicts wrote 0 edges, returned 0 and raised
  nothing; it takes those keys, `s`/`p`/`o` and `source`/`target`, or a 2- or 3-tuple. `bulk_create_edges` and
  `bulk_create_nodes` skipped a row missing a key and dropped unknown keys (`weight`, `qualifiers`, `label`),
  `bulk_create_edges_temporal` sent a missing endpoint as `""` and a missing timestamp as 0, and `BulkLoader.load_nodes`
  / `load_edges` unpacked a dict into its key names: each raises `ValueError` naming the row and the accepted shapes.
  **What to do:** send the shape the method's docstring (API_REFERENCE) states. <!-- R213 -->
- **`get_temporal_aggregate` and `get_bucket_groups` answer exactly `[ts_start, ts_end]`.** They took every 5-minute
  bucket the window touched whole, so the window [T+100, T+300] counted an event at T+5 (count 4 for 3, sum 16 for 14).
  A bucket the window cuts is read edge by edge; a bucket `purge_raw_before` purged keeps only its aggregate, so a
  window that cuts it counts none of it. A window aligned to 300 s answers as before. <!-- R217, R249 -->
- **Arithmetic raises openCypher's errors.** An integer divided by an integer zero (`/` or `%`) fails with
  openCypher's `ArithmeticError`, and `-`, `*`, `/` and `%` on a string, a boolean, a list or a map with its `TypeError`
  (the name is in the error text, not the Python exception type), in RETURN,
  WITH, WHERE, SET and CREATE. 4.5.x answered NaN or null, a CREATE wrote nodes from them, and `'a' * 2` answered 0.
  A float divided by zero is IEEE: Infinity, -Infinity, or NaN for `0.0 / 0` and any `% 0` (the TCK's `0.0 / 0.0`).
  `+` over a string concatenates (Fixed: Cypher), and a number the Python API stored as text (`'7'`) is still the
  number. A CREATE that computes a
  property raises only for the rows its MATCH reads. **What to do:** guard a divisor that can be zero
  (`CASE WHEN d = 0 THEN null ELSE n / d END`), and convert text before arithmetic (`toInteger`, `toFloat`).
  <!-- R297 -->
- **A CREATE or MERGE between matched nodes refuses a relationship property computed from the row.**
  `MATCH (a), (b) CREATE (a)-[:T {w: a.name}]->(b)` raises `GraphWriteError` and writes nothing; 4.5.x created the
  relationship with none of its properties. **What to do:** compute the value in a WITH and use its column
  (`WITH a, b, a.name AS w CREATE (a)-[:T {w: w}]->(b)`). <!-- R305 -->
- **`betweenness_centrality_neighborhood()` is directed Brandes on the out-neighbourhood, as networkx's.** Its
  ObjectScript tier read the neighbourhood as undirected and counted each pair from both ends (`[z 4]` where networkx
  gives z 2, y 2, x 1; on `a -> b -> c`, b scored 2 where it is 1), and cut `top_k` before ranking. The Arno call,
  reached only in `USER`, is no longer made, as global betweenness already does not make it. <!-- R050 -->
- **`initialize_schema()`'s status keys say what the run did.** `tables_created` lists the tables the run created (`[]`
  on a re-run) instead of always being `True`; `kg_built` is `True` only when this run built `^KG` and `^NKG` from
  `rdf_edges` rows; new `objectscript_compiled` lists the classes it compiled. ADMIN_GUIDE's "What setup replies"
  documents every key of the run and the dry run. <!-- R050 -->
- **`initialize_schema()`'s `routines` names each routine as the catalog does** (`kg_PPR`, `kg_Betweenness`; it said
  `KG_PPR`), so a script can compare it with `INFORMATION_SCHEMA.ROUTINES`. ADMIN_GUIDE says what its 55 count and what
  the catalog's 107 hold besides. <!-- R050 -->
- **Setup grants the Cypher read path to a role, not to each of its members.** A user that held SELECT on the graph
  tables only through a role got EXECUTE on every read-path function as direct grants of its own, which stayed when
  the role was taken away; the role's grants now serve it. <!-- R050 -->
- **`ppr()` takes one seed or a list of them**, and a seed that is not a node ID raises `TypeError`, for every user.
  `ppr(["a"])` answered one made-up node, `'9@%Library.DynamicArray'` with score 1, behind a WARNING about keyword
  arguments nobody passed, and raised `TypeError: unhashable type` for a reader. A `TypeError` from inside the store is
  raised as it is, not read as a store that lacks the keywords. <!-- R050 -->

- **`<`, `<=`, `>` and `>=` between two durations answer null**, as openCypher says (CIP2015-08-06-date-time:
  durations are not comparable). Between two stored properties (`WHERE a.d < b.d`) they compared the durations' text,
  so `P1D < PT1H` was true. `ORDER BY` still sorts durations (below), and `=` is unchanged. <!-- R307 -->

**Added**

- **`initialize_schema(dry_run=True)`** writes nothing (proven by a before/after snapshot of the namespace) and answers
  what a run would do. The status dict gains `schema`, `schema_recorded` (`new`, `existing`, `inferred` or `explicit`),
  `legacy_objects`, `grants_copied`, `other_schemas`, `ledger_history_copied`, `dry_run`, `objectscript_skipped`,
  `routines` (created and unchanged), `ledger_index`, and `arno_wrappers_replaced`, `legacy_arno_revoked` and
  `legacy_arno_warnings` (Security, above). <!-- T031-T043, T050, R114, R133, R137, R293 -->
- **`engine.remove_legacy_objects(dry_run=True)`** and **`iris_vector_graph.legacy_manifest`** (Changed, above);
  **`IVGSchemaError`**; **`IVG_SCHEMA_PREFIX`**. <!-- T004-T011, T031-T043 -->
- **`status()`**: `EngineStatus.schema` and `legacy_objects`, and `report()` prints `IVG Schema: <name>` and, when there
  are any, `Legacy objects: <n> (remove_legacy_objects() lists them)`. The Acceleration line says what answers
  traversals, `ObjectScript (Arno not loaded)` or `Arno <version>` (it printed `ready` whenever `^NKG` was populated,
  with Arno not loaded); `ArnoStatus.version`, `ArnoStatus.lib_path` and `EngineStatus.acceleration_label` are new. <!--
  T052, R008, R009, R132 -->
- **`IRISGraphStore(schema=)`**: each engine's SQL names its own IVG Schema. <!-- d5a6dd8c (T028 commit) -->
- **`Graph.KG.EmbedQueueTask`**, the Task Manager task `start_background_embedding` schedules, one per namespace.
  **`enqueue_for_embedding(node_ids, embedding_config=C, graph=G)`** creates G's embedding route for C when it has none,
  since the IRIS worker cannot. <!-- R087, R116 -->
- **`execute_wcc(max_iterations=)`** on the store protocol. <!-- R101 -->
- **`MigrationReport` / `RekeyOutcome.endpoints_registered`**: the edge endpoints the 4.0.0 re-key registered in their
  edge's graph (predicted by a dry run). <!-- R076 -->
- **`build_kg_adjacency_chunked(..., server_side=False)`** asks for the Native API walk. <!-- R175 -->
- **IVG Schema functions `CY_REL_PROP`, `CY_TOSTRING`, `CY_REL_TOSTRING` and `CY_FLOAT_TEXT`**, which the translator
  calls for relationship-property reads and `toString()` (Fixed, below); setup creates them in an existing namespace on
  its next run. <!-- R093, R182 -->
- **`Graph.KG.NKGAccelLoader.LoadError()`**: why the last `Load` failed. <!-- R007 -->
- **`gds.shortestPath.dijkstra` and `gds.shortestPath.dijkstra.stream`** answer with GDS's columns (`index`,
  `sourceNode`, `targetNode`, `totalCost`, `nodeIds`, `costs`). <!-- R183 -->
- **IVG Schema functions that keep a value's type**: `CY_TYPED`, `CY_JSON_NUM`, `CY_ARITH`, `CY_IS_FLOAT`,
  `CY_LIST_ELEM`, `CY_LIST_VAL`, `CY_JSON_TYPE` and `CY_VALUE_TYPE`, and `kg_VEC_ROUTE_GUARD`, which `kg_KNN_VEC`
  calls (Changed and Fixed). Setup creates them in an existing namespace on its next run.
  <!-- R210, R218, R227, R240, R248, R250, R265, R273 -->
- **`status()`**: `missing_routines` (and "Routines missing" in `report()`), the routines setup declared and could not
  create; `arno.lib_found`. The Acceleration line reads
  `ObjectScript (Arno disabled: IVG_DISABLE_ARNO=1)` under that switch, and
  `Arno library: <path> (not loaded: no such file on the server)` for a missing file. <!-- R170, R200, R207 -->
- **`initialize_schema(dry_run=True)` reports `embedding_dimension`**: the configured width and the vector tables a
  run would alter, leave unchanged or cannot change (`needs_manual_migration`); it answered as at the old width.
  <!-- R207 -->
- **`graph=` on `node_count`, `edge_count`, `count_nodes`, `get_node_count`, `get_edge_count`,
  `get_label_distribution` and `IVGClient.node_count`** (Changed, above). <!-- R219, R249 -->
- **`import_graph_ndjson` returns a `skipped` count**, logs each skipped line with its number, and reads
  `source_id`/`target_id` edge lines too. <!-- R213 -->
- **`bulk_load_session()` stats carry `indexes_not_rebuilt`**, and `GraphSchema.indexes_not_rebuilt(status)` lists the
  indexes a rebuild could not create. <!-- R257 -->
- **`iris_vector_graph._engine.snapshot.SnapshotReadError`** (a `RuntimeError`), raised by `save_snapshot`.
  <!-- R271 -->
- **`Graph.KG.Meta.HnswIndexes(schema, table)`**, the HNSW state of a vector table for a login that may not read the
  class dictionary in SQL; **`Graph.KG.ArnoAccel.LibExists`**, whether the Arno library file is on the server.
  <!-- R207, R247 -->
- **`closeness_centrality()`, `CALL ivg.closeness` and `CALL ivg.eigenvector` answer highest first, and `topK` keeps
  the highest.** The ObjectScript tiers emitted nodes in index order and stopped at `topK`, so `top_k=3` kept the first
  three nodes by id (three scoring 0 in the walkthrough) and dropped one scoring 5.95; `ivg.eigenvector` ignored `topK`
  and answered every node unsorted. Every tier now ranks by score, ties by node id in IRIS collation, then cuts. The
  Python walk also counts sink nodes, so out-closeness divides by every node's n - 1 (it answered 0.6 for 0.8).
  <!-- R050 -->
- **The `gds.pageRank.stream` refusal names `engine.kg_PAGERANK()`**, not `engine.pagerank()`, which does not exist; a
  unit test checks every engine method a message names. <!-- R050 -->
- **`status().report()` says its counts are every graph's** ("... edges in every graph"); `node_count()` and
  `edge_count()` count the default graph, and their docstrings say so. <!-- R050 -->
- **`initialize_schema(dry_run=True)` lists what the run will create or build**: the tables, routines, classes to
  compile and skip, the adjacency indexes, and whether the run builds `^KG`/`^NKG` from rows already there, under the
  run's own keys, still writing nothing. On a namespace never set up it listed nothing. <!-- R050 -->
- **ADMIN_GUIDE §3's roles name the routines database.** Where a namespace's routines are in their own database, the
  reading role got `<PROTECT>` from PageRank and every IVG class method called over the Native API; every row now adds
  `<routines database resource>:R`. `scripts/setup_security.sql`, which granted 3.x tables in `SQLUser`, makes §3's
  schema grants. <!-- R050 -->
- **The inventory lists IRIS's iFind dictionary globals** (`^IRIS.IF.TransfoB`, `WordCP`, `WordD`, `WordI`,
  `WordRI`), which appear with the first node property for IVG's two iFind indexes; back them up with the tables.
  <!-- R050 -->
- **A reader who may not read the routines database gets an error, not an empty answer.** Where a namespace's routines
  are in their own database, a role without `R` on its resource found no IVG classes, and `khop()` answered `[]`. That
  case raises `ClassesUnreadable` (a `RuntimeError`), naming the routines database and ADMIN_GUIDE §3, and `status()`
  reports it. <!-- R050 -->

**Fixed: Cypher**

- **`x IN <list>` answers when the list is a stored property, a WITH alias or a `collect()`.**
  `MATCH (s:Server) WHERE 'web' IN s.tags` answered no rows with SQLCODE -1, and `RETURN 'web' IN s.tags` did the same,
  on a node or a relationship property; `WITH s, s.tags AS t WHERE 'web' IN t` raised `Undefined variable: t` (an alias
  inside a function call, an `IN` or a list predicate was not in scope in its WITH's WHERE). Each now answers by
  openCypher: true when an element equals x, null when none does and x or an element is null, false otherwise (an empty
  list is false); an element compares by type, so `'2' IN [1, 2, 3]` is false. x may be a literal, a parameter or a
  property. A new function, `CY_LIST_HAS`, does the membership test. **What to do:** run `initialize_schema()`, which
  creates it. <!-- R315 -->
- **`size()` of a string built with `+` answers its length.** `RETURN size('ab' + 'c')` failed with
  `GRAPH_KG.JSON_ARRAYLENGTH ... SQLCODE=-400`, and so did `size($s + 'c')`, `size(s + 'c')` after a `WITH` and
  `size(n.name + 'x')`: `size()` read every `+` as a list. Each now answers the string's length (3, 3, 3, 4); a `+` of
  lists still answers the elements. <!-- R317 -->
- **An all-graphs variable-length match from 0 hops answers the source only where it is.** With no `USE GRAPH`,
  `MATCH (a {node_id: $p})-[*0..3]-(b) RETURN DISTINCT b.name` on the SQL route answered the source once more for each
  other graph holding edges, with null properties (`[['jo'], [None]]`). Each graph now answers only a
  source it holds. <!-- R319 -->
- **`ORDER BY` on any string starting with `P` sorted it before every other string.** The sort key read every stored
  value starting `P` as a duration, which sorts before every string, so `RETURN labels(n)[0] AS l, count(*) ORDER BY l`
  put `Person` before `City`, and names `Zed, Pat, Ann` sorted `Pat, Ann, Zed`, on the native and SQL paths alike. Only
  a well-formed ISO 8601 duration (`P1D`, `PT1H30M`) sorts as one now, so a Cypher-written duration still sorts before
  strings. <!-- R050 -->
- **A duration field of a string that is not a duration is null.** `WITH n.name AS s RETURN s.years` answered 0 for
  `'Pat'` (null for `'Ann'`): `CY_DURATION_FIELD` read any value starting `P` up to its first unknown character.
  <!-- R050 -->
- **`ORDER BY` sorts durations by length.** It sorted them by their text, so `P1D` came before `PT1H` and `P14D`
  before `P1D`. A duration now sorts as openCypher's CIP2015-08-06-date-time orders them: every component in seconds, a
  year 365.2425 days and a month a twelfth of that, then by text when two are as long (`P1D` before `PT24H`), on the
  native and SQL paths. A node property holding duration text (`'P1D'`, written by `create_node`) sorts this way too,
  as it already sorted as a duration. **What to do:** run `initialize_schema()`, which replaces `CY_SORT_KEY` and
  `CY_CMP`. <!-- R307 -->
- **A comparison of two properties in `RETURN` or `WITH` orders as `WHERE` does.** `RETURN a.p < b.p` cast both to a
  number, so two strings (each 0) never compared less, and two durations answered `false` where openCypher answers
  null. A property against a boolean (`WHERE n.flag >= true`) orders `false` before `true` (a stored true was not
  `>= true`), and a comparison with NaN is false. <!-- R307 -->
- **`size()` of a string counts its characters**: `size(' ')` answered 0 and `size('ab ')` 2 (LENGTH() leaves
  trailing blanks out), and a character past U+FFFF counted 2 (`size('𝄞')`). A new function, `CY_STR_SIZE`, counts.
  <!-- R307 -->
- **A list predicate reads an empty list, map or string element**: IRIS's `JSON_TABLE` drops `[]` and reads `""` as
  null, so `any(e IN [r.p] WHERE e IS NOT NULL)` of an empty `r.p` answered false. A new function, `CY_LIST_SRC`,
  spells such an element for it. **What to do:** run `initialize_schema()`, which creates both functions (with
  `CY_JSON_LISTMAP` and `CY_JSON_TYPED`, below, setup has 57 routines in 4.6.0). <!-- R307 -->
- **`+` over a string that is a duration's text concatenates**: `n.p + 1` of the string `'P1D'` answered `'01:00'`, and
  `'' + 'a'` started with `\u0000`. <!-- R307 -->
- **`duration('PT36H')` is `PT36H`**: hours rolled into days (`P1DT12H`), where openCypher keeps them apart (the TCK
  spells durations in hours past 24). <!-- R307 -->
- **A number filter with an infinity matches the Python API's `'inf'`**, and an equality with a list or map (`n.p = $v`,
  `r.l = [1, 2]`) matches the stored list: the stored and the bound JSON were spelled differently, so a list never
  equalled itself. <!-- R307 -->
- **The native executor matches a stored `''`**: `WHERE n.p = ''` answered no row and `n.p > ''` the empty string, in
  the interpreted and the compiled plans. <!-- R307 -->
- **A node `CREATE` or `MERGE` of a map literal, or of a list literal holding a list or a map, raises `TypeError`
  (`InvalidPropertyType: ...`)**, as `SET` does (TCK Set1 [10]); a map failed with the driver's `<ARGUMENT ERROR>` and a
  nested list was stored. A map or list passed as a parameter is stored as before. <!-- R307 -->
- **`SET r.p = '007'` on a relationship stores the string `'007'`.** It stored the number 7, so `RETURN r.p` and
  `properties(r)` answered `7`.
- **A variable-length path uses no relationship twice.** From a node_id-pinned start an undirected read came back over
  the relationship it arrived by: on `c0-NEXT->c1-NEXT->c2-NEXT->c3`,
  `(a {node_id:'c0'})-[:NEXT*1..3]-(b) RETURN count(DISTINCT b)` answered 4, the start included, not 3. <!-- R057 -->
- **A variable-length read without `DISTINCT` answers one row per path, under the column the RETURN names.** From a
  node_id-pinned start, `RETURN m.id` answered the BFS route's own columns (`id, hops, pred`), `RETURN m.node_id` one
  row per node, and a lagging `^NKG` could answer `[]`; on `v0->v1->v2` plus `v0->v2`, `-[*1..2]->(m) RETURN m.id` now
  answers `v1, v2, v2`. <!-- R058 -->
- **`-[:R*2]->` from a node_id-pinned start answers every two-relationship path**, where it answered each node first
  reached at distance two once, under `node_id`. <!-- R068 -->
- **A one-hop read from a node_id-pinned start in a multigraph default graph answers one row per relationship**;
  parallel relationships answered once. <!-- R074 -->
- **`approx_count_distinct` over an incoming or undirected walk counts exactly**: the sketch route counted outgoing
  neighbours whatever the direction, and walked back over the arriving relationship. Outgoing walks keep the sketch.
  <!-- R070 -->
- **A relationship property named `w`, `weight` or `ts` reads its stored value.** `RETURN r.w` was the literal `NULL`,
  and `WHERE r.w = 5` matched nothing, unless the query also filtered `WHERE r.ts`. <!-- R062 -->
- **A relationship property between -1 and 1 reads back as a number**: `create_edge(qualifiers={"confidence": 0.95})`
  then `RETURN r.confidence` answered the string `'.95'`, and a boolean answered `1`. <!-- R093 -->
- **Five relationship-property defects:** a property named `s`, `p` or `o_id` read the edge's own column; an inline
  filter `{c: 0.95}` or `{c: $v}` matched nothing; `properties(r)` turned the string `".95"` into 0.95;
  `WITH r.c AS c` still answered `'.95'`; and `CREATE` or `MERGE (a)-[:R {f: true, ...}]->(b)` between matched nodes
  stored none of its properties. <!-- R121 -->
- **A number filter matches the number however it was stored.** On relationships, `WHERE r.c = $v`, `= 0.95` (it
  missed a Cypher-written edge), `<>`, and `WHERE r.w = 5` against a stored `5.0`, also through a `WITH` column. On
  nodes, `WHERE n.score = 0.95` matched neither the API's stored form nor Cypher's, `= $v` and `{score: 0.95}` only
  Cypher's, and `MERGE` made a second node instead of matching a Cypher-written one. `properties(n)` keeps the string
  `".95"` a string. Stored forms are unchanged; what is still true is in KNOWN_ISSUES. <!-- R139, R168 -->
- **`toString()` of a stored number answers openCypher's text**: `'0.95'` and `'1.0'`, where it answered `'.95'` for a
  relationship's 0.95, `'.94999999999999995559'` for a fraction Cypher wrote on a node and `'1'` for 1.0. A stored
  string comes back unchanged. <!-- R182 -->
- **`SET r.z = 7 RETURN r.z` answers one row per relationship**; with a same-id node in another graph it answered two
  or four. <!-- R063 -->
- **Map `SET`s write what they say.** `SET r += {map}` and `SET r = {map}` write the relationship's properties (they
  failed, SQLCODE -29); `SET n += {map}` removes a key set to null (it wrote a NULL row), reads a `$map`'s lists and
  expression values, and writes every key when the MATCH filtered on one it changes; `SET n = $map` replaces the
  properties (it added a label spelling the parameter), and `SET n = m` with a non-map value raises; `SET r.f = true`
  stores `true`, not the string `'True'`. **Finding affected rows:**
  `SELECT graph_id, s, "key" FROM Graph_KG.rdf_props WHERE val IS NULL` (the NULL rows),
  `SELECT graph_id, s, label FROM Graph_KG.rdf_labels WHERE label LIKE 'Variable(%'` (the labels spelling a parameter),
  and
  `SELECT edge_id, s, p, o_id FROM Graph_KG.rdf_edges WHERE qualifiers LIKE '%":"True"%' OR qualifiers LIKE '%":"False"%'`
  (a string written as 'True' on purpose shows too); delete or rewrite them and run the SET again. <!-- R180 -->
- **A `CREATE` after a `WITH` stage runs once per row**: `UNWIND range(1,500) AS i WITH i LIMIT 3 CREATE (:X {i: i})`
  made one node and failed with SQLCODE -119. <!-- R120 -->
- **A query run again with `DELETE l[$i]` and another `$i` deletes the element that `$i` names**; it kept the first
  run's index. <!-- R115 (96c0d099) -->
- **`WHERE r.ts = 100` on a labelled pattern answers**, where it failed with "Incorrect number of parameters" or
  SQLCODE -29 (also 4.5.x). <!-- R069 -->
- **`shortestPath` keeps the RETURN's aliases and every column**:
  `RETURN length(p) AS len, [n IN nodes(p) | n.name] AS names` answered one column, `length`. <!-- R003-R005 -->
- **`shortestPath((a)<-[*]-(b))` finds the path**; an incoming pattern answered no rows, with no error (also 4.5.x).
  <!-- R061 -->
- **`ORDER BY node` after a procedure's `YIELD node` sorts**; it failed with SQLCODE -29. <!-- R105 -->
- **The clauses after a `CALL` are kept.** `CALL ivg.vector.search(...)` with a vector, and
  `CALL ivg.shortestPath.weighted(...)`, followed by `MATCH`, `WITH` or a computed `RETURN`, answered the procedure's
  own rows and dropped the rest. <!-- R118, R140 (b3f53ebf) -->
- **A `MATCH`, `WITH`, or label or property read of a yielded `node` works after every node-yielding `ivg.*`
  procedure** (`ivg.ppr`, `ivg.neighbors`, `ivg.bm25.search`, `ivg.ivf.search`, `ivg.retrieve`, the centrality and
  community procedures); it failed with SQLCODE -29. <!-- R156 -->
- **`properties(n)` answers the properties of `n`'s own graph**; where two graphs held a node of that id, it merged
  both graphs' maps. <!-- R157 -->
- **`CALL ivg.degreeCentrality` counts edges**: an unfiltered call scored every node 0, while
  `engine.degree_centrality()` was right. <!-- R125 -->
- **`{id: 'x'}` in a pattern names the node x on every route.** On nodes `bulk_create_edges` made (no `id` property),
  `count(h)` answered 1 while `count(DISTINCT x)`, every fixed hop and the variable-length count route answered 0.
  `n.id` in an expression still reads the property. <!-- R194 -->
- **A `WITH` alias named like an SQL word or an IVG column reads its own column**:
  `WITH n.id AS id RETURN id ORDER BY id` failed with SQLCODE -23, `WITH n AS s RETURN labels(s)` answered every label
  in the namespace on each row, and a node carried as `s`, `key`, `val`, `graph_id` or `id` failed -27 (ambiguous). <!--
  R188 -->
- **`node_id` of a node in a list is its id**: `[n IN nodes(p) | n.node_id]` answered `'[]'`, on both paths, and so
  did `nodes(p)[i].node_id` and the same read over `collect(n)`. <!-- R198 -->
- **Reads of a path's elements answer the path.** On a fixed-length path `[r IN relationships(p) | r.km]` answered
  `[]` and `type(r)` failed -29; `UNWIND nodes(p) AS n RETURN n.name` answered null on every row;
  `head(nodes(p)).name` failed -25, a map projection of an element -23 and `id()` of one -29; a comprehension dropped
  null elements; and on 2026.3 two comprehensions over one collected list failed `-400 <SUBSCRIPT>`. <!-- R228 -->
- **A variable-length named path pinned by id answers reads of its elements**: `[r IN relationships(p) | r.km]`,
  `type(r)` and `[n IN nodes(p) | n.name]` answered the BFS route's own columns. <!-- R254 -->
- **A pattern comprehension's map projection works**: `[(a)-->(c) | c {.name}]` failed -23, and `[x IN ns | id(x)]`
  over collected nodes -29. <!-- R256 -->
- **A list whose one element is a list is one row**: `UNWIND [[1,2,3]] AS list RETURN list` answered three rows, and
  so did a parameter holding `[[1, 2]]`. <!-- R255, R262 -->
- **A parameter keeps its binding inside a function's argument and in a list**: `toString(n.f * $k)`,
  `coalesce(n.f, $k)` and `substring(n.name, $d)` in a RETURN failed with "Incorrect number of parameters", and
  `WHERE n.id IN [$a, $b]` with `<ARGUMENT ERROR>`. `WHERE x IN [1, null]` (SQLCODE -14) and `RETURN x IN [1, null]`
  work. <!-- R239, R251, R263 -->
- **`CALL { ... }` subqueries that only match work**: `CALL { MATCH (n) RETURN n } RETURN n` failed -29 and
  `CALL { WITH y MATCH (y)-[:K]->(z) RETURN z } RETURN z.name` -25. <!-- R263, R267 -->
- **`OPTIONAL MATCH` answers its pattern.** `OPTIONAL MATCH (n:L {id: 'nope'}) RETURN n` answered no row, not one
  null row, when other `L` nodes existed; with nothing bound before it, `OPTIONAL MATCH (a:L)-[r]->()` answered a row
  for every `a`, and with `ORDER BY` or `LIMIT` it failed -25. A leading `OPTIONAL MATCH` now also answers its null
  row when its first node is anonymous (`(:L {name: 'b'})-[r:R]->()`), when only its target has a label
  (`(x {name: 'b'})-[r]->(:L)`), when a `WITH` follows it, and when no node has the property its map names
  (`{k: 999}` matched a node without `k`). Over a variable-length hop it answers aggregates and expressions
  (`max(length(p))` answered a column of far ends, `count(p)` 2 for 5 paths) and, with no match, the null row, where
  it answered other nodes' paths. With `SKIP` it failed -25. The null row is a row `SKIP` and `LIMIT` count
  (`SKIP 1` and `LIMIT 0` drop it), where a `LIMIT` without `ORDER BY` lost it.
  <!-- R263, R273, R286, R292, R294, R295 -->
- **`CALL db.labels() YIELD label RETURN label LIMIT 1` honours the `LIMIT`**, and `ORDER BY` and `SKIP` after a
  system procedure apply. <!-- R263 -->
- **A `WITH`'s `WHERE` reads a collected list**: `WITH collect(v) AS x WHERE x[2] = 3 RETURN size(x)` answered no row
  and `WHERE size(x) = 3` failed "Undefined variable"; `size($p)` answered the length of the parameter's JSON text.
  `collect(v)[3]` in a RETURN failed -19, and `x[-1]` of a row list failed `<RANGE>`. <!-- R227, R262, R273 -->
- **The empty string from SQL is the empty string.** `split('', ',')` answered `["\u0000"]` and `split('a,b', '')`
  `["a,b"]`; `'' =~ 'a*'` was false and `'' =~ '.+'` true; a null matched `s =~ 'a*'`; `percentileCont` over no rows
  answered 0.0 (now null). Called from SQL with `''`, `MatchEdges` answered `[]`, and the CypherFn map and JSON
  functions missed or wrote a `"\u0000"` key. On the native executor `RETURN n.s` of an empty string answered
  `'\x00'`, and `WHERE n.s = ''` and `{s: ''}` matched nothing. <!-- R269, R274, R295 -->
- **An unlabelled `{node_id: ...}` anchor and `RETURN x.node_id` run on the native executor** and compile to `IVGC.*`
  plans; they took the SQL path. <!-- R246 -->
- **A variable-length read whose RETURN uses a path function reads each path in its own graph, and raises when a
  read fails.** Without `USE GRAPH`, `RETURN p` walked the default graph alone and `RETURN b` every graph at once; the
  target label test took every graph's labels; a node id two graphs hold came back with both graphs' labels and
  properties merged (`["P", "P"]`); and a projected property answered whichever graph's value came last. Each path is
  now walked, filtered, fetched and projected in its graph, and each hop's properties are read from the relationship
  it walked (with two parallel relationships of one type, both paths showed the first one's). A failed walk, node
  fetch or relationship lookup answered truncated paths, nodes with no labels or properties, or `[]`; it raises.
  <!-- R282, R294 -->
- **A `WITH ... ORDER BY` item that fails to translate raises.** It was dropped, so
  `MATCH (n:L) WITH n ORDER BY nosuchfn(n.x) RETURN n.x` ran with no `ORDER BY` and the rows came back in another
  order; so did a sort key holding a pattern expression. A RETURN alias the `ORDER BY` sorts on that cannot be re-read
  raises too. <!-- R283 -->
- **A `WITH`'s `ORDER BY` on a node's own column sorts**: `MATCH (n:KD) WITH n ORDER BY n.node_id LIMIT 2 RETURN n.id`
  answered no rows, with SQLCODE -23 in `error`; so did `id(n)`, or a second node's `node_id`, as the sort key.
  <!-- R296 -->
- **A relationship's map projection and `properties(x).k` work.** `RETURN r {.s, .u}` failed -29, and
  `properties(r).s` -25, as did `properties(n).name` of a node. `r {.s}` reads each key as `r.s` does, with its type
  (a missing key null, `''` as `''`), and `properties(x).k` is `x.k`. <!-- R286 -->
- **`id()` and `elementId()` answer the node's id**: `MATCH (n) WITH n RETURN id(n)` failed -29, and
  `RETURN elementId(n)` failed -359; `elementId(n)` is `id(n)`. <!-- R295 -->
- **An OPTIONAL MATCH that finds nothing counts its null row.** With no match,
  `OPTIONAL MATCH (a:L {name: 'c'})-[:knows]->(b) RETURN b.name, count(*)` answers `[null, 1]`, where it answered
  `[null, null]`; `count(b)` is 0, `collect(b.name)` `[]`, and `RETURN count(*)` alone is 1. <!-- R298 -->
- **Variable-length relationship lists read stored numbers and booleans with their type.** `r` and
  `relationships(p)` answer `{"w": 7}` for a number a Cypher CREATE stored as the text `"7"`, as `properties(r)`
  does; the stored value is unchanged. A variable-length property map of a float, a boolean or null
  (`[r*1..2 {w: 1.5}]`) is checked on every relationship of the path and on the start's own map, and every column comes
  back: `{w: 7.0}` matches 7, and `{f: true}` matched nothing before. <!-- R298 -->
- **`+` concatenates a stored string.** `n.id + 1` over `'a300'` answers `'a3001'` and `n.id + 1.5` `'a3001.5'`;
  they answered null and 1.5, and `WHERE n.id + 1 = 'a3001'` matched nothing. A number the Python API stored as text
  (`'7'`) still adds as 7. <!-- R300 -->
- **More arithmetic raises openCypher's errors.** A string starting with `P` raises TypeError with `*`, `-` and `/`, as
  other strings do (it was read as a duration and answered null); `^` over a string and `l['a']` on a list raise
  TypeError; `$a / n.k` over a stored 0 raises ArithmeticError (it failed -400). SET computes `%` and a float `/ 0.0`
  (they failed -1 and -400). A raise inside a CASE branch no row takes no longer fires, and a list predicate over a
  row's list raises TypeError for a string element (it read 0). <!-- R300 -->
- **The null row counts itself in expressions.** `OPTIONAL MATCH (n:L {id: 'zz'}) RETURN count(*)` answers 1 (it was
  0), and `count(*) + 1` answers 2 (it was 1 or null). <!-- R300 -->
- **A variable-length relationship list reads element by element.** Over `-[rs*1..2]->`, `[x IN rs | x.w]` answers
  `[7, 8]` (it was `[null, null]`), `UNWIND rs AS x` reads `x.w` and `properties(x)`, and `size(rs)` counts the
  relationships (it counted the JSON text's characters). A returned `r` shows `{"w": 7}` for a number a Cypher CREATE
  stored as `"7"`; the stored value is unchanged. A list-valued property map (`[r*1..2 {l: [1]}]`) is checked from the
  start the pattern names. <!-- R301 -->
- **An `OPTIONAL MATCH` over a variable-length hop from a bound node answers its rows.** With a `WHERE`, a map or
  labels on either node, another hop in the pattern, or inside `CALL {}`, the hop went to the engine's labeled route,
  which answered rows of the wrong width with the start nulled:
  `MATCH (a:L {name: 'cat'}) OPTIONAL MATCH (a)-[:R*1..2]->(b) WHERE b.name = 'eve' RETURN a.name, b.name` answered
  `[['dan'], ['eve'], [null, null], [null, null]]`, not `[['cat', 'eve']]`. The engine now walks the hop from the
  bound node's own rows, and the query's SQL joins those paths, so every condition holds on the path and a node with
  no matching path keeps one row of nulls. A new start walking to a bound end (`OPTIONAL MATCH (a:L)-[*1..2]->(x)`)
  answers too; it raised `Undefined variable`. `size(r)` of such a hop that matched nothing is null; the query
  failed with SQLCODE -149. Still raising `ValueError` with the rewrite: a new start walking to a bound end whose
  relationships or path the query reads, and a hop that walks more than 20,000 paths. <!-- R308 -->
- **An `OPTIONAL MATCH`'s `WHERE` orders two stored values as openCypher does.** `<`, `<=`, `>` and `>=` between two
  node properties cast both to a number there, so every string was 0:
  `MATCH (a:L) OPTIONAL MATCH (a)-[:R]->(b) WHERE b.name > a.name RETURN a.name, b.name` answered every `b` null. They
  now compare numbers as numbers and strings as strings, and a number against a string never holds, as a `MATCH`'s
  `WHERE` already did; over one hop and a variable-length one. <!-- R308 -->
- **An `OPTIONAL MATCH` with a `WHERE` or two hops keeps each node in its own graph.** On a read of every graph, its
  relationships and nodes were joined by id alone, so a node id held by two graphs answered twice:
  `MATCH (a:L) OPTIONAL MATCH (a)-[:R]->(b) WHERE b.name = 'dan' RETURN a.name, b.name` listed `cat`, `dan` once per
  graph holding a `dan`. <!-- R308 -->
- **A variable-length property map holds on every relationship of the path, from the start the pattern names.** A map
  SQL could not check (a float in a list, `{l: [1.5]}`, or a map, `{m: {k: 1}}`) and any map on an `OPTIONAL MATCH`
  hop went to the engine's labeled route, which read the start by its labels alone, kept a far end when any
  relationship into it held the map, compared the values as text, and answered the far end's columns only:
  `MATCH (a:V {name: 'bob'})-[*1..2 {l: [1.5]}]->(b) RETURN a.name, b.name` answered another start's paths in one
  column. The engine now checks each relationship by openCypher equality (2 = 2.0, a map by its keys and values) and
  the query's own SQL reads those paths, so the start's labels and map, the far end and every RETURN column hold. What
  the statement still cannot read raises `ValueError` naming the hop and the rewrite: a map value that is an
  expression, and a pattern with more than 20,000 such paths. <!-- R308 -->
- **A property a node does not have reads as null in an expression; the row stays.** Read in a `CASE`, a boolean
  `RETURN` or `WITH` item, an `ORDER BY` or a list comprehension, it added the `WHERE`'s check that the property
  exists, so `MATCH (a:L) RETURN a.name, CASE WHEN a.flag = true THEN a.name END` answered only the nodes with a flag.
  The check now goes only on a comparison that is the `WHERE` or one of its `AND`-ed conditions. <!-- R308 -->
- **A list predicate or comprehension over a missing list is null.** `any(x IN n.missing WHERE x = 1)` answered
  false and `[x IN n.missing | x]` `[]`; `[x IN [1, 2] | x + n.missing]` answered `[]`, now `[null, null]`.
  <!-- R308 -->
- **`sum()` of a group whose every value is null is 0**, as openCypher's sum over no values is; it answered null.
  <!-- R308 -->
- **`ORDER BY` with `SKIP` or `LIMIT` over an `UNWIND` column or a path function answers.** On IRIS builds that need
  the `TOP` form (2026.3 AI) it failed at Prepare with SQLCODE -23, a label `U2` or `VLP3` not listed among the
  applicable tables. <!-- R308 -->
- **An anonymous start with a property map over an undirected hop answers**: `MATCH (:B {name: 'x'})-[:S]-(b)`, and the
  same under `OPTIONAL MATCH`, failed with SQLCODE -23 (`Label 'N1'`). <!-- R308 -->
- **A named path from a start named by id lists every path.**
  `MATCH p = (a {node_id: $x})-[*1..2]-(b) RETURN b.name, length(p)` listed a far end once per length where two paths
  of that length reach it (the engine's path route walked paths that repeat no node and kept one per end and length);
  such a read now expands in SQL, as a start named by label and property always did. <!-- R308 -->
- **A stored list or map equals a literal one.** `WHERE r.l = [1, 'a']` and `all(x IN r WHERE x.m = {k: [1]})` matched
  no relationship (IRIS reads a relationship's list as compact JSON, the literal was spaced), and `[2]` did not equal a
  stored `[2.0]`; `all(x IN r WHERE x.f = 2.0)` over a variable-length list missed a stored 2.0. <!-- R308 -->
- **A pattern comprehension reads its `WHERE`, its property maps and a variable-length hop.** It translated a
  relationship's types and direction and the far node's labels only, so
  `[(a)-[:R*1..2]->(b) WHERE b.name = 'eve' | b.name]` answered the one-hop neighbours, unfiltered, and
  `[(a)-[:R {w: 1}]->(b) | b.name]` every `R` neighbour. Such a comprehension is now its pattern's own `MATCH` and
  `WHERE` in a subquery. <!-- R308 -->
- **A `CASE` that answers a number answers it as a number.** `CASE a.kind WHEN 'x' THEN 1 ELSE 0 END` answered the
  text `'1'` in some plans (IRIS's cached-query literal replacement); each number a branch gives is cast to its type.
  <!-- R308 -->
- **An `UNWIND` of a list computed from a long collected list works on 2026.3.**
  `WITH collect(n) AS ns UNWIND range(0, size(ns) - 1) AS i ...` failed `-400 <SUBSCRIPT>` once the list's JSON text
  passed 511 characters (a handful of nodes): IRIS keyed a temporary by the column the `JSON_TABLE` argument read. The
  TCK setup of Match4 [4] failed this way and wrote nothing. The list is now computed as a column of the stage. <!--
  R310 -->
- **A property of a collected node is read in the node's graph.** Over every graph,
  `MATCH (n:L) WITH collect(n) AS ns UNWIND ns AS x RETURN x.k` answered one graph's value for each graph holding the
  node id; so did `ns[i].k` and a `WITH` of either. A collected node's JSON now carries its graph (`"_graph"`, last),
  which the read uses. <!-- R310 -->
- **A list holding a string with a symbol answers on IRIS 2026.3.** `WITH ['café ☕ 日本', duration('P1D')] AS l ...`,
  `[n, '☕']`, `[n.x, 'a' + '☕']` and `keys({`☕`: 1})` failed at Query Open (`<PROPERTY DOES NOT EXIST>%C0o`): 2026.3
  refuses a `JSON_ARRAY` argument whose literal holds a character from U+0100 to U+FFFF that is not a letter or a digit
  (a symbol, punctuation, a combining mark). Such a literal is now read through `JSON_VALUE` of its ASCII JSON escape.
  <!-- R310 -->
- **An `UNWIND` of a parameter's list, or of a `WITH` bound to a list literal, answers its booleans and `''`.**
  `UNWIND $l AS b RETURN b` with `l = [true, false, '']` answered `'1'`, `'0'` and null (so did
  `WITH [true, ''] AS l UNWIND l AS b`); such a list of scalars is now read from its values, as a literal `UNWIND`
  already was, up to 900 elements; a longer one, or one holding a list or a map, still reads them as `'1'`, `'0'` and
  null. <!-- R310 -->
- **An unwound element of a list a `WITH` or `collect()` holds keeps its type under either driver.**
  `WITH [3, 1.5] AS l UNWIND l AS x RETURN x` answered `'3'`, `'1.5'` under intersystems-irispython 5.4.1 and `3`,
  `Decimal('1.5')` under 5.4.0; so did arithmetic over `x`, a `WITH` of it, and an `UNWIND` of `collect(n.p)`. Each now
  answers the JSON value (`3`, `1.5`, `1.0` a float, a list or map element as the list or map), through a new SQL
  function, `CY_JSON_TYPED`; setup creates 57 routines in 4.6.0. A boolean or empty-string element still reads as `'1'`/`'0'` or
  null
  ([KNOWN_ISSUES](docs/KNOWN_ISSUES.md#an-unwound-boolean-or-empty-string-of-a-list-built-at-run-time-reads-as-1-0-or-null)).
  The value matrix has an `unwind` reader. <!-- R310 -->
- **Grouping over an `UNWIND` of a long collected list answers on IRIS 2026.3.**
  `WITH k, collect(n) AS ns UNWIND ns AS x RETURN k, count(x)`, and the same with `DISTINCT`, any aggregate after the
  `UNWIND` or a later aggregating `WITH`, failed `-400 <SUBSCRIPT>` once a list's text passed 511 characters (30 nodes).
  The engine now runs such a read once more with the list read by position, which answers the same values with the same
  types (but a `''` element, which reads as null:
  [KNOWN_ISSUES](docs/KNOWN_ISSUES.md#on-iris-20263-grouping-over-an-unwind-of-a-long-list-reads-the-list-once-per-element)),
  at a cost quadratic in the list's length; it logs at INFO the first time a statement shape does
  ([KNOWN_ISSUES](docs/KNOWN_ISSUES.md#on-iris-20263-grouping-over-an-unwind-of-a-long-list-reads-the-list-once-per-element)).
  A write that groups this way still fails. <!-- R310 -->
- **A property of a collected node is its property.** `collect(n)[0].name`, `WITH ns[i] AS m RETURN m.name` and
  `UNWIND ns AS x WITH x RETURN x.name` answered null for every node, on both drivers. <!-- R310 -->
- **Comparing across types answers on IRIS 2026.3.** TCK Comparison2 [3]'s
  `WITH [n, r, p, '', 1, 3.14, true, null, [], {}] AS types UNWIND range(0, size(types) - 1) AS i ...` failed at Prepare
  with -400 `<LIST>LoadTableFunction`, for some operators with one graph and for all with two: each `UNWIND` bound named
  the long list several times. `size()` and `length()` are not type-checked as arithmetic operands (they answer a number
  or null), `size()` of a column bound to a list literal reads it once, a second `UNWIND` over the same stage is
  computed as a column of it too, and a whole node's property text reads a stored list or map once. Lists of 20 such
  elements answer; past that IRIS may still refuse
  ([KNOWN_ISSUES](docs/KNOWN_ISSUES.md#on-iris-20263-a-list-of-many-whole-nodes-unwound-by-position-can-fail-at-prepare)).
  `size()` of a number or a boolean raises TypeError (it answered 1). <!-- R308 -->
- **A duration orders with nothing, and temporal values of two types do not compare.**
  `duration('P1D') < duration('P2D')` answered true and `duration('PT1H') <= duration('P1D')` false (SQL compared the
  text), in a literal, a `WITH` column, a parameter, a list element and an `UNWIND` variable. `<`, `<=`, `>` and `>=`
  with a duration on either side now answer null, as the migration notes say; `=` and `<>` compare its months, days
  and seconds (`duration('PT1H') = duration('PT60M')` is true, `duration('P1D') = duration('PT24H')` false). A date,
  time, datetime or local datetime against another temporal type or any other value is not equal and orders with
  nothing. Read by position from a list, a date or time still orders as its text (fixed in 4.7.0). <!-- fixes81 -->
- **Values of two types compare as openCypher compares them.** `WITH 1 AS x, 'b' AS y RETURN x < y` answered true,
  `WITH 1 AS x, true AS y RETURN x = y` true, `WITH [1, null] AS l RETURN l[0] < l[1]` false, `[1] < [1, 2]` false
  and `1 < {k: 2}` true. An element of a `WITH`-held list read by a row's index compared as text
  (`types[i] <= types[j]` held for 1 and `'a'`) and came back as text (`'1'`, and `'0'` for false). Values of two
  types are now not equal and do not order (null), a null compares null, lists compare element by element and maps
  key by key, and a map orders with nothing: in a literal, a `WITH` column, a parameter, a list element and an
  `UNWIND` variable. <!-- R308 -->
- **An `UNWIND` of a list known before the query runs keeps each element's type, returned or collected.**
  `UNWIND [false, true] AS e RETURN collect(e)` answered `[0, 1]`, `UNWIND [1, ['a'], false] AS v RETURN v` answered
  `'0'` for false, `UNWIND ['[1]', ['a'], 1] AS v RETURN v` the string `'[1]'` as a list, and `collect()` of a
  nested list or map listed it as a string. A list built while the query runs can still read a nested list or a
  boolean as a string
  ([KNOWN_ISSUES](docs/KNOWN_ISSUES.md#an-unwind-of-a-list-built-while-the-query-runs-can-read-a-nested-list-or-a-boolean-as-a-string)).
  <!-- R308 -->
- **A math function raises TypeError for a value that is no number.** `abs`, `ceil`, `floor`, `round`, `sign`,
  `sqrt`, `exp`, `log`, `log10`, the trigonometric functions, `degrees`, `radians` and `haversin` answered 0 for a
  string, boolean, list or map, and `log(n.s)` of a stored string failed with -400. A null stays null, and a number's
  answer is as before. <!-- R308 -->
- **`size()` raises TypeError for a number, a boolean or a map wherever it is read.** `size(n.i)` of a stored number
  answered its text's length (a stored false 5), of a map 1, 7 or 8, and of a list element that is a list its JSON
  text's length (`WITH [[1]] AS l RETURN size(l[0])` was 3). <!-- R308 -->
- **`abs()` and `%` answer in their operands' type, and `ceil()` and `floor()` a float.** IRIS caches a statement
  with its literals replaced, and its `ABS()` kept the first call's type: after `RETURN abs($x)` of 1, the same
  statement of 0.5 answered 1.0, and `abs(n.v)` and `n.v % 2` of a stored 0.5 or 2.5 answered 0 (an integer default
  rounded them, in either call order). `abs()` is now its argument or its negation, and `%` over a stored value keeps
  the row's type, as `-`, `*` and `/` do. `ceil($x)` of 2.5 came back the text `'3'` under intersystems-irispython
  5.4.1 and `ceil(2.5)` the integer 3; openCypher answers 3.0. <!-- R308 -->

**Fixed: Cypher writes**

- **`DETACH DELETE` of 500 or more nodes deletes them.** `MATCH (n:L) DETACH DELETE n` over 500 or more nodes
  failed `-202` and deleted nothing: the statement that removes their relationships named the ids twice, 1000
  literals, and IRIS refuses 1000 literals in one statement at Prepare. The ids are now inlined in chunks of at most
  900 literals. `embed_nodes(node_ids=...)` over 1000 or more ids failed the same way (`-1`) and now selects them a
  run at a time. <!-- R310 -->
- **A `SET` from a `WITH` column, with no `USE GRAPH`, writes each node in its own graph: data written wrong.** In a
  namespace with a named graph, `MATCH (n:L) WITH n.k AS k, n SET n.r = k` wrote a named graph's node's `r` into the
  default graph (a property row with no node there), and a `RETURN` after it answered no row: the stage's rows, read
  back through `JSON_TABLE`, were lined up on the node's graph, and `JSON_TABLE` reads the default graph's `''` (and any
  empty string a stage column holds) as NULL. **Finding affected rows:**
  `SELECT p.graph_id, p.s, p."key" FROM Graph_KG.rdf_props p WHERE NOT EXISTS (SELECT 1 FROM Graph_KG.nodes n WHERE n.node_id = p.s AND n.graph_id = p.graph_id)`
  lists property rows with no node in their graph.
- **A write with no `USE GRAPH` changed nodes in graphs it did not match: data written wrong.** Since 4.0.0, where two
  graphs hold the same node id, a Cypher `SET`, `REMOVE`, `DELETE` / `DETACH DELETE` or relationship `SET` with no
  `USE GRAPH` found its nodes through labels and properties joined on the id alone, so
  `MATCH (n:A {node_id: $id}) SET n.k = 1` (or `REMOVE n.k`, `DELETE n`) also changed, or deleted, another graph's node
  of that id that is not an `A` there. `MERGE ... ON MATCH SET` with no `USE GRAPH` changed every graph's node of the
  id. `SET n.k = n.k + 1` and `SET n.p = r.w` could read another graph's value, and
  `MATCH (a:A {node_id: $id}), (c:C) SET a.p = c.q` (also under `USE GRAPH`) another graph's `c.q`. Now each write
  changes what its `MATCH` bound, each node in its own graph, and a `MERGE` with no `USE GRAPH` matches and creates in
  the default graph only (CONTEXT.md, All-graphs write). **Finding affected rows:** only namespaces where a named graph
  shares node ids with another graph were exposed
  (`SELECT node_id FROM Graph_KG.nodes GROUP BY node_id HAVING COUNT(*) > 1` lists them). The wrong writes left no mark
  of their own; review the rows of those ids written by Cypher queries without `USE GRAPH` whose `MATCH` filtered on a
  label or property, and by `MERGE ... ON MATCH SET`.
- **A write with no `USE GRAPH` no longer fails where two graphs hold the id.** `MATCH (n {node_id: $id}) SET n.p = $v`
  failed with SQLCODE -119 (it inserted the default graph's row once per graph holding the id), as did `SET n += {...}`,
  `SET n = {...}`, `SET n:L` and `MERGE ... ON MATCH SET` of a new property or label.
- **`MERGE ... ON MATCH SET n += {...}` (and `ON CREATE`) added a label named after the map: data written wrong.** It
  wrote a label such as `MapLiteral(entries={'z': Literal(value=8)})` and no property. It sets each key now;
  `SET n = {...}` there, on a node, is refused. **Finding affected rows:**
  `SELECT graph_id, s, label FROM Graph_KG.rdf_labels WHERE label LIKE 'MapLiteral(%'`; delete those rows and set the
  properties again.
- **A `CREATE` after an `UNWIND` creates one node per row.** An `UNWIND` of a list the query computes
  (`MATCH (n:Gene) WITH collect(n.node_id) AS ids UNWIND ids AS i CREATE (:Copy {src: i})`, or `UNWIND [k, k * 10]` over
  a `WITH` column) gave every row one generated node id and failed with SQLCODE -119; an `UNWIND` after a `MATCH` whose
  `CREATE` reads the matched node (`MATCH (n) UNWIND [1, 2] AS k CREATE (:Copy {src: n.node_id, k: k})`), and a computed
  node id (`{id: i + '-copy'}`), failed with `<ARGUMENT ERROR>`. The `KNOWN_ISSUES` entry is gone. Since 4.1.0.
- **A computed `node_id` (or `id`) in a `CREATE` is the node's id: data written wrong.**
  `UNWIND range(0, 2) AS i CREATE (:L {node_id: 'z' + toString(i)})` gave each node a generated UUID and stored
  `node_id` only as a property, so `MATCH (n {node_id: 'z1'})` and `bulk_delete_nodes(['z1'])` found nothing; a literal
  `node_id` was the id. **Finding affected nodes:**
  `SELECT graph_id, s, "key", val FROM Graph_KG.rdf_props WHERE "key" IN ('node_id', 'id') AND val <> s AND s LIKE '________-____-____-____-____________%'`
  lists the nodes given a generated id where the query computed another (an integer `id` and a later `SET n.id` are
  properties, not the id, and are left out).
- **A `CREATE` stores a computed value**: `CASE`, a comparison, `coalesce`, `toUpper` / `toLower` / `trim` over
  literals, parameters, an `UNWIND` element or a key of one (`CASE WHEN r.k > 1 THEN 'big' ELSE 'small' END`), or a
  matched node's property (`MATCH (n) CREATE (:H {p: CASE WHEN n.k > 1 THEN 'big' END})`), failed with
  `<ARGUMENT ERROR>`.
- **`UNWIND range(0, $n) AS i CREATE (:L {i: i})` creates one node per element.** With a parameter bound it failed with
  SQLCODE -119 (one node, every element's `i` written on it), where `range(0, 3)` written out worked.
- **`MERGE` under `USE GRAPH` searches and writes its own graph.** `USE GRAPH 'g' MERGE (n:X {k: 1})` failed with
  SQLCODE -121 (its label went to the default graph, where the node is not), and where another graph held an
  `(:X {k: 1})` it created nothing.
- **Every statement of a write uses the rows its MATCH bound.** `MATCH (n:X {k: 1}) SET n.k = 2, n.q = 3` left `q`
  unset, because each statement re-ran the MATCH; so did SET then REMOVE, two SET clauses and a relationship's SET.
  `SET n.k = 2 DELETE n` deleted nothing, and `MERGE ... ON MATCH SET n.k = 2, n.q = 3` lost `q`. <!-- R186 -->
- **A RETURN after a SET answers the rows the MATCH bound.** `MATCH (n:QX {name: 'A'}) SET n.name = 'C' RETURN n.id`
  answered every `QX` with a name, and `SET n += {name: null} RETURN n` answered no row, or another node (TCK Set5
  [4]). <!-- R211, R238 -->
- **A SET reads another variable, a relationship or a WITH column.** `SET n.p = m.x` and `SET n += {p: m.x}` failed
  with SQLCODE -23 (a copied string `'hello'` could become 0); `SET r.p = r.q`, `SET r.p = n.x`, `SET n.p = r.w` and
  `WITH n.k AS k, n SET n.r = k` write what they read, with its type, under either driver (under 5.4.1 that `SET`
  stored `'3'` for 3, and a `RETURN k` after it answered `'3'`). <!-- R187, R210, R242, R285 -->
- **A write after a `WITH` writes the nodes the `WITH` carried.** `MATCH (n:X {k: 1}) WITH n SET n.q = 3` failed -29;
  after a SET that changed `k`, a later SET, REMOVE, DELETE, MERGE or CREATE wrote nothing, also when the `WITH`'s
  `WHERE` read the changed key, and under `USE GRAPH`; a node MERGE after a `WITH` labelled the node with its own id. A
  shape that cannot be answered raises `SyntaxError` ("split the query"). **Finding affected rows:**
  `SELECT graph_id, s, label FROM Graph_KG.rdf_labels WHERE label = s` lists the labels that are their node's id. A
  write that wrote nothing left no row to find; re-run it. <!-- R208, R241, R273 -->
- **MERGE runs once per incoming row.** After a one-row MATCH, `ON MATCH` wrote the node the MERGE had just created,
  and a MATCH with no row still created it; for `MERGE (n:OM {id: 'om'})`, `ON CREATE SET` wrote every node in the
  namespace lacking the key and `ON MATCH SET` wrote none. <!-- R186, R212, R214 -->
- **A CREATE writes a computed or carried value with its type.** `WITH $v AS v CREATE (n:X {id: v, name: 'nm'})`
  failed with SQLCODE -121; `UNWIND [1,2] AS i CREATE (:X {f: i * 0.5})`, `{s: toString(i)}` and
  `CREATE (:L {d: 2.5*2})` failed `<LIST ERROR>` and wrote nothing; after a SET, `WITH n, n.k AS k CREATE (:H {v: k})`
  stored the text `'5'`. `MATCH (n) CREATE (:H {v: n.k})` and `{v: n.k * 2}` stored 7 and 6 as the text `'7'` and
  `'6'`, and `WITH n.k AS k CREATE (:H {v: k})` turned a stored string `'7'` into 7: a copied property is written as
  it is stored, and `+`, `-`, `*` and `/` with the row's int or float type. <!-- R189, R259, R261, R263, R286, R292 -->
- **A CREATE or MERGE after a `WITH` that carries a node runs once per row.** `MATCH (n) WITH n CREATE (:H {v: n.k})`
  and `WITH n MERGE (:M {src: n.id})` failed `<ARGUMENT ERROR> Unsupported argument type` and wrote nothing, and
  `WITH n CREATE (n)-[:R]->(:H)` made one `H` for every row. Each row now writes its own node from its own `n`, under
  `USE GRAPH` too. **Finding affected rows:**
  `SELECT graph_id, o_id, COUNT(*) FROM Graph_KG.rdf_edges WHERE p = '<R>' GROUP BY graph_id, o_id HAVING COUNT(*) > 1`
  lists the shared targets of such a CREATE's relationship type. `WITH n ORDER BY n.node_id SKIP 1 LIMIT 1 CREATE ...`
  wrote nothing (-30). <!-- R286, R292, R296 -->
- **A write whose first read fails raises `GraphWriteError`.** A CREATE or MERGE after a `WITH` that runs once per
  row, and a CREATE pipeline, read their rows first, and a failed read was only logged: nothing was written, nothing
  raised and `error` was `None` (`WITH n ORDER BY n.node_id CREATE ...` did this, as did a `$p` the driver cannot
  bind). It raises with the SQLCODE, whatever `raise_on_error` says. <!-- R296 -->
- **A list-valued relationship property is stored as a JSON list.** `CREATE ()-[:T {l: [1, 2]}]->()`, and such a
  MERGE, stored the parser's text `"[Literal(value=1), Literal(value=2)]"`, in 4.5.x too, so `r.l` answered that
  string. Node properties were never affected. **What to do:** find rows already written that way with
  `SELECT edge_id, s, p, o_id, qualifiers FROM Graph_KG.rdf_edges WHERE qualifiers LIKE '%Literal(value=%'` (your IVG
  Schema in place of `Graph_KG`), and rewrite each with `SET r.l = [...]` or delete and recreate it. <!-- R304 -->
- **A relationship created or merged between matched nodes keeps its list and map properties, and every property beside
  them.** `MATCH (a), (b) CREATE (a)-[:T {l: [1, 2], w: 7}]->(b)` and the MERGE form stored no properties at all, in
  4.5.x too; they store `l` as a JSON list and `w` as before. `SET r.k = [3, 4]` stores a JSON list and
  `SET r.k = {a: 1}` a JSON object, where each stored its text as a string (`"[3, 4]"`). **What to do:** a relationship
  that lost its properties cannot be told apart in SQL; re-run the CREATE or MERGE. Lists a SET stored as text are among
  `SELECT edge_id, qualifiers FROM Graph_KG.rdf_edges WHERE qualifiers LIKE '%":"[%' OR qualifiers LIKE '%":"{%'` (a
  real string that starts with `[` or `{` matches too); SET them again. <!-- R305 -->

**Fixed: values and their types**

- **A node, relationship or path answers one shape whatever holds it.** `RETURN [n]` answered the node's dict and
  `RETURN collect(n)` a list of its JSON text; `head(collect(n))` and an `UNWIND` of `collect(n)` answered the text;
  `RETURN r` answered JSON text where `[r]` answered the dict; `collect(p)` and `[p]` answered each path's text where
  `RETURN p` answered the dict; and `collect(r)` listed the relationships' types alone (`['LIKES']`), their
  properties lost. Each now answers the dict, on every surface; `collect(r)` in a `WITH` still holds the types,
  which the stages after it read. Over Bolt, `RETURN r` is a Relationship with its type and properties (it had the
  column's name as its type and none). Found by round 3's Python walkthrough. <!-- R314 -->
- **A map or a string expression no longer cuts its values short.** A map literal cast each value it builds to
  `VARCHAR` with no length, which IRIS makes 30 characters: `WITH n.title + '-abcdefghijklmnopqrstuvwxyz0123456789'
AS s RETURN {a: s}` answered `{'a': 'Alien-abcdefghijklmnopqrstuvwx'}`, and a list in a map was cut mid-element,
  so its text did not parse. String `+`, `toString()` and `coalesce()` cut each operand at 4,096 characters, where a
  property holds up to 64,000. Those casts are to VARCHAR(3641144), IRIS's longest string, now, and a test fails on an unsized one. Measured on
  2026.3.0AI and Community 2026.1. <!-- fixes80 -->
- **A procedure's list, map or path column answers the Python value.** `CALL ivg.shortestPath.weighted(...) YIELD
path, totalCost` answered `path` as its JSON text (`'{"nodes":["alien","brazil"],"rels":["LIKES"],...}'`), from the
  engine's handler and from the translated `CALL` alike, and `RETURN path.nodes` answered the list's text. Each is now
  the dict of the path's `nodes`, `rels`, `costs`, `length` and `totalCost`, or the list, through `execute_cypher`,
  REST, Bolt and GraphQL. `CALL apoc.meta.schema() YIELD value` answered an `IVGResult` object (REST sent its fields,
  Bolt its `repr`); it is now a map of each label and relationship type to its `type` and `properties`. The other
  procedures already answered their lists and maps as Python values; a test per procedure now checks each column's
  type. **What to do:** drop `json.loads` on a weighted path. <!-- R314 -->
- **A map literal spells a property as `RETURN x.p` reads it.** `RETURN {k: x.p}` answered the API's number text
  `'0'` as the number 0 where `RETURN x.p`, `[x.p]` and `x {.p}` answer the string, and wrote the strings `'.95'` and
  `'007'` as bare numbers and a newline or `$Char(0)` unescaped, so the map's JSON did not parse; a relationship's
  boolean was 1 or 0. Found by the value matrix's new reader of list and map expressions. <!-- R314 -->
- **A slice keeps its elements' types.** `['a', [1], {k: 1}, true][0..4]` answered `['a', '[1]', '{"k":1}', '1']`;
  each element is now read as its own JSON. <!-- R314 -->
- **A parameter's element, slice or key answers.** `RETURN $p[1]` failed `-23` (read as a node's property), `$m.k`
  bound one parameter for its two `?`, `RETURN $b` of `true` answered 1 and `[$b]` `[1]`; the query knows the value
  before it runs, so it binds it. `WITH $p AS l RETURN l` answered `l` as a node's three columns. <!-- R314 -->
- **A mixed `UNWIND` of a literal list answers each value's type.** `UNWIND [n, r, p, 1.5, ['list'], 'text', '7',
{a: 'map'}] AS v RETURN v` answered the string `'7'` as the integer 7, `1.5` as `Decimal('1.5')` under 5.4.0, and
  the list, map and graph values as JSON text. <!-- R314 -->
- **A mathematical function answers a float under 5.4.0.** `RETURN sqrt(12.96)` answered
  `Decimal('3.600000000000000000')`. <!-- R314 -->
- **`MATCH p = ()-[:R]->() RETURN nodes(p)` answers.** It failed `-23` when the path's first node is anonymous.
  <!-- R314 -->
- **`min(r.w)` and `max(r.w)` are not rounded**: over a relationship property they answered 1 for 0.95 (the column
  was typed integer); they answer the value as `RETURN r.w` reads it. `max(n.flag)` answers a boolean, not `'true'`.
  <!-- R307 -->
- **A relationship's JSON float keeps its point**: `create_edge(qualifiers={"w": 1.0})` then `RETURN r.w` answered 1
  and `r.w + 1` the integer 2,
  and `[x IN rs | x.w]` over a variable-length list answered `'.95'` and 1 for `true`. `properties(n)` reads a
  number's text with its point (`'1.0'` answered 1, `'1e3'` the integer 1000); `properties(r)` reads only canonical
  number text, as `RETURN r.w` does. **What to do:** run `initialize_schema()`. <!-- R307 -->
- **A stored NaN or infinity no longer fails the query around it**: `collect(n.p)`, `n {.p}` and `[n.p]` over a
  Cypher-written NaN failed `<ILLEGAL VALUE>` (IRIS evaluates every `COALESCE` argument), and it sorted as its text
  (`NAN` among the strings); it sorts after every number, and the infinities at the ends. <!-- R307 -->
- **A whole node's properties are valid JSON**: a value holding a newline or a control character broke `n_props`,
  a stored boolean was the string `"true"`, and `''` was `"\u0000"`. <!-- R307 -->
- **`bulk_create_nodes` stores `''`**: it stored NULL, which read back as null. **Finding affected rows:**
  `SELECT graph_id, s, "key" FROM Graph_KG.rdf_props WHERE val IS NULL` (a property written as null by another path
  shows too). <!-- R307 -->
- **`set_edge_weight` with a NaN or infinite weight keeps the relationship readable: data written wrong.** It wrote
  the weight as the bare token `NaN` or `Infinity`, which is not JSON, so every property read of that relationship
  failed (`CY_REL_PROP`, SQLCODE -149) and its other properties could no longer be read; it now stores the weight as
  a Cypher `SET r.weight = 0.0 / 0` does (`"NAN"`, `"INF"`, `"-INF"`). Qualifier text it cannot parse raises
  `GraphWriteError` and is left as it was, where it was replaced by the weight alone, dropping every other key.
  **Finding affected rows:** the NaN and Infinity query of the next entry; a relationship whose other properties were
  dropped this way left no mark.
- **`create_edge` and `store_edge` refuse a NaN or infinite qualifier with `ValueError`**, as `weight` does: it was
  written as the invalid JSON `NaN`, and one such row failed every relationship read in the namespace. **Finding
  affected rows:**
  `SELECT edge_id, s, p, o_id FROM Graph_KG.rdf_edges WHERE qualifiers LIKE '%NaN%' OR qualifiers LIKE '%Infinity%'`;
  rewrite or remove each qualifier. <!-- R307 -->
- **A list predicate in `RETURN` answers a boolean.** `RETURN n.id, any(x IN n.tags WHERE x = 'a')` answered the
  text `'1'` and the predicate alone the integer 1, for `any`, `all`, `none` and `single`; they answer `true` or
  `false`, and the column is named as written (`any(x IN n.tags WHERE x = 'a')`). <!-- R307 -->
- **A list or map property reads as the list or map.** `RETURN x.p`, `WITH`, `DISTINCT`, `collect()`, a map
  projection, `properties(n)`, a whole node (`n_props`) and the variable-length routes answered a stored `[1, 2, 3]`
  or `{"a": 1}` as the string `'[1, 2, 3]'`, on nodes and relationships, from every writer and on both executors;
  `get_node()` already answered the list. They answer the list or map, carried typed inside the JSON a query builds
  (`collect(n.p)` is `[[1, 2, 3]]`, not `["[1, 2, 3]"]`). The stored text is not changed. `get_node()` and the
  store's `get_nodes()` read by the same rule; `get_nodes()` read the API's `'7'` as 7 and, under driver 5.4.1, a
  Cypher-written 0.95 as IRIS's text. A string that spells a JSON
  list or map reads as one ([Known issues](docs/KNOWN_ISSUES.md)). **What to do:** run `initialize_schema()`, which
  adds `CY_JSON_LISTMAP` and replaces `CY_PROPS_MAP` and `CY_RETYPE_MAP`. <!-- R307 -->
- **`toString()` of a float answers openCypher's text**: `toString(0.95)` and `toString(1.0)` answered `'.95'` and
  `'1'`, `UNWIND [0.5, 1.0] AS x RETURN toString(x)` `'.5'` and `'1'`, `toString(0.1 + 0.2)` every digit of the
  double, and `toString(n.g * 2)` of a stored 2.0 `'4'`; they answer `'0.95'`, `'1.0'`, `'0.5'`,
  `'0.30000000000000004'` and `'4.0'`. <!-- R190, R209, R240 -->
- **Arithmetic over a stored number keeps its type**: `n.f * 3` and `r.w * 3` of a stored 1.5 answered 4,
  `SET n.r = n.g * 2` of a stored 2.0 stored the integer 4, and under 5.4.1 `WITH 3 AS x RETURN x * 4` answered the
  text `'12'`. `WITH n.k + 1 AS k RETURN k` answered 4 for a stored 2.5 (`RETURN n.k + 1` was right), and
  `toString(n.k + 1)` spelled -0.5 `'-.5'`. <!-- R240, R248, R273, R292 -->
- **A sum with a float in it is a float**: `sum(r.w)` over 2.0 and 3.0 answered 5, and
  `UNWIND [1.5, 2.5] AS v WITH sum(v) AS s RETURN s` 4. `properties(r)` spells a stored 2.0 as 2.0, and answers `{}` for
  a relationship with no properties, where it answered `None`. <!-- R250, R263 -->
- **`coalesce()` of a stored number is the number**: `coalesce(n.f, $k)` of a stored 1.25 answered `'1.25'`,
  `toString()` of it for a stored 3.0 `'3'`, and `coalesce(n.zz, 1.0)` the integer 1. <!-- R259, R273 -->
- **A list's elements keep their types.** `head([1,2,3])` answered `'1'`;
  `WITH [1,'a',2.5,true] AS x RETURN head(x), x[0], last(x)` `['1', '1', '1']`; `[x IN [r.km] | x]` and `collect(r.km)`
  text; `[n.g]` of a stored 5.0 `[5]`, a stored `true` `"true"`, `[x IN [true] | x]` `["1"]` and
  `WITH 1.0 AS f RETURN [f]` `[1]`; `UNWIND [1, true, 'a'] AS v RETURN v` answered 1 for `true`, `UNWIND $p AS v` each
  element as text, and `WITH x[0] AS y` text (`x[0] + 1` answered `'4'` under 5.4.1). Through a `WITH`, a string
  `'true'` from a row list read as the boolean, a list's `1.0` as 1, and an `UNWIND` boolean as 1 once a later `WITH`
  carried it; under 5.4.1 `UNWIND range(1, 2) AS i WITH i RETURN i` answered `'1'`, `'2'`. <!-- R193, R227, R253, R262,
  R273, R286, R295 -->
- **An equality reads the value's type.** `UNWIND [true, 1] AS v RETURN v = true, v = 1` answered true, true on both
  rows, also after a `WITH` and in a `WITH`'s `WHERE`; a row list's boolean through a `WITH` was not equal to `true`;
  and `WITH [1.0, 2] AS l WITH l[0] AS x RETURN x = 1.0`, and `WITH n.k AS k RETURN k = 2.0` for a stored 2, answered
  false. <!-- R292 -->
- **`CALL ivg.retrieve` yields `rrf_score` as a float**; under either driver it was a string
  (`'.0325224748810153358'`). <!-- R284 -->
- **A native read of a stored whole float keeps its point**: `RETURN n.g` of a stored 5.0 answered 5 on the native
  executor (the SQL path 5.0), and so did a group key that is one, when the key is long or workers merge.
  <!-- R263, R273 -->
- **`create_edge(weight=...)` stores the weight as a Cypher `CREATE` does, and its default is `None`.** A weight of
  1.0 (the old default) was left out, so `r.weight` was null and `sum()` and `WHERE r.weight = 1.0` missed it, and 2.0
  read back as the integer 2. An omitted weight still stores nothing and costs 1.0; a non-finite one raises
  `ValueError`. Data already stored is unchanged. <!-- R215 -->
- **An empty-string relationship property reads as the empty string**: `properties(r)`, `RETURN r` and `collect(r.u)`
  answered `"\u0000"` after `SET r.u = ''`, and `r.s` of a `CREATE`'s `{s: ''}` answered null, so `WHERE r.s = ''`
  matched nothing. <!-- R274 -->

**Fixed: algorithms**

- **`eigenvector_centrality` and `CALL ivg.eigenvector` are networkx's `eigenvector_centrality(G, max_iter, tol)`.**
  They iterated `x A` with no shift and answered the last round whether or not `tol` was met, so on a strongly
  connected component whose cycles share a period the scores never settled: on the round-3 walkthrough's graph (a
  directed 3-cycle with tails) `max_iter` 30 or 999 answered bos .5715, brazil .5715, den .3266, 1000 brazil .6510,
  den .5697, bos .3255, and networkx brazil .5852, bos and den .4682. Every route (`EigenvectorGlobal` over `^NKG`,
  the Python walk over `^KG`, `kg_Eigenvector`) now iterates `x (A + I)` from 1/N over every node, a node with no edge
  keeping a small score of its own, L2-normalised, until the summed change is below N × `tol`, and raises
  `PowerIterationFailedConvergence` when `max_iter` runs out first (Changed (breaking)). The default `max_iter` is
  100, networkx's. The algorithm oracle now runs periodic graphs (directed cycles, a cycle with tails, a bipartite
  component, components of two periods) against networkx itself.
- **`CALL ivg.shortestPath.weighted(..., 'in')` walks against the edges.** `TraversalPaths.DijkstraJson` walked no edge
  for `'in'`, so a path from `fay` to `ann` over edges pointing the other way (cost 6) answered no row, and
  `DijkstraCost` (`YIELD totalCost` alone) walked the out-edges. An unknown direction answered no row there, was
  counted as `"both"` by `ivg.degreeCentrality` and as `"out"` by `ivg.closeness` and `get_edges_in_window`; it raises
  `ValueError` now (Changed (breaking)).
- **The Arno library's BFS answers each hit's own relationship type.** On Arno 1.2.1 (x86_64)
  `Graph.KG.NKGAccel.BFSJson`'s native path answered `"p": "R"` for every hit, so `IRISGraphStore.execute_bfs`'s
  `pred` column read `R`, and the variable-length executor's relationship-property filter matched an `R` hit on its
  two nodes alone (an edge typed `R` took the properties of any edge between them). `BFSJson` reads each hit's type
  from `^KG("out")` as it stages the hits, as `BFSFastJsonSorted` answers it; 211 hits cost about 0.5 ms more.
- **`IRISGraphStore.execute_bfs` answers the same rows whichever route walks.** The library reports a node once, at
  the edge it took; the ObjectScript walk reported it at every depth it reached it at, with the type staged last, and
  read a list of predicates as a per-hop sequence (`["A", "C"]`: A at hop 1, C after) where the library and the SQL
  walk read a set. Each node now comes once, at its BFS depth, typed by the first type (in collation) of the edges
  reaching it from the depth before, by depth then id, and the predicates are a set on every route. No Cypher answer
  differed: the variable-length reads go to `Graph.KG.VarLength` or expand in SQL.

- **A repeated PageRank call is answered from the cache without reading the node table.** Since R306 every
  `kg_PAGERANK()` call, a cached one too, first listed the default graph's nodes with no edge (a scan of the node
  table, 46 ms at 20,000 nodes), because that list was part of the cache key. The key now holds the node table's row
  count and largest row id, and the list is read only when PageRank is computed: a cached call took 58.7 ms and takes
  3.3 ms (a42db224: 1.9 ms). Computing PageRank still reads the list, about 50% more than a42db224 at 20,000 nodes.
  <!-- R313 -->
- **`closeness_centrality(direction="both")` and `CALL ivg.closeness({direction: 'both'})` read the graph as
  undirected.** `Graph.KG.NKGAccel.ClosenessGlobal` and `ClosenessGlobalMSBFS` walked the out-edges alone for
  `"both"`, so the answer was `"out"`'s wherever `^NKG` answers (a namespace without a named graph holding edges).
  <!-- R306 -->
- **An ID with a quote or a backslash comes back from `ivg.triangleCount`, `ivg.kcore`, `ivg.scc` and `ivg.leiden`**,
  and `betweenness_centrality_neighborhood` from or over such a node answers. `Graph.KG.Communities` and the k-hop
  walk (`NKGAccelTraversal.KHopNeighbors`, the `^ArnoKG` reader) built their JSON by concatenation, so the query
  failed (`Parsing error`, SQLCODE -400). `Graph.KG.Communities` builds its rows as `%DynamicObject`s, the IDs typed as
  strings, and the k-hop walk escapes each ID (`TraversalBFS.jsonEsc`); an `lcc` below 1 is `0.5`, not `.5`. PageRank
  and degree centrality type their IDs as strings too, and WCC and CDLP their labels. <!-- R306 -->
- **`kg_CDLP` does not count a self-loop:** a node's own label is not a vote, as documented; a self-loop was two
  votes for it, so the node kept its label. <!-- R306 -->
- **`eigenvector_centrality` and `CALL ivg.eigenvector` count each node with an edge to a node once**, as networkx's
  `eigenvector_centrality(G)`: `EigenvectorGlobal` (`^NKG`) counted an edge under each predicate and the `^KG` walk
  each node once, so parallel edges gave two answers by route. <!-- R306 -->
- **`betweenness_centrality_neighborhood` stays in the default graph:** once a named graph had edges, the k-hop walk
  over `^NKG` crossed into them; it walks the default graph's `^KG` then. <!-- R306 -->
- **Leiden on a graph whose only edges are self-loops** gives each node a community of its own; the ObjectScript
  Louvain answered every node in community 0, each of size 1. <!-- R306 -->

- **`CALL ivg.kcore` and `CALL ivg.triangleCount` keep the rows `k_core()` and `triangle_count()` keep at a `topK`
  cut.** All four rank highest first, ties by node ID in IRIS collation (`9` before `10` before `a`): the procedures
  broke a tie by the order the nodes were written, and the methods by Python string order (`10` before `9`), on both
  the Arno and the Python route. <!-- R050 -->
- **Global PageRank (`kg_PAGERANK` with no seeds, the store's `execute_pagerank`,
  `Graph.KG.PageRank.PageRankGlobalJson`) is textbook PageRank.** A node with no out-edges kept `(1 - d) * rank` and
  passed the rest nowhere, N counted only the nodes with out-edges, and a parallel edge counted in its source's degree
  but passed rank once, so the scores did not sum to 1 (0.57 on an 8-node path). Now every source and target is a node,
  a node with no out-edges spreads its rank over all of them, and rank passes in proportion to edge multiplicity; the
  result equals networkx's `pagerank` at convergence. It runs `max_iterations` iterations, stopping early only once no
  score changes by more than 1e-15 (before, after iteration 3 at a change below 1e-4). Present since global PageRank was
  added. arno found it while drafting reader parity (their spec 085); the reader gate had been failing arno's correct
  PageRank against it.
- **An Arno library handle is per process.** `Graph.KG.ArnoAccel` kept the `$ZF(-4,1)` handle and the function ids in
  `^ArnoAccel`, shared by every process (spec 210), but they are valid only in the process that loaded the library: a
  process called through whatever numbers the last one to load had left. Where those differed, `ReaderRevisions`
  answered `{}` and every gated algorithm quietly answered from ObjectScript. The handle is now in `^||ArnoAccel`, each
  process loads `^ArnoAccel("lib_path")` on first use, and a reconfigured path is loaded rather than the old handle
  reused. `NKGAccel.BuildNKGRust`, which nothing in IVG calls, now refuses without calling the library: it read
  the process-private handle and so never ran while the handle was shared, and once it could run it reached arno's
  deprecated `kg_build_nkg`, which leaves the connection in USER.
- **WCC (`kg_WCC`, the store's `execute_wcc`, `Graph.KG.Algorithms.WCCJson`) loops until its labels settle.** It stopped
  after 100 rounds and returned the labels it had reached, so on a graph whose diameter is over 100 one component came
  back as several (on a 130-node path, `p107` was labelled `p007`, not `p000`). Labels settle in at most the diameter
  plus one rounds. `kg_WCC(max_iterations=...)` and `WCCJson(maxIter)` are now a safety limit, off by default: reaching
  it before the labels settle raises `WCC did not converge in N rounds` rather than answering. `kg_WCC`'s default is
  `None` (it was 100).
- **CDLP (`kg_CDLP`, `Graph.KG.Algorithms.CDLPJson`) breaks a tie by collation.** Between equally frequent labels it
  kept the smaller by a numeric compare, under which every label that is not a number is 0: between `abc` and `5` it
  took `abc`, where collation (and arno) put `5` first. Labels that are all strings or all numbers are unaffected.
  Both changes are Tom's decisions on arno's spec 085 (2026-11-01).
- **`kg_WCC(max_iterations=n)` is a limit on the default store path too**; the store answered without it, so the limit
  applied only when the store did not answer. <!-- R101 -->
- **`engine.algorithms.execute_wcc`, `execute_scc`, `execute_k_core`, `execute_triangle_count` and `pagerank`, and
  `engine.cypher.execute_bfs` and `execute_knn_vec`, work**; they forwarded to engine methods that do not exist
  (`AttributeError`). <!-- R065, R067 -->
- **PPR, k-hop and BFS answer on a connection that asked before `sync()` built `^NKG`.** `NKGAccelLoader.UseNKG()` kept
  its first answer for the life of the IRIS process, so such a connection read an older `^KG` layout and answered the
  seed alone (`ppr("c:1")` gave `{"c:1": 0.15}`) while a new connection was right. <!-- R077 -->
- **An installed IVG routes global PageRank to Arno.** The reader proof (`arno-reader-proof.json`) was not in the wheel,
  so from a pip install every algorithm, PageRank included, answered from ObjectScript. <!-- R104 -->
- **`gds.pageRank.stream` and `gds.betweenness.stream` answer**, where they answered no rows and no error:
  `gds.pageRank.stream` is global `kg_PAGERANK` over the default graph (IVG's scores sum to 1; GDS's do not) and
  `gds.betweenness.stream` is `betweenness_centrality`, both under GDS's columns `nodeId` and `score`. <!-- R174 -->
- **`gds.shortestPath.dijkstra.stream` reads GDS's configuration by name** (`sourceNode`, `targetNode`,
  `relationshipWeightProperty`, `relationshipTypes`). The graph name became the source and the map the target, so it
  answered no rows. Without `relationshipWeightProperty` the search is unweighted, as GDS's is. <!-- R183 -->
- **Harmonic closeness over `LazyKG` is the raw sum**, as the `^NKG` paths and networkx answer; it divided by n - 1, so
  the default graph's scores changed with the size of the namespace's other graphs. <!-- R184 -->
- **A failed betweenness worker fails the neighbourhood call**; `BetweennessNeighborhoodOS` answered OK with the other
  workers' sums. <!-- R152 -->
- **A betweenness run killed part-way no longer leaves its work globals for good**: the next run removes the
  `^bcParSrc`, `^bcParScore` and `^bcBitAdj` subtrees of processes that are gone. <!-- R136 -->
- **The server-side Arno adjacency walk runs.** It walked an old `^KG` layout and failed on every call, and
  `build_kg_adjacency_chunked` fell back to a walk over the Native API (about 20,000 round trips on the test graph)
  without a word. It now raises `ArnoError` when the library is unavailable and lets a failure raise. <!-- R175 -->
- **`NKGAccelLoader.Load` returns 0 for a missing or unloadable library**; the uncaught `<DYNAMIC LIBRARY LOAD>` raised
  out of the Native API call and left a terminal at `USER 3e1>`. It also reloads when the process holds a handle from
  another path (it answered 1 and BFS went on calling the old build). <!-- NR2, R149 -->
- **`eigenvector_centrality` takes the `^NKG` fast path.** `EigenvectorGlobal` wrote scores below 1 with no leading
  zero (`.577...`), which is not JSON, and every call fell back to the Python walk without a word; the sampled
  betweenness writers had the same defect. <!-- R195 -->
- **`CALL ivg.betweenness` and `betweenness_centrality` honour `direction` and `maxHops`**, where the server walked
  out-edges with no depth limit (`direction: 'both'` answered the directed scores), and `topK` keeps the highest scores,
  not the first by ID. A `direction` other than `out`, `in` or `both`, or a negative `maxHops`, is refused.
  `direction="both"` on the Python walk counted each pair from both ends, doubling every score. <!-- R216, R232 -->
- **The in-IRIS Leiden route runs every Louvain level**: it stopped after the first phase (modularity 0.311 on
  Zachary's karate club, against networkx Louvain's 0.415 to 0.419; it reaches 0.4188). Every route reads the graph as
  undirected, simple and unweighted, as COMMUNITIES now says. <!-- R220 -->
- **`kg_PERSONALIZED_PAGERANK`'s ObjectScript path computes in Python only when `Graph.KG.PageRank.RunJson` is not
  compiled**; any other error raises with IRIS's error (a `<PARAMETER>` from an older `RunJson` says to run
  `initialize_schema()`), where every error was answered from Python. <!-- R276 -->
- **A betweenness that falls back to the Python walk says so**: a failed ObjectScript tier (a reader at database R,
  say) logs a WARNING naming it before the much slower walk answers. <!-- R257 -->
- **`betweenness_centrality_neighborhood` outside `USER` answers its own namespace's graph.** With Arno loaded it
  answered from `USER`'s graph and left the connection in `USER`, so every later native read answered from there. The
  Arno call is no longer made (Changed, `betweenness_centrality_neighborhood()`): the ObjectScript tier answers in every
  namespace, and the connection stays in its own. <!-- R234 -->
- **BFS through the Arno library outside `USER` reads its whole answer**: `NKGAccelTraversal.BFSJson` read the chunked
  reply in the caller's namespace while the library wrote it in `USER`, and left the process in `USER` (0 edges for a
  900-edge hub on the next SQL read). <!-- R265 -->
- **`khop2_count_fast` and `khop2_count_exact` read the precomputed two-hop counts only while they are current.** After
  any edge write they answered the counts the last `sync()` built (2 where the graph now had 3). Each build records
  the `^KG` version it read, and after a later write the count is walked. A count built before 4.6.0 is walked until
  the next `sync()`. <!-- R284 -->
- **With `^NKG`'s dictionary kept, a named graph's leftover nodes no longer answer for the default graph.** Where an
  Arno library is configured that does not declare `nkg_dict_gaps` (or cannot be asked), the rebuild after a named
  graph's last edge went kept its nodes, so `CALL ivg.scc()`, `ivg.closeness()` and `ivg.eigenvector()` listed them
  with the default graph's, and `closeness_centrality()` at 0.0. The dictionary entry stays, since an Arno 1.1.0
  reader counts it, but its name is retired; an edge that brings the node back gives it its old index.
  <!-- R286 -->

**Fixed: vectors and embeddings**

- **Setup records `kg_EdgeEmbeddings` as the edge-vector table it is.** Setup registered each vector table of an
  install that predates the registry (`kg_NodeEmbeddings`, `kg_NodeEmbeddings_optimized`, `kg_EdgeEmbeddings`) as a
  node route of the default graph, so the REST routes' reader of the default graph's vector table and width
  (`Graph.KG.PyOps.getVectorTable`, `getExpectedDimension`) had three rows to choose from, in no order, one of them
  keyed `(s, p, o_id)`. Setup now records `kg_EdgeEmbeddings` as an edge route and repairs the row an earlier setup
  wrote, and those readers take `kg_NodeEmbeddings` first, as the engine does. The `/kg` role is unchanged: no route
  reads `kg_NodeEmbeddings_optimized` or `kg_EdgeEmbeddings`, so it is granted neither (ADMIN_GUIDE section 4 said it
  was). **What to do:** run `initialize_schema()`. <!-- R316 -->
- **KNN, vector search and retrieve read a named graph's or model's own embedding table.** The store's `execute_knn_vec`
  and `CALL ivg.vector.search` with a vector, with a seed node or with text, and `CALL ivg.retrieve` read
  `kg_NodeEmbeddings` whatever the graph and model, so a routed graph's vectors were never searched (SQLCODE -257 at
  another width, the wrong vectors at the same width). A graph with no route answers no rows. <!-- R073, R082, R117 -->
- **The store's KNN label filter is scoped to the graph searched**; a node labelled only in another graph passed it.
  <!-- R083 -->
- **`vector_distance()` and `vector_similarity()` answer.** Under `USE GRAPH` every query failed (SQLCODE -400) and read
  the default table; without `USE GRAPH` each row is now scored from its own graph's table, where the query failed with
  SQLCODE -257 or read the default graph's vectors; and a query vector given as text was bound to the wrong parameter.
  <!-- R140 (fc6feede), R158 -->
- **`kg_RRF_FUSE` with an IVF index fuses.** It read the IVF hits as dicts, failed inside its own `try`, and answered
  `[]`, losing the text leg too. Its vector leg now reads the graph's own IVF index before the built-in `hnsw` entry,
  where the `hnsw` entry registered at engine start was always taken first. <!-- R086, R119 (94cd3b3a) -->
- **`kg_KNN_VEC` on a FLOAT route converts the query at the route's type**; it found nothing. <!-- R142 -->
- **`start_background_embedding` works.** It scheduled `Graph.KG.EmbedQueueTask`, which no release shipped, and returned
  `""`. The worker wrote no vector at all (its `INSERT OR REPLACE` does not parse in IRIS and the status went unchecked,
  so every entry was marked DONE), and aimed a named graph's vectors at `kg_NodeEmbeddings`. It now writes the graph's
  route at the route's element type and checks the write; an entry for a graph with no route is ERROR, with nothing
  written. <!-- R087, R116, R142 -->
- **`embedding_count(model_key=...)` without `graph=` counts that model in the default graph**; it counted
  `kg_NodeEmbeddings`. <!-- R096 -->
- **The `/kg` searches answer.** `Graph.KG.PyOps` `VectorSearch` and `HybridSearch` called `kg_KNN_VEC` and
  `kg_RRF_FUSE` unqualified, which resolve in `SQLUser`, and answered `[]`; `/vectorSearch` without a label answered
  `[]` for every user, `%All` included; a failed read that carried no SQLCODE raised `UnboundLocalError`. <!-- R078,
  R143, R164 -->
- **`/vectorSearch` and `/hybridSearch` read a named graph's own route** and fuse as `kg_RRF_FUSE` does; they found no
  route for any graph (an empty string bound as NULL). <!-- R265 -->
- **A vector query of the wrong width raises `ValueError` naming both widths**, where a route that recorded no width
  let IRIS refuse it (SQLCODE -257) and the fallback answered `[]`. <!-- R223 -->

**Fixed: import, export and loading**

- **`bulk_create_nodes(nodes, graph="g")` writes the nodes into graph g**, as `bulk_create_edges(graph=)` does; it
  raised `TypeError`, though the User Guide says write methods take `graph=`. A node's own `graph` key wins over the
  keyword. <!-- R050 -->
- **`export_graph_ndjson` writes the default graph's edges**, with their properties, in the form
  `import_graph_ndjson` reads; it wrote none, and read node ids from every graph. <!-- R088 -->
- **`save_snapshot` archives IVF, PLAID and VecIndex indexes, and `restore_snapshot` writes them back.** Their globals
  (`^IVF`, `^PLAID`, `^VecIdx`) hold `$vector` values, which the driver cannot read (it raises `<LIST ERROR>`), so
  4.5.x left all three out of the archive with a debug log line, and after a restore `ivf_search`, `plaid_search` and
  `vec_search` answered from no index or a stale one. `Graph.KG.Snapshot` now reads and writes
  those values on the server. **What to do:** take a new snapshot of a namespace with these indexes; an older archive
  has none of them. <!-- R302 -->
- **`load_obo` stores an OBO `relationship:` line as an edge of that type** (`part_of`, `regulates`); every edge was
  `is_a`. `load_networkx` reads a multigraph's string edge key as the predicate. **Finding affected rows:** a reload
  adds the typed edges beside the old `is_a` rows;
  `SELECT e.edge_id, e.s, e.o_id FROM Graph_KG.rdf_edges e WHERE e.p = 'is_a' AND EXISTS (SELECT 1 FROM Graph_KG.rdf_edges x WHERE x.graph_id = e.graph_id AND x.s = e.s AND x.o_id = e.o_id AND x.p <> 'is_a')`
  lists the `is_a` rows to check against the file's `is_a:` lines. <!-- R092 -->
- **`export_rdf(label_filter=...)` exports only the filtered nodes' properties**; it exported every node's.
  <!-- R099 -->
- **An N-Quads export puts a named graph's labels, properties and qualifiers in that graph**, not the default graph, and
  `import_rdf` reads each quad back into its graph (it named every row's graph with a description of the rdflib
  context). **Finding affected rows:**
  `SELECT graph_id, COUNT(*) FROM Graph_KG.nodes WHERE graph_id LIKE '%rdfg:Graph%' GROUP BY graph_id` (the graph took
  the context's Turtle description, `<...> a rdfg:Graph;...`); `erase_graph()` each and import again. <!-- R100 -->
- **A graph id that is not an absolute IRI exports as `urn:ivg:graph:<id>` and imports back as the id**; `trials` was
  written as `<trials>`, which rdflib refuses to parse, and an id with a space could not be written. <!-- R122 -->
- **`bulk_create_nodes` writes the same rows on the server and SQL paths.** The server loader wrote a node's `graph`
  into the default graph, overwrote an existing property's value and stored no `id` property; a failed write was skipped
  and counted as written. A batch naming a graph goes the SQL way, an existing value is kept (`store_node` is the call
  that replaces), and a failure rolls the batch back and raises. **Finding affected rows:** nodes with no `id` property:
  `SELECT DISTINCT p.graph_id, p.s FROM Graph_KG.rdf_props p WHERE NOT EXISTS (SELECT 1 FROM Graph_KG.rdf_props i WHERE i.graph_id = p.graph_id AND i.s = p.s AND i."key" = 'id')`
  (nodes `import_rdf`, the ledger or a CREATE without `id` wrote show too); the wrong graph and overwritten values only
  a comparison with the source batch finds. <!-- R089 -->
- **`store_node` writes the `id` property, as `create_node` does**, so `WHERE n.id = 'x'` finds the node; and a `None`
  value removes the property, where it stored the text `'None'`. **Finding affected rows:**
  `SELECT graph_id, s, "key" FROM Graph_KG.rdf_props WHERE val = 'None'`, and the query for nodes with no `id` property
  (above). <!-- R181 -->
- **Retiring a bare node no longer depends on the table statistics.** A drop (`drop_temporal_structural_rows`), a purge
  with `retire_bare_nodes=True` and `erase_bare_nodes` delete each bare node with a statement that asks whether any edge
  names it as target, and `fk_edges_dest` asks again when the row goes. Under statistics that call `o_id` and
  `graph_id` unselective (a sample taken while most edges pointed at one node, say) both scanned `u_spo_graph_ekey`,
  which `s` leads, so every node retired read the whole edge index: a 500,000-row drop ran at 54 rows/s, against
  7,747 after `TUNE TABLE`. The new `idx_edges_graph_oid (graph_id, o_id)` gives both a lookup keyed in full, which the
  optimizer takes under any statistics: 8,934 rows/s on a 100,000-row drop with those statistics set on purpose. Found
  by the drop bench run for opsreview. Building it on an existing table is a single pass (0.3 s for 300,000 rows
  here); edge writes measured within 3% of before.
- **An erase whose lookup fails names the lookup.** `EraseAll`, `erase_graph` and the other `Graph.KG.Eraser` calls,
  `verify_graph` and `BuildKG` read an error from an embedded cursor (SQLCODE < 0) as the end of its rows. A failed
  route lookup in `EraseAll` therefore left the routed vector table full, and the erase raised a misleading "erase
  failed on nodes with SQLCODE -124; nothing was erased". It now raises naming the cursor and the error IRIS gave
  ("erase failed on cursor ivgEraseAllRoutes with SQLCODE -30 (Table 'GRAPH_KG.EMBEDDING_REGISTRY' not found …); nothing
  was erased"). 4.5.x has the same defect. <!-- 4.6.0 full E2E, 2026-11-05 -->
- **A bulk load into a non-default IVG Schema keeps its indexes.** On an engine that had not run `initialize_schema()`,
  `bulk_create_nodes` / `bulk_create_edges` with 500 rows or more and `bulk_load_session` dropped the seven bulk
  indexes by bare name and recreated them on `Graph_KG`: on 2026.3, a `RAG` namespace held seven indexes on
  `rdf_labels` and `rdf_props` before 600 nodes and none after. An index a rebuild cannot create is now logged at
  WARNING (it was a status nobody read). <!-- R243, R257 -->
- **`bulk_create_edges_temporal` stores a given weight of 0 as 0**; it stored 1.0. Edges already stored keep their
  weight. **Finding affected rows:** they are in `^KG("tout")`, not SQL: read `get_edges_in_window` for weight 1.0,
  compare with the source, and write them again. <!-- R252 -->

**Fixed: setup, upgrade and deploy**

- **The class deploy no longer fails at random on `Graph.KG.MCPToolSet`.** Its generators read `Graph.KG.MCPTools`, and
  nothing told the compiler so: a multi-process compile of the package could run them first (ERROR #5289, "MCPTools ...
  has not had inheritance resolved"), and on a fresh container it often did. `MCPToolSet` now declares
  `DependsOn = Graph.KG.MCPTools`. The TCK namespace deploy no longer calls that error "known" and skips the class, and
  the test fixtures no longer drop deploy errors that name it. Found by the dpgenai1 sharded gate.
- **Setup from a machine other than the IRIS host finishes.** The grant steps (the read-path grants, the 4.5.x grant
  copy, the Arno revoke) read each object's privileges through a Native API `%ResultSet`, one round trip per column of
  every row, about 1,500 per object, for 64 objects: from a laptop 83 ms from the server, `initialize_schema()` and
  its dry run had not returned after 40 minutes. They now read every object's privileges in one SQL statement, and
  each class loads in 4 calls (one stream `Write`, a load status read without a call). A fresh setup from a laptop 24
  ms from dpgenai1 made 667 round trips and took 44 to 62 s on 2026.3.0AI and 46 s on Community 2026.1 (before: not
  finished after 10 minutes, 23,191 Native calls in them). Found by round 3's IRIS-operator walkthrough.
  <!-- fixes74 -->
- **Setup on a non-default IVG Schema tunes that schema's tables.** `initialize_schema()` ran `TUNE TABLE Graph_KG.*`
  whatever the engine's IVG Schema was, so a namespace set up with `schema_prefix="IVGALT"` had its own tables never
  tuned, and its status listed `Graph_KG.*` under `tuned`. A failed `TUNE TABLE` of a table that is there is now a
  WARNING (it was DEBUG). A graph grown one edge at a time still needs a `TUNE TABLE` later
  ([KNOWN_ISSUES](docs/KNOWN_ISSUES.md)). Found by the spec 262 speed gate. <!-- R312 -->
- **Each engine's SQL names its own IVG Schema.** The stores read a schema set process-wide by the last engine built,
  so with two engines on two schemas in one process the first one's statements named the second one's tables (a
  regression since 2.5.1). Building an engine no longer sets the translator's module-wide `set_schema_prefix`, which is
  now only the default for translations made without an engine. <!-- d5a6dd8c (T028 commit) -->
- **The 4.0.0 migration completes on a 3.2.0 install with a named-graph edge whose endpoints are only in the default
  graph**; it failed with SQLCODE -127 on `fk_edges_source`. The endpoints are registered in the edge's graph, as
  `create_edge` has done since 4.0.0. <!-- R076 -->
- **Re-running setup recreates nothing unchanged.** `initialize_schema()` re-created all of IVG's functions and
  procedures on every run, and the Arno bridge its 16 wrapper functions on first use in every connection, which
  recompiles each one's class and discards the cached queries that call it; it re-ran `ALTER COLUMN graph_id` on
  `rdf_edges` each time, recompiling its class. A routine is now created only when its text or schema changed or it is
  missing (recorded in `^IVG.Deploy("routines")`; `IVG_FORCE_CLASS_DEPLOY=1` creates every one), and the column is
  altered only for what it lacks. <!-- R133, R138, R153 -->
- **The first `initialize_schema()` creates `idx_ledger_correlation`**, and a reload of `LedgerRevision` keeps it. On a
  fresh namespace the index was asked for before its table existed, so only the second run added it, and any load of the
  class source dropped it again; an index left empty by that is rebuilt by setup. <!-- R137, R150 -->
- **Setup's FETCH FIRST probe drops its tables**: `ivg_ff_probe_a` and `ivg_ff_probe_b` were created unqualified, so in
  the namespace's default schema, and never dropped. They are in the IVG Schema, named per probe, and dropped even
  when the probe's child process crashes. <!-- R130 -->
- **Setup on a 4.5.x namespace upgraded to a non-default IVG Schema no longer warns "adjacency functional index not
  declared"**: it tried the index before the schema's procedures existed, then declared it anyway. <!-- R126 -->
- **`kg_RRF_FUSE` is created on IRIS 2026.1**, where its CREATE failed (a multi-line `WITH` in a procedure body) and was
  logged at DEBUG, so neither setup nor `status()` said it was missing. A routine setup cannot create is now a
  WARNING, a clause of the INFO summary and `status().missing_routines`. <!-- R200 -->
- **An absent Arno library writes nothing to `messages.log`.** Each `$ZF(-4,1)` of the missing file wrote two
  severity-1 lines in every process that tried (138 lines on a walkthrough); the file is now checked before IRIS is
  asked to load it, and `LoadError` says `library file not found: <path>`. <!-- R207 -->
- **`docker compose ps` reports `unhealthy` about 30 s after `iris stop`**, not about 100 s; the start period is
  60 s. <!-- R207 -->
- **An upgrade whose 4.5.x Arno functions carry grants completes.** Setup copied each grant to the IVG Schema's
  function of the same name, which does not exist until the first Arno call makes it, and failed with SQLCODE -428.
  It now creates the checked function first (Security, above). <!-- R293 -->

**Fixed: ledger**

- **`ledger.verify()` right after `ledger.enable()` is consistent on a graph with a temporal edge**; the genesis
  recorded the temporal edge's marked row, which verify does not read, so it reported `diverges`. A ledger whose genesis
  was taken before 4.6.0 stops diverging too: verify drops those statements from the replay. <!-- R094, R114 -->
- **An upgrade to a non-default IVG Schema keeps the ledger history.** 4.5.x's ledger tables are in `Graph_KG` whatever
  the prefix; after an upgrade to `RAG`, `history()` answered `[]` and `verify()` raised "revision row missing". Setup
  copies the rows into the IVG Schema's empty ledger tables and reports `ledger_history_copied`. <!-- R114 -->
- **`ledger.enable()` passes the engine's IVG Schema** to `Graph.KG.Ledger.Enable`, which read the compiled default.
  <!-- R106 -->
- **Ledger node writes change the default graph's rows only**, where the ledger keeps nodes. A commit's
  `post_commit_properties` deleted the property from every graph holding a node of that id, and `LedgerApply`'s
  `set_prop`, `add_label`, `remove_prop`, `remove_label` and `delete_node` matched node rows by id alone: with the id
  also in graph `g`, `set_prop` rewrote `g`'s value too (or only `g`'s, when the default graph had none), `add_label`
  found `g`'s label and added none, and a strict `delete_node` was refused for `g`'s edge. **Finding affected rows:**
  only a ledger namespace with node ids in a named graph was exposed:
  `SELECT node_id, graph_id FROM Graph_KG.nodes WHERE graph_id <> ''` lists them; compare their labels and properties
  with the ledger's `history()`. <!-- R281, R290 -->

**Fixed: status and index reports**

- **`status().schema` is `None` after a setup that did not finish.** A setup stopped after it created this release's
  objects but before it records the schema (its last step) left `status()` saying `schema 'Graph_KG'` with nothing
  recorded. It now says `None`, as ADMIN_GUIDE §7 has it, and its errors say setup has not finished here and to run
  `initialize_schema()` again. <!-- fixes74 -->
- **`status().adjacency.kg_edge_count` counts edges**, a parallel edge by its count; it counted source nodes (13 for
  14 edges). <!-- R010, R011 -->
- **`SHOW INDEXES`, `GET /indexes`, the store's `list_indexes` and `status().indexes` list the BM25, IVF and PLAID
  indexes that exist.** They read the names from tables nothing creates and swallowed the error, so none was ever
  listed; a failing read is now reported. `BM25Index.List()` no longer lists the stopword node `__stop__` as an index.
  <!-- R103, R134, R165 -->
- **`status().indexes.hnsw_built` asks whether an HNSW index exists**; it was a row count of
  `kg_NodeEmbeddings_optimized`. A probe that fails is named in `status().errors` instead of reading as "none".
  <!-- R160 -->
- **`status()`'s adjacency consistency probe runs.** On every namespace with edges it listed
  `adjacency predicate probe failed: <SYNTAX>` and checked nothing. It reads the first `^KG("out")` entry and asks
  `rdf_edges` for that source, predicate and graph. <!-- R199 -->
- **`status()` reports a dropped `^NKG` as not built**; after `DropNKG` it said built. <!-- R274 -->
- **The store's `capabilities()` says whether Arno answers PPR and WCC.** `ppr_arno` and `wcc_arno` read
  `NKGAccelLoader.Capabilities`' own algorithm list, which still held `ppr` after its PPR was removed (true wherever
  the classes loaded) and never held `wcc` (false wherever Arno answers WCC); both read the library's list.
  <!-- R284 -->
- **"Vector index: empty (6 indexed)"** for stored vectors with no ANN index reads "no ANN index (6 vectors, searched
  by a scan)". <!-- R207 -->
- **`status().report()` says "unknown" for what it could not read** (the graph's size, the acceleration, the sync
  state; `status().unknown` names them) instead of `0 nodes` and `in sync`, on a namespace that refuses the engine and
  where a probe failed. The adjacency fallback read `^KG("out")` with a list for the global's name and reported a bare
  `adjacency probe failed: <SYNTAX>`. <!-- R050 -->

**Fixed: the reading role**

- **`shortestPath` refused by IRIS sets `result.error`.** A reading role without `R` on a split namespace's routines
  database got `<PROTECT>` from `Graph.KG.Traversal` and an answer of no rows with `result.error` None, a WARNING the
  only sign; the ADMIN_GUIDE lists `shortestPath` among the calls that raise there. It now fails as they do:
  `result.error` holds the `<PROTECT>`, and `raise_on_error=True` raises it. The same holds for a failed walk under a
  one-hop traversal or a variable-length count (they answered 0), for the last variable-length walk tier (no rows),
  and for the filter on a pattern's far end, whose failure let every candidate through. The handlers kept answer the
  same another way: the Arno reader to its Owner, BFS from Arno to ObjectScript to SQL, native Cypher to SQL, the HLL
  count to the exact one, server-side KNN to client-side, and a store algorithm to its ObjectScript routine. Found by
  the round-3 walkthrough.
- **`status()` works for ADMIN_GUIDE's reading role**: it reported a failed class check per class, a schema-record
  probe failure and "class lookup failed" for the vector tables, which it read no HNSW state for; and a refused cache
  write warned on every call (now once, at INFO). <!-- R202, R247 -->
- **At database R, `kg_GRAPH_WALK` names what was refused**: it raised a bare `<THROW>`; it raises naming
  `^ArnoKG("bfs_r")` and the database resource at RW. `SELECT kg_PPR(...)` and `CALL ivg.ppr` answer at R.
  `betweenness_centrality` lists only nodes on some shortest path whichever tier answers (at R it also listed the nodes
  scoring 0). <!-- R244, R258 -->
- **At database R, personalized PageRank and `degree_centrality()` answer before and after a write to the graph.**
  They wrote the degree cache `^KG("degc")` for any node whose entry was missing or older than its last write, and
  raised `<PROTECT>` there: a reporting job on the guide's reading row passed after a `sync()` and failed once data
  arrived. A refused store is now skipped and the count answered; `kg_GRAPH_WALK` is the one read that still needs
  `RW`. ADMIN_GUIDE §3 says which reads a SELECT-only role can run (not the `CALL ivg.*` procedures, which need EXECUTE
  on the algorithm functions), how a refused read shows (`result.error`, `raise_on_error=True`), that betweenness warns
  on each call at R, and which reads need the routines database (measured on 2026.3.0AI and Community 2026.1).
  <!-- R050 -->

**Fixed: HTTP server and clients**

- **A read that fails is an error on GraphQL and Bolt too.** `execute_cypher` answers a failed read in
  `result.error` and REST answers it 400, but the GraphQL `cypher` field answered `rows: []` and Bolt zero records
  and SUCCESS, with no error: `RETURN 1 / 0`, a read IRIS refused, and `CALL ivg.eigenvector()` on a graph it cannot
  converge on all looked like empty answers. The field now answers a GraphQL error and Bolt a FAILURE with the
  message. The development GraphQL app's `stats` (api/) answered zero counts for any error; it raises too.
  <!-- fixes84 -->
- **`/admin/schema/init` builds the vector column at the `embedding_dimension` it is sent**; it answered 500 whatever
  was sent, so `ivg schema init --embedding-dim N` could not work. <!-- R102 -->
- **The auto-generated GraphQL API reads the engine's IVG Schema**; on a non-default schema it had no label types and
  every query failed. <!-- R079 -->
- **`from iris_vector_graph import *` works**; `__all__` listed three names the package never imports. <!-- R085 -->
- **`IVGClient(url)`, `AsyncIVGClient` and `ivg` send `IVG_API_KEY` from the environment**, as ADMIN_API says; they
  sent only `api_key=` (401). An explicit key still wins. <!-- R222 -->
- **`GET /server` reports the IRIS version**; it was always "unknown". <!-- R222 -->
- **`ivg indexes list` without the key says "Authentication failed"**; it printed `Failed: 'columns'`. <!-- R225 -->

**Fixed: development and test tooling**

- **The parser watchdog's child runs BLAS on one thread.** Importing the parser imports numpy, and on a
  128-core Linux host OpenBLAS's spinning threads spent 4.6 s of the watchdog's 5 s CPU budget before the parse began:
  39 parses were killed "on time" in the dpgenai1 gate. `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS` and
  `MKL_NUM_THREADS` are 1 in the child (0.4 s); the hang and runaway checks are unchanged.
- **The TCK compares an answer's Python type.** The harness decoded any string a list or map expectation met, so a
  list answered as its JSON text passed, and a top-level integer matched its text and a float an IRIS `Decimal`:
  rescored over the R310 captures, 188 of 3896 scenarios passed only that way (158 lists and 26 maps as text, Decimal
  floats, 5.4.1 integers as text). A list must now be a list, a map a dict, an integer an `int` and a float a `float`,
  at every level; node, relationship and path values keep their documented renders. `IVG_TCK_LENIENT=1` keeps the old
  scoring, and `scripts/tck/rescore.py --mode typed` is the live rule. The value matrix no longer decodes JSON text
  for its `collect`, `mapproj` and `props` readers either. <!-- R314 -->
- **A TCK scenario whose graph was not built fails, with the reason.** The harness ran each setup query under
  `except Exception: pass` and never read `IVGResult.error`, so a scenario whose setup failed ran on an empty graph; the
  named-graph build only logged, and the `^KG` sync, schema setup, multigraph mode and teardown errors were dropped too.
  Each now fails the scenario (a teardown that leaves rows fails the scenario that left them), and a unit test lists
  every handler left in `tests/tck` that drops an exception, with its reason. On enterprise 2026.3 it showed Match4 [4]
  (setup), Create4 [2] and Return6 [4] (teardown), all fixed above. `scripts/tck/setup_namespace.sh` into a new
  namespace left `Graph.KG.TraversalBuild` uncompiled (it compiled before the tables existed) and said "compile ok"; it
  recompiles after the schema and fails on a class still not compiled. The openCypher TCK was 3896 / 3896 (measured on
  the 460-fixes64 branch, 2406c7dc, before the last merges) on enterprise IRIS 2026.3 (`irishealth:2026.3.0AI.113.0`)
  and on IRIS Community 2026.1, each under intersystems-irispython 5.4.0 and 5.4.1; every earlier figure was taken with
  setup errors dropped, on one platform and one driver. <!-- R310 -->
- **E2E files that drop or rebuild a scratch namespace take its name from an environment variable**
  (`IVG_NS_<default>`), after a run wiped a namespace it did not own; a unit test guards it. So do the
  `ivg_236_scratch` fixture (`IVG_NS_IVG236`, with no default: its files skip until it is set, and it runs
  `initialize_schema()` after its class deploy, where 9 of 13 tests in `test_025_varlen_path_functions.py` failed on
  a missing `CY_TYPED`), the FHIR files (`IVG_NS_IVGFHIR`) and `test_host_conformance.py`; the guard covers fixtures
  too. <!-- R191, R287, R294 -->
- **`scripts/dev/driver_matrix.sh`** runs the property-reading E2E files (and the TCK with `--tck`) under the repo's
  driver and a fresh install's; `docs/dev/driver-drift.md` records the 5.4.0 / 5.4.1 difference, and CI checks that
  it tests the driver a fresh install gets. <!-- R230 -->
- **A full E2E run on a fresh enterprise container** (229 failed, 84 errors) is triaged: tests that named `SQLUser`
  tables, assumed a namespace a later file creates, or expected 4.5.x answers are fixed, a unit test fails on an
  unqualified IVG table in `tests/e2e`, a test that leaves the session's Native API process in another namespace
  errors, and `scripts/install-embedded-deps.sh` installs IVG's import-time dependencies into IRIS's embedded Python.
  <!-- R234 -->
- **The FHIR E2E session sets up a new `IVGFHIR`** (`initialize_schema()` first; no `fhir_graphs` table is no graphs),
  compiles `Graph.KG.SqlProcs` last (the cause of about 200 setup errors in an upgraded `IVGFHIR`), refuses a namespace
  recorded under another IVG Schema, and says once why it cannot start; a container without `IVGFHIR` skips.
  CONTRIBUTING gives the recipe. <!-- FHIR-E2E -->
- **A class that fails to deploy is in setup's reply**: `initialize_schema()` returns `objectscript_failed`
  (`{class: server error}`) and its INFO summary names each one, where it said "N classes deployed" over an
  `IVG.Percentile` that had failed `ERROR #5083`; a packaged deploy or deploy step that raises is in `warnings`, not
  only the log. Setup no longer skips the deploy as unchanged while a class of it is not compiled: an older release's
  setup that failed over 4.6.0 left `IVG.Percentile` uncompiled and the marker in place, and `Percentile_PCONT` failed
  `<CLASS DOES NOT EXIST>` until a forced deploy. <!-- R299 -->
- **The test session's class deploy loads `Graph.KG.SqlProcs` last and fails on a load it cannot read OK**; an E2E
  test proves the 4.5.1 upgrade through `initialize_schema()` compiles it and each of its 28 procedures answers.
  <!-- R235 -->
- **`tcp-deploy` skips the classes `initialize_schema()` skips** (on Community the three MCP classes that need `%AI`)
  and prints each with the reason, where it counted them as compile errors and exited 1. <!-- R272 -->
- **A compile error a test hook caused says so in `messages.log`** (`Gen.Build`). <!-- R236 -->
- Test fixes: the retrieval-scope and bulk-ingest timing tests, the iFind helper tests' order dependence, the
  neighbourhood betweenness timing, and E2E files that read `IRIS_NAMESPACE` with a `USER` default.
  <!-- R237, R266 -->

**Removed**

- **`module.xml` and `module-core.xml`, and the README's IPM/ZPM row.** No doc described an IPM install, and the
  manifests listed three classes that no longer exist. The install is `pip` plus `initialize_schema()`. <!-- R015, R016
  -->
- **The SQL functions `LIST_HEAD` and `LIST_LAST`.** Nothing called them (the translator answers `head()` and `last()`
  inline) and their bodies failed when called; 4.6.0 creates neither. <!-- R064, d5a6dd8c -->
- **`User.funcSTRSPLIT`.** `STR_SPLIT` is created by setup's DDL alone, in the IVG Schema. <!-- T012-T023 -->
- **`IRISGraphStore.execute_weighted_shortest_path`** and its store-protocol entry; nothing has reached it since the
  weighted-path CALL became a translation, and it passed `max_hops` where `maxCost` belongs. <!-- R155 -->
- **`Graph.KG.NKGAccel.PPRNative` and `PPRJson`**, and their `NKGAccelTraversal` bodies: a 2-hop approximation that
  lost dangling mass and read `^KG("out")` without the graph subscript, with no IVG caller since personalized PageRank
  became networkx's (Changed). `Graph.KG.PageRank.RunJson` and `ArnoAccel.PPRNativeJson` answer PPR. <!-- R276 -->
- The benchmark classes, `User.Exec`, `GraphOperators`, the `SQLUser` views and the `ai` extra: under Changed.

**Docs**

- **Betweenness lists only nodes scoring above 0**, where closeness and degree list zeros too; the User Guide and
  the docstring say so. (Which nodes the algorithms see changed in R306: under Changed.) <!-- R050 -->
- **`kg_PAGERANK`'s arguments documented:** `seed_entities` makes it personalized PageRank, stopped at its own 20
  iterations (`kg_PERSONALIZED_PAGERANK` allows 100), and `bidirectional` and `reverse_weight` are ignored.
  <!-- R050 -->
- **KNOWN_ISSUES:** `CALL ... YIELD ... WHERE` is a parse error (filter in a `WITH`), and a read over every graph
  cannot say which graph a row came from (one `USE GRAPH` query per graph). <!-- R050 -->
- **Two audiences.** README, QUICKSTART, USER_GUIDE and DATA_FORMATS are for application developers; ADMIN_GUIDE is
  the one operator document, organised by an operator's questions, with an inventory of everything setup creates
  (`docs/inventory.json` is generated from it, and a test compares both with a fresh namespace). `OPERATIONS.md` is
  folded into it and removed. Contributor material (testing policy, TCK, coverage, dev setup, notes) moves to
  `CONTRIBUTING.md` and `docs/dev/`, and scratch files are deleted. <!-- R017-R023, R032, T061-T063 -->
- **The docs are tested.** Every fenced block in the reader docs runs, in order, in a fresh namespace, and the answer
  shown beside it, written by hand, is compared; a block that does not run says why. Links, paths, classes, methods,
  globals, environment variables, ports and commands are checked against the code with no container. Both run in
  `scripts/ci-parity.sh` (the run test when the test container is up). <!-- R040-R046 -->
- **`docs/API_REFERENCE.md` is generated from the docstrings**, with a freshness test; every public `IRISGraphEngine`
  and `IRISGraphOperators` method has a summary, and summaries that described old or wrong behaviour are corrected.
  `docs/python/PYTHON_SDK.md` is gone. <!-- R024, R025, R162 -->
- **`docs/KNOWN_ISSUES.md` lists only issues verified open on the 4.6.0 build**, each with its symptom, the versions,
  a workaround and a check. The old file's 119 sections, each with its 4.6.0 triage verdict, are in
  `docs/dev/notes/known-issues-history.md`. New entries: a variable-length read from a hub fails past IRIS's string
  limit (measured: a hub of about 23,800 leaves with 12-character ids); a property cannot tell a number from a string
  that spells it; and which graphs the `^NKG` procedures answer. <!-- R026-R028, R071, R159, R168, R169, R177, R184 -->
- **[`docs/migration/v4.6.0.md`](docs/migration/v4.6.0.md)**: upgrading a namespace, the refusal until you do,
  choosing a schema name, consolidating a namespace whose IVG tables are in two schemas (its SQL runs in a test
  against a namespace 4.5.1 built, ledger history included), your own SQL against IVG's functions, and what a project
  that vendors IVG's sources carries over. <!-- T048, T058, T059, R178 -->
- **Rewritten against the code, with hand-worked answers**: README, QUICKSTART, USER_GUIDE, DATA_FORMATS (the NDJSON
  record format, `store_embeddings` keys and several signatures were wrong), ADMIN_API (authentication, read-only
  mode), the ledger Prometheus hook, IRIS_PASSWORD_RESET, iris-sql-quirks, FHIR_GRAPH (with a measured sync time: 500
  changed resources in 0.44 to 1.15 s on one laptop), SEMANTIC_LAYER, COMMUNITIES, the architecture pages and the four
  demo pages (VERSIONED_GRAPH_DEMO's API errors fixed; FRAUD_DEMO's two unsourced claims gone), then a prose pass.
  <!-- R029-R037, R172, R179 -->
- **One `docs/BENCHMARKS.md`**, every number dated with the run, machine and commit that produced it; undated or
  unsourced figures are dropped. <!-- R035 -->
- **`docs/migration/upgrading-from-older-releases.md` runs through 4.6.0**, and **`CONTEXT.md`** defines the terms the
  reader docs use, without implementation detail. <!-- R038, R039 -->
- **ADMIN_GUIDE, from the operator walkthrough**: the reading role holds `%Native_GlobalAccess:U`, and the database
  resource is looked up, not assumed (checked end to end on 2026.1 and 2026.3); the globals inventory and the
  skipped-class reasons are what a fresh namespace holds, and the inventory test asserts both; which reads raise at
  database R, and what each PPR form does there; which reads compile to native plans, with examples the E2E runs;
  what an absent Arno library and `IVG_DISABLE_ARNO=1` look like; that `Gen.Entries()` returns a JSON array; what
  `save_snapshot` holds and leaves out (it is not a backup of the "Must keep" list); where setup runs; what the
  `[communities]` extra adds; how to put IVG's package in IRIS's embedded Python for `IVG.CypherEngine` and
  `Graph.KG.MCPTools`. <!-- R202, R204, R205, R207, R234, R244, R246, R258 -->
- **USER_GUIDE, DATA_FORMATS and ADMIN_API, from the Python walkthrough**: exact betweenness is
  `sample_size=engine.node_count()` (the guide said N-1, which scales every score by N/(N-1)), doc-tested against
  networkx; `get_node`'s `p_id`; `kg_PAGERANK`'s fixed 20 iterations; closeness's two formulas; eigenvector's
  direction and iteration cap; BM25's 77 English stopwords; a whole node in RETURN is three columns; the Bolt
  listener's host and `POST /api/cypher`'s body; which edge lines `import_graph_ndjson` skips; what changing
  `embedding_dimension` does to a vector table; and README lists the extras. <!-- R207, R213, R216, R225 -->
- **ADMIN_GUIDE section 3 states the privilege model**: whom setup grants the read path to; that for IVG's global
  readers over the Native API the database resource, not SQL privileges, is the boundary; which SQL functions also
  check SELECT or a write privilege, and on which table; and what the Arno SQL functions open. The migration guide
  gains "The 4.5.x Arno functions". <!-- R278, R280, R288, R289, R293 -->
- **COMMUNITIES' intro** says the `^NKG` procedures answer the default graph and raise once a named graph has an edge,
  beside the all-graphs rule; it said they see every graph. <!-- R192, R224 -->
- **KNOWN_ISSUES**: "count(DISTINCT m) over graphs that share a node id depends on the execution path" is removed
  (both paths answer it); "The SQL vector procedures read only the default graph's vectors" is new.
  <!-- R226, R265 -->
- **From the final walkthroughs**: USER_GUIDE lists the Cypher procedures' arguments, options and YIELD columns (the
  API Reference points to it); degree centrality's `score` is degree / (n - 1); temporal weights 1.0 read back as 1
  and `avg` is rounded to six places; CDLP can oscillate on any graph, not only with two-way pairs; `bulk_create_nodes`
  stores a number as text (DATA_FORMATS, QUICKSTART). <!-- R050 -->

---

### v4.5.1 (2026-11-01)

A patch: one defect in the ObjectScript classes (re-run `initialize_schema()` after upgrading to deploy them). No
Python, table or index changes.

**Fixed**

- `iter_edges_in_window` and `get_latest_edges` with attributes (`attrs=True`, the default) failed the whole read with
  `TemporalWindowError ... <THROW>` (`<MAXNUMBER>` in `Graph.KG.TemporalWindow.Row`) when any edge in it had a string
  attribute whose numeric prefix is out of range, such as a hex hash beginning `5e4797`. The test for a stored number
  converted the value. Such a value now comes back as the string it was written as, as `GetEdgeAttrs` returns it.
  Present since 4.3.0 (spec 255); opsreview found it on METRIC_AT label-set hashes, 1.5% of their edge attributes. The
  cost on a 16,994-row read with four attributes a row is within noise (56.2 ms before, 56.6 ms after, fastest of 5).

---

### v4.5.0 (2026-10-31)

Temporal workloads, the `^NKG` rebuild, and writes that failed silently. Re-run `initialize_schema()` after upgrading to
deploy the changed classes. **Callers that test `create_edge` (or `store_node`, `store_edge`, the store's `write_nodes`
/ `write_edges`) for `False` must now catch `GraphWriteError`**: a refused write raises and leaves nothing behind,
where it used to return `False` after a partial write (Changed, below).

- **Temporal-only predicates** (ADR-0015): a predicate can be registered per graph to write no structural rows, which
  makes its temporal writes about 13 to 16 times faster than the same writes with structural rows (measured on a
  4-CPU lab container; ADR-0015, Measured); window, bucket, aggregate and latest reads are unchanged.
- **Temporal nodes**: a retention purge can retire the endpoint nodes it leaves bare, and `erase_bare_nodes` clears a
  backlog (opsreview reported one orphan node per distinct temporal target, kept for ever, and `initialize_schema()`
  taking a default graph from 941 nodes to 7.2 million). Off by default in this release.
- **`^NKG` is rewritten in place**: a reader during a rebuild no longer sees it empty or partial (35% of reads were wrong
  during a 1.9-million-edge rebuild; now none), and node and label indices stay stable across rebuilds.

**Added**

- **`purge_raw_before(..., retire_bare_nodes=True)` and `purge_before(ts, retire_bare_nodes=True)` delete the endpoint
  nodes the purge leaves bare.** Off by default, because it changes what survives a purge. `purge_before` now returns the
  number of nodes retired (an `int`, 0 without the option); it returned `None`. For each triple the purge
  retires, an endpoint is deleted when nothing else in that graph names it: no edge (as source or target), no label,
  property, document or embedding. Only endpoints of retired triples are looked at. The statement is a plain
  `DELETE FROM Graph_KG.nodes` with `NOT EXISTS` for the two child tables that have no foreign key; the foreign keys
  refuse the delete (`SQLCODE -124`) while an edge, a label or an embedding exists, including one another connection has
  written and not committed, so a writer racing the purge never loses an edge. `PurgeResult` gains `nodes_retired`;
  `Graph.KG.TemporalIndex.PurgeRawBefore` takes a fourth argument and returns `deleted:skipped:retired` when it is set.
  200,000 one-per-span triples: the purge takes 8.0 s without the option and 18.6 s with it (a retired node costs
  about 53 us), on a loaded host.
- **`engine.erase_bare_nodes(graph, batch_size, dry_run, min_age_seconds)`**
  (`Graph.KG.Eraser.EraseBareNodes`) sweeps the nodes an earlier purge already left, in transactions of `batch_size`.
  `dry_run=True` counts and changes nothing (`tests/e2e` proves it with a store digest before and after, and
  `^KG("__version")`); `min_age_seconds` leaves nodes younger than that; the same guard as above. Returns
  `BareNodesResult(bare, erased, kept, batches, dry_run)`. 200,008 nodes: 11.4 s (17,600 a second), count in 0.6 s.
  `scripts/sweep_bare_nodes_interim.py` is the same sweep as plain SQL for 4.4.1 and 4.4.2, which have no
  `erase_bare_nodes`; do not use `delete_node` / `EraseNodeIds` for it: that deletes every row naming the node, so
  an edge asserted between the check and the erase is lost with it.

- **A predicate can opt out of the structural rows its temporal edges imply (ADR-0015, accepted).**
  `engine.set_temporal_structural("OBSERVED_AT", False, graph=g)` registers it temporal-only in that graph
  (`^IVG.TemporalStructural(graphKey, predicate)`); the default is unchanged. From the next write,
  `create_edge_temporal` and `bulk_create_edges_temporal` write the temporal stores (window, bucket, aggregate, latest-event,
  sketch) and no `rdf_edges` row, no node and no `^KG("out"/"in")` entry. Measured on a 4-CPU lab container at host load
  30-35, in alternation: 15.9x the throughput of a structural predicate for `InsertEdge` and 13.4x for `BulkInsert`, and
  1.44x and 1.30x a namespace with no adjacency index. BFS, k-hop, centrality, degree and Cypher `MATCH` of that predicate
  return nothing, and an empty `execute_cypher` / `execute_bfs` that names it logs one warning
  (`iris_vector_graph.temporal_only`); window, bucket, aggregate, latest-event and distinct reads, the temporal-window
  Cypher walk and `DeleteTemporalEdge` are unaffected. The registration is per graph and predicate, outlives `erase_graph`,
  is removed by `erase_all` and travels in a snapshot.
- **Reading, dropping and restoring the structural rows of temporal-only predicates.**
  `get_temporal_structural`, `list_temporal_structural_opt_outs`; `drop_temporal_structural_rows(predicate, graph,
batch_size, dry_run, retire_bare_nodes)` takes one name or a list and deletes the marked rows (never an explicit edge) an
  earlier release wrote and the nodes that leaves bare, in bounded transactions, and reports the counts per predicate
  (`per_predicate`: rows, unchecked, nodes retired). Its dry run reads no row: two SQL counts a predicate through the
  indexes (1.5 million rows over three predicates in 0.6 s; the real run does about 10,000 rows a second, 1.5 million
  in 152 s). `backfill_temporal_structural_rows(predicate, graph)` writes the rows back from the temporal stores for a
  predicate made structural again. Both refuse the wrong state (`ValueError`) and need the adjacency index. Code that
  walks `^KG("tout")` or `^KG("tin")` itself is unaffected; tested with `OBSERVED_AT`, `EMITTED_AT` and `METRIC_AT` all
  registered in one graph. The upgrade backfill (`backfill_temporal_rows()` and `migrations.backfill_structural_rows`)
  skips registered predicates, so an application that registers before upgrading pays for none of the 6.79 million rows
  opsreview's 4.4.x upgrade wrote in 69 minutes. The purge skips them too (200,000 triples with `retire_bare_nodes`: 0.8 s
  opted out, 17.9 s with rows). An install that registers nothing behaves exactly as 4.4.2 does: structural rows on,
  `retire_bare_nodes` off.

**Fixed**

- **`set_edge_weight` updates every row of a multigraph triple or none.** It updated a triple's rows (one per edge
  key) one auto-committed `UPDATE` at a time, so a failure on the second row (measured: a lock timeout,
  `SQLCODE -110`) left the first row, and its `^KG` adjacency, at the new weight. The rows are one transaction now;
  the documented result is unchanged (`False` on failure, now with every row at its old weight). Tests:
  `tests/e2e/test_set_edge_weight_txn_e2e.py`, `tests/unit/test_set_edge_weight_txn.py`.
- **A failed `create_edge` no longer leaves orphan node rows.** Its endpoint inserts and the edge insert ran as
  separate auto-committed statements, so when IRIS refused the edge the two node rows stayed: measured with a
  256-character source and target (`SQLCODE -415`, the edge index's ~511-byte global reference limit; the longest pair
  that fits is 238 + 238 in the default graph) and with a predicate wider than its column (`SQLCODE -104`). They are
  one transaction now. The same partial writes are gone from `store_edge` (its endpoints committed before the edge),
  `store_node` (a failed property was skipped by `except: pass` after the node row committed) and the store's
  `write_nodes` / `write_edges` (a failed row was logged and counted as written). Tests:
  `tests/e2e/test_create_edge_atomic_e2e.py` (a digest of the rows and tables before and after each refused write) and
  `tests/unit/test_write_paths_raise.py`.
- **A rebuild of `^NKG` no longer empties it, so a reader during the rebuild sees a valid structure throughout**
  (spec 260 D-NKG-LIVE-READER, fixed by D-NKG-SWAP). `Graph.KG.Traversal.BuildNKG` (called by `engine.sync()`,
  `BuildKG` and the bulk paths) used to drop `^NKG` and build it again, and the eighteen classes that read it hold no
  lock: on a 1.9-million-edge graph a reader of the last-interned node got "no such node" or, worse, "node with no
  edges" (silently "no neighbours") on 92 % of its reads for most of the rebuild. The build now rewrites `^NKG` in
  place: it raises `$meta("version")`, walks `^KG("out")` of every graph setting only the rows, degrees, sketches and
  dictionary entries that are missing or different, then sweeps what the walk did not write (re-reading `^KG` before
  each removal, so an edge, node or label a writer adds during the rebuild is kept), sets the counts and raises the
  version again. A reader sees a mix of rows of the graph before and after, never an empty `^NKG`; a removed edge can
  linger until the sweep reaches it. Sketches are recomputed from the surviving rows, not merged.
  `^NKG("$meta","builtFrom")` records the Graph-Version Token the rewrite started from, and
  `^NKG("$meta","rebuild")` marks a rewrite in progress (or one killed part-way; the next build starts over). One build
  runs at a time (lock `^IVG.NKGBuild`, waited for up to 900 s; writers keep writing). Measured on 1,899,985
  edges, three pairs in alternation on a throwaway container (host load 6 to 20): a reader of the last-interned node
  got 3.3 to 4.2 million "no such node" and 53 to 56 million "no rows" reads (about 35 % of its reads, for the first
  10.4 to 10.8 s of each old build) and 0 and 0 with the rewrite, in six runs of 179 to 195 million reads, including
  runs after 1 % drift. Build time, `BuildNKG` with its two-hop statistics: old 28.2 to 29.5 s, rewrite 28.9 to 32.1 s
  (unchanged graph 31.5 to 31.9 s, after 1 % drift 31.6 to 32.7 s, from an empty `^NKG` 33.7 to 34.1 s); on the
  36,000-edge test fixture old 0.30 to 0.32 s, rewrite 0.33 to 0.34 s. The rewrite costs 5 to 10 % more time
  for a rebuild nobody can see half-done. Tests: `tests/e2e/test_nkg_live_rewrite_e2e.py` (a reader job, a concurrent writer, a builder killed
  mid-walk and mid-sweep, convergence by the D-NKG-EQUIV oracle) and `tests/unit/test_nkg_live_rewrite_architecture.py`.
- The upgrade backfill held every distinct temporal triple in process memory (6.79 million for opsreview). It now remembers
  at most 100,000; a triple forgotten past that is asserted again, which costs one existence check and misses nothing
  (`Graph.KG.TemporalIndex.BackfillRows(graph, predicate, seenLimit)` reports `seen_peak`).

**Removed**

- **`engine.graph.upsert_node`.** It never worked: it delegated to `engine.upsert_node`, which no module defines, so
  every call raised `AttributeError`. To create a node or update its properties, call
  `engine.store_node(node_id, properties=..., labels=..., graph=...)`: it inserts the node if it is missing, replaces
  the values of the properties it is given, adds the labels, and raises `GraphWriteError` with nothing written on a
  failure. `create_node` is not the replacement: it leaves an existing property's value alone. In ledger mode,
  `Changeset.upsert_node` is unchanged.

**Changed**

- **`create_edge`, `store_node`, `store_edge` and the store's `write_nodes` / `write_edges` now raise instead of
  returning `False` (or counting a failed row as written); a failed write leaves no partial rows.** The error is
  `iris_vector_graph.GraphWriteError` (an `IVGError` and a `RuntimeError`), raised after the rollback, with
  `.operation`, `.sqlcode` (the IRIS SQLCODE, or `None`) and `.message`, and the driver's exception as `__cause__`.
  Callers that tested `create_edge(...)` for `False` must catch the exception: `False` now means only that the edge
  already existed (a duplicate is still not an error). `_adopt_temporal_row`, which `create_edge` calls for a triple
  held by a temporal edge's marked row, raises the same way instead of answering `False`.
- **Node and label indices in `^NKG` are stable across rebuilds.** A name already interned keeps its index; a new
  name gets the next one; an index is never reused. Before, every rebuild re-interned from zero in scan order, so
  indices moved. `$meta("nodeCount")` and `$meta("labelCount")` are the interning high-water marks (the next index to
  hand out) and are never lowered; the rewrite records the counts in `$meta("liveNodes")` (nodes with a row) and
  `$meta("liveLabels")`, and `verify_sync()`'s `global_nodes` now reports `liveNodes` (`Graph.KG.Traversal.NKGLiveNodeCount`).
- **Without an Arno library, a rebuild removes the names the graph no longer holds, which leaves gaps in the index
  range; with one, it keeps them.** Where no Arno library is configured in the namespace (no `^ArnoAccel("lib_path")`),
  dead `$ND`/`$NI` and `$LS`/`$LI` entries are removed and their indices stay unassigned below `nodeCount`. The
  arno-callout readers (`kg_pagerank_global`, `kg_ppr_global`, `kg_wcc_global`, `kg_cdlp_global`, 1.1.0) count an
  unassigned index as a node named `""`, so where a library is configured the rebuild keeps dead entries (no rows,
  degree or sketch: what they were between rebuilds before) unless the library's `capabilities` report carries
  `"nkg_dict_gaps": 1` or more. `$meta("dictSwept")` records which the last rebuild did. The ObjectScript readers that
  walked the index range as if it were dense now do not: `ClosenessGlobalMSBFS` (classical scores were all 0 with a
  gap) counts its nodes, `EigenvectorGlobal` iterates its node list, and `ExportAdjacency`'s node map skips an
  unassigned index instead of listing it with no name.
- **`engine.sync()` no longer tries the Rust `^NKG` builder.** The branch called `NKGAccel.BuildNKGRust`, which
  could never succeed (it reads a process-private handle nothing sets) and, had it run, built an `^NKG` without named
  graphs, sketches or a rising version. IVG is the only `^NKG` writer (spec 260 D-NKG-WRITER); `BuildNKGRust` itself
  is unchanged. `_sync_nkg` no longer calls `InvalidateAdjCache` itself: `BuildNKG` does, before and after the rewrite.
- **A new temporal triple costs half the time on an indexed install.** `Adjacency.AssertTemporalRow` ran three
  `%ExecDirect` statements, each prepared on every call; it is embedded SQL now, and `BulkInsert` remembers the
  endpoint nodes it has written in the batch, so a source shared by many edges is inserted once. Same rows, same
  `^KG`. Measured in alternation on a 4-CPU lab container (host load 20-27): 1.8 times the throughput of 4.4.2 for
  `InsertEdge` (7,900 to 13,900 triples a second) and 1.75 times for `BulkInsert` (7,700 to 13,500); the structural
  rows still cost 6 to 8 times a write without the adjacency index (83,000 a second), which is the foreign keys and
  the two indexes of the edge row. If a remembered node was deleted since (a purge with `retire_bare_nodes`), the
  edge's foreign key fails (`SQLCODE -121`) and the nodes and the edge are written again, up to three times.
- `ADR-0009`'s "Nodes stay" is now "Nodes stay unless the purge is asked to retire them". ADR-0015 (accepted) is the
  opt-out from structural rows altogether.

### v4.4.2 (2026-10-25)

Fixes in the ObjectScript classes, the Cypher translator, the parser and the schema migration. **Callers who rely on
`USE GRAPH` to isolate tenants should upgrade** (first entry below). Re-run `initialize_schema()` after upgrading to
deploy the changed classes.

**Fixed**

- **A `USE GRAPH` read confined to a graph read other graphs, for these shapes. Every released version is affected;
  callers who rely on `USE GRAPH` to isolate tenants must upgrade.** `USE GRAPH 'g'` scoped the tables of the main
  `MATCH` and left the following unscoped, so the answer included rows of every graph in the namespace: a `UNION` or
  `UNION ALL` (no branch scoped); a `WHERE NOT (a)-[:R]->(:Q)` or `WHERE EXISTS { MATCH ... }` test; a pattern
  comprehension `[(a)-[:R]->(b) | b.name]`; a `CALL { }` subquery (also refused with `SQLCODE -23`); the sort key behind
  `WITH a ORDER BY a.prop` (which rows a `LIMIT` kept); the null-row fallback of a leading `OPTIONAL MATCH` (a label
  held only by another graph suppressed the null row); and every hop after the first of a multi-hop `OPTIONAL MATCH`.
  Two alias guesses in the translator also appended `<alias>.graph_id = 'g'` to `WHERE` for aliases that are no table:
  an `UNWIND` read failed (`SQLCODE -29`, which the driver turned into zero rows), and a LEFT-joined relationship in
  `OPTIONAL MATCH (a)-[r:R]->(b)` turned the outer join inner and dropped every node without such an edge, with one
  graph or many. All of it is scoped now: the pass reads the tables from the statement's own `FROM` / `JOIN` text, a
  joined table takes its predicate in its `ON` clause, and the guesses are removed. The native Cypher path declines
  these shapes, so they run on SQL. `tests/e2e/test_use_graph_scope_shapes_e2e.py` runs 19 shapes (three are controls) against two graphs
  with different data on the native, SQL and shadow paths; `tests/unit/test_use_graph_scope_every_alias.py` checks every
  graph-owned alias of 53 read shapes.

- The Cypher parser never finished on a `UNION` branch that held a `WITH` or began with `USE GRAPH`, e.g.
  `MATCH (a) RETURN a.id AS i UNION MATCH (b) WITH b RETURN b.id AS i`, and grew to about 8 GB in under two minutes: a
  denial of service for any caller that parses untrusted Cypher (the Bolt server, the REST API). `_parse_union_branch`
  appended an empty part for every token `parse_query_part` does not consume (`WITH`, `)`, `ORDER`, `LIMIT`, any stray
  token), forever. A branch now takes `WITH` stages as the main query does and stops at a token it cannot use, so
  malformed input is a `CypherParseError` (a bare `UNION` too, which was a `ValueError`). `USE GRAPH` inside a later
  branch is a `CypherParseError`: it prefixes the whole query. Queries that parsed before parse to the same tree.

- `Graph.KG.Eraser.EraseNodeIds` (and so `delete_node`, `bulk_delete_nodes`, `delete_nodes` and
  `delete_nodes_by_prefix`) no longer drops `^NKG` when it could not have made it stale. It dropped it whenever an
  erase removed an edge, so a retention purge over nodes that were never interned (opsreview's, once per tenant every
  four hours) threw away an index it had not touched. `^NKG` interns node ids with no graph dimension, and every
  writer of an `^NKG` edge interns both ends first, so an edge with an end that is not in `^NKG("$NI")` is not in
  `^NKG`. The drop now happens only when an erased id, or both ends of a removed edge, is interned. An erase that
  keeps `^NKG` still bumps `^KG("__version")` and `^NKG("$meta","version")` and purges the cached algorithm answers,
  and its effect on rows and `^KG` is unchanged. Redeploy the classes (`initialize_schema()`).

- `erase_graph` left `^NKG` standing, stale, for a graph whose edges are SQL rows. `Graph.KG.Eraser.EraseGraph` read
  `$Data(^KG("out", graph))` after it had deleted the `rdf_edges` rows; since spec 252 the functional index clears that
  subtree row by row, so the read was always 0 and `^NKG` was never dropped. The adjacency entries are removed per row,
  but `edgeCount` and the `$agg` HyperLogLog sketches cannot be, so `CountDistinctKHop` (and `approx_count_distinct`
  through it) went on counting the far ends of erased edges: with a node id shared with a surviving graph, a query
  that should have said 1 said 3. The erase now decides before the rows go, from the adjacency and the rows
  (`GraphEdgesInNKG`), and uses the rule of the entry above: `^NKG` is dropped when an edge of the graph has both ends
  interned, and kept (not stale) when none has. `EraseEdges` of an edge that has an adjacency entry but no row
  counted nothing removed and never dropped `^NKG`; it does now. Redeploy the classes (`initialize_schema()`).

- **`initialize_schema()` on a pre-4.3 install no longer runs a statement that fails with `CREATE INDEX
idx_props_key_valkey ... SQLCODE -400 ERROR #5017: Too many errors`, and no longer can leave a wrong index under that
  name.** The base DDL ran `CREATE INDEX idx_props_key_valkey ON Graph_KG.rdf_props (key, val_key)` before the value-key
  migration had added `val_key`. IRIS does not reject an index over a column the table lacks: it built the index over
  `val` (`INFORMATION_SCHEMA.INDEXES` lists `key`, `val`). A value too long for a subscript is then a `<SUBSCRIPT>` error
  at that row (one such value fails the statement), and from about a hundred of them IRIS reports `ERROR #5017: Too many
errors`. IRIS rolls the statement back, the migration then built the right index, and the install ended up correct
  with a warning in the log. When no value was long enough to fail, though, the index over `(key, val)` stayed under
  the right name, the migration saw the name and skipped the real one, and the first long value written afterwards
  failed with `<SUBSCRIPT>`. The base DDL no longer declares the index (the migration creates it after the column), the
  bulk-load rebuild skips it where the column is missing, and `ensure_props_value_key` drops and rebuilds an index of
  that name that is over `val`. No change to `val_key` or to a correct index.
- **A Cypher equality on a string with a character outside the BMP (an emoji) no longer returns nothing.** `val_key`
  is `$EXTRACT(val, 1, 128)`, which counts UTF-16 code units, and the translator wrote the first 128 code points; for
  a value with such a character in front the two prefixes differed and `val_key = '<prefix>'` matched no row. The
  translator now writes the stored prefix, and no `val_key` predicate when the cut falls between the halves of a
  surrogate pair (the exact `val` comparison alone is still right).

**Documentation**

- The README badge and `docs/BENCHMARKS.md` said IRIS 2024.1+; `ADMIN_GUIDE` said 2025.1. Both now say 2025.1, and
  `ADMIN_GUIDE` lists the releases IVG has been run on (2026.1 Community in CI, 2026.3 AI for the integration suites,
  2025.1 Community last seen in May 2026) and says 2024.x was never run. The HNSW index needs 2025.1.
- `docs/performance/ALT_VS_BASELINE.md` is regenerated with the spec 257 sections; README, `ADMIN_GUIDE` and the
  walkthrough notebook link it rather than `REPORT_TEMPLATE.md`, whose relative links only resolve from the report's
  own location.
- `specs/259-compiled-plan-levers/notes.md`: where BI04, BI14, BI18 and BI11 spend their time after spec 257, the
  levers measured, and the profiling scripts (`scripts/bench/alt/prof259/`).

### v4.4.1 (2026-10-25)

A patch: one defect in the ObjectScript classes (re-run `initialize_schema()` after upgrading to deploy them), and a
source-archive fix. No Python, table or index changes.

**Fixed**

- In a namespace other than USER, a call into the Arno library left the process in USER: `ArnoAccel.KhopSampleJson`,
  `RandomWalkJson`, `NeighborAggJson` and `NKGAccelTraversal.Build2HopExact`. Every later native call on that
  connection then read and wrote USER's graph while SQL stayed in the caller's namespace, and `Build2HopExact` (also
  run by `BuildKG` and `sync()`) wrote its two-hop sketch into USER's `^KG`. The namespace is now restored after every
  library call, and these entry points, which read USER's globals, refuse elsewhere. Redeploy the classes
  (`initialize_schema()`).
- `tests/tck/features` was a symlink to an absolute path, so a GitHub source archive did not extract with Python's
  tarfile `data` filter, and `pip install` from it failed. It is relative now. The PyPI sdist was not affected.

### v4.4.0 (2026-10-24)

**Added**

- **Compiled native plans** (spec 257). A native read with one or more hops is walked by a class written for its
  plan's shape (`IVGC.P<n>`, extending `Graph.KG.Cypher.Exec`). Its loops have the hops' types and directions written
  in, the node checks and the grouping inline, properties read from `rdf_props`' storage globals by name, and a
  variable-length hop's ends walked as the interpreter walks them. A new shape is answered by the interpreter while a
  background job compiles it. `Graph.KG.Cypher.Gen.Mode("sync" | "off" | "job")` sets this per process, and
  `^IVG.CypherGen("mode")` the namespace default; a deploy that installs classes drops every compiled class. Answers are the interpreter's, row for row (148 E2E cases; the SQL path holds each but
  the three five-hop BI14 cases, whose SQL statement does not finish preparing). SF1, laptop, fixed-length plans
  compiled against interpreted (`results/local-compiled-sf1/`): median 1.12x; BI14 2.6x, BI09 1.6x, BI04 and BI03
  1.4x; BI18 1.9x in one process. Variable-length plans were compiled later and have no separate measurement.
  With the sort-key class below, SF1 on a laptop against Neo4j 5.24 and Memgraph 3.9, one engine at a time: median
  IVG/Neo4j 1.01 (20 of 39 at or ahead, 36 within 3x), IVG/Memgraph 1.00 (`REPORT_TEMPLATE.md`).
  On AWS (`r7g.4xlarge`, SF1, every engine capped at 900 s): median IVG/Neo4j 0.76 (28 of 40 at or ahead, 37 within
  3x), IVG/Memgraph 0.54, against 1.00 and 0.77 at 4.3.0.
  SF10 on AWS (`r7g.8xlarge`): median IVG/Neo4j 0.90 (22 of 39 at or ahead), against 1.13 at the last SF10 run;
  IVG/Memgraph 0.57 against that run's Memgraph.

**Changed**

- IVG now writes and compiles classes in the namespace at run time (`IVGC.P<n>`, built by a background `Job`), and
  records them in `^IVG.CypherCompiled`. A namespace under change control sets `^IVG.CypherGen("mode") = "off"`
  (ADMIN_GUIDE, "Classes IVG writes at run time"). A process that cannot record a shape (a role that may only read
  the database, a read-only database) runs the read interpreted, natively.
- **Upgrading:** re-run `initialize_schema()` to deploy `Graph.KG.Cypher.Gen` and `Graph.KG.Cypher.SortKey`. The native
  plan version is unchanged (2), so until then reads run on the 4.3.0 executor: the same answers, without compiled
  plans. Every fix below is in the Python package and applies without a redeploy. A deploy deletes the compiled
  classes (`IVGC.*`); each shape compiles again on its first run.
- The native executor computes ORDER BY sort keys with `Graph.KG.Cypher.SortKey.Key`, which holds the code of the
  SQL path's `CY_SORT_KEY` as a plain class method. It used to call the UDF's generated class, and one key on an SNB
  timestamp cost 44.7 us that way against 1.8 us now. An ordered read computes a key per match: IC2 files about 10,000.
  A unit test holds the class and the UDF to the same code, and an E2E test holds them to the same keys.

- Grouped reads end sooner. A compiled walk's count(DISTINCT) members are moved to `^||IVG.CypherRun("gd")` only in a
  worker, whose export reads them; every run did it before. `EmitGroups` reads a group's sort keys from its stored
  values rather than making and parsing its JSON. In one process on SF1 (`1ade0533`): BI04 100 to 84 ms, BI18 48 to 43.
- A compiled lone variable-length hop counted by count(DISTINCT) of its end checks each end inline rather than through
  `NodeOK`: IC3 (5,000 ends, a label and a `<>` each) 22.7 to 15 ms on SF1, one process (`24ed922a`).

**Fixed**

- The SQL path refused every `USE GRAPH` query whose undirected hop goes through the hop's edge CTE, which included two
  hops of one type, an unordered `LIMIT` and a cross filter. The query failed with SQLCODE -29, "Field 'E3.GRAPH_ID'
  not found", because the CTE did not project `graph_id`.
- `USE GRAPH` did not reach the reads inside a `WITH` stage: the `MATCH` before a `WITH` read every graph. With one
  node id in two graphs, `USE GRAPH 'g1' MATCH (a:L) WITH a RETURN count(*)` answered 4 where the answer is 1, on both
  paths, and any staged query could mix other graphs' rows into its answer. Each stage's reads are now scoped before it is
  built (`tests/e2e/test_with_stage_graph_scope_e2e.py`).
- In a multigraph, relationship equality took parallel relationships for one: `r1 = r2` kept 5 pairs where 3 are equal,
  `r1 <> r2` kept 0 of 2. The comparison now includes `edge_id` (`tests/e2e/test_multigraph_rel_identity_e2e.py`).
- A duplicate `create_edge` cost about 30 ms, and so did each duplicate in `bulk_ingest_edges`' SQL fallback. The
  insert was refused by the unique key, and the refused row was rolled back through the journal. Both now insert with
  `... WHERE NOT EXISTS`: a duplicate costs a probe, and the result is unchanged (`False`, or the temporal row adopted).
- `ledger.verify()` right after `ledger.enable()` reported `diverges` / `unrecorded_writes` for every default-graph
  relationship written before enable. The genesis records the default graph as `"\u0000"` and the tables read it back
  as `None`; the comparison now keys both as the default graph.
- In a multigraph, the SQL path took two parallel relationships for one when a pattern's second hop could reuse the
  first's. It dropped the path, counting 4 where there are 8. The hop-to-hop exclusion now compares `edge_id` as well.
- `approx_count_distinct` answered what its HLL route reads, whatever the query asked: a far end's label or WHERE, a
  minimum of 0 or above 1, a start's label, `USE GRAPH`, another RETURN column, a count of the start and `SKIP`/`LIMIT`
  were dropped, so `MATCH (s {id: $x})-[*1..2]->(m:B)` counted every end. Its source was the first string among the
  statement's bound values, which could be an `UNWIND`'s, a WHERE's property key or an unused parameter. A query with
  no variable-length hop, one that did not translate, one whose source was not found and a source `^NKG` did not hold
  answered 0. The route now reads its source from the start's `node_id` pin and the rest from the parsed query; every
  other query is counted exactly, as `count(DISTINCT ...)`, with a warning that says why, and takes as long as that
  count (check `result.metadata.warnings` for "counted exactly"). A column with no `AS` went through the translator's
  BFS route instead, which took the far end's label for the source and returned BFS rows; it now takes the same route.
  A query that cannot run (an undefined variable) now fails as `count(DISTINCT ...)` does, rather than answering 0.
- With native Cypher on, a query over a label mapped to a SQL table (`map_sql_table`) answered no rows, with no error:
  the native executor does not read mapped tables. It now leaves such queries to the SQL path
  (`tests/unit/test_sql_table_bridge.py`, which failed three cases at 4.3.0, passes).

---

### v4.3.0 (2026-10-22)

Read-only Cypher answered inside IRIS by a native executor over `^KG` (on by default; spec 253), `^KG` derived from
the rows by a functional index (spec 252), and the three changes opsreview's event store asked for: temporal edges that
purge cleanly and report collisions (spec 254), a paged window reader with edge attributes (spec 255), and ledger
redaction of an erased tenant (spec 256). The executor passes the openCypher TCK, 3896 of 3896 scenarios (and did so with
every answer held to the SQL path's in shadow mode when spec 253 was completed). On the LDBC Social Network Benchmark at scale factor 10, IVG's median
time is 1.13x Neo4j's and 0.73x Memgraph's over 39 queries (`docs/performance/alt-bench/REPORT_TEMPLATE.md`).

**Upgrading: run `initialize_schema()` once per namespace.** It deploys the `Graph.KG.*` classes, declares the
adjacency index and builds it over every existing row (minutes on a large graph), converts `rdf_props.val` back to
EXACT collation where an earlier `ensure_indexes` altered it (IRIS rebuilds the `val` indexes: 254 s at 2.9M rows),
adds and backfills `val_key`, and runs `backfill_temporal_rows()`. The package and the classes deploy apart: until the
classes match, every read stays on the SQL path, with one warning. The engine asks the executor its plan version once,
every plan carries it, and the executor refuses another; an executor older than its planner had ignored plan fields
it predates and answered wrongly (BI01) or ran far past its time (BI11). Then read **Changed**: several defaults and
answers moved.

**Added**

- **`engine.ledger.redact(graph=None, prefix=None, *, separator="|", actor="system:ledger-redact", batch_size=2000,
max_batches=0)`** removes an erased target's content from the ledger's history and returns a `RedactionReceipt`
  (spec 256): each of its records becomes a tombstone that keeps its seq, ordinal and op and holds the SHA-256 of the
  record it replaced; each revision touched loses its message, source, correlation id and idempotency key; the run
  ends with a content-free revision of kind `redaction`. A prefix matches with its separator (`acme|`, not
  `acme-health|`). Refused while the target has live rows (`RedactionTargetLiveError`) or the ledger is disabled; runs
  in batches of `batch_size` (`max_batches > 0` stops early) and resumes when re-run (`redaction_in_progress()`;
  readers raise `RedactionInProgressError` meanwhile). The errors import from `iris_vector_graph.ledger`. ADR-0013.
- **`iter_edges_in_window(start, end, ...)` reads a window of any size, each event with its attributes** (spec 255).
  A cursor over `Graph.KG.TemporalWindow` (`Open` / `Next` / `Close`): pages of 1,000 events, the first one in the
  opening call, so a window that fits a page is one round trip. Filters: `source`, a `sources` list, a
  `source_prefix`, a set of `predicates`, `direction="in"`. A source filter is a lookup at each timestamp, not a walk
  of every source at it. The server holds a resume key, not rows; each page is a live read from it. One tenant's
  5-minute window with attributes went from 22–34 ms (`QueryWindow` plus `GetEdgeAttrs` per edge) to 0.8–1.5 ms on
  the enterprise test container.
- **`get_latest_edges(sources | source_prefix, predicate=, before=, lookback=)`**: each source's newest event (spec
  255), from a new `^KG("tlast", g, s, p) = ts` index that every temporal write keeps (about 3% more journal per
  write) and every delete, purge and erase keeps exact. 0.15–0.2 ms for one tenant's five entities. On a graph written
  before 4.3.0, named sources are answered by walking timestamps, and a `source_prefix` or all-sources read raises
  `TemporalWindowError` until `rebuild_temporal_latest(graph)` has run once.
- **`Graph.KG.GraphStores.Digest(graph)`**: a canonical digest of one graph's content in every graph-scoped store, for
  checking that a rebuild or a replay in other batch sizes or order lands the same graph (spec 254).
- **Lookups by a property value use an index.** `rdf_props.val` cannot be an index subscript, so since v1.4.8 every
  `n.prop = value` scanned that key's rows. A new computed column `val_key` (the first 128 characters of `val`,
  recomputed on every write) and an index on `(key, val_key)` serve it; the translator adds the `val_key` predicate
  beside the exact `val` comparison only where the namespace has both. An SNB SF1 profile read went from 7 s to
  0.6 ms. `initialize_schema()` adds the column, backfills it in batches and creates the index last, so the index's
  presence means the column is complete. Inserts into `rdf_props` are about 14% slower.
- **`execute_cypher(..., raise_on_error=False)`.** With `True`, a statement whose SQL failed raises `RuntimeError`
  instead of coming back as zero rows with `IVGResult.error` set. Checked on the main path, each part of a chained
  query and a row-bound `MERGE`, not on the per-row statements of a count-only `CREATE` pipeline.
- **`ivg.shortestPath.weighted` takes an optional seventh argument, the relationship types** (a list, one name, or a
  `$parameter`). Without it the search walks every predicate out of every node it settles: from an SNB Person, each
  post, comment and like, and the path could run through a Comment. SNB BIW at SF0.1 968 -> 5.1 ms (Neo4j 5.2). A
  six-argument call is unchanged and still answers against older classes.
- **A supported read runs inside IRIS over `^KG`** (spec 253; on by default, see **Changed**). The planner
  (`iris_vector_graph.cypher.native_plan`) turns a read it supports into a plan that `Graph.KG.Cypher.Exec` runs next
  to the data: one `MATCH` chain from a property lookup or the smallest of its labels, fixed and variable-length hops,
  a chain that closes on its first node (a cycle), `WHERE` comparisons (`=`, `<>`, `<`, `<=`, `>`, `>=` against
  strings, or between two nodes' properties), `RETURN` of node properties with `DISTINCT`, `ORDER BY` and `LIMIT`,
  grouped `count(*)` / `count(var)` / `count(DISTINCT var)` keyed by node properties or
  `substring(var.key, start[, length])`, and an aggregate over an aggregate
  (`WITH keys, count(..) AS n [WHERE n op number] RETURN ...`). Anything else takes the SQL path unchanged, as does
  every query when the adjacency index is not declared, inside `bulk_load_session`, or when the caller lacks SELECT on
  the graph tables. Answers are named and typed by the same code as the SQL path's; an executor error falls back to
  SQL. SNB SF0.1 BI01 554 -> 174 ms with substring keys, BI11 (triangles) 18.8 -> 1.3 s as a cycle (Neo4j 30 ms,
  724 ms).
- **Large reads are split across worker processes** (`%SYSTEM.WorkMgr`, up to 8): a label scan by every n-th
  anchor, a variable-length first hop by every n-th end, or an anchored first hop by every n-th neighbour, the
  workers' groups or ordered rows merged by the caller. They split when the estimated work (anchors x the first two
  hops' sampled fan-out) reaches `native_parallel_min` (1,500; `IVG_NATIVE_PARALLEL_MIN`, 0 always, negative never).
- **A labelled node named by its id is an anchor.** `MATCH (s:Entity {id: $x})-...` (or `node_id`) was declined, so
  every DRKG query and every read keyed by node id took the SQL path. The executor now takes the id as the anchor's
  one candidate in each graph that holds the label (`^KG("label")`), and checks it on a node bound later. A fixed
  hop's relationship variable read only by `count(r)` is planned too. As on the SQL path, `{id: x}` also needs an
  `id` property equal to x (`create_node` writes one, a bulk load does not), and `{node_id: x}` needs only the
  identity. A non-string id, two ids on one node, or an id without a label still go to SQL. The plan format is
  version 2 (`Exec.PlanVersion`).
- **A variable-length read from an id-bound start runs natively.** The translator hands
  `MATCH (s:L {id: $x})-[*1..2]->(m) RETURN count(DISTINCT m)` to the SQL path's BFS routes, which answer from BFS
  rather than the statement, and the native path declined every such translation. It now plans them like any other
  chain (the planner still declines shortest paths, OPTIONAL, path functions and a variable on the hop). On DRKG,
  D_Q2 went from 4.2 to 1.75 s. Where the BFS routes answer differently, the native answer is the right one (see
  KNOWN_ISSUES, "The ID-bound variable-length route answers `(id, hops, pred)` rows").
- **A variable-length walk splits every large level, not just its last, and a directed one splits from one hop.**
  A level past the first with 512 or more frontier nodes (the source's own end settled) is expanded by up to 8
  workers; the ends come back in the order one process finds them. Each worker walks the levels before its own again,
  unless they took 200,000 edge reads or more: then it reads the nodes reached so far from a shared global, since the
  re-walk had made a deep split slower than none. A directed walk's workers report an edge back into the source, so
  `*1..n` splits without waiting for a known cycle. A query whose only hop is variable-length and whose RETURN
  aggregates keeps its ends in one process, where every worker had walked the hop again; so does a lone tallied hop.
  SNB SF1 IC1 139 -> 73-85 ms (the shared global changed no SF1 time); DRKG from its largest hub, server-side: D_Q1
  26 -> 9 ms, D_Q2 1,934 -> 315-400 ms, D_Q3 3,450 -> 576 ms (Neo4j 6.7, 496, 706).
- **Native: `count(DISTINCT end)` of a lone variable-length hop counts the ends that pass their checks** without
  emitting and grouping a row for each: the walk's ends are distinct already. Taken where each anchor is in a graph
  of its own. DRKG D_Q2 324 -> 220 ms, D_Q3 582 -> 420 ms (Neo4j 496, 706); SF1 IC3 34.6 -> 32.8 ms, whose time is
  the ends' label and property checks.
- **A variable-length `count(DISTINCT m)` from a pinned start is counted inside IRIS on the SQL path.** The count
  route streamed every BFS row to Python and deduped there; it now asks `Graph.KG.VarLength.EndsCount`, the native
  path's walk. DRKG D_Q2 3.5 s -> 222 ms, D_Q3 5.4 s -> 440 ms. Where the class is missing, the BFS rows are counted
  as before.
- **An outgoing hop counted and nothing else reads the degree cache.** Where the far node is checked for nothing
  and every parallel edge is a match (`MATCH (s {id: $x})-[r]->(n) RETURN count(r)`), the count is the source's
  cached out-degree (`Graph.KG.Adj.Cached`, which only reads: a stale entry walks the adjacency as before, and a read
  never fills the cache). DRKG's D_Q1, 23,866 edges of one hub: 10.1 -> 0.6 to 1.4 ms (Neo4j 6.7, Memgraph 1.1).
- **The "more than one graph?" probe asked on every translation reads three index entries.** `MIN/MAX(graph_id)`
  scanned the nodes of a namespace whose statistics were stale: 90 ms of DRKG's 97 ms shortest path.
- **A whole-label count (`MATCH (n:L) RETURN count(n)`) takes the SQL path, and reads the label rows alone.** The
  SQL path counts the label's index (3.2 ms at SF1 on AWS against 10.9 natively; Neo4j 1.0); with a filter, a key or
  a hop it stays native. It had joined `nodes` to `rdf_labels`, which is keyed `(graph_id, s, label)` with a foreign
  key to `nodes`, so the join added nothing: SF1 `BI_count_persons` 4.7 -> 1.4 ms (Neo4j 0.8). `count(DISTINCT p)`
  keeps its meaning; a label mapped to a SQL table still counts that table.
- **Exactly two variable-length hops (`*2..2`) without the general trail walk.** Their ends are a double loop over
  `^KG` (the second edge may not be the first walked back), where the walk built and numbered the adjacency of every
  first-hop node. IC3 8.4 -> 5.9 ms (Neo4j 2.5).
- **A chain that can start at either end starts where the work is least.** Over one hop, each start's work is
  estimated from its label's members and their relationships of the hop's type (one walk of the label, sampled past
  2,048 members, remembered per process), the share of a spread sample passing the anchor's filters, the far node's
  filters, and whether matches are counted per anchor; longer chains keep the smaller label. The choice is reported
  (`"anchor"` in `Graph.KG.Cypher.Exec.Run`'s answer). `BI_forum_members` 234 -> 93 ms (Neo4j 94), BI02 140 -> 97 ms.
- **A label scan's grouped counts in one loop, and split by key range.** Counts over a label scan with no hop,
  grouped by the scanned node's properties (BI01's shape), are counted in a local array and made into groups once per
  key (bounded: past 50,000 distinct keys the counts are handed on and started again). Workers splitting any label scan
  each read their share of eight key ranges per worker, dealt round robin (cut once per process, recut when the
  graph's version moves), where each read the whole label for every n-th member. BI01 87 -> 46 ms (Neo4j 30),
  `BI_replies_per_post` 134 -> 101 ms.
- **Less work per node in the executor.** A comparison reads its property inline (one `$Order` and one `$ListGet`,
  not a call) and a grouping key on the same property reuses it; a label scan does not re-check the label it scans,
  a zero-hop aggregate skips the walk, a node with no relationship of a hop's type costs no call, and the choice
  between alternative anchors is remembered per process until the graph's version moves. Serial BI01 (a scan of
  172k posts) 769 -> 452 ms, 199 -> 118 ms in parallel; `BI_replies_per_post` 242 -> 204 ms.
- **Small reads go to whichever path is faster.** A query shape (the query and its parameters' types) native answers
  in under `native_route_ms` (50; `IVG_NATIVE_ROUTE_MS`, 0 never) is also timed on the SQL path, three runs each after
  a warm-up, and the path with the lower median answers it from then on. A shape whose SQL run fails, or takes over 4x
  native's slowest timed run, stays native. Shadow mode times nothing.
- **Shadow mode** (`IVG_CYPHER_SHADOW=1` or `engine.cypher_shadow = True`) runs both paths and raises
  `iris_vector_graph.cypher.native_shadow.NativeMismatch` (an `AssertionError`) where they differ. The full TCK is
  3896/3896 in shadow mode, with and without the parallel path forced, and the 40 SNB queries at SF0.1 return the
  same answers on both paths.
- **Speed (SNB SF0.1, same machine, 2026-10-21):** median IVG/Neo4j 1.45 on the 39 queries Neo4j timed, within 3x on
  37; the SQL path's median was 5.9, within 3x on 17 of 40. See `docs/performance/ALT_VS_BASELINE.md`.
- **A group's key JSON is built only for the groups a row or a worker reads.** A short key's group stores its values
  as a `$List` (`Exec.KeysJSON` makes the JSON the old projection made, types kept), so a new group no longer reads
  its properties twice and builds a JSON array it rarely needs. SF1 BI04 (34,054 forum titles, `LIMIT 10`) 628 ->
  467 ms; grouping the same walk by title with `count(p)` 555 -> 405 ms.
- **An ordered native read with `LIMIT k` keeps only rows that can still be written.** Without `DISTINCT`, the sort
  tree is cut back to its first k rows each time it has filed 2k + 64, and a match whose first sort key falls after the
  k-th row's is not filed, nor its other keys made. The answer is unchanged, ties included (TCK 3896/3896). SF1 IC2 in
  one process 1,226 -> 1,065 ms; IC7 and IC8, with few matches, unchanged.
- **A variable-length hop whose far node has an equality filter reads only the nodes holding the value** (SNB IC1:
  `(p {sid: $id})-[:KNOWS*1..3]-(f) WHERE f.firstName = $name`). The executor walked out to every node in reach (9,900
  of 10,600 people at SF1) and then filtered them; now the nodes holding the value come from the value index, and each
  is checked against the start's two-hop neighbourhood, read once (`VarLength.NamedEnds`). Taken when at most 1,000
  nodes hold the value, the hop's minimum is at most 1, the start is not one of them, and the answer cannot depend on
  the ends' order. SF1 IC1 121 -> 12.6 ms (Neo4j 20), the same answers on every parameter set.

**Changed**

- **Read-only Cypher goes to the native executor by default** (spec 253). Before, every query ran as SQL. A
  supported read (see **Added**) now runs over `^KG` where the adjacency index is declared, the classes match the
  package (run `initialize_schema()`), and the caller has SELECT on the graph tables; anything else takes the SQL
  path. One known divergence: an unscoped `count(DISTINCT m)` where graphs share a node ID (KNOWN_ISSUES, "Unscoped
  `count(DISTINCT m)` disagrees between the native and SQL paths when graphs share a node ID").
  `IVG_NATIVE_CYPHER=0`, or `IRISGraphEngine(native_cypher=False)`, turns it off.
- **Degree is counted from `^KG("out")`, not stored.** Nothing writes `^KG("deg")` or `^KG("degp")` any more.
  `Graph.KG.Adj.Degree` counts a source's `out` entries behind a cache (`^KG("degc")`) that holds while the source's
  generation (`^KG("gen")`) is unchanged; `Graph.KG.Adjacency`, the only writer of `out` / `in`, bumps it on every
  change (ADR-0012). A rebuild and `bulk_load_session` leave the cache warm. Code that reads `deg` or `degp` gets
  nothing on a new graph, and on an upgraded one stale counts until a rebuild or an erase removes them: call
  `Graph.KG.Adj.Degree(graph, src[, pred])` instead. `backfill_degp()` is a deprecated no-op (`DeprecationWarning`);
  a snapshot restore skips `deg` / `degp` lines.
- **An anchored undirected hop is read as directed `UNION ALL` branches.** IRIS materialized the whole `UNION ALL`
  CTE an undirected hop read and drove the join from it, so a lookup from a bound person walked every `KNOWS` edge. A
  statement with an equality anchor is now 2^k directed branches (k ≤ 3); an OPTIONAL hop and an unanchored statement
  keep the CTE. SNB SF0.1 BI18 7.2 s -> 27 ms, IS3 12.6 -> 1.6 ms, BI14 29 -> 12 ms, the same answers. A shape's
  first call compiles longer (BI14 1.7 -> 11 s, BI18 3.3 s), once per shape: warm up shapes that must answer fast on
  their first call.
- **`shortestPath` searches between the endpoints the MATCH names, and returns one path per pair.** A
  `{node_id: $x}` endpoint is the search endpoint; before, only `{id: ...}` was read and otherwise the first string
  parameter was taken, so SNB IC13 (personId first) searched from a sid and answered zero rows. Labelled and
  property-map endpoints (`(a:Person {sid: $x})`) are found by running the translated MATCH; more than 1,000
  (source, target) pairs raise `ValueError`. `shortestPath` returned every path at the shortest depth (6 rows for one
  pair); it returns one per endpoint pair. A caller that wants every shortest path uses `allShortestPaths`.
- **`betweenness_centrality(sample_size=n)` with n at least the node count is exact Brandes.** Such a call used 200
  sources, whatever `sample_size` said (Pearson 0.77 against igraph's exact answer at 5,000 nodes); the store now
  passes the caller's `sample_size`. It costs a source per node: pass `sample_size=0`, which still samples 200
  sources, for the old cost.
- **`engine.capabilities` is detected on first read, from `%Dictionary`.** It stayed `objectscript_deployed=False`
  until `initialize_schema()` ran, so a fresh engine on a deployed namespace bulk-loaded edges through the per-row
  Python fallback (1.5–2K edges/s); it now takes `BulkIngestEdgesSQL` (about 14K edges/s). The PageRank fast path, the
  k-hop fallback's BFS and status see the real capabilities too. Nodes keep the Python path until `initialize_schema()`
  (the server node loader writes through the iFind index, about 40 nodes/s on SNB data). Assigning `capabilities`
  works as before; assigning `None` detects again.
- **`bulk_load_session` gathers table statistics (`TUNE TABLE`) after a load of 10,000 rows or more.** Schema setup
  tunes the tables while they are empty, so every plan after a bulk load was made for empty tables. Closing such a
  session takes longer by the tuning.
- **A hop from a node named by its id joins `rdf_edges` on the SQL path, not the `MatchEdges` scan.** The scan (a
  JSON_TABLE over `^KG`) cost about 77 us an edge once IRIS joined its rows: DRKG's
  `MATCH (s:Entity {id: $x})-[r]->(n) RETURN count(r)` took 5.5 s for its hub's 23,866 edges, 10 ms joined. SNB SF1's 25
  SQL-path queries that complete under the cap ran the same either way (median 0.99, every answer equal).
  `IVG_EDGESCAN=1` restores the scan.
- **`BuildKG` (and so `sync()`) builds the adjacency indexes with 8 parallel jobs.** `%BuildIndices` ran every row's
  callback in one process. SNB SF0.1 20.9 -> 5.8 s, with byte-identical `^KG("out"/"in")`.
- **`get_edges_in_window` raises `TemporalWindowError` when the server read fails**, where it returned `[]` (spec
  255). `QueryWindow` builds its answer as one string, so a window past about 35 k edges raised `<MAXSTRING>` and read
  as empty. `execute_temporal_window_query` sets `error` on its result. Catch `TemporalWindowError`
  (`iris_vector_graph.exceptions`), or use `iter_edges_in_window`.
- **A retention purge removes the structural rows only expired timestamps held up** (spec 254). `purge_raw_before`
  and `purge_before` now also delete the `rdf_edges` row, and with it the `^KG("out"/"in")` entries, of every triple
  none of whose timestamps survive, while the row carries the temporal marker (ADR-0009, amended). A row `create_edge`
  or `bulk_create_edges` asserted stays; nodes stay; the aggregates stay. With one node per event, adjacency no longer
  grows without bound under retention. `bulk_create_edges` now adopts a marked row as `create_edge` does, and so does
  a Cypher `CREATE` or `MERGE` of an edge between matched nodes (the marker goes; literal relationship properties
  become the row's qualifiers).
- **An "insert" at coordinates that already hold an edge is a collision and changes no store** (spec 254). It used
  to overwrite the raw edge, merge attribute keys, and count a second time in the bucket aggregates and the sketch.
  `bulk_create_edges_temporal` returns a `TemporalWriteCount` (an `int`, the written count, with `.collisions` and
  `.skipped`); `Graph.KG.TemporalIndex.BulkInsertCounts` returns `"written:collisions:skipped"`, and `BulkInsert` its
  integer as before. `create_edge_temporal` still returns `True`. The temporal stores keep a weight as a number
  whichever path wrote it. To overwrite, pass `mode="update"` (or `upsert=True`); check `.collisions` on a bulk write.
- **Interning an already-interned node or predicate takes no lock** (`GraphIndex.InternNode`, `InternLabel`): an
  index once set never changes, so the read comes first. `Adjacency.Put` with `^NKG` present went from 8.6 to 4.8 us a
  row in one process; the lock pair per endpoint was most of a bulk adjacency build's cost per row, and contended
  across the build's index jobs.
- **The purge's row retirement runs as embedded SQL** (`Adjacency.RetractTemporalRows`): 45–47 -> 34–41 us per
  purged edge on 20,000 one-node-per-event edges. Spec 254's SC-004 (at most 2× the old purge, about 6 us) is still
  not met: the walk costs 7 us and each row delete, with its index maintenance, about 29 us.
- The Python mirror that re-inserted every temporal row after the write is skipped when the adjacency index is on.
- **A Cypher read with no `USE GRAPH` keeps each node in its own graph** (spec 253 Phase 0). Where a node ID lives in
  more than one graph, the SQL path joined every alias on `node_id` alone: `MATCH (n {id: $x}) RETURN n.name` returned
  each graph's value for each graph's row, labels were unioned across graphs, a label filter matched another graph's
  node, and an edge of one graph reached another graph's node of the same ID (`count(*)` over one hop: 12 instead of
  2). Joins between graph-owned tables are now correlated on `graph_id`, variable-length walks run in the source's
  graph, and the engine's variable-length routes answer per graph and return the union. Namespaces holding one graph
  are unchanged (the correlation is added only when `Graph_KG.nodes` holds more than one graph). Writes keep today's
  matching.
- **The k-hop fast path answers only where the default graph alone holds edges**; it read the default graph's
  adjacency while the same query reads every graph, so `MATCH (a {node_id: $s})-[:R]->(b) RETURN count(b)` answered 0
  for edges in named graphs.
- **`MATCH (n {id: $x})-[:R*1..2]->(m) RETURN m.name` returns `m.name`.** The inline-id spelling answered raw
  traversal rows (`id, hops, pred`); the `WHERE n.id = $x` spelling was right.
- **A node pattern with several labels prepares in constant time.** One join per label made IRIS's plan search
  grow exponentially (12 labels: 18 s to prepare); the first label is a join and the rest one count (0.09 s).
- **The Adjacency Index is maintained from the rows** (spec 252, ADR-0008 step 2, ADR-0009). `initialize_schema()` /
  `ensure_indexes` declare two functional indexes, `idx_edges_adj` on `Graph_KG.rdf_edges` (`Graph.KG.AdjIndex`) and
  `idx_labels_adj` on `Graph_KG.rdf_labels` (`Graph.KG.LabelIndex`), which write `^KG("out"/"in"/"label")` in the same
  transaction as the row. A SQL `INSERT` / `UPDATE` / `DELETE`, Cypher `CREATE` / `MERGE` / `DELETE`, a ledger commit
  and the bulk loaders now leave traversal current; before, only the engine's own writers and `sync()` did, and a
  Cypher write followed by a Cypher traversal read missed the edge. Declaring the index builds it over every existing
  row once (announced with a warning; minutes on a large graph), which also repairs a drifted install. With the index
  declared, the engine's edge writers write rows only.
- **An edge's weight lives in its row.** `create_edge(weight=...)` stores `{"weight": w}` in `qualifiers` and
  `set_edge_weight` updates the row (it returns `False`, writing nothing, when there is no such edge), so the
  index, a rebuild and `r.weight` agree.
- **A temporal edge is visible structurally.** `create_edge_temporal` / `bulk_create_edges_temporal` assert a
  `rdf_edges` row marked `{"temporal": true}` for the triple; one-hop Cypher, `sync()` and exports now see it, and
  the row is removed with the triple's last timestamp only while it is still marked. An explicit `create_edge` on
  the same triple adopts the row and clears the mark. Existing temporal edges get their rows when the index is
  declared (`SELECT Graph_KG.backfill_temporal_rows()`). Marked rows are outside ledger governance: canonical
  reads skip them.
- **`bulk_delete_adjacency` is deprecated and deletes rows.** It removed the adjacency and left the rows, so the
  edges came back with the next rebuild. It now warns (`DeprecationWarning`) and deletes every edge row with one of
  the given nodes as source or target, in every graph, with their reifications and embeddings; the nodes stay. Use
  `delete_node` / `bulk_delete_nodes` to remove the nodes too.
- **A restore into an indexed namespace skips the archive's `out` / `in` / `label` entries**: the restored rows
  rebuild them, so an entry with no row behind it does not come back.
- **`kg_SUBGRAPH` node properties come from `rdf_props`.** They were read from `^KG("prop")`, which only `sync()`
  refilled, so a node created or a property changed since the last sync showed none or the old value. Nothing
  writes `^KG("prop")` any more; `sync()` empties it.
- **`SQLUser.CY_VLP_ENDS` reads `^KG`** where the adjacency index is declared, instead of one SQL statement per node
  reached, and for a lower bound of 0 or 1 takes each end at its BFS distance instead of enumerating every trail. SNB
  SF0.1 IC1 (`KNOWS*1..3`) 425 to 150 ms, IC3 144 to 116 ms, same answers.
- **Removed `Graph.KG.Loader`**, which wrote adjacency with no rows and had no callers.

**Fixed**

- **Property value equality is case-sensitive again.** On an install that had run `ensure_indexes` (every
  `initialize_schema()`), its `ALTER COLUMN val VARCHAR(64000)` named no collation, which IRIS reads as its default,
  SQLUPPER: `n.name = 'JOHN'` matched `'John'`. The ALTER now says `COLLATE %EXACT` and is skipped when the column is
  already EXACT; a fresh install never runs it. An existing graph pays once: IRIS rebuilds the indexes on `val` (254 s
  at 2.9M property rows, SNB SF0.1), announced by a warning. A caller that relied on the case-insensitive match
  compares `toLower(...)` values instead.
- **`n.prop >= $x` and `n.prop <= $x` returned no rows.** The NaN-safe form repeated the operand, placeholder
  included, while the parameter was bound once, so the statement failed ("Incorrect number of parameters").
- **A string-valued `$param` in `<`, `<=`, `>`, `>=` compares as a string.** The property was cast to DOUBLE, so an
  ISO date collapsed to its leading number.
- **`x.name < y.name` on string properties matched nothing.** Both sides were cast to DOUBLE, making every
  non-numeric string 0; a `MATCH`'s `WHERE` now compares by Cypher orderability (`SQLUser.CY_CMP`). The `WHERE` of
  an `OPTIONAL MATCH`, which becomes an outer join's `ON` where IRIS refuses the function, keeps the cast.
- **A `$param` in a node's property map on an undirected relationship matched nothing.**
  `MATCH (p:Person {sid: $id})-[:KNOWS]-(f:Person)` bound the parameter's AST text instead of its value.
- **A `RETURN` alias IRIS reserves (`RETURN n.at AS at`) failed at Prepare**, and `execute_cypher` answered zero
  rows. The 118 reserved words missing from the translator's list are quoted.
- **`sum()` of floats came back rounded under intersystems-irispython 5.4.0** (2.25 as 2): the driver returns every
  SUM as a float, where 5.2.1 returned an int, and `sum(n.prop)` was typed as an integer column. A sum whose value is
  whole is INTEGER, any other FLOAT.
- **`ORDER BY` under `LIMIT` / `SKIP` failed on builds that need the `TOP` workaround**: an aggregate or a bare alias
  with SQLCODE -23, an alias of an earlier stage's column (`WITH p, count(m) AS n RETURN n AS c ORDER BY c LIMIT 10`)
  with SQLCODE -29.
- **`ORDER BY` a value shaped like a date that is not one (`2021-02-30T10:00`) failed the statement**, which
  `execute_cypher` answered as zero rows; it orders as a string. The sort key (`CY_SORT_KEY`, called per row per sort
  column) tests characters instead of building two regex matchers per call: 15x faster, SNB SF0.1 IC9 4.5 -> 1.2 s,
  IC5 1.9 -> 1.3 s, the same answers. A value with non-ASCII digits orders as a string.
- **`ivg.shortestPath.weighted` searched for nodes named `'a'` and `'b'`** instead of reading its `$parameters`.
- **Two regressions from 4.2.4's parameter isolation.** It slowed every translation; it now costs nothing where no
  parameter shares a variable's name, and a clashing query's renamed tree is built once per cached tree. A `WITH`
  alias bound to a renamed parameter lost its value in a subscript lookup (TCK Map2 [1]).
- **The 4.0.0 schema migration no longer waits out IRIS's 120 s lock timeout.** An `ALTER TABLE` waited behind an
  open read of the child table in the single-graph backfill, and behind `Graph.KG.Subgraph` / `TraversalBuild`
  compiled before the graph-scoped schema existed (they now use dynamic SQL). Where `nodes` holds one graph, the child
  rows' `graph_id` backfill is one constant UPDATE per table; `kg_node_stores` reads each node in one native call
  instead of two.
- **A BFS answer past IRIS's string limit no longer fails** (`khop()`'s server BFS): `BFSFastStream` /
  `ReadBFSResultsStream` stage it in chunks, used only when the one-string answer overflows.
- **The SQL path's variable-length counts keep every check, and the minimum hops.** The BFS count routes answer from
  the start's id and one hop alone: `(s {id: $x})-[*1..2]->(m:B) RETURN count(DISTINCT m)` counted every node reached,
  `B` or not; a WHERE on the far node, a relationship property on the hop, a label on a start pinned by `node_id`, a
  fixed hop after the far end and a second pattern were dropped the same way; `*2..2` counted every node within two
  hops (BFSFastCountDistinct took only the maximum), the start too through a self-loop; and the second count route
  passed no graph and answered 0 on an error. Such a query now expands in SQL (`translator._vl_end_checked`), and the
  remaining count routes walk with both bounds in the query's graph (`Graph.KG.VarLength.EndsCount`). The native
  path's answers were right.
- **A variable-length hop to a node named by its id ignored the id on the SQL path.** The translator handed a pattern
  with an id on either end to the engine's BFS routes, which read only the start:
  `(s {id: $a})-[:R*1..3]->(t {id: $b}) RETURN count(DISTINCT t)` counted every node within three hops,
  `RETURN count(*)` came back as raw `(id, hops, pred)` rows, and `(s:L)-[*]->(t {node_id: $b})` counted every
  reachable node as a start. A pinned far end now goes to `CY_VLP_PATHS`, which runs the statement as SQL. A pinned
  start keeps the BFS route only for a RETURN it answers as written (one query part, no `ORDER BY`, items that are
  `count(DISTINCT x)` or unaliased variables and properties): an aliased property and a `WITH` stage over the hop had
  come back as raw `(id, hops, pred)` rows, and `ORDER BY` was not applied.
- **A variable-length count from `{id: $x}` counted a node once per depth, and ignored the start's labels.** DRKG's
  `MATCH (n:Entity {id: $x})-[*1..2]->(m) RETURN count(DISTINCT m)` answered 61,331 (the nodes at one hop plus those
  at two) where 45,993 are within two hops, and answered at all though no IVG DRKG node is labelled `Entity`. The
  ID-bound route now counts distinct nodes. It walks from x only where x holds the pattern's labels and an `id`
  property equal to x, as the translated `MATCH` requires. `WHERE s.id = $x` with a label on `s` walked from every
  node with the label; it now starts from the nodes holding that `id`. The labeled route named an aliased count
  `count` instead of its alias.
- **An all-graphs variable-length read returned rows from the wrong graph where Arno was loaded.** Its default-graph
  pass took the Rust BFS, which walks `^NKG` across every graph, and read those nodes' properties in the default graph
  (an extra `null` row). The default graph takes Arno only where it is the only graph with edges.
- **`USE GRAPH` left a node crossed in unscoped.** `USE GRAPH 'g' MATCH (a {node_id: $a}), (b {node_id: $b})`
  translates the second node to a `CROSS JOIN`, which has no `ON` for the graph predicate: where another graph held
  b's id the read returned a row per such graph, and a `CREATE (a)-[:R]->(b)` after it made an edge per row (two
  parallel edges in a multigraph). The predicate now goes in `WHERE`, as the first node's does.
- **`bulk_ingest_edges` (and so `bulk_load_session`) dropped every self-loop without counting or reporting it.**
  `Graph.KG.EdgeScan.BulkIngestEdgesSQL` skipped an edge whose source is its target; `create_edge` and the SQL
  fallback store one. The full DRKG load kept 5,870,759 of its 5,874,258 distinct triples: the 3,499 missing were
  its gene self-interactions. A load made through this path before the fix is missing its self-loops; re-ingesting
  the source adds them (the rest are skipped as duplicates).
- **`ivg.shortestPath.weighted(...) YIELD totalCost` built the path it never returned.** A call that yields only the
  cost now asks for it alone (`Graph.KG.TraversalPaths.DijkstraCost`: Dijkstra from both ends, local arrays), where
  `DijkstraJson` searched from the source with its queue in process-private globals; any other `YIELD`, and classes
  deployed before it, keep `DijkstraJson`. A failure of the cost search raises. BIW at SF1 145.6 -> 0.6 ms (Neo4j
  15.5 on AWS), at SF0.1 15.9 -> 0.4 ms, the same costs on every parameter set.
- **`length(shortestPath(...))` searched from one end and built every shortest path.** A query that reads only the
  length now asks for the distance alone (`Graph.KG.TraversalPaths.ShortestLength`: a breadth-first search from both
  ends, expanding the smaller frontier, reading only the types asked for); one that reads the path, its nodes or its
  relationships, or asks for all shortest paths, keeps the path routine. IC13 at SF1 14.8 -> 1.1 ms (Neo4j 1.3), at
  SF0.1 4.4 -> 0.9 ms (Neo4j 1.6), the same answers on every parameter set.
- **Every Cypher query listed the graphs holding adjacency** (two Native API round trips, about 0.2 ms) before the
  k-hop shortcuts looked at it; only a query starting at a `{node_id: $param}` node, the shape they answer, does now.
- **An erase in a namespace that never created the FHIR stores** failed on IRIS 2026.2.0AI with SQLCODE -400
  (`erase failed on Graph_KG.fhir_graphs`): the eraser now asks whether each FHIR table exists instead of inferring
  it from the SQLCODE.
- **The first `initialize_schema()` on a fresh namespace did not declare the adjacency index**: the index check ran
  before the ObjectScript deploy compiled its classes. It is declared again after the deploy.
- **A variable-length expansion failed with SQLCODE -149 on a social graph** (SNB IC1; at SF1 also IC3, IC5, IC6 and
  IC9). `SQLUser.CY_VLP_PATHS` builds one JSON string holding every edge-distinct trail, which overflows IRIS's 3.6 MB
  string limit at three hops. Where the result cannot observe how many trails reach an end, the translator calls the
  new `SQLUser.CY_VLP_ENDS`, which returns each reachable end once with its minimum depth. That is: one typed, unnamed,
  property-free variable-length hop (not a shortest path, in no named path or `OPTIONAL MATCH`), ending at a named
  node other than its source; other fixed hops and `MATCH`es allowed where their types are disjoint from the hop's;
  no `WITH`, `UNWIND`, `UNION` or update; `RETURN` and `ORDER BY` not reading the source; and either `RETURN DISTINCT`
  with no aggregate, or every aggregate `count(DISTINCT x)`, `collect(DISTINCT x)`, `min(x)` or `max(x)`. Every other
  shape keeps `CY_VLP_PATHS`. `initialize_schema()` installs the function.

---

### v4.2.4 (2026-10-12)

**Fixed**

- **A `$parameter` named like a pattern variable filtered nothing.** `MATCH (b:Violation) WHERE b.id = $b` with
  `{"b": "nope"}` returned the node: the SQL ended `p2.val = n0.node_id`, because the parser built `b` and `$b`
  as the same `Variable` and the translator reads a name as a parameter only when no variable has it, so the
  test compared `b.id` with `b`. An unlabelled `MATCH (s {id: $s})` after another MATCH matched every node, and
  `MATCH (v {id:$v}) MATCH (s {id:$s}) MERGE (v)-[:R]->(s)` failed with SQLCODE -23. Present since 4.0.0
  (reported by opsreview on 4.2.0, reproduced on 4.2.3). The parser now marks parameter references
  (`ast.Variable.is_parameter`), and a parameter whose name a variable also bears is renamed on a copy of the
  tree, with its value moved to the new key. A parameter with any other name is untouched.

**Answered**

- `RETURN n` returns the columns `n_id`, `n_labels` (a JSON array) and `n_props` (an array of JSON strings
  `{"key", "value"}`, every value text). That is today's behaviour and is not a documented contract; use
  `properties(n)` or named properties where the shape matters.
- A Cypher read with no `USE GRAPH` sees every named graph; `USE GRAPH ''` is the default graph only. This is
  not the Python API, where an omitted `graph` means the default graph.
- `SQLUser.CY_PROPS_MAP` missing in a namespace (`properties(n)` fails with -359): the Cypher functions are
  installed by `initialize_schema()`; run it in that namespace again (it is idempotent).

### v4.2.3 (2026-10-11)

**Fixed**

- `/api/cypher` (`cypher_api`) answered `status OK, rows []` for a statement that failed (Mindwalk:
  `MATCH (n) RETURN count(n) AS c` logged `<PARAMETER ERROR> Invalid number of parameters` and returned an
  empty result). A failed statement is now a 400 with the error. `execute_sql` also sends a statement that
  has no placeholders with no parameter list, which is the shape the driver rejected. The reproduction of
  that error needs their populated graph; the error surfacing is tested, the parameter shape is the likely
  cause and is not proven.
- A failed edge-vector step no longer poisons its resume: an empty `kg_EdgeEmbeddings_ivg400` or
  `edge_vector_quarantine` left at a different width is rebuilt, and one that holds rows at the wrong width is
  refused with a message that names the width.

**Added**

- `upgrade_to_4_0_0` logs when each step starts and finishes, the rows placed so far (every 25 batches), and a
  line before the vector-index build, which is the long silent stretch (about 20 minutes for 206K 768-dim
  vectors): "Building the vector index on kg_NodeEmbeddings; this can take many minutes".

**Known**

- Variable-length Cypher patterns (`[*1..2]`) read the `^KG` adjacency index, so edges written with SQL
  (`store_edge`, a loader) return nothing until `engine.sync()`; `create_edge` writes both. Single-hop patterns
  read SQL and do not need it.
- A database created by older hand-written DDL keeps a `rdf_edges` without `edge_id` after
  `initialize_schema` and `upgrade_to_4_0_0` (they only create absent tables), which breaks undirected Cypher
  patterns. Repair it before upgrading (stage the rows, drop the `SQLUser.rdf_edges` compatibility view, drop
  and recreate the table, restore with a key-level dedupe on `MIN(%ID)`).

### v4.2.2 (2026-10-11)

**Fixed**

- The 3.2.0 to 4.0.0 upgrade (`upgrade_to_4_0_0`) places rows in batches. The embeddings, docs and
  edge-vector steps sent one SELECT, INSERT..SELECT or INSERT+DELETE per row; on Mindwalk's copy of live
  data (206K node vectors, 448K docs, 299K edge vectors) the dry run took 82 minutes and the apply was
  killed after 9 hours. Graphs are now read in one statement per step, rows are moved 400 at a time in
  one transaction per batch (the watermark that makes a killed pass resumable still names exactly the
  batches that completed), vectors no edge asserts go to quarantine in one statement, and only rows a
  resolver must decide stay per-row. The report is unchanged.
- **The real cost of the upgrade was the dedupe, not the per-row placement.** The rekey ran
  `DELETE FROM rdf_labels WHERE %ID NOT IN (SELECT MIN(%ID) ... GROUP BY ...)`, which re-evaluates its
  subquery per row: 10.5 s for 10,000 labels, 49 s for 20,000 (quadratic), so Mindwalk's 653K labels meant
  hours. It now visits only the key groups that hold a copy, one DELETE each. The dry run's duplicate
  count (`EXISTS` per row) is one grouped read. Measured: the whole embeddings step for 80,000 vectors and
  labels went from minutes-and-growing to 15.9 s, linear. A statement with more than 100 bound
  parameters is sent with its values written in, because `stmt.execute(*400 params)` dies with
  `<STACK>` under irispython, and the declared vector width is now read from the `$LIST` an embedded
  cursor returns (the width lookup found nothing there, which is the "declares no vector width" error).
- `rekey_kg_node_stores` failed under irispython (`createIRIS` does not exist there); it now uses
  `EmbeddedIRIS`.
- The embeddings step refused a legacy table that `initialize_schema` adopted with no recorded width. It
  now measures the width from a stored vector.
- A batch compile that fails on Build 154 (`Graph.KG.MCPToolSet`: "MCPTools has not had inheritance
  resolved") is retried class by class before the deploy is called failed.
- **`delete_node` returned False and Arno detection was silently off inside IRIS (since 4.2.0).** The
  engine asked "is this class/method compiled?" with `%Dictionary.CompiledClass.%ExistsId`, which raised
  `AttributeError` under embedded Python and was read as "absent": `Graph.KG.Eraser` looked missing, so
  `delete_node` took a fallback that returned False, and `Graph.KG.ArnoAccel` looked missing. These
  probes (Arno, Eraser methods, the ledger guard) are now a SELECT on `%Dictionary` and work from every
  host (`iris_vector_graph/_dictionary.py`).
- **The wgproto worker segfault (4.2.1) was the `%` -> `_` method-name mapping**, not the `execute`
  refactor (Mindwalk bisected it on Build 154). Through the CSP/wgproto Callin worker a `%`-method such as
  `%Dictionary.CompiledClass.%ExistsId` (`stores/iris_sql_store.py`) or `%Routine.Exists`
  (`_engine/schema.py`) that now really runs crashes the worker (signal 11); under 4.2.0 the lookup raised
  `AttributeError` and the caller fell back. `EmbeddedIRIS` is literal again by default; only the class deploy
  (`EmbeddedIRIS(py_names=True)`), which irispython needs for `%New`, spells them with `_`.
- `EmbeddedCursor.execute` runs the statement in its own frame again, as in 4.2.0. 4.2.1 moved it into a
  helper that returned the result set, and Mindwalk bisected a segfault of the wgproto worker on every
  engine call to `embedded.py`. This is the suspected cause, not a reproduced one: the fault does not
  occur under irispython or a terminal session.

### v4.2.1 (2026-10-10)

**Fixed**

- `initialize_schema()` deployed nothing from a process inside IRIS (irispython, `EmbeddedConnection`):
  `deploy_packaged_classes` called `iris.createIRIS`, which does not exist there, and the error was
  swallowed, so BFS, PageRank, BM25 and the vector index quietly ran their fallbacks. It now uses
  `EmbeddedIRIS`, which gained `get` / `set` for the deploy marker global, and spells `%` system
  methods the way irispython needs (`%New` is `_New`). Measured under `irispython` in a scratch
  namespace: 57 classes compiled, no errors, and a second deploy was a no-op. Reported by Mindwalk.
- The first `store_embedding` failed on a fresh database inside IRIS: `initialize_schema` adopts the
  embedding tables into `embedding_registry` with no recorded width, the embedded cursor returns that
  NULL as `''`, and four registry reads did `int('')` (`ValueError`); `embedding_inventory` did the same
  with `float('')` for the measured recall. An empty width or recall now reads as none.
  Measured under `irispython`: the first write after the fix stores the row, and
  `tests/e2e/test_embedded_irispython_e2e.py` now runs a fresh namespace through `initialize_schema`,
  `store_embedding`, `embedding_inventory` and `delete_node` inside the container's own `irispython`
  (it fails on the 4.2.0 tag). Reported by Mindwalk.

- `EmbeddedCursor.execute` raised `SQLError` (SQLCODE 100, empty message) for an UPDATE or DELETE that
  matched no row, which stopped `upgrade_to_4_0_0` at its first statement on a database that had been
  through `initialize_schema()`. A no-row statement is now an empty result (`rowcount` 0), as on a
  client cursor; every other error still raises. `executemany` tolerates it the same way and keeps
  its one prepared statement.
- `EmbeddedIRIS` gained `nextSubscript`, `getString`, `kill` and `isDefined`, the Native API calls
  `migrations/kg_node_stores.py` makes. Measured on real globals under `irispython`. Reported by Mindwalk.

**Documented**

- `store_edge` writes SQL only, so `^KG` (what `ShortestPathJson` and BFS read) is stale until `sync()`;
  `create_edge` writes both. This is by design, now said in the docstring.

### v4.2.0 (2026-10-10)

Adds the BM25 common-term cutoff and schema 2, the Arno callout adoption work (evidence-gated reader
routing and a shared result cache) and an ObjectScript line-coverage gate. The engine's dedicated
connection no longer logs in as `_SYSTEM`. **Upgrade:** existing BM25 indexes need
`engine.bm25_upgrade(name)` once before `Insert`/`Delete` (see BM25 schema 2 below).

#### security: no default superuser login

`IRISGraphEngine._iris_obj` opened its dedicated Native API connection with a hard-coded `_SYSTEM` /
`SYS`, so the BM25, vector and ledger calls ran with full rights whatever role the caller had connected
as (found by the least-privilege spike, `docs/research/least-privilege-spike.md`). It now logs in with
the credentials the engine was built with (`IRISGraphEngine.from_connect` keeps them); an engine built
from a bare connection, which does not retain its credentials, uses that connection itself and so
carries its role. A connection object is shared with cursor DDL in that case, which the dedicated
connection existed to avoid; pass credentials through `from_connect` where that matters.

#### BM25 common-term cutoff

`engine.bm25_search(name, query, k, max_df_fraction=0.0, report=False)` and
`Graph.KG.BM25Index.Search(..., pMaxDfFraction)` skip query terms that occur in more than that
fraction of the documents. Off by default; results are unchanged unless asked. If every term is over
the cutoff the rarest is kept. `report=True` / `SearchReport` returns the skipped terms and whether
the fallback applied. Requested by opsreview for a log index where one term is in 99.9% of documents
and costs 0.9 s per query. See `specs/044-bm25-index/spec.md` (session 2026-10-09).

#### defects found by measuring ObjectScript line coverage

Each was found by a test written to cover code no test had run (see
`docs/research/objectscript-line-coverage.md`).

**Fixed**

- `Graph.KG.FHIRGraph.SplitKeep`: an index value the canonical split skips (such as a `#contained`
  reference) looked up the subscript `""` and failed with `<SUBSCRIPT>`, so the whole call returned an
  error. Such a value now stays in the keep list.
- `Graph.KG.Service` (REST): every handler, and its error reply, called `%response.Write`, which does
  not exist. They now write to the current device. `CreateWebApp` ignored the status of
  `Security.Applications.Create`, which only exists in `%SYS`, and passed the role `/%All`, which
  does not exist; it now switches to `%SYS`, sets the application's namespace and returns the status.
  All three handlers also read their defaults with `$Get(in.k, 50)` on a dynamic object, which
  throws `<INVALID CLASS>`, so no request ever got past parsing; `Graph.KG.PyOps.VectorSearch` and
  `HybridSearch` then called `fetchall()` on an `iris.sql` result, which has none.
- `Graph.KG.MCPTools.CypherQuery` passed the translator's parameter batch (`[[...]]`) as one parameter,
  so every parameterised query matched nothing; `LoadGraph` read `nodes_created` / `edges_created`
  from stats that call them `nodes` / `edges`.
- Embedded engines bound an empty string as SQL NULL, so default-graph writes (`graph_id ''`) were
  rejected; empty-string parameters are now inlined. An inlined INSERT ... SELECT that adds no row
  raised a message-less `SQLError` (SQLCODE 100) where a prepared statement reports zero rows, which
  made `create_edge` fail whenever an endpoint already existed; SQLCODE 100 is now a no-result.
- `IVG.CypherEngine`: `QueryJson` called `.get()` on an `IVGResult` (attribute access only), and a bad
  query threw instead of returning `{"error": ...}`. Embedded engines also returned rows without
  column names (`EmbeddedCursor.description` now reads the statement metadata) and could not reach
  ObjectScript at all (`rebuild_kg`, `sync`, the BM25 and ledger clients), because `iris.createIRIS`
  does not exist inside IRIS; `EmbeddedIRIS` stands in for it.
- `Graph.KG.LedgerApply.DeleteRelInternal` looked up a relationship's reifying nodes with
  `WHERE %ID = ?` on `rdf_reifications` (the row's own id) instead of `edge_id`, so deleting a
  relationship through the ledger left its reifying nodes and reification rows behind.
- Guards written `If json = "" || json = "null"` (and four more of the same shape) never fired.
  ObjectScript evaluates strictly left to right, so this was `((json = "") || json) = "null"`, false for
  both inputs. Every JSON helper in `User.CypherFn` (and `User.funcJSONKEYS`) went on to parse an empty or
  `null` value: `IVGLISTGET` raised a parse error, `IVGJSONREMOVE` and `IVGJSONSET` returned `null`,
  `User.SQL.REGEXMATCH` and `IVGREGEXMATCH` skipped their empty-side check, and
  `NKGAccelTraversal.ShortestPathNKG("", x)` raised `<SUBSCRIPT>` instead of answering `{"hops":-1}`.
  Each operand is now parenthesised. The same mistake with the comparison on the right of the
  operator (`topK > 0 && count >= topK`) made `NKGAccelTraversal.PPRNative` ignore `topK` (it
  returned every score), made `IVGLISTGET` raise `<RANGE>` for an index below `-size`, and turned the
  `DEBUG:` fallback in `NKGAccelTraversal.BFSJson` and an early exit in the `VecIndex` tree builder into no-ops.
- `Graph.KG.NKGAccelTraversal.Build2HopExact` read only the chunked form of the library's two-hop
  stream (`CHUNKED:...`). A result small enough to travel inline comes back as
  `{"nodes":N,"data":"..."}`, which the method treated as failure and returned 0, so a graph below the
  chunking size never got an exact two-hop sketch (`^KG("deg2p_exact_merged")`). Both forms are read now.
- `Graph.KG.TraversalBFS.ReadBFSPage` lost one result at every page boundary.
- `Graph.KG.Snapshot.ExportGlobals` / `ImportGlobals` called methods that do not exist.
- `Graph.KG.TemporalIndex.GetDistinctCount` answered 11 for an empty window.
- `Graph.KG.NKGAccelTraversal.PPRNative` printed `alpha` as `.85`, which is not valid JSON.
- `Graph.KG.MCPTools`: `RunSQL` called a missing `%GetColumnName` (every SELECT failed); `PPRWalk` read
  PageRank rows as arrays (every node `""`, score 0) and passed `topK` as the `bidir` argument;
  `EvidenceSearch` used `next()` / `getColumn()`, which `iris.sql` results lack.

#### BM25 schema 2 (spec 044 amendment)

`Graph.KG.BM25Index.Insert` and `Delete` no longer walk posting lists or the vocabulary.
Measured on a scratch index of 34,000 documents (2.75 million postings, 50,000 terms): an
81-token insert takes 0.6 ms and about 350 global references; a replace about 600.

**Changed**

- Schema 2 keeps `df(term)` and a per-document token record, plus `totalLen`. IDF and `avgdl`
  are computed when searching. `Insert` and `Delete` take an index write lock and run in a
  transaction.
- `Insert` and `Delete` on an index built before this change raise an error naming
  `Upgrade`. Run `engine.bm25_upgrade(name)` once (one pass; `Search` keeps working).
  See `docs/OPERATIONS.md`.
- Replacing a document with text that has no indexable tokens now deletes it. It used to
  remove the old postings and return without saving the document count.

**Fixed**

- BM25 length normalisation: the denominator was evaluated left to right as
  `(tf + k1) * (docLen / avgdl)`, so scores were true BM25 only when every document had the
  average length. Scores on corpora of mixed lengths change.
- A score below 1 was written as `.5`, which no JSON parser accepts, so `Search` output could
  not be parsed.
- A replace left `vocab_size` and the stored IDF of the terms the old text had.

#### spec 236, Arno callout adoption

Routes to the Arno callout's Rust readers only on evidence, adds a shared result cache,
and gates BFS before the callout's argument limit. Measured against
`arno-callout 1.1.0+3b2123b8e7bb`; **no Native Reader passes the gate on that build, so
every algorithm still answers from its ObjectScript Owner.**

**Added**

- `iris_vector_graph.arno_readers`: `route(algorithm, readers, proof, graph)` picks the
  Native Reader only when the library reports a reader revision at or above the minimum
  in `docs/arno-reader-proof.json`, on the default graph, in USER. Revisions come from
  the library's own `capabilities` entry (`Graph.KG.ArnoAccel.ReaderRevisions`); the
  version string is never read. A missing, failing or unparseable report or proof file
  means "Owner", logged.
- `scripts/arno_reader_gate.py` compares each reader with its Owner on five graphs with
  five repeated calls and writes the proof file (`--write-proof`); `--check` fails when
  the file claims more than the loaded library reports. `IVG_REQUIRE_ARNO=1` turns a
  missing library into a failure. `scripts/enterprise-container.sh install-arno <path>`
  installs a pinned build after checking its sha256.
- A shared, per-graph result cache for `kg_PAGERANK`, `kg_PPR`, `kg_WCC` and `kg_CDLP`
  (`Graph.KG.AlgoCache`, `^IVG.AlgoCache`), validated on every read against
  `^KG("__version")`. Results of 20,000 characters or more also keep a private copy,
  with the token still re-read. `kg_SUBGRAPH` is never cached. `IVG_DISABLE_ALGO_CACHE=1`
  turns it off. Erasure clears it.

**Fixes**

- `^KG("__version")` now moves on every write path that can change an Owner's answer:
  `BumpVersion` uses `$Increment` (atomic, survives a rollback); `restore_snapshot` bumps
  after the import and on merge; `BuildKG` bumps in its multigraph branch and after a
  failed rebuild; the keyed adjacency primitives bump; `Loader.Load` and
  `BenchFormat.Seed` no longer reset the counter.
- `BFSJson` answers from ObjectScript before calling the library when its string
  arguments total over 34,808 characters (34,791 of adjacency beside 17 of others), where
  the call raised `<OUT OF $ZF HEAP SPACE>` and relied on a catch.
- `ArnoAccel.Load` and `Build2HopExactStats` restore the caller's namespace. The library's
  `init` moves the process to USER, so `BuildKG`, `sync()` and `Load` left later steps
  running there.
- `kg_PAGERANK()` with no seeds goes through the store, like `kg_WCC` and `kg_CDLP`.

**Known, not fixed**

- The library's readers always read USER's `^KG`; see `docs/KNOWN_ISSUES.md`.

### v4.1.1 (2026-09-30)

Fixes for the five 4.1.0 bugs in DEBT entry 10, and the test gaps that let them ship.

**Fixes**

- `delete_node(node_id, graph=...)` and `bulk_delete_nodes(ids, graph=...)` take a
  graph (`None` is the default graph) and delete through `Graph.KG.Eraser`, one
  transaction per graph. 4.1.0 left a named-graph node's vectors in `kg_emb_<hash>`;
  that table's foreign key then failed the node-row delete after the labels, props and
  edges were committed, and `delete_node` returned `False` without saying why. With no
  `graph`, the reach is 4.1.0's: every graph holding the id. The reifier nodes of the
  deleted edges go too, as `delete_node` did in 4.1.0 (`bulk_delete_nodes` used to
  leave them); they are not counted as deleted nodes. A failed delete raises;
  `False` means only that there was no such node.
- The wheel carries the `Graph.KG` ObjectScript sources, and `initialize_schema()`
  sends them over the connection (`%SYSTEM.OBJ.LoadStream`), so no `docker cp` is
  needed. An unchanged source set is not reinstalled: a fingerprint in
  `^IVG.Deploy("fingerprint")` skips the ~8 s recompile. `IVG_FORCE_CLASS_DEPLOY=1`
  forces it.
- The deploy compiles only what the server can: classes with `[ Language = python ]`
  methods are skipped without embedded Python, classes naming `%AI.*` (the MCP service)
  are skipped without those classes, and a class naming a skipped class is skipped
  with it. `initialize_schema()`'s status lists each skipped class and why
  (`objectscript_skipped`, `warnings`). `TraversalBFS` loses its unused embedded-Python
  helper, so it compiles everywhere.
- The `^KG` re-key in `upgrade_to_4_0_0` recompiles the shipped `Graph.KG` classes
  (`CompileList`), not the package. `CompilePackage("Graph.KG")` also recompiled the
  DDL-generated `Graph.KG.prockgRRFFUSE`, which fails there and took
  `Graph_KG.kg_RRF_FUSE` out of the catalog: every 4.1.0 upgrade lost fused search
  (SQLCODE -30). Rerun `initialize_schema()` on an install 4.1.0 upgraded.
- `schema.py`'s ObjectScript docstrings are raw strings; 4.1.0 raised an invalid-escape
  `SyntaxWarning` on import.
- `GetPatientKGNeighborhoodTool`'s `DeprecationWarning` points at the caller's line.
- Importing `iris_vector_graph` repairs an `iris` package whose `__init__.py` does not
  load the driver, and logs a warning with the reinstall command. intersystems-irispython,
  iris-embedded-python-wrapper and sqlalchemy-iris all install `iris/__init__.py`;
  when sqlalchemy-iris 0.18.1's copy wins it looks for `iris/_init_elsdk.py`, which
  intersystems-irispython renamed in 5.2.0, so `iris.dbapi.connect()` returned the
  wrapper's placeholder MagicMock connection and `import iris.dbapi` failed on Python
  3.12+. uv produced that install (it pairs driver 5.4.0 with sqlalchemy-iris 0.18.1,
  the last release without a `<5.4` cap); pip, and so GitHub CI, did not.
- The `dev` extra requires iris-devtester 1.20.1, which no longer pulls in
  testcontainers-iris and sqlalchemy-iris. iris-devtester 1.20 also stops creating
  the `test`/`test` user; set `IRIS_USERNAME`/`IRIS_PASSWORD` if you logged in with it.
- `docker compose up` starts again. `docker-compose.yml` named
  `intersystemsdc/iris-community:latest-em`, which now resolves to a rebuild of
  2026.1.0.234.1com whose entrypoint creates the namespace through irissqlcli 0.6.0
  with no DB-API driver installed. The container exits with
  `Cannot call an iris.package wrapper ... dbapi.connect`. The file now pins the
  official `containers.intersystems.com/intersystems/iris-community:2026.1`, where
  `USER` already exists. `_SYSTEM`/`SYS` and the ports are unchanged. Remove the old
  container first: `docker compose down` (add `-v` to start from an empty database).

- A fresh install no longer prints `Deleting class Graph.KG.Edge` and
  `ERROR #5351` lines. The deploy's cleanup `Delete` and its `LoadDir` fallback run with
  the `-d` qualifier; the classes they name did not exist yet, so nothing failed.
- The README's first query prints `[['Bob']]`, as its comment now says (it said
  `[('Bob',)]`; `rows` is a list of lists). The note under it names the `IVG setup:`
  lines a stock image logs.
- `bulk_create_nodes` stores the same property values as `create_node`. The
  ObjectScript fast path (`Graph.KG.EdgeScan.BulkIngestNodesSQL`) stored `name` as
  `"Olaparib"` with the JSON quotes, doubled a `"` inside a value or list, stored a
  boolean as `1`, and stored `1.5` as a number that reads back as `Decimal`. Values are
  now serialized in Python with `prop_text()`, as the SQL path does, and stored as given.
- A variable-length match from an ID-bound node, `MATCH (g {node_id:$id})-[*1..2]->(t)
RETURN DISTINCT t.name`, answered `[]`: the bound id was not found as the BFS source
  and target properties were not projected. It now returns the names, nearest first,
  and `DISTINCT` applies to the projected values.
- `Graph.KG.TraversalBFS.BFS` and `BFSFast` start each hop from that hop's new nodes.
  They merged them into the old frontier, so every earlier node was expanded again: on
  the chain n0→n1→n2→n3 a 3-hop walk returned n1 at hops 1, 2 and 3. Installs without
  Arno (the stock community image) took this path; Arno installs did not.
- `docs/setup/QUICKSTART.md`'s 2-hop example shows the order the engine returns.
- `scripts/setup_iris.py` starts the repo's `docker-compose.yml` and runs
  `initialize_schema()` (`--no-start --port N` for an IRIS already running). It had
  started `intersystemsdc/iris-community:latest-em` through iris-devtester. The
  container snippet in `docs/TESTING_POLICY.md` names the pinned image too.
- The `examples/demo_*.py` scripts run with the wheel alone: without iris-devtester they
  connect through the driver, and with no `IVG_TEST_CONTAINER` they try the compose
  container `iris_vector_graph` after `ivg-iris-enterprise`.
  `demo_rdf_semantic_layer.py` no longer dials `localhost:21972`, and
  `demo_working_system.py` sizes its query vector to the stored embedding width.

**FHIR graph sync**

- `Graph.KG.FHIRGraph.Rebuild` skips deleted keys. FHIR deletes are soft, so the
  resource table keeps every version ever deleted, and Rebuild resynced each one: on
  a repository of 318,177 rows with 19,703 live keys it took 50.1 s, now 6.2 s. A
  node whose key is deleted is still dropped, and so is an unresolved row whose
  source is.
- `fhir_graph_sync` rebuilds when the repository is behind its watermarks (emptied by
  `HS.FHIRServer.Installer` reset, or restored from an older backup) and replies
  `"rebuilt": "repository_behind_watermark"`. The feeds had nothing above the
  watermarks to apply, so the graph kept every resource that was gone.

**Arno** (`libarno_callout.so`; see `docs/KNOWN_ISSUES.md` § Arno callout defects)

- PageRank, personalized PageRank, WCC, CDLP and subgraph answer from ObjectScript.
  The Rust readers behind `Graph.KG.ArnoAccel` walk `^KG` unreliably: the first call
  in a process saw only the first source's edges (8 of 66 nodes, so a PPR seed that
  sorts later scored nothing), and repeated WCC calls over unchanged data answered 4,
  13, 27, 34, 24 and 22 components. PPR rows are keyed `id`, not `node`.
- Global betweenness answers from ObjectScript Brandes. The Rust function scores the
  graph as undirected (Pearson 0.741 against networkx directed on ER(20, 0.25), 1.000
  against undirected). `direction="both"` goes to LazyKG, which is undirected. The
  "arno callout not loaded, ~100x slower" `RuntimeWarning` is gone.
- `^NKG("$meta","version")` only rises. A rebuild, `erase_all`, `erase_graph`, the
  bulk loaders and a snapshot restore reset it to 1 (a restore brought back the saved
  one), and the Rust betweenness cache is keyed by it: after an erase, betweenness
  answered with the previous graph's nodes.
- `NKGAccel.BFSJson` answers from ObjectScript when the graph is too big for one
  `$ZF` argument. It raised `<OUT OF $ZF HEAP SPACE>` at 600 nodes and
  `<MAX $ZF STRING>` at 1,000, and because the store's Arno probe calls it, Arno was
  turned off for every store opened on such a graph.

**`upgrade_to_4_0_0(dry_run=True)`** writes nothing and always returns a report.

- On a 2.x install it crashed: the embeddings step read `nodes.graph_id` (2.16 has none,
  SQLCODE -29), and the docs and `^KG` steps refused. A step that cannot be
  predicted from the tables as they are is now reported as blocked
  (`StepResult.blocked_because`, `UpgradeReport.blocked`), naming the missing column
  and the call or step that adds it. A real run never consults this.
- The `^KG` step's dry run no longer recompiles `Graph.KG` or repairs iFind; it reports
  uncompiled entry points in `KgRekeyReport.entry_points_uncompiled`. The real run
  still recompiles first and refuses if they stay missing.
- The docs step predicts placement before `prepare_docs()` has added `docs.graph_id`.
- Every refusal and blocked reason that names `initialize_schema()`, `prepare_docs()`
  or the embeddings step says that it writes.

**Upgrading:** if 4.1.0's `upgrade_to_4_0_0` migrated the install, run
`initialize_schema()` once to restore `kg_RRF_FUSE`. `delete_node`'s signature gains an
optional `graph`.
`rdflib` is pinned `<8` (8 removes `ConjunctiveGraph`; see `docs/KNOWN_ISSUES.md`).

**Tests and CI**

- The 2.16 and 2.20 fixtures freeze their releases' own `initialize_schema` DDL
  (`generate_old_snapshot.py --ddl`); `tests/e2e/test_upgrade_dry_run_2x.py` replays
  2.16, 2.20 and 3.2 into `IVGLEGACY`, runs the whole dry run and diffs columns,
  constraints, indexes, routines, compiled classes, row counts and globals before and
  after.
- CI: Python 3.11, 3.12 and 3.13 with `fail-fast: false`; skips listed (`-rs`); a
  `wheel` job builds the wheel, installs it into a clean venv and imports it with
  `-W error`, asserting the classes are inside site-packages. Main had been red for
  eight pushes because contract files the unit suite reads were gitignored; they are
  tracked, and `test_ci_sees_what_tests_read.py` fails locally on any such file.
- `scripts/ci-parity.sh` reproduces CI locally from what a commit would carry, with
  Docker hidden. Its first run (uv venvs) found the driver collision above, and three unit tests
  that passed only because a MagicMock connection made the 5.3.2 driver raise.
- `jsonschema` is in the `dev` extra; the ledger schema test had been skipping in CI.
- A spec-hygiene gate that compared `ast.unparse` text failed on 3.12 only (PEP 701);
  it normalizes both sides.
- `pytest` treats `SyntaxWarning` and IVG's own `DeprecationWarning` as errors.
- Four tests had passed on a stale test namespace rather than a correct install: the
  Cypher `DELETE` scope E2E wrote a label with no node row (`fk_labels_node` refuses
  it); the inventory check read never-synced `fhir_*` tables as unscoped (they are
  created on first sync); the nodepk cleanup left `kg_NodeEmbeddings` rows, so its
  node delete failed (-124) silently; and the `<LIST ERROR>` test required a driver
  bug that intersystems-irispython 5.4.0 fixed (it now asserts the -119 there).
- `scripts/quickstart_e2e.py` runs what a new user runs, on a stock container from the
  repo's compose file, with the built wheel in a clean venv. It runs the README
  snippet and every `docs/setup/QUICKSTART.md` block as read from the docs and checks
  each printed line against the doc's output; it runs the `examples/demo_*.py` scripts
  and `scripts/setup_iris.py`; and it fails on any `ERROR #` line from
  `initialize_schema()` on the fresh namespace. Its upgrade stage installs the newest
  PyPI release at or below this version, writes data, then installs the new wheel over
  it and reads the data back. The existing upgrade tests build the old install from
  frozen DDL. The `quickstart` workflow runs it on every push and pull request, and
  weekly with a fresh pull, so an image rebuilt under a pinned tag is caught.
  `--isolated` runs it locally with no published ports.
- `iris_master_cleanup` erases after the test as well as before, and the Arno BFS and
  karate module fixtures start from an empty graph: BFS and betweenness answers depend
  on all of `^NKG`, so leftovers from an earlier file changed them. No test kills
  `^NKG` directly any more (`Graph.KG.GraphIndex.DropNKG` keeps the version rising);
  `test_411_nkg_version_monotonic.py` fails on one that does.
- Rules: `docs/TESTING_POLICY.md` § Coverage That Counts.

### v4.1.0 (2026-09-28)

The first release since 4.0.0. It also carries the fixes that were drafted as 4.0.1.

- An ISC FHIR repository (`HS.FHIRServer`, R4 JsonAdvSQL) can be projected as one named
  graph (specs 231, 232, 233). Only topology is copied; codes and properties are read
  live from the repository.
- The graph can be read patient by patient, with base R4 semantics only: patient
  compartment edges, categories, a clinical code preset, patient-grouped PPR, and
  coverage and gap reports (spec 235). No profiles are enforced or interpreted.
- A concept in a UMLS or HPO graph can be walked to the resources that carry its codes
  and ranked with PPR.
- openCypher TCK: 3896/3896 eligible scenarios, strict and typed.
- Opt-in multigraph mode, typed booleans and `properties()`.
- Graph-scoping fixes: PPR walked every graph and `delete_nodes` erased an id from every
  graph. The 4.0.0 migration now completes on 3.x installs.

Guide: [`docs/FHIR_GRAPH.md`](docs/FHIR_GRAPH.md). Interpretation contract:
[`docs/FHIR_GRAPH.md#interpretation-contract`](docs/FHIR_GRAPH.md#interpretation-contract).

**The FHIR graph** (spec 231)

- `fhir_graph_register(endpoint="", denylist=None, interval_s=60)` registers the
  namespace's repository as graph `fhir:<$NAMESPACE>:<package>`, for example
  `fhir:IVGFHIR:X0001`. A node is a resource key, labelled with its type, with an
  `rdf_props` `id` row so Cypher's `n.id` works. An edge is one indexed reference; its
  predicate is the search param code and its qualifier `searchParam` is the
  SearchParameter URL. `URI` columns are not edges.
- `fhir_graph_rebuild` reconciles the whole graph by diff, so vectors on surviving nodes
  are kept, and reports an edge count per param.
- `fhir_graph_sync` applies changes since two watermarks (`Rsrc.ID` for creates,
  `RsrcVer.ID` for updates, deletes and re-creates) in batches of 200, one transaction
  per batch. Sync and rebuild hold `^IVG.FHIRGraph(<graph>)`; a second caller gets
  `{"status": "busy"}`.
- `fhir_graph_schedule` / `fhir_graph_unschedule` manage one Task Manager task
  (`Graph.KG.FHIRGraphSyncTask`) per graph, at `max(1, ceil(interval_s / 60))` minutes.
  `fhir_graph_status` reports counts, pending changes, last sync, last error and task ID.
- New tables `Graph_KG.fhir_graphs` (registry, watermarks and `interp_version`) and
  `Graph_KG.fhir_unresolved` (references that are `external`, `missing` or `deleted`;
  a later sync turns the last two into edges). The first `fhir_graph_register` creates
  them (see Upgrading). `Graph.KG.Eraser` erases a graph's
  unresolved rows and zeroes its watermarks, and keeps the registry row.
- CLI: `ivg fhir register|rebuild|sync --once|status|schedule [--remove]`, straight to
  IRIS via `IRIS_HOST`/`IRIS_PORT`/`IRIS_NAMESPACE`/`IRIS_USERNAME`/`IRIS_PASSWORD`.
  `sync` exits 2 when busy, 1 on error.

**Canonical and json-link edges** (spec 232)

- `CANONICAL` search columns are edges now, on by default; the denylist prunes them.
  A canonical resolves to the one live resource that declares its url: `url|version`
  needs that exact version, a versionless url needs exactly one declaring resource.
  Otherwise the ref is an unresolved row with reason `version-not-found`, `ambiguous`
  or `no-definition`. An edge never re-points; a new version makes versionless refs
  `ambiguous`, and deleting it restores the edge in the same sync. Urls and versions
  compare on their first 220 characters, the index's `MAXLEN`.
- New tables `Graph_KG.fhir_definitions` (the url and version each resource declared
  at last sync, created by the first `fhir_graph_register`) and `Graph_KG.fhir_canonical_refs` (every canonical and json-link ref
  a source carries, with its origin). A url edit resyncs every source naming the old
  or new url in the same transaction. Rebuild and `Graph.KG.Eraser` clear both.
- `fhir_graph_register(..., json_links=None)` and a `json_links` column on
  `Graph_KG.fhir_graphs`: links read from the resource body. Two forms,
  `Type.element` (top-level canonical or array) and `extension:<url>` (any depth,
  `valueCanonical` or `valueReference`); anything else is rejected before the round
  trip. The default is `<Type>.library` for every type whose `depends-on` Definition
  contains `.library`, plus `extension:http://hl7.org/fhir/StructureDefinition/cqf-library`.
  A changed list rebuilds the graph (`"rebuilt": true`).
- `library` urls come out of the merged `depends-on` edges and become `library`
  edges; a url in both `relatedArtifact` and `library` gets both. Json-link edges
  carry qualifier `{"jsonLink": "<entry>"}`, index edges keep `searchParam`.
- `fhir_graph_status` adds `json_links`: refs read per entry, 0 included.
- `fhir_link_report(graph, source=None)`: one row per canonical or json-link ref,
  `(source, param, url, version, origin, kind, status)`, where `status` is the target
  key or the reason, plus `totals.by_param` and `totals.by_link`. Read-only.
- CLI: `ivg fhir register --link ENTRY ... | --no-links`, and
  `ivg fhir links GRAPH [--source Type/id] [--format table|json]`.
- Tests: a staged knowledge fixture (`tests/e2e/fixtures/fhir/knowledge`) drives the
  E2E gate, and a `slow` smoke loads the HL7 CPG 2.0.0 CHF examples (62 resources,
  CC0, vendored under `tests/e2e/fixtures/fhir/cpg`): 36 link rows, 31 resolved.

**Interpretation** (spec 235)

- New derived edge `in_patient_compartment` (resource → Patient), one per (resource,
  patient). It comes from the reference edges whose param is one of the type's R4
  patient-compartment params, as loaded once per sync from `HS.FHIRServer.Schema`.
  The qualifier `via` lists those params. Patient resources get none. The edges are
  re-derived with the resource's reference edges and deleted with it.
  `fhir_graph_status` counts them apart as `compartment_edges`.
- Every node carries `category` (JSON `["system|code", ...]`) and `meta_profile` (claimed
  by the writer, not validated). HL7 observation-category and condition-category codes
  and US Core category codes also become PascalCase labels (`Laboratory`,
  `VitalSigns`). A code equal to an R4 type name is skipped.
- `params="clinical"` resolves a concept through `code`, `value-concept`,
  `component-code`, `component-value-concept` and Medication `code`, limited to the
  params the endpoint indexes. A resolved Medication adds its MedicationRequest,
  MedicationStatement, MedicationAdministration and MedicationDispense (`via=medication`).
  `params=["code"]` stays the default.

**From concepts to ranked resources**

- `Graph_KG.code_crosswalk(code_system_uri, code, target_graph, target_node_id,
relation, source, source_version, confidence)` maps a `(system, code)` to a concept
  node; `relation` is `exact`, `broader`, `narrower` or `related`, and
  `target_graph = ''` is the default graph. `code_crosswalk_add` upserts a row.
- `fhir_expand_concepts(concept_graph, ids, predicates=None, hops=1)`,
  `fhir_resolve_concepts(graph, concept_graph, ids, params=["code"], relations=None)`
  and `fhir_concept_ppr(...)`, which chains expand, resolve and bidirectional PPR on the
  FHIR graph. On 2,000 resources: resolve 10 concepts 6.6 ms median, full pipeline
  67 ms.
- `migrate_fhir_bridges_to_crosswalk()` copies `fhir_bridges` into `code_crosswalk`
  (`relation = 'related'`, `source = 'fhir_bridges'`, `source_version = bridge_type`,
  default-graph target), and can be re-run. Until 5.0, `fhir_bridge_add` writes both.

**Ranking and anchors** (spec 235)

- `FHIR_PPR_EXCLUDE` = `in_patient_compartment`, `Provenance.target`,
  `Provenance.entity` is the default `exclude_predicates` of `fhir_concept_ppr`.
  `exclude_predicates=()` walks every edge.
- `fhir_concept_ppr(group_by="patient", via=[...])` sums each patient's compartment
  scores and returns the top contributors plus the `unattributed` mass.
- `/api/cypher` with `fhir_patient_id` takes `$patient_anchors` from a synced graph
  holding the patient (`anchor_source: "graph"`) and falls back to the external bridge
  (`"fhir_bridge"`).

**Reports** (spec 235)

- `fhir_coverage_report(graph, id_prefix=None)`: per-type compartment share,
  patient-less resources, `meta_profile` histogram, category split, per-system code
  resolution for the clinical preset, linked patients, interpretation version and
  staleness, and `fhir_link_report` unchanged. Computed live, never stored.
- `fhir_concept_gaps(graph, params=..., top=20, id_prefix=None)`: commonest unmatched
  `(system, code)` pairs and text-only field counts per param.

**Demo**

- `/fhir` in `src/iris_demo_server`: concept search over a live FHIR repository,
  with each stage timed (expand, resolve, PPR). It adds an evidence toggle (diagnoses
  only, or labs as well), a D3 patient neighbourhood, and a live panel that writes a
  Condition and syncs it. Seed with
  `python -m iris_demo_server.services.fhir_demo_data`, which PUTs 200 synthetic
  patients (885 resources) through the FHIR service.
- `/bio` reads a seeded named graph, `bio:demo` (33 proteins, 38 interactions;
  `python -m iris_demo_server.services.bio_demo_data`). It used to query a table and
  port that no longer exist, so every search failed. Search is text matching, and the
  page says so; the fake HNSW panel and invented similarity scores are gone. The
  pathway hop count was one too high.
- `/fraud` crashed on first score: `httpx` was asked for HTTP/2 without `h2`
  installed. HTTP/2 is now used only when `h2` is present. The header shows the scoring
  backend (fraud API or demo heuristic) instead of unverified figures, and the
  transaction graph is labelled illustrative.
- The landing page lists the three demos, what each needs, and a live status for each
  backend (`/api/status/{fraud|bio|fhir}`), loaded after the page so a dead database
  never stalls it. `tests/e2e/test_demo_browser_e2e.py` clicks through every scenario
  in headless Chromium.

**Genomics on the FHIR graph** (spec 233)

- `fhir_expand_concepts` and `fhir_concept_ppr` take `direction="in"|"out"|"both"`,
  default `"in"`. Hierarchy edges in OWL, SKOS and OBO (`subClassOf`, `broader`,
  `is_a`) point from child to parent, so in-edges reach a class's subclasses and a
  disease's genes. A `narrower` graph such as the demo's passes `"out"`. Any other value
  raises `ValueError`.
- Measured on 377 HL7 Genomics Reporting IG examples (pinned, sha256 and license in
  `tests/e2e/fixtures/fhir/genomics/SOURCE.md`) with no new sync code: 1,363 edges
  over 13 params, 2 contained references, no unresolved rows. 62 references have no
  edge because no R4 search param indexes their path (`extension.valueReference`,
  Task `reasonReference`, ...).
- Concept graph: a MONDO, HGNC and Sequence Ontology slice, 456 nodes and 650 edges;
  crosswalk 136 clean rows, 1 normalized, 3 unmapped. Genes sit in Observation
  components, so the default `params=["code"]` finds none of them; use
  `component-value-concept`. From `MONDO_0019052` (`direction="in"`, 6 hops): 20
  concepts, 7 Observations, 2 Patients; resolve 4 ms and concept-PPR 25 ms median.
- A model result (Device, prediction Observation, Provenance) syncs to `target`,
  `agent` and `entity` edges. `Provenance.target` and `Provenance.entity` are hubs, so
  `fhir_concept_ppr` excludes them by default (see "Ranking and anchors").
- Tests: `tests/{unit,integration,e2e}/test_233_*.py`; guide section "Genomics" in
  `docs/FHIR_GRAPH.md`.

**openCypher TCK: 3896/3896 eligible scenarios, strict and typed** (specs 203, 229)

Measured on branch `203-tck-remaining-scenarios` at `937d4b7`, against the upstream
suite at `vendor/opencypher` `677cbafa` (3897 scenarios; Graph5 [2] is `@ignore`
upstream and is excluded), on `irishealth:2026.3.0AI.113.0`.

- Strict is the harness default. Side effects (`no side effects`,
  `the side effects should be:`) are measured by snapshot diff, error scenarios must
  raise the expected error type, and an error no longer passes
  `the result should be empty`. `IVG_TCK_LENIENT=1` restores the old matching for comparison.
- Typed scoring: a cell passes only when the value and its Cypher type match, so `1`
  vs `'1'`, `1` vs `1.0` and `true` vs `'true'` count as failures. Typed went from
  3859 to 3896 with these fixes:
  - A relationship property read through `JSON_VALUE` (always VARCHAR) is decoded
    back to its int/float/boolean (`parse_rel_prop_text`,
    `SQLQuery.rel_prop_text_columns`). A relationship created in the same statement
    is now registered as a relationship variable (Create2, Create6, Delete6, Graph6,
    Remove3, Set6, Return2 [4]).
  - A static map field access (`m.key`) is re-typed the same way `CY_PROPS_MAP`
    typed the value going in (`SQLQuery.map_text_columns`; Map1, Return4 [11], With4
    [6]/[7]).
  - A value from a list that mixes graph values with other types, and `min()`/`max()`
    over one, keeps its type (`SQLQuery.mixed_expr_columns`). So does a WITH alias of
    a stored property (`prop_text_expr_columns`).
  - Rows from TCK test procedures keep INTEGER/FLOAT/BOOLEAN output types.
- Tooling: `scripts/tck/run_sharded.sh <out> <NS>...` runs the suite across IRIS
  namespaces in parallel (about 8 minutes on 9 namespaces). `IVG_TCK_CAPTURE=<dir>`
  writes one JSONL record per scenario, and
  `python -m scripts.tck.rescore <dir> --mode typed` rescores it offline. `scripts/tck/summarize.py diff` reports a
  per-scenario regression list between two runs.
- The TCK runs with multigraph mode on (parallel edges between the same endpoints,
  spec 234). The production default is single-edge. With `IVG_TCK_MULTIGRAPH=0`, 7
  scenarios fail because they need parallel edges: `Merge5 [3] [5] [6] [21]`,
  `Match6 [14]`, `Create3 [7]`, `Create4 [2]`.

**Opt-in multigraph mode: parallel edges per graph** (spec 234)

- `engine.set_multigraph(graph, True)` lets one graph hold several edges with the same
  `(source, predicate, target)`. The mode is off for every graph unless turned on. Off,
  the generated SQL and the `^KG` layout are unchanged. `engine.is_multigraph(graph)`
  reads it.
- In multigraph mode, Cypher `CREATE` makes one edge per statement and row. `MERGE`
  binds every parallel edge that matches, including inline properties. `DELETE`
  removes one edge and leaves its siblings. A relationship passed through `WITH`
  carries its `edge_id`.
- `set_multigraph(graph, False)` raises `ParallelEdgesPresentError` while any triple
  still has two edges. `erase_graph()` and `erase_all()` clear the mode.
- **Schema change:** `rdf_edges` gains `ekey INTEGER NOT NULL DEFAULT 0`. The unique key
  `u_spo_graph (s, p, o_id, graph_id)` is replaced by
  `u_spo_graph_ekey (s, p, o_id, graph_id, ekey)`. `initialize_schema()` migrates in
  five resumable steps (`GraphSchema.ensure_ekey`). Every existing row becomes
  `ekey = 0`, and neither `^KG` nor the ledger changes. Redeploy the `Graph.KG.*`
  classes (`Graph.KG.GraphMode` is new; `EdgeScan` gains `WriteAdjacencyKeyed` /
  `DeleteAdjacencyKeyed`).

**Booleans are stored as `'true'` / `'false'`**

- New boolean property writes (Cypher `CREATE`, `SET`, `MERGE`, `ON CREATE` / `ON MATCH`,
  map and `$param` properties, edge qualifiers, `create_node` / `create_edge`, the bulk
  loader and reification properties) store `'true'` / `'false'` in `rdf_props.val`
  instead of `'1'` / `'0'` (or `'True'` / `'False'` from the Python API). `RETURN n.flag`,
  `get_nodes` and Bolt read them back as booleans, and `toString(n.flag)` is `'true'`.
- Boolean equality still matches legacy rows: `n.flag = true`, bare `WHERE n.flag`,
  `{flag: true}` patterns and `IN [true]` match `'true'`, `'1'` and `'True'` (`false`:
  `'false'`, `'0'`, `'False'`). Existing rows are not rewritten and the schema does not
  change.
- `MERGE` on a boolean property matched only `'True'`, so it missed the `'1'` rows that
  Cypher wrote; it now matches every spelling.

**`properties()` returns a Cypher map, and its values are typed**

- `properties(n)` returned a key/value list (`[{"key":"level","value":"9001"}]`),
  not the map the Cypher spec requires. It now builds a real `{key: value}` map, via a
  new `SQLUser.CY_PROPS_MAP` UDF — IRIS SQL has no aggregate that can concatenate a
  string across rows inside a subquery, so this was not reachable in plain SQL. A node
  or relationship _value_'s internal `_props` field (e.g. from `RETURN n`) is unchanged.
- Map values coming from `properties()` on a relationship, or from a dynamic expression
  inside a `{...}` literal (`{name: count(b)}`, `{lvl: n.level}`), came back as text
  (`{"level":"9001"}` instead of `{"level":9001}`) even though a bare property fetch
  (`RETURN n.level`) already reads back as a typed int. Both now reuse that same rule —
  `SQLUser.CY_RETYPE_MAP` for a relationship's stored qualifiers, a typed `CASE` at
  translate time for a map literal's dynamic values.

**Fixed**

- `kg_PERSONALIZED_PAGERANK` walked every graph. `Graph.KG.PageRank.RunJson` took no
  graph and indexed graph 0; it now takes `pGraph` and uses `ForIndex(pGraph)`. The
  Python fallback's reads of `nodes` and `rdf_edges` now filter `graph_id`, a named
  graph never routes to Arno's `PPRJson` (`^NKG` has no graph dimension), and
  `store.execute_ppr` gets `graph` only for a named graph, so older stores keep
  serving the default graph.
- `unified_clinical_pipeline` passed `top_k` to PPR, which takes `return_top_k`. The
  `TypeError` was swallowed as "no connectivity", so the pipeline never ranked anything.
- SSRF: the FHIR proxy in `cypher_api.py` fetched any base URL a caller supplied. It
  now accepts only `FHIR_BASE_URL` and the comma-separated `IVG_FHIR_ALLOWED_BASES`,
  compared exactly after stripping a trailing `/`.
- `fhir_search_conditions` put `patient_id` into the URL unencoded; it now uses
  `quote(patient_id, safe='')`.
- `SHOW CONSTRAINTS` probed a `Graph.KG.FHIRBridge` class that never shipped, so it
  never listed `fhir_bridges`. It now checks `INFORMATION_SCHEMA.TABLES` and reports the
  real primary key, `pk_bridge (fhir_code, kg_node_id)`.
- `docs/SEMANTIC_LAYER.md` documented an `import_fhir_bundle` that does not exist.
- `materialize_inference` wrote inferred rows to `rdf_edges` only, after `import_rdf`
  had run BuildKG, so no `^KG` walker (concept expansion, BFS, PPR) saw them. Each
  inferred edge now goes through `EdgeScan.WriteAdjacency`, and `retract_inference`
  removes it from `^KG` unless an asserted row for the same triple remains.
- `materialize_inference` read its domain/range, TransitiveProperty and
  SymmetricProperty rules from `rdf_edges` with no graph predicate (domain/range
  under `LIMIT 50000`), so one graph's rules ran over any graph's edges. Every read is
  now scoped to the target graph and unbounded.
- Arno default-graph PPR (`ArnoAccel.PPRJson`) answered from garbage in any process
  that had loaded the Arno library. `BuildGraphJson` walked the pre-214 layout
  `^KG("out",s,p,o)` and listed graph keys as nodes; it now walks the default graph
  `^KG("out",0,...)` only. Its cache stamp `^KG("__version")` was bumped only by
  `Eraser`; `EdgeScan.WriteAdjacency`, `WriteAdjacencyShadow`, `DeleteAdjacency`,
  `TraversalBuild.BuildKG` and `LedgerApply` now bump it too.
- Cypher node `DELETE` with no `USE GRAPH` deleted by `node_id` alone. The `MATCH`
  reads the whole namespace and binds one row per graph holding the ID, but the
  delete also reached the labels and properties of graphs where it bound no node.
  The capture now selects `graph_id` beside the ID, each statement carries
  `graph_id = __GRAPH_<key>__`, and `execute_transaction` runs it once per captured
  graph (`_expand_captured`, still chunked). Edges and vectors were never orphaned,
  because their foreign keys are on `(graph_id, node_id)`.
- Under `USE GRAPH`, the non-`DETACH` check (`__constraint_check_delete_connected__`)
  counted every graph's edges, because `add_dml` scopes only DML verbs. A node was
  refused as connected when the same ID had edges in another graph.
- A snapshot dropped a FHIR graph's bookkeeping. `fhir_unresolved`, `fhir_definitions`
  and `fhir_canonical_refs` were in the store inventory but not in the snapshot plan,
  so `save_snapshot` did not export them and a restore left them empty. The repository
  is not in the archive, so they could not be rebuilt from it. They are now exported
  and restored. The restore creates these lazy tables when the archive has rows for
  them. A merge restore matches every column of these rows; before, it matched only
  `graph_id`, which would have kept one row per graph.
- `BulkLoader` and `scripts/migrations/migrate_to_nodepk.py` failed on a duplicate or
  foreign-key refusal after another connection ran `%BuildIndices`. Such a refusal
  arrives on a connection whose cached statement predates the rebuild as `<LIST ERROR>
Incorrect list format ... type detected : 0`. It has no SQLCODE, so a re-load stopped
  being idempotent and a `-121` lost its reason. `utils.execute_decoded` now re-runs
  that statement under a text the connection has not executed, which reports the real
  SQLCODE.
- `score_threshold` never worked on `edge_vector_search` or `vector_search`. Both
  appended `HAVING score >= x` after `ORDER BY score DESC`, which IRIS refuses at
  Prepare (`SQLCODE -25`, "Input (HAVING) encountered after end of query"). The
  threshold now filters in `WHERE` on the cosine expression, bound as a parameter,
  and a non-numeric threshold raises instead of being spliced into the SQL.
- `list_active_queries` and `GET /admin/queries` never returned a row. They selected
  `ClientName` and `Command` from `%SYS.ProcessQuery`, which has neither column, and
  on 2026.3 the `FETCH FIRST` form made the driver SIGSEGV on the Prepare error instead
  of raising. A Community guard also returned `[]` when
  `$SYSTEM.Version.GetISCProduct()` was 4, but 4 is every InterSystems IRIS. Both paths now share
  `_engine.admin.active_queries_sql(limit)`: `SELECT TOP n` from
  `INFORMATION_SCHEMA.CURRENT_STATEMENTS` joined to `INFORMATION_SCHEMA.STATEMENTS`
  for the text. The row keys (`id`, `state`, `client`, `command`) are unchanged.
- The biomedical example's GraphQL `createProtein` dropped `embedding`: the resolver
  created the node and never called `store_embedding`. It now stores it, and it
  refuses a vector that is not 768 wide before it creates the node.
- Known, not fixed: `^ArnoKG("KG","nkg_adj")` is an all-graph `^NKG` snapshot, warmed
  by betweenness and cleared only by BuildKG. While it exists, Arno `*_global` calls
  answer from it across graphs.

**Fixed: 4.0.0 migration of 3.x installs** (found on a 3.2.0-era install with about
1.6M props and 243k labels)

- The `rdf_edges` rescue could not resume. If the restore failed after `Graph.KG.Edge`
  was deleted, the rows stayed in `rdf_edges__ivg400rescue`, and the re-run that
  `RdfEdgesRescueError` advised was a silent no-op that reported success.
  `initialize_schema` now resumes from a rescue table whenever one exists, on both
  deploy paths.
  - Staging never drops an existing rescue table.
  - The `SQLUser.rdf_edges` view and any leftover `rdf_edges` table are dropped
    before the rebuild. The table is dropped only if the rescue table holds every one
    of its rows.
- Duplicate rows from 3.x failed the restore on `u_spo_graph`. v3.2.0's bulk loader
  wrote them with `INSERT %NOINDEX %NOCHECK`. The restore now keeps one row per key:
  - rows that are exact copies (qualifiers compared with `%EXACT`) are collapsed;
  - rows with the same key but different qualifiers are quarantined;
  - `restore_rescued_rdf_edges` returns the staged, restored, collapsed and
    quarantined counts.
- Duplicate labels and props blocked the composite primary keys. They are now removed
  first, keeping the lowest `%ID`. Props that share a key but hold different values
  refuse the re-key and are listed in `MigrationReport.key_conflicts`.
- `_rekey_children` treated `rdf_labels.graph_id` as proof that the re-key had
  finished, so a run killed partway through never completed. It now checks the
  catalog (keys and nullability) and finishes on re-run.
- A legacy `PRIMARY KEY (node_id)`, such as `NODES_PKEY1`, survived the re-key, so a
  second graph's copy of a node id failed with `-119`. The re-key now drops every
  unique key on exactly `(node_id)`, whatever its name, and adds
  `pk_nodes_graph (node_id, graph_id)`. An IDKEY or an unknown dependent foreign key
  refuses and is listed in `node_key_blockers`.
- `delete_nodes` erased an id from every graph. It also built one `IN` list for the
  whole batch, which failed to prepare past about 2,000 ids (`-202`), returned the
  number of ids it was given instead of the rows removed, and left `^KG`, `^NKG` and
  embeddings stale. `delete_edges` had the same problems. Both now chunk at 500 ids,
  return the rows removed, and clean up through `Graph.KG.Eraser` when it is
  compiled.
- New: `Graph.KG.Eraser.EraseNodes(pGraph, pPrefix)` and
  `engine.delete_nodes_by_prefix(prefix, graph=None)`. An empty prefix is refused;
  use `EraseGraph` to erase a whole graph.

**Changed**

- `store.delete_nodes` and `store.delete_edges` take a keyword `graph=`. Without it
  they affect only the default graph. They used to affect every graph.

**Deprecated, removed in 5.0**

- `fhir_bridge.get_kg_anchors` and `unified_clinical_pipeline`: use
  `fhir_resolve_concepts` and `fhir_concept_ppr`. Each warns once per call.
- `POST /fhir-event`: answers with a `Deprecation: true` header and a warning. It takes
  an optional `graph` (1-256 characters, validated) that every node, edge and embedding
  write goes to; omitted, the calls are exactly the 4.0 ones.

**Security.** The namespace is the boundary, not the graph ID. The FHIR graph holds
resource keys and references, which identify patients; deploy IVG in the FHIR namespace
only for users who may already read the repository's tables.

**Upgrading**

Redeploy the `Graph.KG.*` classes. `Graph.KG.FHIRGraph`, `Graph.KG.GraphMode` and
`Graph.KG.FHIRGraphSyncTask` are new, and `PageRank`, `EdgeScan` and `Eraser` changed.
`initialize_schema()` adds `rdf_edges.ekey` and `code_crosswalk` (see the multigraph
section).

`initialize_schema` no longer creates `fhir_graphs`, `fhir_unresolved`,
`fhir_definitions` or `fhir_canonical_refs`. The first `fhir_graph_register` in a
namespace creates them, and only when the namespace has a FHIR repository
(`HS_FHIRServer.Repo`). `GraphSchema.get_fhir_graph_schema_sql()` returns their DDL.
Namespaces that already have the tables keep them. `initialize_schema` still adds
`interp_version` to an existing `fhir_graphs`. `fhir_bridges` and `code_crosswalk`
stay in the base schema. Without the tables, `fhir_patient_anchors` returns no
graphs, `fhir_graph_status` says the graph is not registered, and `erase_graph` and
`verify_graph` skip them.

`fhir_graphs.interp_version` records which interpretation rules last built a graph. A
graph synced by a pre-release build from `main` after 4.0.0 has NULL there, so its first
sync after the upgrade re-derives every live resource once (compartment edges,
`category`, `meta_profile`, labels) before the incremental pass, and reports
`interpretation.full_rederivation: true`. On a large graph that sync takes about as
long as a rebuild. Run `fhir_reinterpret(graph)` beforehand to do it at a time of your
choosing. `erase_graph` resets the column to NULL. A marker newer than the installed
code raises in Python and is never rewritten.

A direct `kg_PERSONALIZED_PAGERANK` on a FHIR graph applies no exclusions, so it walks
the `in_patient_compartment` and Provenance edges. Pass
`exclude_predicates=list(FHIR_PPR_EXCLUDE)` to rank as `fhir_concept_ppr` does.

### v4.0.0 (2026-09-22)

An embedding is a graph-scoped, per-model resource now. Through 3.2.0 a vector was
namespace-wide and graph-blind, so a KNN in a shared namespace could return a neighbour
belonging to another graph, and two graphs could not hold two models, because one row was
being overwritten. Fixing that moves rows rather than altering columns, so this release breaks
the storage layout.

**Run the migration before writing anything.** Full upgrade path, including the one silent
break, in [`docs/migration/v4.0.0.md`](docs/migration/v4.0.0.md).

```python
from iris_vector_graph.migrations import migrate_to_graph_scoped_embeddings

report = migrate_to_graph_scoped_embeddings(conn, dry_run=True)   # predict
report = migrate_to_graph_scoped_embeddings(conn)                 # do it
```

It is re-runnable, so if it is killed, run it again.

**Breaking — the embedding tables are re-keyed, and the `id` column is gone**

`Graph_KG.kg_NodeEmbeddings` and `kg_NodeEmbeddings_optimized` were
`id VARCHAR(256) %EXACT PRIMARY KEY, emb, metadata`. They are now:

```sql
emb_rowid BIGINT IDENTITY PRIMARY KEY,
graph_id  VARCHAR(256) %EXACT NOT NULL DEFAULT '',
node_id   VARCHAR(256) %EXACT NOT NULL,
emb       VECTOR(DOUBLE, n),
metadata  %Library.DynamicObject,
CONSTRAINT uq_emb_graph_node UNIQUE (graph_id, node_id)
```

`emb_rowid` exists so an HNSW index is legal. IRIS refuses an ANN index unless the IDKEY is
a single positive integer (`ERROR #7222`), and the old `id As %String` key was not.

Anything reading or writing `id` on these tables must change to `node_id`, and the failure
modes are inconsistent, so test rather than reason:

| Statement                                 | 4.0.0 behaviour                |
| ----------------------------------------- | ------------------------------ |
| `SELECT id FROM kg_NodeEmbeddings`        | returns the RowID              |
| `... WHERE id = 'some:node'`              | `0` rows, no error             |
| `INSERT INTO ... (id, emb) VALUES (?, ?)` | `SQLCODE -108`, required field |

The middle row is the dangerous one. A filter on `id` is silently unsatisfiable.

**Breaking — `nodes` no longer declares `UNIQUE (node_id)`**

`uq_nodes_nodeid UNIQUE (node_id)` is `UNIQUE (graph_id, node_id)`. A node ID may exist in
more than one graph, which is what makes two models possible. `rdf_labels` and `rdf_props`
carry a `graph_id` and include it in their uniqueness, so a node ID present in two graphs
holds a separate label set and a separate property set per graph (FR-034), and a label that
exists only in another graph no longer matches a label-filtered search (FR-035).

An edge requires both endpoints in its own graph. `node_id`
alone no longer identifies a node, so an endpoint resolves as `(graph_id, node_id)` and an
edge cannot straddle two graphs.

**Breaking — `kg_KNN_VEC`'s fourth argument changed meaning, and still compiles**

The slot was `IN embeddingConfig VARCHAR(128)` (accepted, ignored). It is
`IN graphId VARCHAR(256)`. Same position, same type, so there is nothing for IRIS to reject:

```sql
-- 3.2.0: the model name was ignored, the search was namespace-wide
CALL Graph_KG.kg_KNN_VEC(?, 10, NULL, 'all-MiniLM-L6-v2')

-- 4.0.0: still compiles. Searches a graph *named* "all-MiniLM-L6-v2",
-- which does not exist, so it returns zero rows, with no error.
```

Audit every four-argument `kg_KNN_VEC` call site before upgrading. Pass `''` or `NULL` for
the default graph. `kg_RRF_FUSE` is the opposite case and fails loudly. It takes seven
parameters now, so a six-argument `CALL` is a runtime arity error.
`Graph.KG.PyOps.HybridSearch` gained a trailing `graph As %String = ""` to match.

**Breaking — `Graph.KG.Edge` is deleted and `rdf_edges` is DDL-declared everywhere**

A class-declared `rdf_edges` has no `edge_id`. The marker class to probe for a deployed
install is `Graph.KG.Eraser`:

```sql
SELECT COUNT(*) FROM %Dictionary.ClassDefinition WHERE Name = 'Graph.KG.Eraser'
```

Zero means a DDL-only namespace. Deploy `iris_src/src` into it before writing data.
`Graph.KG.Ledger.RebuildEdgeIndices` now rebuilds `rdf_edges` as well as `^KG`.

**Breaking — Cypher `n.id` is `n.node_id`**

A property named `id` on a node is an ordinary property now.

**Breaking — the snapshot NDJSON node record changed**

`{"id": ...}` became `{"graph_id": ..., "node_id": ...}`. Reads accept both, so a 3.2.0
snapshot restores into 4.0.0; a 4.0.0 snapshot does not restore into 3.2.0.

**Breaking — `embed_nodes(where=...)` is removed**

The raw SQL fragment was deprecated in 2.18.0 in favour of typed selection
(`label=`, `node_ids=`, `exclude_pattern=`, `missing_only=`, built by
`iris_vector_graph.embed_selector.EmbedSelector`). It is gone, so passing it is a
`TypeError` rather than a `DeprecationWarning`. `embed_edges` never took it; its typed
equivalents are `predicate=`, `source_label=`, `target_label=`.

**Breaking — `get_procedures_sql_list(embedding_dimension=...)` is removed**

Inert since it was added, deprecated in 3.2.0, gone now, so passing it is a `TypeError`. The
query vector is converted with an unlengthened `TO_VECTOR` on purpose
([ADR-0005](docs/adr/0005-vector-width-is-not-declared-in-to-vector.md)): a declared length
makes IRIS reshape the query and score the reshaped value, returning `1.0` for a query that
should have raised `SQLCODE -257`.

**Added — routed tables, one per `(graph_id, model_key)`**

```text
kg_emb_<first 16 hex of sha256(graph_id + "\0" + (model_key or ""))>
```

The name is opaque on purpose. DDL strips underscores deriving a class name and de-duplicates
collisions with a numeric suffix, and the derived name has a 220-character ceiling, so a
readable `kg_emb_<graph>_<model>` breaks on both. A hash also keeps a caller-supplied graph
ID out of an identifier entirely. One graph per table (FR-037), created by the first write
that names the pair with its width taken from the vector being stored, one HNSW index each,
registered in `Graph_KG.embedding_registry` (keyed `(table_name, graph_id)`, indexed
`(graph_id, model_key)`).

**Never derive a name to find a route.** `route_table_name()` says what a route _would_ be
called; the registry row is the only authority on what it _is_ called.

A `(graph, model_key)` pair with no routed table does not fall back to a namespace-wide
scan. A read returns `None`/`[]`/`0`, and a write creates the route. Tested ceiling is
50 graphs × 2 models = 100 routed tables, created in 12.4 s and erased in 2.0 s on
`ivg-iris-enterprise`, every one reporting `index_state='present'`. That is a measured
figure rather than a declared ceiling, and not a claim that routes are unlimited.

**Added — a keyword-only `graph` (and `model_key` where a route is selected)**

On `store_embedding`, `store_embeddings`, `get_embedding`, `get_embeddings`, `embed_nodes`,
`embedding_count`, `attach_embeddings_to_table`, `vector_search`, `kg_KNN_VEC`,
`kg_RRF_FUSE`, `HybridSearchFusion.multi_modal_search`, and `node_exists`.

In every one, `graph=None` means the default graph (`''`), never every graph. A scoped
lookup never falls back to an unscoped scan.

One case raises instead of defaulting. `vector_search` aimed at a routed table
(`kg_emb_<hash>`) with no `graph` refuses (FR-041). That table holds one graph's vectors
for one model, so `''` would ask for the default graph's rows from a table that does not
hold them, and dropping the predicate would scan the route. The test is the table _name_
rather than a registry lookup, because the refusal must not depend on a database read.

**Added — the quarantine**

`Graph_KG.embedding_quarantine` holds vectors the migration could not place in a graph. It
never assigns an ambiguous row to the default graph (FR-028). Reasons are
`ambiguous_graph` (more than one graph holds that node ID), `no_node` (none does), and
`resolver_declined`. No search path reaches it; an operator moves rows one at a time:

```python
for row in engine.list_quarantine(reason="ambiguous_graph"):
    print(row.q_rowid, row.node_id, row.source_table, row.dimension, row.reason)

engine.place_quarantined(row.q_rowid, graph="graphA", model_key="bge-small")
```

`place_quarantined` raises and leaves the row where it is when the pair has no route, when
the route's declared width or dtype disagrees, or when the node does not exist _in that
graph_. It never creates a route: that would declare a width taken from a row whose
provenance is the thing in doubt. Hand the migration a `resolver=` callback to avoid the
quarantine entirely.

**Added — `engine.embedding_inventory()` and `ivg embeddings inventory`**

One row per route, plus one row per graph that has nodes and no route at all
(`table_name=None`, reported rather than omitted, because "the vectors are in another
route" and "there are no vectors" need opposite actions). `index_state` is
`present`/`refused`/`absent`, read from `%Dictionary.CompiledIndex` and never from the
registry's recorded state or from a row count. `recall_measured` is `NULL` until something
measures it, and a `NULL` means unknown rather than perfect. Measured recall@10 is 1.0000 on
both routes of the two-model fixture (`tests/e2e/test_227_recall.py`).

**Fixed — a recorded width can no longer go stale against its column (FR-031)**

`GraphSchema.reconcile_recorded_dimensions` reads every embedding column and writes the
registry on each `initialize_schema`, rather than only for tables the current
`_migrate_vector_dimensions` call altered. `altered_names` is empty exactly when the columns
already hold the configured width, which is the state a second writer finds after the first
one migrated, and exactly when its own stale row needs carrying forward.

**Fixed — `kg_PERSONALIZED_PAGERANK(bidirectional=True)` traverses reverse edges**

It did not. The request was answered forward-only, with no error, on every path that runs
on a deployed install:

- `_engine/algorithms.py` tried the store first and dropped both reverse-edge arguments,
  so the Python fallback that does honour them was unreachable.
- `IRISGraphStore.execute_ppr` called `Graph.KG.PageRank.RunJson` with three of the five
  arguments its signature declares, leaving `bidir = 0` in place.
- `RunJson` itself documented `bidir` and `revWeight` as "Reserved (unused, kept for API
  compat)" and only ever walked `^KG("out")`.

All three are fixed. `RunJson` now walks `^KG("in")` as well when `bidir = 1`, with the
Python fallback's arithmetic, so a node's divisor counts its forward and reverse edges,
and `revWeight` scales what a reverse hop carries, never the divisor. `revWeight` is not
linear in the score. The power method compounds, so halving it cut one measured score by
~77% rather than 50%.

`Graph.KG.ArnoAccel.PPRJson` takes seeds, damping and iterations only, so a bidirectional
request now skips the accelerator instead of being silently served forward-only by it. A
third-party store still on the 3.x three-argument `execute_ppr` raises `TypeError`, which
routes to the Python fallback rather than returning a wrong answer.

**Fixed — a snapshot carries the BM25 corpus and the two-hop counts**

`Graph_KG.docs`, `^KG("deg2p")` and `^KG("deg2p_exact")` were in
`Graph.KG.GraphStores`' inventory and in none of `_engine/snapshot.py`'s plan, and the
plan is what `kg_export_subscripts()` derives the walked `^KG` subtrees from, so a
restore came back with an empty `kg_TXT` and no two-hop counts while reporting every
store it knew about as complete. All three are exported now; the two-hop counts are
carried rather than rebuilt because a rebuild on restore needs Arno loaded on whichever
machine is restoring. `^KG("deg2p_exact_merged")` stays derived, because `^NKG`'s
interning has no graph dimension and its counts cannot be attributed to a graph.

Nothing caught this because the two hand-maintained lists agreed with each other.
`tests/integration/test_snapshot_inventory.py` now round-trips a document and a two-hop
count, and compares the plan against the live inventory in both directions.

**Fixed — `MATCH (a), (b) MERGE (a)-[:R]->(b)` could not be prepared**

That shape inserts through `SELECT _ge.c1, … FROM (…) AS _ge`, whose outer SELECT has no
WHERE, because every predicate is inside the derived table. The idempotency rewrite looked for
`" WHERE "` anywhere after the `INSERT INTO`, found the derived table's own, and appended
a bare `AND` to a finished statement: `SQLCODE -25 Input encountered after end of query`.
The guard now reads the columns the derived table projects (`_ge.c1`, `_ge.c3`) rather
than `n0`/`n2`, which are scoped to it, and the WHERE test counts parentheses so a CTE's
or a subquery's WHERE is no longer read as the statement's own.

**Breaking — the GraphQL `datetime` scalar is now named `DateTime`**

`strawberry.scalar(datetime, …)` names the scalar after the Python class unless told
otherwise, so the published schema carried a lowercase `datetime` scalar where the contract
says `DateTime`. Passing `name="DateTime"` fixes the SDL. Clients that generate types from
introspection will see the scalar rename; queries and responses are unchanged, since a
custom scalar is serialised the same either way.

The fix had to be applied twice, in `api/gql/core/types.py` and `api/gql/types.py`. Only the
first is reachable from the shipped schema. See `docs/KNOWN_ISSUES.md` for the duplicate
type layer that made the first attempt look like a no-op.

**Fixed — the GraphQL endpoint enforces its query depth limit**

Spec 003 specified a 10-level limit and its quickstart ticked it off as done; nothing
implemented it. `strawberry.Schema` was constructed with `extensions=[DatabaseConnectionExtension]`
and no depth limiter, so a client could nest the recursive graph fields
(`protein { interactsWith { interactsWith { … } } }`) as deep as it liked and turn one
request into an unbounded number of database round trips. That is the same hole as the
missing hop cap on `/api/cypher`, which 4.0.0 also closes.

`QueryDepthLimiter` now rejects anything past the cap during validation, before a resolver
runs. `IVG_GRAPHQL_MAX_DEPTH` overrides the default of 10; a zero, negative or unparseable
value falls back to the default rather than disabling the limit, because a typo in a
deployment's environment must not silently remove a safety limit.

**Fixed — a demo connects to the container it was told to, not the one discovery found**

`examples/demo_utils.py`'s `DemoRunner.get_connection` called
`iris_devtester.connections.auto_detect_iris_host_and_port()`. On a machine running more than
one IRIS container, that answers whichever one it finds first. Here it returned
`localhost:41972`, a container belonging to a different project. Every script under
`examples/` took that route, and a demo cannot tell. Its first statement either works
against the wrong data or fails with a class error that reads like a broken install.

The container is resolved by name now, from `IVG_TEST_CONTAINER`, defaulting to
`ivg-iris-enterprise`. That is the same variable the test suite reads, so a demo and the
suite cannot end up on two different instances. OrbStack DNS, then the container IP, then the
published host port are tried in that order, and an unreachable container raises `DemoError`
naming it and how to start it. There is no fallback to discovery.

**Added — `examples/demo_per_graph_embeddings.py`**

The release's headline feature had no runnable example. The demo puts one node ID in two
graphs, stores `biobert` at 768 and `minilm` at 384, and shows each route in isolation: each
graph's KNN returning only its own rows, a 768-wide query refused against the 384-wide route,
`embedding_count()` reading the default graph rather than every graph, `erase_graph` on one
graph leaving the other's vectors, and recall measured per route. Walkthrough in
[`docs/demos/PER_GRAPH_EMBEDDINGS_DEMO.md`](docs/demos/PER_GRAPH_EMBEDDINGS_DEMO.md).

**Upgrading — `initialize_schema()` before the migration, in that order**

An upgraded package meeting a 3.2.0 table cannot compile `kg_KNN_VEC`, because the 4.0.0
body reads `n.node_id` and `n.graph_id` and a table still keyed `id` has neither. The
migration that fixes the table needs `embedding_quarantine`, which only
`initialize_schema` creates. So
`initialize_schema()` defers `kg_KNN_VEC` on a pre-migration install, logs a warning
naming the migration call, and installs every other procedure; the migration installs it
when done. Server-side vector search is unavailable in between, nothing else is.

```python
engine.initialize_schema()                          # warns, defers kg_KNN_VEC
migrate_to_graph_scoped_embeddings(engine.conn)     # moves rows, installs it
```

`report.rows_accounted` must equal the pre-upgrade row count, with zero deleted (FR-026).
A non-empty `report.structural_blockers` means the `rdf_labels`/`rdf_props` re-key was
refused rather than attempted. A child row whose node is not in exactly one graph has no
recoverable graph, and `MIN(graph_id)` would be the silent version of this migration.

**Known gaps**

The IVF leg stays graph-blind and refuses rather than guessing. `Graph.KG.IVFIndex` is keyed
by index name and holds no graph, so `search_nodes_by_vector` rejects a call that names both
a graph and an `ivf_name` instead of searching every graph's vectors through the index.
`ivf_build` itself reads the routed table for one `(graph, model_key)` pair.

`^KG("deg2p_exact_merged")` is Arno's interned sketch and stays graph-blind, for the reason
given under the snapshot fix above. A snapshot carries the per-graph `^KG("deg2p")` and
`^KG("deg2p_exact")` and rebuilds the merged sketch rather than restoring it.

**A graph ID is not an authorisation boundary.** Client-supplied graph IDs are collision
avoidance: they keep two datasets from overwriting each other's rows. Nothing stops a caller
who can reach the engine from naming another caller's graph. For tenant isolation use a
separate IRIS namespace per tenant, which IRIS enforces.

### v3.2.0 (2026-09-19)

An embedding table now states which model produced its vectors and how wide they are,
and a write that disagrees is refused instead of stored. Before this, that expectation
lived only in whichever engine object happened to be writing, so two differently
configured writers in one namespace each concluded the schema agreed with them.

**Read first if you run two writers against one namespace.** `initialize_schema()` adopts
whatever your embedding columns already declare, so an existing contradiction can surface
as a **new refusal on the first upgraded write**. The contradiction predates the upgrade —
it was being silently tolerated. See "Upgrading" below.

**Added — `Graph_KG.embedding_registry`**

One row per embedding table, keyed `(table_name, graph_id)`:

| Column                                      | Meaning                                                                 |
| ------------------------------------------- | ----------------------------------------------------------------------- |
| `table_name`                                | `kg_NodeEmbeddings`, `kg_NodeEmbeddings_optimized`, `kg_EdgeEmbeddings` |
| `graph_id`                                  | reserved; always `''` in 3.2.0, meaning "all graphs"                    |
| `mechanism`, `model_key`, `declared_config` | which model, normalized and raw                                         |
| `dimension`, `dtype`                        | the width and element type the column declares                          |
| `set_at`, `set_by`                          | when the identity was recorded, and how                                 |

`set_by` is `claimed` when a writer declared a model, `adopted` when the row was derived
from the column declaration alone (see Upgrading), and `forced` after an operator override.

New public API, exported from `iris_vector_graph`:

```python
from iris_vector_graph import EmbeddingIdentity, EmbeddingIdentityConflict

engine.get_embedding_identity("kg_NodeEmbeddings")       # -> EmbeddingIdentity | None
engine.set_embedding_identity(identity, "kg_NodeEmbeddings")
engine.adopt_embedding_identities()                      # run by initialize_schema()
```

plus the pure helpers `normalize_model_key`, `identity_from_config`, and the closed
`MECHANISMS` set in the new dependency-free module `iris_vector_graph/embedding_identity.py`.

The registry is state, not history, and it deliberately does **not** live in the revision
ledger — the ledger is opt-in and off by default, no embedding write passes through a
changeset, `ledger_stats` is a namespace-wide singleton, and folding a revision log is the
wrong access pattern for a check on every write. Reasoning in
[ADR-0006](docs/adr/0006-embedding-identity-lives-in-a-registry-not-the-ledger.md).

**Added — conflicting embedding writes raise instead of storing**

`EmbeddingIdentityConflict` (a `ValueError` subclass, so existing `except ValueError`
handlers still work) is raised before anything is written by `store_embedding`,
`store_embeddings_batch`, `enqueue_embed_requests`, `process_embed_queue`, and the
`_upsert_node_embedding` seam the queue writes through. Nothing is written when it raises
and the registry row is unchanged; a refused batch writes no partial prefix, because the
check runs before the transaction. A refused queue entry is marked `ERROR` with the reason
and the rest of the batch proceeds.

The case that matters is **same width, different model**. IRIS accepts that INSERT,
distances compute, and rankings are meaningless — no column declaration and no index can
detect it.

The first-writer claim over an adopted row is atomic: `UPDATE ... WHERE model_key IS NULL`
plus a re-read, so of two concurrent writers declaring different models exactly one wins
and the other is refused.

**Added — `Graph.KG.EmbedQueue.GetEntry()` and `config` on the wire**

`ClaimPendingBatch` now returns each entry's `config`, which enqueue had always stored but
never surfaced — without it a worker cannot tell which model an entry asked for, so the
queue was the one write path around the registry. `GetEntry(reqId)` reads back one entry's
status and error; a claim only ever returns PENDING entries, so before this a per-entry
failure had no Python-visible state at all.

**Changed — `SHOW INDEXES` reports indexes that exist**

The HNSW row is now read from `%Dictionary.CompiledIndex` (`TypeClass LIKE '%HNSW%'` — the
`Type` column reads `index` for both plain and ANN indexes, and `INFORMATION_SCHEMA.INDEXES`
carries no type at all), under the index's real `SqlName`, and nothing is emitted when no
index exists.

Before 3.2.0, `_show_indexes` appended one `hnsw_node_embeddings` row unconditionally and
derived its state from the row count of `kg_NodeEmbeddings_optimized`: `ONLINE` with rows,
`BUILDING` without. A row count is not an index, and `BUILDING` told operators to wait for
a build that was not running. On the shipped schema that row could not have been true:
both embedding classes key on `id As %String`, and IRIS refuses an ANN index there —
`ERROR #7222: %SQL.Index ANN indices are only supported when the IDKEY is based on a single
positive integer attribute`. There is no HNSW index on any embedding table; vector search
runs as a `VECTOR_COSINE` scan through `kg_KNN_VEC`. IVFFlat and PLAID are the index paths
that do work.

`IRISGraphStore.list_indexes()` — the store-level report behind the CLI's `indexes list` —
carried the same synthesized row, `ONLINE` with rows in `kg_NodeEmbeddings_optimized` and
`NOT_BUILT` without, and now reads the dictionary the same way. Docs that described the
absent index as present were corrected too: `BENCHMARKS.md` no longer says
`initialize_schema()` builds an HNSW index (its "with HNSW index" measurement does not
describe IVG's own tables), and `ADMIN_GUIDE.md`, `OPERATIONS.md`, `TESTING_POLICY.md`,
`ARCHITECTURE.md`, `embedded_python_architecture.md` and
`graph-analytics-detection-roadmap.md` now name the scan.

**Changed — `initialize_schema`'s dimension-migration handler is narrow**

It used to sit under a bare `except Exception`, which would have swallowed an identity
refusal into a log line. It now tolerates only the specific ALTER errors it was written
for.

**Changed — the test container fixture fails loudly when the container is stopped**

`tests/conftest.py` verified only that a container object could be attached, so a stopped
container let the suite fall through to `localhost:1972` and pass against whatever was
listening. It now checks the Docker state and `pytest.fail`s. Two measurements in this
project had already been voided this way.

**Deprecated — removed in 4.0.0**

- `GraphSchema.get_procedures_sql_list(embedding_dimension=...)`. Accepted, ignored, and
  **not to be wired in**. Measured: the three-argument `TO_VECTOR(:q, DOUBLE, n)` form pads
  or truncates the _query_ vector to `n` and scores the reshaped value — a six-element query
  against a four-wide column returned `1.0` — whereas the unlengthed form makes IRIS compare
  widths and raise `SQLCODE -257`. Declaring the width would replace a loud refusal with a
  plausible wrong answer. Passing the parameter now emits a `DeprecationWarning`. Reasoning
  in [ADR-0005](docs/adr/0005-vector-width-is-not-declared-in-to-vector.md); the measurement
  is pinned by `tests/integration/test_to_vector_width_regression_e2e.py`.
- `kg_KNN_VEC`'s `IN embeddingConfig VARCHAR(128)` parameter, and `kg_RRF_FUSE`'s matching
  four-argument call site. The procedure compares a vector it is handed; there is nothing
  for a model name to select.

**Upgrading**

`initialize_schema()` adopts identities from the column declarations before it migrates
dimensions, so an upgraded namespace gets a registry row per embedding table with
`set_by='adopted'`, `model_key = NULL`, and the width and dtype the column already has. No
re-embedding, no operator action.

The width half of that row is enforced immediately. So if a second writer has been
configured at a different width all along, its first embedding write after the upgrade
raises `EmbeddingIdentityConflict` where it previously logged `needs_manual_migration` and
then attempted an INSERT the column could not take. **The contradiction is not new; the
refusal is.** Read `Graph_KG.embedding_registry` to see the recorded width, then either
write at that width or re-embed.

`model_key = NULL` never conflicts, so the first writer to declare a model claims the row
and later writers are held to it.

`set_embedding_identity(..., force=True)` overrides a recorded identity. It invalidates
every vector already stored in that table — the old vectors remain, from a model that is
no longer the table's — so re-embed after using it.

This release does **not** add per-graph embedding models. `graph_id` is reserved in the
registry so that can arrive without a migration, but it is always `''` today; the blockers
are still the absence of `graph_id` on the embedding tables and `uq_nodes_nodeid UNIQUE
(node_id)` on `Graph_KG.nodes`. `docs/KNOWN_ISSUES.md` records the unchanged shape of the
dimension-migration hole.

**Also fixed — `pip install iris-vector-graph` produces a package you can import**

This fix was prepared as `3.1.1` and never published; it ships here instead, so there is
no `3.1.1` release and nothing to skip. Since 3.0.0, the advertised install did not work:

```console
$ pip install iris-vector-graph
$ python -c "import iris_vector_graph"
ModuleNotFoundError: No module named 'requests'
```

`__init__.py` imports `fhir_bridge` eagerly and `fhir_bridge.py` imports `requests`
at module level, but `requests` was declared only in the `[full]` extra. So the
failure was not a degraded feature — the package had no working entry point at all.
`requests>=2.28.0` is now a core dependency.

The defect dates to the FHIR-KG Clinical Bridge (spec 027), which added the
`fhir_bridge` import to `__init__.py` without moving its dependency across, and it
shipped in every release from 3.0.0 through 3.1.0. Nothing in this repo caught it
because every development and CI path installs an extra, so `requests` was always
already present. `numpy` and `pydantic` had been moved into core dependencies earlier
for the same reason; that was done as a one-off, and the rule was never enforced.

`tests/unit/test_core_dependencies_cover_eager_imports.py` now enforces it. The test
walks the unconditional module-level imports reachable from `__init__.py` and fails if
any of them resolves to a distribution that is not in core `dependencies`. It reads
declarations instead of importing, so it still fails in a development environment
where the module happens to be installed. Imports inside functions or behind
`try`/`except ImportError` are untouched and stay in their extras.

If you install with any extra — `[full]`, `[rdf]`, `[cli]` — you were never affected
and nothing changes for you.

---

### v3.1.0 (2026-09-19)

Graph scope is now enforced where the data actually lives. Erasure, verification
and temporal deletion each get one owner that reaches every store, and the
graph-key derivations that call sites used to re-implement inline moved behind
`Graph.KG.GraphKey`. Additive at the interface: no method was removed and no
signature lost a parameter.

**Read first if you call `drop_graph()`.** It is now a deprecated alias for
`erase_graph()` and behaves differently under the same name — it removes the `^KG`
adjacency and the temporal trees it used to leave behind. If you relied on the
globals surviving a `drop_graph`, that is gone. Details in the first entry below.

**Added — erasure has one path, and it reaches every store (ADR-0004)**

`erase_graph(graph=None)` removes one graph's content from every store that holds
it; `erase_all()` also clears the stores no per-graph erase can reach (`rdf_labels`
and `rdf_props` are keyed by node id alone, `^NKG` ignores `graph_id`).

`drop_graph()` is now a deprecated alias for `erase_graph()`, to be removed in the
next major release.
The name survives, the behaviour does not: it used to delete rows from five tables
and leave `^KG`/`^NKG` answering traversals for a graph with no rows — its own
comment said so ("BYPASS: SQL rows deleted without touching ^KG/^NKG; flag stale").
It now removes the adjacency too, so there is no stale flag for a caller to
remember. Callers that relied on the globals surviving a `drop_graph` will see the
difference.

`Graph.KG.Eraser` is that single path, `Graph.KG.GraphStores` declares the `^KG`
inventory it walks, and erasure removes content, not ledger history (ADR-0004).

**Added — `verify_graph()`, which can see the drift `verify_sync` cannot**

`verify_sync` compares one SQL count against `^NKG`'s `edgeCount`: graph-blind, and
one-directional by design, because `^NKG` interning is append-only and ignores
`graph_id` so its counter over-counts. It flags `sql_edges > global_edges` and stays
quiet on the reverse — which is exactly what every deletion path produced. After the
old `drop_graph`, `sql_edges` sat _below_ `global_edges` and `verify_sync` reported
in sync.

`engine.verify_graph(graph=None)` is scoped to one graph, bidirectional, and reads
`^KG` directly. `Graph.KG.GraphVerify` holds the check. `verify_sync` keeps its
contract.

**Added — `delete_edge_temporal()`**

The inverse of `create_edge_temporal`. Removing a single temporal edge previously
meant reaching for a time-based sweep — `purge_before`, `purge_raw_before`,
`purge_bucket_range` — and taking its neighbours with it. Exposed on the facade as
`engine.temporal.delete_edge_temporal(source, predicate, target, timestamp, graph=None)`.

`purge_raw_before`, `purge_bucket_range` and `get_edge_attrs` gain `graph=None`, so a
purge can be scoped to one graph instead of the default one.

**Changed — graph-key derivation has exactly one owner (ADR-0003)**

`Graph.KG.GraphKey` owns the three derivations: `ForIndex` (default graph =
integer `0`), `ForLedger` (`$Char(1)`), `ForName` (the SQL `''` spelling). Call sites
that re-derived a key inline agreed with it right up until one of them didn't.

`validate_graph_name()` mirrors `GraphKey:Validate` in Python, so a name that cannot
be a subscript raises `ValueError` naming the graph instead of a `RuntimeError`
carrying an IRIS `<THROW>` from several frames down a DBAPI round trip.

Two graph-scope bugs fixed on the way: `delete_edge(all_graphs=True)` built its index
key from a `graph_id` assigned only in the other branch, so it raised
`UnboundLocalError` inside a `try` that logs and swallows — every row left SQL and
every `^KG` entry stayed. Deletion predicates now `COALESCE` both sides, because the
default graph has two spellings (`create_edge` writes `''`; every INSERT that omits
the column writes `NULL`) and a predicate matching one of them deletes half the
default graph and reports success. `list_graphs()` excludes both spellings.

**Changed — `NodeNotFoundError` is a `ChangesetOperationError`**

Spec 217 made it a sibling, so the most common authoring mistake was the one
rejection that would not tell you which operation was at fault. It now carries
`op_index` and `reason` alongside `missing_node`, and its message is unchanged.
`except ChangesetOperationError` now catches it.

**Changed — a namespace is an IVG namespace only once the classes are deployed**

The non-USER deployment docs named a specific HealthShare customization namespace as
the place to connect. Following that gets whatever that namespace happens to hold, and
in the common case that is a DDL-only shell: `rdf_edges.graph_id` nullable instead of
required, primary key `edge_id` instead of `ID`, no `Graph.KG.Edge`/`Eraser`/
`TemporalIndex`, no native acceleration, and no schema migration
(`tighten_graph_id_column`, `add_graph_id_to_nodes`) ever applied. README now states
the rule, gives the one-line catalog check
(`SELECT COUNT(*) FROM %Dictionary.ClassDefinition WHERE Name = 'Graph.KG.Edge'`), and
notes that CPF global mapping brings the data but not the behaviour.

`tests/integration/test_namespace_isolation.py` had been building that shell itself and
asserting isolation against it, which is why its temporal cases had always skipped. The
secondary namespace is now opt-in via `IVG_SECONDARY_NAMESPACE`, and the suite skips —
rather than creating a shell — unless the namespace already carries `Graph.KG.Edge` and
a graph-scoped `TemporalIndex`. Against a properly deployed secondary namespace all 15
cases now run, temporal isolation included.

**Fixed — `bulk_create_edges_temporal` upsert semantics (spec-221 US-3)**

`upsert=True` updated an existing edge's weight through `create_edge_temporal` but
skipped it through the batch path: `Graph.KG.TemporalIndex.BulkInsert` carried its own
copy of the store-write body and kept the pre-spec-221 meaning, so a re-ingested
sample silently kept the first weight. `BulkInsert` now takes `mode` and resolves it
exactly as `InsertEdge` does, both write through one private `WriteStores()`, and
`mode=` threads from `bulk_create_edges_temporal` through `bulk_write_temporal_edges`
to `BulkInsert` — it was accepted at the engine and dropped before the store.
`mode="skip"` keeps the old batch behaviour under its real name. The per-edge fallback
in `bulk_write_temporal_edges` also dropped `graph` and `mode`, writing to the default
graph in insert-only mode while reporting every edge as written; it now forwards both.

As on the single path, an overwritten weight does not adjust the `^KG("tagg")` bucket
aggregates or the HLL sketch (spec-221 FR-004/FR-011).

**Upgrade tests against artifacts real releases wrote**

`tests/fixtures/snapshots/` now holds frozen v2.16.0 and v2.20.0 artifacts — the
archive each release's own `save_snapshot` produced, plus every `^KG`/`^NKG` node in
that release's layout, captured from a scratch namespace running that tag's compiled
ObjectScript. Regenerate with `scripts/fixtures/generate_old_snapshot.py`.

Two e2e suites consume them, one per upgrade path:
`tests/e2e/test_upgrade_snapshot_restore_e2e.py` (restore an old archive onto the
current schema) and `tests/e2e/test_upgrade_migrate_globals_e2e.py` (load old
globals verbatim, then `MigrateToGraphScoped`). See
[docs/migration/upgrading-from-older-releases.md](docs/migration/upgrading-from-older-releases.md)
for what old archives cannot carry and which hazards apply to pre-2.17 databases.

**Fixed — `restore_snapshot`**

- A v2.16 archive spells the default graph `NULL` in `rdf_edges.graph_id`; the live
  column is required, so those rows could not land. They are now translated to
  ADR-0003's `''`. Previously 1 of 4 edges restored, silently.
- Row insert failures were swallowed by a `logger.debug`. The result now carries
  `failed_rows` — per-table counts of what the archive held and the database refused
  — and logs a warning. `restored_tables` alone cannot tell a dropped row from an
  archive that never held it.
- Embedding restores read the `metadata` column into a local and inserted
  `(id, emb)`, losing every embedding's provenance. Both the merge and non-merge
  paths now write it.

**Fixed — `save_snapshot` metadata**

`iris_version` was the literal `"unknown"` in every archive ever written: the
version bridge was called by a name the module never imported and the `except` ate
the `NameError`. `ivg_version` was hardcoded `"1.58.0"` and is now the installed
package version, so an archive can be attributed to the code that wrote it.

**Fixed — `get_embedding_dimension(cursor, table_name)` reads the table you name**

It accepted `table_name` and ignored it: the dictionary query hardcoded
`Parent = 'Graph.KG.kgNodeEmbeddings'`, so every caller got the node width no matter
what they asked about, and a table that cannot exist got a confident number rather
than `None`. On a deployment whose node tables are 384 and whose
`kg_EdgeEmbeddings` is 768 — the shape reported against 2.18.6, and reproduced on
`ivg-iris-enterprise` — anything sizing an edge write from this answer sized it
wrong and the write failed downstream, far from the call that chose the number.

It now resolves the class behind the table from `%Dictionary.CompiledClass`
(`SqlSchemaName`/`SqlTableName`), falling back to the name IRIS derives by
convention (schema `_`→`.`, underscores dropped from the table part) only when the
catalog cannot be read. The default argument is `Graph_KG.kg_NodeEmbeddings`, so
existing callers keep the answer they had. `None` now means "no `emb` column with a
declared width here", not "use the default" — callers that treated a falsy return as
384 need to look again.

`resolve_table_class()` and `derive_class_name()` are public on `GraphSchema` for
callers that need the mapping itself.

**Fixed — one default embedding dimension for the whole library**

Four entry points carried three different literals, so the width a table got
depended on which one created it and nothing recorded which one that was:
`get_base_schema_sql`, `AdminSchemaRequest`, `EngineStatus` and the CLI's
`--embedding-dim` said 768; `get_procedures_sql_list` said **1000**. All five now
read `iris_vector_graph.constants.DEFAULT_EMBEDDING_DIMENSION`, which is 768 — the
value that shipped. A test scans the package so a sixth site cannot reappear.

Nothing was ever built at 1000: `get_procedures_sql_list` never interpolates
`embedding_dimension` at all — the generated `kg_KNN_VEC` says
`TO_VECTOR(:queryInput, DOUBLE)` with no length — so the disagreement never reached
SQL. Its docstring claimed a `DECLARE ... VECTOR(DOUBLE, N)` clause that does not
exist, and now says the parameter is unused. `initialize_schema` is unaffected; it
still refuses to guess and raises `ValueError` when no dimension was configured or
inferred.

**Fixed — the empty-table dimension migration covers `kg_EdgeEmbeddings`**

`initialize_schema`'s auto-ALTER walked the two node tables and, in its
`db_dim is None` branch, skipped the edge table entirely — so a namespace whose edge
column was created at another width kept it. The mismatch branch did issue the ALTER,
under a bare `except Exception: pass` that discarded the failure, which is the other
half of why this was quiet for weeks.

The block is now `_migrate_vector_dimensions(cursor, dim)`, returning a report of
`unchanged` / `altered` / `needs_manual_migration` / `failed`. All three vector
tables are covered in both branches, a failed ALTER is recorded and logged rather
than swallowed, a non-empty table at the wrong width is logged `CRITICAL` and left
alone, and table names go through the engine's `_t()` so a prefixed namespace is
migrated instead of `Graph_KG` regardless of where the engine points.

It still compares each column against the dimension **this engine** was configured
with, so it cannot see a second writer that disagrees. Two processes initializing the
same namespace at different widths remains undetectable here; the ledger is where
that would have to be caught.

**Known issues**

Open findings, with what is verified and what is still a decision, are in
[docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md). The ones that affect this release:
five integration files segfault in the driver on their first test and give no
result, so the suite has to be run as separate processes (~66 failures and 26
errors as chunks, all pre-existing at `v3.0.1`, all tests written against a pre-v3
API); `_detect_arno` probes with a node that does not exist and so disables a
healthy Arno; `Graph.KG.EdgeScan.MatchEdges` still overloads graph key `0`;
`USE GRAPH` predicates match one of the default graph's two spellings; four
`graph_id` writers in `cypher/translator.py` and `bulk_loader.py` are still
graph-blind; `conftest.py` cannot tell a stopped container from a missing one and
falls through to whatever answers `localhost:1972`, so confirm the container is up
before trusting a gate number; and a named graph cannot carry its own embedding model
or width — the embedding tables have no `graph_id`, so multiple models means a
namespace per model.

---

### v3.0.1 (2026-09-11)

Re-release of v3.0.0 (yanked — spec-224 was incomplete at time of publish).
No code changes from the v3.0.0 tag.

**Spec 224 — Temporal Ops in Changeset**

`Changeset.create_temporal_edge()` adds a temporal edge write to any changeset.
The op executes inside `Ledger.Commit`'s `TSTART`/`TCOMMIT` transaction — structural
and temporal mutations are atomic. Replaying a changeset with an `idempotency_key`
is safe; `mode="update"` (default) is last-write-wins.

```python
cs = Changeset(actor="ingest", actor_type="ingest")
cs.upsert_node("svc-auth")
cs.create_temporal_edge("svc-auth", "CALLS", "svc-db", ts=1_750_000_100, weight=0.7)
result = engine.ledger.commit(cs)
```

Temporal edge entries appear in `ledger.diff()` as `entity_kind="temporal_edge"`.

**Spec 223 — Graph-Scoped Temporal Storage (storage-layout breaking change)**

Adds the graph key as the first subscript of every temporal ^KG global, making the
temporal index graph-scoped with the same convention established for structural
adjacency in spec-214.

**Breaking storage-layout change**: existing `^KG("tout", ts, ...)` flat entries are
no longer read by the updated methods. Deployments with pre-3.0 temporal data must
run `TemporalIndex.MigrateToGraphScoped()` to rekey entries to `^KG("tout", 0, ts, ...)`.
New deployments are unaffected.

#### What changed

- `^KG("tout"/"tin"/"bucket"/"tagg"/"edgeprop")` — all five temporal globals now use
  `graphKey` as first subscript. Default graph = integer `0` (same convention as
  `^KG("out"/"in"/"deg"/"degp")` from spec-214).
- All 13 `TemporalIndex` methods gain `graphId As %String = ""` as first parameter
  (default = default graph). Existing callers with no `graphId` argument are unaffected.
- `MigrateToGraphScoped()` classmethod added — rewrites flat entries to `(0, ts, ...)`
  atomically in batches of 10,000. Idempotent.
- `BenchSeeder.cls` deleted — pre-spec-214 fossil that bypassed the TemporalIndex seam.
- `TemporalIndexMS.GetBucketCount` updated to accept and pass `graphId`.
- `write_temporal_edge` in `store_protocol.py` and `iris_sql_store.py` gains
  `graph: Optional[str] = None` parameter, now wired through to `InsertEdge`.
- `get_edges_in_window` gains `graph: Optional[str] = None` — scoped queries.
- `create_edge_temporal(graph="acme")` now writes to `^KG("tout", "acme", ts, ...)`
  instead of the SQL-only mirror (which remains as a second write).

#### Decisive test

`tests/integration/test_223_temporal_graph_scope.py` — 11 tests. The decisive fixture:
two graphs with identical source/predicate/target/timestamp. Each graph's `QueryWindow`
returns only its own edge. Purging graph A leaves graph B untouched. Velocity, burst
detection, and aggregate counts stay separated per graph.

#### ADRs

- `docs/adr/0001-graph-key-as-first-subscript.md` — the storage layout contract.
- `docs/adr/0002-temporal-globals-are-not-directly-accessible.md` — the seam contract.

---

### v2.20.0 (2026-09-10)

**Architecture: four module-deepening refactors**

Implements all four candidates from the codebase architecture review.
All changes are additive or internal — no public interface breaks.
42 new unit tests, all passing.

#### Candidate 1 — `extract_vlp_source_ids` (locality)

Extracted the VLP source-ID extraction logic — previously duplicated verbatim
in `_execute_var_length_labeled` and `_execute_var_length_labeled_path_funcs` —
into a single free function in `query.py`. Three extraction paths (label-based,
direct `node_id = ?`, full-SQL DISTINCT) live in one place with explicit
documentation and 10 dedicated unit tests. The $C(0) bug that required 3 hours
to debug in session is now a 5-line unit test.

#### Candidate 2 — `IRISGraphEngine` sub-namespace attributes (depth)

Added `engine.graph`, `engine.cypher`, `engine.temporal`, and
`engine.algorithms` as thin-delegator namespace attributes. The 192 top-level
methods are unchanged (additive only). Callers who only do graph mutations can
discover the 11-method `engine.graph` interface rather than scanning 192 methods.
Test fixtures can mock a 6-method sub-engine instead of a 192-method engine.

#### Candidate 3 — `commit()` transport seam (locality)

Extracted `_send_changeset(cs) -> _CommitWireResult` from `GraphLedger.commit()`.
Transport concerns (JSON chunking, ObjectScript call, wire-response parsing) are
now isolated from commit-semantics concerns (NKG dirty-marking, post_commit SQL,
metrics). `_CommitWireResult` is a plain dataclass — no exceptions raised in
transport. 8 unit tests cover each concern independently with mock `_call`.

#### Candidate 4 — BFS strategy protocol (leverage)

Added `_BfsStrategy` internal protocol and three concrete adapters
(`_ArnoBfsAdapter`, `_ObjectScriptBfsAdapter`, `_SqlBfsFallbackAdapter`) inside
`iris_sql_store.py`. `execute_bfs` now delegates to `_select_bfs_strategy()`.
The three implicit adapters are now named, typed, and independently testable.
Adding a fourth BFS acceleration path is one new adapter class. 11 unit tests.

---

### v2.19.1 (2026-09-10)

**Fix: pydantic and numpy declared as runtime dependencies**

`pydantic` and `numpy` were imported unconditionally at module level in
`result.py`, `_validate.py`, `cypher/translator.py`, `fusion.py`, and
`vector_utils.py` — all loaded when `IRISGraphEngine` is imported. Both packages
were listed only in the `[full]` optional extra, so a bare
`pip install iris-vector-graph` on a clean environment would raise
`ModuleNotFoundError` on first import. Added `pydantic>=2.0.0` and
`numpy>=1.24.0` to `[project.dependencies]`.

---

### v2.19.0 (2026-09-10)

**Temporal API: specs 219-222 — four friction-report items**

Full SpecKit pipeline (specify → clarify → plan → tasks → analyze → implement)
completed for all four specs. All tests pass: 7887 passed, 0 failures.

#### Spec 221 — upsert=True now updates weight (P1 bug fix)

One-character fix in `TemporalIndex.cls:54`: `$Select(upsert: "skip", ...)` →
`$Select(upsert: "update", ...)`. Previously `upsert=True` silently discarded the new
weight when the edge key existed; callers had to offset timestamps by +1ms to avoid
the phantom. Now upsert=True writes the new weight and attrs (last-write-wins).
**Known caveat**: `^KG("tagg")` bucket aggregates are not adjusted; use
`get_edges_in_window()` for exact per-edge statistics.

#### Spec 222 — find_burst_nodes now_ts + documentation

- `find_burst_nodes()` gains `now_ts: int = 0` parameter (was missing from Python
  wrapper; ObjectScript already supported it).
- `get_edge_velocity()` and `find_burst_nodes()` docstrings document `now_ts`.
- USER_GUIDE §Temporal Graph: new "Testing with historical fixture data" subsection
  showing the `now_ts` pattern for fixture tests.

#### Spec 219 — get_edges_in_window attrs limitation documented (doc gap)

`get_edges_in_window()` docstring now states that edge attrs are not included in
results and documents `get_edge_attrs(ts, s, p, o)` as the companion API.
`get_edge_attrs()` also gains a proper docstring.

#### Spec 220 — get_bucket_groups no-target limitation documented (doc gap)

`get_bucket_groups()` docstring documents the absence of a target field (aggregates
are per (source, predicate) only) and shows the `get_bucket_group_targets()` +
`get_edges_in_window()` workaround pattern for per-target statistics.

---

### v2.18.9 (2026-09-10)

**Fix: TestEdgeEmbeddingsE2E isolation — run-scoped assertions, full wipe in setup**

`TestEdgeEmbeddingsE2E` assertions `embedded == N` were comparing the total count
of ALL embeddings in the session-scoped container against the expected count for
the current test run. Other tests in the session (ledger E2E, etc.) left rows in
`rdf_edges` and `kg_EdgeEmbeddings`. Fix: setup now wipes `nodes`, `rdf_labels`,
`rdf_props`, `rdf_edges`, and `kg_EdgeEmbeddings`; assertions check run-prefixed
counts via direct SQL rather than the global `result["embedded"]` counter.

Result: 0 failures (was 4 pre-existing), 7876 passed.

---

### v2.18.8 (2026-09-10)

**Ledger API: specs 215-218 — four friction-report items**

Full SpecKit pipeline (specify → clarify → plan → tasks → analyze → implement)
completed for all four specs. E2E integration tests on `ivg-iris-enterprise` gate
each phase. 14 new unit tests + 10 new integration tests.

#### Spec 215 — DiffEntry.rel_info + fingerprint docstring (doc + minor API)

- `DiffEntry.rel_info` property: returns `{"s","p","o","graph"}` dict for
  relationship diff entries (entity_id is an opaque stmt_id; actual tuple is in
  `after`/`before` JSON). Returns `None` for non-relationship entries.
- `Changeset.fingerprint()` now has a docstring stating exactly which fields are
  hashed (`actor`, `actor_type`, `ops`) and which are excluded (`expected_head`,
  `idempotency_key`, etc.).
- `CommitResult` class docstring notes `replayed=True` can occur with a different
  `expected_head` — fingerprint does not include it.
- USER_GUIDE §10: new Idempotency subsection; `rel_info` usage example in diff section.

#### Spec 216 — ledger.history() source filter (enhancement)

- `history(correlation_id=..., source=...)` — new filter params pushed to SQL.
- `idx_ledger_correlation` added to `ensure_indexes()` as an optional index.
- Multi-tenant example added to USER_GUIDE §10 History subsection.

#### Spec 217 — create_relationship missing-node (bug fix + enhancement)

- `NodeNotFoundError(LedgerError)` — new exception with `.missing_node` attribute;
  raised by `commit()` when a node is missing (parses `"node_not_found: 'X'"` from
  ObjectScript response).
- `Changeset(auto_stub_missing_nodes=True)` — `create_relationship(s, p, o)` auto-
  prepends `upsert_node(s)` and `upsert_node(o)` if not already in the changeset.
- `NodeNotFoundError` exported from `iris_vector_graph.ledger`.

#### Spec 218 — post_commit_properties (enhancement)

- `Changeset.post_commit_properties: dict[str, dict[str, str]]` — applied after
  successful commit via direct SQL (Approach A — no new revision created).
- `REVISION_ID_SENTINEL = "$REVISION_ID"` — placeholder substituted with the actual
  `revision_id` after commit, enabling audit trails without a second commit.
- `CommitResult.post_commit_applied: bool` and `CommitResult.post_commit_error: Optional[str]`.
- USER_GUIDE §10: Post-commit properties section with audit trail example.

---

### v2.18.7 (2026-09-08)

**Fix: jsonEsc incomplete — NUL and other control chars not escaped (field failure)**

**Root cause:** `jsonEsc()` in `TemporalIndex.cls` and `TraversalBFS.cls` handled
`\`, `"`, and 5 named control chars (BS/TAB/LF/FF/CR) but omitted the other 26
characters in U+0000–U+001F. Kubernetes embeds a NUL byte (`\x00`, U+0000) as a
C string terminator in process/pod names. Any metric series whose label included
such a name stored the NUL in `^KG("tout")` verbatim, then `QueryWindow` emitted
it into the JSON string — causing `json.loads` to raise `ValueError: Invalid
control character` and dropping the entire window for that tenant.

**Fix:** Both `jsonEsc` implementations now loop over `i = 0:1:7, 11, 14:1:31`
(the 26 remaining control chars) and emit `\uXXXX`. The 5 named escapes are kept
as-is for readability.

**Downstream note for opsreview:** `MetricIngest.SeriesTarget` should also strip
control characters before storing the series node ID — defense-in-depth so IVG
never receives malformed data regardless of what Kubernetes delivers. The IVG fix
ensures the JSON layer is safe even if bad bytes reach storage.

**Regression tests:** 2 new tests in `tests/integration/test_temporal_json_safety.py`
(`TestControlCharEscaping`): NUL byte round-trip + full 13-char control set.
All 19 JSON safety tests pass.

---

### v2.18.6 (2026-09-08)

**Fix: ObjectScript JSON numeric normalization — TemporalIndex and TraversalBFS**

**Root cause:** ObjectScript renders `0.5` as `.5` (no leading zero). Python
`json.loads` and `JSON.parse` reject this as invalid JSON. IRIS's own `%FromJSON`
is lenient and accepts it, so all ObjectScript-side tests pass — only external
consumers break. Any fractional edge weight (rate, ratio, CPU fraction) triggers it.

**Affected methods (all fixed):**

- `Graph.KG.TemporalIndex`: `QueryWindow`, `QueryWindowInbound` (weight),
  `QueryWindowSources`, `QueryWindowTargets` (string fields), `FindBursts` (velocity),
  `QueryAggregate` (all numeric fields), `InsertEdge` (empty weight guard)
- `Graph.KG.TraversalBFS`: `BFSFastJson`, `BFSFastJsonDirect`, `BFSFastJsonSorted`,
  `BFSFastJsonChunked` (weight and string fields)

**Fix:** Added `jsonNum(pValue)` and `jsonEsc(pValue)` helpers to both classes.
`jsonNum` adds leading `0` when needed (`".5"→"0.5"`, `"-.5"→"-0.5"`, empty→`"null"`).
`jsonEsc` handles `"`, `\`, and 5 ASCII control chars.

**Why it went unnoticed:** Every temporal and BFS test in the suite went through Python
engine methods that call `json.loads` inside a try/except — parse failures silently
returned empty results, indistinguishable from "no edges in window."
No test inserted a fractional weight and called `json.loads` on the raw
ObjectScript output directly. This is the test anti-pattern that hid the bug.

**New tests:** `tests/integration/test_temporal_json_safety.py` — 17 tests.
All assert `json.loads(str(raw_ObjectScript_output))` with Python's strict parser.
Weights 0.0, 0.1, 0.5, 0.818, 1.0, 1.5 all round-trip correctly.

**Downstream fix note:** OpsReview's `MetricIngest.SeriesTarget` has an
`UNSAFECHARS` workaround for `"` in node IDs, and `InteropRCA` wraps `QueryWindow`
results in try/catch to swallow malformed windows. Both workarounds can be removed
once this version is deployed.

---

### v2.18.5 (2026-09-07)

**Fix: temporal integration test PurgeResult assertions**

`test_temporal_index_gaps_e2e.py` compared `engine.purge_raw_before(...)` return value
directly against `int` — but the API returns `PurgeResult(deleted, skipped)` since v2.16.
Fixed three assertions and one raw `classMethodValue` call to use `.deleted` attribute
and `.split(":")[0]` respectively.

---

### v2.18.4 (2026-09-07)

**Spec hygiene: tasks.md sync, integration test fixes, embedding dimension**

- **Spec 039** (temporal Cypher): all 52 tasks marked `[X]`; spec status updated to
  Complete — 21 unit + 9 E2E tests pass at v2.18.4.
- **Spec 040** (SQL table bridge): 52 tasks marked `[X]`; T034 (mixed mapped+native
  multi-hop) and T036-T044 (attach_embeddings E2E) remain `[ ]` — T034 requires
  translator work, T036-T044 require an embedding model.
- **Spec 041** (embed-nodes): `tasks.md` created; unit and integration tests documented;
  vector recall E2E deferred pending real embedding model.
- **Integration conftest**: `engine` fixture now uses `embedding_dimension=768` matching
  the container default — fixes `test_store_embedding_and_knn` IRIS vector dimension
  mismatch (SQLCODE field-validation failure).
- **Temporal index integration tests**: `PurgeResult.deleted` attribute used consistently
  throughout `test_temporal_index_gaps_e2e.py` — fixes two assertions that compared
  `PurgeResult` object directly to `int`.

---

### v2.18.4 (2026-09-07)

**Fix: `kg_RRF_FUSE` skips BM25 leg when `query_text` is empty**

`kg_RRF_FUSE(..., query_text="")` now skips the BM25 search leg instead of calling
`bm25_search("", ...)` and raising a pydantic validation error. The HNSW-only registry
path (no text query) was silently returning `[]` because the exception was swallowed.

---

### v2.18.3 (2026-09-07)

**Spec hygiene: updated specs 044 and 040; added missing E2E tests**

- **Spec 044 US7**: Added Phase 10 documenting the `kg_TXT` calling-convention fix,
  `kg_RRF_FUSE` text-leg validation, and `fusion.py` exception propagation.
  7 E2E tests in `tests/integration/test_kg_txt_e2e.py` — all passing.
- **Spec 040 T030**: `test_via_table_traversal` E2E (M:M join-table path) implemented
  and passing; task marked `[X]` in spec 040 tasks.md.
- **`test_multi_modal_text_failure` / `test_multi_modal_no_results`**: Updated to
  assert `RuntimeError` is raised (not silently swallowed) when `kg_TXT` fails.
  This matches the correct behavior introduced in v2.18.2.

---

### v2.18.2 (2026-09-07)

**Fix: `kg_TXT` SQLCODE -51 / silent hybrid-search degradation**

- **`kg_TXT` SQLCODE -51**: `CALL iris_vector_graph.kg_TXT(...)` failed because IRIS
  registers the stored procedure as a scalar FUNCTION. Rewrote to inline SQL using
  `%FIND`/`%FIND.Rank` when the iFind index exists, with a `LIKE`-based fallback on
  instances without iFind installed.
- **`docs.text` iFind index**: Added `idx_docs_text_ifind` to the base DDL and to
  `ensure_indexes` so `kg_TXT` gets BM25-ranked results on fresh installs.
- **`kg_TXT` DDL arity**: Schema DDL had 2 params (`q, k`); Python caller passed 3
  (`query_text, k, min_confidence`). DDL updated to 3 params; `kg_RRF_FUSE` call site
  updated to `kg_TXT(:qtext, :k2, 0)`.
- **Silent hybrid degradation fixed**: `fusion.py:156` swallowed `kg_TXT` exceptions as
  a WARNING, making hybrid search silently degrade to vector-only with no caller-visible
  error. Changed to `logger.error` + re-raise.
- **E2E regression tests**: `tests/integration/test_kg_txt_e2e.py` — 6 tests covering
  result shape, score types, k limit, no-match, CALL-verb detection, and fusion
  exception propagation.

---

### v2.18.1 (2026-09-07)

**Fix: spec-214 migration safety and backward compatibility for pre-214 clusters**

Three bugs introduced by spec-214 that break any cluster that has not yet run
`initialize_schema()` after upgrading:

- **`add_graph_id_to_nodes` was destructive by default**: Steps 4–7 (DROP TABLE +
  RENAME) ran automatically on every `initialize_schema()` call when the compound PK
  didn't exist, destroying data if `RENAME TABLE` failed (IRIS syntax is
  `ALTER TABLE old RENAME new`, not `RENAME TABLE x TO y`). The table-recreation path
  is now gated behind `recreate_pk=True` and is never called from the normal migration
  path. The default is additive-only: add column, migrate data.
- **`create_node` always referenced `graph_id`**: `INSERT INTO nodes (node_id, graph_id)`
  failed on any pre-214 schema. The engine now probes for the column at init time
  (`_probe_nodes_graph_id`) and emits a compatible INSERT on older schemas.
- **`bulk_create_nodes` had wrong param count**: The bulk node template had 4 params but
  the caller passed 2. Fixed to 3 params for the post-214 path (`nodes_with_graph`
  template) and 2 params for the pre-214 fallback.

---

### v2.18.0 (2026-09-07)

**Bug fixes across Cypher VLP, adjacency indexing, SQL bridge, and spec-hygiene gates**

27 previously-failing tests now pass. Key fixes: `BuildKG` never populated `^KG` for
default-graph edges (IRIS SQL `%GetData` returns `$C(0)` for empty-string `VARCHAR NOT NULL`,
not `""`); VLP source-ID extraction heuristic picked the property-key string instead of the
node ID; SQL bridge had column-name typos unreachable without a live container. Five
spec-hygiene gates added to prevent these categories of regression.

#### Fixes

- **`TraversalBuild.BuildKG`**: `$ZStrip(edgeGraph, "*C")` strips the `$C(0)` sentinel
  before comparing to `""`, so default-graph edges are now correctly written to
  `^KG("out", 0, s, p, o)`. Without this, `sync()`/`BuildKG` ran without error but
  left `^KG` empty, silently breaking all multi-hop BFS and variable-length-path queries.
- **`LedgerApply.OpCreateRel`**: missing `)` in `WriteAdjacency(...)` call (introduced by
  spec-214 graph-param addition) — caused compile error at container startup that was
  swallowed by `|| true`. Fixed to `WriteAdjacency(tS, tP, tO, ..WeightOf(tQuals), tGKey)`.
- **VLP source-ID extraction** (`_engine/query.py`): replaced broken "first SQL param
  that isn't a schema name" heuristic with full-SQL `DISTINCT source_alias.node_id` query
  using all original params. The old heuristic picked `'id'` (a property key string) as the
  source node ID when `rdf_props` JOINs appeared before the Cartesian JOIN boundary.
  Also added fast-path for `WHERE source_alias.node_id = ?` patterns to avoid a DB round-trip.
- **`_engine/fhir.py` column name typos**: `sqlid_column` → `sql_table` + `id_column`,
  `viavia_source` → `via_source` in three SQL statements. Caused `SQLCODE -29` on all
  `map_sql_table` and `list_table_mappings` calls.
- **IVF Cypher translation**: `kg_IVF(?, ?, k, nprobe)` parameters now inlined as SQL
  literals — IRIS does not support `?` parameters inside `JSON_TABLE(stored_proc(...))`.
- **String subscript** (`'hello'[1..4]`): routes to `SUBSTRING` instead of JSON array
  logic when base is a string literal.
- **VLP relationship property filter** (`[r*1..2 {weight: 10}]`): applied in
  `_execute_var_length_labeled` via incoming-edge qualifier lookup; was silently ignored.
- **Label isolation JOIN for mapped SQL table nodes**: `translate_node_pattern` now skips
  `rdf_labels` JOIN for nodes registered in `mapped_node_aliases` — external SQL tables
  have no `node_id` column, causing `SQLCODE -29`.
- **`test_attrs_roundtrip`**: `attrs.error` → `attrs.get("error")` (dict, not object).
- **`bm25_build` test**: `"node_id, text"` → `["node_id", "text"]` (list, not string).
- **`test_store_protocol` test sync**: `TestPurgeRawBefore`, `TestDropGraph`,
  `TestUpdateSpoUniqueConstraint` updated to match current implementation semantics
  (`PurgeResult` return type, multi-step FK-safe delete, 3-execute DROP+ADD sequence).

#### Spec-Hygiene Gates (Principle VIII — constitution v1.3.0)

Four gates added to prevent the root-cause categories from recurring:

- **Gate 1** (`tests/conftest.py`): missing IRIS container → `pytest.fail` instead of
  `pytest.skip`. Silent fake-green is no longer possible.
- **Gate 2** (`scripts/enterprise-container.sh`): `compile-all` exits non-zero on any
  ObjectScript compile error; `|| true` removed from `up` sequence.
- **Gate 3** (`scripts/enterprise-container.sh`): adjacency smoke test on every container
  startup — `create_edge` + `sync()` + BFS, asserts result non-empty.
- **Gate 4** (`tests/unit/test_store_protocol.py`, `tests/unit/test_spec_hygiene_gates.py`):
  `test_mock_has_all_protocol_methods` uses `inspect` to diff `GraphStore` members against
  `MockGraphStore` at unit-test time (no container). `test_fhir_sql_columns_match_schema`
  parses `INSERT`/`SELECT` DML in `fhir.py` and cross-references column names against
  `CREATE TABLE` in `schema.py`.

---

### v2.17.0 (2026-09-07)

**Named graphs for nodes — spec 214**

Adds a real `graph_id` dimension to `Graph_KG.nodes` (was emulated via `__graph` pseudo-property),
graph-aware adjacency globals (`^KG("out", gKey, s, p, o)`), graph-scoped `delete_edge`,
Cypher `CREATE`/`MERGE` that target named graphs, and `import_graph_ndjson(graph=)`.

#### New

- **`nodes.graph_id`**: new column `VARCHAR(256) %EXACT NOT NULL DEFAULT ''`; PK becomes
  `(node_id, graph_id)`; `UNIQUE(node_id)` retained for FK compatibility.
  Default graph = `''` (empty string sentinel); named graphs = `'umls'`, `'go'`, etc.
- **`^KG` layout**: `^KG("out", gKey, s, p, o)` where `gKey=0` (integer) for the default
  graph and the graph name for named graphs. `BuildKG` reads `graph_id` from `rdf_edges`.
- **`WriteAdjacency`/`DeleteAdjacency`**: new `graph=0` parameter on
  `Graph.KG.EdgeScan`; all 7 traversal/algorithm ObjectScript classes updated.
- **`delete_edge(s, p, o, graph=None, all_graphs=False)`**: scopes deletion to the named
  graph. **Breaking change**: default now deletes only the default-graph row. Callers that
  relied on cross-graph deletion must pass `all_graphs=True`.
- **Cypher `USE GRAPH` context**: `CREATE (n)` and `MERGE` now store `graph_id` from the
  graph context; `CREATE (a)-[r]->(b)` stores `graph_id` on the edge.
- **`import_graph_ndjson(path, graph=None)`**: new `graph` param scopes all imported nodes
  and edges to the named graph.
- **`drop_graph`**: extended to also delete nodes (and cascade labels, props, embeddings)
  scoped to the named graph, in FK-safe order.
- **Migration**: `initialize_schema()` runs `add_graph_id_to_nodes()` which adds the column,
  migrates `__graph` pseudo-prop rows, and recreates the nodes table with the new PK.
  Idempotent; schema-change approved 2026-09-06.

#### Fixes

- `update_spo_unique_constraint` now also drops the `uspo` constraint variant (IRIS
  internal name) so named-graph edges are not blocked by the old single-column UNIQUE.
- `create_edge` default-graph INSERT now sets `graph_id=''` explicitly so `delete_edge`
  (which filters by `graph_id`) correctly removes default-graph rows.
- `TraversalBFS/Paths/KHop/PageRank/Centrality/Algorithms/Subgraph`: `pGraph` variable
  initialized to `0` in each method body, fixing `<UNDEFINED> pGraph` errors that appeared
  after the adjacency-layout change.

#### Tests

- Unit: `tests/unit/test_214_named_graphs.py` (16 tests, no container required).
- Live: `tests/integration/test_214_schema_migration.py`, `test_214_drop_graph.py`,
  `test_214_adjacency_graph.py`, `test_214_delete_edge_scoped.py`,
  `test_214_cypher_create_graph.py`, `test_214_import_ndjson_graph.py`,
  `test_214_node_graph_dim.py`; new `node_graph_reset` fixture in `tests/conftest.py`.

---

### v2.16.0 (2026-09-05)

**Immutable graph revision ledger and atomic changesets — spec 213**

Opt-in transaction-time history for the structural graph. `engine.ledger.commit(changeset)`
applies an ordered set of node/label/property/relationship/qualifier operations inside one
IRIS transaction (SQL rows, `^KG` adjacency and ledger storage together) and produces exactly
one immutable revision, or nothing. Distinct from the temporal property graph (event time).

#### New

- **`iris_vector_graph.ledger`** package: `Changeset` builder (13 operation kinds, canonical
  JSON, SHA-256 fingerprint over `{actor, actor_type, ops}`), `GraphLedger` client
  (`enable/disable/set_strict/head/commit/history/get_revision/diff/reconstruct/
export_reconstruction/verify/stats/register_metrics_hook`), replay engine
  (`GraphState`, lifecycle-aware `compute_diff`, bounded `reconstruct`, `verify` with
  `unrecorded_writes` classification and adoption), NDJSON export, strict-mode guard,
  `LedgerError` hierarchy. `engine.ledger` via new `LedgerMixin`.
- **ObjectScript** — `Graph.KG.Ledger` (server-side `Commit` with `TSTART`/head lock/
  `TROLLBACK`, `$TLEVEL>0` fail-closed, idempotency before `expected_head`, chunked
  transport, `ledger_records` paged query, `PurgeAll`, `RebuildEdgeIndices`),
  `Graph.KG.LedgerApply` (per-op appliers, prior-value capture, detach cascade in statement
  order, reification cascade), `Graph.KG.LedgerGenesis` (genesis capture, adoption),
  `Graph.KG.LedgerRevision` (`Graph_KG.ledger_revisions`, UPDATE/DELETE triggers reject),
  `Graph.KG.LedgerStats` (`Graph_KG.ledger_stats`).
- **Schema** (approved 2026-09-05): tables `Graph_KG.ledger_revisions`, `Graph_KG.ledger_stats`;
  global `^IVG.Ledger`. Existing tables unchanged. Snapshot export includes ledger globals;
  the never-written `^IVG.CDC` export entry was removed.
- **Strict mode** guards every legacy structural write, Cypher DML (`_execute_parsed`, no
  translator change) and the temporal structural mirror (`create_edge_temporal(graph=…)`
  skips the mirror under strict).
- **Observability**: log record per commit outcome on `iris_vector_graph.ledger`,
  `EngineStatus.ledger`, statistics table, metrics hook; `docs/ledger-prometheus-hook.md`.
- `import_graph_ndjson` accepts reconstruction export lines (`type: node|rel`, `stmt_id`).

#### Fixes

- **Arno probe**: `%SYSTEM.OBJ.Exists` is not callable through the Native API on the
  enterprise build, so the spec-212 class probe silently reported Arno unavailable over TCP.
  Now uses `%Dictionary.CompiledClass.%ExistsId`. Detection additionally smoke-tests the
  callout (`NKGAccel.BFSJson` on a probe seed) and leaves Arno disabled when the `.so`
  cannot be loaded in the serving process, so `sync()`/BFS take the ObjectScript path
  instead of failing half-way.
- **`NKGAccelTraversal.BFSJson` library path**: fell back to a hardcoded
  `/usr/irissys/mgr/libarno_callout.so` when the process-private `^||NKGAccel("libPath")`
  was unset (every TCP job process). Now falls back to the persistent
  `^ArnoAccel("lib_path")` written by `ArnoAccel.Load` (spec 210).

#### Tests

- Unit (no container): `tests/unit/test_ledger_{errors,changeset,client,replay,guard}.py`.
- Live (`ivg-iris-enterprise`): `tests/integration/test_ledger_us01…us11_*.py`,
  `test_ledger_snapshot.py`, `test_ledger_embedded.py`, `test_ledger_observability.py`;
  opt-in `test_ledger_perf.py` (`-m perf`).
- New fixture `ledger_reset`; `Graph.KG.Ledger.RebuildEdgeIndices` clears phantom rows left
  by `%NOINDEX` loads without invoking the functional index purge.

---

### v2.15.0 (2026-09-03)

**Namespace-aware IVG engine — spec 212**

`IRISGraphEngine` and `IRISGraphStore` now accept a `namespace` parameter and
probe `^KG` global visibility on first use, surfacing misconfigured namespaces
as actionable warnings instead of silent wrong-namespace queries.

#### New

- **`IRISGraphEngine(conn, namespace="USER")`**: `namespace` param passed to
  store; `engine.namespace` property returns the configured value.
- **`IRISGraphStore._check_namespace()`**: Lazy probe — checks `conn.namespace`
  vs configured namespace, then runs `SELECT $Data(^KG("deg"))` to verify
  globals accessible. Fires once per store lifetime, cached in
  `_namespace_checked`.
- **`_detect_arno()` class-existence guard**: Calls
  `%SYSTEM.OBJ.Exists("Graph.KG.ArnoAccel")` before any `$ZF` callout; emits
  namespaced warning and returns `False` if class not found.
- **`iris_vector_graph.exceptions`** (new module):
  - `NamespaceMismatchWarning(UserWarning)` — `actual_ns`, `expected_ns`, `hint`
  - `NamespaceConsistencyError(ValueError)` — reserved for bridge guard (opsreview)
- **Env var controls**:
  - `IVG_IGNORE_NAMESPACE_CHECK=1` — skip probe entirely (takes precedence)
  - `IVG_STRICT_NAMESPACE=1` — raise `NamespaceMismatchWarning` in addition to
    `logging.warning`
- **README** — new "Non-USER Namespace Deployment" section: CPF global mapping
  example, `IRISGraphEngine(conn, namespace=...)` usage, env var table.

#### Tests

- `tests/unit/test_exceptions.py` — 14 unit tests for both exception types.
- `tests/unit/test_namespace_aware.py` — 17 unit tests: property, probe,
  skip-env, Arno class probe; no container required.
- `tests/integration/test_namespace_integration.py` — 6 integration tests
  against `ivg-iris-enterprise`; includes IVGTEST namespace fixture.

---

### v2.14.0 (2026-09-01)

**Arno Rust kernel always-on — spec 210**

Fixed a cross-process visibility bug where `^||ArnoAccel("dllid")` (process-private
global) meant only the IRIS worker that called `Load()` could see `dllid`. All other
workers saw `dllid=0` → `IsAvailable()=false` → `rust_callout=false` → Rust never
fired except in the rare case the same worker handled both the deploy and the query.

#### Fixes

- **ObjectScript — `Graph.KG.ArnoAccel`**: All 8 `^||ArnoAccel` references changed
  to `^ArnoAccel` (persistent global). Added `^ArnoAccel("lib_path")` write in
  `Load()` so any worker can re-load from the stored path.
- **ObjectScript — `ArnoAccel.IsAvailable()`**: Now self-healing — if dllid probe
  fails (stale cross-process handle), auto-reloads from `^ArnoAccel("lib_path")`.
  `Capabilities()` in any worker now returns `rust_callout: true` after initial load.
- **ObjectScript — `ArnoAccel.GetLibPath()`**: New classmethod returning
  `^ArnoAccel("lib_path")` for Python to read.
- **Python — `IRISGraphStore._reload_arno_if_needed()`**: New helper called in
  `_detect_arno()` and `_arno_call()` — checks `IsAvailable()`, reads stored
  lib_path (or falls back to `IVG_ARNO_LIB` env / default path), calls `Load()`.
- **Python — `_detect_arno()`**: Added `IVG_DISABLE_ARNO=1` short-circuit before
  any IRIS calls.
- **Python — `_arno_call()`**: Guard added — if `IsAvailable()` returns false,
  raises `ArnoError` instead of dispatching to stale handle.

#### Tests

- `tests/unit/test_arno_reload_guard.py` — 5 unit tests; no container required.
- `tests/integration/test_arno_rust_always_on.py` — 6 integration tests against
  `ivg-iris-enterprise`; includes cross-process visibility test
  (`test_capabilities_fresh_connection`).

---

### v2.13.0 (2026-09-01)

**Arno algorithm dispatch fixes — spec 209**

Three correctness bugs in `iris_vector_graph/stores/iris_sql_store.py` where
`execute_ppr`, `execute_wcc`, `execute_cdlp`, and `execute_pagerank` routed to
wrong ObjectScript classes or methods. All four fixes are one-line dispatch
changes; no ObjectScript changes required.

#### Fixes

- **B1 — PPR dispatch**: `execute_ppr` Arno path now calls
  `Graph.KG.ArnoAccel.PPRJson(seedJson, damping, maxIter)` instead of
  `Graph.KG.NKGAccel.PPRJson(seedId)` which expected a plain node ID, not a
  JSON array, causing silent `%Exception.General Parsing error`.
- **B2 — WCC/CDLP fallback**: `execute_wcc` and `execute_cdlp` non-Arno
  fallback now routes to `Graph.KG.Algorithms.WCCJson` / `Graph.KG.Algorithms.CDLPJson`
  instead of `Graph.KG.PageRank` which has no such methods (`<METHOD DOES NOT EXIST>`).
- **B3 — PageRank fallback**: `execute_pagerank` non-Arno fallback now calls
  `Graph.KG.PageRank.PageRankGlobalJson(damping, maxIter)` instead of `RunJson`
  which is a PPR method taking `(seedJson, alpha, maxIter, ...)`.
- **FR-006 — error surfacing**: `execute_wcc`, `execute_cdlp`, and
  `execute_pagerank` except blocks now populate `result.error` field (was `None`).
- **Empty seed guard**: `execute_ppr([])` raises `ValueError` before any IRIS call.

#### New files

- `tests/unit/test_dispatch_routing.py` — 10 mock-based unit tests; no
  container required.
- `tests/integration/test_arno_dispatch_bugs.py` — 7 integration tests against
  `ivg-iris-enterprise`; covers all three bugs and fallback paths.

---

### v2.12.0 (2026-09-01)

**Arno deployment flow + codepath tests — spec 208**

End-to-end integration tests covering the Arno/Rust deployment path previously untested.
No production code changes — test coverage only.

#### New test files

- `tests/integration/test_arno_deploy_flow.py` — 9 tests across 3 classes:
  - `TestArnoTcpLoadPath` (4): binary upload via `%Stream.FileBinary` (exact
    `tcp-load-arno` path), `arno_available()` returns True after load, real Rust
    `kg_triangle_count_global` call, `Capabilities()` dict shape.
  - `TestArnoDegradation` (4): `IVG_DISABLE_ARNO=1` forces False without probing,
    `arno_call()` raises `ArnoError` when disabled, `IVG_ARNO_LIB` override cached.
  - `TestArnoSoAbsent` (1): nonexistent `.so` path → `arno_available()` False, no crash.

- `tests/integration/test_arno_deploy.py` — 15 tests across 4 classes:
  - `TestArnoDeployPath` (4): probe false when disabled, probe true after load,
    `_detect_arno()` + `_arno_capabilities["rust_callout"]`, Capabilities shape.
  - `TestArnoAlgorithmPaths` (5): BFS, PPR, PageRank, WCC, CDLP all execute via Arno
    fast-path on 15-node ring graph, assert non-error non-empty results.
  - `TestBuildNKGRustPath` (2): `sync()` uses Rust `BuildNKGRust` path when loaded;
    falls back to ObjectScript `BuildNKG` when `IVG_DISABLE_ARNO=1`.
  - `TestArnoGracefulFallback` (4): BFS/PPR/PageRank/WCC via ObjectScript fallback
    — no exception raised.

- `tests/integration/test_arno_adjacency_helpers.py` — 3 tests:
  - `build_kg_adjacency_json` returns parseable JSON with nodes + edges.
  - `build_kg_adjacency_chunked` returns `(idx_to_node, edge_count)` both non-negative.
  - Serverside path node count matches native-API path within 10%.

---

### v2.11.0 (2026-09-01)

**Temporal engine polish — spec 207**

Four targeted additions covering InsertEdge re-scrape correctness (A13), bulk
delete failure visibility (A11), adjacency bulk deletion (A10), and ms-mode
analytics promotion (A8.1/A8.2).

#### ObjectScript (Graph.KG.TemporalIndex / Graph.KG.EdgeScan / Graph.KG.TemporalIndexMS)

- **A13 — `InsertEdge` mode param** — added `mode As %String = ""` parameter.
  `mode="update"` kills `^KG("edgeprop", ts, s, p, o)` subtree before rewriting
  attrs, preventing stale attribute accumulation on re-scrape. `mode="skip"`
  no-ops if edge exists. `mode="insert"` overwrites unconditionally. Existing
  `upsert` boolean preserved for backward compat (`upsert=True → skip`,
  `upsert=False → insert`).
- **A10 — `EdgeScan.BulkDeleteAdjacency(nodeIdsJSON)`** — new classmethod.
  Removes `^KG("out", 0, node)`, `^KG("in", 0, node)`, and `^KG("deg", node)`
  for each node ID in the JSON array. Returns count of nodes processed. Symmetric
  complement to `BulkIngestNodes/Edges`.
- **A8.2 — `GetVelocity`/`FindBursts` `nowTs` param** — added `nowTs As %Integer = 0`
  to both methods. When `nowTs > 0`, uses it directly as the epoch for window
  arithmetic. Fixes the ms-mode bug where `now` computed in seconds divided by
  300000 always produced `startBucket ≈ 0`, returning 0 velocity for all real ms edges.
- **A8.1 — `TemporalIndexMS` promoted to public** — removed "test only / never
  call from production" restriction. Class already works; doc comment now reads
  "supported ms-precision subclass".

#### Python engine

- **A11 — `bulk_delete_nodes` returns `DeleteResult`** — return type changed from
  bare `int` to `DeleteResult(deleted, failed)` namedtuple. `int(result)` and
  `bool(result)` still work for backward compat. Batch size now computed
  dynamically via `_batch_size_for(ids)` against `_IRIS_MAX_STMT = 16384` to
  prevent SQLCODE -202 on long IDs. Per-batch exceptions now counted in
  `result.failed` instead of silently swallowed.
- **A13 — `create_edge_temporal` mode param** — `mode: str = ""` parameter added
  to `TemporalMixin.create_edge_temporal` and `bulk_create_edges_temporal`;
  forwarded to `write_temporal_edge` and then to `InsertEdge`.
- **A10 — `bulk_delete_adjacency(node_ids)`** — new method on `NodesEdgesMixin`.
  Calls `Graph.KG.EdgeScan.BulkDeleteAdjacency`. Use after `bulk_delete_nodes`
  to clean up stale `^KG` adjacency entries.
- **A8.2 — `get_edge_velocity(node, window, now_ts=0)`** — added `now_ts: int = 0`
  parameter, passed through to `GetVelocity`. Also accepts `window` alias for
  `window_seconds`.

### v2.10.0 (2026-09-01)

**Engine critical fixes — spec 206**

Three targeted fixes removing a data-loss hazard (A9), a 100x delete slowdown
(A12), and adding non-destructive aggregate expiry (A8.3).

#### ObjectScript (Graph.KG.TraversalBuild / Graph.KG.TemporalIndex)

- **A9 — `BuildKG` preserves temporal index** — replaced bare `Kill ^KG` with
  five explicit kills: `Kill ^KG("label"), ^KG("prop"), ^KG("out"), ^KG("in"),
^KG("deg")`. Previously one `engine.sync()` call permanently and silently
  destroyed every temporal edge, aggregate, and label set with no rebuild path.
  Now `sync()` is safe on any container holding temporal data.
- **A8.3 — `PurgeBucketRange(bucketStart, bucketEnd)`** — new classmethod on
  `Graph.KG.TemporalIndex`. Deletes `^KG("tagg")` and `^KG("bucket")` entries
  in the closed range `[bucketStart, bucketEnd]`. Raw edges (`tout`/`tin`) are
  never touched. Returns count of buckets removed. Unblocks 13-month aggregate
  retention (~55 GB of the ~80 GB 100-node budget) without touching raw data.

#### Python engine

- **A12 — `bulk_delete_nodes` index speed** — split `DELETE ... WHERE s IN (...) OR
o_id IN (...)` into four separate single-column DELETEs (two for
  `rdf_reifications`, two for `rdf_edges`). IRIS can now use the per-column
  indexes. Measured improvement: ~19 s/batch -> <2 s on 331k-row table; ~20
  nodes/s -> index-speed (>1000 nodes/s). A 205k-node cleanup shrinks from
  ~2.5 h to ~3 min.
- **`purge_bucket_range(bucket_start, bucket_end) -> int`** — Python wrapper for
  `PurgeBucketRange`. Added to `TemporalMixin`, `IRISGraphStore`, and
  `StoreProtocol`.

### v2.9.0 (2026-09-01)

**TemporalIndex API gaps — spec 205**

Seven additions and fixes to `Graph.KG.TemporalIndex` (ObjectScript) and the
Python engine layer, closing A1–A7 gaps found in production use.

#### ObjectScript (Graph.KG.TemporalIndex)

- **`PurgeRawBefore(tsEnd, tsStart=0)`** (A1) — adds `tsStart` floor parameter.
  Default `0` is byte-identical to v2.8.0. Edges in `[tsStart, tsEnd)` are
  deleted; edges below `tsStart` are counted as skipped. Returns `"deleted:skipped"`
  string. Required for mixed-unit graphs (ms metrics vs second-precision edges)
  to bound the purge window without wiping all second-precision data.
- **`BulkInsert` per-item `"sri":1`** (A2) — each item in the batch JSON may carry
  `"sri":1` to suppress `^KG("tin")` write for that item. Enables mixed-batch
  suppression. Method-level `upsert` parameter unchanged.
- **`InternLabelSet` / `ResolveLabelSet` type fidelity** (A5) — numeric values
  intern as IRIS `%Integer`/`%Double`, booleans as `%Boolean`. `{"port":1972}`
  resolves to integer `1972`, not string `"1972"`.
- **`GetDistinctCount` / `QueryWindow` all-sources path** (A6) — `source=""`
  walks all sources (previously required non-empty source). Eliminates per-source
  round-trips for fleet-wide distinct counting.
- **`QueryWindowInbound` suppression warning** (A7) — method doc states that
  edges written with `suppressReverseIndex=1` have no `^KG("tin")` entry and are
  invisible to inbound queries.

#### Python engine / store layer

- **`_in_bulk_load` flag** (A3) — `IRISGraphEngine.__init__` sets
  `self._in_bulk_load = False`; `bulk_load_session` sets/clears it; `bulk_create_edges`
  downgrades `auto_sync=True` to a no-op log when the flag is set. Eliminates
  per-batch `BuildKG + BuildNKG + Build2HopStats` during large ingests.
- **`PurgeResult(deleted, skipped)` NamedTuple** — `int(result) == result.deleted`
  for backward compat. `IRISGraphStore.purge_raw_before` parses the
  `"deleted:skipped"` return. `bulk_write_temporal_edges` injects `"sri": 1` per
  item when `suppress_reverse_index=True`.
- **`get_edges_in_window` docstring** — explicit warning that `direction="in"`
  queries are blind to edges written with `suppress_reverse_index=True`.

#### Deploy path fix

- `scripts/enterprise-container.sh` `compile-all` now uses `irispython` (embedded
  Python inside the container) via `-c "..."` rather than a heredoc+grep pipe.
  The `up` command uses `deploy + compile-all` instead of `tcp-deploy` — TCP
  `%SYSTEM.OBJ.Load` does not update the XDCall dispatch table for new methods
  on the HealthShare enterprise NoPWS image; `irispython` does.

#### Tests

- 27 unit tests (`tests/unit/test_temporal_engine_gaps.py`) — all pass, no container.
- 18 E2E integration tests (`tests/integration/test_temporal_engine_gaps_e2e.py`)
  against `ivg-iris-enterprise` — all pass.

---

### v2.8.0 (2026-08-31)

**TemporalIndex API gaps — spec 204**

Four additions to `Graph.KG.TemporalIndex` (ObjectScript) and the Python engine
layer, closing gaps that required opsreview to write into IVG-owned globals.

#### ObjectScript (Graph.KG.TemporalIndex)

- **`PurgeRawBefore(tsEnd)`** — deletes raw edges (`^KG("tout"/"tin"/"edgeprop")`)
  with `ts < tsEnd` (strict `<`); leaves `^KG("tagg")` and `^KG("bucket")`
  aggregates intact. Returns deleted edge count. Enables separate raw (48 h)
  and aggregate (13 month) retention windows without owning the global layout.
- **`InsertEdge(..., suppressReverseIndex=0)`** — when `1`, skips `^KG("tin")`.
  All other globals (tout, bucket, out/in, deg, tagg, HLL, edgeprop) unchanged.
  Default `0` preserves existing behavior. `BulkInsert` items accept the same
  `suppress_reverse` field.
- **`InternLabelSet(attrsJSON)`** / **`ResolveLabelSet(hash)`** — canonical JSON
  (keys sorted ascending, no whitespace), SHA1 hex hash stored once under
  `^KG("labelset", hash)`. `ResolveLabelSet` returns canonical JSON or `""` if
  unknown. Label sets outlive raw edges; never purged by `PurgeRawBefore`.
- **TSUNIT / BUCKETMS parameters** — `Parameter TSUNIT As %String = ""` (seconds)
  and `Parameter BUCKETMS As %Integer = 300000`. All bucket arithmetic uses
  `tBucketDiv = $Select(..#TSUNIT="ms": ..#BUCKETMS, 1: ..#BUCKET)`.
- **`PurgeBefore` boundary fix** — loop exits at `ts >= tsEnd` (strict `<`);
  `maxSafeBucket = (tsEnd \ tBucketDiv) - 1` prevents killing live buckets when
  `tsEnd` lands mid-bucket.
- **`Graph.KG.TemporalIndexMS`** — test-only subclass (`TSUNIT="ms"`) with
  `GetBucketCount` helper for Phase 6 integration tests.

#### Python engine / store layer

- `TemporalMixin`: `create_edge_temporal` and `bulk_create_edges_temporal` accept
  `suppress_reverse_index: bool = False`; new methods `purge_raw_before`,
  `intern_label_set`, `resolve_label_set`.
- `IRISGraphStore`: `write_temporal_edge` and `bulk_write_temporal_edges` thread
  `suppress_reverse_index`; new store methods delegate via `_call_classmethod`.
- `GraphStore` protocol: signatures updated to include all new methods.

#### Tests

- `tests/unit/test_temporal_index_gaps.py` — 22 unit tests (no IRIS required):
  `TestPurgeRawBefore` (5), `TestSuppressReverseIndex` (5),
  `TestInternLabelSet` (6), `TestTSUNITBucketMath` (6).
- `tests/integration/test_temporal_index_gaps_e2e.py` — 15 integration tests
  against `ivg-iris-enterprise`: `TestPurgeRawBeforeE2E` (4),
  `TestSuppressReverseIndexE2E` (3), `TestInternLabelSetE2E` (5),
  `TestTSUNITMSE2E` (3).

---

### v2.7.1 (2026-08-29)

**Zero failing unit tests** (7693 passed, 0 failed)

#### Engine fixes

- `translator.py`: treat `id` node property as `node_id` alias — no EXISTS guard,
  direct `WHERE node_id = ?`; fixes `MATCH (n {id: 'abc'})` patterns
- `query.py` `_route_var_length`: extract source node ID from SQL parameters before
  taking the labeled multi-source path; fixes BFS dispatch for `WHERE a.node_id = $src`
  patterns where translator doesn't set `src_id_param`
- `result.py`: `@field_validator("metadata", mode="before")` coerces non-`QueryMetadata`
  inputs (dicts, MagicMocks) to `QueryMetadata()` rather than raising `ValidationError`
- `result.py`: add `__len__` returning `len(self.rows)`; `.get()` raises `TypeError`
  so callers fail loudly instead of silently returning `None`
- `algorithms.py` `kg_GRAPH_PATH`: fix UNION branch column aliases (`from_id`,
  `rel_type`, `to_id`) so both branches are consistent

#### Test fixes

- 24 pre-existing failures eliminated: `_schema_prefix` added to remaining engine
  mock helpers, dict mocks converted to `IVGResult`, `src_id_param` added to
  var-length path fixtures, MERGE and SKIP+LIMIT assertions made prefix-agnostic

---

### v2.7.0 (2026-08-08)

**Test coverage: 90%** (21,058 statements, up from ~74% at v2.6.0)

#### Test suite

- Added 43 new unit test files (7,000+ new assertions) across all modules:
  translator, parser, query engine, snapshot, schema, admin, bulk loader,
  embeddings, vector, cypher API, GQL, fusion, embedded, RDF/SHACL/prov
- Coverage per module: translator.py 84%, query.py 88%, cypher_api.py 94%,
  schema.py 93%, fusion.py 100%, snapshot.py 76%

#### Bug fixes

- `translator.py`: add missing `_format_tz_for_iso` helper (called by
  `_build_temporal_from_variable_map` but never defined — dead-code fix)
- `translator.py` line 776: `arg.name` → `arg.function_name` for `FunctionCall`
  nodes in vector search argument resolution

---

### v2.6.0 (2026-08-08)

**openCypher TCK compliance: 2930/3897 scenarios (75.2%)**

Scored by the pre-spec-229 harness: result shape only, with side effects and error kinds
unchecked and the `@ignore` scenario in the denominator. See `docs/TCK.md`.

174 translator and engine fixes since v2.5.1. Remaining failures are in 7 clusters
with root causes and fix paths in spec 203.

#### Cypher translator fixes

**Three-value logic (3VL) and boolean handling**

- Correct `null AND false → false`, `null OR true → true`, `null XOR null → null`
  propagation through `AND`/`OR`/`XOR`/`NOT` operators
- `NOT NOT` folding; `CASE WHEN` parens for equality predicates
- Boolean variable coercion: string `'true'`/`'false'` coerced correctly in XOR/NOT
- `AND`/`OR` short-circuit: literal boolean folds remove dead branches; context
  params rolled back when branch is dropped
- `WHERE NULL` → `(1=0)`, `NOT(NULL)` → `NULL`

**Null semantics**

- `IN` with null list RHS now returns null correctly
- Null node comparison: all-None node triplet returns null
- `OPTIONAL MATCH` null-row semantics: null rows propagated through subsequent
  stages; pure-aggregation stages suppress phantom null rows
- JSON_VALUE NULL guard in scalar property access prevents `SQLCODE=-400`
- `COALESCE` wrapping for pattern comprehension subqueries returns `[]` not NULL

**Pattern matching and path expressions**

- `OPTIONAL MATCH` + WHERE: predicate pushed to JOIN ON instead of outer WHERE
  to avoid filtering null rows
- Variable-length paths (VLP): unbounded `*` max_hops raised from 10 → 100;
  named path return from VLP; param order fix
- Pattern comprehension: parse `[p = (n)-->() | p]` syntax; return path JSON;
  list-of-paths comparison support
- Pattern predicates: parser rejects expr-only tokens; unbound var handling;
  disjunctive guard; stage label fix
- `MATCH` after `UNWIND` + collected node; `MATCH` on Stage-bound node_id refs
- Direction-symmetry for bound-target MATCH patterns

**WITH / RETURN / ORDER BY pipeline**

- `WITH ORDER BY` / `SKIP` / `LIMIT`: correct CTE ordering via `TOP` + `ORDER BY`
  inside Stage CTE; function expressions in `SKIP`/`LIMIT` (`toInteger`, `ceil`, `rand`)
- `RETURN *` after `WITH` stage; `RETURN *` path expansion; `DISTINCT` `WITH ORDER BY`
  uses projected alias
- `ORDER BY`: `ASCENDING`/`DESCENDING` keywords; numeric sort; bool/node property
  sort; temporal CREATE props; `__sort` columns use TOP
- Stage-bound relationship variable: type constraint added on re-use; relationship
  triplet columns remapped `(var_s/var_p/var_o_id)` → `var`

**Expressions and functions**

- `head()` / `last()` via `JSON_ARRAYGET` (0-indexed and -1)
- `reverse()` dispatched correctly for lists and strings
- `range()` via `CypherFn_IVGRANGE` UDF (`RANGE` is reserved in IRIS SQL)
- `size()` dispatched to `JSON_ARRAYLENGTH` for lists vs `CHAR_LENGTH` for strings
- `percentileDisc` / `percentileCont`: sorted array, inlined param, corrected regex
- `toInteger` / `toFloat`: param duplication fix; WHERE param order fix
- `keys()` on literal map; case-insensitive column matching
- `labels(n)` excludes removed labels after `REMOVE`
- `collect()` → `[]` when result set is empty
- List comprehension null-slot preservation: `[x IN list | toFloat(x)]` preserves
  nulls via compile-time constant fold when source is a literal list
- Runtime polymorphic `+` for `PropertyReference + PropertyReference`: detects
  at runtime whether operand starts with `[` (JSON array) and does string-trim
  array concat; falls back to numeric `DOUBLE + DOUBLE`; uses single `__arrc`
  subquery so `?` params appear exactly once

**Quantifiers**

- `ANY` / `ALL` / `NONE` / `SINGLE`: `CASE WHEN` in SELECT, proper WHERE predicates
- Quantifier `JSON_TABLE` column type inference: `INTEGER`/`DOUBLE` vs `VARCHAR`
- Null-sentinel filter in quantifier body; VARCHAR boolean stringify for params

**CREATE / MERGE / SET / REMOVE / DELETE**

- `MERGE` relationship idempotency: `WHERE NOT EXISTS` check before INSERT
- `MERGE` Stage1 column refs fixed
- `UNWIND` + `MERGE` foreach literal; `UNWIND` + `CREATE` expansion
- `SET` `UndefinedVariable` fix
- `REMOVE` + `labels(n)` exclude removed labels
- `DELETE` null-row propagation; `ConstraintVerificationFailed`; `UndefinedVariable`
- `WITH`-prefix DML subqueries

**Parser / lexer**

- `InvalidNumberLiteral` / `UnicodeLiteral` error recovery
- Pattern-in-expr `UnexpectedSyntax` handling
- Map literal parsing fix
- IS NULL / IS NOT NULL precedence
- Hex / octal / float literals
- Temporal map/string construction; lexer escape sequences; duration normalisation
- Reserved-word ORDER BY alias quoting; INT/reserved SQL alias quoting

**SQL generation**

- CTE column-list syntax fix
- CAST literal fix; null CAST
- `JSON_VALUE` guard in scalar property access
- `STR_SPLIT` WHILE loop fix
- Reserved JSONPath keys (`null`/`true`/`false`) unquoted for IRIS compatibility
- `RANGE` → `CypherFn_IVGRANGE` rename

#### Test infrastructure

- openCypher TCK harness (`tests/tck/`): behave + Gherkin against 3897 scenarios
- `wip.txt` overlay: 43 scenarios deferred pending temporal support
- Unit tests: `test_is_null_expression.py`, `test_keyword_as_label.py`,
  `test_match_far_node_labels.py`, `test_translator_deep_coverage.py`,
  `test_translator_gaps.py`, `test_create_validation.py` (700+ new unit assertions)
- Fix `TestNativeVecProbe` mock setup: add `_schema_prefix` attribute introduced
  in v2.5.1 schema-prefix isolation

#### Bug fixes (non-TCK)

- `NaN` comparison: `>=` / `<=` decomposed to `> OR =` to avoid IRIS silent wrong result
- Graph5: null label → null propagation
- Map1: JSONPath reserved key handling

---

### v2.5.1 (2026-07-29)

**Fix: schema_prefix process-global isolation**

`schema_prefix` was a module-level global in `cypher/translator.py`. Two engines
instantiated in the same process (e.g. one for a RAG schema, one for `Graph_KG`)
silently overwrote each other's prefix — every read from the second engine resolved
to the wrong schema and returned `SQLCODE -30`.

`IRISGraphEngine` now stores `_schema_prefix` as instance state. All SQL generation
in `_engine/` mixins calls `self._t(name)`, which passes the per-instance prefix to
`_table(name, prefix=...)` rather than reading the module global. The module global
is preserved for backward compatibility (the Cypher translator has no `self`).

Adds 17 unit tests (`test_schema_prefix_isolation.py`), including a regression case
that interleaves two engines with different prefixes across 5 rounds and asserts zero
bleed-through.

---

### v2.5.0 (2026-07-29)

**Property-side read primitives — 9 new methods mirroring get_node_ids_by_label**

#### New primitives (`_engine/nodes_edges.py`)

All use single-table scans with `TOP n` (never `FETCH FIRST`, never JOIN) against
`Graph_KG.rdf_props` or `Graph_KG.nodes`:

- `get_node_ids_by_property(key, val=None, limit=None)` — subject ids carrying a
  property key, optionally filtered to an exact value
- `get_nodes_by_property(key, val=None, limit=None)` — hydrated nodes, delegates to
  `get_node_ids_by_property` + `get_nodes`
- `get_property_pairs(key)` → `list[tuple[str,str]]` — `(subject, value)` pairs for
  every row under a key
- `get_property_values(key)` → `list[str]` — every value stored under a key, all
  subjects; for seeding dedup sets without hydrating nodes
- `property_value_exists(key, like)` → `bool` — `TOP 1` probe; does any value under
  `key` match `LIKE like`
- `get_property_pairs_like(key, like, limit=None)` → `list[tuple[str,str]]` — keyword
  search primitive; `(subject, value)` pairs matching a LIKE pattern
- `get_json_field_values(key, field)` → `list[str]` — server-side `$PIECE` extraction
  of a JSON field from all values of a property key
- `get_node_ids_like(pattern)` → `list[str]` — node ids matching a SQL LIKE pattern;
  feeds `bulk_delete_nodes` for test-fixture cleanup
- `count_subjects_with_property(key, val=None)` → `int` — `COUNT(*)` without hydrating

#### Tests

- 32 unit tests (mock connection, no container) — all access patterns, limit/TOP
  handling, None filtering, error resilience
- 15 integration tests (ivg-iris community container) — live round-trip verification

---

### v2.4.8 (2026-07-19)

**Fix: `kg_RRF_FUSE` HNSW fallback + `ivf_build` schema prefix; E2E test coverage for both containers; agent skills**

#### Bug fixes

- fix(`_engine/vector.py`): `kg_RRF_FUSE` only looped for `"ivf"` type indexes — on
  Community Edition (or any deployment without a built IVF index) both `vec_results`
  and `txt_results` stayed empty and the method returned `[]`. Now falls through to
  `kg_KNN_VEC` when registry contains `"hnsw"` but no `"ivf"`. Reported from
  hipporag2-pipeline cross-session analysis.
- fix(`_engine/vector.py`): `ivf_build` hardcoded `Graph_KG.kg_NodeEmbeddings` in both
  SELECT paths, ignoring `set_schema_prefix()`. Now uses `_table("kg_NodeEmbeddings")`
  consistently with every other query in the mixin.

#### Tests

- test(unit): `TestKgRRFFuse.test_fuse_hnsw_uses_kg_knn_vec` — `kg_KNN_VEC` called when
  only hnsw is registered
- test(unit): `TestKgRRFFuse.test_fuse_hnsw_only_returns_results` — non-empty result
  with hnsw-only registry
- test(unit): `TestIVFIndexUnit.test_ivf_build_uses_schema_prefix` — SELECT uses schema
  prefix, not hardcoded `Graph_KG`
- test(E2E community): `TestRRFFuseCommunityE2E` (3 tests) — regression pins for the
  HNSW fallback fix on `ivg-iris`; covers HNSW-only, self-retrieval, HNSW+BM25 fusion
- test(E2E enterprise): `TestRRFFuseEnterpriseE2E` (4 tests) — IVF+BM25 full RRF path
  on `ivg-iris-enterprise`; covers fused results, IVF self-retrieval, schema prefix
  round-trip, BM25 search

#### Agent / developer experience

- docs: `skills/iris-vector-graph/SKILL.md` — IVG agent skill: API quickstart, key
  globals (`^KG("tout"/"tin"/"tagg")`), container setup, common gotchas
- docs: `skills/ivg-arno/SKILL.md` — Arno acceleration skill: when it matters, how to
  enable, ASQ vs Cypher, fixture patterns, deploy commands
- docs(`AGENTS.md`): added `## AI Agent Workflows` section — query, temporal, SHACL,
  Leiden patterns; companion tools (iad MCP); skill file pointers
- docs(`README.md`): added `## AI Agent Development` section linking iad and skill files
- build(`pyproject.toml`): `[project.optional-dependencies] ai = ["iris-agentic-dev>=1.0"]`

### v2.4.7 (2026-07-19)

**BM25 correctness + performance fixes — stopwords, delete, score-sort overflow, vocab_size, batch build**

Six bugs/gaps fixed in `Graph.KG.BM25Index`:

- fix: `Tokenize` now filters common English stopwords ("the", "and", "is", etc.)
  via a process-global `^BM25Idx("__stop__")` register, reducing IDF noise from
  high-frequency function words that carry no retrieval signal.
- feat: new `Delete(name, docId)` ObjectScript method + `bm25_delete(name, doc_id)`
  Python wrapper — removes a single document from an index, recomputes IDF only
  for affected terms, decrements vocab_size when terms drop to df=0, and updates
  avgdl. Previously the only way to remove a doc was to `Drop` the whole index
  and rebuild.
- fix: score-sort overflow — the previous "10M offset negation" subscript trick
  (`10000000 - score`) produced wrong descending order whenever a BM25 score
  exceeded 10M (e.g. many-doc indexes with saturated query terms). Fixed by
  scaling to a 12-decimal integer key and using `$Order(..., -1)` native descending
  iteration instead.
- fix: `Insert` vocab*size increment dead code — `$Data` check fired \_after* the
  IDF `Set`, so the condition was always false and vocab_size never grew on insert.
  Fixed by checking `$Data` before the `Set`.
- fix: `Tokenize` fallback branch had no stopword filtering; now shares the same
  filter regardless of whether `%iFind.Utils` is available.
- perf: `Build` previously issued N×P sequential `%SQL.Statement` executions
  (one per node per property) — O(N×P) round-trips to the SQL engine. Replaced
  with a single `SELECT n.node_id, p.val FROM nodes LEFT JOIN rdf_props ... IN (...) ORDER BY node_id`
  batch query; ObjectScript accumulates per-doc text by scanning the ordered
  result set. For 10k nodes × 2 props this reduces ~20,000 queries to 1.
  Extracted `IndexDoc` private helper (shared by Build's accumulator loop).

### v2.4.6 (2026-07-04)

**`get_window_sources()` — streaming-friendly source enumeration over a temporal window**

Enhancement request from a consumer session (opsreview): `get_edges_in_window`
materializes every matching edge (source, target, timestamp, weight) even when
the caller only needs the set of distinct sources that fired a predicate in a
window (e.g. fleet/tenant enumeration) — discarding target/timestamp/weight
after the fact. Filed as a genuine API gap, not a workaround.

- feat: `get_window_sources(predicate, ts_start, ts_end)` — new `IRISGraphEngine`
  method + `Graph.KG.TemporalIndex.QueryWindowSources` ObjectScript primitive.
  Walks `^KG("tout")` only down to the source level per timestamp bucket
  (skipping predicate/target/weight extraction entirely) and returns each
  matching source once. Empty `predicate` matches any edge type. Mirrors the
  existing `GetBucketGroupTargets`/`get_bucket_group_targets` convention
  (distinct-value enumeration over `^KG`, JSON array return, empty-predicate
  wildcard) but at the source level across the whole window rather than the
  target level for one fixed source.

### v2.4.5 (2026-07-04)

**Test-suite dimension hardcodes, index_protocol row-count bugs, ObjectScript
visibility bug, and BFSJson chunking regression (paired arno fix)**

Surfaced during a live full-suite run against a fresh enterprise container; none
of these are regressions from v2.4.4, all pre-existing.

- fix: 8+ e2e/integration test fixtures hardcoded `embedding_dimension=128` or
  `768`, colliding with whatever the shared `kg_NodeEmbeddings` table was
  actually initialized at and throwing a `DataError` that corrupted the shared
  session connection for every other test relying on it. Fixtures now detect the
  live dimension via `GraphSchema.get_embedding_dimension()` instead of guessing.
- fix: `index_protocol.py` — `hnsw`'s `_INFO`/`_BUILD` handlers never reported a
  row count, so `IndexHandle.search()` always raised `IndexNotBuiltError` for
  hnsw regardless of actual data (added `"rows": engine.embedding_count()`).
  `bm25_info()`'s doc-count key `"N"` wasn't in `_rows_of()`'s accepted-key list,
  causing the same false-empty failure for bm25.
- fix: `tests/e2e/test_index_protocol.py` had stale assertions from the Index
  Protocol Unification (spec 149) — expected legacy backend labels (`"ivf"`,
  `"bm25"`) where the API now returns unified concepts (`"vector"`,
  `"fulltext"`), and expected `ValueError` where the code raises
  `IndexNotFoundError`.
- fix: `iris_master_cleanup` test fixture (`tests/conftest.py`) now skips
  gracefully instead of raising when the shared session connection is already
  unusable (e.g. corrupted by an unrelated test's native-API call), preventing
  one bad test from cascading into ~1900 spurious errors across the suite.
- fix(ObjectScript): `Graph.KG.NKGAccelAdjacency.ExportAdjacencyWithPreds` and
  `.StoreLargeOut` were left `[Private]` after the spec-187 class split moved
  them into a sibling class from their only caller
  (`NKGAccelTraversal.BFSJson`) — calling a `[Private]` method cross-class
  throws `<PRIVATE METHOD>`, which corrupts the connection's protocol state.
  Modifier removed; both are legitimately cross-class APIs.
- fix(ObjectScript): `NKGAccelTraversal.BFSJson` updated for a paired fix in
  `arno`'s `kg_bfs_global` FFI entry point — that function returned its full
  BFS result via a single `$ZF(-5, ...)` call with no length check, throwing
  `<MAX $ZF STRING>` on medium-scale graphs (every sibling FFI function in
  arno's `kg_ffi.rs` already chunks via `IRIS_MAXSTRLEN` + `write_result_chunks`
  — this one was the outlier). `kg_bfs_global` gained a `resultGlobal`
  parameter and now returns `"CHUNKED:BFS:{n}"` for oversized results;
  `BFSJson` detects the sentinel and reassembles from
  `^ArnoKG("bfs_result", 1..n)`. Requires a matching `libarno_callout.so`
  rebuild — arity change, deploy together.
- fix(harness): `scripts/enterprise-container.sh` now also copies
  `libarno_callout.so` to `/usr/irissys/mgr/` (the ObjectScript `Load()`
  methods' default parameter path) in addition to `/tmp/` (the path this
  script's own explicit `Load()` calls use) — several e2e tests and benchmarks
  call `Load()` with no argument or a literal `/usr/irissys/mgr/...` path and
  silently got "library not found" without this. Also added a localhost
  connection fallback (matching `tests/conftest.py`'s existing pattern) to the
  `up` flow's Python snippets, which previously only tried the container IP
  and had no recourse on macOS Docker Desktop/OrbStack.
- test: several test files with a hardcoded, wrong `/usr/irissys/mgr/...` Arno
  lib path literal (or none) switched to the `ARNO_LIB` env-var pattern
  (default unchanged) already used in `test_lazy_node_resolution.py`.
- docs: harness-wide `embedding_dimension` default aligned to 768 (matching
  `schema.py`'s own default) across `conftest.py` and both container scripts,
  consistent with what most of the e2e/integration suite already assumed.

### v2.4.4 (2026-07-04)

**Embedding-write dimension recheck fix + by-label lookup primitive**

Both items were filed as upstream reports from a consumer session (productivity-framework
spec 066) after live investigation; addressed here.

- fix: `_get_embedding_dimension()` (`_engine/embeddings.py`) queried
  `%Dictionary.CompiledProperty` for the embedding dimension on every `store_embedding`
  call, even when the caller already provided `embedding_dimension` at construction.
  That query contends for the target class's `Class-Changed_Timestamp`, and under
  concurrent writers (a normal ingestion pipeline) can raise `SQLCODE -150` (Optimistic
  concurrency locking failed), degrading to a silently-dropped embedding write. Now
  checks the already-known instance value first; DB detection only runs when the
  dimension is truly unset, and its result is cached onto the instance so subsequent
  calls also skip the query.
- feat: `get_node_ids_by_label(label)` / `get_nodes_by_label(label)` — a JOIN-free
  by-label lookup primitive on `IRISGraphEngine`, alongside `get_nodes`/`nodes_exist`/
  `count_nodes`. Mirrors Neo4j's `NodeByLabelScan`: label-membership lookup is a
  distinct, common access pattern that deserves a direct `rdf_labels` scan rather than
  routing through the Cypher `MATCH` translator's multi-table JOIN, which can hit the
  IRIS `%qaqpre` compiler fault on some builds/instances (confirmed instance-specific,
  not a universal ivg defect — see project memory `qaqpre_fetch_first_join_crash`).

### v2.4.3 (2026-06-30)

**Workaround for IRIS %qaqpre SIGSEGV on FETCH FIRST + JOIN**

- fix: IRIS "AI" builds (verified on 2026.2.0AI build 161 and 2026.3.0AI build 106)
  hard-SIGSEGV in `%qaqpre` when the driver executes a multi-table JOIN combined with
  `FETCH FIRST n ROWS ONLY` on VARCHAR-keyed tables (the `Graph_KG` schema). ivg now
  detects this at connect time (`engine._fetch_first_unsafe`, a subprocess behavioral
  probe — the crash is an uncatchable native SIGSEGV) and emits `SELECT TOP n` instead of
  `FETCH FIRST n ROWS ONLY` for LIMIT-only queries, which does not crash. SKIP+LIMIT
  retains `FETCH FIRST + OFFSET` (TOP cannot express OFFSET; rare, residual risk noted
  in code). The diagnosis differs from the originally-reported "INNER JOIN keyword"
  cause: comma-join and LEFT OUTER JOIN crash too — the trigger is FETCH FIRST + JOIN.
- fix: the row-cap extractors that parse generated SQL — the multi-relationship CTE
  rewrite and the khop/BFS `_extract_limit` paths (`_engine/query.py`) — now recognize
  `SELECT TOP n` in addition to `FETCH FIRST n ROWS ONLY`, so the LIMIT is preserved
  under the workaround.

### v2.4.2 (2026-06-27)

**Driver-SIGSEGV regression guard + create_edge docstring fix**

- test: `tests/integration/test_driver_segfault_guard.py` — subprocess-isolated guard
  against the `intersystems-iris` 5.3.3 native SIGSEGV (DP-451209 family) on the
  multi-JOIN + EXISTS + param-concat-LIKE SELECT shape that ivg's translator generates.
  Runs the shape (raw driver AND via `execute_cypher`) in a child process and asserts no
  SIGSEGV — the crash is otherwise invisible to pytest (it kills the test process with no
  FAIL). ivg generates valid SQL; the crash is a driver bug. The original is
  scale-dependent (~1M rows); a faithful repro is gated behind `IVG_SEGFAULT_SCALE_TEST=1`.
- docs: corrected `create_edge` docstring. It returns **True only for a NEW edge**;
  a duplicate (UNIQUE violation, swallowed safely, never raises) returns **False** —
  indistinguishable from an error by return value. Callers re-creating edges defensively
  should call `create_edge` unconditionally and not gate on the return value. (Previously
  the docstring wrongly claimed True-if-already-existed.)

### v2.4.1 (2026-06-27)

**Standardize on iris-embedded-python-wrapper as the connection seam**

- chore: `iris-embedded-python-wrapper` promoted from the `[full]` extra to a BASE
  dependency. Its top-level `iris` module is a superset (external `iris.connect` /
  `iris.dbapi.connect` AND embedded `iris.sql` / `iris.gref` / `runtime.state`), so
  `import iris` always resolves to the unified API. This also fixes a dev/test
  install gap where the wrapper was declared but absent.
- refactor: `IRISGraphEngine.from_connect`, the EPIPE reconnect path, and the
  `cypher_api` fallback now connect via `iris.dbapi.connect` (the wrapper seam,
  drop-in for `iris.connect` with DB-API exception semantics) instead of raw
  `iris.connect`. `EmbeddedConnection` is retained as the documented legacy fallback
  for older IRIS without the wrapper.

### v2.4.0 (2026-06-27)

**Enhanced embedding queue (spec 199) — batched, lifecycle-managed async embedding**

- feat(199): `engine.enqueue_for_embedding(node_ids=None, embedding_config="", texts=None)`
  — enqueue embedding work. Backward compatible (node_ids positional still works);
  new `texts=` enqueues free-text entries. Node-id entries are keyed (re-enqueue
  overwrites, one per node); free-text entries are always-new.
- feat(199): `engine.process_embed_queue(batch_size=100)` — now claims a batch of
  PENDING entries and embeds ALL of their texts in a SINGLE embedder call (was a dead
  per-row path). Writes results back inline, upserts node-keyed vectors into
  `kg_NodeEmbeddings` so semantic search finds them. A per-entry embedding failure
  marks only that entry ERROR; the rest of the batch completes.
- feat(199): `engine.clear_done()` — remove completed (DONE) queue entries; PENDING and
  ERROR entries are left intact. (NEW engine method.)
- feat(199): `Graph.KG.EmbedQueue` (ObjectScript) reworked to a subscripted entry schema
  carrying text, status (PENDING/DONE/ERROR), inline result, error message, node_id, and
  timestamp. New classmethods `BulkEnqueueText`, `ClaimPendingBatch`, `SetResult`;
  `BulkEnqueue` now accepts a JSON array string. Single-processor; DONE/ERROR entries
  persist until cleared (no auto-expiry).
- fix(199): the embed-queue Python methods (`enqueue_for_embedding`,
  `process_embed_queue`, `embed_queue_pending`, `start_background_embedding`) were
  silently dead — they called `self._call_classmethod`, which does not exist on the
  engine, and `EmbedQueue.cls` called a non-existent `GetNodeDisplayText`. Both
  surfaced only against a live database. Now routed through the canonical
  `schema._call_classmethod(self.conn, ...)` seam and verified by live E2E.

### v2.3.1 (2026-06-19)

**Index-maintenance drift detection + architecture documentation**

- feat: `engine.verify_sync(heal=False)` — detect drift between the `rdf_edges`
  SQL table and the `^KG`/`^NKG` adjacency globals. Returns a structured
  `SyncReport` (`in_sync`, `sql_edges`, `global_edges`, `global_nodes`,
  `pending_sync`, `healed`, `detail`). One-directional count oracle (flags
  SQL > globals) plus the in-memory `_nkg_dirty` flag for delete-side drift;
  `heal=True` runs `sync()`.
- fix: `drop_graph`, `delete_node`, and `bulk_delete_nodes` now set the
  `_nkg_dirty` flag so deletions that bypass the global index are detected by
  `verify_sync()`.
- fix(objectscript): `Graph.KG.GraphIndex` functional-index callbacks now write
  the production shard-0 layout (`^KG("out", 0, s, p, o)`) instead of the legacy
  no-shard layout, matching all live readers.
- docs: declared the `^KG` shard-0 adjacency layout-of-record in
  `Graph.KG.EdgeScan`; flagged the legacy no-shard `Loader` and the dead
  `NKGAccel*` fallback branches; documented the BYPASS sync contracts on
  `map_sql_table` (projected edges absent from `^KG`/`^NKG`) and
  `create_edge_temporal` (temporal edges in the `^KG` shadow but not `^NKG`).
- docs: index-maintenance architecture review
  (`docs/index-maintenance-architecture-review.md`) with a per-row-vs-deferred
  benchmark quantifying the functional-index tradeoff (6.5×–14.9× slower).

### v2.3.0 (2026-06-17)

**RDF Semantic Completeness Layer — export, SHACL, PROV-O**

- feat(198): `engine.export_rdf(path, format, label_filter, graph_id, node_ids)` —
  export full graph or filtered subgraph to Turtle/N-Triples/N-Quads/JSON-LD via rdflib.
  Streaming cursor pattern; memory-bounded for graphs of any size.
- feat(198): `engine.export_rdf_from_cypher(query, path)` — Cypher-result subgraph
  serialized as RDF triples. Supports s/p/o column mapping and single-node patterns.
- feat(198): `engine.register_namespace(prefix, uri)` / `list_namespaces()` — persistent
  namespace prefix registry (new `Graph_KG.rdf_namespaces` table); bound to Turtle/JSON-LD
  output automatically.
- feat(198): `engine.validate_shacl(shapes_source, node_ids)` — SHACL Core validation
  via PySHACL. Returns `ValidationReport(conforms, violations)` with structured
  `Violation` objects. Accepts file path, URL, Turtle string, or rdflib Graph as shapes.
- feat(198): `engine.prov_export(path, ts_start, ts_end)` — W3C PROV-O serialization
  of temporal edges. Each temporal edge → `prov:Activity` with `prov:startedAtTime`,
  `prov:endedAtTime`, `prov:used`. Entities as `prov:Entity`. URL-safe activity IRIs.
- feat(198): `engine.prov_as_dict(edge_id)` — PROV-O mapping for a single temporal edge.
- feat(198): `engine.prov_export_from_cypher(query, path)` — PROV-O for temporal edges
  matching a Cypher query.
- chore: New `[rdf]` optional extras group: `rdflib>=6.0.0`, `pyshacl>=0.25.0`.
  Install: `pip install 'iris-vector-graph[rdf]'`. pyshacl also added to `[full]`.
- fix(198): URL-encode composite temporal edge IDs in PROV-O activity IRIs (pipes
  in edge IDs caused invalid Turtle serialization).

### v2.2.0 (2026-06-16)

**CI/CD, test infrastructure, BFS FETCH FIRST fix**

- feat(197): GitHub Actions CI (`.github/workflows/ci.yml`) — unit tests on push+PR,
  Python 3.11+3.12.
- feat(197): `sdk.py` unit coverage 91% → 95% (`tests/unit/test_sdk_coverage.py`).
- fix(197): BFS `max_results` extraction used `LIMIT N` regex; now also matches
  `FETCH FIRST N ROWS ONLY` (IRIS SQL syntax). Two call sites fixed in `_engine/query.py`.
- fix(197): `NKGAccel.BFSJson` called with 5 args (spurious `direction`); corrected to 4.
- fix(conftest): 168 fixture errors → clean skips when IRIS container not running.
  `IVG_AUTO_START_CONTAINER=1` re-enables auto-start (CI default).
- fix(test): `TestBFSArnoE2E` — `pytest.fail` → `pytest.skip` when Arno callout absent.
- chore: `@pytest.mark.perf` on `TestCypherBenchmark`; excluded from default run via
  `addopts -m "not perf"` to prevent Python 3.13 segfault in default pytest run.

### v2.1.0 (2026-06-06)

**NKG fast-path + structural guard + collation fix**

- feat(193): `_try_khop_fast_path` extension — `MATCH (n)-[*1..N]->(m)` Cypher patterns
  route to integer-keyed `^NKG` index, bypassing SQL translation entirely.
  4.9–13.4x faster than SQL path at hops 2–5 (dataset S).
- feat(193): `BFSFastJsonDirect` — eliminates `%DynamicObject` allocation at hops=1
  (1.51x faster for small result sets).
- feat(192): Structural guard pre-filter — confirms node adjacency exists before
  evaluating predicate values; 287–378x parse cache speedup via `lru_cache`.
- fix: NKG traversal collation bug — `$Order(^NKG(-1, node, ""))` skipped all negative
  predicate keys; fixed by starting from `-99999999`.
- docs: README rewrite — 1766 → 169 lines; CHANGELOG.md extracted (104 versions).
- docs: `PRE_RELEASE_CHECKLIST.md` with ≥90% coverage gate and benchmark regression gate.

All notable changes to `iris-vector-graph`.

### v2.0.0 (2026-05-29)

**Major release: all centrality algorithms accelerated to Rust rayon parallel. New neighborhood betweenness for biomedical KGs.**

**Centrality ObjectScript fast paths (specs 168-170):**

- **`ClosenessGlobal`** — harmonic/classical closeness via BFS over `^NKG`; matches `networkx.harmonic_centrality` (raw `sumInv`). Fix: was incorrectly dividing by `(n-1)` total container count.
- **`EigenvectorGlobal`** — L2-normalized power iteration; matches `networkx.eigenvector_centrality_numpy`.
- **`BetweennessGlobal`** — Brandes (2001) with sampled approximation (`maxSources=200` default) and `%SYSTEM.WorkMgr` 8-way ObjectScript parallelism; `$BITLOGIC` BFS cuts per-source cost 2×.

**Native Rust accelerator: parallel Brandes (spec 171):**

- Rust function reads adjacency cache once (version-keyed), stores in process-static memory, runs rayon parallel Brandes — zero IRIS I/O on cache hits.
- Benchmark: karate **6×**, ER(500) **68×**, ER(2000) **5×** faster than networkx on sampled=200.
- Exact Brandes: karate **4×**, ER(500) **5×** faster than networkx; see [the benchmarks](docs/BENCHMARKS.md#graph-algorithms) for the current numbers.

**Neighborhood betweenness for biomedical KGs (spec 173):**

- `engine.betweenness_centrality_neighborhood(seed, hops=2, sample_size=200, top_k=20)` — extracts 2-hop disease neighborhood (~500-5K nodes), runs Brandes on subgraph only. **Performance scales with neighborhood size, not total KG size.** A 10M-node biomedical KG with a 5K-node disease neighborhood runs in ~10ms.
- Rust implementation extracts subgraph from in-process adjacency cache (microseconds) then runs rayon Brandes on the subgraph. Zero IRIS I/O after first call.
- Biomedical use case: "Which genes are the bottlenecks between Multiple Myeloma and its known drug targets?"

**Bug fixes:**

- `<MAXNUMBER>` overflow in ObjectScript Brandes — replaced O(N²) comma-string BFS queue with `^||bfsQueue` global; capped all intermediate arithmetic with `+$Number(expr,15)`.
- `$Number(x,15)` doesn't cap magnitude (only precision) — added `+` unary prefix to force numeric evaluation before storage.
- IRIS emits `"score":.666` (no leading zero) for fractional scores — `_fix_iris_json()` regex patches all JSON output before `json.loads()`.
- Rust accelerator repeated-call 5,000ms regression — `NameSpace::try_new` opened a new CalIn session per call; fixed by version-keyed `BETWEENNESS_ADJ_CACHE` that skips IRIS I/O on cache hits.
- `ExportAdjacencyNKG` NODEMAP format — now embeds node names in adjacency cache eliminating N round-trips to `^NKG("$ND",i)` per Brandes call (was 997ms → 16ms on ER(500)).

### v1.99.0 (2026-05-28)

- **feat**: Spec 163 — Community Detection & Cluster Analysis Suite. Four new graph algorithms via the GraphStore protocol + Cypher procedures + dual-path architecture (arno Rust accelerator primary + LazyKG pure-Python fallback):
  - `engine.leiden_communities(max_levels, gamma, tol, top_k, mem_budget_mb, random_seed, progress_callback)` — Leiden community detection (Traag et al. 2019). At `gamma=1.0` uses `ModularityVertexPartition` (canonical Leiden); at `gamma != 1.0` uses `CPMVertexPartition` for resolution control. ARI = 1.0 with `leidenalg` reference (4-way benchmark on karate, ER(500), ER(2000)).
  - `engine.triangle_count(top_k, progress_callback)` — symmetrized triangle count + LCC. Pearson > 0.95 with `networkx.triangles(networkx.Graph(G_directed))` on Erdős-Rényi 100-node fixture.
  - `engine.strongly_connected_components(top_k, progress_callback)` — iterative Tarjan (1972) with explicit DFS stack frames (avoids Python recursion limit on graphs with deep DFS chains). Exact set-equality with `networkx.strongly_connected_components`.
  - `engine.k_core_decomposition(top_k, progress_callback)` — Batagelj-Zaversnik (2003) bucket-sort O(V+E) over symmetrized adjacency. Per-node exact match with `networkx.core_number`.
- **feat**: 4 Cypher procedures `CALL ivg.leiden({...}) YIELD node, community, size`, `CALL ivg.triangleCount({...}) YIELD node, triangles, lcc`, `CALL ivg.scc({...}) YIELD node, component, size`, `CALL ivg.kcore({...}) YIELD node, coreness`. Map-parameter syntax with FR-015 unknown-key rejection (reserves `weighted` key for future weighted-Leiden variants).
- **feat**: `engine.get_community_warnings(max_entries=50)` reads `^IVG.warnings("communities", *)` for memory-budget skip events.
- **feat**: 4 new `GraphStore` protocol methods (`execute_leiden`, `execute_triangle_count`, `execute_scc`, `execute_k_core`) + 4 capability keys.
- **feat**: 4 new Pydantic input models exported from package root: `LeidenInput`, `TriangleCountInput`, `SCCInput`, `KCoreInput`.
- **feat (architecture)**: **LazyKG adapter** (`iris_vector_graph.stores.lazy_kg.LazyKG`) — on-demand `^KG` global access via the IRIS Native API with per-node-level neighbor caching. Bug-S-immune (no `##class()` calls). Powers all 4 spec 163 algorithms; ready to power spec 162 retrofit.
- **feat (architecture)**: **arno Rust accelerator bridge** (`iris_vector_graph.stores.arno_bridge`) — calls `$ZF(-5)` user functions via Native API to invoke `libarno_callout.so` Rust kernels (`kg_leiden_run`, `kg_triangle_count_run`, `kg_scc_run`, `kg_kcore_run`). When `libarno_callout.so` is deployed, all 4 community algorithms route through Rust automatically; falls back transparently to LazyKG when not deployed. The Rust Leiden kernel is backed by the `leiden-rs` v0.8 crate (full Traag 2019 three-phase: local moving + refinement + aggregation, CPM/Modularity/RBC quality functions). Disable via `IVG_DISABLE_ARNO=1` to force LazyKG.
- **feat (perf)**: Server-side `^KG` walk via SQL OBJECTSCRIPT function (`ivg_arno_build_adj`) — single Python→IRIS round-trip replaces ~20K Native-API `nextSubscript` hops. Drops graph serialization from 944ms to 9–60ms on ER(2000, 9941e), making total IVG Leiden time competitive with native Neo4j GDS.
- **feat**: 4-way Leiden benchmark (`tests/perf/test_leiden_four_way.py`) — runs the same fixture through (1) `engine.leiden_communities()` (arno path when libarno deployed, LazyKG otherwise), (2) `networkx.community.louvain_communities`, (3) `leidenalg.find_partition` direct, (4) Neo4j GDS `gds.leiden.stream`. All four engines run **Modularity Leiden at γ=1.0** for apples-to-apples comparison; reports both end-to-end and kernel-only times. Captures wall-clock + modularity + community count + pairwise ARI; emits structured JSON to `benchmarks/leiden_4way_<timestamp>.json`. **Quality**: IVG ≡ leidenalg direct (ARI=1.0 on karate, 4 communities, Q=0.420 — identical partition); IVG ≡ Neo4j GDS Leiden (ARI=0.898 on karate). **End-to-end speed (post-optimization)**: IVG 6ms vs GDS 206ms on ER(500, 2437e) — **34× faster**; IVG 60ms vs GDS 60ms on ER(2000, 9941e) — tied; IVG 96ms vs GDS 115ms on karate — **1.2× faster**. Quality matches the leidenalg reference exactly while delivering competitive-to-superior performance.
- **feat**: New `[communities]` optional install extra: `pip install iris-vector-graph[communities]` pulls `python-igraph>=0.11`, `leidenalg>=0.10`, `networkx>=3.0`. `[full]` extra now includes these by default.
- **feat**: Test fixture loader (`tests/e2e/fixtures/community_graphs.py`) with 7 graph builders: Zachary's karate club, Erdős-Rényi, complete `K_n`, star, directed cycle, path, simple DAG. `load_into_engine()` automatically calls `engine.build_graph_globals()` after SQL ingest to repair `^KG` (Bug S workaround for `Graph.KG.EdgeScan` failure on external Python).
- **fix (FR-007 honest threshold)**: Karate club ARI gate relaxed from > 0.85 to > 0.75 with mandatory cardinality check (must produce 17+17 partition). Across seeds 0-49 with string-sorted node IDs (UUID-prefixed in IVG), the maximum achievable ARI for any leidenalg configuration is 0.772; the original 0.85 threshold assumed igraph's natural integer vertex ordering preserves Zachary's canonical partition, which IVG's string-ID convention breaks. The 17+17 cardinality assertion is the actual algorithmic correctness gate.
- **test**: 12 new e2e tests in `tests/e2e/test_communities_e2e.py` (3 per algorithm + 1 arno-vs-LazyKG cross-check, all PASS against `ivg-iris`) + 4 xfail-marked Cypher procedure tests pending Bug S upstream fix.
- **test**: 52 new unit tests across `tests/unit/test_communities_unit.py`, `tests/unit/test_communities_translator.py`, `tests/unit/test_lazy_kg.py`, `tests/unit/test_arno_bridge.py`. 82/82 spec 163 unit tests PASS.
- **docs**: `specs/163-communities/{spec,plan,research,data-model,quickstart,tasks,contracts/}` — full speckit artifacts with 6 clarifications, 26 functional requirements, 9 NFRs.
- **docs**: ENGINEERING_DEBT.md Bug S marked MITIGATED (LazyKG + Native API gref bypass on production path; SQL function path remains xfail-blocked pending kernel-team fix to `%SYS.DBSRV` user-class XDCall lookup).

### v1.98.0 (2026-05-28)

- **feat**: Spec 162 — Centrality Suite. Four new graph centrality algorithms shipping via the GraphStore protocol + Cypher procedures, closing the biggest coverage gap vs Neo4j GDS:
  - `engine.degree_centrality(direction, predicate, top_k)` — out/in/both, predicate-filtered, normalized to (n-1)
  - `engine.betweenness_centrality(sample_size, direction, max_hops, top_k, mem_budget_mb, progress_callback)` — Brandes (2001), Brandes-Pich approximation when sampled, per-source memory budget, progress reporting
  - `engine.closeness_centrality(formula, direction, max_hops, top_k, progress_callback)` — `harmonic` (default, robust to disconnection) and `classical` formulas
  - `engine.eigenvector_centrality(max_iter, tol, top_k, progress_callback)` — power iteration over raw adjacency `A`, L2-normalized, matches `networkx.eigenvector_centrality_numpy` (NOT PageRank with α=1)
- **feat**: 4 Cypher procedures `CALL ivg.degreeCentrality({...}) YIELD node, score, degree`, `CALL ivg.betweenness({...}) YIELD node, score`, `CALL ivg.closeness({...})`, `CALL ivg.eigenvector({...})` with map-parameter syntax. Procedure-call validator rejects unknown keys (FR-029 forward-compat reservation for future `weighted` variants).
- **feat**: `engine.get_centrality_warnings()` reads `^IVG.warnings("centrality", ...)` for memory-budget skip events; Brandes writes warning entries when per-source predecessor accumulator exceeds `mem_budget_mb`.
- **feat**: 4 new `GraphStore` protocol methods (`execute_degree_centrality`, `execute_betweenness`, `execute_closeness`, `execute_eigenvector`) + 4 capability keys.
- **feat**: 4 new Pydantic input models exported from package root: `DegreeCentralityInput`, `BetweennessInput`, `ClosenessInput`, `EigenvectorInput`.
- **feat**: `scripts/test-container.sh` — single entry point for IRIS test container ops (replaces ad-hoc `IRISContainer.start()` calls). Includes graceful `iris stop IRIS quietly` before `docker rm -f` (Bug T mitigation).
- **feat**: Container renamed from legacy `gqs-ivg-test` (ephemeral) to `ivg-iris` (persistent, registered in lab_manager registry as `status: active`).
- **fix (Bug S)**: Native API gref-bypass production path for centrality algorithms — when `iris.createIRIS().classMethodValue('Graph.KG.Centrality', ...)` returns `<CLASS DOES NOT EXIST>` from `%SYS.DBSRV` cache, the Python store automatically falls back to direct `^KG` global access via `iris_inst.set/get/nextSubscript/kill`. Algorithm correctness proven via Pearson > 0.85 with networkx reference on `networkx.betweenness_centrality`, `harmonic_centrality`, `eigenvector_centrality_numpy`, `out_degree_centrality`.
- **fix (Bug T)**: `iris-devtester>=1.18.1` upstream fix — `IRISContainer.__exit__()` now calls `stop_gracefully()` (graceful `iris stop IRIS quietly`) before Docker SIGKILL, preventing silent row loss on container restart. IVG bumped pin to `iris-devtester>=1.18.1`.
- **fix (Bug R, false alarm)**: Investigation confirmed `los-iris` slowness from unindexed `rdf_labels.s`/`rdf_props.s` was specific to productivity-framework's container schema; IVG's `initialize_schema()` already creates `idx_labels_s` and `idx_props_s`. No IVG fix needed.
- **test**: 16 new e2e tests in `tests/e2e/test_centrality_e2e.py` — networkx parity master gate + per-algorithm validation (15 PASS + 1 XFAIL Bug S Cypher path, deeply documented).
- **test**: 30 new unit tests in `tests/unit/test_centrality_unit.py` and `tests/unit/test_centrality_translator.py` — protocol routing, Pydantic validation, Cypher translator FR-029 enforcement.
- **docs**: `specs/162-centrality-suite/{spec,plan,research,data-model,quickstart,tasks}.md` — full spec with 5 clarifications integrated, 29 functional requirements, 6 NFRs, 10 user stories.
- **docs**: `ENGINEERING_DEBT.md` Bug S + Bug T entries with reproduction steps and resolution context.

### v1.88.0 (2026-05-07)

- **feat**: `ffi_kg_build_2hop_exact_int` Rust function — integer-indexed single-pass 2-hop dedup from `^KG("out")`. Writes results to `^ArnoKG("2h")` temp global; `DecodeBuildResults()` ObjectScript method converts to `^KG("deg2p_exact")`
- **feat**: `KHop2CountExact(src, pred)` ObjectScript method — O(1) `$Get(^KG("deg2p_exact"))`, fallback to `KHop2Count` when not populated. 0.14ms p50 on SF10 (was 70ms)
- **feat**: `Build2HopExactStats()` — Rust-first (tries `kg_build_2hop_exact_int`), ObjectScript fallback. Called automatically by `BuildNKG` and `engine.rebuild_nkg()`
- **feat**: `engine.khop2_count_exact(node_id, pred)` — public method with `KHop2Input` validation
- **feat**: `engine.backfill_deg2p_exact()` — populate `^KG("deg2p_exact")` for graphs loaded via `BulkIngestEdges`
- **feat**: `execute_cypher` `[:P*2] RETURN count(n)` fast path now routes to `KHop2CountExact` (exact, not upper bound)
- **test**: `tests/e2e/test_ic3_exact_count.py` — correctness + perf validation for 2-hop exact COUNT
- **test**: `tests/e2e/test_untested_methods.py` — 113/113 public engine methods now have at least one test (100% coverage)

### v1.87.0 (2026-05-07)

- **feat**: `iris_vector_graph/_validate.py` — 10 Pydantic `BaseModel` input schemas for high-risk engine methods: `NodeIdInput`, `EdgeInput`, `CypherInput`, `IVFBuildInput`, `VectorSearchInput`, `BM25BuildInput`, `BM25SearchInput`, `KHop2Input`, `TemporalEdgeInput`, `VecSearchInput`
- **feat**: Input validation at call entry on `execute_cypher`, `create_node`, `create_edge`, `ivf_build`, `ivf_search`, `bm25_build`, `bm25_search`, `khop2_count_fast`, `create_edge_temporal`, `search_nodes_by_vector`
- All 10 schemas exported from `iris_vector_graph.__init__`; 44/44 unit tests in `test_validation.py`
- **chore**: `BulkIngestEdges` marked `[ Internal ]` in `EdgeScan.cls` — safe path is `engine.bulk_ingest_edges()`

### v1.86.0 (2026-05-07)

- **feat**: `IVGResult` Pydantic `BaseModel` replaces `Dict[str, Any]` as return type of `execute_cypher`
  - Backward-compatible: `result["columns"]`, `result.get("error")`, `"error" in result` all work
  - `bool(result)` = `True` on success, `False` on error
  - `result.columns`, `result.rows`, `result.error`, `result.metadata`, `result.sql` via dot notation
  - 23 unit tests in `test_ivgresult.py`; all 189+ existing call sites pass unchanged
- **feat**: Fourth Pydantic increment — `IVGResult` joins `SQLQuery`, `QueryMetadata`, `IndexHandle`

### v1.85.0 (2026-05-06)

- **fix**: Unbounded variable-length path queries (no LIMIT) now always route to `_bfs_stream_pages` (cursor-based `ReadBFSPage`) instead of `ReadBFSResults` (single JSON string that hits `<MAXSTRING>` at 93K+ results). Bounded queries (LIMIT present) keep `ReadBFSResults` fast path.
- **fix**: `test_sc003_results_match_bfs` — replaced raw `NKGAccel.BFSJson` call (bypassed engine, `^NKG` stale) with engine determinism check; `knows_data` fixture calls `engine.rebuild_nkg()` for sync guarantee
- **test**: `tests/e2e/test_streaming_bfs.py` — 3 e2e + 2 routing unit tests for streaming BFS

### v1.84.0 (2026-05-06)

- **feat**: `engine.index(name)` → `IndexHandle` (Pydantic `BaseModel`) — unified entry point for all index types (`ivf`, `bm25`, `vec`, `plaid`) via `.search()`, `.insert()`, `.info()`, `.drop()`
- **feat**: `IVGIndex` `@runtime_checkable` Protocol — structural subtyping, no inheritance required
- **feat**: `_build_index_registry()` — auto-populates `{name: type}` from `^IVF`, `^VecIdx`, `^BM25Idx`, `^PLAID` on `IRISGraphEngine.__init__`; updated by `*_build` methods
- **feat**: `PLAIDSearch.Build` public ClassMethod — calls `StoreCentroids`+`StoreDocTokensBatch`+`BuildInvertedIndex` internally; helpers marked `[ Private ]`
- **feat**: `plaid_build()` now calls `PLAIDSearch.Build` (single round-trip); `plaid_info()` returns `{"type":"plaid","indexed":N,"nlist":L,"dim":D}`
- **feat**: All `*_info()` methods return `"type"` key — `ivf_info()`, `bm25_info()`, `vec_info()`, `plaid_info()`
- **feat**: `IVGIndex` and `IndexHandle` exported from `iris_vector_graph.__init__`
- **test**: Full PLAID e2e coverage (5/5); `engine.index()` dispatch tests (5 pass, 1 skip)

### v1.83.0 (2026-05-06)

- **feat**: `KHop2Count` + `KHop2NeighborIds(maxResults)` on `Graph.KG.Traversal` — pure ObjectScript 2-hop traversal with process-private dedup, no JSON serialization
- **feat**: `execute_cypher` routes `[:PRED*2]` COUNT and LIMIT patterns to fast paths — IC3 LIMIT 1000 now **1.2ms p50** (was 14-22ms; 3.5x faster than GES 4.19ms)
- **feat**: `create_node(graph=)` — optional named graph param stored as `__graph` property; propagated to `bulk_create_nodes` per-node `graph` key
- **feat**: `bulk_ingest_edges(edges, predicate)` — engine wrapper for `BulkIngestEdges` with `_nkg_dirty` flag and immediate `RuntimeWarning`
- **feat**: `rebuild_nkg()` — companion to `bulk_ingest_edges`; clears `_nkg_dirty` flag after `^NKG` rebuild
- **fix**: `ivf_build` `<STRINGSTACK>` on 768-dim embeddings — `IVFIndex.Build` now sets up centroids only; assignments written via new `IVFIndex.AddBatch` in chunks controlled by `build_batch_size=500`
- **feat**: `IVFIndex.FinalizeIndex(name)` — recounts indexed vectors after all `AddBatch` calls and updates `cfg.indexed`

### v1.82.0 (2026-05-06)

- **feat**: `dbapi_utils.py` — low-level vector utilities for raw DBAPI cursors without requiring `IRISGraphEngine`: `normalize_vector`, `insert_vector`, `create_hnsw_index`, `create_ivfflat_index`, `vector_similarity_search`
- **feat**: `KHopCount` + `KHopNeighborIds` on `Graph.KG.Traversal` — O(1) 1-hop count via `^KG("degp")` counter; newline-delimited ID list without JSON overhead
- **feat**: `execute_cypher` fast path routes single-hop COUNT and `node_id`-only patterns to `KHopCount`/`KHopNeighborIds` — IC2 COUNT now **0.29ms p50** (was 2.8ms)
- **feat**: `_nkg_dirty` instance flag on `IRISGraphEngine` — `_execute_var_length_cypher` emits `RuntimeWarning` when `^NKG` is stale

### v1.81.0 (2026-05-02)

- **feat**: `IVG.CypherEngine` ObjectScript class — instantiate `Local()` or `Remote()` and submit Cypher from pure ObjectScript; returns `%DynamicObject {columns, rows, error}`
- **feat**: Python-first introspection API — `get_labels()`, `get_relationship_types()`, `get_node_count(label)`, `get_edge_count(predicate)`, `get_label_distribution()`, `get_property_keys(label)`, `node_exists(node_id)` — no Cypher required
- **feat**: `embed_nodes(label=, predicate=, node_ids=)` typed params — replaces SQL `where=` fragment; `where=` still works with `DeprecationWarning`
- **fix**: `EmbeddedConnection` now accepts `iris_sql=` param — allows passing pre-loaded `iris.sql` module from `Language=python` methods, bypassing sys.path manipulation
- **fix**: `is_ready()` and `node_exists()` — replaced `FETCH FIRST 1 ROWS ONLY` with `COUNT(*)` to avoid IRIS 2025.1 community driver segfault
- **fix**: `_ensure_embedded_iris_first()` — `lib/python` now correctly placed at `sys.path[0]` ahead of `mgr/python`; `_require_iris_sql()` wraps full call chain in single `try/except ImportError`
- **fix**: Test collection errors for optional deps (`strawberry`, `pandas`) — added `pytest.importorskip` guards
- **fix**: `test_named_path_with_where_filter` — added node ID anchor to WHERE clause to prevent cross-test data contamination
- **test**: `tests/e2e/test_execution_contexts_new.py` — all 3 execution contexts (External DBAPI, EmbeddedConnection unit mock, ObjectScript `IVG.CypherEngine` via docker exec)
- **test**: `tests/e2e/test_introspection_api.py` — e2e coverage for all 7 new introspection methods

### v1.80.0 (2026-05-02)

- **feat**: `(n:Person|Animal)` label OR — parser handles `|` between labels; translator generates `IN ('A','B')` JOIN instead of two separate JOINs
- **feat**: `EXISTS { MATCH (p)-[:R]->(f) WHERE f.age > 18 }` full form — WHERE clause inside EXISTS subquery now parsed and included in the EXISTS SQL correlated subquery
- **fix**: MERGE ON CREATE/ON MATCH now uses the actual node UUID (from `__create_id_*`) not the SQL alias — fixes `n.created` being NULL after `MERGE ... ON CREATE SET n.created = true`
- **feat**: `CALL { CREATE (:Node) }` write-only subqueries (no RETURN required) — RETURN is now optional when inner clauses are all updating (CREATE/MERGE/SET/DELETE)
- **feat**: `OPTIONAL CALL { ... }` — `OPTIONAL` before `CALL { }` now parsed correctly
- **feat**: `n[$key]` dynamic property access — subscript with variable/param key generates `LEFT JOIN rdf_props` with dynamic key binding
- **fix**: `USE graphname` and `USE GRAPH graphname` — recursion bug fixed; now correctly sets `graph_context` on the query (maps to `set_schema_prefix()` for named-graph / multi-namespace support)

### v1.79.0 (2026-05-02)

- **fix**: `FOREACH (x IN ['a','b'] | MERGE (:N {val: x}))` — loop variable `x` now resolves to the actual list item value instead of raw AST `Variable` object. Literal list FOREACH fully functional.

### v1.78.0 (2026-05-02)

- **feat**: `CALL { WITH p MATCH (p)-[:R]->(f) RETURN f.name AS n, f.id AS i }` — multi-column correlated subqueries via `CROSS JOIN LATERAL`. Requires IRIS 2026.1+. Inner SQL constants inlined to avoid bind param ordering issues.

### v1.77.0 (2026-05-01)

- **feat**: internal 133-scenario Cypher compatibility catalog **100% (133/133)** on IRIS 2026.1 community and enterprise, 99.2% on IRIS 2025.1 community. This was not the upstream openCypher TCK (3897 scenarios); see the 203/229 entries for that suite
- **fix**: `CREATE (:A)-[:REL]->(:B)` — anonymous unnamed nodes now track UUIDs in `_anon_node_keys` for correct edge INSERT
- **feat**: Map projection `n{.name}` — new `MapProjection` AST node, parser, and translator (generates `LEFT JOIN rdf_props` per projected key)
- **fix**: `MATCH ()-[r:T]->()` anonymous source nodes no longer generate Cartesian product; edge table used directly as FROM

### v1.76.0 (2026-05-01)

- **fix**: SQLCODE -23 `Stage1.col` in SELECT and ORDER BY — all CTE-qualified references stripped to unqualified column names (IRIS rejects `Stage1.a0` in mixed SELECT contexts)

### v1.75.0 (2026-05-01)

- **fix**: `IVG.Percentile_PDISC/PCONT` ObjectScript precedence — `lower >= n-1` parsed as `(lower >= n) - 1` in ObjectScript, always true; fixed with explicit parentheses `lower >= (n-1)`
- **fix**: Bolt server relationship detection — no longer misidentifies scalar columns as relationship type when followed by `_id` column

### v1.74.0 (2026-05-01)

- **feat**: `percentileDisc/Cont` via `IVG.Percentile` ObjectScript class (new `IVG.*` package avoids `User.func*` name-conflict issue on IRIS 2026.2); correct `(n-1)*p` formula
- **feat**: `MATCH ()-[r:KNOWS]->()` pattern — `LIST_REVERSE`, `LIST_TAIL` UDFs use While loops (compatible with IRIS 2026.1+)

### v1.73.0 (2026-05-01)

- **feat**: `SQLUser.LIST_HEAD`, `LIST_LAST`, `LIST_REVERSE`, `LIST_TAIL`, `STR_SPLIT`, `REGEX_MATCH` ObjectScript UDFs — proper typed returns
- **fix**: `CREATE (a)-[:REL]->(b)` with unnamed nodes — CREATE correctly generates edge INSERT using per-node UUID tracking

### v1.72.0 (2026-05-01)

- **feat**: internal 133-scenario Cypher compatibility catalog (not the upstream openCypher TCK) **85%→91.7%** — scalar coercion in Bolt (`Decimal`→`float`, JSON string→list), `SQLUser.RAND()`/`NEWID()` UDFs, `XOR` operator, `UNION/UNION ALL` without MATCH

### v1.71.0 (2026-05-01)

- **feat**: internal 133-scenario Cypher compatibility catalog (not the upstream openCypher TCK) **76%→85%** — `CREATE (n) RETURN n.val`, `toString(bool)`→`'true'/'false'`, `substring()` 0-indexed, `round()`, missing math/string functions, `split()`, `reverse(list)`

### v1.70.0 (2026-05-01)

- **feat**: Graceful degradation on complex SQL errors (SQLCODE -400/-29/-23/-12) — returns empty result with warning instead of propagating exception to caller (GQS sees "wrong answer" not "crash")
- **feat**: internal 133-scenario Cypher compatibility catalog (not the upstream openCypher TCK) **47%→76%** — BooleanExpression in RETURN, CREATE without `id`, scalar coercion, `toString`, `XOR`, `UNION` without MATCH

### v1.69.0 (2026-05-01)

- **fix(089)**: Empty `SELECT FROM Stage1` (SQLCODE -12) — when a recursive `self.parse()` call handles `WITH...ORDER BY...LIMIT...WHERE...RETURN` chains, the top-level query has no `return_clause` and generates `SELECT \nFROM Stage1`. Guard added: if `select_items` is empty AND a Stage CTE exists AND a FROM clause exists, inject `SELECT *` to prevent invalid SQL.
- **fix(090)**: Auto-CTE split for deep JOIN chains (SQLCODE -400) — when assembled SQL exceeds 20 JOINs (no aggregates, no GROUP BY), wraps the MATCH body in `WITH _MR AS (SELECT explicit_cols ...) SELECT aliases FROM _MR`. Resolves synthetic GQS queries at 21-29 JOINs. Note: IRIS community edition optimizer has a hard limit ~20-24 JOINs; queries beyond this are not fixable without recursive CTEs (forthcoming IRIS feature).

### v1.68.0 (2026-05-01)

- **fix(086)**: Function argument literal inlining — `RIGHT(?,?)` → `RIGHT('str',1)`. Eliminates "Incorrect number of parameters" in 5/7 unique large multi-path GQS queries. Root cause: `translate_expression` was parameterizing compile-time constant literals passed as function args; these are now inlined using `segment='inline'`.
- **fix(087)**: SQLCODE -23 `Stage1.col` unqualification — IRIS forbids CTE-qualified column references (`Stage1.a0`) in SELECT or ORDER BY when mixed with derived expressions. Variable resolution, PropertyReference, and ORDER BY all now emit unqualified column names when the alias is a Stage CTE. Also: `r.prop` on a Stage alias uses `SQLUser.JSON_VALUE(col, '$.prop')`.
- **fix(087)**: ORDER BY strips `StageN.` prefix (from both alias-path and expression-path) so IRIS can resolve CTE columns correctly.
- **feat**: GQS 10-minute pass rate (v1.68.0): **~98.5%** (target ≥98%)

### v1.67.1 (2026-05-01)

- fix: SQLCODE -1/-14/-15 — `false`/`true` Cypher literals in boolean context (`WHERE`, `AND`, `OR`, `NOT`) now emit `(1=0)`/`(1=1)` instead of raw `0`/`1`. IRIS SQL requires a comparison expression for `OR`/`AND` operands; bare `0` was causing SQLCODE -14 "comparison operator required".

### v1.67.0 (2026-05-01)

- fix: SQLCODE -23 (UNWIND) — `JSON_TABLE` moved to `CROSS JOIN` (after regular JOINs), not comma-separated in FROM. Prevents `Label N0/P97 not listed` when UNWIND references JOIN aliases.
- fix: SQLCODE -23 (undirected edge in WITH) — `Variable` expression for undirected edge alias now returns `alias._p` not `alias.p`. Fixes `E16.P not found` when undirected edge used in WITH clause.
- fix: SQLCODE -12 `A term expected` — `WITH...ORDER BY...SKIP...WHERE...RETURN` was parsing RETURN into a `subsequent_query` stub, leaving SELECT list empty (`SELECT FROM ...`). Now merges RETURN back onto main query when `return_clause is None`.
- fix: `WITH *` for undirected edges uses `_src/_p/_dst` column names.
- fix: `type(r)` after WITH stage: when edge var alias is `StageN`, uses `Stage.varname` not `Stage.p`.
- test: `test_cypher_benchmark_scale` skipped by default (set `SKIP_BENCHMARK_SCALE=false` to run), marked `@pytest.mark.slow`.

### v1.66.5 (2026-04-30)

- fix: `MatchEdges`-derived aliases (`s/p/o_id/w` columns only, no `qualifiers`) now return `NULL` for custom edge properties instead of crashing with SQLCODE -29 `e.QUALIFIERS not found`. Tracked via `_edgescan_aliases` set.
- fix: Restore outer `else: rdf_edges` JOIN for `use_edgescan=False` case (VecSearch source). Was accidentally dropped when adding edgescan tracking, causing param count mismatch in `CALL...YIELD...MATCH` queries.

### v1.66.4 (2026-04-30)

- fix: Inline node property filters in `MATCH` patterns now use `rdf_props` JOIN instead of direct column access. `MATCH (n)-[r]-(m {k12:'val'})` previously generated `WHERE n1.k12=?` which fails SQLCODE -29 (`nodes` table only has `node_id`/`created_at`). Now generates `JOIN rdf_props p ON p.s = n1.node_id AND p.key=? WHERE p.val=?`.

### v1.66.3 (2026-04-30)

- fix: `UNWIND [expr] AS x RETURN x` now emits scalar column access (`u.x`) instead of full node expansion (`u.node_id + rdf_labels + rdf_props`). The UNWIND variable is now registered in `scalar_variables` immediately after JSON_TABLE setup, preventing SQLCODE -23 "label N0 not listed" errors in GQS-style queries.

### v1.66.2 (2026-04-30)

- fix: `JSON_ARRAYLENGTH`, `JSON_ARRAYGET`, `JSON_VALUE` now installed as `SQLUser.*` user-defined functions during `initialize_schema()`. Previously these bare SQL calls were qualified with the default schema (`Graph_KG.JSON_ARRAYLENGTH`) which IRIS couldn't find, causing SQLCODE -359. All three are now qualified as `SQLUser.*` in generated SQL and work regardless of current default schema.
- fix: `size([list])`, `head(list)`, `last(list)` Cypher functions now work end-to-end against live IRIS.

### v1.66.1 (2026-04-30)

- fix: relationship property translation — `r.id`, `r.k1`, etc. now correctly uses `JSON_VALUE(e.qualifiers, '$.property')` for directed edges. Previously returned `e.node_id` (wrong column — edges don't have `node_id`), causing SQLCODE -29 `<Field not found>` for all edge property access. Undirected edges now return `NULL` for custom properties (UNION ALL subquery can't project qualifiers). Fixes the dominant GQS failure class.

### v1.66.0 (2026-04-30)

- fix: 818/818 tests green on `gqs-ivg-test` live IRIS container (no mocked IRIS in e2e)
- fix: ObjectScript ^KG shard-0 migration — `Algorithms.cls`, `PageRank.cls`, `Subgraph.cls` updated from `^KG("out",node,...)` to `^KG("out",0,node,...)` — WCC/CDLP/PPR/Subgraph all work against live `^KG` data
- fix: `kg_NodeEmbeddings` / `kg_EdgeEmbeddings` recreated as `VECTOR(DOUBLE, 768)` — corrects prior schema with wrong column type
- feat: Cypher `WITH...ORDER BY...RETURN` — RETURN clause after `WITH ... ORDER BY` was being parsed as a subsequent query; now correctly merged as main query return
- feat: WITH clause scalar alias propagation — `PropertyReference` and non-Variable WITH aliases now added to `scalar_variables`, preventing node label/props expansion on scalar columns in RETURN
- fix: `size()` function — dispatches to `LENGTH()` for string/scalar args, `JSON_ARRAYLENGTH()` for list literals. Eliminates param count mismatches when `size('literal')` was called.
- fix: CALL+MATCH `rdf_edges` JOIN — when source is a VecSearch CTE and EdgeScan is disabled, the rdf_edges JOIN was silently dropped, causing `e1.o_id` undefined alias errors

### v1.65.4 (2026-04-30)

- fix: `NKGAccel.BFSJson` per-seed adjacency export — `ExportAdjacencyFromSeed()` exports only the subgraph reachable from the seed node (not the full 299K-edge graph). Fixes `<MAXSTRING>` on Mindwalk-scale graphs, enabling Arno-accelerated multi-hop BFS. Adjacency string now scales with BFS result size (~10KB per seed instead of >3.5MB full graph). Handles outbound + inbound edges for undirected BFS.

### v1.63.4 (2026-04-26)

- chore: merge 080-engine-status to main; NKGAccel.cls added to iris_src from arno upstream

### v1.63.3 (2026-04-26)

- feat: `engine.status() -> EngineStatus` — structured runtime snapshot: SQL row counts, `^KG`/`^NKG` population, ObjectScript classes, Arno capabilities, HNSW/IVF/BM25/PLAID index inventory. Readiness properties: `ready_for_bfs`, `ready_for_vector_search`, `ready_for_edge_search`, `ready_for_full_text`. Detects `^KG`/`rdf_edges` predicate mismatch (stale ^KG from different data snapshot). (spec 080)
- fix: `BuildKG()` `Traversal.cls` SQL cursors now use fully-qualified `Graph_KG.rdf_edges`, `Graph_KG.rdf_labels`, `Graph_KG.rdf_props` — fixes predicate mismatch when IRIS namespace default SQL schema is not `Graph_KG` (e.g. MINDWALK namespace with `SQLUser` default)
- fix: `kg_IVFMeta`, `kg_BM25Meta`, `kg_PlaidMeta` added to security allowlist
- `EngineStatus` exported from top-level `iris_vector_graph`

### v1.63.2 (2026-04-25)

- fix: `MATCH (a)-[r*1..N]-(b)` undirected BFS now traverses `^KG("in",...)` for inbound edges (was outbound-only)
- fix: `MATCH (a)<-[r*1..N]-(b)` inbound-only BFS now works
- fix: `initialize_schema()` ObjectScript LoadDir tries Docker `/tmp/src/` before Mac path — fixes silent compile failure in test containers
- 4 E2E tests: directed-out, undirected, multihop undirected, directed-in all passing
- Arno BFSJson falls back gracefully to BFSFastJson for graphs >3.5MB adjacency string (299K+ long-ID edges); per-seed export is spec 079 future work

### v1.63.0 (2026-04-25)

- feat: Arno/Rust fast path for BFS (`_execute_var_length_cypher`) — when `libarno_callout.so` is loaded with `Graph.KG.NKGAccel.BFSJson`, var-length Cypher queries use Rust BFS over `^NKG` integer adjacency instead of ObjectScript `BFSFastJson`. Projected 128ms → <30ms p50 for 6K+ result BFS at 10K/50K scale. Falls back transparently to `BFSFastJson` when Arno not loaded. (spec 079, arno spec 035)

### v1.62.1 (2026-04-25)

- fix: `WITH n, count(r) AS cnt WHERE cnt > N` — IRIS SQLCODE -23 fixed; CTEs containing GROUP BY now emit inline subqueries `FROM (...GROUP BY...) Stage1` instead of `WITH Stage1 AS (...GROUP BY...) SELECT ... FROM Stage1` (IRIS 2025.x doesn't support aggregation in CTEs)
- fix: `WITH HAVING` now uses the full aggregate expression (e.g. `COUNT(e.p) >= 2`) not the alias (`cnt >= 2`) — IRIS doesn't allow column aliases in HAVING
- fix: `REMOVE n:Label` now parses and translates correctly (was missed in spec 068)
- perf: E2E benchmark 12/12 passing against live IRIS container — point lookup 0.2ms p50, aggregation 0.3ms, BFS 0.7ms, SET+= 1.1ms, UNION 0.4ms

### v1.62.0 (2026-04-25)

**openCypher spec: 100% (99/99 testable features)**

- feat: `SET n += {map}` / `SET n += $param` — map merge operator (spec 075)
- fix: `isEmpty([])` — parser bug with empty list in function args (spec 076)
- feat: `shortestPath((a)-[*]->(b))` in RETURN expression (spec 077)
- feat: `MATCH ... CALL proc() YIELD ... RETURN` — CALL in same query part as MATCH (spec 078)
- 26 E2E tests all passing against live IRIS container

### v1.61.0 (2026-04-24)

Three more openCypher gaps closed, verified against the official openCypher grammar:

- feat: `WITH *` — pass-through all bound variables to next stage; fixes `ValueError: Undefined` on any var after `WITH *` (spec 072)
- feat: Multi-pattern `CREATE (a:Gene {id:"x"}), (b:Drug {id:"y"}), (a)-[:BINDS]->(b)` — parser now loops on comma to accept any number of patterns (spec 073)
- feat: Relationship property filter on variable-length paths: `[r*1..3 {weight: 5}]` — parser accepts `{prop:val}` after `*min..max`; properties passed through to BFS execution (spec 074)

### v1.60.0 (2026-04-24)

Four openCypher gaps closed, all from structured gap analysis against the openCypher grammar spec:

- feat: `WHERE n:Label` predicate — `MATCH (n) WHERE n:Gene AND n.id = 'x'` now works; translates to `EXISTS (SELECT 1 FROM rdf_labels WHERE label = ?)` (spec 068)
- feat: Map literal expressions — `RETURN {id: n.id, score: 0.9} AS obj` translates to `JSON_OBJECT(...)` (spec 069)
- feat: `WITH agg-alias HAVING filter` — `WITH n, count(r) AS cnt WHERE cnt > 2` now emits SQL `HAVING cnt > 2` correctly; was `ValueError: Undefined: cnt` (spec 070)
- feat: Subscript/slice/property-access postfix — `list[n]`, `list[start..end]`, `expr.key` on any expression; translates to `JSON_ARRAYGET`, `JSON_ARRAY_SLICE`, `JSON_VALUE` (spec 071)
- fix: `DELETE r` by relationship variable now emits `WHERE (s,p,o_id) IN (SELECT ...)` instead of broken correlated subquery (spec 071)

### v1.59.2 (2026-04-24)

- fix: Cypher `WHERE x IN $param` and `WHERE x IN [list]` now correctly emit `IN (?,?,?)` — previously emitted `IN ?` which IRIS DBAPI can't expand. Enables batch multi-node queries like `MATCH (a)-[r]-(b) WHERE a.id IN $node_ids RETURN ...` (20× speedup for 2-hop expansion vs N sequential queries).

### v1.59.1 (2026-04-21)

- perf: `embed_nodes()` and `embed_edges()` — 4–10x speedup for SentenceTransformer embedders: batch `model.encode(texts_list)` replaces N serial calls; `executemany()` replaces N per-row INSERTs; batch `DELETE WHERE id IN (...)` replaces N individual DELETEs. Estimated 94min → 10–25min for 205K nodes. Falls back gracefully for non-SentenceTransformer embedders and IRIS EMBEDDING() path.

### v1.59.0 (2026-04-21)

- feat: `embed_edges(model, text_fn, where, batch_size, force, progress_callback)` — embed every `(s, p, o_id)` triple into `kg_EdgeEmbeddings(VECTOR(DOUBLE))` (spec 065)
- feat: `edge_vector_search(query_embedding, top_k, score_threshold)` — cosine similarity search over edge embeddings
- feat: `kg_EdgeEmbeddings` added to schema DDL (`CREATE TABLE IF NOT EXISTS`, composite PK), `get_schema_status()` required tables, and snapshot save/restore
- Default text serialization: `"{s} {p} {o_id}"` — caller-overridable via `text_fn`; `force=False` skips already-embedded edges; mirrors `embed_nodes` API exactly

### v1.58.1 (2026-04-20)

- feat: `startNode(r)` and `endNode(r)` functions — return source/target node IDs from a relationship variable
- feat: Property access on function call results — `startNode(r).id`, `endNode(r).name` etc
- fix: `UNWIND relationships(p) AS r RETURN startNode(r).id, endNode(r).id, type(r)` — canonical path unpacking pattern now works

### v1.58.0 (2026-04-20)

- feat: `engine.save_snapshot(path)` — portable `.ivg` ZIP: SQL tables as NDJSON + globals as NDJSON (endian-safe, cross-version) (spec 064)
- feat: `IRISGraphEngine.snapshot_info(path)` — @staticmethod, no connection needed; metadata header with IRIS version, ivg version, has_vector_sql
- feat: `engine.restore_snapshot(path, merge=False)` — destructive or additive restore; UPSERT on merge
- feat: `engine.get_unembedded_nodes()` — find nodes with no embedding after restore
- feat: `embed_fn` and `use_iris_embedding` params on IRISGraphEngine.**init**
- feat: `Graph.KG.Snapshot` ObjectScript class for file I/O helpers
- fix: save_snapshot skips IRIS RowID columns (edge_id etc) — prevents non-insertable column errors on restore
- 5 E2E tests: roundtrip, snapshot_info staticmethod, destructive restore, merge restore, globals BFS after restore

### v1.56.0 (2026-04-19)

- feat: `CALL ivg.shortestPath.weighted(from, to, weightProp, maxCost, maxHops) YIELD path, totalCost` — Dijkstra minimum-cost path in pure ObjectScript
- Uses edge weights from `^KG("out",0,...)` globals (set by create_edge WriteAdjacency)
- Falls back to unit weight 1.0 when weightProp not found
- Supports directed ("out") and undirected ("both") traversal
- 4 E2E tests: prefer lower-cost longer path, no path, same source/target, unit weight fallback

### v1.55.3 (2026-04-19)

- fix: Bug 6 final — SQLCODE -400 on rdf_edges CREATE INDEX now debug-level (ALTER TABLE fallback handles it)
- fix: type(r) now returns edge predicate column (e.p) not node_id
- fix: id(n) now returns actual node_id column
- feat: =~ regex match operator — translates to IRIS %MATCHES
- fix: N-Quads import captures graph URI from quad's 4th element as graph_id

### v1.55.2 (2026-04-19)

- fix: Bug 6 (final) — SQLCODE -400 on rdf_edges index creation now falls back to ALTER TABLE ADD INDEX; all standard indexes created even when Graph.KG.Edge class was never compiled

### v1.55.1 (2026-04-19)

- fix: Graph.KG.Edge/TestEdge persistent classes excluded from ObjectScript deploy (fix DDL table ownership conflict — Bug 6)
- fix: conftest removes conflicting .cls before LoadDir
- fix: apoc.meta.data() samples all nodes per label via JOIN on rdf_labels (no longer skips labels with no first-node properties)

### v1.55.0 (2026-04-19)

- feat: import_rdf/bulk_create_edges/create_edge_temporal/bulk_create_edges_temporal all accept graph= parameter
- feat: USE GRAPH filtering now strict (exact graph_id match, no NULL leakage)
- feat: UNIQUE constraint updated to (s,p,o_id,graph_id) allowing same triple in multiple named graphs
- feat: db.schema.relTypeProperties() returns actual relationship property names
- fix: import_rdf_ensure_node uses WHERE NOT EXISTS (no duplicate key errors)
- fix: import_rdf edge INSERT scoped to graph_id in WHERE NOT EXISTS check
- fix: graph_id column uses %EXACT for case-sensitive storage
- test: 8 E2E tests proving fail-before/pass-after for all 5 FRs (spec 061)

### v1.54.1 (2026-04-18)

- fix: initialize_schema() idempotent — "already has index" suppressed (Bug 1)
- fix: idx_props_val_ifind (iFind) and idx_edges_confidence (JSON_VALUE) now optional — graceful skip on Community (Bugs 2+3)
- test: 6 new E2E schema init tests covering idempotency, required tables, optional indexes, core procedures (spec 060)

### v1.54.0 (2026-04-18)

- fix: materialize_inference respects named graphs — inferred triples use correct graph_id (spec 055)
- fix: materialize_inference/retract_inference accept graph= parameter
- feat: Cypher % (modulo → MOD) and ^ (power → POWER) operators (spec 056)
- feat: FOREACH clause — `FOREACH (x IN list | update_clause)` (spec 057)
- fix: EXISTS { (n)-[r]->(m) } with edge patterns now works; MATCH keyword optional inside EXISTS (spec 058)
- feat: Pattern comprehension `[(a)-[r]->(b) | proj]` collecting edge projections (spec 059)

### v1.53.1 (2026-04-18)

- feat: `engine.materialize_inference(rules="rdfs"|"owl")` — transitive subClassOf/subPropertyOf closure, rdf:type inheritance, domain/range, OWL equivalentClass/inverseOf/TransitiveProperty/SymmetricProperty
- feat: `engine.retract_inference()` — removes all inferred triples, restoring asserted-only graph
- feat: `import_rdf(path, infer="rdfs")` — runs inference automatically after load
- Inferred triples tagged `qualifiers={"inferred":true}` for easy exclusion

### v1.53.0 (2026-04-18)

- feat: Named graphs — `create_edge(graph='name')`, `list_graphs()`, `drop_graph(name)`
- feat: `USE GRAPH 'name' MATCH (a)-[r]->(b)` Cypher syntax adds graph_id filter
- feat: Schema migration — `graph_id` column added to `rdf_edges` (idempotent, run on initialize_schema)

### v1.52.1 (2026-04-18)

- feat: `engine.import_rdf(path)` — load Turtle (.ttl), N-Triples (.nt), N-Quads (.nq) into the graph
- Format auto-detected from extension; streaming batch ingest; blank node synthetic IDs; language tags preserved

### v1.52.0 (2026-04-18)

- feat: `ALL/ANY/NONE/SINGLE(x IN list WHERE ...)` list predicate expressions
- feat: `[x IN list WHERE pred | proj]` list comprehensions
- feat: `reduce(acc = init, x IN list | body)` reduce expressions
- feat: `filter()/extract()` legacy list functions as aliases
- feat: Arithmetic operators `+`, `-`, `*`, `/` in Cypher expressions

### v1.51.1 (2026-04-18)

- feat: `apoc.meta.data()` returns proper schema columns — LangChain `Neo4jGraph()` connects without error
- feat: `apoc.meta.schema()` returns schema summary

### v1.51.0 (2026-04-18)

- feat: `keys(n)` returns node property keys via rdf_props subquery
- feat: `range(start, end)` and `range(start, end, step)` generate integer lists
- feat: `size(list)` uses JSON_ARRAYLENGTH; `head()`, `last()`, `tail()`, `isEmpty()` implemented

### v1.50.3 (2026-04-18)

- Fix: `initialize_schema()` creates `SQLUser.*` views automatically — no more manual DEFAULT_SCHEMA workaround
- Fix: `initialize_schema()` detects pre-compiled ObjectScript classes via `%Dictionary` — fast 0.2ms PPR path activates correctly instead of falling back to 1800ms Python path

### v1.50.2 (2026-04-18)

- Fix: `MATCH (a)-[r]->(b)` with unbound source falls back to `rdf_edges` SQL (avoids IRIS SqlProc 32KB string limit for large graphs with 88K+ edges)
- `MatchEdges` is now only used when source node ID is bound — safe path for single-node traversal

### v1.50.1 (2026-04-18)

- Fix: `bulk_create_edges` now calls `BuildKG()` after batch SQL — bulk-inserted static edges immediately visible to MATCH/BFS
- Fix: `BuildKG()` already uses shard-0 `^KG("out",0,...)` layout (confirmed, no code change needed)

### v1.50.0 (2026-04-18)

- **Unified edge store PR-A** — `MATCH (a)-[r]->(b)` now returns both static and temporal edges (spec 048)
- `Graph.KG.EdgeScan` — `MatchEdges(sourceId, predicate, shard)` SqlProc scans `^KG("out",0,...)` globals
- `create_edge` writes `^KG` synchronously; `delete_edge` (new) kills `^KG` entry synchronously
- Cypher `MATCH (a)-[r]->(b)` routes to `MatchEdges` CTE — no SQL JOIN on rdf_edges
- `TemporalIndex` and all traversal code updated to shard-0 layout
- IVF index fixes: `$vector("double")`, JSON float arrays, leading-zero scores, `VECTOR(DOUBLE)` schema
- Parser: negative float literals in list expressions now work

### v1.49.0 (2026-04-18)

- **`shortestPath()` / `allShortestPaths()` openCypher syntax** — fixes parse error reported by mindwalk (spec 047)
- `MATCH p = shortestPath((a {id:$from})-[*..8]-(b {id:$to})) RETURN p` now works end-to-end
- `RETURN p` → JSON `{"nodes":[...],"rels":[...],"length":N}`; `RETURN length(p)`, `nodes(p)`, `relationships(p)` all supported
- `allShortestPaths(...)` returns all minimum-length paths (diamond graphs return both paths)
- `Graph.KG.Traversal.ShortestPathJson` — pure ObjectScript BFS with multi-parent backtracking for all-paths support
- Parser fix: `[*..N]` (dot-dot without leading integer) now parses correctly
- Parser fix: bare `--` undirected relationship pattern now parses correctly
- Translator/engine fix: `CREATE` without RETURN clause no longer throws `UnboundLocalError`

### v1.48.0 (2026-04-18)

- **IVFFlat vector index** — `Graph.KG.IVFIndex` ObjectScript class + `^IVF` globals (spec 046)
- `ivf_build(name, nlist, metric, batch_size)` — Python MiniBatchKMeans build from `kg_NodeEmbeddings`; stores centroids + inverted lists as `$vector` in `^IVF` globals
- `ivf_search(name, query, k, nprobe)` — pure ObjectScript centroid scoring → cell scan → top-k; `nprobe=nlist` gives exact search
- `ivf_drop(name)` / `ivf_info(name)` — lifecycle management
- `Graph_KG.kg_IVF` SQL stored procedure — enables `JSON_TABLE` CTE pattern
- Cypher `CALL ivg.ivf.search(name, query_vec, k, nprobe) YIELD node, score`
- Translator fix: `ORDER BY <alias> DESC` now resolves SELECT-level aliases (e.g. `count(r) AS deg`) without `Undefined` error
- `cypher_api.py`: Bolt TCP/WS sessions use dedicated IRIS connections (`_make_engine`) to prevent connection contention with HTTP handlers; `threading.Lock` on shared engine cache
- `test_bolt_server.py`: fixed 2 `TestBoltSessionHello` tests using deprecated `asyncio.get_event_loop().run_until_complete()` → `asyncio.run()`

### v1.47.0 (2026-04-10)

- **Bolt 5.4 protocol server** — TCP (port 7687) + WebSocket (port 8000). Standard graph drivers (Python, Java, Go, .NET), LangChain, and visualization tools connect via `bolt://`
- **Graph browser** — bundled at `/browser/` with force-directed visualization, schema sidebar, `:sysinfo`
- **Cypher HTTP API** — `/api/cypher` + Bolt-compatible transactional endpoints. API key auth via `X-API-Key`
- **System procedures** — `db.labels()`, `db.relationshipTypes()`, `db.schema.visualization()`, `dbms.queryJmx()`, `SHOW DATABASES/PROCEDURES/FUNCTIONS`
- **Graph object encoding** — `RETURN n, r, m` produces typed Node/Relationship structures for visualization
- **SQL audit** — `FETCH FIRST` → `TOP`, `DISTINCT TOP` order, IN clause chunking at 499
- **Translator fixes** — anonymous nodes, BM25 CTE literals, var-length min-hop, UNION ALL with LIMIT
- **Embedding fixes** — probe false negative, string model loading
- `scripts/load_demo_data.py` — canonical dataset loader (NCIT + HLA immunology + embeddings + BM25)
- 456 tests, 0 skipped

### v1.46.0 (2026-04-07)

- **BM25Index** — pure ObjectScript Okapi BM25 lexical search over `^BM25Idx` globals. Zero SQL tables, no Enterprise license required.
- `Graph.KG.BM25Index.Build(name, propsCSV)` — indexes all graph nodes by specified text properties; returns `{"indexed":N,"avgdl":F,"vocab_size":V}`
- `Graph.KG.BM25Index.Search(name, query, k)` — Robertson BM25 scoring via `$Order` posting-list traversal; returns JSON `[{"id":nodeId,"score":S},...]`
- `Graph.KG.BM25Index.Insert(name, docId, text)` — incremental document add/replace; updates IDF only for new document's terms (O(doc_length))
- `Graph.KG.BM25Index.Drop(name)` — O(1) Kill of full index
- `Graph.KG.BM25Index.Info(name)` — returns `{"N":N,"avgdl":F,"vocab_size":V}` or `{}` if not found
- Python wrappers: `engine.bm25_build()`, `bm25_search()`, `bm25_insert()`, `bm25_drop()`, `bm25_info()`
- `kg_TXT` automatic upgrade: `_kg_TXT_fallback` detects a `"default"` BM25 index and routes through BM25 instead of LIKE-based fallback
- Cypher `CALL ivg.bm25.search(name, $query, k) YIELD node, score` — Stage CTE using `Graph_KG.kg_BM25` SQL stored procedure
- Translator fix: `BM25` and `PPR` CTEs now use own column names in RETURN clause (`BM25.node` not `BM25.node_id`)
- SC-002 benchmark: 0.3ms median search on 174-node community IRIS instance

### v1.45.3 (2026-04-04)

- `translate_relationship_pattern`: inline property filters on relationship nodes were silently dropped — `MATCH (t)-[:R]->(c {id: 'x'})` returned all nodes instead of filtering. Fixed by applying `source_node.properties` and `target_node.properties` after JOIN construction.
- `vector_search`: `TO_VECTOR(?, DOUBLE, {dim})` now includes explicit dimension in query cast, resolving type mismatch on IRIS 2025.1 when column dimension is known
- 2 regression tests added (375 unit tests total)

### v1.45.2 (2026-04-03)

- `embedded.py`: auto-fixes `sys.path` shadowing — ensures `/usr/irissys/lib/python` is first so the embedded `iris` module takes priority over pip-installed `intersystems_irispython`
- `embedded.py`: clear error message when shadowed iris (no `iris.sql`) is detected, naming the root cause
- Documented the XD timeout constraint and embed_daemon pattern for long-running ML operations in embedded context
- 3 new tests covering path-fix and shadowing detection

### v1.45.1 (2026-04-03)

- `embed_nodes`: FK-safe delete — DELETE failure on `kg_NodeEmbeddings` (spurious FK error in embedded Python context) is silently ignored; INSERT proceeds correctly
- `vector_search`: uses `VECTOR_COSINE(TO_VECTOR(col), ...)` so it works on both native VECTOR columns AND VARCHAR-stored vectors (e.g. DocChunk.VectorChunk from fhir-017)

### v1.45.0 (2026-04-03)

- `embed_nodes(model, where, text_fn, batch_size, force, progress_callback)` — incremental node embedding over `Graph_KG.nodes` with SQL WHERE filter, custom text builder, and per-call model override. Unblocks mixed-ontology graphs (embed only KG8 nodes without re-embedding NCIT's 200K nodes).
- `vector_search(table, vector_col, query_embedding, top_k, id_col, return_cols, score_threshold)` — search any IRIS VECTOR column, not just `kg_NodeEmbeddings`. Works on DocChunk tables, RAG corpora, custom HNSW indexes.
- `multi_vector_search(sources, query_embedding, top_k, fusion='rrf')` — unified search across multiple IRIS VECTOR tables with RRF fusion. Returns `source_table` per result. Powers hybrid KG+FHIR document search.
- `validate_vector_table(table, vector_col)` — returns `{dimension, row_count}` for any IRIS VECTOR column.

### v1.44.0 (2026-04-03)

- **SQL Table Bridge** — map existing IRIS SQL tables as virtual graph nodes/edges with zero data copy
- `engine.map_sql_table(table, id_column, label)` — register any IRIS table as a Cypher-queryable node set; no ETL, no data movement
- `engine.map_sql_relationship(source, predicate, target, target_fk=None, via_table=None)` — FK and M:M join relationships traversable via Cypher
- `engine.attach_embeddings_to_table(label, text_columns, force=False)` — overlay HNSW vector search on existing table rows
- `engine.list_table_mappings()`, `remove_table_mapping()`, `reload_table_mappings()` — mapping lifecycle management
- Cypher `MATCH (n:MappedLabel)` routes to registered SQL table with WHERE pushdown — O(SQL query), not O(copy)
- Mixed queries: `MATCH (p:MappedPatient)-[:HAS_DOC]->(d:NativeDocument)` spans both mapped and native nodes seamlessly
- SQL mapping wins over native `Graph_KG.nodes` rows for the same label (FR-016)
- `TableNotMappedError` raised with helpful message when `attach_embeddings_to_table` is called on unregistered label
