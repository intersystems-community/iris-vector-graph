"""Spec 264: PROV-O export of ledger revisions (no IRIS required).

The expected N-Triples below are written by hand from the spec (FR-002 to FR-007), never taken from the exporter.
Five revisions by three actors build a small history:

    r1  alice (human)        creates pump-7, tänk-2 and the relationship pump-7 -FEEDS-> tänk-2 (statement 11)
    r2  etl-bot (ingest)     sets a property and a label on pump-7, a qualifier on statement 11, creates the node
                             ``a|b%c`` and the named-graph relationship (``a|b%c`` -LINKS-> pump-7 in ``g|1``)
    r3  alice                deletes statement 11 and tänk-2, with a message that needs every escape
    r4  etl-bot              redaction cleared its message, source, correlation id and idempotency key: one
                             tombstone, and one live record that survives (it touched pump-7)
    r5  system:ledger-redact the redaction's own audit revision (kind ``redaction``; nothing cleared)

Vocabulary IRIs: ``prov:`` http://www.w3.org/ns/prov#, ``xsd:`` http://www.w3.org/2001/XMLSchema#, and ``ivg:``
``urn:ivg:vocab/``.
"""

from __future__ import annotations

import builtins
import json
import os
import random
import subprocess
import sys

import pytest

from iris_vector_graph.ledger import prov as P
from iris_vector_graph.ledger.client import RevisionInfo
from iris_vector_graph.ledger.replay import MutationRecord

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")

# --------------------------------------------------------------------------- #
# the history, as the ledger's readers return it
# --------------------------------------------------------------------------- #


def rev(seq, rid, actor, actor_type, ms, *, kind="changeset", message=None, source=None, corr=None, idem=None, ops=1):
    return RevisionInfo(
        seq=seq,
        revision_id=rid,
        parent_id=None,
        kind=kind,
        actor=actor,
        actor_type=actor_type,
        conn_user="_SYSTEM",  # FR-003: never exported
        committed_ms=ms,
        message=message,
        source=source,
        correlation_id=corr,
        idempotency_key=idem,
        op_count=ops,
    )


def rec(seq, ordinal, op, kind, eid, attr="", prior=None, new=None, graph=None, **kw):
    return MutationRecord(seq, ordinal, op, kind, eid, attr, prior, new, graph, **kw)


def tup(s, p, o, g):
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


T1, T2, T3, T4, T5 = 1_700_000_000_123, 1_700_000_001_000, 1_700_086_400_005, 1_700_086_460_000, 1_700_086_461_500
MESSAGE_R3 = 'He said "hi"\n\tback\\slash'

REVISIONS = [
    rev(1, "r1", "alice", "human", T1, message="Add pump", source={"tool": "cli", "run": 1}, corr="c-1", idem="k-1", ops=3),
    rev(2, "r2", "etl-bot", "ingest", T2, message="Update pump", idem="k-2", ops=5),
    rev(3, "r3", "alice", "human", T3, message=MESSAGE_R3, ops=2),
    rev(4, "r4", "etl-bot", "ingest", T4, ops=2),
    rev(5, "r5", "system:ledger-redact", "system", T5, kind="redaction", ops=1),
]

RECORDS = [
    # r1
    rec(1, 1, "create_node", "node", "pump-7", new=""),
    rec(1, 2, "create_node", "node", "tänk-2", new=""),
    rec(1, 3, "create_rel", "rel", "11", new=tup("pump-7", "FEEDS", "tänk-2", None)),
    # r2
    rec(2, 1, "set_prop", "node", "pump-7", "status", None, "ok"),
    rec(2, 2, "add_label", "node", "pump-7", "Equipment", None, ""),
    rec(2, 3, "set_qual", "rel", "11", "weight", None, "2"),
    rec(2, 4, "create_node", "node", "a|b%c", new=""),
    rec(2, 5, "create_rel", "rel", "12", new=tup("a|b%c", "LINKS", "pump-7", "g|1"), graph="g|1"),
    # r3
    rec(3, 1, "delete_rel", "rel", "11", prior=json.dumps(
        {"graph": "", "o": "tänk-2", "p": "FEEDS", "quals": {"weight": "2"}, "s": "pump-7"}, sort_keys=True)),
    rec(3, 2, "delete_node", "node", "tänk-2", prior="{}"),
    # r4: one tombstone (no entity id, attribute, values or graph) and one record that stayed
    rec(4, 1, "redacted", "node", "", digest="ab" * 32, redacted_op="set_prop"),
    rec(4, 2, "set_prop", "node", "pump-7", "x", None, "y"),
    # r5: the redaction revision's own record
    rec(5, 1, "redact", "revision", "4", new="{}"),
]

# --------------------------------------------------------------------------- #
# the expected triples, by hand
# --------------------------------------------------------------------------- #

PROV = "http://www.w3.org/ns/prov#"
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
IVG = "urn:ivg:vocab/"

