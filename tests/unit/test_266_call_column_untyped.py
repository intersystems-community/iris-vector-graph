"""R8: `CALL () { MATCH (m) RETURN m.a AS a, m.b AS b } RETURN a + b AS r` answered '\\x01N2\\x01N3' on a typed
namespace, where 4.8.0 answered 5 (test_480_plus_untyped_e2e, call_column).

A subquery's RETURN column of a stored value must hold the value as the row has it: the outer query reads it as it
reads a WITH column, so a type mark in the column itself is concatenated by `+` (4.8.0 fixed this for CY_TYPED,
`_subquery_untyped_columns`). A typed translation reads the column through CY_TYPED_ID (spec 266), which that unwrap
does not take off. These pin it: no CALL subquery column of a stored value carries a typed reader.
"""

from __future__ import annotations

import re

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


SHAPES = {
    "uncorrelated_plus": "CALL () { MATCH (m:PUA {id: 'n'}) RETURN m.a AS a, m.b AS b } RETURN a + b AS r",
    "uncorrelated_return": "CALL () { MATCH (m:PUA {id: 'n'}) RETURN m.a AS a } RETURN a AS r",
    "correlated_plus": "MATCH (s:PUA {id: 's'}) CALL (s) { MATCH (s)-[:PUR]->(m) RETURN m.a AS a, m.b AS b } "
                       "RETURN a + b AS r",
}


def _sql(cypher, typed) -> str:
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    return "\n;\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def _subquery_select(sql) -> str:
    """The SELECT list of the subquery (the CTE SubQueryN, or the LATERAL's), up to its FROM."""
    m = re.search(r"(?:SubQuery\d+ AS \(|LATERAL \()\s*SELECT (.*?)\nFROM", sql, re.S)
    assert m, sql
    return m.group(1)


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_subquery_column_of_a_stored_value_holds_it_unmarked(shape, typed):
    cols = _subquery_select(_sql(SHAPES[shape], typed))
    assert "CY_TYPED" not in cols, cols
