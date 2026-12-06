# Spec 156: GraphStore Protocol — Pluggable Storage Backend for IVG

**Feature Branch**: `156-graphstore-protocol`
**Created**: 2026-05-15
**Status**: Draft
**Cross-reference**: `arno` spec `036-arno-graphstore-backend` (companion — covers ArnoGraphStore implementation)

---

## Clarifications

### Session 2026-05-15

- Q: Who owns label/property storage and retrieval? → A: Each store owns its own storage layout completely. The protocol includes `get_nodes(ids, properties)`, `query_nodes()`, `write_nodes()`, `write_edges()` — each store implements these however it stores data. Engine never reaches around the store.
- Q: Who owns adjacency index consistency when edges are written? → A: The store owns it completely. `store.write_edges()` updates whatever adjacency structure the store uses atomically. Engine never touches any adjacency index directly.
- Q: How does `MATCH (n:Gene) RETURN n.node_id` execute when `capabilities()["native_sql"] = False`? → A: Engine routes all operations through protocol methods — `query_nodes(label_filter="Gene")`, etc. SQL translator still runs for AST metadata but its SQL output is unused for non-SQL stores.
- Q: Does `IRISGraphStore.execute_bfs()` keep arno acceleration internally? → A: Yes. `IRISGraphStore` retains existing `_detect_arno()` / `_arno_call()` as an internal optimization — engine sees no difference. Arno acceleration continues working immediately after the refactor before `ArnoGlobalsStore` exists.
- Q: What is `self.conn` when `ArnoFjallStore` is the active store? → A: `self.conn` stays required — IRIS connection used for non-store operations (schema init, embed_nodes, import_rdf, snapshots). The store and the connection are independent: `IRISGraphEngine(iris_conn, store=ArnoFjallStore(fjall_path))`. Non-store operations use `iris_conn`; all graph operations use the store.

---

## Motivation

`IRISGraphEngine` is a monolith: 135 public methods, 6,965 lines, with Cypher parsing, SQL translation, ObjectScript bridging, and raw SQL execution all interleaved. The only abstraction boundary today is the thin `IVGIndex` protocol over vector/BM25/IVF indices, and the `_detect_arno()` / `_arno_call()` preview of pluggable traversal.

The immediate driver: we want to run IVG on top of `arno`'s globals-native graph engine (`^NKG` + Rust callout) as a first-class storage backend — **not** just as an acceleration shim bolted onto the SQL path. The arno callout already exposes `kg_bfs_global`, `kg_ppr_global`, `kg_wcc_global`, `kg_cdlp_global`, `kg_subgraph_global`, `kg_pagerank_global`, `kg_random_walk`, and `kg_neighbor_agg` as proven `$ZF(-5)` functions. A `GraphStore` protocol makes `ArnoGraphStore` a proper first-class citizen rather than another `if self._detect_arno()` branch.

**Secondary benefits:**
- Testability: `IRISGraphStore` is mockable at the `GraphStore` boundary; no more mocked cursors cascading through 500-line methods.
- Future storage targets: in-memory stores, federated IRIS+arno hybrid, read replicas, etc. can all implement `GraphStore` without touching the engine.
- Clean separation of "what the graph query means" (parser + translator, unchanged) from "how it executes" (storage backend, swappable).

---

## Architecture

### Current path

```
execute_cypher(cypher)
  → parse_query()                     # Python parser
  → translate_to_sql(parsed)          # Python translator → SQL string
  → cursor.execute(sql, params)       # Direct IRIS SQL
  OR
  → _arno_call("NKGAccel", "BFSJson") # if _detect_arno()
```

### Target path after this spec

```
execute_cypher(cypher)
  → parse_query()                     # unchanged
  → route by query type to store:
        ↓
        ┌─────────────────────────────────────────────────┐
        │             GraphStore Protocol                  │
        │  store.execute_bfs()      → nodes + props       │
        │  store.get_nodes()        → nodes + props       │
        │  store.execute_ppr()      → nodes + scores      │
        │  store.execute_sql()      → rows (IRIS-only)    │
        │  ...                                            │
        └─────────────────────────────────────────────────┘
        ↓
   IRISGraphStore          ArnoFjallStore      ArnoGlobalsStore
   (SQL + ObjectScript)    (fjall-backed)      (^NKG + Rust)
   owns: SQL tables +      owns: fjall KV      owns: ^NKG + ^NKGPROP
   ^KG/^NKG globals        for all storage     or other global layout
```

**Core principle**: **Store implementations own the decision of how to store everything.** The protocol defines *what* — traversal, analytics, mutations, node/prop reads — not *how*. `IRISGraphStore` uses SQL + globals. `ArnoFjallStore` uses fjall for all storage. `ArnoGlobalsStore` uses IRIS globals with whatever subscript layout arno chooses. None of these layout choices leak into the engine or the protocol definition.

**This means `execute_sql()` is scoped to SQL-capable stores**: stores where `capabilities()["native_sql"] = True` (currently `IRISGraphStore` only). For all other stores, the engine routes Cypher through the AST-driven protocol methods:

