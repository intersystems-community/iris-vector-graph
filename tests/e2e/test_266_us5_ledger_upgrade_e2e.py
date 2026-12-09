"""Spec 266 US5, live: a ledger the released 4.8.0 wheel wrote verifies by value after 4.9.0's upgrade (SC-007).

4.8.0's genesis spells a qualifier's float as IRIS does (``.8``, ``-.25``, ``1`` for ``1.0``), where 4.9.0's typed
genesis records ``repr(float)`` (tests/e2e/test_472_ledger_verify_graph_e2e.py, test 10). The 4.8.0 wheel sets the
namespace up, writes an edge with fractional qualifiers and a node property, and enables the ledger; then this
checkout's ``initialize_schema()`` upgrades it. The genesis records keep 4.8.0's spellings (version 1 records), the
upgraded namespace verifies as 4.8.0 verified it before the upgrade, the qualifiers equal by value, and a changed
qualifier is still a difference.

Namespace IVG_NS_IVG470U5L (a name only: made here and dropped at the end).
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import legacy_480

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5L")]

NS = os.environ.get("IVG_NS_IVG470U5L", "")
DIM = 8

_LEDGER_480 = legacy_480._CONNECT + """
eng = IRISGraphEngine(conn, embedding_dimension=payload["dim"])
eng.create_node("u5la", labels=["L"], properties={"f": 0.8})
eng.create_node("u5lb", labels=["L"])
eng.create_edge("u5la", "R", "u5lb", qualifiers={"w": 0.8, "neg": -0.25, "onef": 1.0})
eng.ledger.enable()
conn.commit()
diffs = [[d.attr, d.before, d.after] for d in eng.ledger.verify().differences]
conn.close()
print(json.dumps({"ok": True, "diffs": diffs}))
"""


@pytest.fixture(scope="module")
def upgraded():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    from iris_vector_graph import IRISGraphEngine

    ns262.recreate(NS)
    try:
        legacy_480.initialize_schema(NS, dim=DIM)
        got = legacy_480._run(_LEDGER_480, {"ns": NS, "port": legacy_480.PORT, "dim": DIM})
        assert got["ok"] is True, got
        conn = ns262.connect(NS)
        try:
            engine = IRISGraphEngine(conn, embedding_dimension=DIM, namespace=NS, native_cypher=False)
            engine.initialize_schema()
            yield conn, engine, [tuple(d) for d in got["diffs"]]
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def _genesis(conn):
    cur = conn.cursor()
    try:
        cur.execute("SELECT * FROM Graph_KG.ledger_records(1, 1, 1, 5000)")
        return {(r[2], r[5]): (r[8], r[11]) for r in cur.fetchall() if r[2] in ("set_qual", "set_prop")}
    finally:
        cur.close()


def test_the_4_8_0_genesis_keeps_its_spellings(upgraded):
    conn, _, _ = upgraded
    got = _genesis(conn)
    assert {k: got[k][0] for k in (("set_qual", "w"), ("set_qual", "neg"), ("set_qual", "onef"))} == {
        ("set_qual", "w"): ".8", ("set_qual", "neg"): "-.25", ("set_qual", "onef"): "1"}, got
    assert all("rv=2" not in (flags or "") for _, flags in got.values()), got  # version 1 records


def test_the_upgraded_namespace_verifies_the_4_8_0_ledger_as_4_8_0_did(upgraded):
    _, engine, diffs_480 = upgraded
    assert not any(attr.startswith("qual:") for attr, _, _ in diffs_480), diffs_480
    assert [(d.attr, d.before, d.after) for d in engine.ledger.verify().differences] == diffs_480


def test_a_changed_qualifier_is_still_a_difference(upgraded):
    conn, engine, diffs_480 = upgraded
    cur = conn.cursor()
    try:
        cur.execute("UPDATE Graph_KG.rdf_edges SET qualifiers = ? WHERE s = 'u5la'",
                    ['{"w": 0.9, "neg": -0.25, "onef": 1.0}'])
        conn.commit()
        got = [(d.attr, d.before, d.after) for d in engine.ledger.verify().differences]
        assert got == diffs_480 + [("qual:w", ".8", "0.9")], got  # node differences come first
    finally:
        cur.execute("UPDATE Graph_KG.rdf_edges SET qualifiers = ? WHERE s = 'u5la'",
                    ['{"w": 0.8, "neg": -0.25, "onef": 1.0}'])
        conn.commit()
        cur.close()
    assert [(d.attr, d.before, d.after) for d in engine.ledger.verify().differences] == diffs_480
