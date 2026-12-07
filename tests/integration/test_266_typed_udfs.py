"""Spec 266 T011: the typed SQL functions (contracts/storage.md "New SQL functions"), from SQL and from ObjectScript.

Rows are written with their bytes exact (SQL INSERTs binding the stored value) and markers set directly in
`^IVG.PropType` / `^IVG.QualType`, as data-model.md lays them out, so these tests pin the functions alone, before any
typed writer exists. Each expected answer is written out from the spec's rules, never read from the function under
test; where a twin must answer as its 4.8.0 function does (a value with no marker), the 4.8.0 function is the oracle.
"""

from __future__ import annotations

import json
import uuid

import pytest

from iris_vector_graph import typed_kinds as tk
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.schema import GraphSchema

pytestmark = pytest.mark.requires_database

NEW_FUNCTIONS = ("CY_TYPED_T", "CY_PKIND_T", "CY_PROPS_MAP_T", "CY_RPROP_T", "CY_RPROPS_MAP_T", "CY_SORT_T",
                 "CY_JCMP_T", "CY_QSET_T")
NUL = "\x00"
MARK = "\x01"


def _install(cursor):
    """The new functions as this checkout defines them (CREATE OR REPLACE, idempotent)."""
    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        if any(f"Graph_KG.{name}(" in ddl for name in NEW_FUNCTIONS):
            cursor.execute(ddl.strip())


@pytest.fixture
def world(iris_connection):
    engine = IRISGraphEngine(iris_connection, embedding_dimension=768)
    native = engine._store._iris_obj()
    cur = iris_connection.cursor()
    _install(cur)
    tag = "t266u" + uuid.uuid4().hex[:8]
    a, b = f"{tag}:a", f"{tag}:b"
    named = f"{tag}g"
    # (graph_id, node, key, stored value, marker letter or None)
    props = [
        ("", a, "s_true", "true", "S"),
        ("", a, "b_true", "true", None),
        ("", a, "s_list", "[1, 2]", "S"),
        ("", a, "l_list", "[1, 2]", None),
        ("", a, "s_nul", NUL, "S"),
        ("", a, "s_empty", NUL, None),
        ("", a, "i_30", 30, None),
        ("", a, "f_2_5", 2.5, None),
        ("", a, "s_alice", "Alice", None),
        ("", a, "s_mark", MARK + "x", "S"),
        (named, a, "s_true", "true", "S"),
        (named, a, "b_true", "true", None),
    ]
    for g in ("", named):
        for n in (a, b):
            cur.execute("INSERT INTO Graph_KG.nodes (node_id, graph_id) VALUES (?, ?)", [n, g])
    for g, s, k, v, m in props:
        cur.execute('INSERT INTO Graph_KG.rdf_props (graph_id, s, "key", val) VALUES (?, ?, ?, ?)', [g, s, k, v])
        if m:
            native.set(m, "^IVG.PropType", g or NUL, s, k)
    quals = '{"w":1.0,"s":"0.95","b":true,"t":"true","n":7,"x":"plain"}'
    for g in ("", named):
        cur.execute("INSERT INTO Graph_KG.rdf_edges (graph_id, s, p, o_id, qualifiers) VALUES (?, ?, ?, ?, ?)",
                    [g, a, "R", b, quals])
    native.set(_lb("s", "S", "t", "S"), "^IVG.QualType", NUL, a, "R", b, 0)
    iris_connection.commit()
    yield {"cur": cur, "native": native, "a": a, "b": b, "named": named, "props": props, "quals": quals}
    for g in (NUL, named):
        native.kill("^IVG.PropType", g, a)
        native.kill("^IVG.QualType", g, a)
    cur.execute("DELETE FROM Graph_KG.rdf_edges WHERE s = ?", [a])
    cur.execute("DELETE FROM Graph_KG.rdf_props WHERE s = ?", [a])
    cur.execute("DELETE FROM Graph_KG.nodes WHERE node_id IN (?, ?)", [a, b])
    iris_connection.commit()


def _lb(*items):
    """A $LISTBUILD of `items`, as the bytes the Native API stores for a string value."""
    from iris import IRISList

    out = IRISList()
    for item in items:
        out.add(item)
    return out.getBuffer()


def _one(cur, sql, params=()):
    cur.execute(sql, list(params))
    row = cur.fetchone()
    return row[0] if row else None


def _typed_t(w, g, k):
    return _one(w["cur"], 'SELECT Graph_KG.CY_TYPED_T(%EXACT(val), graph_id, s, "key") FROM Graph_KG.rdf_props '
                'WHERE graph_id = ? AND s = ? AND "key" = ?', [g, w["a"], k])


