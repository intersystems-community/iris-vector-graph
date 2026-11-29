"""Spec 265 story 8 (IVG 4.8.0): a revision says where its state was read from. No IRIS.

An observation is an instance label, a connection descriptor and the time the caller read the state. It is metadata of
the revision: not chained, not state, not in the diff. The rule that keeps a credential out of the ledger is checked
here, before anything is sent: every shape in CREDENTIALS must be refused, and every shape in LABELS must pass.
The live half (the columns, the filter, redaction, the unchanged commit) is tests/e2e/test_480_idem_obs_e2e.py.
"""

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import observation as O
from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.client import GraphLedger, RevisionInfo
from iris_vector_graph.ledger.errors import LedgerError, ObservationCredentialError, ObservationError

GOOD = {"kind": "native-api", "endpoint": "plant-a-primary", "namespace": "PROD"}

# --------------------------------------------------------------------------- #
# the value
# --------------------------------------------------------------------------- #


def test_an_observation_has_the_three_fields_and_a_canonical_wire_form():
    obs = O.Observation(instance="plant-a", connection=GOOD, read_ms=1700000000000)
    assert obs.to_wire() == {
        "connection": {"endpoint": "plant-a-primary", "kind": "native-api", "namespace": "PROD"},
        "instance": "plant-a",
        "read_ms": 1700000000000,
    }
    assert O.Observation.from_wire(obs.to_wire()) == obs
    # a dict is accepted wherever an observation is
    assert O.Observation.coerce({"instance": "plant-a", "connection": GOOD, "read_ms": 1700000000000}) == obs


def test_each_field_is_optional_but_an_observation_names_something():
    assert O.Observation(instance="x").to_wire() == {"instance": "x"}
    assert O.Observation(read_ms=0).to_wire() == {"read_ms": 0}
    assert O.Observation(connection={"kind": "jdbc"}).to_wire() == {"connection": {"kind": "jdbc"}}
    with pytest.raises(ObservationError, match="at least one"):
        O.Observation()


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"instance": ""}, "instance"),
        ({"instance": "x" * 257}, "instance"),
        ({"instance": "a\nb"}, "control"),
        ({"instance": 7}, "instance"),
        ({"read_ms": -1}, "read_ms"),
        ({"read_ms": True}, "read_ms"),
        ({"read_ms": 1.5}, "read_ms"),
        ({"read_ms": "1700"}, "read_ms"),
        ({"connection": {}}, "connection"),
        ({"connection": "jdbc:iris://h"}, "connection"),
        ({"connection": {"kind": {"nested": "x"}}}, "flat"),
        ({"connection": {"kind": ["a"]}}, "flat"),
        ({"connection": {"k" * 65: "x"}}, "name"),
        ({"connection": {"bad key": "x"}}, "name"),
        ({"connection": {"kind": "x" * 257}}, "256"),
        ({"connection": {f"k{i}": "v" for i in range(17)}}, "16"),
    ],
)
def test_a_malformed_field_is_refused_and_named(kwargs, match):
    with pytest.raises(ObservationError, match=match):
        O.Observation(**kwargs)


def test_the_connection_descriptor_is_short():
    wide = {f"k{i}": "v" * 100 for i in range(12)}  # 12 names x 100 chars: under each limit, over the total
    with pytest.raises(ObservationError, match="1024"):
        O.Observation(connection=wide)


# --------------------------------------------------------------------------- #
# the credential rule: refused at commit, never stored, never exported
# --------------------------------------------------------------------------- #

