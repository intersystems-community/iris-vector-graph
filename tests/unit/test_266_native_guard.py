"""The native executor's node guard is the row readers' (spec 266): Exec and Gen look a node value's marker up for the
text `typed_kinds.node_guard` admits, the float part spelled exactly as `typed_kinds.node_float_guard_os` writes it
for CY_TYPED_ID, CY_SORT_ID, CY_PROPS_MAP_T and TypedProps.GetT, so a ledger float stored as FloatText with marker F
reads as a float on the native path too.

`node_float_guard_os` arrives with the US4 ledger branch. Until that merges, `FLOAT_GUARD` is its text, and once it is
in, the last test holds the two equal, so there is one definition.
"""

from __future__ import annotations

from pathlib import Path

from iris_vector_graph import typed_kinds

ROOT = Path(__file__).resolve().parents[2]
EXEC = ROOT / "iris_src/src/Graph/KG/Cypher/Exec.cls"
GEN = ROOT / "iris_src/src/Graph/KG/Cypher/Gen.cls"


def FLOAT_GUARD(var: str) -> str:  # noqa: N802  (stands for typed_kinds.node_float_guard_os)
    """FloatText's shape for string text `var`: nan, inf, -inf, or a digit after an optional - with a . or an e."""
    return (f'((({var} = "nan") || ({var} = "inf") || ({var} = "-inf") || '
            f'(($Find("0123456789", $Extract({var}, 1 + ($Extract({var}) = "-"))) > 1) && '
            f'($Find({var}, ".") + $Find({var}, "e")))) && ($ASCII($ListBuild({var}), 2) < 3))')


def _guard(var: str) -> str:
    """The node guard for `var` as Exec spells it: node_guard's texts and prefixes, then the FloatText part."""
    return (f'({var} = "") || ({var} = $Char(0)) || ("[{{"_$Char(1) [ $Extract({var})) || ({var} = "true") || '
            f'({var} = "false") || {FLOAT_GUARD(var)}')


def test_every_exec_marker_lookup_sits_behind_the_node_guard():
    text = EXEC.read_text()
    reads = text.count("..Typed(")
    assert reads == 5, reads  # Project, OrderKey, KeyValues, ScanGroups, TypedVal (a typed plan's comparisons)
    assert text.count(_guard("tVal")) == reads


def test_gen_spells_the_same_guard_in_the_code_it_writes():
    assert GEN.read_text().count(_guard("tv").replace('"', '""')) == 1


def test_gens_postconditional_guard_is_one_parenthesized_expression():
    """A postconditional ends at its first space outside parentheses: `Set:(a) || (b) x = 1` did not compile, and every
    compiled walk with a grouping key fell back to the interpreter on a typed namespace (#1011 Invalid name '||')."""
    assert GEN.read_text().count("Set:(" + _guard("tv").replace('"', '""') + ") tv = ..Typed(") == 1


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
    mapped = 'tf = 1 Set:tv=$Char(0) tv = """" Set:(' + _guard("tv").replace('"', '""') + ") tv = ..Typed("
    assert text.count(mapped) == 1
