# Data Model: GraphStore Protocol (Spec 156)

**Date**: 2026-05-15 | **For**: `specs/156-graphstore-protocol/plan.md`

---

## Entities

### 1. `GraphStore` (Protocol)

The runtime-checkable structural interface. Not instantiated directly.

```python
# iris_vector_graph/store_protocol.py
@runtime_checkable
class GraphStore(Protocol):
    ...  # 25 methods — see contracts/graph_store_protocol.py
```

**Fields**: None (Protocol has no instance state by definition)  
**Relationships**: Implemented by `IRISGraphStore`, `ArnoFjallStore`, `ArnoGlobalsStore`  
**Validation**: `isinstance(store, GraphStore)` returns True if all 25 method signatures match

---

### 2. `IRISGraphStore`

Concrete implementation backed by IRIS SQL + ObjectScript globals.

```python
# iris_vector_graph/stores/iris_sql_store.py
class IRISGraphStore:
    conn: Any                          # IRIS connection (irispython or EmbeddedConnection)
    _arno_capabilities: dict           # Cached from Graph.KG.NKGAccel.Capabilities()
    _arno_cap_checked: bool            # Whether _detect_arno() has run this session
```

**Fields**:
| Field | Type | Source |
|-------|------|--------|
| `conn` | `Any` (IRIS connection) | Passed at init — same conn as engine |
| `_arno_capabilities` | `dict` | Populated by `_detect_arno()` on first BFS call |
| `_arno_cap_checked` | `bool` | Guard to avoid repeated $ZF probe calls |

**Relationships**: Instantiated by `IRISGraphEngine.__init__` when no `store=` is passed  
**State transitions**: `_arno_cap_checked = False` → `_detect_arno()` probe → `_arno_cap_checked = True`

---

### 3. `IRISGraphEngine` (modified)

The orchestrator. Gains a `_store` reference; all other state unchanged.

```python
class IRISGraphEngine:
    conn: Any                          # IRIS connection — for non-store operations
    _store: GraphStore                 # Injected or default IRISGraphStore(conn)
    # ... all existing fields unchanged
```

**New fields**:
| Field | Type | Default | Purpose |
|-------|------|---------|---------|
| `_store` | `GraphStore` | `IRISGraphStore(conn)` | All graph reads/writes/traversal/analytics/temporal |

**Unchanged fields** (sample):
| Field | Type | Purpose |
|-------|------|---------|
| `conn` | `Any` | Schema init, embed_nodes, import_rdf, snapshots |
| `_index_registry` | `dict` | VecIndex/BM25/IVF/PLAID index names |
| `_table_mapping_cache` | `dict` | SQL table bridge mappings |
| `embedder` | `Any` | SentenceTransformer or custom callable |
| `vector_dtype` | `str` | DOUBLE or FLOAT |
| `embedding_dimension` | `Optional[int]` | Embedding vector width |
| `capabilities` | `IRISCapabilities` | ObjectScript/arno availability flags |

---

### 4. `IVGResult` (unchanged)

Return type for all `GraphStore` methods.

```python
class IVGResult(BaseModel):
    columns: list = []
    rows: list = []
    error: Optional[str] = None
    metadata: QueryMetadata = QueryMetadata()
    sql: Optional[str] = None
    params: Optional[list] = None
```

All `GraphStore` methods return `IVGResult`. Methods with no row output return `IVGResult(columns=[], rows=[])`. Failed operations return `IVGResult(error="<message>")`. Unsupported operations return `IVGResult(error="not supported")`.

---

### 5. Capabilities Dict

Returned by `store.capabilities()`. Drives engine routing logic.

```python
# Capabilities dict schema
{
    # Query execution
    "native_sql": bool,              # True: store can execute raw SQL
    
    # Traversal
    "bfs": bool,
    "shortest_path": bool,
    "weighted_shortest_path": bool,
    
    # Analytics
    "ppr": bool,
    "pagerank": bool,
    "wcc": bool,
    "cdlp": bool,
    "subgraph": bool,
    "knn_vec": bool,
    
    # Temporal
    "temporal_edges": bool,
    "temporal_window_query": bool,
    "temporal_cypher": bool,
    "temporal_aggregate": bool,
    
    # Future extension point
    # "native_props": bool,          # If True, query_nodes() is fully optimized
}
```

**Caching**: Engine caches `capabilities()` result at init. Refreshed on explicit `engine.reset_capabilities()` call (not yet implemented — deferred).

---

## Method Input/Output Contracts

### Node/Edge Read Group

| Method | Key Inputs | Output Columns |
|--------|-----------|----------------|
| `get_nodes(ids, props)` | `ids: list[str]`, `props: list[str]\|None` | `["id", "labels"] + props` |
| `get_node_labels(ids)` | `ids: list[str]` | `["id", "labels"]` (labels = JSON array string) |
| `query_nodes(label, filters, props, limit)` | `label_filter: str\|None`, `property_filters: dict\|None`, `return_properties: list\|None`, `limit: int` | `["id", "labels"] + return_properties` |

