# Quickstart: spec-198 RDF Semantic Completeness Layer

## Setup

```bash
pip install 'iris-vector-graph[rdf]'
```

---

## US1: Export a graph as Turtle

```python
from iris_vector_graph.engine import IRISGraphEngine

engine = IRISGraphEngine(conn)

# Full graph export
result = engine.export_rdf("knowledge_graph.ttl")
# → {"triples": 87432, "nodes": 12001, "edges": 45230, "path": "knowledge_graph.ttl"}

# Subgraph by label
engine.export_rdf("proteins.nt", format="nt", label_filter=["Protein", "Disease"])

# Named graph only
engine.export_rdf("fhir.nq", graph_id="http://fhir.example.org/Patient")

# From a Cypher query
engine.export_rdf_from_cypher(
    "MATCH (p:Patient)-[r]->(e:Encounter) RETURN p, r, e LIMIT 1000",
    "patients.ttl"
)
```

## Register namespace prefixes (appear in Turtle output)

```python
engine.register_namespace("ex", "http://example.org/")
engine.register_namespace("fhir", "http://hl7.org/fhir/")
# Now export_rdf() Turtle output uses ex: and fhir: prefixes
```

---

## US2: Validate with SHACL shapes

```python
# From a shapes file
report = engine.validate_shacl("shapes/patient-shape.ttl")
if not report.conforms:
    for v in report.violations:
        print(f"FAIL {v.focus_node}: {v.message} [{v.severity}]")

# From a URL (published shapes)
report = engine.validate_shacl(
    "https://hl7.org/fhir/r5/patient.shacl.ttl"
)

# Scope to specific nodes
report = engine.validate_shacl("shapes/enc.ttl", node_ids=["Patient/001", "Patient/002"])

# JSON output
import json
print(json.dumps(report.to_dict(), indent=2))
```

### Example shapes file (patient-shape.ttl)

```turtle
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix fhir: <http://hl7.org/fhir/> .

:PatientShape a sh:NodeShape ;
    sh:targetClass fhir:Patient ;
    sh:property [
        sh:path fhir:birthDate ;
        sh:minCount 1 ;
        sh:datatype xsd:string ;
        sh:message "Patient must have a birthDate" ;
    ] .
```

---

## US3: Export temporal edges as PROV-O

```python
# Full PROV-O export
result = engine.prov_export("provenance.ttl")
# → {"activities": 1203, "entities": 890, "path": "provenance.ttl"}

# Time-windowed export
import time
one_hour_ago = int(time.time()) - 3600
engine.prov_export("recent.ttl", ts_start=one_hour_ago)

# From Cypher
engine.prov_export_from_cypher(
    "MATCH (p:Patient)-[r]->(e:Encounter) RETURN id(r)",
    "patient_prov.ttl"
)

# Single edge as dict (no file I/O)
prov = engine.prov_as_dict(edge_id=42)
# → {"activity": "urn:ivg:activity/42", "startedAtTime": "2026-01-15T10:30:00Z", ...}
```

### Load PROV-O into rdflib for downstream processing

```python
import rdflib
g = rdflib.Graph()
g.parse("provenance.ttl", format="turtle")
activities = list(g.subjects(rdflib.RDF.type, rdflib.URIRef("http://www.w3.org/ns/prov#Activity")))
print(f"{len(activities)} activities in provenance graph")
```

---

## Round-trip test

```python
# Export then re-import — should produce identical triples
engine.export_rdf("/tmp/export.ttl")
stats = engine.import_rdf("/tmp/export.ttl", format="turtle")
# All triples preserved
```
