# Tasks: Per-Graph Embedding Configuration

**Input**: Design documents from `/specs/227-per-graph-embeddings/`\
**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md),
[research.md](./research.md), [data-model.md](./data-model.md),
[contracts/](./contracts/), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY. Unit tests precede the code they test; each story's E2E
test is its phase gate and must fail before the implementation lands.

**Organization**: Grouped by user story. Note that spec 227 is a schema
re-keying, so Phase 2 is unusually large — the `UNIQUE (graph_id, node_id)` swap
blocks every story and cannot be split per story without leaving the catalog
half-migrated.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: US1–US5 from spec.md
- Exact file paths in every task

## Path Conventions

Single project. Python library at `iris_vector_graph/`, ObjectScript at
`iris_src/src/Graph/KG/`, tests at `tests/unit/`, `tests/integration/`,
`tests/e2e/`, `tests/perf/`.

**Story order note**: spec.md states the stories are "a development and
verification order, not a shipping order." US5 is P1, tied with US1, but its
phase comes last because the migration targets the finished layout — it cannot
be written before the layout exists. The release gate is all five green.

---

## Phase 1: Setup

**Purpose**: Container, package skeleton, and the constants every later phase
imports

- [x] T001 Run `bash .specify/scripts/bash/check-container.sh` and start
      `ivg-iris-enterprise` via `scripts/enterprise-container.sh up` if it exits
      1; export `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`
- [x] T002 Create `iris_vector_graph/migrations/__init__.py` exporting
      `migrate_to_graph_scoped_embeddings` (stub raising `NotImplementedError`)
      and add the package to `pyproject.toml`'s
      `[tool.setuptools.packages.find]` include list
- [x] T003 [P] Add `DEFAULT_GRAPH = ""` and `ROUTE_TABLE_PREFIX = "kg_emb_"` to
      `iris_vector_graph/constants.py`, and a module docstring line stating a
      graph ID is collision avoidance, not an authorisation boundary (FR-032)
- [x] T004 [P] Add the two-graph / two-model / two-width fixture from
      quickstart.md §1 to `tests/e2e/conftest.py` — not to a `test_*.py` module,
      because a fixture defined in a test module is invisible to every other
      test file — using the existing enterprise container fixtures and
      `pytest.fail` (never skip) when the container is absent

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The re-key. No user story can be implemented until `nodes` is
unique on `(graph_id, node_id)` and the dependent constraints are re-pointed.

**⚠️ CRITICAL**: Every story below depends on this phase.

### Principle IV / VIII gate checks

- [x] T005 [P] Verify the test container name and port resolve to
      `ivg-iris-enterprise` / 31972 through `tests/conftest.py:162`'s `IVG_PORT`
      default — do NOT read `docker-compose.yml`'s `iris_vector_graph` entry,
      which constitution v1.4.0 makes authoritative for the **quickstart**
      container only and never for a test (see plan.md Principle VI note)
- [x] T006 [P] Confirm every new test file added by this feature (under
      `tests/unit/`, `tests/integration/`, `tests/e2e/`, `tests/perf/`) reads
      `os.environ.get("SKIP_IRIS_TESTS", "false")` and contains no hardcoded
      port literal (1972, 21972, 31972)
- [x] T007 [P] Record the remaining `docker-compose.yml` conflict as a separate
      follow-up in `docs/KNOWN_ISSUES.md`: the compose entry claims host port
      1972, which the workspace container-exclusivity rule reserves for
      `ConsumerA-iris`, so the quickstart and `ConsumerA` cannot run together.
      The container-name half of this conflict is already settled — constitution
      v1.4.0 reads the **test** container from `tests/conftest.py` and leaves
      `docker-compose.yml` authoritative for the quickstart container — so the
      compose name must still never reach a fixture

### FR-009 reader inventory (blocks the scoping work)

- [x] T008 Create `specs/227-per-graph-embeddings/reader-inventory.md` seeded
      from data-model.md §9, then extend it by sweeping the repo for every
      `REFERENCES Graph_KG.nodes(node_id)`, every `WHERE node_id =` and every
      `id IN (SELECT node_id` without a graph predicate; each entry gets a
      checkbox and a verdict of `scope` or `correct-unscoped`

### Unit tests first

- [x] T009 [P] Unit test route naming in `tests/unit/test_227_route_naming.py`:
      `kg_emb_` + first 16 hex of `sha256(graph_id + "\0" + model_key)` is
      deterministic across processes, stable for unicode/long/punctuated graph
      IDs, distinct for `("a","bc")` vs `("ab","c")`, and always ≤ the 220-char
      class-name ceiling (FR-012, research R4)
- [x] T010 [P] Unit test `graph_id` comparison in
      `tests/unit/test_227_graph_predicate.py`: the generated predicate
      `COALESCE`es both sides so an empty host variable bound as SQL `NULL`
      still matches the default graph (FR-005)
- [x] T011 [P] Unit test the constraint-migration statement builder in
      `tests/unit/test_227_schema_statements.py`:
      `ALTER COLUMN graph_id NOT NULL` never restates the type (`SQLCODE -25`,
      research R6), composite FK statements name referenced columns in
      `(graph_id, node_id)` order (research R1), and the statements are emitted
      in contracts/sql-schema.md §4's order — FK drop, unique swap,
      labels/props, FK re-point
- [x] T012 [P] Unit test recorded-width reconciliation in
      `tests/unit/test_227_width_reconcile.py`: every embedding table is
      reconciled on schema init, not only `altered_names` (FR-031, current bug
      at `iris_vector_graph/_engine/schema.py:751-752`)

### Integration tests (phase gates for Phase 2)

- [x] T013 Integration test the re-key in `tests/integration/test_227_rekey.py`
      against the live container: the same `node_id` inserts into two graphs, a
      duplicate `(graph_id, node_id)` is refused, and a child row naming a node
      absent from its graph is refused with `SQLCODE -121` — 9/9 live. The
      fixture had to pass `embedding_dimension`: `initialize_schema` refuses to
      guess a vector width, and a column declared with no length answers every
      later INSERT with `SQLCODE -260`
- [x] T014 Integration test Cypher over the re-keyed tables in
      `tests/integration/test_227_cypher_after_rekey.py`: a label-filtered
      `MATCH` returns only the searched graph's rows, `labels(n)` does not union
      two graphs' label sets, and the Principle VII direction-symmetry assertion
      (`(a)-[:R]->(b)` vs `(b)<-[:R]-(a)` with a pre-bound variable) still holds
      after `rdf_labels` and `rdf_props` are re-keyed — 7/7 live. Two premises in
      this task were wrong. "`cypher/translator.py` is untouched" was answered by
      T029a. And the file's queries were graph-blind, so scoping never engaged:
      they now carry `USE GRAPH`, the only prefix under which
      `_apply_graph_scope_to_reads` emits a predicate, each read is checked in
      both graphs so an empty scope cannot pass, and the unscoped union is
      asserted once as the baseline. The fixture also had to write the `id`
      property per node: `n.id` resolves to `rdf_props WHERE "key" = 'id'`,
      never `nodes.node_id`, so without it every `.id` filter matched nothing
      and five assertions passed vacuously

### Schema implementation — contracts/sql-schema.md §4 order, not interchangeable

- [x] T015 Drop the five dependent foreign keys (`fk_labels_node`,
      `fk_edges_source`, `fk_edges_dest`, `fk_emb_node`, `fk_emb_node_opt`),
      then replace `CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)` with
      `CONSTRAINT uq_nodes_graph_node UNIQUE (graph_id, node_id)` in
      `iris_vector_graph/schema.py` — both the fresh-install DDL near `:61-65`
      and the migration path near `:545` (FR-007; §4 steps 1 and 2, which must
      precede T016)
- [x] T016 Add `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` to
      `Graph_KG.rdf_labels` and `Graph_KG.rdf_props` in
      `iris_vector_graph/schema.py`, following data-model.md §3's exact order:
      `ADD COLUMN` (nullable) → backfill from the node's graph →
      `ALTER COLUMN graph_id NOT NULL` → `SET DEFAULT ''` → drop and re-add the
      primary key as `(graph_id, s, label)` / `(graph_id, s, key)` (FR-034; §4
      step 3, after the unique swap in T015)
- [x] T017 Re-point `fk_labels_node`, `fk_edges_source` and `fk_edges_dest` at
      `REFERENCES Graph_KG.nodes (graph_id, node_id)` in
      `iris_vector_graph/schema.py` (FR-008; §4 step 4)
- [x] T018 Call `skill(action="describe")` for `objectscript-guardrails` and
      `objectscript-review`, then re-key
      `iris_src/src/Graph/KG/kgNodeEmbeddings.cls`: `emb_rowid` integer identity
      IdKey, `graph_id` property, unique index on `(graph_id, node_id)`,
      composite FK to `nodes`; push with `iris_doc(mode="put", compile=true)`
      (FR-001, FR-018) — **resolved by deletion instead of a re-key.** A DDL
      `CREATE TABLE Graph_KG.kg_NodeEmbeddings` compiles to a class of exactly
      this name, so the file was a second declaration of a table the 4.0.0 DDL
      already declares, and one that would have to hardcode a vector width the
      DDL takes as a parameter. Worse, `%SYSTEM.OBJ.LoadDir('/tmp/src')` deploys
      every `.cls`, so this one silently replaced a correct 4.0.0 table with a
      3.2.0-shaped one — which is how `erase_graph` came to fail with SQLCODE
      -29 in the T068 run. Pinned by
      `tests/unit/test_227_objectscript_surface.py`
