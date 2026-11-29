"""4.6.0 R305 follow-up, offline: a CREATE or MERGE between matched endpoints whose relationship property is computed
from the row (`{w: a.id}`) was refused while translating, because the writer stored literals, parameters and a WITH's
columns only and a row's value was silently lost.

4.8.0 stores it: the translator lifts the value into a WITH column the writer reads (tests/unit/test_480_scope.py). What
stays refused is a value computed from a variable the same clause creates, which has no row to read from yet.
Live: tests/e2e/test_460_r305_refuse_row_props_e2e.py and tests/e2e/test_480_scope_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql
from iris_vector_graph.errors import GraphWriteError

MATCHED = "MATCH (a:Z {name: 'a'}), (b:Z {name: 'b'}) "


class _MultigraphEngine:
    def is_multigraph(self, graph):
        return True

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *a):
        return None


@pytest.mark.parametrize("engine", [None, _MultigraphEngine()])
@pytest.mark.parametrize(
    "tail",
    [
        "CREATE (a)-[:T {w: a.name, k: 1}]->(b)",
        "MERGE (a)-[:T {w: a.name}]->(b)",
        "CREATE (a)-[:T {l: [a.name, 1]}]->(b)",
        "CREATE (a)-[:T {w: 1 + 2}]->(b)",
    ],
)
def test_a_row_computed_property_is_written(tail, engine):
    r = translate_to_sql(parse_query(MATCHED + tail), {}, engine=engine)
    assert r.sql


@pytest.mark.parametrize("engine", [None, _MultigraphEngine()])
@pytest.mark.parametrize(
    "q",
    [
        "CREATE (x:Z {name: 'a'})-[:T {w: x.name}]->(y:Z {name: 'b'})",
        "CREATE (x:Z {name: 'a'})-[:T {l: [x.name, 1]}]->(y:Z {name: 'b'})",
    ],
)
def test_a_property_computed_from_a_node_the_clause_creates_is_refused(q, engine):
    with pytest.raises(GraphWriteError, match="computed from variables the same clause creates"):
        translate_to_sql(parse_query(q), {}, engine=engine)


@pytest.mark.parametrize(
    "q, params",
    [
        (MATCHED + "CREATE (a)-[:T {w: 7, l: [1, 2], m: {k: 'x'}}]->(b)", None),
        (MATCHED + "CREATE (a)-[:T {w: $p}]->(b)", {"p": 5}),
        (MATCHED + "WITH a, b, split('x,y', ',') AS roles MERGE (a)-[:T {r: roles}]->(b)", None),
        ("CREATE (a:Z)-[:T {w: 7}]->(b:Z)", None),
    ],
)
def test_a_storable_property_is_not_refused(q, params):
    translate_to_sql(parse_query(q), params or {})
