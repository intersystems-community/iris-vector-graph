"""4.8.0 review fixes (spec 265): the cases an independent review found, run against the server. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470RV-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed: the commit path is ObjectScript (Graph.KG.Ledger). Reuses the world and the shape
fixtures of test_480_shacl_e2e (the ledger and the shape log reset before and after each case).

The answers are written by hand and the database is read after each call: the revision rows, the head and the
shape log, never the response alone.
"""

from __future__ import annotations

import json
import uuid

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import LedgerError, ShapeViolationError
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.e2e.test_480_shacl_e2e import NAME_SHAPE, P, digest_of, w  # noqa: F401  (w: the reset fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]


def _commit(w, build, **kw):
    cs = Changeset(actor="user:ada", actor_type="human", **kw)
    build(cs)
    return w.engine.ledger.commit(cs)


def _revisions(w):
    return w.sql(f"SELECT seq, revision_id, kind FROM {w.schema}.ledger_revisions ORDER BY seq")


def _raw_commit(w, method, ops, **meta):
    """A client that skips the Python library: the class method, called as any caller of the class could."""
    meta = {"schema": w.schema, **meta}
    meta.setdefault("idempotency_key", uuid.uuid4().hex)
    meta.setdefault("fingerprint", uuid.uuid4().hex)
    return json.loads(w.native.classMethodValue("Graph.KG.Ledger", method, json.dumps({"actor": "mallory", "actor_type": "human", "ops": ops}), json.dumps(meta)))


# --------------------------------------------------------------------------- #
# defect 1: an unchanged commit under shapes
# --------------------------------------------------------------------------- #


def test_1_an_unchanged_commit_with_shapes_registered_answers_the_head_and_changes_what_it_was_validated_against_not_at_all(w):
    led = w.engine.ledger
    led.enable()
    reg = led.register_shape("names", NAME_SHAPE)
    digest = digest_of(("names", NAME_SHAPE, False))

    def build(c):
        c.upsert_node(f"{P}a", labels=["Person"], properties={"name": "Ada"})

    first = _commit(w, build)
    assert led.validated_against(first.revision.revision_id) == digest
    again = _commit(w, build)  # the state is already what the changeset says
    assert again.unchanged is True and again.revision.revision_id == first.revision.revision_id
    assert led.head().revision_id == first.revision.revision_id
    assert led.validated_against(first.revision.revision_id) == digest  # not refused, not rewritten
    assert [r[0] for r in _revisions(w)] == [1, 2, 3]

    # a head the shapes never validated (the registration itself) stays unvalidated after an unchanged commit
    led.remove_shape("names")
    led.register_shape("names", NAME_SHAPE)  # the head is a registration again
    head = led.head()
    assert led.validated_against(head.revision_id) is None
    third = _commit(w, build)
    assert third.unchanged is True and third.revision.revision_id == head.revision_id
    assert led.validated_against(head.revision_id) is None, "an unchanged commit validated nothing against this head"
    assert reg.changed


# --------------------------------------------------------------------------- #
# defect 2: the kind is the entry point's; a shape registered since the probe is checked
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("kind", ["adoption", "genesis", "seal", "redaction", "bogus"])
def test_2_the_server_refuses_a_commit_that_names_a_kind_the_system_alone_writes(w, kind):
    led = w.engine.ledger
    led.enable()
    led.register_shape("names", NAME_SHAPE)
    before = _revisions(w)
    op = {"op": "create_node", "entity_kind": "node", "entity_id": f"{P}x", "attr": "", "prior": None,
          "new": "", "graph": None}
    resp = _raw_commit(w, "Commit", [op], kind=kind)
    assert resp["ok"] is False and resp["error"] == "invalid_kind", resp
    assert _revisions(w) == before and w.tables()["nodes"] == []
    with pytest.raises(LedgerError, match="kind"):
        led.commit(_cs_with_node(f"{P}x"), kind=kind)
    assert _revisions(w) == before


def _cs_with_node(nid):
    cs = Changeset(actor="a", actor_type="human")
    cs.create_node(nid, ["Person"])
    return cs


def test_3_a_shape_registered_after_the_probe_is_checked_and_the_violation_refused(w, monkeypatch):
    """The probe answers 'no shape', then a registration lands, then the commit is sent: it must not be recorded as
    unchecked."""
    led = w.engine.ledger
    led.enable()
    real = led._shape_reader()
    state = {"armed": True}

    class Racing:
        def has_shapes(self):
            answer = real.has_shapes()
            if state["armed"]:
                state["armed"] = False
                led.register_shape("names", NAME_SHAPE)  # lands between the probe and the commit
            return answer

        def read(self):
            return real.read()

    monkeypatch.setattr(led, "_shape_reader", lambda: Racing())
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.create_node(f"{P}nameless", ["Person"])  # breaks "a Person has a name"
    with pytest.raises(ShapeViolationError):
        led.commit(cs)
    assert state["armed"] is False, "the registration did land between the probe and the commit"
    assert w.tables()["nodes"] == [] or all(not n[0].startswith(P) for n in w.tables()["nodes"])
    assert [r[2] for r in _revisions(w)] == ["genesis", "changeset"], "only the shape's registration was recorded"
