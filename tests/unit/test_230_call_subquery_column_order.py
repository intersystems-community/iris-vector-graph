"""`RETURN` column order across a correlated `CALL { ... }` subquery (4.8.0).

A correlated `CALL { ... }` whose body returns one aggregate is a scalar subquery. It used to be appended to the SELECT
list while the CALL clause was translated, before the outer RETURN was looked at, so its column came first whatever
position the RETURN gave it (and it came at all when the RETURN did not name it). The subquery is now an expression the
variable stands for, so each RETURN item takes its own place, and a WITH or WHERE can read it.
"""

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

CORRELATED_DEGREE = (
    "MATCH (p:Protein) "
    "CALL { WITH p MATCH (p)-[:INTERACTS_WITH]->(r) RETURN count(r) AS deg } "
    "RETURN p.node_id, deg"
)


def _select_list(sql):
    """The SELECT list of the outermost statement, as one string.

    The scalar subquery contains its own `FROM`, so the split is on the *last*
    top-level `FROM`, found by tracking parenthesis depth.
    """
    depth = 0
    for i, ch in enumerate(sql):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and sql[i : i + 6].upper() == "\nFROM ":
            return sql[len("SELECT ") : i]
    raise AssertionError(f"no top-level FROM in:\n{sql}")


def test_the_subquery_column_is_projected_where_the_return_puts_it():
    result = translate_to_sql(parse_query(CORRELATED_DEGREE), {})
    select_list = _select_list(result.sql)
    assert select_list.index(" AS p_node_id") < select_list.index(" AS deg"), select_list


def test_the_subquery_column_comes_first_when_the_return_says_so():
    q = CORRELATED_DEGREE.replace("RETURN p.node_id, deg", "RETURN deg, p.node_id")
    select_list = _select_list(translate_to_sql(parse_query(q), {}).sql)
    assert select_list.index(" AS deg") < select_list.index(" AS p_node_id"), select_list


def test_both_columns_are_present_and_named_from_the_return_clause():
    result = translate_to_sql(parse_query(CORRELATED_DEGREE), {})
    assert " AS deg" in result.sql
    assert " AS p_node_id" in result.sql
    assert result.column_name_map.get("p_node_id") == "p.node_id", result.column_name_map


def test_a_return_that_does_not_name_the_subquery_column_does_not_project_it():
    q = CORRELATED_DEGREE.replace("RETURN p.node_id, deg", "RETURN p.node_id")
    select_list = _select_list(translate_to_sql(parse_query(q), {}).sql)
    assert " AS deg" not in select_list and "COUNT" not in select_list, select_list


def test_the_scalar_subquery_has_no_parameter_of_its_own_to_misplace():
    """The subquery's constants are written into it, so the expression can stand wherever the variable is read
    (a SELECT item, a WHERE, a WITH) without a bound value drifting out of its place."""
    result = translate_to_sql(parse_query(CORRELATED_DEGREE), {})
    flat = [v for group in result.parameters for v in (group if isinstance(group, list) else [group])]
    assert flat == ["Protein"], result.parameters
    assert "'INTERACTS_WITH'" in result.sql
