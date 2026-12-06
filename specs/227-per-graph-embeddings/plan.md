# Implementation Plan: Per-Graph Embedding Configuration

**Branch**: `227-per-graph-embeddings` | **Date**: 2026-09-19 | **Spec**:
[spec.md](./spec.md)\
**Input**: Feature specification from
`specs/227-per-graph-embeddings/spec.md`

**Artifacts**: [research.md](./research.md) · [data-model.md](./data-model.md) ·
[contracts/python-api.md](./contracts/python-api.md) ·
[contracts/sql-schema.md](./contracts/sql-schema.md) ·
[quickstart.md](./quickstart.md)

## Summary

Embeddings are the last unscoped storage path in the engine: neither node
embedding table carries a `graph_id`, no write or read takes a graph, and
`uq_nodes_nodeid UNIQUE (node_id)` means one entity cannot hold two vectors. A
KNN in a shared namespace returns other graphs' neighbours, and running two
embedding models means running two namespaces.

The approach, resolved by measurement in Phase 0:

1. **Scope the paths.** `graph_id` on both embedding tables and on `rdf_labels`
   / `rdf_props`; a graph parameter on every write, read and search, including
   the embed queue and the generic table-and-column helper; a graph predicate in
   the stored procedure body, `COALESCE`-wrapped on both sides because IRIS
   binds an empty host variable as `NULL`.
2. **Re-key `nodes`.** `uq_nodes_nodeid` is an ordinary named index, not an
   IdKey, so it drops in place; the five foreign keys that referenced it are
   redefined against `UNIQUE (graph_id, node_id)`. Composite foreign keys work
   on this build and are enforced (`SQLCODE -121`).
3. **Route per `(graph, model)`.** One physical table per route, named
   `kg_emb_<16 hex of sha256(graph || 0x00 || model)>` because a readable name
   breaks on the 220-character class-name ceiling and on DDL's underscore
   stripping. The registry, whose key already reads `(table_name, graph_id)`,
   becomes the routing table. Route resolution happens in Python — a
   dynamic-`FROM` SQL procedure needs an `EXECUTE` query body and is more moving
   parts than reading one registry row.
4. **Index each route, honestly.** Routed tables get a `BIGINT IDENTITY` primary
   key, which is what makes `CREATE INDEX ... AS HNSW` legal — measured working
   end to end on this build, including a scoped KNN. Index presence is read from
   `%Dictionary.CompiledIndex.TypeClass`, never synthesized, and a refusal is
   recorded with the IRIS error text.
5. **Migrate or quarantine.** A populated 3.2.0 install is moved in place; a row
   whose graph is ambiguous goes to one dedicated quarantine table with its
   width, dtype and reason, and leaves only by explicit operator placement.
6. **Remove the inert parameters.** `embeddingConfig`, `kg_RRF_FUSE`'s
   four-argument call, and `get_procedures_sql_list(embedding_dimension=...)`.

All of it or none of it: a partial landing leaves the schema half-migrated,
which is worse than 3.2.0.

## Technical Context

