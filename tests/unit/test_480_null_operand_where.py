"""4.8.0: an AND / OR with a null operand in a WHERE emits SQL that IRIS accepts.

`WHERE $p IS NULL OR k.p = $p`, run with `$p = null`, makes `k.p = null` a SQL NULL operand. The three-valued
combination was written `CASE WHEN (c) THEN (1=1) ELSE NULL END` (OR) or `CASE WHEN NOT (c) THEN (1=0) ELSE NULL END`
(AND). IRIS reads `(1=1)` there as a value, not a condition, and refuses the statement (SQLCODE -1, "`)` expected,
`=` found"), in a read, and in the SELECT a write captures its rows with. A WHERE takes the condition as
`(CASE ... THEN 1 ELSE NULL END) = 1`, the form `x IN [a, null]` already uses.

The live answers (the rows a read returns, the nodes a SET changes) are in tests/e2e/test_480_param_arity_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def _statements(query, params):
    result = translate_to_sql(parse_query(query), params)
    sqls = result.sql if isinstance(result.sql, list) else [result.sql]
    return list(zip(sqls, result.parameters or [[]] * len(sqls)))


def _where(sql: str) -> str:
    return sql.split("\nWHERE ", 1)[1]


NULL_OPERAND_QUERIES = [
    ("or-null-guard", "MATCH (k:K) WHERE $p IS NULL OR k.p = $p RETURN k.id AS id", {"p": None}),
    ("or-null-guard-set", "MATCH (k:K) WHERE $p IS NULL OR k.p = $p SET k.x = 1", {"p": None}),
    ("or-null-literal", "MATCH (k:K) WHERE k.id = 'a' OR null RETURN k.id AS id", {}),
    ("and-null-literal", "MATCH (k:K) WHERE k.id = 'a' AND null RETURN k.id AS id", {}),
    ("and-null-param", "MATCH (k:K) WHERE k.p = 'x' AND k.q = $p RETURN k.id AS id", {"p": None}),
    ("not-or-null", "MATCH (k:K) WHERE NOT (k.id = 'a' OR null) RETURN k.id AS id", {}),
]


@pytest.mark.parametrize("name,query,params", NULL_OPERAND_QUERIES, ids=[c[0] for c in NULL_OPERAND_QUERIES])
def test_a_where_never_holds_a_boolean_sentinel_as_a_case_value(name, query, params):
    capture = _statements(query, params)[0][0]
    where = _where(capture)
    assert not re.search(r"THEN \(1=[01]\)", where), where


def test_a_null_or_operand_compares_the_case_with_one():
    sql, bound = _statements("MATCH (k:K) WHERE $p IS NULL OR k.p = $p RETURN k.id AS id", {"p": None})[0]
    where = _where(sql)
    assert "CASE WHEN ((? IS NULL)) THEN 1 ELSE NULL END) = 1" in where, where
    assert bound.count(None) == 1


def test_a_null_and_operand_compares_the_case_with_one():
    sql, _ = _statements("MATCH (k:K) WHERE k.id = 'a' AND null RETURN k.id AS id", {})[0]
    where = _where(sql)
    assert "THEN 0 ELSE NULL END) = 1" in where, where


def test_a_return_item_still_reads_the_three_valued_value():
    sql, _ = _statements("MATCH (k:K) RETURN k.id AS i, (k.p = 'x' OR null) AS r", {})[0]
    select = sql.split("FROM Graph_KG.nodes", 1)[0]
    assert "THEN 1 ELSE NULL END" in select and "= 1" not in select.split("AS r")[0].split("THEN 1 ELSE NULL END")[-1]