PUMP = "urn:ivg:entity/pump-7"
TANK = "urn:ivg:entity/tänk-2"
AB = "urn:ivg:entity/a%7Cb%25c"
REL11 = "urn:ivg:rel:pump-7:FEEDS:t%C3%A4nk-2:"
REL12 = "urn:ivg:rel:a%7Cb%25c:LINKS:pump-7:g%7C1"
ALICE = "urn:ivg:agent:human:alice"
ETL = "urn:ivg:agent:ingest:etl-bot"
SYSAGENT = "urn:ivg:agent:system:system%3Aledger-redact"


def R(rid):
    return f"urn:ivg:revision:{rid}"


def t(s, p, o):
    return f"<{s}> <{p}> {o} ."


def dt(text):
    return f'"{text}"^^<{XSD}dateTime>'


def integer(n):
    return f'"{n}"^^<{XSD}integer>'


def base(rid, seq, kind, when, agent, ops):
    return [
        t(R(rid), RDF_TYPE, f"<{PROV}Activity>"),
        t(R(rid), f"{PROV}startedAtTime", dt(when)),
        t(R(rid), f"{PROV}endedAtTime", dt(when)),
        t(R(rid), f"{IVG}seq", integer(seq)),
        t(R(rid), f"{IVG}kind", f'"{kind}"'),
        t(R(rid), f"{IVG}opCount", integer(ops)),
        t(R(rid), f"{PROV}wasAssociatedWith", f"<{agent}>"),
    ]


def entity(iri):
    return t(iri, RDF_TYPE, f"<{PROV}Entity>")


def gen(iri, rid):
    return t(iri, f"{PROV}wasGeneratedBy", f"<{R(rid)}>")


def inv(iri, rid):
    return t(iri, f"{PROV}wasInvalidatedBy", f"<{R(rid)}>")


def infl(iri, rid):
    return t(iri, f"{PROV}wasInfluencedBy", f"<{R(rid)}>")


AGENT_TRIPLES = [
    t(ALICE, RDF_TYPE, f"<{PROV}Agent>"),
    t(ALICE, f"{IVG}actorType", '"human"'),
    t(ETL, RDF_TYPE, f"<{PROV}Agent>"),
    t(ETL, f"{IVG}actorType", '"ingest"'),
    t(SYSAGENT, RDF_TYPE, f"<{PROV}Agent>"),
    t(SYSAGENT, f"{IVG}actorType", '"system"'),
]

R1 = base("r1", 1, "changeset", "2023-11-14T22:13:20.123Z", ALICE, 3) + [
    t(R("r1"), f"{IVG}message", '"Add pump"'),
    t(R("r1"), f"{IVG}source", '"{\\"run\\":1,\\"tool\\":\\"cli\\"}"'),
    t(R("r1"), f"{IVG}correlationId", '"c-1"'),
    t(R("r1"), f"{IVG}idempotencyKey", '"k-1"'),
    entity(PUMP), gen(PUMP, "r1"),
    entity(TANK), gen(TANK, "r1"),
    entity(REL11), gen(REL11, "r1"),
]
R2 = base("r2", 2, "changeset", "2023-11-14T22:13:21.000Z", ETL, 5) + [
    t(R("r2"), f"{IVG}message", '"Update pump"'),
    t(R("r2"), f"{IVG}idempotencyKey", '"k-2"'),
    entity(PUMP), infl(PUMP, "r2"),  # a property and a label: one link, no value
    entity(REL11), infl(REL11, "r2"),  # a qualifier of statement 11, named by its tuple
    entity(AB), gen(AB, "r2"),
    entity(REL12), gen(REL12, "r2"),
]
R3 = base("r3", 3, "changeset", "2023-11-15T22:13:20.005Z", ALICE, 2) + [
    t(R("r3"), f"{IVG}message", '"He said \\"hi\\"\\n\\tback\\\\slash"'),
    entity(REL11), inv(REL11, "r3"),
    entity(TANK), inv(TANK, "r3"),
]
R4 = base("r4", 4, "changeset", "2023-11-15T22:14:20.000Z", ETL, 2) + [
    t(R("r4"), f"{IVG}redacted", f'"true"^^<{XSD}boolean>'),
    entity(PUMP), infl(PUMP, "r4"),  # the tombstone adds nothing; the live record still links
]
R5 = base("r5", 5, "redaction", "2023-11-15T22:14:21.500Z", SYSAGENT, 1)

ALL = R1 + R2 + R3 + R4 + R5 + AGENT_TRIPLES


def as_text(lines):
    return "\n".join(sorted(set(lines))) + "\n"


EXPECTED_ALL = as_text(ALL)


def export_text(tmp_path, revisions=REVISIONS, records=RECORDS, name="out.nt", **kw):
    path = tmp_path / name
    summary = P.export_prov_file(str(path), revisions, records, **kw)
    return path.read_bytes().decode("utf-8"), summary


# --------------------------------------------------------------------------- #
# the whole history
# --------------------------------------------------------------------------- #


