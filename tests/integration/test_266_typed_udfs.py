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
from iris_vector_graph.prop_values import read_prop_value
from iris_vector_graph.schema import GraphSchema

pytestmark = pytest.mark.requires_database

NEW_FUNCTIONS = ("Prop_SetT", "CY_TYPED_ID", "CY_SORT_ID", "CY_TYPED_T", "CY_PKIND_T", "CY_PJSON_T", "CY_PROPS_MAP_T", "CY_RPROP_T", "CY_RPJSON_T", "CY_RPROPS_MAP_T",
                 "CY_SORT_T",
                 "CY_JCMP_T", "CY_QSET_T", "CY_VLP_PATHS_T", "CY_VLP_CHAIN_T", "CY_QMERGE_T", "CY_QCOPY_T",
                 "CY_JLEAF_T")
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
    quals = '{"w":1.0,"s":"0.95","b":true,"t":"true","n":7,"x":"plain","f":"INF","sn":"NAN"}'
    for g in ("", named):
        cur.execute("INSERT INTO Graph_KG.rdf_edges (graph_id, s, p, o_id, qualifiers) VALUES (?, ?, ?, ?, ?)",
                    [g, a, "R", b, quals])
    native.set(_lb("f", "F", "s", "S", "t", "S"), "^IVG.QualType", NUL, a, "R", b, 0)
    iris_connection.commit()
    yield {"cur": cur, "conn": iris_connection, "native": native, "a": a, "b": b, "named": named, "props": props,
           "quals": quals}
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


def test_row_readers_look_a_marker_up_only_behind_the_node_guard(world):
    """With a marker S set on every value of the node, CY_TYPED_ID marks as a string exactly the values whose text
    `typed_kinds.node_guard` says can carry one; a number reads as its number, any other text as itself."""
    cur, native, a = world["cur"], world["native"], world["a"]
    props = [p for p in world["props"] if p[0] == ""]
    try:
        for g, s, k, v, m in props:
            native.set("S", "^IVG.PropType", NUL, s, k)
        cur.execute('SELECT "key", Graph_KG.CY_TYPED_ID(%ID) FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ?',
                    ["", a])
        got = dict(cur.fetchall())
    finally:
        for g, s, k, v, m in props:
            native.kill("^IVG.PropType", NUL, s, k)
            if m:
                native.set(m, "^IVG.PropType", NUL, s, k)
    for g, s, k, v, m in props:
        if tk.node_guard(v):
            assert got[k] == MARK + "S" + v, k
        elif isinstance(v, (int, float)):
            assert got[k] == MARK + ("N" if isinstance(v, int) else "D") + str(v), k
        else:
            assert got[k] == v, k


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


# ------------------------------------------------------------------------------------------------------------ CY_PJSON_T


#: key -> the JSON text CY_PJSON_T answers for node a's value (the fixture's props), written from the rules: a marked
#: string its JSON string, '' "", a number CY_JSON_NUM's spelling, 'true' unmarked the boolean, a list's text itself
PJSON = {"s_true": '"true"', "b_true": "true", "s_list": '"[1, 2]"', "l_list": "[1, 2]", "s_nul": '"\\u0000"',
         "s_empty": '""', "i_30": "30", "f_2_5": "2.5", "s_alice": '"Alice"', "s_mark": '"\\u0001x"'}


@pytest.mark.parametrize("key", sorted(PJSON))
def test_pjson_t_is_the_json_of_the_value_written(world, key):
    got = _one(world["cur"], "SELECT Graph_KG.CY_PJSON_T(val, graph_id, s, \"key\") FROM Graph_KG.rdf_props "
               "WHERE s = ? AND \"key\" = ? AND COALESCE(graph_id, '') = ''", [world["a"], key])
    assert json.loads(got) == json.loads(PJSON[key])
    assert type(json.loads(got)) is type(json.loads(PJSON[key]))


def test_pjson_t_reads_the_marker_of_its_own_rows_graph(world):
    cur = world["cur"]
    cur.execute("SELECT \"key\", Graph_KG.CY_PJSON_T(val, graph_id, s, \"key\") FROM Graph_KG.rdf_props "
                "WHERE s = ? AND graph_id = ?", [world["a"], world["named"]])
    assert {k: json.loads(v) for k, v in cur.fetchall()} == {"s_true": "true", "b_true": True}