- `MATCH (n:Gene) RETURN n.id` → `store.query_nodes(label_filter="Gene")`  
- `MATCH (n) WHERE n.score > 0.5 RETURN n.id` → `store.query_nodes(property_filters={"score__gt": 0.5})`  
- `CREATE (n:Gene {id: 'tp53'})` → `store.write_nodes([{...}])`  
- `MATCH (a)-[r]->(b) RETURN b.id` → `store.execute_bfs(source_id=..., max_hops=1)`  

The SQL translator still runs on every query — its AST annotations (`var_length_paths`, `procedure_call`, `return_properties`, `label_filter`, etc.) inform the routing logic. The SQL string it produces is consumed by `IRISGraphStore.execute_sql()` and ignored by all others.

**Node properties are also a store concern**: The protocol includes `get_nodes(ids, properties)` — each store fetches properties however it stores them. `IRISGraphStore` queries `rdf_props`. `ArnoFjallStore` reads from fjall. `ArnoGlobalsStore` reads from whatever global it chose. The engine calls `store.get_nodes()` uniformly with no knowledge of the underlying layout. No `_enrich_nodes()` engine method, no `self.conn.cursor()` bypass.

**Consequence for mixed queries**: `MATCH (a)-[*1..3]->(b) WHERE b.organism = 'human'` routes as: (1) `store.execute_bfs()` returns `[{id, hops, pred}]`, (2) `store.get_nodes([ids], ["organism"])` returns props, (3) engine applies the predicate. All three steps go through the protocol — the engine never reaches around the store.

### What does NOT change

- `parse_query()` — pure Python parser, storage-agnostic
- `translate_to_sql()` — unchanged; `IRISGraphStore` consumes its SQL output; other stores use the parsed AST metadata and ignore the SQL string
- `IVGResult` — unchanged return type
- `IVGIndex` / `IndexHandle` — unchanged index protocol
- `bolt_server.py`, `cypher_api.py`, `gql/` — all call `engine.execute_cypher()`, unchanged
- Public API of `IRISGraphEngine` — **zero breaking changes for existing users**

---

## The `GraphStore` Protocol

