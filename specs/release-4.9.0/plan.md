# Queue for the release after 4.8.0

Work to start as soon as 4.8.0 is published. The version number is not decided: item 1 adds a keyword argument, so
it may make the next release 4.9.0 rather than 4.8.1.

Order (Tom, 2026-12-06): items 7 and 8 first, both silent wrong answers, then item 1, then the rest. The 4.9.0 scope
is items 1 to 11 and the parallel test tooling (branch `speed-490`). Tom added item 11 on 2026-12-06. Anything found after 2026-12-06 waits for the
release after 4.9.0 unless Tom adds it. If 4.9.0 slips, items 7 and 8 can ship alone as 4.8.1.

## 1. SHACL class hierarchy per graph (first)

Tom, 2026-12-03: 4.8.0 reads the `rdfs:subClassOf` hierarchy from every graph; "queue work for per-graph immediately
after release".

- **Now (4.8.0):** `validate_shacl(node_ids=...)` and the ledger's shape gate read the `rdfs:subClassOf` edges of every
  graph (`read_class_hierarchy` in `iris_vector_graph/_engine/_rdf_utils.py`). An edge in graph A changes how graph
  B is checked, and the 10,000-edge limit counts all graphs together (`docs/KNOWN_ISSUES.md`, "The SHACL class
  hierarchy is read from every graph").
- **Wanted:** the caller names the graphs the hierarchy comes from: a `hierarchy_graphs=[...]` argument on
  `validate_shacl` and on shape registration (so the gate records it with the shape set). Default stays every graph,
  so no existing check changes. The limit counts only the named graphs.
- **Tests first:** an ontology in its own graph applies to a named data graph; an edge in an unnamed graph no longer
  changes the check (both directions: a node that becomes a target, `sh:class` accepting a subclass); the default
  answers as 4.8.0 does; the limit counts only the named graphs; the shape set's digest changes when the hierarchy
  graphs change; a direction-symmetric case per existing path (`validate_shacl` whole graph, with `node_ids`, gate).
- **Docs:** USER_GUIDE "Subclasses", SEMANTIC_LAYER, KNOWN_ISSUES entry removed or narrowed, CHANGELOG.

## 2. ObjectScript line coverage (§2b), in the background

Tom, 2026-12-03: run it after the 4.8.0 release, in the background on the Studio, and fix forward. It has not run
for 4.7.2 or 4.8.0; most of 4.8.0's ObjectScript is `Graph.KG.Ledger` and the chain and seal classes.

- Set `bbsiz` on the test container (needs a restart: only when no other run uses it), run the e2e suite under the
  line monitor at low priority, report per class against the committed baseline, and ratchet it if the run beats it.
- Never blocks a merge or a release.

## 3. Graph store adapter gaps not taken into 4.8.0

Found by a LlamaIndex property graph store built on IVG (2026-12-03). Tom took the small ones into 4.8.0 (property
lookups scoped by graph, schema property types, `close()`, the `id` property on implicit edge endpoints). Left:

- **Edge property update.** `create_edge` leaves an existing edge as it is and `bulk_create_edges` refuses
  `qualifiers` and `weight`. Wanted: an update or merge mode on `create_edge` and qualifiers in the bulk path, in one
  transaction. Size M.
- **Vector search with a property filter.** `graph=` and `label_filter` exist; a property predicate or an allow-list
  of node ids inside the KNN SQL does not, so callers widen k. Size M.
- **Strings that look like JSON or booleans read back decoded** (`docs/KNOWN_ISSUES.md`). Needs a type marker stored
  with each value. Size L.

## 4. Embedding width per graph

Tom, 2026-12-04. 4.8.0 lets `embedding_dimension=None` keep the namespace's existing width, so an engine that writes
only to named graphs is no longer refused because the empty default vector tables have another width. The full fix:
the width belongs to each graph, and `initialize_schema()` checks a width only against the tables that graph writes
to. Tests: default graph at one width and two named graphs at two others in one namespace, each with a known
nearest-neighbour answer; a mismatched write refused per graph; an upgrade case from a 4.8.0 namespace. Size M.

## 5. iFind on property values opt-in

4.8.0 (fix-480-thr). Every endpoint `bulk_ingest_edges` creates gets its `id` row in `rdf_props`, and setup builds
the iFind index on `rdf_props.val` (`idx_props_val_ifind`) in every namespace, so the index files each of those rows.
No IVG query reads it (it is in `GraphSchema.OPTIONAL_INDEXES`); only a caller's own
`%FIND search_index(idx_props_val_ifind, ...)` does. Dropping it does not last: `ensure_indexes` sends its
`CREATE INDEX` on every `initialize_schema()`, which builds it again over every row. 4.8.0 lowered the
`BulkIngestEdgesSQL` floor from 10,000 to 5,000 edges/s for it.

Cost, measured on `ivg-iris-enterprise`, 10,000 edges with 10,100 new endpoints a load, in a new namespace:

| 500 edges a call                     | first load (e/s) | second load (e/s) |
| ------------------------------------ | ---------------- | ----------------- |
| no `id` row (4.7.2)                  | 12,100–12,500    | 16,400–16,800     |
| `id` row, without the iFind index    | 10,300           | 13,500            |
| `id` row, with the iFind index (4.8) | 6,200–7,700      | 8,100–8,400       |

By edges a call, after a first load: with the index 9,171 (250), 8,255 (500), 8,026 (1,000), 8,675 (2,000), 9,198
(5,000), 9,246 (10,000); without it 13,983, 14,163, 12,584, 14,195, 15,439, 16,119. Per row, a plain `INSERT` into
`rdf_props` costs 45–65 µs with the index and about 18 without it (10,000 rows, 500 a transaction); the index is
about 60 of the 75 µs the `id` row adds per edge on a first load. Other writes of a property row (`create_node`,
`bulk_create_nodes`, Cypher `SET`) pay the same per row.

Proposal: new namespaces skip `idx_props_val_ifind` unless asked for (a setup option, say
`initialize_schema(property_text_index=True)`); `ensure_indexes` stops re-creating it in a namespace that does not
have it; a namespace that has it keeps it, and `status()` says which. Then restore the 10,000 e/s floor in
`tests/e2e/test_stress_ingest.py` and `tests/e2e/test_480_bulk_ingest_endpoint_id_cost_e2e.py` for a namespace
without it. Tests: a new namespace has no index and loads above the old floor; the option builds it and a `%FIND`
query finds a stored value; an upgraded namespace keeps its index; setup run twice after a `DROP INDEX` leaves it
dropped. Size S–M.

## 6. BM25 tokenizer calls a method that does not exist

`Graph.KG.BM25Index.Tokenize` (`iris_src/src/Graph/KG/BM25Index.cls:63`) calls `##class(%iFind.Utils).Analyze(...)`,
which exists on neither IRIS 2026.1 (build 627) nor 2026.3 (build 200). Every call of `Build`, `Search`, `Insert` and
`Delete` throws `<METHOD DOES NOT EXIST>` inside its Try/Catch, which costs about 8 µs, and falls back to the
character loop. The loop is the tokenizer that has always run, so answers are unaffected, and the "better
punctuation handling" comment describes a path that never runs. Fix: drop the call, or check once whether the method
exists and cache the result. If an Analyze-like tokenizer matters, find the method's real name in `%iFind` first,
and keep the current loop's tokens as the reference: a change of tokens changes BM25 scores on rebuilt indexes.
Tests: a unit test that the tokenizer makes no failing call (count exceptions, or time 10,000 calls against a ceiling),
and an e2e test that a known query gets its known top document before and after. Size S. Found 2026-12-01 in the
functional-index spike.

## 7. A ledger delete of one parallel edge drops the other (first)

Reported in public PR #14 (claim 1), still present in 4.8.0 (checked 2026-12-06). In multigraph mode, deleting one of two parallel edges through the ledger loses the survivor:
the row `DELETE`'s functional index moves the adjacency entry to the surviving edge, then
`iris_src/src/Graph/KG/LedgerApply.cls` (lines 1068-1069) deletes the whole triple from `^KG` anyway. The survivor
drops out of traversal and out of `^NKG`, with no error. 4.8.0's parallel-statement tests run outside multigraph mode
and never read `^KG`. PR #14's patch does not apply to 4.8.0 and has to be ported. Tests: an e2e test in multigraph mode
that commits two parallel edges, deletes one by statement id through the ledger, and reads the survivor back from a
traversal, `^KG` and `^NKG`. Confirm on IRIS before the fix. Size M.

## 8. List slices give wrong answers (first)

PR #14 claim 5, still present in 4.8.0. Two defects in the translator:

- In `RETURN $l[$s..$e]` the SQL markers come in the order s, e, list, s, e, but the values are bound as list, s, e,
  s, e.
- After `WITH`, a negative bound from a parameter or a row is not counted from the end: `l[-3..5]` returns
  `[0,1,2,3,4]` instead of `[3,4]`, and `items[0..-1]` returns `[]`.

PR #14's slice tests check the SQL text; ours must check the answers, with Neo4j's answer as the reference. Tests: a unit
case per bound kind (literal, parameter, row value; positive, negative, missing) and an e2e test that runs each one.
Size M.

## 9. BM25 changes stored node ids

PR #14 claim 7. `part:.5` comes back as `part:0.5`: the JSON repair regex rewrites a bare decimal inside an id. Both
copies do it (`iris_vector_graph/_engine/vector.py:1924` and `_fix_iris_json`, which `betweenness_neighbourhood` also uses).
PR #14's patch applies to 4.8.0; review it as a fix to port, not a merge. Tests: an id with
`.5`, `-.5` and `1.` round-trips unchanged through BM25 search and betweenness. Size S.

## 10. An empty temporal window raises

PR #14 claim 6. `iris_vector_graph/stores/iris_sql_store.py:2991` raises `ValueError` on `float("None")`, and
`iris_vector_graph/_engine/temporal.py:993` returns `None` although its docstring says it never does. Two 4.8.0 unit
tests assert the `None`: change them to the documented answer. PR #14's patch applies to 4.8.0. Tests: an aggregate over
a window with no edges returns the documented empty answer through the engine and the SQL store. Size S.

## 11. A delete of one of two rows for a triple drops the other from `^KG` (Tom added, 2026-12-06)

Found while fixing item 7 (probe branch `probe-490-dup-triple`, 8 strict-xfail cases in
`tests/e2e/test_490_probe_dup_triple_e2e.py`). Outside multigraph mode the unique key (s, p, o_id, graph_id, ekey)
lets two rows for one triple in by two routes: `BulkLoader.load_edges(..., skip_existing=False)`, whose `INSERT`
uses `%NOCHECK`, and an SQL insert with `ekey = 1`. Deleting one of them through the ledger, Cypher `DELETE r` or SQL
`DELETE` then removes the triple from `^KG` and `^NKG` while the other row still holds it: the `^KG` traversals lose
the edge and Cypher still finds it. With the adjacency index declared, the cause is the index's delete callback, which
outside multigraph mode removes the whole triple; without it, the ledger delete does the same. `engine.delete_edge`
removes both rows and is right.

Fix both sides: the bulk loader and an `ekey` other than 0 outside multigraph mode no longer make a second row for a
triple, and the delete callback (and the ledger's unindexed path) keeps the triple while another row holds it. An
existing namespace may already hold such pairs: say how `verify()` or `status()` reports them and what repairs them.
Tests: the probe's cases turn from strict xfail to passing, for the default and a named graph, index declared and not;
each write route refuses or folds the second row. Size M.