class TestWholeHistory:
    def test_exact_triples(self, tmp_path):
        got, summary = export_text(tmp_path)
        assert got == EXPECTED_ALL
        assert (summary.revisions, summary.entities, summary.triples) == (5, 5, len(set(ALL)))

    def test_expected_text_is_in_code_point_order(self):
        # a guard on this file's own hand-written text: sorted by code point, no duplicates
        lines = EXPECTED_ALL.splitlines()
        assert lines == sorted(lines, key=lambda s: [ord(c) for c in s])
        assert len(lines) == len(set(lines))

    def test_the_ordering_is_by_code_point_not_by_locale(self, tmp_path):
        # an upper-case id before a lower-case one ("Z" is U+005A), and a non-ASCII one after every ASCII one ("é" is
        # U+00E9), which a locale-aware sort would not do
        rv = [rev(1, "r1", "alice", "human", T1)]
        records = [rec(1, n, "create_node", "node", nid, new="") for n, nid in enumerate(["é", "a", "Z", "b"], 1)]
        got, _ = export_text(tmp_path, rv, records)
        subjects = [ln.split(">", 1)[0] for ln in got.splitlines() if "wasGeneratedBy" in ln]
        assert subjects == [f"<urn:ivg:entity/{nid}" for nid in ("Z", "a", "b", "é")]

    def test_no_value_label_or_connection_user_leaves_the_file(self, tmp_path):
        got, _ = export_text(tmp_path)
        for needle in ("status", "Equipment", "weight", "\"ok\"", "\"y\"", "_SYSTEM", "ab" * 32, "set_prop"):
            assert needle not in got, needle

    def test_a_cleared_revision_has_the_marker_and_no_free_text(self, tmp_path):
        got, _ = export_text(tmp_path)
        r4 = [ln for ln in got.splitlines() if ln.startswith(f"<{R('r4')}>")]
        preds = {ln.split("> <", 1)[1].split(">", 1)[0] for ln in r4}
        assert f"{IVG}redacted" in preds
        for absent in ("message", "source", "correlationId", "idempotencyKey"):
            assert f"{IVG}{absent}" not in preds

    def test_a_revision_nothing_cleared_never_carries_the_marker(self, tmp_path):
        got, _ = export_text(tmp_path)
        for rid in ("r1", "r2", "r3", "r5"):  # r5 has no message either, and still no marker
            assert not [ln for ln in got.splitlines() if ln.startswith(f"<{R(rid)}> <{IVG}redacted>")]

    def test_a_tombstone_adds_no_entity_and_no_link(self, tmp_path):
        only_tombstone = [rev(4, "r4", "etl-bot", "ingest", T4, ops=1)]
        records = [rec(4, 1, "redacted", "rel", "", digest="cd" * 32, redacted_op="create_rel")]
        got, summary = export_text(tmp_path, only_tombstone, records)
        assert got == as_text(
            base("r4", 4, "changeset", "2023-11-15T22:14:20.000Z", ETL, 1)
            + [t(R("r4"), f"{IVG}redacted", f'"true"^^<{XSD}boolean>'), t(ETL, RDF_TYPE, f"<{PROV}Agent>"), t(ETL, f"{IVG}actorType", '"ingest"')]
        )
        assert summary.entities == 0

    def test_a_revision_with_no_records_is_still_one_activity(self, tmp_path):
        got, _ = export_text(tmp_path, [REVISIONS[4]], [])
        assert got == as_text(R5 + [t(SYSAGENT, RDF_TYPE, f"<{PROV}Agent>"), t(SYSAGENT, f"{IVG}actorType", '"system"')])

    def test_the_default_graph_and_a_named_graph_name_different_relationships(self, tmp_path):
        revisions = [rev(1, "r1", "alice", "human", T1, ops=2)]
        records = [
            rec(1, 1, "create_rel", "rel", "1", new=tup("x", "P", "y", None)),
            rec(1, 2, "create_rel", "rel", "2", new=tup("x", "P", "y", "g")),
        ]
        got, summary = export_text(tmp_path, revisions, records)
        assert f"<urn:ivg:rel:x:P:y:> <{PROV}wasGeneratedBy> <{R('r1')}> ." in got.splitlines()
        assert f"<urn:ivg:rel:x:P:y:g> <{PROV}wasGeneratedBy> <{R('r1')}> ." in got.splitlines()
        assert summary.entities == 2

    def test_the_default_graph_is_one_entity_however_the_ledger_spells_it(self, tmp_path):
        revisions = [rev(1, "r1", "alice", "human", T1, ops=3)]
        records = [
            rec(1, 1, "create_rel", "rel", "1", new='{"graph":"","o":"y","p":"P","s":"x"}'),
            rec(1, 2, "set_qual", "rel", "1", "w", None, "1"),
            rec(1, 3, "delete_rel", "rel", "1", prior='{"graph":null,"o":"y","p":"P","quals":{},"s":"x"}'),
        ]
        got, summary = export_text(tmp_path, revisions, records)
        assert summary.entities == 1
        assert got.count("<urn:ivg:rel:x:P:y:> ") == 4  # type, generated, influenced, invalidated

    def test_the_statement_counter_never_appears_in_a_relationship_iri(self, tmp_path):
        a = [rec(1, 1, "create_rel", "rel", "7", new=tup("x", "P", "y", None))]
        b = [rec(1, 1, "create_rel", "rel", "9000", new=tup("x", "P", "y", None))]
        rv = [rev(1, "r1", "alice", "human", T1)]
        assert export_text(tmp_path, rv, a, name="a.nt")[0] == export_text(tmp_path, rv, b, name="b.nt")[0]

    def test_a_node_id_that_is_an_absolute_iri_is_used_as_it_is(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1)]
        got, _ = export_text(tmp_path, rv, [rec(1, 1, "create_node", "node", "http://example.org/x y", new="")])
        assert f"<http://example.org/x%20y> <{PROV}wasGeneratedBy> <{R('r1')}> ." in got.splitlines()

    def test_a_node_gets_the_iri_the_temporal_export_gives_it(self):
        # spec 264 FR-005: "the same IRI the temporal export uses" (_engine/prov.py), urn:ivg:entity/<id>
        from iris_vector_graph._engine.prov import _node_to_iri

        for nid in ("pump-7", "tänk-2", "ALK", "x:y", "http://example.org/x", "urn:isbn:1"):
            assert P.node_iri(nid) == _node_to_iri(nid), nid

    def test_an_unknown_record_kind_names_no_entity(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1)]
        got, summary = export_text(tmp_path, rv, [rec(1, 1, "weird", "thing", "q")])
        assert "urn:ivg:q" not in got and summary.entities == 0

    def test_a_record_of_a_revision_not_in_the_input_is_ignored(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1)]
        got, summary = export_text(tmp_path, rv, [rec(9, 1, "create_node", "node", "ghost", new="")])
        assert "ghost" not in got and summary.entities == 0


