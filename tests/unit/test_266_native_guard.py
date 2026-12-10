"""The native executor's node guard is the row readers' (spec 266): Exec and Gen look a node value's marker up for the
text `typed_kinds.node_guard` admits, the float part spelled exactly as `typed_kinds.node_float_guard_os` writes it
for CY_TYPED_ID, CY_SORT_ID, CY_PROPS_MAP_T and TypedProps.GetT, so a ledger float stored as FloatText with marker F
reads as a float on the native path too.

`node_float_guard_os` arrives with the US4 ledger branch. Until that merges, `FLOAT_GUARD` is its text, and once it is
in, the last test holds the two equal, so there is one definition.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds

ROOT = Path(__file__).resolve().parents[2]
EXEC = ROOT / "iris_src/src/Graph/KG/Cypher/Exec.cls"
GEN = ROOT / "iris_src/src/Graph/KG/Cypher/Gen.cls"


def FLOAT_GUARD(var: str) -> str:  # noqa: N802  (stands for typed_kinds.node_float_guard_os)
    """FloatText's shape for string text `var`: nan, inf, -inf, or a digit after an optional - with a . or an e."""
    return (f'((({var} = "nan") || ({var} = "inf") || ({var} = "-inf") || '
            f'(($Find("0123456789", $Extract({var}, 1 + ($Extract({var}) = "-"))) > 1) && '
            f'($Find({var}, ".") + $Find({var}, "e")))) && ($ListBuild({var}) = $ListBuild({var} _ "")))')


def _guard(var: str) -> str:
    """The node guard for `var` as Exec spells it: node_guard's texts and prefixes, then the FloatText part."""
    return (f'({var} = "") || ({var} = $Char(0)) || ("[{{"_$Char(1) [ $Extract({var})) || ({var} = "true") || '
            f'({var} = "false") || {FLOAT_GUARD(var)}')


def CASE_GUARD(var: str) -> str:  # noqa: N802  (stands for typed_kinds.node_guard_case_os)
    return typed_kinds.node_guard_case_os(var)


def test_every_exec_marker_lookup_sits_behind_the_node_guard():
    """The executor spells node_guard as one $Case on the value's first character (typed_kinds.node_guard_case_os):
    a value whose first character no marked text starts with is decided in one comparison, where the chain of
    alternatives made twelve (SC-005, native_return)."""
    text = EXEC.read_text()
    reads = text.count("..Typed(")
    assert reads == 5, reads  # Project, OrderKey, KeyValues, ScanGroups, TypedVal (a typed plan's comparisons)
    assert text.count(CASE_GUARD("tVal")) == reads
    assert text.count(_guard("tVal")) == 0


def test_gen_spells_the_same_guard_in_the_code_it_writes():
    assert GEN.read_text().count(CASE_GUARD("tv").replace('"', '""')) == 1


def test_gens_postconditional_guard_is_one_parenthesized_expression():
    """A postconditional ends at its first space outside parentheses: `Set:(a) || (b) x = 1` did not compile, and every
    compiled walk with a grouping key fell back to the interpreter on a typed namespace (#1011 Invalid name '||')."""
    assert GEN.read_text().count("Set:(" + CASE_GUARD("tv").replace('"', '""') + ") tv = ..Typed(") == 1


#: text the guard must judge: every marked text and prefix, the float words, FloatText shapes, near misses
_PROBES = ["", "\x00", "\x00x", "\x01", "\x01S", "[", "[1, 2]", "{", '{"a": 1}', "true", "false", "truex", "True", "t",
           "f", "fals", "nan", "NaN", "nanx", "n", "name_1", "inf", "infx", "i", "-inf", "-infx", "-", "-1", "-1.5",
           "-1e5", "-x.5", "-.5", "0.95", "1e20", "1E20", "1", "30", ".95", "1.", "9e", "e1", "a.b", "x", "0", "-0.0",
           "P1D", " 1.5", "1.5 ", "\x02", "]", "}", "abc.def"]


