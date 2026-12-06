# Feature Specification: RDF Semantic Completeness Layer

**Feature Branch**: `198-rdf-semantic-layer`
**Created**: 2026-06-17
**Status**: Draft

## Overview

ivg stores all data as W3C-aligned SPO triples and supports OWL 2 RL inference,
but lacks three capabilities practitioners need to use it as a full semantic
layer: a way to get data back out as standard RDF, a way to validate graph data
against published shape constraints, and a way to expose the provenance of
temporal graph mutations in a standard vocabulary. This spec closes those gaps,
targeting v2.3.0.

---

## User Scenarios & Testing

### User Story 1 — RDF Export (Priority: P1)

A data engineer has loaded a biomedical knowledge graph into ivg (proteins,
pathways, diseases). They want to publish a snapshot to a SPARQL endpoint
(e.g., Apache Jena Fuseki) and share it with collaborators who use rdflib
pipelines. They call `engine.export_rdf("kg.ttl")` and get a valid Turtle file
they can load into any RDF triplestore or process with rdflib.

**Why this priority**: Largest interoperability gap. Unblocks SPARQL endpoint
publishing, KGX/Biolink pipelines, and the FHIR use case. Foundational for
round-tripping data in and out of ivg.

**Independent Test**: Export a graph loaded from a known Turtle fixture,
re-parse the output with rdflib, verify all triples round-trip correctly.
Deliverable: working `engine.export_rdf()` independent of US2 and US3.

**Acceptance Scenarios**:

1. **Given** a graph with nodes, edges, labels, and properties, **When**
   `engine.export_rdf("out.ttl", format="turtle")` is called, **Then** the
   output is valid Turtle parseable by rdflib with no errors.

2. **Given** a graph with named graphs, **When**
   `engine.export_rdf("out.nq", format="nquads")` is called, **Then** named
   graph URIs are preserved in the N-Quads output.

3. **Given** a graph with 10,000 nodes and 50,000 edges, **When** exported to
   N-Triples, **Then** export completes in under 60 seconds and triple count
   matches what is stored.

4. **Given** a Cypher query that returns a subgraph, **When**
   `engine.export_rdf_from_cypher(query, "sub.ttl")` is called, **Then** only
   nodes and edges matching the query are serialized.

5. **Given** an export call with `label_filter=["Protein", "Disease"]`, **Then**
   only nodes with those labels and their connecting edges are included.

6. **Given** a registered namespace prefix (e.g., `ex:` → `http://example.org/`),
   **Then** Turtle output uses the registered prefix rather than the bare URI.

7. **Given** edge qualifiers (RDF-star inline metadata) on an edge, **Then**
   they are serialized as reifier nodes using `rdf:reifies` vocabulary in
   Turtle/N-Quads output.

---

### User Story 2 — SHACL Core Validation (Priority: P2)

A FHIR data engineer ingests Patient/Encounter records into ivg and wants to
validate them against HL7 FHIR R5 SHACL shapes before downstream processing.
They call `engine.validate_shacl("fhir-r5-patient.ttl")` and get back a
structured report: whether the graph conforms, and a list of violations with
focus node, shape name, message, and severity.

**Why this priority**: FHIR shape validation is a table-stakes requirement for
the a partner use case. PySHACL is a drop-in Python integration with
no new service dependencies.

**Independent Test**: Load a graph with a known constraint violation, validate
against a hand-written NodeShape, verify the violation appears in the report.
Deliverable: working `engine.validate_shacl()` independent of US1 and US3.

**Acceptance Scenarios**:

1. **Given** a graph that satisfies all shapes, **When**
   `engine.validate_shacl(shapes)` is called, **Then** `report.conforms == True`
   and `report.violations` is empty.

2. **Given** a graph with a node missing a required property, **When** validated
   against a shape requiring that property, **Then** `report.conforms == False`
   and the violation includes the focus node URI, shape name, and message.

3. **Given** a shapes file path (Turtle), **When** passed as `shapes_source`,
   **Then** it loads and validates without the caller managing rdflib objects.

4. **Given** a shapes graph as an rdflib `Graph` object, **When** passed
   directly, **Then** it is accepted without file I/O.

5. **Given** an HTTP/HTTPS URL pointing to published SHACL shapes, **When**
   passed as `shapes_source`, **Then** shapes are fetched and validation runs.