```python
# iris_vector_graph/store_protocol.py

from typing import Any, Optional, Protocol, runtime_checkable
from iris_vector_graph.result import IVGResult


@runtime_checkable
class GraphStore(Protocol):
    """
    Storage backend contract for IVG.

    Implementations handle the execution layer — reads, writes, traversals, and
    property access — while the engine handles parsing, translation routing, and
    result formatting.

    Each implementation decides its own storage layout. IRISGraphStore uses SQL
    tables + ObjectScript globals. ArnoFjallStore uses fjall for all storage.
    ArnoGlobalsStore uses IRIS globals with arno's chosen subscript layout.
    None of these layout choices leak into the engine.

    All methods return IVGResult for consistency with execute_cypher().
    Methods that don't produce rows return IVGResult(columns=[], rows=[]).
    Methods that fail return IVGResult(error=<message>).
    Methods not supported by a store return IVGResult(error="not supported").
    """

    # ── Node & Edge Reads ──────────────────────────────────────────────────────

    def get_nodes(
        self,
        node_ids: list[str],
        properties: Optional[list[str]] = None,
    ) -> IVGResult:
        """
        Fetch nodes by ID with their labels and requested properties.

        IRISGraphStore: queries rdf_labels + rdf_props SQL tables.
        ArnoFjallStore: reads from fjall KV.
        ArnoGlobalsStore: reads from whatever global layout arno uses.

        Returns IVGResult with columns ["id", "labels"] + property columns.
        Empty list for missing nodes (no error).
        """
        ...

    def get_node_labels(self, node_ids: list[str]) -> IVGResult:
        """
        Fetch label sets for a list of node IDs.

        Returns IVGResult with columns ["id", "labels"] where labels is a
        JSON array string.
        """
        ...

    def query_nodes(
        self,
        label_filter: Optional[str] = None,
        property_filters: Optional[dict] = None,
        return_properties: Optional[list[str]] = None,
        limit: int = 0,
    ) -> IVGResult:
        """
        Find nodes matching label and/or property predicates.

        Used by the engine to execute standard MATCH patterns on non-SQL stores
        (where capabilities()["native_sql"] = False). For IRISGraphStore this
        translates to SQL against rdf_labels + rdf_props. For ArnoFjallStore
        this queries fjall indexes. For ArnoGlobalsStore this scans globals.

        label_filter: e.g. "Gene" — only nodes with this label
        property_filters: e.g. {"organism": "human", "score__gt": 0.5}
        return_properties: list of property keys to include in results
        limit: 0 = no limit

        Returns IVGResult with columns ["id", "labels"] + return_properties columns.

        This is the protocol-level equivalent of:
          MATCH (n:Gene) WHERE n.organism = 'human' RETURN n.id, n.organism
        """
        ...

    # ── Mutations ──────────────────────────────────────────────────────────────

    def write_nodes(
        self,
        nodes: list[dict],
    ) -> IVGResult:
        """
        Upsert a batch of nodes with their labels and properties.

        Each node dict: {"id": str, "labels": list[str], "properties": dict}

        IRISGraphStore: INSERT into nodes + rdf_labels + rdf_props tables,
                        sync ^KG("out"/"in") globals.
        ArnoFjallStore: write to fjall.
        ArnoGlobalsStore: write to IRIS globals in arno's chosen layout.

        Returns IVGResult with columns=["written"], rows=[[N]].
        """
        ...

    def write_edges(
        self,
        edges: list[dict],
    ) -> IVGResult:
        """
        Upsert a batch of edges, including atomic update of the store's
        traversal index.

        Each edge dict: {"source": str, "predicate": str, "target": str,
                         "weight": float, "qualifiers": dict}

        The store is responsible for updating whatever adjacency structure it
        uses for BFS/PPR/traversal queries — fjall indexes, ^NKG, ^KG("out"),
        etc. — atomically as part of this write. The engine never touches any
        adjacency index directly after delegating to write_edges().

        IRISGraphStore: INSERT into rdf_edges SQL table + sync ^KG("out"/"in")
                        globals (per spec 048 unified edge store).
        ArnoFjallStore: write to fjall edge store + update fjall traversal index.
        ArnoGlobalsStore: write to IRIS globals in arno's chosen layout.

        Returns IVGResult with columns=["written"], rows=[[N]].
        """
        ...

    def delete_nodes(self, node_ids: list[str]) -> IVGResult:
        """Delete nodes and all their edges, labels, and properties."""
        ...

    def delete_edges(
        self,
        edges: list[tuple[str, str, str]],
    ) -> IVGResult:
        """Delete specific edges by (source, predicate, target) tuples."""
        ...

    # ── SQL Passthrough (IRIS-only) ────────────────────────────────────────────

    def execute_sql(
        self,
        sql: str,
        params: list,
        read_only: bool = True,
    ) -> IVGResult:
        """
        Execute a raw parameterized SQL statement.

        Only meaningful for stores backed by a SQL engine (capabilities["native_sql"] = True).
        Non-SQL stores return IVGResult(error="not supported").

        Used by the engine for standard MATCH/CREATE/etc. on IRISGraphStore.
        Not called for stores where capabilities["native_sql"] is False.
        """
        ...

    def execute_transaction(
        self,
        stmts: list[str],
        params_list: list[list],
    ) -> IVGResult:
        """Execute a list of SQL statements as a single atomic transaction."""
        ...

    # ── Graph Traversal ────────────────────────────────────────────────────────

    def execute_bfs(
        self,
        source_id: str,
        predicates: list[str],
        max_hops: int,
        direction: str,
        max_results: int,
    ) -> IVGResult:
        """
        Breadth-first search from source_id.

        Returns IVGResult with columns ["id", "hops", "pred"] and one row
        per reachable node, ordered by hop count ascending.
        """
        ...

    def execute_shortest_path(
        self,
        source_id: str,
        target_id: str,
        predicates: list[str],
        max_hops: int,
        direction: str,
        find_all: bool,
    ) -> IVGResult:
        """
        Find shortest path(s) between two nodes.

        Returns IVGResult with columns ["path", "length"] where path is a
        JSON string {"nodes": [...], "rels": [...], "length": N}.
        """
        ...

    def execute_weighted_shortest_path(
        self,
        source_id: str,
        target_id: str,
        weight_property: str,
        max_hops: int,
    ) -> IVGResult:
        """
        Dijkstra shortest path weighted by edge property.

        Returns IVGResult with columns ["path", "totalCost"].
        """
        ...

    # ── Analytics ─────────────────────────────────────────────────────────────

    def execute_ppr(
        self,
        seed_ids: list[str],
        damping: float,
        max_iterations: int,
    ) -> IVGResult:
        """
        Personalized PageRank from seed nodes.

        Returns IVGResult with columns ["id", "score"], sorted descending.
        """
        ...

    def execute_pagerank(
        self,
        damping: float,
        max_iterations: int,
    ) -> IVGResult:
        """
        Global PageRank over the entire graph.

        Returns IVGResult with columns ["id", "score"], sorted descending.
        """
        ...

    def execute_wcc(self) -> IVGResult:
        """
        Weakly Connected Components.

        Returns IVGResult with columns ["id", "component_id"].
        """
        ...

    def execute_cdlp(self, max_iterations: int) -> IVGResult:
        """
        Community Detection via Label Propagation.

        Returns IVGResult with columns ["id", "community_id"].
        """
        ...

    def execute_subgraph(
        self,
        seed_ids: list[str],
        k_hops: int,
        edge_types: list[str],
        max_nodes: int,
    ) -> IVGResult:
        """
        Extract a k-hop subgraph around seed nodes.

        Returns IVGResult with columns ["nodes", "edges"] where each is a
        JSON string list.
        """
        ...

    # ── Vector Search ─────────────────────────────────────────────────────────

    def execute_knn_vec(
        self,
        query_vector: list[float],
        k: int,
        label_filter: Optional[str],
    ) -> IVGResult:
        """
        k-nearest-neighbor vector search.

        Returns IVGResult with columns ["id", "score"], sorted descending.
        """
        ...

    # ── Temporal Edges ────────────────────────────────────────────────────────

    def write_temporal_edge(
        self,
        source_id: str,
        predicate: str,
        target_id: str,
        timestamp: int,
        weight: float = 1.0,
        attrs: Optional[dict] = None,
        upsert: bool = False,
    ) -> IVGResult:
        """
        Write a single temporal edge to ^KG("tout"/"tin") + durable storage.

        IRISGraphStore: ObjectScript TemporalIndex.Insert via $ZF callout.
        ArnoGraphStore: kg_bfs_global path over ^NKG plus TemporalIndex.Insert.

        Returns IVGResult with columns=[], rows=[] on success.
        """
        ...

    def bulk_write_temporal_edges(
        self,
        edges: list[dict],
        upsert: bool = False,
    ) -> IVGResult:
        """
        Write a batch of temporal edges atomically.

        Each edge dict: {"source": str, "predicate": str, "target": str,
                         "timestamp": int, "weight": float, "attrs": dict}

        Returns IVGResult with columns=["inserted"], rows=[[N]] where N is
        count of edges written.
        """
        ...

    def execute_temporal_window_query(
        self,
        source_id: str,
        predicate: str,
        ts_start: int,
        ts_end: int,
        direction: str = "out",
    ) -> IVGResult:
        """
        Query temporal edges within a time window from ^KG("tout"/"tin").

        IRISGraphStore: ObjectScript TemporalIndex.QueryWindow.
        ArnoGraphStore: direct ^NKG subscript scan via Rust callin.

        Returns IVGResult with columns ["source", "predicate", "target",
        "timestamp", "weight"] ordered by timestamp ascending.
        """
        ...

    def execute_temporal_cypher(
        self,
        source_id: str,
        predicates: list[str],
        ts_start: int,
        ts_end: int,
        direction: str,
        max_hops: int,
    ) -> IVGResult:
        """
        Variable-length BFS restricted to temporal edges within a time window.

        Called when the Cypher translator detects a temporal_window clause on
        a var-length path (spec 039: MATCH (a)-[:R*1..3 {ts_start: $t0, ts_end: $t1}]->(b)).

        Returns IVGResult with columns ["id", "hops", "pred", "ts"] ordered
        by hop count then timestamp.
        """
        ...

    def get_temporal_aggregate(
        self,
        source_id: str,
        predicate: str,
        metric: str,
        ts_start: int,
        ts_end: int,
    ) -> IVGResult:
        """
        Read pre-aggregated temporal metric from ^KG("tagg").

        metric: "count" | "sum" | "avg" | "min" | "max"

        IRISGraphStore: direct ^KG("tagg") global read.
        ArnoGraphStore: same — ^KG("tagg") is maintained by both backends.

        Returns IVGResult with columns=["value"], rows=[[float]].
        """
        ...

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def capabilities(self) -> dict:
        """
        Return a dict describing what this backend supports.

        Standard keys (all bool):
          bfs, shortest_path, weighted_shortest_path,
          ppr, pagerank, wcc, cdlp, subgraph, knn_vec,
          temporal_edges, native_sql

        Used by execute_cypher() router to decide whether to delegate
        or fall back to a secondary store.
        """
        ...

    def close(self) -> None:
        """Release any resources held by this store."""
        ...
```

