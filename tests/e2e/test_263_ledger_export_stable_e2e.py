"""Spec 263, live: the ledger's NDJSON export is byte-stable.

Needs two scratch namespaces with IVG installed: `IVG_NAMESPACE` and `IVG_SECONDARY_NAMESPACE` (the E2E gate makes
both: tests/e2e/gate.py; by hand, `python scripts/dev/make_scratch_namespace.py IVG470E1 IVG470E2` and export both
variables). Without them the file skips. It writes into both and leaves both empty (each test starts by purging the
ledger and erasing the graph, and so does the teardown).

The graph below is built three ways, in the two namespaces: one changeset per operation (namespace 1), one changeset
for all of them (namespace 2), and the operations in another order with values overwritten and a node and a
relationship created then deleted (namespace 1 again, after a reset), so the ledger's statement ids differ between the
builds. All three export to the file `EXPECTED` below, which is written by hand: sorted keys, a header first, no
`stmt_id`, nodes by id (an upper-case id sorts before a lower-case one), then relationships by subject, predicate,
object and graph, the default graph first.

The same file imports into a fresh namespace (adopted by a new ledger there) and exports again to the same bytes, and
erasing and redacting one tenant of a ledger leaves the other tenant's lines as they were.
"""

from __future__ import annotations

import json
import os

import pytest

from tests.e2e import ns463
from tests.e2e.gate import SCRATCH_PREFIXES

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

#: Spec 266: the qualifiers "2020" and "2" are strings that spell numbers, so they are recorded typed and the file is
#: export version 3, holding each as {"type":"string","value":...} (contracts/ledger-format.md; repinned by Tom
#: 2026-12-09). The node values are strings 4.8.0 reads as strings, so they stay plain.
EXPECTED_LINES = [
    '{"format":"ivg-ledger-export","type":"header","version":3}',
    '{"id":"N4","labels":["Org"],"props":{"name":"Acme"},"type":"node"}',
    '{"id":"n1","labels":["Employee","Person"],"props":{"name":"Zoë","role":"lead"},"type":"node"}',
    '{"id":"n2","labels":["Person"],"props":{"name":"Bob"},"type":"node"}',
    '{"id":"n3","labels":[],"props":{},"type":"node"}',
    '{"graph":null,"o":"n2","p":"KNOWS","quals":{"since":{"type":"string","value":"2020"}},"s":"n1","type":"rel"}',
    '{"graph":"gX","o":"n2","p":"KNOWS","quals":{},"s":"n1","type":"rel"}',
    '{"graph":null,"o":"n3","p":"KNOWS","quals":{"w":{"type":"string","value":"2"}},"s":"n1","type":"rel"}',
    '{"graph":null,"o":"N4","p":"WORKS_AT","quals":{},"s":"n2","type":"rel"}',
]
EXPECTED = ("\n".join(EXPECTED_LINES) + "\n").encode("utf-8")

NODES = [  # id, labels, properties
    ("n1", ["Person", "Employee"], {"name": "Zoë", "role": "lead"}),
    ("n2", ["Person"], {"name": "Bob"}),
    ("n3", [], {}),
    ("N4", ["Org"], {"name": "Acme"}),
]
RELS = [  # source, type, target, graph, qualifiers
    ("n1", "KNOWS", "n2", None, {"since": "2020"}),
    ("n1", "KNOWS", "n2", "gX", {}),
    ("n2", "WORKS_AT", "N4", None, {}),
    ("n1", "KNOWS", "n3", None, {"w": "2"}),
]


def _native(conn):
    import iris

    return iris.createIRIS(conn)


def _engine(conn, ns):
    from iris_vector_graph import IRISGraphEngine

    schema = _native(conn).get("^IVG.Deploy", "schema") or "Graph_KG"
    return IRISGraphEngine(conn, namespace=ns, schema_prefix=schema)


def _fresh(conn, ns):
    """An engine on `ns` with no graph and no ledger (a ledger that was never enabled)."""
    native = _native(conn)
    native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
    native.classMethodValue("Graph.KG.Eraser", "EraseAll")
    eng = _engine(conn, ns)
    assert eng.ledger.meta()["state"] == "never-enabled", "the ledger was not reset"
    assert eng.node_count() == 0, "the graph was not erased"
    return eng


def _changeset():
    from iris_vector_graph.ledger import Changeset

    return Changeset(actor="spec263", actor_type="ingest")


