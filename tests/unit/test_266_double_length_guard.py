"""Spec 266: a $DOUBLE's text can run to 310 characters (1e300 is 301 digits, 1.7976931348623157e308 is 309), so the
row readers' $ListBuild type test admits text up to 400 characters: under 40, a direct-written 1e300 read back as the
digits' string (driver 5.4.1) or an integer (native). Text of 400 characters or more is never a $DOUBLE. The live
answer is tests/e2e/test_266_typed_filter_asof_e2e.py::test_a_direct_float_of_many_digits_reads_as_the_float."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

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
    assert "If $Length(v) < 400 { Set t = $ASCII($LISTBUILD(v), 2)" in d and "$Length(v) < 40 " not in d, d[-600:]


@pytest.mark.parametrize("cls, var", [("TypedProps.cls", "pV"), ("Exec.cls", "pVal")])
def test_the_class_readers_type_test_admits_a_doubles_full_text(cls, var):
    text = (CLS / cls).read_text()
    assert f"If $Length({var}) < 400 {{" in text and f"If $Length({var}) < 40 {{" not in text
