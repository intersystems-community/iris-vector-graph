"""Spec 266 T048: a changeset carries each value's kind (contracts/ledger-format.md, "Wire op").

A 4.9.0 op sends ``value`` as the canonical text of its kind (``str(int)``, ``repr(float)``, ``true``/``false``,
``canonical_dumps`` of a list or map, a string as itself) and ``type`` beside it; an op that names several values
(``props``, ``quals``) sends ``types``, one kind per key. The fingerprint leaves ``type`` out only for a string that
4.8.0 already reads as that string, so an all-plain-string changeset keeps its 4.8.0 fingerprint and a string that
spells another kind never shares a fingerprint with the 4.8.0 op that meant the other kind.

The 4.8.0 fingerprints below are computed from 4.8.0's wire written out by hand (every value a string, no ``type``),
never from this checkout's own output.
"""

from __future__ import annotations

import hashlib
import json
import math

import pytest

from iris_vector_graph.ledger import changeset as C
from iris_vector_graph.ledger.errors import ChangesetOperationError


def _cs() -> C.Changeset:
    return C.Changeset(actor="a", actor_type="human")


def _fp_480(ops) -> str:
    """4.8.0's fingerprint of `ops` (4.8.0 wire, written out here): sha256 of the canonical {actor, actor_type, ops}."""
    scope = {"actor": "a", "actor_type": "human", "ops": ops}
    text = json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# (python value, kind, canonical text)
VALUES = [
    pytest.param(30, "integer", "30", id="int"),
    pytest.param(-7, "integer", "-7", id="negative_int"),
    pytest.param(0, "integer", "0", id="zero"),
    pytest.param(0.5, "float", "0.5", id="float"),
    pytest.param(1.0, "float", "1.0", id="integral_float"),
    pytest.param(1e20, "float", "1e+20", id="big_float"),
    pytest.param(1e-07, "float", "1e-07", id="small_float"),
    pytest.param(-0.0, "float", "-0.0", id="negative_zero"),
    pytest.param(math.nan, "float", "nan", id="nan"),
    pytest.param(math.inf, "float", "inf", id="inf"),
    pytest.param(-math.inf, "float", "-inf", id="ninf"),
    pytest.param(True, "boolean", "true", id="true"),
    pytest.param(False, "boolean", "false", id="false"),
    pytest.param("30", "string", "30", id="str_30"),
    pytest.param("true", "string", "true", id="str_true"),
    pytest.param("", "string", "", id="str_empty"),
    pytest.param("[1, 2]", "string", "[1, 2]", id="str_list"),
    pytest.param([1, 2], "list", "[1,2]", id="list"),
    pytest.param([1, "a", [True, None]], "list", '[1,"a",[true,null]]', id="nested_list"),
    pytest.param({"b": 1, "a": [0.5]}, "map", '{"a":[0.5],"b":1}', id="map_sorted"),
    pytest.param({"é": "ü"}, "map", '{"é":"ü"}', id="map_utf8"),
]


