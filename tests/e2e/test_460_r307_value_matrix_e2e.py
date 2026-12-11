"""4.6.0 R307: every writer x every reader x both executors over an adversarial value set, under the driver this
interpreter has.

Dozens of 4.6.0 defects were one class: a value written by one path read back with another type or order by another
(numbers as text, a $DOUBLE that driver 5.4.0 and 5.4.1 decode differently, strings starting "P" read as durations,
lists stored as the parser's text, `any(...)` answering '1'). Each was fixed after a walkthrough found it. This file
crosses them all.

- Values: tests/oracle/values.py (integers to 2**62, floats with NaN and infinity, strings that spell numbers, P-strings,
  durations, dates, booleans, '' and $Char(0), unicode, quotes, lists, maps).
- Writers: nodes by create_node, bulk_create_nodes, an NDJSON node line, Cypher CREATE (literal and $v), SET (literal and
  $v) and MERGE; relationships by create_edge, an NDJSON edge line, Cypher CREATE (literal and $v), MERGE, and SET
  (literal and $v). bulk_create_edges writes no properties (API_REFERENCE), so it is not a writer here.
- Readers: get_node, RETURN x.p, WITH, collect, DISTINCT, min/max, a map projection, a whole x, a *1..1 read,
  properties(x), toString, x.p + 1, any(...) beside another column, list functions, size of a string, WHERE = $v,
  WHERE = literal, >= and >, and ORDER BY per group; each on the native executor and the SQL path.
- The documented answer of every cell: tests/oracle/spec.py, from the docs (or openCypher where they say nothing),
  never from IVG's output. From 4.9.0 (spec 266) that is openCypher's value and type in every cell this file writes. A cell asserts the value and its Python type; a failure lists writer, reader, path, driver,
  value, what came back and what is documented, with the source of the documented answer.

Namespace: `IVG_NS_IVG460FXOV`, an IVG460FX* (or 4.7.0's IVG470*) scratch namespace with this checkout installed
(scripts/dev/make_scratch_namespace.py). Run it under both drivers (scripts/dev/driver_matrix.sh's interpreters):

    IVG_NS_IVG460FXOV=IVG460FXOV .venv/bin/python -m pytest tests/e2e/test_460_r307_value_matrix_e2e.py
    IVG_NS_IVG460FXOV=IVG460FXOV ~/.cache/ivg-bench/fixes26/venv541/bin/python -m pytest tests/e2e/test_460_r307_...

`IVG_R307_REPORT=<dir>` writes every cell (got, documented, executor) to `<dir>/cells-<driver>.jsonl`.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import json
import os
from collections import defaultdict
from pathlib import Path

import pytest

from tests.e2e import ns460alt as alt
from tests.oracle import spec
from tests.oracle.values import BY_KEY, VALUES

NS = os.environ.get("IVG_NS_IVG460FXOV", "")
DRIVER = importlib.metadata.version("intersystems-irispython")
REPORT = os.environ.get("IVG_R307_REPORT", "")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not NS.startswith(("IVG460FX", "IVG470")),
                       reason="IVG_NS_IVG460FXOV must name an IVG460FX* or IVG470* scratch namespace"),
    pytest.mark.skipif(not alt.container_running(), reason=f"{alt.CONTAINER} is not running"),
]

HUB, RHUB = "ov_hub", "ov_rhub"
MISSING = "<no row>"
#: Cells that answer what 4.8.0 answered and not the documented answer: census items deferred to the next release (scope
#: freeze, 2026-12-10), each with its reason. Key `store|writer|reader|path|value`; an ORDER BY cell's reader is
#: `order:<group>` and its value the group. A listed cell that answers right fails, so the list only shrinks.
KNOWN_WRONG = json.loads(Path(__file__).with_name("r307_known_failures.json").read_text())


def node_id(writer, key):
    return f"ov_n_{writer}_{key}"


def target_id(writer, key):
    return f"ov_t_{writer}_{key}"


def _cell_of(store, ident):
    """(writer, key) from a node id or a relationship's target id."""
    prefix = "ov_n_" if store == "node" else "ov_t_"
    if not isinstance(ident, str) or not ident.startswith(prefix):
        return None
    rest = ident[len(prefix):]
    for writer in sorted(spec.WRITERS[store], key=len, reverse=True):
        if rest.startswith(writer + "_") and rest[len(writer) + 1:] in BY_KEY:
            return writer, rest[len(writer) + 1:]
    return None


