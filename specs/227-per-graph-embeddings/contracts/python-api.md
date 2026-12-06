# Contract: Python API (4.0.0)

**Spec**: [../spec.md](../spec.md) **Data model**:
[../data-model.md](../data-model.md)

This library has no HTTP surface for embeddings, so the contract is the Python
call surface plus the SQL objects in [sql-schema.md](./sql-schema.md). Every
signature below is stated as it exists at 3.2.0 and as it must exist at 4.0.0.
`graph` is keyword-only everywhere it is added, so a positional call written for
3.2.0 fails loudly instead of silently binding a graph to the wrong argument.

`DEFAULT_GRAPH = ""`. Passing `graph=None` means "the default graph", not "every
graph"; there is no value that means every graph (FR-004).

---

## 1. Writes — `iris_vector_graph/_engine/embeddings.py`

```python
# 3.2.0
def store_embedding(self, node_id, embedding, metadata=None, dtype=None) -> bool
def store_embeddings(self, items, dtype=None) -> bool

# 4.0.0
def store_embedding(self, node_id, embedding, metadata=None, dtype=None,
                    *, graph: Optional[str] = None,
                    model_key: Optional[str] = None) -> bool
def store_embeddings(self, items, dtype=None,
                     *, graph: Optional[str] = None,
                     model_key: Optional[str] = None) -> bool
```

### Behaviour

| Condition                                          | Outcome                                                                     |
| -------------------------------------------------- | --------------------------------------------------------------------------- |
| `graph` omitted                                    | writes to the default graph `""` (FR-002)                                   |
| `(graph, model_key)` has no route                  | route and table are created, then the write proceeds (FR-013)               |
| node absent from `(graph, node_id)`                | `ValueError` naming the graph — `_assert_node_exists` becomes graph-aware   |
| vector width ≠ route's recorded dimension          | `EmbeddingIdentityConflict` naming the graph, nothing written (FR-016)      |
| `model_key` ≠ route's recorded model at same width | `EmbeddingIdentityConflict` naming the graph (spec 226 rule, now per route) |
| batch with mixed widths                            | refused whole, before the first INSERT (3.2.0 behaviour, kept)              |

`items` in `store_embeddings` may carry a per-item `"graph"` key; when present
it overrides the call's `graph` for that item, and each distinct
`(graph, model)` is checked against its own route before anything is written.

---

## 2. Reads and search — `iris_vector_graph/_engine/vector.py`

```python
# 3.2.0
def kg_KNN_VEC(self, query_vector, k=50, label_filter=None, dtype=None) -> List[Tuple[str, float]]
def vector_search(self, table, vector_col, query_embedding, top_k=10,
                  id_col="id", return_cols=None, score_threshold=None) -> List[dict]

# 4.0.0
def kg_KNN_VEC(self, query_vector, k=50, label_filter=None, dtype=None,
               *, graph: Optional[str] = None,
               model_key: Optional[str] = None) -> List[Tuple[str, float]]
def vector_search(self, table, vector_col, query_embedding, top_k=10,
                  id_col="id", return_cols=None, score_threshold=None,
                  *, graph: Optional[str] = None) -> List[dict]
```

**`kg_KNN_VEC`**

| Condition                         | Outcome                                                                         |
| --------------------------------- | ------------------------------------------------------------------------------- |
| `graph` omitted                   | searches the default graph only (FR-003)                                        |
| no route for `(graph, model_key)` | returns `[]`, creates nothing (FR-013)                                          |
| `query_vector` is a node ID       | the node is looked up **within `graph`**; absent → `[]`                         |
| query width ≠ route width         | `ValueError` naming both widths, no score returned (FR-005 of spec 226, SC-005) |
| `label_filter` given              | matched against `rdf_labels` rows **of that graph** (FR-035)                    |
| server-side procedure unavailable | client-side fallback runs with identical scope (FR-003)                         |

The four SQL variants inside the method each gain the graph predicate. Scope
must be identical across all four, which is what the Story 1 e2e test asserts.

**`vector_search`** — the generic table-and-column helper (FR-041):

| Condition                                            | Outcome                                                                |
| ---------------------------------------------------- | ---------------------------------------------------------------------- |
| `table` is a routed embedding table, `graph` given   | scoped to that graph                                                   |
| `table` is a routed embedding table, `graph` omitted | `ValueError`: refused with a stated reason, not widened, not defaulted |
| `table` is not an embedding route                    | 3.2.0 behaviour unchanged; `graph` is ignored and that is documented   |

"Is a routed embedding table" is decided by a registry lookup on `table_name`,
not by a name pattern.

---

## 3. Routing — new, `iris_vector_graph/_engine/embeddings.py`

```python
def resolve_route(self, graph: Optional[str] = None, model_key: Optional[str] = None,
                  *, create: bool = False, dimension: Optional[int] = None,
                  dtype: Optional[str] = None) -> Optional[EmbeddingRoute]
```

`dimension` and `dtype` were added during implementation and are meaningful only
with `create=True`: they declare the new table's `VECTOR` column. The width has
to come from the caller because a new route's width is the width of the vector
being offered, not the engine's configured `embedding_dimension` — one engine
writing 384 to graph A and 768 to graph B is the case US2 scenario 1 requires
(FR-016). Omitted, they fall back to the engine's configured width and dtype.

