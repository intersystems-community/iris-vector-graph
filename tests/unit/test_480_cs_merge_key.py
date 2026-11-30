"""4.8.0: a MERGE whose property map holds an expression (`MERGE (m:L {id: toString(1)}) SET m.q = 2`) looked its node up by
the expression's text (`FunctionCall(function_name='tostring', ...)`): the node was made under the computed value, the
SET found nothing, and a second run made the node again. The expression is worked out before the MERGE is translated, so
the lookup, the create and every later clause read the same value.

Nothing here runs SQL; the live counterpart is tests/e2e/test_480_cs_merge_key_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

# expression, the parameters, the value it works out to
KEYS = [
    ("toString(1)", {}, "1"),
    ("1 + 1", {}, 2),
    ("$p + 1", {"p": 3}, 4),
    ("$p * 2", {"p": 3}, 6),
    ("-$p", {"p": 3}, -3),
    ("CASE WHEN $p > 1 THEN 'a' ELSE 'b' END", {"p": 3}, "a"),
    ("coalesce(null, 'x')", {}, "x"),
    ("coalesce($missing, 'x')", {"missing": None}, "x"),
    ("toUpper($s)", {"s": "z"}, "Z"),
    ("'a' + 'b'", {}, "ab"),
    ("abs(-3)", {}, 3),
    ("ceil(1.5)", {}, 2.0),
    ("floor(1.5)", {}, 1.0),
    ("toInteger('7')", {}, 7),
    ("$l[0]", {"l": [7, 8]}, 7),
    ("{a: [1, 2]}.a[1]", {}, 2),
    ("[1, 2][0]", {}, 1),
]


def _params(query, params):
    r = translate_to_sql(parse_query(query), dict(params))
    return [p for group in r.parameters for p in group]


@pytest.mark.parametrize("expr,params,value", KEYS)
def test_the_lookup_and_the_create_read_the_computed_value(expr, params, value):
    flat = _params(f"MERGE (m:L {{k: {expr}}}) SET m.q = 2", params)
    assert not any(isinstance(p, str) and p.startswith(("FunctionCall(", "CaseExpression(", "BooleanExpression("))
                   for p in flat), flat
    assert value in flat  # a number is inlined in the lookups; the e2e file reads the stored data
    if isinstance(value, str):
        assert flat.count(value) >= 3  # the existence guard, the create, and the pass that finds the node for the SET


@pytest.mark.parametrize("expr,params,value", KEYS)
def test_the_key_is_worked_out_for_on_create_and_on_match_too(expr, params, value):
    flat = _params(f"MERGE (m:L {{k: {expr}}}) ON CREATE SET m.a = 1 ON MATCH SET m.b = 2", params)
    assert not any(isinstance(p, str) and p.startswith(("FunctionCall(", "CaseExpression(")) for p in flat), flat


@pytest.mark.parametrize("expr", ["sqrt(4)", "size('abc')", "[1, 2] + 3", "$list + 1"])
def test_a_constant_the_translator_cannot_work_out_is_refused_by_name(expr):
    with pytest.raises(ValueError, match="MERGE.*k.*WITH"):
        translate_to_sql(parse_query(f"MERGE (m:L {{k: {expr}}}) SET m.q = 2"), {"list": [1]})


def test_a_relationship_property_expression_is_worked_out_too():
    flat = _params("MATCH (a:A), (b:B) MERGE (a)-[r:R {w: 1 + 1}]->(b)", {})
    assert not any(isinstance(p, str) and p.startswith("FunctionCall(") for p in flat), flat


def test_the_parse_cache_is_not_changed_by_the_translation():
    q = parse_query("MERGE (m:L {k: 1 + 1}) SET m.q = 2")
    translate_to_sql(q, {})
    node = q.query_parts[0].clauses[0].pattern.nodes[0]
    assert type(node.properties["k"]).__name__ == "FunctionCall"


# --- a key read from the rows before the MERGE, with a SET after it: run once per row -------------------------------

ROW_KEYED = [
    "MATCH (n:CMC) MERGE (m:CMA {k: n.k + 1}) SET m.q = 2",
    "MATCH (n:CMC) MERGE (m:CMA {k: n.k}) SET m.q = n.k * 10",
    "MATCH (n:CMC) WITH n.k + 1 AS j MERGE (m:CMA {k: j}) SET m.q = j",
    "WITH abs(-3) AS j MERGE (m:CMA {k: j}) SET m.q = 2",
]


@pytest.mark.parametrize("query", ROW_KEYED)
def test_a_merge_keyed_on_row_values_with_a_set_after_it_is_run_per_row(query):
    from iris_vector_graph.cypher.merge_rows import plan_row_merge

    plan = plan_row_merge(parse_query(query), {})
    assert plan is not None
    assert [type(c).__name__ for c in plan.suffix_parts[0].clauses] == ["MergeClause", "SetClause"]
    bound = plan.bind({v: 1 for v in plan.row_vars})
    merge = bound.query_parts[0].clauses[0]
    assert type(merge.pattern.nodes[0].properties["k"]).__name__ == "Literal"


def test_a_set_that_reads_the_node_of_the_rows_is_left_to_the_static_statements():
    from iris_vector_graph.cypher.merge_rows import plan_row_merge

    assert plan_row_merge(parse_query("MATCH (n:CMC) MERGE (m:CMA {k: n.k}) SET m.q = n"), {}) is None


# --- a temporal value is written as 4.7.2 wrote it (the gate's value matrix) ---------------------------------------------

TEMPORALS = [
    "duration('P1D')", "duration('PT1H')", "duration('PT1H30M')", "duration('PT36H')", "duration('P2W')",
    "duration('P1Y2M')", "date('2020-01-01')", "datetime('2020-01-02T03:04:05Z')",
    "localdatetime('2020-01-02T03:04:05')", "time('10:00:00')", "localtime('10:00:00')",
    "date.truncate('month', date('2020-05-17'))", "duration.between(date('2020-01-01'), date('2020-02-01'))",
    "duration($d)", "date($s)",
]


@pytest.mark.parametrize("expr", TEMPORALS)
def test_a_merge_of_a_temporal_value_is_not_refused(expr):
    params = {"d": "P1D", "s": "2020-01-01"}
    translate_to_sql(parse_query(f"MERGE (m:L {{id: 'x', p: {expr}}})"), params)
    translate_to_sql(parse_query(f"MATCH (a:A), (b:B) MERGE (a)-[:R {{p: {expr}}}]->(b)"), params)


def test_a_computation_beside_a_temporal_is_still_refused():
    with pytest.raises(ValueError, match="MERGE.*p.*WITH"):
        translate_to_sql(parse_query("MERGE (m:L {id: 'x', p: size('abc')})"), {})
