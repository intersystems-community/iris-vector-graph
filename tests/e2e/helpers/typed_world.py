"""The scratch namespace the spec 266 storage E2E files share: a connection, a Native API handle and an engine on the
namespace's IVG Schema (RAG in the gate's namespace), with SQL helpers and per-prefix cleanup.

Every file names its rows with a prefix of its own and removes only those (rows, then markers), so the files can share
the gate's namespace one after another.
"""

from __future__ import annotations

import re
from typing import List, Optional

from tests.e2e import ns460alt as alt
from tests.e2e.helpers import typed_markers as tm


class TypedWorld:
    def __init__(self, prefix: str):
        import iris

        from iris_vector_graph import IRISGraphEngine

        self.prefix = prefix
        self.conn = alt.connect()
        self.native = iris.createIRIS(self.conn)
        self.schema = self.native.get("^IVG.Deploy", "schema") or "Graph_KG"
        self.engine = IRISGraphEngine(self.conn, namespace=alt.NS, schema_prefix=self.schema, embedding_dimension=alt.DIM)

    # ------------------------------------------------------------------ SQL
    def t(self, table: str) -> str:
        return f"{self.schema}.{table}"

    def sql(self, sql: str, params: Optional[list] = None, commit: bool = True) -> List[tuple]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params or [])
            try:
                rows = [tuple(r) for r in cur.fetchall()]
            except Exception:  # noqa: BLE001 - a statement with no result set
                rows = []
        finally:
            cur.close()
        if commit:
            self.conn.commit()
        return rows

    def refused(self, sql: str, params: Optional[list] = None) -> tuple:
        """(SQLCODE, message) of a statement IRIS refuses; the connection is rolled back after it."""
        try:
            self.sql(sql, params)
        except Exception as exc:  # noqa: BLE001 - the refusal is what is asked for
            self.conn.rollback()
            text = str(exc)
            code = re.search(r"SQLCODE: <(-?\d+)>", text)
            return (int(code.group(1)) if code else None, text)
        raise AssertionError(f"IRIS accepted: {sql} {params}")

    def call(self, method: str, *args, cls: str = "Graph.KG.TypedStore"):
        """The class method's answer ("" for the None the Native API hands back for an empty string)."""
        value = self.native.classMethodValue(cls, method, *args)
        return "" if value is None else value

    # ------------------------------------------------------------------ rows
    def node(self, nid: str, graph: str = "") -> None:
        self.engine.create_node(nid, graph=graph or None)

    def prop(self, s: str, key: str, val, graph: str = "") -> int:
        """Insert one rdf_props row, answering its %ID."""
        self.sql(f'INSERT INTO {self.t("rdf_props")} (graph_id, s, "key", val) VALUES (?, ?, ?, ?)', [graph, s, key, val])
        return self.prop_id(s, key, graph)

    def prop_id(self, s: str, key: str, graph: str = "") -> int:
        rows = self.sql(
            f'SELECT %ID FROM {self.t("rdf_props")} WHERE s = ? AND "key" = ? AND COALESCE(graph_id, \'\') = ?',
            [s, key, graph],
        )
        assert len(rows) == 1, rows
        return int(rows[0][0])

    def edge(self, s: str, p: str, o: str, quals: str, graph: str = "", ekey: int = 0) -> int:
        self.sql(
            f"INSERT INTO {self.t('rdf_edges')} (graph_id, s, p, o_id, qualifiers, ekey) VALUES (?, ?, ?, ?, ?, ?)",
            [graph, s, p, o, quals, ekey],
        )
        rows = self.sql(
            f"SELECT edge_id FROM {self.t('rdf_edges')} WHERE s = ? AND p = ? AND o_id = ? AND COALESCE(graph_id, '') = ?",
            [s, p, o, graph],
        )
        assert len(rows) == 1, rows
        return int(rows[0][0])

    def wipe(self) -> None:
        like = self.prefix + "%"
        for table, col in (("rdf_edges", "s"), ("rdf_props", "s"), ("rdf_labels", "s"), ("nodes", "node_id")):
            self.sql(f"DELETE FROM {self.t(table)} WHERE {col} LIKE ?", [like])
        tm.kill_markers_for(self.native, self.prefix)

    def close(self) -> None:
        try:
            self.wipe()
        finally:
            self.conn.close()