def test_the_case_spelling_admits_exactly_what_node_guard_admits():
    """typed_kinds.node_guard_case's twin of the $Case spelling agrees with node_guard on every probe (string text:
    an IRIS number's bytes, which neither admits, are the last part of each spelling's float test)."""
    # '' too, as the chain spelling admits it: Props.Get answers a stored $Char(0) as ''
    wrong = [p for p in _PROBES if typed_kinds.node_guard_case(p) != (typed_kinds.node_guard(p) or p == "")]
    assert wrong == []
    assert not typed_kinds.node_guard_case(1.5) and not typed_kinds.node_guard_case(-2)


def test_the_case_spelling_is_built_from_the_twins_table():
    text = CASE_GUARD("v")
    assert text.startswith("$Case($Extract(v), ")
    for first, cond in typed_kinds.NODE_GUARD_FIRST:
        assert typed_kinds._guard_case_label(first) + ": " in text, first
    assert typed_kinds.node_float_guard_os("v") not in text  # its own spelling, held equal by the probes above


#: Graph.KG.Cypher.TypedCmp.SortKey's rule for an unmarked stored value (tag "v"), which the executor's typed OrderKey
#: and EmitGroups spell inline (one call per key, as the untyped key costs): change both. Text spelling a number is a
#: string at any magnitude: $IsValidNum is 0 past IRIS's range (a 259-digit text), so typed_kinds.NUM_TEXT_OS's pattern
#: says it too (it keyed as a local time, "j", and sorted before every string)
TYPED_V_RULE = ('Quit:(pK="v")&&($ListBuild(pV) = $ListBuild(pV _ ""))&&($IsValidNum(pV)||(pV="NaN")||'
                + typed_kinds.NUM_TEXT_OS.format(v="pV") + ') "l"_pV')


def _typed_key(var: str) -> str:
    return (f'$Select({var} = "": "z", $Extract({var}) = "[": ##class(Graph.KG.Cypher.TypedCmp).SortKey({var}, "v"), '
            f'($ListBuild({var}) = $ListBuild({var} _ "")) && ($IsValidNum({var}) || ({var} = "NaN") || '
            + typed_kinds.NUM_TEXT_OS.format(v=var) + f'): "l" _ {var}, '
            f'1: ##class(Graph.KG.Cypher.SortKey).Key({var}, "x"))')


def test_the_typed_unmarked_sort_key_is_typedcmps_rule_in_one_call():
    """native_order_limit cost 19.5% over 4.8.0's (SC-005, perf-d) when every row's key went through TypedCmp.SortKey
    and then SortKey.Key: two calls where the untyped key makes one."""
    cmp_text = (ROOT / "iris_src/src/Graph/KG/Cypher/TypedCmp.cls").read_text()
    assert TYPED_V_RULE in cmp_text
    assert cmp_text.index(TYPED_V_RULE) > cmp_text.index('Quit:(pV="")||(pK="Z") "z"')
    text = EXEC.read_text()
    assert text.count(_typed_key("tVal")) == 1  # OrderKey
    assert text.count(_typed_key("tKV")) == 1  # EmitGroups
    assert 'TypedCmp).SortKey(tKV, "v")' not in text.replace(_typed_key("tKV"), "")
    assert 'TypedCmp).SortKey($Select(tVal = "": $Char(0), 1: tVal), "v")' not in text


def test_the_guard_admits_what_node_guard_admits():
    texts = set(typed_kinds.NODE_MARKED_TEXTS) | {"", "\x00"}
    prefixes = set(typed_kinds.NODE_MARKED_PREFIXES)
    spelled = _guard("v")
    for t in texts - {"\x00", ""}:
        assert f'(v = "{t}")' in spelled, t
    assert '(v = "")' in spelled and "(v = $Char(0))" in spelled
    assert prefixes == {"[", "{", "\x01"} and '("[{"_$Char(1) [ $Extract(v))' in spelled


