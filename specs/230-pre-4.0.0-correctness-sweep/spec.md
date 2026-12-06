# Feature Specification: Pre-4.0.0 Correctness Sweep

**Feature Branch**: `227-per-graph-embeddings` (ships in the same tag as spec
227)\
**Created**: 2026-09-21\
**Status**: Draft\
**Target release**: 4.0.0 (breaking; three of these changes alter storage
layout)\
**Relates to**: Spec 214 (named graphs for nodes), Spec 223 (graph-scoped
temporal storage), Spec 226 (embedding identity contract), Spec 227 (per-graph
embeddings), ADR-0005, ADR-0006

---

## Overview

Spec 227 made embeddings graph-scoped and finished 98 of 98 tasks. Reviewing
`docs/KNOWN_ISSUES.md` for the 4.0.0 release gate found 25 open headed entries
and four residuals recorded underneath headings that were struck through as
fixed. Most of them are documented limitations that can ship. Sixteen cannot.

The release bar this spec enforces: **an open issue clears before 4.0.0 when a
documented API silently returns wrong results, silently leaks across graphs, or
does not work at all.** Cosmetic entries, test-infrastructure debt, deliberately
deferred openCypher divergences, and IRIS or driver defects ship documented in
`KNOWN_ISSUES.md` — they are not this spec's business.

A major release is the only point where a wrong-results defect can be fixed
without a deprecation cycle. That is the whole argument for doing this work now
rather than in 4.1.

Three of the sixteen are breaking schema changes, which is why they are
specified here rather than swept into a `fix:` commit:

| Change                                               | Why it breaks                                                                |
| ---------------------------------------------------- | ---------------------------------------------------------------------------- |
| `Graph_KG.docs` gains `graph_id`; `id` means node ID | Re-keys a table and changes what a column means                              |
| `kg_EdgeEmbeddings` routed per `(graph_id, model)`    | Replaces one table with routed tables, as spec 227 did for node embeddings    |
| `^KG("prop")`, `^KG("label")`, `^KG("deg2p")`         | Gain a graph subscript, matching what spec 214 did for `out` / `in` / `deg`   |

**This is not a tenant-isolation feature.** As in spec 227, a client-supplied
graph ID is collision avoidance. Closing a leak means a caller no longer reads
another graph's rows *by accident*; it does not authenticate anyone. See
Non-goals.

---

## Clarifications

### Session 2026-09-21

Nineteen decisions were settled in interview before this spec was written. The
ones that shape its scope:

- Q: Does 4.0.0 wait for specs 228 and 229? → A: No. 4.0.0 is spec 227 plus this
  sweep. Spec 228 (ObjectScript) and 229 (TCK write verification) follow in
  later releases; 229 finds defects rather than fixing them, so gating on it is
  open-ended.
- Q: What is the bar for an open `KNOWN_ISSUES.md` entry? → A: Clear anything
  where a documented API is silently wrong or leaks across graphs. Document the
  rest. Environmental entries (IRIS build defects, driver segfaults, container
  facts) stay permanently.
- Q: What does `0` mean to `Graph.KG.EdgeScan.MatchEdges`? → A: The default
  graph, and only that. The merged all-graphs view moves to a distinct method,
  not a sentinel value — a cross-graph read is a different operation, and a
  distinct method is greppable.
- Q: Which key space does `kg_RRF_FUSE` fuse on? → A: `(graph_id, node_id)`. A
  document in this system is already a node, and this is the only option where
  the fix that stops the leak and the fix that makes RRF actually fuse are one
  change.
- Q: Is `kg_EdgeEmbeddings` scoped or routed? → A: Routed, full parity with node
  embeddings through the existing `routing.py`. The reason node embeddings
  needed routing was `SQLCODE -104`, not that they were nodes.
- Q: What happens to `Graph_KG.docs` rows whose `id` is not a node ID? → A: The
  spec 227 Story 5 treatment — placed or quarantined, none deleted, none placed
  by guess.
