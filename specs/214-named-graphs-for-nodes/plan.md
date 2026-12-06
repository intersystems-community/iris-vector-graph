<!-- markdownlint-disable MD013 -->

# Implementation Plan: Named Graphs for Nodes

**Branch**: `214-named-graphs-for-nodes` | **Date**: 2026-09-06 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `/specs/214-named-graphs-for-nodes/spec.md`

## Summary

Four concurrent bugs — `delete_edge` graph-blindness, `^NKG` graph-ignorance, Cypher `CREATE`/`MERGE` graph-blindness, and no node graph dimension for ledger reconstruction materialization — all share a single root cause: nodes have no `graph_id` column. This plan adds the column (with `''` as the default-graph sentinel), changes the adjacency globals layout to include a graph subscript, fixes the two Cypher DML bugs, extends `drop_graph` and `delete_edge`, and adds a `graph=` parameter to `import_graph_ndjson`. Existing callers see no change. The `__graph` pseudo-property rows in `rdf_props` are migrated away.

The blast radius is large (14 ObjectScript classes, 3 Python files for the `^KG` layout change alone) but the change is mechanical and concentrated in the adjacency layer. The schema migration path has one uncertainty: IRIS SQL may not support PK replacement in place; plan Phase 2 must verify and implement table recreation if needed.

## Technical Context

**Language/Version**: Python 3.10+ (3.11 in `.venv`, 3.13 verified); ObjectScript on IRIS 2024.1+ (enterprise test image `irishealth:2026.3.0AI.113.0`)
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API); no new runtime dependency.
**Storage changes**:

- `Graph_KG.nodes`: new `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` column; PK changes from `(node_id)` to `(node_id, graph_id)`; new `UNIQUE(node_id)` to preserve FK compatibility.
- `^KG("out"/"in"/"deg"/"degp")`: new graph subscript → `^KG("out", graph, 0, s, p, o)`.
- No changes to `rdf_labels`, `rdf_props`, `rdf_edges`, `kg_NodeEmbeddings` schema (only data migration for `rdf_props.__graph`).
**Testing**: `pytest>=7.4` with `iris-devtester>=1.18.1`; enterprise container `ivg-iris-enterprise` (port 31972) via `iris_connection` fixture; Principle VII gate test must be updated.
**Target Platform**: IRIS server + Python client (same as spec 213).
**Performance Goals**: `create_node(graph='g')`, `delete_edge(s, p, o, graph='g')`, and `import_graph_ndjson(path, graph='g')` within 2× of their no-graph counterparts (SC-007). `sync()` after layout change within 10% of pre-214 baseline.
**Constraints**: Backward-compatible defaults. No translator change may increase the `@wip` count. `delete_edge(s, p, o)` default changes to default-graph-only (FR-006); this is the one documented breaking change. Schema changes require constitutional approval (see Constitution Check).

## Constitution Check

| Principle | Status | Evidence |
| --- | --- | --- |
| I. Library-First | PASS | All code changes in `iris_vector_graph/` and `iris_src/src/Graph/KG/`. |
| II. Compatibility-First | PASS with exception | Additive defaults throughout. One documented breaking change: `delete_edge` default scope changes from cross-graph to default-graph-only (FR-006/007). Migration guide entry required. |
| III. Test-First | PASS (plan) | Every phase begins with failing unit tests, then failing integration tests, then implementation. |
| IV. IRIS E2E | PASS | Container `ivg-iris-enterprise`, host port 31972, `scripts/enterprise-container.sh`; `iris_connection` fixture; `SKIP_IRIS_TESTS` defaults `"false"`; no hardcoded ports. |
| V. Simplicity | PASS with justification | `^KG` layout change is the only complex piece; justified by the wrong-answer bug in multi-tenant queries and the direct path chosen (Option A from clarification Q2). |
| VI. Grounding | PASS | Container: `docker-compose.yml:14`; port: `scripts/enterprise-container.sh:14`; version: `pyproject.toml:7`; schema prefix: `engine.py:166-182`; fixtures: `tests/conftest.py`. |
| VII. Cypher Conformance | **GATE — triggered** | Translator `_create_node_literal`, `_create_node_from_alias`, `translate_merge_clause`, and edge CREATE all change. Direction-symmetry test must be re-run with a graph-scoped variant. See plan Phase 4. |
| Additional: schema change approved | **BLOCKED — approval required** | `nodes.graph_id` column + PK change + `^KG` global layout change. Both require explicit approval before implementation. |
| Additional: no `iris-vector-rag` dependency | PASS | None added. |

