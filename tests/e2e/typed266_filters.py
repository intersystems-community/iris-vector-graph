"""The spec 266 SC-002 filter matrix (T010): FR-007's filters x value kinds x nodes and relationships, default graph and
a named graph. Read by tests/e2e/test_266_filter_matrix_e2e.py and, for its statements, by
tests/unit/test_266_no_old_readers.py.

One entity per T002 case (tests/fixtures/typed_values.py) holds the case's value as property ``p``: a node written by
``create_node`` (N1), a relationship by ``create_edge(qualifiers=)`` (E1). Which writer keeps which kind is the SC-001
matrix's question; a value the writer refuses (``create_edge`` refuses NaN and the infinities) is not in the expected
rows here, and SC-001 lists the refusal.

A cell is one statement; its answer is the set (or, for ``ORDER BY``, the sequence) of entity ids it returns, and the
expected answer comes from tests/fixtures/cypher_compare.py (the TCK's rules) over the values written:

* ``cmp``: ``WHERE x.p <op> <probe>`` for ``=``, ``<>``, ``<``, ``<=``, ``>``, ``>=``, with the probe a literal, a
  ``$param``, or compared as a ``WITH`` column;
* ``in``: ``x.p IN [<probe>]`` and ``x.p IN $list``;
* ``map``: the inline map ``(n:T266F {p: <probe>})`` / ``[r:T266FR {p: <probe>}]``, literal and ``$param``;
* ``order``: ``ORDER BY x.p``, ``ORDER BY x.p DESC`` and ``ORDER BY`` a ``WITH`` column;
* ``distinct``: ``RETURN DISTINCT x.p`` and ``WITH DISTINCT x.p``;
* ``group``: ``RETURN x.p, count(*)`` and the same grouped by a ``WITH``: one row per openCypher value, each counting
  the entities that hold it (1 and 1.0 one group, 'true' and true two);
* ``value``: a comparison as a returned value (spec 266 census item 22), ``RETURN x.p <op> <probe> AS v`` with a
  literal or a ``$param``, the same through a ``WITH`` and inside a map (``{k: x.p <op> <probe>}``), for ``=``, ``<>``
  and ``IN``: one row per entity, its value openCypher's true, false or null.

Each node cell runs on two surfaces: ``sql`` (the engine with ``native_cypher=False``) and ``native`` (the native
executor; the statement matches the run's own label, ``native_label``, in place of the id prefix, so the planner takes
it). On the native surface a cell the planner takes (``NATIVE_FORMS`` with a string probe, the values it plans) must
run natively; any other runs on the SQL path, and both must answer openCypher's rows: Exec's typed comparison and the
SQL twin CY_JCMP_T are one method (Graph.KG.Cypher.TypedCmp.Cmp). Beside the T002 cases the node store holds
``LEDGER_FLOATS``: a float stored as the typed ledger stores one, its FloatText with the marker F.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Tuple

from tests.fixtures import cypher_compare as cc
from tests.fixtures.typed_values import CASE_BY_ID, CASES, LONG_263_A, LONG_CASES, ORACLE, Oracle, mismatch

LABEL = "T266F"
REL = "T266FR"
GRAPHS = (None, "g266f")
OPS = ("=", "<>", "<", "<=", ">", ">=")
#: a comparison as a returned value: the forms and their operators (IN against a one-element list)
VALUE_FORMS = ("value_return", "value_return_param", "value_with", "value_map")
VALUE_OPS = ("=", "<>", "IN")
_NAN = float("nan")

#: (id, Cypher literal, the value a $param sends): one of each kind, the strings that spell another kind, and null
PROBES: Tuple[Tuple[str, str, Any], ...] = (
    ("int_1", "1", 1), ("float_1_0", "1.0", 1.0), ("float_0_95", "0.95", 0.95), ("float_1e20", "1e20", 1e20),
    ("float_nan", "0.0 / 0.0", _NAN), ("bool_true", "true", True), ("bool_false", "false", False),
    ("str_true", "'true'", "true"), ("str_1", "'1'", "1"), ("str_0_95", "'0.95'", "0.95"), ("str_inf", "'inf'", "inf"),
    ("str_empty", "''", ""), ("str_list", "'[1, 2]'", "[1, 2]"), ("str_a", "'a'", "a"), ("list_12", "[1, 2]", [1, 2]),
    ("map_a1", "{a: 1}", {"a": 1}), ("null", "null", None),
    # 263 characters (a $ListBuild type probe read its second byte as a $DOUBLE's): equal to str_263_a only
    ("str_263_a", f"'{LONG_263_A}'", LONG_263_A),
)
PROBE_BY_ID = {p[0]: p for p in PROBES}
SURFACES = ("sql", "native")
#: the forms the native planner takes, with a string probe where the form has one
NATIVE_FORMS = ("cmp_literal", "cmp_param", "map_literal", "map_param", "order_asc", "order_desc", "distinct", "group",
                "group_with")
#: (case id, value): node floats stored as the typed ledger stores them, FloatText (repr) with the marker F
LEDGER_FLOATS: Tuple[Tuple[str, float], ...] = (
    ("lf_0_95", 0.95), ("lf_1_0", 1.0), ("lf_neg0", -0.0), ("lf_1e20", 1e20), ("lf_nan", _NAN),
    ("lf_inf", float("inf")),
)


def float_text(v: float) -> str:
    """A float's FloatText: `repr`, and nan, inf, -inf."""
    return "nan" if v != v else ("inf" if v > 0 else "-inf") if v in (float("inf"), float("-inf")) else repr(v)


