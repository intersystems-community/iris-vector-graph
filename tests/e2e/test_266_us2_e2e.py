"""Spec 266 T033: spec US2's acceptance scenarios 1-4 and quickstart "A relationship number survives a Cypher write".

The answers are openCypher's (spec.md US2; Neo4j's for the same statements): a relationship number written by Cypher
reads back and compares as that number, and a string with the same text stays a string. Each scenario uses labels of
its own run (``T266U2<tag>...``), so reruns never meet each other's rows.

Cells that fail on this branch before the Cypher writers and relationship readers change (T035, T038) are in
tests/e2e/typed266_us2_known_failures.json and run as strict xfails (see test_266_us2_edge_writers_e2e.py).

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_us2_e2e.py
"""

from __future__ import annotations

import json
import math
import os
import uuid
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]

KNOWN_PATH = Path(__file__).with_name("typed266_us2_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US2_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})


def _known(cid):
    task = KNOWN.get(cid)
    return [pytest.mark.xfail(strict=True, raises=AssertionError, reason=u2.WHY[task])] if task else []


def cell(cid, *args):
    return pytest.param(*args, id=cid, marks=_known(f"us2-{cid}"))


@pytest.fixture(scope="module")
def eng():
    conn = u2.connect()
    yield u2.engine(conn)
    conn.close()


def _label():
    return "T266U2" + uuid.uuid4().hex[:8]


def run(eng, query, params=None):
    result = eng.execute_cypher(query, params or {}, raise_on_error=True)
    return [list(r) for r in result["rows"]]


def same(got, want) -> bool:
    """openCypher equality of one answer, the kind included: 1 is not 1.0, '0.95' is not 0.95, NaN is NaN."""
    if isinstance(want, float):
        return type(got) is float and (got == want or (math.isnan(got) and math.isnan(want))) and (
            math.copysign(1.0, got) == math.copysign(1.0, want))
    return type(got) is type(want) and got == want


def assert_rows(got, want, what):
    ok = len(got) == len(want) and all(len(g) == len(w) and all(same(x, y) for x, y in zip(g, w))
                                       for g, w in zip(got, want))
    assert ok, f"{what}: answered {got!r}, openCypher answers {want!r}"


@pytest.fixture(scope="module")
def three(eng):
    """Scenario 1's relationships: p = 0.95 (a number), '0.95' and '.95' (strings), targets n, s1, s2."""
    lab = _label()
    run(eng, f"CREATE (s:{lab}S {{id: $s}}) "
             f"CREATE (s)-[:{lab}R {{p: 0.95}}]->(:{lab}T {{id: 'n'}}) "
             f"CREATE (s)-[:{lab}R {{p: '0.95'}}]->(:{lab}T {{id: 's1'}}) "
             f"CREATE (s)-[:{lab}R {{p: '.95'}}]->(:{lab}T {{id: 's2'}})", {"s": lab + "_s"})
    return lab


@pytest.mark.parametrize("where,params,want", [
    cell("s1-eq-number", "r.p = 0.95", {}, ["n"]),
    cell("s1-ne-number", "r.p <> 0.95", {}, ["s1", "s2"]),
    cell("s1-eq-string", "r.p = '0.95'", {}, ["s1"]),
    cell("s2-eq-param", "r.p = $v", {"v": 0.95}, ["n"]),
    cell("s2-lt", "r.p < 1.0", {}, ["n"]),
    cell("s2-le", "r.p <= 0.95", {}, ["n"]),
    cell("s2-gt", "r.p > 0.5", {}, ["n"]),
    cell("s2-ge", "r.p >= 0.95", {}, ["n"]),
    cell("s2-string-lt", "r.p < '1'", {}, ["s1", "s2"]),
])
def test_scenarios_1_and_2_a_filter_matches_by_kind(eng, three, where, params, want):
    lab = three
    got = run(eng, f"MATCH (:{lab}S)-[r:{lab}R]->(t) WHERE {where} RETURN t.id ORDER BY t.id", params)
    assert_rows(got, [[x] for x in want], f"WHERE {where}")


@pytest.mark.parametrize("shape", [cell("s2-inline", "inline")])
def test_scenario_2_the_inline_map_matches_by_kind(eng, three, shape):
    lab = three
    got = run(eng, f"MATCH (:{lab}S)-[r:{lab}R {{p: 0.95}}]->(t) RETURN t.id ORDER BY t.id")
    assert_rows(got, [["n"]], "-[r {p: 0.95}]->")


@pytest.mark.parametrize("shape", [cell("s2-with", "with")])
def test_scenario_2_a_with_alias_matches_by_kind(eng, three, shape):
    lab = three
    got = run(eng, f"MATCH (:{lab}S)-[r:{lab}R]->(t) WITH t, r.p AS s WHERE s = 0.95 RETURN t.id ORDER BY t.id")
    assert_rows(got, [["n"]], "WITH r.p AS s WHERE s = 0.95")


@pytest.mark.parametrize("expr,want", [
    cell("s3-1_0", "1.0", 1.0),
    cell("s3-1e20", "1e20", 1e20),
    cell("s3-1e-07", "1e-07", 1e-07),
    cell("s3-nan", "0.0 / 0.0", float("nan")),
    cell("s3-inf", "1.0 / 0.0", float("inf")),
    cell("s3-ninf", "-1.0 / 0.0", float("-inf")),
])
def test_scenario_3_set_keeps_a_float_a_float(eng, expr, want):
    lab = _label()
    run(eng, f"CREATE (:{lab}A {{id: $a}})-[:{lab}R]->(:{lab}B {{id: $b}})", {"a": lab + "a", "b": lab + "b"})
    run(eng, f"MATCH (:{lab}A)-[r:{lab}R]->() SET r.w = {expr}")
    assert_rows(run(eng, f"MATCH (:{lab}A)-[r:{lab}R]->() RETURN r.w"), [[want]], f"SET r.w = {expr}; RETURN r.w")


@pytest.mark.parametrize("a,b,want", [
    cell("s4-int", 2, 3, 5),
    cell("s4-float", 1.5, 2.5, 4.0),
    cell("s4-mixed", 2, 0.5, 2.5),
])
def test_scenario_4_a_sum_is_stored_with_its_kind(eng, a, b, want):
    import iris

    lab = _label()
    ids = {"x": lab + "a", "y": lab + "b"}
    run(eng, f"CREATE (:{lab}A {{id: $x}})-[:{lab}R {{a: $a, b: $b}}]->(:{lab}B {{id: $y}})", {**ids, "a": a, "b": b})
    run(eng, f"MATCH (:{lab}A)-[r:{lab}R]->() SET r.total = r.a + r.b")
    assert_rows(run(eng, f"MATCH (:{lab}A)-[r:{lab}R]->() RETURN r.total"), [[want]], "RETURN r.total")
    leaves, marker = u2.row_of(eng.conn, iris.createIRIS(eng.conn), None, ids["x"], f"{lab}R", ids["y"])
    assert leaves.get("total") == u2.expected_leaf(want), f"stored total {leaves.get('total')}"


@pytest.mark.parametrize("step", [cell("quickstart", "quickstart")])
def test_quickstart_a_relationship_number_survives_a_cypher_write(eng, step):
    lab = _label()
    S, R, T = f"{lab}S", f"{lab}R", f"{lab}T"
    run(eng, f"CREATE (:{S} {{id: 's'}})-[:{R} {{p: 0.95}}]->(:{T} {{id: 'a'}})")
    run(eng, f"MATCH (s:{S} {{id: 's'}}) CREATE (s)-[:{R} {{p: '0.95'}}]->(:{T} {{id: 'b'}})")
    assert_rows(run(eng, f"MATCH (:{S})-[r:{R}]->(t) WHERE r.p = 0.95 RETURN t.id"), [["a"]], "WHERE r.p = 0.95")
    assert_rows(run(eng, f"MATCH (:{S})-[r:{R}]->(t) RETURN t.id, r.p ORDER BY t.id"),
                [["a", 0.95], ["b", "0.95"]], "RETURN t.id, r.p")