# -------------------------------------------------------------------------------------------- CY_RPROP_T, CY_RPROPS_MAP_T


def _rprop_t(w, leaf, g=""):
    return _one(w["cur"], "SELECT Graph_KG.CY_RPROP_T(qualifiers, graph_id, s, p, o_id, ekey, ?) FROM Graph_KG.rdf_edges "
                "WHERE graph_id = ? AND s = ?", [leaf, g, w["a"]])


def test_rprop_t_marked_leaves(world):
    assert _rprop_t(world, "s") == MARK + "S0.95"
    assert _rprop_t(world, "t") == MARK + "Strue"
    assert _rprop_t(world, "f") == MARK + "DINF"  # a float infinity, stored "INF"


def _decoded(text):
    """CY_RPROP_T's answer as the engine reads it: marked text, decoded by its mark alone (no guess)."""
    assert text is None or text.startswith(MARK), repr(text)
    return read_prop_value(text)


def _same(got, want):
    assert got == want and type(got) is type(want), (got, want)


#: leaf of the world's qualifiers -> what it answers with no marker: 4.8.0's reading of its JSON
#: (typed_kinds.rel_reading_480, data-model.md), written out
UNMARKED = {"w": 1.0, "b": True, "n": 7, "x": "plain", "sn": "NAN", "missing": None}


@pytest.mark.parametrize("leaf", sorted(UNMARKED))
def test_rprop_t_marks_an_unmarked_leaf_with_its_4_8_0_reading(world, leaf):
    _same(_decoded(_rprop_t(world, leaf)), UNMARKED[leaf])


def test_rprop_t_named_graph_has_no_marker(world):
    for leaf, want in {"s": 0.95, "t": True, "f": "INF", "w": 1.0}.items():
        _same(_decoded(_rprop_t(world, leaf, world["named"])), want)


#: leaves no 4.8.0 writer stores but a 4.9.0 writer can (a JSON number with an exponent, a list, a map, null), and the
#: string leaves 4.8.0 reads as another kind, unmarked as a 4.8.0 writer leaves them -> the answer, written out
MORE = '{"e":1e300,"em":-2.5E-3,"i":"1","d":"-0.5","l":"[1, 2]","m":"\\u0001x","z":"","u":"\\u0000","lj":[1,2],' \
       '"mj":{"a":1},"nl":null,"n0":"-0","z1":"01","p1":"1.","p2":".5","p3":"1.2.3","p4":"-","p5":"1e5","p6":"+1",' \
       '"p7":"0.50","p8":"-12.75"}'
MORE_WANT = {"e": 1e300, "em": -0.0025, "i": 1, "d": -0.5, "l": [1, 2], "m": MARK + "x", "z": "", "u": "",
             "lj": [1, 2], "mj": {"a": 1}, "nl": None, "n0": 0, "z1": "01", "p1": "1.", "p2": ".5", "p3": "1.2.3",
             "p4": "-", "p5": "1e5", "p6": "+1", "p7": 0.5, "p8": -12.75}


@pytest.fixture
def more(world):
    cur = world["cur"]
    cur.execute("INSERT INTO Graph_KG.rdf_edges (graph_id, s, p, o_id, qualifiers) VALUES (?, ?, ?, ?, ?)",
                ["", world["b"], "R", world["a"], MORE])
    world["conn"].commit()
    try:
        yield world
    finally:
        cur.execute("DELETE FROM Graph_KG.rdf_edges WHERE s = ?", [world["b"]])
        world["conn"].commit()


@pytest.mark.parametrize("leaf", sorted(MORE_WANT))
def test_rprop_t_reads_every_json_kind_and_the_4_8_0_spellings(more, leaf):
    got = _one(more["cur"], "SELECT Graph_KG.CY_RPROP_T(qualifiers, graph_id, s, p, o_id, ekey, ?) "
               "FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", [leaf, "", more["b"]])
    _same(_decoded(got), MORE_WANT[leaf])


