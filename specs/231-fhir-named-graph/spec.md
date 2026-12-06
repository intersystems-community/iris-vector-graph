<!-- markdownlint-disable MD013 -->

# Feature Specification: FHIR Repository as a Named Graph

**Feature Branch**: `231-fhir-named-graph`
**Created**: 2026-09-23
**Status**: Draft
**Releases**: 4.0.1 (prerequisite fixes), 4.1.0 (the FHIR graph, additive)

## Overview

An ISC FHIR repository (stock `HS.FHIRServer`, JsonAdvSQL storage) is projected into
IVG as one named graph, so a query can walk from a UMLS or HPO concept graph to the
patients, encounters and observations that carry its codes, and rank them with PPR,
without copying clinical content out of the repository.

IVG runs inside the FHIR namespace. The concept graphs live in the same namespace. The
namespace is the security boundary; a graph ID is not (4.0.0 release notes).

Only topology is copied: one node per live resource and one edge per indexed
reference. Properties and codes are read live from the repository's `Rsrc` and search
tables. No PHI leaves the repository beyond resource keys and references.

The design was settled in a `/grill-me` session on 2026-09-23 (Q1–Q19, every
recommendation accepted). The facts it rests on were probed against
`ivg-iris-enterprise` (`irishealth:2026.3.0AI.113.0`) in a scratch namespace `IVGFHIR`
with repository `X0001`.

## Established facts

Each was observed on the live container, not read from documentation.

1. **Repository metadata.** `HS_FHIRServer.Repo` holds one row per repository with
   `resourceClassesPackage` (`HSFHIR.X0001.R`), `searchClassesPackage`
   (`HSFHIR.X0001.S`) and `versionClassesPackage` (`HSFHIR.X0001.V`).
   `HS_FHIRServer.RepoInstance.cspUrl` holds the endpoint path
   (`/csp/healthshare/ivgfhir/fhir/r4`). The SQL schema is the package with `.`
   replaced by `_`.
2. **Current state is `Rsrc`.** `HSFHIR_X0001_R.Rsrc(ID, Key, ResourceType, Deleted,
VersionId, LastModified, ...)`, indexed on `Key`, `Deleted`, `ResourceType`.
   `LastModified` is not indexed.
3. **`RsrcVer` holds only superseded versions.** A first create writes only `Rsrc`
   (new, increasing `Rsrc.ID`). Every later write, including a delete, archives the
   prior version into `RsrcVer` under a new, increasing `RsrcVer.ID`, and updates the
   `Rsrc` row in place. A re-create after a delete reuses the `Rsrc` row. `RsrcVer`
   lives in the version schema (`HSFHIR_X0001_V`), not beside `Rsrc` in `_R`; read its
   name from the repository's storage metadata. (Corrected during implementation.)
4. **Therefore the change feed needs two watermarks.** New `Rsrc` rows
   (`Rsrc.ID > wm_rsrc`) catch creates; new `RsrcVer` rows (`RsrcVer.ID > wm_ver`) catch
   updates, deletes and re-creates. `RsrcVer` alone misses every first create.
5. **A delete is soft in `Rsrc` and hard in search.** `Deleted = 1`, `Verb = DELETE`,
   and the resource's search rows are removed.
6. **Reference search columns.** `HS_FHIRServer_Storage_Json.SearchColumn` rows with
   `Type = 'reference'` (compare with `%UPPER`: the case is not fixed) carry `ResourceType`, `ParamName` (`based-on`), `ColumnName`
   (`basedOn`), `TableName`, `DataType` (`REFERENCE` 440 rows, `CANONICAL` 73,
   `URI` 2), `isMultiValue`, and `Definition` (the SearchParameter URL).
   - Single-valued: `HSFHIR_X0001_S.<TableName>` columns `<ColumnName>_RelativeRef`,
     `<ColumnName>_Reference`, keyed by `Key`.
   - Multi-valued: child table `HSFHIR_X0001_S_<TableName>.<ColumnName>` columns
     `Key`, `value_RelativeRef`, `value_Reference`.
   - Every such column is indexed, including `Key`.
