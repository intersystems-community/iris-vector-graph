"""Spec 266: the row readers CY_TYPED_ID and CY_SORT_ID read each rdf_props table in the layout its own namespace stores
it in, in one process that visits several namespaces and schemas.

Each reader takes the row's %ID and reads graph_id, s, key and val from the table's data global at the slots
Graph.KG.Cypher.TypedProps.RowLayout finds in the compiled storage. The layout is kept per process, and a
process-private global is shared by every namespace the process visits, so it is kept under ($Namespace, table). Two
layouts are built here:

* fresh: the IVG install of `IVG_R266_NS` (graphid, s, key, val, valkey);
* legacy: 3.2.0's frozen `rdf_props` DDL (s, key, val; tests/fixtures/snapshots/ivg-3.2.0.ddl.json) with the graph_id
  column 4.x's migration adds after it, so graph_id is the last slot. `IVG_R266_LEGACY_NS`'s Graph_KG.rdf_props is
  rebuilt so (the namespace is this file's own), and a RAG schema in `IVG_R266_NS` holds a RAG.rdf_props built the same
  way, read by the RAG-schema functions, whose text the schema rewrite names RAG.rdf_props.

One ObjectScript process reads the fresh table, switches to the legacy namespace, reads its table, switches back and
reads both of the first namespace's tables; one DB-API connection reads Graph_KG's and RAG's tables of one namespace in
turn. Every answer is written out from the spec's rules (data-model.md), not read from the reader under test: a marker
"S" on text that can carry one makes the string a marked string, a stored integer or double reads as its number, and a
marker on text that cannot carry one is never looked up.

    IVG_R266_NS=IVG470R1 IVG_R266_LEGACY_NS=IVG470R2 IVG_PORT=31972 pytest tests/e2e/test_266_typed_read_layouts_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds as tk
from iris_vector_graph.schema import GraphSchema
from tests.e2e import scratch_vars

pytestmark = [pytest.mark.e2e, scratch_vars.requires("IVG_R266_NS", "IVG_R266_LEGACY_NS")]

NS = os.environ.get("IVG_R266_NS", "")
LEGACY_NS = os.environ.get("IVG_R266_LEGACY_NS", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
REPO = Path(__file__).resolve().parents[2]
TAG = "v266lay"
NUL, MARK = "\x00", "\x01"

#: (key, stored value, marker letter or None, CY_TYPED_ID's answer)
ROWS = [
    ("s_true", "true", "S", MARK + "Strue"),
    ("b_true", "true", None, "true"),
    ("s_list", "[1, 2]", "S", MARK + "S[1, 2]"),
    ("l_list", "[1, 2]", None, "[1, 2]"),
    ("i_30", 30, None, MARK + "N30"),
    ("f_2_5", 2.5, None, MARK + "D2.5"),
    ("s_alice", "Alice", None, "Alice"),
    ("s_alice_m", "Alice", "S", "Alice"),  # a marker on text that cannot carry one is never read
]
#: the table each case reads, the node its rows belong to, and the functions' schema
TABLES = {
    "fresh": (NS, "Graph_KG", TAG + ":fresh"),
    "legacy": (LEGACY_NS, "Graph_KG", TAG + ":legacy"),
    "rag": (NS, "RAG", TAG + ":rag"),
}
READERS = ("CY_TYPED_ID", "CY_SORT_ID", "CY_SORT_T", "CY_SORT_KEY")


def _connect(ns):
    import iris

    return iris.connect("localhost", PORT, ns, os.environ.get("IRIS_USERNAME", "_SYSTEM"),
                        os.environ.get("IRIS_PASSWORD", "SYS"))


def _legacy_ddl(schema):
    """3.2.0's CREATE TABLE of rdf_props in `schema`, then the graph_id column a 4.x migration appends."""
    statements = json.loads((REPO / "tests/fixtures/snapshots/ivg-3.2.0.ddl.json").read_text())["statements"]
    create = [s for s in statements if s.upper().startswith("CREATE TABLE") and "rdf_props(" in s]
    assert len(create) == 1, create
    return [create[0].replace("Graph_KG.", f"{schema}."), f"ALTER TABLE {schema}.rdf_props ADD graph_id VARCHAR(256)"]


