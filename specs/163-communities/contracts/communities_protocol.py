"""
Community Detection Suite additions to GraphStore Protocol (Spec 163).

These methods extend the GraphStore Protocol from spec 156 with four
community-detection / cluster-analysis algorithms: Leiden, Triangle Count,
Strongly Connected Components (Tarjan), K-Core Decomposition.

This file is a contract reference — the actual additions live in
iris_vector_graph/store_protocol.py during implementation.

All four implementations use the spec 162 gref-bypass production path:
pure Python reading ^KG via iris.createIRIS().nextSubscript/get/set/kill,
sidestepping Bug S (%SYS.DBSRV class lookup cache). ObjectScript
classmethods are deferred per FR-023 until Bug S is upstream-fixed.
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from iris_vector_graph.result import IVGResult


@runtime_checkable
class CommunityCapableStore(Protocol):
    """
    Community-detection additions to the GraphStore protocol.

    A store may declare any subset of these methods as supported via its
    capabilities() dict. The engine routes to a method only when:
      capabilities()[<method_key>] is True

    For unsupported algorithms, the engine raises NotImplementedError with
    a clear message naming the store class and the algorithm requested.
    """

    # ── Community detection algorithms ───────────────────────────────────────

    def execute_leiden(
        self,
        max_levels: int,
        gamma: float,
        tol: float,
        top_k: int,
        mem_budget_mb: int,
        random_seed: Optional[int] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Leiden community detection (Traag, van Eck, Waltman 2019).

        Three-phase algorithm: local-move → refinement → aggregation, recursing
        until modularity gain < tol or max_levels reached.

        Args:
            max_levels: Outer loop iteration cap (default 10)
            gamma: Resolution parameter; higher = smaller/more communities (default 1.0,
                   matches networkx.community.louvain_communities resolution)
            tol: Convergence tolerance on per-level modularity delta (default 1e-4)
            top_k: Max rows to return; 0 = uncapped
            mem_budget_mb: Cap on community-graph hierarchy memory (default 256MB).
                           Exceeded budgets terminate early with metadata.approximate=True
            random_seed: Optional integer seed for tie-breaking. None = stochastic
                         (matches networkx/igraph/GDS default).
            progress_callback: Optional callable(current_level, max_levels)

        Returns:
            IVGResult with columns ["id", "community", "size"], sorted by descending
            community size. `community` is contiguous integer in [0, K-1] where 0 is
            the largest community. May include trailing
            ["_meta", {"_approximate": True, "_skipped_levels": N}] on memory-budget skip.

        Performance contract:
            <60s on 100K-node graph, ≤10 levels typical (NFR-004)

        Correctness gate (FR-007/FR-020):
            Modularity > 0.4 on Zachary's karate club; ARI > 0.85 vs
            networkx.community.louvain_communities in stochastic mode;
            exact-match assertion when random_seed is set.
        """
        ...

    def execute_triangle_count(
        self,
        top_k: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Triangle count + local clustering coefficient.

        For each node v: triangles(v) = |{(u, w) : u, w ∈ N(v), (u, w) ∈ E}|
        where N(v) is the SYMMETRIZED neighbor set N(v) = out_neighbors(v) ∪ in_neighbors(v)
        (per spec 163 Q1 clarification — matches GDS / networkx convention).

        Local clustering coefficient (LCC):
            lcc(v) = triangles(v) / C(|N(v)|, 2)   if |N(v)| >= 2 else 0.0

        Args:
            top_k: Max rows to return; 0 = uncapped
            progress_callback: Optional callable(current_node_idx, total_nodes)

        Returns:
            IVGResult with columns ["id", "triangles", "lcc"], sorted by descending
            triangle count. `triangles` is int, `lcc` is float in [0.0, 1.0].

        Performance contract:
            <30s on 100K-node graph (NFR-001)

        Correctness gate (FR-020):
            Pearson > 0.95 vs networkx.triangles(networkx.Graph(G)) on
            100-node Erdős-Rényi; exact match for K_5 and star fixtures.
        """
        ...

    def execute_scc(
        self,
        top_k: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Strongly Connected Components via Tarjan's algorithm (1972).

        SCC is INHERENTLY DIRECTED — does NOT symmetrize edges (this is the key
        difference from existing Algorithms.WCCJson which is undirected).

        Implementation uses iterative DFS with explicit stack frames to avoid
        Python's 1000-frame recursion limit on 100K+ node graphs.

        Args:
            top_k: Max rows to return; 0 = uncapped
            progress_callback: Optional callable(nodes_processed, total_nodes)

        Returns:
            IVGResult with columns ["id", "component", "size"], sorted by descending
            component size. `component` is contiguous integer in [0, K-1] where 0 is
            the largest component (matches Leiden FR-006 convention).

        Performance contract:
            <60s on 1M-node graph (NFR-002, O(V+E) Tarjan)

        Correctness gate (FR-020):
            Exact set-equality with list(networkx.strongly_connected_components(G))
            after sorting both by descending component size.
        """
        ...

    def execute_k_core(
        self,
        top_k: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        K-Core decomposition via Batagelj-Zaversnik (2003) bucket-sort.

        For each node v: coreness(v) = max k for which v belongs to the k-core
        (subgraph where every node has at least k neighbors WITHIN the subgraph).

        K-Core is fundamentally undirected (matches networkx convention) — adjacency
        is symmetrized on the fly before bucket-sort.

        Self-loops are silently skipped (networkx errors otherwise on simple graphs).
        Multi-edges between same node pair count as one (set-based adjacency).

        Args:
            top_k: Max rows to return; 0 = uncapped
            progress_callback: Optional callable(nodes_processed, total_nodes)

        Returns:
            IVGResult with columns ["id", "coreness"], sorted by descending coreness
            then by node_id ascending (stable tie-breaking).

        Performance contract:
            <60s on 1M-node graph (NFR-003, O(V+E) Batagelj-Zaversnik)

        Correctness gate (FR-020):
            Exact per-node match with networkx.core_number(G_simple) where
            G_simple has self-loops removed and multi-edges collapsed.
        """
        ...

    # ── Capability declaration ───────────────────────────────────────────────

    def capabilities(self) -> dict:
        """
        Capability dict gains four new keys for spec 163:
          {
              "leiden": bool,
              "triangle_count": bool,
              "scc": bool,
              "k_core": bool,
              ...  # plus all existing keys from spec 156 and spec 162
          }

        IRISGraphStore declares all four True.
        Other stores may declare any subset True.
        """
        ...