class TestIriValidity:
    # N-Triples IRIREF: no character from [#x00-#x20<>"{}|^`\]; rdflib also refuses to write Turtle with one
    FORBIDDEN = set(chr(c) for c in range(0x21)) | set('<>"{}|^`\\') | {chr(0x7F), chr(0x85), chr(0x2028), chr(0x2029)}

    def test_no_iri_in_the_file_holds_a_character_an_ntriples_iri_cannot(self, tmp_path):
        revisions = REVISIONS + [rev(6, "r6", 'we ird|actor"<>', "agent", T1)]
        records = RECORDS + [
            rec(6, 1, "create_node", "node", 'sp ace|"q"<x>{y}^`\\\n\x7f'),
            rec(6, 2, "create_rel", "rel", "99", new=tup("a b", "P|Q", "c:d", "g h")),
        ]
        got, _ = export_text(tmp_path, revisions, records)
        for line in got.splitlines():
            subject, predicate, rest = line.split(" ", 2)
            obj = rest[:-2]
            for token in (subject, predicate, obj):
                if token.startswith("<") and token.endswith(">"):
                    assert not (set(token[1:-1]) & self.FORBIDDEN), (token, line)

    def test_the_parts_of_a_relationship_cannot_forge_another_relationship(self):
        assert P.rel_iri("a:b", "P", "c", None) != P.rel_iri("a", "b:P", "c", None)
        assert P.rel_iri("a", "P", "c:", None) != P.rel_iri("a", "P", "c", ":")
        assert P.rel_iri("a", "P", "c", None) == "urn:ivg:rel:a:P:c:"
        assert P.rel_iri("a:b", "P", "c", None) == "urn:ivg:rel:a%3Ab:P:c:"

    def test_two_node_ids_that_differ_only_in_an_escaped_character_stay_apart(self):
        assert P.node_iri("a%7Cb") != P.node_iri("a|b")


class TestRedactedRevisionWhoseRowStillHoldsText:
    def test_a_tombstone_in_the_revision_withholds_the_free_text_and_marks_it(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1, message="secret", source={"k": "v"}, corr="c", idem="i")]
        records = [rec(1, 1, "redacted", "node", "", digest="a" * 64, redacted_op="create_node")]
        got, _ = export_text(tmp_path, rv, records)
        for text in ("secret", '"v"', '"c"', '"i"'):
            assert text not in got
        assert f'<{R("r1")}> <{IVG}redacted> "true"^^<{XSD}boolean> .' in got.splitlines()