# ── writing ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _tags(writer, v):
    group = spec.NDJSON_480_GROUP if spec.imports_as_480("rel", writer, v) else v.group
    return {"k": v.key, "w": writer, "g": group}


def _tag_literal(writer, v):
    return ", ".join(f"{k}: '{t}'" for k, t in _tags(writer, v).items())


def _import_line(eng, scratch: Path, line, cell, errors, written):
    """One NDJSON line through import_graph_ndjson, in a file of its own so each cell has its own outcome. A line the
    import skips is recorded as `skipped(...)`."""
    store, writer, v = cell
    path = scratch / f"{store}-{v.key}-{DRIVER}.ndjson"
    path.write_text(json.dumps(line) + "\n")
    try:
        got = eng.import_graph_ndjson(str(path))
    except Exception as ex:  # noqa: BLE001 - every write failure is reported as a cell
        errors[(store, writer, v.key)] = repr(ex)
        return
    if got.get("skipped"):
        errors[(store, writer, v.key)] = f"skipped({got})"
    else:
        written.append((writer, v))


def _write_nodes(eng, scratch: Path, errors):
    written = []
    for writer in spec.NODE_WRITERS:
        todo = [v for v in VALUES if spec.writes("node", writer, v)]
        if writer == "ndjson":
            for v in todo:
                line = {"kind": "node", "id": node_id(writer, v.key), "labels": ["L307"],
                        "properties": {"p": v.py, **_tags(writer, v)}}
                _import_line(eng, scratch, line, ("node", writer, v), errors, written)
            continue
        for v in todo:
            nid = node_id(writer, v.key)
            try:
                if writer == "api_create":
                    assert eng.create_node(nid, labels=["L307"], properties={"p": v.py, **_tags(writer, v)})
                elif writer == "api_bulk":
                    assert eng.bulk_create_nodes([{"id": nid, "labels": ["L307"],
                                                   "properties": {"p": v.py, **_tags(writer, v)}}]) == [nid]
                elif writer == "cy_create":
                    eng.execute_cypher(f"CREATE (:L307 {{id: '{nid}', {_tag_literal(writer, v)}, p: {v.cypher}}})",
                                       raise_on_error=True)
                elif writer == "cy_create_p":
                    eng.execute_cypher(f"CREATE (:L307 {{id: '{nid}', {_tag_literal(writer, v)}, p: $v}})",
                                       {"v": v.py}, raise_on_error=True)
                elif writer in ("cy_set", "cy_set_p"):
                    eng.execute_cypher(f"CREATE (:L307 {{id: '{nid}', {_tag_literal(writer, v)}}})", raise_on_error=True)
                    rhs = v.cypher if writer == "cy_set" else "$v"
                    eng.execute_cypher(f"MATCH (n:L307 {{id: '{nid}'}}) SET n.p = {rhs}", {"v": v.py},
                                       raise_on_error=True)
                elif writer == "cy_merge":
                    eng.execute_cypher(f"MERGE (:L307 {{id: '{nid}', {_tag_literal(writer, v)}, p: {v.cypher}}})",
                                       raise_on_error=True)
                written.append((writer, v))
            except Exception as ex:  # noqa: BLE001
                errors[("node", writer, v.key)] = repr(ex)
    for writer, v in written:
        eng.create_edge(HUB, "HAS", node_id(writer, v.key))
    return written


