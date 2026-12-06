"""
GraphStore Protocol — Canonical Contract Definition
Spec 156: iris-vector-graph

This file is the authoritative source for the GraphStore Protocol.
It is the implementation target for store_protocol.py.

Store implementations:
  IRISGraphStore  — iris_vector_graph/stores/iris_sql_store.py
  ArnoFjallStore  — arno spec 036 (TBD)
  ArnoGlobalsStore — arno spec 036 (TBD)
"""
from typing import Any, Optional, Protocol, runtime_checkable
from iris_vector_graph.result import IVGResult


@runtime_checkable
class GraphStore(Protocol):
    """
    Storage backend contract for IRISGraphEngine.

    Implementations decide their own storage layout — SQL tables, fjall KV,
    IRIS globals, or any other backing store. The engine dispatches all graph
    reads, writes, traversal, analytics, and temporal operations through this
    interface and has no knowledge of the underlying storage mechanics.

    Return conventions:
    - All methods return IVGResult.
    - Methods with no row output: IVGResult(columns=[], rows=[])
    - Failures: IVGResult(error="<message>")
    - Unsupported operations: IVGResult(error="not supported")
    """

    # ── Node & Edge Reads ─────────────────────────────────────────────────────

    def get_nodes(
        self,
        node_ids: list[str],
        properties: Optional[list[str]] = None,
    ) -> IVGResult:
        """
        Fetch nodes by ID, returning their labels and requested properties.

        columns: ["id", "labels"] + properties
        rows: one row per node (missing nodes omitted, no error)
        labels: JSON array string e.g. '["Gene","Protein"]'
        """
        ...

    def get_node_labels(
        self,
        node_ids: list[str],
    ) -> IVGResult:
        """
        Fetch label sets for a batch of node IDs.

        columns: ["id", "labels"]
        rows: one row per node; labels = JSON array string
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

        Called by engine to route MATCH patterns on non-SQL stores.
        IRISGraphStore implements as SQL against rdf_labels + rdf_props.
        Non-SQL stores use their native query API.

        label_filter: "Gene" — only nodes with this label
        property_filters: {"organism": "human"}  (equality only in Phase 1;
                           range/regex handled by SQL fallback in IRISGraphStore)
        return_properties: property keys to include
        limit: 0 = no limit

        columns: ["id", "labels"] + return_properties
        """
        ...

    # ── Mutations ─────────────────────────────────────────────────────────────

    def write_nodes(
        self,
        nodes: list[dict],
    ) -> IVGResult:
        """
        Upsert a batch of nodes with labels and properties.

        node dict: {
            "id": str,
            "labels": list[str],      (optional, default [])
            "properties": dict,        (optional, default {})
        }

        The store updates all secondary indexes atomically.

        columns: ["written"], rows: [[N]]
        """
        ...

    def write_edges(
        self,
        edges: list[dict],
    ) -> IVGResult:
        """
        Upsert a batch of edges, atomically updating traversal indexes.

        edge dict: {
            "source": str,
            "predicate": str,
            "target": str,
            "weight": float,           (optional, default 1.0)
            "qualifiers": dict,        (optional)
        }

        The store is responsible for updating whatever adjacency structure it
        uses for BFS/PPR/traversal queries atomically within this write.
        The engine never calls any index-rebuild method after write_edges().

        IRISGraphStore: rdf_edges SQL + ^KG("out"/"in") globals (spec 048)
        ArnoFjallStore: fjall edge store + fjall traversal index
        ArnoGlobalsStore: IRIS globals in arno's chosen layout

        columns: ["written"], rows: [[N]]
        """
        ...

    def delete_nodes(
        self,
        node_ids: list[str],
    ) -> IVGResult:
        """
        Delete nodes and all associated edges, labels, and properties.

        columns: ["deleted"], rows: [[N]]
        """
        ...

    def delete_edges(
        self,
        edges: list[tuple[str, str, str]],
    ) -> IVGResult:
        """
        Delete specific edges by (source, predicate, target) tuples.

        columns: ["deleted"], rows: [[N]]
        """
        ...

    # ── SQL Passthrough (SQL-capable stores only) ─────────────────────────────

    def execute_sql(
        self,
        sql: str,
        params: list,
        read_only: bool = True,
    ) -> IVGResult:
        """
        Execute a raw parameterized SQL statement.

        Only called by engine when capabilities()["native_sql"] = True.
        Non-SQL stores return IVGResult(error="not supported").

        Used for standard MATCH/CREATE/etc. on IRISGraphStore where the
        Cypher translator's SQL output is consumed directly.
        """
        ...

    def execute_transaction(
        self,
        stmts: list[str],
        params_list: list[list],
    ) -> IVGResult:
        """
        Execute a list of SQL statements as a single atomic transaction.

        Only called when capabilities()["native_sql"] = True.
        Used for Cypher mutations (CREATE, MERGE, SET, DELETE).
        """
        ...

    # ── Traversal ─────────────────────────────────────────────────────────────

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

        direction: "out" | "in" | "both"
        max_results: 0 = no limit

        columns: ["id", "hops", "pred"]
        rows: one per reachable node, ordered by hop count ascending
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

        find_all: if True, return all shortest paths of equal length

        columns: ["path", "length"]
        path: JSON string {"nodes": [...], "rels": [...], "length": N}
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

        columns: ["path", "totalCost"]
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

        columns: ["id", "score"]  sorted descending by score
        """
        ...

    def execute_pagerank(
        self,
        damping: float,
        max_iterations: int,
    ) -> IVGResult:
        """
        Global PageRank over the entire graph.

        columns: ["id", "score"]  sorted descending by score
        """
        ...

    def execute_wcc(self) -> IVGResult:
        """
        Weakly Connected Components.

        columns: ["id", "component_id"]
        """
        ...

    def execute_cdlp(
        self,
        max_iterations: int,
    ) -> IVGResult:
        """
        Community Detection via Label Propagation.

        columns: ["id", "community_id"]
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

        columns: ["nodes", "edges"]
        nodes/edges: JSON array strings
        """
        ...

    def execute_knn_vec(
        self,
        query_vector: list[float],
        k: int,
        label_filter: Optional[str],
    ) -> IVGResult:
        """
        k-nearest-neighbor vector search.

        columns: ["id", "score"]  sorted descending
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
        Write a single temporal edge, including adjacency index update.

        IRISGraphStore: ObjectScript TemporalIndex.Insert + ^KG("tout"/"tin")
        ArnoGlobalsStore: Rust callin + appropriate global subscripts

        columns: []  (empty on success)
        """
        ...

    def bulk_write_temporal_edges(
        self,
        edges: list[dict],
        upsert: bool = False,
    ) -> IVGResult:
        """
        Batch write temporal edges atomically.

        edge dict: {
            "source": str, "predicate": str, "target": str,
            "timestamp": int, "weight": float, "attrs": dict
        }

        columns: ["inserted"], rows: [[N]]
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
        Query temporal edges in a time window.

        direction: "out" | "in" | "both"

        columns: ["source", "predicate", "target", "timestamp", "weight"]
        ordered by timestamp ascending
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
        BFS restricted to temporal edges within a time window.
        Invoked when Cypher translator detects temporal_window clause on
        var-length path (spec 039).

        columns: ["id", "hops", "pred", "ts"]
        ordered by hop count then timestamp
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
        Read pre-aggregated temporal metric.

        metric: "count" | "sum" | "avg" | "min" | "max"
        IRISGraphStore: reads ^KG("tagg") global directly

        columns: ["value"], rows: [[float]]
        """
        ...

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def capabilities(self) -> dict:
        """
        Return capabilities dict describing what this store supports.

        All keys are bool. Engine caches result at init.
        See data-model.md for full key listing.
        """
        ...

    def close(self) -> None:
        """Release resources held by this store (if any)."""
        ...