6. **Given** a `sh:Warning`-severity violation, **Then** `severity: "Warning"`
   and `report.conforms` remains `True`.

7. **Given** pyshacl is not installed, **When** `validate_shacl()` is called,
   **Then** an `ImportError` is raised with an install hint, not a crash.

---

### User Story 3 — PROV-O Temporal Alignment (Priority: P3)

An ML engineer uses ivg's temporal edges to track FHIR event ingestion (patient
admitted → encounter created → lab result posted). They want to hand off the
provenance chain to an agentic orchestrator that understands W3C PROV-O. They
call `engine.prov_export("prov.ttl")` and get a PROV-O Turtle file where
temporal edges are `prov:Activity`, entities are `prov:Entity`, and timestamps
are `prov:startedAtTime`/`prov:endedAtTime` — without migrating any storage.

**Why this priority**: Completes the semantic story and directly enables
agentic provenance pipelines (per PROV-AGENT, arXiv:2508.02866). Lower
priority because fewer immediate consumer integrations exist today.

**Independent Test**: Create temporal edges via `create_edge_temporal()`, call
`prov_export()`, parse the output with rdflib, verify PROV-O triples are
present. Fully testable without US1 or US2.

**Acceptance Scenarios**:

1. **Given** temporal edges created via `create_edge_temporal(s, p, o,
   ts_start, ts_end)`, **When** `engine.prov_export("prov.ttl")` is called,
   **Then** the output contains `prov:Activity` nodes with `prov:startedAtTime`
   and `prov:endedAtTime` as `xsd:dateTime` literals.

2. **Given** temporal edges between entities A and B, **Then** A and B appear
   as `prov:Entity` nodes in the output.

3. **Given** the predicate of a temporal edge, **Then** it is preserved as a
   typed property on the Activity, retaining the original predicate URI.

4. **Given** a time window filter `(ts_start, ts_end)` on `prov_export()`,
   **Then** only temporal edges overlapping the window are included.

5. **Given** `engine.prov_export_from_cypher(query, "prov.ttl")`, **Then**
   only temporal edges matching the Cypher query are exported.

6. **Given** `engine.prov_as_dict(edge_id)`, **Then** the PROV-O mapping for
   that edge is returned as a dict without file I/O.

7. **Given** the PROV-O output parsed by rdflib, **When** queried for
   `?a a prov:Activity`, **Then** at least one result is returned per temporal
   edge exported.

---

### Edge Cases

- Empty graph export returns a valid but empty RDF file (0 triples), not an
  error.
- A node property value that is not a valid RDF literal type is serialized as
  a plain string literal with a warning logged.
- A shapes IRI that is unreachable raises `IOError` with the URL and HTTP
  status — not a silent empty result.
- A temporal edge with `ts_start` but no `ts_end` emits `prov:startedAtTime`
  only; `prov:endedAtTime` is omitted.
- A Cypher export query that returns no nodes produces a valid empty RDF file.
- Node IDs that are bare strings (not IRIs) are minted as `urn:ivg:<id>` by
  default; configurable via `base_uri` parameter.

---

## Requirements

### Functional Requirements

- **FR-E1**: `engine.export_rdf(path, format, label_filter, graph_id,
  node_ids, base_uri)` exports the graph to file. Format inferred from file
  extension if omitted. Supported formats: `turtle`, `nt`, `nquads`,
  `json-ld`.
- **FR-E2**: `engine.export_rdf_from_cypher(query, path, parameters, format)`
  runs a Cypher query and serializes the result as RDF triples.
- **FR-E3**: Export is streaming/batched — memory usage is bounded regardless
  of graph size.
- **FR-E4**: Registered namespace prefixes are used in Turtle and JSON-LD
  output.
- **FR-E5**: Edge qualifiers are serialized using `rdf:reifies` vocabulary
  when present; plain edges without qualifiers use standard SPO triples.
- **FR-E6**: Node properties become RDF datatype literals (numeric, boolean)
  or plain string literals as appropriate.
- **FR-S1**: `engine.validate_shacl(shapes_source, node_ids)` validates the
  data graph. `shapes_source` accepts: file path, rdflib `Graph`,
  Turtle/JSON-LD string, or HTTP/HTTPS URL. The ivg data graph is materialized
  into an in-memory rdflib Graph; when `node_ids` is provided only those nodes
  and their immediate triples are loaded, keeping memory bounded.
