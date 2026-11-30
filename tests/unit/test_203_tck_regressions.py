"""Spec 203 — TCK scenarios that passed at 5fc72b9 (or v2.5.0) and regressed later.

Each class names the openCypher TCK scenario and the commit that broke it
(found by `git bisect`). The tests pin the translator behaviour so the
scenario cannot silently regress again.
"""

import json
import re

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def tr(cypher: str, params: dict | None = None):
    return translate_to_sql(parse_query(cypher), params or {})


class TestWithOrderByAggregationScope:
    """WithOrderBy2 [25], WithOrderBy4 [19]; broken by a6e0d6d.

    The error used to come from IRIS rejecting the generated SQL. a6e0d6d made
    that SQL valid, so the query ran and returned rows instead of failing.
    """

    @pytest.mark.parametrize(
        "sort",
        [
            "count(1)",
            "count(n)",
            "count(1 + n.num1)",
            "max(n.num2) DESC",
            "max(n.num2), n.name",
            "n.name ASC, max(n.num2) DESC",
        ],
    )
    def test_aggregate_sort_in_a_non_aggregating_with_is_invalid(self, sort):
        with pytest.raises(SyntaxError, match="InvalidAggregation"):
            tr(f"MATCH (n) WITH n.num1 AS foo ORDER BY {sort} RETURN foo AS foo")

    def test_unprojected_variable_beside_an_aggregate_is_undefined(self):
        with pytest.raises(SyntaxError, match="UndefinedVariable"):
            tr(
                "MATCH (me:Person)--(you:Person) WITH count(you.age) AS agg "
                "ORDER BY me.age + count(you.age) RETURN *"
            )

    def test_sorting_an_aggregating_with_by_its_alias_translates(self):
        tr("MATCH (n) WITH n.name AS name, count(*) AS c ORDER BY c DESC RETURN name, c")

    def test_sorting_a_non_aggregating_with_by_an_unprojected_property_translates(self):
        tr("MATCH (n) WITH n.name AS name ORDER BY n.age RETURN name")


class TestRepeatedListPredicatesAreHoisted:
    """Precedence1 [23], [25]; broken by bcdd94b.

    bcdd94b's 3VL CASE repeats its condition, so `all(...) AND any(...)` puts
    four JSON_TABLE readers in the final SELECT. IRIS fails at Prepare with
    -400 <LIST>LoadTableFunction and the query returns no rows. Each repeated
    list predicate is now computed once, in a derived table that keeps the
    stage's name.
    """

    QUERY = (
        "UNWIND [true, false, null] AS a UNWIND [true, false, null] AS b "
        "WITH collect((a <= b IS NULL) = (a <= (b IS NULL))) AS eq, "
        "collect((a <= b IS NULL) <> ((a <= b) IS NULL)) AS neq "
        "RETURN all(x IN eq WHERE x) AND any(x IN neq WHERE x) AS result"
    )

    @pytest.mark.parametrize("comp", ["=", "<="])
    def test_repeated_list_predicates_are_computed_once(self, comp):
        sql = tr(self.QUERY.replace("<=", comp)).sql
        assert sql.count("JSON_TABLE(Stage1.eq") == 1
        assert sql.count("JSON_TABLE(Stage1.neq") == 1
        assert ") Stage1" in sql

    def test_a_list_predicate_used_once_is_not_hoisted(self):
        sql = tr(
            "UNWIND [1, 2] AS a WITH collect(a) AS xs RETURN any(x IN xs WHERE x > 1) AS r"
        ).sql
        assert "__lp" not in sql

    def test_a_repeated_in_list_subquery_is_not_hoisted(self):
        # List5 [3]: `x IN (SELECT ...)` is a row set, not a scalar column.
        sql = tr("WITH [1, 2, 3] AS list RETURN 3 IN list[0..1] AS r").sql
        assert "__lp" not in sql

    def test_plain_comparisons_keep_three_valued_logic(self):
        sql = tr(self.QUERY).sql
        assert "THEN 0 ELSE NULL END" in sql


class TestIntegerIdIsAProperty:
    """Comparison1 [10]; broken by 5332b6f.

    CREATE uses `id` as the node identifier only when it is a string; an
    integer `id` is stored as a property. 5332b6f made MATCH `{id: ...}`
    always compare node_id, so an integer id never matched its own node.
    """

    def test_integer_id_matches_the_property(self):
        sql = tr("MATCH (p:TheLabel {id: 4611686018427387905}) RETURN p.id").sql
        assert "node_id = 4611686018427387905" not in sql
        # a stored number of that value (4.7.0 row 24); past a double's precision, its canonical text
        assert ".val) = '4611686018427387905'" in sql and "BETWEEN 4 AND 9" in sql, sql

    def test_string_id_still_matches_node_id(self):
        sql = tr("MATCH (p:TheLabel {id: 'abc'}) RETURN p.id").sql
        assert ".node_id = " in sql

    def test_integer_id_on_a_relationship_endpoint_matches_the_property(self):
        sql = tr("MATCH (a {id: 7})-[:R]->(b) RETURN b").sql
        assert "node_id = 7" not in sql


class TestWeekYearUsesMod:
    """Temporal5 [1]; broken by 074270f.

    The ISO weekYear expression used `%`, which IRIS SQL rejects at Prepare
    (-1), so any RETURN with `d.weekYear` returned no rows.
    """

    @pytest.mark.parametrize(
        "create", ["date({year: 1984, month: 10, day: 11})", "localdatetime('1984-10-11T12:00')"]
    )
    def test_week_year_sql_has_no_percent_modulo(self, create):
        sql = tr(f"WITH {create} AS d RETURN d.weekYear").sql
        assert " % 7" not in sql
        assert "CY_TEMPORAL_FIELD(" in sql


class TestLabelsRejectsNonNodes:
    """Graph3 [9]; broken by feb1056.

    `list[1]` used to fail to parse, which satisfied the scenario's TypeError by
    accident. feb1056 parses it, and labels() of the integer returned [].
    """

    def test_labels_of_a_literal_list_element_is_a_type_error(self):
        with pytest.raises(TypeError, match="InvalidArgumentValue"):
            tr("MATCH (a) WITH [a, 1] AS list RETURN labels(list[1]) AS l")

    def test_labels_of_a_scalar_literal_is_a_type_error(self):
        with pytest.raises(TypeError, match="InvalidArgumentValue"):
            tr("RETURN labels(1) AS l")

    @pytest.mark.parametrize(
        "cypher",
        [
            "MATCH (a) WITH [a, 1] AS list RETURN labels(list[0]) AS l",
            "MATCH (a) RETURN labels(a) AS l",
            "RETURN labels(null) AS l",
        ],
    )
    def test_labels_of_a_node_or_null_translates(self, cypher):
        tr(cypher)


_LT = "localtime({hour: 12, minute: 31, second: 14, nanosecond: 645876123})"
_T = "time({hour: 12, minute: 31, second: 14, microsecond: 645876, timezone: '+01:00'})"
_D = "date({year: 1984, month: 10, day: 11})"
_LDT = (
    "localdatetime({year: 1984, week: 10, dayOfWeek: 3, hour: 12, minute: 31, "
    "second: 14, millisecond: 645})"
)
_DT = "datetime({year: 1984, month: 10, day: 11, hour: 12, timezone: '+01:00'})"


class TestTemporalProjectionFromVariables:
    """Temporal3 [3]-[11], never ported from worktree-agent-a96a31b.

    Main carried a96a31b's `_build_temporal_from_variable_map` but never called
    it; the older `_build_date_sql_from_dynamic_base` appended IANA zone names
    raw (`...Pacific/Honolulu`), dropped fractional seconds and the `Z` suffix.
    """

    @pytest.mark.parametrize(
        "with_, expr, expected",
        [
            (f"{_LT} AS other", "time(other)", "12:31:14.645876123Z"),
            (f"{_T} AS other", "time({time: other, timezone: '+05:00'})", "16:31:14.645876+05:00"),
            (
                f"{_LT} AS other",
                "localdatetime({year: 1984, month: 10, day: 11, time: other})",
                "1984-10-11T12:31:14.645876123",
            ),
            (
                f"{_D} AS otherDate, {_LDT} AS otherTime",
                "localdatetime({date: otherDate, time: otherTime})",
                "1984-10-11T12:31:14.645",
            ),
            (f"{_DT} AS other", "localdatetime({datetime: other})", "1984-10-11T12:00"),
            (
                f"{_D} AS other",
                "datetime({date: other, day: 28, hour: 10, minute: 10, second: 10, "
                "timezone: 'Pacific/Honolulu'})",
                "1984-10-28T10:10:10-10:00[Pacific/Honolulu]",
            ),
            (
                f"{_LT} AS other",
                "datetime({year: 1984, month: 10, day: 11, time: other})",
                "1984-10-11T12:31:14.645876123Z",
            ),
            (
                f"{_D} AS otherDate, {_LT} AS otherTime",
                "datetime({date: otherDate, time: otherTime, day: 28, second: 42, "
                "timezone: 'Pacific/Honolulu'})",
                "1984-10-28T12:31:42.645876123-10:00[Pacific/Honolulu]",
            ),
            (
                f"{_LDT} AS other",
                "datetime({datetime: other, day: 28, second: 42, timezone: 'Pacific/Honolulu'})",
                "1984-03-28T12:31:42.645-10:00[Pacific/Honolulu]",
            ),
        ],
    )
    def test_projection_result(self, iris_cursor, with_, expr, expected):
        t = tr(f"WITH {with_} RETURN {expr} AS result")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert iris_cursor.fetchall()[0][0] == expected


class TestDurationKeepsHoursPastADay:
    """Temporal7 [6]; the hours → days carry came in with 3b88ee5.

    A duration stores days and seconds separately, so `{days: 13, hours: 40}`
    is not `{days: 14, hours: 16}` and the two are not equal.
    """

    def test_hours_are_not_folded_into_days(self):
        sql = tr("RETURN duration({days: 13, hours: 40, minutes: 13, seconds: 10}) AS d").sql
        assert "'P13DT40H13M10S'" in sql

    def test_seconds_still_carry_into_minutes_and_hours(self):
        sql = tr("RETURN duration({days: 14, hours: 16, minutes: 12, seconds: 70}) AS d").sql
        assert "'P14DT16H13M10S'" in sql


class TestListMembershipIsOneReader:
    """Precedence1 [26], [28]; never ported from worktree-agent-a634adb.

    The 3VL CASE repeats its condition, so each nested `b IN c` over a JSON
    list was copied into the stage up to eight times, and IRIS failed at Prepare
    with -400 <LIST>LoadTableFunction. Membership is now one scalar subquery
    returning 1, 0 or NULL, which the CASE passes through.
    """

    QUERY = (
        "UNWIND [true, false, null] AS a UNWIND [true, false, null] AS b "
        "UNWIND [[], [true], [false], [null], [true, false], [true, false, null]] AS c "
        "WITH collect((a OP b IN c) = (a OP (b IN c))) AS eq, "
        "collect((a OP b IN c) <> ((a OP b) IN c)) AS neq "
        "RETURN all(x IN eq WHERE x) AND any(x IN neq WHERE x) AS result"
    )

    @pytest.mark.parametrize("op", ["=", "<>", "<", ">", "<=", ">=", "OR", "XOR", "AND"])
    def test_precedence_scenario_returns_true(self, iris_cursor, op):
        t = tr(self.QUERY.replace("OP", op))
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert iris_cursor.fetchall()[0][0] == 1

    def test_membership_is_not_repeated_by_the_3vl_case(self):
        sql = tr(
            "UNWIND [1, null] AS b UNWIND [[1], []] AS c WITH collect(b IN c) AS xs RETURN xs"
        ).sql
        assert sql.count("JSON_TABLE(u1.c") == 1

    @pytest.mark.parametrize(
        "b, c, expected",
        [
            ("null", "[]", 0),
            ("null", "[1]", None),
            ("1", "[2, null]", None),
            ("1", "[1, null]", 1),
            ("2", "[1]", 0),
        ],
    )
    def test_membership_three_valued_result(self, iris_cursor, b, c, expected):
        t = tr(f"WITH {b} AS b, {c} AS c RETURN b IN c AS r")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert iris_cursor.fetchall()[0][0] == expected


class TestListConcatFunctionsAreSchemaQualified:
    """Quantifier9-12 invariants; `list + x` at runtime.

    The runtime concat emitted a bare `JSON_VALUE`, which IRIS resolves
    against the default schema (Graph_KG) and rejects with -359, so every
    query that appends to a collected list returned no rows.
    """

    def test_runtime_concat_uses_the_sqluser_udf(self):
        sql = tr(
            "WITH [1, 2] AS l UNWIND l AS x WITH [y IN l | y] AS list, x "
            "RETURN list + x AS r"
        ).sql
        assert "Graph_KG.LIST_CONCAT(" in sql
        assert " JSON_VALUE(" not in sql.replace("Graph_KG.JSON_VALUE(", "")

    @pytest.mark.parametrize(
        "cypher, expected",
        [
            (
                "WITH [1, 2] AS l UNWIND l AS x WITH [y IN l | y] AS list, x RETURN list + x AS r",
                ["[1,2,1]", "[1,2,2]"],
            ),
            ("WITH [1, 'a'] AS a, [[2], {k: 1}] AS b RETURN a + b AS r", ['[1,"a",[2],{"k":1}]']),
            ("WITH [1] AS a UNWIND ['x', 'y'] AS s RETURN a + s AS r", ['[1,"x"]', '[1,"y"]']),
        ],
    )
    def test_runtime_concat_result(self, iris_cursor, cypher, expected):
        t = tr(cypher)
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert sorted(r[0].replace(" ", "") for r in iris_cursor.fetchall()) == expected


class TestQuantifierComparisonIsOneReaderEach:
    """Quantifier9 [3]-[5], Quantifier11 [3]-[6], Quantifier12 [3]-[5].

    `none(...) = (NOT any(...))` wrapped each quantifier in two nested 3VL
    CASEs, and a grouping WITH repeats the expression again, so the stage held
    twelve JSON_TABLE readers and IRIS failed at Prepare with -400
    <LIST>LoadTableFunction. A quantifier is already a 1/0/NULL scalar, so
    NOT and =/<> between such scalars are now arithmetic on it.
    """

    INV = "none(x IN list WHERE x = 2) = (NOT any(x IN list WHERE x = 2))"

    def test_each_quantifier_is_read_once(self):
        sql = tr(f"WITH [1, 2, 3] AS list RETURN {self.INV} AS result").sql
        assert sql.count("JSON_TABLE(") == 2

    @pytest.mark.parametrize(
        "cypher, expected",
        [
            (f"UNWIND [[1, 2, 3], [4], [null]] AS list WITH {INV} AS result, count(*) AS cnt RETURN result", [None, 1]),
            ("WITH [null] AS l RETURN NOT any(x IN l WHERE x = 2) AS r", [None]),
            ("WITH [2] AS l RETURN NOT any(x IN l WHERE x = 2) AS r", [0]),
            ("WITH [1] AS l RETURN any(x IN l WHERE x = 2) <> all(x IN l WHERE x = 1) AS r", [1]),
        ],
    )
    def test_quantifier_comparison_result(self, iris_cursor, cypher, expected):
        t = tr(cypher)
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        got = [r[0] for r in iris_cursor.fetchall()]
        assert sorted(got, key=lambda v: (v is not None, v)) == expected


class TestReverseReadsItsArgumentOnce:
    """Quantifier9-12 invariants; `reverse(list)` on a stage variable.

    The runtime string-or-list dispatch named the argument three times. IRIS
    inlines CTEs, so three chained `CASE ... reverse(list) ... + x` stages
    expanded to dozens of JSON_TABLE readers and failed at Prepare with
    -400 <LIST>LoadTableFunction. One UDF now handles both kinds.
    """

    def test_variable_argument_appears_once(self):
        sql = tr("WITH [1, 2] AS list RETURN reverse(list) AS r").sql
        assert sql.count("Graph_KG.CY_REVERSE(") == 1
        assert "LIST_REVERSE" not in sql

    @pytest.mark.parametrize(
        "cypher, expected",
        [
            ("WITH [1, null, true, 'a', [2], {k: 1}] AS l RETURN reverse(l) AS r", '[{"k":1},[2],"a",true,null,1]'),
            ("WITH 'abc' AS s RETURN reverse(s) AS r", "cba"),
            ("RETURN reverse([1, false]) AS r", "[false,1]"),
        ],
    )
    def test_reverse_result(self, iris_cursor, cypher, expected):
        t = tr(cypher)
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert iris_cursor.fetchall()[0][0].replace(" ", "") == expected


class TestGroupedListPredicatesAreHoisted:
    """Quantifier9 [5], Quantifier10 [4], Quantifier11 [6], Quantifier12 [5].

    `none(...) = (size([x IN list WHERE ...]) = 0)` in a grouping WITH is
    repeated by the 3VL CASE and again by GROUP BY, which put twelve
    JSON_TABLE readers over an inlined chain of stages and failed at Prepare
    with -400 <LIST>LoadTableFunction. The hoist now reaches into the
    aggregating subquery and also computes repeated comprehensions once.
    """

    INV = "none(x IN list WHERE x = 2) = (size([x IN list WHERE x = 2 | x]) = 0)"

    def test_each_reader_is_computed_once(self):
        sql = tr(f"WITH [1, 2] AS list WITH {self.INV} AS result, count(*) AS cnt RETURN result").sql
        assert sql.count("JSON_TABLE(") == 2
        assert "__lp" in sql

    @pytest.mark.parametrize(
        "cypher, expected",
        [
            (f"UNWIND [[1, 2], [3], [null], []] AS list WITH {INV} AS result, count(*) AS cnt RETURN result", [None, 1]),
            ("UNWIND [[2], [3], [2, 2]] AS l WITH size([x IN l WHERE x = 2 | x]) AS s, count(*) AS c "
             "RETURN s, c", [(0, 1), (1, 1), (2, 1)]),
        ],
    )
    def test_grouped_result(self, iris_cursor, cypher, expected):
        t = tr(cypher)
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        rows = [r[0] if len(r) == 1 else tuple(r) for r in iris_cursor.fetchall()]
        assert sorted(rows, key=lambda v: (v is not None, v)) == expected


_DUR = "duration({years: 12, months: 5, days: 14, hours: 16, minutes: 12, seconds: 70, nanoseconds: 2})"
_DUR_FRAC = (
    "duration({years: 12.5, months: 5.5, days: 14.5, hours: 16.5, minutes: 12.5, "
    "seconds: 70.5, nanoseconds: 3})"
)