class TestTimeAndLiterals:
    @pytest.mark.parametrize(
        "ms,expected",
        [
            (0, "1970-01-01T00:00:00.000Z"),
            (1, "1970-01-01T00:00:00.001Z"),
            (999, "1970-01-01T00:00:00.999Z"),
            (1_700_000_000_123, "2023-11-14T22:13:20.123Z"),
            (1_700_000_000_000, "2023-11-14T22:13:20.000Z"),
            (4_102_444_800_007, "2100-01-01T00:00:00.007Z"),
        ],
    )
    def test_commit_time_is_utc_with_milliseconds(self, ms, expected):
        assert P.format_ms(ms) == expected

    @pytest.mark.parametrize(
        "text,escaped",
        [
            ("plain", "plain"),
            ('a"b', 'a\\"b'),
            ("a\\b", "a\\\\b"),
            ("a\nb", "a\\nb"),
            ("a\rb", "a\\rb"),
            ("a\tb", "a\\tb"),
            ("a\x01b", "a\\u0001b"),
            ("a\x7fb", "a\\u007Fb"),
            ("é€", "é€"),  # non-ASCII stays as written: the file is UTF-8
            ("a\u2028b", "a\\u2028b"),  # a line separator for splitlines(): one triple stays on one line
            ("a\u0085b", "a\\u0085b"),
            ("a\x0bb", "a\\u000Bb"),
            ("😀", "😀"),
        ],
    )
    def test_literal_escapes_follow_the_ntriples_grammar(self, text, escaped):
        assert P.escape_literal(text) == escaped

    def test_one_triple_per_line_even_with_exotic_separators(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1, message="a\u2028b\u0085c\x0bd\x1ce")]
        got, _ = export_text(tmp_path, rv, [])
        assert len(got.splitlines()) == got.count("\n")

    def test_the_source_is_exported_as_its_canonical_json_text(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1, source={"b": 1, "a": {"z": "é", "y": [1, 2]}})]
        got, _ = export_text(tmp_path, rv, [])
        assert f'<{R("r1")}> <{IVG}source> "{{\\"a\\":{{\\"y\\":[1,2],\\"z\\":\\"é\\"}},\\"b\\":1}}" .' in got.splitlines()

    @pytest.mark.parametrize("actor,actor_type,iri", [
        ("alice", "human", "urn:ivg:agent:human:alice"),
        ("a b/c@d", "agent", "urn:ivg:agent:agent:a%20b%2Fc%40d"),
        ("zoë", "human", "urn:ivg:agent:human:zo%C3%AB"),
        ("x|y%z", "ingest", "urn:ivg:agent:ingest:x%7Cy%25z"),
    ])
    def test_agent_iri_is_percent_encoded(self, tmp_path, actor, actor_type, iri):
        rv = [rev(1, "r1", actor, actor_type, T1)]
        got, _ = export_text(tmp_path, rv, [])
        assert f"<{R('r1')}> <{PROV}wasAssociatedWith> <{iri}> ." in got.splitlines()
        assert f"<{iri}> <{IVG}actorType> \"{actor_type}\" ." in got.splitlines()


# --------------------------------------------------------------------------- #
# order independence
# --------------------------------------------------------------------------- #


class TestOrderIndependence:
    @pytest.mark.parametrize("seed", range(8))
    def test_any_input_order_gives_the_same_bytes(self, tmp_path, seed):
        rng = random.Random(seed)
        revisions, records = list(REVISIONS), list(RECORDS)
        rng.shuffle(revisions)
        rng.shuffle(records)  # set_qual and delete_rel may now come before the create_rel that names their statement
        got, _ = export_text(tmp_path, revisions, records)
        assert got == EXPECTED_ALL

    def test_other_statement_ids_give_the_same_bytes(self, tmp_path):
        mapping = {"11": "501", "12": "77"}
        renumbered = [
            MutationRecord(r.seq, r.ordinal, r.op, r.entity_kind,
                           mapping.get(r.entity_id, r.entity_id) if r.entity_kind == "rel" else r.entity_id,
                           r.attr, r.prior, r.new, r.graph, digest=r.digest, redacted_op=r.redacted_op)
            for r in RECORDS
        ]
        got, _ = export_text(tmp_path, REVISIONS, renumbered)
        assert got == EXPECTED_ALL

    def test_a_duplicated_record_adds_no_line(self, tmp_path):
        got, summary = export_text(tmp_path, REVISIONS, RECORDS + RECORDS[:4])
        assert got == EXPECTED_ALL and summary.triples == len(set(ALL))


# --------------------------------------------------------------------------- #
# scoping by node
# --------------------------------------------------------------------------- #


