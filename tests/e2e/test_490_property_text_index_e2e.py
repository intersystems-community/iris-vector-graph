"""4.9.0 item 5: the iFind index on property values (``idx_props_val_ifind``) is opt-in. Live.

Setup builds it only for ``initialize_schema(property_text_index=True)``, never drops it, and ``status()`` says whether
the namespace has it (``indexes.property_text_index``). Four cases, each answer worked out by hand:

- a namespace this checkout sets up has no such index, and status says so;
- the option builds it over the rows already there, and ``%FIND search_index(idx_props_val_ifind, ...)`` finds a value
  stored before the option and one stored after it, each on its own node;
- dropped with ``DROP INDEX``, it stays dropped through two more setups;
- a namespace 4.8.0's own setup built (``scripts/fixtures/build_release_namespace.py`` checks v4.8.0 out and runs its
  ``initialize_schema()``), which has the index, keeps it through this checkout's setup, run twice, and ``%FIND`` still
  finds a value written before the upgrade and one written after.

The load floor of a namespace without the index is tests/e2e/test_480_bulk_ingest_endpoint_id_cost_e2e.py's.

Two scratch namespaces, each made anew here and dropped at the end:

    export IVG_NS_IVG470PTI=IVG470PTI IVG_NS_IVG470PTU=IVG470PTU IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
    .venv/bin/pytest tests/e2e/test_490_property_text_index_e2e.py -p no:cacheprovider
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars

pytestmark = [
    pytest.mark.e2e,
    ns262.requires_container,
    scratch_vars.requires("IVG_NS_IVG470PTI", "IVG_NS_IVG470PTU"),
]

NS = os.environ.get("IVG_NS_IVG470PTI", "")
NS_480 = os.environ.get("IVG_NS_IVG470PTU", "")
INDEX = "idx_props_val_ifind"


def _rows(conn, sql: str, params=None) -> list:
    cur = conn.cursor()
    cur.execute(sql, params or [])
    # read before close: a DataRow dies with its cursor
    out = [tuple(r) for r in cur.fetchall()]
    cur.close()
    return out


def _has_index(conn) -> bool:
    return bool(_rows(
        conn,
        "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.INDEXES WHERE TABLE_SCHEMA = 'Graph_KG' AND TABLE_NAME = 'rdf_props' "
        "AND INDEX_NAME = ?",
        [INDEX],
    ))


def _found(conn, word: str) -> list:
    """The nodes whose property values iFind finds `word` in, through the index."""
    return sorted({r[0] for r in _rows(
        conn, f"SELECT p.s FROM Graph_KG.rdf_props p WHERE %ID %FIND search_index({INDEX}, ?)", [word]
    )})


def _engine(conn, ns):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, namespace=ns)


@pytest.fixture(scope="module")
def fresh():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    make_scratch_namespace.install_ivg(NS)  # this checkout's initialize_schema(), no option
    conn = ns262.connect(NS)
    try:
        yield conn
    finally:
        conn.close()
        make_scratch_namespace.drop(NS)


def test_a_new_namespace_has_no_property_text_index(fresh):
    assert not _has_index(fresh)
    status = _engine(fresh, NS).status()
    assert status.indexes.property_text_index is False, status.errors
    assert f"{INDEX} off" in status.report()


def test_the_option_builds_it_and_find_answers(fresh):
    engine = _engine(fresh, NS)
    assert engine.create_node("pti:before", labels=["Pti"], properties={"note": "zygomorphic corolla"})
    reply = engine.initialize_schema(property_text_index=True)
    assert INDEX not in [s["index"] for s in reply["skipped_indexes"]]
    assert _has_index(fresh)
    assert engine.create_node("pti:after", labels=["Pti"], properties={"note": "actinomorphic corolla"})

    assert _found(fresh, "zygomorphic") == ["pti:before"]  # a row there before the index was built
    assert _found(fresh, "actinomorphic") == ["pti:after"]  # a row written through it
    assert _found(fresh, "corolla") == ["pti:after", "pti:before"]
    assert _engine(fresh, NS).status().indexes.property_text_index is True


def test_setup_twice_after_a_drop_leaves_it_dropped(fresh):
    assert _has_index(fresh), "the case above built it"
    cur = fresh.cursor()
    cur.execute(f"DROP INDEX {INDEX} ON Graph_KG.rdf_props")
    cur.close()
    assert not _has_index(fresh)
    engine = _engine(fresh, NS)
    for _ in range(2):
        reply = engine.initialize_schema()
        assert INDEX not in [s["index"] for s in reply["skipped_indexes"]]
        assert not _has_index(fresh)
    assert _engine(fresh, NS).status().indexes.property_text_index is False


@pytest.fixture(scope="module")
def built_by_480():
    import make_scratch_namespace
    from build_release_namespace import build  # scripts/fixtures, on the path through ns262

    build("v4.8.0", NS_480, seed=False)
    conn = ns262.connect(NS_480)
    try:
        yield conn
    finally:
        conn.close()
        make_scratch_namespace.drop(NS_480)


def test_a_namespace_480_built_keeps_its_index_through_two_setups(built_by_480):
    conn = built_by_480
    assert _has_index(conn), "4.8.0's setup builds the index in every namespace"
    cur = conn.cursor()
    cur.execute("INSERT INTO Graph_KG.rdf_props (graph_id, s, \"key\", val) VALUES ('', 'pti:old', 'note', 'pentamerous')")
    cur.close()
    assert _found(conn, "pentamerous") == ["pti:old"]

    engine = _engine(conn, NS_480)
    for _ in range(2):
        engine.initialize_schema()
        assert _has_index(conn)
    assert engine.create_node("pti:new", labels=["Pti"], properties={"note": "tetramerous"})

    assert _found(conn, "pentamerous") == ["pti:old"]
    assert _found(conn, "tetramerous") == ["pti:new"]
    status = _engine(conn, NS_480).status()
    assert status.indexes.property_text_index is True, status.errors
    assert f"{INDEX} on" in status.report()