#: R6: a temporal value's leaf is its ISO 8601 text with no marker, the same bytes as a string that spells it, so
#: CY_RPROP_T answers it unmarked, and a comparison and a sort read it as the temporal value, as 4.8.0 did
#: (test_460_r307_value_matrix_e2e); text that spells no temporal value stays the marked string
TEMPORAL = ('{"d":"P1D","w":"P14D","t":"PT1H30M","y":"P1Y2M","dt":"2019-12-31","ts":"2020-01-02T03:04:05Z",'
            '"lt":"2020-01-02T03:04:05","tm":"12:00:00","s":"Pat","p":"P","n":"007","x":"2019-12-31x",'
            '"pa":"Paris","pt":"PT1H","neg":"P-1D","half":"P0.5D","dot":"P.5D","ptn":"PT-1H","pz":"Pz1D"}')
TEMPORAL_WANT = {"d": "P1D", "w": "P14D", "t": "PT1H30M", "y": "P1Y2M", "dt": "2019-12-31",
                 "ts": "2020-01-02T03:04:05Z", "lt": "2020-01-02T03:04:05", "tm": "12:00:00", "s": MARK + "SPat",
                 "p": MARK + "SP", "n": MARK + "S007", "x": MARK + "S2019-12-31x",
                 # the 'P' prefilter: only a second character SortKey's duration rule reads ('-', '.', a digit, 'T')
                 "pa": MARK + "SParis", "pt": "PT1H", "neg": "P-1D", "half": "P0.5D", "dot": "P.5D", "ptn": "PT-1H",
                 "pz": MARK + "SPz1D"}


@pytest.fixture
def temporal(world):
    cur = world["cur"]
    cur.execute("INSERT INTO Graph_KG.rdf_edges (graph_id, s, p, o_id, qualifiers) VALUES (?, ?, ?, ?, ?)",
                ["", world["b"], "RT", world["a"], TEMPORAL])
    world["conn"].commit()
    try:
        yield world
    finally:
        cur.execute("DELETE FROM Graph_KG.rdf_edges WHERE s = ?", [world["b"]])
        world["conn"].commit()


@pytest.mark.parametrize("leaf", sorted(TEMPORAL_WANT))
def test_rprop_t_answers_a_temporal_value_s_text_unmarked(temporal, leaf):
    got = _one(temporal["cur"], "SELECT Graph_KG.CY_RPROP_T(qualifiers, graph_id, s, p, o_id, ekey, ?) "
               "FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ? AND p = 'RT'", [leaf, "", temporal["b"]])
    assert got == TEMPORAL_WANT[leaf]
    assert read_prop_value(got) == got.replace(MARK + "S", "", 1)  # RETURN r.p answers the text, as before


def _rpjson_t(w, leaf, g="", s=None):
    return _one(w["cur"], "SELECT Graph_KG.CY_RPJSON_T(qualifiers, graph_id, s, p, o_id, ekey, ?) FROM Graph_KG.rdf_edges "
                "WHERE graph_id = ? AND s = ?", [leaf, g, s or w["a"]])


#: leaf of the world's qualifiers (default graph, marked) -> its value, as the JSON a list or map element holds
RPJSON = {**UNMARKED, "s": "0.95", "t": "true", "f": float("inf"), "missing": None}


@pytest.mark.parametrize("leaf", sorted(RPJSON))
def test_rpjson_t_is_the_json_of_the_leaf_with_its_kind(world, leaf):
    _same(json.loads(_rpjson_t(world, leaf)), RPJSON[leaf])


@pytest.mark.parametrize("leaf", sorted(MORE_WANT))
def test_rpjson_t_reads_every_json_kind_and_the_4_8_0_spellings(more, leaf):
    _same(json.loads(_rpjson_t(more, leaf, s=more["b"])), MORE_WANT[leaf])


def test_rprops_map_t_reads_the_same_leaves(more):
    got = json.loads(_one(more["cur"], "SELECT Graph_KG.CY_RPROPS_MAP_T(qualifiers, graph_id, s, p, o_id, ekey) "
                          "FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", more["b"]]))
    assert got == MORE_WANT
    for k, v in MORE_WANT.items():
        _same(got[k], v)


def test_rprops_map_t(world):
    got = json.loads(_one(world["cur"], "SELECT Graph_KG.CY_RPROPS_MAP_T(qualifiers, graph_id, s, p, o_id, ekey) "
                          "FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", world["a"]]))
    assert {k: v for k, v in got.items() if k != "f"} == {"w": 1.0, "s": "0.95", "b": True, "t": "true", "n": 7,
                                                          "x": "plain", "sn": "NAN"}
    assert isinstance(got["w"], float) and got["f"] == float("inf")


