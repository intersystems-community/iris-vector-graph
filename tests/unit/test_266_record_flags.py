"""Spec 266 T049: a typed revision record carries its kinds in ``flags`` (contracts/ledger-format.md, "Record").

A typed record appends ``pt=<kind of the prior value>``, ``nt=<kind of the new value>`` and ``rv=2`` to its flags,
after any flag it already has and in that order. A record without them is version 1 and keeps 4.8.0's canonical
bytes. The canonical texts below are written out by hand from the contract (sorted keys, no spaces); the digest is
the oracle's (tests/oracle/ledger_state_root.py, written from docs/ledger-state-root.md), never this checkout's.
"""

from __future__ import annotations

import hashlib

import pytest

from iris_vector_graph.ledger import record_types as RT
from iris_vector_graph.ledger.replay import MutationRecord
from tests.oracle import ledger_state_root as oracle


def _record(flags, prior="30", new="30"):
    return {"attr": "age", "entity_id": "n1", "entity_kind": "node", "flags": flags, "graph": None, "new": new,
            "op": "set_prop", "ordinal": 1, "prior": prior, "seq": 7}


class TestFlags:
    def test_a_typed_record_appends_prior_kind_new_kind_and_the_version(self):
        assert RT.type_flags([], "string", "integer") == ["pt=string", "nt=integer", "rv=2"]

    def test_they_go_after_the_flags_a_record_already_has(self):
        got = RT.type_flags(["assigned_stmt", "prior_unreadable"], "null", "float")
        assert got == ["assigned_stmt", "prior_unreadable", "pt=null", "nt=float", "rv=2"]

    def test_the_comma_text_form_is_accepted(self):
        assert RT.type_flags("cascade,assigned_stmt", "map", "null") == [
            "cascade", "assigned_stmt", "pt=map", "nt=null", "rv=2"]

    @pytest.mark.parametrize("kind", ["null", "boolean", "integer", "float", "string", "list", "map"])
    def test_every_kind_has_its_name(self, kind):
        assert RT.type_flags([], kind, kind) == [f"pt={kind}", f"nt={kind}", "rv=2"]

    @pytest.mark.parametrize("kind", ["int", "S", "", "bool", None])
    def test_an_unknown_kind_is_refused(self, kind):
        with pytest.raises(ValueError):
            RT.type_flags([], kind, "string")

    def test_kinds_read_back(self):
        assert RT.record_kinds(["assigned_stmt", "pt=string", "nt=integer", "rv=2"]) == ("string", "integer", 2)

    def test_a_version_1_record_has_no_kinds(self):
        assert RT.record_kinds(["assigned_stmt"]) == (None, None, 1)
        assert RT.record_kinds([]) == (None, None, 1)

    def test_a_tombstone_drops_the_kinds_and_keeps_the_other_flags(self):
        """Spec 256: a tombstone keeps no trace of the kind of what it erased."""
        assert RT.without_kinds(["cascade", "pt=string", "nt=integer", "rv=2"]) == ["cascade"]


