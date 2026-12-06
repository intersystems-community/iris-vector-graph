<!-- markdownlint-disable MD013 -->

# IVG next-release queue after 4.7.1

Decisions from the 2026-11-25 review of an outside team's questions about using the ledger as a store for a
dependency graph of specs and decisions.

## Decided

2026-11-26, Tom: "yes" to option A. All four features are planned for 4.8.0, each with a short spec first and no date
until its spec is sized. 4.7.2 stays defects only. Build order: byte-stable export, PROV-O of revisions, SHACL at commit,
hash chain. Spec 263 covers the export: `stmt_id` is dropped (Tom, "yes"). AS OF reads: a plan only, after the four.

- **Byte-stable ledger export is a contract.** A test builds the same graph twice and compares the bytes of
  `export_reconstruction`, and once more in a different build order. `stmt_id` is written on every relationship line and
  comes from `^IVG.Ledger("stmtNext")`, a counter: the spec chooses between dropping it from the stable export and
  deriving it from content. The header carries a format version. `export_rdf` has no sort step: decide whether it is in
  scope.
- **PROV-O export of revision history.** A projection over `history()` and `get_revision()`: N revisions, N
  `prov:Activity` nodes with agent, `wasGeneratedBy` and a parent link, loading in rdflib. Named in spec 213 (Out of
  Scope, lines 1228-1231).
- **SHACL at commit, opt in.** A commit that breaks a supplied shape is refused with a report and the ledger is
  unchanged. Include an inverse-path shape: pyshacl 0.31.0 handles one on a plain rdflib graph (measured 2026-11-26);
  not yet measured through IVG's SQL-to-rdflib load. Open design question: the check runs on the state the commit would
  produce and undoes it on failure, where `validate_shacl` reads committed rows today.
- **Hash chain over revisions.** `verify()` names the first revision that no longer matches. ADR-0013 constraint: cover
  only what redaction leaves behind (record digests), not `message`, `source`, `correlation_id` or `idempotency_key`; a
  test covers a revision whose records were redacted. Needs an upgrade path for existing ledgers.
- **Spec 213 hands the extension points over:** items 2 and the chain were deferred there, not rejected.

- **Ask 4 acceptance case (domain and range):** an edge from a Requirement to a Scenario is rejected for a predicate that
  needs a Check; the report names the edge; nothing from that commit stays; the same commit with a Check passes. Shape:
  `sh:targetSubjectsOf` with `sh:class` on the label. Unmeasured through the SQL-to-rdflib load.

## Defects (4.7.2 queue)

- `erase_graph` leaves the erased node's text in `^BM25Idx`. `Eraser.cls` deletes `Graph_KG.docs` rows (spec 230) but not
  the index. ADR-0013 line 47 ("everything IVG can reach") and ADR-0004 ("a partial erasure is a defect") make this a
  bug. PLAID and VecIndex untested. After the fix, add search indexes to the Erasure entry in `CONTEXT.md`.
- Bolt `BEGIN`/`COMMIT`/`ROLLBACK` are no-ops: a rolled-back `CREATE` stays.
- A rolled-back temporal write leaves a ghost edge in the temporal index.
- `scripts/tck/run_all.sh` exits 0 on failures or zero scenarios.
- Unchecked on 4.7.1: `bulk_create_edges` return value when the FK rejects every row.
- The 4.7.0 review findings not in 4.7.1 (hint-literal case, Prop_Set silent fallback, `engine.py:722` swallowed probe,
  `snapshot.py:724` message, `retire_bare_nodes` fourth argument, `tcp_setup` lock and drop order, Adjacency.cls doc and
  AdjNoLock race, `deploy_production` message, test issues, row 24 shapes).
- `idx_edges_confidence` is skipped on IRIS 2026.1 (SQLCODE -1, "KEYS expected, IDENTIFIER (qualifiers) found"; no
  expression index is accepted in SQL DDL there) and nothing says so at default logging: the skip is DEBUG only, the
  `initialize_schema()` reply has no warning and no key names the index. Decide: surface skipped optional indexes in the
  reply (index and reason), and add a computed column plus a plain index (works on 2026.1) only if a measurement shows
  the optimizer uses it for `JSON_VALUE` predicates. Decided by Tom 2026-11-26. Repro:
  `<bench-dir>/pf-reply2/repro-2026-1.md`.
