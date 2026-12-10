"""A comparison held in a map literal is the JSON boolean openCypher answers, not IRIS's 1 / 0.

`RETURN {k: n.p = 1}` answered {k: 1} for a match and {k: 0} for a miss: the map spelled the comparison's SQL value
through the generic scalar path (`_typed_json_value_sql`), which reads 1 / 0 as numbers. SC-002's value_map cells
(node-value_map-=-int_1-default) found it. A list literal (`_list_element_text`) already spells a boolean expression as
true / false / null; a map's entry is spelled the same way.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

_QUOTED = re.compile(r"'(?:[^']|'')*'")
_BOOL_JSON = "WHEN 1 THEN 'true' WHEN 0 THEN 'false' ELSE 'null' END"


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _translate(cypher, params, typed):
    r = translator.translate_to_sql(parse_query(cypher), params, engine=_Engine(typed))
    sqls = [r.sql] if isinstance(r.sql, str) else list(r.sql)
    binds = r.parameters if r.parameters and isinstance(r.parameters[0], list) else [r.parameters or []]
    return sqls, binds


def _markers(sql):
    return _QUOTED.sub("", sql).count("?")


def _map_entry(sql):
    """The SQL of the map literal's single entry `k`."""
    head = sql.split(" AS m", 1)[0]
    return head[head.index("'\"'||'k'||'\":'||"):]


BOOLEAN_ENTRIES = [
    ("n.p = 1", {}),
    ("n.p = 'x'", {}),
    ("n.p <> 'x'", {}),
    ("n.p IN ['x']", {}),
    ("n.p IN $v", {"v": ["x"]}),
    ("n.p = $v", {"v": "x"}),
    ("n.p = $v", {"v": 1}),
    ("n.p = true", {}),
    ("n.p < 3", {}),
    ("NOT (n.p = 'x')", {}),
    ("n.p = 'x' AND n.q = 1", {}),
    ("n.p IS NULL", {}),
    ("n:L", {}),
]


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "untyped"])
@pytest.mark.parametrize("entry,params", BOOLEAN_ENTRIES, ids=[e for e, _ in BOOLEAN_ENTRIES])
def test_a_boolean_map_entry_is_spelled_as_a_json_boolean(entry, params, typed):
    sqls, binds = _translate(f"MATCH (n) RETURN n.node_id AS i, {{k: {entry}}} AS m", params, typed)
    sql = sqls[-1]
    assert _BOOL_JSON in _map_entry(sql), _map_entry(sql)[:400]
    assert "CY_JSON_NUM" not in _map_entry(sql).split("||'}'")[0], _map_entry(sql)[:400]
    assert [_markers(s) for s in sqls] == [len(b) for b in binds]


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "untyped"])
@pytest.mark.parametrize("entry", ["n.p", "n.p + 1", "size(n.p)"])
def test_a_map_entry_that_is_not_boolean_keeps_its_own_spelling(entry, typed):
    sqls, _ = _translate(f"MATCH (n) RETURN n.node_id AS i, {{k: {entry}}} AS m", {}, typed)
    assert _BOOL_JSON not in _map_entry(sqls[-1])


#: shapes an earlier branch of the map spells, or that reach the boolean branch another way: (query, params, whether
#: the boolean spelling is in the map's SQL)
OTHER_SHAPES = [
    ("MATCH (n) WITH n, n.p = 1 AS b RETURN n.node_id AS i, {k: b} AS m", {}, True),
    ("MATCH (n) RETURN n.node_id AS i, {k: CASE WHEN n.p = 1 THEN true ELSE false END} AS m", {}, True),
    ("MATCH (n) RETURN n.node_id AS i, {a: {k: n.p = 1}} AS m", {}, True),
    ("MATCH (n) RETURN n.node_id AS i, n {k: n.p = 1} AS m", {}, True),
    ("MATCH (n) RETURN n.node_id AS i, {k: true, i: n.node_id} AS m", {}, False),
    ("MATCH (n) RETURN n.node_id AS i, {k: $b} AS m", {"b": True}, False),
]


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "untyped"])
@pytest.mark.parametrize("cypher,params,spelled", OTHER_SHAPES, ids=[q for q, _, _ in OTHER_SHAPES])
def test_other_boolean_map_shapes(cypher, params, spelled, typed):
    sqls, binds = _translate(cypher, params, typed)
    assert (_BOOL_JSON in sqls[-1]) is spelled
    assert [_markers(s) for s in sqls] == [len(b) for b in binds]
    if params:
        # a known parameter is bound as its JSON: true, not the 1 IRIS would bind for True
        assert "true" in binds[-1]
    if not spelled and not params:
        assert "\":true'" in sqls[-1]
