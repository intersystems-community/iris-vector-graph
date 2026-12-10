"""Spec 266 T072b (SC-003), with T040's and T041's open shapes: every example of the KNOWN_ISSUES entries the spec's
Background table names, run as the entry wrote it, answers as openCypher does on a typed namespace.

The entries (docs/KNOWN_ISSUES.md as of 357c8c06) and where each example is run here:

* "A Cypher-written relationship number is stored as JSON text": ``test_a_cypher_relationship_number_is_a_json_number``
  (the stored qualifiers bytes, then the reads and the filter);
* "A property cannot tell a number from a string that spells it": the filter shapes on nodes and relationships, the
  ``ORDER BY`` of ``'10'`` and ``'9'``, and the arithmetic over a stored ``'7'`` (US3 scenario 2, the quickstart's
  "Sorting reads the type; arithmetic reads the text");
* "A string 'inf' is an infinity to a number filter": US3 scenario 3;
* "A value written through the ledger is stored as its text": tests/e2e/test_266_us4_e2e.py
  (``test_quickstart_the_ledger_keeps_types`` and US4's scenarios; the ledger is namespace-wide state, so it runs in
  US4's own namespace);
* "A stored string that spells a boolean, a list or a map reads as one": each string through ``RETURN``, ``get_node()``,
  ``properties()``, ``collect()`` and a ``WITH`` column, ``size()`` and ``+`` (US3 scenario 5), and the ``ORDER BY`` of a
  string the query builds;
* "A boolean in an equality also matches a stored '1' or 'True'": every equality shape it lists, the ``UNWIND`` element
  among them (T041; US3 scenario 4);
* "``+`` of a number-looking string and a list read from a stored property": ``n.l + n.s``.

The expected answers are written here from openCypher's rules (tests/fixtures/cypher_compare.py for the comparisons),
never taken from IVG. Each read runs on the SQL route (``native_cypher=False``) and on the engine's default.

    IVG_NS_IVG470TUS=IVG470TUS pytest tests/e2e/test_266_known_issues_examples_e2e.py
"""

from __future__ import annotations

import json
import math
import os
import uuid
from typing import Any, List

import pytest

from tests.e2e import ns262, scratch_vars
from tests.fixtures import cypher_compare as cc

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
ROUTES = ("sql", "native")


def same(got: Any, want: Any) -> bool:
    """Equal values of the same kinds: 1 is no True and 1.0 no 1 here (Python's == says they are)."""
    if isinstance(want, bool) or isinstance(got, bool):
        return type(got) is type(want) and got == want
    if isinstance(want, float) and math.isnan(want):
        return isinstance(got, float) and math.isnan(got)
    if isinstance(want, (int, float, str)) or want is None:
        return type(got) is type(want) and got == want
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return isinstance(got, dict) and set(got) == set(want) and all(same(got[k], want[k]) for k in want)
    raise TypeError(type(want).__name__)


def test_the_judge_tells_kinds_apart():
    assert same([1, "1", True, 0.95], [1, "1", True, 0.95])
    assert not same(1, True) and not same(1.0, 1) and not same("1", 1) and not same({"a": 1}, {"a": 1.0})


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    eng = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS)
    assert eng._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    engines = {"native": eng, "sql": IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)}
    tag = f"KX{uuid.uuid4().hex[:8]}"
    yield {"conn": conn, "eng": eng, "engines": engines, "tag": tag}
    conn.close()


def run(world, route: str, query: str, params=None) -> List[list]:
    res = world["engines"][route].execute_cypher(query, params or {})
    assert not res.error, f"{query}: {str(res.error)[:300]}"
    return [list(r) for r in res.rows]


def write(world, query: str, params=None) -> None:
    res = world["eng"].execute_cypher(query, params or {})
    assert not res.error, f"{query}: {str(res.error)[:300]}"
    world["conn"].commit()


# ---------------------------------------------------------------------------------- relationship numbers


@pytest.fixture(scope="module")
def scored(world):
    """A hub with three relationships: the number 0.95 (create_edge), the strings '.95' and '0.95' (Cypher)."""
    t, eng = world["tag"], world["eng"]
    hub = f"{t}_sc"
    assert eng.create_node(hub, labels=[f"{t}Scorer"])
    for q in ("q1", "q2", "q3"):
        assert eng.create_node(f"{t}_{q}", labels=[f"{t}Answer"])
    assert eng.create_edge(hub, "SCORED", f"{t}_q1", qualifiers={"score": 0.95})
    for q, s in (("q2", ".95"), ("q3", "0.95")):
        write(world, "MATCH (a {node_id: $a}), (b {node_id: $b}) CREATE (a)-[:SCORED {score: $s}]->(b)",
              {"a": hub, "b": f"{t}_{q}", "s": s})
    return hub


