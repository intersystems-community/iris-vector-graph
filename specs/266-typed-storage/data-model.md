# Data model: typed storage (spec 266)

## Kinds

One set of kinds, spelled two ways: letters in the marker globals (below), names (`null`, `boolean`, `integer`,
`float`, `string`, `list`, `map`) in the ledger's flags and wire, the Python API and the export wrapper.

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
`"INF"`, `"-INF"` the float, a JSON string whose text is one of the node table's boolean, list, map or `$Char(0)` cases
that kind (KNOWN_ISSUES line 498), any other JSON string a string. T016 confirms each case on 4.8.0 before this table
is final.

## Bytes carry the kind where they can

A writer stores each kind in a form whose bytes already say it, so markers stay rare and the read guard stays narrow:

- a node float is always an IRIS `$DOUBLE` (`1.0`, `3.0`, `-0.0` included), an integer an IRIS integer;
- a relationship float is a JSON number spelled with a point or an exponent (`1.0`, `1e+20`), written by IVG's own
  JSON builder (`CY_QSET_T`), never through a `%ToJSON` that drops the point (T016 confirms the stored bytes keep
  it; if IRIS cannot keep it, an integral float gets a marker and the guard adds "JSON number without a point or
  exponent" on relationships);
- NaN and the infinities on relationships are the JSON strings `"NAN"`, `"INF"`, `"-INF"`, which 4.8.0 already reads
  as those floats.

So a marker is left only for a **string** that 4.8.0 would read as another kind:

| Store        | Strings that get the marker `S`                                                                                                                                                                           |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| node         | `true`, `false`, `$Char(0)` (the one-character string), text that parses as a JSON list or map, text starting with `$Char(1)`                                                                             |
| relationship | a JSON string whose text is any of the node cases, spells a number, or is `"NAN"`, `"INF"`, `"-INF"` (KNOWN_ISSUES: 4.8.0 reads a `create_edge` string `'true'` or `'[1, 2]'` as the boolean or list too) |

T016 confirms the 4.8.0 relationship reading of each case before the table is final.

## The read guard

The SQL consults a marker only for stored text in the table above; the guard is generated from that table, and a
unit test (T005) asserts that every marked case passes the guard and that no other case does. Every other value
takes today's path with no marker lookup.

## Markers

A marker exists only when the value's kind differs from its 4.8.0 reading.

| Global                                      | Value                                                          |
| ------------------------------------------- | -------------------------------------------------------------- |
| `^IVG.PropType(graph_id, s, key)`           | the kind letter                                                |
| `^IVG.QualType(graph_id, s, p, o_id, ekey)` | `$LB(leaf, kind, leaf, kind, ...)` for the leaves that differ  |
| `^IVG.PropType("k", key)` (fallback, R2)    | count of markers for `key`, only if the Phase 2 spike needs it |
| `^IVG.EdgePropType(ts, s, p, o, key)`       | the kind letter for a temporal edge attribute that differs     |

Every subscript that can be NULL or `''` (`graph_id` for the default graph, a NULL `ekey`) is stored as `$Char(0)`;
`Graph.KG.TypedStore` maps it, and the trigger bodies only ever call `TypedStore` (never subscript `{col*O}` directly).

Examples: a string `'true'` on a node → `^IVG.PropType($Char(0), "n1", "flag") = "S"`. A Cypher-written relationship
with `w: 1.0` and `s: '0.95'` → qualifiers `{"w":1.0,"s":"0.95"}`, marker `$LB("s","S")`.

`^IVG.EdgePropType` has no trigger to clear it, because `^KG("edgeprop")` is a global, not a table. Its value is
`$LB(kind, text)`, and a reader honours it only while the stored text equals `text`; a 4.8.0 `TemporalIndex` write
that changes the text leaves it unmarked. A 4.8.0 rewrite to identical bytes keeps the 4.9.0 kind (the same
no-statement exception as FR-017, stated in the UPGRADE notes and tested in T059).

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

A typed UPDATE stages the row's **whole** marker (for a relationship, every leaf's override after this write,
not only the leaf it sets) in `^||IVG.Stage(key)` before the statement. The AFTER UPDATE trigger kills the old key's
marker and then moves a staged marker for the row's new key into place, inside the statement and so inside its
transaction; a failed or rolled-back statement leaves no marker, and the stage is killed at the end of the statement
whatever happens (T008). A typed INSERT sets its marker directly after the insert, in the same transaction, and kills
any marker already at that key. No IVG delete uses `%NOTRIGGER` (a static test pins it). Every IVG path that empties a table or a graph without
row deletes (a `TRUNCATE`, a graph drop, a test reset) kills the marker globals for that scope in the same step, and
`BulkLoader`'s `%NOTRIGGER` insert kills any marker at the keys it inserts. The `val_key` backfill (`UPDATE ... SET
val = val`, route N22) saves and restores the markers of the rows it touches, because its own trigger kills them.

## Validation (`verify()`, FR-016)

- `marker_contradicts_value`: a marker kind the bytes cannot hold (`L` over text that is no JSON list, `I` over text
  that is no number). Repair: kill the marker.
- `marker_without_row`: a marker whose row is gone. Repair: kill it.
- `classes_not_typed`: `^IVG.Typed("fingerprint")` differs from the deployed classes. Repair: `initialize_schema()`.

## Ledger record (spec 213)

Unchanged `$LB` shape. A typed record adds flags `pt=<kind>`, `nt=<kind>`, `rv=2` (kinds spelled `string`, `integer`,
`float`, `boolean`, `list`, `map`, `null`). See [contracts/ledger-format.md](contracts/ledger-format.md).