CREDENTIALS = [
    ("a password key", {"kind": "jdbc", "password": "hunter2"}),
    ("a pwd key in a different case", {"Pwd": "x"}),
    ("a camelCase secret key", {"clientSecret": "x"}),
    ("a token key", {"endpoint": "h", "token": "abc"}),
    ("an api key with a separator", {"api-key": "abc"}),
    ("an authorization key", {"Authorization": "x"}),
    ("a private key name", {"private_key": "x"}),
    ("a bare key named key", {"key": "x"}),
    ("user and password in a URL", {"endpoint": "jdbc:iris://admin:hunter2@db.example.org:1972/USER"}),
    ("a password in a connection string", {"dsn": "Server=db;Database=USER;Uid=admin;Pwd=hunter2"}),
    ("a password in a query string", {"endpoint": "https://db.example.org/api?user=a&password=hunter2"}),
    ("a token in a query string", {"endpoint": "https://db.example.org/api?access_token=abcdef"}),
    ("user:password@host", {"endpoint": "admin:hunter2@db.example.org"}),
    ("a bearer header", {"header": "Bearer abcdefghijklmnop"}),
    ("a basic header", {"header": "Basic YWRtaW46aHVudGVyMg=="}),
    ("a JWT", {"note": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"}),
    ("an AWS access key id", {"id": "AKIAIOSFODNN7EXAMPLE"}),
    ("a private key block", {"pem": "-----BEGIN RSA PRIVATE KEY-----MIIEow"}),
    ("a GitHub token", {"id": "ghp_" + "a1B2c3D4e5" * 4}),
    ("an opaque 40-character secret", {"id": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"}),
    ("a hex secret", {"id": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}),
]


@pytest.mark.parametrize("name, connection", CREDENTIALS, ids=[c[0] for c in CREDENTIALS])
def test_a_descriptor_holding_a_credential_is_refused(name, connection):
    with pytest.raises(ObservationCredentialError) as e:
        O.Observation(instance="plant-a", connection=connection)
    assert isinstance(e.value, ObservationError) and isinstance(e.value, LedgerError)
    # the refusal names where the credential was, and never repeats it
    text = str(e.value)
    for value in connection.values():
        if len(str(value)) >= 6:  # a one-letter value is "in" any sentence
            assert str(value) not in text


def test_the_instance_label_is_checked_for_a_credential_too():
    for bad in ("admin:hunter2@db.example.org", "password=hunter2", "AKIAIOSFODNN7EXAMPLE"):
        with pytest.raises(ObservationCredentialError):
            O.Observation(instance=bad)


LABELS = [
    GOOD,
    {"kind": "jdbc", "endpoint": "iris.example.org:1972", "namespace": "USER"},
    {"kind": "rest", "endpoint": "https://iris.example.org:52773/api/atelier"},
    {"kind": "jdbc", "endpoint": "jdbc:iris://iris.example.org:1972/USER"},  # a port is not a password
    {"kind": "native-api", "endpoint": "plant-a-primary-east-cluster-node-12345", "keyspace": "ks1", "auth": "basic"},
    {"kind": "native-api", "port": 1972, "tls": True},
    {"endpoint": "https://iris.example.org/path/with:colon", "namespace": "A@B"},
]


@pytest.mark.parametrize("connection", LABELS)
def test_an_ordinary_descriptor_is_accepted_whole(connection):
    obs = O.Observation(instance="plant-a", connection=connection)
    assert obs.connection == connection


# --------------------------------------------------------------------------- #
# on the changeset: nothing credential-shaped reaches the wire
# --------------------------------------------------------------------------- #


def _cs(**kw):
    cs = Changeset(actor="a", actor_type="system", **kw)
    cs.set_property("n1", "k", "v")
    return cs


def test_a_changeset_without_an_observation_has_the_wire_form_it_always_had():
    plain = _cs().to_wire()
    assert "observation" not in plain
    assert set(plain) == {
        "actor", "actor_type", "message", "source", "correlation_id", "expected_head", "idempotency_key", "ops",
    }


def test_a_changeset_with_an_observation_carries_it_on_the_wire_and_not_in_the_fingerprint():
    obs = {"instance": "plant-a", "connection": GOOD, "read_ms": 1700000000000}
    with_obs, without = _cs(observation=obs), _cs()
    assert with_obs.to_wire()["observation"] == O.Observation(**obs).to_wire()
    assert json.loads(with_obs.canonical_json())["observation"]["instance"] == "plant-a"
    # a retry of the same request that read the state at another time is the same request (spec 213 FR-019)
    assert with_obs.fingerprint() == without.fingerprint()


def test_a_credential_is_refused_before_the_wire_by_validate_and_by_to_wire():
    cs = _cs(observation={"instance": "plant-a", "connection": {"dsn": "Uid=a;Pwd=hunter2"}})
    with pytest.raises(ObservationCredentialError):
        cs.validate()
    with pytest.raises(ObservationCredentialError):
        cs.to_wire()
    with pytest.raises(ObservationCredentialError):
        cs.canonical_json()


def test_commit_refuses_a_credential_and_calls_the_server_never():
    eng = MagicMock()
    led = GraphLedger(eng)
    led._call = MagicMock()
    cs = _cs(observation={"connection": {"password": "hunter2"}})
    with pytest.raises(ObservationCredentialError):
        led.commit(cs)
    led._call.assert_not_called()


def test_the_commit_payload_the_server_receives_holds_the_observation_and_no_credential_shape():
    sent = []
    led = GraphLedger(MagicMock())
    led._schema = lambda: "Graph_KG"
    led._call = lambda method, payload, meta, via=None: sent.append(payload) or json.dumps(
        {"ok": False, "error": "inconsistent", "reason": "stop"}
    )
    cs = _cs(observation={"instance": "plant-a", "connection": GOOD, "read_ms": 5})
    led._send_changeset(cs)
    [payload] = sent
    assert json.loads(payload)["observation"] == {
        "connection": GOOD, "instance": "plant-a", "read_ms": 5,
    }
    for shape in ("password", "Pwd", "token", "secret", "://"):
        assert shape not in payload


def _schema_validator(name):
    from pathlib import Path

    import jsonschema  # in the dev extra

    path = Path(__file__).resolve().parents[2] / "specs/213-graph-revision-ledger/contracts/changeset.schema.json"
    schema = json.loads(path.read_text())
    return jsonschema.Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": schema["$defs"]})


def test_the_wire_form_of_a_changeset_with_an_observation_is_in_the_contract():
    cs = _cs(observation={"instance": "plant-a", "connection": {**GOOD, "port": 1972, "tls": True}, "read_ms": 5})
    errors = list(_schema_validator("Changeset").iter_errors(cs.to_wire()))
    assert errors == [], [e.message for e in errors]
    assert list(_schema_validator("Changeset").iter_errors(_cs().to_wire())) == []  # and none is still valid


def test_a_commit_response_that_says_unchanged_and_a_revision_with_an_observation_are_in_the_contract():
    resp = {"ok": True, "replayed": False, "unchanged": True, "stmt_ids": {}, "revision": {
        **_BASE, "observation": {"instance": "plant-a", "read_ms": 5}}}
    errors = list(_schema_validator("CommitResponse").iter_errors(resp))
    assert errors == [], [e.message for e in errors]
    resp["revision"]["observation"] = None
    assert list(_schema_validator("CommitResponse").iter_errors(resp)) == []


# --------------------------------------------------------------------------- #
# reading it back: the wire form and the SQL columns
# --------------------------------------------------------------------------- #

_BASE = {
    "seq": 3, "revision_id": "a" * 32, "parent_id": None, "kind": "changeset", "actor": "a", "actor_type": "human",
    "conn_user": "_SYSTEM", "committed_ms": 1000, "op_count": 1,
}


def test_a_revision_from_the_server_has_its_observation_or_none():
    obs = {"instance": "plant-a", "connection": GOOD, "read_ms": 5}
    assert RevisionInfo.from_wire({**_BASE, "observation": obs}).observation == O.Observation(**obs)
    assert RevisionInfo.from_wire({**_BASE, "observation": None}).observation is None
    assert RevisionInfo.from_wire(_BASE).observation is None  # a 4.7.x answer: none, never defaulted (FR-045)


def test_a_revision_from_the_columns_has_its_observation_or_none():
    cols = {"obs_instance": "plant-a", "obs_connection": json.dumps(GOOD), "obs_read_ms": 5}
    got = RevisionInfo.from_wire({**_BASE, **cols}).observation
    assert got == O.Observation(instance="plant-a", connection=GOOD, read_ms=5)
    for empty in ({}, {"obs_instance": None, "obs_connection": None, "obs_read_ms": None},
                  {"obs_instance": "", "obs_connection": "", "obs_read_ms": ""}):
        assert RevisionInfo.from_wire({**_BASE, **empty}).observation is None  # a cleared revision


def test_a_revision_with_only_a_read_time_keeps_just_that():
    got = RevisionInfo.from_wire({**_BASE, "obs_instance": None, "obs_connection": None, "obs_read_ms": 7}).observation
    assert got == O.Observation(read_ms=7)


def test_a_connection_column_that_is_not_json_is_an_error_not_an_absence():
    with pytest.raises(ObservationError, match="obs_connection"):
        RevisionInfo.from_wire({**_BASE, "obs_connection": "{not json"})


# --------------------------------------------------------------------------- #
# the filter is in the query
# --------------------------------------------------------------------------- #


class _Cur:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, list(params or [])))

    def fetchall(self):
        return []

    def close(self):
        pass


def _history_sql(**kw):
    cur = _Cur()
    conn = MagicMock()
    conn.cursor.return_value = cur
    R.fetch_history(conn, "Graph_KG", **kw)
    return cur.calls[0]


def test_history_filters_by_instance_in_the_sql_with_a_parameter():
    sql, params = _history_sql(instance="plant-a")
    assert "obs_instance = ?" in sql and "plant-a" in params
    assert "plant-a" not in sql  # a bound value, never spliced in
    assert "obs_instance" in sql.split("FROM")[0] and "obs_connection" in sql and "obs_read_ms" in sql


def test_the_instance_filter_composes_with_the_other_filters_and_is_absent_without_it():
    sql, params = _history_sql(instance="plant-a", actor="a", source="s")
    assert params.count("plant-a") == 1 and "actor = ?" in sql and "source = ?" in sql
    sql, _ = _history_sql()
    assert "obs_instance = ?" not in sql


def test_the_client_passes_the_instance_through():
    led = GraphLedger(MagicMock())
    seen = {}

    def fake(conn, schema, **kw):
        seen.update(kw)
        return "page"

    import iris_vector_graph.ledger.replay as replay_mod

    orig, replay_mod.fetch_history = replay_mod.fetch_history, fake
    try:
        assert led.history(instance="plant-a") == "page"
    finally:
        replay_mod.fetch_history = orig
    assert seen["instance"] == "plant-a"


# --------------------------------------------------------------------------- #
# the PROV-O amendment (spec 264): instance, read time, descriptor kind and endpoint label; nothing else
# --------------------------------------------------------------------------- #

REV = "urn:ivg:revision:abc"
IVG = "urn:ivg:vocab/"
XSD = "http://www.w3.org/2001/XMLSchema#"


def test_the_prov_export_of_a_revision_with_an_observation_adds_exactly_these_triples():
    obs = O.Observation(instance="plant-a", connection={**GOOD, "dsn": "x", "port": 1972}, read_ms=1700000000123)
    assert O.prov_lines(REV, obs) == sorted(
        [
            f'<{REV}> <{IVG}connectionEndpoint> "plant-a-primary" .',
            f'<{REV}> <{IVG}connectionKind> "native-api" .',
            f'<{REV}> <{IVG}instance> "plant-a" .',
            f'<{REV}> <{IVG}readAtTime> "2023-11-14T22:13:20.123Z"^^<{XSD}dateTime> .',
        ]
    )  # the namespace, the dsn and the port are in the ledger and not in the export


def test_a_revision_without_an_observation_adds_nothing_and_a_part_that_is_absent_is_left_out():
    assert O.prov_lines(REV, None) == []
    assert O.prov_lines(REV, O.Observation(instance="x")) == [f'<{REV}> <{IVG}instance> "x" .']
    assert O.prov_lines(REV, O.Observation(connection={"namespace": "PROD"})) == []


def test_the_prov_export_escapes_what_a_literal_cannot_hold():
    [line] = O.prov_lines(REV, O.Observation(instance='plant "A"\\east'))
    assert line == f'<{REV}> <{IVG}instance> "plant \\"A\\"\\\\east" .'


def test_the_prov_export_never_writes_a_credential_even_one_that_was_stored_by_another_path():
    stored = O.Observation.from_wire(
        {"instance": "plant-a", "connection": {"kind": "jdbc", "endpoint": "admin:hunter2@db.example.org"}}
    )
    text = "\n".join(O.prov_lines(REV, stored))
    assert "hunter2" not in text and "connectionEndpoint" not in text and "plant-a" in text