**Post-design re-check**: No translator change on the SELECT path (only DML); the plan adds the required graph-scoped direction-symmetry test. The schema-change approval gate is the only blocker.

## Project Structure

### Documentation

```text
specs/214-named-graphs-for-nodes/
├── plan.md          # This file
├── spec.md          # Feature spec (5 stories, 19 FR, 7 SC)
├── research.md      # R1–R7 decisions from code inspection
├── data-model.md    # Storage layout, migration DDL, API signatures
├── contracts/api-changes.md
├── quickstart.md
└── tasks.md         # /speckit.tasks output (not created here)
```

### Source Code

```text
iris_vector_graph/
├── _engine/
│   ├── nodes_edges.py       # create_node, delete_edge (+graph, +all_graphs), drop_graph (extended), import_graph_ndjson (+graph)
│   ├── snapshot.py          # ^KG subscript prefix update
│   └── admin.py             # ^KG native reads: add graph subscript
├── schema.py                # initialize_schema(): nodes migration, nodes_migration(), ensure_indexes()
├── stores/
│   ├── lazy_kg.py           # nextSubscript calls: add graph subscript
│   └── arno_bridge.py       # nextSubscript calls + embedded ObjectScript strings: add graph subscript
└── cypher/
    └── translator.py        # _create_node_literal, _create_node_from_alias, translate_merge_clause, edge CREATE: inject graph_id

iris_src/src/Graph/KG/
├── EdgeScan.cls             # WriteAdjacency, DeleteAdjacency, BulkDeleteAdjacency, MatchEdges: +graph param
├── TraversalBuild.cls       # BuildKG, BuildNKG, BackfillDegp, Build2HopStats: ^KG layout
├── TraversalBFS.cls         # BFS $Order chains: ^KG layout
├── TraversalPaths.cls       # Shortest-path $Order chains: ^KG layout
├── TraversalKHop.cls        # KHop $Order chains: ^KG layout
├── PageRank.cls             # PageRank $Order chains: ^KG layout
├── Centrality.cls           # Centrality $Order chains: ^KG layout
├── Algorithms.cls           # Algorithm $Order chains: ^KG layout
├── Subgraph.cls             # Subgraph $Order chains: ^KG layout
├── GraphIndex.cls           # InsertIndex, DeleteIndex: ^KG layout (undeployed but must be consistent)
├── TemporalIndex.cls        # Temporal shadow writes: ^KG layout (default graph sentinel)
└── LedgerApply.cls          # spec 213 adjacency writes: ^KG layout + graph param

tests/
├── unit/
│   └── test_214_named_graphs.py          # migration logic, API defaults, edge cases
└── integration/
    ├── test_214_schema_migration.py      # migration idempotency, __graph cleanup
    ├── test_214_node_graph_dim.py        # create/delete in named graphs
    ├── test_214_delete_edge_scoped.py    # graph-scoped deletion, all_graphs=True
    ├── test_214_adjacency_graph.py       # BuildKG, degree, BFS per graph
    ├── test_214_cypher_create_graph.py   # USE GRAPH CREATE/MERGE; direction-symmetry gate
    ├── test_214_import_ndjson_graph.py   # reconstruction materialization
    └── test_214_drop_graph.py           # drop_graph extended to nodes
```

## Design Decisions (from research.md)

- **Empty-string sentinel** (R1 / Clarification Q1): `graph_id = ''` for the default graph; `UNIQUE(node_id)` added to nodes so all five single-column FKs remain valid.
- **PK recreation confirmed** (R1, updated 2026-09-06 from a search of the internal IRIS source):
  `ALTER TABLE … DROP PRIMARY KEY` does **not** exist as a tested or implemented IRIS
  SQL DDL verb. Zero matches for `DROP PRIMARY KEY` or `DROP CONSTRAINT PRIMARY KEY`
  in the entire SQL unit test corpus (the internal IRIS SQL unit tests).
  The only PK DDL found is `ALTER TABLE … ADD PRIMARY KEY` on a table with no PK (DPV2619).
  Table recreation is the **only confirmed path** for changing the nodes PK. The plan
  implements recreation as the primary path, not a fallback. Steps:
  (1) `ALTER TABLE … ADD COLUMN graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` (proven);
  (2) `UPDATE` to migrate `__graph` values; (3) `DELETE` `__graph` from rdf_props;
  (4) create `nodes_new` with new PK + `UNIQUE(node_id)`; (5) `INSERT … SELECT` all rows;
  (6) drop `nodes`; (7) rename `nodes_new` to `nodes` (or rebuild dependent FKs if RENAME
  is not supported). The entire recreation should run inside one IRIS transaction.
