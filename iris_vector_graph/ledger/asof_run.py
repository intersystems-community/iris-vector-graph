"""Run a read-only Cypher statement as of a revision or a time (spec 265 story 3).

The answer comes from the ledger's reconstruction, never the live graph. The reconstruction is loaded into four global
temporary tables of their own (:mod:`asof_scratch`: rows private to the connection's process, not journalled, not
indexed by ``^KG``), and the statement's own SQL translation runs over them: the same translator every read uses, with
only the four data tables named in the scratch schema (``translator.data_schema``). A statement that cannot be answered
that way (a procedure, a variable-length pattern, a temporal edge) is refused by name before it runs; and a gate on the
translated SQL refuses anything that still names a live table or a function that reads the live graph, because such a
read would answer from the present and call it the past.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .asof_statement import check_statement, unreadable_dependencies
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


def _pure(name: str) -> bool:
    up = name.upper()
    return (up.startswith("CY_") and not up.startswith("CY_VLP_")) or up in _PURE_FUNCTIONS


def live_names_in(sql: str, live_schema: str) -> List[str]:
    """The names ``sql`` takes from the live IVG Schema that an as-of read must not: a table (the four data tables are
    the scratch ones here), or a function that is not known to compute from its arguments alone. In order of first
    appearance."""
    out: List[str] = []
    for m in re.finditer(rf"(?<![\w.]){re.escape(live_schema)}\.(\w+)", sql, re.IGNORECASE):
        name = m.group(1)
        if not _pure(name) and name not in out:
            out.append(name)
    return out


def refuse_live_names(sql: str, live_schema: str) -> None:
    names = live_names_in(sql, live_schema)
    if names:
        raise AsOfUnsupportedError(
            f"this statement reads {', '.join(names)} of the live graph, which is not the graph as of a revision; an "
            "as-of read was not run (nothing is answered from the live graph in its place)"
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

    from iris_vector_graph.cypher.translator import _bind_dynamic_names, rewrite_ambiguous_param_unwind

    from . import asof_scratch

    if unreadable not in ("fail", "marker"):
        raise ValueError(f"unreadable must be 'fail' or 'marker', got {unreadable!r}")
    parsed = check_statement(cypher_query)
    parsed = rewrite_ambiguous_param_unwind(_bind_dynamic_names(parsed, parameters), parameters)

    state, served = engine.ledger.read_as_of(as_of)
    unreadable_items = list(served.unreadable_items)
    deps = unreadable_dependencies(parsed, unreadable_items, parameters)
    if deps and unreadable == "fail":
        raise AsOfUnreadableError(deps)

    sql_query = _translate(engine, parsed, parameters)
    if sql_query.var_length_paths or sql_query.is_transactional or not isinstance(sql_query.sql, str):
        raise AsOfUnsupportedError(
            "this statement is translated to a form (a variable-length walk, or a write) an as-of read cannot run"
        )
    refuse_live_names(sql_query.sql, getattr(engine, "_schema_prefix", None) or "Graph_KG")

    scratch = asof_scratch.AsOfScratch(engine.conn)
    scratch.ensure()
    try:
        scratch.load(state)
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