def _write_rels(eng, scratch: Path, errors):
    written = []
    for writer in spec.REL_WRITERS:
        todo = [v for v in VALUES if spec.writes("rel", writer, v)]
        for v in todo:
            eng.create_node(target_id(writer, v.key), labels=["L307T"])
        if writer == "ndjson_edge":
            for v in todo:
                line = {"kind": "edge", "source": RHUB, "predicate": "R307", "target": target_id(writer, v.key),
                        "qualifiers": {"p": v.py, **_tags(writer, v)}}
                _import_line(eng, scratch, line, ("rel", writer, v), errors, written)
            continue
        for v in todo:
            tid = target_id(writer, v.key)
            ends = f"MATCH (a {{node_id: '{RHUB}'}}), (b {{node_id: '{tid}'}}) "
            try:
                if writer == "api_edge":
                    assert eng.create_edge(RHUB, "R307", tid, qualifiers={"p": v.py, **_tags(writer, v)})
                elif writer in ("cy_create", "cy_create_p", "cy_merge"):
                    verb = "MERGE" if writer == "cy_merge" else "CREATE"
                    rhs = "$v" if writer == "cy_create_p" else v.cypher
                    eng.execute_cypher(ends + f"{verb} (a)-[:R307 {{{_tag_literal(writer, v)}, p: {rhs}}}]->(b)",
                                       {"v": v.py} if writer == "cy_create_p" else {}, raise_on_error=True)
                elif writer in ("cy_set", "cy_set_p"):
                    eng.execute_cypher(ends + f"CREATE (a)-[:R307 {{{_tag_literal(writer, v)}}}]->(b)",
                                       raise_on_error=True)
                    rhs = v.cypher if writer == "cy_set" else "$v"
                    eng.execute_cypher(
                        f"MATCH (a {{node_id: '{RHUB}'}})-[r:R307]->(b {{node_id: '{tid}'}}) SET r.p = {rhs}",
                        {"v": v.py} if writer == "cy_set_p" else {}, raise_on_error=True)
                written.append((writer, v))
            except Exception as ex:  # noqa: BLE001
                errors[("rel", writer, v.key)] = repr(ex)
    return written


def _clean(eng):
    r = eng.execute_cypher("MATCH (n) WHERE n.node_id STARTS WITH 'ov_' RETURN n.node_id")
    assert r.error is None, r.error
    ids = sorted({row[0] for row in r.rows})
    if ids:
        eng.bulk_delete_nodes(ids)


@pytest.fixture(scope="module")
def matrix():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", alt.PORT, NS, "_SYSTEM", "SYS")
    nat = IRISGraphEngine(conn, namespace=NS, embedding_dimension=768, native_cypher=True)
    nat.initialize_schema()
    nat._native_privileges_cached = True
    nat.native_route_ms = 0
    # a connection of its own: under intersystems-irispython 5.4.1 and the test session's iris module, one connection
    # shared by both engines was closed mid-write ("Connection closed")
    sql_conn = iris.connect("localhost", alt.PORT, NS, "_SYSTEM", "SYS")
    sql = IRISGraphEngine(sql_conn, namespace=NS, embedding_dimension=768, native_cypher=False)
    scratch = Path(REPORT or Path.home() / ".cache" / "ivg-bench" / "oracle-values")
    scratch.mkdir(parents=True, exist_ok=True)
    _clean(nat)
    nat.create_node(HUB, labels=["L307H"])
    nat.create_node(RHUB, labels=["L307H"])
    errors: dict = {}
    written = {"node": _write_nodes(nat, scratch, errors), "rel": _write_rels(nat, scratch, errors)}
    with contextlib.suppress(Exception):
        conn.commit()
    nat.sync()
    report = (scratch / f"cells-{DRIVER}.jsonl").open("w") if REPORT else None
    try:
        yield {"engines": {"native": nat, "sql": sql}, "written": written, "errors": errors, "report": report,
               "conn": conn}
    finally:
        if report:
            report.close()
        if not os.environ.get("IVG_R307_KEEP"):
            _clean(nat)
        conn.close()
        sql_conn.close()


# ── comparing ──────────────────────────────────────────────────────────────────────────────────────────────────────
def show(x) -> str:
    return MISSING if x is MISSING else f"{type(x).__name__} {x!r}"


def _json_or(x):
    if isinstance(x, str):
        with contextlib.suppress(ValueError):
            return json.loads(x)
    return x


def _props_of(cell):
    """A whole node's or relationship's properties, from a dict or its JSON text ({"type", "props"} for a
    relationship, `n_props` for a node)."""
    cell = _json_or(cell)
    if isinstance(cell, list) and all(isinstance(_json_or(e), dict) and "key" in _json_or(e) for e in cell):
        # the SQL route's n_props (R291): a JSON list of {"key", "value"} entries, each JSON text
        return {_json_or(e)["key"]: _json_or(e).get("value") for e in cell}
    if isinstance(cell, dict) and isinstance(cell.get("props"), (dict, str)):
        return _json_or(cell["props"])
    if isinstance(cell, dict) and isinstance(cell.get("properties"), (dict, str)):
        return _json_or(cell["properties"])
    return cell


