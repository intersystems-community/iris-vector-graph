"""Spec 265 story 3 (IVG 4.8.0): the SQL an as-of read runs names the scratch tables and no live one. No IRIS.

An as-of read loads the reconstruction into four global temporary tables of their own (process-private rows) and runs
the statement's own translation over them. The translation is the one every read gets; only the four data tables
(nodes, rdf_labels, rdf_props, rdf_edges) are named in the scratch schema, while the functions stay IVG's. The gate
refuses any SQL that still names a live table, or a live function that reads the live graph: it must fail loud, because
such a read would answer from the present and call it the past.
"""

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher import translator as T
from iris_vector_graph.ledger import asof_run as AR
from iris_vector_graph.ledger.errors import AsOfUnsupportedError

LIVE = "Graph_KG"
SCRATCH = "IVGASOF1"

STATEMENTS = [
    "MATCH (n:Person) WHERE n.age > 3 RETURN n.name, n.age ORDER BY n.name",
    "MATCH (a:Person)-[r:KNOWS]->(b) RETURN a.id, type(r), r.w, b.id",
    "MATCH (a:Person) RETURN labels(a), properties(a), keys(a), a",
    "MATCH (a)-[r]->(b) RETURN r, count(*)",
    "MATCH (a:Person) OPTIONAL MATCH (a)-[:KNOWS]->(b) RETURN a.id, collect(b.id)",
    "MATCH p=(a)-[:KNOWS]->(b) RETURN p",
    "MATCH (a:Person) WHERE (a)-[:KNOWS]->() RETURN a.id",
    "MATCH (p:Person)-[:WORKS_AT]->(:Company) RETURN count(p) AS staff",
    "MATCH (a:Person) WHERE NOT EXISTS { (a)-[:KNOWS]->(:Person) } RETURN a.name",
    "MATCH (a:Person)-[:KNOWS]->(b) WITH b, count(*) AS c WHERE c > 1 RETURN b.id, c",
]


class Engine:
    _schema_prefix = LIVE

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, source_label, predicate, target_label):
        return None


def sql_of(text, under=None):
    def go():
        r = T.translate_to_sql(parse_query(text), {}, engine=Engine())
        return r.sql if isinstance(r.sql, str) else "\n".join(r.sql)

    if under is None:
        return go()
    with T.data_schema(under):
        return go()


@pytest.mark.parametrize("text", STATEMENTS)
def test_without_the_scope_a_translation_names_the_live_tables_as_it_always_did(text):
    sql = sql_of(text)
    assert f"{SCRATCH}." not in sql
    assert re.search(rf"{LIVE}\.(nodes|rdf_edges)", sql)


@pytest.mark.parametrize("text", STATEMENTS)
def test_under_the_scope_the_data_tables_are_the_scratch_ones_and_no_live_table_is_named(text):
    sql = sql_of(text, SCRATCH)
    assert re.search(rf"{SCRATCH}\.(nodes|rdf_edges)", sql)
    assert not re.search(rf"{LIVE}\.(nodes|rdf_labels|rdf_props|rdf_edges)\b", sql), sql
    assert AR.live_names_in(sql, LIVE) == []


def test_the_functions_stay_in_the_live_schema_and_the_table_name_they_are_given_is_the_scratch_one():
    sql = sql_of("MATCH (a:Person) RETURN properties(a)", SCRATCH)
    assert f"{LIVE}.CY_PROPS_MAP(" in sql
    assert f"'{SCRATCH}.rdf_props'" in sql and f"'{LIVE}.rdf_props'" not in sql


def test_the_scope_ends_with_its_block_and_does_not_leak_into_another_translation():
    with T.data_schema(SCRATCH):
        pass
    assert f"{SCRATCH}." not in sql_of("MATCH (a) RETURN a.id")
    with pytest.raises(RuntimeError):
        with T.data_schema(SCRATCH):
            raise RuntimeError("inside")
    assert f"{SCRATCH}." not in sql_of("MATCH (a) RETURN a.id")


def test_the_scope_is_per_context_not_global():
    import contextvars

    seen = {}

    def other():
        seen["sql"] = sql_of("MATCH (a) RETURN a.id")

    with T.data_schema(SCRATCH):
        contextvars.Context().run(other)  # a fresh context does not inherit the scope's variable value... it copies none
    assert f"{LIVE}." in seen["sql"]


# --------------------------------------------------------------------------- #
# the gate
# --------------------------------------------------------------------------- #


def test_the_gate_names_a_live_data_table():
    sql = f"SELECT 1 FROM {LIVE}.rdf_props p JOIN {SCRATCH}.nodes n ON n.node_id = p.s"
    assert AR.live_names_in(sql, LIVE) == ["rdf_props"]


@pytest.mark.parametrize("fn", ["kg_PPR", "kg_KNN_VEC", "MatchEdges", "Prop_Set", "SomethingNew"])
def test_the_gate_names_a_live_function_that_reads_the_live_graph_or_is_not_known_to_be_pure(fn):
    assert AR.live_names_in(f"SELECT {LIVE}.{fn}(1)", LIVE) == [fn]


@pytest.mark.parametrize("fn", ["CY_TYPED", "CY_PROPS_MAP", "CY_REL_PROP", "JSON_VALUE", "JSON_ARRAYLENGTH", "JSON_KEYS", "CY_SORT_KEY"])
def test_the_gate_lets_the_pure_functions_through(fn):
    assert AR.live_names_in(f"SELECT {LIVE}.{fn}(1)", LIVE) == []


def _vlp(fn, table):
    return f"SELECT 1 FROM {SCRATCH}.nodes n JOIN JSON_TABLE({LIVE}.{fn}(n.node_id, '[]', 'out', 1, 3, 0, n.graph_id, '{table}', 'x'), '$[*]' COLUMNS(t VARCHAR(512) PATH '$.t')) v ON 1=1"


@pytest.mark.parametrize("fn", ["CY_VLP_PATHS", "CY_VLP_ENDS", "CY_VLP_CHAIN"])
def test_a_variable_length_walk_passes_the_gate_when_the_table_it_reads_is_the_scratch_one(fn):
    assert AR.live_names_in(_vlp(fn, f"{SCRATCH}.rdf_edges"), LIVE) == []


@pytest.mark.parametrize("fn", ["CY_VLP_PATHS", "CY_VLP_ENDS", "CY_VLP_CHAIN"])
def test_a_variable_length_walk_of_the_live_edge_table_is_refused_by_the_gate(fn):
    # the table named is a live one: the walk would read the present (and CY_VLP_ENDS answers from ^KG for it)
    assert AR.live_names_in(_vlp(fn, f"{LIVE}.rdf_edges"), LIVE) == [fn, "rdf_edges"]
    with pytest.raises(AsOfUnsupportedError):
        AR.refuse_live_names(_vlp(fn, f"{LIVE}.rdf_edges"), LIVE)


@pytest.mark.parametrize("fn", ["CY_VLP_PATHS", "CY_VLP_ENDS", "CY_VLP_CHAIN"])
def test_a_variable_length_walk_whose_table_is_neither_is_refused_not_trusted(fn):
    assert fn in AR.live_names_in(_vlp(fn, "Other.rdf_edges"), LIVE)


def test_the_gate_refusal_says_which_names_and_that_the_read_was_not_run():
    with pytest.raises(AsOfUnsupportedError, match="kg_PPR"):
        AR.refuse_live_names(f"SELECT {LIVE}.kg_PPR(1)", LIVE)
    AR.refuse_live_names(f"SELECT {LIVE}.CY_TYPED(1) FROM {SCRATCH}.nodes", LIVE)  # nothing to refuse
