"""4.8.0 m06: a subquery with no RETURN (`CALL { CREATE (:X) }`, `... IN TRANSACTIONS`).

It translated to `WITH SubQuery0 AS ( SELECT ) SELECT * FROM SubQuery0` (invalid SQL; the write was never emitted), or,
with an imported variable, raised "Correlated subquery requires a RETURN clause". Its writes are now translated in the
outer query, as the same clauses written there are.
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


@pytest.mark.parametrize(
    "q", ["CALL { CREATE (:X) } IN TRANSACTIONS", "CALL { CREATE (:X) } IN TRANSACTIONS OF 10 ROWS", "CALL { CREATE (:X) }"]
)
def test_480_m06_a_unit_subquery_writes_what_the_same_create_writes(q):
    assert _stmts(q) == _stmts("CREATE (:X)")
    assert not any(re.search(r"SELECT\s*\)", s) or "SubQuery" in s for s in _stmts(q))
    assert _result(q).is_transactional


def test_480_m06_the_outer_return_still_answers():
    stmts = _stmts("CALL { CREATE (:X) } RETURN 1 AS x")
    assert stmts == _stmts("CREATE (:X) RETURN 1 AS x")
    assert stmts[-1] == "SELECT 1 AS x"


def test_480_m06_an_imported_variable_is_the_outer_row():
    q = "MATCH (a:A) CALL { WITH a SET a.v = 1 } RETURN a.id AS i"
    assert _stmts(q) == _stmts("MATCH (a:A) SET a.v = 1 RETURN a.id AS i")


def test_480_m06_foreach_and_several_writes_in_the_body():
    q = "CALL { CREATE (:X {n: 1}) CREATE (:Y) }"
    assert _stmts(q) == _stmts("CREATE (:X {n: 1}) CREATE (:Y)")
    q = "CALL { FOREACH (i IN [1, 2] | CREATE (:X {n: i})) }"
    assert _stmts(q) == _stmts("FOREACH (i IN [1, 2] | CREATE (:X {n: i}))")


def test_480_m06_an_unbound_import_is_still_an_error():
    with pytest.raises(ValueError, match="Imported variable 'a' is not defined"):
        _stmts("CALL { WITH a SET a.v = 1 }")


@pytest.mark.parametrize(
    "q",
    [
        "MATCH (a:A) CALL { MATCH (b:B) DELETE b } RETURN a",
        "CALL { MATCH (b:B) SET b.v = 1 } IN TRANSACTIONS",
    ],
)
def test_480_m06_a_body_that_reads_is_a_named_error(q):
    """A reading body would multiply the outer rows; it is refused, not written as if it were the outer query's."""
    with pytest.raises(SyntaxError, match="UnsupportedClause: a subquery with no RETURN"):
        _stmts(q)


def test_480_m06_a_subquery_with_a_return_is_unchanged():
    sql = "\n".join(_stmts("CALL { MATCH (n:P) RETURN count(n) AS c } RETURN c"))
    assert "WITH SubQuery0 AS" in sql, sql
