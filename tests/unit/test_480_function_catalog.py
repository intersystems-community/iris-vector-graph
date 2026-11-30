"""4.8.0: every function name the translator accepts is implemented, with a documented example, or refused by name.

Two lists are derived from the code here, so they cannot drift:

* (a) the names the dispatch accepts, less those the catalog (`iris_vector_graph/cypher/function_catalog.py`) holds as
  implemented with a known answer: what is left must be refused by name with `UnsupportedFunction`, and nothing is
  accepted that the catalog does not account for;
* (b) the implemented functions, less those the functions reference (docs/CYPHER_FUNCTIONS.md) documents: none, and no
  function is documented that is not implemented.

The known answers are run on a database in tests/e2e/test_480_function_catalog_e2e.py.
"""

from __future__ import annotations

import ast as pyast
import re
from pathlib import Path

import pytest

from iris_vector_graph.cypher import translator as T
from iris_vector_graph.cypher.function_catalog import FIXTURE_SETUP, IMPLEMENTED, REFUSED, SECTIONS
from iris_vector_graph.cypher.function_catalog_doc import CORRECTED, DECISIONS, render_answer, render_doc
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "CYPHER_FUNCTIONS.md"

#: The function names of the openCypher and Neo4j manuals, and the names IVG added: candidates the dispatch is asked about
#: besides the ones in its own tables (a name the manual lists that IVG accepts by some path nobody wrote down).
MANUAL_NAMES = """
all any exists isempty none single char_length character_length coalesce elementid endnode head id last length nullif
properties randomuuid size startnode timestamp toboolean tobooleanornull tofloat tofloatornull tointeger tointegerornull
tostring tostringornull type valuetype avg collect count max min percentilecont percentiledisc stdev stdevp sum keys labels
nodes range reduce relationships reverse tail tobooleanlist tofloatlist tointegerlist tostringlist abs ceil floor isnan
isinfinite isfinite rand round sign sqrt e exp log log10 pi acos asin atan atan2 cos cot degrees haversin radians sin tan
btrim left ltrim normalize replace right rtrim split substring tolower toupper trim lower upper date datetime localdatetime
localtime time duration point distance withinbbox vector vector_dimension_count vector_distance vector_norm
vector_similarity cardinality filter extract tolist toset values stdevs approx_count_distinct shortestpath
allshortestpaths file linenumber
""".split()
_TEMPORAL = ("date", "datetime", "localdatetime", "time", "localtime", "duration")
_VARIANTS = ("between", "indays", "inmonths", "inseconds", "truncate", "fromepoch", "fromepochmillis", "realtime",
             "statement", "transaction")
NAMESPACED = [f"{b}.{v}" for b in _TEMPORAL for v in _VARIANTS] + ["ivg.vector_similarity", "ivg.vector_distance"]

#: Argument shapes a name is called with, in a query that binds `n`, `r`, `m` and the path `p`.
SHAPES = ["", "1", "'a'", "[1, 2]", "1, 2", "'a', 'b'", "1, 2, 3", "'a', 'b', 'c'", "n", "n.p", "n, [1.0]", "r", "p"]


def _scanned_names() -> set[str]:
    """Every lower-case name the translator compares a function name to."""
    tree = pyast.parse(Path(T.__file__).read_text())
    out: set[str] = set()

    class V(pyast.NodeVisitor):
        def visit_Compare(self, n):
            if isinstance(n.left, pyast.Name) and n.left.id in ("fn", "fname", "func", "func_name"):
                for c in n.comparators:
                    items = c.elts if isinstance(c, (pyast.Tuple, pyast.Set, pyast.List)) else [c]
                    out.update(e.value.lower() for e in items if isinstance(e, pyast.Constant) and isinstance(e.value, str))
            self.generic_visit(n)

    V().visit(tree)
    return out


def _is_accepted(name: str) -> bool:
    """The dispatch does not call `name` unknown, for some arguments (any other error, or none, counts as accepted)."""
    for shape in SHAPES:
        try:
            translate_to_sql(parse_query(f"MATCH p = (n)-[r]->(m) RETURN {name}({shape}) AS v"), {})
        except Exception as e:  # noqa: BLE001 -- the point is to classify what was raised
            if "UnknownFunction" in str(e):
                continue
        return True
    return False


@pytest.fixture(scope="module")
def accepted() -> set[str]:
    candidates = {n for n in set(T._PASSTHROUGH_FUNCTION_NAMES) | _scanned_names() | set(MANUAL_NAMES) | set(NAMESPACED)
                  if re.fullmatch(r"[a-z][a-z_0-9]*(\.[a-z][a-z_0-9]*)?", n)}
    return {n for n in candidates if _is_accepted(n)}


# --- (a) accepted names: implemented with a known answer, or refused by name ---------------------------------------


