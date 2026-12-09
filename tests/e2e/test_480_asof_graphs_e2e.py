"""4.8.0 (spec 265 story 3): as-of reads over named graphs, parameters and every kind of unreadable item. Live.

Needs a scratch namespace for IVG_NAMESPACE (see test_480_asof_e2e). A graph made before the ledger was enabled is
captured by the genesis, so reading as of the genesis must give what the live graph gives: that differential covers the
named graph, `USE GRAPH` and the all-graphs read. The unreadable cases state each item kind and what a reader of it
sees: the error naming it, and with `unreadable="marker"` the unreadable value where the item was.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import AsOfUnreadableError
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P, G = "v472", "g472"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build):
    cs = Changeset(actor="user:ada", actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _rows(res):
    assert res.error is None, res.error
    return [tuple(r) for r in res.rows]


def test_the_genesis_of_a_graph_with_a_named_graph_reads_as_the_live_graph_does(w):
    e = w.engine
    e.create_node(f"{P}a", labels=["L"], properties={"k": "in-g"}, graph=G)
    e.create_node(f"{P}b", labels=["L"], properties={"k": "in-g"}, graph=G)
    e.create_node(f"{P}c", labels=["L"], properties={"k": "default"})
    e.create_edge(f"{P}a", "R", f"{P}b", qualifiers={"w": 3}, graph=G)
    genesis = e.ledger.enable()
    queries = [
        f"USE GRAPH '{G}' MATCH (n:L) RETURN id(n) AS i, n.k AS k ORDER BY i",
        f"USE GRAPH '{G}' MATCH (a)-[r:R]->(b) RETURN id(a) AS a, id(b) AS b, r.w AS w",
        "MATCH (n:L) WHERE id(n) STARTS WITH 'v472' RETURN id(n) AS i, n.k AS k ORDER BY i",
        "MATCH (a)-[r:R]->(b) WHERE id(a) STARTS WITH 'v472' RETURN id(a) AS a, id(b) AS b, r.w AS w",
    ]
    for q in queries:
        live = _rows(e.execute_cypher(q))
        assert live, q  # the case would prove nothing on an empty answer
        got = e.execute_cypher(q, as_of=genesis.revision_id)
        assert _rows(got) == live, q
        assert got.as_of.revision_id == genesis.revision_id
    # the named graph's own answer, worked out by hand
    assert _rows(e.execute_cypher(queries[0], as_of=genesis.seq)) == [(f"{P}a", "in-g"), (f"{P}b", "in-g")]
    assert _rows(e.execute_cypher(queries[1], as_of=genesis.seq)) == [(f"{P}a", f"{P}b", 3)]


def test_parameters_are_bound_as_they_are_on_a_live_read(w):
    led = w.engine.ledger
    led.enable()
    rev = _commit(w, lambda c: (c.create_node(f"{P}a", ["Person"], {"name": "Ann"}), c.create_node(f"{P}b", ["Person"], {"name": "Bo"})))
    res = w.engine.execute_cypher(
        "MATCH (n:Person) WHERE id(n) = $id RETURN n.name AS name", parameters={"id": f"{P}b"}, as_of=rev.seq
    )
    assert _rows(res) == [("Bo",)]


def test_a_pattern_with_a_label_on_both_ends_is_read_as_of_a_revision(w):
    """The guide's example: it asks the engine about a relationship mapping with both labels, as a typed pattern does."""
    e = w.engine
    for n, lab in (("a", "Person"), ("b", "Person"), ("co", "Company")):
        e.create_node(f"{P}{n}", labels=[lab], properties={"name": n})
    e.create_edge(f"{P}a", "WORKS_AT", f"{P}co")
    genesis = e.ledger.enable()
    rev = _commit(
        w,
        lambda c: (c.create_node(f"{P}d", ["Person"], {"name": "d"}), c.create_relationship(f"{P}d", "WORKS_AT", f"{P}co")),
    )
    q = "MATCH (p:Person)-[:WORKS_AT]->(c:Company) WHERE id(c) = $c RETURN count(p) AS staff"
    then = e.execute_cypher(q, parameters={"c": f"{P}co"}, as_of=genesis.revision_id)
    now = e.execute_cypher(q, parameters={"c": f"{P}co"}, as_of=rev.seq)
    assert (_rows(then), _rows(now)) == ([(1,)], [(2,)])
    assert now.as_of.revision_id == rev.revision_id and now.as_of.selector == "seq"


@pytest.fixture()
def unreadable_world(w):
    """a: a property and a label set that could not be read; b: unreadable as a whole; a KNOWS c, with one qualifier
    that could not be read and one that could; c KNOWS d, which could not be read at all."""
    led = w.engine.ledger
    led.enable()
    a, b, c, d = (f"{P}{x}" for x in "abcd")
    _commit(
        w,
        lambda cs: (
            cs.create_node(a, ["Person"], {"name": "Ann", "ok": "yes"}),
            cs.create_node(c, ["Person"], {"name": "Cy"}),
            cs.create_node(d, ["Person"], {"name": "Di"}),
            cs.create_relationship(a, "KNOWS", c, {"w": "1", "since": "2020"}),
            cs.create_relationship(c, "KNOWS", d, {"w": "2"}),
        ),
    )
    rev = _commit(
        w,
        lambda cs: (
            cs.mark_property_unreadable(a, "name", "timeout"),
            cs.mark_labels_unreadable(a, "refused"),
            cs.mark_node_unreadable(b, "error"),
            cs.mark_qualifier_unreadable((a, "KNOWS", c, None), "w", "refused"),
            cs.mark_relationship_unreadable(c, "KNOWS", d, "unavailable"),
        ),
    )
    return w, rev, (a, b, c, d)


