"""Engine-side exception hierarchy for iris-vector-graph.

Design principle (SDK ergonomics rubric, Principle 2): *raise* when an operation
is structurally impossible to satisfy; *return empty* only when a valid query
legitimately found nothing. Every exception below carries an actionable message
that points the caller at the recovery method.

All engine-side errors descend from ``IVGError`` (defined in ``sdk.py``), so the
whole package — client transport errors and engine prerequisite errors alike —
shares a single catchable root::

    from iris_vector_graph import IVGError
    try:
        idx.search(q)
    except IVGError as e:
        ...
"""
from __future__ import annotations

import re
from typing import Optional

from .schema_name import IVGSchemaError
from .sdk import IVGError


class PrerequisiteError(IVGError):
    """Raised when a required setup step was skipped. Carries a ``remedy``."""

    def __init__(self, message: str, remedy: Optional[str] = None):
        self.remedy = remedy
        if remedy:
            message = f"{message} {remedy}"
        super().__init__(message)


class IndexNotFoundError(PrerequisiteError):
    """A named index does not exist yet."""

    def __init__(self, name: str, known: Optional[list] = None):
        self.name = name
        known_str = ""
        if known is not None:
            known_str = f" Known indexes: {sorted(known)}." if known else " No indexes exist yet."
        super().__init__(
            f"Index {name!r} not found.{known_str}",
            remedy="Create it with engine.create_index(name, type=...).",
        )


class IndexNotBuiltError(PrerequisiteError):
    """An index exists but contains no entries (build never ran or found nothing)."""

    def __init__(self, name: str, rows: int = 0):
        self.name = name
        self.rows = rows
        super().__init__(
            f"Index {name!r} is empty ({rows} rows indexed).",
            remedy="Call engine.index(name).build() after embedding/loading data.",
        )


class EmbeddingsMissingError(PrerequisiteError):
    """A vector operation needs embeddings that have not been generated."""

    def __init__(self, scope: str = "nodes", detail: str = ""):
        self.scope = scope
        msg = f"No embeddings found for {scope}."
        if detail:
            msg = f"No embeddings found for {scope}: {detail}."
        remedy = (
            "Call engine.embed_nodes(...)." if scope == "nodes"
            else "Call engine.embed_edges(...)."
        )
        super().__init__(msg, remedy=remedy)


class IndexNotSyncedError(PrerequisiteError):
    """Bulk writes happened but the adjacency/acceleration index is stale."""

    def __init__(self, pending: Optional[int] = None):
        self.pending = pending
        detail = f" ({pending} pending changes)" if pending is not None else ""
        super().__init__(
            f"Graph index is out of sync with recent bulk writes{detail}.",
            remedy="Call engine.sync() before querying.",
        )


class NodeNotFoundError(IVGError):
    """A referenced node id does not exist in the graph."""

    def __init__(self, node_id: str):
        self.node_id = node_id
        super().__init__(f"Node {node_id!r} not found in the graph.")


class ParallelEdgesPresentError(IVGError):
    """A graph cannot leave multigraph mode while a triple still has two edges.

    ``count`` is the number of ``(s, p, o)`` triples carrying more than one edge;
    delete the extra edges (or erase the graph) and turn the mode off again.
    """

    code = "parallel_edges_present"

    def __init__(self, graph: Optional[str], count: int):
        self.graph = graph
        self.count = count
        super().__init__(
            f"parallel_edges_present: graph {graph or '(default)'!s} has {count} "
            "triple(s) with more than one edge; delete the extra edges before "
            "turning multigraph mode off."
        )


