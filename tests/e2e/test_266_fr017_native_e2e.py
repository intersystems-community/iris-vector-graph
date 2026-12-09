"""Spec 266 FR-017 for the native executor, on which the FR-026 exemption of Graph.KG.Cypher.Exec and Gen rests
(spec Clarifications 2026-12-09): the released 4.8.0 wheel's native queries keep their answers on an upgraded
namespace, and a value with a marker answers by its kind, to the 4.8.0 wheel (as far as its own decoding lets it:
WHEEL_480) and to this checkout alike.

1. The 4.8.0 wheel builds the namespace and writes label U (tests/e2e/helpers/legacy_480.py): one node per value,
   each linked from an anchor. Four strings share their bytes with another kind there ('[1, 2]' with the list,
   'true' with the boolean, '{"a": 1}' with the map, "\\u0000" with ''), so 4.8.0 reads them as that kind.
2. The 4.8.0 wheel runs the shapes the executor answers (RETURN of a property, ORDER BY with and without LIMIT, the
   same over one hop, a count grouped by a property after a label scan and after a hop, the grouped count ordered,
   DISTINCT, an aggregate over an aggregate), interpreted and compiled (Graph.KG.Cypher.Gen "off" and "sync").
3. This checkout upgrades the namespace (initialize_schema) and writes label M with create_node: the same values, the
   four strings marked "S" (Graph.KG.TypedStore.SetProp, the marker a typed writer sets), and a float stored as its
   text with the marker "F" (as the typed ledger stores one).
4. The 4.8.0 wheel runs the shapes again on U, and on M; this checkout runs them on M.

The oracles: on U, 4.8.0's own answers before the upgrade. On M, a value without a marker answers as 4.8.0 answers
the same bytes on U, and a marked value is the value written. Orders are checked against openCypher's order of kinds
(map, list, string, boolean, number, null) over what each node holds; 4.8.0's executor files a stored '' with the
nulls (ORDER BY reads it as Props.Get answers it, ""), which the oracle keeps for the 4.8.0 wheel's plans. This
checkout's plans are typed, and its executor sorts '' with the strings.

    IVG_NS_IVG470TNX=IVG470N1 pytest tests/e2e/test_266_fr017_native_e2e.py
"""

from __future__ import annotations

import json
import os
import uuid
from collections import Counter

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import legacy_480
from tests.fixtures import cypher_compare as cc

NS = os.environ.get("IVG_NS_IVG470TNX", "")
REL = "NXR"
MODES = ("off", "sync")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TNX")]

#: node suffix -> (value written, marker the M node carries or None). U holds every one but "f", unmarked.
VALUES = {
    "list": ([1, 2], None),
    "slist": ("[1, 2]", "S"),
    "bool": (True, None),
    "strue": ("true", "S"),
    "map": ({"a": 1}, None),
    "smap": ('{"a": 1}', "S"),
    "empty": ("", None),
    "nul": ("\x00", "S"),
    "int": (7, None),
    "float": (5.0, None),
    "str": ("abc", None),
    "f": ("0.25", "F"),  # stored as the text, read as the float 0.25
}
U_IDS = [k for k in VALUES if k != "f"]
MARKED = {k for k, (_v, m) in VALUES.items() if m}
UNMARKED = [k for k in VALUES if k not in MARKED]
TYPED = {"f": 0.25}  # a marked value's answer, when it is not the value written
#: what the 4.8.0 wheel answers for a marked value where its own decoding differs from the value. The executor answers
#: the marked string 'true' as "\x01Strue"; the wheel's SQL decoders, which it applies to a native answer too
#: (bool_text_columns of its translation, after its typed decode), read the text 'true' as the boolean. That is the
#: wheel's client code, which no server class changes: the executor groups, orders and filters the value as the string
#: (one group of its own, a string's place in an order), and the 4.8.0 client prints that group's value as true.
WHEEL_480 = {"strue": True}

