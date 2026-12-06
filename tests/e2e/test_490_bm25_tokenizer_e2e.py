"""4.9.0 item 6: `Graph.KG.BM25Index.Tokenize` makes no call that fails, and its tokens and answers are the ones it had.

`Tokenize` called `##class(%iFind.Utils).Analyze(...)`, which exists on neither IRIS 2026.1 (build 627) nor 2026.3
(build 200), inside a Try/Catch: every `Build`, `Search`, `Insert` and `Delete` threw `<METHOD DOES NOT EXIST>`, about
8 us a call, and fell back to the character loop, which is the tokenizer that has always run. A trapped error still
sets `$ZERROR`, so a run of 10,000 searches and a build that leave `$ZERROR` empty made no failing call.

The answers are worked out by hand from that loop (an alphanumeric run, `?1AN`, is a term; everything else splits;
lower case; the 77 stopwords of `InitStopwords` left out), never read off IVG:

- "Ankylosing spondylitis is an inflammatory arthritis of the spine." is `ankylosing spondylitis inflammatory
  arthritis spine` ("is", "an", "of", "the" are stopwords);
- "HLA-B27, state-of-the-art; don't 3.14" is `hla b27 state art don t 3 14`;
- of three documents, only `bm490:spine` holds "spondylitis" and "spine", so it is the top answer to `spondylitis
  spine`; both arthritis documents hold "arthritis" and only `bm490:hands` holds "hands", so it is the top answer to
  `arthritis hands`.

The same file passes before the fix and after it, but for the `$ZERROR` cases, which fail before it.

    IVG_NAMESPACE=IVG470I4 IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \\
        .venv/bin/pytest tests/e2e/test_490_bm25_tokenizer_e2e.py -p no:cacheprovider
"""

from __future__ import annotations

import uuid

import pytest

from tests.e2e import ns463

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

DOCS = {
    "bm490:spine": "Ankylosing spondylitis is an inflammatory arthritis of the spine.",
    "bm490:hands": "Rheumatoid arthritis affects the small joints of the hands.",
    "bm490:skin": "Psoriasis is a disease of the skin.",
    "bm490:punct": "HLA-B27, state-of-the-art; don't 3.14",
}
TOKENS = {
    "bm490:spine": ["ankylosing", "spondylitis", "inflammatory", "arthritis", "spine"],
    "bm490:punct": ["hla", "b27", "state", "art", "don", "t", "3", "14"],
}
CALLS = 10_000
#: A property only these documents hold, so the index holds them and no other node of the namespace
PROP = "bm490_text"


@pytest.fixture(scope="module")
def built():
    from iris_vector_graph import IRISGraphEngine

    conn = ns463.connect()
    engine = IRISGraphEngine(conn, namespace=ns463.NS)
    name = f"b490_{uuid.uuid4().hex[:8]}"
    for nid in DOCS:
        engine.delete_node(nid)
    for nid, text in DOCS.items():
        assert engine.create_node(nid, labels=["Bm490"], properties={PROP: text})
    engine.bm25_build(name, [PROP])
    yield engine, name
    engine.bm25_drop(name)
    for nid in DOCS:
        engine.delete_node(nid)
    conn.close()


def _marked(lines: list, tag: str) -> str:
    """What ObjectScript `lines` printed between `<<TAG:` and `:TAG>>`, run in the namespace over TCP."""
    from tests.helpers.iris_lines import session

    out = session(lines, ns463.NS, timeout=300)
    start = f"<<{tag}:"
    assert start in out, f"no {tag} marker in the output:\n{out[-3000:]}"
    return out.split(start, 1)[1].split(f":{tag}>>", 1)[0]


def test_the_stored_tokens_are_the_loops(built):
    _, name = built
    for nid, expected in TOKENS.items():
        got = _marked([f'Write "<<T:",$ListToString(^BM25Idx("{name}","doc","{nid}"),","),":T>>"'], "T")
        assert sorted(got.split(",")) == sorted(expected), (nid, got)
    lengths = {nid: int(_marked([f'Write "<<L:",^BM25Idx("{name}","len","{nid}"),":L>>"'], "L")) for nid in TOKENS}
    assert lengths == {nid: len(t) for nid, t in TOKENS.items()}


@pytest.mark.parametrize("query, top", [("spondylitis spine", "bm490:spine"), ("arthritis hands", "bm490:hands")])
def test_a_known_query_gets_its_known_top_document(built, query, top):
    engine, name = built
    hits = engine.bm25_search(name, query, k=3)
    assert hits, f"no answer to {query!r}"
    assert hits[0][0] == top, hits


def test_ten_thousand_searches_make_no_failing_call(built):
    _, name = built
    out = _marked([
        f'Set $ZERROR="" For i=1:1:{CALLS} {{ Set r=##class(Graph.KG.BM25Index).Search("{name}","Spondylitis, spine!",1) }}'
        ' Write "<<ZE:",$ZERROR,":ZE>>"'
    ], "ZE")
    assert out == "", f"a call inside Search failed (trapped, $ZERROR set): {out}"


def test_a_build_makes_no_failing_call(built):
    _, name = built
    out = _marked([
        f'Set $ZERROR="" Set r=##class(Graph.KG.BM25Index).Build("{name}","{PROP}") Write "<<ZE:",$ZERROR,":ZE>>"'
    ], "ZE")
    assert out == "", f"a call inside Build failed (trapped, $ZERROR set): {out}"