### Method count: 25

`get_nodes`, `get_node_labels`, `query_nodes`, `write_nodes`, `write_edges`, `delete_nodes`, `delete_edges` (node/edge CRUD+query), `execute_sql` (SQL-capable stores only), `execute_transaction`, `execute_bfs`, `execute_shortest_path`, `execute_weighted_shortest_path`, `execute_ppr`, `execute_pagerank`, `execute_wcc`, `execute_cdlp`, `execute_subgraph`, `execute_knn_vec`, `write_temporal_edge`, `bulk_write_temporal_edges`, `execute_temporal_window_query`, `execute_temporal_cypher`, `get_temporal_aggregate`, `capabilities`, `close`.

---

## `IRISGraphStore` — Extracted from engine.py

`IRISGraphStore` is the current behavior of `IRISGraphEngine`, extracted verbatim into a separate class. Zero behavior change.

```python
# iris_vector_graph/stores/iris_sql_store.py

class IRISGraphStore:
    """
    GraphStore implementation backed by IRIS SQL + ObjectScript callouts.
    This is the current behavior of IRISGraphEngine, extracted.
    """

    def __init__(self, conn, capabilities: IRISCapabilities = None):
        self.conn = conn
        self._capabilities = capabilities or IRISCapabilities()

    def execute_sql(self, sql, params, read_only=True) -> IVGResult:
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, params)
            cols = [d[0] for d in cursor.description] if cursor.description else []
            rows = cursor.fetchall()
            return IVGResult(columns=cols, rows=[list(r) for r in rows], sql=sql, params=params)
        except Exception as e:
            return IVGResult(columns=[], rows=[], error=str(e)[:200], sql=sql, params=params)

    def execute_transaction(self, stmts, params_list) -> IVGResult:
        cursor = self.conn.cursor()
        cursor.execute("START TRANSACTION")
        try:
            rows = []
            for i, stmt in enumerate(stmts):
                p = params_list[i] if i < len(params_list) else []
                cursor.execute(stmt, p)
                if cursor.description:
                    rows = cursor.fetchall()
            self.conn.commit()
            cols = [d[0] for d in cursor.description] if cursor.description else []
            return IVGResult(columns=cols, rows=[list(r) for r in rows])
        except Exception:
            self.conn.rollback()
            raise

    def execute_bfs(self, source_id, predicates, max_hops, direction, max_results) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.Traversal", "BFSFastJsonSorted", ...)
        # Inline existing _execute_var_length_cypher() logic for the BFS case
        ...

    def execute_shortest_path(self, source_id, target_id, predicates, max_hops, direction, find_all) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.Traversal", "ShortestPathJson", ...)
        ...

    def execute_weighted_shortest_path(self, source_id, target_id, weight_property, max_hops) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.Traversal", "DijkstraJson", ...)
        ...

    def execute_ppr(self, seed_ids, damping, max_iterations) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.PageRank", "PPRJson", ...)
        ...

    def execute_pagerank(self, damping, max_iterations) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.PageRank", "RunJson", ...)
        ...

    def execute_wcc(self) -> IVGResult:
        # Current: _arno_call("Graph.KG.NKGAccel", "WCCJson") or arno kg_wcc_global
        ...

    def execute_cdlp(self, max_iterations) -> IVGResult:
        ...

    def execute_subgraph(self, seed_ids, k_hops, edge_types, max_nodes) -> IVGResult:
        ...

    def execute_knn_vec(self, query_vector, k, label_filter) -> IVGResult:
        # Current: _call_classmethod("Graph.KG.TemporalIndex", "kg_KNN_VEC", ...)
        ...

    def write_temporal_edge(self, source_id, predicate, target_id, timestamp, weight=1.0, attrs=None, upsert=False) -> IVGResult:
        # Current: create_edge_temporal() → ObjectScript TemporalIndex.Insert
        ...

    def bulk_write_temporal_edges(self, edges, upsert=False) -> IVGResult:
        # Current: bulk_create_edges_temporal() → ObjectScript TemporalIndex.BulkInsert
        ...

    def execute_temporal_window_query(self, source_id, predicate, ts_start, ts_end, direction="out") -> IVGResult:
        # Current: get_edges_in_window() → ObjectScript TemporalIndex.QueryWindow
        ...

    def execute_temporal_cypher(self, source_id, predicates, ts_start, ts_end, direction, max_hops) -> IVGResult:
        # Current: _execute_var_length_cypher() temporal branch (spec 039 translator output)
        ...

    def get_temporal_aggregate(self, source_id, predicate, metric, ts_start, ts_end) -> IVGResult:
        # Current: get_temporal_aggregate() → direct ^KG("tagg") global read
        ...

    def capabilities(self) -> dict:
        return {
            "bfs": True,
            "shortest_path": True,
            "weighted_shortest_path": True,
            "ppr": True,
            "pagerank": True,
            "wcc": True,
            "cdlp": True,
            "subgraph": True,
            "knn_vec": True,
            "temporal_edges": True,
            "temporal_window_query": True,
            "temporal_cypher": True,
            "temporal_aggregate": True,
            "native_sql": True,
        }

    def close(self) -> None:
        pass  # connection lifecycle managed externally
```