- **FR-S2**: Returns `ValidationReport(conforms: bool, violations: list)`.
  Each `Violation` has `focus_node`, `shape`, `message`, `severity`, `path`,
  `value`.
- **FR-S3**: `ValidationReport` is JSON-serializable via `.to_dict()`.
- **FR-S4**: All SHACL Core constraint components are supported via PySHACL.
- **FR-S5**: Missing pyshacl raises `ImportError` with install hint.
- **FR-P1**: `engine.prov_export(path, format, ts_start, ts_end)` serializes
  temporal edges as PROV-O. Formats: `turtle`, `json-ld`.
- **FR-P2**: Each temporal edge maps to `prov:Activity` with
  `prov:startedAtTime`/`prov:endedAtTime` as `xsd:dateTime` literals.
- **FR-P3**: Referenced nodes map to `prov:Entity`.
- **FR-P4**: `engine.prov_export_from_cypher(query, path)` filters by Cypher
  query.
- **FR-P5**: `engine.prov_as_dict(edge_id)` returns PROV-O mapping dict
  without file I/O.
- **FR-P6**: No schema migration required — PROV-O is a vocabulary projection
  over existing temporal globals and tables.
- **FR-D1**: New `[rdf]` optional dependency group: `rdflib>=6.0.0`,
  `pyshacl>=0.25.0`. Both also added to `[full]`.
- **FR-D2**: All three features degrade gracefully (clear `ImportError`) when
  `[rdf]` is not installed.

### Key Entities

- **ValidationReport**: Return value of `validate_shacl()`. Has
  `conforms: bool` and `violations: List[Violation]`.
- **Violation**: Single SHACL constraint failure — focus_node, shape, message,
  severity, path, value.
- **rdf_edges / rdf_props / rdf_labels**: Source tables for RDF export.
- **^KG("tout"/"tin")**: IRIS globals backing temporal edges; source for
  PROV-O export.
- **prov:Activity**: RDF representation of a temporal edge (what happened,
  when).
- **prov:Entity**: RDF representation of a graph node in a temporal edge.

---

## Success Criteria

### Measurable Outcomes

- **SC-001**: A graph exported via `export_rdf()` and re-imported via the
  existing `import_rdf()` round-trips all nodes, edges, labels, and properties
  without data loss.
- **SC-002**: Full export of 100,000 nodes / 500,000 edges completes in under
  120 seconds with peak memory usage under 2 GB.
- **SC-003**: SHACL validation results on the same shapes/data combination
  match PySHACL's own test suite output — 100% agreement on conforms/violations.
- **SC-004**: PROV-O output validates against the PROV-O OWL ontology without
  constraint violations (verifiable with rdflib).
- **SC-005**: A FHIR engineer can validate Patient nodes against an HL7 R5
  shape file in a single `validate_shacl()` call with no rdflib boilerplate.
- **SC-006**: Unit test coverage ≥ 90% on all new modules.
- **SC-007**: All new public methods raise `ImportError` with install hint when
  optional dependencies are absent.

---

## Out of Scope

- SPARQL 1.1/1.2 query support (strategic decision deferred)
- RDF 1.2 `rdf:reifies` vocabulary migration of existing qualifier storage
- OWL-over-MCP tool ontology (spec-199)
- SHACL-SPARQL and SHACL-AF advanced profiles (SHACL Core only)
- SHACL 1.2 (still Working Draft as of 2026-06)
- Incremental/streaming OWL inference (RDFox-style)
- KGX / Biolink Model export format
- PROV-O ingest (reading PROV-O into temporal edges)
- SPARQL UPDATE for provenance write-back

---

## Clarifications

### Session 2026-06-17

- Q: How should validate_shacl() materialize the ivg data graph for PySHACL? → A: Load full data graph into rdflib Graph in memory; use node_ids filter to scope when provided.

---

## Assumptions

- rdflib 6.x is the serialization and graph backend for all three features.
- pyshacl 0.25+ is the SHACL validation backend (Python-native, no JVM).
- PROV-O namespace: `http://www.w3.org/ns/prov#` (W3C Recommendation, stable).
- Temporal timestamps are Unix epoch integers converted to `xsd:dateTime` on
  export.
- The existing `import_rdf()` in `_engine/snapshot.py` is the reference for
  round-trip correctness testing.
- No IRIS schema changes needed — all three features are read-only projections.
- Bare string node IDs are minted as `urn:ivg:<id>` by default, configurable
  via `base_uri`.