class TestTemporalArithmetic:
    """Temporal8 [1]-[7], WithOrderBy2 date-expression sorts.

    `x + d.dur` went to the list concat, `-`, `*` and `/` cast both operands
    to DOUBLE, so a temporal value plus or minus a duration, and a duration
    times a number, returned no rows. Graph_KG.CY_TEMPORAL_ARITH does the
    calendar arithmetic when an operand is a duration string.
    """

    def test_fractional_years_carry_into_months(self):
        sql = tr(f"RETURN {_DUR_FRAC} AS d").sql
        assert "'P12Y11M29DT33H58M13.500000003S'" in sql

    def test_property_minus_property_checks_for_a_duration(self):
        sql = tr("MATCH (a:A), (b:B) RETURN a.d - b.d AS r").sql
        assert "Graph_KG.CY_TEMPORAL_ARITH(" in sql

    @pytest.mark.parametrize(
        "x, expected_sum, expected_diff",
        [
            ("date({year: 1984, month: 10, day: 11})", "1997-03-25", "1972-04-27"),
            ("localtime({hour: 12, minute: 31, second: 14, nanosecond: 1})",
             "04:44:24.000000003", "20:18:03.999999999"),
            ("localdatetime({year: 1984, month: 10, day: 11, hour: 12, minute: 31, second: 14, nanosecond: 1})",
             "1997-03-26T04:44:24.000000003", "1972-04-26T20:18:03.999999999"),
        ],
    )
    def test_temporal_plus_minus_duration(self, iris_cursor, x, expected_sum, expected_diff):
        t = tr(f"WITH {x} AS x, {_DUR} AS d RETURN x + d AS s, x - d AS df")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert tuple(iris_cursor.fetchall()[0]) == (expected_sum, expected_diff)

    @pytest.mark.parametrize(
        "expr, expected",
        [
            ("d + d", "P24Y10M28DT32H26M20.000000004S"),
            ("d - d", "PT0S"),
            ("d * 0.5", "P6Y2M22DT13H21M8.000000001S"),
            ("d / 2", "P6Y2M22DT13H21M8.000000001S"),
        ],
    )
    def test_duration_arithmetic(self, iris_cursor, expr, expected):
        t = tr(f"WITH {_DUR} AS d RETURN {expr} AS r")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert iris_cursor.fetchall()[0][0] == expected

    # ``a / b`` is integer division: openCypher truncates toward zero, so 5 / 2
    # is 2 (TCK Precedence2 [1] row `* + /`: 4 * 2 + 3 / 2 = 9). This case
    # answered 2.5 before 4.6.0 (R240/R259/R273); the temporal operators must not
    # change what the numeric ones answer. Read through execute_cypher, which types
    # the value: the raw cursor reads '7' under driver 5.4.1 and 7 under 5.4.0.
    @pytest.mark.parametrize(
        "expr, expected",
        [("a + b", 7), ("a - b", 3), ("a * b", 10), ("a / b", 2), ("s + t", "ab")],
    )
    def test_non_temporal_arithmetic_is_unchanged(self, iris_connection, expr, expected):
        from iris_vector_graph.engine import IRISGraphEngine

        result = IRISGraphEngine(iris_connection).execute_cypher(
            f"WITH 5 AS a, 2 AS b, 'a' AS s, 'b' AS t RETURN {expr} AS r"
        )
        assert result["rows"] == [[expected]]


class TestAccessorsOnUntypedTemporalValues:
    """Temporal5 [3]-[7]: `MATCH (v) WITH v.date AS d RETURN d.hour`.

    A stage variable read from a property has no static temporal type, so
    `d.hour` became JSON_VALUE on a temporal string, which fails at runtime.
    The accessor now dispatches on the value's shape.
    """

    @pytest.mark.parametrize(
        "value, props, expected",
        [
            ("12:31:14.645876123", "d.hour, d.minute, d.second, d.millisecond, d.microsecond, d.nanosecond",
             (12, 31, 14, 645, 645876, 645876123)),
            ("1984-11-11T12:31:14.645876123+01:00", "d.year, d.month, d.day, d.hour, d.nanosecond",
             (1984, 11, 11, 12, 645876123)),
            ("1984-11-11", "d.year, d.month, d.day", (1984, 11, 11)),
            ("P1Y4M10DT1H1M1.001S", "d.years, d.months, d.days, d.hours, d.seconds",
             (1, 16, 10, 1, 3661)),
        ],
    )
    def test_accessor_on_a_stage_value(self, iris_cursor, value, props, expected):
        t = tr(f"WITH ['{value}'] AS l UNWIND l AS x WITH x AS d RETURN {props}")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert tuple(int(v) for v in iris_cursor.fetchall()[0]) == expected

    def test_map_value_still_uses_json_value(self, iris_cursor):
        t = tr("WITH [{hour: 3}] AS l UNWIND l AS x WITH x AS d RETURN d.hour")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert int(iris_cursor.fetchall()[0][0]) == 3


class TestCalendarAccessors:
    """Temporal5 [2], [5], [6]: ISO week, leap-year dayOfQuarter, zone and epoch.

    `{fn WEEK}` is not ISO, dayOfQuarter hardcoded non-leap offsets, and a
    `[Zone]` suffix broke timezone/offset parsing and the epoch ignored the
    offset. CY_TEMPORAL_FIELD computes all of them from the ISO string.
    """

    DT = "1984-11-11T12:31:14.645876123+01:00[Europe/Stockholm]"

    def _row(self, iris_cursor, q):
        t = tr(q)
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        return iris_cursor.fetchall()[0]

    def test_datetime_calendar_fields_with_zone_name(self, iris_cursor):
        row = self._row(
            iris_cursor,
            f"WITH ['{self.DT}'] AS l UNWIND l AS x WITH x AS d RETURN d.week, d.weekYear, "
            "d.ordinalDay, d.weekDay, d.dayOfQuarter, d.timezone, d.offset, d.offsetMinutes, "
            "d.offsetSeconds, d.epochSeconds, d.epochMillis",
        )
        assert tuple(row[:5]) == (45, 1984, 316, 7, 42)
        assert tuple(row[5:7]) == ("Europe/Stockholm", "+01:00")
        assert tuple(int(v) for v in row[7:]) == (60, 3600, 469020674, 469020674645)

    def test_typed_datetime_uses_offset_for_epoch(self, iris_cursor):
        row = self._row(
            iris_cursor,
            "WITH datetime('2015-07-21T21:40:32.142+0100') AS d RETURN d.epochSeconds",
        )
        assert int(row[0]) == 1437511232

    def test_last_iso_week_belongs_to_previous_year(self, iris_cursor):
        row = self._row(iris_cursor, "WITH date('1984-01-01') AS d RETURN d.weekYear, d.week")
        assert tuple(int(v) for v in row) == (1983, 52)

    def test_leap_year_day_of_quarter(self, iris_cursor):
        row = self._row(iris_cursor, "WITH date('1984-03-01') AS d RETURN d.dayOfQuarter")
        assert int(row[0]) == 61

    def test_negative_fractional_duration_floors_seconds(self, iris_cursor):
        """Temporal10 [1] @1.4: seconds is floored, nanosecondsOfSecond non-negative."""
        row = self._row(
            iris_cursor,
            "WITH duration.between(localdatetime('2018-01-02T10:00:00.1'), "
            "localdatetime('2018-01-01T10:00:00.2')) AS d RETURN d.seconds, d.nanosecondsOfSecond",
        )
        assert tuple(int(v) for v in row) == (-86400, 100000000)


class TestCurrentTemporalValues:
    """Temporal10 [12]: no-arg `date()` etc. read one statement clock, not NULL."""

    @pytest.mark.parametrize("fn", ["localtime", "time", "date", "localdatetime", "datetime"])
    def test_same_clock_gives_zero_duration(self, iris_cursor, fn):
        t = tr(f"RETURN duration.inSeconds({fn}(), {fn}()) AS duration")
        iris_cursor.execute(t.sql, t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters)
        assert iris_cursor.fetchall()[0][0] == "PT0S"

    def test_date_is_today(self, iris_cursor):
        import datetime as _dt

        t = tr("RETURN date() AS d")
        iris_cursor.execute(t.sql, t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters)
        assert iris_cursor.fetchall()[0][0] == _dt.datetime.now(_dt.timezone.utc).date().isoformat()


class TestDurationAcrossZoneAndLocal:
    """Temporal10 [8]: a local operand is read in the zoned operand's zone (DST day)."""

    Z0 = "datetime({year: 2017, month: 10, day: 29, hour: 0, timezone: 'Europe/Stockholm'})"
    Z4 = "datetime({year: 2017, month: 10, day: 29, hour: 4, timezone: 'Europe/Stockholm'})"

    @pytest.mark.parametrize(
        "lhs, rhs, expected",
        [
            (Z0, "localdatetime({year: 2017, month: 10, day: 29, hour: 4})", "PT5H"),
            (Z0, "localtime({hour: 4})", "PT5H"),
            ("localdatetime({year: 2017, month: 10, day: 29, hour: 0 })", Z4, "PT5H"),
            ("localtime({hour: 0 })", Z4, "PT5H"),
            ("date({year: 2017, month: 10, day: 29})", Z4, "PT5H"),
            (Z0, "date({year: 2017, month: 10, day: 30})", "PT25H"),
        ],
    )
    def test_in_seconds(self, iris_cursor, lhs, rhs, expected):
        t = tr(f"RETURN duration.inSeconds({lhs}, {rhs}) AS duration")
        iris_cursor.execute(t.sql, t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters)
        assert iris_cursor.fetchall()[0][0] == expected


class TestZonedTimeOrdering:
    """Temporal7 [3] @1.1: ordering of zoned times compares instants, not strings."""

    def test_offset_applied(self, iris_cursor):
        t = tr(
            "WITH time({hour: 10, minute: 0, timezone: '+01:00'}) AS x, "
            "time({hour: 9, minute: 35, second: 14, nanosecond: 645876123, timezone: '+00:00'}) AS d "
            "RETURN x > d, x < d, x >= d, x <= d"
        )
        iris_cursor.execute(t.sql, t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters)
        assert tuple(int(v) for v in iris_cursor.fetchall()[0]) == (0, 1, 0, 1)


def _rows(cur, t):
    cur.execute(t.sql, t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters)
    return [r[0] for r in cur.fetchall()]


class TestOrderBySortKey:
    """WithOrderBy1/ReturnOrderBy1: ORDER BY follows Cypher orderability via Graph_KG.CY_SORT_KEY."""

    def test_with_order_by_emits_sort_key(self):
        assert "CY_SORT_KEY" in tr("UNWIND [2, 1] AS x WITH x ORDER BY x RETURN x").sql

    def test_return_order_by_emits_sort_key(self):
        assert "CY_SORT_KEY" in tr("UNWIND [2, 1] AS x RETURN x ORDER BY x").sql

    def test_key_orders_numbers(self, iris_cursor):
        vals = ["-100", "-2", "-1.5", "-1", "-.001", "0", ".001", "1", "1.5", "2", "10", "123456789012"]
        keys = []
        for v in vals:
            iris_cursor.execute("SELECT Graph_KG.CY_SORT_KEY(?, 'x')", [v])
            keys.append(iris_cursor.fetchone()[0])
        assert keys == sorted(keys)

    def test_lists_sort_elementwise(self, iris_cursor):
        t = tr(
            "UNWIND [[], ['a'], ['a', 1], [1], [1, 'a'], [1, null], [null, 1], [null, 2]] AS lists "
            "WITH lists ORDER BY lists LIMIT 4 RETURN lists"
        )
        assert _rows(iris_cursor, t) == ["[]", '["a"]', '["a",1]', "[1]"]

    def test_zoned_times_sort_by_instant(self, iris_cursor):
        t = tr(
            "UNWIND [time({hour: 10, minute: 35, timezone: '-08:00'}), "
            "time({hour: 12, minute: 35, second: 15, timezone: '+05:00'})] AS t "
            "RETURN t ORDER BY t"
        )
        assert _rows(iris_cursor, t)[0].startswith("12:35:15")

    def test_nulls_last_ascending_first_descending(self, iris_cursor):
        asc = _rows(iris_cursor, tr("UNWIND [2, null, 1] AS x RETURN x ORDER BY x"))
        desc = _rows(iris_cursor, tr("UNWIND [2, null, 1] AS x RETURN x ORDER BY x DESC"))
        assert asc[-1] is None and desc[0] is None


class TestScalarVarComparison:
    """WithOrderBy1 [45]: `x < value` on untyped scalar variables agrees with ORDER BY (Graph_KG.CY_CMP)."""

    def test_var_var_ordering_emits_cy_cmp(self):
        t = tr("WITH [1, 2] AS vs UNWIND vs AS v RETURN [x IN vs WHERE x < v] AS lt")
        assert "CY_CMP" in t.sql

    def test_property_comparison_does_not_use_cy_cmp(self):
        assert "CY_CMP" not in tr("MATCH (n) WHERE n.x < 3 RETURN n").sql

    def test_lists_compare_elementwise(self, iris_cursor):
        t = tr(
            "WITH [[2, 2], [1], [1, -20], []] AS values UNWIND values AS value "
            "RETURN size([x IN values WHERE x < value]) AS c ORDER BY value"
        )
        assert _rows(iris_cursor, t) == [0, 1, 2, 3]

    def test_zoned_times_compare_by_instant(self, iris_cursor):
        t = tr(
            "WITH [time({hour: 10, minute: 35, timezone: '-08:00'}), "
            "time({hour: 12, minute: 35, second: 15, timezone: '+05:00'})] AS values "
            "UNWIND values AS value RETURN size([x IN values WHERE x < value]) AS c ORDER BY value"
        )
        assert _rows(iris_cursor, t) == [0, 1]

    def test_cross_type_is_null(self, iris_cursor):
        iris_cursor.execute("SELECT Graph_KG.CY_CMP('a', '1')")
        assert iris_cursor.fetchone()[0] is None


def _param_count_ok(t) -> bool:
    return t.sql.count("?") == len(t.parameters[0])


class TestOptionalMatchIsAllOrNothing:
    """Match7 [9], [11]; MatchWhere6 [7].

    A multi-hop OPTIONAL MATCH used to be a flat chain of LEFT OUTER JOINs, so a
    partial match (first hop found, second not) survived as an extra NULL row
    next to the full match. The hops of one OPTIONAL MATCH now form one nested
    join group, so they null out together, and the optional WHERE and the
    per-pattern edge-uniqueness guards join the group's ON instead of the
    statement's WHERE.
    """

    def test_two_hop_optional_is_one_nested_join_group(self):
        t = tr("MATCH (a:Single), (c:C) OPTIONAL MATCH (a)-->(b)-->(c) RETURN b")
        assert "LEFT OUTER JOIN (" in t.sql
        # inner hops are plain joins inside the group
        grp = t.sql[t.sql.index("LEFT OUTER JOIN (") :]
        assert grp.count("LEFT OUTER JOIN") == 1
        # the uniqueness guard moved into the group's ON, not the WHERE
        where = t.sql[t.sql.rindex("WHERE ") :] if "\nWHERE " in t.sql else ""
        assert "e6.s IS NULL" not in where
        assert _param_count_ok(t)

    def test_optional_where_goes_into_the_group(self):
        t = tr(
            "MATCH (a)-[r {name: 'r1'}]-(b) OPTIONAL MATCH (b)-[r2]-(c) "
            "WHERE r <> r2 RETURN a, b, c"
        )
        assert "LEFT OUTER JOIN (" in t.sql
        assert ".node_id IS NULL OR" not in t.sql
        assert _param_count_ok(t)

    def test_optional_where_on_property_of_far_node(self):
        t = tr(
            "MATCH (x:X) OPTIONAL MATCH (x)-[:E1]->(y:Y)-[:E2]->(z:Z) "
            "WHERE x.val < z.val RETURN x, y, z"
        )
        assert "LEFT OUTER JOIN (" in t.sql
        assert "n4.node_id IS NULL OR" not in t.sql
        assert _param_count_ok(t)

    def test_single_hop_optional_without_where_is_unchanged(self):
        t = tr("MATCH (a) OPTIONAL MATCH (a)-[:R]->(b) RETURN a, b")
        assert "LEFT OUTER JOIN (" not in t.sql


class TestUndirectedRelationshipInlineProperties:
    """Match7 [11]: `(a)-[r {name: 'r1'}]-(b)` ignored the property map, so both
    edges matched. The undirected CTE now filters on its qualifiers too."""

    def test_undirected_inline_property_filters_the_edge(self):
        t = tr("MATCH (a)-[r {name: 'r1'}]-(b) RETURN a")
        assert "JSON_VALUE(e" in t.sql and "qualifiers, '$.name')" in t.sql


def _where_exists(t) -> str:
    return t.sql[t.sql.index("EXISTS (") :]


class TestPatternPredicateShape:
    """Pattern1 [10], [13], [18]; MatchWhere4 [2].

    A pattern predicate (`WHERE (n)-[..]-(m)`) kept only the first relationship
    type, ignored `*N..M` bounds, dropped labels on bound nodes and left
    anonymous interior nodes unconnected.
    """

    def test_every_alternative_type_is_accepted(self):
        t = tr("MATCH (n), (m) WHERE (n)-[:REL1|REL2|REL3]-(m) RETURN n, m")
        assert "IN ('REL1', 'REL2', 'REL3')" in _where_exists(t)

    def test_fixed_length_var_length_is_unrolled_with_distinct_edges(self):
        t = tr("MATCH (n) WHERE (n)-[:REL1*2]-() RETURN n")
        ex = _where_exists(t)
        assert ex.count("rdf_edges ex") == 2
        assert ".edge_id <> " in ex
        assert _param_count_ok(t)

    def test_bounded_range_is_a_disjunction_of_lengths(self):
        t = tr("MATCH (n), (m) WHERE (n)-[:R*1..2]->(m) RETURN n")
        assert t.sql.count("EXISTS (SELECT 1 FROM") == 2

    def test_label_on_bound_node_is_checked(self):
        t = tr("MATCH (a), (b) WHERE (a)-[:T]->(b:MissingLabel) RETURN b")
        assert "rdf_labels" in _where_exists(t)
        assert "MissingLabel" in t.parameters[0]
        assert _param_count_ok(t)

    def test_anonymous_interior_node_links_both_hops(self):
        t = tr("MATCH (a), (b) WHERE (a)-[:X]->()-[:Y]->(b) RETURN a")
        ex = _where_exists(t)
        assert "ex2.o_id = n" in ex or "ex3.o_id = n" in ex
        assert ex.count(".s = n") >= 2


def _edge_insert(t):
    """The (sql, params) of the rdf_edges INSERT a translation emits."""
    for sql, params in zip(t.sql, t.parameters):
        if "INSERT INTO" in sql and "rdf_edges" in sql:
            return sql, params
    raise AssertionError("no rdf_edges INSERT")


class TestEdgeInsertAfterWithBindsStageParamsFirst:
    """Merge5 [16], [17]: MERGE/CREATE of a relationship between WITH-aliased nodes.

    The edge INSERT is `WITH Stage1 AS (…) INSERT … SELECT _ge.c1, …, ? FROM (…) AS _ge`.
    IRIS binds the CTE's markers first, then the outer select list, then the derived
    table. The parameters put the outer graph_id first, so the CTE's label filter
    got '' and the INSERT matched no rows.
    """

    @pytest.mark.parametrize("verb", ["MERGE", "CREATE"])
    def test_stage_params_precede_graph_id(self, verb):
        t = tr(f"MATCH (n:L) MATCH (m:L) WITH n AS a, m AS b {verb} (a)-[r:T]->(b) RETURN a")
        sql, params = _edge_insert(t)
        assert sql.startswith("WITH Stage1")
        assert params[:3] == ["L", "L", ""]
        assert params[3] == "T"

    def test_no_stage_keeps_outer_first(self):
        t = tr("MATCH (a:L), (b:L) MERGE (a)-[r:T]->(b) RETURN a")
        _sql, params = _edge_insert(t)
        assert params[:2] == ["", "T"]