- Q: Are `^KG("prop")`, `^KG("label")`, `^KG("deg2p")` migrated or rebuilt? → A:
  Dropped at the new layout's introduction and rebuilt from the graph-scoped SQL
  rows. They are derived caches, so nothing is lost and no entry's graph is ever
  guessed.
- Q: How much live-container coverage? → A: Live E2E for every change touching
  storage layout, a graph predicate, or an erase path. Unit-only for pure Python
  dispatch, where there is no server behaviour to observe.
- Q: Does the missing GraphQL Subscription root get implemented? → A: No. It is
  loudly absent, not silently wrong. The contract gets corrected to say so.
- Q: Is `graphStats` renamed to match the contract? → A: No — renaming a
  published field breaks every existing client. The contract is corrected to the
  shipped spelling, `stats`.

---

## User Scenarios & Testing

### User Story 1 — A cross-graph read cannot happen by accident (Priority: P1)

An operator running two graphs in one namespace issues scoped reads and writes.
No path silently widens the scope, and no write lands where a scoped reader
cannot see it.

**Why this priority**: it contains the only data-loss defect in the release.
`retract_inference(graph="")` deletes inferred edges in every graph, because
`''` is tested for truth rather than against `None`.

**Independent test**: with two graphs holding edges, every scoped operation
touches one graph's rows; `retract_inference(graph="")` touches only the default
graph; a `tighten_graph_id_column` run reports zero edges with an absent
`graph_id`.

**Acceptance scenarios**:

1. **Given** two graphs each holding inferred edges, **When**
   `retract_inference(graph="")` runs, **Then** only the default graph's
   inferred edges are deleted and the other graph's edge count is unchanged.
2. **Given** a query carrying `USE GRAPH ''`, **When** it is translated,
   **Then** the emitted SQL carries a `graph_id` predicate for the default
   graph, not no predicate at all.
3. **Given** a caller asking `Graph.KG.EdgeScan.MatchEdges` for graph `0`,
   **When** it runs, **Then** it returns the default graph's edges only, and a
   merged all-graphs view is reachable only through a separately named method.
4. **Given** each of the four edge writers that today omit `graph_id`, **When**
   each writes an edge, **Then** the row carries the caller's graph and a
   graph-aware reader finds it.
5. **Given** a namespace where `rdf_edges` resolves under any of its three table
   name spellings, **When** the tightening scan runs, **Then** it resolves the
   table and reports every writer it finds.
6. **Given** a bulk load into the default graph where existing rows carry
   `NULL` and incoming rows carry `''`, **When** dedupe runs, **Then** the two
   are treated as the same graph.

### User Story 2 — Vector search is scoped on every leg (Priority: P1)

A caller narrowing a search to one graph gets one graph's results from every
retrieval path: dense, sparse, fused, and edge-level.

**Why this priority**: 4.0.0's headline feature is per-graph embeddings. Edge
vectors shared across graphs, and a fusion whose text leg reads every graph,
contradict the release's central claim.

**Independent test**: two graphs hold the same `(s, p, o)` triple with different
edge vectors and the same document text; each graph's dense, sparse, fused and
edge search returns only its own rows; a fused search returns rows carrying both
leg's contributions rather than two concatenated lists.

**Acceptance scenarios**:

1. **Given** two graphs holding the same triple with edge vectors from different
   models at different widths, **When** each graph's edge search runs, **Then**
   each returns its own vector, and the routed tables are distinct.
2. **Given** a scoped fused search, **When** `kg_RRF_FUSE` runs, **Then** the
   text leg is restricted to the searched graph.
3. **Given** a document and a vector for the same node, **When** a fused search
   ranks them, **Then** at least one row carries a contribution from both legs —
   proving the join matches rather than degrading to two concatenated lists.
4. **Given** a scoped hybrid search, **When** its BM25 and IVF legs run,
   **Then** neither returns a row from another graph.

### User Story 3 — An erase leaves nothing behind (Priority: P2)

An operator erasing one graph, or the whole database, finds no surviving state
that a later read can reach.

