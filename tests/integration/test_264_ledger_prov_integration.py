"""Spec 264, live: `ledger.export_prov` over a real ledger (one scratch namespace).

Needs `IVG_NAMESPACE`, an IVG470*/IVG463*/IVG460*/IVG262* scratch namespace with IVG set up and a running
`ivg-iris-enterprise` (`python scripts/dev/make_scratch_namespace.py IVG470P1`, then `export IVG_NAMESPACE=IVG470P1`);
without it the file skips. Each test starts from an empty graph and a ledger that was never enabled, and the teardown
leaves it that way.

Three revisions by two actors (after the genesis the ledger writes when enabled):

    rv1  alice (human)  "seed"     n1 (label Person, property name), n2, and n1 -KNOWS-> n2 with the qualifier since
    rv2  bot (ingest)   "enrich"   property role on n1, qualifier weight on n1 -KNOWS-> n2, node n3, and
                                   n2 -KNOWS-> n3 in the named graph ``gX``
    rv3  alice          "cleanup"  deletes n1 -KNOWS-> n2

The expected triples are written below by hand from the spec. The revision ids, sequence numbers, commit times and
operation counts are the ledger's own and are read from the commit results; the property under test is what the
export makes of them.
"""

from __future__ import annotations

import datetime as dt
from typing import Dict, List, Tuple

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns463

pytestmark = [pytest.mark.integration, pytest.mark.requires_database, *ns463.requires_namespace]

PROV = "http://www.w3.org/ns/prov#"
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
IVG = "urn:ivg:vocab/"

ALICE = "urn:ivg:agent:human:alice"
BOT = "urn:ivg:agent:ingest:bot"
N1, N2, N3 = "urn:ivg:entity/n1", "urn:ivg:entity/n2", "urn:ivg:entity/n3"
REL12 = "urn:ivg:rel:n1:KNOWS:n2:"
REL23 = "urn:ivg:rel:n2:KNOWS:n3:gX"


# --------------------------------------------------------------------------- #
# the scratch namespace
# --------------------------------------------------------------------------- #


def _native(conn):
    import iris

    return iris.createIRIS(conn)


def _engine(conn):
    from iris_vector_graph import IRISGraphEngine

    schema = _native(conn).get("^IVG.Deploy", "schema") or "Graph_KG"
    return IRISGraphEngine(conn, namespace=ns463.NS, schema_prefix=schema)


def fresh(conn):
    native = _native(conn)
    native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
    native.classMethodValue("Graph.KG.Eraser", "EraseAll")
    eng = _engine(conn)
    assert eng.ledger.meta()["state"] == "never-enabled", "the ledger was not reset"
    assert eng.node_count() == 0, "the graph was not erased"
    return eng


@pytest.fixture()
def eng():
    conn = ns463.connect()
    engine = fresh(conn)
    yield engine
    fresh(conn)
    conn.close()


def commit(eng, actor, actor_type, build, **meta):
    cs = Changeset(actor=actor, actor_type=actor_type, **meta)
    build(cs)
    return eng.ledger.commit(cs).revision


def build_history(eng) -> List:
    """The three revisions above; returns their RevisionInfo."""
    eng.ledger.enable()

    def rv1(cs):
        cs.create_node("n1", labels=["Person"], properties={"name": "Zoë"})
        cs.create_node("n2")
        cs.create_relationship("n1", "KNOWS", "n2", qualifiers={"since": "2020"})

    def rv2(cs):
        cs.set_property("n1", "role", "lead")
        cs.set_qualifier(("n1", "KNOWS", "n2"), "weight", "2")
        cs.create_node("n3")
        cs.create_relationship("n2", "KNOWS", "n3", graph="gX")

    def rv3(cs):
        cs.delete_relationship(("n1", "KNOWS", "n2"))

    return [
        commit(eng, "alice", "human", rv1, message="seed", correlation_id="c-1"),
        commit(eng, "bot", "ingest", rv2, message="enrich", source={"job": "nightly"}),
        commit(eng, "alice", "human", rv3, message="cleanup"),
    ]


# --------------------------------------------------------------------------- #
# the expected text, by hand
# --------------------------------------------------------------------------- #


def when(ms: int) -> str:
    moment = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(milliseconds=ms)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def t(s, p, o):
    return f"<{s}> <{p}> {o} ."


def activity(info, agent, extra=()):
    rid = f"urn:ivg:revision:{info.revision_id}"
    stamp = f'"{when(info.committed_ms)}"^^<{XSD}dateTime>'
    return [
        t(rid, RDF_TYPE, f"<{PROV}Activity>"),
        t(rid, f"{PROV}startedAtTime", stamp),
        t(rid, f"{PROV}endedAtTime", stamp),
        t(rid, f"{IVG}seq", f'"{info.seq}"^^<{XSD}integer>'),
        t(rid, f"{IVG}kind", f'"{info.kind}"'),
        t(rid, f"{IVG}opCount", f'"{info.op_count}"^^<{XSD}integer>'),
        t(rid, f"{PROV}wasAssociatedWith", f"<{agent}>"),
        *extra,
    ]