def _typed_old(w, g, k):
    return _one(w["cur"], 'SELECT Graph_KG.CY_TYPED(%EXACT(val)) FROM Graph_KG.rdf_props '
                'WHERE graph_id = ? AND s = ? AND "key" = ?', [g, w["a"], k])


# ---------------------------------------------------------------------------------------------------------------- CY_TYPED_T


@pytest.mark.parametrize("key,expected", [
    ("s_true", MARK + "Strue"),
    ("s_list", MARK + "S[1, 2]"),
    ("s_nul", MARK + "S" + NUL),
    ("s_mark", MARK + "S" + MARK + "x"),
    ("i_30", MARK + "N30"),
    ("f_2_5", MARK + "D2.5"),
    ("s_alice", "Alice"),
    ("b_true", "true"),
    ("l_list", "[1, 2]"),
])
def test_typed_t_default_graph(world, key, expected):
    assert _typed_t(world, "", key) == expected


@pytest.mark.parametrize("key", ["b_true", "l_list", "s_empty", "i_30", "f_2_5", "s_alice"])
def test_typed_t_unmarked_answers_as_cy_typed(world, key):
    assert _typed_t(world, "", key) == _typed_old(world, "", key)


def test_typed_t_named_graph(world):
    assert _typed_t(world, world["named"], "s_true") == MARK + "Strue"
    assert _typed_t(world, world["named"], "b_true") == "true"


def test_typed_t_marker_of_another_graph_is_not_read(world):
    world["native"].kill("^IVG.PropType", world["named"], world["a"], "s_true")
    assert _typed_t(world, world["named"], "s_true") == "true"
    assert _typed_t(world, "", "s_true") == MARK + "Strue"


def test_typed_t_null_is_null(world):
    assert _one(world["cur"], "SELECT Graph_KG.CY_TYPED_T(NULL, '', 'x', 'y')") in (None, "")


def test_typed_t_from_objectscript(world):
    call = world["native"].classMethodValue
    assert call("Graph.KG.funcCYTYPEDT", "CYTYPEDT", "true", NUL, world["a"], "s_true") == MARK + "Strue"
    assert call("Graph.KG.funcCYTYPEDT", "CYTYPEDT", "true", "", world["a"], "s_true") == MARK + "Strue"
    assert call("Graph.KG.funcCYTYPEDT", "CYTYPEDT", "true", "", world["a"], "b_true") == "true"


def test_pkind_t(world):
    cur = world["cur"]
    assert _one(cur, "SELECT Graph_KG.CY_PKIND_T('', ?, 's_true')", [world["a"]]) == "S"
    assert _one(cur, "SELECT Graph_KG.CY_PKIND_T('', ?, 'b_true')", [world["a"]]) in (None, "")


# ---------------------------------------------------------------------------------------------------------- the node guard


def test_node_guard_sql_matches_its_twin(world):
    """The SQL guard and `typed_kinds.node_guard` agree on every stored value of the world."""
    cur = world["cur"]
    guard = tk.node_guard_sql("val")
    cur.execute(f'SELECT "key", CASE WHEN {guard} THEN 1 ELSE 0 END FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ?',
                ["", world["a"]])
    got = {k: int(v) for k, v in cur.fetchall()}
    want = {k: int(tk.node_guard(v)) for g, s, k, v, m in world["props"] if g == ""}
    assert got == want
    for g, s, k, v, m in world["props"]:
        if m:
            assert want[k] == 1, k


# ------------------------------------------------------------------------------------------------------------ CY_PROPS_MAP_T


def test_props_map_t(world):
    cur = world["cur"]
    got = json.loads(_one(cur, "SELECT Graph_KG.CY_PROPS_MAP_T(?, 'Graph_KG.rdf_props', '')", [world["a"]]))
    assert got["s_true"] == "true" and got["b_true"] is True
    assert got["s_list"] == "[1, 2]" and got["l_list"] == [1, 2]
    assert got["s_nul"] == NUL and got["s_empty"] == ""
    assert got["i_30"] == 30 and got["f_2_5"] == 2.5 and got["s_alice"] == "Alice"
    assert got["s_mark"] == MARK + "x"


def test_props_map_t_named_graph(world):
    got = json.loads(_one(world["cur"], "SELECT Graph_KG.CY_PROPS_MAP_T(?, 'Graph_KG.rdf_props', ?)",
                          [world["a"], world["named"]]))
    assert got == {"s_true": "true", "b_true": True}


