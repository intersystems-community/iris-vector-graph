"""4.9.0 plan item 9 (PR #14 claim 7): reading IRIS JSON leaves node ids as they are stored.

ObjectScript writes 0.5 as ``.5`` and -0.5 as ``-.5``, which is not JSON, so the BM25 and neighbourhood-betweenness
readers put a 0 before a bare decimal. The rewrite ran over the whole text, strings included, so a stored id
``part:.5`` came back as ``part:0.5``. The repair now changes numbers only: every id below must come back exactly as it
went in, while a bare ``.5`` or ``-.5`` score still reads as 0.5 or -0.5.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph._iris_json import loads_iris_json
from tests.unit.test_bm25_index import _make_engine

#: ids a bare-decimal rewrite would touch: after ":", "[" or ","; with a minus; and a trailing dot
IDS = ["part:.5", "delta:-.5", "v1.", "range:[.5,-.5]", "a,.5", '{"k":.5}', "esc\\\"q:.5", "1.", ".5", "-.5"]


def _obj(id_, score_text):
    return '{"id":' + json.dumps(id_) + ',"score":' + score_text + "}"


@pytest.mark.parametrize("id_", IDS)
def test_an_id_with_a_bare_decimal_is_left_alone(id_):
    assert loads_iris_json("[" + _obj(id_, "1.5") + "]") == [{"id": id_, "score": 1.5}]


@pytest.mark.parametrize(
    "text, expected",
    [
        ('[{"id":"a","score":.5}]', [{"id": "a", "score": 0.5}]),
        ('[{"id":"a","score":-.5}]', [{"id": "a", "score": -0.5}]),
        ("[.25,-.75, .5]", [0.25, -0.75, 0.5]),
        ('{"results":[{"id":"A","score":.5}],"skipped":["common"],"fallback":0}',
         {"results": [{"id": "A", "score": 0.5}], "skipped": ["common"], "fallback": 0}),
        ('[{"id":"part:.5","score":.5}]', [{"id": "part:.5", "score": 0.5}]),
        ("[]", []),
    ],
)
def test_a_bare_decimal_number_is_still_repaired(text, expected):
    assert loads_iris_json(text) == expected


def test_valid_json_passes_through():
    text = '[{"id":"x","score":0.5},{"id":"y","score":12},{"id":"z","score":-3.25e-2}]'
    assert loads_iris_json(text) == json.loads(text)


def _bm25_engine(answer):
    engine = _make_engine()
    native = MagicMock()
    native.classMethodValue.return_value = answer
    engine._iris_obj = lambda: native
    return engine


def test_bm25_search_returns_the_stored_ids():
    answer = "[" + ",".join(_obj(i, ".5") for i in IDS) + "]"
    assert _bm25_engine(answer).bm25_search("ix", "q", len(IDS)) == [(i, 0.5) for i in IDS]


def test_bm25_search_report_returns_the_stored_ids():
    answer = '{"results":[' + ",".join(_obj(i, "-.5") for i in IDS) + '],"skipped":[],"fallback":0}'
    out = _bm25_engine(answer).bm25_search("ix", "q", len(IDS), report=True)
    assert out["results"] == [(i, -0.5) for i in IDS]


def _graph_engine():
    from iris_vector_graph.engine import IRISGraphEngine

    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = (0,)
    return IRISGraphEngine(conn, embedding_dimension=4)


def test_neighbourhood_betweenness_returns_the_stored_ids():
    eng = _graph_engine()
    # distinct scores so the ranking is fixed: highest first
    scores = [round(0.05 * (len(IDS) - n), 2) for n in range(len(IDS))]
    answer = "OK:[" + ",".join(_obj(i, (f"{s:.2f}").lstrip("0")) for i, s in zip(IDS, scores)) + "]"
    assert ".5" in answer and '"score":.' in answer  # the bare-decimal form ObjectScript writes

    native = MagicMock()

    def class_method_value(cls, method, *args):
        if (cls, method) == ("Graph.KG.NKGAccel", "IsLoaded"):
            return 1
        assert (cls, method) == ("Graph.KG.NKGAccel", "BetweennessNeighborhood"), (cls, method)
        return answer

    native.classMethodValue.side_effect = class_method_value
    with patch.object(eng._store, "_named_graph_with_edges", return_value=None), \
            patch.object(eng._store, "_iris_obj", return_value=native):
        got = eng.betweenness_centrality_neighborhood(IDS[0], top_k=0)
    assert got == [{"id": i, "score": pytest.approx(s)} for i, s in zip(IDS, scores)]