QUERIES = {
    "return": "MATCH (n:{L}) RETURN n.node_id AS id, n.p AS p",
    "order": "MATCH (n:{L}) RETURN n.node_id AS id, n.p AS p ORDER BY n.p",
    "order_limit": "MATCH (n:{L}) RETURN n.node_id AS id, n.p AS p ORDER BY n.p LIMIT 3",
    "hop_return": "MATCH (a:{A})-[:{R}]->(m) RETURN m.node_id AS id, m.p AS p",
    "hop_order": "MATCH (a:{A})-[:{R}]->(m) RETURN m.node_id AS id, m.p AS p ORDER BY m.p",
    "hop_order_desc_limit": "MATCH (a:{A})-[:{R}]->(m) RETURN m.node_id AS id, m.p AS p ORDER BY m.p DESC LIMIT 3",
    "scan_group": "MATCH (n:{L}) RETURN n.p AS p, count(*) AS c",
    "hop_group": "MATCH (a:{A})-[:{R}]->(m) RETURN m.p AS p, count(*) AS c",
    "hop_group_order": "MATCH (a:{A})-[:{R}]->(m) RETURN m.p AS p, count(*) AS c ORDER BY p",
    "hop_distinct": "MATCH (a:{A})-[:{R}]->(m) RETURN DISTINCT m.p AS p",
    "stage2": "MATCH (n:{L}) WITH n.p AS x, count(*) AS c RETURN x, c",
}
#: filters the native planner takes (string arguments): name -> (query, operator, argument). Without the plan key
#: "typed" (the 4.8.0 wheel) the executor compares stored text as 4.8.0 does, a marked value included; this checkout
#: sends "typed": 1 and compares by kind (Graph.KG.Cypher.TypedCmp, as CY_JCMP_T does).
FILTERS = {
    "filter_true": ("MATCH (n:{L}) WHERE n.p = 'true' RETURN n.node_id AS id", "=", "true"),
    "filter_list": ("MATCH (n:{L}) WHERE n.p = '[1, 2]' RETURN n.node_id AS id", "=", "[1, 2]"),
    "filter_empty": ("MATCH (n:{L}) WHERE n.p = '' RETURN n.node_id AS id", "=", ""),
    "filter_str": ("MATCH (n:{L}) WHERE n.p = 'abc' RETURN n.node_id AS id", "=", "abc"),
    "filter_ne": ("MATCH (n:{L}) WHERE n.p <> 'abc' RETURN n.node_id AS id", "<>", "abc"),
    "filter_range": ("MATCH (n:{L}) WHERE n.p >= 'a' RETURN n.node_id AS id", ">=", "a"),
    "filter_lt": ("MATCH (n:{L}) WHERE n.p < '[' RETURN n.node_id AS id", "<", "["),
    "inline_true": ("MATCH (n:{L} {{p: 'true'}}) RETURN n.node_id AS id", "=", "true"),
    "hop_filter_true": ("MATCH (a:{A})-[:{R}]->(m) WHERE m.p = 'true' RETURN m.node_id AS id", "=", "true"),
}
ID_ORDERED = {"order": False, "order_limit": False, "hop_order": False, "hop_order_desc_limit": True}
GROUPED = ("scan_group", "hop_group", "hop_group_order", "stage2")

_ENCODE = """
def encode(v):
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return {"$f": repr(v)}
    if isinstance(v, (list, tuple)):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {"$m": {k: encode(x) for k, x in v.items()}}
    return {"$other": repr(v)}
"""

_CONNECT = """
import iris
from iris_vector_graph import IRISGraphEngine
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
eng = IRISGraphEngine(conn, embedding_dimension=768, native_route_ms=0)
"""

_WRITE_480 = _CONNECT + """
for nid, value in payload["nodes"].items():
    assert eng.create_node(nid, labels=[payload["label"]], properties={"p": decode(value)}), nid
assert eng.create_node(payload["anchor"], labels=[payload["anchor_label"]])
for nid in payload["nodes"]:
    assert eng.create_edge(payload["anchor"], payload["rel"], nid), nid
conn.commit()
conn.close()
print(json.dumps({"ok": True}))
"""