def links(info, *, generated=(), influenced=(), invalidated=()):
    rid = f"<urn:ivg:revision:{info.revision_id}>"
    out = []
    for iris, pred in ((generated, "wasGeneratedBy"), (influenced, "wasInfluencedBy"), (invalidated, "wasInvalidatedBy")):
        for iri in iris:
            out += [t(iri, RDF_TYPE, f"<{PROV}Entity>"), t(iri, f"{PROV}{pred}", rid)]
    return out


AGENTS = [
    t(ALICE, RDF_TYPE, f"<{PROV}Agent>"),
    t(ALICE, f"{IVG}actorType", '"human"'),
    t(BOT, RDF_TYPE, f"<{PROV}Agent>"),
    t(BOT, f"{IVG}actorType", '"ingest"'),
]


def expected(revs, *, only_nodes=None) -> Tuple[str, int, int]:
    """(text, revisions, entities). ``only_nodes``: None for all; ``"n3"`` and ``"n1"`` scopes as the spec words them."""
    rv1, rv2, rv3 = revs
    r = lambda i: f"urn:ivg:revision:{i.revision_id}"  # noqa: E731
    a1 = activity(rv1, ALICE, [t(r(rv1), f"{IVG}message", '"seed"'), t(r(rv1), f"{IVG}correlationId", '"c-1"')])
    a2 = activity(rv2, BOT, [t(r(rv2), f"{IVG}message", '"enrich"'), t(r(rv2), f"{IVG}source", '"{\\"job\\":\\"nightly\\"}"')])
    a3 = activity(rv3, ALICE, [t(r(rv3), f"{IVG}message", '"cleanup"')])
    # a node or relationship created with a label, property or qualifier is generated and influenced by that revision
    l1 = links(rv1, generated=[N1, N2, REL12], influenced=[N1, REL12])
    l2 = links(rv2, generated=[N3, REL23], influenced=[N1, REL12])
    l3 = links(rv3, invalidated=[REL12])
    if only_nodes is None:
        lines, nrev, ents = a1 + l1 + a2 + l2 + a3 + l3 + AGENTS, 3, 5
    elif only_nodes == "n3":
        # n3 itself and the relationship incident to it, in the one revision that made them
        lines, nrev, ents = a2 + links(rv2, generated=[N3, REL23]) + [AGENTS[2], AGENTS[3]], 1, 2
    elif only_nodes == "n1":
        # n1 and n1 -KNOWS-> n2; n2 -KNOWS-> n3 is not incident to n1
        lines = (
            a1 + links(rv1, generated=[N1, REL12], influenced=[N1, REL12])
            + a2 + links(rv2, influenced=[N1, REL12])
            + a3 + l3 + AGENTS
        )
        nrev, ents = 3, 2
    else:
        raise AssertionError(only_nodes)
    return "\n".join(sorted(set(lines))) + "\n", nrev, ents


def read(path) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


# --------------------------------------------------------------------------- #
# snapshots (FR-010)
# --------------------------------------------------------------------------- #


def walk_global(o, gname: str, subs: Tuple = ()):
    d = int(o.isDefined(gname, *subs))
    if d in (1, 11):
        yield subs, bytes(o.getBytes(gname, *subs) or b"")
    if d >= 10:
        for sub, _ in o.iterator(gname, *subs).items():
            yield from walk_global(o, gname, subs + (sub,))


def snapshot(eng) -> Dict[str, object]:
    snap: Dict[str, object] = {"^IVG.Ledger": dict(walk_global(eng._iris_obj(), "^IVG.Ledger"))}
    for table in ("ledger_revisions", "ledger_stats", "nodes", "rdf_edges", "rdf_labels", "rdf_props"):
        cur = eng.conn.cursor()
        try:
            cur.execute(f"SELECT * FROM Graph_KG.{table}")
            snap[table] = sorted(tuple("" if v is None else str(v) for v in row) for row in cur.fetchall())
        finally:
            cur.close()
    return snap


# --------------------------------------------------------------------------- #
# tests
# --------------------------------------------------------------------------- #


