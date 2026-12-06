# Quickstart: Using GraphStore Protocol (Spec 156)

**Audience**: IVG contributors implementing a new storage backend or injecting a custom store for testing.

---

## Default Usage (No Changes Required)

```python
from iris_vector_graph import IRISGraphEngine
import iris

conn = iris.connect("localhost", 1972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn)

# All existing usage unchanged
result = engine.execute_cypher("MATCH (n:Gene) RETURN n.node_id LIMIT 5")
```

`IRISGraphStore` is constructed automatically. Zero behavior change.

---

## Injecting a Custom Store

```python
from iris_vector_graph import IRISGraphEngine
from iris_vector_graph.stores import IRISGraphStore

# Explicit injection (same behavior as default)
store = IRISGraphStore(conn)
engine = IRISGraphEngine(conn, store=store)

# Future: ArnoFjallStore (arno spec 036)
# from arno_ivg import ArnoFjallStore
# engine = IRISGraphEngine(conn, store=ArnoFjallStore("/path/to/fjall.db"))
```

---

## Writing a MockGraphStore for Tests

```python
from iris_vector_graph.result import IVGResult
from iris_vector_graph.store_protocol import GraphStore
from typing import Optional


class MockGraphStore:
    """Test double that records all calls and returns configurable fixtures."""

    def __init__(self):
        self.called_methods: list[str] = []
        self.last_call: dict = {}
        self._fixtures: dict = {}

    def _record(self, method: str, **kwargs) -> IVGResult:
        self.called_methods.append(method)
        self.last_call = kwargs
        return self._fixtures.get(method, IVGResult(columns=[], rows=[]))

    def get_nodes(self, node_ids, properties=None):
        return self._record("get_nodes", node_ids=node_ids, properties=properties)

    def get_node_labels(self, node_ids):
        return self._record("get_node_labels", node_ids=node_ids)

    def query_nodes(self, label_filter=None, property_filters=None,
                    return_properties=None, limit=0):
        return self._record("query_nodes", label_filter=label_filter,
                            property_filters=property_filters,
                            return_properties=return_properties, limit=limit)

    def write_nodes(self, nodes):
        return self._record("write_nodes", nodes=nodes)

    def write_edges(self, edges):
        return self._record("write_edges", edges=edges)

    def delete_nodes(self, node_ids):
        return self._record("delete_nodes", node_ids=node_ids)

    def delete_edges(self, edges):
        return self._record("delete_edges", edges=edges)

    def execute_sql(self, sql, params, read_only=True):
        return self._record("execute_sql", sql=sql, params=params)

    def execute_transaction(self, stmts, params_list):
        return self._record("execute_transaction", stmts=stmts, params_list=params_list)

    def execute_bfs(self, source_id, predicates, max_hops, direction, max_results):
        return self._record("execute_bfs", source_id=source_id,
                            predicates=predicates, max_hops=max_hops,
                            direction=direction, max_results=max_results)

    def execute_shortest_path(self, source_id, target_id, predicates,
                               max_hops, direction, find_all):
        return self._record("execute_shortest_path", source_id=source_id,
                            target_id=target_id, predicates=predicates,
                            max_hops=max_hops, direction=direction, find_all=find_all)

    def execute_weighted_shortest_path(self, source_id, target_id,
                                        weight_property, max_hops):
        return self._record("execute_weighted_shortest_path",
                            source_id=source_id, target_id=target_id,
                            weight_property=weight_property, max_hops=max_hops)

    def execute_ppr(self, seed_ids, damping, max_iterations):
        return self._record("execute_ppr", seed_ids=seed_ids,
                            damping=damping, max_iterations=max_iterations)

    def execute_pagerank(self, damping, max_iterations):
        return self._record("execute_pagerank", damping=damping,
                            max_iterations=max_iterations)

    def execute_wcc(self):
        return self._record("execute_wcc")

    def execute_cdlp(self, max_iterations):
        return self._record("execute_cdlp", max_iterations=max_iterations)

    def execute_subgraph(self, seed_ids, k_hops, edge_types, max_nodes):
        return self._record("execute_subgraph", seed_ids=seed_ids,
                            k_hops=k_hops, edge_types=edge_types, max_nodes=max_nodes)

    def execute_knn_vec(self, query_vector, k, label_filter):
        return self._record("execute_knn_vec", query_vector=query_vector,
                            k=k, label_filter=label_filter)

    def write_temporal_edge(self, source_id, predicate, target_id, timestamp,
                             weight=1.0, attrs=None, upsert=False):
        return self._record("write_temporal_edge", source_id=source_id,
                            predicate=predicate, target_id=target_id,
                            timestamp=timestamp, weight=weight, attrs=attrs, upsert=upsert)

    def bulk_write_temporal_edges(self, edges, upsert=False):
        return self._record("bulk_write_temporal_edges", edges=edges, upsert=upsert)

    def execute_temporal_window_query(self, source_id, predicate,
                                       ts_start, ts_end, direction="out"):
        return self._record("execute_temporal_window_query", source_id=source_id,
                            predicate=predicate, ts_start=ts_start, ts_end=ts_end,
                            direction=direction)

    def execute_temporal_cypher(self, source_id, predicates, ts_start,
                                 ts_end, direction, max_hops):
        return self._record("execute_temporal_cypher", source_id=source_id,
                            predicates=predicates, ts_start=ts_start, ts_end=ts_end,
                            direction=direction, max_hops=max_hops)

    def get_temporal_aggregate(self, source_id, predicate, metric, ts_start, ts_end):
        return self._record("get_temporal_aggregate", source_id=source_id,
                            predicate=predicate, metric=metric,
                            ts_start=ts_start, ts_end=ts_end)

    def capabilities(self):
        return {
            "native_sql": False,
            "bfs": True, "shortest_path": True, "weighted_shortest_path": True,
            "ppr": True, "pagerank": True, "wcc": True, "cdlp": True,
            "subgraph": True, "knn_vec": True,
            "temporal_edges": True, "temporal_window_query": True,
            "temporal_cypher": True, "temporal_aggregate": True,
        }

    def close(self):
        pass


# Verify it satisfies the protocol
assert isinstance(MockGraphStore(), GraphStore)
```

