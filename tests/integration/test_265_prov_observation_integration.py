"""Spec 265 story 8 scenario 6, live: `ledger.export_prov` carries a revision's observation (one scratch namespace).

Needs `IVG_NAMESPACE`, an IVG470* scratch namespace with IVG set up and a running `ivg-iris-enterprise`
(`python scripts/dev/make_scratch_namespace.py IVG470PV`, then `export IVG_NAMESPACE=IVG470PV`); without it the file
skips. Reuses the namespace helpers of the spec 264 live file; each test starts from an empty graph and a ledger that was
never enabled, and the teardown leaves it that way.

The expected N-Triples are written here by hand from the spec: instance label, read time (xsd:dateTime, UTC,
milliseconds), and the descriptor's kind and endpoint label, for a revision that still holds an observation, and nothing
for one that has none or was cleared. Revision ids, commit times and operation counts are the ledger's own and are read
from the commit results.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns463
from tests.integration.test_264_ledger_prov_integration import (  # noqa: F401  (eng is the module's fixture)
    ALICE,
    IVG,
    N1,
    N2,
    PROV,
    RDF_TYPE,
    REL12,
    XSD,
    activity,
    commit,
    eng,
    fresh,
    links,
    read,
    t,
)

pytestmark = [pytest.mark.integration, pytest.mark.requires_database, *ns463.requires_namespace]

READ_MS = 1_700_000_000_000  # 2023-11-14T22:13:20.000Z
CONN = {"kind": "native-api", "endpoint": "plant-a-primary", "namespace": "PROD"}
OBSERVATION_PREDICATES = tuple(IVG + p for p in ("instance", "readAtTime", "connectionKind", "connectionEndpoint"))


def observation_lines(info, instance="plant-a", read_ms=READ_MS, kind="native-api", endpoint="plant-a-primary"):
    r = f"urn:ivg:revision:{info.revision_id}"
    return [
        t(r, f"{IVG}instance", f'"{instance}"'),
        t(r, f"{IVG}readAtTime", f'"{_iso(read_ms)}"^^<{XSD}dateTime>'),
        t(r, f"{IVG}connectionKind", f'"{kind}"'),
        t(r, f"{IVG}connectionEndpoint", f'"{endpoint}"'),
    ]


def _iso(ms):
    import datetime as dt

    m = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(milliseconds=ms)
    return m.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def only_observation(text):
    return sorted(ln for ln in text.splitlines() if any(f"<{p}>" in ln for p in OBSERVATION_PREDICATES))


def build(eng):
    """rv1 (observed) creates n1 and n2 and a relationship; rv2 (no observation) sets a property."""
    eng.ledger.enable()

    def rv1(cs):
        cs.create_node("n1")
        cs.create_node("n2")
        cs.create_relationship("n1", "KNOWS", "n2")

    rv1_info = commit(eng, "alice", "human", rv1, message="seed", observation={
        "instance": "plant-a", "connection": CONN, "read_ms": READ_MS})
    rv2_info = commit(eng, "alice", "human", lambda cs: cs.set_property("n1", "k", "v"), message="plain")
    return rv1_info, rv2_info


def test_an_observed_revision_exports_its_observation_and_a_plain_one_none(eng, tmp_path):
    rv1, rv2 = build(eng)
    path = str(tmp_path / "h.nt")
    eng.ledger.export_prov(path, since=rv1.revision_id)
    text = read(path)

    r1, r2 = (f"urn:ivg:revision:{i.revision_id}" for i in (rv1, rv2))
    expected = (
        activity(rv1, ALICE, [t(r1, f"{IVG}message", '"seed"'), *observation_lines(rv1)])
        + links(rv1, generated=[N1, N2, REL12])
        + activity(rv2, ALICE, [t(r2, f"{IVG}message", '"plain"')])
        + links(rv2, influenced=[N1])
        + [t(ALICE, RDF_TYPE, f"<{PROV}Agent>"), t(ALICE, f"{IVG}actorType", '"human"')]
    )
    assert text == "\n".join(sorted(set(expected))) + "\n"
    assert only_observation(text) == sorted(observation_lines(rv1))
    # the namespace is a descriptor part the export never carries
    assert "PROD" not in text and "namespace" not in text


def test_the_export_of_the_same_ledger_twice_is_byte_identical(eng, tmp_path):
    build(eng)
    a, b = str(tmp_path / "a.nt"), str(tmp_path / "b.nt")
    eng.ledger.export_prov(a)
    eng.ledger.export_prov(b)
    with open(a, "rb") as fa, open(b, "rb") as fb:
        first, second = fa.read(), fb.read()
    assert first == second
    assert b"urn:ivg:vocab/instance" in first


def test_the_observation_triples_parse_as_the_expected_graph(eng, tmp_path):
    rdflib = pytest.importorskip("rdflib")  # in the dev extra (pyproject: rdflib>=6,<8)
    rv1, _ = build(eng)
    path = str(tmp_path / "h.nt")
    eng.ledger.export_prov(path)
    g = rdflib.Graph()
    g.parse(path, format="nt")

    rev = rdflib.URIRef(f"urn:ivg:revision:{rv1.revision_id}")
    ns = rdflib.Namespace(IVG)
    want = rdflib.Graph()
    want.add((rev, ns.instance, rdflib.Literal("plant-a")))
    want.add((rev, ns.readAtTime, rdflib.Literal("2023-11-14T22:13:20.000Z", datatype=rdflib.XSD.dateTime)))
    want.add((rev, ns.connectionKind, rdflib.Literal("native-api")))
    want.add((rev, ns.connectionEndpoint, rdflib.Literal("plant-a-primary")))

    got = rdflib.Graph()
    for p in (ns.instance, ns.readAtTime, ns.connectionKind, ns.connectionEndpoint):
        for triple in g.triples((None, p, None)):
            got.add(triple)
    assert set(got) == set(want)
    assert len(got) == 4  # no other revision has one


def test_a_ledger_with_no_observation_exports_what_it_exported_before(eng, tmp_path):
    eng.ledger.enable()
    info = commit(eng, "alice", "human", lambda cs: cs.create_node("n1"), message="seed")
    path = str(tmp_path / "h.nt")
    eng.ledger.export_prov(path, since=info.revision_id)
    r = f"urn:ivg:revision:{info.revision_id}"
    expected = (
        activity(info, ALICE, [t(r, f"{IVG}message", '"seed"')])
        + links(info, generated=[N1])
        + [t(ALICE, RDF_TYPE, f"<{PROV}Agent>"), t(ALICE, f"{IVG}actorType", '"human"')]
    )
    assert read(path) == "\n".join(sorted(set(expected))) + "\n"


def test_a_redaction_removes_the_observation_from_the_export(eng, tmp_path):
    eng.ledger.enable()

    def obs(label):
        return {"instance": label, "connection": CONN, "read_ms": READ_MS}

    keep = commit(eng, "alice", "human", lambda cs: cs.create_node("keep|a"), message="kept", observation=obs("tenant-keep"))
    gone = commit(eng, "alice", "human", lambda cs: cs.create_node("gone|a"), message="erased", observation=obs("tenant-gone"))

    before = str(tmp_path / "before.nt")
    eng.ledger.export_prov(before)
    assert only_observation(read(before)) == sorted(
        observation_lines(keep, instance="tenant-keep") + observation_lines(gone, instance="tenant-gone")
    )

    eng.delete_nodes_by_prefix("gone|")
    assert eng.ledger.redact(None, prefix="gone").complete

    after = str(tmp_path / "after.nt")
    eng.ledger.export_prov(after)
    text = read(after)
    assert only_observation(text) == sorted(observation_lines(keep, instance="tenant-keep"))
    assert "tenant-gone" not in text and "erased" not in text
    assert t(f"urn:ivg:revision:{gone.revision_id}", f"{IVG}redacted", f'"true"^^<{XSD}boolean>') in text.splitlines()
