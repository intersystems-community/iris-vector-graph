"""Spec 266 T054: the value helpers of Graph.KG.TypedLedgerApply, against their Python twins.

A typed record's texts are the canonical texts of contracts/ledger-format.md ("Wire op"): ``repr`` of a float,
``str`` of an integer, the canonical JSON of a list or map. The prior side is read back from the store in ObjectScript,
so each reader is held to Python here, on values Python makes: ``FloatText`` to ``repr`` over a spread of doubles (the
ones the US4 cells use and 2,000 drawn at random, edges included), ``Canon`` to the changeset's ``canonical_dumps``,
``NodeValue`` and ``LeafValue`` to the kind and text of what a 4.9.0 writer stores (``typed_kinds``).

    IVG_NS_IVG470U4=IVG470U4 pytest tests/e2e/test_266_us4_apply_helpers_e2e.py
"""

from __future__ import annotations

import json
import math
import random
import struct

import pytest

from iris_vector_graph.ledger.changeset import canonical_dumps
from iris_vector_graph.typed_kinds import node_marker, node_stored, rel_marker, rel_stored
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

CLS = "Graph.KG.TypedLedgerApply"

EDGES = [0.5, 1.0, -1.0, 0.95, 1e20, 1e16, 1e15, 123456789012345.6, 1e-4, 1e-5, 0.1, 0.2, 0.30000000000000004,
         1 / 3, 2.5e-308, 5e-324, 1.7976931348623157e308, -0.0, 0.0, 100.0, 1234.5678, 9007199254740993.0, 3.14159]


def _random_doubles(n=2000, seed=266):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        d = struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))[0]
        if math.isfinite(d):
            out.append(d)
    out += [rng.uniform(-1e6, 1e6) for _ in range(500)] + [round(rng.uniform(0, 100), rng.randint(0, 6))
                                                            for _ in range(500)]
    return out


@pytest.fixture(scope="module")
def world():
    w = u4.World("v266u4h_")
    yield w
    w.close()


def _float_text(native, value):
    """FloatText of a $DOUBLE made in IRIS from the value's own repr (so the $DOUBLE is the Python float)."""
    return str(native.classMethodValue(CLS, "FloatText", repr(value)))


@pytest.mark.parametrize("value", EDGES, ids=[repr(v) for v in EDGES])
def test_float_text_is_python_repr(world, value):
    assert _float_text(world.native, value) == repr(value)


def test_float_text_is_python_repr_over_random_doubles(world):
    wrong = [(v, got) for v in _random_doubles() if (got := _float_text(world.native, v)) != repr(v)]
    assert not wrong, wrong[:10]


@pytest.mark.parametrize("text, kind", [("nan", "nan"), ("inf", "inf"), ("-inf", "-inf")])
def test_float_text_names_nan_and_the_infinities(world, text, kind):
    assert str(world.native.classMethodValue(CLS, "FloatText", text.upper())) == kind


@pytest.mark.parametrize("value", [[1, 2], {"b": 1, "a": [0.5, {"z": True, "y": None}]}, [], {}, ["x", "é"],
                                   {"10": 1, "9": 2, "a": 3}, [1.0, 1e20, -0.0]])
def test_canon_is_canonical_dumps(world, value):
    spaced = json.dumps(value)  # what typed_kinds.node_stored writes for a list or map
    assert str(world.native.classMethodValue(CLS, "Canon", spaced)) == canonical_dumps(value)


#: (python value) for the node and leaf readers: each kind, and the strings that spell another.
VALUES = [30, -7, 0.5, 1.0, 1e20, True, False, "30", "true", "", "\x00", "[1, 2]", "{\"a\": 1}", "x", [1, 2],
          {"a": 1}, "0.95", "\x01S"]


def _text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, dict)):
        return canonical_dumps(value)
    return str(value)


def _kind(value):
    from iris_vector_graph.typed_kinds import _kind_of

    return _kind_of(value)


@pytest.mark.parametrize("value", VALUES, ids=[repr(v) for v in VALUES])
def test_node_value_reads_what_a_typed_writer_stores(world, value):
    """Store the value as a 4.9.0 node writer does, in a row of its own, and read it back with NodeValue."""
    n = world.prefix + "nv"
    world.wipe()
    world.sql("INSERT INTO Graph_KG.nodes (node_id) VALUES (?)", [n])
    world.sql('INSERT INTO Graph_KG.rdf_props (s, "key", val, graph_id) VALUES (?, ?, ?, \'\')',
              [n, "k", node_stored(_kind(value), value)])
    marker = node_marker(_kind(value), value)
    if marker:
        world.native.classMethodValue("Graph.KG.TypedStore", "SetProp", "", n, "k", marker)
    got = str(world.native.classMethodValue(CLS, "NodeValueJson", "Graph_KG", n, "k"))
    assert json.loads(got) == {"kind": _kind(value), "text": _text(value)}


@pytest.mark.parametrize("value", VALUES + [math.nan, math.inf, -math.inf], ids=[repr(v) for v in
                                                                                  VALUES + [math.nan, math.inf, -math.inf]])
def test_leaf_value_reads_what_a_typed_writer_stores(world, value):
    kind = _kind(value)
    leaf = rel_stored(kind, value)
    mark = rel_marker(kind, value) or ""
    got = json.loads(str(world.native.classMethodValue(CLS, "LeafValueJson", leaf, mark)))
    if kind == "float" and not math.isfinite(value):
        want_text = "nan" if math.isnan(value) else "inf" if value > 0 else "-inf"
    else:
        want_text = _text(value)
    assert got == {"kind": kind, "text": want_text}
