"""4.7.0 (full E2E gate on ea5ced01), live: a range filter reads a stored infinity as the infinity.

From 4.9.0 (spec 266 FR-001, FR-009) the Python API's float infinity is a float, and a Cypher string 'inf' is a
string to every filter: openCypher orders no string against a number, so the string matches no range over a number.
4.6.4 to 4.8.0 stored both as the text 'inf' (one $LISTBUILD type, 5 / 1) and the range read the string as the
infinity too (the "'inf' rule" FR-009 removes). NaN's texts are strings as well, and every comparison with them stays
false.

Known answers, by hand, both routes: api_inf / api_minf / api_nan written by create_node; cy_str_inf ('inf') and
cy_str_nan ('NaN') Cypher strings; cy_num the number 5.
"""

from __future__ import annotations

import math

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

LABEL = "T470Inf"


@pytest.fixture()
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    e = engs["sql"]
    ns463.rows(e, f"MATCH (n:{LABEL}) DETACH DELETE n")
    for nid, v in (("api_inf", math.inf), ("api_minf", -math.inf), ("api_nan", math.nan)):
        e.create_node(nid, labels=[LABEL], properties={"p": v})
    ns463.rows(e, f"CREATE (:{LABEL} {{id: 'cy_str_inf', p: 'inf'}}), (:{LABEL} {{id: 'cy_str_nan', p: 'NaN'}}), "
                  f"(:{LABEL} {{id: 'cy_num', p: 5}})")
    conn.commit()
    yield engs
    ns463.rows(e, f"MATCH (n:{LABEL}) DETACH DELETE n")
    conn.commit()
    conn.close()


CASES = [
    ("n.p >= $v", math.inf, ["api_inf"]),
    ("n.p < $v", 0, ["api_minf"]),
    ("n.p > $v", -1e308, ["api_inf", "cy_num"]),
    ("n.p <= $v", math.inf, ["api_inf", "api_minf", "cy_num"]),
]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("cond, v, want", CASES, ids=[c[0] + " " + str(c[1]) for c in CASES])
def test_a_range_filter_reads_infinity_texts(engines, route, cond, v, want):
    rows = ns463.rows(engines[route], f"MATCH (n:{LABEL}) WHERE {cond} RETURN n.id ORDER BY n.id", {"v": v})
    assert [r[0] for r in rows] == want


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("cond", ["n.p >= $v", "n.p < $v", "n.p > $v", "n.p <= $v"])
def test_nan_texts_match_no_range_filter(engines, route, cond):
    for v in (0, math.inf, -math.inf, -1e308):
        rows = ns463.rows(engines[route], f"MATCH (n:{LABEL}) WHERE {cond} AND n.id IN ['api_nan', 'cy_str_nan'] "
                                          f"RETURN n.id", {"v": v})
        assert rows == [], (cond, v, rows)