class TestIdOfAStageNodeIsAProperty:
    """Merge5 [16], [17], [19]: `WITH n AS a … RETURN a.id` returned the node_id.

    Outside a stage `n.id` reads the `id` property; through a WITH it compiled to
    the stage column itself, so an integer `id` property came back as a UUID.
    """

    def test_stage_id_reads_the_property(self):
        sql = tr("MATCH (n:L) WITH n AS a RETURN a.id AS a").sql
        assert "SELECT a AS a" not in sql
        assert '"key" = ?' in sql


class TestMergeBindsANamedPath:
    """Merge1 [13], Merge5 [10]: `MERGE p = (…) RETURN p` was a parse error."""

    def test_parser_keeps_the_path_variable(self):
        q = parse_query("MERGE p = (a {num: 1}) RETURN p")
        merge = q.query_parts[0].clauses[0]
        assert merge.path_variable == "p"

    def test_single_node_path_projects(self):
        sql = tr("MERGE p = (a:L {num: 1}) RETURN p").sql
        assert "Undefined" not in str(sql)

    def test_relationship_path_joins_the_edge(self):
        t = tr("MERGE (a:L {num: 1}) MERGE (b:L {num: 2}) MERGE p = (a)-[:R]->(b) RETURN p")
        final = t.sql[-1] if isinstance(t.sql, list) else t.sql
        assert "rdf_edges" in final


class TestMergeActionReadsBoundRows:
    """Merge2 [5], Merge3 [4], Merge4 [2]: `ON CREATE/ON MATCH SET city.name =
    person.bornIn` bound the PropertyReference AST as a parameter, which the
    driver rejects ("Unsupported argument type")."""

    @pytest.mark.parametrize(
        "actions",
        [
            "ON CREATE SET city.name = person.bornIn",
            "ON MATCH SET city.name = person.bornIn",
            "ON MATCH SET city.name = person.bornIn ON CREATE SET city.name = person.bornIn",
        ],
    )
    def test_no_ast_is_bound(self, actions):
        t = tr(f"MATCH (person:Person) MERGE (city:City) {actions} RETURN person.bornIn")
        for params in t.parameters:
            assert all(p is None or isinstance(p, (str, int, float)) for p in params), params
        assert "SELECT TOP 1" in "\n".join(t.sql)
        for sql, params in zip(t.sql, t.parameters):
            assert sql.count("?") == len(params), sql


class TestMergeActionCopiesNodeIntoRelationship:
    """Merge6 [6], Merge7 [4]: `ON CREATE/ON MATCH SET r = a` (copy the node's
    properties onto the merged relationship) was silently dropped."""

    @pytest.mark.parametrize("action", ["ON CREATE", "ON MATCH"])
    def test_qualifiers_built_from_node_props(self, action):
        t = tr(
            "MATCH (a {name: 'A'}), (b {name: 'B'}) "
            f"MERGE (a)-[r:TYPE]->(b) {action} SET r = a"
        )
        sqls = t.sql if isinstance(t.sql, list) else [t.sql]
        upd = [s for s in sqls if "rdf_edges SET qualifiers" in s and "LIST(" in s]
        assert len(upd) == 1, sqls
        for sql, params in zip(t.sql, t.parameters):
            assert sql.count("?") == len(params), sql


class TestOptionalUndirectedHopToBoundTarget:
    """Match8 [2]: `OPTIONAL MATCH (a)--(b)` with both ends bound put the
    target equality in the WHERE, dropping every unmatched (null) row."""

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (a), (b) WITH * OPTIONAL MATCH (a)--(b) RETURN count(*)",
            "MATCH (a), (b) OPTIONAL MATCH (a)--(b) RETURN count(*)",
        ],
    )
    def test_target_equality_is_in_the_on_clause(self, q):
        t = tr(q)
        after = t.sql.split("LEFT OUTER JOIN", 1)[1]
        assert "._dst" in after
        # nothing of the optional hop is tested in the WHERE; the only test there is the two bound nodes being one
        # graph's (a namespace of several graphs answers each graph's own rows)
        if "\nWHERE" in after:
            where = after.split("\nWHERE", 1)[1].split("\n", 1)[0].strip()
            assert re.fullmatch(r"(n\d+)\.graph_id = (n\d+)\.graph_id", where), where


class TestPatternComprehensionKeepsNulls:
    """Pattern2 [4], [5]: `[(n)-->(b) | b.name]` must keep a null element for
    every match whose projection is null; JSON_ARRAYAGG drops NULLs."""

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (n) RETURN [(n)-[:T]->(b) | b.name] AS list",
            "MATCH (n) RETURN [(n)-[r:T]->() | r.name] AS list",
        ],
    )
    def test_null_projection_is_kept(self, q):
        t = tr(q)
        if "r.name" in q:
            # a relationship's property is listed as its typed JSON text since 4.6.0 R253: LIST skips no element,
            # and a null's text is JSON_ARRAY(NULL)'s, null
            assert "LIST(CASE WHEN" in t.sql and "SUBSTRING(JSON_ARRAY(" in t.sql
            return
        assert "JSON_ARRAYAGG(COALESCE(" in t.sql
        assert "'null')" in t.sql


class TestUndirectedRelationshipEqualityIsPhysical:
    """Match7 [11]: `r <> r2` between two undirected hops compared the
    traversal-oriented _src/_dst, so one edge walked both ways looked like two
    different relationships."""

    def test_undirected_rels_compare_physical_endpoints(self):
        t = tr(
            "MATCH (a)-[r {name: 'r1'}]-(b) OPTIONAL MATCH (b)-[r2]-(c) "
            "WHERE r <> r2 RETURN a, b, c"
        )
        assert "e2._os <> e4._os" in t.sql and "e2._oo <> e4._oo" in t.sql


class TestPatternComprehensionDirectionAndScalarSource:
    """Pattern2 [7], [11]: pattern comprehensions ignored the arrow (every
    pattern was walked outgoing) and, inside a list comprehension, joined the
    loop variable as `lc.node_id` although the JSON_TABLE column is `lc.x`."""

    def test_incoming_walks_the_edge_backwards(self):
        t = tr("MATCH (n) RETURN [(n)<-[:T]-(m) | m.name] AS l")
        assert "epc1.o_id = n0.node_id" in t.sql
        assert "pct2.node_id = epc1.s" in t.sql

    def test_undirected_concatenates_both_directions(self):
        t = tr("MATCH (liker) RETURN [p = (liker)--() | p] AS isNew")
        assert "Graph_KG.LIST_CONCAT(" in t.sql
        assert "epc1.s <> epc1.o_id" in t.sql

    def test_list_comprehension_variable_is_the_json_table_column(self):
        t = tr(
            "MATCH p = (n:X)-->() "
            "RETURN n, [x IN nodes(p) | size([(x)-->(:Y) | 1])] AS list"
        )
        assert ".node_id AND pcl" not in t.sql
        assert "= lc4.x" in t.sql


class TestOptionalGroupKeepsSubqueriesOutOfInnerOn:
    """Match7 [7]: a label EXISTS inside the nested group's inner ON made IRIS
    fail with <UNDEFINED>flattenExists^%qaqpre; it now sits in the outer ON."""

    def test_label_exists_goes_to_the_outer_on(self):
        t = tr(
            "MATCH (a:L {name: 'A'}) "
            "OPTIONAL MATCH (a)-[:KNOWS]->()-[:KNOWS]->(foo:L) RETURN foo"
        )
        grp = t.sql[t.sql.index("LEFT OUTER JOIN (") :]
        inner = grp[: grp.index(") ON ")]
        assert "EXISTS" not in inner and "SELECT" not in inner
        assert "EXISTS" in grp[grp.index(") ON ") :]
        assert _param_count_ok(t)

    def test_plain_unwind_vars_do_not_use_cy_cmp(self):
        # Precedence1: CY_CMP inside a `(a < b) IN c` membership subquery fails with -400
        t = tr("UNWIND [true, false] AS a UNWIND [true, false] AS b RETURN (a < b) IN [true] AS r")
        assert "CY_CMP" not in t.sql

class TestConstantListOperatorFolding:
    """Precedence3 [2] [4] [5] [6], Precedence4 [4].

    Operators over literal values fold at translate time with Cypher
    semantics. Evaluated in SQL they went wrong: JSON_TABLE '$[i]' returned the
    first scalar of a nested list, `IN` against a folded JSON string compared
    the strings, and a folded `IN` was then compared with a list.
    """

    @staticmethod
    def col(cypher):
        sql = tr(cypher).sql
        assert sql.startswith("SELECT ") and sql.endswith(" AS a"), sql
        return sql[len("SELECT ") : -len(" AS a")]

    @pytest.mark.parametrize(
        "expr, expected",
        [
            ("[[1], [2, 3], [4, 5]] + [5, [6, 7], [8, 9], 10][2]", "[[1], [2, 3], [4, 5], 8, 9]"),
            ("([[1], [2, 3], [4, 5]] + [5, [6, 7], [8, 9], 10])[2]", "[4, 5]"),
            ("[1]+(2 IN [3])+4", "[1, false, 4]"),
            ("(([1]+[2]) IN [3])+[4]", "[false, 4]"),
            ("[1, 2, 3][-1]", "3"),
        ],
    )
    def test_list_values(self, expr, expected):
        c = self.col(f"RETURN {expr} AS a")
        if expected.startswith("["):
            assert f"'{expected}'" in c
        else:
            assert c == expected

    @pytest.mark.parametrize(
        "expr, expected",
        [
            ("[1]+2 IN [3]+4", "0"),
            ("[1]+[2] IN [3]+[4]", "0"),
            ("[1, 2] = [3, 4] IN [[3, 4], false]", "0"),
            ("[1, 2] <> [3, 4] IN [[3, 4], false]", "1"),
            ("[1, 2] < [3, 4] IN [[3, 4], false]", "NULL"),
            ("[1, 2] >= ([3, 4] IN [[3, 4], false])", "NULL"),
            ("([1, 2] < [3, 4]) IN [[3, 4], false]", "0"),
            ("([1, 2] > [3, 4]) IN [[3, 4], false]", "1"),
            ("('abc' STARTS WITH null OR true) = (('abc' STARTS WITH null) OR true)", "1"),
            ("('abc' STARTS WITH null OR true) <> ('abc' STARTS WITH (null OR true))", "NULL"),
            ("(true OR null STARTS WITH 'abc') <> ((true OR null) STARTS WITH 'abc')", "NULL"),
            ("null IN [1, 2]", "NULL"),
            ("2 IN [1, null, 2]", "1"),
        ],
    )
    def test_boolean_values(self, expr, expected):
        assert self.col(f"RETURN {expr} AS a") == expected

    def test_non_boolean_logical_operand_still_errors(self):
        with pytest.raises(Exception):
            tr("RETURN 1 AND true AS a")


class TestQuantifierOverCollect:
    """List11 [3]: `all(ok IN collect(expr) WHERE ok)`.

    The quantifier put JSON_ARRAYAGG inside a correlated JSON_TABLE source,
    which IRIS rejects with SQLCODE -19. It is now a grouped SUM/COUNT.
    """

    def test_no_aggregate_inside_json_table(self):
        sql = tr(
            "UNWIND [1, 2] AS x RETURN all(ok IN collect(x > 0) WHERE ok) AS okay"
        ).sql
        assert "JSON_ARRAYAGG" not in sql
        assert "SUM(CASE WHEN" in sql and "COUNT(" in sql

    def test_grouping_key_beside_quantifier_is_grouped(self):
        sql = tr(
            "UNWIND [1, 2, 3] AS x RETURN x % 2 AS k, any(v IN collect(x) WHERE v > 1) AS a"
        ).sql
        assert "GROUP BY" in sql

    def test_distinct_collect_keeps_the_list_path(self):
        sql = tr("UNWIND [1, 1] AS x RETURN any(v IN collect(DISTINCT x) WHERE v > 0) AS a").sql
        assert "JSON_TABLE" in sql

class TestSmallestIntegerLiteral:
    """Literals2 [8], Literals3 [8], Literals4 [8].

    IRIS parses the SQL literal -9223372036854775808 as a rounded decimal
    (-9223372036854775810); it must be built from representable parts.
    """

    @pytest.mark.parametrize(
        "lit", ["-9223372036854775808", "-0x8000000000000000", "-0o1000000000000000000000"]
    )
    def test_min_int64_is_not_emitted_as_one_literal(self, lit):
        sql = tr(f"RETURN {lit} AS literal").sql
        assert "-9223372036854775808" not in sql
        assert "(-9223372036854775807 - 1)" in sql


class TestEmptyMapLiteralIsTyped:
    """Literals8 [1]: a bare '{}' is literal-substituted by the IRIS statement
    cache and inherits the type of an earlier `SELECT 0 AS literal`."""

    def test_empty_map_is_cast_to_varchar(self):
        sql = tr("RETURN {} AS literal").sql
        assert "CAST('{}' AS VARCHAR" in sql


class TestSimpleCaseCrossType:
    """Conditional2 [1] @1.10/@1.11: CASE '0' WHEN 0 / CASE true WHEN 1 must not
    match, since Cypher equality never holds across types."""

    def test_string_test_value_skips_numeric_whens(self):
        sql = tr(
            "RETURN CASE '0' WHEN 0 THEN 'zero' WHEN 1 THEN 'one' "
            "ELSE 'something else' END AS result"
        ).sql
        assert "'zero'" not in sql and "'one'" not in sql
        assert "'something else'" in sql

    def test_boolean_test_value_skips_numeric_whens(self):
        sql = tr(
            "RETURN CASE true WHEN 0 THEN 'zero' WHEN 1 THEN 'one' "
            "ELSE 'something else' END AS result"
        ).sql
        assert "'zero'" not in sql and "'one'" not in sql

    def test_same_type_whens_are_kept(self):
        sql = tr("RETURN CASE 1 WHEN 0 THEN 'zero' WHEN 1 THEN 'one' END AS result").sql
        assert "'zero'" in sql and "'one'" in sql

    def test_all_whens_dropped_without_else_is_null(self):
        sql = tr("RETURN CASE 'x' WHEN 1 THEN 'one' END AS result").sql
        assert "'one'" not in sql
        assert "NULL" in sql


class TestNumericExpressionVersusStringOrdering:
    """Comparison2 [5] @1.4: 0.0 / 0.0 > 'a' is null — ordering a number
    against a string is undefined even when the number is computed."""

    def test_arith_vs_string_is_null(self):
        sql = tr("RETURN 0.0 / 0.0 > 'a' AS gt, 0.0 / 0.0 <= 'a' AS ltE").sql
        assert sql.replace(" ", "").startswith("SELECTNULLASgt,NULLASltE")


class TestGherkinCellUnescape:
    """Literals6 [5]: Gherkin unescapes `\\\\` in table cells before the value
    is read as a Cypher literal; behave only unescapes `\\|`."""

    def test_double_backslash_in_cell(self):
        from tests.tck.steps.comparison import TCKValue

        cell = "'a\\\\\\\\bcn5t\\'\"\\\\\\\\//\\\\\\\\\"\\''"
        assert TCKValue.parse(cell).python == 'a\\bcn5t\'"\\//\\"\''

    def test_escaped_newline_cell(self):
        from tests.tck.steps.comparison import TCKValue

        assert TCKValue.parse("'\\nFoo\\n'").python == "\nFoo\n"


class TestDisconnectedOptionalLabeledNode:
    """Aggregation5 [2]: a second, disconnected OPTIONAL MATCH (n:Label) must
    yield one null row when no node carries the label. A CROSS JOIN over all
    nodes plus a WHERE label check drops every row instead."""

    def test_left_joins_a_labeled_subquery(self):
        sql = tr(
            "OPTIONAL MATCH (f:DoesExist) OPTIONAL MATCH (n:DoesNotExist) "
            "RETURN collect(DISTINCT n.num) AS a, collect(DISTINCT f.num) AS b"
        ).sql
        assert "CROSS JOIN" not in sql
        assert "LEFT OUTER JOIN (SELECT" in sql
        assert "ON 1=1" in sql


class TestNestedQuantifierSqlSize:
    """Quantifier6 [2]: single(x IN list WHERE single(y IN list WHERE ...))
    blew the IRIS <STRINGSTACK> at Prepare because each quantifier repeated its
    predicate (and so the nested subquery) five or six times."""

    @pytest.mark.parametrize("outer", ["single", "any", "all", "none"])
    @pytest.mark.parametrize("inner", ["single", "any", "all", "none"])
    def test_nested_predicate_is_not_repeated(self, outer, inner):
        sql = tr(
            "WITH [1, 2, 3, 4, 5, 6, 7, 8, 9] AS list "
            f"RETURN {outer}(x IN list WHERE {inner}(y IN list WHERE x % y = 1)) AS result"
        ).sql
        assert sql.count("JSON_TABLE") <= 3

    def test_flat_quantifier_keeps_sum_counts(self):
        # The SUM-count shape is what IRIS prepares reliably when an enclosing
        # 3VL CASE repeats the quantifier (Quantifier7 [3], Precedence1 [23]).
        sql = tr("WITH [1, 2] AS list RETURN single(x IN list WHERE x > 1) AS r").sql
        assert "SUM(CASE WHEN qc" in sql and "COUNT(*)" in sql


class TestStringPredicateOnUnwoundNonStrings:
    """String8 [8], String9 [8], String10 [8]: operands unwound from a literal
    list with no string element can never satisfy STARTS WITH / ENDS WITH /
    CONTAINS; the result is null, not a coerced LIKE."""

    @pytest.mark.parametrize("op", ["STARTS WITH", "ENDS WITH", "CONTAINS"])
    def test_non_string_operands_give_null(self, op):
        sql = tr(
            "WITH [1, 3.14, true, [], {}, null] AS operands "
            "UNWIND operands AS op1 UNWIND operands AS op2 "
            f"WITH op1 {op} op2 AS v RETURN v, count(*)"
        ).sql
        assert "LIKE" not in sql

    def test_string_elements_keep_like(self):
        sql = tr(
            "WITH ['a', 1] AS operands UNWIND operands AS op1 "
            "WITH op1 STARTS WITH 'a' AS v RETURN v"
        ).sql
        assert "LIKE" in sql

    def test_rebinding_clears_kinds(self):
        sql = tr(
            "UNWIND [1, 2] AS x WITH toString(x) AS x "
            "RETURN x STARTS WITH '1' AS v"
        ).sql
        assert "LIKE" in sql


