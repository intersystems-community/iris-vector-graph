"""`MERGE (n:T {id: $id}) ON CREATE SET n.p = $v` (and ON MATCH, and `+= {p: $v}`) with `$v` a list or a map raised
<ARGUMENT ERROR>: the keyed-node branch of `translate_merge_clause` bound the parameter's Python list or dict itself
(the driver cannot bind one), where `MATCH ... SET n.p = $v` binds its JSON text (`_translate_set_value`). 4.8.0 does
the same. The matrix writers N18a and N18b are the live answer (372 cells).

These pin the binding: no statement binds a list or a dict, and the value bound is the text plain SET binds.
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


VALUES = {"list": [1, 2], "map": {"a": 1}, "nested": [{"a": [1, "x"]}, None]}


def _statements(cypher, v, typed):
    r = translator.translate_to_sql(parse_query(cypher), {"id": "x", "v": v}, engine=_Engine(typed))
    sqls = r.sql if isinstance(r.sql, list) else [r.sql]
    params = r.parameters or []
    if params and not isinstance(params[0], list):
        params = [params]
    return list(zip(sqls, params + [[]] * (len(sqls) - len(params))))


def _value_binds(cypher, v, typed):
    """The parameters bound to the rows of property p: the value of each UPDATE / INSERT of rdf_props keyed 'p'."""
    out = []
    for sql, params in _statements(cypher, v, typed):
        if "rdf_props" in sql and ("UPDATE" in sql or "INSERT" in sql) and "p" in params:
            out.extend(x for x in params if x not in ("p", "x"))
    return out


SET = "MATCH (n:T {id: $id}) SET n.p = $v"
ACTIONS = [
    "MERGE (n:T {id: $id}) ON CREATE SET n.p = $v",
    "MERGE (n:T {id: $id}) ON MATCH SET n.p = $v",
    "MERGE (n:T {id: $id}) ON CREATE SET n += {p: $v}",
    "MERGE (n:T {id: $id}) ON CREATE SET n.p = $v, n.q = 1",
]


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("kind", sorted(VALUES))
@pytest.mark.parametrize("cypher", ACTIONS, ids=["on_create", "on_match", "on_create_plus_map", "on_create_two"])
def test_a_merge_actions_list_or_map_parameter_is_bound_as_plain_sets_text(cypher, kind, typed):
    v = VALUES[kind]
    for sql, params in _statements(cypher, v, typed):
        assert not any(isinstance(x, (list, dict)) for x in params), (sql, params)
    want = set(map(repr, _value_binds(SET, v, typed)))
    assert want, "plain SET binds the value"
    assert set(map(repr, _value_binds(cypher, v, typed))) == want


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("v", [[1.0, float("nan")], {"a": float("inf")}, [[float("-inf")]]], ids=["nan", "inf", "ninf"])
@pytest.mark.parametrize("cypher", ACTIONS[:2], ids=["on_create", "on_match"])
def test_a_merge_actions_list_or_map_holding_nan_is_refused_before_anything_is_written(cypher, v, typed):
    """JSON cannot spell a NaN or an infinity inside a list or map: refused as a relationship write refuses it
    (`_typed_qualifiers`), where `json.dumps` wrote the invalid text '[1.0, NaN]', which read back as a string."""
    from iris_vector_graph.errors import GraphWriteError

    with pytest.raises(GraphWriteError, match="NaN or an infinity inside a list or map, which JSON cannot store"):
        _statements(cypher, v, typed)