7. **An external reference still gets a relative ref.** An absolute
   `http://elsewhere.example/fhir/Organization/o9` is stored with
   `_RelativeRef = 'Organization/o9'`, so `_RelativeRef` alone cannot tell local from
   external. `_Reference` keeps the original.
8. **References that are never indexed:** contained (`#id`), unresolved `urn:uuid`
   outside a transaction, and references inside extensions. They are invisible to this
   feature.
9. **Token child tables.** `HSFHIR_X0001_S_<Type>.code` has `Key`, `value_System`,
   `value_Value` (for example `('Observation/o1', 'http://loinc.org', '1234-5')`).
10. **In-process loading works on the NoPWS image.** `HS.FHIRServer.Service.DispatchRequest`
    accepts creates, updates, deletes and transaction bundles with no web server. A
    bundle `fullUrl` must be a valid UUID URN.
11. **IVG deploys into a FHIR namespace.** `initialize_schema()` over a TCP connection to
    `IVGFHIR` creates the tables and compiles `Graph.KG.*` in about 10 s.
    Superseded for the FHIR-graph tables by spec 235 FR-027: since 4.2.0 the first
    `fhir_graph_register` creates them, not `initialize_schema()`.
12. **`Graph.KG.PageRank.RunJson` is hardwired to the default graph** (`Set pGraph = 0`).
    Every PPR over a named graph walks graph 0.

## Clarifications

### Session 2026-09-23 (`/grill-me`, Q1–Q19)

- Q: Source adapter? → A: the stock ISC FHIR repository. An Arno adapter may follow;
  the IVG side does not depend on which.
- Q: Where does IVG run? → A: inside the FHIR namespace, beside UMLS/HPO graphs.
- Q: What is copied? → A: topology only (keys and reference edges). Properties and
  codes are read live.
- Q: Graph ID? → A: `fhir:<namespace>:<repo package>`, e.g. `fhir:IVGFHIR:X0001`. A
  registry row maps it to the endpoint URL(s).
- Q: Node identity? → A: the FHIR `Key` verbatim (`Patient/p1`); label is the resource
  type.
- Q: Edge predicate? → A: the search-param code (`subject`); the SearchParameter URL
  is an edge qualifier. One reference under two params is two edges; duplicates within
  one param collapse.
- Q: Which params? → A: every `REFERENCE` search column minus a per-graph denylist
  (ships empty; docs name `Provenance.target` and `AuditEvent.entity`). The builder
  reports edge counts per param.
- Q: Missing targets? → A: `Graph_KG.fhir_unresolved(source, param, target, reason)`
  with reason `missing`, `deleted` or `external`; resolved into an edge when the target
  appears.
- Q: Deletes? → A: drop the node and all its edges; incoming references go to
  `fhir_unresolved` as `deleted`. History stays in FHIR.
- Q: Codes? → A: `Graph_KG.code_crosswalk`; `fhir_bridges` migrates into it and is
  written through until 5.0. Codes are joined live from token tables, not copied. A
  resolve-concepts operator returns seed node IDs. Copying codes is the fallback only
  if the latency budget (SC-005) is missed.
- Q: Cross-graph operators? → A: each operator runs on one graph; a cross-graph
  question is a pipeline (expand → resolve → PPR). `RunJson` gets a real `pGraph`.
- Q: Sync? → A: a Task Manager task polls per graph (default 60 s); the watermark
  advances in the same transaction as each batch; batches are idempotent.
  `Graph.KG.FHIRGraph.Rebuild` does a full rebuild.
- Q: Releases? → A: 4.0.1 fixes first; 4.1.0 is additive. `fhir_bridge.py` and
  `/fhir-event` are deprecated in 4.1.0, removed in 5.0.
- Q: E2E? → A: a scratch FHIR namespace in `ivg-iris-enterprise`, loaded in-process.

## User Scenarios & Testing

### User Story 1 — Project a repository as a graph (Priority: P1)

An operator registers a FHIR repository and builds its graph. Every live resource is a
node labelled with its type; every indexed reference to a live local resource is an
edge named by its search param. References that cannot become edges are listed, with a
reason.