### Mutation Group

| Method | Key Inputs | Output Columns |
|--------|-----------|----------------|
| `write_nodes(nodes)` | `nodes: list[{id, labels, properties}]` | `["written"]` → `[[N]]` |
| `write_edges(edges)` | `edges: list[{source, predicate, target, weight, qualifiers}]` | `["written"]` → `[[N]]` |
| `delete_nodes(ids)` | `ids: list[str]` | `["deleted"]` → `[[N]]` |
| `delete_edges(edges)` | `edges: list[(src, pred, tgt)]` | `["deleted"]` → `[[N]]` |

### Traversal Group

| Method | Key Inputs | Output Columns |
|--------|-----------|----------------|
| `execute_bfs(src, preds, hops, dir, max)` | all str/int/list | `["id", "hops", "pred"]` |
| `execute_shortest_path(src, tgt, preds, hops, dir, all)` | all str/int/bool | `["path", "length"]` (path = JSON) |
| `execute_weighted_shortest_path(src, tgt, prop, hops)` | all str/int | `["path", "totalCost"]` |

### Analytics Group

| Method | Key Inputs | Output Columns |
|--------|-----------|----------------|
| `execute_ppr(seeds, damping, max_iter)` | `seeds: list[str]`, floats | `["id", "score"]` |
| `execute_pagerank(damping, max_iter)` | floats, int | `["id", "score"]` |
| `execute_wcc()` | — | `["id", "component_id"]` |
| `execute_cdlp(max_iter)` | int | `["id", "community_id"]` |
| `execute_subgraph(seeds, hops, types, max)` | list, int, list, int | `["nodes", "edges"]` (JSON strings) |
| `execute_knn_vec(vec, k, label)` | `vec: list[float]`, int, str\|None | `["id", "score"]` |

### Temporal Group

| Method | Key Inputs | Output Columns |
|--------|-----------|----------------|
| `write_temporal_edge(src, pred, tgt, ts, w, attrs, upsert)` | all typed | `[]` (empty on success) |
| `bulk_write_temporal_edges(edges, upsert)` | `edges: list[dict]` | `["inserted"]` → `[[N]]` |
| `execute_temporal_window_query(src, pred, start, end, dir)` | all typed | `["source","predicate","target","timestamp","weight"]` |
| `execute_temporal_cypher(src, preds, start, end, dir, hops)` | all typed | `["id","hops","pred","ts"]` |
| `get_temporal_aggregate(src, pred, metric, start, end)` | all typed | `["value"]` → `[[float]]` |

---

## Routing State Machine

The engine's `execute_cypher()` routing logic expressed as a decision tree:

```
execute_cypher(cypher, parameters)
│
├─ regex fast-path match (khop, approx_count_distinct)?
│   └─ YES → return fast-path result (unchanged, no store dispatch)
│
├─ parse_query(cypher) → parsed AST
│
├─ parsed.procedure_call?
│   └─ YES → _try_system_procedure() → store.execute_knn_vec() | store.execute_ppr() | etc.
│
├─ parsed.subsequent_queries (multi-part WITH chain)?
│   └─ YES → _execute_multi_part() → repeated store dispatch per part
│
├─ parsed.var_length_paths?
│   ├─ vl["weighted"] → store.execute_weighted_shortest_path()
│   ├─ vl["shortest"] / vl["all_shortest"] → store.execute_shortest_path()
│   ├─ vl["temporal_window"] → store.execute_temporal_cypher()
│   └─ default → store.execute_bfs()
│
├─ capabilities()["native_sql"] = True?
│   ├─ YES → translate_to_sql(parsed) → SQL string
│   │   ├─ is_transactional → store.execute_transaction(stmts, params)
│   │   └─ standard → store.execute_sql(sql, params)
│   └─ NO → route via AST
│       ├─ CREATE/MERGE → store.write_nodes() / store.write_edges()
│       ├─ DELETE → store.delete_nodes() / store.delete_edges()
│       ├─ SET → store.write_nodes() with property update
│       └─ MATCH → store.query_nodes(label_filter, property_filters, return_props, limit)
│
└─ return IVGResult
```

---

## File Layout (concrete paths)

```
iris_vector_graph/
├── store_protocol.py              # GraphStore Protocol definition
├── stores/
│   ├── __init__.py                # from .iris_sql_store import IRISGraphStore
│   └── iris_sql_store.py          # IRISGraphStore implementation
├── engine.py                      # Modified: store= param + routing delegation
└── __init__.py                    # Modified: export GraphStore, IRISGraphStore
```

No new external dependencies. No schema changes. No IRIS configuration changes.