class TestScopeByNode:
    def test_a_node_keeps_the_revisions_that_touched_it_or_a_relationship_incident_to_it(self, tmp_path):
        got, summary = export_text(tmp_path, nodes=["tänk-2"])
        # r1 created it and statement 11; r2 changed statement 11 (incident); r3 deleted both. r4 and r5 never touched it.
        expected = (
            base("r1", 1, "changeset", "2023-11-14T22:13:20.123Z", ALICE, 3)
            + [
                t(R("r1"), f"{IVG}message", '"Add pump"'),
                t(R("r1"), f"{IVG}source", '"{\\"run\\":1,\\"tool\\":\\"cli\\"}"'),
                t(R("r1"), f"{IVG}correlationId", '"c-1"'),
                t(R("r1"), f"{IVG}idempotencyKey", '"k-1"'),
                entity(TANK), gen(TANK, "r1"),
                entity(REL11), gen(REL11, "r1"),
            ]
            + base("r2", 2, "changeset", "2023-11-14T22:13:21.000Z", ETL, 5)
            + [
                t(R("r2"), f"{IVG}message", '"Update pump"'),
                t(R("r2"), f"{IVG}idempotencyKey", '"k-2"'),
                entity(REL11), infl(REL11, "r2"),
            ]
            + R3[:7 + 1]  # the activity's seven base triples and its message
            + [entity(REL11), inv(REL11, "r3"), entity(TANK), inv(TANK, "r3")]
            + [
                t(ALICE, RDF_TYPE, f"<{PROV}Agent>"),
                t(ALICE, f"{IVG}actorType", '"human"'),
                t(ETL, RDF_TYPE, f"<{PROV}Agent>"),
                t(ETL, f"{IVG}actorType", '"ingest"'),
            ]
        )
        assert got == as_text(expected)
        assert (summary.revisions, summary.entities) == (3, 2)

    def test_a_node_scope_exports_only_the_entities_in_scope_of_a_kept_revision(self, tmp_path):
        got, _ = export_text(tmp_path, nodes=["a|b%c"])
        # r2 created the node and statement 12 (incident); nothing else of r2 (pump-7, statement 11) is exported
        assert f"<{AB}> <{PROV}wasGeneratedBy> <{R('r2')}> ." in got.splitlines()
        assert f"<{REL12}> <{PROV}wasGeneratedBy> <{R('r2')}> ." in got.splitlines()
        assert f"<{PUMP}>" not in got and REL11 not in got
        assert R("r1") not in got and R("r3") not in got

    def test_a_cleared_revision_in_scope_keeps_its_marker(self, tmp_path):
        got, summary = export_text(tmp_path, nodes=["pump-7"])
        assert f"<{R('r4')}> <{IVG}redacted> \"true\"^^<{XSD}boolean> ." in got.splitlines()
        assert summary.revisions == 4  # r1, r2, r3 (statement 11 is incident), r4

    def test_a_node_nothing_touched_exports_nothing(self, tmp_path):
        got, summary = export_text(tmp_path, nodes="nobody")
        assert got == "" and (summary.revisions, summary.entities, summary.triples) == (0, 0, 0)

    def test_nodes_may_be_one_id_or_a_list(self, tmp_path):
        assert export_text(tmp_path, nodes="tänk-2", name="a.nt")[0] == export_text(tmp_path, nodes=["tänk-2"], name="b.nt")[0]

    def test_a_list_of_nodes_unions_the_scopes(self, tmp_path):
        got, summary = export_text(tmp_path, nodes=["tänk-2", "a|b%c"])
        assert summary.revisions == 3 and R("r4") not in got

    def test_a_tombstone_never_puts_a_revision_in_scope(self, tmp_path):
        rv = [rev(1, "r1", "alice", "human", T1)]
        got, summary = export_text(tmp_path, rv, [rec(1, 1, "redacted", "node", "", digest="e" * 64, redacted_op="create_node")], nodes=["x"])
        assert got == "" and summary.revisions == 0

    def test_an_empty_node_list_is_a_value_error(self, tmp_path):
        with pytest.raises(ValueError, match="nodes"):
            export_text(tmp_path, nodes=[])
        assert not (tmp_path / "out.nt").exists()


# --------------------------------------------------------------------------- #
# statements whose create_rel is outside the exported range
# --------------------------------------------------------------------------- #


class TestStatementTuples:
    OUTSIDE = [rec(7, 1, "set_qual", "rel", "11", "weight", None, "3"), rec(7, 2, "delete_rel", "rel", "12",
                                                                         prior=tup("a", "P", "b", "g")), rec(7, 3, "remove_qual", "rel", "13", "w", "1", None)]

    def test_unresolved_ids_are_the_statements_without_a_tuple_in_the_range(self):
        assert P.unresolved_stmt_ids(self.OUTSIDE) == {"11", "13"}  # delete_rel carries its own tuple
        assert P.unresolved_stmt_ids(RECORDS) == set()

    def test_collect_reads_only_the_wanted_statements(self):
        found = P.collect_stmt_tuples(RECORDS, {"11", "999"})
        assert found == {"11": ("pump-7", "FEEDS", "tänk-2", None)}

    def test_a_statement_that_cannot_be_named_gets_no_link_but_its_revision_stays(self, tmp_path):
        rv = [rev(7, "r7", "alice", "human", T1)]
        got, summary = export_text(tmp_path, rv, [self.OUTSIDE[0]])
        assert "urn:ivg:rel" not in got and summary.entities == 0 and summary.revisions == 1

    def test_supplied_tuples_name_the_statement(self, tmp_path):
        rv = [rev(7, "r7", "alice", "human", T1)]
        got, _ = export_text(tmp_path, rv, [self.OUTSIDE[0]], stmt_tuples={"11": ("pump-7", "FEEDS", "tänk-2", None)})
        assert f"<{REL11}> <{PROV}wasInfluencedBy> <{R('r7')}> ." in got.splitlines()


# --------------------------------------------------------------------------- #
# the file
# --------------------------------------------------------------------------- #


