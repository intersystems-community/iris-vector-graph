"""4.8.0 review (spec 265 FR-048): the credential rule holds at the server too, and the descriptor bound is the JSON
text the column holds. No IRIS: the live half is tests/e2e/test_480_review_fixes_e2e.py.

Python refused a descriptor holding a credential in ``Observation.__post_init__``, which only a changeset built through
the library reaches; Graph.KG.Ledger.Commit stored whatever arrived. The rule now exists in ObjectScript as well. The two
copies are held to each other here: the lists and patterns are read out of the class source and compared with the
Python ones, so a change to one fails until the other agrees.
"""

import re
from pathlib import Path

import pytest

from iris_vector_graph.ledger import observation as O
from iris_vector_graph.ledger.errors import ObservationCredentialError, ObservationError, from_commit_error

SRC = (Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "Ledger.cls").read_text(encoding="utf-8")


def _method(name: str) -> str:
    m = re.search(rf"^ClassMethod {re.escape(name)}\(.*?^\}}", SRC, re.S | re.M)
    assert m, f"{name} not found"
    return m.group(0)


def _parameter(name: str) -> str:
    m = re.search(rf'^Parameter {name} = "?(.*?)"?;$', SRC, re.M)
    assert m, f"Parameter {name} not found"
    return m.group(1)


# --------------------------------------------------------------------------- #
# the two copies of the rule agree
# --------------------------------------------------------------------------- #


def test_the_credential_names_of_the_server_are_the_pythons():
    assert set(_parameter("CREDNAMEEXACT").split(",")) == set(O._CRED_NAME_EXACT)
    assert tuple(_parameter("CREDNAMEPART").split(",")) == O._CRED_NAME_PART


def test_the_credential_shapes_of_the_server_are_the_pythons_in_the_same_order():
    body = _method("CredentialOfText")
    found = re.findall(r'Set tKind\((\d+)\) = "([^"]*)", tRegex\(\1\) = "((?:[^"]|"")*)"', body)
    server = [(kind, regex.replace('""', '"')) for _, kind, regex in found]
    python = [(kind, pattern.pattern) for kind, pattern in O._VALUE_SHAPES]
    assert server == python
    # the opaque run: the pattern and the two things it must also hold
    assert O._OPAQUE.pattern == "^" + _parameter("CREDOPAQUE") + "$"
    assert "an opaque secret-shaped string" in body


def test_the_limits_of_the_server_are_the_pythons():
    assert int(_parameter("OBSINSTANCEMAX")) == O.INSTANCE_MAX
    assert int(_parameter("OBSKEYSMAX")) == O.CONNECTION_KEYS_MAX
    assert int(_parameter("OBSNAMEMAX")) == O.CONNECTION_NAME_MAX
    assert int(_parameter("OBSVALUEMAX")) == O.CONNECTION_VALUE_MAX
    assert int(_parameter("OBSCONNECTIONMAX")) == O.CONNECTION_TOTAL_MAX
    # ... and the column is as long as the bound
    cls = (Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "LedgerRevision.cls").read_text(
        encoding="utf-8"
    )
    assert f"Property ObsConnection As %String(MAXLEN = {O.CONNECTION_TOTAL_MAX})" in cls


def test_a_commit_is_refused_for_its_observation_before_anything_is_locked_or_written():
    body = _method("CommitInTxn")
    refusal = body.index("ObservationRefusal(")
    assert refusal < body.index("Lock +^IVG.Ledger") < body.index("ApplyAll(")


def test_the_server_refuses_a_descriptor_that_is_too_long_and_does_not_truncate_it():
    body = _method("ObservationRefusal")
    assert "$Length(tJson) > ..#OBSCONNECTIONMAX" in body
    assert "observation_credential" in body and "invalid_observation" in body


def test_the_wire_codes_map_to_the_observation_errors():
    assert isinstance(from_commit_error({"error": "observation_credential", "reason": "x"}), ObservationCredentialError)
    e = from_commit_error({"error": "invalid_observation", "reason": "x"})
    assert isinstance(e, ObservationError) and not isinstance(e, ObservationCredentialError)


# --------------------------------------------------------------------------- #
# the bound is the JSON text of the descriptor, which is what the column holds
# --------------------------------------------------------------------------- #


def _connection_of_json_length(n: int):
    """Four names of two letters, values of letters only (no digit: not an opaque secret): JSON text of exactly n."""
    names = ["aa", "bb", "cc", "dd"]
    total_values = n - 33
    lengths = [256, 256, 256, total_values - 768]
    assert all(1 <= n_ <= 256 for n_ in lengths), lengths
    conn = {name: "x" * length for name, length in zip(names, lengths)}
    assert O.connection_json_length(conn) == n
    return conn


def test_a_descriptor_whose_json_text_is_exactly_the_column_is_accepted_and_one_more_is_refused():
    O.Observation(connection=_connection_of_json_length(1024))
    with pytest.raises(ObservationError, match="1024"):
        O.Observation(connection=_connection_of_json_length(1025))


def test_sixteen_short_names_with_values_under_the_old_count_are_refused_when_their_json_is_over():
    conn = {f"k{i:02d}": "v" * 58 for i in range(16)}  # 16 x (3 + 58) = 976 content characters: under 1024
    assert sum(len(k) + len(v) for k, v in conn.items()) < 1024
    assert O.connection_json_length(conn) > 1024
    with pytest.raises(ObservationError, match="1024"):
        O.Observation(connection=conn)


def test_the_length_is_counted_as_the_column_counts_it():
    # a character outside the BMP is two UTF-16 units; a quote and a backslash are escaped
    assert O.connection_json_length({"a": "\U0001F600"}) == len('{"a":"') + 2 + len('"}')
    assert O.connection_json_length({"a": 'q"b\\'}) == len('{"a":"q\\"b\\\\"}')
