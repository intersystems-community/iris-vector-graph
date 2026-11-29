"""4.8.0 (spec 265 story 5 scenario 7, FR-032): an adoption is never rejected by shapes and carries what they say.

An adoption records what the tables already hold, so it cannot be refused; when that content breaks a shape the
violations go in the adoption's own record (its ``source``), and when the check could not be made the record says that.
"""

from __future__ import annotations

from iris_vector_graph.ledger.replay import DiffEntry
from iris_vector_graph.ledger.shape_gate import adoption_note
from iris_vector_graph.ledger.shapes import Shape, ShapeSet
from tests.unit.test_480_shapes_edges import EDGE_ON_SOURCE
from tests.unit.test_480_shapes_gate import Rig
from tests.unit.test_480_shapes_validate import PERSON_NAME, World


def _entry(kind, eid, attr="", before=None, after=None):
    return DiffEntry(entity_kind=kind, entity_id=eid, graph=None, attr=attr, before=before, after=after)


def test_an_adoption_of_content_that_breaks_a_shape_carries_the_violations_in_its_record():
    world = World({"old": {"labels": {"Person"}}, "ok": {"labels": {"Person"}, "props": {"name": "Ok"}}})
    with Rig([Shape("names", PERSON_NAME)], world=world) as r:
        note = adoption_note(r.ledger, [_entry("node", "old"), _entry("node", "ok")])
    chk = note["shape_check"]
    assert chk["status"] == "violations"
    assert chk["shape_set_sha256"] == ShapeSet((Shape("names", PERSON_NAME),)).digest
    assert [(v["focus"], v["shape_name"]) for v in chk["violations"]] == [("old", "names")]


def test_an_adoption_of_conforming_content_says_so_and_with_no_shapes_there_is_no_note():
    world = World({"ok": {"labels": {"Person"}, "props": {"name": "Ok"}}})
    with Rig([Shape("names", PERSON_NAME)], world=world) as r:
        assert adoption_note(r.ledger, [_entry("node", "ok")])["shape_check"]["status"] == "conforms"
    with Rig() as r:
        assert adoption_note(r.ledger, [_entry("node", "ok")]) is None


def test_an_adoption_that_could_not_be_checked_says_so_and_is_still_recorded():
    class Boom(World):
        def labels(self, ids):
            raise RuntimeError("table unreadable")

    with Rig([Shape("names", PERSON_NAME)], world=Boom()) as r:
        chk = adoption_note(r.ledger, [_entry("node", "x")])["shape_check"]
    assert chk["status"] == "could_not_validate" and chk["reason"] == "read_failed" and "violations" not in chk


def test_an_adoption_names_the_ends_of_the_relationships_it_records():
    world = World({"a": {"labels": {"A"}}, "b": {"labels": {"Wrong"}}}, [("a", "T", "b", None, {})])
    tuple_json = '{"graph":null,"o":"b","p":"T","s":"a"}'
    with Rig([Shape("edges", EDGE_ON_SOURCE)], world=world) as r:
        chk = adoption_note(r.ledger, [_entry("rel", "", after=tuple_json)])["shape_check"]
    assert [(v["focus"], v["value"]) for v in chk["violations"]] == [("a", "b")]


def test_the_adoption_commit_itself_is_sent_whatever_the_shapes_say():
    from iris_vector_graph.ledger.changeset import Changeset

    world = World({"old": {"labels": {"Person"}}})
    with Rig([Shape("names", PERSON_NAME)], world=world) as r:
        cs = Changeset(actor="system:ledger-verify", actor_type="system")
        cs.ops = [{"op": "create_node", "entity_kind": "node", "entity_id": "old", "attr": "", "prior": None,
                   "new": "", "graph": None}]
        r.ledger.commit(cs, kind="adoption")
    assert len(r.sent) == 1 and r.sent[0][1] == "adoption"