class WrongRows(AssertionError):
    """The statement returned other rows (or another order) than openCypher's."""


class StatementFailed(Exception):
    """The statement raised or answered an error."""


@dataclass(frozen=True)
class Cell:
    store: str  # "node" | "edge"
    graph: Optional[str]
    form: str  # cmp_literal, cmp_param, cmp_with, in_literal, in_param, map_literal, map_param, order_asc, ...
    op: str = ""  # cmp and value forms
    probe: str = ""  # cmp, in, map and value forms
    surface: str = "sql"  # "sql" | "native"

    @property
    def id(self) -> str:
        parts = [self.store, self.form] + ([self.op] if self.op else []) + ([self.probe] if self.probe else [])
        return "-".join(parts + ["named" if self.graph else "default"] + (["native"] if self.surface == "native" else []))

    @property
    def native_planned(self) -> bool:
        """Whether the native planner takes the cell: one of NATIVE_FORMS, with a string probe if it has one."""
        if self.surface != "native" or self.form not in NATIVE_FORMS:
            return False
        return not self.probe or isinstance(PROBE_BY_ID[self.probe][2], str)


def cells() -> List[Cell]:
    out = []
    for store in ("node", "edge"):
        for g in GRAPHS:
            for form in ("cmp_literal", "cmp_param", "cmp_with"):
                out += [Cell(store, g, form, op, p[0]) for op in OPS for p in PROBES]
            for form in ("in_literal", "in_param", "map_literal", "map_param"):
                out += [Cell(store, g, form, "", p[0]) for p in PROBES]
            out += [Cell(store, g, f) for f in ("order_asc", "order_desc", "order_with", "distinct", "distinct_with",
                                                     "group", "group_with")]
            out += [Cell(store, g, f, op, p[0]) for f in VALUE_FORMS for op in VALUE_OPS for p in PROBES]
    out += [Cell(c.store, c.graph, c.form, c.op, c.probe, "native") for c in list(out) if c.store == "node"]
    return out


def native_label(tag: str, graph: Optional[str]) -> str:
    """The second label of the run's nodes in one graph, which the native surface's statements match."""
    return f"{LABEL}{tag}{'N' if graph else 'D'}"


def prefix(tag: str, store: str, graph: Optional[str]) -> str:
    """The id prefix of one store's and graph's entities (a relationship's endpoint ids hold it too)."""
    return f"{tag}f{'n' if graph else 'd'}_{store[0]}_"


def entity(tag: str, store: str, graph: Optional[str], case_id: str) -> str:
    """The id a cell returns for a case: the node's, or the relationship's start node's."""
    return prefix(tag, store, graph) + case_id + ("_a" if store == "edge" else "")


def _match(cell: Cell, inline: str = "", tag: str = "") -> Tuple[str, str]:
    """``(MATCH ..., the variable holding p)`` for the cell's store; on the native surface the MATCH has no WHERE."""
    if cell.surface == "native":
        return f"MATCH (n:{native_label(tag, cell.graph)}{inline})", "n"
    if cell.store == "node":
        return f"MATCH (n:{LABEL}{inline}) WHERE n.node_id STARTS WITH $t", "n"
    return f"MATCH (a:{LABEL})-[r:{REL}{inline}]->(b) WHERE a.node_id STARTS WITH $t", "r"


