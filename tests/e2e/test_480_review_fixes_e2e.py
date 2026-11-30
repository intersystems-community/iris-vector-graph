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
    op = {"op": "upsert_node", "id": f"{P}x", "labels": ["Person"]}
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


# --------------------------------------------------------------------------- #
# defect 5: the credential rule and the descriptor bound hold at the server
# --------------------------------------------------------------------------- #

from tests.unit.test_480_observation import CREDENTIALS, LABELS  # noqa: E402
from tests.unit.test_480_review_observation import _connection_of_json_length  # noqa: E402

OP = {"op": "upsert_node", "id": f"{P}obs", "labels": ["T"]}


def _ledger_globals(w):
    """What a commit that was refused must leave as it was: the head, the history rows, the idempotency bindings, the
    records and chain entries after the head."""
    nat = w.native
    head = int(nat.get("^IVG.Ledger", "head") or 0)
    return {
        "head": head,
        "rows": _revisions(w),
        "after_rec": nat.nextSubscript(False, "^IVG.Ledger", "rec", head),
        "after_chain": nat.nextSubscript(False, "^IVG.Ledger", "chain", head),
        "idem": nat.nextSubscript(False, "^IVG.Ledger", "idem", ""),
        "nodes": w.tables()["nodes"],
    }


def _direct(w, observation, key=None, **meta):
    """The class method, called as any caller of the class could call it, with an observation of the caller's making."""
    key = key or uuid.uuid4().hex
    return json.loads(w.native.classMethodValue(
        "Graph.KG.Ledger", "Commit",
        json.dumps({"actor": "mallory", "actor_type": "human", "ops": [OP], "observation": observation}),
        json.dumps({"schema": w.schema, "idempotency_key": key, "fingerprint": uuid.uuid4().hex, **meta})))


def test_4_a_commit_sent_straight_to_the_class_with_a_credential_in_its_descriptor_is_refused_and_nothing_is_written(w):
    w.engine.ledger.enable()
    before = _ledger_globals(w)
    key = uuid.uuid4().hex
    resp = _direct(
        w, {"instance": "x", "connection": {"kind": "native-api", "endpoint": "h", "password": "hunter2"}}, key=key
    )
    assert resp["ok"] is False and resp["error"] == "observation_credential", resp
    assert "hunter2" not in json.dumps(resp), "the refusal never repeats the value"
    assert _ledger_globals(w) == before
    assert w.sql(f"SELECT COUNT(*) FROM {w.schema}.ledger_revisions WHERE obs_connection LIKE '%hunter2%'") == [(0,)]
    assert w.native.isDefined("^IVG.Ledger", "idem", key) == 0


@pytest.mark.parametrize("name, connection", CREDENTIALS, ids=[c[0] for c in CREDENTIALS])
def test_5_every_credential_shape_the_library_refuses_the_server_refuses_with_nothing_written(w, name, connection):
    w.engine.ledger.enable()
    before = _ledger_globals(w)
    resp = _direct(w, {"instance": "plant-a", "connection": connection})
    assert resp["ok"] is False and resp["error"] == "observation_credential", resp
    assert _ledger_globals(w) == before


@pytest.mark.parametrize("connection", LABELS)
def test_6_an_ordinary_descriptor_the_library_accepts_the_server_stores_whole(w, connection):
    w.engine.ledger.enable()
    resp = _direct(w, {"instance": "plant-a", "connection": connection, "read_ms": 1700000000000})
    assert resp["ok"] is True, resp
    rows = w.sql(f"SELECT obs_instance, obs_connection, obs_read_ms FROM {w.schema}.ledger_revisions WHERE seq = ?",
                 [resp["revision"]["seq"]])
    assert json.loads(rows[0][1]) == connection and rows[0][0] == "plant-a" and int(rows[0][2]) == 1700000000000


def test_7_the_server_judges_text_and_names_as_the_library_does(w):
    """The lists and shapes of both copies, probed one value at a time through the class methods themselves."""
    from iris_vector_graph.ledger import observation as O

    values = [v for _, c in CREDENTIALS for v in c.values()] + [v for c in LABELS for v in c.values() if isinstance(v, str)]
    values += ["", "plain", "a=b", "token", "pass word", "x" * 31 + "1", "x" * 32, "x" * 31 + "1" + "=", "Password : x", "eyJ.a.b"]
    for v in values:
        if isinstance(v, str):
            got = str(w.native.classMethodValue("Graph.KG.Ledger", "CredentialOfText", v) or "") or None
            assert got == O._credential_kind_of_text(v), v
    names = [n for _, c in CREDENTIALS for n in c] + [n for c in LABELS for n in c]
    names += ["Key", "KEY", "a_p.w-d", "Client-Secret", "keyspace", "monkey", "passenger", "tokens", "sig", "signing", "SAS", "Cred"]
    for n in names:
        got = str(w.native.classMethodValue("Graph.KG.Ledger", "CredentialOfName", n) or "") or None
        assert got == O._credential_kind_of_name(n), n


@pytest.mark.parametrize(
    "observation",
    [
        {"instance": ""}, {"instance": "x" * 257}, {"instance": 7}, {"instance": "a\nb"},
        {"read_ms": -1}, {"read_ms": 1.5}, {"read_ms": "1700"}, {"read_ms": True},
        {"connection": {}}, {"connection": "jdbc"}, {"connection": {"kind": {"n": "x"}}},
        {"connection": {"bad key": "x"}}, {"connection": {"kind": "x" * 257}},
        {"connection": {f"k{i}": "v" for i in range(17)}},
    ],
)
def test_8_an_observation_the_column_cannot_hold_is_refused_not_cut(w, observation):
    w.engine.ledger.enable()
    before = _ledger_globals(w)
    resp = _direct(w, observation)
    assert resp["ok"] is False and resp["error"] == "invalid_observation", resp
    assert _ledger_globals(w) == before


def test_9_the_bound_is_the_json_text_exactly_1024_is_stored_whole_and_1025_is_refused(w):
    from iris_vector_graph.ledger import observation as O
    from iris_vector_graph.ledger.errors import ObservationError

    w.engine.ledger.enable()
    fits = _connection_of_json_length(1024)
    resp = _direct(w, {"connection": fits})
    assert resp["ok"] is True, resp
    stored = w.sql(f"SELECT obs_connection FROM {w.schema}.ledger_revisions WHERE seq = ?", [resp["revision"]["seq"]])[0][0]
    assert stored == O.connection_json(fits) and len(stored) == 1024
    before = _ledger_globals(w)
    resp = _direct(w, {"connection": _connection_of_json_length(1025)})
    assert resp["ok"] is False and resp["error"] == "invalid_observation" and "1024" in resp["reason"], resp
    assert _ledger_globals(w) == before
    with pytest.raises(ObservationError, match="1024"):  # the library says so before sending
        O.Observation(connection=_connection_of_json_length(1025))


def test_10_a_credential_through_the_library_is_still_refused_before_it_is_sent(w):
    from iris_vector_graph.ledger.errors import ObservationCredentialError

    w.engine.ledger.enable()
    before = _ledger_globals(w)
    with pytest.raises(ObservationCredentialError):
        cs = Changeset(actor="a", actor_type="human", observation={"connection": {"kind": "x", "password": "hunter2"}})
        cs.create_node(f"{P}o", ["T"])
        w.engine.ledger.commit(cs)
    assert _ledger_globals(w) == before
