"""Spec 266 SC-005: a typed plan's new group pays for its typed key only when another key list can equal it.

perf-e (d7cac64a against 4.8.0, 100k nodes): native_scan_group +36.5% and native_hop_group +34.6%, 4.3 and 5.0 us
per new group, from NewGroup's GroupKey (TypedCmp.SortKey kind "d" per value: its checks, then SortKey.Key's JSON,
duration, date and time cascade for plain text) and the "grpd" chain ($ZCRC, $Order, two Sets). Those shapes make
almost one group a row (55% of the values are unique names).

Plain text, an unmarked string whose typed key is "l" and its text (it starts with none of $Char(1), a digit, "-", "+",
".", " ", "P", "[" or "{", and is none of 'true', 'false', 'NaN'), can equal no other key list but its marked-S twin,
so a key list of plain text takes 4.8.0's path: no key, no registry. Unmarked text that spells a number ("84") is
not plain: it goes the typed way, where its key says what it is. A number keys by NumKey (an int and a whole $DOUBLE
below 1E15 as the integer, 0 and -0.0 as one) without TypedCmp's preamble, and the registry is one subscript lookup.
A typed key list of strings only (a marked-S string) also finds and claims its plain twin's group. The answers are
tests/e2e/test_266_group_fast_path_e2e.py's.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXEC = ROOT / "iris_src/src/Graph/KG/Cypher/Exec.cls"


def _method(text: str, name: str) -> str:
    body = text[text.index(f"ClassMethod {name}("):]
    return body[: body.index("\n}\n")]


def test_a_plain_key_list_takes_4_8_0s_path_before_any_typed_key():
    new = _method(EXEC.read_text(), "NewGroup")
    assert "..Plain(pVals)" in new
    assert new.index("..Plain(pVals)") < new.index("..GroupKey(")


def test_budget_the_plain_test_calls_nothing():
    """Per new group, plain text costs one pass over its values: no method call, no global."""
    plain = _method(EXEC.read_text(), "Plain")
    assert "##class(" not in plain and ".." not in plain.replace("...", "") and "^" not in plain


def test_plain_text_excludes_every_spelling_that_keys_as_another_kind():
    plain = _method(EXEC.read_text(), "Plain")
    # a value IRIS holds as a number, and text a reader reads as a number, a time, a duration, a list, a map, a node
    assert "'($ListBuild(tV) = $ListBuild(tV _ \"\"))" in plain
    assert '$Char(1)_"0123456789-+. P[{"' in plain
    assert '(tV = "true") || (tV = "false") || (tV = "NaN")' in plain
    assert "'$ListData(pVals, tJ)" in plain and '(tV = "")' in plain


def test_a_number_keys_by_numkey_without_typedcmps_preamble():
    text = EXEC.read_text()
    key = _method(text, "GroupKey")
    assert "..NumKey(tV)" in key
    num = _method(text, "NumKey")
    assert 'Quit:pN=0 "i0"' in num
    assert '($ZAbs(pN) < 1E15) && (pN = (pN \\ 1))' in num and '"i"_(pN \\ 1)' in num
    assert '##class(Graph.KG.Cypher.SortKey).Key(pN, "number")' in num


def test_the_registry_is_one_subscript_for_a_short_key():
    new = _method(EXEC.read_text(), "NewGroup")
    assert '$Get(^||IVG.CypherRun("grpd", tDK))' in new
    assert 'Set:tTyped ^||IVG.CypherRun("grpd", tDK) = tG' in new or '^||IVG.CypherRun("grpd", tDK) = tG' in new


def test_a_typed_key_of_strings_finds_and_claims_its_plain_twins_group():
    new = _method(EXEC.read_text(), "NewGroup")
    assert '$Get(^||IVG.CypherRun("grpv", tTwin))' in new
    assert '^||IVG.CypherRun("grpv", tTwin) = tG' in new


def test_a_plain_value_keys_as_its_text_without_the_call():
    """Export keys each typed group by GroupKey in every worker: plain text keys as "l" and the text, which TypedCmp's
    kind "d" answers for it, without the call."""
    key = _method(EXEC.read_text(), "GroupKey")
    branch = key[key.index('$ListBuild("l"_tV)') - 400: key.index('$ListBuild("l"_tV)')]
    assert '\'($Char(1)_"0123456789-+. P[{"[$Extract(tV))' in branch
    assert '(tV \'= "true") && (tV \'= "false") && (tV \'= "NaN")' in branch


def test_order_key_takes_4_8_0s_key_for_a_number_and_plain_text():
    """perf-e: native_order_limit +8.5% and native_hop_order +5.3%, about 0.26 us a row of OrderKey's typed work (the
    node guard's $Case, the typed $Select) for values whose key is 4.8.0's anyway. An IRIS number, and text starting
    with a character no marked text, number, time, NaN or 'true'/'false'/'nan'/'inf' starts with, go straight to
    SortKey.Key(x), 4.8.0's call; the typed work sits behind the test."""
    body = _method(EXEC.read_text(), "OrderKey")
    # the fast test is the first Quit's condition (test_budget_order_keys_fast_path_is_4_8_0s_line_count)
    assert body.rstrip().endswith('Quit ##class(Graph.KG.Cypher.SortKey).Key(tVal, "x")')


