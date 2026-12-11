"""4.8.0, live: `UNWIND $rows AS row MERGE ... WITH m, row ...` writes what a loop of single-row statements writes, on both
Cypher routes. Counterpart of tests/unit/test_480_cm_unwind_merge.py: each case reads back nodes, relationships and
property values."""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:CMA OR n:CMB OR n:CMC DETACH DELETE n"


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    yield engs
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    conn.close()


@pytest.fixture()
def engs(engines):
    engines["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    return engines


def _run(eng, q, params=None):
    return eng.execute_cypher(q, dict(params or {}), raise_on_error=True).rows


def _nodes(e, label="CMA"):
    """[k, c, x, y, l] of each node of the label, by k then c."""
    return _run(e, f"MATCH (n:{label}) RETURN n.k, n.c, n.x, n.y, n.l ORDER BY n.k, n.c")


# --- 2. UNWIND $rows AS row MERGE ... WITH m, row ... ----------------------------------------------------------------

ROWS = [{"id": "a", "t": 10, "tid": "t1", "x": 1}, {"id": "b", "t": 20, "tid": "t2", "x": 2}]


def _snapshot(e):
    return (
        _run(e, "MATCH (m:CMA) RETURN m.id, m.x, m.q ORDER BY m.id"),
        _run(e, "MATCH (m:CMA)-[:R]->(t:CMB) RETURN m.id, t.id, t.q ORDER BY m.id, t.id"),
        _run(e, "MATCH (n:CMB) RETURN n.id, n.q ORDER BY n.id"),
        _run(e, "MATCH (n:CMA) RETURN count(n)"),
        # this file's own edges only: the namespace is shared, and another file's :R edges are not this test's
        _run(e, "MATCH (:CMA)-[r:R]->(:CMB) RETURN count(r)"),
    )


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_sets_a_property_from_the_row(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {id: 'a', x: 0})")
    _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row SET m.q = row.t", {"rows": ROWS})
    assert _run(e, "MATCH (m:CMA) RETURN m.id, m.x, m.q ORDER BY m.id") == [["a", 0, 10], ["b", None, 20]]
    assert _run(e, "MATCH (m:CMA) RETURN count(m)") == [[2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_create_with_row_sets_a_property_and_counts_the_rows(engs, route):
    e = engs[route]
    out = _run(e, "UNWIND $rows AS row CREATE (m:CMA {id: row.id}) WITH m, row SET m.q = row.t RETURN count(*)",
               {"rows": ROWS})
    assert out == [[2]]
    assert _run(e, "MATCH (m:CMA) RETURN m.id, m.q ORDER BY m.id") == [["a", 10], ["b", 20]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_creates_the_related_node_from_the_row(engs, route):
    e = engs[route]
    _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row CREATE (m)-[:R]->(:CMB {id: row.tid})",
         {"rows": ROWS})
    assert _run(e, "MATCH (m:CMA)-[:R]->(t:CMB) RETURN m.id, t.id ORDER BY m.id") == [["a", "t1"], ["b", "t2"]]
    assert _run(e, "MATCH (n:CMB) RETURN count(n)") == [[2]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_matches_another_node_by_the_row(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMB {id: 't1'}), (:CMB {id: 't2'}), (:CMB {id: 't9'})")
    _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row MATCH (t:CMB {id: row.tid}) SET t.q = m.id",
         {"rows": ROWS})
    assert _run(e, "MATCH (t:CMB) RETURN t.id, t.q ORDER BY t.id") == [["t1", "a"], ["t2", "b"], ["t9", None]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_where_filters_the_rows(engs, route):
    e = engs[route]
    _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row WHERE row.t > 10 SET m.q = row.t",
         {"rows": ROWS})
    assert _run(e, "MATCH (m:CMA) RETURN m.id, m.q ORDER BY m.id") == [["a", None], ["b", 20]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_a_row_value_renamed(engs, route):
    e = engs[route]
    _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row.t AS t SET m.q = t * 2", {"rows": ROWS})
    assert _run(e, "MATCH (m:CMA) RETURN m.id, m.q ORDER BY m.id") == [["a", 20], ["b", 40]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_a_list_of_numbers(engs, route):
    e = engs[route]
    _run(e, "UNWIND [1, 2, 3] AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i * 2")
    assert _run(e, "MATCH (m:CMA) RETURN m.k, m.q ORDER BY m.k") == [[1, 2], [2, 4], [3, 6]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_range_merge_with_the_counter(engs, route):
    e = engs[route]
    _run(e, "UNWIND range(1, 3) AS i MERGE (m:CMA {k: i}) WITH m, i SET m.q = i * 2")
    assert _run(e, "MATCH (m:CMA) RETURN m.k, m.q ORDER BY m.k") == [[1, 2], [2, 4], [3, 6]]


PIPELINE = ("UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row SET m.x = row.x "
            "MERGE (m)-[:R]->(t:CMB {id: row.tid}) RETURN count(*)")
PIPE_ROWS = [
    {"id": "a", "tid": "t1", "x": 1},
    {"id": "b", "tid": "t2", "x": 2},
    {"id": "a", "tid": "t3", "x": 3},
]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_set_merge_return_count_writes_what_a_loop_of_single_rows_writes(engs, route):
    e = engs[route]
    _run(e, "CREATE (:CMA {id: 'a', x: 0})")
    out = _run(e, PIPELINE, {"rows": PIPE_ROWS})
    assert out == [[3]]
    whole = _snapshot(e)

    _run(e, CLEAN)
    _run(e, "CREATE (:CMA {id: 'a', x: 0})")
    single = ("MERGE (m:CMA {id: $id}) WITH m SET m.x = $x MERGE (m)-[:R]->(t:CMB {id: $tid}) RETURN count(*)")
    for row in PIPE_ROWS:
        assert _run(e, single, row) == [[1]]
    assert _snapshot(e) == whole
    # and by hand: a ends with x = 3 (the last row for `a`), b with 2; a has two related nodes, b one
    assert whole[0] == [["a", 3, None], ["b", 2, None]]
    assert whole[1] == [["a", "t1", None], ["a", "t3", None], ["b", "t2", None]]
    assert whole[3] == [[2]] and whole[4] == [[3]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_of_no_rows_writes_nothing_and_counts_zero(engs, route):
    e = engs[route]
    assert _run(e, PIPELINE, {"rows": []}) == [[0]]
    assert _run(e, "MATCH (n:CMA) RETURN count(n)") == [[0]]


@pytest.mark.parametrize("route", ns463.ROUTES)
def test_unwind_merge_with_row_that_fails_midway_writes_nothing(engs, route):
    e = engs[route]
    rows = [{"id": "a", "t": 10}, {"id": "b", "t": "x"}]
    with pytest.raises(Exception):
        _run(e, "UNWIND $rows AS row MERGE (m:CMA {id: row.id}) WITH m, row SET m.q = row.t * 2 "
                "WITH m RETURN count(*)", {"rows": rows})
    assert _run(e, "MATCH (n:CMA) RETURN count(n)") == [[0]]
