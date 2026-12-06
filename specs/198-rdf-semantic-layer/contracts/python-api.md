# Python API Contracts: spec-198 RDF Semantic Completeness Layer

All methods added to `IRISGraphEngine` via mixins. No existing methods changed.

---

## US1: RDF Export

### `engine.export_rdf(path, format=None, label_filter=None, graph_id=None, node_ids=None, base_uri="urn:ivg:")`

Exports graph data to an RDF file.

**Parameters**:
- `path: str` — output file path
- `format: str | None` — `"turtle"`, `"nt"`, `"nquads"`, `"json-ld"`. Inferred
  from extension if None.
- `label_filter: list[str] | None` — export only nodes with these labels
- `graph_id: str | None` — export only triples in this named graph
- `node_ids: list[str] | None` — export only these nodes and their edges
- `base_uri: str` — IRI prefix for bare string node IDs. Default: `"urn:ivg:"`

**Returns**: `dict` — `{"triples": int, "nodes": int, "edges": int, "path": str}`

**Raises**:
- `ImportError` — rdflib not installed (with install hint)
- `ValueError` — unsupported format
- `IOError` — path not writable

---

### `engine.export_rdf_from_cypher(query, path, parameters=None, format=None, base_uri="urn:ivg:")`

Runs a Cypher query and serializes the result nodes/edges as RDF.

**Parameters**:
- `query: str` — openCypher query returning nodes and/or relationships
- `path: str` — output file path
- `parameters: dict | None` — Cypher bind parameters
- `format: str | None` — same as export_rdf
- `base_uri: str` — IRI prefix for bare string node IDs

**Returns**: `dict` — `{"triples": int, "path": str}`

**Raises**: same as export_rdf

---

### `engine.register_namespace(prefix, uri)`

Registers a namespace prefix for use in Turtle/JSON-LD export output.
Persisted to `Graph_KG.rdf_namespaces`.

**Parameters**:
- `prefix: str` — e.g. `"ex"`
- `uri: str` — e.g. `"http://example.org/"`

**Returns**: `None`

---

### `engine.list_namespaces()`

Returns all registered namespaces.

**Returns**: `dict[str, str]` — `{prefix: uri}`

---

## US2: SHACL Validation

### `engine.validate_shacl(shapes_source, node_ids=None)`

Validates the graph against SHACL Core shapes.

**Parameters**:
- `shapes_source: str | rdflib.Graph` — one of:
  - File path to Turtle/JSON-LD shapes file
  - HTTP/HTTPS URL to published shapes
  - Turtle/JSON-LD string
  - rdflib `Graph` object
- `node_ids: list[str] | None` — if provided, validate only these focus nodes

**Returns**: `ValidationReport`

```python
@dataclass
class ValidationReport:
    conforms: bool
    violations: List[Violation]
    def to_dict(self) -> dict: ...
    def __bool__(self) -> bool: ...

@dataclass
class Violation:
    focus_node: str
    shape: str
    message: str
    severity: str        # "Violation" | "Warning" | "Info"
    path: Optional[str]
    value: Optional[str]
```

**Raises**:
- `ImportError` — pyshacl not installed (`pip install 'iris-vector-graph[rdf]'`)
- `IOError` — shapes URL unreachable (includes URL and HTTP status)
- `ValueError` — shapes_source type not recognised

---

## US3: PROV-O Export

### `engine.prov_export(path, format="turtle", ts_start=None, ts_end=None)`

Serializes temporal edges as PROV-O.

**Parameters**:
- `path: str` — output file path
- `format: str` — `"turtle"` or `"json-ld"`
- `ts_start: int | None` — Unix timestamp lower bound (inclusive)
- `ts_end: int | None` — Unix timestamp upper bound (inclusive)

**Returns**: `dict` — `{"activities": int, "entities": int, "path": str}`

**Raises**:
- `ImportError` — rdflib not installed
- `IOError` — path not writable

---

### `engine.prov_export_from_cypher(query, path, parameters=None, format="turtle")`

Exports PROV-O for temporal edges matching a Cypher query.

**Parameters**:
- `query: str` — Cypher returning temporal edge IDs or node pairs
- `path: str` — output file path
- `parameters: dict | None`
- `format: str` — `"turtle"` or `"json-ld"`

**Returns**: `dict` — `{"activities": int, "path": str}`

---

### `engine.prov_as_dict(edge_id)`

Returns the PROV-O mapping for a single temporal edge as a Python dict.
No file I/O.

**Parameters**:
- `edge_id: int | str` — temporal edge identifier

**Returns**:
```python
{
    "activity": "urn:ivg:activity/{edge_id}",
    "type": "prov:Activity",
    "startedAtTime": "2026-01-15T10:30:00Z",   # xsd:dateTime string
    "endedAtTime": "2026-01-15T12:00:00Z",
    "used": "urn:ivg:entity/{subject_node_id}",
    "predicate": "http://example.org/admitted",
    "object": "urn:ivg:entity/{object_node_id}",
}
```

**Raises**: `KeyError` — edge_id not found

---

## New Optional Dependency Group

```toml
# pyproject.toml addition
[project.optional-dependencies]
rdf = [
    "rdflib>=6.0.0",
    "pyshacl>=0.25.0",
]
```

Install: `pip install 'iris-vector-graph[rdf]'`