def _run(m, path, query, params=None):
    """Rows of one query on one path, and which executor answered."""
    eng = m["engines"][path]
    before = getattr(eng, "_native_answers", 0)
    r = eng.execute_cypher(query, dict(params or {}))
    by = "native" if getattr(eng, "_native_answers", 0) > before else "sql"
    return r, by


def _base(store):
    return (f"MATCH (h {{node_id: '{HUB}'}})-[:HAS]->(n) ", "n", "n.node_id") if store == "node" else (
        f"MATCH (h {{node_id: '{RHUB}'}})-[r:R307]->(t) ", "r", "t.node_id")


def _groups_filter(x, reader):
    groups = spec.READERS[reader][1]
    if groups is None:
        return ""
    return f"WHERE {x}.g IN [{', '.join(repr(g) for g in sorted(groups))}] "


def _query(store, reader):
    """The query of a reader that answers every cell in one statement: (id, value) per row."""
    match, x, ident = _base(store)
    where = _groups_filter(x, reader)
    if reader == "varlen":
        if store == "node":
            return f"MATCH (h {{node_id: '{HUB}'}})-[:HAS*1..1]->(n) RETURN n.node_id, n.p", None
        return f"MATCH (h {{node_id: '{RHUB}'}})-[rs:R307*1..1]->(t) RETURN t.node_id, rs", "rels"
    if reader == "varlen_comp":
        return f"MATCH (h {{node_id: '{RHUB}'}})-[rs:R307*1..1]->(t) RETURN t.node_id, [y IN rs | y.p] AS ps", "first"
    body = {
        "ret": (f"RETURN {ident}, {x}.p", None),
        "with": (f"WITH {x}, {ident} AS i, {x}.p AS v RETURN i, v", None),
        "collect": (f"RETURN {ident}, collect({x}.p) AS c", "first"),
        # NaN or an infinity in the list fails the statement (KNOWN_ISSUES): those rows are left out here (the
        # reader's groups filter has already opened the WHERE)
        "unwind": (f"AND NOT {x}.k IN ['fnan', 'finf', 'fminf'] "
                   f"WITH {ident} AS i, collect({x}.p) AS c UNWIND c AS e RETURN i, e", None),
        "distinct": (f"RETURN DISTINCT {ident}, {x}.p", None),
        "minmax": (f"RETURN {ident}, min({x}.p), max({x}.p)", "pair"),
        "mapproj": (f"RETURN {ident}, {x} {{.p}} AS m", "p"),
        "retexpr": (f"RETURN {ident}, [{x}.p] AS l, {{k: {x}.p}} AS m, [{x}.p, [{x}.p]] AS n", "retexpr"),
        "whole": (f"RETURN {ident}, {x}", "whole"),
        "props": (f"RETURN {ident}, properties({x}) AS m", "p"),
        "tostring": (f"RETURN {ident}, toString({x}.p)", None),
        "arith": (f"RETURN {ident}, {x}.p + 1", None),
        # a stored NaN or infinity in the list fails the whole statement (KNOWN_ISSUES): those rows are left out here
        # and pinned by test_a_list_predicate_over_a_stored_nan_fails
        # 4.9.0: the Python API's node NaN and infinities are floats too (spec 266 FR-001), so every node writer's
        "any_beside": ((f"WHERE NOT {x}.k IN ['fnan', 'finf', 'fminf'] " if store == "node" else "")
                       + f"RETURN {ident}, any(e IN [{x}.p] WHERE e IS NOT NULL)", None),
        "list_fns": (f"RETURN {ident}, size({x}.p), head({x}.p), last({x}.p), {x}.p[0], "
                     f"any(e IN {x}.p WHERE e IS NOT NULL), all(e IN {x}.p WHERE e IS NOT NULL)", "list_fns"),
        "size_str": (f"RETURN {ident}, size({x}.p)", None),
    }[reader]
    return match + where + body[0], body[1]


