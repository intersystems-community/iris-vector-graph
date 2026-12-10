import json
import logging
import math
import warnings
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from iris_vector_graph._engine.ledger import ledger_check as _ledger_check
from iris_vector_graph._validate import (
    EdgeInput,
    NodeIdInput,
    graph_index_key,
    validate_graph_name,
)
from iris_vector_graph.constants import BULK_CHUNK_SIZE as _BULK_CHUNK_SIZE
from iris_vector_graph.constants import DEFAULT_GRAPH
from iris_vector_graph.constants import TEMPORAL_MARKED_ROW as _TEMPORAL_MARKED_ROW
from iris_vector_graph._write_txn import is_duplicate as _is_duplicate
from iris_vector_graph._batch_check import check_rowcount, missing_rows, raise_if_missing
from iris_vector_graph._widths import KEY_WIDTH, LABEL_WIDTH, NODE_ID_WIDTH, PREDICATE_WIDTH, check_width
from iris_vector_graph.typed_kinds import node_value_sql
from iris_vector_graph._write_txn import WriteTxn, caller_transaction_level, write_txn
from iris_vector_graph.errors import GraphWriteError, IVGError
from iris_vector_graph.prop_values import decode_typed_text, prop_value, read_node_value
from iris_vector_graph.routing import graph_scope_predicate
from iris_vector_graph.schema import GraphSchema, guard_from
from iris_vector_graph.typed_kinds import REL_FLOAT_WORDS, rel_marked_text, rel_marker, rel_write
from iris_vector_graph.schema_name import rewrite_schema_text
from iris_vector_graph.typed_writes import node_mark, val_params, val_sql

logger = logging.getLogger(__name__)



def _cypher_json_number(v):
    """`v` as a relationship's qualifiers JSON holds it: a NaN or an infinity spelled as a Cypher write stores it
    (`SET r.w = 0.0 / 0` writes `"NAN"`; `"INF"`, `"-INF"`), any other value as it is. `json.dumps` wrote the bare
    tokens `NaN` / `Infinity`, which are not JSON, and every property read of the relationship then failed (4.6.0)."""
    if isinstance(v, float) and not math.isfinite(v):
        return "NAN" if math.isnan(v) else ("INF" if v > 0 else "-INF")
    return v


def kg_adjacency_left(method: str, exc: BaseException, left: str) -> str:
    """The ``left`` of the GraphWriteError an edge writer raises when its own ``^KG`` call (``Graph.KG.EdgeScan.<method>``,
    made where the adjacency functional index does not keep ``^KG``) fails: the part that failed, then ``left``, what
    the call leaves. A class that is not there is a setup that did not finish, and the message says what to run.

    4.6.3: these failures logged ``<call> ^KG write failed (BuildKG can recover)`` at WARNING and the call answered
    True, so on a half set-up namespace ``create_edge`` reported an edge the adjacency reads never saw."""
    part = "delete" if method.startswith(("Delete", "BulkDelete")) else "write"
    text = f"its ^KG adjacency {part} (Graph.KG.EdgeScan.{method}) failed; {left}"
    if "<CLASS DOES NOT EXIST>" in str(exc):
        text += " (IVG's classes are not compiled here: if setup did not finish, run initialize_schema() again)"
    return text


def _ingest_left(engine, written: int) -> str:
    """What a failed ``bulk_ingest_edges`` on the SQL path leaves: its rows are rolled back; without the adjacency
    index the ^KG entries it wrote by hand for the edges before it are not."""
    if not written or engine._adjacency_indexed:
        return "nothing written"
    return (f"rows rolled back, but the ^KG adjacency of the {written} edges before it may stay (written over the "
            "Native API, which a connection of its own does not roll back; sync() rebuilds it)")


# a bulk load of at least this many rows gathers the tables' statistics when it ends (TUNE TABLE)
TUNE_AFTER_ROWS = 10_000


def _rebuild_after_load(cursor, schema: str, caller: str) -> List[str]:
    """Rebuild the indexes a bulk load dropped; the ones that did not come back, named in a WARNING (4.6.0 R257).

    GraphSchema.rebuild_indexes reported them only in a status dict, which no caller read: R243's lost indexes were
    hidden that way. A read that wants a missing index scans the table."""
    missing = GraphSchema.indexes_not_rebuilt(GraphSchema.rebuild_indexes(cursor, schema=schema))
    if missing:
        logger.warning(
            "%s: these indexes the load dropped were not rebuilt: %s; reads that use them scan the table. "
            "Rebuild them with GraphSchema.rebuild_indexes(cursor, schema=%r)",
            caller, ", ".join(missing), schema,
        )
    return missing


#: ``graph`` omitted: the one graph holding the node, or ValueError when more do (distinct from None, the default graph).
_EVERY_GRAPH: Any = object()

# Ids per graph-discovery statement; IRIS fails to prepare IN lists near 2000 params.
_DELETE_LOOKUP_CHUNK = 500

#: An explicit write adopts the row a temporal edge asserted (ADR-0009, spec 254): the marker goes, so a purge of the
#: triple's timestamps leaves the edge.
_ADOPT_TEMPORAL_ROW_SQL = (
    "UPDATE Graph_KG.rdf_edges SET qualifiers = NULL WHERE s = ? AND p = ? AND o_id = ? "
    f"AND COALESCE(graph_id, '') = COALESCE(?, '') AND {_TEMPORAL_MARKED_ROW}"
)


def _deleted_count(result: Any) -> int:
    try:
        return int(result.rows[0][0] or 0)
    except (AttributeError, IndexError, TypeError, ValueError):
        return 0


class DeleteResult(NamedTuple):
    deleted: int
    failed: int

    def __int__(self) -> int:
        return self.deleted

    def __bool__(self) -> bool:
        return self.deleted > 0


_IRIS_MAX_STMT = 16_384