class TestMinMaxOverMixedKinds:
    """Aggregation2 [9], [11], [12]: min()/max() over values unwound from a
    literal list holding lists or mixed kinds use Cypher orderability
    (list < string < boolean < number, lists element-wise), not VARCHAR order."""

    @pytest.mark.parametrize(
        "src",
        ["[[1], [2], [2, 1]]", "[1, 'a', null, [1, 2], 0.2, 'b']"],
    )
    def test_ordering_key_is_used(self, src):
        sql = tr(f"UNWIND {src} AS x RETURN max(x)").sql
        assert "CY_EXP_ORDKEY" in sql and "CY_EXP_ORDVAL" in sql

    def test_single_kind_scalars_keep_native_aggregate(self):
        sql = tr("UNWIND [1, 2, 3] AS x RETURN max(x)").sql
        assert "CY_EXP_ORDKEY" not in sql

    @pytest.mark.parametrize(
        "src, fn, expected",
        [
            ("[[1], [2], [2, 1]]", "max", "[2,1]"),
            ("[[1], [2], [2, 1]]", "min", "[1]"),
            ("[1, 'a', null, [1, 2], 0.2, 'b']", "max", "1"),
            ("[1, 'a', null, [1, 2], 0.2, 'b']", "min", "[1,2]"),
            ("[-1.5, 'x', -1.55, [3]]", "max", "-1.5"),
        ],
    )
    def test_cypher_orderability(self, iris_cursor, src, fn, expected):
        from iris_vector_graph.schema import GraphSchema

        for ddl in GraphSchema.get_procedures_sql_list():
            if "CY_EXP_ORD" in ddl:
                iris_cursor.execute(ddl.strip())
        t = tr(f"UNWIND {src} AS x RETURN {fn}(x) AS m")
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        iris_cursor.execute(t.sql, params)
        assert str(iris_cursor.fetchall()[0][0]).replace(" ", "") == expected

class TestWithForwardsPathVariable:
    """With1 [4]: a named path projected through WITH stays a path value."""

    def test_single_node_path_through_with(self):
        sql = tr("MATCH p = (a:X) WITH p RETURN p").sql
        assert "Stage1" in sql
        assert '"nodes"' in sql
        assert "Stage1.p" in sql

    def test_path_with_relationship_through_with(self):
        sql = tr("MATCH p = (a:X)-[:T]->(b) WITH p AS q RETURN q").sql
        assert '"rels"' in sql
        assert "Stage1.q" in sql


class TestUnlabelledOptionalMatchNullRow:
    """Graph6 [7]: a lone unlabelled OPTIONAL MATCH yields one null row when empty."""

    def test_null_row_when_match_is_empty(self):
        sql = tr("OPTIONAL MATCH ()-[r]->() RETURN r.missing").sql
        assert "UNION ALL" in sql
        assert "NOT EXISTS (SELECT 1 FROM (" in sql

    def test_labelled_anchor_keeps_label_check(self):
        sql = tr("OPTIONAL MATCH (a:L) RETURN a.missing").sql
        assert "NOT EXISTS (SELECT 1 FROM (" not in sql

    def test_labelled_anchor_with_a_relationship_tests_the_match(self):
        # 4.6.0 R263: a label with nodes says nothing about whether the pattern matches; the null row is the match's
        sql = tr("OPTIONAL MATCH (a:L)-[r]->() RETURN r.missing").sql
        assert "NOT EXISTS (SELECT 1 FROM (" in sql and "__om" in sql

    def test_not_after_match(self):
        sql = tr("MATCH (a:L) OPTIONAL MATCH (a)-[r]->() RETURN r.missing").sql
        assert "__om" not in sql


class TestNamedPathAsValue:
    """Return4 [6]: a named path can be an aggregation argument."""

    def test_count_distinct_path(self):
        sql = tr("MATCH p = (n:X)-->(b) RETURN coUnt( dIstInct p )").sql
        assert "COUNT(DISTINCT" in sql.upper()
        assert '"nodes"' in sql


class TestCreateBoundNodeWithEmptyMap:
    """Create1 [19]: `(n {})` on a bound node is VariableAlreadyBound."""

    def test_empty_map_on_bound_node(self):
        with pytest.raises(SyntaxError, match="VariableAlreadyBound"):
            tr("CREATE (n:Foo)\nCREATE (n {})-[:OWNS]->(:Dog)")

    def test_bare_bound_node_allowed(self):
        tr("CREATE (n:Foo)\nCREATE (n)-[:OWNS]->(:Dog)")


class TestWithOrderByUnprojectedAggregate:
    """WithOrderBy4 [14]: sorting by an aggregate the WITH does not project reads
    variables that are out of scope."""

    def test_unprojected_aggregate_raises(self):
        with pytest.raises(SyntaxError, match="UndefinedVariable"):
            tr(
                "MATCH (a:A) WITH a.num2 % 3 AS mod, min(a.num + a.num2) AS min "
                "ORDER BY sum(a.num + a.num2) LIMIT 2 RETURN mod, min"
            )

    def test_projected_aggregate_allowed(self):
        tr(
            "MATCH (a:A) WITH a.num2 % 3 AS mod, sum(a.num + a.num2) AS sum "
            "ORDER BY sum(a.num + a.num2) LIMIT 2 RETURN mod, sum"
        )

    def test_projected_aggregate_with_param_allowed(self):
        tr(
            "MATCH (person) WITH avg(person.age) AS avgAge "
            "ORDER BY $age + avg(person.age) - 1000 RETURN avgAge",
            {"age": 38},
        )



class TestWithOrderByParameterBinding:
    """WithOrderBy4 [16]: a $param inside a WITH ORDER BY expression must be bound."""

    def test_param_in_sort_expression_bound(self):
        t = tr(
            "MATCH (person:X) WITH avg(person.age) AS avgAge "
            "ORDER BY $age + avg(person.age) - 1000 RETURN avgAge",
            {"age": 38},
        )
        params = t.parameters[0]
        assert 38 in params
        assert t.sql.count("?") == len(params)



class TestWithOrderByPriorStageVariable:
    """WithOrderBy4 [8]: ORDER BY a variable the earlier WITH projected but this
    one does not; the column is only visible inside the sort wrapper."""

    def test_prior_stage_column_projected_for_sort(self):
        t = tr(
            "MATCH (a:A) WITH a, a.num + a.num2 AS sum "
            "WITH a, a.num2 % 3 AS mod ORDER BY sum LIMIT 3 RETURN a, mod"
        )
        tail = t.sql.split("__ob ORDER BY", 1)[1].split("\n", 1)[0]
        assert "Stage1." not in tail
        assert t.sql.count("?") == len(t.parameters[0])



class TestPatternPredicateBoundNodeLabel:
    """WithWhere4 [2]: a label on an already-bound node inside a pattern
    predicate, `(a)-[:T]->(b:TheLabel)`, must constrain b."""

    def test_bound_node_label_checked(self):
        t = tr(
            "MATCH (a), (b) WITH a, b WHERE (a)-[:T]->(b:MissingLabel) RETURN b"
        )
        assert "MissingLabel" in t.parameters[0]
        assert t.sql.count("?") == len(t.parameters[0])

    def test_where_clause_bound_node_label_checked(self):
        t = tr("MATCH (a), (b) WHERE (a)-[:T]->(b:Foo) RETURN b")
        assert "Foo" in t.parameters[0]
        assert t.sql.count("?") == len(t.parameters[0])



class TestPropertyOfNodeFromListElement:
    """Graph6 [4]: `(list[1]).prop` where the element is a node id, not a map,
    reads the node property instead of parsing the id as JSON."""

    def test_list_element_property_reads_node_props(self):
        t = tr("MATCH (n) WITH [123, n] AS list RETURN (list[1]).existing")
        assert "rdf_props" in t.sql.split("FROM Stage1")[0].split("Stage1 AS")[-1] or (
            "rdf_props" in t.sql.rsplit("SELECT", 1)[-1]
        )
        assert t.sql.count("?") == len(t.parameters[0])

    def test_map_element_property_still_json(self):
        t = tr("WITH [{a: 1}] AS list RETURN (list[0]).a AS a")
        assert "JSON_VALUE" in t.sql



class TestDeletedEntityAccess:
    """Return2 [15]-[17]: reading properties or labels of an entity deleted in the
    same query part raises EntityNotFound (DeletedEntityAccess)."""

    def test_property_of_deleted_node(self):
        with pytest.raises(KeyError, match="DeletedEntityAccess"):
            tr("MATCH (n) DELETE n RETURN n.num")

    def test_labels_of_deleted_node(self):
        with pytest.raises(KeyError, match="DeletedEntityAccess"):
            tr("MATCH (n) DELETE n RETURN labels(n)")

    def test_property_of_deleted_relationship(self):
        with pytest.raises(KeyError, match="DeletedEntityAccess"):
            tr("MATCH ()-[r]->() DELETE r RETURN r.num")

    def test_type_of_deleted_relationship_allowed(self):
        tr("MATCH ()-[r]->() DELETE r RETURN type(r)")

    def test_deleted_node_itself_allowed(self):
        tr("MATCH (n) DELETE n RETURN n")

    def test_property_of_other_variable_allowed(self):
        tr("MATCH (n)-[r]->(m) DELETE r RETURN n.num")



class TestLabelsOfPathRejected:
    """Graph3 [8]: labels(p) on a named path is InvalidArgumentType (a path
    value is now translatable, so the check must be explicit)."""

    def test_labels_of_path_raises(self):
        with pytest.raises(SyntaxError, match="InvalidArgumentType"):
            tr("MATCH p = (a) RETURN labels(p) AS l")

    def test_labels_of_node_allowed(self):
        tr("MATCH p = (a) RETURN labels(a) AS l")


class TestNodeInsertAfterWithBindsStageParamsFirst:
    """Create3 [6]-[8]: a node CREATEd after `WITH` bound its own id to the CTE's
    label marker, so the gate matched nothing and the node was never written; the
    (correctly ordered) edge insert then failed its foreign key."""

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (n:L) WITH n AS a CREATE (a)-[:T]->(:M) RETURN a",
            "MATCH (n:L) WITH n AS a CREATE (a)-[:T]->({num: 1}) RETURN a",
            "MATCH (n:L) WITH n.num AS v CREATE (:M {num: v})",
        ],
    )
    def test_cte_marker_binds_first(self, q):
        t = tr(q)
        dml = [(s, p) for s, p in zip(t.sql, t.parameters) if s.startswith("WITH ")]
        dml = [(s, p) for s, p in dml if "INSERT" in s]
        assert dml
        for sql, params in dml:
            assert params[0] == "L", (sql, params)
            assert sql.count("?") == len(params), sql


class TestRowDrivenEdgeInsertSkipsAnExistingEdge:
    """Create3 [7]: rdf_edges holds one edge per (s, p, o_id, graph_id), so a
    second row-driven CREATE of the same edge failed the whole transaction (-119).
    The row-driven insert now skips an edge that already exists."""

    def test_guard_present_and_params_line_up(self):
        t = tr(
            "MATCH (n:L) MATCH (m:L) WITH n AS a, m AS b CREATE (a)-[:T]->(b) "
            "WITH a AS x, b AS y CREATE (x)-[:T]->(y) RETURN x, y"
        )
        ins = [(s, p) for s, p in zip(t.sql, t.parameters) if "INSERT INTO" in s and "rdf_edges" in s]
        assert len(ins) == 2
        for sql, params in ins:
            assert "NOT EXISTS" in sql and "_gx" in sql, sql
            assert sql.count("?") == len(params), sql
            assert params[0] == "L"

    @pytest.mark.parametrize("arrow", ["->", "-"])
    def test_merge_guard_conjoins_to_it(self, arrow):
        t = tr(f"MATCH (a:A), (b:B) MERGE (a)-[r:T]{arrow}(b) RETURN count(r)")
        ins = [(s, p) for s, p in zip(t.sql, t.parameters) if "INSERT INTO" in s and "rdf_edges" in s]
        assert len(ins) == 1
        sql, params = ins[0]
        assert sql.count(" AS _ge WHERE ") == 1, sql
        assert "AND NOT EXISTS (SELECT 1 FROM rdf_edges WHERE" in sql.replace("Graph_KG.", ""), sql
        assert sql.count("?") == len(params), sql


def _sql_text(t):
    return t.sql if isinstance(t.sql, str) else "\n".join(t.sql)


class TestVarLengthExpandsInSql:
    """Match5 [3], [8], [19]-[29]; Match6 [15]-[20]; Path2 [1], [2]; ReturnOrderBy2 [12].

    A var-length relationship was handed to the engine's Python BFS, which ignored
    `*0` bounds, dropped every other hop in the chain, and deduplicated targets
    instead of returning one row per path. It now expands in SQL through
    `Graph_KG.CY_VLP_PATHS`, so the rest of the pattern joins as usual.
    """

    def test_zero_length_bound_is_expanded_in_sql(self):
        t = tr("MATCH (a:A) MATCH (a)-[:LIKES*0]->(c) RETURN c.name")
        sql = _sql_text(t)
        assert "Graph_KG.CY_VLP_PATHS(" in sql
        assert "'out', 0, 0" in sql
        assert not t.var_length_paths

    def test_chain_keeps_the_fixed_hop(self):
        t = tr("MATCH (a:A) MATCH (a)-[:LIKES*1]->()-[:LIKES]->(c) RETURN c.name")
        sql = _sql_text(t)
        assert "Graph_KG.CY_VLP_PATHS(" in sql
        assert "rdf_edges" in sql.split("CY_VLP_PATHS", 1)[1]
        # the fixed hop may not reuse an edge the var-length segment walked
        assert "Graph_KG.CY_VLP_HAS(" in sql
        assert not t.var_length_paths

    def test_two_var_length_segments_are_edge_disjoint(self):
        t = tr("MATCH p = (a {name: 'A'})-[:KNOWS*0..1]->(b)-[:FRIEND*0..1]->(c) RETURN p")
        sql = _sql_text(t)
        assert sql.count("Graph_KG.CY_VLP_PATHS(") == 2
        assert "Graph_KG.CY_VLP_DISJOINT(" in sql

    def test_named_path_splices_the_segment_nodes(self):
        t = tr("MATCH p = (n {name: 'A'})-[:KNOWS*1..2]->(x) RETURN p")
        sql = _sql_text(t)
        assert "LIST_CONCAT(" in sql
        assert not t.var_length_paths

    def test_length_of_a_var_length_path_reads_the_segment_length(self):
        t = tr("MATCH p = (a)-[*]->(b) RETURN collect(nodes(p)) AS paths, length(p) AS l ORDER BY l")
        sql = _sql_text(t)
        assert "Graph_KG.CY_VLP_PATHS(" in sql
        assert ".l" in sql
        assert not t.var_length_paths

    def test_relationships_of_a_var_length_path_are_objects(self):
        t = tr("MATCH p = (a:Start)-[:REL*2..2]->(b) RETURN relationships(p)")
        sql = _sql_text(t)
        assert "Graph_KG.CY_VLP_PATHS(" in sql
        assert ".r" in sql

    def test_shortest_path_still_goes_to_the_engine(self):
        t = tr("MATCH p = shortestPath((a {name: 'A'})-[*]->(b {name: 'B'})) RETURN p")
        assert t.var_length_paths

    def test_optional_var_length_expands_in_sql(self):
        """Match7 [12]: one row per path (the engine BFS kept one per target).
        IRIS cannot LEFT JOIN a JSON_TABLE reading an outer alias, so it is an
        inner join on CY_VLP_OPT, which yields one all-null row for no path."""
        t = tr("MATCH (a:Single) OPTIONAL MATCH (a)-[*]->(b) RETURN b")
        assert not t.var_length_paths
        sql = _sql_text(t)
        assert "\nJOIN JSON_TABLE(Graph_KG.CY_VLP_OPT(Graph_KG.CY_VLP_PATHS(n0.node_id" in sql, sql
        assert "LEFT OUTER JOIN JSON_TABLE" not in sql, sql
        assert "LEFT OUTER JOIN nodes n3 ON n3.node_id = vlp2.t" in sql.replace("Graph_KG.", ""), sql

    def test_optional_var_length_to_a_bound_target_filters_in_the_udf(self):
        """Match7 [13], [20]: the target test must null the optional side, not drop the row."""
        t = tr("MATCH (a:Single), (x:C) OPTIONAL MATCH (a)-[*]->(x) RETURN x")
        assert not t.var_length_paths
        sql = _sql_text(t)
        assert "vlp" not in sql.rsplit("\nWHERE ", 1)[-1], sql
        assert "CY_VLP_OPT(Graph_KG.CY_VLP_PATHS(n0.node_id" in sql, sql
        assert ", 1, n2.node_id, '[]', " in sql, sql

    def test_optional_var_length_target_labels_filter_in_the_udf(self):
        """Match7 [15]: no label EXISTS on the JSON_TABLE's ON (it would drop the null row)."""
        t = tr(
            "MATCH (a:A) OPTIONAL MATCH (a)-[:FOO]->(b:B) "
            "OPTIONAL MATCH (b)<-[:BAR*]-(c:B) RETURN a, b, c"
        )
        assert not t.var_length_paths
        sql = _sql_text(t)
        vj = [ln for ln in sql.split("\n") if "CY_VLP_OPT" in ln]
        assert len(vj) == 1 and "EXISTS" not in vj[0], sql
        assert ", 0, '', '[\"B\"]', " in vj[0], sql
        params = t.parameters[0] if t.parameters and isinstance(t.parameters[0], list) else t.parameters
        assert sql.count("?") == len(params), sql

    def test_a_leading_optional_var_length_expands_in_sql(self):
        """4.6.0 R294: an OPTIONAL MATCH with nothing bound before it is its pattern's MATCH, or the null row (R273's
        rule), so a variable-length hop in it expands in SQL; the engine's routes answered an aggregate or an
        expression over it with a column of far ends."""
        for q in ("OPTIONAL MATCH (a)-[*]->(b) RETURN b",
                  "OPTIONAL MATCH p = (a:L)-[:T*1..2]->(b) RETURN max(length(p)) AS m"):
            t = tr(q)
            assert not t.var_length_paths, q
            assert "CY_VLP_PATHS" in _sql_text(t) or "CY_VLP_ENDS" in _sql_text(t), q

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (a:Single) OPTIONAL MATCH (a)-[*]->(b) WHERE b.num = 1 RETURN b",
            "MATCH (a:Single) OPTIONAL MATCH (a)-[*]->(b)-->(c) RETURN c",
            "MATCH (a:Single) OPTIONAL MATCH (a)-[*]->(b {num: 1}) RETURN b",
        ],
    )
    def test_other_optional_var_length_still_goes_to_the_engine(self, q):
        assert tr(q).var_length_paths

    def test_var_length_with_non_scalar_relationship_property_goes_to_the_engine(self):
        # String, number, boolean and null maps are checked in SQL (TestVarLengthRelationshipPropertyMap; 4.6.0 R298),
        # and a list of integers, booleans and plain strings (4.6.0 R301); a float's list is not
        t = tr("MATCH (a:Artist)-[:WORKED_WITH* {year: [1988.5]}]->(b:Artist) RETURN *")
        assert t.var_length_paths

    def test_node_id_bound_endpoint_keeps_the_engine_bfs_fast_path(self):
        # `{node_id: ...}` pins the endpoint as surely as `{id: ...}`; the engine's
        # id-bound BFS (and approx_count_distinct, spec 230) read var_length_paths.
        for q in (
            "MATCH (a {node_id: 'star:c'})-[:SPOKE*1..2]-(b) RETURN DISTINCT b",
            "MATCH (a {node_id: $src})-[:SPOKE*1..2]-(b) RETURN count(DISTINCT b)",
        ):
            t = translate_to_sql(parse_query(q), {"src": "star:c"})
            assert t.var_length_paths, q

    def test_where_bound_endpoint_id_keeps_the_engine_route(self):
        # `WHERE a.node_id = $src` pins the source just like `{node_id: $src}`.
        q = "USE GRAPH 'g1' MATCH (a)-[:SMOKE*1..1]->(b) WHERE a.node_id = $src RETURN DISTINCT b.node_id"
        t = translate_to_sql(parse_query(q), {"src": "x"})
        assert t.var_length_paths, q

    def test_a_far_end_pinned_in_where_expands_in_sql(self):
        # The engine's routes walk from the start and never read the far node's id: pinned there (in WHERE or the
        # pattern) the pattern expands in SQL, which holds it (tests/e2e/test_vl_far_id_e2e.py)
        for q in (
            "MATCH (a)-[:SMOKE*1..2]->(b) WHERE b.id = $src RETURN a",
            "MATCH (a {id: $src})-[:SMOKE*1..2]->(b {id: $src}) RETURN count(*)",
        ):
            t = translate_to_sql(parse_query(q), {"src": "x"})
            assert not t.var_length_paths, q

    def test_approx_count_distinct_keeps_the_engine_route(self):
        # The engine answers approx_count_distinct from var_length_paths (spec 230).
        t = translate_to_sql(
            parse_query("MATCH (a)-[:SPOKE*1..2]-(b) RETURN approx_count_distinct(b) AS c"), {}
        )
        assert t.var_length_paths

    def test_where_on_other_property_still_expands_in_sql(self):
        t = translate_to_sql(
            parse_query("MATCH (a)-[:SMOKE*1..2]->(b) WHERE a.name = 'x' RETURN b"), {}
        )
        assert not t.var_length_paths

    def test_path_udf_keeps_its_adjacency_cache_private(self):
        # A LANGUAGE OBJECTSCRIPT function is not a procedure block, so an
        # un-NEWed local outlives the call: a second segment in the same process
        # reused the first segment's adjacency cache and ignored its own types.
        from iris_vector_graph.schema import GraphSchema

        ddl = next(
            s for s in GraphSchema.get_procedures_sql_list()
            if "FUNCTION Graph_KG.CY_VLP_PATHS(" in s
        )
        body = ddl.split("LANGUAGE OBJECTSCRIPT {", 1)[1].lstrip()
        assert body.startswith("New ")
        newed = {v.strip() for v in body[4:].split(" Set ", 1)[0].split(",")}
        assert {"adj", "st", "sd", "sl", "se", "args", "sql", "targ"} <= newed


