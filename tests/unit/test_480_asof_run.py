"""Spec 265 story 3 (IVG 4.8.0): running a statement as of a revision, with the database replaced by fakes. No IRIS.

The ledger returns a state built by hand, the scratch tables record what they are asked to do, and the store answers the
SQL it is given with rows written here. What is asserted is the order and the refusals: a write, a construct a
reconstruction cannot answer, or an answer that depends on an unreadable item must stop before anything is loaded; the
scratch rows are cleared whether the read worked or not; the SQL names the scratch tables and no live one; and the
unreadable marker is never returned as a value unless the caller asked for it.
"""

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import asof as A
from iris_vector_graph.ledger import asof_run as AR
from iris_vector_graph.ledger import asof_scratch as S
from iris_vector_graph.ledger.client import RevisionInfo
from iris_vector_graph.ledger.errors import (
    AsOfUnreadableError,
    AsOfUnsupportedError,
    AsOfWriteRefusedError,
)
from iris_vector_graph.ledger.replay import GraphState, NodeState
from iris_vector_graph.ledger.state_root import UNREADABLE
from iris_vector_graph.result import IVGResult

REV = RevisionInfo(
    seq=3, revision_id="rev3", parent_id="rev2", kind="changeset", actor="a", actor_type="human",
    conn_user="_SYSTEM", committed_ms=1_700_000_005_000, op_count=1,
)


def _state(unreadable=False):
    st = GraphState()
    st.nodes["a"] = NodeState({"Person"}, {"name": "Ann"})
    st.nodes["b"] = NodeState({"Person"}, {"name": UNREADABLE if unreadable else "Bo"})
    return st


class FakeLedger:
    def __init__(self, state):
        self.state, self.calls = state, []

    def read_as_of(self, at):
        self.calls.append(at)
        served = A.AsOfServed(
            revision=REV, selector="seq", requested=3, head_seq=5, unreadable_items=tuple(self.state.unreadable_items())
        )
        return self.state, served


class FakeStore:
    def __init__(self, rows=(), error=None, boom=None):
        self.sqls, self.rows, self.error, self.boom = [], rows, error, boom

    def execute_sql(self, sql, params, read_only=True):
        self.sqls.append((sql, params))
        if self.boom:
            raise self.boom
        return IVGResult(columns=["n_name"], rows=[list(r) for r in self.rows], error=self.error)


class FakeScratch:
    log = []

    def __init__(self, conn, **kw):
        pass

    def ensure(self):
        FakeScratch.log.append("ensure")

    def load(self, state):
        FakeScratch.log.append("load")
        return 0

    def load_rows(self, rows):
        FakeScratch.log.append("load")
        return 0

    def clear(self):
        FakeScratch.log.append("clear")


class Engine:
    _schema_prefix = "Graph_KG"
    _store_capabilities = {"native_sql": True}

    def __init__(self, state, store, temporal=False):
        self.ledger = FakeLedger(state)
        self._store = store
        self.conn = MagicMock()
        self.live_reads = []
        self.temporal, self.temporal_probes = temporal, 0

    def has_temporal_edges(self):
        self.temporal_probes += 1
        return self.temporal

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, source_label, predicate, target_label):
        return None

    def _more_than_one_graph(self):
        self.live_reads.append("graphs")
        return False


@pytest.fixture(autouse=True)
def scratch(monkeypatch):
    FakeScratch.log = []
    monkeypatch.setattr(S, "AsOfScratch", FakeScratch)
    return FakeScratch


def run(engine, text, **kw):
    return AR.run_as_of(engine, text, {}, 3, **kw)


Q = "MATCH (n:Person) RETURN n.name AS n_name ORDER BY n.name"


# --------------------------------------------------------------------------- #
# what stops before anything is read or loaded
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text", ["CREATE (n:X)", "MATCH (n) SET n.a = 1", "MATCH (n) DELETE n"])
def test_a_write_is_refused_before_the_ledger_is_read_or_anything_loaded(text, scratch):
    eng = Engine(_state(), FakeStore())
    with pytest.raises(AsOfWriteRefusedError):
        run(eng, text)
    assert eng.ledger.calls == [] and scratch.log == [] and eng._store.sqls == []


