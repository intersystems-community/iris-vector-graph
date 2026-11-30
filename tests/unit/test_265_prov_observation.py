"""Spec 265 story 8 scenario 6 and FR-048: the PROV-O export (spec 264) carries a revision's observation.

No IRIS needed. The expected lines are written by hand from the spec: a revision that still holds an observation
carries its instance label, its read time (``xsd:dateTime``, UTC, milliseconds) and its connection descriptor's kind and
endpoint label, and nothing else of the descriptor; a revision with none, or one a redaction cleared, carries none.
"""

from __future__ import annotations

import dataclasses
import json

from iris_vector_graph.ledger import prov as P
from iris_vector_graph.ledger.client import RevisionInfo
from iris_vector_graph.ledger.observation import Observation, from_columns
from iris_vector_graph.ledger.replay import MutationRecord

IVG = "urn:ivg:vocab/"
XSD = "http://www.w3.org/2001/XMLSchema#"
R1 = "urn:ivg:revision:r1"
READ_MS = 1_700_000_000_000  # 2023-11-14T22:13:20.000Z


def _rev(seq, rid, observation=None):
    return RevisionInfo(
        seq=seq, revision_id=rid, parent_id=None, kind="changeset", actor="alice", actor_type="human",
        conn_user="_SYSTEM", committed_ms=1_700_000_100_000 + seq, message="m", op_count=1, observation=observation,
    )


def _create(seq, node):
    return MutationRecord(seq, 1, "create_node", "node", node, "", None, "", None)


def _observation_lines(lines):
    keep = (IVG + "instance", IVG + "readAtTime", IVG + "connectionKind", IVG + "connectionEndpoint")
    return [ln for ln in lines if any(f"<{p}>" in ln for p in keep)]


FULL = Observation(
    instance="plant-a",
    connection={"kind": "native-api", "endpoint": "plant-a-primary", "namespace": "PROD"},
    read_ms=READ_MS,
)
FULL_EXPECTED = sorted(
    [
        f'<{R1}> <{IVG}instance> "plant-a" .',
        f'<{R1}> <{IVG}readAtTime> "2023-11-14T22:13:20.000Z"^^<{XSD}dateTime> .',
        f'<{R1}> <{IVG}connectionKind> "native-api" .',
        f'<{R1}> <{IVG}connectionEndpoint> "plant-a-primary" .',
    ]
)


def _export(revisions, records):
    return P.build_prov(revisions, records).lines


def test_observed_revision_carries_exactly_the_expected_lines():
    lines = _export([_rev(1, "r1", FULL)], [_create(1, "n1")])
    assert _observation_lines(lines) == FULL_EXPECTED
    assert lines == sorted(lines)


def test_the_namespace_and_every_other_descriptor_name_stay_out():
    lines = _export([_rev(1, "r1", FULL)], [_create(1, "n1")])
    text = "\n".join(lines)
    assert "PROD" not in text and "namespace" not in text


def test_a_revision_without_an_observation_is_byte_identical_to_before():
    plain = _export([_rev(1, "r1")], [_create(1, "n1")])
    assert _observation_lines(plain) == []
    observed = _export([_rev(1, "r1", FULL)], [_create(1, "n1")])
    assert [ln for ln in observed if ln not in FULL_EXPECTED] == plain
    assert plain == _export([_rev(1, "r1")], [_create(1, "n1")])


def test_only_the_observed_revision_gets_lines():
    revs = [_rev(1, "r1", FULL), _rev(2, "r2")]
    lines = _export(revs, [_create(1, "n1"), _create(2, "n2")])
    assert _observation_lines(lines) == FULL_EXPECTED


def test_a_credential_that_reached_the_stored_column_is_never_exported():
    # not through Observation(...), which refuses it, but as a ledger read back what another route stored
    stored = from_columns(
        "tenant-7",
        json.dumps({"kind": "native-api", "endpoint": "admin:hunter2@db.example", "password": "hunter2"}),
        READ_MS,
    )
    lines = _export([_rev(1, "r1", stored)], [_create(1, "n1")])
    text = "\n".join(lines)
    assert "hunter2" not in text and "password" not in text and "db.example" not in text
    assert _observation_lines(lines) == sorted(
        [
            f'<{R1}> <{IVG}instance> "tenant-7" .',
            f'<{R1}> <{IVG}readAtTime> "2023-11-14T22:13:20.000Z"^^<{XSD}dateTime> .',
            f'<{R1}> <{IVG}connectionKind> "native-api" .',
        ]
    )


def test_a_credential_shaped_instance_label_is_never_exported():
    stored = from_columns("token=abc123def456", json.dumps({"kind": "native-api"}), None)
    text = "\n".join(_export([_rev(1, "r1", stored)], [_create(1, "n1")]))
    assert "abc123def456" not in text
    assert f'<{R1}> <{IVG}connectionKind> "native-api" .' in text


def test_a_redaction_that_cleared_the_columns_leaves_none():
    assert from_columns(None, None, None) is None
    lines = _export([_rev(1, "r1", from_columns("", "", ""))], [_create(1, "n1")])
    assert _observation_lines(lines) == []


def test_a_revision_with_a_tombstone_exports_none_whatever_the_row_still_holds():
    tomb = MutationRecord(1, 2, "redacted", "node", "", "", None, None, None, digest="ab" * 32, redacted_op="set_prop")
    lines = _export([_rev(1, "r1", FULL)], [_create(1, "n1"), tomb])
    assert _observation_lines(lines) == []
    assert f'<{R1}> <{IVG}redacted> "true"^^<{XSD}boolean> .' in lines


def test_text_needing_an_escape_is_escaped():
    obs = Observation.from_wire({"instance": 'site "A"\n2', "read_ms": READ_MS})  # as a ledger stored it
    lines = _export([_rev(1, "r1", obs)], [_create(1, "n1")])
    assert f'<{R1}> <{IVG}instance> "site \\"A\\"\\n2" .' in lines


def test_the_read_time_does_not_change_the_commit_time_triples():
    a = _export([_rev(1, "r1")], [_create(1, "n1")])
    b = _export([dataclasses.replace(_rev(1, "r1"), observation=Observation(read_ms=5))], [_create(1, "n1")])
    assert [ln for ln in b if "startedAtTime" in ln] == [ln for ln in a if "startedAtTime" in ln]
    assert f'<{R1}> <{IVG}readAtTime> "1970-01-01T00:00:00.005Z"^^<{XSD}dateTime> .' in b
