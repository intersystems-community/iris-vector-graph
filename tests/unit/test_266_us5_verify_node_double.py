"""Spec 266 US5, unit: a 4.8.0 genesis of a node ``$DOUBLE`` verifies equal on driver 5.4.0 as on 5.4.1 (SC-007).

4.8.0's genesis (ObjectScript) spells a node property a 4.8.0 writer stored as a ``$DOUBLE`` the way IRIS does
(``.80000000000000004441`` for 0.8), in a version 1 record with no kind. Driver 5.4.1 reads the same value as that
text; driver 5.4.0 reads it as the Python float 0.8. A value the driver answers as a float is a ``$DOUBLE``, so
verify() compares an untyped record's number text with it by value. Every other comparison stands:

* an untyped record's text over a value the driver answers as text is 4.8.0's comparison of texts (``.8`` over the
  string ``0.8`` is a difference);
* a typed string record over a number is a difference;
* an untyped record that names another number is a difference, reported in the driver's spelling.
"""

from __future__ import annotations

from iris_vector_graph.ledger import replay as R

IRIS_08 = ".80000000000000004441"
STRING = ["genesis", "pt=null", "nt=string", "rv=2"]
FLOAT = ["genesis", "pt=null", "nt=float", "rv=2"]


class _Conn:
    def __init__(self, val):
        self.val = val

    def cursor(self):
        return _Cur(self)


class _Cur:
    def __init__(self, conn):
        self.conn, self.rows = conn, []

    def execute(self, sql, params=None):
        if ".nodes" in sql:
            self.rows = [("n1", None)]
        elif ".rdf_props" in sql:
            self.rows = [("n1", "f", self.conn.val, None)]
        else:
            self.rows = []

    def fetchall(self):
        return self.rows

    def close(self):
        pass


def _diffs(recorded, flags, table_val):
    st = R.GraphState()
    st.apply(R.MutationRecord(1, 1, "create_node", "node", "n1", "", None, "", None))
    st.apply(R.MutationRecord(1, 2, "set_prop", "node", "n1", "f", None, recorded, None, flags))
    canon = R.read_canonical(_Conn(table_val), "Graph_KG")
    entries, _ = R.compare(st, canon)
    return [(e.attr, e.before, e.after) for e in entries]


def test_an_untyped_iris_double_text_equals_the_float_driver_5_4_0_reads():
    assert _diffs(IRIS_08, None, 0.8) == []


def test_an_untyped_iris_double_text_equals_the_text_driver_5_4_1_reads():
    assert _diffs(IRIS_08, None, IRIS_08) == []


def test_an_untyped_record_naming_another_number_is_a_difference_in_the_drivers_spelling():
    assert _diffs(IRIS_08, None, 0.9) == [("prop:f", IRIS_08, "0.9")]


def test_an_untyped_record_over_a_text_value_keeps_the_comparison_of_texts():
    assert _diffs(".8", None, "0.8") == [("prop:f", ".8", "0.8")]


def test_a_typed_string_record_over_a_double_is_a_difference():
    assert _diffs("0.8", STRING, 0.8) == [("prop:f", "0.8", "0.8")]


def test_a_typed_float_record_over_a_double_is_equal():
    assert _diffs("0.8", FLOAT, 0.8) == []


def test_a_difference_reports_plain_text():
    (entry,) = R.compare(_replay_only(IRIS_08), R.read_canonical(_Conn(0.9), "Graph_KG"))[0]
    assert type(entry.after) is str


def _replay_only(recorded):
    st = R.GraphState()
    st.apply(R.MutationRecord(1, 1, "create_node", "node", "n1", "", None, "", None))
    st.apply(R.MutationRecord(1, 2, "set_prop", "node", "n1", "f", None, recorded, None))
    return st
