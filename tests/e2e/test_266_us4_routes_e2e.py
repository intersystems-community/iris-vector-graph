"""Spec 266 T051: two ledger routes that write values outside the apply (inventory 1a rows 14 and 15, 1b row 24).

* ``post_commit_properties`` (N14) writes each property by SQL after the revision. 4.8.0 bound the raw Python value,
  so ``True`` was stored as the integer 1. A 4.9.0 commit stores each value as ``typed_kinds.node_stored`` does, with
  its marker.
* An as-of read (N15, E24) loads the replayed state into the scratch tables and runs the statement over them. Each
  value it answers has the kind its revision recorded: the scratch rows hold the value natively, not ``str(val)``.

The values a cell expects are the ones it committed (tests/e2e/typed266_us4.py reads them from IRIS).

    IVG_NS_IVG470U4=IVG470U4 pytest tests/e2e/test_266_us4_routes_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.ledger import Changeset
from iris_vector_graph.typed_kinds import _kind_of
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.fixtures.typed_values import CASE_BY_ID

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

KNOWN_PATH = Path(__file__).with_name("typed266_us4_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US4_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

P = "v266u4r_"
REL = "T266U4R"
POST_CASES = ["bool_true", "bool_false", "int_1", "float_0_95", "float_1_0", "str_true", "str_1", "str_p1d",
              "list_12", "map_a1", "str_empty"]
ASOF_CASES = ["int_1", "float_0_95", "float_1_0", "float_1e20", "float_1e300", "float_nan", "float_inf", "float_ninf",
              "float_neg0", "bool_true", "bool_false", "str_1", "str_0_95", "str_true", "str_list", "str_p1d", "list_12",
              "list_nested", "map_a1", "str_empty", "str_char1"]
#: as-of cases beside the shared fixture's: a float past what a 64-bit integer holds, which a $DOUBLE keeps
EXTRA_VALUES = {"float_1e300": 1e300}


def _value(case_id):
    return EXTRA_VALUES[case_id] if case_id in EXTRA_VALUES else CASE_BY_ID[case_id].value


@pytest.fixture(autouse=True)
def _known_failure(request):
    u4.mark_known(request, KNOWN)


@pytest.fixture(scope="module")
def world():
    w = u4.World(P)
    yield w
    w.close()


@pytest.fixture()
def w(world):
    world.reset()
    yield world


@pytest.mark.parametrize("case_id", POST_CASES)
def test_post_commit_properties_store_each_kind(w, case_id):
    value = CASE_BY_ID[case_id].value
    n = P + "post_" + case_id
    cs = Changeset(actor="user:t266", actor_type="human", post_commit_properties={n: {"k": value}})
    cs.create_node(n, ["T266"])
    result = w.ledger.commit(cs)
    assert result.post_commit_applied, result.post_commit_error
    found, kind, got = w.node_read(n, "k")
    assert found and u4.same(kind, got, value), f"post_commit {value!r} reads {kind} {got!r}"
    assert w.node_marker(n, "k") == typed_kinds.node_marker(_kind_of(value), value)


def test_post_commit_revision_id_is_the_revision_id_string(w):
    from iris_vector_graph.ledger.changeset import REVISION_ID_SENTINEL

    n = P + "post_rev"
    cs = Changeset(actor="user:t266", actor_type="human", post_commit_properties={n: {"rev": REVISION_ID_SENTINEL}})
    cs.create_node(n, ["T266"])
    result = w.ledger.commit(cs)
    assert w.node_read(n, "rev") == (True, "string", result.revision.revision_id)


def _rows(result):
    return result["rows"] if isinstance(result, dict) else result.rows


@pytest.mark.parametrize("case_id", ASOF_CASES)
def test_an_as_of_read_answers_each_node_value_with_its_kind(w, case_id):
    value = _value(case_id)
    n = P + "asof_" + case_id
    r1 = w.commit(lambda c: c.create_node(n, ["T266"], {"k": value}))
    w.commit(lambda c: c.set_property(n, "k", "later"))
    rows = _rows(w.engine.execute_cypher(f"MATCH (x {{node_id: '{n}'}}) RETURN x.k", as_of=r1.revision.revision_id))
    assert len(rows) == 1, rows
    got = rows[0][0]
    assert u4.same(_kind_of(got), got, value), f"as of r1 {n}.k is {got!r}, committed {value!r}"


@pytest.mark.parametrize("case_id", ASOF_CASES)
def test_an_as_of_read_answers_each_qualifier_with_its_kind(w, case_id):
    value = _value(case_id)
    a, b = P + "asofq_" + case_id + "_a", P + "asofq_" + case_id + "_b"
    r1 = w.commit(lambda c: (c.create_node(a, ["T266"]), c.create_node(b, ["T266"]),
                             c.create_relationship(a, REL, b, {"k": value})))
    w.commit(lambda c: c.set_qualifier((a, REL, b), "k", "later"))
    rows = _rows(w.engine.execute_cypher(
        f"MATCH ({{node_id: '{a}'}})-[r:{REL}]->({{node_id: '{b}'}}) RETURN r.k", as_of=r1.revision.revision_id))
    assert len(rows) == 1, rows
    got = rows[0][0]
    assert u4.same(_kind_of(got), got, value), f"as of r1 r.k is {got!r}, committed {value!r}"


@pytest.mark.parametrize("leaf", ["\x01D5", "\x01Sx", "\x01N5"])
def test_an_unmarked_leaf_that_begins_with_char_1_reads_as_the_string_as_of(w, leaf):
    """A leaf with no marker (an untyped 4.8.0 record: the row's qmarks is NULL) whose text begins with $Char(1) is
    the user's string: CY_RPROP_AT marks it "S", so the as-of column's decoding reads no mark of its own into it."""
    from iris_vector_graph._engine.query import _finish_sql_result
    from iris_vector_graph.cypher import translator
    from iris_vector_graph.cypher.parser import parse_query
    from iris_vector_graph.result import IVGResult

    schema = w.engine._ivg_schema
    ((raw,),) = w.sql(f"SELECT {schema}.CY_RPROP_AT(?, NULL, '$.k')", [json.dumps({"k": leaf})])
    assert raw == "\x01S" + leaf
    with translator.data_schema("IVGASOF1"), translator.as_of_marks(True):
        sq = translator.translate_to_sql(parse_query(f"MATCH (a)-[r:{REL}]->(b) RETURN r.k AS k"), {})
    assert _finish_sql_result(IVGResult(columns=["k"], rows=[[raw]]), sq).rows == [[leaf]]


_ASOF_FILTER = pytest.mark.xfail(strict=True, reason=u4.WHY["L-asof-filter"])


@pytest.mark.parametrize("cypher, want", [
    pytest.param("MATCH (x:T266AF) WHERE x.k > 5 RETURN x.node_id ORDER BY x.node_id", ["ten"], marks=_ASOF_FILTER,
                 id=">"),
    pytest.param("MATCH (x:T266AF) WHERE x.k = 10.0 RETURN x.node_id ORDER BY x.node_id", ["ten"], marks=_ASOF_FILTER,
                 id="="),
    # 2.0 sorts before 10.0 by value and after it as text: CY_SORT_KEY orders number text by its value
    pytest.param("MATCH (x:T266AF) RETURN x.node_id ORDER BY x.k, x.node_id", ["two", "ten"], id="order"),
])
def test_an_as_of_read_compares_and_sorts_a_float_by_value(w, cypher, want):
    ids = {"two": P + "asoff_two", "ten": P + "asoff_ten"}
    r1 = w.commit(lambda c: (c.create_node(ids["two"], ["T266AF"], {"k": 2.0}),
                             c.create_node(ids["ten"], ["T266AF"], {"k": 10.0})))
    w.commit(lambda c: (c.set_property(ids["two"], "k", "later"), c.set_property(ids["ten"], "k", "later")))
    rows = _rows(w.engine.execute_cypher(cypher, as_of=r1.revision.revision_id))
    assert [r[0] for r in rows] == [ids[k] for k in want]