_RUN = _ENCODE + _CONNECT + """
nat = iris.createIRIS(conn)
out = {}
for mode in payload["modes"]:
    nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", mode)
    for name, q in payload["queries"].items():
        before = getattr(eng, "_native_answers", 0)
        res = eng.execute_cypher(q)
        out[mode + "/" + name] = {"error": str(res.error) if res.error else None,
                                  "native": getattr(eng, "_native_answers", 0) - before,
                                  "rows": [[encode(v) for v in r] for r in res.rows]}
nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", "")
conn.close()
print(json.dumps(out))
"""


def _encode(v):
    return legacy_480.encode(v) if isinstance(v, (bool, int, float, str, list, tuple, dict, type(None))) else repr(v)


def tok(cell) -> str:
    """A cell as a token that tells every kind apart (an encoded cell: legacy_480.encode's form)."""
    return json.dumps(cell, sort_keys=True)


def _queries(label, anchor):
    every = dict(QUERIES, **{k: q for k, (q, _op, _arg) in FILTERS.items()})
    return {k: q.format(L=label, A=anchor, R=REL) for k, q in every.items()}


def _run_480(label, anchor):
    return legacy_480._run(_RUN, {"ns": NS, "port": ns262.PORT, "modes": list(MODES),
                                  "queries": _queries(label, anchor)})


def _run_here(engine, label, anchor):
    nat = engine._iris_obj()
    out = {}
    for mode in MODES:
        nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", mode)
        for name, q in _queries(label, anchor).items():
            before = getattr(engine, "_native_answers", 0)
            res = engine.execute_cypher(q)
            out[f"{mode}/{name}"] = {"error": str(res.error) if res.error else None,
                                     "native": getattr(engine, "_native_answers", 0) - before,
                                     "rows": [[_encode(v) for v in r] for r in res.rows]}
    nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", "")
    return out


@pytest.fixture(scope="module")
def world():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    from iris_vector_graph import IRISGraphEngine

    tag = uuid.uuid4().hex[:6]
    U, UA, M, MA = f"NXU{tag}", f"NXUA{tag}", f"NXM{tag}", f"NXMA{tag}"
    uid = {k: f"u{tag}_{k}" for k in U_IDS}
    mid = {k: f"m{tag}_{k}" for k in VALUES}
    ns262.recreate(NS)
    try:
        legacy_480.initialize_schema(NS)
        legacy_480._run(_WRITE_480, {"ns": NS, "port": ns262.PORT, "label": U, "anchor_label": UA,
                                     "anchor": f"u{tag}_anchor", "rel": REL,
                                     "nodes": {uid[k]: legacy_480.encode(VALUES[k][0]) for k in U_IDS}})
        before = _run_480(U, UA)
        conn = ns262.connect(NS)
        try:
            IRISGraphEngine(conn, embedding_dimension=768, namespace=NS).initialize_schema()
            engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0)
            assert engine._typed_storage, f"{NS} does not store typed values after this checkout's setup"
            nat = engine._iris_obj()
            for k, (value, marker) in VALUES.items():
                assert engine.create_node(mid[k], labels=[M], properties={"p": value}), k
                if marker:
                    # the marker a typed writer sets ("S"), or the typed ledger's for a float stored as text ("F"),
                    # set here so the readers are tested whatever this checkout's writers do
                    nat.classMethodValue("Graph.KG.TypedStore", "SetProp", "", mid[k], "p", marker)
            assert engine.create_node(f"m{tag}_anchor", labels=[MA])
            for k in VALUES:
                assert engine.create_edge(f"m{tag}_anchor", REL, mid[k]), k
            conn.commit()
            markers = {k: str(nat.classMethodValue("Graph.KG.TypedStore", "GetProp", "", mid[k], "p") or "")
                       for k in VALUES}
            assert markers == {k: (m or "") for k, (_v, m) in VALUES.items()}, markers
            here_classes = _exec_is_this_checkouts(nat)
            assert here_classes, "this checkout's initialize_schema left 4.8.0's Graph.KG.Cypher.Exec in place"
            after_u = _run_480(U, UA)
            after_m = _run_480(M, MA)
            # the 4.8.0 wheel reads with this checkout's executor (an upgraded namespace keeps the classes it got)
            assert _exec_is_this_checkouts(nat), "the 4.8.0 wheel's runs redeployed its own Graph.KG.Cypher.Exec"
            here_m = _run_here(engine, M, MA)
            yield {"uid": uid, "mid": mid, "before": before, "after_u": after_u, "after_m": after_m,
                   "here_m": here_m}
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def _exec_is_this_checkouts(nat) -> bool:
    return str(nat.classMethodValue("%Dictionary.CompiledMethod", "%ExistsId", "Graph.KG.Cypher.Exec||TypedVal")) == "1"