**Why this priority**: `EraseAll` returned 32 and reported the database empty
while `^KG("deg2p")` still held every node of the previous test's ring. Residue
from a prior graph is readable by the next one.

**Independent test**: after erasing graph A, none of `^KG("prop")`,
`^KG("label")` or `^KG("deg2p")` holds an entry for graph A, and every entry for
graph B is intact and correct.

**Acceptance scenarios**:

1. **Given** the flat `^KG("prop")`, `^KG("label")` and `^KG("deg2p")`
   subscripts, **When** the 4.0.0 layout is introduced, **Then** all three carry
   a graph subscript and are rebuilt from the graph-scoped SQL rows, with no
   entry's graph inferred.
2. **Given** two graphs with properties, labels and two-hop degrees, **When**
   graph A is erased, **Then** graph B's entries in all three are byte-identical
   to a snapshot taken before the erase.
3. **Given** a populated database, **When** `EraseAll` reports the database
   empty, **Then** `^KG` holds no node data under any subscript.

### User Story 4 — Every caller can name a graph, and every report is honest (Priority: P2)

An application developer calling the engine, the SQL operators, or the GraphQL
endpoint can scope the call, and the numbers the system reports about itself are
measured rather than assumed.

**Independent test**: each previously graph-blind entry point accepts a graph and
honours it; `Build2HopExactStats` returns a count; a bare `ivg.retrieve` through
GraphQL executes.

**Acceptance scenarios**:

1. **Given** the three call paths that take no graph today, **When** each is
   called with a graph, **Then** it scopes to that graph, and with no graph it
   reaches the default graph only.
2. **Given** a routed embedding table narrower or wider than
   `Graph_KG.kg_NodeEmbeddings`, **When** `getExpectedDimension` is asked about
   the route a write will land in, **Then** it reports that route's width, not a
   hardcoded table's.
3. **Given** a merged two-hop statistic, **When** `Build2HopExactStats` runs,
   **Then** it returns the count, not `exact = 0`.
4. **Given** a bare `CALL ivg.retrieve('text', 5)` through the GraphQL endpoint,
   **When** it executes, **Then** it runs rather than failing with
   `SQLCODE -280`.
5. **Given** Arno reporting `wcc`, `cdlp` or `subgraph` among its algorithms,
   **When** each executes, **Then** the reader reads the keys Arno actually
   returns, and a mismatch raises rather than producing plausible-looking output.

### User Story 5 — A green suite is a measurement (Priority: P3)

A developer or CI job reading a gate number knows which instance produced it, and
the repository holds one copy of each artifact.

**Why this priority**: on 2026-09-18 a whole suite ran against another project's
instance and reported `547 passed`. A green run against the wrong database is not
a partial measurement; it is no measurement.

**Independent test**: a connection to any instance other than the named container
fails the session; the repository holds no second `Graph.KG` class tree.

**Acceptance scenarios**:

1. **Given** a session connected by any path in the fallback chain, **When** the
   harness validates the connection, **Then** it asserts positively that the
   instance is the named container and fails otherwise.
2. **Given** the repository, **When** an operator looks for the ObjectScript
   source of truth, **Then** exactly one `Graph.KG` class tree exists.
3. **Given** the published GraphQL contract, **When** a client reads it,
   **Then** it names the fields the schema actually serves and marks the
   subscription fields as unimplemented.

---

## Requirements

### Functional Requirements

#### Scope correctness

- **FR-001**: A graph identifier of `''` MUST be treated as the default graph,
  never as "every graph". Emptiness MUST be tested against `None`, not for
  truth.
- **FR-001b**: The qualifier that marks a derived edge MUST be declared once and
  shared by the writer and every reader. `materialize_inference` wrote
  `{"inferred":true}`; `retract_inference` looked for `"inferred":"true"`. The
  two never matched, so retraction removed nothing the inference pass had
  written and reported a row count of `0` as though there had been nothing to
  retract. A third spelling reaches the column through
  `create_edge(qualifiers={"inferred": "true"})`, because `json.dumps` leaves a
  space after the colon; the shared predicate MUST match all three and MUST NOT
  match a longer key with the same prefix, such as `{"inferredBy": ...}`.
