"""Spec 266 US5 (T060-T063): the namespace the status, verify, retype, export and delete-path files share.

``IVG_NS_IVG470U5`` (the gate's ``us5266`` group): IVG installed for ``Graph_KG`` by this checkout, so typed storage
is on. Each file writes under its own id prefix and graph names, and :func:`wipe` removes its rows and markers.
"""

from __future__ import annotations

import os
from typing import Iterable

from tests.e2e.helpers import typed_markers as tm

_NS_VAR = "IVG_NS_IVG470U5"


def _ns() -> str:
    """The group's namespace, read when called: the gate sets the variable only while the group runs, and a file
    of another group may import this module first."""
    return os.environ.get(_NS_VAR, "")


def __getattr__(name: str):
    if name == "NS":
        return _ns()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
PORT = int(os.environ.get("IVG_PORT", "31972"))


def connect():
    import iris

    return iris.connect("localhost", PORT, _ns(), "_SYSTEM", "SYS")


def engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=768, namespace=_ns(), native_cypher=False)


def native(conn):
    import iris

    return iris.createIRIS(conn)


def wipe(conn, prefix: str, graphs: Iterable[str] = ("",)) -> None:
    """Every row whose node id starts with `prefix`, in each of `graphs`, and every marker of those ids."""
    cur = conn.cursor()
    try:
        for table, col in (("rdf_edges", "s"), ("rdf_edges", "o_id"), ("rdf_props", "s"), ("rdf_labels", "s"),
                           ("nodes", "node_id")):
            cur.execute(f"DELETE FROM Graph_KG.{table} WHERE {col} %STARTSWITH ?", [prefix])
        conn.commit()
    finally:
        cur.close()
    tm.kill_markers_for(native(conn), prefix)
