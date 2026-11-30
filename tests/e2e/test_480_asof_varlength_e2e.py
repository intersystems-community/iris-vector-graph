"""4.8.0 (spec 265 story 3): as-of reads that walk variable-length paths, that meet temporal edges, and that are over the
bound. Live.

Same world and history as test_480_asof_e2e (ids `v472...`); the answers below are counted by hand from it:

  revision A: a, b (Person Ann, Bo), c (Robot Cy); a-KNOWS->b
  revision B: b-KNOWS->c; d (Person Di)
  revision C: delete a-KNOWS->b; b renamed Bob; delete d

so the walks are: A has the edge a-b; B has a-b and b-c; C has b-c only. The live graph is C, which differs from A and
B in every walk below, so an answer taken from the live graph is a wrong answer.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.errors import AsOfTooLargeError, AsOfUnsupportedError
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.e2e.test_480_asof_e2e import A_, B_, C_, _commit, _history, _rows, w  # noqa: F401

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]


def _at(w, text, rev):
    return _rows(w.engine.execute_cypher(text, as_of=rev.seq))


# --------------------------------------------------------------------------- #
# variable-length patterns are expanded over the reconstruction
# --------------------------------------------------------------------------- #

FROM_A_UP_TO_3 = "MATCH (a)-[:KNOWS*1..3]->(b) WHERE id(a) = 'v472a' RETURN id(b) AS b ORDER BY b"
FROM_A_EXACTLY_2 = "MATCH (a)-[:KNOWS*2]->(b) WHERE id(a) = 'v472a' RETURN id(b) AS b ORDER BY b"
FROM_B_EITHER_WAY = "MATCH (a)-[:KNOWS*1..2]-(b) WHERE id(a) = 'v472b' RETURN id(b) AS b ORDER BY b"
ALL_PATHS = "MATCH (a)-[:KNOWS*1..3]->(b) WHERE id(a) STARTS WITH 'v472' RETURN count(b) AS c"
LENGTHS = "MATCH p = (a)-[:KNOWS*1..3]->(b) WHERE id(a) = 'v472a' RETURN length(p) AS l ORDER BY l"
NAMES_FROM_A = "MATCH (a {id:'v472a'})-[:KNOWS*1..3]->(b) RETURN b.name AS name ORDER BY name"
NAMES_FROM_B = "MATCH (a {id:'v472b'})-[:KNOWS*1..3]->(b) RETURN b.name AS name ORDER BY name"
OPTIONAL = (
    "MATCH (a:Person) OPTIONAL MATCH (a)-[:KNOWS*1..2]->(b) RETURN a.name AS a, id(b) AS b"
)

# by hand: a path is edge-distinct, so from b an undirected two-hop walk cannot go back over the edge it came by
EXPECTED = {
    FROM_A_UP_TO_3: {"A": [(B_,)], "B": [(B_,), (C_,)], "C": []},
    FROM_A_EXACTLY_2: {"A": [], "B": [(C_,)], "C": []},
    FROM_B_EITHER_WAY: {"A": [(A_,)], "B": [(A_,), (C_,)], "C": [(C_,)]},
    ALL_PATHS: {"A": [(1,)], "B": [(3,)], "C": [(1,)]},
    LENGTHS: {"A": [(1,)], "B": [(1,), (2,)], "C": []},
    NAMES_FROM_A: {"A": [("Bo",)], "B": [("Bo",), ("Cy",)], "C": []},
    NAMES_FROM_B: {"A": [], "B": [("Cy",)], "C": [("Cy",)]},
}
OPTIONAL_EXPECTED = {
    "A": [("Ann", B_), ("Bo", None)],
    "B": [("Ann", B_), ("Ann", C_), ("Bo", C_), ("Di", None)],
    "C": [("Ann", None), ("Bob", C_)],
}


@pytest.mark.parametrize("text", sorted(EXPECTED), ids=lambda t: t[:60])
def test_a_variable_length_pattern_is_answered_from_the_graph_as_of_the_revision(w, text):
    _, ra, rb, rc = _history(w)
    for name, rev in (("A", ra), ("B", rb), ("C", rc)):
        assert _at(w, text, rev) == EXPECTED[text][name], f"{text} as of revision {name}"
    # the live graph is C: the answer as of A or B is not the live one, so it did not come from there
    assert _rows(w.engine.execute_cypher(text)) == EXPECTED[text]["C"]


def test_an_optional_variable_length_pattern_keeps_the_rows_with_no_path(w):
    _, ra, rb, rc = _history(w)
    for name, rev in (("A", ra), ("B", rb), ("C", rc)):
        assert sorted(_at(w, OPTIONAL, rev), key=str) == sorted(OPTIONAL_EXPECTED[name], key=str), name


def test_a_variable_length_walk_leaves_the_scratch_rows_and_the_live_tables_as_they_were(w):
    _, ra, rb, _ = _history(w)
    before = w.tables()
    _at(w, FROM_A_UP_TO_3, rb)
    assert w.tables() == before
    assert w.sql("SELECT COUNT(*) FROM IVGASOF1.rdf_edges")[0][0] == 0


@pytest.mark.parametrize(
    "text",
    [
        "MATCH p = shortestPath((a {id:'v472a'})-[*]-(b {id:'v472c'})) RETURN length(p) AS l",
        "MATCH (a {id:'v472a'})-[:KNOWS*1..3]->(b) RETURN count(DISTINCT b) AS c",
    ],
)
def test_a_walk_the_engine_makes_over_the_live_adjacency_is_refused_not_answered_from_the_live_graph(w, text):
    _, _, rb, _ = _history(w)
    with pytest.raises(AsOfUnsupportedError):
        w.engine.execute_cypher(text, as_of=rb.seq)


# --------------------------------------------------------------------------- #
# the size the refusal names
# --------------------------------------------------------------------------- #


def test_the_estimate_is_the_size_of_the_graph_not_the_bound_plus_one(w):
    led = w.engine.ledger
    led.enable(recon_bound=3)
    # five nodes and one relationship: six entities, by hand, over a bound of three
    rev = _commit(
        w,
        lambda c: (
            *[c.create_node(f"v472n{i}") for i in range(5)],
            c.create_relationship("v472n0", "KNOWS", "v472n1"),
        ),
    )
    with pytest.raises(AsOfTooLargeError) as ei:
        w.engine.execute_cypher("MATCH (n) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS c", as_of=rev.seq)
    assert ei.value.bound == 3 and ei.value.estimate == 6
    assert "6 entities" in str(ei.value)


# --------------------------------------------------------------------------- #
# temporal edges are not in the ledger
# --------------------------------------------------------------------------- #

TEMPORAL_READS = [
    "MATCH (a)-[r:KNOWS]->(b) WHERE id(a) = 'v472a' RETURN r['ts'] AS x",
    "MATCH (a)-[r:KNOWS]->(b) WHERE id(a) = 'v472a' RETURN properties(r).ts AS x",
    "MATCH (a)-[r:KNOWS]->(b) WHERE id(a) = 'v472a' RETURN count(r) AS x",
    "MATCH (a)-[:KNOWS]->(b) WHERE id(a) = 'v472a' RETURN id(b) AS x",
]


def test_a_statement_that_reads_relationships_is_refused_when_the_namespace_holds_a_temporal_edge_and_nodes_are_not(w):
    _, ra, _, _ = _history(w)
    eng = w.engine
    ts = 1_700_000_000
    # a temporal edge between two nodes of the world; temporal writes create no revision
    head = eng.ledger.meta()["head_seq"]
    eng.create_edge_temporal(B_, "SEES", C_, timestamp=ts)
    try:
        assert eng.ledger.meta()["head_seq"] == head
        for text in TEMPORAL_READS:
            with pytest.raises(AsOfUnsupportedError, match="temporal"):
                eng.execute_cypher(text, as_of=ra.seq)
        # nodes only: answered, from revision A
        assert _at(w, "MATCH (n:Person) RETURN n.name AS name ORDER BY name", ra) == [("Ann",), ("Bo",)]
    finally:
        eng.delete_edge_temporal(B_, "SEES", C_, ts)
    # none left: the same statements run, and say what the ledger holds at A (a-KNOWS->b)
    assert _at(w, TEMPORAL_READS[2], ra) == [(1,)]
    assert _at(w, TEMPORAL_READS[3], ra) == [(B_,)]
