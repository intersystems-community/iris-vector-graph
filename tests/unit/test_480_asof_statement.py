"""Spec 265 story 3 (IVG 4.8.0): what a statement run as of a revision may say, and what it depends on. No IRIS.

* a write clause is refused before anything is read or written (scenario 5, FR-019);
* what an as-of read cannot answer from a reconstruction is refused by name: a procedure call, a variable-length or
  shortest-path pattern, a temporal edge (FR-022). Never answered from the live graph;
* an answer that depends on an item recorded as unreadable fails naming it, and one that does not, runs (story 2
  scenario 6, FR-013). The dependence rule is conservative: it errs toward refusing, never toward fewer rows.
"""

import pytest

from iris_vector_graph.ledger import asof as A
from iris_vector_graph.ledger.errors import (
    AsOfUnreadableError,
    AsOfUnsupportedError,
    AsOfWriteRefusedError,
)

# --------------------------------------------------------------------------- #
# writes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "CREATE (n:Person {name: 'x'})",
        "MERGE (n:Person {id: 'x'})",
        "MATCH (n:Person) SET n.age = 3",
        "MATCH (n:Person) DELETE n",
        "MATCH (n:Person) DETACH DELETE n",
        "MATCH (n:Person) REMOVE n.age",
        "MATCH (n:Person) REMOVE n:Person",
        "MATCH (n) FOREACH (x IN [1] | CREATE (:X))",
        "CALL { CREATE (:X) } RETURN 1",
        "MATCH (n) RETURN n; CREATE (:X)",
        "MATCH (n) WITH n SET n.a = 1 RETURN n",
        "MATCH (a) RETURN a UNION CREATE (b:B) RETURN b",
    ],
)
def test_a_write_clause_is_refused_before_anything_runs(text):
    with pytest.raises(AsOfWriteRefusedError):
        A.check_statement(text)


def test_a_write_refusal_is_a_permission_error_like_read_only_is():
    with pytest.raises(PermissionError):
        A.check_statement("CREATE (n)")


def test_a_read_that_names_create_in_a_string_or_a_comment_is_a_read():
    A.check_statement("MATCH (n) WHERE n.name = 'CREATE me' RETURN n.name")
    A.check_statement("MATCH (n) // SET it\nRETURN n.name")


def test_a_statement_that_does_not_parse_is_a_syntax_error_not_a_write_refusal():
    with pytest.raises(Exception) as ei:
        A.check_statement("MATCH (n RETURN n")
    assert not isinstance(ei.value, AsOfWriteRefusedError)


# --------------------------------------------------------------------------- #
# what a reconstruction cannot answer
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text, what",
    [
        ("MATCH p = shortestPath((a {id:'x'})-[*]-(b {id:'y'})) RETURN p", "shortest-path"),
        ("MATCH p = allShortestPaths((a {id:'x'})-[:KNOWS*]-(b {id:'y'})) RETURN p", "shortest-path"),
        ("CALL db.labels() YIELD label RETURN label", "procedure"),
        ("CALL ivg.vector.search('Gene', 'embedding', [0.1], 5) YIELD node RETURN node", "procedure"),
        ("MATCH (a)-[r:KNOWS]->(b) WHERE r.ts >= 100 AND r.ts <= 200 RETURN b.id", "temporal"),
        ("MATCH (a)-[r:KNOWS]->(b) RETURN r.ts", "temporal"),
    ],
)
def test_what_a_reconstruction_cannot_answer_is_refused_by_name(text, what):
    with pytest.raises(AsOfUnsupportedError, match=what):
        A.check_statement(text)


@pytest.mark.parametrize(
    "text",
    [
        "MATCH (n:Person) WHERE n.age > 3 RETURN n.name ORDER BY n.name",
        "MATCH (a:Person)-[r:KNOWS]->(b) RETURN a.id, type(r), r.w, b.id",
        "MATCH (a:Person) OPTIONAL MATCH (a)-[:KNOWS]->(b) RETURN a.id, collect(b.id)",
        "MATCH (n) RETURN count(n)",
        "UNWIND [1, 2, 3] AS x RETURN x",
        "MATCH (n:Person) WITH n.name AS nm RETURN nm",
        "MATCH (a) RETURN a.id UNION MATCH (b) RETURN b.id",
        "MATCH (a:Person) WHERE EXISTS { (a)-[:KNOWS]->() } RETURN a.id",
        "MATCH (n) CALL { WITH n MATCH (n)-[:KNOWS]->(m) RETURN count(m) AS c } RETURN n.id, c",
        # a variable-length pattern is expanded by SQL over the scratch tables (CY_VLP_PATHS reads the table it is given)
        "MATCH (a)-[:KNOWS*1..3]->(b) RETURN b.id",
        "MATCH (a)-[:KNOWS*]->(b) RETURN b.id",
        "MATCH (a)-[:KNOWS*2]-(b) RETURN b.id",
        "MATCH p = (a)-[:KNOWS*1..3]->(b) RETURN length(p)",
    ],
)
def test_an_ordinary_read_is_accepted_and_parsed(text):
    assert A.check_statement(text) is not None


