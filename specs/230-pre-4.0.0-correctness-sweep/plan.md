# Implementation Plan: Pre-4.0.0 Correctness Sweep

**Branch**: `227-per-graph-embeddings` (ships in the same tag as spec 227) |
**Date**: 2026-09-21 | **Spec**: [spec.md](./spec.md)\
**Input**: Feature specification from
`specs/230-pre-4.0.0-correctness-sweep/spec.md`

## Summary

Spec 227 finished 98 of 98 tasks and made node embeddings graph-scoped. Reading
`docs/KNOWN_ISSUES.md` against the 4.0.0 release gate turned up sixteen entries
that fail the bar in the spec: a documented API that silently returns wrong
results, silently leaks across graphs, or does not work at all.

The approach, in the order the stories run:

1. **Make the harness honest first (US5, run first despite its P3 priority).**
   Every other measurement in this release is worth nothing until a green run
   provably came from `ivg-iris-enterprise`. The running-state guard already
   exists; what is missing is a positive identity assertion on the connection.
2. **Close the scope holes (US1).** One genuine data-loss path plus the
   `EdgeScan` sentinel, the graph-blind bulk loader, and the dedupe that treats
   `NULL` and `''` as different graphs.
3. **Scope retrieval on every leg (US2).** `Graph_KG.docs` gains `graph_id` and
   re-keys to node IDs, which closes the fusion leak and makes the fusion join
   able to match at all; `kg_EdgeEmbeddings` gets the same routing spec 227 gave
   node embeddings.
4. **Make erase total (US3).** Three `^KG` subscripts gain a graph subscript and
   are rebuilt from graph-scoped SQL rather than migrated entry by entry.
5. **Give every caller a graph and every report a measurement (US4).**

### Three inherited claims narrowed by grounding

The sixteen came out of `KNOWN_ISSUES.md`. Three of its entries over-state what
is still wrong; this plan records the narrower, verified version rather than
propagating the entry.

- **"Falsy `''` default graph in three places"** → one place, and it is worse
  than described. `cypher/translator.py:163` and
  `_engine/schema.py:2090`/`:2109` each test `if graph:` but their `else`
  branches carry `AND COALESCE(graph_id, '') = ''`, so an empty graph correctly
  means the default graph. The real defect is
  `_engine/schema.py:2221` `retract_inference`: its `else` branch
  (`:2229-2231`) issues `DELETE FROM Graph_KG.rdf_edges WHERE qualifiers LIKE
  '%"inferred":"true"%'` with **no graph predicate at all**. Both
  `retract_inference()` and `retract_inference(graph="")` therefore delete every
  graph's inferred edges. This is the release's only data-loss defect.
- **"Four `graph_id`-less edge writers"** → one, and it is a capability gap
  rather than a leak. `cypher/translator.py:4293`, `:4304`, `:4354` and `:4944`
  omit the `graph_id` column only on the branch where no graph is in context,
  and `graph_id` is `NOT NULL DEFAULT ''` (spec 227 T016), so omitting the
  column *is* writing the default graph — documented at `translator.py:163`.
  `bulk_loader.py:357` likewise writes the default graph, and says so at
  `:136-137`. What is actually missing is that `BulkLoader` takes no `graph`
  parameter, so an operator loading a second graph has no way to say which.
- **"`EdgeScan.MatchEdges` graph `0` is ambiguous"** → confirmed exactly as
  written. `iris_src/src/Graph/KG/EdgeScan.cls:29` documents `graph=""` as the
  merged view, `:30` defaults the parameter to `0`, and `:38-39` treats both `0`
  and `""` as "iterate every graph". A caller who passes a falsy graph meaning
  "the default one" reads every graph.

Two further entries were confirmed by reading the code's own comments, which
already name the fix this plan implements: `schema.py:1219-1223` states that
`:graphId` never reaches the fusion's text leg because `Graph_KG.docs` has no
`graph_id`, and `Eraser.cls:59-65` states that `^KG("label")` and `^KG("prop")`
carry no graph subscript so a per-graph erase cannot tell two graphs apart.

## Technical Context