def _answer(answers, key):
    got = answers[key]
    assert got["error"] is None, f"{key}: {got['error']}"
    assert got["native"] == 1, f"{key}: the native executor did not answer it"
    return got["rows"]


def _by_id(rows, ids):
    back = {v: k for k, v in ids.items()}
    return {back[r[0]]: tok(r[1]) for r in rows}


#: a LIMIT shape -> the shape without it, whose answer holds every node
FULL = {"order_limit": "order", "hop_order_desc_limit": "hop_order"}


def _stored(value):
    """What 4.8.0 and this checkout store in rdf_props.val for `value` (typed_kinds.node_stored)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return value


def _order_key(k, marked: bool, empty_rank):
    """openCypher's ascending order of what node k holds (map, list, string, boolean, number, null); a value without
    a marker by its bytes, as 4.8.0 reads them. A stored '' ($Char(0), which "\u0000" shares unmarked) takes
    `empty_rank`: where 4.8.0's executor files it in this shape, with the strings or with the nulls."""
    value, marker = VALUES[k]
    if marked and marker == "S":
        return (2, value)
    if marked and marker == "F":
        return (4, float(value))
    stored = _stored(value)
    if stored in ("", "\x00"):
        return empty_rank
    if isinstance(stored, (int, float)):
        return (4, stored)
    if stored in ("true", "false"):
        return (3, stored == "true")
    return {"{": (0, stored), "[": (1, stored)}.get(stored[:1], (2, stored))


def _empty_rank(world, mode, name):
    """Where 4.8.0's executor files a stored '' in shape `name` (its answer on U, ascending): last, with the nulls,
    or first among the strings."""
    rows = _answer(world["before"], f"{mode}/{FULL.get(name, name)}")
    if name == "hop_group_order":
        last_is_empty = tok(rows[-1][0]) != tok(legacy_480.encode(7))
    else:
        back = {v: k for k, v in world["uid"].items()}
        last_is_empty = back[rows[-1][0]] in ("empty", "nul")
    return (5, 0) if last_is_empty else (2, "")


def _typed_tok(k, side="here_m"):
    """A marked node's answer: its value (TYPED), or to the 4.8.0 wheel what that wheel decodes it to (WHEEL_480)."""
    if side == "after_m" and k in WHEEL_480:
        return tok(legacy_480.encode(WHEEL_480[k]))
    return tok(legacy_480.encode(TYPED.get(k, VALUES[k][0])))


def _check_order(rows, ids, marked, desc, empty_rank, limit=None):
    back = {v: k for k, v in ids.items()}
    got = [back[r[0]] for r in rows]
    keys = [_order_key(k, k in marked, empty_rank) for k in got]
    want = sorted((_order_key(k, k in marked, empty_rank) for k in ids), reverse=desc)
    if limit:
        want = want[:limit]
    assert keys == want, f"order {got}"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", sorted(QUERIES))
def test_4_8_0s_native_answers_on_unmarked_values_survive_the_upgrade(world, name, mode):
    key = f"{mode}/{name}"
    then, now = _answer(world["before"], key), _answer(world["after_u"], key)
    if name in ID_ORDERED:
        _check_order(now, world["uid"], set(), ID_ORDERED[name], _empty_rank(world, mode, name),
                     3 if name in FULL else None)
    if name == "hop_group_order":
        assert [tok(r) for r in now] == [tok(r) for r in then]
    else:
        assert Counter(tok(r) for r in now) == Counter(tok(r) for r in then)


def _u_groups(world, mode, name):
    """4.8.0's (token, count) rows of grouped shape `name` on U: each stored value once, a value four of U's strings
    share with another kind counted twice."""
    rows = [(tok(r[0]), r[1]) for r in _answer(world["before"], f"{mode}/{name}")]
    assert sorted(c for _t, c in rows) == [1, 1, 1, 2, 2, 2, 2], rows
    return rows