def test_one_definition_of_the_float_guard_once_the_ledger_branch_is_in():
    shared = getattr(typed_kinds, "node_float_guard_os", None)
    if shared is None:
        assert not hasattr(typed_kinds, "node_float_text"), "the ledger branch is in: node_float_guard_os is missing"
        return
    for var in ("tVal", "tv", "v"):
        assert shared(var) == FLOAT_GUARD(var)


def test_gens_grouped_key_reads_a_stored_empty_string_as_empty_string():
    """The data slot holds a stored '' as $Char(0); Props.Get answers it as '', so the compiled grouped key maps it
    before the guard, or '' groups under $Char(0) on the compiled plan and under '' on the interpreted one (FR-017)."""
    text = GEN.read_text()
    mapped = 'tf = 1 Set:tv=$Char(0) tv = """" Set:(' + CASE_GUARD("tv").replace('"', '""') + ") tv = ..Typed("
    assert text.count(mapped) == 1


def test_a_typed_distinct_keys_each_row_by_its_values():
    """RETURN DISTINCT on a typed plan: 1, 1.0 and a ledger float's "1.0" are one value (openCypher's equivalence,
    tests/fixtures/cypher_compare.equivalent), and NaN is one; the row's JSON text told them apart (SC-002 distinct
    cells). Each value's key is TypedCmp.SortKey's DISTINCT key (kind "d": the sort key, which encodes a number by its
    value, with a time's spelling kept), the key SQL's typed DISTINCT groups by, and a string '' the empty string's."""
    text = EXEC.read_text()
    seen = text[text.index("ClassMethod Seen("):]
    seen = seen[: seen.index("\n}\n")]
    assert 'Set tKey = $Select($Get(pQ("typed")): ..DistinctKey(pJSON), 1: pJSON)' in seen
    assert "pJSON" not in seen.split("Set tKey", 1)[1].replace("..DistinctKey(pJSON), 1: pJSON)", "")
    key = text[text.index("ClassMethod DistinctKey("):]
    key = key[: key.index("\n}\n")]
    assert '##class(Graph.KG.Cypher.TypedCmp).SortKey(tE, "d")' in key and '"l"' in key
    assert '"v")' not in key


def test_a_typed_distinct_keys_a_json_number_as_a_number_and_a_json_string_as_text():
    """%GetNext hands a JSON number back as text, so the int 1 keyed as the string "1" ("l1") and the two rows were one
    (SC-002 node-distinct-native str_1; 4.8.0's native DISTINCT keeps them apart): a number's key is its value's."""
    key = _method(EXEC.read_text(), "DistinctKey")
    assert 'tT = "number": ##class(Graph.KG.Cypher.TypedCmp).SortKey(+tE, "d")' in key


def _method(text: str, name: str) -> str:
    body = text[text.index(f"ClassMethod {name}("):]
    return body[: body.index("\n}\n")]


def _top_level_args(call: str) -> list:
    """The arguments of the call `call` starts with (`$Select(` ...), split at its own commas."""
    depth, out, cur, quoted = 0, [], "", False
    for ch in call[call.index("(") + 1:]:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            if depth == 0:
                out.append(cur)
                return out
            depth -= 1
        elif not quoted and ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += ch
    raise AssertionError("unbalanced")