**Language/Version**: Python 3.10+ (3.11 in `.venv`, 3.13 verified);
ObjectScript on IRIS 2024.1+\
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API);
`iris-devtester>=1.14.0`; `pytest>=7.4.0`. **No new runtime dependency.**\
**Storage**: InterSystems IRIS. Changed: `Graph_KG.docs` (gains `graph_id`,
`id` re-keyed to a node ID), `kg_EdgeEmbeddings` (replaced by routed tables per
`(graph_id, model_key)`), `^KG("prop")` / `^KG("label")` / `^KG("deg2p")` (gain
a graph subscript). Unchanged: `nodes`, `rdf_edges`, `rdf_props`, `rdf_labels`,
`embedding_registry`, and every table spec 227 touched.\
**Testing**: `pytest` against `ivg-iris-enterprise` (port 31972, namespace
`USER`). Live E2E for the nine changes that touch storage layout, a graph
predicate or an erase path; unit-only for the three that are pure Python
dispatch.\
**Target Platform**: Linux/macOS host, IRIS in Docker
(`irishealth:2026.3.0AI.113.0`)\
**Project Type**: Single Python library plus ObjectScript sources in
`iris_src/src/`\
**Performance Goals**: None new. The `docs` re-key adds one indexed column to a
table read by one procedure leg; no path gains a scan.\
**Constraints**: No row deleted and none placed by guess (FR-018, FR-019).
Every migration step idempotent (FR-020). A graph ID stays collision avoidance,
not an authorisation boundary. The harness identity assertion must work on
every path in the fallback chain, including the two that never issue SQL
against a user table.\
**Scale/Scope**: 23 functional requirements, 12 success criteria, 5 user
stories, 16 defects.

### Resolved by measurement (2026-09-21)

The one unknown that blocked US5 was how a test process can prove which
instance it is talking to. Measured against the live container:

- `SELECT $SYSTEM.INetInfo.LocalHostName()`, `SELECT $ZU(110)` and
  `SELECT $SYSTEM.Util.InstallDirectory()` all fail with
  `SQLCODE -12 <A term expected...>`. A `$SYSTEM` reference is not a valid SQL
  term on this build. **No SQL route exists.**
- `CALL %SYSTEM.INetInfo_LocalHostName()` and
  `SELECT TOP 1 * FROM %SYS.ProcessQuery WHERE Pid = $JOB` both hung past 120
  seconds. `%SYS.ProcessQuery` blocks; it is not usable in a fixture.
- **The route that works**: the Native API.
  `iris.createIRIS(h).classMethodValue("%SYSTEM.INetInfo", "LocalHostName")`
  returns `'d16bb70c311d'`, which is exactly
  `docker inspect -f '{{.Config.Hostname}}' ivg-iris-enterprise` and the first
  twelve characters of `{{.Id}}`. It needs no write, no user table, and no
  namespace content, so it works on all four fallback paths.
- A sentinel global also works
  (`getString("IVG.ConftestProbe")` read back a value written by
  `docker exec`), but it needs a write into the container and gives no more
  than the hostname does. Rejected.
- **Hazard**: `tests/conftest.py:239-250` records that `iris.createIRIS(conn)`
  plus cursor DDL on the same connection permanently corrupts the driver's
  parameter binding, which is why conftest monkeypatches `createIRIS` onto a
  dedicated lazily-opened native connection. The identity probe must therefore
  open its **own** `iris.connect(...)` handle and close it, never reuse the
  DBAPI connection under test.

## Constitution Check

*GATE: passed before implementation. Re-checked after the design above.*

Against `.specify/memory/constitution.md` v1.4.0:

| Principle                        | Status                   | How this plan satisfies it                                                                                                                                                                                                                                              |
| -------------------------------- | ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| I. Library-First                 | PASS                     | Every change lands in `iris_vector_graph/`, `iris_src/src/Graph/KG/` or `tests/`. The migration extends the existing `iris_vector_graph/migrations/` package spec 227 created; no new script for users to copy.                                                          |
| II. Compatibility-First          | **VIOLATED — justified** | Three breaking changes: `Graph_KG.docs` re-keyed, `kg_EdgeEmbeddings` replaced by routed tables, three `^KG` subscripts re-shaped. See Complexity Tracking. All three ship inside the same 4.0.0 tag as spec 227's seven.                                              |
| III. Test-First (Non-Negotiable) | PASS                     | Every task pair is `test` then `implementation`, and the test must fail first. The harness identity assertion is itself unit-tested as a pure comparison helper, the way `container_state_is_running` already is.                                                        |
| IV. Integration & E2E for IRIS   | PASS                     | Nine of the sixteen changes are storage-layout, graph-predicate or erase-path guarantees, so each has a live E2E against `ivg-iris-enterprise`. Each story's E2E is its phase gate.                                                                                     |
| V. Simplicity and Clarity        | PASS                     | The merged all-graphs read is a separate named method rather than a sentinel value, so a cross-graph read is greppable. The three `^KG` subscripts are rebuilt from SQL rather than carrying a dual-layout reader.                                                       |
| VI. Grounding Rule               | PASS                     | Every defect re-verified against the tree before being planned; three inherited `KNOWN_ISSUES.md` claims narrowed rather than propagated (see above); the identity mechanism measured live rather than assumed.                                                          |
| VII. Cypher Conformance Gates    | PASS via US2 gate        | `cypher/translator.py` is edited (the `ivg.retrieve` fusion leg) and `Graph_KG.docs` is re-keyed underneath the SQL it emits, so the gate is asserted: the US2 E2E runs `CALL ivg.retrieve(...)` end to end on the server, which is the path that was `-280` before.     |
| VIII. Spec-Hygiene Gates         | PASS                     | Gate 1: new fixtures `pytest.fail` on a missing or wrong container — this spec strengthens that gate rather than relying on it. Gate 2: `compile-all` after the four `.cls` edits. Gate 3: the adjacency smoke probe re-run after the `^KG` re-shape. Gate 4: US4 keeps `GraphStore` and `MockGraphStore` in step. |

**Principle IV gate (IRIS-backend feature)** — confirmed:

- [x] A dedicated, named IRIS container: **`ivg-iris-enterprise`**, port 31972
- [x] An explicit E2E phase per user story, as the phase gate
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in every new test file
- [x] No hardcoded ports: resolved through `IVG_PORT` (`tests/conftest.py:12`,
      `:162`)

**Principle VI note.** `docs/KNOWN_ISSUES.md:155` claims `conftest.py` cannot
tell a stopped container from a missing one, citing `tests/conftest.py:56`, a
guard at `:76` and a tripwire at `:177-186`. None of those line numbers matches
the tree: the guard exists at `container_state_is_running` (`:15-27`),
`docker_container_state` (`:30-43`) and the `pytest.fail` at `:128-135`, and it
is unit-tested by `tests/unit/test_conftest_container_guard.py`. The entry is
stale on its first half and still correct on its second — "and that the
connection it hands back is the container's own port" is unmet. US5 closes the
second half and strikes the first.

## Project Structure

### Documentation (this feature)

```text
specs/230-pre-4.0.0-correctness-sweep/
├── plan.md      # This file
├── spec.md      # 23 FRs, 12 SCs, 5 stories, 4 breaking changes
└── tasks.md     # Phase 2 output
```

No `research.md`: the one unknown (how to assert instance identity) was
resolved by direct measurement and is recorded above rather than in a separate
artifact. No `data-model.md` or `contracts/`: the three schema changes are
small deltas to tables spec 227 already documents, and they land in
`docs/architecture/ACTUAL_SCHEMA.md` and `docs/migration/v4.0.0.md` — the
published documents — rather than in a spec-local copy that would go stale.

### Source Code (repository root)