def test_a_cypher_relationship_number_is_a_json_number(world):
    t = world["tag"]
    a, b, c = f"{t}_jn_a", f"{t}_jn_b", f"{t}_jn_c"
    write(world, f"CREATE (:{t}J {{node_id: $a}})-[:{t}JR {{p: 0.95}}]->(:{t}J {{node_id: $b}})", {"a": a, "b": b})
    write(world, f"MATCH (x {{node_id: $a}}) CREATE (x)-[:{t}JR {{p: '0.95'}}]->(:{t}J {{node_id: $c}})",
          {"a": a, "c": c})
    cur = world["conn"].cursor()
    cur.execute("SELECT o_id, qualifiers FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? ORDER BY o_id", [a, f"{t}JR"])
    stored = {o: json.loads(q) for o, q in cur.fetchall()}
    assert same(stored, {b: {"p": 0.95}, c: {"p": "0.95"}}), stored
    for route in ROUTES:
        m = f"MATCH (x {{node_id: $a}})-[r:{t}JR]->(y) "
        assert same(run(world, route, m + "RETURN y.node_id, r.p, properties(r) ORDER BY y.node_id", {"a": a}),
                    [[b, 0.95, {"p": 0.95}], [c, "0.95", {"p": "0.95"}]])
        assert run(world, route, m + "WHERE r.p = 0.95 RETURN y.node_id", {"a": a}) == [[b]]


#: (relationship filter, the answers it matches by openCypher's rules)
SCORE_FILTERS = [
    ("WHERE r.score = 0.95", ["q1"]),
    ("WHERE r.score = $v", ["q1"]),
    ("WHERE r.score <> 0.95", ["q2", "q3"]),
    ("WHERE r.score = '.95'", ["q2"]),
    ("WHERE r.score = '0.95'", ["q3"]),
    ("WITH q, r.score AS s WHERE s = 0.95", ["q1"]),
]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("flt, want", SCORE_FILTERS, ids=[f for f, _w in SCORE_FILTERS])
def test_a_relationship_number_filter_matches_only_the_number(world, scored, route, flt, want):
    t = world["tag"]
    q = f"MATCH (:{t}Scorer {{node_id: $h}})-[r:SCORED]->(q) {flt} RETURN q.node_id ORDER BY q.node_id"
    assert run(world, route, q, {"h": scored, "v": 0.95}) == [[f"{t}_{x}"] for x in want]


@pytest.mark.parametrize("route", ROUTES)
def test_the_scored_block_answers_as_its_entry_says(world, scored, route):
    """KNOWN_ISSUES "A relationship string written before 4.9.0 reads as the number it spells": its 4.9.0 block."""
    t = world["tag"]
    m = f"MATCH (:{t}Scorer {{node_id: $h}})-[r:SCORED]->(q) "
    assert same(run(world, route, m + "RETURN q.node_id, r.score ORDER BY q.node_id", {"h": scored}),
                [[f"{t}_q1", 0.95], [f"{t}_q2", ".95"], [f"{t}_q3", "0.95"]])
    assert run(world, route, m + "RETURN properties(r).score ORDER BY q.node_id", {"h": scored})[0] == [0.95]


@pytest.mark.parametrize("route", ROUTES)
def test_an_inline_relationship_map_matches_only_the_number(world, scored, route):
    t = world["tag"]
    q = f"MATCH (:{t}Scorer {{node_id: $h}})-[r:SCORED {{score: 0.95}}]->(q) RETURN q.node_id"
    assert run(world, route, q, {"h": scored}) == [[f"{t}_q1"]]


# ---------------------------------------------------------------------------------- node strings and numbers


@pytest.fixture(scope="module")
def nodes(world):
    """One node per value under property p, each written by create_node, and one per value written by Cypher."""
    t, eng = world["tag"], world["eng"]
    values = {"num": 0.95, "dot": ".95", "str": "0.95", "ten": "10", "nine": "9", "seven": "7", "a7": "a7",
              "empty": "", "inf_s": "inf", "inf_f": math.inf, "tru_s": "true", "fal_s": "false", "lst_s": "[1, 2]",
              "map_s": '{"a": 1}', "nul": "\x00"}
    for k, v in values.items():
        assert eng.create_node(f"{t}_n_{k}", labels=[f"{t}N"], properties={"p": v})
        write(world, f"CREATE (:{t}C {{node_id: $id, p: $v}})", {"id": f"{t}_c_{k}", "v": v})
    return values