- **FR-001c**: Every table the RDF export reads MUST carry the same graph
  predicate. `_build_rdflib_graph` scoped `rdf_edges` and scoped neither
  `rdf_labels` nor `rdf_props`, both of which carry `graph_id` as the leading
  column of their primary key, so `export_rdf(graph_id="tenant-a")` wrote
  tenant-a's edges beside every graph's `rdf:type` and literal triples into the
  caller's file. `validate_shacl` builds the same graph and inherits the same
  reach. `graph_id=None` MUST keep its documented meaning — every graph — and
  `graph_id=''` MUST mean the default graph alone.
- **FR-002**: `Graph.KG.EdgeScan.MatchEdges` MUST interpret `0` as the default
  graph only. A merged all-graphs read MUST be reachable only through a
  separately named method.
- **FR-003**: Every writer of `rdf_edges` MUST record the caller's `graph_id`.
- **FR-004**: The `graph_id` tightening scan MUST resolve `rdf_edges` under
  every table-name spelling the namespace may present, and MUST report each
  writer it finds.
- **FR-005**: Bulk dedupe MUST treat a `NULL` and an empty-string `graph_id` as
  the same graph.

#### Retrieval

- **FR-006**: `kg_EdgeEmbeddings` MUST be routed per `(graph_id, model_key)`
  through `Graph_KG.embedding_registry` and `routing.py`, with the same
  identity, width and index guarantees spec 227 established for node
  embeddings.
- **FR-007**: `Graph_KG.docs` MUST carry `graph_id`, and `docs.id` MUST hold a
  node ID so both `kg_RRF_FUSE` legs share one key space.
- **FR-008**: `kg_RRF_FUSE` MUST restrict both legs to the searched graph, and
  its join MUST be able to match — a fused result MUST be demonstrably fused.
- **FR-009**: The BM25 and IVF legs of hybrid search MUST honour the graph they
  are given.

#### Erase and layout

- **FR-010**: `^KG("prop")`, `^KG("label")` and `^KG("deg2p")` MUST carry a
  graph subscript.
- **FR-011**: The three MUST be dropped and rebuilt from graph-scoped SQL rows
  rather than migrated entry by entry. No entry's graph may be inferred.
- **FR-012**: Erasing one graph MUST leave every other graph's entries in all
  three intact. `EraseAll` reporting an empty database MUST mean `^KG` holds no
  node data.

#### Callers and honest reporting

- **FR-013**: `_engine/vector.py`'s search entry point, the `operators.py`
  fusion facade, and the third graph-blind call path MUST each accept a graph
  and default to the default graph.
- **FR-014**: `getExpectedDimension` MUST report the width of the route the
  caller's write will land in.
- **FR-015**: `Build2HopExactStats` MUST return a count for a merged read.
- **FR-016**: The GraphQL cypher path MUST translate with an engine, so a bare
  `ivg.retrieve` executes.
- **FR-017**: The Arno result readers for WCC, CDLP and subgraph MUST read the
  keys Arno returns, and MUST raise on a shape they do not recognise rather than
  returning plausible output.

#### Migration

- **FR-018**: Migrating a populated 3.2.0 or 227-era installation MUST account
  for every `docs` row as placed or quarantined, deleting none and guessing
  none.
- **FR-019**: Migrating edge vectors MUST account for every pre-migration
  vector as placed or quarantined, deleting none and guessing none.
- **FR-020**: Every migration step MUST be idempotent: running it twice MUST
  leave the same state as running it once.
- **FR-024**: Replacing a class-owned `Graph_KG.rdf_edges` MUST preserve its
  rows. v3.2.0 declares the table through `Graph.KG.Edge`
  (`[ Final, DdlAllowed, SqlTableName = rdf_edges ]`), so deleting the class
  destroys the extent: the rows MUST be staged before the delete and restored
  after the DDL rebuild. A row 4.0.0's composite foreign key rejects MUST be
  quarantined, never deleted and never placed by guess, and a restore that fails
  MUST be raised rather than logged and swallowed.