# --------------------------------------------------------------------------- #
# dependence on unreadable items
# --------------------------------------------------------------------------- #

PROP = ("node", "b", "prop:name")
LABELS = ("node", "b", "labels")
NODE = ("node", "b", "")
REL = ("rel", '{"graph":null,"o":"b","p":"KNOWS","s":"a"}', "")
QUAL = ("rel", '{"graph":null,"o":"b","p":"KNOWS","s":"a"}', "qual:w")


def deps(text, *items):
    return A.unreadable_dependencies(A.check_statement(text), list(items))


@pytest.mark.parametrize(
    "text",
    [
        "MATCH (n) RETURN n.name",
        "MATCH (n) WHERE n.name IS NULL RETURN n.id",
        "MATCH (n {name: 'x'}) RETURN n.id",
        "MATCH (n) RETURN properties(n)",
        "MATCH (n) RETURN keys(n)",
        "MATCH (n) RETURN n",
        "MATCH (n) RETURN collect(n)",
        "MATCH (n) WITH n RETURN n.id",
        "MATCH (n) RETURN n {.*}",
        "MATCH (n) RETURN n {.name}",
        "MATCH (n) RETURN coalesce(n.name, 'none')",
        "MATCH (n) RETURN n.name AS nm ORDER BY nm",
        "MATCH (n) WITH n.name AS nm RETURN nm",
    ],
)
def test_a_statement_that_reads_the_unreadable_property_depends_on_it(text):
    assert deps(text, PROP) == [PROP]


@pytest.mark.parametrize(
    "text",
    [
        "MATCH (n) RETURN n.age",
        "MATCH (n) RETURN n.id",
        "MATCH (n) RETURN count(n)",
        "MATCH (n) RETURN count(*)",
        "MATCH (n) RETURN id(n)",
        "UNWIND [1, 2] AS x RETURN x",
        "RETURN 1",
        "MATCH (n:Person) RETURN n.age",
    ],
)
def test_a_statement_that_never_reads_it_does_not_depend_on_it(text):
    assert deps(text, PROP) == []


@pytest.mark.parametrize(
    "text",
    [
        "MATCH (n:Person) RETURN n.age",
        "MATCH (n) WHERE n:Person RETURN n.age",
        "MATCH (n) RETURN labels(n)",
        "MATCH (n) RETURN n",
        "MATCH (n:Person|Robot) RETURN n.age",
    ],
)
def test_a_statement_that_reads_labels_depends_on_an_unreadable_label_set(text):
    assert deps(text, LABELS) == [LABELS]


def test_a_statement_that_reads_no_label_does_not_depend_on_an_unreadable_label_set():
    assert deps("MATCH (n) RETURN n.age", LABELS) == []
    assert deps("MATCH (n) RETURN count(n)", LABELS) == []


def test_any_statement_that_matches_nodes_depends_on_a_node_that_could_not_be_read():
    assert deps("MATCH (n) RETURN count(n)", NODE) == [NODE]
    assert deps("MATCH (n:Person) RETURN n.age", NODE) == [NODE]
    assert deps("MATCH (a)-[:KNOWS]->(b) RETURN a.id", NODE) == [NODE]
    assert deps("RETURN 1", NODE) == []
    assert deps("UNWIND [1] AS x RETURN x", NODE) == []


