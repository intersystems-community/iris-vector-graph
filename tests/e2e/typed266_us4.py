"""Spec 266 US4 (T050-T052): the ledger's typed writes, read straight from IRIS.

A typed commit stores each node value as ``typed_kinds.node_stored`` stores it, with ``typed_kinds.node_marker``'s
marker, except a float, which is its FloatText with marker F (``ledger_node_marker``), and each relationship leaf as US2's writers do (tests/e2e/typed266_us2.py); its records carry the canonical
text of the value and ``pt=``/``nt=``/``rv=2`` (contracts/ledger-format.md). The helpers read the stored value through
the row reader ``CY_TYPED_ID``, which answers the row's own bytes and marker, and decode it by data-model.md's table:
the answer a test expects is the value it committed, never what IVG answers for it.

The ledger is namespace-wide state, so these files have a namespace of their own (``IVG_NS_IVG470U4``, the gate's
``us4266`` group). Each case resets the ledger and removes the rows and markers of its own id prefix.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, List, Optional, Tuple

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.prop_values import decode_typed_text
from iris_vector_graph.typed_kinds import _kind_of, node_reading_480
from tests.e2e.helpers import typed_markers as tm

NS = os.environ.get("IVG_NS_IVG470U4", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
MARK = "\x01"

#: Each task whose change makes a cell pass.
WHY = {
    "T053": "spec 266 T053: the changeset and client send and read typed values",
    "T054": "spec 266 T054: TypedLedgerApply writes typed values, records their kinds and skips only same-kind no-ops",
    "T055": "spec 266 T055: replay, diff and export carry the recorded kinds",
    # what still fails after T053-T055, for a reason outside this branch
    "L-asof-nonfinite": "an as-of read of a relationship NaN or infinity answers CY_RPROP_AT's marked text "
                        "('\\x01DNAN', '\\x01DINF'): the column is a relationship text column, whose decoding reads "
                        "a marked string and no marked float (measured 2026-12-09)",
    "L-asof-filter": "an as-of read's scratch row holds a ledger float as its FloatText with marker F, as the ledger "
                     "stores it, and the as-of translation is untyped, so a filter compares the text (ORDER BY "
                     "orders number text by value); the typed comparison is spec 266 US3's (its SC-002 matrix)",
    "L-asof-neg0": "an as-of read of a relationship -0.0 answers 0.0 (measured 2026-12-09); IRIS JSON keeps the text "
                   "-0.0 and CY_RPROP_AT answers it, so the sign is lost after the SQL (not found yet)",
}


def mark_known(request, known: dict) -> None:
    """Run the requesting test as a strict xfail when its name (``test_x[params]``) is on `known`, naming the task
    whose change makes it pass. A listed cell that passes fails as XPASS(strict) and comes off the list."""
    task = known.get(request.node.name)
    if task:
        request.node.add_marker(pytest.mark.xfail(strict=True, reason=WHY[task]))


def connect(ns: str = NS):
    import iris

    return iris.connect("localhost", PORT, ns, os.environ.get("IRIS_USERNAME", "_SYSTEM"),
                        os.environ.get("IRIS_PASSWORD", "SYS"))


class World:
    """A connection, its Native API handle and an engine on ``Graph_KG`` of the US4 namespace."""

    def __init__(self, prefix: str, ns: str = NS):
        import iris

        from iris_vector_graph import IRISGraphEngine

        self.prefix = prefix
        self.conn = connect(ns)
        self.native = iris.createIRIS(self.conn)
        self.engine = IRISGraphEngine(self.conn, embedding_dimension=768, namespace=ns)

    @property
    def ledger(self):
        return self.engine.ledger

    def sql(self, sql: str, params: Optional[list] = None) -> List[tuple]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params or [])
            try:
                rows = [tuple(r) for r in cur.fetchall()]
            except Exception:  # noqa: BLE001 - a statement with no result set
                rows = []
        finally:
            cur.close()
        self.conn.commit()
        return rows

    def wipe(self) -> None:
        like = self.prefix + "%"
        for table, col in (("rdf_edges", "s"), ("rdf_props", "s"), ("rdf_labels", "s"), ("nodes", "node_id")):
            self.sql(f"DELETE FROM Graph_KG.{table} WHERE {col} LIKE ?", [like])
        tm.kill_markers_for(self.native, self.prefix)

    def reset(self) -> None:
        """No ledger, none of this prefix's rows or markers; then the ledger enabled anew (its genesis)."""
        self.native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
        self.ledger._refresh_guard()
        self.wipe()
        self.ledger.enable()

    def close(self) -> None:
        try:
            self.native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
            self.wipe()
        finally:
            self.conn.close()

    def commit(self, build, actor: str = "user:t266", actor_type: str = "human"):
        cs = Changeset(actor=actor, actor_type=actor_type)
        build(cs)
        return self.ledger.commit(cs)

    def records(self, result) -> list:
        """The records of the revision a commit wrote, in ordinal order."""
        return list(self.ledger.get_revision(result.revision.revision_id).records)

    # ----------------------------------------------------------------------------------------------- stored values

    def node_read(self, s: str, key: str, graph: str = "") -> Tuple[bool, str, Any]:
        """(found, kind, value) of a node value as its stored bytes and marker say (data-model.md)."""
        rows = self.sql('SELECT Graph_KG.CY_TYPED_ID(%ID) FROM Graph_KG.rdf_props WHERE s = ? AND "key" = ? '
                        "AND COALESCE(graph_id, '') = ?", [s, key, graph])
        if not rows:
            return False, "null", None
        assert len(rows) == 1, rows
        return (True, *decode_node(rows[0][0]))

    def node_marker(self, s: str, key: str, graph: str = "") -> Optional[str]:
        return tm.prop_marker(self.native, graph, s, key)


def decode_node(typed: Any) -> Tuple[str, Any]:
    """(kind, value) of CY_TYPED_ID's answer: a marked number is its number, a marked string its text, and unmarked
    text reads as data-model.md's table says (``typed_kinds.node_reading_480``)."""
    if typed is None:
        return "null", None
    if isinstance(typed, str) and typed.startswith(MARK):
        if typed[1:2] == "S":
            return "string", typed[2:]
        got = decode_typed_text(typed)
        return _kind_of(got), got
    if isinstance(typed, (int, float)) and not isinstance(typed, bool):
        return _kind_of(typed), typed
    return node_reading_480(typed)


def ledger_node_marker(value: Any) -> Optional[str]:
    """The marker of a node value a ledger commit applies (data-model.md): "F" for a float, which the ledger stores as
    its FloatText, else the one ``typed_kinds.node_marker`` gives a direct writer's value."""
    from iris_vector_graph.typed_kinds import node_marker

    if isinstance(value, float):
        return "F"
    return node_marker(_kind_of(value), value)


def same(kind: str, value: Any, want: Any) -> bool:
    """`value` of `kind` is `want`: kinds equal, values equal (NaN equal to NaN, -0.0 told from 0.0)."""
    if kind != _kind_of(want):
        return False
    if kind == "float":
        if math.isnan(want):
            return math.isnan(value)
        return value == want and math.copysign(1.0, value) == math.copysign(1.0, want)
    return value == want


def text_of(value: Any) -> str:
    """The canonical text the ledger records for `value`, written out from contracts/ledger-format.md (not the
    library's encoder): ``str(int)``, ``repr(float)``, ``true``/``false``, compact sorted JSON, a string itself."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return value