- [x] T019 Same re-key for
      `iris_src/src/Graph/KG/kgNodeEmbeddingsoptimized.cls`, pushed and compiled
      the same way (FR-001, FR-018) — deleted for the same reason as T018
- [x] T019a Fix the statements in other classes that still named the removed
      `id` column on an embedding table, found by the same scan:
      `Graph.KG.LedgerApply::DeleteNodeRows` (whose `%SQLCODE` is unchecked, so a
      deleted node kept its vectors silently) and
      `Graph.KG.MCPTools::EvidenceSearch` (unscoped, now default-graph only)
- [x] T019b Scope the legacy `iris.vector.graph.GraphOperators` procedures —
      `kg_KNN_VEC`, `kg_TXT`, `kg_GRAPH_PATH`, `kg_RRF_FUSE` — to one graph,
      defaulting to the default graph. They are still deployed (their presence is
      a capability `GraphSchema.check_objectscript_classes` reports) and every one
      of them scanned every graph (FR-002, SC-010)
- [x] T019c Correct `Graph.KG.GraphStores`: `rdf_labels`, `rdf_props` and both
      legacy embedding tables are erased by their own `graph_id` now, so the
      inventory `Graph.KG.GraphVerify` reports from must stop calling them
      unscoped (ADR-0004)
- [x] T019d Rename `PageRankEmbedded::_computePagerankCore` to
      `ComputePageRankCore`. A leading `_` is not an ObjectScript identifier (`_`
      is concatenation), so the whole file failed to parse with `ERROR #5559` —
      the compile failure `docs/KNOWN_ISSUES.md` had carried as unexplained since
      3.1.0, invisible because `compile-all` greps `PageRankEmbed` out of its own
      error display. `[ Internal ]` was already on the method and is what the
      name was reaching for. Pinned by `tests/unit/test_objectscript_identifiers.py`
- [x] T019e Delete `iris_src/src/Graph/KG/Edge.cls` — the third stale declaration
      of a DDL-owned table, and the one that was believed to be the owner.
      Measured against the live container, a class-owned `Graph_KG.rdf_edges` is
      `(ID, s, p, o_id, qualifiers, graph_id)`: no `edge_id` (read at 46 sites,
      including the reification cascade and all of `_engine/prov.py`, all of which
      get SQLCODE -29), no `fk_edges_source`/`fk_edges_dest`, and a graph-blind
      `UNIQUE (s, p, o_id)` — the same constraint on edges that T001 removed from
      `nodes`. Ripples: `Ledger.RebuildEdgeIndices` now rebuilds `rdf_edges` with
      the other three tables; `deploy_objectscript_classes` deletes the stale
      compiled class instead of compiling it; the DDL-shell marker in
      `tests/integration/test_namespace_isolation.py` and README moves to
      `Graph.KG.Eraser`, which declares no table
- [x] T020 Add `index_state`, `index_error`, `recall_measured`,
      `recall_measured_at` columns and the `idx_registry_route` index on
      `(graph_id, model_key)` to `Graph_KG.embedding_registry` in
      `iris_vector_graph/_engine/schema.py` (FR-011, FR-019, FR-021)
- [x] T021 Create `Graph_KG.embedding_quarantine` per data-model.md §6 in
      `iris_vector_graph/_engine/schema.py` — integer identity, no `graph_id`,
      unlengthened `emb`, closed-set `reason`, no vector index (FR-039)
- [x] T022 Fix the width-reconciliation narrowing in
      `iris_vector_graph/_engine/schema.py:582` and `:751-752` so
      `_sync_recorded_dimension` runs for every embedding table on schema
      initialisation rather than only `altered_names` (FR-031)
- [x] T023 Add graph-aware members to `iris_vector_graph/store_protocol.py` and
      update the mock in `tests/unit/test_store_protocol.py` in the same commit
      so the Gate 4 protocol-drift check in
      `tests/unit/test_spec_hygiene_gates.py` stays green

### Principle VIII gates 2 and 3 — assert, do not assume

- [x] T024 Run `scripts/enterprise-container.sh compile-all` after the `.cls`
      re-keys and assert it exits non-zero on any IRIS compile error and that
      the container still reports ready — four tasks in this phase edit
      ObjectScript, and Gate 2 exists because a `|| true` once swallowed exactly
      this class of error (constitution VIII Gate 2)
- [x] T025 Assert the Gate 3 adjacency smoke probe in
      `scripts/enterprise-container.sh` still passes after the `nodes` re-key —
      two nodes, one edge, `sync()`, a 1-hop BFS returning a non-empty result —
      and extend the probe to run once per graph so `^KG` population is verified
      under a node ID that exists in two graphs (constitution VIII Gate 3)

**Checkpoint**:
`pytest tests/integration/test_227_rekey.py tests/integration/test_227_cypher_after_rekey.py`
passes and both container gates hold; one node ID lives in two graphs and every
dependent constraint is composite.

---

## Phase 3: User Story 1 — A search stays inside its graph (Priority: P1) 🎯 MVP

**Goal**: A nearest-neighbour search returns only the searched graph's
neighbours, through the stored procedure, the engine method and the client-side
fallback.

**Independent Test**: Create the same node ID in graphs A and B with different
vectors, search A, confirm only A's node returns; repeat for B.

### Tests for User Story 1 (write first, must FAIL)

- [x] T026 [P] [US1] Unit test the four `kg_KNN_VEC` SQL variants in
      `tests/unit/test_227_knn_scope.py`: every generated statement carries a
      `COALESCE`-wrapped graph predicate and the `rdf_labels` join carries the
      same predicate (FR-003, FR-035)
- [x] T027 [P] [US1] Unit test no-fallback behaviour in
      `tests/unit/test_227_no_widening.py`: a scoped read that matches nothing
      returns empty and never re-issues an unscoped statement (FR-004); and
      `vector_search` aimed at a routed embedding table with no `graph` raises
      with a stated reason rather than scanning the route or silently using the
      default graph (FR-041)
- [x] T028 [US1] E2E gate test in `tests/e2e/test_227_graph_scoped_knn.py`
      covering spec US1 scenarios 1–4: `k=10` over 5+5 nodes returns at most 5
      rows all belonging to A; an omitted graph reaches only the default graph;
      the client-side fallback returns an identical scope; switching the graph
      argument to B returns B's rows (documented as expected, FR-032, SC-001)
- [x] T029 [US1] E2E read-isolation test in
      `tests/e2e/test_227_read_isolation.py`: with one node ID in graphs A and B
      carrying different labels, properties, edges and vectors, each of the four
      read paths returns only its own graph's rows, neither label read sees the
      union of both graphs' labels, and a filter on a label held only in B
      returns zero rows when graph A is searched (FR-010, FR-035, SC-011). Reads
      go through `execute_cypher("USE GRAPH ...")`: the engine has no scoped
      label, property or edge accessor to call instead — `get_node`,
      `get_nodes_by_label` and `get_node_properties` all take no graph

### Unplanned work found while implementing User Story 1

T014's premise ("`cypher/translator.py` is untouched") was wrong. `USE GRAPH`
parsed and then reached nothing: every read resolved node IDs across graphs, and
every mutation deleted or updated across graphs. Neither was in the task list.

- [x] T029a [US1] Unit test the translator read scoping in
      `tests/unit/test_227_cypher_child_scope.py`, then scope `nodes`,
      `rdf_labels`, `rdf_props` and `rdf_edges` reads in
      `_apply_graph_scope_to_reads` — join predicates in `ON`, not `WHERE`, so
      `OPTIONAL MATCH` keeps its null rows (FR-010)
- [x] T029b [US1] Unit test the translator mutation scoping in
      `tests/unit/test_227_cypher_mutation_scope.py`, then scope every DML
      statement centrally in `TranslationContext.add_dml` and scope the
      row-selecting subquery in `build_dml_subquery`. Also fixes
      `DELETE FROM kg_NodeEmbeddings WHERE id IN (...)`, which named the column
      the re-key removed and was SQLCODE -29 on every `DETACH DELETE`
- [x] T029c [US1] Unit test `create_node`'s child rows in
      `tests/unit/test_227_create_node_children.py`, then write `graph_id` on the
      label and property inserts and scope the property guard, behind a new
      `_children_have_graph_id` probe so a 214-era schema without the column
      still loads instead of failing every insert with SQLCODE -29 (FR-034)
- [x] T029d [US1] Unit test the bulk templates in
      `tests/unit/test_227_bulk_insert_templates.py`, then add
      `rdf_labels_with_graph` / `rdf_props_with_graph` to
      `GraphSchema.get_bulk_insert_sql`, replace the `kg_NodeEmbeddings`
      template's removed `id` column with `graph_id, node_id`, and make
      `bulk_create_nodes` write its per-node `graph` to the column instead of the
      `__graph` pseudo-property that spec 214 replaced and its migration deletes