**Language/Version**: Python 3.10+ (3.11 in `.venv`, 3.13 verified);
ObjectScript on IRIS 2024.1+\
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API);
`iris-devtester>=1.14.0`; `pytest>=7.4.0`. **No new runtime dependency** —
`hashlib.sha256` and `json` from the standard library cover route naming and
canonical serialization.\
**Storage**: InterSystems IRIS. Changed: `Graph_KG.nodes` (unique constraint),
`rdf_labels` and `rdf_props` (gain `graph_id`, re-keyed), `kg_NodeEmbeddings`
and `kg_NodeEmbeddings_optimized` (gain `graph_id`, re-keyed on an integer
identity), `embedding_registry` (four columns, one index). New: one routed table
per `(graph, model)`, `Graph_KG.embedding_quarantine`. New global subscript:
`^EmbedQueue(reqId, "graph")`.\
**Testing**: `pytest` against `ivg-iris-enterprise` (port 31972, namespace
`USER`); unit tests for route naming, identity comparison and migration
bookkeeping; e2e per user story; old-tag fixture for the 3.2.0 upgrade\
**Target Platform**: Linux/macOS host, IRIS in Docker
(`irishealth:2026.3.0AI.113.0`)\
**Project Type**: Single Python library plus ObjectScript sources in
`iris_src/src/`\
**Performance Goals**: A scoped search on a single-graph installation within 10%
of the 3.2.0 scan on the same data (SC-010). Recall of each route's scoped
search measured against an exact scan and published per route (SC-007) —
measured, never assumed.\
**Constraints**: No cross-graph read may be possible by omitting or changing a
parameter (SC-004). No vector deleted by the migration and none placed by guess
(SC-006). `TO_VECTOR` stays unlengthened (ADR-0005). A graph ID is collision
avoidance, not an authorisation boundary, and the docs say so next to every API
that takes one (FR-032).\
**Scale/Scope**: Verified ceiling 50 graphs × 2 models = 100 routed tables
(measured: 5.9 s to create, 1.2 s to drop). Beyond that, unmeasured rather than
promised. 42 functional requirements, 12 success criteria, 5 user stories.

No NEEDS CLARIFICATION remains: the five open questions were settled in the
2026-09-19 clarify session, and the three planning-deferred unknowns (ANN
legality, identifier limits, route-count cost) were resolved by direct
measurement in [research.md](./research.md).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

Against `.specify/memory/constitution.md` v1.3.0:

| Principle                        | Status                   | How this plan satisfies it                                                                                                                                                                                                                                                                                                                                                |
| -------------------------------- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| I. Library-First                 | PASS                     | Everything lands in `iris_vector_graph/` and `iris_src/src/Graph/KG/`. No application-specific path; the migration ships as a library entry point, not a script users must copy.                                                                                                                                                                                          |
| II. Compatibility-First          | **VIOLATED — justified** | A unique constraint is dropped, two tables are re-keyed, two more gain a column, and three parameters are removed. See Complexity Tracking; the break is explicitly approved for 4.0.0 by the spec's own gate.                                                                                                                                                            |
| III. Test-First (Non-Negotiable) | PASS                     | Unit tests precede route naming, identity comparison and migration bookkeeping; each story's e2e is the phase gate and must fail before its implementation lands.                                                                                                                                                                                                         |
| IV. Integration & E2E for IRIS   | PASS                     | Every guarantee is in the storage layout, so all five stories have e2e tests against the live enterprise container. See the gate checklist below.                                                                                                                                                                                                                         |
| V. Simplicity and Clarity        | PASS                     | Route resolution is one registry read plus one generated statement, not a generated procedure per route and not a dynamic-`FROM` `%Query`. The quarantine is one table, not a table per route.                                                                                                                                                                            |
| VI. Grounding Rule               | PASS                     | Every infrastructure detail measured against the live container or read out of the repo; one stale authoritative source found and flagged rather than propagated (see the note below).                                                                                                                                                                                    |
| VII. Cypher Conformance Gates    | PASS via T014            | No file the principle names is edited, but `rdf_labels`, `rdf_props` and `nodes` are re-keyed underneath the SQL the translator generates, so the gate is asserted rather than waived: T014 (`tests/integration/test_227_cypher_after_rekey.py`) runs a label-filtered `MATCH` and the direction-symmetry assertion over the re-keyed tables.                             |
| VIII. Spec-Hygiene Gates         | PASS                     | Gate 1: new fixtures `pytest.fail` on a missing container. Gate 2: T024 runs `compile-all` after the four `.cls` edits and asserts a compile error fails it. Gate 3: T025 asserts the adjacency smoke probe after the `nodes` re-key and extends it to run per graph. Gate 4: T023 adds graph-aware `GraphStore` members and updates `MockGraphStore` in the same commit. |

**Principle IV gate (IRIS-backend feature)** — confirmed:

