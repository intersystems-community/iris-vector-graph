"""Spec 265 story 7: nothing but the commit path, the redaction and the seal writes the history. No IRIS.

The ledger's history is three stores: the revision rows (`Graph_KG.ledger_revisions`), the records and their digests and
chain hashes (`^IVG.Ledger("rec"|"rd"|"chain", ...)`), and the pointers that name the head (`head`, `idBySeq`,
`revById`). These tests read the sources for every statement that writes one of them and pin the methods that do. A new
writer fails here until someone has decided it belongs, which is how "no public interface may edit, reorder or delete a
revision or a record" (FR-040) stays true after the next feature. tests/e2e/test_480_append_e2e.py attempts each write
through SQL, the object path and the Native API against a live ledger.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "iris_src" / "src"
PKG = ROOT / "iris_vector_graph"

_METHOD = re.compile(r"^(?:Class)?Method (\w+)\(", re.M)


def _code_lines(path: Path) -> List[Tuple[int, str, str]]:
    """(line number, enclosing method, text without comments) for every ObjectScript line of one class."""
    out: List[Tuple[int, str, str]] = []
    method = ""
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = _METHOD.match(raw)
        if m:
            method = m.group(1)
        text = raw.strip()
        if text.startswith("///") or text.startswith("//"):
            continue
        out.append((n, method, text))
    return out


def _writers(pattern: str) -> Set[Tuple[str, str]]:
    """{(class file, method)} whose code matches ``pattern``, over every class under iris_src/src."""
    rx = re.compile(pattern)
    found: Set[Tuple[str, str]] = set()
    for path in sorted(SRC.rglob("*.cls")):
        for _, method, text in _code_lines(path):
            if rx.search(text):
                found.add((path.name, method))
    return found


# --------------------------------------------------------------------------- #
# the records, their digests and the chain
# --------------------------------------------------------------------------- #


def test_only_the_commit_path_and_the_redaction_write_a_record():
    # Set ^IVG.Ledger("rec", seq, ordinal) = ...  (a record, or the tombstone that replaces it)
    assert _writers(r'(?:Set|Merge|Kill)\s+\^IVG\.Ledger\("rec"') == {
        ("Ledger.cls", "WriteRevision"),
        ("LedgerRedact.cls", "Tombstone"),
    }


def test_only_the_chain_class_writes_a_digest_or_a_chain_hash():
    got = _writers(r'(?:Set|Merge|Kill)\s+\^IVG\.Ledger\("(?:rd|chain|sealed)"')
    assert got == {("LedgerChain.cls", "ChainRevision"), ("LedgerChain.cls", "SealInLock")}, got


def test_a_digest_or_chain_hash_is_never_removed_by_any_class_but_the_admin_reset():
    assert _writers(r'Kill\s+\^IVG\.Ledger\("(?:rec|rd|chain|sealed|head|idBySeq|revById)"') == set()
    # the whole global: the one admin/test reset, which says so and which no Python module calls
    assert _writers(r"Kill\s+\^IVG\.Ledger\s*$") == {("Ledger.cls", "PurgeAll")}


def test_only_the_commit_path_moves_the_head_and_its_names():
    got = _writers(r'Set\s+\^IVG\.Ledger\("(?:head|idBySeq|revById)"\)?\s*(?:,[^=]*)?=')
    # Enable sets the head to 0 for the first genesis; WriteRevision moves it to each new revision. Spec 266 T055b:
    # TypedLedger.Enable is Ledger.Enable with the typed genesis, and sets it the same way
    assert got == {("Ledger.cls", "WriteRevision"), ("Ledger.cls", "Enable"), ("TypedLedger.cls", "Enable")}, got


def test_the_eraser_touches_only_the_statement_index_of_the_ledger():
    code = "\n".join(text for _, _, text in _code_lines(SRC / "Graph" / "KG" / "Eraser.cls"))
    subs = {s for line in code.splitlines() for s in re.findall(r'\^IVG\.Ledger\("(\w+)"', line.split("//", 1)[0])}
    assert subs == {"stmt", "tuple"}, f"erasure reaches the ledger's {sorted(subs)}: erasure removes content, not history"


# --------------------------------------------------------------------------- #
# the revision rows
# --------------------------------------------------------------------------- #


def test_one_method_saves_a_revision_row_and_none_deletes_or_inserts_one_by_sql():
    assert _writers(r"tRev\.%Save\(\)") == {("Ledger.cls", "WriteRevision")}, "a LedgerRevision is saved in one place"
    assert _writers(r"(?i)DELETE\s+(?:%NOTRIGGER\s+)?FROM\s+\S*ledger_revisions") == set()
    assert _writers(r"(?i)INSERT\s+(?:%NOTRIGGER\s+)?INTO\s+\S*ledger_revisions") == set()
    assert _writers(r"%DeleteId|%KillExtent|%Delete\(") & {
        (n, m) for n, m in _writers(r"LedgerRevision")
    } <= {("Ledger.cls", "PurgeAll")}


def test_the_one_update_of_a_revision_row_is_the_redactions_clearing_of_its_free_text():
    assert _writers(r'(?i)"UPDATE\s+\S*ledger_revisions') == {("LedgerRedact.cls", "ClearRevision")}
    src = (SRC / "Graph" / "KG" / "LedgerRedact.cls").read_text(encoding="utf-8")
    m = re.search(r'"(UPDATE Graph_KG\.ledger_revisions SET [^"]*)"', src)
    assert m, "the clearing statement moved"
    sets = re.findall(r"(\w+) = NULL", m.group(1))
    # the free text of a revision, and (story 8) where its state was read from: the observation names a system
    assert sorted(sets) == [
        "correlation_id", "idempotency_key", "message", "obs_connection", "obs_instance", "obs_read_ms", "source",
    ], "the clearing set names more than free text and the observation"
    assert "=" not in re.sub(r"\w+ = NULL", "", m.group(1).split(" WHERE ")[0].split(" SET ")[1])


def test_the_python_package_never_writes_a_revision_row_or_the_history_globals():
    offenders: Dict[str, List[str]] = {}
    verbs = re.compile(r"(?i)\b(?:UPDATE|DELETE\s+FROM|INSERT\s+INTO)\s+\S*ledger_revisions")
    for path in sorted(PKG.rglob("*.py")):
        if "browser_static" in path.parts:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if verbs.search(code):
                offenders.setdefault(str(path.relative_to(ROOT)), []).append(f"{n}: {line.strip()}")
    assert offenders == {}


def test_the_one_python_insert_into_a_ledger_table_copies_into_an_empty_one_and_never_into_a_used_one():
    # iris_vector_graph/_engine/legacy.py copy_ledger_history: 4.5.x rows into the IVG Schema's own tables, only when
    # that schema is not Graph_KG and its table holds no row (a second run copies nothing)
    src = (PKG / "_engine" / "legacy.py").read_text(encoding="utf-8")
    body = re.search(r"def copy_ledger_history\(.*?(?=\ndef )", src, re.S).group(0)
    assert body.count("INSERT INTO") == 1
    assert "if target and _row_count(conn, schema, table):\n            continue" in body
    inserts = [p.name for p in PKG.rglob("*.py") if re.search(r"INSERT INTO \{schema\}\.\{table\}", p.read_text(encoding="utf-8"))]
    assert inserts == ["legacy.py"]


# --------------------------------------------------------------------------- #
# the Python surface
# --------------------------------------------------------------------------- #

#: Every server method the ledger client calls, and what it does to the history.
SERVER_CALLS = {
    # appends a revision
    "Commit": "append", "CommitAdoption": "append (an adoption)", "Enable": "append (the genesis)", "Seal": "append (a seal revision)", "Redact": "redaction",
    # state, not history
    "Disable": "state", "SetStrict": "state", "RecordVerify": "counters",
    # reads
    "Anchor": "read", "Head": "read", "InProgress": "read", "Inspect": "read", "Meta": "read", "SeqOf": "read",
    "Summary": "read", "UnreadableItems": "read", "StmtForTuple": "read", "GetNKG": "read", "QualKindsJson": "read",
}
APPENDS = {"Commit", "CommitAdoption", "Enable", "Seal", "Redact"}


def test_every_server_method_the_ledger_client_calls_is_classified_and_only_four_append():
    called: Set[str] = set()
    for path in sorted((PKG / "ledger").glob("*.py")) + [PKG / "_engine" / "ledger.py"]:
        text = path.read_text(encoding="utf-8")
        called.update(re.findall(r"""_(?:chain_)?call(?:_json)?\(\s*["'](\w+)["']""", text))
        called.update(re.findall(r"""_(?:chain_)?call(?:_json)?\(\s*\n\s*["'](\w+)["']""", text))
        called.update(re.findall(r"""classMethodValue\(\s*["'][\w.]+["']\s*,\s*["'](\w+)["']""", text))
    assert called <= set(SERVER_CALLS), f"unclassified server calls: {sorted(called - set(SERVER_CALLS))}"
    assert {m for m in called if SERVER_CALLS[m].split()[0] in ("append", "redaction")} <= APPENDS


def test_graph_ledger_has_no_method_that_edits_removes_or_reorders_a_revision():
    from iris_vector_graph.ledger import GraphLedger

    forbidden = ("update", "edit", "delete", "remove", "drop", "purge", "reset", "truncate", "rewrite", "reorder", "set_", "clear")
    public = [n for n in dir(GraphLedger) if not n.startswith("_")]
    # set_strict changes how non-ledger writes are treated, not a revision
    # remove_shape commits a record that retires a shape (a normal commit, history keeps the old one)
    bad = [n for n in public if n.startswith(forbidden) and n not in ("set_strict", "remove_shape")]
    assert bad == []
    # the public surface is the one this story reviewed; a new method has to be placed in it
    assert sorted(public) == sorted(
        [
            "anchor", "commit", "diff", "diff_report", "disable", "enable", "export_prov", "export_reconstruction", "get_revision",
            "head", "history", "meta", "prepare_as_of", "read_as_of", "reconstruct", "redact", "redaction_in_progress",
            "register_metrics_hook", "register_shape", "remove_shape", "resolve_as_of", "seal", "set_strict", "shapes",
            "state_root", "stats", "unreadable_items", "validated_against", "verify", "verify_chain",
        ]
    )


def test_no_sql_procedure_in_the_package_writes_the_ledger():
    # a [ SqlProc ] method runs for any caller of the SQL path
    offenders = []
    for path in sorted(SRC.rglob("*.cls")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"^(?:ClassMethod|Query) (\w+)\([^\n]*SqlProc[^\n]*\n(\{.*?^\})?", text, re.S | re.M):
            body = m.group(0)
            if re.search(r'(?:Set|Kill|Merge)\s+\^IVG\.Ledger|%Save\(\)|LedgerRedact|\.Commit\(|Graph\.KG\.Ledger\)\.(?:Commit|Seal)', body):
                offenders.append((path.name, m.group(1)))
    assert offenders == []


# --------------------------------------------------------------------------- #
# a chain that lost its head's entry is never sealed over
# --------------------------------------------------------------------------- #


def _method_body(path: Path, name: str) -> str:
    src = path.read_text(encoding="utf-8")
    m = re.search(rf"^(?:Class)?Method {re.escape(name)}\(.*?^\}}", src, re.S | re.M)
    assert m, f"{name} not found in {path.name}"
    return m.group(0)


def test_a_ledger_that_has_had_a_chain_is_not_one_that_needs_sealing():
    body = _method_body(SRC / "Graph" / "KG" / "LedgerChain.cls", "NeedsSeal")
    assert "..ChainDamaged()" in body, "NeedsSeal must leave a damaged chain alone"
    damaged = _method_body(SRC / "Graph" / "KG" / "LedgerChain.cls", "ChainDamaged")
    assert '"meta", "chained"' in damaged and '"chain", tHead' in damaged


def test_the_seal_the_commit_and_the_redaction_refuse_a_damaged_chain_before_writing():
    chain = SRC / "Graph" / "KG" / "LedgerChain.cls"
    assert "..ChainDamaged()" in _method_body(chain, "SealInLock")
    assert "..ChainDamaged()" in _method_body(chain, "ChainRevision")
    redact = _method_body(SRC / "Graph" / "KG" / "LedgerRedact.cls", "Redact")
    assert redact.index("ChainDamaged()") < redact.index("NeedsSeal()") < redact.index("..Batch("), (
        "the redaction must refuse before the seal and before any record is tombstoned"
    )
