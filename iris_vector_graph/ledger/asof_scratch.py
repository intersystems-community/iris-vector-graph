"""The four scratch tables an as-of read loads a reconstruction into (spec 265 story 3).

They are SQL *global temporary tables* in the schema ``IVGASOF1``: the table definitions are shared, the rows are private
to the process that inserted them. So a read's rows are seen by no other connection, are not journalled, are not
maintained into ``^KG`` or ``^NKG``, and are never the live graph's: nothing the read does touches the head, the history,
the live tables or the staleness signal (FR-021). The columns are the live tables' for everything a Cypher read looks at.

An item that could not be read is present as :data:`MARKER`: a property or qualifier value, or a label. A node or a
relationship that could not be read at all is a bare row (no labels, properties or qualifiers). Whatever a read returns
is searched for the marker (:func:`contains_marker`): the read fails if its answer holds one, unless the caller asked for
it, in which case :func:`replace_marker` turns it back into the unreadable value.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

from iris_vector_graph.typed_kinds import node_stored

from .errors import AsOfUnsupportedError
from .record_types import REL_FLOAT_LEAVES, kind_of, value_of
from .state_root import UNREADABLE

#: The scratch schema. Its tables are created once per namespace.
SCHEMA = "IVGASOF1"
#: The text an unreadable item holds in a scratch table. Printable (it travels through JSON in the translated SQL).
MARKER = "__ivg_unreadable__"

TABLES = ("nodes", "rdf_labels", "rdf_props", "rdf_edges")

_DDL = {
    "nodes": (
        "CREATE GLOBAL TEMPORARY TABLE {s}.nodes("
        "node_id VARCHAR(256) %EXACT NOT NULL, graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '', "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, CONSTRAINT pk_nodes PRIMARY KEY (node_id, graph_id))"
    ),
    "rdf_labels": (
        "CREATE GLOBAL TEMPORARY TABLE {s}.rdf_labels("
        "graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '', s VARCHAR(256) %EXACT NOT NULL, "
        "label VARCHAR(128) %EXACT NOT NULL, CONSTRAINT pk_labels PRIMARY KEY (graph_id, s, label))"
    ),
    "rdf_props": (
        "CREATE GLOBAL TEMPORARY TABLE {s}.rdf_props("
        'graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT \'\', s VARCHAR(256) %EXACT NOT NULL, "key" VARCHAR(128) '
        "%EXACT NOT NULL, val VARCHAR(64000) %EXACT, val_key VARCHAR(128) %EXACT, "
        'CONSTRAINT pk_props PRIMARY KEY (graph_id, s, "key"))'
    ),
    "rdf_edges": (
        "CREATE GLOBAL TEMPORARY TABLE {s}.rdf_edges("
        "edge_id BIGINT IDENTITY PRIMARY KEY, graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '', "
        "s VARCHAR(256) %EXACT NOT NULL, p VARCHAR(128) %EXACT NOT NULL, o_id VARCHAR(256) %EXACT NOT NULL, "
        "qualifiers %Library.DynamicObject, ekey INTEGER NOT NULL DEFAULT 0, "
        "CONSTRAINT u_spo UNIQUE (s, p, o_id, graph_id, ekey))"
    ),
}

_INSERT = {
    "nodes": "INSERT INTO {s}.nodes (node_id, graph_id) VALUES (?, ?)",
    "rdf_labels": "INSERT INTO {s}.rdf_labels (graph_id, s, label) VALUES (?, ?, ?)",
    "rdf_props": 'INSERT INTO {s}.rdf_props (graph_id, s, "key", val, val_key) VALUES (?, ?, ?, ?, ?)',
    "rdf_edges": "INSERT INTO {s}.rdf_edges (graph_id, s, p, o_id, qualifiers, ekey) VALUES (?, ?, ?, ?, ?, ?)",
}

_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\Z")


def _graph(g) -> str:
    return "" if g is None else str(g)


def _node_value(val: Any) -> Tuple[Any, str]:
    """``(val, val_key)`` of a node value's row. A value with a recorded kind (spec 266) is stored as the typed node
    writer binds it (typed_kinds.node_stored: an integer an IRIS integer, a float a ``$DOUBLE``), so the readers type
    it as they type the live row; an untyped one is its text, as 4.8.0 stored it."""
    if val is UNREADABLE:
        return MARKER, MARKER[:128]
    kind = kind_of(val)
    if kind is None:
        v = "" if val is None else str(val)
        return v, v[:128]
    stored = node_stored(kind, value_of(str(val), kind))
    return stored, (stored if isinstance(stored, str) else str(val))[:128]


def _qualifier_value(text: Any) -> Any:
    """A qualifier's text as the JSON value it names. A value with a recorded kind (spec 266) is the leaf the typed
    relationship writer stores (a string of digits stays a string; NaN and the infinities are the words). The ledger
    holds an untyped (4.8.0) qualifier as text (a number and the string of its digits are one state), so its type is
    read from the text: ``true`` and ``false``, a JSON number, a JSON object or array; anything else is a string."""
    if text is UNREADABLE:
        return MARKER
    kind = kind_of(text)
    if kind is not None:
        if kind == "float" and str(text) in REL_FLOAT_LEAVES:
            return REL_FLOAT_LEAVES[str(text)]
        return value_of(str(text), kind)
    t = str(text)
    if t in ("true", "false"):
        return t == "true"
    if _NUMBER.match(t):
        try:
            return int(t) if re.fullmatch(r"-?\d+", t) else float(t)
        except ValueError:
            return t
    if t[:1] in ("{", "["):
        try:
            return json.loads(t)
        except ValueError:
            return t
    return t


def state_rows(state) -> Dict[str, List[Tuple]]:
    """The rows of the four tables for a reconstructed ``GraphState``.

    nodes ``(node_id, graph_id)``; rdf_labels ``(graph_id, s, label)``; rdf_props ``(graph_id, s, key, val, val_key)``;
    rdf_edges ``(graph_id, s, p, o_id, qualifiers, ekey)``."""
    nodes: List[Tuple] = []
    labels: List[Tuple] = []
    props: List[Tuple] = []
    edges: List[Tuple] = []
    seen_nodes = set()

    def add_node(graph: str, nid: str, ns) -> None:
        if not ns.implicit:
            nodes.append((nid, graph))
            seen_nodes.add((graph, nid))
        if ns.unreadable:
            return
        for label in sorted(ns.labels):
            labels.append((graph, nid, label))
        if ns.labels_unreadable:
            labels.append((graph, nid, MARKER))
        for key, val in sorted(ns.props.items()):
            props.append((graph, nid, key, *_node_value(val)))

    for nid, ns in state.nodes.items():
        add_node("", nid, ns)
    for (graph, nid), ns in state.graph_nodes.items():
        add_node(graph, nid, ns)
    # a node row the live tables would hold for the endpoint of a statement in a named graph
    for graph, nid in sorted(state.implied_endpoints):
        if (graph, nid) not in seen_nodes:
            nodes.append((nid, graph))
            seen_nodes.add((graph, nid))
    for st in state.statements.values():
        quals = {k: _qualifier_value(v) for k, v in st.quals.items()}
        edges.append((_graph(st.graph), st.s, st.p, st.o, json.dumps(quals, ensure_ascii=False) if quals else None, 0))
    for (s, p, o, g) in state.unreadable_rels:
        edges.append((_graph(g), s, p, o, None, 0))
    return {"nodes": nodes, "rdf_labels": labels, "rdf_props": props, "rdf_edges": edges}


def replace_marker(value: Any) -> Any:
    """``value`` with every marker turned back into the unreadable value (lists, tuples and dicts walked)."""
    if isinstance(value, str):
        return UNREADABLE if value == MARKER else value
    if isinstance(value, (list, tuple)):
        return [replace_marker(v) for v in value]
    if isinstance(value, dict):
        return {k: replace_marker(v) for k, v in value.items()}
    return value


def contains_marker(value: Any) -> bool:
    """Whether the marker is anywhere in ``value``: a cell, a list or map in one, a JSON text, a longer string."""
    if isinstance(value, str):
        return MARKER in value
    if isinstance(value, (list, tuple)):
        return any(contains_marker(v) for v in value)
    if isinstance(value, dict):
        return any(contains_marker(v) for v in value.values())
    return False


class AsOfScratch:
    """The scratch tables of one connection: make them, load a state, clear them. Loading and clearing are DML on
    process-private rows; only :meth:`ensure` is DDL, and only the first time in a namespace."""

    def __init__(self, conn, batch: int = 5000):
        self._conn = conn
        self._batch = max(1, int(batch))

    def ensure(self) -> None:
        cur = self._conn.cursor()
        try:
            try:
                cur.execute(
                    "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE UPPER(TABLE_SCHEMA) = ? "
                    "AND TABLE_NAME IN (?, ?, ?, ?)",
                    [SCHEMA.upper(), *TABLES],
                )
                row = cur.fetchone()
                if row is not None and int(row[0]) == len(TABLES):
                    return
                cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE UPPER(SCHEMA_NAME) = ?", [SCHEMA.upper()])
                row = cur.fetchone()
                if row is None or int(row[0]) == 0:
                    cur.execute(f"CREATE SCHEMA {SCHEMA}")
                for table in TABLES:
                    cur.execute(
                        "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE UPPER(TABLE_SCHEMA) = ? AND TABLE_NAME = ?",
                        [SCHEMA.upper(), table],
                    )
                    have = cur.fetchone()
                    if have is None or int(have[0]) == 0:
                        cur.execute(_DDL[table].format(s=SCHEMA))
            except Exception as e:
                raise AsOfUnsupportedError(self._cannot_make(e)) from e
        finally:
            cur.close()

    @staticmethod
    def _cannot_make(e: Exception) -> str:
        return (
            f"an as-of read needs its scratch tables ({SCHEMA}.nodes and three more, global temporary tables) and they "
            f"could not be made: {type(e).__name__}: {e}. Run engine.ledger.prepare_as_of() once as a user who may "
            "create tables (it writes: it creates those tables), then read as any user"
        )

    def clear(self) -> None:
        cur = self._conn.cursor()
        try:
            for table in TABLES:
                cur.execute(f"DELETE FROM {SCHEMA}.{table}")
        finally:
            cur.close()

    def load(self, state) -> int:
        """Empty the tables, then insert the state's rows. Returns the number of rows. Nothing is committed."""
        rows = state_rows(state)
        self.clear()
        cur = self._conn.cursor()
        total = 0
        try:
            for table in TABLES:
                sql = _INSERT[table].format(s=SCHEMA)
                data = rows[table]
                for i in range(0, len(data), self._batch):
                    chunk = [list(r) for r in data[i : i + self._batch]]
                    cur.executemany(sql, chunk)
                    total += len(chunk)
        finally:
            cur.close()
        return total