def _batch_size_for(ids: list) -> int:
    if not ids:
        return 200
    avg_len = sum(len(i) for i in ids[:20]) / min(20, len(ids))
    return max(10, int(_IRIS_MAX_STMT // (avg_len + 3)))


def _swallow_duplicate(conn, exc: Exception, exists_sql: str, params: list) -> None:
    """Return if `exc` is a duplicate-key error, otherwise re-raise it.

    The usual case is text we can match: `SQLCODE -119`, "duplicate", "unique".
    The awkward case is a connection whose cached INSERT for a class predates
    another connection's `%BuildIndices` on that same class — which is what a
    `%NOINDEX` bulk load does. It can no longer decode that class's own -119, and
    the violation arrives as `<LIST ERROR> Incorrect list format ... type detected
    : 0`, permanently, with nothing in the text to match on. Rather than treat
    every `<LIST ERROR>` as a duplicate, ask the database whether the row is in
    fact there; if it is not, the error was something else and is re-raised.
    """
    txt = str(exc)
    low = txt.lower()
    if "-119" in txt or "duplicate" in low or "unique" in low:
        return
    if "<list error>" not in low:
        raise exc
    cur = conn.cursor()
    try:
        cur.execute(exists_sql, params)
        found = cur.fetchone() is not None
    except Exception:
        raise exc
    finally:
        cur.close()
    if not found:
        raise exc


#: ``bulk_ingest_edges``'s dict keys, by role: the first one present names it (R213).
_INGEST_KEYS = {
    "source": ("source_id", "s", "source"),
    "target": ("target_id", "o", "target"),
    "predicate": ("predicate", "p"),
}
_INGEST_SHAPES = (
    "a (source, target) or (source, target, predicate) tuple, or a dict with source_id/s/source, "
    "target_id/o/target and optionally predicate/p"
)
#: ``bulk_create_edges``'s and ``bulk_create_nodes``'s dict keys (R213).
_CREATE_EDGE_KEYS = ("source_id", "predicate", "target_id")
_CREATE_EDGE_OPTIONAL = ("graph", "weight", "qualifiers")
#: What ``create_edge`` and ``bulk_create_edges`` do with an edge that is already there (4.9.0): ``skip`` leaves it as
#: it is (the default, as before), ``merge`` writes the given properties over its own and keeps the rest (Cypher's
#: ``SET r += {...}``), ``replace`` makes the given properties its only ones (``SET r = {...}``).
ON_EXISTS = ("skip", "merge", "replace")


def _check_on_exists(writer: str, on_exists: Any) -> None:
    """ValueError for an ``on_exists`` that is not one of ON_EXISTS, before anything is written."""
    if on_exists not in ON_EXISTS:
        raise ValueError(
            f"{writer}: on_exists={on_exists!r}; give one of {', '.join(repr(v) for v in ON_EXISTS)}"
        )


def _edge_properties(writer: str, weight: Any, qualifiers: Any) -> Dict[str, Any]:
    """The properties an edge write stores: ``qualifiers`` with ``weight`` (given) over its ``weight`` key, the weight
    as a number (spec 266: a JSON number, as Cypher's CREATE stores one). ValueError for qualifiers that are not a dict
    or a weight that is not a number."""
    if qualifiers is not None and not isinstance(qualifiers, dict):
        raise ValueError(f"{writer}: qualifiers is a {type(qualifiers).__name__}, not a dict of properties")
    quals = dict(qualifiers or {})
    if weight is not None:
        try:
            quals["weight"] = _weight_value(weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{writer}: weight {weight!r} is not a number") from exc
    return quals


def refuse_non_finite(writer: str, weight: Any, qualifiers: Any) -> None:
    """ValueError for a NaN or an infinity a caller gives an edge writer, as ``weight`` or a top-level qualifier, with
    4.8.0's messages (R9). 4.9.0 had stored "NAN", and min/max, toString, ``+ 1``, a variable-length path and a list
    comprehension then answered the text 'NAN'. A ``weight`` given replaces the qualifiers' ``weight`` key, so that key
    is not checked."""
    if weight is not None:
        value = float(weight)
        if not math.isfinite(value):
            raise ValueError(f"{writer}: weight {value!r} is not a finite number")
    for key, v in (qualifiers or {}).items():
        if key == "weight" and weight is not None:
            continue
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError(
                f"{writer}: qualifier `{key}` holds {v!r}, which JSON cannot store: NaN and infinities are refused"
            )


_CREATE_NODE_KEYS = ("id", "labels", "properties", "graph")


def _ingest_edge_triple(i: int, e: Any, predicate: str) -> Dict[str, str]:
    """``{"s", "p", "o"}`` for edge ``i`` of a ``bulk_ingest_edges`` batch; ValueError for a shape it does not take.

    Before R213 a dict keyed ``source_id``/``target_id`` (the shape ``bulk_create_edges`` takes) became an empty source
    and target, and the edge was dropped: the call wrote 0 edges and said nothing.
    """
    if isinstance(e, (list, tuple)):
        if len(e) not in (2, 3):
            raise ValueError(f"bulk_ingest_edges: edge {i} {e!r} has {len(e)} items, not 2 or 3; give {_INGEST_SHAPES}")
        s, o = e[0], e[1]
        p = e[2] if len(e) > 2 else predicate
    elif isinstance(e, dict):
        known = {k for keys in _INGEST_KEYS.values() for k in keys}
        unknown = sorted(str(k) for k in e if k not in known)
        if "graph" in e:
            raise ValueError(
                f"bulk_ingest_edges: edge {i} names a graph ({e['graph']!r}); it writes the default graph only. "
                "Use bulk_create_edges(..., graph=...) for a named graph"
            )
        if unknown:
            raise ValueError(
                f"bulk_ingest_edges: edge {i} has key(s) {', '.join(repr(k) for k in unknown)}, which it does not "
                f"store (no weights or qualifiers); give {_INGEST_SHAPES}"
            )

        def pick(role, default=None):
            for k in _INGEST_KEYS[role]:
                if k in e:
                    return e[k]
            return default

        s, o, p = pick("source"), pick("target"), pick("predicate", predicate)
    else:
        raise ValueError(
            f"bulk_ingest_edges: edge {i} is a {type(e).__name__}, not a tuple or a dict; give {_INGEST_SHAPES}"
        )
    for role, v in (("source", s), ("target", o), ("predicate", p)):
        if v is None or str(v) == "":
            raise ValueError(f"bulk_ingest_edges: edge {i} {e!r} has no {role}; give {_INGEST_SHAPES}")
    return {"s": str(s), "p": str(p), "o": str(o)}


def _check_create_edges(edges: List[Any]) -> None:
    """ValueError naming the first edge ``bulk_create_edges`` cannot write as given (R213: it was skipped)."""
    allowed = set(_CREATE_EDGE_KEYS) | set(_CREATE_EDGE_OPTIONAL)
    for i, e in enumerate(edges):
        if not isinstance(e, dict):
            raise ValueError(
                f"bulk_create_edges: edge {i} is a {type(e).__name__}, not a dict with source_id, predicate and "
                "target_id (bulk_ingest_edges takes tuples)"
            )
        missing = [k for k in _CREATE_EDGE_KEYS if e.get(k) in (None, "")]
        if missing:
            raise ValueError(
                f"bulk_create_edges: edge {i} {e!r} has no {', '.join(missing)}; each edge is a dict with "
                "source_id, predicate, target_id and optionally graph"
            )
        unknown = sorted(str(k) for k in e if k not in allowed)
        if unknown:
            raise ValueError(
                f"bulk_create_edges: edge {i} has key(s) {', '.join(repr(k) for k in unknown)}, which it does not "
                "store; it writes source_id, predicate, target_id, graph, weight and qualifiers only"
            )
        try:
            _qualifiers_json(
                _edge_properties("bulk_create_edges", e.get("weight"), e.get("qualifiers")), "bulk_create_edges"
            )
            refuse_non_finite("bulk_create_edges", e.get("weight"), e.get("qualifiers"))  # R9, as create_edge
        except ValueError as exc:
            raise ValueError(f"edge {i}: {exc}") from None
        # 4.7.0 row 14: a refused row of a batch was skipped without an error (iris_vector_graph/_widths.py)
        check_width("bulk_create_edges", "predicate", e["predicate"], PREDICATE_WIDTH, f"edge {i} ")
        for end in ("source_id", "target_id"):
            check_width("bulk_create_edges", end, e[end], NODE_ID_WIDTH, f"edge {i} ")


_CREATE_NODE_SHAPE = "a dict with 'id' and optionally 'labels', 'properties' and 'graph'"


def _check_create_nodes(nodes: List[Any]) -> None:
    """ValueError naming the first node ``bulk_create_nodes`` cannot write as given (R213: it was skipped)."""
    for i, n in enumerate(nodes):
        if not isinstance(n, dict):
            raise ValueError(f"bulk_create_nodes: node {i} is a {type(n).__name__}, not {_CREATE_NODE_SHAPE}")
        if n.get("id") in (None, ""):
            raise ValueError(f"bulk_create_nodes: node {i} {n!r} has no 'id'; each node is {_CREATE_NODE_SHAPE}")
        unknown = sorted(str(k) for k in n if k not in _CREATE_NODE_KEYS)
        if unknown:
            raise ValueError(
                f"bulk_create_nodes: node {i} has key(s) {', '.join(repr(k) for k in unknown)}, which it does not "
                f"store; a node is {_CREATE_NODE_SHAPE}"
            )
        # 4.7.0 row 14: a refused row of a batch was skipped without an error (iris_vector_graph/_widths.py)
        where = f"node {i} "
        check_width("bulk_create_nodes", "id", n["id"], NODE_ID_WIDTH, where)
        for label in n.get("labels") or []:
            check_width("bulk_create_nodes", "label", label, LABEL_WIDTH, where)
        for key in n.get("properties") or {}:
            check_width("bulk_create_nodes", "property key", key, KEY_WIDTH, where)


def _server_loader_node(node: Dict[str, Any], typed: bool = False) -> Dict[str, Any]:
    """One node of `Graph.KG.EdgeScan.BulkIngestNodesSQL`'s JSON: `id`, `labels`, `props` and, when a value is a
    float, `doubles`, the keys whose value (sent as the float's repr text) the class stores as a $DOUBLE.

    Every value is `prop_value`'s (4.6.4): an int a JSON integer, which the class stores as an IRIS integer; a
    boolean, list, map or string its text. A class deployed before 4.6.4 ignores `doubles` and stores each value's
    text, as it always did. In a typed namespace (spec 266) `markers` maps each key whose value carries a marker to
    its letter (typed_writes.node_mark); the class marks every row it inserts from it, killing the marker of a key it
    does not name. Without `markers` it writes as 4.8.0 does."""
    props: Dict[str, Any] = {}
    doubles = []
    markers: Dict[str, str] = {}
    for k, v in {"id": node["id"], **(node.get("properties") or {})}.items():
        if v is None:
            continue
        bound = prop_value(v)
        if isinstance(bound, float):
            doubles.append(k)
            bound = repr(bound)
        props[k] = bound
        if typed and (mark := node_mark(v)):
            markers[k] = mark
    out = {"id": node["id"], "labels": node.get("labels", []), "props": props}
    if doubles:
        out["doubles"] = doubles
    if typed:
        out["markers"] = markers
    return out


def _typed_qualifiers(quals: Optional[Dict[str, Any]], writer: str) -> Tuple[Optional[str], Dict[str, str]]:
    """The JSON a relationship's qualifiers are stored as (None for none) and the row marker's overrides
    (spec 266, ``typed_kinds.rel_write``): native JSON leaves, NaN and the infinities as "NAN", "INF", "-INF" with
    marker F, a string 4.8.0 reads as another kind with marker S. A NaN or an infinity inside a list or map is refused:
    JSON cannot spell it (json.dumps wrote the invalid `NaN`, and IRIS's JSON functions then failed every relationship
    read that met the row, 4.6.0 R307), and a marker types a whole leaf."""
    leaves, marks = rel_write(quals or {})
    return _leaves_json(leaves, writer), marks


def _leaves_json(leaves: Dict[str, Any], writer: str) -> Optional[str]:
    """``json.dumps`` of a row's leaves (None for none), refusing a NaN or an infinity JSON cannot spell."""
    if not leaves:
        return None
    try:
        return json.dumps(leaves, allow_nan=False)
    except ValueError:
        bad = next((k for k, v in leaves.items() if _not_json_finite(v)), None)
        if bad is None:
            raise  # not a NaN or an infinity (a circular reference, say): json's own message
        raise ValueError(
            f"{writer}: qualifier `{bad}` holds {leaves[bad]!r}, which JSON cannot store: NaN and infinities are "
            "refused inside a list or map"
        ) from None


def _qualifiers_json(quals: Optional[Dict[str, Any]], writer: str) -> Optional[str]:
    """The stored JSON of ``_typed_qualifiers``, for a check before anything is written."""
    return _typed_qualifiers(quals, writer)[0]


def _may_carry_marker(v: Any) -> bool:
    """Whether a stored leaf can carry a row-marker override: a string a marker types (S) or a NaN/infinity word (F)."""
    return isinstance(v, str) and (v in REL_FLOAT_WORDS or rel_marker("string", v) is not None)


def _not_json_finite(v: Any) -> bool:
    if isinstance(v, float):
        return not math.isfinite(v)
    if isinstance(v, (list, tuple)):
        return any(_not_json_finite(e) for e in v)
    if isinstance(v, dict):
        return any(_not_json_finite(e) for e in v.values())
    return False


def _weight_value(weight: Any) -> Any:
    """The number ``create_edge(weight=...)`` stores: an int or float as given (a JSON integer or a float with its
    point, as Cypher's CREATE stores ``{weight: w}``), anything else as ``float()`` reads it; NaN and the
    infinities as every relationship float (``typed_kinds.rel_write``)."""
    if isinstance(weight, bool) or not isinstance(weight, (int, float)):
        weight = float(weight)
    return weight


def _adjacency_weight(quals: Dict[str, Any]) -> str:
    """The weight a ``^KG`` entry written by hand gets: the row's ``weight`` qualifier, else 1.0 (the index's rule)."""
    try:
        return str(float(quals["weight"]))
    except (KeyError, TypeError, ValueError):
        return "1.0"


class _BulkLoadSession:
    """The session ``bulk_load_session`` yields. ``add_nodes`` takes what ``bulk_create_nodes`` takes, ``add_edges``
    what ``bulk_ingest_edges`` takes (default graph only); either raises ``ValueError`` on another shape, before
    writing."""

    def __init__(self, engine, stats, max_retries):
        self._engine = engine
        self.stats = stats
        self._max_retries = max_retries

    def add_nodes(self, nodes):
        n = self._engine._with_reconnect(
            self._engine.bulk_create_nodes, nodes, max_retries=self._max_retries
        )
        self.stats["nodes"] += n if isinstance(n, int) else len(nodes)
        return n

    def add_edges(self, edges, predicate="KNOWS"):
        n = self._engine._with_reconnect(
            self._engine.bulk_ingest_edges,
            edges,
            predicate,
            auto_sync=False,
            max_retries=self._max_retries,
        )
        self.stats["edges"] += n if isinstance(n, int) else len(edges)
        return n


class NodesEdgesMixin:
    """Node and edge CRUD mixin for IRISGraphEngine.

    Provides node/edge creation, retrieval, deletion, and bulk operations."""

    def _bulk_sql(self, kind: str) -> str:
        """`GraphSchema.get_bulk_insert_sql(kind)`, written for Graph_KG, in this engine's IVG Schema (spec 262)."""
        return rewrite_schema_text(GraphSchema.get_bulk_insert_sql(kind), getattr(self, "_schema_prefix", "Graph_KG"))

    def _typed_writes(self) -> bool:
        """Whether this engine's namespace stores typed values (spec 266: ``^IVG.Typed("on")``), so its node writers
        mark what they write (iris_vector_graph/typed_writes.py). Read once per engine, and set by
        ``initialize_schema()``; a connection that is not IRIS's has no namespace and writes as 4.8.0 does."""
        from iris_vector_graph.typed_writes import cached_typed_on

        return cached_typed_on(self)

    def bulk_load_session(
        self, max_retries: int = 3, rebuild_indexes: bool = True, incremental: bool = True
    ):
        """A context manager for a large load, yielding a session whose ``add_nodes(nodes)`` takes
        ``bulk_create_nodes``'s node dicts (``{"id", "labels", "properties"}``) and whose
        ``add_edges(edges, predicate="KNOWS")`` takes ``bulk_ingest_edges``'s edges: dicts with
        ``source_id``, ``predicate``, ``target_id`` (or ``s``/``p``/``o``), or ``(source, target[,
        predicate])`` tuples, written to the default graph. Another shape raises ``ValueError``
        before anything is written.

        ``add_nodes`` calls ``bulk_create_nodes`` and ``add_edges`` calls ``bulk_ingest_edges``
        (default graph only), each retried on a dropped connection up to ``max_retries`` times.
        Indexes are disabled once at the start and rebuilt once at the end (``rebuild_indexes``),
        the tables are tuned after a large load, and the adjacency is synced once on exit: with
        ``incremental`` the ``^NKG`` built during the load is kept, else ``sync`` runs. The
        session's ``stats`` dict holds counts and timings, and ``indexes_not_rebuilt``: the indexes
        that did not come back, each also named in a WARNING (4.6.0 R257).

        4.7.0: inside a transaction of the caller's (``START TRANSACTION``, or the driver's autocommit off) the load is
        part of it, as each ``bulk_create_nodes`` and ``bulk_ingest_edges`` call is: the caller's rollback takes it
        back and the caller's commit keeps it. The session then leaves the indexes in place (no drop and rebuild),
        tunes no tables, does not retry on a dropped connection (a new connection is outside the caller's
        transaction), and leaves the adjacency to rebuild after the caller's commit: ``status().pending_sync`` is
        True until ``sync()``, as after ``bulk_ingest_edges(auto_sync=False)``. ``stats["in_caller_transaction"]``
        says which way it ran. It used to call ``conn.commit()``, which committed the caller's work.
        """
        _ledger_check(self, "bulk_load_session")
        from contextlib import contextmanager

        @contextmanager
        def _session():
            import time as _time

            from iris_vector_graph.schema import GraphSchema

            stats: Dict[str, Any] = {
                "nodes": 0,
                "edges": 0,
                "retries": 0,
                "load_seconds": 0.0,
                "index_rebuild_seconds": 0.0,
                "sync_seconds": 0.0,
                "incremental": incremental,
            }
            # 4.7.0: inside the caller's transaction, nothing here may commit it (see the docstring)
            in_caller = caller_transaction_level(self.conn) is not None
            stats["in_caller_transaction"] = in_caller
            drop_indexes = rebuild_indexes and not in_caller
            retries = 0 if in_caller else max_retries
            if drop_indexes:
                try:
                    GraphSchema.disable_indexes(self.conn.cursor(), schema=self._ivg_schema)
                    self.conn.commit()
                except Exception as e:
                    logger.warning("bulk_load_session: disable_indexes skipped: %s", str(e)[:120])

            if incremental and not in_caller:
                try:
                    self._iris_obj().classMethodValue("Graph.KG.Traversal", "InitNKGSkeleton")
                except Exception as e:
                    logger.warning(
                        "bulk_load_session: InitNKGSkeleton failed, falling back to full rebuild: %s",
                        str(e)[:120],
                    )
                    incremental_ok = False
                else:
                    incremental_ok = True
            else:
                incremental_ok = False

            session = _BulkLoadSession(self, stats, retries)
            self._in_bulk_load = True
            t0 = _time.perf_counter()
            try:
                yield session
            finally:
                self._in_bulk_load = False
                stats["load_seconds"] = round(_time.perf_counter() - t0, 2)
                if in_caller:
                    # the rows are the caller's until it commits: the adjacency is rebuilt after (sync()). No return
                    # here: in a finally it would swallow the load's own error
                    self._nkg_dirty = True
                else:
                    if drop_indexes:
                        tr = _time.perf_counter()
                        try:
                            stats["indexes_not_rebuilt"] = _rebuild_after_load(
                                self.conn.cursor(), self._ivg_schema, "bulk_load_session"
                            )
                            self.conn.commit()
                        except Exception as e:
                            logger.warning(
                                "bulk_load_session: rebuild_indexes failed: %s", str(e)[:120]
                            )
                        stats["index_rebuild_seconds"] = round(_time.perf_counter() - tr, 2)
                    if stats["nodes"] + stats["edges"] >= TUNE_AFTER_ROWS:
                        # schema setup tuned the tables while they were empty, so the optimizer planned every read after
                        # a load for empty tables (DRKG: MIN/MAX(graph_id) read all 97,238 nodes, 90 ms, against 0.3 ms
                        # tuned); tuning also drops the namespace's cached plans, which a small load is not worth
                        tt = _time.perf_counter()
                        try:
                            GraphSchema.tune_tables(self.conn.cursor(), schema=self._ivg_schema)
                            self.conn.commit()
                        except Exception as e:
                            logger.warning("bulk_load_session: tune_tables failed: %s", str(e)[:120])
                        stats["tune_seconds"] = round(_time.perf_counter() - tt, 2)
                    ts = _time.perf_counter()
                    if incremental_ok and not self._bulk_load_drifted():
                        self._nkg_dirty = False
                        # The load wrote adjacency through Graph.KG.Adjacency, which bumps generations and fills no
                        # cache. Warm it once now (one pass over the sources) so the first reader and Build2HopStats
                        # find every degree ready, as they found the stored counters before ADR-0012. Answers are
                        # exact either way; a failure only leaves the cache cold, so say so and carry on.
                        try:
                            self._iris_obj().classMethodValue("Graph.KG.Adj", "WarmCache")
                        except Exception as e:
                            logger.warning("bulk_load_session: degree cache warm-up failed (readers recount): %s", str(e)[:120])
                        try:
                            self._iris_obj().classMethodValue("Graph.KG.Traversal", "Build2HopStats")
                        except Exception:
                            pass
                    else:
                        if incremental_ok:
                            logger.warning(
                                "bulk_load_session: ^NKG drift detected — running full sync()"
                            )
                        try:
                            self.sync()
                        except Exception as e:
                            logger.warning("bulk_load_session: final sync() failed: %s", str(e)[:120])
                    stats["sync_seconds"] = round(_time.perf_counter() - ts, 2)

        return _session()

    def _bulk_load_drifted(self) -> bool:
        try:
            iris_obj = self._iris_obj()
            nkg_nodes = int(iris_obj.classMethodValue("Graph.KG.Traversal", "NKGNodeCount"))
            cur = self.conn.cursor()
            cur.execute(f"SELECT COUNT(*) FROM {self._ivg_schema}.rdf_edges")
            sql_edges = int(cur.fetchone()[0])
            if sql_edges == 0:
                return False
            return nkg_nodes == 0
        except Exception:
            return True

    def backfill_2hop_exact(self) -> int:
        """Recompute the exact two-hop reach counts in ``^KG("out")``, per graph, node, predicate.

        Same call as ``backfill_deg2p_exact``: ``Graph.KG.Traversal.Build2HopExactStats``, which
        rewrites ``^KG("deg2p_exact")``. Returns the number of entries written; 0 when the call
        fails (logged as a warning).
        """
        try:
            return int(
                self._iris_obj().classMethodValue("Graph.KG.Traversal", "Build2HopExactStats")
            )
        except Exception as e:
            logger.warning("backfill_2hop_exact failed: %s", str(e)[:120])
            return 0

    def _assert_node_exists(self, node_id: str, *, graph: Optional[str] = None) -> None:
        """Does this node exist *in this graph*?

        Scoped since spec 227 broke `UNIQUE (node_id)`: a node ID can now exist in
        graph B and not in graph A, so an unscoped count says yes to a write that
        has nothing to attach to. The legacy embedding tables declare no FK, so
        this check is the only thing standing between that write and an orphan row.
        """
        graph_id = DEFAULT_GRAPH if graph is None else graph
        cursor = self.conn.cursor()
        try:
            cursor.execute(
                f"SELECT COUNT(*) FROM {self._t('nodes')}"
                f" WHERE node_id = ? AND {graph_scope_predicate('graph_id')}",
                [node_id, graph_id],
            )
            result = cursor.fetchone()
            if not result or result[0] == 0:
                raise ValueError(f"Node does not exist in graph '{graph_id}': {node_id}")
        except ValueError:
            raise
        except Exception as e:
            # It passed (4.6.0 R276), so the write went ahead on a node it never found.
            raise RuntimeError(
                f"could not check that node {node_id!r} exists in graph {graph_id!r} before writing to it: {e}. "
                "Nothing was written"
            ) from e
        finally:
            if hasattr(cursor, "close"):
                cursor.close()

    def get_node(self, node_id: str, graph: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Retrieve a node by ID using optimized direct SQL, as a dict of ``id``, ``labels`` and its properties. A
        property named ``id`` or ``labels`` comes back as ``p_id`` / ``p_labels``, so it cannot overwrite those two:
        ``create_node``, ``bulk_create_nodes`` and ``store_node`` store an ``id`` property equal to the node ID (so
        ``MATCH (n {id: ...})`` finds it), and it reads back as ``p_id`` (4.6.0 R207, R225).

        Bypasses Cypher translation for 80x+ faster single-node lookups.

        Args:
            node_id: Node identifier
            graph: Named graph to read from; omitted means the default graph. Since
                spec 227 a node ID can exist in more than one graph, so an unscoped
                read would merge their labels and properties into one node.

        Returns:
            Dict with 'id', 'labels', and properties, or None if not found
        """
        nodes = self.get_nodes([node_id], graph=graph)
        return nodes[0] if nodes else None

    def _filter_edges_by_properties(self, bfs_results: list, prop_filter: dict) -> list:
        if not prop_filter:
            return bfs_results
        import json as _json

        edges = [
            (r["s"], r["p"], r["o"])
            for r in bfs_results
            if r.get("s") and r.get("p") and r.get("o")
        ]
        if not edges:
            return bfs_results

        cursor = self.conn.cursor()
        results = []
        # each hit carries its edge's own type, the Arno library's too since 4.6.0 (it answered "R" for every hit,
        # and "R" was matched on (s, o) alone; NKGAccelTraversal.BFSJson re-reads the type). A failed read raises
        # (fixes78): no unfiltered fallback.
        sql = f"SELECT qualifiers FROM {self._t('rdf_edges')} WHERE s=? AND p=? AND o_id=?"
        for s, p, o in edges:
            cursor.execute(sql, [s, p, o])
            row = cursor.fetchone()
            qual_json = row[0] if row else None
            try:
                qualifiers = _json.loads(qual_json) if qual_json else {}
            except Exception:
                qualifiers = {}
            if all(str(qualifiers.get(k)) == str(v) for k, v in prop_filter.items()):
                results.append((s, p, o))

        passing = set(results)

        if not passing:
            logger.debug("_filter_edges_by_properties: no edges match filter %s", prop_filter)

        return [r for r in bfs_results if (r.get("s"), r.get("p"), r.get("o")) in passing]

    def get_nodes(
        self, node_ids: List[str], graph: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Retrieve multiple nodes by ID using optimized batch SQL.

        Eliminates N+1 query patterns by fetching all labels and properties
        for a set of nodes in two efficient queries.

        Args:
            node_ids: List of node identifiers
            graph: Named graph to read from; omitted means the default graph. Every
                statement below is scoped to it — spec 227 allows one node ID in several
                graphs, and an unscoped read merged their label lists and let one graph's
                property values overwrite another's.

        Returns:
            List of node dicts with 'id', 'labels', and properties
        """
        if not node_ids:
            return []

        graph_id = DEFAULT_GRAPH if graph is None else graph

        _IN_CHUNK = 499

        cursor = self.conn.cursor()
        node_map = {nid: {"id": nid, "labels": []} for nid in node_ids}

        for i in range(0, len(node_ids), _IN_CHUNK):
            chunk = node_ids[i : i + _IN_CHUNK]
            placeholders = ",".join(["?"] * len(chunk))

            cursor.execute(
                f"SELECT s, label FROM {self._t('rdf_labels')} "
                f"WHERE graph_id = ? AND s IN ({placeholders})",
                [graph_id] + list(chunk),
            )
            for s, label in cursor.fetchall():
                if s in node_map:
                    node_map[s]["labels"].append(label)

            # R218: CY_TYPED reads a value stored as a number (a Cypher write's) as that number under
            # every driver version; 5.4.1 read it as IRIS text (.94999999999999995559)
            cursor.execute(
                f'SELECT s, "key", {node_value_sql(self._ivg_schema, self._typed_storage)} FROM {self._t("rdf_props")} '
                f"WHERE graph_id = ? AND s IN ({placeholders})",
                [graph_id] + list(chunk),
            )
            _STRUCTURAL_KEYS = ("id", "labels")
            for s, key, val in cursor.fetchall():
                if s in node_map:
                    store_key = f"p_{key}" if key in _STRUCTURAL_KEYS else key
                    # a list or map by the rule every Cypher read uses (4.6.0 R307), else 'true' / 'false'
                    node_map[s][store_key] = read_node_value(val)

        empty_nids = [
            nid for nid, data in node_map.items() if not data["labels"] and len(data) <= 2
        ]
        if empty_nids:
            existing_empty: set = set()
            for i in range(0, len(empty_nids), _IN_CHUNK):
                chunk = empty_nids[i : i + _IN_CHUNK]
                e_placeholders = ",".join(["?"] * len(chunk))
                cursor.execute(
                    f"SELECT node_id FROM {self._t('nodes')} "
                    f"WHERE graph_id = ? AND node_id IN ({e_placeholders})",
                    [graph_id] + list(chunk),
                )
                existing_empty.update(row[0] for row in cursor.fetchall())
            return [
                node_map[nid]
                for nid in node_ids
                if nid in existing_empty or nid not in empty_nids
            ]

        return [node_map[nid] for nid in node_ids if nid in node_map]

    def _get_node_cypher_fallback(self, node_id: str) -> Optional[Dict[str, Any]]:
        """Original Cypher-based get_node implementation as safety fallback."""
        # Use parameters to prevent Cypher injection
        cypher = "MATCH (n) WHERE n.id = $node_id RETURN n"
        result = self.execute_cypher(cypher, parameters={"node_id": node_id})

        if not result.rows:
            return None

        row = result["rows"][0]
        columns = result["columns"]
        row_map = dict(zip(columns, row))

        id_key = next((k for k in row_map if k.endswith("_id")), None)
        if not id_key:
            return None

        prefix = id_key[:-3]
        labels_key = f"{prefix}_labels"
        props_key = f"{prefix}_props"

        labels_raw = row_map.get(labels_key)
        props_raw = row_map.get(props_key)

        labels = json.loads(labels_raw) if isinstance(labels_raw, str) else (labels_raw or [])
        props_items = json.loads(props_raw) if isinstance(props_raw, str) else (props_raw or [])

        if props_items and isinstance(props_items[0], str):
            props_items = [json.loads(item) for item in props_items]

        props = {item["key"]: item["value"] for item in props_items if isinstance(item, dict)}

        return {"id": row_map[id_key], "labels": labels, "properties": props}

    def count_nodes(self, label: Optional[str] = None, graph: Optional[str] = None) -> int:
        """
        Count the nodes in ``graph``, or those with ``label``. A failed query raises (4.6.0; it answered 0).

        ``graph`` omitted (or None, ``""``) is the default graph; before 4.6.0 this counted every graph (R249, as
        R219 did for ``node_count``). Raises ``ValueError`` for a graph name that cannot be one.

        Args:
            label: Optional label filter
            graph: The graph counted

        Returns:
            Node count (filtered by label if provided)
        """
        gid = validate_graph_name(graph)
        cursor = self.conn.cursor()
        if label:
            cursor.execute(
                f"SELECT COUNT(*) FROM {self._ivg_schema}.rdf_labels WHERE label = ? AND COALESCE(graph_id, '') = ?",
                [label, gid],
            )
        else:
            cursor.execute(f"SELECT COUNT(*) FROM {self._ivg_schema}.nodes WHERE COALESCE(graph_id, '') = ?", [gid])

        result = cursor.fetchone()
        return result[0] if result else 0

    def get_node_ids_by_label(self, label: str, graph: Optional[str] = None) -> List[str]:
        """
        Return the IDs of the nodes in ``graph`` with the given label via a direct ``rdf_labels`` scan.

        Mirrors Neo4j's NodeByLabelScan: label-membership lookup is a distinct,
        common-enough access pattern to warrant its own primitive rather than
        going through the Cypher MATCH translator, whose generated multi-table
        JOIN can hit the IRIS %qaqpre compiler fault on some builds/instances.

        ``graph`` omitted (or None, ``""``) is the default graph, as for ``get_nodes`` and ``count_nodes``; before
        4.8.0 the scan read every graph, so an ID held in two graphs came back twice.

        Args:
            label: Label to filter by.
            graph: The graph read.

        Returns:
            List of node IDs (empty list if none match).

        Raises:
            ValueError: a graph name that cannot be one, before anything is read.
        """
        gid = validate_graph_name(graph)
        cursor = self.conn.cursor()
        try:
            cursor.execute(f"SELECT s FROM {self._t('rdf_labels')} WHERE label = ? AND COALESCE(graph_id, '') = COALESCE(?, '')", [label, gid])
            return [row[0] for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def get_nodes_by_label(self, label: str, graph: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Return hydrated nodes (id, labels, properties) of ``graph`` with the given label, each with that graph's
        labels and properties.

        Equivalent to ``get_node_ids_by_label(label, graph)`` + ``get_nodes(ids, graph)``, avoiding the JOIN-based
        Cypher MATCH translation path. ``graph`` omitted (or None, ``""``) is the default graph. Before 4.8.0 the IDs
        came from every graph and were hydrated from the default graph: a named graph's node came back as the default
        graph's node of the same ID, or not at all. Raises ``ValueError`` for a graph name that cannot be one.

        Args:
            label: Label to filter by.
            graph: The graph read.

        Returns:
            List of node dicts (see get_nodes), empty list if none match.
        """
        gid = validate_graph_name(graph)
        ids = self.get_node_ids_by_label(label, graph=gid)
        return self.get_nodes(ids, graph=gid) if ids else []

    # ------------------------------------------------------------------
    # Property-side primitives (v2.5.0)
    # Single-table scans over rdf_props / nodes only — no JOIN, no FETCH FIRST.
    # ------------------------------------------------------------------

    def get_node_ids_by_property(
        self,
        key: str,
        val: Optional[str] = None,
        limit: Optional[int] = None,
        graph: Optional[str] = None,
    ) -> List[str]:
        """Ids of the nodes in ``graph`` carrying property `key`, optionally filtered to `= val`.

        Direct mirror of get_node_ids_by_label for the property dimension.
        Single-table scan; no JOIN; uses TOP n (never FETCH FIRST).

        ``graph`` omitted (or None, ``""``) is the default graph, as for ``get_nodes`` and ``count_nodes``; before
        4.8.0 the scan read every graph, so an id held in two graphs came back twice and a named graph's match was
        answered by ``get_nodes_by_property`` with the default graph's node.

        Args:
            key: Property name.
            val: Optional exact value filter.  None means "carries the key at all".
            limit: Cap on returned rows.  Non-positive means no limit.
            graph: The graph read.

        Returns:
            List of node ids.

        Raises:
            ValueError: a graph name that cannot be one, before anything is read.
        """
        gid = validate_graph_name(graph)
        top = f"TOP {int(limit)} " if limit and int(limit) > 0 else ""
        sql = f'SELECT {top}s FROM {self._t("rdf_props")} WHERE "key" = ?'
        params: List[Any] = [key]
        if val is not None:
            sql += " AND val = ?"
            params.append(val)
        sql += " AND graph_id = ?"
        params.append(gid)
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, params)
            return [row[0] for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def get_nodes_by_property(
        self,
        key: str,
        val: Optional[str] = None,
        limit: Optional[int] = None,
        graph: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Hydrated nodes of ``graph`` carrying property `key` (optionally `= val`), each with that graph's labels and
        properties.

        Equivalent to ``get_node_ids_by_property(key, val, limit, graph)`` + ``get_nodes(ids, graph)``. ``graph``
        omitted (or None, ``""``) is the default graph. Before 4.8.0 the ids came from every graph and were hydrated
        from the default graph: a named graph's match came back as the default graph's node of the same id, or not
        at all. Raises ``ValueError`` for a graph name that cannot be one.
        """
        gid = validate_graph_name(graph)
        ids = self.get_node_ids_by_property(key, val=val, limit=limit, graph=gid)
        return self.get_nodes(ids, graph=gid) if ids else []

    def _scan_value_reader(self):
        """How a property scan reads a value: on a typed namespace as get_node does (`read_node_value`: an unmarked
        'true' or list text is that boolean or list, a string spelled so carries the "S" marker); else as stored."""
        return read_node_value if self._typed_storage else decode_typed_text

    def get_property_pairs(self, key: str) -> List[tuple]:
        """(subject, value) pairs for every row under property `key`.

        Returns one pair per subject and graph (the key is (graph_id, s, key)); not graph-scoped.
        Useful when you need both the subject id and the value in one pass
        without hydrating full nodes via get_nodes. A value is returned as it is stored, as get_property_values
        returns it (4.6.0 R248); on a typed namespace as get_node reads it (spec 266).
        """
        sql = f'SELECT s, {node_value_sql(self._ivg_schema, self._typed_storage)} FROM {self._t("rdf_props")} WHERE "key" = ?'
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [key])
            read = self._scan_value_reader()
            return [(row[0], read(row[1])) for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def get_property_values(self, key: str) -> List[Any]:
        """Every value stored under property `key`, across all subjects.

        Value-side scan without subject context: use to seed dedup sets in one
        pass over large property populations (e.g. all source_urls). A value is
        returned as it is stored: text as a string, and a number a Cypher write
        stored as the number (4.6.0; with intersystems-irispython 5.4.1 it was
        IRIS's text, ``'.94999999999999995559'`` for 0.95). On a typed namespace a value reads as get_node reads it
        (spec 266).
        """
        sql = f'SELECT {node_value_sql(self._ivg_schema, self._typed_storage)} FROM {self._t("rdf_props")} WHERE "key" = ?'
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [key])
            read = self._scan_value_reader()
            return [read(row[0]) for row in cursor.fetchall() if row and row[0] not in (None, "")]
        finally:
            cursor.close()

    def property_value_exists(self, key: str, like: str) -> bool:
        """True if any row under `key` has a value matching SQL LIKE `like`.

        TOP 1 probe — never FETCH FIRST (SIGSEGV on IRIS AI builds, DP-451209).
        """
        sql = f'SELECT TOP 1 1 FROM {self._t("rdf_props")} WHERE "key" = ? AND val LIKE ?'
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [key, like])
            return cursor.fetchone() is not None
        finally:
            cursor.close()

    def get_property_pairs_like(
        self,
        key: str,
        like: str,
        limit: Optional[int] = None,
    ) -> List[tuple]:
        """(subject, value) pairs under `key` whose value matches SQL LIKE `like`.

        Keyword-search primitive: bounded LIKE probe beats hydrating all nodes.
        `limit` non-positive means no cap. The LIKE reads the stored text; a value is returned as it is stored
        (4.6.0 R248), on a typed namespace as get_node reads it (spec 266).
        """
        top = f"TOP {int(limit)} " if limit and int(limit) > 0 else ""
        sql = (
            f'SELECT {top}s, {node_value_sql(self._ivg_schema, self._typed_storage)} FROM {self._t("rdf_props")} '
            f'WHERE "key" = ? AND val LIKE ?'
        )
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [key, like])
            read = self._scan_value_reader()
            return [(row[0], read(row[1])) for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def get_json_field_values(self, key: str, field: str) -> List[str]:
        """Values of one JSON `field` inside every `key` blob, extracted server-side.

        Uses $PIECE extraction to avoid moving multi-MB JSON blobs to Python.
        """
        sql = (
            f"SELECT $PIECE($PIECE(val, '\"{field}\": \"', 2), '\"', 1) "
            f'FROM {self._t("rdf_props")} WHERE "key" = ? AND val LIKE ?'
        )
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [key, f"%{field}%"])
            return [row[0] for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def get_node_ids_like(self, pattern: str) -> List[str]:
        """Node ids matching a SQL LIKE `pattern`.

        Used for test-fixture cleanup (ids like `test-run-1234:%`) and for
        producing the id list that bulk_delete_nodes requires.
        """
        sql = f"SELECT node_id FROM {self._t('nodes')} WHERE node_id LIKE ?"
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, [pattern])
            return [row[0] for row in cursor.fetchall() if row and row[0]]
        finally:
            cursor.close()

    def count_subjects_with_property(
        self,
        key: str,
        val: Optional[str] = None,
    ) -> int:
        """COUNT(*) of subjects carrying `key` (optionally `= val`).

        Does not hydrate nodes — pure count for cardinality estimates.
        """
        sql = f'SELECT COUNT(*) FROM {self._t("rdf_props")} WHERE "key" = ?'
        params: List[Any] = [key]
        if val is not None:
            sql += " AND val = ?"
            params.append(val)
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, params)
            row = cursor.fetchone()
            return int(row[0]) if row and row[0] else 0
        finally:
            cursor.close()

    def create_node(
        self,
        node_id: str,
        labels: List[str] = None,
        properties: Dict[str, Any] = None,
        graph: Optional[str] = None,
    ) -> bool:
        """Create a node with its labels and properties in one graph, in one transaction.

        ``graph`` None is the default graph. The ``id`` property is set to ``node_id`` unless
        given, and None-valued properties are skipped. Returns False, writing nothing, when
        the node already exists in that graph, or when its only label is one IRIS refuses (over 128 characters); the
        return value does not tell the two apart.

        Args:
            node_id: Unique string identifier for the node.
            labels: Optional list of label strings (e.g., ["Person", "Employee"]). A label holds
                128 characters at most.
            properties: Optional dict of property key-value pairs.
            graph: Optional named graph identifier.

        Returns:
            True if the node was created; False if it already existed in that graph (nothing is
            added to it: not its labels, not its properties).

        Raises:
            ValueError: a node id over 256 characters, or a label or property key over 128, before anything is
                written (4.7.0: one long label made the call answer False, and a long label beside another answered
                True and dropped it; a 500-character id failed in IRIS with SQLCODE -400).
            GraphWriteError: IRIS refused the write (for example SQLCODE -99 for a user
                without INSERT on the IVG Schema); the transaction is rolled back, so
                nothing is written. Before 4.6.0 this answered False, like a duplicate.

        Example:
            >>> engine.create_node("gene:TP53", labels=["Gene"], properties={"name": "TP53"})
            True
        """
        _ledger_check(self, "create_node")
        NodeIdInput(node_id=node_id)
        # 4.7.0: the id as bulk_create_nodes checks it; a 500-character one reached IRIS (SQLCODE -400 <SUBSCRIPT>)
        check_width("create_node", "node id", node_id, NODE_ID_WIDTH)
        # 4.7.0 row 14: the labels and properties go in executemany, which skipped a refused row of several
        for label in labels or []:
            check_width("create_node", "label", label, LABEL_WIDTH)
        for key in properties or {}:
            check_width("create_node", "property key", key, KEY_WIDTH)
        cursor = self.conn.cursor()
        # 4.6.4: IVG's own part, nested in the caller's transaction when there is one (_write_txn)
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            graph_id = graph if graph is not None else ""
            # Guarded, not refused: inside a transaction a duplicate the key refuses (-119) costs a journaled
            # statement rollback, 32-160 ms, against the probe's microseconds; the row count says which happened.
            # graph_id is named only when the column exists (post-214 schema).
            scoped = getattr(self, "_nodes_has_graph_id", True)
            cursor.execute(
                self._bulk_sql("nodes_with_graph" if scoped else "nodes"),
                [node_id, graph_id, node_id, graph_id] if scoped else [node_id, node_id],
            )
            if not cursor.rowcount:
                txn.rollback()
                logger.debug(f"create_node skipped: {node_id}: already in graph {graph_id!r}")
                return False

            # Spec 227 (FR-034): the children carry the graph too. Without this the
            # node lands in `graph` and its labels and properties land in the default
            # graph, so a scoped read of `graph` finds a node with no labels while the
            # default graph acquires labels for a node it does not hold.
            _children_scoped = getattr(self, "_children_have_graph_id", True)

            if labels:
                # 4.7.0 row 14: once each (a repeat was refused -119 and skipped), and every row counted: the driver's
                # executemany skips a refused row of several without raising (iris_vector_graph/_batch_check.py)
                labels = list(dict.fromkeys(labels))
                if _children_scoped:
                    cursor.executemany(
                        f"INSERT INTO {self._t('rdf_labels')} (graph_id, s, label) VALUES (?, ?, ?)",
                        [[graph_id, node_id, label] for label in labels],
                    )
                else:
                    cursor.executemany(
                        f"INSERT INTO {self._t('rdf_labels')} (s, label) VALUES (?, ?)",
                        [[node_id, label] for label in labels],
                    )
                check_rowcount(cursor, labels, "label", self.conn)

            props = dict(properties) if properties else {}
            if "id" not in props:
                props["id"] = node_id
            # spec 214 FR-019: __graph pseudo-property no longer written; graph_id is a real column

            # spec 266: in a typed namespace each value marks itself as the row goes in (typed_writes)
            typed = _children_scoped and self._typed_writes()
            prop_data = []
            for k, v in props.items():
                if v is None:
                    continue
                # 4.6.4: the value as a Cypher write binds it (a number as the number; it was its text)
                val_str = prop_value(v)
                if _children_scoped:
                    prop_data.append([graph_id, node_id, k, *val_params(typed, graph_id, node_id, k, v, val_str),
                                      graph_id, node_id, k])
                else:
                    prop_data.append([node_id, k, val_str, node_id, k])

            # The node is new, so a property row of that id in that graph is an orphan: rdf_props has
            # no foreign key on nodes, and a node removed by SQL leaves its rows. The guard below
            # skipped them, so the old values stood, and row 14's count raised GraphWriteError for
            # the skip (4.7.0). A new node holds what it is given.
            if _children_scoped:
                cursor.execute(
                    f"DELETE FROM {self._t('rdf_props')} WHERE COALESCE(graph_id, '') = COALESCE(?, '') AND s = ?",
                    [graph_id, node_id],
                )
                # The guard is scoped as well as the insert: keyed on (s, "key") alone it
                # reports "already there" for another graph's property of the same name
                # and skips the write, and create_node still returns True.
                prop_sql = (
                    f'INSERT INTO {self._t("rdf_props")} (graph_id, s, "key", val) '
                    f"SELECT ?, ?, ?, {val_sql(self._ivg_schema, typed)} WHERE NOT EXISTS ("
                    f'SELECT 1 FROM {guard_from(self._t("rdf_props"))} '
                    f'WHERE graph_id = ? AND s = ? AND "key" = ?)'
                )
            else:
                cursor.execute(f"DELETE FROM {self._t('rdf_props')} WHERE s = ?", [node_id])
                prop_sql = f'INSERT INTO {self._t("rdf_props")} (s, "key", val) SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM {guard_from(self._t("rdf_props"))} WHERE s = ? AND "key" = ?)'
            cursor.executemany(prop_sql, prop_data)
            check_rowcount(cursor, prop_data, "property", self.conn)  # the node is new, so the guard skips none

            txn.commit()
            return True
        except Exception as e:
            txn.rollback()
            err_lower = str(e).lower()
            if "unique" in err_lower or "-119" in str(e) or "validation failed" in err_lower:
                logger.debug(f"create_node skipped: {node_id}: {str(e)[:80]}")
                return False
            # R203: a refusal (SQLCODE -99, a lock timeout ...) is not "already there"
            raise GraphWriteError("create_node", e) from e

    def _ensure_edge_endpoints(self, cursor, pairs, with_id: bool = True) -> None:
        """Make sure `nodes` holds a row for every `(graph, node_id)` an edge names.

        Spec 227 re-keyed `nodes` on `(graph_id, node_id)`, so `rdf_edges` carries
        composite foreign keys — `fk_edges_source (graph_id, s)` and `fk_edges_dest
        (graph_id, o_id)`. Under the old single-column key a node created once, in
        any graph, satisfied an edge written in every graph; under the composite key
        it satisfies only edges in its own graph. Every pre-227 caller loads nodes
        into the default graph and then writes edges into a named one, and that pair
        of calls is now `SQLCODE -121`.

        The writers swallowed that: `create_edge` returned the same False it returns for
        a duplicate, `BulkIngestEdgesSQL` skipped the row and did not count it. So the
        endpoint rows are ensured here rather than left to the caller — `nodes` is the
        registry of what the graph contains, not an input the caller has to prepare
        twice.

        A node this creates also gets the `id` property `create_node` gives every node
        (`rdf_props (graph_id, s, 'id', s)`), so `MATCH (n {id: 'x'})` and
        `properties(n)` see it (4.8.0). An endpoint already there is left as it is. The
        endpoints are read first, 500 ids a statement, and only the missing ones are
        written. `with_id=False` leaves a new node bare: a temporal edge's endpoints stay
        bare, so that `purge_raw_before(retire_bare_nodes=True)` and `erase_bare_nodes`
        can retire them once their edges are gone.

        Duplicates within one call are collapsed, and a row a concurrent writer got to
        first is not an error.

        Args:
            cursor: the caller's cursor, so this shares the caller's transaction.
            pairs: `(graph_id, node_id)` tuples; `None` graph means the default graph.
        """
        scoped = getattr(self, "_nodes_has_graph_id", True)
        children_scoped = scoped and getattr(self, "_children_have_graph_id", True)
        wanted = list(dict.fromkeys(((graph_id or "") if scoped else "", node_id) for graph_id, node_id in pairs
                                    if node_id))
        if not wanted:
            return
        present = self._registered_endpoints(cursor, wanted, scoped)
        node_sql = self._bulk_sql("nodes_with_graph" if scoped else "nodes")
        props = self._t("rdf_props")
        typed = children_scoped and with_id and self._typed_writes()
        if children_scoped:
            id_sql = (
                f'INSERT INTO {props} (graph_id, s, "key", val) SELECT ?, ?, ?, {val_sql(self._ivg_schema, typed)} '
                "WHERE NOT EXISTS ("
                f"SELECT 1 FROM {guard_from(props)} WHERE COALESCE(graph_id, '') = COALESCE(?, '') AND s = ? "
                f'AND "key" = ?)'
            )
        else:
            id_sql = (
                f'INSERT INTO {props} (s, "key", val) SELECT ?, ?, ? WHERE NOT EXISTS ('
                f'SELECT 1 FROM {guard_from(props)} WHERE s = ? AND "key" = ?)'
            )
        for graph_id, node_id in wanted:
            if (graph_id, node_id) in present:
                continue
            try:
                if scoped:
                    cursor.execute(node_sql, [node_id, graph_id, node_id, graph_id])
                else:
                    cursor.execute(node_sql, [node_id, node_id])
            except Exception as e:
                # Lost the race to another writer: the row is there, which is all
                # the foreign key asked for, and its properties are that writer's.
                if "unique" not in str(e).lower() and "-119" not in str(e):
                    raise
                continue
            if not with_id:
                continue
            value = prop_value(node_id)
            if children_scoped:
                cursor.execute(id_sql, [graph_id, node_id, "id", *val_params(typed, graph_id, node_id, "id", node_id, value),
                                        graph_id, node_id, "id"])
            else:
                cursor.execute(id_sql, [node_id, "id", value, node_id, "id"])

    def _registered_endpoints(self, cursor, wanted, scoped) -> set:
        """The `(graph_id, node_id)` pairs of `wanted` that `nodes` holds (graph_id '' throughout when `nodes` has
        no graph_id column), read on the caller's cursor, 500 ids a statement."""
        nodes = self._t("nodes")
        ids = list(dict.fromkeys(node_id for _, node_id in wanted))
        present = set()
        for i in range(0, len(ids), 500):  # IRIS fails to prepare IN lists near 2000 parameters
            chunk = ids[i : i + 500]
            marks = ", ".join("?" * len(chunk))
            if scoped:
                cursor.execute(f"SELECT COALESCE(graph_id, ''), node_id FROM {nodes} WHERE node_id IN ({marks})", chunk)
                present.update((str(g), str(n)) for g, n in cursor.fetchall() or ())
            else:
                cursor.execute(f"SELECT node_id FROM {nodes} WHERE node_id IN ({marks})", chunk)
                present.update(("", str(r[0])) for r in cursor.fetchall() or ())
        return present

    def create_edge(
        self,
        source_id: str,
        predicate: str,
        target_id: str,
        weight: Optional[float] = None,
        qualifiers: Dict[str, Any] = None,
        graph: Optional[str] = None,
        on_exists: str = "skip",
    ) -> bool:
        """Create an edge in the knowledge graph, or (``on_exists``) update the one that is there.

        Args:
            source_id: Source node identifier.
            predicate: Relationship type (e.g., "KNOWS", "CALLS").
            target_id: Target node identifier.
            weight: The edge's ``weight`` property, which weighted shortest-path / cost
                traversals read. Given, it is stored as a JSON number, as a Cypher
                ``CREATE`` stores ``{weight: 1.0}``, so ``r.weight`` reads it back as the
                same number: 1.0 as 1.0, 1 as 1 (4.9.0; 4.6.0 to 4.8.0 stored its text).
                Omitted, the edge has no ``weight`` property (``r.weight`` is null) and
                traversals cost it 1.0.
            qualifiers: Optional relationship properties; ``weight`` overrides a
                ``"weight"`` key here. Each is stored with its type (spec 266): a
                number as a JSON number, a string as a string (with the row's type
                marker where 4.8.0 would read its text as another type). A None value
                stores no property. A NaN or an infinity, here, inside a list or map, or
                as ``weight``, raises ValueError before anything is written, as in 4.8.0:
                JSON cannot spell it (``set_edge_weight`` stores one as ``"NAN"``).
            graph: Optional named graph identifier.
            on_exists: What the call does with an edge that is already there (4.9.0).
                ``"skip"``, the default, leaves it as it is. ``"merge"`` writes
                ``qualifiers`` and ``weight`` over its properties and keeps the others,
                as Cypher's ``SET r += {...}`` does. ``"replace"`` makes them its only
                properties, as ``SET r = {...}`` does (with neither given, it has none).
                Another value raises ``ValueError`` before anything is written.

        The edge that is there is the row this method writes: the triple's row in
        ``graph`` at edge key 0. Outside multigraph mode (spec 234) that is the triple's
        only row. In a multigraph, the parallel edges a Cypher ``CREATE`` added (edge
        keys 1, 2, ...) are left as they are, and with no row at key 0 the call creates
        one, as with ``"skip"``. The update writes the row's ``qualifiers``, from which
        the adjacency index takes the edge's ``^KG`` weight in the same transaction.

        Both endpoints are registered in `nodes` for `graph` if they are not there
        already (see `_ensure_edge_endpoints`): an edge names its endpoints, and since
        227 re-keyed `nodes` on `(graph_id, node_id)` a node created in the default
        graph does not satisfy an edge written in a named one. A node created this way
        has the `id` property `create_node` gives every node, so `MATCH (n {id: 'x'})`
        finds it (4.8.0); an endpoint already there is left as it is.

        The endpoint rows and the edge row are one transaction: a failed edge leaves
        no node row behind.

        Returns:
            True if a NEW edge was created (or a temporal edge's marked row was adopted).
            False if the edge already existed (a duplicate is never an error), also when
            ``on_exists`` updated it.

        Raises:
            GraphWriteError: when IRIS refuses the write (for example SQLCODE -415 for a
                name pair too long for the edge index's ~511-byte global reference, or
                -104 for a predicate wider than its column). Nothing was written. Before
                4.5.0 this logged the error and returned False, the duplicate's value,
                after the endpoint rows had already committed.
            ValueError: for a NaN or an infinity (above), a bad ``on_exists``, qualifiers
                that are not a dict or a weight that is not a number.
        """
        _edge_properties("create_edge", weight, qualifiers)  # its ValueError first: a weight that is no number
        refuse_non_finite("create_edge", weight, qualifiers)
        return self._create_edge(source_id, predicate, target_id, weight, qualifiers, graph, on_exists)

    def _create_edge(
        self,
        source_id: str,
        predicate: str,
        target_id: str,
        weight: Optional[float] = None,
        qualifiers: Dict[str, Any] = None,
        graph: Optional[str] = None,
        on_exists: str = "skip",
    ) -> bool:
        """``create_edge`` without its NaN and infinity refusal: the NDJSON import writes a value its export wrapped
        (``{"$ivg_type": "float", "value": "NaN"}``) as ``"NAN"`` marked F, so a 4.9.0 export round-trips."""
        _ledger_check(self, "create_edge")
        EdgeInput(source_id=source_id, predicate=predicate, target_id=target_id)
        _check_on_exists("create_edge", on_exists)
        graph_key = graph_index_key(graph)
        # The weight lives in the row (FR-015): the adjacency index, a rebuild and Cypher's r.weight read it there, as
        # the JSON number Cypher's CREATE stores for {weight: 1.0} (spec 266)
        quals = _edge_properties("create_edge", weight, qualifiers)
        qual_json, marks = _typed_qualifiers(quals, "create_edge")
        cursor = self.conn.cursor()
        kg_failed = kg_written = False
        updated = None  # (the edge's properties, adopted) after an on_exists update
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            self._ensure_edge_endpoints(cursor, ((graph, source_id), (graph, target_id)))
            # Guarded, not refused: a duplicate the unique key u_spo_graph refuses (-119) is rolled back through the
            # journal, ~30 ms against a probe's microseconds (KNOWN_ISSUES). The row count says which happened.
            gid = graph or ""
            cursor.execute(
                f"INSERT INTO {self._t('rdf_edges')} (s, p, o_id, qualifiers, graph_id) SELECT ?, ?, ?, ?, ? "
                f"WHERE NOT EXISTS (SELECT 1 FROM {self._t('rdf_edges')} WHERE s = ? AND p = ? AND o_id = ? "
                f"AND COALESCE(graph_id, '') = ?{self._ekey_guard(cursor)})",
                [source_id, predicate, target_id, qual_json, gid, source_id, predicate, target_id, gid],
            )
            inserted = cursor.rowcount
            if inserted:
                self._set_row_marker(cursor, graph, source_id, predicate, target_id, marks)
            if inserted and not self._adjacency_indexed:
                # Without the adjacency index (spec 252) ^KG is written here, before the COMMIT, so a failure rolls
                # the rows back. 4.6.3: it ran after the COMMIT, and a failure (Graph.KG.EdgeScan not compiled on a
                # half set-up namespace) was a WARNING while the call answered True.
                kg_failed = True
                self._iris_obj().classMethodVoid(
                    "Graph.KG.EdgeScan",
                    "WriteAdjacency",
                    source_id,
                    predicate,
                    target_id,
                    _adjacency_weight(quals),
                    graph_key,
                )
                kg_failed, kg_written = False, True
            elif not inserted and on_exists != "skip":
                updated = self._update_existing_edge(cursor, source_id, predicate, target_id, graph, quals, on_exists)
                if updated is not None and not self._adjacency_indexed:
                    kg_failed = True
                    self._iris_obj().classMethodVoid(
                        "Graph.KG.EdgeScan", "WriteAdjacency", source_id, predicate, target_id,
                        _adjacency_weight(updated[0]), graph_key,
                    )
                    kg_failed, kg_written = False, True
            txn.commit()
        except Exception as e:
            txn.rollback()
            if kg_failed:
                raise GraphWriteError(
                    "create_edge", e, kg_adjacency_left("WriteAdjacency", e, "the rows are rolled back, nothing written")
                ) from e
            if _is_duplicate(e) and not kg_written and updated is None:
                # a concurrent writer won the race between the probe and the insert
                inserted = 0
                if on_exists != "skip":
                    # the row is there now, the other writer's: the update runs in a transaction of its own
                    updated = self._update_existing_edge_txn(source_id, predicate, target_id, graph, quals, on_exists)
            else:
                # ^KG is written over the Native API; on a connection of its own its entry outlives the rollback
                left = "the rows are rolled back; the edge's ^KG entry may remain (rebuild_kg() removes it)"
                raise GraphWriteError("create_edge", e, left if kg_written else "") from e
        if updated is not None:
            return updated[1]  # True only for a temporal edge's marked row, which the update adopted
        if not inserted:
            if self._adopt_temporal_row(source_id, predicate, target_id, graph, qual_json, marks):
                return True
            logger.debug(f"create_edge duplicate: {source_id}-[{predicate}]->{target_id}")
            return False
        return True

    def _update_existing_edge(self, cursor, source_id, predicate, target_id, graph, quals, on_exists, writer="create_edge"):
        """``on_exists`` for an edge whose row is there: that row (the triple's in ``graph``, at ekey 0 where the
        column exists) takes ``quals`` over its properties (``merge``) or as them (``replace``), on the caller's cursor
        and in its transaction. Answers ``(the properties written, adopted)``, adopted True when the row was a temporal
        edge's marked row (ADR-0009): its marker goes and it keeps none of its own properties. None when there is no
        such row. Stored qualifier text that is not a JSON object raises ValueError, as set_edge_weight refuses it: a
        merge over it would drop it without a word. The row's type marker is set after the update: the written leaves'
        overrides, and on a merge the kept leaves' own (spec 266)."""
        edges = self._t("rdf_edges")
        cursor.execute(
            f"SELECT %ID, qualifiers FROM {edges} WHERE s = ? AND p = ? AND o_id = ? "
            f"AND COALESCE(graph_id, '') = ?{self._ekey_guard(cursor)}",
            [source_id, predicate, target_id, graph or ""],
        )
        rows = [tuple(r) for r in cursor.fetchall() or ()]
        if not rows:
            return None
        row_id, stored = rows[0]
        try:
            own = json.loads(stored) if stored else {}
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{writer}: the qualifiers of {source_id} -[{predicate}]-> {target_id} are not JSON ({exc}); "
                f"on_exists={on_exists!r} wrote nothing"
            ) from exc
        if not isinstance(own, dict):
            raise ValueError(
                f"{writer}: the qualifiers of {source_id} -[{predicate}]-> {target_id} are not a JSON object; "
                f"on_exists={on_exists!r} wrote nothing"
            )
        adopted = own.get("temporal") is True
        new, marks = self._merged_leaves(cursor, row_id, {} if adopted or on_exists == "replace" else own, quals)
        cursor.execute(f"UPDATE {edges} SET qualifiers = ? WHERE %ID = ?", [_leaves_json(new, writer), row_id])
        self._set_row_marker(cursor, graph, source_id, predicate, target_id, marks)
        return new, adopted

    def _merged_leaves(self, cursor, row_id, own: Dict[str, Any], quals: Dict[str, Any]):
        """``(leaves, marks)`` of row ``row_id`` after ``quals`` are written over its leaves ``own`` (parsed from its
        JSON), in ``own``'s order with new keys after: the written leaves as ``typed_kinds.rel_write`` stores them, the
        others as they are, each kept leaf with the marker override it had (an unmarked one stays unmarked, so it reads
        as before the write). A None in ``quals`` removes the leaf."""
        written, marks = rel_write(quals)
        kept = {k: _cypher_json_number(v) for k, v in own.items() if k not in quals}
        merged = {**kept, **written}
        leaves = {k: merged[k] for k in {**own, **quals} if k in merged}
        carried = self._row_overrides(cursor, row_id, [k for k, v in kept.items() if _may_carry_marker(v)])
        return leaves, {**carried, **marks}

    def _row_overrides(self, cursor, row_id, leaves: List[str]) -> Dict[str, str]:
        """``{leaf: letter}`` of the row marker's overrides for ``leaves`` of row ``row_id``, read through
        ``CY_RPROP_T`` on the writer's cursor (its transaction's view). Nothing is read for no leaves."""
        out: Dict[str, str] = {}
        ekey = "ekey" if self._ekey_guard(cursor) else "''"
        for leaf in leaves:
            cursor.execute(
                f"SELECT {self._ivg_schema}.CY_RPROP_T(qualifiers, graph_id, s, p, o_id, {ekey}, ?) "
                f"FROM {self._t('rdf_edges')} WHERE %ID = ?",
                [leaf, row_id],
            )
            row = cursor.fetchone()
            mark = rel_marked_text(row[0] if row else None)
            if mark:
                out[leaf] = mark
        return out

    def _row_ekey(self, cursor, row_id) -> int:
        """The ekey of row ``row_id`` (0 before spec 234's column)."""
        if not self._ekey_guard(cursor):
            return 0
        cursor.execute(f"SELECT ekey FROM {self._t('rdf_edges')} WHERE %ID = ?", [row_id])
        row = cursor.fetchone()
        return int(row[0] or 0) if row else 0

    def _set_row_marker(self, cursor, graph, source_id, predicate, target_id, marks: Dict[str, str], ekey=0) -> None:
        """Set the type marker of the triple's row at ``ekey`` in ``graph`` to ``marks`` (``{leaf: letter}``), after its
        INSERT or UPDATE, on the writer's cursor and in its transaction (``CY_SET_QUAL_T``). No statement for no
        overrides: a new row has no marker, and an UPDATE's trigger has killed the old one."""
        if not marks:
            return
        if not self._ekey_guard(cursor):
            ekey = ""
        cursor.execute(
            f"SELECT {self._ivg_schema}.CY_SET_QUAL_T(?, ?, ?, ?, ?, ?)",
            [graph or "", source_id, predicate, target_id, str(ekey), json.dumps(marks)],
        )
        cursor.fetchone()

    def _update_existing_edge_txn(self, source_id, predicate, target_id, graph, quals, on_exists):
        """``_update_existing_edge`` in a transaction of its own (``create_edge`` after losing its insert race to
        another writer), with the hand-written ``^KG`` entry where the adjacency index does not keep it. A failure
        rolls the update back and raises GraphWriteError."""
        cursor = self.conn.cursor()
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            updated = self._update_existing_edge(cursor, source_id, predicate, target_id, graph, quals, on_exists)
            if updated is not None and not self._adjacency_indexed:
                self._iris_obj().classMethodVoid(
                    "Graph.KG.EdgeScan", "WriteAdjacency", source_id, predicate, target_id,
                    _adjacency_weight(updated[0]), graph_index_key(graph),
                )
            txn.commit()
        except Exception as e:
            txn.rollback()
            raise GraphWriteError("create_edge", e, "the update is rolled back") from e
        return updated

    def _bulk_edges_with_properties(self, cursor, edges, graph, on_exists) -> None:
        """``bulk_create_edges``'s rows for a batch with properties or an ``on_exists`` update, on the caller's cursor
        and in its transaction, edge by edge: the guarded insert ``create_edge`` makes (qualifiers included, ekey 0),
        then, for an edge that was there, the ``on_exists`` update, or with ``"skip"`` the adoption of a temporal
        edge's marked row (ADR-0009) with the edge's own properties."""
        edges_table = self._t("rdf_edges")
        guard = self._ekey_guard(cursor)
        insert_sql = (
            f"INSERT INTO {edges_table} (s, p, o_id, qualifiers, graph_id) SELECT ?, ?, ?, ?, ? "
            f"WHERE NOT EXISTS (SELECT 1 FROM {edges_table} WHERE s = ? AND p = ? AND o_id = ? "
            f"AND COALESCE(graph_id, '') = ?{guard})"
        )
        adopt_sql = (
            f"UPDATE {edges_table} SET qualifiers = ? WHERE s = ? AND p = ? AND o_id = ? "
            f"AND COALESCE(graph_id, '') = ? AND {_TEMPORAL_MARKED_ROW}"
        )
        for e in edges:
            s, p, o = e["source_id"], e["predicate"], e["target_id"]
            gid = e.get("graph", graph) or ""
            quals = _edge_properties("bulk_create_edges", e.get("weight"), e.get("qualifiers"))
            qual_json, marks = _typed_qualifiers(quals, "bulk_create_edges")
            cursor.execute(insert_sql, [s, p, o, qual_json, gid, s, p, o, gid])
            if cursor.rowcount:
                self._set_row_marker(cursor, gid, s, p, o, marks)
                continue
            if on_exists == "skip":
                cursor.execute(adopt_sql, [qual_json, s, p, o, gid])
                if cursor.rowcount:
                    self._set_row_marker(cursor, gid, s, p, o, marks)
            else:
                self._update_existing_edge(cursor, s, p, o, gid, quals, on_exists, writer="bulk_create_edges")

    def _ekey_guard(self, cursor) -> str:
        """The guarded edge insert's ekey term: the unique key is (s, p, o_id, graph_id, ekey) and a plain insert lands
        at ekey 0, so the guard compares ekey 0 too. Empty before spec 234's migration added the column. Checked once
        per engine; initialize_schema resets it."""
        cached = self.__dict__.get("_ekey_guard_cached")
        if cached is None:
            try:
                cursor.execute(
                    f"SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = '{self._ivg_schema}' "
                    "AND TABLE_NAME = 'rdf_edges' AND COLUMN_NAME = 'ekey'"
                )
                cached = " AND ekey = 0" if int(cursor.fetchone()[0]) else ""
            except Exception as ex:
                logger.debug("ekey probe failed (%s); guarding on the triple alone", ex)
                cached = ""
            self._ekey_guard_cached = cached
        return cached

    def _adopt_temporal_row(self, source_id, predicate, target_id, graph, qual_json, marks=None) -> bool:
        """ADR-0009: an explicit create of a triple whose only row is a temporal edge's marked row adopts it.

        The row's qualifiers become the explicit ones (with their type marker, ``marks``) and the temporal marker
        goes, so no temporal delete can remove the edge afterwards. False when the triple's row is not marked (a true
        duplicate); a failed read or update raises GraphWriteError (it used to answer False, which create_edge reported as a duplicate).
        """
        cursor = self.conn.cursor()
        try:
            cursor.execute(
                f"SELECT %ID, qualifiers FROM {self._t('rdf_edges')} WHERE s = ? AND p = ? AND o_id = ? "
                "AND COALESCE(graph_id, '') = COALESCE(?, '')",
                [source_id, predicate, target_id, graph or ""],
            )
            rows = [tuple(r) for r in cursor.fetchall()]
            if len(rows) != 1:
                return False
            row_id, quals = rows[0]
            try:
                parsed = json.loads(quals) if quals else {}
            except (TypeError, ValueError):
                return False
            if not (isinstance(parsed, dict) and parsed.get("temporal") is True):
                return False
            # The update and its type marker in IVG's transaction, nested in the caller's when it has one (4.6.4: a
            # conn.commit() here committed the caller's work, and conn.rollback() took it back)
            with write_txn(self.conn, self._ivg_schema, cursor):
                cursor.execute(f"UPDATE {self._t('rdf_edges')} SET qualifiers = ? WHERE %ID = ?", [qual_json, row_id])
                self._set_row_marker(cursor, graph, source_id, predicate, target_id, marks or {})
            return True
        except Exception as e:
            raise GraphWriteError("create_edge", e) from e

    def set_edge_weight(self, source: str, predicate: str, target: str, weight: float) -> bool:
        """Set the weight of an existing edge in the default graph; False when it has no row there.

        Used by weighted shortest-path / cost traversals.

        Args:
            source: Source node identifier.
            predicate: Relationship type.
            target: Target node identifier.
            weight: New edge weight.

        Every row of the triple (a multigraph triple has one per edge key) is updated in
        one transaction: all of them take the weight, or, on a failure, none does.

        Returns:
            True on success, False when the default graph has no row of the edge.

        Raises:
            GraphWriteError: IRIS refused an update; every row keeps its old weight (before
                4.6.0 this answered False, like a missing edge).
        """
        _ledger_check(self, "set_edge_weight")
        EdgeInput(source_id=source, predicate=predicate, target_id=target)
        # The weight lives in the row's qualifiers (FR-015). This used to write ^KG alone, so a rebuild lost it,
        # and on an edge with no row it created adjacency nothing stood behind.
        cursor = self.conn.cursor()
        kg_failed = False
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            # one transaction: outside it each UPDATE committed on its own, and a failure on a multigraph
            # triple's second row left the first at the new weight
            cursor.execute(
                f"SELECT %ID, qualifiers FROM {self._t('rdf_edges')} "
                "WHERE s = ? AND p = ? AND o_id = ? AND COALESCE(graph_id, '') = ''",
                [source, predicate, target],
            )
            rows = [tuple(r) for r in cursor.fetchall()]
            if not rows:
                txn.rollback()
                return False
            new_weight = _weight_value(weight)
            for row_id, qual_json in rows:
                # qualifier text that is not a JSON object is refused, not replaced: `{}` in its place dropped every
                # other key of the relationship without a word (4.6.0)
                try:
                    quals = json.loads(qual_json) if qual_json else {}
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"the qualifiers of {source} -[{predicate}]-> {target} are not JSON: {exc}") from exc
                if not isinstance(quals, dict):
                    raise ValueError(f"the qualifiers of {source} -[{predicate}]-> {target} are not a JSON object")
                # spec 266: the weight as a JSON number (NaN as "NAN", marked), the other leaves as they are with
                # the marker overrides they had
                leaves, marks = self._merged_leaves(cursor, row_id, quals, {"weight": new_weight})
                cursor.execute(
                    f"UPDATE {self._t('rdf_edges')} SET qualifiers = ? WHERE %ID = ?",
                    [_leaves_json(leaves, "set_edge_weight"), row_id],
                )
                if marks:  # a multigraph triple has a row per edge key, each with a marker of its own
                    ekey = self._row_ekey(cursor, row_id)
                    self._set_row_marker(cursor, "", source, predicate, target, marks, ekey=ekey)
                adjacency_weight = leaves["weight"]
            if not self._adjacency_indexed:
                # before the COMMIT, so a failure keeps the old weight in the rows (4.6.3: a WARNING, and True)
                kg_failed = True
                self._iris_obj().classMethodVoid(
                    "Graph.KG.EdgeScan", "WriteAdjacency", source, predicate, target, str(adjacency_weight)
                )
                kg_failed = False
            txn.commit()
        except Exception as e:
            txn.rollback()
            if kg_failed:
                raise GraphWriteError(
                    "set_edge_weight", e,
                    kg_adjacency_left("WriteAdjacency", e, "the rows are rolled back and keep their old weight"),
                ) from e
            # R203: False is the answer for an edge with no row; a refused update raises
            raise GraphWriteError("set_edge_weight", e) from e
        return True

    def delete_edge(
        self,
        source_id: str,
        predicate: str,
        target_id: str,
        graph: str = None,
        all_graphs: bool = False,
    ) -> bool:
        """Delete a structural edge from one graph; True also when no row matched.

        A delete IRIS refuses raises ``GraphWriteError`` and deletes nothing (it answered False
        before 4.6.0).
        Spec 214 FR-006: graph= scopes deletion to one graph (default: '' for default graph).
        Spec 214 FR-007: all_graphs=True restores pre-214 cross-graph deletion.
        Breaking change: default (no graph, all_graphs=False) deletes only the
        default-graph row (graph_id=''), not all rows matching (s, p, o_id).
        Callers that relied on cross-graph deletion must pass all_graphs=True.

        Raises:
            ValueError: if ``graph`` cannot be represented as a subscript
                (ADR-0003), before the row is touched.
        """
        _ledger_check(self, "delete_edge")
        # Derive before branching. The index key used to be built inline at the
        # ^KG call from a graph_id assigned only in the else branch below, so
        # all_graphs=True raised UnboundLocalError there. The call sits in a try
        # that logs and swallows, so every row left SQL and every ^KG entry
        # stayed: the exact drift verify_graph exists to catch, in the one path
        # that opts into touching every graph.
        graph_key = graph_index_key(graph)
        cursor = self.conn.cursor()
        kg_method = None  # set while the ^KG delete runs, so a failure there is named
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            # A transaction of its own: the driver's connection autocommits, so conn.rollback() took nothing back
            if all_graphs:
                cursor.execute(
                    f"DELETE FROM {self._t('rdf_edges')} WHERE s = ? AND p = ? AND o_id = ?",
                    [source_id, predicate, target_id],
                )
            else:
                # COALESCE both sides: graph_id is nullable and the default graph
                # has two spellings. create_edge writes '', but every INSERT that
                # omits the column — the bulk loaders, the map_sql_table bridge —
                # writes NULL. A predicate matching only one of them deletes half
                # the default graph and reports success.
                cursor.execute(
                    f"DELETE FROM {self._t('rdf_edges')} WHERE s = ? AND p = ? AND o_id = ? "
                    "AND COALESCE(graph_id, '') = COALESCE(?, '')",
                    [source_id, predicate, target_id, "" if graph_key == 0 else graph_key],
                )
            if not self._adjacency_indexed:  # with the index the row deletes remove the entries (spec 252)
                # Before the commit, so a failure keeps the rows (4.6.3: a WARNING after the commit, and True, with
                # ^KG still answering the deleted edge).
                kg_args = [source_id, predicate, target_id]
                if all_graphs:
                    # Every graph is not a key value, so it cannot be expressed by
                    # passing one. EdgeScan walks its own tree and delegates per edge.
                    kg_method = "DeleteAdjacencyAllGraphs"
                else:
                    kg_method = "DeleteAdjacency"
                    kg_args.append(graph_key)
                self._iris_obj().classMethodVoid("Graph.KG.EdgeScan", kg_method, *kg_args)
                kg_method = None
            txn.commit()
        except Exception as e:
            txn.rollback()
            if kg_method:
                raise GraphWriteError(
                    "delete_edge", e, kg_adjacency_left(kg_method, e, "the rows are rolled back, nothing deleted")
                ) from e
            # R203: answering False made a refused delete look like one that found nothing
            raise GraphWriteError("delete_edge", e) from e
        return True

    def list_graphs(self) -> List[str]:
        """The named graphs that have edges. The default graph is not one of them.

        Both spellings of the default graph are excluded. The predicate used to be
        ``graph_id IS NOT NULL``, which excluded only the NULL-spelled rows and
        returned '' for the rows create_edge wrote — so whether the default graph
        appeared in this list depended on which writer had produced its edges.
        """
        cursor = self.conn.cursor()
        cursor.execute(
            f"SELECT DISTINCT graph_id FROM {self._t('rdf_edges')} "
            "WHERE COALESCE(graph_id, '') <> '' ORDER BY graph_id"
        )
        return [row[0] for row in cursor.fetchall()]

    def erase_graph(self, graph: Optional[str] = None) -> int:
        """Remove one graph's content from every store that holds it, the graph's BM25 indexes included (4.7.2:
        each is emptied, counters at zero, ``k1``, ``b`` and the recorded graph kept, and it stays listed).
        ``^IVF``, ``^VecIdx`` and ``^PLAID`` are not cleaned, because their entries do not record which graph they
        were built from: rebuild them (User Guide, erasure).

        The single deletion path. ``drop_graph`` deleted rows from five tables and
        said so in its own comment — ``# BYPASS: SQL rows deleted without touching
        ^KG/^NKG; flag stale`` — leaving the structural adjacency answering
        traversals for a graph that no longer had a row, the whole temporal index
        untouched, and ``_nkg_dirty`` set so the inconsistency waited on a rebuild
        that might never run. ``restore_snapshot`` cleared a different list, and
        ``bulk_delete_adjacency`` produced the mirror-image drift.

        The work happens in ``Graph.KG.Eraser``, which owns its own transaction.
        That is not an implementation detail of this method: the Native API rides
        the same connection as the DBAPI cursor, so ``Kill`` and SQL ``DELETE``
        share one transaction context, but ``$TLevel`` is invisible from here.
        Splitting the transaction across the seam is what made a partial erasure
        possible (ADR-0004).

        The BM25 indexes built for the graph (``bm25_build(..., graph=...)``) are
        emptied with it: their postings and document records go, and the index keeps
        its name and parameters. ``delete_nodes_by_prefix`` and the other node
        deletions take the erased nodes' documents out of those indexes the same way.
        ``^IVF``, ``^VecIdx`` and ``^PLAID`` record no graph and are not touched.

        Args:
            graph: The graph to erase. ``None`` and ``""`` both mean the default
                graph, which is erased in both of its spellings — ``graph_id`` is
                nullable, so ``create_edge`` writes ``''`` while an INSERT omitting
                the column leaves NULL.

        Returns:
            The number of ``Graph_KG.nodes`` and ``Graph_KG.rdf_edges`` rows
            removed. ``0`` means nothing matched, which is not an error.

        Raises:
            ValueError: if ``graph`` cannot be represented as a subscript
                (ADR-0003), before anything is deleted.
            Exception: if any step fails, after the whole erase has rolled back.
                Erasure either completes or leaves the graph untouched; a partial
                erasure is a defect, not an outcome, so this raises rather than
                returning a count that looks like success.

        A graph ID is collision avoidance, not an authorisation boundary: it is
        supplied by the caller, so it cannot decide what that caller may read
        (FR-032).
        """
        _ledger_check(self, "erase_graph")
        canonical = validate_graph_name(graph)
        removed = int(
            self._iris_obj().classMethodValue("Graph.KG.Eraser", "EraseGraph", canonical)
        )
        # No _nkg_dirty. The Eraser drops ^NKG rather than flagging it, so there is
        # no deferred inconsistency left for a caller to remember to resolve.
        self._nkg_dirty = False
        # An erase takes this graph's routed tables and registry rows with it. A cached
        # route would outlive them and send the next write at a table that is gone,
        # which surfaces as a missing table rather than as a stale cache.
        self.invalidate_route_cache(canonical)
        # The Eraser kills ^IVG.GraphMode(graph) too; a cached "multi" would outlive it.
        getattr(self, "_graph_mode_forget", lambda *_: None)(canonical)
        return removed

    def delete_nodes_by_prefix(self, prefix: str, graph: Optional[str] = None) -> int:
        """Delete every node in one graph whose id starts with ``prefix``.

        Runs ``Graph.KG.Eraser.EraseNodes`` in one transaction. It takes the
        matching nodes' labels, props, documents and embeddings, their incident
        edges in that graph (both directions) with the edges' reifications and
        embeddings, and their ``^KG`` adjacency, props and labels. It bumps
        ``^KG("__version")`` so a cached Arno snapshot is noticed as stale, and
        drops ``^NKG`` when edges went and any erased node is interned in it. Nodes
        that were never interned have no edge in ``^NKG``, so erasing only those
        leaves it standing.

        Args:
            prefix: A non-empty id prefix, matched exactly (case-sensitive).
            graph: The graph to delete from; ``None`` and ``""`` are the default
                graph. The same id in another graph is untouched.

        Returns:
            The number of ``Graph_KG.nodes`` rows removed.

        Raises:
            ValueError: for an empty prefix (that is ``erase_graph``), or a graph
                name that cannot be a subscript.
        """
        _ledger_check(self, "delete_nodes_by_prefix")
        if not prefix:
            raise ValueError(
                "delete_nodes_by_prefix refuses an empty prefix, which would erase "
                "the whole graph; use erase_graph(graph) for that"
            )
        canonical = validate_graph_name(graph)
        removed = int(self._store.delete_nodes_by_prefix(prefix, graph=canonical))
        # EraseNodes drops ^NKG itself when it touched edges that ^NKG can hold; nothing is deferred.
        self._nkg_dirty = False
        return removed

    def erase_all(self) -> int:
        """Remove every graph's content, including the stores no per-graph erase reaches. Every BM25 index is
        emptied (4.7.2); ``^IVF``, ``^VecIdx`` and ``^PLAID`` are not cleaned: rebuild them.

        ``rdf_labels`` and ``rdf_props`` are keyed by node id alone, ``^NKG``
        interns identifiers with no graph dimension, ``^KG("labelset")`` is
        append-only by design, and ``^ArnoKG`` caches a whole-database snapshot.
        None can be split by graph — which is why they accumulate. "All" has no
        attribution problem, so this is the only operation that can empty them
        honestly.

        ``^IVG.Ledger("rec")`` survives: erasure removes content, not history
        (ADR-0004).

        Returns:
            The number of ``Graph_KG.nodes`` and ``Graph_KG.rdf_edges`` rows removed.
        """
        _ledger_check(self, "erase_all")
        removed = int(self._iris_obj().classMethodValue("Graph.KG.Eraser", "EraseAll"))
        self._nkg_dirty = False
        self.invalidate_route_cache()
        getattr(self, "_graph_mode_forget", lambda *_: None)()
        return removed

    def drop_graph(self, graph_id: str) -> int:
        """Deprecated name for :meth:`erase_graph`. Removed in the next major release.

        The name survives the change; the behaviour does not. Keeping the name is
        a compatibility decision, and keeping the old body would have meant two
        deletion paths again — which is the thing the Eraser exists to end.
        """
        return self.erase_graph(graph_id)

    def _check_nodes_written(self, cursor, writer: str, nodes: List[Dict[str, Any]]) -> None:
        """GraphWriteError naming a node, label or property row of ``nodes`` that is not in the tables (4.7.0 row 14:
        the driver's executemany skipped a refused row of several without raising)."""
        wanted_nodes, wanted_labels, wanted_props = [], [], []
        for n in nodes:
            if not n.get("id"):
                continue
            g = n.get("graph") or ""
            wanted_nodes.append((g, n["id"]))
            wanted_labels.extend((g, n["id"], label) for label in n.get("labels") or [])
            props = {"id": n["id"], **(n.get("properties") or {})}
            wanted_props.extend((g, n["id"], k) for k, v in props.items() if v is not None)
        for table, columns, wanted, what in (
            ("nodes", ("graph_id", "node_id"), wanted_nodes, "node"),
            ("rdf_labels", ("graph_id", "s", "label"), wanted_labels, "label"),
            ("rdf_props", ("graph_id", "s", "key"), wanted_props, "property"),
        ):
            missing = missing_rows(cursor, self._t(table), columns, wanted, self.conn)
            raise_if_missing(writer, missing, what)

    def _drop_orphaned_props(self, cursor, nodes: List[Dict[str, Any]]) -> None:
        """Delete the property rows of each of ``nodes`` whose ``nodes`` row is not there yet, in its graph: rows a
        node removed by SQL left (rdf_props has no foreign key on nodes). Run before the nodes are inserted, so a node
        the batch inserts holds what it is given, as create_node's does, and a node already there keeps its rows
        (the batch merges into it). One DELETE per graph and 250 ids: the statement binds each chunk twice, and IRIS
        refused to prepare it at 500 (4.7.0 gate: tests/unit/test_470_orphan_props_chunks.py)."""
        by_graph: Dict[str, Dict[str, None]] = {}
        for n in nodes:
            if n.get("id"):
                by_graph.setdefault(n.get("graph") or "", {})[n["id"]] = None
        scoped = getattr(self, "_nodes_has_graph_id", True) and getattr(self, "_children_have_graph_id", True)
        props, node_table = self._t("rdf_props"), self._t("nodes")
        step = _DELETE_LOOKUP_CHUNK // 2
        for graph_id, id_set in by_graph.items():
            ids = list(id_set)
            for i in range(0, len(ids), step):
                chunk = ids[i : i + step]
                marks = ", ".join("?" * len(chunk))
                if scoped:
                    cursor.execute(
                        f"DELETE FROM {props} WHERE COALESCE(graph_id, '') = COALESCE(?, '') AND s IN ({marks}) AND s NOT IN "
                        f"(SELECT node_id FROM {node_table} WHERE COALESCE(graph_id, '') = COALESCE(?, '') AND node_id IN ({marks}))",
                        [graph_id, *chunk, graph_id, *chunk],
                    )
                else:  # a pre-227 schema: a node of that id in any graph keeps the rows
                    cursor.execute(
                        f"DELETE FROM {props} WHERE s IN ({marks}) AND s NOT IN "
                        f"(SELECT node_id FROM {node_table} WHERE node_id IN ({marks}))",
                        [*chunk, *chunk],
                    )

    def bulk_create_nodes(
        self,
        nodes: List[Dict[str, Any]],
        disable_indexes: bool = True,
        graph: Optional[str] = None,
    ) -> List[str]:
        """
        Insert many nodes, each a dict with ``id`` and optionally ``labels``, ``properties`` and
        ``graph``; returns the IDs of the nodes, including any that already existed: such a node is merged into, gaining
        the labels and properties it lacks and keeping the values it has. Another shape raises ``ValueError`` before
        anything is written.

        Each node goes to its own ``graph`` key, else to ``graph`` (None is the default graph), as
        ``bulk_create_edges`` does (4.6.0 R050: ``graph=`` raised ``TypeError``), with an ``id`` property
        (as ``create_node`` writes); a label or property the node already has is kept, not
        overwritten (``store_node`` replaces properties). A node that is not a dict, has no
        ``id``, or has a key other than ``id``, ``labels``, ``properties`` and ``graph`` raises
        ``ValueError`` naming it, before anything is written (4.6.0; it was skipped). With the classes deployed
        (``initialize_schema``) a batch with no ``graph`` keys goes to the server loader,
        otherwise to batch SQL; both write the same rows. Batches of 500 or more on the SQL
        path disable and rebuild the indexes (``disable_indexes``). Raises on a failed SQL
        batch, after rolling back.

        Args:
            nodes: List of node dicts, each with:
                - id: Node ID (required)
                - labels: List of labels (optional)
                - properties: Dict of properties (optional)
                - graph: Named graph (optional; absent is ``graph``)
            disable_indexes: Drop indexes before load, rebuild after (default True)
            graph: The graph of every node without a ``graph`` key (None: the default graph)

        Returns:
            The IDs of the nodes with an ``id``, in the order given, including any that already
            existed. A node whose ``id`` already exists in its graph is merged, not replaced: it
            gains the labels it lacked and the properties it lacked, keeps the value of every
            property it has, and its ID is returned all the same. A node the call inserts holds the
            properties it is given: property rows of its id in its graph that a node removed by SQL
            left go first, as create_node's do (4.7.0 gate).

        Raises:
            ValueError: an id over 256 characters, or a label or property key over 128, naming the node, before
                anything is written (4.7.0: IRIS refused the row and the driver's executemany skipped it, so the
                call returned every id with the label missing).
        """
        _ledger_check(self, "bulk_create_nodes")
        if not nodes:
            return []
        _check_create_nodes(nodes)
        if graph:
            graph = validate_graph_name(graph)
            nodes = [n if "graph" in n else {**n, "graph": graph} for n in nodes]

        # Index drop/rebuild (disable_indexes) calls DDL via cursor. On IRIS, DDL after
        # a createIRIS() native API call on the same connection corrupts parameter binding
        # state. Skip for small batches where the overhead is not justified anyway.
        _DISABLE_IDX_THRESHOLD = 500
        if disable_indexes and len(nodes) < _DISABLE_IDX_THRESHOLD:
            disable_indexes = False

        # Only capabilities already set (initialize_schema(), or a caller) send nodes to
        # the server loader; this does not detect them. BulkIngestNodesSQL writes every
        # property through the iFind index: ~40 nodes/s on SNB data, against ~1.6K/s on
        # the path below, which disables the indexes around the batch. A fresh engine
        # keeps loading nodes the way it always has.
        # The server loader writes the default graph only, so a batch naming another graph goes
        # the SQL way, which writes each node's `graph` (R089: it landed in the default graph).
        if self._known_capabilities.objectscript_deployed and not any(
            n.get("graph") for n in nodes
        ):
            txn = write_txn(self.conn, self._ivg_schema)
            try:
                import json as _json

                from iris_vector_graph.schema import _call_classmethod_large

                # Inside a caller's transaction the loader runs on the cursor's own server process, where that
                # transaction is (the engine's Native API connection may be another one)
                iris_obj = txn.native() if txn.joined else self._iris_obj()
                # Serialised here, as the SQL path below does: the class method used
                # to JSON-quote strings itself, so `name` read back as '"Olaparib"'.
                # The `id` property is stored, as the SQL path and create_node store it (R089).
                # 4.6.4: each value as create_node binds it (`prop_value`), so a number is stored as the number and
                # reads back as one; it was its text. JSON cannot tell 2.0 from 2, so a float is sent as its repr and
                # named in `doubles`, which the class stores as a $DOUBLE (what a Cypher write of a float stores).
                typed = self._typed_writes()  # spec 266: the class marks the rows it inserts (_server_loader_node)
                # FR-026: in a typed namespace the twin runs the 4.8.0 loader and marks the rows it inserted
                loader = (("Graph.KG.TypedNodeWrite", "BulkIngestNodesSQLT") if typed
                          else ("Graph.KG.EdgeScan", "BulkIngestNodesSQL"))
                normalized = [_server_loader_node(n, typed) for n in nodes if n.get("id")]
                created = []
                for i in range(0, len(normalized), _BULK_CHUNK_SIZE):
                    chunk = normalized[i : i + _BULK_CHUNK_SIZE]
                    count = int(
                        _call_classmethod_large(
                            iris_obj,
                            *loader,
                            _json.dumps(chunk),
                        )
                    )
                    # The loader writes every node of the chunk or raises (and rolls back).
                    if count != len(chunk):
                        raise RuntimeError(
                            f"BulkIngestNodesSQL wrote {count} of {len(chunk)} nodes"
                        )
                    created.extend(c["id"] for c in chunk)
                # 4.7.0 row 14: as the batch path checks (a refused label was skipped there too)
                self._check_nodes_written(txn.cursor, "bulk_create_nodes", nodes)
                txn.commit()
                self._tune_after_write("bulk_create_nodes", txn, iris_obj)
                return created
            except Exception as e:
                txn.rollback()
                logger.warning("BulkIngestNodesSQL failed (%s), falling back to SQL path", e)

        cursor = self.conn.cursor()
        created_ids = []
        txn = write_txn(self.conn, self._ivg_schema, cursor)
        if disable_indexes and txn.joined:
            # DROP INDEX is DDL: not inside the caller's transaction (4.6.4)
            disable_indexes = False

        try:
            # 1. Pre-load setup
            if disable_indexes:
                # DDL outside IVG's own transaction, which opens again after it
                txn.commit()
                GraphSchema.disable_indexes(cursor, schema=self._ivg_schema)
                txn = write_txn(self.conn, self._ivg_schema, cursor)

            # 2. SQL templates (using %NOINDEX for speed)
            # Use graph-aware template only when the schema has the graph_id column.
            _graph_col = getattr(self, "_nodes_has_graph_id", True)
            node_sql = self._bulk_sql(
                "nodes_with_graph" if _graph_col else "nodes"
            )
            # Spec 227 (FR-034): the children carry the graph too, probed
            # separately because a 214-era schema has graph_id on `nodes` and not
            # on rdf_labels / rdf_props, where naming it is SQLCODE -29.
            _children_scoped = getattr(self, "_children_have_graph_id", True)
            label_sql = self._bulk_sql(
                "rdf_labels_with_graph" if _children_scoped else "rdf_labels"
            )
            # spec 266: in a typed namespace each value marks itself as the row goes in (typed_writes)
            typed = _children_scoped and self._typed_writes()
            prop_sql = self._bulk_sql(
                ("rdf_props_with_graph_typed" if typed else "rdf_props_with_graph") if _children_scoped else "rdf_props"
            )

            # 3. Collect and prepare data
            all_labels = []
            all_props = []
            valid_nodes = []

            for node in nodes:
                node_id = node.get("id")
                if not node_id:
                    continue

                created_ids.append(node_id)
                # The requested graph goes in the column, not in a `__graph`
                # property (spec 227 FR-034; spec 214 FR-019 replaced the
                # pseudo-property and schema.py:614 deletes every row of it, so a
                # graph claimed that way disappears on the next upgrade).
                node_graph = node.get("graph") or ""
                # params depend on template: nodes_with_graph needs
                # [node_id, graph_id, node_id, graph_id] — its guard names the graph
                # too; plain nodes needs [node_id, node_id]
                if _graph_col:
                    valid_nodes.append([node_id, node_graph, node_id, node_graph])
                else:
                    valid_nodes.append([node_id, node_id])

                for label in node.get("labels", []):
                    if _children_scoped:
                        # params: [graph_id, s, label, graph_id, s, label]
                        all_labels.append((node_graph, node_id, label, node_graph, node_id, label))
                    else:
                        # params: [s, label, s, label]
                        all_labels.append((node_id, label, node_id, label))

                # a copy: the `id` added below went into the caller's own dict (4.7.0; create_node copies too)
                props = dict(node.get("properties") or {})
                if "id" not in props:
                    props["id"] = node_id

                for k, v in props.items():
                    if v is None:
                        continue
                    val_str = prop_value(v)  # 4.6.4: a number as the number, as create_node binds it
                    if _children_scoped:
                        # params: [graph_id, s, key, val, graph_id, s, key], val as typed_writes.val_params has it
                        all_props.append(
                            (node_graph, node_id, k, *val_params(typed, node_graph, node_id, k, v, val_str),
                             node_graph, node_id, k)
                        )
                    else:
                        # params: [s, key, val, s, key]
                        all_props.append((node_id, k, val_str, node_id, k))

            # 4. Batch Execution (Transactional phases for FK safety)
            # Phase 0 (4.7.0 gate): a node this batch inserts replaces the property rows a removed node of its id left
            self._drop_orphaned_props(cursor, nodes)
            # Phase 1: Nodes
            cursor.executemany(node_sql, valid_nodes)

            # Phase 2: Labels
            if all_labels:
                cursor.executemany(label_sql, all_labels)

            # Phase 3: Properties
            if all_props:
                cursor.executemany(prop_sql, all_props)

            # 4.7.0 row 14: every row the batch should have left, read back (the guarded INSERTs write nothing for a
            # row already there, so their counts cannot tell a refusal from a duplicate)
            if _graph_col and _children_scoped:
                self._check_nodes_written(cursor, "bulk_create_nodes", nodes)

            # One transaction (4.6.4): the nodes were committed before their labels, so a failed label left them
            txn.commit()

        except Exception as e:
            txn.rollback()
            logger.error(f"Bulk load failed: {e}")
            raise
        finally:
            if disable_indexes:
                _rebuild_after_load(cursor, self._ivg_schema, "bulk_create_nodes")
                self.conn.commit()
        # after the rebuild: statistics taken while the indexes were dropped would know nothing of them
        self._tune_after_write("bulk_create_nodes", txn)
        return created_ids

    def _tune_after_write(self, who: str, txn: WriteTxn, iris_obj=None) -> Optional[dict]:
        """4.8.0: once a write has committed, have the server tune the graph tables it grew past the size their
        statistics were taken at (Graph.KG.TableTune; a ledger commit does it server-side). Not inside the caller's
        transaction (a tune waits for a write outside one), not inside bulk_load_session (which tunes when it
        ends), and not where the classes are not known to be deployed. A failure is logged, never raised: the write
        has committed."""
        if txn.joined or getattr(self, "_in_bulk_load", False):
            return None
        if not self._known_capabilities.objectscript_deployed:
            return None
        from iris_vector_graph import table_tune

        if iris_obj is None:
            try:
                iris_obj = self._iris_obj()
            except Exception as exc:
                logger.warning("%s: no Native API connection to check %s's table statistics (%s). The write "
                               "committed", who, self._ivg_schema, exc)
                return None
        return table_tune.after_write(iris_obj, self._ivg_schema, who)

    def bulk_create_edges(
        self,
        edges: List[Dict[str, Any]],
        disable_indexes: bool = True,
        graph: Optional[str] = None,
        auto_sync: bool = True,
        auto_rebuild_kg: bool = None,
        on_exists: str = "skip",
    ) -> int:
        """Insert many edges, each a dict with ``source_id``, ``predicate``, ``target_id`` and
        optionally ``graph``, ``weight`` and ``qualifiers``. Another shape raises ``ValueError``
        before anything is written.

        Each edge goes to its own ``graph`` key, else to ``graph`` (None is the default graph);
        missing endpoint nodes are created in that graph first, each with its ``id`` property (4.8.0),
        and an edge already present is not duplicated. ``weight`` and ``qualifiers`` are the edge's
        properties, stored as ``create_edge`` stores them (4.9.0). Those six keys are the only ones:
        an edge that is not a dict, lacks one of the three, has another key, qualifiers that are
        not a dict, a weight that is not a finite number or a NaN or infinity qualifier raises
        ``ValueError`` naming it, before anything is written (4.6.0; it was skipped, or the key
        dropped).

        ``on_exists`` is ``create_edge``'s, for each edge that is already there: ``"skip"`` (the
        default) leaves it as it is, ``"merge"`` and ``"replace"`` write the edge's ``weight`` and
        ``qualifiers`` into its row at edge key 0 in that graph. An edge given twice in one batch
        is written once, and with ``"merge"`` its second properties go over its first.

        One transaction, rolled back and re-raised on error: a failure part-way through leaves
        none of the batch's edges, endpoint nodes or updates. Batches of 500 or more disable and
        rebuild the indexes (``disable_indexes``); ``auto_sync`` runs ``sync`` afterwards, except
        inside ``bulk_load_session``. Returns the number of edges in the batch, including those
        that already existed.
        """
        _ledger_check(self, "bulk_create_edges")
        _check_on_exists("bulk_create_edges", on_exists)
        if auto_rebuild_kg is not None:
            warnings.warn(
                "auto_rebuild_kg= is deprecated. Use auto_sync= instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            auto_sync = auto_rebuild_kg

        if (
            len(edges) > 250_000
            and disable_indexes
            and not getattr(self, "_large_load_hinted", False)
        ):
            self._large_load_hinted = True
            logger.info(
                "bulk_create_edges called with %d edges and per-call index rebuild "
                "(disable_indexes=True). For multi-million-edge loads use "
                "engine.bulk_load_session() — it disables/rebuilds indexes once and "
                "syncs once, avoiding O(table-size) per-batch rebuilds.",
                len(edges),
            )

        if not edges:
            return 0
        _check_create_edges(edges)

        # Same guard as bulk_create_nodes: DDL after createIRIS() on the same connection
        # permanently corrupts IRIS driver parameter binding state. Skip for small batches.
        _DISABLE_IDX_THRESHOLD = 500
        if disable_indexes and len(edges) < _DISABLE_IDX_THRESHOLD:
            disable_indexes = False

        cursor = self.conn.cursor()
        txn = write_txn(self.conn, self._ivg_schema, cursor)
        if disable_indexes and txn.joined:
            # DROP INDEX is DDL: not inside the caller's transaction (4.6.4)
            disable_indexes = False
        try:
            if disable_indexes:
                # DDL outside IVG's own transaction, which opens again after it
                txn.commit()
                GraphSchema.disable_indexes(cursor, schema=self._ivg_schema)
                txn = write_txn(self.conn, self._ivg_schema, cursor)

            edge_sql = self._bulk_sql("rdf_edges")
            edge_params = []
            has_graph = graph is not None or any(e.get("graph") for e in edges)
            # 4.9.0: an edge with properties, or a batch that updates the edges that are there, goes edge by edge
            with_props = on_exists != "skip" or any("weight" in e or "qualifiers" in e for e in edges)
            # Before any edge row: the composite foreign keys need the endpoints in
            # the edge's own graph (see _ensure_edge_endpoints). A batch names each
            # endpoint many times, so the helper's de-duplication does the work here.
            self._ensure_edge_endpoints(
                cursor,
                (
                    (e.get("graph", graph), e[key])
                    for e in edges
                    if all(k in e for k in ("source_id", "predicate", "target_id"))
                    for key in ("source_id", "target_id")
                ),
            )
            if with_props:
                self._bulk_edges_with_properties(cursor, edges, graph, on_exists)
                edge_params = edges
            elif has_graph:
                graph_sql = self._bulk_sql("rdf_edges_with_graph")
                plain_sql = self._bulk_sql("rdf_edges")
                for e in edges:
                    if all(k in e for k in ("source_id", "predicate", "target_id")):
                        s, p, o = e["source_id"], e["predicate"], e["target_id"]
                        g = e.get("graph", graph)
                        if g is not None:
                            # One graph parameter, not two: the guard coalesces both
                            # sides rather than spelling the NULL case separately
                            # (spec 230, FR-005).
                            row = [s, p, o, g, s, p, o, g]
                            edge_params.append(row)
                            cursor.execute(graph_sql, row)
                        else:
                            # Counted as well as written. This branch used to execute
                            # the row and skip the append, so a batch mixing named and
                            # default-graph edges reported fewer edges than it wrote.
                            row = [s, p, o, s, p, o]
                            edge_params.append(row)
                            cursor.execute(plain_sql, row)
            else:
                for e in edges:
                    if all(k in e for k in ("source_id", "predicate", "target_id")):
                        s, p, o = e["source_id"], e["predicate"], e["target_id"]
                        edge_params.append([s, p, o, s, p, o])
                cursor.executemany(edge_sql, edge_params)

            # 4.7.0 row 14: every edge read back; the guarded INSERT's count cannot tell a refusal from a duplicate,
            # and the driver's executemany skips a refused row of several without raising
            wanted_edges = [
                (e.get("graph", graph) or "", e["source_id"], e["predicate"], e["target_id"]) for e in edges
            ]
            missing = missing_rows(
                cursor, self._t("rdf_edges"), ("graph_id", "s", "p", "o_id"), wanted_edges, self.conn
            )
            raise_if_missing("bulk_create_edges", missing, "edge")

            # ADR-0009 / spec 254 FR-002: an explicit write of a triple whose row a temporal edge
            # asserted adopts that row, as create_edge does, so purging the triple's timestamps
            # cannot remove it. The inserts above skip an existing row and leave its marker.
            adopt = [
                [e["source_id"], e["predicate"], e["target_id"], e.get("graph", graph) or ""]
                for e in edges
                if all(k in e for k in ("source_id", "predicate", "target_id"))
            ]
            if adopt and not with_props:  # the edge-by-edge path adopts as it goes, with each edge's properties
                cursor.executemany(rewrite_schema_text(_ADOPT_TEMPORAL_ROW_SQL, self._ivg_schema), adopt)

            txn.commit()
            return len(edge_params)
        except Exception as e:
            txn.rollback()
            logger.error(f"Bulk edge load failed: {e}")
            raise
        finally:
            if disable_indexes:
                _rebuild_after_load(cursor, self._ivg_schema, "bulk_create_edges")
                self.conn.commit()
            if auto_sync:
                if getattr(self, "_in_bulk_load", False):
                    logger.debug("auto_sync suppressed inside bulk_load_session")
                else:
                    self.sync()

    def bulk_ingest_edges(
        self,
        edges: List[Dict[str, Any]],
        predicate: str = "KNOWS",
        auto_sync: bool = True,
    ) -> int:
        """Insert many edges into the default graph and index them in ``^KG``, each a ``(source,
        target[, predicate])`` tuple or a dict with ``source_id``, ``predicate``, ``target_id`` (or
        ``s``/``p``/``o``). Another shape raises ``ValueError`` before anything is written.

        An edge is a ``(source, target)`` or ``(source, target, predicate)`` tuple, or a dict
        with ``source_id``/``s``/``source``, ``target_id``/``o``/``target`` and optionally
        ``predicate``/``p`` (the shape ``bulk_create_edges`` takes is one of these);
        ``predicate`` is the default. Any other shape, an empty source or target, a dict key
        outside that list (it stores no weight or qualifiers) or a ``graph`` key raises
        ``ValueError`` naming the edge, before anything is written. Runs server-side
        (``Graph.KG.EdgeScan.BulkIngestEdgesSQL``) when the classes are deployed, else row by
        row in SQL; duplicates are skipped. ``auto_sync`` runs ``sync`` afterwards. Returns
        the number of edges written.
        """
        _ledger_check(self, "bulk_ingest_edges")
        if not edges:
            return 0
        import json as _json

        # Every edge is checked before anything is written (R213).
        normalized = [_ingest_edge_triple(i, e, predicate) for i, e in enumerate(edges)]

        if self.capabilities.objectscript_deployed:
            txn = write_txn(self.conn, self._ivg_schema)
            try:
                from iris_vector_graph.schema import _call_classmethod_large

                # Inside a caller's transaction the loader runs on the cursor's own server process (see
                # bulk_create_nodes)
                iris_obj = txn.native() if txn.joined else self._iris_obj()
                # spec 266 US1 (route N5, FR-026): in a typed namespace the twin runs the 4.8.0 loader and marks the
                # id rows of the endpoints it registered
                loader = (("Graph.KG.TypedNodeWrite", "BulkIngestEdgesSQLT") if self._typed_writes()
                          else ("Graph.KG.EdgeScan", "BulkIngestEdgesSQL"))
                n = 0
                for i in range(0, len(normalized), _BULK_CHUNK_SIZE):
                    chunk = normalized[i : i + _BULK_CHUNK_SIZE]
                    n += int(
                        _call_classmethod_large(
                            iris_obj,
                            *loader,
                            _json.dumps(chunk),
                            predicate,
                        )
                    )
                self._nkg_dirty = True
                txn.commit()
            except Exception as e:
                txn.rollback()
                logger.warning("BulkIngestEdgesSQL failed (%s), falling back to SQL path", e)
            else:
                # Outside the try: a failed sync() raises (R135) rather than sending the edges down the SQL path again.
                if auto_sync:
                    self.sync()
                return n

        cursor = self.conn.cursor()
        n = 0
        err_lower = lambda ex: ("unique" in str(ex).lower() or "-119" in str(ex))
        # One transaction, so a failure takes the endpoint and edge rows back: the driver's connection autocommits,
        # and the conn.rollback() this path made before raising took nothing back (4.6.3).
        txn = write_txn(self.conn, self._ivg_schema, cursor)
        try:
            # This path writes the default graph only, so that is where the endpoints go.
            self._ensure_edge_endpoints(
                cursor, ((None, e[k]) for e in normalized for k in ("s", "o"))
            )
        except Exception as ex:
            txn.rollback()
            raise GraphWriteError("bulk_ingest_edges", ex) from ex
        for edge in normalized:
            s, p, o = edge["s"], edge["p"], edge["o"]
            try:
                # guarded: a refused duplicate costs a journaled rollback (~30 ms), a guarded one a probe
                cursor.execute(
                    f"INSERT INTO {self._ivg_schema}.rdf_edges (s, p, o_id, graph_id) SELECT ?, ?, ?, '' WHERE NOT EXISTS "
                    f"(SELECT 1 FROM {self._ivg_schema}.rdf_edges WHERE s = ? AND p = ? AND o_id = ? AND COALESCE(graph_id, '') = ''"
                    f"{self._ekey_guard(cursor)})",
                    [s, p, o, s, p, o],
                )
                if not cursor.rowcount:
                    continue  # duplicate edge — skip silently
            except Exception as ex:
                if err_lower(ex):
                    continue  # duplicate edge (a concurrent writer) — skip silently
                # 4.6.0 R276: any other refusal fell through, wrote ^KG for the row that was not there, and
                # counted it.
                txn.rollback()
                raise GraphWriteError("bulk_ingest_edges", ex, left=_ingest_left(self, n)) from ex
            if not self._adjacency_indexed:  # with the index the row wrote ^KG (spec 252)
                try:
                    self._iris_obj().classMethodVoid(
                        "Graph.KG.EdgeScan", "WriteAdjacency", s, p, o, "1.0"
                    )
                except Exception as ex:
                    # A failure left ^KG without the edge, and was passed over (4.6.0 R276). 4.6.3: so was a class
                    # that is not there, read as "no ^KG to keep"; that is a half-finished setup, whose ^KG reads
                    # then missed the edges.
                    txn.rollback()
                    left = kg_adjacency_left("WriteAdjacency", ex, _ingest_left(self, n))
                    raise GraphWriteError("bulk_ingest_edges", ex, left=left) from ex
            n += 1
        try:
            txn.commit()
        except Exception as ex:
            txn.rollback()
            raise GraphWriteError("bulk_ingest_edges", ex, left=_ingest_left(self, n)) from ex
        self._nkg_dirty = True
        if auto_sync:
            self.sync()
        return n

    def _graphs_holding(self, node_ids: List[str]) -> Dict[str, List[str]]:
        """``{canonical graph: ids}`` for each graph with a node or edge row naming one of ``node_ids``."""
        held: Dict[str, set] = {}
        cursor = self.conn.cursor()
        try:
            for i in range(0, len(node_ids), _DELETE_LOOKUP_CHUNK):
                chunk = node_ids[i : i + _DELETE_LOOKUP_CHUNK]
                ph = ",".join("?" * len(chunk))
                # %EXACT: graph_id and the id columns come back in collation form otherwise.
                for table, col in (("nodes", "node_id"), ("rdf_edges", "s"), ("rdf_edges", "o_id")):
                    cursor.execute(
                        f"SELECT DISTINCT %EXACT(COALESCE(graph_id, '')), %EXACT({col}) "
                        f"FROM {self._t(table)} WHERE {col} IN ({ph})",
                        chunk,
                    )
                    for g, nid in cursor.fetchall():
                        held.setdefault(validate_graph_name(g), set()).add(nid)
        finally:
            cursor.close()
        return {g: [n for n in node_ids if n in ids] for g, ids in sorted(held.items())}

    def _reifiers_of(self, node_ids: List[str], graph: str) -> List[str]:
        """Reifier ids of the edges in ``graph`` incident to ``node_ids``."""
        found: Dict[str, None] = {}
        cursor = self.conn.cursor()
        try:
            for i in range(0, len(node_ids), _DELETE_LOOKUP_CHUNK):
                chunk = node_ids[i : i + _DELETE_LOOKUP_CHUNK]
                ph = ",".join("?" * len(chunk))
                for col in ("s", "o_id"):
                    cursor.execute(
                        f"SELECT %EXACT(reifier_id) FROM {self._t('rdf_reifications')} "
                        f"WHERE edge_id IN (SELECT edge_id FROM {self._t('rdf_edges')} "
                        f"WHERE COALESCE(graph_id, '') = ? AND {col} IN ({ph}))",
                        [graph, *chunk],
                    )
                    for (reifier_id,) in cursor.fetchall():
                        found[reifier_id] = None
        finally:
            cursor.close()
        return list(found)

    def _delete_in_scope(self, node_ids: List[str], graph: str, operation: str = "delete_node") -> int:
        """Delete ``node_ids`` from ``graph``, then the reifiers of their edges.

        A reifier names exactly one edge (``pk_reifications``), so it is dead once
        that edge is; the Eraser removes the ``rdf_reifications`` row, not the node.
        The reifiers go after, in each graph holding them, and are not counted.
        A failure raises ``GraphWriteError`` for ``operation``.
        """
        try:
            reifiers = [r for r in self._reifiers_of(node_ids, graph) if r not in node_ids]
            deleted = _deleted_count(self._store.delete_nodes(node_ids, graph=graph))
        except (IVGError, ValueError):
            raise
        except Exception as e:
            # 4.6.3: the driver's error (SQLCODE -99) or a plain RuntimeError (-415) came through as it was
            raise GraphWriteError(operation, e) from e
        if reifiers:
            try:
                for scope, ids in self._graphs_holding(reifiers).items():
                    self._store.delete_nodes(ids, graph=scope)
            except Exception as e:
                what = "nodes are" if len(node_ids) > 1 else "node is"
                left = f"the {what} deleted; the reifier nodes of its edges ({len(reifiers)}) are not"
                raise GraphWriteError(operation, e, left) from e
        return deleted

    def _delete_scopes(self, node_ids: List[str], graph: Any) -> Dict[str, List[str]]:
        """``{graph: ids}`` to delete. ``graph`` omitted: the one graph holding each id; an id two or more graphs hold
        raises ``ValueError`` before anything is deleted (4.6.0, #112: it was deleted from every one of them)."""
        if graph is not _EVERY_GRAPH:
            return {validate_graph_name(graph): node_ids}
        held = self._graphs_holding(node_ids)
        holders: Dict[str, List[str]] = {}
        for g, ids in held.items():
            for nid in ids:
                holders.setdefault(nid, []).append(g)
        shared = {nid: gs for nid, gs in holders.items() if len(gs) > 1}
        if shared:
            def named(g: str) -> str:
                return "'' (the default graph)" if g == "" else repr(g)

            listed = "; ".join(
                f"{nid!r} in {', '.join(named(g) for g in gs)}" for nid, gs in list(shared.items())[:10]
            )
            more = f" (and {len(shared) - 10} more)" if len(shared) > 10 else ""
            raise ValueError(
                f"{len(shared)} node id(s) are held by more than one graph, so nothing was deleted: {listed}{more}. "
                "Pass graph=None for the default graph or graph='<name>' for a named one."
            )
        return held

    def delete_node(self, node_id: str, graph: Any = _EVERY_GRAPH) -> bool:
        """Delete one node with its labels, props, documents, vectors and incident edges,
        and the reifier nodes of those edges.

        Each graph's delete is one ``Graph.KG.Eraser.EraseNodeIds`` transaction
        (via ``store.delete_nodes``), which reaches every vector table the graph
        routes to, the edges' reifications and embeddings, and ``^KG``. 4.1.0 ran
        its own statements instead: it missed a named graph's ``kg_emb_<hash>``
        table, whose foreign key then failed the node-row delete after the labels,
        props and edges had already been committed, and reported that as ``False``.

        Args:
            node_id: The node to delete.
            graph: The graph to delete it from; ``None`` and ``""`` are the default
                graph. Omitted, the graph holding ``node_id`` (a node or edge row
                naming it); before 4.6.0 it was every graph holding it, FHIR graphs
                included.

        Returns:
            True when a node row was removed, False when there was none.

        Raises:
            ValueError: for a graph name that cannot be a subscript, or, with
                ``graph`` omitted, when more than one graph holds ``node_id`` (the
                message names them); before anything is deleted.
            GraphWriteError: when IRIS refuses the lookup or the delete (SQLCODE -99 for a
                user without the privilege, -415 for an id too long for the index); the
                message says what, if anything, was deleted, and the driver's error is
                ``__cause__`` (before 4.6.3 the driver's error or a plain RuntimeError).
        """
        _ledger_check(self, "delete_node")
        deleted = 0
        try:
            scopes = self._delete_scopes([node_id], graph)
        except (IVGError, ValueError):
            raise
        except Exception as e:
            raise GraphWriteError("delete_node", e) from e
        for scope in scopes:
            deleted += self._delete_in_scope([node_id], scope)
        # The Eraser drops ^NKG itself when edges ^NKG can hold went; nothing is deferred.
        return deleted > 0

    def bulk_delete_nodes(
        self, node_ids: List[str], batch_size: int = None, graph: Any = _EVERY_GRAPH
    ) -> "DeleteResult":
        """Delete many nodes; ``graph`` as for :meth:`delete_node`. With ``graph``
        omitted, each id goes from the one graph holding it, and an id that more
        than one graph holds raises ``ValueError`` before any id is deleted.

        Each ``batch_size`` batch in each graph is one transaction. A batch that
        fails deleted nothing, is logged, and counts its ids in ``failed``; the
        other batches still run.
        """
        _ledger_check(self, "bulk_delete_nodes")
        ids = list(dict.fromkeys(str(n) for n in node_ids or [] if n is not None and str(n) != ""))
        if not ids:
            return DeleteResult(0, 0)
        size = batch_size if batch_size is not None else _batch_size_for(ids)
        deleted = 0
        failed = 0
        for scope, scoped_ids in self._delete_scopes(ids, graph).items():
            for i in range(0, len(scoped_ids), size):
                batch = scoped_ids[i : i + size]
                try:
                    deleted += self._delete_in_scope(batch, scope, "bulk_delete_nodes")
                except Exception as e:
                    logger.warning(
                        "bulk_delete_nodes: batch of %d in graph %r rolled back: %s",
                        len(batch), scope, e,
                    )
                    failed += len(batch)
        return DeleteResult(deleted, failed)

    def bulk_delete_adjacency(self, node_ids: List[str]) -> int:
        """Deprecated: deletes every edge row with one of ``node_ids`` as source or target.

        Every graph is covered. It used to remove only the adjacency and leave the rows, which
        the next rebuild (or, with the adjacency index, the row itself) brought back (spec 252,
        FR-016). The edges go through ``Graph.KG.Eraser.EraseEdges``, with their reifications,
        embeddings and ledger statements; the nodes stay. Returns the number of node ids.
        """
        warnings.warn(
            f"bulk_delete_adjacency is deprecated and deletes rows: every {self._ivg_schema}.rdf_edges row "
            "with one of these nodes as source or target, in every graph. Use delete_node / "
            "bulk_delete_nodes to remove the nodes too.",
            DeprecationWarning,
            stacklevel=2,
        )
        ids = [n for n in dict.fromkeys(node_ids) if n]
        if not ids:
            return 0
        # {graph: ordered set of (s, p, o)}; an edge seen from both ends is erased once
        edges: Dict[str, Dict[tuple, None]] = {}
        cursor = self.conn.cursor()
        for i in range(0, len(ids), _DELETE_LOOKUP_CHUNK):
            chunk = ids[i : i + _DELETE_LOOKUP_CHUNK]
            ph = ",".join("?" * len(chunk))
            for col in ("s", "o_id"):
                cursor.execute(
                    f"SELECT graph_id, s, p, o_id FROM {self._t('rdf_edges')} WHERE {col} IN ({ph})",
                    chunk,
                )
                for g, s, p, o in cursor.fetchall():
                    edges.setdefault(g or "", {})[(s, p, o)] = None
        native = self._iris_obj()
        for g, spo in edges.items():
            payload = json.dumps([{"s": s, "p": p, "o": o} for s, p, o in spo])
            native.classMethodValue("Graph.KG.Eraser", "EraseEdges", g, payload)
        if not self._adjacency_indexed:
            # without the index, adjacency with no row behind it can exist; sweep it as before
            native.classMethodValue("Graph.KG.EdgeScan", "BulkDeleteAdjacency", json.dumps(ids))
        return len(ids)

    def get_node_properties(self, node_id: str) -> Dict[str, Any]:
        """The default-graph node's properties: ``get_node`` without ``id`` and ``labels``.

        Returns ``{}`` when the node does not exist.
        """
        node = self.get_node(node_id)
        if not node:
            return {}
        return {k: v for k, v in node.items() if k not in ("id", "labels")}

    def get_node_name(self, node_id: str) -> Optional[str]:
        """The default-graph node's ``name``, else ``label``, else ``title`` property; else None."""
        props = self.get_node_properties(node_id)
        return props.get("name") or props.get("label") or props.get("title")

    def get_nodes_by_ids(self, node_ids: List[str]) -> List[Dict[str, Any]]:
        """``get_nodes`` for the default graph: one dict per existing node, ``[]`` for no IDs."""
        if not node_ids:
            return []
        return self.get_nodes(node_ids)

    def node_count(self, graph: Optional[str] = None) -> int:
        """The number of nodes in ``graph``; omitted (or None, ``""``), the default graph.

        ``engine.status()`` counts every graph's nodes together (``status().tables.nodes``, and the report's
        ``Graph:`` line), so the two differ once a named graph has nodes.

        Before 4.6.0 this counted every graph (a Cypher ``MATCH (n)`` without ``USE GRAPH``), against
        the Python API's rule that an omitted graph is the default graph. Raises ``ValueError`` for a
        graph name that cannot be one.
        """
        return self._count_in_graph("nodes", graph)

    def edge_count(self, graph: Optional[str] = None) -> int:
        """The number of edges in ``graph``; omitted (or None, ``""``), the default graph.

        ``engine.status()`` counts every graph's edges together (``status().tables.edges``, and the report's ``Graph:``
        line). Before 4.6.0 this counted every graph. A multigraph's parallel edges each count.
        """
        return self._count_in_graph("rdf_edges", graph)

    def _count_in_graph(self, table: str, graph: Optional[str]) -> int:
        """Rows of ``table`` in one graph (R219). ``COALESCE``: a row a 4.x upgrade left NULL is the default graph's."""
        gid = validate_graph_name(graph)
        cursor = self.conn.cursor()
        try:
            cursor.execute(f"SELECT COUNT(*) FROM {self._t(table)} WHERE COALESCE(graph_id, '') = ?", [gid])
            row = cursor.fetchone()
            return int(row[0]) if row else 0
        finally:
            cursor.close()

    def store_node(
        self,
        node_id: str,
        properties: Optional[Dict[str, Any]] = None,
        labels: Optional[List[str]] = None,
        graph: Optional[str] = None,
    ) -> bool:
        """Write a node in one graph: its row if missing, ``properties`` replaced, ``labels`` added.

        Returns True; a duplicate node or label is not an error, any other failure raises
        ``GraphWriteError`` with nothing written. ``graph`` None is the default graph.
        The ``id`` property is set to ``node_id`` when ``properties`` has none and the node
        holds none yet, as ``create_node`` does; a None value removes that property.

        Naming `graph_id` is not only the spec 227 scope fix. A one-column
        `INSERT INTO nodes (node_id) VALUES (?)` cached on this connection stops
        being decodable once any other connection runs `%BuildIndices` on
        `Graph.KG.nodes` — a `%NOINDEX` bulk load does exactly that — and the
        duplicate then arrives as `<LIST ERROR> ... type detected : 0` instead of
        `SQLCODE -119`, which the string match below cannot recognise. Naming the
        column decodes correctly, so the duplicate stays idempotent.

        The node row, its properties and its labels are one transaction. A duplicate
        node row or label is not an error. Any other failure raises GraphWriteError
        with nothing written; before 4.5.0 a failed property was skipped silently
        (``except: pass``) after the node row had committed.
        """
        _ledger_check(self, "store_node")
        graph_id = graph if graph is not None else ""
        _scoped = getattr(self, "_nodes_has_graph_id", True)
        _children_scoped = getattr(self, "_children_have_graph_id", True)
        typed = _children_scoped and self._typed_writes()
        cursor = self.conn.cursor()
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            try:
                if _scoped:
                    cursor.execute(
                        f"INSERT INTO {self._t('nodes')} (node_id, graph_id) VALUES (?, ?)",
                        [node_id, graph_id],
                    )
                else:
                    cursor.execute(f"INSERT INTO {self._t('nodes')} (node_id) VALUES (?)", [node_id])
            except Exception as e:
                if _scoped:
                    _swallow_duplicate(
                        self.conn,
                        e,
                        f"SELECT 1 FROM {self._t('nodes')} WHERE node_id = ? "
                        "AND COALESCE(graph_id, '') = COALESCE(?, '')",
                        [node_id, graph_id],
                    )
                else:
                    _swallow_duplicate(
                        self.conn,
                        e,
                        f"SELECT 1 FROM {self._t('nodes')} WHERE node_id = ?",
                        [node_id],
                    )
            for k, v in (properties or {}).items():
                # A None value removes the property: it was stored as the text 'None'.
                if _children_scoped:
                    # Scope the DELETE too: keyed on (s, "key") alone it wipes
                    # another graph's property of the same name.
                    cursor.execute(
                        f'DELETE FROM {self._t("rdf_props")} '
                        'WHERE graph_id = ? AND s = ? AND "key" = ?',
                        [graph_id, node_id, k],
                    )
                    if v is not None:
                        # spec 266: the DELETE's trigger took the old marker; the value sets its own (typed_writes)
                        cursor.execute(
                            f'INSERT INTO {self._t("rdf_props")} (graph_id, s, "key", val) '
                            f"VALUES (?, ?, ?, {val_sql(self._ivg_schema, typed)})",
                            [graph_id, node_id, k, *val_params(typed, graph_id, node_id, k, v, prop_value(v))],
                        )
                else:
                    cursor.execute(
                        f'DELETE FROM {self._t("rdf_props")} WHERE s = ? AND "key" = ?',
                        [node_id, k],
                    )
                    if v is not None:
                        cursor.execute(
                            f'INSERT INTO {self._t("rdf_props")} (s, "key", val) VALUES (?, ?, ?)',
                            [node_id, k, prop_value(v)],
                        )
            if "id" not in (properties or {}):
                # 4.6.0 R181: the `id` property create_node writes, so `MATCH (n {id: ...})` and `n.id` find the
                # node. Only when the node has none: an `id` it already holds is the caller's and is kept.
                if _children_scoped:
                    cursor.execute(
                        f'INSERT INTO {self._t("rdf_props")} (graph_id, s, "key", val) '
                        f"SELECT ?, ?, ?, {val_sql(self._ivg_schema, typed)} WHERE NOT EXISTS (SELECT 1 FROM "
                        f'{guard_from(self._t("rdf_props"))} WHERE graph_id = ? AND s = ? AND "key" = ?)',
                        [graph_id, node_id, "id", *val_params(typed, graph_id, node_id, "id", node_id, node_id),
                         graph_id, node_id, "id"],
                    )
                else:
                    cursor.execute(
                        f'INSERT INTO {self._t("rdf_props")} (s, "key", val) SELECT ?, ?, ? '
                        f'WHERE NOT EXISTS (SELECT 1 FROM {guard_from(self._t("rdf_props"))} WHERE s = ? AND "key" = ?)',
                        [node_id, "id", node_id, node_id, "id"],
                    )
            for lbl in labels or []:
                try:
                    if _children_scoped:
                        cursor.execute(
                            f"INSERT INTO {self._t('rdf_labels')} (graph_id, s, label) "
                            "VALUES (?, ?, ?)",
                            [graph_id, node_id, lbl],
                        )
                    else:
                        cursor.execute(
                            f"INSERT INTO {self._t('rdf_labels')} (s, label) VALUES (?, ?)",
                            [node_id, lbl],
                        )
                except Exception as e:
                    if _children_scoped:
                        _swallow_duplicate(
                            self.conn,
                            e,
                            f"SELECT 1 FROM {self._t('rdf_labels')} "
                            "WHERE COALESCE(graph_id, '') = COALESCE(?, '') "
                            "AND s = ? AND label = ?",
                            [graph_id, node_id, lbl],
                        )
                    else:
                        _swallow_duplicate(
                            self.conn,
                            e,
                            f"SELECT 1 FROM {self._t('rdf_labels')} WHERE s = ? AND label = ?",
                            [node_id, lbl],
                        )
            txn.commit()
        except Exception as e:
            txn.rollback()
            raise GraphWriteError("store_node", e) from e
        finally:
            cursor.close()
        return True

    def store_edge(
        self,
        source_id: str,
        predicate: str,
        target_id: str,
        qualifiers: Optional[Dict[str, Any]] = None,
        graph: Optional[str] = None,
    ) -> bool:
        """Insert an edge row and its endpoint nodes in one graph; True, or ``GraphWriteError``.

        A duplicate edge is not an error. ``graph`` None is the default graph, and the
        endpoints register in the edge's own graph.

        The 4.0.0 composite FKs `fk_edges_source (graph_id, s)` and
        `fk_edges_dest (graph_id, o_id)` point at `nodes (graph_id, node_id)`, so
        an edge in graph `g` whose endpoints sit in the default graph is rejected
        with `SQLCODE -121`.

        Writes SQL only. Where the adjacency index (spec 252) is declared, the row maintains
        ``^KG`` itself; otherwise it does not feed the ``^KG`` adjacency that traversal
        (``ShortestPathJson``, BFS, PageRank) reads, so call ``sync()`` after a batch;
        ``create_edge`` writes both.

        The endpoint rows and the edge row are one transaction; a duplicate edge is not
        an error. Any other failure raises GraphWriteError with nothing written (before
        4.5.0 the endpoints, written through ``store_node``, had committed already).
        A NaN or an infinity qualifier raises ValueError before anything is written, as in 4.8.0.
        """
        _ledger_check(self, "store_edge")
        refuse_non_finite("store_edge", None, qualifiers)
        graph_id = graph if graph is not None else ""
        qual_json, marks = _typed_qualifiers(qualifiers, "store_edge")
        cursor = self.conn.cursor()
        txn = WriteTxn(self.conn, self._ivg_schema, cursor)
        try:
            txn.begin()
            self._ensure_edge_endpoints(cursor, ((graph_id, source_id), (graph_id, target_id)))
            try:
                cursor.execute(
                    f"INSERT INTO {self._t('rdf_edges')} (s, p, o_id, qualifiers, graph_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    [source_id, predicate, target_id, qual_json, graph_id],
                )
                self._set_row_marker(cursor, graph_id, source_id, predicate, target_id, marks)
            except Exception as e:
                _swallow_duplicate(
                    self.conn,
                    e,
                    f"SELECT 1 FROM {self._t('rdf_edges')} "
                    "WHERE COALESCE(graph_id, '') = COALESCE(?, '') "
                    "AND s = ? AND p = ? AND o_id = ?",
                    [graph_id, source_id, predicate, target_id],
                )
            txn.commit()
        except Exception as e:
            txn.rollback()
            raise GraphWriteError("store_edge", e) from e
        finally:
            cursor.close()
        return True

    def nodes_exist(self, node_ids: List[str]) -> set:
        """The subset of ``node_ids`` that have a ``nodes`` row in any graph. Reads only.

        Not graph-scoped. A lookup IRIS refuses raises; before 4.6.0 (R276) the ID was left out, so it read as a node
        that does not exist.
        """
        if not node_ids:
            return set()
        existing: set = set()
        cursor = self.conn.cursor()
        try:
            for i in range(0, len(node_ids), 200):
                batch = node_ids[i : i + 200]
                phs = ",".join(["?"] * len(batch))
                try:
                    cursor.execute(
                        f"SELECT node_id FROM {self._t('nodes')} WHERE node_id IN ({phs})",
                        batch,
                    )
                    for row in cursor.fetchall():
                        existing.add(row[0])
                except Exception:
                    for nid in batch:
                        try:
                            cursor.execute(
                                f"SELECT COUNT(*) FROM {self._t('nodes')} WHERE node_id = ?",
                                [nid],
                            )
                            row = cursor.fetchone()
                            if row and int(row[0]) > 0:
                                existing.add(nid)
                        except Exception as e:
                            raise RuntimeError(f"nodes_exist: could not look up {nid!r}: {e}") from e
        finally:
            cursor.close()
        return existing