NODE_FILTERS = [
    ("n.p = 0.95", ["num"]),
    ("n.p = $v", ["num"]),
    ("n.p <> 0.95", None),  # every other node: computed below
    ("n.p = '.95'", ["dot"]),
    ("n.p >= $inf", ["inf_f"]),
    ("n.p > -1e308", ["inf_f", "num"]),
]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("label", ["N", "C"])
@pytest.mark.parametrize("flt, want", NODE_FILTERS, ids=[f for f, _w in NODE_FILTERS])
def test_a_node_number_filter_matches_only_numbers(world, nodes, route, label, flt, want):
    """US3 scenario 3 among them: a stored 'inf' matches no number filter, a stored infinity does."""
    t = world["tag"]
    if want is None:
        want = [k for k, v in nodes.items() if cc.compare("<>", v, 0.95) is True]
    q = f"MATCH (n:{t}{label}) WHERE {flt} RETURN n.node_id"
    got = sorted(r[0] for r in run(world, route, q, {"v": 0.95, "inf": math.inf}))
    prefix = f"{t}_{label.lower()}_"
    assert got == sorted(prefix + k for k in want)


#: Arithmetic and size() read the stored text, not its marker: 4.9.0 answers as 4.8.0 did (measured 2026-12-10 on both)
_READS_THE_TEXT = pytest.mark.xfail(strict=True, reason="next release: KNOWN_ISSUES 'Arithmetic and size() read a "
                                    "stored string that spells a number, a list or a map as one'")

#: (expression over a stored string, openCypher's answer); US3 scenarios 2 and 5
STRING_EXPRESSIONS = [
    pytest.param("seven", "n.p + 1", "71", marks=_READS_THE_TEXT, id="seven:n.p + 1"),
    pytest.param("a7", "n.p + 1", "a71", id="a7:n.p + 1"),
    pytest.param("empty", "n.p + 1", "1", marks=_READS_THE_TEXT, id="empty:n.p + 1"),
    pytest.param("lst_s", "n.p + 1", "[1, 2]1", marks=_READS_THE_TEXT, id="lst_s:n.p + 1"),
    pytest.param("lst_s", "size(n.p)", 6, marks=_READS_THE_TEXT, id="lst_s:size(n.p)"),
    pytest.param("tru_s", "size(n.p)", 4, marks=_READS_THE_TEXT, id="tru_s:size(n.p)"),
    pytest.param("map_s", "size(n.p)", 8, marks=_READS_THE_TEXT, id="map_s:size(n.p)"),
]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("label", ["N", "C"])
@pytest.mark.parametrize("key, expr, want", STRING_EXPRESSIONS)
def test_arithmetic_and_size_read_a_stored_string_as_a_string(world, nodes, route, label, key, expr, want):
    t = world["tag"]
    q = f"MATCH (n {{node_id: $id}}) RETURN {expr}"
    assert same(run(world, route, q, {"id": f"{t}_{label.lower()}_{key}"}), [[want]])


@_READS_THE_TEXT
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("label", ["N", "C"])
def test_a_stored_string_times_two_raises(world, nodes, route, label):
    """US3 scenario 2: openCypher raises TypeError for '7' * 2."""
    t = world["tag"]
    q = "MATCH (n {node_id: $id}) RETURN n.p * 2"
    try:
        res = world["engines"][route].execute_cypher(q, {"id": f"{t}_{label.lower()}_seven"})
    except Exception as ex:  # noqa: BLE001 - the raise is the answer; its kind is checked below
        assert "TypeError" in type(ex).__name__ or "type" in str(ex).lower(), ex
        return
    assert res.error, f"'7' * 2 answered {res.rows}, openCypher raises TypeError"


#: the strings the "spells a boolean, a list or a map" entry names, each read back as itself
STRINGS = ["tru_s", "fal_s", "lst_s", "map_s", "dot", "str"]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("label", ["N", "C"])
def test_a_stored_string_reads_as_the_string_through_every_reader(world, nodes, route, label):
    t = world["tag"]
    for key in STRINGS + ["nul"]:
        nid, want = f"{t}_{label.lower()}_{key}", nodes[key]
        assert same(run(world, route, "MATCH (n {node_id: $id}) RETURN n.p", {"id": nid}), [[want]]), key
        assert same(run(world, route, "MATCH (n {node_id: $id}) WITH n.p AS x RETURN x", {"id": nid}), [[want]]), key
        if key == "nul":  # inside a list or map NUL reads as '' (KNOWN_ISSUES, the NUL entry, next release)
            continue
        assert same(run(world, route, "MATCH (n {node_id: $id}) RETURN properties(n).p, collect(n.p)", {"id": nid}),
                    [[want, [want]]]), key
    for key in STRINGS:
        got = world["eng"].get_node(f"{t}_{label.lower()}_{key}")
        assert same(got.get("p"), nodes[key]), (key, got)