class TestFile:
    def test_file_is_opened_as_utf8_with_lf_newlines_whatever_the_platform(self, tmp_path, monkeypatch):
        real_open, calls = builtins.open, []

        def spy(file, *args, **kwargs):
            calls.append((str(file), args, kwargs))
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", spy)
        target = tmp_path / "spy.nt"
        P.export_prov_file(str(target), REVISIONS, RECORDS)
        mine = [c for c in calls if c[0] == str(target)]
        assert len(mine) == 1
        _, args, kwargs = mine[0]
        mode = args[0] if args else kwargs.get("mode", "r")
        assert mode == "w"
        assert kwargs.get("encoding") == "utf-8"
        assert kwargs.get("newline") == "\n"

    def test_bytes_are_utf8_lf_one_trailing_newline_no_header_no_bom(self, tmp_path):
        P.export_prov_file(str(tmp_path / "o.nt"), REVISIONS, RECORDS)
        raw = (tmp_path / "o.nt").read_bytes()
        assert b"\r" not in raw and raw.endswith(b"\n") and not raw.endswith(b"\n\n") and not raw.startswith(b"\xef\xbb\xbf")
        assert raw == EXPECTED_ALL.encode("utf-8")
        assert "ä".encode("utf-8") in raw and b"\\u00e4" not in raw
        assert raw.splitlines()[0].startswith(b"<urn:ivg:")  # no header line

    def test_an_empty_ledger_writes_an_empty_file_and_zero_counts(self, tmp_path):
        target = tmp_path / "empty.nt"
        summary = P.export_prov_file(str(target), [], [])
        assert target.read_bytes() == b""
        assert (summary.revisions, summary.entities, summary.triples) == (0, 0, 0)
        assert summary.path == str(target)

    def test_a_format_that_is_not_known_raises_before_writing(self, tmp_path):
        with pytest.raises(ValueError, match="format"):
            P.export_prov_file(str(tmp_path / "x"), REVISIONS, RECORDS, format="rdfxml")
        assert not (tmp_path / "x").exists()

    def test_no_blank_nodes_and_every_line_is_one_triple(self, tmp_path):
        got, _ = export_text(tmp_path)
        for line in got.splitlines():
            assert line.endswith(" .") and "_:" not in line.split('"', 1)[0]


class TestNoRdflibOnTheNTriplesPath:
    def test_exporting_does_not_import_rdflib(self, tmp_path):
        code = (
            "import sys\n"
            "from iris_vector_graph.ledger import prov as P\n"
            "from iris_vector_graph.ledger.client import RevisionInfo\n"
            "from iris_vector_graph.ledger.replay import MutationRecord\n"
            "rv=[RevisionInfo(1,'r1',None,'changeset','a','human','u',1,None,None,None,None,1)]\n"
            "rc=[MutationRecord(1,1,'create_node','node','n','',None,'',None)]\n"
            f"P.export_prov_file({str(tmp_path / 'z.nt')!r}, rv, rc)\n"
            "assert 'rdflib' not in sys.modules, sorted(m for m in sys.modules if m.startswith('rdflib'))\n"
            "print('ok')\n"
        )
        env = dict(os.environ, PYTHONPATH=os.path.abspath(REPO_ROOT))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=os.path.abspath(REPO_ROOT))
        assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr


class TestTurtle:
    def test_turtle_holds_the_same_triples(self, tmp_path):
        rdflib = pytest.importorskip("rdflib")  # the [rdf] extra; this is the Turtle path's own requirement
        target = tmp_path / "o.ttl"
        summary = P.export_prov_file(str(target), REVISIONS, RECORDS, format="turtle")
        from_ttl = rdflib.Graph().parse(str(target), format="turtle")
        nt = tmp_path / "o.nt"
        P.export_prov_file(str(nt), REVISIONS, RECORDS)
        from_nt = rdflib.Graph().parse(str(nt), format="nt")
        assert set(from_ttl) == set(from_nt) and len(from_ttl) == summary.triples == len(set(ALL))

    def test_turtle_without_rdflib_says_which_extra_and_writes_nothing(self, tmp_path, monkeypatch):
        monkeypatch.setitem(sys.modules, "rdflib", None)  # an import of it raises ImportError
        with pytest.raises(ImportError, match=r"iris-vector-graph\[rdf\]"):
            P.export_prov_file(str(tmp_path / "o.ttl"), REVISIONS, RECORDS, format="turtle")
        assert not (tmp_path / "o.ttl").exists()

    def test_ntriples_still_works_without_rdflib(self, tmp_path, monkeypatch):
        monkeypatch.setitem(sys.modules, "rdflib", None)
        got, _ = export_text(tmp_path)
        assert got == EXPECTED_ALL


# --------------------------------------------------------------------------- #
# the client method (a scripted ledger, no IRIS)
# --------------------------------------------------------------------------- #


