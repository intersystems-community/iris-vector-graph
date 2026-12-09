"""Spec 266 T061, live: ``retype_legacy_booleans(properties, *, graph=None, dry_run=True)`` (FR-012,
contracts/python-api.md).

Rows holding the pre-4.1.0 boolean spellings are written as those releases wrote them: plain SQL text ``'1'``,
``'0'``, ``'True'``, ``'False'`` in ``rdf_props.val`` (a 2.x or 3.x ``create_node`` stored ``str(v)``). Beside them, rows
the call must leave alone: the text ``'yes'`` under the same key, an integer ``1`` a 4.9.0 writer stored under the same
key, a string ``'1'`` under a key the call does not name, and the same spellings in another graph.

* The dry run answers ``{"would_change": {key: n}, "graph": graph}`` and leaves rdf_props, its markers and ^KG as they
  were (a before/after digest of each).
* The write answers ``{"changed": {key: n}, "graph": graph}``; afterwards ``RETURN n.flag`` reads ``true``/``false``
  booleans where the spellings were, a ``= true`` filter matches the rows that held ``'1'`` and ``'True'``, and every
  other row reads as before.
* ``graph=`` limits it to one graph; a second write changes nothing.
"""

from __future__ import annotations

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us5 as u5
from tests.e2e.helpers import typed_markers as tm
from tests.e2e.helpers import typed_upgrade as tu

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5")]

P = "u5rt_"
G = "g266u5rt"
SPELLED = {"t1": "1", "f0": "0", "tT": "True", "fF": "False"}
WANT = {"t1": True, "f0": False, "tT": True, "fF": False}


@pytest.fixture()
def world():
    conn = u5.connect()
    u5.wipe(conn, P)
    eng = u5.engine(conn)
    cur = conn.cursor()
    for graph in ("", G):
        for case, text in SPELLED.items():
            nid = P + case
            eng.create_node(nid, labels=["T266U5"], graph=graph or None)
            cur.execute('INSERT INTO Graph_KG.rdf_props (graph_id, s, "key", val) VALUES (?, ?, ?, ?)',
                        [graph, nid, "flag", text])
            cur.execute('INSERT INTO Graph_KG.rdf_props (graph_id, s, "key", val) VALUES (?, ?, ?, ?)',
                        [graph, nid, "other", text])
        eng.create_node(P + "yes", labels=["T266U5"], graph=graph or None)
        cur.execute('INSERT INTO Graph_KG.rdf_props (graph_id, s, "key", val) VALUES (?, ?, ?, ?)',
                    [graph, P + "yes", "flag", "yes"])
        eng.create_node(P + "int", labels=["T266U5"], properties={"flag": 1}, graph=graph or None)
    conn.commit()
    cur.close()
    yield conn, eng
    u5.wipe(conn, P)
    conn.close()


def _read(eng, graph, key="flag"):
    rows = eng.execute_cypher(
        f"USE GRAPH '{graph}' MATCH (n:T266U5) WHERE n.node_id STARTS WITH $p RETURN n.node_id, n.{key}",
        {"p": P}, raise_on_error=True).rows
    return {str(r[0])[len(P):]: r[1] for r in rows}


def _digests(conn):
    nat = u5.native(conn)
    return (tu._table_digest(conn, "Graph_KG", "rdf_props"), ns262.global_digest(nat, tm.PROP),
            ns262.global_digest(nat, tm.QUAL), ns262.global_digest(nat, "^KG"))


def test_the_spellings_read_as_strings_before(world):
    _, eng = world
    got = _read(eng, "")
    assert {k: got[k] for k in SPELLED} == SPELLED
    assert (got["yes"], got["int"]) == ("yes", 1)


def test_the_dry_run_counts_and_writes_nothing(world):
    conn, eng = world
    before = _digests(conn)
    assert eng.retype_legacy_booleans(["flag"]) == {"would_change": {"flag": 4}, "graph": None}
    assert eng.retype_legacy_booleans(["flag", "other"], graph=G) == {
        "would_change": {"flag": 4, "other": 4}, "graph": G}
    assert _digests(conn) == before


def test_the_write_retypes_the_spellings_of_the_named_keys(world):
    conn, eng = world
    assert eng.retype_legacy_booleans(["flag"], dry_run=False) == {"changed": {"flag": 4}, "graph": None}
    got = _read(eng, "")
    for case, want in WANT.items():
        assert (type(got[case]), got[case]) == (bool, want), (case, got[case])
    assert (got["yes"], got["int"]) == ("yes", 1)
    assert type(got["int"]) is int
    assert {k: v for k, v in _read(eng, "", "other").items() if k in SPELLED} == SPELLED
    rows = eng.execute_cypher(
        "USE GRAPH '' MATCH (n:T266U5) WHERE n.node_id STARTS WITH $p AND n.flag = true RETURN n.node_id",
        {"p": P}, raise_on_error=True).rows
    matched = {str(r[0])[len(P):] for r in rows}
    # the retyped trues match and the falses do not; what `= true` makes of the integer 1 is the filters' (US3) matrix
    assert {"t1", "tT"} <= matched and not matched & {"f0", "fF", "yes"}, matched


def test_a_named_graph_is_retyped_alone(world):
    _, eng = world
    assert eng.retype_legacy_booleans(["flag"], graph=G, dry_run=False) == {"changed": {"flag": 4}, "graph": G}
    named = _read(eng, G)
    assert {k: named[k] for k in WANT} == WANT
    default = _read(eng, "")
    assert {k: default[k] for k in SPELLED} == SPELLED


def test_a_second_write_changes_nothing(world):
    _, eng = world
    eng.retype_legacy_booleans(["flag"], dry_run=False)
    assert eng.retype_legacy_booleans(["flag"], dry_run=False) == {"changed": {"flag": 0}, "graph": None}


def test_the_docstring_says_the_call_writes():
    from iris_vector_graph import IRISGraphEngine

    doc = IRISGraphEngine.retype_legacy_booleans.__doc__ or ""
    assert "dry_run=False" in doc and "writes" in doc