def _install_readers(cur, schema):
    """This checkout's reader functions (and what CY_SORT_ID calls) in `schema`, as initialize_schema writes them."""
    for ddl in GraphSchema.get_procedures_sql_list(schema):
        head = ddl.split("LANGUAGE", 1)[0]
        if any(f"FUNCTION {schema}.{name}(" in head for name in READERS):
            cur.execute(ddl.strip())


def _table_exists(cur, schema):
    cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? AND TABLE_NAME = 'rdf_props'",
                [schema])
    return int(cur.fetchone()[0]) > 0


def _storage_order(cur, schema):
    """The table's columns in the order its storage holds them (the slot of each), from the class dictionary."""
    cur.execute("SELECT Name FROM %Dictionary.CompiledClass WHERE SqlSchemaName = ? AND SqlTableName = 'rdf_props'",
                [schema])
    cls = cur.fetchone()[0]
    cur.execute("SELECT Value FROM %Dictionary.CompiledStorageDataValue WHERE parent %STARTSWITH ? "
                "ORDER BY CAST(Name AS INT)", [f"{cls}||Default||"])
    return [(r[0] or "").lower() for r in cur.fetchall()]  # a dropped column's empty Value reads as None


def _fill(conn, native, schema, node):
    cur = conn.cursor()
    cur.execute(f"DELETE FROM {schema}.rdf_props WHERE s = ?", [node])
    for key, val, marker, _ in ROWS:
        cur.execute(f'INSERT INTO {schema}.rdf_props (s, "key", val, graph_id) VALUES (?, ?, ?, ?)', [node, key, val, ""])
        native.kill("^IVG.PropType", NUL, node, key)
        if marker:
            native.set(marker, "^IVG.PropType", NUL, node, key)
    conn.commit()
    cur.execute(f'SELECT "key", %ID FROM {schema}.rdf_props WHERE s = ?', [node])
    return dict(cur.fetchall())


@pytest.fixture(scope="module")
def world():
    import iris

    made = {}
    conns = {}
    try:
        for ns in (NS, LEGACY_NS):
            conn = _connect(ns)
            conns[ns] = (conn, iris.createIRIS(conn))
        conn, native = conns[NS]
        cur = conn.cursor()
        if _table_exists(cur, "RAG"):
            pytest.fail(f"{NS} already has a RAG.rdf_props: name a namespace with no RAG schema in IVG_R266_NS")
        for sql in _legacy_ddl("RAG"):
            cur.execute(sql)
        made["rag"] = True
        _install_readers(cur, "Graph_KG")
        _install_readers(cur, "RAG")
        conn.commit()
        lconn, lnative = conns[LEGACY_NS]
        lcur = lconn.cursor()
        if _storage_order(lcur, "Graph_KG")[0] != "s":  # this file's namespace: rebuilt in the legacy layout once
            lcur.execute("DROP TABLE Graph_KG.rdf_props")
            for sql in _legacy_ddl("Graph_KG"):
                lcur.execute(sql)
        _install_readers(lcur, "Graph_KG")
        lconn.commit()
        ids = {}
        for case, (ns, schema, node) in TABLES.items():
            c, n = conns[ns]
            ids[case] = _fill(c, n, schema, node)
        yield {"conns": conns, "ids": ids}
    finally:
        if NS in conns:
            conn, native = conns[NS]
            cur = conn.cursor()
            for case, (ns, schema, node) in TABLES.items():
                if ns in conns:
                    conns[ns][1].kill("^IVG.PropType", NUL, node)
            if LEGACY_NS in conns:
                lconn = conns[LEGACY_NS][0]
                lconn.cursor().execute("DELETE FROM Graph_KG.rdf_props WHERE s = ?", [TABLES["legacy"][2]])
                lconn.commit()
            cur.execute("DELETE FROM Graph_KG.rdf_props WHERE s = ?", [TABLES["fresh"][2]])
            if made.get("rag"):
                for name in READERS:
                    cur.execute(f"DROP FUNCTION RAG.{name}")
                cur.execute("DROP TABLE RAG.rdf_props")
            conn.commit()
        for conn, _ in conns.values():
            conn.close()


