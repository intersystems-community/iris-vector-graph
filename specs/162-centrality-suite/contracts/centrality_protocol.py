"""
Centrality additions to GraphStore Protocol (Spec 162)

These methods extend the GraphStore Protocol from spec 156 with four centrality
algorithms: Degree, Betweenness, Closeness, Eigenvector.

This file is a contract reference — the actual additions live in
iris_vector_graph/store_protocol.py during implementation.
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from iris_vector_graph.result import IVGResult


@runtime_checkable
class CentralityCapableStore(Protocol):
    """
    Centrality additions to the GraphStore protocol.

    A store may declare any subset of these methods as supported via its
    capabilities() dict. The engine routes to a method only when:
      capabilities()[<method_key>] is True

    For unsupported algorithms, the engine raises NotImplementedError with a
    clear message naming the store class and the algorithm requested.
    """

    # ── Centrality algorithms ─────────────────────────────────────────────────

    def execute_degree_centrality(
        self,
        direction: str,
        predicate: str,
        top_k: int,
    ) -> IVGResult:
        """
        Degree centrality, normalized to (n-1).

        Args:
            direction: "out" (default) | "in" | "both"
            predicate: filter by predicate name; empty string = all predicates
            top_k: max rows to return; 0 = uncapped

        Returns:
            IVGResult with columns ["id", "score", "degree"], sorted desc by score.
            Empty list if graph has no nodes.

        Errors:
            Returns IVGResult(error="...") on validation failure or backend error.
            Never raises.
        """
        ...

    def execute_betweenness(
        self,
        sample_size: int,
        direction: str,
        max_hops: int,
        top_k: int,
        mem_budget_mb: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Betweenness centrality via Brandes' algorithm (2001).

        Args:
            sample_size: 0 = exact (every source); N>0 = randomly sample N sources
                         (Brandes-Pich approximation, score multiplied by n/N)
            direction: "out" (default) | "in" | "both"
            max_hops: BFS depth cap; 0 = unlimited
            top_k: max rows to return; 0 = uncapped
            mem_budget_mb: per-source predecessor accumulator cap; sources exceeding
                           are skipped with a warning logged to ^IVG.warnings
            progress_callback: optional callable(current, total) called between
                               sources when provided. When None, a single
                               BetweennessJson ObjectScript call runs the entire
                               algorithm in one shot.

        Returns:
            IVGResult with columns ["id", "score"], sorted desc by score.
            metadata.approximate = True if any sources were skipped due to budget.
            metadata.skipped_sources = N (count of skipped sources).

        Performance contract:
            sample_size=1000 on 1M-node graph: <60s
            sample_size=0 (exact) on 100K-node graph: <30 minutes
        """
        ...

    def execute_closeness(
        self,
        formula: str,
        direction: str,
        max_hops: int,
        top_k: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Closeness centrality.

        Args:
            formula: "harmonic" (default, sum 1/d(u,v)) | "classical" ((n-1)/sum d(u,v))
            direction: "out" (default) | "in" | "both"
            max_hops: BFS depth cap; 0 = unlimited
            top_k: max rows to return; 0 = uncapped
            progress_callback: optional callable(current, total) called between sources

        Returns:
            IVGResult with columns ["id", "score"], sorted desc by score.

        Notes:
            Harmonic handles disconnected components correctly (skips unreachable).
            Classical returns 0 for any node that can't reach the entire graph.
        """
        ...

    def execute_eigenvector(
        self,
        max_iter: int,
        tol: float,
        top_k: int,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> IVGResult:
        """
        Eigenvector centrality (principal eigenvector of adjacency matrix A).

        Power iteration: x' = A·x; normalize x' /= ||x'||₂; repeat until converged.

        NOT equivalent to PageRank with damping=1 (PageRank uses M = D⁻¹A, not A).

        Args:
            max_iter: maximum power iterations (default 30)
            tol: convergence tolerance on max delta (default 1e-6)
            top_k: max rows to return; 0 = uncapped
            progress_callback: optional callable(current_iter, max_iter)

        Returns:
            IVGResult with columns ["id", "score"], sorted desc by score.
            score values are L2-normalized (sum of squares = 1).

        Notes:
            Dangling nodes (deg=0) get score=0 (no teleport).
            Matches networkx.eigenvector_centrality_numpy behavior.
        """
        ...

    # ── Capability declaration ────────────────────────────────────────────────

    def capabilities(self) -> dict:
        """
        Capability dict gains four new keys for spec 162:
          {
              "degree_centrality": bool,
              "betweenness": bool,
              "closeness": bool,
              "eigenvector": bool,
              ...  # plus all existing keys from spec 156
          }

        IRISGraphStore declares all four True.
        Other stores may declare any subset True.
        """
        ...
