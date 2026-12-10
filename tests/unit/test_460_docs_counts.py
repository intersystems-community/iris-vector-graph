"""4.6.0: a count the reader docs state about what setup creates is the count setup creates (4.6.0).

ADMIN_GUIDE said setup's 56 routines were "those 55" of the catalog's 107 (the catalog lists 108, the classes project
28, not 29, and IRIS makes 18 `*_Extent` procedures, one per table), and CHANGELOG said 55 routines twice after the
56th landed: each sentence was right when written and went stale with the next routine. Every count below is derived
here from setup's DDL, docs/inventory.json and the read-path rule (tests/helpers/setup_inventory.py,
iris_vector_graph._engine.legacy), never written down, so a doc that states another number fails until it says the
new one.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import pytest

from tests.helpers.setup_inventory import INVENTORY, inventory_tables, setup_routine_names

REPO = Path(__file__).resolve().parents[2]


@functools.lru_cache(maxsize=None)
def _counts() -> dict:
    from iris_vector_graph._engine.legacy import read_path_routines

    ddl = {n.lower() for n in setup_routine_names()}
    catalog = [n for e in INVENTORY["entries"] if e["kind"] in ("function", "procedure") and e["present"] == "setup"
               for n in e["names"]]
    extent = [n for n in catalog if n.endswith("_Extent")]
    ifind = [n for n in catalog if "ifind" in n.lower()]
    projected = [n for n in catalog if n.lower() not in ddl and n not in extent and n not in ifind]
    return {
        "routines": len(ddl),
        "tables": len(inventory_tables()),
        "catalog": len(catalog),
        "extent": len(extent),
        "ifind": len(ifind),
        "projected": len(projected),
        "cypherfn": sum(n.startswith("CypherFn_") for n in projected),
        "read_path": len(read_path_routines()),
    }


#: phrase (whitespace-normalised, one number captured) -> the count it states
PHRASES = {
    r"\b(\d+) routines\b": "routines",
    r"counts the (\d+) functions and procedures setup creates": "routines",
    r"as the inventory does: those (\d+);": "routines",
    r"\b(\d+) tables, \d+ routines": "tables",
    r"`INFORMATION_SCHEMA\.ROUTINES` lists (\d+) in the IVG Schema": "catalog",
    r"(\d+) that IVG's classes project": "projected",
    r"each of its (\d+) procedures answers": "projected",
    r"the (\d+) `CypherFn_\*`": "cypherfn",
    r"(\d+) that IRIS makes for the two iFind indexes": "ifind",
    r"(\d+) `\*_Extent` procedures": "extent",
    r"the (\d+) functions that read nothing outside": "read_path",
}


def _docs() -> dict:
    """The docs a 4.6.0 reader meets: README, the top-level docs, docs/setup, the 4.6.0 migration guide and the
    CHANGELOG's 4.6.0 section (older sections and migration guides state their own releases' counts)."""
    paths = [REPO / "README.md", *sorted((REPO / "docs").glob("*.md")), *sorted((REPO / "docs" / "setup").glob("*.md")),
             REPO / "docs" / "migration" / "v4.6.0.md"]
    out = {str(p.relative_to(REPO)): p.read_text() for p in paths}
    changelog = (REPO / "CHANGELOG.md").read_text()
    out["CHANGELOG.md (v4.6.0)"] = changelog[changelog.index("### v4.6.0"):changelog.index("### v4.5.1")]
    return out


def _stated() -> list:
    found = []
    for doc, text in _docs().items():
        flat = re.sub(r"\s+", " ", text)
        for phrase, what in PHRASES.items():
            for m in re.finditer(phrase, flat):
                found.append((doc, what, int(m.group(1)), flat[max(0, m.start() - 40):m.end() + 20]))
    return found


def test_the_counts_are_derived_not_written_down():
    c = _counts()
    # the parts add up to the catalog, and one *_Extent procedure per table
    assert c["routines"] + c["projected"] + c["ifind"] + c["extent"] == c["catalog"], c
    assert c["extent"] == c["tables"], c


def test_the_docs_state_counts_this_test_reads():
    # a phrase list that matches nothing would check nothing
    assert {w for _, w, _, _ in _stated()} >= {"routines", "tables", "catalog", "projected", "extent"}


#: Routines a release after 4.6.0 added, by count: the CHANGELOG's 4.6.0 section states 4.6.0's counts, and the
#: current docs the current ones. 4.6.4: Txn_Begin, Txn_End and Txn_Undo (Graph.KG.SqlProcs). 4.7.0: Prop_Set, and
#: the function CY_LIST_KINDS (row 21), a routine setup creates that reads nothing outside the caller's privileges.
#: 4.9.0 (spec 266): 19 typed routines, the 15 CY_*_T and CY_*_ID functions on the read path (each checks the caller's
#: privileges before it reads a marker; CY_PJSON_T is US1's, CY_RPJSON_T US2's) and Prop_SetT, which reads the row it
#: updates; US2's walks CY_VLP_PATHS_T and CY_VLP_CHAIN_T, on the read path the same way; US1's CY_MARK_PROP_T, the
#: node writers' value expression; and US4's CY_TYPED_AT and CY_RPROP_AT, the as-of readers, which read only their
#: arguments. Spec 266's SET from an expression: CY_TMARK_X, CY_TARITH_X, CY_TLIST_X, CY_PVAL_X, CY_PLETTER_X,
#: CY_QSET_X and CY_QWRITES_X (Graph.KG.Cypher.TypedSet), which answer from their arguments alone. B4:
#: Kill_Stale_Markers and Set_Markers (Graph.KG.SqlProcs), BulkLoader's markers over SQL.
ADDED_SINCE_460 = {"projected": 6, "catalog": 39, "routines": 33, "read_path": 32}


@pytest.mark.parametrize("doc, what, number, context", _stated(), ids=lambda v: v if isinstance(v, str) else None)
def test_a_stated_count_is_the_count(doc, what, number, context):
    expected = _counts()[what] - (ADDED_SINCE_460.get(what, 0) if doc == "CHANGELOG.md (v4.6.0)" else 0)
    assert number == expected, f"{doc} says {number} for {what}, setup has {expected}: …{context}…"
