"""Spec 266 T012b (contracts/storage.md "Every reader has a twin or an exemption"): in a typed namespace no 4.8.0
reader reads a stored property or qualifier leaf except behind the read guard, and no IVG delete skips the triggers.

The translator reads a stored value through a typed twin behind the guard of ``iris_vector_graph.typed_kinds`` and
through the 4.8.0 function otherwise (data-model.md "The read guard")::

    CASE WHEN <typed_kinds.rel_guard_sql("e2.qualifiers", "p")> THEN CY_RPROP_T(...) ELSE CY_REL_PROP(...) END

or through a twin alone (``CY_TYPED_ID(p2.%ID)``, ``CY_SORT_ID(p2.%ID)``, ``CY_PROPS_MAP_T``), with no guard.

Any other call of a 4.8.0 reader (the contract's "twin" column) over a stored leaf is a typed read that a 4.8.0 body
answers. The queries translated are every openCypher TCK query (when vendor/opencypher is checked out), the Cypher
queries the T010 SC-001 matrix's readers and writers send, and the SC-002 filter matrix's queries. A call over an id,
a WITH stage column or a computed value is not a stored leaf here; the T010 matrix checks those answers on IRIS.

The delete check reads every SQL text in ``iris_vector_graph/`` and every ``.cls`` under ``iris_src/src/``: the
marker triggers of contracts/storage.md kill a deleted row's markers, so a ``DELETE %NOTRIGGER`` would leave them.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

REPO = Path(__file__).resolve().parents[2]
TCK = REPO / "tests" / "tck" / "features"

#: contracts/storage.md, the 4.8.0 readers of the "twin" column (CY_JSON_TYPED and CY_JSON_NUM are exempt there). The
#: contract's IVGJSONVALUE is the 4.5.x name of the qualifier reader 4.8.0 creates as Graph_KG.JSON_VALUE
#: (legacy_manifest.py): both names are listed, over a qualifier leaf only.
OLD_READERS = ("CY_TYPED", "CY_PROPS_MAP", "CY_REL_PROP", "CY_JSON_TYPE", "IVGJSONVALUE", "JSON_VALUE",
               "CY_RETYPE_MAP", "CY_SORT_KEY", "CY_JCMP", "CY_CMP", "CY_VALUE_TYPE", "CY_LIST_ELEM",
               "CY_JSON_LISTMAP", "CY_TOSTRING", "CY_REL_TOSTRING", "CY_STR_SIZE", "CY_ARITH")
#: read a qualifier leaf only: over a node value (`val`) these are JSON helpers, not 4.8.0 readers of a stored kind
QUALIFIER_ONLY = ("IVGJSONVALUE", "JSON_VALUE")
EXEMPT = ("CY_JSON_TYPED", "CY_JSON_NUM")
_CALL = re.compile(r"(?<![\w.])(?:[\w%]+\.)?(" + "|".join(OLD_READERS) + r")\(")
_LEAF = re.compile(r"(?:\w+\.)?(val|qualifiers)")
_SUBQUERY_VAL = re.compile(r"\(\s*SELECT\s+(?:%EXACT\()?(?:\w+\.)?val\)?\s+FROM\s+[\w.]*rdf_props\b", re.I)
_JSON_OVER_QUALS = re.compile(r"(?:[\w%]+\.)?(?:IVGJSONVALUE|JSON_VALUE)\(\s*(\w+\.qualifiers)\s*,\s*'\$\.(\w+)'")
_QUALS_NULL = re.compile(r"CASE WHEN (\w+\.qualifiers) IS NULL THEN NULL ELSE (.*) END$", re.S)
_PROPS_TABLE = re.compile(r"'[\w.]*rdf_props'")


class OldReaderOnStoredLeaf(AssertionError):
    """A 4.8.0 reader reads a stored leaf outside the read guard in a typed namespace's SQL."""


class TypedReadsMissing(AssertionError):
    """The translator has no typed-read switch in this checkout (spec 266 T017)."""


# ------------------------------------------------------------------------------------------------- the SQL scan


def _args(sql: str, open_paren: int) -> Tuple[str, int]:
    """The text between the parenthesis at `open_paren` and its match, and the index after the match."""
    depth, quote = 0, False
    for j in range(open_paren, len(sql)):
        ch = sql[j]
        if ch == "'":
            quote = not quote
        elif quote:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return sql[open_paren + 1: j], j + 1
    return sql[open_paren + 1:], len(sql)


