"""R9 (spec 266 N18): ``create_edge`` and ``store_edge`` refuse a NaN or an infinity, as 4.8.0 did, before writing.

4.8.0 raised ``ValueError`` for ``create_edge(qualifiers={"p": nan})``, ``create_edge(weight=nan)`` and
``store_edge(qualifiers={"p": nan})`` (measured on the 4.8.0 wheel, every mode and both infinities). 4.9.0 had stored
``"NAN"`` and its readers then answered ``'NAN'`` from ``min``/``max``, ``toString``, ``+ 1``, a variable-length path
and a list comprehension. The messages are 4.8.0's.

What the call does not refuse: ``set_edge_weight`` (4.8.0 stored ``"NAN"``), and the NDJSON import of a value its own
export wrapped (``{"$ivg_type": "float", "value": "NaN"}``), so a 4.9.0 export round-trips. A bare ``NaN`` token on an
edge line is refused, as 4.8.0 refused it.
"""

from __future__ import annotations

import json
import math
from unittest.mock import MagicMock

import pytest

from iris_vector_graph._engine.snapshot import SnapshotMixin
from iris_vector_graph.engine import IRISGraphEngine

NON_FINITE = [math.nan, math.inf, -math.inf]


def _engine():
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.rowcount = 1
    cur.fetchone.return_value = None
    cur.fetchall.return_value = []
    eng = IRISGraphEngine(conn, store=MagicMock())
    eng._adjacency_indexed_cached = True
    return eng, cur


def _writes(cur):
    return [c.args[0] for c in cur.execute.call_args_list
            if str(c.args[0]).lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "SELECT GRAPH_KG.CY_SET"))]


@pytest.mark.parametrize("bad", NON_FINITE, ids=["nan", "inf", "ninf"])
@pytest.mark.parametrize("on_exists", ["skip", "merge", "replace"])
def test_create_edge_refuses_a_non_finite_qualifier_and_writes_nothing(bad, on_exists):
    eng, cur = _engine()
    msg = f"create_edge: qualifier `p` holds {bad!r}, which JSON cannot store: NaN and infinities are refused"
    with pytest.raises(ValueError) as exc:
        eng.create_edge("a", "R", "b", qualifiers={"q": 1, "p": bad}, on_exists=on_exists)
    assert str(exc.value) == msg
    assert _writes(cur) == []


@pytest.mark.parametrize("bad", NON_FINITE, ids=["nan", "inf", "ninf"])
def test_create_edge_refuses_a_non_finite_weight_and_writes_nothing(bad):
    eng, cur = _engine()
    with pytest.raises(ValueError) as exc:
        eng.create_edge("a", "R", "b", weight=bad)
    assert str(exc.value) == f"create_edge: weight {bad!r} is not a finite number"
    assert _writes(cur) == []


@pytest.mark.parametrize("bad", NON_FINITE, ids=["nan", "inf", "ninf"])
def test_store_edge_refuses_a_non_finite_qualifier_and_writes_nothing(bad):
    eng, cur = _engine()
    with pytest.raises(ValueError) as exc:
        eng.store_edge("a", "R", "b", qualifiers={"p": bad})
    assert str(exc.value) == (
        f"store_edge: qualifier `p` holds {bad!r}, which JSON cannot store: NaN and infinities are refused")
    assert _writes(cur) == []


@pytest.mark.parametrize("bad", NON_FINITE, ids=["nan", "inf", "ninf"])
@pytest.mark.parametrize("field", ["qualifiers", "weight"])
def test_bulk_create_edges_refuses_a_non_finite_value_before_writing_any_edge(bad, field):
    """New in 4.9.0, refused as create_edge refuses it: a stored NaN reads back broken (R9)."""
    eng, cur = _engine()
    ok = {"source_id": "a", "predicate": "R", "target_id": "b", "qualifiers": {"p": 1}}
    bad_edge = {"source_id": "c", "predicate": "R", "target_id": "d",
                **({"qualifiers": {"p": bad}} if field == "qualifiers" else {"weight": bad})}
    want = (f"edge 1: bulk_create_edges: qualifier `p` holds {bad!r}, which JSON cannot store: NaN and infinities "
            "are refused" if field == "qualifiers" else f"edge 1: bulk_create_edges: weight {bad!r} is not a finite number")
    with pytest.raises(ValueError) as exc:
        eng.bulk_create_edges([ok, bad_edge])
    assert str(exc.value) == want
    assert _writes(cur) == []