def _sort_oracle(conn, schema, node):
    """CY_SORT_T of each row's stored value and the marker a reader looks up for it (none for text that cannot carry
    one, typed_kinds.node_guard), written out here: no row reader involved."""
    cur = conn.cursor()
    out = {}
    for key, val, marker, _ in ROWS:
        read = marker if tk.node_guard(val) else None
        cur.execute(f'SELECT {schema}.CY_SORT_T(val, ?) FROM {schema}.rdf_props WHERE s = ? AND "key" = ?',
                    [read, node, key])
        out[key] = cur.fetchone()[0]
    return out


def test_the_layouts_differ(world):
    """The premise: the two tables store graph_id, s, key and val at other slots."""
    fresh = _storage_order(world["conns"][NS][0].cursor(), "Graph_KG")
    legacy = _storage_order(world["conns"][LEGACY_NS][0].cursor(), "Graph_KG")
    rag = _storage_order(world["conns"][NS][0].cursor(), "RAG")
    assert fresh[:4] == ["graphid", "s", "key", "val"], fresh
    assert legacy == rag == ["s", "key", "val", "graphid"], (legacy, rag)


def _process_lines(world):
    """ObjectScript for one process: each table's answers as a JSON line, in the order fresh, legacy, rag, fresh."""
    lines = []
    for step, case in enumerate(("fresh", "legacy", "rag", "fresh")):
        ns, schema, node = TABLES[case]
        lines.append(f'set $Namespace = "{ns}"')
        lines.append(
            f'set o = {{}}, rs = ##class(%SQL.Statement).%ExecDirect(, "SELECT ""key"", {schema}.CY_TYPED_ID(%ID), '
            f"{schema}.CY_SORT_ID(%ID) FROM {schema}.rdf_props WHERE s = '{node}'\") "
            f"while rs.%Next() {{ do o.%Set(rs.%GetData(1), [(rs.%GetData(2)), (rs.%GetData(3))]) }} "
            f'write "<<{step}:", $Namespace, ":", rs.%SQLCODE, ":", o.%ToJSON(), ":{step}>>", !'
        )
    return lines


def test_one_process_reads_each_namespace_in_its_own_layout(world):
    from tests.helpers.iris_lines import session

    out = session(_process_lines(world), NS)
    sorts = {case: _sort_oracle(world["conns"][ns][0], schema, node) for case, (ns, schema, node) in TABLES.items()}
    for step, case in enumerate(("fresh", "legacy", "rag", "fresh")):
        ns = TABLES[case][0]
        head = f"<<{step}:{ns}:"
        assert head in out, out
        body = out[out.index(head) + len(head):out.index(f":{step}>>")]
        code, _, doc = body.partition(":")
        assert code in ("0", "100"), body
        got = json.loads(doc)
        assert {k: v[0] for k, v in got.items()} == {k: want for k, _, _, want in ROWS}, (case, got)
        assert {k: v[1] for k, v in got.items()} == sorts[case], (case, got)


