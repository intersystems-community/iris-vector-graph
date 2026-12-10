"""Spec 266 US2 (T032-T034): what a relationship writer stores, read from the row and the marker globals themselves.

A 4.9.0 relationship writer stores each leaf as native JSON (``typed_kinds.rel_stored``) and sets the row's marker
(``^IVG.QualType``) to the overrides ``typed_kinds.rel_marker`` gives, for every leaf of the row
(contracts/storage.md, data-model.md "Markers"). These helpers read both straight from IRIS, never through IVG's
readers, so a test asserts what is stored.

A number token is compared by kind and value, not by spelling: ``1e+20`` and ``1E20`` are the same float, ``1`` and
``1.0`` are not the same kind. A float keeps its sign (``-0.0``).
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from iris_vector_graph.typed_kinds import _kind_of, rel_marker, rel_stored
from tests.e2e.helpers import typed_markers as tm

_NS_VAR = "IVG_NS_IVG470U2"


def _ns() -> str:
    """The group's namespace, read when called: the gate sets the variable only while the group runs, and a file
    of another group may import this module first."""
    return os.environ.get(_NS_VAR, "")


def __getattr__(name: str):
    if name == "NS":
        return _ns()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
PORT = int(os.environ.get("IVG_PORT", "31972"))

#: Each task whose change makes a cell pass, with what it changes.
WHY = {
    "T035": "spec 266 T035: Cypher writes store native JSON leaves and the row's marker",
    "T036": "spec 266 T036: the Python relationship writers store native JSON leaves and the row's marker",
    "T037": "spec 266 T037: temporal edge attributes are typed through ^IVG.EdgePropType",
    "T038": "spec 266 T038: the relationship readers read the row's marker",
    "T035+T038": "spec 266 T035 and T038: Cypher writes store native leaves and markers, and the readers read them",
    "T050": "spec 266 T050: the ledger's qualifier ops keep the row's marker",
}


def connect():
    import iris

    return iris.connect("localhost", PORT, _ns(), "_SYSTEM", "SYS")


def engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=768, namespace=_ns())


def _tokens(text: str) -> Any:
    """JSON text with each number token as ``("int", n)`` or ``("float", x, sign)``."""
    return json.loads(
        text,
        parse_int=lambda s: ("int", int(s)),
        parse_float=lambda s: ("float", float(s), math.copysign(1.0, float(s))),
        parse_constant=lambda s: ("not json", s),
    )


def stored_leaves(qualifiers: Optional[str]) -> Dict[str, Any]:
    """The row's leaves, number tokens by kind (``_tokens``); {} for NULL qualifiers."""
    if qualifiers in (None, ""):
        return {}
    got = _tokens(qualifiers)
    assert isinstance(got, dict), f"qualifiers {qualifiers!r} are not a JSON object"
    return got


def expected_leaf(value: Any) -> Any:
    """The leaf a 4.9.0 writer stores for `value`, number tokens by kind (``_tokens``)."""
    return _tokens(rel_stored(_kind_of(value), value))


def expected_marker(leaves: Dict[str, Any]) -> Optional[List[Tuple[str, str]]]:
    """The row marker for leaves holding these values (``{leaf: value}``): None when no leaf needs an override."""
    pairs = sorted((k, m) for k, m in ((k, rel_marker(_kind_of(v), v)) for k, v in leaves.items()) if m)
    return pairs or None


def node_id(conn, graph: Optional[str], ident: str) -> str:
    """The node_id of the node whose ``id`` property is `ident` in `graph` (`ident` itself when none has it)."""
    cur = conn.cursor()
    try:
        cur.execute('SELECT s FROM Graph_KG.rdf_props WHERE "key" = \'id\' AND val = ? AND COALESCE(graph_id, \'\') = ?',
                    [ident, graph or ""])
        rows = [r[0] for r in cur.fetchall()]
    finally:
        cur.close()
    return rows[0] if rows else ident


def edge_rows(conn, graph: Optional[str], s: str, p: str, o: str) -> List[Tuple[Optional[str], int]]:
    """``(qualifiers, ekey)`` of every row of the triple in `graph`, by ekey."""
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT qualifiers, ekey FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND o_id = ? "
            "AND COALESCE(graph_id, '') = ? ORDER BY ekey",
            [s, p, o, graph or ""],
        )
        return [(r[0], int(r[1] or 0)) for r in cur.fetchall()]
    finally:
        cur.close()


def row_of(conn, native, graph: Optional[str], a: str, p: str, b: str, ekey: Optional[int] = None):
    """``(leaves, marker)`` of the one row (at `ekey` when given) of ``(a)-[p]->(b)``, the endpoints by ``id``."""
    s, o = node_id(conn, graph, a), node_id(conn, graph, b)
    rows = edge_rows(conn, graph, s, p, o)
    if ekey is not None:
        rows = [r for r in rows if r[1] == ekey]
    assert len(rows) == 1, f"{a} -[{p}]-> {b} in {graph or 'the default graph'}: rows {rows}"
    qualifiers, ek = rows[0]
    return stored_leaves(qualifiers), tm.qual_marker(native, graph, s, p, o, ek)


def assert_row(conn, native, graph, a, p, b, want: Dict[str, Any], ekey: Optional[int] = None, where: str = ""):
    """The row stores exactly the leaves `want` (``{leaf: value}``, a None value no leaf) and the marker they need."""
    leaves, marker = row_of(conn, native, graph, a, p, b, ekey)
    present = {k: v for k, v in want.items() if v is not None}
    expected = {k: expected_leaf(v) for k, v in present.items()}
    assert leaves == expected, f"{where}: stored leaves {leaves}, a 4.9.0 writer stores {expected}"
    assert marker == expected_marker(present), (
        f"{where}: row marker {marker}, the leaves need {expected_marker(present)}")
