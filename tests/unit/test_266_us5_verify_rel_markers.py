"""Spec 266 US5, unit: verify() holds a relationship leaf's kind, its string marker included, to the ledger's record.

A relationship leaf is JSON in ``rdf_edges.qualifiers``; a JSON string 4.8.0 reads as another kind (``"0.8"`` is the
number 0.8, data-model.md) is a string only with a string marker (``S`` in ``^IVG.QualType``). So verify() asks for the
markers of a row that holds such a string (``read_canonical``'s ``rel_markers``, one call per row and none for a row
without one), and:

* a marked string ``"0.8"`` where the ledger recorded the float 0.8 is a difference, and equal where it recorded the
  string ``"0.8"``;
* an unmarked ``"0.8"`` is the number it reads as: equal to a recorded float, a difference from a recorded string;
* a JSON number or boolean is no string: a recorded string of the same text is a difference;
* a string 4.8.0 reads as a string (``"abc"``) asks for no marker.
"""

from __future__ import annotations

import json

from iris_vector_graph.ledger import replay as R

FLOAT = ["genesis", "pt=null", "nt=float", "rv=2"]
STRING = ["genesis", "pt=null", "nt=string", "rv=2"]


class _Conn:
    def __init__(self, quals):
        self.quals = quals

    def cursor(self):
        return _Cur(self)


class _Cur:
    def __init__(self, conn):
        self.conn, self.rows = conn, []

    def execute(self, sql, params=None):
        self.rows = [("a", "R", "b", None, json.dumps(self.conn.quals))] if ".rdf_edges" in sql else []

    def fetchall(self):
        return self.rows

    def close(self):
        pass


def _replayed(leaf_text, flags):
    st = R.GraphState()
    st.apply(R.MutationRecord(1, 1, "create_rel", "rel", "stmt1", "", None, json.dumps({"s": "a", "p": "R", "o": "b"}), None))
    st.apply(R.MutationRecord(1, 2, "set_qual", "rel", "stmt1", "w", None, leaf_text, None, flags))
    return st


def _diffs(quals, leaf_text, flags, marks):
    asked = []

    def rel_markers(t):
        asked.append(t)
        return marks

    canon = R.read_canonical(_Conn(quals), "Graph_KG", lambda t: "stmt1", rel_markers=rel_markers)
    entries, _ = R.compare(_replayed(leaf_text, flags), canon)
    return [(e.attr, e.before, e.after) for e in entries], asked


def test_a_marked_string_over_a_recorded_float_is_a_difference():
    diffs, asked = _diffs({"w": "0.8"}, "0.8", FLOAT, {"w": "S"})
    assert diffs == [("qual:w", "0.8", "0.8")]
    assert asked == [("a", "R", "b", None)]


def test_a_marked_string_over_a_recorded_string_is_equal():
    assert _diffs({"w": "0.8"}, "0.8", STRING, {"w": "S"})[0] == []


def test_an_unmarked_number_string_is_the_number_it_reads_as():
    assert _diffs({"w": "0.8"}, "0.8", FLOAT, {})[0] == []
    assert _diffs({"w": "0.8"}, "0.8", STRING, {})[0] == [("qual:w", "0.8", "0.8")]


def test_a_row_with_no_string_another_kind_reads_as_asks_for_no_marker():
    diffs, asked = _diffs({"w": 0.8, "s": "abc"}, "0.8", FLOAT, {"w": "S"})
    assert (diffs, asked) == ([("qual:s", None, "abc")], [])


def test_a_recorded_string_over_a_json_number_or_boolean_is_a_difference():
    assert _diffs({"w": 0.8}, "0.8", STRING, {})[0] == [("qual:w", "0.8", "0.8")]
    assert _diffs({"w": True}, "true", STRING, {})[0] == [("qual:w", "true", "true")]
    assert _diffs({"w": True}, "true", ["genesis", "pt=null", "nt=boolean", "rv=2"], {})[0] == []