@pytest.mark.parametrize(
    "text",
    [
        "MATCH p = shortestPath((a {id:'x'})-[*]-(b {id:'y'})) RETURN p",
        "CALL db.labels() YIELD label RETURN label",
    ],
)
def test_what_a_reconstruction_cannot_answer_is_refused_before_anything_is_read(text, scratch):
    eng = Engine(_state(), FakeStore())
    with pytest.raises(AsOfUnsupportedError):
        run(eng, text)
    assert eng.ledger.calls == [] and scratch.log == [] and eng._store.sqls == []


def test_an_unknown_unreadable_option_is_refused_up_front(scratch):
    eng = Engine(_state(), FakeStore())
    with pytest.raises(ValueError, match="unreadable"):
        run(eng, Q, unreadable="ignore")
    assert eng.ledger.calls == []


def test_an_answer_that_depends_on_an_unreadable_item_fails_naming_it_and_loads_nothing(scratch):
    eng = Engine(_state(unreadable=True), FakeStore(rows=[("Ann",)]))
    with pytest.raises(AsOfUnreadableError) as ei:
        run(eng, Q)
    assert ei.value.items == [("node", "b", "prop:name")]
    assert scratch.log == [] and eng._store.sqls == []


def test_a_statement_that_does_not_read_the_unreadable_item_runs(scratch):
    eng = Engine(_state(unreadable=True), FakeStore(rows=[(2,)]))
    res = run(eng, "MATCH (n:Person) RETURN count(n) AS n_name")
    assert res.rows == [[2]]
    assert res.as_of.unreadable_items == (("node", "b", "prop:name"),) and res.as_of.unreadable_depended_on == ()


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #


def test_the_state_is_loaded_then_the_statement_runs_over_the_scratch_tables_then_they_are_cleared(scratch):
    eng = Engine(_state(), FakeStore(rows=[("Ann",), ("Bo",)]))
    res = run(eng, Q)
    assert scratch.log == ["ensure", "load", "clear"]
    [(sql, _)] = eng._store.sqls
    assert S.SCHEMA in sql and "Graph_KG.rdf_props" not in sql and "Graph_KG.nodes" not in sql
    assert res.rows == [["Ann"], ["Bo"]] and res.error is None
    assert eng.ledger.calls == [3]


def test_the_result_says_which_revision_served_it(scratch):
    res = run(Engine(_state(), FakeStore(rows=[("Ann",)])), Q)
    assert (res.as_of.seq, res.as_of.revision_id, res.as_of.commit_time_ms) == (3, "rev3", 1_700_000_005_000)
    assert res.as_of.selector == "seq" and res.as_of.head_seq == 5


def test_the_scratch_rows_are_cleared_when_the_statement_fails(scratch):
    eng = Engine(_state(), FakeStore(boom=RuntimeError("the connection dropped")))
    with pytest.raises(RuntimeError, match="dropped"):
        run(eng, Q)
    assert scratch.log == ["ensure", "load", "clear"]


def test_the_probe_of_the_live_namespace_is_not_asked_and_the_graphs_are_always_correlated(scratch):
    eng = Engine(_state(), FakeStore(rows=[("Ann",)]))
    run(eng, Q)
    assert eng.live_reads == []


def test_a_mapped_label_is_refused_because_it_would_read_a_live_table(scratch):
    eng = Engine(_state(), FakeStore())
    eng.get_table_mapping = lambda label: {"label": label, "sql_table": "Live.Patients"}
    with pytest.raises(AsOfUnsupportedError, match="mapped"):
        run(eng, Q)
    assert scratch.log == []


def test_a_relationship_mapped_to_a_live_table_is_refused_and_the_translator_asks_with_both_labels(scratch):
    asked = []
    eng = Engine(_state(), FakeStore())
    eng.get_rel_mapping = lambda s, p, t: asked.append((s, p, t)) or {"via_table": "Live.Works"}
    with pytest.raises(AsOfUnsupportedError, match="mapped"):
        run(eng, "MATCH (p:Person)-[:WORKS_AT]->(c:Company) RETURN count(p) AS n_name")
    assert asked == [("Person", "WORKS_AT", "Company")] and scratch.log == []


