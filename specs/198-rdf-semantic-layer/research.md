# Research: RDF Semantic Completeness Layer (spec-198)

## Decision 1: RDF Export — streaming vs full-load approach

**Decision**: Streaming batch via cursor iteration over rdf_edges/rdf_props/rdf_labels
tables, writing triples directly to rdflib Graph in chunks, then serializing.

**Rationale**: The existing `import_rdf()` in `_engine/snapshot.py` already uses
rdflib Graph/ConjunctiveGraph as the I/O object. Export mirrors that path in reverse:
cursor → rdflib triples → `graph.serialize(path, format=fmt)`. rdflib's serializers
are streaming-capable for N-Triples and N-Quads. For Turtle/JSON-LD rdflib buffers
in memory, but the graph is already in-memory at that point. The chunk pattern
(batch_size rows per cursor fetch) keeps peak memory bounded.

**Alternatives considered**:
- Direct SQL → Turtle template string generation (faster but fragile, hard to
  maintain namespace handling and blank node collision avoidance)
- Apache Jena via subprocess (no Python dependency but adds JVM requirement)

## Decision 2: Node IRI minting strategy

**Decision**: Bare string node IDs become `URIRef(f"{base_uri}{node_id}")` where
`base_uri` defaults to `"urn:ivg:"`. Full HTTP URIs already stored in node_id are
used as-is. Detection: `node_id.startswith("http") or node_id.startswith("urn:")`.

**Rationale**: urn:ivg: is a valid URN namespace, produces valid N-Triples/Turtle
without angle brackets in subject position, and is clearly project-scoped. Avoids
blank node issues (blank nodes lose identity across serialize/parse round-trips).

**Alternatives considered**:
- Blank nodes (lose identity on round-trip — rejected)
- `http://localhost/` base (implies an HTTP endpoint that doesn't exist — rejected)

## Decision 3: Namespace prefix registry

**Decision**: New `Graph_KG.rdf_namespaces` table (prefix VARCHAR, uri VARCHAR,
PRIMARY KEY prefix). Populated via `engine.register_namespace(prefix, uri)`.
Loaded at export time and bound to the rdflib Graph via `g.bind(prefix, uri)`.
No schema migration needed for existing graphs — table is created IF NOT EXISTS.

**Rationale**: Needs persistence across sessions so registered prefixes survive
restarts. A table is the simplest persistent store available. No new schema
paradigm — same pattern as `table_mappings`.

**Alternatives considered**:
- In-memory dict on engine instance (lost on restart — rejected for production use)
- JSON config file (out-of-band with IRIS data — rejected)

## Decision 4: SHACL data graph materialization

**Decision**: Load ivg data into an in-memory rdflib `ConjunctiveGraph` by iterating
rdf_edges, rdf_props, rdf_labels via cursor. When `node_ids` is provided, load only
triples where `s IN (node_ids)` to bound memory. Pass to `pyshacl.validate()`.

**Rationale**: Confirmed by clarification Q1. PySHACL's primary input is a rdflib
Graph or file path — in-memory Graph is the most direct path. For large graphs,
`node_ids` scoping is the escape valve. Full-graph SHACL validation on 100K+ nodes
is unusual in practice (SHACL is typically run on a focused subgraph or on newly
ingested data).

**Alternatives considered**:
- Temp N-Triples file (extra I/O, no benefit for typical validation workloads)
- PySHACL SPARQL endpoint mode (requires running a SPARQL server — rejected)

## Decision 5: PROV-O temporal edge mapping

**Decision**: Map `create_edge_temporal(s, p, o, ts_start, ts_end)` as:
```
:activity_{edge_id} a prov:Activity ;
    prov:startedAtTime "{ts_start}"^^xsd:dateTime ;
    prov:endedAtTime "{ts_end}"^^xsd:dateTime ;
    {p} :entity_{o} ;                    # predicate preserved
    prov:used :entity_{s} .

:entity_{s} a prov:Entity .
:entity_{o} a prov:Entity .
```
Source: `export_temporal_edges_ndjson()` in `_engine/temporal.py` provides the
cursor-level access pattern. Unix timestamps converted via
`datetime.utcfromtimestamp(ts).isoformat() + "Z"`.

**Rationale**: Maps cleanly to PROV-O without requiring new PROV-O-specific storage.
Preserves the original predicate as a property on the Activity (per FR-P3). Uses
`prov:used` for the source entity relationship — standard PROV-O for "this activity
consumed this entity."

**Alternatives considered**:
- `prov:wasInformedBy` between activities (models chains, not individual edges — deferred)
- `prov:wasGeneratedBy` on the object entity (correct for derived entities but adds
  complexity not required by the spec)

## Decision 6: New module location

**Decision**:
- `iris_vector_graph/_engine/rdf_export.py` — export_rdf, export_rdf_from_cypher
- `iris_vector_graph/_engine/shacl.py` — validate_shacl, ValidationReport, Violation
- `iris_vector_graph/_engine/prov.py` — prov_export, prov_as_dict, prov_export_from_cypher
- All three wired into `IRISGraphEngine` as mixins (same pattern as existing
  `SnapshotMixin`, `TemporalMixin`, etc.)

**Rationale**: Follows the established mixin pattern. Each module independently
importable and testable. No changes to existing engine.py surface beyond adding
the three mixins to the class hierarchy.

## Decision 7: rdflib version

**Decision**: rdflib 7.6.0 (currently installed). Spec says `>=6.0.0` — 7.x is
the superset. No API breaks between 6.x and 7.x for Graph, ConjunctiveGraph,
serialize(), parse(). Pin `>=6.0.0` in pyproject.toml to keep compatibility with
rdflib 6.x users.

## Decision 8: pyshacl version

**Decision**: pyshacl 0.25+ (spec requirement). Currently not installed. Add to
`[rdf]` and `[full]` extras. Import guarded at call site.