class TestMergedNodeFeedsLaterMerge:
    """Merge5 [19]: a node found or made by `MERGE (c)` is bound by pattern.

    A later `MERGE (a)-[:T]->(c)` has to use the matched row, not the id the
    first MERGE would have given c had it created it.
    """

    def test_edge_merge_targets_the_matched_node(self):
        t = tr(
            "MATCH (n) WITH n AS a MERGE (c) MERGE (a)-[:T]->(c) RETURN a.id AS x"
        )
        edge_sql = next(s for s in t.sql if "INSERT INTO" in s and "rdf_edges" in s)
        node_params = next(
            p for s, p in zip(t.sql, t.parameters) if re.search(r"INSERT INTO (\w+\.)?nodes\b", s)
        )
        new_id = node_params[0]
        edge_params = t.parameters[t.sql.index(edge_sql)]
        assert new_id not in edge_params
        assert "? c3" not in edge_sql


class TestIsolationLabelFollowsWithScope:
    """Merge5 [18]/[19]: the TCK harness labels a MERGE node with the scenario label
    so it only sees this scenario's nodes. A variable projected away by `WITH` and
    then reused names a new node, so it needs the label again; without it `MERGE (c)`
    matched every node left in the database by earlier scenarios.
    """

    @staticmethod
    def inject(q):
        from tests.tck.steps.graph_setup import _inject_label

        return _inject_label(q, "TCK_X", inject_anonymous=False).split("\n")

    def test_merge_var_reused_after_with_is_labelled_again(self):
        lines = self.inject(
            "MATCH (n)\nWITH n AS a\nMERGE (c)\nMERGE (a)-[:T]->(c)\n"
            "WITH a AS x\nMERGE (c)\nMERGE (x)-[:T]->(c)\nRETURN x.id AS x"
        )
        assert lines[2] == "MERGE (c:TCK_X)"
        assert lines[3] == "MERGE (a)-[:T]->(c)"
        assert lines[5] == "MERGE (c:TCK_X)"
        assert lines[6] == "MERGE (x)-[:T]->(c)"

    def test_with_alias_source_is_out_of_scope_afterwards(self):
        lines = self.inject(
            "MATCH (n)\nMATCH (m)\nWITH n AS a, m AS b\nMERGE (a)-[:T]->(b)\n"
            "WITH a AS x, b AS y\nMERGE (a)\nMERGE (b)\nMERGE (a)-[:T]->(b)\n"
            "RETURN x.id AS x, y.id AS y"
        )
        assert lines[3] == "MERGE (a)-[:T]->(b)"
        assert lines[5] == "MERGE (a:TCK_X)"
        assert lines[6] == "MERGE (b:TCK_X)"
        assert lines[7] == "MERGE (a)-[:T]->(b)"

    def test_passthrough_and_star_keep_variables_bound(self):
        lines = self.inject("MATCH (a)\nWITH a\nMERGE (a)-[:T]->(b)\nWITH *\nMERGE (b)")
        assert lines[2] == "MERGE (a)-[:T]->(b:TCK_X)"
        assert lines[4] == "MERGE (b)"


class TestMultilineCreatePatternGetsLabelled:
    """Create4 [1] "Generate the movie graph": a node pattern's parens can wrap
    across two physical lines —

        CREATE (theMatrixReloaded:Movie {title: 'The Matrix Reloaded', released: 2003,
                tagline: 'Free your mind'})

    The isolation label injector matched `(` against `)` one physical line at a
    time, so a pattern with no closing paren on its own line found none, and the
    unmatched `(` was rewritten to `()` in place — the rest of the line (the
    variable name onward) fell through untouched, producing
    `CREATE ()theMatrixReloaded:Movie {...` on the next line. That is a syntax
    error, not a labelled node.
    """

    @staticmethod
    def inject(q):
        from tests.tck.steps.graph_setup import _inject_label

        return _inject_label(q, "TCK_X", inject_anonymous=False)

    def test_wrapped_property_map_keeps_the_pattern_intact(self):
        out = self.inject(
            "CREATE (theMatrixReloaded:Movie {title: 'The Matrix Reloaded', released: 2003,\n"
            "        tagline: 'Free your mind'})"
        )
        assert "()theMatrixReloaded" not in out
        assert (
            "(theMatrixReloaded:Movie:TCK_X {title: 'The Matrix Reloaded', released: 2003,"
            in out
        )
        assert "tagline: 'Free your mind'})" in out

    def test_wrapped_node_is_still_a_single_node_pattern(self):
        out = self.inject("CREATE (a:Movie {title: 'X',\n  tagline: 'Y'})")
        # Exactly one label was added for the one logical node, not one per
        # physical line (which the old per-line "(" -> "()" corruption could
        # double up on a re-scan of the leftover text).
        assert out.count(":TCK_X") == 1

    def test_relationship_after_a_wrapped_node_is_unaffected(self):
        out = self.inject(
            "CREATE (a:Movie {title: 'X',\n"
            "  tagline: 'Y'})\n"
            "CREATE (a)-[:DIRECTED]->(b:Person {name: 'Z'})"
        )
        assert "()a" not in out
        assert "(a:Movie:TCK_X {title: 'X'," in out
        assert "CREATE (a)-[:DIRECTED]->(b:Person:TCK_X {name: 'Z'})" in out


class TestSetAfterStageBindsCteParamsFirst:
    """List12 [1]/[2]: a SET after `WITH` prefixes its DML with the stage CTE, whose
    markers come first in the SQL. The SET value was bound ahead of them, so the
    stage's label filter got 'newName' and the SET touched nothing."""

    Q = (
        "MATCH (a:Label1) WITH collect(a) AS nodes "
        "WITH nodes, [x IN nodes | x.name] AS oldNames "
        "UNWIND nodes AS n SET n.name = 'newName' RETURN n.name, oldNames"
    )

    def test_update_and_insert_bind_the_stage_label_first(self):
        """The SET writes `name`, which the stage reads (`x.name`), so its rows are captured once ahead of the
        writes (4.6.0 R208, R186's capture through a stage): the capture binds the stage's label first, and the
        writes bind only their own markers."""
        t = tr(self.Q)
        cap = [(s, p) for s, p in zip(t.sql, t.parameters) if s.startswith("__capture_ids__ ")]
        assert len(cap) == 1 and cap[0][1][0] == "Label1", cap
        assert cap[0][0].count("?") == len(cap[0][1])
        dml = [(s, p) for s, p in zip(t.sql, t.parameters) if s.startswith(("UPDATE", "INSERT"))]
        assert len(dml) == 2
        for s, p in dml:
            assert s.count("?") == len(p)
        upd = next(p for s, p in dml if "UPDATE" in s)
        assert upd == ["newName", "name"]
        ins = next(p for s, p in dml if "INSERT" in s)
        assert ins == ["name", "newName", "name"]

    def test_set_label_after_stage_binds_stage_first(self):
        t = tr("MATCH (a:Label1) WITH collect(a) AS ns UNWIND ns AS n SET n:Foo RETURN n")
        s, p = next((s, p) for s, p in zip(t.sql, t.parameters) if "INSERT" in s)
        assert p[0] == "Label1"
        assert p[1:] == ["Foo", "Foo"]


class TestQuantifierOverPathElements:
    """Quantifier1-4 [8], [9].

    `nodes(p)` of a var-length path is a list of node ids and `relationships(p)`
    a list of `{"type", "props"}` objects, so `x.name` over either read the
    element as a map and was NULL for every element.
    """

    NODES = (
        "MATCH p = (:SNodes)-[*0..3]->(x) WITH tail(nodes(p)) AS nodes "
        "RETURN nodes, none(x IN nodes WHERE x.name = 'a') AS result"
    )
    RELS = (
        "MATCH p = (:SRelationships)-[*0..4]->(x) "
        "WITH tail(relationships(p)) AS relationships, COUNT(*) AS c "
        "RETURN relationships, any(x IN relationships WHERE x.name = 'a') AS result"
    )

    def test_node_element_property_reads_rdf_props(self):
        sql = _sql_text(tr(self.NODES))
        assert "FROM rdf_props WHERE s = qc" in sql.replace("Graph_KG.", ""), sql
        assert "JSON_VALUE(qc" not in sql, sql

    def test_relationship_element_property_reads_props(self):
        sql = _sql_text(tr(self.RELS))
        # Graph_KG.JSON_VALUE reads one key per call.
        assert "'$.props'), '$.name'" in sql, sql

    def test_direct_nodes_call_is_a_node_list(self):
        sql = _sql_text(
            tr("MATCH p = (a)-[*1..2]->(b) RETURN all(x IN nodes(p) WHERE x.name = 'a') AS r")
        )
        assert "FROM rdf_props WHERE s = qc" in sql.replace("Graph_KG.", ""), sql

    def test_comprehension_over_path_nodes(self):
        sql = _sql_text(tr("MATCH p = (a)-[*1..2]->(b) RETURN [x IN nodes(p) | x.name] AS r"))
        assert "FROM rdf_props WHERE s = lc" in sql.replace("Graph_KG.", ""), sql

    def test_plain_map_list_keeps_json_value(self):
        sql = _sql_text(tr("UNWIND [[{name: 'a'}]] AS l RETURN any(x IN l WHERE x.name = 'a') AS r"))
        assert "'$.name'" in sql, sql

    def test_returned_node_list_alias_renders_nodes(self):
        # `RETURN nodes` of a WITH alias of nodes(p) returns node objects, not ids.
        sql = _sql_text(tr(self.NODES))
        final = sql.split(")\nSELECT ", 1)[1]
        # 4.6.0 R311: each node is its JSON object in the list, not a JSON string of it
        assert final.startswith("COALESCE((SELECT COALESCE('[' || LIST('{\"_id\"") and " AS nodes" in final, sql


class TestVarLengthRelationshipPropertyMap:
    """Match4 [5]: `[:T* {year: 1988}]` holds every relationship of the path to the
    map; it went to the engine route, which dropped the start node."""

    def test_every_relationship_is_checked(self):
        t = tr("MATCH (a:Artist)-[:WORKED_WITH* {year: 1988}]->(b:Artist) RETURN *")
        sql = _sql_text(t)
        assert "CY_VLP_PATHS" in sql and not t.var_length_paths, sql
        # a number is compared as a number (4.6.0 R298: 7.0 matches a stored 7)
        assert "PATH '$.props.year'" in sql and "<> CAST('1988' AS DOUBLE)" in sql, sql

    def test_non_scalar_value_keeps_the_engine_route(self):
        # a list of integers is checked in SQL since 4.6.0 R301; one of floats has more than one JSON spelling
        t = tr("MATCH (a)-[:T* {w: [1.5, 5]}]->(b) RETURN b")
        assert "CY_VLP_PATHS" not in _sql_text(t)
        assert "CY_VLP_PATHS" in _sql_text(tr("MATCH (a)-[:T* {w: [1, 5]}]->(b) RETURN b"))

    def test_a_float_or_boolean_value_is_checked_in_sql(self):
        # 4.6.0 R298: the engine's labeled route read the start by its labels only and kept a far end when any
        # relationship into it matched
        for q in ("MATCH (a)-[:T* {w: 1.5}]->(b) RETURN b", "MATCH (a)-[:T* {f: true}]->(b) RETURN b"):
            assert "CY_VLP_PATHS" in _sql_text(tr(q)), q


class TestRelationshipBoundByEarlierMatch:
    """Match4 [7]: a relationship bound by one MATCH and crossed again in the next was
    re-joined under its own alias (duplicate alias, duplicate CTE)."""

    Q = "MATCH ()-[r:EDGE]-() MATCH p = (n)-[*0..1]-()-[r]-()-[*0..1]-(m) RETURN count(p) AS c"

    def test_fresh_edge_row_held_to_bound_identity(self):
        sql = _sql_text(tr("MATCH ()-[r:EDGE]-() MATCH (n)-[r]-(m) RETURN n, m"))
        assert sql.count("JOIN _ue3 e3") == 0, sql
        assert "e3._os = e" in sql and "e3._oo = e" in sql, sql

    def test_directed_reuse(self):
        sql = _sql_text(tr("MATCH ()-[r:T]->() MATCH (n)<-[r]-(m) RETURN n, m"))
        assert "e3.s = e" in sql and "e3.o_id = e" in sql, sql

    def test_var_length_path_value_uses_segment_columns(self):
        sql = _sql_text(tr(self.Q))
        assert "vlp5.p" not in sql and ".y" in sql, sql


class TestLastOfEmptyList:
    """Match9 [1]: a zero-hop `[r*0..1]` binds r to []; last(r) indexed -1 and the
    JSON_ARRAYGET UDF failed the whole query (SQLCODE -400)."""

    def test_last_is_guarded_by_length(self):
        sql = _sql_text(tr("MATCH ()-[r*0..1]-() RETURN last(r) AS l"))
        assert "CASE WHEN Graph_KG.JSON_ARRAYLENGTH(" in sql and ") > 0 THEN Graph_KG.JSON_ARRAYGET(" in sql, sql


class TestOptionalVarLengthInSql:
    """Match9 [8], [9]: a one-hop OPTIONAL MATCH over a variable-length relationship
    between bound nodes went to the engine's BFS route, whose SQL joined the target
    alias twice and left `__vl_rel__` placeholders in the WHERE (0 rows)."""

    def test_bound_endpoints_left_join_the_expansion(self):
        t = tr("MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) WHERE r IS NULL AND a <> b RETURN b, r")
        sql = _sql_text(t)
        assert not t.var_length_paths, sql
        assert "LEFT OUTER JOIN JSON_TABLE(Graph_KG.CY_VLP_PATHS(" in sql, sql
        assert "__vl_rel__" not in sql, sql

    def test_target_condition_is_in_the_on(self):
        sql = _sql_text(tr("MATCH (a {name: 'A'}), (x) OPTIONAL MATCH p = (a)-[r*]->(x) RETURN r, x, p"))
        # either CY_VLP_OPT keeps only paths ending at the bound target, or the
        # target equality sits in a LEFT JOIN's ON; never in the WHERE
        where = sql.rpartition("\nWHERE")[2]
        assert ".t = n" not in where, sql
        assert "CY_VLP_OPT(" in sql or ".t = n" in sql.partition("LEFT OUTER JOIN JSON_TABLE(")[2], sql

    def test_two_hop_optional_keeps_the_engine_route(self):
        t = tr("MATCH (a:A) OPTIONAL MATCH (a)-[:T]->()-[r*]->(b) RETURN b")
        assert t.var_length_paths, _sql_text(t)

    def test_path_is_null_when_nothing_matched(self):
        sql = _sql_text(tr("MATCH (a {name: 'A'}), (x) OPTIONAL MATCH p = (a)-[r*]->(x) RETURN r, x, p"))
        assert ".t IS NULL THEN NULL ELSE '{\"nodes\":'" in sql, sql


class TestDurationBeyondDatetimeRange:
    """Temporal10 [9], [10]: years outside Python's 1..9999 folded to NULL."""

    def test_between_large_dates(self):
        t = tr(
            "RETURN duration.between(date('-999999999-01-01'), date('+999999999-12-31')) AS duration"
        )
        assert "'P1999999998Y11M30D'" in _sql_text(t)

    def test_in_seconds_large_local_datetimes(self):
        t = tr(
            "RETURN duration.inSeconds(localdatetime('-999999999-01-01'), "
            "localdatetime('+999999999-12-31T23:59:59')) AS duration"
        )
        assert "'PT17531639991215H59M59S'" in _sql_text(t)

    def test_between_large_reversed_is_negated(self):
        t = tr(
            "RETURN duration.between(date('+999999999-12-31'), date('-999999999-01-01')) AS duration"
        )
        assert "'P-1999999998Y-11M-30D'" in _sql_text(t)


def _sql(q, params=None):
    t = translate_to_sql(parse_query(q), params or {})
    return "\n".join(t.sql) if isinstance(t.sql, list) else t.sql


class TestCountDistinctRelationshipIsByIdentity:
    def test_count_distinct_rel_uses_edge_id(self):
        # Return6 [16]: count(DISTINCT r) counted distinct types (e.p), so every
        # same-type relationship collapsed to 1.
        sql = _sql("MATCH (a)-[r:ATE]->(b) RETURN a, count(DISTINCT r) AS c")
        assert "COUNT(DISTINCT e" in sql and ".edge_id)" in sql
        assert ".p) AS c" not in sql

    def test_undirected_cte_carries_edge_id(self):
        # CountingSubgraphMatches1 [7]: the undirected _ue CTE had no edge_id, so
        # count(DISTINCT r) over it failed with -29.
        sql = _sql("MATCH (n)-[r]-(n) RETURN count(DISTINCT r)")
        assert "COUNT(DISTINCT e1.edge_id)" in sql
        cte = sql.split("SELECT COUNT", 1)[0]
        assert cte.count("edge_id") == 2