**Independent test**: load Patient, Practitioner, Encounter, Observation (with a
multi-valued `performer`, an external `serviceProvider` and a dangling
`participant`) into a scratch namespace; register; rebuild; inspect.

**Acceptance scenarios**:

1. **Given** a registered repository, **When** `fhir_graph_rebuild()` runs, **Then**
   `nodes` holds one row per live `Rsrc` key in graph `fhir:<NS>:<pkg>` and
   `rdf_labels` carries the resource type.
2. **Given** `Observation/o1.subject = Patient/p1` and
   `performer = [Practitioner/dr1, Patient/p1]`, **Then** edges
   `(o1)-[:subject]->(p1)`, `(o1)-[:performer]->(dr1)`, `(o1)-[:performer]->(p1)`, and
   `(o1)-[:patient]->(p1)` exist in `rdf_edges` and in `^KG("out"/"in")` for the graph,
   each qualified with its SearchParameter URL.
3. **Given** an external reference, **Then** no edge and one `fhir_unresolved` row with
   reason `external`.
4. **Given** a reference to a key that never existed, **Then** reason `missing`; to a
   deleted key, reason `deleted`.
5. **Given** a denylisted param, **Then** no edges for it and it is reported with count 0.
6. The rebuild report lists edge counts per `Type.param`.
7. Rebuild is idempotent: a second run changes nothing and reports the same counts.

### User Story 2 — The graph follows the repository (Priority: P1)

Creates, updates, deletes and re-creates reach the graph through a polled sync, without
a rebuild.

**Acceptance scenarios**:

1. A create appears as a node and its edges after one `SyncOnce`.
2. An update that changes a reference replaces the old edge with the new one.
3. A delete removes the node and every edge touching it; each incoming reference becomes
   an unresolved row with reason `deleted`.
4. A re-create, or the creation of a previously missing target, turns its unresolved
   rows back into edges.
5. Running `SyncOnce` twice, or re-processing a batch after a crash before commit,
   leaves the graph identical (idempotent).
6. The watermarks advance only in the transaction that applies the batch.
7. `FHIRGraphSyncTask` can be scheduled per graph at an interval (default 60 s, Task
   Manager granularity one minute) and its `OnTask` runs one sync.

### User Story 3 — From a concept to ranked patients (Priority: P1)

A caller starts from concept nodes in a UMLS/HPO graph, expands them, resolves them to
FHIR resources through `code_crosswalk` and the live token tables, and runs PPR inside
the FHIR graph.

**Acceptance scenarios**:

1. `fhir_resolve_concepts(graph, concept_graph, ids)` returns the keys of live resources
   whose `code` token matches a crosswalked `(system, code)`.
2. A deleted resource is not returned.
3. `kg_PERSONALIZED_PAGERANK(seeds, graph=g)` walks only graph `g`'s edges; a seed in
   another graph scores nothing there.
4. `fhir_concept_ppr(...)` runs the three steps and returns scores keyed by FHIR key,
   within the latency budget (SC-005).

### User Story 4 — `fhir_bridges` moves to `code_crosswalk` (Priority: P2)

1. `migrate_fhir_bridges_to_crosswalk()` copies every `fhir_bridges` row into
   `code_crosswalk` (ICD10CM → `http://hl7.org/fhir/sid/icd-10-cm`), re-runnable.
2. Writing a bridge through the Python API also writes its crosswalk row until 5.0.
3. `get_kg_anchors` keeps working and warns `DeprecationWarning`.

### User Story 5 — 4.0.1 fixes (Priority: P1, ships first)

1. `unified_clinical_pipeline` calls PPR with `return_top_k`, not `top_k` (a
   `TypeError` swallowed into "no connectivity" today).
2. `/api/cypher` refuses a `fhir_base_url` not in `IVG_FHIR_ALLOWED_BASES` (refuse by
   default) — closes an SSRF.
3. `fhir_search_conditions` URL-encodes `patient_id`.
4. `SHOW CONSTRAINTS` stops probing a class `Graph.KG.FHIRBridge` that never existed and
   reports the real `fhir_bridges` primary key when the table exists.
