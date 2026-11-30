"""Helpers of the 4.8.0 cm tests (tests/unit/test_480_cm_*.py): a query's statements, and the MATCH aliases a statement
reads and no part of it defines (SQLCODE -23 / -29 in IRIS), the shape the three defects share."""

from __future__ import annotations

import re

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def statements(query, params=None):
    r = translate_to_sql(parse_query(query), dict(params or {}))
    if isinstance(r.sql, list):
        return list(r.sql)
    return [r.sql]


_STRING = re.compile(r"'(?:[^']|'')*'")
# aliases the translator numbers: n0, p2, l1, e3, u6 ...; and a WITH stage's name
_NUMBERED = re.compile(r"\b((?:[A-Za-z]{1,3}\d+)|(?:Stage\d+))\.[A-Za-z_]")
_DEFINED = re.compile(r"(?:\bnodes|\brdf_\w+|\bJSON_TABLE\([^)]*\)[^)]*\)|\))\s+(?:AS\s+)?((?:[A-Za-z]{1,3}\d+)|(?:Stage\d+))\b")
_CTE = re.compile(r"\b(Stage\d+)\s+AS\s*\(")


def dangling_aliases(sql):
    """MATCH aliases (n0, u6, Stage1) a statement reads and no part of it defines: SQLCODE -23 / -29 in IRIS."""
    text = _STRING.sub("''", sql)
    used = set(_NUMBERED.findall(text))
    defined = set(_DEFINED.findall(text)) | set(_CTE.findall(text))
    defined |= set(re.findall(r"\bFROM\s+(Stage\d+)\b", text))
    return used - defined