class TestUnwindMapParamPropertyIntoMerge:
    def _params(self, q, params):
        t = translate_to_sql(parse_query(q), params)
        ps = t.parameters if t.parameters and isinstance(t.parameters[0], list) else [t.parameters]
        return [x for p in ps for x in p]

    def test_unwound_map_property_resolves_per_element(self):
        # Unwind1 [14]: `prop.login` over an unwound map parameter was bound as the
        # PropertyReference itself, not the element's value.
        flat = self._params(
            "UNWIND $props AS prop MERGE (p:Person {login: prop.login}) "
            "SET p.name = prop.name RETURN p.name, p.login",
            {"props": [{"login": "l1", "name": "n1"}, {"login": "l2", "name": "n2"}]},
        )
        assert not any("PropertyReference" in str(x) for x in flat)
        assert {"l1", "l2", "n1", "n2"} <= {str(x) for x in flat}

    def test_return_scans_only_the_projected_variable(self):
        # Unwind1 [6]: y (matched) and e (merged) were both rebuilt as tables and
        # comma-joined, so IRIS rejected the LEFT JOIN on the first one (-23).
        t = translate_to_sql(
            parse_query(
                "UNWIND $events AS event MATCH (y:Year {year: event.year}) "
                "MERGE (e:Event {id: event.id}) MERGE (y)<-[:IN]-(e) RETURN e.id AS x ORDER BY x"
            ),
            {"events": [{"year": 2016, "id": 1}, {"year": 2016, "id": 2}]},
        )
        final = t.sql[-1] if isinstance(t.sql, list) else t.sql
        # The merged e is found by one lookup subquery per element, inside WHERE.
        assert final[: final.index("\nWHERE")].count("nodes n") == 1


class TestUnwindRangeClippedToWithLimit:
    def test_range_is_clipped_to_the_limit(self):
        # Aggregation3 [2]: range(1000000, 2000000) was spelled out as a million-element
        # JSON_ARRAY literal and IRIS failed at Prepare (<STRINGSTACK>).
        sql = _sql("UNWIND range(1000000, 2000000) AS i WITH i LIMIT 3000 RETURN sum(i)")
        assert "1002999" in sql and "1003000" not in sql

    def test_limit_after_skip_keeps_skip_plus_limit(self):
        sql = _sql("UNWIND range(1, 500) AS i WITH i SKIP 2 LIMIT 3 RETURN i")
        assert "JSON_ARRAY(1, 2, 3, 4, 5)" in sql

    def test_ordered_with_is_not_clipped(self):
        sql = _sql("UNWIND range(1, 20) AS i WITH i ORDER BY i DESC LIMIT 3 RETURN i")
        assert "20" in sql


class TestHarnessScopesEachMatchVariableOnce:
    def test_parenthesised_where_variable_is_not_labelled(self):
        # Pattern1 [11]: `MATCH (n) WHERE (n)` became `WHERE (n:TCK_x)`, a label
        # predicate, so the expected InvalidArgumentType never fired.
        from tests.tck.steps.query import _inject_match_scope

        out = _inject_match_scope("MATCH (n) WHERE (n) RETURN n", "TCK_x")
        assert out == "MATCH (n:TCK_x) WHERE (n) RETURN n"
def _stmts(t):
    sqls = t.sql if isinstance(t.sql, list) else [t.sql]
    params = t.parameters if isinstance(t.sql, list) else [t.parameters]
    return list(zip(sqls, params))


class TestCreateAfterMatchIsPerRow:
    """Match5 [25]-[29] setup: `MATCH (d:D) CREATE (e:E {name: d.name + '0'})` made
    one node for the whole statement (a single fixed id) instead of one per matched
    row, and bound the AST of `d.name + '0'` as a parameter (IRIS ARGUMENT ERROR)."""

    Q = (
        "MATCH (d:D) CREATE (e1:E {name: d.name + '0'}), (e2:E {name: d.name + '1'}) "
        "CREATE (d)-[:LIKES]->(e1), (d)-[:LIKES]->(e2)"
    )

    def test_no_ast_nodes_bound_as_parameters(self):
        for sql, params in _stmts(tr(self.Q)):
            for p in params:
                assert isinstance(p, (str, int, float, bool, type(None))), (sql, p)
            assert sql.count("?") == len(params), sql

    def test_new_node_id_derives_from_the_matched_row(self):
        node_inserts = [s for s, _ in _stmts(tr(self.Q)) if re.search(r"INSERT INTO \S*nodes \(", s)]
        assert len(node_inserts) == 2
        for s in node_inserts:
            assert "n0.%ID" in s, s

    def test_property_expression_is_computed_in_sql(self):
        props = [s for s, _ in _stmts(tr(self.Q)) if re.search(r"INSERT INTO \S*rdf_props ", s)]
        assert len(props) == 2
        for s in props:
            assert "n0" in s and "name" in s, s

    def test_edges_target_the_per_row_node(self):
        edges = [(s, p) for s, p in _stmts(tr(self.Q)) if re.search(r"INSERT INTO \S*rdf_edges ", s)]
        assert len(edges) == 2
        for s, _ in edges:
            assert re.search(r"n\d+\.node_id c3", s), s

    def test_anonymous_created_node_is_per_row(self):
        stmts = _stmts(tr("MATCH (a:A) CREATE (a)-[:R]->(:B)"))
        edge = [s for s, _ in stmts if re.search(r"INSERT INTO \S*rdf_edges ", s)]
        assert len(edge) == 1 and re.search(r"n\d+\.node_id c3", edge[0]), edge

    def test_create_without_match_keeps_literal_id(self):
        stmts = _stmts(tr("CREATE (e:E {name: 'x'})"))
        assert not any("%ID" in s for s, _ in stmts)


class TestRelationshipListPathByEdgeId:
    """Match4 [8], Match9 [6]: `WITH [r1, r2] AS rs … MATCH (first)-[rs*]->(second)`.

    A relationship carried through WITH carries its edge_id, a list of
    relationships carries the list of edge ids, and a var-length pattern over a
    bound list walks exactly those edges, in order, through CY_VLP_CHAIN.
    """

    M4 = (
        "MATCH ()-[r1]->()-[r2]->() WITH [r1, r2] AS rs LIMIT 1 "
        "MATCH (first)-[rs*]->(second) RETURN first, second"
    )
    M9 = (
        "MATCH (a)-[r1]->()-[r2]->(b) WITH [r1, r2] AS rs, a AS first, b AS second LIMIT 1 "
        "MATCH (first)-[rs*]->(second) RETURN first, second"
    )

    def test_with_relationship_carries_its_edge_id(self):
        sql = tr("MATCH ()-[r]->() WITH r RETURN r").sql
        assert re.search(r"e\d+\.edge_id AS __edge_r_id", sql), sql

    def test_forwarded_relationship_keeps_its_edge_id(self):
        sql = tr("MATCH ()-[r]->() WITH r WITH r AS q RETURN q").sql
        assert "Stage1.__edge_r_id AS __edge_q_id" in sql, sql

    def test_grouped_relationship_groups_on_edge_id(self):
        sql = tr("MATCH ()-[r]->() WITH r, count(*) AS c RETURN r, c").sql
        assert re.search(r"GROUP BY .*e\d+\.edge_id", sql, re.S), sql

    def test_list_of_relationships_carries_edge_ids(self):
        sql = tr(self.M4).sql
        assert re.search(
            r"JSON_ARRAY\(e\d+\.edge_id, e\d+\.edge_id\) AS __rels_rs_eids", sql
        ), sql

    def test_collected_relationships_carry_edge_ids(self):
        sql = tr("MATCH ()-[r]->() WITH collect(r) AS rs RETURN rs").sql
        assert re.search(r"JSON_ARRAYAGG\(e\d+\.edge_id\).* AS __rels_rs_eids", sql), sql

    def test_forwarded_list_keeps_its_edge_ids(self):
        sql = tr(
            "MATCH ()-[r1]->()-[r2]->() WITH [r1, r2] AS rs WITH rs AS xs "
            "MATCH (a)-[xs*]->(b) RETURN a, b"
        ).sql
        assert "Stage1.__rels_rs_eids AS __rels_xs_eids" in sql, sql
        assert "CY_VLP_CHAIN(Stage2.__rels_xs_eids" in sql, sql

    def test_bound_list_walks_the_chain_not_all_paths(self):
        q = tr(self.M4)
        assert "CY_VLP_CHAIN(Stage1.__rels_rs_eids, 'out'" in q.sql, q.sql
        assert "CY_VLP_PATHS" not in q.sql, q.sql
        assert q.var_length_paths in (None, []), q.var_length_paths

    def test_fresh_source_is_the_chain_start(self):
        sql = tr(self.M4).sql
        assert re.search(r"vlp\d+\.s = n\d+\.node_id", sql), sql

    def test_bound_endpoints_are_the_chain_ends(self):
        sql = tr(self.M9).sql
        assert "CY_VLP_CHAIN(Stage1.__rels_rs_eids" in sql, sql
        assert re.search(r'vlp\d+\.s = Stage1\."first"', sql), sql
        assert re.search(r'Stage1\."second" = vlp\d+\.t', sql), sql

    def test_incoming_chain_direction(self):
        sql = tr(
            "MATCH ()-[r1]->()-[r2]->() WITH [r2, r1] AS rs "
            "MATCH (a)<-[rs*]-(b) RETURN a, b"
        ).sql
        assert "CY_VLP_CHAIN(Stage1.__rels_rs_eids, 'in'" in sql, sql

    def test_unbound_var_length_still_walks_all_paths(self):
        sql = tr("MATCH (a)-[rs*]->(b) RETURN a, b").sql
        assert "CY_VLP_PATHS" in sql and "CY_VLP_CHAIN" not in sql, sql


class TestVlpChainUdfDefinition:
    """CY_VLP_CHAIN ships with the other CY_ UDFs and survives DBAPI DDL."""

    def _ddl(self):
        from iris_vector_graph.schema import GraphSchema

        hits = [s for s in GraphSchema.get_procedures_sql_list() if "Graph_KG.CY_VLP_CHAIN(" in s]
        assert len(hits) == 1, hits
        return hits[0]

    def test_is_deployed_with_the_procedures(self):
        assert "CREATE OR REPLACE FUNCTION Graph_KG.CY_VLP_CHAIN(" in self._ddl()

    def test_body_has_no_ddl_tokenizer_hazards(self):
        body = self._ddl().split("LANGUAGE OBJECTSCRIPT", 1)[1]
        assert "'" not in body and "?" not in body and ":1" not in body.replace(" : 1", "")

    def test_returns_the_vlp_row_columns_plus_source(self):
        body = self._ddl()
        for key in ('"t"', '"l"', '"n"', '"y"', '"r"', '"k"', '"s"'):
            assert key in body, key


class TestDeleteRelThenCreateUsesPreStatementMatch:
    """Match5 [26]/[27] setup: `MATCH (a)-[r]->(b) DELETE r CREATE (b)-[:LIKES]->(a)`.
    The DELETE ran first, so the CREATE re-ran the MATCH over a graph with the
    edges gone and made nothing. The DELETE also removed every edge whose s, p and
    o_id each appeared somewhere in the match rather than the matched edges."""

    Q26 = "MATCH (a:A)-[r]->(b) DELETE r CREATE (b)-[:LIKES]->(a)"
    Q27 = "MATCH (a)-[r]->(b) WHERE NOT a:A DELETE r CREATE (b)-[:LIKES]->(a)"

    @staticmethod
    def _kinds(stmts):
        out = []
        for s, _ in stmts:
            if s.startswith("__capture_edge_hwm__"):
                out.append("hwm")
            elif re.search(r"DELETE FROM \S*rdf_edges ", s):
                out.append("del")
            elif re.search(r"INSERT INTO \S*rdf_edges ", s):
                out.append("ins")
        return out

    @pytest.mark.parametrize("q", [Q26, Q27])
    def test_create_runs_before_the_delete(self, q):
        assert self._kinds(_stmts(tr(q))) == ["hwm", "ins", "del"]

    @pytest.mark.parametrize("q", [Q26, Q27])
    def test_delete_is_by_matched_edge_id_below_the_high_water_mark(self, q):
        dels = [(s, p) for s, p in _stmts(tr(q)) if re.search(r"DELETE FROM \S*rdf_edges ", s)]
        assert len(dels) == 1
        s, p = dels[0]
        assert re.search(r"WHERE edge_id IN \(SELECT e\d+\.edge_id", s), s
        assert " IN (SELECT e3.s" not in s and "p IN (" not in s, s
        assert s.rstrip().endswith("AND edge_id <= ?"), s
        assert p[-1] == "__EDGE_HWM__"
        assert s.count("?") == len(p), (s, p)

    def test_delete_without_create_is_by_edge_id_and_not_reordered(self):
        stmts = _stmts(tr("MATCH (a:A)-[r]->(b) DELETE r"))
        assert self._kinds(stmts) == ["del"]
        s, p = stmts[0]
        assert re.search(r"WHERE edge_id IN \(SELECT e\d+\.edge_id", s), s
        assert "__EDGE_HWM__" not in p

    def test_undirected_delete_uses_the_cte_edge_id(self):
        stmts = _stmts(tr("MATCH (a:A)-[r]-(b) DELETE r"))
        dels = [s for s, _ in stmts if re.search(r"DELETE FROM \S*rdf_edges ", s)]
        assert len(dels) == 1 and re.search(r"edge_id IN \(SELECT \w+\.edge_id", dels[0]), dels


class TestEdgeHighWaterMarkSentinel:
    """The executor side of the Match5 [26]/[27] fix: `__capture_edge_hwm__` runs its
    SELECT, and later `__EDGE_HWM__` bind parameters take the captured value."""

    def test_hwm_is_captured_and_substituted(self):
        from unittest.mock import MagicMock

        from iris_vector_graph.stores.iris_sql_store import IRISGraphStore

        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value = cur
        cur.description = None
        cur.fetchone.return_value = (41,)
        store = IRISGraphStore(conn)
        store.execute_transaction(
            [
                "__capture_edge_hwm__ SELECT COALESCE(MAX(edge_id), 0) FROM rdf_edges",
                "INSERT INTO rdf_edges (s, p, o_id) VALUES (?, ?, ?)",
                "DELETE FROM rdf_edges WHERE edge_id IN (SELECT 1) AND edge_id <= ?",
            ],
            [[], ["a", "R", "b"], ["__EDGE_HWM__"]],
        )
        calls = [c.args for c in cur.execute.call_args_list]
        assert ("SELECT COALESCE(MAX(edge_id), 0) FROM rdf_edges", []) in calls
        assert (
            "DELETE FROM rdf_edges WHERE edge_id IN (SELECT 1) AND edge_id <= ?",
            [41],
        ) in calls
        assert not any(str(c[0]).startswith("__capture") for c in calls)


class TestBidirectedBracketRelationship:
    """Match5 [27] query: `()<-[:LIKES*3]->(c)` is the bidirected form, matched as
    undirected (openCypher). The parser demanded `-` after `]` once it saw `<-`."""

    def test_bidirected_bracket_parses_as_both(self):
        from iris_vector_graph.cypher import ast as cast

        q = parse_query("MATCH (a)<-[r:LIKES*3]->(c) RETURN c")
        rel = q.query_parts[0].clauses[0].patterns[0].relationships[0]
        assert rel.direction == cast.Direction.BOTH
        assert rel.types == ["LIKES"] and rel.variable_length is not None

    def test_bidirected_translates_like_undirected(self):
        a = tr("MATCH (a:A)-[:LIKES]->()<-[:LIKES*3]->(c) RETURN c.name")
        b = tr("MATCH (a:A)-[:LIKES]->()-[:LIKES*3]-(c) RETURN c.name")
        assert a.sql == b.sql and a.parameters == b.parameters


class TestEmptyStringSurvivesLiteralListIteration:
    """WithOrderBy1 [45] (string example): JSON_TABLE turns '' into NULL, so '' was
    neither sorted first nor counted as smaller than the other strings. A literal
    string list iterates as a UNION ALL of literals instead."""

    Q = (
        "WITH ['b', '', 'a'] AS values "
        "WITH values, size(values) AS numOfValues "
        "UNWIND values AS value "
        "WITH size([x IN values WHERE x < value]) AS x, value, numOfValues ORDER BY value "
        "WITH numOfValues, collect(x) AS orderedX "
        "RETURN orderedX = range(0, numOfValues - 1) AS equal"
    )

    def test_no_json_table_over_the_literal_list(self):
        sql = tr(self.Q).sql
        assert 'JSON_TABLE(Stage2."values"' not in sql, sql
        assert "JSON_TABLE(Stage1.\"values\"" not in sql, sql

    def test_comprehension_iterates_inlined_literals(self):
        sql = tr(self.Q).sql
        assert "SELECT '' AS x" in sql, sql

    def test_list_without_empty_string_keeps_json_table(self):
        sql = tr("WITH ['b', 'a'] AS vs UNWIND vs AS v RETURN v").sql
        assert "JSON_TABLE" in sql, sql


class TestListElementKindAcrossCollectUnwind:
    """Comparison1 [3]: `collect(['0', 0])` unwound gives `arr[0]` = '0' (a string);
    SQL compared it to toInteger(n.id) = 0 and matched. Cypher equality across value
    kinds is false (null when either side is null)."""

    def test_string_element_never_equals_integer(self):
        sql = tr(
            "WITH collect(['0', 0]) AS things UNWIND things AS arr "
            "WITH arr[0] AS expected MATCH (n) WHERE toInteger(n.id) = expected RETURN n"
        ).sql
        assert "= Stage2.expected" not in sql, sql
        assert "ELSE 0 END = 1" in sql, sql

    def test_numeric_element_still_compares(self):
        sql = tr(
            "WITH collect([0, 0.5]) AS numbers UNWIND numbers AS arr "
            "WITH arr[0] AS expected MATCH (n) WHERE toInteger(n.id) = expected RETURN n"
        ).sql
        assert "= Stage2.expected" in sql, sql


class TestPathFunctionsOverCollectedPaths:
    """List12 [4]/[5]: `[x IN collect(p) | head(nodes(x))]` raised "'x' is not a named
    path variable"; the comprehension variable ranges over the collected path."""

    def test_nodes_of_comprehension_variable_over_collect(self):
        sql = tr("MATCH p = (n)-->() RETURN [x IN collect(p) | head(nodes(x))] AS p").sql
        # the head node id, rendered as the node itself
        assert "JSON_ARRAYAGG('{\"_id\":\"' || Graph_KG.JSON_ARRAYGET(JSON_ARRAY(n0.node_id, n1.node_id), 0)" in sql, sql
        assert '"_labels"' in sql, sql

    def test_in_with_next_to_count(self):
        sql = tr(
            "MATCH p = (n:A)-->() WITH [x IN collect(p) | head(nodes(x))] AS p, count(n) AS c "
            "RETURN p, c"
        ).sql
        assert "JSON_ARRAYGET(JSON_ARRAY(" in sql and "COUNT(" in sql.upper(), sql
        # the comprehension over collect() is itself an aggregate, not a grouping key
        assert "GROUP BY" not in sql, sql