class GraphWriteError(IVGError, RuntimeError):
    """A data-changing write failed in IRIS; everything it had written is rolled back.

    Raised by ``create_edge``, ``store_node``, ``store_edge`` and the store's
    ``write_nodes`` / ``write_edges`` where they used to log the error and return
    ``False`` (or count the row as written). ``create_edge``'s endpoint node rows had
    already committed by then, so a failed edge left orphan nodes. A duplicate is not
    an error and still answers as before. Since 4.6.0 (R203) also by ``create_node``,
    ``delete_edge``, ``set_edge_weight``, ``reify_edge``, ``delete_reification``,
    ``create_edge_temporal``, ``bulk_create_edges_temporal`` and ``enqueue_for_embedding``,
    which answered a refusal (SQLCODE -99, ``<PROTECT>``) with ``False``, ``None`` or ``0``:
    the answers they give for "already there", "no such row" and "nothing to do".
    Where a failure could not take back what it wrote, the message says what remains
    in place of "nothing written".

    Like ``BulkLoadError`` it is raised after the rollback and carries the cause; it is
    an ``IVGError`` so one ``except IVGError`` catches it, and a ``RuntimeError`` as
    ``BulkLoadError`` is. ``sqlcode`` is the IRIS SQLCODE parsed from the driver's
    message (``None`` when it carries none); the driver's exception is ``__cause__``.

    ``execute_cypher`` raises it for a write IRIS or IVG refuses (4.6.0 R221: a bare
    ``Exception``, or the driver's own type); ``plain`` keeps a refusal IVG words itself,
    such as a ``DELETE`` of a node that still has relationships, as its own message.
    """

    _SQLCODE = re.compile(r"SQLCODE:?\s*<?\s*(-?\d+)")

    def __new__(cls, operation: str, cause: BaseException, *args, **kwargs):
        # A write refused for the IVG Schema (its classes predate 4.6.4: ``Txn_Begin`` is missing, so it cannot join
        # the caller's transaction) is the ``IVGSchemaError`` the docs name too, whatever method wrapped it (4.6.5)
        if cls is GraphWriteError and isinstance(cause, IVGSchemaError):
            cls = GraphWriteSchemaError
        return super().__new__(cls, operation, cause, *args, **kwargs)

    def __init__(self, operation: str, cause: BaseException, left: str = "", *, plain: bool = False):
        self.operation = operation
        self.message = str(cause)
        found = self._SQLCODE.search(self.message)
        self.sqlcode: Optional[int] = int(found.group(1)) if found else None
        code = f" (SQLCODE {self.sqlcode})" if self.sqlcode is not None else ""
        # `left` says what a failure could not take back; without it, nothing was written. `plain` keeps the cause's own
        # message (a Cypher refusal whose text callers read, R221)
        super().__init__(self.message if plain else f"{operation} failed{code}, {left or 'nothing written'}: {self.message}")


class GraphWriteSchemaError(GraphWriteError, IVGSchemaError):
    """A :class:`GraphWriteError` whose cause is an ``IVGSchemaError``: the write was refused because the namespace's
    IVG Schema cannot be used as asked. On a namespace whose classes predate 4.6.4 a write inside the caller's open
    transaction raises it (``Graph_KG.Txn_Begin is not in this namespace``), before writing anything. Code that catches
    ``IVGSchemaError``, as docs/USER_GUIDE.md says to, and code that catches ``GraphWriteError`` both catch it.
    ``recorded`` and ``requested`` are the cause's."""

    def __init__(self, operation: str, cause: BaseException, left: str = "", *, plain: bool = False):
        super().__init__(operation, cause, left, plain=plain)
        self.recorded = getattr(cause, "recorded", None)
        self.requested = getattr(cause, "requested", None)


class CallerTransactionOpenError(IVGError, RuntimeError):
    """A call that cannot run inside the caller's open transaction was refused before it did anything (4.7.0).

    ``initialize_schema()`` raises it when the connection holds uncommitted work of the caller's (``$TLEVEL`` above
    0): setup commits as it goes and compiles classes, which no rollback takes back, so it used to commit the
    caller's work. With the driver's autocommit off and nothing written yet (``$TLEVEL`` 0) there is nothing to lose,
    and setup runs. The caller's transaction is left open, as it was; commit or roll it back, then run the call
    again. ``operation`` is the call refused, ``level`` the ``$TLEVEL`` it found."""

    def __init__(self, operation: str, level: int, why: str):
        self.operation = operation
        self.level = level
        super().__init__(
            f"{operation} cannot run inside the caller's open transaction ($TLEVEL {level}): {why}. Nothing was "
            f"done, and the caller's transaction is still open; commit or roll it back, then call {operation} again"
        )