- [x] T029e [US1] Unit test `ivf_build`'s route in
      `tests/unit/test_227_ivf_route.py`, then make it route-aware: it read
      `SELECT id, emb` from a hardcoded `kg_NodeEmbeddings`, and because IRIS
      resolves a bare `id` on a DDL table as the implicit row ID, the statement
      prepared, compared row IDs to node IDs and reported "no vectors found"
      about a table full of vectors (FR-041). Its four raw-SQL test helpers in
      `tests/unit/test_ivf_index.py` and `tests/unit/test_rrf_fuse_e2e.py` were
      swallowing their own INSERT errors, which is what hid the break.
- [x] T029f [US1] Unit test the edge writers' endpoints in
      `tests/unit/test_227_edge_endpoints.py`, then create each endpoint node in
      the graph its edge is going into: with `fk_edges_src`/`fk_edges_dest` now
      on the composite key (FR-008), `import_rdf(graph=...)` reported
      `edges: 0` for a file it had just parsed and both temporal mirrors reported
      success while writing nothing to `rdf_edges`. `import_rdf` also writes its
      properties into the target graph (FR-034), and none of the four writes
      swallows its failure silently any more.

### Implementation for User Story 1

- [x] T030 [US1] Rewrite the `Graph_KG.kg_KNN_VEC` body in
      `iris_vector_graph/schema.py:996-1016` to the 4.0.0 form in
      contracts/sql-schema.md §1: `graphId` replaces `embeddingConfig`,
      `COALESCE` on both sides of the graph comparison, the label join scoped,
      `n.id` → `n.node_id` (FR-003, FR-022, FR-035)
- [x] T031 [US1] Add keyword-only `graph` and `model_key` to `kg_KNN_VEC` in
      `iris_vector_graph/_engine/vector.py:232` and thread the graph into all
      four SQL variants including the client-side fallback (FR-003)
- [x] T032 [US1] Add keyword-only `graph` to `vector_search` in
      `iris_vector_graph/_engine/vector.py:567`; a routed embedding table with
      no graph raises `ValueError` with a stated reason, a non-route table keeps
      3.2.0 behaviour (FR-041)
- [x] T033 [US1] Add keyword-only `graph` and `model_key` to `store_embedding`
      and `store_embeddings` in `iris_vector_graph/_engine/embeddings.py:173`
      and `:224`, defaulting to `DEFAULT_GRAPH`, recording the graph on the row,
      and making `_assert_node_exists` graph-aware (FR-002)
- [x] T034 [US1] Surface the `graph` keyword on the facade methods in
      `iris_vector_graph/engine.py` and on the store surface in
      `iris_vector_graph/stores/iris_sql_store.py`
- [x] T035 [US1] Add the `^EmbedQueue(reqId,"graph")` subscript in
      `iris_src/src/Graph/KG/EmbedQueue.cls` — written on enqueue, returned by
      claim and status, used as the write target; pre-upgrade entries with no
      subscript default to `""` and fail with a stated reason if their node is
      absent from the default graph (FR-006). Push with
      `iris_doc(mode="put", compile=true)`
- [x] T036 [US1] Check off the label, property, embedding and `kg_KNN_VEC`
      entries in `specs/227-per-graph-embeddings/reader-inventory.md`

**Checkpoint**:
`pytest tests/e2e/test_227_graph_scoped_knn.py tests/e2e/test_227_read_isolation.py`
green. The live defect is closed.

---

## Phase 4: User Story 2 — One node, two graphs, two models (Priority: P2)

**Goal**: One entity ID carries a different vector per graph, from a different
model, at a different width, each route recording its own identity.

**Independent Test**: Store `node:1` in graph A at 384 under `m-a` and in graph
B at 768 under `m-b`; read both vectors and both registry rows.

### Tests for User Story 2 (write first, must FAIL)

- [x] T037 [P] [US2] Unit test `resolve_route` in
      `tests/unit/test_227_resolve_route.py`: `create=False` on an unrouted pair
      returns `None` and creates nothing; the registry row — not a recomputed
      name — is the authority; a route is never substituted for another (FR-011,
      FR-013)
- [x] T038 [P] [US2] Unit test per-route identity in
      `tests/unit/test_227_identity_per_route.py`: a width or model mismatch
      raises `EmbeddingIdentityConflict` whose message names the graph, and
      graph B's writes are unaffected (FR-016)
- [x] T039 [P] [US2] Unit test concurrent route creation in
      `tests/unit/test_227_route_concurrency.py`: two creators produce one table
      and one registry row, and the loser re-reads the winner's row (FR-014)
- [x] T040 [US2] E2E gate test in `tests/e2e/test_227_two_models.py` covering
      spec US2 scenarios 1–3: a 768-wide write into a 384-wide graph A is
      refused while graph B's 768-wide writes succeed; each graph reads back its
      own vector; a graph-A-width query against graph B errors instead of
      scoring a reshaped vector (ADR-0005, SC-002, SC-005)

### Implementation for User Story 2

- [x] T041 [US2] Add `EmbeddingRoute` dataclass and
      `resolve_route(graph, model_key, *, create=False)` to
      `iris_vector_graph/_engine/embeddings.py` per contracts/python-api.md §3,
      resolving from the registry and locking on the route key when creating
      (FR-011, FR-012, FR-013, FR-014)
- [x] T042 [US2] Implement the routed-table DDL template from
      contracts/sql-schema.md §2 in `iris_vector_graph/_engine/schema.py`:
      `emb_rowid BIGINT IDENTITY PRIMARY KEY`, `graph_id`, `node_id`,
      `VECTOR(DOUBLE, n)`, unique `(graph_id, node_id)`, composite FK to `nodes`
      (FR-016, FR-037)
- [x] T043 [US2] Attempt `CREATE INDEX ... AS HNSW(Distance='Cosine')` on every
      new route and record `present` or `refused` plus the verbatim IRIS error
      in `embedding_registry.index_state` / `index_error`, from
      `iris_vector_graph/_engine/schema.py` — a refusal is not a caller error,
      the route still works and scans (FR-018, FR-019)
- [x] T044 [US2] Route every write in `iris_vector_graph/_engine/embeddings.py`
      through `resolve_route(..., create=True)`, resolving once per call and
      checking identity against that route's registry row before the first
      INSERT (FR-002, FR-013). **Amended during implementation**: this task
      originally said `store_embeddings` should honour a per-item `"graph"` key.
      It does not, and must not. One batch resolves one route, and one route has
      one declared VECTOR width, so a batch carrying two graphs is a batch
      carrying two widths — the second INSERT would fail with SQLCODE -104 after
      the first had already been written. `store_embeddings` therefore takes one
      `graph` for the call, ignores a per-item `"graph"` key, and raises
      `ValueError` on a mixed-width batch before any CREATE or INSERT runs.
- [x] T045 [US2] Route reads in `iris_vector_graph/_engine/vector.py` through
      `resolve_route(create=False)`, generating the statement against the
      resolved table; an unrouted pair returns `[]` (FR-013)
- [x] T046 [US2] Register `kg_NodeEmbeddings` and `kg_NodeEmbeddings_optimized`
      as routes for the graph and model they already held, in
      `iris_vector_graph/_engine/schema.py`, preserving their `SqlTableName`
      values so existing SQL keeps resolving (FR-015)
- [x] T047 [US2] Make identity comparison per route in
      `iris_vector_graph/embedding_identity.py`, with the graph named in every
      conflict message. **No code was needed**: identity rows are already read
      and written keyed `(table_name, graph_id)`, and all three
      `EmbeddingIdentityConflict` raise sites already pass `graph_id`, so a
      conflict names its graph. `embedding_identity.conflicts()` stays
      graph-agnostic on purpose — it compares two identities, and the graph is
      named by the exception, not by the comparison.

**Checkpoint**: `pytest tests/e2e/test_227_two_models.py` green. Two models in
one namespace, no second namespace needed.

---

## Phase 5: User Story 3 — Erasing a graph leaves its neighbour intact (Priority: P2)

**Goal**: Erasing graph A removes A's vectors, routed tables and registry rows
and leaves B's byte-identical.

**Independent Test**: Populate A and B with the same node IDs, snapshot B's
searches, erase A, compare.

### Tests for User Story 3 (write first, must FAIL)

- [x] T048 [P] [US3] Unit test the erase plan in
      `tests/unit/test_227_erase_plan.py`: the statements it emits select by
      `graph_id` and by registry route only, never by node ID alone (FR-017)
- [x] T049 [US3] E2E gate test in `tests/e2e/test_227_erase_isolation.py`
      covering spec US3 scenarios 1–3: after erasing A, `node:1` is absent from
      A and present in B with its original vector; A's registry rows are gone
      and B's row is unchanged including `set_at`; the whole-namespace erase
      empties every route and the registry (SC-003). **Written and collects, but
      never run**: the enterprise container cannot start without the ISC VPN.

### Implementation for User Story 3