def _value(row, shape, columns):
    """The cell value a reader's row carries. A list or map must be answered as the Python list or dict, not its JSON
    text (4.6.0 R311: this decoded the text, so a list answered as a string passed)."""
    if shape is None:
        return row[1]
    if shape == "first":
        c = row[1]
        return c[0] if isinstance(c, list) and len(c) == 1 else ("<not a one-element list>", c)
    if shape == "pair":
        return row[1] if spec.same(row[1], row[2]) else ("<min and max differ>", row[1], row[2])
    if shape == "p":
        m = row[1]
        return m.get("p") if isinstance(m, dict) else ("<not a map>", m)
    if shape == "retexpr":
        lst, m, nested = row[1], row[2], row[3]
        if not (isinstance(lst, list) and len(lst) == 1):
            return ("<[x.p] not a one-element list>", lst)
        if not (isinstance(m, dict) and set(m) == {"k"}):
            return ("<{k: x.p} not a one-key map>", m)
        if not (isinstance(nested, list) and len(nested) == 2 and isinstance(nested[1], list) and len(nested[1]) == 1):
            return ("<[x.p, [x.p]] not a list holding a one-element list>", nested)
        a = lst[0]
        for b in (m["k"], nested[0], nested[1][0]):
            if not spec.same(a, b):
                return ("<the list, the map and the nested list differ>", a, b)
        return a
    if shape == "rels":
        rels = _json_or(row[1])
        if not (isinstance(rels, list) and len(rels) == 1):
            return ("<not one relationship>", rels)
        props = _props_of(rels[0])
        return props.get("p") if isinstance(props, dict) else ("<no props>", rels[0])
    if shape == "whole":
        # a node answers n_id, n_labels, n_props; a relationship one value
        cols = list(columns)
        cell = row[cols.index("n_props")] if "n_props" in cols else row[1]
        props = _props_of(cell)
        return props.get("p") if isinstance(props, dict) else ("<no props>", cell)
    if shape == "list_fns":
        return dict(zip(("size", "head", "last", "first", "any", "all"), row[1:7]))
    raise KeyError(shape)


def _fail_table(rows):
    lines = [f"{len(rows)} cell(s) disagree with the documented answer (driver {DRIVER}):",
             "store | writer | reader | path(executor) | value | got | documented [source]"]
    lines += [" | ".join(map(str, r)) for r in rows]
    return "\n".join(lines)


def _record(m, **cell):
    if m["report"]:
        m["report"].write(json.dumps(cell, default=repr) + "\n")


def _check(m, store, reader, path, got_by_cell, by, key=None):
    """Compare every written cell the reader applies to (only value `key`'s, when given) with its documented answer."""
    bad = []
    for writer, v in m["written"][store]:
        if (key is not None and v.key != key) or not spec.applies(store, reader, v, writer):
            continue
        want = spec.expect(store, writer, v, reader)
        got = got_by_cell.get((writer, v.key), MISSING)
        ok = got is not MISSING and spec.same(got, want.value)
        _record(m, store=store, writer=writer, reader=reader, path=path, executor=by, driver=DRIVER, value=v.key,
                got=show(got), want=show(want.value), source=want.source, ok=ok)
        bad += _judge(ok, (store, writer, reader, path, v.key), by, show(got), f"{show(want.value)} [{want.source}]")
    return bad


def _judge(ok, cell, by, got, want):
    """The failure rows of one cell: none when it answers right and is not in KNOWN_WRONG, or answers wrong and is."""
    store, writer, reader, path, value = cell
    known = KNOWN_WRONG.get("|".join(cell))
    if ok == (known is None):
        return []
    if ok:
        return [(store, writer, reader, f"{path}({by})", value, got, f"right: take it out of r307_known_failures.json "
                 f"({known})")]
    return [(store, writer, reader, f"{path}({by})", value, got, want)]


PATHS = ("native", "sql")
ROW_READERS = ("ret", "with", "collect", "unwind", "distinct", "minmax", "mapproj", "retexpr", "whole", "varlen", "varlen_comp", "props",
               "tostring", "arith", "any_beside", "list_fns", "size_str")


def test_every_write_does_what_is_documented(matrix):
    """Every write succeeds but those spec.write_error names, which raise that exception and write nothing."""
    bad = []
    for store in ("node", "rel"):
        for writer in spec.WRITERS[store]:
            for v in VALUES:
                if not spec.writes(store, writer, v):
                    continue
                want = spec.write_error(store, writer, v)
                got = matrix["errors"].get((store, writer, v.key))
                got_name = None if got is None else got.split("(", 1)[0]
                if got_name != (want.value if want else None):
                    bad.append(f"{store} {writer} {v.key}: raised {got or 'nothing'}; documented "
                               f"{want.value + ' [' + want.source + ']' if want else 'success'}")
    assert not bad, "\n".join(bad)


