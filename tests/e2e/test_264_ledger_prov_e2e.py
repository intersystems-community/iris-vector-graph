"""Spec 264, live: the PROV-O export is stable, keeps redacted revisions marked, and loads in rdflib.

Needs `IVG_NAMESPACE`, an IVG470*/IVG463*/IVG460*/IVG262* scratch namespace with IVG set up (the E2E gate makes one:
tests/e2e/gate.py; by hand, `python scripts/dev/make_scratch_namespace.py IVG470P2` and export it). Without it the
file skips. Each test starts from an empty graph and a never-enabled ledger, and the teardown leaves it that way.

What "identical bytes" can mean. A revision's IRI is the ledger's random id and its time is the wall clock, so two
builds of the same history differ in exactly those two things, and in nothing else. The stability tests therefore say
three things: the same ledger exported again, from another connection and with other page sizes, gives the same bytes;
two independent builds, and a third whose operations are in another order, give the same file once each revision's id
and time are replaced by its position; and the lines are in code point order whichever way the ledger was read.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import prov as P
from tests.e2e import ns463
from tests.integration.test_264_ledger_prov_integration import PROV, IVG, XSD, RDF_TYPE, commit, fresh, t, when

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]


@pytest.fixture()
def eng():
    conn = ns463.connect()
    engine = fresh(conn)
    yield engine
    fresh(conn)
    conn.close()


def read(path) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


# --------------------------------------------------------------------------- #
# three builds of one history
# --------------------------------------------------------------------------- #

NODES = [("n1", ["Person"], {"name": "Zoë"}), ("n2", [], {}), ("n3", ["Org"], {"name": "Acme"})]
RELS = [("n1", "KNOWS", "n2", None, {"since": "2020"}), ("n2", "KNOWS", "n3", "gX", {}), ("n1", "WORKS_AT", "n3", None, {})]


def build(eng, *, reverse=False):
    """Two commits by two actors: everything created, then a property, a qualifier and a deletion. ``reverse`` writes
    each commit's operations in the opposite order, so the ledger's statement ids and record ordinals differ."""
    eng.ledger.enable()
    nodes = list(reversed(NODES)) if reverse else list(NODES)
    rels = list(reversed(RELS)) if reverse else list(RELS)

    def first(cs):
        for nid, labels, props in nodes:
            cs.create_node(nid, labels=labels, properties=props)
        for s, p, o, g, quals in rels:
            cs.create_relationship(s, p, o, qualifiers=quals, graph=g)

    def second(cs):
        steps = [
            lambda: cs.set_property("n2", "role", "lead"),
            lambda: cs.set_qualifier(("n1", "KNOWS", "n2"), "weight", "2"),
            lambda: cs.delete_relationship(("n1", "WORKS_AT", "n3")),
        ]
        for step in (reversed(steps) if reverse else steps):
            step()

    return [
        commit(eng, "alice", "human", first, message="seed", correlation_id="c-1"),
        commit(eng, "bot", "ingest", second, message="enrich"),
    ]


def normalized(text: str, revs) -> list:
    """The file's lines with each revision's id and commit time replaced by its position, sorted again."""
    for n, info in enumerate(revs, 1):
        text = text.replace(f"urn:ivg:revision:{info.revision_id}", f"urn:ivg:revision:#{n}")
        text = text.replace(f'"{when(info.committed_ms)}"', f'"T#{n}"')
    return sorted(text.splitlines())


class TestStable:
    def test_two_builds_and_a_third_in_another_order_export_the_same_file(self, eng, tmp_path):
        files = []
        for n, reverse in enumerate((False, False, True)):
            engine = fresh(eng.conn) if n else eng
            revs = build(engine, reverse=reverse)
            out = tmp_path / f"build{n}.nt"
            engine.ledger.export_prov(str(out), since=revs[0].revision_id)
            files.append(normalized(read(out), revs))
        assert files[0] == files[1] == files[2]
        # not empty, and it holds what the history did: n1's qualifier change names n1 -KNOWS-> n2 without its counter
        assert t("urn:ivg:rel:n1:KNOWS:n2:", f"{PROV}wasInfluencedBy", "<urn:ivg:revision:#2>") in files[0]
        assert t("urn:ivg:rel:n1:WORKS_AT:n3:", f"{PROV}wasInvalidatedBy", "<urn:ivg:revision:#2>") in files[0]
        assert t("urn:ivg:rel:n2:KNOWS:n3:gX", f"{PROV}wasGeneratedBy", "<urn:ivg:revision:#1>") in files[0]

    def test_the_same_ledger_exported_again_gives_the_same_bytes(self, eng, tmp_path):
        revs = build(eng)
        first = tmp_path / "a.nt"
        eng.ledger.export_prov(str(first), since=revs[0].revision_id)
        # a second connection, and history read one revision at a time
        conn2 = ns463.connect()
        try:
            from tests.integration.test_264_ledger_prov_integration import _engine

            other = _engine(conn2)
            saved = P.HISTORY_PAGE
            P.HISTORY_PAGE = 1
            try:
                second = tmp_path / "b.nt"
                other.ledger.export_prov(str(second), since=revs[0].revision_id)
            finally:
                P.HISTORY_PAGE = saved
        finally:
            conn2.close()
        assert read(first) == read(second)

    def test_lines_are_in_code_point_order(self, eng, tmp_path):
        build(eng)
        out = tmp_path / "all.nt"
        eng.ledger.export_prov(str(out))
        lines = read(out).splitlines()
        assert lines == sorted(lines, key=lambda s: [ord(c) for c in s]) and len(lines) == len(set(lines))
        assert read(out).endswith("\n") and "\r" not in read(out)

    def test_the_file_loads_in_rdflib_and_the_triples_match_the_lines(self, eng, tmp_path):
        rdflib = pytest.importorskip("rdflib")  # the dev extra
        revs = build(eng)
        out = tmp_path / "all.nt"
        summary = eng.ledger.export_prov(str(out), since=revs[0].revision_id)
        g = rdflib.Graph().parse(str(out), format="nt")
        lines = read(out).splitlines()
        assert len(g) == len(lines) == summary.triples
        from rdflib import Literal, URIRef
        from rdflib.namespace import XSD as RXSD

        rev1 = URIRef(f"urn:ivg:revision:{revs[0].revision_id}")
        assert (rev1, URIRef(f"{PROV}wasAssociatedWith"), URIRef("urn:ivg:agent:human:alice")) in g
        assert (rev1, URIRef(f"{IVG}message"), Literal("seed")) in g
        assert (rev1, URIRef(f"{PROV}startedAtTime"), Literal(when(revs[0].committed_ms), datatype=RXSD.dateTime)) in g
        assert (rev1, URIRef(f"{IVG}seq"), Literal(revs[0].seq, datatype=RXSD.integer)) in g
        assert (URIRef("urn:ivg:rel:n2:KNOWS:n3:gX"), URIRef(RDF_TYPE), URIRef(f"{PROV}Entity")) in g
        assert (URIRef("urn:ivg:entity/n1"), URIRef(f"{PROV}wasGeneratedBy"), rev1) in g


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #


class TestRedactedRevisionStaysMarked:
    def test_the_revision_keeps_its_place_and_loses_its_text(self, eng, tmp_path):
        eng.ledger.enable()

        def rv1(cs):  # one revision across two tenants
            cs.create_node("acme|n1", labels=["Person"], properties={"name": "Zoë"})
            cs.create_node("keep|n1")

        def rv2(cs):
            cs.create_node("keep|n2")

        r1 = commit(eng, "alice", "human", rv1, message="acme onboarding", correlation_id="acme-c1",
                    source={"tenant": "acme"}, idempotency_key="acme-key-1")
        r2 = commit(eng, "bot", "ingest", rv2, message="keep me", correlation_id="keep-c2", idempotency_key="keep-key-2")

        before = tmp_path / "before.nt"
        eng.ledger.export_prov(str(before), since=r1.revision_id)
        text = read(before)
        # the control: the scan finds the tenant and the free text before the redaction
        for needle in ("acme", "acme onboarding", "acme-c1", "acme-key-1"):
            assert needle in text, needle
        assert f"<{IVG}redacted>" not in text

        eng.delete_nodes_by_prefix("acme|")
        receipt = eng.ledger.redact(None, prefix="acme")
        assert receipt.complete and receipt.records_tombstoned > 0 and receipt.redaction is not None
        red = receipt.redaction

        after = tmp_path / "after.nt"
        summary = eng.ledger.export_prov(str(after), since=r1.revision_id)
        got = read(after)
        for needle in ("acme", "Zoë", "Person", "acme onboarding", "acme-c1", "acme-key-1", "tenant"):
            assert needle not in got, needle

        rid1, rid2, ridr = (f"urn:ivg:revision:{i.revision_id}" for i in (r1, r2, red))
        stamp = lambda i: f'"{when(i.committed_ms)}"^^<{XSD}dateTime>'  # noqa: E731
        agent_alice, agent_bot = "urn:ivg:agent:human:alice", "urn:ivg:agent:ingest:bot"
        agent_red = "urn:ivg:agent:system:system%3Aledger-redact"

        def act(rid, info, agent, extra=()):
            return [
                t(rid, RDF_TYPE, f"<{PROV}Activity>"),
                t(rid, f"{PROV}startedAtTime", stamp(info)),
                t(rid, f"{PROV}endedAtTime", stamp(info)),
                t(rid, f"{IVG}seq", f'"{info.seq}"^^<{XSD}integer>'),
                t(rid, f"{IVG}kind", f'"{info.kind}"'),
                t(rid, f"{IVG}opCount", f'"{info.op_count}"^^<{XSD}integer>'),
                t(rid, f"{PROV}wasAssociatedWith", f"<{agent}>"),
                *extra,
            ]

        def gen(iri, rid):
            return [t(iri, RDF_TYPE, f"<{PROV}Entity>"), t(iri, f"{PROV}wasGeneratedBy", f"<{rid}>")]

        # the redaction's own revision holds counts and a hash, and no free text of the target: its source is exported
        # as the ledger holds it (canonical JSON), its message too if it has one
        red_text = [t(ridr, f"{IVG}message", '"' + red.message + '"')] if red.message else []
        if red.source:
            as_json = json.dumps(red.source, sort_keys=True, separators=(",", ":"))
            red_text.append(t(ridr, f"{IVG}source", '"' + as_json.replace("\\", "\\\\").replace('"', '\\"') + '"'))
        expected = (
            # rv1: cleared by the redaction. The marker, no free text, and only the other tenant's node is linked
            act(rid1, r1, agent_alice, [t(rid1, f"{IVG}redacted", f'"true"^^<{XSD}boolean>')])
            + gen("urn:ivg:entity/keep%7Cn1", rid1)
            # rv2: untouched, free text and all
            + act(rid2, r2, agent_bot, [
                t(rid2, f"{IVG}message", '"keep me"'),
                t(rid2, f"{IVG}correlationId", '"keep-c2"'),
                t(rid2, f"{IVG}idempotencyKey", '"keep-key-2"'),
            ])
            + gen("urn:ivg:entity/keep%7Cn2", rid2)
            # the redaction's own revision: nothing cleared, so no marker; its records name no entity
            + act(ridr, red, agent_red, red_text)
            + [
                t(agent_alice, RDF_TYPE, f"<{PROV}Agent>"), t(agent_alice, f"{IVG}actorType", '"human"'),
                t(agent_bot, RDF_TYPE, f"<{PROV}Agent>"), t(agent_bot, f"{IVG}actorType", '"ingest"'),
                t(agent_red, RDF_TYPE, f"<{PROV}Agent>"), t(agent_red, f"{IVG}actorType", '"system"'),
            ]
        )
        assert got == "\n".join(sorted(set(expected))) + "\n"
        assert (summary.revisions, summary.entities) == (3, 2)
        assert eng.ledger.verify().result == "equal"

    def test_a_redacted_revision_stays_marked_when_scoping_by_a_node_it_still_holds(self, eng, tmp_path):
        eng.ledger.enable()

        def rv1(cs):
            cs.create_node("acme|n1")
            cs.create_node("keep|n1")

        r1 = commit(eng, "alice", "human", rv1, message="acme onboarding")
        eng.delete_nodes_by_prefix("acme|")
        eng.ledger.redact(None, prefix="acme")
        out = tmp_path / "keep.nt"
        summary = eng.ledger.export_prov(str(out), nodes="keep|n1", since=r1.revision_id)
        got = read(out)
        assert summary.revisions == 1
        assert f"<urn:ivg:revision:{r1.revision_id}> <{IVG}redacted> \"true\"^^<{XSD}boolean> ." in got.splitlines()
        assert "acme" not in got