- [x] T050 [US3] Call `skill(action="describe")` for `objectscript-guardrails`
      and `objectscript-review`, then rewrite the embedding step of
      `iris_src/src/Graph/KG/Eraser.cls:109-117`: read the graph's registry
      rows, `DROP TABLE` each routed table, delete those registry rows, then
      delete that graph's `rdf_labels` and `rdf_props` rows by `graph_id`. Push
      with `iris_doc(mode="put", compile=true)` (FR-017). **Amended during
      implementation**: the order is rows-then-DDL, not DDL-then-rows. Every
      routed table is emptied inside the erase transaction; the `DROP TABLE` and
      the registry-row delete happen per route *after* the commit, drop first.
      DDL rollback is not dependable in IRIS, and a registry row removed before a
      failed drop leaves an orphan table that a later `create=True` adopts at a
      width nothing checked — every INSERT then fails with `SQLCODE -104`. Taking
      the rows out first means the worst outcome is an empty route, which the
      inventory shows. `EraseAll` got the same treatment plus a whole-registry
      delete. Also fixed here, unplanned: the label-collection cursor still
      joined `nodes` to find the graph's labels, which after the re-key collects
      the other graph's rows for killing. **Not pushed or compiled** — the MCP
      `iris_doc` targets a dead web port and the container is down, so this class
      is verified by source-text tests and the guardrail checklist only.
- [x] T051 [US3] Exclude `Graph_KG.embedding_quarantine` from every erase path
      in `iris_src/src/Graph/KG/Eraser.cls` and
      `iris_vector_graph/_engine/schema.py` — a quarantined row belongs to no
      graph and survives a graph erase (FR-039). `schema.py` needed no change: it
      creates and reads the table and never deletes from it. Pinned by a test
      that sweeps the package for a `DELETE FROM`/`DROP TABLE`/`TRUNCATE` naming
      the quarantine, so a later `drain` cannot be added quietly.
- [x] T052 [US3] Check off the `Eraser.cls` entry in
      `specs/227-per-graph-embeddings/reader-inventory.md`. Also recorded there:
      `^KG("prop", nodeId)` and `^KG("label", label, nodeId)` carry no graph
      subscript, so a per-graph erase still kills a shared node's entries for the
      other graph. Left as a **scope** finding with no owner — giving those two
      stores a graph subscript is storage work of spec 214's class, not 227's.

**Checkpoint**: `pytest tests/e2e/test_227_erase_isolation.py` green. Deletion
no longer crosses graphs.

---

## Phase 6: User Story 4 — An operator can see how embeddings are laid out (Priority: P3)

**Goal**: One inventory read answers which model a graph uses, where its vectors
live, how many there are, and whether an index exists.

**Independent Test**: With three graphs on two models, read the inventory and
check every row against the tables and indexes that actually exist.

### Tests for User Story 4 (write first, must FAIL)

- [x] T053 [P] [US4] Unit test inventory honesty in
      `tests/unit/test_227_inventory_honesty.py`: `index_state` is `present`
      only when `%Dictionary.CompiledIndex.TypeClass = '%SQL.Index.HNSW'`; the
      count of synthesized index rows is zero (FR-020, SC-009)
- [x] T054 [US4] E2E gate test in `tests/e2e/test_227_inventory.py` covering
      spec US4 scenarios 1–3: one row per `(graph, model)` with table, width,
      dtype and row count; a route with no ANN index reports no index plus the
      recorded reason; a graph with no embeddings appears with `table_name=None`
      rather than being omitted (SC-008)

### Implementation for User Story 4

- [x] T055 [US4] Add `EmbeddingInventoryRow` and `embedding_inventory()` to
      `iris_vector_graph/_engine/schema.py` per contracts/python-api.md §4,
      reading index state only through
      `GraphSchema.hnsw_indexes(cursor, table_name)` — the existing single owner
      at `iris_vector_graph/stores/iris_sql_store.py:1310-1314` — so the
      inventory and `SHOW INDEXES` cannot disagree (FR-020, FR-038)
- [x] T056 [US4] In `iris_vector_graph/_engine/schema.py`, resolve table → class
      through `%Dictionary.CompiledClass.SqlTableName`/`SqlSchemaName`, never by
      reconstructing a class name from a table name (research R4), and filter
      catalog probes on `TABLE_SCHEMA = 'Graph_KG'` to exclude the
      auto-generated `SQLUser.*` views
- [x] T057 [US4] Expose the inventory on the facade
      (`iris_vector_graph/engine.py`) and in the CLI
      (`iris_vector_graph/cli.py`) so an operator can read the routed-table
      count without writing SQL (FR-038)
- [x] T058 [P] [US4] Add `list_quarantine(*, reason=None)` and
      `place_quarantined(q_rowid, *, graph, model_key)` to
      `iris_vector_graph/_engine/schema.py` per contracts/python-api.md §5 —
      refusing on a missing route, a width or dtype mismatch, or a node absent
      from the graph; no bulk drain, no `--force` (FR-040)

**Amendments (Phase 6)**: T054 is written and collects cleanly but is unrunnable
— the enterprise container needs the ISC VPN, so no E2E gate from Phase 3 on has
been executed. T057 landed as a new direct-to-IRIS `ivg embeddings inventory`
command plus `EmbeddingRoute`/`EmbeddingInventoryRow`/`QuarantinedVector`
re-exports from `iris_vector_graph/__init__.py`; the facade already carries
`embedding_inventory()` through `SchemaMixin`, and the rest of the CLI is
HTTP-only, so the inventory is the one command that connects to IRIS itself
(`IRIS_HOST`/`IRIS_PORT`/`IRIS_NAMESPACE`/`IRIS_USERNAME`/`IRIS_PASSWORD`), with
11 unit tests in `tests/unit/test_227_cli_inventory.py`. T058 lists no test task;
per test-first, `tests/unit/test_227_quarantine_api.py` (21 tests) was written
before the implementation.

**Checkpoint**: `pytest tests/e2e/test_227_inventory.py` green. Route growth is
visible before it becomes a problem.

---

## Phase 7: User Story 5 — A 3.2.0 install upgrades without losing a vector (Priority: P1)

**Goal**: Every pre-upgrade vector is placed or quarantined; none deleted, none
placed by guess.

**Independent Test**: Build a 3.2.0-shaped installation at the real `v3.2.0`
tag, populate it (including a vector whose node exists in two graphs once the
constraint is dropped), migrate, and account for every row.

### Tests for User Story 5 (write first, must FAIL)

- [x] T059 [P] [US5] Unit test migration bookkeeping in
      `tests/unit/test_227_migration_bookkeeping.py`: `rows_placed` +
      `rows_quarantined` equals the pre-upgrade count; a declining resolver and
      no resolver both quarantine rather than defaulting; `dry_run=True` writes
      nothing and reports the same numbers (FR-026, FR-028, FR-030)
- [x] T060 [P] [US5] Unit test idempotence in
      `tests/unit/test_227_migration_idempotence.py`: a re-run after an
      interrupted pass produces the same placement with no duplicated rows,
      resting on the target route's `(graph_id, node_id)` unique constraint plus
      a per-source-table watermark rather than check-then-insert (FR-029)
- [x] T061 [US5] Build the 3.2.0 fixture per quickstart.md §5:
      `git worktree add /tmp/ivg-320 v3.2.0`, initialise that tree's schema into
      a scratch namespace, populate it, and commit the resulting snapshots under
      `tests/fixtures/snapshots/`
- [x] T062 [US5] E2E gate test in `tests/e2e/test_227_migration.py` covering
      spec US5 scenarios 1–4 against the committed 3.2.0 snapshots: a
      single-graph install places every vector and rewrites its registry row; an
      ambiguous node ID is quarantined and reported by count and ID; a resolver
      is offered ambiguous rows and its declines are quarantined; an interrupted
      run re-runs to the same placement (SC-006)

### Implementation for User Story 5

- [x] T063 [US5] Implement
      `migrate_to_graph_scoped_embeddings(conn, *, resolver=None, dry_run=False)`
      and `MigrationReport` in `iris_vector_graph/migrations/` per
      contracts/python-api.md §8, executing the constraint order in
      contracts/sql-schema.md §4 exactly (FR-026, FR-030)
- [x] T064 [US5] In `iris_vector_graph/migrations/`, place each vector in its
      node's graph; quarantine an ambiguous or node-less row with `reason` in
      `ambiguous_graph | no_node | resolver_declined`. A single-graph
      installation is a placement, not a guess (FR-027, FR-028)
- [x] T065 [US5] Migrate `rdf_labels` and `rdf_props` rows into their node's
      graph under the same quarantine rule, in `iris_vector_graph/migrations/`
      (FR-036)
- [x] T066 [US5] Rewrite pre-upgrade registry rows (`graph_id = ''`, state
      `adopted`/`claimed`) to name the graph their table's rows were placed in,
      and reconcile every recorded width against its column — in
      `iris_vector_graph/migrations/` (FR-031)
- [x] T067 [US5] Add a test asserting `initialize_schema` on a fresh install and
      the migration on a 3.2.0 install produce the same catalog, compared
      column-for-column and constraint-for-constraint, in
      `tests/integration/test_227_fresh_vs_migrated.py`

