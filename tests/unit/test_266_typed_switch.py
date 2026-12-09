"""Spec 266 US1: an engine on a typed namespace translates through the typed readers and writers.

A namespace has typed storage when ``^IVG.Typed("on")`` is 1 (Graph.KG.TypedStore.MarkTyped, run by
``initialize_schema()``). The engine reads that once (``_typed_storage``, asked again after setup sets its capabilities)
and the translator reads through the typed names for that translation only, so two engines on two namespaces in one
process keep their own. ``translator.TYPED_READS`` (the SC-005 gate's switch, engine-less) forces typed reads on.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.engine import IRISGraphEngine


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):  # no mapped tables: every label is a graph label
        return None


def _sql(cypher, engine):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=engine)
    return r.sql if isinstance(r.sql, str) else "\n".join(s for s in r.sql if isinstance(s, str))


@pytest.fixture(autouse=True)
def _forced_off(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


def test_a_typed_namespaces_engine_reads_the_row_and_the_typed_map():
    sql = _sql("MATCH (n:L) RETURN n.a, properties(n)", _Engine(True))
    assert "Graph_KG.CY_TYPED_ID(p2.%ID) AS n_a" in sql
    assert "CY_PROPS_MAP_T(" in sql and "CY_PROPS_MAP(" not in sql


@pytest.mark.parametrize("engine", [_Engine(False), None], ids=["untyped-namespace", "no-engine"])
def test_any_other_translation_is_4_8_0s(engine):
    sql = _sql("MATCH (n:L) RETURN n.a, properties(n)", engine)
    assert "CY_TYPED(" in sql and "CY_TYPED_ID" not in sql and "CY_PROPS_MAP_T" not in sql


def test_the_switch_is_per_translation():
    assert "CY_TYPED_ID" in _sql("MATCH (n:L) RETURN n.a", _Engine(True))
    assert "CY_TYPED_ID" not in _sql("MATCH (n:L) RETURN n.a", _Engine(False))
    assert translator._typed_on() is False  # nothing left behind


def test_typed_reads_forces_it_on(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", True)
    assert "CY_TYPED_ID" in _sql("MATCH (n:L) RETURN n.a", _Engine(False))


class _Native:
    def __init__(self, on):
        self.on, self.gets = on, []

    def get(self, *ref):
        self.gets.append(ref)
        return self.on


@pytest.mark.parametrize("on, typed", [(1, True), ("1", True), (None, False), ("", False), (0, False)])
def test_the_engine_reads_the_namespaces_typed_state_once(on, typed):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    nat = _Native(on)
    eng.__dict__["_iris_obj"] = lambda: nat
    assert eng._typed_storage is typed
    assert eng._typed_storage is typed
    assert nat.gets == [("^IVG.Typed", "on")]


def test_an_unreadable_state_is_untyped():
    eng = IRISGraphEngine.__new__(IRISGraphEngine)

    def boom():
        raise RuntimeError("<PROTECT>")

    eng.__dict__["_iris_obj"] = boom
    assert eng._typed_storage is False


def test_the_engines_node_value_read_is_the_rows_typed_read_on_a_typed_namespace():
    from iris_vector_graph.typed_kinds import node_value_sql

    assert node_value_sql("Graph_KG", True) == "Graph_KG.CY_TYPED_ID(%ID)"
    assert node_value_sql("RAG", False) == "RAG.CY_TYPED(val)"


def test_every_engine_read_of_a_node_value_goes_through_node_value_sql():
    """get_node(s), the property scans and query.py's property fetches read rdf_props.val through one helper, so a
    typed namespace reads each value with its marker (no `CY_TYPED(val)` spelled out in those modules)."""
    from tests.unit import _code

    for mod in ("iris_vector_graph._engine.nodes_edges", "iris_vector_graph._engine.query"):
        assert not [s for s in _code.module_strings(mod) if ".CY_TYPED(val)" in s], mod
        assert "node_value_sql" in _code.module_names(mod), mod


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        self.sql = sql

    def fetchall(self):
        return self.rows

    def close(self):
        pass


@pytest.mark.parametrize(
    "typed, want",
    [(True, [True, False, [1, 2], {"a": 1}, "true", 7, "x"]),
     (False, ["true", "false", "[1, 2]", '{"a": 1}', "true", 7, "x"])],
)
def test_the_property_scans_read_a_typed_namespaces_value_as_its_row_says(typed, want):
    """On a typed namespace an unmarked 'true' or list text is that boolean or list (a string spelled so carries the
    "S" marker), so get_property_pairs / _values / _pairs_like read each value as get_node does; 4.8.0's scans answer
    the stored text."""
    stored = ["true", "false", "[1, 2]", '{"a": 1}', "\x01Strue", "\x01N7", "x"]
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    eng.__dict__["_typed_on"] = typed
    eng.conn = type("C", (), {"cursor": lambda self: _Cursor([(f"n{i}", v) for i, v in enumerate(stored)])})()
    assert [v for _, v in eng.get_property_pairs("p")] == want
    assert [v for _, v in eng.get_property_pairs_like("p", "%")] == want
    eng.conn = type("C", (), {"cursor": lambda self: _Cursor([(v,) for v in stored])})()
    assert eng.get_property_values("p") == want
