"""Spec 266 US4: a redaction (spec 256) of typed records leaves nothing of their kinds (contracts/ledger-format.md,
"Tombstones").

A tenant's typed records (an integer, a list, a string a 4.8.0 reader takes for a boolean, a typed qualifier and a
removal recorded from a null set) are erased and redacted. Each tombstone, read from ``^IVG.Ledger("rec")`` itself,
keeps only the flags a 4.8.0 record has: no ``pt=``, no ``nt=``, no ``rv=2``. Its digest is the one the record had, so
4.9.0's verify and verify_chain pass, and so does the released 4.8.0 wheel's verify, run as a client in a child
interpreter (tests/e2e/helpers/legacy_480.py). No float is committed: 4.8.0's verify reads a stored 0.5 as '.5'
(typed266_us4.WHY "L-480-verify"), which is not this test's subject.

    IVG_NS_IVG470U4=IVG470U4 IVG_VENV480=... pytest tests/e2e/test_266_us4_redact_e2e.py
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.record_types import VERSION_FLAG
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.e2e.helpers import legacy_480

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

TENANT = "v266u4x"
A, B = TENANT + "|a", TENANT + "|b"
REL = "T266X"

_VERIFY_480 = """
import iris
from iris_vector_graph import IRISGraphEngine
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
rep = IRISGraphEngine(conn, embedding_dimension=768).ledger.verify()
conn.close()
print(json.dumps({"ok": bool(rep.ok), "report": str(rep)[:4000]}))
"""


@pytest.fixture(scope="module")
def world():
    w = u4.World(TENANT)
    yield w
    w.close()


def _flags(rec_bytes):
    """(first element, flags) of a stored record: a record holds its flags in element 8 (Graph.KG.Ledger), a
    tombstone in element 3 ($LB("redacted", digest, flags, op, entityKind), Graph.KG.LedgerRedact)."""
    import iris

    lst = iris.IRISList(rec_bytes)
    first = lst.get(1)
    return first, str(lst.get(3 if first == "redacted" else 8) or "")


@pytest.fixture()
def redacted(world):
    """The tenant committed typed, erased and redacted: ``(world, [(seq, ordinal, flags before)])``."""
    w = world
    w.reset()
    r1 = w.commit(lambda c: (c.create_node(A, ["T266"], {"age": 30, "tags": [1, 2], "flag": "true"}),
                             c.create_node(B, ["T266"]),
                             c.create_relationship(A, REL, B, {"w": 1, "code": "1"})))
    r2 = w.commit(lambda c: c.set_property(A, "age", None))
    typed = []
    for rev in (r1, r2):
        for m in w.ledger.get_revision(rev.revision.revision_id).records:
            first, flags = _flags(w.native.getBytes("^IVG.Ledger", "rec", m.seq, m.ordinal))
            if VERSION_FLAG in flags.split(","):
                typed.append((m.seq, m.ordinal, flags))
    assert len(typed) >= 6, typed  # every value op of both revisions is a typed record
    w.engine.delete_nodes_by_prefix(TENANT + "|")
    w.ledger.redact(None, prefix=TENANT)
    yield w, typed


def test_a_tombstone_of_a_typed_record_keeps_no_kind(redacted):
    w, typed = redacted
    wrong = []
    for seq, ordinal, before in typed:
        first, flags = _flags(w.native.getBytes("^IVG.Ledger", "rec", seq, ordinal))
        if first != "redacted":
            wrong.append(f"{seq}:{ordinal} is not a tombstone ({first!r})")
            continue
        kept = [f for f in flags.split(",") if f]
        if any(f == VERSION_FLAG or f.startswith(("pt=", "nt=")) for f in kept):
            wrong.append(f"{seq}:{ordinal} tombstone flags {flags!r} (record had {before!r})")
        untyped = [f for f in before.split(",") if f and f != VERSION_FLAG and not f.startswith(("pt=", "nt="))]
        if kept != untyped:
            wrong.append(f"{seq}:{ordinal} tombstone flags {kept}, want the record's other flags {untyped}")
    assert not wrong, "\n".join(wrong)


def test_4_9_0_verifies_after_the_redaction(redacted):
    w, _ = redacted
    report = w.ledger.verify()
    assert report.ok, report
    chain = w.ledger.verify_chain()
    assert chain.intact, chain


def test_4_8_0_verifies_after_the_redaction(redacted):
    got = legacy_480._run(_VERIFY_480, {"ns": u4.NS, "port": legacy_480.PORT})
    assert got["ok"], got["report"]
