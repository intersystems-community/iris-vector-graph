"""4.8.0: Cypher scope errors and computed values the openCypher TCK never exercises.

Translate-level only (no database): each case parses and translates a query, and asserts the SQL shape or the named
error. The live counterpart, which reads back the rows and the stored data, is tests/e2e/test_480_scope_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def tr(query, params=None):
    return translate_to_sql(parse_query(query), dict(params or {}))


def sql_of(query, params=None):
    r = tr(query, params)
    return r.sql if isinstance(r.sql, list) else [r.sql]


def one_sql(query, params=None):
    return "\n".join(s if isinstance(s, str) else str(s) for s in sql_of(query, params))


def placeholders(sql):
    text = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"[^"]*"', '""', text).count("?")


def arity_ok(query, params=None):
    r = tr(query, params)
    if isinstance(r.sql, list):
        pairs = list(zip(r.sql, r.parameters))
    else:
        pairs = [(r.sql, r.parameters[0])]
    for s, p in pairs:
        if s.startswith("__"):
            s = s.split("\n", 1)[-1]
        assert placeholders(s) == len(p), (s, p)


# --- 1. a WITH's WHERE reads the projected name in every operator ----------------------------------------------------


@pytest.mark.parametrize(
    "where",
    [
        "al IN ['x', 'y']",
        "NOT al IN ['x']",
        "al IN ['x'] AND al <> 'z'",
        "al CONTAINS 'x'",
        "al STARTS WITH 'x'",
        "al ENDS WITH 'x'",
        "al =~ 'x.*'",
        "al IN $l",
    ],
)
def test_with_where_reads_the_alias_in_any_operator(where):
    q = f"MATCH (a:V) WITH a.label AS al WHERE {where} RETURN al"
    out = one_sql(q, {"l": ["x"]})
    # the alias is replaced by what it names: the CTE's WHERE reads the stored property, never an unbound name `al`
    where = re.split(r"\sWHERE\s", out, maxsplit=1)[1].split("SELECT Graph_KG.CY_TYPED", 1)[0]
    assert not re.search(r"\bal\b", where), where
    arity_ok(q, {"l": ["x"]})


def test_with_where_in_keeps_a_local_name_of_the_same_spelling():
    # a comprehension variable that is also an alias is its own inside the comprehension
    q = "MATCH (a:V) WITH a.label AS al WHERE al IN [al IN ['x'] | al] RETURN al"
    tr(q)


def test_with_where_in_a_parameter_list_binds_each_element_once():
    # the operands were translated and the SQL dropped, which left the list's JSON text in the first slot of
    # `IN (?, ?, ?)` and lost the last element
    r = tr("MATCH (a:V) WITH a.label AS al WHERE al IN $l RETURN al", {"l": ["x", "y", "z"]})
    assert r.parameters[0][-3:] == ["x", "y", "z"]
    assert not any(isinstance(p, str) and p.startswith("[") for p in r.parameters[0])
