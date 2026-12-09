"""Run a read-only Cypher statement as of a revision or a time (spec 265 story 3).

The answer comes from the ledger's reconstruction, never the live graph. The reconstruction is loaded into four global
temporary tables of their own (:mod:`asof_scratch`: rows private to the connection's process, not journalled, not
indexed by ``^KG``), and the statement's own SQL translation runs over them: the same translator every read uses, with
only the four data tables named in the scratch schema (``translator.data_schema``). A statement that cannot be answered
that way (a procedure, a shortest path, relationships of a namespace that holds temporal edges) is refused by name before
it runs; and a gate on the translated SQL refuses anything that still names a live table or a function that reads the
live graph, because such a read would answer from the present and call it the past. A variable-length pattern is
answered: ``CY_VLP_PATHS`` and its companions read the edge table they are given, which is the scratch one; the walk
the engine makes over the live adjacency indexes (a shortest path, a DISTINCT aggregate over the walk) is refused.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .asof_statement import check_statement, reads_relationships, unreadable_dependencies
from .errors import AsOfUnreadableError, AsOfUnsupportedError

#: IVG's functions that compute from their arguments alone (or, ``CY_PROPS_MAP``, from the table named in one of them,
#: which is the scratch table here). Any other function of the live schema in the SQL of an as-of read is refused.
_PURE_FUNCTIONS = frozenset(
    {
        "JSON_VALUE",
        "JSON_ARRAYLENGTH",
        "JSON_ARRAYGET",
        "JSON_KEYS",
        "LIST_CONCAT",
        "LIST_TAIL",
        "STR_SPLIT",
        "REGEX_MATCH",
        "RAND",
        "NEWID",
        "CYPHERFN_IVGTYPEERROR",
        "CYPHERFN_IVGRANGE",
    }
)


#: The variable-length walkers read the table they are given as an argument, a string in the SQL. ``CY_VLP_ENDS`` also
#: answers from the live adjacency index when that table is the live edge table. Each is let through only for as many
#: calls as there are scratch table literals of the kind it reads.
_VLP_EDGE_WALKERS = ("CY_VLP_PATHS", "CY_VLP_ENDS", "CY_VLP_CHAIN")
_VLP_LABEL_READERS = ("CY_VLP_OPT",)
#: compute from their arguments alone
_VLP_PURE = ("CY_VLP_HAS", "CY_VLP_DISJOINT")


def _pure(name: str) -> bool:
    up = name.upper()
    return (up.startswith("CY_") and not up.startswith("CY_VLP_")) or up in _PURE_FUNCTIONS or up in _VLP_PURE


def _vlp_reading_scratch(sql: str, name: str) -> bool:
    """True when every call of the variable-length walker ``name`` in ``sql`` has a scratch table literal to read."""
    from . import asof_scratch

    up = name.upper()
    table = "rdf_edges" if up in _VLP_EDGE_WALKERS else "rdf_labels" if up in _VLP_LABEL_READERS else None
    if table is None:
        return False
    calls = len(re.findall(rf"\b\w+\.{up}\(", sql, re.IGNORECASE))
    literals = len(re.findall(rf"'{re.escape(asof_scratch.SCHEMA)}\.{table}'", sql, re.IGNORECASE))
    return literals >= calls


def live_names_in(sql: str, live_schema: str) -> List[str]:
    """The names ``sql`` takes from the live IVG Schema that an as-of read must not: a table (the four data tables are
    the scratch ones here), or a function that is not known to compute from its arguments alone. In order of first
    appearance."""
    out: List[str] = []
    for m in re.finditer(rf"(?<![\w.]){re.escape(live_schema)}\.(\w+)", sql, re.IGNORECASE):
        name = m.group(1)
        if name in out or _pure(name):
            continue
        if name.upper().startswith("CY_VLP_") and _vlp_reading_scratch(sql, name):
            continue
        out.append(name)
    return out


def refuse_live_names(sql: str, live_schema: str) -> None:
    names = live_names_in(sql, live_schema)
    if names:
        raise AsOfUnsupportedError(
            f"this statement reads {', '.join(names)} of the live graph, which is not the graph as of a revision; an "
            "as-of read was not run (nothing is answered from the live graph in its place)"
        )


def refuse_temporal_reads(engine, parsed) -> None:
    """A temporal edge is read at event time from the temporal store, and a temporal write creates no revision (spec 213
    US11), so the ledger's graph never holds one. A statement that reads a relationship of a namespace that holds
    temporal edges would answer without them and call that the graph as of the revision: it is refused (spec 265
    FR-022), whatever form it reads the relationship in (a property, ``properties(r)``, ``count(r)``, a bare pattern).
    A statement that reads nodes only is not affected and does not ask."""
    if not reads_relationships(parsed):
        return
    try:
        held = bool(engine.has_temporal_edges())
    except Exception as e:
        raise AsOfUnsupportedError(
            f"this statement reads relationships, and whether the namespace holds temporal edges could not be checked "
            f"({type(e).__name__}: {e}); an as-of read was not run (a temporal edge is not in the ledger, so the answer "
            "could miss it)"
        ) from e
    if held:
        raise AsOfUnsupportedError(
            "this statement reads relationships, and the namespace holds temporal edges: they are read at event time "
            "from the temporal store and are not in the ledger, so the graph as of a revision cannot say which of them "
            "there were (spec 265 FR-022). A statement that reads nodes only can be run as of a revision"
        )


class _AsOfEngineView:
    """The engine as the translator sees it during an as-of read. Everything it asks of the engine that would read the
    live graph is refused or answered for the scratch tables: a label or relationship type mapped to a live SQL table, a
    text embedded by the live embedding model, the live temporal store, and the probe of how many graphs the live
    namespace holds (the scratch tables may hold more than one, so every graph is correlated)."""

    def __init__(self, engine):
        self._engine = engine

    def __getattr__(self, name):
        return getattr(self._engine, name)

    def get_table_mapping(self, label):
        mapped = self._engine.get_table_mapping(label)
        if mapped is not None:
            raise AsOfUnsupportedError(
                f"the label {label!r} is mapped to a live SQL table ({mapped.get('sql_table')}), which is not part of the "
                "ledger's history; an as-of read cannot read it"
            )
        return None

    def get_rel_mapping(self, source_label, predicate, target_label):
        mapped = self._engine.get_rel_mapping(source_label, predicate, target_label)
        if mapped is not None:
            raise AsOfUnsupportedError(
                f"the relationship ({source_label})-[:{predicate}]->({target_label}) is mapped to a live SQL table, which "
                "is not part of the ledger's history; an as-of read cannot read it"
            )
        return None

    def embed_text(self, *args, **kwargs):
        raise AsOfUnsupportedError("embedding a text reads the live embedding model; an as-of read cannot do it")

    def get_edges_in_window(self, *args, **kwargs):
        raise AsOfUnsupportedError(
            "temporal edges are read at event time from the live temporal store; an as-of read is at transaction time"
        )

    def _more_than_one_graph(self):
        return True


def _translate(engine, parsed, parameters):
    """The statement's SQL over the scratch tables: the translation every read gets, with the four data tables named in
    the scratch schema."""
    from iris_vector_graph.cypher.translator import data_schema, translate_to_sql

    from . import asof_scratch

    with data_schema(asof_scratch.SCHEMA):
        return translate_to_sql(parsed, parameters, engine=_AsOfEngineView(engine), procedures=None)


def run_as_of(
    engine,
    cypher_query: str,
    parameters: Optional[Dict[str, Any]],
    as_of,
    *,
    unreadable: str = "fail",
    raise_on_error: bool = False,
):
    """``engine.execute_cypher(cypher_query, parameters, as_of=as_of)``: see :meth:`IRISGraphEngine.execute_cypher`.

    The order matters and is tested: refuse a write or an unanswerable construct first (nothing is read), then read the
    ledger, then refuse an answer that depends on an unreadable item, then translate and gate the SQL (nothing is
    loaded yet), and only then load the scratch tables, run, and clear them, whether the run worked or not."""
    import logging
    from dataclasses import replace

    from iris_vector_graph.cypher.translator import _bind_dynamic_names, as_of_marks, rewrite_ambiguous_param_unwind

    from . import asof_scratch

    if unreadable not in ("fail", "marker"):
        raise ValueError(f"unreadable must be 'fail' or 'marker', got {unreadable!r}")
    parsed = check_statement(cypher_query)
    refuse_temporal_reads(engine, parsed)
    parsed = rewrite_ambiguous_param_unwind(_bind_dynamic_names(parsed, parameters), parameters)

    state, served = engine.ledger.read_as_of(as_of)
    unreadable_items = list(served.unreadable_items)
    deps = unreadable_dependencies(parsed, unreadable_items, parameters)
    if deps and unreadable == "fail":
        raise AsOfUnreadableError(deps)

    rows = asof_scratch.state_rows(state)
    # spec 266: a typed namespace reads every as-of row through the marker readers, which take the row's own markers
    # (a relationship -0.0 needs none, and 4.8.0's CY_REL_PROP answers it 0.0); an untyped one keeps 4.8.0's SQL
    with as_of_marks(getattr(engine, "_typed_storage", False) is True):
        sql_query = _translate(engine, parsed, parameters)
    if sql_query.var_length_paths or sql_query.is_transactional or not isinstance(sql_query.sql, str):
        raise AsOfUnsupportedError(
            "this variable-length pattern is answered by the engine over the live graph's adjacency indexes (a shortest "
            "path, or an aggregate such as count(DISTINCT b) over the walk), which are not the graph as of a revision; "
            "an as-of read cannot run it (a variable-length pattern that SQL expands over the reconstruction can)"
            if sql_query.var_length_paths
            else "this statement is translated to a form (a write) an as-of read cannot run"
        )
    refuse_live_names(sql_query.sql, getattr(engine, "_schema_prefix", None) or "Graph_KG")

    scratch = asof_scratch.AsOfScratch(engine.conn)
    scratch.ensure()
    try:
        scratch.load_rows(rows)
        params = sql_query.parameters[0] if sql_query.parameters else []
        result = engine._store.execute_sql(sql_query.sql, params)
    except BaseException:
        try:
            scratch.clear()
        except Exception:  # the read's own failure is the one to raise; say that the cleanup failed too
            logging.getLogger(__name__).warning("the as-of scratch rows could not be cleared", exc_info=True)
        raise
    scratch.clear()

    from iris_vector_graph._engine.query import _fill_empty_columns, _finish_sql_result, _raise_if_error

    if parsed.return_clause is not None:
        sql_query.return_items = list(parsed.return_clause.items)
        sql_query.parsed_query = parsed
    result.metadata = sql_query.query_metadata
    result = _finish_sql_result(result, sql_query)
    _fill_empty_columns(result, parsed)

    if any(asof_scratch.contains_marker(cell) for row in result.rows for cell in row):
        if unreadable == "fail":
            raise AsOfUnreadableError(deps or unreadable_items)
        result.rows = [[asof_scratch.replace_marker(cell) for cell in row] for row in result.rows]
    result.as_of = replace(served, unreadable_depended_on=tuple(deps))
    _raise_if_error(result, raise_on_error)
    return result
