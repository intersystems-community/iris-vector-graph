"""Spec 266 FR-026 (T012): every SQL function, procedure and Graph.KG.* method 4.8.0 shipped keeps 4.8.0's body.

A 4.8.0 ``initialize_schema()`` reinstalls 4.8.0's classes and ``CREATE OR REPLACE``s its functions under every
shared name, and leaves names it does not know in place. So typed storage lives behind new names: a changed body
under an old name would answer one way until a 4.8.0 engine redeploys and another way after. FR-026 (2026-12-09) lets
typed behaviour change an existing name in place where that is simpler; each such name is in ``IN_PLACE_266`` with
the task that changed it, and no other name may change.

The 4.8.0 fingerprints are in ``tests/fixtures/bodies_480.json`` (``scripts/dev/gen_bodies_480.py`` from the tag).
Release-4.9.0 had already changed eight method bodies before spec 266 (item 11's adjacency triggers, the BM25
tokenizer, ``VerifyGraph``, a ledger delete); the file records their text at the commit spec 266 branched from, and
spec 266 may not change those further. After a rebase onto a newer release-4.9.0, regenerate with ``--base``.

The known answers below are copied from v4.8.0's own source (``git show v4.8.0:iris_vector_graph/schema.py`` and
``iris_src/src/Graph/KG/PropWrite.cls``), not from the generator.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "dev"))

import gen_bodies_480 as gen  # noqa: E402

DOC = json.loads(gen.OUT.read_text(encoding="utf-8"))
AT_480 = DOC["bodies_480"]
BEFORE_266 = DOC["changed_before_266"]

#: v4.8.0 schema.py, CY_TYPED's statement (one line in the source).
CY_TYPED_480 = (
    'CREATE OR REPLACE FUNCTION Graph_KG.CY_TYPED(v VARCHAR(32000)) RETURNS VARCHAR(32000) LANGUAGE OBJECTSCRIPT '
    '{ New t If v = "" { Quit v } If $Length(v) < 40 { Set t = $ASCII($LISTBUILD(v), 2) If (t = 8) || (t = 9) '
    '{ Quit $Char(1) _ "D" _ v } If (t > 3) && (t < 8) { Quit $Char(1) _ "N" _ v } } If $Extract(v) = $Char(1) '
    '{ Quit $Char(1) _ "S" _ v } Quit v }\n'
)
#: v4.8.0 schema.py, CY_VALUE_TYPE's statement.
CY_VALUE_TYPE_480 = (
    'CREATE OR REPLACE FUNCTION Graph_KG.CY_VALUE_TYPE(v VARCHAR(32000)) RETURNS VARCHAR(16) LANGUAGE OBJECTSCRIPT '
    '{ New t If v = "" { Quit "null" } Set t = $ASCII($LISTBUILD(v), 2) If (t > 3) && (t < 10) { Quit "number" } '
    'Quit "string" }\n'
)

CURRENT = gen.bodies(*gen.sources_in_tree(REPO))

#: 4.8.0 names spec 266 changes in place (FR-026, 2026-12-09), each with why.
IN_PLACE_266 = {
    "method:Graph.KG.TemporalIndex.WriteStores": "T037: stores each temporal edge attribute with its kind",
    "method:Graph.KG.TemporalIndex.RemoveTemporalRow": "T037: a removed temporal edge takes its attribute markers",
    "method:Graph.KG.TemporalIndex.EraseGraph": "T037: an erased graph takes its attribute markers",
    "method:Graph.KG.TemporalIndex.EraseAll": "T037: erasing every graph takes every attribute marker",
    "method:Graph.KG.TemporalIndex.PurgeBefore": "T037: a purged temporal edge takes its attribute markers",
    "method:Graph.KG.TemporalIndex.PurgeRawBefore": "T037: a purged temporal edge takes its attribute markers",
    "method:Graph.KG.TemporalIndex.GetEdgeAttrs": "T037: answers each attribute as the kind it was written as",
    "method:Graph.KG.TemporalWindow.Row": "T037: answers each attribute as the kind it was written as",
    "method:Graph.KG.GraphVerify.VerifyGraph": "US5 (FR-016): verify_graph() reports the type-marker drift kinds",
    "method:Graph.KG.GraphVerify.Checked": "US5 (FR-016): verify_graph() checks the two marker globals",
}


def test_known_480_bodies_are_in_the_file():
    assert AT_480["sql:CY_TYPED"] == [gen.fingerprint(CY_TYPED_480)]
    assert AT_480["sql:CY_VALUE_TYPE"] == [gen.fingerprint(CY_VALUE_TYPE_480)]


def test_the_file_covers_the_readers_and_writers_spec_266_twins():
    # contracts/storage.md "Every reader has a twin or an exemption" and the 4.8.0 writers spec 266 twins
    for name in ("sql:CY_TYPED", "sql:CY_PROPS_MAP", "sql:CY_REL_PROP", "sql:CY_JSON_TYPE", "sql:CY_RETYPE_MAP",
                 "sql:CY_SORT_KEY", "sql:CY_JCMP", "sql:CY_CMP", "sql:CY_VALUE_TYPE", "sql:CY_LIST_ELEM",
                 "sql:CY_JSON_LISTMAP", "sql:CY_TOSTRING", "sql:CY_REL_TOSTRING", "sql:CY_STR_SIZE", "sql:CY_ARITH",
                 "sql:CY_JSON_TYPED", "sql:CY_JSON_NUM", "sql:JSON_VALUE",
                 "method:Graph.KG.PropWrite.SetVal", "method:Graph.KG.Cypher.Props.Get",
                 "method:Graph.KG.CypherFn.IVGJSONSET", "method:Graph.KG.LedgerApply.SetProp",
                 "method:Graph.KG.LedgerApply.MergeQuals", "method:Graph.KG.LedgerApply.PersistQuals",
                 "method:Graph.KG.LedgerApply.OpCreateRel", "method:Graph.KG.LedgerApply.OpQual",
                 "method:Graph.KG.TemporalIndex.InsertEdge"):
        assert name in AT_480, name


def test_the_file_is_what_the_tag_ships():
    if not (gen.revision_available(gen.TAG) and gen.revision_available(DOC["base"])):
        pytest.skip(f"{gen.TAG} or the base commit is not in this clone; `git fetch --tags` to check the file")
    regenerated = gen.generate(DOC["base"])
    assert regenerated["bodies_480"] == AT_480
    assert regenerated["changed_before_266"] == BEFORE_266


def test_every_480_name_keeps_its_body():
    changed = {}
    for name, fps in AT_480.items():
        if name in IN_PLACE_266:
            continue
        now = CURRENT.get(name)
        allowed = BEFORE_266[name] if name in BEFORE_266 else fps
        if now != allowed:
            changed[name] = "removed" if now is None else "body changed"
    assert changed == {}, (
        "FR-026: these 4.8.0 names changed; put typed behaviour behind a new name (a 4.8.0 initialize_schema() "
        f"puts the 4.8.0 body back): {changed}"
    )


def test_each_name_changed_in_place_is_a_480_name_that_changed():
    for name in IN_PLACE_266:
        assert name in AT_480, name
        assert CURRENT.get(name) not in (None, BEFORE_266.get(name, AT_480[name])), f"{name} no longer differs"


def test_release_490_changes_before_266_are_listed_with_their_text():
    # each name release-4.9.0 changed is a 4.8.0 name, and its 4.9.0 text is recorded (no blanket exemption)
    assert set(BEFORE_266) <= set(AT_480)
    assert all(v for v in BEFORE_266.values()), "a 4.8.0 name was removed before spec 266"


def test_a_name_changed_in_place_is_a_480_name_that_still_exists():
    assert set(IN_PLACE_266) <= set(AT_480)
    assert all(CURRENT.get(name) for name in IN_PLACE_266), "a name changed in place was removed"
