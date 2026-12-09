"""The four scratch tables an as-of read loads a reconstruction into (spec 265 story 3).

They are SQL *global temporary tables* in the schema ``IVGASOF1``: the table definitions are shared, the rows are private
to the process that inserted them. So a read's rows are seen by no other connection, are not journalled, are not
maintained into ``^KG`` or ``^NKG``, and are never the live graph's: nothing the read does touches the head, the history,
the live tables or the staleness signal (FR-021). The columns are the live tables' for everything a Cypher read looks at.

An item that could not be read is present as :data:`MARKER`: a property or qualifier value, or a label. A node or a
relationship that could not be read at all is a bare row (no labels, properties or qualifiers). Whatever a read returns
is searched for the marker (:func:`contains_marker`): the read fails if its answer holds one, unless the caller asked for
it, in which case :func:`replace_marker` turns it back into the unreadable value.

A value with a recorded kind (spec 266) carries the marker the live row of that revision had: ``rdf_props.vmark`` (the
node marker letter) and ``rdf_edges.qmarks`` (``{leaf: letter}`` as JSON). The live markers (``^IVG.PropType``,
``^IVG.QualType``) are not the revision's, so the as-of readers ``CY_TYPED_AT`` and ``CY_RPROP_AT`` take these columns
as arguments.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

from iris_vector_graph.typed_kinds import node_marker, node_stored, rel_marker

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
        "%EXACT NOT NULL, val VARCHAR(64000) %EXACT, val_key VARCHAR(128) %EXACT, vmark VARCHAR(1), "
        'CONSTRAINT pk_props PRIMARY KEY (graph_id, s, "key"))'
    ),
    "rdf_edges": (
        "CREATE GLOBAL TEMPORARY TABLE {s}.rdf_edges("
        "edge_id BIGINT IDENTITY PRIMARY KEY, graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '', "
        "s VARCHAR(256) %EXACT NOT NULL, p VARCHAR(128) %EXACT NOT NULL, o_id VARCHAR(256) %EXACT NOT NULL, "
        "qualifiers %Library.DynamicObject, ekey INTEGER NOT NULL DEFAULT 0, qmarks VARCHAR(4000), "
        "CONSTRAINT u_spo UNIQUE (s, p, o_id, graph_id, ekey))"
    ),
}

#: The columns spec 266 added, which tables an earlier release made lack: table -> (column, type).
_ADDED = {"rdf_props": ("vmark", "VARCHAR(1)"), "rdf_edges": ("qmarks", "VARCHAR(4000)")}
#: One column of each table, the added ones where there are: all four present means the tables are ready.
_READY_COLUMNS = (("nodes", "node_id"), ("rdf_labels", "label"), ("rdf_props", "vmark"), ("rdf_edges", "qmarks"))

_INSERT = {
    "nodes": "INSERT INTO {s}.nodes (node_id, graph_id) VALUES (?, ?)",
    "rdf_labels": "INSERT INTO {s}.rdf_labels (graph_id, s, label) VALUES (?, ?, ?)",
    "rdf_props": 'INSERT INTO {s}.rdf_props (graph_id, s, "key", val, val_key, vmark) VALUES (?, ?, ?, ?, ?, ?)',
    "rdf_edges": (
        "INSERT INTO {s}.rdf_edges (graph_id, s, p, o_id, qualifiers, ekey, qmarks) VALUES (?, ?, ?, ?, ?, ?, ?)"
    ),
}

_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\Z")


def _graph(g) -> str:
    return "" if g is None else str(g)


def _node_value(val: Any) -> Tuple[Any, str, Any]:
    """``(val, val_key, vmark)`` of a node value's row. A value with a recorded kind (spec 266) is stored as the typed
    node writer binds it (typed_kinds.node_stored: an integer an IRIS integer, a float a ``$DOUBLE``, which filters
    compare and sort by value) with the marker that writer sets (typed_kinds.node_marker), so the readers type it as
    they type the live row; -0.0, which a bound ``$DOUBLE`` stores as 0, is its FloatText with marker F, as a ledger
    commit stores it. An untyped one is its text, as 4.8.0 stored it, with no marker."""
    if val is UNREADABLE:
        return MARKER, MARKER[:128], None
    kind = kind_of(val)
    if kind is None:
        v = "" if val is None else str(val)
        return v, v[:128], None
    if kind == "float" and str(val) == "-0.0":
        # a bound -0.0 is stored as 0: as a ledger commit stores it (data-model.md), its FloatText with marker F
        return "-0.0", "-0.0", "F"
    value = value_of(str(val), kind)
    stored = node_stored(kind, value)
    return stored, (stored if isinstance(stored, str) else str(val))[:128], node_marker(kind, value)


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


def _qualifier_marks(quals: Dict[str, Any]) -> Any:
    """The row's leaf markers as JSON ``{leaf: letter}`` (typed_kinds.rel_marker of each typed leaf), None for none."""
    marks = {}
    for k, text in quals.items():
        kind = None if text is UNREADABLE else kind_of(text)
        if kind is None:
            continue
        mark = rel_marker(kind, value_of(str(text), kind))
        if mark:
            marks[k] = mark
    return json.dumps(marks, sort_keys=True) if marks else None


def rows_have_marks(rows: Dict[str, List[Tuple]]) -> bool:
    """Whether any row of :func:`state_rows` carries a marker: only then does an as-of read need the marker readers."""
    return any(r[5] for r in rows["rdf_props"]) or any(r[6] for r in rows["rdf_edges"])


def state_rows(state) -> Dict[str, List[Tuple]]:
    """The rows of the four tables for a reconstructed ``GraphState``.

    nodes ``(node_id, graph_id)``; rdf_labels ``(graph_id, s, label)``; rdf_props ``(graph_id, s, key, val, val_key,
    vmark)``; rdf_edges ``(graph_id, s, p, o_id, qualifiers, ekey, qmarks)``."""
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
        qualifiers = json.dumps(quals, ensure_ascii=False) if quals else None
        edges.append((_graph(st.graph), st.s, st.p, st.o, qualifiers, 0, _qualifier_marks(st.quals)))
    for (s, p, o, g) in state.unreadable_rels:
        edges.append((_graph(g), s, p, o, None, 0, None))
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
                ready = " OR ".join("(TABLE_NAME = ? AND COLUMN_NAME = ?)" for _ in _READY_COLUMNS)
                cur.execute(
                    f"SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE UPPER(TABLE_SCHEMA) = ? AND ({ready})",
                    [SCHEMA.upper(), *(x for pair in _READY_COLUMNS for x in pair)],
                )
                row = cur.fetchone()
                if row is not None and int(row[0]) == len(_READY_COLUMNS):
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
                    elif table in _ADDED:
                        self._add_column(cur, table, *_ADDED[table])
            except Exception as e:
                raise AsOfUnsupportedError(self._cannot_make(e)) from e
        finally:
            cur.close()

    @staticmethod
    def _add_column(cur, table: str, column: str, sql_type: str) -> None:
        """Add a column spec 266 added to a table an earlier release made, unless it is there."""
        cur.execute(
            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE UPPER(TABLE_SCHEMA) = ? AND TABLE_NAME = ? "
            "AND COLUMN_NAME = ?",
            [SCHEMA.upper(), table, column],
        )
        have = cur.fetchone()
        if have is None or int(have[0]) == 0:
            cur.execute(f"ALTER TABLE {SCHEMA}.{table} ADD COLUMN {column} {sql_type}")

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
        return self.load_rows(state_rows(state))

    def load_rows(self, rows: Dict[str, List[Tuple]]) -> int:
        """:meth:`load` of rows :func:`state_rows` made."""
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
