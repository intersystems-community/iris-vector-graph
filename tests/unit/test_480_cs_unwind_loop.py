"""4.8.0: `UNWIND range(1, $n) AS i MERGE ... WITH m, i SET ...` failed with SQLCODE -23, and `... WITH collect(s.k) AS ks
UNWIND ks AS i MERGE (m:L {k: i}) WITH m, i SET m.q = i * 2` wrote the node under a stringified key and no `q` (or failed
with -119 or an IndexError, by how many nodes were collected). Both are lists the statement does not hold until it runs:
the first is built from a parameter, the second is read from the graph by the clauses before the UNWIND. Each is turned
into the list the single-row loop already runs (cypher.merge_rows.plan_unwind_loop): a range whose bounds are worked out
from the parameters, and a list a read-only prefix returns.

Nothing here runs SQL; the live counterpart is tests/e2e/test_480_cs_unwind_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.merge_rows import UNWIND_LOOP_MAX, plan_unwind_loop, plan_unwind_source
from iris_vector_graph.cypher.parser import parse_query

TAIL = "MERGE (m:L {k: i}) WITH m, i SET m.q = i * 2"


@pytest.mark.parametrize(
    "unwind,params,items",
    [
        ("range(1, $n)", {"n": 3}, [1, 2, 3]),
        ("range($a, $b)", {"a": 2, "b": 4}, [2, 3, 4]),
        ("range(1, $n * 2)", {"n": 2}, [1, 2, 3, 4]),
        ("range(0, size($xs) - 1)", {"xs": ["a", "b"]}, [0, 1]),
        ("range($n, 1, -1)", {"n": 3}, [3, 2, 1]),
        ("range(1, $n, 2)", {"n": 6}, [1, 3, 5]),
        ("range(1, $n)", {"n": 0}, []),
    ],
)
def test_a_range_built_from_parameters_runs_as_a_loop_of_single_rows(unwind, params, items):
    plan = plan_unwind_loop(parse_query(f"UNWIND {unwind} AS i {TAIL}"), params)
    assert plan is not None
    assert len(plan.queries) == len(items)
    keys = [q.query_parts[0].clauses[0].pattern.nodes[0].properties["k"].value for q in plan.queries]
    assert keys == items


def test_a_range_beyond_the_limit_is_refused_by_name():
    with pytest.raises(ValueError, match=rf"range\(.*{UNWIND_LOOP_MAX}"):
        plan_unwind_loop(parse_query(f"UNWIND range(1, $n) AS i {TAIL}"), {"n": UNWIND_LOOP_MAX + 1})
    assert plan_unwind_loop(parse_query(f"UNWIND range(1, $n) AS i {TAIL}"), {"n": UNWIND_LOOP_MAX}) is not None


def test_a_range_of_a_missing_or_non_integer_parameter_is_not_planned():
    q = parse_query(f"UNWIND range(1, $n) AS i {TAIL}")
    assert plan_unwind_loop(q, {}) is None
    assert plan_unwind_loop(q, {"n": "3"}) is None


# --- a list the clauses before the UNWIND read -------------------------------------------------------------------


def _source(text):
    return plan_unwind_source(parse_query(text), {})


@pytest.mark.parametrize(
    "head",
    [
        "MATCH (s:S) WITH collect(s.k) AS ks",
        "MATCH (s:S) WHERE s.k > 1 WITH collect(s.k) AS ks",
        "MATCH (s:S) WITH collect(DISTINCT s.k) AS ks",
        "WITH [1, 2, 3] AS ks",
    ],
)
def test_a_list_a_read_only_prefix_returns_is_split_off(head):
    src = _source(f"{head} UNWIND ks AS i {TAIL}")
    assert src is not None
    assert src.name == "ks"
    assert src.prefix.return_clause.items[0].alias == "ks"
    assert src.prefix.query_parts[-1].with_clause is None
    unwind = src.rest().query_parts[0].clauses[0]
    assert unwind.expression.is_parameter and unwind.expression.name == "__unwind_ks"


@pytest.mark.parametrize(
    "text",
    [
        "MATCH (s:S) WITH collect(s.k) AS ks, count(s) AS c UNWIND ks AS i " + TAIL,  # a second column the rest may read
        "MATCH (s:S) SET s.z = 1 WITH collect(s.k) AS ks UNWIND ks AS i " + TAIL,  # a write in the prefix
        "MATCH (s:S) WITH collect(s.k) AS ks UNWIND ks AS i MERGE (m:L {k: i}) SET m.q = size(ks)",  # reads the list
        "UNWIND [1, 2] AS i " + TAIL,  # the list is held: plan_unwind_loop's
        "MATCH (s:S) WITH collect(s.k) AS ks ORDER BY ks UNWIND ks AS i " + TAIL,
    ],
)
def test_other_shapes_are_left_alone(text):
    assert _source(text) is None