def test_a_typed_relationship_with_no_mapping_runs(scratch):
    eng = Engine(_state(), FakeStore(rows=[(1,)]))
    res = run(eng, "MATCH (p:Person)-[:WORKS_AT]->(c:Company) RETURN count(p) AS n_name")
    assert res.rows == [[1]]


# A temporal edge is not in the ledger (temporal writes create no revisions), so a statement that reads any relationship
# of a namespace that holds one would answer without it and call that the graph as of the revision. Refused up front.
REL_READS = [
    "MATCH (a)-[r:KNOWS]->(b) RETURN r['ts'] AS n_name",
    "MATCH (a)-[r:KNOWS]->(b) RETURN properties(r).ts AS n_name",
    "MATCH (a)-[r:KNOWS]->(b) RETURN count(r) AS n_name",
    "MATCH (a)-[:KNOWS]->(b) RETURN b.name AS n_name",
    "MATCH (a:Person) WHERE EXISTS { (a)-[:KNOWS]->() } RETURN a.name AS n_name",
    "MATCH (a:Person) RETURN [(a)-[:KNOWS]->(x) | x.name] AS n_name",
]


@pytest.mark.parametrize("text", REL_READS)
def test_a_statement_that_reads_a_relationship_is_refused_when_the_namespace_holds_temporal_edges(text, scratch):
    eng = Engine(_state(), FakeStore(rows=[(1,)]), temporal=True)
    with pytest.raises(AsOfUnsupportedError, match="temporal"):
        run(eng, text)
    assert eng.ledger.calls == [] and scratch.log == [] and eng._store.sqls == []


@pytest.mark.parametrize("text", REL_READS[2:4])
def test_the_same_statement_runs_when_the_namespace_holds_no_temporal_edge(text, scratch):
    eng = Engine(_state(), FakeStore(rows=[(1,)]), temporal=False)
    assert run(eng, text).rows == [[1]]
    assert eng.temporal_probes == 1


def test_a_statement_that_reads_only_nodes_runs_even_when_the_namespace_holds_temporal_edges(scratch):
    eng = Engine(_state(), FakeStore(rows=[("Ann",), ("Bo",)]), temporal=True)
    assert run(eng, Q).rows == [["Ann"], ["Bo"]]
    assert eng.temporal_probes == 0  # a node-only statement never asks


def test_a_probe_that_cannot_tell_refuses_the_statement_it_does_not_answer_from_a_guess(scratch):
    eng = Engine(_state(), FakeStore(rows=[(1,)]))

    def broken():
        raise RuntimeError("no native connection")

    eng.has_temporal_edges = broken
    with pytest.raises(AsOfUnsupportedError, match="could not be checked"):
        run(eng, REL_READS[3])
    assert eng.ledger.calls == [] and scratch.log == []


@pytest.mark.parametrize(
    "first_graph, held",
    [(None, False), ("", False), (0, True), ("g1", True)],
    ids=["none", "empty string", "default graph key 0", "named graph"],
)
def test_the_engine_says_a_namespace_holds_temporal_edges_when_the_first_graph_key_of_tout_exists(first_graph, held):
    from iris_vector_graph.engine import IRISGraphEngine

    native = MagicMock()
    native.nextSubscript.return_value = first_graph
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    eng._iris_obj = lambda: native
    assert eng.has_temporal_edges() is held
    native.nextSubscript.assert_called_once_with(False, "^KG", "tout", "")


def test_a_statement_whose_sql_would_name_a_live_table_is_refused_before_loading(scratch, monkeypatch):
    eng = Engine(_state(), FakeStore())
    monkeypatch.setattr(
        AR, "_translate", lambda engine, parsed, params: _Translated("SELECT * FROM Graph_KG.rdf_props")
    )
    with pytest.raises(AsOfUnsupportedError, match="rdf_props"):
        run(eng, Q)
    assert scratch.log == [] and eng._store.sqls == []


class _Translated:
    def __init__(self, sql):
        self.sql, self.parameters, self.var_length_paths, self.is_transactional = sql, [[]], [], False
        self.return_items = None
        self.parsed_query = None
        self.query_metadata = None