#: `size(x.p)` over a stored string that spells a number, a boolean or a map raises TypeError and fails the statement,
#: as in 4.8.0 (KNOWN_ISSUES)
_SIZE_STR_RAISES = pytest.mark.xfail(strict=True, reason="next release: size() of a stored string that spells a number, "
                                     "a boolean or a map raises, as in 4.8.0 (KNOWN_ISSUES)")


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("store,reader", [pytest.param(s, r, marks=[_SIZE_STR_RAISES] if r == "size_str" else [])
                                          for r in ROW_READERS for s in ("node", "rel") if s in spec.READERS[r][0]])
def test_reader(matrix, store, reader, path):
    query, shape = _query(store, reader)
    r, by = _run(matrix, path, query)
    assert r.error is None, (query, r.error)
    got, dupes = {}, []
    for row in r.rows:
        cell = _cell_of(store, row[0])
        if cell is None:
            continue
        if cell in got:
            dupes.append(cell)
        got[cell] = _value(row, shape, r.columns)
    bad = _check(matrix, store, reader, path, got, by)
    assert not dupes, f"{reader} {path}: more than one row for {dupes}"
    assert not bad, _fail_table(bad)


def test_get_node(matrix):
    eng = matrix["engines"]["native"]
    got = {}
    for writer, v in matrix["written"]["node"]:
        node = eng.get_node(node_id(writer, v.key))
        got[(writer, v.key)] = MISSING if node is None else node.get("p")
    bad = _check(matrix, "node", "get_node", "api", got, "api")
    assert not bad, _fail_table(bad)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("store", ("node", "rel"))
@pytest.mark.parametrize("reader", ("eq_param", "eq_lit", "ge_param", "gt_param"))
def test_filter(matrix, store, reader, path):
    match, x, ident = _base(store)
    op = {"eq_param": "=", "eq_lit": "=", "ge_param": ">=", "gt_param": ">"}[reader]
    bad, executors = [], set()
    by_value = defaultdict(list)
    for writer, v in matrix["written"][store]:
        if spec.applies(store, reader, v, writer):
            by_value[v.key].append(writer)
    for key, writers in sorted(by_value.items()):
        v = BY_KEY[key]
        rhs = v.cypher if reader == "eq_lit" else "$v"
        query = match + f"WHERE {x}.k = $k AND {x}.p {op} {rhs} RETURN {ident}"
        r, by = _run(matrix, path, query, {"k": key, "v": v.py})
        executors.add(by)
        if r.error is not None:
            bad += [(store, w, reader, f"{path}({by})", key, f"error {r.error[:120]}", "a row or none") for w in writers]
            continue
        hits = {cell[0] for cell in (_cell_of(store, row[0]) for row in r.rows) if cell}
        got = {(w, key): (w in hits) for w in writers}
        bad += _check(matrix, store, reader, path, got, by, key)
    assert not bad, _fail_table(bad)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("store", ("node", "rel"))
@pytest.mark.parametrize("group", sorted(spec.ORDER_GROUPS))
def test_order_by(matrix, store, group, path):
    match, x, ident = _base(store)
    groups = ", ".join(repr(g) for g in sorted(spec.ORDER_GROUPS[group]))
    query = match + f"WHERE {x}.g IN [{groups}] RETURN {ident} ORDER BY {x}.w, {x}.p, {x}.k"
    r, by = _run(matrix, path, query)
    assert r.error is None, (query, r.error)
    got = defaultdict(list)
    written = {(w, v.key) for w, v in matrix["written"][store]}
    for row in r.rows:
        cell = _cell_of(store, row[0])
        if cell in written:  # a SET writer's node or relationship whose SET was refused has no `p`
            got[cell[0]].append(cell[1])
    bad = []
    for writer in spec.WRITERS[store]:
        want = spec.order(store, writer, group)
        want_keys = [k for k in want.value if (writer, k) in written]
        if not want_keys:
            continue
        ok = got[writer] == want_keys
        _record(matrix, store=store, writer=writer, reader=f"order:{group}", path=path, executor=by, driver=DRIVER,
                value=group, got=got[writer], want=want_keys, source=want.source, ok=ok)
        bad += _judge(ok, (store, writer, f"order:{group}", path, group), by, got[writer],
                      f"{want_keys} [{want.source}]")
    assert not bad, _fail_table(bad)


