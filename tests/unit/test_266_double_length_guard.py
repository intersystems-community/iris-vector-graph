"""Spec 266: a $DOUBLE's text can run to 310 characters (1e300 is 301 digits, 1.7976931348623157e308 is 309), so the
row readers' $ListBuild type test has no length guard: under 40, a direct-written 1e300 read back as the digits'
string (driver 5.4.1) or an integer (native), and under 400 a string of 255 to 399 bytes read as a number (its
$ListBuild header's second byte is its length). The test is typed_kinds.LB_TYPE_OS, at any length
(tests/unit/test_266_listbuild_probe.py). The live answers are
tests/e2e/test_266_typed_filter_asof_e2e.py::test_a_direct_float_of_many_digits_reads_as_the_float and the long-string
cases of tests/fixtures/typed_values."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.schema import GraphSchema

ROOT = Path(__file__).resolve().parents[2]
CLS = ROOT / "iris_src/src/Graph/KG/Cypher"


def _ddl(name):
    for d in GraphSchema.get_procedures_sql_list("Graph_KG"):
        if re.search(rf"CREATE OR REPLACE FUNCTION Graph_KG\.{name}\(", d):
            return d
    raise AssertionError(name)


@pytest.mark.parametrize("name", ["CY_TYPED", "CY_TYPED_ID", "CY_TYPED_AT"])
def test_the_sql_readers_type_test_admits_a_doubles_full_text(name):
    d = _ddl(name)
    assert "Set t = " + typed_kinds.LB_TYPE_OS.format(v="v") in d and "$Length(v) < 4" not in d, d[-600:]


@pytest.mark.parametrize("cls, var", [("TypedProps.cls", "pV"), ("Exec.cls", "pVal")])
def test_the_class_readers_type_test_admits_a_doubles_full_text(cls, var):
    text = (CLS / cls).read_text()
    assert "Set tT = " + typed_kinds.LB_TYPE_OS.format(v=var) in text and f"If $Length({var}) < 4" not in text
