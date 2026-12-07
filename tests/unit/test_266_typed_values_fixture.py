"""Spec 266 T002 and T003: the value-kind fixture, its openCypher oracle, the comparison the matrices use, and the
encoding the 4.8.0 builder sends values in.

The oracle file is written by hand; these tests check that it covers every kind the spec lists, cites a source for
each, and that the comparison tells apart exactly what openCypher tells apart (1 from 1.0, true from 'true', '' from
"\\u0000"), so a matrix cell cannot pass on a wrong kind.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from tests.e2e.helpers import legacy_480
from tests.fixtures.typed_values import CASE_BY_ID, CASES, KINDS, ORACLE, TypeMismatch, check_answer, kind_of, mismatch

REPO = Path(__file__).resolve().parents[2]
TCK = REPO / "tests" / "tck" / "features"

#: tasks.md T002, the kinds of the spec's Edge Cases, by the case that holds each
LISTED = {
    "'true'": "str_true", "'false'": "str_false", "'[1, 2]'": "str_list", "'{\"a\": 1}'": "str_map",
    '"\\u0000"': "str_nul", "''": "str_empty", "'0.95'": "str_0_95", "'.95'": "str_dot95", "'inf'": "str_inf",
    "'P1D'": "str_p1d", "'1'": "str_1", "'True'": "str_True", "a string starting $Char(1)": "str_char1",
    "a 40-character string": "str_40", "1.0": "float_1_0", "1e20": "float_1e20", "-0.0": "float_neg0",
    "NaN": "float_nan", "inf": "float_inf", "-inf": "float_ninf", "[]": "list_empty", "{}": "map_empty",
    "nested list": "list_nested", "nested map": "map_nested", "True": "bool_true", "None": "null",
}


def test_every_listed_kind_has_a_case_and_an_oracle():
    assert set(LISTED.values()) <= set(CASE_BY_ID)
    assert set(ORACLE) == set(CASE_BY_ID)


def test_the_listed_values_are_the_spec_values():
    assert CASE_BY_ID["str_nul"].value == "\x00" and CASE_BY_ID["str_empty"].value == ""
    assert CASE_BY_ID["str_char1"].value.startswith("\x01")
    assert len(CASE_BY_ID["str_40"].value) == 40 and len(CASE_BY_ID["str_40_list"].value) == 40
    assert math.copysign(1.0, CASE_BY_ID["float_neg0"].value) == -1.0
    assert math.isnan(CASE_BY_ID["float_nan"].value)


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_each_oracle_entry_is_well_formed(case):
    o = ORACLE[case.id]
    assert o.kind in KINDS
    assert o.neo4j_property in ("accepted", "refused", "not stored")
    assert o.present == (o.kind != "null")
    assert re.search(r"TCK (clauses|expressions)/\S+\.feature \[\d+\]|Neo4j", o.source), o.source


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_a_value_read_back_unchanged_is_the_oracles_answer(case):
    # the oracle is round-trip identity for every case IVG stores (spec 266 US1); null is the one with no value
    check_answer(case.value, ORACLE[case.id])


def test_the_cited_tck_scenarios_exist():
    if not (TCK / "clauses").is_dir():
        pytest.skip("the openCypher TCK (vendor/opencypher, a submodule) is not checked out here")
    for o in ORACLE.values():
        for path, num in re.findall(r"TCK ((?:clauses|expressions)/\S+?\.feature) \[(\d+)\]", o.source):
            text = (TCK / path).read_text(encoding="utf-8")
            assert re.search(rf"Scenario(?: Outline)?: \[{num}\] ", text), f"{o.id}: {path} has no scenario [{num}]"


@pytest.mark.parametrize("got,want", [
    (1.0, "int_1"), (1, "float_1_0"), (True, "int_1"), (1, "bool_true"), ("true", "bool_true"), (True, "str_true"),
    ("", "str_nul"), ("\x00", "str_empty"), ([1, 2], "str_list"), ("[1, 2]", "list_12"), ({"a": 1}, "str_map"),
    (float("inf"), "str_inf"), (0.95, "str_0_95"), ("0.95", "float_0_95"), (None, "str_empty"), ("", "null"),
    ([1.0, 2], "list_12"), ([1.0, 1.0], "list_nan"), ({"a": 1.0}, "map_a1"), (1e20, "float_1e_07"),
])
def test_the_comparison_tells_kinds_apart(got, want):
    assert mismatch(got, ORACLE[want])
    with pytest.raises(TypeMismatch):
        check_answer(got, ORACLE[want])


def test_the_comparison_follows_the_tck_for_floats():
    check_answer(0.0, ORACLE["float_neg0"])  # TCK Literals5 [9]: -0.0 is answered as 0.0
    check_answer(float("nan"), ORACLE["float_nan"])
    check_answer([1.0, float("nan")], ORACLE["list_nan"])


def test_kind_of_reads_bool_before_int():
    assert [kind_of(v) for v in (True, 1, 1.0, "", None, [], {})] == [
        "boolean", "integer", "float", "string", "null", "list", "map"]


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_the_4_8_0_builder_sends_each_value_unchanged(case):
    ns: dict = {}
    exec(legacy_480._DECODE, ns)  # the child's decoder, as the child runs it
    import json

    back = ns["decode"](json.loads(json.dumps(legacy_480.encode(case.value))))
    check_answer(back, ORACLE[case.id])
    if isinstance(case.value, float):
        assert math.copysign(1.0, back) == math.copysign(1.0, case.value)


def test_the_4_8_0_venv_is_never_under_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("IVG_VENV480", "/tmp/ivg480")
    with pytest.raises(RuntimeError, match="/tmp"):
        legacy_480.ensure_venv()
    monkeypatch.delenv("IVG_VENV480")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert legacy_480.venv_dir() == tmp_path / ".cache" / "ivg-bench" / "spec-266" / "venv480"
    (tmp_path / "ivg470").mkdir()
    assert legacy_480.venv_dir() == tmp_path / "ivg470" / "venv480"