@pytest.mark.parametrize("path", PATHS)
def test_an_ndjson_edge_plain_string_reads_as_4_8_0_read_it(matrix, path):
    """Spec 266 FR-023 (`ndjson_plain_string_480`): a plain string on an NDJSON edge line imports as 4.8.0 read it, so
    '7' is the integer 7, 'true' the boolean and '[1, 2]' the list. The matrix's readers leave these cells out."""
    r, _ = _run(matrix, path, f"MATCH (h {{node_id: '{RHUB}'}})-[r:R307]->(t) WHERE r.g = '{spec.NDJSON_480_GROUP}' "
                              "RETURN t.node_id, r.p")
    assert r.error is None, r.error
    got = {cell[1]: row[1] for row in r.rows if (cell := _cell_of("rel", row[0])) and cell[0] == "ndjson_edge"}
    bad = [f"{key}: {show(got.get(key, MISSING))}, documented {show(want)}" for key, want in spec.NDJSON_EDGE_480.items()
           if key not in got or not spec.same(got[key], want)]
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("path", PATHS)
def test_any_answers_a_boolean_alone_and_beside_a_column(matrix, path):
    """R307 (a), found by fixes50: `RETURN n.id, any(...)` answered '1' as text, and alone 1. openCypher: true."""
    for query in (f"MATCH (n {{node_id: '{HUB}'}}) RETURN any(x IN [1, 2] WHERE x = 1)",
                  f"MATCH (n {{node_id: '{HUB}'}}) RETURN n.node_id, any(x IN [1, 2] WHERE x = 1)",
                  f"MATCH (n {{node_id: '{HUB}'}}) RETURN n.node_id, all(x IN [1, 2] WHERE x > 0), "
                  "none(x IN [1, 2] WHERE x > 5), single(x IN [1, 2] WHERE x = 2)"):
        r, by = _run(matrix, path, query)
        assert r.error is None, (query, r.error)
        flags = r.rows[0][-1:] if "single" not in query else r.rows[0][1:]
        assert [show(f) for f in flags] == [show(True)] * len(flags), (query, path, by, DRIVER, r.rows)


#: R307 (b): by length, as openCypher's CIP2015-08-06-date-time ("Ordering", vendor/opencypher/cip/2.testable) defines
#: ORDER BY for durations: "normalising all components as if all years were 365.2425 days long, all months were
#: 30.436875 (1/12 year) days long, and all days were 24 hours long" (a month 2629746 s). The TCK has no duration
#: ORDER BY scenario; Temporal7 [6] holds equality per component, which ORDER BY does not decide. Equal lengths sort
#: by text (P1D before PT24H), so the order is total.
DURATIONS_BY_LENGTH = ["PT-1S", "PT0S", "PT1S", "PT1H", "PT1H30M", "P1D", "PT24H", "PT36H", "P1W", "P14D", "P1M",
                       "P1Y2M", "P2Y"]


@pytest.mark.parametrize("where", ["udf", "class"])
def test_duration_keys_sort_by_length(matrix, where):
    """R307 (b): ORDER BY over durations sorted by their text, so P1D came before PT1H. The SQL path's CY_SORT_KEY and
    the native executor's Graph.KG.Cypher.SortKey.Key are the same code (tests/unit/test_257_sort_key_class.py)."""
    import iris

    eng = matrix["engines"]["sql"]
    if where == "udf":
        cur = matrix["conn"].cursor()

        def key(d):
            cur.execute(f"SELECT {eng._ivg_schema}.CY_SORT_KEY(?, 'x')", [d])
            return cur.fetchone()[0]
    else:
        nat = iris.createIRIS(matrix["conn"])

        def key(d):
            return nat.classMethodValue("Graph.KG.Cypher.SortKey", "Key", d, "x")
    keys = {d: key(d) for d in DURATIONS_BY_LENGTH}
    assert all(k.startswith("k") for k in keys.values()), keys
    assert sorted(DURATIONS_BY_LENGTH, key=keys.get) == DURATIONS_BY_LENGTH, keys