def test_480_every_accepted_name_is_implemented_in_the_catalog_or_refused(accepted):
    known = set(IMPLEMENTED) | set(REFUSED)
    assert not accepted - known, f"accepted, with no decision: {sorted(accepted - known)}"
    assert not known - accepted, f"decided, but not accepted by the dispatch: {sorted(known - accepted)}"


def test_480_no_name_is_both_implemented_and_refused():
    assert not set(IMPLEMENTED) & set(REFUSED)


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_480_a_refused_name_names_itself_and_says_it_is_not_supported(name):
    with pytest.raises(SyntaxError, match=rf"UnsupportedFunction: {name}\(\) is not supported by IVG: \w"):
        translate_to_sql(parse_query(f"RETURN {name}(1) AS r"), {})


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_480_a_refused_name_is_refused_for_every_argument_shape(name):
    for shape in ("", "1", "'a', 'b'", "[1, 2]", "{a: 1}"):
        with pytest.raises((SyntaxError, Exception), match=f"{name}\\(\\)"):
            translate_to_sql(parse_query(f"RETURN {name}({shape}) AS r"), {})


@pytest.mark.parametrize("name", sorted(IMPLEMENTED))
def test_480_an_implemented_example_translates_to_sql_that_names_no_missing_function(name):
    fn = IMPLEMENTED[name]
    r = translate_to_sql(parse_query(fn.example), {})
    sql = "\n".join(r.sql) if isinstance(r.sql, list) else r.sql
    # a bare call of a function nothing defines is what 4.7.2 sent to IRIS (SQLCODE -359)
    bare = re.compile(r"(?<![A-Za-z_.])(TOINTEGERLIST|TOFLOATLIST|TOBOOLEANLIST|TOSTRINGLIST|TOLIST|VALUETYPE|POINT|"
                      r"DISTANCE|NORMALIZE|VALUES|NODES|RELATIONSHIPS|BTRIM)\s*\(")
    assert not bare.search(sql), sql


@pytest.mark.parametrize("name", sorted(n for n, f in IMPLEMENTED.items() if f.null_example))
def test_480_a_null_example_translates_and_names_null(name):
    r = translate_to_sql(parse_query(IMPLEMENTED[name].null_example), {})
    sql = "\n".join(r.sql) if isinstance(r.sql, list) else r.sql
    assert "NULL" in sql.upper(), sql


# the forms of DECISIONS: a query for each, what it must do
_IMPLEMENTED_FORMS = {
    "toIntegerList(list)": "RETURN toIntegerList(['1', 'x']) AS r",
    "toFloatList(list)": "RETURN toFloatList(['1.5']) AS r",
    "toBooleanList(list)": "RETURN toBooleanList(['true']) AS r",
    "toStringList(list)": "RETURN toStringList([1]) AS r",
    "lTrim(s, char)": "RETURN lTrim('xab', 'x') AS r",
    "rTrim(s, char)": "RETURN rTrim('abx', 'x') AS r",
    "bTrim(s, char)": "RETURN bTrim('xabx', 'x') AS r",
}
_REFUSED_FORMS = {
    "toList(x)": ("RETURN toList(1) AS r", "UnsupportedFunction: tolist\\(\\) is not supported by IVG"),
    "valueType(x)": ("RETURN valueType(1) AS r", "UnsupportedFunction: valuetype\\(\\) is not supported by IVG"),
    "point(map)": ("RETURN point({x: 1, y: 2}) AS r", "UnsupportedFunction: point\\(\\) is not supported by IVG"),
    "distance(a, b)": ("RETURN distance(1, 2) AS r", "UnsupportedFunction: distance\\(\\) is not supported by IVG"),
    "normalize(s [, form])": ("RETURN normalize('a') AS r", "UnsupportedFunction: normalize\\(\\) is not supported by IVG"),
    "values(x)": ("RETURN values({a: 1}) AS r", "UnsupportedFunction: values\\(\\) is not supported by IVG"),
    "vector_distance(a, b) and vector_similarity(a, b), two vectors": (
        "RETURN vector_distance([1.0], [2.0]) AS r", "InvalidArgumentType: vector_distance\\(\\) takes a node and a query vector"),
    "vector_distance(n, v, metric) and vector_similarity(n, v, metric)": (
        "MATCH (n) RETURN vector_similarity(n, [1.0], 'COSINE') AS r",
        "InvalidArgumentType: vector_similarity\\(\\) takes a node and a query vector"),
    "nodes(x) and relationships(x) of what is not a path": (
        "RETURN relationships('a') AS r", "InvalidArgumentType: relationships\\(\\) takes a path"),
    "duration.realtime(), duration.statement(), duration.transaction()": (
        "RETURN duration.realtime() AS r", "UnknownFunction: Unknown function 'duration.realtime'"),
    "duration.truncate(unit, d)": (
        "RETURN duration.truncate('day', duration('P1D')) AS r", "UnknownFunction: Unknown function 'duration.truncate'"),
    "duration.fromEpoch(s, ns), duration.fromEpochMillis(ms)": (
        "RETURN duration.fromEpochMillis(1) AS r", "UnknownFunction: Unknown function 'duration.fromepochmillis'"),
}


