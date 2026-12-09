"""Spec 266 T057, live: a namespace a 2.x, 3.x, 4.7.x or 4.8.0 release wrote upgrades to typed storage, and every
value written before the upgrade reads as 4.8.0 read it (FR-011, FR-017; US5 scenarios 1 and 5).

Per release (tests/e2e/helpers/typed_upgrade.py): the release's own code sets the namespace up and writes the value
fixture (every kind of tests/fixtures/typed_values.py and the pre-4.1.0 spellings ``'1'``, ``'0'``, ``'True'``,
``'False'``) through its ``create_node`` and ``create_edge``. The released 4.8.0 wheel upgrades it as an operator did
and reads every value with ``RETURN n.p`` and ``RETURN r.p``: those answers are the expected ones. Then this checkout's
``initialize_schema()`` (and ``upgrade_to_4_0_0()`` for a 2.x or 3.x install, which 4.8.0 already ran) turns typed
storage on, and the same reads must answer the same values with the same kinds.

Pinned by hand, from the releases' own writers (``str(v)`` before 4.1.0) and data-model.md's first table:

* a pre-4.1.0 boolean spelling is a string after the upgrade (FR-012): ``'1'``, ``'0'``, ``'True'``, ``'False'``
  read as those strings, and a 2.x or 3.x ``create_node`` of ``True`` (stored ``'True'``) reads as ``"True"``;
* a 2.x or 3.x ``create_edge`` stored its qualifiers with ``json.dumps``, so a NaN or an infinity is the token
  ``NaN``/``Infinity``, which is no JSON: 4.8.0's ``RETURN r.p`` fails on it (``CY_REL_PROP``, SQLCODE -149), and
  4.9.0's read of that value fails too, as it did;
* the upgrade writes no marker (FR-013), and ``status().typed_storage`` says typed storage is on;
* from then on a new write keeps its own kind: a string ``"true"`` on a node and a string ``"1"`` on a relationship
  read back as those strings, the float ``1.0`` as a float.

Namespace IVG_NS_IVG470U5L (a name only: the file builds it anew for each release).
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import typed_upgrade as tu

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5L")]

NS = os.environ.get("IVG_NS_IVG470U5L", "")
P = "u5"
#: The pre-4.0.0 relationship values 4.8.0 cannot read (the docstring's third point)
UNREADABLE = {(tag, "rel", case) for tag in tu.PRE_400 for case in ("float_nan", "float_inf", "float_ninf", "list_nan")}


@pytest.fixture(scope="module", params=tu.RELEASES)
def upgraded(request):
    from iris_vector_graph import IRISGraphEngine

    tag = request.param
    tu.build(tag, NS)
    written = tu.write_values(tag, NS, P)
    if tag != "v4.8.0":
        assert tu.upgrade_480(NS, pre_400=tag in tu.PRE_400) == {"blocked": []}
    before = tu.read_480(NS, P)
    conn = ns262.connect(NS)
    engine = IRISGraphEngine(conn, embedding_dimension=tu.DIM, namespace=NS, native_cypher=False)
    status = engine.initialize_schema()
    try:
        yield {"tag": tag, "conn": conn, "engine": engine, "written": written, "before": before, "status": status}
    finally:
        conn.close()
        import make_scratch_namespace  # scripts/dev, on the path through ns262

        make_scratch_namespace.drop(NS)


def _value(answer):
    """The one value of a one-row, one-column answer."""
    assert "rows" in answer, answer
    assert len(answer["rows"]) == 1, answer
    return answer["rows"][0][0]


@pytest.mark.parametrize("store", ["node", "rel"])
@pytest.mark.parametrize("case", sorted(tu.cases()))
def test_a_value_written_before_the_upgrade_reads_as_4_8_0_read_it(upgraded, store, case):
    """The whole answer, rows and all: a value the release refused to write is no row to 4.8.0 and to 4.9.0."""
    expected = upgraded["before"][store][case]
    got = tu.read_490(upgraded["engine"], P, [case])[store][case]
    if (upgraded["tag"], store, case) in UNREADABLE:
        assert "CY_REL_PROP" in expected.get("error", ""), expected
        assert "error" in got, f"{upgraded['tag']} {store} {case}: 4.8.0 could not read it, 4.9.0 reads {got}"
        return
    assert "error" not in expected, f"4.8.0 could not read {upgraded['tag']}'s {store} {case}: {expected['error']}"
    assert "error" not in got, f"{upgraded['tag']} {store} {case}: 4.9.0 raised {got['error']}"
    want, have = expected["rows"], got["rows"]
    assert tu.same_as_480(store, case, have, want), (
        f"{upgraded['tag']} {store} {case} (written: {upgraded['written'][store][case] or 'ok'}): 4.9.0 reads "
        f"{have!r}, 4.8.0 read {want!r}")


@pytest.mark.parametrize("case, text", sorted(tu.SPELLINGS.items()))
def test_a_pre_4_1_0_boolean_spelling_is_a_string(upgraded, case, text):
    got = _value(tu.read_490(upgraded["engine"], P, [case])["node"][case])
    assert (type(got), got) == (str, text)


def test_a_boolean_a_release_wrote_reads_as_that_release_stored_it(upgraded):
    """Before 4.1.0 ``str(True)``, the text ``'True'``; from 4.1.0 the boolean itself."""
    read = tu.read_490(upgraded["engine"], P, ["bool_true", "bool_false"])["node"]
    want = ("True", "False") if upgraded["tag"] in tu.PRE_400 else (True, False)
    got = (_value(read["bool_true"]), _value(read["bool_false"]))
    assert [(type(v), v) for v in got] == [(type(v), v) for v in want]


def test_the_upgrade_turns_typed_storage_on_and_writes_no_marker(upgraded):
    assert upgraded["status"]["typed_storage"]["on"] is True, upgraded["status"]["typed_storage"]
    typed = upgraded["engine"].status().typed_storage
    assert typed["on"] is True and typed["classes_typed"] is True, typed
    assert sum(typed["markers"].values()) == 0, typed


def test_a_new_write_keeps_its_own_kind(upgraded):
    engine = upgraded["engine"]
    engine.create_node(P + "new_s", labels=[tu.LABEL], properties={"p": "true", "f": 1.0})
    engine.create_node(P + "new_b", labels=[tu.LABEL])
    assert engine.create_edge(P + "new_s", tu.REL, P + "new_b", qualifiers={"p": "1"})
    rows = engine.execute_cypher(
        f"MATCH (a:{tu.LABEL} {{node_id: $id}})-[r:{tu.REL}]->() RETURN a.p, a.f, r.p", {"id": P + "new_s"},
        raise_on_error=True).rows
    assert len(rows) == 1, rows
    (s, f, r), = rows
    assert (type(s), s) == (str, "true")
    assert (type(f), f) == (float, 1.0)
    assert (type(r), r) == (str, "1")
