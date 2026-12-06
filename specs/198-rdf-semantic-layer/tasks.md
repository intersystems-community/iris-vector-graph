# Tasks: 198 — RDF Semantic Completeness Layer

**Branch**: `198-rdf-semantic-layer`
**Spec**: spec.md | **Plan**: plan.md | **Contracts**: contracts/python-api.md
**Target**: v2.3.0 — RDF export, SHACL validation, PROV-O temporal alignment

---

## Phase 1: Setup & Foundational

*Shared prerequisites blocking all three user stories.*

- [x] T001 Add `Graph_KG.rdf_namespaces` CREATE TABLE IF NOT EXISTS to `iris_vector_graph/schema.py` (prefix VARCHAR(64) PK, uri VARCHAR(512))
- [x] T002 Add `[rdf]` optional dependency group to `pyproject.toml`: `rdflib>=6.0.0`, `pyshacl>=0.25.0`; add pyshacl to `[full]` extras
- [x] T003 Create empty mixin stubs and shared util: `iris_vector_graph/_engine/rdf_export.py`, `iris_vector_graph/_engine/shacl.py`, `iris_vector_graph/_engine/prov.py`, `iris_vector_graph/_engine/_rdf_utils.py` (private helper with `_build_rdflib_graph()` shared by both rdf_export and shacl — avoids cross-module import dependency)
- [x] T004 Wire `RdfExportMixin`, `ShaclMixin`, `ProvMixin` into `IRISGraphEngine` class hierarchy in `iris_vector_graph/engine.py`

---

## Phase 2: US1 — RDF Export (P1)

**Goal**: `engine.export_rdf()` and `engine.export_rdf_from_cypher()` producing valid Turtle/NT/NQuads/JSON-LD.
**Phase gate**: E2E round-trip test passes — export then re-import produces identical triples.

### Unit Tests (write first)

- [x] T005 [US1] Write unit tests for format inference from file extension in `tests/unit/test_rdf_export.py`: `.ttl`→turtle, `.nt`→nt, `.nq`→nquads, `.jsonld`→json-ld
- [x] T006 [US1] Write unit tests for IRI minting: bare string IDs become `urn:ivg:<id>`, valid HTTP/URN IDs pass through unchanged, in `tests/unit/test_rdf_export.py`
- [x] T007 [US1] Write unit tests for `label_filter`, `graph_id`, `node_ids` filter parameters producing correct SQL WHERE clauses in `tests/unit/test_rdf_export.py`
- [x] T008 [US1] Write unit tests for edge qualifier reification: edges with JSON qualifiers emit reifier node via `rdf:reifies` in `tests/unit/test_rdf_export.py`
- [x] T009 [US1] Write unit tests for namespace prefix binding: registered prefixes appear in Turtle output, unregistered URIs appear as bare `<uri>` in `tests/unit/test_rdf_export.py`
- [x] T010 [US1] Write unit test for graceful degradation: `export_rdf()` raises `ImportError` with install hint when rdflib not importable in `tests/unit/test_rdf_export.py`
- [x] T011 [US1] Write unit tests for `export_rdf_from_cypher()`: Cypher result projected as SPO triples, empty result produces valid empty file in `tests/unit/test_rdf_export.py`
- [x] T012 [US1] Write unit tests for `register_namespace()` and `list_namespaces()` persistence in `tests/unit/test_rdf_export.py`
- [x] T013 [US1] Write E2E test skeleton in `tests/integration/test_rdf_semantic_layer_e2e.py`: seed IRIS with known Turtle fixture via `import_rdf()`, call `export_rdf()`, re-parse output with rdflib, assert all triples present (uses `iris_connection` fixture)

### Implementation