- [x] A dedicated, named IRIS container: **`ivg-iris-enterprise`**, port 31972,
      managed by `scripts/enterprise-container.sh` / `iris-devtester`
- [x] An explicit e2e phase per user story, as the phase gate — not deferred to
      "polish"
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in every new test file
- [x] No hardcoded ports: resolved through `IVG_PORT` (`tests/conftest.py:162`,
      default `31972`) and the existing container fixtures

> **Principle VI note — resolved by amendment, not by assumption.** Principle VI
> at v1.3.0 pointed at `docker-compose.yml` for "the container name", and the
> plan template quoted `iris_vector_graph` from it. That entry describes a
> different container from the one the tests use:
> `intersystemsdc/iris-community:latest-em` on port 1972, which `README.md`,
> `docs/setup/QUICKSTART.md` and `docs/OPERATIONS.md` publish as the user-facing
> quickstart, and which no test attaches to. Following it literally would have
> put a Community-Edition name (`MaxServerConn=1`) into test code — the
> `ConsumerC-iris` mistake again. Constitution **v1.4.0** splits the authority by
> purpose: the **test** container is read from `tests/conftest.py`
> (`ivg-iris-enterprise`, 31972), and `docker-compose.yml` stays authoritative
> for the **quickstart** container. This plan follows the amended principle. Two
> items found while grounding it and fixed with the amendment: three test sites
> still defaulted `IVG_TEST_CONTAINER` to the stale `ivg-iris`, and Gate 6 in
> `tests/unit/test_spec_hygiene_gates.py` now fails when that variable has more
> than one default. Still open and outside 227: the compose entry claims port
> 1972, which the workspace rule reserves for `ConsumerA-iris` — T007 records
> that one in `docs/KNOWN_ISSUES.md`.

**Post-design re-evaluation (after Phase 1)**: unchanged. The design added no
new project, no new dependency, and no new abstraction layer beyond the route
lookup that FR-011 requires. Principle II remains the single violation, with the
same justification. Phase 1 additionally *reduced* one risk the spec had
flagged: an ANN index turned out to be achievable on this build (research R2),
so FR-018 is a measured capability rather than an aspiration, and the
honest-report path of FR-019/FR-020 covers builds that refuse.

## Project Structure

### Documentation (this feature)

```text
specs/227-per-graph-embeddings/
├── plan.md                      # This file
├── spec.md                      # Feature specification (42 FRs, 12 SCs)
├── research.md                  # Phase 0 — 10 decisions, each measured
├── data-model.md                # Phase 1 — entities, DDL, state transitions
├── quickstart.md                # Phase 1 — how to verify, and what bites
├── contracts/
│   ├── python-api.md            # Phase 1 — call surface, 3.2.0 → 4.0.0
│   └── sql-schema.md            # Phase 1 — DDL, procedures, migration order
├── checklists/
│   └── requirements.md          # Spec quality checklist
└── tasks.md                     # Phase 2 output (/speckit.tasks — not this command)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── schema.py                    # nodes/labels/props DDL, kg_KNN_VEC body,
│                                #   get_procedures_sql_list (parameter removed)
├── _engine/
│   ├── embeddings.py            # store_embedding, store_embeddings, resolve_route (new)
│   ├── vector.py                # kg_KNN_VEC wrapper, vector_search
│   └── schema.py                # embedding_registry, identity enforcement,
│                                #   embedding_inventory (new), width reconciliation
├── migrations/                  # NEW — migrate_to_graph_scoped_embeddings
├── stores/iris_sql_store.py     # graph-aware store protocol surface
├── embedding_identity.py        # identity comparison, now per route
└── engine.py                    # facade: graph kwarg on the public methods

iris_src/src/Graph/KG/
├── kgNodeEmbeddings.cls         # re-keyed: integer IdKey, graph_id, (graph_id,node_id) unique
├── kgNodeEmbeddingsoptimized.cls# same
├── Eraser.cls                   # per-route erase, no node-ID-only deletes
└── EmbedQueue.cls               # ^EmbedQueue(reqId,"graph")

tests/
├── unit/
│   ├── test_227_route_naming.py         # hash stability, identifier limits
│   ├── test_227_identity_per_route.py   # conflict naming the graph
│   └── test_227_migration_bookkeeping.py# placement/quarantine accounting, idempotence
├── e2e/
│   ├── test_227_graph_scoped_knn.py     # US1 gate
│   ├── test_227_two_models.py           # US2 gate
│   ├── test_227_erase_isolation.py      # US3 gate
│   ├── test_227_inventory.py            # US4 gate
│   ├── test_227_migration.py            # US5 gate
│   ├── test_227_scale.py                # 50 graphs × 2 models
│   └── test_227_recall.py               # recall per route vs exact scan
└── fixtures/snapshots/                  # committed 3.2.0-shaped fixtures

docs/
├── OPERATIONS.md                # inventory, quarantine, index reporting
├── KNOWN_ISSUES.md              # inert-parameter entries removed
└── migration/v4.0.0.md          # NEW — upgrade path, quarantine resolution
```