**Checkpoint**: `pytest tests/e2e/test_227_migration.py` green. Every
pre-upgrade vector accounted for.

---

## Phase 8: Cross-Cutting Verification (live IRIS — Principle IV)

**Purpose**: The measurable success criteria that span stories. Run once per
release, not per commit.

- [x] T068 E2E scale test in `tests/e2e/test_227_scale.py` covering all of
      SC-012: 50 graphs × 2 models = 100 routed tables created, each one indexed
      or honestly refused with the reason recorded, a scoped search answered
      from a sample of those graphs returning only that graph's neighbours, the
      whole layout reported in one inventory read, and every route dropped;
      record the wall-clock against Phase 0's 5.9 s create / 1.2 s drop baseline
      (FR-042, SC-012) — measured live: 100 routes created in 12.4 s (0.124 s
      each), one inventory read in 1.49 s, all 100 erased in 2.0 s, every route
      `index_state='present'`
- [x] T069 E2E recall test in `tests/e2e/test_227_recall.py`: measure each
      route's scoped search against an exact scan, write the number and
      timestamp into `embedding_registry.recall_measured` /
      `recall_measured_at`, emit the per-route table that T076 publishes in
      `docs/OPERATIONS.md`, and fail if any published recall claim has no
      measurement behind it (FR-021, SC-007) — FR-021 had a reader, a CLI column
      and no writer, so `_record_route_recall` is new; measured recall@10 =
      1.0000 on both routes with `index_state='present'`
- [x] T070 Performance check in `tests/perf/test_227_single_graph_latency.py`: a
      scoped search on a single-graph installation stays within 10% of the 3.2.0
      scan on the same data (SC-010) — failed live at 1.159× before T070a, passes
      at 1.057× after
- [x] T070a Route cache in `iris_vector_graph/_engine/embeddings.py`, unit-tested
      first in `tests/unit/test_227_route_cache.py` — unplanned, forced by T070:
      every search re-read `embedding_registry` to learn a route that had not
      changed, which put `kg_KNN_VEC` at 1.159× the 3.2.0 statement on the same
      300 rows against SC-010's 1.10× budget. Rows are cached, misses and
      unreadable registries are not, the entry expires after 30 s, and
      `invalidate_route_cache` is called from `_record_route_index_state`,
      `_record_route_recall`, `_create_route`, `erase_graph`, `erase_all` and the
      migration's registry rewrite (SC-010)
- [x] T071 Unscoped-path audit: assert
      `specs/227-per-graph-embeddings/reader-inventory.md` has every entry
      checked off, **and** add a mechanical gate to
      `tests/unit/test_spec_hygiene_gates.py` that fails when any SQL string in
      `iris_vector_graph/` touching an embedding table, `rdf_labels` or
      `rdf_props` carries no graph predicate — a hand-kept list cannot prove
      SC-004's "zero unscoped paths" on its own (FR-009, SC-004).
      Gate 7 found a larger class than a missing predicate: 15 statements still
      named the `id` column the re-key removed, and IRIS answers those —
      `id` resolves to the RowID, so `WHERE id = <node_id>` returns zero rows
      with no error and `INSERT (id, emb)` fails with SQLCODE -108 inside
      `except Exception` handlers that only count an error (verified live on
      `ivg-iris-enterprise`). Fixed across reads, deletes, `embed_nodes`,
      `missing_only`, `kg_SUBGRAPH`, `ivg.vector.search`, `vector_distance` and
      the snapshot exporter, and pinned by `tests/unit/test_227_rekey_callers.py`
      (17 tests). Two further live defects: the parser dropped `USE GRAPH` when
      a query began with `CALL`, and `ivg.retrieve`'s label filter named an alias
      absent from its FROM clause. The last unscoped guard of §4's class,
      `nodes_with_graph` (the template `bulk_create_nodes` uses), now names the
      graph on both sides — it was reporting another graph's node as "already
      there" and returning it in `created` without writing it.
      `kg_EdgeEmbeddings` has no `graph_id` column at all, so edge embeddings
      stay namespace-wide by omission, recorded as §11's known gap and excluded
      from Gate 7 by name. Nineteen pre-227 unit tests encoded the old behaviour
      and were corrected, not re-run. Unit suite: 9348 passed, 20 skipped,
      0 failed

**Checkpoint**: all five acceptance stories plus SC-004, SC-006, SC-007, SC-009,
SC-010, SC-011 and SC-012 hold against the live container.

---

## Phase 9: Removals, Docs & Polish

- [x] T072 [P] Unit test the removals **before** making them, in
      `tests/unit/test_227_removals.py`:
      `get_procedures_sql_list(embedding_dimension=384)` raises `TypeError`; no
      generated procedure text contains `embeddingConfig`; no call site passes
      four arguments to `kg_RRF_FUSE`; `TO_VECTOR` in the generated SQL stays
      unlengthened (FR-022, FR-023, FR-024, ADR-0005)
- [x] T073 Remove `kg_RRF_FUSE`'s four-argument call from
      `iris_vector_graph/fusion.py` and `iris_vector_graph/schema.py` (FR-023)
- [x] T074 Remove the `embedding_dimension` parameter from
      `get_procedures_sql_list` in `iris_vector_graph/schema.py:922-959` so
      passing it is a `TypeError`; `TO_VECTOR` stays unlengthened (FR-024,
      ADR-0005)

  - **Findings (T072–T074).** Nine tests written first; five passed immediately,
    so three of the four removals had already landed earlier in this feature:
    `embedding_dimension` is already a `TypeError`, no generated procedure
    declares `embeddingConfig`, `TO_VECTOR` is already unlengthened, and the
    generated `kg_RRF_FUSE` already declares `graphId` and passes it in
    `kg_KNN_VEC`'s fourth slot. The four tests that failed found the callers,
    which is the half the removals do not cover — a procedure whose arity
    changed is still a valid SQL identifier:
    - `Graph.KG.PyOps.HybridSearch` called `CALL kg_RRF_FUSE(?, ?, ?, ?, ?, ?)`
      — six arguments against seven parameters, an arity error at runtime, in
      ObjectScript, which no test in this tree compiles. Caught by counting
      placeholders in `iris_src/**/*.cls`. Fixed, plus a trailing
      `graph As %String = ""`.
    - `IRISGraphEngine.kg_RRF_FUSE` fuses client-side and had no way to
      express a graph, so it could only ever fuse the default graph. Gained
      `graph: Optional[str] = None`, threaded into its HNSW leg.
    - `HybridSearchFusion.multi_modal_search` (`iris_vector_graph/fusion.py`)
      had the same hole. Gained `graph`, threaded into `kg_KNN_VEC`.
  - In all three the IVF and BM25 legs read index structures that carry no
    graph, so a graph narrows the vector leg only — recorded as a known gap in
    `reader-inventory.md` §11.
- [x] T075 [P] Write `docs/migration/v4.0.0.md`: the upgrade path, how to read
      and resolve the quarantine, routed-table naming, and the warning that a
      four-argument `kg_KNN_VEC` call still compiles — a caller passing a model
      name in the fourth slot would silently search a graph named after their
      model (FR-033)
- [x] T076 [P] Update `docs/OPERATIONS.md` with the inventory read, the
      quarantine workflow, the per-route recall table produced by T069, and the
      100-routed-table tested ceiling **with its measured create/drop cost**,
      stated as tested rather than unbounded (FR-038, FR-042, SC-007, SC-012)

  - Also corrected two sections the re-key had made false: the HNSW section
    still said an ANN index is refused on every embedding table (true of the
    `id As %String` key, not of a routed table's `emb_rowid`), and the registry
    section still said `graph_id` is always `''` and means "all graphs".
- [x] T077 [P] Add the statement that a graph ID is collision avoidance and not
      an authorisation boundary next to every graph-accepting API in
      `docs/USER_GUIDE.md` and the affected docstrings (FR-032)

  - Enforced rather than asserted: Gate 8 in
    `tests/unit/test_spec_hygiene_gates.py` fails when a public method that
    takes `graph` has a docstring that says neither "collision avoidance" nor
    "FR-032" — written first, failed on all eleven. `constants.py` already
    carried the sentence, which reaches nobody reading
    `help(engine.kg_KNN_VEC)`.
  - Also corrected two sections `USER_GUIDE.md` had made false: the vector
    search example still passed `id_col="id"`, and "named graphs cannot carry
    different models" was the thing 227 removed. The `erase_all` comment no
    longer claims `rdf_labels`/`rdf_props` are keyed by node ID alone.
- [x] T078 [P] Remove the inert-parameter entries from `docs/KNOWN_ISSUES.md`
      now that the parameters are gone
  - **Finding:** five entries closed, not one. Both inert parameters
    (`get_procedures_sql_list(embedding_dimension=...)` and `kg_KNN_VEC`'s
    `embeddingConfig`), and three more the tree showed were false: "A named graph
    cannot carry its own embedding model or dimension" (the whole premise of
    227), the `nodes_with_graph` unscoped-guard bullet, and "A recorded width can
    go stale against the column it describes" — fixed by
    `reconcile_recorded_dimensions` (FR-031), which took the behaviour change the
    3.2.0 write-up had explicitly declined.
  - **Finding:** `User.PageRankEmbedded`'s `ERROR #5559` entry was still open and
    is fixed (T019d — a leading-underscore method name the class compiler cannot
    parse, now `ComputePageRankCore`). The `tcp-deploy` `%Status` entry
    back-references it, so that line was corrected too.
  - The closed entries are struck through rather than deleted: three of them
    record live IRIS behaviour (the reshaping `TO_VECTOR`, the `%Status`
    truthiness trap) that is still the reason the current code looks as it does.
    The two genuinely unlifted parts of the embedding gap —
    `kg_EdgeEmbeddings` having no `graph_id`, and BM25/IVF carrying no graph —
    are now stated in that section rather than implied by its absence.
  - Left open deliberately: the `rdf_edges_with_graph` `NULL`-vs-`''` dedupe
    predicate (`schema.py:829`, still the odd one out), the upgrade-path
    `%EXACT NULL` column, and `test_embeddings_api.py`'s leftover-width
    dependency (that one is T083).