@pytest.fixture()
def spaces():
    """(connection, namespace) for the two scratch namespaces; both left empty at the end."""
    import iris

    second = os.environ.get("IVG_SECONDARY_NAMESPACE", "")
    if not (second and second.upper() == second and second.startswith(SCRATCH_PREFIXES) and second != ns463.NS):
        pytest.skip("IVG_SECONDARY_NAMESPACE must name a second IVG470*/IVG463*/IVG460*/IVG262* scratch namespace")
    one = ns463.connect()
    two = iris.connect("localhost", ns463.PORT, second, "_SYSTEM", "SYS")
    yield (one, ns463.NS), (two, second)
    for conn, ns in ((one, ns463.NS), (two, second)):
        _fresh(conn, ns)
        conn.close()


# --------------------------------------------------------------------------- #
# three ways to build the graph
# --------------------------------------------------------------------------- #


def build_one_changeset_per_operation(eng):
    eng.ledger.enable()
    for nid, labels, props in NODES:
        cs = _changeset()
        cs.create_node(nid, labels=labels, properties=props)
        eng.ledger.commit(cs)
    for s, p, o, g, quals in RELS:
        cs = _changeset()
        cs.create_relationship(s, p, o, qualifiers=quals, graph=g)
        eng.ledger.commit(cs)


def build_one_changeset(eng):
    eng.ledger.enable()
    cs = _changeset()
    for nid, labels, props in NODES:
        cs.create_node(nid, labels=labels, properties=props)
    for s, p, o, g, quals in RELS:
        cs.create_relationship(s, p, o, qualifiers=quals, graph=g)
    eng.ledger.commit(cs)


def build_in_another_order_with_detours(eng):
    """Reverse order, values written and overwritten, labels added late, a node and a relationship made and deleted."""
    eng.ledger.enable()
    cs = _changeset()
    cs.create_node("tmp")
    cs.create_node("n3")
    eng.ledger.commit(cs)
    for nid, labels, props in reversed(NODES[:2] + NODES[3:]):
        cs = _changeset()
        cs.create_node(nid)
        for key in props:
            cs.set_property(nid, key, "draft")
        eng.ledger.commit(cs)
        if props:
            cs = _changeset()
            for key, value in props.items():
                cs.set_property(nid, key, value)
            eng.ledger.commit(cs)
        cs = _changeset()
        for label in reversed(labels):
            cs.add_label(nid, label)
        if labels:
            eng.ledger.commit(cs)
    cs = _changeset()
    cs.create_relationship("n3", "TMP", "tmp")
    eng.ledger.commit(cs)
    for s, p, o, g, quals in reversed(RELS):
        cs = _changeset()
        cs.create_relationship(s, p, o, graph=g)
        eng.ledger.commit(cs)
        for key, value in quals.items():
            cs = _changeset()
            cs.set_qualifier((s, p, o, g), key, value)
            eng.ledger.commit(cs)
    cs = _changeset()
    cs.delete_relationship(("n3", "TMP", "tmp", None))
    eng.ledger.commit(cs)
    cs = _changeset()
    cs.delete_node("tmp")
    eng.ledger.commit(cs)


def statement_ids(eng):
    """{(s, p, o, graph): the ledger's statement id} at the head: what the old export wrote and this one leaves out."""
    state = eng.ledger.reconstruct(eng.ledger.head().revision_id)
    return {st.tuple: sid for sid, st in state.statements.items()}


def export(eng, path):
    summary = eng.ledger.export_reconstruction(eng.ledger.head().revision_id, str(path))
    return path.read_bytes(), summary


# --------------------------------------------------------------------------- #
# US1: the same graph exports to the same bytes
# --------------------------------------------------------------------------- #


def test_one_graph_built_three_ways_exports_to_the_file_written_by_hand(spaces, tmp_path):
    (conn1, ns1), (conn2, ns2) = spaces

    eng1 = _fresh(conn1, ns1)
    build_one_changeset_per_operation(eng1)
    ids_per_operation = statement_ids(eng1)
    first, summary = export(eng1, tmp_path / "per-operation.ndjson")
    assert (summary.nodes, summary.rels) == (4, 4)

    eng2 = _fresh(conn2, ns2)
    build_one_changeset(eng2)
    second, _ = export(eng2, tmp_path / "one-changeset.ndjson")

    eng1 = _fresh(conn1, ns1)
    build_in_another_order_with_detours(eng1)
    ids_other_order = statement_ids(eng1)
    third, summary = export(eng1, tmp_path / "other-order.ndjson")
    assert (summary.nodes, summary.rels) == (4, 4)

    # the builds differ in the one thing the old export wrote, so equal bytes mean something
    assert set(ids_per_operation) == set(ids_other_order)
    assert ids_per_operation != ids_other_order, "the ledger gave the same statement ids: the test cannot tell"

    assert first == EXPECTED
    assert second == EXPECTED
    assert third == EXPECTED
    assert b"stmt_id" not in first + second + third


