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
    # a list holding NaN or an infinity: its JSON text (Python's, NaN, Infinity) is no JSON IRIS parses
    ("list_nan", [1.0, NAN]), ("list_inf", [-math.inf, math.inf]), ("list_nested_nan", [[NAN]]),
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


def _want(left_id, lf, left, right_id, rf, right):
    """openCypher's answer, but for two unmarked stored texts one of which is 'P1D': no marker tells a stored duration
    from a string that spells one, so they compare as 4.8.0 read them (Graph_KG.CY_CMP's sort-key ranks): 'P1D' is the
    duration, equal only to the same duration and ordered against nothing. Tom's no-regression rule against 4.8.0, and
    the R308 test that holds stored temporals to openCypher (test_460_r308_crosstype_e2e)."""
    if lf == rf == "bytes" and "str_p1d" in (left_id, right_id):
        eq = left_id == right_id
        return {"=": eq, "<>": not eq, "<": None, "<=": None, ">": None, ">=": None}
    return {op: cc.compare(op, left, right) for op in OPS}


@pytest.mark.parametrize("left_id, left", VALUES, ids=[v[0] for v in VALUES])
def test_every_kind_pair_answers_as_opencypher(native, left_id, left):
    wrong = []
    for right_id, right in VALUES:
        for lf, lt, ltag in forms(left):
            for rf, rt, rtag in forms(right):
                want = _want(left_id, lf, left, right_id, rf, right)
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


@pytest.mark.parametrize("a, b, want", [
    ("P1D", "P2D", "?F"),  # two stored durations: unequal, and durations do not order
    ("P1D", "P1D", "?T"),
    ("P1D", "PT24H", "?F"),  # equal as months, days and seconds only
    ("2019-12-31", "2020-01-01", "<F"),  # two stored dates: by date
    ("2020-01-02T03:04:05+01:00", "2020-01-02T02:04:05Z", "=T"),  # two datetimes: the same instant
    ("2020-01-02T03:04:05Z", "2019-12-31", "?F"),  # a datetime and a date: different types
    ("abc", "P1D", "?F"),  # a string and a duration
    ("abc", "2019-12-31", "?F"),
    ("abc", "abd", "<F"),  # two strings that spell no temporal value: as strings
])
def test_two_unmarked_stored_texts_compare_as_4_8_0_read_them(native, a, b, want):
    """R6: a stored temporal value is its unmarked ISO text, which is also how a string spelling one is stored, so two
    stored values compare by Graph_KG.CY_SORT_KEY's ranks, as 4.8.0's CY_CMP did (test_460_r308_crosstype_e2e)."""
    for ta, tb in (("v", "v"), ("w", "v"), ("v", "w")):
        assert _cmp(native, a, ta, b, tb, "c") == want, (a, ta, b, tb)


@pytest.mark.parametrize("a, ta, b, tb, want", [
    ("P1D", "v", '"P1D"', "j", "=T"),  # a parameter's string: as strings, as before
    ("P1D", "v", "P1D", "S", "=T"),  # a stored string marked S: as strings
    ("2019-12-31", "v", '"2020-01-01"', "j", "<F"),
])
def test_a_stored_text_against_a_string_compares_as_strings(native, a, ta, b, tb, want):
    assert _cmp(native, a, ta, b, tb, "c") == want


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


def _distinct_key(native, text, tag):
    """The DISTINCT key as SQL writes it: a node row's bytes under "d", a stored value with its marker letter marked
    as the reader marks it (a WITH stage's CY_SORT_T(CASE WHEN k IS NULL THEN val ELSE CHAR(1) || k || val END, 'd'))."""
    if tag != "v":
        text = "\x01" + tag + text
    return native.classMethodValue("Graph.KG.Cypher.TypedCmp", "SortKey", text, "d")


#: lists whose elements' kinds alone tell them apart: a string element is the string ("1" is no number, "true" no
#: boolean, "12:00" no time), so DISTINCT keeps ["1"] and [1] as two rows
DISTINCT_VALUES = VALUES + [
    ("list_s1", ["1"]), ("list_s1f", ["1.0"]), ("list_strue", ["true"]), ("list_true", [True]), ("list_snull", ["null"]),
    ("list_time", ["12:00"]), ("list_time_s", ["12:00:00"]), ("list_sa1", ["a", 1]), ("list_nested_s1", [["1"]]),
    ("list_nested_1f", [[1.0]]), ("list_s_nan", ["NaN"]), ("list_s_x01", ["\x01x"]),
]


def test_distinct_keys_are_equal_exactly_for_equivalent_values(native):
    """TypedCmp.SortKey under kind 'd', the key a typed DISTINCT groups by (CY_SORT_T(x, 'd'), Exec.DistinctKey):
    every form of two values keys the same exactly when openCypher's DISTINCT keeps them as one row
    (cypher_compare.equivalent): 1 and 1.0, -0.0 and 0.0, NaN and NaN, [1, 2] and [1, 2.0] are one; 'true' and true,
    '1' and 1, '' and null, ["1"] and [1], ["true"] and [true] are two. A map keys by its text, so {a: 1} and {a: 1.0} are two (the one pair it misses)."""
    keyed = [(v, _distinct_key(native, text, tag), f"{vid}/{f}") for vid, v in DISTINCT_VALUES for f, text, tag in forms(v)
             if f in SORT_FORMS and not (vid == "str_p1d" and f == "bytes")]
    wrong = {(a[2].split("/")[0], b[2].split("/")[0]) for a in keyed for b in keyed
             if a[2] < b[2] and cc.equivalent(a[0], b[0]) != (a[1] == b[1])}
    assert wrong == {("map_a1", "map_a1f")}, sorted(wrong)[:8]


@pytest.mark.parametrize("a, b", [("2020-01-01T00:00Z", "2020-01-01T01:00+01:00"), ("12:00", "12:00:00"),
                                  ("2020-01-01T12:00", "2020-01-01T12:00:00")])
def test_a_distinct_key_keeps_the_spelling_of_text_read_as_a_time(native, a, b):
    """Stored text spelling one instant two ways sorts as one instant ('v') and stays two rows under DISTINCT ('d'),
    as 4.8.0's SELECT DISTINCT kept them."""
    sort = [native.classMethodValue("Graph.KG.Cypher.TypedCmp", "SortKey", t, "v") for t in (a, b)]
    keys = [_distinct_key(native, t, "v") for t in (a, b)]
    assert sort[0] == sort[1] and keys[0] != keys[1] and all(k.startswith(s) for k, s in zip(keys, sort))