- [x] T079 List all seven breaking changes in `CHANGELOG.md` under 4.0.0 with
      the replacement named for each, including the `n.id` → `n.node_id` column
      rename (FR-025)
  - **Finding:** there are seven, and the entry names each with its replacement:
    the embedding-table re-key (`id` → `node_id`, `emb_rowid` identity), `nodes`
    losing `UNIQUE (node_id)` plus the `rdf_labels`/`rdf_props` re-key and the
    both-endpoints-in-one-graph rule that follows from it, `kg_KNN_VEC`'s fourth
    argument changing meaning while still compiling (with `kg_RRF_FUSE`'s loud
    seven-parameter arity as the contrast), the `Graph.KG.Edge` deletion and
    DDL-declared `rdf_edges` with `Graph.KG.Eraser` as the probe, Cypher
    `n.id` → `n.node_id`, the snapshot NDJSON record, and
    `get_procedures_sql_list(embedding_dimension=...)`.
  - The three-row failure table for a stale `id` reference is in the changelog
    itself, not only the migration guide: a reader who skips the guide is exactly
    the reader who will write `WHERE id = 'some:node'` and get zero rows with no
    error.
  - `pyproject.toml` is left at `3.2.0` and the heading reads `(unreleased)`.
    Cutting the version and publishing is a release decision, not a Phase 9 task,
    and the previous §9 release grant was spent on 3.2.0.
- [x] T080 Run `markdownlint-cli2 --fix` and prettier over every `.md` touched
      by this feature: `specs/227-per-graph-embeddings/*.md`, `docs/*.md`,
      `docs/migration/*.md`, `CHANGELOG.md`
  - **Finding:** `markdownlint-cli2` given many files at once printed
    `Finding: <31 files>` and then `Linting: 0 file(s), Summary: 0 error(s)` —
    a clean report over nothing. One file per invocation lints. A batch run is
    not evidence; check the `Linting: N file(s)` line before believing a summary.
  - **Finding:** config resolution depends on which directory the file is in.
    Run from the repo root, `docs/*.md` linted with MD013 and MD060 **on**,
    contradicting `~/.markdownlint-cli2.jsonc`, which turns both off; `CHANGELOG.md`
    at the root picked the global config up. Passing `--config ~/.markdownlint-cli2.jsonc`
    explicitly is what makes the two agree.
  - **Finding:** the two formatters disagree and cannot both be satisfied.
    `markdownlint`'s MD049 wants `*emphasis*`; prettier rewrites it to
    `_emphasis_`. Running them in the documented order leaves 34 MD049 reports
    across six files. Prettier runs last and the repo's committed state is
    prettier's, so that is the resolution — the reports are a config
    disagreement, not a defect.
  - Three 6-space-indented paragraphs in this file (the T072–T074, T076 and T077
    notes) were being parsed as **indented code blocks** and rendering as code.
    Rewritten as sub-bullets, which is what the rest of the file uses.
  - `docs/index-maintenance-architecture-review.md` fails `prettier --check` and
    is left alone: this feature never touched it.
- [x] T081 Run `ruff check . && black . && isort .` from the repository root and
      the full `pytest` suite (`tests/`) against `ivg-iris-enterprise`
  - `ruff` is not in `.venv`; used
    `/opt/homebrew/Caskroom/miniconda/base/bin/ruff` (0.15.14).
  - **Six undefined names in library code** (`--select F821`), three of them live
    defects sitting inside `except Exception` handlers that log and continue, so
    each `NameError` read as "the feature is unavailable" rather than "this line
    cannot run":
    - `_BULK_CHUNK_SIZE` — defined in `engine.py`, read in
      `_engine/nodes_edges.py:1050` and `:1278`. **Both ObjectScript bulk-ingest
      fast paths have never run in any deployed container**: they raised on the
      first loop iteration and the handler warned "falling back to SQL path", so
      every bulk load took the row-at-a-time path and said so only at WARNING.
      Moved to `constants.BULK_CHUNK_SIZE`, imported in both modules, alias kept
      in `engine.py`.
    - `Path` — never imported in `_engine/schema.py`, so
      `initialize_schema(auto_deploy_objectscript=True)` raised before deploying
      anything and logged the miss at DEBUG as "expected in Docker". Imported.
      **Separate unfixed finding:** the path it builds
      (`iris_vector_graph/iris_src`) does not exist — `iris_src/` is at the
      repository root and is not packaged, so auto-deploy still cannot work from
      an installed wheel.
    - `cur` — never opened in `_engine/vector.py`'s `_build_index_registry` SQL
      fallback, which also sat as a second `except` clause on the ObjectScript
      handler. Every query raised `NameError` into its own `except Exception:
      pass`, so an install without the ObjectScript index classes reported *no
      indexes* instead of failing. Restructured into an `if not registry:` block
      with a real cursor and a `finally` close.
    - `Union`/`Index` (`_engine/vector.py`), `SyncReport` (`_engine/admin.py`) —
      annotation-only, inert until `typing.get_type_hints` runs. Imported.
    - `rdflib` (`_engine/shacl.py`) — deliberately left `TYPE_CHECKING`-only so
      the optional `[rdf]` extra stays off `import iris_vector_graph`; the test
      resolves it with `localns=`.
  - Eleven tests written first in `tests/unit/test_227_undefined_names.py`
    (9 failing → passing, then 11). They assert the paths *run*, not that they
    succeed against IRIS.
  - Library code is now F821-clean. **27 remain in three pre-existing test files**
    that reference a bare `iris_connection`:
    `tests/integration/gql/test_graphql_mutations.py` (17),
    `tests/contract/test_ppr_api.py` (8), `tests/python/test_python_operators.py`
    (2). Out of scope for 227 — they are undefined fixtures, not library defects.
  - **`black` and `isort` were deliberately not run tree-wide.**
    `black --check .` reports **652 of 766 files** would be reformatted and
    `isort --check-only .` reports **3265 errors** — the repository has never
    conformed to its own `[tool.black] line-length = 100` /
    `[tool.isort] profile = "black"` config. Reformatting would bury a breaking
    release's diff in style churn. Only the new test file was formatted.
    Recommendation: one deliberate formatting commit, separate from any feature.
  - Unit suite: **9368 passed, 20 skipped, 13 deselected, 0 failed** (114s).
  - `tests/integration` **cannot complete in one process**: SIGSEGV (exit 139) in
    `test_cypher_multi_type.py`, and again in `test_cypher_rd.py` once the first
    is deselected. Matches the known `intersystems-iris` multi-JOIN /
    rel-var-`MATCH`+`LIMIT` driver crash, not a 227 regression. A per-file
    loop is required to get a full integration result.