def test_props_map_t_unmarked_node_answers_as_cy_props_map(world):
    cur = world["cur"]
    for g in (NUL, world["named"]):
        world["native"].kill("^IVG.PropType", g, world["a"])
    new = _one(cur, "SELECT Graph_KG.CY_PROPS_MAP_T(?, 'Graph_KG.rdf_props', ?)", [world["a"], world["named"]])
    old = _one(cur, "SELECT Graph_KG.CY_PROPS_MAP(?, 'Graph_KG.rdf_props', ?)", [world["a"], world["named"]])
    assert json.loads(new) == json.loads(old)


# -------------------------------------------------------------------------------------------- CY_RPROP_T, CY_RPROPS_MAP_T


def _rprop_t(w, leaf, g=""):
    return _one(w["cur"], "SELECT Graph_KG.CY_RPROP_T(qualifiers, graph_id, s, p, o_id, ekey, ?) FROM Graph_KG.rdf_edges "
                "WHERE graph_id = ? AND s = ?", [leaf, g, w["a"]])


def _rprop_old(w, leaf, g=""):
    return _one(w["cur"], "SELECT Graph_KG.CY_REL_PROP(qualifiers, ?) FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?",
                ["$." + leaf, g, w["a"]])


def test_rprop_t_marked_leaves(world):
    assert _rprop_t(world, "s") == MARK + "S0.95"
    assert _rprop_t(world, "t") == MARK + "Strue"


@pytest.mark.parametrize("leaf", ["w", "b", "n", "x", "missing"])
def test_rprop_t_unmarked_leaves_answer_as_cy_rel_prop(world, leaf):
    assert _rprop_t(world, leaf) == _rprop_old(world, leaf)


def test_rprop_t_named_graph_has_no_marker(world):
    assert _rprop_t(world, "s", world["named"]) == _rprop_old(world, "s", world["named"])


def test_rprops_map_t(world):
    got = json.loads(_one(world["cur"], "SELECT Graph_KG.CY_RPROPS_MAP_T(qualifiers, graph_id, s, p, o_id, ekey) "
                          "FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", world["a"]]))
    assert got == {"w": 1.0, "s": "0.95", "b": True, "t": "true", "n": 7, "x": "plain"}
    assert isinstance(got["w"], float)


def test_rel_guard_sql_matches_its_twin(world):
    cur = world["cur"]
    for leaf in ("w", "s", "b", "t", "n", "x", "missing"):
        guard = tk.rel_guard_sql("qualifiers", leaf)
        got = _one(cur, f"SELECT CASE WHEN {guard} THEN 1 ELSE 0 END FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?",
                   ["", world["a"]])
        stored = _one(cur, "SELECT qualifiers FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", world["a"]])
        assert int(got) == int(tk.rel_guard(stored, leaf)), (leaf, stored)
    assert int(_one(cur, f"SELECT CASE WHEN {tk.rel_guard_sql('qualifiers', 's')} THEN 1 ELSE 0 END FROM "
                         "Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", world["a"]])) == 1


def test_rprop_t_from_objectscript(world):
    call = world["native"].classMethodValue
    assert call("Graph.KG.funcCYRPROPT", "CYRPROPT", world["quals"], "", world["a"], "R", world["b"], 0, "s") == MARK + "S0.95"


# ------------------------------------------------------------------------------------------------------------- CY_SORT_T


def test_sort_t(world):
    cur = world["cur"]

    def key(v, k):
        return _one(cur, "SELECT Graph_KG.CY_SORT_T(?, ?)", [v, k])

    def old(v):
        return _one(cur, "SELECT Graph_KG.CY_SORT_KEY(?, 'x')", [v])

    assert key("true", "S") == "ltrue"  # a string sorts with strings
    assert key("true", "") == old("true") == "m1"  # no marker: the boolean
    assert key("[1, 2]", "S") == "l[1, 2]"
    assert key("[1, 2]", "") == old("[1, 2]")
    assert key("Alice", "") == old("Alice")
    # the one-character string "\x00" sorts after '' and before 'a'
    assert old(NUL) < key(NUL, "S") < key("a", "S")


def test_sort_t_orders_a_column(world):
    cur = world["cur"]
    cur.execute("SELECT \"key\" FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ? AND \"key\" IN ('s_true', 'b_true', "
                "'i_30', 's_alice') ORDER BY %EXACT(Graph_KG.CY_SORT_T(val, Graph_KG.CY_PKIND_T(graph_id, s, \"key\")))",
                ["", world["a"]])
    # openCypher's order: strings before booleans before numbers ('Alice' < 'true' as text)
    assert [r[0] for r in cur.fetchall()] == ["s_alice", "s_true", "b_true", "i_30"]