```python
@dataclass(frozen=True)
class EmbeddingRoute:
    graph_id: str
    model_key: Optional[str]      # None = the undeclared identity of spec 226
    table_name: str               # "kg_emb_<16 hex>" or a preserved legacy name
    dimension: int
    dtype: str
    index_state: str              # "present" | "absent" | "refused"
    index_error: Optional[str]
```

- Deterministic name: `kg_emb_` + `sha256(graph_id + "\0" + (model_key or ""))`
  hex, first 16 characters. Stable across processes and restarts; always a legal
  IRIS identifier (FR-012, research R4).
- `create=False` and no route → `None`. Never creates, never falls back to
  another route (FR-013).
- `create=True` is safe concurrently: table creation and registry insert happen
  under one lock on the route key; a loser re-reads the winner's row and returns
  it (FR-014).
- The name is **never** recomputed to find an existing route. The registry row
  is the authority, because IRIS may have derived a different class name from
  the table name (research R4).

---

## 4. Inventory — new, `iris_vector_graph/_engine/schema.py`

```python
def embedding_inventory(self) -> List[EmbeddingInventoryRow]
```

```python
@dataclass(frozen=True)
class EmbeddingInventoryRow:
    graph_id: str
    model_key: Optional[str]
    table_name: Optional[str]     # None when the graph has no route yet
    dimension: Optional[int]
    dtype: Optional[str]
    row_count: int
    index_name: Optional[str]
    index_state: str              # "present" | "absent" | "refused"
    index_error: Optional[str]
    recall_measured: Optional[float]
    recall_measured_at: Optional[str]
```

- One row per `(graph, model)` route (FR-020 / US4-1).
- A graph with no embeddings appears with `table_name=None` rather than being
  omitted (US4-3).
- `index_name` / `index_state` come from
  `GraphSchema.hnsw_indexes(cursor, table)` — the existing single owner of that
  dictionary read (`iris_vector_graph/stores/iris_sql_store.py:1310-1314`) — so
  the inventory and `SHOW INDEXES` cannot disagree, and nothing is synthesized
  (FR-020, SC-009).
- The returned list's length is the routed-table count FR-038 requires an
  operator to be able to see.

---

## 5. Quarantine — new, `iris_vector_graph/_engine/schema.py`

```python
def list_quarantine(self, *, reason: Optional[str] = None) -> List[QuarantinedVector]
def place_quarantined(self, q_rowid: int, *, graph: str, model_key: Optional[str]) -> bool
```

`place_quarantined` refuses — raising, leaving the row where it is — when:

- no route exists for `(graph, model_key)`;
- the row's `dimension` or `dtype` disagrees with the route's;
- `(graph, node_id)` is not a node.

There is no `drain_quarantine`, no `--force`, and no search path that reads the
quarantine table (FR-040).

---

## 6. Erase — `iris_src/src/Graph/KG/Eraser.cls`

```objectscript
ClassMethod EraseGraph(pGraph As %String) As %Status
```

The embedding step stops resolving vectors through `nodes` (fact 10) and
instead:

1. reads every registry row with `graph_id = pGraph`;
2. `DROP TABLE` each routed table — which takes its index with it (research R3);
3. deletes those registry rows;
4. deletes that graph's `rdf_labels` and `rdf_props` rows by `graph_id`.

No other graph's rows, tables, indexes or registry entries are touched, and
nothing is selected by node ID alone (FR-017). The whole-namespace erase drops
every route and empties the registry (US3-3). Quarantined rows are **not**
removed by a graph erase — they belong to no graph.

---

## 7. Removals (FR-022 … FR-025)

| Removed                                            | Replacement                                        |
| -------------------------------------------------- | -------------------------------------------------- |
| `kg_KNN_VEC(..., embeddingConfig)`                 | `graph` + `model_key`, which select the route      |
| the four-argument `kg_RRF_FUSE` call               | the three-argument call                            |
| `get_procedures_sql_list(embedding_dimension=...)` | nothing; `TO_VECTOR` stays unlengthened (ADR-0005) |

`get_procedures_sql_list`'s parameter currently raises `DeprecationWarning` and
changes nothing (`iris_vector_graph/schema.py:922-959`); at 4.0.0 passing it is
a `TypeError`.

---

## 8. Migration — new, `iris_vector_graph/migrations/`

```python
def migrate_to_graph_scoped_embeddings(
    conn, *,
    resolver: Optional[Callable[[AmbiguousVector], Optional[str]]] = None,
    dry_run: bool = False,
) -> MigrationReport
```

```python
@dataclass(frozen=True)
class MigrationReport:
    rows_placed: Dict[Tuple[str, str], int]    # (graph, table) -> count
    rows_quarantined: Dict[str, int]           # reason -> count
    quarantined_ids: List[str]
    tables_created: List[str]
    indexes_created: List[str]
    indexes_refused: Dict[str, str]            # table -> IRIS error text
    widths_reconciled: Dict[str, Tuple[int, int]]   # table -> (recorded, actual)
```

- `resolver` receives each ambiguous row and returns a graph ID or `None`.
  `None`, and no resolver at all, both mean quarantine — never the default graph
  (FR-028).
- A single-graph installation is not ambiguous: its one graph is the placement,
  and that is not a guess (spec Assumptions).
- Re-runnable after interruption, producing the same placement with no
  duplicated rows (FR-029). Idempotence comes from the `(graph_id, node_id)`
  unique constraint on the target route plus a per-source-table watermark, not
  from "check then insert".
- `dry_run=True` produces the same report and writes nothing.
- Reconciles every embedding table's recorded width against its column, not only
  tables this call altered (FR-031).