# --------------------------------------------------------------------------- #
# US1 scenario 2: export, import into a fresh graph, export again
# --------------------------------------------------------------------------- #


@pytest.mark.xfail(
    strict=True,
    reason="spec 266 T055b: the file is export version 3 (typed strings that spell numbers), which import_graph_ndjson "
    "does not read yet, and the genesis enable() writes after an import records values untyped",
)
def test_export_then_import_into_a_fresh_graph_then_export_again_is_the_same_file(spaces, tmp_path):
    (conn1, ns1), (conn2, ns2) = spaces
    eng1 = _fresh(conn1, ns1)
    build_one_changeset_per_operation(eng1)
    first, _ = export(eng1, tmp_path / "first.ndjson")
    assert first == EXPECTED

    eng2 = _fresh(conn2, ns2)
    result = eng2.import_graph_ndjson(str(tmp_path / "first.ndjson"))
    assert result == {"nodes": 4, "edges": 4, "temporal_edges": 0, "skipped": 0}
    eng2.ledger.enable()  # the ledger adopts the imported graph
    second, summary = export(eng2, tmp_path / "second.ndjson")
    assert (summary.nodes, summary.rels) == (4, 4)
    assert second == first


# --------------------------------------------------------------------------- #
# US3: erasing and redacting one tenant leaves the other tenant's lines alone
# --------------------------------------------------------------------------- #

GA, GB = "gA", "gB"


def build_two_tenants(eng):
    eng.ledger.enable()
    for tenant, graph in (("ga", GA), ("gb", GB)):
        cs = _changeset()
        cs.create_node(f"{tenant}|1", labels=["T"], properties={"name": f"{tenant} one"})
        cs.create_node(f"{tenant}|2", properties={"name": f"{tenant} two"})
        cs.create_relationship(f"{tenant}|1", "LINKS", f"{tenant}|2", qualifiers={"w": "1"}, graph=graph)
        eng.ledger.commit(cs)
    cs = _changeset()  # one revision spans both tenants
    cs.set_property("ga|1", "seen", "yes")
    cs.set_property("gb|1", "seen", "yes")
    cs.create_relationship("ga|2", "BACK", "ga|1", graph=GA)
    cs.create_relationship("gb|2", "BACK", "gb|1", graph=GB)
    eng.ledger.commit(cs)


def _lines_of(data, tenant, graph):
    """The export's lines of one tenant: its nodes (by id prefix) and the relationships in its graph."""
    out = []
    for line in data.decode("utf-8").splitlines():
        obj = json.loads(line)
        if obj["type"] == "node" and obj["id"].startswith(f"{tenant}|"):
            out.append(line)
        elif obj["type"] == "rel" and obj["graph"] == graph:
            out.append(line)
    return out


def test_erasing_and_redacting_one_tenant_leaves_the_other_tenants_lines_as_they_were(spaces, tmp_path):
    (conn1, ns1), _ = spaces
    eng = _fresh(conn1, ns1)
    build_two_tenants(eng)
    before, _ = export(eng, tmp_path / "before.ndjson")
    a_before = _lines_of(before, "ga", GA)
    assert len(a_before) == 4, "tenant A: two nodes and two relationships"
    assert len(_lines_of(before, "gb", GB)) == 4, "the export sees tenant B before it is erased"

    eng.erase_graph(GB)
    eng.delete_nodes_by_prefix("gb|")
    eng.ledger.redact(GB)
    eng.ledger.redact(None, prefix="gb")
    after, summary = export(eng, tmp_path / "after.ndjson")

    assert (summary.nodes, summary.rels) == (2, 2)
    assert _lines_of(after, "ga", GA) == a_before
    assert _lines_of(after, "gb", GB) == []
    b_lines = set(_lines_of(before, "gb", GB))
    assert after.decode("utf-8").splitlines() == [
        line for line in before.decode("utf-8").splitlines() if line not in b_lines
    ], "anything but tenant B's lines changed"
