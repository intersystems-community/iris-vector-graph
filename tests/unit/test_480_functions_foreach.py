"""4.8.0 m04, m05: FOREACH over a list that is not a literal, and a FOREACH inside a FOREACH.

m04: `MATCH p = (a)-[:R]->(b) FOREACH (n IN nodes(p) | SET n.v = 1)` (the manual's own example) translated to
`SELECT None.node_id`: only a literal list was expanded, and any other ran the body once with the variable unbound.
m05: a FOREACH inside a FOREACH translated to no statement at all, so the query wrote nothing and said nothing.

The body is translated once per element, as a literal list always was. The elements are known while translating for a
literal list, a parameter's list, `range()` of integers, a list of bound variables and `nodes(p)` / `relationships(p)`
of a fixed-length path; any other list (a property, a WITH column, `collect()`) is a named error, not a run with the
variable unbound.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _result(query, params=None):
    return translate_to_sql(parse_query(query), params or {})


def _stmts(query, params=None):
    r = _result(query, params)
    return [s for s in (r.sql if isinstance(r.sql, list) else [r.sql]) if s and s.strip()]


def _capture_selects(stmts):
    """The first line of each captured-ids read (`__capture_ids__ wN` then its SELECT)."""
    return [s.split("\n")[1] for s in stmts if s.startswith("__capture_ids__")]


def _prop_values(query, key, params=None):
    """The values a CREATE writes for property `key`, in statement order (the marker list is [graph/id..., key, value])."""
    out = []
    for binds in _result(query, params).parameters:
        if key in binds:
            at = binds.index(key)
            if at + 1 < len(binds) and binds[at + 1] != key and not (isinstance(binds[at + 1], str) and re.fullmatch(r"[0-9a-f-]{36}", binds[at + 1])):
                out.append(binds[at + 1])
    return out


def test_480_m04_nodes_of_a_path_sets_each_node_of_the_path():
    stmts = _stmts("MATCH p = (a)-[:R]->(b) FOREACH (n IN nodes(p) | SET n.v = 1)")
    assert not any("None." in s for s in stmts), stmts
    # one capture per node of the path: the source's id (n0) and the target's (n1)
    firsts = sorted(_capture_selects(stmts))
    assert firsts == ["SELECT n0.node_id, n0.graph_id", "SELECT n1.node_id, n1.graph_id"], firsts
    assert sum(1 for s in stmts if s.startswith("UPDATE Graph_KG.rdf_props")) == 2, stmts


def test_480_m04_relationships_of_a_path_sets_each_relationship():
    stmts = _stmts("MATCH p = (a)-[r:R]->(b) FOREACH (x IN relationships(p) | SET x.w = 1)")
    updates = [s for s in stmts if s.startswith("UPDATE Graph_KG.rdf_edges")]
    assert len(updates) == 1 and "None." not in updates[0], stmts


def test_480_m04_a_list_of_bound_variables():
    stmts = _stmts("MATCH (a:A), (b:B) FOREACH (n IN [a, b] | SET n.v = 1)")
    assert not any("__foreach_literal__" in s for s in stmts), stmts
    firsts = sorted(_capture_selects(stmts))
    assert firsts == ["SELECT n0.node_id, n0.graph_id", "SELECT n2.node_id, n2.graph_id"], firsts


def test_480_m04_range_of_integers_runs_the_body_once_per_value():
    assert _prop_values("FOREACH (i IN range(1, 3) | CREATE (:P {i: i}))", "i") == [1, 2, 3]
    assert _prop_values("FOREACH (i IN range(0, 6, 3) | CREATE (:P {i: i}))", "i") == [0, 3, 6]
    assert _prop_values("FOREACH (i IN range(3, 1, -1) | CREATE (:P {i: i}))", "i") == [3, 2, 1]


def test_480_m04_a_parameters_list_runs_the_body_once_per_element():
    assert _prop_values("FOREACH (i IN $l | CREATE (:P {i: i}))", "i", {"l": [5, 6]}) == [5, 6]
    assert _stmts("FOREACH (i IN $l | CREATE (:P {i: i}))", {"l": []}) == []


@pytest.mark.parametrize(
    "q",
    [
        "MATCH (n) FOREACH (x IN n.tags | CREATE (:T {v: x}))",
        "MATCH (n) WITH collect(n) AS ns FOREACH (x IN ns | SET x.v = 1)",
        "UNWIND [[1]] AS row FOREACH (x IN row | CREATE (:T {v: x}))",
        "MATCH p = (a)-[:R*1..2]->(b) FOREACH (x IN nodes(p) | SET x.v = 1)",
        "FOREACH (i IN range(1, $n) | CREATE (:P {i: i}))",
    ],
)
def test_480_m04_a_list_only_the_rows_know_is_a_named_error(q):
    with pytest.raises(SyntaxError, match="UnsupportedClause: FOREACH takes a list known when the query is translated"):
        _stmts(q, {"n": 3})


def test_480_m05_nested_foreach_runs_the_inner_body_once_per_pair():
    q = "FOREACH (i IN [1, 2] | FOREACH (j IN [7, 8, 9] | CREATE (:P {i: i, j: j})))"
    stmts = _stmts(q)
    assert sum(1 for s in stmts if s.startswith("INSERT INTO Graph_KG.nodes")) == 6, stmts
    assert _prop_values(q, "i") == [1, 1, 1, 2, 2, 2]
    assert _prop_values(q, "j") == [7, 8, 9, 7, 8, 9]


def test_480_m05_an_empty_inner_list_writes_nothing():
    assert _stmts("FOREACH (i IN [1, 2] | FOREACH (j IN [] | CREATE (:P {i: i})))") == []


def test_480_m05_nested_foreach_over_a_matched_node():
    stmts = _stmts("MATCH (a:A) FOREACH (i IN [1] | FOREACH (n IN [a] | SET n.v = 1))")
    assert sum(1 for s in stmts if s.startswith("UPDATE Graph_KG.rdf_props")) == 1, stmts
    assert not any("__foreach_literal__" in s or "None." in s for s in stmts), stmts


def test_480_foreach_loop_variable_does_not_leak_after_the_clause():
    with pytest.raises(SyntaxError):
        _stmts("MATCH (a) FOREACH (i IN [1] | SET a.v = 1) SET a.w = i")