---

## `IRISGraphEngine` — Becomes a Router

The engine's `__init__` gains a `store` parameter. All existing behavior is preserved when `store=None` (default: constructs `IRISGraphStore` automatically).

```python
class IRISGraphEngine:
    def __init__(
        self,
        conn,
        store: Optional[GraphStore] = None,
        vector_dtype: str = "DOUBLE",
        embedding_dimension: Optional[int] = None,
        ...
    ):
        self.conn = conn           # Required. Used for non-store operations (schema init,
                                   # embed_nodes, import_rdf, snapshots). Independent of
                                   # the store — IRISGraphEngine(iris_conn, store=ArnoFjallStore(...))
                                   # is valid: iris_conn for services, fjall store for graphs.
        self._store = store or IRISGraphStore(conn)   # All graph reads, writes, traversal, analytics, temporal
        ...

    def execute_cypher(self, cypher_query, parameters=None, read_only=False):
        # Validate input
        validated = CypherInput(cypher_query=cypher_query)
        cypher_query = validated.cypher_query

        # Fast paths (unchanged — regex pattern matching for khop, approx_count_distinct, etc.)
        fast_result = self._try_khop_fast_path(cypher_query, parameters or {})
        if fast_result is not None:
            return fast_result

        # Parse
        parsed = parse_query(cypher_query)

        # System procedures (db.labels, db.schema.visualization, etc.)
        if parsed.procedure_call is not None:
            sys_result = self._try_system_procedure(parsed.procedure_call)
            if sys_result is not None:
                return sys_result

        # Multi-part WITH chains
        if parsed.subsequent_queries:
            return self._execute_multi_part(parsed, parameters or {})

        # Variable-length paths → store.execute_bfs / execute_shortest_path
        if parsed.var_length_paths:
            return self._route_var_length(parsed, parameters or {})

        # Standard SQL path
        sql_query = translate_to_sql(parsed, parameters or {}, engine=self)

        if sql_query.is_transactional:
            return self._store.execute_transaction(sql_query.sql, sql_query.parameters)

        sql_str = sql_query.sql
        p = sql_query.parameters[0] if sql_query.parameters else []
        return self._store.execute_sql(sql_str, p, read_only=read_only)

    def _route_var_length(self, parsed, parameters) -> IVGResult:
        """Route variable-length path queries to the store's traversal methods."""
        vl = parsed.var_length_paths[0]

        if vl.get("weighted"):
            src, tgt = self._resolve_path_endpoints(parsed, parameters, vl)
            return self._store.execute_weighted_shortest_path(
                src, tgt,
                weight_property=vl.get("weight_property", "weight"),
                max_hops=vl.get("max_hops", 5),
            )

        if vl.get("shortest") or vl.get("all_shortest"):
            src, tgt = self._resolve_path_endpoints(parsed, parameters, vl)
            return self._store.execute_shortest_path(
                src, tgt,
                predicates=vl.get("types", []),
                max_hops=vl.get("max_hops", 5),
                direction=vl.get("direction", "both"),
                find_all=bool(vl.get("all_shortest")),
            )

        # Regular BFS
        src = self._resolve_source(parsed, parameters, vl)
        result = self._store.execute_bfs(
            source_id=src,
            predicates=vl.get("types", []),
            max_hops=vl.get("max_hops", 5),
            direction=vl.get("direction", "both"),
            max_results=vl.get("max_results", 0),
        )
        # If the query projects node properties, fetch them from the store
        # (store decides how: SQL, fjall, globals — engine doesn't care)
        if parsed.return_properties:
            node_ids = [row[0] for row in result.rows if row]
            props_result = self._store.get_nodes(node_ids, parsed.return_properties)
            return self._merge_traversal_with_props(result, props_result, parsed.return_properties)
        return result
```

