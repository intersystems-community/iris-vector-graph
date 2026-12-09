"""Spec 266 T052: spec 265's version-control reads carry kinds (FR-022).

Spec 265 ships diff, the diff report and its inverse, reconstruction and export; branches, tags and merge are its
named non-goals, so they have no API to test here. The inverse of a diff is what a revert applies.

A type-only change (30 over ``'30'``) changes no text, so the state root, which hashes text only (contracts/
ledger-format.md, rule L2), does not move. Diff, the report, its inverse and the reconstruction still see it: each side
of an entry has the kind its revision recorded, and a value written by an untyped record has none.

The export (spec 263) is version 3 only when the state holds a typed value: a typed value is
``{"type": kind, "value": text}``, an untyped one a plain string.

    IVG_NS_IVG470U4=IVG470U4 pytest tests/e2e/test_266_us4_version_control_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.diff_report import GROUPS
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

KNOWN_PATH = Path(__file__).with_name("typed266_us4_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US4_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

P = "v266u4v_"
REL = "T266U4V"


@pytest.fixture(autouse=True)
def _known_failure(request):
    u4.mark_known(request, KNOWN)


@pytest.fixture(scope="module")
def world():
    w = u4.World(P)
    yield w
    w.close()


@pytest.fixture()
def history(world):
    """r0: node n with 'age' the string '30', and a relationship whose 'w' is the string '1'; r1: both made numbers."""
    world.reset()
    n, a, b = P + "n", P + "a", P + "b"
    r0 = world.commit(lambda c: (c.create_node(n, ["T266"], {"age": "30"}), c.create_node(a, ["T266"]),
                                 c.create_node(b, ["T266"]), c.create_relationship(a, REL, b, {"w": "1"})))
    r1 = world.commit(lambda c: (c.set_property(n, "age", 30), c.set_qualifier((a, REL, b), "w", 1)))
    return world, r0.revision.revision_id, r1.revision.revision_id


def _entry(diff, attr):
    hits = [e for e in diff.entries if e.attr == attr]
    assert len(hits) == 1, [e.to_wire() for e in diff.entries]
    return hits[0]


def test_a_type_only_change_leaves_the_state_root_where_it_was(history):
    w, r0, r1 = history
    assert w.ledger.state_root(r0) == w.ledger.state_root(r1)


def test_diff_sees_a_type_only_change_with_both_kinds(history):
    w, r0, r1 = history
    d = w.ledger.diff(r0, r1)
    prop = _entry(d, "prop:age")
    assert (prop.before, prop.before_kind, prop.after, prop.after_kind) == ("30", "string", "30", "integer")
    qual = _entry(d, "qual:w")
    assert (qual.before, qual.before_kind, qual.after, qual.after_kind) == ("1", "string", "1", "integer")


def test_the_inverse_swaps_the_kinds(history):
    """What a revert of r1 would write: the string back over the integer."""
    w, r0, r1 = history
    inv = _entry(w.ledger.diff(r0, r1).inverse(), "prop:age")
    assert (inv.before, inv.before_kind, inv.after, inv.after_kind) == ("30", "integer", "30", "string")


def test_the_diff_report_carries_the_kinds(history):
    w, r0, r1 = history
    wire = json.loads(json.dumps(w.ledger.diff_report(r0, r1).to_wire()))
    entries = [e for g in GROUPS for e in wire[g] if e["attr"] == "prop:age"]
    assert len(entries) == 1, wire
    e = entries[0]
    assert (e["before"], e["before_kind"], e["after"], e["after_kind"]) == ("30", "string", "30", "integer")
    inv = w.ledger.diff_report(r0, r1).inverse().to_wire()
    back = [e for g in GROUPS for e in inv[g] if e["attr"] == "prop:age"][0]
    assert (back["before_kind"], back["after_kind"]) == ("integer", "string")


def test_the_reconstruction_holds_each_value_with_its_kind(history):
    w, r0, r1 = history
    s0, s1 = w.ledger.reconstruct(r0), w.ledger.reconstruct(r1)
    v0, v1 = s0.nodes[P + "n"].props["age"], s1.nodes[P + "n"].props["age"]
    assert (v0, v0.kind, v1, v1.kind) == ("30", "string", "30", "integer")
    (st,) = [st for st in s1.statements.values() if st.s == P + "a"]
    assert (st.quals["w"], st.quals["w"].kind) == ("1", "integer")


def test_an_untyped_record_reconstructs_without_a_kind(world):
    world.reset()
    n = P + "u"
    world.commit(lambda c: c.create_node(n, ["T266"]))
    cs = Changeset(actor="user:t266", actor_type="human").set_property(n, "k", "true")
    cs.ops[0].pop("type")  # an older client's op
    r = world.ledger.commit(cs)
    v = world.ledger.reconstruct(r.revision.revision_id).nodes[n].props["k"]
    assert (v, getattr(v, "kind", None)) == ("true", None)


def test_the_export_is_version_3_with_typed_values(history, tmp_path):
    w, r0, r1 = history
    path = tmp_path / "r1.ndjson"
    w.ledger.export_reconstruction(r1, str(path))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"format":"ivg-ledger-export","type":"header","version":3}'
    nodes = {o["id"]: o for o in map(json.loads, lines[1:]) if o["type"] == "node"}
    assert nodes[P + "n"]["props"] == {"age": {"type": "integer", "value": "30"}}
    rels = [o for o in map(json.loads, lines[1:]) if o["type"] == "rel" and o["s"] == P + "a"]
    assert rels[0]["quals"] == {"w": {"type": "integer", "value": "1"}}


def test_two_exports_of_one_revision_are_byte_identical(history, tmp_path):
    w, r0, r1 = history
    a, b = tmp_path / "a.ndjson", tmp_path / "b.ndjson"
    w.ledger.export_reconstruction(r1, str(a))
    w.ledger.export_reconstruction(r1, str(b))
    assert a.read_bytes() == b.read_bytes()