---

## Routing Unit Test Pattern

```python
from unittest.mock import MagicMock
from iris_vector_graph import IRISGraphEngine

def test_bfs_routes_to_store():
    store = MockGraphStore()
    engine = IRISGraphEngine(MagicMock(), store=store)

    engine.execute_cypher(
        "MATCH (a)-[*1..3]->(b) WHERE a.node_id = 'n1' RETURN b.node_id"
    )

    assert store.called_methods == ["execute_bfs"]
    assert store.last_call["source_id"] == "n1"
    assert store.last_call["max_hops"] == 3

def test_temporal_write_routes_to_store():
    store = MockGraphStore()
    engine = IRISGraphEngine(MagicMock(), store=store)

    engine.create_edge_temporal("n1", "CITED", "n2", timestamp=1700000000, weight=0.9)

    assert store.called_methods == ["write_temporal_edge"]
    assert store.last_call["timestamp"] == 1700000000

def test_sql_store_used_for_standard_match():
    store = MockGraphStore()
    store._fixtures["query_nodes"] = IVGResult(
        columns=["id", "labels"], rows=[["mesh:D003924", '["Gene"]']]
    )
    engine = IRISGraphEngine(MagicMock(), store=store)

    result = engine.execute_cypher("MATCH (n:Gene) RETURN n.node_id")

    assert "query_nodes" in store.called_methods
    assert store.last_call.get("label_filter") == "Gene"
```

---

## Implementing a New Store Backend

Minimum viable implementation for a new store (e.g., `ArnoFjallStore`):

```python
from iris_vector_graph.result import IVGResult

class ArnoFjallStore:
    """GraphStore backed by fjall — example skeleton."""

    def __init__(self, db_path: str):
        import fjall
        self._db = fjall.open(db_path)

    def get_nodes(self, node_ids, properties=None):
        # Read from fjall KV
        ...

    def write_edges(self, edges):
        # Write to fjall + update fjall BFS index atomically
        ...

    def execute_bfs(self, source_id, predicates, max_hops, direction, max_results):
        # BFS over fjall adjacency index
        ...

    # ... implement all 25 methods ...

    def capabilities(self):
        return {
            "native_sql": False,
            "bfs": True,
            "ppr": True,
            # ... set False for unimplemented analytics
            "temporal_edges": False,
            "temporal_window_query": False,
            "temporal_cypher": False,
            "temporal_aggregate": False,
        }

    def close(self):
        self._db.close()
```

Then use it:

```python
engine = IRISGraphEngine(iris_conn, store=ArnoFjallStore("/data/graph.fjall"))
# All Cypher routing flows through ArnoFjallStore
# Schema init / embed_nodes / import_rdf still use iris_conn
```