def test_a_non_finite_inside_a_list_is_still_refused():
    eng, cur = _engine()
    with pytest.raises(ValueError, match="cannot store"):
        eng.create_edge("a", "R", "b", qualifiers={"p": [1.0, math.nan]})
    assert _writes(cur) == []


def test_finite_values_are_written():
    eng, cur = _engine()
    assert eng.create_edge("a", "R", "b", weight=2.5, qualifiers={"p": 0.95, "s": "NAN"}) is True
    (insert,) = [c.args for c in cur.execute.call_args_list if "INSERT INTO" in str(c.args[0])
                 and "rdf_edges" in str(c.args[0])]
    assert json.loads(insert[1][3]) == {"p": 0.95, "s": "NAN", "weight": 2.5}


class _ImportEngine(SnapshotMixin):
    """An engine whose edge writes are recorded: ``create_edge`` refuses as the real one does (it is the real check),
    ``_create_edge`` is the write without it."""

    def __init__(self):
        self.created = []

    def create_node(self, node_id, labels=None, properties=None, graph=None):
        pass

    def create_edge(self, s, p, o, weight=None, qualifiers=None, graph=None, on_exists="skip"):
        from iris_vector_graph._engine.nodes_edges import refuse_non_finite

        refuse_non_finite("create_edge", weight, qualifiers)
        return self._create_edge(s, p, o, weight=weight, qualifiers=qualifiers, graph=graph, on_exists=on_exists)

    def _create_edge(self, s, p, o, weight=None, qualifiers=None, graph=None, on_exists="skip"):
        self.created.append((s, qualifiers))
        return True


def _import(tmp_path, quals_text):
    path = tmp_path / "in.ndjson"
    path.write_text(json.dumps({"kind": "node", "id": "a", "labels": []}) + "\n"
                    + '{"kind": "edge", "source": "a", "predicate": "R", "target": "b", "qualifiers": '
                    + quals_text + "}\n")
    e = _ImportEngine()
    return e, str(path)


@pytest.mark.parametrize("token, value", [("NaN", math.nan), ("Infinity", math.inf), ("-Infinity", -math.inf)])
def test_the_import_refuses_a_bare_non_finite_token_as_4_8_0_did(tmp_path, token, value):
    e, path = _import(tmp_path, '{"p": ' + token + "}")
    with pytest.raises(ValueError) as exc:
        e.import_graph_ndjson(path)
    assert str(exc.value) == (
        f"create_edge: qualifier `p` holds {value!r}, which JSON cannot store: NaN and infinities are refused")
    assert e.created == []


@pytest.mark.parametrize("word", ["NaN", "Infinity", "-Infinity"])
def test_the_import_writes_a_value_its_export_wrapped(tmp_path, word):
    e, path = _import(tmp_path, json.dumps({"p": {"$ivg_type": "float", "value": word}}))
    e.import_graph_ndjson(path)
    ((s, quals),) = e.created
    got = quals["p"]
    assert s == "a" and isinstance(got, float) and not math.isfinite(got)
    assert math.isnan(got) if word == "NaN" else got == float(word)


def test_the_import_writes_a_plain_nan_string(tmp_path):
    """A plain string "NAN" is a string, which 4.8.0's import wrote too: only a float NaN or infinity is refused."""
    e, path = _import(tmp_path, json.dumps({"p": "NAN"}))
    e.import_graph_ndjson(path)
    assert e.created == [("a", {"p": "NAN"})]
