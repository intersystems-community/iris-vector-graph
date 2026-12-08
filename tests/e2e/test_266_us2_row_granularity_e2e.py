"""Spec 266 T034: a relationship's marker covers its row. An older write to any one leaf unmarks every leaf of the row,
and they read by 4.8.0's rule (research.md R4, "Granularity"; the UPGRADE notes say so).

An older IVG writes a relationship through the SQL filer, as every 4.8.0 relationship write does (R4 live check 3),
so the "older write" here is the statement 4.8.0's ``create_edge(on_exists=...)`` and ``SET r.k`` send: an UPDATE of
the row's ``qualifiers`` with no staged marker. The ``AFTER UPDATE`` trigger kills the marker, whatever the bytes.
``create_edge(on_exists="skip")`` over the row runs no statement, so the row keeps its types.

The row: ``x = '0.95'`` and ``y = '1'`` (strings that 4.8.0 reads as numbers, marker S each) and ``z = 5``.

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_us2_row_granularity_e2e.py
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2
from tests.e2e.test_266_us2_e2e import assert_rows

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]

KNOWN_PATH = Path(__file__).with_name("typed266_us2_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US2_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

ROW = {"x": "0.95", "y": "1", "z": 5}
#: The statement an older IVG sends for each older write: z changed, or the row's own bytes again.
OLDER = {"one-leaf": {"x": "0.95", "y": "1", "z": 6}, "identical-bytes": ROW}


def _known(cid):
    task = KNOWN.get(f"gran-{cid}")
    return [pytest.mark.xfail(strict=True, raises=AssertionError, reason=u2.WHY[task])] if task else []


@pytest.fixture()
def row():
    import iris

    conn = u2.connect()
    eng = u2.engine(conn)
    tag = "t266g" + uuid.uuid4().hex[:8]
    a, b, rel = tag + "_a", tag + "_b", "T266G"
    for n in (a, b):
        eng.create_node(n, labels=["T266G"])
    assert eng.create_edge(a, rel, b, qualifiers=dict(ROW)) is True
    yield eng, iris.createIRIS(conn), a, rel, b
    conn.close()


def _older_write(eng, a, rel, b, quals):
    cur = eng.conn.cursor()
    try:
        cur.execute("UPDATE Graph_KG.rdf_edges SET qualifiers = ? WHERE s = ? AND p = ? AND o_id = ? "
                    "AND COALESCE(graph_id, '') = ''", [json.dumps(quals), a, rel, b])
        assert cur.rowcount == 1
    finally:
        cur.close()
    eng.conn.commit()


def _returned(eng, a, rel):
    return eng.execute_cypher(f"MATCH (s {{id: $a}})-[r:{rel}]->() RETURN r.x, r.y, r.z", {"a": a},
                              raise_on_error=True)["rows"]


@pytest.mark.parametrize("_c", [pytest.param(0, id="marked", marks=_known("marked"))])
def test_a_4_9_0_write_marks_the_strings(row, _c):
    eng, native, a, rel, b = row
    u2.assert_row(eng.conn, native, None, a, rel, b, ROW, where="create_edge")
    assert_rows(_returned(eng, a, rel), [["0.95", "1", 5]], "RETURN r.x, r.y, r.z")


@pytest.mark.parametrize("older", [pytest.param(k, id=f"unmarks-{k}", marks=_known(f"unmarks-{k}")) for k in OLDER])
def test_an_older_write_unmarks_the_whole_row(row, older):
    eng, native, a, rel, b = row
    assert u2.row_of(eng.conn, native, None, a, rel, b)[1] == [("x", "S"), ("y", "S")], "the row starts marked"
    _older_write(eng, a, rel, b, OLDER[older])
    leaves, marker = u2.row_of(eng.conn, native, None, a, rel, b)
    assert marker is None, f"after an older write the row keeps marker {marker}"
    assert leaves == {k: u2.expected_leaf(v) for k, v in OLDER[older].items()}


@pytest.mark.parametrize("older", [pytest.param(k, id=f"reads480-{k}", marks=_known(f"reads480-{k}")) for k in OLDER])
def test_the_unmarked_leaves_read_by_the_4_8_0_rule(row, older):
    """'0.95' reads as the float and '1' as the integer, as 4.8.0 reads them (R4 live check 4)."""
    eng, _native, a, rel, b = row
    _older_write(eng, a, rel, b, OLDER[older])
    assert_rows(_returned(eng, a, rel), [[0.95, 1, OLDER[older]["z"]]], "RETURN r.x, r.y, r.z")


@pytest.mark.parametrize("_c", [pytest.param(0, id="skip-keeps", marks=_known("skip-keeps"))])
def test_a_skip_runs_no_statement_and_the_row_keeps_its_types(row, _c):
    eng, native, a, rel, b = row
    assert eng.create_edge(a, rel, b, qualifiers={"z": 7}, on_exists="skip") is False
    u2.assert_row(eng.conn, native, None, a, rel, b, ROW, where="after on_exists='skip'")
