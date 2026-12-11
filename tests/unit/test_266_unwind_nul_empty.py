"""Gate (test_470_unwound_values_e2e): an UNWIND of a collected list answers a stored '' as '', as 4.8.0 did.

A typed collect() lists '' as "\\u0000" (translator._empty_as_iris_empty: JSON_TABLE reads it as SQL's ''), and
CY_LIST_KINDS handed that JSON on as the element's "j", which the UNWIND column is read by, so the row answered
'\\x00'. To IRIS the one-character $Char(0) string is '' (4.6.0 R274; RETURN of the list reads it so,
query._decode_empty_json_strings), so CY_LIST_KINDS's "j" of such an element is "". The live answer is
test_470_unwound_values_e2e's empty-string row; 4.8.0 answered '' there.
"""

from __future__ import annotations

from iris_vector_graph.schema import GraphSchema


def _ddl() -> str:
    ddl = [d for d in GraphSchema.get_procedures_sql_list("Graph_KG") if "FUNCTION Graph_KG.CY_LIST_KINDS(" in d]
    assert len(ddl) == 1
    return ddl[0]


def test_a_nul_string_element_s_json_is_the_empty_string():
    body = _ddl().split("LANGUAGE OBJECTSCRIPT", 1)[1]
    keep = "Set jx = x "
    nul = 'If (t = "string") && (a.%Get(i) = $Char(0)) { Set jx = q _ q } '
    assert keep + nul in body, body


def test_the_ddl_body_has_no_apostrophe_or_question_mark():
    body = _ddl().split("LANGUAGE OBJECTSCRIPT", 1)[1]
    assert "'" not in body and "?" not in body
