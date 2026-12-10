"""Spec 266 US1: how a node writer stores a value in a typed namespace (contracts/storage.md, "Lifecycle").

A namespace stores typed values when ``^IVG.Typed("on")`` is 1 (``initialize_schema()`` sets it). There a node writer
binds each value as 4.8.0 does and sets the value's marker in the same statement: the value goes through
``CY_MARK_PROP_T(graph, s, key, marker, value)``, which sets the marker, or kills one already at the key for the
marker '', and answers the value unchanged (an IRIS integer stays one). Inside ``INSERT ... SELECT ... WHERE NOT
EXISTS`` the function runs only for a row the statement inserts, so a skipped duplicate keeps its marker. Elsewhere
the value is bound bare, as in 4.8.0.

The marker is ``typed_kinds.node_marker``'s: "S" for a string 4.8.0 reads back as another kind or value ('true',
'false', JSON list or map text, the one-character ``"\\x00"``, text starting ``$Char(1)``); "F" for NaN or an
infinity, which ``prop_values.prop_value`` stores as its text ('nan', 'inf', '-inf'), the FloatText a float the
ledger applies is stored as with the same marker (data-model.md); "L" or "M" for a list or map holding NaN or an
infinity, whose text (`[1.0, NaN]`) is no JSON; none for every other value, whose bytes say its kind.
"""

from __future__ import annotations

import math
import numbers
from typing import Any, List

from iris_vector_graph.typed_kinds import node_marker

#: The marker an UPDATE or INSERT binds for "no marker": SQL '' reaches the function as $Char(0), which it reads as none.
NO_MARK = ""


def node_mark(value: Any) -> str:
    """The marker letter a node value is written with: "S" for a string 4.8.0 reads as another kind, "F" for NaN or an
    infinity (stored as its text), "L" / "M" for a list or map holding one (its text is no JSON), else ''."""
    if isinstance(value, str):
        return node_marker("string", value) or NO_MARK
    if isinstance(value, (list, dict)):
        return node_marker("list" if isinstance(value, list) else "map", value) or NO_MARK
    if (isinstance(value, numbers.Real) and not isinstance(value, (bool, numbers.Integral, numbers.Rational))
            and not math.isfinite(float(value))):
        return "F"
    return NO_MARK


def val_sql(schema: str, typed: bool) -> str:
    """The value expression of an rdf_props INSERT: ``?``, or in a typed namespace the marking function over it."""
    return f"{schema}.CY_MARK_PROP_T(?, ?, ?, ?, ?)" if typed else "?"


def val_params(typed: bool, graph: Any, s: str, key: str, value: Any, stored: Any) -> List[Any]:
    """The parameters of :func:`val_sql`'s expression for ``value``, which the row stores as ``stored``."""
    if not typed:
        return [stored]
    return [graph or "", s, key, node_mark(value), stored]


def typed_on(native) -> bool:
    """Whether the namespace behind the Native API handle ``native`` stores typed values (``^IVG.Typed("on")``)."""
    from iris_vector_graph.schema_name import TYPED_STATE

    return str(native.get(TYPED_STATE, "on") or "") == "1"


def cached_typed_on(owner) -> bool:
    """:func:`typed_on` for an engine or store (``owner.conn``, ``owner._iris_obj()``), read once and kept in
    ``owner._typed_on`` until ``initialize_schema()`` sets or clears it; a connection that is not IRIS's has no
    namespace and writes as 4.8.0 does."""
    on = owner.__dict__.get("_typed_on")
    if on is None:
        from iris_vector_graph.schema_name import is_iris_connection

        on = is_iris_connection(owner.conn) and typed_on(owner._iris_obj())
        owner.__dict__["_typed_on"] = on
    return on