- **FR-025**: The `^KG` re-key MUST NOT kill a subtree it cannot rebuild. The
  rebuild classes MUST be recompiled once the source tables declare `graph_id`,
  and every rebuild entry point MUST be verified present before the first `Kill`
  — in a dry run too. A missing entry point MUST refuse by name, stating that
  nothing has been dropped.
- **FR-026**: `initialize_schema` MUST NOT report a pre-migration install as an
  error. An index over a column the 4.0.0 upgrade has not yet added MUST be
  skipped by shape before the statement is issued, and logged as a deferral that
  names the migration to run.

- **FR-027**: The rebuilt `Graph_KG.rdf_edges` MUST be able to declare its own
  foreign keys. Its two keys reference `nodes (graph_id, node_id)`, and IRIS
  refuses a foreign key whose referenced columns carry no unique key
  (SQLCODE -314): v3.2.0's `nodes` declares `UNIQUE (node_id)` alone, and the
  composite key is added later by the embeddings migration — after
  `initialize_schema` has already deleted the class. So the restore MUST add the
  composite unique key itself before re-creating the table, tolerating an install
  that already has it.
- **FR-028**: A refusal MUST name the condition it measured. A source table the
  `^KG` re-key cannot read because it does not exist MUST be reported as absent
  and pointed at the staged rows, not as a table missing `graph_id` — the two
  are indistinguishable through `INFORMATION_SCHEMA.COLUMNS`, and the second
  message sends the operator back to the step that destroyed the table.
- **FR-029**: A migration step whose work a previous step already did MUST NOT
  abort the upgrade. Because FR-027's restore adds `uq_nodes_graph_node` itself,
  every real v3.2.0 upgrade reaches the embeddings re-key with that key in place,
  and IRIS refuses the second `ADD CONSTRAINT` by the index name it derives from
  it — `SQLCODE -400`, `ERROR #5067: Index name conflict: uqnodesgraphnode` —
  wording that says nothing about the constraint already existing. The tolerated
  set MUST cover it, and MUST still raise on an unrelated fatal error.
- **FR-030**: Text search MUST still work after the ObjectScript layer is
  compiled. `%FIND search_index(...)` reaches an iFind index through a class the
  compiler *generates* while compiling the index's owner — `<owner>.<hash>`,
  `GeneratedBy = '<owner>.CLS'`, extending `%iFind.Find.Basic`. A second
  `$SYSTEM.OBJ.CompilePackage("Graph.KG", "ck-d")` deletes that compiled helper
  and writes no replacement, because the owner it would be regenerated from is
  already up to date. Measured on `ivg-iris-enterprise`: pass 1 generates the
  helper, pass 2 removes it. Both of the schema's iFind indexes are affected —
  `idx_docs_text_ifind` (the `kg_TXT` leg) and `idx_props_val_ifind`. The index
  definition survives in `%Dictionary.CompiledIndex`, so no status, report or
  `SHOW INDEXES` row changes; the first thing that notices is a query, at Open,
  with `SQLCODE -149` and `<CLASS DOES NOT EXIST>`. Two compiles is the normal
  case, not a contrived one: `initialize_schema` deploys the classes and the
  `^KG` re-key recompiles the package, and a `LoadDir` deploy over an up-to-date
  tree does it on its own — so this reached every upgraded *and* every
  re-deployed install. Compiling the owner alone always regenerates the helper,
  so both `initialize_schema` and the re-key MUST repair every iFind index left
  without one, MUST report which indexes are searchable rather than assuming,
  and MUST NOT treat the compiler's status as the verdict: the re-read
  afterwards is. `kg_TXT`'s fallback MUST distinguish this failure from a
  genuinely absent index, because the two call for different operator action.

#### A traversal answers the question it was asked

