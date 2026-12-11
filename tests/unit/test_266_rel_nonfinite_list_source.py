"""Spec 266 r307 rel any_beside: a list predicate over `[r.p]` with r.p a Cypher-written NaN or infinity.

CY_RPJSON_T spells a marked float NaN, Infinity or -Infinity, which no JSON parser IRIS has accepts, so the list
predicate's JSON_TABLE failed the statement (-400 "3:Parsing error"). 4.8.0 answered `any(e IN [r.p] WHERE e IS NOT
NULL)` True there: its list held the stored text. A list predicate's source (JSON_TABLE's argument) lists such a leaf
as its stored text, the JSON string "NAN", "INF" or "-INF"; a list RETURN keeps the float. The live answers are
r307's rel any_beside cells (tests/e2e/test_460_r307_value_matrix_e2e.py, oracle True).
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    def __init__(self, typed: bool):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *a):
        return None


def _sql(cypher: str, typed: bool = True) -> str:
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    return r.sql if isinstance(r.sql, str) else r.sql[-1]


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


#: the three spellings CY_RPJSON_T gives a marked float that no JSON IRIS parses holds, each as its stored text
NONFINITE_CASE = """WHEN 'NaN' THEN '"NAN"' WHEN 'Infinity' THEN '"INF"' WHEN '-Infinity' THEN '"-INF"' ELSE"""
REL = "MATCH (h {node_id: 'x'})-[r:R]->(t) "
PREDICATES = ["any", "all", "none", "single"]


def _json_table_sources(sql: str) -> list:
    """Each JSON_TABLE's first argument (balanced parentheses)."""
    out = []
    for m in re.finditer(r"JSON_TABLE\(", sql):
        depth, i = 0, m.end()
        while not (depth == 0 and sql[i] == ","):
            depth += {"(": 1, ")": -1}.get(sql[i], 0)
            i += 1
        out.append(sql[m.end():i])
    return out


@pytest.mark.parametrize("fn", PREDICATES)
def test_a_list_predicate_source_lists_a_nonfinite_rel_leaf_as_its_text(fn):
    sql = _sql(REL + f"RETURN t.node_id, {fn}(e IN [r.p] WHERE e IS NOT NULL)")
    sources = _json_table_sources(sql)
    assert len(sources) == 1, sql
    assert NONFINITE_CASE in sources[0] and "Graph_KG.CY_RPJSON_T(" in sources[0], sources[0]


def test_a_returned_list_keeps_the_float():
    sql = _sql(REL + "RETURN t.node_id, [r.p] AS l")
    assert NONFINITE_CASE not in sql and "CY_RPJSON_T(" in sql, sql


def test_a_list_predicate_returned_beside_its_list_keeps_the_list_float():
    sql = _sql(REL + "RETURN [r.p] AS l, any(e IN [r.p] WHERE e IS NOT NULL) AS a")
    assert sql.count(NONFINITE_CASE) == 1, sql


def test_an_untyped_translation_is_unchanged():
    assert NONFINITE_CASE not in _sql(REL + "RETURN any(e IN [r.p] WHERE e IS NOT NULL)", typed=False)


def test_a_node_list_predicate_is_unchanged():
    """A node's NaN in a list fails the statement as in 4.8.0 (KNOWN_ISSUES, test_a_list_predicate_over_a_stored_nan_fails)."""
    sql = _sql("MATCH (n) RETURN any(e IN [n.p] WHERE e IS NOT NULL)")
    assert NONFINITE_CASE not in sql, sql
