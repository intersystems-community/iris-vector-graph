"""4.9.0 plan item 8 (public PR #14, claim 5): list slices whose bounds are parameters or row values.

Two translator defects gave wrong answers:

- `RETURN $l[$s..$e]` wrote its SQL markers in the order s, e, list, s, e and bound the values list, s, e, s, e, so the
  list was read from the start bound and the bounds from the list.
- After `WITH`, a negative bound from a parameter or a row was compared with the row number as it stood, never counted
  from the end: `l[-3..5]` over range(0, 5) answered [0, 1, 2, 3, 4], not [3, 4], and `items[0..-1]` answered [].

CASES is the table both this file and tests/e2e/test_490_list_slices_e2e.py read. Each row is a query, its parameters
and the list openCypher answers (Neo4j's semantics: bounds count from 0, a negative bound counts from the end, a bound
past either end stops at it, a missing start is 0, a missing end is the length, a null bound makes the slice null).
Every answer is worked out by hand. The e2e file runs each row on IRIS and asserts that answer; these unit tests cannot
run SQL, so they check that the table agrees with an independent oracle (Python's slice, which shares openCypher's
rules for integer bounds) and that every SQL marker is bound to a value of the kind its place in the SQL reads.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

L = [0, 1, 2, 3, 4, 5]  # range(0, 5)
ITEMS = ["a", "b", "c"]

# (id, query, parameters, expected answer, (list, start, end) for the oracle; None when the oracle does not apply)
CASES = [
    # --- before WITH: literal bounds
    ("lit-pos", "RETURN range(0, 5)[1..3] AS r", {}, [1, 2], (L, 1, 3)),
    ("lit-neg", "RETURN range(0, 5)[-3..5] AS r", {}, [3, 4], (L, -3, 5)),
    ("lit-neg-end", "RETURN range(0, 5)[0..-1] AS r", {}, [0, 1, 2, 3, 4], (L, 0, -1)),
    ("lit-no-start", "RETURN range(0, 5)[..-2] AS r", {}, [0, 1, 2, 3], (L, None, -2)),
    ("lit-no-end", "RETURN range(0, 5)[-2..] AS r", {}, [4, 5], (L, -2, None)),
    # --- before WITH: parameter bounds over a parameter list (the marker order defect)
    ("param-pos", "RETURN $l[$s..$e] AS r", {"l": L, "s": 1, "e": 3}, [1, 2], (L, 1, 3)),
    ("param-neg", "RETURN $l[$s..$e] AS r", {"l": L, "s": -3, "e": 5}, [3, 4], (L, -3, 5)),
    ("param-neg-both", "RETURN $l[$s..$e] AS r", {"l": L, "s": -3, "e": -1}, [3, 4], (L, -3, -1)),
    ("param-no-end", "RETURN $l[$s..] AS r", {"l": L, "s": -2}, [4, 5], (L, -2, None)),
    ("param-no-start", "RETURN $l[..$e] AS r", {"l": L, "e": -1}, [0, 1, 2, 3, 4], (L, None, -1)),
    ("param-strings", "RETURN $items[0..$e] AS r", {"items": ITEMS, "e": -1}, ["a", "b"], (ITEMS, 0, -1)),
    ("param-null", "RETURN $l[$s..3] AS r", {"l": L, "s": None}, None, None),
    # --- before WITH: parameter bounds over a literal list
    ("lit-list-param", "RETURN [0, 1, 2, 3, 4, 5][$s..$e] AS r", {"s": -3, "e": -1}, [3, 4], (L, -3, -1)),
    ("lit-list-param-pos", "RETURN [0, 1, 2, 3, 4, 5][$s..$e] AS r", {"s": 1, "e": 3}, [1, 2], (L, 1, 3)),
    # --- before WITH: row-value bounds
    ("row-unwind-neg", "UNWIND [-3] AS s RETURN range(0, 5)[s..5] AS r", {}, [3, 4], (L, -3, 5)),
    ("row-unwind-pos", "UNWIND [1] AS s RETURN range(0, 5)[s..3] AS r", {}, [1, 2], (L, 1, 3)),
    ("row-unwind-no-start", "UNWIND [-1] AS e RETURN range(0, 5)[..e] AS r", {}, [0, 1, 2, 3, 4], (L, None, -1)),
    ("row-unwind-null", "UNWIND [null] AS s RETURN range(0, 5)[s..3] AS r", {}, None, None),
    # --- after WITH: literal bounds
    ("with-lit-neg", "WITH range(0, 5) AS l RETURN l[-3..5] AS r", {}, [3, 4], (L, -3, 5)),
    ("with-lit-items", "WITH ['a', 'b', 'c'] AS items RETURN items[0..-1] AS r", {}, ["a", "b"], (ITEMS, 0, -1)),
    ("with-lit-pos", "WITH range(0, 5) AS l RETURN l[1..3] AS r", {}, [1, 2], (L, 1, 3)),
    ("with-lit-no-end", "WITH range(0, 5) AS l RETURN l[-2..] AS r", {}, [4, 5], (L, -2, None)),
    # --- after WITH: parameter bounds
    ("with-param-neg", "WITH range(0, 5) AS l RETURN l[$s..5] AS r", {"s": -3}, [3, 4], (L, -3, 5)),
    ("with-param-pos", "WITH range(0, 5) AS l RETURN l[$s..$e] AS r", {"s": 1, "e": 3}, [1, 2], (L, 1, 3)),
    ("with-param-neg-both", "WITH range(0, 5) AS l RETURN l[$s..$e] AS r", {"s": -3, "e": -1}, [3, 4],
     (L, -3, -1)),
    ("with-param-items", "WITH $items AS items RETURN items[0..$e] AS r", {"items": ITEMS, "e": -1}, ["a", "b"],
     (ITEMS, 0, -1)),
    ("with-param-list", "WITH $l AS l RETURN l[$s..$e] AS r", {"l": L, "s": -3, "e": 5}, [3, 4], (L, -3, 5)),
    ("with-param-no-start", "WITH range(0, 5) AS l RETURN l[..$e] AS r", {"e": -2}, [0, 1, 2, 3], (L, None, -2)),
    ("with-param-no-end", "WITH range(0, 5) AS l RETURN l[$s..] AS r", {"s": -2}, [4, 5], (L, -2, None)),
    ("with-param-null", "WITH range(0, 5) AS l RETURN l[..$e] AS r", {"e": None}, None, None),
    # the TCK's List2 [10] and [11]
    ("tck-list2-10", "WITH [1, 2, 3] AS list RETURN list[$from..$to] AS r", {"from": 1, "to": 3}, [2, 3],
     ([1, 2, 3], 1, 3)),
    ("tck-list2-11", "WITH [1, 2, 3] AS list RETURN list[$from..$to] AS r", {"from": 3, "to": 1}, [],
     ([1, 2, 3], 3, 1)),
    # --- after WITH: row-value bounds
    ("with-row-neg", "WITH range(0, 5) AS l, -3 AS s RETURN l[s..5] AS r", {}, [3, 4], (L, -3, 5)),
    ("with-row-pos", "WITH range(0, 5) AS l, 1 AS s, 3 AS e RETURN l[s..e] AS r", {}, [1, 2], (L, 1, 3)),
    ("with-row-neg-end", "WITH range(0, 5) AS l, -1 AS e RETURN l[0..e] AS r", {}, [0, 1, 2, 3, 4], (L, 0, -1)),
    ("with-row-items", "WITH ['a', 'b', 'c'] AS items, -1 AS e RETURN items[0..e] AS r", {}, ["a", "b"],
     (ITEMS, 0, -1)),
    ("with-row-no-end", "WITH range(0, 5) AS l, -2 AS s RETURN l[s..] AS r", {}, [4, 5], (L, -2, None)),
    ("with-row-no-start", "WITH range(0, 5) AS l, -2 AS e RETURN l[..e] AS r", {}, [0, 1, 2, 3], (L, None, -2)),
    ("with-row-past-start", "WITH range(0, 5) AS l, -10 AS s RETURN l[s..2] AS r", {}, [0, 1], (L, -10, 2)),
    ("with-row-past-end-neg", "WITH range(0, 5) AS l, -10 AS e RETURN l[0..e] AS r", {}, [], (L, 0, -10)),
    ("with-row-past-end", "WITH range(0, 5) AS l, 10 AS e RETURN l[2..e] AS r", {}, [2, 3, 4, 5], (L, 2, 10)),
    ("with-row-null", "WITH range(0, 5) AS l, null AS s RETURN l[s..2] AS r", {}, None, None),
    ("with-row-param-list", "WITH $l AS l, -3 AS s, -1 AS e RETURN l[s..e] AS r", {"l": L}, [3, 4], (L, -3, -1)),
]

# Stored values: a node (:SLC490 {xs: range(0, 5), i: -3, j: -1}); the e2e file seeds it.
STORED_CASES = [
    ("stored-neg", "MATCH (n:SLC490) RETURN n.xs[n.i..n.j] AS r", {}, [3, 4], (L, -3, -1)),
    ("stored-neg-start", "MATCH (n:SLC490) RETURN n.xs[n.i..] AS r", {}, [3, 4, 5], (L, -3, None)),
    ("stored-param-end", "MATCH (n:SLC490) RETURN n.xs[1..$e] AS r", {"e": -2}, [1, 2, 3], (L, 1, -2)),
    ("stored-with", "MATCH (n:SLC490) WITH n.xs AS xs, n.i AS i RETURN xs[i..] AS r", {}, [3, 4, 5],
     (L, -3, None)),
    ("stored-with-param", "MATCH (n:SLC490) WITH n.xs AS xs RETURN xs[$s..$e] AS r", {"s": -3, "e": -1}, [3, 4],
     (L, -3, -1)),
]

ALL_CASES = CASES + STORED_CASES


def _ids(cases):
    return [c[0] for c in cases]


def translate(query, params):
    r = translate_to_sql(parse_query(query), dict(params))
    sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
    params_ = r.parameters
    # one statement: its parameter list
    if params_ and isinstance(params_[0], list):
        assert len(params_) == 1, params_
        params_ = params_[0]
    return sql, list(params_ or [])


def markers(sql: str) -> list:
    """For each `?` outside a '...' literal or "..." identifier, the code just before it (whitespace dropped)."""
    out, mode, i = [], "c", 0
    while i < len(sql):
        ch = sql[i]
        if mode == "c":
            if ch == "'":
                mode = "s"
            elif ch == '"':
                mode = "d"
            elif ch == "?":
                out.append(re.sub(r"\s+", "", sql[max(0, i - 24):i]))
        elif (mode == "s" and ch == "'") or (mode == "d" and ch == '"'):
            if i + 1 < len(sql) and sql[i + 1] == ch:
                i += 1
            else:
                mode = "c"
        i += 1
    return out


@pytest.mark.parametrize("cid, query, params, expected, oracle", ALL_CASES, ids=_ids(ALL_CASES))
def test_490_the_expected_answer_is_what_an_independent_oracle_gives(cid, query, params, expected, oracle):
    """The hand-written answers agree with Python's slice (openCypher's rules for integer bounds), so the e2e file
    asserts a known answer, not one taken from IVG."""
    if oracle is None:
        assert expected is None  # a null bound makes the slice null
        return
    lst, s, e = oracle
    assert lst[s:e] == expected


@pytest.mark.parametrize("cid, query, params, expected, oracle", ALL_CASES, ids=_ids(ALL_CASES))
def test_490_every_marker_binds_a_value_of_the_kind_its_place_reads(cid, query, params, expected, oracle):
    """A `?` that is JSON_TABLE's list binds the list, and a list is bound only where the SQL reads one (JSON_TABLE's
    first argument, or a column a WITH stage projects). The values were bound list, s, e, s, e against markers s, e,
    list, s, e, so the slice read its list from the start bound."""
    sql, bound = translate(query, params)
    places = markers(sql)
    assert len(places) == len(bound), (sql, bound)
    for place, value in zip(places, bound):
        is_list = isinstance(value, str) and value.startswith("[")
        if place.endswith("JSON_TABLE("):
            assert is_list, (place, value, sql, bound)
        elif is_list:
            assert place.endswith(("SELECT", ",")), (place, value, sql, bound)
