"""Spec 266 R6b: CY_RPROP_T calls SortKey for a 'P'-led string only when SortKey's duration rule could rank it.

A relationship string beginning with 'P' is a duration's text when Graph.KG.Cypher.SortKey ranks it "k", and SortKey
reads a duration only when the character after the 'P' is '-', '.', a digit or 'T' (any other ends its loop, so 'Pat'
and 'Paris' rank as strings). CY_RPROP_T asks SortKey only for those, so a name pays no SortKey call and no answer
changes: the live answers ('Pat', 'Paris', 'P', 'PT1H', 'P1D', 'P1Y2M', 'P-1D', 'P0.5D', '007') are
tests/integration/test_266_typed_udfs.py's TEMPORAL cells. These tests tie the prefilter to SortKey's rule.
"""

from __future__ import annotations

import re
from pathlib import Path

from iris_vector_graph.schema import GraphSchema

SORT_KEY = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "Cypher" / "SortKey.cls"
PREFILTER = '($Extract(val) = "P") && ($Length(val) > 1) && ("-.0123456789T" [ $Extract(val, 2)) && '


def _rprop_t() -> str:
    ddl = [d for d in GraphSchema.get_procedures_sql_list("Graph_KG") if "FUNCTION Graph_KG.CY_RPROP_T(" in d]
    assert len(ddl) == 1
    return ddl[0]


def test_cy_rprop_t_asks_sortkey_about_a_p_led_string_only_past_the_prefilter():
    body = _rprop_t()
    assert body.count(PREFILTER + '($Extract(##class(Graph.KG.Cypher.SortKey).Key(val, "x")) = "k")') == 1, body
    assert body.count('If ($Extract(val) = "P") &&') == 1


def _second_char_rule(src: str) -> str:
    """The characters SortKey's duration loop accepts right after the 'P'."""
    loop = src[src.index('If $Extract(v) = "P" {'):]
    loop = loop[:loop.index("// by length")]
    assert '(c = "-") || (c = ".") || ("0123456789" [ c)' in loop, loop
    assert re.search(r'ElseIf \(c = "T"\) && \(tp = 0\) && \(\$Length\(num\) = 0\)', loop), loop
    # the only other branch needs a number read before it, so it never accepts the second character
    assert re.search(r"ElseIf \$Length\(num\) && ", loop), loop
    return "-.0123456789T"


def test_the_prefilter_is_sortkeys_duration_rule():
    assert _second_char_rule(SORT_KEY.read_text(encoding="utf-8")) in PREFILTER


def _accepts(v: str) -> bool:
    """The prefilter, in Python."""
    return v[:1] == "P" and len(v) > 1 and v[1] in "-.0123456789T"


def test_the_named_cases():
    for v in ("PT1H", "P1D", "P1Y2M", "P-1D", "P0.5D", "P.5D", "PT-1H"):
        assert _accepts(v), v
    for v in ("Pat", "Paris", "P", "Pz1D", "007", "pt1h"):
        assert not _accepts(v), v