def _unquoted(sql, word):
    """Occurrences of `word` as a bare SQL identifier (not "quoted", not in a string)."""
    import re

    s = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.findall(r'(?<![\w"])' + word + r'(?![\w"])', s, re.I)


class TestReservedWordStageAliasesAreQuoted:
    """Match9 [6]: `WITH a AS first … MATCH (first)-…` — a Cypher alias that is an
    IRIS reserved word must be quoted wherever the SQL references its stage column.
    """

    M9 = (
        "MATCH (a)-[r1]->()-[r2]->(b) WITH [r1, r2] AS rs, a AS first, b AS second LIMIT 1 "
        "MATCH (first)-[rs*]->(second) RETURN first, second"
    )

    def test_match9_6_sql_quotes_first_everywhere(self):
        sql = _sql(self.M9)
        assert _unquoted(sql, "first") == []
        assert 'Stage1."first"' in sql

    def test_return_stage_node(self):
        sql = _sql("MATCH (a) WITH a AS first RETURN first")
        assert _unquoted(sql, "first") == []

    def test_match_from_stage_node_both_directions(self):
        for q in (
            "MATCH (a) WITH a AS first MATCH (first)-->(b) RETURN b",
            "MATCH (a) WITH a AS first MATCH (b)-->(first) RETURN b, first",
            "MATCH (a) WITH a AS first OPTIONAL MATCH (first)-->(b) RETURN first, b",
            "MATCH (a) WITH a AS first MATCH (first)-[*1..2]->(b) RETURN b",
        ):
            assert _unquoted(_sql(q), "first") == [], q

    def test_stage_relationship(self):
        sql = _sql("MATCH (a)-[r]->(b) WITH r AS first RETURN type(first), first")
        assert _unquoted(sql, "first") == []

    def test_delete_create_merge_from_stage(self):
        for q in (
            "MATCH (a) WITH a AS first DELETE first",
            "MATCH (a) WITH a AS first CREATE (first)-[:T]->(:B)",
            "MATCH (a) WITH a AS first MERGE (first)-[:T]->(b:B) RETURN b",
            "MATCH (a) WITH a AS first SET first.x = 1 RETURN first",
        ):
            assert _unquoted(_sql(q), "first") == [], q

    def test_count_alias_quoted(self):
        sql = _sql("MATCH (a) WITH a AS count MATCH (count)-->(b) RETURN count, b")
        assert _unquoted(sql, "count") == []

    def test_non_reserved_alias_stays_unquoted(self):
        sql = _sql("MATCH (a) WITH a AS x MATCH (x)-->(b) RETURN x, b")
        assert "Stage1.x" in sql
        assert '"x"' not in sql

    def test_output_column_names_unquoted(self):
        t = translate_to_sql(parse_query("MATCH (a) WITH a AS first RETURN first"), {})
        sql = t.sql if isinstance(t.sql, str) else t.sql[-1]
        assert "AS first_id" in sql
        cmap = getattr(t, "column_name_map", None) or {}
        assert all('"' not in str(k) and '"' not in str(v) for k, v in cmap.items())


class TestGraphValuesInReturnedListAndMap:
    """Return2 [12]/[13]: `RETURN [n, r, m]` and `RETURN {node1: n, rel: r}` listed
    the node ids and the relationship type; they must list the node and the
    relationship values themselves."""

    def test_list_of_nodes_and_relationship(self):
        sql = tr("MATCH (n)-[r]->(m) RETURN [n, r, m] AS r").sql
        assert "JSON_ARRAY(n0.node_id, e2.p, n1.node_id)" not in sql, sql
        assert '"_labels"' in sql and '"type"' in sql and "e2.qualifiers" in sql, sql

    def test_map_of_nodes_and_relationship(self):
        sql = tr("MATCH (n)-[r]->(m) RETURN {node1: n, rel: r, node2: m} AS m").sql
        assert '"_labels"' in sql and '"type"' in sql, sql

    def test_with_list_keeps_ids(self):
        # a WITH list of nodes still carries node ids for later MATCHes
        sql = tr("MATCH (n)-[r]->(m) WITH [n, m] AS l RETURN size(l) AS s").sql
        assert "JSON_ARRAY(n0.node_id, n1.node_id)" in sql, sql


class TestUnboundedVarLengthPatternPredicate:
    """Pattern1 [17]: `WHERE (n)-[:REL1*]-(m)` kept a single hop; it must walk any
    number of hops."""

    def test_unbounded_predicate_walks_paths(self):
        sql = tr("MATCH (n), (m) WHERE (n)-[:REL1*]-(m) RETURN n, m").sql
        assert "CY_VLP_PATHS(n0.node_id, '[\"REL1\"]', 'both', 1, " in sql, sql
        assert ".t = n1.node_id" in sql, sql

    def test_negated_unbounded_predicate(self):
        sql = tr("MATCH (n), (m) WHERE NOT (n)-[*]->(m) RETURN n, m").sql
        assert "NOT (EXISTS (SELECT 1 FROM JSON_TABLE(Graph_KG.CY_VLP_PATHS(" in sql, sql

    def test_bounded_predicate_still_unrolls(self):
        sql = tr("MATCH (n), (m) WHERE (n)-[:R*1..2]->(m) RETURN n, m").sql
        assert "CY_VLP_PATHS" not in sql, sql


class TestPathFunctionsOnWithProjectedPath:
    """With6 [4]: a path projected through WITH is a stage column holding the path
    JSON; nodes(p) / length(p) must read it instead of raising 'not a named path'."""

    def test_nodes_of_projected_path(self):
        sql = tr("MATCH p = ()-[*]->() WITH count(*) AS c, p AS p RETURN nodes(p) AS nodes").sql
        assert "Graph_KG.JSON_VALUE(Stage1.p, '$.nodes')" in sql, sql

    def test_length_of_projected_path(self):
        sql = tr("MATCH p = ()-[]->() WITH p RETURN length(p) AS l").sql
        assert "Graph_KG.JSON_ARRAYLENGTH(Graph_KG.JSON_VALUE(Stage1.p, '$.rels'))" in sql, sql


class TestCollectNodesOfPath:
    """ReturnOrderBy2 [12]: collect(nodes(p)) collected id lists; each element must
    be the path's list of nodes."""

    def test_collect_nodes_hydrates_each_path(self):
        sql = tr("MATCH p = (a)-[*]->(b) RETURN collect(nodes(p)) AS paths, length(p) AS l").sql
        assert "JSON_ARRAYAGG((SELECT JSON_ARRAYAGG('{\"_id\":\"' || " in sql, sql
        assert "FROM JSON_TABLE(Graph_KG.LIST_CONCAT(JSON_ARRAY(n0.node_id), vlp1.n)" in sql, sql

    def test_collect_of_scalar_unchanged(self):
        sql = tr("MATCH (a) RETURN collect(a.name) AS names").sql
        assert "JSON_TABLE" not in sql, sql


class TestCollectedNodePropertyKeyInlined:
    """List12 [1]/[2] prerequisite: `[x IN nodes | x.name]` over collect(a) bound
    the key as a parameter inside JSON_ARRAYAGG over JSON_TABLE, and IRIS failed
    with 'Incorrect number of parameters'. The key is an escaped literal now."""

    def test_comprehension_over_collected_nodes_inlines_key(self):
        r = tr(
            "MATCH (a:Label1) WITH collect(a) AS nodes "
            "WITH nodes, [x IN nodes | x.name] AS oldNames RETURN oldNames"
        )
        # the key inlined, and the node's own graph when the JSON names it (4.6.0 R310)
        assert "Graph_KG.JSON_VALUE(lc2.x, '$._id') AND \"key\" = 'name' AND (" in r.sql, r.sql
        assert r.parameters[0] == ["Label1"], r.parameters

    def test_quote_in_key_is_escaped(self):
        sql = tr("MATCH (a) WITH collect(a) AS ns RETURN [x IN ns | x.`it's`] AS v").sql
        assert "\"key\" = 'it''s' AND (" in sql, sql


class TestWhereOnBooleanWithAlias:
    """Comparison2 [3]: `WITH lhs < rhs AS result WHERE result` expanded the alias
    to its CASE value, and IRIS rejects a bare CASE as a predicate (SQLCODE -14)."""

    def test_where_on_comparison_alias_is_a_predicate(self):
        sql = tr(
            "UNWIND [1, 2] AS a UNWIND [1, 3] AS c WITH a, c "
            "WITH a, c, a < c AS b WHERE b RETURN a, c"
        ).sql
        assert "WHERE CASE WHEN" not in sql, sql
        assert "WHERE Stage1.a < Stage1.c\n" in sql, sql

    def test_where_on_property_comparison_alias(self):
        sql = tr("MATCH (n) WITH n, n.x > 1 AS b WHERE b RETURN n").sql
        assert "AND CASE WHEN" not in sql and "WHERE CASE WHEN" not in sql, sql

    def test_negated_alias(self):
        sql = tr("UNWIND [1, 2] AS a WITH a, a > 1 AS b WHERE NOT b RETURN a").sql
        assert "NOT (CASE WHEN" not in sql, sql


_DISTINCT_TYPES = (
    "MATCH p = (n:N)-[r:REL]->() "
    "UNWIND [n, r, p, 1.5, ['list'], 'text', null, false, 0.0 / 0.0, {a: 'map'}] AS types "
)


class TestMixedGraphValueList:
    """ReturnOrderBy1 [11]/[12], WithOrderBy1 [21]/[22], Comparison2 [3]: a list
    literal mixing graph values with other values keeps each element's type in
    its text, so ORDER BY and comparisons can rank it (CY_SORT_KEY / CY_CMP)."""

    def test_elements_carry_their_type(self):
        sql = tr(_DISTINCT_TYPES + "RETURN types ORDER BY types").sql
        assert "'{\"_id\":\"' || n0.node_id" in sql, sql
        assert "'{\"type\":\"' || e3.p" in sql, sql
        assert "'{\"nodes\":' || JSON_ARRAY(n0.node_id, n2.node_id)" in sql, sql
        assert "'false'" in sql and "'NaN'" in sql, sql
        assert "CAST('NaN' AS DOUBLE)" not in sql, sql

    def test_homogeneous_graph_list_unchanged(self):
        sql = tr("MATCH (n), (m) UNWIND [n, m] AS x RETURN x").sql
        assert "JSON_ARRAY(n0.node_id, n1.node_id)" in sql, sql

    def test_scalar_list_unchanged(self):
        sql = tr("UNWIND [1, true, 'a'] AS x RETURN x").sql
        # the rows bind their values (4.6.0 R273 adds a flag column that tells the boolean from 1), not the mixed
        # graph list's 'true' spelling
        assert "SELECT 'true'" not in sql and "SELECT ? AS x, 1 AS x__b" in sql, sql

    def test_subscripted_elements_compare_by_orderability(self):
        sql = tr(
            "MATCH p = (n)-[r]->() WITH [n, r, p, '', 1, 3.14, true, null, [], {}] AS types "
            "UNWIND range(0, size(types) - 1) AS i UNWIND range(0, size(types) - 1) AS j "
            "WITH types[i] AS lhs, types[j] AS rhs WHERE i <> j "
            "WITH lhs, rhs, lhs < rhs AS result WHERE result RETURN lhs, rhs"
        ).sql
        assert "Graph_KG.CY_CMP(Stage2.lhs, Stage2.rhs) = -1" in sql, sql
        assert "'true'" in sql, sql

    def test_plain_stage_comparison_unchanged(self):
        sql = tr("UNWIND [1, 2] AS a WITH a WHERE a < 2 RETURN a").sql
        assert "CY_CMP" not in sql, sql

    @pytest.mark.parametrize(
        "v, rank",
        [
            ('{"_id":"x","_labels":[],"_props":[]}', "b"),
            ('{"type":"REL","props":{}}', "c"),
            ('{"nodes":["a","b"],"rels":["REL"]}', "e"),
            ('{"a": "map"}', "a"),
        ],
    )
    def test_sort_key_ranks_graph_values(self, iris_cursor, v, rank):
        iris_cursor.execute("SELECT Graph_KG.CY_SORT_KEY(?, 'x')", [v])
        assert iris_cursor.fetchone()[0][0] == rank


class TestHarnessOrderedMixedTypes:
    """ReturnOrderBy1 [11]/[12]: an ordered column mixing types normalises each
    actual cell against its own expected cell, and a single relationship cell
    ([:REL]) matches a {"type", "props"} value. The other cells are typed values (4.6.0 R311: the harness compares
    the Python type)."""

    def _table(self, cells):
        from tests.tck.steps.comparison import TCKResultTable, TCKValue

        return TCKResultTable(
            columns=["types"],
            rows=[[TCKValue.parse(c)] for c in cells],
            ordered=True,
            list_unordered=False,
        )

    def test_boolean_after_map_in_ordered_column(self):
        t = self._table(["{a: 'map'}", "false", "1.5"])
        rows = [{"types": {"a": "map"}}, {"types": False}, {"types": 1.5}]
        assert t.compare(rows, ["types"]) is None

    def test_single_relationship_cell(self):
        t = self._table(["{a: 'map'}", "[:REL]"])
        rows = [{"types": {"a": "map"}}, {"types": '{"type":"REL","props":{}}'}]
        assert t.compare(rows, ["types"]) is None

    def test_wrong_relationship_type_still_fails(self):
        t = self._table(["{a: 'map'}", "[:REL]"])
        rows = [{"types": {"a": "map"}}, {"types": '{"type":"OTHER","props":{}}'}]
        assert t.compare(rows, ["types"]) is not None

    def test_unordered_mixed_types(self):
        # WithOrderBy1 [21]/[22]: the same per-cell fallback applies unordered.
        from tests.tck.steps.comparison import TCKResultTable, TCKValue

        t = TCKResultTable(
            columns=["types"],
            rows=[[TCKValue.parse(c)] for c in ["{a: 'map'}", "[:REL]", "['list']", "false", "'text'"]],
            ordered=False,
            list_unordered=False,
        )
        rows = [
            {"types": ["list"]},
            {"types": False},
            {"types": '{"type":"REL","props":{}}'},
            {"types": "text"},
            {"types": {"a": "map"}},
        ]
        assert t.compare(rows, ["types"]) is None


class TestMixedGraphListElementAccess:
    """Graph3 [6], Graph4 [5], Graph6 [4]: an element of a list mixing graph values
    with others is node / relationship JSON, so labels(), type() and property access
    read the id / type / props out of it."""

    @staticmethod
    def _sql(q):
        return translate_to_sql(parse_query(q)).sql

    def test_labels_of_mixed_list_element_reads_id(self):
        sql = self._sql("MATCH (a) WITH [a, 1] AS list RETURN labels(list[0]) AS l")
        assert "'$._id'" in sql.split("FROM Stage1", 1)[-1] or "'$._id'" in sql.rsplit("SELECT", 1)[-1]

    def test_type_of_mixed_list_element_reads_type(self):
        sql = self._sql("MATCH ()-[r]->() WITH [r, 1] AS list RETURN type(list[0])")
        assert "'$.type'" in sql.rsplit("SELECT", 1)[-1]

    def test_property_of_mixed_list_node_element(self):
        sql = self._sql("MATCH (n) WITH [123, n] AS list RETURN (list[1]).existing")
        tail = sql.rsplit("SELECT CASE", 1)[-1]
        assert "'$._id'" in tail and "\"key\" = 'existing'" in tail

    def test_property_of_mixed_list_rel_element(self):
        sql = self._sql("MATCH ()-[r]->() WITH [123, r] AS list RETURN (list[1]).k")
        tail = sql.rsplit("SELECT CASE", 1)[-1]
        assert "'$.props'" in tail and "'$.k'" in tail

    def test_plain_id_list_sql_unchanged(self):
        # Not a mixed list: no JSON unwrapping.
        sql = self._sql("MATCH (a) WITH [a] AS list RETURN labels(list[0]) AS l")
        assert "'$._id'" not in sql.rsplit("SELECT", 1)[-1]
_M4_SETUP = (
    "CREATE (a {var: 'start'}), (b {var: 'end'}) WITH * "
    "UNWIND range(1, 20) AS i CREATE (n {var: i}) "
    "WITH a, b, [a] + collect(n) + [b] AS nodeList "
    "UNWIND range(0, size(nodeList) - 2, 1) AS i "
    "WITH nodeList[i] AS n1, nodeList[i+1] AS n2 "
    "CREATE (n1)-[:T]->(n2)"
)


class TestUnwindCreateThenLaterStages:
    """Match4 [4] setup failed -23 (Label 'STAGE2' is not listed among the
    applicable tables): the created-node ids of the UNWIND+CREATE part were
    re-applied to every later part, which replaced `FROM Stage2` and the second
    UNWIND's JSON_TABLE with `FROM nodes nX WHERE node_id IN (...)`. The same
    reset also dropped `Stage1` from the part that did the CREATE.
    """

    def _stage(self, sql, n):
        m = re.search(rf"Stage{n} AS \((.*?)\n\)", sql, re.S)
        assert m, sql
        return m.group(1)

    def test_later_part_keeps_its_stage_and_unwind(self):
        sql = _sql(_M4_SETUP)
        s3 = self._stage(sql, 3)
        # the UNWIND list is a column of Stage2, not a correlated JSON_TABLE argument (4.6.0 R310)
        assert "FROM %NOREDUCE Stage2) Stage2" in s3, s3
        assert "CypherFn_IVGRANGE" in s3, s3
        assert "node_id IN" not in s3, s3

    def test_create_part_keeps_earlier_stage(self):
        s2 = self._stage(_sql(_M4_SETUP), 2)
        assert "Stage1" in s2, s2

    def test_list_element_endpoint_reads_node_id(self):
        # nodeList mixes plain ids ([a]) with collected node JSON (collect(n)):
        # an endpoint taken from it must use the element's `_id`.
        sql = _sql(_M4_SETUP)
        ins = sql[sql.index("rdf_edges (s") :]
        assert "'$._id'" in ins, ins

    def test_chained_list_concat_stays_a_list(self):
        # `[a] + collect(n) + [b]`: the outer + saw a nested + and took it for a
        # string, so it emitted `||` and made `[..][..]`, which JSON_ARRAYLENGTH
        # rejects (-149/-400) when size(nodeList) runs
        s2 = self._stage(_sql(_M4_SETUP), 2)
        assert s2.count("Graph_KG.LIST_CONCAT(") == 2, s2
        assert "||  CAST(JSON_ARRAY(b)" not in s2 and ") || CAST(JSON_ARRAY(b)" not in s2, s2

    def test_chained_string_concat_of_literals_still_concatenates(self):
        assert "LIST_CONCAT" not in _sql("RETURN 'a' + 'b' + 'c' AS s")

    def test_chained_string_concat_over_a_column_concatenates_unless_the_column_holds_a_list(self):
        # 4.8.0: a WITH column may hold a list, so `x + 'b'` reads LIST_CONCAT for a row whose x starts with '[' and
        # joins the strings for every other row (live: WITH 'x' AS x RETURN x + 'b' + 'c' answers 'xbc')
        sql = _sql("WITH 'x' AS x RETURN x + 'b' + 'c' AS s")
        assert "SUBSTRING(CAST(Stage1.x AS VARCHAR(3641144)), 1, 1) = '[' THEN" in sql, sql
        assert "ELSE (CAST(Stage1.x AS VARCHAR(3641144)) || " in sql, sql