def test_rel_guard_sql_matches_its_twin(world):
    cur = world["cur"]
    for leaf in ("w", "s", "b", "t", "n", "x", "f", "sn", "missing"):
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


# ------------------------------------------------------------------------------------- CY_QCOPY_T, CY_QMERGE_T (SET r ...)


@pytest.mark.parametrize("leaf,want", [("w", "1.0"), ("f", '"INF"'), ("b", "true"), ("n", "7"), ("s", '"0.95"')])
def test_qcopy_t_copies_the_leaf_as_its_source_stores_it(world, leaf, want):
    got = _one(world["cur"], "SELECT Graph_KG.CY_QCOPY_T(?, ?, ?, ?)", ['{"a":1,"k":"old"}', "k", world["quals"], leaf])
    assert got == '{"a":1,"k":' + want + "}"


@pytest.mark.parametrize("src", ['{"q":null}', "{}", None])
def test_qcopy_t_of_a_missing_or_null_leaf_removes_the_target(world, src):
    got = _one(world["cur"], "SELECT Graph_KG.CY_QCOPY_T(?, ?, ?, ?)", ['{"a":1,"k":2}', "k", src, "q"])
    assert got == '{"a":1}'


@pytest.mark.parametrize("leaf,want", [("w", "1.0"), ("t", '"true"'), ("b", "true"), ("n", "7"), ("sn", '"NAN"'),
                                       ("missing", "null")])
def test_jleaf_t_is_the_leafs_json(world, leaf, want):
    assert _one(world["cur"], "SELECT Graph_KG.CY_JLEAF_T(?, ?)", [world["quals"], leaf]) == want


def _qmerge(w, writes, replace=0):
    got = _one(w["cur"], "SELECT Graph_KG.CY_QMERGE_T(?, ?, ?, ?, ?, ?, ?)",
               ["", w["a"], "R", w["b"], 0, json.dumps(writes), replace])
    return json.loads(got)


def test_qmerge_t_merges_the_rows_marker_with_the_writes(world):
    """The world's row is marked f F, s S, t S."""
    assert _qmerge(world, {"w": "S"}) == {"f": "F", "s": "S", "t": "S", "w": "S"}
    assert _qmerge(world, {"s": "", "n": ""}) == {"f": "F", "t": "S"}
    assert _qmerge(world, {"p": "=f", "q": "=w"}) == {"f": "F", "s": "S", "t": "S", "p": "F"}
    assert _qmerge(world, {"p": "=s", "s": ""}, replace=1) == {"p": "S"}
    assert _qmerge(world, {}, replace=1) == {}


def test_a_typed_update_keeps_the_letters_it_did_not_write(world):
    """The UPDATE the translator writes for `SET r.w = '1.0'`: the AFTER UPDATE trigger kills the row's marker and
    installs the staged merge, so f, s and t keep their letters and w gets S."""
    cur, native, a, b = world["cur"], world["native"], world["a"], world["b"]
    key = ", ".join(f"Graph_KG.rdf_edges.{c}" for c in ("graph_id", "s", "p", "o_id", "ekey"))
    cur.execute(f"UPDATE Graph_KG.rdf_edges SET qualifiers = Graph_KG.CY_STAGE_QUAL_T({key}, "
                f"Graph_KG.CY_QMERGE_T({key}, ?, 0), Graph_KG.CY_QSET_T(qualifiers, ?, ?, ?)) "
                "WHERE graph_id = ? AND s = ?", ['{"w": "S"}', "w", "1.0", "string", "", a])
    world["conn"].commit()
    assert native.classMethodValue("Graph.KG.TypedStore", "Flush") == 1
    got = _one(cur, "SELECT qualifiers FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", a])
    assert json.loads(got)["w"] == "1.0"
    marker = native.classMethodValue("Graph.KG.Cypher.TypedProps", "RPropsMap", got, "", a, "R", b, 0)
    assert json.loads(marker)["w"] == "1.0" and json.loads(marker)["s"] == "0.95"
    assert native.get("^IVG.QualType", NUL, a, "R", b, 0) == _lb("f", "F", "s", "S", "t", "S", "w", "S").decode("latin-1")


