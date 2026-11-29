"""4.8.0 m02: `id(r)` and `elementId(r)` of a relationship.

`rdf_edges` has no `node_id` column (its key is the identity column `edge_id`); the translation read `e3.node_id`, so the
statement failed (SQLCODE -29) on any relationship. `WHERE id(r) = 5` already read `edge_id`.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def test_480_m02_id_of_a_relationship_is_its_edge_id():
    sql = _sql("MATCH (a:Person)-[r:KNOWS]->(b:Person) RETURN id(r) AS x")
    assert sql.splitlines()[0] == "SELECT e3.edge_id AS x", sql
    assert "JOIN Graph_KG.rdf_edges e3" in sql, sql


def test_480_m02_element_id_of_a_relationship_is_its_edge_id_as_text():
    sql = _sql("MATCH (a:Person)-[r:KNOWS]->(b:Person) RETURN elementId(r) AS x")
    assert sql.splitlines()[0] == "SELECT CAST(e3.edge_id AS VARCHAR(64)) AS x", sql


def test_480_m02_the_alias_that_is_read_is_the_relationships_own():
    """The relationship's alias is e3 (after the nodes n0, n2 and the labels); not the node a's."""
    sql = _sql("MATCH (a)-[r:KNOWS]->(b) RETURN id(a) AS a, id(r) AS r, id(b) AS b")
    first = sql.splitlines()[0]
    assert first == "SELECT n0.node_id AS a, e2.edge_id AS r, n1.node_id AS b", sql


def test_480_m02_undirected_relationship_reads_the_edge_id_of_its_cte():
    sql = _sql("MATCH (a)-[r]-(b) RETURN id(r) AS x")
    assert "SELECT e2.edge_id AS x" in sql and "edge_id, graph_id" in sql, sql


def test_480_m02_a_relationship_a_with_passed_on_keeps_its_id_column():
    sql = _sql("MATCH (a)-[r:KNOWS]->(b) WITH r RETURN id(r) AS x")
    assert "e2.edge_id AS __edge_r_id" in sql and "SELECT Stage1.__edge_r_id AS x" in sql, sql


def test_480_m02_a_grouped_relationship_keeps_its_id_column():
    sql = _sql("MATCH (a)-[r]->(b) WITH r, count(*) AS c RETURN id(r) AS i, c")
    assert "SELECT Stage1.__edge_r_id AS i, Stage1.c AS c" in sql, sql


def test_480_m02_node_ids_are_unchanged():
    sql = _sql("MATCH (a:Person) RETURN id(a) AS x, elementId(a) AS y")
    assert sql.splitlines()[0] == "SELECT n0.node_id AS x, n0.node_id AS y", sql


def test_480_m02_the_list_a_variable_length_pattern_binds_is_a_named_error():
    with pytest.raises(SyntaxError, match="InvalidArgumentType: id\\(\\) takes a node or a relationship"):
        _sql("MATCH (a)-[r:R*1..2]->(b) RETURN id(r) AS x")


def test_480_m02_where_and_return_read_the_same_column():
    sql = _sql("MATCH (a)-[r:KNOWS]->(b) WHERE id(r) = 5 RETURN id(r) AS x")
    assert "WHERE e2.edge_id = 5" in sql and sql.splitlines()[0] == "SELECT e2.edge_id AS x", sql
