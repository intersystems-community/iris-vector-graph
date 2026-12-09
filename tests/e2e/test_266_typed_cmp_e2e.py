"""Spec 266 US3 (FR-012, SC-002): Graph.KG.Cypher.TypedCmp.Cmp, the one typed comparison the SQL twin CY_JCMP_T and
the native executor's typed plans call, answers every kind pair as openCypher does.

Every value below is spelled in each form an operand reaches Cmp in: a parameter's JSON ("j"), the marked text the
row readers answer (CY_TYPED_T, CY_RPROP_T: $Char(1) and N, D, S, J), the executor's marked form ($Char(1) and the
marker's own letter: I, F, B, L, M, S), a ledger float's FloatText marked F, the bytes a node row holds read
unmarked ("v": an IRIS number, 'true', JSON text, a string), and a row's stored text with its marker letter as the
tag (the SQL path's CY_JCMP_T(val, CY_PKIND_T(...), ...)). Each pair of operands is compared once ("c", the order
and the equality) and every operator's answer is derived and held to tests/fixtures/cypher_compare.py, the TCK's
rules, never to IVG.

    IVG_NS_IVG470TFM=IVG470T4 pytest tests/e2e/test_266_typed_cmp_e2e.py
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, List, Tuple

import pytest

from tests.e2e import ns262, scratch_vars
from tests.fixtures import cypher_compare as cc

NS = os.environ.get("IVG_NS_IVG470TFM", "")
OPS = ("=", "<>", "<", "<=", ">", ">=")
NAN = float("nan")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

#: (id, value): one of each kind and the values a kind pair turns on
VALUES: List[Tuple[str, Any]] = [
    ("int_1", 1), ("int_2", 2), ("int_neg", -3), ("float_1_0", 1.0), ("float_0_95", 0.95), ("float_neg0", -0.0),
    ("float_0", 0.0), ("float_1e20", 1e20), ("float_1e300", 1e300), ("float_nan", NAN), ("float_inf", math.inf),
    ("float_ninf", -math.inf), ("bool_true", True), ("bool_false", False), ("str_true", "true"), ("str_1", "1"),
    ("str_0_95", "0.95"), ("str_inf", "inf"), ("str_empty", ""), ("str_nul", "\x00"), ("str_a", "a"), ("str_b", "b"),
    ("str_list", "[1, 2]"), ("str_marked", "\x01x"), ("str_p1d", "P1D"), ("list_12", [1, 2]), ("list_1", [1]), ("list_1null", [1, None]),
    ("list_1f", [1, 2.0]), ("list_empty", []), ("list_a", ["a"]), ("list_nested", [[1], [2]]), ("map_a1", {"a": 1}),
    ("map_a1f", {"a": 1.0}), ("map_anull", {"a": None}), ("map_empty", {}), ("map_ab", {"a": 1, "b": "x"}),
    ("null", None),
]


def _json(v: Any) -> str:
    return json.dumps(v, separators=(", ", ": "))


def _float_text(v: float) -> str:
    return "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf") if math.isinf(v) else repr(v)


def forms(v: Any) -> List[Tuple[str, Any, str]]:
    """(form name, text, tag) for every way an operand holding `v` reaches Cmp. "stored" is a value's stored text with
    its marker letter as the tag, as the SQL path passes a node row's val and CY_PKIND_T."""
    if v is None:
        return [("null", "", "v"), ("null_j", "", "j"), ("stored", "x", "Z")]
    if isinstance(v, bool):
        t = "true" if v else "false"
        return [("param", t, "j"), ("row", "\x01J" + t, "v"), ("exec", "\x01B" + t, "v"), ("bytes", t, "v"),
                ("stored", t, "B")]
    if isinstance(v, int):
        return [("param", str(v), "j"), ("row", f"\x01N{v}", "v"), ("exec", f"\x01I{v}", "v"), ("bytes", v, "v"),
                ("stored", str(v), "I")]
    if isinstance(v, float):
        out = [("row", "\x01D" + _float_text(v), "v"), ("exec", "\x01F" + _float_text(v), "v"), ("bytes", v, "v"),
               ("stored", _float_text(v), "F"), ("tag_n", _float_text(v), "n")]
        return out if math.isnan(v) or math.isinf(v) else [("param", repr(v), "j")] + out
    if isinstance(v, str):
        out = [("param", _json(v), "j")]
        # under "s", $Char(0) is '' and $Char(1) starts a mark, and a duration's text is the duration (a temporal value)
        if v != "\x00" and v[:1] != "\x01" and v != "P1D":
            out.append(("tag_s", "\x00" if v == "" else v, "s"))
        if v != "":
            out += [("row", "\x01S" + v, "v"), ("exec", "\x01S" + v, "v"), ("stored", v, "S")]
        if v == "":
            out.append(("bytes", "\x00", "v"))
        elif v not in ("true", "false", "\x00") and v[:1] not in ("[", "{", "\x01"):
            out.append(("bytes", v, "v"))
        return out
    letter = "L" if isinstance(v, list) else "M"
    return [("param", _json(v), "j"), ("row", "\x01J" + _json(v), "v"), ("exec", f"\x01{letter}" + _json(v), "v"),
            ("bytes", _json(v), "v"), ("stored", _json(v), letter)]