def _id(cell: Cell) -> str:
    return "n.node_id" if cell.store == "node" else "a.node_id"


def statement(cell: Cell, tag: str) -> Tuple[str, Dict[str, Any]]:
    """The cell's Cypher and parameters (``$t`` is the run's id prefix)."""
    use = f"USE GRAPH '{cell.graph}' " if cell.graph else ""
    params: Dict[str, Any] = {"t": prefix(tag, cell.store, cell.graph)}
    lit = value = None
    if cell.probe:
        _pid, lit, value = PROBE_BY_ID[cell.probe]
    f = cell.form
    if f.startswith("map_"):
        params.update({"v": value} if f == "map_param" else {})
        m, _x = _match(cell, " {p: " + ("$v" if f == "map_param" else lit) + "}", tag)
        return use + f"{m} RETURN {_id(cell)}", params
    m, x = _match(cell, tag=tag)
    if f.startswith("value_"):
        probe = lit
        if f == "value_return_param":
            params["v"] = [value] if cell.op == "IN" else value
            probe = "$v"
        cmp = f"{x}.p IN {probe if probe == '$v' else '[' + probe + ']'}" if cell.op == "IN" else f"{x}.p {cell.op} {probe}"
        if f == "value_with":
            return use + f"{m} WITH {_id(cell)} AS i, {cmp} AS v RETURN i, v", params
        if f == "value_map":
            return use + f"{m} RETURN {_id(cell)} AS i, {{k: {cmp}}} AS v", params
        return use + f"{m} RETURN {_id(cell)} AS i, {cmp} AS v", params
    kw = "WHERE" if cell.surface == "native" else "AND"
    if f == "cmp_literal":
        return use + f"{m} {kw} {x}.p {cell.op} {lit} RETURN {_id(cell)}", params
    if f == "cmp_param":
        params["v"] = value
        return use + f"{m} {kw} {x}.p {cell.op} $v RETURN {_id(cell)}", params
    if f == "cmp_with":
        params["v"] = value
        return use + f"{m} WITH {_id(cell)} AS i, {x}.p AS w WHERE w {cell.op} $v RETURN i", params
    if f == "in_literal":
        return use + f"{m} {kw} {x}.p IN [{lit}] RETURN {_id(cell)}", params
    if f == "in_param":
        params["v"] = [value]
        return use + f"{m} {kw} {x}.p IN $v RETURN {_id(cell)}", params
    if f == "order_asc":
        return use + f"{m} RETURN {_id(cell)} ORDER BY {x}.p", params
    if f == "order_desc":
        return use + f"{m} RETURN {_id(cell)} ORDER BY {x}.p DESC", params
    if f == "order_with":
        return use + f"{m} WITH {_id(cell)} AS i, {x}.p AS w RETURN i ORDER BY w", params
    if f == "distinct":
        return use + f"{m} RETURN DISTINCT {x}.p AS v", params
    if f == "distinct_with":
        return use + f"{m} WITH DISTINCT {x}.p AS v RETURN v", params
    if f == "group":
        return use + f"{m} RETURN {x}.p AS v, count(*) AS c", params
    if f == "group_with":
        return use + f"{m} WITH {x}.p AS v, count(*) AS c RETURN v, c", params
    raise ValueError(f"no form {f!r}")


def statements(tag: str = "t266") -> Iterator[Tuple[str, Dict[str, Any]]]:
    for cell in cells():
        yield statement(cell, tag)


def _selects(cell: Cell, value: Any) -> bool:
    _pid, _lit, probe = PROBE_BY_ID[cell.probe]
    if cell.form.startswith("cmp_"):
        return cc.compare(cell.op, value, probe) is True
    if cell.form.startswith("in_"):
        return cc.in_list(value, [probe]) is True
    return cc.equals(value, probe) is True  # an inline map is an equality (TCK Match1 [4], Match2 [5])


def expected_values(cell: Cell, written: Dict[str, Any]) -> Dict[str, Optional[bool]]:
    """``{entity id: openCypher's true, false or null}`` of a value cell's comparison over ``written``."""
    probe = PROBE_BY_ID[cell.probe][2]
    if cell.op == "IN":
        return {eid: cc.in_list(v, [probe]) for eid, v in written.items()}
    return {eid: cc.compare(cell.op, v, probe) for eid, v in written.items()}


