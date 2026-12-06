# Data model: typed storage (spec 266)

## Kinds

`null`, `boolean`, `integer`, `float`, `string`, `list`, `map`. One letter each in storage: `Z` null, `B` boolean,
`I` integer, `F` float, `S` string, `L` list, `M` map.

## The 4.8.0 reading of bytes (the default for a value with no marker)

Node value (`rdf_props.val`), as 4.8.0's `RETURN x.p` reads it:

| Stored bytes                                                 | Kind without a marker                                      |
| ------------------------------------------------------------ | ---------------------------------------------------------- |
| an IRIS integer or decimal (`$LISTBUILD` type 4 to 7)        | integer, or float when the text has a fraction or exponent |
| an IRIS `$DOUBLE` (type 8 or 9)                              | float                                                      |
| `true`, `false`                                              | boolean                                                    |
| `$Char(0)`                                                   | string `''`                                                |
| text starting `[` and ending `]` that parses as JSON         | list                                                       |
| text starting `{` and ending `}` that parses as JSON         | map                                                        |
| SQL NULL / no row                                            | null                                                       |
| any other text (including `'1'`, `'0'`, `'True'`, `'False'`) | string                                                     |

Relationship leaf (`rdf_edges.qualifiers`), as 4.8.0 reads it: a JSON number an integer or float as JSON spells it, a
JSON boolean a boolean, a JSON array or object a list or map, a JSON string that spells a number a number, `"NAN"`,
`"INF"`, `"-INF"` the float, any other JSON string a string.

## Markers

A marker exists only when the value's kind differs from its 4.8.0 reading.

| Global                                      | Value                                                          |
| ------------------------------------------- | -------------------------------------------------------------- |
| `^IVG.PropType(graph_id, s, key)`           | the kind letter                                                |
| `^IVG.QualType(graph_id, s, p, o_id, ekey)` | `$LB(leaf, kind, leaf, kind, ...)` for the leaves that differ  |
| `^IVG.PropType("k", key)` (fallback, R2)    | count of markers for `key`, only if the Phase 2 spike needs it |
| `^IVG.EdgePropType(ts, s, p, o, key)`       | the kind letter for a temporal edge attribute that differs     |

`graph_id` is `''` for the default graph, stored as the subscript `$Char(0)`.

Examples: a string `'true'` on a node → `^IVG.PropType("", "n1", "flag") = "S"`. A Cypher-written relationship with
`w: 1.0` and `s: '0.95'` → qualifiers `{"w":1.0,"s":"0.95"}` (or `{"w":1,...}` if IRIS normalises `1.0`, research R4),
marker `$LB("s","S")` plus `"w","F"` when the stored JSON lost the point.

## State

`^IVG.Typed("on") = 1` once `initialize_schema()` has installed the triggers. `^IVG.Typed("fingerprint")` = the class
fingerprint 4.9.0 deployed; a typed write compares it with `^IVG.Deploy("fingerprint")`.

## Lifecycle

| Event                                          | Marker                                                                     |
| ---------------------------------------------- | -------------------------------------------------------------------------- |
| 4.9.0 write of a value whose kind differs      | set, same transaction                                                      |
| 4.9.0 write of a value read correctly by bytes | killed (if one was there)                                                  |
| any SQL UPDATE or object save of the row       | killed by the AFTER UPDATE trigger, then set again by a 4.9.0 typed writer |
| row DELETE                                     | killed by the AFTER DELETE trigger                                         |
| older-IVG write that runs a statement          | killed by the trigger; value reads by bytes                                |
| older-IVG write that runs no statement         | kept (the stated exception, FR-017)                                        |
| re-key, legacy rescue, graph move              | moved or killed in the same step                                           |
| snapshot / NDJSON export                       | written as the value's kind                                                |
| restore / import                               | set from the file's kind; a 4.8.0 file has none                            |

A typed UPDATE stages its kind in a process-private global and sets the marker after the statement, because its own
AFTER UPDATE trigger kills the marker.

## Validation (`verify()`, FR-016)

- `marker_contradicts_value`: a marker kind the bytes cannot hold (`L` over text that is no JSON list, `I` over text
  that is no number). Repair: kill the marker.
- `marker_without_row`: a marker whose row is gone. Repair: kill it.
- `classes_not_typed`: `^IVG.Typed("fingerprint")` differs from the deployed classes. Repair: `initialize_schema()`.

## Ledger record (spec 213)

Unchanged `$LB` shape. A typed record adds flags `pt=<kind>`, `nt=<kind>`, `rv=2` (kinds spelled `string`, `integer`,
`float`, `boolean`, `list`, `map`, `null`). See [contracts/ledger-format.md](contracts/ledger-format.md).
