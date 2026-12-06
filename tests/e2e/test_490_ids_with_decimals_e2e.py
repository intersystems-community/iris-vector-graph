"""4.9.0 plan item 9 (PR #14 claim 7), live: BM25 search and neighbourhood betweenness answer the ids as stored.

The readers' JSON repair put a 0 before every bare decimal in the server's text, strings included, so a node stored
as ``part:.5`` was answered as ``part:0.5``. Worked by hand:

- five nodes whose ids hold ``:.5``, ``:-.5``, a trailing ``1.``, ``[.5,-.5]`` and ``,.5``, each with ``text`` holding
  "zebra": a BM25 index over ``text`` answers "zebra" with exactly those five ids;
- the same five as a directed path ``n0 -> n1 -> n2 -> n3 -> n4``: from ``n0`` with 4 hops, every node is in the
  neighbourhood; directed Brandes gives n1 3 (n0-n2, n0-n3, n0-n4), n2 4 (n0-n3, n0-n4, n1-n3, n1-n4), n3 3 (n0-n4,
  n1-n4, n2-n4), and n0 and n4 0, which the answer leaves out.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope="module")
def stored(iris_connection):
    from iris_vector_graph import IRISGraphEngine

    e = IRISGraphEngine(iris_connection)
    p = f"r490{uuid.uuid4().hex[:8]}_"
    ids = [f"{p}part:.5", f"{p}delta:-.5", f"{p}v1.", f"{p}range:[.5,-.5]", f"{p}a,.5"]
    for i, nid in enumerate(ids):
        assert e.create_node(nid, labels=["R490Dec"], properties={"text": f"zebra stripe {i}"})
    for s, o in zip(ids, ids[1:]):
        assert e.create_edge(s, "NEXT", o)
    assert e.sync()  # the neighbourhood is read from ^NKG
    name = f"b490{p[4:12]}"
    e.bm25_build(name, ["text"])
    yield e, ids, name
    e.bm25_drop(name)
    for nid in ids:
        e.delete_node(nid)


def test_bm25_search_answers_the_stored_ids(stored):
    e, ids, name = stored
    hits = e.bm25_search(name, "zebra", 10)
    assert sorted(i for i, _ in hits) == sorted(ids), hits
    assert all(score > 0 for _, score in hits)


def test_bm25_search_report_answers_the_stored_ids(stored):
    e, ids, name = stored
    out = e.bm25_search(name, "zebra", 10, max_df_fraction=1.0, report=True)
    assert sorted(i for i, _ in out["results"]) == sorted(ids), out


def test_neighbourhood_betweenness_answers_the_stored_ids(stored):
    e, ids, _ = stored
    got = e.betweenness_centrality_neighborhood(seed=ids[0], hops=4, sample_size=len(ids), top_k=10)
    assert {r["id"]: r["score"] for r in got} == {ids[1]: 3.0, ids[2]: 4.0, ids[3]: 3.0}, got