```text
tests/
├── conftest.py                      # US5: positive instance-identity assertion
├── unit/
│   ├── test_230_container_identity.py     # the pure comparison helper
│   ├── test_230_retract_inference_scope.py
│   ├── test_230_edge_route_naming.py
│   ├── test_230_arno_key_shapes.py        # unit-only (no server behaviour)
│   └── test_230_graphql_contract.py       # unit-only
└── e2e/
    ├── test_230_scope_isolation.py        # US1 gate
    ├── test_230_retrieval_scope.py        # US2 gate
    ├── test_230_erase_residue.py          # US3 gate
    ├── test_230_callers_and_reports.py    # US4 gate
    └── test_230_migration.py              # US5 gate (migration half)

iris_vector_graph/
├── _engine/
│   ├── schema.py            # retract_inference graph predicate; docs DDL + graph_id
│   ├── embeddings.py        # edge-embedding route resolution
│   ├── vector.py            # graph on the search entry point; edge search per route
│   └── admin.py             # honest counts over routed edge tables
├── schema.py                # docs DDL, kg_RRF_FUSE body, tightening scan spellings
├── bulk_loader.py           # graph parameter; NULL/'' dedupe
├── operators.py             # graph on the facade
├── routing.py               # edge-embedding routes alongside node routes
└── migrations/              # docs re-key, edge-vector placement, ^KG rebuild

iris_src/src/Graph/KG/
├── EdgeScan.cls             # 0 = default graph; MatchEdgesAllGraphs()
├── Eraser.cls               # graph-scoped prop/label/deg2p erase
├── TraversalBuild.cls       # Build2HopExactStats returns a count
└── PyOps.cls                # getExpectedDimension reads the route's width

api/gql/schema.py            # translate with engine=, so ivg.retrieve executes
docs/
├── KNOWN_ISSUES.md          # entries struck with the fix; declines keep workarounds
├── architecture/ACTUAL_SCHEMA.md
└── migration/v4.0.0.md      # the three new breaks
deploy/                      # DELETED — the v1.37.0 Graph.KG snapshot
```

`tasks.md` is authoritative for the full test set.

**Structure Decision**: Single-project layout, unchanged. No new package: edge
embedding routing extends `routing.py`, and the three migration steps extend
`iris_vector_graph/migrations/`, because a 4.0.0 upgrade should be one
re-runnable, reportable operation rather than two.

## Complexity Tracking

| Violation                                                                       | Why Needed                                                                                                                                                                                                                                                                                   | Simpler Alternative Rejected Because                                                                                                                                                                                                                                                       |
| ------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Principle II** — `Graph_KG.docs` gains `graph_id` and `id` becomes a node ID   | Adding `graph_id` alone stops the leak but leaves `kg_RRF_FUSE`'s `FULL OUTER JOIN V.id = K.id` joining a document key against a node ID, so the fusion silently degrades to two concatenated lists. One key space is what makes the fusion a fusion.                                          | `graph_id` without the re-key was rejected: it fixes the leak and leaves the join broken, and no later release can re-key without breaking again. A join on a mapping table was rejected as a third table to keep in step for no gain — a document here is already a node.                   |
| **Principle II** — `kg_EdgeEmbeddings` replaced by routes per `(graph, model)`   | Spec 227 routed node embeddings because a declared `VECTOR(DOUBLE, n)` enforces its width at INSERT (`SQLCODE -104`). That is a fact about the column, not about nodes. A single edge-vector table cannot hold two graphs at two widths, and 4.0.0's headline claim is per-graph embeddings.    | A `graph_id` column on the one table was rejected for the same reason it was rejected for nodes: two widths cannot share a column, and a graph predicate over an approximate index post-filters, changing recall. Leaving edges unscoped was rejected — it contradicts the release's claim.  |
| **Principle II** — three `^KG` subscripts gain a graph subscript                 | `Eraser.cls:59-65` records that a per-graph erase cannot tell two graphs apart in `^KG("label")` and `^KG("prop")`, and `EraseAll` reported an empty database while `^KG("deg2p")` still held every node of the previous ring. Residue from one graph is readable by the next.                  | A graph-blind erase that deletes any entry whose node appears in the erased graph was rejected: it destroys the other graph's entries for a shared node ID, which spec 227 made legal. A dual-layout reader was rejected as permanent complexity for a cache that rebuilds in seconds.       |
| Rebuild the three subscripts rather than migrate them                            | They are derived caches of graph-scoped SQL rows. Rebuilding cannot lose data and cannot guess a graph; migrating entry by entry would have to guess, because a flat entry records no graph.                                                                                                  | Entry-by-entry migration was rejected because an entry for a node ID that spec 227 now permits in two graphs has genuinely unrecoverable graph identity — the exact situation FR-011 forbids guessing at.                                                                                    |

## Phase status

- [x] Grounding — sixteen defects re-verified, three claims narrowed, identity
      mechanism measured live
- [x] Design — recorded above; no separate research or contract artifacts
      needed, with reasons
- [ ] Phase 2 — `tasks.md`