- **FR-031**: A BFS MUST be served by an adapter that can express the direction
  asked for. `Graph.KG.NKGAccel.BFSJson` — the Rust accelerator — takes
  `(srcId, preds, maxHops, maxResults)`: it has no direction argument and walks
  `^NKG` outbound only, yet `_select_bfs_strategy` chose it for every
  default-graph BFS. So `MATCH (x)-[r*1..1]-(y)` (undirected) and
  `MATCH (x)<-[r*1..1]-(y)` (inbound) both answered with x's *successors*: real
  edges, pointing the wrong way, and nothing reported. Measured on
  `ivg-iris-enterprise`, `Graph.KG.TraversalBFS.BFSFastJson` answers `out`, `in`
  and `both` correctly on the same `^KG` rows, so the defect is entirely in which
  adapter the store picks. This is FR-002's rule applied to a second missing
  argument: an accelerator that cannot be asked the question does not get it.
- **FR-032**: A route that answers a variable-length pattern outside SQL MUST
  apply the row cap the translated statement carries. When the source is bound by
  a property (`x.id = $id`) rather than by `node_id`, the query is served by
  `_execute_var_length_labeled` / `_execute_var_length_labeled_path_funcs`,
  neither of which read the cap, so `LIMIT 5` over a twenty-neighbour hub
  returned twenty rows. The ID-bound route did read it, which is why only the
  property-bound form was wrong. The cap arrives in three spellings for the same
  Cypher `LIMIT n` — `FETCH FIRST n ROWS ONLY`, the build-106 `SELECT TOP n`
  workaround, and a bare `LIMIT n` — and MUST be read by one shared reader rather
  than re-derived per route. A statement that also carries an `ORDER BY` MUST NOT
  be truncated: these routes assemble rows from BFS output, which carries no
  sort, so the first n rows are not the n the sort asked for. Over-returning
  visibly beats silently answering a different question, so the cap is skipped
  there and the gap logged.

#### Storage that the optimizer and the bulk paths can use

- **FR-033**: Creating the schema and migrating it MUST leave IRIS holding
  statistics for the tables involved. IVG ran `TUNE TABLE` nowhere — not after
  `initialize_schema`, not after `upgrade_to_4_0_0` re-keys three tables by
  copying their rows into a staging table and dropping the source over it. On an
  install spec 227 had re-keyed, `WHERE node_id = ? AND graph_id = ?` — the shape
  every graph-scoped read issues, and both of `rdf_edges`' composite foreign keys
  check on every edge insert — planned as
  `Read master map Graph_KG.nodes.IDKEY, looping on ID`, a scan of the extent,
  measured at 5.3 ms against 46,343 rows and 10.2 ms per edge insert. One
  `TUNE TABLE Graph_KG.nodes` moved the same lookup to
  `Read index map Graph_KG.nodes.pk_nodes_graph, using the given node_id and
  graph_id` and 0.23 ms, because `TUNE TABLE` both measures the rows that are
  there and discards plans cached before the current indexes existed. A table
  this install lacks MUST be reported as untuned rather than stopping the rest.
- **FR-034**: A bulk path MUST NOT use a failed `INSERT` as its upsert. Inside
  the transaction `Graph.KG.EdgeScan`'s bulk methods wrap a whole batch in, a
  *failed* statement is the most expensive thing they do: IRIS rolls it back to
  its own implicit savepoint. Measured live on `ivg-iris-enterprise` over 200
  chained edges in one transaction: the `SQLCODE -119` idiom 39.53 ms per edge, a
  seen-set plus an existence check 0.16 ms, `INSERT OR UPDATE` 0.10 ms, an
  existence check alone 0.03 ms. Edges arrive chained — an edge's target is the
  next edge's source — so about half of every batch's node registrations were
  duplicates, and `BulkIngestEdgesSQL` ran at 25–26 edges/s whatever the batch
  size and whichever caller drove it; a re-ingest, where every insert is a
  duplicate, ran at 9. So both the endpoint registration and the edge row MUST be
  asked for before they are written, with -119 tolerated only for the row a
  concurrent writer lands in between. Batch size stays the caller's to choose: a
  transaction's per-row cost grows with its size (13,803 edges/s at 250 rows per
  transaction, 6,426 at 10,000), and that curve MUST be documented rather than
  hidden by a method that commits when it feels like it.