# ------------------------------------------------------------------------------------------- every function from ObjectScript


#: the world's default-graph relationship, as a typed walk reads it (its marker: f a float, s and t strings): as
#: CY_RPROPS_MAP_T reads it, but the float f, an infinity, is its stored text, since IRIS reads a walk's relationships
#: again as JSON, which has no infinity (TypedProps.RelJson)
WORLD_PROPS = {"w": 1.0, "s": "0.95", "b": True, "t": "true", "n": 7, "x": "plain", "f": "INF", "sn": "NAN"}


def _walk_rels(w, fn, args):
    """The relationships of the one path walk `fn` answers, each {"type", "props"}."""
    paths = json.loads(_one(w["cur"], f"SELECT Graph_KG.{fn}({', '.join('?' for _ in args)})", args))
    assert len(paths) == 1, paths
    return json.loads(paths[0]["r"])


def _edge_id(w, s):
    return _one(w["cur"], "SELECT edge_id FROM Graph_KG.rdf_edges WHERE graph_id = ? AND s = ?", ["", s])


def _walks(w, s):
    """{walk: its one relationship} for the typed walks from `s` over its default-graph edge."""
    paths = ["CY_VLP_PATHS_T", [s, '["R"]', "out", 1, 1, 0, "", "Graph_KG.rdf_edges"]]
    chain = ["CY_VLP_CHAIN_T", [json.dumps([str(_edge_id(w, s))]), "out", "Graph_KG.rdf_edges"]]
    return {fn: _walk_rels(w, fn, args) for fn, args in (paths, chain)}


def test_the_typed_walks_read_each_relationship_by_its_marker(world):
    for fn, rels in _walks(world, world["a"]).items():
        assert [r["type"] for r in rels] == ["R"], fn
        got = rels[0]["props"]
        assert got == WORLD_PROPS, fn
        for k, v in WORLD_PROPS.items():
            _same(got[k], v)


def test_the_typed_walks_read_every_json_kind_and_the_4_8_0_spellings(more):
    for fn, rels in _walks(more, more["b"]).items():
        got = rels[0]["props"]
        assert got == MORE_WANT, fn
        for k, v in MORE_WANT.items():
            _same(got[k], v)


def test_the_4_8_0_walk_keeps_its_reading(world):
    """FR-026: CY_VLP_PATHS reads the marked string "0.95" as 4.8.0 does, the number."""
    rels = _walk_rels(world, "CY_VLP_PATHS", [world["a"], '["R"]', "out", 1, 1, 0, "", "Graph_KG.rdf_edges"])
    assert rels[0]["props"]["s"] == 0.95 and rels[0]["props"]["t"] is True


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
        ("CY_QCOPY_T", ['{"a":1}', "w", world["quals"], "w"]),
    ]
    for name, args in cases:
        cls = name.replace("_", "")
        from_os = call(f"Graph.KG.func{cls}", cls, *args)
        from_sql = _one(cur, f"SELECT Graph_KG.{name}({', '.join('?' for _ in args)})", args)
        assert str(from_os) == str(from_sql), name
    assert call("Graph.KG.funcCYQSETT", "CYQSETT", '{"a":1}', "w", "3", "float") == '{"a":1,"w":3.0}'


# ------------------------------------------------------------------------------------------ Graph.KG.Cypher.TypedProps.GetT


@pytest.mark.parametrize("force_sql", [0, 1], ids=["direct", "sql"])
@pytest.mark.parametrize("key,val,kind", [
    ("s_true", "true", "S"),
    ("b_true", "true", ""),
    ("s_nul", NUL, "S"),
    ("s_empty", "", ""),
    ("s_list", "[1, 2]", "S"),
    ("i_30", "30", ""),
    ("s_alice", "Alice", ""),
])
def test_get_t(world, key, val, kind, force_sql):
    got = json.loads(world["native"].classMethodValue("Graph.KG.Cypher.TypedProps", "GetTJson", "", world["a"], key,
                                                       force_sql))
    assert got["found"] is True and got["kind"] == kind and str(got["val"]) == val