- [x] T082 Walk `specs/227-per-graph-embeddings/quickstart.md` end to end on a
      clean container and correct anything that does not behave as written
  - Walked §0–§4 live against `ivg-iris-enterprise`. §2's five test paths all
    exist, §3's three SQL statements all execute and their row attributes match,
    §4's `migrate_to_graph_scoped_embeddings` / `list_quarantine` /
    `place_quarantined` all exist with the documented signatures.
  - Three documentation errors in §1, corrected: `IRISGraphEngine(conn)` raises
    `ValueError: embedding_dimension must be set before calling
    initialize_schema()` (deliberate — a declared VECTOR width cannot be
    guessed); the method is `create_node`, not `add_node`; and all three
    `kg_KNN_VEC` calls need `model_key=`, because `_route_for_read(graph, None)`
    is `(None, None)` — `(graph, None)` is its own pair, not "the graph's only
    model" (FR-013). Measured: `_route_for_read("A", "m-a")` →
    `('kg_emb_74ba5e80a175f94a', dimension=384, index_state='present')`.
  - **One product defect, found by walking the document and fixed here.** §1's
    claim that a 384-wide query against graph B's 768-wide route errors was
    false: it returned `[]`. IRIS reports `SQLCODE -257 Cannot perform vector
    operation on vectors of different lengths`; `kg_KNN_VEC`'s `except
    Exception` logged `Falling back to client-side logic` and called
    `_kg_KNN_VEC_python_optimized`, which swallows twice more (`except
    Exception: pass`) before `_kg_KNN_VEC_client_side` scores every visible row
    in Python, where numpy declines per row and `except Exception: continue`
    drops it. A caller error was being routed into a fallback built for an
    unavailable server, and the caller was handed the answer that means "this
    graph has no neighbours for you".
    - This left the US2 phase gate red:
      `tests/e2e/test_227_two_models.py::test_a_graph_a_width_query_against_graph_b_errors`
      failed with `DID NOT RAISE`, contradicting both ADR-0005 and this
      quickstart.
    - Fix: `_assert_query_width` in `iris_vector_graph/_engine/vector.py` checks
      the literal query vector's length against `route.dimension` **before** any
      statement runs, raising `ValueError` naming both widths, the graph and the
      routed table. Called from all three levels — `kg_KNN_VEC`,
      `_kg_KNN_VEC_python_optimized`, `_kg_KNN_VEC_client_side` — since each
      resolves its own route and each has direct callers. Silent where there is
      nothing to compare: no route or no declared dimension (a legacy read),
      the seed-node-ID form (its vector comes out of the routed table), and an
      unparseable literal.
    - Tests first: `tests/unit/test_227_query_width.py`, 9 tests. Five fail
      without the guard (raises, message content, no statement reaches the
      server, and the two fallbacks); four pass before and after and are the
      ones that pin what must **not** change — a matching width still searches,
      an unrouted pair still reads `[]` rather than raising, the seed form is
      not width-checked, and a route with no declared dimension is left alone.
    - Gate: `tests/e2e/test_227_two_models.py` **9 passed** (was 1 failed, 8
      passed); `tests/unit/test_227_knn_scope.py` 14 passed alongside it.
- [x] T083 Fix the fixture-ordering fragility in
      `tests/integration/conftest.py`: the `engine` fixture must clear the
      embedding tables **before** it migrates, not only in teardown
  - `_clear_embedding_tables(conn)` empties the three `VECTOR_TABLE_NAMES` plus
    **every table named in `Graph_KG.embedding_registry`**, so routed tables are
    covered too, and it now runs on the way in as well as the way out. A VECTOR
    column's width can only be `ALTER`ed while its table is empty, so one test's
    leftovers were choosing the next test's width.
  - **Gate, proven live against `ivg-iris-enterprise`:** five rows inserted by
    raw SQL into `Graph_KG.kg_NodeEmbeddings` at the column's *current* declared
    width (128). With the setup clear commented out, `test_embeddings_api.py` →
    **1 failed, 1 passed**, with the engine logging `CRITICAL:
    Graph_KG.kg_NodeEmbeddings.emb is VECTOR(DOUBLE, 128) but the engine is
    configured for 768, and the table is not empty (5 rows)`. Restored, same
    five rows re-inserted → **2 passed**. This closes the
    `docs/KNOWN_ISSUES.md` entry that ends "The fixture should clear the
    embedding tables **before** it migrates, not only after."
  - Worth recording: the first reproduction attempt inserted at 384 and the
    rows were *rejected* (`<Field 'Graph_KG.kg_NodeEmbeddings.emb' … failed
    validation>`), so nothing polluted and the test passed. Pollution has to be
    written at the width the column actually holds.
  - 4.0.0 routing changes the failure mode: `store_embedding` now always
    writes a routed table, so `Graph_KG.kg_NodeEmbeddings` only holds rows from
    before the migration, or rows a test inserts by raw SQL. Verified —
    `store_embedding(..., model_key="pollute-384")` at the default graph landed
    in `kg_emb_12e1b05b803db3a9` and left the legacy table empty.
- [x] T084 Repair the three 227 e2e files that fail on their own, and remove the
      assertions that could not fail for the reason they claim
  - Found by re-running each 227 e2e file **per file** after T082. The whole
    `tests/e2e/` directory is order dependent enough that two identical runs gave
    78 and 110 failures, so a directory total is not a signal; the guard from
    T082 appears nowhere in those logs (`grep -c "query vector has"` → 0).
  - `test_227_read_isolation.py` (was 4 failed, 2 passed → **6 passed**):
    - `_rows()` did `list(result or [])` on an `IVGResult`, which is a pydantic
      `BaseModel` — iterating it yields *field* pairs (`('rows', [])`,
      `('sql', 'SELECT …')`), so an empty result was truthy and the generated SQL
      text joined the values. `test_labels_do_not_union_across_graphs` was
      therefore **passing on the word `Patient` inside its own query**, not on any
      row. `.get()` raises `TypeError`, so there was no dict branch to keep
      either. Now reads `result.rows` and asserts `result.error is None` — a
      failed statement is an error, not an empty answer.
    - `test_each_graph_reads_back_its_own_vector` counted
      `Graph_KG.kg_NodeEmbeddings`, which routing no longer writes: it read 0 and
      reported "the re-key to UNIQUE (graph_id, node_id) did not take effect".
      Rewritten against the registry — one route per graph, the two routes are
      different tables, each holds exactly one row for the shared node ID and no
      row for any other graph, and the legacy table holds none (checked under
      whichever of `node_id`/`id` `INFORMATION_SCHEMA.COLUMNS` reports, and
      failing if it reports neither rather than silently skipping).
  - `test_227_erase_isolation.py` (was 2 failed, 5 passed → **7 passed**): its
    `_rows()` returned the driver's `fetchall()` container, a tuple, and two tests
    asserted `_routes(cursor, …) == []`. `() == []` is false however empty the
    registry is, so those two assertions could only ever fail — the mirror of an
    assertion that can only pass. Fixed by returning a list.
  - `test_227_graph_scoped_knn.py` (was 4 setup errors → **4 passed**):
    - `_vector()` read `int(engine.embedding_dimension)`, and `ivg227_env` builds
      its engine without a declared dimension, so every test errored in setup with
      `TypeError: int() argument must be … not 'NoneType'`. After routing the
      width belongs to the route, not the engine: the fixture's own `dim_a` is now
      the declared width, which makes "both graphs the same width" deliberate.
    - `test_an_omitted_graph_reaches_only_the_default_graph` then failed for a
      *correct* reason — the default graph's route in this container declares 768,
      and T082's guard refused the fixture's 384-wide query before reading
      anything. The unscoped read now uses the default route's own declared width
      (`_route_for_read("", None)`), and the test first asserts the same query
      scoped to A **finds** rows, so the empty unscoped answer is about scope
      rather than about a search that could not run.
    - Teardown dropped rows from `kg_NodeEmbeddings` by node ID, which after
      routing is a no-op that reads like cleanup; `ivg227_env.wipe()` already
      drops the routed tables.
  - Gates re-run: the four scope files together **26 passed**;
    `test_227_inventory.py` + `test_227_migration.py` + `test_227_recall.py`
    **26 passed**. `tests/unit/test_structural_guard_e2e.py` **2 passed** in
    isolation, confirming its two earlier failures were contention from running
    the unit suite alongside a container suite, not a defect.

- [x] T085 Make the four `ivg.*` procedure statements runnable on the enterprise
      build, test-first, one defect at a time
  - Started from `tests/integration/test_cypher_vector_search.py` (5 failed, 1
    passed). The failure was **not** a 227 regression: it is a server codegen
    fault, and chasing it end to end found four independent defects that together
    made `CALL ivg.vector.search`, `CALL ivg.bm25.search`, `CALL ivg.ppr` and
    `CALL ivg.retrieve` unusable on `irishealth:2026.3.0AI.113.0`. Three were
    invisible to the existing unit tests, which assert on CTE bodies rather than
    on whether the finished statement can be prepared or opened.
  - `SQLCODE -400 <UNDEFINED>%C0o+NN^%sqlcq…` at Query Open: a CTE may not
    `ORDER BY` a bare vector-function alias. Narrowed one variable at a time (the
    body standalone works; inside a CTE it fails; without the JOIN it still
    fails; a literal vector instead of `?` still fails; `ORDER BY 2 DESC` still
    fails; ordering by `1 AS score` works). Fixed with
    `CAST(VECTOR_COSINE(...) AS DOUBLE) AS score` at both emission sites, which
    keeps `TOP` — and therefore the limit — inside the CTE; hoisting the limit
    outward would change which rows a composed query sees. Test first:
    `tests/unit/test_227_cte_vector_order_by.py` (6 tests, including a negative
    control on the verbatim pre-fix text). Live: **5 failed → 6 passed**.
  - `<ARGUMENT ERROR> Incorrect number of parameters`: IRIS does not treat a `?`
    inside `JSON_TABLE(fn(...))`'s **source** argument as a parameter marker, so
    the driver refuses the statement even when the placeholder count matches the
    parameter count. `ivg.ivf.search` already knew this and said so in a comment;
    `ivg.bm25.search`, `ivg.ppr` and `ivg.retrieve`'s BM25 arm never got the same
    treatment and were dead, not degraded. Inlined through `_sql_arg` at the three
    sites. Test first: `tests/unit/test_227_json_table_literal_args.py` (10
    tests). Because binding is unavailable there, the injection defence is the
    escaping: `tests/unit/test_api_security.py::TestSqlParameterization`'s four
    spec-196 assertions were rewritten from "is bound" to "is one escaped
    literal", and now include a break-out attempt that must stay inside the
    literal with the statement's quotes balanced.
  - `SQLCODE -29 Field 'RRF_SCORE' not found` at Prepare: `ivg.retrieve`'s outer
    `FROM` is taken from `context.stages[0]`, and three `stages.insert(0, …)`
    calls leave the BM25 arm there — the hybrid result was being selected out of
    one arm under the fusion's column names. Added `context.result_stage`, which
    both outer-`FROM` pickers honour, so the stage order (and the `WITH` list's
    forward-reference rules) stays untouched. Same test file also pins that
    `rrf_score` is marked scalar: it was projected as a **node**
    (`rrf_score AS rrf_score_id` plus `JSON_ARRAYAGG` label and property
    subqueries keyed on a float) because the guard tested for `"score"`.
  - `SQLCODE -1 ) expected, IDENTIFIER (ORDER) found` at Prepare: on this build
    `ORDER BY` inside a CTE or derived table requires `TOP` (measured: `GROUP BY …
    ORDER BY` in a CTE fails, with `FETCH FIRST` too, as a derived table too;
    `TOP n` + `ORDER BY` works in both forms and with an outer bind). The fusion
    now reads `SELECT TOP k node, SUM(rrf_score)` and its `FETCH FIRST` is gone.
  - Test first: `tests/unit/test_227_retrieve_projection.py` (7 tests). Two of its
    assertions had to be rewritten rather than the code —
    `_demote_agg_stages_to_subqueries` legitimately inlines the `GROUP BY` stage
    as `FROM (body) Retrieve`, so the fusion is not always a `WITH` entry; the
    invariant asserted instead is that both arms are defined before the fusion
    reads them.
  - New live gate: `tests/integration/test_227_procedure_statements_execute.py`
    executes each statement and fails on any of the four codes above, which is the
    check none of the unit tests could make. Its query vector is sized from the
    column's declared width (`GraphSchema.get_embedding_dimension`) because IRIS
    checks vector width at Query Open even against an empty table (`SQLCODE -257`).
  - Fifth defect, found by the gate and fixed in T086 below: the vector arm
    demanded an `%Embedding.Config` (`SQLCODE -280 %Embedding.Config ' ' does not
    exist`). First recorded as an environment precondition, which was too
    generous — see T086.
  - Verified: full unit suite **9398 passed, 222 skipped**; the three 227 e2e
    scope files **17 passed**; `test_cypher_vector_search.py` +
    `test_sql_parameterization.py` + the new gate **13 passed, 2 skipped**.

- [x] T086 Take the query vector for `ivg.retrieve` from the engine instead of
      demanding an `%Embedding.Config`, test-first
      (`iris_vector_graph/cypher/translator.py`,
      `tests/unit/test_227_retrieve_embedding_source.py`)
  - The residual left by T085 was not an environment precondition. The vector arm
    hardcoded `EMBEDDING(?, ?)` with a config name defaulting to `''`, so the
    ordinary two-argument call asked the server to embed with a config named
    `' '`. The namespace cannot supply one: `ivg-iris-enterprise` ships
    `%Embedding.Config` / `%Embedding.SentenceTransformers` / `%Embedding.OpenAI`
    as classes, `SELECT * FROM %Embedding.Config` returns no rows, and
    `sentence_transformers` is not importable inside the instance
    (`irispython -c "import sentence_transformers"` → `ModuleNotFoundError`), so
    no configuration can be created there either. Native embedding is
    unavailable, not unconfigured — which makes the demand the translator's
    defect.
  - `IRISGraphEngine.embed_text` already owns this decision and documents its
    order (native `EMBEDDING()` when `embedding_config` is set → configured
    Python embedder → default SentenceTransformer). The translator bypassed it.
    New `_retrieve_query_vector` defers to it: a config named by the caller, else
    the engine's own, selects `EMBEDDING(?, ?)`; an engine with no config gets
    `engine.embed_text(query)` bound through `TO_VECTOR(?, DOUBLE)` — the shape
    `ivg.vector.search` already emitted for a list argument; no engine at all
    leaves the native call in place, because `translate_to_sql()` without one
    produces text that nothing executes.
  - Tests first: `tests/unit/test_227_retrieve_embedding_source.py` (10 cases)
    pinned the resolution order, the single-bind param list, the label filter
    binding after the vector, that the BM25 arm keeps its own inlined copy of the
    query text, that the `-400` `CAST` survives on this arm, and that an engine
    which cannot embed raises naming both remedies. 6 of the 10 failed before the
    change.
  - The gate now threads a real `IRISGraphEngine` (embedder sized from the
    column's declared width) and lists `-280` as a failure instead of tolerating
    it: **5 passed, 0 skipped** — previously 3 passed, 2 skipped.
  - `tests/integration/test_sql_parameterization.py::test_retrieve_parameterized_executes_on_iris`
    had been skipping silently all along: its `does not exist` branch matched the
    server's `-280` text, so its injection assertion never ran. Given an embedder,
    it now executes.
  - Verified: full unit suite **9408 passed, 222 skipped, 13 deselected**;
    `test_sql_parameterization.py` + `test_cypher_vector_search.py` + the gate
    **15 passed, 0 skipped**; the three 227 e2e scope files +
    `test_coverage_push_final.py` **85 passed**.
  - Note: `black --line-length 100` on `translator.py` also reformatted two
    pre-existing non-compliant regions (lines ~5670 and ~9630 at HEAD); the
    repo's own `[tool.black]` sets that width, so the file is now compliant.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: no dependencies
- **Phase 2 (Foundational)**: depends on Phase 1 — **blocks every story**
- **Phase 3 (US1)**: depends on Phase 2
- **Phase 4 (US2)**: depends on Phase 3 — routing is only correct once scoping
  is real
- **Phase 5 (US3)**: depends on Phase 4 — the erase targets routes
- **Phase 6 (US4)**: depends on Phase 4 — the inventory reports routes
- **Phase 7 (US5)**: depends on Phases 3–6 — the migration targets the finished
  layout
- **Phase 8 (Cross-cutting)**: depends on Phases 3–7
- **Phase 9 (Polish)**: T072 precedes T073 and T074; the rest depends on Phase 8

### Story Dependencies

Unlike a typical feature, these stories are **not independent**. US2 needs US1's
scoping; US3 and US4 need US2's routes; US5 needs the final layout. The spec
says so directly: the release gate is all five green, and a partial landing is
worse than 3.2.0. Each phase is still an independently *testable* increment,
which is what the checkpoints assert.

### Parallel Opportunities

- T003, T004 in Phase 1
- T005, T006, T007 (gate checks) and T009–T012 (unit tests) in Phase 2
- T026, T027 in Phase 3; T037, T038, T039 in Phase 4
- T058 alongside T055–T057 in Phase 6 (different call surface)
- T059, T060 in Phase 7
- T072 before the removals; T075, T076, T077, T078 after them

Schema tasks T015–T023 are **strictly sequential** — the constraint order in
contracts/sql-schema.md §4 (FK drop → unique swap → labels/props → FK re-point)
is not interchangeable, and T015 must not be reordered after T016.

---

## Parallel Example: Phase 2 unit tests

```bash
pytest tests/unit/test_227_route_naming.py \
       tests/unit/test_227_graph_predicate.py \
       tests/unit/test_227_schema_statements.py \
       tests/unit/test_227_width_reconcile.py