- **FR-035**: Every row a bulk path writes MUST name its `graph_id`.
  `BulkIngestNodesSQL` inserted into `rdf_labels (s, label)` and
  `rdf_props (s, "key", val)` without the column, leaving NULL where every other
  writer writes `''` — the default graph with two spellings in one table, so a
  reader matching one silently missed the rows written the other way. This is
  FR-001's rule applied to the loader.

#### Harness and artifacts

- **FR-021**: The test harness MUST positively assert that the connection it
  hands out belongs to the named container, on every path in its fallback
  chain, and MUST fail the session otherwise.
- **FR-022**: The repository MUST hold exactly one `Graph.KG` class tree.
- **FR-023**: The published GraphQL contract MUST name the fields the schema
  serves and MUST mark unimplemented fields as unimplemented.

### Key Entities

- **`Graph_KG.docs`** — gains `graph_id`; `id` becomes a node ID. The text leg's
  corpus, now scoped and joinable to the vector leg.
- **`kg_EdgeEmbeddings` routes** — one physical table per
  `(graph_id, model_key)`, registered in `Graph_KG.embedding_registry` exactly
  as node embedding routes are.
- **`^KG("prop", graphId, …)`, `^KG("label", graphId, …)`, `^KG("deg2p", graphId, …)`**
  — derived caches, rebuildable from SQL, now graph-scoped.
- **Merged-view read method** — the separately named `EdgeScan` entry point that
  reads across graphs, so every cross-graph read is greppable.

---

## Success Criteria

### Measurable Outcomes

- **SC-001**: `retract_inference(graph="")` deletes inferred edges in the
  default graph only; a second graph's inferred edge count is unchanged, proven
  live.
- **SC-002**: Zero paths remain where an empty graph identifier widens a query's
  scope, by audit and by a mechanical gate that fails if one is reintroduced.
- **SC-003**: Every `rdf_edges` writer records a `graph_id`; the tightening scan
  finds zero rows with an absent graph, across all three table-name spellings.
- **SC-004**: One entity holds edge vectors from two models at two widths in two
  graphs, and each graph's edge search returns only its own.
- **SC-005**: A scoped fused search returns zero rows sourced from another
  graph, and at least one result row carries a contribution from both legs.
- **SC-006**: Erasing one graph leaves the other graph's `prop`, `label` and
  `deg2p` entries byte-identical to a pre-erase snapshot; after `EraseAll`
  reports empty, `^KG` holds no node data under any subscript.
- **SC-007**: 100% of pre-migration `docs` rows and edge vectors are accounted
  for as placed or quarantined, with zero deleted and zero placed by guess.
- **SC-008**: Every migration step is idempotent, proven by running the full
  migration twice and comparing state.
- **SC-009**: A session whose connection reaches any instance other than the
  named container fails, proven by pointing the harness at a different running
  container.
- **SC-010**: `Build2HopExactStats` returns a non-zero count where the merged
  read has rows; a bare `ivg.retrieve` executes through the GraphQL endpoint.
- **SC-011**: The repository holds exactly one `Graph.KG` class tree, enforced
  by a gate.
- **SC-012**: Every issue this spec closes is struck through in
  `docs/KNOWN_ISSUES.md` with the fix recorded, and every issue it declines is
  still documented there with its workaround.
- **SC-013**: A namespace built by a real `pip install iris-vector-graph==3.2.0`,
  populated and then upgraded by the working tree, keeps every node, edge and
  document row, rebuilds all three `^KG` stores graph-subscripted, and reports
  each step by name. The committed `ivg-3.2.0.zip` fixture is a regression check
  afterwards, not the proof: it cannot reproduce a class-owned `rdf_edges`.
- **SC-014**: On that same namespace, `initialize_schema` never reports success
  over a missing `Graph_KG.rdf_edges`: the rebuilt table declares its foreign
  keys (FR-027), and a restore that fails raises instead of returning
  `objectscript_deployed: True`. If the re-key is nonetheless reached with a
  source table absent, its refusal names the absence and the staging table
  (FR-028).