class TestTypeOfStageRelationship:
    """`type(r)` after `WITH r` read the stage's qualifiers column (`Stage1.r`),
    so it returned the relationship's properties instead of its type."""

    @pytest.mark.parametrize(
        "q,col",
        [
            ("MATCH (a)-[r]->(b) WITH r RETURN type(r)", "__edge_r_p"),
            ("MATCH (a)-[r]->(b) WITH r AS x RETURN type(x)", "__edge_x_p"),
        ],
    )
    def test_type_reads_stage_type_column(self, q, col):
        sql = _sql(q)
        final = sql[sql.rindex("\nSELECT ") :]
        assert f"Stage1.{col} AS type_" in final, final


class TestWithRenameThenWhere:
    """`WITH a AS first WHERE first.name = 'x'` raised "Undefined variable":
    the WITH WHERE is evaluated against the incoming row, where only `a` exists."""

    @pytest.mark.parametrize("alias", ["x", "first"])
    def test_renamed_node_property_in_where(self, alias):
        sql = _sql(f"MATCH (a) WITH a AS {alias} WHERE {alias}.name = 'x' RETURN {alias}")
        s1 = sql[: sql.index("\n)")]
        assert "rdf_props" in s1 and "WHERE" in s1, s1

    def test_swapped_names(self):
        sql = _sql("MATCH (a:A), (b:B) WITH a AS b, b AS a WHERE b.name = 'x' RETURN a, b")
        assert "Undefined" not in sql


class TestUnwindParamMergeThenReturn:
    """`UNWIND $props AS prop MERGE (p {login: prop.login}) SET … RETURN p` kept each
    element's MERGE lookup in FROM, so element 2's SET and the RETURN cross-joined
    element 1's node, and the RETURN still unwound the list (Unwind1 [14])."""

    Q = (
        "UNWIND $props AS prop MERGE (p:Person {login: prop.login}) "
        "SET p.name = prop.name RETURN p.name, p.login"
    )
    P = {"props": [{"login": "login1", "name": "name1"}, {"login": "login2", "name": "name2"}]}

    def _t(self):
        return _stmts(translate_to_sql(parse_query(self.Q), self.P))

    def test_each_element_set_reads_only_its_node(self):
        stmts = self._t()
        updates = [(s, p) for s, p in stmts if s.startswith("UPDATE") and "rdf_props SET" in s]
        assert len(updates) == 2
        for s, _ in updates:
            assert "CROSS JOIN" not in s, s
        # each reads its element's node through the capture of its ids (with their graphs), taken ahead of it
        captures = {s.split("\n", 1)[0].split()[1]: (s, p) for s, p in stmts if s.startswith("__capture_ids__ ")}
        key = re.search(r"__IDS_(\w+?)__", updates[1][0]).group(1)
        cap_sql, cap_params = captures[key]
        assert "CROSS JOIN" not in cap_sql, cap_sql
        assert "login2" in cap_params and "login1" not in cap_params

    def test_return_reads_each_merged_node_once(self):
        final, params = self._t()[-1]
        assert final.startswith("SELECT"), final
        assert "JSON_TABLE" not in final and "CROSS JOIN" not in final, final
        assert final.count(".node_id IN (SELECT") == 2, final
        assert "login1" in params and "login2" in params

    def test_created_relationship_is_not_looked_up_as_a_node(self):
        # the per-element lookup is for MERGEd nodes; a CREATEd relationship is
        # returned from rdf_edges by its (s, p, o) (Create6 [10]-[14])
        q = "UNWIND [42, 42] AS x CREATE ()-[r:R {num: x}]->() RETURN r.num AS num"
        final, _ = _stmts(translate_to_sql(parse_query(q), {}))[-1]
        assert "rdf_edges" in final.partition("\nWHERE")[0], final
        assert ".node_id IN (SELECT" not in final, final


class TestOptionalMatchWhereNewVariableIsNull:
    """`OPTIONAL MATCH (a)-[r*]-(b) WHERE r IS NULL` can never match: a matched r is
    never null, so every row gets the null extension. The WHERE forced the LEFT JOIN
    form, whose correlated CY_VLP_PATHS fails on IRIS (-149/-400), so the query
    returned nothing (Match9 [8]). With the optional variables unread afterwards,
    the pattern is dropped."""

    Q = (
        "MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) "
        "WHERE r IS NULL AND a <> b RETURN b"
    )

    def test_pattern_dropped(self):
        sql = _sql(self.Q)
        assert "CY_VLP_PATHS" not in sql and "rdf_edges" not in sql, sql
        assert sql.count("rdf_labels l") == 2, sql

    @pytest.mark.parametrize(
        "q",
        [
            # r is read afterwards: it must come out as null, so keep the pattern
            "MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) WHERE r IS NULL RETURN b, r",
            "MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) WHERE r IS NULL "
            "WITH b, r RETURN b",
            # the null test is on a bound variable, not the pattern's new one
            "MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) WHERE a IS NULL RETURN b",
            # a disjunct can still hold
            "MATCH (a:A), (b:B) OPTIONAL MATCH (a)-[r*]-(b) WHERE r IS NULL OR a <> b RETURN b",
        ],
    )
    def test_pattern_kept(self, q):
        assert "CY_VLP_PATHS" in _sql(q)


_L12_Q1 = (
    "MATCH (a:Label1) WITH collect(a) AS nodes "
    "WITH nodes, [x IN nodes | x.name] AS oldNames "
    "UNWIND nodes AS n SET n.name = 'newName' RETURN n.name, oldNames"
)


class TestValuesProjectedBeforeSetStayPreSet:
    """A WITH value computed before a SET (`[x IN nodes | x.name] AS oldNames`) was
    recomputed by the RETURN after the UPDATE ran, so it showed the new value
    (List12 [1]/[2]). The translator asks the executor to capture the stage's
    computed columns before any DML; the RETURN reads them from that capture."""

    def test_translator_emits_snapshot_of_computed_columns(self):
        stmts = _stmts(translate_to_sql(parse_query(_L12_Q1), {}))
        first, first_params = stmts[0]
        assert first.startswith("__snapshot_stage__ "), first
        spec = json.loads(first.split("\n", 1)[0][len("__snapshot_stage__ ") :])
        assert spec == {"stage": "Stage2", "cols": ["oldNames"]}
        # each captured column again through CY_TYPED, decoded by the executor (4.6.0 R285)
        assert first.split("\n", 1)[1].rstrip().endswith(
            "SELECT Stage2.*, Graph_KG.CY_TYPED(Stage2.oldNames) AS __typed_oldNames FROM Stage2")
        assert first_params == ["Label1"]
        final = stmts[-1][0]
        assert "Stage2__live AS (" in final and "Stage2 AS (__SNAPSHOT__)" in final, final
        # The DML statements still read the live stage.
        for s, _ in stmts[1:-1]:
            assert "__SNAPSHOT__" not in s

    @pytest.mark.parametrize(
        "q",
        [
            # nothing computed: every stage column is a variable
            "MATCH (a) WITH a SET a.name = 'x' RETURN a.name",
            # no update after the WITH
            "MATCH (a) WITH a, a.name AS old RETURN old",
        ],
    )
    def test_no_snapshot_when_not_needed(self, q):
        t = translate_to_sql(parse_query(q), {})
        sqls = t.sql if isinstance(t.sql, list) else [t.sql]
        assert not any(s.startswith("__snapshot_stage__") for s in sqls)
        assert not any("__SNAPSHOT__" in s for s in sqls)

    def test_snapshot_sql_single_row_cross_joins(self):
        from iris_vector_graph.stores.iris_sql_store import _stage_snapshot_sql

        sql = _stage_snapshot_sql(
            "Stage2", ["oldNames"], ["nodes", "oldNames"], [('[{"_id":"n1"}]', '["o\'k"]')]
        )
        assert sql.startswith('SELECT l."nodes" AS "nodes", s."oldNames" AS "oldNames"')
        assert "FROM Stage2__live l CROSS JOIN JSON_TABLE(" in sql
        assert "o''k" in sql  # quote doubled inside the SQL literal
        assert "WHERE" not in sql

    def test_snapshot_sql_joins_on_scalar_key_columns(self):
        from iris_vector_graph.stores.iris_sql_store import _stage_snapshot_sql

        sql = _stage_snapshot_sql("Stage1", ["old"], ["a", "old"], [("n1", "x"), ("n2", "y")])
        assert 'WHERE l."a" = s."a"' in sql, sql

    @pytest.mark.parametrize(
        "rows",
        [
            [('[{"_id":"n1"}]', "x"), ('[{"_id":"n2"}]', "y")],  # only JSON keys
            [("n1", "x"), ("n1", "y")],  # duplicate key
        ],
    )
    def test_snapshot_sql_falls_back_to_live_when_rows_cannot_align(self, rows):
        from iris_vector_graph.stores.iris_sql_store import _stage_snapshot_sql

        assert _stage_snapshot_sql("Stage1", ["old"], ["a", "old"], rows) == (
            "SELECT * FROM Stage1__live"
        )

    def test_snapshot_sql_keeps_node_values_live(self):
        from iris_vector_graph.stores.iris_sql_store import _stage_snapshot_sql

        # `collect(a) AS ns`: node JSON must show the post-SET properties.
        assert _stage_snapshot_sql(
            "Stage1", ["ns"], ["ns"], [('[{"_id":"n1","_props":[]}]',)]
        ) == ("SELECT * FROM Stage1__live")

    def test_executor_runs_snapshot_first_and_fills_placeholder(self):
        from unittest.mock import MagicMock

        from iris_vector_graph.stores.iris_sql_store import IRISGraphStore

        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value = cur
        cur.description = [("nodes",), ("oldNames",)]
        cur.fetchall.return_value = [('[{"_id":"n1"}]', '["original"]')]
        store = IRISGraphStore(conn)
        store.execute_transaction(
            [
                '__snapshot_stage__ {"stage": "Stage2", "cols": ["oldNames"]}\n'
                "WITH Stage2 AS (SELECT 1) SELECT * FROM Stage2",
                "UPDATE rdf_props SET val = ?",
                "WITH Stage2__live AS (SELECT 1), Stage2 AS (__SNAPSHOT__) SELECT * FROM Stage2",
            ],
            [["p"], ["v"], []],
        )
        calls = [c.args for c in cur.execute.call_args_list]
        sqls = [c[0] for c in calls]
        snap_i = sqls.index("WITH Stage2 AS (SELECT 1) SELECT * FROM Stage2")
        assert snap_i < sqls.index("UPDATE rdf_props SET val = ?")
        assert calls[snap_i][1] == ["p"]
        assert sqls[-1] == "COMMIT"  # 4.6.4: IVG's own transaction (_write_txn)
        final = sqls[-2]
        assert "__SNAPSHOT__" not in final and "JSON_TABLE(" in final, final
        assert "original" in final


class TestMixedListRelElementPropertyNested:
    """Graph6 [8]: Graph_KG.JSON_VALUE does not follow a dotted path ('$.props.k' is
    NULL), so a relationship element's property is read as JSON_VALUE of the
    '$.props' object."""

    def test_rel_element_property_reads_props_object_then_key(self):
        sql = translate_to_sql(
            parse_query("MATCH ()-[r]->() WITH [123, r] AS list RETURN (list[1]).existing")
        ).sql
        tail = sql.rsplit("SELECT CASE", 1)[-1]
        assert "'$.props.existing'" not in tail
        assert re.search(
            r"Graph_KG\.JSON_VALUE\(Graph_KG\.JSON_VALUE\(.*?, '\$\.props'\), '\$\.existing'\)",
            tail,
        ), tail


def _sql_list(t):
    return t.sql if isinstance(t.sql, list) else [t.sql]


def _flat_params(t):
    return [v for ps in t.parameters for v in (ps or [])]


class TestMergeAfterWithRunsPerRow:
    """Merge1 [9], Merge9 [4]: a MERGE whose properties come from a WITH stage.

    The static MERGE made one node id for every row and bound the stage variable
    itself (the string "Variable(name='p')") into the existence probe, so the
    probe never matched and the RETURN found nothing. MERGE runs once per row and
    reads its own writes, so the rows are read first and the MERGE is run per row
    with the row's values bound as literals.
    """

    MERGE1_9 = (
        "MATCH (foo) WITH foo.x AS x, foo.y AS y "
        "MERGE (:N {x: x, y: y + 1}) MERGE (:N {x: x, y: y}) MERGE (:N {x: x + 1, y: y}) "
        "RETURN x, y"
    )
    MERGE9_4 = (
        "UNWIND [42] AS props WITH props WHERE props > 32 WITH DISTINCT props AS p "
        "MERGE (a:A {num: p}) RETURN a.num AS prop"
    )

    def test_rows_are_read_by_a_select_of_the_with_aliases(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        plan = plan_row_merge(parse_query(self.MERGE1_9), {})
        assert plan is not None and plan.row_vars == ["x", "y"]
        t = translate_to_sql(plan.prefix, {})
        assert not t.is_transactional
        assert "INSERT" not in " ".join(_sql_list(t))

    def test_each_row_merges_with_its_values_bound(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        plan = plan_row_merge(parse_query(self.MERGE1_9), {})
        t = translate_to_sql(plan.bind({"x": 0, "y": 2}), {})
        params = [str(v) for v in _flat_params(t)]
        assert not any("Variable(" in v for v in params), params
        assert "3" in params  # y + 1 folded
        assert "1" in params  # x + 1 folded
        assert _sql_list(t)[-1].lstrip().upper().startswith("SELECT")

    def test_distinct_stage_after_a_filtered_stage(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        plan = plan_row_merge(parse_query(self.MERGE9_4), {})
        assert plan is not None and plan.row_vars == ["p"]
        prefix_sql = " ".join(_sql_list(translate_to_sql(plan.prefix, {})))
        assert "DISTINCT" in prefix_sql and "> 32" in prefix_sql
        params = [str(v) for v in _flat_params(translate_to_sql(plan.bind({"p": 42}), {}))]
        assert "42" in params
        assert not any("Variable(" in v for v in params), params

    @pytest.mark.parametrize(
        "q",
        [
            "UNWIND [1, 2] AS x MERGE (n {id: x}) RETURN count(*)",
            "MATCH (n) WITH n MERGE (m:M) RETURN m",
            "MATCH (n) WITH n.x AS x MERGE (m:M {x: x}) RETURN count(*)",
            "MATCH (n) WITH n, n.x AS x MERGE (m:M {x: x}) RETURN n",
            "MERGE (m:M {x: 1}) RETURN m",
        ],
    )
    def test_other_shapes_keep_the_static_translation(self, q):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        assert plan_row_merge(parse_query(q), {}) is None


class TestMergeAfterDeleteRunsPerRow:
    """Merge1 [14]: `MATCH (a:A) DELETE a MERGE (a2:A) RETURN a2.num`.

    With a DELETE the final SELECT runs before the DML, so it found the A nodes the
    DELETE was about to remove and returned their properties. The DELETE runs
    first, reporting how many rows it matched, then the MERGE once per row: the
    first creates the node and the second finds it.
    """

    Q = "MATCH (a:A) DELETE a MERGE (a2:A) RETURN a2.num"

    def test_prefix_deletes_and_counts_the_rows(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        plan = plan_row_merge(parse_query(self.Q), {})
        assert plan is not None and plan.row_vars == []
        sqls = _sql_list(translate_to_sql(plan.prefix, {}))
        assert any(re.match(r"DELETE FROM (?:\w+\.)?nodes\b", s) for s in sqls), sqls
        assert "COUNT(*)" in sqls[-1].upper()

    def test_merge_no_longer_joins_the_deleted_match(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        plan = plan_row_merge(parse_query(self.Q), {})
        final = _sql_list(translate_to_sql(plan.bind({}), {}))[-1]
        assert "CROSS JOIN" not in final and "n0" in final

    def test_aggregating_return_keeps_the_static_translation(self):
        from iris_vector_graph.cypher.merge_rows import plan_row_merge

        q = "MATCH (a:A) DELETE a MERGE (a2:A) RETURN count(*)"
        assert plan_row_merge(parse_query(q), {}) is None


class TestNestedLiteralUnwindCreate:
    """Merge1 [9] setup: `UNWIND [0, 1, 2] AS x UNWIND [0, 1, 2] AS y CREATE ({x: x, y: y})`.

    Only the first UNWIND of a part was unrolled; the second was skipped, so `y`
    was undefined and the setup made no nodes. Consecutive literal-list UNWINDs
    unroll over their cartesian product.
    """

    def test_every_pair_gets_its_own_node(self):
        t = tr("UNWIND [0, 1] AS x UNWIND [0, 1, 2] AS y CREATE ({x: x, y: y})")
        sqls = _sql_list(t)
        node_inserts = [s for s in sqls if re.match(r"INSERT INTO (?:\w+\.)?nodes\b", s)]
        assert len(node_inserts) == 6
        pairs = []
        for s, p in zip(sqls, t.parameters):
            is_prop = re.match(r"INSERT INTO (?:\w+\.)?rdf_props\b", s)
            if is_prop and p[1] == "x":
                pairs.append([p[2]])
            elif is_prop and p[1] == "y":
                pairs[-1].append(p[2])
        assert sorted(tuple(x) for x in pairs) == [(a, b) for a in (0, 1) for b in (0, 1, 2)]

    def test_return_after_nested_unwind_create_keeps_both_variables(self):
        t = tr("UNWIND [0, 1] AS x UNWIND [5] AS y CREATE ({x: x, y: y}) RETURN x, y")
        final = _sql_list(t)[-1]
        assert final.lstrip().upper().startswith("SELECT"), final


class TestTheBfsRoutesKeepOnlyWhatTheyAnswer:
    """A start pinned by id goes to the engine's BFS routes only for a RETURN those routes answer as written.

    They answer from BFS rather than the statement: an aliased target property came back as raw (id, hops, pred) rows,
    a WITH stage over the hop too, and ORDER BY is not applied. Those shapes expand in SQL (CY_VLP_ENDS/PATHS).
    """

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN count(DISTINCT m) AS c",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN DISTINCT m.name",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN DISTINCT m",
        ],
    )
    def test_kept(self, q):
        assert translate_to_sql(parse_query(q), {"x": "a"}).var_length_paths, q

    @pytest.mark.parametrize(
        "q",
        [
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN DISTINCT m.name AS n",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN DISTINCT m.name ORDER BY m.name",
            "MATCH (s {id: $x})-[*1..2]->(m) WITH m.kind AS k, count(DISTINCT m) AS c RETURN k, c",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN count(*) AS c",
            # each far end once: a row per path (no DISTINCT) is SQL's, and the start is not the far end (4.6.0 #80)
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN m",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN m.node_id",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN count(DISTINCT s)",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN DISTINCT s.node_id",
            "MATCH (s {id: $x})-[*1..2]->(m) RETURN count(DISTINCT m.name)",
            # a named path: the path route listed a far end once per length (4.6.0 R308)
            "MATCH p = (s {id: $x})-[*1..2]->(m) RETURN m.name, length(p) AS d",
        ],
    )
    def test_expanded_in_sql(self, q):
        assert not translate_to_sql(parse_query(q), {"x": "a"}).var_length_paths, q