---

## User Scenarios & Testing

### US1 — Existing behavior unchanged (P0)

All 1,827 currently-passing tests pass without modification after this refactor. `IRISGraphEngine(conn)` with no `store` argument constructs `IRISGraphStore(conn)` internally. Zero observable behavior change.

**Test**: Run full test suite; compare pass/fail counts before and after.

### US2 — Store can be injected at init (P1)

```python
arno_store = ArnoGraphStore(conn)
engine = IRISGraphEngine(conn, store=arno_store)
result = engine.execute_cypher("MATCH (a)-[:BINDS*1..3]->(b) WHERE a.node_id = $id RETURN b.node_id", {"id": "mesh:D003924"})
assert result.error is None
assert len(result.rows) > 0
```

**Test**: Implement a `MockGraphStore` that records method calls and returns fixed IVGResult fixtures. Verify `execute_bfs` is called (not `execute_sql`) for variable-length path queries.

### US3 — IRISGraphStore passes all traversal tests (P1)

With `store=IRISGraphStore(conn)` explicitly constructed (rather than the default), all e2e traversal tests (`test_cypher_vl_path_bfs.py`, `test_cypher_sprints_e2e.py`, `test_cypher_gaps_e2e.py`) pass.

### US4 — `capabilities()` drives routing fallback (P2)

A store with `capabilities()["ppr"] = False` causes `engine.kg_PERSONALIZED_PAGERANK()` to fall back to the Python PPR implementation rather than delegating to the store.

**Test**: `MockLimitedStore` returns `{"ppr": False}`. Verify Python fallback is invoked, not `store.execute_ppr()`.

### US5 — MockGraphStore enables pure unit tests for engine routing logic (P2)

```python
def test_bfs_routes_to_store():
    store = MockGraphStore()
    engine = IRISGraphEngine(MagicMock(), store=store)
    engine.execute_cypher("MATCH (a)-[*1..3]->(b) WHERE a.node_id = 'n1' RETURN b.node_id")
    assert store.called_methods == ["execute_bfs"]
    assert store.last_call["source_id"] == "n1"
    assert store.last_call["max_hops"] == 3
```

### US6 — ArnoGraphStore integration test (P2, requires arno spec 036 complete)

```python
engine = IRISGraphEngine(conn, store=ArnoGraphStore(conn))
result = engine.execute_cypher("MATCH (a)-[:BINDS*1..3]->(b) WHERE a.node_id = $id RETURN b.node_id", {"id": "mesh:D003924"})
assert result.error is None
```

### US7 — Temporal edge write routes to store (P1)