@pytest.mark.parametrize("route", ROUTES)
def test_the_note_block_answers_as_its_entry_says(world, route):
    """KNOWN_ISSUES "A string written before 4.9.0 that spells a boolean, a list or a map reads as one": its block."""
    t = world["tag"]
    nid = f"{t}_note1"
    if world["eng"].get_node(nid) is None:
        assert world["eng"].create_node(nid, labels=[f"{t}Note"], properties={"text": "[1, 2]", "tags": ["a", "b"]})
    q = f"MATCH (n:{t}Note {{node_id: $id}}) RETURN n.text, n.tags"
    assert same(run(world, route, q, {"id": nid}), [["[1, 2]", ["a", "b"]]])


@pytest.mark.parametrize("route", ROUTES)
def test_order_by_sorts_stored_strings_as_text(world, nodes, route):
    """The quickstart's "Sorting reads the type": '10' before '9'."""
    t = world["tag"]
    q = f"MATCH (n:{t}C) WHERE n.node_id IN $ids RETURN n.p ORDER BY n.p"
    assert run(world, route, q, {"ids": [f"{t}_c_nine", f"{t}_c_ten"]}) == [["10"], ["9"]]


@pytest.mark.xfail(strict=True, reason="next release: KNOWN_ISSUES' paragraph on the sort of a string the query builds (4.8.0 sorts so too)")
@pytest.mark.parametrize("route", ROUTES)
def test_order_by_sorts_a_query_built_string_as_text(world, route):
    """KNOWN_ISSUES' paragraph on the sort of a string the query builds."""
    got = run(world, route, "UNWIND ['7', '10', 'a', '[1]'] AS v RETURN v ORDER BY v")
    assert got == [["10"], ["7"], ["[1]"], ["a"]]


# ---------------------------------------------------------------------------------- booleans


@pytest.fixture(scope="module")
def flags(world):
    t, eng = world["tag"], world["eng"]
    values = {"b_true": True, "s_1": "1", "s_True": "True", "s_true": "true", "b_false": False, "s_0": "0",
              "s_False": "False"}
    for k, v in values.items():
        assert eng.create_node(f"{t}_f_{k}", labels=[f"{t}F"], properties={"p": v})
    return values


#: the equality shapes "A boolean in an equality also matches a stored '1' or 'True'" lists (US3 scenario 4, T041)
BOOL_SHAPES = {
    "literal": ("MATCH (n:{L}) WHERE n.p = {b} RETURN n.node_id", {}),
    "inline_map": ("MATCH (n:{L} {{p: {b}}}) RETURN n.node_id", {}),
    "param": ("MATCH (n:{L}) WHERE n.p = $b RETURN n.node_id", None),
    "unwind": ("UNWIND [{b}] AS e MATCH (n:{L}) WHERE n.p = e RETURN n.node_id", {}),
    "unwind_param": ("UNWIND $p AS e MATCH (n:{L}) WHERE n.p = e RETURN n.node_id", "list"),
}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("b", [True, False], ids=["true", "false"])
@pytest.mark.parametrize("shape", sorted(BOOL_SHAPES))
def test_a_boolean_equality_matches_only_the_boolean(world, flags, route, b, shape):
    t = world["tag"]
    text, params = BOOL_SHAPES[shape]
    q = text.replace("{L}", f"{t}F").replace("{b}", "true" if b else "false").replace("{{", "{").replace("}}", "}")
    params = {"b": b} if params is None else {"p": [b]} if params == "list" else params
    got = sorted(r[0] for r in run(world, route, q, params))
    assert got == sorted(f"{t}_f_{k}" for k, v in flags.items() if cc.equals(v, b) is True)


# ---------------------------------------------------------------------------------- list + stored string


@_READS_THE_TEXT
@pytest.mark.parametrize("route", ROUTES)
def test_a_list_plus_a_stored_string_keeps_the_string(world, route):
    t = world["tag"]
    nid = f"{t}_plus"
    if world["eng"].get_node(nid) is None:
        assert world["eng"].create_node(nid, labels=[f"{t}P"], properties={"l": [1, 2], "s": "5"})
    assert same(run(world, route, "MATCH (n {node_id: $id}) RETURN n.l + n.s", {"id": nid}), [[[1, 2, "5"]]])