@pytest.mark.parametrize("side", ["after_m", "here_m"], ids=["4.8.0 wheel", "this checkout"])
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", sorted(QUERIES))
def test_marked_values_answer_by_their_kind_and_unmarked_as_4_8_0(world, name, mode, side):
    key = f"{mode}/{name}"
    rows = _answer(world[side], key)
    if name in ("return", "hop_return") or name in ID_ORDERED:
        # by node: an unmarked one as 4.8.0 answers the same bytes on U in this shape, a marked one its value
        u = _by_id(_answer(world["before"], f"{mode}/{FULL.get(name, name)}"), world["uid"])
        want = {k: u[k] for k in UNMARKED}
        want.update({k: _typed_tok(k, side) for k in MARKED})
        got = _by_id(rows, world["mid"])
        assert got == {k: want[k] for k in got}, key
        if name in ID_ORDERED:
            # this checkout's plans are typed: its executor sorts a stored '' with the strings, as CY_SORT_ID does
            # and openCypher orders it; the 4.8.0 wheel's plans file it where 4.8.0 does
            rank = (2, "") if side == "here_m" else _empty_rank(world, mode, name)
            _check_order(rows, world["mid"], MARKED, ID_ORDERED[name], rank, 3 if name in FULL else None)
        else:
            assert set(got) == set(VALUES)
        return
    marked = [(_order_key(k, True, None), _typed_tok(k, side)) for k in sorted(MARKED)]
    if name in GROUPED:
        # U's groups once each (the value M's unmarked node holds), and one group per marked value
        u = _u_groups(world, mode, name)
        want = Counter((t, 1) for t, _c in u) + Counter((t, 1) for _k, t in marked)
        assert Counter((tok(r[0]), r[1]) for r in rows) == want, key
        if name == "hop_group_order":
            rank = _empty_rank(world, mode, name)
            keys = sorted(_order_key(k, False, rank) for k in UNMARKED)
            order = sorted(list(zip(keys, (t for t, _c in u))) + marked)
            assert [tok(r[0]) for r in rows] == [t for _k, t in order], key
        return
    # DISTINCT: U's values, and each marked value
    u = [tok(r[0]) for r in _answer(world["before"], key)]
    assert len(u) == len(UNMARKED), u
    assert Counter(tok(r[0]) for r in rows) == Counter(u) + Counter(t for _k, t in marked), key


def _ids(rows, ids):
    back = {v: k for k, v in ids.items()}
    return sorted(back[r[0]] for r in rows)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", sorted(FILTERS))
def test_4_8_0s_native_filters_survive_the_upgrade(world, name, mode):
    key = f"{mode}/{name}"
    assert _ids(_answer(world["after_u"], key), world["uid"]) == _ids(_answer(world["before"], key), world["uid"])


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", sorted(FILTERS))
def test_4_8_0s_native_filters_compare_a_marked_value_by_its_bytes(world, name, mode):
    """The 4.8.0 wheel sends no "typed" key, so M's nodes, marked or not, match as U's nodes of the same bytes do
    under 4.8.0 (each M node holds the bytes of the U node of its name). "f" has no U twin and is left out."""
    key = f"{mode}/{name}"
    got = [k for k in _ids(_answer(world["after_m"], key), world["mid"]) if k != "f"]
    assert got == _ids(_answer(world["before"], key), world["uid"]), key


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", sorted(FILTERS))
def test_this_checkouts_native_filters_compare_by_kind(world, name, mode):
    """This checkout sends "typed": 1: a node matches when openCypher's comparison of the value it holds (a marked
    value's kind, an unmarked one's as its bytes read: TYPED and VALUES) with the argument is true."""
    _q, op, arg = FILTERS[name]
    key = f"{mode}/{name}"
    want = sorted(k for k in VALUES if cc.compare(op, TYPED.get(k, VALUES[k][0]), arg) is True)
    assert _ids(_answer(world["here_m"], key), world["mid"]) == want, key