def _from_c(c: str, op: str):
    """An operator's answer from Cmp's "c" answer (order character, equality character)."""
    o, e = c[0], c[1]
    if op in ("=", "<>"):
        return None if e == "?" else ((e == "T") == (op == "="))
    if o == "?":
        return None
    if o == "n":
        return False
    return {"<": o == "<", "<=": o != ">", ">": o == ">", ">=": o != "<"}[op]


@pytest.fixture(scope="module")
def native():
    import iris

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    yield iris.createIRIS(conn)
    conn.close()


def _cmp(native, a, ta, b, tb, op):
    got = native.classMethodValue("Graph.KG.Cypher.TypedCmp", "Cmp", a, ta, b, tb, op)
    return None if got in ("", None) else got


@pytest.mark.parametrize("left_id, left", VALUES, ids=[v[0] for v in VALUES])
def test_every_kind_pair_answers_as_opencypher(native, left_id, left):
    wrong = []
    for right_id, right in VALUES:
        want = {op: cc.compare(op, left, right) for op in OPS}
        for lf, lt, ltag in forms(left):
            for rf, rt, rtag in forms(right):
                c = _cmp(native, lt, ltag, rt, rtag, "c")
                got = {op: _from_c(c, op) for op in OPS} if c else None
                if got != want:
                    wrong.append(f"{left_id}/{lf} vs {right_id}/{rf}: c={c!r} want {want} got {got}")
    assert not wrong, f"{len(wrong)} wrong, first: " + "; ".join(wrong[:6])


@pytest.mark.parametrize("op", OPS)
def test_each_operator_answers_as_its_c_form(native, op):
    """The operator forms (what CY_JCMP_T and the executor ask) agree with "c" on a pair of each outcome."""
    for a, b in [(1, 2), (2, 1), (1, 1.0), (NAN, 1), ("a", 1), ([1, None], [1, None]), ({"a": 1}, {"a": 1}),
                 (None, 1)]:
        (_, at, atag), (_, bt, btag) = forms(a)[-1], forms(b)[-1]
        got = _cmp(native, at, atag, bt, btag, op)
        want = cc.compare(op, a, b)
        assert (None if got is None else bool(int(got))) == want, (a, op, b, got)


@pytest.mark.parametrize("text, tag, want", [
    ("P1D", "v", "?T"),  # a stored duration's text against duration('P1D'): equal, and nothing orders
    ('"P1D"', "j", "?F"),  # a JSON string (a parameter) is the string
    ("PT24H", "v", "?F"),  # another duration
    ("\x01SP1D", "v", "?F"),  # a string marked S is the string
    ("P1D", "S", "?F"),
    ("abc", "v", "?F"),  # a string is no duration
])
def test_a_duration_compares_with_a_durations_text_only(native, text, tag, want):
    assert _cmp(native, text, tag, "P1D", "s", "c") == want


#: the forms a sort key reads: marked text (a row reader's, the executor's), a row's stored text with its marker
#: letter, a node row's bytes unmarked; a parameter's JSON and the tags "s" and "n" are comparison operands only
SORT_FORMS = ("row", "exec", "stored", "bytes", "null")


def test_sort_keys_order_every_value_as_opencypher(native):
    """TypedCmp.SortKey, the key Graph_KG.CY_SORT_T and the executor's typed sort (Exec.TKey) write: every form of
    every value sorts as openCypher orders the values (tests/fixtures/cypher_compare.order_key): a string spelling a
    map or a list is a string, '' a string, the infinities and NaN numbers, null last."""
    keyed = []
    for vid, v in VALUES:
        for f, text, tag in forms(v):
            # a temporal value has no marker: stored text that spells one ('P1D' unmarked) sorts as that value, as
            # 4.8.0 sorts it; marked S it is the string
            if f in SORT_FORMS and not (vid == "str_p1d" and f == "bytes"):
                keyed.append((cc.order_key(v), native.classMethodValue("Graph.KG.Cypher.TypedCmp", "SortKey", text,
                                                                       tag), f"{vid}/{f}"))
    wrong = [f"{a[2]} before {b[2]}: {a[1]!r} vs {b[1]!r}" for a in keyed for b in keyed
             if a[0] < b[0] and not a[1] < b[1]]
    assert not wrong, f"{len(wrong)} wrong, first: " + "; ".join(wrong[:6])