def test_480_every_decision_has_a_check_and_the_check_agrees_with_it():
    forms = {f: d for f, d, _ in DECISIONS}
    assert set(forms) == set(_IMPLEMENTED_FORMS) | set(_REFUSED_FORMS)
    assert {f for f, d in forms.items() if d == "implemented"} == set(_IMPLEMENTED_FORMS)
    assert {f for f, d in forms.items() if d == "refused"} == set(_REFUSED_FORMS)


@pytest.mark.parametrize("form,query", sorted(_IMPLEMENTED_FORMS.items()))
def test_480_an_implemented_form_translates(form, query):
    r = translate_to_sql(parse_query(query), {})
    assert r.sql


@pytest.mark.parametrize("form", sorted(_REFUSED_FORMS))
def test_480_a_refused_form_is_a_named_error(form):
    query, message = _REFUSED_FORMS[form]
    with pytest.raises(SyntaxError, match=message):
        translate_to_sql(parse_query(query), {})


# --- (b) implemented functions: each documented, and the doc says nothing else -------------------------------------


@pytest.fixture(scope="module")
def doc() -> str:
    return DOC.read_text()


def _sections(doc: str) -> dict[str, str]:
    """`### signature` -> the text under it, up to the next heading."""
    parts = re.split(r"^(#{2,3} .*)$", doc, flags=re.M)
    out = {}
    for i in range(1, len(parts), 2):
        if parts[i].startswith("### "):
            out[parts[i][4:].strip().strip("`")] = parts[i + 1]
    return out


def test_480_the_doc_documents_every_implemented_function_and_nothing_else(doc):
    documented = set(_sections(doc))
    implemented = {f.signature for f in IMPLEMENTED.values()}
    assert not implemented - documented, f"implemented, not documented: {sorted(implemented - documented)}"
    assert not documented - implemented, f"documented, not implemented: {sorted(documented - implemented)}"


@pytest.mark.parametrize("name", sorted(IMPLEMENTED))
def test_480_each_documented_function_shows_its_example_its_exact_answer_and_its_null(doc, name):
    fn = IMPLEMENTED[name]
    text = _sections(doc)[fn.signature]
    assert f"```cypher\n{fn.example}\n```" in text, text
    assert f"Returns `{render_answer(fn.answer)}`." in text, text
    if fn.null_example:
        assert f"Null: `{fn.null_example}` returns `null`." in text, text
    if fn.note:
        assert fn.note.replace("\n", " ") in " ".join(text.split()), text


def test_480_the_doc_lists_the_sections_in_the_catalogs_order(doc):
    headings = re.findall(r"^## (.*)$", doc, flags=re.M)
    assert headings[1 : 1 + len(SECTIONS)] == [title for title, _ in SECTIONS]
    assert headings[-3:] == ["Names IVG does not implement", "What 4.7.2 accepted and nothing implemented",
                             "Answers corrected in 4.8.0"]


def test_480_the_doc_refusal_table_lists_every_refused_name_with_its_reason(doc):
    table = doc[doc.index("## Names IVG does not implement") : doc.index("## What 4.7.2 accepted")]
    rows = {m.group(1): " ".join(m.group(2).split()) for m in re.finditer(r"^\| `(\w+)`\s+\| (.*?)\s*\|$", table, flags=re.M)}
    assert set(rows) == {d.lower() for d in REFUSED}
    for name, why in REFUSED.items():
        assert rows[name] == " ".join(why.split())


def test_480_the_doc_decision_table_lists_every_decision(doc):
    table = doc[doc.index("## What 4.7.2 accepted") : doc.index("## Answers corrected")]
    rows = [tuple(c.strip() for c in line.strip("|").split("|")) for line in table.splitlines() if line.startswith("| `")]
    assert [(r[0].strip("`"), r[1]) for r in rows] == [(f, d) for f, d, _ in DECISIONS]


def test_480_the_doc_lists_the_corrected_answers(doc):
    for form, _ in CORRECTED:
        assert f"- `{form}`:" in doc


def test_480_the_doc_is_what_the_catalog_renders(doc):
    """Everything in the catalog's text is in the file, in order (the formatter may only move line breaks and pad tables)."""
    def squeeze(text):
        return re.sub(r"[\s|\-]+", " ", text)

    assert squeeze(doc) == squeeze(render_doc())


def test_480_the_fixture_the_doc_names_is_the_catalogs(doc):
    assert " ".join(FIXTURE_SETUP.split()) in " ".join(doc.replace("\n  -[", " -[").split())