- `verify()` is graph-blind for nodes, labels and properties (`ledger/replay.py:599-609`), confirmed live on the Studio
  (4.7.1 plus spec 263, scratch namespace, dropped). A node that exists only in a named graph is reported with no graph
  and adopted into the default graph's history, with the tables unchanged; the next `verify()` says "equal". The same
  id in the default graph and in a named graph collapses into one node in the comparison. Deleting the default-graph
  copy outside the ledger goes unseen while a named-graph copy remains. The ledger's node operations are documented as
  graph-blind, so the design may be intended, but `verify()` reporting "equal" for states that differ is the defect.
  Test first; decide between making `verify()` graph-aware and refusing or flagging nodes in named graphs. Not checked:
  later ledger ops on an adopted node, strict mode, `redact` on these states, temporal edges.
- A namespace with tables and no ObjectScript classes runs on SQL fallbacks and says nothing. Decided by Tom
  2026-11-26: warn and report, do not fail. One log line at engine start; `check_objectscript_classes` names the
  missing classes. Test first.
- Reported 2026-11-26 by an outside run on 4.7.1 and IRIS Enterprise 2026.1, each with a repro script on the reporter's
  side; none reproduced here yet, so none counts as confirmed:
  - Ledger genesis over fractional qualifiers: `enable()` on a graph bulk-loaded with a qualifier such as 0.8 records
    `.8`, and `verify()` reads `0.8` and reports "diverges" (98,748 differences on their graph) with nothing written in
    between. Likely the text form of a number (see KNOWN_ISSUES on numbers stored as text); check genesis against
    `verify()` and the export.
  - `verify()` and a node that moves graph: after adopting a node written only in a named graph, moving it to the
    default graph outside the ledger (rows in the named graph deleted) still verifies "equal". Same root as the
    graph-blind node read above.
  - `CY_VLP_PATHS` fails with `<STRINGSTACK>` at five hops and 5,273 trails, well under the documented `<MAXSTRING>`
    limit of about 23,800 leaves, for any variable-length hop that binds `r` or tests a property.
  - An undirected typed hop with an OR of labels on the far end took 2.0 s against 0.027 s without the label test and
    0.04 s for two directed queries, all returning the same 450 rows.
- Corrections to earlier readings (measured by the same run on Enterprise 2026.1.6): the IN-list prepare limit is 999
  parameters, not about 2,000; `store_node` with the full-text index ran at 77 documents a second, not about 40;
  `r.state = 'STALE'` does not match a stored `'stale'`; the `BFSFast` `maxResults` cut is stable across runs but not
  ranked. Also: `kg_RRF_FUSE` takes no index name and its text leg read a second BM25 index instead of `docs`.
- `initialize_schema(schema_prefix=...)` refuses a schema whose class package holds any class IVG did not create
  (`schema_name.refuse_package_clash`), which stops a tool that keeps its own tables in the same schema as IVG's. Decided
  by Tom 2026-11-26: refuse only a real name collision. Worker on branch `fix-472-shared-package`, test first; the
  acceptance case is a namespace with foreign tables in the schema where `initialize_schema()` deploys and native
  personalized PageRank walks past the seed.
- Acceptance ceilings from the outside run (2026-11-27, IVG 4.7.1, Enterprise 2026.1.6 arm64, a 17,000-node, 52,000-edge
  typed graph). They set what a fix is measured against; they are not promises.
  - Undirected typed hop with an OR of labels on the far end: 2.1 to 2.2 s as written, about 0.15 s with the label test
    removed. Target: 2 s warm at most, and no slower than the same query with the label test removed plus a small constant.
  - A first run of a fixed five- or six-hop typed chain took 4.3 s and 7.6 s (0.016 to 0.05 s after): a cold-plan cost.
    Target: first run within 2 s. Not yet in any worker's scope; measure where the first-run time goes before deciding.
  - Excluding links by qualifier through six hops: 1.3 s at four hops and an error (`CY_VLP_PATHS` `<STRINGSTACK>`) at
    five. Target: five hops completes; by predicate stays 0.05 s.
  - Not to regress: hub fan-in ranked by weight (5 ms on 786 rows); identifier search in BM25 (own node first in 6 of 7).
