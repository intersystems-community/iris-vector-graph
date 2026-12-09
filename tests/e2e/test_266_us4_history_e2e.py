"""Spec 266 T050, US4 scenarios 3-5: one chain committed by the released 4.7.2 and 4.8.0 wheels and by 4.9.0.

The namespace is made anew. The 4.7.2 wheel sets it up, enables the ledger and commits c1; the 4.8.0 wheel sets it up
again (its classes, which seal the 4.7.2 ledger at its first commit), commits c2 and exports c2; this checkout's
``initialize_schema()`` turns typed storage on and commits c3, typed; the 4.8.0 wheel, as a client only, commits c4
untyped on 4.9.0's classes; this checkout commits c5. Each wheel runs in a child interpreter of its own venv
(tests/e2e/helpers/legacy_480.py), so it imports the wheel and never this checkout.

* Scenario 3: 4.9.0 and 4.8.0 both verify the chain, and the records 4.8.0 and 4.7.2 wrote hash as they did before
  4.9.0 touched the namespace.
* Scenario 4: two 4.9.0 exports of the head are byte-identical, and 4.9.0's export of c2 is the bytes 4.8.0 exported.
* Scenario 5: a diff and a reconstruction across the versions give each value the kind its record carries; an untyped
  record's value has none and is the text it holds.

    IVG_NS_IVG470U4H=IVG470U4H IVG_VENV480=... IVG_VENV472=... pytest tests/e2e/test_266_us4_history_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.e2e.helpers import legacy_480

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4H")]

NS = os.environ.get("IVG_NS_IVG470U4H", "")
KNOWN_PATH = Path(__file__).with_name("typed266_us4_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US4_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

P = "h266_"
R = "T266H"

#: The child's steps over one connection: setup, enable, commits (each op a Changeset method and its arguments),
#: verify, export, and the canonical text of every record of the revisions it committed.
_CHILD = """
import iris
from iris_vector_graph import IRISGraphEngine
from iris_vector_graph.ledger import Changeset
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
native = iris.createIRIS(conn)
eng = IRISGraphEngine(conn, embedding_dimension=768)
out = {"revs": [], "canon": {}}
for step in payload["steps"]:
    do = step["do"]
    if do == "init":
        eng.initialize_schema()
    elif do == "enable":
        eng.ledger.enable()
    elif do == "commit":
        cs = Changeset(actor=step["actor"], actor_type="human")
        for op in step["ops"]:
            getattr(cs, op[0])(*op[1:])
        out["revs"].append(eng.ledger.commit(cs).revision.revision_id)
    elif do == "verify":
        rep = eng.ledger.verify()
        out["verify_ok"] = bool(rep.ok)
        out["verify"] = str(rep)[:4000]
    elif do == "export":
        eng.ledger.export_reconstruction(step["rev"], step["path"])
    elif do == "canon":
        for rev in out["revs"]:
            for m in eng.ledger.get_revision(rev).records:
                out["canon"][f"{m.seq}:{m.ordinal}"] = str(native.classMethodValue(
                    "Graph.KG.Ledger", "CanonicalRecord", m.seq, m.ordinal))
conn.close()
print(json.dumps(out))
"""


def _child(version, steps):
    return legacy_480._run(_CHILD, {"ns": NS, "port": legacy_480.PORT, "steps": steps}, version=version)


def _canon(native, keys):
    return {k: str(native.classMethodValue("Graph.KG.Ledger", "CanonicalRecord", *map(int, k.split(":"))))
            for k in keys}


C1 = [["create_node", P + "a", ["Thing"], {"age": "30", "ok": "true", "name": "Ada"}],
      ["create_node", P + "b", ["Thing"]],
      ["create_relationship", P + "a", R, P + "b", {"w": "1", "since": "2020"}]]
C2 = [["set_property", P + "a", "name", "Grace"], ["set_qualifier", [P + "a", R, P + "b"], "since", "2021"]]
C4 = [["set_property", P + "a", "note", "true"], ["set_property", P + "a", "age", "31"]]


class _ChainNotBuilt(AssertionError):
    """The chain could not be committed: each test fails with the reason in its body, where its known-failure mark
    (applied per test, at call time) covers it; a setup error would be no cell's answer."""


@pytest.fixture(scope="module")
def _built(tmp_path_factory):
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    files = tmp_path_factory.mktemp("us4history")
    ns262.recreate(NS)
    try:
        try:
            got = _build(files)
        except Exception as exc:  # noqa: BLE001 - kept and raised by each test that needs the chain
            got = exc
        yield got
        if not isinstance(got, Exception):
            got["w"].conn.close()
    finally:
        make_scratch_namespace.drop(NS)


class _NotBuilt:
    """Stands for the chain when it could not be built: any read of it fails the test, in the test's body."""

    def __init__(self, exc: Exception):
        self.exc = exc

    def __getitem__(self, key):
        raise _ChainNotBuilt(f"the chain was not built: {type(self.exc).__name__}: {self.exc}") from self.exc


@pytest.fixture()
def history(_built):
    return _NotBuilt(_built) if isinstance(_built, Exception) else _built


