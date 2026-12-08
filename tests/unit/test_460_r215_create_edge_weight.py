"""R215 and spec 266: ``create_edge(weight=...)`` stores the weight as the JSON number a Cypher ``CREATE`` of
``{weight: w}`` stores (4.9.0; 4.6.0 to 4.8.0 stored the number's text, which the readers typed by guessing).

Walkthrough 2 (W2): ``create_edge(weight=1.0)`` read back ``r.weight = None`` because a weight equal to the default
was not stored, and ``weight=2.0`` read back as the integer 2. Spec 266: the leaf is a JSON number with its point
(``2.0``), which every reader reads as the float, and a NaN or an infinity is the string ``"NAN"``/``"INF"`` with the
row's type marker F. An omitted weight stores nothing, as before, and the temporal writer's marked row keeps its 4.5.x
form.
"""

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine


def _engine(indexed=True):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchone.return_value = None
    cur.fetchall.return_value = []
    cur.rowcount = 1
    eng = IRISGraphEngine(conn, store=MagicMock())
    eng._adjacency_indexed_cached = indexed
    native = MagicMock()
    eng._iris_obj = lambda: native
    return eng, cur, native


def _stored_qualifiers(cur):
    for c in cur.execute.call_args_list:
        sql = str(c.args[0])
        if "INSERT INTO" in sql and "rdf_edges" in sql:
            q = c.args[1][3]
            return None if q is None else json.loads(q)
    raise AssertionError("no rdf_edges INSERT was executed")


def _token(text, key="weight"):
    """The leaf's JSON number token, its spelling kept (1.0 is not 1)."""
    return json.loads(text, parse_int=lambda s: ("int", s), parse_float=lambda s: ("float", s))[key]


def _stored_text(cur):
    for c in cur.execute.call_args_list:
        sql = str(c.args[0])
        if "INSERT INTO" in sql and "rdf_edges" in sql:
            return c.args[1][3]
    raise AssertionError("no rdf_edges INSERT was executed")


def _marker_calls(cur):
    return [c.args[1] for c in cur.execute.call_args_list if "CY_SET_QUAL_T" in str(c.args[0])]


@pytest.mark.parametrize("weight, token", [(1.0, ("float", "1.0")), (2.0, ("float", "2.0")), (2.5, ("float", "2.5")),
                                           (1, ("int", "1")), (7, ("int", "7")), (0.0, ("float", "0.0")),
                                           (1e20, ("float", "1e+20"))])
def test_weight_is_stored_as_a_json_number_with_its_kind(weight, token):
    eng, cur, _ = _engine()
    eng.create_edge("a", "R", "b", weight=weight)
    assert _token(_stored_text(cur)) == token
    assert _marker_calls(cur) == []  # a JSON number says its kind: no marker


def test_one_point_zero_is_stored():
    eng, cur, _ = _engine()
    eng.create_edge("a", "R", "b", weight=1.0)
    assert _stored_qualifiers(cur) == {"weight": 1.0}


def test_an_omitted_weight_stores_nothing():
    eng, cur, _ = _engine()
    eng.create_edge("a", "R", "b")
    assert _stored_qualifiers(cur) is None


def test_weight_joins_the_other_qualifiers():
    eng, cur, _ = _engine()
    eng.create_edge("a", "R", "b", weight=2.0, qualifiers={"since": 2020})
    text = _stored_text(cur)
    assert (_token(text, "since"), _token(text)) == (("int", "2020"), ("float", "2.0"))


@pytest.mark.parametrize("weight, word", [(float("nan"), "NAN"), (float("inf"), "INF"), (float("-inf"), "-INF")])
def test_a_non_finite_weight_is_its_word_marked_as_a_float(weight, word):
    eng, cur, _ = _engine()
    eng.create_edge("a", "R", "b", weight=weight)
    assert _stored_qualifiers(cur) == {"weight": word}
    calls = _marker_calls(cur)
    assert len(calls) == 1 and calls[0][:4] == ["", "a", "R", "b"] and json.loads(calls[0][5]) == {"weight": "F"}


def test_a_weight_that_is_no_number_is_refused():
    eng, cur, _ = _engine()
    with pytest.raises(ValueError, match="not a number"):
        eng.create_edge("a", "R", "b", weight="heavy")


@pytest.mark.parametrize("weight, expected", [(None, "1.0"), (1.0, "1.0"), (2.0, "2.0"), (3, "3.0")])
def test_the_hand_written_adjacency_entry_gets_the_weight(weight, expected):
    eng, cur, native = _engine(indexed=False)
    eng.create_edge("a", "R", "b", weight=weight)
    calls = [c for c in native.classMethodVoid.call_args_list if c.args[1] == "WriteAdjacency"]
    assert calls and calls[0].args[5] == expected


@pytest.mark.parametrize("weight, quals", [(1.0, {"temporal": True}), (0.9, {"temporal": True, "weight": 0.9})])
def test_the_temporal_marked_row_keeps_its_form(weight, quals):
    from iris_vector_graph._engine.temporal import _own_structural_row

    eng = MagicMock()
    eng.conn.cursor.return_value.fetchone.return_value = (0,)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("iris_vector_graph._engine.temporal._select_structural_row", lambda *a, **k: (0,))
        _own_structural_row(eng, "a", "R", "b", weight, None)
    kwargs = eng.create_edge.call_args.kwargs
    assert kwargs["qualifiers"] == quals
    assert kwargs.get("weight") is None
