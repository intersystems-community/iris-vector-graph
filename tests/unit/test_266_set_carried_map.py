"""R7: `UNWIND $rows AS row MATCH (m {id: row.id}) WITH m, row SET m.q = row.t` stored null on a typed namespace, where
4.8.0 stored 'T' (test_480_scope_e2e). The typed SET (spec 266, 1c377d18) works the value out per row and read `row.t`
as the stored property `t` of a node `row` (`_node_typed_prop_sql`), which `row` is not: it is a map a WITH carried.
The untyped translation reads it from the stage column (`JSON_VALUE(row, '$.t')`), as 4.8.0 does.

These pin it: on a typed translation, a key of a carried map is read from its stage column, never from rdf_props.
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


ROWS = {"rows": [{"id": "m1", "t": "T", "n": 4}]}
LEAD = "UNWIND $rows AS row MATCH (m:SC {id: row.id}) WITH m, row "
SHAPES = {
    "key": (LEAD + "SET m.q = row.t", ["t"]),
    "key_plus_one": (LEAD + "SET m.n = row.n + 1", ["n"]),
    "two_items": (LEAD + "SET m.q = row.t, m.n = row.n + 1", ["t", "n"]),
    "plus_map": (LEAD + "SET m += {a: row.t, b: [row.n, 1]}", ["t", "n"]),
    "map_literal": ("MATCH (m:SC) WITH m, {a: 1, b: 2} AS mp SET m.v6 = mp.a + mp.b", ["a", "b"]),
    "rel_key": pytest.param(
        ("UNWIND $rows AS row MATCH (a:SC {id: row.id})-[r:R]->(b) WITH r, row SET r.q = row.t", ["t"]),
        marks=pytest.mark.xfail(strict=True, reason="next release: a relationship SET reads a carried map's key as a "
                                "stored property, as 4.8.0 does (KNOWN_ISSUES)"),
    ),
}


def _sql(cypher, typed) -> str:
    r = translator.translate_to_sql(parse_query(cypher), ROWS, engine=_Engine(typed))
    return "\n;\n".join(r.sql) if isinstance(r.sql, list) else r.sql


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("shape", [SHAPES[k] for k in sorted(SHAPES)], ids=sorted(SHAPES))
def test_a_key_of_a_carried_map_is_read_from_its_stage_column_not_a_stored_property(shape, typed):
    cypher, keys = shape
    sql = _sql(cypher, typed)
    for key in keys:
        assert not re.search(rf"\"key\" = '{key}'", sql), f"{key} read as a stored property of the map's variable"
        assert f"'$.{key}'" in sql, f"{key} not read from the stage column"
