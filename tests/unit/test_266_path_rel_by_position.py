"""KNOWN_ISSUES "A relationship property read from a path by position answers null": `relationships(p)[i].w`.

On a fixed-length path `relationships(p)` translates to its types (`JSON_ARRAY(e2.p, ...)`), so element i is the type
name "R" and `.w` reads the rdf_props row of a node named "R": null, whatever the relationship holds. A comprehension
over the same list reads the relationships as `{"type", "props"}` objects (4.6.0 R228, `_fixed_path_relationships`);
an element read by position must read the same object's props. A variable-length path's elements are those objects
already, and `.w` reads `$.w` of the object, where the value is `$.props.w`.

The matrix's path_element reader (tests/e2e/typed266_matrix.py `_PATH_REL`) is the live answer: 1446 cells null.
These pin the SQL each shape needs: the property comes from the relationship's qualifiers (its props), never from a
node property row keyed by the element.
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


def _select(cypher, typed):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    return sql.split("\nFROM ", 1)[0]


ONE = "MATCH p = (a)-[:R]->(b) "
TWO = "MATCH p = (a)-[:R]->(b)-[:S]->(c) "
VAR = "MATCH p = (a)-[:R*1..2]->(b) "
#: (shape, the edge alias whose qualifiers hold the answer, or None for a variable-length path's relationship list)
SHAPES = [
    (ONE + "RETURN relationships(p)[0].w AS w", "e2"),
    (TWO + "RETURN relationships(p)[1].w AS w", "e4"),
    (TWO + "RETURN relationships(p)[-1].w AS w", "e4"),
    (ONE + "RETURN relationships(p)[0].w + 1 AS w", "e2"),
    (VAR + "RETURN relationships(p)[0].w AS w", None),
]


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("cypher, edge", SHAPES, ids=["one_hop", "two_hop_second", "two_hop_last", "one_hop_arith", "var_length"])
def test_a_relationship_property_read_by_position_reads_the_relationships_props(cypher, edge, typed):
    sql = _select(cypher, typed)
    # the element is never looked up as a node: no property row is keyed by the element's text
    assert "rdf_props WHERE s = (SELECT elem" not in sql, sql
    if edge is None:
        # a variable-length path's element is a {"type", "props"} object: the key is under $.props
        assert "'$.props'" in sql, sql
    else:
        # the element is the relationship, not its type name: its props are that edge's qualifiers
        assert f"{edge}.qualifiers" in sql, sql
        assert f"JSON_ARRAY({edge}.p" not in sql and f", {edge}.p)" not in sql, sql


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
def test_the_type_of_a_relationship_read_by_position_is_unchanged(typed):
    """`type(relationships(p)[0])` reads the type list today and must keep answering the type."""
    sql = _select(ONE + "RETURN type(relationships(p)[0]) AS t", typed)
    assert "e2.p" in sql, sql
