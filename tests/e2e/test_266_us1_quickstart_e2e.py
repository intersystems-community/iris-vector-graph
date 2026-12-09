"""Spec 266 T023 (US1): spec.md User Story 1 scenario 1 and quickstart.md "A string stays a string", verbatim.

The node ids carry this run's tag, so a rerun meets none of an earlier run's nodes; the statements are otherwise the
quickstart's. The strings need create_node to set their markers (T024, t266-store): until that lands on this branch,
the scenario and the quickstart's first read are strict xfails on exactly the assertion.

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_us1_quickstart_e2e.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from tests.e2e import ns262, scratch_vars

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")


def _create_node_marks() -> bool:
    """Whether create_node sets markers on this branch (T024): its code names the typed marker writer."""
    from tests.unit import _code

    return "node_marker" in _code.module_names("iris_vector_graph._engine.nodes_edges")


NEEDS_T024 = pytest.mark.xfail(not _create_node_marks(), strict=True, raises=AssertionError,
                               reason="create_node sets no marker before T024 (t266-store)")


@pytest.fixture(scope="module")
def engine():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    eng = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS)
    assert eng._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    yield eng
    conn.close()


@pytest.fixture()
def tag():
    return f"qs266_{uuid.uuid4().hex[:8]}_"


@NEEDS_T024
def test_quickstart_a_string_stays_a_string(engine, tag):
    engine.create_node(tag + "note1", labels=["Note"], properties={"text": "[1, 2]", "flag": "true", "z": "\u0000"})
    rows = engine.execute_cypher(f"MATCH (n:Note {{id: '{tag}note1'}}) RETURN n.text, n.flag, n.z")["rows"]
    assert rows == [['[1, 2]', 'true', '\x00']]


def test_quickstart_a_boolean_and_a_list_stay_themselves(engine, tag):
    engine.execute_cypher(f"CREATE (:Note {{id: '{tag}note2', flag: true, tags: ['a', 'b']}})")
    rows = engine.execute_cypher(f"MATCH (n:Note {{id: '{tag}note2'}}) RETURN n.flag, n.tags")["rows"]
    assert rows == [[True, ['a', 'b']]]
    assert type(rows[0][0]) is bool


@NEEDS_T024
def test_us1_scenario_1_four_strings_read_back_as_strings(engine, tag):
    engine.create_node(tag + "s1", properties={"t": "true", "l": "[1, 2]", "m": '{"a": 1}', "z": "\u0000"})
    rows = engine.execute_cypher(f"MATCH (n {{id: '{tag}s1'}}) RETURN n.t, n.l, n.m, n.z")["rows"]
    assert rows == [["true", "[1, 2]", '{"a": 1}', "\x00"]]
    assert all(type(v) is str for v in rows[0])


def test_us1_scenario_3_the_other_kinds_read_back_as_themselves(engine, tag):
    engine.create_node(tag + "s3", properties={"t": True, "l": [1, 2], "m": {"a": 1}, "z": ""})
    rows = engine.execute_cypher(f"MATCH (n {{id: '{tag}s3'}}) RETURN n.t, n.l, n.m, n.z")["rows"]
    assert rows == [[True, [1, 2], {"a": 1}, ""]]
    assert type(rows[0][0]) is bool
