"""Spec 266 T045b: an undirected hop's typed `RETURN DISTINCT x ORDER BY x` keeps one row per openCypher value, in
openCypher's order, as the directed forms do.

The undirected split groups by the DISTINCT key CY_SORT_T(x, 'd') ahead of its ORDER BY (tests/unit/
test_266_undirected_distinct.py); this reads the answer. A hub points at a target per value; the target holds it as
``p`` and the relationship as ``p``. Each form is spelled ``(a)-[r]->(b)``, ``(b)<-[r]-(a)`` and ``(a)-[r]-(b)``, on
the SQL route and the engine's default. The rows expected are the values' DISTINCT classes (cypher_compare.equivalent:
1 and 1.0 one class, '1' and 1 two) in openCypher's order (cypher_compare.order_key), derived from the values written,
never from IVG's answer.
"""

from __future__ import annotations

import uuid
from typing import Any, List

import pytest

from tests.fixtures import cypher_compare as cc

pytestmark = pytest.mark.requires_database

LABEL, REL = "UD266O", "UD266OR"
MISSING = object()
VALUES: List[Any] = [1, 1.0, 2, 10, -3, 0.95, "1", "10", "2", "a", "", True, False, 1, MISSING]
READ = [None if v is MISSING else v for v in VALUES]
STORES = {"node": "b.p", "rel": "r.p"}
SHAPES = {
    "canonical": f"MATCH (a {{node_id: $a}})-[r:{REL}]->(b) ",
    "mirror": f"MATCH (b)<-[r:{REL}]-(a {{node_id: $a}}) ",
    "undirected": f"MATCH (a {{node_id: $a}})-[r:{REL}]-(b) ",
}


def _classes() -> List[List[Any]]:
    classes: List[List[Any]] = []
    for v in READ:
        for c in classes:
            if cc._kind(c[0]) == cc._kind(v) and cc.equivalent(c[0], v):
                c.append(v)
                break
        else:
            classes.append([v])
    return classes


def _class_of(v: Any) -> int:
    hits = [i for i, c in enumerate(_classes()) if cc._kind(c[0]) == cc._kind(v) and cc.equivalent(c[0], v)]
    assert len(hits) == 1, f"{v!r} matches classes {hits}"
    return hits[0]


def _expected(descending: bool) -> List[int]:
    """The class indices in `ORDER BY x [DESC]` order (nulls last ascending, first descending)."""
    classes = _classes()
    return sorted(range(len(classes)), key=lambda i: cc.order_key(classes[i][0]), reverse=descending)


def test_the_oracle_has_the_classes_it_should():
    sizes = {repr(c[0]): len(c) for c in _classes()}
    assert sizes["1"] == 3 and sizes["'1'"] == 1 and sizes["True"] == 1 and sizes["None"] == 1, sizes
    assert len(_classes()) == len(VALUES) - 2  # 1.0 and the second 1 join 1; nothing else merges


@pytest.fixture
def eng(iris_connection, iris_master_cleanup, node_graph_reset):
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    if not e._typed_storage:
        e.initialize_schema()
        e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    assert e._typed_storage, "initialize_schema() did not turn typed storage on"
    return e


@pytest.fixture
def hub(eng) -> str:
    tag = f"ud266o_{uuid.uuid4().hex[:8]}_"
    a = tag + "hub"
    assert eng.create_node(a, labels=[LABEL])
    for i, v in enumerate(VALUES):
        b = f"{tag}{i:02d}"
        assert eng.create_node(b, labels=[LABEL], properties={} if v is MISSING else {"p": v}) is not False
        rel = f"[:{REL}]" if v is MISSING else f"[:{REL} {{p: $v}}]"
        res = eng.execute_cypher(f"MATCH (a {{node_id: $a}}), (b {{node_id: $b}}) CREATE (a)-{rel}->(b)",
                                 {"a": a, "b": b, "v": None if v is MISSING else v})
        assert not res.error, res.error
    eng.conn.commit()
    return a


@pytest.mark.parametrize("route", ["sql", "native"])
@pytest.mark.parametrize("store", sorted(STORES))
@pytest.mark.parametrize("spelling", ["alias", "property"])
@pytest.mark.parametrize("descending", [False, True], ids=["asc", "desc"])
def test_an_ordered_distinct_is_one_row_per_value_in_opencypher_order_every_way(eng, hub, store, route, spelling,
                                                                                descending):
    from iris_vector_graph.engine import IRISGraphEngine

    engine = IRISGraphEngine(eng.conn, embedding_dimension=4, native_cypher=False) if route == "sql" else eng
    x, way = STORES[store], " DESC" if descending else ""
    tail = f"RETURN DISTINCT {x} AS x ORDER BY x{way}" if spelling == "alias" else f"RETURN DISTINCT {x} ORDER BY {x}{way}"
    answers = {}
    for name, head in SHAPES.items():
        res = engine.execute_cypher(head + tail, {"a": hub})
        assert not res.error, f"{name}: {res.error}"
        answers[name] = [_class_of(r[0]) for r in res.rows]
    assert answers["canonical"] == answers["mirror"] == answers["undirected"], f"direction asymmetry: {answers}"
    assert answers["undirected"] == _expected(descending), (answers["undirected"], _expected(descending))
