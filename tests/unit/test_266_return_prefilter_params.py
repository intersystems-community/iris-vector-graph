"""Spec 266 census item 22: a typed stored-value equality in a RETURN item binds no parameter it does not use.

On a typed namespace `n.p = 'x'` is CY_JCMP_T with a prefilter `val = ?` binding 'x' (`_typed_val_prefilter`), so a
WHERE finds the row by an index. A RETURN item reads the comparison's three-valued form (`tri_valued_predicates`), which
left the prefilter out while the RETURN still moved its bind into the SELECT list: one parameter more than markers, and
IRIS refused the statement, "Incorrect number of parameters" (TCK Return6 [6],
`RETURN a.name, {foo: a.name = 'Andres', kids: collect(child.name)}`). The three-valued form keeps the prefilter.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

_QUOTED = re.compile(r"'(?:[^']|'')*'")


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _translate(cypher, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), {"v": "x"}, engine=_Engine(typed))
    sqls = [r.sql] if isinstance(r.sql, str) else list(r.sql)
    params = r.parameters if r.parameters and isinstance(r.parameters[0], list) else [r.parameters or []]
    return sqls, params


RETURN_COMPARISONS = [
    "MATCH (a {name: 'Andres'})<-[:FATHER]-(child) RETURN a.name, {foo: a.name = 'Andres', kids: collect(child.name)}",
    "MATCH (n) RETURN n.p = 'x' AS b",
    "MATCH (n) RETURN n.p = true AS b",
    "MATCH (n) RETURN {k: n.p = 'x'} AS m",
    "MATCH (n) RETURN n.p = 'x' AS b, count(*) AS c",
    "MATCH (n) WITH n.p = 'x' AS b RETURN b",
    "MATCH (n) WHERE n.q = 'y' RETURN n.p = 'x' AS b",
    "MATCH (n) RETURN n.p = $v AS b",
    "MATCH (n) RETURN CASE WHEN n.p = 'x' THEN 1 ELSE 0 END AS b",
    "MATCH (n) RETURN [n.p = 'x', n.q = true] AS l",
    "MATCH (n) RETURN NOT (n.p = 'x') AS b",
    "MATCH (n) RETURN n.p = 'x' AND n.q = true AS b",
    "MATCH (n) RETURN n.p IN ['x', true] AS b",
    "MATCH (n) RETURN n.p <> 'x' AS b",
    "MATCH (n) RETURN n.p = 'x' AS b ORDER BY b",
    "MATCH (a)-[r:R]->(b) RETURN r.p = 'x' AS b",
    "MATCH (n) WITH n, n.p = 'x' AS b WHERE b RETURN n.node_id",
]


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize("cypher", RETURN_COMPARISONS)
def test_every_statement_binds_as_many_parameters_as_it_has_markers(cypher, typed):
    sqls, params = _translate(cypher, typed)
    assert len(sqls) == len(params)
    for sql, ps in zip(sqls, params):
        assert _QUOTED.sub("", sql).count("?") == len(ps), (sql, ps)


def test_a_where_equality_keeps_its_index_prefilter():
    sqls, params = _translate("MATCH (n) WHERE n.p = 'x' RETURN n.node_id")
    where = sqls[-1].split("\nWHERE ", 1)[1]
    assert re.search(r"p\d+\.val = \? AND Graph_KG\.CY_JCMP_T\(", where), where
    assert params[-1].count("x") == 1