5. `docs/SEMANTIC_LAYER.md` stops calling a nonexistent `import_fhir_bundle`.
6. `Graph.KG.PageRank.RunJson` takes `pGraph` (default graph by default) and the Python
   paths pass it.

### Edge Cases

- A graph ID with colons (`fhir:IVGFHIR:X0001`) round-trips through `^KG`, SQL, the
  snapshot and the embedding route.
- A resource referencing itself is one edge (a self-loop).
- A resource type with no reference params is a node with no out-edges.
- A reference whose target type differs from the param's `Target` list is still an edge
  if the target key is live (FHIR validation is FHIR's job).
- Absolute references to the repository's own endpoint are local.
- Two syncs at once: the second returns `busy` without touching anything.
- A repository that is not JsonAdvSQL is refused at registration.
- Namespace with more than one repository: registration requires `endpoint=`.
- Deleting a FHIR node deletes its vectors in every route of the graph, since an
  embedding row requires its node (4.0.0 FK).

## Requirements

### Functional Requirements

#### Registry

- **FR-001** `Graph_KG.fhir_graphs` holds one row per FHIR graph: graph ID, repository
  ID, the three SQL schemas, endpoint paths (JSON array), denylist (JSON array of
  `Type.param`), sync interval, both watermarks, task ID, last sync/rebuild time, last
  error and last per-param counts.
- **FR-002** `Graph.KG.FHIRGraph.Register(pEndpoint, pDenylistJson, pIntervalS)`
  derives the graph ID `fhir:<$NAMESPACE>:<pkg>`, refuses a non-JsonAdvSQL repository
  and an ambiguous one, and is idempotent. The graph ID passes
  `Graph.KG.GraphKey.Validate`.

#### Build and sync

- **FR-003** `Rebuild(pGraph)` reconciles the graph to the repository's current state:
  adds missing nodes and edges, removes stale ones, recomputes `fhir_unresolved`, and
  sets both watermarks to the maxima read before the scan. It diffs rather than erases,
  so vectors on surviving nodes are kept.
- **FR-004** Edge scope is `SearchColumn` rows with `%UPPER(Type)='REFERENCE'` and
  `%UPPER(DataType)='REFERENCE'` for the repository, minus the denylist. `CANONICAL` and `URI`
  columns are not references to resources and are excluded.
- **FR-005** A reference is **external** when `_Reference` contains `://` and does not
  contain any registered endpoint path followed by `/`. Otherwise its target is
  `_RelativeRef`.
- **FR-006** Edge: `graph_id = g`, `s = source key`, `p = ParamName`,
  `o_id = target key`, `qualifiers = {"searchParam": <Definition>}`; written to
  `rdf_edges` and to `^KG` through `Graph.KG.EdgeScan.WriteAdjacency`, removed through
  `DeleteAdjacency`. Each node also gets an `rdf_props` row `(g, key, 'id', key)`, so
  Cypher's `n.id` works on a FHIR node. (Added during implementation.)
- **FR-007** `SyncOnce(pGraph)` collects keys from `Rsrc.ID > wm_rsrc` and
  `RsrcVer.ID > wm_ver` in batches; each batch resyncs its keys and advances the
  watermark inside one transaction. Resync of a key is idempotent.
- **FR-008** Resync of a live key: ensure node and label; recompute its out-edges and
  its unresolved rows; resolve unresolved rows that target it.
- **FR-009** Resync of a deleted or absent key: record each incoming edge as
  unresolved `deleted`, delete all its edges, unresolved rows it owns, labels,
  properties, vectors in every route of the graph, and the node.
- **FR-010** A sync holds `^IVG.FHIRGraph(g)` with a zero timeout; a concurrent call
  returns `{"status":"busy"}`.
- **FR-011** `Graph.KG.FHIRGraphSyncTask` extends `%SYS.Task.Definition` with a
  `GraphId` setting; `Schedule(pGraph, pIntervalS)` creates or updates one task per
  graph in `$NAMESPACE` at `max(1, ceil(interval/60))` minutes; `Unschedule` deletes it.

#### Codes

- **FR-012** `Graph_KG.code_crosswalk(code_system_uri, code, target_graph,
target_node_id, relation, source, source_version, confidence)`, relation in `exact`,
  `broader`, `narrower`, `related`. `target_graph = ''` is the default graph; look it up
  with the literal `''`, because an empty host variable binds as NULL and matches
  nothing. (Found during implementation.)
- **FR-013** `ResolveConcepts(pGraph, pConceptGraph, pIdsJson, pParamsJson,
pRelationsJson)` returns the keys of live resources whose token param (default
  `code`) matches a crosswalked code of the given concepts, reading token tables live.
- **FR-014** `ExpandConcepts(pConceptGraph, pIdsJson, pPredicatesJson, pHops)` returns
  the concepts reachable in `pHops` over `^KG("out")` of the concept graph.
- **FR-015** `fhir_bridges` rows migrate into `code_crosswalk` (`source =
'fhir_bridges'`, `source_version = bridge_type`, relation `related`); writes through
  the Python API go to both until 5.0.

#### Operators

- **FR-016** `RunJson(..., pGraph)` walks `^KG(..., ForIndex(pGraph), ...)`. Python
  `kg_PERSONALIZED_PAGERANK(graph=)` passes it on every path; a named graph never
  routes to Arno's graph-blind `PPRJson`; the Python fallback filters by `graph_id`.

#### Python surface

- **FR-017** Engine methods: `fhir_graph_register`, `fhir_graph_rebuild`,
  `fhir_graph_sync`, `fhir_graph_status`, `fhir_graph_schedule`,
  `fhir_graph_unschedule`, `fhir_resolve_concepts`, `fhir_concept_ppr`,
  `code_crosswalk_add`, `migrate_fhir_bridges_to_crosswalk`.
- **FR-018** CLI: `ivg fhir register|rebuild|sync --once|status|schedule`.
- **FR-019** `fhir_bridge.py` functions and `/fhir-event` emit deprecation warnings;
  `/fhir-event` accepts an optional `graph`.

#### Documentation

- **FR-020** `docs/FHIR_GRAPH.md`: model, what is and is not an edge (FR-004, fact 8),
  the denylist candidates, the sync semantics, the security model (namespace boundary).

### Key Entities

- **FHIR graph** — a named graph whose nodes are FHIR keys, registered in
  `fhir_graphs`.
- **Unresolved reference** — `(graph, source, param, target, reason)`.
- **Crosswalk row** — `(system, code) → (graph, node, relation)` with provenance.

## Success Criteria

- **SC-001** Every US1 acceptance scenario passes against a scratch FHIR namespace in
  `ivg-iris-enterprise`.
- **SC-002** After any mix of creates, updates, deletes and re-creates, `SyncOnce`
  produces the same graph as `Rebuild` (compared node-for-node and edge-for-edge).
- **SC-003** A graph ID with colons round-trips through `^KG`, `rdf_edges`, a snapshot
  and an embedding route.
- **SC-004** PPR over graph `g` returns no node outside `g`.
- **SC-005** Latency budget, measured on the E2E fixture (≥ 2,000 resources):
  `ResolveConcepts` for 10 concepts ≤ 250 ms median; the full pipeline
  (expand 1 hop + resolve + bidirectional PPR, 20 iterations) ≤ 1,000 ms median.
- **SC-006** Sync of 500 changed resources completes in ≤ 10 s.

## Assumptions

- The FHIR repository is R4 JsonAdvSQL, the default storage for `HS.FHIRServer`.
- The caller has SQL access to the `HSFHIR_*` schemas in the namespace.
- UMLS/HPO loaders are a separate spec; tests seed a tiny concept graph directly.

## Non-goals

- Copying resource properties or codes into IVG.
- Arno-backed FHIR storage (later adapter).
- A graph dimension in `^NKG` (separate spec; Arno paths stay default-graph only).
- FHIR history as graph history.
- Contained, `urn:uuid` and extension references.