def expected_ids(cell: Cell, written: Dict[str, Any]) -> set:
    """The ids a filter cell returns, from ``{entity id: value written}`` (null: no ``p``)."""
    return {eid for eid, v in written.items() if _selects(cell, v)}


def oracle(case_id: str) -> Oracle:
    """openCypher's reading of a case: the T002 oracle's, and for a ledger float the float it holds."""
    if case_id in ORACLE:
        return ORACLE[case_id]
    value = dict(LEDGER_FLOATS)[case_id]
    return Oracle(case_id, "float", value, True, "FLOAT", "a ledger float (data-model.md: FloatText, marker F)")


def judge(cell: Cell, rows: List[list], written: Dict[str, Any], case_of: Dict[str, str]) -> None:
    """Raise WrongRows unless `rows` are openCypher's for `cell` over `written` (``case_of``: entity id -> case)."""
    f = cell.form
    if f.startswith("value_"):
        want = expected_values(cell, written)
        ids = [r[0] for r in rows]
        if sorted(ids) != sorted(want):
            extra = sorted(case_of.get(i, i) for i in set(ids) - set(want))
            lost = sorted(case_of[i] for i in set(want) - set(ids))
            raise WrongRows(f"{cell.id}: rows for {extra} too, none for {lost}"
                            + (" (rows repeat)" if len(ids) != len(set(ids)) else ""))
        wrong = []
        for i, v in rows:
            if f == "value_map":
                v = v.get("k", "no key k") if isinstance(v, dict) and set(v) == {"k"} else ("not {k: ...}", v)
            w = want[i]
            if not ((w is None and v is None) or (type(v) is bool and v == w)):
                wrong.append((case_of[i], v, w))
        if wrong:
            raise WrongRows(f"{cell.id}: (case, got, openCypher's) {sorted(wrong, key=str)!r:.220}")
        return
    if f.startswith("order_"):
        got = [r[0] for r in rows]
        keys = [cc.order_key(written[i]) for i in got if i in written]
        want = sorted(keys, reverse=(f == "order_desc"))
        if sorted(got) != sorted(written) or keys != want:
            order = [case_of.get(i, i) for i in got]
            # the first place the order leaves openCypher's, so a truncated outcome still names the misplaced cases
            at = next((k for k, (a, b) in enumerate(zip(keys, want)) if a != b), len(keys))
            raise WrongRows(f"{cell.id}: order leaves openCypher's at {at}: {order[max(at - 1, 0):at + 4]}; "
                            f"{len(got)} rows for {len(written)}; order {order}")
        return
    if f.startswith(("distinct", "group")):
        got = [r[0] for r in rows]
        counts = [r[1] for r in rows] if f.startswith("group") else [None] * len(rows)
        classes: List[List[str]] = []
        for eid, v in written.items():
            for c in classes:
                if cc.equivalent(written[c[0]], v):
                    c.append(eid)
                    break
            else:
                classes.append([eid])
        hit = [False] * len(classes)
        stray, miscount = [], []
        for g, n in zip(got, counts):
            for k, c in enumerate(classes):
                if not hit[k] and any(not mismatch(g, oracle(case_of[e])) for e in c):
                    hit[k] = True
                    if n is not None and n != len(c):
                        miscount.append((case_of[c[0]], n, len(c)))
                    break
            else:
                stray.append(g)
        if miscount:
            raise WrongRows(f"{cell.id}: counts (case, got, want) {miscount!r:.200}")
        if stray or not all(hit):
            missing = [[case_of[e] for e in c] for k, c in enumerate(classes) if not hit[k]]
            raise WrongRows(f"{cell.id}: {len(got)} rows for {len(classes)} values; not openCypher's: {stray!r:.200}; "
                            f"no row for {missing}")
        return
    got_ids = [r[0] for r in rows]
    want = expected_ids(cell, written)
    if sorted(got_ids) != sorted(want):
        extra = sorted(case_of.get(i, i) for i in set(got_ids) - want)
        lost = sorted(case_of[i] for i in want - set(got_ids))
        dup = len(got_ids) != len(set(got_ids))
        raise WrongRows(f"{cell.id}: matched {extra} too, missed {lost}" + (" (rows repeat)" if dup else ""))


#: the values the matrix writes: every T002 case
#: every value case, and the strings of 255+ bytes (LONG_CASES)
WRITTEN_CASES = tuple(c.id for c in CASES + LONG_CASES)
VALUE_OF = {c: CASE_BY_ID[c].value for c in WRITTEN_CASES}
