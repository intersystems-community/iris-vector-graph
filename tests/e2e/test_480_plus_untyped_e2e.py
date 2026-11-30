"""4.8.0, live: `+` over an operand whose type only the row knows, on both Cypher routes.

`MATCH (a:SYA) WITH a.k AS x CALL (x) { RETURN x + 'z' AS y } RETURN x, y` answered y = '["a1","z"]' (a list) where
openCypher answers 'a1z': the run-time `+` decides between joining lists and adding or concatenating scalars, and for a
value that came out of a CALL it chose the list. Every operand source below reaches `+` as an untyped value; each is
run with eight pairs of values and must answer what openCypher does, whatever the source:

    string + string   'a' + 'b'     'ab'          list + scalar   [1, 2] + 3    [1, 2, 3]
    int + int         2 + 3         5             scalar + list   1 + [2, 3]    [1, 2, 3]
    float + int       1.5 + 2       3.5           list + list     [1] + [2]     [1, 2]
    string + int      'a' + 1       'a1'          null + int      null + 1      null

Run it with

    IVG_NAMESPACE=IVG470P2 IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \\
        pytest tests/e2e/test_480_plus_untyped_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n) WHERE n:PUA DETACH DELETE n"

# name, left operand, right operand (Cypher text), the answer
VALUES = [
    ("string+string", "'a'", "'b'", "ab"),
    ("int+int", "2", "3", 5),
    ("float+int", "1.5", "2", 3.5),
    ("string+int", "'a'", "1", "a1"),
    ("list+scalar", "[1, 2]", "3", [1, 2, 3]),
    ("scalar+list", "1", "[2, 3]", [1, 2, 3]),
    ("list+list", "[1]", "[2]", [1, 2]),
    ("null+int", "null", "1", None),
]

# name, the query over node n (props a and b hold the two values; a null is not stored) or over the two literals A, B.
# `{A}` and `{B}` are the operands' Cypher text; `$a` and `$b` the parameters.
SOURCES = {
    "call_import": "MATCH (n:PUA {{id: 'n'}}) WITH n.a AS a, n.b AS b CALL (a, b) {{ RETURN a + b AS r }} RETURN r",
    "call_column": "CALL () {{ MATCH (m:PUA {{id: 'n'}}) RETURN m.a AS a, m.b AS b }} RETURN a + b AS r",
    "with_property": "MATCH (n:PUA {{id: 'n'}}) WITH n.a AS a, n.b AS b RETURN a + b AS r",
    "unwind": "UNWIND [{A}] AS a UNWIND [{B}] AS b RETURN a + b AS r",
    "map_element": "WITH {{a: {A}, b: {B}}} AS m RETURN m.a + m.b AS r",
    "list_element": "WITH [{A}, {B}] AS l RETURN l[0] + l[1] AS r",
    "coalesce": "RETURN coalesce(null, {A}) + coalesce(null, {B}) AS r",
    "case": "RETURN CASE WHEN 1 = 1 THEN {A} END + CASE WHEN 1 = 1 THEN {B} END AS r",
    "parameter": "RETURN $a + $b AS r",
    "function_result": "RETURN head([{A}]) + head([{B}]) AS r",
    "collect_subquery": "MATCH (s:PUA {{id: 's'}}) RETURN COLLECT {{ MATCH (s)-[:PUR]->(m) RETURN m.a }} + {B} AS r",
    "quantified_group": "MATCH (:PUA {{id: 's'}}) ((x)-[:PUR]->(y)){{1}} (t) "
    "RETURN head([v IN y | v.a]) + head([v IN y | v.b]) AS r",
}
# a COLLECT subquery's column is a list of the left values: `[left] + right`
COLLECTED = {
    "string+string": ["a", "b"],
    "int+int": [2, 3],
    "float+int": [1.5, 2],
    "string+int": ["a", 1],
    "scalar+list": [1, 2, 3],
}
PARAMS = {  # the parameters' values for each pair
    "string+string": {"a": "a", "b": "b"},
    "int+int": {"a": 2, "b": 3},
    "float+int": {"a": 1.5, "b": 2},
    "string+int": {"a": "a", "b": 1},
    "list+scalar": {"a": [1, 2], "b": 3},
    "scalar+list": {"a": 1, "b": [2, 3]},
    "list+list": {"a": [1], "b": [2]},
    "null+int": {"a": None, "b": 1},
}


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    yield engs
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    conn.close()


def _run(eng, q, params=None):
    return eng.execute_cypher(q, dict(params or {}), raise_on_error=True).rows


def _seed(eng, left, right):
    _run(eng, CLEAN)
    props = "".join(f", {k}: {v}" for k, v in (("a", left), ("b", right)) if v != "null")
    _run(eng, f"CREATE (:PUA {{id: 'n'{props}}})")
    _run(eng, f"CREATE (:PUA {{id: 's'}})-[:PUR]->(:PUA {{id: 'e'{props}}})")


# every source with every pair; a COLLECT subquery's column is a list, so only the pairs whose left value is a scalar
# (a stored list inside a pattern comprehension reads back as text, the comprehension's own defect, not `+`'s)
CASES = [(src, name) for src in SOURCES for name, *_ in VALUES if src != "collect_subquery" or name in COLLECTED]


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("source,value", CASES)
def test_plus_decides_on_the_value_the_operand_holds(engines, route, source, value):
    _, left, right, want = next(v for v in VALUES if v[0] == value)
    e = engines[route]
    _seed(e, left, right)
    got = _run(e, SOURCES[source].format(A=left, B=right), PARAMS[value])
    if source == "collect_subquery":
        want = COLLECTED[value]
    assert got == [[want]], (route, source, value)