```python
def test_temporal_write_routes_to_store():
    store = MockGraphStore()
    engine = IRISGraphEngine(MagicMock(), store=store)
    engine.create_edge_temporal("n1", "CITED", "n2", timestamp=1700000000, weight=0.9)
    assert store.called_methods == ["write_temporal_edge"]
    assert store.last_call["timestamp"] == 1700000000
    assert store.last_call["weight"] == 0.9
```

### US8 — Temporal window query routes to store (P1)

```python
def test_temporal_window_routes_to_store():
    store = MockGraphStore()
    engine = IRISGraphEngine(MagicMock(), store=store)
    engine.get_edges_in_window("n1", "CITED", start=1000000000, end=1700000000)
    assert store.called_methods == ["execute_temporal_window_query"]
    assert store.last_call["ts_start"] == 1000000000
```

### US9 — Temporal Cypher routes to store (P1)

```python
engine = IRISGraphEngine(conn, store=IRISGraphStore(conn))
result = engine.execute_cypher(
    "MATCH (a)-[:CITED*1..2 {ts_start: $t0, ts_end: $t1}]->(b) WHERE a.node_id = $src RETURN b.node_id",
    {"src": "n1", "t0": 1000000000, "t1": 1700000000}
)
assert result.error is None
```

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-001 | `GraphStore` protocol defined in `iris_vector_graph/store_protocol.py` with 25 methods | P0 |
| FR-002 | `IRISGraphStore` in `iris_vector_graph/stores/iris_sql_store.py` implements all 25 methods, behavior identical to current engine | P0 |
| FR-003 | `IRISGraphEngine.__init__` gains `store: Optional[GraphStore] = None` parameter | P0 |
| FR-004 | Default (no `store` argument): engine constructs `IRISGraphStore(conn)` automatically — no behavior change | P0 |
| FR-005 | `execute_cypher` routes variable-length paths to `store.execute_bfs` / `execute_shortest_path` / `execute_weighted_shortest_path` | P1 |
| FR-006 | `execute_cypher` routes `ivg.vector.search` procedure to `store.execute_knn_vec` | P1 |
| FR-007 | `execute_cypher` routes standard MATCH/CREATE/etc. to `store.execute_sql` / `execute_transaction` | P1 |
| FR-008 | `kg_PERSONALIZED_PAGERANK`, `kg_WCC`, `kg_CDLP`, `kg_PAGERANK` check `store.capabilities()` and fall back to Python implementations if the store does not support them | P2 |
| FR-009 | `store_protocol.py` is importable and `isinstance(IRISGraphStore(...), GraphStore)` returns `True` | P1 |
| FR-010 | No public method signatures on `IRISGraphEngine` change | P0 |
| FR-011 | `ArnoGraphStore` can be passed as `store=` without any engine modification | P1 |
| FR-012 | `engine.create_edge_temporal()` delegates to `store.write_temporal_edge()` | P1 |
| FR-013 | `engine.bulk_create_edges_temporal()` delegates to `store.bulk_write_temporal_edges()` | P1 |
| FR-014 | `engine.get_edges_in_window()` delegates to `store.execute_temporal_window_query()` | P1 |
| FR-015 | Temporal Cypher (spec 039 `ts_start`/`ts_end` on var-length path) routes to `store.execute_temporal_cypher()` | P1 |
| FR-016 | `engine.get_temporal_aggregate()` delegates to `store.get_temporal_aggregate()` | P1 |
| FR-017 | `store.capabilities()` includes `temporal_edges`, `temporal_window_query`, `temporal_cypher`, `temporal_aggregate` keys; engine checks these before routing temporal operations | P1 |
| FR-018 | `GraphStore` protocol includes `get_nodes()`, `get_node_labels()`, `query_nodes()`, `write_nodes()`, `write_edges()`, `delete_nodes()`, `delete_edges()` | P0 |
| FR-019 | Each store implements all CRUD and query methods using its own storage layout — no layout assumptions in the protocol or engine | P0 |
| FR-020 | `execute_sql()` is only called by the engine when `capabilities()["native_sql"] = True`; non-SQL stores may implement it as `IVGResult(error="not supported")` | P1 |
| FR-021 | Engine calls `store.get_nodes()` for property enrichment after traversal — never bypasses the store to call SQL directly | P0 |
| FR-022 | `engine.create_node()`, `engine.bulk_create_nodes()`, `engine.create_edge()`, `engine.bulk_create_edges()` delegate to `store.write_nodes()` / `store.write_edges()` | P1 |
| FR-023 | `store.write_edges()` atomically updates the store's traversal index — engine never calls any index-rebuild method after delegating writes | P0 |
| FR-024 | For non-SQL stores, `MATCH (n:Label) WHERE n.prop = val RETURN n.id` routes to `store.query_nodes(label_filter=..., property_filters=...)` — not `execute_sql()` | P1 |
| FR-025 | SQL translator runs on every query; its SQL output is consumed by `IRISGraphStore.execute_sql()` and ignored by non-SQL stores; its AST annotations drive routing for all stores | P1 |
| FR-026 | `IRISGraphStore.execute_bfs()` retains existing `_detect_arno()` / `_arno_call()` acceleration as an internal optimization; the engine sees no difference; arno acceleration is live immediately after the refactor | P0 |
| FR-027 | `self.conn` is required on `IRISGraphEngine` regardless of store type; used exclusively for non-store operations (schema init, embed_nodes, import_rdf, save_snapshot); store and connection are independent | P0 |
| FR-028 | `IRISGraphEngine(iris_conn, store=ArnoFjallStore(fjall_path))` is a valid construction: `iris_conn` for service operations, fjall store for all graph operations | P1 |

