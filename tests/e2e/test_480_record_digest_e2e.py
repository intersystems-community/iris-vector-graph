"""4.8.0 (spec 265 FR-009, story 1): the record digests a live ledger stores, recomputed from ``docs/ledger-state-root.md``.

Needs the scratch namespace named by ``IVG_NAMESPACE`` (made by ``scripts/dev/make_scratch_namespace.py``, with this
checkout's classes deployed) on the enterprise container. The expected text and digest of each record come from
``tests/oracle/ledger_state_root.py`` (``hashlib`` only, written from the note's "The record digest" section), applied
to the record as a SQL reader sees it: the ``ledger_records`` view, with the graph recovered by the note's rule (NULL is
JSON null, the empty string is the NUL character a genesis keeps). They are compared with what the server stored: the
canonical text ``Graph.KG.Ledger.CanonicalRecord`` writes and the digest in ``^IVG.Ledger("rd")`` that the chain used.

Three kinds of record the note has to cover are checked by name, so a history that did not make them cannot pass:
a record with every field (a qualifier changed in a named graph on a statement the commit assigned an id), a record
with a non-ASCII id (and every character the escaping rule treats differently), and a genesis record of a statement in
the default graph.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.oracle import ledger_state_root as oracle

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

G = "g472rd"

# every character the escaping rule treats on its own: non-ASCII (two, three and four UTF-8 bytes), a quote, a backslash,
# a slash, the five short escapes, control characters whose hex digits are letters (a, b, f), DEL, a no-break space and a
# line separator (written as themselves), and the characters HTML escapes
IDS = [
    "v472Zoë",
    "v472日本",
    "v472\U0001f600",
    'v472q"uote',
    "v472back\\slash",
    "v472sl/ash",
    "v472tab\there",
    "v472nl\nx",
    "v472cr\rx",
    "v472bs\bx",
    "v472ff\fx",
    "v472vt\x0bx",
    "v472sub\x1ax",
    "v472us\x1fx",
    "v472del\x7fx",
    "v472nbsp\xa0x",
    "v472ls x",
    "v472lt<>&'",
]


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _view_records(w):
    """Every record as a SQL reader holds it: the ``ledger_records`` view, the graph recovered by the note's rule."""
    rows = w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1000000, 1, 100000)")
    out = []
    for r in sorted(rows, key=lambda r: (int(r[0]), int(r[1]))):
        seq, ordinal, op, kind, eid, attr, prior, prior_null, new, new_null, graph, flags = r[:12]
        out.append(
            {
                "attr": attr or "",
                "entity_id": eid,
                "entity_kind": kind,
                "flags": [f for f in (flags or "").split(",") if f],
                "graph": oracle.graph_of_view(graph),
                "new": None if int(new_null or 0) else (new or ""),
                "op": op,
                "ordinal": int(ordinal),
                "prior": None if int(prior_null or 0) else (prior or ""),
                "seq": int(seq),
            }
        )
    return out


def _server_text(w, rec):
    return w.native.classMethodValue("Graph.KG.Ledger", "CanonicalRecord", rec["seq"], rec["ordinal"])


def _stored_digest(w, rec):
    return w.native.get("^IVG.Ledger", "rd", rec["seq"], rec["ordinal"])


def _history(w):
    """A graph that exists before the ledger (nodes, and statements in the default graph, whose genesis records carry the
    NUL), the genesis, then commits that make the rest of the cases. Returns nothing: the ledger is the result."""
    eng = w.engine
    s = w.schema
    for n in ("v472rd_a", "v472rd_b", "v472Zoë日"):
        eng.create_node(n)
    # the second row at ekey 1 outside multigraph mode, as a release before 4.9.0 let in (4.9.0 item 11 refuses it)
    w.legacy_edges(
        [("v472rd_a", "KNOWS", o, json.dumps(q), "", ekey)
         for ekey, (o, q) in enumerate((("v472rd_b", {"w": "1"}), ("v472Zoë日", {"since": "2020"})))]
    )
    led = eng.ledger
    led.enable()
    # non-ASCII and escaped ids, labels and values
    cs = Changeset(actor="user:ada", actor_type="human")
    for i in IDS:
        cs.create_node(i, ["Étiquette"], {"clé": "valeur ü \t\"\\"})
    led.commit(cs)
    # a relationship in a named graph that the ledger does not know (written to the tables directly), then an upsert that
    # changes its qualifier: the commit assigns the statement an id, and the record has every field
    eng.create_node("v472rd_x", graph=G)
    eng.create_node("v472rd_y", graph=G)
    w.sql(
        f"INSERT INTO {s}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, ?)",
        ["v472rd_x", "LIKES", "v472rd_y", json.dumps({"w": "1"}), G, 0],
    )
    w.conn.commit()
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.upsert_relationship("v472rd_x", "LIKES", "v472rd_y", {"w": "2"}, graph=G)
    led.commit(cs)


def test_1_the_text_and_digest_of_every_stored_record_are_the_ones_the_note_gives(w):
    _history(w)
    records = _view_records(w)
    assert len(records) > 40
    for rec in records:
        assert oracle.canonical_json(rec) == _server_text(w, rec), rec
        assert oracle.record_digest(rec) == _stored_digest(w, rec), rec


def test_2_the_three_kinds_of_record_the_note_covers_are_among_them(w):
    _history(w)
    records = _view_records(w)
    every_field = [
        r
        for r in records
        if r["op"] == "set_qual" and r["attr"] and r["prior"] is not None and r["new"] is not None
        and r["graph"] == G and r["flags"]
    ]
    # Spec 266: the changeset's "2" is a string that spells a number, so it is recorded typed, and the prior the typed
    # apply read is the stored leaf "1" (a 4.8.0 reader takes it for an integer). Contracts/ledger-format.md; repinned
    # by Tom 2026-12-09.
    assert [(r["attr"], r["prior"], r["new"], r["flags"]) for r in every_field] == [
        ("w", "1", "2", ["assigned_stmt", "pt=integer", "nt=string", "rv=2"])]
    non_ascii = [r for r in records if r["entity_id"] in IDS and r["op"] == "create_node"]
    assert sorted(r["entity_id"] for r in non_ascii) == sorted(IDS)
    nul_graph = [r for r in records if r["graph"] == "\x00"]
    # Spec 266 FR-019 (contracts/ledger-format.md, "Genesis and adoption"): a typed genesis records a qualifier leaf
    # with flags genesis,pt=null,nt=<kind>,rv=2; the existence record keeps the bare genesis flag.
    def _genesis_flags(flags):
        return flags == ["genesis"] or (len(flags) == 4 and flags[0] == "genesis" and flags[1] == "pt=null"
                                        and flags[2].startswith("nt=") and flags[3] == "rv=2")

    assert nul_graph and all(_genesis_flags(r["flags"]) and r["entity_kind"] == "rel" for r in nul_graph)
    assert any(r["flags"] == ["genesis"] for r in nul_graph)
    # a genesis record of a node in the default graph has no graph; the SQL view says NULL, not the empty string
    assert any(r["graph"] is None and r["flags"] == ["genesis"] and r["entity_kind"] == "node" for r in records)
    # the server writes the NUL as the six characters \u0000
    assert '"graph":"\\u0000"' in _server_text(w, nul_graph[0])
    # and the digest of a record whose NUL was read as null is not the stored one
    other = dict(nul_graph[0], graph=None)
    assert oracle.record_digest(other) != _stored_digest(w, nul_graph[0])