class TestWireOp:
    @pytest.mark.parametrize("value,kind,text", VALUES)
    def test_set_property_sends_canonical_text_and_type(self, value, kind, text):
        op = _cs().set_property("n1", "age", value).to_wire()["ops"][0]
        assert op == {"op": "set_prop", "id": "n1", "key": "age", "value": text, "type": kind}

    @pytest.mark.parametrize("value,kind,text", VALUES)
    def test_set_qualifier_sends_canonical_text_and_type(self, value, kind, text):
        op = _cs().set_qualifier(stmt_id="7", key="w", value=value).to_wire()["ops"][0]
        assert op == {"op": "set_qual", "ref": {"stmt_id": "7"}, "key": "w", "value": text, "type": kind}

    def test_bool_is_a_boolean_not_an_integer(self):
        op = _cs().set_property("n1", "ok", True).to_wire()["ops"][0]
        assert (op["value"], op["type"]) == ("true", "boolean")

    def test_set_property_none_is_a_null(self):
        op = _cs().set_property("n1", "age", None).to_wire()["ops"][0]
        assert op == {"op": "set_prop", "id": "n1", "key": "age", "value": "", "type": "null"}

    def test_set_qualifier_none_is_a_null(self):
        op = _cs().set_qualifier(stmt_id="7", key="w", value=None).to_wire()["ops"][0]
        assert (op["value"], op["type"]) == ("", "null")

    @pytest.mark.parametrize("method", ["create_node", "upsert_node"])
    def test_node_properties_carry_one_type_per_key(self, method):
        cs = _cs()
        getattr(cs, method)("n1", labels=["L"], properties={"a": 30, "b": "30", "c": [1, 2], "d": True, "e": 0.5})
        op = cs.to_wire()["ops"][0]
        assert op["props"] == {"a": "30", "b": "30", "c": "[1,2]", "d": "true", "e": "0.5"}
        assert op["types"] == {"a": "integer", "b": "string", "c": "list", "d": "boolean", "e": "float"}

    def test_a_none_property_is_no_property(self):
        cs = _cs().create_node("n1", properties={"a": 1, "z": None})
        op = cs.to_wire()["ops"][0]
        assert op["props"] == {"a": "1"} and op["types"] == {"a": "integer"}

    @pytest.mark.parametrize("method", ["create_relationship", "upsert_relationship"])
    def test_relationship_qualifiers_carry_one_type_per_key(self, method):
        cs = _cs()
        getattr(cs, method)("a", "R", "b", qualifiers={"w": 1.0, "since": "2020", "n": 3})
        op = cs.to_wire()["ops"][0]
        assert op["quals"] == {"w": "1.0", "since": "2020", "n": "3"}
        assert op["types"] == {"w": "float", "since": "string", "n": "integer"}

    def test_replace_qualifiers_carry_types(self):
        op = _cs().replace_qualifiers(stmt_id="7", qualifiers={"w": 2, "x": None}).to_wire()["ops"][0]
        assert op["quals"] == {"w": "2"} and op["types"] == {"w": "integer"}

    def test_an_op_with_no_values_carries_no_types(self):
        op = _cs().create_node("n1", labels=["L"]).to_wire()["ops"][0]
        assert "types" not in op and "props" not in op

    @pytest.mark.parametrize("bad", [b"x", {1, 2}, (1, 2), object()], ids=["bytes", "set", "tuple", "object"])
    def test_an_unsupported_value_is_refused(self, bad):
        with pytest.raises(ChangesetOperationError, match="unsupported value type"):
            _cs().set_property("n1", "k", bad)
        with pytest.raises(ChangesetOperationError, match="unsupported value type"):
            _cs().create_node("n1", properties={"k": bad})

    @pytest.mark.parametrize("bad", [[math.nan], {"a": math.inf}, [[1, -math.inf]]], ids=["list", "map", "nested"])
    def test_nan_inside_a_list_or_map_is_refused(self, bad):
        with pytest.raises(ChangesetOperationError, match="list or map"):
            _cs().set_property("n1", "k", bad)

    def test_an_unsupported_element_inside_a_list_is_refused(self):
        with pytest.raises(ChangesetOperationError, match="unsupported value type"):
            _cs().set_property("n1", "k", [b"x"])