---

## Non-Functional Requirements

| ID | Requirement |
|----|-------------|
| NFR-001 | Engine routing overhead < 0.1ms per `execute_cypher` call (method dispatch + capabilities dict lookup) |
| NFR-002 | `IRISGraphStore` introduces no new cursor allocations vs. current engine path |
| NFR-003 | `store_protocol.py` has no imports from `engine.py` (no circular dependency) |
| NFR-004 | `GraphStore` is a `Protocol` (not ABC) — duck typing, no forced inheritance |

---

## File Changes

| File | Change |
|------|--------|
| `iris_vector_graph/store_protocol.py` | **NEW** — `GraphStore` Protocol definition |
| `iris_vector_graph/stores/__init__.py` | **NEW** — package init |
| `iris_vector_graph/stores/iris_sql_store.py` | **NEW** — `IRISGraphStore` extracted from engine |
| `iris_vector_graph/engine.py` | **MODIFY** — add `store` param to `__init__`, replace inline SQL/BFS/PPR dispatch with `self._store.*` calls |
| `iris_vector_graph/__init__.py` | **MODIFY** — export `GraphStore`, `IRISGraphStore` |
| `tests/unit/test_store_protocol.py` | **NEW** — MockGraphStore, routing unit tests (US2, US5, US7, US8) |
| `tests/unit/test_iris_sql_store.py` | **NEW** — `IRISGraphStore` unit tests with mocked cursor |
| `tests/e2e/test_store_injection_e2e.py` | **NEW** — US3 e2e tests with live IRIS |
| `tests/e2e/test_temporal_store_e2e.py` | **NEW** — US9 temporal Cypher routing with live IRIS |

---

## Migration Guide (for downstream users)

**No changes required for existing code.** `IRISGraphEngine(conn)` continues to work identically.

For users who want to inject a custom backend:

```python
# Before (0 change needed — still works)
engine = IRISGraphEngine(conn)

# New: inject ArnoGraphStore
from iris_vector_graph.stores import ArnoGraphStore
engine = IRISGraphEngine(conn, store=ArnoGraphStore(conn))

# New: inject MockGraphStore for testing
from tests.helpers import MockGraphStore
engine = IRISGraphEngine(conn, store=MockGraphStore())
```

---

## Open Questions

1. **SQL metadata lookups**: ~~Labels (`rdf_labels`), properties (`rdf_props`), and schema operations always need SQL even in an `ArnoGraphStore`. Should `ArnoGraphStore` hold a reference to an `IRISGraphStore` for SQL passthrough, or should the engine route label/prop queries to a separate `schema_store`?~~  
   → **Resolved**: The engine retains direct ownership of all label/prop/schema SQL via `self.conn`. `ArnoGraphStore` is purely a traversal/analytics/temporal backend and holds no SQL connection. Two-step execution (store BFS → engine SQL filter) handles mixed queries. `ArnoGraphStore` needs no `_sql_store` reference.

2. **Mutation routing**: `CREATE (n:Gene {id: 'tp53'})` generates SQL INSERT. `ArnoGraphStore` either executes SQL (via `_sql_store`) and then writes to `^NKG`, or handles mutations entirely via `NativeDmlProvider`. Which is source of truth?  
   → For Phase 1, `ArnoGraphStore` executes SQL mutations via `_sql_store` and writes adjacency to `^NKG` synchronously. Full globals-native mutations are Phase 2 (spec 036).

3. **`store.capabilities()` call frequency**: Should capabilities be cached at engine init or re-probed on each query?  
   → Cache at init, refresh on explicit `engine.reset_capabilities()` call.

---

## Relationship to Other Specs

| Spec | Relationship |
|------|-------------|
| 039 (Temporal Cypher) | Temporal `ts_start`/`ts_end` translator output routes to `store.execute_temporal_cypher()` — the temporal Cypher feature's store boundary is defined here |
| 048 (Unified Edge Store) | This spec extracts the routing; 048's `EdgeScan` proc stays inside `IRISGraphStore` |
| 079 (Rust BFS) | `_arno_call()` collapses into `ArnoGraphStore.execute_bfs()` — spec 079 approach is superseded by 156 for the BFS path specifically |
| 149 (Index Protocol) | Orthogonal — `IVGIndex` covers per-index operations (HNSW, BM25, IVF); `GraphStore` covers traversal and analytics |
| arno 036 | Companion — implements `ArnoGraphStore` on the arno side |
