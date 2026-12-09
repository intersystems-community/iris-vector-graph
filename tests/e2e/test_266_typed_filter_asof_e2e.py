"""Spec 266 US3 (FR-012, SC-002), the as-of column of the typed comparison: a ledger float is its FloatText with marker
F (US4), live and in an as-of read's scratch rows (``rdf_props.vmark``), and `=`, `<` and ORDER BY take it by value
through the one typed comparison (Graph.KG.Cypher.TypedCmp: CY_JCMP_T, CY_SORT_T) on both surfaces: the live
namespace and an as-of read of the revision that wrote it.

The oracle is tests/fixtures/cypher_compare.py (the TCK's rules), never IVG: a node is selected when
``cc.compare(op, stored, probe)`` is true, and an order is ``cc.order_key``'s (ties by node id).

    IVG_NS_IVG470TFM=IVG470N14 pytest tests/e2e/test_266_typed_filter_asof_e2e.py
"""

from __future__ import annotations

import math
import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.fixtures import cypher_compare as cc

NS = os.environ.get("IVG_NS_IVG470TFM", "")
P = "v266ao_"
LABEL = "T266AO"

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

#: node suffix -> the float the ledger writes for it (FloatText, marker F)
STORED = {"half": 0.5, "quarter": 0.25, "negzero": -0.0, "two": 2.0, "ten": 10.0, "big": 1e300, "tiny": 1.5e-07,
          "nan": math.nan, "inf": math.inf, "ninf": -math.inf}
PROBES = [0.5, 0.0, -0.0, 10, 1e300, math.nan, math.inf, -math.inf]
OPS = ("=", "<", ">=", "<>")


@pytest.fixture(scope="module")
def world():
    w = u4.World(P, ns=NS)
    w.reset()
    ids = {k: P + k for k in STORED}
    r1 = w.commit(lambda c: [c.create_node(ids[k], [LABEL], {"k": v}) for k, v in STORED.items()])
    # the live values move on, so the as-of read answers from the revision's scratch rows, not from now
    w.commit(lambda c: [c.set_property(ids[k], "k", "later") for k in STORED])
    r3 = w.commit(lambda c: [c.set_property(ids[k], "k", v) for k, v in STORED.items()])
    assert w.node_marker(ids["half"], "k") == "F"
    yield w, ids, {"as_of": r1.revision.revision_id, "live": None, "live_r3": r3.revision.revision_id}
    w.close()


def _ids(w, cypher, params, as_of):
    kw = {"as_of": as_of} if as_of else {}
    res = w.engine.execute_cypher(cypher, params, **kw)
    assert not getattr(res, "error", None), res.error
    return [r[0] for r in res.rows]


@pytest.mark.parametrize("surface", ["as_of", "live"])
@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("probe", PROBES, ids=[repr(p) for p in PROBES])
def test_a_ledger_float_compares_by_value(world, surface, op, probe):
    w, ids, rev = world
    got = _ids(w, f"MATCH (x:{LABEL}) WHERE x.k {op} $v RETURN x.node_id ORDER BY x.node_id", {"v": probe},
               rev[surface])
    want = sorted(ids[k] for k, v in STORED.items() if cc.compare(op, v, probe) is True)
    assert got == want


@pytest.mark.parametrize("surface", ["as_of", "live"])
@pytest.mark.parametrize("desc", [False, True], ids=["asc", "desc"])
def test_order_by_sorts_ledger_floats_as_numbers(world, surface, desc):
    """NaN after every number, the infinities at the ends, -0.0 with 0, 1e300 by value."""
    w, ids, rev = world
    got = _ids(w, f"MATCH (x:{LABEL}) RETURN x.node_id ORDER BY x.k{' DESC' if desc else ''}", {}, rev[surface])
    keys = {ids[k]: cc.order_key(v) for k, v in STORED.items()}
    assert [keys[i] for i in got] == sorted(keys.values(), reverse=desc), got


@pytest.mark.parametrize("surface", ["as_of", "live"])
def test_an_inline_map_and_in_match_a_ledger_float(world, surface):
    w, ids, rev = world
    assert _ids(w, f"MATCH (x:{LABEL} {{k: 0.5}}) RETURN x.node_id", {}, rev[surface]) == [ids["half"]]
    got = _ids(w, f"MATCH (x:{LABEL}) WHERE x.k IN [0.0, 10] RETURN x.node_id ORDER BY x.node_id", {}, rev[surface])
    assert got == sorted([ids["negzero"], ids["ten"]])


BIG = [1e300, -1e300, 1e-300, 1.7976931348623157e308]


@pytest.mark.parametrize("native", [False, True], ids=["sql", "native"])
def test_a_direct_float_of_many_digits_reads_as_the_float(world, native):
    """A float written directly is a $DOUBLE whose text runs past 40 characters (1e300 is 301 digits): RETURN reads it
    as the float, on the SQL path (CY_TYPED_ID) and the native one, where a length guard read the text as a string."""
    w, _ids_, _rev = world
    ids = [f"{P}big{i}" for i in range(len(BIG))]
    for i, v in zip(ids, BIG):
        w.engine.create_node(i, labels=[LABEL + "B"], properties={"k": v})
    w.engine.native_cypher = native
    try:
        res = w.engine.execute_cypher(f"MATCH (x:{LABEL}B) RETURN x.node_id, x.k ORDER BY x.node_id")
    finally:
        w.engine.native_cypher = True
    assert not getattr(res, "error", None), res.error
    got = {r[0]: r[1] for r in res.rows}
    assert got == dict(zip(ids, BIG)) and all(isinstance(v, float) for v in got.values()), got