# ------------------------------------------------------------------------------------------------------------- CY_JCMP_T


@pytest.mark.parametrize("a,ta,b,tb,op,expected", [
    (MARK + "Strue", "j", "true", "s", "=", 1),  # a marked string equals the string
    (MARK + "Strue", "j", "1", "b", "=", 0),  # and is no boolean
    ("true", "v", "1", "b", "=", 1),  # an unmarked 'true' is the boolean, as 4.8.0 reads it
    (MARK + "S" + NUL, "j", NUL, "s", "=", 0),  # "\x00" is not ''
    (MARK + "S0.95", "j", "0.95", "s", "=", 1),
    (MARK + "N30", "j", "30", "n", "=", 1),
    (MARK + "Sb", "j", "a", "s", ">", 1),
])
def test_jcmp_t(world, a, ta, b, tb, op, expected):
    got = _one(world["cur"], "SELECT Graph_KG.CY_JCMP_T(?, ?, ?, ?, ?)", [a, ta, b, tb, op])
    assert int(got) == expected


# ------------------------------------------------------------------------------------------------------------- CY_QSET_T


@pytest.mark.parametrize("text,kind,leaf_json", [
    ("1.0", "float", "1.0"),
    ("1e+20", "float", "1e+20"),
    ("3", "float", "3.0"),
    ("7", "integer", "7"),
    ("0.95", "string", '"0.95"'),
    ("true", "boolean", "true"),
    ("true", "string", '"true"'),
    ("[1.0, 2]", "list", "[1.0, 2]"),
    ('{"a": 1}', "map", '{"a": 1}'),
    ("nan", "float", '"NAN"'),
    ("-inf", "float", '"-INF"'),
    ("", "null", "null"),
])
def test_qset_t_sets_the_leaf_natively(world, text, kind, leaf_json):
    got = _one(world["cur"], "SELECT Graph_KG.CY_QSET_T(?, ?, ?, ?)", ['{"a":1,"w":"old"}', "w", text, kind])
    assert got == '{"a":1,"w":' + leaf_json + "}"


def test_qset_t_appends_a_new_leaf_and_starts_from_nothing(world):
    cur = world["cur"]
    assert _one(cur, "SELECT Graph_KG.CY_QSET_T(?, ?, ?, ?)", ['{"a":1}', "k", "x", "string"]) == '{"a":1,"k":"x"}'
    assert _one(cur, "SELECT Graph_KG.CY_QSET_T(NULL, ?, ?, ?)", ["k", "2.5", "float"]) == '{"k":2.5}'


def test_qset_t_keeps_other_leaves_bytes(world):
    got = _one(world["cur"], "SELECT Graph_KG.CY_QSET_T(?, ?, ?, ?)", ['{"f":1.0,"s":"0.95","l":[1.0,2]}', "k", "1", "integer"])
    assert got == '{"f":1.0,"s":"0.95","l":[1.0,2],"k":1}'


# ------------------------------------------------------------------------------------------- every function from ObjectScript


def test_every_function_from_objectscript_answers_as_from_sql(world):
    """Each function's generated class (Graph.KG.func<NAME without _>), called from ObjectScript over the Native API,
    answers what the SQL call answers."""
    call, cur, a, b = world["native"].classMethodValue, world["cur"], world["a"], world["b"]
    cases = [
        ("CY_PKIND_T", ["", a, "s_true"]),
        ("CY_PROPS_MAP_T", [a, "Graph_KG.rdf_props", ""]),
        ("CY_RPROPS_MAP_T", [world["quals"], "", a, "R", b, 0]),
        ("CY_SORT_T", ["true", "S"]),
        ("CY_JCMP_T", [MARK + "Strue", "j", "true", "s", "="]),
        ("CY_QSET_T", ['{"a":1}', "w", "3", "float"]),
    ]
    for name, args in cases:
        cls = name.replace("_", "")
        from_os = call(f"Graph.KG.func{cls}", cls, *args)
        from_sql = _one(cur, f"SELECT Graph_KG.{name}({', '.join('?' for _ in args)})", args)
        assert str(from_os) == str(from_sql), name
    assert call("Graph.KG.funcCYQSETT", "CYQSETT", '{"a":1}', "w", "3", "float") == '{"a":1,"w":3.0}'