class FakeLedger:
    """A GraphLedger whose reads come from the lists above. ``record_calls`` notes each (from, to) range read."""

    def __init__(self, monkeypatch, revisions=REVISIONS, records=RECORDS, redacting=False):
        from iris_vector_graph.ledger import replay
        from iris_vector_graph.ledger.client import GraphLedger, HistoryPage
        from iris_vector_graph.ledger.errors import UnknownRevisionError

        self.revisions, self.records, self.record_calls, self.history_calls = revisions, records, [], []
        engine = type("E", (), {"conn": object(), "_schema_prefix": "Graph_KG"})()
        self.ledger = GraphLedger(engine)
        by_id = {r.revision_id: r.seq for r in revisions}

        def seq_of(revision_id):
            if revision_id not in by_id:
                raise UnknownRevisionError(f"unknown revision {revision_id}")
            return by_id[revision_id]

        def history(*, after_seq=0, limit=100, **kw):
            self.history_calls.append((after_seq, limit))
            page = [r for r in sorted(revisions, key=lambda r: r.seq) if r.seq > after_seq][:limit]
            return HistoryPage(page, page[-1].seq if len(page) == limit and page else None)

        def iter_records_sql(conn, schema, lo, hi, page_size=5000):
            self.record_calls.append((lo, hi))
            return iter([r for r in sorted(records, key=lambda r: (r.seq, r.ordinal)) if lo <= r.seq <= hi])

        monkeypatch.setattr(self.ledger, "_seq_of", seq_of)
        monkeypatch.setattr(self.ledger, "history", history)
        monkeypatch.setattr(replay, "iter_records_sql", iter_records_sql)
        monkeypatch.setattr(self.ledger, "redaction_in_progress", lambda: {"target_sha256": "x"} if redacting else None)


class TestClientMethod:
    def test_whole_history(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        summary = fake.ledger.export_prov(str(tmp_path / "o.nt"))
        assert (tmp_path / "o.nt").read_bytes().decode("utf-8") == EXPECTED_ALL
        assert (summary.revisions, summary.entities, summary.triples) == (5, 5, len(set(ALL)))
        assert fake.record_calls == [(1, 5)]  # one pass; the whole history needs no other read

    def test_history_is_read_in_pages(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        monkeypatch.setattr(P, "HISTORY_PAGE", 2)
        fake.ledger.export_prov(str(tmp_path / "o.nt"))
        assert (tmp_path / "o.nt").read_bytes().decode("utf-8") == EXPECTED_ALL
        assert [c[0] for c in fake.history_calls] == [0, 2, 4]

    def test_since_and_until_are_inclusive(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        summary = fake.ledger.export_prov(str(tmp_path / "o.nt"), since="r2", until="r3")
        got = (tmp_path / "o.nt").read_bytes().decode("utf-8")
        assert summary.revisions == 2 and R("r2") in got and R("r3") in got and R("r1") not in got and R("r4") not in got
        assert fake.record_calls[0] == (2, 3)

    def test_a_statement_created_before_the_range_is_named_from_one_earlier_read(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        fake.ledger.export_prov(str(tmp_path / "o.nt"), since="r2", until="r2")
        got = (tmp_path / "o.nt").read_bytes().decode("utf-8")
        assert f"<{REL11}> <{PROV}wasInfluencedBy> <{R('r2')}> ." in got.splitlines()
        assert fake.record_calls == [(2, 2), (1, 1)]  # the range, then the history before it, never a rebuilt state

    def test_no_earlier_read_when_every_statement_is_named_in_the_range(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        fake.ledger.export_prov(str(tmp_path / "o.nt"), since="r1", until="r1")
        assert fake.record_calls == [(1, 1)]

    def test_scoping_by_node(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        fake.ledger.export_prov(str(tmp_path / "o.nt"), nodes=["tänk-2"])
        got = (tmp_path / "o.nt").read_bytes().decode("utf-8")
        assert R("r1") in got and R("r2") in got and R("r3") in got and R("r4") not in got and R("r5") not in got

    @pytest.mark.parametrize("kwargs,arg", [
        ({"since": "nope"}, "since"),
        ({"until": "nope"}, "until"),
        ({"since": "r4", "until": "r2"}, "since"),
        ({"nodes": []}, "nodes"),
        ({"format": "xml"}, "format"),
    ])
    def test_a_bad_argument_raises_value_error_naming_it_and_writes_nothing(self, tmp_path, monkeypatch, kwargs, arg):
        fake = FakeLedger(monkeypatch)
        with pytest.raises(ValueError, match=arg):
            fake.ledger.export_prov(str(tmp_path / "o.nt"), **kwargs)
        assert not (tmp_path / "o.nt").exists()
        assert fake.record_calls == []

    def test_the_same_revision_for_since_and_until_is_one_revision(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch)
        assert fake.ledger.export_prov(str(tmp_path / "o.nt"), since="r3", until="r3").revisions == 1

    def test_an_empty_ledger_writes_an_empty_file(self, tmp_path, monkeypatch):
        fake = FakeLedger(monkeypatch, revisions=[], records=[])
        summary = fake.ledger.export_prov(str(tmp_path / "o.nt"))
        assert (tmp_path / "o.nt").read_bytes() == b""
        assert (summary.revisions, summary.entities, summary.triples) == (0, 0, 0)

    def test_refused_while_a_redaction_is_unfinished(self, tmp_path, monkeypatch):
        from iris_vector_graph.ledger.errors import RedactionInProgressError

        fake = FakeLedger(monkeypatch, redacting=True)
        with pytest.raises(RedactionInProgressError):
            fake.ledger.export_prov(str(tmp_path / "o.nt"))
        assert not (tmp_path / "o.nt").exists()
