"""KNOWN_ISSUES "A relationship property read from a path by position answers null": `relationships(p)[i].w`.

On a fixed-length path `relationships(p)` translates to its types (`JSON_ARRAY(e2.p, ...)`), so element i was the type
name "R" and `.w` read the rdf_props row of a node named "R": null, whatever the relationship holds. The translator
reads `relationships(p)[i].k` of a fixed-length path its own query part binds, `i` an integer literal, as the hop's
`r.k` (`_path_hops_as_relationships`): each shape here translates to the very SQL and parameters of the same query
written with the hop's variable, typed and untyped, so every reader `r.k` takes (CY_RPROP_T for a typed RETURN,
CY_REL_PROP, the filters' casts, CY_ARITH) reads it.

Left for the next release (xfail, strict): a variable-length path, a non-literal index, a path carried through WITH,
and `last(relationships(p)).w` (invalid SQL). The matrix's path_element reader (tests/e2e/typed266_matrix.py
`_PATH_REL`) is the live answer.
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


def _translated(cypher, typed, params=None):
    r = translator.translate_to_sql(parse_query(cypher), params or {}, engine=_Engine(typed))
    return (r.sql if isinstance(r.sql, str) else "\n;\n".join(r.sql)), r.parameters


ONE = "MATCH p = (a)-[r:R]->(b) "
TWO = "MATCH p = (a)-[r:R]->(b)-[s:S]->(c) "
#: (the read by position, the same query read through the hop's variable)
SAME_AS_HOP = {
    "return": (ONE + "RETURN relationships(p)[0].w AS w", ONE + "RETURN r.w AS w"),
    "anonymous_hop": ("MATCH p = (a)-[:R]->(b) RETURN relationships(p)[0].w AS w", ONE + "RETURN r.w AS w"),
    "second_hop": (TWO + "RETURN relationships(p)[1].w AS w", TWO + "RETURN s.w AS w"),
    "negative_index": (TWO + "RETURN relationships(p)[-1].w AS w, relationships(p)[0].w AS v",
                       TWO + "RETURN s.w AS w, r.w AS v"),
    "where_number": (ONE + "WHERE relationships(p)[0].w > 1 RETURN a.node_id", ONE + "WHERE r.w > 1 RETURN a.node_id"),
    "where_string": (ONE + "WHERE relationships(p)[0].w = 'x' RETURN a.node_id",
                     ONE + "WHERE r.w = 'x' RETURN a.node_id"),
    "with": (ONE + "WITH relationships(p)[0].w AS x RETURN x", ONE + "WITH r.w AS x RETURN x"),
    "with_where": (ONE + "WITH a, relationships(p)[0].w AS x WHERE x > 1 RETURN a.node_id, x",
                   ONE + "WITH a, r.w AS x WHERE x > 1 RETURN a.node_id, x"),
    "arithmetic": (ONE + "RETURN relationships(p)[0].w + 1 AS w", ONE + "RETURN r.w + 1 AS w"),
    "function": (ONE + "RETURN toString(relationships(p)[0].w) AS w", ONE + "RETURN toString(r.w) AS w"),
    "aggregate": (ONE + "RETURN count(relationships(p)[0].w) AS c", ONE + "RETURN count(r.w) AS c"),
    "order_by": (ONE + "RETURN a.node_id ORDER BY relationships(p)[0].w", ONE + "RETURN a.node_id ORDER BY r.w"),
    "optional": ("OPTIONAL " + ONE + "RETURN relationships(p)[0].w AS w", "OPTIONAL " + ONE + "RETURN r.w AS w"),
}


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("shape", sorted(SAME_AS_HOP))
def test_a_relationship_property_read_by_position_is_the_hops_property(shape, typed):
    by_position, by_hop = SAME_AS_HOP[shape]
    assert _translated(by_position, typed) == _translated(by_hop, typed)


def _columns(sql):
    """The column names of the statement's outermost SELECT: each top-level `AS name` of its select list (commas inside
    parentheses or a string literal belong to an item)."""
    head = sql[sql.rindex("\nSELECT ") + 1 if "\nSELECT " in sql else 0:]
    depth, quoted, start, cols, i = 0, False, len("SELECT "), [], len("SELECT ")
    while i < len(head):
        ch = head[i]
        quoted ^= ch == "'"
        depth += 0 if quoted else (ch == "(") - (ch == ")")
        if depth == 0 and not quoted and (ch == "," or head.startswith("\nFROM", i)):
            cols.append(head[start:i].rsplit(" AS ", 1)[-1].strip())
            if ch != ",":
                break
            start = i + 1
        i += 1
    return cols


#: (a star query reading a hop's property, the same query with a constant in its place): one column list
STARS = {
    "return_star": ("MATCH p = (a)-[:R]->(b) RETURN *, relationships(p)[0].w AS w",
                    "MATCH p = (a)-[:R]->(b) RETURN *, 1 AS w"),
    "with_star": ("MATCH p = (a)-[:R]->(b) WITH *, relationships(p)[0].w AS w RETURN *",
                  "MATCH p = (a)-[:R]->(b) WITH *, 1 AS w RETURN *"),
    "with_star_then_read": ("MATCH p = (a)-[:R]->(b) WITH * RETURN *, relationships(p)[0].w AS w",
                            "MATCH p = (a)-[:R]->(b) WITH * RETURN *, 1 AS w"),
}


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("shape", sorted(STARS))
def test_an_anonymous_hops_name_is_no_column(shape, typed):
    read, constant = (_translated(q, typed)[0] for q in STARS[shape])
    assert "__hop" not in read, read
    assert _columns(read) == _columns(constant), (_columns(read), _columns(constant))
    assert "w" in _columns(read)


#: path reads the fix leaves as they were: their SQL is the base's (the guard's third check reads it before and after)
UNCHANGED = [
    "MATCH p = (a)-[:R]->(b) RETURN nodes(p) AS n",
    "MATCH p = (a)-[:R]->(b) RETURN relationships(p) AS r",
    "MATCH p = (a)-[:R]->(b) RETURN type(relationships(p)[0]) AS t",
]


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("cypher", UNCHANGED, ids=["nodes", "relationships", "type_of_element"])
def test_a_path_read_with_no_hop_property_names_no_hop(cypher, typed):
    sql, _ = _translated(cypher, typed)
    assert "__hop" not in sql, sql


NEXT_RELEASE = pytest.mark.xfail(strict=True, reason="next release")
#: read by position, the relationship's property is under the element's props (a {"type", "props"} object) or the
#: hop's qualifiers; today these read a node row keyed by the element, or fail
LATER = [
    pytest.param("MATCH p = (a)-[:R*1..2]->(b) RETURN relationships(p)[0].w AS w", {}, id="variable_length",
                 marks=NEXT_RELEASE),
    pytest.param(ONE + "RETURN relationships(p)[$i].w AS w", {"i": 0}, id="parameter_index", marks=NEXT_RELEASE),
    pytest.param(ONE + "WITH p RETURN relationships(p)[0].w AS w", {}, id="carried_through_with", marks=NEXT_RELEASE),
    pytest.param(ONE + "RETURN last(relationships(p)).w AS w", {}, id="last", marks=NEXT_RELEASE),
]


@pytest.mark.parametrize("cypher, params", LATER)
def test_later_shapes_read_the_relationships_props(cypher, params):
    sql, _ = _translated(cypher, False, params)
    assert "rdf_props WHERE s = (SELECT elem" not in sql and ").w" not in sql, sql
    assert "qualifiers" in sql or "'$.props'" in sql, sql