class TestRecordKinds:
    def _row(self, flags):
        # the 12 columns of ledger_records: seq, ordinal, op, kind, id, attr, prior, prior_null, new, new_null, graph,
        # flags
        return (7, 1, "set_prop", "node", "n1", "age", "30", 0, "30", 0, None, flags)

    def test_a_typed_row_reads_its_kinds(self):
        rec = MutationRecord.from_row(self._row("pt=string,nt=integer,rv=2"))
        assert (rec.prior_kind, rec.new_kind, rec.version) == ("string", "integer", 2)

    def test_a_4_8_0_row_reads_untyped(self):
        rec = MutationRecord.from_row(self._row(""))
        assert (rec.prior_kind, rec.new_kind, rec.version) == (None, None, 1)

    def test_the_wire_round_trip_keeps_the_kinds(self):
        rec = MutationRecord.from_row(self._row("assigned_stmt,pt=null,nt=list,rv=2"))
        back = MutationRecord.from_wire(rec.to_wire())
        assert (back.prior_kind, back.new_kind, back.version) == ("null", "list", 2)

    # Over SQL a record text of ObjectScript "" arrives as NULL (prior_null/new_null 0) and the one-character text
    # $Char(0) as '': the two strings "" and "\x00" a typed record keeps apart.
    def _texts(self, prior, new, flags):
        rec = MutationRecord.from_row((7, 1, "set_prop", "node", "n1", "k", prior, 0, new, 0, None, flags))
        return rec.prior, rec.new

    def test_a_typed_row_reads_sql_empty_as_the_nul_string_and_null_as_the_empty_string(self):
        assert self._texts(None, "", "pt=string,nt=string,rv=2") == ("", "\x00")
        assert self._texts("", None, "pt=string,nt=string,rv=2") == ("\x00", "")

    def test_a_4_8_0_row_reads_both_as_the_empty_string_as_4_8_0_does(self):
        assert self._texts(None, "", "") == ("", "")
        assert self._texts("", None, "assigned_stmt") == ("", "")

    def test_a_null_value_stays_null(self):
        rec = MutationRecord.from_row((7, 1, "set_prop", "node", "n1", "k", "", 1, None, 1, None,
                                       "pt=null,nt=null,rv=2"))
        assert (rec.prior, rec.new) == (None, None)

    def test_the_value_decodes_by_its_recorded_kind(self):
        rec = MutationRecord.from_row((7, 1, "set_prop", "node", "n1", "age", "30", 0, "30", 0, None,
                                       "pt=string,nt=integer,rv=2"))
        assert RT.value_of(rec.prior, rec.prior_kind) == "30"
        assert RT.value_of(rec.new, rec.new_kind) == 30


class TestCanonicalBytes:
    def test_the_contract_example_hashes_as_written(self):
        want = ('{"attr":"age","entity_id":"n1","entity_kind":"node","flags":["pt=string","nt=integer","rv=2"],'
                '"graph":null,"new":"30","op":"set_prop","ordinal":1,"prior":"30","seq":7}')
        rec = _record(RT.type_flags([], "string", "integer"))
        assert oracle.canonical_json(rec) == want
        assert oracle.record_digest(rec) == hashlib.sha256(want.encode("utf-8")).hexdigest()

    def test_a_version_1_record_keeps_4_8_0_bytes(self):
        want = ('{"attr":"age","entity_id":"n1","entity_kind":"node","flags":[],"graph":null,"new":"30",'
                '"op":"set_prop","ordinal":1,"prior":"30","seq":7}')
        assert oracle.canonical_json(_record([])) == want

    def test_a_kind_change_is_a_new_digest(self):
        """30 over '30' has the same texts; only the kinds tell the records apart."""
        typed = oracle.record_digest(_record(RT.type_flags([], "string", "integer")))
        assert typed != oracle.record_digest(_record([]))
        assert typed != oracle.record_digest(_record(RT.type_flags([], "integer", "integer")))


class TestValues:
    @pytest.mark.parametrize("text,kind,value", [
        ("30", "integer", 30), ("-0.0", "float", -0.0), ("1e+20", "float", 1e20), ("true", "boolean", True),
        ("false", "boolean", False), ("[1,2]", "list", [1, 2]), ('{"a":1}', "map", {"a": 1}), ("30", "string", "30"),
        ("", "string", ""), (None, "null", None), ("", "null", None),
    ])
    def test_value_of_reads_the_canonical_text(self, text, kind, value):
        got = RT.value_of(text, kind)
        assert got == value and type(got) is type(value)

    def test_nan_and_the_infinities(self):
        import math

        assert math.isnan(RT.value_of("nan", "float"))
        assert RT.value_of("inf", "float") == math.inf and RT.value_of("-inf", "float") == -math.inf

    def test_an_untyped_value_is_its_text(self):
        assert RT.value_of("30", None) == "30" and RT.value_of(None, None) is None
