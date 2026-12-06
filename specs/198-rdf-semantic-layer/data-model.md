# Data Model: RDF Semantic Completeness Layer (spec-198)

## New Schema Object

### Graph_KG.rdf_namespaces (new table)

```sql
CREATE TABLE IF NOT EXISTS Graph_KG.rdf_namespaces (
    prefix  VARCHAR(64)  NOT NULL,
    uri     VARCHAR(512) NOT NULL,
    CONSTRAINT pk_rdf_ns PRIMARY KEY (prefix)
);
```

Purpose: persists namespace prefix → URI mappings registered via
`engine.register_namespace(prefix, uri)`. Used at export time to bind prefixes
in Turtle/JSON-LD output.

No migration required for existing deployments — `IF NOT EXISTS` guard.

---

## New Python Objects

### ValidationReport

```python
@dataclass
class ValidationReport:
    conforms: bool
    violations: List[Violation]

    def to_dict(self) -> dict: ...
    def __bool__(self) -> bool: return self.conforms
```

### Violation

```python
@dataclass
class Violation:
    focus_node: str          # URI or urn:ivg: IRI of the failing node
    shape: str               # sh:NodeShape or sh:PropertyShape URI
    message: str             # sh:resultMessage value
    severity: str            # "Violation" | "Warning" | "Info"
    path: Optional[str]      # sh:resultPath predicate URI, if any
    value: Optional[str]     # sh:value that failed, if any
```

---

## Existing Schema (read-only, no changes)

All export and PROV-O sources read from existing tables:

| Table | Role |
|---|---|
| `Graph_KG.nodes` | Node existence and node_id |
| `Graph_KG.rdf_labels` | `(s, label)` → `rdf:type` triples |
| `Graph_KG.rdf_props` | `(s, key, val)` → datatype literal triples |
| `Graph_KG.rdf_edges` | `(s, p, o_id, qualifiers, graph_id)` → SPO triples |
| `^KG("tout")` | Temporal edge index (forward, by source+timestamp) |
| `^KG("tin")` | Temporal edge index (backward, by target+timestamp) |

---

## PROV-O Mapping (vocabulary projection, no storage change)

| ivg concept | PROV-O term |
|---|---|
| temporal edge | `prov:Activity` |
| edge subject node | `prov:Entity` (via `prov:used`) |
| edge object node | `prov:Entity` |
| `ts_start` (Unix int) | `prov:startedAtTime` (`xsd:dateTime`) |
| `ts_end` (Unix int) | `prov:endedAtTime` (`xsd:dateTime`) |
| edge predicate URI | preserved as property on Activity |
| edge_id | Activity IRI: `urn:ivg:activity/{edge_id}` |
| node_id | Entity IRI: `urn:ivg:entity/{node_id}` (or bare IRI if valid) |

---

## RDF Export Triple Mapping

| ivg source | RDF output |
|---|---|
| `rdf_labels(s, label)` | `<s> rdf:type <label>` |
| `rdf_props(s, key, val)` | `<s> <key> "val"^^xsd:string` (or typed literal) |
| `rdf_edges(s, p, o_id)` | `<s> <p> <o_id>` |
| `rdf_edges(s, p, o_id, graph_id)` | `<s> <p> <o_id> <graph_id>` (N-Quads) |
| `rdf_edges(... qualifiers)` | reifier node via `rdf:reifies` + qualifier properties |
| numeric `rdf_props.val` | `"val"^^xsd:decimal` or `xsd:integer` |
| boolean `rdf_props.val` | `"true"^^xsd:boolean` |