def _split_top(args: str) -> List[str]:
    out, depth, quote, start = [], 0, False, 0
    for j, ch in enumerate(args):
        if ch == "'":
            quote = not quote
        elif quote:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append(args[start:j].strip())
            start = j + 1
    out.append(args[start:].strip())
    return out


def _strip_exact(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith("%EXACT(") and expr.endswith(")") and _args(expr, len("%EXACT"))[1] == len(expr):
        expr = expr[len("%EXACT("):-1].strip()
    return expr


def stored_leaf(name: str, args: str) -> Optional[Tuple[str, Optional[str]]]:
    """``(column, qualifier key or None)`` when call `name(args)` reads a stored leaf directly; None otherwise."""
    parts = _split_top(args)
    if name == "CY_PROPS_MAP":
        return ("rdf_props", None) if any(_PROPS_TABLE.fullmatch(p) for p in parts) else None
    for i, part in enumerate(parts):
        expr = _strip_exact(part)
        wrapped = _QUALS_NULL.match(expr)
        if wrapped:
            expr = _strip_exact(wrapped.group(2))
        m = _LEAF.fullmatch(expr)
        if m:
            if name in QUALIFIER_ONLY and m.group(1) != "qualifiers":
                return None
            key = None
            if m.group(1) == "qualifiers" and i + 1 < len(parts):
                k = re.fullmatch(r"'\$\.(\w+)'", parts[i + 1])
                key = k.group(1) if k else None
            return expr, key
        j = _JSON_OVER_QUALS.match(expr)
        if j and _args(expr, expr.index("("))[1] == len(expr):  # the whole argument is the JSON read
            return j.group(1), j.group(2)
        if _SUBQUERY_VAL.match(expr):
            return "val", None
    return None


def _guards(column: str, key: Optional[str]) -> List[str]:
    from iris_vector_graph import typed_kinds as tk

    if column.endswith("qualifiers"):
        g = tk.rel_guard_sql(column, key) if key else None
        return [g] if g else []
    # a node leaf has no guard when the translator reads every row through its twin (CY_TYPED_ID, CY_SORT_ID)
    node_guard = getattr(tk, "node_guard_sql", None)
    return [node_guard(column)] if node_guard else []


def _guarded(sql: str, start: int, column: str, key: Optional[str]) -> bool:
    """Whether the call at `start` is the ELSE of ``CASE WHEN <guard of column> THEN <twin>(...) ELSE``."""
    head = sql[:start].rstrip()
    if not head.endswith("ELSE"):
        return False
    then = head.rfind(" THEN ")
    when = head.rfind("CASE WHEN ", 0, then)
    if then < 0 or when < 0:
        return False
    guard, twin = head[when + len("CASE WHEN "): then], head[then + len(" THEN "): -len("ELSE")]
    if not re.match(r"\s*(?:[\w%]+\.)?CY_\w+_T\(", twin):
        return False
    return guard.strip() in [g.strip() for g in _guards(column, key)]


def unguarded_old_reads(sql: str) -> List[str]:
    """Each call of a 4.8.0 reader over a stored leaf that is not the guarded ELSE, as ``NAME(args)``."""
    found = []
    for m in _CALL.finditer(sql):
        name = m.group(1)
        args, _end = _args(sql, m.end() - 1)
        leaf = stored_leaf(name, args)
        if leaf is None:
            continue
        if name != "CY_PROPS_MAP" and _guarded(sql, m.start(), *leaf):
            continue
        found.append(f"{name}({args[:120]})")
    return found


# ------------------------------------------------------------------------------------------------- the corpus


def _expand_outline(lines: List[str]) -> Iterator[List[str]]:
    """A Scenario Outline's lines once per Examples row, its ``<name>`` placeholders filled in."""
    body, rows = [], []
    header: Optional[List[str]] = None
    in_examples = False
    for line in lines:
        s = line.strip()
        if s.startswith("Examples"):
            in_examples, header = True, None
            continue
        if in_examples and s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if header is None:
                header = cells
            else:
                rows.append(dict(zip(header, cells)))
            continue
        if not in_examples:
            body.append(line)
    if not rows:
        yield body
    for row in rows:
        yield [re.sub(r"<(\w+)>", lambda mm: row.get(mm.group(1), mm.group(0)), line) for line in body]


def _docstrings(lines: List[str]) -> Iterator[str]:
    """The query of each ``executing query:`` / ``having executed:`` step."""
    i = 0
    while i < len(lines):
        if re.search(r"(executing query|having executed|executing control query):\s*$", lines[i]):
            j = i + 1
            if j < len(lines) and lines[j].strip() == '"""':
                k = j + 1
                while k < len(lines) and lines[k].strip() != '"""':
                    k += 1
                yield "\n".join(x.strip() for x in lines[j + 1: k])
                i = k
        i += 1


def tck_queries() -> List[str]:
    out: List[str] = []
    for path in sorted(TCK.rglob("*.feature")):
        text = path.read_text(encoding="utf-8").splitlines()
        starts = [i for i, line in enumerate(text) if re.match(r"\s*Scenario( Outline)?:", line)] + [len(text)]
        for a, b in zip(starts, starts[1:]):
            for scenario in _expand_outline(text[a:b]):
                out.extend(_docstrings(scenario))
    return out


class _NotCypher(Exception):
    """A writer or reader called the engine for something other than a Cypher statement."""


class _NoConn:
    """A connection the recorder hands out: a writer that uses it writes without Cypher."""

    def __getattr__(self, name):
        raise _NotCypher(name)


#: the matrix readers that send a Cypher statement through execute_cypher (the others read without the translator)
CYPHER_READERS = ("return_prop", "return_prop_native", "properties", "whole_node", "collect", "with_column",
                  "list_element", "map_element", "path_element")


class _Recorder:
    """An engine that records each Cypher statement and answers no rows."""

    def __init__(self):
        self.queries: List[Tuple[str, dict]] = []
        self._native_answers = self._typed_rerouted_sql = 0

    def execute_cypher(self, query, params=None, **_kw):
        from types import SimpleNamespace

        self.queries.append((query, dict(params or {})))
        return SimpleNamespace(error=None, rows=[], columns=["n_props"])

    def __getattr__(self, name):
        raise _NotCypher(name)


def matrix_queries() -> List[Tuple[str, dict]]:
    """The Cypher statements the T010 matrix's readers and writers send (tests/e2e/typed266_matrix.py)."""
    from tests.e2e import typed266_matrix as mx
    from tests.fixtures.typed_values import CASE_BY_ID

    rec = _Recorder()
    world = mx.World(ns="T266", conn=_NoConn(), engine=rec, sql_engine=rec, tag="t")
    ctx = mx.Ctx(engine=rec, conn=_NoConn(), ns="T266", tag="t")
    for writer in mx.WRITERS:
        for graph in writer.graphs:
            case = writer.cases[0]
            eid = mx.entity("t", writer, graph, case)
            try:
                if writer.store == "node":
                    writer.fn(ctx, graph, eid, CASE_BY_ID[case].value)
                else:
                    writer.fn(ctx, graph, eid + "_a", eid + "_b", CASE_BY_ID[case].value)
            except _NotCypher:
                pass  # a Python, loader or file writer: no Cypher of its own
            for reader in mx.READERS[writer.store]:
                if reader.id in CYPHER_READERS and graph in reader.graphs:
                    reader.fn(world, writer, graph, [eid])
    return rec.queries


def filter_queries() -> List[Tuple[str, dict]]:
    """The SC-002 filter matrix's statements (tests/e2e/typed266_filters.py)."""
    from tests.e2e import typed266_filters as fm

    return list(fm.statements())


def _strip_use(query: str) -> str:
    return re.sub(r"^USE GRAPH '[^']*' ", "", query)


def translate_typed(query: str, params: dict) -> str:
    if not hasattr(translator, "TYPED_READS"):
        raise TypedReadsMissing("iris_vector_graph.cypher.translator has no TYPED_READS switch (T017)")
    before = translator.TYPED_READS
    translator.TYPED_READS = True
    try:
        r = translator.translate_to_sql(parse_query(_strip_use(query)), params)
    finally:
        translator.TYPED_READS = before
    return r.sql if isinstance(r.sql, str) else "\n".join(s for s in (r.sql or []) if isinstance(s, str))


def _scan(corpus: List[Tuple[str, dict]]) -> Tuple[Dict[str, List[str]], int, int]:
    """``({query: [unguarded reads]}, translated, untranslatable)``."""
    found: Dict[str, List[str]] = {}
    done = failed = 0
    for query, params in corpus:
        try:
            sql = translate_typed(query, params)
        except TypedReadsMissing:
            raise
        except Exception:  # a TCK error scenario, or a statement the translator refuses: no SQL to read
            failed += 1
            continue
        done += 1
        hits = unguarded_old_reads(sql)
        if hits:
            found[query] = hits
    return found, done, failed


def _report(found: Dict[str, List[str]]) -> str:
    by_name: Dict[str, int] = {}
    for hits in found.values():
        for h in hits:
            by_name[h.split("(", 1)[0]] = by_name.get(h.split("(", 1)[0], 0) + 1
    sample = "\n".join(f"  {q[:100]!r}: {hits[:2]}" for q, hits in list(found.items())[:8])
    return f"{len(found)} statements, by reader {dict(sorted(by_name.items()))}; e.g.\n{sample}"


_TYPED = hasattr(translator, "TYPED_READS")
_PENDING = pytest.mark.xfail(
    strict=True, raises=OldReaderOnStoredLeaf if _TYPED else TypedReadsMissing,
    reason=("typed readers for functions, filters, collections and relationships are T028, T038, T043, T044"
            if _TYPED else "the translator's typed-read switch is t266-read's (T017), not in this checkout"))


@_PENDING
def test_the_matrix_statements_read_no_stored_leaf_through_a_4_8_0_reader():
    corpus = matrix_queries() + filter_queries()
    found, done, failed = _scan(corpus)
    assert done >= 40 and failed == 0, f"{done} translated, {failed} refused"
    if found:
        raise OldReaderOnStoredLeaf(_report(found))


@_PENDING
def test_the_tck_statements_read_no_stored_leaf_through_a_4_8_0_reader():
    if not (TCK / "clauses").is_dir():
        pytest.skip("the openCypher TCK (vendor/opencypher, a submodule) is not checked out here")
    found, done, _failed = _scan([(q, {}) for q in tck_queries()])
    assert done >= 3000, f"only {done} TCK statements translated"
    if found:
        raise OldReaderOnStoredLeaf(_report(found))


# ------------------------------------------------------------------------------------------- the scan's own answers

_NODE_GUARD = "(%EXACT(p2.val) IN ('true') OR SUBSTRING(%EXACT(p2.val), 1, 1) IN ('['))"


def _fake_guards(monkeypatch):
    import types

    import iris_vector_graph

    tk = types.SimpleNamespace(node_guard_sql=lambda col: _NODE_GUARD.replace("p2.val", col),
                               rel_guard_sql=lambda col, key: f"(%EXACT({col}) [ '\"{key}\":\"')")
    monkeypatch.setitem(__import__("sys").modules, "iris_vector_graph.typed_kinds", tk)
    monkeypatch.setattr(iris_vector_graph, "typed_kinds", tk, raising=False)


@pytest.mark.parametrize("sql,want", [
    ("SELECT Graph_KG.CY_TYPED(%EXACT(p2.val)) AS x", ["CY_TYPED"]),
    (f"SELECT CASE WHEN {_NODE_GUARD} THEN Graph_KG.CY_TYPED_T(%EXACT(p2.val), p2.graph_id, p2.s, p2.\"key\") "
     "ELSE Graph_KG.CY_TYPED(%EXACT(p2.val)) END AS x", []),
    # a guard of another column does not cover this one
    (f"SELECT CASE WHEN {_NODE_GUARD} THEN Graph_KG.CY_TYPED_T(%EXACT(p3.val), p3.graph_id, p3.s, p3.\"key\") "
     "ELSE Graph_KG.CY_TYPED(%EXACT(p3.val)) END AS x", ["CY_TYPED"]),
    # a guarded ELSE whose THEN is no twin
    (f"SELECT CASE WHEN {_NODE_GUARD} THEN NULL ELSE Graph_KG.CY_TYPED(%EXACT(p2.val)) END", ["CY_TYPED"]),
    ("SELECT Graph_KG.CY_TYPED(n0.node_id), Graph_KG.CY_TYPED(Stage1.x)", []),
    ("SELECT Graph_KG.CY_TYPED(Graph_KG.CY_ARITH(%EXACT(p2.val), '+', 1))", ["CY_ARITH"]),
    ("SELECT Graph_KG.CY_JSON_LISTMAP(val) FROM Graph_KG.rdf_props", ["CY_JSON_LISTMAP"]),
    ("SELECT Graph_KG.CY_STR_SIZE((SELECT val FROM Graph_KG.rdf_props WHERE s = n0.node_id))", ["CY_STR_SIZE"]),
    ("SELECT Graph_KG.CY_REL_PROP(e2.qualifiers, '$.p')", ["CY_REL_PROP"]),
    ("SELECT CASE WHEN (%EXACT(e2.qualifiers) [ '\"p\":\"') THEN Graph_KG.CY_RPROP_T(e2.qualifiers, e2.graph_id, "
     "e2.s, e2.p, e2.o_id, e2.ekey, 'p') ELSE Graph_KG.CY_REL_PROP(e2.qualifiers, '$.p') END", []),
    ("SELECT Graph_KG.CY_SORT_KEY(CASE WHEN e2.qualifiers IS NULL THEN NULL ELSE "
     "Graph_KG.JSON_VALUE(e2.qualifiers, '$.p') END, 'x')", ["CY_SORT_KEY", "JSON_VALUE"]),
    ("SELECT Graph_KG.CY_PROPS_MAP(n0.node_id, 'Graph_KG.rdf_props', n0.graph_id)", ["CY_PROPS_MAP"]),
    ("SELECT Graph_KG.CY_PROPS_MAP_T(n0.node_id, 'Graph_KG.rdf_props', n0.graph_id)", []),
    ("SELECT Graph_KG.CY_JSON_TYPED(p2.val), Graph_KG.CY_JSON_NUM(p2.val), JSON_VALUE(p2.val, '$.a')", []),
    # the rowid twins of CY_TYPED and CY_SORT_KEY read the row, not its value
    ("SELECT Graph_KG.CY_TYPED_ID(p2.%ID), %EXACT(Graph_KG.CY_SORT_ID(p2.%ID))", []),
])
def test_the_scan_finds_exactly_the_unguarded_reads(sql, want, monkeypatch):
    _fake_guards(monkeypatch)
    assert [h.split("(", 1)[0] for h in unguarded_old_reads(sql)] == want


def test_the_tck_extractor_fills_outline_placeholders(tmp_path):
    lines = ["  Scenario Outline: [1] x", "    When executing query:", '      """', "      RETURN <v> AS x", '      """',
             "    Examples:", "      | v |", "      | 1 |", "      | 'a' |"]
    got = [q for s in _expand_outline(lines) for q in _docstrings(s)]
    assert got == ["RETURN 1 AS x", "RETURN 'a' AS x"]


def test_the_matrix_corpus_holds_each_cypher_reader_and_writer():
    queries = [q for q, _ in matrix_queries()]
    for shape in ("RETURN n.node_id, n.p", "properties(n)", "collect(n.p)", "[n.p][0]", "{v: n.p}", "nodes(p)[0].p",
                  "WITH n.node_id AS i, n.p AS x", "RETURN a.node_id, r.p", "relationships(p)[0].p",
                  "SET r.p = $v", "SET r += {p: $v}", "USE GRAPH 'g266' "):
        assert any(shape in q for q in queries), shape


# ------------------------------------------------------------------------------------------------- %NOTRIGGER

_NOTRIGGER_DELETE = re.compile(r"\bDELETE\b(?:\s+%\w+)*\s+%NOTRIGGER\b", re.I)
_NOTRIGGER_ANY = re.compile(r"\b(INSERT|UPDATE|DELETE)\b(?:\s+%\w+)*\s+%NOTRIGGER\b", re.I)


def _sql_texts() -> Iterator[Tuple[str, str]]:
    """``(file, text)`` for each string constant and f-string in iris_vector_graph/ and each .cls under iris_src/src."""
    for path in sorted((REPO / "iris_vector_graph").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                yield str(path.relative_to(REPO)), "".join(
                    v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{}" for v in node.values)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield str(path.relative_to(REPO)), node.value
    for path in sorted((REPO / "iris_src" / "src").rglob("*.cls")):
        yield str(path.relative_to(REPO)), path.read_text(encoding="utf-8")


def test_no_ivg_delete_skips_the_triggers():
    hints = [(f, m.group(1).upper()) for f, text in _sql_texts() for m in _NOTRIGGER_ANY.finditer(text)]
    # the scan reads the loader's edge insert (4.9.0 item 11), so it sees %NOTRIGGER where IVG writes it
    assert ("iris_vector_graph/bulk_loader.py", "INSERT") in hints
    deletes = [f for f, text in _sql_texts() if _NOTRIGGER_DELETE.search(text)]
    assert deletes == [], f"DELETE ... %NOTRIGGER in {deletes}"


@pytest.mark.parametrize("text,hit", [
    ("DELETE %NOTRIGGER FROM Graph_KG.rdf_props WHERE s = ?", True),
    ("DELETE %NOINDEX %NOTRIGGER FROM Graph_KG.rdf_edges", True),
    ("INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO Graph_KG.rdf_edges", False),
    ("DELETE FROM Graph_KG.rdf_props WHERE s = ?", False),
])
def test_the_delete_scan_reads_the_hint(text, hit):
    assert bool(_NOTRIGGER_DELETE.search(text)) is hit
