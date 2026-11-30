# Cypher functions

Every function IVG's Cypher accepts, with its signature, one example and the exact answer the example returned, and
what it does with null. A name that is not here is an `UnknownFunction` error, or, when the Cypher manuals define it and
IVG does not implement it, an `UnsupportedFunction` error that says so ([Names IVG does not
implement](#names-ivg-does-not-implement)).

This file is written from `iris_vector_graph/cypher/function_catalog.py`. `tests/unit/test_480_function_catalog.py` fails
when a name the translator accepts is missing from it, or is listed here and not accepted, and
`tests/e2e/test_480_function_catalog_e2e.py` runs every example below on both Cypher routes (the native executor first,
and SQL) and checks the answer shown.

Conventions. Function names are not case sensitive. A function of a null argument is null unless it says otherwise.
Temporal values (`date`, `datetime`, ...) are ISO 8601 text. A function of the wrong kind of argument is a named error
(`InvalidArgumentType`, `InvalidNumberOfArguments`), never a guess.

## Example data

The examples that read a node or a relationship (`labels`, `keys`, `type`, `shortestPath`, `exists` and the others under
[graph elements and paths](#graph-elements-and-paths)) read this data, in a namespace IVG is set up in:

```cypher
CREATE (a:FnPerson {id: 'fn:ada', name: 'Ada', born: 1815})-[:FN_KNOWS {since: 1840}]->(b:FnPerson {id: 'fn:bob', name: 'Bob', born: 1816})
```

The vector examples read two nodes of the graph `fn470vec`, each stored with `engine.create_node(id, labels=["FnVec"],
graph="fn470vec")` and `engine.store_embedding(id, vector, graph="fn470vec")`: `fnv:p` holds `[1.0, 0.0, 0.0]` and `fnv:q`
holds `[1.0, 1.0, 0.0]`.

## Numeric

### `abs(x)`

```cypher
RETURN abs(-3) AS r
```

Returns `3`.

Null: `RETURN abs(null) AS r` returns `null`.

### `ceil(x)`

```cypher
RETURN ceil(1.2) AS r
```

Returns `2.0`.

Null: `RETURN ceil(null) AS r` returns `null`.

### `floor(x)`

```cypher
RETURN floor(1.8) AS r
```

Returns `1.0`.

Null: `RETURN floor(null) AS r` returns `null`.

### `round(x [, precision [, mode]])`

Rounds half away from zero by default; the third argument is one of the modes `UP`, `DOWN`, `CEILING`, `FLOOR`, `HALF_UP`, `HALF_DOWN`, `HALF_EVEN`.

```cypher
RETURN round(3.14159, 2) AS r
```

Returns `3.14`.

Null: `RETURN round(null) AS r` returns `null`.

### `sign(x)`

```cypher
RETURN sign(-4) AS r
```

Returns `-1`.

Null: `RETURN sign(null) AS r` returns `null`.

### `sqrt(x)`

```cypher
RETURN sqrt(16) AS r
```

Returns `4.0`.

Null: `RETURN sqrt(null) AS r` returns `null`.

### `exp(x)`

```cypher
RETURN exp(0) AS r
```

Returns `1.0`.

Null: `RETURN exp(null) AS r` returns `null`.

### `log(x)`

```cypher
RETURN log(1) AS r
```

Returns `0.0`.

Null: `RETURN log(null) AS r` returns `null`.

### `log10(x)`

```cypher
RETURN log10(100) AS r
```

Returns `2.0`.

Null: `RETURN log10(null) AS r` returns `null`.

### `e()`

Euler's number, with no argument.

```cypher
RETURN e() AS r
```

Returns `2.718281828459045`.

### `pi()`

```cypher
RETURN pi() AS r
```

Returns `3.141592653589793`.

### `sin(x)`

```cypher
RETURN sin(0) AS r
```

Returns `0.0`.

Null: `RETURN sin(null) AS r` returns `null`.

### `cos(x)`

```cypher
RETURN cos(0) AS r
```

Returns `1.0`.

Null: `RETURN cos(null) AS r` returns `null`.

### `tan(x)`

```cypher
RETURN tan(0) AS r
```

Returns `0.0`.

Null: `RETURN tan(null) AS r` returns `null`.

### `cot(x)`

```cypher
RETURN round(cot(1), 6) AS r
```

Returns `0.642093`.

Null: `RETURN cot(null) AS r` returns `null`.

### `asin(x)`

```cypher
RETURN asin(1) AS r
```

Returns `1.5707963267948966`.

Null: `RETURN asin(null) AS r` returns `null`.

### `acos(x)`

```cypher
RETURN acos(1) AS r
```

Returns `0.0`.

Null: `RETURN acos(null) AS r` returns `null`.

### `atan(x)`

```cypher
RETURN atan(0) AS r
```

Returns `0.0`.

Null: `RETURN atan(null) AS r` returns `null`.

### `atan2(y, x)`

```cypher
RETURN atan2(0, 1) AS r
```

Returns `0.0`.

Null: `RETURN atan2(null, 1) AS r` returns `null`.

### `degrees(x)`

```cypher
RETURN degrees(pi()) AS r
```

Returns `180.0`.

Null: `RETURN degrees(null) AS r` returns `null`.

### `radians(x)`

```cypher
RETURN round(radians(180), 6) AS r
```

Returns `3.141593`.

Null: `RETURN radians(null) AS r` returns `null`.

### `haversin(x)`

```cypher
RETURN haversin(0) AS r
```

Returns `0.0`.

Null: `RETURN haversin(null) AS r` returns `null`.

### `isNaN(x)`

IRIS holds NaN, the one value not equal to itself, so a NaN read from a stored float or a parameter answers true.

```cypher
RETURN isNaN(1.5) AS r
```

Returns `false`.

Null: `RETURN isNaN(null) AS r` returns `null`.

### `isInfinite(x)`

True for a positive or negative infinity.

```cypher
RETURN isInfinite(1.5) AS r
```

Returns `false`.

Null: `RETURN isInfinite(null) AS r` returns `null`.

### `rand()`

A float from 0 up to, not including, 1; each call is a new value.

```cypher
RETURN rand() >= 0 AND rand() < 1 AS r
```

Returns `true`.

## Strings

### `toLower(s)`

```cypher
RETURN toLower('ABc') AS r
```

Returns `'abc'`.

Null: `RETURN toLower(null) AS r` returns `null`.

### `lower(s)`

```cypher
RETURN lower('ABc') AS r
```

Returns `'abc'`.

Null: `RETURN lower(null) AS r` returns `null`.

### `toUpper(s)`

```cypher
RETURN toUpper('abC') AS r
```

Returns `'ABC'`.

Null: `RETURN toUpper(null) AS r` returns `null`.

### `upper(s)`

```cypher
RETURN upper('abC') AS r
```

Returns `'ABC'`.

Null: `RETURN upper(null) AS r` returns `null`.

### `trim(s)`

Takes the one string. Trimming a character from both ends is `bTrim(s, char)`.

```cypher
RETURN trim('  ab  ') AS r
```

Returns `'ab'`.

Null: `RETURN trim(null) AS r` returns `null`.

### `lTrim(s [, char])`

With a second argument, the character is trimmed from the start: `lTrim('xxab', 'x')` is `ab`. The character must be one written in the query.

```cypher
RETURN lTrim('  ab  ') AS r
```

Returns `'ab  '`.

Null: `RETURN lTrim(null) AS r` returns `null`.

### `rTrim(s [, char])`

With a second argument, the character is trimmed from the end: `rTrim('abxx', 'x')` is `ab`. The character must be one written in the query.

```cypher
RETURN rTrim('  ab  ') AS r
```

Returns `'  ab'`.

Null: `RETURN rTrim(null) AS r` returns `null`.

### `bTrim(s [, char])`

With a second argument, the character is trimmed from both ends: `bTrim('xxabxx', 'x')` is `ab`. The character must be one written in the query; a longer character set is a named error.

```cypher
RETURN bTrim('  ab  ') AS r
```

Returns `'ab'`.

Null: `RETURN bTrim(null) AS r` returns `null`.

### `left(s, n)`

```cypher
RETURN left('hello', 2) AS r
```

Returns `'he'`.

Null: `RETURN left(null, 2) AS r` returns `null`.

### `right(s, n)`

```cypher
RETURN right('hello', 2) AS r
```

Returns `'lo'`.

Null: `RETURN right(null, 2) AS r` returns `null`.

### `substring(s, start [, length])`

The start is 0-based; without a length the rest of the string is returned.

```cypher
RETURN substring('hello', 1, 3) AS r
```

Returns `'ell'`.

Null: `RETURN substring(null, 1) AS r` returns `null`.

### `replace(s, search, replacement)`

```cypher
RETURN replace('hello', 'l', 'L') AS r
```

Returns `'heLLo'`.

Null: `RETURN replace(null, 'l', 'L') AS r` returns `null`.

### `split(s, delimiter)`

The delimiter is one string.

```cypher
RETURN split('a,b,c', ',') AS r
```

Returns `['a', 'b', 'c']`.

Null: `RETURN split(null, ',') AS r` returns `null`.

### `reverse(s_or_list)`

Reverses a string, or a list written in the query.

```cypher
RETURN reverse('abc') AS r
```

Returns `'cba'`.

Null: `RETURN reverse(null) AS r` returns `null`.

### `char_length(s)`

```cypher
RETURN char_length('hello') AS r
```

Returns `5`.

Null: `RETURN char_length(null) AS r` returns `null`.

### `character_length(s)`

```cypher
RETURN character_length('hello') AS r
```

Returns `5`.

Null: `RETURN character_length(null) AS r` returns `null`.

### `size(s_or_list)`

The characters of a string, or the elements of a list. A number, a boolean or a map is a type error.

```cypher
RETURN size([1, 2, 3]) AS r
```

Returns `3`.

Null: `RETURN size(null) AS r` returns `null`.

### `length(s_or_path)`

IVG also takes a string here (openCypher's `length` takes a path: `length(p)` is the number of relationships of a path `p`).

```cypher
RETURN length('hello') AS r
```

Returns `5`.

Null: `RETURN length(null) AS r` returns `null`.

## Conversion

### `toString(x)`

A number, boolean, string or temporal value as text.

```cypher
RETURN toString(12) AS r
```

Returns `'12'`.

Null: `RETURN toString(null) AS r` returns `null`.

### `toStringOrNull(x)`

The same function as `toString`: a value that cannot be converted is null. `toStringOrNull` is spelled out for code that uses the manual's name.

```cypher
RETURN toStringOrNull(12) AS r
```

Returns `'12'`.

Null: `RETURN toStringOrNull(null) AS r` returns `null`.

### `toInteger(x)`

A float is cut toward zero; a string that is a number is parsed; any other value is null.

```cypher
RETURN toInteger('42') AS r
```

Returns `42`.

Null: `RETURN toInteger(null) AS r` returns `null`.

### `toIntegerOrNull(x)`

The same function as `toInteger`, which answers null for a value it cannot convert.

```cypher
RETURN toIntegerOrNull('4x') AS r
```

Returns `null`.

Null: `RETURN toIntegerOrNull(null) AS r` returns `null`.

### `toFloat(x)`

A number or a string that is a number.

```cypher
RETURN toFloat('2.5') AS r
```

Returns `2.5`.

Null: `RETURN toFloat(null) AS r` returns `null`.

### `toFloatOrNull(x)`

The same function as `toFloat`.

```cypher
RETURN toFloatOrNull('x') AS r
```

Returns `null`.

Null: `RETURN toFloatOrNull(null) AS r` returns `null`.

### `toBoolean(x)`

Converts a boolean and the strings 'true' and 'false' in any case; any other string is null.

```cypher
RETURN toBoolean('true') AS r
```

Returns `true`.

Null: `RETURN toBoolean(null) AS r` returns `null`.

### `toBooleanOrNull(x)`

The same function as `toBoolean`.

```cypher
RETURN toBooleanOrNull('maybe') AS r
```

Returns `null`.

Null: `RETURN toBooleanOrNull(null) AS r` returns `null`.

### `toIntegerList(list)`

Converts each element as `toInteger` does (an element that does not convert is null). The list must be written in the query or be a parameter's list; a list read from a row (a property, `collect(...)`) is refused by name.

```cypher
RETURN toIntegerList(['1', 'x', null, 2.7]) AS r
```

Returns `[1, null, null, 2]`.

Null: `RETURN toIntegerList(null) AS r` returns `null`.

### `toFloatList(list)`

Converts each element as `toFloat` does. The list must be written in the query or be a parameter's list.

```cypher
RETURN toFloatList(['1.5', 'x', 2]) AS r
```

Returns `[1.5, null, 2.0]`.

Null: `RETURN toFloatList(null) AS r` returns `null`.

### `toBooleanList(list)`

Converts each element as `toBoolean` does. The list must be written in the query or be a parameter's list.

```cypher
RETURN toBooleanList(['true', 'x', null]) AS r
```

Returns `[true, null, null]`.

Null: `RETURN toBooleanList(null) AS r` returns `null`.

### `toStringList(list)`

Converts each element as `toString` does; a list or map element is null. The list must be written in the query or be a parameter's list.

```cypher
RETURN toStringList([1, null, true, 2.5]) AS r
```

Returns `['1', null, 'true', '2.5']`.

Null: `RETURN toStringList(null) AS r` returns `null`.

## Lists

### `head(list)`

The first element, or null for an empty list.

```cypher
RETURN head([1, 2, 3]) AS r
```

Returns `1`.

Null: `RETURN head(null) AS r` returns `null`.

### `last(list)`

The last element, or null for an empty list.

```cypher
RETURN last([1, 2, 3]) AS r
```

Returns `3`.

Null: `RETURN last(null) AS r` returns `null`.

### `tail(list)`

All but the first element.

```cypher
RETURN tail([1, 2, 3]) AS r
```

Returns `[2, 3]`.

Null: `RETURN tail(null) AS r` returns `null`.

### `range(start, end [, step])`

Both ends are included; the step defaults to 1 and may be negative.

```cypher
RETURN range(0, 10, 5) AS r
```

Returns `[0, 5, 10]`.

### `keys(node_or_rel_or_map)`

A node's property names in the order they were stored. IVG keeps a node's `id` as a property, so it is listed.

```cypher
MATCH (a:FnPerson {name: 'Ada'}) RETURN keys(a) AS r
```

Returns `['id', 'name', 'born']`.

Null: `RETURN keys(null) AS r` returns `null`.

### `reduce(acc = init, x IN list | expression)`

The accumulator starts at the initial value and is replaced by the expression for each element; a null list is null.

```cypher
RETURN reduce(s = 0, x IN [1, 2, 3] | s + x) AS r
```

Returns `6`.

Null: `RETURN reduce(s = 0, x IN null | s + x) AS r` returns `null`.

### `filter(x IN list WHERE predicate)`

The elements for which the predicate is true (the legacy form of a list comprehension with `WHERE`).

```cypher
RETURN filter(x IN [1, 2, 3] WHERE x > 1) AS r
```

Returns `[2, 3]`.

### `extract(x IN list | expression)`

The expression for each element (the legacy form of a list comprehension).

```cypher
RETURN extract(x IN [1, 2, 3] | x * 2) AS r
```

Returns `[2, 4, 6]`.

## Graph elements and paths

### `labels(node)`

The node's labels as a list.

```cypher
MATCH (a:FnPerson {name: 'Ada'}) RETURN labels(a) AS r
```

Returns `['FnPerson']`.

Null: `RETURN labels(null) AS r` returns `null`.

### `properties(node_or_rel_or_map)`

A map of the properties of a node, a relationship or a map.

```cypher
MATCH (a:FnPerson {name: 'Ada'})-[r:FN_KNOWS]->() RETURN properties(r) AS r
```

Returns `{since: 1840}`.

Null: `RETURN properties(null) AS r` returns `null`.

### `type(rel)`

The relationship's type name.

```cypher
MATCH ()-[r:FN_KNOWS]->() RETURN type(r) AS r
```

Returns `'FN_KNOWS'`.

### `id(x)`

A node's id is the text its `id` property or `create_node` gave it, not an integer; for a relationship it is the relationship's identifier.

```cypher
MATCH (a:FnPerson {name: 'Ada'}) RETURN id(a) AS r
```

Returns `'fn:ada'`.

Null: `RETURN id(null) AS r` returns `null`.

### `elementId(x)`

The same text as `id` for a node.

```cypher
MATCH (a:FnPerson {name: 'Ada'}) RETURN elementId(a) AS r
```

Returns `'fn:ada'`.

Null: `RETURN elementId(null) AS r` returns `null`.

### `startNode(rel)`

IVG answers the start node's id, not a node map.

```cypher
MATCH ()-[r:FN_KNOWS]->() RETURN startNode(r) AS r
```

Returns `'fn:ada'`.

Null: `RETURN startNode(null) AS r` returns `null`.

### `endNode(rel)`

IVG answers the end node's id, not a node map.

```cypher
MATCH ()-[r:FN_KNOWS]->() RETURN endNode(r) AS r
```

Returns `'fn:bob'`.

Null: `RETURN endNode(null) AS r` returns `null`.

### `nodes(path)`

The nodes of a path written in the query; `nodes(p)` of anything that is not a path is a named error.

```cypher
MATCH p = (:FnPerson {name: 'Ada'})-[:FN_KNOWS]->() RETURN size(nodes(p)) AS r
```

Returns `2`.

Null: `RETURN nodes(null) AS r` returns `null`.

### `relationships(path)`

The relationships of a path; `relationships(x)` of anything that is not a path is a named error.

```cypher
MATCH p = (:FnPerson {name: 'Ada'})-[:FN_KNOWS]->() RETURN size(relationships(p)) AS r
```

Returns `1`.

Null: `RETURN relationships(null) AS r` returns `null`.

### `shortestPath(pattern)`

Both end nodes must be bound by `id` in the pattern, as IVG finds the path from a known node to a known node.

```cypher
MATCH p = shortestPath((:FnPerson {id: 'fn:ada'})-[:FN_KNOWS*..3]->(:FnPerson {id: 'fn:bob'})) RETURN length(p) AS r
```

Returns `1`.

### `allShortestPaths(pattern)`

Both end nodes must be bound by `id` in the pattern.

```cypher
MATCH p = allShortestPaths((:FnPerson {id: 'fn:ada'})-[:FN_KNOWS*..3]->(:FnPerson {id: 'fn:bob'})) RETURN length(p) AS r
```

Returns `1`.

### `exists(n.prop)`

True when the property is set on the node or relationship; `exists((a)-[:R]->())` tests a pattern.

```cypher
MATCH (a:FnPerson {name: 'Ada'}) RETURN exists(a.born) AS r
```

Returns `true`.

## Null handling and predicates

### `coalesce(x, ...)`

The first argument that is not null, or null when every argument is null.

```cypher
RETURN coalesce(null, 7, 8) AS r
```

Returns `7`.

Null: `RETURN coalesce(null, null) AS r` returns `null`.

### `nullIf(a, b)`

Null when the two values are equal, otherwise the first.

```cypher
RETURN nullIf(1, 1) AS r
```

Returns `null`.

Null: `RETURN nullIf(null, 1) AS r` returns `null`.

### `isEmpty(x)`

True for an empty list, string or map; null for null.

```cypher
RETURN isEmpty([]) AS r
```

Returns `true`.

Null: `RETURN isEmpty(null) AS r` returns `null`.

### `all(x IN list WHERE predicate)`

True when the predicate holds for every element (true for an empty list); null for a null list.

```cypher
RETURN all(x IN [1, 2, 3] WHERE x > 0) AS r
```

Returns `true`.

Null: `RETURN all(x IN null WHERE x > 0) AS r` returns `null`.

### `any(x IN list WHERE predicate)`

True when the predicate holds for at least one element; null for a null list.

```cypher
RETURN any(x IN [1, 2, 3] WHERE x > 2) AS r
```

Returns `true`.

Null: `RETURN any(x IN null WHERE x > 2) AS r` returns `null`.

### `none(x IN list WHERE predicate)`

True when the predicate holds for no element; null for a null list.

```cypher
RETURN none(x IN [1, 2, 3] WHERE x > 5) AS r
```

Returns `true`.

Null: `RETURN none(x IN null WHERE x > 5) AS r` returns `null`.

### `single(x IN list WHERE predicate)`

True when the predicate holds for exactly one element; null for a null list.

```cypher
RETURN single(x IN [1, 2, 3] WHERE x > 2) AS r
```

Returns `true`.

Null: `RETURN single(x IN null WHERE x > 2) AS r` returns `null`.

## Temporal

### `timestamp()`

Milliseconds since 1970-01-01 UTC, of the statement.

```cypher
RETURN timestamp() > 1700000000000 AS r
```

Returns `true`.

### `randomUUID()`

A 36-character UUID, a new one for each call.

```cypher
RETURN size(randomUUID()) AS r
```

Returns `36`.

### `date([value])`

Temporal values are ISO 8601 text in IVG. `date()` is today's date; a map (`date({year: 2020, month: 5, day: 17})`) or a string builds one; a number is refused.

```cypher
RETURN date('2020-05-17') AS r
```

Returns `'2020-05-17'`.

Null: `RETURN date(null) AS r` returns `null`.

### `datetime([value])`

ISO 8601 text with a time zone. `datetime()` is the statement's time.

```cypher
RETURN datetime('2020-05-17T12:34:56Z') AS r
```

Returns `'2020-05-17T12:34:56Z'`.

Null: `RETURN datetime(null) AS r` returns `null`.

### `localdatetime([value])`

ISO 8601 text with no time zone.

```cypher
RETURN localdatetime('2020-05-17T12:34:56') AS r
```

Returns `'2020-05-17T12:34:56'`.

Null: `RETURN localdatetime(null) AS r` returns `null`.

### `time([value])`

ISO 8601 text with a time zone.

```cypher
RETURN time('12:34:56Z') AS r
```

Returns `'12:34:56Z'`.

Null: `RETURN time(null) AS r` returns `null`.

### `localtime([value])`

ISO 8601 text with no time zone.

```cypher
RETURN localtime('12:34:56') AS r
```

Returns `'12:34:56'`.

Null: `RETURN localtime(null) AS r` returns `null`.

### `duration(value)`

An ISO 8601 duration as text; a map (`duration({days: 1})`) or a string builds one.

```cypher
RETURN duration('P1DT2H') AS r
```

Returns `'P1DT2H'`.

Null: `RETURN duration(null) AS r` returns `null`.

### `duration.between(a, b)`

The arguments must be temporal values known when the query is translated (a literal, or a `WITH` of one); a property or a parameter is a named error.

```cypher
RETURN duration.between(date('2020-01-01'), date('2020-02-01')) AS r
```

Returns `'P1M'`.

### `duration.inDays(a, b)`

As `duration.between`, in days.

```cypher
RETURN duration.inDays(date('2020-01-01'), date('2020-02-01')) AS r
```

Returns `'P31D'`.

### `duration.inMonths(a, b)`

As `duration.between`, in whole months.

```cypher
RETURN duration.inMonths(date('2020-01-01'), date('2020-04-01')) AS r
```

Returns `'P3M'`.

### `duration.inSeconds(a, b)`

As `duration.between`, in seconds.

```cypher
RETURN duration.inSeconds(datetime('2020-01-01T00:00:00Z'), datetime('2020-01-01T01:00:00Z')) AS r
```

Returns `'PT1H'`.

### `date.truncate(unit, value)`

The unit and the value must be known when the query is translated; a property or a parameter is a named error.

```cypher
RETURN date.truncate('month', date('2020-05-17')) AS r
```

Returns `'2020-05-01'`.

### `datetime.truncate(unit, value)`

As `date.truncate`.

```cypher
RETURN datetime.truncate('hour', datetime('2020-05-17T12:34:56Z')) AS r
```

Returns `'2020-05-17T12:00Z'`.

### `localdatetime.truncate(unit, value)`

As `date.truncate`.

```cypher
RETURN localdatetime.truncate('day', localdatetime('2020-05-17T12:34:56')) AS r
```

Returns `'2020-05-17T00:00'`.

### `time.truncate(unit, value)`

As `date.truncate`.

```cypher
RETURN time.truncate('hour', time('12:34:56Z')) AS r
```

Returns `'12:00Z'`.

### `localtime.truncate(unit, value)`

As `date.truncate`.

```cypher
RETURN localtime.truncate('hour', localtime('12:34:56')) AS r
```

Returns `'12:00'`.

### `datetime.fromEpoch(seconds, nanoseconds)`

Seconds and nanoseconds since 1970-01-01 UTC.

```cypher
RETURN datetime.fromEpoch(0, 0) AS r
```

Returns `'1970-01-01T00:00:00Z'`.

### `datetime.fromEpochMillis(millis)`

Milliseconds since 1970-01-01 UTC.

```cypher
RETURN datetime.fromEpochMillis(86400000) AS r
```

Returns `'1970-01-02T00:00:00Z'`.

### `date.statement()`

IVG has one clock, the statement's: `date.statement()` is the same value as `date()`.

```cypher
RETURN date.statement() = date() AS r
```

Returns `true`.

### `date.transaction()`

IVG has one clock, the statement's: `date.transaction()` is the same value as `date()`.

```cypher
RETURN date.transaction() = date() AS r
```

Returns `true`.

### `date.realtime()`

IVG has one clock, the statement's: `date.realtime()` is the same value as `date()`.

```cypher
RETURN date.realtime() = date() AS r
```

Returns `true`.

### `datetime.statement()`

IVG has one clock, the statement's: `datetime.statement()` is the same value as `datetime()`.

```cypher
RETURN datetime.statement() = datetime() AS r
```

Returns `true`.

### `datetime.transaction()`

IVG has one clock, the statement's: `datetime.transaction()` is the same value as `datetime()`.

```cypher
RETURN datetime.transaction() = datetime() AS r
```

Returns `true`.

### `datetime.realtime()`

IVG has one clock, the statement's: `datetime.realtime()` is the same value as `datetime()`.

```cypher
RETURN datetime.realtime() = datetime() AS r
```

Returns `true`.

### `localdatetime.statement()`

IVG has one clock, the statement's: `localdatetime.statement()` is the same value as `localdatetime()`.

```cypher
RETURN localdatetime.statement() = localdatetime() AS r
```

Returns `true`.

### `localdatetime.transaction()`

IVG has one clock, the statement's: `localdatetime.transaction()` is the same value as `localdatetime()`.

```cypher
RETURN localdatetime.transaction() = localdatetime() AS r
```

Returns `true`.

### `localdatetime.realtime()`

IVG has one clock, the statement's: `localdatetime.realtime()` is the same value as `localdatetime()`.

```cypher
RETURN localdatetime.realtime() = localdatetime() AS r
```

Returns `true`.

### `time.statement()`

IVG has one clock, the statement's: `time.statement()` is the same value as `time()`.

```cypher
RETURN time.statement() = time() AS r
```

Returns `true`.

### `time.transaction()`

IVG has one clock, the statement's: `time.transaction()` is the same value as `time()`.

```cypher
RETURN time.transaction() = time() AS r
```

Returns `true`.

### `time.realtime()`

IVG has one clock, the statement's: `time.realtime()` is the same value as `time()`.

```cypher
RETURN time.realtime() = time() AS r
```

Returns `true`.

### `localtime.statement()`

IVG has one clock, the statement's: `localtime.statement()` is the same value as `localtime()`.

```cypher
RETURN localtime.statement() = localtime() AS r
```

Returns `true`.

### `localtime.transaction()`

IVG has one clock, the statement's: `localtime.transaction()` is the same value as `localtime()`.

```cypher
RETURN localtime.transaction() = localtime() AS r
```

Returns `true`.

### `localtime.realtime()`

IVG has one clock, the statement's: `localtime.realtime()` is the same value as `localtime()`.

```cypher
RETURN localtime.realtime() = localtime() AS r
```

Returns `true`.

## Aggregates

### `count(x)`

Counts non-null values; `count(*)` counts rows.

```cypher
UNWIND [1, 2, null] AS x RETURN count(x) AS r
```

Returns `2`.

### `sum(x)`

The sum of the non-null values.

```cypher
UNWIND [1, 2, 3] AS x RETURN sum(x) AS r
```

Returns `6`.

### `avg(x)`

The mean of the non-null values, a float.

```cypher
UNWIND [1, 2, 3, 4] AS x RETURN avg(x) AS r
```

Returns `2.5`.

### `min(x)`

The smallest non-null value.

```cypher
UNWIND [3, 1, 2] AS x RETURN min(x) AS r
```

Returns `1`.

### `max(x)`

The largest non-null value.

```cypher
UNWIND [3, 1, 2] AS x RETURN max(x) AS r
```

Returns `3`.

### `collect(x)`

A list of the non-null values.

```cypher
UNWIND [1, 2, 3] AS x RETURN collect(x) AS r
```

Returns `[1, 2, 3]`.

### `stDev(x)`

The sample standard deviation, a float; 0.0 for one value.

```cypher
UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN round(stDev(x), 4) AS r
```

Returns `2.1381`.

### `stDevS(x)`

IVG's alias of `stDev`.

```cypher
UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN round(stDevS(x), 4) AS r
```

Returns `2.1381`.

### `stDevP(x)`

The population standard deviation, a float.

```cypher
UNWIND [2, 4, 4, 4, 5, 5, 7, 9] AS x RETURN stDevP(x) AS r
```

Returns `2.0`.

### `percentileCont(x, p)`

Interpolates between the two nearest values; the percentile is a number from 0 to 1.

```cypher
UNWIND [1, 2, 3, 4] AS x RETURN percentileCont(x, 0.5) AS r
```

Returns `2.5`.

### `percentileDisc(x, p)`

The nearest value at or below the percentile, as a float; the percentile is a number from 0 to 1.

```cypher
UNWIND [1, 2, 3, 4] AS x RETURN percentileDisc(x, 0.5) AS r
```

Returns `2.0`.

### `approx_count_distinct(x)`

An IVG aggregate: the number of distinct values, by IRIS's approximate counter.

```cypher
UNWIND [1, 2, 2, 3] AS x RETURN approx_count_distinct(x) AS r
```

Returns `3`.

## Vectors

### `vector_similarity(node, query_vector)`

The cosine similarity of a node's stored embedding and a query vector, in the node's graph; null where the node has none. The example reads the graph `fn470vec` (set up in `FIXTURE_VECTORS`).

```cypher
USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:p'}) RETURN vector_similarity(n, [1.0, 0.0, 0.0]) AS r
```

Returns `1.0`.

### `vector_distance(node, query_vector)`

One minus the cosine similarity. Two vectors, or a metric, are not supported and are a named error.

```cypher
USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:p'}) RETURN vector_distance(n, [1.0, 0.0, 0.0]) AS r
```

Returns `0.0`.

### `ivg.vector_similarity(node, query_vector)`

The same function as `vector_similarity`.

```cypher
USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:q'}) RETURN round(ivg.vector_similarity(n, [1.0, 0.0, 0.0]), 6) AS r
```

Returns `0.707107`.

### `ivg.vector_distance(node, query_vector)`

The same function as `vector_distance`.

```cypher
USE GRAPH 'fn470vec' MATCH (n:FnVec {id: 'fnv:q'}) RETURN round(ivg.vector_distance(n, [1.0, 0.0, 0.0]), 6) AS r
```

Returns `0.292893`.

## Names IVG does not implement

Each is refused when the query is translated, with an error that names the function and says it is not supported, for example `UnsupportedFunction: point() is not supported by IVG: ...`. None is sent to IRIS.

| Name        | Why                                                                                                                                                                                    |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tolist`    | not a function of the Cypher manuals (an APOC procedure's name); there is no meaning to give it                                                                                        |
| `valuetype` | its answer is a type name with a nullability suffix (`INTEGER NOT NULL`, `STRING`) the static type of the expression decides, which IVG, typing the values a row holds, does not track |
| `point`     | IVG has no spatial values: a point is neither stored nor compared                                                                                                                      |
| `distance`  | a spatial function (`point.distance`): IVG has no spatial values                                                                                                                       |
| `normalize` | Unicode normalization has no SQL function in IRIS to build it from                                                                                                                     |
| `values`    | not a function of the Cypher manuals; its map form has no meaning to give it                                                                                                           |

## What 4.7.2 accepted and nothing implemented

Names and forms the translator let through that no function stood behind (they parsed, then answered wrongly or failed late in IRIS), with the decision for each: implemented, with a known-answer test on both routes, or refused by name.

| Name or form                                                        | Decision    | What it is now                                                                                                                                                                         |
| ------------------------------------------------------------------- | ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `toIntegerList(list)`                                               | implemented | each element as `toInteger` converts it; a list written in the query or a parameter's                                                                                                  |
| `toFloatList(list)`                                                 | implemented | each element as `toFloat` converts it; a list written in the query or a parameter's                                                                                                    |
| `toBooleanList(list)`                                               | implemented | each element as `toBoolean` converts it; a list written in the query or a parameter's                                                                                                  |
| `toStringList(list)`                                                | implemented | each element as `toString` converts it; a list written in the query or a parameter's                                                                                                   |
| `lTrim(s, char)`                                                    | implemented | `TRIM(LEADING char FROM s)`, for one character written in the query                                                                                                                    |
| `rTrim(s, char)`                                                    | implemented | `TRIM(TRAILING char FROM s)`, for one character written in the query                                                                                                                   |
| `bTrim(s, char)`                                                    | implemented | `TRIM(BOTH char FROM s)`, for one character written in the query                                                                                                                       |
| `toList(x)`                                                         | refused     | not a function of the Cypher manuals (an APOC procedure's name); there is no meaning to give it                                                                                        |
| `valueType(x)`                                                      | refused     | its answer is a type name with a nullability suffix (`INTEGER NOT NULL`, `STRING`) the static type of the expression decides, which IVG, typing the values a row holds, does not track |
| `point(map)`                                                        | refused     | IVG has no spatial values: a point is neither stored nor compared                                                                                                                      |
| `distance(a, b)`                                                    | refused     | a spatial function (`point.distance`): IVG has no spatial values                                                                                                                       |
| `normalize(s [, form])`                                             | refused     | Unicode normalization has no SQL function in IRIS to build it from                                                                                                                     |
| `values(x)`                                                         | refused     | not a function of the Cypher manuals; its map form has no meaning to give it                                                                                                           |
| `vector_distance(a, b) and vector_similarity(a, b), two vectors`    | refused     | the functions score a node against a query vector; comparing two vectors is `vector.similarity.cosine` in Neo4j, which IVG does not have                                               |
| `vector_distance(n, v, metric) and vector_similarity(n, v, metric)` | refused     | IVG scores by cosine only; there is no metric argument                                                                                                                                 |
| `nodes(x) and relationships(x) of what is not a path`               | refused     | they read a path; any other argument was the SQL call NODES(..), SQLCODE -359                                                                                                          |
| `duration.realtime(), duration.statement(), duration.transaction()` | refused     | not Cypher functions (the clocks belong to date, datetime, localdatetime, time and localtime): unknown function                                                                        |
| `duration.truncate(unit, d)`                                        | refused     | not a Cypher function (`date.truncate` and its four kinds are): unknown function                                                                                                       |
| `duration.fromEpoch(s, ns), duration.fromEpochMillis(ms)`           | refused     | not Cypher functions (`datetime.fromEpoch` is): unknown function                                                                                                                       |

## Answers corrected in 4.8.0

Functions that existed and answered wrongly:

- `isNaN(x), isInfinite(x)`: answered the number 1 or 0, and 0 for null; now a boolean, and null for null. `isInfinite()` with no argument is an arity error.
- `toBoolean(null), toBooleanOrNull(null)`: answered false; now null.
- `isEmpty(null)`: answered true; now null.
- `labels(null)`: answered the empty list; now null.
- `tail(null)`: failed with an SQL error; now null.
- `all, any, none, single over a null list`: answered true or false; now null.
- `date(1), datetime(true), duration([1]) and the other constructors of a number, a boolean or a list`: answered the argument as text; now an `InvalidArgumentType` error.
- `RETURN date('2020-05-17') and every function of constants that folds to text`: came back as 2020 (or 0) when an earlier statement of the session was `RETURN 5`, because IRIS cached the select as a number; the text is now cast.
- `stDev(x), stDevP(x)`: answered a `decimal.Decimal` (and the integer 0 for one value); now a float.
- `trim(s, c), ltrim(s, c), rtrim(s, c)`: reached SQL with a second argument (SQLCODE -1); `trim` takes one argument, `ltrim` and `rtrim` a character.
