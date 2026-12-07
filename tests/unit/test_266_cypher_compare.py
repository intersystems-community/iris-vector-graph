"""Spec 266 T010 (SC-002): the filter matrix's oracle, tests/fixtures/cypher_compare.py, answers each cited TCK
Examples row as the TCK does. The rows are copied here with their scenario; when vendor/opencypher is checked out,
each row is also found in its feature file, so a row cannot drift from the TCK.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from tests.fixtures import cypher_compare as cc

TCK = Path(__file__).resolve().parents[2] / "tests" / "tck" / "features"
COMPARISON1 = "expressions/comparison/Comparison1.feature"
COMPARISON2 = "expressions/comparison/Comparison2.feature"


def lit(text: str):
    """A TCK Cypher literal as a Python value (``0.0 / 0.0`` is NaN)."""
    s = text.replace("0.0 / 0.0", "float('nan')")
    s = re.sub(r"\bnull\b", "None", s)
    s = re.sub(r"\btrue\b", "True", s)
    s = re.sub(r"\bfalse\b", "False", s)
    s = re.sub(r"([{,]\s*)(\w+):", r"\1'\2':", s)
    return eval(s, {"float": float})  # TCK literals only, from this file


RESULT = {"true": True, "false": False, "null": None}

#: (feature, scenario, operator, lhs, rhs, result)
ROWS = [
    # Comparison1 [6] Comparing lists to lists
    *[(COMPARISON1, 6, "=", lh, rh, r) for lh, rh, r in [
        ("[1, 2]", "[1]", "false"), ("[null]", "[1]", "null"), ("['a']", "[1]", "false"),
        ("[[1]]", "[[1], [null]]", "false"), ("[[1], [2]]", "[[1], [null]]", "null"),
        ("[[1], [2, 3]]", "[[1], [null]]", "false")]],
    # Comparison1 [7] Comparing maps to maps
    *[(COMPARISON1, 7, "=", lh, rh, r) for lh, rh, r in [
        ("{}", "{}", "true"), ("{k: true}", "{k: true}", "true"), ("{k: 1}", "{k: 1}", "true"),
        ("{k: 1.0}", "{k: 1.0}", "true"), ("{k: 'abc'}", "{k: 'abc'}", "true"),
        ("{k: 'a', l: 2}", "{k: 'a', l: 2}", "true"), ("{}", "{k: null}", "false"), ("{k: null}", "{}", "false"),
        ("{k: 1}", "{k: 1, l: null}", "false"), ("{k: null, l: 1}", "{l: 1}", "false"),
        ("{k: null}", "{k: null, l: null}", "false"), ("{k: null}", "{k: null}", "null"),
        ("{k: 1}", "{k: null}", "null"), ("{k: 1, l: null}", "{k: null, l: null}", "null"),
        ("{k: 1, l: null}", "{k: null, l: 1}", "null"), ("{k: 1, l: null}", "{k: 1, l: 1}", "null")]],
    # Comparison1 [8] Equality and inequality of NaN: = false, <> true
    *[(COMPARISON1, 8, op, lh, rh, r) for lh, rh in [
        ("0.0 / 0.0", "1"), ("0.0 / 0.0", "1.0"), ("0.0 / 0.0", "0.0 / 0.0"), ("0.0 / 0.0", "'a'")]
      for op, r in (("=", "false"), ("<>", "true"))],
    # Comparison1 [9] Equality between strings and numbers
    *[(COMPARISON1, 9, "=", lh, rh, r) for lh, rh, r in [
        ("1.0", "1.0", "true"), ("1", "1.0", "true"), ("'1.0'", "1.0", "false"), ("'1'", "1", "false")]],
    # Comparison2 [4] Comparing lists (>=)
    *[(COMPARISON2, 4, ">=", lh, rh, r) for lh, rh, r in [
        ("[1, 0]", "[1]", "true"), ("[1, null]", "[1]", "true"), ("[1, 2]", "[1, null]", "null"),
        ("[1, 'a']", "[1, null]", "null"), ("[1, 2]", "[3, null]", "false")]],
    # Comparison2 [5] Comparing NaN: >, >=, <, <= all answer the row's result
    *[(COMPARISON2, 5, op, lh, rh, r) for lh, rh, r in [
        ("0.0 / 0.0", "1", "false"), ("0.0 / 0.0", "1.0", "false"), ("0.0 / 0.0", "0.0 / 0.0", "false"),
        ("0.0 / 0.0", "'a'", "null")] for op in (">", ">=", "<", "<=")],
    # Comparison2 [6] Comparability between numbers and strings (<)
    *[(COMPARISON2, 6, "<", lh, rh, r) for lh, rh, r in [
        ("1.0", "1.0", "false"), ("1", "1.0", "false"), ("'1.0'", "1.0", "null"), ("'1'", "1", "null")]],
]


@pytest.mark.parametrize("feature,num,op,lhs,rhs,result", ROWS,
                         ids=[f"{f.split('/')[-1][:-8]}[{n}] {lh} {op} {rh}" for f, n, op, lh, rh, _ in ROWS])
def test_the_oracle_answers_the_tck_row(feature, num, op, lhs, rhs, result):
    assert cc.compare(op, lit(lhs), lit(rhs)) is RESULT[result]


def test_comparison2_3_only_numbers_compare_across_kinds():
    # Comparison2 [3]: of [n, r, p, '', 1, 3.14, true, null, [], {}], only 1 < 3.14 (and <=, >=, >) is true
    values = ["", 1, 3.14, True, None, [], {}]
    for op, want in (("<", [(1, 3.14)]), ("<=", [(1, 3.14)]), (">=", [(3.14, 1)]), (">", [(3.14, 1)])):
        got = [(a, b) for i, a in enumerate(values) for j, b in enumerate(values) if i != j and cc.compare(op, a, b)]
        assert got == want, op


def test_order_by_follows_return_order_by_1():
    # ReturnOrderBy1 [9] lists, and [11] across kinds (map < list < string < boolean < number < NaN < null)
    lists = [[], ["a"], ["a", 1], [1], [1, "a"], [1, None], [None, 1], [None, 2]]
    assert sorted(reversed(lists), key=cc.order_key) == lists
    kinds = [{"a": "map"}, ["list"], "text", False, 1.5, float("nan"), None]
    got = sorted(reversed(kinds), key=cc.order_key)
    assert got[:5] == kinds[:5] and math.isnan(got[5]) and got[6] is None
    # ReturnOrderBy1 [1], [3], [5], [7]: booleans, strings, ints, floats
    assert sorted([True, False], key=cc.order_key) == [False, True]
    assert sorted(["C", "B", "A"], key=cc.order_key) == ["A", "B", "C"]
    assert sorted([3, 1, 2], key=cc.order_key) == [1, 2, 3]
    assert sorted([5.5, 1.5, 3.5], key=cc.order_key) == [1.5, 3.5, 5.5]


def test_distinct_follows_return5_2_and_equivalence():
    # Return5 [2]: 'Florescu', null, null -> two rows
    assert cc.equivalent(None, None) and not cc.equivalent("Florescu", None)
    assert cc.equivalent(float("nan"), float("nan")) and cc.equivalent(1, 1.0)
    assert not cc.equivalent("1", 1) and not cc.equivalent(True, 1) and not cc.equivalent("true", True)


def test_in_list_is_equality_with_null():
    assert cc.in_list(1, [1.0]) is True and cc.in_list("1", [1]) is False
    assert cc.in_list(None, [1]) is None and cc.in_list(2, [1, None]) is None


def test_the_rows_are_the_tck_rows():
    if not (TCK / "clauses").is_dir():
        pytest.skip("the openCypher TCK (vendor/opencypher, a submodule) is not checked out here")
    for feature, num, _op, lhs, rhs, result in ROWS:
        text = (TCK / feature).read_text(encoding="utf-8")
        start = re.search(rf"Scenario(?: Outline)?: \[{num}\] ", text)
        assert start, f"{feature} has no scenario [{num}]"
        nxt = re.search(r"\n  Scenario", text[start.end():])
        body = text[start.start(): start.end() + (nxt.start() if nxt else len(text))]
        cells = [[c.strip() for c in line.strip().strip("|").split("|")] for line in body.splitlines()
                 if line.strip().startswith("|")]
        assert any(c[:2] == [lhs, rhs] and (result in c[2:] or num in (8,)) for c in cells), (feature, num, lhs, rhs)
