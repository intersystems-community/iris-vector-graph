"""4.8.0 review fixes: what Graph.KG.Ledger.cls does that the unit suite cannot run (the live cases are
tests/e2e/test_480_review_fixes_e2e.py). Source assertions pin the order and the entry points; they are not the proof.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG"


def _method(name: str) -> str:
    src = (SRC / "Ledger.cls").read_text(encoding="utf-8")
    m = re.search(rf"^(?:Class)?Method {re.escape(name)}\(.*?^\}}", src, re.S | re.M)
    assert m, f"{name} not found"
    return m.group(0)


def test_a_commit_names_no_kind_of_its_own_the_entry_point_decides_it():
    assert "..CommitAs(pPayload, pMetaJson, 0)" in _method("Commit")
    assert "..CommitAs(pPayload, pMetaJson, 1)" in _method("CommitAdoption")
    body = _method("CommitInTxn")
    # the kind the caller asked for must agree with the entry point's, and is checked before anything is locked or written
    assert 'Set tKind = $Select(pAdoption: "adoption", 1: "changeset")' in body
    assert body.index('"invalid_kind"') < body.index("Lock +^IVG.Ledger")
    assert 'Set tKind = ..MetaGet(tMeta, "kind"' not in body, "the caller's kind is never taken as the revision's"


def test_a_commit_sent_as_unshaped_is_refused_under_the_head_lock_when_a_shape_has_been_registered():
    body = _method("CommitInTxn")
    stale = body.index("rej_stale_head")
    shaped = body.index('"shapes_registered"')
    assert body.index("Lock +^IVG.Ledger") < stale < shaped < body.index("ApplyAll(")
    probe = _method("ShapesRegistered")
    assert "IvgShape" in probe and "rdf_labels" in probe
    assert "%SQLCODE < 0 Throw" in probe, "a probe that failed is not 'no shape'"


def test_the_label_the_server_probes_is_the_one_the_python_registry_writes():
    from iris_vector_graph.ledger.shapes import SHAPE_LABEL

    assert f'"{SHAPE_LABEL}"' in _method("ShapesRegistered")