#: whether key k fits a ^|| subscript (511 encoded bytes): measured on IRIS 2026.3, a character from $Char(0) to 31
#: costs 2 bytes and any other 1 (505 of $Char(1025) fit, 250 of $Char(1)); a $List key holds such bytes in its headers,
#: and a 16-bit text's $List is its bytes, half of them control characters (130 Cyrillic letters overflowed)
FITS = '(($Length({k}) < 250) || (((2 * $Length({k})) - $Length($ZStrip({k}, "*C"))) < 480))'


def test_a_key_goes_in_a_subscript_only_when_it_fits():
    """A 132-character 16-bit text's group key overflowed GroupOf's "grpv" subscript (<SUBSCRIPT>, the plan fell back
    to SQL; 4.8.0 too), and DISTINCT's "seen" had no length test at all."""
    text = EXEC.read_text()
    group_of, new, seen = _method(text, "GroupOf"), _method(text, "NewGroup"), _method(text, "Seen")
    assert "tShort = " + FITS.format(k="tVals") in group_of
    assert "tShort = " + FITS.format(k="tDK") in new
    assert "Set tTwin = $Select(tShort: ..TwinVals(tDK), 1: \"\")" in new
    assert "tShort = " + FITS.format(k="tKey") in seen
    gen = (ROOT / "iris_src/src/Graph/KG/Cypher/Gen.cls").read_text()
    assert '"If ' + FITS.format(k="kv").replace('"', '""') + ' {"' in gen


#: GroupOf's (and Gen's) test that a new group's one key is plain text (Plain's rule, inline: typed_kinds.PLAIN_TEXT_OS)
ONE_PLAIN = "(($ListLength({kv}) = 1) && $ListData({kv}, 1) && {plain})"
INLINE_NEW = '$Increment(^||IVG.CypherRun("g")), ^||IVG.CypherRun("g", {g}) = $Char(1)_{kv}'


def test_the_inline_plain_test_is_plains_rule():
    from iris_vector_graph.typed_kinds import PLAIN_TEXT_OS, TEXT_OS

    plain = PLAIN_TEXT_OS.format(v="tV")
    assert plain == ('((tV \'= "") && ' + TEXT_OS.format(v="tV") + ' && \'($Char(1)_"0123456789-+. P[{"[$Extract(tV))'
                     ' && (tV \'= "true") && (tV \'= "false") && (tV \'= "NaN"))')
    body = _method(EXEC.read_text(), "Plain")
    for part in ("(tV = \"\")", "'" + TEXT_OS.format(v="tV"), '($Char(1)_"0123456789-+. P[{"[$Extract(tV))',
                 '(tV = "true") || (tV = "false") || (tV = "NaN")'):
        assert part in body, part


def test_budget_a_group_no_other_key_list_can_equal_is_made_without_a_call():
    """perf-g step C1 (profile 2026-12-10, scan_group: NewGroup +0.159 s of a 0.221 s gap, 86k new groups): an untyped
    plan's new group, and a typed plan's of one plain text, is made where it is found, as 4.8.0 made every group, with
    no method call and no typed key; any other new group is NewGroup's (which tests a longer key list by Plain)."""
    from iris_vector_graph.typed_kinds import PLAIN_TEXT_OS

    group_of = _method(EXEC.read_text(), "GroupOf")
    one = ONE_PLAIN.format(kv="tVals", plain=PLAIN_TEXT_OS.format(v="$List(tVals, 1)"))
    guard = "If $Get(pQ(\"typed\")) && '" + one + " {"
    assert guard in group_of
    at = group_of.index(guard)
    branch = group_of[at: group_of.index('Set ^||IVG.CypherRun("grpv", tVals) = tG', at)]
    assert "Set tG = ..NewGroup(.pQ, tVals)" in branch
    inline = branch[branch.index("} Else {"):]
    assert "Set tG = " + INLINE_NEW.format(g="tG", kv="tVals") in inline
    assert ".." not in inline and "##class(" not in inline
    gen = (ROOT / "iris_src/src/Graph/KG/Cypher/Gen.cls").read_text()
    one_kv = ONE_PLAIN.format(kv="kv", plain=PLAIN_TEXT_OS.format(v="$List(kv, 1)"))
    line = ("If g = \"\" { If $Get(pQ(\"typed\")) && '" + one_kv + " { Set g = ..NewGroup(.pQ, kv) } Else { Set g = "
            + INLINE_NEW.format(g="g", kv="kv") + ' } Set ^||IVG.CypherRun("grpv", kv) = g }')
    assert '"' + line.replace('"', '""') + '"' in gen


def test_budget_order_keys_fast_path_is_4_8_0s_line_count():
    """perf-g step C1b (profile 2026-12-10, order_limit: OrderKey 9 lines a row against 4.8.0's 4): the fast test is the
    Quit's own condition, so a number or plain text runs 4.8.0's four lines."""
    body = _method(EXEC.read_text(), "OrderKey")
    fast = ('Quit:(tFound && (\'($ListBuild(tVal) = $ListBuild(tVal _ "")) || ((tVal \'= "") && '
            '\'($Char(0, 1)_"[{-+. 0123456789tfniN"[$Extract(tVal))))) ##class(Graph.KG.Cypher.SortKey).Key(tVal, "x")')
    assert fast in body and "tFast" not in body
    lines = [ln.strip() for ln in body.splitlines()[2:] if ln.strip() and not ln.strip().startswith("//")]
    assert lines.index(fast) == 3, lines[:5]
    assert body.index(fast) < body.index("$Case($Extract(tVal)")