def _build(files):
    from iris_vector_graph.ledger import Changeset

    if True:
        old = _child("4.7.2", [{"do": "init"}, {"do": "enable"}, {"do": "commit", "actor": "user:v472", "ops": C1}])
        export_480 = files / "c2-480.ndjson"
        mid = _child("4.8.0", [{"do": "init"}, {"do": "commit", "actor": "user:v480", "ops": C2}])
        c1, c2 = old["revs"][0], mid["revs"][0]
        _child("4.8.0", [{"do": "export", "rev": c2, "path": str(export_480)}])
        w = u4.World(P, ns=NS)
        canon_before = _canon(w.native, _records(w, c1) + _records(w, c2))
        w.engine.initialize_schema()
        c3 = w.ledger.commit(Changeset(actor="user:v490", actor_type="human")
                             .set_property(P + "a", "age", 30).set_property(P + "a", "ok", True)
                             .set_property(P + "a", "ratio", 0.5).set_property(P + "a", "tags", [1, 2])
                             .set_qualifier((P + "a", R, P + "b"), "w", 1)).revision.revision_id
        c4 = _child("4.8.0", [{"do": "commit", "actor": "user:v480", "ops": C4}])["revs"][0]
        c5 = w.ledger.commit(Changeset(actor="user:v490", actor_type="human")
                             .set_property(P + "a", "age", "30").set_qualifier((P + "a", R, P + "b"), "w", "1")
                             ).revision.revision_id
        return {"w": w, "revs": {"c1": c1, "c2": c2, "c3": c3, "c4": c4, "c5": c5}, "canon_before": canon_before,
                "export_480": export_480, "files": files}


def _records(w, rev):
    return [f"{m.seq}:{m.ordinal}" for m in w.ledger.get_revision(rev).records]


@pytest.fixture(autouse=True)
def _known_failure(request):
    u4.mark_known(request, KNOWN)


def test_s3_4_9_0_verifies_the_mixed_chain(history):
    w = history["w"]
    report = w.ledger.verify()
    assert report.ok, report
    chain = w.ledger.verify_chain()
    assert chain.intact, chain


def test_s3_4_8_0_verifies_the_mixed_chain(history):
    assert history["revs"]["c5"]
    got = _child("4.8.0", [{"do": "verify"}])
    assert got["verify_ok"], got["verify"]


def test_s3_the_older_records_hash_as_they_did(history):
    w = history["w"]
    before = history["canon_before"]
    assert _canon(w.native, list(before)) == before


def test_s3_the_4_8_0_client_records_untyped_on_4_9_0_classes(history):
    w = history["w"]
    recs = w.ledger.get_revision(history["revs"]["c4"]).records
    assert [(m.attr, m.new, m.version) for m in recs] == [("note", "true", 1), ("age", "31", 1)]


def test_s4_two_exports_of_the_head_are_byte_identical(history):
    w, files = history["w"], history["files"]
    a, b = files / "head-a.ndjson", files / "head-b.ndjson"
    head = history["revs"]["c5"]
    w.ledger.export_reconstruction(head, str(a))
    w.ledger.export_reconstruction(head, str(b))
    assert a.read_bytes() == b.read_bytes()


def test_s4_the_export_of_a_4_8_0_revision_is_the_bytes_4_8_0_wrote(history):
    w, files = history["w"], history["files"]
    mine = files / "c2-490.ndjson"
    w.ledger.export_reconstruction(history["revs"]["c2"], str(mine))
    assert mine.read_bytes() == history["export_480"].read_bytes()


def test_s5_a_diff_across_versions_keeps_each_recorded_kind(history):
    w, revs = history["w"], history["revs"]
    entries = {e.attr: e for e in w.ledger.diff(revs["c1"], revs["c3"]).entries if e.entity_id == P + "a"}
    # the before side is the prior of c3's typed record: 4.9.0 read 4.7.2's text "30" as a string (pt=string, the
    # contract's own example), so the entry is a kind change
    assert (entries["prop:age"].before, entries["prop:age"].before_kind) == ("30", "string")
    assert (entries["prop:age"].after, entries["prop:age"].after_kind) == ("30", "integer")
    # 4.7.2's unmarked 'true' already reads as True (FR-014), so c3's True over it is a no-op (FR-021): no entry
    assert "prop:ok" not in entries
    assert (entries["prop:ratio"].after, entries["prop:ratio"].after_kind) == ("0.5", "float")
    assert (entries["prop:tags"].after, entries["prop:tags"].after_kind) == ("[1,2]", "list")
    # c4 is the 4.8.0 client's untyped record: it carries no kind for either side, and a diff reads its range's
    # records only, so the integer c3 wrote is not this entry's before kind
    later = {e.attr: e for e in w.ledger.diff(revs["c3"], revs["c4"]).entries if e.entity_id == P + "a"}
    assert (later["prop:age"].before, later["prop:age"].before_kind, later["prop:age"].after,
            later["prop:age"].after_kind) == ("30", None, "31", None)


def test_s5_a_reconstruction_holds_untyped_text_as_it_is(history):
    w, revs = history["w"], history["revs"]
    props = w.ledger.reconstruct(revs["c4"]).nodes[P + "a"].props
    assert (props["note"], getattr(props["note"], "kind", None)) == ("true", None)
    assert (props["age"], getattr(props["age"], "kind", None)) == ("31", None)
    assert (props["ok"], getattr(props["ok"], "kind", None)) == ("true", None)  # c3's True over it was a no-op
    assert (props["ratio"], props["ratio"].kind) == ("0.5", "float")
