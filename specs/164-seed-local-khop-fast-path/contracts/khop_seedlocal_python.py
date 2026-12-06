"""Contract: Python API for `engine.khop_seedlocal()` and routed `engine.khop()`.

Spec: 164-seed-local-khop-fast-path
Component: Python (iris_vector_graph/engine.py)

This file is a contract description, not executable code. The implementation
will live in iris_vector_graph/engine.py.
"""

from typing import Optional


# ============================================================================
# Direct API (new) — bypasses routing heuristic
# ============================================================================

def khop_seedlocal(
    self,
    seed: str,
    hops: int = 1,
    predicate: str = "",
    max_results: int = 10000,
) -> dict:
    """Seed-local k-hop traversal via the ^NKG integer index, bypassing Rust.

    Args:
        seed: User-facing string node id. The method looks up ^NKG("$NI", seed);
            if missing, falls back to walking ^KG("out", 0, seed, *) and emits
            a RuntimeWarning ONCE per Python process (FR-164-008 / clarification Q3).
        hops: 0, 1, or 2. Outside that range raises ValueError. (Routing in
            engine.khop() is what enforces hops <= IVG_KHOP_SEEDLOCAL_MAX_HOPS;
            this direct API enforces the upper bound itself for safety.)
        predicate: Predicate filter; default `""` means "all predicates" with
            per-node dedup across predicates (FR-164-003 / Q4 / round-2 Q1).
            Empty-string default matches the ObjectScript signature and the
            engine.khop2_count_fast(node_id, predicate="") precedent at
            engine.py:3344.
        max_results: Cap on emitted rows; 0 means unlimited (FR-164-004 / Q5).

    Returns:
        Dict of shape:
            {
                "path": "seedlocal" | "kg_fallback",
                "rows": [
                    {"node_id": "alice", "hops": 1},
                    {"node_id": "bob",   "hops": 1},
                    ...
                ],
            }

        - "path" tells the caller which traversal was used (helpful for tests
          and observability).
        - "rows" is ordered hops-ascending, then ^NKG subscript order within
          each hop (FR-164-001 / Q1).
        - Empty rows for: missing seed, hops=0, predicate-not-in-$LI.

    Raises:
        ValueError: hops not in {0, 1, 2} or hops > IVG_KHOP_SEEDLOCAL_MAX_HOPS.
        ConnectionError: IRIS unavailable (propagated from
            self._call_classmethod).

    Warnings:
        RuntimeWarning: emitted exactly once per Python process the first time
            ^NKG is missing for any seed (per Q3 clarification, mirrors
            engine._nkg_dirty pattern at engine.py:3389).

    Performance:
        - 1-hop on ivg-arno-bench (50K nodes / 145K edges): ≤ 150µs median (NFR-164-001)
        - 2-hop on same fixture: ≤ 300µs median (NFR-164-002)
    """
    raise NotImplementedError("contract — see iris_vector_graph/engine.py")


# ============================================================================
# Routed API (modified) — engine.khop() updated dispatch
# ============================================================================

def khop(
    self,
    seed: str,
    hops: int = 2,
    max_nodes: int = 500,
    predicate: str = "",
) -> dict:
    """K-hop traversal with auto-routing.

    Routing decision (NEW — added by spec 164):
        max_hops_seedlocal = int(os.environ.get("IVG_KHOP_SEEDLOCAL_MAX_HOPS", "2"))
        if hops <= max_hops_seedlocal:
            return self.khop_seedlocal(seed, hops, predicate, max_nodes)
        # else: fall through to existing Rust path
        if self._detect_arno() and "khop" in self._arno_capabilities.get(...):
            return self._arno_call("Graph.KG.NKGAccel", "KHopNeighbors", ...)
        return self._khop_fallback(seed, hops, max_nodes)

    Returns:
        Dict — same shape as khop_seedlocal() return, plus possibly the
        existing Rust-path return shape for hops>=3 (already documented at
        engine.py:5992).
    """
    raise NotImplementedError("contract — see iris_vector_graph/engine.py")


# ============================================================================
# Test helper (new)
# ============================================================================

def reset_khop_warnings() -> None:
    """Re-arm the per-process warning flag for ^NKG-missing fallback.

    Called by tests that need to verify the warning fires (AS-164-4) without
    being dependent on a fresh Python process.

    Located in: iris_vector_graph/stores/_khop_state.py
    """
    raise NotImplementedError("contract — see iris_vector_graph/stores/_khop_state.py")
