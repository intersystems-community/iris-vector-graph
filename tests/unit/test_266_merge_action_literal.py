"""`MERGE (n {id: 'm2'}) ON CREATE SET n.l = [1, 2]` (and ON MATCH, and `[1, $b]`, `[1, 1 + 1]`) read back as the
string '[1, 2]' in 4.9.0, where 4.6.4 through 4.8.0 answered the list (test_465 merge_action_set_stores_a_list).

`_merge_action_list_value` (4.6.5) rewrites the list literal into a Literal of its JSON text, so the driver gets text
to bind. Spec 266 T027 (16062d4f) then marks the value the action writes: it saw a string whose bytes 4.8.0 reads as a
list, and staged the string marker 'S'. A string literal that spells a list still gets it (the control).

These pin the statements: a MERGE action's list literal binds the text and stages the markers plain `SET` does.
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


def _statements(cypher, typed):
    r = translator.translate_to_sql(parse_query(cypher), {"id": "nid", "b": 2}, engine=_Engine(typed))
    sqls = r.sql if isinstance(r.sql, list) else [r.sql]
    params = r.parameters or []
    if params and not isinstance(params[0], list):
        params = [params]
    return list(zip(sqls, params + [[]] * (len(sqls) - len(params))))


def _writes_of_p(cypher, typed):
    """(value binds, marker letters) of the statements that write property p."""
    binds, markers = [], []
    for sql, params in _statements(cypher, typed):
        if "rdf_props" not in sql or "p" not in params:
            continue
        m = re.search(r"CY_STAGE_PROP_T\(graph_id, s, \"key\", '(\w+)'", sql)
        if m:
            markers.append(m.group(1))
        elif "UPDATE" in sql or "INSERT" in sql:
            binds.extend(x for x in params if x not in ("p", "nid"))
    return sorted(map(repr, binds)), markers


VALUES = ["[1, 2]", "[1, $b]", "[1, 1 + 1]", "['a', 'b']", "[1.5, 'a', true]", "[]", "'[1, 2]'", "'x'"]
ACTIONS = [
    "MERGE (n:T {id: $id}) ON CREATE SET n.p = {v}",
    "MERGE (n:T {id: $id}) ON MATCH SET n.p = {v}",
    "MERGE (n:T {id: $id}) ON CREATE SET n.p = {v}, n.q = 1",
    "MERGE (n:T {id: $id}) ON CREATE SET n.q = 1 ON MATCH SET n.p = {v}",
]


@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("value", VALUES)
@pytest.mark.parametrize("action", ACTIONS, ids=["on_create", "on_match", "on_create_two", "on_match_after_create"])
def test_a_merge_actions_list_literal_is_written_as_plain_set_writes_it(action, value, typed):
    want = _writes_of_p(f"MATCH (n:T {{id: $id}}) SET n.p = {value}", typed)
    assert want[0], "plain SET binds the value"
    assert _writes_of_p(action.replace("{v}", value), typed) == want


@pytest.mark.parametrize("value", ["[1, 2]", "[1, $b]", "[1, 1 + 1]"])
def test_a_merge_actions_list_literal_stages_no_string_marker(value):
    _binds, markers = _writes_of_p(f"MERGE (n:T {{id: $id}}) ON CREATE SET n.p = {value}", True)
    assert "S" not in markers


def test_a_merge_actions_string_spelling_a_list_keeps_its_string_marker():
    _binds, markers = _writes_of_p("MERGE (n:T {id: $id}) ON CREATE SET n.p = '[1, 2]'", True)
    assert markers == ["S"]



@pytest.mark.xfail(strict=True, reason="next release: `SET n += {p: [1, 2]}` in a MERGE action binds the list's parse "
                   "tree, as 4.8.0 does (<ARGUMENT ERROR> there, a TypeError here; KNOWN_ISSUES)")
@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
def test_a_merge_actions_plus_map_holding_a_list_literal_is_written_as_plain_set_writes_it(typed):
    want = _writes_of_p("MATCH (n:T {id: $id}) SET n.p = [1, 2]", typed)
    assert _writes_of_p("MERGE (n:T {id: $id}) ON CREATE SET n += {p: [1, 2]}", typed) == want


@pytest.mark.xfail(strict=True, reason="next release: as the keyed form above, the list's parse tree is bound")
@pytest.mark.parametrize("typed", [False, True], ids=["plain", "typed"])
@pytest.mark.parametrize("value, text", [("[1, 2]", "[1, 2]"), ("['a', 1, null]", '["a", 1, null]')])
def test_an_unkeyed_merges_plus_map_list_literal_binds_its_text_and_no_string_marker(value, text, typed):
    """`MERGE (n:T {k: 1}) ON CREATE SET n += {p: [...]}` writes the node it creates; its list is the JSON text."""
    binds, markers = _writes_of_p(f"MERGE (n:T {{k: 1}}) ON CREATE SET n += {{p: {value}}}", typed)
    assert repr(text) in binds and "S" not in markers