@pytest.mark.parametrize("first", ["Graph_KG", "RAG"])
def test_one_connection_reads_both_schemas_tables(world, first):
    """A DB-API connection (one server process) reads Graph_KG's and RAG's rdf_props of one namespace in turn: the
    layout is kept per table, so the second read is not given the first's slots."""
    conn = world["conns"][NS][0]
    cur = conn.cursor()
    order = [first, "RAG" if first == "Graph_KG" else "Graph_KG"]
    for schema in order:
        node = TABLES["rag" if schema == "RAG" else "fresh"][2]
        cur.execute(f'SELECT "key", {schema}.CY_TYPED_ID(%ID) FROM {schema}.rdf_props WHERE s = ?', [node])
        assert dict(cur.fetchall()) == {k: want for k, _, _, want in ROWS}, schema


def test_the_layout_is_kept_per_namespace_and_table(world):
    """After the process reads, its cache holds one entry per (namespace, table), each the table's own slots."""
    from tests.helpers.iris_lines import session

    lines = _process_lines(world) + [
        f'set $Namespace = "{NS}"',
        'set n = "", t = "" for { set n = $Order(^||IVG.TypedRead("L", n)) quit:n=""  '
        'for { set t = $Order(^||IVG.TypedRead("L", n, t), 1, l) quit:t=""  '
        'write "<<C:", n, "|", t, "|", $ListToString($List(l, 2, 5)), ":C>>", ! } }',
    ]
    out = session(lines, NS)
    got = set()
    rest = out
    while "<<C:" in rest:
        rest = rest[rest.index("<<C:") + 4:]
        got.add(rest[:rest.index(":C>>")])
    assert f"{NS}|Graph_KG.rdf_props|1,2,3,4" in got, out
    assert f"{LEGACY_NS}|Graph_KG.rdf_props|4,1,2,3" in got, out
    assert f"{NS}|RAG.rdf_props|4,1,2,3" in got, out


def test_a_dropped_column_leaves_the_layout_readable(world):
    """ALTER TABLE ... DROP COLUMN leaves the column's storage slot with an empty Value. The readers still answer,
    from the slots the other columns keep (seq-gw1: <SUBSCRIPT>RowLayout+14 on every CY_TYPED_ID call after a test
    dropped val_key). tests/unit/test_266_row_layout_empty_slot.py holds the guard."""
    conn, _ = world["conns"][NS]
    cur = conn.cursor()
    schema, node = "IVGDROP", TAG + ":dropped"
    if _table_exists(cur, schema):
        pytest.fail(f"{NS} already has an {schema}.rdf_props")
    try:
        create, add_graph = _legacy_ddl(schema)
        cur.execute(create)
        cur.execute(f"ALTER TABLE {schema}.rdf_props ADD dropme VARCHAR(64)")
        cur.execute(add_graph)
        cur.execute(f"ALTER TABLE {schema}.rdf_props DROP COLUMN dropme")
        _install_readers(cur, schema)
        conn.commit()
        order = _storage_order(cur, schema)
        assert "" in order and "dropme" not in order, order  # the premise: an empty slot
        cur.execute(f'INSERT INTO {schema}.rdf_props (s, "key", val, graph_id) VALUES (?, ?, ?, ?)',
                    [node, "i_30", 30, ""])
        conn.commit()
        cur.execute(f'SELECT "key", {schema}.CY_TYPED_ID(%ID) FROM {schema}.rdf_props WHERE s = ?', [node])
        assert dict(cur.fetchall()) == {"i_30": MARK + "N30"}
        slots = order.index("graphid") + 1, order.index("s") + 1, order.index("key") + 1, order.index("val") + 1
        import iris

        layout = iris.createIRIS(conn).classMethodValue("Graph.KG.Cypher.TypedProps", "RowLayoutText",
                                                        f"{schema}.rdf_props")
        assert layout.split("|")[1:] == [str(s) for s in slots], (layout, order)
    finally:
        conn.rollback()
        if _table_exists(cur, schema):
            for name in READERS:
                cur.execute(f"DROP FUNCTION {schema}.{name}")
            cur.execute(f"DROP TABLE {schema}.rdf_props")
        conn.commit()