def test_an_sql_error_comes_back_on_the_result_or_raises_when_asked(scratch):
    eng = Engine(_state(), FakeStore(error="SQLCODE -29"))
    assert run(eng, Q).error == "SQLCODE -29"
    with pytest.raises(RuntimeError, match="-29"):
        run(eng, Q, raise_on_error=True)


# --------------------------------------------------------------------------- #
# the marker
# --------------------------------------------------------------------------- #


def test_the_marker_in_an_answer_the_analysis_did_not_expect_fails_the_read_rather_than_returning_it(scratch, monkeypatch):
    # the statement is judged not to depend on the unreadable item, and the answer holds the marker anyway
    eng = Engine(_state(unreadable=True), FakeStore(rows=[("Ann",), (S.MARKER,)]))
    monkeypatch.setattr(AR, "unreadable_dependencies", lambda parsed, items, params=None: [])
    with pytest.raises(AsOfUnreadableError) as ei:
        run(eng, Q)
    assert ei.value.items == [("node", "b", "prop:name")]
    assert scratch.log[-1] == "clear"


def test_asked_for_the_marker_the_caller_gets_the_unreadable_value_where_it_was(scratch):
    eng = Engine(_state(unreadable=True), FakeStore(rows=[("Ann",), (S.MARKER,)]))
    res = run(eng, Q, unreadable="marker")
    assert res.rows == [["Ann"], [UNREADABLE]]
    assert res.rows[1][0] is not None and res.rows[1][0] != ""
    assert res.as_of.unreadable_depended_on == (("node", "b", "prop:name"),)
    assert scratch.log == ["ensure", "load", "clear"]


def test_the_marker_is_found_inside_a_list_or_a_map_a_statement_returns(scratch):
    eng = Engine(_state(unreadable=True), FakeStore(rows=[(["x", S.MARKER],), ({"k": S.MARKER},)]))
    res = run(eng, Q, unreadable="marker")
    assert res.rows == [[["x", UNREADABLE]], [{"k": UNREADABLE}]]


# --------------------------------------------------------------------------- #
# spec 266 T055: the scratch rows carry their revision's markers
# --------------------------------------------------------------------------- #


#: what spec 266 added to the IVG Schema and an untyped namespace's as-of SQL must not name
_NAMES_4_9_0 = ("CY_TYPED_AT", "CY_RPROP_AT", "_T(", "_ID(", "vmark", "qmarks")
_READS = ("MATCH (n:Person) RETURN n.name AS n_name",
          "MATCH (a:Person)-[r:KNOWS]->(b) RETURN r.w AS w, properties(a) AS p ORDER BY w")


def _typed(engine, on):
    engine._typed_storage = on
    return engine


@pytest.mark.parametrize("text", _READS)
@pytest.mark.parametrize("marked", [True, False], ids=["marked", "unmarked"])
def test_a_typed_namespaces_as_of_read_reads_through_the_marker_readers_whatever_its_rows_carry(scratch, text, marked):
    """A relationship -0.0 needs no marker (a JSON number), and CY_REL_PROP, 4.8.0's reader, answers it 0.0: on a
    typed namespace every as-of read goes through CY_TYPED_AT and CY_RPROP_AT, marked rows or not."""
    from iris_vector_graph.ledger.record_types import typed

    st = GraphState()
    st.nodes["a"] = NodeState({"Person"}, {"name": typed("true", "string") if marked else "Ann"})
    eng = _typed(Engine(st, FakeStore(rows=[("Ann",)])), True)
    run(eng, text)
    [(sql, _)] = eng._store.sqls
    assert ("CY_RPROP_AT(" if "r.w" in text else "CY_TYPED_AT(") in sql, sql


@pytest.mark.parametrize("text", _READS)
@pytest.mark.parametrize("typed_attr", [False, None], ids=["untyped", "unknown"])
def test_an_untyped_namespaces_as_of_read_names_no_4_9_0_function(scratch, text, typed_attr):
    """An untyped namespace may hold the functions an earlier release deployed: its as-of SQL is 4.8.0's."""
    eng = Engine(_state(), FakeStore(rows=[("Ann",)]))
    if typed_attr is not None:
        _typed(eng, typed_attr)
    run(eng, text)
    [(sql, _)] = eng._store.sqls
    assert not [n for n in _NAMES_4_9_0 if n in sql], sql