def test_get_t_named_graph_and_missing(world):
    call = world["native"].classMethodValue
    assert json.loads(call("Graph.KG.Cypher.TypedProps", "GetTJson", world["named"], world["a"], "s_true"))["kind"] == "S"
    assert json.loads(call("Graph.KG.Cypher.TypedProps", "GetTJson", world["named"], world["a"], "b_true"))["kind"] == ""
    assert json.loads(call("Graph.KG.Cypher.TypedProps", "GetTJson", "", world["a"], "nope")) == {"found": False, "kind": ""}


# ------------------------------------------------------------------------------------------------------------ Prop_SetT


def _store_deployed(native) -> bool:
    return bool(native.classMethodValue("%Dictionary.CompiledMethod", "%ExistsId", "Graph.KG.TypedStore||StageProp"))


def test_prop_set_t_stages_the_marker_for_the_trigger(world):
    cur, native, a = world["cur"], world["native"], world["a"]
    assert _store_deployed(native)
    cur.execute('UPDATE Graph_KG.rdf_props SET val = Graph_KG.Prop_SetT(%ID, val, ?, ?) WHERE graph_id = ? AND s = ? '
                'AND "key" = ?', ["false", "S", "", a, "s_alice"])
    assert native.get("^IVG.PropType", NUL, a, "s_alice") == "S"
    cur.execute('UPDATE Graph_KG.rdf_props SET val = Graph_KG.Prop_SetT(%ID, val, ?, ?) WHERE graph_id = ? AND s = ? '
                'AND "key" = ?', ["false", "", "", a, "s_alice"])
    assert native.get("^IVG.PropType", NUL, a, "s_alice") is None


def test_prop_set_t_without_a_marker_writes_as_prop_set(world):
    """No marker: Prop_SetT is Prop_Set (the 4.7.0 row 35 retype of identical text included)."""
    cur, a = world["cur"], world["a"]
    cur.execute('UPDATE Graph_KG.rdf_props SET val = Graph_KG.Prop_SetT(%ID, val, ?, ?) WHERE graph_id = ? AND s = ? '
                'AND "key" = ?', [31, "", "", a, "i_30"])
    assert _typed_t(world, "", "i_30") == MARK + "N31"
    cur.execute('UPDATE Graph_KG.rdf_props SET val = ? WHERE graph_id = ? AND s = ? AND "key" = ?', ["31", "", a, "i_30"])
    cur.execute('UPDATE Graph_KG.rdf_props SET val = Graph_KG.Prop_SetT(%ID, val, ?, ?) WHERE graph_id = ? AND s = ? '
                'AND "key" = ?', [31, "", "", a, "i_30"])
    assert _typed_t(world, "", "i_30") == MARK + "N31"


# ------------------------------------------------------------------------------------------- CY_TYPED_ID, CY_SORT_ID


@pytest.mark.parametrize("graph", ["", "named"])
def test_typed_id_reads_the_row_as_typed_t_reads_its_columns(world, graph):
    g = world["named"] if graph == "named" else ""
    world["cur"].execute('SELECT "key", Graph_KG.CY_TYPED_ID(%ID), Graph_KG.CY_TYPED_T(%EXACT(val), graph_id, s, "key"), '
                         'Graph_KG.CY_SORT_ID(%ID), Graph_KG.CY_SORT_T(val, Graph_KG.CY_PKIND_T(graph_id, s, "key")) '
                         "FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ?", [g, world["a"]])
    rows = world["cur"].fetchall()
    assert len(rows) == len([p for p in world["props"] if p[0] == g])
    for key, by_id, by_cols, sort_id, sort_cols in rows:
        assert (by_id, sort_id) == (by_cols, sort_cols), key


def test_typed_id_answers(world):
    cur = world["cur"]
    cur.execute('SELECT "key", Graph_KG.CY_TYPED_ID(%ID) FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ?',
                ["", world["a"]])
    got = dict(cur.fetchall())
    assert got["s_true"] == MARK + "Strue" and got["b_true"] == "true"
    assert got["s_nul"] == MARK + "S" + NUL and got["i_30"] == MARK + "N30" and got["f_2_5"] == MARK + "D2.5"
    assert got["s_empty"] == _typed_old(world, "", "s_empty")


def test_typed_id_of_no_row_is_null(world):
    assert _one(world["cur"], "SELECT Graph_KG.CY_TYPED_ID(NULL)") in (None, "")
