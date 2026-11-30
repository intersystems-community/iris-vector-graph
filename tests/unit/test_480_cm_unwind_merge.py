"""4.8.0: `UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row ...` built a stage that named the UNWIND's
JSON_TABLE alias without selecting from it (SQLCODE -23). Such a query now runs as one statement set per row.

Nothing here runs SQL: each case reads the translation. The live counterpart, which reads back the database, is
tests/e2e/test_480_cm_unwind_merge_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.merge_rows import plan_unwind_loop
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql
from tests.unit.cm_support_480 import dangling_aliases, statements


# --- 2. UNWIND ... MERGE ... WITH m, row ------------------------------------------------------------------------------

ROWS = [{"id": "a", "t": 10, "tid": "t1", "x": 1}, {"id": "b", "t": 20, "tid": "t2", "x": 2}]

UNWIND_PIPELINES = [
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row SET m.q = row.t",
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row CREATE (m)-[:R]->(:T {id: row.tid})",
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row MATCH (t:T {id: row.tid}) SET t.q = m.id",
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row SET m.x = row.x "
    "MERGE (m)-[:R]->(t:T {id: row.tid}) RETURN count(*)",
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row WHERE row.t > 10 SET m.q = row.t",
    "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row.t AS t SET m.q = t",
    "UNWIND $rows AS row CREATE (m:L {id: row.id}) WITH m, row SET m.q = row.t RETURN count(*)",
    "UNWIND $rows AS row CREATE (m:L {id: row.id}) WITH m, row CREATE (m)-[:R]->(:T {id: row.tid})",
]


def pipeline_statements(query, params):
    """What the engine runs: the per-row plan's statements when there is a plan, else the query's own."""
    plan = plan_unwind_loop(parse_query(query), params)
    if plan is None:
        return statements(query, params)
    out = []
    for q in plan.queries:
        r = translate_to_sql(q, dict(params))
        out.extend(r.sql if isinstance(r.sql, list) else [r.sql])
    return out


@pytest.mark.parametrize("query", UNWIND_PIPELINES)
def test_unwind_merge_with_row_names_no_dangling_alias(query):
    for sql in pipeline_statements(query, {"rows": ROWS}):
        assert dangling_aliases(sql) == set(), sql


@pytest.mark.parametrize("query", UNWIND_PIPELINES)
def test_unwind_merge_with_row_plans_one_query_per_row(query):
    plan = plan_unwind_loop(parse_query(query), {"rows": ROWS})
    assert plan is not None
    assert len(plan.queries) == len(ROWS)


def test_each_row_query_holds_that_rows_values_and_no_unwind():
    plan = plan_unwind_loop(parse_query(UNWIND_PIPELINES[0]), {"rows": ROWS})
    texts = ["\n".join(statements_of(q)) for q in plan.queries]
    assert "UNWIND" not in texts[0].upper()
    assert "'a'" in "".join(repr(p) for p in translate_to_sql(plan.queries[0], {"rows": ROWS}).parameters)
    assert "'b'" in "".join(repr(p) for p in translate_to_sql(plan.queries[1], {"rows": ROWS}).parameters)


def statements_of(q):
    r = translate_to_sql(q, {"rows": ROWS})
    return r.sql if isinstance(r.sql, list) else [r.sql]


def test_a_plan_is_not_made_where_the_row_is_not_carried_past_the_merge():
    # nothing after the WITH reads `row`: the static statements are right and stay
    q = "UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m SET m.x = 1"
    assert plan_unwind_loop(parse_query(q), {"rows": ROWS}) is None


def test_a_plan_is_not_made_for_a_list_the_query_does_not_hold():
    q = "MATCH (n:N) WITH collect(n.id) AS ids UNWIND ids AS i MERGE (m:L {id: i}) WITH m, i SET m.q = i"
    assert plan_unwind_loop(parse_query(q), {}) is None


def test_a_range_of_literals_is_a_list_the_query_holds():
    q = "UNWIND range(1, 3) AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i * 2"
    plan = plan_unwind_loop(parse_query(q), {})
    assert plan is not None and len(plan.queries) == 3
    q = "UNWIND range(0, 10, 5) AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i"
    assert len(plan_unwind_loop(parse_query(q), {}).queries) == 3
    # a range with a parameter bound runs per row too (4.8.0, tests/unit/test_480_cs_unwind_loop.py); one whose value
    # the query does not hold stays on the static statements
    q = "UNWIND range(1, $n) AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i"
    assert len(plan_unwind_loop(parse_query(q), {"n": 3}).queries) == 3
    assert plan_unwind_loop(parse_query(q), {}) is None