def test_each_kind_of_unreadable_item_fails_a_statement_that_reads_it_and_not_one_that_does_not(unreadable_world):
    w, rev, (a, b, c, d) = unreadable_world
    e = w.engine
    reads = {
        "property": (f"MATCH (n {{id: '{a}'}}) RETURN n.name AS v", ("node", a, "prop:name")),
        "label set": ("MATCH (n:Person) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS v", ("node", a, "labels")),
        "node": ("MATCH (n) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS v", ("node", b, "")),
        "qualifier": ("MATCH (x)-[r:KNOWS]->(y) RETURN r.w AS v", None),
        "relationship": ("MATCH (x)-[r:KNOWS]->(y) RETURN count(r) AS v", None),
    }
    for kind, (text, item) in reads.items():
        with pytest.raises(AsOfUnreadableError) as ei:
            e.execute_cypher(text, as_of=rev.seq)
        if item is not None:
            assert item in ei.value.items, kind
    rel_tuple = ('{"graph":null,"o":"%s","p":"KNOWS","s":"%s"}' % (d, c))
    qual_tuple = ('{"graph":null,"o":"%s","p":"KNOWS","s":"%s"}' % (c, a))
    with pytest.raises(AsOfUnreadableError) as ei:
        e.execute_cypher(reads["qualifier"][0], as_of=rev.seq)
    assert ("rel", qual_tuple, "qual:w") in ei.value.items
    with pytest.raises(AsOfUnreadableError) as ei:
        e.execute_cypher(reads["relationship"][0], as_of=rev.seq)
    assert ("rel", rel_tuple, "") in ei.value.items
    # a statement that reads none of them runs, and says what it left out
    ok = e.execute_cypher("RETURN 1 AS one", as_of=rev.seq)
    assert _rows(ok) == [(1,)] and len(ok.as_of.unreadable_items) == 5 and ok.as_of.unreadable_depended_on == ()
    keyed = e.execute_cypher(f"MATCH (n {{id: '{a}'}}) RETURN n.ok AS v", as_of=rev.seq)
    assert _rows(keyed) == [("yes",)]


def test_asked_for_the_marker_each_kind_comes_back_as_the_unreadable_value_where_the_item_was(unreadable_world):
    w, rev, (a, b, c, d) = unreadable_world
    e = w.engine
    res = e.execute_cypher(f"MATCH (n {{id: '{a}'}}) RETURN n.name AS v", as_of=rev.seq, unreadable="marker")
    assert _rows(res) == [(UNREADABLE,)]
    res = e.execute_cypher(
        "MATCH (x)-[r:KNOWS]->(y) WHERE id(x) = $x RETURN r.w AS w, r.since AS since",
        parameters={"x": a},
        as_of=rev.seq,
        unreadable="marker",
    )
    # the qualifier that could not be read is the unreadable value, and its neighbour is its own value: the text
    # "2020" it was written as, which 4.8.0 reads as the number and a typed namespace as the string (spec 266 US1: a
    # string stays a string)
    assert _rows(res) == [(UNREADABLE, "2020" if e._typed_storage else 2020)]
    res = e.execute_cypher(
        f"MATCH (n {{id: '{a}'}}) RETURN labels(n) AS labels", as_of=rev.seq, unreadable="marker"
    )
    assert _rows(res) == [([UNREADABLE],)]
    res = e.execute_cypher("MATCH (x)-[r:KNOWS]->(y) RETURN count(r) AS n", as_of=rev.seq, unreadable="marker")
    # both relationships are counted: the one that could not be read is known to exist
    assert _rows(res) == [(2,)]
    res = e.execute_cypher(
        "MATCH (n) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS n", as_of=rev.seq, unreadable="marker"
    )
    assert _rows(res) == [(4,)]  # a, b (unreadable), c, d: b is counted as a node that exists


def test_the_unreadable_item_that_was_later_resolved_reads_as_its_value_after_the_resolution(w):
    led = w.engine.ledger
    led.enable()
    n = f"{P}n"
    _commit(w, lambda c: c.create_node(n, ["Person"], {"name": "Ann"}))
    marked = _commit(w, lambda c: c.mark_property_unreadable(n, "name", "timeout"))
    resolved = _commit(w, lambda c: c.set_property(n, "name", "Anna"))
    q = f"MATCH (x {{id: '{n}'}}) RETURN x.name AS v"
    assert _rows(w.engine.execute_cypher(q, as_of=resolved.seq)) == [("Anna",)]
    with pytest.raises(AsOfUnreadableError):
        w.engine.execute_cypher(q, as_of=marked.seq)
    assert _rows(w.engine.execute_cypher(q, as_of=marked.seq - 1)) == [("Ann",)]