@pytest.mark.parametrize("path", PATHS)
def test_durations_do_not_compare(matrix, path):
    """openCypher CIP2015-08-06-date-time: "Since Duration values are not comparable, the result of applying a
    comparison operator between two Duration values is null." Between two stored properties the range compares sort
    keys (CY_CMP, Exec.CmpKeys), which answered by text and, with the length key, would answer by length. Numbers in the
    same shape still compare (the control)."""
    pair = (f"MATCH (h {{node_id: '{HUB}'}})-[:HAS]->(a), (h)-[:HAS]->(b) WHERE a.w = 'cy_create' "
            "AND b.w = 'cy_create' AND a.k = $a AND b.k = $b ")
    for a, b, want in (("dP1D", "dPT36H", [None, None]), ("i0", "i7", [True, False])):
        r, by = _run(matrix, path, pair + "RETURN a.p < b.p, a.p > b.p", {"a": a, "b": b})
        assert r.error is None, r.error
        assert [[show(x) for x in row] for row in r.rows] == [[show(x) for x in want]], (a, b, path, by, DRIVER)
        r, by = _run(matrix, path, pair + "AND a.p < b.p RETURN count(*)", {"a": a, "b": b})
        assert r.error is None, r.error
        assert r.rows == [[0 if want[0] is None else 1]], (a, b, path, by, DRIVER, r.rows)


@pytest.mark.parametrize("path", PATHS)
def test_a_list_predicate_over_a_stored_nan_fails(matrix, path):
    """KNOWN_ISSUES: over a list built from a node property holding a Cypher-written NaN, the query fails -400."""
    query = (f"MATCH (h {{node_id: '{HUB}'}})-[:HAS]->(n) WHERE n.k = 'fnan' AND n.w = 'cy_set_p' "
             "RETURN any(e IN [n.p] WHERE e IS NOT NULL)")
    r, by = _run(matrix, path, query)
    assert r.error is not None and "Parsing error" in r.error, (path, by, DRIVER, r.error, r.rows)


#: R307: a quote-bearing string literal is one SQL literal (it was pasted unescaped: 'it\'s' failed, and a literal
#: could close its quote and add SQL). Nodes by hand: q1 "it's", q2 "plain", q3 "x' OR '1'='1".
QUOTED = {"q1": "it's", "q2": "plain", "q3": "x' OR '1'='1"}
QUOTE_CASES = [
    ("WHERE n.name = 'it\\'s'", ["q1"]),
    ("WHERE n.name = 'x\\' OR \\'1\\'=\\'1'", ["q3"]),
    ("WHERE n.name <> 'it\\'s'", ["q2", "q3"]),
    ("WHERE n.name STARTS WITH 'it\\''", ["q1"]),
    ("WHERE n.name CONTAINS '\\' OR'", ["q3"]),
    ("WHERE n.name IN ['it\\'s', 'nope']", ["q1"]),
    ("WHERE r.name = 'it\\'s'", ["q1"]),
    ("WHERE r.name = 'x\\' OR \\'1\\'=\\'1'", ["q3"]),
]


@pytest.fixture(scope="module")
def quoted(matrix):
    eng = matrix["engines"]["native"]
    hub = "ov_qhub"
    eng.create_node(hub, labels=["L307H"])
    for key, name in QUOTED.items():
        eng.create_node(f"ov_q_{key}", labels=["L307Q"], properties={"name": name})
        eng.create_edge(hub, "QHAS", f"ov_q_{key}", qualifiers={"name": name})
    with contextlib.suppress(Exception):
        matrix["conn"].commit()
    return hub


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("where,want", QUOTE_CASES, ids=[c[0] for c in QUOTE_CASES])
def test_a_quoted_literal_is_one_literal(matrix, quoted, path, where, want):
    q = f"MATCH (h {{node_id: '{quoted}'}})-[r:QHAS]->(n:L307Q) {where} RETURN n.node_id ORDER BY n.node_id"
    r, by = _run(matrix, path, q)
    assert r.error is None, (q, path, by, r.error)
    assert [row[0] for row in r.rows] == [f"ov_q_{k}" for k in want], (q, path, by, DRIVER)


@pytest.mark.parametrize("path", PATHS)
def test_a_quoted_inline_map_is_one_literal(matrix, quoted, path):
    r, by = _run(matrix, path, "MATCH (n:L307Q {name: 'it\\'s'}) RETURN n.node_id")
    assert r.error is None, r.error
    assert [row[0] for row in r.rows] == ["ov_q_q1"], (path, by, DRIVER)