The test list above is illustrative; `tasks.md` is authoritative for the full
set, including the read-isolation, Cypher-after-re-key, removals and scale
tests.

**Structure Decision**: Single-project layout, unchanged. The Python library
stays the only public surface (Principle I); the one new package is
`iris_vector_graph/migrations/`, which exists because the 4.0.0 upgrade is a
multi-step data movement that must be re-runnable and reportable — not a
`schema.py` helper. ObjectScript changes stay inside the existing `Graph.KG.*`
classes.

## Complexity Tracking

| Violation                                                                                                                                                  | Why Needed                                                                                                                                                                                                                                                            | Simpler Alternative Rejected Because                                                                                                                                                                                                                                                                                                                                                  |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Principle II** — breaking change: `uq_nodes_nodeid` dropped, both embedding tables re-keyed, `rdf_labels`/`rdf_props` re-keyed, three parameters removed | `UNIQUE (node_id)` is precisely the constraint that makes one entity unable to hold two vectors. While it stands, per-graph embeddings are impossible and the cross-graph KNN leak cannot be closed. The spec targets 4.0.0 and gates on all of it shipping together. | An additive path was considered and rejected: a parallel `graph_id` column with the old constraint left in place cannot admit a second row for the same node, so it delivers nothing. Keeping `embeddingConfig` as a "now load-bearing" parameter was rejected because a procedure with a fixed `FROM` cannot select a route with it — it would stay a lie with better documentation. |
| One physical table per `(graph, model)` — table and index count grows multiplicatively                                                                     | A declared `VECTOR(DOUBLE, n)` enforces its width at INSERT, so one column cannot hold two widths. A route holding exactly one graph also means a scoped search needs no graph predicate over its index, so recall is exact rather than post-filtered.                | One table per model with `graph_id` inside it was the alternative (settled in clarification Q2). Rejected: a graph predicate on top of an approximate index degrades to post-filtering, which changes recall — the exact outcome the spec refuses to assume. The cost is visibility, which FR-038 and the inventory address.                                                          |
| A dedicated `embedding_quarantine` table                                                                                                                   | A row whose graph cannot be established has no graph, so it cannot live in a routed table without contradicting FR-037. It must stay readable and resolvable rather than being deleted or guessed into a graph.                                                       | A `state = 'quarantined'` flag inside each routed table was rejected: it puts graph-less rows in graph-scoped tables, and one forgotten predicate makes them searchable. Deleting them was rejected outright — FR-026 forbids losing a vector.                                                                                                                                        |

## Phase status

- [x] Phase 0 — research complete, all unknowns resolved by measurement
- [x] Phase 1 — data model, contracts, quickstart written; agent context updated
- [ ] Phase 2 — `/speckit.tasks` (not produced by this command)
