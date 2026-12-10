"""Spec 266: whether a stored value is text or an IRIS number is read one way, at any length.

`$ASCII($ListBuild(x), 2)` is the type byte of `$ListBuild(x)` only while the item's header is one byte: a string of
255+ bytes is written with a longer header ($Char(0) and its length), whose second byte is part of the length. So a
long string read as an integer or a $DOUBLE wherever that byte alone decided (a 451-character group key keyed as the
number 0 and merged with other texts: 253 family_b, parallel and 257's "a key of 400+ characters").

Two spellings replace it, each defined once (typed_kinds.TEXT_OS and LB_TYPE_OS, and as ObjectScript in
Graph.KG.Cypher.TypedCmp's IsText and LBType):

- text: `$ListBuild(x) = $ListBuild(x _ "")`, true for any string, of any length and either width, '' included, false
  for an integer, a decimal and a $DOUBLE (concatenation makes a number its text);
- the type: 1 for text, else the number's own type byte (4 to 9), which a number's short header always has.

Hot paths inline the spelling (a method call per row costs more than the test); each inline copy is the template's
text, so none can drift. The answers are tests/e2e (typed_values' long strings, test_266_group_fast_path_e2e).
"""

from __future__ import annotations

import re
from pathlib import Path

from iris_vector_graph import typed_kinds as tk

ROOT = Path(__file__).resolve().parents[2]
CLS = sorted((ROOT / "iris_src/src").rglob("*.cls"))
PY = sorted((ROOT / "iris_vector_graph").rglob("*.py"))
PROBE = re.compile(r"\$A(?:SCII)?\(\$L(?:ISTBUILD|B)\((?P<v>[^()]*)\), ?2\)", re.IGNORECASE)
#: a probe behind a guard of under 40 characters (4.8.0's CY_SORT_KEY, CY_JCMP, CY_JSON_TYPED, CY_IS_FLOAT and
#: SortKey.Key): a string that short has a one-byte header, so the byte is its type there; what the guard costs is a
#: long number's kind, 4.8.0's reading, which these keep
GUARD_40 = re.compile(r"\$Length\((?P<v>\w+)\) < 40\)? (?:\{ Set t = |&& \((?:\$ASCII\(\$LISTBUILD\(v\), 2\) > 3\) && \()?)$",
                      re.IGNORECASE)


#: 4.8.0 functions whose bodies FR-026 keeps (test_266_old_names_unchanged): CY_JSON_NUM's probe is behind a 39-character
#: guard; CY_TOSTRING, CY_ARITH and CY_VALUE_TYPE probe unguarded, 4.8.0's reading of a 255+ byte string as a number,
#: left to a release decision (a body change under a 4.8.0 name goes in IN_PLACE_266)
FR026_480 = ("CY_TOSTRING", "CY_ARITH", "CY_VALUE_TYPE", "CY_JSON_NUM")


def _function_of(text: str, at: int) -> str:
    prefix = "CREATE OR REPLACE FUNCTION Graph_KG."
    start = text.rfind(prefix, 0, at)
    return "" if start < 0 else text[start + len(prefix): text.index("(", start)]


def _texts():
    for p in CLS + PY:
        yield p, p.read_text(encoding="utf-8")


def test_the_two_templates():
    assert tk.TEXT_OS.format(v="x") == '($ListBuild(x) = $ListBuild(x _ ""))'
    assert tk.LB_TYPE_OS.format(v="x") == '$Select($ListBuild(x) = $ListBuild(x _ ""): 1, 1: $ASCII($ListBuild(x), 2))'


def test_the_objectscript_helpers_are_the_templates():
    text = (ROOT / "iris_src/src/Graph/KG/Cypher/TypedCmp.cls").read_text(encoding="utf-8")
    for name, tpl in (("IsText", tk.TEXT_OS), ("LBType", tk.LB_TYPE_OS)):
        body = text[text.index(f"ClassMethod {name}(pV As %RawString)"):]
        body = body[body.index("{") + 1: body.index("\n}\n")].strip()
        assert body == tpl.format(v="pV"), (name, body)


def test_no_type_byte_is_read_outside_the_type_template():
    """Every `$ASCII($ListBuild(v), 2)` left is LB_TYPE_OS's, behind its text test."""
    bad = []
    for p, text in _texts():
        for m in PROBE.finditer(text):
            v = m.group("v")
            # a template's own placeholder, in typed_kinds, or a generated line's doubled quotes (Gen.cls)
            ok = (p.name == "typed_kinds.py" and v == "{v}") or bool(GUARD_40.search(text[max(0, m.start() - 80):m.start()]))
            ok = ok or (p.name == "schema.py" and _function_of(text, m.start()) in FR026_480)
            for whole in (tk.LB_TYPE_OS.format(v=v), tk.LB_TYPE_OS.format(v=v).replace('""', '""""')):
                at = m.start() - whole.index("$ASCII(")
                ok = ok or text[at:at + len(whole)] == whole
            if not ok:
                line = text.count("\n", 0, m.start()) + 1
                bad.append(f"{p.relative_to(ROOT)}:{line}: {text[m.start() - 30:m.end()]}")
    assert not bad, "\n".join(bad)


def test_no_length_stands_in_for_the_type_test():
    """A length guard (`$Length(x) < N` before a type probe) changes the answer for a long number's text, and above 40
    misses strings of 255 to N-1 bytes: the text test needs none (4.8.0's 40-character guards stay, GUARD_40)."""
    bad = []
    for p, text in _texts():
        for m in re.finditer(r"\$Length\((\w+)\) < (\d+)\b", text):
            near = text[m.end(): m.end() + 200].lower()
            if m.group(2) != "40" and "$listbuild(" + m.group(1).lower() in near:
                line = text.count("\n", 0, m.start()) + 1
                bad.append(f"{p.relative_to(ROOT)}:{line}: {text[m.start():m.end() + 60]}")
    assert not bad, "\n".join(bad)
