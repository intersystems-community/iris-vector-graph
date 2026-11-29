"""4.7.3: the ledger's genesis reads the same rows verify() reads, however they were inserted.

`BulkLoader.load_edges` inserts with `%NOINDEX %NOCHECK`: the row is in the table's data and in none of its indexes,
the unique key `u_spo_graph_ekey (s, p, o_id, graph_id, ekey)` included. Graph.KG.LedgerGenesis.Capture read each
table with an ORDER BY that names the leading columns of one of those indexes (`rdf_edges ORDER BY s, p, o_id,
graph_id`; `nodes ORDER BY node_id, graph_id` is the primary key; `rdf_labels` and `rdf_props` match
`idx_labels_s_label` and `idx_props_s_key`), so IRIS read the rows in index order and a row the index never saw was not
read: the genesis recorded none of the bulk-loaded edges. verify() (`replay.read_canonical`) reads the same tables
with no ORDER BY, from the data, found them, and called every one an unrecorded write on a ledger nobody had touched.
The package's own note says it: phantom rows from `%NOINDEX` loads "become visible to DELETE, COUNT and ORDER BY
scans" only after the indexes are rebuilt (Graph.KG.Ledger.RebuildEdgeIndices).

The fix is in the ObjectScript (Graph.KG.LedgerGenesis): the four genesis scans are the statements verify runs, with
no ORDER BY, and the genesis orders the rows itself. What these cases pin without a database: the genesis reads
nothing through an ORDER BY, each genesis SELECT is the SELECT `read_canonical` sends, and `read_canonical` sends
exactly the statements `canonical_selects` names. The ordering and the live comparison are in
tests/e2e/test_480_ledger_bulk_genesis_e2e.py (not run by these cases).
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.ledger import replay as R

TABLES = ("nodes", "rdf_labels", "rdf_props", "rdf_edges")


def _genesis_source() -> str:
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources

    return read_class_sources(packaged_class_dir())["Graph.KG.LedgerGenesis"]


def _capture_body(src: str) -> str:
    m = re.search(r"^ClassMethod Capture\(.*?\n\{\n(.*?)\n\}\n", src, re.M | re.S)
    assert m, "Graph.KG.LedgerGenesis.Capture not found"
    return m.group(1)


def _object_script_sql(literal_args: str) -> str:
    """An ObjectScript string expression of literals and `pSchema` as the SQL text it builds ("" is a quote)."""
    parts = []
    for piece in re.split(r'\s_\s', literal_args.strip()):
        piece = piece.strip()
        if piece == "pSchema":
            parts.append("{schema}")
        else:
            assert piece.startswith('"') and piece.endswith('"'), piece
            parts.append(piece[1:-1].replace('""', '"'))
    return "".join(parts)


def _genesis_selects() -> dict:
    """{table: SQL} for every statement Capture hands to ..Scan, `{schema}` for the schema."""
    out = {}
    for arg in re.findall(r"\.\.Scan\((.*?),\s*\$ListBuild\(", _capture_body(_genesis_source())):
        sql = _object_script_sql(arg)
        table = re.search(r"FROM \{schema\}\.(\w+)", sql).group(1)
        out[table] = sql
    return out


def _norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def test_the_genesis_runs_one_select_per_table():
    assert sorted(_genesis_selects()) == sorted(TABLES)


@pytest.mark.parametrize("table", TABLES)
def test_a_genesis_scan_has_no_order_by(table):
    """The ORDER BY is the cause: it names an index's leading columns, and a %NOINDEX row is not in the index."""
    sql = _genesis_selects()[table]
    assert "ORDER BY" not in sql.upper(), sql


@pytest.mark.parametrize("table", TABLES)
def test_a_genesis_scan_is_the_select_verify_sends(table):
    """Same text, same plan, same rows (a statement that differs may be read through another index)."""
    verify_sql = R.canonical_selects("Graph_KG")[table]
    genesis_sql = _genesis_selects()[table].format(schema="Graph_KG")
    assert _norm(genesis_sql) == _norm(verify_sql)


def test_the_genesis_orders_the_rows_it_reads_itself():
    """No ORDER BY, so the records' order (and the statement identities) come from the genesis's own sort."""
    body = _capture_body(_genesis_source())
    assert "..Scan(" in body and "$Query(" in body, "genesis must order the rows itself"
    assert body.count("Kill ^||IVG.GenesisScan") >= 1, "the scratch global must be killed"


# --------------------------------------------------------------------------- #
# verify sends exactly the named statements
# --------------------------------------------------------------------------- #


class _Recorder:
    def __init__(self):
        self.sql = []

    def cursor(self):
        rec = self

        class Cur:
            def execute(self, sql, params=None):
                rec.sql.append(sql)

            def fetchall(self):
                return []

            def close(self):
                pass

        return Cur()


def test_read_canonical_sends_exactly_the_canonical_selects():
    conn = _Recorder()
    R.read_canonical(conn, "Graph_KG")
    assert conn.sql == [
        R.canonical_selects("Graph_KG")[t] for t in ("nodes", "rdf_labels", "rdf_props", "rdf_edges")
    ]


def test_canonical_selects_follow_the_schema():
    sels = R.canonical_selects("MySchema")
    assert all(f"MySchema.{t}" in sels[t] for t in TABLES)
    assert all("ORDER BY" not in s.upper() for s in sels.values())
