"""Spec 266 T003: the legacy-namespace builder writes the value-kind fixture through the released 4.8.0 wheel.

The namespace is made anew, set up by 4.8.0's own ``initialize_schema()`` (classes from the wheel), and written by
4.8.0's writers (tests/e2e/helpers/legacy_480.py). The assertions are on the stored rows, with the answers the spec
and its inventory document for 4.8.0 (spec Background; data-model.md "The 4.8.0 reading of bytes"; inventory 1b rows
E10 and E13), never with what a read through IVG answers:

* a node's string ``'true'`` and boolean ``true`` are the same bytes, so are ``''`` and ``"\\u0000"``;
* a Cypher-created relationship stores a number as a JSON string (E10), a ``create_edge`` stores it as a number (E1);
* a Cypher ``SET r.p = 1.0`` stores the JSON number ``1`` (E13).

    IVG_NS_IVG470TLG=IVG470T1 pytest tests/e2e/test_266_legacy_480_e2e.py
"""

from __future__ import annotations

import json
import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import legacy_480

NS = os.environ.get("IVG_NS_IVG470TLG", "")
GRAPH = "g266"

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TLG")]


@pytest.fixture(scope="module")
def legacy():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    try:
        init = legacy_480.initialize_schema(NS)
        written = {None: legacy_480.write_fixture(NS, prefix="t266d"),
                   GRAPH: legacy_480.write_fixture(NS, prefix="t266n", graph=GRAPH)}
        conn = ns262.connect(NS)
        try:
            yield conn, init, written
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def _val(conn, graph, node_id):
    """The stored values of `p`: the text, or "$Char(0)" for the one byte IRIS stores both '' and "\\u0000" as (the
    driver hands either back as '')."""
    cur = conn.cursor()
    try:
        if graph is None:
            cur.execute("SELECT val, CASE WHEN val = CHAR(0) THEN 1 ELSE 0 END FROM Graph_KG.rdf_props "
                        "WHERE s = ? AND \"key\" = 'p' AND (graph_id IS NULL OR graph_id = '')", [node_id])
        else:
            cur.execute("SELECT val, CASE WHEN val = CHAR(0) THEN 1 ELSE 0 END FROM Graph_KG.rdf_props "
                        "WHERE s = ? AND \"key\" = 'p' AND graph_id = ?",
                        [node_id, graph])
        return ["$Char(0)" if r[1] == 1 else r[0] for r in cur.fetchall()]
    finally:
        cur.close()


def _quals(conn, graph, s, o):
    cur = conn.cursor()
    try:
        if graph is None:
            cur.execute("SELECT qualifiers FROM Graph_KG.rdf_edges WHERE s = ? AND o_id = ? AND p = 'T266R' "
                        "AND (graph_id IS NULL OR graph_id = '')", [s, o])
        else:
            cur.execute("SELECT qualifiers FROM Graph_KG.rdf_edges WHERE s = ? AND o_id = ? AND p = 'T266R' "
                        "AND graph_id = ?", [s, o, graph])
        rows = cur.fetchall()
        assert len(rows) == 1, rows
        return json.loads(rows[0][0]) if rows[0][0] else {}
    finally:
        cur.close()


def _id(written, graph, store, writer, case):
    entry = written[graph][store][writer][case]
    assert entry["error"] is None, f"4.8.0 {writer} refused {case}: {entry['error']}"
    return entry["id"]


def test_the_namespace_holds_4_8_0s_classes(legacy):
    conn, init, _ = legacy
    assert init["fingerprint"], "4.8.0 recorded no class fingerprint"
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM %Dictionary.CompiledClass WHERE Name = 'Graph.KG.TypedStore'")
    assert cur.fetchone()[0] == 0, "a 4.9.0 class is in a namespace only 4.8.0 set up"
    cur.execute("SELECT COUNT(*) FROM %Dictionary.CompiledClass WHERE Name = 'Graph.KG.PropWrite'")
    assert cur.fetchone()[0] == 1
    cur.close()


@pytest.mark.parametrize("graph", [None, GRAPH], ids=["default", "named"])
@pytest.mark.parametrize("writer", ["create_node", "store_node", "bulk_create_nodes", "cypher_create", "cypher_set"])
def test_node_strings_share_bytes_with_the_kind_they_spell(legacy, writer, graph):
    conn, _, written = legacy
    t = _val(conn, graph, _id(written, graph, "node", writer, "str_true"))
    b = _val(conn, graph, _id(written, graph, "node", writer, "bool_true"))
    assert t == b == ["true"]
    z = _val(conn, graph, _id(written, graph, "node", writer, "str_nul"))
    e = _val(conn, graph, _id(written, graph, "node", writer, "str_empty"))
    assert z == e == ["$Char(0)"]
    assert _val(conn, graph, _id(written, graph, "node", writer, "str_1")) == ["1"]


@pytest.mark.parametrize("graph", [None, GRAPH], ids=["default", "named"])
def test_a_null_writes_no_row(legacy, graph):
    conn, _, written = legacy
    for writer in ("create_node", "store_node", "bulk_create_nodes", "cypher_create"):
        assert _val(conn, graph, _id(written, graph, "node", writer, "null")) == [], writer


@pytest.mark.parametrize("graph", [None, GRAPH], ids=["default", "named"])
def test_relationship_numbers_as_each_writer_stores_them(legacy, graph):
    conn, _, written = legacy
    s, _p, o = _id(written, graph, "edge", "create_edge", "float_0_95")
    assert _quals(conn, graph, s, o) == {"p": 0.95}  # E1: native JSON
    s, _p, o = _id(written, graph, "edge", "create_edge", "str_0_95")
    assert _quals(conn, graph, s, o) == {"p": "0.95"}
    s, _p, o = _id(written, graph, "edge", "cypher_create_rel", "float_0_95")
    assert _quals(conn, graph, s, o) == {"p": "0.95"}  # E10: the number's text as a JSON string
    s, _p, o = _id(written, graph, "edge", "cypher_set_rel", "float_1_0")
    got = _quals(conn, graph, s, o)["p"]
    assert got == 1 and not isinstance(got, float), got  # E13: 1.0 becomes 1
