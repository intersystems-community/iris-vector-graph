# Tasks: Pre-4.0.0 Correctness Sweep

**Input**: Design documents from
`specs/230-pre-4.0.0-correctness-sweep/`\
**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md)\
**Branch**: `227-per-graph-embeddings` — ships in the same 4.0.0 tag as spec 227

## Conventions

- Every test task precedes the implementation it covers, and **must fail before
  that implementation lands**. A test that passes on first run has not proven
  the defect exists; treat that as a finding and re-read the code before
  writing any implementation.
- Container invocation for every live task:

  ```bash
  DOCKER_CONTEXT=orbstack IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
    .venv/bin/python -m pytest -p no:cacheprovider -p no:randomly -q <paths>
  ```

  Unit-only: `SKIP_IRIS_TESTS=true`. Never run a container suite and the unit
  suite concurrently.
- Before editing any `.cls`, call `skill(action="describe")` for
  `objectscript-guardrails` and `objectscript-review`. After editing, push to
  IRIS and compile via `scripts/enterprise-container.sh` (never through an
  `iris-agentic-dev-*` MCP server — those point at other projects' containers).
- After editing any `.md`: `prettier --write` then
  `markdownlint-cli2 --config ~/.markdownlint-cli2.jsonc --fix`.
- `[P]` marks tasks that touch different files and depend on nothing incomplete.

## Phase order and why it departs from priority order

US5 is P3 but runs **first**. Its harness half is the measurement instrument for
every other gate in this release: until a green run provably came from
`ivg-iris-enterprise`, no other phase gate means anything. Its migration and
artifact halves run last, after the layouts they migrate exist.

---

## Phase 1: Setup

- [X] T001 Delete the `deploy/` directory (the stale v1.37.0 `Graph.KG`
      snapshot) so exactly one ObjectScript class tree remains, per FR-022 —
      narrowed with reasons: the snapshot (`Dockerfile`, `iris.script`,
      `projects/`) is gone; `README.md`, `docker/compose.yml`, `bolt-on/` and the
      gitignored `certs/` stay, because `compose.yml` builds the **repo root**
      `Dockerfile` and none of `README.md`'s four install paths touches the
      snapshot. Staging waits on the stale `.git/index.lock`
- [X] T002 [P] Add `scratch/` to `.gitignore` so probe scripts stop showing as
      untracked release noise
- [X] T003 [P] Add a gate to `tests/unit/test_spec_hygiene_gates.py` that fails
      when more than one directory under the repo root contains a
      `Graph/KG/*.cls` tree (SC-011)

---

## Phase 2: Foundational — the harness tells the truth (US5, part 1)

**Goal**: a session that reaches any instance other than the named container
fails, on every path in the fallback chain.

**Independent test**: point `IVG_TEST_CONTAINER` at a different running
container and confirm the session fails rather than reporting green.

**BLOCKS EVERY LATER PHASE.** Do not start Phase 3 until T008 passes.

### Tests first

- [X] T004 Create `tests/unit/test_230_container_identity.py` asserting the pure
      comparison helper: a full 64-character container ID matches its 12-character
      hostname prefix; a hostname that differs fails; an empty or `None` hostname
      fails closed (never passes); case and surrounding whitespace are normalised
      the way `container_state_is_running` normalises state
- [X] T005 Add to `tests/unit/test_230_container_identity.py` a test that the
      identity probe opens its **own** `iris.connect(...)` handle and closes it,
      never reusing the connection under test — `tests/conftest.py:239-250`
      records that `createIRIS` plus cursor DDL on one connection permanently
      corrupts the driver's parameter binding

### Implementation

- [X] T006 Add `container_hostname_matches(hostname, container_id)` to
      `tests/conftest.py` beside `container_state_is_running` (`:15-27`) — pure,
      no I/O, fails closed on a falsy hostname
- [X] T007 Add `docker_container_id(name)` to `tests/conftest.py` beside
      `docker_container_state` (`:30-43`), reading
      `docker inspect -f '{{.Id}}' <name>`
- [X] T008 In the `iris_connection` fixture (`tests/conftest.py:151-237`), after
      a connection is obtained by **any** of the four fallback paths, read
      `%SYSTEM.INetInfo::LocalHostName` over the Native API on a dedicated
      short-lived `iris.connect(...)` handle and `pytest.fail` when it does not
      match the named container's ID, naming both values and the path that
      produced the connection. Replace the negative
      `a ConsumerC class` probe (`:220-232`) — a positive assertion
      subsumes it (FR-021)

### Phase gate

- [X] T009 Run the unit identity tests, then prove the assertion fires: point
      `IVG_TEST_CONTAINER` at `DemoE-ivg-iris` (port 19720, already
      running) and confirm the session fails with the mismatch message rather
      than reporting green (SC-009). Paste both outputs into the phase record

---

## Phase 3: User Story 1 — A cross-graph read cannot happen by accident (P1)

**Goal**: no path silently widens scope; no write lands where a scoped reader
cannot see it.

**Independent test**: with two graphs holding edges, `retract_inference(graph="")`
touches only the default graph, and a tightening run reports zero edges with an
absent `graph_id`.

### Tests first

- [X] T010 [P] [US1] Create `tests/unit/test_230_retract_inference_scope.py`
      asserting the emitted SQL: `retract_inference()` and
      `retract_inference(graph="")` both carry
      `AND COALESCE(graph_id, '') = ''`, and `retract_inference(graph="g1")`
      carries `AND graph_id = ?` — the defect is that the `else` branch at
      `iris_vector_graph/_engine/schema.py:2229-2231` carries no graph predicate
      at all
- [X] T011 [P] [US1] Create `tests/e2e/test_230_scope_isolation.py::test_retract_inference_spares_other_graphs`
      — two graphs each holding inferred edges; `retract_inference(graph="")`
      leaves the second graph's inferred edge count unchanged (SC-001)
- [X] T012 [P] [US1] Add to `tests/e2e/test_230_scope_isolation.py` a test that
      `Graph.KG.EdgeScan.MatchEdges(src, pred, 0, 0)` returns the default
      graph's edges only, and that `MatchEdgesAllGraphs` returns both graphs'
      — asserting the merged view is reachable only by name (FR-002)
- [X] T013 [P] [US1] Add to `tests/unit/test_graph_id_tightening.py` a test that
      the tightening scan resolves `rdf_edges` under each table-name spelling the
      namespace may present (`Graph_KG.rdf_edges`, `SQLUser.rdf_edges`, the bare
      name) and reports each writer it finds (FR-004)
- [X] T014 [P] [US1] Create
      `tests/unit/test_230_bulk_loader_graph.py` asserting `BulkLoader` accepts
      a `graph` parameter, writes it on nodes and edges, and that dedupe treats a
      `NULL` and an empty-string `graph_id` as the same graph (FR-005)

### Implementation

- [X] T015 [US1] Fix `retract_inference` in
      `iris_vector_graph/_engine/schema.py:2221` — replace `if graph:` with a
      `graph is None` test and give the default-graph branch
      `AND COALESCE(graph_id, '') = ''` (FR-001)
- [X] T016 [US1] Audit every remaining `if graph:` / `if not graph:` in
      `iris_vector_graph/` and confirm each has a default-graph `else` predicate;
      record the audit in the phase notes. `cypher/translator.py:163` and
      `_engine/schema.py:2090`/`:2109` were verified correct during planning

  **Audit record.** Seven falsy-graph branches, one defect found beyond T015:

  | Site                        | Branch                | Verdict                                                                                                        |
  | --------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------------- |
  | `nodes_edges.py:845`        | `if graph:`           | correct — the `else` inserts the literal `''`                                                                   |
  | `schema.py` `graph_filter_sql` | `if graph:`        | correct — `else` emits `COALESCE(graph_id, '') = ''`                                                             |
  | `schema.py` `_exists`       | `if graph:`           | correct — default-graph `else` present                                                                          |
  | `schema.py` `_insert_inferred` | `if graph:`        | correct — default-graph `else` present                                                                          |
  | `cypher/translator.py:163`  | `if not graph:`       | correct — a named graph leaves this branch for the `rdf_edges` path; now carries the FR-002 comment              |
  | `vector.py:978`             | `if graph is not None:` | correct **deliberately** — `None` stays unscoped because the routed table may have no `graph_id` column at all; documented in place |
  | `embeddings.py:1653`        | `if graph is not None:` | correct — `count_embeddings(None)` documents itself as the namespace total                                     |
  | `_rdf_utils.py`             | `if graph_id:`        | **DEFECT** → FR-001c below                                                                                     |

- [X] T016a [US1] **FR-001b, found during T011.** `materialize_inference` wrote
      the qualifier `{"inferred":true}` while `retract_inference` matched
      `'%"inferred":"true"%"'` — a quoted string. The two never matched, so
      retraction removed nothing the inference pass had written and reported `0`
      rows as though there had been nothing to retract. `create_edge(qualifiers=
      {"inferred": "true"})` is a third spelling again, because `json.dumps`
      leaves a space after the colon. Declared `INFERRED_QUALIFIER_JSON` and
      `INFERRED_QUALIFIER_LIKE` together in `_engine/schema.py` so the writer and
      its readers cannot drift apart again; `'%"inferred":%'` is the only
      predicate all three spellings satisfy while still sparing
      `{"inferredBy": ...}`. Covered by three new cases in
      `tests/unit/test_230_retract_inference_scope.py` (13 tests total)
- [X] T016b [US1] **FR-001c, found during the T016 audit.**
      `_build_rdflib_graph` scoped `rdf_edges` on `graph_id` and scoped nothing
      else, so `export_rdf(graph_id="tenant-a")` wrote tenant-a's edges beside
      **every** graph's `rdf:type` and literal triples into the caller's file;
      `validate_shacl` builds the same graph and has no graph parameter at all.
      One shared `_graph_filter_clause()` now applies to all three reads, with
      `None` still meaning every graph (what `export_rdf` documents), `""` the
      default graph, and a name that graph alone. Covered by
      `tests/unit/test_230_rdf_export_scope.py` (9 cases)
- [X] T017 [US1] Add a mechanical gate to `tests/unit/test_spec_hygiene_gates.py`
      that fails when a graph-scoped SQL builder has a branch reachable with a
      falsy graph and no `graph_id` predicate, so this class cannot be
      reintroduced (SC-002)

  **Gate 10.** An AST walk of `iris_vector_graph/` finds every `if` written
  directly against a graph parameter — `if graph:`, `if not graph:`,
  `if graph is None:`, `if graph is not None:` — takes the branch that runs when the
  graph is falsy, and fails when that branch names a graph-scoped table through one
  of the accessors that actually reach one (`Graph_KG.`, `_t('...')`,
  `_table('...')`, `SQLUser.`) while mentioning no `graph_id` and calling none of the
  scoping helpers. A compound test (`if graph and rebuild:`) is not a statement about
  what the default graph means and is left alone. One exemption, exact-text as in
  Gate 7: `count_embeddings(None)`'s namespace total. Two self-tests keep the
  detector honest — one reduces the pre-fix `retract_inference` to its shape and
  asserts the detector fires on it and clears the fixed form, the other asserts the
  walk finds several branches in the package so a detector that stopped matching
  cannot pass as a clean package
- [X] T018 [US1] Edit `iris_src/src/Graph/KG/EdgeScan.cls`: `MatchEdges`'
      `graph` parameter means the default graph when `0` or `""` (`:38-39`), and
      the class comment at `:29` is corrected. Add
      `MatchEdgesAllGraphs(sourceId, predicate, shard)` carrying the merged-view
      loop, exposed as its own `SqlProc` (FR-002)
- [X] T019 [US1] Update every caller of `MatchEdges` that wanted the merged view
      to call `MatchEdgesAllGraphs` — grep `iris_vector_graph/` and `iris_src/`
      for `MatchEdges` and reconcile each site
- [X] T020 [US1] Thread `graph: Optional[str] = None` through
      `iris_vector_graph/bulk_loader.py` — the node and edge inserts
      (`:357`), the existing-node scan (`:140`, `:333`), and the docstrings at
      `:136-137` that currently state the loader writes only the default graph
      (FR-003)
- [X] T021 [US1] Make bulk dedupe compare `COALESCE(graph_id, '')` on both sides
      in `iris_vector_graph/schema.py` and `bulk_loader.py` (FR-005)

  **What the templates held.** Four of the five graph-aware templates in
  `get_bulk_insert_sql` compared the stored column directly (`graph_id = ?`), and
  `rdf_edges_with_graph` spelled the NULL case out separately as
  `(graph_id = ? OR (graph_id IS NULL AND ? IS NULL))` — two parameters for one
  fact, and still blind to a NULL-stored row whenever the caller passes `''`, which
  is what the default graph is called everywhere else in IVG. The unscoped
  `rdf_edges` template wrote `graph_id = ''` into the row and guarded with no graph
  predicate at all, so a default-graph load deduped against every graph in the
  namespace: a tenant already holding `(s, p, o)` made the default graph's copy of
  that edge silently unwritable. All five now read
  `COALESCE(graph_id, '') = COALESCE(?, '')`. The unscoped `nodes`, `rdf_labels` and
  `rdf_props` templates deliberately still name no graph — they are the fallback for
  a pre-214 schema without the column, where naming it is SQLCODE -29 — and a test
  pins that so the sweep cannot take them with it.

  **Found while reconciling the caller.** `bulk_create_edges`' mixed-graph branch
  executed each row individually but appended to `edge_params` only when the edge
  named a graph, and `edge_params` is what it returns. A batch mixing named and
  default-graph edges reported fewer edges than it wrote. Covered by
  `tests/unit/test_230_bulk_insert_coalesce.py` (17 cases, including a
  parameter-count check per template so a guard cannot change arity without the
  caller)
- [X] T022 [US1] Resolve `rdf_edges` under every table-name spelling in
      `GraphSchema.tighten_graph_id_column` (`iris_vector_graph/schema.py:426`)
      and report each writer found (FR-004)

### Phase gate

- [X] T023 [US1] Run `tests/e2e/test_230_scope_isolation.py` live and the US1
      unit tests; both must pass (SC-001, SC-002, SC-003). Recompile `EdgeScan.cls`
      into the container and run the adjacency smoke probe

  **Measured 2026-09-21** against `ivg-iris-enterprise` (up 29h, healthy, 31972):

  ```text
  tcp-deploy: 53 classes deployed and compiled
  tests/e2e/test_230_scope_isolation.py ...                 3 passed in 8.86s
  US1 unit suite (7 files)                                 92 passed in 5.26s
  adjacency smoke probe: 2 graphs, shared node ID           passed
  ```

  The smoke probe logged `BuildNKGRust returned error (ArnoAccel DLL not loaded),
  falling back to ObjectScript` and then passed — the callout library is loaded by
  `enterprise-container.sh up`, not by a probe run on its own, and the ObjectScript
  path is what the assertion is about

---

## Phase 4: User Story 2 — Vector search is scoped on every leg (P1)

**Goal**: dense, sparse, fused and edge-level retrieval each return one graph's
rows, and a fused result is demonstrably fused.

**Independent test**: two graphs hold the same `(s, p, o)` triple with different
edge vectors and the same document text; each graph's four search paths return
only its own rows; a fused search returns at least one row carrying both legs'
contributions.

**Breaking**: `Graph_KG.docs` re-keyed; `kg_EdgeEmbeddings` replaced by routes.

### Tests first

- [X] T024 [P] [US2] Create `tests/unit/test_230_docs_rekey.py` asserting the
      `Graph_KG.docs` DDL in `iris_vector_graph/schema.py:142` carries
      `graph_id VARCHAR NOT NULL DEFAULT ''` with an index, and that `id` is
      documented and constrained as a node ID
- [X] T025 [P] [US2] Create `tests/unit/test_230_rrf_fuse_scope.py` asserting the
      `kg_RRF_FUSE` body (`iris_vector_graph/schema.py:1184-1223`) restricts the
      text leg by `:graphId` and joins both legs on `(graph_id, node_id)` — the
      comment at `:1219-1223` currently states the parameter never reaches that
      leg
- [X] T026 [P] [US2] Create `tests/unit/test_230_edge_route_naming.py` asserting
      edge-embedding routes resolve through `iris_vector_graph/routing.py` per
      `(graph_id, model_key)` with the same hash-stability and identifier-length
      guarantees spec 227's `test_227_route_naming.py` asserts for nodes
- [X] T027 [P] [US2] Create `tests/e2e/test_230_retrieval_scope.py::test_edge_vectors_per_graph_and_model`
      — one entity holding edge vectors from two models at two widths in two
      graphs; each graph's edge search returns only its own; the routed tables
      are distinct (SC-004)
- [X] T028 [P] [US2] Add
      `tests/e2e/test_230_retrieval_scope.py::test_fused_search_is_scoped_and_fused`
      — a scoped fused search returns zero rows sourced from another graph, and
      at least one result row carries a contribution from both legs (SC-005)
- [X] T029 [P] [US2] Add
      `tests/e2e/test_230_retrieval_scope.py::test_hybrid_bm25_and_ivf_legs_scoped`
      — neither leg returns a row from another graph (FR-009)
- [X] T030 [P] [US2] Create `tests/unit/test_230_docs_migration_bookkeeping.py`
      asserting every pre-migration `docs` row is accounted for as placed or
      quarantined, none deleted and none placed by guess, and that running the
      step twice leaves the same state (FR-018, FR-020)

### Implementation

- [X] T031 [US2] Add `graph_id` and its index to the `Graph_KG.docs` DDL in
      `iris_vector_graph/schema.py:142-147`, and re-key `id` to a node ID
      (FR-007)
- [X] T032 [US2] Restrict the text leg by `:graphId` and join both legs on
      `(graph_id, node_id)` in the `kg_RRF_FUSE` body
      (`iris_vector_graph/schema.py:1184-1223`); delete the comment at
      `:1219-1223` that documented the leak (FR-008)
- [X] T033 [US2] Honour the graph on the BM25 and IVF legs of hybrid search
      (`iris_vector_graph/_engine/vector.py`, `iris_vector_graph/fusion.py`)
      (FR-009)
- [X] T034 [US2] Register edge-embedding routes in
      `iris_vector_graph/routing.py` per `(graph_id, model_key)`, reusing the
      node-route naming, registry and width-check paths (FR-006)
- [X] T035 [US2] Route the edge-embedding writers and readers through the
      registry: `iris_vector_graph/_engine/embeddings.py:1129`, `:1210`, `:1221`
      and `iris_vector_graph/_engine/vector.py:248` (FR-006)
- [X] T036 [US2] Update `iris_vector_graph/_engine/admin.py:241` so the edge
      embedding count sums the routed tables instead of reading one table name
- [X] T037 [US2] Update the edge-embedding note in
      `iris_vector_graph/migrations/graph_scoped_embeddings.py:48`, which states
      `kg_EdgeEmbeddings` is deliberately absent because it is keyed
      `(s, p, o_id)` — that exemption ends here
- [X] T038 [US2] Add the `docs` re-key and the edge-vector placement to
      `iris_vector_graph/migrations/` as idempotent steps that place or
      quarantine every row, delete none and guess none (FR-018, FR-019, FR-020)

### Phase gate

- [X] T039 [US2] Run `tests/e2e/test_230_retrieval_scope.py` live plus the US2
      unit tests (SC-004, SC-005, SC-007)
- [X] T040 [US2] Principle VII gate: run `CALL ivg.retrieve(...)` and a
      label-filtered `MATCH` end to end on the server over the re-keyed `docs`,
      confirming the translator's SQL still executes

---

## Phase 5: User Story 3 — An erase leaves nothing behind (P2)

**Goal**: no surviving state a later read can reach.

**Independent test**: after erasing graph A, none of `^KG("prop")`,
`^KG("label")`, `^KG("deg2p")` holds an entry for graph A, and every entry for
graph B is intact.

**Breaking**: the three subscripts gain a graph subscript and are rebuilt.

### Tests first

- [X] T041 [P] [US3] Create `tests/unit/test_230_kg_subscript_layout.py`
      asserting every reader and writer of `^KG("prop")`, `^KG("label")` and
      `^KG("deg2p")` addresses the graph subscript — a grep-backed gate, so a
      site left on the flat layout fails the suite
- [X] T042 [P] [US3] Create `tests/e2e/test_230_erase_residue.py::test_erase_one_graph_spares_the_other`
      — two graphs with properties, labels and two-hop degrees; erase graph A;
      graph B's entries in all three are byte-identical to a pre-erase snapshot
      (SC-006)
- [X] T043 [P] [US3] Add
      `tests/e2e/test_230_erase_residue.py::test_erase_all_leaves_no_node_data`
      — after `EraseAll` reports the database empty, `^KG` holds no node data
      under any subscript (SC-006). This is the case that reported 32 and left
      `^KG("deg2p")` holding the previous ring
- [X] T044 [P] [US3] Add to `tests/unit/test_230_docs_migration_bookkeeping.py`
      a test that the `^KG` rebuild step is idempotent and derives every entry
      from graph-scoped SQL rows, never inferring a graph (FR-011, FR-020)

### Implementation

- [X] T045 [US3] Add the graph subscript to `^KG("prop", graphId, ...)`,
      `^KG("label", graphId, ...)` and `^KG("deg2p", graphId, ...)` in every
      ObjectScript writer and reader — `iris_src/src/Graph/KG/` (FR-010)
- [X] T046 [US3] Make the Python side address the new layout wherever it reads or
      kills those subscripts, including `iris_vector_graph/_engine/` and the
      `_call_classmethod` bridge sites
- [X] T047 [US3] Rewrite the per-graph erase in
      `iris_src/src/Graph/KG/Eraser.cls:239`, `:249` to delete only the erased
      graph's entries, and delete the comment at `:59-65` that documented the
      graph-blindness (FR-012)
- [X] T048 [US3] Make `EraseAll` (`Eraser.cls:399-400`) clear every subscript it
      claims to, and make its report reflect what it actually removed (FR-012)
- [X] T049 [US3] Add the drop-and-rebuild step to
      `iris_vector_graph/migrations/`: drop the three flat subscripts, rebuild
      from graph-scoped SQL rows, report counts per graph (FR-011)

### Phase gate

- [X] T050 [US3] Recompile the edited `.cls` files into the container, run
      `tests/e2e/test_230_erase_residue.py` live plus the US3 unit tests
      (SC-006), and re-run the Gate 3 adjacency smoke probe per graph

  **Measured 2026-09-21** against `ivg-iris-enterprise` (up 32h, healthy, 31972):

  ```text
  tcp-deploy: 53 classes deployed and compiled
  tests/e2e/test_230_erase_residue.py ...                   3 passed in 7.55s
  test_230_docs_migration_bookkeeping.py +
    test_230_kg_subscript_layout.py                        34 passed in 0.16s
  adjacency smoke probe: 2 graphs, shared node ID           passed
  ```

  The subscript gate (T041) failed five sites on its first run; all five were
  correct ObjectScript and the gate was wrong — it scanned from the comma
  separating the store name from the graph key, and it counted a docstring naming
  `^KG("deg2p_exact_merged")` as a reference. Both were fixed in the gate, not in
  the code. `migration_fakes_230.py` also gained subscript canonicalization: IRIS
  stores `^KG("prop", 0, …)` and `^KG("prop", "0", …)` as the same node, and
  `nextSubscript` hands a subscript back as a string, so a fake that kept them
  apart failed a correct walk over the default graph and would have passed one
  that only ever visited named graphs.

---

## Phase 6: User Story 4 — Every caller can name a graph, and every report is honest (P2)

**Goal**: each previously graph-blind entry point accepts a graph; each reported
number is measured.

**Independent test**: each entry point scopes to the graph it is given and to the
default graph when given none; `Build2HopExactStats` returns a count; a bare
`ivg.retrieve` executes through GraphQL.

### Tests first

- [X] T051 [P] [US4] Create `tests/unit/test_230_arno_key_shapes.py` asserting
      `execute_wcc` (`iris_vector_graph/stores/iris_sql_store.py:1044`),
      `execute_cdlp` (`:1062`), `execute_subgraph` (`:1082`) and
      `_scored_node_rows` (`:104`) read the keys Arno actually returns, and
      **raise** on an unrecognised shape rather than returning plausible output
      (FR-017). Unit-only: pure Python dispatch, no server behaviour
- [X] T052 [P] [US4] Create `tests/unit/test_230_graphql_contract.py` asserting
      the published contract names `stats` (the shipped spelling, not
      `graphStats`) and marks the absent Subscription root as unimplemented
      (FR-023). Unit-only
- [X] T053 [P] [US4] Create `tests/e2e/test_230_callers_and_reports.py::test_graph_blind_callers_scope`
      — `iris_vector_graph/_engine/vector.py`'s search entry point, the
      `iris_vector_graph/operators.py` facade (`:14-21`) and the third
      graph-blind path each scope to the graph given and to the default graph
      when given none (FR-013)
- [X] T054 [P] [US4] Add
      `tests/e2e/test_230_callers_and_reports.py::test_expected_dimension_reads_the_route`
      — with a routed table narrower and wider than
      `Graph_KG.kg_NodeEmbeddings`, `getExpectedDimension` reports the width of
      the route the write will land in, not the hardcoded table's (FR-014)
- [X] T055 [P] [US4] Add
      `tests/e2e/test_230_callers_and_reports.py::test_build_2hop_exact_stats_returns_a_count`
      — a merged two-hop read with rows returns a non-zero count, not
      `exact = 0` (SC-010)
- [X] T056 [P] [US4] Add
      `tests/e2e/test_230_callers_and_reports.py::test_bare_retrieve_through_graphql`
      — `CALL ivg.retrieve('text', 5)` through the GraphQL endpoint executes
      rather than failing with `SQLCODE -280` (SC-010)

### Implementation

- [X] T057 [US4] Add a `graph` parameter, defaulting to the default graph, to
      the `_engine/vector.py` search entry point, the `operators.py` facade
      (`kg_KNN_VEC`, `kg_TXT`, `kg_RRF_FUSE`, `:14-21`) and the third
      graph-blind path (FR-013)
- [X] T058 [US4] Keep `iris_vector_graph/store_protocol.py` and
      `MockGraphStore` in step with the new signatures in the same commit
      (Spec-Hygiene Gate 4)
- [X] T059 [US4] Make `getExpectedDimension` read the route's width in
      `iris_src/src/Graph/KG/PyOps.cls:12-15` (`getVectorTable` currently
      returns the literal `"Graph_KG.kg_NodeEmbeddings"`) and at its Python
      caller in `iris_vector_graph/schema.py` (FR-014)
- [X] T060 [US4] Fix `Build2HopExactStats` in
      `iris_src/src/Graph/KG/TraversalBuild.cls:280-301` so a merged read
      returns its count, and correct the header comments at `:2` and `:51` that
      still describe the pre-214 flat layout (FR-015)
- [X] T061 [US4] Pass `engine=` to `translate_to_sql` at
      `api/gql/schema.py:137` so the vector arm can obtain a query vector
      (FR-016)
- [X] T062 [US4] Fix the three Arno result readers and `_scored_node_rows` in
      `iris_vector_graph/stores/iris_sql_store.py` to read Arno's actual keys
      and raise on an unrecognised shape (FR-017)
- [X] T063 [US4] Correct the published GraphQL contract: `stats`, and the
      Subscription root marked unimplemented (FR-023)

### Phase gate

- [X] T064 [US4] Recompile `PyOps.cls` and `TraversalBuild.cls`, run
      `tests/e2e/test_230_callers_and_reports.py` live plus the US4 unit tests
      (SC-010)

---

## Phase 7: User Story 5 — the migration, and the record (part 2)

**Goal**: a populated 3.2.0 or 227-era installation upgrades with nothing lost
and nothing guessed, and `KNOWN_ISSUES.md` tells the truth about what shipped.

### Tests first

- [X] T065 [P] [US5] Create `tests/e2e/test_230_migration.py::test_full_migration_is_idempotent`
      — run the whole 3.2.0 → 4.0.0 migration twice against a populated scratch
      namespace and compare state; the second run must change nothing (SC-008)
- [X] T066 [P] [US5] Add
      `tests/e2e/test_230_migration.py::test_every_row_is_placed_or_quarantined`
      — 100% of pre-migration `docs` rows and edge vectors accounted for, zero
      deleted, zero placed by guess (SC-007)

### Implementation

- [X] T067 [US5] Sequence spec 230's three migration steps with spec 227's in
      `iris_vector_graph/migrations/`, so one call performs the whole 4.0.0
      upgrade and reports per step
- [X] T068 [US5] Grow `docs/migration/v4.0.0.md` with the three new breaking
      changes: the `docs` re-key, the `kg_EdgeEmbeddings` routing, and the three
      `^KG` subscripts — each with what breaks, what to run, and how to resolve
      a quarantined row
- [X] T069 [US5] Update `docs/architecture/ACTUAL_SCHEMA.md` for the re-keyed
      `docs`, the routed edge tables, and the graph-scoped `^KG` subscripts
- [X] T070 [US5] Strike through every `docs/KNOWN_ISSUES.md` entry this spec
      closes, recording the fix; strike the stale `conftest.py` entry at `:155`
      whose first half the tree already fixed and whose second half T008 closes
      (SC-012)
- [X] T071 [US5] Confirm every declined entry still carries its workaround:
      the twelve documented limitations and every environmental entry (IRIS
      build defects, driver segfaults, container facts) stay (SC-012)

### Phase gate

- [X] T072 [US5] Run `tests/e2e/test_230_migration.py` live (SC-007, SC-008)

---

## Phase 7b: What the rehearsal found

**Goal**: five defects that only a real 3.2.0 install exposes — the fixture
cannot reach any of them — are fixed test-first before the tag. Numbered after
the release gate so no existing task ID moves; they run before Phase 8. Each of
the last two was found by re-running the rehearsal after the previous one was
fixed, and the fifth was created by the fourth's fix: that is the argument for
re-running it after every one of them.

Each one is the same shape: the 4.0.0 package meets a namespace built by 3.2.0,
and an ordering nobody chose turns a warning into data loss.

### Tests first

- [X] T078 [P] Create `tests/unit/test_230_rdf_edges_rescue.py` — v3.2.0's
      `Graph.KG.Edge` is `[ Final, DdlAllowed, SqlTableName = rdf_edges ]`, so
      deleting the class destroys the extent. Assert the rows are staged before
      the delete, restored after the DDL rebuild, placed or quarantined when
      4.0.0's composite FK rejects them (SQLCODE -121), never deleted, and that
      a failed restore is raised rather than swallowed
- [X] T079 [P] Create `tests/unit/test_230_rekey_compile_order.py` —
      `initialize_schema` deploys the ObjectScript layer before the 227 re-key
      gives `rdf_labels` and `rdf_props` their `graph_id`, so
      `Graph.KG.TraversalBuild` compiles with no methods (`Field 'GRAPH_ID' not
      found in the applicable tables`) and the rebuild fails `ERROR #5123` —
      after the kill. Assert the package is recompiled before any `Kill`, that a
      missing entry point refuses first and names `Class::Method`, and that a dry
      run does both
- [X] T080 [P] Create `tests/unit/test_230_docs_index_deferral.py` —
      `idx_docs_graph` against a `docs` table with no `graph_id` yet answers
      SQLCODE -31 and surfaces as `Schema setup warning:`, which reads like a
      broken install. Assert the statement is skipped by shape and the log names
      `upgrade_to_4_0_0`, matching the `kg_KNN_VEC deferred:` precedent

### Implementation

- [X] T081 Rescue a class-owned `rdf_edges` in `iris_vector_graph/schema.py`:
      stage to `rdf_edges__ivg400rescue`, rebuild from DDL, restore, quarantine
      what the composite FK rejects in `rdf_edges__ivg400unplaced`, and re-raise
      `RdfEdgesRescueError` past `initialize_schema`'s best-effort deploy handler
      in `iris_vector_graph/_engine/schema.py` (T079's failure was silent)
- [X] T082 Add `REBUILD_PACKAGE`, `_recompile_rebuild_classes` and
      `_require_rebuild_entry_points` to
      `iris_vector_graph/migrations/kg_node_stores.py`, called from
      `rekey_kg_node_stores` after the column check and before the drop count —
      so the refusal lands with the `^KG` tree still whole
- [X] T083 Add `_docs_awaits_graph_column` and the pre-loop skip to
      `initialize_schema` in `iris_vector_graph/_engine/schema.py`, deciding by
      the column's absence before the statement is issued
- [X] T084 Document all three for operators in `docs/migration/v4.0.0.md` and
      `docs/KNOWN_ISSUES.md`: the `rdf_edges__ivg400rescue` /
      `rdf_edges__ivg400unplaced` tables and how to resolve them, the recompile
      refusal and what to check when it fires, the `idx_docs_graph` deferral, and
      that the committed `ivg-3.2.0.zip` fixture cannot reproduce a class-owned
      `rdf_edges` — so a rehearsal against a real 3.2.0 install stays the proof

### The fourth defect — the rescue that could not rebuild

The rescue from T081 ran on the real install and still lost the table: staging
worked, the class went, and `CREATE TABLE Graph_KG.rdf_edges` was refused with
SQLCODE -314 because its two foreign keys reference `nodes (graph_id, node_id)`
and v3.2.0's `nodes` carries `UNIQUE (node_id)` alone. The composite key arrives
in the embeddings migration's `_rekey_children`, which runs after
`initialize_schema` deleted the class. The -314 was an ordinary
`ProgrammingError`, so the best-effort handler logged it at DEBUG and
`initialize_schema` reported `tables_created: True` over a namespace with no
edge table.

- [X] T086 [P] Extend `tests/unit/test_230_rdf_edges_rescue.py` — a `fail_on`
      cursor that refuses a statement the way IRIS refuses it. Assert
      `uq_nodes_graph_node` is added before the table is rebuilt and is the
      composite the foreign keys reference, that an install which already has the
      key still restores, that any failure in the restore raises
      `RdfEdgesRescueError` with the staging table named and the original error as
      its cause, and that deploy lets that error through
- [X] T087 [P] Extend `tests/unit/test_230_rekey_compile_order.py` with
      `absent_tables` support in `tests/unit/migration_fakes_230.py` — a table
      that does not exist and a table missing a column both answer 0 from
      `INFORMATION_SCHEMA.COLUMNS`. Assert an absent source is reported as absent,
      that a present-but-unscoped one still names the column, and that both say
      nothing has been dropped
- [X] T088 In `iris_vector_graph/schema.py`, add `uq_nodes_graph_node` before
      `RDF_EDGES_DDL` is issued (tolerating a duplicate) and wrap every restore
      failure in `RdfEdgesRescueError`, keeping the staging table
- [X] T089 In `iris_vector_graph/migrations/kg_node_stores.py`, probe
      `INFORMATION_SCHEMA.TABLES` in `_require_scoped_sources` and refuse an
      absent source by name, pointing at `rdf_edges__ivg400rescue`
- [X] T090 Document the fourth defect in `docs/migration/v4.0.0.md` and
      `docs/KNOWN_ISSUES.md`: what a namespace with no `rdf_edges` looks like,
      where its rows are, and that both symptoms are now impossible by
      construction

### The fifth defect — the key the fourth fix added

T088's rescue adds `uq_nodes_graph_node` so the rebuilt table can declare its
foreign keys, which means every real upgrade now reaches the embeddings
migration's `_rekey_children` with that key already in place. IRIS refuses the
second `ADD CONSTRAINT` by the index name it derives from the constraint —
`SQLCODE -400`, `ERROR #5067: Index name conflict: uqnodesgraphnode` — and
`_tolerate`'s needle list matched none of that text, so `upgrade_to_4_0_0`
aborted with `rdf_labels` still unscoped and the `^KG` re-key never reached. A
fix that makes a later step's precondition true has to be carried through to
that step.

- [X] T091 [P] Add `tests/unit/test_230_rekey_index_conflict.py` — a `fail_on`
      cursor raising the measured -400/#5067 text. Assert `_tolerate` reports the
      statement as already done, that it actually attempted it, that a statement
      which succeeds still reports that it took effect, and that an unrelated
      fatal -400 still raises
- [X] T092 Add the index-name conflict to `_ALREADY_DONE` in
      `iris_vector_graph/migrations/graph_scoped_embeddings.py`, naming which
      earlier step creates the key
- [X] T093 Document the fifth defect in `docs/migration/v4.0.0.md` and
      `docs/KNOWN_ISSUES.md`

### The sixth defect — the compile that deletes an index's generated class

Found by the T074 gate: every text leg on an upgraded install answered
`SQLCODE -149` … `<CLASS DOES NOT EXIST> idxdocstextifindEmbedded+2^Graph.KG.docsivg400.1`.
`%FIND search_index(...)` reaches an iFind index through a class the compiler
*generates* while compiling the index's owner, and a second
`CompilePackage("Graph.KG", "ck-d")` deletes that compiled helper without writing
a new one, because the owner is already up to date. Measured pass by pass:
pass 1 generates it, pass 2 removes it. The index definition survives, so nothing
reports a problem — and `kg_TXT` then falls back to `LIKE`, so the leg keeps
answering with different semantics. Two compiles is the normal case: the deploy
in `initialize_schema` plus the `^KG` re-key's recompile, or a `LoadDir` deploy
on its own (FR-030, SC-016).

- [X] T094 [P] Add `tests/unit/test_230_ifind_helper_repair.py` — a fake cursor
      answering the detection query and the per-owner re-check. Assert the
      **owner** is what gets compiled and not the package, that every broken index
      is repaired rather than the first, that a healthy one is left alone, that
      the re-read is the verdict and not the compiler's return value, that a
      refused detection query reports nothing instead of raising, and that the
      compile is ordered through the **connection** — a live DB-API cursor carries
      no reference to one, so `createIRIS` rejects it
- [X] T095 [P] Extend the same file with `kg_TXT`'s two fallbacks: `-151`/`-359`
      report the `LIKE` fallback, `-149` names the repair
- [X] T096 Add `repair_ifind_helpers` to `iris_vector_graph/schema.py` — one
      `$SYSTEM.OBJ.Compile(owner, "ck-d")` per index left without a helper,
      returning `{index: searchable}` and never raising
- [X] T097 Call it from `initialize_schema` (`iris_vector_graph/_engine/schema.py`,
      after the ObjectScript deploy) with an `ifind_indexes` status key and a
      warning naming any index still unsearchable, and from
      `rekey_kg_node_stores` (`iris_vector_graph/migrations/kg_node_stores.py`)
      right after its own `CompilePackage` — in a dry run too, because the dry run
      does the same compile
- [X] T098 Distinguish the two failures in `iris_vector_graph/_engine/vector.py`'s
      `kg_TXT` fallback: a `-149`/`<CLASS DOES NOT EXIST>` warning names the
      repair instead of calling the index "unavailable"
- [X] T099 Add `tests/e2e/test_230_ifind_helper_repair_e2e.py` — break both
      indexes with two `CompilePackage` calls, assert the helper class is gone
      while `%Dictionary.CompiledIndex` still lists the index, assert the query
      fails at Open, repair, and assert both legs answer again; idempotent on a
      second repair — 7 passed against `ivg-iris-enterprise`
- [X] T100 Document the sixth defect in `docs/migration/v4.0.0.md` and
      `docs/KNOWN_ISSUES.md`

### The seventh and eighth defects — a traversal that answered a different question

Also found by the T074 gate, in the same failure cluster, and both on the default
graph with Arno loaded — the configuration a single-tenant install runs.

`Graph.KG.NKGAccel.BFSJson` takes `(srcId, preds, maxHops, maxResults)`: no
direction, and it walks `^NKG` outbound. `_select_bfs_strategy` chose it for every
default-graph BFS, so an undirected or inbound variable-length pattern answered
with the source's *successors* — real edges pointing the wrong way, nothing
reported. Probed live: `Graph.KG.TraversalBFS.BFSFastJson` answers `out`, `in` and
`both` correctly on the same rows, so only the adapter choice was wrong. The same
shape as spec 227's `graph` fix, and the ID-bound route in
`_execute_var_length_cypher` already had the `direction == "out"` guard the store
lacked (FR-031, SC-017).

Separately, a source bound by a property (`x.id = $id`) is answered by
`_execute_var_length_labeled` / `_execute_var_length_labeled_path_funcs`, neither
of which read the translated statement's row cap, so `LIMIT 5` over a
twenty-neighbour hub returned twenty rows (FR-032, SC-018).

- [X] T102 [P] Add `tests/unit/test_230_bfs_direction_and_limit.py` — assert an
      outbound BFS still takes the accelerator and an omitted direction means
      outbound, that `in`/`inbound`/`both` do not, that `execute_bfs` threads the
      direction into the selection, that one reader handles all three spellings of
      the row cap, that the labeled route's rows are capped, that an uncapped query
      returns everything, and that an `ORDER BY` is logged rather than truncated —
      15 failed / 1 passed before the fix, 16 passed after
- [X] T103 Give `_select_bfs_strategy` a `direction` parameter in
      `iris_vector_graph/stores/iris_sql_store.py`, return
      `_ObjectScriptBfsAdapter` for anything other than `out`/`outbound`, thread
      `direction=direction` from `execute_bfs`, and record in `_ArnoBfsAdapter`'s
      docstring why it only ever sees the default graph and an outbound walk
- [X] T104 Add `_extract_sql_row_limit` to `iris_vector_graph/_engine/query.py` as
      the one reader of `FETCH FIRST` / `SELECT TOP` / `LIMIT`, collapse the two
      duplicated inline readers onto it, and apply it through a new
      `_apply_sql_row_limit` at the labeled hand-off in `_route_var_length` —
      skipped and warned on an `ORDER BY`, because these routes carry no sort
- [X] T105 Add `tests/e2e/test_230_bfs_direction_and_limit_e2e.py` — a hub with one
      outbound and one inbound neighbour asserting all three directions live, the
      seam declining the accelerator where Arno is loaded, and a property-bound
      `LIMIT 5` over a twenty-one-neighbour hub; fails rather than skips under
      `SKIP_IRIS_TESTS=true` — 6 passed against `ivg-iris-enterprise`
- [X] T106 Re-run the cluster that found them: `TestUndirectedBFSE2E` plus
      `tests/unit/test_bfs_arno.py` — 13 passed, from 4 failed / 1 passed
- [X] T107 Document both defects in `docs/KNOWN_ISSUES.md`

### The ninth and tenth defects — an untuned table and a failed INSERT as an upsert

Found by T074, chasing `test_bulk_ingest_throughput_10k` at 20 edges/s. Two
independent causes, both measured before either was fixed.

- [X] T108 [P] Add `tests/unit/test_230_tune_tables.py` — `GraphSchema.tune_tables`
      tunes every core table, reports a table this install lacks as False without
      stopping the rest, honours an explicit `tables=`/`schema=`, and passes an
      already-qualified name through — 4 passed
- [X] T109 [P] Add `tests/unit/test_230_tune_after_migration.py` — `upgrade_to_4_0_0`
      tunes `nodes`, `rdf_edges`, `rdf_labels` and `rdf_props` and reports them in
      `UpgradeReport.tuned`; a dry run tunes nothing; `schema="Scratch_KG"` tunes
      there and not in `Graph_KG` — 3 passed
- [X] T110 Add `GraphSchema.tune_tables` and `TUNABLE_TABLES` to
      `iris_vector_graph/schema.py`, call it from `initialize_schema`
      (`iris_vector_graph/_engine/schema.py`, reported as `status["tuned"]`) and
      from `upgrade_to_4_0_0` after its steps (FR-033)
- [X] T111 Add `tests/e2e/test_230_tune_tables_e2e.py` — `initialize_schema`
      reports the four core tables tuned; the graph-scoped lookup on real `nodes`
      plans as an index-map read with no `is not tuned` warning; a scratch table
      announces itself untuned before `tune_tables` and not after — 3 passed
      (12.36s). A clear-then-expect-a-scan test would assert against IRIS rather
      than against this fix: `ClearTableStats` leaves the plan and its cost
      unchanged, and so do `SetFieldSelectivity` and `SetExtentSize`
- [X] T112 Add `tests/e2e/test_230_bulk_ingest_upsert.py` as the red baseline —
      300 chained edges, a re-ingest of the same batch, `graph_id = ''` on every
      endpoint, and `BulkIngestNodesSQL` twice over 200 nodes with labels and
      properties. Red at 28 edges/s fresh and 9 on the re-ingest (68.14s)
- [X] T113 Add `Graph.KG.EdgeScan.RegisterDefaultNode` (seen-set, then an
      existence check, then the insert, -119 tolerated only as a race fallback)
      and rewrite `BulkIngestEdgesSQL` to use it for both endpoints and to ask for
      the edge row before inserting it (FR-034)
- [X] T114 Give `BulkIngestNodesSQL` the same treatment, and name `graph_id` as
      `''` on its `rdf_labels` and `rdf_props` writes — `INSERT OR UPDATE` for a
      property, so a re-ingest carrying a changed value updates it instead of
      failing on `pk_props` (FR-034, FR-035)
- [X] T115 Deploy `EdgeScan.cls` to `ivg-iris-enterprise` over **TCP** (the
      HealthShare image splits the TCP and irispython dictionaries) and re-run
      T112 — 4 passed (9.36s), from 2 failed / 2 passed
- [X] T116 Re-measure `tests/e2e/test_stress_ingest.py` — 27 passed, from 1
      failed. `test_bulk_ingest_throughput_10k` went 20 → 6,426 edges/s at its own
      `batch_size = 50000`, which put all 10,000 edges in one transaction: the
      worst point on a curve that runs 13,803 edges/s at 250 rows per transaction
      and 6,426 at 10,000. The chunk size is the caller's, so the test now chunks
      at 500 and records the curve it measured
- [X] T117 Document both defects in `docs/KNOWN_ISSUES.md` and the operational
      facts in `docs/OPERATIONS.md`

### The eleventh through fifteenth defects — the last of the T074 triage

Five defects behind the last five T074 failures. Four are in the tests
themselves, which is the point: each one was asserting something the product
does not promise, so the red was reporting the test's belief rather than a
regression. The fifth is a real API removal that never reached the changelog.

- [X] T118 `RETURN` column order is not preserved across `CALL { ... }`.
      `_subquery_correlated_scalar` appends its projection
      (`iris_vector_graph/cypher/translator.py:6050`) while the `CALL` clause is
      being translated, before the outer `RETURN` is read, so
      `RETURN p.node_id, deg` answers `['deg', 'p.node_id']`. Reordering
      afterwards has to carry the subquery's bound parameters with it — IRIS
      parameter position follows the `?`'s position in the SQL text — so it is an
      assembly change, not a swap. Documented under the release bar's "document
      the rest" and pinned by `tests/unit/test_230_call_subquery_column_order.py`
      (3 passed) so a future fix is deliberate. Nothing is dropped or renamed and
      `column_name_map` still reports `p_node_id` as `p.node_id`
- [X] T119 `tests/e2e/test_subquery_call_e2e.py` asserted on `p.id` and on a
      column named `p_id`. `id` is an absent property (identity is `node_id`,
      already a recorded 4.0.0 breaking change) and the column is `p.node_id`.
      Also qualified `_cleanup`'s read as `Graph_KG.nodes`: unqualified `nodes`
      resolves against the `SQLUser` compatibility view `initialize_schema`
      creates, which projects `(node_id, created_at)` and no `graph_id`, so it
      answers one row per graph for a node ID spec 227 now allows in several —
      5 passed
- [X] T120 `tests/e2e/test_fraud_demo.py` made the same `n.id` mistake in three
      places, one of which failed outright on a namespace that does hold nodes.
      Its `{id: $id}` map key stays: on the variable-length route that key is how
      the source node is named (`iris_vector_graph/_engine/query.py:523`),
      unrelated to the absent property
- [X] T121 `delete_node` leaves the engine flagged dirty on purpose — it removes
      edge rows from SQL without maintaining `^KG`/`^NKG`, so `_route_var_length`
      raises `IndexNotSyncedError` until `sync()`. With a module-scoped engine
      fixture one `delete_node` poisoned every later variable-length test in
      `test_fraud_demo.py`. Fixed at the source with `engine.sync()`, not by
      loosening the guard — 10 passed, 1 skipped
- [X] T122 `embed_nodes(where=...)` was removed without a changelog entry. The
      raw SQL fragment was deprecated in 2.18.0 in favour of the typed selection
      `EmbedSelector` builds; the stale test asserted a `DeprecationWarning` and
      got `TypeError`. Recorded as a 4.0.0 breaking change in `CHANGELOG.md` and
      the test now pins the `TypeError` — 20 passed, 4 skipped
- [X] T123 Container guards tested existence, not state. `docker inspect <name>`
      exits 0 for a stopped container, so `test_embedded_wgproto_e2e.py`'s
      community class ran its bodies and failed with Docker's own
      `container ... is not running` — `ivg-iris` exists here and is deliberately
      kept down, because `MaxServerConn=1` makes it unusable for the suite. Added
      `requires_running_container` to `tests/conftest.py` on top of the
      `docker_container_state` primitive already there, unit-tested first in
      `tests/unit/test_230_requires_running_container.py` (7 passed), then
      switched `test_embedded_wgproto_e2e.py` and the identical latent guard at
      `test_execution_contexts_new.py` onto it — 20 passed, 37 skipped, from
      2 failed

### The integration-suite triage — four clusters, two of them real defects

Twenty failures in `tests/integration`, sorted into clusters by cause. Two
clusters were stale expectations, two were defects the suite had never been in a
position to see: the snapshot plan had drifted away from the inventory it is
supposed to mirror, and the relationship-`MERGE` guard was appended to a
statement shape nobody had run through it.

- [X] T124 Cluster A — five Cypher expectations that predated 4.0.0's return
      shapes, in `tests/integration/test_cypher_rd.py`,
      `test_cypher_single_type.py` and `test_cypher_untyped.py`. Returning a
      relationship variable answers relationship JSON (`{"type": …, "props": …}`)
      and `type(r)` answers the bare predicate; an un-aliased projection gets a
      SQL-safe alias with the punctuation flattened (`count(t)` → `count_t_`),
      which is what the fixture reports because it runs the statement itself
      rather than through `engine.execute_cypher`, where
      `column_name_map` (`iris_vector_graph/_engine/query.py:473-476`) maps it
      back to the Cypher text — 11 passed, from 5 failed / 6 passed
- [X] T125 Cluster D — **a restore lost the BM25 corpus and the two-hop counts
      while reporting success.** `Graph_KG.docs` and `^KG("deg2p")` /
      `^KG("deg2p_exact")` were in `Graph.KG.GraphStores`' inventory and in no
      snapshot plan, and `kg_export_subscripts()` derives the walked `^KG`
      subtrees from the plan, so nothing exported them. Added all three to
      `STORE_PLAN`, `docs` to `SQL_TABLES_EXPORT` and `RESTORE_TABLE_ORDER`
      (a `STORE_PLAN` entry is sufficient for a global and not for a table), and
      `^KG("deg2p_exact_merged")` to `DERIVED_REASONS` — `^NKG`'s interning
      carries no graph, so its counts cannot be attributed to one. Round trips
      pinned by two new tests in `tests/integration/test_snapshot_inventory.py`.
      `UNSCOPED` in `tests/integration/test_verify_graph.py` had gone stale the
      same way and is now `["Graph_KG.rdf_reifications"]` alone — 28 passed,
      1 skipped
- [X] T126 Cluster E — the fresh-vs-migrated catalog comparison was failing on
      auto-projected `<Class>_Extent` class queries, i.e. on the one name the
      migration's rename deliberately does not move. `_procedures` now excludes
      them and `test_every_compared_table_resolves_a_class_on_both_installs`
      asserts the property readers actually depend on: both installs resolve a
      class for every compared table, through `%Dictionary.CompiledClass` rather
      than from the table name. Documented in `docs/KNOWN_ISSUES.md` — 25 passed,
      from 1 failed / 23 passed
- [X] T127 Cluster F — **`MATCH (a), (b) MERGE (a)-[:R]->(b)` could not be
      prepared.** That shape inserts through `SELECT _ge.c1, … FROM (…) AS _ge`,
      whose outer SELECT carries no WHERE; the rewrite looked for `" WHERE "`
      anywhere after the `INSERT INTO`, found the derived table's own, and
      appended a bare `AND` to a finished statement
      (`SQLCODE -25 Input encountered after end of query`). The guard could not
      have named `n0`/`n2` either — those aliases do not reach outside the
      derived table — so it now reads `_ge.c1`/`_ge.c3`, and the WHERE test is
      parenthesis-depth-aware (`_has_outer_where`) so a CTE's or a subquery's
      WHERE is no longer mistaken for the statement's own. Unit tests first in
      `tests/unit/test_merge_relationship_inline_nodes.py` (8 passed), then
      `tests/integration/test_merge_relationship_idempotency.py` — 4 passed, from
      1 failed / 3 passed
- [X] T128 The gate run's own failure — **the dimension-literal scan cannot read
      prose.** `test_no_module_carries_its_own_dimension_literal` skipped `#`
      comments but not docstrings, so `_diagnose_vector_write`'s docstring, which
      explains the defect it diagnoses by naming an engine "built with
      `embedding_dimension=128`", was reported as a fifth hardcoded default. A
      docstring cannot carry a default for the same reason a comment cannot. The
      scan is now `ast`-based: `_docstring_lines` collects the line ranges of bare
      string expressions (module, class and function docstrings) and nothing else,
      so a string that sits inside an expression — a dict key next to a real
      literal — stays in scope. Four tests for the scanner itself first (catches a
      real fifth default, ignores docstring prose, ignores a comment, still reads
      `DEFAULTS = {"embedding_dimension": 512}`), then the scan —
      `tests/unit/test_embedding_dimension_default.py` 12 passed, from 1 failed /
      7 passed
- [X] T129 SC-009's live negative proof, and what it can and cannot show.
      `IVG_PORT` is read only by `iris_connection`'s third route (the socat proxy);
      routes 1 and 2 resolve the container by **name** and connect on the internal
      1972, so on an OrbStack host the port in the documented invocation is
      decoration. Measured: `IVG_TEST_CONTAINER=ivg-arno-bench-iris
      IVG_PORT=31972` connected to the bench container, not to the enterprise one
      on 31972 — and the identity assertion correctly passed, because the instance
      answered as the container it was told to. Consequence: the two sides of
      `container_hostname_matches` cannot be made to disagree from the command
      line, so SC-009's coverage is the thirteen impostor cases in
      `tests/unit/test_230_container_identity.py` (13 passed) plus a foreign
      container's fail-closed refusal (`DemoE-ivg-iris` errors all 5 tests at
      connect, `Unable to allocate a license`). Recorded in
      `docs/KNOWN_ISSUES.md` under "`IVG_PORT` is inert on the two paths the
      fixture actually takes"
- [X] T130 **Every script under `examples/` connected to whichever container
      auto-discovery happened to answer.** `DemoRunner.get_connection` called
      `iris_devtester.connections.auto_detect_iris_host_and_port()`, which on this
      machine answered `('localhost', 41972)` — a container belonging to another
      repo in the workspace, not this project's. Found by running the new
      per-graph-embeddings demo: it aborted on its first statement with
      `<CLASS DOES NOT EXIST> … *Graph.KG.Eraser` (that namespace holds no IVG
      classes), so nothing was written, but a demo whose first statement is a plain
      `CREATE` would have written nodes there and reported success. This is exactly
      the silent cross-container corruption the workspace exclusivity rule exists to
      prevent, and the failure is invisible from inside a demo. Fixed by resolving
      the container by **name**: `resolve_demo_container()` reads
      `IVG_TEST_CONTAINER` and defaults to `ivg-iris-enterprise` — the same variable
      `tests/conftest.py` reads, so a demo and the suite cannot split — and
      `_demo_connection_targets()` tries OrbStack DNS, then the container IP, then
      the published host port, in the fixture's own order. No fallback: an
      unreachable container raises `DemoError` naming it and how to start it.
      Tests first — `tests/unit/test_demo_connection_target.py` 5 passed, including
      one that monkeypatches `auto_detect_iris_host_and_port` to raise, so a
      `get_connection` that still consults it fails even on a machine where
      discovery would have answered correctly
- [X] T131 **Nothing under `examples/` exercised the headline 4.0.0 feature.**
      Found while checking the §8b documentation-parity gate: no demo covered
      per-graph embeddings or `(graph, model_key)` routing. Added
      `examples/demo_per_graph_embeddings.py` (7 steps: same node ID in two graphs;
      two routes at 768/`biobert` and 384/`minilm`; each graph's KNN returning only
      its own rows; a 768-wide query refused against the 384-wide route per
      ADR-0005; `embedding_count()` reading the default graph; `erase_graph` on one
      leaving the other; `measure_route_recall`) and
      `docs/demos/PER_GRAPH_EMBEDDINGS_DEMO.md`. Measured green against
      `ivg-iris-enterprise`: routes `kg_emb_bbe9f56f1df304a9` (5 vectors) and
      `kg_emb_fd03b0d56285c0dc` (5 vectors), wrong-width query `ValueError`,
      `embedding_count()` 0 on the default graph, `demo_hpo` 5 → 5 across
      `erase_graph("demo_umls")`, recall@4 = 1.0. Two defects in the demo's own
      first draft, both fixed: `EmbeddingRoute` exposes `table_name`, not `table`,
      and `kg_KNN_VEC` takes the bracketed `[0.1,0.2,…]` query-vector form

### Phase gate

- [X] T085 Re-run the full unit suite plus the four affected files, then re-run
      T073 end to end on a freshly re-seeded 3.2.0 baseline — 9711 passed, 222
      skipped; T073 `all T073 checks passed` on a class-owned 3.2.0 baseline
      (`Graph_KG.rdf_edges rebuilt; 4 row(s) restored`, staging table gone,
      second pass declining `docs` and `edge_vectors`)
- [X] T101 Re-run `tests/e2e/test_230_retrieval_scope.py` after the sixth defect's
      repair — 16 passed, from 4 failed / 12 passed, which is what identified the
      defect as the cause of that whole cluster

---

## Phase 8: Release gate

These are the release steps the interview settled; they are not story work.

- [X] T073 Migration rehearsal against real 3.2.0 data: `pip install
      iris-vector-graph==3.2.0` into a scratch venv, run **its own**
      `initialize_schema` into a scratch namespace on `ivg-iris-enterprise`,
      populate it, then migrate with the working tree. The committed
      `ivg-3.2.0.zip` fixture is the fast regression check afterwards, not the
      proof
- [X] T074 Full gate re-measure in one clean run, `docker ps` confirmed first:
      the five story E2Es, SC-004/006/007/009/010/011/012, and the full unit
      suite. Paste the output into the release notes — `docker ps` showed
      `ivg-iris-enterprise Up 6 hours (healthy) 0.0.0.0:31972->1972/tcp`; the run
      found one failure (T128, a false positive in the dimension-literal scan),
      which was fixed and the suite re-measured green. Final numbers pasted into
      `PRE_RELEASE_CHECKLIST.md`: unit 9871 passed / 222 skipped / 13 deselected,
      SC-011 17 passed, SC-009 13 passed, and the five story E2Es 5 + 16 + 3 + 4 +
      3 = 31 passed. Re-measured after the container exited between sessions and
      was restarted (the `conftest.py` guard failed closed rather than falling
      through to `localhost:1972`): unit 10083 passed / 15 skipped / 13 deselected
      in 342.14s, integration 2452 + 19 passed across eight chunks plus
      `tests/integration/gql` with zero failures and no segfaults, coverage 90%
      with `--fail-under=89` exit 0, spec 227's own E2Es 62 passed. The `### 4.0.0`
      sign-off section in `PRE_RELEASE_CHECKLIST.md` holds the full table
- [X] T075 Commits: five story commits tracing US1 → US5, then one `fix:` commit
      per swept defect, then the version bump. Never attribute a commit to an
      assistant — thirteen local commits, `f7c0673` (constitution) then
      `cc546a2` US1, `f32d67d` US2, `4dfbee4` US3, `27baa6d` US4, `ffc42f4` US5,
      then five themed `fix(230):` commits (`63850e4` harness identity,
      `6937d72` demo connection target, `e44cbeb` embedding graph scope,
      `3051939` migration ordering, `804c4e7` dispatch and decode) whose
      messages enumerate the individual defects they carry, then `d2ca76c`
      docs and `e043891` release, then two post-release `fix:`/`docs:` commits
      correcting the notes themselves (`5bebd0c` stale gap claims, `441ed1a`
      slop pass plus the GitHub release body). No assistant attribution on any
      of them. A literal per-story split of 402 mixed paths is not
      reconstructible with whole-file staging, so story-unique files went to
      their story and shared plumbing to US1
- [X] T076 Bump `pyproject.toml` to `4.0.0` and date the `CHANGELOG.md:5`
      heading — `version = "4.0.0"` at `pyproject.toml:7`, heading
      `### v4.0.0 (2026-09-22)`
- [X] T077 Create a **local, unpushed** annotated tag and stop. Push, PyPI
      upload and GitHub release each need their own explicit instruction —
      annotated tag `v4.0.0` on `441ed1a` (moved twice as the notes were
      corrected; free while unpushed), local only. `git describe --tags`
      reports `v4.0.0`. The GitHub release body is drafted at
      `docs/releases/v4.0.0.md` and not uploaded. Nothing pushed, nothing
      uploaded, no GitHub release

---

## Dependencies

```text
Phase 1 (setup)
   └─> Phase 2 (harness identity)  ← BLOCKS EVERYTHING; no gate counts before T009
          ├─> Phase 3 (US1 scope)        ─┐
          ├─> Phase 4 (US2 retrieval)    ─┤ independently testable,
          ├─> Phase 5 (US3 erase)        ─┤ any order after Phase 2
          └─> Phase 6 (US4 callers)      ─┘
                 └─> Phase 7 (US5 migration + record)  ← needs 4 and 5's layouts
                        └─> Phase 7b (what the rehearsal found)
                               └─> Phase 8 (release gate)
```

Within a phase, the `[P]` test tasks run together; implementation tasks that
touch the same file are serial. Phase 4's T031/T032 are serial (both edit
`iris_vector_graph/schema.py`); Phase 5's T045/T047/T048 are serial (all edit
`iris_src/src/Graph/KG/`).

## Implementation strategy

The MVP is **Phase 2 plus Phase 3**: an honest harness and the one data-loss
defect. If the release had to ship narrower than planned, that is the cut —
everything after it is a leak or a wrong number, which is bad, while
`retract_inference` deleting another graph's inferred edges is unrecoverable.

Phases 4 through 6 are independent of each other and each ends in a live gate,
so each can land and be verified on its own.

## Task count

85 tasks: 3 setup, 6 foundational, 14 US1, 17 US2, 10 US3, 14 US4, 8 US5, 8
rehearsal follow-ups (Phase 7b), 5 release gate. 26 are tests, and every one of
them precedes its implementation.