- [x] T014 [US1] Implement `_mint_iri(node_id, base_uri)` helper and `_node_to_uri()` in `iris_vector_graph/_engine/rdf_export.py`
- [x] T015 [US1] Implement `register_namespace(prefix, uri)` and `list_namespaces()` with persistence to `Graph_KG.rdf_namespaces` in `iris_vector_graph/_engine/rdf_export.py`
- [x] T016 [US1] Implement `_build_rdflib_graph(conn, label_filter, graph_id, node_ids, base_uri)` in `iris_vector_graph/_engine/_rdf_utils.py` — streaming cursor over `rdf_labels`, `rdf_props`, `rdf_edges`; batch_size=500 rows per fetch; import and call from `rdf_export.py` and `shacl.py`
- [x] T017 [US1] Implement qualifier reification in `iris_vector_graph/_engine/rdf_export.py`: edges with non-null `qualifiers` JSON emit a blank node reifier `_r = BNode()` with `g.add((_r, URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#reifies"), _statement_uri))` as a plain SPO triple (rdflib 6/7 has no native rdf:reifies support — use `URIRef(RDF + "reifies")` directly); qualifier key-value pairs added as properties on `_r`
- [x] T018 [US1] Implement `export_rdf(path, format, label_filter, graph_id, node_ids, base_uri)` — calls `_build_rdflib_graph()`, binds registered namespaces, serializes in `iris_vector_graph/_engine/rdf_export.py`
- [x] T019 [US1] Implement `export_rdf_from_cypher(query, path, parameters, format, base_uri)` — executes Cypher, projects node/edge results as triples into rdflib Graph, serializes in `iris_vector_graph/_engine/rdf_export.py`
- [x] T020 [US1] Add import guard at top of `rdf_export.py`: `try: import rdflib ... except ImportError: rdflib = None`; raise with hint in all public methods

### Phase Gate

- [x] T021 [US1] Run E2E round-trip test (T013) against live IRIS container; verify all seeded triples survive export→re-import cycle; assert triple count matches

---

## Phase 3: US2 — SHACL Core Validation (P2)

**Goal**: `engine.validate_shacl()` returning structured `ValidationReport` from any shapes source.
**Phase gate**: E2E test seeding Patient nodes into IRIS and validating against a `sh:minCount` shape passes.

### Unit Tests (write first)

- [x] T022 [US2] Write unit tests for `ValidationReport` and `Violation` dataclasses: `conforms`, `violations`, `to_dict()`, `__bool__()` in `tests/unit/test_shacl_validation.py`
- [x] T023 [US2] Write unit test: conforming graph → `report.conforms == True`, empty violations list in `tests/unit/test_shacl_validation.py`
- [x] T024 [US2] Write unit test: graph with missing required property → `report.conforms == False`, violation has `focus_node`, `shape`, `message`, `severity="Violation"` in `tests/unit/test_shacl_validation.py`
- [x] T025 [US2] Write unit test: `sh:Warning` severity violation → `conforms` stays `True`, violation `severity="Warning"` in `tests/unit/test_shacl_validation.py`
- [x] T026 [P] [US2] Write unit test: `shapes_source` as file path (Turtle) loads correctly in `tests/unit/test_shacl_validation.py`
- [x] T027 [P] [US2] Write unit test: `shapes_source` as rdflib `Graph` accepted without file I/O in `tests/unit/test_shacl_validation.py`
- [x] T028 [P] [US2] Write unit test: `shapes_source` as Turtle string parses correctly in `tests/unit/test_shacl_validation.py`
- [x] T029 [US2] Write unit test: unreachable HTTP shapes URL raises `IOError` with URL and status in `tests/unit/test_shacl_validation.py`
- [x] T030 [US2] Write unit test: `validate_shacl()` with `node_ids` only loads triples for those nodes into the data graph in `tests/unit/test_shacl_validation.py`
- [x] T031 [US2] Write unit test: missing pyshacl raises `ImportError` with `pip install iris-vector-graph[rdf]` hint in `tests/unit/test_shacl_validation.py`
- [x] T032 [US2] Write E2E test in `tests/integration/test_rdf_semantic_layer_e2e.py`: seed IRIS with Patient nodes (some missing required property), validate against inline `sh:minCount 1` NodeShape, assert violations contain the correct focus nodes

### Implementation