- **SC-015**: That upgrade runs to the end in one call. `upgrade_to_4_0_0` does
  not abort on the `uq_nodes_graph_node` its own earlier step created (FR-029),
  and the rescue staging table is gone afterwards because every staged row went
  back.
- **SC-016**: `%FIND search_index(idx_docs_text_ifind, ...)` and
  `%FIND search_index(idx_props_val_ifind, ...)` both answer after two
  consecutive `CompilePackage("Graph.KG", "ck-d")` calls, proven against IRIS by
  breaking them that way, observing the `-149`, repairing, and re-reading. The
  repair reports each index searchable or not, and a second repair is a no-op.
- **SC-017**: On a live install with Arno loaded, a hub with one outbound and one
  inbound neighbour answers all three directions correctly:
  `(x)-[r*1..1]->(y)` returns the successor only, `(x)<-[r*1..1]-(y)` the
  predecessor only, and `(x)-[r*1..1]-(y)` both — and the store hands an inbound
  or undirected traversal to the ObjectScript adapter, not the outbound-only
  accelerator (FR-031).
- **SC-018**: `MATCH (x)-[r*1..1]->(y) WHERE x.id = $id RETURN y.id LIMIT 5`
  returns at most five rows against a hub with twenty-one neighbours, while the
  same query without a `LIMIT` returns every one of them (FR-032).
- **SC-019**: On a live install, `initialize_schema` reports every core table
  tuned, a graph-scoped `(node_id, graph_id)` lookup on `Graph_KG.nodes` plans as
  an index-map read with no `is not tuned` warning, and a freshly created table
  announces itself untuned before `tune_tables` and not after (FR-033).
  `upgrade_to_4_0_0` tunes the tables it re-keyed, and a dry run tunes nothing.
- **SC-020**: 300 chained edges ingest at over 500 edges/s, and re-ingesting the
  same batch — where every insert is a duplicate — clears the same floor without
  adding a row (FR-034). 10,000 edges in 500-row transactions clear 10K edges/s.
- **SC-021**: Every `nodes`, `rdf_labels` and `rdf_props` row a bulk ingest
  writes has `graph_id = ''`, and none is NULL (FR-035).

---

## Breaking changes (4.0.0)

These are additional to spec 227's seven.

1. `Graph_KG.docs` gains `graph_id`, and `docs.id` changes meaning to a node ID.
   Callers that wrote arbitrary document keys must migrate; unmatched rows are
   quarantined, never deleted.
2. `kg_EdgeEmbeddings` is replaced by routed tables per
   `(graph_id, model_key)`. Direct SQL against the old table name stops finding
   rows after migration.
3. `^KG("prop")`, `^KG("label")` and `^KG("deg2p")` gain a graph subscript.
   Anything reading those globals directly must add the subscript. All three are
   rebuilt during migration.
4. `Graph.KG.EdgeScan.MatchEdges` no longer returns a merged all-graphs view for
   `0`. Callers wanting every graph must call the merged-view method by name.

No in-place compatibility mode. The migration in this spec runs with spec 227's.

---

## Non-goals

- **Authenticated tenant scope.** Unchanged from spec 227: a graph ID is
  collision avoidance, not an authorization boundary.
- **Specs 228 and 229.** The ObjectScript work and TCK write verification ship
  after 4.0.0.
- **The twelve documented limitations.** The pre-existing v3-API integration
  failures, the container-state-dependent k-hop test, the quickstart port
  collision, `ruff`'s unconfigured findings, the four red size gates, the
  `%Status`-truthiness pattern in `enterprise-container.sh`,
  `MATCH`-returning-N-creates-one, duplicate-edge `SQLCODE -119`,
  default-graph-node-with-named-graph-edge, the `api/gql/types.py` dead
  duplicate, the three loose ends, and every environmental entry all ship
  documented.
- **Implementing GraphQL subscriptions, or renaming `stats` to `graphStats`.**
  Both get contract corrections, not code.