def test_a_statement_pinned_to_other_nodes_by_id_does_not_depend_on_a_node_that_could_not_be_read():
    assert deps("MATCH (n {id: 'a'}) RETURN n.age", NODE) == []
    assert deps("MATCH (n {id: 'b'}) RETURN n.age", NODE) == [NODE]
    assert deps("MATCH (n {id: 'a'}) RETURN n.age", NODE, PROP, LABELS) == []  # b's property and labels are not read
    assert deps("MATCH (n {id: 'b'}) RETURN n.name", PROP) == [PROP]
    assert deps("MATCH (a {id: 'a'})-[r]->(b {id: 'c'}) RETURN r.w", NODE) == []
    assert deps("MATCH (a {id: 'a'}), (c {id: 'c'}) RETURN a.age", NODE) == []


def test_one_node_pattern_that_is_not_pinned_makes_the_statement_depend_on_any_unreadable_node():
    assert deps("MATCH (a {id: 'a'})-[r]->(b) RETURN b.age", NODE) == [NODE]
    assert deps("MATCH (n {id: 'a'}) WHERE (n)-[:KNOWS]->() RETURN n.age", NODE) == [NODE]
    assert deps("MATCH (n {id: 'a'}) MATCH (m) RETURN n.age", NODE) == [NODE]
    assert deps("MATCH (n {name: 'x'}) RETURN n.age", NODE) == [NODE]


def test_a_pin_by_parameter_is_resolved_and_one_that_cannot_be_is_not_a_pin():
    parsed = A.check_statement("MATCH (n {id: $x}) RETURN n.age")
    assert A.unreadable_dependencies(parsed, [NODE], {"x": "a"}) == []
    assert A.unreadable_dependencies(parsed, [NODE], {"x": "b"}) == [NODE]
    assert A.unreadable_dependencies(parsed, [NODE], {}) == [NODE]
    assert A.unreadable_dependencies(parsed, [NODE]) == [NODE]


def test_a_relationship_that_could_not_be_read_is_depended_on_by_any_pattern_with_a_relationship():
    assert deps("MATCH (a)-[r:KNOWS]->(b) RETURN a.id", REL) == [REL]
    assert deps("MATCH (a)-[]->(b) RETURN count(*)", REL) == [REL]
    assert deps("MATCH (a) WHERE (a)-[:KNOWS]->() RETURN a.id", REL) == [REL]
    assert deps("MATCH (a) RETURN a.id", REL) == []


def test_an_unreadable_qualifier_is_depended_on_by_a_statement_that_reads_that_key_of_a_relationship():
    assert deps("MATCH ()-[r]->() RETURN r.w", QUAL) == [QUAL]
    assert deps("MATCH ()-[r {w: 1}]->() RETURN count(*)", QUAL) == [QUAL]
    assert deps("MATCH ()-[r]->() RETURN r", QUAL) == [QUAL]
    assert deps("MATCH ()-[r]->() RETURN properties(r)", QUAL) == [QUAL]
    assert deps("MATCH ()-[r]->() RETURN r.z", QUAL) == []
    assert deps("MATCH ()-[r]->() RETURN type(r)", QUAL) == []
    # an owner the analysis cannot tell (a map variable, a WITH alias) is read as either a node's or a relationship's
    assert deps("WITH {w: 1} AS m RETURN m.w", QUAL) == [QUAL]
    assert deps("MATCH (n) RETURN n.w", QUAL) == []


def test_a_node_key_is_not_a_relationship_key_when_the_owner_is_known():
    assert deps("MATCH (n)-[r]->(m) RETURN n.w", QUAL) == []
    assert deps("MATCH (n)-[r]->(m) RETURN r.name", PROP) == []
    assert deps("MATCH (n)-[r]->(m) RETURN n.name", PROP) == [PROP]


def test_the_dependencies_are_the_unreadable_items_the_statement_reads_in_the_order_given():
    items = [("node", "a", "prop:age"), PROP, LABELS, REL]
    got = deps("MATCH (n:Person)-[r]->(m) RETURN n.name", *items)
    assert got == [PROP, LABELS, REL]


def test_the_error_names_the_items_and_how_to_opt_in():
    err = AsOfUnreadableError([PROP, LABELS])
    assert err.items == [PROP, LABELS]
    text = str(err)
    assert "'b'" in text and "prop:name" in text and "labels" in text and "marker" in text


def test_the_error_names_at_most_twenty_items_and_counts_the_rest():
    items = [("node", f"n{i}", "prop:k") for i in range(30)]
    err = AsOfUnreadableError(items)
    assert err.total == 30 and "10 more" in str(err) and "n19" in str(err) and "n20" not in str(err)
