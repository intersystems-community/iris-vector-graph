"""R5: `WHERE NOT n.p < 0.9` found the strings on a typed namespace, where 4.8.0 found none (test_470_number_filters_e2e
test_a_negated_comparison_is_null_for_a_string, test_460_r308_cypher_differential_e2e `NOT (a.age = 8)`).

A typed comparison is `CY_JCMP_T(...) = 1`, and CY_JCMP_T answers null for a comparison openCypher answers null for (a
string against a number, a missing property). IRIS takes `NOT (f(...) = 1)` over a null `f` as true, so the negation
turned null into true. These pin the translation that keeps null null: a negated typed comparison is `f(...) = 0`, and a
negated AND or OR of them is De Morgan's OR or AND of the negated parts, and XOR's two negated sides are negated the
same way, so no `NOT (...)` wraps a CY_JCMP_T call.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *_args):
        return None


M = "MATCH (n:NF) "
SHAPES = {
    "lt": M + "WHERE NOT n.p < 0.9 RETURN n.id",
    "eq_number": M + "WHERE NOT (n.p = 8) RETURN n.id",
    "eq_string_prefilter": M + "WHERE NOT n.p = 'x' RETURN n.id",
    "and": M + "WHERE NOT (n.p >= 0.5 AND n.p <= 1) RETURN n.id",
    "and_is_not_null": M + "WHERE NOT (n.q IS NOT NULL AND n.p < 2.0) RETURN n.id",
    "and_two_props": M + "WHERE NOT (n.p >= 2.0 AND n.name >= 'm') RETURN n.id",
    "or": M + "WHERE NOT (n.p < 0.5 OR n.p > 1) RETURN n.id",
    "not_and_not": M + "WHERE NOT (NOT (n.p < 0.5) AND n.p < 1) RETURN n.id",
    "rel": "MATCH (a:NF)-[r:R]->(b) WHERE NOT r.w < 0.9 RETURN b.id",
    "return": M + "RETURN n.id, NOT (n.p < 0.9) AS x",
    "return_and": M + "RETURN n.id, NOT (n.p < 0.9 AND n.p > 0.1) AS x",
    "xor": M + "WHERE n.p < 0.9 XOR n.q > 2 RETURN n.id",
    "xor_return": M + "RETURN n.id, (n.p < 0.9 XOR n.q > 2) AS x",
}


def _sql(cypher, typed):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    return ("\n;\n".join(r.sql) if isinstance(r.sql, list) else r.sql), r.parameters


def _negated_groups(sql):
    """The text inside each `NOT (` ... `)`, by balanced parentheses."""
    out, i = [], sql.find("NOT (")
    while i >= 0:
        j, depth = i + 4, 0
        for j in range(i + 4, len(sql)):
            depth += {"(": 1, ")": -1}.get(sql[j], 0)
            if depth == 0:
                break
        out.append(sql[i + 5:j])
        i = sql.find("NOT (", i + 1)
    return out


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_no_negation_wraps_a_typed_comparison(shape):
    sql, _ = _sql(SHAPES[shape], True)
    assert "CY_JCMP_T" in sql, sql
    wrapped = [g for g in _negated_groups(sql) if "CY_JCMP_T" in g]
    assert not wrapped, wrapped


@pytest.mark.parametrize("shape", ["lt", "eq_number", "and", "or"])
def test_a_negated_typed_comparison_is_its_answer_zero(shape):
    sql, _ = _sql(SHAPES[shape], True)
    assert "= 0)" in sql, sql


def test_the_prefilter_s_marker_still_binds_once():
    sql, params = _sql(SHAPES["eq_string_prefilter"], True)
    flat = params[-1] if params and isinstance(params[0], list) else params
    assert sql.count("?") == len(flat) and flat[-1] == "x", (sql, params)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_untyped_translation_is_unchanged(shape):
    """The untyped namespace's SQL keeps its `NOT (...)` (4.8.0's, three-valued over IRIS columns and CASE values)."""
    sql, _ = _sql(SHAPES[shape], False)
    assert "CY_JCMP_T" not in sql