class TestFingerprint:
    """contracts/ledger-format.md: `type` stays out of the fingerprint only for a string 4.8.0 reads as that string."""

    def test_a_plain_string_set_keeps_its_4_8_0_fingerprint(self):
        cs = _cs().set_property("n1", "name", "Ada")
        assert cs.fingerprint() == _fp_480([{"op": "set_prop", "id": "n1", "key": "name", "value": "Ada"}])

    def test_a_node_string_that_spells_a_number_is_plain_on_a_node(self):
        # 4.8.0 reads the node text '30' as the string '30' (data-model.md): no other kind shares its bytes there
        cs = _cs().set_property("n1", "age", "30")
        assert cs.fingerprint() == _fp_480([{"op": "set_prop", "id": "n1", "key": "age", "value": "30"}])

    def test_plain_string_properties_keep_their_4_8_0_fingerprint(self):
        cs = _cs().create_node("n1", labels=["L"], properties={"a": "x", "b": "y"})
        want = _fp_480([{"op": "create_node", "id": "n1", "labels": ["L"], "props": {"a": "x", "b": "y"}}])
        assert cs.fingerprint() == want

    def test_plain_string_qualifiers_keep_their_4_8_0_fingerprint(self):
        cs = _cs()
        cs.create_relationship("a", "R", "b", qualifiers={"note": "hello"})
        want = _fp_480([{"op": "create_rel", "tuple": {"s": "a", "p": "R", "o": "b", "graph": None},
                         "quals": {"note": "hello"}}])
        assert cs.fingerprint() == want

    def test_ops_without_values_keep_their_4_8_0_fingerprint(self):
        cs = _cs().add_label("n1", "L").remove_property("n1", "k").delete_node("n2")
        want = _fp_480([{"op": "add_label", "id": "n1", "label": "L"}, {"op": "remove_prop", "id": "n1", "key": "k"},
                        {"op": "delete_node", "id": "n2", "mode": "strict"}])
        assert cs.fingerprint() == want

    @pytest.mark.parametrize("value,text_480", [(30, "30"), (0.5, "0.5"), (True, "true"), ([1], "[1]")],
                             ids=["int", "float", "bool", "list"])
    def test_another_kind_gets_a_new_fingerprint(self, value, text_480):
        """The 4.8.0 op that sent the same text meant a string; reusing its idempotency key is a loud conflict."""
        cs = _cs().set_property("n1", "k", value)
        assert cs.fingerprint() != _fp_480([{"op": "set_prop", "id": "n1", "key": "k", "value": text_480}])

    @pytest.mark.parametrize("text", ["true", "false", "[1]", '{"a":1}', "\x00", "\x01x"])
    def test_a_node_string_spelling_another_kind_keeps_its_type(self, text):
        cs = _cs().set_property("n1", "k", text)
        assert cs.fingerprint() != _fp_480([{"op": "set_prop", "id": "n1", "key": "k", "value": text}])

    @pytest.mark.parametrize("text", ["1", "0.95", "true", "[1]"])
    def test_a_qualifier_string_spelling_another_kind_keeps_its_type(self, text):
        cs = _cs().set_qualifier(stmt_id="7", key="w", value=text)
        assert cs.fingerprint() != _fp_480([{"op": "set_qual", "ref": {"stmt_id": "7"}, "key": "w", "value": text}])

    def test_the_string_true_and_the_boolean_true_differ(self):
        assert _cs().set_property("n1", "k", "true").fingerprint() != _cs().set_property("n1", "k", True).fingerprint()

    def test_the_string_30_and_the_integer_30_differ(self):
        assert _cs().set_property("n1", "k", "30").fingerprint() != _cs().set_property("n1", "k", 30).fingerprint()

    def test_integer_and_float_of_one_value_differ(self):
        assert _cs().set_property("n1", "k", 1).fingerprint() != _cs().set_property("n1", "k", 1.0).fingerprint()

    def test_a_mixed_map_drops_only_the_plain_strings(self):
        cs = _cs().create_node("n1", properties={"a": "x", "b": 2})
        scope = {"actor": "a", "actor_type": "human",
                 "ops": [{"op": "create_node", "id": "n1", "props": {"a": "x", "b": "2"}, "types": {"b": "integer"}}]}
        text = json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        assert cs.fingerprint() == hashlib.sha256(text.encode("utf-8")).hexdigest()

    def test_the_wire_keeps_every_type(self):
        """Only the fingerprint drops a plain string's type: the server records every typed op's kinds."""
        op = _cs().set_property("n1", "name", "Ada").to_wire()["ops"][0]
        assert op["type"] == "string"
