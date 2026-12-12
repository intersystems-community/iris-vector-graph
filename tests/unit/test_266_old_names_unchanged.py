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
import re
import subprocess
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
    "sql:CY_TYPED": "US3: a $DOUBLE's text runs to about 310 characters; the 40-character guard read a direct 1e300 "
                    "as a string (the type test reads any length, typed_kinds.LB_TYPE_OS)",
    "sql:CY_TOSTRING": "a 255+ byte string read as a number (4.8.0 bug)",
    "sql:CY_ARITH": "a 255+ byte string read as a number (4.8.0 bug)",
    "sql:CY_VALUE_TYPE": "a 255+ byte string read as a number (4.8.0 bug)",
    "sql:CY_LIST_KINDS": "gate: a typed collect()'s '' (\"\\u0000\") unwound as '\\x00'; its \"j\" is \"\" "
                         "(test_470_unwound_values_e2e, as 4.8.0 answered)",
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


#: The classes whose value reads are typed in place (spec.md FR-026 and Clarifications 2026-12-09): the native
#: executor's interpreter and its generator. Their method signatures stay 4.8.0's and they gain only private methods
#: (the tests below); tests/e2e/test_266_fr017_native_e2e.py runs the released 4.8.0 wheel's native queries against
#: them, which is what the exemption rests on.
EXEMPT_CLASSES = {
    "Graph.KG.Cypher.Exec": "FR-026 exemption, spec Clarifications 2026-12-09: typed native value reads in place",
    "Graph.KG.Cypher.Gen": "FR-026 exemption, spec Clarifications 2026-12-09: typed native value reads in place",
}


#: 4.8.0 names 4.9.0 deletes as a security fix, not a typed-storage change: Graph.KG.Snapshot's server-file and
#: global-export helpers took any path, ran $System.OBJ.Load and were callable with the graph_reader role; nothing in
#: IVG called them (tests/unit/test_490_snapshot_no_file_api.py).
REMOVED_490_SECURITY = {
    f"method:Graph.KG.Snapshot.{m}"
    for m in ("ExportGlobals", "ImportGlobals", "ReadFileChunk", "WriteFileChunk", "GetFileSize", "DeleteDir", "FileExists")
}



def _exempt(name: str) -> bool:
    if name in IN_PLACE_266:
        return True
    return name.startswith("method:") and name[len("method:"):].rsplit(".", 1)[0] in EXEMPT_CLASSES


def test_every_480_name_keeps_its_body():
    changed = {}
    for name, fps in AT_480.items():
        if _exempt(name) or name in REMOVED_490_SECURITY:
            continue
        now = CURRENT.get(name)
        allowed = BEFORE_266[name] if name in BEFORE_266 else fps
        if now != allowed:
            changed[name] = "removed" if now is None else "body changed"
    assert changed == {}, (
        "FR-026: these 4.8.0 names changed; put typed behaviour behind a new name (a 4.8.0 initialize_schema() "
        f"puts the 4.8.0 body back): {changed}"
    )


def test_the_security_removals_are_480_names_that_are_gone():
    assert REMOVED_490_SECURITY <= set(AT_480)
    assert not any(CURRENT.get(name) for name in REMOVED_490_SECURITY)


def test_each_name_changed_in_place_is_a_480_name_that_changed():
    for name in IN_PLACE_266:
        assert name in AT_480, name
        assert CURRENT.get(name) not in (None, BEFORE_266.get(name, AT_480[name])), f"{name} no longer differs"


def test_release_490_changes_before_266_are_listed_with_their_text():
    # each name release-4.9.0 changed is a 4.8.0 name, and its 4.9.0 text is recorded (no blanket exemption)
    assert set(BEFORE_266) <= set(AT_480)
    assert all(v for v in BEFORE_266.values()), "a 4.8.0 name was removed before spec 266"


def test_the_exemption_is_exactly_the_two_native_executor_classes():
    exempted = {n[len("method:"):].rsplit(".", 1)[0] for n in AT_480 if _exempt(n) and n not in IN_PLACE_266}
    assert exempted == set(EXEMPT_CLASSES)
    assert all("Clarifications 2026-12-09" in why for why in EXEMPT_CLASSES.values())


_SIGNATURE = re.compile(r"^ClassMethod (\w+)\((.*)$", re.M)


def _signatures(text: str) -> dict:
    return {m.group(1): m.group(2) for m in _SIGNATURE.finditer(text)}


@pytest.mark.parametrize("cls", sorted(EXEMPT_CLASSES))
def test_an_exempt_class_keeps_every_4_8_0_signature_and_adds_only_private_methods(cls):
    if not gen.revision_available(gen.TAG):
        pytest.skip(f"{gen.TAG} is not in this clone; `git fetch --tags` to check the signatures")
    rel = "iris_src/src/" + cls.replace(".", "/") + ".cls"
    then = _signatures(subprocess.run(["git", "show", f"{gen.TAG}:{rel}"], cwd=REPO, capture_output=True, text=True,
                                      check=True).stdout)
    now = _signatures((REPO / rel).read_text(encoding="utf-8"))
    assert {k: now.get(k) for k in then} == then, f"{cls}: a 4.8.0 method's signature changed or it was removed"
    added = {k: v for k, v in now.items() if k not in then}
    public = sorted(k for k, v in added.items() if "Private" not in v.rsplit("[", 1)[-1])
    assert public == [], f"{cls}: new methods must be [ Private ] (no new public entry point): {public}"


def test_a_name_changed_in_place_is_a_480_name_that_still_exists():
    assert set(IN_PLACE_266) <= set(AT_480)
    assert all(CURRENT.get(name) for name in IN_PLACE_266), "a name changed in place was removed"
