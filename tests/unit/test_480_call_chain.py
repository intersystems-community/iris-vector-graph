"""4.8.0: a procedure call is one CTE of its own, joined into the statement wherever the call stands.

Before, a procedure became one CTE named for the procedure and only a CALL that opened the query joined it, so a second
CALL lost the first one's yielded names and a CALL after a MATCH read a CTE the statement never selected from. No
database is used: parse and translate only; tests/e2e/test_480_call_e2e.py runs the same queries against one.
"""

import re

import pytest

from iris_vector_graph.cypher import ast
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _translate(query, params=None):
    return translate_to_sql(parse_query(query), dict(params or {}))


def _sql(query, params=None):
    r = _translate(query, params)
    return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)


def _flat(params):
    out = []
    for v in params:
        out.extend(_flat(v) if isinstance(v, (list, tuple)) else [v])
    return out


def _cte_names(sql):
    return re.findall(r"(?:^WITH |^),?\s*(\w+) AS \(\n", sql, re.M)


def _joins(sql, cte):
    """Whether the final SELECT reads CTE `cte`: in its FROM, or by a JOIN."""
    final = sql.rsplit("\n)\nSELECT", 1)[-1]
    return re.search(rf"(?:FROM|JOIN|,)\s+{cte}\b", final) is not None


def test_a_second_call_is_a_cte_of_its_own_and_keeps_the_first_calls_names():
    sql = _sql("CALL ivg.neighbors('a') YIELD neighbor CALL ivg.neighbors('b') YIELD neighbor AS nb2 "
               "RETURN neighbor, nb2")
    names = [n for n in _cte_names(sql) if not n.startswith("Stage")]
    assert len(names) == 2 and len(set(names)) == 2, sql
    r = _translate("CALL ivg.neighbors('a') YIELD neighbor CALL ivg.neighbors('b') YIELD neighbor AS nb2 "
                   "RETURN neighbor, nb2")
    assert _flat(r.parameters) == ["a", "b"]
    assert "nb2" in sql


def test_a_second_call_of_another_procedure_is_read_beside_the_first():
    q = ("CALL ivg.neighbors('a') YIELD neighbor CALL ivg.ppr(['a']) YIELD node AS pn, score "
         "RETURN neighbor, pn, score")
    sql = _sql(q)
    names = [n for n in _cte_names(sql) if not n.startswith("Stage")]
    assert len(names) == 2 and len(set(names)) == 2, sql
    assert _joins(sql, names[0]) or "FROM Stage" in sql
    assert re.search(r"CROSS JOIN PPR\b", sql) and "PPR_Y.node AS pn" in sql and "PPR_Y.node," not in sql


def _stage_text(sql, stage):
    return sql.split(f"{stage} AS (", 1)[1].split("\n)\n", 1)[0]


def test_a_call_after_a_match_joins_its_cte():
    r = _translate("MATCH (n:X) CALL ivg.neighbors('a') YIELD neighbor RETURN n.node_id AS id, neighbor")
    sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
    assert "Neighbors AS (" in sql
    selecting = sql.split("Neighbors AS (", 1)[1].split("\n)\n", 1)[1]
    assert re.search(r"(?:JOIN|FROM|,)\s+Neighbors\b", selecting), sql
    assert _flat(r.parameters) == ["a", "X"]


def test_a_call_after_a_match_joins_its_cte_into_the_with_stage_that_follows():
    r = _translate("MATCH (n:X) CALL ivg.neighbors('a') YIELD neighbor WITH n, neighbor "
                   "RETURN n.node_id AS id, neighbor")
    sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
    assert re.search(r"(?:JOIN|FROM|,)\s+Neighbors\b", _stage_text(sql, "Stage1")), sql
    assert _flat(r.parameters) == ["a", "X"]


def test_a_call_after_a_with_binds_the_ctes_params_before_the_stages():
    r = _translate("MATCH (n:X) WITH n CALL ivg.neighbors('a') YIELD neighbor RETURN n.node_id AS id, neighbor")
    sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
    assert sql.index("Neighbors AS (") < sql.index("Stage1 AS (")
    assert _flat(r.parameters) == ["a", "X"]
    assert _joins(sql, "Neighbors"), sql


def test_a_clause_after_a_call_that_follows_a_match_is_a_part_of_the_query():
    q = parse_query("MATCH (n:X) CALL ivg.ppr(['a']) YIELD node, score SET n.s = score")
    assert not q.subsequent_queries
    assert q.query_parts[0].procedure_call is not None and q.query_parts[0].with_clause.star is True
    assert len(q.query_parts) == 2 and q.query_parts[1].clauses
    r = _translate("MATCH (n:X) CALL ivg.ppr(['a']) YIELD node, score SET n.s = score")
    sql = "\n".join(str(x) for x in r.sql)
    assert re.search(r"CROSS JOIN PPR\b", sql) and "CY_TYPED(Stage1.score)" in sql


def test_a_match_after_a_call_that_follows_a_match_is_a_part_of_the_query():
    q = parse_query("MATCH (n:X) CALL ivg.neighbors('a') YIELD neighbor MATCH (m {node_id: neighbor}) "
                    "RETURN n.node_id AS a, m.node_id AS b")
    assert not q.subsequent_queries and q.return_clause is not None
    _translate("MATCH (n:X) CALL ivg.neighbors('a') YIELD neighbor MATCH (m {node_id: neighbor}) "
               "RETURN n.node_id AS a, m.node_id AS b")


def test_a_call_with_nothing_after_it_is_still_the_head_of_the_query():
    q = parse_query("CALL ivg.neighbors('a') YIELD neighbor RETURN neighbor")
    assert q.procedure_call is not None and not q.query_parts