class EngineClosedError(IVGError, RuntimeError):
    """A call on an ``IRISGraphEngine`` after its ``close()`` (4.8.0).

    ``close()`` closes the engine's Native API connection and the connections the engine opened itself; a closed
    engine opens none again, so each later call raises this rather than reconnecting. ``close()`` itself may be
    called again. Build a new engine to go on."""

    def __init__(self, what: str = "IRISGraphEngine"):
        super().__init__(f"{what} is closed: close() was called on it, and it opens no connection again. "
                         "Build a new engine to go on")


class PowerIterationFailedConvergence(IVGError, RuntimeError):
    """A power iteration ran ``max_iter`` rounds without converging, as networkx's
    ``nx.PowerIterationFailedConvergence``.

    Raised by ``eigenvector_centrality`` and ``CALL ivg.eigenvector`` where networkx's
    ``eigenvector_centrality`` raises on the same graph: since 4.6.0 they iterate as it does
    (``x (A + I)``, L2-normalised, stopping once the scores' summed change is below ``N * tol``).
    Before, they iterated ``x A`` and answered whatever the last round held, which on a periodic
    strongly connected component (a directed cycle with tails) never settles and depended on
    ``max_iter`` mod the period. Raise ``max_iter`` (at most 1000) or ``tol``. ``max_iter`` is the
    number of rounds that ran (None when the message does not say).
    """

    _ROUNDS = re.compile(r"did not converge in (\d+) iterations")

    def __init__(self, message: str, max_iter: Optional[int] = None):
        if max_iter is None:
            found = self._ROUNDS.search(message)
            max_iter = int(found.group(1)) if found else None
        self.max_iter = max_iter
        super().__init__(message)

    @classmethod
    def eigenvector(cls, max_iter: int, tol: float) -> "PowerIterationFailedConvergence":
        """The error of an eigenvector centrality run; Graph.KG.NKGAccelCentrality.EigenvectorGlobal words it so."""
        return cls(
            f"eigenvector centrality did not converge in {max_iter} iterations (tol {tol}), where networkx's "
            f"eigenvector_centrality raises PowerIterationFailedConvergence too; raise max_iter (at most 1000) or tol",
            max_iter,
        )

    @classmethod
    def raise_if_in(cls, message: Optional[str]) -> None:
        """Raise this error for a message that carries one: ObjectScript's ``ERROR:PowerIterationFailedConvergence:
        ...`` answer, or an SQL error quoting it (``CALL ivg.eigenvector``)."""
        if message and "PowerIterationFailedConvergence:" in message:
            raise cls(message.split("PowerIterationFailedConvergence:", 1)[1].strip())


class FusionLegError(IVGError, RuntimeError):
    """One or both legs of ``kg_RRF_FUSE`` failed. Both legs are tried before it is raised. ``legs`` maps each
    failed leg (``"vector"`` or ``"text"``) to the name of the index it was reading, and ``errors`` maps it to
    the exception it raised; the first underlying error is the ``__cause__``.

    A fusion of a failed leg and a working one is a different ranking from the one asked for, and
    it looks like an answer, so the call raises instead of fusing what is left. ``legs`` maps each
    failed leg (``"vector"`` or ``"text"``) to the name of the index it was reading; the first
    underlying error is the ``__cause__``.
    """

    def __init__(self, legs: dict, errors: dict):
        self.legs = dict(legs)
        self.errors = dict(errors)
        parts = [f"{leg} leg (index {legs[leg]!r}): {errors[leg]}" for leg in legs]
        super().__init__("kg_RRF_FUSE: " + "; ".join(parts))


__all__ = [
    "IVGError",
    "GraphWriteError",
    "GraphWriteSchemaError",
    "PrerequisiteError",
    "IndexNotFoundError",
    "IndexNotBuiltError",
    "EmbeddingsMissingError",
    "IndexNotSyncedError",
    "FusionLegError",
    "NodeNotFoundError",
    "ParallelEdgesPresentError",
    "PowerIterationFailedConvergence",
]