- **^KG layout** (R2 / Clarification Q2): `^KG("out", graph, 0, s, p, o)`. Kill list (`Kill ^KG("out")`) unchanged in text — it kills the whole subtree, which is correct. 14 ObjectScript classes + 3 Python files touched. Arno NKG version bumped on `BuildNKG`.
- **Translator injection points** (R3): `context.graph_context` is already threaded into translate context at line 2878; all four injection points can read it. No parser change needed.
- **Principle VII gate** (R3): new direction-symmetry test for `USE GRAPH` scope required (see contracts/api-changes.md §6).
- **`drop_graph` extension** (R4): must cascade to nodes, labels, props in correct FK order.
- **`delete_edge` signature** (Clarification Q3): `all_graphs=False` keyword flag; `graph=None` means default graph `''`.
- **Embeddings** (Clarification Q4): `kg_NodeEmbeddings` unchanged; embeddings are per-identifier.
- **Labels/props** (Clarification Q5): `rdf_labels`/`rdf_props` unchanged; shared across all graphs.

## Risks and Mitigations

- **IRIS DDL PK replacement**: May require table recreation with FK constraint rebuild. Mitigation: Phase 2 task must attempt in-place first and have a documented table-recreation fallback. Run against enterprise container; log the result in research.md R1 update.
- **`^KG` layout: 14 classes, 3 Python files**: A missed site silently returns wrong adjacency. Mitigation: search grep added to task checklist; a dedicated integration test checks pre- and post-BuildKG adjacency counts per graph.
- **Arno BFS cache stale after layout change**: If cached adjacency pre-dates the layout change, Arno BFS returns wrong results. Mitigation: `BuildNKG` must bump `^NKG("$meta","version")`; the existing spec 210 invalidation path handles the rest.
- **Temporal adjacency shadow** writes `^KG("out", 0, …)` (old layout). Mitigation: `TemporalIndex.InsertEdge` must write `^KG("out", '', 0, …)` (graph=empty string). Both old and new callers are covered by `WriteAdjacency`'s new signature.
- **`arno_bridge.py` embedded ObjectScript strings**: These reference `^KG("out",0,…)` in hard-coded string literals. They must be updated as code, not just as ObjectScript. Mitigation: explicit grep task in Phase 3.
- **`lazy_kg.py` nextSubscript iteration**: ~16 call sites pass literal `0` as the second subscript. After the layout change they must pass the graph string first. Mitigation: search-and-verify task in Phase 3.
- **`delete_edge` breaking change**: Callers expecting cross-graph deletion get a silent correctness regression if they don't update to `all_graphs=True`. Mitigation: migration guide entry in CHANGELOG; a pre-commit warning log when `delete_edge(s, p, o)` matches rows in non-default graphs (optional but helpful).

## Phase 2 Handoff

`/speckit.tasks` should generate phases in this order, each gated by its integration tests:

1. **Setup** — package skeletons, test scaffolds, container grounding, ObjectScript guardrails.
2. **Phase A: Schema migration** — `nodes.graph_id` column, PK/UNIQUE, `__graph` migration, `create_node` default sentinel, updated DDL in `schema.py`; `drop_graph` extension. Gate: `initialize_schema()` idempotency E2E test; `drop_graph` includes nodes.
3. **Phase B: ^KG layout** — `WriteAdjacency`/`DeleteAdjacency` graph param; all 14 ObjectScript classes; `TraversalBuild.BuildKG`/`BuildNKG`; Python files (`lazy_kg`, `arno_bridge`, `admin`, `snapshot`); `LedgerApply`. Gate: per-graph adjacency E2E test; merged-view traversal unchanged.
4. **Phase C: delete_edge scoping** — `delete_edge` new signature; `all_graphs` flag; migration guide entry. Gate: cross-graph isolation E2E.
5. **Phase D: Cypher CREATE/MERGE graph injection** — translator `_create_node_literal`, `_create_node_from_alias`, `translate_merge_clause`, edge CREATE; new direction-symmetry gate test. Gate: Principle VII direction-symmetry test passes.
6. **Phase E: import_graph_ndjson + reconstruction materialization** — `graph=` parameter; US1 full E2E.
7. **Phase F: compatibility regression** — full existing suite with no changes; SC-005.
8. **Polish** — CHANGELOG, ADMIN_GUIDE, ACTUAL_SCHEMA update, version bump to 2.17.0.
