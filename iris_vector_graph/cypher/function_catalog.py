"""The Cypher function names IVG accepts, each with its decision (4.8.0).

A name the translator lets through is one of two things: a function IVG implements, with a signature, one example and the
exact answer the example returned when it ran (the doc, `docs/CYPHER_FUNCTIONS.md`, is written from this table), or a
name it refuses by name with `UnsupportedFunction`, with the reason. `tests/unit/test_480_function_catalog.py` derives
the accepted names from the translator and fails when one has no entry here or an entry here is not accepted, and when
the doc and this table differ; `tests/e2e/test_480_function_catalog_e2e.py` runs every example on both routes.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

#: The graph the examples read (`FIXTURE_SETUP`), and the graph for the two vector functions (`VECTOR_SETUP`).
FIXTURE_SETUP = (
    "CREATE (a:FnPerson {id: 'fn:ada', name: 'Ada', born: 1815})"
    "-[:FN_KNOWS {since: 1840}]->(b:FnPerson {id: 'fn:bob', name: 'Bob', born: 1816})"
)

#: Names the translator accepts that no SQL function of IRIS or of IVG is behind, and that no Cypher manual gives a
#: meaning IVG could build from the SQL functions it has. Each is a named error at translation: never a call to SQL, whose
#: error (SQLCODE -359) or answer is not the Cypher function's. The text names the function and says it is not supported.
REFUSED = {
    "tolist": "not a function of the Cypher manuals (an APOC procedure's name); there is no meaning to give it",
    "valuetype": (
        "its answer is a type name with a nullability suffix (`INTEGER NOT NULL`, `STRING`) the static type of the "
        "expression decides, which IVG, typing the values a row holds, does not track"
    ),
    "point": "IVG has no spatial values: a point is neither stored nor compared",
    "distance": "a spatial function (`point.distance`): IVG has no spatial values",
    "normalize": "Unicode normalization has no SQL function in IRIS to build it from",
    "values": "not a function of the Cypher manuals; its map form has no meaning to give it",
}


def refusal_message(name: str) -> str:
    """The error text for a refused name: it names the function and says it is not supported."""
    return f"UnsupportedFunction: {name}() is not supported by IVG: {REFUSED[name]}"




class Fn(NamedTuple):
    """An implemented function: the name as the dispatch spells it (lower case), its signature, one example, the answer
    the example returned (a Python value, as `execute_cypher(...).rows[0][0]` holds it), a query that shows its null
    behaviour (its answer is None) or None when no null input applies, and a note."""

    name: str
    signature: str
    example: str
    answer: object
    null_example: Optional[str]
    note: str


#: The vectors the two vector functions' examples read: graph name -> [(node id, vector)], each a `FnVec` node stored with
#: `engine.create_node(id, labels=["FnVec"], graph=graph)` and `engine.store_embedding(id, vector, graph=graph)`.
FIXTURE_VECTORS = {"fn470vec": [("fnv:p", [1.0, 0.0, 0.0]), ("fnv:q", [1.0, 1.0, 0.0])]}

#: (section title, the names in it), in the order the doc lists them.
SECTIONS = (
    ('Numeric', ('abs', 'ceil', 'floor', 'round', 'sign', 'sqrt', 'exp', 'log', 'log10', 'e', 'pi', 'sin', 'cos', 'tan', 'cot', 'asin', 'acos', 'atan', 'atan2', 'degrees', 'radians', 'haversin', 'isnan', 'isinfinite', 'rand')),
    ('Strings', ('tolower', 'lower', 'toupper', 'upper', 'trim', 'ltrim', 'rtrim', 'btrim', 'left', 'right', 'substring', 'replace', 'split', 'reverse', 'char_length', 'character_length', 'size', 'length')),
    ('Conversion', ('tostring', 'tostringornull', 'tointeger', 'tointegerornull', 'tofloat', 'tofloatornull', 'toboolean', 'tobooleanornull', 'tointegerlist', 'tofloatlist', 'tobooleanlist', 'tostringlist')),
    ('Lists', ('head', 'last', 'tail', 'range', 'keys', 'reduce', 'filter', 'extract')),
    ('Graph elements and paths', ('labels', 'properties', 'type', 'id', 'elementid', 'startnode', 'endnode', 'nodes', 'relationships', 'shortestpath', 'allshortestpaths', 'exists')),
    ('Null handling and predicates', ('coalesce', 'nullif', 'isempty', 'all', 'any', 'none', 'single')),
    ('Temporal', ('timestamp', 'randomuuid', 'date', 'datetime', 'localdatetime', 'time', 'localtime', 'duration', 'duration.between', 'duration.indays', 'duration.inmonths', 'duration.inseconds', 'date.truncate', 'datetime.truncate', 'localdatetime.truncate', 'time.truncate', 'localtime.truncate', 'datetime.fromepoch', 'datetime.fromepochmillis', 'date.statement', 'date.transaction', 'date.realtime', 'datetime.statement', 'datetime.transaction', 'datetime.realtime', 'localdatetime.statement', 'localdatetime.transaction', 'localdatetime.realtime', 'time.statement', 'time.transaction', 'time.realtime', 'localtime.statement', 'localtime.transaction', 'localtime.realtime')),
    ('Aggregates', ('count', 'sum', 'avg', 'min', 'max', 'collect', 'stdev', 'stdevs', 'stdevp', 'percentilecont', 'percentiledisc', 'approx_count_distinct')),
    ('Vectors', ('vector_similarity', 'vector_distance', 'ivg.vector_similarity', 'ivg.vector_distance')),
)

_ROWS = (
    ('abs', 'abs(x)', 'RETURN abs(-3) AS r', 3, 'RETURN abs(null) AS r', ''),
    ('ceil', 'ceil(x)', 'RETURN ceil(1.2) AS r', 2.0, 'RETURN ceil(null) AS r', ''),
    ('floor', 'floor(x)', 'RETURN floor(1.8) AS r', 1.0, 'RETURN floor(null) AS r', ''),
    ('round', 'round(x [, precision [, mode]])', 'RETURN round(3.14159, 2) AS r', 3.14, 'RETURN round(null) AS r', 'Rounds half away from zero by default; the third argument is one of the modes `UP`, `DOWN`, `CEILING`, `FLOOR`, `HALF_UP`, `HALF_DOWN`, `HALF_EVEN`.'),
    ('sign', 'sign(x)', 'RETURN sign(-4) AS r', -1, 'RETURN sign(null) AS r', ''),
    ('sqrt', 'sqrt(x)', 'RETURN sqrt(16) AS r', 4.0, 'RETURN sqrt(null) AS r', ''),
    ('exp', 'exp(x)', 'RETURN exp(0) AS r', 1.0, 'RETURN exp(null) AS r', ''),
    ('log', 'log(x)', 'RETURN log(1) AS r', 0.0, 'RETURN log(null) AS r', ''),
    ('log10', 'log10(x)', 'RETURN log10(100) AS r', 2.0, 'RETURN log10(null) AS r', ''),
    ('e', 'e()', 'RETURN e() AS r', 2.718281828459045, None, "Euler's number, with no argument."),
    ('pi', 'pi()', 'RETURN pi() AS r', 3.141592653589793, None, ''),
    ('sin', 'sin(x)', 'RETURN sin(0) AS r', 0.0, 'RETURN sin(null) AS r', ''),
    ('cos', 'cos(x)', 'RETURN cos(0) AS r', 1.0, 'RETURN cos(null) AS r', ''),
    ('tan', 'tan(x)', 'RETURN tan(0) AS r', 0.0, 'RETURN tan(null) AS r', ''),
    ('cot', 'cot(x)', 'RETURN round(cot(1), 6) AS r', 0.642093, 'RETURN cot(null) AS r', ''),
    ('asin', 'asin(x)', 'RETURN asin(1) AS r', 1.5707963267948966, 'RETURN asin(null) AS r', ''),
    ('acos', 'acos(x)', 'RETURN acos(1) AS r', 0.0, 'RETURN acos(null) AS r', ''),
    ('atan', 'atan(x)', 'RETURN atan(0) AS r', 0.0, 'RETURN atan(null) AS r', ''),
    ('atan2', 'atan2(y, x)', 'RETURN atan2(0, 1) AS r', 0.0, 'RETURN atan2(null, 1) AS r', ''),
    ('degrees', 'degrees(x)', 'RETURN degrees(pi()) AS r', 180.0, 'RETURN degrees(null) AS r', ''),
    ('radians', 'radians(x)', 'RETURN round(radians(180), 6) AS r', 3.141593, 'RETURN radians(null) AS r', ''),
    ('haversin', 'haversin(x)', 'RETURN haversin(0) AS r', 0.0, 'RETURN haversin(null) AS r', ''),
    ('isnan', 'isNaN(x)', 'RETURN isNaN(1.5) AS r', False, 'RETURN isNaN(null) AS r', 'IRIS holds NaN, the one value not equal to itself, so a NaN read from a stored float or a parameter answers true.'),
    ('isinfinite', 'isInfinite(x)', 'RETURN isInfinite(1.5) AS r', False, 'RETURN isInfinite(null) AS r', 'True for a positive or negative infinity.'),
    ('rand', 'rand()', 'RETURN rand() >= 0 AND rand() < 1 AS r', True, None, 'A float from 0 up to, not including, 1; each call is a new value.'),
    ('tolower', 'toLower(s)', "RETURN toLower('ABc') AS r", 'abc', 'RETURN toLower(null) AS r', ''),
    ('lower', 'lower(s)', "RETURN lower('ABc') AS r", 'abc', 'RETURN lower(null) AS r', ''),
    ('toupper', 'toUpper(s)', "RETURN toUpper('abC') AS r", 'ABC', 'RETURN toUpper(null) AS r', ''),
    ('upper', 'upper(s)', "RETURN upper('abC') AS r", 'ABC', 'RETURN upper(null) AS r', ''),
    ('trim', 'trim(s)', "RETURN trim('  ab  ') AS r", 'ab', 'RETURN trim(null) AS r', 'Takes the one string. Trimming a character from both ends is `bTrim(s, char)`.'),
    ('ltrim', 'lTrim(s [, char])', "RETURN lTrim('  ab  ') AS r", 'ab  ', 'RETURN lTrim(null) AS r', 'With a second argument, the character is trimmed from the start: `lTrim(\'xxab\', \'x\')` is `ab`. The character must be one written in the query.'),
    ('rtrim', 'rTrim(s [, char])', "RETURN rTrim('  ab  ') AS r", '  ab', 'RETURN rTrim(null) AS r', 'With a second argument, the character is trimmed from the end: `rTrim(\'abxx\', \'x\')` is `ab`. The character must be one written in the query.'),
    ('btrim', 'bTrim(s [, char])', "RETURN bTrim('  ab  ') AS r", 'ab', 'RETURN bTrim(null) AS r', 'With a second argument, the character is trimmed from both ends: `bTrim(\'xxabxx\', \'x\')` is `ab`. The character must be one written in the query; a longer character set is a named error.'),
    ('left', 'left(s, n)', "RETURN left('hello', 2) AS r", 'he', 'RETURN left(null, 2) AS r', ''),
    ('right', 'right(s, n)', "RETURN right('hello', 2) AS r", 'lo', 'RETURN right(null, 2) AS r', ''),
    ('substring', 'substring(s, start [, length])', "RETURN substring('hello', 1, 3) AS r", 'ell', 'RETURN substring(null, 1) AS r', 'The start is 0-based; without a length the rest of the string is returned.'),
    ('replace', 'replace(s, search, replacement)', "RETURN replace('hello', 'l', 'L') AS r", 'heLLo', "RETURN replace(null, 'l', 'L') AS r", ''),
    ('split', 'split(s, delimiter)', "RETURN split('a,b,c', ',') AS r", ['a', 'b', 'c'], "RETURN split(null, ',') AS r", 'The delimiter is one string.'),
    ('reverse', 'reverse(s_or_list)', "RETURN reverse('abc') AS r", 'cba', 'RETURN reverse(null) AS r', 'Reverses a string, or a list written in the query.'),
    ('char_length', 'char_length(s)', "RETURN char_length('hello') AS r", 5, 'RETURN char_length(null) AS r', ''),
    ('character_length', 'character_length(s)', "RETURN character_length('hello') AS r", 5, 'RETURN character_length(null) AS r', ''),
    ('size', 'size(s_or_list)', 'RETURN size([1, 2, 3]) AS r', 3, 'RETURN size(null) AS r', 'The characters of a string, or the elements of a list. A number, a boolean or a map is a type error.'),
    ('length', 'length(s_or_path)', "RETURN length('hello') AS r", 5, 'RETURN length(null) AS r', "IVG also takes a string here (openCypher's `length` takes a path: `length(p)` is the number of relationships of a path `p`)."),
    ('tostring', 'toString(x)', 'RETURN toString(12) AS r', '12', 'RETURN toString(null) AS r', 'A number, boolean, string or temporal value as text.'),
    ('tostringornull', 'toStringOrNull(x)', 'RETURN toStringOrNull(12) AS r', '12', 'RETURN toStringOrNull(null) AS r', "The same function as `toString`: a value that cannot be converted is null. `toStringOrNull` is spelled out for code that uses the manual's name."),
    ('tointeger', 'toInteger(x)', "RETURN toInteger('42') AS r", 42, 'RETURN toInteger(null) AS r', 'A float is cut toward zero; a string that is a number is parsed; any other value is null.'),
    ('tointegerornull', 'toIntegerOrNull(x)', "RETURN toIntegerOrNull('4x') AS r", None, 'RETURN toIntegerOrNull(null) AS r', 'The same function as `toInteger`, which answers null for a value it cannot convert.'),
    ('tofloat', 'toFloat(x)', "RETURN toFloat('2.5') AS r", 2.5, 'RETURN toFloat(null) AS r', 'A number or a string that is a number.'),
    ('tofloatornull', 'toFloatOrNull(x)', "RETURN toFloatOrNull('x') AS r", None, 'RETURN toFloatOrNull(null) AS r', 'The same function as `toFloat`.'),
    ('toboolean', 'toBoolean(x)', "RETURN toBoolean('true') AS r", True, 'RETURN toBoolean(null) AS r', "Converts a boolean and the strings 'true' and 'false' in any case; any other string is null."),
    ('tobooleanornull', 'toBooleanOrNull(x)', "RETURN toBooleanOrNull('maybe') AS r", None, 'RETURN toBooleanOrNull(null) AS r', 'The same function as `toBoolean`.'),
    ('tointegerlist', 'toIntegerList(list)', "RETURN toIntegerList(['1', 'x', null, 2.7]) AS r", [1, None, None, 2], 'RETURN toIntegerList(null) AS r', "Converts each element as `toInteger` does (an element that does not convert is null). The list must be written in the query or be a parameter's list; a list read from a row (a property, `collect(...)`) is refused by name."),
    ('tofloatlist', 'toFloatList(list)', "RETURN toFloatList(['1.5', 'x', 2]) AS r", [1.5, None, 2.0], 'RETURN toFloatList(null) AS r', "Converts each element as `toFloat` does. The list must be written in the query or be a parameter's list."),
    ('tobooleanlist', 'toBooleanList(list)', "RETURN toBooleanList(['true', 'x', null]) AS r", [True, None, None], 'RETURN toBooleanList(null) AS r', "Converts each element as `toBoolean` does. The list must be written in the query or be a parameter's list."),
    ('tostringlist', 'toStringList(list)', 'RETURN toStringList([1, null, true, 2.5]) AS r', ['1', None, 'true', '2.5'], 'RETURN toStringList(null) AS r', "Converts each element as `toString` does; a list or map element is null. The list must be written in the query or be a parameter's list."),
    ('head', 'head(list)', 'RETURN head([1, 2, 3]) AS r', 1, 'RETURN head(null) AS r', 'The first element, or null for an empty list.'),
    ('last', 'last(list)', 'RETURN last([1, 2, 3]) AS r', 3, 'RETURN last(null) AS r', 'The last element, or null for an empty list.'),
    ('tail', 'tail(list)', 'RETURN tail([1, 2, 3]) AS r', [2, 3], 'RETURN tail(null) AS r', 'All but the first element.'),
    ('range', 'range(start, end [, step])', 'RETURN range(0, 10, 5) AS r', [0, 5, 10], None, 'Both ends are included; the step defaults to 1 and may be negative.'),
    ('keys', 'keys(node_or_rel_or_map)', "MATCH (a:FnPerson {name: 'Ada'}) RETURN keys(a) AS r", ['id', 'name', 'born'], 'RETURN keys(null) AS r', "A node's property names in the order they were stored. IVG keeps a node's `id` as a property, so it is listed."),
    ('reduce', 'reduce(acc = init, x IN list | expression)', 'RETURN reduce(s = 0, x IN [1, 2, 3] | s + x) AS r', 6, 'RETURN reduce(s = 0, x IN null | s + x) AS r', 'The accumulator starts at the initial value and is replaced by the expression for each element; a null list is null.'),
    ('filter', 'filter(x IN list WHERE predicate)', 'RETURN filter(x IN [1, 2, 3] WHERE x > 1) AS r', [2, 3], None, 'The elements for which the predicate is true (the legacy form of a list comprehension with `WHERE`).'),
    ('extract', 'extract(x IN list | expression)', 'RETURN extract(x IN [1, 2, 3] | x * 2) AS r', [2, 4, 6], None, 'The expression for each element (the legacy form of a list comprehension).'),
    ('labels', 'labels(node)', "MATCH (a:FnPerson {name: 'Ada'}) RETURN labels(a) AS r", ['FnPerson'], 'RETURN labels(null) AS r', "The node's labels as a list."),
    ('properties', 'properties(node_or_rel_or_map)', "MATCH (a:FnPerson {name: 'Ada'})-[r:FN_KNOWS]->() RETURN properties(r) AS r", {'since': 1840}, 'RETURN properties(null) AS r', 'A map of the properties of a node, a relationship or a map.'),
    ('type', 'type(rel)', 'MATCH ()-[r:FN_KNOWS]->() RETURN type(r) AS r', 'FN_KNOWS', None, "The relationship's type name."),
    ('id', 'id(x)', "MATCH (a:FnPerson {name: 'Ada'}) RETURN id(a) AS r", 'fn:ada', 'RETURN id(null) AS r', "A node's id is the text its `id` property or `create_node` gave it, not an integer; for a relationship it is the relationship's identifier."),
    ('elementid', 'elementId(x)', "MATCH (a:FnPerson {name: 'Ada'}) RETURN elementId(a) AS r", 'fn:ada', 'RETURN elementId(null) AS r', 'The same text as `id` for a node.'),
    ('startnode', 'startNode(rel)', 'MATCH ()-[r:FN_KNOWS]->() RETURN startNode(r) AS r', 'fn:ada', 'RETURN startNode(null) AS r', "IVG answers the start node's id, not a node map."),
    ('endnode', 'endNode(rel)', 'MATCH ()-[r:FN_KNOWS]->() RETURN endNode(r) AS r', 'fn:bob', 'RETURN endNode(null) AS r', "IVG answers the end node's id, not a node map."),
    ('nodes', 'nodes(path)', "MATCH p = (:FnPerson {name: 'Ada'})-[:FN_KNOWS]->() RETURN size(nodes(p)) AS r", 2, 'RETURN nodes(null) AS r', 'The nodes of a path written in the query; `nodes(p)` of anything that is not a path is a named error.'),
    ('relationships', 'relationships(path)', "MATCH p = (:FnPerson {name: 'Ada'})-[:FN_KNOWS]->() RETURN size(relationships(p)) AS r", 1, 'RETURN relationships(null) AS r', 'The relationships of a path; `relationships(x)` of anything that is not a path is a named error.'),
    ('shortestpath', 'shortestPath(pattern)', "MATCH p = shortestPath((:FnPerson {id: 'fn:ada'})-[:FN_KNOWS*..3]->(:FnPerson {id: 'fn:bob'})) RETURN length(p) AS r", 1, None, 'Both end nodes must be bound by `id` in the pattern, as IVG finds the path from a known node to a known node.'),
    ('allshortestpaths', 'allShortestPaths(pattern)', "MATCH p = allShortestPaths((:FnPerson {id: 'fn:ada'})-[:FN_KNOWS*..3]->(:FnPerson {id: 'fn:bob'})) RETURN length(p) AS r", 1, None, 'Both end nodes must be bound by `id` in the pattern.'),
    ('exists', 'exists(n.prop)', "MATCH (a:FnPerson {name: 'Ada'}) RETURN exists(a.born) AS r", True, None, 'True when the property is set on the node or relationship; `exists((a)-[:R]->())` tests a pattern.'),
    ('coalesce', 'coalesce(x, ...)', 'RETURN coalesce(null, 7, 8) AS r', 7, 'RETURN coalesce(null, null) AS r', 'The first argument that is not null, or null when every argument is null.'),
    ('nullif', 'nullIf(a, b)', 'RETURN nullIf(1, 1) AS r', None, 'RETURN nullIf(null, 1) AS r', 'Null when the two values are equal, otherwise the first.'),
    ('isempty', 'isEmpty(x)', 'RETURN isEmpty([]) AS r', True, 'RETURN isEmpty(null) AS r', 'True for an empty list, string or map; null for null.'),
    ('all', 'all(x IN list WHERE predicate)', 'RETURN all(x IN [1, 2, 3] WHERE x > 0) AS r', True, 'RETURN all(x IN null WHERE x > 0) AS r', 'True when the predicate holds for every element (true for an empty list); null for a null list.'),
    ('any', 'any(x IN list WHERE predicate)', 'RETURN any(x IN [1, 2, 3] WHERE x > 2) AS r', True, 'RETURN any(x IN null WHERE x > 2) AS r', 'True when the predicate holds for at least one element; null for a null list.'),
    ('none', 'none(x IN list WHERE predicate)', 'RETURN none(x IN [1, 2, 3] WHERE x > 5) AS r', True, 'RETURN none(x IN null WHERE x > 5) AS r', 'True when the predicate holds for no element; null for a null list.'),
    ('single', 'single(x IN list WHERE predicate)', 'RETURN single(x IN [1, 2, 3] WHERE x > 2) AS r', True, 'RETURN single(x IN null WHERE x > 2) AS r', 'True when the predicate holds for exactly one element; null for a null list.'),
    ('timestamp', 'timestamp()', 'RETURN timestamp() > 1700000000000 AS r', True, None, 'Milliseconds since 1970-01-01 UTC, of the statement.'),
    ('randomuuid', 'randomUUID()', 'RETURN size(randomUUID()) AS r', 36, None, 'A 36-character UUID, a new one for each call.'),
    ('date', 'date([value])', "RETURN date('2020-05-17') AS r", '2020-05-17', 'RETURN date(null) AS r', "Temporal values are ISO 8601 text in IVG. `date()` is today's date; a map (`date({year: 2020, month: 5, day: 17})`) or a string builds one; a number is refused."),
    ('datetime', 'datetime([value])', "RETURN datetime('2020-05-17T12:34:56Z') AS r", '2020-05-17T12:34:56Z', 'RETURN datetime(null) AS r', "ISO 8601 text with a time zone. `datetime()` is the statement's time."),
    ('localdatetime', 'localdatetime([value])', "RETURN localdatetime('2020-05-17T12:34:56') AS r", '2020-05-17T12:34:56', 'RETURN localdatetime(null) AS r', 'ISO 8601 text with no time zone.'),
    ('time', 'time([value])', "RETURN time('12:34:56Z') AS r", '12:34:56Z', 'RETURN time(null) AS r', 'ISO 8601 text with a time zone.'),
    ('localtime', 'localtime([value])', "RETURN localtime('12:34:56') AS r", '12:34:56', 'RETURN localtime(null) AS r', 'ISO 8601 text with no time zone.'),
    ('duration', 'duration(value)', "RETURN duration('P1DT2H') AS r", 'P1DT2H', 'RETURN duration(null) AS r', 'An ISO 8601 duration as text; a map (`duration({days: 1})`) or a string builds one.'),
    ('duration.between', 'duration.between(a, b)', "RETURN duration.between(date('2020-01-01'), date('2020-02-01')) AS r", 'P1M', None, 'The arguments must be temporal values known when the query is translated (a literal, or a `WITH` of one); a property or a parameter is a named error.'),
    ('duration.indays', 'duration.inDays(a, b)', "RETURN duration.inDays(date('2020-01-01'), date('2020-02-01')) AS r", 'P31D', None, 'As `duration.between`, in days.'),
    ('duration.inmonths', 'duration.inMonths(a, b)', "RETURN duration.inMonths(date('2020-01-01'), date('2020-04-01')) AS r", 'P3M', None, 'As `duration.between`, in whole months.'),
    ('duration.inseconds', 'duration.inSeconds(a, b)', "RETURN duration.inSeconds(datetime('2020-01-01T00:00:00Z'), datetime('2020-01-01T01:00:00Z')) AS r", 'PT1H', None, 'As `duration.between`, in seconds.'),
    ('date.truncate', 'date.truncate(unit, value)', "RETURN date.truncate('month', date('2020-05-17')) AS r", '2020-05-01', None, 'The unit and the value must be known when the query is translated; a property or a parameter is a named error.'),
    ('datetime.truncate', 'datetime.truncate(unit, value)', "RETURN datetime.truncate('hour', datetime('2020-05-17T12:34:56Z')) AS r", '2020-05-17T12:00Z', None, 'As `date.truncate`.'),
    ('localdatetime.truncate', 'localdatetime.truncate(unit, value)', "RETURN localdatetime.truncate('day', localdatetime('2020-05-17T12:34:56')) AS r", '2020-05-17T00:00', None, 'As `date.truncate`.'),
    ('time.truncate', 'time.truncate(unit, value)', "RETURN time.truncate('hour', time('12:34:56Z')) AS r", '12:00Z', None, 'As `date.truncate`.'),
    ('localtime.truncate', 'localtime.truncate(unit, value)', "RETURN localtime.truncate('hour', localtime('12:34:56')) AS r", '12:00', None, 'As `date.truncate`.'),
    ('datetime.fromepoch', 'datetime.fromEpoch(seconds, nanoseconds)', 'RETURN datetime.fromEpoch(0, 0) AS r', '1970-01-01T00:00:00Z', None, 'Seconds and nanoseconds since 1970-01-01 UTC.'),
    ('datetime.fromepochmillis', 'datetime.fromEpochMillis(millis)', 'RETURN datetime.fromEpochMillis(86400000) AS r', '1970-01-02T00:00:00Z', None, 'Milliseconds since 1970-01-01 UTC.'),
    ('date.statement', 'date.statement()', 'RETURN date.statement() = date() AS r', True, None, "IVG has one clock, the statement's: `date.statement()` is the same value as `date()`."),
    ('date.transaction', 'date.transaction()', 'RETURN date.transaction() = date() AS r', True, None, "IVG has one clock, the statement's: `date.transaction()` is the same value as `date()`."),
    ('date.realtime', 'date.realtime()', 'RETURN date.realtime() = date() AS r', True, None, "IVG has one clock, the statement's: `date.realtime()` is the same value as `date()`."),
    ('datetime.statement', 'datetime.statement()', 'RETURN datetime.statement() = datetime() AS r', True, None, "IVG has one clock, the statement's: `datetime.statement()` is the same value as `datetime()`."),
    ('datetime.transaction', 'datetime.transaction()', 'RETURN datetime.transaction() = datetime() AS r', True, None, "IVG has one clock, the statement's: `datetime.transaction()` is the same value as `datetime()`."),
    ('datetime.realtime', 'datetime.realtime()', 'RETURN datetime.realtime() = datetime() AS r', True, None, "IVG has one clock, the statement's: `datetime.realtime()` is the same value as `datetime()`."),
    ('localdatetime.statement', 'localdatetime.statement()', 'RETURN localdatetime.statement() = localdatetime() AS r', True, None, "IVG has one clock, the statement's: `localdatetime.statement()` is the same value as `localdatetime()`."),
    ('localdatetime.transaction', 'localdatetime.transaction()', 'RETURN localdatetime.transaction() = localdatetime() AS r', True, None, "IVG has one clock, the statement's: `localdatetime.transaction()` is the same value as `localdatetime()`."),
    ('localdatetime.realtime', 'localdatetime.realtime()', 'RETURN localdatetime.realtime() = localdatetime() AS r', True, None, "IVG has one clock, the statement's: `localdatetime.realtime()` is the same value as `localdatetime()`."),
    ('time.statement', 'time.statement()', 'RETURN time.statement() = time() AS r', True, None, "IVG has one clock, the statement's: `time.statement()` is the same value as `time()`."),
    ('time.transaction', 'time.transaction()', 'RETURN time.transaction() = time() AS r', True, None, "IVG has one clock, the statement's: `time.transaction()` is the same value as `time()`."),
    ('time.realtime', 'time.realtime()', 'RETURN time.realtime() = time() AS r', True, None, "IVG has one clock, the statement's: `time.realtime()` is the same value as `time()`."),
    ('localtime.statement', 'localtime.statement()', 'RETURN localtime.statement() = localtime() AS r', True, None, "IVG has one clock, the statement's: `localtime.statement()` is the same value as `localtime()`."),
    ('localtime.transaction', 'localtime.transaction()', 'RETURN localtime.transaction() = localtime() AS r', True, None, "IVG has one clock, the statement's: `localtime.transaction()` is the same value as `localtime()`."),
    ('localtime.realtime', 'localtime.realtime()', 'RETURN localtime.realtime() = localtime() AS r', True, None, "IVG has one clock, the statement's: `localtime.realtime()` is the same value as `localtime()`."),
    ('count', 'count(x)', 'UNWIND [1, 2, null] AS x RETURN count(x) AS r', 2, None, 'Counts non-null values; `count(*)` counts rows.'),
    ('sum', 'sum(x)', 'UNWIND [1, 2, 3] AS x RETURN sum(x) AS r', 6, None, 'The sum of the non-null values.'),
    ('avg', 'avg(x)', 'UNWIND [1, 2, 3, 4] AS x RETURN avg(x) AS r', 2.5, None, 'The mean of the non-null values, a float.'),
    ('min', 'min(x)', 'UNWIND [3, 1, 2] AS x RETURN min(x) AS r', 1, None, 'The smallest non-null value.'),
    ('max', 'max(x)', 'UNWIND [3, 1, 2] AS x RETURN max(x) AS r', 3, None, 'The largest non-null value.'),
    ('collect', 'collect(x)', 'UNWIND [1, 2, 3] AS x RETURN collect(x) AS r', [1, 2, 3], None, 'A list of the non-null values.'),
    ('stdev', 'stDev(x)', 'UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN round(stDev(x), 4) AS r', 2.1381, None, 'The sample standard deviation, a float; 0.0 for one value.'),
    ('stdevs', 'stDevS(x)', 'UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN round(stDevS(x), 4) AS r', 2.1381, None, "IVG's alias of `stDev`."),
    ('stdevp', 'stDevP(x)', 'UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN stDevP(x) AS r', 2.0, None, 'The population standard deviation, a float.'),
    ('percentilecont', 'percentileCont(x, p)', 'UNWIND [1, 2, 3, 4] AS x RETURN percentileCont(x, 0.5) AS r', 2.5, None, 'Interpolates between the two nearest values; the percentile is a number from 0 to 1.'),
    ('percentiledisc', 'percentileDisc(x, p)', 'UNWIND [1, 2, 3, 4] AS x RETURN percentileDisc(x, 0.5) AS r', 2.0, None, 'The nearest value at or below the percentile, as a float; the percentile is a number from 0 to 1.'),
    ('approx_count_distinct', 'approx_count_distinct(x)', 'UNWIND [1, 2, 2, 3] AS x RETURN approx_count_distinct(x) AS r', 3, None, "An IVG aggregate: the number of distinct values, by IRIS's approximate counter."),
    ('vector_similarity', 'vector_similarity(node, query_vector)', "USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:p'}) RETURN vector_similarity(n, [1.0, 0.0, 0.0]) AS r", 1.0, None, "The cosine similarity of a node's stored embedding and a query vector, in the node's graph; null where the node has none. The example reads the graph `fn470vec` (set up in `FIXTURE_VECTORS`)."),
    ('vector_distance', 'vector_distance(node, query_vector)', "USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:p'}) RETURN vector_distance(n, [1.0, 0.0, 0.0]) AS r", 0.0, None, 'One minus the cosine similarity. Two vectors, or a metric, are not supported and are a named error.'),
    ('ivg.vector_similarity', 'ivg.vector_similarity(node, query_vector)', "USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:q'}) RETURN round(ivg.vector_similarity(n, [1.0, 0.0, 0.0]), 6) AS r", 0.707107, None, 'The same function as `vector_similarity`.'),
    ('ivg.vector_distance', 'ivg.vector_distance(node, query_vector)', "USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:q'}) RETURN round(ivg.vector_distance(n, [1.0, 0.0, 0.0]), 6) AS r", 0.292893, None, 'The same function as `vector_distance`.'),
)

#: name -> Fn, for every implemented function.
IMPLEMENTED = {r[0]: Fn(*r) for r in _ROWS}