- [x] T033 [US2] Implement `ValidationReport` and `Violation` dataclasses in `iris_vector_graph/_engine/shacl.py`
- [x] T034 [US2] Implement `_load_shapes_graph(shapes_source)` — dispatches on type: file path (Turtle/JSON-LD via rdflib parse), rdflib Graph (pass-through), string (parse as Turtle), HTTP/HTTPS URL (fetch via urllib, parse) in `iris_vector_graph/_engine/shacl.py`
- [x] T035 [US2] Implement `_build_data_graph(node_ids)` in `iris_vector_graph/_engine/shacl.py` by importing `_build_rdflib_graph` from `iris_vector_graph/_engine/_rdf_utils.py` (NOT from rdf_export.py directly — use the shared util to avoid cross-module dependency); pass optional node_ids for scoping
- [x] T036 [US2] Implement `validate_shacl(shapes_source, node_ids)` — loads shapes graph, builds data graph, calls `pyshacl.validate(data_graph, shacl_graph=shapes_graph)`, parses report into `ValidationReport` in `iris_vector_graph/_engine/shacl.py`
- [x] T037 [US2] Add import guard for pyshacl at top of `shacl.py`; raise `ImportError` with install hint in `validate_shacl()`

### Phase Gate

- [x] T038 [US2] Run E2E SHACL test (T032) against live IRIS; verify violations correctly identify nodes missing required property; verify conforming nodes not reported

---

## Phase 4: US3 — PROV-O Temporal Alignment (P3)

**Goal**: `engine.prov_export()` serializing temporal edges as valid PROV-O Turtle/JSON-LD.
**Phase gate**: E2E test creating temporal edges and exporting PROV-O passes; rdflib confirms `prov:Activity` triples present.

### Unit Tests (write first)

- [x] T039 [US3] Write unit test: temporal edge with ts_start and ts_end produces `prov:Activity` with both `prov:startedAtTime` and `prov:endedAtTime` as `xsd:dateTime` in `tests/unit/test_prov_export.py`
- [x] T040 [US3] Write unit test: temporal edge with ts_start only → `prov:startedAtTime` present, `prov:endedAtTime` absent in `tests/unit/test_prov_export.py`
- [x] T041 [US3] Write unit test: edge predicate preserved as property on Activity; subject/object nodes appear as `prov:Entity` in `tests/unit/test_prov_export.py`
- [x] T042 [US3] Write unit test: `ts_start`/`ts_end` time-window filter on `prov_export()` excludes edges outside window in `tests/unit/test_prov_export.py`
- [x] T043 [US3] Write unit test: `prov_as_dict(edge_id)` returns correct keys (`activity`, `type`, `startedAtTime`, `used`, `predicate`, `object`) without file I/O in `tests/unit/test_prov_export.py`
- [x] T044 [US3] Write unit test: `prov_as_dict(unknown_edge_id)` raises `KeyError` in `tests/unit/test_prov_export.py`
- [x] T045 [US3] Write unit test: empty temporal store produces valid but empty PROV-O file (0 activities) in `tests/unit/test_prov_export.py`
- [x] T046 [US3] Write unit test: missing rdflib raises `ImportError` with install hint in `tests/unit/test_prov_export.py`
- [x] T047 [US3] Write E2E test in `tests/integration/test_rdf_semantic_layer_e2e.py`: create 3 temporal edges via `create_edge_temporal()`, call `prov_export("prov.ttl")`, parse with rdflib, query `?a a prov:Activity`, assert 3 results (uses `iris_connection` fixture)

### Implementation

