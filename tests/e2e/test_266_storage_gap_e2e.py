"""Spec 266 gate R (seq-gw1): typed reads and writes on rdf_props and rdf_edges whose storage has a gap.

``ALTER TABLE ... DROP COLUMN`` leaves the column's slot in the class's storage with an empty Value. USER's
Graph.KG.rdfprops held 1=s 2=key 3=val 4= 5=graphid 6= 7= 8= 9=valkey, and every CY_TYPED_ID read there stopped
with <SUBSCRIPT>RowLayout+14 (TypedProps.RowLayout subscripted its slot map by the Value). Here both tables get a gap
(ADD two columns, DROP the first: an empty slot with a live one after it), then the typed surfaces answer by value
and kind: Cypher RETURN, WHERE, ORDER BY, get_node, relationship properties, and a ledger commit with its verify.
The same-text typed SET (PropWrite.SetVal's in-place write) is refused there, as 4.8.0 refuses it: a strict xfail.

The gap is permanent, so the namespace is the gate's ``gap266`` group's, exclusive:

    IVG_R266_GAP_NS=IVG470GP1 IVG_PORT=31972 pytest tests/e2e/test_266_storage_gap_e2e.py
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import scratch_vars
from tests.e2e import typed266_us4 as u4

NS = os.environ.get("IVG_R266_GAP_NS", "")
P = "v266gap_"
LABEL = "T266GAP"
REL = "R266GAP"

pytestmark = [pytest.mark.e2e, scratch_vars.requires("IVG_R266_GAP_NS")]


def _storage_order(cur, table):
    cur.execute("SELECT Name FROM %Dictionary.CompiledClass WHERE SqlSchemaName = 'Graph_KG' AND SqlTableName = ?",
                [table])
    cls = cur.fetchone()[0]
    cur.execute("SELECT Value FROM %Dictionary.CompiledStorageDataValue WHERE parent %STARTSWITH ? "
                "ORDER BY CAST(Name AS INT)", [f"{cls}||Default||"])
    return [(r[0] or "").lower() for r in cur.fetchall()]


def _gap(conn, table):
    cur = conn.cursor()
    try:
        order = _storage_order(cur, table)
        if "" not in order:  # once per namespace: the gap stays
            cur.execute(f"ALTER TABLE Graph_KG.{table} ADD gap266a VARCHAR(16)")
            cur.execute(f"ALTER TABLE Graph_KG.{table} ADD gap266b VARCHAR(16)")
            cur.execute(f"ALTER TABLE Graph_KG.{table} DROP COLUMN gap266a")
            conn.commit()
        return _storage_order(cur, table)
    finally:
        cur.close()


@pytest.fixture(scope="module")
def world():
    ddl = u4.connect(NS)  # its own connection: the gap is made before any process caches a layout
    try:
        orders = {t: _gap(ddl, t) for t in ("rdf_props", "rdf_edges")}
    finally:
        ddl.close()
    w = u4.World(P, ns=NS)
    w.reset()
    yield w, orders
    w.close()


def _rows(w, cypher, params=None):
    res = w.engine.execute_cypher(cypher, params or {})
    assert not getattr(res, "error", None), res.error
    return [list(r) for r in res.rows]


def test_both_tables_have_a_gap(world):
    _, orders = world
    for table, order in orders.items():
        i = order.index("")
        assert "gap266b" in order[i:], (table, order)  # an empty slot with a live column after it
        assert "gap266a" not in order, (table, order)
        for col in ("graphid", "s", "val" if table == "rdf_props" else "oid"):  # storage holds property names
            assert col in order, (table, order)


def test_return_answers_each_value_as_its_kind(world):
    w, _ = world
    n = P + "kinds"
    assert w.engine.create_node(n, [LABEL], {"i": 30, "f": 2.5, "s": "30", "b": True, "l": [1, 2]})
    got = _rows(w, f"MATCH (n:{LABEL}) WHERE n.id = $id RETURN n.i, n.f, n.s, n.b, n.l", {"id": n})
    assert got == [[30, 2.5, "30", True, [1, 2]]], got
    assert [type(v) for v in got[0][:4]] == [int, float, str, bool], got


def test_where_compares_by_kind(world):
    w, _ = world
    n = P + "where"
    assert w.engine.create_node(n, [LABEL], {"w_i": 30, "w_s": "30"})
    base = f"MATCH (n:{LABEL}) WHERE n.id = $id AND "
    assert _rows(w, base + "n.w_i = 30 RETURN count(n)", {"id": n}) == [[1]]
    assert _rows(w, base + "n.w_s = '30' RETURN count(n)", {"id": n}) == [[1]]
    assert _rows(w, base + "n.w_s = 30 RETURN count(n)", {"id": n}) == [[0]]
    assert _rows(w, base + "n.w_i > 9 RETURN count(n)", {"id": n}) == [[1]]


def test_order_by_sorts_numbers_as_numbers(world):
    w, _ = world
    for k, v in (("o9", 9), ("o10", 10), ("o100", 100)):
        assert w.engine.create_node(P + k, [LABEL + "O"], {"v": v})
    got = _rows(w, f"MATCH (n:{LABEL}O) RETURN n.v ORDER BY n.v")
    assert got == [[9], [10], [100]], got  # as text: 10, 100, 9


@pytest.mark.xfail(strict=True, reason="next release: PropWrite.Layout refuses a gapped rdf_props, as 4.8.0 does")
def test_the_same_text_typed_set_writes_in_place(world):
    """SET n.p = toInteger(n.p) over the string '30': PropWrite.SetVal writes the integer into val's slot. It refuses
    any layout but graphid,s,key,val,valkey (docs/KNOWN_ISSUES.md, "After a column of rdf_props is dropped"); the fix
    is on branch 266-propwrite-layout-next."""
    w, _ = world
    n = P + "retype"
    assert w.engine.create_node(n, [LABEL], {"p": "30"})
    _rows(w, f"MATCH (n:{LABEL}) WHERE n.id = $id SET n.p = toInteger(n.p)", {"id": n})
    got = _rows(w, f"MATCH (n:{LABEL}) WHERE n.id = $id RETURN n.p", {"id": n})
    assert got == [[30]] and type(got[0][0]) is int, got
    assert w.node_read(n, "p") == (True, "integer", 30), w.node_read(n, "p")


def test_get_node_answers_typed_values(world):
    w, _ = world
    n = P + "get"
    assert w.engine.create_node(n, [LABEL], {"g_i": 7, "g_s": "7", "g_f": 0.5})
    node = w.engine.get_node(n)
    assert node is not None and LABEL in node["labels"], node
    assert (node["g_i"], node["g_s"], node["g_f"]) == (7, "7", 0.5), node
    assert (type(node["g_i"]), type(node["g_s"])) == (int, str), node


def test_relationship_properties_on_the_gapped_edges_table(world):
    w, _ = world
    a, b = P + "ra", P + "rb"
    assert w.engine.create_node(a, [LABEL]) and w.engine.create_node(b, [LABEL])
    _rows(w, f"MATCH (a:{LABEL}), (b:{LABEL}) WHERE a.id = $a AND b.id = $b "
             f"CREATE (a)-[:{REL} {{q_i: 30, q_s: '30', q_f: 2.5}}]->(b)", {"a": a, "b": b})
    got = _rows(w, f"MATCH (a)-[r:{REL}]->(b) WHERE a.id = $a RETURN r.q_i, r.q_s, r.q_f", {"a": a})
    assert got == [[30, "30", 2.5]], got
    assert [type(v) for v in got[0]] == [int, str, float], got
    assert _rows(w, f"MATCH (a)-[r:{REL}]->(b) WHERE a.id = $a AND r.q_s = 30 RETURN count(r)", {"a": a}) == [[0]]
    assert _rows(w, f"MATCH (a)-[r:{REL}]->(b) WHERE a.id = $a AND r.q_i = 30 RETURN count(r)", {"a": a}) == [[1]]


def test_the_ledger_writes_and_verifies_on_gapped_tables(world):
    w, _ = world
    w.reset()  # the cases above wrote outside the ledger: verify would report those rows as a divergence
    a, b = P + "la", P + "lb"
    w.commit(lambda c: (c.create_node(a, [LABEL], {"k": 30, "t": "30"}), c.create_node(b, [LABEL])))
    w.commit(lambda c: c.create_relationship(a, REL, b, {"k": 0.5, "t": "1"}))
    w.commit(lambda c: c.set_property(a, "t", 31))
    assert w.node_read(a, "k") == (True, "integer", 30), w.node_read(a, "k")
    assert w.node_read(a, "t") == (True, "integer", 31), w.node_read(a, "t")
    # {id: ...} matches node_id: a ledger create_node stores no id property, so WHERE a.id = $a finds none
    got = _rows(w, f"MATCH (a {{id: $a}})-[r:{REL}]->(b) RETURN r.k, r.t", {"a": a})
    assert got == [[0.5, "1"]], got
    report = w.ledger.verify()
    assert report.ok, report