class TestExportProv:
    def test_range_from_the_first_commit_exports_the_hand_written_triples(self, eng, tmp_path):
        revs = build_history(eng)
        out = tmp_path / "prov.nt"
        summary = eng.ledger.export_prov(str(out), since=revs[0].revision_id)
        text, nrev, ents = expected(revs)
        assert read(out) == text
        assert (summary.revisions, summary.entities, summary.triples) == (nrev, ents, len(text.splitlines()))

    def test_the_whole_history_also_holds_the_genesis_revision(self, eng, tmp_path):
        revs = build_history(eng)
        out = tmp_path / "all.nt"
        summary = eng.ledger.export_prov(str(out))
        text, _, _ = expected(revs)
        lines = read(out).splitlines()
        assert summary.revisions == 4
        # the three commits' lines are all there, and the genesis adds activity lines but no entity of the graph
        assert set(text.splitlines()) <= set(lines)
        genesis = [ln for ln in lines if ln.startswith("<urn:ivg:revision:") and f"<{IVG}kind> \"genesis\"" in ln]
        assert len(genesis) == 1
        genesis_iri = genesis[0].split(">", 1)[0] + ">"
        assert not [ln for ln in lines if ln.endswith(f" {genesis_iri} .") and "wasGeneratedBy" in ln]

    def test_until_bounds_the_range_inclusively(self, eng, tmp_path):
        revs = build_history(eng)
        out = tmp_path / "range.nt"
        summary = eng.ledger.export_prov(str(out), since=revs[1].revision_id, until=revs[1].revision_id)
        got = read(out)
        assert summary.revisions == 1 and revs[1].revision_id in got
        assert revs[0].revision_id not in got and revs[2].revision_id not in got
        # the qualifier change names n1 -KNOWS-> n2 although its create_rel is before the range
        assert f"<{REL12}> <{PROV}wasInfluencedBy> <urn:ivg:revision:{revs[1].revision_id}> ." in got.splitlines()

    def test_scoping_by_a_node_keeps_the_right_revisions_only(self, eng, tmp_path):
        revs = build_history(eng)
        for node in ("n3", "n1"):
            out = tmp_path / f"{node}.nt"
            summary = eng.ledger.export_prov(str(out), nodes=node, since=revs[0].revision_id)
            text, nrev, ents = expected(revs, only_nodes=node)
            assert read(out) == text, node
            assert (summary.revisions, summary.entities) == (nrev, ents), node

    def test_a_list_of_nodes_and_one_id_agree(self, eng, tmp_path):
        revs = build_history(eng)
        one, two = tmp_path / "one.nt", tmp_path / "two.nt"
        eng.ledger.export_prov(str(one), nodes="n3", since=revs[0].revision_id)
        eng.ledger.export_prov(str(two), nodes=["n3"], since=revs[0].revision_id)
        assert read(one) == read(two)

    def test_no_value_label_or_connection_user_is_exported(self, eng, tmp_path):
        revs = build_history(eng)
        out = tmp_path / "prov.nt"
        eng.ledger.export_prov(str(out), since=revs[0].revision_id)
        got = read(out)
        for needle in ("Zoë", "Person", "lead", "2020", "weight", "_SYSTEM", "role", "since"):
            assert needle not in got, needle

    def test_turtle_holds_the_same_triples(self, eng, tmp_path):
        rdflib = pytest.importorskip("rdflib")
        revs = build_history(eng)
        nt, ttl = tmp_path / "p.nt", tmp_path / "p.ttl"
        eng.ledger.export_prov(str(nt), since=revs[0].revision_id)
        eng.ledger.export_prov(str(ttl), since=revs[0].revision_id, format="turtle")
        assert set(rdflib.Graph().parse(str(nt), format="nt")) == set(rdflib.Graph().parse(str(ttl), format="turtle"))

    def test_bad_ranges_raise_before_writing(self, eng, tmp_path):
        revs = build_history(eng)
        out = tmp_path / "never.nt"
        with pytest.raises(ValueError, match="since"):
            eng.ledger.export_prov(str(out), since="0" * 32)
        with pytest.raises(ValueError, match="until"):
            eng.ledger.export_prov(str(out), until="f" * 32)
        with pytest.raises(ValueError, match="since"):
            eng.ledger.export_prov(str(out), since=revs[2].revision_id, until=revs[0].revision_id)
        assert not out.exists()

    def test_the_export_only_reads(self, eng, tmp_path):
        revs = build_history(eng)
        before = snapshot(eng)
        assert before["ledger_revisions"] and before["^IVG.Ledger"], "the snapshot cannot see the ledger"
        eng.ledger.export_prov(str(tmp_path / "a.nt"))
        eng.ledger.export_prov(str(tmp_path / "b.nt"), nodes=["n1", "n3"], since=revs[1].revision_id)
        if _has_rdflib():
            eng.ledger.export_prov(str(tmp_path / "c.ttl"), format="turtle")
        assert snapshot(eng) == before


def _has_rdflib() -> bool:
    try:
        import rdflib  # noqa: F401
    except ImportError:
        return False
    return True