- [x] T048 [US3] Implement `_ts_to_datetime(ts: int) -> str` converting Unix epoch to `"YYYY-MM-DDTHH:MM:SSZ"` ISO 8601 string in `iris_vector_graph/_engine/prov.py`
- [x] T049 [US3] Implement `_build_prov_graph(ts_start, ts_end)` — iterates `export_temporal_edges_ndjson()` cursor, builds rdflib Graph with prov:Activity, prov:Entity, prov:startedAtTime, prov:endedAtTime, prov:used triples; PROV-O namespace bound as `prov:` in `iris_vector_graph/_engine/prov.py`
- [x] T050 [US3] Implement `prov_as_dict(edge_id)` — fetches single temporal edge from IRIS, returns PROV-O mapping dict in `iris_vector_graph/_engine/prov.py`
- [x] T051 [US3] Implement `prov_export(path, format, ts_start, ts_end)` — calls `_build_prov_graph()`, serializes with rdflib in `iris_vector_graph/_engine/prov.py`
- [x] T052 [US3] Implement `prov_export_from_cypher(query, path, parameters, format)` — runs Cypher to get edge IDs, builds prov graph for those edges, serializes in `iris_vector_graph/_engine/prov.py`
- [x] T053 [US3] Add import guard for rdflib at top of `prov.py`; raise `ImportError` with install hint in all public methods

### Phase Gate

- [x] T054 [US3] Run E2E PROV-O test (T047) against live IRIS; verify 3 `prov:Activity` triples; verify `prov:startedAtTime` values match input timestamps; verify `prov:Entity` triples for all referenced nodes

---

## Phase 5: Polish & Cross-Cutting

- [x] T055 Bump version to `2.3.0` in `pyproject.toml`
- [x] T056 Add `rdf_namespaces` table creation to `initialize_schema()` in `iris_vector_graph/_engine/schema.py` (IF NOT EXISTS guard)
- [x] T057 [P] Update `README.md` with "Semantic Layer" section: export_rdf, validate_shacl, prov_export usage examples
- [x] T058 [P] Add CHANGELOG entry for v2.3.0: RDF export, SHACL validation, PROV-O temporal alignment
- [x] T059 Run full unit suite (`pytest tests/unit/`) and verify ≥90% coverage on new modules (`rdf_export.py`, `shacl.py`, `prov.py`)
- [x] T060 Run full integration suite (`pytest tests/integration/test_rdf_semantic_layer_e2e.py`) against default community container (`ivg-iris` / `iris_vector_graph`) — no enterprise features required; confirm all 3 phase gates pass

---

## Dependencies

```
T001 → T003 → T004          (schema before stubs before wiring)
T002                         (independent — pyproject.toml only)
T003, T004 → T014..T020      (US1 implementation needs stubs wired)
T005..T012 → T013            (unit tests before E2E test)
T013 → T021                  (E2E test written before phase gate run)
T021 → T022..T037            (US1 complete before US2 begins)
T022..T031 → T032            (unit tests before E2E test)
T032 → T038                  (E2E test written before phase gate run)
T038 → T039..T053            (US2 complete before US3 begins)
T039..T046 → T047            (unit tests before E2E test)
T047 → T054                  (E2E test written before phase gate run)
T054 → T055..T060            (all US complete before polish)
```

## Parallel Opportunities

- T005–T012 can all run in parallel (independent test cases, same file)
- T026, T027, T028 explicitly marked [P] (independent shapes-source type tests)
- T057, T058 can run in parallel (README and CHANGELOG are independent files)

## Implementation Strategy

**MVP**: Phase 1 setup + Phase 2 (US1 RDF export) alone is shippable. A graph
round-tripping through Turtle and back is immediately useful for SPARQL endpoint
publishing and rdflib pipeline integration. US2 and US3 add incrementally.

**Phase gate discipline**: Do NOT advance to the next phase until the current
phase's E2E test passes on live IRIS. T021 must pass before starting T022.
T038 must pass before starting T039.

---

## Summary

| Metric | Value |
|---|---|
| Total tasks | 60 |
| US1 (RDF Export) | T005–T021 = 17 tasks |
| US2 (SHACL) | T022–T038 = 17 tasks |
| US3 (PROV-O) | T039–T054 = 16 tasks |
| Setup/Foundational | T001–T004 = 4 tasks |
| Polish | T055–T060 = 6 tasks |
| Parallel opportunities | 10 tasks marked [P] |
| E2E phase gates | 3 (T021, T038, T054) |