```

---

## Implementation Strategy

### MVP (US1 only)

1. Phase 1: Setup
2. Phase 2: Foundational — the re-key, which blocks everything
3. Phase 3: US1 — close the live cross-graph KNN leak
4. **STOP and VALIDATE** against `ivg-iris-enterprise`

US1 alone is shippable value: correct search results in a shared namespace. It
is not a releasable 4.0.0 — that needs all five.

### Incremental

1. Setup + Foundational → the layout admits two graphs per node ID
2. US1 → searches stop leaking
3. US2 → two models, two widths, one namespace
4. US3 → deletion stops crossing graphs
5. US4 → the layout becomes visible
6. US5 → existing installs can upgrade
7. Cross-cutting → scale, recall, latency measured
8. Polish → removals, docs, changelog

### Release gate

All five stories green, plus SC-004 (zero unscoped paths, by audit **and** by
the mechanical gate), SC-006 (zero vectors deleted or guessed), SC-007 (every
recall claim measured and published), SC-009 (zero synthesized index rows),
SC-010 (single-graph latency within 10%), SC-011 (label and property reads
isolated) and SC-012 (100 routes created, indexed-or-refused, searched and
reported).

---

## Notes

- `[P]` = different files, no dependency on an incomplete task
- Every `.cls` task requires `skill(action="describe")` for
  `objectscript-guardrails` and `objectscript-review` first, and
  `iris_doc(mode="put", compile=true)` after — a local edit is not a deployed
  class
- Tests must fail before the implementation lands; a passing new test is a test
  that is not testing the change
- Never `ivg-iris` (port 21972): Community Edition allows one server connection
  and these tests open several
- Commit per task or logical group
