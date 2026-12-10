"""Spec 266: the SQL functions of a SET from an expression (Graph.KG.Cypher.TypedSet) answer what their Python twins
(iris_vector_graph.typed_set) answer, called through SQL as the translator calls them.

The twins are held to openCypher and typed_kinds by tests/unit/test_266_typed_set.py; this file holds the server to the
twins, comparing decoded values (kind and value), not text, since a float's text may be spelled two ways that read as
the same double.

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_typed_set_udfs_e2e.py
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph import typed_set as ts
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]

INF, NAN = math.inf, math.nan
T = ts.typed_text

VALUES = [7, -3, 0, 2**40, 1.0, -0.0, 0.95, 1e20, 1e-07, INF, -INF, NAN, True, False, "", "7", "0.95", "true",
          "false", "[1, 2]", '{"a": 1}', "\x00", "\x01x", "NAN", "plain", [1, 2], [], ["a", True, 1.5], {"a": 1}, {}]


@pytest.fixture(scope="module")
def cur():
    conn = u2.connect()
    c = conn.cursor()
    yield c
    conn.close()


def one(cur, sql, *args):
    cur.execute(f"SELECT {sql}", list(args))
    return cur.fetchone()[0]


def same(got, want) -> bool:
    if isinstance(want, float):
        return type(got) is float and (got == want or (math.isnan(got) and math.isnan(want))) and (
            math.copysign(1.0, got) == math.copysign(1.0, want))
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return isinstance(got, dict) and got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    return type(got) is type(want) and got == want


def same_typed(got, want) -> bool:
    if want is None:
        return got in (None, "")
    gk, gv = ts.decode(got)
    wk, wv = ts.decode(want)
    return gk == wk and same(gv, wv)


ARITH = [(7, "+", 1), (7, "+", 1.0), (7, "-", 10), (7, "*", 3), (7, "/", 2), (-7, "/", 2), (7.0, "/", 2),
         (1.0, "/", 0.0), (-1.0, "/", 0), (7, "%", 3), (-7, "%", 3), (7.5, "%", 2), (2, "^", 3), ("7", "+", "x"),
         ("a", "+", 1), (1, "+", "a"), ("a", "+", 1.5), ([1], "+", [2]), ([1], "+", 2), (0, "+", [1]), (None, "+", 1)]


@pytest.mark.parametrize("a, op, b", ARITH, ids=[f"{a!r}{op}{b!r}" for a, op, b in ARITH])
def test_tarith_is_the_twins(cur, a, op, b):
    want = ts.tarith(T(a), op, T(b))
    assert same_typed(one(cur, "Graph_KG.CY_TARITH_X(?, ?, ?)", T(a), op, T(b)), want)


# IRIS arithmetic has no negative zero ($DOUBLE(-1) * 0 is 0): -0.0 answers 0.0 here, and `RETURN -n.p` over a stored
# 0.0 answers 0.0 on 4.8.0 as well (measured 2026-12-10); openCypher answers -0.0
_MINUS_ZERO = pytest.mark.xfail(strict=True, reason="next release: KNOWN_ISSUES 'A float computed as minus zero is "
                                "stored as 0.0'")


@pytest.mark.parametrize("a", [7, 1.5, pytest.param(0.0, marks=_MINUS_ZERO)])
def test_unary_minus_is_the_twins(cur, a):
    assert same_typed(one(cur, "Graph_KG.CY_TARITH_X(?, 'neg', NULL)", T(a)), ts.tarith(T(a), "neg", None))


@pytest.mark.parametrize("a, op, b", [(True, "+", 1), ("a", "-", 1), (7, "/", 0)])
def test_tarith_raises_where_opencypher_does(cur, a, op, b):
    with pytest.raises(Exception):
        one(cur, "Graph_KG.CY_TARITH_X(?, ?, ?)", T(a), op, T(b))


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_pval_and_pletter_are_the_twins(cur, value):
    t = T(value)
    got = one(cur, "Graph_KG.CY_PVAL_X(?)", t)
    want = ts.pval(t)
    if isinstance(want, float):
        assert same(float(got), want)
    elif isinstance(want, int) and not isinstance(want, bool):
        assert int(got) == want
    elif isinstance(want, str) and want[:1] in "[{":
        assert json.loads(got) == json.loads(want)
    else:
        # FR-004: the empty string is stored as IRIS's SQL empty string, $Char(0), as is a one-character NUL (the marker
        # tells them apart), and the driver hands $Char(0) back as ''
        assert got == ("" if want == "\x00" else want)
    assert (one(cur, "Graph_KG.CY_PLETTER_X(?)", t) or "") == ts.pletter(t)


@pytest.mark.parametrize("value", [pytest.param(v, marks=_MINUS_ZERO) if isinstance(v, float) and v == 0 and
                                   math.copysign(1.0, v) < 0 else v for v in VALUES], ids=repr)
def test_qset_and_qwrites_are_the_twins(cur, value):
    t = T(value)
    got = json.loads(one(cur, "Graph_KG.CY_QSET_X(?, 'p', ?)", '{"a":1,"p":"old","z":2}', t))
    want = json.loads(ts.qset('{"a":1,"p":"old","z":2}', "p", t))
    assert list(got) == list(want) and same(got["p"], want["p"])
    assert json.loads(one(cur, "Graph_KG.CY_QWRITES_X('p', ?)", t)) == json.loads(ts.qwrites("p", t))


@pytest.mark.parametrize("v, kind", [("true", "string"), (7, "string"), (1, "boolean"), ("false", "boolean"),
                                     (7, "number"), (2.5, "number"), ("8", "number"), (3, "float"), ("[1, 2]", "list"),
                                     (7, ""), (2.5, ""), ("x", "")])
def test_tmark_is_the_twins(cur, v, kind):
    assert same_typed(one(cur, "Graph_KG.CY_TMARK_X(?, ?)", v, kind), ts.tmark(v, kind))


def test_tlist_is_the_twins(cur):
    acc = T([])
    for e in (T(1), T("1"), T(True), None, T(1.5)):
        acc = one(cur, "Graph_KG.CY_TLIST_X(?, ?)", acc, e)
    assert same(ts.decode(acc)[1], [1, "1", True, None, 1.5])