@pytest.mark.parametrize("method, var", [("OrderKey", "tVal"), ("EmitGroups", "tKV")])
def test_a_typed_sort_key_costs_one_call_per_value(method, var):
    """Budget (SC-005): a typed plan's key for an unmarked value is one class call, as the untyped key is; only a
    list's text (a NaN inside it, TypedCmp's own parse) takes TypedCmp.SortKey. perf-d measured a second call at +19.5%
    on native_order_limit; this fails before a benchmark has to."""
    body = _method(EXEC.read_text(), method)
    start = body.index(f'$Select({var} = "": "z"')
    for alt in _top_level_args(body[start:]):
        cond, _, value = alt.partition(": ")
        calls = value.count("##class(") + value.count("..")
        assert calls <= 1, (method, alt)
        if "TypedCmp" in value:
            assert cond.strip() == f'$Extract({var}) = "["', (method, alt)
    if method == "OrderKey":
        # the whole method, per matched row: Props.Get, then the guarded Typed (a marker lookup) or the key; the fast
        # path's key is its own Quit's (perf-g C1b), so SortKey.Key(tVal, "x") is written twice and called once
        assert body.count("##class(") + body.count("..") <= 8, body


def test_a_typed_group_is_found_by_its_values_distinct_keys():
    """A typed plan's aggregate groups by value, as SQL's typed GROUP BY does (CY_SORT_T(x, 'd')): a key list not met
    before joins the group of an equal one (NewGroup, by GroupKey: each value's TypedCmp.SortKey kind "d"), so 1 and
    1.0 are one group and 'true' and true two. Every new group another key list can equal, interpreted (GroupOf) or
    compiled (Gen), is NewGroup's; an untyped plan's, and one plain text's, is made inline (test_266_group_fast_path)."""
    text = EXEC.read_text()
    group_of = _method(text, "GroupOf")
    # short values, a JSON that fits a subscript, and a longer JSON (the "grpl" chain)
    assert group_of.count("..NewGroup(.pQ, tVals)") == 3
    assert group_of.count('$Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", tG) = $Char(1)_tVals') == 1
    new = _method(text, "NewGroup")
    assert 'Set tTyped = $Get(pQ("typed"))' in new and "If tTyped {" in new and "..GroupKey(.pQ, pVals)" in new
    key = _method(text, "GroupKey")
    assert '##class(Graph.KG.Cypher.TypedCmp).SortKey(tV, "d")' in key and "$ListData(pVals, tJ)" in key
    gen = GEN.read_text()
    assert gen.count("..NewGroup(.pQ, kv)") == 1 and gen.count('Set g = $Increment(^||IVG.CypherRun(""g""))') == 1


def test_a_typed_groups_sort_key_reads_a_found_empty_string_as_the_empty_string():
    """KeyValue (and KeyFound) answers "" for a missing key and for a found '' alike; on a typed plan EmitGroups keys a found '' as
    the empty string ($Char(0), "l"), not as null ("z", last): since Gen's grouped key reads a stored '' as ''
    (72a6ca42) the compiled walk sorted the '' group after every value (round11, FR017 hop_group_order sync)."""
    text = EXEC.read_text()
    kv = _method(text, "KeyFound")
    assert "Output pFound" in kv and kv.count("Set pFound = 0") == 2
    assert "Quit ..KeyFound(.pQ, pStored, pI, .pKeys)" in _method(text, "KeyValue")
    emit = _method(text, "EmitGroups")
    assert "Set tKV = ..KeyFound(.pQ, tKeyJSON, tI, .tKeys, .tF)" in emit
    set_at = emit.index('Set:$Get(pQ("typed"))&&tF&&(tKV="") tKV = $Char(0)')
    assert set_at < emit.index("Set tSub(tJ) = $Select($Extract(tKV) = $Char(1)")


def test_number_text_is_an_iris_pattern_of_a_number_at_any_length():
    """NUM_TEXT_OS: an optional sign, digits with an optional fraction (or a fraction alone), an optional exponent; no
    space, no other character. Its answers on IRIS are tests/e2e/test_266_group_fast_path_e2e's ORDER BY cases."""
    assert typed_kinds.NUM_TEXT_OS.format(v="x") == ('(x?.1(1"-",1"+")1(1.N.1(1".".N),1"."1.N)'
                                                     '.1(1(1"E",1"e").1(1"+",1"-")1.N))')
